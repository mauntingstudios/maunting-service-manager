"""Reproduktions- und Regressionstests fuer Logik-Review Batch 1 (Funde 1, 2, 17)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import PassPlan, PassPlanRole, Role, RolePermission, User, UserPassSubscription
from schemas.passes import PassPlanCreateRequest
from services import (
    pass_entitlement_service,
    pass_service,
    rechtevergabe_service,
    role_service,
)
from services.auth_service import AuthService
from services.panel_settings_service import PanelSettingsService


def _make_user(db: Session, *, perms: tuple[str, ...] = (), is_owner: bool = False) -> tuple[User, str]:
    pw = "ReviewBatch1!123"
    uname = f"lb1_{uuid4().hex[:8]}"
    user = AuthService.create_user(db, uname, f"{uname}@example.invalid", pw)
    user.email_verified = True
    user.is_owner = is_owner
    if perms:
        role = Role(name=f"lb1_role_{uuid4().hex[:6]}", is_system=False)
        db.add(role)
        db.flush()
        for key in perms:
            db.add(RolePermission(role_id=role.id, permission_key=key))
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


def _enable_passes_with_priv_plan(db: Session) -> tuple[PassPlan, Role]:
    PanelSettingsService.invalidate_cache()
    PanelSettingsService.set("passes_enabled", "true", db=db)
    pass_entitlement_service.ensure_default_pass_plans(db)
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    priv_role = Role(name=f"lb1_pass_priv_{uuid4().hex[:6]}", is_system=False)
    db.add(priv_role)
    db.flush()
    db.add(RolePermission(role_id=priv_role.id, permission_key="panel.settings.write"))
    db.flush()
    db.add(PassPlanRole(plan_id=pro.id, role_id=priv_role.id, origin="operator"))
    db.commit()
    return pro, priv_role


# ── Fund 1: Eskalationsschutz schliesst Pass-Rollen ein ───────────────────────


def test_admin_update_and_delete_block_escalation_from_pass_role(
    client: TestClient, db: Session
) -> None:
    pro, _ = _enable_passes_with_priv_plan(db)
    actor, actor_pw = _make_user(db, perms=("users.manage",))
    target, _ = _make_user(db, perms=())

    db.add(
        UserPassSubscription(
            user_id=target.id,
            plan_id=pro.id,
            status="active",
            source="prepaid",
            billing_interval="month",
            current_period_end=datetime.now(timezone.utc) + timedelta(days=20),
        )
    )
    db.commit()

    cookies, csrf = _login(client, actor.username, actor_pw)

    patch_res = client.patch(
        f"/api/admin/users/{target.id}",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={"email": "hijack@test.de"},
    )
    assert patch_res.status_code == 403, patch_res.text

    del_res = client.delete(
        f"/api/admin/users/{target.id}",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
    )
    assert del_res.status_code == 403, del_res.text


def test_check_role_assignment_blocks_escalation_from_pass_role(db: Session) -> None:
    pro, _ = _enable_passes_with_priv_plan(db)
    actor, _ = _make_user(db, perms=("users.permissions.manage",))
    target, _ = _make_user(db, perms=())

    db.add(
        UserPassSubscription(
            user_id=target.id,
            plan_id=pro.id,
            status="active",
            source="prepaid",
            billing_interval="month",
            current_period_end=datetime.now(timezone.utc) + timedelta(days=20),
        )
    )
    db.commit()

    with pytest.raises(rechtevergabe_service.RechteFehler) as exc:
        rechtevergabe_service.check_role_assignment(db, actor, target.id, [])
    assert exc.value.status_code == 403


# ── Fund 2: Einheitlicher Pass-Resolver & create_plan_admin Default-Free ──────


def test_pass_resolvers_agree_on_default_free_and_do_not_fallback_to_older_rows(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    PanelSettingsService.invalidate_cache()
    PanelSettingsService.set("passes_enabled", "true", db=db)
    pass_entitlement_service.ensure_default_pass_plans(db)
    free = db.query(PassPlan).filter(PassPlan.is_default_free.is_(True)).one()
    pro = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    user, _ = _make_user(db)

    # Selbst wenn der Default-Free-Plan per DB-Altstand active=False haette,
    # liefern beide Resolver exakt dieselbe Stufe.
    free.active = False
    db.commit()
    eff_single = pass_entitlement_service.get_effective_pass_plan(db, user)
    eff_batch = pass_entitlement_service._effective_plan_ids_for_users(db, [user])
    assert eff_single is not None
    assert eff_batch.get(user.id) == eff_single.id

    free.active = True
    db.commit()

    # Auch wenn fuer einen Nutzer hypothetisch eine neuere abgelaufene und eine
    # aeltere aktive Zeile vorlaegen, faellt der Batch-Resolver nie auf die
    # aeltere Zeile zurueck (exakt dieselbe Regel wie get_active_subscription).
    jetzt = datetime.now(timezone.utc)
    newer_expired = UserPassSubscription(
        id=200,
        user_id=user.id,
        plan_id=pro.id,
        status="active",
        source="prepaid",
        billing_interval="month",
        current_period_end=jetzt - timedelta(days=1),
    )
    newer_expired.plan = pro
    older_active = UserPassSubscription(
        id=100,
        user_id=user.id,
        plan_id=pro.id,
        status="active",
        source="prepaid",
        billing_interval="month",
        current_period_end=jetzt + timedelta(days=30),
    )
    older_active.plan = pro

    active_map = pass_entitlement_service._select_active_subscriptions_by_user(
        [newer_expired, older_active], jetzt
    )
    assert user.id not in active_map


def test_create_plan_admin_forces_active_true_for_default_free(db: Session) -> None:
    PanelSettingsService.invalidate_cache()
    PanelSettingsService.set("passes_enabled", "true", db=db)
    pass_entitlement_service.ensure_default_pass_plans(db)
    owner, _ = _make_user(db, is_owner=True)

    created = pass_service.create_plan_admin(
        db,
        owner,
        PassPlanCreateRequest(
            slug=f"free-neu-{uuid4().hex[:4]}",
            name="Free Neu",
            is_default_free=True,
            active=False,
            monthly_price_cents=999,
            yearly_price_cents=9990,
        ),
    )
    assert created["is_default_free"] is True
    assert created["active"] is True
    assert created["monthly_price_cents"] == 0
    assert created["yearly_price_cents"] is None


# ── Fund 17: revoke_plan_admin mit gleichem Schutz wie assign_plan_admin ──────


def test_revoke_plan_admin_protects_owner_self_and_higher_privileges(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    pro, _ = _enable_passes_with_priv_plan(db)
    owner, _ = _make_user(db, is_owner=True)
    actor, _ = _make_user(db, perms=("passes.manage",))
    target, _ = _make_user(db, perms=())

    plus = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    for u, plan_obj, ref in (
        (owner, pro, "sub_owner_rev"),
        (actor, plus, "sub_actor_rev"),
        (target, pro, "sub_target_rev"),
    ):
        db.add(
            UserPassSubscription(
                user_id=u.id,
                plan_id=plan_obj.id,
                status="active",
                source="stripe",
                billing_interval="month",
                provider_reference=ref,
                current_period_end=datetime.now(timezone.utc) + timedelta(days=20),
            )
        )
    db.commit()

    stripe_calls: list[str] = []
    monkeypatch.setattr(
        pass_service.stripe_service,
        "cancel_subscription_at_period_end",
        lambda ref: stripe_calls.append(ref) or {"id": ref},
    )

    # Non-owner darf Owner nicht anfassen.
    with pytest.raises(pass_service.PassForbiddenError):
        pass_service.revoke_plan_admin(db, actor, username=owner.username, reason="Missbrauch")

    # Actor darf sich nicht selbst entziehen.
    with pytest.raises(pass_service.PassForbiddenError):
        pass_service.revoke_plan_admin(db, actor, username=actor.username, reason="Selbstentzug")

    # Non-owner ohne panel.settings.write darf kein Ziel mit diesem Pass-Recht entziehen.
    with pytest.raises(pass_service.PassForbiddenError):
        pass_service.revoke_plan_admin(db, actor, username=target.username, reason="Eskalation")

    assert stripe_calls == []

    # Owner darf das Ziel regulaer entziehen.
    res = pass_service.revoke_plan_admin(db, owner, username=target.username, reason="Betreiber-Entzug")
    assert res["revoked"] is True
    assert stripe_calls == ["sub_target_rev"]
