"""Custom-Domains fuer oeffentliche Statusseiten.

Nutzt die bestehende Domain-Logik aus ``frontend_domain_service`` (Normalisierung,
Panel-/Reserviertenschutz, TXT/A-Nachweis) und ``caddy_service`` fuer TLS/VHosts
mit deaktiviertem Access-Logging.
"""

from __future__ import annotations

import secrets
from typing import Callable

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import FrontendSettings, MonitoringStatusPage
from services import caddy_service, frontend_domain_service


def _collision_check(db: Session, page: MonitoringStatusPage, domain: str) -> None:
    other_page = (
        db.query(MonitoringStatusPage)
        .filter(
            MonitoringStatusPage.custom_domain == domain,
            MonitoringStatusPage.id != page.id,
        )
        .first()
    )
    if other_page is not None:
        raise HTTPException(status_code=409, detail="Diese Domain wird bereits von einer anderen Statusseite verwendet.")
    frontend = (
        db.query(FrontendSettings)
        .filter(FrontendSettings.domain == domain)
        .first()
    )
    if frontend is not None:
        raise HTTPException(status_code=409, detail="Diese Domain wird bereits von einem anderen Server verwendet.")
    zone = frontend_domain_service.resolve_status_base_domain()
    if page.scope == "customer" and zone and domain.endswith("." + zone):
        label = domain[: -(len(zone) + 1)]
        if "." not in label:
            shadow = (
                db.query(MonitoringStatusPage)
                .filter(
                    MonitoringStatusPage.scope == "customer",
                    MonitoringStatusPage.slug == label,
                    MonitoringStatusPage.id != page.id,
                )
                .first()
            )
            if shadow is not None:
                raise HTTPException(status_code=409, detail="Diese Domain ist fuer die automatische Status-Subdomain reserviert.")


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


def set_custom_domain(db: Session, page: MonitoringStatusPage, raw_domain: str | None) -> dict:
    domain = frontend_domain_service.normalize_status_custom_domain(raw_domain)
    if domain is None:
        changed = page.custom_domain is not None
        page.custom_domain = None
        page.custom_domain_verified = False
        page.custom_domain_verification_token = None
        if changed:
            caddy_service.remove_status_vhost(page.id)
        db.flush()
        return _domain_payload(page)

    _collision_check(db, page, domain)
    if page.custom_domain != domain:
        page.custom_domain = domain
        page.custom_domain_verified = False
        page.custom_domain_verification_token = secrets.token_urlsafe(18)
        caddy_service.remove_status_vhost(page.id)
    elif not page.custom_domain_verification_token:
        page.custom_domain_verification_token = secrets.token_urlsafe(18)
    db.flush()
    return _domain_payload(page)


def verify_custom_domain(
    db: Session,
    page: MonitoringStatusPage,
    *,
    lookup_txt: Callable[[str], list[str]] | None = None,
    lookup_a: Callable[[str], list[str]] | None = None,
) -> dict:
    if not page.custom_domain or not page.custom_domain_verification_token:
        raise HTTPException(status_code=400, detail="Keine Domain konfiguriert.")
    txt_fn = lookup_txt or frontend_domain_service._default_lookup_txt
    a_fn = lookup_a or frontend_domain_service._default_lookup_a
    expected_txt = f"msm-verify={page.custom_domain_verification_token}"
    txt_records = txt_fn(f"_msm-verify.{page.custom_domain}")
    txt_ok = any(str(rec).strip().strip('"') == expected_txt for rec in txt_records)
    a_records = a_fn(page.custom_domain)
    expected_ips = frontend_domain_service.expected_panel_ips(lookup_a=a_fn)
    a_ok = bool(expected_ips) and any(ip in a_records for ip in expected_ips)

    base_payload = {
        "txt_ok": txt_ok,
        "a_ok": a_ok,
        "actual_ips": a_records,
        "expected_ips": expected_ips,
        "expected_txt_host": f"_msm-verify.{page.custom_domain}",
        "expected_txt_value": expected_txt,
    }
    if not txt_ok or not a_ok:
        page.custom_domain_verified = False
        caddy_service.remove_status_vhost(page.id)
        db.flush()
        return {"verified": False, **base_payload, "caddy_applied": False, "caddy_error": None}

    try:
        vhost_cfg = caddy_service.generate_status_vhost(
            page.custom_domain,
            page_id=page.id,
            scope=page.scope,
            server_name=page.title,
        )
    except ValueError:
        caddy_service.remove_status_vhost(page.id)
        page.custom_domain_verified = False
        db.flush()
        return {
            "verified": False,
            **base_payload,
            "caddy_applied": False,
            "caddy_error": "invalid_domain",
        }
    apply_res = caddy_service.apply_status_vhost(page.id, vhost_cfg)
    if not apply_res.success:
        caddy_service.remove_status_vhost(page.id)
        page.custom_domain_verified = False
        db.flush()
        return {
            "verified": False,
            **base_payload,
            "caddy_applied": False,
            "caddy_error": apply_res.error,
        }
    page.custom_domain_verified = True
    db.flush()
    return {"verified": True, **base_payload, "caddy_applied": True, "caddy_error": None}
