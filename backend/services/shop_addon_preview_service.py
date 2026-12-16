"""Was ein Kunde nach dem Kauf haette — nur Zahlen, keine Saetze.

Die Werte kommen aus den vorhandenen Rechnern: ``ai_quota_service`` (KI mit
Zeitraum), ``storage_quota_service`` (Tresor kontoweit, Server-Extras je Server)
und ``addon_quota_service``. Hier wird nichts neu gerechnet.

Besitzt der Kunde das Add-on schon, steht in ``current`` bereits alles drin;
dann ist ``after`` gleich ``current``. Sonst zaehlt eine Vorschau die gebuchten
Extras doppelt und zeigt einen Sprung, den es nicht gibt.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from models import Server, ShopAddon, ShopEntitlement, User
from schemas.shop import ShopAddonPreview
from services import (
    addon_quota_service,
    ai_quota_service,
    shop_addon_service,
    storage_quota_service,
    vault_blob_service,
)

#: MB in MB; nur die Platte rechnet in MB.
_MB = 1024
#: MB in Bytes; der Tresor rechnet in Bytes.
_MB_BYTES = 1024 * 1024


def _besitzt_server(db: Session, user: User, server_id: int) -> bool:
    """Nur eigene Server aus dem eigenen Shop-Vertrag."""
    return (
        db.query(ShopEntitlement.id)
        .filter(
            ShopEntitlement.user_id == user.id,
            ShopEntitlement.kind == "server",
            ShopEntitlement.server_id == server_id,
        )
        .first()
        is not None
    )


def _schon_gekauft(
    db: Session, user: User, addon: ShopAddon, server: Server | None
) -> bool:
    """Hat der Kunde dieses Add-on schon aktiv, fuer dieses Ziel?

    Nur dann steckt die Menge schon in ``current``. Eine pausierte Zeile zaehlt
    nicht: nach der Pause ist das Kontingent wieder kleiner.
    """
    query = db.query(ShopEntitlement).filter(
        ShopEntitlement.user_id == user.id,
        ShopEntitlement.kind == "addon",
        ShopEntitlement.addon_id == addon.id,
    )
    if server is not None:
        query = query.filter(ShopEntitlement.server_id == server.id)
    else:
        query = query.filter(ShopEntitlement.server_id.is_(None))
    pausiert = (
        addon_quota_service.server_pausiert(db, server.id)
        if server is not None
        else False
    )
    return any(
        addon_quota_service.zaehlt(ent, server_pausiert=pausiert)
        for ent in query.all()
    )


def _ai(db: Session, user: User, addon: ShopAddon) -> tuple[int, int, bool, str | None]:
    quota = ai_quota_service.resolve(db, user)
    basis = {
        "day": quota.daily_token_limit,
        "week": quota.weekly_token_limit,
    }.get(addon.ai_period, quota.monthly_token_limit)
    if basis is None:
        return 0, 0, True, addon.ai_period
    return basis, basis + (addon.extra_ai_tokens or 0), False, addon.ai_period


def _tresor(
    db: Session, user: User, addon: ShopAddon
) -> tuple[int, int, bool, str | None] | None:
    konto = storage_quota_service.resolve_account(
        db, user, max_vault_bytes=vault_blob_service.MAX_QUOTE
    )
    quellen = getattr(konto, "sources", {}) or {}
    if quellen.get("vault_bytes") == storage_quota_service.ORIGIN_OWNER:
        return 0, 0, True, None
    if not konto.vault_bytes:
        # 0 heisst gesperrt oder unbekannt: dann lieber keine Zeile als ein
        # falsches "unbegrenzt".
        return None
    if konto.vault_bytes >= vault_blob_service.MAX_QUOTE:
        return 0, 0, True, None
    return (
        konto.vault_bytes,
        konto.vault_bytes + (addon.extra_vault_mb or 0) * _MB_BYTES,
        False,
        None,
    )


def _server_platte(
    db: Session, server: Server, addon: ShopAddon
) -> tuple[int, int, bool, str | None]:
    jetzt = int(getattr(server, "disk_limit_gb", 0) or 0) * _MB
    return jetzt, jetzt + (addon.extra_storage_mb or 0), False, None


def _server_backups(
    db: Session, user: User, server: Server, addon: ShopAddon
) -> tuple[int, int, bool, str | None]:
    policy = storage_quota_service.resolve_backup_policy(db, user, server.id)
    if policy.unlimited:
        return 0, 0, True, None
    jetzt = int(policy.max_backups_per_server or 0)
    return jetzt, jetzt + (addon.extra_backups or 0), False, None


def _eine_vorschau(
    db: Session, user: User, addon: ShopAddon, server: Server | None
) -> ShopAddonPreview | None:
    """Zahlen fuer ein Add-on. ``None`` heisst: hier gibt es nichts zu zeigen."""
    kategorie = (addon.category or "").strip().lower()

    if kategorie == "ai_quota":
        jetzt, danach, unbegrenzt, zeitraum = _ai(db, user, addon)
        einheit = "tokens"
        umfang = "account"
    elif kategorie in ("vault", "storage"):
        tresor = _tresor(db, user, addon)
        if tresor is None:
            return None
        jetzt, danach, unbegrenzt, zeitraum = tresor
        einheit = "mb"
        umfang = "account"
    elif kategorie == "disk" and server is not None:
        jetzt, danach, unbegrenzt, zeitraum = _server_platte(db, server, addon)
        einheit = "mb"
        umfang = "server"
    elif kategorie == "backups" and server is not None:
        jetzt, danach, unbegrenzt, zeitraum = _server_backups(db, user, server, addon)
        einheit = "count"
        umfang = "server"
    else:
        # Ohne passenden Rechner oder ohne Server bleibt die Karte wie heute.
        return None

    if not unbegrenzt and _schon_gekauft(db, user, addon, server):
        # Schon gebucht und gezaehlt: ein weiterer Kauf aendert die Zahl nicht.
        danach = jetzt

    return ShopAddonPreview(
        addon_id=addon.id,
        scope=umfang,
        unit=einheit,
        period=zeitraum,
        current=jetzt,
        after=danach,
        unlimited=unbegrenzt,
    )


def list_previews(
    db: Session, user: User, *, server_id: int | None = None
) -> list[ShopAddonPreview]:
    """Vorschau fuer alle aktiven Add-ons. Fremde oder fehlende Server: keine Zeile."""
    server: Server | None = None
    if server_id is not None and _besitzt_server(db, user, server_id):
        server = db.query(Server).filter(Server.id == server_id).first()

    rows: list[ShopAddonPreview] = []
    for addon in shop_addon_service.list_addons(db, active_only=True, exclude_legacy=True):
        vorschau = _eine_vorschau(db, user, addon, server)
        if vorschau is not None:
            rows.append(vorschau)
    return rows
