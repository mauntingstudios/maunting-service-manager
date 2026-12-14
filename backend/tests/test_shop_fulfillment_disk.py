"""Platte laeuft mit dem Abo: Verlaengerung und Kuendigung.

Beide Faelle laufen in der Produktion durch
``shop_fulfillment_service.sync_order_entitlements``. Der Test prueft darum genau
diese Stelle und danach die Servermenge, nicht nur den Dienst-Aufruf.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    Server,
    ShopAddon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    ShopSubscription,
    User,
)
from schemas.shop import ShopAddonWrite
from services import shop_addon_service, shop_fulfillment_service, shop_server_apply_service


def _now() -> datetime:
    return datetime.now(timezone.utc)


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


def _server(db: Session, *, disk_gb: int = 20) -> Server:
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
        disk_limit_gb=disk_gb,
    )
    db.add(server)
    db.commit()
    return server


def _disk_addon(db: Session, user: User, *, gb: int) -> ShopAddon:
    return shop_addon_service.create_addon(
        db,
        ShopAddonWrite(
            slug=f"disk-{uuid4().hex[:8]}",
            name="Extra-Platte",
            category="disk",
            price_cents=299,
            extra_storage_mb=gb * 1024,
        ),
        actor_id=user.id,
    )


def _order_with_disk(
    db: Session, user: User, addon: ShopAddon, server: Server
) -> tuple[ShopOrder, ShopEntitlement]:
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        months=1,
        net_cents=251,
        tax_cents=48,
        gross_cents=299,
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="addon",
        addon_id=addon.id,
        game_type=f"addon:{addon.category}",
        name=addon.name,
        quantity=1,
        unit_price_cents=299,
        tax_rate_percent=19,
        net_cents=251,
        tax_cents=48,
        gross_cents=299,
        server_id=server.id,
    )
    db.add(item)
    db.flush()
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="addon",
        label=addon.name,
        addon_id=addon.id,
        server_id=server.id,
        status="active",
        provisioning_status="ready",
    )
    db.add(ent)
    db.commit()
    return order, ent


@pytest.fixture(autouse=True)
def _ohne_hoster(monkeypatch):
    def _fake(db, server, ziel):
        server.disk_limit_gb = ziel
        db.flush()

    monkeypatch.setattr(shop_server_apply_service, "_set_disk", _fake)


def test_kauf_ueber_die_freischaltung_setzt_die_platte(db: Session):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    order, _ = _order_with_disk(db, user, addon, server)

    shop_fulfillment_service.sync_order_entitlements(db, order.id)

    db.refresh(server)
    assert server.disk_limit_gb == 30


def test_echte_verlaengerung_legt_nichts_doppelt(db: Session):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    order, ent = _order_with_disk(db, user, addon, server)
    shop_fulfillment_service.sync_order_entitlements(db, order.id)

    # Verlaengerung: neues Abo auf derselben Position, neue Bestellung mit Bezug.
    sub = ShopSubscription(
        user_id=user.id,
        order_id=order.id,
        order_item_id=ent.order_item_id,
        addon_id=addon.id,
        game_type=f"addon:{addon.category}",
        name=addon.name,
        status="active",
        billing_interval="month",
        billing_mode="prepaid",
        monthly_gross_cents=299,
        tax_rate_percent=19,
        current_period_end=_now() + timedelta(days=30),
    )
    db.add(sub)
    db.commit()

    verlaengerung = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        months=1,
        net_cents=251,
        tax_cents=48,
        gross_cents=299,
        extend_subscription_id=sub.id,
    )
    db.add(verlaengerung)
    db.commit()

    shop_fulfillment_service.sync_order_entitlements(db, verlaengerung.id)

    db.refresh(server)
    db.refresh(ent)
    assert server.disk_limit_gb == 30
    assert ent.disk_applied_gb == 10


def test_kuendigung_ueber_die_freischaltung_nimmt_die_platte_zurueck(db: Session):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    order, ent = _order_with_disk(db, user, addon, server)
    shop_fulfillment_service.sync_order_entitlements(db, order.id)

    ent.status = "revoked"
    db.commit()

    shop_fulfillment_service.sync_order_entitlements(db, order.id)

    db.refresh(server)
    assert server.disk_limit_gb == 20
