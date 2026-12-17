"""Kompatibilitaetsadapter fuer Status-Domains auf den zentralen Domain-Kern.

Alle Schreib- und Pruefwege laufen ueber ``domain_service``; die alten
Spalten an ``MonitoringStatusPage`` werden nur noch als Projektion gefuehrt.
"""

from __future__ import annotations

from typing import Callable

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import MonitoringStatusPage, User
from services import caddy_service, domain_service, frontend_domain_service


def _domain_payload(page: MonitoringStatusPage) -> dict:
    token = page.custom_domain_verification_token
    created_domain = page.custom_domain
    return {
        "custom_domain": created_domain,
        "custom_domain_verified": bool(page.custom_domain_verified),
        "custom_domain_verification_token": token,
        "expected_txt_host": f"_msm-verify.{created_domain}" if created_domain and token else None,
        "expected_txt_value": f"msm-verify={token}" if created_domain and token else None,
    }


def _resolve_owner(db: Session, page: MonitoringStatusPage, user=None) -> User:
    # Die Betreiber-Statusseite gehoert keinem einzelnen Betreiberkonto. Ihre
    # Domain muss daher dem Site-Owner zugeordnet werden (wie in der Migration),
    # sonst haengt sie am Konto des gerade handelnden Admins und verbraucht
    # dessen persoenliches Domain-Kontingent.
    if page.scope != "operator" and user is not None:
        return user
    if page.owner_user_id is not None:
        owner = db.get(User, page.owner_user_id)
        if owner is not None:
            return owner
    owner = (
        db.query(User)
        .filter(User.is_owner.is_(True))
        .order_by(User.id.asc())
        .first()
    )
    if owner is None:
        raise HTTPException(status_code=409, detail="Kein Domain-Inhaber verfügbar.")
    return owner


def set_custom_domain(
    db: Session,
    page: MonitoringStatusPage,
    raw_domain: str | None,
    *,
    user=None,
) -> dict:
    domain = frontend_domain_service.normalize_status_custom_domain(raw_domain)
    if domain is None:
        assignment = domain_service.get_assignment(
            db, "monitoring_status", "status_page", str(page.id)
        )
        if assignment is not None:
            domain_service.delete_assignment(db, assignment)
        elif page.custom_domain is not None:
            caddy_service.remove_status_vhost(page.id)
            page.custom_domain = None
            page.custom_domain_verified = False
            page.custom_domain_verification_token = None
        db.flush()
        return _domain_payload(page)

    owner = _resolve_owner(db, page, user)
    old_domain = (
        frontend_domain_service.normalize_status_custom_domain(page.custom_domain)
        if page.custom_domain
        else None
    )
    same_domain = old_domain == domain
    old_verified = bool(page.custom_domain_verified and same_domain)
    old_token = page.custom_domain_verification_token if same_domain else None
    page.custom_domain = None
    page.custom_domain_verified = False
    page.custom_domain_verification_token = None
    db.flush()
    domain_row, assignment = domain_service.upsert_legacy_assignment(
        db,
        owner,
        raw_domain=domain,
        purpose="monitoring_status",
        target_type="status_page",
        target_id=str(page.id),
        verify_token=old_token,
        verified=old_verified,
        state="active" if old_verified else None,
    )
    page.custom_domain = assignment.hostname
    page.custom_domain_verified = bool(domain_row.verified and assignment.state == "active")
    page.custom_domain_verification_token = domain_row.verify_token
    db.flush()
    return _domain_payload(page)


def verify_custom_domain(
    db: Session,
    page: MonitoringStatusPage,
    *,
    lookup_txt: Callable[[str], list[str]] | None = None,
    lookup_a: Callable[[str], list[str]] | None = None,
) -> dict:
    assignment = domain_service.get_assignment(
        db, "monitoring_status", "status_page", str(page.id)
    )
    if assignment is None:
        if not page.custom_domain or not page.custom_domain_verification_token:
            raise HTTPException(status_code=400, detail="Keine Domain konfiguriert.")
        owner = _resolve_owner(db, page)
        domain_row, assignment = domain_service.upsert_legacy_assignment(
            db,
            owner,
            raw_domain=page.custom_domain,
            purpose="monitoring_status",
            target_type="status_page",
            target_id=str(page.id),
            verify_token=page.custom_domain_verification_token,
            verified=bool(page.custom_domain_verified),
            state="active" if page.custom_domain_verified else None,
        )
    else:
        domain_row = assignment.domain
    if domain_row is None:
        raise HTTPException(status_code=400, detail="Keine Domain konfiguriert.")

    txt_result = domain_service.verify_user_domain(
        db, domain_row, lookup_txt=lookup_txt
    )
    expected_txt_host = f"_msm-verify.{domain_row.domain}"
    expected_txt_value = f"msm-verify={domain_row.verify_token}"
    if not txt_result.get("txt_ok"):
        page.custom_domain_verified = False
        db.flush()
        return {
            "verified": False,
            "txt_ok": False,
            "a_ok": False,
            "actual_ips": [],
            "expected_ips": [],
            "expected_txt_host": expected_txt_host,
            "expected_txt_value": expected_txt_value,
            "caddy_applied": False,
            "caddy_error": None,
        }

    result = domain_service.verify_assignment(db, assignment, lookup_a=lookup_a)
    page.custom_domain = assignment.hostname
    page.custom_domain_verified = bool(
        domain_row.verified and assignment.state == "active"
    )
    page.custom_domain_verification_token = domain_row.verify_token
    db.flush()
    a_fn = lookup_a or frontend_domain_service._default_lookup_a
    try:
        actual_ips = sorted(set(a_fn(assignment.hostname)))
    except Exception:
        actual_ips = []
    return {
        "verified": bool(result.get("verified")),
        "txt_ok": True,
        "a_ok": bool(result.get("a_ok")),
        "actual_ips": actual_ips,
        "expected_ips": result.get("expected_ips") or [],
        "expected_txt_host": expected_txt_host,
        "expected_txt_value": expected_txt_value,
        "caddy_applied": bool(result.get("caddy_applied")),
        "caddy_error": result.get("caddy_error") or result.get("error"),
    }
