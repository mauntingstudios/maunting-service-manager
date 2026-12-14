"""Ruecknahme muss wiederholbar sein und Pausen beachten."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import Server, ShopAddon, ShopEntitlement, ShopOrder, ShopOrderItem, User
from schemas.shop import ShopAddonWrite
from services import shop_addon_service, shop_server_apply_service


def _user(db: Session) -> User:
    user = User(
        username=f"owner-{uuid4().hex[:6]}",
        password_hash="x",
        is_owner=True,
        is_active=True,
    )
    db.add(user)
    db.commit()
    return user


def _server(db: Session, user: User, *, disk_gb: int = 20) -> Server:
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
        disk_limit_gb=disk_gb,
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
    db.add(
        ShopOrderItem(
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
    )
    db.commit()
    return order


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


def _disk_ent(db: Session, user: User, server: Server, addon: ShopAddon) -> ShopEntitlement:
    order = _order(db, user)
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=order.id,
        kind="addon",
        label=addon.name,
        addon_id=addon.id,
        server_id=server.id,
        status="active",
        provisioning_status="ready",
    )
    db.add(ent)
    db.commit()
    return ent


@pytest.fixture(autouse=True)
def _ohne_hoster(monkeypatch):
    def _fake(db, server, ziel):
        server.disk_limit_gb = ziel
        db.flush()

    monkeypatch.setattr(shop_server_apply_service, "_set_disk", _fake)


def test_ruecknahme_bleibt_nach_zweitem_lauf_gleich(db: Session):
    user = _user(db)
    server = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    ent = _disk_ent(db, user, server, addon)

    shop_server_apply_service.reconcile_server(db, server.id)
    db.refresh(server)
    assert server.disk_limit_gb == 30

    ent.status = "revoked"
    db.commit()

    shop_server_apply_service.reconcile_server(db, server.id)
    db.refresh(server)
    assert server.disk_limit_gb == 20

    # Zweiter Lauf: die ausgelaufene Zeile darf nicht noch einmal abziehen.
    shop_server_apply_service.reconcile_server(db, server.id)
    db.refresh(server)
    assert server.disk_limit_gb == 20


def test_pause_setzt_die_platte_aus(db: Session):
    user = _user(db)
    server = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    _disk_ent(db, user, server, addon)
    shop_server_apply_service.reconcile_server(db, server.id)
    db.refresh(server)
    assert server.disk_limit_gb == 30

    vertrag = (
        db.query(ShopEntitlement)
        .filter(
            ShopEntitlement.kind == "server",
            ShopEntitlement.server_id == server.id,
        )
        .one()
    )
    vertrag.paused_at = datetime.now(timezone.utc)
    db.commit()

    shop_server_apply_service.reconcile_server(db, server.id)
    db.refresh(server)
    assert server.disk_limit_gb == 20


def test_kundenknopf_nimmt_zurueck_ohne_fehler(db: Session):
    user = _user(db)
    server = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    ent = _disk_ent(db, user, server, addon)
    shop_server_apply_service.reconcile_server(db, server.id)

    ent.status = "revoked"
    db.commit()

    ergebnis = shop_server_apply_service.apply_disk_addons(db, server.id, user)

    db.refresh(server)
    assert server.disk_limit_gb == 20
    assert ergebnis.get("pending") is None
