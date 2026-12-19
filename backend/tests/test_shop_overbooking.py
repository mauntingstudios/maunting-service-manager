"""Tests fuer den Shop-Kapazitaets-Testmodus (``shop_allow_overbooking``)."""

from __future__ import annotations

import itertools
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from config import settings
from models import Node, Server, ShopEntitlement, ShopOrder, ShopPlan, ShopSubscription, User
from services import (
    node_placement_service,
    shop_catalog_service,
    shop_fulfillment_service,
    shop_lifecycle_settings_service,
    shop_order_service,
    stripe_settings_service,
)
from schemas.shop import ShopPlanWrite


def _csrf_headers(cookies: dict) -> dict[str, str]:
    token = cookies.get("__Secure-csrf_token") or cookies.get("csrf_token") or ""
    return {"X-CSRF-Token": token}


def _patch_provisioning_runtime(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "servers_dir", str(tmp_path))
    monkeypatch.setattr(settings, "strict_resource_capacity_guard", True)

    port_seq = itertools.count(32000, 10)

    def _fake_ports(*_args, **_kwargs):
        base = next(port_seq)
        return [("game", base, "udp"), ("query", base + 1, "udp"), ("rcon", base + 2, "tcp")]

    fake_client = MagicMock()
    fake_client.ports_available.return_value = {"available": True}
    fake_client.files_ensure_server_root.return_value = None
    fake_client.files_apply_quota.return_value = None
    fake_client.files_remove_quota.return_value = None

    monkeypatch.setattr("services.server_provisioning_service.allocate_ports", _fake_ports)
    monkeypatch.setattr(
        "services.server_provisioning_service.try_acquire_install_update_lock",
        lambda *_a, **_kw: True,
    )
    monkeypatch.setattr(
        "services.server_provisioning_service.release_install_update_lock",
        lambda *_a, **_kw: None,
    )
    monkeypatch.setattr(
        "services.node_client.NodeClient.from_node",
        lambda *_a, **_kw: fake_client,
    )
    fake_plugin = SimpleNamespace(
        get_blueprint=lambda: None,
        install=lambda _server: {"status": "installing"},
    )
    monkeypatch.setattr(
        "services.server_provisioning_service.get_plugin",
        lambda _game_type: fake_plugin,
    )


def test_shop_allow_overbooking_toggles_plan_availability(db: Session) -> None:
    """Ohne Ueberbuchung sperrt fehlende Shop-Node-Kapazitaet; mit Schalter bleibt Checkout testbar."""
    node = Node(
        name="voller-node",
        host="198.51.100.10:8443",
        auth_token_enc="dummy",
        status="online",
        shop_enabled=False,
    )
    plan = ShopPlan(
        name="Valheim Starter",
        game_type="valheim",
        ram_included_mb=4096,
        ram_max_mb=16384,
        cpu_included=2,
        cpu_max=6,
        slots_included=10,
        slots_max=40,
        price_cents=1299,
        currency="EUR",
        billing_interval="month",
        tax_rate_percent=19,
        active=True,
    )
    db.add_all([node, plan])
    db.commit()

    # Standardmaessig deaktiviert -> kein Shop-Node verfuegbar.
    assert shop_lifecycle_settings_service.is_shop_overbooking_allowed(db) is False
    ohne = node_placement_service.check_plan_availability(db, plan, shop_only=True)
    assert ohne.available is False

    # Nach Aktivierung des Testmodus -> Tarif fuer Checkout-Tests freigegeben.
    aktualisiert = shop_lifecycle_settings_service.update(
        {"shop_allow_overbooking": True}, db=db
    )
    assert aktualisiert["shop_allow_overbooking"] is True
    assert shop_lifecycle_settings_service.is_shop_overbooking_allowed(db) is True

    mit = node_placement_service.check_plan_availability(db, plan, shop_only=True)
    assert mit.available is True
    assert mit.reason is None
    assert mit.max_ram_mb == plan.ram_max_mb
    assert mit.max_cpu == plan.cpu_max
    assert mit.available_nodes >= 1


