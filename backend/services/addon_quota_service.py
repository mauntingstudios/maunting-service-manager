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


#: Alle Felder, die eine Zusatzmenge tragen.
MENGEN_FELDER: tuple[str, ...] = (
    "extra_slots",
    "extra_storage_mb",
    "extra_backups",
    "extra_ai_tokens",
    "extra_vault_mb",
    "extra_monitored_servers",
    "extra_monitoring_endpoints",
)

#: Welche Mengenfelder zu welcher Add-on-Art gehoeren. Alte `storage`-Zeilen
#: trugen Tresor und Platte gemischt und behalten beide Felder.
_KATEGORIE_MENGEN: dict[str, frozenset[str]] = {
    "ai_quota": frozenset({"extra_ai_tokens"}),
    "slots": frozenset({"extra_slots"}),
    "backups": frozenset({"extra_backups"}),
    "disk": frozenset({"extra_storage_mb"}),
    "vault": frozenset({"extra_vault_mb"}),
    "storage": frozenset({"extra_storage_mb", "extra_vault_mb"}),
    "monitoring": frozenset({"extra_monitored_servers", "extra_monitoring_endpoints"}),
    "role": frozenset(),
}


def mengen_fuer_kategorie(category: str | None) -> frozenset[str]:
    """Die Mengenfelder, die zu dieser Add-on-Art gehoeren."""
    return _KATEGORIE_MENGEN.get(str(category or ""), frozenset())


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
    extra_monitored_servers: int = 0
    extra_monitoring_endpoints: int = 0


def zaehlt(entitlement: ShopEntitlement, *, server_pausiert: bool = False) -> bool:
    """Die eine Regel, welche Add-on-Zeile ein Kontingent gibt.

    Aktiv, nicht pausiert, und nicht waehrend einer Serverpause. Alle Rechner
    (KI, Tresor, Platte, Backups) fragen hier, damit die Regel nur einmal steht.
    """
    return (
        entitlement.kind == "addon"
        and entitlement.status == "active"
        and getattr(entitlement, "paused_at", None) is None
        and not server_pausiert
    )


def server_pausiert(db: Session, server_id: int) -> bool:
    """Ein pausierter Server zaehlt seine Extras nicht als gebucht.

    Die Pause setzt ``paused_at`` am Server-Vertrag; der Status bleibt dabei
    ``active``. Ohne diese Pruefung bliebe die Platte waehrend der Pause stehen.
    """
    return (
        db.query(ShopEntitlement.id)
        .filter(
            ShopEntitlement.kind == "server",
            ShopEntitlement.server_id == server_id,
            ShopEntitlement.paused_at.isnot(None),
        )
        .first()
        is not None
    )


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
    rows: list[AddonRow] = []
    for entitlement, addon in query.order_by(ShopEntitlement.id.asc()).all():
        erlaubt = mengen_fuer_kategorie(addon.category)
        ai_tokens = (
            max(0, int(addon.extra_ai_tokens or 0))
            if "extra_ai_tokens" in erlaubt
            else 0
        )
        rows.append(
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
                    int(entitlement.server_id)
                    if entitlement.server_id is not None
                    else None
                ),
                extra_ai_tokens_day=ai_tokens if addon.ai_period == "day" else 0,
                extra_ai_tokens_month=ai_tokens if addon.ai_period != "day" else 0,
                extra_slots=(
                    max(0, int(addon.extra_slots or 0))
                    if "extra_slots" in erlaubt
                    else 0
                ),
                extra_backups=(
                    max(0, int(addon.extra_backups or 0))
                    if "extra_backups" in erlaubt
                    else 0
                ),
                extra_storage_mb=(
                    max(0, int(addon.extra_storage_mb or 0))
                    if "extra_storage_mb" in erlaubt
                    else 0
                ),
                extra_vault_mb=(
                    max(0, int(addon.extra_vault_mb or 0))
                    if "extra_vault_mb" in erlaubt
                    else 0
                ),
                extra_monitored_servers=(
                    max(0, int(addon.extra_monitored_servers or 0))
                    if "extra_monitored_servers" in erlaubt
                    else 0
                ),
                extra_monitoring_endpoints=(
                    max(0, int(addon.extra_monitoring_endpoints or 0))
                    if "extra_monitoring_endpoints" in erlaubt
                    else 0
                ),
            )
        )
    return rows


def account_rows(db: Session, user_id: int) -> list[AddonRow]:
    """Alle aktiven **kontoweiten** Add-ons eines Kontos.

    Ein servergebundenes Add-on erhoeht kein Konto-Kontingent: es gilt fuer
    genau seinen Server (Slots, Platte, Backups).
    """
    return [row for row in _rows(db, user_id=user_id) if row.server_id is None]


def server_rows(db: Session, server_id: int) -> list[AddonRow]:
    """Alle aktiven Add-ons, die an genau diesen Server gebunden sind.

    Ein pausierter Server gibt nichts: ``paused_at`` am Server-Vertrag schaltet
    alle servergebundenen Mengen aus, nicht nur die Platte.
    """
    if server_pausiert(db, server_id):
        return []
    return [
        row for row in _rows(db, server_id=server_id) if row.server_id == server_id
    ]
