"""Tests fuer Code-Pools, atomare Vergabe, SSRF-geschuetzte Pass-Webhooks und HMAC-Zustellung."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from models import (
    AuditLog,
    Pass,
    PassCodeEntry,
    PassCodePool,
    PassQuest,
    PassTier,
    PassUserProgress,
    PassWebhookDelivery,
    PassWebhookEndpoint,
    Role,
    RolePermission,
    ShopOrder,
    ShopOrderItem,
    PassOrder,
    User,
    UserPassReward,
)
from models.hoster import hash_token
from services import pass_code_pool_service, pass_service, pass_webhook_service, role_service
from services._pass_errors import PassConflictError
from services.auth_service import AuthService
from services.hoster_webhook_service import sign_payload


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
    perms: tuple[str, ...] = ("passes.use",),
) -> tuple[User, str]:
    uname = f"cpw_{uuid4().hex[:6]}"
    pw = "PassTest123!"
    user = AuthService.create_user(db, uname, f"{uname}@test.de", pw)
    user.email_verified = True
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


def _create_pass(db: Session, actor_id: int, *, max_level: int = 5) -> Pass:
    p = Pass(
        slug=f"pool-pass-{uuid4().hex[:8]}",
        title="Code-Pool Season",
        season_name="Season X",
        chapter_name="Kapitel 1",
        token_name="Token",
        status="active",
        paid_price_cents=999,
        level_price_cents=199,
        currency="EUR",
        max_level=max_level,
        xp_per_level=100,
        daily_checkin_xp=100,
        streak_bonus_xp=50,
        is_featured=True,
        created_by=actor_id,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def test_code_pool_rbac_bulk_import_claim_security_and_revoke(
    client: TestClient,
    db: Session,
    owner_user: User,
    owner_cookies: dict,
    csrf_token: str,
) -> None:
    user1, pw1 = _make_user(db, perms=("passes.use",))
    user2, pw2 = _make_user(db, perms=("passes.use",))
    u1_cookies, u1_csrf = _login(client, user1.username, pw1)
    u2_cookies, u2_csrf = _login(client, user2.username, pw2)
    admin_hdrs = {"X-CSRF-Token": csrf_token}

    # Nicht-Admin wird ueberall mit 403 abgewiesen.
    assert (
        client.get("/api/passes/admin/code-pools", cookies=u1_cookies).status_code == 403
    )
    assert (
        client.post(
            "/api/passes/admin/code-pools",
            json={"name": "Nope"},
            cookies=u1_cookies,
            headers={"X-CSRF-Token": u1_csrf},
        ).status_code
        == 403
    )

    # Admin legt Pool an.
    res = client.post(
        "/api/passes/admin/code-pools",
        json={
            "name": "Steam Keys Herbst",
            "description": "Promo-Keys",
            "code_format_hint": "STEAM-XXXX-YYYY",
        },
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert res.status_code == 201, res.text
    pool = res.json()
    pool_id = pool["id"]
    assert pool["total_codes"] == 0

    # Pool umbenennen.
    upd = client.patch(
        f"/api/passes/admin/code-pools/{pool_id}",
        json={"name": "Steam Keys Winter"},
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert upd.status_code == 200
    assert upd.json()["name"] == "Steam Keys Winter"

    # Bulk-Import: Zeilenumbrueche, Kommas, Leerzeilen, Trimmen, Duplikate & ungueltig.
    too_long = "X" * 300
    imp1 = client.post(
        f"/api/passes/admin/code-pools/{pool_id}/codes",
        json={"codes": f"  KEY-ALPHA-0001 \n\n , KEY-BETA-0002 , KEY-ALPHA-0001\n{too_long}\n"},
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert imp1.status_code == 200, imp1.text
    assert imp1.json() == {
        "added": 2,
        "duplicates_skipped": 1,
        "invalid_skipped": 1,
        "total_codes": 2,
        "available_codes": 2,
    }

    # Zweiter Import gegen bestehenden DB-Bestand dedupliziert.
    imp2 = client.post(
        f"/api/passes/admin/code-pools/{pool_id}/codes",
        json={"codes": "KEY-BETA-0002, KEY-GAMMA-0003"},
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert imp2.status_code == 200
    assert imp2.json() == {
        "added": 1,
        "duplicates_skipped": 1,
        "invalid_skipped": 0,
        "total_codes": 3,
        "available_codes": 3,
    }

    # > 5000 Codes werden abgewiesen.
    too_many = "\n".join(f"BULK-{i}" for i in range(5001))
    imp_over = client.post(
        f"/api/passes/admin/code-pools/{pool_id}/codes",
        json={"codes": too_many},
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert imp_over.status_code == 422

    # In DB steht kein Klartext-Code, sondern DIS-Chiffretext + SHA-256 Hash.
    entries = db.query(PassCodeEntry).filter(PassCodeEntry.pool_id == pool_id).all()
    assert len(entries) == 3
    for e in entries:
        assert "KEY-" not in e.code_encrypted
        assert len(e.code_hash) == 64

    # Pass + Stufe mit code_pool anlegen; ungueltige pool_id wird abgewiesen.
    p = _create_pass(db, owner_user.id)
    bad_tier = client.post(
        f"/api/passes/admin/passes/{p.id}/tiers",
        json={
            "level": 1,
            "track": "free",
            "reward_type": "code_pool",
            "reward_label": "Fehlender Pool",
            "reward_value": {"code_pool_id": 999999},
        },
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert bad_tier.status_code == 422

    tier_res = client.post(
        f"/api/passes/admin/passes/{p.id}/tiers",
        json={
            "level": 1,
            "track": "free",
            "reward_type": "code_pool",
            "reward_label": "Gratis-Spielkey",
            "reward_value": {"code_pool_id": pool_id},
        },
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert tier_res.status_code == 201, tier_res.text
    tier_id = tier_res.json()["id"]
    assert tier_res.json()["code_pool_id"] == pool_id

    # Referenzierten Pool loeschen gibt 409.
    del_ref = client.delete(
        f"/api/passes/admin/code-pools/{pool_id}",
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert del_ref.status_code == 409

    # User1 checkt ein (Level 1) und loest die Code-Pool-Stufe ein.
    assert (
        client.post(
            f"/api/passes/{p.id}/checkin",
            cookies=u1_cookies,
            headers={"X-CSRF-Token": u1_csrf},
        ).status_code
        == 200
    )
    claim = client.post(
        f"/api/passes/{p.id}/claims/{tier_id}",
        cookies=u1_cookies,
        headers={"X-CSRF-Token": u1_csrf},
    )
    assert claim.status_code == 200, claim.text
    claimed_rw = claim.json()["claimed"][0]
    code1 = claimed_rw["revealed_code"]
    assert code1 == "KEY-ALPHA-0001"
    assert code1 not in (claimed_rw.get("reward_value") or "")

    # Eigentuemer sieht Code in /collection; fremder User2 nicht.
    col1 = client.get("/api/passes/collection", cookies=u1_cookies).json()
    assert col1["rewards"][0]["revealed_code"] == code1
    col2 = client.get("/api/passes/collection", cookies=u2_cookies).json()
    assert col2["rewards"] == []

    # Admin-GET sieht niemals den Klartext-Code.
    adm_rws = client.get(
        f"/api/passes/admin/users/{user1.id}/rewards", cookies=owner_cookies
    ).json()
    assert adm_rws[0]["revealed_code"] is None
    assert code1 not in json.dumps(adm_rws)

    # Admin-GET code-pools enthaelt niemals Klartext-Codes.
    adm_pools = client.get(
        "/api/passes/admin/code-pools", cookies=owner_cookies
    ).json()
    assert code1 not in json.dumps(adm_pools)
    assert adm_pools[0]["available_codes"] == 2
    assert adm_pools[0]["claimed_codes"] == 1
    assert adm_pools[0]["referenced_tiers_count"] == 1

    # AuditLog darf niemals den Klartext-Code enthalten.
    audits = db.query(AuditLog).order_by(AuditLog.id.desc()).limit(20).all()
    for log_row in audits:
        assert code1 not in (log_row.details or "")

    # Entzug durch Admin gibt Code-Entry NICHT frei.
    rev = client.post(
        f"/api/passes/admin/rewards/{claimed_rw['id']}/revoke",
        json={"reason": "Testentzug"},
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert rev.status_code == 200
    entry1 = (
        db.query(PassCodeEntry)
        .filter(PassCodeEntry.code_hash == hash_token(code1))
        .first()
    )
    assert entry1 is not None
    assert entry1.claimed_by_user_id == user1.id
    assert entry1.claimed_reward_id == claimed_rw["id"]

    # Nach Entzug zeigt Collection keinen Code mehr.
    col1_after = client.get("/api/passes/collection", cookies=u1_cookies).json()
    assert col1_after["rewards"][0]["revealed_code"] is None

    # User2 loest ein -> bekommt KEY-BETA-0002, nicht den entzogenen KEY-ALPHA-0001.
    assert (
        client.post(
            f"/api/passes/{p.id}/checkin",
            cookies=u2_cookies,
            headers={"X-CSRF-Token": u2_csrf},
        ).status_code
        == 200
    )
    claim2 = client.post(
        f"/api/passes/{p.id}/claims/{tier_id}",
        cookies=u2_cookies,
        headers={"X-CSRF-Token": u2_csrf},
    )
    assert claim2.status_code == 200
    assert claim2.json()["claimed"][0]["revealed_code"] == "KEY-BETA-0002"

    # Unreferenzierter Pool kann geloescht werden.
    empty_pool = client.post(
        "/api/passes/admin/code-pools",
        json={"name": "Wegwerf-Pool"},
        cookies=owner_cookies,
        headers=admin_hdrs,
    ).json()
    assert (
        client.delete(
            f"/api/passes/admin/code-pools/{empty_pool['id']}",
            cookies=owner_cookies,
            headers=admin_hdrs,
        ).status_code
        == 204
    )


def test_exhausted_code_pool_returns_409_without_broken_reward(
    client: TestClient,
    db: Session,
    owner_user: User,
    owner_cookies: dict,
    csrf_token: str,
) -> None:
    user, pw = _make_user(db, perms=("passes.use",))
    u_cookies, u_csrf = _login(client, user.username, pw)

    pool = pass_code_pool_service.create_pool(
        db, actor=owner_user, name="Leerer Pool"
    )
    p = _create_pass(db, owner_user.id)
    tier_res = client.post(
        f"/api/passes/admin/passes/{p.id}/tiers",
        json={
            "level": 1,
            "track": "free",
            "reward_type": "code_pool",
            "reward_label": "Code ohne Vorrat",
            "reward_value": {"code_pool_id": pool["id"]},
        },
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token},
    )
    tier_id = tier_res.json()["id"]

    assert (
        client.post(
            f"/api/passes/{p.id}/checkin",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
        ).status_code
        == 200
    )
    claim = client.post(
        f"/api/passes/{p.id}/claims/{tier_id}",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
    )
    assert claim.status_code == 409
    assert (
        db.query(UserPassReward)
        .filter(UserPassReward.user_id == user.id, UserPassReward.pass_tier_id == tier_id)
        .count()
        == 0
    )

    # Nach Auffuellen funktioniert der Claim sauber.
    pass_code_pool_service.bulk_import_codes(
        db, pool_id=pool["id"], raw_text="REFILL-1234-5678"
    )
    claim_ok = client.post(
        f"/api/passes/{p.id}/claims/{tier_id}",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
    )
    assert claim_ok.status_code == 200
    assert claim_ok.json()["claimed"][0]["revealed_code"] == "REFILL-1234-5678"


def test_atomic_code_pool_claim_concurrency_for_update_skip_locked(pg_wegwerf) -> None:
    """Genau ein Code bei zwei gleichzeitigen Claims: ein Gewinner, ein 409, kein Doppelbezug."""
    from database import Base

    db_url = pg_wegwerf("pass-code-pool-race")
    engine = create_engine(db_url)
    Base.metadata.create_all(engine)
    SessionMaker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    try:
        setup_db = SessionMaker()
        try:
            u1 = User(
                username="race1",
                email_hash=hash_token("race1@test.de"),
                password_hash="pw",
                is_owner=False,
                is_active=True,
                email_verified=True,
                two_factor_enabled=False,
                email_notifications=True,
            )
            u2 = User(
                username="race2",
                email_hash=hash_token("race2@test.de"),
                password_hash="pw",
                is_owner=False,
                is_active=True,
                email_verified=True,
                two_factor_enabled=False,
                email_notifications=True,
            )
            setup_db.add_all([u1, u2])
            setup_db.commit()
            setup_db.refresh(u1)
            setup_db.refresh(u2)

            pool = pass_code_pool_service.create_pool(
                setup_db, actor=u1, name="One-Code Race"
            )
            pass_code_pool_service.bulk_import_codes(
                setup_db, pool_id=pool["id"], raw_text="ONLY-ONE-CODE-0001"
            )

            p = Pass(
                slug="race-pass",
                title="Race Pass",
                season_name="S1",
                status="active",
                paid_price_cents=0,
                level_price_cents=100,
                currency="EUR",
                max_level=5,
                xp_per_level=100,
                daily_checkin_xp=100,
                streak_bonus_xp=0,
                is_featured=True,
                created_by=u1.id,
            )
            setup_db.add(p)
            setup_db.flush()
            tier = PassTier(
                pass_id=p.id,
                level=1,
                track="free",
                reward_type="code_pool",
                reward_label="Unique Key",
                reward_value=json.dumps({"code_pool_id": pool["id"]}),
            )
            setup_db.add(tier)
            setup_db.add_all(
                [
                    PassUserProgress(pass_id=p.id, user_id=u1.id, xp=100, level=1),
                    PassUserProgress(pass_id=p.id, user_id=u2.id, xp=100, level=1),
                ]
            )
            setup_db.commit()
            pass_id, tier_id = p.id, tier.id
            u1_id, u2_id = u1.id, u2.id
        finally:
            setup_db.close()

        barrier = threading.Barrier(2)
        outcomes: list[tuple[str, str]] = []
        lock = threading.Lock()

        def worker(uid: int) -> None:
            s = SessionMaker()
            try:
                user_obj = s.query(User).filter(User.id == uid).first()
                assert user_obj is not None
                barrier.wait(timeout=10)
                res = pass_service.claim_tier(s, user_obj, pass_id, tier_id)
                with lock:
                    outcomes.append(("ok", res["claimed"][0]["revealed_code"]))
            except PassConflictError as exc:
                s.rollback()
                with lock:
                    outcomes.append(("conflict", str(exc)))
            finally:
                s.close()

        t1 = threading.Thread(target=worker, args=(u1_id,))
        t2 = threading.Thread(target=worker, args=(u2_id,))
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)

        assert len(outcomes) == 2
        wins = [o for o in outcomes if o[0] == "ok"]
        conflicts = [o for o in outcomes if o[0] == "conflict"]
        assert len(wins) == 1
        assert wins[0][1] == "ONLY-ONE-CODE-0001"
        assert len(conflicts) == 1

        check_db = SessionMaker()
        try:
            assert check_db.query(UserPassReward).count() == 1
        finally:
            check_db.close()
    finally:
        engine.dispose()


def test_pass_webhook_ssrf_hmac_rotation_hooks_and_retry(
    client: TestClient,
    db: Session,
    owner_user: User,
    owner_cookies: dict,
    csrf_token: str,
    monkeypatch,
) -> None:
    admin_hdrs = {"X-CSRF-Token": csrf_token}
    regular, rpw = _make_user(db, perms=("passes.use",))
    rcookies, rcsrf = _login(client, regular.username, rpw)

    assert client.get("/api/passes/admin/webhooks", cookies=rcookies).status_code == 403

    # SSRF-Ziele muessen mit 422 abgewiesen werden.
    bad_urls = [
        "http://webhooks.example.com/hook",
        "https://127.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.1/hook",
        "https://localhost/hook",
        "https://user:pass@webhooks.example.com/hook",
        "file:///etc/passwd",
    ]
    for bad in bad_urls:
        r = client.post(
            "/api/passes/admin/webhooks",
            json={
                "name": "Bad Hook",
                "url": bad,
                "events": ["pass.tier_claimed"],
                "active": True,
            },
            cookies=owner_cookies,
            headers=admin_hdrs,
        )
        assert r.status_code == 422, f"Expected 422 for {bad}, got {r.status_code}"

    # Gueltigen Endpunkt anlegen: Secret genau einmal zurueckgeben.
    created_res = client.post(
        "/api/passes/admin/webhooks",
        json={
            "name": "Discord Bridge",
            "url": "https://hooks.example.com/pass",
            "events": [
                "pass.tier_claimed",
                "pass.level_up",
                "pass.completed",
                "pass.paid_unlocked",
            ],
            "active": True,
        },
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert created_res.status_code == 201, created_res.text
    created = created_res.json()
    ep_id = created["id"]
    secret1 = created["secret"]
    assert secret1.startswith("whsec_")
    assert created["secret_hint"].startswith("...")

    # GET enthaelt niemals Klartext-Secret oder secret_encrypted.
    list_res = client.get("/api/passes/admin/webhooks", cookies=owner_cookies)
    assert list_res.status_code == 200
    assert secret1 not in json.dumps(list_res.json())
    assert "secret" not in list_res.json()[0]

    # Secret-Rotation gibt neues Secret genau einmal zurueck.
    rot_res = client.post(
        f"/api/passes/admin/webhooks/{ep_id}/rotate-secret",
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert rot_res.status_code == 200
    secret2 = rot_res.json()["secret"]
    assert secret2 != secret1
    assert secret2.startswith("whsec_")

    # Pass + Code-Pool-Tier + Quest aufbauen & Events ausloesen.
    pool = pass_code_pool_service.create_pool(
        db, actor=owner_user, name="Webhook Pool"
    )
    pass_code_pool_service.bulk_import_codes(
        db, pool_id=pool["id"], raw_text="SECRET-WEBHOOK-CODE-9999"
    )
    p = _create_pass(db, owner_user.id, max_level=1)
    tier_res = client.post(
        f"/api/passes/admin/passes/{p.id}/tiers",
        json={
            "level": 1,
            "track": "free",
            "reward_type": "code_pool",
            "reward_label": "Secret Key Reward",
            "reward_value": {"code_pool_id": pool["id"]},
        },
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    tier_id = tier_res.json()["id"]

    # Check-in -> level_up + completed (max_level=1)
    assert (
        client.post(
            f"/api/passes/{p.id}/checkin",
            cookies=rcookies,
            headers={"X-CSRF-Token": rcsrf},
        ).status_code
        == 200
    )
    # Claim -> tier_claimed (Payload ohne Klartext-Pool-Code!)
    assert (
        client.post(
            f"/api/passes/{p.id}/claims/{tier_id}",
            cookies=rcookies,
            headers={"X-CSRF-Token": rcsrf},
        ).status_code
        == 200
    )
    # Paid-Unlock via on_order_paid -> pass.paid_unlocked
    shop_order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8]}",
        user_id=regular.id,
        status="paid",
        currency="EUR",
        months=1,
        net_cents=800,
        tax_cents=199,
        gross_cents=999,
    )
    db.add(shop_order)
    db.flush()
    pass_order = PassOrder(
        order_id=shop_order.id,
        pass_id=p.id,
        user_id=regular.id,
        target_user_id=regular.id,
        kind="paid_pass",
        levels_count=0,
        status="pending",
    )
    db.add(pass_order)
    db.flush()
    pass_service.on_order_paid(db, shop_order)
    db.commit()

    deliveries = (
        db.query(PassWebhookDelivery)
        .filter(PassWebhookDelivery.endpoint_id == ep_id)
        .order_by(PassWebhookDelivery.id.asc())
        .all()
    )
    ev_types = [d.event_type for d in deliveries]
    assert "pass.level_up" in ev_types
    assert "pass.completed" in ev_types
    assert "pass.tier_claimed" in ev_types
    assert "pass.paid_unlocked" in ev_types
    for d in deliveries:
        assert "SECRET-WEBHOOK-CODE-9999" not in d.payload
        assert secret2 not in d.payload
        assert hashlib.sha256(d.payload.encode("utf-8")).hexdigest() == d.payload_hash

    # Zustellung mit Retry-Backoff bei 500 -> danach 200 + Signaturpruefung.
    monkeypatch.setattr(
        pass_webhook_service, "_assert_public_webhook_target", lambda url: None
    )
    captured_requests: list[tuple[dict[str, str], bytes]] = []
    status_queue = [500] * len(deliveries) + [200] * len(deliveries) + [200]

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(
            ({k.lower(): v for k, v in request.headers.items()}, request.content)
        )
        code = status_queue.pop(0) if status_queue else 200
        return httpx.Response(code, text="ok")

    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )

    attempted1 = pass_webhook_service.deliver_pending_pass_webhooks(db)
    assert attempted1 == len(deliveries)
    for d in deliveries:
        db.refresh(d)
        assert d.status == "pending"
        assert d.attempt == 1
        assert d.last_http_status == 500
        assert d.next_attempt_at is not None

    # Backoff-Frist abgelaufen simulieren -> naechster Lauf liefert 200 -> delivered.
    now_past = datetime.now(timezone.utc) - timedelta(seconds=1)
    for d in deliveries:
        d.next_attempt_at = now_past
    db.commit()

    attempted2 = pass_webhook_service.deliver_pending_pass_webhooks(db)
    assert attempted2 == len(deliveries)
    for d in deliveries:
        db.refresh(d)
        assert d.status == "delivered"
        assert d.attempt == 2
        assert d.last_http_status == 200
        assert d.delivered_at is not None

    # HMAC-Signatur aller Requests mit secret2 pruefen.
    for hdrs, raw_body in captured_requests:
        ts = hdrs["x-msm-timestamp"]
        sig = hdrs["x-msm-signature"]
        assert hdrs["x-msm-event"] in {
            "pass.level_up",
            "pass.completed",
            "pass.tier_claimed",
            "pass.paid_unlocked",
        }
        assert hdrs["x-msm-delivery-id"]
        assert sig == sign_payload(secret2, ts, raw_body.decode("utf-8"))

    # Test-Webhook-Endpunkt sendet "pass.test" und landet in Deliveries.
    test_res = client.post(
        f"/api/passes/admin/webhooks/{ep_id}/test",
        cookies=owner_cookies,
        headers=admin_hdrs,
    )
    assert test_res.status_code == 200
    assert test_res.json()["event_type"] == "pass.test"
    assert test_res.json()["status"] == "delivered"

    deliv_list = client.get(
        f"/api/passes/admin/webhooks/{ep_id}/deliveries", cookies=owner_cookies
    )
    assert deliv_list.status_code == 200
    assert deliv_list.json()[0]["event_type"] == "pass.test"

    # Best-Effort Fail-Safe: Enqueue-Ausfall bricht Check-in nicht ab.
    def boom(*args, **kwargs):
        raise RuntimeError("webhook store down")

    monkeypatch.setattr(pass_webhook_service, "enqueue_pass_event", boom)
    p2 = _create_pass(db, owner_user.id, max_level=2)
    assert (
        client.post(
            f"/api/passes/{p2.id}/checkin",
            cookies=rcookies,
            headers={"X-CSRF-Token": rcsrf},
        ).status_code
        == 200
    )

    # Endpunkt loeschen.
    assert (
        client.delete(
            f"/api/passes/admin/webhooks/{ep_id}",
            cookies=owner_cookies,
            headers=admin_hdrs,
        ).status_code
        == 204
    )
