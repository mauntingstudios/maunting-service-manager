"""Tests fuer den zentralen KI-Rechner (`ai_quota_service`).

Geprueft werden die drei Lagen, die Maik am 14.12.2026 festgelegt hat:
Pass an, Pass aus und Add-ons. Dazu die Faelle, die leicht doppelt zaehlen
oder still unbegrenzt verkaufen.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Role,
    RoleAiLimit,
    RolePermission,
    ShopAddon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    User,
    UserPassSubscription,
)
from services import (
    ai_quota_service,
    pass_entitlement_service,
    permission_service,
    role_service,
    shop_addon_service,
    shop_fulfillment_service,
)
from services.panel_settings_service import PanelSettingsService


@pytest.fixture(autouse=True)
def _pass_aus(db: Session):
    """Jeder Test startet mit abgeschaltetem Pass und laesst ihn so zurueck."""
    _set_passes(db, False)
    yield
    _set_passes(db, False)


def _set_passes(db: Session, enabled: bool) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    PanelSettingsService.set(
        "passes_enabled", "true" if enabled else "false", db=db
    )
    db.commit()
    PanelSettingsService.invalidate_cache()


def _free_plan(db: Session) -> PassPlan:
    return db.query(PassPlan).filter(PassPlan.slug == "free").one()


def _role(db: Session) -> Role:
    role = Role(name=f"ki-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    return role


def _role_limits(db: Session, role: Role, **values: int | None) -> RoleAiLimit:
    """Vollstaendiges Limit-Set; nicht genannte Mengen sind bewusst 0."""
    basis: dict[str, int | None] = {
        field: 0 for field in ai_quota_service.AMOUNT_FIELDS
    }
    basis.update(values)
    row = RoleAiLimit(role_id=role.id, **basis)
    db.add(row)
    db.flush()
    return row


def _addon(
    db: Session,
    user: User,
    *,
    role: Role | None = None,
    tokens: int = 0,
    category: str = "ai_quota",
) -> ShopEntitlement:
    addon = ShopAddon(
        slug=f"addon-{uuid4().hex[:8]}",
        name="Test-Add-on",
        category=category,
        price_cents=499,
        extra_ai_tokens=tokens or None,
        role_id=role.id if role is not None else None,
    )
    db.add(addon)
    db.flush()
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        months=1,
        net_cents=419,
        tax_cents=80,
        gross_cents=499,
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="addon",
        addon_id=addon.id,
        game_type=f"addon:{category}",
        name=addon.name,
        quantity=1,
        unit_price_cents=499,
        tax_rate_percent=19,
        net_cents=419,
        tax_cents=80,
        gross_cents=499,
    )
    db.add(item)
    db.flush()
    entitlement = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="addon",
        label=addon.name,
        addon_id=addon.id,
        role_id=role.id if role is not None else None,
        status="active",
    )
    db.add(entitlement)
    db.commit()
    return entitlement


def test_pass_aus_nimmt_den_hoechsten_rollenwert(db: Session, regular_user: User):
    role = _role(db)
    _role_limits(db, role, monthly_token_limit=1_000_000, daily_token_limit=100_000)
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()

    quota = ai_quota_service.resolve(db, regular_user)

    assert quota.monthly_token_limit == 1_000_000
    assert quota.daily_token_limit == 100_000
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_ROLES


def _abo(db: Session, user: User) -> PassPlan:
    """Eine gebuchte Stufe; die Standard-Free-Stufe wird hier nicht verwendet."""
    plan = (
        db.query(PassPlan)
        .filter(PassPlan.is_default_free.is_(False), PassPlan.active.is_(True))
        .order_by(PassPlan.id.asc())
        .first()
    )
    assert plan is not None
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
    return plan


def test_pass_an_nimmt_die_stufe_und_ignoriert_die_rolle(db: Session, regular_user: User):
    role = _role(db)
    _role_limits(db, role, monthly_token_limit=1_000_000)
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()
    _set_passes(db, True)
    plan = _abo(db, regular_user)

    quota = ai_quota_service.resolve(db, regular_user)

    assert quota.monthly_token_limit == plan.ai_monthly_token_limit
    assert quota.monthly_token_limit != 1_000_000
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS


def test_addon_rolle_addiert_bei_aktivem_pass_keine_menge_vergibt_aber_rechte(
    db: Session, regular_user: User
):
    _set_passes(db, True)
    plan = _abo(db, regular_user)
    addon_role = _role(db)
    _role_limits(db, addon_role, monthly_token_limit=2_000_000)
    db.add(RolePermission(role_id=addon_role.id, permission_key="ai.chat.use"))
    db.commit()
    role_service.set_user_roles(db, regular_user, [])
    _addon(db, regular_user, role=addon_role)
    shop_fulfillment_service._sync_customer_roles(
        db,
        regular_user.id,
        actor_user_id=None,
        correlation_id=str(uuid4()),
        origin="direct",
    )
    db.commit()
    db.refresh(regular_user)

    quota = ai_quota_service.resolve(db, regular_user)

    # Die Rolle als Add-on addiert bei aktivem Pass keine Menge ...
    assert quota.monthly_token_limit == plan.ai_monthly_token_limit
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS
    benefits = shop_addon_service.resolve_role_benefits(db, addon_role.id)
    assert benefits is not None
    assert benefits.ai_monthly_tokens is None
    # ... aber ihre Rechte gelten weiter.
    assert permission_service.has_global_permission(db, regular_user, "ai.chat.use")
    assert addon_role.id in role_service.effective_user_role_ids(db, regular_user)


def test_addon_rolle_zaehlt_nicht_doppelt_ohne_pass(db: Session, regular_user: User):
    role = _role(db)
    _role_limits(db, role, monthly_token_limit=1_000_000)
    role_service.set_user_roles(db, regular_user, [role.id])
    _addon(db, regular_user, role=role)

    quota = ai_quota_service.resolve(db, regular_user)

    assert quota.monthly_token_limit == 1_000_000


def test_addon_tokens_addieren_monatlich(db: Session, regular_user: User):
    _set_passes(db, True)
    _addon(db, regular_user, tokens=250_000)

    quota = ai_quota_service.resolve(db, regular_user)
    plan = _free_plan(db)

    assert quota.monthly_token_limit == plan.ai_monthly_token_limit + 250_000
    assert quota.source_of("monthly_token_limit") == "pass+addons"


def test_addon_rolle_ohne_kontingent_gibt_nichts_dazu(db: Session, regular_user: User):
    _set_passes(db, True)
    addon_role = _role(db)
    db.add(RoleAiLimit(role_id=addon_role.id))
    db.flush()
    _addon(db, regular_user, role=addon_role)

    quota = ai_quota_service.resolve(db, regular_user)
    plan = _free_plan(db)

    # Leere Felder einer Add-on-Rolle sind kein unbegrenztes Kontingent.
    assert quota.monthly_token_limit == plan.ai_monthly_token_limit
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS


def test_pass_an_entscheidet_modellwahl_und_router(db: Session, regular_user: User):
    role = _role(db)
    db.add(RoleAiLimit(role_id=role.id, allow_all_models=False))
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()
    _set_passes(db, True)
    plan = _abo(db, regular_user)

    quota = ai_quota_service.resolve(db, regular_user)

    # Mit gebuchtem Abo entscheidet die Stufe, nicht die Rolle.
    assert quota.allowed_models is None
    assert quota.router_only is bool(plan.ai_router_only)
    assert quota.source_of("router_only") == ai_quota_service.ORIGIN_PASS
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_PASS


def test_pass_aus_entscheidet_die_rolle_ueber_modelle(db: Session, regular_user: User):
    role = _role(db)
    db.add(RoleAiLimit(role_id=role.id, allow_all_models=False))
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()

    quota = ai_quota_service.resolve(db, regular_user)

    # Rolle ohne Freigaben: keine Modelle. Dieselbe Regel wie vor dem Pass.
    assert quota.allowed_models == {}
    assert quota.router_only is False
    assert quota.source_of("allowed_models") == ai_quota_service.ORIGIN_ROLES


def test_owner_ist_unbegrenzt(db: Session, owner_user: User):
    quota = ai_quota_service.resolve(db, owner_user)

    assert quota.monthly_token_limit is None
    assert quota.max_attachment_storage_mb is None
    assert quota.project_count == 0
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_OWNER
