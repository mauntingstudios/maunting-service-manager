"""KI-Wartungswerkzeuge: Vorschlag und Ausfuehrung (Phase 4.3).

Beide Werkzeuge tragen ``immer_bestaetigen=True`` und sind aus Guardian-Heilung
sowie geplanten Aufgaben ausgeschlossen. Die Ausfuehrung nutzt dieselben
Dienste wie die Panel-Endpunkte.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import MonitoringMaintenanceWindow, Node, Server, User
from services import monitoring_maintenance_service as maintenance
from services.ai_action_errors import AiActionStateError, AiActionValidationError
from services.ai_proposals.base import _AusfuehrungsRahmen, _Ausgefuehrt
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
)

_SERVER_START_KEYS = {
    "action", "ends_at", "public_reason", "title", "restart", "restart_on_end",
}
_OPERATOR_KEYS = {
    "action", "scope", "server_id", "node_id", "component_key", "window_id",
    "ends_at", "public_reason", "operator_note", "title", "shutdown_servers",
    "restart", "restart_servers", "restart_on_end",
}


def _parse_datetime(value: Any, field: str) -> str | None:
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
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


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


def propose_server_maintenance_payload(
    db: Session, server: Server, rest: dict
) -> tuple[dict, dict]:
    if not monitoring_customer_enabled(db=db):
        raise AiActionValidationError("Kunden-Monitoring ist deaktiviert")
    unknown = sorted(set(rest) - _SERVER_START_KEYS)
    if unknown:
        raise AiActionValidationError(f"Wartungswerkzeug hat ungueltige Argumente: {', '.join(unknown)}")
    action = str(rest.get("action") or "").strip().lower()
    if action not in ("start", "end"):
        raise AiActionValidationError("'action' muss start oder end sein")
    ends_at = _parse_datetime(rest.get("ends_at"), "ends_at")
    public_reason = _optional_text(rest.get("public_reason"), "public_reason", 500)
    title = _optional_text(rest.get("title"), "title", 160)
    restart = _bool(rest.get("restart"), "restart")
    restart_on_end = _bool(rest.get("restart_on_end"), "restart_on_end")

    if action == "start":
        payload: dict[str, Any] = {"action": "start"}
        if ends_at:
            payload["ends_at"] = ends_at
        if public_reason:
            payload["public_reason"] = public_reason
        if title:
            payload["title"] = title
        if restart_on_end:
            payload["restart_on_end"] = True
        preview = {
            "operation": "server_maintenance",
            "action": "start",
            "server_name": server.name,
            "current_status": server.status,
            "ends_at": ends_at,
            "public_reason": public_reason,
            "restart_on_end": restart_on_end,
            "restart_required": False,
        }
    else:
        payload = {"action": "end", "restart": restart}
        preview = {
            "operation": "server_maintenance",
            "action": "end",
            "server_name": server.name,
            "current_status": server.status,
            "restart": restart,
            "restart_required": bool(restart),
        }
    return payload, preview


def _find_operator_window(
    db: Session,
    *,
    scope: str,
    server_id: int | None,
    node_id: int | None,
    component_key: str | None,
) -> MonitoringMaintenanceWindow | None:
    query = db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.scope == scope,
        MonitoringMaintenanceWindow.status.in_(("active", "scheduled")),
        MonitoringMaintenanceWindow.user_id.is_(None),
    )
    if scope == "server":
        query = query.filter(MonitoringMaintenanceWindow.server_id == server_id)
    elif scope == "node":
        query = query.filter(MonitoringMaintenanceWindow.node_id == node_id)
    elif scope == "component":
        query = query.filter(MonitoringMaintenanceWindow.component_key == component_key)
    return query.order_by(MonitoringMaintenanceWindow.id.desc()).first()


def propose_operator_maintenance_payload(
    db: Session, user: User, rest: dict
) -> tuple[dict, dict]:
    if not monitoring_operator_enabled(db=db):
        raise AiActionValidationError("Betreiber-Monitoring ist deaktiviert")
    unknown = sorted(set(rest) - _OPERATOR_KEYS)
    if unknown:
        raise AiActionValidationError(f"Betreiber-Wartung hat ungueltige Argumente: {', '.join(unknown)}")
    action = str(rest.get("action") or "").strip().lower()
    scope = str(rest.get("scope") or "").strip().lower()
    if action not in ("start", "end"):
        raise AiActionValidationError("'action' muss start oder end sein")
    if scope not in ("server", "node", "component", "panel"):
        raise AiActionValidationError("'scope' muss server, node, component oder panel sein")

    ends_at = _parse_datetime(rest.get("ends_at"), "ends_at")
    public_reason = _optional_text(rest.get("public_reason"), "public_reason", 500)
    operator_note = _optional_text(rest.get("operator_note"), "operator_note", 500)
    title = _optional_text(rest.get("title"), "title", 160)
    shutdown_servers = _bool(rest.get("shutdown_servers"), "shutdown_servers")
    restart = _bool(rest.get("restart"), "restart")
    restart_servers = _bool(rest.get("restart_servers"), "restart_servers")
    restart_on_end = _bool(rest.get("restart_on_end"), "restart_on_end")
    window_id = rest.get("window_id")
    if window_id is not None:
        window_id = _positive_int(window_id, "window_id")

    server_id: int | None = None
    node_id: int | None = None
    component_key: str | None = None
    target_label = "Panel"
    server: Server | None = None
    node: Node | None = None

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
    if action == "start":
        for key, value in (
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
        preview.update(
            {
                "ends_at": ends_at,
                "public_reason": public_reason,
                "operator_note": operator_note,
                "shutdown_servers": bool(shutdown_servers) if scope == "node" else False,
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
            if existing is None:
                raise AiActionValidationError("Wartungsfenster nicht gefunden")
            target_label = existing.title
        else:
            existing = _find_operator_window(
                db,
                scope=scope,
                server_id=server_id,
                node_id=node_id,
                component_key=component_key,
            )
            if existing is None:
                raise AiActionValidationError("Kein aktives Wartungsfenster fuer dieses Ziel gefunden")
        preview.update(
            {
                "window_id": existing.id,
                "target": target_label,
                "restart": restart,
                "restart_servers": bool(restart_servers) if scope == "node" else False,
            }
        )
    return payload, preview


def _maintenance_error(exc: HTTPException) -> AiActionStateError:
    return AiActionStateError("AI_ACTION_MAINTENANCE_FAILED")


def ausfuehren_server_maintenance(db: Session, rahmen: _AusfuehrungsRahmen) -> _Ausgefuehrt:
    server = db.get(Server, rahmen.server_id) if rahmen.server_id is not None else None
    if server is None:
        raise AiActionStateError("AI_ACTION_TARGET_MISSING")
    payload = rahmen.payload
    action = payload.get("action")
    try:
        if action == "start":
            ends_at = payload.get("ends_at")
            parsed_end = (
                datetime.fromisoformat(str(ends_at).replace("Z", "+00:00"))
                if ends_at
                else None
            )
            window = maintenance.start_server_maintenance(
                db,
                server=server,
                user=rahmen.active_user,
                title=payload.get("title"),
                public_reason=payload.get("public_reason"),
                ends_at=parsed_end,
                restart_on_end=bool(payload.get("restart_on_end")),
                origin="ai",
            )
        elif action == "end":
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
    return _Ausgefuehrt(
        result={
            "window_id": window.id,
            "server_id": server.id,
            "action": action,
            "status": window.status,
        }
    )


def ausfuehren_operator_maintenance(db: Session, rahmen: _AusfuehrungsRahmen) -> _Ausgefuehrt:
    payload = rahmen.payload
    action = payload.get("action")
    scope = str(payload.get("scope") or "")
    restart = bool(payload.get("restart"))
    restart_servers = bool(payload.get("restart_servers"))
    try:
        if action == "start":
            ends_at = payload.get("ends_at")
            parsed_end = (
                datetime.fromisoformat(str(ends_at).replace("Z", "+00:00"))
                if ends_at
                else None
            )
            common = {
                "user": rahmen.active_user,
                "title": payload.get("title"),
                "public_reason": payload.get("public_reason"),
                "operator_note": payload.get("operator_note"),
                "ends_at": parsed_end,
                "restart_on_end": bool(payload.get("restart_on_end")),
                "origin": "ai",
            }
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
        elif action == "end":
            window_id = payload.get("window_id")
            if window_id is None:
                server_id = payload.get("server_id")
                node_id = payload.get("node_id")
                component_key = payload.get("component_key")
                existing = _find_operator_window(
                    db,
                    scope=scope,
                    server_id=int(server_id) if server_id is not None else None,
                    node_id=int(node_id) if node_id is not None else None,
                    component_key=str(component_key) if component_key is not None else None,
                )
                if existing is None:
                    raise AiActionStateError("AI_ACTION_TARGET_MISSING")
                window_id = existing.id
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
    return _Ausgefuehrt(
        result={
            "window_id": window.id,
            "scope": window.scope,
            "action": action,
            "status": window.status,
        }
    )
