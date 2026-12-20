"""KI-Monitoring-Werkzeuge: Vorschlag und Ausfuehrung (Phase 4).

Alle Schreibwerkzeuge tragen ``immer_bestaetigen=True``, pruefen stets das
KI-Recht ``ai.monitoring.manage`` zusammen mit dem jeweiligen Fachrecht des
Benutzers und fuehren dieselben Service-Funktionen wie die REST-Endpunkte in
``routers/monitoring.py`` aus.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

from models import (
    MonitoringAlertChannel,
    MonitoringStatusIncident,
    MonitoringStatusPage,
    MonitoringTarget,
    Server,
    User,
)
from schemas.monitoring_status import (
    MonitoringIncidentCreate,
    MonitoringIncidentUpdateRequest,
    MonitoringStatusPageUpdate,
)
from schemas.monitoring_targets import MonitoringTargetCreate, MonitoringTargetUpdate
from services import (
    audit_service,
    frontend_domain_service,
    monitoring_alert_channel_service,
    monitoring_alert_service,
    monitoring_quota_service,
    monitoring_status_domain_service,
    monitoring_status_incident_service,
    monitoring_target_service,
    permission_service,
    status_page_service,
)
from services.ai_action_errors import AiActionStateError, AiActionValidationError
from services.ai_proposals.base import _AusfuehrungsRahmen, _Ausgefuehrt
from services.ai_redaction import redact_sensitive_text
from services.monitoring_alert_channel_service import AlertChannelError
from services.outbound_webhook_service import (
    DiscordWebhookValidationError,
    validate_discord_webhook_url,
)
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
)

_SCOPES = ("customer", "operator")
_STATUS_PAGE_ACTIONS = ("update", "set_domain", "verify_domain", "remove_domain")
_INCIDENT_ACTIONS = ("create", "update", "delete")
_TARGET_ACTIONS = ("create", "update", "delete")
_CHANNEL_ACTIONS = ("create", "update", "delete", "test")

_STATUS_PAGE_KEYS = {
    "action",
    "scope",
    "title",
    "description",
    "published",
    "alert_failure_threshold",
    "alert_recovery_threshold",
    "alert_cooldown_seconds",
    "domain",
}
_STATUS_PAGE_UPDATE_FIELDS = (
    "title",
    "description",
    "published",
    "alert_failure_threshold",
    "alert_recovery_threshold",
    "alert_cooldown_seconds",
)
_INCIDENT_KEYS = {
    "action",
    "scope",
    "incident_id",
    "title",
    "summary",
    "impact",
    "status",
    "message",
    "started_at",
}
_TARGET_KEYS = {
    "action",
    "scope",
    "server_id",
    "target_id",
    "name",
    "probe_type",
    "target_url",
    "target_address",
    "target_port",
    "check_interval_seconds",
    "timeout_seconds",
    "enabled",
    "public_visible",
    "alert_failure_threshold",
    "alert_recovery_threshold",
    "alert_cooldown_seconds",
}
_TARGET_ARG_TO_FIELD = {"target_address": "target_host"}
_TARGET_DATA_FIELDS = (
    "name",
    "probe_type",
    "target_url",
    "target_host",
    "target_port",
    "check_interval_seconds",
    "timeout_seconds",
    "enabled",
    "public_visible",
    "alert_failure_threshold",
    "alert_recovery_threshold",
    "alert_cooldown_seconds",
)
_CHANNEL_KEYS = {
    "action",
    "scope",
    "channel_id",
    "channel_type",
    "label",
    "email_address",
    "webhook_url",
    "enabled",
}
_CHANNEL_UPDATE_FIELDS = ("label", "email_address", "webhook_url", "enabled")


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise AiActionValidationError(f"'{field}' fehlt oder ist ungueltig")
    return value


def _parse_iso_dt(value: Any, field: str) -> datetime | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise AiActionValidationError(f"'{field}' muss ein ISO-8601-Zeitpunkt sein")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise AiActionValidationError(f"'{field}' ist kein gueltiger ISO-8601-Zeitpunkt") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _norm_scope(value: Any, *, required: bool = True) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise AiActionValidationError("'scope' muss 'operator' oder 'customer' sein")
        return None
    scope = str(value).strip().lower()
    if scope not in _SCOPES:
        raise AiActionValidationError("'scope' muss 'operator' oder 'customer' sein")
    return scope


def _validation_error_text(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "Ungueltige Eingabewerte"
    first = errors[0]
    loc = ".".join(str(part) for part in first.get("loc", ()))
    msg = str(first.get("msg") or "Ungueltig")
    return f"{loc}: {msg}" if loc else msg


def _run_async_coro(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _http_to_validation(exc: HTTPException) -> AiActionValidationError:
    detail = exc.detail
    if isinstance(detail, dict):
        detail = detail.get("message") or str(detail)
    return AiActionValidationError(str(detail or "Ungueltige Monitoring-Anfrage"))


def _http_to_state(exc: HTTPException) -> AiActionStateError:
    if exc.status_code == 403:
        return AiActionStateError("AI_ACTION_ACCESS_REVOKED")
    if exc.status_code == 404:
        return AiActionStateError("AI_ACTION_TARGET_MISSING")
    if exc.status_code == 409:
        return AiActionStateError("AI_ACTION_REVISION_CONFLICT")
    return AiActionStateError("AI_ACTION_EXECUTION_FAILED")


def _find_status_page(
    db: Session, *, scope: str, user: User
) -> MonitoringStatusPage | None:
    """Liest die vorhandene Statusseite strikt schreibfrei (kein DB-Insert beim Vorschlagsbau)."""
    if scope == "operator":
        return (
            db.query(MonitoringStatusPage)
            .filter(MonitoringStatusPage.scope == "operator")
            .first()
        )
    return (
        db.query(MonitoringStatusPage)
        .filter(
            MonitoringStatusPage.scope == "customer",
            MonitoringStatusPage.owner_user_id == user.id,
        )
        .first()
    )


def _preview_scalar(field: str, value: Any) -> Any:
    """Redigiert Textfelder fuer die Vorschau-Karte; andere Typen bleiben unveraendert."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = redact_sensitive_text(str(value))
    limit = 240 if field in ("description", "summary") else 160
    return text[:limit]


