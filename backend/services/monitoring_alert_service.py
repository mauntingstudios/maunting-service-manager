"""Alarm-Pipeline (Phase 4.4): Hysterese, Wartungsschutz, Kanaele und Versand.

Andockpunkte fuer 4.2 (Probes) und 4.3 (Wartung):

* ``evaluate_probe_result(db, target, success=..., checked_at=..., degraded=...)``
  wertet eine Probe synchron aus (Hysterese, Cooldown, Wartungsunterdrueckung,
  automatische Statusvorfaelle) und legt Versand-Eintraege im Zustellprotokoll
  an. Der Versand laeuft danach ueber ``dispatch_deliveries`` (async) oder
  ``schedule_deliveries`` (Hintergrund-Thread).
* ``evaluate_and_dispatch(db, target, ...)`` (async) und
  ``evaluate_probe_result_background(db, target, ...)`` (sync) sind die
  bequemen Kombinationen.
* ``notify_maintenance_started(db, window)`` / ``notify_maintenance_ended(db, window)``
  legen die einmalige Wartungsmeldung je Kanal an (Dedup ueber ``dedup_key``).

Sicherheitsregeln:

* Alarm-Webhooks werden nur ueber die strenge Discord-Allowlist samt
  SSRF-Pruefung (``outbound_webhook_service.deliver_discord_webhook``) versendet.
* Webhook-URLs werden nie geloggt, nie im Klartext gespeichert und nie in
  API-Antworten zurueckgegeben.
* Ist der Modulschalter des Geltungsbereichs aus (``monitoring_operator_enabled``
  bzw. ``monitoring_customer_enabled``), entstehen keine Alarme.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    MonitoringAlertChannel,
    MonitoringAlertDelivery,
    MonitoringAlertState,
    MonitoringMaintenanceWindow,
    MonitoringStatusPage,
    MonitoringTarget,
    Server,
    User,
)
from services import (
    monitoring_quota_service,
    monitoring_status_incident_service,
    outbound_webhook_service,
)
from services.email_service import EmailService
from services.monitoring_maintenance_service import component_key_for_target_key
from services.outbound_webhook_service import DiscordWebhookValidationError
from services.panel_settings_service import (
    MONITORING_ALERT_MAX_COOLDOWN_SECONDS,
    MONITORING_ALERT_MAX_THRESHOLD,
    PanelSettingsService,
    monitoring_alert_settings,
    monitoring_customer_enabled,
    monitoring_maintenance_notifications_enabled,
    monitoring_operator_enabled,
)

logger = logging.getLogger(__name__)

EVENT_OUTAGE = "outage"
EVENT_DEGRADED = "degraded"
EVENT_RECOVERY = "recovery"
EVENT_MAINTENANCE_START = "maintenance_start"
EVENT_MAINTENANCE_END = "maintenance_end"
EVENT_TEST = "test"


@dataclass(frozen=True)
class AlertThresholds:
    failure_threshold: int
    recovery_threshold: int
    cooldown_seconds: int


@dataclass
class AlertEvaluation:
    target_id: int
    events: list[str] = field(default_factory=list)
    delivery_ids: list[int] = field(default_factory=list)
    maintenance_suppressed: bool = False
    module_enabled: bool = True
    outage_confirmed: bool = False
    recovery_confirmed: bool = False
    cooldown_suppressed: bool = False
    status_incident_id: int | None = None
    status_incident_resolved_ids: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class MaintenanceMatch:
    active: bool
    window: MonitoringMaintenanceWindow | None = None
    guardian_server_id: int | None = None
    key: str | None = None


# ── Allgemeine Helfer ────────────────────────────────────────────────────────


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _default_locale(db: Session) -> str:
    lang = str(
        PanelSettingsService.get("default_language", "de", db=db) or "de"
    ).lower()
    return "en" if lang.startswith("en") else "de"


def module_enabled_for_scope(db: Session, scope: str) -> bool:
    """Modulschalter des Geltungsbereichs (Betreiber/Kunde getrennt)."""
    if scope == "operator":
        return monitoring_operator_enabled(db=db)
    if scope == "customer":
        return monitoring_customer_enabled(db=db)
    return False


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def resolve_thresholds(db: Session, target: MonitoringTarget) -> AlertThresholds:
    """Schwellenwerte: Ziel-Override > Statusseiten-Override > globale Einstellung."""
    base = monitoring_alert_settings(db=db)
    page = (
        db.get(MonitoringStatusPage, target.status_page_id)
        if target.status_page_id
        else None
    )

    def pick(attr: str, key: str, *, low: int, high: int) -> int:
        for source in (target, page):
            if source is None:
                continue
            raw = getattr(source, attr, None)
            if raw is not None:
                return _clamp(int(raw), low, high)
        return _clamp(int(base[key]), low, high)

    return AlertThresholds(
        failure_threshold=pick(
            "alert_failure_threshold",
            "monitoring_alert_failure_threshold",
            low=1,
            high=MONITORING_ALERT_MAX_THRESHOLD,
        ),
        recovery_threshold=pick(
            "alert_recovery_threshold",
            "monitoring_alert_recovery_threshold",
            low=1,
            high=MONITORING_ALERT_MAX_THRESHOLD,
        ),
        cooldown_seconds=pick(
            "alert_cooldown_seconds",
            "monitoring_alert_cooldown_seconds",
            low=0,
            high=MONITORING_ALERT_MAX_COOLDOWN_SECONDS,
        ),
    )


def _cooldown_elapsed(state: MonitoringAlertState, thresholds: AlertThresholds, now: datetime) -> bool:
    if thresholds.cooldown_seconds <= 0:
        return True
    if state.last_alert_at is None:
        return True
    return (now - _ensure_utc(state.last_alert_at)).total_seconds() >= thresholds.cooldown_seconds


def _get_or_create_state(db: Session, target_id: int) -> MonitoringAlertState:
    """Holt den Alarmzustand und sperrt ihn bis zum Ende der Transaktion.

    Das Insert ist ueber ``ON CONFLICT DO NOTHING`` gegen parallele Erstinserts
    abgesichert; ``SELECT ... FOR UPDATE`` serialisiert danach die Auswertung
    je Ziel, damit zwei gleichzeitige Proben nicht doppelt oder widerspruechlich
    alarmieren.
    """
    query = db.query(MonitoringAlertState).filter(
        MonitoringAlertState.target_id == target_id
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        now = _now()
        db.execute(
            pg_insert(MonitoringAlertState.__table__)
            .values(
                target_id=target_id,
                consecutive_failures=0,
                consecutive_successes=0,
                outage_active=False,
                degraded_active=False,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=["target_id"])
        )
        return query.with_for_update().one()

    state = query.first()
    if state is not None:
        db.refresh(state, with_for_update=True)
        return state
    try:
        with db.begin_nested():
            state = MonitoringAlertState(target_id=target_id)
            db.add(state)
            db.flush()
        return state
    except IntegrityError:
        return query.with_for_update().one()


# ── Wartungserkennung ────────────────────────────────────────────────────────


def _window_matches_target(
    db: Session,
    window: MonitoringMaintenanceWindow,
    target: MonitoringTarget,
    at: datetime,
) -> bool:
    if window.status not in ("scheduled", "active"):
        return False
    if _ensure_utc(window.starts_at) > at:
        return False
    if window.ends_at is not None and _ensure_utc(window.ends_at) <= at:
        return False
    if (
        window.user_id is not None
        and target.scope == "customer"
        and window.user_id != target.user_id
    ):
        return False
    if window.scope == "panel":
        return True
    if window.scope == "server":
        return target.server_id is not None and target.server_id == window.server_id
    if window.scope == "node":
        if target.node_id is not None and target.node_id == window.node_id:
            return True
        if target.server_id is not None:
            server = db.get(Server, target.server_id)
            return (
                server is not None
                and server.node_id is not None
                and server.node_id == window.node_id
            )
        return False
    if window.scope == "component":
        if target.probe_type != "module_check":
            return False
        component = (window.component_key or "").strip().lower()
        if not component:
            return False
        mapped = component_key_for_target_key(target.target_key)
        if mapped is not None:
            return component == mapped
        return component in {
            (target.target_host or "").strip().lower(),
            (target.name or "").strip().lower(),
        }
    return False


def active_maintenance(
    db: Session,
    target: MonitoringTarget,
    *,
    at: datetime | None = None,
) -> MaintenanceMatch:
    """Aktive Wartung fuer ein Ziel (Fenster oder Guardian-Zustand ``maintenance``)."""
    now = _ensure_utc(at or _now())
    if target.server_id is not None:
        server = db.get(Server, target.server_id)
        if server is not None and (server.guardian_observed_state or "").strip().lower() == "maintenance":
            return MaintenanceMatch(
                active=True,
                guardian_server_id=server.id,
                key=f"guardian:{server.id}",
            )
    windows = (
        db.query(MonitoringMaintenanceWindow)
        .filter(MonitoringMaintenanceWindow.status.in_(("scheduled", "active")))
        .order_by(MonitoringMaintenanceWindow.id.asc())
        .all()
    )
    for window in windows:
        if _window_matches_target(db, window, target, now):
            return MaintenanceMatch(active=True, window=window, key=f"window:{window.id}")
    return MaintenanceMatch(active=False)


# ── Kanalauflösung + Zustellprotokoll ────────────────────────────────────────


def channels_for_target(db: Session, target: MonitoringTarget) -> list[MonitoringAlertChannel]:
    query = db.query(MonitoringAlertChannel).filter(
        MonitoringAlertChannel.enabled.is_(True),
        MonitoringAlertChannel.scope == target.scope,
    )
    if target.scope == "customer":
        query = query.filter(MonitoringAlertChannel.owner_user_id == target.user_id)
    else:
        query = query.filter(MonitoringAlertChannel.owner_user_id.is_(None))
    return query.order_by(MonitoringAlertChannel.id.asc()).all()


def _channels_for_maintenance(
    db: Session, window: MonitoringMaintenanceWindow
) -> list[MonitoringAlertChannel]:
    scope = "customer" if window.user_id is not None else "operator"
    query = db.query(MonitoringAlertChannel).filter(
        MonitoringAlertChannel.enabled.is_(True),
        MonitoringAlertChannel.scope == scope,
    )
    if scope == "customer":
        query = query.filter(MonitoringAlertChannel.owner_user_id == window.user_id)
    else:
        query = query.filter(MonitoringAlertChannel.owner_user_id.is_(None))
    return query.order_by(MonitoringAlertChannel.id.asc()).all()


def _discord_allowed_for_channel(db: Session, channel: MonitoringAlertChannel) -> bool:
    if channel.channel_type != "discord_webhook":
        return True
    if channel.scope == "customer":
        if channel.owner_user_id is None:
            return False
        user = db.get(User, channel.owner_user_id)
        if user is None:
            return False
        return bool(
            monitoring_quota_service.resolve(db, user).monitoring_discord_alerts_enabled
        )
    owner = (
        db.query(User)
        .filter(User.is_owner.is_(True), User.is_active.is_(True))
        .order_by(User.id.asc())
        .first()
    )
    if owner is None:
        return True
    return bool(
        monitoring_quota_service.resolve(db, owner).monitoring_discord_alerts_enabled
    )


def _create_delivery(
    db: Session,
    channel: MonitoringAlertChannel,
    *,
    scope: str,
    owner_user_id: int | None,
    event_type: str,
    subject: str,
    details: dict[str, Any],
    target_id: int | None = None,
    maintenance_window_id: int | None = None,
    status_incident_id: int | None = None,
    dedup_key: str | None = None,
) -> int | None:
    if dedup_key:
        existing = (
            db.query(MonitoringAlertDelivery.id)
            .filter(MonitoringAlertDelivery.dedup_key == dedup_key)
            .first()
        )
        if existing is not None:
            return None
    delivery = MonitoringAlertDelivery(
        channel_id=channel.id,
        channel_type=channel.channel_type,
        scope=scope,
        owner_user_id=owner_user_id,
        target_id=target_id,
        maintenance_window_id=maintenance_window_id,
        status_incident_id=status_incident_id,
        event_type=event_type,
        subject=subject[:200],
        status="pending",
        attempt=0,
        details=json.dumps(details, ensure_ascii=False, separators=(",", ":")),
        dedup_key=dedup_key,
    )
    try:
        with db.begin_nested():
            db.add(delivery)
            db.flush()
    except IntegrityError:
        return None
    return delivery.id


def _alert_subject(event_type: str, locale: str, name: str) -> str:
    lang = "en" if locale == "en" else "de"
    labels = {
        "de": {
            EVENT_OUTAGE: "Ausfall: {name}",
            EVENT_DEGRADED: "Beeinträchtigung: {name}",
            EVENT_RECOVERY: "Entwarnung: {name}",
            EVENT_MAINTENANCE_START: "Wartung begonnen: {name}",
            EVENT_MAINTENANCE_END: "Wartung beendet: {name}",
            EVENT_TEST: "Testnachricht: {name}",
        },
        "en": {
            EVENT_OUTAGE: "Outage: {name}",
            EVENT_DEGRADED: "Degraded: {name}",
            EVENT_RECOVERY: "Recovered: {name}",
            EVENT_MAINTENANCE_START: "Maintenance started: {name}",
            EVENT_MAINTENANCE_END: "Maintenance ended: {name}",
            EVENT_TEST: "Test message: {name}",
        },
    }
    template = labels[lang].get(event_type, labels[lang][EVENT_TEST])
    return template.format(name=str(name or "Monitoring")[:120])


def format_duration(seconds: int | float | None, locale: str = "de") -> str:
    total = max(0, int(seconds or 0))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if locale == "en":
        if hours:
            return f"{hours}h {minutes}m"
        if minutes:
            return f"{minutes}m {secs}s"
        return f"{secs}s"
    if hours:
        return f"{hours} Std. {minutes} Min."
    if minutes:
        return f"{minutes} Min. {secs} Sek."
    return f"{secs} Sek."


def _enqueue_target_event(
    db: Session,
    target: MonitoringTarget,
    event_type: str,
    *,
    dedup_marker: str | None,
    details: dict[str, Any],
    status_incident_id: int | None = None,
) -> list[int]:
    channels = channels_for_target(db, target)
    if not channels:
        return []
    locale = str(details.get("locale") or _default_locale(db))
    name = str(details.get("target_name") or target.name or "Monitoring")
    subject = _alert_subject(event_type, locale, name)
    delivery_ids: list[int] = []
    for channel in channels:
        suffix = f":{dedup_marker}" if dedup_marker else ""
        dedup_key = f"{channel.id}:{event_type}:{target.id}{suffix}"
        delivery_id = _create_delivery(
            db,
            channel,
            scope=target.scope,
            owner_user_id=target.user_id,
            target_id=target.id,
            status_incident_id=status_incident_id,
            event_type=event_type,
            subject=subject,
            details=details,
            dedup_key=dedup_key,
        )
        if delivery_id is not None:
            delivery_ids.append(delivery_id)
    return delivery_ids


# ── Auswertung einer Probe ───────────────────────────────────────────────────


def evaluate_probe_result(
    db: Session,
    target: MonitoringTarget,
    *,
    success: bool,
    checked_at: datetime | None = None,
    degraded: bool = False,
    commit: bool = True,
) -> AlertEvaluation:
    """Wertet eine Probe synchron aus und legt noetige Zustellungen an.

    Der Netzwerkversand erfolgt danach ueber ``dispatch_deliveries`` bzw.
    ``schedule_deliveries``. Mit ``commit=False`` bleibt die Auswertung in der
    laufenden Transaktion des Aufrufers (nur ``flush``), damit sie mit einer
    Probe in einem Savepoint gekapselt werden kann.
    """
    now = _ensure_utc(checked_at or _now())
    evaluation = AlertEvaluation(target_id=target.id)

    if not module_enabled_for_scope(db, target.scope):
        evaluation.module_enabled = False
        return evaluation
    if not target.enabled:
        return evaluation

    maintenance = active_maintenance(db, target, at=now)
    state = _get_or_create_state(db, target.id)
    if maintenance.active:
        state.consecutive_failures = 0
        state.consecutive_successes = 0
        state.updated_at = now
        evaluation.maintenance_suppressed = True
        if commit:
            db.commit()
        else:
            db.flush()
        return evaluation

    thresholds = resolve_thresholds(db, target)
    locale = _default_locale(db)

    if success:
        state.consecutive_failures = 0
        state.consecutive_successes += 1
        if state.outage_active:
            if state.consecutive_successes >= thresholds.recovery_threshold:
                started = state.outage_started_at
                marker = _ensure_utc(started).isoformat() if started else ""
                duration = (
                    max(0, int((now - _ensure_utc(started)).total_seconds()))
                    if started is not None
                    else 0
                )
                outage_alert_was_sent = state.outage_alert_sent_at is not None
                state.outage_active = False
                state.consecutive_successes = 0
                state.outage_started_at = None
                state.outage_alert_sent_at = None
                state.degraded_active = False
                evaluation.recovery_confirmed = True
                resolved = monitoring_status_incident_service.resolve_automatic_incidents(
                    db, target, resolved_at=now, locale=locale
                )
                evaluation.status_incident_resolved_ids = [inc.id for inc in resolved]
                if outage_alert_was_sent:
                    state.last_alert_type = EVENT_RECOVERY
                    state.last_alert_at = now
                    state.last_recovery_alert_at = now
                    evaluation.events.append(EVENT_RECOVERY)
                    ids = _enqueue_target_event(
                        db,
                        target,
                        EVENT_RECOVERY,
                        dedup_marker=marker,
                        details={
                            "locale": locale,
                            "target_name": target.name,
                            "duration_seconds": duration,
                        },
                    )
                    evaluation.delivery_ids.extend(ids)
        elif degraded:
            if not state.degraded_active:
                if _cooldown_elapsed(state, thresholds, now):
                    state.degraded_active = True
                    state.last_alert_type = EVENT_DEGRADED
                    state.last_alert_at = now
                    evaluation.events.append(EVENT_DEGRADED)
                    ids = _enqueue_target_event(
                        db,
                        target,
                        EVENT_DEGRADED,
                        dedup_marker=now.isoformat(),
                        details={"locale": locale, "target_name": target.name},
                    )
                    evaluation.delivery_ids.extend(ids)
                else:
                    evaluation.cooldown_suppressed = True
        else:
            state.degraded_active = False
    else:
        state.consecutive_successes = 0
        state.consecutive_failures += 1
        newly_confirmed = (
            not state.outage_active
            and state.consecutive_failures >= thresholds.failure_threshold
        )
        if newly_confirmed:
            state.outage_active = True
            state.outage_started_at = now
            state.outage_alert_sent_at = None
            state.degraded_active = False
            evaluation.outage_confirmed = True
            incident = monitoring_status_incident_service.open_automatic_incident(
                db, target, started_at=now, locale=locale
            )
            if incident is not None:
                evaluation.status_incident_id = incident.id
        if state.outage_active and state.outage_alert_sent_at is None:
            if _cooldown_elapsed(state, thresholds, now):
                marker = (
                    _ensure_utc(state.outage_started_at).isoformat()
                    if state.outage_started_at
                    else ""
                )
                state.outage_alert_sent_at = now
                state.last_alert_type = EVENT_OUTAGE
                state.last_alert_at = now
                evaluation.events.append(EVENT_OUTAGE)
                ids = _enqueue_target_event(
                    db,
                    target,
                    EVENT_OUTAGE,
                    dedup_marker=marker,
                    details={
                        "locale": locale,
                        "target_name": target.name,
                        "failure_threshold": thresholds.failure_threshold,
                    },
                    status_incident_id=evaluation.status_incident_id,
                )
                evaluation.delivery_ids.extend(ids)
            elif newly_confirmed:
                evaluation.cooldown_suppressed = True

    state.updated_at = now
    db.add(state)
    if commit:
        db.commit()
    else:
        db.flush()
    return evaluation


# ── Wartungsmeldungen (einmalig je Fenster und Kanal) ────────────────────────


def enqueue_maintenance_notification(
    db: Session, window: MonitoringMaintenanceWindow, event_type: str
) -> list[int]:
    if event_type not in (EVENT_MAINTENANCE_START, EVENT_MAINTENANCE_END):
        raise ValueError("Unbekannter Wartungsmeldungstyp")
    if not monitoring_maintenance_notifications_enabled(db=db):
        return []
    scope = "customer" if window.user_id is not None else "operator"
    if not module_enabled_for_scope(db, scope):
        return []
    channels = _channels_for_maintenance(db, window)
    if not channels:
        return []
    locale = _default_locale(db)
    title = (window.title or "").strip() or ("Wartung" if locale == "de" else "Maintenance")
    subject = _alert_subject(event_type, locale, title)
    details = {
        "locale": locale,
        "target_name": title,
        "window_title": title,
        "window_scope": window.scope,
    }
    delivery_ids: list[int] = []
    for channel in channels:
        dedup_key = f"{channel.id}:{event_type}:window:{window.id}"
        delivery_id = _create_delivery(
            db,
            channel,
            scope=scope,
            owner_user_id=window.user_id if scope == "customer" else None,
            maintenance_window_id=window.id,
            event_type=event_type,
            subject=subject,
            details=details,
            dedup_key=dedup_key,
        )
        if delivery_id is not None:
            delivery_ids.append(delivery_id)
    db.commit()
    return delivery_ids


def notify_maintenance_started(db: Session, window: MonitoringMaintenanceWindow) -> list[int]:
    """Legt die einmalige Wartungsbeginn-Meldung an (Versand ueber dispatch)."""
    return enqueue_maintenance_notification(db, window, EVENT_MAINTENANCE_START)


def notify_maintenance_ended(db: Session, window: MonitoringMaintenanceWindow) -> list[int]:
    """Legt die einmalige Wartungsende-Meldung an (Versand ueber dispatch)."""
    return enqueue_maintenance_notification(db, window, EVENT_MAINTENANCE_END)


# ── Discord-Embeds ───────────────────────────────────────────────────────────

_EMBED_TEXTS: dict[str, dict[str, Any]] = {
    "de": {
        EVENT_OUTAGE: ("Ausfall: {name}", "Die Überwachung hat einen Ausfall für **{name}** bestätigt.", 0xE74C3C),
        EVENT_DEGRADED: ("Beeinträchtigung: {name}", "Die Überwachung meldet eine Beeinträchtigung für **{name}**.", 0xF1C40F),
        EVENT_RECOVERY: ("Entwarnung: {name}", "Der Dienst **{name}** ist wieder erreichbar.", 0x2ECC71),
        EVENT_MAINTENANCE_START: ("Wartung begonnen: {name}", "Die Wartung **{name}** hat begonnen. Ausfall- und Entwarnungsalarme sind unterdrückt.", 0x3498DB),
        EVENT_MAINTENANCE_END: ("Wartung beendet: {name}", "Die Wartung **{name}** ist beendet.", 0x95A5A6),
        EVENT_TEST: ("Testnachricht: {name}", "Dies ist eine Testnachricht für deinen Alarmkanal.", 0x9B59B6),
        "field_target": "Ziel",
        "field_duration": "Ausfalldauer",
        "field_failures": "Fehlgeschlagene Prüfungen",
        "checks": "{count} Prüfungen",
        "footer": "Monitoring-Alarm",
    },
    "en": {
        EVENT_OUTAGE: ("Outage: {name}", "Monitoring has confirmed an outage for **{name}**.", 0xE74C3C),
        EVENT_DEGRADED: ("Degraded: {name}", "Monitoring reports a degradation for **{name}**.", 0xF1C40F),
        EVENT_RECOVERY: ("Recovered: {name}", "The service **{name}** is available again.", 0x2ECC71),
        EVENT_MAINTENANCE_START: ("Maintenance started: {name}", "Maintenance **{name}** has started. Outage and recovery alerts are suppressed.", 0x3498DB),
        EVENT_MAINTENANCE_END: ("Maintenance ended: {name}", "Maintenance **{name}** has ended.", 0x95A5A6),
        EVENT_TEST: ("Test message: {name}", "This is a test message for your alert channel.", 0x9B59B6),
        "field_target": "Target",
        "field_duration": "Outage duration",
        "field_failures": "Failed checks",
        "checks": "{count} checks",
        "footer": "Monitoring alert",
    },
}


def build_discord_alert_payload(
    *,
    event_type: str,
    target_name: str,
    locale: str = "de",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Baut ein lesbares Discord-Embed fuer Ausfall, Beeintraechtigung, Entwarnung, Wartung, Test."""
    from services.branding_service import get_effective_brand_name

    lang = "en" if str(locale or "").lower().startswith("en") else "de"
    texts = _EMBED_TEXTS[lang]
    entry_type = event_type if event_type in _EMBED_TEXTS[lang] else EVENT_TEST
    title_tpl, description_tpl, color = texts[entry_type]
    name = str(target_name or "Monitoring")[:120]
    info = details or {}
    fields: list[dict[str, Any]] = []
    if event_type in (EVENT_OUTAGE, EVENT_DEGRADED, EVENT_RECOVERY):
        fields.append(
            {"name": texts["field_target"], "value": name, "inline": True}
        )
    if event_type == EVENT_OUTAGE and info.get("failure_threshold"):
        fields.append(
            {
                "name": texts["field_failures"],
                "value": texts["checks"].format(count=int(info["failure_threshold"])),
                "inline": True,
            }
        )
    if event_type == EVENT_RECOVERY and info.get("duration_seconds") is not None:
        fields.append(
            {
                "name": texts["field_duration"],
                "value": format_duration(info.get("duration_seconds"), lang),
                "inline": True,
            }
        )
    brand = get_effective_brand_name()
    embed = {
        "title": title_tpl.format(name=name),
        "description": description_tpl.format(name=name),
        "color": color,
        "fields": fields,
        "timestamp": _now().isoformat(),
        "footer": {"text": f"{brand} — {texts['footer']}"},
    }
    return {"username": brand, "embeds": [embed]}


