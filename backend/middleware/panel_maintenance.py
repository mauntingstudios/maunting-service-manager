"""ASGI-Middleware: Panel-Wartung sperrt nur den Panel-Kern.

Waehrend einer aktiven Panel-Wartung werden nur die Kernbereiche
(``/api/servers``, ``/api/files``, ``/api/backups``, ``/api/admin``,
``/api/nodes``, ``/api/settings``, ``/api/monitoring/operator``) fuer
regulaere Nutzer mit 503 und Retry-After beantwortet. Tresor, Messenger,
Notizen, Kalender, KI, Shop, Auth, Health, Doku und die statische SPA-Shell
bleiben erreichbar. Betreiber mit ``monitoring.operator.manage`` oder
``panel.maintenance.access`` kommen ueber Bearer-Token oder Access-Cookie
weiter. Ungueltige oder abgelaufene Tokens beantworten die Kern-Pfade mit
401, damit der Client refreshen kann. WebSocket-Verbindungen werden nur auf
gesperrten Kern-Pfaden fuer Nicht-Betreiber mit Close-Code 1013 abgelehnt.
"""

from __future__ import annotations

import html
import json
import logging
from http import HTTPStatus
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from middleware.cors import cors_headers_for_origin

logger = logging.getLogger(__name__)

_EXEMPT_PREFIXES = (
    "/api/auth/",
    "/api/health",
    "/api/version",
    "/api/monitoring/maintenance/public",
    "/api/settings/public/branding/logo/",
    "/status",
    "/s/",
    "/assets/",
)
_EXEMPT_EXACT = ("/api/auth", "/favicon.ico", "/logo.png")

_LOCKED_PREFIXES = (
    "/api/servers",
    "/api/files",
    "/api/backups",
    "/api/admin",
    "/api/nodes",
    "/api/settings",
    "/api/monitoring/operator",
)

_ACCESS_AUTHORIZED = "authorized"
_ACCESS_INVALID = "invalid"
_ACCESS_ANONYMOUS = "anonymous"


def _parse_cookies(header: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in header.split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if name:
            cookies[name] = value.strip()
    return cookies


def _header_value(scope: Scope, name: str) -> str:
    wanted = name.lower().encode("latin-1")
    for key, value in scope.get("headers", []) or []:
        if key.lower() == wanted:
            return value.decode("latin-1")
    return ""


def _is_exempt(path: str) -> bool:
    if path in _EXEMPT_EXACT:
        return True
    return any(path.startswith(prefix) for prefix in _EXEMPT_PREFIXES)


def _is_locked(path: str) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in _LOCKED_PREFIXES)


def _ws_subprotocol_token(scope: Scope) -> str | None:
    from dependencies import WS_BEARER_PROTOKOLL

    raw = _header_value(scope, "sec-websocket-protocol")
    entries = [part.strip() for part in raw.split(",") if part.strip()]
    for index, entry in enumerate(entries):
        if entry == WS_BEARER_PROTOKOLL and index + 1 < len(entries):
            return entries[index + 1]
    return None


def _operator_access(scope: Scope) -> str:
    from fastapi import HTTPException
    from cookies import lies_zugangstoken
    from database import SessionLocal
    from dependencies import _user_from_token
    from services.permission_service import has_global_permission

    token = _ws_subprotocol_token(scope) if scope.get("type") == "websocket" else None
    if not token:
        auth = _header_value(scope, "authorization")
        if auth[:7].lower() == "bearer ":
            token = auth[7:].strip() or None
    if not token:
        cookie_header = _header_value(scope, "cookie")
        if cookie_header:
            token = lies_zugangstoken(_parse_cookies(cookie_header))
    if not token:
        return _ACCESS_ANONYMOUS
    db = SessionLocal()
    try:
        user = _user_from_token(token, db)
        for key in ("monitoring.operator.manage", "panel.maintenance.access"):
            if has_global_permission(db, user, key):
                return _ACCESS_AUTHORIZED
        return _ACCESS_ANONYMOUS
    except HTTPException:
        return _ACCESS_INVALID
    except Exception:
        return _ACCESS_ANONYMOUS
    finally:
        db.close()


