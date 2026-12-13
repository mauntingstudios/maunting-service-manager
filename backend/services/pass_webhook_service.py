"""Signierte Outbound-Webhooks fuer Pass-Ereignisse (SSRF-geschuetzt, DIS-Secrets)."""

from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import httpx
from sqlalchemy import or_
from sqlalchemy.orm import Session

from models import (
    PASS_WEBHOOK_EVENTS,
    PASS_WEBHOOK_TEST_EVENT,
    Pass,
    PassWebhookDelivery,
    PassWebhookEndpoint,
)
from models.hoster import hash_token
from services._pass_errors import (
    PassNotFoundError,
    PassServiceError,
    PassValidationError,
)
from services.dis_client import DisClient, DisDecryptionError, DisSidecarError
from services.hoster_integration_service import (
    HosterConfigurationError,
    _hint,
    validate_webhook_url,
)
from services.hoster_webhook_service import (
    EVENT_HEADER,
    MAX_ATTEMPTS,
    RETRY_BACKOFF_SECONDS,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    _assert_public_webhook_target,
    sign_payload,
)

logger = logging.getLogger(__name__)

DELIVERY_ID_HEADER = "X-MSM-Delivery-Id"
MAX_WEBHOOK_URL_LENGTH = 500
MAX_PAYLOAD_BYTES = 64 * 1024
_FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "revealed_code",
        "code_encrypted",
        "raw_code",
        "secret",
        "secret_encrypted",
        "plaintext_code",
    }
)
_UNSET = object()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def webhook_secret_aad(endpoint_id: int) -> str:
    """Kontextgebundene AAD fuer das HMAC-Secret eines Webhook-Endpunkts."""
    return f"msm:pass:webhook:{endpoint_id}:secret"


def _validate_and_normalize_url(raw_url: str) -> str:
    try:
        canonical = validate_webhook_url(raw_url)
    except HosterConfigurationError as exc:
        raise PassValidationError(str(exc)) from exc
    if not canonical:
        raise PassValidationError("Webhook-URL darf nicht leer sein")
    if len(canonical) > MAX_WEBHOOK_URL_LENGTH:
        raise PassValidationError(
            f"Webhook-URL darf maximal {MAX_WEBHOOK_URL_LENGTH} Zeichen lang sein"
        )
    return canonical


def _validate_events(events: list[str]) -> list[str]:
    allowed = set(PASS_WEBHOOK_EVENTS)
    normalized: list[str] = []
    seen: set[str] = set()
    for ev in events:
        cleaned = str(ev).strip()
        if cleaned not in allowed:
            raise PassValidationError(f"Ungültiges Webhook-Ereignis: {cleaned}")
        if cleaned not in seen:
            seen.add(cleaned)
            normalized.append(cleaned)
    if not normalized:
        raise PassValidationError("Mindestens ein Webhook-Ereignis ist erforderlich")
    return normalized


def _validate_pass_filter(db: Session, pass_id: int | None) -> Pass | None:
    if pass_id is None:
        return None
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassValidationError("Ausgewählter Pass existiert nicht")
    return pass_row


def _serialize_endpoint(
    endpoint: PassWebhookEndpoint,
    *,
    pass_titles: dict[int, str] | None = None,
) -> dict[str, Any]:
    title = None
    if endpoint.pass_id is not None and pass_titles is not None:
        title = pass_titles.get(endpoint.pass_id)
    return {
        "id": endpoint.id,
        "name": endpoint.name,
        "url": endpoint.url,
        "secret_hint": endpoint.secret_hint,
        "events": list(endpoint.events or []),
        "pass_id": endpoint.pass_id,
        "pass_title": title,
        "active": bool(endpoint.active),
        "created_at": endpoint.created_at,
        "updated_at": endpoint.updated_at,
    }


def _serialize_delivery(delivery: PassWebhookDelivery) -> dict[str, Any]:
    return {
        "id": delivery.id,
        "endpoint_id": delivery.endpoint_id,
        "event_type": delivery.event_type,
        "payload_hash": delivery.payload_hash,
        "status": delivery.status,
        "attempt": int(delivery.attempt),
        "next_attempt_at": delivery.next_attempt_at,
        "last_http_status": delivery.last_http_status,
        "last_error": delivery.last_error,
        "correlation_id": delivery.correlation_id,
        "created_at": delivery.created_at,
        "delivered_at": delivery.delivered_at,
    }


