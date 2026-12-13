"""Service fuer eigene DIS-verschluesselte Code-Pools im Pass-System."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import PassCodeEntry, PassCodePool, PassTier, User
from models.hoster import hash_token
from services._pass_errors import (
    PassConflictError,
    PassNotFoundError,
    PassServiceError,
    PassValidationError,
)
from services.dis_client import DisClient, DisDecryptionError, DisSidecarError

MAX_BULK_IMPORT_CODES = 5000
MAX_CODE_LENGTH = 256
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_UNSET = object()


def pool_aad(pool_id: int) -> str:
    """Kontextgebundene AAD fuer Codes eines Pools."""
    return f"msm:pass:code-pool:{pool_id}:entry"


def _code_hint(code: str) -> str:
    """Kurze Wiedererkennung fuer UI/Metadaten ohne Klartext-Code preiszugeben."""
    if len(code) > 6:
        return f"...{code[-4:]}"
    if len(code) >= 4:
        return f"...{code[-2:]}"
    return "****"


def parse_pool_id_from_tier_value(raw: str | dict[str, Any] | None) -> int | None:
    """Extrahiert ``code_pool_id`` aus einem JSON-Wert oder Dict."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        val = raw.get("code_pool_id")
        if val is not None and not isinstance(val, bool):
            try:
                pid = int(val)
                return pid if pid > 0 else None
            except (ValueError, TypeError):
                return None
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        parsed = None
    if isinstance(parsed, dict):
        return parse_pool_id_from_tier_value(parsed)
    if isinstance(parsed, int) and not isinstance(parsed, bool):
        return parsed if parsed > 0 else None
    try:
        pid = int(text)
        return pid if pid > 0 else None
    except (ValueError, TypeError):
        return None


def validate_tier_code_pool(
    db: Session,
    reward_value: str | dict[str, Any] | None,
) -> tuple[str, int]:
    """Prueft Referenz auf einen existierenden PassCodePool und normalisiert das JSON."""
    pool_id = parse_pool_id_from_tier_value(reward_value)
    if pool_id is None or pool_id <= 0:
        raise PassValidationError(
            "Für Code-Pool-Belohnungen ist ein gültiger Code-Pool erforderlich"
        )
    exists = db.query(PassCodePool.id).filter(PassCodePool.id == pool_id).first() is not None
    if not exists:
        raise PassValidationError("Ausgewählter Code-Pool existiert nicht")
    return json.dumps({"code_pool_id": pool_id}, ensure_ascii=False), pool_id


def _pool_tier_reference_counts(db: Session) -> dict[int, int]:
    rows = db.query(PassTier.reward_value).filter(PassTier.reward_type == "code_pool").all()
    counts: dict[int, int] = {}
    for (raw_val,) in rows:
        pid = parse_pool_id_from_tier_value(raw_val)
        if pid is not None and pid > 0:
            counts[pid] = counts.get(pid, 0) + 1
    return counts


def _pool_counts_map(db: Session, pool_ids: list[int] | None = None) -> dict[int, tuple[int, int, int]]:
    q = db.query(
        PassCodeEntry.pool_id,
        func.count(PassCodeEntry.id),
        func.coalesce(func.sum(case((PassCodeEntry.claimed_by_user_id.is_(None), 1), else_=0)), 0),
        func.coalesce(func.sum(case((PassCodeEntry.claimed_by_user_id.isnot(None), 1), else_=0)), 0),
    )
    if pool_ids is not None:
        if not pool_ids:
            return {}
        q = q.filter(PassCodeEntry.pool_id.in_(pool_ids))
    q = q.group_by(PassCodeEntry.pool_id)
    out: dict[int, tuple[int, int, int]] = {}
    for pid, total, avail, claimed in q.all():
        out[int(pid)] = (int(total or 0), int(avail or 0), int(claimed or 0))
    return out


