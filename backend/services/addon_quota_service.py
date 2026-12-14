"""Aktive Shop-Add-ons eines Kontos und seiner Server, an genau einer Stelle.

Die beiden Rechner (`ai_quota_service`, `storage_quota_service`) fragen hier
nach den gekauften Zusatzmengen. Sonst liest niemand Shop-Add-ons fuer ein
Kontingent; damit gibt es nur einen Weg von der Bestellung zur Menge.

Hier stehen **Rohmengen**, keine Politik: ob ein Add-on gilt und wie es sich
mit Pass und Rolle verbindet, entscheidet allein der jeweilige Rechner.

Add-ons gelten pro Server, wo sie servergebunden sind, und kontoweit, wo sie
das Konto betreffen (Maik, 14.12.2026). ``ShopEntitlement.server_id`` traegt
diese Bindung; Add-ons ohne Serverbindung wirken kontoweit.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from models import ShopAddon, ShopEntitlement


@dataclass(frozen=True)
class AddonRow:
    """Ein aktives Add-on-Abo als Rohmenge."""

    entitlement_id: int
    category: str
    scope: str | None
    role_id: int | None
    server_id: int | None
    #: KI-Tokens, getrennt nach Zeitraum. Nie umgerechnet.
    extra_ai_tokens_day: int
    extra_ai_tokens_month: int
    extra_slots: int
    extra_backups: int
    extra_storage_mb: int
    extra_vault_mb: int


def _rows(
    db: Session,
    *,
    user_id: int | None = None,
    server_id: int | None = None,
) -> list[AddonRow]:
    """Aktive Add-on-Freischaltungen, wahlweise je Konto oder je Server.

    Nur ``kind="addon"`` zaehlt. Eine Add-on-Freischaltung ohne passende
    ``shop_addons``-Zeile (geloeschtes Add-on) traegt keine Menge und faellt
    darum aus der Liste; die Freischaltung selbst bleibt unberuehrt.
    """
    query = (
        db.query(ShopEntitlement, ShopAddon)
        .join(ShopAddon, ShopAddon.id == ShopEntitlement.addon_id)
        .filter(
            ShopEntitlement.kind == "addon",
            ShopEntitlement.status == "active",
        )
    )
    if user_id is not None:
        query = query.filter(ShopEntitlement.user_id == user_id)
    if server_id is not None:
        query = query.filter(ShopEntitlement.server_id == server_id)
    return [
        AddonRow(
            entitlement_id=int(entitlement.id),
            category=str(addon.category),
            scope=addon.scope,
            role_id=(
                int(entitlement.role_id)
                if entitlement.role_id is not None
                else (int(addon.role_id) if addon.role_id is not None else None)
            ),
            server_id=(
                int(entitlement.server_id) if entitlement.server_id is not None else None
            ),
            extra_ai_tokens_day=(
                max(0, int(addon.extra_ai_tokens or 0))
                if addon.ai_period == "day"
                else 0
            ),
            extra_ai_tokens_month=(
                max(0, int(addon.extra_ai_tokens or 0))
                if addon.ai_period != "day"
                else 0
            ),
            extra_slots=max(0, int(addon.extra_slots or 0)),
            extra_backups=max(0, int(addon.extra_backups or 0)),
            extra_storage_mb=max(0, int(addon.extra_storage_mb or 0)),
            extra_vault_mb=max(0, int(addon.extra_vault_mb or 0)),
        )
        for entitlement, addon in query.order_by(ShopEntitlement.id.asc()).all()
    ]


def account_rows(db: Session, user_id: int) -> list[AddonRow]:
    """Alle aktiven Add-ons eines Kontos."""
    return _rows(db, user_id=user_id)


def server_rows(db: Session, server_id: int) -> list[AddonRow]:
    """Alle aktiven Add-ons, die an genau diesen Server gebunden sind."""
    return _rows(db, server_id=server_id)


def role_ids(rows: list[AddonRow]) -> list[int]:
    """Die Rollen, die diese Add-ons vergeben."""
    return sorted({row.role_id for row in rows if row.role_id is not None})