def list_webhook_endpoints(db: Session) -> list[dict[str, Any]]:
    endpoints = (
        db.query(PassWebhookEndpoint).order_by(PassWebhookEndpoint.id.desc()).all()
    )
    pass_ids = {ep.pass_id for ep in endpoints if ep.pass_id is not None}
    pass_titles: dict[int, str] = {}
    if pass_ids:
        pass_titles = {
            row.id: row.title
            for row in db.query(Pass).filter(Pass.id.in_(list(pass_ids))).all()
        }
    return [_serialize_endpoint(ep, pass_titles=pass_titles) for ep in endpoints]


def create_webhook_endpoint(
    db: Session,
    *,
    name: str,
    url: str,
    events: list[str],
    pass_id: int | None = None,
    active: bool = True,
) -> dict[str, Any]:
    cleaned_name = name.strip()
    if not cleaned_name:
        raise PassValidationError("Webhook-Name darf nicht leer sein")
    canonical_url = _validate_and_normalize_url(url)
    normalized_events = _validate_events(events)
    pass_row = _validate_pass_filter(db, pass_id)

    secret = f"whsec_{secrets.token_urlsafe(32)}"
    endpoint = PassWebhookEndpoint(
        name=cleaned_name,
        url=canonical_url,
        secret_encrypted="pending",
        secret_hint=_hint(secret),
        events=normalized_events,
        pass_id=pass_id,
        active=bool(active),
    )
    try:
        db.add(endpoint)
        db.flush()
        endpoint.secret_encrypted = DisClient.encrypt(
            secret, aad=webhook_secret_aad(endpoint.id)
        )
        db.commit()
    except DisSidecarError as exc:
        db.rollback()
        err = PassServiceError("Webhook-Verschlüsselung ist derzeit nicht verfügbar")
        err.status_code = 503
        err.code = "webhook_encryption_unavailable"
        raise err from exc

    db.refresh(endpoint)
    pass_titles = {pass_row.id: pass_row.title} if pass_row is not None else {}
    return {
        **_serialize_endpoint(endpoint, pass_titles=pass_titles),
        "secret": secret,
    }


def update_webhook_endpoint(
    db: Session,
    *,
    endpoint_id: int,
    name: Any = _UNSET,
    url: Any = _UNSET,
    events: Any = _UNSET,
    pass_id: Any = _UNSET,
    active: Any = _UNSET,
) -> dict[str, Any]:
    endpoint = (
        db.query(PassWebhookEndpoint)
        .filter(PassWebhookEndpoint.id == endpoint_id)
        .first()
    )
    if endpoint is None:
        raise PassNotFoundError("Webhook-Endpunkt nicht gefunden")

    if name is not _UNSET and name is not None:
        cleaned = str(name).strip()
        if not cleaned:
            raise PassValidationError("Webhook-Name darf nicht leer sein")
        endpoint.name = cleaned
    if url is not _UNSET and url is not None:
        endpoint.url = _validate_and_normalize_url(str(url))
    if events is not _UNSET and events is not None:
        endpoint.events = _validate_events(list(events))
    if pass_id is not _UNSET:
        _validate_pass_filter(db, pass_id)
        endpoint.pass_id = pass_id
    if active is not _UNSET and active is not None:
        endpoint.active = bool(active)

    db.commit()
    db.refresh(endpoint)
    pass_titles: dict[int, str] = {}
    if endpoint.pass_id is not None:
        pass_row = db.query(Pass).filter(Pass.id == endpoint.pass_id).first()
        if pass_row is not None:
            pass_titles[pass_row.id] = pass_row.title
    return _serialize_endpoint(endpoint, pass_titles=pass_titles)


def rotate_webhook_secret(db: Session, *, endpoint_id: int) -> dict[str, Any]:
    endpoint = (
        db.query(PassWebhookEndpoint)
        .filter(PassWebhookEndpoint.id == endpoint_id)
        .first()
    )
    if endpoint is None:
        raise PassNotFoundError("Webhook-Endpunkt nicht gefunden")
    secret = f"whsec_{secrets.token_urlsafe(32)}"
    try:
        endpoint.secret_encrypted = DisClient.encrypt(
            secret, aad=webhook_secret_aad(endpoint.id)
        )
    except DisSidecarError as exc:
        err = PassServiceError("Webhook-Verschlüsselung ist derzeit nicht verfügbar")
        err.status_code = 503
        err.code = "webhook_encryption_unavailable"
        raise err from exc
    endpoint.secret_hint = _hint(secret)
    db.commit()
    return {
        "endpoint_id": endpoint.id,
        "secret_hint": endpoint.secret_hint,
        "secret": secret,
    }


def delete_webhook_endpoint(db: Session, *, endpoint_id: int) -> None:
    endpoint = (
        db.query(PassWebhookEndpoint)
        .filter(PassWebhookEndpoint.id == endpoint_id)
        .first()
    )
    if endpoint is None:
        raise PassNotFoundError("Webhook-Endpunkt nicht gefunden")
    db.delete(endpoint)
    db.commit()


