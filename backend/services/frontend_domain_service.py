"""Domain-Verwaltung, Operator-Preview-Subdomains und TXT/A-Besitznachweis."""

from __future__ import annotations

import logging
import re
import socket
import subprocess
from typing import Callable

from fastapi import HTTPException
from sqlalchemy.orm import Session

from config import settings
from models import FrontendSettings, Server
from services import caddy_service, frontend_deploy_service
from services.frontend_caddy_config import slugify_branch
from services.panel_settings_service import PanelSettingsService

logger = logging.getLogger(__name__)

_DOMAIN_RE = re.compile(
    r"^(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)
_RESERVED_DOMAIN_SUFFIXES = (
    ".local",
    ".localhost",
    ".internal",
    ".localdomain",
    ".arpa",
    ".invalid",
    ".example",
)


def _hostname_of(raw_url: str | None) -> str | None:
    from urllib.parse import urlparse

    raw = (raw_url or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    return host or None


def _panel_own_hostname() -> str | None:
    try:
        raw = PanelSettingsService.get("panel_url", "") or getattr(settings, "panel_url", "")
        return _hostname_of(raw)
    except Exception:
        return None


def _api_own_hostname() -> str | None:
    """Hostname der oeffentlichen Backend-Origin (``api_url``), falls getrennt gehostet."""
    return _hostname_of(getattr(settings, "api_url", ""))


def resolve_operator_base_domain(db=None) -> str | None:
    """Einheitliche Betreiber-Basisdomain fuer Status, Preview und Shop-Subdomains."""
    custom = (
        PanelSettingsService.get("monitoring_status_base_domain", "", db=db) or ""
    ).strip().lower().rstrip(".")
    if custom and _DOMAIN_RE.match(custom):
        return custom
    return None


def resolve_operator_preview_base_domain(db=None) -> str | None:
    """Betreiber-Preview-Domain aus derselben Basisdomain."""
    return resolve_operator_base_domain(db=db)


def resolve_status_base_domain(db=None) -> str | None:
    """Status-Zone fuer automatische Kunden-Subdomains aus der Betreiber-Basisdomain."""
    return resolve_operator_base_domain(db=db)


def normalize_status_base_domain(raw: str | None) -> str:
    """Validiert die einheitliche Betreiber-Basisdomain (leer = aus)."""
    cleaned = (raw or "").strip().lower().rstrip(".")
    if not cleaned:
        return ""
    if not _DOMAIN_RE.match(cleaned):
        raise HTTPException(
            status_code=400,
            detail="Ungueltige Basisdomain (nur Hostname, z. B. status.example.de).",
        )
    if any(cleaned.endswith(sfx) for sfx in _RESERVED_DOMAIN_SUFFIXES):
        raise HTTPException(status_code=400, detail="Lokale oder reservierte Basisdomains sind nicht zulaessig.")
    return cleaned


def normalize_status_custom_domain(raw: str | None) -> str | None:
    """Normalisiert eine Status-Custom-Domain mit Panel- und Reserviertenschutz."""
    return normalize_domain(raw)


def panel_public_base_url(request=None) -> str:
    """Kanonische Panel-Basis (ohne Slash) fuer Pfad-Fallbacks von Statusseiten."""
    if request is not None:
        raw = (PanelSettingsService.get("panel_url", "") or getattr(settings, "panel_url", "") or "").strip()
        if raw:
            if "://" not in raw:
                raw = f"https://{raw}"
            return raw.rstrip("/")
        return str(request.base_url).rstrip("/")
    raw = (PanelSettingsService.get("panel_url", "") or getattr(settings, "panel_url", "") or "").strip()
    if raw:
        if "://" not in raw:
            raw = f"https://{raw}"
        return raw.rstrip("/")
    return ""


def api_public_base_url(request=None) -> str:
    """Oeffentliche Backend-Basis (ohne Slash) fuer Statusseiten-Pfade.

    Bei getrenntem Hosting liefert das Frontend (`panel_url`) die SPA, die
    Statusseiten-Routen liegen aber im Backend (`api_url`). Ohne eigenen
    `api_url` gilt wie bei All-in-one-Installationen `panel_url`.
    """
    raw = (getattr(settings, "api_url", "") or "").strip()
    if raw:
        if "://" not in raw:
            raw = f"https://{raw}"
        return raw.rstrip("/")
    return panel_public_base_url(request)


def expected_panel_ips(lookup_a: Callable[[str], list[str]] | None = None) -> list[str]:
    """Oeffentliche IPv4-Adressen des Panels fuer den A-Record-Nachweis von Status-Domains."""
    host = _panel_own_hostname()
    if not host:
        return []
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host):
        return [host]
    fn = lookup_a or _default_lookup_a
    try:
        return sorted({ip for ip in fn(host) if ip})
    except Exception:
        return []


def build_preview_subdomain(server: Server, branch_slug: str) -> str | None:
    base = resolve_operator_preview_base_domain()
    if not base:
        return None
    proj_slug = slugify_branch(server.name, max_length=24)
    return f"{branch_slug}--{proj_slug}.{base}"


def normalize_domain(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().lower().rstrip(".")
    if not cleaned:
        return None
    if not _DOMAIN_RE.match(cleaned):
        raise HTTPException(status_code=400, detail="Ungültiger Domainname (nur Hostname ohne http:// oder Port).")
    if cleaned == "localhost" or any(cleaned.endswith(sfx) for sfx in _RESERVED_DOMAIN_SUFFIXES):
        raise HTTPException(status_code=400, detail="Lokale oder reservierte Domains sind nicht zulässig.")
    panel_host = _panel_own_hostname()
    if panel_host and cleaned == panel_host:
        raise HTTPException(status_code=400, detail="Die Panel-Domain kann nicht als Projekt-Domain verwendet werden.")
    api_host = _api_own_hostname()
    if api_host and cleaned == api_host:
        raise HTTPException(status_code=400, detail="Die API-Domain kann nicht als Projekt-Domain verwendet werden.")
    return cleaned


def set_custom_domain(
    db: Session,
    server: Server,
    raw_domain: str | None,
    *,
    user=None,
) -> FrontendSettings:
    """Kompatibilitaetspfad: schreibt zentral und projiziert in FrontendSettings."""
    from models import User
    from services import domain_service

    fs = frontend_deploy_service.get_or_create_settings(db, server)
    if raw_domain is None or not str(raw_domain).strip():
        assignment = domain_service.get_assignment(
            db, "server_web", "server", str(server.id)
        )
        if assignment is not None:
            domain_service.delete_assignment(db, assignment)
        else:
            fs.domain = None
            fs.domain_verified = False
            fs.domain_verify_token = None
            caddy_service.remove_vhost(server.id)
        db.flush()
        return fs

    old_domain = normalize_domain(fs.domain) if fs.domain else None
    old_verified = bool(fs.domain_verified)
    old_token = fs.domain_verify_token
    if user is None:
        existing = domain_service.get_assignment(
            db, "server_web", "server", str(server.id)
        )
        if existing is not None:
            user = existing.domain.owner
        else:
            user = (
                db.query(User)
                .filter(User.is_owner.is_(True))
                .order_by(User.id.asc())
                .first()
            )
    if user is None:
        raise HTTPException(status_code=400, detail="Kein Domain-Inhaber verfügbar.")
    # Eigene Altprojektion leeren, damit die zentrale Kollisionsprüfung greift.
    fs.domain = None
    fs.domain_verified = False
    fs.domain_verify_token = None
    db.flush()
    normalized = normalize_domain(raw_domain)
    same_domain = old_domain is not None and old_domain == normalized
    domain_row, assignment = domain_service.upsert_legacy_assignment(
        db,
        user,
        raw_domain=raw_domain,
        purpose="server_web",
        target_type="server",
        target_id=str(server.id),
        verify_token=old_token if same_domain else None,
        verified=bool(same_domain and old_verified),
        state="active" if (same_domain and old_verified) else None,
    )
    fs.domain = assignment.hostname
    fs.domain_verified = bool(domain_row.verified and assignment.state == "active")
    fs.domain_verify_token = domain_row.verify_token
    db.flush()
    return fs


def _default_lookup_a(domain: str) -> list[str]:
    ips: set[str] = set()
    try:
        infos = socket.getaddrinfo(domain, None, family=socket.AF_INET)
        ips.update(info[4][0] for info in infos)
    except OSError:
        pass
    if not ips:
        try:
            import dns.resolver

            answers = dns.resolver.resolve(domain, "A", lifetime=4.0)
            for rdata in answers:
                ips.add(rdata.to_text().strip())
        except Exception:
            pass
    return sorted(ips)


def _default_lookup_txt(name: str) -> list[str]:
    records: list[str] = []
    try:
        res = subprocess.run(
            ["dig", "+short", "TXT", name],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            for line in res.stdout.splitlines():
                cleaned = line.strip().strip('"').replace('" "', "")
                if cleaned:
                    records.append(cleaned)
    except Exception:
        pass
    if not records:
        try:
            import dns.resolver

            answers = dns.resolver.resolve(name, "TXT", lifetime=4.0)
            for rdata in answers:
                txt = "".join(
                    part.decode("utf-8", errors="replace") if isinstance(part, bytes) else str(part)
                    for part in getattr(rdata, "strings", ())
                ).strip()
                if txt:
                    records.append(txt)
        except Exception:
            pass
    return records


def _expected_server_ip(server: Server) -> str | None:
    if server.public_bind_ip and server.public_bind_ip not in ("0.0.0.0", "127.0.0.1"):
        return server.public_bind_ip
    if server.node is not None and getattr(server.node, "public_ip", None):
        return server.node.public_ip
    return None


def verify_domain_records(
    domain: str,
    token: str,
    expected_ips: list[str],
    *,
    lookup_txt: Callable[[str], list[str]] | None = None,
    lookup_a: Callable[[str], list[str]] | None = None,
) -> dict:
    """Prueft TXT und A-Record einer Domain gegen Token und erwartete Panel-IPs."""
    txt_fn = lookup_txt or _default_lookup_txt
    a_fn = lookup_a or _default_lookup_a
    expected_txt = f"msm-verify={token}"
    txt_records = txt_fn(f"_msm-verify.{domain}")
    txt_ok = any(str(rec).strip().strip('"') == expected_txt for rec in txt_records)
    a_records = a_fn(domain)
    a_ok = bool(expected_ips) and any(ip in a_records for ip in expected_ips)
    return {
        "txt_ok": txt_ok,
        "a_ok": a_ok,
        "actual_ips": a_records,
        "expected_ips": expected_ips,
        "expected_txt_host": f"_msm-verify.{domain}",
        "expected_txt_value": expected_txt,
    }


def verify_custom_domain(
    db: Session,
    server: Server,
    *,
    lookup_txt: Callable[[str], list[str]] | None = None,
    lookup_a: Callable[[str], list[str]] | None = None,
    user=None,
) -> dict:
    """Kompatibilitaetspfad: prueft TXT ueber den zentralen Dienst und Caddy."""
    from services import domain_service

    fs = frontend_deploy_service.get_or_create_settings(db, server)
    assignment = domain_service.get_assignment(
        db, "server_web", "server", str(server.id)
    )
    if assignment is None:
        if not fs.domain or not fs.domain_verify_token:
            raise HTTPException(status_code=400, detail="Keine Domain konfiguriert.")
        domain_row, assignment = domain_service.upsert_legacy_assignment(
            db,
            user or _legacy_owner(db),
            raw_domain=fs.domain,
            purpose="server_web",
            target_type="server",
            target_id=str(server.id),
            verify_token=fs.domain_verify_token,
            verified=True if fs.domain_verified else False,
            state="active" if fs.domain_verified else None,
        )
    else:
        domain_row = assignment.domain
    if domain_row is None:
        raise HTTPException(status_code=400, detail="Keine Domain konfiguriert.")

    expected_ip = _expected_server_ip(server)
    txt_result = domain_service.verify_user_domain(
        db, domain_row, lookup_txt=lookup_txt
    )
    expected_txt_host = f"_msm-verify.{domain_row.domain}"
    expected_txt_value = f"msm-verify={domain_row.verify_token}"
    if not txt_result.get("txt_ok"):
        fs.domain_verified = False
        db.flush()
        return {
            "verified": False,
            "txt_ok": False,
            "a_ok": False,
            "actual_ips": [],
            "expected_txt_host": expected_txt_host,
            "expected_txt_value": expected_txt_value,
            "expected_ip": expected_ip,
        }

    result = domain_service.verify_assignment(db, assignment, lookup_a=lookup_a)
    fs.domain = assignment.hostname
    fs.domain_verified = bool(
        domain_row.verified and assignment.state == "active"
    )
    fs.domain_verify_token = domain_row.verify_token
    db.flush()
    a_fn = lookup_a or _default_lookup_a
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
        "expected_ip": expected_ip,
        "caddy_applied": bool(result.get("caddy_applied")),
        "caddy_error": result.get("caddy_error") or result.get("error"),
    }


def _legacy_owner(db: Session):
    from models import User

    owner = (
        db.query(User)
        .filter(User.is_owner.is_(True))
        .order_by(User.id.asc())
        .first()
    )
    if owner is None:
        raise HTTPException(status_code=400, detail="Kein Domain-Inhaber verfügbar.")
    return owner
