"""Host-basiertes Routing fuer oeffentliche Status-Domains und -Subdomains.

Statusseiten sind unter dem Panel-Pfad (``/status`` und ``/s/<slug>``) sowie
optional unter einer verifizierten Custom-Domain oder ``<slug>.<status-zone>``
erreichbar. Diese reine ASGI-Middleware schreibt nur den internen Pfad um
(``/`` -> ``/status`` bzw. ``/s/<slug>``); die Sichtbarkeits- und Schalter-
pruefung bleibt in den Statusrouten.
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from services.frontend_domain_service import resolve_status_base_domain


def _panel_host() -> str:
    from services.frontend_domain_service import _panel_own_hostname

    return (_panel_own_hostname() or "").lower()


def _lookup_custom_status_host(host: str) -> tuple[str, str | None] | None:
    """Sucht eine verifizierte Statusseite zu einem Custom-Domain-Host."""
    from database import SessionLocal
    from models import MonitoringStatusPage

    session = SessionLocal()
    try:
        page = (
            session.query(MonitoringStatusPage)
            .filter(
                MonitoringStatusPage.custom_domain == host,
                MonitoringStatusPage.custom_domain_verified.is_(True),
            )
            .first()
        )
        if page is None:
            return None
        if page.scope == "operator":
            return ("operator", None)
        return ("customer", page.slug)
    except Exception:
        return None
    finally:
        session.close()


def _target_path_for_host(host: str, path: str) -> str | None:
    if not host:
        return None
    if host == _panel_host():
        return None
    base = resolve_status_base_domain()
    if base and host.endswith("." + base):
        label = host[: -(len(base) + 1)]
        if label and "." not in label:
            if path == "/":
                return f"/s/{label}"
            if path == "/robots.txt":
                return "/status/robots.txt"
            if path == "/sitemap.xml":
                return "/status/sitemap.xml"
        return None
    result = _lookup_custom_status_host(host)
    if result is None:
        return None
    kind, slug = result
    if path == "/":
        return "/status" if kind == "operator" else f"/s/{slug}"
    if path == "/robots.txt":
        return "/status/robots.txt"
    if path == "/sitemap.xml":
        return "/status/sitemap.xml"
    if path == "/badge.svg" and kind == "operator":
        return "/status/badge.svg"
    return None


class StatusHostMiddleware:
    """Reine ASGI-Middleware, die Status-Hosts auf die internen Routen umschreibt."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = (scope.get("method") or "GET").upper()
        if method not in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or "/"
        if path not in ("/", "/robots.txt", "/sitemap.xml", "/badge.svg"):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        raw_host = (headers.get("host") or "").split(",")[0].strip().lower()
        host = raw_host.split(":", 1)[0].rstrip(".") if ":" in raw_host and not raw_host.startswith("[") else raw_host.rstrip(".")
        if not host:
            await self.app(scope, receive, send)
            return
        base = resolve_status_base_domain()
        if host.endswith("." + base) if base else False:
            new_path = _target_path_for_host(host, path)
        else:
            new_path = await run_in_threadpool(_target_path_for_host, host, path)
        if new_path and new_path != path:
            scope = dict(scope)
            scope["path"] = new_path
            scope["raw_path"] = new_path.encode("utf-8")
        await self.app(scope, receive, send)