def test_find_candidate_nodes_respects_allow_overbooking_and_blocks_offline(db: Session) -> None:
    """find_candidate_nodes erlaubt bei Ueberbuchung volle/nicht-Shop-Nodes, aber niemals Offline-Nodes."""
    full_node = Node(
        name="voller-online-node",
        host="198.51.100.20:8443",
        auth_token_enc="dummy",
        status="online",
        ram_total=2048,
        cpu_total=1.0,
        shop_enabled=True,
    )
    non_shop_node = Node(
        name="nicht-shop-node",
        host="198.51.100.21:8443",
        auth_token_enc="dummy",
        status="online",
        ram_total=2048,
        cpu_total=1.0,
        shop_enabled=False,
    )
    offline_node = Node(
        name="offline-node",
        host="198.51.100.22:8443",
        auth_token_enc="dummy",
        status="offline",
        ram_total=65536,
        cpu_total=16.0,
        shop_enabled=True,
    )
    db.add_all([full_node, non_shop_node, offline_node])
    db.commit()

    # Ohne Ueberbuchung blockiert fehlender RAM auf dem einzigen Shop-Online-Node.
    cands_off, err_off = node_placement_service.find_candidate_nodes(
        db, ram_mb=4096, cpu_percent=100, shop_only=True, allow_overbooking=False
    )
    assert cands_off == []
    assert err_off == "insufficient_node_ram"

    # Mit Ueberbuchung wird der volle Online-Node gewaehlt, aber niemals der Offline-Node.
    cands_on, err_on = node_placement_service.find_candidate_nodes(
        db, ram_mb=4096, cpu_percent=100, shop_only=True, allow_overbooking=True
    )
    assert err_on is None
    assert [n.id for n in cands_on] == [full_node.id]

    # Auch wenn alle Nodes shop_enabled=False haben, greift im Testmodus der Online-Fallback.
    full_node.shop_enabled = False
    offline_node.shop_enabled = False
    db.commit()

    cands_no_shop, err_no_shop = node_placement_service.find_candidate_nodes(
        db, ram_mb=4096, cpu_percent=100, shop_only=True, allow_overbooking=False
    )
    assert cands_no_shop == []
    assert err_no_shop == "node_not_available_for_shop"

    cands_fallback, err_fallback = node_placement_service.find_candidate_nodes(
        db, ram_mb=4096, cpu_percent=100, shop_only=True, allow_overbooking=True
    )
    assert err_fallback is None
    assert {n.id for n in cands_fallback} == {full_node.id, non_shop_node.id}
    assert offline_node.id not in {n.id for n in cands_fallback}

    # Explizit gepinnter Offline-Node bleibt auch bei Ueberbuchung gesperrt.
    cands_pinned_off, err_pinned_off = node_placement_service.find_candidate_nodes(
        db,
        ram_mb=1024,
        preferred_node_id=offline_node.id,
        shop_only=True,
        allow_overbooking=True,
    )
    assert cands_pinned_off == []
    assert err_pinned_off == "node_offline"


