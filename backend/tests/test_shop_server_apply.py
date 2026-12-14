"""Tests fuer die nachgezogene Extra-Platte und die Legacy-Liste.

Die Platte eines bestehenden Servers waechst um die gebuchten Add-on-GB.
Ein zweiter Aufruf darf nichts doppelt legen. Verkleinern lehnt der Dienst ab.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import HTTPException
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


def _disk_addon(db: Session, user: User, *, mb: int) -> ShopAddon:
    return shop_addon_service.create_addon(
        db,
        ShopAddonWrite(
            slug=f"disk-{uuid4().hex[:8]}",
            name="Extra-Platte",
            category="disk",
            price_cents=299,
            extra_storage_mb=mb,
        ),
        actor_id=user.id,
    )


def _entitlement(
    db: Session, user: User, addon: ShopAddon, server: Server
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
        status="active",
        provisioning_status="ready",
    )
    db.add(ent)
    db.commit()
    return ent


def test_platte_waechst_um_die_gebuchten_gb(db: Session, monkeypatch):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, mb=10 * 1024)
    ent = _entitlement(db, user, addon, server)

    aufrufe: list[int] = []

    def _fake_update(server_id, req, db_, user_):
        aufrufe.append(req.disk_limit_gb)
        return None

    monkeypatch.setattr(
        shop_server_apply_service.server_update_service,
        "execute_server_update",
        _fake_update,
    )

    ergebnis = shop_server_apply_service.apply_disk_addons(db, server.id, user)

    assert ergebnis == {"changed": True, "disk_limit_gb": 30, "applied_gb": 10}
    assert aufrufe == [30]
    db.refresh(ent)
    assert ent.disk_applied_gb == 10


def test_zweiter_aufruf_legt_nichts_doppelt(db: Session, monkeypatch):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, mb=5 * 1024)
    _entitlement(db, user, addon, server)

    aufrufe: list[int] = []
    monkeypatch.setattr(
        shop_server_apply_service.server_update_service,
        "execute_server_update",
        lambda server_id, req, db_, user_: aufrufe.append(req.disk_limit_gb),
    )

    shop_server_apply_service.apply_disk_addons(db, server.id, user)
    zweites = shop_server_apply_service.apply_disk_addons(db, server.id, user)

    assert aufrufe == [25]
    assert zweites["changed"] is False
    assert zweites["applied_gb"] == 5


def test_verkleinern_nimmt_zurueck_statt_fehler(db: Session, monkeypatch):
    user = _owner(db)
    server = _server(db, disk_gb=20)
    addon = _disk_addon(db, user, mb=5 * 1024)
    ent = _entitlement(db, user, addon, server)
    ent.disk_applied_gb = 10
    db.commit()

    monkeypatch.setattr(
        shop_server_apply_service.server_update_service,
        "execute_server_update",
        lambda *args, **kwargs: pytest.fail("darf nicht aufgerufen werden"),
    )

    # Kein 409 mehr: der Knopf nimmt wie der Lauf der Freischaltung zurueck.
    ergebnis = shop_server_apply_service.apply_disk_addons(db, server.id, user)

    db.refresh(server)
    assert server.disk_limit_gb == 15
    assert ent.disk_applied_gb == 5
    assert ergebnis["changed"] is True


def test_legacy_liste_zeigt_kunde_und_server(db: Session):
    user = _owner(db)
    server = _server(db)
    addon = shop_addon_service.create_addon(
        db,
        ShopAddonWrite(
            slug=f"alt-{uuid4().hex[:8]}",
            name="Alter Speicher",
            category="storage",
            price_cents=299,
            extra_storage_mb=2048,
        ),
        actor_id=user.id,
    )
    # Alte Zeile ohne Umfang: so sieht ein Bestand aus, bevor Maik entscheidet.
    addon.scope = None
    db.commit()
    _entitlement(db, user, addon, server)

    zeilen = shop_addon_service.legacy_review_rows(db)

    assert len(zeilen) == 1
    legacy, buyers = zeilen[0]
    assert legacy.id == addon.id
    assert buyers == [
        {
            "user_id": user.id,
            "username": user.username,
            "server_id": server.id,
            "server_name": server.name,
        }
    ]
