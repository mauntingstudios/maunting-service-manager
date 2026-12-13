"""Vorschlaege und Ausfuehrung fuer KI-gestuetzte Pass-Planung (1:1 zur manuellen UI)."""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from models import CosmeticItem, Pass, PassCodePool, ShopCoupon, User
from models.passes import (
    PASS_QUEST_MODULES,
    PASS_QUEST_PERIODS,
    PASS_QUEST_TYPES,
    PASS_REWARD_TYPES,
    PASS_STATUSES,
)
from schemas.passes import (
    PassCreateRequest,
    PassQuestWrite,
    PassTierWrite,
    PassUpdateRequest,
)
from services import pass_service, permission_service
from services.ai_action_errors import AiActionValidationError
from services.ai_proposals.base import _Ausgefuehrt, _AusfuehrungsRahmen
from services.panel_settings_service import passes_enabled
from services.pass_quest_catalog import default_module_for_quest_type

_MAX_TIERS = 200
_MAX_QUESTS = 200
_ALLOWED_QUEST_MODULES = frozenset(m for m in PASS_QUEST_MODULES if m is not None)
_ALLOWED_XP_MULTIPLIERS = {1.0, 1.25, 1.5, 2.0}

_PASS_META_FIELDS = {
    "title",
    "season_name",
    "chapter_name",
    "description",
    "status",
    "starts_at",
    "ends_at",
    "paid_price_cents",
    "level_price_cents",
    "currency",
    "max_level",
    "xp_per_level",
    "daily_checkin_xp",
    "streak_bonus_xp",
    "token_name",
    "is_featured",
    "instant_perks",
}
_PASS_DRAFT_FIELDS = frozenset(_PASS_META_FIELDS | {"tiers", "quests"})
_PASS_UPDATE_FIELDS = frozenset(
    _PASS_META_FIELDS | {"pass_id", "notify_users", "add_tiers", "add_quests"}
)
_TIER_FIELDS = frozenset(
    {
        "level",
        "track",
        "title",
        "reward_type",
        "reward_value",
        "cosmetic_id",
        "coupon_id",
        "code_pool_id",
    }
)
_QUEST_FIELDS = frozenset(
    {
        "title",
        "description",
        "quest_type",
        "target_count",
        "max_completions_per_period",
        "xp_reward",
        "period",
        "required_module",
        "sort_order",
        "action_url",
        "action_label",
        "secret_code",
        "active",
    }
)


def require_pass_manage(db: Session, user: User) -> None:
    """Prueft Doppel-Anker (passes.manage + ai.passes.manage) und aktives Pass-Modul."""
    if not (
        permission_service.has_global_permission(db, user, "passes.manage")
        and permission_service.has_global_permission(db, user, "ai.passes.manage")
    ):
        raise AiActionValidationError(
            "Pass-Verwaltung über die KI erfordert sowohl passes.manage als auch ai.passes.manage"
        )
    if not passes_enabled(db=db):
        raise AiActionValidationError("Das Pass-Modul ist derzeit deaktiviert")


def _int_oder_none(wert: Any, *, feld: str) -> int | None:
    if wert is None:
        return None
    if isinstance(wert, bool) or not isinstance(wert, int):
        try:
            if isinstance(wert, bool):
                raise ValueError
            return int(wert)
        except (ValueError, TypeError) as exc:
            raise AiActionValidationError(f"'{feld}' muss eine ganze Zahl sein") from exc
    return int(wert)


def _bool_oder_none(wert: Any, *, feld: str) -> bool | None:
    if wert is None:
        return None
    if isinstance(wert, bool):
        return wert
    raise AiActionValidationError(f"'{feld}' muss ein Wahrheitswert (Boolean) sein")


