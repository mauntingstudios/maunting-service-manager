"""Pass-Stufe: Provider-/Modellfreigaben und Kosmetik mit Behalten-Option."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import CosmeticItem, PassPlan, User, UserCosmetic, UserPassSubscription
from schemas.ai_settings import RoleAiModelAccessItem
from schemas.passes import (
    PassPlanCosmeticAssignment,
    PassPlanCreateRequest,
    PassPlanUpdateRequest,
)
from services import (
    ai_provider_service,
    ai_quota_service,
    cosmetic_service,
    pass_entitlement_service,
    pass_service,
)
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
    PanelSettingsService.set("passes_enabled", "true" if enabled else "false", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


def _provider(
    db: Session,
    name: str,
    default_model: str,
    enabled_models: list[str] | None = None,
    *,
    allow_all_models: bool = False,
):
    provider = ai_provider_service.create_provider(
        db,
        name=f"{name}-{uuid4().hex[:6]}",
        provider_kind="openrouter",
        default_model=default_model,
        enabled_models=enabled_models or [default_model],
        allow_all_models=allow_all_models,
        enabled=True,
        standard_enabled=True,
        requires_api_key=True,
        operator_api_key="sk-or-v1-operator-secret",
    )
    db.commit()
    db.refresh(provider)
    return provider


def _cosmetic(db: Session, *, owner_user_id: int | None = None) -> CosmeticItem:
    suffix = uuid4().hex[:8]
    item = CosmeticItem(
        slug=f"pass-cosmetic-{suffix}",
        title=f"Pass-Rahmen {suffix}",
        kind="avatar_frame",
        file_name=f"{suffix}.png",
        static_file_name=f"{suffix}-static.png",
        width=512,
        height=512,
        active=True,
        shop_enabled=False,
        owner_user_id=owner_user_id,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _create_plan(db: Session, owner: User, *, name: str, **kwargs) -> dict:
    return pass_service.create_plan_admin(
        db,
        owner,
        PassPlanCreateRequest(name=name, slug=f"test-{uuid4().hex[:8]}", **kwargs),
    )


def _active_pass_cosmetic_ids(db: Session, user: User) -> set[int]:
    return {
        int(cid)
        for (cid,) in db.query(UserCosmetic.cosmetic_id)
        .filter(
            UserCosmetic.user_id == user.id,
            UserCosmetic.source == "pass",
            UserCosmetic.revoked_at.is_(None),
        )
        .all()
    }


def test_plan_model_access_nutzt_dieselbe_filterung_wie_rolle(
    db: Session, owner_user: User, regular_user: User
):
    _set_passes(db, True)
    p1 = _provider(db, "P1", "p1-default", ["p1-default", "p1-alt"])
    p2 = _provider(db, "P2", "p2-default", ["p2-default"])
    plan = _create_plan(
        db,
        owner_user,
        name="AI-Stufe",
        ai_allow_all_models=False,
        ai_model_access=[
            RoleAiModelAccessItem(
                provider_id=p1.id,
                allow_all=False,
                allowed_models=["p1-default", "nicht-freigegeben"],
            ),
            RoleAiModelAccessItem(provider_id=p2.id, allow_all=True, allowed_models=[]),
        ],
    )
    pass_service.assign_plan_admin(
        db, owner_user, username=regular_user.username, plan_id=plan["id"]
    )

    quota = ai_quota_service.resolve(db, regular_user)
    assert quota.allowed_models == {
        p1.id: {"p1-default"},
        p2.id: {"p2-default"},
    }
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_PASS

    # Provider-Auswahl fuer das Stufen-Fenster nutzt denselben Chat-Bestand.
    options = pass_service.list_plan_ai_providers_admin(db)
    assert any(
        p["id"] == p1.id and p["enabled_models"] == ["p1-default", "p1-alt"]
        for p in options
    )

    # Die API liefert dieselbe Struktur wie die Rollenfreigabe.
    listed = next(p for p in pass_service.list_plans_admin(db) if p["id"] == plan["id"])
    assert listed["ai_model_access"] == [
        {
            "provider_id": p1.id,
            "allow_all": False,
            "allowed_models": ["p1-default", "nicht-freigegeben"],
        },
        {"provider_id": p2.id, "allow_all": True, "allowed_models": []},
    ]

    # Master-Schalter "alle globalen Modelle" => unbeschraenkt.
    pass_service.update_plan_admin(
        db, owner_user, plan["id"], PassPlanUpdateRequest(ai_allow_all_models=True)
    )
    assert ai_quota_service.resolve(db, regular_user).allowed_models is None

    # Router-Zwang bleibt der Router-Weg, unabhaengig von Modellfiltern.
    pass_service.update_plan_admin(
        db,
        owner_user,
        plan["id"],
        PassPlanUpdateRequest(ai_allow_all_models=False, ai_router_only=True),
    )
    assert ai_quota_service.resolve(db, regular_user).allowed_models is None


def test_plan_cosmetics_entziehen_behalten_und_eigenes_inventar(
    db: Session, owner_user: User, regular_user: User
):
    _set_passes(db, True)
    frame = _cosmetic(db)
    own = _cosmetic(db)
    keep = _cosmetic(db)

    # Eigenes Inventar ueber Admin-Freigabe: darf nie entzogen werden.
    cosmetic_service.grant_cosmetic(
        db, user_id=regular_user.id, cosmetic_id=frame.id, source="admin"
    )
    db.commit()

    remove_plan = _create_plan(
        db,
        owner_user,
        name="Entziehen",
        assigned_cosmetics=[
            PassPlanCosmeticAssignment(cosmetic_id=frame.id, keep_on_end=False),
            PassPlanCosmeticAssignment(cosmetic_id=own.id, keep_on_end=False),
        ],
    )
    pass_service.assign_plan_admin(
        db, owner_user, username=regular_user.username, plan_id=remove_plan["id"]
    )
    assert {frame.id, own.id} <= _active_pass_cosmetic_ids(db, regular_user)
    active_sources_frame = {
        row.source
        for row in db.query(UserCosmetic)
        .filter(
            UserCosmetic.user_id == regular_user.id,
            UserCosmetic.cosmetic_id == frame.id,
            UserCosmetic.revoked_at.is_(None),
        )
        .all()
    }
    assert active_sources_frame == {"admin", "pass"}

    pass_service.revoke_plan_admin(
        db, owner_user, username=regular_user.username, reason="Test-Ende"
    )
    db.expire_all()
    active_sources_frame = {
        row.source
        for row in db.query(UserCosmetic)
        .filter(
            UserCosmetic.user_id == regular_user.id,
            UserCosmetic.cosmetic_id == frame.id,
            UserCosmetic.revoked_at.is_(None),
        )
        .all()
    }
    assert active_sources_frame == {"admin"}
    assert own.id not in _active_pass_cosmetic_ids(db, regular_user)

    keep_plan = _create_plan(
        db,
        owner_user,
        name="Behalten",
        assigned_cosmetics=[
            PassPlanCosmeticAssignment(cosmetic_id=keep.id, keep_on_end=True),
        ],
    )
    pass_service.assign_plan_admin(
        db, owner_user, username=regular_user.username, plan_id=keep_plan["id"]
    )
    assert keep.id in _active_pass_cosmetic_ids(db, regular_user)
    pass_service.revoke_plan_admin(
        db, owner_user, username=regular_user.username, reason="Test-Ende"
    )
    assert keep.id in _active_pass_cosmetic_ids(db, regular_user)


def test_plan_cosmetics_zahlungsverzug_und_ablauf(
    db: Session, owner_user: User, regular_user: User
):
    _set_passes(db, True)
    item = _cosmetic(db)
    plan = _create_plan(
        db,
        owner_user,
        name="Zahlung",
        assigned_cosmetics=[PassPlanCosmeticAssignment(cosmetic_id=item.id)],
    )
    pass_service.assign_plan_admin(
        db, owner_user, username=regular_user.username, plan_id=plan["id"]
    )
    assert item.id in _active_pass_cosmetic_ids(db, regular_user)

    sub = (
        db.query(UserPassSubscription)
        .filter(
            UserPassSubscription.user_id == regular_user.id,
            UserPassSubscription.status == "active",
        )
        .one()
    )
    sub.status = "past_due"
    sub.current_period_end = datetime.now(timezone.utc) - timedelta(days=1)
    db.commit()

    # Innerhalb der Kulanz bleibt der Pass und damit die Kosmetik aktiv.
    assert pass_entitlement_service.get_active_subscription(db, regular_user.id) is not None
    pass_entitlement_service.reconcile_user_after_pass_change(
        db, regular_user.id, reason="payment_test"
    )
    assert item.id in _active_pass_cosmetic_ids(db, regular_user)

    # Nach Ablauf der Kulanz beendet derselbe Pfad den Pass und entzieht die Kosmetik.
    expired = pass_service.expire_due_pass_subscriptions(
        db, now=datetime.now(timezone.utc) + timedelta(days=8)
    )
    assert expired >= 1
    db.expire_all()
    sub = db.get(UserPassSubscription, sub.id)
    assert sub is not None and sub.status == "expired"
    assert item.id not in _active_pass_cosmetic_ids(db, regular_user)


def test_plan_kosmetik_aenderung_gilt_sofort_fuer_bestehende_abos(
    db: Session, owner_user: User, regular_user: User
):
    _set_passes(db, True)
    item = _cosmetic(db)
    plan = _create_plan(db, owner_user, name="Sofort", assigned_cosmetics=[])
    pass_service.assign_plan_admin(
        db, owner_user, username=regular_user.username, plan_id=plan["id"]
    )
    assert item.id not in _active_pass_cosmetic_ids(db, regular_user)

    pass_service.update_plan_admin(
        db,
        owner_user,
        plan["id"],
        PassPlanUpdateRequest(
            assigned_cosmetics=[PassPlanCosmeticAssignment(cosmetic_id=item.id)]
        ),
    )
    db.expire_all()
    assert item.id in _active_pass_cosmetic_ids(db, regular_user)

    pass_service.update_plan_admin(
        db,
        owner_user,
        plan["id"],
        PassPlanUpdateRequest(assigned_cosmetics=[]),
    )
    db.expire_all()
    assert item.id not in _active_pass_cosmetic_ids(db, regular_user)


def test_plan_kosmetik_nur_globaler_katalog(
    db: Session, owner_user: User, regular_user: User
):
    private = _cosmetic(db, owner_user_id=regular_user.id)
    with pytest.raises(pass_service.PassValidationError):
        _create_plan(
            db,
            owner_user,
            name="Privat",
            assigned_cosmetics=[PassPlanCosmeticAssignment(cosmetic_id=private.id)],
        )
    assert db.query(PassPlan).filter(PassPlan.name == "Privat").first() is None