def _serialize_pool(
    pool: PassCodePool,
    *,
    counts: tuple[int, int, int] = (0, 0, 0),
    referenced_tiers_count: int = 0,
) -> dict[str, Any]:
    total, available, claimed = counts
    return {
        "id": pool.id,
        "name": pool.name,
        "description": pool.description,
        "code_format_hint": pool.code_format_hint,
        "created_by_user_id": pool.created_by_user_id,
        "total_codes": total,
        "available_codes": available,
        "claimed_codes": claimed,
        "referenced_tiers_count": referenced_tiers_count,
        "created_at": pool.created_at,
        "updated_at": pool.updated_at,
    }


def list_pools(db: Session) -> list[dict[str, Any]]:
    """Listet alle Code-Pools mit aggregierten Zaehlern (niemals Klartext-Codes)."""
    pools = db.query(PassCodePool).order_by(PassCodePool.id.desc()).all()
    if not pools:
        return []
    counts_map = _pool_counts_map(db, [p.id for p in pools])
    ref_counts = _pool_tier_reference_counts(db)
    return [
        _serialize_pool(
            p,
            counts=counts_map.get(p.id, (0, 0, 0)),
            referenced_tiers_count=ref_counts.get(p.id, 0),
        )
        for p in pools
    ]


def create_pool(
    db: Session,
    *,
    actor: User,
    name: str,
    description: str | None = None,
    code_format_hint: str | None = None,
) -> dict[str, Any]:
    cleaned_name = name.strip()
    if not cleaned_name:
        raise PassValidationError("Pool-Name darf nicht leer sein")
    pool = PassCodePool(
        name=cleaned_name,
        description=description.strip() if description and description.strip() else None,
        code_format_hint=(
            code_format_hint.strip()
            if code_format_hint and code_format_hint.strip()
            else None
        ),
        created_by_user_id=actor.id,
    )
    db.add(pool)
    db.commit()
    db.refresh(pool)
    return _serialize_pool(pool)


def update_pool(
    db: Session,
    *,
    pool_id: int,
    name: Any = _UNSET,
    description: Any = _UNSET,
    code_format_hint: Any = _UNSET,
) -> dict[str, Any]:
    pool = db.query(PassCodePool).filter(PassCodePool.id == pool_id).first()
    if pool is None:
        raise PassNotFoundError("Code-Pool nicht gefunden")
    if name is not _UNSET and name is not None:
        cleaned = str(name).strip()
        if not cleaned:
            raise PassValidationError("Pool-Name darf nicht leer sein")
        pool.name = cleaned
    if description is not _UNSET:
        pool.description = str(description).strip() if description and str(description).strip() else None
    if code_format_hint is not _UNSET:
        pool.code_format_hint = (
            str(code_format_hint).strip()
            if code_format_hint and str(code_format_hint).strip()
            else None
        )
    db.commit()
    db.refresh(pool)
    counts = _pool_counts_map(db, [pool.id]).get(pool.id, (0, 0, 0))
    ref_counts = _pool_tier_reference_counts(db)
    return _serialize_pool(
        pool, counts=counts, referenced_tiers_count=ref_counts.get(pool.id, 0)
    )


def delete_pool(db: Session, *, pool_id: int) -> None:
    pool = db.query(PassCodePool).filter(PassCodePool.id == pool_id).first()
    if pool is None:
        raise PassNotFoundError("Code-Pool nicht gefunden")
    ref_counts = _pool_tier_reference_counts(db)
    if ref_counts.get(pool_id, 0) > 0:
        raise PassConflictError(
            "Code-Pool wird noch von mindestens einer Pass-Stufe verwendet"
        )
    db.delete(pool)
    db.commit()


