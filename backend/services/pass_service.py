"""Fachlogik fuer das modulare Pass-System (Stufe 3a)."""

from __future__ import annotations

from collections import deque
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from config import settings
from models import (
    CosmeticItem,
    Pass,
    PassCodePool,
    PassOrder,
    PassQuest,
    PassQuestCompletion,
    PassTier,
    PassUserProgress,
    ShopCoupon,
    ShopOrder,
    ShopOrderItem,
    User,
    UserPassReward,
)
from models.passes import (
    PASS_ORDER_KINDS,
    PASS_QUEST_MODULES,
    PASS_QUEST_PERIODS,
    PASS_QUEST_TYPES,
    PASS_REWARD_TYPES,
    PASS_STATUSES,
    PASS_TRACKS,
)
from schemas.passes import (
    PassCreateRequest,
    PassQuestUpdate,
    PassQuestWrite,
    PassTierUpdate,
    PassTierWrite,
    PassUpdateRequest,
)
from services import audit_service, branding_service, shop_coupon_service
from services._pass_errors import (
    PassConflictError,
    PassForbiddenError,
    PassNotFoundError,
    PassRateLimitError,
    PassServiceError,
    PassValidationError,
)
from services.achievement_service import AchievementService, berechne_konto_level
from services.notification_service import NotificationService
from services.panel_settings_service import PanelSettingsService, docs_enabled, passes_enabled
from services.pass_quest_catalog import (
    SELF_COMPLETABLE_QUEST_TYPES,
    default_module_for_quest_type,
    get_quest_type_meta,
)
from services.sync_event_service import SyncEventService

logger = logging.getLogger(__name__)


def _safe_enqueue_webhook(
    db: Session,
    *,
    event_type: str,
    pass_id: int | None,
    payload: dict[str, Any],
    commit: bool,
) -> None:
    try:
        from services import pass_webhook_service

        if commit:
            pass_webhook_service.enqueue_pass_event(
                db,
                event_type=event_type,
                pass_id=pass_id,
                payload=payload,
                commit=True,
            )
        else:
            with db.begin_nested():
                pass_webhook_service.enqueue_pass_event(
                    db,
                    event_type=event_type,
                    pass_id=pass_id,
                    payload=payload,
                    commit=False,
                )
    except Exception:
        logger.warning(
            "Pass-Webhook %s konnte nicht eingereiht werden", event_type, exc_info=True
        )


def _emit_level_progress_webhooks(
    db: Session,
    *,
    pass_row: Pass,
    user_id: int,
    old_level: int,
    new_level: int,
    commit: bool,
) -> None:
    if new_level <= old_level:
        return
    payload = {
        "pass_id": pass_row.id,
        "pass_title": pass_row.title,
        "season_name": pass_row.season_name,
        "user_id": user_id,
        "old_level": old_level,
        "level": new_level,
        "max_level": int(pass_row.max_level),
    }
    _safe_enqueue_webhook(
        db,
        event_type="pass.level_up",
        pass_id=pass_row.id,
        payload=payload,
        commit=commit,
    )
    if old_level < int(pass_row.max_level) <= new_level:
        _safe_enqueue_webhook(
            db,
            event_type="pass.completed",
            pass_id=pass_row.id,
            payload=payload,
            commit=commit,
        )


