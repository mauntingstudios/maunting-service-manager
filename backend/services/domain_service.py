"""Zentrale Fachlogik fuer Nutzer-Domains, Zuordnungen und Betreiber-Trennung.

Nutzt die vorhandenen Bausteine aus ``frontend_domain_service`` (Normalisierung,
Panel-IPs, DNS-Nachweis), ``caddy_service`` (VHost-Renderer/Apply) und
``cloudflare_service`` (Provider-Adapter). Kein zweiter Schreibpfad fuer
bestehende Altspalten; die Umstellung der Verbraucher folgt in Etappe 2.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from config import settings
from models import (
    DOMAIN_PURPOSES,
    DOMAIN_TARGET_TYPES,
    AiProject,
    DomainAssignment,
    FrontendSettings,
    MonitoringStatusPage,
    Server,
    User,
    UserDomain,
)
from services import (
    caddy_service,
    cloudflare_service,
    domain_quota_service,
    frontend_deploy_service,
    frontend_domain_service,
    monitoring_quota_service,
)
from services.panel_settings_service import PanelSettingsService

logger = logging.getLogger(__name__)

_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_PURPOSE_TARGET_TYPE = {
    "ai_project_prod": "ai_project",
    "server_connect": "server",
    "server_web": "server",
    "monitoring_status": "status_page",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _clean(raw: str | None) -> str:
    return (raw or "").strip().lower().rstrip(".")


def _hostname_from_url(raw: str | None) -> str | None:
    try:
        from urllib.parse import urlparse

        value = (raw or "").strip()
        if not value:
            return None
        parsed = urlparse(value if "://" in value else f"https://{value}")
        host = _clean(parsed.hostname)
        return host or None
    except Exception:
        return None


def _panel_host(db: Session | None = None) -> str | None:
    raw = PanelSettingsService.get("panel_url", "", db=db) or getattr(
        settings, "panel_url", ""
    )
    return _hostname_from_url(raw)


def domains_overlap(a: str | None, b: str | None) -> bool:
    """Gleichheit oder Sub-/Elterndomain-Beziehung zwischen zwei Hostnamen."""
    ca, cb = _clean(a), _clean(b)
    if not ca or not cb:
        return False
    return ca == cb or ca.endswith("." + cb) or cb.endswith("." + ca)


def operator_domains(db: Session | None = None) -> list[str]:
    """Alle Betreiber-/Basis-Domains, die Nutzer-Domains nicht beanspruchen duerfen."""
    values: list[str] = []
    panel = _panel_host(db)
    if panel:
        values.append(panel)
    for key in (
        "monitoring_status_base_domain",
        "shop_policy_auto_subdomain_zone",
        "frontend_preview_domain",
        "cloudflare_default_zone",
    ):
        raw = _clean(PanelSettingsService.get(key, "", db=db))
        if raw and frontend_domain_service._DOMAIN_RE.match(raw):
            values.append(raw)
    return sorted({value for value in values if value})


def _projected_legacy_keys(
    db: Session,
) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """Liefert (server_web, monitoring_status)-Schluessel zentraler Zuordnungen.

    Jeder Eintrag ``(target_id, hostname)`` identifiziert Altspalten-Zeilen,
    die per ``_sync_legacy_projection`` aus einer ``DomainAssignment`` stammen.
    """
    server_web: set[tuple[str, str]] = set()
    monitoring_status: set[tuple[str, str]] = set()
    rows = (
        db.query(
            DomainAssignment.purpose,
            DomainAssignment.target_id,
            DomainAssignment.hostname,
        )
        .filter(DomainAssignment.purpose.in_(("server_web", "monitoring_status")))
        .all()
    )
    for purpose, target_id, hostname in rows:
        cleaned = _clean(hostname)
        target = str(target_id or "").strip()
        if not cleaned or not target:
            continue
        if purpose == "server_web":
            server_web.add((target, cleaned))
        elif purpose == "monitoring_status":
            monitoring_status.add((target, cleaned))
    return server_web, monitoring_status


def _legacy_domains(db: Session) -> list[str]:
    """Altspalten-Werte, die noch keiner zentralen UserDomain zugeordnet sind.

    Migrierte sowie per ``_sync_legacy_projection`` aus einer ``DomainAssignment``
    gespiegelte Eintraege (inkl. Subdomains) gelten nicht als fremder Altbestand.
    """
    zentral = {_clean(domain) for (domain,) in db.query(UserDomain.domain).all()}
    server_web_keys, status_page_keys = _projected_legacy_keys(db)
    values: list[str] = []
    for server_id, value in (
        db.query(FrontendSettings.server_id, FrontendSettings.domain)
        .filter(FrontendSettings.domain.isnot(None))
        .all()
    ):
        cleaned = _clean(value)
        if (
            cleaned
            and cleaned not in zentral
            and (str(server_id), cleaned) not in server_web_keys
        ):
            values.append(cleaned)
    for page_id, value in (
        db.query(MonitoringStatusPage.id, MonitoringStatusPage.custom_domain)
        .filter(MonitoringStatusPage.custom_domain.isnot(None))
        .all()
    ):
        cleaned = _clean(value)
        if (
            cleaned
            and cleaned not in zentral
            and (str(page_id), cleaned) not in status_page_keys
        ):
            values.append(cleaned)
    return values


def verified_user_domain_conflict(db: Session, candidate: str | None) -> str | None:
    """Liefert die kollidierende verifizierte Nutzer-Domain oder ``None``."""
    cleaned = _clean(candidate)
    if not cleaned:
        return None
    rows = (
        db.query(UserDomain.domain)
        .filter(UserDomain.verified.is_(True))
        .all()
    )
    for (domain,) in rows:
        if domains_overlap(cleaned, domain):
            return domain
    # Altprojektionen ohne zentralen Datensatz (z. B. FrontendSettings werden
    # von der Datenmigration nicht uebernommen) muessen Betreiber-Domains genauso
    # blockieren wie zentrale verifizierte Nutzer-Domains.
    for (value,) in (
        db.query(FrontendSettings.domain)
        .filter(
            FrontendSettings.domain.isnot(None),
            FrontendSettings.domain_verified.is_(True),
        )
        .all()
    ):
        legacy = _clean(value)
        if legacy and domains_overlap(cleaned, legacy):
            return legacy
    for (value,) in (
        db.query(MonitoringStatusPage.custom_domain)
        .filter(
            MonitoringStatusPage.custom_domain.isnot(None),
            MonitoringStatusPage.custom_domain_verified.is_(True),
        )
        .all()
    ):
        legacy = _clean(value)
        if legacy and domains_overlap(cleaned, legacy):
            return legacy
    return None


def assert_operator_domain_allowed(db: Session, candidate: str | None) -> None:
    """Symmetrische Pruefung beim Speichern einer Betreiber-/Basis-Domain."""
    conflict = verified_user_domain_conflict(db, candidate)
    if conflict is not None:
        raise HTTPException(
            status_code=409,
            detail="Die Betreiber-Domain überschneidet sich mit einer verifizierten Nutzer-Domain.",
        )


def assert_user_domain_allowed(
    db: Session,
    raw_domain: str | None,
    *,
    owner_user_id: int | None = None,
    exclude_id: int | None = None,
) -> str:
    """Normalisiert und prueft eine Nutzer-Domain gegen Betreiber, Nutzer und Altbestand."""
    if raw_domain is None or not str(raw_domain).strip():
        raise HTTPException(status_code=400, detail="Bitte eine Domain angeben.")
    cleaned = frontend_domain_service.normalize_domain(str(raw_domain))
    if not cleaned:
        raise HTTPException(status_code=400, detail="Bitte eine Domain angeben.")
    for operator in operator_domains(db):
        if domains_overlap(cleaned, operator):
            raise HTTPException(
                status_code=400,
                detail="Diese Domain überschneidet sich mit einer Betreiber-Domain.",
            )
    query = db.query(UserDomain)
    if exclude_id is not None:
        query = query.filter(UserDomain.id != exclude_id)
    for row in query.all():
        if domains_overlap(cleaned, row.domain):
            raise HTTPException(
                status_code=409,
                detail="Diese Domain kollidiert mit einer bereits hinterlegten Domain.",
            )
    for legacy in _legacy_domains(db):
        if domains_overlap(cleaned, legacy):
            raise HTTPException(
                status_code=409,
                detail="Diese Domain wird bereits in einer bestehenden Domain-Konfiguration verwendet.",
            )
    return cleaned


def assignment_to_dict(assignment: DomainAssignment) -> dict[str, Any]:
    return {
        "id": assignment.id,
        "domain_id": assignment.domain_id,
        "purpose": assignment.purpose,
        "hostname": assignment.hostname,
        "label": assignment.label,
        "target_type": assignment.target_type,
        "target_id": assignment.target_id,
        "state": assignment.state,
        "last_checked_at": _iso(assignment.last_checked_at),
        "last_error": assignment.last_error,
        "provider_zone_id": assignment.provider_zone_id,
        "provider_record_ids": assignment.provider_record_ids,
        "created_at": _iso(assignment.created_at),
        "updated_at": _iso(assignment.updated_at),
    }


def domain_to_dict(domain: UserDomain) -> dict[str, Any]:
    token = domain.verify_token
    return {
        "id": domain.id,
        "domain": domain.domain,
        "verified": bool(domain.verified),
        "verified_at": _iso(domain.verified_at),
        "last_checked_at": _iso(domain.last_checked_at),
        "last_error": domain.last_error,
        "verify_token": token,
        "expected_txt_host": f"_msm-verify.{domain.domain}",
        "expected_txt_value": f"msm-verify={token}",
        "created_at": _iso(domain.created_at),
        "updated_at": _iso(domain.updated_at),
        "assignments": [assignment_to_dict(item) for item in domain.assignments],
    }


def get_owned_domain(db: Session, user: User, domain_id: int) -> UserDomain:
    row = db.get(UserDomain, int(domain_id))
    if row is None or row.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="Domain nicht gefunden")
    return row


def _require_quota_for_new_domain(db: Session, user: User) -> None:
    quota = domain_quota_service.resolve(db, user)
    if not quota.domains_enabled:
        raise HTTPException(
            status_code=403,
            detail="Eigene Domains sind in deiner aktuellen Rolle oder Stufe nicht freigeschaltet.",
        )
    if quota.max_domains is not None:
        count = domain_quota_service.count_user_domains(db, user.id)
        if count >= quota.max_domains:
            raise HTTPException(
                status_code=403,
                detail=f"Domain-Limit erreicht ({count}/{quota.max_domains}).",
            )


def create_user_domain(db: Session, user: User, raw_domain: str) -> UserDomain:
    _require_quota_for_new_domain(db, user)
    domain = assert_user_domain_allowed(db, raw_domain, owner_user_id=user.id)
    row = UserDomain(
        owner_user_id=user.id,
        domain=domain,
        verify_token=secrets.token_urlsafe(18),
        verified=False,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Diese Domain ist bereits hinterlegt.",
        ) from exc
    return row


def get_assignment(
    db: Session, purpose: str, target_type: str, target_id: str
) -> DomainAssignment | None:
    return (
        db.query(DomainAssignment)
        .filter(
            DomainAssignment.target_type == target_type,
            DomainAssignment.target_id == str(target_id),
            DomainAssignment.purpose == purpose,
        )
        .first()
    )


def active_assignment(
    db: Session | None, purpose: str, target_type: str, target_id: str
) -> DomainAssignment | None:
    """Aktive Zuordnung mit verifizierter Basisdomain fuer Zweck und Ziel."""
    if db is None:
        return None
    return (
        db.query(DomainAssignment)
        .join(UserDomain, UserDomain.id == DomainAssignment.domain_id)
        .filter(
            DomainAssignment.target_type == target_type,
            DomainAssignment.target_id == str(target_id),
            DomainAssignment.purpose == purpose,
            DomainAssignment.state == "active",
            UserDomain.verified.is_(True),
        )
        .first()
    )


def resolve_server_connect_hostname(db: Session, server: Server) -> str | None:
    """Zentrale Server-Verbindungsdomain vor der Betreiber-Auto-Subdomain."""
    assignment = active_assignment(
        db, "server_connect", "server", str(server.id)
    )
    if assignment is not None:
        return assignment.hostname
    raw = (server.public_hostname or "").strip().lower().rstrip(".")
    return raw or None


def resolve_server_connect_hostnames(
    db: Session, servers: list[Server]
) -> dict[int, str]:
    """Verbindungs-Hostnamen fuer viele Server in einer Abfrage (kein N+1)."""
    if not servers:
        return {}
    target_ids = [str(server.id) for server in servers]
    rows = (
        db.query(DomainAssignment.target_id, DomainAssignment.hostname)
        .join(UserDomain, UserDomain.id == DomainAssignment.domain_id)
        .filter(
            DomainAssignment.target_type == "server",
            DomainAssignment.purpose == "server_connect",
            DomainAssignment.state == "active",
            DomainAssignment.target_id.in_(target_ids),
            UserDomain.verified.is_(True),
        )
        .all()
    )
    by_target = {str(target_id): hostname for target_id, hostname in rows}
    result: dict[int, str] = {}
    for server in servers:
        hostname = by_target.get(str(server.id)) or (
            (server.public_hostname or "").strip().lower().rstrip(".") or None
        )
        if hostname:
            result[server.id] = hostname
    return result


def _sync_legacy_projection(db: Session, assignment: DomainAssignment) -> None:
    """Spiegelt eine zentrale Zuordnung in die alten Kompatibilitaetsspalten."""
    domain = assignment.domain or db.get(UserDomain, assignment.domain_id)
    if domain is None:
        return
    active = bool(domain.verified and assignment.state == "active")
    try:
        target_id = int(assignment.target_id)
    except (TypeError, ValueError):
        return
    if assignment.purpose == "server_web":
        fs = db.get(FrontendSettings, target_id)
        if fs is None:
            return
        fs.domain = assignment.hostname
        fs.domain_verified = active
        fs.domain_verify_token = domain.verify_token
    elif assignment.purpose == "monitoring_status":
        page = db.get(MonitoringStatusPage, target_id)
        if page is None:
            return
        page.custom_domain = assignment.hostname
        page.custom_domain_verified = active
        page.custom_domain_verification_token = domain.verify_token


def _clear_legacy_projection(db: Session, assignment: DomainAssignment) -> None:
    """Entfernt die Kompatibilitaetsprojektion beim Loeschen einer Zuordnung."""
    if assignment.purpose == "server_web":
        try:
            fs = db.get(FrontendSettings, int(assignment.target_id))
        except (TypeError, ValueError):
            return
        if fs is not None and fs.domain == assignment.hostname:
            fs.domain = None
            fs.domain_verified = False
            fs.domain_verify_token = None
    elif assignment.purpose == "monitoring_status":
        try:
            page = db.get(MonitoringStatusPage, int(assignment.target_id))
        except (TypeError, ValueError):
            return
        if page is not None and page.custom_domain == assignment.hostname:
            page.custom_domain = None
            page.custom_domain_verified = False
            page.custom_domain_verification_token = None


def upsert_legacy_assignment(
    db: Session,
    user: User,
    *,
    raw_domain: str,
    purpose: str,
    target_type: str,
    target_id: str,
    verify_token: str | None = None,
    verified: bool = False,
    state: str | None = None,
) -> tuple[UserDomain, DomainAssignment]:
    """Kompatibilitaetspfad der Alt-Endpunkte: fuehrt in das zentrale Modell.

    Alte Endpunkte erlaubten einen unverifizierten Zwischenschritt. Die Domain
    wird dabei als zentraler UserDomain-Eintrag angelegt und die Zuordnung im
    passenden Zustand gespeichert; die Altspalten werden danach projiziert.
    """
    cleaned = frontend_domain_service.normalize_domain(raw_domain)
    if not cleaned:
        raise HTTPException(status_code=400, detail="Bitte eine Domain angeben.")
    domain = db.query(UserDomain).filter(UserDomain.domain == cleaned).first()
    if domain is not None:
        if domain.owner_user_id != user.id:
            raise HTTPException(
                status_code=409,
                detail="Diese Domain ist bereits bei einem anderen Konto hinterlegt.",
            )
        if verify_token and not domain.verified:
            domain.verify_token = verify_token
        if verified and not domain.verified:
            domain.verified = True
            domain.verified_at = _now()
            domain.last_error = None
    else:
        assert_user_domain_allowed(db, cleaned, owner_user_id=user.id)
        _require_quota_for_new_domain(db, user)
        domain = UserDomain(
            owner_user_id=user.id,
            domain=cleaned,
            verify_token=verify_token or secrets.token_urlsafe(18),
            verified=bool(verified),
            verified_at=_now() if verified else None,
        )
        db.add(domain)
        db.flush()
    _authorize_target(
        db, user, purpose=purpose, target_type=target_type, target_id=str(target_id)
    )
    hostname = cleaned
    if hostname != domain.domain and hostname.endswith("." + domain.domain):
        label = hostname[: -(len(domain.domain) + 1)]
    else:
        label = None
    existing = get_assignment(db, purpose, target_type, str(target_id))
    if existing is not None and existing.domain.owner_user_id != user.id:
        raise HTTPException(
            status_code=409,
            detail="Diese Zuordnung gehört bereits zu einem anderen Konto.",
        )
    _hostname_conflict(
        db,
        domain,
        hostname,
        exclude_assignment_id=existing.id if existing is not None else None,
    )
    next_state = state or ("active" if (verified and domain.verified) else "pending_dns")
    if existing is not None:
        if existing.hostname != hostname:
            _remove_assignment_routing(db, existing)
        existing.domain_id = domain.id
        existing.hostname = hostname
        existing.label = label
        existing.state = next_state
        existing.last_error = None
        existing.last_checked_at = None
        assignment = existing
    else:
        assignment = DomainAssignment(
            domain_id=domain.id,
            purpose=purpose,
            hostname=hostname,
            label=label,
            target_type=target_type,
            target_id=str(target_id),
            state=next_state,
        )
        db.add(assignment)
    db.flush()
    _sync_legacy_projection(db, assignment)
    db.flush()
    return domain, assignment


def list_user_domains(db: Session, user: User) -> list[UserDomain]:
    return (
        db.query(UserDomain)
        .filter(UserDomain.owner_user_id == user.id)
        .order_by(UserDomain.id.asc())
        .all()
    )


def _remove_assignment_routing(db: Session, assignment: DomainAssignment) -> None:
    if assignment.state == "active":
        try:
            if assignment.purpose == "monitoring_status":
                caddy_service.remove_status_vhost(int(assignment.target_id))
            elif assignment.purpose == "server_web":
                server = db.get(Server, int(assignment.target_id))
                caddy_service.remove_vhost(
                    int(assignment.target_id),
                    node=server.node if server is not None else None,
                )
            elif assignment.purpose == "ai_project_prod":
                project = db.get(AiProject, assignment.target_id)
                if project is not None:
                    from services import ai_project_service

                    workspace = ai_project_service.ensure_project_workspace(project)
                    meta = ai_project_service._ensure_env_metadata(project, workspace)
                    fe_server_id = meta.get("prod_frontend_server_id")
                    if fe_server_id:
                        caddy_service.remove_vhost(int(fe_server_id))
        except Exception as exc:
            logger.warning(
                "VHost-Aufraeumen fuer Zuordnung %s fehlgeschlagen: %s",
                assignment.id,
                exc.__class__.__name__,
            )
    _cleanup_cloudflare_records(assignment)


def _cleanup_cloudflare_records(assignment: DomainAssignment) -> None:
    records = assignment.provider_record_ids or []
    zone_id = assignment.provider_zone_id
    if not records or not zone_id:
        assignment.provider_record_ids = None
        return
    for record in records:
        if not isinstance(record, dict):
            continue
        record_id = record.get("id")
        if not record_id:
            continue
        try:
            _run_coro(cloudflare_service.delete_dns_record(zone_id, str(record_id)))
        except Exception as exc:
            logger.warning(
                "Cloudflare-Record %s fuer Zuordnung %s nicht entfernt: %s",
                record_id,
                assignment.id,
                exc.__class__.__name__,
            )
    assignment.provider_record_ids = None


def _mark_assignments_unverified(
    db: Session, domain: UserDomain, now: datetime
) -> None:
    for assignment in list(domain.assignments):
        if assignment.state == "active":
            _remove_assignment_routing(db, assignment)
            assignment.last_checked_at = now
            assignment.last_error = "Domain nicht verifiziert."
            assignment.state = "error"
            _sync_legacy_projection(db, assignment)


def verify_user_domain(
    db: Session,
    domain: UserDomain,
    *,
    lookup_txt: Callable[[str], list[str]] | None = None,
) -> dict[str, Any]:
    now = _now()
    try:
        assert_user_domain_allowed(
            db,
            domain.domain,
            owner_user_id=domain.owner_user_id,
            exclude_id=domain.id,
        )
    except HTTPException as exc:
        domain.verified = False
        domain.verified_at = None
        domain.last_checked_at = now
        domain.last_error = str(exc.detail)
        _mark_assignments_unverified(db, domain, now)
        db.flush()
        # Externes Routing/Cloudflare wurde bereits abgebaut; Zustand committen,
        # damit get_db() beim HTTPException-Rollback keinen veralteten Stand belaesst.
        db.commit()
        raise
    txt_fn = lookup_txt or frontend_domain_service._default_lookup_txt
    expected_txt = f"msm-verify={domain.verify_token}"
    txt_host = f"_msm-verify.{domain.domain}"
    records = txt_fn(txt_host)
    txt_ok = any(
        str(record).strip().strip('"') == expected_txt for record in records
    )
    domain.last_checked_at = now
    if not txt_ok:
        domain.verified = False
        domain.verified_at = None
        domain.last_error = "TXT-Eintrag fehlt oder stimmt nicht."
        _mark_assignments_unverified(db, domain, now)
        db.flush()
        return {
            "verified": False,
            "txt_ok": False,
            "expected_txt_host": txt_host,
            "expected_txt_value": expected_txt,
            "domain": domain_to_dict(domain),
        }
    domain.verified = True
    domain.verified_at = now
    domain.last_error = None
    db.flush()
    return {
        "verified": True,
        "txt_ok": True,
        "expected_txt_host": txt_host,
        "expected_txt_value": expected_txt,
        "domain": domain_to_dict(domain),
    }


def _authorize_target(
    db: Session,
    user: User,
    *,
    purpose: str,
    target_type: str,
    target_id: str,
) -> dict[str, Any]:
    if purpose not in DOMAIN_PURPOSES:
        raise HTTPException(status_code=400, detail="Unbekannter Domain-Zweck.")
    if target_type not in DOMAIN_TARGET_TYPES:
        raise HTTPException(status_code=400, detail="Unbekannter Ziel-Typ.")
    if _PURPOSE_TARGET_TYPE.get(purpose) != target_type:
        raise HTTPException(
            status_code=400,
            detail="Ziel-Typ passt nicht zum Domain-Zweck.",
        )
    if target_type == "server":
        try:
            server_id = int(target_id)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Ungültige Server-ID.") from exc
        server = db.get(Server, server_id)
        if server is None:
            raise HTTPException(status_code=404, detail="Server nicht gefunden")
        from services.permission_service import has_server_permission

        if not getattr(user, "is_owner", False) and not (
            has_server_permission(db, user, server.id, "server.config.write")
            or has_server_permission(db, user, server.id, "server.files.write")
        ):
            raise HTTPException(status_code=403, detail="Keine Berechtigung für diesen Server.")
        return {"server": server}
    if target_type == "ai_project":
        from services.ai_project_service import AiProjectError, get_project

        try:
            project = get_project(db, user, target_id)
        except AiProjectError as exc:
            raise HTTPException(
                status_code=404, detail="KI-Projekt nicht gefunden oder kein Zugriff."
            ) from exc
        return {"project": project}
    try:
        page_id = int(target_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Ungültige Statusseiten-ID.") from exc
    page = db.get(MonitoringStatusPage, page_id)
    if page is None:
        raise HTTPException(status_code=404, detail="Statusseite nicht gefunden")
    from services.permission_service import has_global_permission

    if page.scope == "operator":
        if not has_global_permission(db, user, "monitoring.operator.manage"):
            raise HTTPException(status_code=403, detail="Keine Berechtigung")
    else:
        if page.owner_user_id != user.id:
            raise HTTPException(status_code=404, detail="Statusseite nicht gefunden")
        if not has_global_permission(db, user, "monitoring.status_page.manage"):
            raise HTTPException(status_code=403, detail="Keine Berechtigung")
        quota = monitoring_quota_service.resolve(db, user)
        if not quota.monitoring_custom_domain_enabled:
            raise HTTPException(
                status_code=403,
                detail="Eigene Domains sind in deiner aktuellen Stufe nicht freigeschaltet.",
            )
    return {"status_page": page}


def _derive_hostname(
    domain: UserDomain,
    *,
    hostname: str | None,
    label: str | None,
) -> tuple[str, str | None]:
    base = domain.domain
    clean_hostname = _clean(hostname) if hostname else ""
    clean_label = _clean(label) if label else ""
    if clean_hostname:
        if not frontend_domain_service._DOMAIN_RE.match(clean_hostname):
            raise HTTPException(
                status_code=400,
                detail="Ungültiger Hostname (nur Hostname ohne http:// oder Port).",
            )
        if any(
            clean_hostname.endswith(suffix)
            for suffix in frontend_domain_service._RESERVED_DOMAIN_SUFFIXES
        ):
            raise HTTPException(
                status_code=400,
                detail="Lokale oder reservierte Hostnamen sind nicht zulässig.",
            )
        if clean_hostname != base and not clean_hostname.endswith("." + base):
            raise HTTPException(
                status_code=400,
                detail="Der Hostname muss zur gewählten Domain gehören.",
            )
        prefix = clean_hostname[: -(len(base) + 1)] if clean_hostname != base else ""
        label_value = prefix if prefix and len(prefix) <= 63 else None
        if clean_label:
            if not _LABEL_RE.match(clean_label):
                raise HTTPException(status_code=400, detail="Ungültiges Subdomain-Label.")
            if clean_hostname != f"{clean_label}.{base}":
                raise HTTPException(
                    status_code=400,
                    detail="Label und Hostname passen nicht zusammen.",
                )
            label_value = clean_label
        return clean_hostname, label_value
    if clean_label:
        if not _LABEL_RE.match(clean_label):
            raise HTTPException(status_code=400, detail="Ungültiges Subdomain-Label.")
        return f"{clean_label}.{base}", clean_label
    return base, None


def _hostname_conflict(
    db: Session,
    domain: UserDomain,
    hostname: str,
    *,
    exclude_assignment_id: int | None = None,
) -> None:
    for operator in operator_domains(db):
        if domains_overlap(hostname, operator):
            raise HTTPException(
                status_code=400,
                detail="Dieser Hostname überschneidet sich mit einer Betreiber-Domain.",
            )
    for other_domain in db.query(UserDomain).filter(UserDomain.id != domain.id).all():
        if domains_overlap(hostname, other_domain.domain):
            raise HTTPException(
                status_code=409,
                detail="Dieser Hostname kollidiert mit einer anderen Domain.",
            )
    for legacy in _legacy_domains(db):
        if domains_overlap(hostname, legacy):
            raise HTTPException(
                status_code=409,
                detail="Dieser Hostname wird bereits in einer bestehenden Domain-Konfiguration verwendet.",
            )
    query = db.query(DomainAssignment.id).filter(DomainAssignment.hostname == hostname)
    if exclude_assignment_id is not None:
        query = query.filter(DomainAssignment.id != exclude_assignment_id)
    if query.first() is not None:
        raise HTTPException(
            status_code=409,
            detail="Dieser Hostname ist bereits einer Zuordnung zugewiesen.",
        )


def create_or_update_assignment(
    db: Session,
    user: User,
    domain: UserDomain,
    *,
    purpose: str,
    target_type: str,
    target_id: str,
    hostname: str | None = None,
    label: str | None = None,
    provider_zone_id: str | None = None,
) -> DomainAssignment:
    if domain.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="Domain nicht gefunden")
    if not domain.verified:
        raise HTTPException(
            status_code=409,
            detail="Die Domain muss zuerst verifiziert werden.",
        )
    target_id_clean = str(target_id).strip()
    if not target_id_clean:
        raise HTTPException(status_code=400, detail="Ziel-ID fehlt.")
    _authorize_target(
        db,
        user,
        purpose=purpose,
        target_type=target_type,
        target_id=target_id_clean,
    )
    clean_hostname, clean_label = _derive_hostname(
        domain, hostname=hostname, label=label
    )
    existing = (
        db.query(DomainAssignment)
        .filter(
            DomainAssignment.target_type == target_type,
            DomainAssignment.target_id == target_id_clean,
            DomainAssignment.purpose == purpose,
        )
        .first()
    )
    if existing is not None and existing.domain.owner_user_id != user.id:
        raise HTTPException(
            status_code=409,
            detail="Diese Zuordnung gehört bereits zu einem anderen Konto.",
        )
    _hostname_conflict(
        db,
        domain,
        clean_hostname,
        exclude_assignment_id=existing.id if existing is not None else None,
    )
    zone = (provider_zone_id or "").strip() or None
    if existing is not None:
        if existing.hostname != clean_hostname or (existing.provider_zone_id or None) != zone:
            _remove_assignment_routing(db, existing)
        existing.domain_id = domain.id
        existing.hostname = clean_hostname
        existing.label = clean_label
        existing.provider_zone_id = zone
        existing.state = "pending_dns"
        existing.last_error = None
        existing.last_checked_at = None
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=409,
                detail="Hostname oder Zuordnung ist bereits vergeben.",
            ) from exc
        _sync_legacy_projection(db, existing)
        db.flush()
        return existing
    assignment = DomainAssignment(
        domain_id=domain.id,
        purpose=purpose,
        hostname=clean_hostname,
        label=clean_label,
        target_type=target_type,
        target_id=target_id_clean,
        state="pending_dns",
        provider_zone_id=zone,
    )
    db.add(assignment)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Hostname oder Zuordnung ist bereits vergeben.",
        ) from exc
    _sync_legacy_projection(db, assignment)
    db.flush()
    return assignment


def _run_coro(coro: Any) -> Any:
    """Fuehrt eine async Cloudflare-Coroutine sicher aus synchronem Kontext aus."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result(timeout=20.0)


