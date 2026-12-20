"""Grenzen des Pass-Service: Eskalation, Geschenke, Abos und Verbrauch."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    AiUsageEvent,
    PassPlan,
    Role,
    RolePermission,
    ShopOrder,
    ShopOrderItem,
    ShopSubscription,
    User,
    UserPassSubscription,
)
from services import (
    pass_entitlement_service,
    pass_service,
    role_service,
    vault_blob_service,
)
from services.auth_service import AuthService
from services.permission_catalog import SYSTEM_ROLE_ADMIN


def _make_user(db: Session, *, perms: tuple[str, ...] = ("passes.use",)) -> User:
    uname = f"harden_{uuid4().hex[:6]}"
    user = AuthService.create_user(db, uname, f"{uname}@test.de", "PassTest123!")
    user.email_verified = True
    if perms:
        role = Role(name=f"hr-{uuid4().hex[:6]}", is_system=False)
        db.add(role)
        db.flush()
        for key in perms:
            db.add(RolePermission(role_id=role.id, permission_key=key))
        db.flush()
        role_service.set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user


def _make_role(db: Session, keys: tuple[str, ...]) -> Role:
    role = Role(name=f"hrole-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    for key in keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.commit()
    db.refresh(role)
    return role


def _pass_order(db: Session, buyer: User, target: User, plan_id: int) -> ShopOrder:
    order = ShopOrder(
        number=f"GIFT-{uuid4().hex[:8].upper()}",
        user_id=buyer.id,
        status="paid",
        billing_interval="month",
        billing_mode="prepaid",
        months=1,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
        currency="EUR",
    )
    db.add(order)
    db.flush()
    db.add(
        ShopOrderItem(
            order_id=order.id,
            kind="pass",
            game_type=f"pass:{plan_id}:{target.id}",
            name="Geschenk",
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


def test_plan_rollen_blockieren_admin_und_eskalation(db: Session, owner_user: User) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    admin_role = role_service.get_role_by_name(db, SYSTEM_ROLE_ADMIN)
    assert admin_role is not None
    manager = _make_user(db, perms=("passes.manage", "passes.use"))
    high_role = _make_role(db, ("users.manage",))
    own_role = _make_role(db, ("passes.use",))

    with pytest.raises(pass_service.PassForbiddenError):
        pass_service.create_plan_admin(
            db,
            manager,
            pass_service.PassPlanCreateRequest(
                slug="esc-admin",
                name="Esc Admin",
                monthly_price_cents=100,
                role_ids=[admin_role.id],
            ),
        )
    with pytest.raises(pass_service.PassForbiddenError):
        pass_service.create_plan_admin(
            db,
            manager,
            pass_service.PassPlanCreateRequest(
                slug="esc-high",
                name="Esc High",
                monthly_price_cents=100,
                role_ids=[high_role.id],
            ),
        )

    created = pass_service.create_plan_admin(
        db,
        manager,
        pass_service.PassPlanCreateRequest(
            slug="ok-plan",
            name="Ok Plan",
            monthly_price_cents=100,
            role_ids=[own_role.id],
        ),
    )
    assert created["role_ids"] == [own_role.id]

    with pytest.raises(pass_service.PassForbiddenError):
        pass_service.update_plan_admin(
            db,
            manager,
            created["id"],
            pass_service.PassPlanUpdateRequest(role_ids=[high_role.id]),
        )
    with pytest.raises(pass_service.PassForbiddenError):
        pass_service.update_plan_admin(
            db,
            manager,
            created["id"],
            pass_service.PassPlanUpdateRequest(role_ids=[admin_role.id]),
        )


def test_assign_blockiert_selbstzuweisung_und_eskalation(
    db: Session, owner_user: User
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    manager = _make_user(db, perms=("passes.manage", "passes.use"))
    target = _make_user(db, perms=("passes.use",))
    own_role = _make_role(db, ("passes.use",))
    high_role = _make_role(db, ("users.manage",))
    ok_plan = pass_service.create_plan_admin(
        db,
        manager,
        pass_service.PassPlanCreateRequest(
            slug="assign-ok",
            name="Assign Ok",
            monthly_price_cents=100,
            role_ids=[own_role.id],
        ),
    )
    high_plan = pass_service.create_plan_admin(
        db,
        owner_user,
        pass_service.PassPlanCreateRequest(
            slug="assign-high",
            name="Assign High",
            monthly_price_cents=100,
            role_ids=[high_role.id],
        ),
    )

    with pytest.raises(pass_service.PassForbiddenError):
        pass_service.assign_plan_admin(
            db, manager, username=manager.username, plan_id=ok_plan["id"]
        )
    with pytest.raises(pass_service.PassForbiddenError):
        pass_service.assign_plan_admin(
            db, manager, username=target.username, plan_id=high_plan["id"]
        )
    assigned = pass_service.assign_plan_admin(
        db, manager, username=target.username, plan_id=ok_plan["id"]
    )
    assert assigned["plan_slug"] == "assign-ok"


def test_geschenk_meldet_unbekanntes_und_deaktiviertes_ziel_gleich(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("services.pass_service.settings.debug", True, raising=False)
    monkeypatch.setattr("services.stripe_settings_service.configured", lambda: False)
    pass_entitlement_service.ensure_default_pass_plans(db)
    plus = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    buyer = _make_user(db)
    inactive = _make_user(db)
    inactive.is_active = False
    db.commit()

    with pytest.raises(pass_service.PassNotFoundError) as unknown_exc:
        pass_service.create_pass_checkout(
            db,
            buyer,
            plan_id=plus.id,
            billing_interval="month",
            target_username="gibt_es_nicht_xyz",
            use_demo=True,
            confirm_immediate_execution=True,
            confirm_withdrawal_loss=True,
        )
    with pytest.raises(pass_service.PassNotFoundError) as inactive_exc:
        pass_service.create_pass_checkout(
            db,
            buyer,
            plan_id=plus.id,
            billing_interval="month",
            target_username=inactive.username,
            use_demo=True,
            confirm_immediate_execution=True,
            confirm_withdrawal_loss=True,
        )
    assert str(unknown_exc.value) == str(inactive_exc.value)


def test_tarifwechsel_kuendigt_eigenes_stripe_abo_zum_laufzeitende_geschenk_nie(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    plus = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    buyer = _make_user(db)
    target = _make_user(db)
    db.add(
        UserPassSubscription(
            user_id=target.id,
            plan_id=pro.id,
            status="active",
            source="stripe",
            billing_interval="month",
            provider_reference="sub_gift_old",
            current_period_end=datetime.now(timezone.utc) + timedelta(days=20),
        )
    )
    db.commit()
    gift_order = _pass_order(db, buyer, target, plus.id)

    calls: list[tuple[str, str]] = []

    def _period(ref: str) -> dict:
        calls.append(("period", ref))
        return {"id": ref}

    def _immediate(ref: str) -> dict:
        calls.append(("immediate", ref))
        return {"id": ref}

    monkeypatch.setattr(
        pass_service.stripe_service, "cancel_subscription_at_period_end", _period
    )
    monkeypatch.setattr(
        pass_service.stripe_service, "cancel_subscription_immediately", _immediate
    )

    # Ein Geschenk darf ein fremdes laufendes Stripe-Abo niemals kuendigen oder abloesen.
    pass_service.on_order_paid(db, gift_order)
    db.commit()
    assert calls == []
    subs = (
        db.query(UserPassSubscription)
        .filter(UserPassSubscription.user_id == target.id)
        .order_by(UserPassSubscription.id.asc())
        .all()
    )
    assert [(sub.source, sub.status, sub.plan_id) for sub in subs] == [
        ("stripe", "active", pro.id),
    ]

    # Eigener Tarifwechsel desselben Nutzers kuendigt das eigene alte Stripe-Abo zum Laufzeitende.
    self_order = _pass_order(db, target, target, plus.id)
    pass_service.on_order_paid(db, self_order)
    db.commit()
    assert calls == [("period", "sub_gift_old")]
    subs = (
        db.query(UserPassSubscription)
        .filter(UserPassSubscription.user_id == target.id)
        .order_by(UserPassSubscription.id.asc())
        .all()
    )
    assert [(sub.source, sub.status) for sub in subs] == [
        ("stripe", "cancelled"),
        ("prepaid", "active"),
    ]


def test_plan_deaktivieren_mit_aktivem_abo_blockiert(
    db: Session, owner_user: User
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    plus = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    user = _make_user(db)
    sub = UserPassSubscription(
        user_id=user.id,
        plan_id=plus.id,
        status="active",
        source="admin",
        billing_interval="month",
    )
    db.add(sub)
    db.commit()

    with pytest.raises(pass_service.PassConflictError):
        pass_service.update_plan_admin(
            db, owner_user, plus.id, pass_service.PassPlanUpdateRequest(active=False)
        )
    db.rollback()
    db.refresh(plus)
    assert plus.active is True

    sub = db.query(UserPassSubscription).filter(UserPassSubscription.user_id == user.id).one()
    sub.status = "cancelled"
    db.commit()
    updated = pass_service.update_plan_admin(
        db, owner_user, plus.id, pass_service.PassPlanUpdateRequest(active=False)
    )
    assert updated["active"] is False


def test_abo_ersetzung_meldet_stripe_fehler(
    db: Session, owner_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    plus = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    user = _make_user(db)
    db.add(
        UserPassSubscription(
            user_id=user.id,
            plan_id=plus.id,
            status="active",
            source="stripe",
            billing_interval="month",
            provider_reference="sub_err_old",
            current_period_end=datetime.now(timezone.utc) + timedelta(days=10),
        )
    )
    db.commit()

    def _boom(_ref: str) -> dict:
        raise pass_service.stripe_service.StripeError("down")

    monkeypatch.setattr(
        pass_service.stripe_service, "cancel_subscription_at_period_end", _boom
    )

    with pytest.raises(pass_service.PassServiceError):
        pass_service.assign_plan_admin(
            db, owner_user, username=user.username, plan_id=plus.id
        )
    db.rollback()
    alt = (
        db.query(UserPassSubscription)
        .filter(UserPassSubscription.user_id == user.id)
        .one()
    )
    assert alt.status == "active"


def test_spaeteres_invoice_paid_belebt_beendetes_abo_nicht_wieder(
    db: Session,
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    plus = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    user = _make_user(db)
    order = ShopOrder(
        number=f"SYNC-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        billing_interval="month",
        months=1,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="pass",
        game_type=f"pass:{plus.id}",
        name="Plus",
        quantity=1,
        unit_price_cents=119,
        tax_rate_percent=19,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
    )
    db.add(item)
    db.flush()
    shop_sub = ShopSubscription(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        game_type="pass:1",
        name="Plus",
        status="active",
        billing_interval="month",
        monthly_gross_cents=119,
        tax_rate_percent=19,
        current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
        provider_reference="sub_late",
    )
    db.add(shop_sub)
    db.flush()
    alt = UserPassSubscription(
        user_id=user.id,
        plan_id=plus.id,
        status="cancelled",
        source="stripe",
        billing_interval="month",
        order_id=order.id,
        shop_subscription_id=shop_sub.id,
        provider_reference="sub_late",
        cancel_at_period_end=True,
    )
    db.add(alt)
    db.flush()
    neu = UserPassSubscription(
        user_id=user.id,
        plan_id=plus.id,
        status="active",
        source="prepaid",
        billing_interval="month",
        current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
    )
    db.add(neu)
    db.commit()

    pass_service.sync_from_shop_subscription(db, shop_sub)

    db.refresh(alt)
    assert alt.status == "cancelled"
    db.refresh(neu)
    assert neu.status == "active"


def test_usage_summary_zaehlt_echten_ki_verbrauch(db: Session) -> None:
    user = _make_user(db)
    db.add(
        AiUsageEvent(
            request_id=str(uuid4()),
            user_id=user.id,
            status="completed",
            reserved_tokens=1234,
            reserved_cost_microunits=0,
            accounted_tokens=1234,
            accounted_cost_microunits=0,
        )
    )
    db.commit()

    overview = pass_service.get_passes_overview(db, user)

    assert overview["usage"]["ai_monthly_tokens_used"] == 1234


def test_usage_summary_unbegrenzter_tresor(db: Session) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    free.vault_quota_mb = None
    db.commit()
    user = _make_user(db)

    overview = pass_service.get_passes_overview(db, user)

    assert overview["usage"]["vault_quota_bytes"] == vault_blob_service.MAX_QUOTE


def test_stufenlimit_nennt_nur_loeschen(db: Session, owner_user: User) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    for slug in ("extra-a", "extra-b"):
        pass_service.create_plan_admin(
            db,
            owner_user,
            pass_service.PassPlanCreateRequest(
                slug=slug, name=slug.title(), monthly_price_cents=100
            ),
        )

    with pytest.raises(pass_service.PassConflictError) as exc:
        pass_service.create_plan_admin(
            db,
            owner_user,
            pass_service.PassPlanCreateRequest(
                slug="extra-c", name="Extra C", monthly_price_cents=100
            ),
        )
    assert "Lösche zuerst" in str(exc.value)
    assert "deaktiviere" not in str(exc.value)
