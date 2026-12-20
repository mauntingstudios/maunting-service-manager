"""Reproduktions- und Regressionstests fuer Logik-Review Block 4 (#5, #9, #12)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    Server,
    ShopAddon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    User,
)
from services import (
    domain_quota_service,
    hoster_service_lifecycle,
    monitoring_quota_service,
    role_service,
    shop_fulfillment_service,
    shop_server_apply_service,
    shop_slot_service,
)
from services.ai_action_errors import AiActionStateError
from services.ai_proposals import user_proposals
from services.ai_proposals.base import _AusfuehrungsRahmen
from services.panel_settings_service import PanelSettingsService


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _set_setting(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _reset_settings(db: Session):
    yield
    _set_setting(db, "passes_enabled", "true")


def _make_order_and_item(
    db: Session,
    user: User,
    *,
    kind: str,
    name: str,
    slots: int | None = None,
    addon_id: int | None = None,
    server_id: int | None = None,
    game_type: str | None = None,
) -> tuple[ShopOrder, ShopOrderItem]:
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8]}",
        user_id=user.id,
        status="paid",
        currency="EUR",
        billing_interval="month",
        months=1,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
        payment_provider="demo",
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind=kind,
        game_type=game_type or ("palworld" if kind == "server" else "addon"),
        addon_id=addon_id,
        server_id=server_id,
        name=name,
        quantity=1,
        unit_price_cents=119,
        tax_rate_percent=19,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
        slots=slots,
    )
    db.add(item)
    db.flush()
    return order, item


def _attach_addon_entitlement(
    db: Session,
    user: User,
    addon: ShopAddon,
    *,
    server_id: int | None = None,
) -> ShopEntitlement:
    order, item = _make_order_and_item(
        db,
        user,
        kind="addon",
        name=addon.name,
        addon_id=addon.id,
        server_id=server_id,
    )
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="addon",
        addon_id=addon.id,
        server_id=server_id,
        label=addon.name,
        status="active",
    )
    db.add(ent)
    db.commit()
    db.refresh(ent)
    return ent


# ── Fund 5: Slot-Add-ons nicht doppelt zaehlen ─────────────────────────────


def test_reconcile_slots_without_server_entitlement_adds_and_removes_extras_without_growth(
    db: Session, regular_user: User
) -> None:
    server = Server(
        name=f"slot-no-ent-{uuid4().hex[:6]}",
        game_type="palworld",
        install_dir=f"/tmp/slot-no-ent-{uuid4().hex[:6]}",
        status="stopped",
    )
    db.add(server)
    db.commit()
    db.refresh(server)

    # 20 Basis-Slots direkt konfiguriert (ohne Server-Vertrag)
    shop_slot_service.apply_server_slots(db, server, 20)
    db.commit()

    addon5 = ShopAddon(
        slug=f"slots5-{uuid4().hex[:8]}",
        name="+5 Slots",
        category="slots",
        scope="server",
        price_cents=199,
        currency="EUR",
        billing_interval="month",
        tax_rate_percent=19,
        extra_slots=5,
        active=True,
    )
    addon3 = ShopAddon(
        slug=f"slots3-{uuid4().hex[:8]}",
        name="+3 Slots",
        category="slots",
        scope="server",
        price_cents=149,
        currency="EUR",
        billing_interval="month",
        tax_rate_percent=19,
        extra_slots=3,
        active=True,
    )
    db.add_all([addon5, addon3])
    db.commit()

    # 1. +5 Add-on kommt dazu -> 20 + 5 = 25, mehrfacher Abgleich bleibt bei 25
    ent5 = _attach_addon_entitlement(db, regular_user, addon5, server_id=server.id)
    assert shop_slot_service.read_configured_slots(db, server) == 25

    r1 = shop_slot_service.reconcile_server_slots(db, server.id)
    r2 = shop_slot_service.reconcile_server_slots(db, server.id)
    r3 = shop_slot_service.reconcile_server_slots(db, server.id)
    db.refresh(server)

    assert r1 == {"changed": True, "slots": 25}
    assert r2 == {"changed": False, "slots": 25}
    assert r3 == {"changed": False, "slots": 25}
    assert shop_slot_service._applied_slots(db, server) == 25
    assert shop_slot_service.read_configured_slots(db, server) == 25

    # 2. Zweites +3 Add-on kommt dazu -> 20 + 8 = 28, wiederholter Abgleich stabil
    ent3 = _attach_addon_entitlement(db, regular_user, addon3, server_id=server.id)
    assert shop_slot_service.read_configured_slots(db, server) == 28
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": True,
        "slots": 28,
    }
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": False,
        "slots": 28,
    }

    # 3. Erstes +5 Add-on faellt weg -> 20 + 3 = 23
    ent5.status = "revoked"
    db.commit()
    assert shop_slot_service.read_configured_slots(db, server) == 23
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": True,
        "slots": 23,
    }
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": False,
        "slots": 23,
    }

    # 4. Zweites +3 Add-on faellt weg -> zurueck auf Basis 20
    ent3.status = "revoked"
    db.commit()
    assert shop_slot_service.read_configured_slots(db, server) == 20
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": True,
        "slots": 20,
    }
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": False,
        "slots": 20,
    }
    db.refresh(server)
    assert shop_slot_service._applied_slots(db, server) == 20
    assert shop_slot_service.read_configured_slots(db, server) == 20


def test_update_server_slots_without_entitlement_preserves_extra_and_restores_base_on_revoke(
    client: TestClient,
    owner_cookies: dict,
    regular_user: User,
    db: Session,
) -> None:
    server = Server(
        name=f"slot-admin-no-ent-{uuid4().hex[:6]}",
        game_type="palworld",
        install_dir=f"/tmp/slot-admin-no-ent-{uuid4().hex[:6]}",
        status="stopped",
    )
    db.add(server)
    db.commit()
    db.refresh(server)

    addon5 = ShopAddon(
        slug=f"slots-admin-{uuid4().hex[:8]}",
        name="+5 Slots",
        category="slots",
        scope="server",
        price_cents=199,
        currency="EUR",
        billing_interval="month",
        tax_rate_percent=19,
        extra_slots=5,
        active=True,
    )
    db.add(addon5)
    db.commit()
    ent5 = _attach_addon_entitlement(db, regular_user, addon5, server_id=server.id)

    res = client.post(
        f"/api/shop/servers/{server.id}/slots",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"slots": 16},
    )
    assert res.status_code == 200, res.text
    assert res.json()["slots"] == 21

    db.expire_all()
    fresh_server = db.get(Server, server.id)
    assert fresh_server is not None
    assert shop_slot_service.read_configured_slots(db, fresh_server) == 21
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": False,
        "slots": 21,
    }

    fresh_ent5 = db.get(ShopEntitlement, ent5.id)
    assert fresh_ent5 is not None
    fresh_ent5.status = "revoked"
    db.commit()
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": True,
        "slots": 16,
    }
    db.refresh(fresh_server)
    assert shop_slot_service._applied_slots(db, fresh_server) == 16


def test_update_server_slots_writes_base_plus_extra_and_keeps_base_on_entitlement(
    client: TestClient,
    owner_cookies: dict,
    regular_user: User,
    db: Session,
) -> None:
    server = Server(
        name=f"slot-with-ent-{uuid4().hex[:6]}",
        game_type="palworld",
        install_dir=f"/tmp/slot-with-ent-{uuid4().hex[:6]}",
        status="stopped",
    )
    db.add(server)
    db.flush()
    order, item = _make_order_and_item(
        db, regular_user, kind="plan", name="Palworld", slots=10, server_id=server.id
    )
    srv_ent = ShopEntitlement(
        user_id=regular_user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="server",
        server_id=server.id,
        label="Palworld",
        slots=10,
        status="active",
        provisioning_status="ready",
    )
    db.add(srv_ent)
    db.commit()

    addon = ShopAddon(
        slug=f"slots-ent-{uuid4().hex[:8]}",
        name="+5 Slots",
        category="slots",
        scope="server",
        price_cents=199,
        currency="EUR",
        billing_interval="month",
        tax_rate_percent=19,
        extra_slots=5,
        active=True,
    )
    db.add(addon)
    db.commit()
    _attach_addon_entitlement(db, regular_user, addon, server_id=server.id)

    res = client.post(
        f"/api/shop/servers/{server.id}/slots",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"slots": 20},
    )
    assert res.status_code == 200, res.text
    assert res.json()["slots"] == 25

    db.expire_all()
    fresh_server = db.get(Server, server.id)
    fresh_ent = db.get(ShopEntitlement, srv_ent.id)
    assert fresh_server is not None and fresh_ent is not None
    # Vertrag behaelt Basis 20, Spielconfig + Effektive Slots sind 25 (Basis + Extra)
    assert fresh_ent.slots == 20
    assert shop_slot_service._applied_slots(db, fresh_server) == 25
    assert shop_slot_service.read_configured_slots(db, fresh_server) == 25
    reconcile = shop_slot_service.reconcile_server_slots(db, server.id)
    assert reconcile["changed"] is False
    assert reconcile["slots"] == 25


def _slot_addon(db: Session, *, extra_slots: int = 5) -> ShopAddon:
    addon = ShopAddon(
        slug=f"slots-rest-{uuid4().hex[:8]}",
        name=f"+{extra_slots} Slots",
        category="slots",
        scope="server",
        price_cents=199,
        currency="EUR",
        billing_interval="month",
        tax_rate_percent=19,
        extra_slots=extra_slots,
        active=True,
    )
    db.add(addon)
    db.commit()
    db.refresh(addon)
    return addon


def test_legacy_backfill_prevents_double_count_without_server_entitlement(
    db: Session, regular_user: User
) -> None:
    """Altbestand (applied = Basis + Extra, slots_applied = Extra) zaehlt nicht doppelt."""
    server = Server(
        name=f"slot-legacy-{uuid4().hex[:6]}",
        game_type="palworld",
        install_dir=f"/tmp/slot-legacy-{uuid4().hex[:6]}",
        status="stopped",
    )
    db.add(server)
    db.commit()
    addon = _slot_addon(db, extra_slots=5)
    ent = _attach_addon_entitlement(db, regular_user, addon, server_id=server.id)
    # Zustand nach der Migration: Konfiguration enthaelt bereits 16 + 5 = 21.
    shop_slot_service.apply_server_slots(db, server, 21)
    ent.slots_applied = 5
    db.commit()

    stand = shop_slot_service.effektive_slots(db, server)
    assert stand.basis == 16
    assert stand.extra == 5
    assert stand.gesamt == 21
    assert shop_slot_service.read_configured_slots(db, server) == 21


def test_not_applied_extra_keeps_base_and_reconcile_adds_it_once(
    db: Session, regular_user: User
) -> None:
    """Basis 16, Extra 5 noch nicht angewandt -> nach Abgleich 21, stabil."""
    server = Server(
        name=f"slot-open-{uuid4().hex[:6]}",
        game_type="palworld",
        install_dir=f"/tmp/slot-open-{uuid4().hex[:6]}",
        status="stopped",
    )
    db.add(server)
    db.commit()
    addon = _slot_addon(db, extra_slots=5)
    ent = _attach_addon_entitlement(db, regular_user, addon, server_id=server.id)
    shop_slot_service.apply_server_slots(db, server, 16)
    ent.slots_applied = 0
    db.commit()

    stand = shop_slot_service.effektive_slots(db, server)
    assert stand.basis == 16
    assert stand.gesamt == 21
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": True,
        "slots": 21,
    }
    db.refresh(ent)
    assert ent.slots_applied == 5
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": False,
        "slots": 21,
    }


def test_apply_server_slots_previous_slots_ignores_unapplied_extra(
    db: Session, regular_user: User
) -> None:
    server = Server(
        name=f"slot-prev-{uuid4().hex[:6]}",
        game_type="palworld",
        install_dir=f"/tmp/slot-prev-{uuid4().hex[:6]}",
        status="stopped",
    )
    db.add(server)
    db.commit()
    addon = _slot_addon(db, extra_slots=5)
    ent = _attach_addon_entitlement(db, regular_user, addon, server_id=server.id)
    shop_slot_service.apply_server_slots(db, server, 16)
    ent.slots_applied = 0
    db.commit()

    result = shop_slot_service.apply_server_slots(db, server, 20)
    assert result["previous_slots"] == 16
    assert result["downgrade_warning"] is False


def test_sync_server_slots_locks_server_row(db: Session) -> None:
    from sqlalchemy import event

    server = Server(
        name=f"slot-lock-{uuid4().hex[:6]}",
        game_type="palworld",
        install_dir=f"/tmp/slot-lock-{uuid4().hex[:6]}",
        status="stopped",
    )
    db.add(server)
    db.commit()

    statements: list[str] = []

    def _sammeln(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", _sammeln)
    try:
        shop_slot_service.sync_server_slots(db, server, base_slots=16)
    finally:
        event.remove(engine, "before_cursor_execute", _sammeln)

    assert any("FOR UPDATE" in statement.upper() for statement in statements)


@pytest.mark.parametrize("mit_vertrag", [False, True])
def test_hoster_slots_preserve_extra_and_stay_stable(
    db: Session, regular_user: User, mit_vertrag: bool
) -> None:
    """Hoster-Aufruf schreibt Basis plus Extras und merkt sie, auch bei Altstand."""
    server = Server(
        name=f"slot-hoster-{uuid4().hex[:6]}",
        game_type="palworld",
        install_dir=f"/tmp/slot-hoster-{uuid4().hex[:6]}",
        status="stopped",
    )
    db.add(server)
    db.flush()
    if mit_vertrag:
        order, item = _make_order_and_item(
            db,
            regular_user,
            kind="plan",
            game_type="palworld",
            name="Palworld",
            slots=16,
            server_id=server.id,
        )
        db.add(
            ShopEntitlement(
                user_id=regular_user.id,
                order_id=order.id,
                order_item_id=item.id,
                kind="server",
                label="Palworld",
                slots=16,
                server_id=server.id,
                status="active",
                provisioning_status="ready",
            )
        )
    addon = _slot_addon(db, extra_slots=5)
    db.add(addon)
    db.flush()
    ent = _attach_addon_entitlement(db, regular_user, addon, server_id=server.id)
    # Altstand: die Konfiguration traegt bereits Basis + Extra, der Merker steht.
    shop_slot_service.apply_server_slots(db, server, 21)
    ent.slots_applied = 5
    db.commit()

    hoster_service_lifecycle._apply_slots_on_server(db, server.id, 16)
    db.commit()
    db.refresh(ent)
    assert shop_slot_service._applied_slots(db, server) == 21
    assert shop_slot_service.read_configured_slots(db, server) == 21
    assert ent.slots_applied == 5

    hoster_service_lifecycle._apply_slots_on_server(db, server.id, 16)
    db.commit()
    assert shop_slot_service._applied_slots(db, server) == 21
    assert shop_slot_service.read_configured_slots(db, server) == 21
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": False,
        "slots": 21,
    }

    ent.status = "revoked"
    db.commit()
    assert shop_slot_service.reconcile_server_slots(db, server.id) == {
        "changed": True,
        "slots": 16,
    }
    assert shop_slot_service._applied_slots(db, server) == 16


def test_fulfillment_slots_preserve_extra_and_stay_stable(
    db: Session, regular_user: User, owner_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fulfillment schreibt Basis plus vorhandene Extras und merkt sie."""
    from types import SimpleNamespace

    from services import server_provisioning_service
    from services.server_provisioning_service import ProvisioningResult

    server = Server(
        name=f"slot-fulfil-{uuid4().hex[:6]}",
        game_type="palworld",
        install_dir=f"/tmp/slot-fulfil-{uuid4().hex[:6]}",
        status="stopped",
    )
    db.add(server)
    db.commit()
    addon = _slot_addon(db, extra_slots=5)
    ent_addon = _attach_addon_entitlement(db, regular_user, addon, server_id=server.id)

    order, item = _make_order_and_item(
        db, regular_user, kind="plan", game_type="palworld", name="Palworld", slots=16
    )
    ent = ShopEntitlement(
        user_id=regular_user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="server",
        label="Palworld",
        slots=16,
        status="active",
        provisioning_status="pending",
    )
    db.add(ent)
    db.commit()

    monkeypatch.setattr(
        server_provisioning_service,
        "provision_server",
        lambda *args, **kwargs: ProvisioningResult(
            server=server,
            task=SimpleNamespace(id=1),
            postgres_credentials=[],
        ),
    )

    shop_fulfillment_service._sync_server_entitlement(
        db, ent, origin="system", correlation_id=str(uuid4())
    )
    db.refresh(ent)
    db.refresh(ent_addon)
    assert ent.server_id == server.id
    assert shop_slot_service._applied_slots(db, server) == 21
    assert shop_slot_service.read_configured_slots(db, server) == 21
    assert ent_addon.slots_applied == 5

    # Wiederholtes Abgleichen waechst nicht und legt nichts doppelt.
    assert shop_server_apply_service.reconcile_server(db, server.id)["changed"] is False
    assert shop_server_apply_service.reconcile_server(db, server.id)["changed"] is False
    assert shop_slot_service._applied_slots(db, server) == 21
    assert shop_slot_service.read_configured_slots(db, server) == 21


