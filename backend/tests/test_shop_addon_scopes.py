"""Tests fuer Umfang, Zeitraum und Serverbindung der Shop-Add-ons.

Jedes Add-on sagt, ob es am Konto oder an einem Server haengt. KI-Kontingente
werden pro Tag oder pro Monat verkauft, nie umgerechnet. Gekaufte Extras
muessen in den beiden Rechnern ankommen.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Role,
    Server,
    ShopAddon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    User,
)
from schemas.shop import ShopAddonWrite, ShopOrderCreate
from services import (
    addon_quota_service,
    ai_quota_service,
    pass_entitlement_service,
    shop_addon_service,
    shop_order_service,
    shop_slot_service,
    storage_quota_service,
)
from services.panel_settings_service import PanelSettingsService
from services.shop_catalog_service import ShopConfigurationError

MIB = 1024 * 1024


@pytest.fixture(autouse=True)
def _pass_aus(db: Session):
    _set_passes(db, False)
    yield
    _set_passes(db, False)


def _set_passes(db: Session, enabled: bool) -> None:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    PanelSettingsService.set("passes_enabled", "true" if enabled else "false", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


def _free_plan(db: Session) -> PassPlan:
    return db.query(PassPlan).filter(PassPlan.slug == "free").one()


def _write(**overrides) -> ShopAddonWrite:
    values = {
        "slug": f"addon-{uuid4().hex[:8]}",
        "name": "Test-Add-on",
        "category": "slots",
        "price_cents": 299,
    }
    values.update(overrides)
    return ShopAddonWrite(**values)


def _server(db: Session) -> Server:
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
    )
    db.add(server)
    db.commit()
    return server


def _besitze_server(db: Session, user: User, server: Server) -> ShopEntitlement:
    """Shop-Vertrag: dieser Server gehoert diesem Konto."""
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        months=1,
        net_cents=587,
        tax_cents=112,
        gross_cents=699,
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="plan",
        game_type="minecraft",
        name="Server",
        quantity=1,
        unit_price_cents=699,
        tax_rate_percent=19,
        net_cents=587,
        tax_cents=112,
        gross_cents=699,
        slots=10,
        server_id=server.id,
    )
    db.add(item)
    db.flush()
    ent = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="server",
        label="Server",
        slots=10,
        server_id=server.id,
        status="active",
        provisioning_status="ready",
    )
    db.add(ent)
    db.commit()
    return ent


def _entitlement(
    db: Session,
    user: User,
    addon: ShopAddon,
    *,
    server: Server | None = None,
) -> ShopEntitlement:
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        months=1,
        net_cents=251,
        tax_cents=48,
        gross_cents=299,
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="addon",
        addon_id=addon.id,
        game_type=f"addon:{addon.category}",
        name=addon.name,
        quantity=1,
        unit_price_cents=299,
        tax_rate_percent=19,
        net_cents=251,
        tax_cents=48,
        gross_cents=299,
        server_id=server.id if server is not None else None,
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
        role_id=addon.role_id,
        server_id=server.id if server is not None else None,
        status="active",
    )
    db.add(entitlement)
    db.commit()
    return entitlement


def test_umfang_folgt_der_kategorie(db: Session, owner_user: User):
    server_addon = shop_addon_service.create_addon(
        db, _write(category="disk", extra_storage_mb=2048), actor_id=owner_user.id
    )
    account_addon = shop_addon_service.create_addon(
        db, _write(category="vault", extra_vault_mb=1024), actor_id=owner_user.id
    )

    assert server_addon.scope == "server"
    assert account_addon.scope == "account"


def test_falscher_umfang_wird_abgelehnt(db: Session, owner_user: User):
    with pytest.raises(ShopConfigurationError):
        shop_addon_service.create_addon(
            db,
            _write(category="slots", extra_slots=5, scope="account"),
            actor_id=owner_user.id,
        )


def test_alte_storage_zeile_steht_auf_der_legacy_liste(db: Session, owner_user: User):
    alt = ShopAddon(
        slug=f"alt-{uuid4().hex[:8]}",
        name="Alter Speicher",
        category="storage",
        price_cents=499,
        extra_storage_mb=10240,
    )
    db.add(alt)
    db.commit()

    liste = shop_addon_service.legacy_review_list(db)

    assert [addon.id for addon in liste] == [alt.id]
    assert alt.scope is None


def test_ki_tageswert_erhoeht_nur_das_tagesfenster(db: Session, regular_user: User):
    _set_passes(db, True)
    addon = shop_addon_service.create_addon(
        db,
        _write(category="ai_quota", extra_ai_tokens=100_000, ai_period="day"),
        actor_id=regular_user.id,
    )
    _entitlement(db, regular_user, addon)

    quota = ai_quota_service.resolve(db, regular_user)
    plan = _free_plan(db)

    assert quota.daily_token_limit == plan.ai_daily_token_limit + 100_000
    assert quota.monthly_token_limit == plan.ai_monthly_token_limit


def test_ki_monatswert_erhoeht_nur_das_monatsfenster(db: Session, regular_user: User):
    _set_passes(db, True)
    addon = shop_addon_service.create_addon(
        db,
        _write(category="ai_quota", extra_ai_tokens=250_000, ai_period="month"),
        actor_id=regular_user.id,
    )
    _entitlement(db, regular_user, addon)

    quota = ai_quota_service.resolve(db, regular_user)
    plan = _free_plan(db)

    assert quota.monthly_token_limit == plan.ai_monthly_token_limit + 250_000
    assert quota.daily_token_limit == plan.ai_daily_token_limit


def test_extra_tresor_erhoeht_das_konto(db: Session, regular_user: User):
    _set_passes(db, True)
    addon = shop_addon_service.create_addon(
        db, _write(category="vault", extra_vault_mb=1024), actor_id=regular_user.id
    )
    _entitlement(db, regular_user, addon)

    storage = storage_quota_service.resolve_account(
        db, regular_user, max_vault_bytes=100 * 1024 * MIB
    )
    plan = _free_plan(db)

    assert storage.vault_bytes == plan.vault_quota_mb * MIB + 1024 * MIB


def test_server_extras_zaehlen_nur_fuer_ihren_server(db: Session, regular_user: User):
    server = _server(db)
    anderer = _server(db)
    disk = shop_addon_service.create_addon(
        db, _write(category="disk", extra_storage_mb=2048), actor_id=regular_user.id
    )
    slots = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=4), actor_id=regular_user.id
    )
    backups = shop_addon_service.create_addon(
        db, _write(category="backups", extra_backups=2), actor_id=regular_user.id
    )
    for addon in (disk, slots, backups):
        _entitlement(db, regular_user, addon, server=server)

    eigen = storage_quota_service.resolve_server(db, server.id)
    fremd = storage_quota_service.resolve_server(db, anderer.id)

    assert (eigen.slots, eigen.disk_mb, eigen.backups) == (4, 2048, 2)
    assert (fremd.slots, fremd.disk_mb, fremd.backups) == (0, 0, 0)


def test_extra_slots_erhoehen_die_gebuchten_slots(db: Session, regular_user: User):
    server = _server(db)
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=regular_user.id,
        status="paid",
        months=1,
        net_cents=1000,
        tax_cents=190,
        gross_cents=1190,
    )
    db.add(order)
    db.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="plan",
        game_type="minecraft",
        name="Server",
        quantity=1,
        unit_price_cents=1190,
        tax_rate_percent=19,
        net_cents=1000,
        tax_cents=190,
        gross_cents=1190,
        slots=20,
    )
    db.add(item)
    db.flush()
    db.add(
        ShopEntitlement(
            user_id=regular_user.id,
            order_id=order.id,
            order_item_id=item.id,
            kind="server",
            label="Server",
            server_id=server.id,
            slots=20,
            status="active",
        )
    )
    addon = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=5), actor_id=regular_user.id
    )
    _entitlement(db, regular_user, addon, server=server)

    assert shop_slot_service.read_configured_slots(db, server) == 25


def test_addon_zeilen_trennen_tag_und_monat(db: Session, regular_user: User):
    tages_addon = shop_addon_service.create_addon(
        db,
        _write(category="ai_quota", extra_ai_tokens=1000, ai_period="day"),
        actor_id=regular_user.id,
    )
    monats_addon = shop_addon_service.create_addon(
        db,
        _write(category="ai_quota", extra_ai_tokens=2000, ai_period="month"),
        actor_id=regular_user.id,
    )
    _entitlement(db, regular_user, tages_addon)
    _entitlement(db, regular_user, monats_addon)

    rows = addon_quota_service.account_rows(db, regular_user.id)

    assert sum(row.extra_ai_tokens_day for row in rows) == 1000
    assert sum(row.extra_ai_tokens_month for row in rows) == 2000


def test_bestellung_traegt_den_server_mit(db: Session, regular_user: User):
    server = _server(db)
    _besitze_server(db, regular_user, server)
    addon = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=5), actor_id=regular_user.id
    )

    order = shop_order_service.create_order(
        db,
        regular_user,
        ShopOrderCreate(addon_id=addon.id, months=1, server_id=server.id),
    )
    item = db.query(ShopOrderItem).filter(ShopOrderItem.order_id == order.id).one()

    assert item.server_id == server.id


def test_fremder_server_wird_abgelehnt(db: Session, regular_user: User):
    fremder = _server(db)
    addon = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=5), actor_id=regular_user.id
    )

    with pytest.raises(shop_order_service.ShopOrderError):
        shop_order_service.create_order(
            db,
            regular_user,
            ShopOrderCreate(addon_id=addon.id, months=1, server_id=fremder.id),
        )


def test_slots_addon_zaehlt_genau_einmal(db: Session, regular_user: User):
    server = _server(db)
    _besitze_server(db, regular_user, server)

    addon = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=5), actor_id=regular_user.id
    )
    _entitlement(db, regular_user, addon, server=server)

    # Grundwert 10 aus dem Server-Vertrag, 5 aus dem Add-on — genau einmal.
    assert shop_slot_service.read_configured_slots(db, server) == 15


def test_servergebundenes_addon_ohne_server_wird_abgelehnt(
    db: Session, regular_user: User
):
    addon = shop_addon_service.create_addon(
        db, _write(category="slots", extra_slots=5), actor_id=regular_user.id
    )

    with pytest.raises(shop_order_service.ShopOrderError):
        shop_order_service.create_order(
            db, regular_user, ShopOrderCreate(addon_id=addon.id, months=1)
        )


def test_serverkategorie_ohne_rolle(db: Session, regular_user: User):
    rolle = Role(name=f"rolle-{uuid4().hex[:6]}", is_system=False)
    db.add(rolle)
    db.commit()

    with pytest.raises(ShopConfigurationError):
        shop_addon_service.create_addon(
            db,
            _write(category="slots", extra_slots=5, role_id=rolle.id),
            actor_id=regular_user.id,
        )


@pytest.mark.parametrize("mb", [1, 512, 1023])
def test_platte_unter_einer_gb_wird_abgelehnt(
    db: Session, regular_user: User, mb: int
):
    with pytest.raises(ShopConfigurationError):
        shop_addon_service.create_addon(
            db, _write(category="disk", extra_storage_mb=mb), actor_id=regular_user.id
        )


def test_alte_speicher_addons_stehen_nicht_im_katalog(
    db: Session, regular_user: User
):
    alt = shop_addon_service.create_addon(
        db, _write(category="storage", extra_storage_mb=2048), actor_id=regular_user.id
    )
    neu = shop_addon_service.create_addon(
        db, _write(category="disk", extra_storage_mb=2048), actor_id=regular_user.id
    )

    katalog = shop_addon_service.list_addons(
        db, active_only=True, exclude_legacy=True
    )

    ids = {addon.id for addon in katalog}
    assert neu.id in ids
    assert alt.id not in ids


def test_kontoaddon_mit_server_wird_abgelehnt(db: Session, regular_user: User):
    server = _server(db)
    addon = shop_addon_service.create_addon(
        db, _write(category="vault", extra_vault_mb=2048), actor_id=regular_user.id
    )

    with pytest.raises(shop_order_service.ShopOrderError):
        shop_order_service.create_order(
            db,
            regular_user,
            ShopOrderCreate(addon_id=addon.id, months=1, server_id=server.id),
        )
