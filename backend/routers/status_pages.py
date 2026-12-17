"""Oeffentliche, accountlose SSR-Statusseiten (Phase 4.5).

Alle Routen sind ohne Anmeldung erreichbar, setzen keine Cookies und liefern
strenges HTML ohne externe Assets. Drosselung erfolgt ausschliesslich ueber
kurzlebige, gesalzene In-Memory-Buckets (``status_rate_limit_service``).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from sqlalchemy.orm import Session

from database import get_db
from services import status_page_service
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


@router.get("/status/status.css")
def status_stylesheet() -> Response:
    return Response(
        content=status_page_service.status_css(),
        media_type="text/css; charset=utf-8",
        headers={"Cache-Control": "public, max-age=3600"},
    )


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
