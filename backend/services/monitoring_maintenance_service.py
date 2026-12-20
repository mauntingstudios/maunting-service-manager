"""Wartungsmodus fuer Kunden-Server und Betreiber (Phase 4.3).

Zentrale Quelle fuer Wartungsfenster (``monitoring_maintenance_windows``),
Guardian-Zustand ``maintenance``, Node-Wartung, Komponenten-Badges,
Panel-Drain und die Abfragefunktionen fuer Alarm-Pipeline (4.4),
Statusseiten (4.5) und UI (4.6).
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from models import MonitoringMaintenanceWindow, Node, Server, User
from services import drain_service
from services.guardian_state_service import (
    clear_guardian_maintenance,
    set_desired_power_state,
    set_guardian_maintenance,
)
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
)

logger = logging.getLogger(__name__)

COMPONENT_KEYS: tuple[str, ...] = ("shop", "search", "docs", "calls")
COMPONENT_LABELS: dict[str, str] = {
    "shop": "Shop",
    "search": "Suche",
    "docs": "Dokumente",
    "calls": "Anrufe",
}
#: Modulziel -> Wartungskomponente. Modulziele tragen stabile ``module:*``-Keys,
#: die Komponenten dagegen kurze Namen; ohne dieses Mapping wuerden Alarme,
#: Proben und Rollups die falsche Komponente auswerten.
TARGET_COMPONENT_KEYS: dict[str, str] = {
    "module:shop": "shop",
    "module:search": "search",
    "module:docs_collab": "docs",
    "module:calls_livekit": "calls",
}


def component_key_for_target_key(target_key: str | None) -> str | None:
    """Liefert den Wartungskomponenten-Schluessel zu einem Zielschluessel."""
    key = (target_key or "").strip().lower()
    if not key:
        return None
    mapped = TARGET_COMPONENT_KEYS.get(key)
    if mapped is not None:
        return mapped
    if key.startswith("module:"):
        suffix = key.split(":", 1)[1]
        return suffix if suffix in COMPONENT_KEYS else None
    return None
PANEL_MAINTENANCE_DRAIN_REASON = "panel_maintenance"
PANEL_DRAIN_TTL_SECONDS = drain_service.MAX_DRAIN_TTL_SECONDS

_PANEL_CACHE_TTL_SECONDS = 2.0
_PANEL_INACTIVE_CACHE_TTL_SECONDS = 30.0
_panel_cache_lock = threading.Lock()
_panel_cache: dict[str, Any] = {"expires": 0.0, "value": None, "drain_active": None}
_ANY_USER = object()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _to_utc(value).isoformat().replace("+00:00", "Z")


def invalidate_panel_cache() -> None:
    with _panel_cache_lock:
        _panel_cache["expires"] = 0.0
        _panel_cache["value"] = None
        _panel_cache["drain_active"] = None


def _is_panel_drain_active() -> bool:
    drain = drain_service.read_drain_state()
    return bool(drain and drain.get("reason") == PANEL_MAINTENANCE_DRAIN_REASON)


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message},
    )


def _clean_text(value: str | None, *, max_length: int) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise _error(422, "maintenance_text_too_long", f"Text darf hoechstens {max_length} Zeichen haben")
    return cleaned


def _require_switch(db: Session, *, operator: bool) -> None:
    if operator:
        if not monitoring_operator_enabled(db=db):
            raise _error(
                409,
                "monitoring_operator_disabled",
                "Betreiber-Monitoring ist deaktiviert",
            )
    else:
        if not monitoring_customer_enabled(db=db):
            raise _error(
                409,
                "monitoring_customer_disabled",
                "Kunden-Monitoring ist deaktiviert",
            )


def _active_query(db: Session, scope: str, now: datetime):
    return db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.scope == scope,
        MonitoringMaintenanceWindow.status == "active",
        MonitoringMaintenanceWindow.starts_at <= now,
        or_(
            MonitoringMaintenanceWindow.ends_at.is_(None),
            MonitoringMaintenanceWindow.ends_at > now,
        ),
    )


def active_maintenance_for_server(db: Session, server_id: int, now: datetime | None = None):
    return _active_query(db, "server", _to_utc(now) or _now()).filter(
        MonitoringMaintenanceWindow.server_id == server_id
    ).order_by(MonitoringMaintenanceWindow.id.desc()).first()


def active_maintenance_for_node(db: Session, node_id: int, now: datetime | None = None):
    return _active_query(db, "node", _to_utc(now) or _now()).filter(
        MonitoringMaintenanceWindow.node_id == node_id
    ).order_by(MonitoringMaintenanceWindow.id.desc()).first()


def active_maintenance_for_component(db: Session, component_key: str, now: datetime | None = None):
    key = str(component_key or "").strip().lower()
    return _active_query(db, "component", _to_utc(now) or _now()).filter(
        MonitoringMaintenanceWindow.component_key == key
    ).order_by(MonitoringMaintenanceWindow.id.desc()).first()


def active_maintenance_for_panel(db: Session, now: datetime | None = None):
    return _active_query(db, "panel", _to_utc(now) or _now()).order_by(
        MonitoringMaintenanceWindow.id.desc()
    ).first()


def is_node_in_maintenance(db: Session, node_id: int, now: datetime | None = None) -> bool:
    check_now = _to_utc(now) or _now()
    window = active_maintenance_for_node(db, node_id, check_now)
    if isinstance(window, MonitoringMaintenanceWindow):
        return True
    node = db.get(Node, node_id)
    return isinstance(node, Node) and node.status == "maintenance"


def is_server_in_maintenance(db: Session, server_id: int, now: datetime | None = None) -> bool:
    check_now = _to_utc(now) or _now()
    window = active_maintenance_for_server(db, server_id, check_now)
    if isinstance(window, MonitoringMaintenanceWindow):
        return True
    server = db.get(Server, server_id)
    if isinstance(server, Server) and server.node_id:
        return is_node_in_maintenance(db, server.node_id, check_now)
    return False


def is_component_in_maintenance(db: Session, component_key: str, now: datetime | None = None) -> bool:
    return isinstance(active_maintenance_for_component(db, component_key, now), MonitoringMaintenanceWindow)


PANEL_MAINTENANCE_ACCESS_PERMISSIONS: tuple[str, ...] = (
    "monitoring.operator.manage",
    "panel.maintenance.access",
)


def has_panel_maintenance_access(db: Session, user: User) -> bool:
    """Einheitliche Regel fuer Zugriff waehrend und Beenden einer Panel-Wartung."""
    from services.permission_service import has_global_permission

    return any(
        has_global_permission(db, user, key)
        for key in PANEL_MAINTENANCE_ACCESS_PERMISSIONS
    )


def window_active_at(window: MonitoringMaintenanceWindow, at: datetime) -> bool:
    """Prueft, ob ein Wartungsfenster zum Zeitpunkt ``at`` wirksam ist."""
    if window.status not in ("scheduled", "active"):
        return False
    point = _to_utc(at) or _now()
    starts = _to_utc(window.starts_at)
    ends = _to_utc(window.ends_at)
    if starts is None or starts > point:
        return False
    return ends is None or ends > point


def _resolve_target_node_id(db: Session | None, target: Any | None) -> int | None:
    if target is None:
        return None
    if getattr(target, "node_id", None) is not None:
        return int(target.node_id)
    server_id = getattr(target, "server_id", None)
    if db is not None and server_id is not None:
        server = db.get(Server, int(server_id))
        if server is not None and server.node_id is not None:
            return int(server.node_id)
    return None


def window_matches_target(
    window: MonitoringMaintenanceWindow,
    *,
    target: Any | None = None,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
    db: Session | None = None,
) -> bool:
    """Zentrales Wartungs-Praedikat fuer Alerts, Probes, Rollups und Statusseiten."""
    if window.scope == "panel":
        return True
    if window.scope == "server":
        sid = (
            server_id
            if server_id is not None
            else (getattr(target, "server_id", None) if target is not None else None)
        )
        return sid is not None and window.server_id == sid
    if window.scope == "node":
        nid = (
            node_id
            if node_id is not None
            else _resolve_target_node_id(db, target)
        )
        return nid is not None and window.node_id == nid
    if window.scope == "component":
        component = (window.component_key or "").strip().lower()
        if not component:
            return False
        if component_key is not None:
            return component == component_key.strip().lower()
        if target is None:
            return False
        mapped = component_key_for_target_key(getattr(target, "target_key", None))
        if mapped is not None:
            return component == mapped.strip().lower()
        if getattr(target, "probe_type", None) == "module_check":
            return component in {
                (getattr(target, "target_host", None) or "").strip().lower(),
                (getattr(target, "name", None) or "").strip().lower(),
            }
        return False
    return False


def matching_windows_for_target(
    db: Session,
    *,
    target: Any | None = None,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
    at: datetime | None = None,
    range_start: datetime | None = None,
    range_end: datetime | None = None,
) -> list[MonitoringMaintenanceWindow]:
    """Liefert alle wirksamen Wartungsfenster fuer ein Ziel (Punkt- oder Zeitfensterabfrage)."""
    query = db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.status.in_(("scheduled", "active"))
    )
    if at is not None:
        point = _to_utc(at) or _now()
        query = query.filter(
            MonitoringMaintenanceWindow.starts_at <= point,
            (MonitoringMaintenanceWindow.ends_at.is_(None))
            | (MonitoringMaintenanceWindow.ends_at > point),
        )
    elif range_start is not None and range_end is not None:
        start_utc = _to_utc(range_start) or _now()
        end_utc = _to_utc(range_end) or _now()
        query = query.filter(
            MonitoringMaintenanceWindow.starts_at < end_utc,
            (MonitoringMaintenanceWindow.ends_at.is_(None))
            | (MonitoringMaintenanceWindow.ends_at > start_utc),
        )
    resolved_node_id = (
        node_id if node_id is not None else _resolve_target_node_id(db, target)
    )
    windows = query.order_by(MonitoringMaintenanceWindow.id.asc()).all()
    return [
        w
        for w in windows
        if window_matches_target(
            w,
            target=target,
            server_id=server_id,
            node_id=resolved_node_id,
            component_key=component_key,
            db=db,
        )
    ]


def is_panel_in_maintenance(db: Session, now: datetime | None = None) -> bool:
    return isinstance(active_maintenance_for_panel(db, now), MonitoringMaintenanceWindow)


def _serialize_window(window: MonitoringMaintenanceWindow, *, include_operator_note: bool = False) -> dict[str, Any]:
    now = _now()
    starts_at = _to_utc(window.starts_at)
    ends_at = _to_utc(window.ends_at)
    active = (
        window.status == "active"
        and starts_at is not None
        and starts_at <= now
        and (ends_at is None or ends_at > now)
    )
    payload: dict[str, Any] = {
        "id": window.id,
        "scope": window.scope,
        "status": window.status,
        "active": active,
        "title": window.title,
        "public_reason": window.public_reason,
        "starts_at": _iso(window.starts_at),
        "ends_at": _iso(window.ends_at),
        "restart_on_end": bool(window.restart_on_end),
        "shutdown_servers": bool(window.shutdown_servers),
        "server_id": window.server_id,
        "node_id": window.node_id,
        "component_key": window.component_key,
        "user_id": window.user_id,
        "created_by_user_id": window.created_by_user_id,
        "created_at": _iso(window.created_at),
        "updated_at": _iso(window.updated_at),
    }
    if include_operator_note:
        payload["operator_note"] = window.operator_note
    return payload


def serialize_window_for_response(
    window: MonitoringMaintenanceWindow,
    *,
    operator: bool = False,
    can_end: bool | None = None,
) -> dict[str, Any]:
    payload = _serialize_window(window, include_operator_note=operator)
    if can_end is not None:
        payload["can_end"] = bool(can_end)
    return payload


def _ensure_target_available(
    db: Session,
    *,
    scope: str,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
    now: datetime,
) -> None:
    busy = False
    if scope == "server" and server_id is not None:
        busy = is_server_in_maintenance(db, server_id, now)
    elif scope == "node" and node_id is not None:
        busy = is_node_in_maintenance(db, node_id, now)
    elif scope == "component" and component_key is not None:
        busy = is_component_in_maintenance(db, component_key, now)
    elif scope == "panel":
        busy = is_panel_in_maintenance(db, now)
    if busy:
        raise _error(409, "maintenance_window_conflict", "Ziel ist bereits in Wartung")


def _ensure_no_overlap(
    db: Session,
    *,
    scope: str,
    starts_at: datetime,
    ends_at: datetime | None,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
    exclude_id: int | None = None,
) -> None:
    query = db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.scope == scope,
        MonitoringMaintenanceWindow.status.in_(("scheduled", "active")),
    )
    if exclude_id is not None:
        query = query.filter(MonitoringMaintenanceWindow.id != exclude_id)
    if scope == "server":
        query = query.filter(MonitoringMaintenanceWindow.server_id == server_id)
    elif scope == "node":
        query = query.filter(MonitoringMaintenanceWindow.node_id == node_id)
    elif scope == "component":
        query = query.filter(MonitoringMaintenanceWindow.component_key == component_key)
    for existing in query.all():
        existing_start = _to_utc(existing.starts_at)
        existing_end = _to_utc(existing.ends_at)
        if existing_end is not None and existing_end <= starts_at:
            continue
        if ends_at is not None and existing_start is not None and existing_start >= ends_at:
            continue
        raise _error(409, "maintenance_window_conflict", "Ueberschneidendes Wartungsfenster vorhanden")


def _operation_id(window: MonitoringMaintenanceWindow, server_id: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"msm:maintenance:{window.id}:{server_id}"))


def _stop_server_for_maintenance(db: Session, server: Server) -> None:
    from services.server_lifecycle_service import queue_lifecycle_operation, sync_desired_state_to_agent

    needs_stop = (
        server.status not in ("stopped", "error", "awaiting_files")
        or server.desired_power_state != "stopped"
    )
    if needs_stop:
        try:
            queue_lifecycle_operation(db, server, "stop")
            return
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            # Bereits ein Lifecycle-Job aktiv: gewuenschten Zustand trotzdem
            # setzen und den Wartungszustand synchronisieren.
    set_desired_power_state(db, server, "stopped")
    sync_desired_state_to_agent(db, server)


def _refresh_server_maintenance_state(
    db: Session,
    server: Server,
    *,
    stop: bool = False,
    now: datetime | None = None,
) -> None:
    from services.server_lifecycle_service import sync_desired_state_to_agent

    check_now = _to_utc(now) or _now()
    window = active_maintenance_for_server(db, server.id, check_now)
    reason = "maintenance"
    if window is None and server.node_id:
        window = active_maintenance_for_node(db, server.node_id, check_now)
        reason = "node_maintenance"
    changed = False
    if window is not None:
        changed = set_guardian_maintenance(
            db,
            server,
            operation_id=_operation_id(window, server.id),
            reason=reason,
            ends_at=window.ends_at,
        )
    else:
        changed = clear_guardian_maintenance(db, server)
    if stop and window is not None:
        _stop_server_for_maintenance(db, server)
        return
    if changed or window is None:
        sync_desired_state_to_agent(db, server)


def _notify_maintenance(db: Session, window: MonitoringMaintenanceWindow, *, started: bool) -> None:
    try:
        from services import monitoring_alert_service

        if started:
            delivery_ids = monitoring_alert_service.notify_maintenance_started(db, window)
        else:
            delivery_ids = monitoring_alert_service.notify_maintenance_ended(db, window)
        if delivery_ids:
            monitoring_alert_service.schedule_deliveries(delivery_ids)
    except Exception as exc:  # noqa: BLE001 - Hinweise duerfen Wartung nicht blockieren
        logger.warning(
            "Wartungsmeldung fuer Fenster %s fehlgeschlagen (%s)",
            window.id,
            type(exc).__name__,
        )
        db.rollback()


def _activate_window(
    db: Session,
    window: MonitoringMaintenanceWindow,
    *,
    now: datetime | None = None,
) -> None:
    window.status = "active"
    db.commit()
    db.refresh(window)
    check_now = _to_utc(now) or _now()

    if window.scope == "server" and window.server_id is not None:
        server = db.get(Server, window.server_id)
        if server is not None:
            _refresh_server_maintenance_state(db, server, stop=True, now=check_now)
    elif window.scope == "node" and window.node_id is not None:
        node = db.get(Node, window.node_id)
        if node is not None:
            node.status = "maintenance"
            db.commit()
        servers = db.query(Server).filter(Server.node_id == window.node_id).all()
        for server in servers:
            _refresh_server_maintenance_state(
                db, server, stop=bool(window.shutdown_servers), now=check_now
            )
    elif window.scope == "component":
        pass
    elif window.scope == "panel":
        drain_service.enable_drain(
            reason=PANEL_MAINTENANCE_DRAIN_REASON,
            ttl_seconds=PANEL_DRAIN_TTL_SECONDS,
        )
        invalidate_panel_cache()
    _notify_maintenance(db, window, started=True)


def _start_server_after_maintenance(db: Session, server: Server) -> None:
    from services.server_lifecycle_service import queue_lifecycle_operation

    if getattr(server, "is_deactivated", False):
        return
    try:
        queue_lifecycle_operation(db, server, "start")
    except HTTPException as exc:
        logger.warning(
            "Wartungsende: Start fuer Server %s uebersprungen (code=%s)",
            server.id,
            exc.status_code,
        )


def _audit_maintenance_action(
    db: Session,
    action: str,
    window: MonitoringMaintenanceWindow,
    *,
    actor_user_id: int | None,
    origin: str = "direct",
    extra: dict[str, Any] | None = None,
) -> None:
    from services import audit_service

    details: dict[str, Any] = {
        "scope": window.scope,
        "operator": window.user_id is None,
    }
    for field_name in ("server_id", "node_id", "component_key"):
        value = getattr(window, field_name)
        if value is not None:
            details[field_name] = value
    if extra:
        details.update(extra)
    audit_service.record_privileged_action(
        db,
        user_id=actor_user_id,
        action=action,
        target_type="monitoring_maintenance_window",
        target_id=window.id,
        details=details,
        origin=origin if actor_user_id is not None else "system",
        commit=False,
    )


def _end_window(
    db: Session,
    window: MonitoringMaintenanceWindow,
    *,
    restart: bool = False,
    restart_servers: bool = False,
    now: datetime | None = None,
    actor_user_id: int | None = None,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    if window.status == "scheduled":
        window.status = "cancelled"
        db.flush()
        _audit_maintenance_action(
            db,
            "monitoring.maintenance.cancel",
            window,
            actor_user_id=actor_user_id,
            origin=origin,
        )
        db.commit()
        db.refresh(window)
        return window
    if window.status != "active":
        raise _error(409, "maintenance_window_not_active", "Wartungsfenster ist nicht aktiv")

    scope = window.scope
    server_id = window.server_id
    node_id = window.node_id
    check_now = _to_utc(now) or _now()
    window.status = "ended"
    db.flush()
    _audit_maintenance_action(
        db,
        "monitoring.maintenance.end",
        window,
        actor_user_id=actor_user_id,
        origin=origin,
        extra={"restart": bool(restart), "restart_servers": bool(restart_servers)},
    )
    db.commit()
    db.refresh(window)

    if scope == "server" and server_id is not None:
        server = db.get(Server, server_id)
        if server is not None:
            _refresh_server_maintenance_state(db, server, now=check_now)
            if restart and not is_server_in_maintenance(db, server.id, check_now):
                _start_server_after_maintenance(db, server)
    elif scope == "node" and node_id is not None:
        node = db.get(Node, node_id)
        if node is not None and node.status == "maintenance":
            node.status = "unknown"
            db.commit()
        servers = db.query(Server).filter(Server.node_id == node_id).all()
        for server in servers:
            _refresh_server_maintenance_state(db, server, now=check_now)
            if restart_servers and not is_server_in_maintenance(db, server.id, check_now):
                _start_server_after_maintenance(db, server)
    elif scope == "panel":
        state = drain_service.read_drain_state()
        if state and state.get("reason") == PANEL_MAINTENANCE_DRAIN_REASON:
            drain_service.disable_drain()
        invalidate_panel_cache()
    _notify_maintenance(db, window, started=False)
    return window


def start_server_maintenance(
    db: Session,
    *,
    server: Server,
    user: User,
    title: str | None = None,
    public_reason: str | None = None,
    ends_at: datetime | None = None,
    restart_on_end: bool = False,
    operator: bool = False,
    operator_note: str | None = None,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    _require_switch(db, operator=operator)
    now = _now()
    ends = _to_utc(ends_at)
    if ends is not None and ends <= now:
        raise _error(400, "maintenance_invalid_range", "Endzeit muss in der Zukunft liegen")
    _ensure_target_available(db, scope="server", server_id=server.id, now=now)
    _ensure_no_overlap(
        db,
        scope="server",
        starts_at=now,
        ends_at=ends,
        server_id=server.id,
    )
    clean_title = _clean_text(title, max_length=160) or f"Wartung {server.name}"
    window = MonitoringMaintenanceWindow(
        scope="server",
        user_id=None if operator else user.id,
        server_id=server.id,
        title=clean_title,
        public_reason=_clean_text(public_reason, max_length=500),
        operator_note=_clean_text(operator_note, max_length=500) if operator else None,
        starts_at=now,
        ends_at=ends,
        status="active",
        restart_on_end=bool(restart_on_end),
        shutdown_servers=False,
        created_by_user_id=user.id,
    )
    db.add(window)
    db.flush()
    _audit_maintenance_action(
        db,
        "monitoring.maintenance.start",
        window,
        actor_user_id=user.id,
        origin=origin,
    )
    db.commit()
    db.refresh(window)
    _activate_window(db, window)
    db.refresh(window)
    return window


def schedule_server_maintenance(
    db: Session,
    *,
    server: Server,
    user: User,
    starts_at: datetime,
    ends_at: datetime | None = None,
    title: str | None = None,
    public_reason: str | None = None,
    restart_on_end: bool = False,
    operator: bool = False,
    operator_note: str | None = None,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    _require_switch(db, operator=operator)
    now = _now()
    starts = _to_utc(starts_at)
    ends = _to_utc(ends_at)
    if starts is None or starts <= now:
        raise _error(400, "maintenance_invalid_range", "Startzeit muss in der Zukunft liegen")
    if ends is not None and ends <= starts:
        raise _error(400, "maintenance_invalid_range", "Endzeit muss nach der Startzeit liegen")
    _ensure_no_overlap(
        db,
        scope="server",
        starts_at=starts,
        ends_at=ends,
        server_id=server.id,
    )
    clean_title = _clean_text(title, max_length=160) or f"Geplante Wartung {server.name}"
    window = MonitoringMaintenanceWindow(
        scope="server",
        user_id=None if operator else user.id,
        server_id=server.id,
        title=clean_title,
        public_reason=_clean_text(public_reason, max_length=500),
        operator_note=_clean_text(operator_note, max_length=500) if operator else None,
        starts_at=starts,
        ends_at=ends,
        status="scheduled",
        restart_on_end=bool(restart_on_end),
        shutdown_servers=False,
        created_by_user_id=user.id,
    )
    db.add(window)
    db.flush()
    _audit_maintenance_action(
        db,
        "monitoring.maintenance.schedule",
        window,
        actor_user_id=user.id,
        origin=origin,
    )
    db.commit()
    db.refresh(window)
    return window


def _start_operator_scope(
    db: Session,
    *,
    scope: str,
    user: User,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
    title: str | None = None,
    public_reason: str | None = None,
    operator_note: str | None = None,
    ends_at: datetime | None = None,
    restart_on_end: bool = False,
    shutdown_servers: bool = False,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    _require_switch(db, operator=True)
    now = _now()
    ends = _to_utc(ends_at)
    if ends is not None and ends <= now:
        raise _error(400, "maintenance_invalid_range", "Endzeit muss in der Zukunft liegen")
    _ensure_target_available(
        db,
        scope=scope,
        server_id=server_id,
        node_id=node_id,
        component_key=component_key,
        now=now,
    )
    _ensure_no_overlap(
        db,
        scope=scope,
        starts_at=now,
        ends_at=ends,
        server_id=server_id,
        node_id=node_id,
        component_key=component_key,
    )
    default_title = {
        "server": "Betreiber-Wartung",
        "node": "Node-Wartung",
        "component": f"Wartung {COMPONENT_LABELS.get(str(component_key), component_key)}",
        "panel": "Panel-Wartung",
    }[scope]
    window = MonitoringMaintenanceWindow(
        scope=scope,
        user_id=None,
        server_id=server_id,
        node_id=node_id,
        component_key=component_key,
        title=_clean_text(title, max_length=160) or default_title,
        public_reason=_clean_text(public_reason, max_length=500),
        operator_note=_clean_text(operator_note, max_length=500),
        starts_at=now,
        ends_at=ends,
        status="active",
        restart_on_end=bool(restart_on_end),
        shutdown_servers=bool(shutdown_servers) if scope == "node" else False,
        created_by_user_id=user.id,
    )
    db.add(window)
    db.flush()
    _audit_maintenance_action(
        db,
        "monitoring.maintenance.start",
        window,
        actor_user_id=user.id,
        origin=origin,
    )
    db.commit()
    db.refresh(window)
    _activate_window(db, window)
    db.refresh(window)
    return window


def start_operator_server_maintenance(
    db: Session,
    *,
    server: Server,
    user: User,
    title: str | None = None,
    public_reason: str | None = None,
    operator_note: str | None = None,
    ends_at: datetime | None = None,
    restart_on_end: bool = False,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    return start_server_maintenance(
        db,
        server=server,
        user=user,
        title=title or f"Betreiber-Wartung {server.name}",
        public_reason=public_reason,
        ends_at=ends_at,
        restart_on_end=restart_on_end,
        operator=True,
        operator_note=operator_note,
        origin=origin,
    )


def validate_component(component_key: str) -> str:
    key = str(component_key or "").strip().lower()
    if key not in COMPONENT_KEYS:
        raise _error(400, "maintenance_unknown_component", "Unbekannte Komponente")
    return key


def start_node_maintenance(
    db: Session,
    *,
    node: Node,
    user: User,
    title: str | None = None,
    public_reason: str | None = None,
    operator_note: str | None = None,
    ends_at: datetime | None = None,
    shutdown_servers: bool = False,
    restart_on_end: bool = False,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    return _start_operator_scope(
        db,
        scope="node",
        user=user,
        node_id=node.id,
        title=title or f"Node-Wartung {node.name}",
        public_reason=public_reason,
        operator_note=operator_note,
        ends_at=ends_at,
        restart_on_end=restart_on_end,
        shutdown_servers=shutdown_servers,
        origin=origin,
    )


def start_component_maintenance(
    db: Session,
    *,
    component_key: str,
    user: User,
    title: str | None = None,
    public_reason: str | None = None,
    operator_note: str | None = None,
    ends_at: datetime | None = None,
    restart_on_end: bool = False,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    key = validate_component(component_key)
    return _start_operator_scope(
        db,
        scope="component",
        user=user,
        component_key=key,
        title=title,
        public_reason=public_reason,
        operator_note=operator_note,
        ends_at=ends_at,
        restart_on_end=restart_on_end,
        origin=origin,
    )


def start_panel_maintenance(
    db: Session,
    *,
    user: User,
    title: str | None = None,
    public_reason: str | None = None,
    operator_note: str | None = None,
    ends_at: datetime | None = None,
    restart_on_end: bool = False,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    return _start_operator_scope(
        db,
        scope="panel",
        user=user,
        title=title,
        public_reason=public_reason,
        operator_note=operator_note,
        ends_at=ends_at,
        restart_on_end=restart_on_end,
        origin=origin,
    )


def _schedule_operator_scope(
    db: Session,
    *,
    scope: str,
    user: User,
    starts_at: datetime,
    ends_at: datetime | None = None,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
    title: str | None = None,
    public_reason: str | None = None,
    operator_note: str | None = None,
    restart_on_end: bool = False,
    shutdown_servers: bool = False,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    _require_switch(db, operator=True)
    now = _now()
    starts = _to_utc(starts_at)
    ends = _to_utc(ends_at)
    if starts is None or starts <= now:
        raise _error(400, "maintenance_invalid_range", "Startzeit muss in der Zukunft liegen")
    if ends is not None and ends <= starts:
        raise _error(400, "maintenance_invalid_range", "Endzeit muss nach der Startzeit liegen")
    _ensure_no_overlap(
        db,
        scope=scope,
        starts_at=starts,
        ends_at=ends,
        server_id=server_id,
        node_id=node_id,
        component_key=component_key,
    )
    default_title = {
        "server": "Geplante Betreiber-Wartung",
        "node": "Geplante Node-Wartung",
        "component": f"Geplante Wartung {COMPONENT_LABELS.get(str(component_key), component_key)}",
        "panel": "Geplante Panel-Wartung",
    }[scope]
    window = MonitoringMaintenanceWindow(
        scope=scope,
        user_id=None,
        server_id=server_id,
        node_id=node_id,
        component_key=component_key,
        title=_clean_text(title, max_length=160) or default_title,
        public_reason=_clean_text(public_reason, max_length=500),
        operator_note=_clean_text(operator_note, max_length=500),
        starts_at=starts,
        ends_at=ends,
        status="scheduled",
        restart_on_end=bool(restart_on_end),
        shutdown_servers=bool(shutdown_servers) if scope == "node" else False,
        created_by_user_id=user.id,
    )
    db.add(window)
    db.flush()
    _audit_maintenance_action(
        db,
        "monitoring.maintenance.schedule",
        window,
        actor_user_id=user.id,
        origin=origin,
    )
    db.commit()
    db.refresh(window)
    return window


def schedule_node_maintenance(
    db: Session, *, node: Node, user: User, starts_at: datetime, ends_at: datetime | None = None, **kwargs: Any
) -> MonitoringMaintenanceWindow:
    return _schedule_operator_scope(
        db,
        scope="node",
        user=user,
        starts_at=starts_at,
        ends_at=ends_at,
        node_id=node.id,
        **kwargs,
    )


def schedule_component_maintenance(
    db: Session, *, component_key: str, user: User, starts_at: datetime, ends_at: datetime | None = None, **kwargs: Any
) -> MonitoringMaintenanceWindow:
    key = validate_component(component_key)
    return _schedule_operator_scope(
        db,
        scope="component",
        user=user,
        starts_at=starts_at,
        ends_at=ends_at,
        component_key=key,
        **kwargs,
    )


def schedule_panel_maintenance(
    db: Session, *, user: User, starts_at: datetime, ends_at: datetime | None = None, **kwargs: Any
) -> MonitoringMaintenanceWindow:
    return _schedule_operator_scope(
        db,
        scope="panel",
        user=user,
        starts_at=starts_at,
        ends_at=ends_at,
        **kwargs,
    )


def find_open_window(
    db: Session,
    *,
    scope: str,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
    user_id: Any = _ANY_USER,
) -> MonitoringMaintenanceWindow | None:
    """Aktives Fenster bevorzugt, sonst das naechste geplante fuer das Ziel.

    ``user_id=None`` beschraenkt auf Betreiberfenster, eine Kontokennung auf
    die Fenster dieses Kunden; ohne Angabe bleibt der Filter offen.
    """
    query = db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.scope == scope,
        MonitoringMaintenanceWindow.status.in_(("active", "scheduled")),
    )
    if server_id is not None:
        query = query.filter(MonitoringMaintenanceWindow.server_id == server_id)
    if node_id is not None:
        query = query.filter(MonitoringMaintenanceWindow.node_id == node_id)
    if component_key is not None:
        query = query.filter(MonitoringMaintenanceWindow.component_key == component_key)
    if user_id is not _ANY_USER:
        if user_id is None:
            query = query.filter(MonitoringMaintenanceWindow.user_id.is_(None))
        else:
            query = query.filter(MonitoringMaintenanceWindow.user_id == user_id)
    rows = query.order_by(MonitoringMaintenanceWindow.id.desc()).all()
    active = next((row for row in rows if row.status == "active"), None)
    if active is not None:
        return active
    now = _now()
    return next(
        (
            row
            for row in rows
            if row.status == "scheduled" and row.starts_at is not None and _to_utc(row.starts_at) > now
        ),
        None,
    )


def end_server_maintenance(
    db: Session,
    *,
    server: Server,
    restart: bool = False,
    user_id: Any = _ANY_USER,
    actor_user_id: int | None = None,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    window = find_open_window(db, scope="server", server_id=server.id, user_id=user_id)
    if window is None:
        raise _error(404, "maintenance_window_not_found", "Kein aktives Wartungsfenster gefunden")
    _require_switch(db, operator=window.user_id is None)
    return _end_window(
        db,
        window,
        restart=restart,
        actor_user_id=actor_user_id,
        origin=origin,
    )


def end_window_by_id(
    db: Session,
    window_id: int,
    *,
    restart: bool = False,
    restart_servers: bool = False,
    actor_user_id: int | None = None,
    origin: str = "direct",
) -> MonitoringMaintenanceWindow:
    window = db.get(MonitoringMaintenanceWindow, window_id)
    if window is None:
        raise _error(404, "maintenance_window_not_found", "Wartungsfenster nicht gefunden")
    is_customer_window = window.scope == "server" and window.user_id is not None
    # Panel-Wartung muss auch bei ausgeschaltetem Betreiber-Monitoring endbar sein.
    if window.scope != "panel":
        _require_switch(db, operator=not is_customer_window)
    return _end_window(
        db,
        window,
        restart=restart,
        restart_servers=restart_servers,
        actor_user_id=actor_user_id,
        origin=origin,
    )


def list_windows(
    db: Session,
    *,
    server_id: int | None = None,
    scope: str | None = None,
    statuses: tuple[str, ...] | None = None,
    user_id: Any = _ANY_USER,
    limit: int = 100,
) -> list[MonitoringMaintenanceWindow]:
    query = db.query(MonitoringMaintenanceWindow)
    if server_id is not None:
        query = query.filter(MonitoringMaintenanceWindow.server_id == server_id)
    if scope is not None:
        query = query.filter(MonitoringMaintenanceWindow.scope == scope)
    if statuses:
        query = query.filter(MonitoringMaintenanceWindow.status.in_(statuses))
    if user_id is not _ANY_USER:
        if user_id is None:
            query = query.filter(MonitoringMaintenanceWindow.user_id.is_(None))
        else:
            query = query.filter(MonitoringMaintenanceWindow.user_id == user_id)
    return (
        query.order_by(MonitoringMaintenanceWindow.starts_at.desc(), MonitoringMaintenanceWindow.id.desc())
        .limit(max(1, min(int(limit), 500)))
        .all()
    )


def process_due_maintenance_windows(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Scheduler-Tick: faellige Fenster starten, abgelaufene beenden, Drain erneuern."""
    check_now = _to_utc(now) or _now()
    activated = 0
    ended = 0
    cancelled = 0
    panel_renewed = False

    due = (
        db.query(MonitoringMaintenanceWindow)
        .filter(
            MonitoringMaintenanceWindow.status == "scheduled",
            MonitoringMaintenanceWindow.starts_at <= check_now,
        )
        .order_by(MonitoringMaintenanceWindow.id.asc())
        .all()
    )
    for window in due:
        is_customer = window.scope == "server" and window.user_id is not None
        switch_on = (
            monitoring_customer_enabled(db=db)
            if is_customer
            else monitoring_operator_enabled(db=db)
        )
        if not switch_on:
            window.status = "cancelled"
            db.flush()
            _audit_maintenance_action(
                db,
                "monitoring.maintenance.cancel",
                window,
                actor_user_id=None,
                origin="system",
            )
            db.commit()
            cancelled += 1
            continue
        if window.scope == "server" and window.server_id is not None:
            if is_server_in_maintenance(db, window.server_id, check_now):
                continue
            try:
                _ensure_no_overlap(
                    db,
                    scope="server",
                    starts_at=window.starts_at,
                    ends_at=window.ends_at,
                    server_id=window.server_id,
                    exclude_id=window.id,
                )
            except HTTPException:
                continue
        _activate_window(db, window, now=check_now)
        _audit_maintenance_action(
            db,
            "monitoring.maintenance.start",
            window,
            actor_user_id=None,
            origin="system",
        )
        db.commit()
        activated += 1

    active_windows = (
        db.query(MonitoringMaintenanceWindow)
        .filter(MonitoringMaintenanceWindow.status == "active")
        .order_by(MonitoringMaintenanceWindow.id.asc())
        .all()
    )
    for window in active_windows:
        is_customer = window.scope == "server" and window.user_id is not None
        switch_on = (
            monitoring_customer_enabled(db=db)
            if is_customer
            else monitoring_operator_enabled(db=db)
        )
        expires = window.ends_at is not None and _to_utc(window.ends_at) <= check_now
        if switch_on and not expires:
            continue
        if not switch_on:
            # Schalter aus: laufende Wartung sauber beenden, ohne Server zu starten.
            try:
                _end_window(db, window, restart=False, now=check_now)
                ended += 1
            except Exception as exc:
                logger.warning("Wartungsfenster %s konnte nicht beendet werden: %s", window.id, exc)
                db.rollback()
            continue
        try:
            _end_window(
                db,
                window,
                restart=window.restart_on_end,
                restart_servers=window.scope == "node" and bool(window.restart_on_end),
                now=check_now,
            )
            ended += 1
        except Exception as exc:
            logger.warning("Wartungsfenster %s konnte nicht beendet werden: %s", window.id, exc)
            db.rollback()

    panel_active = active_maintenance_for_panel(db, check_now)
    if panel_active is not None:
        state = drain_service.read_drain_state()
        if not state or state.get("reason") != PANEL_MAINTENANCE_DRAIN_REASON:
            drain_service.enable_drain(
                reason=PANEL_MAINTENANCE_DRAIN_REASON,
                ttl_seconds=PANEL_DRAIN_TTL_SECONDS,
            )
        panel_renewed = True

    return {
        "activated": activated,
        "ended": ended,
        "cancelled": cancelled,
        "panel_renewed": panel_renewed,
    }