def _parse_iso_dt(raw: Any, *, field_name: str) -> datetime | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise AiActionValidationError(
            f"Ungültiges ISO-Datum in '{field_name}'"
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _normalize_instant_perks(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise AiActionValidationError("'instant_perks' muss ein Objekt sein")
    allowed = {"vault_quota_mb", "ai_quota_mb", "xp_multiplier"}
    unknown = set(raw) - allowed
    if unknown:
        raise AiActionValidationError(
            f"Unbekannte Felder in 'instant_perks': {', '.join(sorted(unknown))}"
        )
    out: dict[str, Any] = {}
    for key in ("vault_quota_mb", "ai_quota_mb"):
        val = _int_oder_none(raw.get(key), feld=f"instant_perks.{key}")
        if val is not None and val > 0:
            if val > 100_000:
                raise AiActionValidationError(
                    f"'instant_perks.{key}' darf maximal 100000 MB betragen"
                )
            out[key] = val
    if raw.get("xp_multiplier") is not None:
        raw_mult = raw.get("xp_multiplier")
        if isinstance(raw_mult, bool):
            raise AiActionValidationError("'instant_perks.xp_multiplier' ist ungültig")
        try:
            mult = float(raw_mult)
        except (TypeError, ValueError) as exc:
            raise AiActionValidationError(
                "'instant_perks.xp_multiplier' muss eine Zahl sein"
            ) from exc
        if mult not in _ALLOWED_XP_MULTIPLIERS:
            raise AiActionValidationError(
                "'instant_perks.xp_multiplier' muss 1, 1.25, 1.5 oder 2 sein"
            )
        if mult > 1:
            out["xp_multiplier"] = mult
    return out or None


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = slug[:60].strip("-")
    return slug or "pass-entwurf"


def _unique_slug(db: Session, base: str) -> str:
    candidate = base
    for _ in range(20):
        if db.query(Pass.id).filter(Pass.slug == candidate).first() is None:
            return candidate
        candidate = f"{base[:50]}-{secrets.token_hex(3)}"
    return f"pass-{secrets.token_hex(6)}"


def _assert_tier_reference_exists(
    db: Session,
    *,
    idx: int,
    reward_type: str,
    cosmetic_id: int | None,
    code_pool_id: int | None,
    coupon_id: int | None,
) -> ShopCoupon | None:
    if reward_type == "cosmetic":
        if cosmetic_id is None or cosmetic_id <= 0:
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: Für 'cosmetic' ist eine gültige cosmetic_id nötig"
            )
        if db.query(CosmeticItem.id).filter(CosmeticItem.id == cosmetic_id).first() is None:
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: Kosmetik-Artikel #{cosmetic_id} existiert nicht"
            )
    elif reward_type == "code_pool":
        if code_pool_id is None or code_pool_id <= 0:
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: Für 'code_pool' ist eine gültige code_pool_id nötig"
            )
        if db.query(PassCodePool.id).filter(PassCodePool.id == code_pool_id).first() is None:
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: Code-Pool #{code_pool_id} existiert nicht"
            )
    elif reward_type == "coupon" and coupon_id is not None:
        coupon = db.query(ShopCoupon).filter(ShopCoupon.id == coupon_id).first()
        if coupon is None:
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: Gutschein #{coupon_id} existiert nicht"
            )
        return coupon
    return None