def test_sync_order_entitlements_provisions_server_with_overbooking_enabled(
    client: TestClient,
    db: Session,
    owner_user: User,
    user_cookies: dict,
    monkeypatch,
    tmp_path: Path,
    caplog,
) -> None:
    """Ohne Ueberbuchung scheitert volle Node mit Warn-Log; mit Ueberbuchung wird der Server zugewiesen."""
    _patch_provisioning_runtime(monkeypatch, tmp_path)

    full_node = Node(
        name="Overbook-Test-Node",
        host="10.10.0.1",
        auth_token_enc="dummy-token",
        is_local=True,
        status="online",
        ram_total=2048,
        cpu_total=1.0,
        shop_enabled=False,
    )
    db.add(full_node)
    db.commit()
    db.refresh(full_node)

    plan = shop_catalog_service.create_plan(
        db,
        ShopPlanWrite(
            game_type="palworld",
            name=f"Overbook Plan {uuid4().hex[:6]}",
            price_cents=999,
            currency="EUR",
            billing_interval="month",
            tax_rate_percent=19,
            ram_included_mb=4096,
            ram_max_mb=8192,
            ram_step_mb=1024,
            price_per_ram_step_cents=100,
            cpu_included=2,
            cpu_max=4,
            cpu_step=1,
            price_per_cpu_step_cents=100,
            slots_included=8,
            slots_max=32,
            slots_step=1,
            price_per_slot_step_cents=20,
            node_id=None,
            artwork_mode="none",
            active=True,
        ),
        actor_id=owner_user.id,
    )

    # Checkout mit aktivierter Ueberbuchung durchfuehren.
    shop_lifecycle_settings_service.update({"shop_allow_overbooking": True}, db=db)
    order_res = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 4096, "cpu": 2, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    )
    assert order_res.status_code == 200, order_res.text
    order_id = order_res.json()["id"]

    # Vor Fulfillment Ueberbuchung abschalten -> muss sauber fehlschlagen + Warnung loggen.
    shop_lifecycle_settings_service.update({"shop_allow_overbooking": False}, db=db)
    caplog.set_level(logging.WARNING, logger="services.shop_fulfillment_service")
    pay_res = client.post(
        f"/api/shop/orders/{order_id}/demo-pay",
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
        json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
    )
    assert pay_res.status_code == 200, pay_res.text

    ent = (
        db.query(ShopEntitlement)
        .filter(ShopEntitlement.order_id == order_id, ShopEntitlement.kind == "server")
        .one()
    )
    assert ent.provisioning_status == "failed"
    assert ent.provisioning_error == "node_not_available_for_shop"
    assert ent.server_id is None
    assert any(
        "Shop-Server-Provisionierung fehlgeschlagen" in rec.message
        and "node_not_available_for_shop" in rec.message
        for rec in caplog.records
    )

    # Ueberbuchung wieder einschalten und erneut synchronisieren -> Server wird zugewiesen.
    shop_lifecycle_settings_service.update({"shop_allow_overbooking": True}, db=db)
    synced = shop_fulfillment_service.sync_order_entitlements(db, order_id)
    assert len(synced) == 1
    db.refresh(ent)
    assert ent.provisioning_status == "ready"
    assert ent.provisioning_error is None
    assert ent.server_id is not None

    server = db.query(Server).filter(Server.id == ent.server_id).one()
    assert server.node_id == full_node.id


def test_reserved_shop_resources_prevent_capacity_overbooking(
    client: TestClient,
    db: Session,
    owner_user: User,
    user_cookies: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    """Offene/bezahlte unprovisionierte Shop-Reservierungen zaehlen in evaluate_node_capacity mit."""
    _patch_provisioning_runtime(monkeypatch, tmp_path)
    shop_lifecycle_settings_service.update({"shop_allow_overbooking": False}, db=db)

    node = Node(
        name=f"Reserve-Node-{uuid4().hex[:6]}",
        host="10.10.0.2",
        auth_token_enc="dummy-token",
        is_local=True,
        status="online",
        ram_total=6144,
        cpu_total=4.0,
        shop_enabled=True,
    )
    db.add(node)
    db.commit()
    db.refresh(node)

    plan = shop_catalog_service.create_plan(
        db,
        ShopPlanWrite(
            game_type="palworld",
            name=f"Reserve Plan {uuid4().hex[:6]}",
            price_cents=999,
            currency="EUR",
            billing_interval="month",
            tax_rate_percent=19,
            ram_included_mb=3072,
            ram_max_mb=4096,
            ram_step_mb=1024,
            price_per_ram_step_cents=100,
            cpu_included=2,
            cpu_max=4,
            cpu_step=1,
            price_per_cpu_step_cents=100,
            slots_included=8,
            slots_max=32,
            slots_step=1,
            price_per_slot_step_cents=20,
            node_id=node.id,
            artwork_mode="none",
            active=True,
        ),
        actor_id=owner_user.id,
    )

    first_res = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 3072, "cpu": 2, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    )
    assert first_res.status_code == 200, first_res.text
    first_order = db.query(ShopOrder).filter(ShopOrder.id == first_res.json()["id"]).one()
    first_order.payment_provider = "stripe"
    first_order.payment_reference = f"cs_res_{uuid4().hex[:8]}"
    db.commit()

    cap = node_placement_service.evaluate_node_capacity(
        db, node, ram_mb=3072, cpu_percent=200
    )
    assert cap.fits is False
    assert cap.reason == "insufficient_node_ram"


