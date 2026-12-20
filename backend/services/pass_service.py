"""Fachlogik für das Konto-Abo-Pass-System (`Maunting Pass` / `<Marke> Pass`)."""

from __future__ import annotations

import json
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from config import settings
from models import (
    AiProvider,
    CosmeticItem,
    PassPlan,
    PassPlanCosmetic,
    PassPlanRole,
    Role,
    RolePermission,
    ShopOrder,
    ShopOrderItem,
    ShopPaymentEvent,
    ShopSubscription,
    User,
    UserPassSubscription,
)
from schemas.passes import PassPlanCreateRequest, PassPlanUpdateRequest
from services import (
    _billing_helpers,
    ai_project_quota_service,
    ai_quota_service,
    ai_usage_service,
    audit_service,
    pass_entitlement_service,
    pass_icon_service,
    rechtevergabe_service,
    role_service,
    shop_order_service,
    storage_quota_service,
    stripe_service,
    vault_blob_service,
)
from services._pass_errors import (
    PassConflictError,
    PassForbiddenError,
    PassNotFoundError,
    PassServiceError,
    PassValidationError,
)
from services.notification_service import NotificationService
from services.panel_settings_service import PanelSettingsService, docs_enabled, passes_enabled
from services.permission_catalog import (
    GLOBAL_PERMISSIONS,
    SERVER_PERMISSIONS,
    SYSTEM_ROLE_ADMIN,
)
from services.sync_event_service import SyncEventService


