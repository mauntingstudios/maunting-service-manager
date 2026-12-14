"""Tests fuer die laufende Server-Platte aus Shop-Add-ons.

Kauf, Verlaengerung, Auslauf und Kuendigung laufen alle durch
``shop_fulfillment_service.sync_order_entitlements``. Dort zieht
``shop_server_apply_service.reconcile_server`` den Server nach. Ein zweiter
Lauf legt nichts doppelt, eine Ruecknahme nimmt nur Weg, was noch gesetzt ist.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import Server, ShopAddon, ShopEntitlement, ShopOrder, ShopOrderItem, User
from schemas.shop import ShopAddonWrite
from services import shop_addon_service, shop_server_apply_service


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


def _entitlement(
    db: Session, user: User, addon: ShopAddon, server: Server, *, status: str = "active"
) -> ShopEntitlement:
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
        status=status,
        provisioning_status="ready",
    )
    db.add(ent)
    db.commit()
    return ent


@pytest.fixture(autouse=True)
def _platte_ohne_hoster(monkeypatch):
    """Der Hoster-Aufruf wird ersetzt; geprueft wird die Rechnung davor."""

    def _fake_set_disk(db, server, ziel):
        server.disk_limit_gb = ziel
        db.flush()

    monkeypatch.setattr(shop_server_apply_service, "_set_disk", _fake_set_disk)


def test_kauf_legt_die_platte_auf_den_server(db: Session):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    ent = _entitlement(db, user, addon, server)

    ergebnis = shop_server_apply_service.reconcile_server(db, server.id)

    assert ergebnis["changed"] is True
    db.refresh(server)
    db.refresh(ent)
    assert server.disk_limit_gb == 30
    assert ent.disk_applied_gb == 10


def test_verlaengerung_legt_nichts_doppelt(db: Session):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    _entitlement(db, user, addon, server)

    shop_server_apply_service.reconcile_server(db, server.id)
    zweites = shop_server_apply_service.reconcile_server(db, server.id)

    db.refresh(server)
    assert zweites["changed"] is False
    assert server.disk_limit_gb == 30


def test_auslauf_nimmt_die_platte_zurueck(db: Session):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    ent = _entitlement(db, user, addon, server)
    shop_server_apply_service.reconcile_server(db, server.id)

    ent.status = "revoked"
    db.commit()
    ergebnis = shop_server_apply_service.reconcile_server(db, server.id)

    db.refresh(server)
    assert ergebnis["changed"] is True
    assert server.disk_limit_gb == 20


def test_fehlgeschlagener_aufruf_bleibt_sichtbar(
    db: Session, monkeypatch: pytest.MonkeyPatch
):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    ent = _entitlement(db, user, addon, server)

    def _kaputt(db_, server_, ziel):
        raise RuntimeError("Hoster-Aufruf fehlgeschlagen")

    monkeypatch.setattr(shop_server_apply_service, "_set_disk", _kaputt)

    ergebnis = shop_server_apply_service.reconcile_server(db, server.id)

    db.refresh(server)
    db.refresh(ent)
    assert ergebnis["changed"] is False
    assert ergebnis["pending"] is True
    assert server.disk_limit_gb == 20
    assert ent.provisioning_error == shop_server_apply_service.DISK_PENDING

    # Wiederholbar: mit funktionierendem Aufruf kommt die Platte nach.
    def _wieder_ok(db_, server_, ziel):
        server_.disk_limit_gb = ziel
        db_.flush()

    monkeypatch.setattr(shop_server_apply_service, "_set_disk", _wieder_ok)
    zweites = shop_server_apply_service.reconcile_server(db, server.id)

    db.refresh(ent)
    assert zweites["changed"] is True
    assert ent.provisioning_error is None
