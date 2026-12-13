"""Vorschlaege und Ausfuehrung fuer KI-gestuetzte Pass-Entwuerfe (immer strikt Entwurf)."""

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
)
from schemas.passes import PassCreateRequest, PassQuestWrite, PassTierWrite
from services import pass_service, permission_service
from services.ai_action_errors import AiActionValidationError
from services.ai_proposals.base import _Ausgefuehrt, _AusfuehrungsRahmen
from services.panel_settings_service import passes_enabled

_MAX_TIERS = 100
_MAX_QUESTS = 50
_ALLOWED_QUEST_MODULES = frozenset(m for m in PASS_QUEST_MODULES if m is not None)
_PASS_DRAFT_FIELDS = frozenset(
    {
        "title",
        "season_name",
        "chapter_name",
        "description",
        "starts_at",
        "ends_at",
        "paid_price_cents",
        "currency",
        "xp_per_level",
        "token_name",
        "tiers",
        "quests",
    }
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
        "quest_type",
        "target_count",
        "xp_reward",
        "period",
        "required_module",
    }
)


def require_pass_manage(db: Session, user: User) -> None:
    """Prueft globale Pass-Verwaltungsrechte und aktives Pass-Modul."""
    if not permission_service.has_global_permission(db, user, "passes.manage"):
        raise AiActionValidationError(
            "Pass-Verwaltung über die KI erfordert das Recht passes.manage"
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
        raise AiActionValidationError(f"Maximal {_MAX_TIERS} Stufen pro Entwurf zulässig")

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
        stored_val: str | None = (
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


def _normalize_quests(raw_quests: Any) -> list[dict[str, Any]]:
    if raw_quests is None:
        return []
    if not isinstance(raw_quests, list):
        raise AiActionValidationError("'quests' muss eine Liste sein")
    if len(raw_quests) > _MAX_QUESTS:
        raise AiActionValidationError(
            f"Maximal {_MAX_QUESTS} Quests pro Entwurf zulässig"
        )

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
        quest_type = str(item.get("quest_type") or "").strip()
        if quest_type not in PASS_QUEST_TYPES:
            raise AiActionValidationError(
                f"Quest #{idx + 1}: Ungültiger quest_type '{quest_type}'"
            )
        target_count = _int_oder_none(item.get("target_count"), feld="quests[].target_count")
        if target_count is None or not (1 <= target_count <= 100):
            raise AiActionValidationError(
                f"Quest #{idx + 1}: 'target_count' muss zwischen 1 und 100 liegen"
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
        raw_mod = item.get("required_module")
        req_mod: str | None = (
            str(raw_mod).strip() if raw_mod is not None and str(raw_mod).strip() else None
        )
        if req_mod is not None and req_mod not in _ALLOWED_QUEST_MODULES:
            raise AiActionValidationError(
                f"Quest #{idx + 1}: Ungültiges required_module '{req_mod}'"
            )
        normalized.append(
            {
                "title": title,
                "quest_type": quest_type,
                "max_completions_per_period": target_count,
                "xp_reward": xp_reward,
                "period": period,
                "required_module": req_mod,
            }
        )
    return normalized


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
    if not season_name or len(season_name) > 120:
        raise AiActionValidationError(
            "'season_name' muss zwischen 1 und 120 Zeichen lang sein"
        )

    chapter_raw = rest.get("chapter_name")
    chapter_name = (
        str(chapter_raw).strip()[:120]
        if chapter_raw is not None and str(chapter_raw).strip()
        else None
    )
    desc_raw = rest.get("description")
    description = (
        str(desc_raw).strip()[:4000]
        if desc_raw is not None and str(desc_raw).strip()
        else None
    )

    starts_at = _parse_iso_dt(rest.get("starts_at"), field_name="starts_at")
    ends_at = _parse_iso_dt(rest.get("ends_at"), field_name="ends_at")
    if starts_at is not None and ends_at is not None and ends_at <= starts_at:
        raise AiActionValidationError("'ends_at' muss nach 'starts_at' liegen")

    paid_price = _int_oder_none(rest.get("paid_price_cents"), feld="paid_price_cents")
    if paid_price is None:
        paid_price = 990
    if paid_price < 0:
        raise AiActionValidationError("'paid_price_cents' darf nicht negativ sein")

    currency = str(rest.get("currency") or "EUR").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        raise AiActionValidationError("'currency' muss ein 3-stelliger Währungscode sein")

    xp_per_level = _int_oder_none(rest.get("xp_per_level"), feld="xp_per_level")
    if xp_per_level is None:
        xp_per_level = 100
    if not (10 <= xp_per_level <= 100_000):
        raise AiActionValidationError(
            "'xp_per_level' muss zwischen 10 und 100000 liegen"
        )

    token_name = str(rest.get("token_name") or "Pass-Token").strip()[:64] or "Pass-Token"

    tiers, max_level = _normalize_tiers(db, rest.get("tiers"))
    quests = _normalize_quests(rest.get("quests"))

    payload = {
        "title": title,
        "season_name": season_name,
        "chapter_name": chapter_name,
        "description": description,
        "starts_at": starts_at.isoformat() if starts_at is not None else None,
        "ends_at": ends_at.isoformat() if ends_at is not None else None,
        "paid_price_cents": paid_price,
        "currency": currency,
        "xp_per_level": xp_per_level,
        "token_name": token_name,
        "max_level": max_level,
        "status": "draft",
        "tiers": tiers,
        "quests": quests,
    }
    preview = {
        "name": title,
        "slug": _slugify(f"{season_name}-{title}"),
        "summary": (
            f"Pass-Entwurf ({season_name}): {len(tiers)} Stufen, {len(quests)} Quests, Status Entwurf"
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

    starts_at = _parse_iso_dt(p.get("starts_at"), field_name="starts_at")
    ends_at = _parse_iso_dt(p.get("ends_at"), field_name="ends_at")
    if starts_at is not None and ends_at is not None and ends_at <= starts_at:
        raise AiActionValidationError("'ends_at' muss nach 'starts_at' liegen")

    tiers = list(p.get("tiers") or [])
    quests = list(p.get("quests") or [])

    # Referenzen vorab pruefen, bevor der Pass-Entwurf gespeichert wird.
    for idx, t in enumerate(tiers):
        _assert_tier_reference_exists(
            db,
            idx=idx,
            reward_type=str(t.get("reward_type") or ""),
            cosmetic_id=_int_oder_none(t.get("cosmetic_id"), feld="tiers[].cosmetic_id"),
            code_pool_id=_int_oder_none(t.get("code_pool_id"), feld="tiers[].code_pool_id"),
            coupon_id=_int_oder_none(t.get("coupon_id"), feld="tiers[].coupon_id"),
        )

    max_level = max([10, *(int(t["level"]) for t in tiers)])
    slug = _unique_slug(db, _slugify(f"{season_name}-{title}"))

    # KRITISCH: Entwurf wird ausnahmslos mit status="draft" angelegt,
    # unabhaengig von etwaigen manipulierten Feldern in der Payload.
    create_req = PassCreateRequest(
        slug=slug,
        title=title,
        season_name=season_name,
        chapter_name=p.get("chapter_name"),
        token_name=str(p.get("token_name") or "Pass-Token"),
        description=p.get("description"),
        status="draft",
        starts_at=starts_at,
        ends_at=ends_at,
        paid_price_cents=int(p.get("paid_price_cents") or 0),
        level_price_cents=199,
        currency=str(p.get("currency") or "EUR").upper(),
        max_level=min(500, max_level),
        xp_per_level=int(p.get("xp_per_level") or 100),
    )
    try:
        created_pass = pass_service.create_pass_admin(db, rahmen.active_user, create_req)
        for t in tiers:
            pass_service.create_tier_admin(
                db,
                rahmen.active_user,
                created_pass["id"],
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
                rahmen.active_user,
                created_pass["id"],
                PassQuestWrite(
                    title=q["title"],
                    quest_type=q["quest_type"],
                    required_module=q.get("required_module"),
                    xp_reward=int(q["xp_reward"]),
                    max_completions_per_period=int(q["max_completions_per_period"]),
                    period=q["period"],
                    active=True,
                ),
            )
    except pass_service.PassServiceError as exc:
        raise AiActionValidationError(str(exc)) from exc

    return _Ausgefuehrt(
        result={
            "pass_id": created_pass["id"],
            "slug": created_pass["slug"],
            "title": created_pass["title"],
            "status": "draft",
            "tiers_count": len(tiers),
            "quests_count": len(quests),
        }
    )
