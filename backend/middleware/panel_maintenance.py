"""ASGI-Middleware: Panel-Wartung liefert 503 mit Retry-After fuer regulaere Nutzer.

Berechtigte Betreiber mit ``monitoring.operator.manage`` kommen ueber
Bearer-Token oder Access-Cookie weiter ins Panel. Oeffentliche bzw. fuer die
Wartung notwendige Pfade (Auth, Health, Betreiber-Statusseite, Assets) bleiben
frei. WebSocket-Verbindungen werden fuer Nicht-Betreiber mit Close-Code 1013
abgelehnt.
"""

from __future__ import annotations

import json
from http import HTTPStatus

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_EXEMPT_PREFIXES = (
    "/api/auth/",
    "/api/health",
    "/api/version",
    "/api/monitoring/maintenance/public",
    "/status",
    "/s/",
    "/assets/",
)
_EXEMPT_EXACT = ("/api/auth", "/favicon.ico")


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


def _ws_subprotocol_token(scope: Scope) -> str | None:
    from dependencies import WS_BEARER_PROTOKOLL

    raw = _header_value(scope, "sec-websocket-protocol")
    entries = [part.strip() for part in raw.split(",") if part.strip()]
    for index, entry in enumerate(entries):
        if entry == WS_BEARER_PROTOKOLL and index + 1 < len(entries):
            return entries[index + 1]
    return None


def _operator_authorized(scope: Scope) -> bool:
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
        return False
    db = SessionLocal()
    try:
        user = _user_from_token(token, db)
        return bool(has_global_permission(db, user, "monitoring.operator.manage"))
    except Exception:
        return False
    finally:
        db.close()


def _html_page(title: str, reason: str | None, retry_after: int) -> bytes:
    safe_title = (
        str(title or "Wartung")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    safe_reason = (
        str(reason or "Das Panel wird gerade gewartet. Bitte versuche es gleich erneut.")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return (
        "<!doctype html><html lang=\"de\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{safe_title} – Maunting</title>"
        "<style>body{font-family:system-ui,sans-serif;margin:0;min-height:100vh;display:flex;"
        "align-items:center;justify-content:center;background:#0f172a;color:#e2e8f0}"
        "main{max-width:32rem;padding:2rem;text-align:center}h1{font-size:1.5rem}"
        "p{line-height:1.6;color:#cbd5e1}</style></head><body><main>"
        f"<h1>{safe_title}</h1><p>{safe_reason}</p>"
        f"<p>Erneuter Versuch in etwa {retry_after} Sekunden.</p>"
        "</main></body></html>"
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
        if (not is_websocket and method == "OPTIONS") or _is_exempt(path):
            await self.app(scope, receive, send)
            return

        from services import drain_service, monitoring_maintenance_service

        # Schneller Pfad ohne Datenbank: Panel-Wartung aktiviert immer den
        # Drain mit eigenem Grund. Fehlt er, ist keine Panel-Wartung aktiv.
        drain = drain_service.read_drain_state()
        if not drain or drain.get("reason") != monitoring_maintenance_service.PANEL_MAINTENANCE_DRAIN_REASON:
            monitoring_maintenance_service.invalidate_panel_cache()
            await self.app(scope, receive, send)
            return
        state = monitoring_maintenance_service.get_panel_maintenance_state()
        if not state:
            await self.app(scope, receive, send)
            return
        if _operator_authorized(scope):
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

        retry_after = int(state.get("retry_after_seconds") or 300)
        is_api = path.startswith("/api/")
        if is_api:
            body = json.dumps(
                {
                    "detail": {
                        "code": "panel_maintenance",
                        "message": "Panel befindet sich in Wartung",
                        "retry_after_seconds": retry_after,
                    }
                }
            ).encode("utf-8")
            content_type = "application/json"
        else:
            body = _html_page(
                state.get("title") or "Wartung",
                state.get("public_reason"),
                retry_after,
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
        status_phrase = HTTPStatus(503).phrase
        await send(
            {
                "type": "http.response.start",
                "status": 503,
                "headers": headers.raw,
            }
        )
        await send({"type": "http.response.body", "body": body})
