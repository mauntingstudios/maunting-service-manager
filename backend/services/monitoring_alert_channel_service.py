"""Alarmkanaele (Phase 4.4): Anlegen, Aendern, Loeschen und Validierung.

E-Mail-Kanaele:

* Betreiber (``scope="operator"``): beliebige gueltige Verteileradresse.
* Kunde (``scope="customer"``): ausschliesslich die eigene **verifizierte**
  Kontoadresse.

Discord-Webhook-Kanaele:

* strenge Host-Allowlist und URL-Struktur ueber
  ``outbound_webhook_service.validate_discord_webhook_url``.
* nur freigegeben, wenn Stufe/Rolle ``monitoring_discord_alerts_enabled``
  erlaubt (``monitoring_quota_service``).
* die URL wird ausschliesslich verschluesselt ueber ``DisClient`` gespeichert
  (``MonitoringAlertChannel.webhook_url``/``ALERT_WEBHOOK_URL_AAD``) und nie
  in Antworten, Audit oder Logs zurueckgegeben.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from models import MonitoringAlertChannel, MonitoringAlertDelivery, User
from services import monitoring_quota_service
from services.outbound_webhook_service import (
    DiscordWebhookValidationError,
    validate_discord_webhook_url,
)

_UNSET: Any = object()
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CHANNEL_TYPES = ("email", "discord_webhook")
_SCOPES = ("customer", "operator")


class AlertChannelError(Exception):
    """Fachlicher Kanal-Fehler (ohne sensible Werte wie Webhook-URLs)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _clean_label(value: str | None) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    if len(text) > 120:
        raise AlertChannelError("Bezeichnung ist zu lang", 400)
    return text or None


def _normalize_email(value: str | None) -> str:
    address = str(value or "").strip().lower()
    if not address or len(address) > 254 or not _EMAIL_RE.fullmatch(address):
        raise AlertChannelError("Ungültige E-Mail-Adresse", 400)
    return address


def _owner_for_quota(
    db: Session, scope: str, actor: User | None, owner_user_id: int | None
) -> User | None:
    if scope == "customer":
        if owner_user_id is not None:
            return db.get(User, owner_user_id)
        return actor
    owner = (
        db.query(User)
        .filter(User.is_owner.is_(True), User.is_active.is_(True))
        .order_by(User.id.asc())
        .first()
    )
    return owner or actor


def discord_alerts_allowed(
    db: Session,
    *,
    scope: str,
    actor: User | None,
    owner_user_id: int | None = None,
) -> bool:
    user = _owner_for_quota(db, scope, actor, owner_user_id)
    if scope == "operator" and user is None:
        return True
    if user is None:
        return False
    return bool(
        monitoring_quota_service.resolve(db, user).monitoring_discord_alerts_enabled
    )


def _validate_customer_email(user: User | None, address: str) -> str:
    if user is None:
        raise AlertChannelError("Keine Berechtigung", 403)
    if not bool(user.email_verified):
        raise AlertChannelError(
            "Bitte bestätige zuerst deine E-Mail-Adresse, bevor du E-Mail-Alarme einrichtest.",
            403,
        )
    try:
        own = (user.email or "").strip().lower()
    except Exception:
        own = ""
    if not own:
        raise AlertChannelError("Für dieses Konto ist keine E-Mail-Adresse hinterlegt.", 403)
    if address != own:
        raise AlertChannelError(
            "Kunden-Alarme können nur an die verifizierte E-Mail-Adresse des Kontos gesendet werden.",
            403,
        )
    return address


