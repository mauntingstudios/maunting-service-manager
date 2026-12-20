"""Zentrale Anspruchsprüfung (Single Source of Truth) für das Konto-Abo-Pass-System.

Trennt bei aktiviertem Pass-System sauber zwischen Rollen (nur Berechtigungen)
und der aktiven Pass-Stufe eines Kontos (KI-Kontingente, Speicher, Backups,
Lifetime-Server-Slots, Team-Limits und Kosmetik-Rechte). Ist das Pass-System
deaktiviert, liefert `get_effective_pass_plan` `None`, sodass bestehende
Rollen-Kontingente unverändert als Fallback greifen.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from models import (
    Backup,
    CosmeticItem,
    PassPlan,
    PassPlanCosmetic,
    PassPlanRole,
    Server,
    ShopEntitlement,
    ShopSubscription,
    User,
    UserCosmetic,
    UserPassSubscription,
)
from services import (
    audit_service,
    branding_service,
    storage_quota_service,
)
from services._pass_errors import PassForbiddenError
from services.panel_settings_service import PanelSettingsService, passes_enabled


_log = logging.getLogger("msm.pass_entitlements")

_ACTIVE_LIFETIME_STATUSES = ("running", "installing", "updating")

#: Kulanz nach einer fehlgeschlagenen Abbuchung: so lange bleibt der Pass nutzbar.
PAST_DUE_GRACE = timedelta(days=7)

#: Hoechstzahl konfigurierbarer Pass-Stufen.
MAX_PASS_PLANS = 6


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


#: Backup-Grenzen eines Servers. Gerechnet wird in `storage_quota_service`.
BackupPassPolicy = storage_quota_service.BackupPolicy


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
            "max_teams_owned": 0,
            "max_team_members": 5,
            "can_use_animated_cosmetics": False,
            "can_upload_custom_cosmetics": False,
            "max_custom_cosmetics": 0,
            "includes_catalog_cosmetics": False,
            "profile_badge_text": None,
            "monitoring_min_interval_seconds": 300,
            "monitoring_max_servers": 2,
            "monitoring_max_endpoints": 2,
            "monitoring_custom_domain_enabled": False,
            "monitoring_uptime_history_days": 7,
            "monitoring_discord_alerts_enabled": False,
            "max_domains": 0,
            "docs_storage_mb": 100,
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
            "monitoring_min_interval_seconds": 60,
            "monitoring_max_servers": 5,
            "monitoring_max_endpoints": 5,
            "monitoring_custom_domain_enabled": True,
            "monitoring_uptime_history_days": 30,
            "monitoring_discord_alerts_enabled": True,
            "max_domains": 1,
            "docs_storage_mb": 512,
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
            "monitoring_min_interval_seconds": 30,
            "monitoring_max_servers": 15,
            "monitoring_max_endpoints": 15,
            "monitoring_custom_domain_enabled": True,
            "monitoring_uptime_history_days": 90,
            "monitoring_discord_alerts_enabled": True,
            "max_domains": 5,
            "docs_storage_mb": 2048,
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
            "monitoring_min_interval_seconds": 15,
            "monitoring_max_servers": None,
            "monitoring_max_endpoints": None,
            "monitoring_custom_domain_enabled": True,
            "monitoring_uptime_history_days": 365,
            "monitoring_discord_alerts_enabled": True,
            "max_domains": None,
            "docs_storage_mb": 10_240,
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
    total = len(existing)
    added = False
    for spec in _default_plan_specs():
        if spec["slug"] in existing_slugs:
            continue
        if total >= MAX_PASS_PLANS:
            break
        payload = dict(spec)
        if payload["is_default_free"] and has_default_free:
            payload["is_default_free"] = False
        plan = PassPlan(**payload)
        db.add(plan)
        total += 1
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


def _is_subscription_effective(
    sub: UserPassSubscription, jetzt: datetime
) -> bool:
    end = _utc(sub.current_period_end)
    if end is not None:
        # `past_due` heisst: die Abbuchung ist fehlgeschlagen. Der Pass laeuft
        # noch sieben Tage weiter, danach sperrt auch diese Stufe.
        grenze = end + PAST_DUE_GRACE if sub.status == "past_due" else end
        if grenze <= jetzt:
            return False
    return sub.plan is not None and bool(sub.plan.active)


def _select_active_subscriptions_by_user(
    subs: list[UserPassSubscription],
    jetzt: datetime,
) -> dict[int, UserPassSubscription]:
    """Waehlt je Nutzer ausschliesslich die neueste offene Zeile und prueft ihre Wirksamkeit.

    Ist die neueste Zeile abgelaufen oder ihre Stufe deaktiviert, wird niemals
    auf eine aeltere Zeile zurueckgefallen.
    """
    seen_users: set[int] = set()
    active_by_user: dict[int, UserPassSubscription] = {}
    for sub in subs:
        if sub.user_id in seen_users:
            continue
        seen_users.add(sub.user_id)
        if _is_subscription_effective(sub, jetzt):
            active_by_user[sub.user_id] = sub
    return active_by_user


def _active_subscriptions_for_user_ids(
    db: Session,
    user_ids: list[int],
    *,
    now: datetime | None = None,
) -> dict[int, UserPassSubscription]:
    if not user_ids:
        return {}
    jetzt = now or _now()
    subs = (
        db.query(UserPassSubscription)
        .options(selectinload(UserPassSubscription.plan))
        .filter(
            UserPassSubscription.user_id.in_(sorted(set(user_ids))),
            UserPassSubscription.status.in_(("active", "past_due")),
        )
        .order_by(UserPassSubscription.id.desc())
        .all()
    )
    return _select_active_subscriptions_by_user(subs, jetzt)


def _resolve_default_free_plan(db: Session) -> PassPlan | None:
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


def get_active_subscription(
    db: Session,
    user_id: int,
    *,
    now: datetime | None = None,
) -> UserPassSubscription | None:
    """Liefert die aktuell wirksame Pass-Mitgliedschaft eines Nutzers oder `None`."""
    return _active_subscriptions_for_user_ids(db, [user_id], now=now).get(user_id)


def _effective_plans_for_users(
    db: Session,
    users: list[User] | None,
    *,
    ignore_owner_bypass: bool = False,
) -> dict[int, PassPlan]:
    """Einziger zentraler Pass-Stufen-Resolver fuer Rechte, Kontingente und Anzeige."""
    if not users or not is_passes_enabled(db):
        return {}
    kandidaten = [
        u
        for u in users
        if u is not None and (ignore_owner_bypass or not getattr(u, "is_owner", False))
    ]
    if not kandidaten:
        return {}
    if db.query(PassPlan.id).first() is None:
        return {}
    ids = [u.id for u in kandidaten]
    active_subs = _active_subscriptions_for_user_ids(db, ids)
    plan_by_user: dict[int, PassPlan] = {
        uid: sub.plan
        for uid, sub in active_subs.items()
        if sub.plan is not None and sub.plan.active
    }
    free_plan = _resolve_default_free_plan(db)
    if free_plan is not None:
        for uid in ids:
            plan_by_user.setdefault(uid, free_plan)
    return plan_by_user


def _effective_plan_ids_for_users(
    db: Session,
    users: list[User] | None,
) -> dict[int, int]:
    """Wirksame Stufen-ID je Benutzer (aktives Abo, sonst Default-Free-Stufe)."""
    return {
        uid: int(plan.id)
        for uid, plan in _effective_plans_for_users(db, users).items()
    }


def _pass_role_ids_by_plan(db: Session, plan_ids: list[int]) -> dict[int, set[int]]:
    if not plan_ids:
        return {}
    rows = (
        db.query(PassPlanRole.plan_id, PassPlanRole.role_id)
        .filter(PassPlanRole.plan_id.in_(sorted(set(plan_ids))))
        .all()
    )
    roles_by_plan: dict[int, set[int]] = {}
    for plan_id, role_id in rows:
        roles_by_plan.setdefault(int(plan_id), set()).add(int(role_id))
    return roles_by_plan


def effective_pass_role_ids_for_users(
    db: Session,
    users: list[User] | None,
) -> dict[int, set[int]]:
    """Rollen-IDs aus der wirksamen Pass-Stufe je Benutzer.

    Nur fuer Rechtepruefungen gedacht: die Rollen werden niemals in
    ``user_roles`` geschrieben. Endet der Pass oder wechselt die Stufe, faellt
    die Menge automatisch auf die neue Stufe bzw. die eigene Rolle zurueck.
    """
    plan_by_user = _effective_plan_ids_for_users(db, users)
    if not plan_by_user:
        return {}
    roles_by_plan = _pass_role_ids_by_plan(
        db, list(set(plan_by_user.values()))
    )
    return {
        uid: set(roles_by_plan.get(plan_id, set()))
        for uid, plan_id in plan_by_user.items()
        if roles_by_plan.get(plan_id)
    }


def effective_pass_info_for_users(
    db: Session,
    users: list[User] | None,
) -> dict[int, dict[str, Any]]:
    """Wirksame Stufe samt ihren Rollen je Benutzer — nur fuer die Anzeige.

    Die Stufenrollen werden nicht in ``user_roles`` kopiert; die
    Benutzerverwaltung soll sie aber ehrlich neben den eigenen Rollen zeigen.
    """
    plan_by_user = _effective_plan_ids_for_users(db, users)
    if not plan_by_user:
        return {}
    plan_ids = sorted(set(plan_by_user.values()))
    plans = {
        int(plan.id): plan
        for plan in db.query(PassPlan).filter(PassPlan.id.in_(plan_ids)).all()
    }
    roles_by_plan = _pass_role_ids_by_plan(db, plan_ids)
    return {
        uid: {
            "plan_name": plans[plan_id].name if plan_id in plans else None,
            "role_ids": sorted(roles_by_plan.get(plan_id, set())),
        }
        for uid, plan_id in plan_by_user.items()
    }


def get_effective_pass_plan(
    db: Session,
    user: User | None,
    *,
    ignore_owner_bypass: bool = False,
) -> PassPlan | None:
    """Liefert die maßgebliche Pass-Stufe oder `None` (Pass aus, Owner-Bypass oder noch keine Stufen konfiguriert)."""
    if user is None:
        return None
    return _effective_plans_for_users(
        db, [user], ignore_owner_bypass=ignore_owner_bypass
    ).get(user.id)


def resolve_backup_policy_for_user(
    db: Session,
    user: User | None,
    server_id: int,
) -> BackupPassPolicy:
    """Backup-Grenzen dieses Servers; gerechnet in `storage_quota_service`.

    Der Pass ist kontoweit, Extra-Backups sind pro Server. Darum braucht die
    Frage einen Server und nicht nur ein Konto.
    """
    return storage_quota_service.resolve_backup_policy(db, user, server_id)


def resolve_backup_quota_user(
    db: Session,
    server_id: int,
    user: User | None = None,
) -> User | None:
    """Benutzer, dessen Backup-Kontingent für diesen Server gilt.

    Ein bekannter Auslöser (HTTP-Aufruf, KI-Vorschlag) bringt seinen Benutzer
    mit. Ohne Auslöser (Scheduler, Auto-Backup) gilt der aktive Shop-Inhaber
    des Servers, sofern einer hinterlegt ist.
    """
    if user is not None:
        return user
    row = (
        db.query(ShopEntitlement.user_id)
        .filter(
            ShopEntitlement.server_id == server_id,
            ShopEntitlement.kind == "server",
            ShopEntitlement.status == "active",
        )
        .order_by(ShopEntitlement.id.asc())
        .first()
    )
    if row is None:
        return None
    return db.get(User, row[0])


def check_backup_creation_allowed(db: Session, user: User | None, server_id: int) -> None:
    """Prüft Slot- und Backup-Speicher-Limits vor dem Erstellen einer neuen Sicherung."""
    policy = resolve_backup_policy_for_user(db, user, server_id)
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
        used_mb = storage_quota_service.used_backup_storage_mb(
            db, user.id, server_id
        )
        if used_mb >= policy.max_backup_storage_mb:
            raise PassForbiddenError(
                f"Backup-Speicherlimit erreicht ({used_mb} / {policy.max_backup_storage_mb} MB). "
                f"Upgrade deinen {pass_brand_name(db)}, um weitere Backups anzulegen."
            )


def check_backup_settings_allowed(
    db: Session,
    user: User | None,
    server_id: int,
    *,
    backup_on_start: bool | None,
    interval_hours: int | None,
    retention_count: int | None,
) -> int | None:
    """Validiert automatische Backups und Aufbewahrungs-Slots gegen die Pass-Stufe."""
    policy = resolve_backup_policy_for_user(db, user, server_id)
    if policy.unlimited:
        return retention_count
    if not policy.auto_backups_enabled:
        if backup_on_start is True or (interval_hours is not None and interval_hours > 0):
            raise PassForbiddenError(
                "Automatische Backup-Zeitpläne erfordern die entsprechende Rollen- oder Server-Berechtigung."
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
    passes_on = is_passes_enabled(db)
    if user is None:
        return {
            "passes_enabled": passes_on,
            "can_use_cosmetics": False,
            "can_use_animated_cosmetics": False,
            "can_upload_custom_cosmetics": False,
            "max_custom_cosmetics": 0,
            "includes_catalog_cosmetics": False,
            "profile_badge_text": None,
        }

    from services import permission_service, role_resource_quota_service

    is_owner = bool(getattr(user, "is_owner", False))
    can_use = is_owner or permission_service.has_global_permission(
        db, user, "cosmetics.use"
    )
    can_animated = can_use and (
        is_owner
        or permission_service.has_global_permission(db, user, "cosmetics.animated.use")
    )
    can_upload = can_use and (
        is_owner
        or permission_service.has_global_permission(db, user, "cosmetics.custom.upload")
    )

    if is_owner:
        return {
            "passes_enabled": passes_on,
            "can_use_cosmetics": True,
            "can_use_animated_cosmetics": True,
            "can_upload_custom_cosmetics": True,
            "max_custom_cosmetics": None,
            "includes_catalog_cosmetics": passes_on,
            "profile_badge_text": "Owner" if passes_on else None,
        }

    if not passes_on:
        rq = role_resource_quota_service.resolve_effective_for_user(db, user)
        return {
            "passes_enabled": False,
            "can_use_cosmetics": can_use,
            "can_use_animated_cosmetics": can_animated,
            "can_upload_custom_cosmetics": can_upload,
            "max_custom_cosmetics": rq.max_custom_cosmetics,
            "includes_catalog_cosmetics": False,
            "profile_badge_text": None,
        }

    plan = get_effective_pass_plan(db, user)
    if plan is None:
        return {
            "passes_enabled": False,
            "can_use_cosmetics": can_use,
            "can_use_animated_cosmetics": can_animated,
            "can_upload_custom_cosmetics": can_upload,
            "max_custom_cosmetics": 0,
            "includes_catalog_cosmetics": False,
            "profile_badge_text": None,
        }
    return {
        "passes_enabled": True,
        "can_use_cosmetics": can_use,
        "can_use_animated_cosmetics": can_animated,
        "can_upload_custom_cosmetics": can_upload,
        "max_custom_cosmetics": (
            None if plan.max_custom_cosmetics is None else max(0, int(plan.max_custom_cosmetics))
        ),
        "includes_catalog_cosmetics": bool(plan.includes_catalog_cosmetics),
        "profile_badge_text": plan.profile_badge_text,
    }


def _sync_pass_cosmetics(
    db: Session,
    user_id: int,
    *,
    reason: str,
) -> list[int]:
    """Vergibt Stufen-Kosmetik an aktive Abos und widerruft sie beim Ende.

    `keep_on_end` gilt je Plan-Kosmetik-Zeile. Andere Quellen (Admin, Shop,
    eigener Upload) werden nie angefasst.
    """
    from services import cosmetic_service

    active_sub = get_active_subscription(db, user_id)
    active_assignments: dict[int, PassPlanCosmetic] = {}
    if active_sub is not None:
        rows = (
            db.query(PassPlanCosmetic)
            .filter(PassPlanCosmetic.plan_id == active_sub.plan_id)
            .all()
        )
        active_assignments = {int(row.cosmetic_id): row for row in rows}
        for cosmetic_id in active_assignments:
            cosmetic_service.grant_cosmetic(
                db,
                user_id=user_id,
                cosmetic_id=cosmetic_id,
                source="pass",
                source_ref_id=active_sub.id,
            )

    pass_rows = (
        db.query(UserCosmetic)
        .filter(
            UserCosmetic.user_id == user_id,
            UserCosmetic.source == "pass",
            UserCosmetic.revoked_at.is_(None),
        )
        .with_for_update()
        .all()
    )
    revoked: list[int] = []
    for row in pass_rows:
        cosmetic_id = int(row.cosmetic_id)
        if (
            active_sub is not None
            and row.source_ref_id == active_sub.id
            and cosmetic_id in active_assignments
        ):
            continue
        keep = False
        if row.source_ref_id is not None:
            ref_sub = db.get(UserPassSubscription, int(row.source_ref_id))
            if ref_sub is not None:
                assignment = (
                    db.query(PassPlanCosmetic)
                    .filter(
                        PassPlanCosmetic.plan_id == ref_sub.plan_id,
                        PassPlanCosmetic.cosmetic_id == cosmetic_id,
                    )
                    .first()
                )
                keep = bool(assignment and assignment.keep_on_end)
        if keep:
            continue
        removed = cosmetic_service.revoke_cosmetic_for_source(
            db,
            user_id=user_id,
            cosmetic_id=cosmetic_id,
            source="pass",
            source_ref_id=row.source_ref_id,
            reason=f"Pass beendet ({reason})",
        )
        if removed:
            revoked.append(cosmetic_id)
    return revoked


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

    revoked_cosmetics = _sync_pass_cosmetics(db, user_id, reason=reason)
    db.flush()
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

    if paused_servers or unequipped or revoked_cosmetics:
        audit_service.record_privileged_action(
            db,
            user_id=user_id,
            action="passes.reconcile",
            target_type="user",
            target_id=user_id,
            details={
                "reason": reason,
                "unequipped": unequipped,
                "revoked_cosmetics": revoked_cosmetics,
                "paused_lifetime_servers": paused_servers,
            },
            origin="system",
        )
    db.flush()
    return {"unequipped": unequipped, "paused_servers": paused_servers}
