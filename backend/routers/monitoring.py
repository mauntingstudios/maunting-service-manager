"""Monitoring: Kontingent, Modulschalter und Alarmkanaele (Phase 4.1/4.4).

Die beiden Modulschalter selbst werden ueber das bestehende
``GET/PUT /api/settings`` gelesen und geschrieben. Dieser Router liefert den
aufgeloesten Kontingentstand des angemeldeten Kontos (Pass-Stufe + Add-ons
bzw. Rollen-Fallback) und die Verwaltung der Alarmkanaele samt
Zustellprotokoll (Rechte: ``monitoring.status_page.manage`` fuer Kunden,
``monitoring.operator.manage`` fuer Betreiber).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_current_user, verify_csrf
from models import MonitoringAlertChannel, MonitoringAlertDelivery, User
from schemas.monitoring_alerts import AlertChannelCreate, AlertChannelUpdate
from services import (
    audit_service,
    monitoring_alert_channel_service,
    monitoring_alert_service,
    monitoring_quota_service,
)
from services.monitoring_alert_channel_service import AlertChannelError
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
    passes_enabled,
)
from services.permission_service import has_global_permission

router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])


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
