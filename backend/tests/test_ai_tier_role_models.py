"""Regressionstests: KI-Modelle fuer Pass-Stufe plus Rolle.

Fall von Maik (15.12.2026): Neues Konto nutzt die Free-Stufe und in der Stufe
steht eine KI-Rolle. Der Chat war sichtbar, aber ohne Modell. Die Stufe
lieferte ``router_only=True`` aus dem Default-Free-Plan, und die Stufenrolle
war dem Kontingentrechner unbekannt. Diese Tests halten den sauberen Weg
fest: Die Stufe entscheidet ueber die Modellrechte (Router-Zwang, alle
Modelle oder eigene Auswahl), auch auf der Free-Stufe. Gibt die Stufe nichts
frei, liefern die Rollen (eigene und Stufenrollen) die Modellrechte; ohne
Freigabe bleibt es fail-closed. Traegt eine Rolle den Router-Zwang, gilt er
also auch dann, wenn noch eine alte Einzelmodell-Auswahl in der Rolle steht.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Role,
    RoleAiLimit,
    RolePermission,
    User,
    UserPassSubscription,
)
from schemas.ai_settings import RoleAiModelAccessItem
from schemas.passes import PassPlanCreateRequest, PassPlanUpdateRequest
from services import (
    ai_limit_service,
    ai_provider_service,
    ai_quota_service,
    ai_router_service,
    pass_entitlement_service,
    pass_service,
    permission_service,
    role_service,
)
from services.auth_service import AuthService
from services.openai_compatible_adapter import StreamChunk
from services.panel_settings_service import PanelSettingsService


@pytest.fixture(autouse=True)
def _passes_aus(db: Session):
    PanelSettingsService.set("passes_enabled", "false", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()
    yield
    PanelSettingsService.set("passes_enabled", "false", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


def _set_passes(db: Session, enabled: bool) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    PanelSettingsService.set(
        "passes_enabled", "true" if enabled else "false", db=db
    )
    db.commit()
    PanelSettingsService.invalidate_cache()


def _provider(db: Session, name: str, default_model: str, enabled_models: list[str]):
    provider = ai_provider_service.create_provider(
        db,
        name=f"{name}-{uuid4().hex[:6]}",
        provider_kind="openrouter",
        default_model=default_model,
        enabled_models=enabled_models,
        allow_all_models=False,
        enabled=True,
        standard_enabled=True,
        requires_api_key=True,
        operator_api_key="sk-or-v1-operator-secret",
    )
    db.commit()
    db.refresh(provider)
    return provider


def _ki_role(
    db: Session,
    *,
    with_ai_limit: bool = False,
    allow_all_models: bool = False,
    router_only: bool = False,
    model_access: list[RoleAiModelAccessItem] | None = None,
) -> Role:
    """Rolle mit KI-Recht. Ohne ``with_ai_limit`` gibt es keine Limit-Zeile."""
    role = Role(name=f"tier-ki-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    db.add(RolePermission(role_id=role.id, permission_key="ai.chat.use"))
    if with_ai_limit:
        db.add(
            RoleAiLimit(
                role_id=role.id,
                allow_all_models=allow_all_models,
                router_only=router_only,
            )
        )
    db.commit()
    if model_access is not None:
        ai_limit_service.set_role_model_access(db, role.id, model_access)
        db.commit()
    db.refresh(role)
    return role


def _free_plan(db: Session) -> PassPlan:
    return (
        db.query(PassPlan)
        .filter(PassPlan.is_default_free.is_(True), PassPlan.active.is_(True))
        .order_by(PassPlan.id.asc())
        .one()
    )


def _neuer_user(db: Session) -> tuple[User, str]:
    uname = f"tier_neu_{uuid4().hex[:6]}"
    pw = "PassTest123!"
    user = AuthService.create_user(db, uname, f"{uname}@test.de", pw)
    user.email_verified = True
    db.commit()
    db.refresh(user)
    return user, pw


def _login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": password, "otp_code": None},
    )
    assert resp.status_code == 200, resp.text
    return dict(resp.cookies)


def _abo(db: Session, user: User, plan: PassPlan) -> None:
    db.add(
        UserPassSubscription(
            user_id=user.id,
            plan_id=plan.id,
            status="active",
            source="prepaid",
            billing_interval="month",
            current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
        )
    )
    db.commit()


def test_free_stufe_mit_ki_rolle_gibt_modelle_frei(
    client: TestClient, db: Session, owner_user: User
) -> None:
    _set_passes(db, True)
    provider = _provider(db, "Tier-P", "p-default", ["p-default"])
    role = _ki_role(db)
    free = _free_plan(db)
    pass_service.update_plan_admin(
        db, owner_user, free.id, PassPlanUpdateRequest(role_ids=[role.id])
    )
    _free_stufe_ohne_modellfreigabe(db, owner_user, free)

    user, pw = _neuer_user(db)
    # Das KI-Recht kommt ueber die Stufenrolle, nicht ueber user_roles.
    assert permission_service.has_global_permission(db, user, "ai.chat.use")
    assert role.id not in user.role_ids

    quota = ai_quota_service.resolve(db, user)
    # Die Stufe liefert die Mengen, die Rolle die Modellrechte.
    assert quota.monthly_token_limit == free.ai_monthly_token_limit
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS
    assert quota.router_only is False
    assert quota.allowed_models is None
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_ROLES

    # Und der Chat sieht den Provider samt Modell.
    cookies = _login(client, user.username, pw)
    res = client.get("/api/ai/providers/available", cookies=cookies)
    assert res.status_code == 200, res.text
    listed = next(p for p in res.json() if p["id"] == provider.id)
    assert "p-default" in listed["enabled_models"]


def test_manuelle_ki_rolle_auf_free_boden_gibt_modelle_frei(
    db: Session, owner_user: User, regular_user: User
) -> None:
    _set_passes(db, True)
    role = _ki_role(db)
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()
    db.refresh(regular_user)
    free = _free_plan(db)
    _free_stufe_ohne_modellfreigabe(db, owner_user, free)

    quota = ai_quota_service.resolve(db, regular_user)

    assert quota.router_only is False
    assert quota.allowed_models is None
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_ROLES
    assert quota.monthly_token_limit == free.ai_monthly_token_limit
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS


def test_free_stufenrolle_hebt_rollenbeschraenkung_nicht_auf(
    db: Session, owner_user: User, regular_user: User
) -> None:
    _set_passes(db, True)
    tier_role = _ki_role(db)
    free = _free_plan(db)
    pass_service.update_plan_admin(
        db, owner_user, free.id, PassPlanUpdateRequest(role_ids=[tier_role.id])
    )
    _free_stufe_ohne_modellfreigabe(db, owner_user, free)
    strict = _ki_role(db, with_ai_limit=True, allow_all_models=False)
    role_service.set_user_roles(db, regular_user, [strict.id])
    db.commit()
    db.refresh(regular_user)

    quota = ai_quota_service.resolve(db, regular_user)

    # Beschraenkte Rolle ohne Freigabe bleibt leer; die Stufenrolle (ohne
    # eigenes Limit) ist keine Hintertuer.
    assert quota.allowed_models == {}
    assert quota.router_only is False
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_PASS


def test_gebuchte_stufe_ohne_modellfreigabe_faellt_auf_rolle_zurueck(
    db: Session, owner_user: User, regular_user: User
) -> None:
    _set_passes(db, True)
    provider = _provider(db, "Plan-P", "plan-default", ["plan-default", "plan-alt"])
    plan_data = pass_service.create_plan_admin(
        db,
        owner_user,
        PassPlanCreateRequest(
            name="Ohne Freigabe",
            slug=f"ohne-freigabe-{uuid4().hex[:6]}",
            ai_allow_all_models=False,
            ai_router_only=False,
        ),
    )
    plan = db.query(PassPlan).filter(PassPlan.id == plan_data["id"]).one()
    _abo(db, regular_user, plan)

    # Die Rolle gibt genau ein Modell frei.
    role = _ki_role(
        db,
        with_ai_limit=True,
        allow_all_models=False,
        model_access=[
            RoleAiModelAccessItem(
                provider_id=provider.id,
                allow_all=False,
                allowed_models=["plan-alt"],
            )
        ],
    )
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()
    db.refresh(regular_user)

    quota = ai_quota_service.resolve(db, regular_user)

    # Die Stufe gibt nichts frei -> Rollenrechte greifen; Mengen bleiben Stufe.
    assert quota.allowed_models == {provider.id: {"plan-alt"}}
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_ROLES
    assert quota.monthly_token_limit == plan.ai_monthly_token_limit
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS


def test_stufe_ohne_freigabe_und_rolle_ohne_freigabe_bleibt_leer(
    db: Session, owner_user: User, regular_user: User
) -> None:
    _set_passes(db, True)
    plan_data = pass_service.create_plan_admin(
        db,
        owner_user,
        PassPlanCreateRequest(
            name="Fail Closed",
            slug=f"fail-closed-{uuid4().hex[:6]}",
            ai_allow_all_models=False,
            ai_router_only=False,
        ),
    )
    plan = db.query(PassPlan).filter(PassPlan.id == plan_data["id"]).one()
    _abo(db, regular_user, plan)

    role = _ki_role(db, with_ai_limit=True, allow_all_models=False)
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()
    db.refresh(regular_user)

    quota = ai_quota_service.resolve(db, regular_user)

    # Keine Freigabe in Stufe oder Rolle -> kein Modell (fail-closed).
    assert quota.allowed_models == {}
    assert quota.router_only is False
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_PASS
    assert quota.monthly_token_limit == plan.ai_monthly_token_limit
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS


def test_admin_benutzerliste_zeigt_stufenrollen_als_anzeige(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict
) -> None:
    _set_passes(db, True)
    tier_role = _ki_role(db)
    free = _free_plan(db)
    pass_service.update_plan_admin(
        db, owner_user, free.id, PassPlanUpdateRequest(role_ids=[tier_role.id])
    )
    user, _ = _neuer_user(db)

    res = client.get("/api/admin/users", cookies=owner_cookies)
    assert res.status_code == 200, res.text
    entry = next(u for u in res.json() if u["id"] == user.id)

    # Die Stufenrolle steht getrennt da und wird nicht in user_roles kopiert.
    assert entry["pass_role_ids"] == [tier_role.id]
    assert entry["pass_plan_name"] == free.name
    assert tier_role.id not in entry["role_ids"]


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _free_stufe_ohne_modellfreigabe(
    db: Session, owner_user: User, free: PassPlan
) -> None:
    """Free-Stufe ohne eigene Modellfreigabe: die Rollen duerfen entscheiden."""
    pass_service.update_plan_admin(
        db,
        owner_user,
        free.id,
        PassPlanUpdateRequest(
            ai_router_only=False,
            ai_allow_all_models=False,
            ai_model_access=[],
        ),
    )


def _router_setup(db: Session, owner_user: User):
    """Free-Stufe und Rolle nur Singra-Router; Router hat ein Zielmodell."""
    _set_passes(db, True)
    direct = _provider(db, "Router-Ziel", "direct-model", ["direct-model"])
    cfg = ai_router_service.update_router_config(
        db,
        {
            "enabled": True,
            "eco_models": [{"provider_id": direct.id, "model": "direct-model"}],
            "standard_models": [{"provider_id": direct.id, "model": "direct-model"}],
        },
    )
    role = _ki_role(
        db,
        with_ai_limit=True,
        allow_all_models=False,
        router_only=True,
    )
    free = _free_plan(db)
    pass_service.update_plan_admin(
        db,
        owner_user,
        free.id,
        PassPlanUpdateRequest(role_ids=[role.id], ai_router_only=True),
    )
    db.commit()
    return direct, cfg["router_provider_id"], role


def test_nur_singra_router_in_stufe_und_rolle_ist_nutzbar(
    client: TestClient,
    db: Session,
    owner_user: User,
    regular_user: User,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    direct, router_provider_id, role = _router_setup(db, owner_user)
    assert role.id not in regular_user.role_ids

    quota = ai_quota_service.resolve(db, regular_user)
    assert quota.router_only is True
    assert quota.allowed_models is None

    avail = client.get("/api/ai/providers/available", cookies=user_cookies)
    assert avail.status_code == 200, avail.text
    items = avail.json()
    ids = [p["id"] for p in items]
    assert router_provider_id in ids
    assert direct.id not in ids
    router_item = next(p for p in items if p["id"] == router_provider_id)
    assert router_item["provider_kind"] == "singra_router"
    assert router_item["available"] is True
    assert router_item["models"]

    # Der direkte Provider bleibt gesperrt.
    blocked = client.post(
        "/api/ai/conversation/messages/stream",
        json={
            "content": "Hallo",
            "provider_id": direct.id,
            "request_id": str(uuid4()),
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "AI_ROUTER_ONLY_REQUIRED"

    # Chat-Lauf ueber den Singra-Router funktioniert.
    called: dict[str, object] = {}

    async def fake_stream(*_args, provider=None, model=None, usage=None, **_kwargs):
        called["provider_id"] = provider.id
        called["model"] = model
        if usage is not None:
            usage.total_tokens = 20
        yield StreamChunk("content", "Router-Antwort")

    monkeypatch.setattr(
        "services.ai_stream_service.stream_chat_completion", fake_stream
    )
    monkeypatch.setattr(
        ai_router_service,
        "classify_request",
        lambda **_kw: ("standard", 0.5, "semantic_local"),
    )
    resp = client.post(
        "/api/ai/conversation/messages/stream",
        json={
            "content": "Hallo ueber den Router",
            "provider_id": router_provider_id,
            "model": "auto",
            "request_id": str(uuid4()),
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert resp.status_code == 200, resp.text
    assert "Router-Antwort" in resp.text
    assert called["provider_id"] == direct.id
    assert called["model"] == "direct-model"


def test_free_stufe_modellrechte_wirken_vor_rollenrechten(
    client: TestClient,
    db: Session,
    owner_user: User,
    regular_user: User,
    user_cookies: dict,
) -> None:
    """Die Modellfreigabe der Stufe wirkt auch auf Free und schlaegt die Rolle."""
    _set_passes(db, True)
    p1 = _provider(db, "Frei-P1", "m1", ["m1"])
    p2 = _provider(db, "Frei-P2", "m2", ["m2"])
    role = _ki_role(
        db,
        with_ai_limit=True,
        allow_all_models=False,
        model_access=[
            RoleAiModelAccessItem(
                provider_id=p1.id,
                allow_all=False,
                allowed_models=["m1"],
            )
        ],
    )
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()
    db.refresh(regular_user)
    free = _free_plan(db)

    # Alle globalen Modelle in der Stufe: die Rollenfreigabe bremst nicht.
    pass_service.update_plan_admin(
        db,
        owner_user,
        free.id,
        PassPlanUpdateRequest(ai_router_only=False, ai_allow_all_models=True),
    )
    quota = ai_quota_service.resolve(db, regular_user)
    assert quota.router_only is False
    assert quota.allowed_models is None
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_PASS
    avail = client.get("/api/ai/providers/available", cookies=user_cookies)
    assert avail.status_code == 200, avail.text
    assert {p1.id, p2.id} <= {p["id"] for p in avail.json()}

    # Eigene Modellauswahl in der Stufe: genau diese Provider stehen zur Wahl.
    pass_service.update_plan_admin(
        db,
        owner_user,
        free.id,
        PassPlanUpdateRequest(
            ai_router_only=False,
            ai_allow_all_models=False,
            ai_model_access=[
                RoleAiModelAccessItem(
                    provider_id=p2.id,
                    allow_all=True,
                    allowed_models=[],
                )
            ],
        ),
    )
    quota = ai_quota_service.resolve(db, regular_user)
    assert quota.router_only is False
    assert quota.allowed_models == {p2.id: {"m2"}}
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_PASS
    avail = client.get("/api/ai/providers/available", cookies=user_cookies)
    assert avail.status_code == 200, avail.text
    assert [p["id"] for p in avail.json()] == [p2.id]

    # Nur Singra-Router in der Stufe.
    pass_service.update_plan_admin(
        db,
        owner_user,
        free.id,
        PassPlanUpdateRequest(ai_router_only=True, ai_allow_all_models=False),
    )
    quota = ai_quota_service.resolve(db, regular_user)
    assert quota.router_only is True
    assert quota.allowed_models is None
    assert quota.source_of("router_only") == ai_quota_service.ORIGIN_PASS


def test_rolle_nur_router_ignoriert_alte_einzelmodell_auswahl(
    client: TestClient,
    db: Session,
    owner_user: User,
    regular_user: User,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Router-Zwang einer Rolle gilt trotz zweiter Rolle und alter Modellauswahl."""
    _set_passes(db, True)
    selected = _provider(db, "Gewaehlt", "selected-model", ["selected-model"])
    pool = _provider(db, "Router-Pool", "pool-model", ["pool-model"])
    cfg = ai_router_service.update_router_config(
        db,
        {
            "enabled": True,
            "eco_models": [{"provider_id": pool.id, "model": "pool-model"}],
            "standard_models": [{"provider_id": pool.id, "model": "pool-model"}],
        },
    )
    router_provider_id = cfg["router_provider_id"]
    free = _free_plan(db)
    _free_stufe_ohne_modellfreigabe(db, owner_user, free)

    access = [
        RoleAiModelAccessItem(
            provider_id=selected.id,
            allow_all=False,
            allowed_models=["selected-model"],
        )
    ]
    router_role = _ki_role(
        db,
        with_ai_limit=True,
        allow_all_models=False,
        router_only=True,
        model_access=access,
    )
    other_role = _ki_role(
        db,
        with_ai_limit=True,
        allow_all_models=False,
        router_only=False,
        model_access=access,
    )
    role_service.set_user_roles(db, regular_user, [router_role.id, other_role.id])
    db.commit()
    db.refresh(regular_user)

    quota = ai_quota_service.resolve(db, regular_user)
    assert quota.router_only is True
    assert quota.allowed_models is None
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_ROLES
    avail = client.get("/api/ai/providers/available", cookies=user_cookies)
    assert avail.status_code == 200, avail.text
    assert [p["id"] for p in avail.json()] == [router_provider_id]

    monkeypatch.setattr(
        ai_router_service,
        "classify_request",
        lambda **_kw: ("standard", 0.5, "semantic_local"),
    )
    routed = ai_router_service.resolve_route_for_text(
        db, user=regular_user, text="Hilfe"
    )
    assert routed is not None
    prov, model, _meta = routed
    assert prov.id == pool.id
    assert model == "pool-model"

    # Auch der echte Chat-Lauf geht ueber den Router in den Pool.
    called: dict[str, object] = {}

    async def fake_stream(*_args, provider=None, model=None, usage=None, **_kwargs):
        called["provider_id"] = provider.id
        called["model"] = model
        if usage is not None:
            usage.total_tokens = 20
        yield StreamChunk("content", "Router-Antwort")

    monkeypatch.setattr(
        "services.ai_stream_service.stream_chat_completion", fake_stream
    )
    resp = client.post(
        "/api/ai/conversation/messages/stream",
        json={
            "content": "Hallo ueber den Router",
            "provider_id": router_provider_id,
            "model": "auto",
            "request_id": str(uuid4()),
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert resp.status_code == 200, resp.text
    assert "Router-Antwort" in resp.text
    assert called == {"provider_id": pool.id, "model": "pool-model"}


def test_router_anzeige_passt_zum_senden_bei_expliziter_modellfreigabe(
    client: TestClient,
    db: Session,
    owner_user: User,
    regular_user: User,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Anzeige und Senden pruefen dieselben Router-Pool-Kandidaten."""
    _set_passes(db, True)
    pool = _provider(db, "Router-Pool", "pool-model", ["pool-model"])
    cfg = ai_router_service.update_router_config(
        db,
        {
            "enabled": True,
            "eco_models": [{"provider_id": pool.id, "model": "pool-model"}],
            "standard_models": [{"provider_id": pool.id, "model": "pool-model"}],
        },
    )
    router_provider_id = cfg["router_provider_id"]
    free = _free_plan(db)
    _free_stufe_ohne_modellfreigabe(db, owner_user, free)

    router_access = RoleAiModelAccessItem(
        provider_id=router_provider_id,
        allow_all=False,
        allowed_models=["auto"],
    )
    role = _ki_role(
        db,
        with_ai_limit=True,
        allow_all_models=False,
        router_only=False,
        model_access=[router_access],
    )
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()
    db.refresh(regular_user)

    # Nur der Router selbst ist freigegeben, kein Pool-Modell: weder Anzeige
    # noch Senden duerfen den Router als nutzbar ausweisen.
    avail = client.get("/api/ai/providers/available", cookies=user_cookies)
    assert avail.status_code == 200, avail.text
    router_item = next(p for p in avail.json() if p["id"] == router_provider_id)
    assert router_item["available"] is False
    blocked = client.post(
        "/api/ai/conversation/messages/stream",
        json={
            "content": "Hallo",
            "provider_id": router_provider_id,
            "model": "auto",
            "request_id": str(uuid4()),
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert blocked.status_code == 503
    assert blocked.json()["detail"] == "AI_ROUTER_NO_AVAILABLE_MODEL"

    # Mit freigegebenem Pool-Modell ist der Router sichtbar und sendbar.
    ai_limit_service.set_role_model_access(
        db,
        role.id,
        [
            router_access,
            RoleAiModelAccessItem(
                provider_id=pool.id,
                allow_all=False,
                allowed_models=["pool-model"],
            ),
        ],
    )
    db.commit()
    db.expire_all()
    avail = client.get("/api/ai/providers/available", cookies=user_cookies)
    assert avail.status_code == 200, avail.text
    router_item = next(p for p in avail.json() if p["id"] == router_provider_id)
    assert router_item["available"] is True

    called: dict[str, object] = {}

    async def fake_stream(*_args, provider=None, model=None, usage=None, **_kwargs):
        called["provider_id"] = provider.id
        called["model"] = model
        if usage is not None:
            usage.total_tokens = 20
        yield StreamChunk("content", "Router-Antwort")

    monkeypatch.setattr(
        ai_router_service,
        "classify_request",
        lambda **_kw: ("standard", 0.5, "semantic_local"),
    )
    monkeypatch.setattr(
        "services.ai_stream_service.stream_chat_completion", fake_stream
    )
    resp = client.post(
        "/api/ai/conversation/messages/stream",
        json={
            "content": "Hallo ueber den Router",
            "provider_id": router_provider_id,
            "model": "auto",
            "request_id": str(uuid4()),
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert resp.status_code == 200, resp.text
    assert "Router-Antwort" in resp.text
    assert called == {"provider_id": pool.id, "model": "pool-model"}