def _build_changes(
    fields: list[str],
    before_values: dict[str, Any],
    after_values: dict[str, Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in fields:
        rows.append(
            {
                "field": field,
                "before": _preview_scalar(field, before_values.get(field)),
                "after": _preview_scalar(field, after_values.get(field)),
            }
        )
    return rows


def require_scope_access(db: Session, user: User, scope: str) -> None:
    """Prueft KI-Recht + Modulschalter + Fachrecht fuer Statusseite/Vorfall/Alarmkanal."""
    if not permission_service.has_global_permission(db, user, "ai.monitoring.manage"):
        raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
    if scope == "operator":
        if not permission_service.has_global_permission(db, user, "monitoring.operator.manage"):
            raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
        if not monitoring_operator_enabled(db=db):
            raise AiActionValidationError("Betreiber-Monitoring ist deaktiviert")
        return
    if scope == "customer":
        if not permission_service.has_global_permission(db, user, "monitoring.status_page.manage"):
            raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
        if not monitoring_customer_enabled(db=db):
            raise AiActionValidationError("Kunden-Monitoring ist deaktiviert")
        return
    raise AiActionValidationError("'scope' muss 'operator' oder 'customer' sein")


def require_target_access(
    db: Session, user: User, scope: str, server_id: int | None
) -> Server | None:
    """Prueft KI-Recht + Modulschalter + Fachrecht fuer Pruefziele (Betreiber oder Kundenserver)."""
    if not permission_service.has_global_permission(db, user, "ai.monitoring.manage"):
        raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
    if scope == "operator":
        if not permission_service.has_global_permission(db, user, "monitoring.operator.manage"):
            raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
        if not monitoring_operator_enabled(db=db):
            raise AiActionValidationError("Betreiber-Monitoring ist deaktiviert")
        return None
    if scope == "customer":
        if not monitoring_customer_enabled(db=db):
            raise AiActionValidationError("Kunden-Monitoring ist deaktiviert")
        sid = _positive_int(server_id, "server_id")
        # Exakt dasselbe Recht wie die REST-Endpunkte in routers/monitoring.py
        # (kein zusaetzliches server.view erzwingen).
        if not permission_service.has_server_permission(
            db, user, sid, "server.monitoring.manage"
        ):
            raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
        server = db.get(Server, sid)
        if server is None:
            raise AiActionValidationError("Server nicht gefunden")
        return server
    raise AiActionValidationError("'scope' muss 'operator' oder 'customer' sein")


def require_monitoring_tool_permission(
    db: Session, user: User, tool_name: str, payload: dict
) -> None:
    """Zentrale Rechtepruefung fuer alle Monitoring-Schreibwerkzeuge (Anlegen, Bestaetigen, Ausfuehren)."""
    if not permission_service.has_global_permission(db, user, "ai.monitoring.manage"):
        raise AiActionValidationError("AI-Aktion ist nicht erlaubt")

    has_op = permission_service.has_global_permission(db, user, "monitoring.operator.manage")
    has_cust_page = permission_service.has_global_permission(
        db, user, "monitoring.status_page.manage"
    )
    has_cust_srv = permission_service.has_permission_anywhere(
        db, user, "server.monitoring.manage"
    )

    if tool_name == "propose_monitoring_status_page":
        scope = _norm_scope(payload.get("scope"), required=False)
        if scope is None:
            if not (has_op or has_cust_page):
                raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
            raise AiActionValidationError("'scope' muss 'operator' oder 'customer' sein")
        require_scope_access(db, user, scope)
        return

    if tool_name == "propose_monitoring_incident":
        scope = _norm_scope(payload.get("scope"), required=False)
        if scope is not None:
            require_scope_access(db, user, scope)
            if payload.get("incident_id") is not None:
                incident = db.get(
                    MonitoringStatusIncident,
                    _positive_int(payload.get("incident_id"), "incident_id"),
                )
                if incident is None or incident.scope != scope:
                    raise AiActionValidationError("Statusvorfall nicht gefunden")
                if incident.scope == "customer" and incident.owner_user_id != user.id:
                    raise AiActionValidationError("Statusvorfall nicht gefunden")
            return
        if not (has_op or has_cust_page):
            raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
        if payload.get("incident_id") is None:
            raise AiActionValidationError("'scope' muss 'operator' oder 'customer' sein")
        incident = db.get(
            MonitoringStatusIncident,
            _positive_int(payload.get("incident_id"), "incident_id"),
        )
        if incident is None:
            raise AiActionValidationError("Statusvorfall nicht gefunden")
        require_scope_access(db, user, incident.scope)
        if incident.scope == "customer" and incident.owner_user_id != user.id:
            raise AiActionValidationError("Statusvorfall nicht gefunden")
        return

    if tool_name == "propose_monitoring_target":
        scope = _norm_scope(payload.get("scope"), required=False)
        raw_server_id = payload.get("server_id")
        raw_target_id = payload.get("target_id")
        if scope is None:
            if not (has_op or has_cust_srv):
                raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
            if raw_target_id is None:
                raise AiActionValidationError("'scope' muss 'operator' oder 'customer' sein")
            target = db.get(MonitoringTarget, _positive_int(raw_target_id, "target_id"))
            if target is None:
                raise AiActionValidationError("Pruefziel nicht gefunden")
            scope = target.scope
            if raw_server_id is None:
                raw_server_id = target.server_id
        elif scope == "customer" and raw_server_id is None and raw_target_id is not None:
            target = db.get(MonitoringTarget, _positive_int(raw_target_id, "target_id"))
            if target is None or target.scope != "customer":
                raise AiActionValidationError("Pruefziel nicht gefunden")
            raw_server_id = target.server_id
        require_target_access(db, user, scope, raw_server_id)
        return

    if tool_name == "propose_monitoring_alert_channel":
        scope = _norm_scope(payload.get("scope"), required=False)
        if scope is not None:
            require_scope_access(db, user, scope)
            if payload.get("channel_id") is not None:
                channel = db.get(
                    MonitoringAlertChannel,
                    _positive_int(payload.get("channel_id"), "channel_id"),
                )
                if channel is None or channel.scope != scope:
                    raise AiActionValidationError("Alarmkanal nicht gefunden")
                if channel.scope == "customer" and channel.owner_user_id != user.id:
                    raise AiActionValidationError("Alarmkanal nicht gefunden")
            return
        if not (has_op or has_cust_page):
            raise AiActionValidationError("AI-Aktion ist nicht erlaubt")
        if payload.get("channel_id") is None:
            raise AiActionValidationError("'scope' muss 'operator' oder 'customer' sein")
        channel = db.get(
            MonitoringAlertChannel,
            _positive_int(payload.get("channel_id"), "channel_id"),
        )
        if channel is None:
            raise AiActionValidationError("Alarmkanal nicht gefunden")
        require_scope_access(db, user, channel.scope)
        if channel.scope == "customer" and channel.owner_user_id != user.id:
            raise AiActionValidationError("Alarmkanal nicht gefunden")
        return

    raise AiActionValidationError("AI-Aktion ist nicht erlaubt")


# ── Statusseite & Custom-Domain ─────────────────────────────────────────────


def propose_monitoring_status_page_payload(
    db: Session, user: User, rest: dict
) -> tuple[dict, dict]:
    unknown = sorted(set(rest) - _STATUS_PAGE_KEYS)
    if unknown:
        raise AiActionValidationError(
            f"Statusseiten-Werkzeug hat ungueltige Argumente: {', '.join(unknown)}"
        )
    scope = _norm_scope(rest.get("scope"), required=True)
    assert scope is not None
    require_scope_access(db, user, scope)

    action = str(rest.get("action") or "update").strip().lower()
    if action not in _STATUS_PAGE_ACTIONS:
        raise AiActionValidationError(
            "'action' muss update, set_domain, verify_domain oder remove_domain sein"
        )

    if action == "update":
        fields_set = [field for field in _STATUS_PAGE_UPDATE_FIELDS if field in rest]
        if not fields_set:
            raise AiActionValidationError(
                "Mindestens eine Aenderung (title, description, published oder Alarmschwelle) ist erforderlich"
            )
        raw_updates = {field: rest[field] for field in fields_set}
        try:
            req = MonitoringStatusPageUpdate(**raw_updates)
        except ValidationError as exc:
            raise AiActionValidationError(_validation_error_text(exc)) from exc
        if req.title is not None:
            try:
                status_page_service._clean_page_text(req.title, field="Titel", max_length=160)
            except HTTPException as exc:
                raise _http_to_validation(exc) from exc
        if req.description is not None:
            try:
                status_page_service._clean_page_text(
                    req.description, field="Beschreibung", max_length=500
                )
            except HTTPException as exc:
                raise _http_to_validation(exc) from exc
        existing_page = _find_status_page(db, scope=scope, user=user)
        before_map = {
            field: (getattr(existing_page, field, None) if existing_page is not None else None)
            for field in fields_set
        }
        updates = {field: getattr(req, field) for field in fields_set}
        payload: dict[str, Any] = {
            "action": "update",
            "scope": scope,
            "fields_set": fields_set,
            "updates": updates,
        }
        preview: dict[str, Any] = {
            "operation": "monitoring_status_page",
            "action": "update",
            "scope": scope,
            "target": "Betreiber-Statusseite" if scope == "operator" else "Kunden-Statusseite",
            "changes": _build_changes(fields_set, before_map, updates),
            "restart_required": False,
        }
        for field in _STATUS_PAGE_UPDATE_FIELDS:
            if field in updates and updates[field] is not None:
                preview[field] = _preview_scalar(field, updates[field])
        return payload, preview

    if action == "set_domain":
        if scope == "customer":
            quota = monitoring_quota_service.resolve(db, user)
            if not quota.monitoring_custom_domain_enabled:
                raise AiActionValidationError(
                    "Eigene Domains sind in deiner aktuellen Stufe nicht freigeschaltet."
                )
        raw_domain = rest.get("domain")
        if not isinstance(raw_domain, str) or not raw_domain.strip():
            raise AiActionValidationError("'domain' ist fuer action=set_domain erforderlich")
        try:
            normalized = frontend_domain_service.normalize_status_custom_domain(raw_domain)
        except HTTPException as exc:
            raise _http_to_validation(exc) from exc
        if not normalized:
            raise AiActionValidationError("'domain' ist ungueltig")
        existing_page = _find_status_page(db, scope=scope, user=user)
        old_domain = existing_page.custom_domain if existing_page is not None else None
        payload = {"action": "set_domain", "scope": scope, "domain": normalized}
        preview = {
            "operation": "monitoring_status_page",
            "action": "set_domain",
            "scope": scope,
            "domain": normalized,
            "target": normalized,
            "changes": [{"field": "domain", "before": old_domain, "after": normalized}],
            "restart_required": False,
        }
        return payload, preview

    if action == "verify_domain":
        if scope == "customer":
            quota = monitoring_quota_service.resolve(db, user)
            if not quota.monitoring_custom_domain_enabled:
                raise AiActionValidationError(
                    "Eigene Domains sind in deiner aktuellen Stufe nicht freigeschaltet."
                )
        page = _find_status_page(db, scope=scope, user=user)
        if page is None or not page.custom_domain:
            raise AiActionValidationError("Keine eigene Domain fuer diese Statusseite konfiguriert.")
        payload = {"action": "verify_domain", "scope": scope}
        preview = {
            "operation": "monitoring_status_page",
            "action": "verify_domain",
            "scope": scope,
            "domain": page.custom_domain,
            "target": page.custom_domain,
            "restart_required": False,
        }
        return payload, preview

    # remove_domain
    existing_page = _find_status_page(db, scope=scope, user=user)
    old_domain = existing_page.custom_domain if existing_page is not None else None
    payload = {"action": "remove_domain", "scope": scope}
    preview = {
        "operation": "monitoring_status_page",
        "action": "remove_domain",
        "scope": scope,
        "target": old_domain
        or ("Betreiber-Statusseite" if scope == "operator" else "Kunden-Statusseite"),
        "destructive": True,
        "restart_required": False,
    }
    if old_domain:
        preview["domain"] = old_domain
        preview["changes"] = [{"field": "domain", "before": old_domain, "after": None}]
    return payload, preview


def ausfuehren_monitoring_status_page(
    db: Session, rahmen: _AusfuehrungsRahmen
) -> _Ausgefuehrt:
    payload = rahmen.payload
    scope = str(payload.get("scope") or "")
    action = str(payload.get("action") or "update")
    user = rahmen.active_user
    page = (
        status_page_service.ensure_operator_page(db)
        if scope == "operator"
        else status_page_service.ensure_customer_page(db, user)
    )
    audit_prefix = "monitoring.operator.status_page" if scope == "operator" else "monitoring.status_page"

    try:
        if action == "update":
            fields_set = list(payload.get("fields_set") or [])
            raw_updates = payload.get("updates") or {}
            req = MonitoringStatusPageUpdate(**{k: raw_updates.get(k) for k in fields_set})
            status_page_service.apply_status_page_update(db, page, req)
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action=f"{audit_prefix}.update",
                target_type="monitoring_status_page",
                target_id=page.id,
                details={"fields": sorted(fields_set)},
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            return _Ausgefuehrt(result=status_page_service.page_admin_payload(db, page, user=user))

        if action == "set_domain":
            if scope == "customer":
                quota = monitoring_quota_service.resolve(db, user)
                if not quota.monitoring_custom_domain_enabled:
                    raise AiActionStateError("AI_ACTION_ACCESS_REVOKED")
            domain_payload = monitoring_status_domain_service.set_custom_domain(
                db, page, payload.get("domain"), user=user
            )
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action=f"{audit_prefix}.domain.set",
                target_type="monitoring_status_page",
                target_id=page.id,
                details={"domain": page.custom_domain or ""},
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            res = status_page_service.page_admin_payload(db, page, user=user)
            res.update(domain_payload)
            return _Ausgefuehrt(result=res)

        if action == "verify_domain":
            if scope == "customer":
                quota = monitoring_quota_service.resolve(db, user)
                if not quota.monitoring_custom_domain_enabled:
                    raise AiActionStateError("AI_ACTION_ACCESS_REVOKED")
            result = monitoring_status_domain_service.verify_custom_domain(db, page)
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action=f"{audit_prefix}.domain.verify",
                target_type="monitoring_status_page",
                target_id=page.id,
                details={"domain": page.custom_domain or "", "verified": bool(result.get("verified"))},
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            return _Ausgefuehrt(result=result)

        if action == "remove_domain":
            domain_payload = monitoring_status_domain_service.set_custom_domain(
                db, page, None, user=user
            )
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action=f"{audit_prefix}.domain.remove",
                target_type="monitoring_status_page",
                target_id=page.id,
                details={},
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            res = status_page_service.page_admin_payload(db, page, user=user)
            res.update(domain_payload)
            return _Ausgefuehrt(result=res)
    except HTTPException as exc:
        raise _http_to_state(exc) from exc

    raise AiActionValidationError("Unbekannte Statusseiten-Aktion")


# ── Statusvorfaelle (anlegen, aktualisieren, Status setzen, loesen) ─────────


def propose_monitoring_incident_payload(
    db: Session, user: User, rest: dict
) -> tuple[dict, dict]:
    unknown = sorted(set(rest) - _INCIDENT_KEYS)
    if unknown:
        raise AiActionValidationError(
            f"Vorfall-Werkzeug hat ungueltige Argumente: {', '.join(unknown)}"
        )
    action = str(rest.get("action") or "").strip().lower()
    if action not in _INCIDENT_ACTIONS:
        raise AiActionValidationError("'action' muss create, update oder delete sein")

    if action == "create":
        scope = _norm_scope(rest.get("scope"), required=True)
        assert scope is not None
        require_scope_access(db, user, scope)
        started_dt = _parse_iso_dt(rest.get("started_at"), "started_at")
        raw_title = str(rest.get("title") or "").strip()
        raw_summary = rest.get("summary")
        if raw_summary is None and rest.get("message") is not None:
            raw_summary = rest.get("message")
        try:
            req = MonitoringIncidentCreate(
                scope=scope,  # type: ignore[arg-type]
                title=raw_title,
                summary=str(raw_summary).strip() if raw_summary is not None and str(raw_summary).strip() else None,
                impact=str(rest.get("impact") or "minor").strip().lower(),  # type: ignore[arg-type]
                status=str(rest.get("status") or "investigating").strip().lower(),  # type: ignore[arg-type]
                started_at=started_dt,
            )
        except ValidationError as exc:
            raise AiActionValidationError(_validation_error_text(exc)) from exc
        payload: dict[str, Any] = {
            "action": "create",
            "scope": req.scope,
            "title": req.title,
            "summary": req.summary,
            "impact": req.impact,
            "status": req.status,
            "started_at": req.started_at.isoformat() if req.started_at else None,
        }
        preview: dict[str, Any] = {
            "operation": "monitoring_incident",
            "action": "create",
            "scope": req.scope,
            "title": redact_sensitive_text(req.title)[:160],
            "impact": req.impact,
            "status": req.status,
            "restart_required": False,
        }
        if req.summary:
            preview["summary"] = redact_sensitive_text(req.summary)[:240]
        return payload, preview

    # action == "update" oder "delete"
    incident_id = _positive_int(rest.get("incident_id"), "incident_id")
    incident = db.get(MonitoringStatusIncident, incident_id)
    if incident is None:
        raise AiActionValidationError("Statusvorfall nicht gefunden")
    req_scope = _norm_scope(rest.get("scope"), required=False)
    if req_scope is not None and req_scope != incident.scope:
        raise AiActionValidationError("Statusvorfall nicht gefunden")
    require_scope_access(db, user, incident.scope)
    if incident.scope == "customer" and incident.owner_user_id != user.id:
        raise AiActionValidationError("Statusvorfall nicht gefunden")

    if action == "delete":
        payload = {
            "action": "delete",
            "scope": incident.scope,
            "incident_id": incident.id,
        }
        preview = {
            "operation": "monitoring_incident",
            "action": "delete",
            "scope": incident.scope,
            "incident_id": incident.id,
            "title": redact_sensitive_text(incident.title)[:160],
            "status": incident.status,
            "impact": incident.impact,
            "destructive": True,
            "irreversible": True,
            "restart_required": False,
        }
        return payload, preview

    raw_msg = rest.get("message")
    if raw_msg is None and rest.get("summary") is not None:
        raw_msg = rest.get("summary")
    try:
        req_upd = MonitoringIncidentUpdateRequest(
            status=str(rest.get("status") or "").strip().lower(),  # type: ignore[arg-type]
            message=str(raw_msg).strip() if raw_msg is not None and str(raw_msg).strip() else None,
        )
    except ValidationError as exc:
        raise AiActionValidationError(_validation_error_text(exc)) from exc

    payload = {
        "action": "update",
        "scope": incident.scope,
        "incident_id": incident.id,
        "status": req_upd.status,
        "message": req_upd.message,
    }
    preview = {
        "operation": "monitoring_incident",
        "action": "update",
        "scope": incident.scope,
        "incident_id": incident.id,
        "title": redact_sensitive_text(incident.title)[:160],
        "status": req_upd.status,
        "changes": [{"field": "status", "before": incident.status, "after": req_upd.status}],
        "restart_required": False,
    }
    if req_upd.message:
        preview["summary"] = redact_sensitive_text(req_upd.message)[:240]
    return payload, preview


def ausfuehren_monitoring_incident(
    db: Session, rahmen: _AusfuehrungsRahmen
) -> _Ausgefuehrt:
    payload = rahmen.payload
    action = str(payload.get("action") or "")
    user = rahmen.active_user

    if action == "create":
        scope = str(payload.get("scope") or "")
        if scope == "customer":
            page = status_page_service.ensure_customer_page(db, user)
            owner_user_id: int | None = user.id
        else:
            page = status_page_service.ensure_operator_page(db)
            owner_user_id = None
        try:
            incident = monitoring_status_incident_service.create_manual_incident(
                db,
                scope=scope,
                title=str(payload.get("title") or ""),
                summary=payload.get("summary"),
                impact=str(payload.get("impact") or "minor"),
                status=str(payload.get("status") or "investigating"),
                owner_user_id=owner_user_id,
                status_page_id=page.id,
                created_by_user_id=user.id,
                started_at=_parse_iso_dt(payload.get("started_at"), "started_at"),
            )
        except ValueError as exc:
            raise AiActionStateError("AI_ACTION_EXECUTION_FAILED") from exc
        audit_service.record_privileged_action(
            db,
            user_id=user.id,
            action="monitoring.incident.create",
            target_type="monitoring_status_incident",
            target_id=incident.id,
            details={"scope": incident.scope, "impact": incident.impact, "status": incident.status},
            origin="ai",
            correlation_id=rahmen.correlation_id,
            commit=False,
        )
        db.flush()
        return _Ausgefuehrt(
            result=monitoring_status_incident_service.incident_to_dict(db, incident)
        )

    if action == "update":
        incident_id = int(payload.get("incident_id") or 0)
        incident = db.get(MonitoringStatusIncident, incident_id)
        if incident is None:
            raise AiActionStateError("AI_ACTION_TARGET_MISSING")
        if incident.scope == "customer" and incident.owner_user_id != user.id:
            raise AiActionStateError("AI_ACTION_ACCESS_REVOKED")
        try:
            monitoring_status_incident_service.add_incident_update(
                db,
                incident,
                status=str(payload.get("status") or ""),
                message=payload.get("message"),
                created_by_user_id=user.id,
            )
        except ValueError as exc:
            raise AiActionStateError("AI_ACTION_EXECUTION_FAILED") from exc
        audit_service.record_privileged_action(
            db,
            user_id=user.id,
            action="monitoring.incident.update",
            target_type="monitoring_status_incident",
            target_id=incident.id,
            details={"scope": incident.scope, "status": incident.status},
            origin="ai",
            correlation_id=rahmen.correlation_id,
            commit=False,
        )
        db.flush()
        return _Ausgefuehrt(
            result=monitoring_status_incident_service.incident_to_dict(db, incident)
        )

    if action == "delete":
        incident_id = int(payload.get("incident_id") or 0)
        incident = db.get(MonitoringStatusIncident, incident_id)
        if incident is None:
            raise AiActionStateError("AI_ACTION_TARGET_MISSING")
        if incident.scope == "customer" and incident.owner_user_id != user.id:
            raise AiActionStateError("AI_ACTION_ACCESS_REVOKED")
        deleted = monitoring_status_incident_service.delete_incident(db, incident)
        audit_service.record_privileged_action(
            db,
            user_id=user.id,
            action="monitoring.incident.delete",
            target_type="monitoring_status_incident",
            target_id=deleted["id"],
            details={
                "scope": deleted["scope"],
                "title": deleted["title"],
                "status": deleted["status"],
                "is_automatic": deleted["is_automatic"],
            },
            origin="ai",
            correlation_id=rahmen.correlation_id,
            commit=False,
        )
        db.flush()
        return _Ausgefuehrt(result=deleted)

    raise AiActionValidationError("Unbekannte Vorfallaktion")


# ── Pruefziele (Betreiber-Freiziele & Kunden-Serverziele) ───────────────────


def propose_monitoring_target_payload(
    db: Session, user: User, rest: dict
) -> tuple[dict, dict]:
    unknown = sorted(set(rest) - _TARGET_KEYS)
    if unknown:
        raise AiActionValidationError(
            f"Pruefziel-Werkzeug hat ungueltige Argumente: {', '.join(unknown)}"
        )
    scope = _norm_scope(rest.get("scope"), required=True)
    assert scope is not None
    action = str(rest.get("action") or "").strip().lower()
    if action not in _TARGET_ACTIONS:
        raise AiActionValidationError("'action' muss create, update oder delete sein")

    if scope == "operator" and rest.get("server_id") is not None:
        raise AiActionValidationError("'server_id' ist nur bei scope=customer erlaubt")

    resolved_server_id = rest.get("server_id")
    if scope == "customer" and action in ("update", "delete") and resolved_server_id is None:
        lookup_id = _positive_int(rest.get("target_id"), "target_id")
        lookup_target = db.get(MonitoringTarget, lookup_id)
        if lookup_target is None or lookup_target.scope != "customer":
            raise AiActionValidationError("Monitoring-Ziel nicht gefunden")
        resolved_server_id = lookup_target.server_id

    server = require_target_access(db, user, scope, resolved_server_id)
    allowed_probes = (
        monitoring_target_service.OPERATOR_FREE_PROBE_TYPES
        if scope == "operator"
        else monitoring_target_service.CUSTOMER_PROBE_TYPES
    )

    normalized_rest = {_TARGET_ARG_TO_FIELD.get(k, k): v for k, v in rest.items()}

    if action == "create":
        raw_fields = {
            k: normalized_rest[k] for k in _TARGET_DATA_FIELDS if k in normalized_rest
        }
        try:
            req = MonitoringTargetCreate(**raw_fields)
        except ValidationError as exc:
            raise AiActionValidationError(_validation_error_text(exc)) from exc
        try:
            if scope == "customer":
                assert server is not None
                monitoring_target_service.enforce_customer_quota(db, user, server.id)
            monitoring_target_service._clean_text(
                req.name, field="Name", max_length=120, required=True
            )
            probe_type, norm_host, norm_url = monitoring_target_service._validate_target_fields(
                req.probe_type,
                allowed_probe_types=allowed_probes,
                target_url=req.target_url,
                target_host=req.target_host,
                target_port=req.target_port,
            )
        except HTTPException as exc:
            raise _http_to_validation(exc) from exc

        payload: dict[str, Any] = {
            "action": "create",
            "scope": scope,
            "data": req.model_dump(),
        }
        if server is not None:
            payload["server_id"] = server.id
        preview: dict[str, Any] = {
            "operation": "monitoring_target",
            "action": "create",
            "scope": scope,
            "name": redact_sensitive_text(req.name)[:120],
            "probe_type": probe_type,
            "check_interval_seconds": req.check_interval_seconds,
            "timeout_seconds": req.timeout_seconds,
            "public_visible": bool(req.public_visible),
            "enabled": bool(req.enabled),
            "restart_required": False,
        }
        if norm_url:
            preview["target_url"] = _preview_scalar("target_url", norm_url)
        if norm_host:
            preview["target_host"] = norm_host
        if req.target_port is not None:
            preview["target_port"] = req.target_port
        for thresh in (
            "alert_failure_threshold",
            "alert_recovery_threshold",
            "alert_cooldown_seconds",
        ):
            val = getattr(req, thresh, None)
            if val is not None:
                preview[thresh] = val
        if server is not None:
            preview["server_name"] = server.name
        return payload, preview

    target_id = _positive_int(rest.get("target_id"), "target_id")
    target = db.get(MonitoringTarget, target_id)
    if target is None or target.scope != scope:
        raise AiActionValidationError("Monitoring-Ziel nicht gefunden")
    if scope == "customer":
        assert server is not None
        if target.server_id != server.id:
            raise AiActionValidationError("Monitoring-Ziel nicht gefunden")
    elif target.target_key:
        raise AiActionValidationError(
            "Automatisch verwaltete Betreiber-Ziele sind schreibgeschuetzt."
        )

    if action == "update":
        fields_set = [k for k in _TARGET_DATA_FIELDS if k in normalized_rest]
        if not fields_set:
            raise AiActionValidationError(
                "Mindestens ein Feld zum Aendern des Pruefziels ist erforderlich"
            )
        raw_fields = {k: normalized_rest[k] for k in fields_set}
        try:
            req_upd = MonitoringTargetUpdate(**raw_fields)
        except ValidationError as exc:
            raise AiActionValidationError(_validation_error_text(exc)) from exc
        try:
            if "name" in fields_set and req_upd.name is not None:
                monitoring_target_service._clean_text(
                    req_upd.name, field="Name", max_length=120, required=True
                )
            candidate_type = (
                req_upd.probe_type
                if "probe_type" in fields_set and req_upd.probe_type
                else target.probe_type
            )
            candidate_url = (
                req_upd.target_url
                if "target_url" in fields_set
                else (
                    target.target_url
                    if monitoring_target_service.probe_type_is_http(target.probe_type)
                    else None
                )
            )
            candidate_host = (
                req_upd.target_host if "target_host" in fields_set else target.target_host
            )
            candidate_port = (
                req_upd.target_port if "target_port" in fields_set else target.target_port
            )
            monitoring_target_service._validate_target_fields(
                candidate_type,
                allowed_probe_types=allowed_probes,
                target_url=candidate_url,
                target_host=candidate_host,
                target_port=candidate_port,
            )
        except HTTPException as exc:
            raise _http_to_validation(exc) from exc

        after_data = {k: getattr(req_upd, k) for k in fields_set}
        before_data = {k: getattr(target, k, None) for k in fields_set}
        payload = {
            "action": "update",
            "scope": scope,
            "target_id": target.id,
            "fields_set": fields_set,
            "data": after_data,
        }
        if server is not None:
            payload["server_id"] = server.id
        display_name = (
            after_data["name"]
            if "name" in after_data and after_data["name"] is not None
            else target.name
        )
        preview = {
            "operation": "monitoring_target",
            "action": "update",
            "scope": scope,
            "target_id": target.id,
            "name": redact_sensitive_text(str(display_name))[:120],
            "probe_type": candidate_type,
            "changes": _build_changes(fields_set, before_data, after_data),
            "restart_required": False,
        }
        for field in (
            "target_url",
            "target_host",
            "target_port",
            "check_interval_seconds",
            "timeout_seconds",
            "enabled",
            "public_visible",
            "alert_failure_threshold",
            "alert_recovery_threshold",
            "alert_cooldown_seconds",
        ):
            if field in after_data and after_data[field] is not None:
                preview[field] = _preview_scalar(field, after_data[field])
        if server is not None:
            preview["server_name"] = server.name
        return payload, preview

    # action == "delete"
    payload = {
        "action": "delete",
        "scope": scope,
        "target_id": target.id,
    }
    if server is not None:
        payload["server_id"] = server.id
    preview = {
        "operation": "monitoring_target",
        "action": "delete",
        "scope": scope,
        "target_id": target.id,
        "name": redact_sensitive_text(target.name)[:120],
        "probe_type": target.probe_type,
        "destructive": True,
        "restart_required": False,
    }
    if target.target_url:
        preview["target_url"] = _preview_scalar("target_url", target.target_url)
    if target.target_host:
        preview["target_host"] = target.target_host
    if target.target_port is not None:
        preview["target_port"] = target.target_port
    if server is not None:
        preview["server_name"] = server.name
    return payload, preview


def ausfuehren_monitoring_target(
    db: Session, rahmen: _AusfuehrungsRahmen
) -> _Ausgefuehrt:
    payload = rahmen.payload
    scope = str(payload.get("scope") or "")
    action = str(payload.get("action") or "")
    user = rahmen.active_user

    server: Server | None = None
    if scope == "customer":
        server = db.get(Server, int(payload.get("server_id") or 0))
        if server is None:
            raise AiActionStateError("AI_ACTION_TARGET_MISSING")

    try:
        if action == "create":
            req = MonitoringTargetCreate(**(payload.get("data") or {}))
            if scope == "customer":
                assert server is not None
                target = monitoring_target_service.create_customer_target(db, user, server, req)
                audit_details = {
                    "scope": "customer",
                    "probe_type": target.probe_type,
                    "server_id": server.id,
                    "public_visible": bool(target.public_visible),
                }
            else:
                target = monitoring_target_service.create_operator_target(db, req)
                audit_details = {
                    "scope": "operator",
                    "probe_type": target.probe_type,
                    "public_visible": bool(target.public_visible),
                }
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action="monitoring.target.create",
                target_type="monitoring_target",
                target_id=target.id,
                details=audit_details,
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            return _Ausgefuehrt(result=monitoring_target_service.target_to_dict(target))

        target_id = int(payload.get("target_id") or 0)
        target = db.get(MonitoringTarget, target_id)
        if target is None or target.scope != scope:
            raise AiActionStateError("AI_ACTION_TARGET_MISSING")
        if scope == "customer" and (server is None or target.server_id != server.id):
            raise AiActionStateError("AI_ACTION_TARGET_MISSING")

        if action == "update":
            fields_set = list(payload.get("fields_set") or [])
            data = payload.get("data") or {}
            req_upd = MonitoringTargetUpdate(**{k: data.get(k) for k in fields_set})
            if scope == "customer":
                target = monitoring_target_service.update_customer_target(db, target, req_upd)
                audit_details = {
                    "scope": "customer",
                    "fields": sorted(fields_set),
                    "public_visible": bool(target.public_visible),
                }
            else:
                target = monitoring_target_service.update_operator_target(db, target, req_upd)
                audit_details = {
                    "scope": "operator",
                    "fields": sorted(fields_set),
                }
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action="monitoring.target.update",
                target_type="monitoring_target",
                target_id=target.id,
                details=audit_details,
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            return _Ausgefuehrt(result=monitoring_target_service.target_to_dict(target))

        if action == "delete":
            probe_type = target.probe_type
            monitoring_target_service.delete_target(db, target)
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action="monitoring.target.delete",
                target_type="monitoring_target",
                target_id=target_id,
                details={"scope": scope, "probe_type": probe_type},
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            return _Ausgefuehrt(result={"deleted": True, "target_id": target_id, "scope": scope})
    except HTTPException as exc:
        raise _http_to_state(exc) from exc

    raise AiActionValidationError("Unbekannte Pruefziel-Aktion")


# ── Alarmkanaele (E-Mail & Discord-Webhook) ─────────────────────────────────


def propose_monitoring_alert_channel_payload(
    db: Session, user: User, rest: dict
) -> tuple[dict, dict]:
    unknown = sorted(set(rest) - _CHANNEL_KEYS)
    if unknown:
        raise AiActionValidationError(
            f"Alarmkanal-Werkzeug hat ungueltige Argumente: {', '.join(unknown)}"
        )
    action = str(rest.get("action") or "").strip().lower()
    if action not in _CHANNEL_ACTIONS:
        raise AiActionValidationError("'action' muss create, update, delete oder test sein")

    if action == "create":
        scope = _norm_scope(rest.get("scope"), required=True)
        assert scope is not None
        require_scope_access(db, user, scope)
        channel_type = str(rest.get("channel_type") or "").strip().lower()
        if channel_type not in ("email", "discord_webhook"):
            raise AiActionValidationError("'channel_type' muss email oder discord_webhook sein")
        enabled = rest.get("enabled", True)
        if not isinstance(enabled, bool):
            raise AiActionValidationError("'enabled' muss true oder false sein")
        try:
            label = monitoring_alert_channel_service._clean_label(rest.get("label"))
        except AlertChannelError as exc:
            raise AiActionValidationError(str(exc)) from exc

        payload: dict[str, Any] = {
            "action": "create",
            "scope": scope,
            "channel_type": channel_type,
            "label": label,
            "enabled": enabled,
        }
        preview: dict[str, Any] = {
            "operation": "monitoring_alert_channel",
            "action": "create",
            "scope": scope,
            "channel_type": channel_type,
            "enabled": enabled,
            "restart_required": False,
        }
        if label:
            preview["name"] = redact_sensitive_text(label)[:120]

        if channel_type == "email":
            if rest.get("webhook_url") is not None:
                raise AiActionValidationError("Ein E-Mail-Kanal akzeptiert keine webhook_url")
            try:
                address = monitoring_alert_channel_service._normalize_email(
                    rest.get("email_address")
                )
                if scope == "customer":
                    address = monitoring_alert_channel_service._validate_customer_email(
                        user, address
                    )
            except AlertChannelError as exc:
                raise AiActionValidationError(str(exc)) from exc
            payload["email_address"] = address
            preview["email_address"] = address
        else:
            if rest.get("email_address") is not None:
                raise AiActionValidationError("Ein Discord-Kanal akzeptiert keine email_address")
            if not monitoring_alert_channel_service.discord_alerts_allowed(
                db, scope=scope, actor=user, owner_user_id=user.id if scope == "customer" else None
            ):
                raise AiActionValidationError(
                    "Discord-Alarme sind in deiner Stufe/Rolle nicht freigeschaltet."
                )
            try:
                canonical = validate_discord_webhook_url(rest.get("webhook_url"))
            except DiscordWebhookValidationError as exc:
                raise AiActionValidationError(str(exc)) from None
            # Webhook-URL ausschliesslich im verschluesselten Payload, nie in preview.
            payload["webhook_url"] = canonical
            preview["target"] = label or "Discord-Webhook"
        return payload, preview

    channel_id = _positive_int(rest.get("channel_id"), "channel_id")
    channel = db.get(MonitoringAlertChannel, channel_id)
    if channel is None:
        raise AiActionValidationError("Alarmkanal nicht gefunden")
    req_scope = _norm_scope(rest.get("scope"), required=False)
    if req_scope is not None and req_scope != channel.scope:
        raise AiActionValidationError("Alarmkanal nicht gefunden")
    require_scope_access(db, user, channel.scope)
    if channel.scope == "customer" and channel.owner_user_id != user.id:
        raise AiActionValidationError("Alarmkanal nicht gefunden")

    if action == "update":
        fields_set = [field for field in _CHANNEL_UPDATE_FIELDS if field in rest]
        if not fields_set:
            raise AiActionValidationError(
                "Mindestens ein Feld (label, email_address, webhook_url oder enabled) ist erforderlich"
            )
        updates: dict[str, Any] = {}
        if "label" in fields_set:
            try:
                updates["label"] = monitoring_alert_channel_service._clean_label(rest.get("label"))
            except AlertChannelError as exc:
                raise AiActionValidationError(str(exc)) from exc
        if "enabled" in fields_set:
            if not isinstance(rest.get("enabled"), bool):
                raise AiActionValidationError("'enabled' muss true oder false sein")
            updates["enabled"] = rest["enabled"]
        if channel.channel_type == "email":
            if "webhook_url" in fields_set:
                raise AiActionValidationError("Ein E-Mail-Kanal hat keine Webhook-URL")
            if "email_address" in fields_set and rest.get("email_address") is not None:
                try:
                    address = monitoring_alert_channel_service._normalize_email(
                        str(rest["email_address"])
                    )
                    if channel.scope == "customer":
                        address = monitoring_alert_channel_service._validate_customer_email(
                            user, address
                        )
                except AlertChannelError as exc:
                    raise AiActionValidationError(str(exc)) from exc
                updates["email_address"] = address
        else:
            if "email_address" in fields_set and rest.get("email_address") is not None:
                raise AiActionValidationError("Ein Discord-Kanal hat keine E-Mail-Adresse")
            if "webhook_url" in fields_set and rest.get("webhook_url") is not None:
                if not monitoring_alert_channel_service.discord_alerts_allowed(
                    db,
                    scope=channel.scope,
                    actor=user,
                    owner_user_id=channel.owner_user_id,
                ):
                    raise AiActionValidationError(
                        "Discord-Alarme sind in deiner Stufe/Rolle nicht freigeschaltet."
                    )
                try:
                    updates["webhook_url"] = validate_discord_webhook_url(str(rest["webhook_url"]))
                except DiscordWebhookValidationError as exc:
                    raise AiActionValidationError(str(exc)) from None

        channel_changes: list[dict[str, Any]] = []
        for field in updates:
            if field == "webhook_url":
                # Webhook-URL niemals ungeschuetzt in der Vorschau ausgeben.
                channel_changes.append(
                    {"field": "webhook_url", "before": "••••", "after": "•••• (neu)"}
                )
            else:
                channel_changes.append(
                    {
                        "field": field,
                        "before": _preview_scalar(field, getattr(channel, field, None)),
                        "after": _preview_scalar(field, updates[field]),
                    }
                )
        payload = {
            "action": "update",
            "scope": channel.scope,
            "channel_id": channel.id,
            "fields_set": list(updates.keys()),
            "updates": updates,
        }
        preview = {
            "operation": "monitoring_alert_channel",
            "action": "update",
            "scope": channel.scope,
            "channel_id": channel.id,
            "channel_type": channel.channel_type,
            "name": redact_sensitive_text(
                str(updates.get("label") if "label" in updates else (channel.label or ""))
            )[:120]
            or None,
            "changes": channel_changes,
            "restart_required": False,
        }
        if "enabled" in updates:
            preview["enabled"] = updates["enabled"]
        if "email_address" in updates:
            preview["email_address"] = updates["email_address"]
        return payload, preview

    if action == "delete":
        payload = {
            "action": "delete",
            "scope": channel.scope,
            "channel_id": channel.id,
        }
        preview = {
            "operation": "monitoring_alert_channel",
            "action": "delete",
            "scope": channel.scope,
            "channel_id": channel.id,
            "channel_type": channel.channel_type,
            "name": redact_sensitive_text(channel.label or "")[:120] or None,
            "destructive": True,
            "restart_required": False,
        }
        return payload, preview

    # action == "test"
    payload = {
        "action": "test",
        "scope": channel.scope,
        "channel_id": channel.id,
    }
    preview = {
        "operation": "monitoring_alert_channel",
        "action": "test",
        "scope": channel.scope,
        "channel_id": channel.id,
        "channel_type": channel.channel_type,
        "name": redact_sensitive_text(channel.label or "")[:120] or None,
        "restart_required": False,
    }
    return payload, preview


def ausfuehren_monitoring_alert_channel(
    db: Session, rahmen: _AusfuehrungsRahmen
) -> _Ausgefuehrt:
    payload = rahmen.payload
    action = str(payload.get("action") or "")
    user = rahmen.active_user

    try:
        if action == "create":
            channel = monitoring_alert_channel_service.create_channel(
                db,
                user=user,
                scope=str(payload.get("scope") or ""),
                channel_type=str(payload.get("channel_type") or ""),
                label=payload.get("label"),
                email_address=payload.get("email_address"),
                webhook_url=payload.get("webhook_url"),
                enabled=bool(payload.get("enabled", True)),
            )
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action="monitoring.alert_channel.create",
                target_type="monitoring_alert_channel",
                target_id=channel.id,
                details={
                    "scope": channel.scope,
                    "channel_type": channel.channel_type,
                    "label": channel.label,
                },
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            return _Ausgefuehrt(result=monitoring_alert_channel_service.channel_to_dict(channel))

        channel_id = int(payload.get("channel_id") or 0)
        channel = db.get(MonitoringAlertChannel, channel_id)
        if channel is None:
            raise AiActionStateError("AI_ACTION_TARGET_MISSING")
        if channel.scope == "customer" and channel.owner_user_id != user.id:
            raise AiActionStateError("AI_ACTION_ACCESS_REVOKED")

        if action == "update":
            fields_set = list(payload.get("fields_set") or [])
            raw_updates = payload.get("updates") or {}
            updates = {k: raw_updates.get(k) for k in fields_set}
            monitoring_alert_channel_service.update_channel(
                db, channel, actor=user, **updates
            )
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action="monitoring.alert_channel.update",
                target_type="monitoring_alert_channel",
                target_id=channel.id,
                details={
                    "scope": channel.scope,
                    "channel_type": channel.channel_type,
                    "enabled": bool(channel.enabled),
                    "fields": sorted(fields_set),
                },
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            return _Ausgefuehrt(result=monitoring_alert_channel_service.channel_to_dict(channel))

        if action == "delete":
            scope = channel.scope
            channel_type = channel.channel_type
            monitoring_alert_channel_service.delete_channel(db, channel)
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action="monitoring.alert_channel.delete",
                target_type="monitoring_alert_channel",
                target_id=channel_id,
                details={"scope": scope, "channel_type": channel_type},
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            return _Ausgefuehrt(
                result={"deleted": True, "channel_id": channel_id, "scope": scope}
            )

        if action == "test":
            delivery = _run_async_coro(
                monitoring_alert_service.send_test_alert(db, channel)
            )
            audit_service.record_privileged_action(
                db,
                user_id=user.id,
                action="monitoring.alert_channel.test",
                target_type="monitoring_alert_channel",
                target_id=channel_id,
                details={
                    "scope": channel.scope,
                    "channel_type": channel.channel_type,
                    "status": delivery.status,
                },
                origin="ai",
                correlation_id=rahmen.correlation_id,
                commit=False,
            )
            db.flush()
            return _Ausgefuehrt(
                result=monitoring_alert_channel_service.delivery_to_dict(delivery)
            )
    except AlertChannelError as exc:
        if exc.status_code == 403:
            raise AiActionStateError("AI_ACTION_ACCESS_REVOKED") from exc
        raise AiActionStateError("AI_ACTION_EXECUTION_FAILED") from exc

    raise AiActionValidationError("Unbekannte Alarmkanal-Aktion")