def _ensure_cloudflare_record(
    assignment: DomainAssignment, target_ip: str
) -> tuple[bool, str | None]:
    if not assignment.provider_zone_id:
        return False, None
    try:
        result = _run_coro(
            cloudflare_service.create_dns_record(
                assignment.provider_zone_id,
                assignment.hostname,
                "A",
                target_ip,
                proxied=False,
                ttl=120,
            )
        )
    except Exception as exc:
        return False, f"Cloudflare-Fehler: {exc.__class__.__name__}"
    record_id = str((result or {}).get("id") or "")
    if not record_id:
        return False, "Cloudflare hat keine Record-ID geliefert."
    records = list(assignment.provider_record_ids or [])
    records.append(
        {
            "id": record_id,
            "type": "A",
            "name": assignment.hostname,
            "content": target_ip,
        }
    )
    assignment.provider_record_ids = records
    return True, None


def _assignment_target_context(
    db: Session, assignment: DomainAssignment
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        if assignment.purpose in ("server_connect", "server_web"):
            server = db.get(Server, int(assignment.target_id))
            if server is None:
                return None, "Server nicht gefunden."
            return {"server": server}, None
        if assignment.purpose == "ai_project_prod":
            project = db.get(AiProject, assignment.target_id)
            if project is None:
                return None, "KI-Projekt nicht gefunden."
            return {"project": project}, None
        page = db.get(MonitoringStatusPage, int(assignment.target_id))
        if page is None:
            return None, "Statusseite nicht gefunden."
        return {"status_page": page}, None
    except (TypeError, ValueError):
        return None, "Ungültige Ziel-ID."


def _verify_result(
    assignment: DomainAssignment,
    *,
    a_ok: bool = False,
    expected_ips: list[str] | None = None,
    cloudflare_applied: bool = False,
    caddy_applied: bool = False,
    caddy_error: str | None = None,
) -> dict[str, Any]:
    return {
        "verified": assignment.state == "active",
        "state": assignment.state,
        "a_ok": a_ok,
        "expected_ips": list(expected_ips or []),
        "cloudflare_applied": cloudflare_applied,
        "caddy_applied": caddy_applied,
        "caddy_error": caddy_error,
        "error": assignment.last_error,
        "assignment": assignment_to_dict(assignment),
    }


def _mark_assignment_error(
    db: Session, assignment: DomainAssignment, message: str
) -> dict[str, Any]:
    if assignment.state == "active":
        # Eine nicht mehr gueltige Zuordnung darf kein Caddy-Routing und keine
        # Cloudflare-Records weiterbetreiben (wie im alten Status-Pfad).
        _remove_assignment_routing(db, assignment)
    assignment.state = "error"
    assignment.last_error = message
    _sync_legacy_projection(db, assignment)
    db.flush()
    return _verify_result(assignment)


def verify_assignment(
    db: Session,
    assignment: DomainAssignment,
    *,
    lookup_a: Callable[[str], list[str]] | None = None,
) -> dict[str, Any]:
    assignment.last_checked_at = _now()
    domain = assignment.domain or db.get(UserDomain, assignment.domain_id)
    if domain is None or not domain.verified:
        return _mark_assignment_error(db, assignment, "Domain nicht verifiziert.")
    for operator in operator_domains(db):
        if domains_overlap(assignment.hostname, operator):
            return _mark_assignment_error(
                db,
                assignment,
                "Hostname überschneidet sich mit einer Betreiber-Domain.",
            )
    context, target_error = _assignment_target_context(db, assignment)
    if context is None:
        return _mark_assignment_error(
            db, assignment, target_error or "Ziel nicht gefunden."
        )
    a_fn = lookup_a or frontend_domain_service._default_lookup_a
    cloudflare_applied = False
    caddy_applied = False
    caddy_error: str | None = None
    if assignment.purpose in ("server_connect", "server_web"):
        expected_ip = frontend_domain_service._expected_server_ip(context["server"])
        expected_ips = [expected_ip] if expected_ip else []
    else:
        expected_ips = (
            frontend_domain_service.expected_panel_ips(lookup_a=a_fn)
            if lookup_a is not None
            else frontend_domain_service.expected_panel_ips()
        )
    a_ok = bool(expected_ips) and any(
        ip in a_fn(assignment.hostname) for ip in expected_ips
    )
    if (
        not a_ok
        and assignment.provider_zone_id
        and expected_ips
        and not assignment.provider_record_ids
    ):
        created, cloudflare_error = _ensure_cloudflare_record(
            assignment, expected_ips[0]
        )
        if created:
            a_ok = True
            cloudflare_applied = True
        elif cloudflare_error:
            result = _mark_assignment_error(db, assignment, cloudflare_error)
            result["expected_ips"] = expected_ips
            return result
    if not a_ok:
        message = (
            "A-Record zeigt nicht auf die erwartete Server-IP."
            if assignment.purpose in ("server_connect", "server_web")
            else "A-Record zeigt nicht auf die erwartete Panel-IP."
        )
        result = _mark_assignment_error(db, assignment, message)
        result["expected_ips"] = expected_ips
        result["cloudflare_applied"] = cloudflare_applied
        return result

    if assignment.purpose == "server_web":
        server = context["server"]
        try:
            config_text = caddy_service.generate_proxy_vhost(
                server.id,
                assignment.hostname,
                frontend_deploy_service._server_web_port(server),
                server_name=server.name,
            )
            apply_result = caddy_service.apply_vhost(
                server.id, config_text, node=server.node
            )
        except Exception as exc:
            apply_result = caddy_service.ApplyVhostResult(False, exc.__class__.__name__)
        if apply_result.success:
            caddy_applied = True
            assignment.state = "active"
            assignment.last_error = None
        else:
            caddy_error = apply_result.error or "caddy_apply_failed"
            assignment.state = "error"
            assignment.last_error = f"Caddy-Fehler: {caddy_error}"
    elif assignment.purpose == "monitoring_status":
        page = context["status_page"]
        try:
            config_text = caddy_service.generate_status_vhost(
                assignment.hostname,
                page_id=page.id,
                scope=page.scope,
                server_name=page.title,
            )
        except ValueError:
            caddy_service.remove_status_vhost(page.id)
            caddy_error = "invalid_domain"
            assignment.state = "error"
            assignment.last_error = f"Caddy-Fehler: {caddy_error}"
        else:
            apply_result = caddy_service.apply_status_vhost(page.id, config_text)
            if apply_result.success:
                caddy_applied = True
                assignment.state = "active"
                assignment.last_error = None
            else:
                caddy_service.remove_status_vhost(page.id)
                caddy_error = apply_result.error or "caddy_apply_failed"
                assignment.state = "error"
                assignment.last_error = f"Caddy-Fehler: {caddy_error}"
    else:
        assignment.state = "active"
        assignment.last_error = None
    _sync_legacy_projection(db, assignment)
    db.flush()
    return _verify_result(
        assignment,
        a_ok=True,
        expected_ips=expected_ips,
        cloudflare_applied=cloudflare_applied,
        caddy_applied=caddy_applied,
        caddy_error=caddy_error,
    )


def delete_assignment(db: Session, assignment: DomainAssignment) -> None:
    _remove_assignment_routing(db, assignment)
    _clear_legacy_projection(db, assignment)
    db.delete(assignment)
    db.flush()


def delete_user_domain(db: Session, domain: UserDomain) -> None:
    for assignment in list(domain.assignments):
        _remove_assignment_routing(db, assignment)
        _clear_legacy_projection(db, assignment)
    db.delete(domain)
    db.flush()