def _emit_tier_claimed_webhook(
    db: Session,
    *,
    pass_row: Pass,
    user: User,
    reward: UserPassReward,
    commit: bool = True,
) -> None:
    payload: dict[str, Any] = {
        "pass_id": pass_row.id,
        "pass_title": pass_row.title,
        "season_name": pass_row.season_name,
        "user_id": user.id,
        "username": user.username,
        "reward_id": reward.id,
        "pass_tier_id": reward.pass_tier_id,
        "reward_type": reward.reward_type,
        "reward_label": reward.reward_label,
    }
    if reward.reward_type == "code_pool":
        meta = _parse_json_dict(reward.reward_value) or {}
        payload["code_pool_id"] = meta.get("pool_id")
        payload["code_pool_name"] = meta.get("pool_name")
        payload["code_entry_id"] = meta.get("code_entry_id")
        payload["code_hint"] = meta.get("code_hint")
    _safe_enqueue_webhook(
        db,
        event_type="pass.tier_claimed",
        pass_id=pass_row.id,
        payload=payload,
        commit=commit,
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _parse_json_dict(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except (ValueError, TypeError):
        pass
    return None


def _serialize_reward_value(value: str | dict[str, Any] | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    cleaned = str(value).strip()
    return cleaned or None


def _parse_int_field(raw: str | None, *keys: str) -> int:
    if raw is None:
        return 0
    text = str(raw).strip()
    if not text:
        return 0
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            for key in keys:
                if key in parsed and parsed[key] is not None:
                    val = parsed[key]
                    if not isinstance(val, bool):
                        return max(0, int(val))
        elif isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
            return max(0, int(parsed))
    except (ValueError, TypeError):
        pass
    try:
        return max(0, int(text))
    except (ValueError, TypeError):
        return 0


def active_module_flags(
    all_db: dict[str, str] | None = None,
    *,
    db: Session | None = None,
) -> dict[str, bool]:
    """Aktive Panel-Module fuer Quest-/Belohnungsfilterung."""
    data = all_db if all_db is not None else PanelSettingsService.get_all(db=db)
    return {
        "vault": data.get("vault_enabled", "true") != "false",
        "docs": docs_enabled(db=db),
        "social": data.get("social_enabled", "true") != "false",
        "shop": data.get("shop_enabled", "false") == "true",
        "notes": data.get("notes_enabled", "true") != "false",
        "calendar": data.get("calendar_enabled", "true") != "false",
        "teams": True,
        "ai": True,
        "server": True,
    }


def _is_module_enabled(module_name: str | None, flags: dict[str, bool]) -> bool:
    if not module_name:
        return True
    return bool(flags.get(module_name, False))


def _is_pass_currently_open(pass_row: Pass, now: datetime | None = None) -> bool:
    if pass_row.status != "active":
        return False
    jetzt = now or _now()
    starts_at = _as_utc(pass_row.starts_at)
    ends_at = _as_utc(pass_row.ends_at)
    if starts_at is not None and jetzt < starts_at:
        return False
    if ends_at is not None and jetzt >= ends_at:
        return False
    return True


def _period_key(period: str, now: datetime | None = None) -> str:
    jetzt = now or _now()
    if period == "daily":
        return jetzt.date().isoformat()
    if period == "weekly":
        iso = jetzt.date().isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    return "season"


def _calc_level(pass_row: Pass, xp: int) -> int:
    step = max(1, int(pass_row.xp_per_level))
    return min(int(pass_row.max_level), max(0, int(xp)) // step)


def active_bonus_bytes(db: Session, user_id: int, kind: str) -> int:
    """Summiert unrevoked Speicherboni (``vault_quota_mb`` oder ``ai_quota_mb``) in Bytes."""
    if kind not in ("vault_quota_mb", "ai_quota_mb"):
        return 0
    rows = (
        db.query(UserPassReward.reward_value)
        .filter(
            UserPassReward.user_id == user_id,
            UserPassReward.reward_type == kind,
            UserPassReward.revoked_at.is_(None),
        )
        .all()
    )
    total_mb = sum(
        _parse_int_field(row[0], "amount_mb", "mb", "value") for row in rows
    )
    return max(0, total_mb) * 1024 * 1024


def _dispatch_pass_notification(
    db: Session,
    *,
    user_id: int | None,
    event_type: str,
    title: str,
    body: str,
    extra: dict[str, Any] | None = None,
) -> None:
    """Sendet Pass-Benachrichtigungen opt-out-konform via SSE & WebPush (best-effort)."""
    try:
        payload_data = {
            "type": event_type,
            "title": title,
            "body": body,
            **(extra or {}),
        }
        if user_id is None:
            users = (
                db.query(User)
                .filter(User.is_active.is_(True), User.device_notifications.is_(True))
                .all()
            )
            for u in users:
                zusteller, _ = SyncEventService.zustelllage(user_id=u.id)
                SyncEventService.publish(
                    payload_data,
                    user_id=u.id,
                    zusteller=zusteller,
                    melden_markieren=True,
                )
                if not zusteller:
                    push_payload = NotificationService.prepare_push_dispatch(
                        target_user_id=u.id,
                        title=title,
                        body=body,
                        is_e2ee=False,
                        privacy_mode=False,
                        extra_data={"type": event_type, "url": "/paesse", **(extra or {})},
                    )
                    if push_payload:
                        from services import webpush_service

                        webpush_service.sende_an_konto(db, u.id, push_payload)
            return

        target = db.query(User).filter(User.id == user_id).first()
        if target is None or not target.is_active or not target.device_notifications:
            return
        zusteller, _ = SyncEventService.zustelllage(user_id=target.id)
        SyncEventService.publish(
            payload_data,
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
                extra_data={"type": event_type, "url": "/paesse", **(extra or {})},
            )
            if push_payload:
                from services import webpush_service

                webpush_service.sende_an_konto(db, target.id, push_payload)
    except Exception:
        logger.debug("Pass-Benachrichtigung konnte nicht gesendet werden", exc_info=True)


def _get_or_create_progress(
    db: Session, pass_id: int, user_id: int, *, lock: bool = True
) -> PassUserProgress:
    query = db.query(PassUserProgress).filter(
        PassUserProgress.pass_id == pass_id,
        PassUserProgress.user_id == user_id,
    )
    if lock:
        query = query.with_for_update()
    row = query.first()
    if row is not None:
        return row
    row = PassUserProgress(pass_id=pass_id, user_id=user_id)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        pass
    query = db.query(PassUserProgress).filter(
        PassUserProgress.pass_id == pass_id,
        PassUserProgress.user_id == user_id,
    )
    if lock:
        query = query.with_for_update()
    existing = query.first()
    if existing is None:
        raise PassServiceError("Fortschritt konnte nicht initialisiert werden")
    return existing


def _serialize_progress(
    progress: PassUserProgress | None, *, today: date | None = None
) -> dict[str, Any]:
    heute = today or _now().date()
    if progress is None:
        return {
            "xp": 0,
            "level": 0,
            "has_paid": False,
            "paid_source": None,
            "gifted_by_user_id": None,
            "last_checkin_date": None,
            "checkin_streak": 0,
            "checked_in_today": False,
        }
    return {
        "xp": int(progress.xp),
        "level": int(progress.level),
        "has_paid": bool(progress.has_paid),
        "paid_source": progress.paid_source,
        "gifted_by_user_id": progress.gifted_by_user_id,
        "last_checkin_date": progress.last_checkin_date,
        "checkin_streak": int(progress.checkin_streak),
        "checked_in_today": progress.last_checkin_date == heute,
    }


def _extract_cosmetic_id(raw: str | dict[str, Any] | None) -> int:
    if isinstance(raw, dict):
        for key in ("cosmetic_id", "id"):
            val = raw.get(key)
            if val is not None and not isinstance(val, bool):
                try:
                    return max(0, int(val))
                except (ValueError, TypeError):
                    return 0
        return 0
    return _parse_int_field(raw, "cosmetic_id", "id")


def _validate_and_normalize_tier_cosmetic(
    db: Session,
    reward_type: str,
    reward_value: str | dict[str, Any] | None,
) -> str | None:
    if reward_type == "code_pool":
        from services import pass_code_pool_service

        normalized, _ = pass_code_pool_service.validate_tier_code_pool(db, reward_value)
        return normalized
    if reward_type != "cosmetic":
        return _serialize_reward_value(reward_value)
    cid = _extract_cosmetic_id(reward_value)
    if cid <= 0:
        raise PassValidationError(
            "Für Kosmetik-Belohnungen ist ein gültiger Kosmetik-Artikel erforderlich"
        )
    exists = db.query(CosmeticItem.id).filter(CosmeticItem.id == cid).first() is not None
    if not exists:
        raise PassValidationError("Ausgewählter Kosmetik-Artikel existiert nicht")
    return json.dumps({"cosmetic_id": cid}, ensure_ascii=False)


def _extract_code_pool_id(raw: str | dict[str, Any] | None) -> int:
    if raw is None:
        return 0
    if isinstance(raw, dict):
        for key in ("code_pool_id", "pool_id"):
            val = raw.get(key)
            if val is not None and not isinstance(val, bool):
                try:
                    return max(0, int(val))
                except (ValueError, TypeError):
                    return 0
        return 0
    parsed = _parse_json_dict(raw)
    if parsed is not None:
        return _extract_code_pool_id(parsed)
    return _parse_int_field(raw, "code_pool_id", "pool_id")


def _load_code_pools_for_items(db: Session, rows: list[Any]) -> dict[int, PassCodePool]:
    pids: set[int] = set()
    for row in rows:
        if getattr(row, "reward_type", None) == "code_pool":
            pid = _extract_code_pool_id(getattr(row, "reward_value", None))
            if pid > 0:
                pids.add(pid)
    if not pids:
        return {}
    return {
        pool.id: pool
        for pool in db.query(PassCodePool).filter(PassCodePool.id.in_(list(pids))).all()
    }


def _code_pool_meta_fields(
    reward_type: str,
    reward_value: str | None,
    code_pools_map: dict[int, PassCodePool] | None = None,
) -> dict[str, Any]:
    if reward_type != "code_pool":
        return {"code_pool_id": None, "code_pool_name": None}
    pid = _extract_code_pool_id(reward_value)
    if pid <= 0:
        return {"code_pool_id": None, "code_pool_name": None}
    pool = (code_pools_map or {}).get(pid)
    fallback_name = None
    if pool is None:
        parsed = _parse_json_dict(reward_value)
        if parsed and parsed.get("pool_name"):
            fallback_name = str(parsed["pool_name"])
    return {
        "code_pool_id": pid,
        "code_pool_name": pool.name if pool is not None else fallback_name,
    }


def _load_cosmetics_by_ids(
    db: Session, cosmetic_ids: set[int]
) -> dict[int, CosmeticItem]:
    if not cosmetic_ids:
        return {}
    return {
        item.id: item
        for item in db.query(CosmeticItem)
        .filter(CosmeticItem.id.in_(list(cosmetic_ids)))
        .all()
    }


def _load_cosmetics_for_items(db: Session, rows: list[Any]) -> dict[int, CosmeticItem]:
    cids: set[int] = set()
    for row in rows:
        if getattr(row, "reward_type", None) == "cosmetic":
            cid = _extract_cosmetic_id(getattr(row, "reward_value", None))
            if cid > 0:
                cids.add(cid)
    return _load_cosmetics_by_ids(db, cids)


def _cosmetic_meta_fields(
    reward_type: str,
    reward_value: str | None,
    cosmetics_map: dict[int, CosmeticItem] | None = None,
) -> dict[str, Any]:
    if reward_type != "cosmetic":
        return {
            "cosmetic_id": None,
            "cosmetic_kind": None,
            "cosmetic_asset_url": None,
        }
    cid = _extract_cosmetic_id(reward_value)
    if cid <= 0:
        return {
            "cosmetic_id": None,
            "cosmetic_kind": None,
            "cosmetic_asset_url": None,
        }
    item = (cosmetics_map or {}).get(cid)
    return {
        "cosmetic_id": cid,
        "cosmetic_kind": item.kind if item is not None else None,
        "cosmetic_asset_url": (
            f"/api/cosmetics/{item.id}/asset"
            if (item is not None and item.active)
            else None
        ),
    }


def _serialize_reward(
    row: UserPassReward,
    coupon: ShopCoupon | None = None,
    cosmetics_map: dict[int, CosmeticItem] | None = None,
    code_pools_map: dict[int, PassCodePool] | None = None,
    revealed_codes: dict[int, str] | None = None,
) -> dict[str, Any]:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "pass_id": row.pass_id,
        "pass_tier_id": row.pass_tier_id,
        "season_name": row.season_name,
        "pass_title": row.pass_title,
        "reward_type": row.reward_type,
        "reward_label": row.reward_label,
        "reward_value": row.reward_value,
        "granted_at": row.granted_at,
        "revoked_at": row.revoked_at,
        "revoked_by": row.revoked_by,
        "revoked_reason": row.revoked_reason,
        "status": "revoked" if row.revoked_at is not None else "active",
        "coupon_id": row.coupon_id,
        "coupon_code": coupon.code if coupon is not None else None,
        "coupon_active": bool(coupon.active) if coupon is not None else None,
        "coupon_redeemed": (coupon.redemption_count > 0) if coupon is not None else None,
        **_cosmetic_meta_fields(row.reward_type, row.reward_value, cosmetics_map),
        **_code_pool_meta_fields(row.reward_type, row.reward_value, code_pools_map),
        "revealed_code": (revealed_codes or {}).get(row.id),
    }


_QUEST_CODE_RATE_LOCK = threading.Lock()
_QUEST_CODE_FAILURES: dict[tuple[int, int], deque[float]] = {}
_QUEST_CODE_WINDOW_SEC = 60.0
_QUEST_CODE_MAX_FAILURES = 5


def _assert_quest_code_rate_limit(user_id: int, quest_id: int) -> None:
    now = time.monotonic()
    key = (int(user_id), int(quest_id))
    with _QUEST_CODE_RATE_LOCK:
        bucket = _QUEST_CODE_FAILURES.get(key)
        if bucket is None:
            return
        while bucket and (now - bucket[0]) > _QUEST_CODE_WINDOW_SEC:
            bucket.popleft()
        if not bucket:
            _QUEST_CODE_FAILURES.pop(key, None)
            return
        if len(bucket) >= _QUEST_CODE_MAX_FAILURES:
            raise PassRateLimitError(
                "Zu viele falsche Codewort-Versuche. Bitte warte eine Minute."
            )


def _record_quest_code_failure(user_id: int, quest_id: int) -> None:
    now = time.monotonic()
    key = (int(user_id), int(quest_id))
    with _QUEST_CODE_RATE_LOCK:
        if len(_QUEST_CODE_FAILURES) > 4096:
            _QUEST_CODE_FAILURES.clear()
        bucket = _QUEST_CODE_FAILURES.setdefault(key, deque())
        while bucket and (now - bucket[0]) > _QUEST_CODE_WINDOW_SEC:
            bucket.popleft()
        bucket.append(now)


def _clear_quest_code_failures(user_id: int, quest_id: int) -> None:
    with _QUEST_CODE_RATE_LOCK:
        _QUEST_CODE_FAILURES.pop((int(user_id), int(quest_id)), None)


def _hash_quest_secret_code(raw_code: str, *, salt: str | None = None) -> tuple[str, str]:
    normalized = raw_code.strip().casefold()
    code_salt = salt or secrets.token_hex(16)
    secret_bytes = str(settings.secret_key).encode("utf-8")
    digest = hmac.new(
        secret_bytes,
        f"{code_salt}:{normalized}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest, code_salt


def _verify_quest_secret_code(config_json: str | None, raw_code: str | None) -> bool:
    if not raw_code or not raw_code.strip():
        return False
    cfg = _parse_json_dict(config_json) or {}
    stored_hash = str(cfg.get("code_hash") or "")
    stored_salt = str(cfg.get("code_salt") or "")
    if not stored_hash or not stored_salt:
        return False
    candidate_hash, _ = _hash_quest_secret_code(raw_code, salt=stored_salt)
    return hmac.compare_digest(stored_hash, candidate_hash)


def _validate_and_build_quest_config(
    quest_type: str,
    *,
    action_url: str | None,
    action_label: str | None,
    secret_code: str | None,
    existing_config_json: str | None = None,
    fields_set: set[str] | None = None,
) -> str | None:
    if quest_type == "link_visit":
        existing_cfg = _parse_json_dict(existing_config_json) or {}
        if fields_set is None or "action_url" in fields_set:
            raw_url = (action_url or "").strip()
        else:
            raw_url = str(existing_cfg.get("action_url") or "").strip()
        parsed = urlparse(raw_url)
        if parsed.scheme.lower() != "https" or not parsed.netloc or len(raw_url) > 500:
            raise PassValidationError(
                "Für Link-Aufgaben ist eine gültige https://-Adresse erforderlich"
            )
        if fields_set is None or "action_label" in fields_set:
            clean_label = (action_label or "").strip()[:64] or None
        else:
            clean_label = str(existing_cfg.get("action_label") or "").strip()[:64] or None
        return json.dumps(
            {"action_url": raw_url, "action_label": clean_label},
            ensure_ascii=False,
        )

    if quest_type == "secret_code":
        raw_secret = (secret_code or "").strip()
        if raw_secret:
            if not (3 <= len(raw_secret) <= 64):
                raise PassValidationError(
                    "Das Codewort muss zwischen 3 und 64 Zeichen lang sein"
                )
            digest, code_salt = _hash_quest_secret_code(raw_secret)
            return json.dumps(
                {"code_hash": digest, "code_salt": code_salt},
                ensure_ascii=False,
            )
        existing_cfg = _parse_json_dict(existing_config_json) or {}
        if existing_cfg.get("code_hash") and existing_cfg.get("code_salt"):
            return json.dumps(
                {
                    "code_hash": existing_cfg["code_hash"],
                    "code_salt": existing_cfg["code_salt"],
                },
                ensure_ascii=False,
            )
        raise PassValidationError(
            "Für Codewort-Aufgaben muss ein Codewort (mindestens 3 Zeichen) hinterlegt sein"
        )

    return None


def _serialize_quest(
    q: PassQuest,
    *,
    comp_count: int = 0,
    current_progress: int = 0,
    now: datetime | None = None,
) -> dict[str, Any]:
    cfg = _parse_json_dict(q.config_json) or {}
    meta = get_quest_type_meta(q.quest_type)
    target_count = max(1, int(getattr(q, "target_count", 1) or 1))
    max_comp = max(1, int(q.max_completions_per_period))
    action_url = str(cfg.get("action_url")) if q.quest_type == "link_visit" and cfg.get("action_url") else None
    action_label = str(cfg.get("action_label")) if q.quest_type == "link_visit" and cfg.get("action_label") else None
    has_secret_code = bool(q.quest_type == "secret_code" and cfg.get("code_hash"))
    return {
        "id": q.id,
        "pass_id": q.pass_id,
        "title": q.title,
        "description": getattr(q, "description", None),
        "quest_type": q.quest_type,
        "required_module": q.required_module,
        "xp_reward": int(q.xp_reward),
        "target_count": target_count,
        "max_completions_per_period": max_comp,
        "period": q.period,
        "sort_order": int(getattr(q, "sort_order", 0) or 0),
        "active": bool(q.active),
        "current_progress": max(0, int(current_progress)),
        "completion_count": max(0, int(comp_count)),
        "completed": comp_count >= max_comp,
        "period_key": _period_key(q.period, now),
        "action_url": action_url,
        "action_label": action_label,
        "has_secret_code": has_secret_code,
        "route_hint": meta.route_hint if meta is not None else None,
    }


def _serialize_tier(
    tier: PassTier,
    *,
    cosmetics_map: dict[int, CosmeticItem] | None = None,
    code_pools_map: dict[int, PassCodePool] | None = None,
    claimed: bool = False,
    revoked: bool = False,
    claimable: bool = False,
) -> dict[str, Any]:
    return {
        "id": tier.id,
        "pass_id": tier.pass_id,
        "level": tier.level,
        "track": tier.track,
        "reward_type": tier.reward_type,
        "reward_label": tier.reward_label,
        "reward_value": tier.reward_value,
        "icon_name": tier.icon_name,
        **_cosmetic_meta_fields(tier.reward_type, tier.reward_value, cosmetics_map),
        **_code_pool_meta_fields(tier.reward_type, tier.reward_value, code_pools_map),
        "claimed": claimed,
        "revoked": revoked,
        "claimable": claimable,
    }


def _serialize_pass(
    db: Session,
    pass_row: Pass,
    *,
    user_id: int | None = None,
    filter_modules: bool = True,
    module_flags: dict[str, bool] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    jetzt = now or _now()
    flags = module_flags if module_flags is not None else active_module_flags(db=db)
    is_open = _is_pass_currently_open(pass_row, jetzt)

    progress: PassUserProgress | None = None
    rewards_by_tier: dict[int, UserPassReward] = {}
    if user_id is not None:
        progress = (
            db.query(PassUserProgress)
            .filter(
                PassUserProgress.pass_id == pass_row.id,
                PassUserProgress.user_id == user_id,
            )
            .first()
        )
        for rw in (
            db.query(UserPassReward)
            .filter(
                UserPassReward.user_id == user_id,
                UserPassReward.pass_id == pass_row.id,
                UserPassReward.pass_tier_id.isnot(None),
            )
            .all()
        ):
            if rw.pass_tier_id is not None:
                rewards_by_tier[rw.pass_tier_id] = rw

    tiers = (
        db.query(PassTier)
        .filter(PassTier.pass_id == pass_row.id)
        .order_by(PassTier.level.asc(), PassTier.track.asc(), PassTier.id.asc())
        .all()
    )
    cosmetics_map = _load_cosmetics_for_items(db, tiers)
    code_pools_map = _load_code_pools_for_items(db, tiers)
    user_level = int(progress.level) if progress is not None else 0
    has_paid = bool(progress.has_paid) if progress is not None else False
    serialized_tiers = []
    for t in tiers:
        rw = rewards_by_tier.get(t.id)
        claimed = rw is not None
        revoked = rw is not None and rw.revoked_at is not None
        track_ok = t.track == "free" or has_paid
        claimable = (
            is_open
            and (not claimed)
            and track_ok
            and user_level >= int(t.level)
        )
        serialized_tiers.append(
            _serialize_tier(
                t,
                cosmetics_map=cosmetics_map,
                code_pools_map=code_pools_map,
                claimed=claimed,
                revoked=revoked,
                claimable=claimable,
            )
        )

    quests_q = db.query(PassQuest).filter(PassQuest.pass_id == pass_row.id)
    if filter_modules:
        quests_q = quests_q.filter(PassQuest.active.is_(True))
    quests = quests_q.order_by(PassQuest.sort_order.asc(), PassQuest.id.asc()).all()

    completions_map: dict[tuple[int, str], tuple[int, int]] = {}
    if user_id is not None and quests:
        q_ids = [q.id for q in quests]
        for comp in (
            db.query(PassQuestCompletion)
            .filter(
                PassQuestCompletion.user_id == user_id,
                PassQuestCompletion.quest_id.in_(q_ids),
            )
            .all()
        ):
            completions_map[(comp.quest_id, comp.period_key)] = (
                int(comp.completion_count),
                int(getattr(comp, "current_progress", 0) or 0),
            )

    serialized_quests = []
    for q in quests:
        if filter_modules and not _is_module_enabled(q.required_module, flags):
            continue
        p_key = _period_key(q.period, jetzt)
        comp_count, curr_prog = completions_map.get((q.id, p_key), (0, 0))
        serialized_quests.append(
            _serialize_quest(
                q,
                comp_count=comp_count,
                current_progress=curr_prog,
                now=jetzt,
            )
        )

    return {
        "id": pass_row.id,
        "slug": pass_row.slug,
        "title": pass_row.title,
        "season_name": pass_row.season_name,
        "chapter_name": pass_row.chapter_name,
        "token_name": pass_row.token_name,
        "description": pass_row.description,
        "status": pass_row.status,
        "starts_at": pass_row.starts_at,
        "ends_at": pass_row.ends_at,
        "paid_price_cents": pass_row.paid_price_cents,
        "level_price_cents": pass_row.level_price_cents,
        "currency": pass_row.currency,
        "max_level": pass_row.max_level,
        "xp_per_level": pass_row.xp_per_level,
        "daily_checkin_xp": pass_row.daily_checkin_xp,
        "streak_bonus_xp": pass_row.streak_bonus_xp,
        "instant_perks": _parse_json_dict(pass_row.instant_perks_json),
        "is_featured": bool(pass_row.is_featured),
        "is_currently_open": is_open,
        "created_at": pass_row.created_at,
        "updated_at": pass_row.updated_at,
        "progress": _serialize_progress(progress, today=jetzt.date()),
        "tiers": serialized_tiers,
        "quests": serialized_quests,
    }


def get_passes_overview(
    db: Session, user: User, *, include_archived: bool = False
) -> dict[str, Any]:
    from services import _billing_helpers

    flags = active_module_flags(db=db)
    payment_mode = _billing_helpers.resolve_payment_mode(debug_mode=bool(settings.debug))
    allowed_statuses = ("active", "ended", "archived") if include_archived else ("active", "ended")
    rows = (
        db.query(Pass)
        .filter(Pass.status.in_(allowed_statuses))
        .order_by(Pass.is_featured.desc(), Pass.starts_at.desc(), Pass.id.desc())
        .all()
    )
    stats = AchievementService.get_user_stats(db, user.id, fuer_fremde=False, pruefen=True)
    account_level = berechne_konto_level(
        int(stats.get("earned_points", 0)),
        active_seconds=int(stats.get("active_time_seconds", 0)),
    )
    now = _now()
    return {
        "default_pass_name": branding_service.get_default_pass_name(),
        "payment_mode": payment_mode,
        "billing_defaults": _load_billing_defaults(db, user),
        "account_level": account_level,
        "active_modules": flags,
        "passes": [
            _serialize_pass(
                db,
                row,
                user_id=user.id,
                filter_modules=True,
                module_flags=flags,
                now=now,
            )
            for row in rows
        ],
    }


def _load_user_rewards_with_coupons(
    db: Session, user_id: int
) -> tuple[list[UserPassReward], dict[int, ShopCoupon]]:
    rows = (
        db.query(UserPassReward)
        .filter(UserPassReward.user_id == user_id)
        .order_by(UserPassReward.granted_at.desc(), UserPassReward.id.desc())
        .all()
    )
    coupon_ids = [r.coupon_id for r in rows if r.coupon_id is not None]
    coupons_map: dict[int, ShopCoupon] = {}
    if coupon_ids:
        for cp in db.query(ShopCoupon).filter(ShopCoupon.id.in_(coupon_ids)).all():
            coupons_map[cp.id] = cp
    return rows, coupons_map


def get_user_collection(db: Session, user: User) -> dict[str, Any]:
    from services import pass_code_pool_service

    rows, coupons_map = _load_user_rewards_with_coupons(db, user.id)
    cosmetics_map = _load_cosmetics_for_items(db, rows)
    code_pools_map = _load_code_pools_for_items(db, rows)
    code_reward_ids = [
        rw.id
        for rw in rows
        if rw.reward_type == "code_pool" and rw.revoked_at is None
    ]
    revealed_codes = pass_code_pool_service.decrypt_reward_codes_map(
        db, user.id, code_reward_ids
    )

    earliest_progress = (
        db.query(Pass.season_name)
        .join(PassUserProgress, PassUserProgress.pass_id == Pass.id)
        .filter(PassUserProgress.user_id == user.id)
        .order_by(PassUserProgress.first_seen_at.asc(), PassUserProgress.id.asc())
        .first()
    )
    earliest_reward = (
        db.query(UserPassReward.season_name)
        .filter(UserPassReward.user_id == user.id)
        .order_by(UserPassReward.granted_at.asc(), UserPassReward.id.asc())
        .first()
    )
    member_since_season = (
        earliest_progress[0]
        if earliest_progress is not None
        else (earliest_reward[0] if earliest_reward is not None else None)
    )

    completed_passes_count = int(
        db.query(func.count(PassUserProgress.id))
        .join(Pass, Pass.id == PassUserProgress.pass_id)
        .filter(
            PassUserProgress.user_id == user.id,
            Pass.status != "draft",
            PassUserProgress.level >= Pass.max_level,
        )
        .scalar()
        or 0
    )

    total_vault_mb = 0
    total_ai_mb = 0
    for r in rows:
        if r.revoked_at is not None:
            continue
        if r.reward_type == "vault_quota_mb":
            total_vault_mb += _parse_int_field(r.reward_value, "amount_mb", "mb", "value")
        elif r.reward_type == "ai_quota_mb":
            total_ai_mb += _parse_int_field(r.reward_value, "amount_mb", "mb", "value")

    stats = AchievementService.get_user_stats(db, user.id, fuer_fremde=False, pruefen=True)
    account_level = berechne_konto_level(
        int(stats.get("earned_points", 0)),
        active_seconds=int(stats.get("active_time_seconds", 0)),
    )

    return {
        "member_since_season": member_since_season,
        "completed_passes_count": completed_passes_count,
        "total_vault_bonus_mb": total_vault_mb,
        "total_ai_bonus_mb": total_ai_mb,
        "account_level": account_level,
        "rewards": [
            _serialize_reward(
                r,
                coupons_map.get(r.coupon_id) if r.coupon_id is not None else None,
                cosmetics_map,
                code_pools_map,
                revealed_codes,
            )
            for r in rows
        ],
    }


def get_profile_pass_summary(db: Session, user_id: int) -> dict[str, Any]:
    """Kompakte Pass-Zusammenfassung fuer oeffentliche/eigene Profile."""
    earliest_progress = (
        db.query(Pass.season_name)
        .join(PassUserProgress, PassUserProgress.pass_id == Pass.id)
        .filter(PassUserProgress.user_id == user_id)
        .order_by(PassUserProgress.first_seen_at.asc(), PassUserProgress.id.asc())
        .first()
    )
    earliest_reward = (
        db.query(UserPassReward.season_name)
        .filter(UserPassReward.user_id == user_id)
        .order_by(UserPassReward.granted_at.asc(), UserPassReward.id.asc())
        .first()
    )
    member_since_season = (
        earliest_progress[0]
        if earliest_progress is not None
        else (earliest_reward[0] if earliest_reward is not None else None)
    )

    completed_passes_count = int(
        db.query(func.count(PassUserProgress.id))
        .join(Pass, Pass.id == PassUserProgress.pass_id)
        .filter(
            PassUserProgress.user_id == user_id,
            Pass.status != "draft",
            PassUserProgress.level >= Pass.max_level,
        )
        .scalar()
        or 0
    )
    active_passes_count = int(
        db.query(func.count(PassUserProgress.id))
        .join(Pass, Pass.id == PassUserProgress.pass_id)
        .filter(
            PassUserProgress.user_id == user_id,
            Pass.status == "active",
        )
        .scalar()
        or 0
    )
    earned_rewards_count = int(
        db.query(func.count(UserPassReward.id))
        .filter(
            UserPassReward.user_id == user_id,
            UserPassReward.revoked_at.is_(None),
        )
        .scalar()
        or 0
    )
    badge_rows = (
        db.query(UserPassReward)
        .filter(
            UserPassReward.user_id == user_id,
            UserPassReward.reward_type == "badge",
            UserPassReward.revoked_at.is_(None),
        )
        .order_by(UserPassReward.granted_at.desc(), UserPassReward.id.desc())
        .limit(24)
        .all()
    )
    badges = []
    for b in badge_rows:
        parsed = _parse_json_dict(b.reward_value)
        badge_key = str(parsed.get("badge_key")) if parsed and parsed.get("badge_key") else None
        badges.append(
            {
                "reward_id": b.id,
                "reward_label": b.reward_label,
                "season_name": b.season_name,
                "pass_title": b.pass_title,
                "badge_key": badge_key,
                "granted_at": b.granted_at,
            }
        )
    return {
        "member_since_season": member_since_season,
        "completed_passes_count": completed_passes_count,
        "active_passes_count": active_passes_count,
        "badges": badges,
        "earned_rewards_count": earned_rewards_count,
    }


def daily_checkin(db: Session, user: User, pass_id: int) -> dict[str, Any]:
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    now = _now()
    if not _is_pass_currently_open(pass_row, now):
        raise PassConflictError("Dieser Pass ist derzeit nicht aktiv oder bereits abgelaufen")

    progress = _get_or_create_progress(db, pass_row.id, user.id, lock=True)
    today = now.date()
    if progress.last_checkin_date == today:
        raise PassConflictError("Du hast heute bereits für diesen Pass eingecheckt")

    if progress.last_checkin_date == today - timedelta(days=1):
        progress.checkin_streak = int(progress.checkin_streak) + 1
    else:
        progress.checkin_streak = 1
    progress.last_checkin_date = today

    xp_gained = max(0, int(pass_row.daily_checkin_xp))
    streak_bonus_applied = False
    if progress.checkin_streak > 0 and progress.checkin_streak % 7 == 0 and pass_row.streak_bonus_xp > 0:
        xp_gained += int(pass_row.streak_bonus_xp)
        streak_bonus_applied = True

    old_level = int(progress.level)
    progress.xp = int(progress.xp) + xp_gained
    progress.level = _calc_level(pass_row, progress.xp)
    leveled_up = progress.level > old_level

    db.commit()
    db.refresh(progress)

    if leveled_up:
        _dispatch_pass_notification(
            db,
            user_id=user.id,
            event_type="pass_level_up",
            title=f"Level {progress.level} erreicht",
            body=f"Du hast in {pass_row.title} Stufe {progress.level} erreicht.",
            extra={"pass_id": pass_row.id, "level": progress.level},
        )
        _emit_level_progress_webhooks(
            db,
            pass_row=pass_row,
            user_id=user.id,
            old_level=old_level,
            new_level=int(progress.level),
            commit=True,
        )

    if record_quest_event(db, user.id, "daily_checkin"):
        db.commit()
        db.refresh(progress)

    return {
        "pass_id": pass_row.id,
        "xp_gained": xp_gained,
        "streak_bonus_applied": streak_bonus_applied,
        "leveled_up": int(progress.level) > old_level,
        "progress": _serialize_progress(progress, today=today),
    }


def _get_or_create_quest_completion(
    db: Session, quest_id: int, user_id: int, period_key: str
) -> PassQuestCompletion | None:
    comp = (
        db.query(PassQuestCompletion)
        .filter(
            PassQuestCompletion.quest_id == quest_id,
            PassQuestCompletion.user_id == user_id,
            PassQuestCompletion.period_key == period_key,
        )
        .with_for_update()
        .first()
    )
    if comp is not None:
        return comp
    comp = PassQuestCompletion(
        quest_id=quest_id,
        user_id=user_id,
        period_key=period_key,
        current_progress=0,
        completion_count=0,
    )
    try:
        with db.begin_nested():
            db.add(comp)
            db.flush()
    except IntegrityError:
        comp = (
            db.query(PassQuestCompletion)
            .filter(
                PassQuestCompletion.quest_id == quest_id,
                PassQuestCompletion.user_id == user_id,
                PassQuestCompletion.period_key == period_key,
            )
            .with_for_update()
            .first()
        )
    return comp


def _advance_quest_completion(
    db: Session,
    *,
    quest: PassQuest,
    pass_row: Pass,
    user_id: int,
    now: datetime,
    complete_immediately: bool = False,
) -> tuple[PassQuestCompletion | None, PassUserProgress | None, int, int, int]:
    """Zaehlt 1 Schritt (oder vollen Abschluss) fuer eine Aufgabe unter Lock.

    Rueckgabe: ``(comp, progress, xp_gained, old_level, new_level)``.
    """
    p_key = _period_key(quest.period, now)
    comp = _get_or_create_quest_completion(db, quest.id, user_id, p_key)
    if comp is None or comp.completion_count >= quest.max_completions_per_period:
        return comp, None, 0, 0, 0

    target = max(1, int(getattr(quest, "target_count", 1) or 1))
    if complete_immediately:
        comp.current_progress = target
    else:
        comp.current_progress = int(getattr(comp, "current_progress", 0) or 0) + 1

    if comp.current_progress < target:
        return comp, None, 0, 0, 0

    comp.current_progress = 0
    comp.completion_count += 1
    progress = _get_or_create_progress(db, pass_row.id, user_id, lock=True)
    old_level = int(progress.level)
    xp_gained = int(quest.xp_reward)
    progress.xp = int(progress.xp) + xp_gained
    progress.level = _calc_level(pass_row, progress.xp)
    return comp, progress, xp_gained, old_level, int(progress.level)


def record_quest_event(db: Session, user_id: int | None, quest_type: str) -> int:
    """Inkrementiert passende aktive Quests bis zum Perioden-Deckel (fail-safe)."""
    if not user_id or quest_type not in PASS_QUEST_TYPES or not passes_enabled(db=db):
        return 0
    now = _now()
    flags = active_module_flags(db=db)
    level_ups: list[tuple[Pass, int, int]] = []
    incremented = 0
    try:
        with db.begin_nested():
            active_passes = (
                db.query(Pass).filter(Pass.status == "active").all()
            )
            open_passes = {
                p.id: p for p in active_passes if _is_pass_currently_open(p, now)
            }
            if not open_passes:
                return 0
            quests = (
                db.query(PassQuest)
                .filter(
                    PassQuest.pass_id.in_(list(open_passes.keys())),
                    PassQuest.quest_type == quest_type,
                    PassQuest.active.is_(True),
                )
                .order_by(PassQuest.id.asc())
                .all()
            )
            for q in quests:
                if not _is_module_enabled(q.required_module, flags):
                    continue
                pass_row = open_passes[q.pass_id]
                comp, progress, _xp_gained, old_level, new_level = _advance_quest_completion(
                    db,
                    quest=q,
                    pass_row=pass_row,
                    user_id=user_id,
                    now=now,
                    complete_immediately=False,
                )
                if comp is None or (
                    comp.completion_count >= q.max_completions_per_period and progress is None
                ):
                    continue
                incremented += 1
                if progress is not None and new_level > old_level:
                    level_ups.append((pass_row, old_level, new_level))
    except Exception:
        logger.warning("Pass-Quest-Ereignis %s fehlgeschlagen", quest_type, exc_info=True)
        return 0

    for pass_obj, prev_lvl, lvl in level_ups:
        _dispatch_pass_notification(
            db,
            user_id=user_id,
            event_type="pass_level_up",
            title=f"Level {lvl} erreicht",
            body=f"Du hast in {pass_obj.title} Stufe {lvl} erreicht.",
            extra={"pass_id": pass_obj.id, "level": lvl},
        )
        _emit_level_progress_webhooks(
            db,
            pass_row=pass_obj,
            user_id=user_id,
            old_level=prev_lvl,
            new_level=lvl,
            commit=False,
        )
    return incremented


def complete_quest(
    db: Session,
    user: User,
    pass_id: int,
    quest_id: int,
    *,
    code: str | None = None,
) -> dict[str, Any]:
    """Schliesst eine interaktive Betreiber-Aufgabe (`link_visit` oder `secret_code`) ab."""
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    now = _now()
    if not _is_pass_currently_open(pass_row, now):
        raise PassConflictError("Dieser Pass ist derzeit nicht aktiv oder bereits abgelaufen")

    quest = (
        db.query(PassQuest)
        .filter(PassQuest.id == quest_id, PassQuest.pass_id == pass_id)
        .first()
    )
    if quest is None:
        raise PassNotFoundError("Aufgabe nicht gefunden")
    if not bool(quest.active):
        raise PassConflictError("Diese Aufgabe ist derzeit deaktiviert")
    if quest.quest_type not in SELF_COMPLETABLE_QUEST_TYPES:
        raise PassForbiddenError(
            "Diese Aufgabe wird automatisch durch Aktivitäten oder durch das Team bestätigt"
        )
    flags = active_module_flags(db=db)
    if not _is_module_enabled(quest.required_module, flags):
        raise PassConflictError("Das zugehörige Modul dieser Aufgabe ist deaktiviert")

    p_key = _period_key(quest.period, now)
    existing_comp = _get_or_create_quest_completion(db, quest.id, user.id, p_key)
    if existing_comp is not None and existing_comp.completion_count >= quest.max_completions_per_period:
        raise PassConflictError("Diese Aufgabe wurde in diesem Zeitraum bereits abgeschlossen")

    if quest.quest_type == "secret_code":
        _assert_quest_code_rate_limit(user.id, quest.id)
        if not _verify_quest_secret_code(quest.config_json, code):
            _record_quest_code_failure(user.id, quest.id)
            raise PassValidationError("Ungültiges Codewort")
        _clear_quest_code_failures(user.id, quest.id)

    comp, progress, xp_gained, old_level, new_level = _advance_quest_completion(
        db,
        quest=quest,
        pass_row=pass_row,
        user_id=user.id,
        now=now,
        complete_immediately=True,
    )
    if progress is None:
        raise PassConflictError("Diese Aufgabe konnte nicht abgeschlossen werden")

    db.commit()
    db.refresh(progress)
    if comp is not None:
        db.refresh(comp)

    leveled_up = new_level > old_level
    if leveled_up:
        _dispatch_pass_notification(
            db,
            user_id=user.id,
            event_type="pass_level_up",
            title=f"Level {new_level} erreicht",
            body=f"Du hast in {pass_row.title} Stufe {new_level} erreicht.",
            extra={"pass_id": pass_row.id, "level": new_level},
        )
        _emit_level_progress_webhooks(
            db,
            pass_row=pass_row,
            user_id=user.id,
            old_level=old_level,
            new_level=new_level,
            commit=True,
        )

    return {
        "quest": _serialize_quest(
            quest,
            comp_count=int(comp.completion_count) if comp is not None else 1,
            current_progress=int(getattr(comp, "current_progress", 0) or 0) if comp is not None else 0,
            now=now,
        ),
        "xp_gained": xp_gained,
        "leveled_up": leveled_up,
        "progress": _serialize_progress(progress, today=now.date()),
    }


def _create_reward_coupon(
    db: Session,
    *,
    pass_row: Pass,
    tier: PassTier,
    now: datetime,
) -> tuple[ShopCoupon, str]:
    spec = _parse_json_dict(tier.reward_value) or {}
    raw_type = str(spec.get("discount_type") or "").strip().lower()
    if not raw_type:
        if "fixed_cents" in spec:
            raw_type = "fixed_cents"
        else:
            raw_type = "percent"
    if raw_type == "percent":
        discount_value = _parse_int_field(
            json.dumps(spec), "discount_value", "discount_percent", "percent", "value"
        )
        discount_value = min(99, max(1, discount_value or 10))
    else:
        raw_type = "fixed_cents"
        discount_value = max(
            1,
            _parse_int_field(
                json.dumps(spec), "discount_value", "fixed_cents", "amount_cents", "value"
            )
            or 500,
        )

    scope = str(spec.get("scope") or "all").strip().lower()
    if scope not in ("all", "plans", "addons"):
        scope = "all"
    min_gross = max(0, int(spec.get("min_gross_cents") or 0))
    valid_days = spec.get("valid_days")
    valid_until = (
        now + timedelta(days=int(valid_days))
        if isinstance(valid_days, int) and valid_days > 0
        else None
    )

    code = f"PASS-{pass_row.id}-{tier.level}-{secrets.token_hex(4).upper()}"[:48]
    coupon = ShopCoupon(
        code=code,
        name=f"{pass_row.title}: {tier.reward_label}"[:128],
        promo_text=f"{pass_row.season_name} · Stufe {tier.level}"[:240],
        discount_type=raw_type,
        discount_value=discount_value,
        currency=pass_row.currency or "EUR",
        scope=scope,
        min_gross_cents=min_gross,
        max_redemptions=1,
        redemption_count=0,
        valid_from=now,
        valid_until=valid_until,
        active=True,
    )
    db.add(coupon)
    db.flush()
    stored_value = json.dumps(
        {
            **spec,
            "code": coupon.code,
            "coupon_id": coupon.id,
            "discount_type": coupon.discount_type,
            "discount_value": coupon.discount_value,
        },
        ensure_ascii=False,
    )
    return coupon, stored_value


def _grant_single_tier(
    db: Session,
    *,
    pass_row: Pass,
    tier: PassTier,
    progress: PassUserProgress,
    user: User,
    now: datetime,
    revealed_codes: dict[int, str] | None = None,
) -> tuple[UserPassReward, ShopCoupon | None]:
    existing = (
        db.query(UserPassReward)
        .filter(
            UserPassReward.user_id == user.id,
            UserPassReward.pass_tier_id == tier.id,
        )
        .first()
    )
    if existing is not None:
        raise PassConflictError("Belohnung wurde bereits eingelöst oder entzogen")

    coupon: ShopCoupon | None = None
    reward_value = tier.reward_value
    if tier.reward_type == "coupon":
        coupon, reward_value = _create_reward_coupon(
            db, pass_row=pass_row, tier=tier, now=now
        )
    elif tier.reward_type == "xp_boost":
        boost_xp = _parse_int_field(tier.reward_value, "xp", "amount", "value")
        if boost_xp > 0:
            progress.xp = int(progress.xp) + boost_xp
            progress.level = _calc_level(pass_row, progress.xp)

    reward = UserPassReward(
        user_id=user.id,
        pass_id=pass_row.id,
        pass_tier_id=tier.id,
        season_name=pass_row.season_name,
        pass_title=pass_row.title,
        reward_type=tier.reward_type,
        reward_label=tier.reward_label,
        reward_value=reward_value,
        granted_at=now,
        coupon_id=coupon.id if coupon is not None else None,
    )
    try:
        with db.begin_nested():
            db.add(reward)
            db.flush()
            if tier.reward_type == "cosmetic":
                from services import cosmetic_service

                cid = _extract_cosmetic_id(reward.reward_value)
                if cid <= 0:
                    raise PassValidationError("Ungültige Kosmetik-Stufe")
                try:
                    cosmetic_service.grant_cosmetic(
                        db,
                        user_id=user.id,
                        cosmetic_id=cid,
                        source="pass",
                        source_ref_id=reward.id,
                    )
                except cosmetic_service.CosmeticNotFoundError as exc:
                    raise PassValidationError(str(exc)) from exc
            elif tier.reward_type == "code_pool":
                from services import pass_code_pool_service

                pool_id = pass_code_pool_service.parse_pool_id_from_tier_value(
                    tier.reward_value
                )
                if pool_id is None or pool_id <= 0:
                    raise PassValidationError("Ungültige Code-Pool-Stufe")
                entry, pool, plaintext = pass_code_pool_service.claim_code_entry_for_reward(
                    db,
                    pool_id=pool_id,
                    user_id=user.id,
                    reward_id=reward.id,
                    now=now,
                )
                # Niemals Klartext-Code in reward_value oder Audit/Snapshot ablegen.
                reward.reward_value = json.dumps(
                    {
                        "pool_id": pool.id,
                        "pool_name": pool.name,
                        "code_entry_id": entry.id,
                        "code_hint": entry.code_hint,
                    },
                    ensure_ascii=False,
                )
                if revealed_codes is not None:
                    revealed_codes[reward.id] = plaintext
    except IntegrityError as exc:
        raise PassConflictError("Belohnung wurde bereits eingelöst") from exc
    return reward, coupon


def claim_tier(
    db: Session, user: User, pass_id: int, tier_id: int
) -> dict[str, Any]:
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    now = _now()
    if not _is_pass_currently_open(pass_row, now):
        raise PassConflictError("Dieser Pass ist derzeit nicht aktiv oder bereits abgelaufen")

    tier = (
        db.query(PassTier)
        .filter(PassTier.id == tier_id, PassTier.pass_id == pass_id)
        .first()
    )
    if tier is None:
        raise PassNotFoundError("Pass-Stufe nicht gefunden")

    progress = (
        db.query(PassUserProgress)
        .filter(
            PassUserProgress.pass_id == pass_id,
            PassUserProgress.user_id == user.id,
        )
        .with_for_update()
        .first()
    )
    if progress is None or int(progress.level) < int(tier.level):
        raise PassForbiddenError("Stufe wurde noch nicht erreicht")
    if tier.track == "paid" and not bool(progress.has_paid):
        raise PassForbiddenError("Für diese Belohnung ist der Paid-Pass erforderlich")

    old_level = int(progress.level)
    revealed_codes: dict[int, str] = {}
    reward, coupon = _grant_single_tier(
        db,
        pass_row=pass_row,
        tier=tier,
        progress=progress,
        user=user,
        now=now,
        revealed_codes=revealed_codes,
    )
    db.commit()
    db.refresh(reward)
    db.refresh(progress)

    _emit_tier_claimed_webhook(
        db, pass_row=pass_row, user=user, reward=reward, commit=True
    )
    _emit_level_progress_webhooks(
        db,
        pass_row=pass_row,
        user_id=user.id,
        old_level=old_level,
        new_level=int(progress.level),
        commit=True,
    )

    cosmetics_map = _load_cosmetics_for_items(db, [reward])
    code_pools_map = _load_code_pools_for_items(db, [reward])
    return {
        "claimed": [
            _serialize_reward(
                reward,
                coupon,
                cosmetics_map,
                code_pools_map,
                revealed_codes,
            )
        ],
        "progress": _serialize_progress(progress, today=now.date()),
    }


def claim_all_tiers(db: Session, user: User, pass_id: int) -> dict[str, Any]:
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    now = _now()
    if not _is_pass_currently_open(pass_row, now):
        raise PassConflictError("Dieser Pass ist derzeit nicht aktiv oder bereits abgelaufen")

    progress = (
        db.query(PassUserProgress)
        .filter(
            PassUserProgress.pass_id == pass_id,
            PassUserProgress.user_id == user.id,
        )
        .with_for_update()
        .first()
    )
    if progress is None:
        return {
            "claimed": [],
            "progress": _serialize_progress(None, today=now.date()),
        }

    tiers = (
        db.query(PassTier)
        .filter(PassTier.pass_id == pass_id)
        .order_by(PassTier.level.asc(), PassTier.track.asc(), PassTier.id.asc())
        .all()
    )
    existing_tier_ids = {
        row[0]
        for row in db.query(UserPassReward.pass_tier_id)
        .filter(
            UserPassReward.user_id == user.id,
            UserPassReward.pass_id == pass_id,
            UserPassReward.pass_tier_id.isnot(None),
        )
        .all()
        if row[0] is not None
    }

    old_level = int(progress.level)
    revealed_codes: dict[int, str] = {}
    claimed_pairs: list[tuple[UserPassReward, ShopCoupon | None]] = []
    # Wiederholen, falls ein XP-Boost eine hoehere Stufe im selben Zug freischaltet.
    while True:
        granted_in_pass = False
        for tier in tiers:
            if tier.id in existing_tier_ids:
                continue
            if int(tier.level) > int(progress.level):
                continue
            if tier.track == "paid" and not bool(progress.has_paid):
                continue
            reward, coupon = _grant_single_tier(
                db,
                pass_row=pass_row,
                tier=tier,
                progress=progress,
                user=user,
                now=now,
                revealed_codes=revealed_codes,
            )
            existing_tier_ids.add(tier.id)
            claimed_pairs.append((reward, coupon))
            granted_in_pass = True
        if not granted_in_pass:
            break

    db.commit()
    for reward, _ in claimed_pairs:
        db.refresh(reward)
    db.refresh(progress)

    for reward, _ in claimed_pairs:
        _emit_tier_claimed_webhook(
            db, pass_row=pass_row, user=user, reward=reward, commit=True
        )
    _emit_level_progress_webhooks(
        db,
        pass_row=pass_row,
        user_id=user.id,
        old_level=old_level,
        new_level=int(progress.level),
        commit=True,
    )

    reward_rows = [rw for rw, _ in claimed_pairs]
    cosmetics_map = _load_cosmetics_for_items(db, reward_rows)
    code_pools_map = _load_code_pools_for_items(db, reward_rows)
    return {
        "claimed": [
            _serialize_reward(rw, cp, cosmetics_map, code_pools_map, revealed_codes)
            for rw, cp in claimed_pairs
        ],
        "progress": _serialize_progress(progress, today=now.date()),
    }


def _load_billing_defaults(db: Session, user: User) -> dict[str, str | None] | None:
    """Liest vorhandene Rechnungsdaten aus der letzten Bestellung oder der Konto-E-Mail."""
    from services import _billing_helpers

    return _billing_helpers.load_billing_defaults(db, user)


def _normalize_buyer_fields(
    *,
    buyer_name: str | None,
    buyer_street: str | None,
    buyer_postal_code: str | None,
    buyer_city: str | None,
    buyer_country: str | None,
    buyer_email: str | None,
) -> dict[str, str | None]:
    from services import _billing_helpers

    try:
        return _billing_helpers.normalize_buyer_fields(
            buyer_name=buyer_name,
            buyer_street=buyer_street,
            buyer_postal_code=buyer_postal_code,
            buyer_city=buyer_city,
            buyer_country=buyer_country,
            buyer_email=buyer_email,
        )
    except _billing_helpers.BillingValidationError as exc:
        raise PassValidationError(str(exc)) from exc


def create_pass_checkout(
    db: Session,
    *,
    user: User,
    pass_id: int,
    kind: str,
    levels_count: int = 1,
    target_user_id: int | None = None,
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
) -> dict[str, Any]:
    if kind not in PASS_ORDER_KINDS:
        raise PassValidationError("Ungültige Bestellart")
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    now = _now()
    if not _is_pass_currently_open(pass_row, now):
        raise PassConflictError("Dieser Pass ist nicht aktiv oder bereits abgelaufen")

    if kind == "gift_pass":
        target_user: User | None = None
        if target_user_id is not None:
            target_user = db.query(User).filter(User.id == target_user_id).first()
        elif target_username and target_username.strip():
            target_user = (
                db.query(User)
                .filter(User.username.ilike(target_username.strip()))
                .first()
            )
        else:
            raise PassValidationError("Empfänger für das Pass-Geschenk erforderlich")
        if target_user is None or not target_user.is_active:
            raise PassNotFoundError("Zielbenutzer nicht gefunden")
        if target_user.id == user.id:
            raise PassValidationError("Du kannst dir keinen Pass selbst schenken")
    else:
        if target_user_id is not None and target_user_id != user.id:
            raise PassValidationError("Fremder Empfänger ist nur bei gift_pass erlaubt")
        target_user = user

    progress = (
        db.query(PassUserProgress)
        .filter(
            PassUserProgress.pass_id == pass_row.id,
            PassUserProgress.user_id == target_user.id,
        )
        .first()
    )

    if kind in ("paid_pass", "gift_pass"):
        if progress is not None and bool(progress.has_paid):
            raise PassConflictError("Der Paid-Pass ist für dieses Konto bereits freigeschaltet")
        effective_levels = 0
        gross_before_coupon = int(pass_row.paid_price_cents)
        item_label = (
            f"{pass_row.title} (Geschenk für {target_user.username})"
            if kind == "gift_pass"
            else f"{pass_row.title} (Paid-Pass)"
        )
    else:
        if levels_count < 1:
            raise PassValidationError("Mindestens 1 Stufe erforderlich")
        current_level = int(progress.level) if progress is not None else 0
        if current_level + levels_count > int(pass_row.max_level):
            raise PassValidationError("Stufenkauf überschreitet das maximale Pass-Level")
        effective_levels = int(levels_count)
        gross_before_coupon = int(pass_row.level_price_cents) * effective_levels
        item_label = f"{pass_row.title} (+{effective_levels} Stufen)"

    from services import _billing_helpers, shop_order_service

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

    order = ShopOrder(
        number=f"PASS-TMP-{secrets.token_hex(6).upper()}",
        user_id=user.id,
        status="pending_payment",
        currency=pass_row.currency or "EUR",
        billing_interval="month",
        billing_mode="prepaid",
        months=1,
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
        payment_provider="demo" if use_demo else ("coupon" if gross_cents == 0 else "stripe"),
    )
    db.add(order)
    db.flush()
    order.number = shop_order_service.next_order_number(order)

    order_item = ShopOrderItem(
        order_id=order.id,
        kind="pass",
        plan_id=None,
        addon_id=None,
        game_type="paesse",
        name=item_label[:255],
        quantity=1,
        unit_price_cents=gross_before_coupon,
        tax_rate_percent=tax_rate,
        net_cents=net_cents,
        tax_cents=tax_cents,
        gross_cents=gross_cents,
    )
    db.add(order_item)

    pass_order = PassOrder(
        order_id=order.id,
        user_id=user.id,
        target_user_id=target_user.id,
        pass_id=pass_row.id,
        kind=kind,
        levels_count=effective_levels,
        status="pending",
    )
    db.add(pass_order)
    db.flush()

    try:
        paid_or_pending_order, checkout_url = _billing_helpers.finalize_one_time_order_checkout(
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
    except _billing_helpers.BillingConflictError as exc:
        raise PassConflictError(str(exc)) from exc
    except _billing_helpers.BillingServiceError as exc:
        raise PassServiceError(str(exc)) from exc

    db.refresh(pass_order)
    return {
        "order_id": paid_or_pending_order.id,
        "order_number": paid_or_pending_order.number,
        "status": paid_or_pending_order.status,
        "pass_order_status": pass_order.status,
        "gross_cents": paid_or_pending_order.gross_cents,
        "currency": paid_or_pending_order.currency,
        "checkout_url": checkout_url,
    }


def on_order_paid(db: Session, order: ShopOrder) -> None:
    """Wird bei Zahlungseingang aus ``shop_order_service.apply_payment`` aufgerufen."""
    pass_order = (
        db.query(PassOrder)
        .filter(PassOrder.order_id == order.id)
        .with_for_update()
        .first()
    )
    if pass_order is None or pass_order.status != "pending":
        return

    pass_row = db.query(Pass).filter(Pass.id == pass_order.pass_id).first()
    if pass_row is None:
        return

    progress = _get_or_create_progress(
        db, pass_row.id, pass_order.target_user_id, lock=True
    )
    was_paid = bool(progress.has_paid)
    old_level = int(progress.level)
    if pass_order.kind == "paid_pass":
        progress.has_paid = True
        progress.paid_source = "purchase"
        progress.gifted_by_user_id = None
    elif pass_order.kind == "gift_pass":
        progress.has_paid = True
        progress.paid_source = "gift"
        progress.gifted_by_user_id = pass_order.user_id
    elif pass_order.kind == "levels":
        gained_xp = max(0, int(pass_order.levels_count)) * max(1, int(pass_row.xp_per_level))
        progress.xp = int(progress.xp) + gained_xp
        progress.level = _calc_level(pass_row, progress.xp)

    pass_order.status = "granted"
    db.flush()

    if pass_order.kind == "gift_pass":
        sender = db.query(User).filter(User.id == pass_order.user_id).first()
        sender_name = sender.username if sender else "Jemand"
        _dispatch_pass_notification(
            db,
            user_id=pass_order.target_user_id,
            event_type="pass_gift_received",
            title="Pass-Geschenk erhalten",
            body=f"{sender_name} hat dir den Paid-Pass für {pass_row.title} geschenkt.",
            extra={"pass_id": pass_row.id, "from_user_id": pass_order.user_id},
        )

    if pass_order.kind in ("paid_pass", "gift_pass") and not was_paid:
        _safe_enqueue_webhook(
            db,
            event_type="pass.paid_unlocked",
            pass_id=pass_row.id,
            payload={
                "pass_id": pass_row.id,
                "pass_title": pass_row.title,
                "season_name": pass_row.season_name,
                "user_id": pass_order.target_user_id,
                "source": progress.paid_source,
            },
            commit=False,
        )
    elif pass_order.kind == "levels":
        _emit_level_progress_webhooks(
            db,
            pass_row=pass_row,
            user_id=pass_order.target_user_id,
            old_level=old_level,
            new_level=int(progress.level),
            commit=False,
        )


def _revoke_reward_row(
    db: Session,
    reward: UserPassReward,
    *,
    reason: str,
    actor_user_id: int | None,
    now: datetime,
    skip_if_coupon_used: bool = False,
) -> bool:
    if reward.revoked_at is not None:
        return False
    if reward.reward_type == "coupon" and reward.coupon_id is not None:
        coupon = (
            db.query(ShopCoupon)
            .filter(ShopCoupon.id == reward.coupon_id)
            .with_for_update()
            .first()
        )
        if coupon is not None:
            if skip_if_coupon_used and int(coupon.redemption_count) > 0:
                return False
            if int(coupon.redemption_count) == 0:
                coupon.active = False
                shop_coupon_service._deactivate_stripe_promo_best_effort(coupon)
    elif reward.reward_type == "cosmetic":
        from services import cosmetic_service

        cid = _extract_cosmetic_id(reward.reward_value)
        if cid > 0:
            cosmetic_service.revoke_cosmetic_for_source(
                db,
                user_id=reward.user_id,
                cosmetic_id=cid,
                source="pass",
                source_ref_id=reward.id,
                actor_user_id=actor_user_id,
                reason=reason,
            )
    # code_pool-Eintraege bleiben beim Entzug bewusst als ausgegeben markiert,
    # damit ein bereits aufgedeckter Code niemals an einen zweiten Nutzer geht.
    reward.revoked_at = now
    reward.revoked_by = actor_user_id
    reward.revoked_reason = reason
    return True


def on_order_refunded(db: Session, order: ShopOrder) -> None:
    """Widerruft Pass-Vorteile und ungenutzte Rewards fail-closed bei Refund/Chargeback."""
    pass_order = (
        db.query(PassOrder)
        .filter(PassOrder.order_id == order.id)
        .with_for_update()
        .first()
    )
    if pass_order is None or pass_order.status == "refunded":
        return

    was_granted = pass_order.status == "granted"
    pass_order.status = "refunded"
    if not was_granted:
        return

    now = _now()
    pass_row = db.query(Pass).filter(Pass.id == pass_order.pass_id).first()
    progress = (
        db.query(PassUserProgress)
        .filter(
            PassUserProgress.pass_id == pass_order.pass_id,
            PassUserProgress.user_id == pass_order.target_user_id,
        )
        .with_for_update()
        .first()
    )

    if pass_order.kind in ("paid_pass", "gift_pass"):
        other_paid = (
            db.query(PassOrder.id)
            .filter(
                PassOrder.pass_id == pass_order.pass_id,
                PassOrder.target_user_id == pass_order.target_user_id,
                PassOrder.kind.in_(("paid_pass", "gift_pass")),
                PassOrder.status == "granted",
                PassOrder.id != pass_order.id,
            )
            .first()
        )
        if other_paid is None and progress is not None:
            progress.has_paid = False
            progress.paid_source = None
            progress.gifted_by_user_id = None
            paid_rewards = (
                db.query(UserPassReward)
                .join(PassTier, PassTier.id == UserPassReward.pass_tier_id)
                .filter(
                    UserPassReward.user_id == pass_order.target_user_id,
                    UserPassReward.pass_id == pass_order.pass_id,
                    UserPassReward.revoked_at.is_(None),
                    PassTier.track == "paid",
                )
                .all()
            )
            for rw in paid_rewards:
                _revoke_reward_row(
                    db,
                    rw,
                    reason="refund",
                    actor_user_id=None,
                    now=now,
                    skip_if_coupon_used=True,
                )
    elif pass_order.kind == "levels" and progress is not None and pass_row is not None:
        reverted_xp = max(0, int(pass_order.levels_count)) * max(1, int(pass_row.xp_per_level))
        progress.xp = max(0, int(progress.xp) - reverted_xp)
        progress.level = _calc_level(pass_row, progress.xp)
        above_rewards = (
            db.query(UserPassReward)
            .join(PassTier, PassTier.id == UserPassReward.pass_tier_id)
            .filter(
                UserPassReward.user_id == pass_order.target_user_id,
                UserPassReward.pass_id == pass_order.pass_id,
                UserPassReward.revoked_at.is_(None),
                PassTier.level > progress.level,
            )
            .all()
        )
        for rw in above_rewards:
            _revoke_reward_row(
                db,
                rw,
                reason="refund",
                actor_user_id=None,
                now=now,
                skip_if_coupon_used=True,
            )


# ── Admin / Betreiber ────────────────────────────────────────────────────────


def list_all_passes_admin(db: Session) -> list[dict[str, Any]]:
    rows = db.query(Pass).order_by(Pass.id.desc()).all()
    return [
        _serialize_pass(db, row, user_id=None, filter_modules=False)
        for row in rows
    ]


def search_users_admin(
    db: Session, query: str = "", limit: int = 40
) -> list[dict[str, Any]]:
    """Listet aktive Benutzer nach Benutzername fuer die Admin-Auswahl."""
    clean = (query or "").strip()
    q = db.query(User).filter(User.is_active.is_(True))
    if clean:
        escaped = clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        q = q.filter(User.username.ilike(like, escape="\\"))
    capped = max(1, min(int(limit), 100))
    users = q.order_by(User.username.asc(), User.id.asc()).limit(capped).all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "display_name": None,
        }
        for u in users
    ]


def list_user_rewards_admin(db: Session, target_user_id: int) -> list[dict[str, Any]]:
    """Liefert erhaltene Pass-Belohnungen eines Benutzers fuer Admin-Verwaltung (ohne Klartext-Codes)."""
    target = db.query(User).filter(User.id == target_user_id).first()
    if target is None or not target.is_active:
        raise PassNotFoundError("Zielbenutzer nicht gefunden")
    rows, coupons_map = _load_user_rewards_with_coupons(db, target.id)
    cosmetics_map = _load_cosmetics_for_items(db, rows)
    code_pools_map = _load_code_pools_for_items(db, rows)
    return [
        _serialize_reward(
            r,
            coupons_map.get(r.coupon_id) if r.coupon_id is not None else None,
            cosmetics_map,
            code_pools_map,
        )
        for r in rows
    ]


def create_pass_admin(
    db: Session, actor: User, payload: PassCreateRequest
) -> dict[str, Any]:
    starts = _as_utc(payload.starts_at)
    ends = _as_utc(payload.ends_at)
    if starts is not None and ends is not None and ends <= starts:
        raise PassValidationError("Endzeitpunkt muss nach dem Startzeitpunkt liegen")
    slug = payload.slug.strip().lower()
    if db.query(Pass.id).filter(Pass.slug == slug).first() is not None:
        raise PassConflictError("Ein Pass mit diesem Slug existiert bereits")

    pass_row = Pass(
        slug=slug,
        title=payload.title.strip(),
        season_name=payload.season_name.strip(),
        chapter_name=payload.chapter_name.strip() if payload.chapter_name else None,
        token_name=payload.token_name.strip() or "Pass-Token",
        description=payload.description.strip() if payload.description else None,
        status=payload.status,
        starts_at=starts,
        ends_at=ends,
        paid_price_cents=int(payload.paid_price_cents),
        level_price_cents=int(payload.level_price_cents),
        currency=payload.currency.strip().upper(),
        max_level=int(payload.max_level),
        xp_per_level=int(payload.xp_per_level),
        daily_checkin_xp=int(payload.daily_checkin_xp),
        streak_bonus_xp=int(payload.streak_bonus_xp),
        instant_perks_json=(
            json.dumps(payload.instant_perks, ensure_ascii=False)
            if payload.instant_perks is not None
            else None
        ),
        is_featured=bool(payload.is_featured),
        created_by=actor.id,
    )
    db.add(pass_row)
    db.flush()
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.pass.created",
        target_type="pass",
        target_id=pass_row.id,
        details={"slug": pass_row.slug, "status": pass_row.status},
    )
    db.commit()
    db.refresh(pass_row)

    if pass_row.status == "active":
        _dispatch_pass_notification(
            db,
            user_id=None,
            event_type="pass_season_started",
            title="Neuer Pass gestartet",
            body=f"{pass_row.title} ({pass_row.season_name}) ist jetzt verfügbar.",
            extra={"pass_id": pass_row.id, "season_name": pass_row.season_name},
        )
    return _serialize_pass(db, pass_row, user_id=None, filter_modules=False)


def update_pass_admin(
    db: Session, actor: User, pass_id: int, payload: PassUpdateRequest
) -> dict[str, Any]:
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")

    prev_status = pass_row.status
    data = payload.model_dump(exclude_unset=True)
    notify_users = bool(data.pop("notify_users", True))

    if "instant_perks" in data:
        perks = data.pop("instant_perks")
        pass_row.instant_perks_json = (
            json.dumps(perks, ensure_ascii=False) if perks is not None else None
        )
    if "starts_at" in data:
        data["starts_at"] = _as_utc(data["starts_at"])
    if "ends_at" in data:
        data["ends_at"] = _as_utc(data["ends_at"])

    for key, val in data.items():
        if isinstance(val, str) and key in ("title", "season_name", "chapter_name", "token_name", "description"):
            val = val.strip() or (None if key in ("chapter_name", "description") else val)
        if key == "currency" and isinstance(val, str):
            val = val.strip().upper()
        setattr(pass_row, key, val)

    eff_starts = _as_utc(pass_row.starts_at)
    eff_ends = _as_utc(pass_row.ends_at)
    if eff_starts is not None and eff_ends is not None and eff_ends <= eff_starts:
        raise PassValidationError("Endzeitpunkt muss nach dem Startzeitpunkt liegen")

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.pass.updated",
        target_type="pass",
        target_id=pass_row.id,
        details={"status": pass_row.status, "fields": sorted(data.keys())},
    )
    db.commit()
    db.refresh(pass_row)

    if notify_users and prev_status != "active" and pass_row.status == "active":
        _dispatch_pass_notification(
            db,
            user_id=None,
            event_type="pass_season_started",
            title="Neue Season gestartet",
            body=f"{pass_row.title} ({pass_row.season_name}) ist jetzt aktiv.",
            extra={"pass_id": pass_row.id, "season_name": pass_row.season_name},
        )
    return _serialize_pass(db, pass_row, user_id=None, filter_modules=False)


def delete_pass_admin(db: Session, actor: User, pass_id: int) -> None:
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    has_orders = (
        db.query(PassOrder.id).filter(PassOrder.pass_id == pass_id).first() is not None
    )
    if has_orders:
        raise PassConflictError(
            "Pass hat bereits Bestellungen und kann nur archiviert werden"
        )
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.pass.deleted",
        target_type="pass",
        target_id=pass_row.id,
        details={"slug": pass_row.slug},
    )
    db.delete(pass_row)
    db.commit()


def create_tier_admin(
    db: Session, actor: User, pass_id: int, payload: PassTierWrite
) -> dict[str, Any]:
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    if payload.level > pass_row.max_level:
        raise PassValidationError("Stufe darf max_level des Passes nicht überschreiten")
    normalized_value = _validate_and_normalize_tier_cosmetic(
        db, payload.reward_type, payload.reward_value
    )
    tier = PassTier(
        pass_id=pass_id,
        level=int(payload.level),
        track=payload.track,
        reward_type=payload.reward_type,
        reward_label=payload.reward_label.strip(),
        reward_value=normalized_value,
        icon_name=payload.icon_name.strip() if payload.icon_name else None,
    )
    db.add(tier)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise PassConflictError("Für dieses Level und diese Spur existiert bereits eine Stufe") from exc
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.tier.created",
        target_type="pass_tier",
        target_id=tier.id,
        details={"pass_id": pass_id, "level": tier.level, "track": tier.track},
    )
    db.commit()
    db.refresh(tier)
    cosmetics_map = _load_cosmetics_for_items(db, [tier])
    code_pools_map = _load_code_pools_for_items(db, [tier])
    return _serialize_tier(
        tier, cosmetics_map=cosmetics_map, code_pools_map=code_pools_map
    )