def _branding_payload() -> dict[str, Any]:
    """Oeffentliche Markenangaben (Whitelabel) fuer Wartungsseite und JSON."""
    fallback = {
        "name": "Maunting Service Manager",
        "tagline": "",
        "logo_mode": "default",
        "logo_url": None,
    }
    try:
        from services import branding_service

        raw = branding_service.get_public_branding()
    except Exception:
        return fallback
    if not isinstance(raw, dict):
        return fallback
    logo_url = raw.get("logo_url") if raw.get("logo_mode") == "custom" else None
    return {
        "name": str(raw.get("name") or fallback["name"]),
        "tagline": str(raw.get("tagline") or ""),
        "logo_mode": "custom" if isinstance(logo_url, str) and logo_url else "default",
        "logo_url": logo_url if isinstance(logo_url, str) and logo_url else None,
    }


def _html_page(
    title: str,
    reason: str | None,
    retry_after: int,
    branding: dict[str, Any] | None = None,
) -> bytes:
    brand = branding or _branding_payload()
    safe_brand = html.escape(str(brand.get("name") or "Maunting Service Manager"))
    safe_tagline = html.escape(str(brand.get("tagline") or ""))
    safe_title = html.escape(str(title or "Wartung"))
    safe_reason = html.escape(
        str(reason or "Das Panel wird gerade gewartet. Bitte versuche es gleich erneut.")
    )
    logo_url = brand.get("logo_url") if brand.get("logo_mode") == "custom" else None
    safe_logo = html.escape(str(logo_url or "/logo.png"))
    tagline_html = f'<p class="brand-tagline">{safe_tagline}</p>' if safe_tagline else ""
    return (
        "<!doctype html><html lang=\"de\"><head>"
        "<meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<meta name=\"color-scheme\" content=\"dark light\">"
        f"<title>{safe_title} – {safe_brand}</title>"
        "<style>"
        ":root{color-scheme:dark;--w-canvas:hsl(196 41% 5%);--w-card:hsl(204 25% 10% / .92);"
        "--w-text:hsl(189 43% 94%);--w-muted:hsl(192 20% 68%);--w-line:hsl(190 92% 62% / .18);"
        "--w-accent:hsl(190 92% 62%);--w-glow:hsl(190 92% 62% / .16);"
        "--w-grid:hsl(190 92% 62% / .05);--w-warn:hsl(38 92% 50%);}"
        "@media (prefers-color-scheme: light){:root{color-scheme:light;"
        "--w-canvas:hsl(200 30% 97%);--w-card:hsl(0 0% 100% / .94);"
        "--w-text:hsl(200 35% 12%);--w-muted:hsl(200 18% 38%);"
        "--w-line:hsl(200 30% 78%);--w-accent:hsl(196 75% 34%);"
        "--w-glow:hsl(196 75% 45% / .12);--w-grid:hsl(200 30% 40% / .07);}}"
        "*{box-sizing:border-box}"
        "body{margin:0;min-height:100vh;min-height:100dvh;font-family:Inter,system-ui,sans-serif;"
        "background:radial-gradient(46rem 26rem at 18% 0%,var(--w-glow),transparent 62%),"
        "radial-gradient(38rem 24rem at 100% 100%,hsl(188 100% 86% / .06),transparent 60%),"
        "var(--w-canvas);color:var(--w-text);display:flex;align-items:center;justify-content:center;"
        "padding:2rem 1rem}"
        "main{position:relative;isolation:isolate;width:100%;max-width:36rem;text-align:center}"
        "main::before{content:\"\";position:absolute;inset:-4rem;z-index:-1;pointer-events:none;"
        "background-image:linear-gradient(to right,var(--w-grid) 1px,transparent 1px),"
        "linear-gradient(to bottom,var(--w-grid) 1px,transparent 1px);background-size:44px 44px;"
        "-webkit-mask-image:radial-gradient(ellipse at center,#000 25%,transparent 75%);"
        "mask-image:radial-gradient(ellipse at center,#000 25%,transparent 75%)}"
        ".card{position:relative;overflow:hidden;border-radius:1.35rem;border:1px solid var(--w-line);"
        "background:var(--w-card);box-shadow:0 24px 60px hsl(0 0% 0% / .34);padding:2.5rem 2rem}"
        ".card::before{content:\"\";position:absolute;left:0;right:0;top:0;height:2px;"
        "background:linear-gradient(90deg,transparent,var(--w-accent),transparent);opacity:.8}"
        ".logo{width:5rem;height:5rem;border-radius:9999px;object-fit:cover;"
        "border:1px solid var(--w-line);box-shadow:0 0 32px var(--w-glow);margin:0 auto 1rem;display:block}"
        ".brand{font-family:Manrope,system-ui,sans-serif;font-size:.8rem;font-weight:700;"
        "letter-spacing:.08em;text-transform:uppercase;color:var(--w-accent);margin:0}"
        ".brand-tagline{font-size:.8rem;color:var(--w-muted);margin:.35rem 0 0}"
        ".badge{display:inline-flex;align-items:center;gap:.4rem;margin-top:1.25rem;padding:.3rem .75rem;"
        "border-radius:9999px;border:1px solid hsl(38 92% 50% / .35);background:hsl(38 92% 50% / .12);"
        "color:var(--w-warn);font-size:.7rem;font-weight:600;letter-spacing:.16em;text-transform:uppercase}"
        ".dot{width:.45rem;height:.45rem;border-radius:9999px;background:currentColor}"
        "h1{font-family:Manrope,system-ui,sans-serif;font-size:clamp(1.5rem,4vw,2rem);"
        "line-height:1.15;letter-spacing:-.02em;margin:1rem 0 .5rem}"
        "p.reason{font-size:1rem;line-height:1.6;color:var(--w-muted);margin:0 auto;max-width:26rem}"
        ".retry-hint{font-size:.8rem;color:var(--w-muted);margin:1.25rem 0 0}"
        ".actions{margin-top:1.75rem;display:flex;justify-content:center}"
        ".retry{display:inline-flex;align-items:center;justify-content:center;gap:.5rem;"
        "min-height:2.75rem;padding:0 1.5rem;border-radius:.75rem;text-decoration:none;"
        "font-weight:600;font-size:.95rem;background:var(--w-accent);color:var(--w-canvas);"
        "box-shadow:0 12px 28px var(--w-glow);transition:transform .18s ease,filter .18s ease}"
        ".retry:hover{filter:brightness(1.06)}"
        ".retry:active{transform:scale(.99)}"
        ".retry:focus-visible{outline:2px solid var(--w-accent);outline-offset:3px}"
        "svg{width:1rem;height:1rem;flex-shrink:0}"
        "</style></head><body class=\"msm-wartungsseite\"><main>"
        "<section class=\"card\" aria-labelledby=\"wartung-titel\">"
        f"<img class=\"logo\" src=\"{safe_logo}\" alt=\"{safe_brand}\" width=\"80\" height=\"80\">"
        f"<p class=\"brand\">{safe_brand}</p>{tagline_html}"
        "<span class=\"badge\"><span class=\"dot\" aria-hidden=\"true\"></span>Wartung</span>"
        f"<h1 id=\"wartung-titel\">{safe_title}</h1>"
        f"<p class=\"reason\">{safe_reason}</p>"
        f"<p class=\"retry-hint\">Erneuter Versuch in etwa {int(retry_after)} Sekunden.</p>"
        "<div class=\"actions\"><a class=\"retry\" href=\"\">"
        "<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" "
        "stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\">"
        "<path d=\"M21 12a9 9 0 1 1-2.64-6.36\"/><path d=\"M21 3v6h-6\"/></svg>"
        "Erneut versuchen</a></div>"
        "</section></main></body></html>"
    ).encode("utf-8")


class PanelMaintenanceMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        is_websocket = scope["type"] == "websocket"
        path = scope.get("path") or ""
        method = str(scope.get("method") or "GET").upper()
        if (
            (not is_websocket and method == "OPTIONS")
            or _is_exempt(path)
            or not _is_locked(path)
        ):
            await self.app(scope, receive, send)
            return

        from services import drain_service, monitoring_maintenance_service

        # Massgeblich ist das aktive Panel-Fenster in der Datenbank. Ist die DB
        # nicht lesbar, liefert get_panel_maintenance_state None (fail-open),
        # damit ein DB-Fehler das Panel nicht dauerhaft sperrt.
        state = monitoring_maintenance_service.get_panel_maintenance_state()
        if not state:
            await self.app(scope, receive, send)
            return
        # Drain-Flag fehlt oder ist abgelaufen, obwohl ein aktives Panel-Fenster
        # existiert: Sperre bleibt bestehen und der Drain wird erneuert.
        drain = drain_service.read_drain_state()
        if (
            not drain
            or drain.get("reason")
            != monitoring_maintenance_service.PANEL_MAINTENANCE_DRAIN_REASON
        ):
            try:
                drain_service.enable_drain(
                    reason=monitoring_maintenance_service.PANEL_MAINTENANCE_DRAIN_REASON,
                    ttl_seconds=monitoring_maintenance_service.PANEL_DRAIN_TTL_SECONDS,
                )
                monitoring_maintenance_service.invalidate_panel_cache()
            except Exception as exc:
                logger.warning(
                    "Panel-Drain konnte nicht erneuert werden (%s)",
                    type(exc).__name__,
                )
        access = _operator_access(scope)
        if access == _ACCESS_AUTHORIZED:
            await self.app(scope, receive, send)
            return
        if is_websocket:
            await send({"type": "websocket.accept"})
            await send(
                {
                    "type": "websocket.close",
                    "code": 1013,
                    "reason": "Panel maintenance",
                }
            )
            return
        if access == _ACCESS_INVALID:
            body = json.dumps(
                {
                    "detail": {
                        "code": "maintenance_token_invalid",
                        "message": "Token ungueltig oder abgelaufen",
                    }
                }
            ).encode("utf-8")
            headers = MutableHeaders(
                raw=[
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("latin-1")),
                    (b"cache-control", b"no-store"),
                ]
            )
            for name, value in cors_headers_for_origin(_header_value(scope, "origin")).items():
                headers[name] = value
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": headers.raw,
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        retry_after = int(state.get("retry_after_seconds") or 300)
        branding = _branding_payload()
        is_api = path.startswith("/api/")
        if is_api:
            body = json.dumps(
                {
                    "detail": {
                        "code": "panel_maintenance",
                        "message": "Panel befindet sich in Wartung",
                        "title": state.get("title"),
                        "public_reason": state.get("public_reason"),
                        "ends_at": state.get("ends_at"),
                        "retry_after_seconds": retry_after,
                        "branding": branding,
                    }
                }
            ).encode("utf-8")
            content_type = "application/json"
        else:
            body = _html_page(
                state.get("title") or "Wartung",
                state.get("public_reason"),
                retry_after,
                branding,
            )
            content_type = "text/html; charset=utf-8"

        headers = MutableHeaders(
            raw=[
                (b"content-type", content_type.encode("latin-1")),
                (b"content-length", str(len(body)).encode("latin-1")),
                (b"retry-after", str(retry_after).encode("latin-1")),
                (b"cache-control", b"no-store"),
            ]
        )
        for name, value in cors_headers_for_origin(_header_value(scope, "origin")).items():
            headers[name] = value
        status_phrase = HTTPStatus(503).phrase
        await send(
            {
                "type": "http.response.start",
                "status": 503,
                "headers": headers.raw,
            }
        )
        await send({"type": "http.response.body", "body": body})
