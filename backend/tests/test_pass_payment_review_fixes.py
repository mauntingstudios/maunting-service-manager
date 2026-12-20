"""Regressions- und Grenzwerttests fuer die vier Zahlungs-Review-Funde im Pass-/Shop-System."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    AuditLog,
    CosmeticItem,
    PassPlan,
    PassPlanCosmetic,
    Role,
    RolePermission,
    ShopCoupon,
    ShopOrder,
    ShopOrderItem,
    ShopSubscription,
    User,
    UserCosmetic,
    UserPassSubscription,
)
from services import (
    pass_entitlement_service,
    pass_service,
    role_service,
    shop_coupon_service,
    shop_order_service,
    stripe_service,
)
from services.auth_service import AuthService
from services.panel_settings_service import PanelSettingsService


def _make_user(db: Session, *, with_pass_perm: bool = True) -> tuple[User, str]:
    pw = "PassReview!123"
    uname = f"pr_{uuid4().hex[:8]}"
    user = AuthService.create_user(db, uname, f"{uname}@example.invalid", pw)
    user.email_verified = True
    if with_pass_perm:
        role = Role(name=f"pr_role_{uuid4().hex[:6]}", is_system=False)
        db.add(role)
        db.flush()
        db.add(RolePermission(role_id=role.id, permission_key="passes.use"))
        db.flush()
        role_service.set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user, pw


def _login(client: TestClient, username: str, password: str) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/login",
        json={"username": username, "password": password, "otp_code": None},
    )
    assert res.status_code == 200, res.text
    cookies = dict(res.cookies)
    csrf = cookies.get("__Secure-csrf_token") or cookies.get("msm_csrf_token") or ""
    return cookies, csrf


def _enable_passes(db: Session) -> dict[str, PassPlan]:
    PanelSettingsService.invalidate_cache()
    PanelSettingsService.set("passes_enabled", "true", db=db)
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    plans = {
        p.slug: p
        for p in db.query(PassPlan).filter(PassPlan.slug.in_(("free", "plus", "pro", "max"))).all()
    }
    return plans


def _create_pass_order(
    db: Session,
    *,
    buyer: User,
    target: User,
    plan: PassPlan,
    billing_interval: str = "month",
    months: int = 1,
    billing_mode: str = "prepaid",
    payment_provider: str = "demo",
) -> ShopOrder:
    is_gift = buyer.id != target.id
    order = ShopOrder(
        number=f"PR-{uuid4().hex[:8].upper()}",
        user_id=buyer.id,
        status="paid",
        currency="EUR",
        billing_interval=billing_interval,
        billing_mode=billing_mode,
        months=months,
        net_cents=419,
        tax_cents=80,
        gross_cents=499,
        payment_provider=payment_provider,
    )
    db.add(order)
    db.flush()
    db.add(
        ShopOrderItem(
            order_id=order.id,
            kind="pass",
            game_type=f"pass:{plan.id}:{target.id}" if is_gift else f"pass:{plan.id}",
            name=f"Pass {plan.name}",
            quantity=1,
            unit_price_cents=499,
            tax_rate_percent=19,
            net_cents=419,
            tax_cents=80,
            gross_cents=499,
        )
    )
    db.commit()
    return order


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
        number=f"PRS-{uuid4().hex[:8].upper()}",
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
        name=f"Pass {plan.name}",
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
        name=f"Pass {plan.name}",
        status="active",
        billing_interval="month",
        billing_mode="subscription",
        monthly_gross_cents=999,
        tax_rate_percent=19,
        current_period_end=period_end,
        cancel_at_period_end=cancel_at_period_end,
        provider_reference=provider_ref,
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
    return order, shop_sub, pass_sub


# ── Fund 1: Geschenk-Pass darf laufendes bezahltes Abo nicht kuendigen/rueckstufen ──


def test_gift_checkout_blocked_when_recipient_has_active_stripe_subscription(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("services.pass_service.settings.debug", True, raising=False)
    monkeypatch.setattr("services.stripe_settings_service.configured", lambda: False)
    plans = _enable_passes(db)
    buyer, _ = _make_user(db)
    recipient, _ = _make_user(db)
    _create_stripe_pass_pair(
        db,
        recipient,
        plans["pro"],
        period_end=datetime.now(timezone.utc) + timedelta(days=20),
        provider_ref=f"sub_gift_guard_{uuid4().hex[:6]}",
    )

    with pytest.raises(pass_service.PassConflictError):
        pass_service.create_pass_checkout(
            db,
            buyer,
            plan_id=plans["plus"].id,
            billing_interval="month",
            target_username=recipient.username,
            use_demo=True,
            confirm_immediate_execution=True,
            confirm_withdrawal_loss=True,
        )


def test_gift_checkout_blocked_for_higher_tier_prepaid_or_admin_pass(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("services.pass_service.settings.debug", True, raising=False)
    monkeypatch.setattr("services.stripe_settings_service.configured", lambda: False)
    plans = _enable_passes(db)
    buyer, _ = _make_user(db)
    prepaid_pro_user, _ = _make_user(db)
    admin_user, _ = _make_user(db)

    db.add(
        UserPassSubscription(
            user_id=prepaid_pro_user.id,
            plan_id=plans["pro"].id,
            status="active",
            source="prepaid",
            billing_interval="month",
            current_period_end=datetime.now(timezone.utc) + timedelta(days=15),
            cancel_at_period_end=True,
        )
    )
    db.add(
        UserPassSubscription(
            user_id=admin_user.id,
            plan_id=plans["plus"].id,
            status="active",
            source="admin",
            billing_interval="unlimited",
            current_period_end=None,
            cancel_at_period_end=False,
        )
    )
    db.commit()

    # Niedrigere Stufe als Geschenk auf aktives Prepaid-Abo blockieren (kein Downgrade).
    with pytest.raises(pass_service.PassConflictError):
        pass_service.create_pass_checkout(
            db,
            buyer,
            plan_id=plans["plus"].id,
            billing_interval="month",
            target_username=prepaid_pro_user.username,
            use_demo=True,
            confirm_immediate_execution=True,
            confirm_withdrawal_loss=True,
        )

    # Admin-/unbefristetes Abo nicht durch Geschenk ueberschreiben.
    with pytest.raises(pass_service.PassConflictError):
        pass_service.create_pass_checkout(
            db,
            buyer,
            plan_id=plans["pro"].id,
            billing_interval="month",
            target_username=admin_user.username,
            use_demo=True,
            confirm_immediate_execution=True,
            confirm_withdrawal_loss=True,
        )


def test_gift_on_order_paid_never_cancels_or_downgrades_active_stripe_subscription(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    plans = _enable_passes(db)
    buyer, _ = _make_user(db)
    recipient, _ = _make_user(db)
    original_end = datetime.now(timezone.utc) + timedelta(days=20)
    _, shop_sub, pass_sub = _create_stripe_pass_pair(
        db,
        recipient,
        plans["max"],
        period_end=original_end,
        provider_ref=f"sub_never_cancel_{uuid4().hex[:6]}",
    )
    gift_order = _create_pass_order(
        db, buyer=buyer, target=recipient, plan=plans["plus"]
    )

    stripe_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        pass_service.stripe_service,
        "cancel_subscription_at_period_end",
        lambda ref: stripe_calls.append(("period", ref)) or {"id": ref},
    )
    monkeypatch.setattr(
        pass_service.stripe_service,
        "cancel_subscription_immediately",
        lambda ref: stripe_calls.append(("immediate", ref)) or {"id": ref},
    )

    pass_service.on_order_paid(db, gift_order)
    db.commit()

    assert stripe_calls == []
    db.refresh(pass_sub)
    db.refresh(shop_sub)
    assert pass_sub.status == "active"
    assert pass_sub.plan_id == plans["max"].id
    assert pass_sub.source == "stripe"
    assert pass_sub.cancel_at_period_end is False
    assert abs((pass_sub.current_period_end - original_end).total_seconds()) < 2
    assert shop_sub.status == "active"
    assert shop_sub.cancel_at_period_end is False

    subs = (
        db.query(UserPassSubscription)
        .filter(UserPassSubscription.user_id == recipient.id)
        .all()
    )
    assert len(subs) == 1
    audit = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "passes.gift.blocked_active_subscription",
            AuditLog.target_id == str(gift_order.id),
        )
        .first()
    )
    assert audit is not None


def test_gift_extends_and_upgrades_prepaid_pass_without_losing_remaining_time(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("services.pass_service.settings.debug", True, raising=False)
    monkeypatch.setattr("services.stripe_settings_service.configured", lambda: False)
    plans = _enable_passes(db)
    buyer, _ = _make_user(db)
    recipient, _ = _make_user(db)
    remaining_end = datetime(2027, 3, 15, 12, 0, tzinfo=timezone.utc)
    existing = UserPassSubscription(
        user_id=recipient.id,
        plan_id=plans["plus"].id,
        status="active",
        source="prepaid",
        billing_interval="month",
        current_period_end=remaining_end,
        cancel_at_period_end=True,
    )
    db.add(existing)
    db.commit()

    # Gleiche Stufe verschenken -> verlaengert ab remaining_end um 1 Kalendermonat ohne Restzeitverlust.
    res_same = pass_service.create_pass_checkout(
        db,
        buyer,
        plan_id=plans["plus"].id,
        billing_interval="month",
        target_username=recipient.username,
        use_demo=True,
        confirm_immediate_execution=True,
        confirm_withdrawal_loss=True,
    )
    assert res_same["status"] == "paid"
    db.refresh(existing)
    expected_after_same = shop_order_service._add_months(remaining_end, 1)
    assert existing.status == "active"
    assert existing.plan_id == plans["plus"].id
    assert existing.current_period_end == expected_after_same

    # Wiederholter Aufruf von on_order_paid fuer dieselbe Bestellung bleibt idempotent.
    same_order = db.get(ShopOrder, res_same["order_id"])
    assert same_order is not None
    pass_service.on_order_paid(db, same_order)
    db.commit()
    db.refresh(existing)
    assert existing.current_period_end == expected_after_same

    # Hoehere Stufe verschenken -> Upgrade auf Pro + 1 weiterer Kalendermonat ab neuem Ende.
    res_up = pass_service.create_pass_checkout(
        db,
        buyer,
        plan_id=plans["pro"].id,
        billing_interval="month",
        target_username=recipient.username,
        use_demo=True,
        confirm_immediate_execution=True,
        confirm_withdrawal_loss=True,
    )
    assert res_up["status"] == "paid"
    db.refresh(existing)
    assert existing.status == "active"
    assert existing.plan_id == plans["pro"].id
    assert existing.current_period_end == shop_order_service._add_months(
        expected_after_same, 1
    )
    assert (
        db.query(UserPassSubscription)
        .filter(UserPassSubscription.user_id == recipient.id)
        .count()
        == 1
    )


# ── Fund 2: Abgelaufener Pass wird nach Stripe-Zahlung wieder aktiv ───────────


def test_expired_stripe_pass_reactivates_on_late_invoice_paid(db: Session) -> None:
    plans = _enable_passes(db)
    user, _ = _make_user(db)
    pro = plans["pro"]
    free = plans["free"]

    tag = uuid4().hex[:6]
    cosmetic = CosmeticItem(
        slug=f"pr-frame-{tag}",
        title="Pro Rahmen",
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
    db.add(cosmetic)
    db.flush()
    db.add(PassPlanCosmetic(plan_id=pro.id, cosmetic_id=cosmetic.id, keep_on_end=False))
    db.commit()

    old_end = datetime.now(timezone.utc) - timedelta(days=2)
    provider_ref = f"sub_late_pay_{uuid4().hex[:6]}"
    _, shop_sub, pass_sub = _create_stripe_pass_pair(
        db, user, pro, period_end=old_end, provider_ref=provider_ref
    )
    pass_entitlement_service.reconcile_user_after_pass_change(db, user.id, reason="init")
    db.commit()

    # Lokaler Ablauf-Job setzt den Pass nach 24h ohne Webhook auf expired.
    assert pass_service.expire_due_pass_subscriptions(db) == 1
    db.refresh(pass_sub)
    assert pass_sub.status == "expired"
    assert pass_entitlement_service.get_effective_pass_plan(db, user).id == free.id

    # Danach bucht Stripe erfolgreich ab und liefert invoice.paid mit neuem Periodenende.
    new_end = datetime.now(timezone.utc) + timedelta(days=30)
    status, _ = shop_order_service.handle_payment_event(
        db,
        {
            "id": f"evt_inv_paid_{uuid4().hex[:8]}",
            "type": "invoice.paid",
            "data": {
                "object": {
                    "id": f"in_{uuid4().hex[:8]}",
                    "subscription": provider_ref,
                    "billing_reason": "subscription_cycle",
                    "lines": {"data": [{"period": {"end": int(new_end.timestamp())}}]},
                }
            },
        },
    )
    db.commit()

    assert status == "processed"
    db.refresh(shop_sub)
    db.refresh(pass_sub)
    assert shop_sub.status == "active"
    assert pass_sub.status == "active"
    assert abs((pass_sub.current_period_end - new_end).total_seconds()) < 2
    assert pass_entitlement_service.get_effective_pass_plan(db, user).id == pro.id
    restored_cosmetic = (
        db.query(UserCosmetic)
        .filter(
            UserCosmetic.user_id == user.id,
            UserCosmetic.cosmetic_id == cosmetic.id,
            UserCosmetic.revoked_at.is_(None),
        )
        .first()
    )
    assert restored_cosmetic is not None


def test_expired_pass_not_revived_by_stale_period_refund_or_replaced_sub(
    db: Session,
) -> None:
    plans = _enable_passes(db)
    pro = plans["pro"]
    plus = plans["plus"]

    # Fall A: Altes Periodenende in der Vergangenheit darf nicht wiederbeleben.
    u_stale, _ = _make_user(db)
    stale_end = datetime.now(timezone.utc) - timedelta(days=5)
    _, shop_stale, pass_stale = _create_stripe_pass_pair(
        db, u_stale, pro, period_end=stale_end, provider_ref=f"sub_stale_{uuid4().hex[:6]}"
    )
    pass_stale.status = "expired"
    db.commit()

    pass_service.sync_from_shop_subscription(db, shop_stale)
    db.commit()
    db.refresh(pass_stale)
    assert pass_stale.status == "expired"

    # Fall B: Bereits erstattete Bestellung darf nicht wiederbeleben.
    u_ref, _ = _make_user(db)
    future_end = datetime.now(timezone.utc) + timedelta(days=25)
    ord_ref, shop_ref, pass_ref = _create_stripe_pass_pair(
        db, u_ref, pro, period_end=future_end, provider_ref=f"sub_ref_{uuid4().hex[:6]}"
    )
    ord_ref.status = "refunded"
    pass_ref.status = "expired"
    db.commit()

    pass_service.sync_from_shop_subscription(db, shop_ref)
    db.commit()
    db.refresh(pass_ref)
    assert pass_ref.status == "expired"

    # Fall C: Nutzer hat inzwischen ein neues aktives Abo -> altes expired bleibt expired.
    u_rep, _ = _make_user(db)
    _, shop_rep, pass_rep = _create_stripe_pass_pair(
        db, u_rep, pro, period_end=future_end, provider_ref=f"sub_rep_{uuid4().hex[:6]}"
    )
    pass_rep.status = "expired"
    db.flush()
    newer = UserPassSubscription(
        user_id=u_rep.id,
        plan_id=plus.id,
        status="active",
        source="prepaid",
        billing_interval="month",
        current_period_end=future_end,
        cancel_at_period_end=True,
    )
    db.add(newer)
    db.commit()

    pass_service.sync_from_shop_subscription(db, shop_rep)
    db.commit()
    db.refresh(pass_rep)
    db.refresh(newer)
    assert pass_rep.status == "expired"
    assert newer.status == "active"


# ── Fund 3: Pass-Checkout synchronisiert unbegrenzte Gutscheine zu Stripe ─────


@pytest.mark.parametrize("billing_interval", ["month", "year"])
def test_pass_checkout_syncs_unlimited_coupon_to_stripe(
    client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    billing_interval: str,
) -> None:
    plans = _enable_passes(db)
    user, pw = _make_user(db)
    cookies, csrf = _login(client, user.username, pw)

    coupon = ShopCoupon(
        code=f"UNLIM{uuid4().hex[:6].upper()}",
        name="Unbegrenzter Pass-Rabatt",
        discount_type="percent",
        discount_value=20,
        currency="EUR",
        scope="pass",
        max_redemptions=None,
        active=True,
    )
    db.add(coupon)
    db.commit()

    monkeypatch.setattr("services.stripe_settings_service.configured", lambda: True)
    monkeypatch.setattr(
        "services.stripe_settings_service.resolve_secret_key", lambda: "sk_test_fake"
    )
    monkeypatch.setattr("services.stripe_service._require_secret", lambda: "sk_test_fake")
    monkeypatch.setattr(
        "services.stripe_service._panel_base", lambda: "https://panel.example.test"
    )

    synced_codes: list[str] = []

    def _fake_create_coupon_and_promo(**kwargs):
        synced_codes.append(kwargs["code"])
        return ("cpn_test_unlim", "promo_test_unlim")

    posted_forms: list[list[tuple[str, str]]] = []

    def _fake_post_form(path: str, data: list[tuple[str, str]], secret: str, **kwargs):
        assert path == "/checkout/sessions"
        posted_forms.append(list(data))
        return {"id": "cs_test_unlim", "url": "https://checkout.stripe.com/c/pay/cs_test_unlim"}

    monkeypatch.setattr(
        stripe_service, "create_coupon_and_promotion_code", _fake_create_coupon_and_promo
    )
    monkeypatch.setattr(stripe_service, "_post_form", _fake_post_form)

    res = client.post(
        "/api/passes/checkout",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={
            "plan_id": plans["pro"].id,
            "billing_interval": billing_interval,
            "coupon_code": coupon.code,
            "use_demo": False,
            "return_url": "/passes?checkout=ok",
            "cancel_url": "/passes?checkout=cancel",
            "confirm_immediate_execution": True,
            "confirm_withdrawal_loss": True,
        },
    )
    assert res.status_code == 200, res.text
    assert synced_codes == [coupon.code]
    assert len(posted_forms) == 1
    form_dict = dict(posted_forms[0])
    assert form_dict["mode"] == "subscription"
    assert form_dict["discounts[0][promotion_code]"] == "promo_test_unlim"
    db.refresh(coupon)
    assert coupon.stripe_promotion_code_id == "promo_test_unlim"


# ── Fund 4: Extend auf Pass-Abo ablehnen + Kalendermonate statt 360 Tage ──────


def test_extend_endpoint_rejects_pass_subscription(
    client: TestClient, db: Session
) -> None:
    plans = _enable_passes(db)
    user, pw = _make_user(db)
    cookies, csrf = _login(client, user.username, pw)
    period_end = datetime.now(timezone.utc) + timedelta(days=20)
    _, shop_sub, pass_sub = _create_stripe_pass_pair(
        db,
        user,
        plans["pro"],
        period_end=period_end,
        provider_ref=f"sub_ext_block_{uuid4().hex[:6]}",
        cancel_at_period_end=True,
    )

    resp = client.post(
        f"/api/shop/subscriptions/{shop_sub.id}/extend",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={"months": 12},
    )
    assert resp.status_code == 409, resp.text

    with pytest.raises(shop_order_service.ShopOrderError):
        shop_order_service.extend_subscription(db, user, shop_sub, months=1)

    assert (
        db.query(ShopOrder)
        .filter(ShopOrder.extend_subscription_id == shop_sub.id)
        .count()
        == 0
    )
    db.refresh(pass_sub)
    assert pass_sub.status == "active"
    assert pass_sub.shop_subscription_id == shop_sub.id


def test_apply_payment_on_legacy_pass_extend_order_preserves_remaining_time_and_single_sub(
    db: Session,
) -> None:
    plans = _enable_passes(db)
    user, _ = _make_user(db)
    original_end = datetime(2027, 4, 10, 12, 0, tzinfo=timezone.utc)
    _, shop_sub, pass_sub = _create_stripe_pass_pair(
        db,
        user,
        plans["pro"],
        period_end=original_end,
        provider_ref=f"sub_legacy_ext_{uuid4().hex[:6]}",
        cancel_at_period_end=True,
    )
    # Simuliere eine bereits existierende Alt-Verlaengerungsbestellung vor dem Guard.
    ext_order = ShopOrder(
        number=f"EXT-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="pending_payment",
        currency="EUR",
        billing_interval="month",
        billing_mode="prepaid",
        extend_subscription_id=shop_sub.id,
        months=12,
        net_cents=8395,
        tax_cents=1595,
        gross_cents=9990,
        payment_provider="demo",
    )
    db.add(ext_order)
    db.flush()
    db.add(
        ShopOrderItem(
            order_id=ext_order.id,
            kind="pass",
            game_type=f"pass:{plans['pro'].id}",
            name="Pass Pro (+12 Mon.)",
            quantity=1,
            unit_price_cents=999,
            tax_rate_percent=19,
            net_cents=8395,
            tax_cents=1595,
            gross_cents=9990,
        )
    )
    db.commit()

    shop_order_service.apply_payment(
        db, ext_order, provider="demo", reference=f"demo-{ext_order.number}"
    )
    db.commit()

    subs = (
        db.query(UserPassSubscription)
        .filter(UserPassSubscription.user_id == user.id)
        .all()
    )
    assert len(subs) == 1
    assert subs[0].id == pass_sub.id
    assert subs[0].status == "active"
    assert subs[0].shop_subscription_id == shop_sub.id
    assert subs[0].current_period_end == datetime(2028, 4, 10, 12, 0, tzinfo=timezone.utc)


def test_pass_add_months_uses_calendar_months_not_360_days(db: Session) -> None:
    start = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    end_12 = pass_service._add_months(start, 12)
    assert end_12 == datetime(2027, 12, 20, 12, 0, tzinfo=timezone.utc)
    assert (end_12 - start).days == 365