def _normalize_tiers(db: Session, raw_tiers: Any) -> tuple[list[dict[str, Any]], int]:
    if raw_tiers is None:
        return [], 10
    if not isinstance(raw_tiers, list):
        raise AiActionValidationError("'tiers' muss eine Liste sein")
    if len(raw_tiers) > _MAX_TIERS:
        raise AiActionValidationError(f"Maximal {_MAX_TIERS} Stufen pro Vorschlag zulässig")

    normalized: list[dict[str, Any]] = []
    seen_slots: set[tuple[int, str]] = set()
    max_level = 10

    for idx, item in enumerate(raw_tiers):
        if not isinstance(item, dict):
            raise AiActionValidationError(f"Stufe #{idx + 1} muss ein Objekt sein")
        unknown = set(item) - _TIER_FIELDS
        if unknown:
            raise AiActionValidationError(
                f"Unbekannte Felder in Stufe #{idx + 1}: {', '.join(sorted(unknown))}"
            )
        level = _int_oder_none(item.get("level"), feld="tiers[].level")
        if level is None or not (1 <= level <= 500):
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: 'level' muss zwischen 1 und 500 liegen"
            )
        track = str(item.get("track") or "").strip().lower()
        if track not in ("free", "paid"):
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: 'track' muss 'free' oder 'paid' sein"
            )
        if (level, track) in seen_slots:
            raise AiActionValidationError(
                f"Doppelte Stufe für Level {level} ({track})"
            )
        seen_slots.add((level, track))

        label = str(item.get("title") or "").strip()
        if not label or len(label) > 160:
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: 'title' muss 1..160 Zeichen lang sein"
            )
        reward_type = str(item.get("reward_type") or "").strip()
        if reward_type not in PASS_REWARD_TYPES:
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: Ungültiger reward_type '{reward_type}'"
            )

        cosmetic_id = _int_oder_none(item.get("cosmetic_id"), feld="tiers[].cosmetic_id")
        coupon_id = _int_oder_none(item.get("coupon_id"), feld="tiers[].coupon_id")
        code_pool_id = _int_oder_none(item.get("code_pool_id"), feld="tiers[].code_pool_id")

        if cosmetic_id is not None and reward_type != "cosmetic":
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: 'cosmetic_id' ist nur bei reward_type='cosmetic' erlaubt"
            )
        if coupon_id is not None and reward_type != "coupon":
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: 'coupon_id' ist nur bei reward_type='coupon' erlaubt"
            )
        if code_pool_id is not None and reward_type != "code_pool":
            raise AiActionValidationError(
                f"Stufe #{idx + 1}: 'code_pool_id' ist nur bei reward_type='code_pool' erlaubt"
            )

        raw_val = item.get("reward_value")
        if isinstance(raw_val, dict):
            stored_val: str | None = json.dumps(raw_val, ensure_ascii=False)
        else:
            stored_val = (
                str(raw_val).strip() if raw_val is not None and str(raw_val).strip() else None
            )

        if reward_type == "cosmetic":
            _assert_tier_reference_exists(
                db,
                idx=idx,
                reward_type=reward_type,
                cosmetic_id=cosmetic_id,
                code_pool_id=None,
                coupon_id=None,
            )
            stored_val = json.dumps({"cosmetic_id": cosmetic_id}, ensure_ascii=False)
        elif reward_type == "code_pool":
            _assert_tier_reference_exists(
                db,
                idx=idx,
                reward_type=reward_type,
                cosmetic_id=None,
                code_pool_id=code_pool_id,
                coupon_id=None,
            )
            stored_val = json.dumps({"code_pool_id": code_pool_id}, ensure_ascii=False)
        elif reward_type == "coupon" and coupon_id is not None:
            coupon = _assert_tier_reference_exists(
                db,
                idx=idx,
                reward_type=reward_type,
                cosmetic_id=None,
                code_pool_id=None,
                coupon_id=coupon_id,
            )
            if coupon is not None and stored_val is None:
                stored_val = json.dumps(
                    {
                        "discount_type": coupon.discount_type,
                        "discount_value": int(coupon.discount_value),
                        "currency": coupon.currency,
                        "source_coupon_id": coupon.id,
                    },
                    ensure_ascii=False,
                )

        max_level = max(max_level, level)
        normalized.append(
            {
                "level": level,
                "track": track,
                "reward_label": label,
                "reward_type": reward_type,
                "reward_value": stored_val,
                "cosmetic_id": cosmetic_id,
                "coupon_id": coupon_id,
                "code_pool_id": code_pool_id,
            }
        )

    return normalized, max_level


