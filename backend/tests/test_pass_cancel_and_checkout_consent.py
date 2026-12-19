"""Tests für Pass-Kündigung, Reaktivierung, Ablauf und Widerrufsverzicht vor Checkout."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    CosmeticItem,
    PassPlan,
    PassPlanCosmetic,
    Role,
    RolePermission,
    ShopOrder,
    ShopOrderItem,
    ShopPlan,
    ShopSubscription,
    User,
    UserCosmetic,
    UserPassSubscription,
    UserRole,
)
from services import (
    _billing_helpers,
    pass_entitlement_service,
    pass_service,
    role_service,
    shop_order_service,
    stripe_service,
    stripe_settings_service,
)
from services.auth_service import AuthService
from services.panel_settings_service import PanelSettingsService


def _login(client: TestClient, username: str, password: str) -> tuple[dict, str]:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": password, "otp_code": None},
    )
    assert resp.status_code == 200, resp.text
    cookies = dict(resp.cookies)
    return cookies, cookies.get("__Secure-csrf_token") or ""


def _make_user(
    db: Session,
    *,
    perms: tuple[str, ...] = ("passes.use",),
) -> tuple[User, str, Role]:
    uname = f"passc_{uuid4().hex[:6]}"
    pw = "PassTest123!"
    user = AuthService.create_user(db, uname, f"{uname}@test.de", pw)
    user.email_verified = True
    own_role = Role(name=f"own-{uuid4().hex[:6]}", is_system=False)
    db.add(own_role)
    db.flush()
    for key in perms:
        db.add(RolePermission(role_id=own_role.id, permission_key=key))
    db.flush()
    role_service.set_user_roles(db, user, [own_role.id])
    db.commit()
    db.refresh(user)
    return user, pw, own_role


def _enable_passes_and_stripe(db: Session) -> None:
    PanelSettingsService.set("passes_enabled", "true", db=db)
    PanelSettingsService.invalidate_cache()
    stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
    stripe_settings_service.set_webhook_secret("whsec_test_placeholder_not_real")
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()


def _create_stripe_pass_pair(
    db: Session,
    user: User,
    plan: PassPlan,
    *,
    period_end: datetime,
    provider_ref: str,
    cancel_at_period_end: bool = False,
) -> tuple[ShopOrder, ShopSubscription, UserPassSubscription]:
    order = ShopOrder(
        number=f"PASS-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        currency="EUR",
        billing_interval="month",
        billing_mode="subscription",
        months=1,
        net_cents=839,
        tax_cents=160,
        gross_cents=999,
        payment_provider="stripe",
        payment_reference=f"cs_{uuid4().hex[:10]}",
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="pass",
        game_type=f"pass:{plan.id}",
        name=f"Maunting Pass – {plan.name}",
        quantity=1,
        unit_price_cents=999,
        tax_rate_percent=19,
        net_cents=839,
        tax_cents=160,
        gross_cents=999,
    )
    db.add(item)
    db.flush()
    shop_sub = ShopSubscription(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        game_type=f"pass:{plan.id}",
        name=f"Maunting Pass – {plan.name}",
        status="active",
        billing_interval="month",
        billing_mode="subscription",
        monthly_gross_cents=999,
        tax_rate_percent=19,
        current_period_end=period_end,
        provider_reference=provider_ref,
        cancel_at_period_end=cancel_at_period_end,
    )
    db.add(shop_sub)
    db.flush()
    pass_sub = UserPassSubscription(
        user_id=user.id,
        plan_id=plan.id,
        status="active",
        source="stripe",
        billing_interval="month",
        order_id=order.id,
        shop_subscription_id=shop_sub.id,
        provider_reference=provider_ref,
        current_period_end=period_end,
        cancel_at_period_end=cancel_at_period_end,
    )
    db.add(pass_sub)
    db.commit()
    db.refresh(order)
    db.refresh(shop_sub)
    db.refresh(pass_sub)
    return order, shop_sub, pass_sub


def _make_cosmetic_for_plan(db: Session, plan: PassPlan) -> CosmeticItem:
    tag = uuid4().hex[:6]
    item = CosmeticItem(
        slug=f"pass-frame-{tag}",
        title="Pass Rahmen",
        kind="avatar_frame",
        file_name=f"{tag}.webp",
        static_file_name=f"{tag}_s.webp",
        width=256,
        height=256,
        is_animated=False,
        shop_enabled=True,
        price_cents=299,
        currency="EUR",
        active=True,
    )
    db.add(item)
    db.flush()
    db.add(PassPlanCosmetic(plan_id=plan.id, cosmetic_id=item.id, keep_on_end=False))
    db.commit()
    db.refresh(item)
    return item


def test_pass_cancel_durchgehend_und_ablauf_entzieht_nur_pass_leistungen(
    client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_passes_and_stripe(db)
    user, pw, own_role = _make_user(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    cosmetic = _make_cosmetic_for_plan(db, pro)
    period_end = datetime.now(timezone.utc) + timedelta(days=14)
    _, shop_sub, pass_sub = _create_stripe_pass_pair(
        db, user, pro, period_end=period_end, provider_ref="sub_e2e_cancel"
    )
    user.equipped_frame_id = cosmetic.id
    db.commit()
    pass_entitlement_service.reconcile_user_after_pass_change(db, user.id, reason="setup")
    db.commit()

    calls: list[str] = []
    monkeypatch.setattr(
        pass_service.stripe_service,
        "cancel_subscription_at_period_end",
        lambda ref: calls.append(ref) or {"id": ref, "cancel_at_period_end": True},
    )

    cookies, csrf = _login(client, user.username, pw)
    resp = client.post(
        "/api/passes/cancel",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 200, resp.text
    assert calls == ["sub_e2e_cancel"]
    data = resp.json()
    assert data["cancel_at_period_end"] is True
    assert data["can_cancel"] is False
    assert data["can_reactivate"] is True

    db.refresh(pass_sub)
    db.refresh(shop_sub)
    assert pass_sub.cancel_at_period_end is True
    assert shop_sub.cancel_at_period_end is True

    # Vor Ablauf bleibt alles voll nutzbar, kein Entzug.
    assert (
        pass_service.expire_due_pass_subscriptions(db, now=period_end - timedelta(minutes=1))
        == 0
    )
    assert pass_entitlement_service.get_effective_pass_plan(db, user).id == pro.id
    db.refresh(user)
    assert user.equipped_frame_id == cosmetic.id

    # Am/nach Periodenende läuft das gekündigte Abo sofort aus (keine 24h-Gnadenfrist).
    assert (
        pass_service.expire_due_pass_subscriptions(db, now=period_end + timedelta(minutes=1))
        == 1
    )
    db.refresh(pass_sub)
    db.refresh(user)
    assert pass_sub.status == "expired"
    assert pass_entitlement_service.get_effective_pass_plan(db, user).id == free.id
    assert user.equipped_frame_id is None
    active_pass_cosmetic = (
        db.query(UserCosmetic)
        .filter(
            UserCosmetic.user_id == user.id,
            UserCosmetic.cosmetic_id == cosmetic.id,
            UserCosmetic.revoked_at.is_(None),
        )
        .first()
    )
    assert active_pass_cosmetic is None
    # Eigene Rollen bleiben vollständig unberührt.
    assert (
        db.query(UserRole)
        .filter(UserRole.user_id == user.id, UserRole.role_id == own_role.id)
        .first()
        is not None
    )


def test_stripe_24h_sonderregel_bei_ungekuendigtem_abo(db: Session) -> None:
    _enable_passes_and_stripe(db)
    user, _, _ = _make_user(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    period_end = datetime.now(timezone.utc) - timedelta(hours=2)
    _, _, active_sub = _create_stripe_pass_pair(
        db,
        user,
        pro,
        period_end=period_end,
        provider_ref="sub_24h_keep",
        cancel_at_period_end=False,
    )

    # Ohne Kündigung wartet der Job bis 24h nach period_end auf invoice.paid.
    assert (
        pass_service.expire_due_pass_subscriptions(db, now=period_end + timedelta(hours=12))
        == 0
    )
    db.refresh(active_sub)
    assert active_sub.status == "active"

    # Nach Ablauf der 24h verfällt es.
    assert (
        pass_service.expire_due_pass_subscriptions(db, now=period_end + timedelta(hours=25))
        == 1
    )
    db.refresh(active_sub)
    assert active_sub.status == "expired"


def test_stripe_fehler_bei_kuendigung_laesst_abo_aktiv(
    client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_passes_and_stripe(db)
    user, pw, _ = _make_user(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    period_end = datetime.now(timezone.utc) + timedelta(days=10)
    _, shop_sub, pass_sub = _create_stripe_pass_pair(
        db, user, pro, period_end=period_end, provider_ref="sub_cancel_fail"
    )

    def _boom(_ref: str) -> dict:
        raise stripe_service.StripeError("stripe unavailable")

    monkeypatch.setattr(pass_service.stripe_service, "cancel_subscription_at_period_end", _boom)

    cookies, csrf = _login(client, user.username, pw)
    resp = client.post("/api/passes/cancel", cookies=cookies, headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 400, resp.text
    db.refresh(pass_sub)
    db.refresh(shop_sub)
    assert pass_sub.status == "active"
    assert pass_sub.cancel_at_period_end is False
    assert shop_sub.cancel_at_period_end is False


def test_reaktivierung_und_updated_webhook(
    client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_passes_and_stripe(db)
    user, pw, _ = _make_user(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    period_end = datetime.now(timezone.utc) + timedelta(days=15)
    _, shop_sub, pass_sub = _create_stripe_pass_pair(
        db,
        user,
        pro,
        period_end=period_end,
        provider_ref="sub_reactivate_1",
        cancel_at_period_end=True,
    )

    called: list[str] = []
    monkeypatch.setattr(
        pass_service.stripe_service,
        "reactivate_subscription",
        lambda ref: called.append(ref) or {"id": ref, "cancel_at_period_end": False},
    )

    cookies, csrf = _login(client, user.username, pw)
    resp = client.post("/api/passes/reactivate", cookies=cookies, headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 200, resp.text
    assert called == ["sub_reactivate_1"]
    assert resp.json()["cancel_at_period_end"] is False

    # Nachfolgender updated-Webhook spiegelt den aktiven Stand ohne Kündigung.
    shop_order_service.handle_payment_event(
        db,
        {
            "id": f"evt_upd_{uuid4().hex[:8]}",
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_reactivate_1",
                    "status": "active",
                    "cancel_at_period_end": False,
                    "current_period_end": int((period_end + timedelta(days=30)).timestamp()),
                }
            },
        },
    )
    db.refresh(shop_sub)
    db.refresh(pass_sub)
    assert shop_sub.status == "active"
    assert shop_sub.cancel_at_period_end is False
    assert pass_sub.status == "active"
    assert pass_sub.cancel_at_period_end is False


def test_subscription_deleted_vor_periodenende_reconcilt_sofort(db: Session) -> None:
    """Dokumentiert und prüft die aktuelle Policy: deleted beendet sofort mit Reconcile."""
    _enable_passes_and_stripe(db)
    user, _, own_role = _make_user(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    cosmetic = _make_cosmetic_for_plan(db, pro)
    period_end = datetime.now(timezone.utc) + timedelta(days=20)
    _, shop_sub, pass_sub = _create_stripe_pass_pair(
        db,
        user,
        pro,
        period_end=period_end,
        provider_ref="sub_early_del",
        cancel_at_period_end=True,
    )
    user.equipped_frame_id = cosmetic.id
    db.commit()
    pass_entitlement_service.reconcile_user_after_pass_change(db, user.id, reason="setup")
    db.commit()

    shop_order_service.handle_payment_event(
        db,
        {
            "id": f"evt_del_{uuid4().hex[:8]}",
            "type": "customer.subscription.deleted",
            "data": {"object": {"id": "sub_early_del", "status": "canceled"}},
        },
    )
    db.refresh(shop_sub)
    db.refresh(pass_sub)
    db.refresh(user)
    assert shop_sub.status == "cancelled"
    assert pass_sub.status == "cancelled"
    assert pass_entitlement_service.get_effective_pass_plan(db, user).id == free.id
    assert user.equipped_frame_id is None
    assert (
        db.query(UserRole)
        .filter(UserRole.user_id == user.id, UserRole.role_id == own_role.id)
        .first()
        is not None
    )


def test_checkout_verlangt_beide_widerrufsbestaetigungen_fuer_pass_shop_und_cosmetic(
    client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_passes_and_stripe(db)
    user, pw, _ = _make_user(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    cosmetic = _make_cosmetic_for_plan(db, pro)

    shop_plan = ShopPlan(
        game_type="palworld",
        name=f"Palworld Consent {uuid4().hex[:6]}",
        price_cents=699,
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
        slots_max=16,
        slots_step=1,
        price_per_slot_step_cents=50,
        artwork_mode="none",
        active=True,
    )
    db.add(shop_plan)
    db.commit()

    monkeypatch.setattr(
        stripe_service,
        "create_checkout_session",
        lambda *_a, **_kw: ("cs_consent_ok", "https://checkout.stripe.com/c/pay/cs_consent_ok"),
    )
    monkeypatch.setattr(
        "services.node_placement_service.check_plan_availability",
        lambda *_a, **_kw: type("Avail", (), {"available": True})(),
    )

    cookies, csrf = _login(client, user.username, pw)

    # 1. Pass-Checkout: fehlt eine oder beide -> 422, keine Order gespeichert.
    for payload_flags in (
        {},
        {"confirm_immediate_execution": True, "confirm_withdrawal_loss": False},
        {"confirm_immediate_execution": False, "confirm_withdrawal_loss": True},
    ):
        res = client.post(
            "/api/passes/checkout",
            cookies=cookies,
            headers={"X-CSRF-Token": csrf},
            json={
                "plan_id": pro.id,
                "billing_interval": "month",
                "buyer_email": "kunde@example.invalid",
                **payload_flags,
            },
        )
        assert res.status_code == 422, res.text

    pass_ok = client.post(
        "/api/passes/checkout",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={
            "plan_id": pro.id,
            "billing_interval": "month",
            "buyer_email": "kunde@example.invalid",
            "confirm_immediate_execution": True,
            "confirm_withdrawal_loss": True,
        },
    )
    assert pass_ok.status_code == 200, pass_ok.text
    pass_order = db.get(ShopOrder, pass_ok.json()["order_id"])
    assert pass_order is not None
    assert pass_order.withdrawal_immediate_consent_at is not None
    assert (
        pass_order.withdrawal_consent_text_version
        == _billing_helpers.WITHDRAWAL_CONSENT_TEXT_VERSION
    )

    # 2. Shop-Checkout: Order anlegen, /checkout ohne beide Bestätigungen -> 422.
    order_res = client.post(
        "/api/shop/orders",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={"plan_id": shop_plan.id, "months": 1},
    )
    assert order_res.status_code == 200, order_res.text
    shop_order_id = order_res.json()["id"]

    for flags in (
        {},
        {"confirm_immediate_execution": True},
        {"confirm_withdrawal_loss": True},
    ):
        bad = client.post(
            f"/api/shop/orders/{shop_order_id}/checkout",
            cookies=cookies,
            headers={"X-CSRF-Token": csrf},
            json=flags,
        )
        assert bad.status_code == 422, bad.text

    shop_ok = client.post(
        f"/api/shop/orders/{shop_order_id}/checkout",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={
            "confirm_immediate_execution": True,
            "confirm_withdrawal_loss": True,
        },
    )
    assert shop_ok.status_code == 200, shop_ok.text
    shop_order = db.get(ShopOrder, shop_order_id)
    assert shop_order is not None
    assert shop_order.withdrawal_immediate_consent_at is not None
    assert (
        shop_order.withdrawal_consent_text_version
        == _billing_helpers.WITHDRAWAL_CONSENT_TEXT_VERSION
    )

    # 3. Kosmetik-Checkout: ohne beide abgelehnt (400), mit beiden gespeichert.
    cosm_bad = client.post(
        f"/api/cosmetics/{cosmetic.id}/checkout",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": False},
    )
    assert cosm_bad.status_code == 400, cosm_bad.text

    cosm_ok = client.post(
        f"/api/cosmetics/{cosmetic.id}/checkout",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={
            "confirm_immediate_execution": True,
            "confirm_withdrawal_loss": True,
        },
    )
    assert cosm_ok.status_code == 200, cosm_ok.text
    cosm_order = db.get(ShopOrder, cosm_ok.json()["order_id"])
    assert cosm_order is not None
    assert cosm_order.withdrawal_immediate_consent_at is not None
    assert (
        cosm_order.withdrawal_consent_text_version
        == _billing_helpers.WITHDRAWAL_CONSENT_TEXT_VERSION
    )


def test_shop_immediate_cancel_synchronisiert_pass_abo(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_passes_and_stripe(db)
    user, _, own_role = _make_user(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    cosmetic = _make_cosmetic_for_plan(db, pro)
    period_end = datetime.now(timezone.utc) + timedelta(days=14)
    _, shop_sub, pass_sub = _create_stripe_pass_pair(
        db, user, pro, period_end=period_end, provider_ref="sub_pass_imm_cancel"
    )
    user.equipped_frame_id = cosmetic.id
    db.commit()
    pass_entitlement_service.reconcile_user_after_pass_change(db, user.id, reason="setup")
    db.commit()

    imm_calls: list[str] = []
    monkeypatch.setattr(
        stripe_service,
        "cancel_subscription_immediately",
        lambda ref: imm_calls.append(ref) or {"id": ref, "status": "canceled"},
    )

    updated = shop_order_service.cancel_subscription(
        db,
        shop_sub,
        actor_user_id=user.id,
        deletion_mode="immediate",
    )
    assert updated.status == "cancelled"
    assert imm_calls == ["sub_pass_imm_cancel"]

    db.refresh(pass_sub)
    db.refresh(user)
    assert pass_sub.status == "cancelled"
    assert pass_sub.cancel_at_period_end is True
    assert pass_entitlement_service.get_effective_pass_plan(db, user).id == free.id
    assert user.equipped_frame_id is None
    assert (
        db.query(UserRole)
        .filter(UserRole.user_id == user.id, UserRole.role_id == own_role.id)
        .first()
        is not None
    )


def test_demo_zahlung_speichert_widerrufsnachweis_nach_stripe_409_und_blockt_ohne_bestaetigung(
    client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    PanelSettingsService.set("shop_enabled", "true", db=db)
    PanelSettingsService.invalidate_cache()
    # Stripe bewusst NICHT konfiguriert -> 409 bei /checkout, danach Demo-Zahlung.
    monkeypatch.setattr(stripe_settings_service, "configured", lambda: False)

    def _raise_not_configured(*_a, **_kw):
        raise stripe_service.StripeNotConfigured("Stripe nicht konfiguriert")

    monkeypatch.setattr(stripe_service, "create_checkout_session", _raise_not_configured)
    monkeypatch.setattr(
        "services.node_placement_service.check_plan_availability",
        lambda *_a, **_kw: type("Avail", (), {"available": True})(),
    )
    monkeypatch.setattr("config.settings.debug", True)

    shop_plan = ShopPlan(
        game_type="palworld",
        name=f"Palworld Demo Consent {uuid4().hex[:6]}",
        price_cents=499,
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
        slots_max=16,
        slots_step=1,
        price_per_slot_step_cents=50,
        artwork_mode="none",
        active=True,
    )
    db.add(shop_plan)
    db.commit()
    db.refresh(shop_plan)

    user, pw, _ = _make_user(db, perms=("passes.use",))
    cookies, csrf = _login(client, user.username, pw)

    # Fall A: Checkout mit beiden Bestätigungen -> 409 stripe_not_configured -> Demo-Zahlung behält Nachweis.
    order_a_res = client.post(
        "/api/shop/orders",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={"plan_id": shop_plan.id, "months": 1},
    )
    assert order_a_res.status_code == 200, order_a_res.text
    order_a_id = order_a_res.json()["id"]

    checkout_res = client.post(
        f"/api/shop/orders/{order_a_id}/checkout",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={
            "confirm_immediate_execution": True,
            "confirm_withdrawal_loss": True,
        },
    )
    assert checkout_res.status_code == 409, checkout_res.text
    assert checkout_res.json()["detail"]["code"] == "stripe_not_configured"

    demo_a = client.post(
        f"/api/shop/orders/{order_a_id}/demo-pay",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
    )
    assert demo_a.status_code == 200, demo_a.text
    db.expire_all()
    order_a = db.get(ShopOrder, order_a_id)
    assert order_a is not None
    assert order_a.status == "paid"
    assert order_a.withdrawal_immediate_consent_at is not None
    assert (
        order_a.withdrawal_consent_text_version
        == _billing_helpers.WITHDRAWAL_CONSENT_TEXT_VERSION
    )

    # Fall B: Demo-Zahlung ohne vorheriges Checkout und ohne beide Bestätigungen -> 422.
    order_b_res = client.post(
        "/api/shop/orders",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={"plan_id": shop_plan.id, "months": 1},
    )
    assert order_b_res.status_code == 200, order_b_res.text
    order_b_id = order_b_res.json()["id"]

    for flags in (
        None,
        {"confirm_immediate_execution": True, "confirm_withdrawal_loss": False},
        {"confirm_immediate_execution": False, "confirm_withdrawal_loss": True},
    ):
        kwargs = {"json": flags} if flags is not None else {}
        bad_demo = client.post(
            f"/api/shop/orders/{order_b_id}/demo-pay",
            cookies=cookies,
            headers={"X-CSRF-Token": csrf},
            **kwargs,
        )
        assert bad_demo.status_code == 422, bad_demo.text

    db.expire_all()
    order_b = db.get(ShopOrder, order_b_id)
    assert order_b is not None
    assert order_b.status == "pending_payment"
    assert order_b.withdrawal_immediate_consent_at is None
