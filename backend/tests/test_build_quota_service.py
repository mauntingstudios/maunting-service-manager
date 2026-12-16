"""Tests fuer den dritten Rechner: `build_quota_service`.

Zwei reale Lagen: Pass an und Pass aus (Rolle).
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Role,
    RoleFrontendBuildQuota,
    User,
)
from services import build_quota_service, pass_entitlement_service, role_service
from services.panel_settings_service import PanelSettingsService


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


def _role(db: Session, *, cpu: int = 1, memory_mb: int = 1024) -> Role:
    role = Role(name=f"build-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    db.add(
        RoleFrontendBuildQuota(
            role_id=role.id,
            max_cpu_cores=cpu,
            max_memory_mb=memory_mb,
            build_timeout_seconds=600,
            max_concurrent_builds=1,
            max_previews_per_server=2,
        )
    )
    db.flush()
    return role


def test_ohne_pass_gilt_die_rolle(db: Session, regular_user: User):
    role = _role(db, cpu=4, memory_mb=4096)
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()

    quota = build_quota_service.resolve(db, regular_user)

    assert quota.max_cpu_cores == 4
    assert quota.max_memory_mb == 4096
    assert quota.source_of("max_cpu_cores") == build_quota_service.ORIGIN_ROLES


def test_mit_pass_gilt_die_stufe(db: Session, regular_user: User):
    role = _role(db, cpu=4, memory_mb=4096)
    role_service.set_user_roles(db, regular_user, [role.id])
    db.commit()
    _set_passes(db, True)

    quota = build_quota_service.resolve(db, regular_user)
    plan = _free_plan(db)

    assert quota.max_cpu_cores == plan.frontend_max_cpu_cores
    assert quota.max_cpu_cores != 4
    assert quota.source_of("max_cpu_cores") == build_quota_service.ORIGIN_PASS


def test_rolle_gilt_nicht_bei_aktivem_pass(
    db: Session, regular_user: User
):
    _set_passes(db, True)
    role = _role(db, cpu=3, memory_mb=2048)
    role_service.set_user_roles(db, regular_user, [role.id])

    quota = build_quota_service.resolve(db, regular_user)
    plan = _free_plan(db)

    assert quota.max_cpu_cores == plan.frontend_max_cpu_cores
    assert quota.max_memory_mb == plan.frontend_max_memory_mb
    assert quota.source_of("max_cpu_cores") == build_quota_service.ORIGIN_PASS


def test_ohne_rolle_gilt_der_standard(db: Session, regular_user: User):
    quota = build_quota_service.resolve(db, regular_user)

    assert quota.max_cpu_cores == build_quota_service.DEFAULTS["max_cpu_cores"]
    assert quota.max_previews_per_server == 5


def test_owner_hat_feste_grenzen(db: Session, owner_user: User):
    quota = build_quota_service.resolve(db, owner_user)

    assert quota.max_cpu_cores == build_quota_service.OWNER_VALUES["max_cpu_cores"]
    assert quota.source_of("max_cpu_cores") == build_quota_service.ORIGIN_OWNER
