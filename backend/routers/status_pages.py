"""Oeffentliche, accountlose SSR-Statusseiten (Phase 4.5).

Alle Routen sind ohne Anmeldung erreichbar, setzen keine Cookies und liefern
strenges HTML ohne externe Assets. Drosselung erfolgt ausschliesslich ueber
kurzlebige, gesalzene In-Memory-Buckets (``status_rate_limit_service``).
"""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from sqlalchemy.orm import Session

from database import get_db
from services import branding_service, season_service, status_page_service
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
)
from services.status_rate_limit_service import status_rate_limit

router = APIRouter(tags=["status"], dependencies=[Depends(status_rate_limit)])


def _now_context() -> dict[str, str]:
    now = status_page_service._now()
    return {
        "now_iso": now.isoformat(),
        "now_human": status_page_service._human_dt(now),
    }


def _not_found(request: Request) -> HTMLResponse:
    context = {"meta_title": "Seite nicht gefunden", "meta_description": "Statusseite nicht verfügbar."}
    return status_page_service.render_template(request, "status/not_found.html", context, status_code=404)


@router.get("/status", response_class=HTMLResponse)
def operator_status_page(request: Request, db: Session = Depends(get_db)):
    if not monitoring_operator_enabled(db=db):
        return _not_found(request)
    page = status_page_service.operator_page_for_public(db)
    if page is None:
        return _not_found(request)
    context = status_page_service.build_operator_context(db, page, request=request)
    context.update(_now_context())
    return status_page_service.render_template(request, "status/operator.html", context)


@router.get("/status/embed", response_class=HTMLResponse)
def operator_status_embed(request: Request, db: Session = Depends(get_db)):
    if not monitoring_operator_enabled(db=db):
        return _not_found(request)
    page = status_page_service.operator_page_for_public(db)
    if page is None:
        return _not_found(request)
    context = status_page_service.build_embed_context(db, page, request=request)
    return status_page_service.render_template(request, "status/embed.html", context)


@router.get("/status/badge.svg")
def operator_status_badge(request: Request, db: Session = Depends(get_db)):
    if not monitoring_operator_enabled(db=db):
        return Response(content="", status_code=404, media_type="text/plain")
    page = status_page_service.operator_page_for_public(db)
    if page is None:
        return Response(content="", status_code=404, media_type="text/plain")
    svg = status_page_service.badge_svg(db, page)
    return Response(
        content=svg,
        media_type="image/svg+xml; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


def _asset_response(
    data: bytes,
    media_type: str,
    version: str,
    *,
    requested_version: str | None = None,
    if_none_match: str | None = None,
    default_cache: str = "public, no-cache",
) -> Response:
    etag = f'"{version}"'
    cache_control = (
        "public, max-age=31536000, immutable"
        if requested_version and requested_version == version
        else default_cache
    )
    headers = {"ETag": etag, "Cache-Control": cache_control}
    if if_none_match and etag in {tag.strip() for tag in if_none_match.split(",")}:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=media_type, headers=headers)


@router.get("/status/status.css")
def status_stylesheet(
    v: str | None = Query(None),
    if_none_match: str | None = Header(None),
) -> Response:
    data = status_page_service.status_css()
    version = hashlib.sha256(data).hexdigest()[:12]
    return _asset_response(
        data,
        "text/css; charset=utf-8",
        version,
        requested_version=v,
        if_none_match=if_none_match,
        default_cache="public, max-age=3600",
    )


@router.get("/status/background/{meteo_season}/{phase_file}.jpg")
def status_background_image(
    meteo_season: str,
    phase_file: str,
    if_none_match: str | None = Header(None),
) -> Response:
    rel_path = season_service.dashboard_background_rel_path(meteo_season, phase_file)
    path = season_service.resolve_frontend_asset(rel_path) if rel_path else None
    if path is None:
        return Response(content="", status_code=404, media_type="text/plain")
    data = path.read_bytes()
    version = hashlib.sha256(data).hexdigest()[:12]
    return _asset_response(
        data,
        "image/jpeg",
        version,
        if_none_match=if_none_match,
        default_cache="public, max-age=86400",
    )