logger = logging.getLogger("msm.passes")
_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_PASS_PLAN_GAME_TYPE_RE = re.compile(r"^pass:(\d+)(?::(\d+))?$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _add_months(dt: datetime, months: int) -> datetime:
    return shop_order_service._add_months(dt, max(1, months))


def _plan_rank(plan: PassPlan | None) -> tuple[int, int, int]:
    if plan is None:
        return (-1, -1, -1)
    return (
        0 if plan.is_default_free else 1,
        int(plan.monthly_price_cents or 0),
        int(plan.sort_order or 0),
    )


def _is_subscription_still_live(sub: UserPassSubscription, now: datetime) -> bool:
    end = _utc(sub.current_period_end)
    if end is None:
        return True
    if sub.status == "past_due":
        return end + pass_entitlement_service.PAST_DUE_GRACE > now
    if sub.source == "stripe" and not sub.cancel_at_period_end:
        return end + timedelta(hours=24) > now
    return end > now


def _can_gift_extend_subscription(
    existing: UserPassSubscription, gift_plan: PassPlan
) -> bool:
    """Prueft, ob ein Geschenk das bestehende Abo verlustfrei verlaengern/aufwerten darf.

    Stripe-Abos (wiederkehrende Fremdabbuchung) und Admin-/unbefristete Stufen
    sowie hoehere Stufen (Downgrade-Schutz) duerfen durch ein Geschenk niemals
    angefasst oder gekuendigt werden.
    """
    if existing.source not in ("prepaid", "gift"):
        return False
    if existing.current_period_end is None:
        return False
    return existing.plan_id == gift_plan.id or _plan_rank(gift_plan) >= _plan_rank(
        existing.plan
    )


def _require_passes_enabled(db: Session) -> None:
    if not passes_enabled(db=db):
        raise PassForbiddenError("Das Pass-System ist aktuell deaktiviert.")


def _active_modules(db: Session) -> dict[str, bool]:
    return {
        "vault": PanelSettingsService.get("vault_enabled", "true", db=db) != "false",
        "social": PanelSettingsService.get("social_enabled", "true", db=db) != "false",
        "docs": docs_enabled(db=db),
        "shop": PanelSettingsService.get("shop_enabled", "false", db=db) != "false",
        "calendar": PanelSettingsService.get("calendar_enabled", "true", db=db) != "false",
        "notes": PanelSettingsService.get("notes_enabled", "true", db=db) != "false",
        "ai": True,
        "server": True,
        "teams": True,
    }


def _normalize_slug(raw_slug: str | None, fallback_name: str) -> str:
    base = (raw_slug or fallback_name or "").strip().lower()
    base = _SLUG_RE.sub("-", base).strip("-")
    if len(base) < 2:
        base = f"tier-{uuid4().hex[:8]}"
    return base[:64]


def _parse_json_dict(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _plan_role_data(
    plan: PassPlan,
) -> tuple[list[int], list[dict[str, Any]], bool, bool]:
    """Gebundene Rollen fuer Admin-Ausgabe und interne Auswertung."""
    details: list[dict[str, Any]] = []
    for binding in plan.role_bindings or []:
        role = binding.role
        if role is None:
            continue
        has_ai = any(
            str(perm.permission_key).startswith("ai.")
            for perm in (role.permissions or [])
        )
        details.append(
            {
                "id": int(role.id),
                "name": role.name,
                "description": role.description,
                "color": role.color,
                "icon": role.icon,
                "is_system": bool(role.is_system),
                "has_ai_permission": has_ai,
            }
        )
    details.sort(key=lambda item: (str(item["name"]).casefold(), int(item["id"])))
    role_ids = [int(item["id"]) for item in details]
    return (
        role_ids,
        details,
        any(bool(item["has_ai_permission"]) for item in details),
        bool(role_ids),
    )


def _serialize_plan(
    plan: PassPlan,
    *,
    subscriber_count: int = 0,
    include_roles: bool = False,
) -> dict[str, Any]:
    cosmetic_rows = plan.cosmetic_assignments or []
    assigned_cosmetics = []
    for row in cosmetic_rows:
        item = row.cosmetic
        assigned_cosmetics.append(
            {
                "cosmetic_id": int(row.cosmetic_id),
                "keep_on_end": bool(row.keep_on_end),
                "title": item.title if item is not None else None,
                "kind": item.kind if item is not None else None,
                "is_animated": bool(item.is_animated) if item is not None else False,
                "active": bool(item.active) if item is not None else False,
            }
        )
    role_ids, roles, has_ai_role, has_linked_roles = _plan_role_data(plan)
    payload: dict[str, Any] = {
        "id": plan.id,
        "slug": plan.slug,
        "name": plan.name,
        "tagline": plan.tagline,
        "description": plan.description,
        "accent_color": plan.accent_color,
        "badge_label": plan.badge_label,
        **pass_icon_service.build_pass_icon_urls(plan),
        "sort_order": int(plan.sort_order),
        "is_default_free": bool(plan.is_default_free),
        "is_featured": bool(plan.is_featured),
        "active": bool(plan.active),
        "monthly_price_cents": int(plan.monthly_price_cents),
        "yearly_price_cents": (
            int(plan.yearly_price_cents)
            if plan.yearly_price_cents is not None
            else None
        ),
        "currency": plan.currency,
        "tax_rate_percent": int(plan.tax_rate_percent),
        "ai_five_hour_token_limit": plan.ai_five_hour_token_limit,
        "ai_daily_token_limit": plan.ai_daily_token_limit,
        "ai_weekly_token_limit": plan.ai_weekly_token_limit,
        "ai_monthly_token_limit": plan.ai_monthly_token_limit,
        "ai_monthly_realtime_minutes_limit": plan.ai_monthly_realtime_minutes_limit,
        "ai_monthly_dictation_minutes_limit": plan.ai_monthly_dictation_minutes_limit,
        "ai_max_reasoning_effort": plan.ai_max_reasoning_effort,
        "ai_max_context_tokens": plan.ai_max_context_tokens,
        "ai_max_memory_entries": plan.ai_max_memory_entries,
        "ai_max_attachment_storage_mb": plan.ai_max_attachment_storage_mb,
        "ai_router_only": bool(plan.ai_router_only),
        "ai_soft_cap_downgrade": bool(plan.ai_soft_cap_downgrade),
        "ai_allow_all_models": bool(plan.ai_allow_all_models),
        "ai_model_access": ai_quota_service.normalize_model_access_list(
            plan.ai_allowed_models_json
        ),
        "vault_quota_mb": plan.vault_quota_mb,
        "ai_max_projects": plan.ai_max_projects,
        "ai_project_storage_mb": plan.ai_project_storage_mb,
        "frontend_max_cpu_cores": int(plan.frontend_max_cpu_cores),
        "frontend_max_memory_mb": int(plan.frontend_max_memory_mb),
        "frontend_build_timeout_seconds": int(plan.frontend_build_timeout_seconds),
        "frontend_max_concurrent_builds": int(plan.frontend_max_concurrent_builds),
        "frontend_max_previews_per_server": int(plan.frontend_max_previews_per_server),
        "max_backups_per_server": plan.max_backups_per_server,
        "max_backup_storage_mb": plan.max_backup_storage_mb,
        "auto_backups_enabled": bool(plan.auto_backups_enabled),
        "max_active_lifetime_servers": plan.max_active_lifetime_servers,
        "max_teams_owned": plan.max_teams_owned,
        "max_team_members": plan.max_team_members,
        "can_use_animated_cosmetics": bool(plan.can_use_animated_cosmetics),
        "can_upload_custom_cosmetics": bool(plan.can_upload_custom_cosmetics),
        "max_custom_cosmetics": (
            None if plan.max_custom_cosmetics is None else int(plan.max_custom_cosmetics)
        ),
        "includes_catalog_cosmetics": bool(plan.includes_catalog_cosmetics),
        "profile_badge_text": plan.profile_badge_text,
        "monitoring_min_interval_seconds": int(plan.monitoring_min_interval_seconds),
        "monitoring_max_servers": plan.monitoring_max_servers,
        "monitoring_max_endpoints": plan.monitoring_max_endpoints,
        "monitoring_custom_domain_enabled": bool(plan.monitoring_custom_domain_enabled),
        "monitoring_uptime_history_days": int(plan.monitoring_uptime_history_days),
        "monitoring_discord_alerts_enabled": bool(plan.monitoring_discord_alerts_enabled),
        "max_domains": plan.max_domains,
        "docs_storage_mb": plan.docs_storage_mb,
        "assigned_cosmetics": assigned_cosmetics,
        "has_ai_role": has_ai_role,
        "has_linked_roles": has_linked_roles,
        "subscriber_count": int(subscriber_count),
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
    }
    if include_roles:
        payload["role_ids"] = role_ids
        payload["roles"] = roles
    return payload


def _serialize_subscription(sub: UserPassSubscription) -> dict[str, Any]:
    plan = sub.plan
    return {
        "id": sub.id,
        "plan_id": sub.plan_id,
        "plan_slug": plan.slug if plan else "",
        "plan_name": plan.name if plan else "",
        "status": sub.status,
        "source": sub.source,
        "billing_interval": sub.billing_interval,
        "started_at": sub.started_at,
        "current_period_end": sub.current_period_end,
        "cancel_at_period_end": bool(sub.cancel_at_period_end),
        "can_cancel": (
            sub.status == "active"
            and not sub.cancel_at_period_end
            and sub.source in ("stripe", "prepaid")
        ),
        "can_reactivate": (
            sub.status == "active"
            and bool(sub.cancel_at_period_end)
            and sub.source == "stripe"
            and bool(sub.provider_reference)
        ),
        "admin_note": sub.admin_note,
    }


def _publish_pass_notice(
    db: Session,
    *,
    user_id: int,
    event_type: str,
    title: str,
    body: str,
) -> None:
    try:
        target = db.get(User, user_id)
        if target is None or not target.is_active or not getattr(target, "device_notifications", True):
            return
        payload = {"type": event_type, "title": title, "body": body}
        zusteller, _ = SyncEventService.zustelllage(user_id=target.id)
        SyncEventService.publish(
            payload,
            user_id=target.id,
            zusteller=zusteller,
            melden_markieren=True,
        )
        if not zusteller:
            push_payload = NotificationService.prepare_push_dispatch(
                target_user_id=target.id,
                title=title,
                body=body,
                is_e2ee=False,
                privacy_mode=False,
                extra_data={"type": event_type, "url": "/passes"},
            )
            if push_payload:
                from services import webpush_service

                webpush_service.sende_an_konto(db, target.id, push_payload)
    except Exception:
        logger.debug("Pass-Benachrichtigung konnte nicht gesendet werden", exc_info=True)


def _compute_usage_summary(
    db: Session,
    user: User,
    plan: PassPlan | None,
) -> dict[str, Any]:
    try:
        ai_monthly_used = int(
            ai_usage_service.usage_for_user(db, user).tokens_month or 0
        )
    except Exception:
        ai_monthly_used = 0

    from services import docs_quota_service

    try:
        vault_used = int(vault_blob_service.owner_belegt_gesamt(db, user))
    except Exception:
        vault_used = 0
    try:
        docs_used = int(docs_quota_service.owner_belegt_gesamt(db, user.id))
    except Exception:
        docs_used = 0
    docs_quota = docs_quota_service.resolve(db, user)
    # Tresor, KI und Projekte kommen aus den Rechnern, damit die Anzeige
    # dieselben Add-ons und Rollen sieht wie die Pruefungen.
    if getattr(user, "is_owner", False):
        vault_quota_bytes = None
    else:
        vault_quota_bytes = storage_quota_service.resolve_account(
            db, user, max_vault_bytes=vault_blob_service.MAX_QUOTE
        ).vault_bytes
    ai_quota = ai_quota_service.resolve(db, user)
    projekt_quota = ai_project_quota_service.get_effective_user_quota(db, user)

    proj_usage = ai_project_quota_service.get_user_usage(db, user.id)
    lifetime_active = pass_entitlement_service.count_active_lifetime_servers(db, user.id)
    custom_count = int(
        db.query(func.count(CosmeticItem.id))
        .filter(CosmeticItem.owner_user_id == user.id)
        .scalar()
        or 0
    )

    if getattr(user, "is_owner", False):
        return {
            "ai_monthly_tokens_used": ai_monthly_used,
            "ai_monthly_tokens_limit": None,
            "vault_used_bytes": vault_used,
            "vault_quota_bytes": None,
            "docs_used_bytes": docs_used,
            "docs_quota_bytes": None,
            "ai_projects_count": int(proj_usage.get("project_count", 0)),
            "ai_projects_limit": None,
            "ai_project_used_bytes": int(proj_usage.get("used_bytes", 0)),
            "ai_project_quota_bytes": None,
            "lifetime_servers_active": lifetime_active,
            "lifetime_servers_limit": None,
            "custom_cosmetics_count": custom_count,
            "custom_cosmetics_limit": None,
        }

    return {
        "ai_monthly_tokens_used": ai_monthly_used,
        "ai_monthly_tokens_limit": ai_quota.monthly_token_limit,
        "vault_used_bytes": vault_used,
        "vault_quota_bytes": vault_quota_bytes,
        "docs_used_bytes": docs_used,
        "docs_quota_bytes": docs_quota.quota_bytes,
        "ai_projects_count": int(proj_usage.get("project_count", 0)),
        "ai_projects_limit": (
            None
            if projekt_quota["unlimited_projects"]
            else int(projekt_quota["max_projects"])
        ),
        "ai_project_used_bytes": int(proj_usage.get("used_bytes", 0)),
        "ai_project_quota_bytes": (
            None
            if projekt_quota["unlimited_storage"]
            else int(projekt_quota["max_storage_bytes"])
        ),
        "lifetime_servers_active": lifetime_active,
        "lifetime_servers_limit": (
            plan.max_active_lifetime_servers if plan is not None else None
        ),
        "custom_cosmetics_count": custom_count,
        "custom_cosmetics_limit": (
            None if plan is None else (
                None if plan.max_custom_cosmetics is None else int(plan.max_custom_cosmetics)
            )
        ),
    }


def get_passes_overview(db: Session, user: User) -> dict[str, Any]:
    enabled = passes_enabled(db=db)
    brand_name = pass_entitlement_service.pass_brand_name(db)
    if not enabled:
        return {
            "enabled": False,
            "brand_name": brand_name,
            "is_owner": bool(getattr(user, "is_owner", False)),
            "active_modules": _active_modules(db),
            "current_plan": None,
            "subscription": None,
            "usage": _compute_usage_summary(db, user, None),
            "plans": [],
            "payment_mode": _billing_helpers.resolve_payment_mode(
                debug_mode=bool(settings.debug)
            ),
            "billing_defaults": _billing_helpers.load_billing_defaults(db, user),
        }

    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()

    plans = (
        db.query(PassPlan)
        .filter(PassPlan.active.is_(True))
        .order_by(PassPlan.sort_order.asc(), PassPlan.id.asc())
        .all()
    )
    sub = pass_entitlement_service.get_active_subscription(db, user.id)
    effective_plan = pass_entitlement_service.get_effective_pass_plan(
        db, user, ignore_owner_bypass=False
    )
    if effective_plan is None and getattr(user, "is_owner", False):
        effective_plan = pass_entitlement_service.get_effective_pass_plan(
            db, user, ignore_owner_bypass=True
        )

    return {
        "enabled": True,
        "brand_name": brand_name,
        "is_owner": bool(getattr(user, "is_owner", False)),
        "active_modules": _active_modules(db),
        "current_plan": _serialize_plan(effective_plan) if effective_plan else None,
        "subscription": _serialize_subscription(sub) if sub else None,
        "usage": _compute_usage_summary(db, user, effective_plan),
        "plans": [_serialize_plan(p) for p in plans],
        "payment_mode": _billing_helpers.resolve_payment_mode(
            debug_mode=bool(settings.debug)
        ),
        "billing_defaults": _billing_helpers.load_billing_defaults(db, user),
    }


def get_public_pass_catalog(db: Session) -> dict[str, Any]:
    """Öffentlicher, schreibgeschützter Tarif-Katalog für die Storefront (`/pass`)."""
    enabled = passes_enabled(db=db)
    brand_name = pass_entitlement_service.pass_brand_name(db)
    if not enabled:
        return {
            "enabled": False,
            "brand_name": brand_name,
            "active_modules": _active_modules(db),
            "plans": [],
        }

    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    plans = (
        db.query(PassPlan)
        .filter(PassPlan.active.is_(True))
        .order_by(PassPlan.sort_order.asc(), PassPlan.id.asc())
        .all()
    )
    return {
        "enabled": True,
        "brand_name": brand_name,
        "active_modules": _active_modules(db),
        "plans": [_serialize_plan(p, subscriber_count=0) for p in plans],
    }


def _cancel_prior_active_subscriptions(
    db: Session,
    *,
    user_id: int,
    reason: str,
    cancel_stripe: bool = True,
) -> None:
    aktiven = (
        db.query(UserPassSubscription)
        .filter(
            UserPassSubscription.user_id == user_id,
            UserPassSubscription.status.in_(("active", "past_due")),
        )
        .with_for_update()
        .all()
    )
    for alt in aktiven:
        ref = (alt.provider_reference or "").strip()
        if cancel_stripe and ref and ref.startswith("sub_"):
            try:
                # Laufende Stripe-Abos enden zum Laufzeitende statt sofort,
                # damit bezahlte Zeit nicht verloren geht.
                stripe_service.cancel_subscription_at_period_end(ref)
            except stripe_service.StripeError as exc:
                raise PassServiceError(
                    "Das vorherige Stripe-Abo konnte nicht zum Laufzeitende gekündigt werden."
                ) from exc
        alt.status = "cancelled"
        alt.cancel_at_period_end = True
        if alt.shop_subscription_id is not None:
            shop_sub = db.get(ShopSubscription, alt.shop_subscription_id)
            if shop_sub is not None and shop_sub.status != "cancelled":
                shop_sub.status = "cancelled"
                shop_sub.cancel_at_period_end = True
        logger.debug("Altes Pass-Abo %s abgelöst (%s)", alt.id, reason)
    db.flush()


def create_pass_checkout(
    db: Session,
    user: User,
    *,
    plan_id: int,
    billing_interval: str = "month",
    target_username: str | None = None,
    use_demo: bool = False,
    coupon_code: str | None = None,
    buyer_name: str | None = None,
    buyer_street: str | None = None,
    buyer_postal_code: str | None = None,
    buyer_city: str | None = None,
    buyer_country: str | None = None,
    buyer_email: str | None = None,
    return_url: str | None = None,
    cancel_url: str | None = None,
    confirm_immediate_execution: bool = False,
    confirm_withdrawal_loss: bool = False,
) -> dict[str, Any]:
    _require_passes_enabled(db)
    pass_entitlement_service.ensure_default_pass_plans(db)

    try:
        consent_at, consent_version = _billing_helpers.record_withdrawal_consent(
            confirm_immediate_execution=confirm_immediate_execution,
            confirm_withdrawal_loss=confirm_withdrawal_loss,
        )
    except _billing_helpers.BillingValidationError as exc:
        raise PassValidationError(str(exc)) from exc

    plan = db.query(PassPlan).filter(PassPlan.id == plan_id).first()
    if plan is None or not plan.active:
        raise PassNotFoundError("Pass-Stufe nicht gefunden oder deaktiviert.")
    if plan.is_default_free or (
        plan.monthly_price_cents == 0 and (plan.yearly_price_cents or 0) == 0
    ):
        raise PassValidationError(
            "Die kostenlose Basis-Stufe erfordert keinen Checkout."
        )

    if billing_interval not in ("month", "year"):
        raise PassValidationError("Ungültiges Abrechnungsintervall.")

    if billing_interval == "year":
        if plan.yearly_price_cents is None:
            raise PassValidationError(
                "Für diese Stufe ist keine jährliche Zahlung konfiguriert."
            )
        gross_before_coupon = int(plan.yearly_price_cents)
        months = 12
    else:
        gross_before_coupon = int(plan.monthly_price_cents)
        months = 1

    target_user = user
    if target_username and target_username.strip():
        target_user = (
            db.query(User)
            .filter(func.lower(User.username) == target_username.strip().lower())
            .first()
        )
        if target_user is None or not target_user.is_active:
            raise PassNotFoundError("Ziel-Benutzer nicht gefunden.")
        if target_user.id == user.id:
            raise PassValidationError("Du kannst den Tarif nicht an dich selbst verschenken.")

    is_gift = target_user.id != user.id
    if is_gift:
        existing_target_sub = (
            db.query(UserPassSubscription)
            .filter(
                UserPassSubscription.user_id == target_user.id,
                UserPassSubscription.status.in_(("active", "past_due")),
            )
            .order_by(UserPassSubscription.id.desc())
            .first()
        )
        if (
            existing_target_sub is not None
            and _is_subscription_still_live(existing_target_sub, _now())
            and not _can_gift_extend_subscription(existing_target_sub, plan)
        ):
            raise PassConflictError(
                "Dieses Konto hat bereits ein aktives Pass-Abonnement, das nicht "
                "durch ein Geschenk geändert werden kann."
            )

    try:
        buyer = _billing_helpers.normalize_buyer_fields(
            buyer_name=buyer_name,
            buyer_street=buyer_street,
            buyer_postal_code=buyer_postal_code,
            buyer_city=buyer_city,
            buyer_country=buyer_country,
            buyer_email=buyer_email,
        )
        (
            coupon,
            clean_coupon_code,
            coupon_discount_cents,
            gross_cents,
            resolved_return_url,
            resolved_cancel_url,
        ) = _billing_helpers.validate_coupon_and_urls(
            db,
            coupon_code=coupon_code,
            kind="pass",
            gross_before_coupon_cents=gross_before_coupon,
            use_demo=use_demo,
            debug_mode=bool(settings.debug),
            return_url=return_url,
            cancel_url=cancel_url,
        )
    except _billing_helpers.BillingConflictError as exc:
        if "Produktivbetrieb" in str(exc):
            raise PassForbiddenError(str(exc)) from exc
        raise PassConflictError(str(exc)) from exc
    except _billing_helpers.BillingValidationError as exc:
        raise PassValidationError(str(exc)) from exc

    tax_rate, net_cents, tax_cents = _billing_helpers.compute_tax_breakdown(gross_cents)
    billing_mode = "prepaid" if is_gift else "subscription"
    brand = pass_entitlement_service.pass_brand_name(db)
    interval_label = "Jahr" if billing_interval == "year" else "Monat"
    item_name = (
        f"{brand} – {plan.name} (Geschenk für {target_user.username})"
        if is_gift
        else f"{brand} – {plan.name} ({interval_label})"
    )

    order = ShopOrder(
        number=f"PASS-TMP-{secrets.token_hex(6).upper()}",
        user_id=user.id,
        status="pending_payment",
        currency=plan.currency or "EUR",
        billing_interval=billing_interval,
        billing_mode=billing_mode,
        months=months,
        discount_percent=0,
        coupon_code=clean_coupon_code,
        coupon_discount_cents=coupon_discount_cents,
        buyer_name=buyer["buyer_name"],
        buyer_street=buyer["buyer_street"],
        buyer_postal_code=buyer["buyer_postal_code"],
        buyer_city=buyer["buyer_city"],
        buyer_country=buyer["buyer_country"],
        buyer_email=buyer["buyer_email"],
        net_cents=net_cents,
        tax_cents=tax_cents,
        gross_cents=gross_cents,
        payment_provider=(
            "demo" if use_demo else ("coupon" if gross_cents == 0 else "stripe")
        ),
        withdrawal_immediate_consent_at=consent_at,
        withdrawal_consent_text_version=consent_version,
    )
    db.add(order)
    db.flush()
    order.number = shop_order_service.next_order_number(order)

    game_type_ref = (
        f"pass:{plan.id}:{target_user.id}" if is_gift else f"pass:{plan.id}"
    )
    order_item = ShopOrderItem(
        order_id=order.id,
        kind="pass",
        plan_id=None,
        addon_id=None,
        game_type=game_type_ref,
        name=item_name[:255],
        quantity=1,
        unit_price_cents=gross_before_coupon,
        tax_rate_percent=tax_rate,
        net_cents=net_cents,
        tax_cents=tax_cents,
        gross_cents=gross_cents,
    )
    db.add(order_item)
    db.flush()

    try:
        paid_or_pending_order, checkout_url = (
            _billing_helpers.finalize_one_time_order_checkout(
                db,
                order=order,
                order_item=order_item,
                user=user,
                coupon=coupon,
                use_demo=use_demo,
                resolved_return_url=resolved_return_url,
                resolved_cancel_url=resolved_cancel_url,
                idempotency_prefix="pass-checkout",
            )
        )
    except _billing_helpers.BillingConflictError as exc:
        raise PassConflictError(str(exc)) from exc
    except _billing_helpers.BillingServiceError as exc:
        raise PassServiceError(str(exc)) from exc

    return {
        "order_id": paid_or_pending_order.id,
        "order_number": paid_or_pending_order.number,
        "status": paid_or_pending_order.status,
        "gross_cents": paid_or_pending_order.gross_cents,
        "currency": paid_or_pending_order.currency,
        "checkout_url": checkout_url,
    }


def _parse_pass_order_item(item: ShopOrderItem, buyer_user_id: int) -> tuple[int, int] | None:
    if item.kind != "pass":
        return None
    m = _PASS_PLAN_GAME_TYPE_RE.match((item.game_type or "").strip())
    if not m:
        return None
    plan_id = int(m.group(1))
    target_user_id = int(m.group(2)) if m.group(2) else buyer_user_id
    return plan_id, target_user_id


def on_order_paid(db: Session, order: ShopOrder) -> None:
    """Aktiviert die gekaufte oder verschenkte Pass-Stufe bei Zahlungseingang."""
    items = (
        db.query(ShopOrderItem)
        .filter(ShopOrderItem.order_id == order.id, ShopOrderItem.kind == "pass")
        .all()
    )
    if not items:
        return

    for item in items:
        parsed = _parse_pass_order_item(item, order.user_id)
        if parsed is None:
            continue
        plan_id, target_user_id = parsed
        plan = db.get(PassPlan, plan_id)
        if plan is None:
            continue

        gift_event_id = f"pass_gift_applied:{order.id}"
        existing_for_order = (
            db.query(UserPassSubscription)
            .filter(UserPassSubscription.order_id == order.id)
            .first()
        )
        if existing_for_order is not None:
            continue
        if (
            db.query(ShopPaymentEvent.id)
            .filter(ShopPaymentEvent.event_id == gift_event_id)
            .first()
            is not None
        ):
            continue

        is_gift = target_user_id != order.user_id
        now = _now()
        interval = (
            order.billing_interval
            if order.billing_interval in ("month", "year")
            else "month"
        )
        months = order.months or (12 if interval == "year" else 1)

        if is_gift:
            # Ein Geschenk darf niemals ein laufendes bezahltes Stripe-Abo kuendigen
            # oder den Beschenkten auf eine niedrigere Stufe rueckstufen.
            existing_target = (
                db.query(UserPassSubscription)
                .filter(
                    UserPassSubscription.user_id == target_user_id,
                    UserPassSubscription.status.in_(("active", "past_due")),
                )
                .order_by(UserPassSubscription.id.desc())
                .with_for_update()
                .first()
            )
            if existing_target is not None and not _is_subscription_still_live(
                existing_target, now
            ):
                existing_target.status = "expired"
                existing_target.updated_at = now
                db.flush()
                existing_target = None

            if existing_target is not None:
                if _can_gift_extend_subscription(existing_target, plan):
                    existing_end = _utc(existing_target.current_period_end)
                    base = (
                        existing_end
                        if (existing_end is not None and existing_end > now)
                        else now
                    )
                    existing_target.current_period_end = _add_months(base, months)
                    if existing_target.plan_id != plan.id and _plan_rank(
                        plan
                    ) > _plan_rank(existing_target.plan):
                        existing_target.plan_id = plan.id
                    existing_target.status = "active"
                    existing_target.cancel_at_period_end = True
                    existing_target.updated_at = now
                    db.add(
                        ShopPaymentEvent(
                            event_id=gift_event_id,
                            event_type="pass_gift_applied",
                            order_id=order.id,
                            status="processed",
                        )
                    )
                    db.flush()
                    pass_entitlement_service.reconcile_user_after_pass_change(
                        db, target_user_id, reason="gift_extended"
                    )
                    brand = pass_entitlement_service.pass_brand_name(db)
                    _publish_pass_notice(
                        db,
                        user_id=target_user_id,
                        event_type="pass_activated",
                        title=f"{brand}: Stufe „{plan.name}“ verlängert",
                        body="Dein Pass wurde per Geschenk ohne Restzeitverlust verlängert.",
                    )
                else:
                    audit_service.record_privileged_action(
                        db,
                        user_id=order.user_id,
                        action="passes.gift.blocked_active_subscription",
                        target_type="shop_order",
                        target_id=order.id,
                        details={
                            "target_user_id": target_user_id,
                            "existing_sub_id": existing_target.id,
                            "existing_source": existing_target.source,
                            "existing_plan_id": existing_target.plan_id,
                            "gift_plan_id": plan.id,
                        },
                    )
                    db.flush()
                continue

        shop_sub = (
            db.query(ShopSubscription)
            .filter(ShopSubscription.order_item_id == item.id)
            .first()
        )
        if not is_gift:
            # Eigener Tarifwechsel: vorheriges Stripe-Abo endet zum Laufzeitende,
            # die neue Stufe gilt ab Zahlungseingang.
            _cancel_prior_active_subscriptions(
                db,
                user_id=target_user_id,
                reason=f"replaced_by_order:{order.id}",
                cancel_stripe=True,
            )

        source = (
            "gift"
            if is_gift
            else (
                "stripe"
                if (
                    order.payment_provider == "stripe"
                    and getattr(order, "billing_mode", "subscription") == "subscription"
                )
                else "prepaid"
            )
        )
        period_end = (
            _utc(shop_sub.current_period_end)
            if shop_sub is not None and shop_sub.current_period_end
            else _add_months(now, months)
        )
        sub = UserPassSubscription(
            user_id=target_user_id,
            plan_id=plan.id,
            status="active",
            source=source,
            billing_interval=interval,
            order_id=order.id,
            shop_subscription_id=shop_sub.id if shop_sub is not None else None,
            provider_reference=(
                shop_sub.provider_reference if shop_sub is not None else None
            ),
            started_at=now,
            current_period_end=period_end,
            cancel_at_period_end=(source in ("prepaid", "gift")),
        )
        db.add(sub)
        db.flush()
        pass_entitlement_service.reconcile_user_after_pass_change(
            db, target_user_id, reason="order_paid"
        )
        brand = pass_entitlement_service.pass_brand_name(db)
        _publish_pass_notice(
            db,
            user_id=target_user_id,
            event_type="pass_activated",
            title=f"{brand}: Stufe „{plan.name}“ aktiv",
            body=f"Deine Vorteile für {plan.name} sind jetzt freigeschaltet.",
        )


def sync_from_shop_subscription(db: Session, shop_sub: ShopSubscription) -> None:
    """Spiegelt Stripe-Abo-Änderungen (`ShopSubscription`) direkt auf `UserPassSubscription`."""
    pass_sub = (
        db.query(UserPassSubscription)
        .filter(UserPassSubscription.shop_subscription_id == shop_sub.id)
        .with_for_update()
        .first()
    )
    if pass_sub is None:
        pass_sub = (
            db.query(UserPassSubscription)
            .filter(UserPassSubscription.order_id == shop_sub.order_id)
            .with_for_update()
            .first()
        )
    if pass_sub is None:
        return
    if pass_sub.status == "cancelled":
        # Endgueltig gekuendigte oder abgeloeste Abos werden durch spaete
        # Stripe-Ereignisse nicht wiederbelebt.
        return
    if pass_sub.status == "expired":
        # Lokal abgelaufene Abos (z. B. nach 24h- oder Kulanz-Sweep) muessen
        # bei verspaetetem Stripe-Zahlungseingang wieder aktiv werden, sofern
        # die neue Periode in der Zukunft liegt, nicht erstattet wurde und kein
        # neueres aktives Abo existiert.
        shop_end = _utc(shop_sub.current_period_end)
        if shop_sub.status != "active" or shop_end is None or shop_end <= _now():
            return
        if pass_sub.order_id is not None:
            order_status = (
                db.query(ShopOrder.status)
                .filter(ShopOrder.id == pass_sub.order_id)
                .scalar()
            )
            if order_status == "refunded":
                return
        other_active = (
            db.query(UserPassSubscription.id)
            .filter(
                UserPassSubscription.user_id == pass_sub.user_id,
                UserPassSubscription.id != pass_sub.id,
                UserPassSubscription.status.in_(("active", "past_due")),
            )
            .first()
        )
        if other_active is not None:
            return

    if shop_sub.provider_reference and not pass_sub.provider_reference:
        pass_sub.provider_reference = shop_sub.provider_reference
    pass_sub.cancel_at_period_end = bool(shop_sub.cancel_at_period_end)
    if shop_sub.current_period_end is not None:
        pass_sub.current_period_end = shop_sub.current_period_end

    old_status = pass_sub.status
    if shop_sub.status in ("active", "past_due", "cancelled"):
        pass_sub.status = shop_sub.status
    pass_sub.updated_at = _now()
    db.flush()

    if pass_sub.status == "cancelled" and old_status != "cancelled":
        pass_entitlement_service.reconcile_user_after_pass_change(
            db, pass_sub.user_id, reason="subscription_cancelled"
        )
    elif old_status == "expired" and pass_sub.status == "active":
        pass_entitlement_service.reconcile_user_after_pass_change(
            db, pass_sub.user_id, reason="subscription_reactivated"
        )


def on_order_refunded(db: Session, order: ShopOrder) -> None:
    """Widerruft den Pass nach Erstattung oder Chargeback sofort fail-closed."""
    subs = (
        db.query(UserPassSubscription)
        .filter(UserPassSubscription.order_id == order.id)
        .with_for_update()
        .all()
    )
    if not subs:
        return
    affected_users: set[int] = set()
    for sub in subs:
        if sub.status in ("active", "past_due"):
            sub.status = "cancelled"
            sub.cancel_at_period_end = True
            sub.updated_at = _now()
            affected_users.add(sub.user_id)
    db.flush()
    for uid in affected_users:
        pass_entitlement_service.reconcile_user_after_pass_change(
            db, uid, reason=f"order_refunded:{order.id}"
        )


def cancel_my_pass_subscription(db: Session, user: User) -> dict[str, Any]:
    _require_passes_enabled(db)
    sub = pass_entitlement_service.get_active_subscription(db, user.id)
    if sub is None:
        raise PassNotFoundError("Kein aktives Pass-Abonnement vorhanden.")
    if sub.source in ("admin",):
        raise PassConflictError(
            "Eine manuell zugewiesene Stufe kann nur vom Betreiber geändert werden."
        )
    if sub.cancel_at_period_end:
        return _serialize_subscription(sub)

    if sub.source == "stripe" and sub.provider_reference:
        try:
            stripe_service.cancel_subscription_at_period_end(sub.provider_reference)
        except stripe_service.StripeError as exc:
            raise PassServiceError(
                f"Stripe-Kündigung fehlgeschlagen: {exc}"
            ) from exc

    if sub.shop_subscription_id is not None:
        shop_sub = db.get(ShopSubscription, sub.shop_subscription_id)
        if shop_sub is not None:
            shop_sub.cancel_at_period_end = True
    sub.cancel_at_period_end = True
    sub.updated_at = _now()
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="passes.subscription.cancel",
        target_type="user_pass_subscription",
        target_id=sub.id,
        details={"plan_id": sub.plan_id},
    )
    db.commit()
    db.refresh(sub)
    return _serialize_subscription(sub)


def reactivate_my_pass_subscription(db: Session, user: User) -> dict[str, Any]:
    _require_passes_enabled(db)
    sub = pass_entitlement_service.get_active_subscription(db, user.id)
    if sub is None:
        raise PassNotFoundError("Kein aktives Pass-Abonnement vorhanden.")
    if sub.source != "stripe" or not sub.provider_reference:
        raise PassConflictError(
            "Dieses Abonnement kann nicht direkt verlängert werden."
        )
    try:
        stripe_service.reactivate_subscription(sub.provider_reference)
    except stripe_service.StripeError as exc:
        raise PassServiceError(f"Reaktivierung fehlgeschlagen: {exc}") from exc

    if sub.shop_subscription_id is not None:
        shop_sub = db.get(ShopSubscription, sub.shop_subscription_id)
        if shop_sub is not None:
            shop_sub.cancel_at_period_end = False
    sub.cancel_at_period_end = False
    sub.updated_at = _now()
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="passes.subscription.reactivate",
        target_type="user_pass_subscription",
        target_id=sub.id,
        details={"plan_id": sub.plan_id},
    )
    db.commit()
    db.refresh(sub)
    return _serialize_subscription(sub)