def language(locale: str) -> str:
    return "en" if locale == "en" else "de"


def _email_facts(
    event_type: str, details: dict[str, Any], locale: str
) -> list[tuple[str, object]]:
    lang = language(locale)
    facts: list[tuple[str, object]] = []
    name = details.get("target_name")
    if event_type in (EVENT_OUTAGE, EVENT_DEGRADED, EVENT_RECOVERY):
        facts.append(("Ziel" if lang == "de" else "Target", name))
    if event_type == EVENT_OUTAGE and details.get("failure_threshold"):
        count = int(details["failure_threshold"])
        facts.append(
            (
                "Bestätigt nach" if lang == "de" else "Confirmed after",
                f"{count} Prüfungen" if lang == "de" else f"{count} checks",
            )
        )
    if event_type == EVENT_RECOVERY and details.get("duration_seconds") is not None:
        facts.append(
            (
                "Ausfalldauer" if lang == "de" else "Outage duration",
                format_duration(details.get("duration_seconds"), lang),
            )
        )
    if event_type in (EVENT_MAINTENANCE_START, EVENT_MAINTENANCE_END):
        facts.append(
            (
                "Wartung" if lang == "de" else "Maintenance",
                details.get("window_title") or name,
            )
        )
    return facts


# ── Versand ──────────────────────────────────────────────────────────────────