@router.get("/status/season-particle/{season}.png")
def status_season_particle(
    season: str,
    if_none_match: str | None = Header(None),
) -> Response:
    path = season_service.season_particle_path(season)
    if path is None:
        return Response(content="", status_code=404, media_type="text/plain")
    data = path.read_bytes()
    version = hashlib.sha256(data).hexdigest()[:12]
    return _asset_response(
        data,
        "image/png",
        version,
        if_none_match=if_none_match,
        default_cache="public, max-age=86400",
    )


@router.get("/status/brand-logo")
def status_brand_logo(
    v: str | None = Query(None),
    if_none_match: str | None = Header(None),
    db: Session = Depends(get_db),
) -> Response:
    if not monitoring_operator_enabled(db=db):
        return Response(content="", status_code=404, media_type="text/plain")
    all_db = status_page_service._fresh_panel_settings_map(db)
    active = season_service.active_season(all_db)
    found = branding_service.resolve_effective_logo_bytes(all_db, active_season=active)
    if found is None:
        return Response(content="", status_code=404, media_type="text/plain")
    data, media_type, version, _slot = found
    return _asset_response(
        data,
        media_type,
        version,
        requested_version=v,
        if_none_match=if_none_match,
    )


def _serve_operator_icon(
    kind: str,
    *,
    v: str | None,
    if_none_match: str | None,
    db: Session,
) -> Response:
    if not monitoring_operator_enabled(db=db):
        return Response(content="", status_code=404, media_type="text/plain")
    all_db = status_page_service._fresh_panel_settings_map(db)
    active = season_service.active_season(all_db)
    found = branding_service.resolve_effective_icon_bytes(kind, all_db, active_season=active)
    if found is None:
        return Response(content="", status_code=404, media_type="text/plain")
    data, media_type, version = found
    return _asset_response(
        data,
        media_type,
        version,
        requested_version=v,
        if_none_match=if_none_match,
    )


@router.get("/status/favicon.ico")
def status_favicon(
    v: str | None = Query(None),
    if_none_match: str | None = Header(None),
    db: Session = Depends(get_db),
) -> Response:
    return _serve_operator_icon("favicon.ico", v=v, if_none_match=if_none_match, db=db)


@router.get("/status/apple-touch-icon.png")
def status_apple_touch_icon(
    v: str | None = Query(None),
    if_none_match: str | None = Header(None),
    db: Session = Depends(get_db),
) -> Response:
    return _serve_operator_icon("apple-touch-icon.png", v=v, if_none_match=if_none_match, db=db)


@router.get("/status/icon-192.png")
def status_icon_192(
    v: str | None = Query(None),
    if_none_match: str | None = Header(None),
    db: Session = Depends(get_db),
) -> Response:
    return _serve_operator_icon("icon-192.png", v=v, if_none_match=if_none_match, db=db)


@router.get("/status/robots.txt")
def status_robots(request: Request) -> PlainTextResponse:
    return PlainTextResponse(
        status_page_service.robots_txt(request=request),
        media_type="text/plain; charset=utf-8",
    )


@router.get("/status/sitemap.xml")
def status_sitemap(request: Request, db: Session = Depends(get_db)) -> Response:
    xml = status_page_service.sitemap_xml(db, request=request)
    return Response(content=xml, media_type="application/xml; charset=utf-8")


@router.get("/s/{slug}", response_class=HTMLResponse)
def customer_status_page(slug: str, request: Request, db: Session = Depends(get_db)):
    if not monitoring_customer_enabled(db=db):
        return _not_found(request)
    resolved = status_page_service.customer_page_for_public(db, slug)
    if resolved is None:
        return _not_found(request)
    page, owner = resolved
    context = status_page_service.build_customer_context(db, page, owner, request=request)
    context.update(_now_context())
    return status_page_service.render_template(request, "status/customer.html", context)


@router.get("/{server_id}/status", response_class=HTMLResponse)
def server_status_page(server_id: int, request: Request, db: Session = Depends(get_db)):
    """Pfad-Fallback auf der Betreiber-Domain: ``<panel>/<server-id>/status``."""
    if not monitoring_customer_enabled(db=db):
        return _not_found(request)
    resolved = status_page_service.customer_page_for_server(db, server_id)
    if resolved is None:
        return _not_found(request)
    page, owner = resolved
    context = status_page_service.build_customer_context(
        db, page, owner, request=request, server_id=server_id
    )
    context.update(_now_context())
    return status_page_service.render_template(request, "status/customer.html", context)
