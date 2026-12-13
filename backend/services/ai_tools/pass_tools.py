"""Singra-Werkzeuge fuer die Pass-Planung (Kontext lesen & Pass-Entwurf vorschlagen)."""

from __future__ import annotations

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
from models.passes import PASS_QUEST_PERIODS, PASS_QUEST_TYPES, PASS_REWARD_TYPES
from services import ai_memory_service, pass_code_pool_service
from services.ai_redaction import redact_sensitive_text
from services.ai_tool_spec import spaet, spaet_vorschlag, werkzeug
from services.ai_tools.base import _RATIONALE_REQUIRED, _RATIONALE_SCHEMA, _function
from services.dis_client import DisDecryptionError, DisSidecarError
from services.panel_settings_service import PanelSettingsService, docs_enabled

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
    panel_modules = {
        "social_enabled": all_settings.get("social_enabled", "true") != "false",
        "docs_enabled": docs_enabled(db=db),
        "vault_enabled": all_settings.get("vault_enabled", "true") != "false",
        "shop_enabled": all_settings.get("shop_enabled", "false") == "true",
        "notes_enabled": all_settings.get("notes_enabled", "true") != "false",
        "calendar_enabled": all_settings.get("calendar_enabled", "true") != "false",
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

    passes_summary = [
        {
            "id": p.id,
            "slug": p.slug,
            "title": p.title,
            "season_name": p.season_name,
            "status": p.status,
            "starts_at": p.starts_at.isoformat() if p.starts_at else None,
            "ends_at": p.ends_at.isoformat() if p.ends_at else None,
            "max_level": int(p.max_level),
            "xp_per_level": int(p.xp_per_level),
            "paid_price_cents": int(p.paid_price_cents),
            "currency": p.currency,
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
                    "name": cp.name,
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
        "personal_memories": personal_memories,
        "team_memories": team_memories,
        "memories_unavailable": memories_unavailable,
    }


_READ_PASS_PLANNING_CONTEXT = _function(
    "read_pass_planning_context",
    "Liest Paesse, Coupons, Kosmetik, Code-Pools, Panel-Module und Memories fuer die Pass-Planung.",
    {},
    [],
)

_PROPOSE_PASS_DRAFT = _function(
    "propose_pass_draft",
    "Erstellt einen neuen Pass samt Stufen und Quests stets als Entwurf (status='draft').",
    {
        "title": {"type": "string", "minLength": 1, "maxLength": 160},
        "season_name": {"type": "string", "minLength": 1, "maxLength": 120},
        "chapter_name": {"type": "string", "maxLength": 120},
        "description": {"type": "string", "maxLength": 2000},
        "starts_at": {"type": "string"},
        "ends_at": {"type": "string"},
        "paid_price_cents": {"type": "integer", "minimum": 0},
        "currency": {"type": "string", "maxLength": 3},
        "xp_per_level": {"type": "integer", "minimum": 10},
        "token_name": {"type": "string", "maxLength": 64},
        "tiers": {
            "type": "array",
            "maxItems": 100,
            "items": {
                "type": "object",
                "properties": {
                    "level": {"type": "integer", "minimum": 1, "maximum": 500},
                    "track": {"type": "string", "enum": ["free", "paid"]},
                    "title": {"type": "string", "minLength": 1, "maxLength": 160},
                    "reward_type": {"type": "string", "enum": list(PASS_REWARD_TYPES)},
                    "reward_value": {"type": "string"},
                    "cosmetic_id": {"type": "integer", "minimum": 1},
                    "coupon_id": {"type": "integer", "minimum": 1},
                    "code_pool_id": {"type": "integer", "minimum": 1},
                },
                "required": ["level", "track", "title", "reward_type"],
                "additionalProperties": False,
            },
        },
        "quests": {
            "type": "array",
            "maxItems": 50,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 160},
                    "quest_type": {"type": "string", "enum": list(PASS_QUEST_TYPES)},
                    "target_count": {"type": "integer", "minimum": 1, "maximum": 100},
                    "xp_reward": {"type": "integer", "minimum": 1, "maximum": 100000},
                    "period": {"type": "string", "enum": list(PASS_QUEST_PERIODS)},
                    "required_module": {
                        "type": "string",
                        "enum": ["vault", "docs", "ai", "shop", "social", "server"],
                    },
                },
                "required": ["title", "quest_type", "target_count", "xp_reward", "period"],
                "additionalProperties": False,
            },
        },
        **_RATIONALE_SCHEMA,
    },
    ["title", "season_name", *_RATIONALE_REQUIRED],
)

DEFINITIONEN = [_READ_PASS_PLANNING_CONTEXT, _PROPOSE_PASS_DRAFT]

werkzeug(
    _READ_PASS_PLANNING_CONTEXT,
    art="global_read",
    gruppe="panel",
    recht="passes.manage",
    recht_global=True,
    hinweis="Liest bestehende Paesse, Coupons, Kosmetik, Code-Pools, Module und Memories fuer die Pass-Planung.",
    global_handler=_read_pass_planning_context,
)
werkzeug(
    _PROPOSE_PASS_DRAFT,
    art="global_write",
    gruppe="panel",
    recht="passes.manage",
    recht_global=True,
    immer_bestaetigen=True,
    hinweis="Schlaegt einen neuen Pass samt Stufen und Quests als Entwurf (draft) vor.",
    vorschlag=spaet_vorschlag(
        "services.ai_proposals.pass_proposals._pass_draft_payload"
    ),
    ausfuehren=spaet(
        "services.ai_proposals.pass_proposals._ausfuehren_pass_draft"
    ),
)
