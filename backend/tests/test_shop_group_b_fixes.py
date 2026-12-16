"""Regressionen fuer Abrechnung/Shop/Webhooks (Gruppe B).

Deckt Chargeback-Sperre samt Pass, Schutz beendeter Abos vor Reaktivierung,
Slots-Add-ons im Serverprofil, Add-on-Wechsel mit Pruefung und die
kategoriegebundene Mengenzaehlung ab.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Role,
    Server,
    ShopAddon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    ShopSubscription,
    User,
    UserPassSubscription,
)
from schemas.shop import ShopAddonUpdate, ShopAddonWrite
from services import (
    addon_quota_service,
    pass_entitlement_service,
    server_config_wishes,
    shop_addon_service,
    shop_order_service,
    shop_server_apply_service,
    shop_slot_service,
    storage_quota_service,
)
from services.panel_settings_service import PanelSettingsService
from services.shop_catalog_service import ShopConfigurationError


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user(db: Session) -> User:
    user = User(
        username=f"fixb-{uuid4().hex[:6]}",
        password_hash="x",
        is_active=True,
    )
    db.add(user)
    db.commit()
    return user


def _server(db: Session, *, game_type: str = "palworld") -> Server:
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type=game_type,
        install_dir=f"/srv/{uuid4().hex[:8]}",
    )
    db.add(server)
    db.commit()
    return server


def _besitze_server(
    db: Session, user: User, server: Server, *, slots: int = 10
) -> ShopEntitlement:
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        months=1,
        net_cents=587,
        tax_cents=112,
        gross_cents=699,
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="plan",
        game_type=server.game_type,
        name="Server",
        quantity=1,
        unit_price_cents=699,
        tax_rate_percent=19,
        net_cents=587,
        tax_cents=112,
        gross_cents=699,
        slots=slots,
        server_id=server.id,
    )
    db.add(item)
    db.flush()
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="server",
        label="Server",
        slots=slots,
        server_id=server.id,
        status="active",
        provisioning_status="ready",
    )
    db.add(ent)
    db.commit()
    return ent


def _write(**overrides) -> ShopAddonWrite:
    values = {
        "slug": f"addon-{uuid4().hex[:8]}",
        "name": "Test-Add-on",
        "category": "slots",
        "price_cents": 299,
    }
    values.update(overrides)
    return ShopAddonWrite(**values)


def _addon_entitlement(
    db: Session,
    user: User,
    addon: ShopAddon,
    *,
    server: Server | None = None,
    order: ShopOrder | None = None,
) -> tuple[ShopOrder, ShopOrderItem, ShopSubscription, ShopEntitlement]:
    if order is None:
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
        unit_price_cents=addon.price_cents,
        tax_rate_percent=addon.tax_rate_percent,
        net_cents=251,
        tax_cents=48,
        gross_cents=addon.price_cents,
        server_id=server.id if server is not None else None,
    )
    db.add(item)
    db.flush()
    sub = ShopSubscription(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        addon_id=addon.id,
        game_type=f"addon:{addon.category}",
        name=addon.name,
        status="active",
        billing_interval="month",
        billing_mode="prepaid",
        monthly_gross_cents=addon.price_cents,
        tax_rate_percent=addon.tax_rate_percent,
        current_period_end=_now() + timedelta(days=30),
    )
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="addon",
        label=addon.name,
        addon_id=addon.id,
        role_id=addon.role_id,
        server_id=server.id if server is not None else None,
        slots=addon.extra_slots,
        status="active",
        provisioning_status="ready",
    )
    db.add_all([sub, ent])
    db.commit()
    return order, item, sub, ent


def _pass_setup(
    db: Session, user: User
) -> tuple[ShopOrder, ShopSubscription, UserPassSubscription]:
    pass_entitlement_service.ensure_default_pass_plans(db)
    # Panel-Einstellungen ueber die Test-Sitzung laden: sonst oeffnet der
    # Webhook-Pfad fuer den Stripe-Schluessel eine zweite Session auf der
    # geteilten StaticPool-Verbindung und schliesst sie (Rollback).
    PanelSettingsService.get("passes_enabled", "true", db=db)
    plan = (
        db.query(PassPlan)
        .filter(PassPlan.is_default_free.is_(False), PassPlan.active.is_(True))
        .order_by(PassPlan.id.asc())
        .first()
    )
    assert plan is not None
    now = _now()
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        months=1,
        net_cents=756,
        tax_cents=143,
        gross_cents=899,
        payment_provider="stripe",
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="pass",
        game_type=f"pass:{plan.slug}",
        name=plan.name,
        quantity=1,
        unit_price_cents=899,
        tax_rate_percent=19,
        net_cents=756,
        tax_cents=143,
        gross_cents=899,
    )
    db.add(item)
    db.flush()
    sub = ShopSubscription(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        game_type=f"pass:{plan.slug}",
        name=plan.name,
        status="active",
        billing_interval="month",
        billing_mode="subscription",
        monthly_gross_cents=899,
        tax_rate_percent=19,
        provider_reference="sub_pass_fixb",
        started_at=now,
        current_period_end=now + timedelta(days=30),
    )
    db.add(sub)
    db.flush()
    pass_sub = UserPassSubscription(
        user_id=user.id,
        plan_id=plan.id,
        status="active",
        source="stripe",
        billing_interval="month",
        order_id=order.id,
        shop_subscription_id=sub.id,
        provider_reference="sub_pass_fixb",
        started_at=now,
        current_period_end=now + timedelta(days=30),
    )
    db.add(pass_sub)
    db.commit()
    return order, sub, pass_sub


def _dispute_event(
    order: ShopOrder, *, event_id: str, typ: str, status: str | None = None
) -> dict:
    obj: dict = {"id": f"dp_{uuid4().hex[:8]}", "metadata": {"order_id": str(order.id)}}
    if status is not None:
        obj["status"] = status
    return {"id": event_id, "type": typ, "data": {"object": obj}}


def test_chargeback_sperrt_pass_und_updated_hebt_sperre_nicht_auf(
    db: Session,
) -> None:
    user = _user(db)
    order, sub, pass_sub = _pass_setup(db, user)

    shop_order_service.handle_payment_event(
        db,
        _dispute_event(
            order,
            event_id="evt_dispute_created_fixb",
            typ="charge.dispute.created",
        ),
    )
    db.commit()
    db.refresh(sub)
    db.refresh(pass_sub)
    assert sub.dispute_open is True
    assert sub.status == "past_due"
    assert pass_sub.status == "past_due"

    # customer.subscription.updated auf active hebt die Sperre nicht auf.
    shop_order_service.handle_payment_event(
        db,
        {
            "id": "evt_sub_updated_fixb",
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_pass_fixb",
                    "status": "active",
                    "cancel_at_period_end": False,
                }
            },
        },
    )
    db.commit()
    db.refresh(sub)
    db.refresh(pass_sub)
    assert sub.dispute_open is True
    assert sub.status == "past_due"
    assert pass_sub.status == "past_due"

    # Auch eine spaete Rechnung hebt die Sperre nicht auf.
    shop_order_service.handle_payment_event(
        db,
        {
            "id": "evt_invoice_during_dispute_fixb",
            "type": "invoice.paid",
            "data": {
                "object": {
                    "id": "in_dispute_fixb",
                    "subscription": "sub_pass_fixb",
                    "billing_reason": "subscription_cycle",
                    "lines": {
                        "data": [
                            {"period": {"end": int((_now() + timedelta(days=60)).timestamp())}}
                        ]
                    },
                }
            },
        },
    )
    db.commit()
    db.refresh(sub)
    db.refresh(pass_sub)
    assert sub.status == "past_due"
    assert pass_sub.status == "past_due"

    # Gewonnener Dispute hebt die Sperre auf und aktiviert das Abo wieder.
    shop_order_service.handle_payment_event(
        db,
        _dispute_event(
            order,
            event_id="evt_dispute_won_fixb",
            typ="charge.dispute.closed",
            status="won",
        ),
    )
    db.commit()
    db.refresh(sub)
    db.refresh(pass_sub)
    assert sub.dispute_open is False
    assert sub.status == "active"
    assert pass_sub.status == "active"


def test_verlorener_chargeback_widerruft_pass(db: Session) -> None:
    user = _user(db)
    order, sub, pass_sub = _pass_setup(db, user)

    shop_order_service.handle_payment_event(
        db,
        _dispute_event(
            order,
            event_id="evt_dispute_created_lost_fixb",
            typ="charge.dispute.created",
        ),
    )
    db.commit()
    shop_order_service.handle_payment_event(
        db,
        _dispute_event(
            order,
            event_id="evt_dispute_lost_fixb",
            typ="charge.dispute.closed",
            status="lost",
        ),
    )
    db.commit()
    db.refresh(order)
    db.refresh(sub)
    db.refresh(pass_sub)
    assert sub.dispute_open is False
    assert sub.status == "cancelled"
    assert pass_sub.status == "cancelled"
    assert order.status == "refunded"


def test_beendetes_abo_wird_nicht_durch_webhook_reaktiviert(db: Session) -> None:
    user = _user(db)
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
        game_type="palworld",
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
    sub = ShopSubscription(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        game_type="palworld",
        name="Tarif",
        status="cancelled",
        billing_interval="month",
        billing_mode="subscription",
        monthly_gross_cents=119,
        tax_rate_percent=19,
        provider_reference="sub_alt_fixb",
        current_period_end=_now() + timedelta(days=30),
    )
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="server",
        label="Server",
        status="revoked",
        provisioning_status="revoked",
    )
    db.add_all([sub, ent])
    db.commit()

    shop_order_service.handle_payment_event(
        db,
        {
            "id": "evt_invoice_alt_fixb",
            "type": "invoice.paid",
            "data": {"object": {"id": "in_alt_fixb", "subscription": "sub_alt_fixb"}},
        },
    )
    shop_order_service.handle_payment_event(
        db,
        {
            "id": "evt_sub_alt_fixb",
            "type": "customer.subscription.updated",
            "data": {"object": {"id": "sub_alt_fixb", "status": "active"}},
        },
    )
    db.commit()
    db.refresh(sub)
    db.refresh(ent)
    assert sub.status == "cancelled"
    assert ent.status == "revoked"


def test_slots_addon_wird_beim_kauf_in_serverkonfiguration_geschrieben(
    db: Session,
) -> None:
    owner = _user(db)
    server = _server(db, game_type="palworld")
    _besitze_server(db, owner, server, slots=10)
    shop_slot_service.apply_server_slots(db, server, 10)
    addon = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=8), actor_id=owner.id
    )
    _order, _item, _sub, ent = _addon_entitlement(db, owner, addon, server=server)

    shop_server_apply_service.reconcile_server(db, server.id)

    assert shop_slot_service.read_configured_slots(db, server) == 18
    wishes = server_config_wishes.lese(server.config_wishes_json)
    assert [w.wert for w in wishes if w.schluessel == "ServerPlayerMaxNum"] == ["18"]

    ent.status = "revoked"
    db.commit()
    shop_server_apply_service.reconcile_server(db, server.id)

    assert shop_slot_service.read_configured_slots(db, server) == 10
    wishes = server_config_wishes.lese(server.config_wishes_json)
    assert [w.wert for w in wishes if w.schluessel == "ServerPlayerMaxNum"] == ["10"]


def test_extra_slots_zaehlen_trotz_gesetztem_config_wunsch(db: Session) -> None:
    owner = _user(db)
    server = _server(db, game_type="palworld")
    _besitze_server(db, owner, server, slots=10)
    shop_slot_service.apply_server_slots(db, server, 10)
    addon = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=5), actor_id=owner.id
    )
    _addon_entitlement(db, owner, addon, server=server)

    assert shop_slot_service.read_configured_slots(db, server) == 15


def test_addon_wechsel_prueft_art_und_umfang(db: Session) -> None:
    owner = _user(db)
    server = _server(db, game_type="palworld")
    _besitze_server(db, owner, server, slots=10)
    slot_addon = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=4), actor_id=owner.id
    )
    ai_addon = shop_addon_service.create_addon(
        db, _write(category="ai_quota", extra_ai_tokens=50_000), actor_id=owner.id
    )
    _order, _item, sub, ent = _addon_entitlement(db, owner, slot_addon, server=server)

    with pytest.raises(shop_addon_service.ShopAddonSwitchError):
        shop_addon_service.switch_addon_subscription(db, owner, sub.id, ai_addon.id)

    db.refresh(ent)
    assert ent.addon_id == slot_addon.id
    assert ent.server_id == server.id


def test_addon_wechsel_auf_slots_addon_schreibt_serverkonfiguration(
    db: Session,
) -> None:
    owner = _user(db)
    server = _server(db, game_type="palworld")
    _besitze_server(db, owner, server, slots=10)
    shop_slot_service.apply_server_slots(db, server, 10)
    klein = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=4, price_cents=299), actor_id=owner.id
    )
    gross = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=8, price_cents=299), actor_id=owner.id
    )
    _order, _item, sub, ent = _addon_entitlement(db, owner, klein, server=server)

    antwort = shop_addon_service.switch_addon_subscription(
        db, owner, sub.id, gross.id
    )

    assert antwort.new_addon_id == gross.id
    db.refresh(ent)
    assert ent.addon_id == gross.id
    assert ent.server_id == server.id
    assert shop_slot_service.read_configured_slots(db, server) == 18
    wishes = server_config_wishes.lese(server.config_wishes_json)
    assert [w.wert for w in wishes if w.schluessel == "ServerPlayerMaxNum"] == ["18"]


def test_fremde_mengenfelder_zaehlen_nicht(db: Session) -> None:
    user = _user(db)
    role = Role(name=f"rolle-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.commit()
    role_addon = ShopAddon(
        slug=f"rolle-{uuid4().hex[:8]}",
        name="Rolle",
        category="role",
        price_cents=299,
        role_id=role.id,
        extra_ai_tokens=100_000,
        extra_vault_mb=2048,
    )
    db.add(role_addon)
    db.commit()
    _addon_entitlement(db, user, role_addon)

    rows = addon_quota_service.account_rows(db, user.id)
    assert sum(
        row.extra_ai_tokens_day + row.extra_ai_tokens_month + row.extra_vault_mb
        for row in rows
    ) == 0

    server = _server(db)
    disk_addon = ShopAddon(
        slug=f"disk-{uuid4().hex[:8]}",
        name="Platte",
        category="disk",
        price_cents=299,
        extra_storage_mb=2048,
        extra_slots=9,
        extra_backups=7,
    )
    db.add(disk_addon)
    db.commit()
    _addon_entitlement(db, user, disk_addon, server=server)

    eigen = storage_quota_service.resolve_server(db, server.id)
    assert (eigen.slots, eigen.disk_mb, eigen.backups) == (0, 2048, 0)


def test_update_addon_leert_alte_mengen_beim_kategoriewechsel(db: Session) -> None:
    owner = _user(db)
    addon = shop_addon_service.create_addon(
        db,
        _write(category="ai_quota", extra_ai_tokens=100_000),
        actor_id=owner.id,
    )

    updated = shop_addon_service.update_addon(
        db,
        addon,
        ShopAddonUpdate(category="vault", extra_vault_mb=2048),
        actor_id=owner.id,
    )

    assert updated.extra_ai_tokens is None
    assert updated.extra_vault_mb == 2048
    assert updated.scope == "account"

    with pytest.raises(ShopConfigurationError):
        shop_addon_service.update_addon(
            db,
            updated,
            ShopAddonUpdate(extra_ai_tokens=5000),
            actor_id=owner.id,
        )

    role = Role(name=f"rolle-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.commit()
    role_addon = shop_addon_service.create_addon(
        db, _write(category="role", role_id=role.id), actor_id=owner.id
    )
    switched = shop_addon_service.update_addon(
        db,
        role_addon,
        ShopAddonUpdate(category="slots", extra_slots=4),
        actor_id=owner.id,
    )
    assert switched.role_id is None
    assert switched.scope == "server"