async def _deliver_one(db: Session, delivery: MonitoringAlertDelivery) -> None:
    channel = (
        db.get(MonitoringAlertChannel, delivery.channel_id)
        if delivery.channel_id is not None
        else None
    )
    if channel is None:
        delivery.status = "failed"
        delivery.error = "channel_missing"
        db.commit()
        return
    if delivery.event_type != EVENT_TEST and not channel.enabled:
        delivery.status = "skipped"
        delivery.error = "channel_disabled"
        db.commit()
        return
    try:
        details = json.loads(delivery.details or "{}")
        if not isinstance(details, dict):
            details = {}
    except Exception:
        details = {}
    locale = str(details.get("locale") or _default_locale(db))
    target_name = str(
        details.get("target_name") or channel.label or ("Monitoring" if locale == "de" else "Monitoring")
    )

    if channel.channel_type == "email":
        delivery.attempt = 1
        address = (channel.email_address or "").strip()
        if not address:
            delivery.status = "failed"
            delivery.error = "email_missing"
            db.commit()
            return
        username = "Operator" if channel.scope == "operator" else "Kunde"
        if channel.scope == "customer" and channel.owner_user_id is not None:
            owner = db.get(User, channel.owner_user_id)
            if owner is not None and owner.username:
                username = owner.username
        elif channel.scope == "operator" and locale == "de":
            username = "Betreiber"
        if not EmailService.is_configured():
            delivery.status = "failed"
            delivery.error = "email_not_configured"
            db.commit()
            return
        ok = await EmailService.send_monitoring_alert_email(
            address,
            username,
            event_type=delivery.event_type,
            target_name=target_name,
            locale=locale,
            fakten=_email_facts(delivery.event_type, details, locale),
        )
        delivery.status = "sent" if ok else "failed"
        delivery.error = None if ok else "email_send_failed"
        delivery.sent_at = _now() if ok else None
        if ok and delivery.event_type == EVENT_TEST:
            channel.last_tested_at = _now()
        db.commit()
        return

    if channel.channel_type == "discord_webhook":
        if not _discord_allowed_for_channel(db, channel):
            delivery.status = "skipped"
            delivery.error = "discord_not_enabled"
            delivery.attempt = 0
            db.commit()
            return
        try:
            url = channel.webhook_url
        except Exception:
            delivery.status = "failed"
            delivery.error = "webhook_decrypt_failed"
            db.commit()
            return
        if not url:
            delivery.status = "failed"
            delivery.error = "webhook_missing"
            db.commit()
            return
        payload = build_discord_alert_payload(
            event_type=delivery.event_type,
            target_name=target_name,
            locale=locale,
            details=details,
        )
        try:
            result = await outbound_webhook_service.deliver_discord_webhook(url, payload)
        except DiscordWebhookValidationError:
            delivery.status = "failed"
            delivery.error = "invalid_webhook_target"
            delivery.attempt = 1
            delivery.response_code = None
            db.commit()
            logger.warning(
                "monitoring-alert: delivery=%s channel=%s event=%s status=failed reason=invalid_webhook_target",
                delivery.id,
                channel.id,
                delivery.event_type,
            )
            return
        delivery.attempt = result.attempts
        delivery.response_code = result.response_code
        delivery.error = result.error
        delivery.status = result.status
        if result.status == "sent":
            delivery.sent_at = _now()
            if delivery.event_type == EVENT_TEST:
                channel.last_tested_at = _now()
        db.commit()
        logger.info(
            "monitoring-alert: delivery=%s channel=%s event=%s status=%s code=%s attempts=%s",
            delivery.id,
            channel.id,
            delivery.event_type,
            delivery.status,
            delivery.response_code,
            delivery.attempt,
        )
        return

    delivery.status = "failed"
    delivery.error = "unknown_channel_type"
    db.commit()


