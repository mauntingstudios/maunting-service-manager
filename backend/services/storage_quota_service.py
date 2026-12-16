"""Der eine Speicherrechner: Tresor, Projekt-Speicher und Backup-Grenzen.

Alle Speichermengen eines Kontos und die Backup-Grenzen eines Servers kommen
aus dieser Datei. Kein anderer Dienst rechnet sie selbst aus:

- ``resolve_account``: Tresor-Speicher (Konto) und KI-Projekt-Speicher (Konto).
- ``resolve_backup_policy``: Backup-Slots und Backup-Speicher eines Servers.
- ``used_backup_storage_mb``: der belegte Backup-Speicher eines Kontos.

Die Reihenfolge ist dieselbe wie im KI-Rechner (`ai_quota_service`):

1. Owner: unbegrenzt.
2. Grundwert: **Pass an** -> Pass-Stufe. **Pass aus** -> hoechster Rollenwert.
3. Add-ons kommen additiv dazu. Servergebundene Add-ons gelten nur fuer ihren
   Server; kontoweite Add-ons fuer das ganze Konto.
4. Add-on-Rollen liefern bei aktivem Pass nur Berechtigungen, keine
   Speichermengen; ohne Pass stecken sie schon in den Rollen.
5. Ein voller Speicher heisst **kein Upload**, nie Datenverlust. Der Deckel
   greift beim Schreiben (`vault_blob_service`), nicht beim Lesen.

Lesarten der Zahlen, die aus der Zeit vor dem Pass stammen und bleiben:

- Tresor-Speicher: ``0`` heisst gesperrt; ein Deckel ist der einzige
  "unbegrenzt"-Zustand und kommt vom Aufrufer (``max_vault_bytes``).
- Projekt-Speicher: ``0`` heisst unbegrenzt.
- Backup-Slots: ``None`` heisst unbegrenzt.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models import (
    Backup,
    RoleAiProjectQuota,
    RoleVaultQuota,
    ShopEntitlement,
    User,
)
from services import addon_quota_service, role_service

BYTES_PER_MB = 1024 * 1024

ORIGIN_OWNER = "owner"
ORIGIN_PASS = "pass"
ORIGIN_ROLES = "roles"
ORIGIN_NONE = "none"
ORIGIN_ADDONS = "addons"

#: Projekt-Speicher, wenn weder Pass noch Rolle etwas hinterlegt hat.
DEFAULT_PROJECT_STORAGE_MB = 256


@dataclass(frozen=True)
class AccountStorage:
    """Speicher eines Kontos samt Herkunft."""

    #: Tresor-Speicher in Bytes; ``0`` heisst gesperrt.
    vault_bytes: int
    #: KI-Projekt-Speicher in MB; ``0`` heisst unbegrenzt.
    project_storage_mb: int
    sources: dict[str, str] = field(default_factory=dict)

    def source_of(self, field_name: str) -> str:
        return self.sources.get(field_name, ORIGIN_NONE)


@dataclass(frozen=True)
class ServerQuota:
    """Servergebundene Zusatzmengen eines Servers (nur Add-ons)."""

    slots: int
    disk_mb: int
    backups: int
    sources: dict[str, str] = field(default_factory=dict)

    def source_of(self, field_name: str) -> str:
        return self.sources.get(field_name, ORIGIN_NONE)


@dataclass(frozen=True)
class BackupPolicy:
    """Backup-Grenzen eines Servers.

    Der Name ``BackupPassPolicy`` aus `pass_entitlement_service` zeigt auf
    diese Klasse; die Router importieren weiterhin nur die Pruef-Funktionen.
    """

    unlimited: bool
    max_backups_per_server: int | None
    max_backup_storage_mb: int | None
    auto_backups_enabled: bool


def _role_vault_bytes(db: Session, role_ids: list[int]) -> int:
    """Hoechster Tresor-Speicher der Rollen; ohne Zeile gibt es keinen Speicher."""
    if not role_ids:
        return 0
    highest = db.scalar(
        select(func.max(RoleVaultQuota.quota_bytes)).where(
            RoleVaultQuota.role_id.in_(list(role_ids))
        )
    )
    return max(0, int(highest or 0))


def _role_project_storage_mb(db: Session, role_ids: list[int]) -> int:
    """Projekt-Speicher der Rollen; ohne gepflegte Rolle gilt der Standard."""
    if not role_ids:
        return DEFAULT_PROJECT_STORAGE_MB
    rows = (
        db.query(RoleAiProjectQuota)
        .filter(RoleAiProjectQuota.role_id.in_(list(role_ids)))
        .all()
    )
    if not rows:
        return DEFAULT_PROJECT_STORAGE_MB
    values = [int(row.max_storage_mb) for row in rows]
    return 0 if any(value == 0 for value in values) else max(values)


def resolve_account(
    db: Session,
    user: User | None,
    *,
    max_vault_bytes: int | None = None,
) -> AccountStorage:
    """Tresor- und Projekt-Speicher dieses Kontos, mit Herkunft je Wert.

    ``max_vault_bytes`` ist der Deckel, den der Aufrufer fuer "unbegrenzt"
    haelt (im Tresor ``vault_blob_service.MAX_QUOTE``). Ohne Angabe bleibt ein
    unbegrenzter Wert bei ``0``, also gesperrt — lieber zu wenig als zu viel.
    """
    if user is None:
        return AccountStorage(
            vault_bytes=0,
            project_storage_mb=DEFAULT_PROJECT_STORAGE_MB,
            sources={"vault_bytes": ORIGIN_NONE, "project_storage_mb": ORIGIN_NONE},
        )
    if getattr(user, "is_owner", False):
        return AccountStorage(
            vault_bytes=max_vault_bytes if max_vault_bytes is not None else 0,
            project_storage_mb=0,
            sources={"vault_bytes": ORIGIN_OWNER, "project_storage_mb": ORIGIN_OWNER},
        )

    from services import pass_entitlement_service

    plan = pass_entitlement_service.get_effective_pass_plan(db, user)
    addon_rows = addon_quota_service.account_rows(db, user.id)
    # Gekaufte Tresor-MB gelten immer; eine Add-on-Rolle liefert keine Mengen,
    # weder bei aktivem Pass noch ohne (dort steckt sie schon in den Rollen).
    addon_vault = sum(row.extra_vault_mb for row in addon_rows) * BYTES_PER_MB

    if plan is not None:
        origin = ORIGIN_PASS
        if plan.vault_quota_mb is None:
            vault_bytes = max_vault_bytes if max_vault_bytes is not None else 0
        else:
            vault_bytes = max(0, int(plan.vault_quota_mb)) * BYTES_PER_MB
        project_storage_mb = (
            0
            if plan.ai_project_storage_mb is None
            else max(0, int(plan.ai_project_storage_mb))
        )
    else:
        origin = ORIGIN_ROLES
        role_ids = role_service.effective_user_role_ids(db, user)
        vault_bytes = _role_vault_bytes(db, role_ids)
        project_storage_mb = _role_project_storage_mb(db, role_ids)

    vault_bytes += addon_vault
    if max_vault_bytes is not None:
        vault_bytes = min(vault_bytes, max_vault_bytes)

    return AccountStorage(
        vault_bytes=vault_bytes,
        project_storage_mb=project_storage_mb,
        sources={
            "vault_bytes": f"{origin}+{ORIGIN_ADDONS}" if addon_vault else origin,
            "project_storage_mb": origin,
        },
    )


def resolve_server(db: Session, server_id: int) -> ServerQuota:
    """Was dieser Server an Slots, Platte und Backups dazugekauft hat.

    Nur Add-ons mit ``server_id`` zaehlen. Die Werte des Server-Tarifs selbst
    stehen am Entitlement und bleiben dort.
    """
    rows = addon_quota_service.server_rows(db, server_id)
    slots = sum(row.extra_slots for row in rows)
    disk_mb = sum(row.extra_storage_mb for row in rows)
    backups = sum(row.extra_backups for row in rows)
    return ServerQuota(
        slots=slots,
        disk_mb=disk_mb,
        backups=backups,
        sources={
            name: (ORIGIN_ADDONS if value > 0 else ORIGIN_NONE)
            for name, value in (
                ("slots", slots),
                ("disk_mb", disk_mb),
                ("backups", backups),
            )
        },
    )


def resolve_backup_policy(
    db: Session,
    user: User | None,
    server_id: int,
) -> BackupPolicy:
    """Backup-Grenzen eines Servers: Pass-Stufe plus Server-Add-on.

    Der Pass ist kontoweit, die Extra-Backups sind pro Server (Maik,
    14.12.2026). Darum wird hier je Server gerechnet und nicht je Konto.
    """
    if user is not None and getattr(user, "is_owner", False):
        return BackupPolicy(
            unlimited=True,
            max_backups_per_server=None,
            max_backup_storage_mb=None,
            auto_backups_enabled=True,
        )

    from services import pass_entitlement_service, permission_service, role_resource_quota_service

    can_auto = user is not None and permission_service.has_server_permission(
        db, user, server_id, "server.backups.auto"
    )
    plan = pass_entitlement_service.get_effective_pass_plan(db, user)
    extra_backups = resolve_server(db, server_id).backups
    if plan is None:
        # Pass aus: Backup-Mengen kommen aus der Rolle; das Ob kommt aus server.backups.auto.
        rq = role_resource_quota_service.resolve_effective_for_user(db, user)
        slots = (
            None
            if rq.max_backups_per_server is None
            else max(0, int(rq.max_backups_per_server)) + extra_backups
        )
        return BackupPolicy(
            unlimited=False,
            max_backups_per_server=slots,
            max_backup_storage_mb=rq.max_backup_storage_mb,
            auto_backups_enabled=can_auto,
        )

    slots = (
        None
        if plan.max_backups_per_server is None
        else max(0, int(plan.max_backups_per_server)) + extra_backups
    )
    return BackupPolicy(
        unlimited=False,
        max_backups_per_server=slots,
        max_backup_storage_mb=plan.max_backup_storage_mb,
        auto_backups_enabled=can_auto and bool(plan.auto_backups_enabled),
    )


def used_backup_storage_mb(db: Session, user_id: int, server_id: int) -> int:
    """Belegter Backup-Speicher des Kontos in MB, inklusive dieses Servers.

    Gezaehlt werden die Server, fuer die das Konto eine Shop-Freischaltung hat,
    und der geprueften Server selbst. Server ohne Shop-Freischaltung zaehlen
    weiterhin nicht mit; das ist der Stand vor dem Pass.
    """
    server_ids = [
        int(sid)
        for (sid,) in db.query(ShopEntitlement.server_id)
        .filter(
            ShopEntitlement.user_id == user_id,
            ShopEntitlement.kind == "server",
            ShopEntitlement.status == "active",
            ShopEntitlement.server_id.isnot(None),
        )
        .all()
    ]
    if server_id not in server_ids:
        server_ids.append(server_id)
    used_mb = db.scalar(
        select(func.coalesce(func.sum(Backup.size_mb), 0)).where(
            Backup.server_id.in_(server_ids)
        )
    )
    return int(used_mb or 0)