def _load_panel_maintenance_state(db: Session) -> dict[str, Any] | None:
    window = active_maintenance_for_panel(db)
    if window is None:
        return None
    now = _now()
    ends_at = _to_utc(window.ends_at)
    if ends_at is not None:
        retry_after = max(1, int((ends_at - now).total_seconds() + 0.999))
    else:
        retry_after = 300
    return {
        "active": True,
        "id": window.id,
        "title": window.title,
        "public_reason": window.public_reason,
        "starts_at": _iso(window.starts_at),
        "ends_at": _iso(window.ends_at),
        "retry_after_seconds": retry_after,
    }


def get_panel_maintenance_state(db: Session | None = None) -> dict[str, Any] | None:
    """Schneller Panel-Wartungsstatus (Cache mit Drain-Wechselerkennung) fuer die ASGI-Middleware."""
    drain_active = _is_panel_drain_active()
    now_mono = time.monotonic()
    with _panel_cache_lock:
        if (
            now_mono < float(_panel_cache["expires"])
            and _panel_cache["drain_active"] == drain_active
        ):
            return _panel_cache["value"]

    own_session = db is None
    session: Session | None = db
    try:
        if session is None:
            from database import SessionLocal

            session = SessionLocal()
        value = _load_panel_maintenance_state(session)
    except Exception as exc:
        logger.warning("Panel-Wartungsstatus konnte nicht gelesen werden: %s", exc)
        value = None
    finally:
        if own_session and session is not None:
            session.close()

    ttl = (
        _PANEL_CACHE_TTL_SECONDS
        if value is not None or drain_active
        else _PANEL_INACTIVE_CACHE_TTL_SECONDS
    )
    with _panel_cache_lock:
        _panel_cache["value"] = value
        _panel_cache["drain_active"] = drain_active
        _panel_cache["expires"] = time.monotonic() + ttl
    return value