def expire_due_pass_subscriptions(db: Session, *, now: datetime | None = None) -> int:
    """Beendet abgelaufene befristete/Prepaid-/gekündigte Pass-Abos und räumt Ansprüche auf."""
    jetzt = now or _now()
    # `past_due` gehoert dazu: sonst bliebe ein Konto mit fehlgeschlagener
    # Abbuchung fuer immer im Kulanz-Zustand.
    due_rows = (
        db.query(UserPassSubscription)
        .filter(
            UserPassSubscription.status.in_(("active", "past_due")),
            UserPassSubscription.current_period_end.isnot(None),
            UserPassSubscription.current_period_end <= jetzt,
        )
        .all()
    )
    if not due_rows:
        return 0
    expired_users: list[int] = []
    for sub in due_rows:
        if sub.status == "past_due":
            ende = _utc(sub.current_period_end)
            if ende is not None and ende + pass_entitlement_service.PAST_DUE_GRACE > jetzt:
                continue
        # Laufende Stripe-Abos ohne Kündigung warten noch kurz auf `invoice.paid`,
        # sofern sie nicht bereits auf `cancel_at_period_end` stehen.
        if (
            sub.source == "stripe"
            and not sub.cancel_at_period_end
            and _utc(sub.current_period_end) is not None
            and (_utc(sub.current_period_end) + timedelta(hours=24)) > jetzt  # type: ignore[operator]
        ):
            continue
        sub.status = "expired"
        sub.updated_at = jetzt
        expired_users.append(sub.user_id)

    db.flush()
    for uid in expired_users:
        pass_entitlement_service.reconcile_user_after_pass_change(
            db, uid, reason="period_expired"
        )
    if expired_users:
        db.commit()
    return len(expired_users)


