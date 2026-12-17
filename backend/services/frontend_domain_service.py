"""Domain-Verwaltung, Operator-Preview-Subdomains und TXT/A-Besitznachweis."""

from __future__ import annotations

import logging
import re
import secrets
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


def resolve_operator_preview_base_domain() -> str | None:
    """Optionale Betreiber-Preview-Domain mit Fallback auf cloudflare_default_zone."""
    custom = (PanelSettingsService.get("frontend_preview_domain", "") or "").strip().lower()
    if custom and _DOMAIN_RE.match(custom):
        return custom
    zone = (PanelSettingsService.get("cloudflare_default_zone", "") or "").strip().lower()
    if zone and _DOMAIN_RE.match(zone):
        return zone
    return None


def resolve_status_base_domain(db=None) -> str | None:
    """Status-Zone fuer automatische Kunden-Subdomains (Fallback cloudflare_default_zone)."""
    custom = (PanelSettingsService.get("monitoring_status_base_domain", "", db=db) or "").strip().lower().rstrip(".")
    if custom and _DOMAIN_RE.match(custom):
        return custom
    zone = (PanelSettingsService.get("cloudflare_default_zone", "", db=db) or "").strip().lower().rstrip(".")
    if zone and _DOMAIN_RE.match(zone):
        return zone
    return None


def normalize_status_base_domain(raw: str | None) -> str:
    """Validiert die optionale Status-Zone (leer = aus, Fallback auf cloudflare_default_zone)."""
    cleaned = (raw or "").strip().lower().rstrip(".")
    if not cleaned:
        return ""
    if not _DOMAIN_RE.match(cleaned):
        raise HTTPException(
            status_code=400,
            detail="Ungueltige Status-Zone (nur Hostname, z. B. status.example.de).",
        )
    if any(cleaned.endswith(sfx) for sfx in _RESERVED_DOMAIN_SUFFIXES):
        raise HTTPException(status_code=400, detail="Lokale oder reservierte Status-Zonen sind nicht zulaessig.")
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


def set_custom_domain(db: Session, server: Server, raw_domain: str | None) -> FrontendSettings:
    fs = frontend_deploy_service.get_or_create_settings(db, server)
    domain = normalize_domain(raw_domain)
    if domain is None:
        fs.domain = None
        fs.domain_verified = False
        fs.domain_verify_token = None
        caddy_service.remove_vhost(server.id)
        db.flush()
        return fs

    collision = (
        db.query(FrontendSettings)
        .filter(
            FrontendSettings.domain == domain,
            FrontendSettings.server_id != server.id,
        )
        .first()
    )
    if collision is not None:
        raise HTTPException(status_code=409, detail="Diese Domain wird bereits von einem anderen Server verwendet.")

    if fs.domain != domain:
        fs.domain = domain
        fs.domain_verified = False
        fs.domain_verify_token = secrets.token_urlsafe(18)
    elif not fs.domain_verify_token:
        fs.domain_verify_token = secrets.token_urlsafe(18)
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
) -> dict:
    fs = frontend_deploy_service.get_or_create_settings(db, server)
    if not fs.domain or not fs.domain_verify_token:
        raise HTTPException(status_code=400, detail="Keine Domain konfiguriert.")

    expected_ip = _expected_server_ip(server)
    check = verify_domain_records(
        fs.domain,
        fs.domain_verify_token,
        [expected_ip] if expected_ip else [],
        lookup_txt=lookup_txt,
        lookup_a=lookup_a,
    )
    txt_ok = check["txt_ok"]
    a_ok = check["a_ok"]
    a_records = check["actual_ips"]

    if not txt_ok or not a_ok:
        fs.domain_verified = False
        db.flush()
        return {
            "verified": False,
            "txt_ok": txt_ok,
            "a_ok": a_ok,
            "actual_ips": a_records,
            "expected_txt_host": check["expected_txt_host"],
            "expected_txt_value": check["expected_txt_value"],
            "expected_ip": expected_ip,
        }

    fs.domain_verified = True
    web_port = frontend_deploy_service._server_web_port(server)
    vhost_cfg = caddy_service.generate_proxy_vhost(
        server.id,
        fs.domain,
        web_port,
        server_name=server.name,
    )
    apply_res = caddy_service.apply_vhost(server.id, vhost_cfg, node=server.node)
    if not apply_res.success:
        fs.domain_verified = False
        db.flush()
        return {
            "verified": False,
            "txt_ok": True,
            "a_ok": True,
            "actual_ips": a_records,
            "expected_ip": expected_ip,
            "caddy_applied": False,
            "caddy_error": apply_res.error,
        }
    db.flush()
    return {
        "verified": True,
        "txt_ok": True,
        "a_ok": True,
        "actual_ips": a_records,
        "expected_ip": expected_ip,
        "caddy_applied": True,
        "caddy_error": None,
    }
