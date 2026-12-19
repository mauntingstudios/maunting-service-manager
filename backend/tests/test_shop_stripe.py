"""Stripe-Vorbereitung des Shops: Checkout, Signaturpruefung, Idempotenz."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import ShopEntitlement, ShopInvoice, ShopOrder, ShopPaymentEvent, ShopSubscription, User
from services import shop_order_service, shop_seller_settings_service, stripe_service, stripe_settings_service

WEBHOOK_SECRET = "whsec_test_secret_not_real"


def _plan(client: TestClient, owner_cookies: dict, csrf_token: str) -> dict:
    res = client.post(
        "/api/shop/plans",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={
            "game_type": "palworld",
            "name": f"Palworld Stripe {uuid4().hex[:8]}",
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
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


def _order(
    client: TestClient,
    user_cookies: dict,
    user_csrf_token: str,
    plan_id: int,
    months: int = 1,
) -> dict:
    res = client.post(
        "/api/shop/orders",
        cookies=user_cookies,
        headers={"X-CSRF-Token": user_csrf_token},
        json={"plan_id": plan_id, "months": months},
    )
    assert res.status_code == 200, res.text
    return res.json()


def _configure() -> None:
    stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
    stripe_settings_service.set_webhook_secret(WEBHOOK_SECRET)


def _sign(payload: bytes, stamp: int | None = None) -> str:
    t = stamp if stamp is not None else int(time.time())
    digest = hmac.new(
        WEBHOOK_SECRET.encode(), f"{t}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return f"t={t},v1={digest}"


def _event(
    order_id: int,
    event_id: str = "evt_test_1",
    typ: str = "checkout.session.completed",
    subscription: str | None = None,
) -> dict:
    session: dict = {
        "id": "cs_test_123",
        "metadata": {"order_id": str(order_id)},
    }
    if typ == "checkout.session.completed":
        session["payment_status"] = "paid"
    if subscription:
        session["subscription"] = subscription
    return {"id": event_id, "type": typ, "data": {"object": session}}


def _invoice_event(
    order_id: int,
    subscription: str,
    *,
    event_id: str,
    typ: str = "invoice.paid",
    period_end: int | None = None,
) -> dict:
    return {
        "id": event_id,
        "type": typ,
        "data": {
            "object": {
                "subscription": subscription,
                "parent": {
                    "subscription_details": {
                        "subscription": subscription,
                        "metadata": {"order_id": str(order_id)},
                    }
                },
                "lines": {
                    "data": [
                        {
                            "period": {
                                "start": int(time.time()),
                                "end": period_end or int(time.time()) + 30 * 86400,
                            }
                        }
                    ]
                },
            }
        },
    }


def _subscription_event(
    subscription: str,
    *,
    event_id: str,
    typ: str,
    status: str,
    cancel_at_period_end: bool = False,
) -> dict:
    return {
        "id": event_id,
        "type": typ,
        "data": {
            "object": {
                "id": subscription,
                "status": status,
                "cancel_at_period_end": cancel_at_period_end,
                "current_period_end": int(time.time()) + 30 * 86400,
            }
        },
    }


def _post_webhook(client: TestClient, payload: bytes):
    return client.post(
        "/api/shop/stripe/webhook",
        content=payload,
        headers={"Stripe-Signature": _sign(payload)},
    )


class TestStripeCheckout:
    def test_checkout_without_keys_is_rejected(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])
        res = client.post(
            f"/api/shop/orders/{order['id']}/checkout",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert res.status_code == 409

    def test_checkout_stores_session_and_redirects(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
        monkeypatch,
    ):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])

        aufrufe: list[list[tuple[str, str]]] = []

        def fake_post(path, data, secret, **_kwargs):
            aufrufe.append(list(data))
            assert secret == "sk_test_placeholder_not_real"
            return {"id": "cs_test_999", "url": "https://checkout.stripe.test/999"}

        monkeypatch.setattr(stripe_service, "_post_form", fake_post)

        res = client.post(
            f"/api/shop/orders/{order['id']}/checkout",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert res.status_code == 200, res.text
        assert res.json()["checkout_url"] == "https://checkout.stripe.test/999"

        felder = dict(aufrufe[0])
        assert felder["line_items[0][price_data][unit_amount]"] == str(order["gross_cents"])
        assert felder["metadata[order_id]"] == str(order["id"])
        assert felder["mode"] == "subscription"

        gespeichert = client.get(
            f"/api/shop/orders/{order['id']}", cookies=user_cookies
        ).json()
        assert gespeichert["payment_provider"] == "stripe"
        assert gespeichert["payment_reference"] == "cs_test_999"

    def test_post_form_serializes_tuple_list_without_typeerror(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
        monkeypatch,
    ):
        import httpx
        from urllib.parse import parse_qsl

        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])

        captured: list[tuple[str, str, list[tuple[str, str]]]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body_bytes = request.read()
            captured.append(
                (
                    request.url.path,
                    request.headers.get("content-type", ""),
                    parse_qsl(body_bytes.decode("utf-8")),
                )
            )
            return httpx.Response(
                200,
                json={
                    "id": "cs_test_" + "a" * 58,
                    "url": "https://checkout.stripe.test/transport",
                },
            )

        transport = httpx.MockTransport(handler)
        real_client = httpx.Client(transport=transport)
        monkeypatch.setattr(stripe_service.httpx, "post", real_client.post)

        try:
            res = client.post(
                f"/api/shop/orders/{order['id']}/checkout",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
                json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
            )
        finally:
            real_client.close()

        assert res.status_code == 200, res.text
        assert res.json()["checkout_url"] == "https://checkout.stripe.test/transport"
        gespeichert = client.get(
            f"/api/shop/orders/{order['id']}", cookies=user_cookies
        ).json()
        assert gespeichert["payment_reference"] == "cs_test_" + "a" * 58
        assert len(captured) == 1
        path, content_type, form_pairs = captured[0]
        assert path.endswith("/checkout/sessions")
        assert content_type == "application/x-www-form-urlencoded"
        felder = dict(form_pairs)
        assert felder["metadata[order_id]"] == str(order["id"])
        assert felder["line_items[0][price_data][unit_amount]"] == str(order["gross_cents"])

    def test_foreign_order_checkout_is_invisible(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])
        res = client.post(
            f"/api/shop/orders/{order['id']}/checkout",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert res.status_code == 404


class TestStripeWebhook:
    def test_completed_session_marks_order_paid(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])
        payload = json.dumps(_event(order["id"])).encode()

        res = client.post(
            "/api/shop/stripe/webhook",
            content=payload,
            headers={"Stripe-Signature": _sign(payload)},
        )
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "processed"

        gespeichert = client.get(
            f"/api/shop/orders/{order['id']}", cookies=user_cookies
        ).json()
        assert gespeichert["status"] == "paid"
        assert gespeichert["payment_provider"] == "stripe"
        assert gespeichert["payment_reference"] == "cs_test_123"
        assert len(client.get("/api/shop/subscriptions", cookies=user_cookies).json()) == 1
        assert len(client.get("/api/shop/entitlements", cookies=user_cookies).json()) == 1

        wieder = client.post(
            "/api/shop/stripe/webhook",
            content=payload,
            headers={"Stripe-Signature": _sign(payload)},
        )
        assert wieder.status_code == 200
        assert wieder.json()["status"] == "duplicate"
        assert len(client.get("/api/shop/subscriptions", cookies=user_cookies).json()) == 1

    def test_bad_signature_is_rejected_without_state_change(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])
        payload = json.dumps(_event(order["id"])).encode()

        falsch = hmac.new(b"wrong", payload, hashlib.sha256).hexdigest()
        res = client.post(
            "/api/shop/stripe/webhook",
            content=payload,
            headers={"Stripe-Signature": f"t={int(time.time())},v1={falsch}"},
        )
        assert res.status_code == 400
        gespeichert = client.get(
            f"/api/shop/orders/{order['id']}", cookies=user_cookies
        ).json()
        assert gespeichert["status"] == "pending_payment"
        assert client.get("/api/shop/entitlements", cookies=user_cookies).json() == []

    def test_old_signature_is_rejected(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])
        payload = json.dumps(_event(order["id"])).encode()
        alt = int(time.time()) - 3600
        res = client.post(
            "/api/shop/stripe/webhook",
            content=payload,
            headers={"Stripe-Signature": _sign(payload, stamp=alt)},
        )
        assert res.status_code == 400


class TestStripeKeys:
    def test_status_hides_secrets(
        self, client: TestClient, owner_cookies: dict, csrf_token: str
    ):
        res = client.put(
            "/api/shop/stripe/keys",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={
                "secret_key": "sk_test_placeholder_not_real",
                "webhook_secret": WEBHOOK_SECRET,
                "publishable_key": "pk_test_public_not_real",
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["configured"] is True
        assert body["mode"] == "test"
        assert body["publishable_key"] == "pk_test_public_not_real"
        assert "secret_key" not in body
        assert "webhook_secret" not in body

        status = client.get("/api/shop/stripe/status", cookies=owner_cookies)
        assert status.status_code == 200
        assert status.json()["configured"] is True

    def test_regular_user_cannot_set_keys(
        self, client: TestClient, user_cookies: dict, user_csrf_token: str
    ):
        res = client.put(
            "/api/shop/stripe/keys",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"secret_key": "sk_test_placeholder_not_real"},
        )
        assert res.status_code == 403


class TestStripeBilling:
    def _ablauf(self, client, owner_cookies, csrf_token, user_cookies, user_csrf_token, monkeypatch, months: int = 1):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"], months=months)
        aufrufe: list[list[tuple[str, str]]] = []

        def fake_post(path, data, secret, **_kwargs):
            aufrufe.append(list(data))
            return {"id": "cs_test_999", "url": "https://checkout.stripe.test/999"}

        monkeypatch.setattr(stripe_service, "_post_form", fake_post)
        res = client.post(
            f"/api/shop/orders/{order['id']}/checkout",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert res.status_code == 200, res.text
        return order, dict(aufrufe[0])

    def test_monthly_order_uses_subscription_mode(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str, monkeypatch,
    ):
        order, felder = self._ablauf(
            client, owner_cookies, csrf_token, user_cookies, user_csrf_token, monkeypatch
        )
        assert felder["mode"] == "subscription"
        assert felder["line_items[0][price_data][recurring][interval]"] == "month"
        assert felder["line_items[0][price_data][unit_amount]"] == str(order["gross_cents"])
        assert felder["subscription_data[metadata][order_id]"] == str(order["id"])

    def test_prepaid_year_uses_single_payment(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str, monkeypatch,
    ):
        order, felder = self._ablauf(
            client, owner_cookies, csrf_token, user_cookies, user_csrf_token, monkeypatch, months=12
        )
        assert felder["mode"] == "payment"
        assert "line_items[0][price_data][recurring][interval]" not in felder
        assert felder["line_items[0][price_data][unit_amount]"] == str(order["gross_cents"])

    def _abo_starten(self, client, owner_cookies, csrf_token, user_cookies, user_csrf_token, db: Session, sub_id: str = "sub_test_1"):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])
        payload = json.dumps(
            _event(order["id"], subscription=sub_id)
        ).encode()
        assert _post_webhook(client, payload).status_code == 200
        return order

    def test_checkout_completed_attaches_stripe_subscription(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str, db: Session,
    ):
        self._abo_starten(
            client, owner_cookies, csrf_token, user_cookies, user_csrf_token, db
        )
        db.expire_all()
        abo = db.query(ShopSubscription).first()
        assert abo is not None
        assert abo.provider_reference == "sub_test_1"

    def test_invoice_paid_reactivates_and_extends(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str, db: Session,
    ):
        order = self._abo_starten(
            client, owner_cookies, csrf_token, user_cookies, user_csrf_token, db
        )
        db.expire_all()
        abo = db.query(ShopSubscription).first()
        abo.status = "past_due"
        db.query(ShopEntitlement).update({"status": "suspended"})
        db.commit()

        ende = int(time.time()) + 90 * 86400
        event = _invoice_event(order["id"], "sub_test_1", event_id="evt_inv_paid", period_end=ende)
        payload = json.dumps(event).encode()
        assert _post_webhook(client, payload).status_code == 200

        db.expire_all()
        abo = db.query(ShopSubscription).first()
        assert abo.status == "active"
        assert int(abo.current_period_end.timestamp()) >= ende - 5
        assert db.query(ShopEntitlement).first().status == "active"

    def test_payment_failed_keeps_grace(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str, db: Session,
    ):
        order = self._abo_starten(
            client, owner_cookies, csrf_token, user_cookies, user_csrf_token, db
        )
        event = _invoice_event(
            order["id"], "sub_test_1", event_id="evt_inv_failed", typ="invoice.payment_failed"
        )
        payload = json.dumps(event).encode()
        assert _post_webhook(client, payload).status_code == 200

        db.expire_all()
        assert db.query(ShopSubscription).first().status == "past_due"
        assert db.query(ShopEntitlement).first().status == "active"

    def test_unpaid_suspends_and_deleted_revokes(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str, db: Session,
    ):
        self._abo_starten(
            client, owner_cookies, csrf_token, user_cookies, user_csrf_token, db
        )
        unpaid = _subscription_event(
            "sub_test_1", event_id="evt_sub_unpaid",
            typ="customer.subscription.updated", status="unpaid",
        )
        assert _post_webhook(client, json.dumps(unpaid).encode()).status_code == 200
        db.expire_all()
        assert db.query(ShopSubscription).first().status == "past_due"
        assert db.query(ShopEntitlement).first().status == "suspended"

        geloescht = _subscription_event(
            "sub_test_1", event_id="evt_sub_deleted",
            typ="customer.subscription.deleted", status="canceled",
        )
        assert _post_webhook(client, json.dumps(geloescht).encode()).status_code == 200
        db.expire_all()
        assert db.query(ShopSubscription).first().status == "cancelled"
        assert db.query(ShopEntitlement).first().status == "revoked"


class TestStripeHardening:
    def test_order_idempotency_key_and_checkout_session_reuse(
        self, client: TestClient, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str, monkeypatch,
    ):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)

        r1 = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "checkout-key-1"},
            json={"plan_id": plan["id"], "months": 1},
        )
        r2 = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "checkout-key-1"},
            json={"plan_id": plan["id"], "months": 1},
        )
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json()["id"] == r2.json()["id"]

        stripe_calls: list[str] = []

        def fake_post(path, data, secret, **_kwargs):
            stripe_calls.append(path)
            return {"id": "cs_reuse_1", "url": "https://checkout.stripe.test/reuse1"}

        def fake_get(path, secret):
            return {"id": "cs_reuse_1", "status": "open", "url": "https://checkout.stripe.test/reuse1"}

        monkeypatch.setattr(stripe_service, "_post_form", fake_post)
        monkeypatch.setattr(stripe_service, "_get_json", fake_get)

        c1 = client.post(
            f"/api/shop/orders/{r1.json()['id']}/checkout",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        c2 = client.post(
            f"/api/shop/orders/{r1.json()['id']}/checkout",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert c1.status_code == 200 and c2.status_code == 200
        assert c1.json()["checkout_url"] == c2.json()["checkout_url"]
        assert len(stripe_calls) == 1

    def test_duplicate_checkout_payment_auto_refunds_second_pi(
        self, client: TestClient, db: Session, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str, monkeypatch,
    ):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])

        def _cs_event(event_id: str, cs_id: str, pi_id: str) -> bytes:
            return json.dumps({
                "id": event_id,
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": cs_id,
                        "payment_intent": pi_id,
                        "payment_status": "paid",
                        "currency": "eur",
                        "amount_total": order["gross_cents"],
                        "metadata": {"order_id": str(order["id"])},
                    }
                },
            }).encode()

        p1 = _cs_event("evt_first_pay", "cs_first_1", "pi_first_1")
        assert client.post("/api/shop/stripe/webhook", content=p1, headers={"Stripe-Signature": _sign(p1)}).status_code == 200

        refund_calls: list[dict] = []
        monkeypatch.setattr(
            stripe_service,
            "create_refund",
            lambda pi, **kw: refund_calls.append({"pi": pi, **kw}) or {"id": "re_dup_2"},
        )
        p2 = _cs_event("evt_second_pay", "cs_second_2", "pi_second_2")
        res2 = client.post("/api/shop/stripe/webhook", content=p2, headers={"Stripe-Signature": _sign(p2)})
        assert res2.status_code == 200
        assert len(refund_calls) == 1
        assert refund_calls[0]["pi"] == "pi_second_2"

    def test_out_of_order_webhook_defers_503_and_non_dup_integrity_error_raises(
        self, client: TestClient, db: Session, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str, monkeypatch,
    ):
        _configure()
        # Out-of-order invoice.paid vor checkout.session.completed -> 503 und kein ShopPaymentEvent.
        defer_payload = json.dumps({
            "id": "evt_out_of_order_inv",
            "type": "invoice.paid",
            "data": {"object": {"subscription": "sub_not_yet_created", "lines": {"data": []}}},
        }).encode()
        res_defer = client.post(
            "/api/shop/stripe/webhook",
            content=defer_payload,
            headers={"Stripe-Signature": _sign(defer_payload)},
        )
        assert res_defer.status_code == 503
        assert (
            db.query(ShopPaymentEvent)
            .filter(ShopPaymentEvent.event_id == "evt_out_of_order_inv")
            .first()
            is None
        )

        # Unbekanntes Event -> 200 ignored.
        unk_payload = json.dumps({"id": "evt_unknown_noop", "type": "account.updated", "data": {"object": {}}}).encode()
        res_unk = client.post(
            "/api/shop/stripe/webhook",
            content=unk_payload,
            headers={"Stripe-Signature": _sign(unk_payload)},
        )
        assert res_unk.status_code == 200

        # Nicht-Duplikat IntegrityError innerhalb der Event-Verarbeitung wird NICHT als duplicate verschluckt.
        monkeypatch.setattr(
            shop_order_service,
            "_handle_invoice_paid",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                IntegrityError("INSERT", {}, Exception("violates check constraint"))
            ),
        )
        with pytest.raises(IntegrityError):
            shop_order_service.handle_payment_event(
                db,
                {
                    "id": "evt_real_integrity_err",
                    "type": "invoice.paid",
                    "data": {"object": {"subscription": "sub_x"}},
                },
            )
        db.rollback()

    def test_renewal_invoice_created_and_counted_in_admin_stats(
        self, client: TestClient, db: Session, owner_cookies: dict, csrf_token: str,
        user_cookies: dict, user_csrf_token: str,
    ):
        _configure()
        shop_seller_settings_service.update({
            "name": "Maunting Test",
            "street": "Str 1",
            "postal_code": "12345",
            "city": "Berlin",
            "country": "DE",
            "email": "re@example.invalid",
            "vat_id": "DE123456789",
            "small_business": False,
        })
        plan = _plan(client, owner_cookies, csrf_token)
        order_res = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={
                "plan_id": plan["id"],
                "months": 1,
                "buyer_name": "Max Testkunde",
                "buyer_street": "Kundenweg 7",
                "buyer_postal_code": "54321",
                "buyer_city": "Kundenstadt",
                "buyer_country": "DE",
                "buyer_email": "kunde@example.invalid",
            },
        )
        assert order_res.status_code == 200, order_res.text
        order = order_res.json()
        p_init = json.dumps(_event(order["id"], event_id="evt_ren_init", subscription="sub_ren_1")).encode()
        assert client.post("/api/shop/stripe/webhook", content=p_init, headers={"Stripe-Signature": _sign(p_init)}).status_code == 200

        end_ts = int(time.time()) + 60 * 86400
        p_ren = json.dumps({
            "id": "evt_ren_inv_1",
            "type": "invoice.paid",
            "data": {
                "object": {
                    "id": "in_renew_1",
                    "subscription": "sub_ren_1",
                    "billing_reason": "subscription_cycle",
                    "amount_paid": 699,
                    "currency": "eur",
                    "lines": {"data": [{"period": {"end": end_ts}}]},
                }
            },
        }).encode()
        res_ren = client.post("/api/shop/stripe/webhook", content=p_ren, headers={"Stripe-Signature": _sign(p_ren)})
        assert res_ren.status_code == 200, res_ren.text

        db.expire_all()
        ren_invs = db.query(ShopInvoice).filter(ShopInvoice.stripe_invoice_id == "in_renew_1").all()
        assert len(ren_invs) == 1
        assert ren_invs[0].gross_cents == 699

        stats = client.get("/api/shop/admin/stats", cookies=owner_cookies)
        assert stats.status_code == 200, stats.text
        assert stats.json()["paid_gross_cents"] >= order["gross_cents"] + 699

    def test_checkout_fails_closed_on_stripe_error_and_detects_coupon_drift(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        from models import ShopCoupon

        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        c_res = client.post(
            "/api/shop/coupons",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={
                "code": "DRIFT10",
                "name": "Drift 10",
                "discount_type": "percent",
                "discount_value": 10,
            },
        )
        assert c_res.status_code == 200
        order_res = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"plan_id": plan["id"], "months": 1, "coupon_code": "DRIFT10"},
        )
        assert order_res.status_code == 200
        order_id = order_res.json()["id"]

        # 1. Bestehende Session cs_ darf bei transientem StripeError KEINE zweite Session anlegen
        row = db.query(ShopOrder).filter(ShopOrder.id == order_id).one()
        row.payment_provider = "stripe"
        row.payment_reference = "cs_existing_1"
        db.commit()

        monkeypatch.setattr(
            stripe_service,
            "get_checkout_session",
            lambda _sid: (_ for _ in ()).throw(stripe_service.StripeError("Netzwerkfehler")),
        )
        r_fail = client.post(
            f"/api/shop/orders/{order_id}/checkout",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert r_fail.status_code == 502

        # 2. Gutschein-Rabatt hat sich seit Bestellungsanlage geaendert -> 409
        row.payment_reference = None
        coupon = db.query(ShopCoupon).filter(ShopCoupon.code == "DRIFT10").one()
        coupon.discount_value = 50
        db.commit()

        r_drift = client.post(
            f"/api/shop/orders/{order_id}/checkout",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert r_drift.status_code == 409

    def test_duplicate_pi_refund_webhook_does_not_revoke_legitimate_paid_order(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        _configure()
        plan = _plan(client, owner_cookies, csrf_token)
        order = _order(client, user_cookies, user_csrf_token, plan["id"])

        # Primaere Zahlung abgeschlossen
        p1 = json.dumps(
            _event(order["id"], event_id="evt_legit_1")
        ).encode()
        assert (
            client.post(
                "/api/shop/stripe/webhook",
                content=p1,
                headers={"Stripe-Signature": _sign(p1)},
            ).status_code
            == 200
        )

        # Zweite Doppelzahlung fuer dieselbe Bestellung loest Auto-Refund auf dup_pi aus
        monkeypatch.setattr(
            stripe_service,
            "create_refund",
            lambda *_a, **_kw: {"id": "re_dup_1"},
        )
        p_dup = json.dumps(
            {
                "id": "evt_dup_2",
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_dup_2",
                        "payment_status": "paid",
                        "payment_intent": "pi_duplicate_99",
                        "metadata": {"order_id": str(order["id"])},
                    }
                },
            }
        ).encode()
        assert (
            client.post(
                "/api/shop/stripe/webhook",
                content=p_dup,
                headers={"Stripe-Signature": _sign(p_dup)},
            ).status_code
            == 200
        )

        # Spaetere charge.refunded-Meldung fuer die erstattete Doppelzahlung darf Order NICHT auf refunded setzen
        p_ref = json.dumps(
            {
                "id": "evt_dup_refund_3",
                "type": "charge.refunded",
                "data": {
                    "object": {
                        "id": "ch_dup_99",
                        "payment_intent": "pi_duplicate_99",
                        "amount": order["gross_cents"],
                        "amount_refunded": order["gross_cents"],
                        "refunded": True,
                        "metadata": {"order_id": str(order["id"])},
                    }
                },
            }
        ).encode()
        res_ref = client.post(
            "/api/shop/stripe/webhook",
            content=p_ref,
            headers={"Stripe-Signature": _sign(p_ref)},
        )
        assert res_ref.status_code == 200
        db.expire_all()
        assert db.query(ShopOrder).filter(ShopOrder.id == order["id"]).one().status == "paid"

    def test_renewal_invoice_creation_is_idempotent_under_integrity_conflict(
        self,
        db: Session,
        client: TestClient,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        from services import shop_invoice_service

        _configure()
        shop_seller_settings_service.update({
            "name": "Maunting Test",
            "street": "Str 1",
            "postal_code": "12345",
            "city": "Berlin",
            "country": "DE",
            "email": "re@example.invalid",
            "vat_id": "DE123456789",
            "small_business": False,
        })
        plan = _plan(client, owner_cookies, csrf_token)
        order_res = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={
                "plan_id": plan["id"],
                "months": 1,
                "buyer_name": "Max",
                "buyer_street": "Str 1",
                "buyer_postal_code": "12345",
                "buyer_city": "Berlin",
                "buyer_country": "DE",
                "buyer_email": "max@example.invalid",
            },
        )
        order = db.query(ShopOrder).filter(ShopOrder.id == order_res.json()["id"]).one()
        inv_dict = {"id": "in_race_1", "amount_paid": 699}
        first = shop_invoice_service.ensure_renewal_invoice_for_stripe_invoice(db, order, inv_dict)
        db.commit()
        assert first is not None

        # Simuliere parallelen Konflikt beim zweiten Aufruf trotz leerer Vorpruefung
        orig = shop_invoice_service._build_and_store_invoice

        def _conflict(*_a, **_kw):
            raise IntegrityError("INSERT", {}, Exception("uq_shop_invoices_stripe_invoice_id"))

        monkeypatch.setattr(shop_invoice_service, "_build_and_store_invoice", _conflict)
        recovered = shop_invoice_service.ensure_renewal_invoice_for_stripe_invoice(db, order, inv_dict)
        monkeypatch.setattr(shop_invoice_service, "_build_and_store_invoice", orig)
        assert recovered is not None and recovered.id == first.id

    def test_expired_session_replaced_same_pi_no_refund_concurrent_flush_and_deferrals(
        self,
        db: Session,
        client: TestClient,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        """Abgelaufene Session wird neu angelegt; gleiches PI bei zweitem Webhook erstattet nicht; Race beim Order-Flush liefert Bestand; Dispute/Refund out-of-order liefert 503."""
        from services import shop_order_service

        _configure()
        plan = _plan(client, owner_cookies, csrf_token)

        # 1. Abgelaufene Checkout-Session darf NICHT wiederverwendet werden
        o_res = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "exp-sess-1"},
            json={"plan_id": plan["id"], "months": 1},
        )
        assert o_res.status_code == 200
        oid = o_res.json()["id"]
        o_row = db.query(ShopOrder).filter(ShopOrder.id == oid).one()
        o_row.payment_provider = "stripe"
        o_row.payment_reference = "cs_expired_old"
        db.commit()

        created: list[int] = []
        monkeypatch.setattr(stripe_service, "get_checkout_session", lambda _cs: {"id": _cs, "status": "expired"})
        monkeypatch.setattr(
            stripe_service,
            "create_checkout_session",
            lambda order, _item, **_kw: created.append(order.id) or ("cs_fresh_new", "https://checkout.stripe.com/c/pay/cs_fresh_new"),
        )
        chk = client.post(
            f"/api/shop/orders/{oid}/checkout",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert chk.status_code == 200
        assert chk.json()["checkout_url"].endswith("cs_fresh_new") and created == [oid]

        # 2. Zweiter Webhook mit demselben payment_intent loest KEIN Auto-Refund aus
        refunds: list[str] = []
        monkeypatch.setattr(stripe_service, "create_refund", lambda pi, **_kw: refunds.append(pi) or {"id": "re_nope"})
        p1 = json.dumps({
            "id": "evt_same_pi_1",
            "type": "checkout.session.completed",
            "data": {"object": {"id": "cs_fresh_new", "payment_intent": "pi_same_ok", "payment_status": "paid", "currency": "eur", "amount_total": o_res.json()["gross_cents"], "metadata": {"order_id": str(oid)}}},
        }).encode()
        p2 = json.dumps({
            "id": "evt_same_pi_2",
            "type": "checkout.session.completed",
            "data": {"object": {"id": "cs_fresh_new", "payment_intent": "pi_same_ok", "payment_status": "paid", "currency": "eur", "amount_total": o_res.json()["gross_cents"], "metadata": {"order_id": str(oid)}}},
        }).encode()
        with patch("services.server_provisioning_service.provision_server", lambda *_a, **_kw: 1), patch("services.server_dns_service.provision_server_subdomain"):
            assert client.post("/api/shop/stripe/webhook", content=p1, headers={"Stripe-Signature": _sign(p1)}).status_code == 200
            assert client.post("/api/shop/stripe/webhook", content=p2, headers={"Stripe-Signature": _sign(p2)}).status_code == 200
        assert refunds == []

        # 3. _flush_new_order_or_existing liefert bei IntegrityError bestehenden Datensatz
        existing_row = db.query(ShopOrder).filter(ShopOrder.id == oid).one()
        dup_order = ShopOrder(
            number="MSM-2026-888111",
            user_id=existing_row.user_id,
            status="pending_payment",
            currency="EUR",
            billing_interval="month",
            billing_mode="prepaid",
            months=1,
            net_cents=100,
            tax_cents=19,
            gross_cents=119,
            idempotency_key="exp-sess-1",
        )
        winner = shop_order_service._flush_new_order_or_existing(
            db, dup_order, user_id=existing_row.user_id, clean_idem="exp-sess-1"
        )
        assert winner is not None and winner.id == existing_row.id

        # 4. Out-of-order charge.dispute.created, charge.dispute.closed & charge.refunded ohne Zielbestellung -> 503
        for idx, typ in enumerate(("charge.dispute.created", "charge.dispute.closed", "charge.refunded")):
            evt = json.dumps({
                "id": f"evt_ooo_{idx}",
                "type": typ,
                "data": {"object": {"id": f"obj_{idx}", "payment_intent": "pi_unknown_future_1", "status": "lost", "refunded": True}},
            }).encode()
            assert client.post("/api/shop/stripe/webhook", content=evt, headers={"Stripe-Signature": _sign(evt)}).status_code == 503

        # 5. subscription_create invoice.paid legt keine doppelte Verlaengerungsrechnung an
        inv_cnt_before = db.query(ShopInvoice).filter(ShopInvoice.order_id == oid).count()
        sub_create_evt = json.dumps({
            "id": "evt_inv_sub_create",
            "type": "invoice.paid",
            "data": {"object": {"id": "in_first_create", "billing_reason": "subscription_create", "subscription": "sub_unknown_1", "amount_paid": o_res.json()["gross_cents"]}},
        }).encode()
        assert client.post("/api/shop/stripe/webhook", content=sub_create_evt, headers={"Stripe-Signature": _sign(sub_create_evt)}).status_code in (200, 503)
        assert db.query(ShopInvoice).filter(ShopInvoice.order_id == oid).count() == inv_cnt_before

    def test_renewal_refund_credits_all_invoices_zero_renewal_and_unlimited_coupon(
        self,
        db: Session,
        client: TestClient,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        """Abo-Folgerefund storniert alle offenen Rechnungen; 0-Cent-Verlaengerung bleibt 0; unbegrenzter Coupon wird im Abo synchronisiert."""
        from services import shop_invoice_service

        _configure()
        shop_seller_settings_service.update({
            "name": "Maunting Test",
            "street": "Str 1",
            "postal_code": "12345",
            "city": "Berlin",
            "country": "DE",
            "email": "re@example.invalid",
            "vat_id": "DE123456789",
            "small_business": False,
        })
        plan = _plan(client, owner_cookies, csrf_token)

        # 1. Unbegrenzter nicht-synchronisierter Coupon muss im monatlichen Abo-Checkout synchronisiert werden
        c_res = client.post(
            "/api/shop/coupons",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={"code": "UNLIM20", "name": "20% unbegrenzt", "discount_type": "percent", "discount_value": 20},
        )
        assert c_res.status_code == 200
        o_cup = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "unlim-cup-1"},
            json={"plan_id": plan["id"], "months": 1, "coupon_code": "UNLIM20"},
        )
        assert o_cup.status_code == 200
        monkeypatch.setattr(
            stripe_service,
            "create_coupon_and_promotion_code",
            lambda **_kw: ("cp_unlim_1", "promo_unlim_1"),
        )
        monkeypatch.setattr(
            stripe_service,
            "create_checkout_session",
            lambda *_a, **kw: (kw.get("stripe_promotion_code_id") == "promo_unlim_1") and ("cs_unlim_1", "https://checkout.stripe.com/c/pay/cs_unlim_1"),
        )
        chk_res = client.post(
            f"/api/shop/orders/{o_cup.json()['id']}/checkout",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
        )
        assert chk_res.status_code == 200, chk_res.text

        # 2. Abo-Erstkauf + Monatsverlaengerung (2 Rechnungen, 2 payment_intent_map-Eintraege)
        o_sub = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token, "Idempotency-Key": "sub-ren-ref-1"},
            json={
                "plan_id": plan["id"],
                "months": 1,
                "buyer_name": "Max Mustermann",
                "buyer_street": "Musterstr. 1",
                "buyer_postal_code": "12345",
                "buyer_city": "Berlin",
                "buyer_country": "DE",
                "buyer_email": "max@example.invalid",
            },
        ).json()
        sub_oid = o_sub["id"]
        evt_pay = json.dumps({
            "id": "evt_sub_init_1",
            "type": "checkout.session.completed",
            "data": {"object": {
                "id": "cs_sub_init_1",
                "subscription": "sub_ren_ref_1",
                "payment_intent": "pi_month_1",
                "payment_status": "paid",
                "currency": "eur",
                "amount_total": o_sub["gross_cents"],
                "metadata": {"order_id": str(sub_oid)},
            }},
        }).encode()
        assert client.post("/api/shop/stripe/webhook", content=evt_pay, headers={"Stripe-Signature": _sign(evt_pay)}).status_code == 200

        # 0-Cent-Verlaengerung erzeugt KEINE Rechnung mit order.gross_cents
        order_row = db.query(ShopOrder).filter(ShopOrder.id == sub_oid).one()
        assert shop_invoice_service.ensure_renewal_invoice_for_stripe_invoice(
            db, order_row, {"id": "in_zero_1", "amount_paid": 0}
        ) is None

        # Bezahlte Monatsverlaengerung (pi_month_2 + zweite Rechnung)
        evt_ren = json.dumps({
            "id": "evt_sub_ren_2",
            "type": "invoice.paid",
            "data": {"object": {
                "id": "in_month_2",
                "billing_reason": "subscription_cycle",
                "subscription": "sub_ren_ref_1",
                "payment_intent": "pi_month_2",
                "amount_paid": o_sub["gross_cents"],
            }},
        }).encode()
        assert client.post("/api/shop/stripe/webhook", content=evt_ren, headers={"Stripe-Signature": _sign(evt_ren)}).status_code == 200
        assert db.query(ShopInvoice).filter(ShopInvoice.order_id == sub_oid, ShopInvoice.type == "invoice", ShopInvoice.status == "issued").count() == 2

        # Refund auf pi_month_2 darf NICHT als Duplikat verworfen werden und schreibt NUR die Monatsrechnung gut
        monkeypatch.setattr(stripe_service, "cancel_subscription_immediately", lambda *_a, **_kw: None)
        evt_ref2 = json.dumps({
            "id": "evt_sub_ref_2",
            "type": "charge.refunded",
            "data": {"object": {
                "id": "ch_month_2",
                "payment_intent": "pi_month_2",
                "refunded": True,
                "amount": o_sub["gross_cents"],
                "amount_refunded": o_sub["gross_cents"],
            }},
        }).encode()
        assert client.post("/api/shop/stripe/webhook", content=evt_ref2, headers={"Stripe-Signature": _sign(evt_ref2)}).status_code == 200
        db.expire_all()
        assert db.query(ShopOrder).filter(ShopOrder.id == sub_oid).one().status == "refunded"
        issued_left = db.query(ShopInvoice).filter(ShopInvoice.order_id == sub_oid, ShopInvoice.type == "invoice", ShopInvoice.status == "issued").all()
        assert len(issued_left) == 1
        assert issued_left[0].stripe_invoice_id is None
        credits = db.query(ShopInvoice).filter(ShopInvoice.order_id == sub_oid, ShopInvoice.type == "credit_note").all()
        assert len(credits) == 1
        month2_inv = db.query(ShopInvoice).filter(ShopInvoice.order_id == sub_oid, ShopInvoice.stripe_invoice_id == "in_month_2").one()
        assert month2_inv.status == "void"
        assert credits[0].reference_invoice_id == month2_inv.id

    def test_initial_subscription_refund_credits_initial_invoice_and_prepaid_extend_ignores_cancel_webhook(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        """Erstzahlungs-Refund eines Stripe-Abos schreibt Erstrechnung gut; Prepaid-Verlaengerung verarbeitet subscription.deleted mit 200 ohne Widerruf."""
        from models import Server, ShopEntitlement, ShopInvoice, ShopOrder, ShopSubscription
        from services import server_dns_service, server_provisioning_service, shop_seller_settings_service
        from services.operation_task_service import TASK_SERVER_PROVISION, create_or_reuse_task
        from services.server_provisioning_service import ProvisioningResult

        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        stripe_settings_service.set_webhook_secret(WEBHOOK_SECRET)
        shop_seller_settings_service.update({
            "name": "MauntingStudios GmbH",
            "street": "Testweg 1",
            "postal_code": "10115",
            "city": "Berlin",
            "country": "DE",
            "email": "rechnungen@example.com",
            "vat_id": "DE123456789",
            "invoice_prefix": "MSINV",
            "payment_terms_days": 14,
            "small_business": False,
        })
        plan = _plan(client, owner_cookies, csrf_token)

        def _fake_provision(session: Session, request, actor, *, idempotency_key=None, retry_of_id=None):
            task, created = create_or_reuse_task(
                session,
                actor=actor,
                task_type=TASK_SERVER_PROVISION,
                request_hash=hashlib.sha256(json.dumps(request.model_dump(mode="json"), sort_keys=True).encode()).hexdigest(),
                idempotency_key=idempotency_key,
                retry_of_id=retry_of_id,
            )
            if not created:
                srv = session.query(Server).filter(Server.id == task.server_id).first()
                return ProvisioningResult(server=srv, task=task, postgres_credentials=[], reused=True)
            srv = Server(
                name=request.name,
                game_type=request.game_type or "palworld",
                install_dir=f"/tmp/shop-{uuid4().hex[:8]}",
                container_name=f"msm-shop-{uuid4().hex[:8]}",
                status="stopped",
                cpu_limit_percent=request.cpu_limit_percent,
                ram_limit_mb=request.ram_limit_mb,
                node_id=request.node_id,
            )
            session.add(srv)
            session.flush()
            task.server_id = srv.id
            task.status = "succeeded"
            task.phase = "completed"
            session.commit()
            session.refresh(srv)
            session.refresh(task)
            return ProvisioningResult(server=srv, task=task, postgres_credentials=[])

        monkeypatch.setattr(server_provisioning_service, "provision_server", _fake_provision)
        monkeypatch.setattr(server_dns_service, "provision_server_subdomain", lambda *_a, **_kw: None)
        buyer = {
            "buyer_name": "Max Mustermann",
            "buyer_street": "Musterstr. 1",
            "buyer_postal_code": "12345",
            "buyer_city": "Berlin",
            "buyer_country": "DE",
            "buyer_email": "max@example.invalid",
        }

        # Fall 1: Erstzahlung (billing_reason=subscription_create) mit Stripe-Charge-Refund -> Erstrechnung gutgeschrieben
        o_init = client.post(
            "/api/shop/orders",
            json={"plan_id": plan["id"], "months": 1, "billing_mode": "subscription", **buyer},
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        ).json()
        evt_init = json.dumps({
            "id": "evt_init_sub_pay_1",
            "type": "checkout.session.completed",
            "data": {"object": {
                "id": "cs_init_sub_1",
                "subscription": "sub_init_ref_1",
                "payment_intent": "pi_init_ref_1",
                "payment_status": "paid",
                "currency": "eur",
                "amount_total": o_init["gross_cents"],
                "metadata": {"order_id": str(o_init["id"])},
            }},
        }).encode()
        assert client.post("/api/shop/stripe/webhook", content=evt_init, headers={"Stripe-Signature": _sign(evt_init)}).status_code == 200

        evt_inv1 = json.dumps({
            "id": "evt_init_inv_1",
            "type": "invoice.paid",
            "data": {"object": {
                "id": "in_init_1",
                "billing_reason": "subscription_create",
                "subscription": "sub_init_ref_1",
                "payment_intent": "pi_init_ref_1",
                "amount_paid": o_init["gross_cents"],
            }},
        }).encode()
        assert client.post("/api/shop/stripe/webhook", content=evt_inv1, headers={"Stripe-Signature": _sign(evt_inv1)}).status_code == 200

        monkeypatch.setattr(stripe_service, "cancel_subscription_immediately", lambda *_a, **_kw: None)
        evt_ref1 = json.dumps({
            "id": "evt_init_ref_1",
            "type": "charge.refunded",
            "data": {"object": {
                "id": "ch_init_1",
                "invoice": "in_init_1",
                "payment_intent": "pi_init_ref_1",
                "refunded": True,
                "amount": o_init["gross_cents"],
                "amount_refunded": o_init["gross_cents"],
            }},
        }).encode()
        assert client.post("/api/shop/stripe/webhook", content=evt_ref1, headers={"Stripe-Signature": _sign(evt_ref1)}).status_code == 200
        db.expire_all()
        init_inv = db.query(ShopInvoice).filter(ShopInvoice.order_id == o_init["id"], ShopInvoice.type == "invoice").one()
        assert init_inv.status == "void"
        init_credit = db.query(ShopInvoice).filter(ShopInvoice.order_id == o_init["id"], ShopInvoice.type == "credit_note").one()
        assert init_credit.reference_invoice_id == init_inv.id
        db.rollback()
        from services import server_lifecycle_service

        server_lifecycle_service.wait_for_lifecycle_jobs_for_tests()

        # Fall 2: Prepaid-Verlaengerung eines aktiven Stripe-Abos -> Webhook customer.subscription.deleted liefert 200 und laesst Abo aktiv
        o_base = client.post(
            "/api/shop/orders",
            json={"plan_id": plan["id"], "months": 1, "billing_mode": "subscription", **buyer},
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        ).json()
        evt_base = json.dumps({
            "id": "evt_ext_base_1",
            "type": "checkout.session.completed",
            "data": {"object": {
                "id": "cs_ext_base_1",
                "subscription": "sub_ext_old_1",
                "payment_intent": "pi_ext_base_1",
                "payment_status": "paid",
                "currency": "eur",
                "amount_total": o_base["gross_cents"],
                "metadata": {"order_id": str(o_base["id"])},
            }},
        }).encode()
        assert client.post("/api/shop/stripe/webhook", content=evt_base, headers={"Stripe-Signature": _sign(evt_base)}).status_code == 200
        sub_row = db.query(ShopSubscription).filter(ShopSubscription.order_id == o_base["id"]).one()
        sub_row_id = sub_row.id
        db.rollback()
        monkeypatch.setattr(
            stripe_service,
            "cancel_subscription_at_period_end",
            lambda ref: {"id": ref, "cancel_at_period_end": True},
        )
        assert client.post(
            f"/api/shop/subscriptions/{sub_row_id}/cancel",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        ).status_code == 200

        ext_res = client.post(
            f"/api/shop/subscriptions/{sub_row_id}/extend",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"months": 3},
        )
        assert ext_res.status_code == 200, ext_res.text
        ext_order = ext_res.json()

        cancelled_refs: list[str] = []
        monkeypatch.setattr(
            stripe_service,
            "cancel_subscription_immediately",
            lambda ref: cancelled_refs.append(ref) or {"id": ref, "status": "canceled"},
        )
        evt_ext_pay = json.dumps({
            "id": "evt_ext_pay_1",
            "type": "checkout.session.completed",
            "data": {"object": {
                "id": "cs_ext_pay_1",
                "payment_intent": "pi_ext_pay_1",
                "payment_status": "paid",
                "currency": "eur",
                "amount_total": ext_order["gross_cents"],
                "metadata": {"order_id": str(ext_order["id"])},
            }},
        }).encode()
        assert client.post("/api/shop/stripe/webhook", content=evt_ext_pay, headers={"Stripe-Signature": _sign(evt_ext_pay)}).status_code == 200
        assert cancelled_refs == ["sub_ext_old_1"]

        evt_sub_del = json.dumps({
            "id": "evt_ext_sub_del_1",
            "type": "customer.subscription.deleted",
            "data": {"object": {"id": "sub_ext_old_1", "status": "canceled"}},
        }).encode()
        del_res = client.post("/api/shop/stripe/webhook", content=evt_sub_del, headers={"Stripe-Signature": _sign(evt_sub_del)})
        assert del_res.status_code == 200
        db.expire_all()
        sub_after = db.query(ShopSubscription).filter(ShopSubscription.id == sub_row_id).one()
        ent_after = db.query(ShopEntitlement).filter(ShopEntitlement.order_id == o_base["id"]).one()
        assert sub_after.status == "active"
        assert sub_after.billing_mode == "prepaid"
        assert sub_after.provider_reference is None
        assert ent_after.status == "active"