def _normalize_quests(db: Session, raw_quests: Any) -> list[dict[str, Any]]:
    if raw_quests is None:
        return []
    if not isinstance(raw_quests, list):
        raise AiActionValidationError("'quests' muss eine Liste sein")
    if len(raw_quests) > _MAX_QUESTS:
        raise AiActionValidationError(
            f"Maximal {_MAX_QUESTS} Aufgaben pro Vorschlag zulässig"
        )

    flags = pass_service.active_module_flags(db=db)
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_quests):
        if not isinstance(item, dict):
            raise AiActionValidationError(f"Quest #{idx + 1} muss ein Objekt sein")
        unknown = set(item) - _QUEST_FIELDS
        if unknown:
            raise AiActionValidationError(
                f"Unbekannte Felder in Quest #{idx + 1}: {', '.join(sorted(unknown))}"
            )
        title = str(item.get("title") or "").strip()
        if not title or len(title) > 160:
            raise AiActionValidationError(
                f"Quest #{idx + 1}: 'title' muss 1..160 Zeichen lang sein"
            )
        desc_raw = item.get("description")
        description = (
            str(desc_raw).strip()[:500]
            if desc_raw is not None and str(desc_raw).strip()
            else None
        )
        quest_type = str(item.get("quest_type") or "").strip()
        if quest_type not in PASS_QUEST_TYPES:
            raise AiActionValidationError(
                f"Quest #{idx + 1}: Ungültiger quest_type '{quest_type}'"
            )

        target_count = _int_oder_none(item.get("target_count"), feld="quests[].target_count")
        if target_count is None:
            target_count = 1
        if not (1 <= target_count <= 1000):
            raise AiActionValidationError(
                f"Quest #{idx + 1}: 'target_count' muss zwischen 1 und 1000 liegen"
            )

        max_comp = _int_oder_none(
            item.get("max_completions_per_period"),
            feld="quests[].max_completions_per_period",
        )
        if max_comp is None:
            max_comp = 1
        if not (1 <= max_comp <= 100):
            raise AiActionValidationError(
                f"Quest #{idx + 1}: 'max_completions_per_period' muss zwischen 1 und 100 liegen"
            )

        xp_reward = _int_oder_none(item.get("xp_reward"), feld="quests[].xp_reward")
        if xp_reward is None or not (1 <= xp_reward <= 100_000):
            raise AiActionValidationError(
                f"Quest #{idx + 1}: 'xp_reward' muss zwischen 1 und 100000 liegen"
            )
        period = str(item.get("period") or "daily").strip()
        if period not in PASS_QUEST_PERIODS:
            raise AiActionValidationError(
                f"Quest #{idx + 1}: Ungültige period '{period}'"
            )

        if "required_module" in item and item.get("required_module") is not None:
            raw_mod = str(item.get("required_module")).strip()
            req_mod: str | None = raw_mod or None
        else:
            req_mod = default_module_for_quest_type(quest_type)
        if req_mod is not None:
            if req_mod not in _ALLOWED_QUEST_MODULES:
                raise AiActionValidationError(
                    f"Quest #{idx + 1}: Ungültiges required_module '{req_mod}'"
                )
            if not flags.get(req_mod, False):
                raise AiActionValidationError(
                    f"Quest #{idx + 1}: Modul '{req_mod}' ist derzeit im Panel deaktiviert"
                )

        sort_order = _int_oder_none(item.get("sort_order"), feld="quests[].sort_order")
        if sort_order is None:
            sort_order = idx
        if not (0 <= sort_order <= 10_000):
            raise AiActionValidationError(
                f"Quest #{idx + 1}: 'sort_order' muss zwischen 0 und 10000 liegen"
            )

        active = _bool_oder_none(item.get("active"), feld="quests[].active")
        if active is None:
            active = True

        action_url = (
            str(item.get("action_url")).strip()[:500]
            if item.get("action_url") is not None and str(item.get("action_url")).strip()
            else None
        )
        action_label = (
            str(item.get("action_label")).strip()[:64]
            if item.get("action_label") is not None and str(item.get("action_label")).strip()
            else None
        )
        secret_code = (
            str(item.get("secret_code")).strip()[:64]
            if item.get("secret_code") is not None and str(item.get("secret_code")).strip()
            else None
        )

        # Validierung für link_visit / secret_code bereits im Proposal vorab pruefen.
        try:
            pass_service._validate_and_build_quest_config(
                quest_type,
                action_url=action_url,
                action_label=action_label,
                secret_code=secret_code,
            )
        except pass_service.PassServiceError as exc:
            raise AiActionValidationError(f"Quest #{idx + 1}: {exc}") from exc

        normalized.append(
            {
                "title": title,
                "description": description,
                "quest_type": quest_type,
                "target_count": target_count,
                "max_completions_per_period": max_comp,
                "xp_reward": xp_reward,
                "period": period,
                "required_module": req_mod,
                "sort_order": sort_order,
                "active": active,
                "action_url": action_url,
                "action_label": action_label,
                "secret_code": secret_code,
            }
        )
    return normalized


