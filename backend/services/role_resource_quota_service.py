"""Backup- und Cosmetic-Kontingente je globaler Rolle (aktiv bei Pass = aus)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from models import RoleResourceQuota, User
from services import role_service


@dataclass(frozen=True)
class RoleResourceQuotaValues:
    max_backups_per_server: int | None
    max_backup_storage_mb: int | None
    max_custom_cosmetics: int | None


_UNLIMITED = RoleResourceQuotaValues(
    max_backups_per_server=None,
    max_backup_storage_mb=None,
    max_custom_cosmetics=None,
)


def _clamp_optional(value: int | None, low: int, high: int) -> int | None:
    if value is None:
        return None
    return max(low, min(high, int(value)))


def get_role_quota(db: Session, role_id: int) -> dict[str, int | None]:
    row = db.get(RoleResourceQuota, role_id)
    if row is None:
        return {
            "max_backups_per_server": None,
            "max_backup_storage_mb": None,
            "max_custom_cosmetics": None,
        }
    return {
        "max_backups_per_server": row.max_backups_per_server,
        "max_backup_storage_mb": row.max_backup_storage_mb,
        "max_custom_cosmetics": row.max_custom_cosmetics,
    }


def upsert_role_quota(
    db: Session,
    role_id: int,
    *,
    max_backups_per_server: int | None,
    max_backup_storage_mb: int | None,
    max_custom_cosmetics: int | None,
) -> RoleResourceQuota:
    row = db.get(RoleResourceQuota, role_id)
    if row is None:
        row = RoleResourceQuota(role_id=role_id)
        db.add(row)
    row.max_backups_per_server = _clamp_optional(max_backups_per_server, 1, 500)
    row.max_backup_storage_mb = _clamp_optional(max_backup_storage_mb, 0, 100_000_000)
    row.max_custom_cosmetics = _clamp_optional(max_custom_cosmetics, 0, 500)
    db.flush()
    return row


def _merge_optional_max(values: list[int | None]) -> int | None:
    if not values:
        return None
    if any(v is None for v in values):
        return None
    return max(int(v) for v in values if v is not None)


def resolve_effective_for_user(db: Session, user: User | None) -> RoleResourceQuotaValues:
    """Grosszuegigstes Backup-/Cosmetic-Kontingent aller Rollen des Users (`None` = unbegrenzt)."""
    if user is None:
        return _UNLIMITED
    role_ids = role_service.effective_user_role_ids(db, user)
    if not role_ids:
        return _UNLIMITED
    rows = (
        db.query(RoleResourceQuota)
        .filter(RoleResourceQuota.role_id.in_(list(role_ids)))
        .all()
    )
    if not rows:
        return _UNLIMITED
    # Nicht konfigurierte Rollen erhalten fuer jedes Feld effektiv None (unbegrenzt) nur,
    # wenn alle zugewiesenen Rollen unbegrenzt lassen; hier gilt: sobald eine Rolle fehlt,
    # traegt sie Standard `None` (= unbegrenzt), ausser jede Rolle besitzt eine Zeile.
    missing_role_count = max(0, len(role_ids) - len(rows))
    if missing_role_count > 0:
        return _UNLIMITED
    return RoleResourceQuotaValues(
        max_backups_per_server=_merge_optional_max([r.max_backups_per_server for r in rows]),
        max_backup_storage_mb=_merge_optional_max([r.max_backup_storage_mb for r in rows]),
        max_custom_cosmetics=_merge_optional_max([r.max_custom_cosmetics for r in rows]),
    )
