"""Bestellungen, Abos und Freischaltungen des nativen Shops."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import ShopCoupon, ShopOrder, ShopSubscription
from services import lifecycle_purge_service, shop_coupon_service, stripe_service


def _plan_payload(**overrides) -> dict:
    payload = {
        "game_type": "palworld",
        "name": f"Palworld Order {uuid4().hex[:8]}",
        "description": "Testtarif",
        "price_cents": 699,
        "currency": "EUR",
        "billing_interval": "month",
        "tax_rate_percent": 19,
        "ram_included_mb": 8192,
        "ram_max_mb": 16384,
        "ram_step_mb": 1024,
        "price_per_ram_step_cents": 90,
        "cpu_included": 2,
        "cpu_max": 4,
        "cpu_step": 1,
        "price_per_cpu_step_cents": 150,
        "slots_included": 8,
        "slots_max": 32,
        "slots_step": 1,
        "price_per_slot_step_cents": 30,
        "artwork_mode": "steam",
        "active": True,
        "sort_order": 0,
    }
    payload.update(overrides)
    return payload


def _create_plan(client: TestClient, owner_cookies: dict, csrf_token: str, **overrides) -> dict:
    res = client.post(
        "/api/shop/plans",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json=_plan_payload(**overrides),
    )
    assert res.status_code == 200, res.text
    return res.json()


def _order(
    client: TestClient,
    user_cookies: dict,
    user_csrf_token: str,
    plan_id: int,
    **payload,
):
    return client.post(
        "/api/shop/orders",
        cookies=user_cookies,
        headers={"X-CSRF-Token": user_csrf_token},
        json={"plan_id": plan_id, "months": 1, **payload},
    )


class TestShopOrders:
    def test_order_requires_login(
        self, client: TestClient, owner_cookies: dict, csrf_token: str
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        res = client.post("/api/shop/orders", json={"plan_id": plan["id"]})
        assert res.status_code in (401, 403)

    def test_order_prices_come_from_plan_not_client(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        # 2 GB RAM-Aufpreis + 1 CPU + 2 Slots: 699 + 180 + 150 + 60 = 1089.
        res = _order(
            client,
            user_cookies,
            user_csrf_token,
            plan["id"],
            ram_mb=10240,
            cpu=3,
            slots=10,
            price_cents=1,
            gross_cents=1,
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "pending_payment"
        assert body["number"].startswith("MSM-")
        assert body["gross_cents"] == 1089
        assert body["net_cents"] + body["tax_cents"] == body["gross_cents"]
        assert body["items"][0]["unit_price_cents"] == 1089
        assert "Palworld" in body["items"][0]["name"]
        assert body["items"][0]["ram_mb"] == 10240

    def test_year_discount_is_applied(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        res = _order(
            client, user_cookies, user_csrf_token, plan["id"], months=12
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["discount_percent"] == 20
        # 699 * 12 * 0,8 = 6710,4 -> 6710 brutto.
        assert body["gross_cents"] == 6710

    def test_invalid_resources_are_rejected(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        schief = _order(
            client, user_cookies, user_csrf_token, plan["id"], ram_mb=9000
        )
        assert schief.status_code == 422

        zu_gross = _order(
            client, user_cookies, user_csrf_token, plan["id"], ram_mb=32768
        )
        assert zu_gross.status_code == 422

        unter_inklusive = _order(
            client, user_cookies, user_csrf_token, plan["id"], slots=4
        )
        assert unter_inklusive.status_code == 422

    def test_inactive_plan_cannot_be_ordered(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token, active=False)
        res = _order(client, user_cookies, user_csrf_token, plan["id"])
        assert res.status_code == 422

    def test_demo_payment_grants_subscription_and_entitlements_once(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"]).json()

        paid = client.post(
            f"/api/shop/orders/{order['id']}/demo-pay",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert paid.status_code == 200, paid.text
        assert paid.json()["status"] == "paid"
        assert paid.json()["payment_reference"].startswith("demo-MSM-")

        abos = client.get("/api/shop/subscriptions", cookies=user_cookies)
        assert abos.status_code == 200
        assert len(abos.json()) == 1
        assert abos.json()[0]["status"] == "active"
        assert abos.json()[0]["monthly_gross_cents"] == 699

        frei = client.get("/api/shop/entitlements", cookies=user_cookies)
        assert frei.status_code == 200
        assert [eintrag["kind"] for eintrag in frei.json()] == ["server"]

        # Zweiter Aufruf darf nichts doppelt anlegen.
        wieder = client.post(
            f"/api/shop/orders/{order['id']}/demo-pay",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )
        assert wieder.status_code == 200
        assert len(client.get("/api/shop/subscriptions", cookies=user_cookies).json()) == 1
        assert len(client.get("/api/shop/entitlements", cookies=user_cookies).json()) == 1

    def test_foreign_order_is_invisible(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"]).json()

        fremd = client.get(f"/api/shop/orders/{order['id']}", cookies=owner_cookies)
        assert fremd.status_code == 404

        eigen = client.get(f"/api/shop/orders/{order['id']}", cookies=user_cookies)
        assert eigen.status_code == 200

    def test_list_shows_only_own_orders(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        erste = _order(client, user_cookies, user_csrf_token, plan["id"]).json()
        zweite = _order(client, user_cookies, user_csrf_token, plan["id"]).json()

        eigene = client.get("/api/shop/orders", cookies=user_cookies).json()
        assert {eintrag["id"] for eintrag in eigene} == {erste["id"], zweite["id"]}

        fremde = client.get("/api/shop/orders", cookies=owner_cookies).json()
        assert fremde == []

    def test_billing_mode_validation_and_manual_prepaid_expiry(
        self, client: TestClient, db: Session, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)

        # Explizites subscription mit > 1 Monat wird abgelehnt (422).
        bad = _order(
            client, user_cookies, user_csrf_token, plan["id"],
            months=3, billing_mode="subscription",
        )
        assert bad.status_code == 422

        # Weggelassenes billing_mode bei months=3 normalisiert auf prepaid.
        norm = _order(
            client, user_cookies, user_csrf_token, plan["id"], months=3,
        )
        assert norm.status_code == 200, norm.text
        assert norm.json()["billing_mode"] == "prepaid"
        user_id = db.query(ShopOrder).filter(ShopOrder.id == norm.json()["id"]).one().user_id

        # Manuelle Admin-Bestellung legt Prepaid-Abo an und laeuft nach Fristablauf aus.
        manual = client.post(
            "/api/shop/admin/orders",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={
                "user_id": user_id,
                "plan_id": plan["id"],
                "months": 1,
                "mark_paid": True,
            },
        )
        assert manual.status_code == 200, manual.text
        m_data = manual.json()
        assert m_data["billing_mode"] == "prepaid"
        sub = db.query(ShopSubscription).filter(ShopSubscription.order_id == m_data["id"]).one()
        assert sub.billing_mode == "prepaid"
        assert sub.provider_reference is None
        sub.current_period_end = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()

        expired = lifecycle_purge_service.expire_due_prepaid_subscriptions(db)
        assert expired >= 1
        db.expire_all()
        assert db.query(ShopSubscription).filter(ShopSubscription.id == sub.id).one().status == "cancelled"

    def test_extend_idempotency_key_and_provisioning_status(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "ord-idem-1"},
            json={"plan_id": plan["id"], "months": 1, "billing_mode": "prepaid"},
        )
        assert order.status_code == 200, order.text
        paid = client.post(
            f"/api/shop/orders/{order.json()['id']}/demo-pay",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert paid.status_code == 200
        assert "provisioning_status" in paid.json()

        sub_id = client.get("/api/shop/subscriptions", cookies=user_cookies).json()[0]["id"]
        ext1 = client.post(
            f"/api/shop/subscriptions/{sub_id}/extend",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "ext-idem-1"},
            json={"months": 1},
        )
        ext2 = client.post(
            f"/api/shop/subscriptions/{sub_id}/extend",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "ext-idem-1"},
            json={"months": 1},
        )
        assert ext1.status_code == 200 and ext2.status_code == 200
        assert ext1.json()["id"] == ext2.json()["id"]

    def test_coupon_half_up_rounding_pending_reservation_and_stripe_resync(
        self, client: TestClient, db: Session, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        # 990 * 15% = 148.5 -> Half-Up 149 Cent (nicht 148 Banker's Rounding).
        plan = _create_plan(client, owner_cookies, csrf_token, price_cents=990)
        coupon_res = client.post(
            "/api/shop/coupons",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={
                "code": "HALFUP15",
                "name": "Half Up",
                "discount_type": "percent",
                "discount_value": 15,
                "max_redemptions": 1,
            },
        )
        assert coupon_res.status_code == 200, coupon_res.text
        cid = coupon_res.json()["id"]

        o1 = _order(client, user_cookies, user_csrf_token, plan["id"], coupon_code="HALFUP15")
        assert o1.status_code == 200, o1.text
        assert o1.json()["coupon_discount_cents"] == 149

        # Offene Bestellung reserviert den letzten Einloese-Slot (max_redemptions=1).
        o2 = _order(client, user_cookies, user_csrf_token, plan["id"], coupon_code="HALFUP15")
        assert o2.status_code == 422

        # Coupon-Aenderung re-synct zu Stripe, wenn ein Promotion Code existiert.
        coupon_row = db.query(ShopCoupon).filter(ShopCoupon.id == cid).one()
        coupon_row.stripe_promotion_code_id = "promo_old_1"
        coupon_row.stripe_coupon_id = "coup_old_1"
        db.commit()

        called: list[str] = []

        def fake_post(path, form, secret, **_kwargs):
            called.append(path)
            if path == "/coupons":
                return {"id": "coup_new_2"}
            if path == "/promotion_codes":
                return {"id": "promo_new_2"}
            return {"id": "promo_old_1", "active": False}

        from services import stripe_settings_service
        from unittest.mock import patch

        stripe_settings_service.set_secret_key("sk_test_coupon_resync")
        with patch("services.stripe_service._post_form", side_effect=fake_post):
            upd = client.patch(
                f"/api/shop/coupons/{cid}",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"discount_value": 20},
            )
        assert upd.status_code == 200, upd.text
        assert upd.json()["stripe_promotion_code_id"] == "promo_new_2"
        assert "/coupons" in called and "/promotion_codes" in called

    def test_idempotency_isolation_blank_key_reservation_expiry_and_extend_negatives(
        self, client: TestClient, db: Session, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        from unittest.mock import patch
        from services import stripe_service, stripe_settings_service

        plan = _create_plan(client, owner_cookies, csrf_token, price_cents=1000)

        # 1. Gleicher Idempotency-Key bei zwei unterschiedlichen Nutzern liefert getrennte Bestellungen
        r_u = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "shared-idem-k"},
            json={"plan_id": plan["id"], "months": 1},
        )
        r_o = client.post(
            "/api/shop/orders",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token, "Idempotency-Key": "shared-idem-k"},
            json={"plan_id": plan["id"], "months": 1},
        )
        assert r_u.status_code == 200 and r_o.status_code == 200
        assert r_u.json()["id"] != r_o.json()["id"]

        # 2. Leerzeichen-Idempotency-Key wird wie None behandelt (keine Kollision)
        b1 = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "   "},
            json={"plan_id": plan["id"], "months": 1},
        )
        b2 = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "   "},
            json={"plan_id": plan["id"], "months": 1},
        )
        assert b1.status_code == 200 and b2.status_code == 200 and b1.json()["id"] != b2.json()["id"]

        # 3. Coupon-Reservierung >30 Min alt oder storniert gibt Slot frei; StripeError beim PATCH wird abgefangen
        c_res = client.post(
            "/api/shop/coupons",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={"code": "EXPIRESLOT1", "name": "Expire", "discount_type": "percent", "discount_value": 10, "max_redemptions": 1},
        )
        assert c_res.status_code == 200
        cid = c_res.json()["id"]
        slot1 = _order(client, user_cookies, user_csrf_token, plan["id"], coupon_code="EXPIRESLOT1")
        assert slot1.status_code == 200
        assert _order(client, user_cookies, user_csrf_token, plan["id"], coupon_code="EXPIRESLOT1").status_code == 422

        slot_row = db.query(ShopOrder).filter(ShopOrder.id == slot1.json()["id"]).one()
        slot_row.created_at = datetime.now(timezone.utc) - timedelta(minutes=35)
        db.commit()
        slot2 = _order(client, user_cookies, user_csrf_token, plan["id"], coupon_code="EXPIRESLOT1")
        assert slot2.status_code == 200

        slot2_row = db.query(ShopOrder).filter(ShopOrder.id == slot2.json()["id"]).one()
        slot2_row.status = "cancelled"
        db.commit()
        assert _order(client, user_cookies, user_csrf_token, plan["id"], coupon_code="EXPIRESLOT1").status_code == 200

        c_row = db.query(ShopCoupon).filter(ShopCoupon.id == cid).one()
        c_row.stripe_promotion_code_id = "promo_stale_1"
        c_row.stripe_coupon_id = "coup_stale_1"
        db.commit()
        stripe_settings_service.set_secret_key("sk_test_coupon_fail")
        with patch("services.stripe_service._post_form", side_effect=stripe_service.StripeError("down", 502)):
            upd = client.patch(
                f"/api/shop/coupons/{cid}",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"discount_value": 15},
            )
        assert upd.status_code == 200
        assert upd.json()["discount_value"] == 15
        assert upd.json()["stripe_promotion_code_id"] is None

        # 4. /subscriptions/{id}/extend Negativfaelle: fremdes Abo (404), aktives recurring Abo (400/422)
        paid_sub = client.post(
            f"/api/shop/orders/{r_u.json()['id']}/demo-pay",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert paid_sub.status_code == 200
        sub_id = client.get("/api/shop/subscriptions", cookies=user_cookies).json()[0]["id"]
        assert (
            client.post(
                f"/api/shop/subscriptions/{sub_id}/extend",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"months": 1},
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/shop/subscriptions/{sub_id}/extend",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
                json={"months": 1},
            ).status_code
            == 409
        )
        sub_row = db.query(ShopSubscription).filter(ShopSubscription.id == sub_id).one()
        sub_row.billing_mode = "prepaid"
        sub_row.status = "cancelled"
        db.commit()
        assert (
            client.post(
                f"/api/shop/subscriptions/{sub_id}/extend",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
                json={"months": -1},
            ).status_code
            == 422
        )
