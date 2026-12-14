"""Geld vor Ware: Rueckerstattung vor dem Checkout, Kulanz, pausiertes Prepaid.

Jeder Test ist eine Gegenprobe: mit der alten Logik wird er rot.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Server,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    ShopSubscription,
    User,
    UserPassSubscription,
)
from services import (
    lifecycle_purge_service,
    pass_entitlement_service,
    pass_service,
    shop_lifecycle_settings_service,
    shop_order_service,
)


def _user(db: Session) -> User:
    user = User(
        username=f"money-{uuid4().hex[:6]}",
        password_hash="x",
        is_active=True,
    )
    db.add(user)
    db.commit()
    return user


def _order(db: Session, user: User, *, status: str = "pending_payment") -> ShopOrder:
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status=status,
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


def _charge_refunded(order: ShopOrder, event_id: str) -> dict:
    return {
        "id": event_id,
        "type": "charge.refunded",
        "data": {
            "object": {
                "id": f"ch_{uuid4().hex[:10]}",
                "refunded": True,
                "payment_intent": f"pi_{uuid4().hex[:10]}",
                "metadata": {"order_id": str(order.id)},
            }
        },
    }


def _checkout_completed(order_id: int | None, event_id: str) -> dict:
    obj = {
        "id": f"cs_{uuid4().hex[:10]}",
        "payment_status": "paid",
        "currency": "eur",
        "amount_total": 119,
    }
    if order_id is not None:
        obj["metadata"] = {"order_id": str(order_id)}
    return {"id": event_id, "type": "checkout.session.completed", "data": {"object": obj}}


def test_erstattung_vor_checkout_liefert_nichts_aus(db: Session) -> None:
    user = _user(db)
    order = _order(db, user)

    status, order_id = shop_order_service.handle_payment_event(
        db, _charge_refunded(order, f"evt_{uuid4().hex[:8]}")
    )
    db.commit()

    assert status == "processed"
    assert order_id == order.id
    db.refresh(order)
    assert order.status == "refunded"

    # Die spaetere Gutschrift darf nichts mehr buchen.
    status, _ = shop_order_service.handle_payment_event(
        db, _checkout_completed(order.id, f"evt_{uuid4().hex[:8]}")
    )
    db.commit()
    db.refresh(order)
    assert status == "processed"
    assert order.status == "refunded"
    assert (
        db.query(ShopEntitlement).filter(ShopEntitlement.order_id == order.id).count()
        == 0
    )
    assert (
        db.query(ShopSubscription).filter(ShopSubscription.order_id == order.id).count()
        == 0
    )


def test_checkout_ohne_bestellung_wird_nicht_verschluckt(db: Session) -> None:
    with pytest.raises(shop_order_service.ShopWebhookDeferredError):
        shop_order_service.handle_payment_event(
            db, _checkout_completed(999_999_999, f"evt_{uuid4().hex[:8]}")
        )
    db.rollback()

    # Eine fremde Session ohne unsere Bestellkennung bleibt ein stiller Durchlauf.
    status, order_id = shop_order_service.handle_payment_event(
        db, _checkout_completed(None, f"evt_{uuid4().hex[:8]}")
    )
    db.commit()
    assert status == "processed"
    assert order_id is None


def _pro_plan(db: Session) -> PassPlan:
    pass_entitlement_service.ensure_default_pass_plans(db)
    plan = (
        db.query(PassPlan)
        .filter(PassPlan.is_default_free.is_(False), PassPlan.active.is_(True))
        .order_by(PassPlan.id.asc())
        .first()
    )
    assert plan is not None
    return plan


def _pass_sub(
    db: Session, user: User, plan: PassPlan, *, ende: datetime
) -> UserPassSubscription:
    sub = UserPassSubscription(
        user_id=user.id,
        plan_id=plan.id,
        status="past_due",
        source="prepaid",
        billing_interval="month",
        current_period_end=ende,
    )
    db.add(sub)
    db.commit()
    return sub


def test_past_due_hat_sieben_tage_kulanz_danach_sperrt_er(db: Session) -> None:
    user = _user(db)
    plan = _pro_plan(db)
    jetzt = datetime.now(timezone.utc)
    sub = _pass_sub(db, user, plan, ende=jetzt - timedelta(days=3))

    aktiv = pass_entitlement_service.get_active_subscription(db, user.id, now=jetzt)
    assert aktiv is not None and aktiv.id == sub.id

    sub.current_period_end = jetzt - timedelta(days=8)
    db.commit()
    assert pass_entitlement_service.get_active_subscription(db, user.id, now=jetzt) is None

    # Der Aufraeumlauf beendet die Kulanz-Zeile wirklich, nicht nur im Lesen.
    assert pass_service.expire_due_pass_subscriptions(db, now=jetzt) == 1
    db.refresh(sub)
    assert sub.status == "expired"


def test_past_due_innerhalb_der_kulanz_laeuft_nicht_aus(db: Session) -> None:
    user = _user(db)
    plan = _pro_plan(db)
    jetzt = datetime.now(timezone.utc)
    sub = _pass_sub(db, user, plan, ende=jetzt - timedelta(days=2))

    assert pass_service.expire_due_pass_subscriptions(db, now=jetzt) == 0
    db.refresh(sub)
    assert sub.status == "past_due"


def _pausiertes_prepaid_abo(
    db: Session, user: User, *, paused_days: int, pause_days_used: int
) -> tuple[ShopSubscription, ShopEntitlement]:
    order = _order(db, user, status="paid")
    item = (
        db.query(ShopOrderItem).filter(ShopOrderItem.order_id == order.id).one()
    )
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
    )
    db.add(server)
    db.flush()
    jetzt = datetime.now(timezone.utc)
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="server",
        label=server.name,
        server_id=server.id,
        status="active",
        provisioning_status="ready",
        paused_at=jetzt - timedelta(days=paused_days),
        pause_days_used=pause_days_used,
    )
    sub = ShopSubscription(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        game_type="minecraft",
        name="Tarif",
        status="active",
        billing_interval="month",
        billing_mode="prepaid",
        monthly_gross_cents=119,
        tax_rate_percent=19,
        current_period_end=jetzt - timedelta(days=1),
    )
    db.add_all([ent, sub])
    db.commit()
    return sub, ent


def test_pausiertes_prepaid_abo_laeuft_waehrend_der_pause_nicht_aus(db: Session) -> None:
    # Nur im Freeze-Modus (Budget > 0) schiebt die Pause das Laufzeitende.
    shop_lifecycle_settings_service.update(
        {"pause_freeze_max_days_per_90d": 14}, db=db
    )
    user = _user(db)
    sub, _ = _pausiertes_prepaid_abo(db, user, paused_days=3, pause_days_used=0)

    assert lifecycle_purge_service.expire_due_prepaid_subscriptions(db) == 0
    db.refresh(sub)
    assert sub.status == "active"


def test_pausiertes_prepaid_abo_laeuft_nach_erschoepftem_kontingent_aus(
    db: Session,
) -> None:
    shop_lifecycle_settings_service.update(
        {"pause_freeze_max_days_per_90d": 14}, db=db
    )
    user = _user(db)
    budget = shop_lifecycle_settings_service.pause_freeze_max_days_per_90d(db=db)
    assert budget > 0
    sub, ent = _pausiertes_prepaid_abo(
        db, user, paused_days=3, pause_days_used=budget
    )

    assert lifecycle_purge_service.expire_due_prepaid_subscriptions(db) == 1
    db.refresh(sub)
    db.refresh(ent)
    assert sub.status == "cancelled"
    assert ent.status == "suspended"