def _persist_tiers_and_quests(
    db: Session,
    actor: User,
    pass_id: int,
    tiers: list[dict[str, Any]],
    quests: list[dict[str, Any]],
) -> None:
    for t in tiers:
        pass_service.create_tier_admin(
            db,
            actor,
            pass_id,
            PassTierWrite(
                level=int(t["level"]),
                track=t["track"],
                reward_type=t["reward_type"],
                reward_label=t["reward_label"],
                reward_value=t.get("reward_value"),
            ),
        )
    for q in quests:
        pass_service.create_quest_admin(
            db,
            actor,
            pass_id,
            PassQuestWrite(
                title=q["title"],
                description=q.get("description"),
                quest_type=q["quest_type"],
                required_module=q.get("required_module"),
                xp_reward=int(q["xp_reward"]),
                target_count=int(q.get("target_count") or 1),
                max_completions_per_period=int(q.get("max_completions_per_period") or 1),
                period=q["period"],
                sort_order=int(q.get("sort_order") or 0),
                active=bool(q.get("active", True)),
                action_url=q.get("action_url"),
                action_label=q.get("action_label"),
                secret_code=q.get("secret_code"),
            ),
        )


def _pass_draft_payload(db: Session, user: User, rest: dict) -> tuple[dict, dict]:
    require_pass_manage(db, user)
    unknown = set(rest) - _PASS_DRAFT_FIELDS
    if unknown:
        raise AiActionValidationError(
            f"Unbekannte Pass-Entwurf-Felder: {', '.join(sorted(unknown))}"
        )

    title = str(rest.get("title") or "").strip()
    season_name = str(rest.get("season_name") or "").strip()
    if not title or len(title) > 160:
        raise AiActionValidationError("'title' muss zwischen 1 und 160 Zeichen lang sein")
    if not season_name or len(season_name) > 80:
        raise AiActionValidationError(
            "'season_name' muss zwischen 1 und 80 Zeichen lang sein"
        )

    chapter_raw = rest.get("chapter_name")
    chapter_name = (
        str(chapter_raw).strip()[:80]
        if chapter_raw is not None and str(chapter_raw).strip()
        else None
    )
    desc_raw = rest.get("description")
    description = (
        str(desc_raw).strip()[:4000]
        if desc_raw is not None and str(desc_raw).strip()
        else None
    )

    status_val = str(rest.get("status") or "draft").strip().lower()
    if status_val not in PASS_STATUSES:
        raise AiActionValidationError(f"Ungültiger Status '{status_val}'")

    starts_at = _parse_iso_dt(rest.get("starts_at"), field_name="starts_at")
    ends_at = _parse_iso_dt(rest.get("ends_at"), field_name="ends_at")
    if starts_at is not None and ends_at is not None and ends_at <= starts_at:
        raise AiActionValidationError("'ends_at' muss nach 'starts_at' liegen")

    paid_price = _int_oder_none(rest.get("paid_price_cents"), feld="paid_price_cents")
    if paid_price is None:
        paid_price = 990
    if paid_price < 0:
        raise AiActionValidationError("'paid_price_cents' darf nicht negativ sein")

    level_price = _int_oder_none(rest.get("level_price_cents"), feld="level_price_cents")
    if level_price is None:
        level_price = 199
    if level_price < 0:
        raise AiActionValidationError("'level_price_cents' darf nicht negativ sein")

    currency = str(rest.get("currency") or "EUR").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        raise AiActionValidationError("'currency' muss ein 3-stelliger Währungscode sein")

    xp_per_level = _int_oder_none(rest.get("xp_per_level"), feld="xp_per_level")
    if xp_per_level is None:
        xp_per_level = 100
    if not (1 <= xp_per_level <= 100_000):
        raise AiActionValidationError(
            "'xp_per_level' muss zwischen 1 und 100000 liegen"
        )

    daily_checkin_xp = _int_oder_none(rest.get("daily_checkin_xp"), feld="daily_checkin_xp")
    if daily_checkin_xp is None:
        daily_checkin_xp = 25
    if not (0 <= daily_checkin_xp <= 100_000):
        raise AiActionValidationError("'daily_checkin_xp' muss zwischen 0 und 100000 liegen")

    streak_bonus_xp = _int_oder_none(rest.get("streak_bonus_xp"), feld="streak_bonus_xp")
    if streak_bonus_xp is None:
        streak_bonus_xp = 50
    if not (0 <= streak_bonus_xp <= 100_000):
        raise AiActionValidationError("'streak_bonus_xp' muss zwischen 0 und 100000 liegen")

    token_name = str(rest.get("token_name") or "Pass-Token").strip()[:64] or "Pass-Token"
    is_featured = _bool_oder_none(rest.get("is_featured"), feld="is_featured")
    if is_featured is None:
        is_featured = False
    instant_perks = _normalize_instant_perks(rest.get("instant_perks"))

    tiers, tier_max_level = _normalize_tiers(db, rest.get("tiers"))
    explicit_max_level = _int_oder_none(rest.get("max_level"), feld="max_level")
    if explicit_max_level is not None and not (1 <= explicit_max_level <= 500):
        raise AiActionValidationError("'max_level' muss zwischen 1 und 500 liegen")
    max_level = min(500, max(explicit_max_level or 50, tier_max_level if tiers else 0))

    quests = _normalize_quests(db, rest.get("quests"))

    payload = {
        "title": title,
        "season_name": season_name,
        "chapter_name": chapter_name,
        "description": description,
        "status": status_val,
        "starts_at": starts_at.isoformat() if starts_at is not None else None,
        "ends_at": ends_at.isoformat() if ends_at is not None else None,
        "paid_price_cents": paid_price,
        "level_price_cents": level_price,
        "currency": currency,
        "max_level": max_level,
        "xp_per_level": xp_per_level,
        "daily_checkin_xp": daily_checkin_xp,
        "streak_bonus_xp": streak_bonus_xp,
        "token_name": token_name,
        "is_featured": is_featured,
        "instant_perks": instant_perks,
        "tiers": tiers,
        "quests": quests,
    }
    laufzeit = "endlos" if ends_at is None else f"bis {ends_at.date().isoformat()}"
    preview = {
        "name": title,
        "slug": _slugify(f"{season_name}-{title}"),
        "summary": (
            f"Pass ({season_name}, {status_val}, {laufzeit}): "
            f"{max_level} Stufen ({len(tiers)} belohnt), {len(quests)} Aufgaben"
        ),
    }
    return payload, preview


