"""Kunden- und freie Betreiber-Monitoring-Ziele (Phase 4).

Kapselt Validierung, Kontingentpruefung und die Verknuepfung mit der eigenen
Statusseite. Automatisch verwaltete Betreiber-Ziele (``target_key`` gesetzt)
bleiben schreibgeschuetzt und werden von ``monitoring_operator_service``
synchronisiert.
"""

from __future__ import annotations

import urllib.parse
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import MonitoringTarget, Server, User
from schemas.monitoring_targets import MonitoringTargetCreate, MonitoringTargetUpdate
from services import monitoring_quota_service, status_page_service

CUSTOMER_PROBE_TYPES = (
    "http",
    "tcp",
    "udp_mapping",
    "process",
    "minecraft_status",
    "minecraft_query",
    "source_query",
)
OPERATOR_FREE_PROBE_TYPES = ("http", "tcp")
_NETWORK_TYPES = ("tcp", "minecraft_status", "minecraft_query", "source_query")
_THRESHOLD_FIELDS = (
    "alert_failure_threshold",
    "alert_recovery_threshold",
    "alert_cooldown_seconds",
)
_MUTABLE_FIELDS = (
    "name",
    "probe_type",
    "target_url",
    "target_host",
    "target_port",
    "check_interval_seconds",
    "timeout_seconds",
    "enabled",
    *_THRESHOLD_FIELDS,
)