# ── Fund 9: Monitoring-Add-ons wirken auch bei Pass AUS ────────────────────


def test_monitoring_addons_apply_when_passes_disabled(
    db: Session, regular_user: User
) -> None:
    _set_setting(db, "passes_enabled", "false")
    role = role_service.create_role(
        db, f"mon-role-{uuid4().hex[:6]}", None, ["monitoring.view"], commit=True
    )
    monitoring_quota_service.upsert_role_quota(
        db,
        role.id,
        monitoring_min_interval_seconds=120,
        monitoring_max_servers=2,
        monitoring_max_endpoints=3,
        monitoring_custom_domain_enabled=False,
        monitoring_uptime_history_days=7,
        monitoring_discord_alerts_enabled=False,
    )
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()

    addon = ShopAddon(
        slug=f"mon-extra-{uuid4().hex[:8]}",
        name="Monitoring Plus",
        category="monitoring",
        scope="account",
        price_cents=499,
        currency="EUR",
        billing_interval="month",
        tax_rate_percent=19,
        extra_monitored_servers=4,
        extra_monitoring_endpoints=5,
        active=True,
    )
    db.add(addon)
    db.commit()
    _attach_addon_entitlement(db, regular_user, addon)

    quota = monitoring_quota_service.resolve(db, regular_user)
    assert quota.monitoring_max_servers == 6
    assert quota.monitoring_max_endpoints == 8