def bulk_import_codes(
    db: Session,
    *,
    pool_id: int,
    raw_text: str,
) -> dict[str, int]:
    """Importiert Codes aus Zeilenumbruch-/Komma-getrenntem Text DIS-verschluesselt."""
    pool = db.query(PassCodePool).filter(PassCodePool.id == pool_id).first()
    if pool is None:
        raise PassNotFoundError("Code-Pool nicht gefunden")

    tokens = [
        part.strip()
        for line in raw_text.splitlines()
        for part in line.split(",")
    ]
    non_empty = [tok for tok in tokens if tok]
    if len(non_empty) > MAX_BULK_IMPORT_CODES:
        raise PassValidationError(
            f"Maximal {MAX_BULK_IMPORT_CODES} Codes pro Import zulässig"
        )

    existing_hashes = {
        row[0]
        for row in db.query(PassCodeEntry.code_hash)
        .filter(PassCodeEntry.pool_id == pool_id)
        .all()
    }
    seen_hashes: set[str] = set()
    aad = pool_aad(pool_id)

    new_entries: list[PassCodeEntry] = []
    duplicates_skipped = 0
    invalid_skipped = 0

    for token in non_empty:
        if len(token) > MAX_CODE_LENGTH or _CONTROL_CHARS_RE.search(token):
            invalid_skipped += 1
            continue
        digest = hash_token(token)
        if digest in existing_hashes or digest in seen_hashes:
            duplicates_skipped += 1
            continue
        seen_hashes.add(digest)
        try:
            encrypted = DisClient.encrypt(token, aad=aad)
        except DisSidecarError as exc:
            err = PassServiceError("Code-Verschlüsselung ist derzeit nicht verfügbar")
            err.status_code = 503
            err.code = "code_encryption_unavailable"
            raise err from exc
        new_entries.append(
            PassCodeEntry(
                pool_id=pool_id,
                code_encrypted=encrypted,
                code_hash=digest,
                code_hint=_code_hint(token),
            )
        )

    if new_entries:
        try:
            db.add_all(new_entries)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise PassConflictError(
                "Paralleler Code-Import hat einen Konflikt ausgelöst; bitte erneut versuchen"
            ) from exc

    total, available, _claimed = _pool_counts_map(db, [pool_id]).get(pool_id, (0, 0, 0))
    return {
        "added": len(new_entries),
        "duplicates_skipped": duplicates_skipped,
        "invalid_skipped": invalid_skipped,
        "total_codes": total,
        "available_codes": available,
    }


def claim_code_entry_for_reward(
    db: Session,
    *,
    pool_id: int,
    user_id: int,
    reward_id: int,
    now: datetime,
) -> tuple[PassCodeEntry, PassCodePool, str]:
    """Sperrt atomar einen freien Code im Pool und weist ihn einem Reward zu."""
    pool = db.query(PassCodePool).filter(PassCodePool.id == pool_id).first()
    if pool is None:
        raise PassConflictError("Code-Pool existiert nicht mehr")

    entry = (
        db.query(PassCodeEntry)
        .filter(
            PassCodeEntry.pool_id == pool_id,
            PassCodeEntry.claimed_by_user_id.is_(None),
        )
        .order_by(PassCodeEntry.id.asc())
        .with_for_update(skip_locked=True)
        .first()
    )
    if entry is None:
        raise PassConflictError("Code-Pool ist erschöpft")

    try:
        plaintext = DisClient.decrypt(entry.code_encrypted, aad=pool_aad(pool_id))
    except (DisDecryptionError, DisSidecarError) as exc:
        err = PassServiceError("Code konnte nicht entschlüsselt werden")
        err.status_code = 503
        err.code = "code_decryption_unavailable"
        raise err from exc

    entry.claimed_by_user_id = user_id
    entry.claimed_reward_id = reward_id
    entry.claimed_at = now
    return entry, pool, plaintext


def decrypt_reward_codes_map(
    db: Session,
    user_id: int,
    reward_ids: list[int],
) -> dict[int, str]:
    """Entschluesselt Codes ausschliesslich fuer Rewards des jeweiligen Eigentuemers."""
    if not reward_ids:
        return {}
    entries = (
        db.query(PassCodeEntry)
        .filter(
            PassCodeEntry.claimed_reward_id.in_(reward_ids),
            PassCodeEntry.claimed_by_user_id == user_id,
        )
        .all()
    )
    if not entries:
        return {}
    try:
        plaintexts = DisClient.decrypt_many(
            [(e.code_encrypted, pool_aad(e.pool_id)) for e in entries]
        )
    except DisSidecarError:
        return {}
    out: dict[int, str] = {}
    for entry, plain in zip(entries, plaintexts):
        if entry.claimed_reward_id is not None and plain is not None:
            out[entry.claimed_reward_id] = plain
    return out
