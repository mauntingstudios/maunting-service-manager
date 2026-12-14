"""Bestandsskript fuer Schritt 4: zaehlt, aendert nichts, laesst sich wiederholen."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy.orm import Session

from models import (
    Server,
    ShopAddon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    User,
)
from schemas.shop import ShopAddonWrite
from scripts import shop_inventory_report
from services import shop_addon_service


def _owner(db: Session) -> User:
    user = User(
        username=f"owner-{uuid4().hex[:6]}",
        password_hash="x",
        is_owner=True,
        is_active=True,
    )
    db.add(user)
    db.commit()
    return user


def _addon(db: Session, user: User, *, category: str, slug: str) -> ShopAddon:
    return shop_addon_service.create_addon(
        db,
        ShopAddonWrite(
            slug=slug,
            name=slug,
            category=category,
            price_cents=199,
            extra_storage_mb=1024,
        ),
        actor_id=user.id,
    )


def test_bericht_zaehlt_und_aendert_nichts(db: Session):
    user = _owner(db)
    _addon(db, user, category="disk", slug=f"disk-{uuid4().hex[:6]}")
    addons_vorher = db.query(ShopAddon).count()

    daten = shop_inventory_report.bericht(db)

    assert daten["addons_gesamt"] == addons_vorher
    assert db.query(ShopAddon).count() == addons_vorher
    assert daten["koennte_verloren_gehen"] == 0


def test_bericht_ist_wiederholbar(db: Session):
    user = _owner(db)
    _addon(db, user, category="disk", slug=f"disk-{uuid4().hex[:6]}")

    erst = shop_inventory_report.bericht(db)
    zweit = shop_inventory_report.bericht(db)

    assert erst == zweit


def test_anwenden_meldet_nur_zaehler(db: Session):
    ergebnis = shop_inventory_report.anwenden(db)

    assert set(ergebnis) == {"server_versucht", "server_ok"}
    assert ergebnis["server_versucht"] >= 0


def _server_vertrag(
    db: Session,
    user: User,
    *,
    paused_at: datetime | None = None,
) -> ShopEntitlement:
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
    db.flush()
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
    )
    db.add(server)
    db.flush()
    vertrag = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="server",
        label=server.name,
        server_id=server.id,
        status="active",
        provisioning_status="ready",
        paused_at=paused_at,
    )
    db.add(vertrag)
    db.commit()
    return vertrag


def test_bericht_und_legacy_liste_zeigen_denselben_bestand(db: Session):
    user = _owner(db)
    _addon(db, user, category="disk", slug=f"disk-{uuid4().hex[:6]}")
    alt = _addon(db, user, category="storage", slug=f"alt-{uuid4().hex[:6]}")
    alt.scope = None
    db.commit()

    daten = shop_inventory_report.bericht(db)
    liste = [addon.id for addon in shop_addon_service.legacy_review_list(db)]

    assert [row["id"] for row in daten["addons_unklar_legacy"]] == liste == [alt.id]


def test_bericht_zaehlt_bestellungen_und_zeigt_pausen(db: Session):
    user = _owner(db)
    _server_vertrag(db, user, paused_at=datetime.now(timezone.utc))

    daten = shop_inventory_report.bericht(db)

    assert daten["bestellungen_gesamt"] >= 1
    assert daten["pausierte_vertraege"] == 1
    assert daten["pause_je_vertrag"][0]["paused_at"] is not None


def test_offene_platte_zaehlt_nur_aktive_zeilen(db: Session):
    user = _owner(db)
    vertrag = _server_vertrag(db, user)
    addon = _addon(db, user, category="disk", slug=f"disk-{uuid4().hex[:6]}")
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=vertrag.order_id,
        order_item_id=vertrag.order_item_id,
        kind="addon",
        label=addon.name,
        addon_id=addon.id,
        server_id=vertrag.server_id,
        status="suspended",
        provisioning_status="ready",
        provisioning_error="disk_pending",
    )
    db.add(ent)
    db.commit()

    assert shop_inventory_report.bericht(db)["offene_platte"] == 0

    ent.status = "active"
    db.commit()

    assert shop_inventory_report.bericht(db)["offene_platte"] == 1