def test_external_fulfillment_hard_capacity_failure_auto_refunds_and_cancels(
    client: TestClient,
    db: Session,
    owner_user: User,
    user_cookies: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    """Scheitert Provisionierung nach Stripe-Zahlung hart an Kapazitaet, wird erstattet und Abo gekuendigt."""
    _patch_provisioning_runtime(monkeypatch, tmp_path)
    shop_lifecycle_settings_service.update({"shop_allow_overbooking": True}, db=db)
    stripe_settings_service.set_secret_key("sk_test_overbook_refund")

    node = Node(
        name=f"Full-Node-{uuid4().hex[:6]}",
        host="10.10.0.3",
        auth_token_enc="dummy-token",
        is_local=True,
        status="online",
        ram_total=1024,
        cpu_total=1.0,
        shop_enabled=True,
    )
    db.add(node)
    db.commit()
    db.refresh(node)

    plan = shop_catalog_service.create_plan(
        db,
        ShopPlanWrite(
            game_type="palworld",
            name=f"NoCap Plan {uuid4().hex[:6]}",
            price_cents=999,
            currency="EUR",
            billing_interval="month",
            tax_rate_percent=19,
            ram_included_mb=2048,
            ram_max_mb=4096,
            ram_step_mb=1024,
            price_per_ram_step_cents=100,
            cpu_included=2,
            cpu_max=4,
            cpu_step=1,
            price_per_cpu_step_cents=100,
            slots_included=8,
            slots_max=32,
            slots_step=1,
            price_per_slot_step_cents=20,
            node_id=None,
            artwork_mode="none",
            active=True,
        ),
        actor_id=owner_user.id,
    )

    order_res = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 2048, "cpu": 2, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    )
    assert order_res.status_code == 200, order_res.text
    order = db.query(ShopOrder).filter(ShopOrder.id == order_res.json()["id"]).one()
    shop_order_service.apply_payment(
        db, order, provider="stripe", reference="pi_cap_fail_1", origin="external"
    )
    sub = db.query(ShopSubscription).filter(ShopSubscription.order_id == order.id).one()
    sub.provider_reference = "sub_cap_fail_1"
    db.commit()

    shop_lifecycle_settings_service.update({"shop_allow_overbooking": False}, db=db)

    refund_calls: list[dict] = []
    cancel_calls: list[str] = []

    with (
        patch(
            "services.stripe_service.create_refund",
            side_effect=lambda pi, **kw: refund_calls.append({"pi": pi, **kw}) or {"id": "re_cap_1"},
        ),
        patch(
            "services.stripe_service.cancel_subscription_immediately",
            side_effect=lambda sub_id: cancel_calls.append(sub_id) or {"id": sub_id, "status": "canceled"},
        ),
    ):
        shop_fulfillment_service.sync_order_entitlements(db, order.id, origin="external")

    db.expire_all()
    refreshed = db.query(ShopOrder).filter(ShopOrder.id == order.id).one()
    assert refund_calls and refund_calls[0]["pi"] == "pi_cap_fail_1"
    assert cancel_calls == ["sub_cap_fail_1"]
    assert refreshed.status == "refunded"