def _ausfuehren_pass_draft(db: Session, rahmen: _AusfuehrungsRahmen) -> _Ausgefuehrt:
    require_pass_manage(db, rahmen.active_user)
    p = dict(rahmen.payload or {})
    title = str(p.get("title") or "").strip()
    season_name = str(p.get("season_name") or "").strip()
    if not title or not season_name:
        raise AiActionValidationError("Unvollständige Pass-Entwurf-Nutzlast")

    status_val = str(p.get("status") or "draft").strip().lower()
    if status_val not in PASS_STATUSES:
        status_val = "draft"

    starts_at = _parse_iso_dt(p.get("starts_at"), field_name="starts_at")
    ends_at = _parse_iso_dt(p.get("ends_at"), field_name="ends_at")
    if starts_at is not None and ends_at is not None and ends_at <= starts_at:
        raise AiActionValidationError("'ends_at' muss nach 'starts_at' liegen")

    tiers = list(p.get("tiers") or [])
    quests = list(p.get("quests") or [])

    for idx, t in enumerate(tiers):
        _assert_tier_reference_exists(
            db,
            idx=idx,
            reward_type=str(t.get("reward_type") or ""),
            cosmetic_id=_int_oder_none(t.get("cosmetic_id"), feld="tiers[].cosmetic_id"),
            code_pool_id=_int_oder_none(t.get("code_pool_id"), feld="tiers[].code_pool_id"),
            coupon_id=_int_oder_none(t.get("coupon_id"), feld="tiers[].coupon_id"),
        )

    max_level = max([int(p.get("max_level") or 50), *(int(t["level"]) for t in tiers)])
    slug = _unique_slug(db, _slugify(f"{season_name}-{title}"))

    create_req = PassCreateRequest(
        slug=slug,
        title=title,
        season_name=season_name,
        chapter_name=p.get("chapter_name"),
        token_name=str(p.get("token_name") or "Pass-Token"),
        description=p.get("description"),
        status=status_val,  # type: ignore[arg-type]
        starts_at=starts_at,
        ends_at=ends_at,
        paid_price_cents=int(p.get("paid_price_cents") or 0),
        level_price_cents=int(p.get("level_price_cents") if p.get("level_price_cents") is not None else 199),
        currency=str(p.get("currency") or "EUR").upper(),
        max_level=min(500, max(1, max_level)),
        xp_per_level=int(p.get("xp_per_level") or 100),
        daily_checkin_xp=int(p.get("daily_checkin_xp") if p.get("daily_checkin_xp") is not None else 25),
        streak_bonus_xp=int(p.get("streak_bonus_xp") if p.get("streak_bonus_xp") is not None else 50),
        instant_perks=p.get("instant_perks"),
        is_featured=bool(p.get("is_featured", False)),
    )
    try:
        created_pass = pass_service.create_pass_admin(db, rahmen.active_user, create_req)
        _persist_tiers_and_quests(
            db, rahmen.active_user, created_pass["id"], tiers, quests
        )
    except pass_service.PassServiceError as exc:
        raise AiActionValidationError(str(exc)) from exc

    return _Ausgefuehrt(
        result={
            "pass_id": created_pass["id"],
            "slug": created_pass["slug"],
            "title": created_pass["title"],
            "status": created_pass["status"],
            "tiers_count": len(tiers),
            "quests_count": len(quests),
        }
    )


