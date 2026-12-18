"""Singra-Werkzeuge für die Pass-Planung (Konto-Abo-Stufen lesen & vorschlagen)."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from models import (
    PassPlan,
    Role,
    ShopCoupon,
    Team,
    TeamMember,
    User,
    UserPassSubscription,
)
from services import ai_memory_service, pass_entitlement_service, pass_service, rechtevergabe_service, role_service
from services.permission_catalog import SYSTEM_ROLE_ADMIN
from services.ai_redaction import redact_sensitive_text
from services.ai_tool_spec import spaet, spaet_vorschlag, werkzeug
from services.ai_tools.base import _RATIONALE_REQUIRED, _RATIONALE_SCHEMA, _function
from services.dis_client import DisDecryptionError, DisSidecarError


_MAX_PERSONAL_MEMORIES = 20
_MAX_TEAM_MEMORIES = 20


def _collect_planning_memories(
    db: Session,
    user: User,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    personal_out: list[dict[str, Any]] = []
    team_out: list[dict[str, Any]] = []
    unavailable = False

    try:
        page = ai_memory_service.personal_entries(db, user, offset=0, status="aktiv")
        for row, plain in page.eintraege[:_MAX_PERSONAL_MEMORIES]:
            personal_out.append(
                {
                    "scope": row.scope,
                    "title": redact_sensitive_text(row.titel or "")[:100] or None,
                    "content": redact_sensitive_text(plain)[:300],
                }
            )
    except (DisSidecarError, DisDecryptionError, HTTPException):
        unavailable = True

    team_rows = (
        db.query(Team.id, Team.name)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .filter(TeamMember.user_id == user.id)
        .order_by(Team.id.asc())
        .all()
    )
    for team_id, team_name in team_rows:
        if len(team_out) >= _MAX_TEAM_MEMORIES:
            break
        try:
            page = ai_memory_service.scope_entries(
                db, user, "team", None, int(team_id), offset=0, status="aktiv"
            )
            for row, plain in page.eintraege:
                if len(team_out) >= _MAX_TEAM_MEMORIES:
                    break
                team_out.append(
                    {
                        "team_name": redact_sensitive_text(str(team_name or ""))[:80],
                        "title": redact_sensitive_text(row.titel or "")[:100] or None,
                        "content": redact_sensitive_text(plain)[:300],
                    }
                )
        except (DisSidecarError, DisDecryptionError, HTTPException):
            unavailable = True

    return personal_out, team_out, unavailable


def _read_pass_planning_context(
    db: Session, *, user: User, arguments: dict, lauf: dict | None = None
) -> dict[str, Any]:
    from services.ai_proposals.pass_proposals import require_pass_manage

    require_pass_manage(db, user)
    pass_entitlement_service.ensure_default_pass_plans(db)

    active_modules = pass_service._active_modules(db)
    plans = (
        db.query(PassPlan)
        .order_by(PassPlan.sort_order.asc(), PassPlan.id.asc())
        .all()
    )
    sub_counts = dict(
        db.query(
            UserPassSubscription.plan_id,
            func.count(UserPassSubscription.id),
        )
        .filter(UserPassSubscription.status.in_(("active", "past_due")))
        .group_by(UserPassSubscription.plan_id)
        .all()
    )

    plans_summary = []
    for p in plans:
        role_ids, role_details, has_ai_role, has_linked_roles = pass_service._plan_role_data(p)
        plans_summary.append(
            {
                "id": p.id,
                "slug": p.slug,
                "name": p.name,
                "tagline": p.tagline,
                "sort_order": int(p.sort_order),
                "is_default_free": bool(p.is_default_free),
                "is_featured": bool(p.is_featured),
                "active": bool(p.active),
                "monthly_price_cents": int(p.monthly_price_cents),
                "yearly_price_cents": p.yearly_price_cents,
                "currency": p.currency,
                "ai_daily_token_limit": p.ai_daily_token_limit,
                "ai_monthly_token_limit": p.ai_monthly_token_limit,
                "ai_router_only": bool(p.ai_router_only),
                "vault_quota_mb": p.vault_quota_mb,
                "ai_max_projects": p.ai_max_projects,
                "ai_project_storage_mb": p.ai_project_storage_mb,
                "max_backups_per_server": p.max_backups_per_server,
                "max_backup_storage_mb": p.max_backup_storage_mb,
                "auto_backups_enabled": bool(p.auto_backups_enabled),
                "max_active_lifetime_servers": p.max_active_lifetime_servers,
                "max_teams_owned": p.max_teams_owned,
                "max_team_members": p.max_team_members,
                "can_use_animated_cosmetics": bool(p.can_use_animated_cosmetics),
                "can_upload_custom_cosmetics": bool(p.can_upload_custom_cosmetics),
                "max_custom_cosmetics": (
                    None if p.max_custom_cosmetics is None else int(p.max_custom_cosmetics)
                ),
                "includes_catalog_cosmetics": bool(p.includes_catalog_cosmetics),
                "profile_badge_text": p.profile_badge_text,
                "role_ids": role_ids,
                "roles": role_details,
                "has_ai_role": has_ai_role,
                "has_linked_roles": has_linked_roles,
                "subscriber_count": int(sub_counts.get(p.id, 0)),
            }
        )

    available_roles: list[dict[str, Any]] = []
    for r in db.query(Role).order_by(Role.name.asc(), Role.id.asc()).all():
        perm_keys = sorted(role_service.role_permission_keys(db, r.id))
        assignable = True
        if r.is_system and r.name == SYSTEM_ROLE_ADMIN and not user.is_owner:
            assignable = False
        else:
            try:
                rechtevergabe_service.ensure_no_global_escalation(db, user, perm_keys)
            except rechtevergabe_service.RechteFehler:
                assignable = False
        available_roles.append(
            {
                "id": int(r.id),
                "name": r.name,
                "description": r.description,
                "is_system": bool(r.is_system),
                "has_ai_permission": any(k.startswith("ai.") for k in perm_keys),
                "assignable": assignable,
            }
        )

    coupons: list[dict[str, Any]] = []
    if active_modules["shop"]:
        for cp in (
            db.query(ShopCoupon)
            .filter(ShopCoupon.active.is_(True))
            .order_by(ShopCoupon.id.desc())
            .limit(20)
            .all()
        ):
            coupons.append(
                {
                    "id": cp.id,
                    "code": cp.code,
                    "name": redact_sensitive_text(cp.name),
                    "discount_type": cp.discount_type,
                    "discount_value": int(cp.discount_value),
                    "currency": cp.currency,
                    "scope": cp.scope,
                }
            )

    personal_memories, team_memories, memories_unavailable = _collect_planning_memories(
        db, user
    )

    return {
        "brand_name": pass_entitlement_service.pass_brand_name(db),
        "plans": plans_summary,
        "available_roles": available_roles,
        "active_coupons": coupons,
        "active_modules": active_modules,
        "personal_memories": personal_memories,
        "team_memories": team_memories,
        "memories_unavailable": memories_unavailable,
    }


_PASS_PLAN_PROPS: dict[str, Any] = {
    "plan_id": {"type": "integer", "minimum": 1},
    "slug": {"type": "string", "minLength": 2, "maxLength": 64},
    "name": {"type": "string", "minLength": 1, "maxLength": 120},
    "tagline": {"type": ["string", "null"], "maxLength": 200},
    "description": {"type": ["string", "null"], "maxLength": 2000},
    "accent_color": {"type": "string", "maxLength": 24},
    "badge_label": {"type": ["string", "null"], "maxLength": 64},
    "sort_order": {"type": "integer", "minimum": 0, "maximum": 1000},
    "is_featured": {"type": "boolean"},
    "active": {"type": "boolean"},
    "monthly_price_cents": {"type": "integer", "minimum": 0, "maximum": 10000000},
    "yearly_price_cents": {"type": ["integer", "null"], "minimum": 0, "maximum": 50000000},
    "currency": {"type": "string", "maxLength": 8},
    "ai_five_hour_token_limit": {"type": ["integer", "null"], "minimum": 0},
    "ai_daily_token_limit": {"type": ["integer", "null"], "minimum": 0},
    "ai_weekly_token_limit": {"type": ["integer", "null"], "minimum": 0},
    "ai_monthly_token_limit": {"type": ["integer", "null"], "minimum": 0},
    "ai_monthly_realtime_minutes_limit": {"type": ["integer", "null"], "minimum": 0},
    "ai_monthly_dictation_minutes_limit": {"type": ["integer", "null"], "minimum": 0},
    "ai_max_reasoning_effort": {"type": ["integer", "null"], "minimum": 0, "maximum": 5},
    "ai_max_context_tokens": {"type": ["integer", "null"], "minimum": 1024},
    "ai_max_memory_entries": {"type": ["integer", "null"], "minimum": 0},
    "ai_max_attachment_storage_mb": {"type": ["integer", "null"], "minimum": 0},
    "ai_router_only": {"type": "boolean"},
    "ai_soft_cap_downgrade": {"type": "boolean"},
    "ai_allow_all_models": {"type": "boolean"},
    "vault_quota_mb": {"type": ["integer", "null"], "minimum": 0},
    "ai_max_projects": {"type": ["integer", "null"], "minimum": 0},
    "ai_project_storage_mb": {"type": ["integer", "null"], "minimum": 0},
    "max_backups_per_server": {"type": ["integer", "null"], "minimum": 1, "maximum": 500},
    "max_backup_storage_mb": {"type": ["integer", "null"], "minimum": 0},
    "auto_backups_enabled": {"type": "boolean"},
    "max_active_lifetime_servers": {"type": ["integer", "null"], "minimum": 0, "maximum": 1000},
    "max_teams_owned": {"type": ["integer", "null"], "minimum": 0, "maximum": 500},
    "max_team_members": {"type": ["integer", "null"], "minimum": 1, "maximum": 1000},
    "can_use_animated_cosmetics": {"type": "boolean"},
    "can_upload_custom_cosmetics": {"type": "boolean"},
    "max_custom_cosmetics": {"type": ["integer", "null"], "minimum": 0, "maximum": 500},
    "includes_catalog_cosmetics": {"type": "boolean"},
    "profile_badge_text": {"type": ["string", "null"], "maxLength": 40},
    "role_ids": {
        "type": "array",
        "items": {"type": "integer", "minimum": 1},
        "maxItems": 32,
        "description": "Rollen-IDs aus available_roles ([] entfernt alle).",
    },
}

_READ_PASS_PLANNING_CONTEXT = _function(
    "read_pass_planning_context",
    "Liest aktuelle Konto-Pass-Stufen (inkl. Rollen), verfügbare Rollen, Markenname, aktive Module, Coupons und Memories.",
    {},
    [],
)

_PROPOSE_PASS_PLAN_UPSERT = _function(
    "propose_pass_plan_upsert",
    "Schlägt eine neue Konto-Pass-Stufe vor oder passt eine bestehende Stufe (inkl. KI-, Speicher-, Backup-, Lifetime-, Kosmetik-Grenzen und role_ids) zur Bestätigung an.",
    {
        **_PASS_PLAN_PROPS,
        **_RATIONALE_SCHEMA,
    },
    [*_RATIONALE_REQUIRED],
)

DEFINITIONEN = [
    _READ_PASS_PLANNING_CONTEXT,
    _PROPOSE_PASS_PLAN_UPSERT,
]

werkzeug(
    _READ_PASS_PLANNING_CONTEXT,
    art="global_read",
    gruppe="passes",
    recht="ai.passes.manage",
    recht_global=True,
    hinweis="Liest Pass-Stufen, aktive Module, Coupons und Memories.",
    global_handler=_read_pass_planning_context,
)
werkzeug(
    _PROPOSE_PASS_PLAN_UPSERT,
    art="global_write",
    gruppe="passes",
    recht="ai.passes.manage",
    recht_global=True,
    immer_bestaetigen=True,
    hinweis="Schlägt eine Pass-Stufe (neu oder geändert) zur Bestätigung vor.",
    vorschlag=spaet_vorschlag(
        "services.ai_proposals.pass_proposals._pass_plan_upsert_payload"
    ),
    ausfuehren=spaet(
        "services.ai_proposals.pass_proposals._ausfuehren_pass_plan_upsert"
    ),
)