def get_profile_pass_summary(db: Session, user_id: int) -> dict[str, Any] | None:
    if not passes_enabled(db=db):
        return None
    user = db.get(User, user_id)
    if user is None:
        return None
    plan = pass_entitlement_service.get_effective_pass_plan(
        db, user, ignore_owner_bypass=True
    )
    if plan is None:
        return None
    return {
        "brand_name": pass_entitlement_service.pass_brand_name(db),
        "plan_name": plan.name,
        "plan_slug": plan.slug,
        "badge_text": plan.profile_badge_text,
        "accent_color": plan.accent_color,
        "is_paid": not plan.is_default_free,
        **pass_icon_service.build_pass_icon_urls(plan),
    }


# ── Admin-Verwaltung (`passes.manage`) ────────────────────────────────────────


def _plan_fields_from_payload(
    db: Session,
    data: dict[str, Any],
) -> tuple[dict[str, Any], list[tuple[int, bool]] | None, list[int] | None]:
    out = dict(data)
    assigned_raw = out.pop("assigned_cosmetics", None)
    role_ids = _normalize_plan_role_ids(db, out.pop("role_ids", None))
    if "ai_model_access" in out:
        access = out.pop("ai_model_access")
        legacy = out.pop("ai_allowed_models", None)
        source = access if (access or legacy is None) else legacy
        out["ai_allowed_models_json"] = json.dumps(
            ai_quota_service.normalize_model_access_list(source),
            ensure_ascii=False,
        )
    elif "ai_allowed_models" in out:
        legacy = out.pop("ai_allowed_models")
        out["ai_allowed_models_json"] = (
            json.dumps(
                ai_quota_service.normalize_model_access_list(legacy),
                ensure_ascii=False,
            )
            if legacy is not None
            else None
        )
    return out, _normalize_plan_cosmetics(assigned_raw), role_ids


