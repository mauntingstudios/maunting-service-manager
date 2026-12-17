"""Kurzlebige, gesalzene In-Memory-Drossel fuer oeffentliche Statusseiten.

Datenschutz-Invariante: Besucher-IPs werden niemals gespeichert, geloggt oder
in eine Datenbank geschrieben. Der Bucket-Schluessel ist ein HMAC-SHA256 ueber
die IP mit einem pro Prozess zufaelligen Salt; er verlaesst den RAM nicht.
Abgelaufene Buckets verschwinden automatisch (TTL = Fensterlaenge).
"""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import threading
import time

from fastapi import HTTPException, Request

#: Oeffentliches Budget je Fenster und Besucher (nur In-Memory, kein Persistieren).
MAX_REQUESTS_PER_WINDOW = 600
WINDOW_SECONDS = 60
MAX_BUCKETS = 50_000

_salt = secrets.token_bytes(32)
_buckets: dict[str, tuple[float, int]] = {}
_lock = threading.Lock()
_clock = time.monotonic


def reset_for_tests() -> None:
    """Leert alle Buckets und rotiert den Salt (nur fuer Tests)."""
    global _salt
    with _lock:
        _buckets.clear()
        _salt = secrets.token_bytes(32)


def rotate_salt() -> None:
    """Rotiert den Salt und verwirft alle laufenden Buckets."""
    global _salt
    with _lock:
        _buckets.clear()
        _salt = secrets.token_bytes(32)


def _key_for_ip(ip: str) -> str:
    return hmac.new(_salt, (ip or "").encode("utf-8"), hashlib.sha256).hexdigest()


def _prune_locked(now: float) -> None:
    expired = [key for key, (expires_at, _count) in _buckets.items() if expires_at <= now]
    for key in expired:
        _buckets.pop(key, None)
    if len(_buckets) > MAX_BUCKETS:
        # Aelteste Eintraege zuerst verwerfen; kein unbegrenztes Wachstum.
        ordered = sorted(_buckets.items(), key=lambda item: item[1][0])
        for key, _value in ordered[: len(ordered) - MAX_BUCKETS]:
            _buckets.pop(key, None)


def pruefe_anfrage(ip: str) -> tuple[bool, int]:
    """Prueft und zaehlt eine Anfrage. Gibt ``(erlaubt, retry_after_sekunden)``.

    Die uebergebene IP wird nur fuer den HMAC im Speicher verwendet und nirgends
    abgelegt. Es findet kein Logging statt.
    """
    now = _clock()
    key = _key_for_ip(ip)
    with _lock:
        _prune_locked(now)
        entry = _buckets.get(key)
        if entry is None or entry[0] <= now:
            _buckets[key] = (now + max(1, int(WINDOW_SECONDS)), 1)
            return True, 0
        expires_at, count = entry
        if count >= max(1, int(MAX_REQUESTS_PER_WINDOW)):
            retry_after = max(1, math.ceil(expires_at - now))
            return False, retry_after
        _buckets[key] = (expires_at, count + 1)
        return True, 0


def status_rate_limit(request: Request) -> None:
    """FastAPI-Dependency fuer oeffentliche Statusrouten (429 mit Retry-After)."""
    from middleware.rate_limit import get_client_ip

    allowed, retry_after = pruefe_anfrage(get_client_ip(request))
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Zu viele Anfragen. Bitte warte einen Moment.",
            headers={"Retry-After": str(retry_after)},
        )