def update_tier_admin(
    db: Session, actor: User, tier_id: int, payload: PassTierUpdate
) -> dict[str, Any]:
    tier = db.query(PassTier).filter(PassTier.id == tier_id).first()
    if tier is None:
        raise PassNotFoundError("Pass-Stufe nicht gefunden")
    pass_row = db.query(Pass).filter(Pass.id == tier.pass_id).first()
    data = payload.model_dump(exclude_unset=True)
    if "level" in data and pass_row is not None and int(data["level"]) > pass_row.max_level:
        raise PassValidationError("Stufe darf max_level des Passes nicht überschreiten")
    next_reward_type = str(data.get("reward_type", tier.reward_type))
    if "reward_value" in data or next_reward_type in ("cosmetic", "code_pool"):
        raw_val = data.pop("reward_value") if "reward_value" in data else tier.reward_value
        tier.reward_value = _validate_and_normalize_tier_cosmetic(
            db, next_reward_type, raw_val
        )
    for key, val in data.items():
        if isinstance(val, str):
            val = val.strip()
        setattr(tier, key, val)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise PassConflictError("Für dieses Level und diese Spur existiert bereits eine Stufe") from exc
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.tier.updated",
        target_type="pass_tier",
        target_id=tier.id,
        details={"pass_id": tier.pass_id},
    )
    db.commit()
    db.refresh(tier)
    cosmetics_map = _load_cosmetics_for_items(db, [tier])
    code_pools_map = _load_code_pools_for_items(db, [tier])
    return _serialize_tier(
        tier, cosmetics_map=cosmetics_map, code_pools_map=code_pools_map
    )