def _pass_update_payload(db: Session, user: User, rest: dict) -> tuple[dict, dict]:
    require_pass_manage(db, user)
    unknown = set(rest) - _PASS_UPDATE_FIELDS
    if unknown:
        raise AiActionValidationError(
            f"Unbekannte Pass-Update-Felder: {', '.join(sorted(unknown))}"
        )

    pass_id = _int_oder_none(rest.get("pass_id"), feld="pass_id")
    if pass_id is None or pass_id <= 0:
        raise AiActionValidationError("'pass_id' muss eine gültige Pass-ID sein")
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise AiActionValidationError(f"Pass #{pass_id} existiert nicht")

    meta_updates: dict[str, Any] = {}
    if "title" in rest and rest["title"] is not None:
        t_val = str(rest["title"]).strip()
        if not t_val or len(t_val) > 160:
            raise AiActionValidationError("'title' muss zwischen 1 und 160 Zeichen lang sein")
        meta_updates["title"] = t_val
    if "season_name" in rest and rest["season_name"] is not None:
        s_val = str(rest["season_name"]).strip()
        if not s_val or len(s_val) > 80:
            raise AiActionValidationError("'season_name' muss zwischen 1 und 80 Zeichen lang sein")
        meta_updates["season_name"] = s_val
    if "chapter_name" in rest:
        ch = rest["chapter_name"]
        meta_updates["chapter_name"] = str(ch).strip()[:80] if ch is not None and str(ch).strip() else None
    if "description" in rest:
        d = rest["description"]
        meta_updates["description"] = str(d).strip()[:4000] if d is not None and str(d).strip() else None
    if "status" in rest and rest["status"] is not None:
        st = str(rest["status"]).strip().lower()
        if st not in PASS_STATUSES:
            raise AiActionValidationError(f"Ungültiger Status '{st}'")
        meta_updates["status"] = st
    if "starts_at" in rest:
        dt = _parse_iso_dt(rest["starts_at"], field_name="starts_at")
        meta_updates["starts_at"] = dt.isoformat() if dt is not None else None
    if "ends_at" in rest:
        dt = _parse_iso_dt(rest["ends_at"], field_name="ends_at")
        meta_updates["ends_at"] = dt.isoformat() if dt is not None else None

    eff_start = (
        _parse_iso_dt(meta_updates["starts_at"], field_name="starts_at")
        if "starts_at" in meta_updates
        else pass_row.starts_at
    )
    eff_end = (
        _parse_iso_dt(meta_updates["ends_at"], field_name="ends_at")
        if "ends_at" in meta_updates
        else pass_row.ends_at
    )
    if eff_start is not None and eff_end is not None:
        if eff_start.tzinfo is None:
            eff_start = eff_start.replace(tzinfo=timezone.utc)
        if eff_end.tzinfo is None:
            eff_end = eff_end.replace(tzinfo=timezone.utc)
        if eff_end <= eff_start:
            raise AiActionValidationError("'ends_at' muss nach 'starts_at' liegen")

    for int_field, low, high in (
        ("paid_price_cents", 0, 10_000_000),
        ("level_price_cents", 0, 10_000_000),
        ("max_level", 1, 500),
        ("xp_per_level", 1, 100_000),
        ("daily_checkin_xp", 0, 100_000),
        ("streak_bonus_xp", 0, 100_000),
    ):
        if int_field in rest and rest[int_field] is not None:
            val = _int_oder_none(rest[int_field], feld=int_field)
            if val is None or not (low <= val <= high):
                raise AiActionValidationError(
                    f"'{int_field}' muss zwischen {low} und {high} liegen"
                )
            meta_updates[int_field] = val

    if "currency" in rest and rest["currency"] is not None:
        cur = str(rest["currency"]).strip().upper()
        if len(cur) != 3 or not cur.isalpha():
            raise AiActionValidationError("'currency' muss ein 3-stelliger Währungscode sein")
        meta_updates["currency"] = cur
    if "token_name" in rest and rest["token_name"] is not None:
        tn = str(rest["token_name"]).strip()[:64]
        if not tn:
            raise AiActionValidationError("'token_name' darf nicht leer sein")
        meta_updates["token_name"] = tn
    if "is_featured" in rest and rest["is_featured"] is not None:
        meta_updates["is_featured"] = bool(_bool_oder_none(rest["is_featured"], feld="is_featured"))
    if "instant_perks" in rest:
        meta_updates["instant_perks"] = _normalize_instant_perks(rest["instant_perks"])
    if "notify_users" in rest and rest["notify_users"] is not None:
        meta_updates["notify_users"] = bool(_bool_oder_none(rest["notify_users"], feld="notify_users"))

    add_tiers, _ = _normalize_tiers(db, rest.get("add_tiers"))
    add_quests = _normalize_quests(db, rest.get("add_quests"))
    if not meta_updates and not add_tiers and not add_quests:
        raise AiActionValidationError("Keine Änderungen für das Pass-Update angegeben")

    payload = {
        "pass_id": pass_id,
        "updates": meta_updates,
        "add_tiers": add_tiers,
        "add_quests": add_quests,
    }
    preview = {
        "name": meta_updates.get("title") or pass_row.title,
        "pass_id": pass_id,
        "summary": (
            f"Pass #{pass_id} ({pass_row.title}) aktualisieren: "
            f"{len(meta_updates)} Feld(er), +{len(add_tiers)} Stufen, +{len(add_quests)} Aufgaben"
        ),
    }
    return payload, preview