def list_webhook_deliveries(
    db: Session,
    *,
    endpoint_id: int,
    limit: int = 50,
) -> list[dict[str, Any]]:
    exists = (
        db.query(PassWebhookEndpoint.id)
        .filter(PassWebhookEndpoint.id == endpoint_id)
        .first()
        is not None
    )
    if not exists:
        raise PassNotFoundError("Webhook-Endpunkt nicht gefunden")
    safe_limit = max(1, min(int(limit), 100))
    rows = (
        db.query(PassWebhookDelivery)
        .filter(PassWebhookDelivery.endpoint_id == endpoint_id)
        .order_by(PassWebhookDelivery.id.desc())
        .limit(safe_limit)
        .all()
    )
    return [_serialize_delivery(row) for row in rows]


def _sanitize_payload(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(k): _sanitize_payload(v)
            for k, v in value.items()
            if str(k) not in _FORBIDDEN_PAYLOAD_KEYS
        }
    if isinstance(value, list):
        return [_sanitize_payload(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _serialize_event_payload(
    *,
    event_type: str,
    payload: dict[str, Any],
    now: datetime,
) -> str:
    body_obj = {
        "event": event_type,
        "timestamp": now.isoformat(),
        "data": _sanitize_payload(payload),
    }
    encoded = json.dumps(body_obj, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) <= MAX_PAYLOAD_BYTES:
        return encoded
    # Notfall-Kuerzung, falls ein Label/Freitext ungewöhnlich gross waere.
    slim = {
        "event": event_type,
        "timestamp": now.isoformat(),
        "data": {
            "pass_id": payload.get("pass_id"),
            "user_id": payload.get("user_id"),
            "truncated": True,
        },
    }
    return json.dumps(slim, ensure_ascii=False, separators=(",", ":"))


def enqueue_pass_event(
    db: Session,
    *,
    event_type: str,
    pass_id: int | None,
    payload: dict[str, Any],
    commit: bool = True,
) -> int:
    """Reiht Pass-Webhook-Zustellungen best-effort ein (darf Aufrufer nie abbrechen)."""
    if event_type not in PASS_WEBHOOK_EVENTS:
        return 0
    try:
        q = db.query(PassWebhookEndpoint).filter(PassWebhookEndpoint.active.is_(True))
        if pass_id is not None:
            q = q.filter(
                or_(
                    PassWebhookEndpoint.pass_id.is_(None),
                    PassWebhookEndpoint.pass_id == pass_id,
                )
            )
        else:
            q = q.filter(PassWebhookEndpoint.pass_id.is_(None))
        matching = [
            ep for ep in q.all() if event_type in list(ep.events or [])
        ]
        if not matching:
            return 0

        now = _now()
        body = _serialize_event_payload(event_type=event_type, payload=payload, now=now)
        body_hash = hash_token(body)
        deliveries = [
            PassWebhookDelivery(
                endpoint_id=ep.id,
                event_type=event_type,
                payload=body,
                payload_hash=body_hash,
                status="pending",
                attempt=0,
                next_attempt_at=now,
                correlation_id=str(uuid4()),
            )
            for ep in matching
        ]
        db.add_all(deliveries)
        if commit:
            db.commit()
        else:
            db.flush()
        return len(deliveries)
    except Exception:
        logger.warning(
            "Pass-Webhook-Einreihung fuer %s fehlgeschlagen", event_type, exc_info=True
        )
        if commit:
            try:
                db.rollback()
            except Exception:
                pass
        return 0


def _schedule_retry(delivery: PassWebhookDelivery) -> None:
    if delivery.attempt >= MAX_ATTEMPTS:
        delivery.status = "failed"
        delivery.next_attempt_at = None
        return
    backoff_idx = max(0, min(delivery.attempt - 1, len(RETRY_BACKOFF_SECONDS) - 1))
    delay = RETRY_BACKOFF_SECONDS[backoff_idx]
    delivery.status = "pending"
    delivery.next_attempt_at = _now() + timedelta(seconds=delay)


def _attempt_delivery(
    db: Session,
    delivery: PassWebhookDelivery,
    endpoint: PassWebhookEndpoint | None,
    *,
    ignore_inactive: bool = False,
) -> bool:
    """Fuehrt genau einen Zustellversuch aus. Rueckgabe False bei endgueltigem Block ohne HTTP."""
    if endpoint is None or (not ignore_inactive and not endpoint.active) or not endpoint.url:
        delivery.status = "failed"
        delivery.last_error = "endpoint_unavailable"
        delivery.next_attempt_at = None
        db.commit()
        return False

    try:
        _assert_public_webhook_target(endpoint.url)
    except HosterConfigurationError:
        delivery.status = "failed"
        delivery.last_error = "webhook_target_blocked"
        delivery.next_attempt_at = None
        db.commit()
        return False

    try:
        secret = DisClient.decrypt(
            endpoint.secret_encrypted, aad=webhook_secret_aad(endpoint.id)
        )
    except (DisDecryptionError, DisSidecarError):
        logger.warning(
            "Pass-Webhook-Secret nicht entschluesselbar (endpoint_id=%s)", endpoint.id
        )
        secret = None

    if not secret:
        delivery.status = "failed"
        delivery.last_error = "secret_unavailable"
        delivery.next_attempt_at = None
        db.commit()
        return False

    now = _now()
    delivery.attempt = int(delivery.attempt) + 1
    timestamp = str(int(now.timestamp()))
    headers = {
        "Content-Type": "application/json",
        EVENT_HEADER: delivery.event_type,
        TIMESTAMP_HEADER: timestamp,
        SIGNATURE_HEADER: sign_payload(secret, timestamp, delivery.payload),
        DELIVERY_ID_HEADER: delivery.correlation_id,
        "User-Agent": "MSM-Pass-Webhook/1.0",
    }

    try:
        timeout = httpx.Timeout(connect=3.0, read=5.0, write=5.0, pool=3.0)
        with httpx.Client(follow_redirects=False, timeout=timeout) as client:
            with client.stream(
                "POST",
                endpoint.url,
                content=delivery.payload.encode("utf-8"),
                headers=headers,
            ) as response:
                status_code = response.status_code
    except httpx.HTTPError as exc:
        delivery.last_error = type(exc).__name__[:500]
        delivery.last_http_status = None
        _schedule_retry(delivery)
        db.commit()
        return True

    delivery.last_http_status = status_code
    if 200 <= status_code < 300:
        delivery.status = "delivered"
        delivery.delivered_at = _now()
        delivery.last_error = None
        delivery.next_attempt_at = None
    elif 400 <= status_code < 500:
        delivery.status = "failed"
        delivery.last_error = f"HTTP {status_code}"
        delivery.next_attempt_at = None
    else:
        delivery.last_error = f"HTTP {status_code}"
        _schedule_retry(delivery)
    db.commit()
    return True


def deliver_pending_pass_webhooks(db: Session, *, limit: int = 25) -> int:
    """Stellt faellige Pass-Webhooks zu (vom Scheduler zyklisch aufgerufen)."""
    now = _now()
    due = (
        db.query(PassWebhookDelivery)
        .filter(
            PassWebhookDelivery.status == "pending",
            PassWebhookDelivery.next_attempt_at.isnot(None),
            PassWebhookDelivery.next_attempt_at <= now,
        )
        .order_by(PassWebhookDelivery.id.asc())
        .with_for_update(skip_locked=True)
        .limit(max(1, min(int(limit), 100)))
        .all()
    )
    attempted = 0
    for delivery in due:
        endpoint = (
            db.query(PassWebhookEndpoint)
            .filter(PassWebhookEndpoint.id == delivery.endpoint_id)
            .first()
        )
        if _attempt_delivery(db, delivery, endpoint):
            attempted += 1
    return attempted


def send_test_webhook(db: Session, *, endpoint_id: int) -> dict[str, Any]:
    """Sendet sofort einen signierten Test-Webhook (`pass.test`) an den Endpunkt."""
    endpoint = (
        db.query(PassWebhookEndpoint)
        .filter(PassWebhookEndpoint.id == endpoint_id)
        .first()
    )
    if endpoint is None:
        raise PassNotFoundError("Webhook-Endpunkt nicht gefunden")

    now = _now()
    body = _serialize_event_payload(
        event_type=PASS_WEBHOOK_TEST_EVENT,
        payload={
            "endpoint_id": endpoint.id,
            "endpoint_name": endpoint.name,
            "pass_id": endpoint.pass_id,
            "test": True,
        },
        now=now,
    )
    delivery = PassWebhookDelivery(
        endpoint_id=endpoint.id,
        event_type=PASS_WEBHOOK_TEST_EVENT,
        payload=body,
        payload_hash=hash_token(body),
        status="pending",
        attempt=0,
        next_attempt_at=now,
        correlation_id=str(uuid4()),
    )
    db.add(delivery)
    db.commit()
    db.refresh(delivery)

    _attempt_delivery(db, delivery, endpoint, ignore_inactive=True)
    db.refresh(delivery)
    return _serialize_delivery(delivery)