def test_checkout_excludes_own_reservation_and_guards_multinode_unpinned_pool(
    client: TestClient,
    db: Session,
    owner_cookies: dict,
    csrf_token: str,
    user_cookies: dict,
    owner_user: User,
    monkeypatch,
) -> None:
    """Eigene offene Bestellung zaehlt bei Checkout-Retry nicht doppelt; >1 Nodes pruefen den Gesamtpool."""
    from services import stripe_service

    stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
    monkeypatch.setattr(settings, "host_reserved_ram_mb", 0)
    monkeypatch.setattr(settings, "node_ram_headroom_mb", 1024)
    node_a = Node(
        name="pool-a",
        host="198.51.100.31:8443",
        auth_token_enc="tok",
        status="online",
        ram_total=5120,  # 5120 - 1024 headroom = 4096 MB frei
        cpu_total=4.0,
        disk_total=100 * 1024,
        shop_enabled=True,
        shop_surcharge_cents=0,
    )
    node_b = Node(
        name="pool-b",
        host="198.51.100.32:8443",
        auth_token_enc="tok",
        status="online",
        ram_total=5120,  # 4096 MB frei -> Pool insgesamt 8192 MB frei
        cpu_total=4.0,
        disk_total=100 * 1024,
        shop_enabled=True,
        shop_surcharge_cents=0,
    )
    db.add_all([node_a, node_b])
    db.commit()

    plan = shop_catalog_service.create_plan(
        db,
        ShopPlanWrite(
            game_type="palworld",
            name=f"PoolPlan {uuid4().hex[:6]}",
            price_cents=999,
            currency="EUR",
            billing_interval="month",
            tax_rate_percent=19,
            ram_included_mb=4096,
            ram_max_mb=4096,
            ram_step_mb=1024,
            price_per_ram_step_cents=0,
            cpu_included=2,
            cpu_max=4,
            cpu_step=1,
            price_per_cpu_step_cents=0,
            slots_included=8,
            slots_max=32,
            slots_step=1,
            price_per_slot_step_cents=0,
            node_id=None,
            artwork_mode="none",
            active=True,
        ),
        actor_id=owner_user.id,
    )

    monkeypatch.setattr(
        stripe_service,
        "create_checkout_session",
        lambda order, item, **_kw: (f"cs_pool_{order.id}", f"https://stripe.test/{order.id}"),
    )

    # 1. Erste Bestellung + Checkout belegt 4096 MB des 8192-MB-Pools
    o1 = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 4096, "cpu": 2, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    )
    assert o1.status_code == 200, o1.text
    r1 = client.post(
        f"/api/shop/orders/{o1.json()['id']}/checkout",
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
        json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
    )
    assert r1.status_code == 200, r1.text

    # 2. Zweite Bestellung + Checkout belegt die verbleibenden 4096 MB im Pool
    o2 = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 4096, "cpu": 2, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    )
    assert o2.status_code == 200, o2.text
    o2_id = o2.json()["id"]
    r2 = client.post(
        f"/api/shop/orders/{o2_id}/checkout",
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
        json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
    )
    assert r2.status_code == 200, r2.text

    # 3. Dritte Bestellung (4096 MB) sprengt den Multi-Node-Pool -> 409
    o3 = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 4096, "cpu": 2, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    )
    assert o3.status_code == 409, o3.text

    # 4. Checkout-Retry auf o2 (bereits payment_provider="stripe", ohne session) darf o2 nicht doppelt zaehlen
    o2_row = db.query(ShopOrder).filter(ShopOrder.id == o2_id).one()
    o2_row.payment_reference = None
    db.commit()
    r_chk = client.post(
        f"/api/shop/orders/{o2_id}/checkout",
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
        json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
    )
    assert r_chk.status_code == 200, r_chk.text