def _normalize_plan_role_ids(db: Session, raw: Any) -> list[int] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise PassValidationError("Ungültige Rollen-Zuweisung.")
    parsed: set[int] = set()
    for entry in raw:
        if isinstance(entry, bool):
            raise PassValidationError("Ungültige Rollen-IDs.")
        try:
            role_id = int(entry)
        except (TypeError, ValueError) as exc:
            raise PassValidationError("Ungültige Rollen-IDs.") from exc
        if role_id <= 0:
            raise PassValidationError("Ungültige Rollen-IDs.")
        parsed.add(role_id)
    if not parsed:
        return []
    existing = {
        int(row[0])
        for row in db.query(Role.id).filter(Role.id.in_(sorted(parsed))).all()
    }
    missing = sorted(parsed - existing)
    if missing:
        raise PassValidationError(f"Unbekannte Rollen-IDs: {missing}")
    return sorted(parsed)


def _ensure_plan_roles_allowed(
    db: Session,
    actor: User,
    role_ids: list[int] | None,
) -> None:
    """Prueft Rollen einer Pass-Stufe gegen Admin-Sperre und Rechte-Eskalation."""
    if not role_ids:
        return
    keys: set[str] = set()
    for role_id in role_ids:
        role = role_service.get_role(db, role_id)
        if role is None:
            raise PassValidationError(f"Unbekannte Rollen-IDs: {[role_id]}")
        if role.is_system and role.name == SYSTEM_ROLE_ADMIN and not actor.is_owner:
            raise PassForbiddenError(
                "Nur Owner kann die admin-Rolle einer Pass-Stufe zuweisen."
            )
        keys.update(role_service.role_permission_keys(db, role.id))
    try:
        rechtevergabe_service.ensure_no_global_escalation(db, actor, sorted(keys))
    except rechtevergabe_service.RechteFehler as exc:
        raise PassForbiddenError(exc.detail) from exc