def delete_tier_admin(db: Session, actor: User, tier_id: int) -> None:
    tier = db.query(PassTier).filter(PassTier.id == tier_id).first()
    if tier is None:
        raise PassNotFoundError("Pass-Stufe nicht gefunden")
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.tier.deleted",
        target_type="pass_tier",
        target_id=tier.id,
        details={"pass_id": tier.pass_id, "level": tier.level, "track": tier.track},
    )
    db.delete(tier)
    db.commit()


def create_quest_admin(
    db: Session, actor: User, pass_id: int, payload: PassQuestWrite
) -> dict[str, Any]:
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    required_module = payload.required_module
    if "required_module" not in payload.model_fields_set and required_module is None:
        required_module = default_module_for_quest_type(payload.quest_type)
    config_json = _validate_and_build_quest_config(
        payload.quest_type,
        action_url=payload.action_url,
        action_label=payload.action_label,
        secret_code=payload.secret_code,
    )
    clean_desc = payload.description.strip() if isinstance(payload.description, str) and payload.description.strip() else None
    quest = PassQuest(
        pass_id=pass_id,
        title=payload.title.strip(),
        description=clean_desc,
        quest_type=payload.quest_type,
        required_module=required_module,
        xp_reward=int(payload.xp_reward),
        target_count=max(1, int(payload.target_count)),
        max_completions_per_period=int(payload.max_completions_per_period),
        period=payload.period,
        config_json=config_json,
        sort_order=int(payload.sort_order),
        active=bool(payload.active),
    )
    db.add(quest)
    db.flush()
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.quest.created",
        target_type="pass_quest",
        target_id=quest.id,
        details={"pass_id": pass_id, "quest_type": quest.quest_type},
    )
    db.commit()
    db.refresh(quest)
    return _serialize_quest(quest)


