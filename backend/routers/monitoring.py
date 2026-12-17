"""Monitoring: Kontingent, Modulschalter und Statusseiten-Verwaltung (Phase 4.1/4.5).

Die beiden Modulschalter werden ueber das bestehende ``GET/PUT /api/settings``
gelesen und geschrieben. Die Statusseiten-Endpunkte hier verwalten genau eine
Kundenstatusseite je Konto bzw. die Betreiber-Statusseite samt optionaler
Custom-Domain (Rechte ``monitoring.status_page.manage`` bzw.
``monitoring.operator.manage``).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_current_user, require_global, verify_csrf
from models import MonitoringStatusPage, User
from schemas.monitoring_status import MonitoringStatusDomainUpdate, MonitoringStatusPageUpdate
from services import audit_service, monitoring_quota_service, monitoring_status_domain_service, status_page_service
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
    passes_enabled,
)

router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])

_TITLE_MAX = 160
_DESCRIPTION_MAX = 500


def _clean_text(value: str | None, *, field: str, max_length: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if len(cleaned) > max_length:
        raise HTTPException(status_code=400, detail=f"{field} ist zu lang.")
    if any(ord(ch) < 32 for ch in cleaned.replace("\n", "").replace("\t", "")):
        raise HTTPException(status_code=400, detail=f"Ungueltige Zeichen in {field}.")
    return cleaned


def _require_customer_domain_quota(db: Session, user: User) -> None:
    quota = monitoring_quota_service.resolve(db, user)
    if not quota.monitoring_custom_domain_enabled:
        raise HTTPException(
            status_code=403,
            detail="Eigene Domains sind in deiner aktuellen Stufe nicht freigeschaltet.",
        )


def _apply_page_update(db: Session, page: MonitoringStatusPage, req: MonitoringStatusPageUpdate) -> None:
    if req.title is not None:
        page.title = _clean_text(req.title, field="Titel", max_length=_TITLE_MAX) or None
    if req.description is not None:
        page.description = _clean_text(req.description, field="Beschreibung", max_length=_DESCRIPTION_MAX) or None
    if req.published is not None:
        page.published = bool(req.published)
    db.flush()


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
    _require_customer_domain_quota(db, user)
    page = status_page_service.ensure_customer_page(db, user)
    domain_payload = monitoring_status_domain_service.set_custom_domain(db, page, req.domain)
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
    page = status_page_service.ensure_customer_page(db, user)
    domain_payload = monitoring_status_domain_service.set_custom_domain(db, page, None)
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
    page = status_page_service.ensure_operator_page(db)
    domain_payload = monitoring_status_domain_service.set_custom_domain(db, page, req.domain)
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
    page = status_page_service.ensure_operator_page(db)
    domain_payload = monitoring_status_domain_service.set_custom_domain(db, page, None)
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