def _replace_plan_roles(
    db: Session,
    plan_id: int,
    role_ids: list[int] | None,
) -> None:
    if role_ids is None:
        return
    db.query(PassPlanRole).filter(PassPlanRole.plan_id == plan_id).delete(
        synchronize_session=False
    )
    for role_id in role_ids:
        db.add(PassPlanRole(plan_id=plan_id, role_id=role_id, origin="operator"))
    db.flush()


def _normalize_plan_cosmetics(raw: Any) -> list[tuple[int, bool]] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise PassValidationError("Ungültige Kosmetik-Zuweisung.")
    parsed: dict[int, bool] = {}
    for entry in raw:
        if hasattr(entry, "model_dump"):
            entry = entry.model_dump()
        if not isinstance(entry, dict):
            raise PassValidationError("Ungültige Kosmetik-Zuweisung.")
        try:
            cosmetic_id = int(entry.get("cosmetic_id"))
        except (TypeError, ValueError) as exc:
            raise PassValidationError("Ungültige Kosmetik-Zuweisung.") from exc
        if cosmetic_id <= 0:
            raise PassValidationError("Ungültige Kosmetik-Zuweisung.")
        parsed[cosmetic_id] = bool(entry.get("keep_on_end", False))
    return list(parsed.items())


def _validate_plan_cosmetics(
    db: Session,
    items: list[tuple[int, bool]] | None,
) -> None:
    if not items:
        return
    for cosmetic_id, _ in items:
        item = db.get(CosmeticItem, cosmetic_id)
        if item is None or item.owner_user_id is not None:
            raise PassValidationError(
                "Es können nur globale Kosmetik-Artikel aus dem Katalog zugewiesen werden."
            )


def _replace_plan_cosmetics(
    db: Session,
    plan_id: int,
    items: list[tuple[int, bool]] | None,
) -> None:
    if items is None:
        return
    db.query(PassPlanCosmetic).filter(
        PassPlanCosmetic.plan_id == plan_id
    ).delete(synchronize_session=False)
    for cosmetic_id, keep_on_end in items:
        db.add(
            PassPlanCosmetic(
                plan_id=plan_id,
                cosmetic_id=cosmetic_id,
                keep_on_end=keep_on_end,
            )
        )
    db.flush()


def list_plan_ai_providers_admin(db: Session) -> list[dict[str, Any]]:
    """Aktive Chat-Provider mit freigegebenen Modellen fuer die Stufen-Auswahl."""
    from services import ai_provider_service, ai_router_service

    providers = (
        db.query(AiProvider)
        .order_by(AiProvider.name.asc(), AiProvider.id.asc())
        .all()
    )
    result: list[dict[str, Any]] = []
    for provider in providers:
        if (
            not provider.enabled
            or getattr(provider, "standard_enabled", True) is False
            or ai_router_service.is_router_provider(provider)
            or not ai_provider_service.fuer_chat(provider)
        ):
            continue
        result.append(
            {
                "id": int(provider.id),
                "name": provider.name,
                "provider_kind": provider.provider_kind,
                "default_model": provider.default_model,
                "enabled_models": ai_provider_service.freigegebene_modelle(provider),
                "allow_all_models": bool(getattr(provider, "allow_all_models", False)),
            }
        )
    return result


def get_plan_capabilities(db: Session, plan_id: int) -> dict[str, Any]:
    """Welche Rechte die mit einer Stufe verknuepften Rollen geben."""
    plan = db.get(PassPlan, plan_id)
    if plan is None or not plan.active:
        raise PassNotFoundError("Pass-Stufe nicht gefunden oder deaktiviert.")
    role_ids = [int(binding.role_id) for binding in (plan.role_bindings or [])]
    if not role_ids:
        return {"plan_id": int(plan.id), "permissions": []}
    keys = {
        str(row[0])
        for row in db.query(RolePermission.permission_key)
        .filter(RolePermission.role_id.in_(role_ids))
        .distinct()
        .all()
    }
    catalog = {
        p.key: p for p in (*GLOBAL_PERMISSIONS, *SERVER_PERMISSIONS)
    }
    ordered = sorted(
        keys,
        key=lambda key: (
            0 if key.startswith("ai.") else 1,
            getattr(catalog.get(key), "label", key).casefold(),
            key,
        ),
    )
    permissions = []
    for key in ordered:
        definition = catalog.get(key)
        permissions.append(
            {
                "key": key,
                "label": definition.label if definition is not None else key,
                "group": definition.group if definition is not None else "",
            }
        )
    return {"plan_id": int(plan.id), "permissions": permissions}


def list_plans_admin(db: Session) -> list[dict[str, Any]]:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    plans = (
        db.query(PassPlan)
        .order_by(PassPlan.sort_order.asc(), PassPlan.id.asc())
        .all()
    )
    counts = dict(
        db.query(
            UserPassSubscription.plan_id,
            func.count(UserPassSubscription.id),
        )
        .filter(UserPassSubscription.status.in_(("active", "past_due")))
        .group_by(UserPassSubscription.plan_id)
        .all()
    )
    return [
        _serialize_plan(p, subscriber_count=int(counts.get(p.id, 0)), include_roles=True)
        for p in plans
    ]


