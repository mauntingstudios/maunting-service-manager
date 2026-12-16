"""Tests fuer den zentralen Speicherrechner (`storage_quota_service`).

Tresor-Speicher, Projekt-Speicher und die Backup-Grenzen eines Servers. Die
Faelle sind dieselben drei Lagen wie beim KI-Rechner: Pass an, Pass aus und
Add-ons, hier zusaetzlich servergebunden.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Role,
    RoleAiProjectQuota,
    RoleVaultQuota,
    Server,
    ShopAddon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    User,
    UserPassSubscription,
)
from services import pass_entitlement_service, role_service, storage_quota_service
from services.panel_settings_service import PanelSettingsService

MIB = 1024 * 1024
GIB = 1024 * MIB
MAX_QUOTE = 100 * 1024 * GIB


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


def _role(
    db: Session,
    *,
    vault_bytes: int | None = None,
    project_mb: int | None = None,
) -> Role:
    role = Role(name=f"sp-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    if vault_bytes is not None:
        db.add(RoleVaultQuota(role_id=role.id, quota_bytes=vault_bytes))
    if project_mb is not None:
        db.add(
            RoleAiProjectQuota(
                role_id=role.id, max_projects=3, max_storage_mb=project_mb
            )
        )
    db.flush()
    return role


def _addon(
    db: Session,
    user: User,
    *,
    role: Role | None = None,
    server: Server | None = None,
    backups: int = 0,
    category: str = "backups",
) -> ShopEntitlement:
    addon = ShopAddon(
        slug=f"addon-{uuid4().hex[:8]}",
        name="Test-Add-on",
        category=category,
        price_cents=299,
        extra_backups=backups or None,
        role_id=role.id if role is not None else None,
    )
    db.add(addon)
    db.flush()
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
        game_type=f"addon:{category}",
        name=addon.name,
        quantity=1,
        unit_price_cents=299,
        tax_rate_percent=19,
        net_cents=251,
        tax_cents=48,
        gross_cents=299,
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
        server_id=server.id if server is not None else None,
        status="active",
    )
    db.add(entitlement)
    db.commit()
    return entitlement


def _server(db: Session) -> Server:
    server = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
    )
    db.add(server)
    db.commit()
    return server


def test_pass_aus_nimmt_den_hoechsten_tresorwert(db: Session, regular_user: User):
    role = _role(db, vault_bytes=2 * GIB)
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()

    storage = storage_quota_service.resolve_account(
        db, regular_user, max_vault_bytes=MAX_QUOTE
    )

    assert storage.vault_bytes == 2 * GIB
    assert storage.source_of("vault_bytes") == storage_quota_service.ORIGIN_ROLES


def test_pass_an_nimmt_die_stufe(db: Session, regular_user: User):
    _set_passes(db, True)
    role = _role(db, vault_bytes=50 * GIB)
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()
    plan = _abo(db, regular_user)

    storage = storage_quota_service.resolve_account(
        db, regular_user, max_vault_bytes=MAX_QUOTE
    )

    assert storage.vault_bytes == plan.vault_quota_mb * MIB
    assert storage.source_of("vault_bytes") == storage_quota_service.ORIGIN_PASS


def test_addon_rolle_addiert_keinen_tresor_speicher_bei_aktivem_pass(
    db: Session, regular_user: User
):
    _set_passes(db, True)
    plan = _abo(db, regular_user)
    addon_role = _role(db, vault_bytes=GIB)
    role_service.set_user_roles(db, regular_user, [addon_role.id])
    _addon(db, regular_user, role=addon_role, category="storage")

    storage = storage_quota_service.resolve_account(
        db, regular_user, max_vault_bytes=MAX_QUOTE
    )

    assert storage.vault_bytes == plan.vault_quota_mb * MIB
    assert storage.source_of("vault_bytes") == storage_quota_service.ORIGIN_PASS


def test_server_addon_addiert_backup_slots(db: Session, regular_user: User):
    _set_passes(db, True)
    server = _server(db)
    _addon(db, regular_user, server=server, backups=3)

    policy = storage_quota_service.resolve_backup_policy(db, regular_user, server.id)
    plan = _free_plan(db)

    assert policy.max_backups_per_server == plan.max_backups_per_server + 3
    # Ein Add-on an einem anderen Server zaehlt hier nicht mit.
    assert (
        storage_quota_service.resolve_backup_policy(db, regular_user, server.id + 1)
        .max_backups_per_server
        == plan.max_backups_per_server
    )


def test_auto_backup_braucht_recht_und_pass_schalter(db: Session, regular_user: User):
    from models import ServerPermission

    _set_passes(db, True)
    server = _server(db)
    db.add(
        ServerPermission(
            user_id=regular_user.id,
            server_id=server.id,
            permission_key="server.backups.auto",
        )
    )
    plan = _abo(db, regular_user)
    plan.auto_backups_enabled = False
    db.commit()

    ohne_schalter = storage_quota_service.resolve_backup_policy(
        db, regular_user, server.id
    )
    assert ohne_schalter.auto_backups_enabled is False

    plan.auto_backups_enabled = True
    db.commit()

    mit_schalter = storage_quota_service.resolve_backup_policy(
        db, regular_user, server.id
    )
    assert mit_schalter.auto_backups_enabled is True


def test_projekt_speicher_folgt_pass_und_rolle(db: Session, regular_user: User):
    role = _role(db, project_mb=512)
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()

    ohne_pass = storage_quota_service.resolve_account(db, regular_user)
    assert ohne_pass.project_storage_mb == 512

    _set_passes(db, True)
    plan = _abo(db, regular_user)
    mit_pass = storage_quota_service.resolve_account(db, regular_user)

    assert mit_pass.project_storage_mb == plan.ai_project_storage_mb
    assert mit_pass.source_of("project_storage_mb") == (
        storage_quota_service.ORIGIN_PASS
    )


def test_owner_ist_unbegrenzt(db: Session, owner_user: User):
    storage = storage_quota_service.resolve_account(
        db, owner_user, max_vault_bytes=MAX_QUOTE
    )

    assert storage.vault_bytes == MAX_QUOTE
    assert storage.project_storage_mb == 0
    assert storage.source_of("vault_bytes") == storage_quota_service.ORIGIN_OWNER