def create_channel(
    db: Session,
    *,
    user: User | None,
    scope: str,
    channel_type: str,
    label: str | None = None,
    email_address: str | None = None,
    webhook_url: str | None = None,
    enabled: bool = True,
) -> MonitoringAlertChannel:
    if scope not in _SCOPES:
        raise AlertChannelError("Unbekannter Geltungsbereich", 400)
    if channel_type not in _CHANNEL_TYPES:
        raise AlertChannelError("Unbekannter Kanaltyp", 400)
    if scope == "customer" and user is None:
        raise AlertChannelError("Keine Berechtigung", 403)
    owner_user_id = user.id if scope == "customer" and user is not None else None
    channel = MonitoringAlertChannel(
        scope=scope,
        owner_user_id=owner_user_id,
        channel_type=channel_type,
        label=_clean_label(label),
        enabled=bool(enabled),
    )
    if channel_type == "email":
        address = _normalize_email(email_address)
        if scope == "customer":
            address = _validate_customer_email(user, address)
        channel.email_address = address
    else:
        if not discord_alerts_allowed(
            db, scope=scope, actor=user, owner_user_id=owner_user_id
        ):
            raise AlertChannelError(
                "Discord-Alarme sind in deiner Stufe/Rolle nicht freigeschaltet.", 403
            )
        try:
            canonical = validate_discord_webhook_url(webhook_url)
        except DiscordWebhookValidationError as exc:
            raise AlertChannelError(str(exc), 400) from None
        channel.webhook_url = canonical
    db.add(channel)
    db.flush()
    return channel


def update_channel(
    db: Session,
    channel: MonitoringAlertChannel,
    *,
    actor: User | None,
    label: Any = _UNSET,
    email_address: Any = _UNSET,
    webhook_url: Any = _UNSET,
    enabled: Any = _UNSET,
) -> MonitoringAlertChannel:
    if label is not _UNSET:
        channel.label = _clean_label(label if label is None else str(label))
    if enabled is not _UNSET and enabled is not None:
        channel.enabled = bool(enabled)
    if channel.channel_type == "email":
        if webhook_url is not _UNSET:
            raise AlertChannelError("Ein E-Mail-Kanal hat keine Webhook-URL", 400)
        if email_address is not _UNSET and email_address is not None:
            address = _normalize_email(str(email_address))
            if channel.scope == "customer":
                owner = db.get(User, channel.owner_user_id) if channel.owner_user_id else None
                address = _validate_customer_email(owner, address)
            channel.email_address = address
    elif channel.channel_type == "discord_webhook":
        if email_address is not _UNSET and email_address is not None:
            raise AlertChannelError("Ein Discord-Kanal hat keine E-Mail-Adresse", 400)
        if webhook_url is not _UNSET and webhook_url is not None:
            if not discord_alerts_allowed(
                db,
                scope=channel.scope,
                actor=actor,
                owner_user_id=channel.owner_user_id,
            ):
                raise AlertChannelError(
                    "Discord-Alarme sind in deiner Stufe/Rolle nicht freigeschaltet.", 403
                )
            try:
                canonical = validate_discord_webhook_url(str(webhook_url))
            except DiscordWebhookValidationError as exc:
                raise AlertChannelError(str(exc), 400) from None
            channel.webhook_url = canonical
    db.flush()
    return channel


def delete_channel(db: Session, channel: MonitoringAlertChannel) -> None:
    db.delete(channel)
    db.flush()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def channel_to_dict(channel: MonitoringAlertChannel) -> dict[str, Any]:
    """Oeffentliche Darstellung eines Kanals — nie die Webhook-URL."""
    return {
        "id": channel.id,
        "scope": channel.scope,
        "channel_type": channel.channel_type,
        "label": channel.label,
        "email_address": channel.email_address,
        "enabled": bool(channel.enabled),
        "webhook_configured": bool(channel.webhook_url_encrypted),
        "last_tested_at": _iso(channel.last_tested_at),
        "created_at": _iso(channel.created_at),
        "updated_at": _iso(channel.updated_at),
    }


def delivery_to_dict(delivery: MonitoringAlertDelivery) -> dict[str, Any]:
    return {
        "id": delivery.id,
        "channel_id": delivery.channel_id,
        "channel_type": delivery.channel_type,
        "scope": delivery.scope,
        "event_type": delivery.event_type,
        "subject": delivery.subject,
        "status": delivery.status,
        "attempt": delivery.attempt,
        "response_code": delivery.response_code,
        "error": delivery.error,
        "target_id": delivery.target_id,
        "maintenance_window_id": delivery.maintenance_window_id,
        "status_incident_id": delivery.status_incident_id,
        "created_at": _iso(delivery.created_at),
        "sent_at": _iso(delivery.sent_at),
    }