def create_plan_admin(
    db: Session,
    actor: User,
    payload: PassPlanCreateRequest,
) -> dict[str, Any]:
    if db.query(PassPlan.id).count() >= pass_entitlement_service.MAX_PASS_PLANS:
        raise PassConflictError(
            f"Es sind höchstens {pass_entitlement_service.MAX_PASS_PLANS} Pass-Stufen möglich. "
            "Lösche zuerst eine bestehende Stufe."
        )
    slug = _normalize_slug(payload.slug, payload.name)
    if (
        db.query(PassPlan.id)
        .filter(func.lower(PassPlan.slug) == slug.lower())
        .first()
        is not None
    ):
        raise PassConflictError(f"Der Stufen-Slug „{slug}“ ist bereits vergeben.")

    fields, assigned_cosmetics, role_ids = _plan_fields_from_payload(
        db, payload.model_dump(exclude_unset=False)
    )
    _ensure_plan_roles_allowed(db, actor, role_ids)
    _validate_plan_cosmetics(db, assigned_cosmetics)
    fields["slug"] = slug
    if fields.get("is_default_free"):
        fields["monthly_price_cents"] = 0
        fields["yearly_price_cents"] = None
        fields["active"] = True
        db.query(PassPlan).filter(PassPlan.is_default_free.is_(True)).update(
            {"is_default_free": False}, synchronize_session=False
        )

    now = _now()
    plan = PassPlan(**fields, created_at=now, updated_at=now)
    db.add(plan)
    try:
        db.flush()
        _replace_plan_cosmetics(db, plan.id, assigned_cosmetics)
        _replace_plan_roles(db, plan.id, role_ids or [])
    except IntegrityError as exc:
        db.rollback()
        raise PassConflictError("Pass-Stufe konnte wegen Konflikt nicht gespeichert werden.") from exc

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.plan.created",
        target_type="pass_plan",
        target_id=plan.id,
        details={"slug": plan.slug, "name": plan.name},
    )
    db.commit()
    db.refresh(plan)
    return _serialize_plan(plan, include_roles=True)


def update_plan_admin(
    db: Session,
    actor: User,
    plan_id: int,
    payload: PassPlanUpdateRequest,
) -> dict[str, Any]:
    plan = db.query(PassPlan).filter(PassPlan.id == plan_id).first()
    if plan is None:
        raise PassNotFoundError("Pass-Stufe nicht gefunden.")

    raw = payload.model_dump(exclude_unset=True)
    fields, assigned_cosmetics, role_ids = _plan_fields_from_payload(db, raw)
    if role_ids is not None:
        _ensure_plan_roles_allowed(db, actor, role_ids)
    _validate_plan_cosmetics(db, assigned_cosmetics)

    if "slug" in fields and fields["slug"] is not None:
        new_slug = _normalize_slug(fields["slug"], plan.name)
        dup = (
            db.query(PassPlan.id)
            .filter(func.lower(PassPlan.slug) == new_slug.lower(), PassPlan.id != plan.id)
            .first()
        )
        if dup is not None:
            raise PassConflictError(f"Der Stufen-Slug „{new_slug}“ ist bereits vergeben.")
        fields["slug"] = new_slug

    if fields.get("is_default_free") is True and not plan.is_default_free:
        db.query(PassPlan).filter(
            PassPlan.is_default_free.is_(True), PassPlan.id != plan.id
        ).update({"is_default_free": False}, synchronize_session=False)
        fields["monthly_price_cents"] = 0
        fields["yearly_price_cents"] = None
        fields["active"] = True
    elif fields.get("is_default_free") is False and plan.is_default_free:
        raise PassValidationError(
            "Es muss immer eine Standard-Free-Stufe vorhanden bleiben. "
            "Markiere zuerst eine andere Stufe als Standard."
        )

    if plan.is_default_free and fields.get("active") is False:
        raise PassValidationError("Die Standard-Free-Stufe darf nicht deaktiviert werden.")

    if plan.active and fields.get("active") is False:
        aktives_abo = (
            db.query(UserPassSubscription.id)
            .filter(
                UserPassSubscription.plan_id == plan.id,
                UserPassSubscription.status.in_(("active", "past_due")),
            )
            .first()
        )
        if aktives_abo is not None:
            raise PassConflictError(
                "Diese Stufe hat noch aktive Abonnements und kann nicht deaktiviert werden."
            )

    for key, val in fields.items():
        setattr(plan, key, val)

    if plan.is_default_free:
        plan.monthly_price_cents = 0
        plan.yearly_price_cents = None
    plan.updated_at = _now()
    old_role_ids = sorted(int(row.role_id) for row in (plan.role_bindings or []))
    if role_ids is not None:
        _replace_plan_roles(db, plan.id, role_ids)
        plan_role_changed = sorted(role_ids) != old_role_ids
    else:
        plan_role_changed = False
    if assigned_cosmetics is not None:
        old_cosmetics = sorted(
            (int(row.cosmetic_id), bool(row.keep_on_end))
            for row in (plan.cosmetic_assignments or [])
        )
        _replace_plan_cosmetics(db, plan.id, assigned_cosmetics)
        if sorted(assigned_cosmetics) != old_cosmetics:
            subscriber_ids = [
                int(uid)
                for (uid,) in db.query(UserPassSubscription.user_id)
                .filter(
                    UserPassSubscription.plan_id == plan.id,
                    UserPassSubscription.status.in_(("active", "past_due")),
                )
                .distinct()
                .all()
            ]
            for uid in subscriber_ids:
                pass_entitlement_service.reconcile_user_after_pass_change(
                    db, uid, reason="plan_cosmetics_updated"
                )

    if plan_role_changed:
        db.expire(plan, ["role_bindings"])
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.plan.updated",
        target_type="pass_plan",
        target_id=plan.id,
        details={"slug": plan.slug, "fields": sorted(fields.keys())},
    )
    db.commit()
    db.refresh(plan)
    return _serialize_plan(plan, include_roles=True)


def delete_plan_admin(db: Session, actor: User, plan_id: int) -> None:
    plan = db.query(PassPlan).filter(PassPlan.id == plan_id).first()
    if plan is None:
        raise PassNotFoundError("Pass-Stufe nicht gefunden.")
    if plan.is_default_free:
        raise PassValidationError("Die Standard-Free-Stufe kann nicht gelöscht werden.")

    has_subs = (
        db.query(UserPassSubscription.id)
        .filter(UserPassSubscription.plan_id == plan.id)
        .first()
        is not None
    )
    if has_subs:
        raise PassConflictError(
            "Diese Stufe besitzt noch aktive oder historische Abonnements und kann "
            "stattdessen deaktiviert werden."
        )

    slug = plan.slug
    old_icon = plan.icon_filename
    old_static_icon = plan.icon_static_filename
    db.delete(plan)
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.plan.deleted",
        target_type="pass_plan",
        target_id=plan_id,
        details={"slug": slug},
    )
    db.commit()
    pass_icon_service.delete_pass_icon_files(old_icon, old_static_icon)


def _subscriber_count(db: Session, plan_id: int) -> int:
    return int(
        db.query(func.count(UserPassSubscription.id))
        .filter(
            UserPassSubscription.plan_id == plan_id,
            UserPassSubscription.status.in_(("active", "past_due")),
        )
        .scalar()
        or 0
    )


def upload_plan_icon_admin(
    db: Session,
    actor: User,
    plan_id: int,
    raw_bytes: bytes,
) -> dict[str, Any]:
    plan = db.query(PassPlan).filter(PassPlan.id == plan_id).first()
    if plan is None:
        raise PassNotFoundError("Pass-Stufe nicht gefunden.")

    old_icon = plan.icon_filename
    old_static_icon = plan.icon_static_filename
    new_icon, new_static, is_animated, version = pass_icon_service.save_pass_icon(
        plan.id, raw_bytes
    )

    plan.icon_filename = new_icon
    plan.icon_static_filename = new_static
    plan.icon_is_animated = is_animated
    plan.icon_version = version
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.plan.icon_updated",
        target_type="pass_plan",
        target_id=plan.id,
        details={"slug": plan.slug, "is_animated": is_animated},
    )
    try:
        db.commit()
    except Exception:
        pass_icon_service.delete_pass_icon_files(new_icon, new_static)
        raise
    db.refresh(plan)
    pass_icon_service.delete_pass_icon_files(old_icon, old_static_icon)
    return _serialize_plan(plan, subscriber_count=_subscriber_count(db, plan.id), include_roles=True)


def delete_plan_icon_admin(
    db: Session,
    actor: User,
    plan_id: int,
) -> dict[str, Any]:
    plan = db.query(PassPlan).filter(PassPlan.id == plan_id).first()
    if plan is None:
        raise PassNotFoundError("Pass-Stufe nicht gefunden.")

    old_icon = plan.icon_filename
    old_static_icon = plan.icon_static_filename
    plan.icon_filename = None
    plan.icon_static_filename = None
    plan.icon_is_animated = False
    plan.icon_version = None
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.plan.icon_deleted",
        target_type="pass_plan",
        target_id=plan.id,
        details={"slug": plan.slug},
    )
    db.commit()
    db.refresh(plan)
    pass_icon_service.delete_pass_icon_files(old_icon, old_static_icon)
    return _serialize_plan(plan, subscriber_count=_subscriber_count(db, plan.id), include_roles=True)


