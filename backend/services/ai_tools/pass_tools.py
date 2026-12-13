"""Singra-Werkzeuge fuer die Pass-Planung (Kontext lesen, Pass anlegen & anpassen)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from models import (
    CosmeticItem,
    Pass,
    PassQuest,
    PassTier,
    ShopCoupon,
    Team,
    TeamMember,
    User,
)
from models.passes import (
    PASS_QUEST_MODULES,
    PASS_QUEST_PERIODS,
    PASS_QUEST_TYPES,
    PASS_REWARD_TYPES,
    PASS_STATUSES,
)
from services import ai_memory_service, pass_code_pool_service, pass_service
from services.ai_redaction import redact_sensitive_text
from services.ai_tool_spec import spaet, spaet_vorschlag, werkzeug
from services.ai_tools.base import _RATIONALE_REQUIRED, _RATIONALE_SCHEMA, _function
from services.dis_client import DisDecryptionError, DisSidecarError
from services.panel_settings_service import PanelSettingsService
from services.pass_quest_catalog import available_quest_catalog_for_flags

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

    all_settings = PanelSettingsService.get_all(db=db)
    flags = pass_service.active_module_flags(all_settings, db=db)
    panel_modules = {
        "social_enabled": flags["social"],
        "docs_enabled": flags["docs"],
        "vault_enabled": flags["vault"],
        "shop_enabled": flags["shop"],
        "notes_enabled": flags["notes"],
        "calendar_enabled": flags["calendar"],
        "teams_enabled": flags["teams"],
        "ai_enabled": flags["ai"],
        "server_enabled": flags["server"],
    }

    passes = db.query(Pass).order_by(Pass.id.desc()).limit(25).all()
    pass_ids = [p.id for p in passes]
    tier_counts: dict[int, int] = {}
    quest_counts: dict[int, int] = {}
    if pass_ids:
        tier_counts = {
            int(pid): int(cnt)
            for pid, cnt in db.query(PassTier.pass_id, func.count(PassTier.id))
            .filter(PassTier.pass_id.in_(pass_ids))
            .group_by(PassTier.pass_id)
            .all()
        }
        quest_counts = {
            int(pid): int(cnt)
            for pid, cnt in db.query(PassQuest.pass_id, func.count(PassQuest.id))
            .filter(PassQuest.pass_id.in_(pass_ids))
            .group_by(PassQuest.pass_id)
            .all()
        }

    def _perks_dict(raw: str | None) -> dict[str, Any] | None:
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except (ValueError, TypeError):
            return None

    passes_summary = [
        {
            "id": p.id,
            "slug": p.slug,
            "title": p.title,
            "season_name": p.season_name,
            "chapter_name": p.chapter_name,
            "status": p.status,
            "starts_at": p.starts_at.isoformat() if p.starts_at else None,
            "ends_at": p.ends_at.isoformat() if p.ends_at else None,
            "paid_price_cents": int(p.paid_price_cents),
            "level_price_cents": int(p.level_price_cents),
            "currency": p.currency,
            "max_level": int(p.max_level),
            "xp_per_level": int(p.xp_per_level),
            "daily_checkin_xp": int(p.daily_checkin_xp),
            "streak_bonus_xp": int(p.streak_bonus_xp),
            "token_name": p.token_name,
            "is_featured": bool(p.is_featured),
            "instant_perks": _perks_dict(p.instant_perks_json),
            "tiers_count": tier_counts.get(p.id, 0),
            "quests_count": quest_counts.get(p.id, 0),
        }
        for p in passes
    ]

    coupons: list[dict[str, Any]] = []
    if panel_modules["shop_enabled"]:
        for cp in (
            db.query(ShopCoupon)
            .filter(ShopCoupon.active.is_(True))
            .order_by(ShopCoupon.id.desc())
            .limit(25)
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

    cosmetics = [
        {
            "id": item.id,
            "slug": item.slug,
            "title": item.title,
            "kind": item.kind,
            "is_animated": bool(item.is_animated),
            "shop_enabled": bool(item.shop_enabled),
        }
        for item in db.query(CosmeticItem)
        .filter(CosmeticItem.active.is_(True))
        .order_by(CosmeticItem.id.desc())
        .limit(40)
        .all()
    ]

    code_pools = [
        {
            "id": pool["id"],
            "name": pool["name"],
            "available_codes": pool["available_codes"],
            "code_format_hint": pool["code_format_hint"],
        }
        for pool in pass_code_pool_service.list_pools(db)[:30]
    ]

    personal_memories, team_memories, memories_unavailable = _collect_planning_memories(
        db, user
    )

    return {
        "passes": passes_summary,
        "active_coupons": coupons,
        "cosmetics": cosmetics,
        "code_pools": code_pools,
        "panel_modules": panel_modules,
        "available_quest_types": available_quest_catalog_for_flags(
            flags, include_secret_code=False
        ),
        "personal_memories": personal_memories,
        "team_memories": team_memories,
        "memories_unavailable": memories_unavailable,
    }


_INSTANT_PERKS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "vault_quota_mb": {"type": "integer", "minimum": 0, "maximum": 100000},
        "ai_quota_mb": {"type": "integer", "minimum": 0, "maximum": 100000},
        "xp_multiplier": {"type": "number", "enum": [1, 1.25, 1.5, 2]},
    },
    "additionalProperties": False,
}

_TIER_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "level": {"type": "integer", "minimum": 1, "maximum": 500},
        "track": {"type": "string", "enum": ["free", "paid"]},
        "title": {"type": "string", "minLength": 1, "maxLength": 160},
        "reward_type": {"type": "string", "enum": list(PASS_REWARD_TYPES)},
        "reward_value": {"type": ["string", "object"]},
        "cosmetic_id": {"type": "integer", "minimum": 1},
        "coupon_id": {"type": "integer", "minimum": 1},
        "code_pool_id": {"type": "integer", "minimum": 1},
    },
    "required": ["level", "track", "title", "reward_type"],
    "additionalProperties": False,
}

_QUEST_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": 160},
        "description": {"type": "string", "maxLength": 500},
        "quest_type": {"type": "string", "enum": list(PASS_QUEST_TYPES)},
        "target_count": {"type": "integer", "minimum": 1, "maximum": 1000},
        "max_completions_per_period": {"type": "integer", "minimum": 1, "maximum": 100},
        "xp_reward": {"type": "integer", "minimum": 1, "maximum": 100000},
        "period": {"type": "string", "enum": list(PASS_QUEST_PERIODS)},
        "required_module": {"type": "string", "enum": list(PASS_QUEST_MODULES)},
        "sort_order": {"type": "integer", "minimum": 0, "maximum": 10000},
        "action_url": {"type": "string", "maxLength": 500},
        "action_label": {"type": "string", "maxLength": 64},
        "active": {"type": "boolean"},
    },
    "required": ["title", "quest_type", "xp_reward", "period"],
    "additionalProperties": False,
}

_PASS_COMMON_PROPS: dict[str, Any] = {
    "title": {"type": "string", "minLength": 1, "maxLength": 160},
    "season_name": {"type": "string", "minLength": 1, "maxLength": 80},
    "chapter_name": {"type": ["string", "null"], "maxLength": 80},
    "description": {"type": ["string", "null"], "maxLength": 4000},
    "status": {"type": "string", "enum": list(PASS_STATUSES)},
    "starts_at": {"type": ["string", "null"]},
    "ends_at": {"type": ["string", "null"]},
    "paid_price_cents": {"type": "integer", "minimum": 0},
    "level_price_cents": {"type": "integer", "minimum": 0},
    "currency": {"type": "string", "maxLength": 3},
    "max_level": {"type": "integer", "minimum": 1, "maximum": 500},
    "xp_per_level": {"type": "integer", "minimum": 1, "maximum": 100000},
    "daily_checkin_xp": {"type": "integer", "minimum": 0, "maximum": 100000},
    "streak_bonus_xp": {"type": "integer", "minimum": 0, "maximum": 100000},
    "token_name": {"type": "string", "maxLength": 64},
    "is_featured": {"type": "boolean"},
    "instant_perks": _INSTANT_PERKS_SCHEMA,
}

_READ_PASS_PLANNING_CONTEXT = _function(
    "read_pass_planning_context",
    "Liest Paesse, aktive Module, verfuegbare Aufgabentypen, Coupons, Kosmetik, Code-Pools und Memories.",
    {},
    [],
)

_PROPOSE_PASS_DRAFT = _function(
    "propose_pass_draft",
    "Schlaegt einen neuen Pass (optional endlos ohne ends_at) samt Stufen und Aufgaben vor (Standard status='draft').",
    {
        **_PASS_COMMON_PROPS,
        "tiers": {"type": "array", "maxItems": 200, "items": _TIER_ITEM_SCHEMA},
        "quests": {"type": "array", "maxItems": 200, "items": _QUEST_ITEM_SCHEMA},
        **_RATIONALE_SCHEMA,
    },
    ["title", "season_name", *_RATIONALE_REQUIRED],
)

_PROPOSE_PASS_UPDATE = _function(
    "propose_pass_update",
    "Aktualisiert einen bestehenden Pass (Metadaten, Laufzeit, Preise, Vorteile) und ergaenzt optional Stufen oder Aufgaben.",
    {
        "pass_id": {"type": "integer", "minimum": 1},
        **_PASS_COMMON_PROPS,
        "notify_users": {"type": "boolean"},
        "add_tiers": {"type": "array", "maxItems": 200, "items": _TIER_ITEM_SCHEMA},
        "add_quests": {"type": "array", "maxItems": 200, "items": _QUEST_ITEM_SCHEMA},
        **_RATIONALE_SCHEMA,
    },
    ["pass_id", *_RATIONALE_REQUIRED],
)

DEFINITIONEN = [
    _READ_PASS_PLANNING_CONTEXT,
    _PROPOSE_PASS_DRAFT,
    _PROPOSE_PASS_UPDATE,
]

werkzeug(
    _READ_PASS_PLANNING_CONTEXT,
    art="global_read",
    gruppe="passes",
    recht="ai.passes.manage",
    recht_global=True,
    hinweis="Liest Paesse, aktive Module, Aufgabentypen, Coupons, Kosmetik, Code-Pools und Memories.",
    global_handler=_read_pass_planning_context,
)
werkzeug(
    _PROPOSE_PASS_DRAFT,
    art="global_write",
    gruppe="passes",
    recht="ai.passes.manage",
    recht_global=True,
    immer_bestaetigen=True,
    hinweis="Schlaegt einen neuen Pass samt Stufen und Aufgaben zur Bestaetigung vor.",
    vorschlag=spaet_vorschlag(
        "services.ai_proposals.pass_proposals._pass_draft_payload"
    ),
    ausfuehren=spaet(
        "services.ai_proposals.pass_proposals._ausfuehren_pass_draft"
    ),
)
werkzeug(
    _PROPOSE_PASS_UPDATE,
    art="global_write",
    gruppe="passes",
    recht="ai.passes.manage",
    recht_global=True,
    immer_bestaetigen=True,
    hinweis="Passt einen bestehenden Pass an oder ergaenzt Stufen und Aufgaben zur Bestaetigung.",
    vorschlag=spaet_vorschlag(
        "services.ai_proposals.pass_proposals._pass_update_payload"
    ),
    ausfuehren=spaet(
        "services.ai_proposals.pass_proposals._ausfuehren_pass_update"
    ),
)
