"""Monitoring-Endpunkte: Kontingent (4.1) und Wartungsmodus (4.3).

Alarmkanaele (4.4), Statusseiten-Routen (4.5) und UI (4.6) folgen in eigenen
Schritten. Die hier bereitgestellten Services und Zustandsabfragen sind die
Andockpunkte dafuer.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_current_user, require_global, require_server_permission, verify_csrf
from models import MonitoringMaintenanceWindow, Node, Server, User
from services import monitoring_maintenance_service as maintenance_service
from services import monitoring_quota_service
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
    passes_enabled,
)

router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])

_operator_guard = require_global("monitoring.operator.manage")


class ServerMaintenanceStartRequest(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    public_reason: str | None = Field(default=None, max_length=500)
    ends_at: datetime | None = None
    restart_on_end: bool = False


class ServerMaintenanceScheduleRequest(ServerMaintenanceStartRequest):
    starts_at: datetime


class ServerMaintenanceEndRequest(BaseModel):
    restart: bool = False


class OperatorServerMaintenanceStartRequest(ServerMaintenanceStartRequest):
    operator_note: str | None = Field(default=None, max_length=500)


class OperatorServerMaintenanceScheduleRequest(ServerMaintenanceScheduleRequest):
    operator_note: str | None = Field(default=None, max_length=500)


class NodeMaintenanceStartRequest(ServerMaintenanceStartRequest):
    operator_note: str | None = Field(default=None, max_length=500)
    shutdown_servers: bool = False


class NodeMaintenanceScheduleRequest(ServerMaintenanceScheduleRequest):
    operator_note: str | None = Field(default=None, max_length=500)
    shutdown_servers: bool = False


class ComponentMaintenanceStartRequest(ServerMaintenanceStartRequest):
    operator_note: str | None = Field(default=None, max_length=500)


class ComponentMaintenanceScheduleRequest(ServerMaintenanceScheduleRequest):
    operator_note: str | None = Field(default=None, max_length=500)


class PanelMaintenanceStartRequest(ServerMaintenanceStartRequest):
    operator_note: str | None = Field(default=None, max_length=500)


class PanelMaintenanceScheduleRequest(ServerMaintenanceScheduleRequest):
    operator_note: str | None = Field(default=None, max_length=500)


class OperatorWindowEndRequest(BaseModel):
    restart: bool = False
    restart_servers: bool = False


def _server_or_404(db: Session, server_id: int) -> Server:
    server = db.get(Server, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="Server nicht gefunden")
    return server


def _node_or_404(db: Session, node_id: int) -> Node:
    node = db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="Node nicht gefunden")
    return node


@router.get("/quota")
def get_monitoring_quota(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Effektive Monitoring-Grenzen des Kontos samt Schalterstellung."""
    return {
        "passes_enabled": passes_enabled(db=db),
        "monitoring_operator_enabled": monitoring_operator_enabled(db=db),
        "monitoring_customer_enabled": monitoring_customer_enabled(db=db),
        "quota": monitoring_quota_service.resolve(db, user).as_dict(),
    }


# ── Kunden-Server-Wartung ──────────────────────────────────────────────────


