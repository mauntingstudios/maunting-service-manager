"""Host-basiertes Routing fuer oeffentliche Status-Domains und -Subdomains.

Statusseiten sind unter dem Panel-Pfad (``/status`` und ``/s/<slug>``) sowie
optional unter einer verifizierten Custom-Domain oder ``<slug>.<status-zone>``
erreichbar. Diese reine ASGI-Middleware schreibt fuer Status-Hosts nur die
Statuspfade um (``/`` -> ``/status`` bzw. ``/s/<slug>``, dazu ``/robots.txt``,
``/sitemap.xml`` und beim Betreiber ``/badge.svg``) und beantwortet jeden
anderen Pfad auf einem Status-Host mit 404. So liefert eine Status-Domain nie
das Panel (``/login``, ``/api/...``, ``/assets/...``). Die Sichtbarkeits- und
Schalterpruefung bleibt in den Statusrouten.
"""

from __future__ import annotations

import ipaddress

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from services.frontend_domain_service import resolve_status_base_domain


def _panel_host() -> str:
    from services.frontend_domain_service import _panel_own_hostname

    return (_panel_own_hostname() or "").lower()


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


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


def _status_host_for(host: str) -> tuple[str, str | None] | None:
    """Klassifiziert einen Host: None = kein Status-Host, sonst (kind, slug)."""
    if not host or host == _panel_host():
        return None
    base = resolve_status_base_domain()
    if base and host.endswith("." + base):
        label = host[: -(len(base) + 1)]
        if label and "." not in label:
            return ("customer", label)
        return ("unknown", None)
    if "." not in host or _is_ip_literal(host):
        return None
    return _lookup_custom_status_host(host)


def _rewrite_status_path(kind: str, slug: str | None, path: str) -> str | None:
    if path == "/":
        if kind == "operator":
            return "/status"
        if kind == "customer" and slug:
            return f"/s/{slug}"
        return None
    if path == "/robots.txt":
        return "/status/robots.txt"
    if path == "/sitemap.xml":
        return "/status/sitemap.xml"
    if path == "/badge.svg" and kind == "operator":
        return "/status/badge.svg"
    return None


def _is_allowed_status_path(kind: str, slug: str | None, path: str) -> bool:
    """Interne Statuspfade, die ein Status-Host unveraendert erreichen darf."""
    if path == "/status/status.css":
        return True
    if kind == "operator":
        return path == "/status" or path.startswith("/status/")
    if kind == "customer" and slug:
        return path == f"/s/{slug}"
    return False


async def _send_not_found(send: Send) -> None:
    body = b"Not Found"
    await send(
        {
            "type": "http.response.start",
            "status": 404,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
                (b"x-content-type-options", b"nosniff"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class StatusHostMiddleware:
    """Reine ASGI-Middleware, die Status-Hosts auf die internen Routen umschreibt."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        raw_host = (headers.get("host") or "").split(",")[0].strip().lower()
        host = (
            raw_host.split(":", 1)[0].rstrip(".")
            if ":" in raw_host and not raw_host.startswith("[")
            else raw_host.rstrip(".")
        )
        if not host:
            await self.app(scope, receive, send)
            return
        base = resolve_status_base_domain()
        if base and host.endswith("." + base):
            status_host = _status_host_for(host)
        elif host == _panel_host() or "." not in host or _is_ip_literal(host):
            status_host = None
        else:
            status_host = await run_in_threadpool(_status_host_for, host)
        if status_host is None:
            await self.app(scope, receive, send)
            return

        kind, slug = status_host
        method = (scope.get("method") or "GET").upper()
        if method not in ("GET", "HEAD"):
            await _send_not_found(send)
            return
        path = scope.get("path") or "/"
        new_path = _rewrite_status_path(kind, slug, path)
        if new_path is not None:
            scope = dict(scope)
            scope["path"] = new_path
            scope["raw_path"] = new_path.encode("utf-8")
            await self.app(scope, receive, send)
            return
        if _is_allowed_status_path(kind, slug, path):
            await self.app(scope, receive, send)
            return
        await _send_not_found(send)
