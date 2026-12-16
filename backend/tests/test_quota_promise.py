"""Die Zusage: ohne Pass gibt die Rolle das Kontingent, nie weniger als die Stufe.

Dazu die Vorschau, die MB und Bytes nicht verwechselt und gekaufte Extras nicht
doppelt zaehlt, und der Worker, der die Modellfreigabe einhaelt.

Jeder Test ist eine Gegenprobe zur alten Logik.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Role,
    RoleAiLimit,
    RoleVaultQuota,
    Server,
    ShopAddon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    User,
    UserPassSubscription,
)
from services import (
    addon_quota_service,
    ai_quota_service,
    ai_worker_service,
    pass_entitlement_service,
    role_service,
    shop_addon_preview_service,
    storage_quota_service,
)
from services.panel_settings_service import PanelSettingsService


@pytest.fixture(autouse=True)
def _pass_an(db: Session):
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    PanelSettingsService.set("passes_enabled", "true", db=db)
    PanelSettingsService.invalidate_cache()
    yield
    PanelSettingsService.set("passes_enabled", "false", db=db)
    PanelSettingsService.invalidate_cache()


def _set_passes(db: Session, enabled: bool) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    PanelSettingsService.set(
        "passes_enabled", "true" if enabled else "false", db=db
    )
    db.commit()
    PanelSettingsService.invalidate_cache()


def _user(db: Session) -> User:
    user = User(
        username=f"promise-{uuid4().hex[:6]}",
        password_hash="x",
        is_active=True,
    )
    db.add(user)
    db.commit()
    return user


def _plan(db: Session, *, frei: bool) -> PassPlan:
    query = db.query(PassPlan)
    plan = (
        query.filter(PassPlan.slug == "free").one()
        if frei
        else query.filter(PassPlan.is_default_free.is_(False), PassPlan.active.is_(True))
        .order_by(PassPlan.id.asc())
        .first()
    )
    assert plan is not None
    return plan


def _abo(db: Session, user: User) -> PassPlan:
    plan = _plan(db, frei=False)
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


def _rolle(
    db: Session,
    user: User,
    *,
    daily: int | None = 120_000,
    weekly: int | None = 400_000,
    monthly: int | None = 1_000_000,
) -> Role:
    role = Role(name=f"promise-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    db.add(
        RoleAiLimit(
            role_id=role.id,
            daily_token_limit=daily,
            weekly_token_limit=weekly,
            monthly_token_limit=monthly,
        )
    )
    db.flush()
    role_service.set_user_roles(db, user, [role.id])
    db.commit()
    return role


def test_rolle_gibt_das_kontingent_ohne_pass(db: Session) -> None:
    _set_passes(db, False)
    user = _user(db)
    _rolle(db, user)

    quota = ai_quota_service.resolve(db, user)

    # Frueher verdeckte der Default-Free-Plan die Rolle: 60k/200k/500k.
    assert quota.daily_token_limit == 120_000
    assert quota.weekly_token_limit == 400_000
    assert quota.monthly_token_limit == 1_000_000


def test_free_stufe_mischt_keine_rollenwerte_als_boden(db: Session) -> None:
    user = _user(db)
    _rolle(db, user, daily=400_000, weekly=700_000, monthly=1_000_000)
    free = _plan(db, frei=True)

    quota = ai_quota_service.resolve(db, user)

    # Ein-Weg-Regel: Auch hohe Rollenwerte heben die Free-Stufe nicht an.
    assert quota.daily_token_limit == free.ai_daily_token_limit
    assert quota.weekly_token_limit == free.ai_weekly_token_limit
    assert quota.monthly_token_limit == free.ai_monthly_token_limit
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS


def test_ohne_rolle_gilt_die_free_stufe_weiter(db: Session) -> None:
    user = _user(db)
    free = _plan(db, frei=True)

    quota = ai_quota_service.resolve(db, user)

    # Kein Pass, keine Rolle: die Free-Stufe deckelt wie bisher.
    assert quota.daily_token_limit == free.ai_daily_token_limit
    assert quota.monthly_token_limit == free.ai_monthly_token_limit
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS


def test_rolle_ohne_kontingent_verkauft_nicht_unbegrenzt(db: Session) -> None:
    user = _user(db)
    role = Role(name=f"leer-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    db.add(RoleAiLimit(role_id=role.id))
    db.flush()
    role_service.set_user_roles(db, user, [role.id])
    db.commit()
    free = _plan(db, frei=True)

    quota = ai_quota_service.resolve(db, user)

    assert quota.daily_token_limit == free.ai_daily_token_limit
    assert quota.monthly_token_limit == free.ai_monthly_token_limit


def test_mit_abo_gibt_die_stufe_das_kontingent(db: Session) -> None:
    user = _user(db)
    _rolle(db, user)
    plan = _abo(db, user)

    quota = ai_quota_service.resolve(db, user)

    assert quota.monthly_token_limit == plan.ai_monthly_token_limit
    assert quota.source_of("monthly_token_limit") == ai_quota_service.ORIGIN_PASS


def _addon(
    db: Session,
    user: User,
    *,
    category: str = "ai_quota",
    tokens: int = 0,
    vault_mb: int = 0,
    server_id: int | None = None,
    kaufen: bool = True,
) -> ShopAddon:
    addon = ShopAddon(
        slug=f"promise-{uuid4().hex[:8]}",
        name="Test-Add-on",
        category=category,
        price_cents=499,
        extra_ai_tokens=tokens or None,
        extra_vault_mb=vault_mb or None,
    )
    db.add(addon)
    db.flush()
    if not kaufen:
        db.commit()
        return addon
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
        server_id=server_id,
    )
    db.add(item)
    db.flush()
    db.add(
        ShopEntitlement(
            user_id=user.id,
            order_id=order.id,
            order_item_id=item.id,
            kind="addon",
            label=addon.name,
            addon_id=addon.id,
            server_id=server_id,
            status="active",
        )
    )
    db.commit()
    return addon


def test_servergebundenes_addon_erhoeht_kein_konto(db: Session) -> None:
    user = _user(db)
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
    )
    db.add(server)
    db.commit()
    _addon(db, user, tokens=500_000, server_id=server.id)
    free = _plan(db, frei=True)

    assert addon_quota_service.account_rows(db, user.id) == []
    quota = ai_quota_service.resolve(db, user)
    assert quota.monthly_token_limit == free.ai_monthly_token_limit


def test_tresor_vorschau_rechnet_in_bytes(db: Session) -> None:
    user = _user(db)
    plan = _abo(db, user)
    plan.vault_quota_mb = 2048
    db.commit()
    addon = _addon(db, user, category="vault", vault_mb=2048, kaufen=False)

    zeilen = shop_addon_preview_service.list_previews(db, user)
    tresor = next(z for z in zeilen if z.addon_id == addon.id)

    # 2 GB Extra in Bytes: frueher stand hier "+2 MB".
    assert tresor.unit == "mb"
    assert tresor.after - tresor.current == 2048 * 1024 * 1024


def test_vorschau_zaehlt_ein_gekauftes_addon_nicht_doppelt(db: Session) -> None:
    user = _user(db)
    _abo(db, user)
    addon = _addon(db, user, category="ai_quota", tokens=250_000)

    zeilen = shop_addon_preview_service.list_previews(db, user)
    vorschau = next(z for z in zeilen if z.addon_id == addon.id)

    # Schon gebucht und gezaehlt: kein zweiter Sprung.
    assert vorschau.after == vorschau.current


def test_worker_haelt_die_modellfreigabe_ein(db: Session) -> None:
    user = _user(db)
    # Die Free-Stufe gibt keine Modelle frei, damit die Rollenfreigabe greift
    # (der Standard-Free-Plan traegt sonst den Router-Zwang).
    free = _plan(db, frei=True)
    free.ai_router_only = False
    free.ai_allow_all_models = False
    free.ai_allowed_models_json = "[]"
    db.commit()
    role = Role(name=f"model-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    db.add(RoleAiLimit(role_id=role.id, allow_all_models=False))
    db.flush()
    role_service.set_user_roles(db, user, [role.id])
    db.commit()

    anbieter = SimpleNamespace(
        id=4711, default_model="gpt-test", worker_model="gpt-test"
    )

    # Rolle ohne Freigaben: der Worker darf den Zugang nicht nutzen.
    assert ai_worker_service._freigabe_fehlt(db, user, anbieter) is True

    # Unbeschraenktes Konto: kein Nebenweg, aber auch keine Sperre.
    assert ai_worker_service._freigabe_fehlt(db, user, None) is False