def test_overbooking_negative_origins_refund_error_non_capacity_and_cpu_exhaustion(
    client: TestClient,
    db: Session,
    owner_cookies: dict,
    csrf_token: str,
    user_cookies: dict,
    owner_user: User,
    monkeypatch,
) -> None:
    """Negativfaelle: origin!='external', Verlaengerung, StripeError bei Auto-Refund, nicht-Kapazitaetsfehler und CPU-Erschoepfung."""
    from services import node_placement_service, stripe_service

    stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
    monkeypatch.setattr(settings, "host_reserved_ram_mb", 0)
    monkeypatch.setattr(settings, "node_ram_headroom_mb", 0)
    node = Node(
        name="neg-cap-node",
        host="198.51.100.44:8443",
        auth_token_enc="tok",
        status="online",
        ram_total=8192,
        cpu_total=2.0,
        disk_total=100 * 1024,
        shop_enabled=True,
        shop_surcharge_cents=0,
    )
    db.add(node)
    db.commit()

    plan = shop_catalog_service.create_plan(
        db,
        ShopPlanWrite(
            game_type="palworld",
            name=f"CapNeg {uuid4().hex[:6]}",
            price_cents=999,
            currency="EUR",
            billing_interval="month",
            tax_rate_percent=19,
            ram_included_mb=2048,
            ram_max_mb=8192,
            ram_step_mb=1024,
            price_per_ram_step_cents=0,
            cpu_included=2,
            cpu_max=4,
            cpu_step=1,
            price_per_cpu_step_cents=0,
            slots_included=8,
            slots_max=32,
            slots_step=1,
            price_per_slot_step_cents=0,
            node_id=node.id,
            artwork_mode="none",
            active=True,
        ),
        actor_id=owner_user.id,
    )

    # 1. CPU-only Erschoepfung: erste Bestellung reserviert 2.0 CPU -> zweite mit 2.0 CPU scheitert mit insufficient_node_cpu
    o1 = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 2048, "cpu": 2, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    )
    assert o1.status_code == 200
    monkeypatch.setattr(
        stripe_service,
        "create_checkout_session",
        lambda order, _item, **_kw: (f"cs_cpu_{order.id}", "https://stripe.test/cpu"),
    )
    assert (
        client.post(
            f"/api/shop/orders/{o1.json()['id']}/checkout",
            cookies=user_cookies,
            headers=_csrf_headers(user_cookies),
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        ).status_code
        == 200
    )
    cap_eval = node_placement_service.evaluate_node_capacity(db, node, ram_mb=2048, cpu_percent=200)
    assert not cap_eval.fits and cap_eval.reason == "insufficient_node_cpu"

    # Stornierte Bestellung gibt Reservierung sofort wieder frei
    db.query(ShopOrder).filter(ShopOrder.id == o1.json()["id"]).one().status = "cancelled"
    db.commit()
    assert node_placement_service.evaluate_node_capacity(db, node, ram_mb=2048, cpu_percent=200).fits

    # 2. Hard-Capacity mit origin="system" (nicht "external") -> KEIN Auto-Refund; non-capacity ebenfalls KEIN Auto-Refund
    refund_calls: list[str] = []
    monkeypatch.setattr(stripe_service, "create_refund", lambda pi, **_kw: refund_calls.append(pi) or {"id": "re_x"})
    o2 = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 2048, "cpu": 2, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    ).json()
    o2_row = db.query(ShopOrder).filter(ShopOrder.id == o2["id"]).one()
    shop_order_service.apply_payment(db, o2_row, provider="stripe", reference="pi_nocap_sys", origin="external")
    db.commit()

    def _hard_cap_fail(*_a, **_kw):
        raise HTTPException(status_code=409, detail={"code": "insufficient_node_ram"})

    monkeypatch.setattr("services.server_provisioning_service.provision_server", _hard_cap_fail)
    shop_fulfillment_service.sync_order_entitlements(db, o2["id"], origin="system")
    assert refund_calls == []

    # Nicht-Kapazitaetsfehler (500) selbst bei origin="external" -> KEIN Auto-Refund
    def _generic_500(*_a, **_kw):
        raise HTTPException(status_code=500, detail="agent timeout")

    monkeypatch.setattr("services.server_provisioning_service.provision_server", _generic_500)
    shop_fulfillment_service.sync_order_entitlements(db, o2["id"], origin="external")
    assert refund_calls == []

    # 3. Hard-Capacity + origin="external", aber create_refund wirft StripeError -> faengt sauber ab, Order bleibt paid
    monkeypatch.setattr("services.server_provisioning_service.provision_server", _hard_cap_fail)
    monkeypatch.setattr(
        stripe_service,
        "create_refund",
        lambda *_a, **_kw: (_ for _ in ()).throw(stripe_service.StripeError("refund api down", 502)),
    )
    shop_fulfillment_service.sync_order_entitlements(db, o2["id"], origin="external")
    db.expire_all()
    assert db.query(ShopOrder).filter(ShopOrder.id == o2["id"]).one().status == "paid"
    assert db.query(ShopEntitlement).filter(ShopEntitlement.order_id == o2["id"]).one().provisioning_status == "failed"


