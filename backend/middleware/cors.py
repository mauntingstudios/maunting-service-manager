"""Zentrale CORS-Konfiguration und Antwortkoepfe fuer Pfade ausserhalb von CORSMiddleware.

Die Wartungs-Middleware antwortet frueh, bevor die CORS-Schicht den Response
sieht. Sie nutzt dieselben erlaubten Origins, Methoden, Header und
Expose-Header wie ``DynamicCORSMiddleware`` in ``main.py``.
"""

from __future__ import annotations

from config import get_cors_origins, is_localhost_origin_allowed

CORS_ALLOW_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_ALLOW_HEADERS = ["*"]
CORS_EXPOSE_HEADERS = [
    "X-CSRF-Token",
    "Content-Disposition",
    "Content-Type",
    "X-Conversation-ID",
    "X-MSM-Dump-Size",
    "X-MSM-Dump-SHA256",
    "X-MSM-Export-Truncated",
    "X-Request-ID",
    "Retry-After",
]
CORS_MAX_AGE = 86400


def is_cors_origin_allowed(origin: str | None) -> bool:
    if not origin:
        return False
    return origin in get_cors_origins() or is_localhost_origin_allowed(origin)


def cors_headers_for_origin(origin: str | None) -> dict[str, str]:
    """CORS-Antwortkoepfe fuer eine einzelne Origin (kein Wildcard)."""
    if not origin:
        return {}
    headers: dict[str, str] = {"Vary": "Origin"}
    if is_cors_origin_allowed(origin):
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
        headers["Access-Control-Expose-Headers"] = ", ".join(CORS_EXPOSE_HEADERS)
    return headers
