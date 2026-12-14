"""Platte und Server: Sperre, Recht beim Knopf, Ruecknahme, Retry, Serverwechsel.

Jeder Test ist eine Gegenprobe zur alten Logik (Recht auf `server.resources.manage`,
Merker in zweiter Transaktion, Serverwechsel ohne Abgleich).
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy.orm import Session

from models import Server, ShopAddon, ShopEntitlement, ShopOrder, ShopOrderItem, User
from schemas.shop import ShopAddonWrite
from services import (
    addon_quota_service,
    shop_addon_service,
    shop_order_service,
    shop_server_apply_service,
)


def _user(db: Session) -> User:
    user = User(
        username=f"disk-{uuid4().hex[:6]}",
        password_hash="x",
        is_active=True,
    )
    db.add(user)
    db.commit()
    return user


def _order(db: Session, user: User) -> tuple[ShopOrder, ShopOrderItem]:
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
    return order, item


def _server(db: Session, user: User, *, disk_gb: int = 20) -> tuple[Server, ShopEntitlement]:
    order, item = _order(db, user)
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
        disk_limit_gb=disk_gb,
    )
    db.add(server)
    db.flush()
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="server",
        label=server.name,
        server_id=server.id,
        status="active",
        provisioning_status="ready",
    )
    db.add(ent)
    db.commit()
    return server, ent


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


def _disk_ent(
    db: Session, user: User, server: Server, addon: ShopAddon
) -> ShopEntitlement:
    order, _ = _order(db, user)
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
    """Die Platte setzt ein einfacher Ersatz; der Weg zum Node ist nicht der Test."""

    def _fake(db, server, ziel):
        server.disk_limit_gb = ziel
        db.flush()

    monkeypatch.setattr(shop_server_apply_service, "_set_disk", _fake)


def test_kunde_ohne_resources_manage_darf_seine_platte_anwenden(db: Session) -> None:
    user = _user(db)
    server, _ = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    _disk_ent(db, user, server, addon)

    # Alte Logik: `execute_server_update` verlangte `server.resources.manage`.
    ergebnis = shop_server_apply_service.apply_disk_addons(db, server.id, user)

    db.refresh(server)
    assert server.disk_limit_gb == 30
    assert ergebnis["changed"] is True


def test_fremder_server_wird_auch_beim_zuruecknehmen_abgelehnt(db: Session) -> None:
    fremd = _user(db)
    server, _ = _server(db, fremd, disk_gb=30)
    addon = _disk_addon(db, fremd, gb=10)
    ent = _disk_ent(db, fremd, server, addon)
    ent.disk_applied_gb = 10
    db.commit()

    angreifer = _user(db)
    with pytest.raises(HTTPException) as fehler:
        shop_server_apply_service.apply_disk_addons(db, server.id, angreifer)
    assert fehler.value.status_code == 403

    db.refresh(server)
    assert server.disk_limit_gb == 30
    assert ent.disk_applied_gb == 10


def test_knopf_sperrt_die_serverzeile(db: Session) -> None:
    user = _user(db)
    server, _ = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    _disk_ent(db, user, server, addon)

    statements: list[str] = []

    def _sammeln(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", _sammeln)
    try:
        shop_server_apply_service.apply_disk_addons(db, server.id, user)
    finally:
        event.remove(engine, "before_cursor_execute", _sammeln)

    assert any("FOR UPDATE" in s.upper() for s in statements)


def test_fehlschlag_laesst_weder_platte_noch_merker_stehen(db: Session, monkeypatch) -> None:
    user = _user(db)
    server, _ = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    ent = _disk_ent(db, user, server, addon)

    def _kaputt(db_, server_, ziel):
        server_.disk_limit_gb = ziel
        db_.flush()
        raise RuntimeError("Node nicht erreichbar")

    monkeypatch.setattr(shop_server_apply_service, "_set_disk", _kaputt)

    ergebnis = shop_server_apply_service.apply_disk_addons(db, server.id, user)

    db.refresh(server)
    db.refresh(ent)
    assert ergebnis["pending"] is True
    assert server.disk_limit_gb == 20
    assert int(ent.disk_applied_gb or 0) == 0
    assert ent.provisioning_error == shop_server_apply_service.DISK_PENDING


def test_fremder_fehlertext_einer_zeile_bleibt_stehen(db: Session) -> None:
    user = _user(db)
    server, _ = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    ent = _disk_ent(db, user, server, addon)
    ent.provisioning_error = "server_missing"
    db.commit()

    shop_server_apply_service.reconcile_server(db, server.id)

    db.refresh(ent)
    assert ent.provisioning_error == "server_missing"


def test_neuer_kauf_nimmt_den_server_wieder_in_den_automatiklauf(db: Session) -> None:
    user = _user(db)
    server, _ = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    _disk_ent(db, user, server, addon)

    shop_server_apply_service._disk_retry_give_up.add(server.id)
    assert shop_server_apply_service.retry_pending_disk(db) == 0

    shop_server_apply_service.reconcile_server(db, server.id)

    assert server.id not in shop_server_apply_service._disk_retry_give_up


def test_pause_und_fortsetzen_ziehen_die_platte_nach(db: Session, monkeypatch) -> None:
    user = _user(db)
    server, vertrag = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    _disk_ent(db, user, server, addon)

    shop_server_apply_service.reconcile_server(db, server.id)
    db.refresh(server)
    assert server.disk_limit_gb == 30

    monkeypatch.setattr(
        shop_order_service, "_stop_server_for_pause", lambda *a, **k: True
    )
    monkeypatch.setattr(
        shop_order_service, "_start_server_for_resume", lambda *a, **k: True
    )

    shop_order_service.pause_entitlement(db, user=user, entitlement_id=vertrag.id)
    db.refresh(server)
    assert server.disk_limit_gb == 20

    shop_order_service.resume_entitlement(db, user=user, entitlement_id=vertrag.id)
    db.refresh(server)
    assert server.disk_limit_gb == 30


def test_pausierter_server_gibt_alle_servergebundenen_mengen_frei(db: Session) -> None:
    user = _user(db)
    server, vertrag = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    _disk_ent(db, user, server, addon)

    assert addon_quota_service.server_rows(db, server.id)

    vertrag.paused_at = datetime.now(timezone.utc)
    db.commit()

    assert addon_quota_service.server_rows(db, server.id) == []


def test_serverwechsel_nimmt_die_platte_vom_alten_server(db: Session) -> None:
    user = _user(db)
    alt, vertrag = _server(db, user, disk_gb=20)
    neu, _ = _server(db, user, disk_gb=20)
    addon = _disk_addon(db, user, gb=10)
    ent = _disk_ent(db, user, alt, addon)

    shop_server_apply_service.reconcile_server(db, alt.id)
    db.refresh(alt)
    db.refresh(ent)
    assert alt.disk_limit_gb == 30
    assert ent.disk_applied_gb == 10

    bewegt = shop_server_apply_service.move_server_addons(
        db, ent.order_id, alt.id, neu.id
    )

    db.refresh(alt)
    db.refresh(neu)
    db.refresh(ent)
    assert bewegt == 1
    assert ent.server_id == neu.id
    assert alt.disk_limit_gb == 20
    assert neu.disk_limit_gb == 20

    # Der neue Server bekommt die gebuchte Platte beim naechsten Abgleich.
    shop_server_apply_service.reconcile_server(db, neu.id)
    db.refresh(neu)
    assert neu.disk_limit_gb == 30
