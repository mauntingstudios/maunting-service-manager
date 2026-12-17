"""Outbound-Webhook-Versand (MSM -> Drittsystem wie Discord-Bot).

Sicherheitsmodell
-----------------
- Jede Subscription hat ihr eigenes Secret. Wir senden den Klartext-Wert
  ausschliesslich beim Anlegen / Rotieren einmal an den Aufrufer zurueck
  und legen NUR `hashlib.sha256(secret)` in der DB ab.
- Bei der Zustellung wird das Klartext-Secret als `X-Webhook-Secret`-Header
  mitgesendet (Empfaenger-Verifizierung). Es wird NIE geloggt.
- Versand erfolgt immer aus einem dedizierten Worker-Thread oder Background-
  Task; wir blockieren HTTP-Requests NICHT mit langen Webhook-Versuchen.
- Fehlertexte (Exception-Messages) koennen URLs enthalten — wir kuerzen
  sie und loggen nur den Statuscode, niemals die volle URL.

KISS-Prinzipien
---------------
- Eine Datei, ein klarer Vertrag (dispatch_event).
- Keine externe Lib; httpx ist bereits im Projekt (requirements.txt).
- HTTP 2xx = success. 4xx = failed, kein retry (Client-Fehler).
  5xx/Network = failed, retry mit Backoff.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import re
import secrets
import socket
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from models.server import Server
from models.webhook_delivery import WebhookDelivery
from models.webhook_subscription import WebhookSubscription

logger = logging.getLogger(__name__)


# Limits & Defaults
MAX_TARGET_URL_LENGTH = 2048
MAX_PAYLOAD_BYTES = 16 * 1024
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_RETRIES = 3
DELIVERY_RETENTION_DAYS = 7
DELIVERY_RETENTION_PER_SUB = 100


# Event-Typen, die verschickt werden koennen. Wird in Routers + UI verwendet.
EVENT_STATUS_CHANGE = "status_change"
EVENT_PLAYER_UPDATE = "player_update"
EVENT_ERROR = "error"
EVENT_GUARDIAN_INCIDENT = "guardian_incident"
EVENT_KNOWN_TYPES = frozenset({EVENT_STATUS_CHANGE, EVENT_PLAYER_UPDATE, EVENT_ERROR, EVENT_GUARDIAN_INCIDENT})



# ── Public API: Test-Secret generieren + hashen ─────────────────────────────


def generate_secret() -> str:
    """URL-sicherer Token fuer den Empfaenger (Discord-Bot etc.)."""
    return secrets.token_urlsafe(32)


def hash_secret(secret: str) -> str:
    """SHA-256 Hex (64 Zeichen). Constant-time compare im Empfaenger."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def secret_hint(secret: str) -> str:
    """Letzte 4 Zeichen als UX-Erinnerung."""
    if len(secret) < 4:
        return "****"
    return f"...{secret[-4:]}"


def payload_hash(payload_text: str) -> str:
    return hashlib.sha256(payload_text.encode("utf-8")).hexdigest()


# ── Subscription-Filter (event_filter: "status_change,player_update" | "") ──


def _filter_matches(event_filter: str | None, event_type: str) -> bool:
    """True wenn der Event-Typ vom Subscription-Filter abgedeckt ist.

    Leer/None = "alle senden" (KISS-Default: User abonniert pauschal).
    WICHTIG: Hier wird NIE per ``event_type in filter`` geprueft — wir
    wollen Wortgleichheit auf dem vollen Event-Namen, sonst feuert
    "status_change" auch in einem Filter "change" (false positive).
    """
    if not event_filter:
        return True
    wanted = {e.strip() for e in event_filter.split(",") if e.strip()}
    if not wanted:
        return True
    return event_type in wanted


# ── Core dispatch ───────────────────────────────────────────────────────────


