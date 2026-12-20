"""KI-Wartungswerkzeuge: Vorschlag und Ausfuehrung (Phase 4.3).

Beide Schreibwerkzeuge tragen ``immer_bestaetigen=True`` und sind aus
Guardian-Heilung sowie geplanten Aufgaben ausgeschlossen. Die Ausfuehrung nutzt
dieselben Dienste wie die Panel-Endpunkte. Wiederholung gibt es im
Wartungsmodell (`MonitoringMaintenanceWindow`) nicht.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import MonitoringMaintenanceWindow, Node, Server, User
from services import monitoring_maintenance_service as maintenance
from services import permission_service
from services.ai_action_errors import AiActionStateError, AiActionValidationError
from services.ai_proposals.base import _AusfuehrungsRahmen, _Ausgefuehrt
from services.panel_settings_service import (
    PanelSettingsService,
    monitoring_customer_enabled,
    monitoring_operator_enabled,
)

_SERVER_KEYS = {
    "action", "window_id", "starts_at", "ends_at", "public_reason", "title",
    "restart", "restart_on_end", "create_calendar_event", "create_note",
}
_OPERATOR_KEYS = {
    "action", "scope", "server_id", "node_id", "component_key", "window_id",
    "starts_at", "ends_at", "public_reason", "operator_note", "title",
    "shutdown_servers", "restart", "restart_servers", "restart_on_end",
    "create_calendar_event", "create_note",
}
_VALID_ACTIONS = ("start", "schedule", "end", "cancel")
_VALID_SCOPES = ("server", "node", "component", "panel")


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


def _format_iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return _parse_or_utc(dt).isoformat().replace("+00:00", "Z")


def _parse_or_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _optional_text(value: Any, field: str, max_length: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AiActionValidationError(f"'{field}' muss Text sein")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise AiActionValidationError(f"'{field}' ist zu lang")
    return cleaned


def _bool(value: Any, field: str) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise AiActionValidationError(f"'{field}' muss true oder false sein")
    return value


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise AiActionValidationError(f"'{field}' fehlt oder ist ungueltig")
    return value


def _validate_time_range(
    action: str,
    raw_starts_at: Any,
    raw_ends_at: Any,
) -> tuple[str | None, str | None]:
    now = datetime.now(timezone.utc)
    starts_dt = _parse_iso_dt(raw_starts_at, "starts_at")
    ends_dt = _parse_iso_dt(raw_ends_at, "ends_at")
    if action == "schedule":
        if starts_dt is None:
            raise AiActionValidationError("'starts_at' ist bei action=schedule erforderlich")
        if starts_dt <= now:
            raise AiActionValidationError("'starts_at' muss in der Zukunft liegen")
        if ends_dt is not None and ends_dt <= starts_dt:
            raise AiActionValidationError("'ends_at' muss nach 'starts_at' liegen")
        return _format_iso_utc(starts_dt), _format_iso_utc(ends_dt)
    if action == "start":
        if starts_dt is not None:
            raise AiActionValidationError("'starts_at' ist nur bei action=schedule erlaubt")
        if ends_dt is not None and ends_dt <= now:
            raise AiActionValidationError("'ends_at' muss in der Zukunft liegen")
        return None, _format_iso_utc(ends_dt)
    return None, None


def _find_scheduled_window(
    db: Session,
    *,
    scope: str,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
    user_id: int | None,
) -> MonitoringMaintenanceWindow | None:
    query = db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.scope == scope,
        MonitoringMaintenanceWindow.status == "scheduled",
    )
    if server_id is not None:
        query = query.filter(MonitoringMaintenanceWindow.server_id == server_id)
    if node_id is not None:
        query = query.filter(MonitoringMaintenanceWindow.node_id == node_id)
    if component_key is not None:
        query = query.filter(MonitoringMaintenanceWindow.component_key == component_key)
    if user_id is None:
        query = query.filter(MonitoringMaintenanceWindow.user_id.is_(None))
    else:
        query = query.filter(MonitoringMaintenanceWindow.user_id == user_id)
    return query.order_by(MonitoringMaintenanceWindow.starts_at.asc(), MonitoringMaintenanceWindow.id.desc()).first()


def _create_optional_followups(
    db: Session,
    user: User,
    *,
    window_id: int,
    scope: str,
    title: str,
    public_reason: str | None,
    starts_at: datetime,
    ends_at: datetime | None,
    server_id: int | None,
    create_calendar_event: bool,
    create_note: bool,
) -> tuple[dict[str, Any], list[str]]:
    extra: dict[str, Any] = {}
    warnings: list[str] = []
    start_utc = _parse_or_utc(starts_at)
    end_utc = _parse_or_utc(ends_at) if ends_at is not None else start_utc + timedelta(hours=1)
    description = public_reason or f"Wartungsfenster #{window_id} ({scope})"

    if create_calendar_event:
        cal_on = PanelSettingsService.get("calendar_enabled", "true", db=db) != "false"
        if not cal_on:
            msg = "Wartung ausgefuehrt, Kalendereintrag uebersprungen: Kalendermodul ist deaktiviert."
            extra["calendar_event"] = {"created": False, "reason": "calendar_disabled"}
            warnings.append(msg)
        elif not permission_service.has_global_permission(db, user, "calendar.use"):
            msg = "Wartung ausgefuehrt, Kalendereintrag uebersprungen: Recht calendar.use fehlt."
            extra["calendar_event"] = {"created": False, "reason": "calendar_permission_missing"}
            warnings.append(msg)
        else:
            from services.calendar_service import CalendarService

            if scope == "server" and server_id is not None:
                event_type = "server"
                ev_server_id: int | None = server_id
            elif scope == "node":
                event_type = "node"
                ev_server_id = None
            elif user.is_owner or permission_service.has_global_permission(db, user, "nodes.manage"):
                event_type = "node"
                ev_server_id = None
            else:
                event_type = "personal"
                ev_server_id = None
            try:
                created = CalendarService.create_event(
                    db,
                    user=user,
                    title=title[:255],
                    start_time=start_utc.isoformat(),
                    end_time=end_utc.isoformat(),
                    description=description,
                    event_type=event_type,
                    server_id=ev_server_id,
                )
                extra["calendar_event"] = {
                    "created": True,
                    "event_id": created.get("event_id"),
                    "event_type": created.get("event_type", event_type),
                }
            except (ValueError, HTTPException) as exc:
                db.rollback()
                reason = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
                extra["calendar_event"] = {"created": False, "error": reason}
                warnings.append(
                    f"Wartung ausgefuehrt, aber Kalendereintrag konnte nicht angelegt werden: {reason}"
                )
            except Exception as exc:  # noqa: BLE001 - Wartung ist bereits aktiv/geplant
                db.rollback()
                err_name = type(exc).__name__
                extra["calendar_event"] = {"created": False, "error": err_name}
                warnings.append(
                    f"Wartung ausgefuehrt, aber Kalendereintrag ist fehlgeschlagen ({err_name})."
                )

    if create_note:
        notes_on = PanelSettingsService.get("notes_enabled", "true", db=db) != "false"
        if not notes_on:
            msg = "Wartung ausgefuehrt, Notiz uebersprungen: Notizmodul ist deaktiviert."
            extra["note"] = {"created": False, "reason": "notes_disabled"}
            warnings.append(msg)
        elif not permission_service.has_global_permission(db, user, "notes.use"):
            msg = "Wartung ausgefuehrt, Notiz uebersprungen: Recht notes.use fehlt."
            extra["note"] = {"created": False, "reason": "notes_permission_missing"}
            warnings.append(msg)
        else:
            from services.notes_service import NotesService

            content_lines = [
                f"Wartungsfenster #{window_id} ({scope})",
                f"Start: {_format_iso_utc(start_utc)}",
                f"Ende: {_format_iso_utc(end_utc) if ends_at is not None else 'offen'}",
            ]
            if public_reason:
                content_lines.append(f"Grund: {public_reason}")
            try:
                created_note = NotesService.create_note(
                    db,
                    user=user,
                    title=title[:200],
                    content="\n".join(content_lines),
                    category="maintenance",
                    note_type="personal",
                )
                extra["note"] = {
                    "created": True,
                    "note_uid": created_note.get("note_uid") or created_note.get("id"),
                }
            except (ValueError, HTTPException) as exc:
                db.rollback()
                reason = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
                extra["note"] = {"created": False, "error": reason}
                warnings.append(
                    f"Wartung ausgefuehrt, aber Notiz konnte nicht angelegt werden: {reason}"
                )
            except Exception as exc:  # noqa: BLE001 - Wartung ist bereits aktiv/geplant
                db.rollback()
                err_name = type(exc).__name__
                extra["note"] = {"created": False, "error": err_name}
                warnings.append(
                    f"Wartung ausgefuehrt, aber Notiz ist fehlgeschlagen ({err_name})."
                )

    return extra, warnings


def propose_server_maintenance_payload(
    db: Session, server: Server, rest: dict, *, user: User | None = None
) -> tuple[dict, dict]:
    if not monitoring_customer_enabled(db=db):
        raise AiActionValidationError("Kunden-Monitoring ist deaktiviert")
    unknown = sorted(set(rest) - _SERVER_KEYS)
    if unknown:
        raise AiActionValidationError(f"Wartungswerkzeug hat ungueltige Argumente: {', '.join(unknown)}")
    action = str(rest.get("action") or "").strip().lower()
    if action not in _VALID_ACTIONS:
        raise AiActionValidationError("'action' muss start, schedule, end oder cancel sein")
    starts_at, ends_at = _validate_time_range(action, rest.get("starts_at"), rest.get("ends_at"))
    public_reason = _optional_text(rest.get("public_reason"), "public_reason", 500)
    title = _optional_text(rest.get("title"), "title", 160)
    restart = _bool(rest.get("restart"), "restart")
    restart_on_end = _bool(rest.get("restart_on_end"), "restart_on_end")
    create_calendar_event = _bool(rest.get("create_calendar_event"), "create_calendar_event")
    create_note = _bool(rest.get("create_note"), "create_note")
    window_id = rest.get("window_id")
    if window_id is not None:
        window_id = _positive_int(window_id, "window_id")

    if action in ("start", "schedule"):
        payload: dict[str, Any] = {"action": action}
        if starts_at:
            payload["starts_at"] = starts_at
        if ends_at:
            payload["ends_at"] = ends_at
        if public_reason:
            payload["public_reason"] = public_reason
        if title:
            payload["title"] = title
        if restart_on_end:
            payload["restart_on_end"] = True
        if create_calendar_event:
            payload["create_calendar_event"] = True
        if create_note:
            payload["create_note"] = True
        preview: dict[str, Any] = {
            "operation": "server_maintenance",
            "action": action,
            "scope": "server",
            "target": server.name,
            "server_name": server.name,
            "current_status": server.status,
            "starts_at": starts_at,
            "ends_at": ends_at,
            "public_reason": public_reason,
            "restart_on_end": restart_on_end,
            "restart_required": False,
        }
        if create_calendar_event:
            preview["create_calendar_event"] = True
        if create_note:
            preview["create_note"] = True
    elif action == "cancel":
        owner_id = user.id if user is not None else None
        if window_id is not None:
            existing = db.get(MonitoringMaintenanceWindow, window_id)
            if (
                existing is None
                or existing.scope != "server"
                or existing.server_id != server.id
                or (owner_id is not None and existing.user_id != owner_id)
                or existing.user_id is None
            ):
                raise AiActionValidationError("Geplantes Wartungsfenster nicht gefunden")
            if existing.status != "scheduled":
                raise AiActionValidationError("Nur geplante Wartungsfenster koennen abgebrochen werden")
        else:
            existing = _find_scheduled_window(
                db, scope="server", server_id=server.id, user_id=owner_id
            )
            if existing is None:
                raise AiActionValidationError("Kein geplantes Wartungsfenster fuer diesen Server gefunden")
        payload = {"action": "cancel", "window_id": existing.id}
        preview = {
            "operation": "server_maintenance",
            "action": "cancel",
            "scope": "server",
            "target": server.name,
            "server_name": server.name,
            "window_id": existing.id,
            "starts_at": _format_iso_utc(existing.starts_at),
            "ends_at": _format_iso_utc(existing.ends_at),
            "restart_required": False,
        }
    else:
        payload = {"action": "end", "restart": restart}
        if window_id is not None:
            existing = db.get(MonitoringMaintenanceWindow, window_id)
            if (
                existing is None
                or existing.scope != "server"
                or existing.server_id != server.id
                or existing.user_id is None
                or (user is not None and existing.user_id != user.id)
            ):
                raise AiActionValidationError("Wartungsfenster nicht gefunden")
            payload["window_id"] = existing.id
            starts_prev = _format_iso_utc(existing.starts_at)
            ends_prev = _format_iso_utc(existing.ends_at)
            wid_prev = existing.id
        else:
            existing = maintenance.find_open_window(
                db,
                scope="server",
                server_id=server.id,
                user_id=user.id if user is not None else None,
            )
            starts_prev = _format_iso_utc(existing.starts_at) if existing else None
            ends_prev = _format_iso_utc(existing.ends_at) if existing else None
            wid_prev = existing.id if existing else None
        preview = {
            "operation": "server_maintenance",
            "action": "end",
            "scope": "server",
            "target": server.name,
            "server_name": server.name,
            "window_id": wid_prev,
            "starts_at": starts_prev,
            "ends_at": ends_prev,
            "current_status": server.status,
            "restart": restart,
            "restart_required": bool(restart),
        }
    return payload, preview


def propose_operator_maintenance_payload(
    db: Session, user: User, rest: dict
) -> tuple[dict, dict]:
    unknown = sorted(set(rest) - _OPERATOR_KEYS)
    if unknown:
        raise AiActionValidationError(f"Betreiber-Wartung hat ungueltige Argumente: {', '.join(unknown)}")
    action = str(rest.get("action") or "").strip().lower()
    scope = str(rest.get("scope") or "").strip().lower()
    if action not in _VALID_ACTIONS:
        raise AiActionValidationError("'action' muss start, schedule, end oder cancel sein")
    if scope not in _VALID_SCOPES:
        raise AiActionValidationError("'scope' muss server, node, component oder panel sein")

    is_panel_close = scope == "panel" and action in ("end", "cancel")
    if not is_panel_close and not monitoring_operator_enabled(db=db):
        raise AiActionValidationError("Betreiber-Monitoring ist deaktiviert")

    starts_at, ends_at = _validate_time_range(action, rest.get("starts_at"), rest.get("ends_at"))
    public_reason = _optional_text(rest.get("public_reason"), "public_reason", 500)
    operator_note = _optional_text(rest.get("operator_note"), "operator_note", 500)
    title = _optional_text(rest.get("title"), "title", 160)
    shutdown_servers = _bool(rest.get("shutdown_servers"), "shutdown_servers")
    restart = _bool(rest.get("restart"), "restart")
    restart_servers = _bool(rest.get("restart_servers"), "restart_servers")
    restart_on_end = _bool(rest.get("restart_on_end"), "restart_on_end")
    create_calendar_event = _bool(rest.get("create_calendar_event"), "create_calendar_event")
    create_note = _bool(rest.get("create_note"), "create_note")
    window_id = rest.get("window_id")
    if window_id is not None:
        window_id = _positive_int(window_id, "window_id")

    server_id: int | None = None
    node_id: int | None = None
    component_key: str | None = None
    target_label = "Panel"

    if scope == "server":
        server_id = _positive_int(rest.get("server_id"), "server_id")
        server = db.get(Server, server_id)
        if server is None:
            raise AiActionValidationError("Server nicht gefunden")
        target_label = server.name
    elif scope == "node":
        node_id = _positive_int(rest.get("node_id"), "node_id")
        node = db.get(Node, node_id)
        if node is None:
            raise AiActionValidationError("Node nicht gefunden")
        target_label = node.name
    elif scope == "component":
        raw_key = str(rest.get("component_key") or "").strip().lower()
        if raw_key not in maintenance.COMPONENT_KEYS:
            raise AiActionValidationError("Unbekannte Wartungskomponente")
        component_key = raw_key
        target_label = maintenance.COMPONENT_LABELS.get(raw_key, raw_key)

    payload: dict[str, Any] = {"action": action, "scope": scope}
    if server_id is not None:
        payload["server_id"] = server_id
    if node_id is not None:
        payload["node_id"] = node_id
    if component_key is not None:
        payload["component_key"] = component_key
    preview: dict[str, Any] = {
        "operation": "operator_maintenance",
        "action": action,
        "scope": scope,
        "target": target_label,
        "restart_required": False,
    }
    if action in ("start", "schedule"):
        for key, value in (
            ("starts_at", starts_at),
            ("ends_at", ends_at),
            ("public_reason", public_reason),
            ("operator_note", operator_note),
            ("title", title),
        ):
            if value:
                payload[key] = value
        if scope == "node" and shutdown_servers:
            payload["shutdown_servers"] = True
        if restart_on_end:
            payload["restart_on_end"] = True
        if create_calendar_event:
            payload["create_calendar_event"] = True
        if create_note:
            payload["create_note"] = True
        preview.update(
            {
                "starts_at": starts_at,
                "ends_at": ends_at,
                "public_reason": public_reason,
                "operator_note": operator_note,
                "shutdown_servers": bool(shutdown_servers) if scope == "node" else False,
            }
        )
        if create_calendar_event:
            preview["create_calendar_event"] = True
        if create_note:
            preview["create_note"] = True
    elif action == "cancel":
        existing = None
        if window_id is not None:
            existing = db.get(MonitoringMaintenanceWindow, window_id)
            if (
                existing is None
                or existing.user_id is not None
                or not _window_matches_operator_target(
                    existing,
                    scope=scope,
                    server_id=server_id,
                    node_id=node_id,
                    component_key=component_key,
                )
            ):
                raise AiActionValidationError("Geplantes Wartungsfenster nicht gefunden")
            if existing.status != "scheduled":
                raise AiActionValidationError("Nur geplante Wartungsfenster koennen abgebrochen werden")
        else:
            existing = _find_scheduled_window(
                db,
                scope=scope,
                server_id=server_id,
                node_id=node_id,
                component_key=component_key,
                user_id=None,
            )
            if existing is None:
                raise AiActionValidationError("Kein geplantes Wartungsfenster fuer dieses Ziel gefunden")
        payload["window_id"] = existing.id
        preview.update(
            {
                "window_id": existing.id,
                "target": existing.title,
                "starts_at": _format_iso_utc(existing.starts_at),
                "ends_at": _format_iso_utc(existing.ends_at),
            }
        )
    else:
        payload["restart"] = restart
        if scope == "node":
            payload["restart_servers"] = restart_servers
        if window_id is not None:
            payload["window_id"] = window_id
        existing = None
        if window_id is not None:
            existing = db.get(MonitoringMaintenanceWindow, window_id)
            if existing is None or not _window_matches_operator_target(
                existing,
                scope=scope,
                server_id=server_id,
                node_id=node_id,
                component_key=component_key,
            ):
                raise AiActionValidationError("Wartungsfenster nicht gefunden")
            target_label = existing.title
        else:
            existing = maintenance.find_open_window(
                db,
                scope=scope,
                server_id=server_id,
                node_id=node_id,
                component_key=component_key,
                user_id=None,
            )
            if existing is None:
                raise AiActionValidationError("Kein aktives Wartungsfenster fuer dieses Ziel gefunden")
        preview.update(
            {
                "window_id": existing.id,
                "target": target_label,
                "starts_at": _format_iso_utc(existing.starts_at),
                "ends_at": _format_iso_utc(existing.ends_at),
                "restart": restart,
                "restart_servers": bool(restart_servers) if scope == "node" else False,
            }
        )
    return payload, preview


def _window_matches_operator_target(
    existing: MonitoringMaintenanceWindow,
    *,
    scope: str,
    server_id: int | None,
    node_id: int | None,
    component_key: str | None,
) -> bool:
    if existing.scope != scope:
        return False
    if scope == "server":
        return server_id is None or existing.server_id == int(server_id)
    if scope == "node":
        return node_id is None or existing.node_id == int(node_id)
    if scope == "component":
        if component_key is None:
            return True
        return (existing.component_key or "").strip().lower() == str(component_key).strip().lower()
    return True


def _maintenance_error(exc: HTTPException) -> AiActionStateError:
    return AiActionStateError("AI_ACTION_MAINTENANCE_FAILED")


def _finalize_maintenance_result(
    db: Session,
    user: User,
    window: MonitoringMaintenanceWindow,
    *,
    action: str,
    payload: dict[str, Any],
    server_id_key: int | None = None,
    include_scope: bool = False,
) -> _Ausgefuehrt:
    win_id = window.id
    win_scope = window.scope
    win_status = window.status
    win_starts = window.starts_at
    win_ends = window.ends_at
    win_title = window.title
    win_reason = window.public_reason
    win_server_id = window.server_id if server_id_key is None else server_id_key

    result: dict[str, Any] = {
        "window_id": win_id,
        "action": action,
        "status": win_status,
        "starts_at": _format_iso_utc(win_starts),
        "ends_at": _format_iso_utc(win_ends),
    }
    if include_scope:
        result["scope"] = win_scope
    else:
        result["server_id"] = win_server_id

    if action in ("start", "schedule") and (
        payload.get("create_calendar_event") or payload.get("create_note")
    ):
        extra, warnings = _create_optional_followups(
            db,
            user,
            window_id=win_id,
            scope=win_scope,
            title=win_title,
            public_reason=win_reason,
            starts_at=win_starts,
            ends_at=win_ends,
            server_id=win_server_id,
            create_calendar_event=bool(payload.get("create_calendar_event")),
            create_note=bool(payload.get("create_note")),
        )
        result.update(extra)
        if warnings:
            result["warnings"] = warnings
    return _Ausgefuehrt(result=result)


def ausfuehren_server_maintenance(db: Session, rahmen: _AusfuehrungsRahmen) -> _Ausgefuehrt:
    server = db.get(Server, rahmen.server_id) if rahmen.server_id is not None else None
    if server is None:
        raise AiActionStateError("AI_ACTION_TARGET_MISSING")
    payload = rahmen.payload
    action = payload.get("action")
    try:
        if action == "start":
            window = maintenance.start_server_maintenance(
                db,
                server=server,
                user=rahmen.active_user,
                title=payload.get("title"),
                public_reason=payload.get("public_reason"),
                ends_at=_parse_iso_dt(payload.get("ends_at"), "ends_at"),
                restart_on_end=bool(payload.get("restart_on_end")),
                origin="ai",
            )
        elif action == "schedule":
            starts_dt = _parse_iso_dt(payload.get("starts_at"), "starts_at")
            if starts_dt is None:
                raise AiActionValidationError("'starts_at' fehlt")
            window = maintenance.schedule_server_maintenance(
                db,
                server=server,
                user=rahmen.active_user,
                starts_at=starts_dt,
                ends_at=_parse_iso_dt(payload.get("ends_at"), "ends_at"),
                title=payload.get("title"),
                public_reason=payload.get("public_reason"),
                restart_on_end=bool(payload.get("restart_on_end")),
                origin="ai",
            )
        elif action == "cancel":
            window_id = payload.get("window_id")
            if window_id is None:
                raise AiActionStateError("AI_ACTION_TARGET_MISSING")
            existing = db.get(MonitoringMaintenanceWindow, int(window_id))
            if (
                existing is None
                or existing.scope != "server"
                or existing.server_id != server.id
                or existing.user_id != rahmen.active_user.id
                or existing.status != "scheduled"
            ):
                raise AiActionStateError("AI_ACTION_TARGET_MISSING")
            window = maintenance.end_window_by_id(
                db,
                existing.id,
                actor_user_id=rahmen.active_user.id,
                origin="ai",
            )
        elif action == "end":
            window_id = payload.get("window_id")
            if window_id is not None:
                existing = db.get(MonitoringMaintenanceWindow, int(window_id))
                if (
                    existing is None
                    or existing.scope != "server"
                    or existing.server_id != server.id
                    or existing.user_id != rahmen.active_user.id
                ):
                    raise AiActionStateError("AI_ACTION_TARGET_MISSING")
                window = maintenance.end_window_by_id(
                    db,
                    existing.id,
                    restart=bool(payload.get("restart")),
                    actor_user_id=rahmen.active_user.id,
                    origin="ai",
                )
            else:
                window = maintenance.end_server_maintenance(
                    db,
                    server=server,
                    restart=bool(payload.get("restart")),
                    user_id=rahmen.active_user.id,
                    actor_user_id=rahmen.active_user.id,
                    origin="ai",
                )
        else:
            raise AiActionValidationError("Unbekannte Wartungsaktion")
    except HTTPException as exc:
        raise _maintenance_error(exc) from exc

    return _finalize_maintenance_result(
        db,
        rahmen.active_user,
        window,
        action=action,
        payload=payload,
        server_id_key=server.id,
        include_scope=False,
    )


def ausfuehren_operator_maintenance(db: Session, rahmen: _AusfuehrungsRahmen) -> _Ausgefuehrt:
    payload = rahmen.payload
    action = payload.get("action")
    scope = str(payload.get("scope") or "")
    restart = bool(payload.get("restart"))
    restart_servers = bool(payload.get("restart_servers"))
    has_op = permission_service.has_global_permission(
        db, rahmen.active_user, "monitoring.operator.manage"
    )
    try:
        if action in ("start", "schedule"):
            parsed_end = _parse_iso_dt(payload.get("ends_at"), "ends_at")
            parsed_start = _parse_iso_dt(payload.get("starts_at"), "starts_at")
            common = {
                "user": rahmen.active_user,
                "title": payload.get("title"),
                "public_reason": payload.get("public_reason"),
                "operator_note": payload.get("operator_note"),
                "ends_at": parsed_end,
                "restart_on_end": bool(payload.get("restart_on_end")),
                "origin": "ai",
            }
            if action == "start":
                if scope == "server":
                    server = db.get(Server, int(payload.get("server_id") or 0))
                    if server is None:
                        raise AiActionStateError("AI_ACTION_TARGET_MISSING")
                    window = maintenance.start_operator_server_maintenance(
                        db, server=server, **common
                    )
                elif scope == "node":
                    node = db.get(Node, int(payload.get("node_id") or 0))
                    if node is None:
                        raise AiActionStateError("AI_ACTION_TARGET_MISSING")
                    window = maintenance.start_node_maintenance(
                        db,
                        node=node,
                        shutdown_servers=bool(payload.get("shutdown_servers")),
                        **common,
                    )
                elif scope == "component":
                    window = maintenance.start_component_maintenance(
                        db,
                        component_key=str(payload.get("component_key") or ""),
                        **common,
                    )
                elif scope == "panel":
                    window = maintenance.start_panel_maintenance(db, **common)
                else:
                    raise AiActionValidationError("Unbekannter Wartungsbereich")
            else:
                if parsed_start is None:
                    raise AiActionValidationError("'starts_at' fehlt")
                if scope == "server":
                    server = db.get(Server, int(payload.get("server_id") or 0))
                    if server is None:
                        raise AiActionStateError("AI_ACTION_TARGET_MISSING")
                    window = maintenance.schedule_server_maintenance(
                        db,
                        server=server,
                        starts_at=parsed_start,
                        operator=True,
                        **common,
                    )
                elif scope == "node":
                    node = db.get(Node, int(payload.get("node_id") or 0))
                    if node is None:
                        raise AiActionStateError("AI_ACTION_TARGET_MISSING")
                    window = maintenance.schedule_node_maintenance(
                        db,
                        node=node,
                        starts_at=parsed_start,
                        shutdown_servers=bool(payload.get("shutdown_servers")),
                        **common,
                    )
                elif scope == "component":
                    window = maintenance.schedule_component_maintenance(
                        db,
                        component_key=str(payload.get("component_key") or ""),
                        starts_at=parsed_start,
                        **common,
                    )
                elif scope == "panel":
                    window = maintenance.schedule_panel_maintenance(
                        db,
                        starts_at=parsed_start,
                        **common,
                    )
                else:
                    raise AiActionValidationError("Unbekannter Wartungsbereich")
        elif action in ("end", "cancel"):
            window_id = payload.get("window_id")
            if window_id is None:
                server_id = payload.get("server_id")
                node_id = payload.get("node_id")
                component_key = payload.get("component_key")
                if action == "cancel":
                    existing = _find_scheduled_window(
                        db,
                        scope=scope,
                        server_id=int(server_id) if server_id is not None else None,
                        node_id=int(node_id) if node_id is not None else None,
                        component_key=str(component_key) if component_key is not None else None,
                        user_id=None,
                    )
                else:
                    existing = maintenance.find_open_window(
                        db,
                        scope=scope,
                        server_id=int(server_id) if server_id is not None else None,
                        node_id=int(node_id) if node_id is not None else None,
                        component_key=str(component_key) if component_key is not None else None,
                        user_id=None,
                    )
                if existing is None:
                    raise AiActionStateError("AI_ACTION_TARGET_MISSING")
                window_id = existing.id
            else:
                existing = db.get(MonitoringMaintenanceWindow, int(window_id))
                server_id = payload.get("server_id")
                node_id = payload.get("node_id")
                component_key = payload.get("component_key")
                if existing is None or not _window_matches_operator_target(
                    existing,
                    scope=scope,
                    server_id=int(server_id) if server_id is not None else None,
                    node_id=int(node_id) if node_id is not None else None,
                    component_key=str(component_key) if component_key is not None else None,
                ):
                    raise AiActionStateError("AI_ACTION_TARGET_MISSING")
                if not has_op and existing.scope != "panel":
                    raise AiActionStateError("AI_ACTION_ACCESS_REVOKED")
                if action == "cancel" and (existing.status != "scheduled" or existing.user_id is not None):
                    raise AiActionStateError("AI_ACTION_MAINTENANCE_FAILED")
            window = maintenance.end_window_by_id(
                db,
                int(window_id),
                restart=restart,
                restart_servers=restart_servers,
                actor_user_id=rahmen.active_user.id,
                origin="ai",
            )
        else:
            raise AiActionValidationError("Unbekannte Wartungsaktion")
    except HTTPException as exc:
        raise _maintenance_error(exc) from exc

    return _finalize_maintenance_result(
        db,
        rahmen.active_user,
        window,
        action=action,
        payload=payload,
        include_scope=True,
    )
