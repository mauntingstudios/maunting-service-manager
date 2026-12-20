"""Oeffentliche Statusvorfaelle (Phase 4.4/4.5).

Interne Guardian-Incidents bleiben streng intern. Bestaetigte Ausfaelle
erzeugen hier einen **neutralen** oeffentlichen Vorfall ohne Crash-Logs,
private IPs, Hostnamen oder Fehlercodes. Manuelle Eintraege und Hinweise
fuer Betreiber bzw. berechtigte Kunden laufen ueber dieselben Funktionen.

Alle Funktionen flushen nur; der Aufrufer committet seine Transaktion.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from models import (
    Incident,
    MonitoringAlertDelivery,
    MonitoringStatusIncident,
    MonitoringStatusIncidentUpdate,
    MonitoringTarget,
)
from models.monitoring import (
    MONITORING_INCIDENT_IMPACTS,
    MONITORING_INCIDENT_STATUSES,
)
from services.panel_settings_service import PanelSettingsService

_TEXT = {
    "de": {
        "title": "Störung bei {name}",
        "summary": "Wir untersuchen derzeit eine Störung bei {name}.",
        "investigating": "Wir haben eine Störung festgestellt und prüfen die Ursache.",
        "resolved": "Der Dienst steht wieder zur Verfügung.",
    },
    "en": {
        "title": "Service issue: {name}",
        "summary": "We are currently investigating an issue with {name}.",
        "investigating": "We detected an issue and are investigating the cause.",
        "resolved": "The service is available again.",
    },
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _locale(db: Session) -> str:
    lang = str(PanelSettingsService.get("default_language", "de", db=db) or "de").lower()
    return "en" if lang.startswith("en") else "de"


def _clean_public_text(value: object, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def _neutral_name(name: object) -> str:
    cleaned = _clean_public_text(name, 120)
    return cleaned or "Dienst"


def _public_texts(db: Session, name: str, *, locale: str | None = None) -> dict[str, str]:
    lang = locale if locale in _TEXT else _locale(db)
    texts = _TEXT[lang]
    safe_name = _neutral_name(name)
    return {
        "title": texts["title"].format(name=safe_name),
        "summary": texts["summary"].format(name=safe_name),
        "investigating": texts["investigating"],
        "resolved": texts["resolved"],
    }


def find_open_automatic_incident(
    db: Session, target: MonitoringTarget
) -> MonitoringStatusIncident | None:
    return (
        db.query(MonitoringStatusIncident)
        .filter(
            MonitoringStatusIncident.target_id == target.id,
            MonitoringStatusIncident.is_automatic.is_(True),
            MonitoringStatusIncident.status != "resolved",
        )
        .order_by(MonitoringStatusIncident.id.desc())
        .first()
    )


def _active_guardian_incident_id(db: Session, target: MonitoringTarget) -> int | None:
    if target.server_id is None:
        return None
    incident = (
        db.query(Incident)
        .filter(Incident.server_id == target.server_id, Incident.status != "resolved")
        .order_by(Incident.created_at.desc())
        .first()
    )
    return incident.id if incident is not None else None


def open_automatic_incident(
    db: Session,
    target: MonitoringTarget,
    *,
    source_incident_id: int | None = None,
    started_at: datetime | None = None,
    locale: str | None = None,
) -> MonitoringStatusIncident | None:
    """Legt zu einem bestaetigten Ausfall einen neutralen oeffentlichen Vorfall an.

    Ohne Statusseite oder ohne ``public_visible`` bleibt der Vorfall aus.
    Ein bereits offener automatischer Vorfall desselben Ziels wird
    wiederverwendet (Deduplizierung).
    """
    if not target.public_visible or target.status_page_id is None:
        return None
    existing = find_open_automatic_incident(db, target)
    if existing is not None:
        return existing
    started = _ensure_utc(started_at or _now())
    texts = _public_texts(db, target.name, locale=locale)
    link_id = source_incident_id
    if link_id is None:
        link_id = _active_guardian_incident_id(db, target)
    incident = MonitoringStatusIncident(
        scope=target.scope,
        status_page_id=target.status_page_id,
        target_id=target.id,
        server_id=target.server_id,
        owner_user_id=target.user_id,
        title=texts["title"],
        summary=texts["summary"],
        impact="major",
        status="investigating",
        is_automatic=True,
        source_incident_id=link_id,
        started_at=started,
    )
    db.add(incident)
    db.flush()
    db.add(
        MonitoringStatusIncidentUpdate(
            incident_id=incident.id,
            status="investigating",
            message=texts["investigating"],
            created_at=started,
        )
    )
    db.flush()
    return incident


def resolve_automatic_incidents(
    db: Session,
    target: MonitoringTarget,
    *,
    resolved_at: datetime | None = None,
    locale: str | None = None,
) -> list[MonitoringStatusIncident]:
    """Schliesst alle offenen automatischen Vorfälle eines Ziels bei Entwarnung."""
    open_items = (
        db.query(MonitoringStatusIncident)
        .filter(
            MonitoringStatusIncident.target_id == target.id,
            MonitoringStatusIncident.is_automatic.is_(True),
            MonitoringStatusIncident.status != "resolved",
        )
        .all()
    )
    if not open_items:
        return []
    resolved = _ensure_utc(resolved_at or _now())
    texts = _public_texts(db, target.name, locale=locale)
    for incident in open_items:
        started = _ensure_utc(incident.started_at)
        when = resolved if resolved >= started else started
        incident.status = "resolved"
        incident.resolved_at = when
        db.add(
            MonitoringStatusIncidentUpdate(
                incident_id=incident.id,
                status="resolved",
                message=texts["resolved"],
                created_at=when,
            )
        )
    db.flush()
    return open_items


def create_manual_incident(
    db: Session,
    *,
    scope: str,
    title: str,
    summary: str | None = None,
    impact: str = "minor",
    status: str = "investigating",
    owner_user_id: int | None = None,
    status_page_id: int | None = None,
    target_id: int | None = None,
    server_id: int | None = None,
    created_by_user_id: int | None = None,
    started_at: datetime | None = None,
) -> MonitoringStatusIncident:
    """Manueller oeffentlicher Vorfall durch Betreiber oder berechtigte Kunden."""
    if scope not in ("customer", "operator"):
        raise ValueError("Unbekannter Geltungsbereich")
    if impact not in MONITORING_INCIDENT_IMPACTS:
        raise ValueError("Unbekannte Auswirkung")
    if status not in MONITORING_INCIDENT_STATUSES:
        raise ValueError("Unbekannter Vorfallstatus")
    clean_title = _clean_public_text(title, 160)
    if not clean_title:
        raise ValueError("Titel darf nicht leer sein")
    started = _ensure_utc(started_at or _now())
    incident = MonitoringStatusIncident(
        scope=scope,
        status_page_id=status_page_id,
        target_id=target_id,
        server_id=server_id,
        owner_user_id=owner_user_id,
        title=clean_title,
        summary=_clean_public_text(summary, 1000) or None,
        impact=impact,
        status=status,
        is_automatic=False,
        started_at=started,
        resolved_at=started if status == "resolved" else None,
    )
    db.add(incident)
    db.flush()
    db.add(
        MonitoringStatusIncidentUpdate(
            incident_id=incident.id,
            status=status,
            message=_clean_public_text(summary, 1000) or clean_title,
            created_by_user_id=created_by_user_id,
            created_at=started,
        )
    )
    db.flush()
    return incident


def incident_to_dict(db: Session, incident: MonitoringStatusIncident) -> dict:
    """Serialisiert einen Statusvorfall samt Timeline fuer Verwaltungsrouten."""
    updates = (
        db.query(MonitoringStatusIncidentUpdate)
        .filter(MonitoringStatusIncidentUpdate.incident_id == incident.id)
        .order_by(MonitoringStatusIncidentUpdate.created_at.asc(), MonitoringStatusIncidentUpdate.id.asc())
        .all()
    )

    def iso(value: datetime | None) -> str | None:
        if value is None:
            return None
        return _ensure_utc(value).isoformat()

    return {
        "id": incident.id,
        "uuid": incident.uuid,
        "scope": incident.scope,
        "status_page_id": incident.status_page_id,
        "target_id": incident.target_id,
        "server_id": incident.server_id,
        "title": incident.title,
        "summary": incident.summary or "",
        "impact": incident.impact,
        "status": incident.status,
        "is_automatic": bool(incident.is_automatic),
        "started_at": iso(incident.started_at),
        "resolved_at": iso(incident.resolved_at),
        "created_at": iso(incident.created_at),
        "updated_at": iso(incident.updated_at),
        "updates": [
            {
                "id": update.id,
                "status": update.status,
                "message": update.message or "",
                "created_at": iso(update.created_at),
            }
            for update in updates
        ],
    }


def add_incident_update(
    db: Session,
    incident: MonitoringStatusIncident,
    *,
    status: str,
    message: str | None = None,
    created_by_user_id: int | None = None,
    at: datetime | None = None,
) -> MonitoringStatusIncidentUpdate:
    """Ergaenzt einen Timeline-Hinweis und setzt den Vorfallstatus fort."""
    if status not in MONITORING_INCIDENT_STATUSES:
        raise ValueError("Unbekannter Vorfallstatus")
    when = _ensure_utc(at or _now())
    incident.status = status
    if status == "resolved":
        started = _ensure_utc(incident.started_at)
        incident.resolved_at = when if when >= started else started
    else:
        incident.resolved_at = None
    update = MonitoringStatusIncidentUpdate(
        incident_id=incident.id,
        status=status,
        message=_clean_public_text(message, 1000) or None,
        created_by_user_id=created_by_user_id,
        created_at=when,
    )
    db.add(update)
    db.flush()
    return update


def delete_incident(
    db: Session,
    incident: MonitoringStatusIncident,
) -> dict:
    """Loescht einen Statusvorfall samt Timeline-Updates und loest Lieferverweise."""
    summary = {
        "id": incident.id,
        "uuid": incident.uuid,
        "scope": incident.scope,
        "title": incident.title,
        "status": incident.status,
        "impact": incident.impact,
        "is_automatic": bool(incident.is_automatic),
        "deleted": True,
    }
    (
        db.query(MonitoringStatusIncidentUpdate)
        .filter(MonitoringStatusIncidentUpdate.incident_id == incident.id)
        .delete(synchronize_session=False)
    )
    (
        db.query(MonitoringAlertDelivery)
        .filter(MonitoringAlertDelivery.status_incident_id == incident.id)
        .update({MonitoringAlertDelivery.status_incident_id: None}, synchronize_session=False)
    )
    db.delete(incident)
    db.flush()
    return summary