async def dispatch_event(
    db: Session,
    *,
    server: Server,
    event_type: str,
    payload: dict[str, Any],
) -> list[int]:
    """Sendet `payload` an alle aktiven Subscriptions dieses Servers.

    Wird auch synchron aus dem Lifecycle-/Scheduler-Pfad aufgerufen.
    Da httpx asynchron ist, delegieren wir den eigentlichen HTTP-Call in
    einen separaten Background-Task (Fire-and-forget). Synchroner Pfad
    bekommt NUR die Liste der versendeten Delivery-IDs zurueck
    (Logging/Debug). Bei Auftreten eines Fehlers wird der Delivery-Record
    im `failed` Status persistiert.

    WICHTIG: Niemals Plaintext-Secret oder volle URL loggen.
    """
    # Subscription-Lookup ist billig; pro Server idR <10 Records.
    subs = (
        db.query(WebhookSubscription)
        .filter(
            WebhookSubscription.server_id == server.id,
            WebhookSubscription.enabled.is_(True),
        )
        .all()
    )
    if not subs:
        return []

    payload_text = _serialize_payload(payload, event_type)
    if len(payload_text.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        logger.warning(
            "outbound-webhook: payload too large for server_id=%s (event=%s), skipping",
            server.id,
            event_type,
        )
        return []

    delivery_ids: list[int] = []
    for sub in subs:
        if not _filter_matches(sub.event_filter, event_type):
            continue

        delivery = WebhookDelivery(
            subscription_id=sub.id,
            server_id=server.id,
            event_type=event_type[:64],
            payload=payload_text,
            payload_hash=payload_hash(payload_text),
            status="pending",
            attempt=1,
            sent_at=datetime.now(timezone.utc),
        )
        db.add(delivery)
        db.flush()
        delivery_ids.append(delivery.id)
    db.commit()

    # Background-Tasks starten
    for sub in subs:
        if not _filter_matches(sub.event_filter, event_type):
            continue
        # Den jeweiligen Delivery-Record finden, der zu dieser Subscription gehoert
        dlv = next((d for d in db.identity_map.values()
                    if isinstance(d, WebhookDelivery)
                    and d.subscription_id == sub.id
                    and d.status == "pending"), None)
        if dlv is None:
            continue
        asyncio.create_task(
            _send_with_retry(sub.id, delivery_id=dlv.id),
            name=f"webhook-delivery-{dlv.id}",
        )

    return delivery_ids


async def _send_with_retry(subscription_id: int, delivery_id: int) -> None:
    """Sendet eine einzelne Zustellung mit Retry+Backoff.

    Persistiert Ergebnis direkt in den `webhook_deliveries`-Record und
    aktualisiert den `last_delivery_*`-Snapshot der Subscription.

    Args:
        subscription_id: Welche Subscription gerade sendet
        delivery_id: Welcher konkreter Delivery-Record persistiert wurde

    Side Effects:
        Schreibt `status`, `response_code`, `error`, `attempt` an den
        Delivery-Record sowie `last_delivery_*` an die Subscription.
    """
    backoff_choices = [1, 4, 16]  # Sekunden; 3 Versuche insgesamt
    last_error: str | None = None
    last_code: int | None = None

    # Frische DB-Session, weil wir aus einem Background-Task laufen
    from database import SessionLocal
    db = SessionLocal()
    try:
        sub = db.get(WebhookSubscription, subscription_id)
        delivery = db.get(WebhookDelivery, delivery_id)
        if sub is None or delivery is None:
            return

        secret = _load_plaintext_secret(sub, db)
        if not secret:
            delivery.status = "failed"
            delivery.error = "Secret nicht abrufbar"
            db.commit()
            return

        for attempt_index, sleep_seconds in enumerate([0] + backoff_choices):
            if sleep_seconds > 0:
                await asyncio.sleep(sleep_seconds)
            delivery.attempt = attempt_index + 1
            delivery.sent_at = datetime.now(timezone.utc)
            is_discord = "discord.com/api/webhooks" in sub.target_url
            payload_content = (
                format_discord_payload(delivery.payload, delivery.event_type).encode("utf-8")
                if is_discord
                else delivery.payload.encode("utf-8")
            )
            try:
                async with httpx.AsyncClient(
                    timeout=DEFAULT_TIMEOUT_SECONDS,
                    follow_redirects=False,  # kein stilles Folgen
                ) as client:
                    resp = await client.post(
                        sub.target_url,
                        content=payload_content,
                        headers={
                            "Content-Type": "application/json",
                            "X-Webhook-Secret": secret,
                            "X-MSM-Event": delivery.event_type,
                            "X-MSM-Delivery": str(delivery_id),
                            "User-Agent": "MSM-Webhook/1.0",
                        },
                    )
                last_code = resp.status_code
                if 200 <= resp.status_code < 300:
                    delivery.status = "ok"
                    delivery.response_code = resp.status_code
                    delivery.error = None
                    sub.last_delivery_status = "ok"
                    sub.last_response_code = resp.status_code
                    sub.last_delivery_at = datetime.now(timezone.utc)
                    db.commit()
                    return
                # 4xx ist Client-Fehler — kein Retry
                if 400 <= resp.status_code < 500:
                    delivery.status = "failed"
                    delivery.response_code = resp.status_code
                    delivery.error = f"HTTP {resp.status_code}"
                    sub.last_delivery_status = "failed"
                    sub.last_response_code = resp.status_code
                    sub.last_delivery_at = datetime.now(timezone.utc)
                    db.commit()
                    return
                # 5xx → retry
                last_error = f"HTTP {resp.status_code}"
                db.commit()
            except (httpx.RequestError, httpx.HTTPError) as exc:
                # Kein URL/Body im Log — nur Fehlertyp
                last_error = type(exc).__name__
                db.commit()
            except Exception as exc:  # pragma: no cover — defensive
                last_error = type(exc).__name__
                logger.exception("outbound-webhook: unhandled exception (delivery=%s)", delivery_id)

        # Alle Retries ausgeschoepft
        delivery.status = "failed"
        delivery.response_code = last_code
        delivery.error = (last_error or "Unknown failure")[:1000]
        sub.last_delivery_status = "failed"
        sub.last_response_code = last_code
        sub.last_delivery_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()


def _load_plaintext_secret(sub: WebhookSubscription, db: Session) -> str | None:
    """Laedt das Klartext-Secret fuer den Versand.

    Wir speichern absichtlich KEINEN Klartext in der DB. Stattdessen wird
    das Secret aus einem kleinen In-Memory-Store geliefert, den der
    Router befuellt, sobald der User das Secret generiert oder rotiert.

    Hintergrund: Ein Server-Manager darf KEINEN symmetrischen Reversible-
    Storage bauen (Security.md §4 verbietet eigene Krypto). Wir uebergeben
    das Secret also nur einmal vom Anlege-Handler an den Dispatcher.
    """
    from services.outbound_webhook_secret_store import get as secret_store_get
    return secret_store_get(sub.id)


def secret_store_put(subscription_id: int, plaintext: str) -> None:
    """Legt das Klartext-Secret im In-Memory-Store ab (nur Prozess-Lifetime).

    Aufgerufen vom Router nach erfolgreichem enable/rotate/secret-update
    sowie beim Server-Start aus dem Bootstrap-Loader (sofern vorhanden).
    """
    from services.outbound_webhook_secret_store import put as secret_store_put_fn
    secret_store_put_fn(subscription_id, plaintext)


# ── Payload-Builder ─────────────────────────────────────────────────────────


def build_status_payload(server: Server) -> dict[str, Any]:
    """Generisches Server-Status-Payload."""
    return {
        "event_type": EVENT_STATUS_CHANGE,
        "server_id": server.id,
        "server_name": server.name,
        "game_type": server.game_type,
        "status": server.status,
        "status_message": server.status_message,
        "started_at": server.last_started_at.isoformat() if server.last_started_at else None,
        "uptime_seconds": server.uptime_seconds,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def build_player_payload(server: Server, players: int, max_players: int | None) -> dict[str, Any]:
    """Spieler-/Slot-Payload."""
    return {
        "event_type": EVENT_PLAYER_UPDATE,
        "server_id": server.id,
        "server_name": server.name,
        "status": server.status,
        "player_count": int(players),
        "max_players": int(max_players) if max_players is not None else None,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def build_error_payload(server: Server, error: str) -> dict[str, Any]:
    return {
        "event_type": EVENT_ERROR,
        "server_id": server.id,
        "server_name": server.name,
        "status": server.status,
        "error": (error or "")[:500],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def build_guardian_incident_payload(
    server: Server, incident_type: str, status: str, description: str
) -> dict[str, Any]:
    """Guardian-Incident-Payload fuer Outbound Webhooks."""
    return {
        "event_type": EVENT_GUARDIAN_INCIDENT,
        "server_id": server.id,
        "server_name": server.name,
        "incident_type": incident_type,
        "status": status,
        "description": (description or "")[:1000],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def format_discord_payload(raw_payload_str: str, event_type: str) -> str:
    """Wandelt generische Webhook-Payloads in strukturierte Discord-Embed-JSONs um."""
    try:
        data = json.loads(raw_payload_str)
    except Exception:
        return raw_payload_str

    from services import branding_service

    brand = branding_service.get_effective_brand_name()
    short_brand = branding_service.get_effective_short_brand_name()
    server_name = data.get("server_name") or f"Server #{data.get('server_id', '?')}"

    if event_type == EVENT_GUARDIAN_INCIDENT:
        inc_type = data.get("incident_type", "Incident")
        status = data.get("status", "unknown")
        desc = data.get("description", "")

        if status in ("quarantined", "open"):
            color = 15158332  # Red #E74C3C
        elif status in ("recovering", "verifying"):
            color = 15844367  # Yellow #F1C40F
        elif status == "resolved":
            color = 3066993  # Green #2ECC71
        else:
            color = 3447003  # Blue #3498DB

        embed = {
            "username": f"{short_brand} Guardian Engine",
            "embeds": [
                {
                    "title": f"Guardian Alert: {server_name}",
                    "description": f"**Vorfall:** {inc_type}\n**Status:** `{status}`\n\n{desc}".strip(),
                    "color": color,
                    "fields": [
                        {"name": "Server", "value": str(server_name), "inline": True},
                        {"name": "Status", "value": str(status), "inline": True},
                    ],
                    "timestamp": data.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                    "footer": {"text": f"{brand} — Guardian Engine"},
                }
            ],
        }
        return json.dumps(embed, ensure_ascii=False)
    elif event_type == EVENT_STATUS_CHANGE:
        status = data.get("status", "unknown")
        color = 3066993 if status == "running" else 15158332
        embed = {
            "username": brand,
            "embeds": [
                {
                    "title": f"Server-Status: {server_name}",
                    "description": f"Der Status des Servers **{server_name}** hat sich geändert zu: `{status}`",
                    "color": color,
                    "timestamp": data.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                    "footer": {"text": brand},
                }
            ],
        }
        return json.dumps(embed, ensure_ascii=False)
    elif event_type == EVENT_ERROR:
        err = data.get("error", "Unbekannter Fehler")
        embed = {
            "username": brand,
            "embeds": [
                {
                    "title": f"Server-Fehler: {server_name}",
                    "description": f"```{err}```",
                    "color": 15158332,
                    "timestamp": data.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                    "footer": {"text": brand},
                }
            ],
        }
        return json.dumps(embed, ensure_ascii=False)

    embed = {
        "username": brand,
        "embeds": [
            {
                "title": f"Event: {event_type} ({server_name})",
                "description": json.dumps(data, indent=2, ensure_ascii=False)[:1900],
                "color": 3447003,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "footer": {"text": brand},
            }
        ],
    }
    return json.dumps(embed, ensure_ascii=False)



def _serialize_payload(payload: dict[str, Any], event_type: str) -> str:
    """Stellt sicher dass event_type im Body enthalten ist."""
    full = {"event_type": event_type, **payload}
    return json.dumps(full, ensure_ascii=False, separators=(",", ":"))


# ── Retention (UI-Feed) ─────────────────────────────────────────────────────


def enforce_retention(db: Session, server_id: int) -> int:
    """Loescht alte Deliveries dieses Servers nach Anzahl + Alter.

    Wird im selben Request aufgerufen, damit kein Cron noetig ist.
    Liefert die Anzahl geloeschter Rows.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=DELIVERY_RETENTION_DAYS)
    deleted_age = db.execute(
        delete(WebhookDelivery).where(
            WebhookDelivery.server_id == server_id,
            WebhookDelivery.sent_at < cutoff,
        )
    ).rowcount or 0

    keep_rows = db.execute(
        select(WebhookDelivery.id)
        .where(WebhookDelivery.server_id == server_id)
        .order_by(WebhookDelivery.sent_at.desc())
        .limit(DELIVERY_RETENTION_PER_SUB)
    ).fetchall()
    keep_ids = {row[0] for row in keep_rows}

    all_ids = [
        row[0]
        for row in db.execute(
            select(WebhookDelivery.id).where(WebhookDelivery.server_id == server_id)
        ).fetchall()
    ]
    drop_ids = [i for i in all_ids if i not in keep_ids]
    if drop_ids:
        db.execute(
            delete(WebhookDelivery).where(WebhookDelivery.id.in_(drop_ids))
        )
    return deleted_age


# ── Discord-Alarm-Webhooks (Phase 4.4) ─────────────────────────────────────

#: Strenge Host-Allowlist fuer Alarm-Webhooks. Kein anderer Host ist zugelassen.
DISCORD_WEBHOOK_HOSTS = frozenset({"discord.com", "discordapp.com"})
DISCORD_WEBHOOK_PATH_PREFIX = "/api/webhooks/"
DISCORD_WEBHOOK_MAX_URL_LENGTH = 512
DISCORD_WEBHOOK_MAX_ATTEMPTS = 3
DISCORD_WEBHOOK_BACKOFF_SECONDS = (0.0, 1.0, 4.0)
DISCORD_WEBHOOK_MAX_RETRY_AFTER_SECONDS = 30.0

#: Test-Seam fuer Wartezeiten (Tests ersetzen das ohne zu schlafen).
_sleep = asyncio.sleep


class DiscordWebhookValidationError(ValueError):
    """Webhook-URL verletzt Allowlist oder SSRF-Regeln.

    Die Meldung nennt nie die URL und nie den Token.
    """


@dataclass(frozen=True)
class DiscordWebhookResult:
    status: str  # "sent" | "failed"
    response_code: int | None
    attempts: int
    error: str | None = None


def validate_discord_webhook_url(raw_url: str | None) -> str:
    """Prueft Syntax, HTTPS und strenge Discord-Host-Allowlist.

    Liefert die kanonische URL zurueck. Fehlermeldungen enthalten nie die URL.
    """
    url = str(raw_url or "").strip()
    if not url:
        raise DiscordWebhookValidationError("Webhook-URL fehlt")
    if len(url) > DISCORD_WEBHOOK_MAX_URL_LENGTH:
        raise DiscordWebhookValidationError("Webhook-URL ist zu lang")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in url):
        raise DiscordWebhookValidationError("Webhook-URL enthaelt ungueltige Zeichen")
    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise DiscordWebhookValidationError("Discord-Webhook muss HTTPS nutzen")
    if parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or ""):
        raise DiscordWebhookValidationError("Webhook-URL darf keine Zugangsdaten enthalten")
    host = (parsed.hostname or "").lower()
    if host not in DISCORD_WEBHOOK_HOSTS:
        raise DiscordWebhookValidationError("Webhook-Host ist nicht zugelassen")
    if parsed.query or parsed.fragment:
        raise DiscordWebhookValidationError("Webhook-URL darf keine Query oder Fragmente enthalten")
    if "%" in (parsed.netloc or ""):
        raise DiscordWebhookValidationError("Webhook-URL enthaelt unzulaessige Zone-IDs")
    try:
        port = parsed.port
    except ValueError as exc:
        raise DiscordWebhookValidationError("Ungueltiger Port in Webhook-URL") from exc
    if port not in (None, 443):
        raise DiscordWebhookValidationError("Webhook-URL nutzt einen unzulaessigen Port")
    path = parsed.path or ""
    if path.endswith("/"):
        path = path[:-1]
    if not path.startswith(DISCORD_WEBHOOK_PATH_PREFIX):
        raise DiscordWebhookValidationError("Webhook-Pfad ist nicht zugelassen")
    parts = path[len(DISCORD_WEBHOOK_PATH_PREFIX):].split("/")
    if len(parts) != 2:
        raise DiscordWebhookValidationError("Webhook-Pfad ist unvollstaendig")
    webhook_id, token = parts
    if not re.fullmatch(r"\d{5,32}", webhook_id):
        raise DiscordWebhookValidationError("Webhook-Kennung ist ungueltig")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{10,255}", token):
        raise DiscordWebhookValidationError("Webhook-Token ist ungueltig")
    return f"https://{host}{DISCORD_WEBHOOK_PATH_PREFIX}{webhook_id}/{token}"


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    from services.ai_custom_ssrf import (
        _PRIVATE_ALLOWABLE_NETS,
        _UNCONDITIONAL_BLOCKED_NETS,
        _unwrap_ip,
    )

    if isinstance(ip, ipaddress.IPv6Address) and (
        ip.sixtofour is not None or ip.teredo is not None
    ):
        return False
    unwrapped = _unwrap_ip(ip)
    if (
        unwrapped.is_private
        or unwrapped.is_loopback
        or unwrapped.is_link_local
        or unwrapped.is_multicast
        or unwrapped.is_unspecified
        or unwrapped.is_reserved
    ):
        return False
    if any(unwrapped in net for net in _UNCONDITIONAL_BLOCKED_NETS):
        return False
    if any(unwrapped in net for net in _PRIVATE_ALLOWABLE_NETS):
        return False
    return bool(unwrapped.is_global)


def resolve_discord_webhook_target(webhook_url: str) -> tuple[str, str]:
    """Loest den Allowlist-Host auf und prueft **jede** IP gegen SSRF-Regeln.

    Rueckgabe: ``(pinned_ip, host)``. Ein privates/loopback-Ziel wird auch
    fuer einen erlaubten Hostnamen abgelehnt (DNS-Rebinding-Schutz).
    """
    canonical = validate_discord_webhook_url(webhook_url)
    host = urlsplit(canonical).hostname or ""
    try:
        infos = socket.getaddrinfo(
            host, 443, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
        )
    except OSError as exc:
        raise DiscordWebhookValidationError("Webhook-Host konnte nicht aufgeloest werden") from exc
    resolved: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    seen: set[str] = set()
    for _family, _socktype, _proto, _canonname, sockaddr in infos:
        raw_ip = str(sockaddr[0]).split("%", 1)[0]
        if raw_ip in seen:
            continue
        seen.add(raw_ip)
        try:
            resolved.append(ipaddress.ip_address(raw_ip))
        except ValueError as exc:
            raise DiscordWebhookValidationError("Webhook-Host lieferte ungueltige Adresse") from exc
    if not resolved:
        raise DiscordWebhookValidationError("Webhook-Host lieferte keine Adresse")
    for ip in resolved:
        if not _is_public_ip(ip):
            raise DiscordWebhookValidationError("Webhook-Ziel zeigt auf ein nicht oeffentliches Netz")
    return str(resolved[0]), host


async def _post_discord_webhook_once(
    webhook_url: str,
    payload: dict[str, Any],
    *,
    pinned_ip: str,
    host: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> httpx.Response:
    from services.ai_custom_ssrf import PinnedAsyncTransport

    transport = PinnedAsyncTransport(
        pinned_ip=pinned_ip, original_host=host, port=443, is_https=True
    )
    async with httpx.AsyncClient(
        transport=transport, timeout=timeout, follow_redirects=False, trust_env=False
    ) as client:
        return await client.post(
            webhook_url,
            content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "MSM-Alert-Webhook/1.0",
            },
        )


def _discord_retry_after_seconds(resp: Any) -> float | None:
    try:
        body = resp.json()
        if isinstance(body, dict) and body.get("retry_after") is not None:
            value = float(body["retry_after"])
            return max(0.0, min(value, DISCORD_WEBHOOK_MAX_RETRY_AFTER_SECONDS))
    except Exception:
        pass
    try:
        header = (getattr(resp, "headers", None) or {}).get("Retry-After")
        if header is not None:
            value = float(header)
            return max(0.0, min(value, DISCORD_WEBHOOK_MAX_RETRY_AFTER_SECONDS))
    except Exception:
        pass
    return None


async def deliver_discord_webhook(
    webhook_url: str,
    payload: dict[str, Any],
    *,
    max_attempts: int = DISCORD_WEBHOOK_MAX_ATTEMPTS,
) -> DiscordWebhookResult:
    """Sendet einen Discord-Embed mit Retries/Backoff bei 429 und 5xx.

    429 beachtet ``retry_after`` (JSON oder ``Retry-After``-Header, gedeckelt).
    Andere 4xx sind endgueltig. Es wird nie die URL geloggt oder zurueckgegeben.
    """
    canonical = validate_discord_webhook_url(webhook_url)
    pinned_ip, host = resolve_discord_webhook_target(canonical)
    attempts_limit = max(1, min(int(max_attempts), DISCORD_WEBHOOK_MAX_ATTEMPTS))
    last_code: int | None = None
    last_error: str | None = None
    next_delay: float | None = None
    attempts = 0
    for attempt_index in range(attempts_limit):
        if attempt_index > 0:
            if next_delay is not None:
                delay = next_delay
            else:
                delay = DISCORD_WEBHOOK_BACKOFF_SECONDS[
                    min(attempt_index, len(DISCORD_WEBHOOK_BACKOFF_SECONDS) - 1)
                ]
            if delay > 0:
                await _sleep(delay)
        attempts = attempt_index + 1
        next_delay = None
        try:
            resp = await _post_discord_webhook_once(
                canonical, payload, pinned_ip=pinned_ip, host=host
            )
        except Exception as exc:  # Netzfehler: Typname reicht, keine URL
            last_code = None
            last_error = type(exc).__name__
            continue
        code = int(resp.status_code)
        last_code = code
        if 200 <= code < 300:
            return DiscordWebhookResult(
                status="sent", response_code=code, attempts=attempts, error=None
            )
        if code == 429:
            last_error = "HTTP 429"
            retry_after = _discord_retry_after_seconds(resp)
            if retry_after is not None:
                next_delay = retry_after
            continue
        if 400 <= code < 500:
            return DiscordWebhookResult(
                status="failed", response_code=code, attempts=attempts, error=f"HTTP {code}"
            )
        last_error = f"HTTP {code}"
    return DiscordWebhookResult(
        status="failed",
        response_code=last_code,
        attempts=attempts,
        error=last_error or "Unknown failure",
    )


# ── Test-Resetter (fuer Tests) ──────────────────────────────────────────────


def reset_secret_store_for_tests() -> None:
    """Loescht den In-Memory Secret-Store (nur fuer Tests)."""
    from services.outbound_webhook_secret_store import reset_for_tests
    reset_for_tests()
