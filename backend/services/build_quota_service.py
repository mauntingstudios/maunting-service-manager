"""Der Build-Rechner: CPU, Speicher und Grenzen der Frontend-Builds.

Dritter Rechner nach demselben Muster wie `ai_quota_service` und
`storage_quota_service` (Maik, 14.12.2026):

1. Owner: freie Grenzen.
2. Grundwert: **Pass an** -> Pass-Stufe. **Pass aus** -> hoechster Rollenwert;
   ohne Rolle gilt der Standard.
3. Add-ons addieren. Eine Add-on-Rolle zaehlt genau einmal: bei aktivem Pass
   hier, ohne Pass ueber die Rolle selbst.
4. Ein leeres Feld einer Add-on-Rolle gibt nichts dazu.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from models import RoleFrontendBuildQuota, User
from services import addon_quota_service, role_service

ORIGIN_OWNER = "owner"
ORIGIN_PASS = "pass"
ORIGIN_ROLES = "roles"
ORIGIN_NONE = "none"
ORIGIN_ADDONS = "addons"

FIELDS = (
    "max_cpu_cores",
    "max_memory_mb",
    "build_timeout_seconds",
    "max_concurrent_builds",
    "max_previews_per_server",
)

_PLAN_FIELDS = {
    "max_cpu_cores": "frontend_max_cpu_cores",
    "max_memory_mb": "frontend_max_memory_mb",
    "build_timeout_seconds": "frontend_build_timeout_seconds",
    "max_concurrent_builds": "frontend_max_concurrent_builds",
    "max_previews_per_server": "frontend_max_previews_per_server",
}

#: Standard ohne Pass und ohne gepflegte Rolle (wie `BuildQuota()` vorher).
DEFAULTS = {
    "max_cpu_cores": 2,
    "max_memory_mb": 2048,
    "build_timeout_seconds": 900,
    "max_concurrent_builds": 1,
    "max_previews_per_server": 5,
}

#: Grenzen des Owner-Kontos, wie sie vorher fest in `frontend_deploy_service`
#: standen.
OWNER_VALUES = {
    "max_cpu_cores": 8,
    "max_memory_mb": 16384,
    "build_timeout_seconds": 1800,
    "max_concurrent_builds": 10,
    "max_previews_per_server": 50,
}


@dataclass(frozen=True)
class BuildQuota:
    """Gueltige Build-Grenzen samt Herkunft."""

    max_cpu_cores: int = DEFAULTS["max_cpu_cores"]
    max_memory_mb: int = DEFAULTS["max_memory_mb"]
    build_timeout_seconds: int = DEFAULTS["build_timeout_seconds"]
    max_concurrent_builds: int = DEFAULTS["max_concurrent_builds"]
    max_previews_per_server: int = DEFAULTS["max_previews_per_server"]
    sources: dict[str, str] = field(default_factory=dict)

    def source_of(self, field_name: str) -> str:
        return self.sources.get(field_name, ORIGIN_NONE)


def _role_rows(db: Session, role_ids: list[int]) -> list[RoleFrontendBuildQuota]:
    if not role_ids:
        return []
    return (
        db.query(RoleFrontendBuildQuota)
        .filter(RoleFrontendBuildQuota.role_id.in_(list(role_ids)))
        .all()
    )


def _role_max(rows: list[RoleFrontendBuildQuota], field_name: str) -> int:
    return max(int(getattr(row, field_name)) for row in rows)


def _addon_sum(rows: list[RoleFrontendBuildQuota], field_name: str) -> int:
    return sum(int(getattr(row, field_name) or 0) for row in rows)


def resolve(db: Session, user: User | None) -> BuildQuota:
    """Die gueltigen Build-Grenzen dieses Kontos, mit Herkunft je Wert."""
    if user is None:
        return BuildQuota(sources={name: ORIGIN_NONE for name in FIELDS})
    if getattr(user, "is_owner", False):
        return BuildQuota(
            **OWNER_VALUES, sources={name: ORIGIN_OWNER for name in FIELDS}
        )

    from services import pass_entitlement_service

    plan = pass_entitlement_service.get_effective_pass_plan(db, user)
    addon_role_ids = set(
        addon_quota_service.role_ids(addon_quota_service.account_rows(db, user.id))
    )

    if plan is not None:
        origin = ORIGIN_PASS
        base = {name: int(getattr(plan, attr)) for name, attr in _PLAN_FIELDS.items()}
        addon_rows = _role_rows(db, sorted(addon_role_ids))
    else:
        origin = ORIGIN_ROLES
        rows = _role_rows(db, role_service.effective_user_role_ids(db, user))
        base = (
            {name: _role_max(rows, name) for name in FIELDS} if rows else dict(DEFAULTS)
        )
        # Ohne Pass steckt die Add-on-Rolle schon in den Rollen.
        addon_rows = []

    values: dict[str, int] = {}
    sources: dict[str, str] = {}
    for name in FIELDS:
        bonus = _addon_sum(addon_rows, name)
        values[name] = max(1, base[name] + bonus)
        sources[name] = f"{origin}+{ORIGIN_ADDONS}" if bonus > 0 else origin

    return BuildQuota(**values, sources=sources)