def public_maintenance_entries(
    db: Session,
    *,
    now: datetime | None = None,
    include_scheduled: bool = True,
    customer_user_id: int | None = None,
) -> list[dict[str, Any]]:
    """Oeffentliche Wartungsdaten fuer Statusseiten (ohne Betreiber-Notizen).

    Kundenfenster (``scope == "server"`` mit ``user_id``) erscheinen nur, wenn
    ``customer_user_id`` das eigene Konto nennt; anonym bleiben sie draussen.
    """
    check_now = _to_utc(now) or _now()
    query = db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.status.in_(("active", "scheduled")),
        or_(
            MonitoringMaintenanceWindow.ends_at.is_(None),
            MonitoringMaintenanceWindow.ends_at > check_now,
        ),
    )
    visible = [
        MonitoringMaintenanceWindow.scope != "server",
        MonitoringMaintenanceWindow.user_id.is_(None),
    ]
    if customer_user_id is not None:
        visible.append(MonitoringMaintenanceWindow.user_id == customer_user_id)
    rows = (
        query.filter(or_(*visible))
        .order_by(MonitoringMaintenanceWindow.starts_at.asc())
        .all()
    )
    customer_on = monitoring_customer_enabled(db=db)
    operator_on = monitoring_operator_enabled(db=db)
    entries: list[dict[str, Any]] = []
    for window in rows:
        is_customer_window = window.scope == "server" and window.user_id is not None
        if is_customer_window and not customer_on:
            continue
        if not is_customer_window and not operator_on:
            continue
        starts_at = _to_utc(window.starts_at)
        if window.status == "active":
            if starts_at is not None and starts_at > check_now:
                continue
        elif not include_scheduled:
            continue
        elif starts_at is not None and starts_at <= check_now:
            continue
        entry: dict[str, Any] = {
            "id": window.id,
            "scope": window.scope,
            "status": window.status,
            "title": window.title,
            "public_reason": window.public_reason,
            "starts_at": _iso(window.starts_at),
            "ends_at": _iso(window.ends_at),
            "server_id": window.server_id,
            "node_id": window.node_id,
            "component_key": window.component_key,
        }
        if window.server_id is not None:
            server = db.get(Server, window.server_id)
            if server is not None:
                entry["server_name"] = server.name
        if window.node_id is not None:
            node = db.get(Node, window.node_id)
            if node is not None:
                entry["node_name"] = node.name
        entries.append(entry)
    return entries