def _ausfuehren_pass_update(db: Session, rahmen: _AusfuehrungsRahmen) -> _Ausgefuehrt:
    require_pass_manage(db, rahmen.active_user)
    p = dict(rahmen.payload or {})
    pass_id = _int_oder_none(p.get("pass_id"), feld="pass_id")
    if pass_id is None or pass_id <= 0:
        raise AiActionValidationError("Ungültige pass_id im Pass-Update")

    updates = dict(p.get("updates") or {})
    if "starts_at" in updates:
        updates["starts_at"] = _parse_iso_dt(updates["starts_at"], field_name="starts_at")
    if "ends_at" in updates:
        updates["ends_at"] = _parse_iso_dt(updates["ends_at"], field_name="ends_at")

    add_tiers = list(p.get("add_tiers") or [])
    add_quests = list(p.get("add_quests") or [])
    for idx, t in enumerate(add_tiers):
        _assert_tier_reference_exists(
            db,
            idx=idx,
            reward_type=str(t.get("reward_type") or ""),
            cosmetic_id=_int_oder_none(t.get("cosmetic_id"), feld="add_tiers[].cosmetic_id"),
            code_pool_id=_int_oder_none(t.get("code_pool_id"), feld="add_tiers[].code_pool_id"),
            coupon_id=_int_oder_none(t.get("coupon_id"), feld="add_tiers[].coupon_id"),
        )

    try:
        if updates:
            req = PassUpdateRequest(**updates)
            updated = pass_service.update_pass_admin(db, rahmen.active_user, pass_id, req)
            pass_title = updated["title"]
            pass_status = updated["status"]
        else:
            pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
            if pass_row is None:
                raise AiActionValidationError(f"Pass #{pass_id} existiert nicht")
            pass_title = pass_row.title
            pass_status = pass_row.status
        _persist_tiers_and_quests(
            db, rahmen.active_user, pass_id, add_tiers, add_quests
        )
    except pass_service.PassServiceError as exc:
        raise AiActionValidationError(str(exc)) from exc

    return _Ausgefuehrt(
        result={
            "pass_id": pass_id,
            "title": pass_title,
            "status": pass_status,
            "added_tiers_count": len(add_tiers),
            "added_quests_count": len(add_quests),
        }
    )