async def dispatch_deliveries(db: Session, delivery_ids: list[int]) -> list[int]:
    """Versendet offene Zustellungen und schreibt das Zustellprotokoll fort."""
    processed: list[int] = []
    for delivery_id in delivery_ids:
        delivery = db.get(MonitoringAlertDelivery, delivery_id)
        if delivery is None or delivery.status != "pending":
            continue
        try:
            await _deliver_one(db, delivery)
        except Exception as exc:  # niemals URL/Token loggen
            try:
                db.rollback()
                fresh = db.get(MonitoringAlertDelivery, delivery_id)
                if fresh is not None:
                    fresh.status = "failed"
                    fresh.error = type(exc).__name__
                    fresh.attempt = max(1, int(fresh.attempt or 0))
                    db.commit()
            except Exception:
                db.rollback()
            logger.warning(
                "monitoring-alert: delivery=%s failed with %s",
                delivery_id,
                type(exc).__name__,
            )
        processed.append(delivery_id)
    return processed


def schedule_deliveries(delivery_ids: list[int]) -> None:
    """Startet den Versand in einem eigenen Thread (fuer synchrone Aufrufer)."""
    ids = [int(i) for i in delivery_ids if i is not None]
    if not ids:
        return

    def _run() -> None:
        from database import SessionLocal

        db = SessionLocal()
        try:
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(dispatch_deliveries(db, ids))
            finally:
                loop.close()
        except Exception as exc:
            logger.warning(
                "monitoring-alert: background delivery failed with %s",
                type(exc).__name__,
            )
        finally:
            db.close()

    threading.Thread(
        target=_run, daemon=True, name="msm-monitoring-alert-delivery"
    ).start()