def update_quest_admin(
    db: Session, actor: User, quest_id: int, payload: PassQuestUpdate
) -> dict[str, Any]:
    quest = db.query(PassQuest).filter(PassQuest.id == quest_id).first()
    if quest is None:
        raise PassNotFoundError("Quest nicht gefunden")
    fields_set = set(payload.model_fields_set)
    data = payload.model_dump(exclude_unset=True)
    new_type = str(data.get("quest_type") or quest.quest_type)
    config_json = _validate_and_build_quest_config(
        new_type,
        action_url=data.get("action_url"),
        action_label=data.get("action_label"),
        secret_code=data.get("secret_code"),
        existing_config_json=quest.config_json,
        fields_set=fields_set,
    )
    for key in ("action_url", "action_label", "secret_code"):
        data.pop(key, None)

    if "quest_type" in fields_set and "required_module" not in fields_set:
        quest.required_module = default_module_for_quest_type(new_type)

    for key, val in data.items():
        if key == "title" and isinstance(val, str):
            val = val.strip()
        elif key == "description":
            val = val.strip() if isinstance(val, str) and val.strip() else None
        setattr(quest, key, val)
    quest.config_json = config_json
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.quest.updated",
        target_type="pass_quest",
        target_id=quest.id,
        details={"pass_id": quest.pass_id},
    )
    db.commit()
    db.refresh(quest)
    return _serialize_quest(quest)