def test_unpinned_shop_reservations_not_double_counted_with_offline_free_node(
    client: TestClient,
    db: Session,
    owner_user: User,
    user_cookies: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    """1 Online-Free-Node + 1 Offline-Free-Node darf ungebundene Reservierungen nicht doppelt abziehen."""
    from services import node_placement_service, stripe_service

    _patch_provisioning_runtime(monkeypatch, tmp_path)
    stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
    monkeypatch.setattr(settings, "host_reserved_ram_mb", 0)
    monkeypatch.setattr(settings, "node_ram_headroom_mb", 0)
    shop_lifecycle_settings_service.update({"shop_allow_overbooking": False}, db=db)

    node_online = Node(
        name=f"Pool-Online-{uuid4().hex[:6]}",
        host="10.10.1.1",
        auth_token_enc="tok-1",
        is_local=True,
        status="online",
        ram_total=4096,
        cpu_total=4.0,
        shop_enabled=True,
        shop_surcharge_cents=0,
    )
    node_offline = Node(
        name=f"Pool-Offline-{uuid4().hex[:6]}",
        host="10.10.1.2",
        auth_token_enc="tok-2",
        is_local=False,
        status="offline",
        ram_total=4096,
        cpu_total=4.0,
        shop_enabled=True,
        shop_surcharge_cents=0,
    )
    db.add_all([node_online, node_offline])
    db.commit()
    db.refresh(node_online)

    plan = shop_catalog_service.create_plan(
        db,
        ShopPlanWrite(
            game_type="palworld",
            name=f"Pool Plan {uuid4().hex[:6]}",
            price_cents=999,
            currency="EUR",
            billing_interval="month",
            tax_rate_percent=19,
            ram_included_mb=2048,
            ram_max_mb=4096,
            ram_step_mb=1024,
            price_per_ram_step_cents=0,
            cpu_included=1,
            cpu_max=2,
            cpu_step=1,
            price_per_cpu_step_cents=0,
            slots_included=8,
            slots_max=16,
            slots_step=1,
            price_per_slot_step_cents=0,
            node_id=None,
            artwork_mode="none",
            active=True,
        ),
        actor_id=owner_user.id,
    )

    # Bestellung 1 (unpinned, 2048 MB) im Checkout -> 2048 MB noch auf node_online frei
    o1 = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 2048, "cpu": 1, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    )
    assert o1.status_code == 200
    monkeypatch.setattr(
        stripe_service,
        "create_checkout_session",
        lambda order, _item, **_kw: (f"cs_pool_{order.id}", "https://stripe.test/pool"),
    )
    assert (
        client.post(
            f"/api/shop/orders/{o1.json()['id']}/checkout",
            cookies=user_cookies,
            headers=_csrf_headers(user_cookies),
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        ).status_code
        == 200
    )

    # Genug Platz fuer genau eine zweite 2048-MB-Bestellung (2048 + 2048 <= 4096)
    avail_ok = node_placement_service.check_plan_availability(db, plan, ram_mb=2048, cpu_cores=1)
    assert avail_ok.available is True, avail_ok

    # Bestellung 2 ebenfalls reservieren -> danach muss eine dritte 2048-MB-Anfrage scheitern
    o2 = client.post(
        "/api/shop/orders",
        json={"plan_id": plan.id, "ram_mb": 2048, "cpu": 1, "slots": 8, "months": 1},
        cookies=user_cookies,
        headers=_csrf_headers(user_cookies),
    )
    assert o2.status_code == 200
    assert (
        client.post(
            f"/api/shop/orders/{o2.json()['id']}/checkout",
            cookies=user_cookies,
            headers=_csrf_headers(user_cookies),
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        ).status_code
        == 200
    )
    avail_full = node_placement_service.check_plan_availability(db, plan, ram_mb=2048, cpu_cores=1)
    assert avail_full.available is False
    assert avail_full.reason == "insufficient_node_ram"

    # Unbezahlte Checkout-Bestellungen duerfen bezahltes Provisioning (include_pending_checkouts=False) nicht blockieren
    cands, err = node_placement_service.find_candidate_nodes(
        db,
        ram_mb=2048,
        cpu_percent=100,
        shop_only=True,
        include_pending_checkouts=False,
    )
    assert err is None
    assert [n.id for n in cands] == [node_online.id]
