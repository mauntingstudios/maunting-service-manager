"""Oeffentliche SSR-Statusseiten: Datenaufbereitung, URLs und Templates.

Die Ansichtsmodelle enthalten ausschliesslich oeffentlich freigegebene Felder.
Interne Guardian-Vorfaelle (``Incident``), Hostnamen, IPs, Container-IDs,
E-Mail-Adressen, ``operator_note`` oder ``target_url`` gelangen nie in die
Templates.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from fastapi import HTTPException, Request
from sqlalchemy import and_, case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    MonitoringMaintenanceWindow,
    MonitoringProbeSample,
    MonitoringRollupDaily,
    MonitoringStatusIncident,
    MonitoringStatusIncidentUpdate,
    MonitoringStatusPage,
    MonitoringTarget,
    Node,
    PanelSetting,
    Server,
    User,
)
from services import branding_service, frontend_domain_service, monitoring_quota_service, season_service
from services.monitoring_maintenance_service import component_key_for_target_key
from services.monitoring_probe_service import is_degraded_latency
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
    monitoring_status_auto_subdomain_enabled,
)

try:
    from fastapi.templating import Jinja2Templates
except ImportError:  # pragma: no cover - jinja2 ist optional
    Jinja2Templates = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

if Jinja2Templates is None:
    logger.warning(
        "jinja2 fehlt — oeffentliche Statusseiten lassen sich nicht rendern. "
        "Behebung: venv/bin/pip install -r requirements.txt"
    )

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
_templates: Jinja2Templates | None = None

OPERATOR_HISTORY_DAYS = 90
DEFAULT_CUSTOMER_HISTORY_DAYS = 7

_STATUS_LABELS = {
    "operational": "Betriebsbereit",
    "degraded": "Beeinträchtigt",
    "outage": "Störung",
    "maintenance": "Wartung",
    "unknown": "Unbekannt",
}
_OVERALL_LABELS = {
    "operational": ("Alle Systeme betriebsbereit", "ok"),
    "degraded": ("Beeinträchtigung", "warn"),
    "outage": ("Störung", "bad"),
    "maintenance": ("Wartung läuft", "maintenance"),
    "unknown": ("Status wird ermittelt", "neutral"),
}
_INCIDENT_STATUS_LABELS = {
    "investigating": "Wird untersucht",
    "identified": "Identifiziert",
    "monitoring": "Überwachung",
    "resolved": "Behoben",
}
_INCIDENT_IMPACT_LABELS = {
    "none": "Keine Auswirkung",
    "minor": "Gering",
    "major": "Weitgehend",
    "critical": "Kritisch",
}
_MAINTENANCE_SCOPE_LABELS = {
    "server": "Server",
    "node": "Node",
    "component": "Komponente",
    "panel": "Panel",
}
_PROBE_GROUP_LABELS = {
    "http": "Web-Dienste",
    "tcp": "Netzwerkdienste",
    "udp_mapping": "Portweiterleitungen",
    "process": "Prozesse",
    "minecraft_status": "Minecraft-Dienste",
    "minecraft_query": "Minecraft-Dienste",
    "source_query": "Spielserver-Abfragen",
    "health_check": "Panel-Dienste",
    "node_check": "Nodes",
    "module_check": "Module",
}
_PROBE_GROUP_ORDER = tuple(dict.fromkeys(_PROBE_GROUP_LABELS.values()))


def _tpl() -> Jinja2Templates:
    global _templates
    if _templates is None:
        if Jinja2Templates is None:
            raise RuntimeError(
                "jinja2 fehlt — oeffentliche Statusseiten lassen sich nicht rendern."
            )
        _templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    return _templates


def _fresh_panel_settings_map(db: Session) -> dict[str, str]:
    """Liest die aktuellen Panel-Einstellungen frisch aus der DB (Echtzeit-Branding & Saison)."""
    return {row.key: row.value for row in db.query(PanelSetting).all()}


def _visual_context(db: Session) -> dict[str, Any]:
    """Gemeinsamer Dashboard-Hintergrund und Saison-Zustand fuer Betreiber- und Kundenseite."""
    all_db = _fresh_panel_settings_map(db)
    season_now = season_service._now()
    active_season = season_service.active_season(all_db, now=season_now)
    background = season_service.dashboard_background(now=season_now)
    particle_url = (
        f"/status/season-particle/{active_season}.png"
        if active_season and season_service.season_particle_path(active_season) is not None
        else None
    )
    return {
        "all_db": all_db,
        "active_season": active_season,
        "active_season_particle_url": particle_url,
        "background": background,
        "css_version": status_css_version(),
    }


def _operator_brand_assets(all_db: dict[str, str], active_season: str | None) -> dict[str, str | None]:
    """Status-Host-sichere URLs fuer Betreiber-Logo und abgeleitete Icons."""
    logo = branding_service.resolve_effective_logo_bytes(all_db, active_season=active_season)
    logo_version = logo[2] if logo is not None else None
    logo_url = f"/status/brand-logo?v={logo_version}" if logo_version else None
    favicon = branding_service.resolve_effective_icon_bytes("favicon.ico", all_db, active_season=active_season)
    apple = branding_service.resolve_effective_icon_bytes("apple-touch-icon.png", all_db, active_season=active_season)
    icon192 = branding_service.resolve_effective_icon_bytes("icon-192.png", all_db, active_season=active_season)
    return {
        "brand_logo_url": logo_url,
        "favicon_url": f"/status/favicon.ico?v={favicon[2]}" if favicon is not None else None,
        "apple_touch_icon_url": f"/status/apple-touch-icon.png?v={apple[2]}" if apple is not None else None,
        "icon_192_url": f"/status/icon-192.png?v={icon192[2]}" if icon192 is not None else None,
    }


def _request_host(request: Request | None) -> str:
    if request is None:
        return ""
    raw_host = (request.headers.get("host") or "").split(",")[0].strip().lower()
    if ":" in raw_host and not raw_host.startswith("["):
        return raw_host.split(":", 1)[0].rstrip(".")
    return raw_host.rstrip(".")


def _is_panel_request(request: Request | None) -> bool:
    """True, wenn die Anfrage ueber die Panel- oder API-Domain kommt (nicht Custom-Status-Host)."""
    if request is None:
        return True
    host = _request_host(request)
    if not host:
        return True
    panel_host = (frontend_domain_service._panel_own_hostname() or "").lower()
    api_host = (frontend_domain_service._api_own_hostname() or "").lower()
    if host in (panel_host, api_host) or "." not in host:
        return True
    return False


def _privacy_url(request: Request | None) -> str | None:
    """Datenschutz-Link auf der Betreiber-Frontend-URL, nie auf dem API-Host.

    Bevorzugt die zentrale Frontend-Basis (`panel_url` aus Einstellungen/ENV).
    Ohne hinterlegte Frontend-URL bleibt auf einem Nicht-API-Host der relative
    Pfad; auf dem API-Host wird kein Link gesetzt, statt ins Leere zu zeigen.
    """
    base = frontend_domain_service.panel_public_base_url().rstrip("/")
    api_host = (frontend_domain_service._api_own_hostname() or "").lower()
    if base:
        base_host = (frontend_domain_service._hostname_of(base) or "").lower()
        if not api_host or base_host != api_host:
            return f"{base}/privacy"
    if request is not None and _request_host(request) != api_host:
        return "/privacy"
    return None


def render_template(request: Request, name: str, context: dict[str, Any], *, status_code: int = 200):
    context = {"css_version": status_css_version(), **context, "request": request}
    return _tpl().TemplateResponse(request, name, context, status_code=status_code)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    aware = _aware(value)
    return aware.isoformat() if aware else None


def _human_dt(value: datetime | None) -> str:
    aware = _aware(value)
    if aware is None:
        return ""
    return aware.strftime("%d.%m.%Y, %H:%M UTC")


def _slugify_username(username: str, fallback_id: int | None = None) -> str:
    raw = (username or "").strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    if not cleaned:
        cleaned = f"nutzer-{fallback_id}" if fallback_id else "nutzer"
    return cleaned[:48].strip("-") or "nutzer"


def _unique_slug(db: Session, base: str, *, exclude_id: int | None = None) -> str:
    slug = base
    suffix = 2
    while True:
        query = db.query(MonitoringStatusPage).filter(
            MonitoringStatusPage.slug == slug,
            MonitoringStatusPage.scope == "customer",
        )
        if exclude_id is not None:
            query = query.filter(MonitoringStatusPage.id != exclude_id)
        if query.first() is None:
            return slug
        tail = f"-{suffix}"
        slug = base[: max(1, 48 - len(tail))] + tail
        suffix += 1


def refresh_auto_subdomain(page: MonitoringStatusPage, db: Session | None = None) -> str | None:
    if page.scope != "customer" or not page.slug:
        page.auto_subdomain = None
        return None
    if not monitoring_status_auto_subdomain_enabled(db=db):
        page.auto_subdomain = None
        return None
    zone = frontend_domain_service.resolve_status_base_domain(db=db)
    page.auto_subdomain = f"{page.slug}.{zone}" if zone else None
    return page.auto_subdomain


def ensure_customer_page(db: Session, user: User) -> MonitoringStatusPage:
    page = (
        db.query(MonitoringStatusPage)
        .filter(
            MonitoringStatusPage.owner_user_id == user.id,
            MonitoringStatusPage.scope == "customer",
        )
        .first()
    )
    if page is None:
        base = _slugify_username(user.username, user.id)
        page = MonitoringStatusPage(
            scope="customer",
            owner_user_id=user.id,
            slug=_unique_slug(db, base),
            published=False,
        )
        db.add(page)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            page = (
                db.query(MonitoringStatusPage)
                .filter(
                    MonitoringStatusPage.owner_user_id == user.id,
                    MonitoringStatusPage.scope == "customer",
                )
                .first()
            )
            if page is None:
                raise
    elif not page.slug:
        page.slug = _unique_slug(db, _slugify_username(user.username, user.id), exclude_id=page.id)
    refresh_auto_subdomain(page, db)
    db.flush()
    return page


def ensure_operator_page(db: Session) -> MonitoringStatusPage:
    page = db.query(MonitoringStatusPage).filter(MonitoringStatusPage.scope == "operator").first()
    if page is None:
        page = MonitoringStatusPage(scope="operator", owner_user_id=None, published=True)
        db.add(page)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            page = db.query(MonitoringStatusPage).filter(MonitoringStatusPage.scope == "operator").one()
    if page.scope != "operator":
        page.scope = "operator"
    return page


def operator_page_for_public(db: Session) -> MonitoringStatusPage | None:
    page = db.query(MonitoringStatusPage).filter(MonitoringStatusPage.scope == "operator").first()
    if page is None:
        return MonitoringStatusPage(scope="operator", owner_user_id=None, published=True, title=None, description=None)
    if not page.published:
        return None
    return page


def customer_page_for_public(db: Session, slug: str) -> tuple[MonitoringStatusPage, User] | None:
    page = (
        db.query(MonitoringStatusPage)
        .filter(
            MonitoringStatusPage.scope == "customer",
            MonitoringStatusPage.slug == slug,
        )
        .first()
    )
    if page is None or not page.published or page.owner_user_id is None:
        return None
    user = db.get(User, page.owner_user_id)
    if user is None:
        return None
    return page, user


def customer_page_for_server(
    db: Session, server_id: int
) -> tuple[MonitoringStatusPage, User] | None:
    """Oeffentliche Kunden-Statusseite fuer die Pfad-Ansicht ``/<server-id>/status``."""
    targets = (
        db.query(MonitoringTarget)
        .filter(
            MonitoringTarget.scope == "customer",
            MonitoringTarget.server_id == server_id,
            MonitoringTarget.enabled.is_(True),
            MonitoringTarget.public_visible.is_(True),
        )
        .order_by(MonitoringTarget.id.asc())
        .all()
    )
    for target in targets:
        page = None
        if target.status_page_id is not None:
            page = db.get(MonitoringStatusPage, target.status_page_id)
        if page is None and target.user_id is not None:
            page = (
                db.query(MonitoringStatusPage)
                .filter(
                    MonitoringStatusPage.scope == "customer",
                    MonitoringStatusPage.owner_user_id == target.user_id,
                )
                .first()
            )
        if (
            page is None
            or page.scope != "customer"
            or not page.published
            or page.owner_user_id is None
        ):
            continue
        user = db.get(User, page.owner_user_id)
        if user is not None:
            return page, user
    return None


def customer_history_days(db: Session, user: User) -> int:
    quota = monitoring_quota_service.resolve(db, user)
    days = int(getattr(quota, "monitoring_uptime_history_days", DEFAULT_CUSTOMER_HISTORY_DAYS) or DEFAULT_CUSTOMER_HISTORY_DAYS)
    return max(1, min(365, days))


def _linked_server_id(db: Session, page: MonitoringStatusPage) -> int | None:
    """Erster oeffentlich sichtbarer Server, dem die Kunden-Statusseite dient."""
    if db is None or page.scope != "customer" or getattr(page, "owner_user_id", None) is None:
        return None
    target = (
        db.query(MonitoringTarget)
        .filter(
            MonitoringTarget.scope == "customer",
            MonitoringTarget.user_id == page.owner_user_id,
            MonitoringTarget.enabled.is_(True),
            MonitoringTarget.public_visible.is_(True),
            MonitoringTarget.server_id.isnot(None),
            or_(
                MonitoringTarget.status_page_id == page.id,
                MonitoringTarget.status_page_id.is_(None),
            ),
        )
        .order_by(
            case((MonitoringTarget.status_page_id == page.id, 0), else_=1),
            MonitoringTarget.server_id.asc(),
        )
        .first()
    )
    return int(target.server_id) if target is not None and target.server_id else None


def public_urls(
    db: Session,
    page: MonitoringStatusPage,
    *,
    request: Request | None = None,
    path_override: str | None = None,
) -> dict[str, Any]:
    from services import domain_service

    base = frontend_domain_service.api_public_base_url(request)
    zone = frontend_domain_service.resolve_status_base_domain(db=db) if page.scope == "customer" else None
    auto_subdomain = refresh_auto_subdomain(page, db)
    server_id = _linked_server_id(db, page)
    if page.scope == "operator":
        path_url = "/status"
    elif path_override:
        path_url = path_override
    elif page.slug:
        path_url = f"/{server_id}/status" if server_id else f"/s/{page.slug}"
    else:
        path_url = None
    custom = None
    page_id = getattr(page, "id", None)
    if page_id is not None:
        assignment = domain_service.active_assignment(
            db, "monitoring_status", "status_page", str(page_id)
        )
        if assignment is not None:
            custom = assignment.hostname
    if not custom and page.custom_domain_verified and page.custom_domain:
        custom = page.custom_domain
    if custom:
        canonical = f"https://{custom}/"
    elif auto_subdomain:
        canonical = f"https://{auto_subdomain}/"
    elif base and path_url:
        canonical = f"{base}{path_url}"
    else:
        canonical = path_url or "/"
    return {
        "path_url": path_url,
        "server_path_url": f"/{server_id}/status" if server_id else None,
        "canonical_url": canonical,
        "auto_subdomain": auto_subdomain,
        "custom_domain": custom or page.custom_domain,
        "custom_domain_verified": bool(custom),
        "status_zone": zone,
    }


# ── Datenaufbereitung ────────────────────────────────────────────────────────


def _latest_samples(db: Session, target_ids: list[int]) -> dict[int, MonitoringProbeSample]:
    if not target_ids:
        return {}
    newest = (
        db.query(
            MonitoringProbeSample.target_id.label("target_id"),
            func.max(MonitoringProbeSample.checked_at).label("latest_at"),
        )
        .filter(MonitoringProbeSample.target_id.in_(target_ids))
        .group_by(MonitoringProbeSample.target_id)
        .subquery()
    )
    rows = (
        db.query(MonitoringProbeSample)
        .join(
            newest,
            and_(
                MonitoringProbeSample.target_id == newest.c.target_id,
                MonitoringProbeSample.checked_at == newest.c.latest_at,
            ),
        )
        .all()
    )
    result: dict[int, MonitoringProbeSample] = {}
    for row in rows:
        result.setdefault(row.target_id, row)
    return result


def _maintenance_windows(
    db: Session,
    *,
    customer_server_ids: set[int] | None = None,
    customer_node_ids: set[int] | None = None,
    customer_component_keys: set[str] | None = None,
    operator_only: bool = False,
) -> list[MonitoringMaintenanceWindow]:
    query = db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.status.in_(("active", "scheduled"))
    )
    if operator_only:
        # Betreiber-, Panel-, Komponenten- und Node-Fenster tragen user_id=NULL;
        # Kunden-Server-Wartungen sind ueber user_id eindeutig getrennt.
        query = query.filter(MonitoringMaintenanceWindow.user_id.is_(None))
    if customer_server_ids is not None:
        conditions = [MonitoringMaintenanceWindow.scope == "panel"]
        if customer_server_ids:
            conditions.append(
                and_(
                    MonitoringMaintenanceWindow.scope == "server",
                    MonitoringMaintenanceWindow.server_id.in_(list(customer_server_ids)),
                )
            )
        if customer_node_ids:
            conditions.append(
                and_(
                    MonitoringMaintenanceWindow.scope == "node",
                    MonitoringMaintenanceWindow.node_id.in_(list(customer_node_ids)),
                )
            )
        if customer_component_keys:
            conditions.append(
                and_(
                    MonitoringMaintenanceWindow.scope == "component",
                    MonitoringMaintenanceWindow.component_key.in_(
                        list(customer_component_keys)
                    ),
                )
            )
        query = query.filter(or_(*conditions))
    return query.order_by(MonitoringMaintenanceWindow.starts_at.asc()).all()


def _split_windows(
    windows: list[MonitoringMaintenanceWindow], now: datetime
) -> tuple[list[MonitoringMaintenanceWindow], list[MonitoringMaintenanceWindow]]:
    active: list[MonitoringMaintenanceWindow] = []
    planned: list[MonitoringMaintenanceWindow] = []
    for window in windows:
        starts = _aware(window.starts_at)
        ends = _aware(window.ends_at)
        if window.status == "active" or (window.status == "scheduled" and starts and starts <= now and (ends is None or ends > now)):
            active.append(window)
        elif window.status == "scheduled" and starts and starts > now:
            planned.append(window)
    return active, planned


def _maintenance_matches(
    window: MonitoringMaintenanceWindow,
    *,
    target: MonitoringTarget | None = None,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
) -> bool:
    if window.scope == "panel":
        return True
    if window.scope == "server":
        sid = server_id if server_id is not None else (target.server_id if target else None)
        return sid is not None and window.server_id == sid
    if window.scope == "node":
        nid = node_id if node_id is not None else (target.node_id if target else None)
        return nid is not None and window.node_id == nid
    if window.scope == "component":
        key = (
            component_key
            if component_key is not None
            else (
                component_key_for_target_key(target.target_key)
                if target is not None
                else None
            )
        )
        return key is not None and window.component_key == key
    return False


def _maintenance_views(windows: list[MonitoringMaintenanceWindow], targets_by_id: dict[int, MonitoringTarget]) -> list[dict[str, Any]]:
    views: list[dict[str, Any]] = []
    for window in windows:
        label = _MAINTENANCE_SCOPE_LABELS.get(window.scope, "Wartung")
        views.append({
            "title": window.title,
            "public_reason": window.public_reason or "",
            "scope_label": label,
            "starts_at": _human_dt(window.starts_at),
            "starts_iso": _iso(window.starts_at),
            "ends_at": _human_dt(window.ends_at) if window.ends_at else "",
            "ends_iso": _iso(window.ends_at),
            "is_active": window.status == "active",
        })
    return views


def _incident_views(db: Session, page: MonitoringStatusPage) -> list[dict[str, Any]]:
    query = db.query(MonitoringStatusIncident)
    if page.scope == "operator":
        query = query.filter(MonitoringStatusIncident.scope == "operator")
    else:
        if page.id is not None:
            query = query.filter(
                MonitoringStatusIncident.scope == "customer",
                or_(
                    MonitoringStatusIncident.status_page_id == page.id,
                    and_(
                        MonitoringStatusIncident.status_page_id.is_(None),
                        MonitoringStatusIncident.owner_user_id == page.owner_user_id,
                    ),
                ),
            )
        else:
            return []
    incidents = query.order_by(MonitoringStatusIncident.started_at.desc()).limit(30).all()
    ids = [inc.id for inc in incidents]
    updates_by_incident: dict[int, list[MonitoringStatusIncidentUpdate]] = {}
    if ids:
        for update in (
            db.query(MonitoringStatusIncidentUpdate)
            .filter(MonitoringStatusIncidentUpdate.incident_id.in_(ids))
            .order_by(MonitoringStatusIncidentUpdate.created_at.asc())
            .all()
        ):
            updates_by_incident.setdefault(update.incident_id, []).append(update)
    views: list[dict[str, Any]] = []
    for incident in incidents:
        views.append({
            "id": incident.uuid,
            "title": incident.title,
            "summary": incident.summary or "",
            "impact": incident.impact,
            "impact_label": _INCIDENT_IMPACT_LABELS.get(incident.impact, incident.impact),
            "status": incident.status,
            "status_label": _INCIDENT_STATUS_LABELS.get(incident.status, incident.status),
            "started_at": _human_dt(incident.started_at),
            "started_iso": _iso(incident.started_at),
            "resolved_at": _human_dt(incident.resolved_at) if incident.resolved_at else "",
            "resolved_iso": _iso(incident.resolved_at),
            "is_active": incident.status != "resolved",
            "updates": [
                {
                    "status_label": _INCIDENT_STATUS_LABELS.get(update.status, update.status),
                    "message": update.message or "",
                    "created_at": _human_dt(update.created_at),
                    "created_iso": _iso(update.created_at),
                }
                for update in updates_by_incident.get(incident.id, [])
            ],
        })
    views.sort(key=lambda item: (not item["is_active"], item["started_iso"] or ""), reverse=False)
    return views


def _rollup_day_value(rollup: MonitoringRollupDaily) -> date:
    value = rollup.day
    return value.date() if isinstance(value, datetime) else value


def _uptime_days(
    db: Session,
    target_ids: list[int],
    days: int,
    *,
    today: date | None = None,
) -> dict[int, list[dict[str, Any]]]:
    today = today or _now().date()
    start_day = today - timedelta(days=days - 1)
    result: dict[int, list[dict[str, Any]]] = {}
    rollups: dict[tuple[int, date], MonitoringRollupDaily] = {}
    if target_ids:
        for rollup in (
            db.query(MonitoringRollupDaily)
            .filter(
                MonitoringRollupDaily.target_id.in_(target_ids),
                MonitoringRollupDaily.day >= start_day,
                MonitoringRollupDaily.day <= today,
            )
            .all()
        ):
            rollups[(rollup.target_id, _rollup_day_value(rollup))] = rollup
    for target_id in target_ids:
        bars: list[dict[str, Any]] = []
        for offset in range(days):
            day = start_day + timedelta(days=offset)
            rollup = rollups.get((target_id, day))
            state = "none"
            percent = None
            if rollup is not None:
                percent = round(float(rollup.uptime_percent), 2) if rollup.uptime_percent is not None else None
                if rollup.maintenance_minutes and rollup.maintenance_minutes >= 720:
                    state = "maintenance"
                elif percent is None:
                    state = "none"
                elif percent >= 99.5:
                    state = "ok"
                elif percent >= 95.0:
                    state = "warn"
                else:
                    state = "bad"
            label = day.strftime("%d.%m.")
            detail = f"{label}: {percent:.1f} %" if percent is not None else f"{label}: keine Daten"
            bars.append({
                "day": day.isoformat(),
                "label": label,
                "state": state,
                "percent": percent,
                "title": detail,
            })
        result[target_id] = bars
    return result


def _uptime_percent(bars: list[dict[str, Any]]) -> float | None:
    values = [bar["percent"] for bar in bars if bar.get("percent") is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 1)


def _item_status(sample: MonitoringProbeSample | None, maintenance_active: bool, now: datetime) -> str:
    if maintenance_active:
        return "maintenance"
    if sample is None:
        return "unknown"
    checked = _aware(sample.checked_at)
    if checked is None or (now - checked) > timedelta(hours=24):
        return "unknown"
    if sample.maintenance:
        return "maintenance"
    if not sample.success:
        return "outage"
    return "degraded" if is_degraded_latency(True, sample.latency_ms) else "operational"


def _overall_from_items(items: list[dict[str, Any]], active_maintenance: list[MonitoringMaintenanceWindow]) -> str:
    statuses = [item["status"] for item in items]
    if not statuses:
        return "maintenance" if active_maintenance else "unknown"
    if "outage" in statuses:
        return "outage"
    if "degraded" in statuses:
        return "degraded"
    if "maintenance" in statuses:
        return "maintenance"
    if all(status == "unknown" for status in statuses):
        return "unknown"
    if "operational" in statuses:
        return "operational"
    return "unknown"


def _overall_view(status: str) -> dict[str, str]:
    label, tone = _OVERALL_LABELS.get(status, _OVERALL_LABELS["unknown"])
    return {"status": status, "label": label, "tone": tone}


def _status_view(status: str) -> dict[str, str]:
    return {"status": status, "label": _STATUS_LABELS.get(status, status)}


def _uptime_bars_context(
    db: Session, targets: list[MonitoringTarget], *, days: int
) -> dict[int, dict[str, Any]]:
    ids = [target.id for target in targets]
    per_day = _uptime_days(db, ids, days)
    context: dict[int, dict[str, Any]] = {}
    for target in targets:
        bars = per_day.get(target.id, [])
        context[target.id] = {
            "days": bars,
            "percent": _uptime_percent(bars),
            "range_days": days,
            "start": bars[0]["label"] if bars else "",
            "end": bars[-1]["label"] if bars else "",
        }
    return context


def build_operator_context(db: Session, page: MonitoringStatusPage, *, request: Request | None = None) -> dict[str, Any]:
    now = _now()
    targets = (
        db.query(MonitoringTarget)
        .filter(
            MonitoringTarget.scope == "operator",
            MonitoringTarget.enabled.is_(True),
            MonitoringTarget.public_visible.is_(True),
        )
        .order_by(MonitoringTarget.probe_type.asc(), MonitoringTarget.name.asc())
        .all()
    )
    nodes = db.query(Node).order_by(Node.name.asc()).all()
    windows = _maintenance_windows(db, operator_only=True)
    active_windows, planned_windows = _split_windows(windows, now)
    samples = _latest_samples(db, [target.id for target in targets])
    uptime = _uptime_bars_context(db, targets, days=OPERATOR_HISTORY_DAYS)
    operator_server_ids = {
        target.server_id for target in targets if target.server_id is not None
    }
    operator_server_nodes = {
        server.id: server.node_id
        for server in (
            db.query(Server).filter(Server.id.in_(list(operator_server_ids))).all()
            if operator_server_ids
            else []
        )
    }

    groups: dict[str, list[dict[str, Any]]] = {}
    for target in targets:
        resolved_node_id = (
            target.node_id
            if target.node_id is not None
            else operator_server_nodes.get(target.server_id)
        )
        maintenance_active = any(
            _maintenance_matches(
                window,
                target=target,
                server_id=target.server_id,
                node_id=resolved_node_id,
                component_key=component_key_for_target_key(target.target_key),
            )
            for window in active_windows
        )
        status = _item_status(samples.get(target.id), maintenance_active, now)
        label = _PROBE_GROUP_LABELS.get(target.probe_type, "Weitere Dienste")
        item = {
            "name": target.name,
            "status": status,
            "status_label": _STATUS_LABELS.get(status, status),
            "maintenance": maintenance_active,
            "uptime": uptime.get(target.id, {"days": [], "percent": None}),
        }
        groups.setdefault(label, []).append(item)

    node_items: list[dict[str, Any]] = []
    for node in nodes:
        maintenance_active = any(_maintenance_matches(window, node_id=node.id) for window in active_windows)
        if maintenance_active:
            status = "maintenance"
        elif node.status in ("online", "connected", "ok"):
            heartbeat = _aware(node.last_heartbeat)
            status = "operational" if heartbeat is None or (now - heartbeat) <= timedelta(minutes=15) else "outage"
        elif node.status in ("offline", "error"):
            status = "outage"
        else:
            status = "unknown"
        node_items.append({
            "name": node.name,
            "status": status,
            "status_label": _STATUS_LABELS.get(status, status),
            "maintenance": maintenance_active,
            "uptime": {"days": [], "percent": None},
        })
    if node_items:
        groups.setdefault("Nodes", []).extend(node_items)

    ordered_groups: list[dict[str, Any]] = []
    for label in _PROBE_GROUP_ORDER:
        if label in groups:
            ordered_groups.append({"label": label, "items": groups[label]})
    for label, items in groups.items():
        if label not in _PROBE_GROUP_ORDER:
            ordered_groups.append({"label": label, "items": items})

    all_items = [item for group in ordered_groups for item in group["items"]]
    overall_status = _overall_from_items(all_items, active_windows)
    visual = _visual_context(db)
    all_db = visual["all_db"]
    branding = branding_service.get_public_branding(all_db)
    brand_assets = _operator_brand_assets(all_db, visual["active_season"])
    urls = public_urls(db, page, request=request)
    brand_name = branding.get("name") or branding_service.DEFAULT_PANEL_BRAND_NAME
    page_title = (page.title or "").strip() or brand_name
    if not (page.title or "").strip() or page_title == brand_name:
        meta_title = f"{brand_name} – Status"
    elif brand_name.lower() in page_title.lower():
        meta_title = page_title
    else:
        meta_title = f"{page_title} – {brand_name}"
    meta_description = (page.description or "").strip() or f"Aktueller Status, Wartungen und Uptime von {brand_name}."
    base_url = frontend_domain_service.api_public_base_url(request)
    og_image_url = (
        f"{base_url}{brand_assets['icon_192_url']}"
        if base_url and brand_assets["icon_192_url"]
        else None
    )
    privacy_url = _privacy_url(request)
    return {
        "page_kind": "operator",
        "branding": branding,
        "brand_name": brand_name,
        "brand_logo_url": brand_assets["brand_logo_url"],
        "favicon_url": brand_assets["favicon_url"],
        "apple_touch_icon_url": brand_assets["apple_touch_icon_url"],
        "icon_192_url": brand_assets["icon_192_url"],
        "og_image_url": og_image_url,
        "privacy_url": privacy_url,
        "active_season": visual["active_season"],
        "active_season_particle_url": visual["active_season_particle_url"],
        "background": visual["background"],
        "css_version": visual["css_version"],
        "page_title": page_title,
        "meta_title": meta_title,
        "meta_description": meta_description,
        "canonical_url": urls["canonical_url"],
        "og_site_name": brand_name,
        "overall": _overall_view(overall_status),
        "groups": ordered_groups,
        "active_maintenance": _maintenance_views(active_windows, {}),
        "planned_maintenance": _maintenance_views(planned_windows, {}),
        "incidents": _incident_views(db, page),
        "has_components": bool(all_items),
        "urls": urls,
    }


def _aggregate_server_bars(target_bars: dict[int, list[dict[str, Any]]], target_ids: list[int]) -> list[dict[str, Any]]:
    if len(target_ids) == 1:
        return target_bars.get(target_ids[0], [])
    if not target_ids:
        return []
    length = max((len(target_bars.get(tid, [])) for tid in target_ids), default=0)
    result: list[dict[str, Any]] = []
    for index in range(length):
        entries = [target_bars[tid][index] for tid in target_ids if index < len(target_bars.get(tid, []))]
        percents = [entry["percent"] for entry in entries if entry.get("percent") is not None]
        if not percents:
            state = "none"
            percent = None
        else:
            percent = round(sum(percents) / len(percents), 2)
            if percent >= 99.5:
                state = "ok"
            elif percent >= 95.0:
                state = "warn"
            else:
                state = "bad"
        label = entries[0]["label"] if entries else ""
        detail = f"{label}: {percent:.1f} %" if percent is not None else f"{label}: keine Daten"
        result.append({
            "day": entries[0]["day"] if entries else "",
            "label": label,
            "state": state,
            "percent": percent,
            "title": detail,
        })
    return result


def build_customer_context(
    db: Session,
    page: MonitoringStatusPage,
    user: User,
    *,
    request: Request | None = None,
    server_id: int | None = None,
) -> dict[str, Any]:
    now = _now()
    query = db.query(MonitoringTarget).filter(
        MonitoringTarget.scope == "customer",
        MonitoringTarget.user_id == user.id,
        MonitoringTarget.enabled.is_(True),
        MonitoringTarget.public_visible.is_(True),
        or_(
            MonitoringTarget.status_page_id == page.id,
            MonitoringTarget.status_page_id.is_(None),
        ),
    )
    if server_id is not None:
        query = query.filter(MonitoringTarget.server_id == server_id)
    targets = query.order_by(MonitoringTarget.name.asc()).all()
    days = customer_history_days(db, user)
    samples = _latest_samples(db, [target.id for target in targets])
    uptime = _uptime_bars_context(db, targets, days=days)
    server_ids = {target.server_id for target in targets if target.server_id is not None}
    servers = {
        server.id: server
        for server in db.query(Server).filter(Server.id.in_(list(server_ids))).all()
    } if server_ids else {}
    node_ids = {
        server.node_id for server in servers.values() if server.node_id is not None
    }
    component_keys = {
        key
        for target in targets
        if (key := component_key_for_target_key(target.target_key)) is not None
    }
    windows = _maintenance_windows(
        db,
        customer_server_ids=server_ids,
        customer_node_ids=node_ids,
        customer_component_keys=component_keys,
    )
    active_windows, planned_windows = _split_windows(windows, now)

    cards: list[dict[str, Any]] = []
    grouped: dict[str, list[MonitoringTarget]] = {}
    for target in targets:
        key = f"server:{target.server_id}" if target.server_id is not None else f"target:{target.id}"
        grouped.setdefault(key, []).append(target)

    for key, group_targets in grouped.items():
        first = group_targets[0]
        server = servers.get(first.server_id) if first.server_id is not None else None
        card_name = server.name if server is not None else first.name
        server_node_id = server.node_id if server is not None else None
        target_statuses: list[str] = []
        target_maintenance_flags: list[bool] = []
        components: list[dict[str, Any]] = []
        for target in group_targets:
            target_node_id = (
                target.node_id if target.node_id is not None else server_node_id
            )
            target_maintenance = any(
                _maintenance_matches(
                    window,
                    target=target,
                    server_id=target.server_id,
                    node_id=target_node_id,
                    component_key=component_key_for_target_key(target.target_key),
                )
                for window in active_windows
            )
            target_maintenance_flags.append(target_maintenance)
            status = _item_status(samples.get(target.id), target_maintenance, now)
            target_statuses.append(status)
            components.append({
                "name": target.name,
                "status": status,
                "status_label": _STATUS_LABELS.get(status, status),
            })
        maintenance = any(target_maintenance_flags)
        if "outage" in target_statuses:
            card_status = "outage"
        elif maintenance or "maintenance" in target_statuses:
            card_status = "maintenance"
        elif "degraded" in target_statuses:
            card_status = "degraded"
        elif "unknown" in target_statuses and "operational" not in target_statuses:
            card_status = "unknown"
        else:
            card_status = "operational"
        bars = _aggregate_server_bars({tid: uptime.get(tid, {}).get("days", []) for tid in [t.id for t in group_targets]}, [t.id for t in group_targets])
        cards.append({
            "name": card_name,
            "status": card_status,
            "status_label": _STATUS_LABELS.get(card_status, card_status),
            "maintenance": maintenance,
            "uptime": {
                "days": bars,
                "percent": _uptime_percent(bars),
                "range_days": days,
                "start": bars[0]["label"] if bars else "",
                "end": bars[-1]["label"] if bars else "",
            },
            "components": components if len(group_targets) > 1 else [],
        })

    all_statuses = [card["status"] for card in cards]
    if not all_statuses:
        overall_status = "maintenance" if active_windows else "unknown"
    elif "outage" in all_statuses:
        overall_status = "outage"
    elif "maintenance" in all_statuses:
        overall_status = "maintenance"
    elif "degraded" in all_statuses:
        overall_status = "degraded"
    elif "operational" in all_statuses:
        overall_status = "operational"
    else:
        overall_status = "unknown"

    visual = _visual_context(db)
    urls = public_urls(
        db,
        page,
        request=request,
        path_override=f"/{server_id}/status" if server_id is not None else None,
    )
    page_title = (page.title or "").strip() or "Statusseite"
    meta_description = (page.description or "").strip() or "Aktueller Status und Uptime der veröffentlichten Server."
    return {
        "page_kind": "customer",
        "page_title": page_title,
        "privacy_url": _privacy_url(request),
        "meta_title": f"{page_title} – Status",
        "meta_description": meta_description,
        "canonical_url": urls["canonical_url"],
        "og_site_name": None,
        "branding": None,
        "active_season": visual["active_season"],
        "active_season_particle_url": visual["active_season_particle_url"],
        "background": visual["background"],
        "css_version": visual["css_version"],
        "overall": _overall_view(overall_status),
        "cards": cards,
        "active_maintenance": _maintenance_views(active_windows, {}),
        "planned_maintenance": _maintenance_views(planned_windows, {}),
        "incidents": _incident_views(db, page),
        "history_days": days,
        "urls": urls,
    }


def build_embed_context(db: Session, page: MonitoringStatusPage, *, request: Request | None = None) -> dict[str, Any]:
    full = build_operator_context(db, page, request=request)
    return {
        "branding": full["branding"],
        "brand_name": full["brand_name"],
        "favicon_url": full["favicon_url"],
        "apple_touch_icon_url": full["apple_touch_icon_url"],
        "active_season": full["active_season"],
        "css_version": full["css_version"],
        "overall": full["overall"],
        "meta_title": full["meta_title"],
        "meta_description": full["meta_description"],
        "canonical_url": full["canonical_url"],
        "status_url": full["urls"]["canonical_url"],
        "component_count": sum(len(group["items"]) for group in full["groups"]),
    }


def badge_svg(db: Session, page: MonitoringStatusPage) -> str:
    """Erzeugt ein selbst gehostetes SVG-Badge (Marke + Gesamtstatus)."""
    context = build_operator_context(db, page)
    brand_name = str(context["brand_name"] or "")
    overall = context["overall"]
    tone = overall["tone"]
    colors = {
        "ok": ("#10b981", "#052e22"),
        "warn": ("#f59e0b", "#2a1b04"),
        "bad": ("#ef4444", "#2a0909"),
        "maintenance": ("#38bdf8", "#06212e"),
        "neutral": ("#94a3b8", "#1e293b"),
    }
    status_color, text_color = colors.get(tone, colors["neutral"])
    label = str(overall["label"])
    brand_safe = xml_escape(brand_name[:32] or "Status")
    status_safe = xml_escape(label[:32])
    brand_width = max(90, 7 * len(brand_name[:32]) + 20)
    status_width = max(110, 7 * len(label[:32]) + 24)
    total_width = brand_width + status_width
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_width}" height="36" role="img" '
        f'aria-label="{status_safe}">'
        f"<title>{status_safe}</title>"
        f'<clipPath id="r"><rect width="{total_width}" height="36" rx="8"/></clipPath>'
        f'<g clip-path="url(#r)">'
        f'<rect width="{brand_width}" height="36" fill="#0b1420"/>'
        f'<rect x="{brand_width}" width="{status_width}" height="36" fill="{status_color}"/>'
        f'<text x="{brand_width / 2:.0f}" y="23" fill="#e2f1f7" font-family="Segoe UI,Arial,sans-serif" '
        f'font-size="12" text-anchor="middle">{brand_safe}</text>'
        f'<text x="{brand_width + status_width / 2:.0f}" y="23" fill="{text_color}" '
        f'font-family="Segoe UI,Arial,sans-serif" font-size="12" font-weight="600" '
        f'text-anchor="middle">{status_safe}</text>'
        f"</g></svg>"
    )


def status_css() -> bytes:
    return (TEMPLATES_DIR / "status" / "status.css").read_bytes()


def status_css_version() -> str:
    return hashlib.sha256(status_css()).hexdigest()[:12]


def sitemap_xml(db: Session, *, request: Request | None = None) -> str:
    base = frontend_domain_service.api_public_base_url(request)
    entries: list[str] = []
    if monitoring_operator_enabled(db=db):
        page = operator_page_for_public(db)
        if page is not None:
            url = public_urls(db, page, request=request)["canonical_url"]
            entries.append(url)
    if monitoring_customer_enabled(db=db):
        pages = (
            db.query(MonitoringStatusPage)
            .filter(
                MonitoringStatusPage.scope == "customer",
                MonitoringStatusPage.published.is_(True),
                MonitoringStatusPage.slug.is_not(None),
            )
            .order_by(MonitoringStatusPage.slug.asc())
            .all()
        )
        for page in pages:
            url = public_urls(db, page, request=request)["canonical_url"]
            entries.append(url)
    body = "".join(f"<url><loc>{xml_escape(url)}</loc></url>" for url in entries)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>\n'
    )


def robots_txt(*, request: Request | None = None) -> str:
    base = frontend_domain_service.api_public_base_url(request)
    lines = [
        "User-agent: *",
        "Allow: /",
        "Allow: /status",
        "Allow: /s/",
        "Allow: /*/status",
        "Disallow: /api/",
    ]
    if base:
        lines.append(f"Sitemap: {base}/status/sitemap.xml")
    return "\n".join(lines) + "\n"


_PAGE_TITLE_MAX = 160
_PAGE_DESCRIPTION_MAX = 500


def _clean_page_text(value: str | None, *, field: str, max_length: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if len(cleaned) > max_length:
        raise HTTPException(status_code=400, detail=f"{field} ist zu lang.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise HTTPException(status_code=400, detail=f"Ungueltige Zeichen in {field}.")
    return cleaned


def apply_status_page_update(
    db: Session, page: MonitoringStatusPage, req: Any
) -> MonitoringStatusPage:
    """Wendet gepruefte Statusseiten-Aenderungen (Titel, Beschreibung, Sichtbarkeit, Schwellen) an."""
    if req.title is not None:
        page.title = _clean_page_text(req.title, field="Titel", max_length=_PAGE_TITLE_MAX) or None
    if req.description is not None:
        page.description = (
            _clean_page_text(req.description, field="Beschreibung", max_length=_PAGE_DESCRIPTION_MAX)
            or None
        )
    if req.published is not None:
        page.published = bool(req.published)
    provided = req.model_fields_set
    for field in (
        "alert_failure_threshold",
        "alert_recovery_threshold",
        "alert_cooldown_seconds",
    ):
        if field in provided:
            setattr(page, field, getattr(req, field))
    db.flush()
    return page


def page_admin_payload(db: Session, page: MonitoringStatusPage, *, user: User | None = None, request: Request | None = None) -> dict[str, Any]:
    urls = public_urls(db, page, request=request)
    custom_enabled = True
    if page.scope == "customer" and user is not None:
        custom_enabled = bool(monitoring_quota_service.resolve(db, user).monitoring_custom_domain_enabled)
    token = page.custom_domain_verification_token
    return {
        "id": page.id,
        "scope": page.scope,
        "slug": page.slug,
        "title": page.title or "",
        "description": page.description or "",
        "published": bool(page.published),
        "alert_failure_threshold": page.alert_failure_threshold,
        "alert_recovery_threshold": page.alert_recovery_threshold,
        "alert_cooldown_seconds": page.alert_cooldown_seconds,
        "path_url": urls["path_url"],
        "server_path_url": urls.get("server_path_url"),
        "canonical_url": urls["canonical_url"],
        "auto_subdomain": urls["auto_subdomain"],
        "custom_domain": urls["custom_domain"],
        "custom_domain_verified": bool(urls["custom_domain_verified"]),
        "custom_domain_verification_token": token,
        "custom_domain_enabled": custom_enabled,
        "expected_txt_host": f"_msm-verify.{page.custom_domain}" if page.custom_domain and token else None,
        "expected_txt_value": f"msm-verify={token}" if page.custom_domain and token else None,
    }