def grant_quest_admin(
    db: Session,
    actor: User,
    quest_id: int,
    target_user_id: int | None = None,
    *,
    target_username: str | None = None,
) -> dict[str, Any]:
    quest = db.query(PassQuest).filter(PassQuest.id == quest_id).first()
    if quest is None:
        raise PassNotFoundError("Aufgabe nicht gefunden")
    pass_row = db.query(Pass).filter(Pass.id == quest.pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    now = _now()
    if not _is_pass_currently_open(pass_row, now):
        raise PassConflictError("Dieser Pass ist derzeit nicht aktiv oder bereits abgelaufen")
    if not bool(quest.active):
        raise PassConflictError("Diese Aufgabe ist derzeit deaktiviert")

    if target_user_id is not None:
        target = db.query(User).filter(User.id == target_user_id).first()
    elif target_username and target_username.strip():
        target = (
            db.query(User)
            .filter(func.lower(User.username) == target_username.strip().lower())
            .first()
        )
    else:
        target = None
    if target is None or not target.is_active:
        raise PassNotFoundError("Zielbenutzer nicht gefunden")

    p_key = _period_key(quest.period, now)
    existing_comp = _get_or_create_quest_completion(db, quest.id, target.id, p_key)
    if existing_comp is not None and existing_comp.completion_count >= quest.max_completions_per_period:
        raise PassConflictError("Diese Aufgabe wurde in diesem Zeitraum bereits abgeschlossen")

    comp, progress, xp_gained, old_level, new_level = _advance_quest_completion(
        db,
        quest=quest,
        pass_row=pass_row,
        user_id=target.id,
        now=now,
        complete_immediately=True,
    )
    if progress is None:
        raise PassConflictError("Aufgabe konnte nicht gutgeschrieben werden")

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.quest.granted",
        target_type="pass_quest",
        target_id=quest.id,
        details={"pass_id": pass_row.id, "target_user_id": target.id, "xp_gained": xp_gained},
    )
    db.commit()
    db.refresh(progress)
    if comp is not None:
        db.refresh(comp)

    leveled_up = new_level > old_level
    if leveled_up:
        _dispatch_pass_notification(
            db,
            user_id=target.id,
            event_type="pass_level_up",
            title=f"Level {new_level} erreicht",
            body=f"Du hast in {pass_row.title} Stufe {new_level} erreicht.",
            extra={"pass_id": pass_row.id, "level": new_level},
        )
        _emit_level_progress_webhooks(
            db,
            pass_row=pass_row,
            user_id=target.id,
            old_level=old_level,
            new_level=new_level,
            commit=True,
        )

    return {
        "quest": _serialize_quest(
            quest,
            comp_count=int(comp.completion_count) if comp is not None else 1,
            current_progress=int(getattr(comp, "current_progress", 0) or 0) if comp is not None else 0,
            now=now,
        ),
        "xp_gained": xp_gained,
        "leveled_up": leveled_up,
        "progress": _serialize_progress(progress, today=now.date()),
    }


