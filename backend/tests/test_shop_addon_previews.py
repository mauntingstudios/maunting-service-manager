"""Storefront-Gesamtmenge: Zahlen je Add-on, kontoweit und servergebunden.

Die Rechner selbst liefern unbekannte Werte je nach Panel-Konfiguration. Darum
setzt der Test genau die Rechner fest, die zusammengesetzt werden sollen: er
prueft die Verdrahtung, nicht die Pass-Stufen.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy.orm import Session

from models import PassPlan, Server, ShopAddon, ShopEntitlement, ShopOrder, ShopOrderItem, User
from schemas.shop import ShopAddonWrite
from services import (
    ai_quota_service,
    pass_entitlement_service,
    shop_addon_preview_service,
    shop_addon_service,
)


def _user(db: Session, *, owner: bool = False) -> User:
    user = User(
        username=f"kunde-{uuid4().hex[:6]}",
        password_hash="x",
        is_owner=owner,
        is_active=True,
    )
    db.add(user)
    db.commit()
    return user


def _addon(db: Session, user: User, **werte) -> ShopAddon:
    base = {
        "slug": f"a-{uuid4().hex[:8]}",
        "name": "Extra",
        "category": "disk",
        "price_cents": 199,
    }
    base.update(werte)
    return shop_addon_service.create_addon(db, ShopAddonWrite(**base), actor_id=user.id)


def _order(db: Session, user: User) -> ShopOrder:
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        months=1,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="plan",
        game_type="minecraft",
        name="Tarif",
        quantity=1,
        unit_price_cents=119,
        tax_rate_percent=19,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
    )
    db.add(item)
    db.commit()
    return order


def _server(db: Session, user: User) -> Server:
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
        disk_limit_gb=20,
    )
    db.add(server)
    db.flush()
    order = _order(db, user)
    db.add(
        ShopEntitlement(
            user_id=user.id,
            order_id=order.id,
            order_item_id=order.id,
            kind="server",
            label=server.name,
            server_id=server.id,
            status="active",
            provisioning_status="ready",
        )
    )
    db.commit()
    return server


def _quota(*, monat: int | None, tag: int | None) -> SimpleNamespace:
    return SimpleNamespace(
        monthly_token_limit=monat,
        daily_token_limit=tag,
        weekly_token_limit=None,
    )


def _zeile(rows, addon_id: int):
    return next((row for row in rows if row.addon_id == addon_id), None)


def test_ki_monat_und_tag_mit_zeitraum(db: Session, monkeypatch):
    user = _user(db)
    monkeypatch.setattr(
        ai_quota_service, "resolve", lambda db, user: _quota(monat=4000, tag=100)
    )
    monat = _addon(db, user, category="ai_quota", extra_ai_tokens=1000, ai_period="month")
    tag = _addon(db, user, category="ai_quota", extra_ai_tokens=50, ai_period="day")

    rows = shop_addon_preview_service.list_previews(db, user)

    m = _zeile(rows, monat.id)
    t = _zeile(rows, tag.id)
    assert m is not None and t is not None
    assert (m.scope, m.unit, m.period) == ("account", "tokens", "month")
    assert (m.current, m.after) == (4000, 5000)
    assert (t.scope, t.period) == ("account", "day")
    assert (t.current, t.after) == (100, 150)


def test_tresor_ist_kontoweit(db: Session, monkeypatch):
    from services import storage_quota_service

    user = _user(db)
    monkeypatch.setattr(
        storage_quota_service,
        "resolve_account",
        lambda db, user, max_vault_bytes=None: SimpleNamespace(vault_bytes=1024 * 1024),
    )
    addon = _addon(db, user, category="vault", extra_vault_mb=2048)

    zeile = _zeile(shop_addon_preview_service.list_previews(db, user), addon.id)

    assert zeile is not None
    assert (zeile.scope, zeile.unit) == ("account", "mb")
    # Der Tresor rechnet in Bytes: 1 MB vorhanden, 2048 MB dazu.
    assert (zeile.current, zeile.after) == (
        1024 * 1024,
        1024 * 1024 + 2048 * 1024 * 1024,
    )


def test_unbegrenzter_pass_tresor_zeigt_zeile(db: Session):
    pass_entitlement_service.ensure_default_pass_plans(db)
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    free.vault_quota_mb = None
    db.commit()
    user = _user(db)
    addon = _addon(db, user, category="vault", extra_vault_mb=1024)

    zeile = _zeile(shop_addon_preview_service.list_previews(db, user), addon.id)

    assert zeile is not None
    assert zeile.unlimited is True
    assert (zeile.current, zeile.after) == (0, 0)


def test_servergebunden_mit_und_ohne_server(db: Session):
    user = _user(db)
    server = _server(db, user)
    addon = _addon(db, user, category="disk", extra_storage_mb=10 * 1024)

    mit = _zeile(shop_addon_preview_service.list_previews(db, user, server_id=server.id), addon.id)
    ohne = _zeile(shop_addon_preview_service.list_previews(db, user), addon.id)

    assert mit is not None
    assert (mit.scope, mit.unit) == ("server", "mb")
    assert (mit.current, mit.after) == (20 * 1024, 30 * 1024)
    # Ohne Server bleibt die Karte wie heute.
    assert ohne is None


def test_fremder_server_liefert_keine_zeile(db: Session):
    fremd = _user(db)
    server = _server(db, fremd)
    kunde = _user(db)
    addon = _addon(db, kunde, category="disk", extra_storage_mb=1024)

    rows = shop_addon_preview_service.list_previews(db, kunde, server_id=server.id)

    assert _zeile(rows, addon.id) is None


def test_unbegrenzt_ohne_zahlenvergleich(db: Session, monkeypatch):
    user = _user(db)
    monkeypatch.setattr(
        ai_quota_service, "resolve", lambda db, user: _quota(monat=None, tag=None)
    )
    addon = _addon(db, user, category="ai_quota", extra_ai_tokens=1000, ai_period="month")

    zeile = _zeile(shop_addon_preview_service.list_previews(db, user), addon.id)

    assert zeile is not None
    assert zeile.unlimited is True
    assert (zeile.current, zeile.after) == (0, 0)


def test_schon_angewendetes_extra_zaehlt_nicht_doppelt(db: Session):
    user = _user(db)
    # 30 GB heisst: die 10 GB Extra sind schon auf dem Server angekommen.
    server = _server(db, user)
    server.disk_limit_gb = 30
    db.commit()
    addon = _addon(db, user, category="disk", extra_storage_mb=10 * 1024)

    zeile = _zeile(shop_addon_preview_service.list_previews(db, user, server_id=server.id), addon.id)

    assert zeile is not None
    # Der Stand kommt aus dem Server, das Extra kommt einmal oben drauf.
    assert (zeile.current, zeile.after) == (30 * 1024, 40 * 1024)