async def send_test_alert(
    db: Session, channel: MonitoringAlertChannel
) -> MonitoringAlertDelivery:
    """Versendet eine Testnachricht ueber einen Kanal und protokolliert sie."""
    locale = _default_locale(db)
    name = (channel.label or "").strip() or ("Test" if locale == "de" else "Test")
    delivery = MonitoringAlertDelivery(
        channel_id=channel.id,
        channel_type=channel.channel_type,
        scope=channel.scope,
        owner_user_id=channel.owner_user_id,
        event_type=EVENT_TEST,
        subject=_alert_subject(EVENT_TEST, locale, name)[:200],
        status="pending",
        attempt=0,
        details=json.dumps(
            {
                "locale": locale,
                "target_name": name,
                "channel_label": channel.label or "",
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        dedup_key=None,
    )
    db.add(delivery)
    db.commit()
    db.refresh(delivery)
    await dispatch_deliveries(db, [delivery.id])
    db.refresh(delivery)
    return delivery


async def evaluate_and_dispatch(
    db: Session,
    target: MonitoringTarget,
    *,
    success: bool,
    checked_at: datetime | None = None,
    degraded: bool = False,
) -> AlertEvaluation:
    """Auswertung plus unmittelbarer Versand (async, z. B. panelseitiger Pruefer)."""
    evaluation = evaluate_probe_result(
        db, target, success=success, checked_at=checked_at, degraded=degraded
    )
    if evaluation.delivery_ids:
        await dispatch_deliveries(db, evaluation.delivery_ids)
    return evaluation


def evaluate_probe_result_background(
    db: Session,
    target: MonitoringTarget,
    *,
    success: bool,
    checked_at: datetime | None = None,
    degraded: bool = False,
) -> AlertEvaluation:
    """Auswertung plus Hintergrundversand (sync, z. B. Agent-Sync-Endpunkt)."""
    evaluation = evaluate_probe_result(
        db, target, success=success, checked_at=checked_at, degraded=degraded
    )
    if evaluation.delivery_ids:
        schedule_deliveries(evaluation.delivery_ids)
    return evaluation
