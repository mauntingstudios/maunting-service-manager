"""Monitoring: Kontingent, Modulschalter, Wartungsmodus, Alarmkanaele und Statusseiten (Phase 4.1/4.3/4.4/4.5).

Die beiden Modulschalter selbst werden ueber das bestehende
``GET/PUT /api/settings`` gelesen und geschrieben. Dieser Router liefert den
aufgeloesten Kontingentstand des angemeldeten Kontos (Pass-Stufe + Add-ons
bzw. Rollen-Fallback), die Wartungsfenster-Endpunkte (4.3), die Verwaltung der
Alarmkanaele samt Zustellprotokoll (4.4) und die Statusseiten-Verwaltung samt
optionaler Custom-Domain (4.5). Rechte: ``monitoring.status_page.manage``
fuer Kunden, ``monitoring.operator.manage`` fuer Betreiber.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db
from dependencies import (
    get_current_user,
    get_optional_user,
    require_global,
    require_server_permission,
    verify_csrf,
)
from models import (
    MonitoringAlertChannel,
    MonitoringAlertDelivery,
    MonitoringMaintenanceWindow,
    MonitoringStatusIncident,
    MonitoringStatusPage,
    MonitoringTarget,
    Node,
    Server,
    User,
)
from schemas.monitoring_alerts import AlertChannelCreate, AlertChannelUpdate
from schemas.monitoring_status import (
    MonitoringIncidentCreate,
    MonitoringIncidentUpdateRequest,
    MonitoringStatusDomainUpdate,
    MonitoringStatusPageUpdate,
)
from schemas.monitoring_targets import MonitoringTargetCreate, MonitoringTargetUpdate
from services import (
    audit_service,
    monitoring_alert_channel_service,
    monitoring_alert_service,
    monitoring_maintenance_service as maintenance_service,
    monitoring_quota_service,
    monitoring_status_domain_service,
    monitoring_status_incident_service,
    monitoring_target_service,
    status_page_service,
)
from services.monitoring_alert_channel_service import AlertChannelError
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
    passes_enabled,
)
from services.permission_service import has_global_permission
router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])

_operator_guard = require_global("monitoring.operator.manage")


def _panel_maintenance_access_guard(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> User:
    if not maintenance_service.has_panel_maintenance_access(db, user):
        raise HTTPException(status_code=403, detail="Keine Berechtigung")
    return user


def _require_customer_scope(db: Session) -> None:
    if not monitoring_customer_enabled(db=db):
        raise HTTPException(status_code=404, detail="Kunden-Monitoring ist deaktiviert.")


def _require_operator_scope(db: Session) -> None:
    if not monitoring_operator_enabled(db=db):
        raise HTTPException(status_code=404, detail="Betreiber-Monitoring ist deaktiviert.")


def _require_maintenance_scope(db: Session, *, operator: bool) -> None:
    if operator:
        if not monitoring_operator_enabled(db=db):
            raise HTTPException(
                status_code=409,
                detail={"code": "monitoring_operator_disabled", "message": "Betreiber-Monitoring ist deaktiviert"},
            )
        return
    if not monitoring_customer_enabled(db=db):
        raise HTTPException(
            status_code=409,
            detail={"code": "monitoring_customer_disabled", "message": "Kunden-Monitoring ist deaktiviert"},
        )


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


def _require_customer_domain_quota(db: Session, user: User) -> None:
    quota = monitoring_quota_service.resolve(db, user)
    if not quota.monitoring_custom_domain_enabled:
        raise HTTPException(
            status_code=403,
            detail="Eigene Domains sind in deiner aktuellen Stufe nicht freigeschaltet.",
        )


def _apply_page_update(db: Session, page: MonitoringStatusPage, req: MonitoringStatusPageUpdate) -> None:
    status_page_service.apply_status_page_update(db, page, req)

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


# ── Kunden-Statusseite ───────────────────────────────────────────────────────


@router.get("/status-page")
def get_customer_status_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.status_page.manage")),
) -> dict:
    _require_customer_scope(db)
    page = status_page_service.ensure_customer_page(db, user)
    db.commit()
    db.refresh(page)
    return status_page_service.page_admin_payload(db, page, user=user, request=request)


@router.put("/status-page")
def update_customer_status_page(
    req: MonitoringStatusPageUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.status_page.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    _require_customer_scope(db)
    page = status_page_service.ensure_customer_page(db, user)
    _apply_page_update(db, page, req)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.status_page.update",
        target_type="monitoring_status_page",
        target_id=page.id,
        details={"fields": sorted([k for k, v in req.model_dump().items() if v is not None])},
    )
    db.commit()
    db.refresh(page)
    return status_page_service.page_admin_payload(db, page, user=user, request=request)


@router.put("/status-page/domain")
def set_customer_status_domain(
    req: MonitoringStatusDomainUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.status_page.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    _require_customer_scope(db)
    _require_customer_domain_quota(db, user)
    page = status_page_service.ensure_customer_page(db, user)
    domain_payload = monitoring_status_domain_service.set_custom_domain(
        db, page, req.domain, user=user
    )
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.status_page.domain.set",
        target_type="monitoring_status_page",
        target_id=page.id,
        details={"domain": page.custom_domain or ""},
    )
    db.commit()
    db.refresh(page)
    payload = status_page_service.page_admin_payload(db, page, user=user, request=request)
    payload.update(domain_payload)
    return payload


@router.post("/status-page/domain/verify")
def verify_customer_status_domain(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.status_page.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    _require_customer_scope(db)
    _require_customer_domain_quota(db, user)
    page = status_page_service.ensure_customer_page(db, user)
    result = monitoring_status_domain_service.verify_custom_domain(db, page)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.status_page.domain.verify",
        target_type="monitoring_status_page",
        target_id=page.id,
        details={"domain": page.custom_domain or "", "verified": bool(result.get("verified"))},
    )
    db.commit()
    return result


@router.delete("/status-page/domain")
def remove_customer_status_domain(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.status_page.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    _require_customer_scope(db)
    page = status_page_service.ensure_customer_page(db, user)
    domain_payload = monitoring_status_domain_service.set_custom_domain(
        db, page, None, user=user
    )
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.status_page.domain.remove",
        target_type="monitoring_status_page",
        target_id=page.id,
        details={},
    )
    db.commit()
    db.refresh(page)
    payload = status_page_service.page_admin_payload(db, page, user=user, request=request)
    payload.update(domain_payload)
    return payload


# ── Betreiber-Statusseite ────────────────────────────────────────────────────


@router.get("/operator/status-page")
def get_operator_status_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.operator.manage")),
) -> dict:
    _require_operator_scope(db)
    page = status_page_service.ensure_operator_page(db)
    db.commit()
    db.refresh(page)
    return status_page_service.page_admin_payload(db, page, user=user, request=request)


@router.put("/operator/status-page")
def update_operator_status_page(
    req: MonitoringStatusPageUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.operator.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    _require_operator_scope(db)
    page = status_page_service.ensure_operator_page(db)
    _apply_page_update(db, page, req)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.operator.status_page.update",
        target_type="monitoring_status_page",
        target_id=page.id,
        details={"fields": sorted([k for k, v in req.model_dump().items() if v is not None])},
    )
    db.commit()
    db.refresh(page)
    return status_page_service.page_admin_payload(db, page, user=user, request=request)


@router.put("/operator/status-page/domain")
def set_operator_status_domain(
    req: MonitoringStatusDomainUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.operator.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    _require_operator_scope(db)
    page = status_page_service.ensure_operator_page(db)
    domain_payload = monitoring_status_domain_service.set_custom_domain(
        db, page, req.domain, user=user
    )
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.operator.status_page.domain.set",
        target_type="monitoring_status_page",
        target_id=page.id,
        details={"domain": page.custom_domain or ""},
    )
    db.commit()
    db.refresh(page)
    payload = status_page_service.page_admin_payload(db, page, user=user, request=request)
    payload.update(domain_payload)
    return payload


@router.post("/operator/status-page/domain/verify")
def verify_operator_status_domain(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.operator.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    _require_operator_scope(db)
    page = status_page_service.ensure_operator_page(db)
    result = monitoring_status_domain_service.verify_custom_domain(db, page)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.operator.status_page.domain.verify",
        target_type="monitoring_status_page",
        target_id=page.id,
        details={"domain": page.custom_domain or "", "verified": bool(result.get("verified"))},
    )
    db.commit()
    return result


@router.delete("/operator/status-page/domain")
def remove_operator_status_domain(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("monitoring.operator.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    _require_operator_scope(db)
    page = status_page_service.ensure_operator_page(db)
    domain_payload = monitoring_status_domain_service.set_custom_domain(
        db, page, None, user=user
    )
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.operator.status_page.domain.remove",
        target_type="monitoring_status_page",
        target_id=page.id,
        details={},
    )
    db.commit()
    db.refresh(page)
    payload = status_page_service.page_admin_payload(db, page, user=user, request=request)
    payload.update(domain_payload)
    return payload
# ── Kunden-Server-Wartung ──────────────────────────────────────────────────


@router.get("/servers/{server_id}/maintenance")
def list_server_maintenance(
    server_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    require_server_permission(user, server_id, db, "server.maintenance.manage")
    _require_customer_scope(db)
    server = _server_or_404(db, server_id)
    windows = maintenance_service.list_windows(db, server_id=server.id, user_id=user.id)
    return {
        "server_id": server.id,
        "in_maintenance": maintenance_service.is_server_in_maintenance(db, server.id),
        "windows": [
            maintenance_service.serialize_window_for_response(
                w, can_end=(w.user_id == user.id)
            )
            for w in windows
        ],
    }


@router.post("/servers/{server_id}/maintenance/start", dependencies=[Depends(verify_csrf)])
def start_server_maintenance(
    server_id: int,
    req: ServerMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    require_server_permission(user, server_id, db, "server.maintenance.manage")
    _require_maintenance_scope(db, operator=False)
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
    _require_maintenance_scope(db, operator=False)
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
    _require_maintenance_scope(db, operator=False)
    server = _server_or_404(db, server_id)
    window = maintenance_service.end_server_maintenance(
        db,
        server=server,
        restart=req.restart,
        user_id=user.id,
        actor_user_id=user.id,
    )
    return maintenance_service.serialize_window_for_response(window)


# ── Betreiber-Wartung ──────────────────────────────────────────────────────


@router.get("/operator/maintenance")
def get_operator_maintenance_overview(
    db: Session = Depends(get_db),
    _: User = Depends(_operator_guard),
) -> dict:
    _require_operator_scope(db)
    return maintenance_service.operator_maintenance_overview(db)


@router.get("/maintenance/public")
def get_public_maintenance_status(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> dict:
    """Oeffentliche Wartungsdaten fuer Statusseiten (4.5) und Middleware.

    Anonym und fuer Betreiber erscheinen nur Betreiber-, Panel- und
    Komponentenfenster; angemeldete Kunden sehen zusaetzlich ihre eigenen
    Server-Wartungen, nie die fremder Konten.
    """
    return maintenance_service.public_status_snapshot(
        db, customer_user_id=user.id if user is not None else None
    )


@router.post("/operator/maintenance/servers/{server_id}/start", dependencies=[Depends(verify_csrf)])
def start_operator_server_maintenance(
    server_id: int,
    req: OperatorServerMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    _require_maintenance_scope(db, operator=True)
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
    _require_maintenance_scope(db, operator=True)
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
    user: User = Depends(_operator_guard),
) -> dict:
    _require_maintenance_scope(db, operator=True)
    server = _server_or_404(db, server_id)
    window = maintenance_service.end_server_maintenance(
        db,
        server=server,
        restart=req.restart,
        user_id=None,
        actor_user_id=user.id,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/nodes/{node_id}/start", dependencies=[Depends(verify_csrf)])
def start_node_maintenance(
    node_id: int,
    req: NodeMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    _require_maintenance_scope(db, operator=True)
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
    _require_maintenance_scope(db, operator=True)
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
    user: User = Depends(_operator_guard),
) -> dict:
    _require_maintenance_scope(db, operator=True)
    node = _node_or_404(db, node_id)
    target = maintenance_service.find_open_window(
        db, scope="node", node_id=node.id, user_id=None
    )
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
        actor_user_id=user.id,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/components/{component_key}/start", dependencies=[Depends(verify_csrf)])
def start_component_maintenance(
    component_key: str,
    req: ComponentMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    _require_maintenance_scope(db, operator=True)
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
    _require_maintenance_scope(db, operator=True)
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
    user: User = Depends(_operator_guard),
) -> dict:
    _require_maintenance_scope(db, operator=True)
    key = maintenance_service.validate_component(component_key)
    target = maintenance_service.find_open_window(
        db, scope="component", component_key=key, user_id=None
    )
    if target is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "maintenance_window_not_found", "message": "Kein aktives Wartungsfenster gefunden"},
        )
    window = maintenance_service.end_window_by_id(
        db,
        target.id,
        restart=req.restart,
        actor_user_id=user.id,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/panel/start", dependencies=[Depends(verify_csrf)])
def start_panel_maintenance(
    req: PanelMaintenanceStartRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    _require_maintenance_scope(db, operator=True)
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
    _require_maintenance_scope(db, operator=True)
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
    user: User = Depends(_panel_maintenance_access_guard),
) -> dict:
    target = maintenance_service.find_open_window(db, scope="panel", user_id=None)
    if target is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "maintenance_window_not_found", "message": "Kein aktives Wartungsfenster gefunden"},
        )
    window = maintenance_service.end_window_by_id(
        db,
        target.id,
        restart=req.restart,
        actor_user_id=user.id,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


@router.post("/operator/maintenance/windows/{window_id}/end", dependencies=[Depends(verify_csrf)])
def end_operator_window(
    window_id: int,
    req: OperatorWindowEndRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    _require_maintenance_scope(db, operator=True)
    window = maintenance_service.end_window_by_id(
        db,
        window_id,
        restart=req.restart,
        restart_servers=req.restart_servers,
        actor_user_id=user.id,
    )
    return maintenance_service.serialize_window_for_response(window, operator=True)


# ── Monitoring-Ziele (Kunden und freie Betreiber-Endpunkte) ─────────────────


def _customer_target_or_404(db: Session, server_id: int, target_id: int) -> MonitoringTarget:
    target = db.get(MonitoringTarget, target_id)
    if (
        target is None
        or target.scope != "customer"
        or target.server_id != server_id
    ):
        raise HTTPException(status_code=404, detail="Monitoring-Ziel nicht gefunden")
    return target


def _operator_target_or_404(db: Session, target_id: int) -> MonitoringTarget:
    target = db.get(MonitoringTarget, target_id)
    if target is None or target.scope != "operator":
        raise HTTPException(status_code=404, detail="Monitoring-Ziel nicht gefunden")
    return target


@router.get("/servers/{server_id}/targets")
def list_server_targets(
    server_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    require_server_permission(user, server_id, db, "server.monitoring.manage")
    _require_customer_scope(db)
    server = _server_or_404(db, server_id)
    targets = (
        db.query(MonitoringTarget)
        .filter(
            MonitoringTarget.scope == "customer",
            MonitoringTarget.server_id == server.id,
        )
        .order_by(MonitoringTarget.id.asc())
        .all()
    )
    return [monitoring_target_service.target_to_dict(target) for target in targets]


@router.post(
    "/servers/{server_id}/targets",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_csrf)],
)
def create_server_target(
    server_id: int,
    req: MonitoringTargetCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    require_server_permission(user, server_id, db, "server.monitoring.manage")
    _require_customer_scope(db)
    server = _server_or_404(db, server_id)
    target = monitoring_target_service.create_customer_target(db, user, server, req)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.target.create",
        target_type="monitoring_target",
        target_id=target.id,
        details={
            "scope": "customer",
            "probe_type": target.probe_type,
            "server_id": server.id,
            "public_visible": bool(target.public_visible),
        },
        commit=False,
    )
    db.commit()
    db.refresh(target)
    return monitoring_target_service.target_to_dict(target)


@router.put(
    "/servers/{server_id}/targets/{target_id}",
    dependencies=[Depends(verify_csrf)],
)
def update_server_target(
    server_id: int,
    target_id: int,
    req: MonitoringTargetUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    require_server_permission(user, server_id, db, "server.monitoring.manage")
    _require_customer_scope(db)
    _server_or_404(db, server_id)
    target = _customer_target_or_404(db, server_id, target_id)
    target = monitoring_target_service.update_customer_target(db, target, req)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.target.update",
        target_type="monitoring_target",
        target_id=target.id,
        details={
            "scope": "customer",
            "fields": sorted(req.model_fields_set),
            "public_visible": bool(target.public_visible),
        },
        commit=False,
    )
    db.commit()
    db.refresh(target)
    return monitoring_target_service.target_to_dict(target)


@router.delete(
    "/servers/{server_id}/targets/{target_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_csrf)],
)
def delete_server_target(
    server_id: int,
    target_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    require_server_permission(user, server_id, db, "server.monitoring.manage")
    _require_customer_scope(db)
    _server_or_404(db, server_id)
    target = _customer_target_or_404(db, server_id, target_id)
    probe_type = target.probe_type
    monitoring_target_service.delete_target(db, target)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.target.delete",
        target_type="monitoring_target",
        target_id=target_id,
        details={"scope": "customer", "probe_type": probe_type},
        commit=False,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/operator/targets")
def list_operator_targets(
    db: Session = Depends(get_db),
    _: User = Depends(_operator_guard),
) -> list[dict]:
    _require_operator_scope(db)
    targets = (
        db.query(MonitoringTarget)
        .filter(MonitoringTarget.scope == "operator")
        .order_by(MonitoringTarget.id.asc())
        .all()
    )
    return [monitoring_target_service.target_to_dict(target) for target in targets]


@router.post(
    "/operator/targets",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_csrf)],
)
def create_operator_target(
    req: MonitoringTargetCreate,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    _require_operator_scope(db)
    target = monitoring_target_service.create_operator_target(db, req)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.target.create",
        target_type="monitoring_target",
        target_id=target.id,
        details={
            "scope": "operator",
            "probe_type": target.probe_type,
            "public_visible": bool(target.public_visible),
        },
        commit=False,
    )
    db.commit()
    db.refresh(target)
    return monitoring_target_service.target_to_dict(target)


@router.put(
    "/operator/targets/{target_id}",
    dependencies=[Depends(verify_csrf)],
)
def update_operator_target(
    target_id: int,
    req: MonitoringTargetUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> dict:
    _require_operator_scope(db)
    target = _operator_target_or_404(db, target_id)
    target = monitoring_target_service.update_operator_target(db, target, req)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.target.update",
        target_type="monitoring_target",
        target_id=target.id,
        details={"scope": "operator", "fields": sorted(req.model_fields_set)},
        commit=False,
    )
    db.commit()
    db.refresh(target)
    return monitoring_target_service.target_to_dict(target)


@router.delete(
    "/operator/targets/{target_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_csrf)],
)
def delete_operator_target(
    target_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(_operator_guard),
) -> Response:
    _require_operator_scope(db)
    target = _operator_target_or_404(db, target_id)
    probe_type = target.probe_type
    monitoring_target_service.delete_target(db, target)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.target.delete",
        target_type="monitoring_target",
        target_id=target_id,
        details={"scope": "operator", "probe_type": probe_type},
        commit=False,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── Statusvorfaelle (automatisch und manuell) ────────────────────────────────


def _load_incident_for_user(
    db: Session, user: User, incident_id: int
) -> MonitoringStatusIncident:
    incident = db.get(MonitoringStatusIncident, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Statusvorfall nicht gefunden")
    _require_scope_access(db, user, incident.scope)
    if incident.scope == "customer" and incident.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="Statusvorfall nicht gefunden")
    return incident


@router.get("/incidents")
def list_status_incidents(
    scope: str = Query(default="customer"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    _require_scope_access(db, user, scope)
    query = db.query(MonitoringStatusIncident).filter(
        MonitoringStatusIncident.scope == scope
    )
    if scope == "customer":
        query = query.filter(MonitoringStatusIncident.owner_user_id == user.id)
    rows = (
        query.order_by(
            MonitoringStatusIncident.started_at.desc(),
            MonitoringStatusIncident.id.desc(),
        )
        .limit(100)
        .all()
    )
    return [monitoring_status_incident_service.incident_to_dict(db, row) for row in rows]


@router.post(
    "/incidents",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_csrf)],
)
def create_status_incident(
    req: MonitoringIncidentCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    _require_scope_access(db, user, req.scope)
    if req.scope == "customer":
        page = status_page_service.ensure_customer_page(db, user)
        owner_user_id: int | None = user.id
    else:
        page = status_page_service.ensure_operator_page(db)
        owner_user_id = None
    try:
        incident = monitoring_status_incident_service.create_manual_incident(
            db,
            scope=req.scope,
            title=req.title,
            summary=req.summary,
            impact=req.impact,
            status=req.status,
            owner_user_id=owner_user_id,
            status_page_id=page.id,
            created_by_user_id=user.id,
            started_at=req.started_at,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.incident.create",
        target_type="monitoring_status_incident",
        target_id=incident.id,
        details={"scope": incident.scope, "impact": incident.impact, "status": incident.status},
        commit=False,
    )
    db.commit()
    db.refresh(incident)
    return monitoring_status_incident_service.incident_to_dict(db, incident)


@router.post(
    "/incidents/{incident_id}/updates",
    dependencies=[Depends(verify_csrf)],
)
def add_status_incident_update(
    incident_id: int,
    req: MonitoringIncidentUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    incident = _load_incident_for_user(db, user, incident_id)
    try:
        monitoring_status_incident_service.add_incident_update(
            db,
            incident,
            status=req.status,
            message=req.message,
            created_by_user_id=user.id,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="monitoring.incident.update",
        target_type="monitoring_status_incident",
        target_id=incident.id,
        details={"scope": incident.scope, "status": incident.status},
        commit=False,
    )
    db.commit()
    db.refresh(incident)
    return monitoring_status_incident_service.incident_to_dict(db, incident)


@router.delete(
    "/incidents/{incident_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_csrf)],
)
def delete_status_incident(
    incident_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    incident = _load_incident_for_user(db, user, incident_id)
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
        commit=False,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── Alarmkanaele (Phase 4.4) ────────────────────────────────────────────────


def _require_scope_access(db: Session, user: User, scope: str) -> None:
    if scope == "customer":
        if not monitoring_customer_enabled(db=db):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Kunden-Monitoring ist deaktiviert.",
            )
        if not has_global_permission(db, user, "monitoring.status_page.manage"):
            raise HTTPException(status_code=403, detail="Keine Berechtigung")
        return
    if scope == "operator":
        if not monitoring_operator_enabled(db=db):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Betreiber-Monitoring ist deaktiviert.",
            )
        if not has_global_permission(db, user, "monitoring.operator.manage"):
            raise HTTPException(status_code=403, detail="Keine Berechtigung")
        return
    raise HTTPException(status_code=400, detail="Unbekannter Geltungsbereich")


def _load_channel_for_user(
    db: Session, user: User, channel_id: int
) -> MonitoringAlertChannel:
    channel = db.get(MonitoringAlertChannel, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="Alarmkanal nicht gefunden")
    _require_scope_access(db, user, channel.scope)
    if channel.scope == "customer" and channel.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="Alarmkanal nicht gefunden")
    return channel


def _channel_error(exc: AlertChannelError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/alert-channels")
def list_alert_channels(
    scope: str = Query(default="customer"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    _require_scope_access(db, user, scope)
    query = db.query(MonitoringAlertChannel).filter(
        MonitoringAlertChannel.scope == scope
    )
    if scope == "customer":
        query = query.filter(MonitoringAlertChannel.owner_user_id == user.id)
    else:
        query = query.filter(MonitoringAlertChannel.owner_user_id.is_(None))
    rows = query.order_by(MonitoringAlertChannel.id.asc()).all()
    return [monitoring_alert_channel_service.channel_to_dict(row) for row in rows]


@router.post(
    "/alert-channels",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_csrf)],
)
def create_alert_channel(
    payload: AlertChannelCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    _require_scope_access(db, user, payload.scope)
    try:
        channel = monitoring_alert_channel_service.create_channel(
            db,
            user=user,
            scope=payload.scope,
            channel_type=payload.channel_type,
            label=payload.label,
            email_address=payload.email_address,
            webhook_url=payload.webhook_url,
            enabled=payload.enabled,
        )
    except AlertChannelError as exc:
        db.rollback()
        raise _channel_error(exc) from exc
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
        commit=False,
    )
    db.commit()
    db.refresh(channel)
    return monitoring_alert_channel_service.channel_to_dict(channel)


@router.put(
    "/alert-channels/{channel_id}",
    dependencies=[Depends(verify_csrf)],
)
def update_alert_channel(
    channel_id: int,
    payload: AlertChannelUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    channel = _load_channel_for_user(db, user, channel_id)
    provided = payload.model_fields_set
    updates = {}
    for field in ("label", "email_address", "webhook_url", "enabled"):
        if field in provided:
            updates[field] = getattr(payload, field)
    try:
        monitoring_alert_channel_service.update_channel(
            db, channel, actor=user, **updates
        )
    except AlertChannelError as exc:
        db.rollback()
        raise _channel_error(exc) from exc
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
            "fields": sorted(provided),
        },
        commit=False,
    )
    db.commit()
    db.refresh(channel)
    return monitoring_alert_channel_service.channel_to_dict(channel)


@router.delete(
    "/alert-channels/{channel_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_csrf)],
)
def delete_alert_channel(
    channel_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    channel = _load_channel_for_user(db, user, channel_id)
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
        commit=False,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/alert-channels/{channel_id}/test",
    dependencies=[Depends(verify_csrf)],
)
async def test_alert_channel(
    channel_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    channel = _load_channel_for_user(db, user, channel_id)
    delivery = await monitoring_alert_service.send_test_alert(db, channel)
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
        commit=True,
    )
    return monitoring_alert_channel_service.delivery_to_dict(delivery)


@router.get("/alert-deliveries")
def list_alert_deliveries(
    scope: str = Query(default="customer"),
    channel_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    query = db.query(MonitoringAlertDelivery)
    if channel_id is not None:
        channel = _load_channel_for_user(db, user, channel_id)
        query = query.filter(MonitoringAlertDelivery.channel_id == channel.id)
    else:
        _require_scope_access(db, user, scope)
        query = query.filter(MonitoringAlertDelivery.scope == scope)
        if scope == "customer":
            query = query.filter(MonitoringAlertDelivery.owner_user_id == user.id)
        else:
            query = query.filter(MonitoringAlertDelivery.owner_user_id.is_(None))
    rows = (
        query.order_by(MonitoringAlertDelivery.created_at.desc(), MonitoringAlertDelivery.id.desc())
        .limit(limit)
        .all()
    )
    return [monitoring_alert_channel_service.delivery_to_dict(row) for row in rows]
