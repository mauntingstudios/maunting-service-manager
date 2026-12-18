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

from contextvars import ContextVar
import ipaddress

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from services.frontend_domain_service import resolve_status_base_domain

#: True, solange die aktuelle Anfrage ueber einen Status-Host laeuft. Der
#: Access-Log-Filter in ``main.py`` nutzt das, weil Uvicorn im Logeintrag
#: keinen Host mitfuehrt und Status-Domains beliebige Pfade (/, Icons, 404)
#: ausliefern.
_STATUS_HOST_REQUEST: ContextVar[bool] = ContextVar("msm_status_host_request", default=False)


def is_status_host_request() -> bool:
    """True, wenn die laufende Anfrage ueber einen Status-Host kommt."""
    return _STATUS_HOST_REQUEST.get()


def _panel_host() -> str:
    from services.frontend_domain_service import _panel_own_hostname

    return (_panel_own_hostname() or "").lower()


def _api_host() -> str:
    from services.frontend_domain_service import _api_own_hostname

    return (_api_own_hostname() or "").lower()


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _lookup_custom_status_host(host: str) -> tuple[str, str | None] | None:
    """Sucht eine aktive zentrale Status-Zuordnung (Altspalte nur als Fallback)."""
    from database import SessionLocal
    from models import DomainAssignment, MonitoringStatusPage, UserDomain

    session = SessionLocal()
    try:
        assignment = (
            session.query(DomainAssignment)
            .join(UserDomain, UserDomain.id == DomainAssignment.domain_id)
            .filter(
                DomainAssignment.hostname == host,
                DomainAssignment.purpose == "monitoring_status",
                DomainAssignment.target_type == "status_page",
                DomainAssignment.state == "active",
                UserDomain.verified.is_(True),
            )
            .first()
        )
        page = None
        if assignment is not None:
            try:
                page = session.get(MonitoringStatusPage, int(assignment.target_id))
            except (TypeError, ValueError):
                page = None
        if page is None:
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


def _zone_status_host(host: str) -> tuple[str, str | None] | None:
    """Erkennt eine Subdomain der Status-Zone: (kind, slug) oder None."""
    base = resolve_status_base_domain()
    if not base or not host.endswith("." + base):
        return None
    label = host[: -(len(base) + 1)]
    if label and "." not in label:
        return ("customer", label)
    return ("unknown", None)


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
    if kind == "operator":
        if path == "/favicon.ico":
            return "/status/favicon.ico"
        if path in ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
            return "/status/apple-touch-icon.png"
    return None


def _is_allowed_status_path(kind: str, slug: str | None, path: str) -> bool:
    """Interne Statuspfade, die ein Status-Host unveraendert erreichen darf."""
    if (
        path == "/status/status.css"
        or path.startswith("/status/background/")
        or path.startswith("/status/season-particle/")
    ):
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
        # Jeder Request startet neutral; ein zuvor stehen gelassener Marker
        # (siehe Ausnahmepfad unten) kann so keinen Panel-Request unterdruecken.
        _STATUS_HOST_REQUEST.set(False)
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
        if host in (_panel_host(), _api_host()) or "." not in host or _is_ip_literal(host):
            await self.app(scope, receive, send)
            return
        status_host = _zone_status_host(host)
        if status_host is None:
            status_host = await run_in_threadpool(_lookup_custom_status_host, host)
        if status_host is None:
            await self.app(scope, receive, send)
            return

        kind, slug = status_host
        _STATUS_HOST_REQUEST.set(True)
        try:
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
        except BaseException:
            # Marker stehen lassen: Starlettes ServerErrorMiddleware liegt
            # ausserhalb dieser Middleware und schreibt beim 500-Response noch
            # den Uvicorn-Access-Log mit Originalpfad und Besucher-IP. Der
            # naechste Request setzt den Marker oben wieder auf False.
            raise
        else:
            _STATUS_HOST_REQUEST.set(False)