# ── Fund 12: KI-Rollenquota-Vorschlaege erkennen konkurrierende Aenderungen ─


def test_ai_role_set_rejects_concurrent_quota_change_with_revision_conflict(
    db: Session, owner_user: User
) -> None:
    _set_setting(db, "passes_enabled", "false")
    role = role_service.create_role(
        db, f"ai-quota-{uuid4().hex[:6]}", None, ["domains.manage"], commit=True
    )
    domain_quota_service.upsert_role_quota(
        db, role.id, domains_enabled=True, max_domains=2
    )
    db.commit()

    payload, _preview = user_proposals._role_set_payload(
        db,
        owner_user,
        {
            "role_id": role.id,
            "domain_quota": {"domains_enabled": True, "max_domains": 5},
        },
    )

    # Konkurrierende Aenderung durch anderen Admin zwischen Vorschlag und Ausfuehrung
    domain_quota_service.upsert_role_quota(
        db, role.id, domains_enabled=True, max_domains=4
    )
    db.commit()

    rahmen = _AusfuehrungsRahmen(
        payload=payload,
        server_id=None,
        active_user=owner_user,
        correlation_id=None,
        expected_revision=None,
        row_id=1,
        guardian=None,
        tool_name="propose_role_set",
    )
    with pytest.raises(AiActionStateError) as exc:
        user_proposals._ausfuehren_role_set(db, rahmen)
    assert str(exc.value) == "AI_ACTION_REVISION_CONFLICT"
    assert domain_quota_service.get_role_quota(db, role.id)["max_domains"] == 4


def test_ai_role_set_applies_quota_when_snapshot_unchanged(
    db: Session, owner_user: User
) -> None:
    _set_setting(db, "passes_enabled", "false")
    role = role_service.create_role(
        db, f"ai-quota-ok-{uuid4().hex[:6]}", None, ["domains.manage"], commit=True
    )
    domain_quota_service.upsert_role_quota(
        db, role.id, domains_enabled=True, max_domains=2
    )
    db.commit()

    payload, _preview = user_proposals._role_set_payload(
        db,
        owner_user,
        {
            "role_id": role.id,
            "domain_quota": {"domains_enabled": True, "max_domains": 5},
        },
    )

    rahmen = _AusfuehrungsRahmen(
        payload=payload,
        server_id=None,
        active_user=owner_user,
        correlation_id=None,
        expected_revision=None,
        row_id=1,
        guardian=None,
        tool_name="propose_role_set",
    )
    user_proposals._ausfuehren_role_set(db, rahmen)
    assert domain_quota_service.get_role_quota(db, role.id)["max_domains"] == 5