def public_status_snapshot(
    db: Session, *, now: datetime | None = None, customer_user_id: int | None = None
) -> dict[str, Any]:
    """Kompakter Snapshot fuer 4.5 (Statusseiten) und Betreiber-Statusseite."""
    check_now = _to_utc(now) or _now()
    entries = public_maintenance_entries(
        db, now=check_now, include_scheduled=True, customer_user_id=customer_user_id
    )
    active = [item for item in entries if item["status"] == "active"]
    scheduled = [item for item in entries if item["status"] == "scheduled"]
    component_badges = {
        key: next(
            (
                item
                for item in active
                if item["scope"] == "component" and item.get("component_key") == key
            ),
            None,
        )
        for key in COMPONENT_KEYS
    }
    panel_state = get_panel_maintenance_state(db)
    return {
        "active": active,
        "scheduled": scheduled,
        "component_badges": component_badges,
        "panel": panel_state,
        "nodes_in_maintenance": [
            {
                "node_id": item["node_id"],
                "node_name": item.get("node_name"),
                "title": item["title"],
                "ends_at": item["ends_at"],
            }
            for item in active
            if item["scope"] == "node"
        ],
    }


def operator_maintenance_overview(db: Session) -> dict[str, Any]:
    """Daten fuer die Betreiber-Statusseite und das Betreiber-Panel."""
    windows = list_windows(
        db,
        statuses=("active", "scheduled"),
        limit=200,
    )
    drain_state = drain_service.read_drain_state()
    component_states = {
        key: (active_maintenance_for_component(db, key) is not None)
        for key in COMPONENT_KEYS
    }
    return {
        "servers": [
            {
                "id": server.id,
                "name": server.name,
                "status": server.status,
                "node_id": server.node_id,
            }
            for server in db.query(Server).order_by(Server.id.asc()).all()
        ],
        "nodes": [
            {
                "id": node.id,
                "name": node.name,
                "status": node.status or "unknown",
            }
            for node in db.query(Node).order_by(Node.id.asc()).all()
        ],
        "windows": [_serialize_window(window, include_operator_note=True) for window in windows],
        "public_status": public_status_snapshot(db),
        "panel_maintenance": get_panel_maintenance_state(db),
        "panel_drain": drain_state,
        "components": [
            {
                "key": key,
                "label": COMPONENT_LABELS[key],
                "maintenance": component_states[key],
                "window": _serialize_window(
                    active_maintenance_for_component(db, key), include_operator_note=True
                )
                if component_states[key]
                else None,
            }
            for key in COMPONENT_KEYS
        ],
        "maintenance_status": {
            "panel": is_panel_in_maintenance(db),
            "components": component_states,
        },
    }