def delete_quest_admin(db: Session, actor: User, quest_id: int) -> None:
    quest = db.query(PassQuest).filter(PassQuest.id == quest_id).first()
    if quest is None:
        raise PassNotFoundError("Quest nicht gefunden")
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.quest.deleted",
        target_type="pass_quest",
        target_id=quest.id,
        details={"pass_id": quest.pass_id},
    )
    db.delete(quest)
    db.commit()


def grant_paid_pass_admin(
    db: Session,
    actor: User,
    pass_id: int,
    target_user_id: int | None = None,
    *,
    target_username: str | None = None,
) -> dict[str, Any]:
    pass_row = db.query(Pass).filter(Pass.id == pass_id).first()
    if pass_row is None:
        raise PassNotFoundError("Pass nicht gefunden")
    if target_user_id is not None:
        target = db.query(User).filter(User.id == target_user_id).first()
    elif target_username and target_username.strip():
        target = (
            db.query(User)
            .filter(func.lower(User.username) == target_username.strip().lower())
            .first()
        )
    else:
        target = None
    if target is None or not target.is_active:
        raise PassNotFoundError("Zielbenutzer nicht gefunden")

    progress = _get_or_create_progress(db, pass_row.id, target.id, lock=True)
    was_paid = bool(progress.has_paid)
    progress.has_paid = True
    progress.paid_source = "admin"
    progress.gifted_by_user_id = None
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.pass.granted",
        target_type="pass",
        target_id=pass_row.id,
        details={"target_user_id": target.id},
    )
    db.commit()
    db.refresh(progress)
    if not was_paid:
        _safe_enqueue_webhook(
            db,
            event_type="pass.paid_unlocked",
            pass_id=pass_row.id,
            payload={
                "pass_id": pass_row.id,
                "pass_title": pass_row.title,
                "season_name": pass_row.season_name,
                "user_id": target.id,
                "source": "admin",
            },
            commit=True,
        )
    return _serialize_progress(progress)


