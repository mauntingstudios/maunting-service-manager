"""Tests fuer Stufen-Rollen, alle KI-Felder, 6-Stufen-Limit und Team-Leitung."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Role,
    RolePermission,
    TeamInvitation,
    TeamRole,
    UserPassSubscription,
)
from services import (
    pass_entitlement_service,
    pass_service,
    permission_service,
    role_service,
    team_service,
)
from services.auth_service import AuthService


def _make_user(db: Session, *, perms: tuple[str, ...] = ("passes.use",)):
    uname = f"tier_{uuid4().hex[:6]}"
    pw = "PassTest123!"
    user = AuthService.create_user(db, uname, f"{uname}@test.de", pw)
    user.email_verified = True
    if perms:
        role = Role(name=f"tr-{uuid4().hex[:6]}", is_system=False)
        db.add(role)
        db.flush()
        for key in perms:
            db.add(RolePermission(role_id=role.id, permission_key=key))
        db.flush()
        role_service.set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user, pw


def _make_role(db: Session, keys: tuple[str, ...]) -> Role:
    role = Role(name=f"planrole-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    for key in keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.commit()
    db.refresh(role)
    return role


def _login(client: TestClient, username: str, password: str) -> tuple[dict, str]:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": password, "otp_code": None},
    )
    assert resp.status_code == 200
    cookies = dict(resp.cookies)
    return cookies, cookies.get("__Secure-csrf_token") or ""


def test_plan_roles_crud_serialization_capabilities_and_limit_6(
    client: TestClient, db: Session, owner_cookies: dict
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    csrf = owner_cookies.get("__Secure-csrf_token") or ""
    ai_role = _make_role(db, ("ai.chat.use", "teams.create"))
    other_role = _make_role(db, ("users.read",))

    created = client.post(
        "/api/passes/admin/plans",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        json={
            "slug": "teamplus",
            "name": "Team Plus",
            "monthly_price_cents": 699,
            "role_ids": [ai_role.id],
            "ai_max_context_tokens": 8192,
        },
    )
    assert created.status_code == 201, created.text
    plan = created.json()
    plan_id = plan["id"]
    assert plan["role_ids"] == [ai_role.id]
    assert plan["roles"][0]["name"] == ai_role.name
    assert plan["roles"][0]["has_ai_permission"] is True
    assert plan["has_ai_role"] is True
    assert plan["has_linked_roles"] is True
    assert plan["ai_max_context_tokens"] == 8192

    # Admin-Liste liefert Rollendetails; öffentliche Katalogausgabe verrät nichts.
    admin_list = client.get("/api/passes/admin/plans", cookies=owner_cookies)
    assert admin_list.status_code == 200
    admin_entry = next(p for p in admin_list.json() if p["id"] == plan_id)
    assert admin_entry["role_ids"] == [ai_role.id]
    assert admin_entry["roles"][0]["id"] == ai_role.id

    public = client.get("/api/passes/public")
    assert public.status_code == 200
    public_entry = next(p for p in public.json()["plans"] if p["id"] == plan_id)
    assert public_entry["role_ids"] == []
    assert public_entry["roles"] == []
    assert public_entry["has_ai_role"] is True
    assert ai_role.name not in public.text

    # Rechte der Stufe werden lazy über einen eigenen Endpoint ohne Auth geladen.
    caps = client.get(f"/api/passes/plans/{plan_id}/capabilities")
    assert caps.status_code == 200, caps.text
    cap_body = caps.json()
    assert cap_body["plan_id"] == plan_id
    keys = {item["key"] for item in cap_body["permissions"]}
    assert {"ai.chat.use", "teams.create"} <= keys
    assert ai_role.name not in caps.text

    # Bearbeiten ersetzt Rollen komplett und speichert alle KI-Felder.
    updated = client.put(
        f"/api/passes/admin/plans/{plan_id}",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        json={
            "role_ids": [other_role.id],
            "ai_five_hour_token_limit": 111,
            "ai_weekly_token_limit": 222,
            "ai_monthly_dictation_minutes_limit": 33,
            "ai_max_reasoning_effort": 4,
            "ai_max_memory_entries": 77,
            "ai_max_attachment_storage_mb": 88,
            "ai_max_context_tokens": 4096,
            "ai_router_only": True,
            "ai_soft_cap_downgrade": False,
            "ai_allow_all_models": False,
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["role_ids"] == [other_role.id]
    assert body["roles"][0]["name"] == other_role.name
    assert body["has_ai_role"] is False
    assert body["ai_five_hour_token_limit"] == 111
    assert body["ai_weekly_token_limit"] == 222
    assert body["ai_monthly_dictation_minutes_limit"] == 33
    assert body["ai_max_reasoning_effort"] == 4
    assert body["ai_max_memory_entries"] == 77
    assert body["ai_max_attachment_storage_mb"] == 88
    assert body["ai_max_context_tokens"] == 4096
    assert body["ai_router_only"] is True
    assert body["ai_soft_cap_downgrade"] is False
    assert body["ai_allow_all_models"] is False

    caps2 = client.get(f"/api/passes/plans/{plan_id}/capabilities").json()
    assert {item["key"] for item in caps2["permissions"]} == {"users.read"}

    # Gebundene Rolle darf nicht gelöscht werden.
    with pytest.raises(ValueError, match="Pass-Stufe"):
        role_service.delete_role(db, other_role)

    # Höchstens 6 Stufen: Standard 4 + 1 = 5, also noch eine, dann 409.
    for slug in ("sixth", "seventh"):
        res = client.post(
            "/api/passes/admin/plans",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            json={"slug": slug, "name": slug.title(), "monthly_price_cents": 100},
        )
        if slug == "sixth":
            assert res.status_code == 201, res.text
        else:
            assert res.status_code == 409
            assert "höchstens 6" in res.json()["detail"]
    assert db.query(PassPlan).count() == 6

    # Standard-Free hat 0 eigene Teams.
    free = db.query(PassPlan).filter(PassPlan.is_default_free.is_(True)).one()
    assert free.max_teams_owned == 0


def test_plan_roles_grant_switch_and_fallback_without_touching_own_roles(
    db: Session, owner_user,
) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    plus = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    free_role = _make_role(db, ("ai.chat.use",))
    plus_role = _make_role(db, ("teams.create",))

    pass_service.update_plan_admin(
        db,
        owner_user,
        free.id,
        pass_service.PassPlanUpdateRequest(role_ids=[free_role.id]),
    )
    pass_service.update_plan_admin(
        db,
        owner_user,
        plus.id,
        pass_service.PassPlanUpdateRequest(role_ids=[plus_role.id]),
    )

    own_role = _make_role(db, ("users.read",))
    user, pw = _make_user(db, perms=())
    role_service.set_user_roles(db, user, [own_role.id])
    db.commit()
    db.refresh(user)
    own_before = role_service.effective_user_role_ids(db, user)

    # Ohne Abo: Free-Stufe verknüpft die KI-Rolle, eigene Rolle bleibt.
    assert permission_service.has_global_permission(db, user, "ai.chat.use") is True
    assert permission_service.has_global_permission(db, user, "teams.create") is False
    assert permission_service.has_global_permission(db, user, "users.read") is True
    assert permission_service.benutzer_mit_recht(db, [user], "ai.chat.use") == {user.id}
    assert role_service.effective_user_role_ids(db, user) == own_before

    # Plus-Abo ersetzt die Pass-Rollen; die alte Free-Rolle ist weg.
    pass_service.assign_plan_admin(db, owner_user, username=user.username, plan_id=plus.id)
    db.refresh(user)
    assert permission_service.has_global_permission(db, user, "teams.create") is True
    assert permission_service.has_global_permission(db, user, "ai.chat.use") is False
    assert permission_service.has_global_permission(db, user, "users.read") is True
    assert role_service.effective_user_role_ids(db, user) == own_before

    # Abgelaufenes Abo (Kündigung/Ablauf/Erstattung): zurück auf Free + eigene Rolle.
    sub = db.query(UserPassSubscription).filter(UserPassSubscription.user_id == user.id).one()
    sub.current_period_end = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    db.refresh(user)
    assert permission_service.has_global_permission(db, user, "teams.create") is False
    assert permission_service.has_global_permission(db, user, "ai.chat.use") is True
    assert permission_service.has_global_permission(db, user, "users.read") is True
    assert role_service.effective_user_role_ids(db, user) == own_before

    # Pass-Modul aus: keine Pass-Rollen, nur die eigene Rolle.
    from services.panel_settings_service import PanelSettingsService

    PanelSettingsService.set("passes_enabled", "false", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()
    try:
        assert permission_service.has_global_permission(db, user, "ai.chat.use") is False
        assert permission_service.has_global_permission(db, user, "users.read") is True
    finally:
        PanelSettingsService.set("passes_enabled", "true", db=db)
        db.commit()
        PanelSettingsService.invalidate_cache()


def test_team_leadership_needs_create_and_slot_but_member_join_is_open(db: Session) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    free = db.query(PassPlan).filter(PassPlan.slug == "free").one()
    free.max_teams_owned = 10
    db.commit()

    founder, _ = _make_user(db, perms=("teams.create", "team.members.invite"))
    member, _ = _make_user(db, perms=())

    # Gründer legt zwei Teams an (Limit 10).
    team_a = team_service.create_team(db, user=founder, name=f"A-{uuid4().hex[:5]}")
    team_b = team_service.create_team(db, user=founder, name=f"B-{uuid4().hex[:5]}")

    # Ohne teams.create darf man beliebig vielen Teams als normales Mitglied beitreten.
    inv1 = team_service.invite_member(db, team=team_a, user=founder, new_user_id=member.id)
    team_service.accept_invitation(db, user=member, team_id=team_a.id)
    inv2 = team_service.invite_member(db, team=team_b, user=founder, new_user_id=member.id)
    team_service.accept_invitation(db, user=member, team_id=team_b.id)
    assert inv1.id > 0 and inv2.id > 0

    # Admin-Rolle: schon die Einladung braucht teams.create und einen freien Platz.
    admin_role = (
        db.query(TeamRole)
        .filter(TeamRole.team_id == team_a.id, TeamRole.is_admin.is_(True))
        .one()
    )
    newbie, _ = _make_user(db, perms=())
    with pytest.raises(HTTPException) as inv_exc:
        team_service.invite_member(
            db, team=team_a, user=founder, new_user_id=newbie.id, team_role_id=admin_role.id
        )
    assert inv_exc.value.status_code == 403

    # Direkte (alte) Einladung umgeht invite_member -> accept_invitation prüft.
    legacy = TeamInvitation(
        team_id=team_a.id,
        user_id=newbie.id,
        invited_by=founder.id,
        team_role_id=admin_role.id,
    )
    db.add(legacy)
    db.commit()
    with pytest.raises(HTTPException) as acc_exc:
        team_service.accept_invitation(db, user=newbie, team_id=team_a.id)
    assert acc_exc.value.status_code == 403

    # Bestehendes Mitglied mit teams.create, aber ohne freien Platz (Free 0) -> 409.
    grant_role = _make_role(db, ("teams.create",))
    role_service.set_user_roles(db, member, [grant_role.id])
    db.commit()
    db.refresh(member)
    free.max_teams_owned = 0
    db.commit()
    with pytest.raises(HTTPException) as role_exc:
        team_service.set_member_roles(
            db, team=team_a, user=founder, member_user_id=member.id, role_ids=[admin_role.id]
        )
    assert role_exc.value.status_code == 409

    # Mit freiem Platz klappt die Admin-Vergabe; die Grenze zählt geleitete Teams.
    free.max_teams_owned = 1
    db.commit()
    team_service.set_member_roles(
        db, team=team_a, user=founder, member_user_id=member.id, role_ids=[admin_role.id]
    )
    # Mitglied leitet jetzt team_a (1/1) -> zweites Team leiten scheitert.
    admin_role_b = (
        db.query(TeamRole)
        .filter(TeamRole.team_id == team_b.id, TeamRole.is_admin.is_(True))
        .one()
    )
    with pytest.raises(HTTPException) as second_exc:
        team_service.set_member_roles(
            db, team=team_b, user=founder, member_user_id=member.id, role_ids=[admin_role_b.id]
        )
    assert second_exc.value.status_code == 409

    # Rollen-Upgrade einer Team-Rolle auf Admin prüft ebenfalls alle Träger.
    custom = TeamRole(team_id=team_b.id, name="Lead", is_admin=False)
    db.add(custom)
    db.commit()
    db.refresh(custom)
    team_service.set_member_roles(
        db, team=team_b, user=founder, member_user_id=member.id, role_ids=[custom.id]
    )
    with pytest.raises(HTTPException) as up_exc:
        team_service.update_team_role(
            db, team=team_b, user=founder, role_id=custom.id, name="Lead", is_admin=True
        )
    assert up_exc.value.status_code == 409
