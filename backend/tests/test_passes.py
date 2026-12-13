"""Umfassende Positiv-, Grenzfall- und Negativtests fuer das Pass-System (Stufe 3a)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import threading
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from schemas.passes import PassQuestWrite

from models import (
    AuditLog,
    PanelSetting,
    Pass,
    PassOrder,
    PassQuest,
    PassTier,
    PassUserProgress,
    Role,
    RoleAiProjectQuota,
    RolePermission,
    RoleVaultQuota,
    ShopCoupon,
    ShopOrder,
    User,
    UserAchievement,
    UserPassReward,
)
from services import (
    ai_project_quota_service,
    pass_service,
    role_service,
    shop_coupon_service,
    shop_order_service,
    stripe_settings_service,
    vault_blob_service,
)
from services.achievement_service import AchievementService, berechne_konto_level
from services.auth_service import AuthService
from services.panel_settings_service import PanelSettingsService
from services.social_service import SocialService
from services.sync_event_service import SyncEventService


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
    perms: list[str] | tuple[str, ...] = ("passes.use",),
    social_privacy: str = "public",
) -> tuple[User, str]:
    uname = f"passu_{uuid4().hex[:6]}"
    pw = "PassTest123!"
    user = AuthService.create_user(db, uname, f"{uname}@test.de", pw)
    user.email_verified = True
    user.social_privacy = social_privacy
    if perms:
        role = Role(name=f"r-{uuid4().hex[:6]}", is_system=False)
        db.add(role)
        db.flush()
        for key in perms:
            db.add(RolePermission(role_id=role.id, permission_key=key))
        db.flush()
        role_service.set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user, pw


def _create_sample_pass(
    db: Session,
    actor: User,
    *,
    status: str = "active",
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    paid_price_cents: int = 999,
    level_price_cents: int = 199,
    max_level: int = 10,
    xp_per_level: int = 100,
    daily_checkin_xp: int = 50,
    streak_bonus_xp: int = 100,
) -> Pass:
    p = Pass(
        slug=f"season-{uuid4().hex[:8]}",
        title="Season 1 Pass",
        season_name="Season 1",
        chapter_name="Kapitel 1",
        token_name="Stern-Token",
        status=status,
        starts_at=starts_at,
        ends_at=ends_at,
        paid_price_cents=paid_price_cents,
        level_price_cents=level_price_cents,
        currency="EUR",
        max_level=max_level,
        xp_per_level=xp_per_level,
        daily_checkin_xp=daily_checkin_xp,
        streak_bonus_xp=streak_bonus_xp,
        created_by=actor.id,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


@pytest.fixture(autouse=True)
def _reset_pass_settings(db: Session):
    PanelSettingsService.invalidate_cache()
    yield
    db.query(PanelSetting).filter(
        PanelSetting.key.in_(
            [
                "passes_enabled",
                "brand_name",
                "docs_enabled",
                "vault_enabled",
                "social_enabled",
                "shop_enabled",
            ]
        )
    ).delete(synchronize_session=False)
    db.commit()
    PanelSettingsService.invalidate_cache()
    SyncEventService.clear_all_for_testing()


# ── 1. Modul-Schalter, Whitelabel & RBAC ─────────────────────────────────────


def test_settings_whitelabel_and_module_isolation(
    client: TestClient,
    db: Session,
    owner_user: User,
    owner_cookies: dict,
    csrf_token: str,
):
    pub = client.get("/api/settings/public").json()
    assert pub["passes_enabled"] is True
    assert pub["default_pass_name"] == "Maunting Pass"
    assert pub["branding"]["default_pass_name"] == "Maunting Pass"

    # Whitelabel setzt <Name> Pass
    res = client.patch(
        "/api/settings",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={"brand_name": "CloudForge"},
    )
    assert res.status_code == 200
    pub2 = client.get("/api/settings/public").json()
    assert pub2["default_pass_name"] == "CloudForge Pass"
    priv2 = client.get("/api/settings", cookies=owner_cookies).json()
    assert priv2["default_pass_name"] == "CloudForge Pass"

    # Leerer Markenname -> Maunting Pass
    client.patch(
        "/api/settings",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={"brand_name": ""},
    )
    assert client.get("/api/settings/public").json()["default_pass_name"] == "Maunting Pass"

    # Pass anlegen und dann Modul deaktivieren
    p = _create_sample_pass(db, owner_user)
    t = PassTier(
        pass_id=p.id,
        level=1,
        track="free",
        reward_type="badge",
        reward_label="Test-Badge",
    )
    db.add(t)
    db.commit()

    off = client.patch(
        "/api/settings",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={"passes_enabled": False},
    )
    assert off.status_code == 200
    assert client.get("/api/settings/public").json()["passes_enabled"] is False

    # Alle /api/passes/* Routen liefern 404 bei deaktiviertem Modul
    hdrs = {"X-CSRF-Token": csrf_token}
    assert client.get("/api/passes", cookies=owner_cookies).status_code == 404
    assert client.get("/api/passes/collection", cookies=owner_cookies).status_code == 404
    assert client.post(f"/api/passes/{p.id}/checkin", cookies=owner_cookies, headers=hdrs).status_code == 404
    assert client.post(f"/api/passes/{p.id}/claims/{t.id}", cookies=owner_cookies, headers=hdrs).status_code == 404
    assert client.post(f"/api/passes/{p.id}/claim-all", cookies=owner_cookies, headers=hdrs).status_code == 404
    assert (
        client.post(
            f"/api/passes/{p.id}/checkout",
            cookies=owner_cookies,
            headers=hdrs,
            json={"kind": "paid_pass", "use_demo": True},
        ).status_code
        == 404
    )
    assert client.get("/api/passes/admin/passes", cookies=owner_cookies).status_code == 404

    # Andere Bereiche bleiben ungestoert (Social, Shop, Quoten)
    prof = SocialService.get_profile(db, owner_user.id, owner_user)
    assert prof["pass_summary"] is None
    assert client.get("/api/shop/promos").status_code == 200
    assert pass_service.record_quest_event(db, owner_user.id, "ai_chat") == 0


def test_pass_rbac_and_auth_guards(client: TestClient, db: Session, owner_user: User):
    assert client.get("/api/passes").status_code == 401
    assert client.get("/api/passes/collection").status_code == 401
    assert client.get("/api/passes/admin/passes").status_code == 401

    no_perm_user, pw = _make_user(db, perms=())
    cookies, csrf = _login(client, no_perm_user.username, pw)
    assert client.get("/api/passes", cookies=cookies).status_code == 403
    assert client.get("/api/passes/collection", cookies=cookies).status_code == 403

    pass_user, pw2 = _make_user(db, perms=("passes.use",))
    u_cookies, u_csrf = _login(client, pass_user.username, pw2)
    assert client.get("/api/passes", cookies=u_cookies).status_code == 200
    # Ohne passes.manage -> 403 auf Admin-Endpunkte
    assert client.get("/api/passes/admin/passes", cookies=u_cookies).status_code == 403
    assert (
        client.post(
            "/api/passes/admin/passes",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
            json={"slug": "x1", "title": "X", "season_name": "S1"},
        ).status_code
        == 403
    )
    # CSRF Pflicht
    assert client.post("/api/passes/1/checkin", cookies=u_cookies).status_code == 403


# ── 2. Konto-Level & Profil-Integration ──────────────────────────────────────


def test_berechne_konto_level_grenzfaelle():
    assert berechne_konto_level(-10) == {
        "account_level": 1,
        "earned_points": 0,
        "current_level_points": 0,
        "next_level_points": 200,
    }
    assert berechne_konto_level(0)["account_level"] == 1
    assert berechne_konto_level(199) == {
        "account_level": 1,
        "earned_points": 199,
        "current_level_points": 199,
        "next_level_points": 200,
    }
    assert berechne_konto_level(200) == {
        "account_level": 2,
        "earned_points": 200,
        "current_level_points": 0,
        "next_level_points": 210,
    }
    assert berechne_konto_level(410) == {
        "account_level": 3,
        "earned_points": 410,
        "current_level_points": 0,
        "next_level_points": 220,
    }
    # 2.400 Errungenschafts-XP ohne aktive Stunden landen realistisch auf Level 10 (nicht 25)
    alt = berechne_konto_level(2400)
    assert alt == {
        "account_level": 10,
        "earned_points": 2400,
        "current_level_points": 240,
        "next_level_points": 290,
    }
    # 1 Woche 24/7 (168h) darf niemals Level 100 erreichen
    eine_woche = berechne_konto_level(2740, active_seconds=168 * 3600)
    assert eine_woche["account_level"] < 55
    # Erst ueber 500 echte aktive Stunden + alle Errungenschaften erreichen Level 100
    langzeit = berechne_konto_level(4140, active_seconds=535 * 3600)
    assert langzeit["account_level"] == 100


def test_social_profile_account_level_and_pass_privacy_fail_closed(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict
):
    target, pw = _make_user(
        db, perms=("passes.use", "messenger.use"), social_privacy="public"
    )
    # Gib dem Nutzer 1 non-security Achievement (25 Pkt) und 1 Security Achievement (20 Pkt)
    db.add(UserAchievement(user_id=target.id, achievement_id="server_architect"))
    db.add(UserAchievement(user_id=target.id, achievement_id="starter_security_first"))
    p = _create_sample_pass(db, owner_user)
    db.add(PassUserProgress(pass_id=p.id, user_id=target.id, xp=1000, level=10))
    db.add(
        UserPassReward(
            user_id=target.id,
            pass_id=p.id,
            season_name=p.season_name,
            pass_title=p.title,
            reward_type="badge",
            reward_label="S1 Pionier",
            reward_value=json.dumps({"badge_key": "s1_pioneer"}),
        )
    )
    db.commit()

    # Fremder sieht keine Security-Punkte im Konto-Level, aber sieht Pass-Summary
    foreign = SocialService.get_profile(db, owner_user.id, target)
    self_prof = SocialService.get_profile(db, target.id, target)
    assert foreign["account_level"] is not None
    assert self_prof["account_level"] is not None
    # starter_security_first (20 Pkt) wird fuer Fremde ausgeblendet
    assert (
        foreign["account_level"]["earned_points"]
        == self_prof["account_level"]["earned_points"] - 20
    )
    assert foreign["pass_summary"] is not None
    assert foreign["pass_summary"]["member_since_season"] == "Season 1"
    assert foreign["pass_summary"]["completed_passes_count"] == 1
    assert foreign["pass_summary"]["active_passes_count"] == 1
    assert foreign["pass_summary"]["earned_rewards_count"] == 1
    assert len(foreign["pass_summary"]["badges"]) == 1

    # Privatsphaere-Schalter ueber API abschalten -> Fremde sehen None, Inhaber sieht weiter
    t_cookies, t_csrf = _login(client, target.username, pw)
    priv_res = client.patch(
        "/api/social/privacy",
        cookies=t_cookies,
        headers={"X-CSRF-Token": t_csrf},
        json={"social_show_achievements": False, "social_show_passes": False},
    )
    assert priv_res.status_code == 200
    assert priv_res.json()["social_show_passes"] is False

    foreign_hidden = client.get(
        f"/api/social/profile/user/{target.id}", cookies=owner_cookies
    ).json()
    assert foreign_hidden["account_level"] is None
    assert foreign_hidden["pass_summary"] is None

    self_still = client.get(
        f"/api/social/profile/user/{target.id}", cookies=t_cookies
    ).json()
    assert self_still["account_level"] is not None
    assert self_still["pass_summary"] is not None


def test_social_profile_activity_xp_respects_privacy(db: Session, owner_user: User):
    from models import UserActivityTime

    target, _ = _make_user(
        db, perms=("passes.use", "messenger.use"), social_privacy="public"
    )
    target.social_show_achievements = True
    target.social_show_activity = False
    db.add(UserAchievement(user_id=target.id, achievement_id="server_architect"))
    db.add(UserActivityTime(user_id=target.id, category="general", seconds=3600))
    db.commit()

    self_prof = SocialService.get_profile(db, target.id, target)
    foreign = SocialService.get_profile(db, owner_user.id, target)
    # Inhaber sieht 1h Aktivitäts-XP (+120 XP), Fremder ohne show_activity nicht
    assert self_prof["account_level"]["earned_points"] - foreign["account_level"]["earned_points"] == 120


# ── 3. Additive Vault- & AI-Quoten ───────────────────────────────────────────


def test_additive_vault_and_ai_quotas(db: Session, owner_user: User):
    user, _ = _make_user(db, perms=("passes.use",))
    role_ids = list(role_service.effective_user_role_ids(db, user))
    assert role_ids
    role = db.get(Role, role_ids[0])
    assert role is not None

    mb = 1024 * 1024
    vault_blob_service.rolle_speicher_setzen(db, role.id, 100 * mb)
    ai_project_quota_service.upsert_role_quota(db, role.id, max_projects=2, max_storage_mb=64)
    db.commit()

    assert vault_blob_service.quote_fuer(db, user) == 100 * mb
    eff_base = ai_project_quota_service.get_effective_user_quota(db, user)
    assert eff_base["max_storage_bytes"] == 64 * mb

    # Pass-Rewards hinzufuegen (aktiv + widerrufen)
    rw_vault = UserPassReward(
        user_id=user.id,
        season_name="S1",
        pass_title="P1",
        reward_type="vault_quota_mb",
        reward_label="+250 MB Tresor",
        reward_value=json.dumps({"amount_mb": 250}),
    )
    rw_ai = UserPassReward(
        user_id=user.id,
        season_name="S1",
        pass_title="P1",
        reward_type="ai_quota_mb",
        reward_label="+128 MB KI",
        reward_value=json.dumps({"amount_mb": 128}),
    )
    rw_revoked = UserPassReward(
        user_id=user.id,
        season_name="S1",
        pass_title="P1",
        reward_type="vault_quota_mb",
        reward_label="Entzogen",
        reward_value=json.dumps({"amount_mb": 999}),
        revoked_at=datetime.now(timezone.utc),
        revoked_reason="abuse",
    )
    db.add_all([rw_vault, rw_ai, rw_revoked])
    db.commit()

    assert vault_blob_service.quote_fuer(db, user) == 350 * mb
    eff_plus = ai_project_quota_service.get_effective_user_quota(db, user)
    assert eff_plus["max_storage_mb"] == 192
    assert eff_plus["max_storage_bytes"] == 192 * mb

    # Unbegrenzte KI-Rolle (0) bleibt 0 (unbegrenzt)
    ai_project_quota_service.upsert_role_quota(db, role.id, max_projects=0, max_storage_mb=0)
    db.commit()
    eff_unlim = ai_project_quota_service.get_effective_user_quota(db, user)
    assert eff_unlim["max_storage_bytes"] == 0
    assert eff_unlim["unlimited_storage"] is True

    # Owner bleibt MAX_QUOTE
    assert vault_blob_service.quote_fuer(db, owner_user) == vault_blob_service.MAX_QUOTE


# ── 4. Check-in, Streak, Level-Cap & Notification ────────────────────────────


def test_checkin_streak_level_cap_and_notifications(
    client: TestClient, db: Session, owner_user: User
):
    user, pw = _make_user(db, perms=("passes.use",))
    cookies, csrf = _login(client, user.username, pw)
    p = _create_sample_pass(
        db,
        owner_user,
        max_level=3,
        xp_per_level=100,
        daily_checkin_xp=60,
        streak_bonus_xp=140,
    )

    _, queue = SyncEventService.subscribe(user_id=user.id)
    res1 = client.post(
        f"/api/passes/{p.id}/checkin",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
    )
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["xp_gained"] == 60
    assert body1["leveled_up"] is False
    assert body1["progress"]["checkin_streak"] == 1

    # Zweiter Check-in am selben Tag -> 409, keine doppelte XP
    res_dup = client.post(
        f"/api/passes/{p.id}/checkin",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
    )
    assert res_dup.status_code == 409

    # Simuliere Tag 6 gestern -> heutiger Check-in ist Tag 7 (Streak-Bonus + Level-Up)
    prog = (
        db.query(PassUserProgress)
        .filter(PassUserProgress.pass_id == p.id, PassUserProgress.user_id == user.id)
        .first()
    )
    prog.checkin_streak = 6
    prog.last_checkin_date = datetime.now(timezone.utc).date() - timedelta(days=1)
    db.commit()

    res7 = client.post(
        f"/api/passes/{p.id}/checkin",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
    )
    assert res7.status_code == 200
    body7 = res7.json()
    assert body7["streak_bonus_applied"] is True
    assert body7["xp_gained"] == 200  # 60 + 140
    assert body7["leveled_up"] is True
    assert body7["progress"]["level"] == 2  # 260 XP // 100

    ev = queue.get_nowait()
    assert ev["type"] == "pass_level_up"
    assert ev["level"] == 2

    # Opt-out: device_notifications = False -> keine SSE-Meldung bei Level-Up
    SyncEventService.clear_all_for_testing()
    _, queue2 = SyncEventService.subscribe(user_id=user.id)
    user.device_notifications = False
    prog.xp = 290
    prog.last_checkin_date = datetime.now(timezone.utc).date() - timedelta(days=2)
    db.commit()

    res_cap = client.post(
        f"/api/passes/{p.id}/checkin",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
    )
    assert res_cap.status_code == 200
    assert res_cap.json()["progress"]["level"] == 3  # Gedeckelt auf max_level=3
    assert queue2.empty()


# ── 5. Gedeckelte Quests & Modul-Filterung ───────────────────────────────────


def test_quests_module_filtering_and_spam_cap(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict, csrf_token: str
):
    user, pw = _make_user(db, perms=("passes.use", "docs.use"))
    cookies, _ = _login(client, user.username, pw)
    p = _create_sample_pass(db, owner_user, xp_per_level=50)

    q_docs = PassQuest(
        pass_id=p.id,
        title="Dokument anlegen",
        quest_type="docs_action",
        required_module="docs",
        xp_reward=30,
        max_completions_per_period=1,
        period="daily",
        active=True,
    )
    q_shop = PassQuest(
        pass_id=p.id,
        title="Shop nutzen",
        quest_type="shop_order",
        required_module="shop",
        xp_reward=40,
        max_completions_per_period=2,
        period="weekly",
        active=True,
    )
    db.add_all([q_docs, q_shop])
    db.commit()

    # shop_enabled ist Default False -> shop-Quest wird ausgeblendet
    ov1 = client.get("/api/passes", cookies=cookies).json()
    q_titles = [q["title"] for q in ov1["passes"][0]["quests"]]
    assert "Dokument anlegen" in q_titles
    assert "Shop nutzen" not in q_titles

    # docs_enabled=False -> docs-Quest ausgeblendet & Event zaehlt nicht
    client.patch(
        "/api/settings",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={"docs_enabled": False},
    )
    assert pass_service.record_quest_event(db, user.id, "docs_action") == 0
    ov2 = client.get("/api/passes", cookies=cookies).json()
    assert ov2["passes"][0]["quests"] == []

    # docs_enabled wieder True -> echte Docs-Aktion zaehlt genau einmal (Anti-Spam)
    client.patch(
        "/api/settings",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={"docs_enabled": True},
    )
    from services.docs_service import DocsService

    DocsService.create_document(db, user, title="Quest Doc 1")
    DocsService.create_document(db, user, title="Quest Doc 2")
    # Zusaetzlicher direkter Aufruf wird vom Deckel abgewiesen
    assert pass_service.record_quest_event(db, user.id, "docs_action") == 0

    prog = (
        db.query(PassUserProgress)
        .filter(PassUserProgress.pass_id == p.id, PassUserProgress.user_id == user.id)
        .first()
    )
    assert prog is not None
    assert prog.xp == 30  # Nicht 60 oder 90!


# ── 6. Claims, Paid-Sperre, Retro-Upgrade, Coupons & Doppel-Claim ───────────


def test_claim_paid_gate_retro_upgrade_coupon_and_double_claim(
    client: TestClient, db: Session, owner_user: User
):
    user, pw = _make_user(db, perms=("passes.use",))
    cookies, csrf = _login(client, user.username, pw)
    p = _create_sample_pass(db, owner_user, max_level=5, xp_per_level=100)

    t1_free = PassTier(
        pass_id=p.id,
        level=1,
        track="free",
        reward_type="coupon",
        reward_label="10% Shop-Rabatt",
        reward_value=json.dumps({"discount_type": "percent", "discount_value": 10}),
    )
    t1_paid = PassTier(
        pass_id=p.id,
        level=1,
        track="paid",
        reward_type="vault_quota_mb",
        reward_label="+200 MB Tresor",
        reward_value=json.dumps({"amount_mb": 200}),
    )
    t2_paid = PassTier(
        pass_id=p.id,
        level=2,
        track="paid",
        reward_type="title",
        reward_label="Ehrentitel",
        reward_value="Veteran",
    )
    t3_free = PassTier(
        pass_id=p.id,
        level=3,
        track="free",
        reward_type="badge",
        reward_label="Stufe 3",
    )
    db.add_all([t1_free, t1_paid, t2_paid, t3_free])
    # Fortschritt auf Level 2 setzen (has_paid=False)
    db.add(PassUserProgress(pass_id=p.id, user_id=user.id, xp=250, level=2, has_paid=False))
    db.commit()

    hdrs = {"X-CSRF-Token": csrf}

    # Stufe 3 noch nicht erreicht -> 403
    assert client.post(f"/api/passes/{p.id}/claims/{t3_free.id}", cookies=cookies, headers=hdrs).status_code == 403

    # Paid-Stufe ohne Paid-Pass -> 403
    assert client.post(f"/api/passes/{p.id}/claims/{t1_paid.id}", cookies=cookies, headers=hdrs).status_code == 403

    # Free-Coupon einloesen -> 200, ShopCoupon erzeugt
    c_res = client.post(f"/api/passes/{p.id}/claims/{t1_free.id}", cookies=cookies, headers=hdrs)
    assert c_res.status_code == 200
    claimed_rw = c_res.json()["claimed"][0]
    assert claimed_rw["coupon_code"] is not None
    coupon, discount = shop_coupon_service.validate_coupon_for_order(
        db, claimed_rw["coupon_code"], kind="plan", plan_id=None, gross_before_coupon_cents=1000
    )
    assert coupon.max_redemptions == 1
    assert discount == 100

    # Doppel-Claim derselben Stufe -> 409
    assert client.post(f"/api/passes/{p.id}/claims/{t1_free.id}", cookies=cookies, headers=hdrs).status_code == 409

    # Rueckwirkendes Paid-Upgrade via Demo-Checkout -> claim-all sammelt t1_paid + t2_paid ein
    buy = client.post(
        f"/api/passes/{p.id}/checkout",
        cookies=cookies,
        headers=hdrs,
        json={"kind": "paid_pass", "use_demo": True},
    )
    assert buy.status_code == 200
    assert buy.json()["pass_order_status"] == "granted"

    all_res = client.post(f"/api/passes/{p.id}/claim-all", cookies=cookies, headers=hdrs)
    assert all_res.status_code == 200
    claimed_ids = {rw["pass_tier_id"] for rw in all_res.json()["claimed"]}
    assert claimed_ids == {t1_paid.id, t2_paid.id}

    # Sammlung spiegelt alles sauber wider
    col = client.get("/api/passes/collection", cookies=cookies).json()
    assert col["total_vault_bonus_mb"] == 200
    assert len(col["rewards"]) == 3


def test_parallel_claim_race_issues_only_one_reward(db: Session, owner_user: User):
    user, _ = _make_user(db, perms=("passes.use",))
    p = _create_sample_pass(db, owner_user, max_level=5, xp_per_level=100)
    tier = PassTier(
        pass_id=p.id,
        level=1,
        track="free",
        reward_type="coupon",
        reward_label="Einmal-Gutschein",
        reward_value=json.dumps({"discount_type": "percent", "discount_value": 15}),
    )
    db.add(tier)
    db.add(PassUserProgress(pass_id=p.id, user_id=user.id, xp=150, level=1))
    db.commit()

    # Auf echten parallelen PostgreSQL-Verbindungen gegen FOR UPDATE + UniqueConstraint pruefen
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    race_engine = create_engine(
        db.get_bind().url,
        connect_args={"options": "-c timezone=UTC"},
    )
    RaceSession = sessionmaker(autocommit=False, autoflush=False, bind=race_engine)

    results: list[str] = []
    barrier = threading.Barrier(2)

    def _worker() -> None:
        with RaceSession() as s:
            u = s.get(User, user.id)
            barrier.wait(timeout=5)
            try:
                pass_service.claim_tier(s, u, p.id, tier.id)
                results.append("ok")
            except pass_service.PassConflictError:
                s.rollback()
                results.append("conflict")

    try:
        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
    finally:
        race_engine.dispose()

    assert sorted(results) == ["conflict", "ok"]
    assert (
        db.query(UserPassReward)
        .filter(UserPassReward.user_id == user.id, UserPassReward.pass_tier_id == tier.id)
        .count()
        == 1
    )


# ── 7. Checkout, Gift, Negativtests, Stripe & Refund-Widerruf ────────────────


def test_checkout_negative_guards_and_gift(
    client: TestClient, db: Session, owner_user: User
):
    giver, pw1 = _make_user(db, perms=("passes.use",))
    receiver, _ = _make_user(db, perms=("passes.use",))
    cookies, csrf = _login(client, giver.username, pw1)
    hdrs = {"X-CSRF-Token": csrf}

    p_draft = _create_sample_pass(db, owner_user, status="draft")
    p_expired = _create_sample_pass(
        db,
        owner_user,
        status="active",
        ends_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    p_active = _create_sample_pass(db, owner_user, status="active", max_level=5, xp_per_level=100)

    # Draft / Abgelaufener Pass abgelehnt
    assert (
        client.post(
            f"/api/passes/{p_draft.id}/checkout",
            cookies=cookies,
            headers=hdrs,
            json={"kind": "paid_pass", "use_demo": True},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/passes/{p_expired.id}/checkout",
            cookies=cookies,
            headers=hdrs,
            json={"kind": "paid_pass", "use_demo": True},
        ).status_code
        == 409
    )

    # Self-Gifting abgelehnt
    assert (
        client.post(
            f"/api/passes/{p_active.id}/checkout",
            cookies=cookies,
            headers=hdrs,
            json={"kind": "gift_pass", "target_user_id": giver.id, "use_demo": True},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/passes/{p_active.id}/checkout",
            cookies=cookies,
            headers=hdrs,
            json={"kind": "gift_pass", "target_username": giver.username, "use_demo": True},
        ).status_code
        == 422
    )

    # Ungueltige Stufenkauf-Anzahl (> max_level) -> 422
    assert (
        client.post(
            f"/api/passes/{p_active.id}/checkout",
            cookies=cookies,
            headers=hdrs,
            json={"kind": "levels", "levels_count": 6, "use_demo": True},
        ).status_code
        == 422
    )

    # Gueltiges Geschenk an Empfaenger + Meldung
    _, rec_q = SyncEventService.subscribe(user_id=receiver.id)
    gift = client.post(
        f"/api/passes/{p_active.id}/checkout",
        cookies=cookies,
        headers=hdrs,
        json={"kind": "gift_pass", "target_username": receiver.username, "use_demo": True},
    )
    assert gift.status_code == 200
    assert gift.json()["pass_order_status"] == "granted"
    ev = rec_q.get_nowait()
    assert ev["type"] == "pass_gift_received"

    # Zweites Geschenk an selben Empfaenger (hat schon Paid) -> 409
    dup_gift = client.post(
        f"/api/passes/{p_active.id}/checkout",
        cookies=cookies,
        headers=hdrs,
        json={"kind": "gift_pass", "target_user_id": receiver.id, "use_demo": True},
    )
    assert dup_gift.status_code == 409

    # Empfaenger kauft selbst nochmal -> 409
    rec_cookies, rec_csrf = _login(client, receiver.username, "PassTest123!")
    dup_self = client.post(
        f"/api/passes/{p_active.id}/checkout",
        cookies=rec_cookies,
        headers={"X-CSRF-Token": rec_csrf},
        json={"kind": "paid_pass", "use_demo": True},
    )
    assert dup_self.status_code == 409


def test_refund_revokes_paid_and_levels_and_unused_coupons(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict, csrf_token: str
):
    user, pw = _make_user(db, perms=("passes.use",))
    cookies, csrf = _login(client, user.username, pw)
    hdrs = {"X-CSRF-Token": csrf}

    p = _create_sample_pass(db, owner_user, max_level=5, xp_per_level=100)
    t1_paid = PassTier(
        pass_id=p.id,
        level=1,
        track="paid",
        reward_type="coupon",
        reward_label="Paid Coupon",
        reward_value=json.dumps({"discount_type": "percent", "discount_value": 20}),
    )
    t2_paid = PassTier(
        pass_id=p.id,
        level=2,
        track="paid",
        reward_type="vault_quota_mb",
        reward_label="+300 MB",
        reward_value=json.dumps({"amount_mb": 300}),
    )
    db.add_all([t1_paid, t2_paid])
    db.commit()

    # Paid Pass kaufen + 2 Levels kaufen
    paid_buy = client.post(
        f"/api/passes/{p.id}/checkout",
        cookies=cookies,
        headers=hdrs,
        json={"kind": "paid_pass", "use_demo": True},
    ).json()
    lvl_buy = client.post(
        f"/api/passes/{p.id}/checkout",
        cookies=cookies,
        headers=hdrs,
        json={"kind": "levels", "levels_count": 2, "use_demo": True},
    ).json()

    claimed = client.post(f"/api/passes/{p.id}/claim-all", cookies=cookies, headers=hdrs).json()["claimed"]
    assert len(claimed) == 2
    coupon_id = next(c["coupon_id"] for c in claimed if c["coupon_id"] is not None)
    assert vault_blob_service.quote_fuer(db, user) == 300 * 1024 * 1024

    # Paid-Order erstatten ueber Shop-Admin-Route
    ref_res = client.post(
        f"/api/shop/orders/{paid_buy['order_id']}/refund",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={"reason": "Kundenstorno Test"},
    )
    assert ref_res.status_code == 200

    db.expire_all()
    prog = (
        db.query(PassUserProgress)
        .filter(PassUserProgress.pass_id == p.id, PassUserProgress.user_id == user.id)
        .one()
    )
    assert prog.has_paid is False
    assert vault_blob_service.quote_fuer(db, user) == 0
    coupon = db.get(ShopCoupon, coupon_id)
    assert coupon.active is False
    rewards = db.query(UserPassReward).filter(UserPassReward.user_id == user.id).all()
    assert all(r.revoked_reason == "refund" and r.revoked_at is not None for r in rewards)

    # Levels-Order erstatten -> Level faellt auf 0 zurueck
    ref_lvl = client.post(
        f"/api/shop/orders/{lvl_buy['order_id']}/refund",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={"reason": "Level-Storno"},
    )
    assert ref_lvl.status_code == 200
    db.expire_all()
    prog_after = (
        db.query(PassUserProgress)
        .filter(PassUserProgress.pass_id == p.id, PassUserProgress.user_id == user.id)
        .one()
    )
    assert prog_after.level == 0
    assert prog_after.xp == 0


def test_stripe_webhook_payment_and_refund_for_pass_order(
    client: TestClient, db: Session, owner_user: User, monkeypatch
):
    user, pw = _make_user(db, perms=("passes.use",))
    cookies, csrf = _login(client, user.username, pw)
    p = _create_sample_pass(db, owner_user)

    monkeypatch.setattr(stripe_settings_service, "resolve_secret_key", lambda: "sk_test_123")
    monkeypatch.setattr(stripe_settings_service, "resolve_webhook_secret", lambda: "whsec_test_123")
    monkeypatch.setattr(stripe_settings_service, "configured", lambda: True)
    monkeypatch.setattr(
        "services.stripe_service.create_checkout_session",
        lambda order, item, **kwargs: ("cs_test_pass_1", "https://checkout.stripe.test/session"),
    )

    co = client.post(
        f"/api/passes/{p.id}/checkout",
        cookies=cookies,
        headers={"X-CSRF-Token": csrf},
        json={"kind": "paid_pass", "use_demo": False},
    )
    assert co.status_code == 200
    data = co.json()
    assert data["status"] == "pending_payment"
    assert data["checkout_url"] == "https://checkout.stripe.test/session"

    def _signed_webhook(event_payload: dict) -> tuple[bytes, str]:
        raw = json.dumps(event_payload).encode("utf-8")
        ts = int(time.time())
        sig = hmac.new(b"whsec_test_123", f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
        return raw, f"t={ts},v1={sig}"

    raw_paid, hdr_paid = _signed_webhook(
        {
            "id": "evt_pass_paid_1",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_pass_1",
                    "payment_status": "paid",
                    "currency": "eur",
                    "amount_total": data["gross_cents"],
                    "payment_intent": "pi_pass_1",
                    "metadata": {"order_id": str(data["order_id"])},
                }
            },
        }
    )
    wh1 = client.post("/api/shop/stripe/webhook", content=raw_paid, headers={"stripe-signature": hdr_paid})
    assert wh1.status_code == 200

    db.expire_all()
    prog = (
        db.query(PassUserProgress)
        .filter(PassUserProgress.pass_id == p.id, PassUserProgress.user_id == user.id)
        .one()
    )
    assert prog.has_paid is True

    raw_ref, hdr_ref = _signed_webhook(
        {
            "id": "evt_pass_ref_1",
            "type": "charge.refunded",
            "data": {
                "object": {
                    "id": "ch_pass_1",
                    "payment_intent": "pi_pass_1",
                    "refunded": True,
                    "amount": data["gross_cents"],
                    "amount_refunded": data["gross_cents"],
                }
            },
        }
    )
    wh2 = client.post("/api/shop/stripe/webhook", content=raw_ref, headers={"stripe-signature": hdr_ref})
    assert wh2.status_code == 200
    db.expire_all()
    db.refresh(prog)
    assert prog.has_paid is False


# ── 8. Admin CRUD, Season-Meldung & Belohnungs-Entzug + Audit ────────────────


def test_admin_crud_season_notification_and_reward_revoke_with_audit(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict, csrf_token: str
):
    user, pw = _make_user(db, perms=("passes.use",))
    u_cookies, u_csrf = _login(client, user.username, pw)
    hdrs = {"X-CSRF-Token": csrf_token}

    # Draft anlegen
    created = client.post(
        "/api/passes/admin/passes",
        cookies=owner_cookies,
        headers=hdrs,
        json={
            "slug": f"winter-{uuid4().hex[:6]}",
            "title": "Winter Pass",
            "season_name": "Winter 2026",
            "status": "draft",
            "max_level": 10,
            "xp_per_level": 50,
            "daily_checkin_xp": 50,
        },
    )
    assert created.status_code == 201
    pass_id = created.json()["id"]

    # Draft ist fuer normale Nutzer unsichtbar
    assert all(p["id"] != pass_id for p in client.get("/api/passes", cookies=u_cookies).json()["passes"])

    # Stufe anlegen
    tier_res = client.post(
        f"/api/passes/admin/passes/{pass_id}/tiers",
        cookies=owner_cookies,
        headers=hdrs,
        json={
            "level": 1,
            "track": "free",
            "reward_type": "coupon",
            "reward_label": "Winter-Coupon",
            "reward_value": {"discount_type": "percent", "discount_value": 10},
        },
    )
    assert tier_res.status_code == 201
    tier_id = tier_res.json()["id"]

    # Auf active schalten -> Benachrichtigung
    _, q = SyncEventService.subscribe(user_id=user.id)
    act = client.patch(
        f"/api/passes/admin/passes/{pass_id}",
        cookies=owner_cookies,
        headers=hdrs,
        json={"status": "active", "notify_users": True},
    )
    assert act.status_code == 200
    ev = q.get_nowait()
    assert ev["type"] == "pass_season_started"

    # Nutzer checkt ein & loest Coupon ein
    assert (
        client.post(
            f"/api/passes/{pass_id}/checkin",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
        ).status_code
        == 200
    )
    claim = client.post(
        f"/api/passes/{pass_id}/claims/{tier_id}",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
    ).json()
    rw_id = claim["claimed"][0]["id"]
    coupon_id = claim["claimed"][0]["coupon_id"]

    # Entzug ohne Grund -> 422
    assert (
        client.post(
            f"/api/passes/admin/rewards/{rw_id}/revoke",
            cookies=owner_cookies,
            headers=hdrs,
            json={"reason": "   "},
        ).status_code
        == 422
    )

    # Entzug mit Grund -> 200 + AuditLog + Coupon deaktiviert
    rev = client.post(
        f"/api/passes/admin/rewards/{rw_id}/revoke",
        cookies=owner_cookies,
        headers=hdrs,
        json={"reason": "Missbrauch gemeldet"},
    )
    assert rev.status_code == 200
    assert rev.json()["status"] == "revoked"
    assert rev.json()["revoked_reason"] == "Missbrauch gemeldet"

    coupon = db.get(ShopCoupon, coupon_id)
    assert coupon.active is False

    audit = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "passes.reward.revoked",
            AuditLog.target_id == str(rw_id),
        )
        .first()
    )
    assert audit is not None
    assert "Missbrauch gemeldet" in (audit.details or "")

    # Zweiter Entzug -> 409, erneutes Einloesen -> 409
    assert (
        client.post(
            f"/api/passes/admin/rewards/{rw_id}/revoke",
            cookies=owner_cookies,
            headers=hdrs,
            json={"reason": "Nochmal"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/passes/{pass_id}/claims/{tier_id}",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
        ).status_code
        == 409
    )


def test_checkout_rejects_untrusted_redirect_url(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict, csrf_token: str
) -> None:
    p = _create_sample_pass(db, owner_user, status="active")
    before_orders = db.query(PassOrder).count()

    resp = client.post(
        f"/api/passes/{p.id}/checkout",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={
            "kind": "paid_pass",
            "use_demo": False,
            "return_url": "https://evil.invalid/steal",
        },
    )
    assert resp.status_code == 422
    assert db.query(PassOrder).count() == before_orders


def test_admin_username_search_grant_rewards_and_payment_mode(
    client: TestClient,
    db: Session,
    owner_user: User,
    owner_cookies: dict,
    csrf_token: str,
    monkeypatch,
) -> None:
    from config import settings
    from services import stripe_settings_service

    user, pw = _make_user(db, perms=("passes.use",))
    u_cookies, _ = _login(client, user.username, pw)
    hdrs = {"X-CSRF-Token": csrf_token}
    p = _create_sample_pass(db, owner_user, status="active")

    # payment_mode spiegelt Stripe/Debug-Zustand
    monkeypatch.setattr(stripe_settings_service, "configured", lambda: False)
    monkeypatch.setattr(settings, "debug", True)
    ov_demo = client.get("/api/passes", cookies=u_cookies)
    assert ov_demo.status_code == 200
    assert ov_demo.json()["payment_mode"] == "demo"

    monkeypatch.setattr(settings, "debug", False)
    ov_unconf = client.get("/api/passes", cookies=u_cookies)
    assert ov_unconf.json()["payment_mode"] == "unconfigured"

    monkeypatch.setattr(stripe_settings_service, "configured", lambda: True)
    ov_stripe = client.get("/api/passes", cookies=u_cookies)
    assert ov_stripe.json()["payment_mode"] == "stripe"

    # Admin-User-Suche nach Benutzername & Rewards-Liste (403 fuer normale Nutzer)
    assert (
        client.get("/api/passes/admin/users", cookies=u_cookies).status_code == 403
    )
    assert (
        client.get(
            f"/api/passes/admin/users/{user.id}/rewards", cookies=u_cookies
        ).status_code
        == 403
    )

    found = client.get(
        f"/api/passes/admin/users?q={user.username[:4]}", cookies=owner_cookies
    )
    assert found.status_code == 200
    items = found.json()
    assert any(entry["username"] == user.username for entry in items)
    assert all("email" not in entry for entry in items)

    # Paid-Pass per target_username (case-insensitiv) freischalten
    grant = client.post(
        f"/api/passes/admin/passes/{p.id}/grant",
        cookies=owner_cookies,
        headers=hdrs,
        json={"target_username": user.username.upper()},
    )
    assert grant.status_code == 200
    assert grant.json()["has_paid"] is True
    assert grant.json()["paid_source"] == "admin"

    # Negativtests: leeres Payload -> 422, unbekannter Benutzername -> 404, unbekannte User-Rewards -> 404
    assert (
        client.post(
            f"/api/passes/admin/passes/{p.id}/grant",
            cookies=owner_cookies,
            headers=hdrs,
            json={},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/passes/admin/passes/{p.id}/grant",
            cookies=owner_cookies,
            headers=hdrs,
            json={"target_username": "gibts-nicht-xyz"},
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/api/passes/admin/users/999999/rewards", cookies=owner_cookies
        ).status_code
        == 404
    )

    rw_res = client.get(
        f"/api/passes/admin/users/{user.id}/rewards", cookies=owner_cookies
    )
    assert rw_res.status_code == 200
    assert rw_res.json() == []


def test_pass_checkout_writes_shop_order_item_invoice_coupon_and_blocks_partial_billing(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict, monkeypatch
):
    from models import ShopInvoice, ShopOrderItem, ShopSubscription
    from services import shop_seller_settings_service

    monkeypatch.setattr(
        "services.pass_service.settings.debug",
        True,
        raising=False,
    )
    monkeypatch.setattr(
        "services.stripe_settings_service.configured",
        lambda: False,
    )
    shop_seller_settings_service.update(
        {
            "name": "MauntingStudios GmbH",
            "street": "Testweg 1",
            "postal_code": "10115",
            "city": "Berlin",
            "country": "DE",
            "email": "billing@example.test",
            "phone": "+493012345",
            "vat_id": "DE123456789",
            "tax_number": "30/123/12345",
            "iban": "DE89370400440532013000",
            "bic": "COBADEFFXXX",
            "small_business": False,
            "invoice_prefix": "RE",
            "payment_terms_days": 14,
        }
    )

    p = _create_sample_pass(db, owner_user)
    user, pw = _make_user(db, perms=("passes.use", "shop.read"))
    u_cookies, u_csrf = _login(client, user.username, pw)

    # Shop-Gutscheine anlegen: 1 gueltig (all, 20%), 1 nur fuer Server-Tarife (plans)
    c_all = ShopCoupon(
        code="PASS20",
        name="Pass 20%",
        discount_type="percent",
        discount_value=20,
        scope="all",
        active=True,
    )
    c_plan = ShopCoupon(
        code="ONLYPLAN",
        name="Nur Server",
        discount_type="percent",
        discount_value=50,
        scope="plans",
        active=True,
    )
    db.add_all([c_all, c_plan])
    db.commit()

    # Negativtests: unvollstaendige Rechnungsadresse (422), falsches Land (422), Plan-Gutschein (422)
    partial_res = client.post(
        f"/api/passes/{p.id}/checkout",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={"kind": "paid_pass", "use_demo": True, "buyer_name": "Max Mustermann"},
    )
    assert partial_res.status_code == 422

    bad_country = client.post(
        f"/api/passes/{p.id}/checkout",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={
            "kind": "paid_pass",
            "use_demo": True,
            "buyer_name": "Max Mustermann",
            "buyer_street": "Musterstr. 5",
            "buyer_postal_code": "10115",
            "buyer_city": "Berlin",
            "buyer_country": "DEU",
            "buyer_email": "max@example.test",
        },
    )
    assert bad_country.status_code == 422

    wrong_scope = client.post(
        f"/api/passes/{p.id}/checkout",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={"kind": "paid_pass", "use_demo": True, "coupon_code": "ONLYPLAN"},
    )
    assert wrong_scope.status_code == 422

    # Positivtest: Checkout mit PASS20 + vollstaendiger Rechnungsanschrift
    ok_res = client.post(
        f"/api/passes/{p.id}/checkout",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={
            "kind": "paid_pass",
            "use_demo": True,
            "coupon_code": "pass20",
            "buyer_name": "Max Mustermann",
            "buyer_street": "Musterstr. 5",
            "buyer_postal_code": "10115",
            "buyer_city": "Berlin",
            "buyer_country": "de",
            "buyer_email": "max@example.test",
        },
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["gross_cents"] == 799  # 20% auf 999 Cent (round -> 200 Cent Rabatt)

    order_id = body["order_id"]
    item = db.query(ShopOrderItem).filter_by(order_id=order_id).one()
    assert item.kind == "pass"
    assert item.game_type == "paesse"
    assert item.gross_cents == 799
    # Pass-Bestellung darf niemals Server-Abos erzeugen
    assert db.query(ShopSubscription).filter_by(order_id=order_id).count() == 0

    # Rechnung wurde automatisch generiert & im Shop abrufbar
    invoice = db.query(ShopInvoice).filter_by(order_id=order_id).one()
    assert invoice.gross_cents == 799
    assert invoice.buyer_country == "DE"
    orders_res = client.get("/api/shop/orders", cookies=u_cookies)
    assert orders_res.status_code == 200
    shop_order = next(o for o in orders_res.json() if o["id"] == order_id)
    assert len(shop_order["items"]) == 1
    assert shop_order["items"][0]["kind"] == "pass"

    # Gutschein wurde gezaehlt
    db.refresh(c_all)
    assert c_all.redemption_count == 1

    # billing_defaults stehen ab sofort in GET /api/passes bereit
    ov_res = client.get("/api/passes", cookies=u_cookies)
    assert ov_res.status_code == 200
    assert ov_res.json()["billing_defaults"]["buyer_name"] == "Max Mustermann"
    assert ov_res.json()["billing_defaults"]["buyer_country"] == "DE"


def test_quests_v2_steps_ecosystem_hooks_operator_tasks_and_security(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict, csrf_token: str
):
    user, pw = _make_user(db, perms=("passes.use", "notes.use", "calendar.use"))
    u_cookies, u_csrf = _login(client, user.username, pw)
    p = _create_sample_pass(
        db,
        owner_user,
        max_level=10,
        xp_per_level=100,
        daily_checkin_xp=20,
    )

    # 1. Admin erstellt mehrstufige Notiz-Aufgabe (target_count=3) + Check-in-Aufgabe + Kalender-Aufgabe
    q_checkin = pass_service.create_quest_admin(
        db,
        owner_user,
        p.id,
        PassQuestWrite(
            title="Check-in holen",
            description="Jeden Tag im Pass einchecken.",
            quest_type="daily_checkin",
            xp_reward=30,
            period="daily",
        ),
    )
    assert q_checkin["required_module"] is None

    q_notes = pass_service.create_quest_admin(
        db,
        owner_user,
        p.id,
        PassQuestWrite(
            title="Notizen sammeln",
            description="Erstelle 3 Notizen.",
            quest_type="notes_action",
            xp_reward=60,
            target_count=3,
            max_completions_per_period=1,
            period="daily",
        ),
    )
    assert q_notes["required_module"] == "notes"
    assert q_notes["route_hint"] == "/notizen"

    # Unsichere Links fuer link_visit werden abgelehnt
    for bad_url in ("http://example.org", "javascript:alert(1)", "not-a-url"):
        bad_res = client.post(
            f"/api/passes/admin/passes/{p.id}/quests",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={
                "title": "Unsicherer Link",
                "quest_type": "link_visit",
                "xp_reward": 25,
                "period": "season",
                "action_url": bad_url,
            },
        )
        assert bad_res.status_code == 422

    # Gültige link_visit, secret_code und manual Aufgaben über API anlegen
    link_res = client.post(
        f"/api/passes/admin/passes/{p.id}/quests",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={
            "title": "Discord besuchen",
            "quest_type": "link_visit",
            "xp_reward": 40,
            "period": "season",
            "action_url": "https://discord.example.org/server",
            "action_label": "Discord öffnen",
        },
    )
    assert link_res.status_code == 201
    q_link = link_res.json()

    secret_res = client.post(
        f"/api/passes/admin/passes/{p.id}/quests",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={
            "title": "Stream-Codewort",
            "quest_type": "secret_code",
            "xp_reward": 80,
            "period": "season",
            "secret_code": "WinterPass2027",
        },
    )
    assert secret_res.status_code == 201
    q_secret = secret_res.json()
    assert q_secret["has_secret_code"] is True
    assert "WinterPass2027" not in json.dumps(q_secret)

    manual_res = client.post(
        f"/api/passes/admin/passes/{p.id}/quests",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={
            "title": "Community-Turnier",
            "quest_type": "manual",
            "xp_reward": 90,
            "period": "season",
        },
    )
    assert manual_res.status_code == 201
    q_manual = manual_res.json()

    # Geheimcode darf auch in GET-Antworten niemals leaken
    ov_raw = json.dumps(client.get("/api/passes", cookies=u_cookies).json())
    admin_raw = json.dumps(client.get("/api/passes/admin/passes", cookies=owner_cookies).json())
    assert "WinterPass2027" not in ov_raw
    assert "WinterPass2027" not in admin_raw
    assert "code_hash" not in ov_raw
    assert "code_hash" not in admin_raw

    # 2. daily_checkin löst daily_checkin-Quest automatisch aus (+20 Check-in + 30 Quest = 50 XP)
    checkin_res = client.post(
        f"/api/passes/{p.id}/checkin",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
    )
    assert checkin_res.status_code == 200
    assert checkin_res.json()["progress"]["xp"] == 50

    # 3. Mehrschritt-Fortschritt (target_count=3) ueber notes_action: 1/3 -> 2/3 -> 3/3 (+60 XP)
    assert pass_service.record_quest_event(db, user.id, "notes_action") == 1
    db.commit()
    ov_step1 = client.get("/api/passes", cookies=u_cookies).json()["passes"][0]
    notes_q1 = next(q for q in ov_step1["quests"] if q["id"] == q_notes["id"])
    assert notes_q1["current_progress"] == 1
    assert notes_q1["completion_count"] == 0
    assert ov_step1["progress"]["xp"] == 50

    assert pass_service.record_quest_event(db, user.id, "notes_action") == 1
    assert pass_service.record_quest_event(db, user.id, "notes_action") == 1
    db.commit()
    ov_step3 = client.get("/api/passes", cookies=u_cookies).json()["passes"][0]
    notes_q3 = next(q for q in ov_step3["quests"] if q["id"] == q_notes["id"])
    assert notes_q3["current_progress"] == 0
    assert notes_q3["completion_count"] == 1
    assert notes_q3["completed"] is True
    assert ov_step3["progress"]["xp"] == 110  # 50 + 60

    # Modul-Deaktivierung für notes blendet Notiz-Aufgabe sauber aus
    client.patch(
        "/api/settings",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={"notes_enabled": False},
    )
    try:
        ov_no_notes = client.get("/api/passes", cookies=u_cookies).json()["passes"][0]
        assert not any(q["id"] == q_notes["id"] for q in ov_no_notes["quests"])
    finally:
        client.patch(
            "/api/settings",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf_token},
            json={"notes_enabled": True},
        )

    # 4. Spieler dürfen automatische oder manuelle Quests NICHT selbst über /complete abhaken
    for blocked_id in (q_notes["id"], q_manual["id"]):
        self_claim_err = client.post(
            f"/api/passes/{p.id}/quests/{blocked_id}/complete",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
            json={},
        )
        assert self_claim_err.status_code == 403

    # 5. link_visit einlösen (+40 XP) & doppeltes Einlösen blockieren (409)
    l_ok = client.post(
        f"/api/passes/{p.id}/quests/{q_link['id']}/complete",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={},
    )
    assert l_ok.status_code == 200
    assert l_ok.json()["xp_gained"] == 40
    assert l_ok.json()["quest"]["completed"] is True

    l_dup = client.post(
        f"/api/passes/{p.id}/quests/{q_link['id']}/complete",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={},
    )
    assert l_dup.status_code == 409

    # 6. secret_code: falscher Code -> 422, 5 Fehlversuche -> 429, richtiger Code (case-insensitiv) -> 200 (+80 XP)
    for _ in range(5):
        wrong = client.post(
            f"/api/passes/{p.id}/quests/{q_secret['id']}/complete",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
            json={"code": "falsch"},
        )
        assert wrong.status_code == 422
    rate_limited = client.post(
        f"/api/passes/{p.id}/quests/{q_secret['id']}/complete",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={"code": "winterpass2027"},
    )
    assert rate_limited.status_code == 429

    # Rate-Limit-Cache zurücksetzen und richtiges Codewort testen
    pass_service._clear_quest_code_failures(user.id, q_secret["id"])
    sec_ok = client.post(
        f"/api/passes/{p.id}/quests/{q_secret['id']}/complete",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        json={"code": "winterpass2027"},
    )
    assert sec_ok.status_code == 200
    assert sec_ok.json()["xp_gained"] == 80

    # 7. Admin hakt manuelle Aufgabe per Benutzername für Spieler ab (+90 XP -> 320 XP total)
    grant_res = client.post(
        f"/api/passes/admin/quests/{q_manual['id']}/grant",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
        json={"target_username": user.username},
    )
    assert grant_res.status_code == 200
    assert grant_res.json()["xp_gained"] == 90
    assert grant_res.json()["progress"]["xp"] == 320  # 50 + 60 + 40 + 80 + 90
    assert grant_res.json()["quest"]["completed"] is True
