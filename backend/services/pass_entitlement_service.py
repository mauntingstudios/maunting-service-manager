"""Zentrale Anspruchsprüfung (Single Source of Truth) für das Konto-Abo-Pass-System.

Trennt bei aktiviertem Pass-System sauber zwischen Rollen (nur Berechtigungen)
und der aktiven Pass-Stufe eines Kontos (KI-Kontingente, Speicher, Backups,
Lifetime-Server-Slots, Team-Limits und Kosmetik-Rechte). Ist das Pass-System
deaktiviert, liefert `get_effective_pass_plan` `None`, sodass bestehende
Rollen-Kontingente unverändert als Fallback greifen.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models import (
    AiProvider,
    Backup,
    CosmeticItem,
    PassPlan,
    Server,
    ShopEntitlement,
    ShopSubscription,
    User,
    UserCosmetic,
    UserPassSubscription,
)
from services import ai_provider_service, audit_service, branding_service
from services._pass_errors import PassForbiddenError
from services.panel_settings_service import PanelSettingsService, passes_enabled


_log = logging.getLogger("msm.pass_entitlements")

_BYTES_PER_MB = 1024 * 1024
_ACTIVE_LIFETIME_STATUSES = ("running", "installing", "updating")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class BackupPassPolicy:
    unlimited: bool
    max_backups_per_server: int | None
    max_backup_storage_mb: int | None
    auto_backups_enabled: bool


def is_passes_enabled(db: Session | None = None) -> bool:
    return passes_enabled(db)


def pass_brand_name(db: Session | None = None) -> str:
    """Whitelabel-Name des Passes: ersetzt ausschließlich `Maunting` durch den Markennamen."""
    all_db = PanelSettingsService.get_all(db=db) if db is not None else None
    return branding_service.get_default_pass_name(all_db)


def _default_plan_specs() -> list[dict[str, Any]]:
    return [
        {
            "slug": "free",
            "name": "Free",
            "tagline": "Solide Grundausstattung für deinen Start",
            "description": "Kostenloser Basistarif für jedes Konto mit festem Einstiegs-Kontingent.",
            "accent_color": "#64748b",
            "badge_label": None,
            "sort_order": 0,
            "is_default_free": True,
            "is_featured": False,
            "active": True,
            "monthly_price_cents": 0,
            "yearly_price_cents": None,
            "currency": "EUR",
            "tax_rate_percent": 19,
            "ai_five_hour_token_limit": 25_000,
            "ai_daily_token_limit": 60_000,
            "ai_weekly_token_limit": 200_000,
            "ai_monthly_token_limit": 500_000,
            "ai_monthly_realtime_minutes_limit": 10,
            "ai_monthly_dictation_minutes_limit": 20,
            "ai_max_reasoning_effort": 1,
            "ai_max_memory_entries": 50,
            "ai_max_attachment_storage_mb": 64,
            "ai_router_only": True,
            "ai_soft_cap_downgrade": True,
            "ai_allow_all_models": True,
            "ai_allowed_models_json": None,
            "vault_quota_mb": 128,
            "ai_max_projects": 2,
            "ai_project_storage_mb": 128,
            "frontend_max_cpu_cores": 2,
            "frontend_max_memory_mb": 2048,
            "frontend_build_timeout_seconds": 600,
            "frontend_max_concurrent_builds": 1,
            "frontend_max_previews_per_server": 2,
            "max_backups_per_server": 2,
            "max_backup_storage_mb": 5_120,
            "auto_backups_enabled": False,
            "max_active_lifetime_servers": 1,
            "max_teams_owned": 2,
            "max_team_members": 5,
            "can_use_animated_cosmetics": False,
            "can_upload_custom_cosmetics": False,
            "max_custom_cosmetics": 0,
            "includes_catalog_cosmetics": False,
            "profile_badge_text": None,
            "feature_flags_json": None,
        },
        {
            "slug": "plus",
            "name": "Plus",
            "tagline": "Mehr KI-Spielraum, Auto-Backups und eigene Profil-Grafiken",
            "description": "Ideal für aktive Server-Betreiber mit automatischen Backups und eigenem Profil-Design.",
            "accent_color": "#06b6d4",
            "badge_label": "Plus",
            "sort_order": 1,
            "is_default_free": False,
            "is_featured": False,
            "active": True,
            "monthly_price_cents": 499,
            "yearly_price_cents": 4990,
            "currency": "EUR",
            "tax_rate_percent": 19,
            "ai_five_hour_token_limit": 80_000,
            "ai_daily_token_limit": 200_000,
            "ai_weekly_token_limit": 700_000,
            "ai_monthly_token_limit": 2_000_000,
            "ai_monthly_realtime_minutes_limit": 45,
            "ai_monthly_dictation_minutes_limit": 90,
            "ai_max_reasoning_effort": 2,
            "ai_max_memory_entries": 150,
            "ai_max_attachment_storage_mb": 256,
            "ai_router_only": False,
            "ai_soft_cap_downgrade": True,
            "ai_allow_all_models": True,
            "ai_allowed_models_json": None,
            "vault_quota_mb": 1024,
            "ai_max_projects": 5,
            "ai_project_storage_mb": 512,
            "frontend_max_cpu_cores": 2,
            "frontend_max_memory_mb": 4096,
            "frontend_build_timeout_seconds": 900,
            "frontend_max_concurrent_builds": 2,
            "frontend_max_previews_per_server": 5,
            "max_backups_per_server": 5,
            "max_backup_storage_mb": 51_200,
            "auto_backups_enabled": True,
            "max_active_lifetime_servers": 3,
            "max_teams_owned": 5,
            "max_team_members": 15,
            "can_use_animated_cosmetics": True,
            "can_upload_custom_cosmetics": True,
            "max_custom_cosmetics": 5,
            "includes_catalog_cosmetics": False,
            "profile_badge_text": "Plus",
            "feature_flags_json": None,
        },
        {
            "slug": "pro",
            "name": "Pro",
            "tagline": "Beliebt für Communities, große KI-Budgets & volle Kosmetik",
            "description": "Großes KI-Kontingent, automatische Backups mit bis zu 15 Slots und kompletter Katalog.",
            "accent_color": "#10b981",
            "badge_label": "Empfohlen",
            "sort_order": 2,
            "is_default_free": False,
            "is_featured": True,
            "active": True,
            "monthly_price_cents": 999,
            "yearly_price_cents": 9990,
            "currency": "EUR",
            "tax_rate_percent": 19,
            "ai_five_hour_token_limit": 200_000,
            "ai_daily_token_limit": 500_000,
            "ai_weekly_token_limit": 2_000_000,
            "ai_monthly_token_limit": 6_000_000,
            "ai_monthly_realtime_minutes_limit": 120,
            "ai_monthly_dictation_minutes_limit": 240,
            "ai_max_reasoning_effort": 3,
            "ai_max_memory_entries": 400,
            "ai_max_attachment_storage_mb": 1024,
            "ai_router_only": False,
            "ai_soft_cap_downgrade": True,
            "ai_allow_all_models": True,
            "ai_allowed_models_json": None,
            "vault_quota_mb": 4096,
            "ai_max_projects": 15,
            "ai_project_storage_mb": 2048,
            "frontend_max_cpu_cores": 4,
            "frontend_max_memory_mb": 8192,
            "frontend_build_timeout_seconds": 1200,
            "frontend_max_concurrent_builds": 3,
            "frontend_max_previews_per_server": 10,
            "max_backups_per_server": 15,
            "max_backup_storage_mb": 256_000,
            "auto_backups_enabled": True,
            "max_active_lifetime_servers": 8,
            "max_teams_owned": 10,
            "max_team_members": 40,
            "can_use_animated_cosmetics": True,
            "can_upload_custom_cosmetics": True,
            "max_custom_cosmetics": 15,
            "includes_catalog_cosmetics": True,
            "profile_badge_text": "Pro",
            "feature_flags_json": None,
        },
        {
            "slug": "max",
            "name": "Max",
            "tagline": "Maximale Freiheit für Power-User & große Netzwerke",
            "description": "Höchstes KI-Kontingent, unbegrenzte Lifetime-Server-Slots und volle Ressourcen.",
            "accent_color": "#8b5cf6",
            "badge_label": "Max",
            "sort_order": 3,
            "is_default_free": False,
            "is_featured": False,
            "active": True,
            "monthly_price_cents": 1499,
            "yearly_price_cents": 14990,
            "currency": "EUR",
            "tax_rate_percent": 19,
            "ai_five_hour_token_limit": 500_000,
            "ai_daily_token_limit": 1_500_000,
            "ai_weekly_token_limit": 5_000_000,
            "ai_monthly_token_limit": 15_000_000,
            "ai_monthly_realtime_minutes_limit": 300,
            "ai_monthly_dictation_minutes_limit": 600,
            "ai_max_reasoning_effort": 4,
            "ai_max_memory_entries": 1000,
            "ai_max_attachment_storage_mb": 4096,
            "ai_router_only": False,
            "ai_soft_cap_downgrade": True,
            "ai_allow_all_models": True,
            "ai_allowed_models_json": None,
            "vault_quota_mb": 10_240,
            "ai_max_projects": 0,
            "ai_project_storage_mb": 0,
            "frontend_max_cpu_cores": 6,
            "frontend_max_memory_mb": 12288,
            "frontend_build_timeout_seconds": 1800,
            "frontend_max_concurrent_builds": 5,
            "frontend_max_previews_per_server": 25,
            "max_backups_per_server": 50,
            "max_backup_storage_mb": 1_024_000,
            "auto_backups_enabled": True,
            "max_active_lifetime_servers": None,
            "max_teams_owned": None,
            "max_team_members": None,
            "can_use_animated_cosmetics": True,
            "can_upload_custom_cosmetics": True,
            "max_custom_cosmetics": 50,
            "includes_catalog_cosmetics": True,
            "profile_badge_text": "Max",
            "feature_flags_json": None,
        },
    ]


def ensure_default_pass_plans(db: Session, *, restore_missing: bool = False) -> list[PassPlan]:
    """Legt fehlende Standard-Pass-Stufen idempotent an (ohne bestehende Werte zu überschreiben)."""
    existing = db.query(PassPlan).order_by(PassPlan.sort_order.asc(), PassPlan.id.asc()).all()
    if existing and not restore_missing:
        return existing

    existing_slugs = {p.slug for p in existing}
    has_default_free = any(p.is_default_free for p in existing)
    added = False
    for spec in _default_plan_specs():
        if spec["slug"] in existing_slugs:
            continue
        payload = dict(spec)
        if payload["is_default_free"] and has_default_free:
            payload["is_default_free"] = False
        plan = PassPlan(**payload)
        db.add(plan)
        if plan.is_default_free:
            has_default_free = True
        added = True
    if added:
        db.flush()
    return (
        db.query(PassPlan)
        .order_by(PassPlan.sort_order.asc(), PassPlan.id.asc())
        .all()
    )


def get_default_free_plan(db: Session) -> PassPlan:
    plan = (
        db.query(PassPlan)
        .filter(PassPlan.is_default_free.is_(True))
        .order_by(PassPlan.id.asc())
        .first()
    )
    if plan is not None:
        return plan
    plans = ensure_default_pass_plans(db, restore_missing=True)
    for item in plans:
        if item.is_default_free:
            return item
    return plans[0]


def get_active_subscription(
    db: Session,
    user_id: int,
    *,
    now: datetime | None = None,
) -> UserPassSubscription | None:
    """Liefert die aktuell wirksame Pass-Mitgliedschaft eines Nutzers oder `None`."""
    jetzt = now or _now()
    sub = (
        db.query(UserPassSubscription)
        .filter(
            UserPassSubscription.user_id == user_id,
            UserPassSubscription.status.in_(("active", "past_due")),
        )
        .order_by(UserPassSubscription.id.desc())
        .first()
    )
    if sub is None:
        return None
    end = _utc(sub.current_period_end)
    if end is not None and end <= jetzt and sub.status == "active":
        return None
    if sub.plan is None or not sub.plan.active:
        return None
    return sub


def get_effective_pass_plan(
    db: Session,
    user: User | None,
    *,
    ignore_owner_bypass: bool = False,
) -> PassPlan | None:
    """Liefert die maßgebliche Pass-Stufe oder `None` (Pass aus, Owner-Bypass oder noch keine Stufen konfiguriert)."""
    if user is None:
        return None
    if not is_passes_enabled(db):
        return None
    if not ignore_owner_bypass and getattr(user, "is_owner", False):
        return None
    if db.query(PassPlan.id).first() is None:
        return None
    sub = get_active_subscription(db, user.id)
    if sub is not None and sub.plan is not None and sub.plan.active:
        return sub.plan
    return (
        db.query(PassPlan)
        .filter(PassPlan.is_default_free.is_(True), PassPlan.active.is_(True))
        .order_by(PassPlan.id.asc())
        .first()
    ) or (
        db.query(PassPlan)
        .filter(PassPlan.is_default_free.is_(True))
        .order_by(PassPlan.id.asc())
        .first()
    )


def resolve_ai_limits_from_plan(plan: PassPlan):
    from services.ai_limit_service import EffectiveAiLimits

    return EffectiveAiLimits(
        five_hour_token_limit=plan.ai_five_hour_token_limit,
        daily_token_limit=plan.ai_daily_token_limit,
        weekly_token_limit=plan.ai_weekly_token_limit,
        monthly_token_limit=plan.ai_monthly_token_limit,
        monthly_realtime_minutes_limit=plan.ai_monthly_realtime_minutes_limit,
        monthly_dictation_minutes_limit=plan.ai_monthly_dictation_minutes_limit,
        max_reasoning_effort=plan.ai_max_reasoning_effort,
        max_memory_entries=plan.ai_max_memory_entries,
        max_attachment_storage_mb=plan.ai_max_attachment_storage_mb,
        router_only=bool(plan.ai_router_only),
        soft_cap_downgrade=bool(plan.ai_soft_cap_downgrade),
    )


def resolve_allowed_models_from_plan(
    db: Session,
    plan: PassPlan,
) -> dict[int, set[str]] | None:
    """Ermittelt erlaubte Provider/Modelle der Pass-Stufe (`None` = unbeschränkt)."""
    if plan.ai_allow_all_models:
        return None
    if not plan.ai_allowed_models_json:
        return {}
    try:
        raw = json.loads(plan.ai_allowed_models_json)
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}

    result: dict[int, set[str]] = {}
    for raw_pid, raw_models in raw.items():
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError):
            continue
        provider = db.get(AiProvider, pid)
        if provider is None or not provider.enabled or not ai_provider_service.fuer_chat(provider):
            continue
        prov_allow_all = bool(getattr(provider, "allow_all_models", False))
        prov_models = set(ai_provider_service.freigegebene_modelle(provider))
        if raw_models == "*" or raw_models == ["*"]:
            if prov_allow_all:
                result[pid] = set(prov_models) | {"*"}
            elif prov_models:
                result[pid] = set(prov_models)
        elif isinstance(raw_models, list):
            wanted = {str(m).strip() for m in raw_models if isinstance(m, str) and m.strip()}
            allowed = wanted if prov_allow_all else (wanted & prov_models)
            if allowed:
                result[pid] = allowed
    return result


def resolve_vault_quota_bytes_from_plan(plan: PassPlan, *, max_quote: int) -> int:
    if plan.vault_quota_mb is None:
        return max_quote
    return max(0, min(max_quote, int(plan.vault_quota_mb) * _BYTES_PER_MB))


def resolve_ai_project_quota_from_pass(plan: PassPlan) -> dict[str, object]:
    max_projects = 0 if plan.ai_max_projects is None else max(0, int(plan.ai_max_projects))
    storage_mb = 0 if plan.ai_project_storage_mb is None else max(0, int(plan.ai_project_storage_mb))
    max_storage_bytes = 0 if storage_mb == 0 else storage_mb * _BYTES_PER_MB
    return {
        "max_projects": max_projects,
        "max_storage_mb": storage_mb,
        "max_storage_bytes": max_storage_bytes,
        "unlimited_projects": max_projects == 0,
        "unlimited_storage": storage_mb == 0,
    }


def resolve_frontend_build_quota_from_pass(plan: PassPlan):
    from services.frontend_deploy_service import BuildQuota

    return BuildQuota(
        max_cpu_cores=max(1, int(plan.frontend_max_cpu_cores or 2)),
        max_memory_mb=max(512, int(plan.frontend_max_memory_mb or 2048)),
        build_timeout_seconds=max(60, int(plan.frontend_build_timeout_seconds or 900)),
        max_concurrent_builds=max(1, int(plan.frontend_max_concurrent_builds or 1)),
        max_previews_per_server=max(1, int(plan.frontend_max_previews_per_server or 5)),
    )


def resolve_backup_policy_for_user(db: Session, user: User | None) -> BackupPassPolicy:
    plan = get_effective_pass_plan(db, user)
    if plan is None:
        return BackupPassPolicy(
            unlimited=True,
            max_backups_per_server=None,
            max_backup_storage_mb=None,
            auto_backups_enabled=True,
        )
    return BackupPassPolicy(
        unlimited=False,
        max_backups_per_server=plan.max_backups_per_server,
        max_backup_storage_mb=plan.max_backup_storage_mb,
        auto_backups_enabled=bool(plan.auto_backups_enabled),
    )


def check_backup_creation_allowed(db: Session, user: User | None, server_id: int) -> None:
    """Prüft Slot- und Backup-Speicher-Limits vor dem Erstellen einer neuen Sicherung."""
    policy = resolve_backup_policy_for_user(db, user)
    if policy.unlimited:
        return
    if policy.max_backups_per_server is not None:
        existing_count = int(
            db.scalar(
                select(func.count(Backup.id)).where(Backup.server_id == server_id)
            )
            or 0
        )
        if existing_count >= policy.max_backups_per_server:
            raise PassForbiddenError(
                f"Backup-Limit erreicht ({existing_count}/{policy.max_backups_per_server} Slots für diesen Server). "
                f"Lösche ein altes Backup oder upgrade deinen {pass_brand_name(db)}."
            )
    if policy.max_backup_storage_mb is not None and user is not None:
        server_ids = [
            sid
            for (sid,) in db.query(ShopEntitlement.server_id)
            .filter(
                ShopEntitlement.user_id == user.id,
                ShopEntitlement.kind == "server",
                ShopEntitlement.status == "active",
                ShopEntitlement.server_id.isnot(None),
            )
            .all()
        ]
        if server_id not in server_ids:
            server_ids.append(server_id)
        used_mb = int(
            db.scalar(
                select(func.coalesce(func.sum(Backup.size_mb), 0)).where(
                    Backup.server_id.in_(server_ids)
                )
            )
            or 0
        )
        if used_mb >= policy.max_backup_storage_mb:
            raise PassForbiddenError(
                f"Backup-Speicherlimit erreicht ({used_mb} / {policy.max_backup_storage_mb} MB). "
                f"Upgrade deinen {pass_brand_name(db)}, um weitere Backups anzulegen."
            )


def check_backup_settings_allowed(
    db: Session,
    user: User | None,
    *,
    backup_on_start: bool | None,
    interval_hours: int | None,
    retention_count: int | None,
) -> int | None:
    """Validiert automatische Backups und Aufbewahrungs-Slots gegen die Pass-Stufe."""
    policy = resolve_backup_policy_for_user(db, user)
    if policy.unlimited:
        return retention_count
    if not policy.auto_backups_enabled:
        if backup_on_start is True or (interval_hours is not None and interval_hours > 0):
            raise PassForbiddenError(
                f"Automatische Backups sind in deiner aktuellen {pass_brand_name(db)}-Stufe nicht enthalten."
            )
    if (
        retention_count is not None
        and policy.max_backups_per_server is not None
        and retention_count > policy.max_backups_per_server
    ):
        raise PassForbiddenError(
            f"Deine aktuelle {pass_brand_name(db)}-Stufe erlaubt maximal "
            f"{policy.max_backups_per_server} Backup-Slots pro Server."
        )
    return retention_count


def _lifetime_server_ids_for_user(db: Session, user_id: int) -> list[int]:
    rows = (
        db.query(ShopEntitlement.server_id)
        .join(
            ShopSubscription,
            ShopSubscription.order_item_id == ShopEntitlement.order_item_id,
        )
        .filter(
            ShopEntitlement.user_id == user_id,
            ShopEntitlement.kind == "server",
            ShopEntitlement.status == "active",
            ShopEntitlement.server_id.isnot(None),
            ShopSubscription.billing_mode == "lifetime",
        )
        .all()
    )
    return sorted({int(sid) for (sid,) in rows if sid is not None})


def _lifetime_owner_user_id_for_server(db: Session, server_id: int) -> int | None:
    row = (
        db.query(ShopEntitlement.user_id)
        .join(
            ShopSubscription,
            ShopSubscription.order_item_id == ShopEntitlement.order_item_id,
        )
        .filter(
            ShopEntitlement.server_id == server_id,
            ShopEntitlement.kind == "server",
            ShopEntitlement.status == "active",
            ShopSubscription.billing_mode == "lifetime",
        )
        .first()
    )
    return int(row[0]) if row is not None else None


def count_active_lifetime_servers(
    db: Session,
    user_id: int,
    *,
    exclude_server_id: int | None = None,
) -> int:
    server_ids = _lifetime_server_ids_for_user(db, user_id)
    if exclude_server_id is not None:
        server_ids = [sid for sid in server_ids if sid != exclude_server_id]
    if not server_ids:
        return 0
    return int(
        db.query(func.count(Server.id))
        .filter(
            Server.id.in_(server_ids),
            (Server.status.in_(_ACTIVE_LIFETIME_STATUSES))
            | (Server.desired_power_state == "running"),
        )
        .scalar()
        or 0
    )


def check_lifetime_server_slot_available(
    db: Session,
    actor: User | None,
    server_id: int,
) -> None:
    """Prüft beim Starten/Neustarten eines Lifetime-Servers den verfügbaren Pass-Slot."""
    if not is_passes_enabled(db):
        return
    if actor is not None and getattr(actor, "is_owner", False):
        return
    owner_id = _lifetime_owner_user_id_for_server(db, server_id)
    if owner_id is None:
        return
    owner = db.get(User, owner_id)
    plan = get_effective_pass_plan(db, owner)
    if plan is None or plan.max_active_lifetime_servers is None:
        return
    active_other = count_active_lifetime_servers(
        db, owner_id, exclude_server_id=server_id
    )
    if active_other >= plan.max_active_lifetime_servers:
        raise PassForbiddenError(
            f"Lifetime-Server-Limit erreicht ({active_other}/{plan.max_active_lifetime_servers} aktive Slots "
            f"in Stufe „{plan.name}“). Stoppe zuerst einen anderen Lifetime-Server oder upgrade deinen {pass_brand_name(db)}."
        )


def resolve_team_limits_for_user(
    db: Session,
    user: User | None,
) -> tuple[int | None, int | None] | None:
    """Liefert `(max_teams_owned, max_team_members)` oder `None` (Pass aus -> Standard-Konstanten)."""
    plan = get_effective_pass_plan(db, user)
    if plan is None:
        if user is not None and getattr(user, "is_owner", False) and is_passes_enabled(db):
            return (None, None)
        return None
    return (plan.max_teams_owned, plan.max_team_members)


def resolve_cosmetic_rights_for_user(db: Session, user: User | None) -> dict[str, Any]:
    if user is None:
        return {
            "passes_enabled": is_passes_enabled(db),
            "can_use_animated_cosmetics": False,
            "can_upload_custom_cosmetics": False,
            "max_custom_cosmetics": 0,
            "includes_catalog_cosmetics": False,
            "profile_badge_text": None,
        }
    if not is_passes_enabled(db):
        return {
            "passes_enabled": False,
            "can_use_animated_cosmetics": True,
            "can_upload_custom_cosmetics": False,
            "max_custom_cosmetics": 0,
            "includes_catalog_cosmetics": False,
            "profile_badge_text": None,
        }
    if getattr(user, "is_owner", False):
        return {
            "passes_enabled": True,
            "can_use_animated_cosmetics": True,
            "can_upload_custom_cosmetics": True,
            "max_custom_cosmetics": 100,
            "includes_catalog_cosmetics": True,
            "profile_badge_text": "Owner",
        }
    plan = get_effective_pass_plan(db, user)
    if plan is None:
        return {
            "passes_enabled": False,
            "can_use_animated_cosmetics": True,
            "can_upload_custom_cosmetics": False,
            "max_custom_cosmetics": 0,
            "includes_catalog_cosmetics": False,
            "profile_badge_text": None,
        }
    return {
        "passes_enabled": True,
        "can_use_animated_cosmetics": bool(plan.can_use_animated_cosmetics),
        "can_upload_custom_cosmetics": bool(plan.can_upload_custom_cosmetics),
        "max_custom_cosmetics": max(0, int(plan.max_custom_cosmetics or 0)),
        "includes_catalog_cosmetics": bool(plan.includes_catalog_cosmetics),
        "profile_badge_text": plan.profile_badge_text,
    }


def reconcile_user_after_pass_change(
    db: Session,
    user_id: int,
    *,
    reason: str = "pass_change",
) -> dict[str, Any]:
    """Gleicht Kosmetik & aktive Lifetime-Server nach Abo-Wechsel/Ablauf schonend ab (kein Datenverlust)."""
    user = db.get(User, user_id)
    if user is None:
        return {"unequipped": [], "paused_servers": []}

    rights = resolve_cosmetic_rights_for_user(db, user)
    owned_ids = {
        int(cid)
        for (cid,) in db.query(UserCosmetic.cosmetic_id)
        .filter(
            UserCosmetic.user_id == user_id,
            UserCosmetic.revoked_at.is_(None),
        )
        .all()
    }

    unequipped: list[str] = []
    for field in ("equipped_frame_id", "equipped_banner_id", "equipped_background_id"):
        cos_id = getattr(user, field, None)
        if cos_id is None:
            continue
        item = db.get(CosmeticItem, cos_id)
        if item is None or not item.active:
            setattr(user, field, None)
            unequipped.append(field)
            continue
        is_own_custom = item.owner_user_id == user_id
        allowed_ownership = (
            is_own_custom
            or (item.owner_user_id is None and cos_id in owned_ids)
            or (item.owner_user_id is None and bool(rights["includes_catalog_cosmetics"]))
        )
        allowed_anim = (not item.is_animated) or bool(rights["can_use_animated_cosmetics"])
        if not allowed_ownership or not allowed_anim:
            setattr(user, field, None)
            unequipped.append(field)

    if unequipped:
        user.__dict__.pop("_resolved_cosmetics_pair", None)

    paused_servers: list[int] = []
    plan = get_effective_pass_plan(db, user)
    if plan is not None and plan.max_active_lifetime_servers is not None:
        lifetime_ids = _lifetime_server_ids_for_user(db, user_id)
        if lifetime_ids:
            active_servers = (
                db.query(Server)
                .filter(
                    Server.id.in_(lifetime_ids),
                    (Server.status.in_(_ACTIVE_LIFETIME_STATUSES))
                    | (Server.desired_power_state == "running"),
                )
                .order_by(Server.id.asc())
                .all()
            )
            limit = max(0, int(plan.max_active_lifetime_servers))
            if len(active_servers) > limit:
                excess = active_servers[limit:]
                from services.server_lifecycle_service import queue_lifecycle_operation

                for srv in excess:
                    try:
                        queue_lifecycle_operation(db, srv, "stop")
                        paused_servers.append(srv.id)
                    except Exception as exc:
                        _log.warning(
                            "Lifetime-Server %s konnte nach Pass-Wechsel (%s) nicht gestoppt werden: %s",
                            srv.id,
                            user_id,
                            type(exc).__name__,
                        )
                        srv.desired_power_state = "stopped"
                        if srv.status == "running":
                            srv.status = "stopped"
                        paused_servers.append(srv.id)

    if paused_servers or unequipped:
        audit_service.record_privileged_action(
            db,
            user_id=user_id,
            action="passes.reconcile",
            target_type="user",
            target_id=user_id,
            details={
                "reason": reason,
                "unequipped": unequipped,
                "paused_lifetime_servers": paused_servers,
            },
            origin="system",
        )
    db.flush()
    return {"unequipped": unequipped, "paused_servers": paused_servers}
