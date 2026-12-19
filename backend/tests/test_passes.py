"""Umfassende Positiv-, Grenzfall- und Negativtests fuer das Konto-Abo-Pass-System."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    AuditLog,
    Backup,
    PassPlan,
    Role,
    RoleAiLimit,
    RoleAiProjectQuota,
    RoleFrontendBuildQuota,
    RolePermission,
    RoleVaultQuota,
    Server,
    ServerPermission,
    ShopCoupon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    ShopSubscription,
    Team,
    User,
    UserPassSubscription,
)
from services import (
    ai_limit_service,
    ai_project_quota_service,
    ai_proposal_service,
    frontend_deploy_service,
    pass_entitlement_service,
    pass_service,
    role_service,
    team_service,
    vault_blob_service,
)
from services.ai_action_errors import AiActionStateError, AiActionValidationError
from services.auth_service import AuthService
from services.panel_settings_service import PanelSettingsService
from services.social_service import SocialService


def _login(client: TestClient, username: str, password: str) -> tuple[dict, str]:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": password, "otp_code": None},
    )
    assert resp.status_code == 200
    cookies = dict(resp.cookies)
    return cookies, cookies.get("__Secure-csrf_token") or ""


def _make_user(
    db: Session,
    *,
    perms: tuple[str, ...] = (
        "passes.use",
        "messenger.use",
        "servers.create",
        "server.view",
        "server.start",
        "server.backups.create",
        "server.backups.read",
        "server.config.write",
        "teams.create",
        "teams.manage",
    ),
    social_privacy: str = "public",
) -> tuple[User, str]:
    uname = f"passu_{uuid4().hex[:6]}"
    pw = "PassTest123!"
    user = AuthService.create_user(db, uname, f"{uname}@test.de", pw)
    user.email_verified = True
    user.social_privacy = social_privacy
    if perms:
        role = Role(name=f"rp-{uuid4().hex[:6]}", is_system=False)
        db.add(role)
        db.flush()
        for key in perms:
            db.add(RolePermission(role_id=role.id, permission_key=key))
        db.flush()
        role_service.set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user, pw


def _make_server(
    db: Session,
    owner: User,
    *,
    status: str = "stopped",
    desired_power_state: str = "stopped",
    lifetime: bool = False,
) -> Server:
    srv = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
        status=status,
        desired_power_state=desired_power_state,
    )
    db.add(srv)
    db.flush()
    for pkey in (
        "server.view",
        "server.start",
        "server.backups.create",
        "server.backups.read",
        "server.config.write",
    ):
        db.add(ServerPermission(user_id=owner.id, server_id=srv.id, permission_key=pkey))
    db.flush()
    if lifetime:
        order = ShopOrder(
            number=f"ORD-{uuid4().hex[:8].upper()}",
            user_id=owner.id,
            status="paid",
            months=1,
            billing_mode="lifetime",
            net_cents=1000,
            tax_cents=190,
            gross_cents=1190,
            currency="EUR",
        )
        db.add(order)
        db.flush()
        item = ShopOrderItem(
            order_id=order.id,
            kind="plan",
            game_type="minecraft",
            name="Lifetime MC",
            quantity=1,
            unit_price_cents=1190,
            tax_rate_percent=19,
            net_cents=1000,
            tax_cents=190,
            gross_cents=1190,
        )
        db.add(item)
        db.flush()
        sub = ShopSubscription(
            user_id=owner.id,
            order_id=order.id,
            order_item_id=item.id,
            game_type="minecraft",
            name="Lifetime MC",
            status="active",
            billing_interval="month",
            billing_mode="lifetime",
            monthly_gross_cents=1190,
            tax_rate_percent=19,
            current_period_end=datetime.now(timezone.utc) + timedelta(days=365),
        )
        db.add(sub)
        ent = ShopEntitlement(
            user_id=owner.id,
            order_id=order.id,
            order_item_id=item.id,
            kind="server",
            label="Lifetime MC",
            server_id=srv.id,
            status="active",
        )
        db.add(ent)
        db.flush()
    db.commit()
    db.refresh(srv)
    return srv


def _set_flag(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


def test_default_presets_whitelabel_and_module_toggle(
    client: TestClient, db: Session, owner_cookies: dict
) -> None:
    user, pw = _make_user(db)
    u_cookies, _ = _login(client, user.username, pw)

    # Standard-Whitelabel-Name: Maunting Pass
    pub = client.get("/api/settings/public")
    assert pub.status_code == 200
    assert pub.json()["default_pass_name"] == "Maunting Pass"

    overview = client.get("/api/passes/overview", cookies=u_cookies)
    assert overview.status_code == 200
    body = overview.json()
    assert body["brand_name"] == "Maunting Pass"
    slugs = [p["slug"] for p in body["plans"]]
    assert slugs == ["free", "plus", "pro", "max"]
    assert body["current_plan"]["slug"] == "free"
    assert body["subscription"] is None

    # Whitelabel-Regel: Nur "Maunting" wird durch brand_name ersetzt ("Pass" bleibt)
    _set_flag(db, "brand_name", "CloudForge")
    try:
        pub_wl = client.get("/api/settings/public")
        assert pub_wl.json()["default_pass_name"] == "CloudForge Pass"
        assert client.get("/api/passes/overview", cookies=u_cookies).json()["brand_name"] == "CloudForge Pass"

        # Deaktivierung schaltet alle /api/passes-Endpunkte hart ab (HTTP 404)
        _set_flag(db, "passes_enabled", "false")
        assert client.get("/api/passes/overview", cookies=u_cookies).status_code == 404
        assert client.get("/api/passes/admin/plans", cookies=owner_cookies).status_code == 404
        assert pass_entitlement_service.get_effective_pass_plan(db, user) is None
    finally:
        _set_flag(db, "passes_enabled", "true")
        _set_flag(db, "brand_name", "")


def test_role_vs_pass_clean_separation_across_modules(
    db: Session, owner_user: User
) -> None:
    user, _ = _make_user(db)
    role_id = user.role_id
    assert role_id is not None

    # Bewusst hohe Rollen-Limits setzen, um saubere Trennung bei aktivem Pass zu prüfen
    db.add(RoleAiLimit(role_id=role_id, daily_token_limit=9_999_999, monthly_token_limit=99_999_999))
    db.add(RoleVaultQuota(role_id=role_id, quota_bytes=10 * 1024 * 1024 * 1024))
    db.add(RoleAiProjectQuota(role_id=role_id, max_projects=42, max_storage_mb=8192))
    db.add(RoleFrontendBuildQuota(role_id=role_id, max_cpu_cores=6, max_memory_mb=12288))
    db.commit()

    # Bei passes_enabled=False greifen die Rollen-Kontingente
    _set_flag(db, "passes_enabled", "false")
    try:
        assert ai_limit_service.resolve_effective_limits(db, user).monthly_token_limit == 99_999_999
        assert vault_blob_service.quote_fuer(db, user) == 10 * 1024 * 1024 * 1024
        assert ai_project_quota_service.get_effective_user_quota(db, user)["max_projects"] == 42
        assert frontend_deploy_service.resolve_build_quota(db, user.id).max_cpu_cores == 6
    finally:
        _set_flag(db, "passes_enabled", "true")

    # Ein-Weg-Regel: Bei aktivem Pass liefert allein die Free-Stufe alle Mengen,
    # auch die zuvor gesetzten hohen Rollenwerte werden nicht als Boden gemischt.
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()

    free_plan = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    assert ai_limit_service.resolve_effective_limits(db, user).monthly_token_limit == free_plan.ai_monthly_token_limit
    assert vault_blob_service.quote_fuer(db, user) == free_plan.vault_quota_mb * 1024 * 1024
    assert ai_project_quota_service.get_effective_user_quota(db, user)["max_projects"] == free_plan.ai_max_projects
    assert frontend_deploy_service.resolve_build_quota(db, user.id).max_cpu_cores < 6

    # Upgrade auf Pro übernimmt Pro-Grenzen; Owner bleibt immer unbegrenzt
    pro_plan = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    pass_service.assign_plan_admin(db, owner_user, username=user.username, plan_id=pro_plan.id)
    assert ai_limit_service.resolve_effective_limits(db, user).monthly_token_limit == pro_plan.ai_monthly_token_limit
    assert vault_blob_service.quote_fuer(db, user) == pro_plan.vault_quota_mb * 1024 * 1024
    assert ai_project_quota_service.get_effective_user_quota(db, user)["max_projects"] == pro_plan.ai_max_projects
    assert ai_project_quota_service.get_effective_user_quota(db, owner_user)["unlimited_projects"] is True


def test_checkout_monthly_yearly_gifting_cancel_reactivate_and_double_sub_guard(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("services.pass_service.settings.debug", True, raising=False)
    monkeypatch.setattr("services.stripe_settings_service.configured", lambda: False)

    pass_entitlement_service.ensure_default_pass_plans(db)
    plus = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()

    coupon = ShopCoupon(
        code="YEAR25",
        name="25% Jahresrabatt",
        discount_type="percent",
        discount_value=25,
        currency="EUR",
        scope="all",
        active=True,
    )
    db.add(coupon)
    db.commit()

    buyer, b_pw = _make_user(db)
    recipient, r_pw = _make_user(db)
    b_cookies, b_csrf = _login(client, buyer.username, b_pw)
    r_cookies, _ = _login(client, recipient.username, r_pw)

    # Negativtests Checkout
    consent = {"confirm_immediate_execution": True, "confirm_withdrawal_loss": True}
    assert (
        client.post(
            "/api/passes/checkout",
            cookies=b_cookies,
            headers={"X-CSRF-Token": b_csrf},
            json={"plan_id": free.id, "billing_interval": "month", "use_demo": True, **consent},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/passes/checkout",
            cookies=b_cookies,
            headers={"X-CSRF-Token": b_csrf},
            json={
                "plan_id": plus.id,
                "billing_interval": "month",
                "target_username": buyer.username,
                "use_demo": True,
                **consent,
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/passes/checkout",
            cookies=b_cookies,
            headers={"X-CSRF-Token": b_csrf},
            json={
                "plan_id": plus.id,
                "billing_interval": "month",
                "target_username": "gibts_nicht_999",
                "use_demo": True,
                **consent,
            },
        ).status_code
        == 404
    )

    # Jährlicher Checkout mit Gutschein
    yearly_res = client.post(
        "/api/passes/checkout",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={
            "plan_id": pro.id,
            "billing_interval": "year",
            "coupon_code": "YEAR25",
            "use_demo": True,
            **consent,
        },
    )
    assert yearly_res.status_code == 200, yearly_res.text
    y_data = yearly_res.json()
    assert y_data["status"] == "paid"
    assert y_data["gross_cents"] < (pro.yearly_price_cents or 0)

    ov = client.get("/api/passes/overview", cookies=b_cookies).json()
    assert ov["subscription"]["plan_slug"] == "pro"
    assert ov["subscription"]["billing_interval"] == "year"

    # Kündigen zum Laufzeitende & Reaktivieren (Prepaid -> 409; Stripe -> 200)
    canceled = client.post("/api/passes/cancel", cookies=b_cookies, headers={"X-CSRF-Token": b_csrf})
    assert canceled.status_code == 200
    assert canceled.json()["cancel_at_period_end"] is True

    assert (
        client.post("/api/passes/reactivate", cookies=b_cookies, headers={"X-CSRF-Token": b_csrf}).status_code
        == 409
    )

    sub_row = (
        db.query(UserPassSubscription)
        .filter(UserPassSubscription.user_id == buyer.id, UserPassSubscription.status == "active")
        .one()
    )
    sub_row.source = "stripe"
    sub_row.provider_reference = "sub_stripe_test_123"
    db.commit()
    monkeypatch.setattr("services.stripe_service.reactivate_subscription", lambda _ref: None)

    reactivated = client.post("/api/passes/reactivate", cookies=b_cookies, headers={"X-CSRF-Token": b_csrf})
    assert reactivated.status_code == 200
    assert reactivated.json()["cancel_at_period_end"] is False

    # Geschenk an anderen Nutzer per username
    gift_res = client.post(
        "/api/passes/checkout",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={
            "plan_id": plus.id,
            "billing_interval": "month",
            "target_username": recipient.username,
            "use_demo": True,
            **consent,
        },
    )
    assert gift_res.status_code == 200, gift_res.text
    r_ov = client.get("/api/passes/overview", cookies=r_cookies).json()
    assert r_ov["subscription"]["plan_slug"] == "plus"
    assert r_ov["subscription"]["source"] == "gift"

    # Partieller Unique-Index blockiert zweite aktive Subscription pro Nutzer auf DB-Ebene
    dup = UserPassSubscription(
        user_id=buyer.id,
        plan_id=plus.id,
        status="active",
        source="admin",
        billing_interval="month",
    )
    db.add(dup)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_pass_checkout_coupon_scope_and_optional_invoice_address(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("services.pass_service.settings.debug", True, raising=False)
    monkeypatch.setattr("services.stripe_settings_service.configured", lambda: False)
    pass_entitlement_service.ensure_default_pass_plans(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    db.add_all(
        [
            ShopCoupon(
                code="PASS20",
                name="Nur Pass",
                discount_type="percent",
                discount_value=20,
                currency="EUR",
                scope="pass",
                active=True,
            ),
            ShopCoupon(
                code="PLAN20",
                name="Nur Tarife",
                discount_type="percent",
                discount_value=20,
                currency="EUR",
                scope="plans",
                active=True,
            ),
        ]
    )
    db.commit()

    buyer, b_pw = _make_user(db)
    b_cookies, b_csrf = _login(client, buyer.username, b_pw)

    # Tarif-Gutschein funktioniert nicht fuer den Pass.
    consent = {"confirm_immediate_execution": True, "confirm_withdrawal_loss": True}
    wrong_scope = client.post(
        "/api/passes/checkout",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={
            "plan_id": pro.id,
            "billing_interval": "month",
            "coupon_code": "PLAN20",
            "use_demo": True,
            "buyer_email": "kunde@example.de",
            **consent,
        },
    )
    assert wrong_scope.status_code == 422
    assert "Server-Tarife" in wrong_scope.text

    # Teilweise Anschrift bleibt ungueltig.
    partial = client.post(
        "/api/passes/checkout",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={
            "plan_id": pro.id,
            "billing_interval": "month",
            "use_demo": True,
            "buyer_email": "kunde@example.de",
            "buyer_name": "Nur Name",
            **consent,
        },
    )
    assert partial.status_code == 422
    assert "Rechnungsfelder" in partial.text

    # Pass-Gutschein funktioniert mit reiner Rechnungs-E-Mail ohne Anschrift.
    ok = client.post(
        "/api/passes/checkout",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={
            "plan_id": pro.id,
            "billing_interval": "month",
            "coupon_code": "PASS20",
            "use_demo": True,
            "buyer_email": "kunde@example.de",
            **consent,
        },
    )
    assert ok.status_code == 200, ok.text
    data = ok.json()
    assert data["gross_cents"] == round(pro.monthly_price_cents * 0.8)
    order = db.get(ShopOrder, data["order_id"])
    assert order is not None
    assert order.coupon_code == "PASS20"
    assert order.buyer_email == "kunde@example.de"
    assert order.buyer_name is None
    assert order.buyer_street is None


def test_stripe_sync_refund_expiry_and_profile_privacy(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("services.pass_service.settings.debug", True, raising=False)
    monkeypatch.setattr("services.stripe_settings_service.configured", lambda: False)
    pass_entitlement_service.ensure_default_pass_plans(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    db.commit()

    user, pw = _make_user(db, social_privacy="public")
    viewer, v_pw = _make_user(db)
    u_cookies, u_csrf = _login(client, user.username, pw)
    v_cookies, _ = _login(client, viewer.username, v_pw)

    checkout = client.post(
        "/api/passes/checkout",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={
            "plan_id": pro.id,
            "billing_interval": "month",
            "use_demo": True,
            "confirm_immediate_execution": True,
            "confirm_withdrawal_loss": True,
        },
    )
    assert checkout.status_code == 200, checkout.text
    order_id = checkout.json()["order_id"]

    # Öffentliches Profil zeigt pass_summary und respektiert social_show_passes=False
    pub_res = client.get(f"/api/social/profile/public/{user.username}", cookies=v_cookies)
    assert pub_res.status_code == 200, pub_res.text
    pub = pub_res.json()
    assert pub["pass_summary"]["brand_name"] == "Maunting Pass"
    assert pub["pass_summary"]["plan_name"] == "Pro"
    assert pub["pass_summary"]["is_paid"] is True

    user.social_show_passes = False
    db.commit()
    pub_hidden = client.get(f"/api/social/profile/public/{user.username}", cookies=v_cookies).json()
    assert pub_hidden["pass_summary"] is None

    # Eigenes Profil sieht pass_summary auch bei social_show_passes=False
    self_prof = SocialService.get_profile(db, user.id, user)
    assert self_prof["pass_summary"]["plan_name"] == "Pro"

    # Erstattung widerruft Subscription fail-closed zurück auf Free
    order = db.get(ShopOrder, order_id)
    assert order is not None
    pass_service.on_order_refunded(db, order)
    after_refund = client.get("/api/passes/overview", cookies=u_cookies).json()
    assert after_refund["current_plan"]["slug"] == "free"
    assert after_refund["subscription"] is None

    # Ablauf-Job beendet abgelaufene Abos automatisch
    sub = UserPassSubscription(
        user_id=user.id,
        plan_id=pro.id,
        status="active",
        source="prepaid",
        billing_interval="month",
        current_period_end=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    db.add(sub)
    db.commit()
    expired_count = pass_service.expire_due_pass_subscriptions(db)
    assert expired_count == 1
    db.refresh(sub)
    assert sub.status == "expired"


def test_backup_lifetime_team_limits_and_graceful_downgrade(
    client: TestClient, db: Session, owner_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    plus = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    # Engere Testgrenzen für schnelle Prüfung
    free.max_backups_per_server = 1
    free.auto_backups_enabled = False
    free.max_active_lifetime_servers = 1
    free.max_teams_owned = 1
    free.max_team_members = 2
    plus.max_active_lifetime_servers = 3
    db.commit()

    user, pw = _make_user(db)
    other, _ = _make_user(db)
    third, _ = _make_user(db)
    u_cookies, u_csrf = _login(client, user.username, pw)

    # Backup-Limit + Auto-Backup-Sperre auf Free
    srv1 = _make_server(db, user, status="running", desired_power_state="running", lifetime=True)
    srv2 = _make_server(db, user, status="stopped", desired_power_state="stopped", lifetime=True)
    db.add(Backup(server_id=srv1.id, filename="b1.tar.gz", size_mb=1))
    db.commit()

    # Zweites Backup auf Free -> 403
    bk_res = client.post(
        f"/api/backups/{srv1.id}",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={"name": "zu viel"},
    )
    assert bk_res.status_code == 403

    # Auto-Backup auf Free aktivieren -> 403
    auto_res = client.patch(
        f"/api/backups/{srv1.id}/settings",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={"backup_on_start": True, "backup_interval_hours": 6},
    )
    assert auto_res.status_code == 403
    db.refresh(srv1)
    assert srv1.backup_interval_hours is None

    # Singra AI Auto-Backup-Proposal wird auf Free ebenfalls abgewiesen
    from models import AiConversation

    conv = AiConversation(id=str(uuid4()), user_id=user.id, server_id=srv1.id, title="Bk")
    db.add(conv)
    db.commit()
    proposal = ai_proposal_service.create_proposal(
        db,
        user=user,
        conversation=conv,
        tool_name="propose_backup_schedule_set",
        arguments={
            "server_id": srv1.id,
            "interval_hours": 12,
            "reason": "Auto",
            "expected_effect": "Auto-Backup-Zeitplan",
        },
        correlation_id=str(uuid4()),
    )
    _, confirm_token = ai_proposal_service.confirm_proposal(db, proposal_id=proposal.id, user=user)
    with pytest.raises(AiActionStateError, match="AI_ACTION_EXECUTION_FAILED") as exc_info:
        ai_proposal_service.execute_proposal(
            db, proposal_id=proposal.id, user=user, confirmation_token=confirm_token
        )
    assert isinstance(exc_info.value.__cause__, AiActionValidationError)
    assert "Backup" in str(exc_info.value.__cause__)
    db.refresh(srv1)
    assert srv1.backup_interval_hours is None

    # Das Recht `server.backups.auto` allein reicht nicht: die Pass-Stufe muss
    # automatische Backups zusätzlich erlauben (PassPlan.auto_backups_enabled).
    db.add(ServerPermission(user_id=user.id, server_id=srv1.id, permission_key="server.backups.auto"))
    db.commit()
    auto_denied = client.patch(
        f"/api/backups/{srv1.id}/settings",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={"backup_on_start": True, "backup_interval_hours": 12, "backup_retention_count": 1},
    )
    assert auto_denied.status_code == 403

    free.auto_backups_enabled = True
    db.commit()
    auto_ok = client.patch(
        f"/api/backups/{srv1.id}/settings",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={"backup_on_start": True, "backup_interval_hours": 12, "backup_retention_count": 1},
    )
    assert auto_ok.status_code == 200, auto_ok.text

    # Lifetime-Server-Limit: 1 aktiver Server läuft (srv1), Start von srv2 scheitert auf Free -> 403
    start_denied = client.post(
        f"/api/servers/{srv2.id}/start",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
    )
    assert start_denied.status_code == 403

    # Team-Limit auf Free (max 1 Team, max 2 Mitglieder inkl. Owner)
    t1 = team_service.create_team(db, user=user, name="Alpha")
    with pytest.raises(HTTPException) as team_exc:
        team_service.create_team(db, user=user, name="Beta")
    assert team_exc.value.status_code == 409

    # Upgrade auf Plus -> srv2 läuft nun legal mit srv1 gemeinsam
    pass_service.assign_plan_admin(db, owner_user, username=user.username, plan_id=plus.id)
    srv2.status = "running"
    srv2.desired_power_state = "running"
    db.commit()

    # Schonendes Downgrade auf Free: Überzähliger Lifetime-Server (srv2) wird gestoppt, NIEMALS gelöscht!
    stopped_calls: list[int] = []

    def _fake_lifecycle(session, server, operation: str, notification=None, task_id=None):
        assert operation == "stop"
        server.status = "stopped"
        server.desired_power_state = "stopped"
        stopped_calls.append(server.id)
        return {"status": "stopped", "operation": "stop"}

    monkeypatch.setattr(
        "services.server_lifecycle_service.queue_lifecycle_operation",
        _fake_lifecycle,
    )
    pass_service.revoke_plan_admin(db, owner_user, username=user.username, reason="Graceful downgrade check")
    db.refresh(srv1)
    db.refresh(srv2)
    assert srv2.status == "stopped"
    assert srv2.desired_power_state == "stopped"
    assert db.get(Server, srv1.id) is not None and db.get(Server, srv2.id) is not None
    assert srv2.id in stopped_calls
    assert t1.id > 0
    assert other.id != third.id


def test_admin_plan_crud_username_assign_revoke_and_permissions(
    client: TestClient, db: Session, owner_cookies: dict
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()

    regular, r_pw = _make_user(db, perms=("passes.use",))
    target, _ = _make_user(db, perms=("passes.use",))
    r_cookies, r_csrf = _login(client, regular.username, r_pw)
    o_csrf = owner_cookies.get("__Secure-csrf_token") or ""

    # Ohne passes.manage -> 403
    assert client.get("/api/passes/admin/plans", cookies=r_cookies).status_code == 403
    assert (
        client.post(
            "/api/passes/admin/assign",
            cookies=r_cookies,
            headers={"X-CSRF-Token": r_csrf},
            json={"username": target.username, "plan_id": 1},
        ).status_code
        == 403
    )

    # Admin legt benutzerdefinierte Stufe an
    created = client.post(
        "/api/passes/admin/plans",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": o_csrf},
        json={
            "slug": "ultra",
            "name": "Ultra",
            "monthly_price_cents": 1999,
            "yearly_price_cents": 19900,
            "vault_quota_mb": 40960,
            "auto_backups_enabled": True,
            "max_active_lifetime_servers": 12,
            "profile_badge_text": "ULTRA",
        },
    )
    assert created.status_code == 201, created.text
    ultra_id = created.json()["id"]

    # Benutzersuche & Zuweisung per username (keine rohe numerische ID nötig)
    lookup = client.get(f"/api/passes/admin/users?q={target.username[:5]}", cookies=owner_cookies)
    assert lookup.status_code == 200
    assert any(entry["username"] == target.username for entry in lookup.json())

    assigned = client.post(
        "/api/passes/admin/assign",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": o_csrf},
        json={"username": target.username, "plan_id": ultra_id, "duration_days": 30},
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["username"] == target.username
    assert assigned.json()["plan_slug"] == "ultra"

    # Stufe mit aktivem Abonnenten darf nicht gelöscht werden -> 409
    assert (
        client.delete(
            f"/api/passes/admin/plans/{ultra_id}",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": o_csrf},
        ).status_code
        == 409
    )

    # Entzug per username + Prüfung Audit-Log (Stufe mit historischem Abo bleibt geschützt -> 409)
    revoked = client.post(
        "/api/passes/admin/revoke",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": o_csrf},
        json={"username": target.username, "reason": "Test-Entzug"},
    )
    assert revoked.status_code == 200
    assert (
        db.query(AuditLog).filter(AuditLog.action.like("passes.%")).count()
        >= 3
    )
    assert (
        client.delete(
            f"/api/passes/admin/plans/{ultra_id}",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": o_csrf},
        ).status_code
        == 409
    )

    # Unbenutzte Stufe ohne Abonnements lässt sich sauber löschen -> 204
    unused = client.post(
        "/api/passes/admin/plans",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": o_csrf},
        json={"slug": "ultra-unused", "name": "Ultra Unused", "monthly_price_cents": 2999},
    )
    assert unused.status_code == 201
    assert (
        client.delete(
            f"/api/passes/admin/plans/{unused.json()['id']}",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": o_csrf},
        ).status_code
        == 204
    )


def test_public_pass_catalog_endpoint_and_privacy(
    client: TestClient, db: Session
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()

    _set_flag(db, "brand_name", "NordHosting")
    try:
        res = client.get("/api/passes/public")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["enabled"] is True
        assert body["brand_name"] == "NordHosting Pass"
        assert isinstance(body["active_modules"], dict)
        assert [p["slug"] for p in body["plans"]] == ["free", "plus", "pro", "max"]
        assert all(p["subscriber_count"] == 0 for p in body["plans"])

        _set_flag(db, "passes_enabled", "false")
        disabled_res = client.get("/api/passes/public")
        assert disabled_res.status_code == 404
    finally:
        _set_flag(db, "passes_enabled", "true")
        _set_flag(db, "brand_name", "")


def test_pass_off_role_resource_quota_and_endpoint(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict
) -> None:
    role = Role(name=f"bk-quota-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.commit()
    db.refresh(role)

    csrf = owner_cookies.get("__Secure-csrf_token") or ""
    _set_flag(db, "passes_enabled", "true")
    conflict = client.put(
        f"/api/roles/{role.id}/resource-quota",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        json={"max_backups_per_server": 1, "max_backup_storage_mb": 200, "max_custom_cosmetics": 2},
    )
    assert conflict.status_code == 409

    _set_flag(db, "passes_enabled", "false")
    try:
        saved = client.put(
            f"/api/roles/{role.id}/resource-quota",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            json={"max_backups_per_server": 1, "max_backup_storage_mb": 200, "max_custom_cosmetics": 2},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json() == {
            "max_backups_per_server": 1,
            "max_backup_storage_mb": 200,
            "max_custom_cosmetics": 2,
        }
        fetched = client.get(f"/api/roles/{role.id}/resource-quota", cookies=owner_cookies)
        assert fetched.status_code == 200
        assert fetched.json() == saved.json()

        user, pw = _make_user(db)
        role_service.set_user_roles(db, user, [role.id])
        srv = _make_server(db, user, lifetime=False)
        db.add(Backup(server_id=srv.id, filename="existing.tar.gz", size_mb=1))
        db.commit()

        u_cookies, u_csrf = _login(client, user.username, pw)
        # Zweites Backup scheitert am Rollen-Kontingent (max_backups_per_server = 1)
        bk_blocked = client.post(
            f"/api/backups/{srv.id}",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
            json={"name": "too-many"},
        )
        assert bk_blocked.status_code == 403

        # Auto-Backup bleibt ohne `server.backups.auto` auch bei Pass=AUS gesperrt
        auto_blocked = client.patch(
            f"/api/backups/{srv.id}/settings",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
            json={"backup_on_start": True, "backup_interval_hours": 6},
        )
        assert auto_blocked.status_code == 403
    finally:
        _set_flag(db, "passes_enabled", "true")


def test_role_resource_quota_ignores_roles_without_row(
    db: Session, regular_user: User
) -> None:
    """Eine Rolle ohne eigene Quote-Zeile darf ein konfiguriertes Kontingent nicht aufheben."""
    from models import RoleResourceQuota
    from services import role_resource_quota_service

    configured = Role(name=f"rq-{uuid4().hex[:6]}", is_system=False)
    empty = Role(name=f"rq-{uuid4().hex[:6]}", is_system=False)
    db.add_all([configured, empty])
    db.flush()
    db.add(
        RoleResourceQuota(
            role_id=configured.id,
            max_backups_per_server=2,
            max_backup_storage_mb=500,
            max_custom_cosmetics=1,
        )
    )
    role_service.set_user_roles(db, regular_user, [configured.id, empty.id])
    db.commit()

    values = role_resource_quota_service.resolve_effective_for_user(db, regular_user)

    assert values.max_backups_per_server == 2
    assert values.max_backup_storage_mb == 500
    assert values.max_custom_cosmetics == 1

    ohne_zeile, _ = _make_user(db)
    unlimited = role_resource_quota_service.resolve_effective_for_user(db, ohne_zeile)
    assert unlimited.max_backups_per_server is None
    assert unlimited.max_backup_storage_mb is None
    assert unlimited.max_custom_cosmetics is None


def test_backup_quota_wird_zentral_geprueft_auch_ohne_benutzer(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Der Orchestrator prueft das Kontingent selbst (Scheduler/Auto), Pflicht-Backups nicht."""
    from models import RoleResourceQuota
    from services._pass_errors import PassForbiddenError
    from services.backup_orchestrator import create_server_backup

    user, _ = _make_user(db)
    role = Role(name=f"bk-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    db.add(
        RoleResourceQuota(
            role_id=role.id,
            max_backups_per_server=1,
            max_backup_storage_mb=None,
            max_custom_cosmetics=None,
        )
    )
    role_service.set_user_roles(db, user, [role.id])
    srv = _make_server(db, user, lifetime=True)
    db.add(Backup(server_id=srv.id, filename="existing.tar.gz", size_mb=1))
    db.commit()

    # Ohne uebergebenen Benutzer greift der aktive Shop-Inhaber des Servers.
    with pytest.raises(PassForbiddenError):
        create_server_backup(srv.id, db, _lock_held=True)

    fake_backup = Backup(
        server_id=srv.id,
        filename="pflicht.tar.gz",
        size_mb=1,
        name="pre_switch",
    )
    monkeypatch.setattr(
        "services.backup_service.run_backup",
        lambda *args, **kwargs: fake_backup,
    )

    result = create_server_backup(srv.id, db, _lock_held=True, mandatory=True)
    assert result is fake_backup


def test_lifetime_slot_pruefung_erst_nach_rechtepruefung(db: Session) -> None:
    from services.actor_context import ActorContext
    from services.server_action_service import _validate_lifecycle_request

    pass_entitlement_service.ensure_default_pass_plans(db)
    _set_flag(db, "passes_enabled", "true")
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    free.max_active_lifetime_servers = 1
    db.commit()

    owner, _ = _make_user(db)
    _make_server(db, owner, status="running", desired_power_state="running", lifetime=True)
    srv2 = _make_server(db, owner, lifetime=True)
    stranger, _ = _make_user(db, perms=("passes.use",))

    with pytest.raises(HTTPException) as excinfo:
        _validate_lifecycle_request(db, ActorContext.for_user(stranger), srv2.id, "start")
    assert excinfo.value.status_code == 403
    assert "Keine Berechtigung" in str(excinfo.value.detail)

    with pytest.raises(HTTPException) as excinfo:
        _validate_lifecycle_request(db, ActorContext.for_user(owner), srv2.id, "start")
    assert excinfo.value.status_code == 403
    assert "Lifetime-Server-Limit" in str(excinfo.value.detail)
