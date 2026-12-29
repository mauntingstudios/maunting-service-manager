"""Kundenkuendigung, Refunds/Gutschriften und Reconciliation des nativen Shops."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    Role,
    RolePermission,
    Server,
    ServerPermission,
    ShopEntitlement,
    ShopInvoice,
    ShopOrder,
    ShopSubscription,
    User,
)
from services import (
    permission_service,
    role_service,
    shop_seller_settings_service,
    stripe_service,
    stripe_settings_service,
)
from services.auth_service import AuthService
from services.operation_task_service import TASK_SERVER_PROVISION, create_or_reuse_task
from services.server_provisioning_service import ProvisioningResult


WEBHOOK_SECRET = "whsec_refund_test_not_real"

SELLER = {
    "name": "Maunting Studios Test",
    "street": "Teststrasse 1",
    "postal_code": "12345",
    "city": "Teststadt",
    "country": "DE",
    "email": "rechnung@example.invalid",
    "phone": "+49 123 456",
    "vat_id": "DE123456789",
    "tax_number": "",
    "iban": "DE02120300000000202051",
    "bic": "BYLADEM1001",
    "payment_terms_days": 14,
    "invoice_prefix": "RE",
    "small_business": False,
}

BUYER = {
    "buyer_name": "Max Testkunde",
    "buyer_street": "Kundenweg 7",
    "buyer_postal_code": "54321",
    "buyer_city": "Kundenstadt",
    "buyer_country": "DE",
    "buyer_email": "kunde@example.invalid",
}


def _fake_provision():
    def _provision(
        session: Session,
        request,
        actor,
        *,
        idempotency_key: str | None = None,
        retry_of_id: str | None = None,
    ) -> ProvisioningResult:
        task, created = create_or_reuse_task(
            session,
            actor=actor,
            task_type=TASK_SERVER_PROVISION,
            request_hash=hashlib.sha256(
                json.dumps(request.model_dump(mode="json"), sort_keys=True).encode()
            ).hexdigest(),
            idempotency_key=idempotency_key,
            retry_of_id=retry_of_id,
        )
        if not created:
            server = session.query(Server).filter(Server.id == task.server_id).first()
            return ProvisioningResult(
                server=server, task=task, postgres_credentials=[], reused=True
            )
        server = Server(
            name=request.name,
            game_type=request.game_type or "palworld",
            install_dir=f"/tmp/shop-{uuid4().hex[:8]}",
            container_name=f"msm-shop-{uuid4().hex[:8]}",
            status="stopped",
            cpu_limit_percent=request.cpu_limit_percent,
            ram_limit_mb=request.ram_limit_mb,
            node_id=request.node_id,
        )
        session.add(server)
        session.flush()
        task.server_id = server.id
        task.status = "succeeded"
        task.phase = "completed"
        session.commit()
        session.refresh(server)
        session.refresh(task)
        return ProvisioningResult(
            server=server, task=task, postgres_credentials=[]
        )

    return _provision


def _role(db: Session, name: str, *, keys: tuple[str, ...] = ()) -> Role:
    role = Role(name=name, is_system=False)
    db.add(role)
    db.flush()
    for key in keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.commit()
    db.refresh(role)
    return role


def _create_plan(
    client: TestClient, owner_cookies: dict, csrf_token: str, **overrides
) -> dict:
    payload = {
        "game_type": "palworld",
        "name": f"Palworld {uuid4().hex[:8]}",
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
    }
    payload.update(overrides)
    res = client.post(
        "/api/shop/plans",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json=payload,
    )
    assert res.status_code == 200, res.text
    return res.json()


def _create_order(
    client: TestClient,
    user_cookies: dict,
    user_csrf_token: str,
    plan_id: int,
    *,
    months: int = 1,
    with_buyer: bool = True,
) -> dict:
    extra = BUYER if with_buyer else {}
    res = client.post(
        "/api/shop/orders",
        cookies=user_cookies,
        headers={"X-CSRF-Token": user_csrf_token},
        json={"plan_id": plan_id, "months": months, **extra},
    )
    assert res.status_code == 200, res.text
    return res.json()


def _sign_stripe(payload: bytes) -> str:
    t = int(time.time())
    digest = hmac.new(
        WEBHOOK_SECRET.encode(), f"{t}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return f"t={t},v1={digest}"


def _login(client: TestClient, username: str, password: str) -> dict:
    res = client.post(
        "/api/auth/login",
        json={"username": username, "password": password, "otp_code": None},
    )
    assert res.status_code == 200, res.text
    return dict(res.cookies)


class TestShopSubscriptionCancel:
    def test_customer_can_cancel_demo_subscription_idempotently(
        self,
        client: TestClient,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ):
            assert (
                client.post(
                    f"/api/shop/orders/{order['id']}/demo-pay",
                    cookies=user_cookies,
                    headers={"X-CSRF-Token": user_csrf_token},
                    json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
                ).status_code
                == 200
            )

        abos = client.get("/api/shop/subscriptions", cookies=user_cookies).json()
        assert len(abos) == 1
        assert abos[0]["cancel_at_period_end"] is False
        sub_id = abos[0]["id"]

        res = client.post(
            f"/api/shop/subscriptions/{sub_id}/cancel",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )
        assert res.status_code == 200, res.text
        assert res.json()["cancel_at_period_end"] is True
        assert res.json()["status"] == "active"

        # Idempotent bei wiederholtem Klick.
        again = client.post(
            f"/api/shop/subscriptions/{sub_id}/cancel",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )
        assert again.status_code == 200
        assert again.json()["cancel_at_period_end"] is True

    def test_customer_can_cancel_stripe_subscription(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        stripe_settings_service.set_webhook_secret(WEBHOOK_SECRET)
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = _create_order(client, user_cookies, user_csrf_token, plan["id"])

        evt = json.dumps(
            {
                "id": "evt_cancel_setup",
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_cancel_1",
                        "subscription": "sub_cancel_1",
                        "payment_status": "paid",
                        "metadata": {"order_id": str(order["id"])},
                    }
                },
            }
        ).encode()

        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ):
            assert (
                client.post(
                    "/api/shop/stripe/webhook",
                    content=evt,
                    headers={"Stripe-Signature": _sign_stripe(evt)},
                ).status_code
                == 200
            )

        aufrufe: list[tuple[str, list[tuple[str, str]]]] = []

        def fake_post(path, data, secret, **kwargs):
            aufrufe.append((path, list(data)))
            return {"id": "sub_cancel_1", "cancel_at_period_end": True}

        monkeypatch.setattr(stripe_service, "_post_form", fake_post)
        abo_id = client.get("/api/shop/subscriptions", cookies=user_cookies).json()[0]["id"]
        res = client.post(
            f"/api/shop/subscriptions/{abo_id}/cancel",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )
        assert res.status_code == 200, res.text
        assert res.json()["cancel_at_period_end"] is True
        assert aufrufe == [
            ("/subscriptions/sub_cancel_1", [("cancel_at_period_end", "true")])
        ]

    def test_cancel_negative_cases(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ):
            assert (
                client.post(
                    f"/api/shop/orders/{order['id']}/demo-pay",
                    cookies=user_cookies,
                    headers={"X-CSRF-Token": user_csrf_token},
                    json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
                ).status_code
                == 200
            )
        abo_id = client.get("/api/shop/subscriptions", cookies=user_cookies).json()[0]["id"]

        # Ohne CSRF -> 403.
        assert (
            client.post(
                f"/api/shop/subscriptions/{abo_id}/cancel",
                cookies=user_cookies,
            ).status_code
            == 403
        )

        # Fremdes Abo -> 404.
        other = AuthService.create_user(
            db, "other-sub-user", "othersub@test.de", "OtherPass123!"
        )
        other.email_verified = True
        db.commit()
        other_cookies = _login(client, "other-sub-user", "OtherPass123!")
        other_csrf = other_cookies.get("__Secure-csrf_token", "")
        assert (
            client.post(
                f"/api/shop/subscriptions/{abo_id}/cancel",
                cookies=other_cookies,
                headers={"X-CSRF-Token": other_csrf},
            ).status_code
            == 404
        )

        # Stripe-Abo ohne Stripe-Key -> 409, DB bleibt unveraendert.
        stripe_settings_service.set_secret_key("")
        abo = db.query(ShopSubscription).filter(ShopSubscription.id == abo_id).one()
        abo.provider_reference = "sub_no_key"
        db.commit()
        assert (
            client.post(
                f"/api/shop/subscriptions/{abo_id}/cancel",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
            ).status_code
            == 409
        )
        db.refresh(abo)
        assert abo.cancel_at_period_end is False

        # Stripe-API-Fehler -> 502, DB bleibt unveraendert.
        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")

        def failing_post(path, data, secret, **kwargs):
            raise stripe_service.StripeError("upstream error")

        monkeypatch.setattr(stripe_service, "_post_form", failing_post)
        assert (
            client.post(
                f"/api/shop/subscriptions/{abo_id}/cancel",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
            ).status_code
            == 502
        )
        db.refresh(abo)
        assert abo.cancel_at_period_end is False

        # Bereits gekuendigtes Abo -> 409.
        abo.status = "cancelled"
        db.commit()
        assert (
            client.post(
                f"/api/shop/subscriptions/{abo_id}/cancel",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
            ).status_code
            == 409
        )


class TestShopRefunds:
    def test_admin_refund_demo_order_credits_invoice_and_revokes_entitlements(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        regular_user: User,
        user_cookies: dict,
        user_csrf_token: str,
    ):
        shop_seller_settings_service.update(SELLER)
        ai_role = _role(db, f"ki-ref-{uuid4().hex[:6]}", keys=("ai.chat.use",))
        plan = _create_plan(client, owner_cookies, csrf_token, role_id=ai_role.id)
        order = _create_order(client, user_cookies, user_csrf_token, plan["id"])

        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ), patch(
            "services.server_action_service.request_lifecycle_operation",
            return_value={"status": "queued", "operation": "stop", "task_id": "t-ref"},
        ) as mock_stop:
            assert (
                client.post(
                    f"/api/shop/orders/{order['id']}/demo-pay",
                    cookies=user_cookies,
                    headers={"X-CSRF-Token": user_csrf_token},
                    json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
                ).status_code
                == 200
            )
            srv_ent = (
                db.query(ShopEntitlement)
                .filter(
                    ShopEntitlement.order_id == order["id"],
                    ShopEntitlement.kind == "server",
                )
                .one()
            )
            server_id = srv_ent.server_id
            assert server_id is not None

            refunded = client.post(
                f"/api/shop/orders/{order['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Widerruf innerhalb 14 Tagen"},
            )
            assert refunded.status_code == 200, refunded.text
            body = refunded.json()
            assert body["order"]["status"] == "refunded"
            assert body["credit_note_number"].startswith("GS-")

        assert mock_stop.call_count == 1
        db.expire_all()
        rechnungen = (
            db.query(ShopInvoice)
            .filter(ShopInvoice.order_id == order["id"])
            .order_by(ShopInvoice.id.asc())
            .all()
        )
        assert [r.type for r in rechnungen] == ["invoice", "credit_note"]
        assert rechnungen[0].status == "void"
        assert rechnungen[1].number == body["credit_note_number"]

        abo = (
            db.query(ShopSubscription)
            .filter(ShopSubscription.order_id == order["id"])
            .one()
        )
        assert abo.status == "cancelled"
        assert abo.cancel_at_period_end is True

        for ent in (
            db.query(ShopEntitlement)
            .filter(ShopEntitlement.order_id == order["id"])
            .all()
        ):
            assert ent.status == "revoked"
            assert ent.provisioning_status == "revoked"

        assert (
            db.query(ServerPermission)
            .filter(
                ServerPermission.user_id == regular_user.id,
                ServerPermission.server_id == server_id,
            )
            .count()
            == 0
        )
        assert ai_role.id not in role_service.effective_user_role_ids(db, regular_user)

    def test_admin_refund_stripe_order_calls_stripe_with_idempotency_key(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        stripe_settings_service.set_webhook_secret(WEBHOOK_SECRET)
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = _create_order(client, user_cookies, user_csrf_token, plan["id"])

        evt = json.dumps(
            {
                "id": "evt_stripe_ref_setup",
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_ref_1",
                        "subscription": "sub_ref_1",
                        "payment_status": "paid",
                        "metadata": {"order_id": str(order["id"])},
                    }
                },
            }
        ).encode()

        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ):
            assert (
                client.post(
                    "/api/shop/stripe/webhook",
                    content=evt,
                    headers={"Stripe-Signature": _sign_stripe(evt)},
                ).status_code
                == 200
            )

        get_calls: list[str] = []
        post_calls: list[tuple[str, dict, str | None]] = []
        delete_calls: list[str] = []

        def fake_get(path, secret):
            get_calls.append(path)
            return {"id": "cs_ref_1", "payment_intent": "pi_ref_1"}

        def fake_post(path, data, secret, **kwargs):
            post_calls.append((path, dict(data), kwargs.get("idempotency_key")))
            return {"id": "re_test_1"}

        def fake_delete(path, secret):
            delete_calls.append(path)
            return {"id": "sub_ref_1", "status": "canceled"}

        monkeypatch.setattr(stripe_service, "_get_json", fake_get)
        monkeypatch.setattr(stripe_service, "_post_form", fake_post)
        monkeypatch.setattr(stripe_service, "_delete_json", fake_delete)

        with patch(
            "services.server_action_service.request_lifecycle_operation",
            return_value={"status": "queued", "operation": "stop", "task_id": "t-2"},
        ):
            res = client.post(
                f"/api/shop/orders/{order['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Kundenwunsch Stripe"},
            )
        assert res.status_code == 200, res.text
        assert res.json()["order"]["status"] == "refunded"
        assert get_calls == ["/checkout/sessions/cs_ref_1"]
        assert post_calls == [
            (
                "/refunds",
                {"payment_intent": "pi_ref_1", "reason": "requested_by_customer"},
                f"shop-refund-order-{order['id']}",
            )
        ]
        assert delete_calls == ["/subscriptions/sub_ref_1"]

    def test_stripe_charge_refunded_webhook_credits_and_ignores_partial(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
    ):
        shop_seller_settings_service.update(SELLER)
        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        stripe_settings_service.set_webhook_secret(WEBHOOK_SECRET)
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = _create_order(
            client, user_cookies, user_csrf_token, plan["id"], months=3
        )

        paid_evt = json.dumps(
            {
                "id": "evt_ch_paid",
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_ch_1",
                        "payment_status": "paid",
                        "metadata": {"order_id": str(order["id"])},
                    }
                },
            }
        ).encode()

        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ), patch(
            "services.server_action_service.request_lifecycle_operation",
            return_value={"status": "queued", "operation": "stop", "task_id": "t-3"},
        ):
            assert (
                client.post(
                    "/api/shop/stripe/webhook",
                    content=paid_evt,
                    headers={"Stripe-Signature": _sign_stripe(paid_evt)},
                ).status_code
                == 200
            )

            # Teil-Refund darf die Order noch nicht widerrufen.
            partial = json.dumps(
                {
                    "id": "evt_ch_partial",
                    "type": "charge.refunded",
                    "data": {
                        "object": {
                            "id": "ch_1",
                            "refunded": False,
                            "amount": 1000,
                            "amount_refunded": 300,
                            "metadata": {"order_id": str(order["id"])},
                        }
                    },
                }
            ).encode()
            assert (
                client.post(
                    "/api/shop/stripe/webhook",
                    content=partial,
                    headers={"Stripe-Signature": _sign_stripe(partial)},
                ).status_code
                == 200
            )
            db.expire_all()
            assert (
                db.query(ShopOrder).filter(ShopOrder.id == order["id"]).one().status
                == "paid"
            )

            # Voller Refund erstattet Order, storniert Rechnung & entzieht Entitlements.
            full = json.dumps(
                {
                    "id": "evt_ch_full",
                    "type": "charge.refunded",
                    "data": {
                        "object": {
                            "id": "ch_1",
                            "refunded": True,
                            "amount": 1000,
                            "amount_refunded": 1000,
                            "metadata": {"order_id": str(order["id"])},
                        }
                    },
                }
            ).encode()
            res = client.post(
                "/api/shop/stripe/webhook",
                content=full,
                headers={"Stripe-Signature": _sign_stripe(full)},
            )
            assert res.status_code == 200
            assert res.json()["status"] == "processed"

            # Wiederholung -> duplicate.
            dup = client.post(
                "/api/shop/stripe/webhook",
                content=full,
                headers={"Stripe-Signature": _sign_stripe(full)},
            )
            assert dup.status_code == 200
            assert dup.json()["status"] == "duplicate"

        db.expire_all()
        assert (
            db.query(ShopOrder).filter(ShopOrder.id == order["id"]).one().status
            == "refunded"
        )
        assert (
            db.query(ShopInvoice)
            .filter(
                ShopInvoice.order_id == order["id"],
                ShopInvoice.type == "credit_note",
            )
            .count()
            == 1
        )
        assert (
            db.query(ShopEntitlement)
            .filter(ShopEntitlement.order_id == order["id"])
            .one()
            .provisioning_status
            == "revoked"
        )

    def test_refund_negative_cases(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        plan = _create_plan(client, owner_cookies, csrf_token)
        unpaid = _create_order(client, user_cookies, user_csrf_token, plan["id"])

        # Normaler User -> 403.
        assert (
            client.post(
                f"/api/shop/orders/{unpaid['id']}/refund",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
                json={"reason": "Unbefugter Refund"},
            ).status_code
            == 403
        )

        # Fehlendes CSRF -> 403.
        assert (
            client.post(
                f"/api/shop/orders/{unpaid['id']}/refund",
                cookies=owner_cookies,
                json={"reason": "Kein CSRF Token"},
            ).status_code
            == 403
        )

        # Unbekannte Order -> 404.
        assert (
            client.post(
                "/api/shop/orders/999999/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Unbekannt"},
            ).status_code
            == 404
        )

        # Zu kurzer / leerer Grund -> 422.
        assert (
            client.post(
                f"/api/shop/orders/{unpaid['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "   "},
            ).status_code
            == 422
        )

        # Unbezahlte Order -> 409.
        assert (
            client.post(
                f"/api/shop/orders/{unpaid['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Nicht bezahlt"},
            ).status_code
            == 409
        )

        # Stripe-Fehler waehrend Refund darf lokalen Zustand nicht veraendern.
        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        order = db.query(ShopOrder).filter(ShopOrder.id == unpaid["id"]).one()
        order.status = "paid"
        order.payment_provider = "stripe"
        order.payment_reference = "pi_fail_1"
        db.commit()

        def failing_post(path, data, secret, **kwargs):
            raise stripe_service.StripeError("refund declined")

        monkeypatch.setattr(stripe_service, "_post_form", failing_post)
        res = client.post(
            f"/api/shop/orders/{unpaid['id']}/refund",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={"reason": "Fehlerhafter Stripe Refund"},
        )
        assert res.status_code == 502
        db.refresh(order)
        assert order.status == "paid"

        # Bereits erstattete Demo-Order -> 409 beim zweiten Versuch.
        order.payment_provider = "demo"
        order.payment_reference = "demo-x"
        db.commit()
        assert (
            client.post(
                f"/api/shop/orders/{unpaid['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Erster Refund"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/shop/orders/{unpaid['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Zweiter Refund"},
            ).status_code
            == 409
        )


class TestShopReconciliation:
    def test_reconcile_recovers_paid_expired_invoices_and_failed_entitlements(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        plan = _create_plan(client, owner_cookies, csrf_token)

        # 1) Offene Stripe-Order, auf Stripe bereits bezahlt.
        o_paid = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        row_paid = db.query(ShopOrder).filter(ShopOrder.id == o_paid["id"]).one()
        row_paid.payment_provider = "stripe"
        row_paid.payment_reference = "cs_rec_paid"

        # 2) Offene Stripe-Order, Checkout abgelaufen.
        o_exp = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        row_exp = db.query(ShopOrder).filter(ShopOrder.id == o_exp["id"]).one()
        row_exp.payment_provider = "stripe"
        row_exp.payment_reference = "cs_rec_exp"
        db.commit()

        # 3) Demo-Order bezahlt, bevor Verkaeuferdaten da waren und mit Provisionierungsfehler.
        o_fix = _create_order(client, user_cookies, user_csrf_token, plan["id"])

        def fail_once(
            session: Session,
            request,
            actor,
            *,
            idempotency_key: str | None = None,
            retry_of_id: str | None = None,
        ):
            task, _ = create_or_reuse_task(
                session,
                actor=actor,
                task_type=TASK_SERVER_PROVISION,
                request_hash=hashlib.sha256(
                    json.dumps(request.model_dump(mode="json"), sort_keys=True).encode()
                ).hexdigest(),
                idempotency_key=idempotency_key,
                retry_of_id=retry_of_id,
            )
            task.status = "failed"
            task.error_code = "port_conflict"
            session.commit()
            raise HTTPException(
                status_code=400,
                detail={"code": "port_conflict", "message": "errors.port_conflict"},
            )

        with patch(
            "services.server_provisioning_service.provision_server", fail_once
        ):
            assert (
                client.post(
                    f"/api/shop/orders/{o_fix['id']}/demo-pay",
                    cookies=user_cookies,
                    headers={"X-CSRF-Token": user_csrf_token},
                    json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
                ).status_code
                == 200
            )

        # Verkaeuferdaten nachpflegen, Stripe-Session-Antworten simulieren.
        shop_seller_settings_service.update(SELLER)

        def fake_get(path, secret):
            if path.endswith("/cs_rec_paid"):
                return {
                    "id": "cs_rec_paid",
                    "status": "complete",
                    "payment_status": "paid",
                    "subscription": "sub_rec_1",
                }
            if path.endswith("/cs_rec_exp"):
                return {
                    "id": "cs_rec_exp",
                    "status": "expired",
                    "payment_status": "unpaid",
                }
            raise AssertionError(f"Unerwarteter Pfad: {path}")

        monkeypatch.setattr(stripe_service, "_get_json", fake_get)

        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ):
            res = client.post(
                "/api/shop/reconcile",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
            )
        assert res.status_code == 200, res.text
        report = res.json()
        assert report["orders_checked"] == 2
        assert report["orders_marked_paid"] == 1
        assert report["orders_expired"] == 1
        assert report["invoices_issued"] == 1
        assert report["entitlements_synced"] >= 1
        assert report["pending_orders_remaining"] == 0
        assert report["failed_entitlements_remaining"] == 0
        assert report["errors"] == []

        db.expire_all()
        assert db.query(ShopOrder).filter(ShopOrder.id == o_paid["id"]).one().status == "paid"
        assert db.query(ShopOrder).filter(ShopOrder.id == o_exp["id"]).one().status == "cancelled"
        assert (
            db.query(ShopEntitlement)
            .filter(ShopEntitlement.order_id == o_fix["id"])
            .one()
            .provisioning_status
            == "ready"
        )
        assert (
            db.query(ShopInvoice)
            .filter(ShopInvoice.order_id == o_paid["id"], ShopInvoice.type == "invoice")
            .count()
            == 1
        )
        assert (
            db.query(ShopInvoice)
            .filter(ShopInvoice.order_id == o_fix["id"], ShopInvoice.type == "invoice")
            .count()
            == 1
        )

    def test_reconcile_negative_permissions_and_partial_stripe_error(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        # Normaler User -> 403; fehlendes CSRF -> 403.
        assert (
            client.post(
                "/api/shop/reconcile",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
            ).status_code
            == 403
        )
        assert (
            client.post("/api/shop/reconcile", cookies=owner_cookies).status_code == 403
        )

        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        plan = _create_plan(client, owner_cookies, csrf_token)
        o_err = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        o_ok = _create_order(client, user_cookies, user_csrf_token, plan["id"])

        row_err = db.query(ShopOrder).filter(ShopOrder.id == o_err["id"]).one()
        row_err.payment_provider = "stripe"
        row_err.payment_reference = "cs_err_1"
        row_ok = db.query(ShopOrder).filter(ShopOrder.id == o_ok["id"]).one()
        row_ok.payment_provider = "stripe"
        row_ok.payment_reference = "cs_ok_1"
        db.commit()

        def fake_get(path, secret):
            if path.endswith("/cs_err_1"):
                raise stripe_service.StripeError("secret_never_leaked_in_report")
            return {
                "id": "cs_ok_1",
                "status": "complete",
                "payment_status": "paid",
            }

        monkeypatch.setattr(stripe_service, "_get_json", fake_get)
        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ):
            res = client.post(
                "/api/shop/reconcile",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
            )
        assert res.status_code == 200, res.text
        report = res.json()
        assert report["orders_checked"] == 2
        assert report["orders_marked_paid"] == 1
        assert report["pending_orders_remaining"] == 1
        assert report["errors"] == [f"order:{o_err['id']}:stripe_reconcile_failed"]

    def test_refund_order_fails_closed_without_stripe_payment_intent(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
    ):
        """Stripe-Bestellung ohne aufloesbaren PaymentIntent darf nicht lokal als erstattet markiert werden."""
        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        row = db.query(ShopOrder).filter(ShopOrder.id == order["id"]).one()
        row.status = "paid"
        row.payment_provider = "stripe"
        row.payment_reference = "cs_no_pi_1"
        db.commit()

        with patch(
            "services.stripe_service.get_checkout_session",
            return_value={"id": "cs_no_pi_1", "payment_intent": None},
        ):
            res = client.post(
                f"/api/shop/orders/{order['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Kundenstorno ohne PI"},
            )
        assert res.status_code == 409
        db.expire_all()
        assert db.query(ShopOrder).filter(ShopOrder.id == order["id"]).one().status == "paid"

    def test_extension_refund_reverts_subscription_period(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
    ):
        """Refund einer Verlaengerungs-Order zieht die verlaengerte Laufzeit wieder ab."""
        stripe_settings_service.set_secret_key("")
        stripe_settings_service.set_webhook_secret("")
        plan = _create_plan(client, owner_cookies, csrf_token)
        base_res = client.post(
            "/api/shop/orders",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"plan_id": plan["id"], "months": 1, "billing_mode": "prepaid"},
        )
        assert base_res.status_code == 200, base_res.text
        base_order = base_res.json()
        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ), patch("services.server_dns_service.provision_server_subdomain"):
            assert (
                client.post(
                    f"/api/shop/orders/{base_order['id']}/demo-pay",
                    cookies=user_cookies,
                    headers={"X-CSRF-Token": user_csrf_token},
                    json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
                ).status_code
                == 200
            )
            ext_res = client.post(
                f"/api/shop/subscriptions/{db.query(ShopSubscription).filter(ShopSubscription.order_id == base_order['id']).one().id}/extend",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
                json={"months": 1},
            )
            assert ext_res.status_code == 200, ext_res.text
            ext_order_id = ext_res.json()["id"]

        db.expire_all()
        sub = db.query(ShopSubscription).filter(ShopSubscription.order_id == base_order["id"]).one()
        sub.billing_mode = "prepaid"
        sub.provider_reference = None
        # Deterministischer Stichtag in Monatsmitte, damit +1/-1 Monat nicht an
        # kuerzeren Folgemonaten (z. B. 29.01. -> 28.02. -> 28.01.) klammert.
        from datetime import datetime, timezone

        sub.current_period_end = datetime(2027, 3, 15, 12, 0, 0, tzinfo=timezone.utc)
        orig_end = sub.current_period_end
        db.commit()

        assert (
            client.post(
                f"/api/shop/orders/{ext_order_id}/demo-pay",
                cookies=user_cookies,
                headers={"X-CSRF-Token": user_csrf_token},
                json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
            ).status_code
            == 200
        )
        db.expire_all()
        extended_end = db.query(ShopSubscription).filter(ShopSubscription.id == sub.id).one().current_period_end
        assert extended_end > orig_end

        refund_res = client.post(
            f"/api/shop/orders/{ext_order_id}/refund",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={"reason": "Verlaengerung storniert"},
        )
        assert refund_res.status_code == 200, refund_res.text
        db.expire_all()
        reverted_sub = db.query(ShopSubscription).filter(ShopSubscription.id == sub.id).one()
        assert reverted_sub.current_period_end == orig_end
        assert reverted_sub.status == "active"

    def test_reconcile_accepts_no_payment_required_session(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        plan = _create_plan(client, owner_cookies, csrf_token)
        order = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        row = db.query(ShopOrder).filter(ShopOrder.id == order["id"]).one()
        row.payment_provider = "stripe"
        row.payment_reference = "cs_free_1"
        db.commit()

        monkeypatch.setattr(
            stripe_service,
            "_get_json",
            lambda path, secret: {
                "id": "cs_free_1",
                "status": "complete",
                "payment_status": "no_payment_required",
                "currency": "eur",
                "amount_total": order["gross_cents"],
            },
        )
        with patch(
            "services.server_provisioning_service.provision_server",
            _fake_provision(),
        ), patch("services.server_dns_service.provision_server_subdomain"):
            res = client.post(
                "/api/shop/reconcile",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
            )
        assert res.status_code == 200, res.text
        db.expire_all()
        assert db.query(ShopOrder).filter(ShopOrder.id == order["id"]).one().status == "paid"

    def test_scheduler_has_work_and_reconcile_isolates_per_order_failures(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        owner_user: User,
        monkeypatch,
    ):
        from services import scheduler_service, shop_invoice_service, shop_reconciliation_service

        shop_seller_settings_service.update(SELLER)
        plan = _create_plan(client, owner_cookies, csrf_token)
        o1 = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        o2 = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        with patch("services.server_provisioning_service.provision_server", _fake_provision()), patch(
            "services.server_dns_service.provision_server_subdomain"
        ):
            assert (
                client.post(
                    f"/api/shop/orders/{o1['id']}/demo-pay",
                    cookies=user_cookies,
                    headers={"X-CSRF-Token": user_csrf_token},
                    json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/shop/orders/{o2['id']}/demo-pay",
                    cookies=user_cookies,
                    headers={"X-CSRF-Token": user_csrf_token},
                    json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
                ).status_code
                == 200
            )

        # Simuliere fehlende Rechnung + gescheiterte erste Rechnungsausstellung
        db.query(ShopInvoice).filter(ShopInvoice.order_id.in_([o1["id"], o2["id"]])).delete(
            synchronize_session=False
        )
        db.commit()

        # Reconcile darf bei o1 nicht abbrechen, sondern muss o2 trotzdem ausstellen
        orig_ensure = shop_invoice_service.ensure_invoice_for_order
        called_orders: list[int] = []

        def flaky_ensure(session: Session, order: ShopOrder):
            called_orders.append(order.id)
            if order.id == o1["id"]:
                raise RuntimeError("kaputte Rechnung bei o1")
            return orig_ensure(session, order)

        monkeypatch.setattr(shop_invoice_service, "ensure_invoice_for_order", flaky_ensure)
        report = shop_reconciliation_service.reconcile_shop(
            db, actor_user_id=owner_user.id, check_stripe=False
        )
        assert f"order:{o1['id']}:invoice_issue_failed" in report["errors"]
        assert report["invoices_issued"] >= 1
        assert o2["id"] in called_orders

        # Scheduler has_work erkennt auch fehlende Rechnungen ohne pending cs_-Orders
        reconcile_calls: list[dict] = []
        monkeypatch.setattr(
            shop_reconciliation_service,
            "reconcile_shop",
            lambda _db, **kw: (reconcile_calls.append(kw), {"errors": []})[1],
        )
        scheduler_service._run_shop_reconcile_sync()
        assert len(reconcile_calls) == 1

    def test_reconcile_mismatch_underpayment_refund_errors_and_past_extension_boundary(
        self,
        client: TestClient,
        db: Session,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        owner_user: User,
        monkeypatch,
    ):
        """reconcile_shop lehnt Waehrungs-/Betragsabweichung ab; refund_order fail-closed bei StripeError & 409 bei Duplikat; Verlaengerung in Vergangenheit widerruft."""
        from datetime import datetime, timedelta, timezone
        from services import shop_order_service, shop_reconciliation_service

        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        plan = _create_plan(client, owner_cookies, csrf_token)

        # 1. Waehrungsabweichung & Unterzahlung bei reconcile_shop
        o_curr = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        row_c = db.query(ShopOrder).filter(ShopOrder.id == o_curr["id"]).one()
        row_c.payment_provider = "stripe"
        row_c.payment_reference = "cs_bad_curr"
        o_under = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        row_u = db.query(ShopOrder).filter(ShopOrder.id == o_under["id"]).one()
        row_u.payment_provider = "stripe"
        row_u.payment_reference = "cs_under_paid"
        db.commit()

        def _fake_session(path: str, _secret: str):
            if "cs_bad_curr" in path:
                return {"id": "cs_bad_curr", "status": "complete", "payment_status": "paid", "currency": "usd", "amount_total": o_curr["gross_cents"]}
            return {"id": "cs_under_paid", "status": "complete", "payment_status": "paid", "currency": "eur", "amount_total": max(1, o_under["gross_cents"] - 10)}

        monkeypatch.setattr(stripe_service, "_get_json", _fake_session)
        rep = shop_reconciliation_service.reconcile_shop(db, actor_user_id=owner_user.id, check_stripe=True)
        assert f"order:{o_curr['id']}:stripe_reconcile_failed" in rep["errors"]
        assert f"order:{o_under['id']}:stripe_reconcile_failed" in rep["errors"]
        db.expire_all()
        assert db.query(ShopOrder).filter(ShopOrder.id == o_curr["id"]).one().status == "pending_payment"
        assert db.query(ShopOrder).filter(ShopOrder.id == o_under["id"]).one().status == "pending_payment"

        # 2. refund_order fail-closed bei StripeError & 409 bei zweitem Refund
        o_ref = _create_order(client, user_cookies, user_csrf_token, plan["id"])
        ref_row = db.query(ShopOrder).filter(ShopOrder.id == o_ref["id"]).one()
        ref_row.status = "paid"
        ref_row.payment_provider = "stripe"
        ref_row.payment_reference = "pi_err_ref"
        db.commit()
        with patch("services.stripe_service.create_refund", side_effect=stripe_service.StripeError("down", 502)):
            err_res = client.post(
                f"/api/shop/orders/{o_ref['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Stripe Fehler"},
            )
            assert err_res.status_code in (409, 502)
        db.expire_all()
        assert db.query(ShopOrder).filter(ShopOrder.id == o_ref["id"]).one().status == "paid"

        with patch("services.stripe_service.create_refund", return_value={"id": "re_ok_1"}):
            ok_res = client.post(
                f"/api/shop/orders/{o_ref['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Erstattung ok"},
            )
            assert ok_res.status_code == 200
            dup_res = client.post(
                f"/api/shop/orders/{o_ref['id']}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Doppelt"},
            )
            assert dup_res.status_code == 409

        # 3. Verlaengerungs-Refund dessen Zurueckrechnung in die Vergangenheit faellt -> Abo cancelled
        o_base = _create_order(client, user_cookies, user_csrf_token, plan["id"], months=3)
        with patch("services.server_provisioning_service.provision_server", _fake_provision()), patch(
            "services.server_dns_service.provision_server_subdomain"
        ):
            assert (
                client.post(
                    f"/api/shop/orders/{o_base['id']}/demo-pay",
                    cookies=user_cookies,
                    headers={"X-CSRF-Token": user_csrf_token},
                    json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
                ).status_code
                == 200
            )
        sub = db.query(ShopSubscription).filter(ShopSubscription.order_id == o_base["id"]).one()
        sub.started_at = datetime.now(timezone.utc) - timedelta(days=90)
        sub.current_period_end = datetime.now(timezone.utc) + timedelta(days=5)
        db.commit()
        ext_res = client.post(
            f"/api/shop/subscriptions/{sub.id}/extend",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"months": 1},
        )
        assert ext_res.status_code == 200
        ext_row = db.query(ShopOrder).filter(ShopOrder.id == ext_res.json()["id"]).one()
        shop_order_service.apply_payment(db, ext_row, provider="demo", reference="demo-ext-past")
        db.expire_all()
        sub_after_pay = db.query(ShopSubscription).filter(ShopSubscription.id == sub.id).one()
        sub_after_pay.current_period_end = datetime.now(timezone.utc) + timedelta(days=5)
        db.commit()
        assert (
            client.post(
                f"/api/shop/orders/{ext_row.id}/refund",
                cookies=owner_cookies,
                headers={"X-CSRF-Token": csrf_token},
                json={"reason": "Vergangenheit"},
            ).status_code
            == 200
        )
        db.expire_all()
        assert db.query(ShopSubscription).filter(ShopSubscription.id == sub.id).one().status == "cancelled"

    def test_reconcile_reactivates_suspended_and_revoked_entitlements_including_extensions(
        self,
        db: Session,
        client: TestClient,
        owner_user: User,
        owner_cookies: dict,
        csrf_token: str,
        user_cookies: dict,
        user_csrf_token: str,
        monkeypatch,
    ):
        """Reconciliation zieht verpasste Reaktivierungen (suspended/revoked -> active) und Verlaengerungs-Syncs nach."""
        from services import shop_reconciliation_service

        stripe_settings_service.set_secret_key("sk_test_placeholder_not_real")
        plan = _create_plan(client, owner_cookies, csrf_token)
        base_order = _create_order(client, user_cookies, user_csrf_token, plan["id"], months=1)
        with patch("services.server_provisioning_service.provision_server", _fake_provision()), patch(
            "services.server_dns_service.provision_server_subdomain"
        ):
            assert (
                client.post(
                    f"/api/shop/orders/{base_order['id']}/demo-pay",
                    cookies=user_cookies,
                    headers={"X-CSRF-Token": user_csrf_token},
                    json={"confirm_immediate_execution": True, "confirm_withdrawal_loss": True},
                ).status_code
                == 200
            )
        sub = db.query(ShopSubscription).filter(ShopSubscription.order_id == base_order["id"]).one()
        ent = db.query(ShopEntitlement).filter(ShopEntitlement.order_id == base_order["id"]).one()

        # Fall 1: Entitlement wurde bereits wieder active gesetzt, haengt aber noch auf provisioning_status='suspended'
        ent.status = "active"
        ent.provisioning_status = "suspended"
        db.commit()

        rep1 = shop_reconciliation_service.reconcile_shop(
            db, actor_user_id=owner_user.id, check_stripe=False
        )
        assert rep1["entitlements_synced"] >= 1
        db.expire_all()
        assert db.query(ShopEntitlement).filter(ShopEntitlement.id == ent.id).one().provisioning_status == "ready"

        # Fall 2: Bezahlte Stripe-Verlaengerung fuer ein zuvor revoked-Abo wird ueber reconcile_shop nachgezogen
        ent.status = "revoked"
        ent.provisioning_status = "revoked"
        sub.status = "cancelled"
        db.commit()

        ext_order = client.post(
            f"/api/shop/subscriptions/{sub.id}/extend",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
            json={"months": 1},
        ).json()
        ext_row = db.query(ShopOrder).filter(ShopOrder.id == ext_order["id"]).one()
        ext_row.payment_provider = "stripe"
        ext_row.payment_reference = "cs_ext_reconcile_1"
        db.commit()

        monkeypatch.setattr(
            stripe_service,
            "_get_json",
            lambda _path, _secret: {
                "id": "cs_ext_reconcile_1",
                "status": "complete",
                "payment_status": "paid",
                "payment_intent": "pi_ext_reconcile_1",
                "currency": ext_row.currency.lower(),
                "amount_total": ext_row.gross_cents,
            },
        )
        with patch("services.server_provisioning_service.provision_server", _fake_provision()), patch(
            "services.server_dns_service.provision_server_subdomain"
        ):
            rep2 = shop_reconciliation_service.reconcile_shop(
                db, actor_user_id=owner_user.id, check_stripe=True
            )
        assert rep2["orders_marked_paid"] >= 1
        db.expire_all()
        refreshed_ent = db.query(ShopEntitlement).filter(ShopEntitlement.id == ent.id).one()
        assert refreshed_ent.status == "active"
        assert refreshed_ent.provisioning_status == "ready"