def _clean_text(value: str | None, *, field: str, max_length: int, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise HTTPException(status_code=400, detail=f"{field} fehlt.")
        return None
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise HTTPException(status_code=400, detail=f"{field} darf nicht leer sein.")
        return None
    if len(cleaned) > max_length:
        raise HTTPException(status_code=400, detail=f"{field} ist zu lang.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise HTTPException(status_code=400, detail=f"Ungueltige Zeichen in {field}.")
    return cleaned


def _validate_target_fields(
    probe_type: str,
    *,
    allowed_probe_types: tuple[str, ...],
    target_url: str | None,
    target_host: str | None,
    target_port: int | None,
) -> tuple[str, str | None, str | None]:
    clean_type = (probe_type or "").strip().lower()
    if clean_type not in allowed_probe_types:
        raise HTTPException(status_code=400, detail="Unbekannter Probe-Typ.")
    url = _clean_text(target_url, field="Ziel-URL", max_length=1024)
    host = _clean_text(target_host, field="Ziel-Host", max_length=255)
    if host is not None:
        host = host.strip("[]")
    if clean_type == "http":
        if not url:
            raise HTTPException(status_code=400, detail="HTTP-Ziele brauchen eine Ziel-URL.")
        try:
            parsed = urllib.parse.urlparse(url)
            hostname = parsed.hostname
            _ = parsed.port
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Ungueltige Ziel-URL.") from exc
        if (parsed.scheme or "").lower() not in ("http", "https") or not hostname:
            raise HTTPException(
                status_code=400,
                detail="Die Ziel-URL muss mit http:// oder https:// beginnen.",
            )
        return clean_type, None, url
    if clean_type == "process":
        return clean_type, None, None
    if clean_type == "udp_mapping":
        if target_port is None:
            raise HTTPException(status_code=400, detail="UDP-Mapping braucht einen Ziel-Port.")
        return clean_type, host, None
    if clean_type in _NETWORK_TYPES:
        if not host:
            raise HTTPException(status_code=400, detail="Netzwerkziele brauchen einen Ziel-Host.")
        if target_port is None:
            raise HTTPException(status_code=400, detail="Netzwerkziele brauchen einen Ziel-Port.")
        return clean_type, host, None
    return clean_type, host, url


def target_to_dict(target: MonitoringTarget) -> dict:
    return {
        "id": target.id,
        "scope": target.scope,
        "probe_type": target.probe_type,
        "name": target.name,
        "target_key": target.target_key,
        "managed": target.target_key is not None,
        "user_id": target.user_id,
        "server_id": target.server_id,
        "status_page_id": target.status_page_id,
        "public_visible": bool(target.public_visible),
        "target_url": target.target_url,
        "target_host": target.target_host,
        "target_port": target.target_port,
        "check_interval_seconds": target.check_interval_seconds,
        "timeout_seconds": target.timeout_seconds,
        "enabled": bool(target.enabled),
        "last_checked_at": _iso(target.last_checked_at),
        "last_status": target.last_status,
        "last_latency_ms": target.last_latency_ms,
        "last_error_code": target.last_error_code,
        "last_success": target.last_success,
        "alert_failure_threshold": target.alert_failure_threshold,
        "alert_recovery_threshold": target.alert_recovery_threshold,
        "alert_cooldown_seconds": target.alert_cooldown_seconds,
        "created_at": _iso(target.created_at),
        "updated_at": _iso(target.updated_at),
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _public_status_page_id(db: Session, *, scope: str, user: User | None, public_visible: bool) -> int | None:
    if not public_visible:
        return None
    if scope == "customer":
        if user is None:
            return None
        return status_page_service.ensure_customer_page(db, user).id
    return status_page_service.ensure_operator_page(db).id


def enforce_customer_quota(db: Session, user: User, server_id: int) -> None:
    quota = monitoring_quota_service.resolve(db, user)
    targets = (
        db.query(MonitoringTarget)
        .filter(
            MonitoringTarget.scope == "customer",
            MonitoringTarget.user_id == user.id,
        )
        .all()
    )
    max_endpoints = quota.monitoring_max_endpoints
    if max_endpoints is not None and len(targets) >= max_endpoints:
        raise HTTPException(
            status_code=403,
            detail=f"Endpunkt-Kontingent erreicht (maximal {max_endpoints}).",
        )
    monitored_servers = {target.server_id for target in targets if target.server_id is not None}
    max_servers = quota.monitoring_max_servers
    if (
        max_servers is not None
        and server_id not in monitored_servers
        and len(monitored_servers) >= max_servers
    ):
        raise HTTPException(
            status_code=403,
            detail=f"Server-Kontingent erreicht (maximal {max_servers}).",
        )


def create_customer_target(
    db: Session, user: User, server: Server, payload: MonitoringTargetCreate
) -> MonitoringTarget:
    enforce_customer_quota(db, user, server.id)
    probe_type, target_host, target_url = _validate_target_fields(
        payload.probe_type,
        allowed_probe_types=CUSTOMER_PROBE_TYPES,
        target_url=payload.target_url,
        target_host=payload.target_host,
        target_port=payload.target_port,
    )
    target = MonitoringTarget(
        scope="customer",
        probe_type=probe_type,
        name=_clean_text(payload.name, field="Name", max_length=120, required=True),
        user_id=user.id,
        server_id=server.id,
        target_url=target_url,
        target_host=target_host,
        target_port=payload.target_port,
        check_interval_seconds=payload.check_interval_seconds,
        timeout_seconds=payload.timeout_seconds,
        enabled=payload.enabled,
        public_visible=payload.public_visible,
        status_page_id=_public_status_page_id(
            db, scope="customer", user=user, public_visible=payload.public_visible
        ),
        alert_failure_threshold=payload.alert_failure_threshold,
        alert_recovery_threshold=payload.alert_recovery_threshold,
        alert_cooldown_seconds=payload.alert_cooldown_seconds,
    )
    db.add(target)
    db.flush()
    return target


def create_operator_target(
    db: Session, payload: MonitoringTargetCreate
) -> MonitoringTarget:
    probe_type, target_host, target_url = _validate_target_fields(
        payload.probe_type,
        allowed_probe_types=OPERATOR_FREE_PROBE_TYPES,
        target_url=payload.target_url,
        target_host=payload.target_host,
        target_port=payload.target_port,
    )
    target = MonitoringTarget(
        scope="operator",
        probe_type=probe_type,
        name=_clean_text(payload.name, field="Name", max_length=120, required=True),
        target_key=None,
        user_id=None,
        target_url=target_url,
        target_host=target_host,
        target_port=payload.target_port,
        check_interval_seconds=payload.check_interval_seconds,
        timeout_seconds=payload.timeout_seconds,
        enabled=payload.enabled,
        public_visible=payload.public_visible,
        status_page_id=_public_status_page_id(
            db, scope="operator", user=None, public_visible=payload.public_visible
        ),
        alert_failure_threshold=payload.alert_failure_threshold,
        alert_recovery_threshold=payload.alert_recovery_threshold,
        alert_cooldown_seconds=payload.alert_cooldown_seconds,
    )
    db.add(target)
    db.flush()
    return target


def _apply_update(
    db: Session,
    target: MonitoringTarget,
    payload: MonitoringTargetUpdate,
    *,
    allowed_probe_types: tuple[str, ...],
) -> MonitoringTarget:
    provided = payload.model_fields_set
    if "name" in provided and payload.name is not None:
        target.name = _clean_text(payload.name, field="Name", max_length=120, required=True)
    candidate_type = payload.probe_type if "probe_type" in provided and payload.probe_type else target.probe_type
    candidate_url = (
        payload.target_url
        if "target_url" in provided
        else (target.target_url if probe_type_is_http(target.probe_type) else None)
    )
    candidate_host = payload.target_host if "target_host" in provided else target.target_host
    candidate_port = payload.target_port if "target_port" in provided else target.target_port
    probe_type, target_host, target_url = _validate_target_fields(
        candidate_type,
        allowed_probe_types=allowed_probe_types,
        target_url=candidate_url,
        target_host=candidate_host,
        target_port=candidate_port,
    )
    target.probe_type = probe_type
    target.target_host = target_host
    target.target_url = target_url
    if probe_type == "http":
        target.target_port = None
    elif "target_port" in provided:
        target.target_port = payload.target_port
    if "check_interval_seconds" in provided:
        target.check_interval_seconds = payload.check_interval_seconds
    if "timeout_seconds" in provided and payload.timeout_seconds is not None:
        target.timeout_seconds = payload.timeout_seconds
    if "enabled" in provided and payload.enabled is not None:
        target.enabled = payload.enabled
    for field in _THRESHOLD_FIELDS:
        if field in provided:
            setattr(target, field, getattr(payload, field))
    if "public_visible" in provided and payload.public_visible is not None:
        target.public_visible = payload.public_visible
    if target.public_visible:
        owner = db.get(User, target.user_id) if target.scope == "customer" and target.user_id else None
        if target.scope == "customer" and owner is None:
            target.status_page_id = None
        elif target.status_page_id is None or "public_visible" in provided:
            target.status_page_id = _public_status_page_id(
                db, scope=target.scope, user=owner, public_visible=True
            )
    else:
        target.status_page_id = None
    db.flush()
    return target


def probe_type_is_http(probe_type: str | None) -> bool:
    return (probe_type or "").strip().lower() == "http"


def update_customer_target(
    db: Session, target: MonitoringTarget, payload: MonitoringTargetUpdate
) -> MonitoringTarget:
    return _apply_update(db, target, payload, allowed_probe_types=CUSTOMER_PROBE_TYPES)


def update_operator_target(
    db: Session, target: MonitoringTarget, payload: MonitoringTargetUpdate
) -> MonitoringTarget:
    if target.target_key:
        raise HTTPException(
            status_code=409,
            detail="Automatisch verwaltete Betreiber-Ziele sind schreibgeschuetzt.",
        )
    return _apply_update(db, target, payload, allowed_probe_types=OPERATOR_FREE_PROBE_TYPES)


def delete_target(db: Session, target: MonitoringTarget) -> None:
    if target.scope == "operator" and target.target_key:
        raise HTTPException(
            status_code=409,
            detail="Automatisch verwaltete Betreiber-Ziele sind schreibgeschuetzt.",
        )
    db.delete(target)
    db.flush()