@router.get("/servers/{server_id}/maintenance")
def list_server_maintenance(
    server_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    require_server_permission(user, server_id, db, "server.maintenance.manage")
    server = _server_or_404(db, server_id)
    windows = maintenance_service.list_windows(db, server_id=server.id)
    return {
        "server_id": server.id,
        "in_maintenance": maintenance_service.is_server_in_maintenance(db, server.id),
        "windows": [maintenance_service.serialize_window_for_response(w) for w in windows],
    }


@router.post("/servers/{server_id}/maintenance/start", dependencies=[Depends(verify_csrf)])
def start_server_maintenance(
    server_id: int,
    req: ServerMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    require_server_permission(user, server_id, db, "server.maintenance.manage")
    server = _server_or_404(db, server_id)
    window = maintenance_service.start_server_maintenance(
        db,
        server=server,
        user=user,
        title=req.title,
        public_reason=req.public_reason,
        ends_at=req.ends_at,
        restart_on_end=req.restart_on_end,
    )
    return maintenance_service.serialize_window_for_response(window)


@router.post("/servers/{server_id}/maintenance/schedule", dependencies=[Depends(verify_csrf)])
def schedule_server_maintenance(
    server_id: int,
    req: ServerMaintenanceScheduleRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    require_server_permission(user, server_id, db, "server.maintenance.manage")
    server = _server_or_404(db, server_id)
    window = maintenance_service.schedule_server_maintenance(
        db,
        server=server,
        user=user,
        starts_at=req.starts_at,
        ends_at=req.ends_at,
        title=req.title,
        public_reason=req.public_reason,
        restart_on_end=req.restart_on_end,
    )
    return maintenance_service.serialize_window_for_response(window)


@router.post("/servers/{server_id}/maintenance/end", dependencies=[Depends(verify_csrf)])
def end_server_maintenance(
    server_id: int,
    req: ServerMaintenanceEndRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    require_server_permission(user, server_id, db, "server.maintenance.manage")
    server = _server_or_404(db, server_id)
    window = maintenance_service.end_server_maintenance(db, server=server, restart=req.restart)
    return maintenance_service.serialize_window_for_response(window)


# ── Betreiber-Wartung ──────────────────────────────────────────────────────


@router.get("/operator/maintenance")
def get_operator_maintenance_overview(
    db: Session = Depends(get_db),
    _: User = Depends(_operator_guard),
) -> dict:
    return maintenance_service.operator_maintenance_overview(db)


@router.get("/maintenance/public")
def get_public_maintenance_status(db: Session = Depends(get_db)) -> dict:
    """Oeffentliche Wartungsdaten fuer Statusseiten (4.5) und Middleware."""
    return maintenance_service.public_status_snapshot(db)


@router.post("/operator/maintenance/servers/{server_id}/start", dependencies=[Depends(verify_csrf)])
def start_operator_server_maintenance(
    server_id: int,
    req: OperatorServerMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    server = _server_or_404(db, server_id)
    window = maintenance_service.start_operator_server_maintenance(
        db,
        server=server,
        user=user,
        title=req.title,
        public_reason=req.public_reason,
        operator_note=req.operator_note,
        ends_at=req.ends_at,
        restart_on_end=req.restart_on_end,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/servers/{server_id}/schedule", dependencies=[Depends(verify_csrf)])
def schedule_operator_server_maintenance(
    server_id: int,
    req: OperatorServerMaintenanceScheduleRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    server = _server_or_404(db, server_id)
    window = maintenance_service.schedule_server_maintenance(
        db,
        server=server,
        user=user,
        starts_at=req.starts_at,
        ends_at=req.ends_at,
        title=req.title or f"Geplante Betreiber-Wartung {server.name}",
        public_reason=req.public_reason,
        restart_on_end=req.restart_on_end,
        operator=True,
        operator_note=req.operator_note,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/servers/{server_id}/end", dependencies=[Depends(verify_csrf)])
def end_operator_server_maintenance(
    server_id: int,
    req: ServerMaintenanceEndRequest,
    db: Session = Depends(get_db),
    _: User = Depends(_operator_guard),
) -> dict:
    server = _server_or_404(db, server_id)
    window = maintenance_service.end_server_maintenance(db, server=server, restart=req.restart)
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/nodes/{node_id}/start", dependencies=[Depends(verify_csrf)])
def start_node_maintenance(
    node_id: int,
    req: NodeMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    node = _node_or_404(db, node_id)
    window = maintenance_service.start_node_maintenance(
        db,
        node=node,
        user=user,
        title=req.title,
        public_reason=req.public_reason,
        operator_note=req.operator_note,
        ends_at=req.ends_at,
        shutdown_servers=req.shutdown_servers,
        restart_on_end=req.restart_on_end,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/nodes/{node_id}/schedule", dependencies=[Depends(verify_csrf)])
def schedule_node_maintenance(
    node_id: int,
    req: NodeMaintenanceScheduleRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    node = _node_or_404(db, node_id)
    window = maintenance_service.schedule_node_maintenance(
        db,
        node=node,
        user=user,
        starts_at=req.starts_at,
        ends_at=req.ends_at,
        title=req.title,
        public_reason=req.public_reason,
        operator_note=req.operator_note,
        restart_on_end=req.restart_on_end,
        shutdown_servers=req.shutdown_servers,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/nodes/{node_id}/end", dependencies=[Depends(verify_csrf)])
def end_node_maintenance(
    node_id: int,
    req: OperatorWindowEndRequest,
    db: Session = Depends(get_db),
    _: User = Depends(_operator_guard),
) -> dict:
    node = _node_or_404(db, node_id)
    target = maintenance_service.find_open_window(db, scope="node", node_id=node.id)
    if target is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "maintenance_window_not_found", "message": "Kein aktives Wartungsfenster gefunden"},
        )
    window = maintenance_service.end_window_by_id(
        db,
        target.id,
        restart=req.restart,
        restart_servers=req.restart_servers,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/components/{component_key}/start", dependencies=[Depends(verify_csrf)])
def start_component_maintenance(
    component_key: str,
    req: ComponentMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    window = maintenance_service.start_component_maintenance(
        db,
        component_key=component_key,
        user=user,
        title=req.title,
        public_reason=req.public_reason,
        operator_note=req.operator_note,
        ends_at=req.ends_at,
        restart_on_end=req.restart_on_end,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/components/{component_key}/schedule", dependencies=[Depends(verify_csrf)])
def schedule_component_maintenance(
    component_key: str,
    req: ComponentMaintenanceScheduleRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    window = maintenance_service.schedule_component_maintenance(
        db,
        component_key=component_key,
        user=user,
        starts_at=req.starts_at,
        ends_at=req.ends_at,
        title=req.title,
        public_reason=req.public_reason,
        operator_note=req.operator_note,
        restart_on_end=req.restart_on_end,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/components/{component_key}/end", dependencies=[Depends(verify_csrf)])
def end_component_maintenance(
    component_key: str,
    req: ServerMaintenanceEndRequest,
    db: Session = Depends(get_db),
    _: User = Depends(_operator_guard),
) -> dict:
    key = maintenance_service.validate_component(component_key)
    target = maintenance_service.find_open_window(
        db, scope="component", component_key=key
    )
    if target is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "maintenance_window_not_found", "message": "Kein aktives Wartungsfenster gefunden"},
        )
    window = maintenance_service.end_window_by_id(db, target.id, restart=req.restart)
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/panel/start", dependencies=[Depends(verify_csrf)])
def start_panel_maintenance(
    req: PanelMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    window = maintenance_service.start_panel_maintenance(
        db,
        user=user,
        title=req.title,
        public_reason=req.public_reason,
        operator_note=req.operator_note,
        ends_at=req.ends_at,
        restart_on_end=req.restart_on_end,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/panel/schedule", dependencies=[Depends(verify_csrf)])
def schedule_panel_maintenance(
    req: PanelMaintenanceScheduleRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    window = maintenance_service.schedule_panel_maintenance(
        db,
        user=user,
        starts_at=req.starts_at,
        ends_at=req.ends_at,
        title=req.title,
        public_reason=req.public_reason,
        operator_note=req.operator_note,
        restart_on_end=req.restart_on_end,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/panel/end", dependencies=[Depends(verify_csrf)])
def end_panel_maintenance(
    req: ServerMaintenanceEndRequest,
    db: Session = Depends(get_db),
    _: User = Depends(_operator_guard),
) -> dict:
    target = maintenance_service.find_open_window(db, scope="panel")
    if target is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "maintenance_window_not_found", "message": "Kein aktives Wartungsfenster gefunden"},
        )
    window = maintenance_service.end_window_by_id(db, target.id, restart=req.restart)
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/windows/{window_id}/end", dependencies=[Depends(verify_csrf)])
def end_operator_window(
    window_id: int,
    req: OperatorWindowEndRequest,
    db: Session = Depends(get_db),
    _: User = Depends(_operator_guard),
) -> dict:
    window = maintenance_service.end_window_by_id(
        db,
        window_id,
        restart=req.restart,
        restart_servers=req.restart_servers,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)