def get_plan_icon_asset(
    db: Session,
    plan_id: int,
    *,
    static: bool = False,
    version: str | None = None,
) -> tuple[bytes, str, bool]:
    plan = db.query(PassPlan).filter(PassPlan.id == plan_id).first()
    if plan is None or not plan.icon_filename:
        raise PassNotFoundError("Pass-Stufen-Icon nicht gefunden.")
    result = pass_icon_service.read_pass_icon_bytes(plan, static=static)
    if result is None:
        raise PassNotFoundError("Pass-Stufen-Icon nicht gefunden.")
    raw, etag = result
    is_versioned = bool(version and plan.icon_version and version == plan.icon_version)
    return raw, etag, is_versioned


def reset_default_plans_admin(db: Session, actor: User) -> list[dict[str, Any]]:
    pass_entitlement_service.ensure_default_pass_plans(db, restore_missing=True)
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.plan.reset_defaults",
        target_type="pass_plan",
        target_id=0,
        details={},
    )
    db.commit()
    return list_plans_admin(db)


def list_subscribers_admin(db: Session) -> list[dict[str, Any]]:
    rows = (
        db.query(UserPassSubscription, User, PassPlan)
        .join(User, User.id == UserPassSubscription.user_id)
        .join(PassPlan, PassPlan.id == UserPassSubscription.plan_id)
        .filter(UserPassSubscription.status.in_(("active", "past_due")))
        .order_by(UserPassSubscription.updated_at.desc(), UserPassSubscription.id.desc())
        .all()
    )
    return [
        {
            "subscription_id": sub.id,
            "user_id": u.id,
            "username": u.username,
            "avatar_url": u.avatar_url,
            "plan_id": p.id,
            "plan_name": p.name,
            "plan_slug": p.slug,
            "status": sub.status,
            "source": sub.source,
            "billing_interval": sub.billing_interval,
            "started_at": sub.started_at,
            "current_period_end": sub.current_period_end,
            "cancel_at_period_end": bool(sub.cancel_at_period_end),
            "admin_note": sub.admin_note,
        }
        for sub, u, p in rows
    ]


def search_users_admin(db: Session, *, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
    q = db.query(User).filter(User.is_active.is_(True))
    clean = (query or "").strip()
    if clean:
        q = q.filter(User.username.ilike(f"%{clean}%"))
    users = q.order_by(User.username.asc()).limit(max(1, min(limit, 50))).all()
    out: list[dict[str, Any]] = []
    for u in users:
        sub = pass_entitlement_service.get_active_subscription(db, u.id)
        out.append(
            {
                "username": u.username,
                "is_active": bool(u.is_active),
                "current_plan_name": sub.plan.name if (sub and sub.plan) else None,
            }
        )
    return out


def _ensure_admin_pass_target_allowed(
    db: Session,
    actor: User,
    target: User,
    *,
    owner_msg: str,
    self_msg: str,
) -> None:
    if target.is_owner:
        raise PassForbiddenError(owner_msg)
    if target.id == actor.id:
        raise PassForbiddenError(self_msg)
    try:
        rechtevergabe_service.ensure_no_user_escalation(db, actor, target)
    except rechtevergabe_service.RechteFehler as exc:
        raise PassForbiddenError(exc.detail) from exc


def assign_plan_admin(
    db: Session,
    actor: User,
    *,
    username: str,
    plan_id: int,
    duration_days: int | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    target = (
        db.query(User)
        .filter(func.lower(User.username) == username.strip().lower())
        .first()
    )
    if target is None:
        raise PassNotFoundError("Benutzer nicht gefunden.")

    plan = db.query(PassPlan).filter(PassPlan.id == plan_id).first()
    if plan is None or not plan.active:
        raise PassNotFoundError("Pass-Stufe nicht gefunden oder deaktiviert.")
    if plan.is_default_free:
        raise PassValidationError(
            "Um auf Free zurückzustufen, nutze bitte „Zuweisung entziehen“."
        )
    _ensure_admin_pass_target_allowed(
        db,
        actor,
        target,
        owner_msg="Dem Owner-Konto kann keine Pass-Stufe zugewiesen werden.",
        self_msg="Du kannst dir keine eigene Pass-Stufe zuweisen.",
    )
    _ensure_plan_roles_allowed(
        db, actor, [int(binding.role_id) for binding in (plan.role_bindings or [])]
    )

    _cancel_prior_active_subscriptions(
        db,
        user_id=target.id,
        reason=f"admin_assign:{actor.id}",
        cancel_stripe=True,
    )

    now = _now()
    period_end = (
        now + timedelta(days=int(duration_days)) if duration_days is not None else None
    )
    sub = UserPassSubscription(
        user_id=target.id,
        plan_id=plan.id,
        status="active",
        source="admin",
        billing_interval="unlimited" if period_end is None else "month",
        started_at=now,
        current_period_end=period_end,
        cancel_at_period_end=False,
        assigned_by=actor.id,
        admin_note=(note or "").strip()[:500] or None,
    )
    db.add(sub)
    db.flush()
    pass_entitlement_service.reconcile_user_after_pass_change(
        db, target.id, reason="admin_assign"
    )
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.admin.assign",
        target_type="user",
        target_id=target.id,
        details={
            "username": target.username,
            "plan_id": plan.id,
            "plan_slug": plan.slug,
            "duration_days": duration_days,
        },
    )
    db.commit()
    db.refresh(sub)

    brand = pass_entitlement_service.pass_brand_name(db)
    _publish_pass_notice(
        db,
        user_id=target.id,
        event_type="pass_assigned",
        title=f"{brand}: Stufe „{plan.name}“ freigeschaltet",
        body=f"Ein Administrator hat deinem Konto die Stufe „{plan.name}“ zugewiesen.",
    )
    return {
        "subscription_id": sub.id,
        "user_id": target.id,
        "username": target.username,
        "avatar_url": target.avatar_url,
        "plan_id": plan.id,
        "plan_name": plan.name,
        "plan_slug": plan.slug,
        "status": sub.status,
        "source": sub.source,
        "billing_interval": sub.billing_interval,
        "started_at": sub.started_at,
        "current_period_end": sub.current_period_end,
        "cancel_at_period_end": False,
        "admin_note": sub.admin_note,
    }


def revoke_plan_admin(
    db: Session,
    actor: User,
    *,
    username: str,
    reason: str,
) -> dict[str, Any]:
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 3:
        raise PassValidationError("Bitte einen nachvollziehbaren Grund angeben.")

    target = (
        db.query(User)
        .filter(func.lower(User.username) == username.strip().lower())
        .first()
    )
    if target is None:
        raise PassNotFoundError("Benutzer nicht gefunden.")

    _ensure_admin_pass_target_allowed(
        db,
        actor,
        target,
        owner_msg="Dem Owner-Konto kann keine Pass-Stufe entzogen werden.",
        self_msg="Du kannst dir deine eigene Pass-Stufe nicht über die Verwaltung entziehen.",
    )

    active_subs = (
        db.query(UserPassSubscription)
        .filter(
            UserPassSubscription.user_id == target.id,
            UserPassSubscription.status.in_(("active", "past_due")),
        )
        .with_for_update()
        .all()
    )
    if not active_subs:
        raise PassNotFoundError(
            "Für diesen Benutzer ist aktuell keine bezahlte oder zugewiesene Pass-Stufe aktiv."
        )

    _cancel_prior_active_subscriptions(
        db,
        user_id=target.id,
        reason=f"admin_revoke:{clean_reason}",
        cancel_stripe=True,
    )
    reconcile_res = pass_entitlement_service.reconcile_user_after_pass_change(
        db, target.id, reason=f"admin_revoke:{clean_reason}"
    )
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.admin.revoke",
        target_type="user",
        target_id=target.id,
        details={
            "username": target.username,
            "reason": clean_reason,
            **reconcile_res,
        },
    )
    db.commit()

    brand = pass_entitlement_service.pass_brand_name(db)
    _publish_pass_notice(
        db,
        user_id=target.id,
        event_type="pass_revoked",
        title=f"{brand}: Rückstufung auf Free",
        body=f"Deine zugewiesene Pass-Stufe wurde beendet ({clean_reason}).",
    )
    return {
        "revoked": True,
        "username": target.username,
        **reconcile_res,
    }