def revoke_reward_admin(
    db: Session, actor: User, reward_id: int, *, reason: str
) -> dict[str, Any]:
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise PassValidationError("Begründung für den Entzug ist erforderlich")

    reward = (
        db.query(UserPassReward)
        .filter(UserPassReward.id == reward_id)
        .with_for_update()
        .first()
    )
    if reward is None:
        raise PassNotFoundError("Belohnung nicht gefunden")
    if reward.revoked_at is not None:
        raise PassConflictError("Belohnung wurde bereits entzogen")

    now = _now()
    _revoke_reward_row(
        db,
        reward,
        reason=clean_reason,
        actor_user_id=actor.id,
        now=now,
        skip_if_coupon_used=False,
    )
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="passes.reward.revoked",
        target_type="user_pass_reward",
        target_id=reward.id,
        details={
            "target_user_id": reward.user_id,
            "reward_type": reward.reward_type,
            "reason": clean_reason[:200],
        },
    )
    db.commit()
    db.refresh(reward)
    coupon = (
        db.query(ShopCoupon).filter(ShopCoupon.id == reward.coupon_id).first()
        if reward.coupon_id is not None
        else None
    )
    cosmetics_map = _load_cosmetics_for_items(db, [reward])
    code_pools_map = _load_code_pools_for_items(db, [reward])
    return _serialize_reward(reward, coupon, cosmetics_map, code_pools_map)
