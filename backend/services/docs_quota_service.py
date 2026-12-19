"""Zentrale Aufloesung und Durchsetzung des Mounting-Docs-Speicherlimits.

Zwei Wege, ein Ergebnis (analog zu ``monitoring_quota_service`` und
``storage_quota_service``):

* **Owner**: Immer unbegrenzt.
* **Pass AN** (``passes_enabled``): Wert kommt aus ``PassPlan.docs_storage_mb``
  der wirksamen Pass-Stufe (``None`` = unbegrenzt, ``0`` = nur lesen/export).
* **Pass AUS**: Wert kommt aus ``RoleDocsQuota.docs_storage_mb`` der
  zugewiesenen Rollen. Bei mehreren Rollen gewinnt der grosszuegigste Wert
  (``None`` = unbegrenzt schlaegt jedes Zahl-Limit, sonst das Maximum). Hat
  keine Rolle eine Zeile, gilt keine Grenze.

Gezaehlt wird je Konto (Eigentuemer der Teams via ``Team.owner_user_id``) als
Summe ueber alle Teams und deren Dokumente:
``state_bytes + asset_bytes + revision_bytes``.
Die harten technischen Schutzgrenzen in ``docs_service.py`` gelten zusaetzlich.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from models import Document, PassPlan, RoleDocsQuota, Team, User
from services import pass_entitlement_service, role_service
from services.panel_settings_service import passes_enabled

MIB = 1024 * 1024
MAX_DOCS_STORAGE_MB = 1_048_576  # 1 TiB Obergrenze fuer Konfigurationen

DOCS_QUOTA_EXCEEDED_CODE = "DOCS_SPEICHER_VOLL"


@dataclass(frozen=True)
class DocsQuota:
    """Effektives Mounting-Docs-Speicherlimit eines Kontos."""

    docs_storage_mb: int | None
    quota_bytes: int | None
    unlimited: bool
    source: str  # "owner" | "pass" | "role" | "none"


_UNBEGRENZT_OWNER = DocsQuota(
    docs_storage_mb=None,
    quota_bytes=None,
    unlimited=True,
    source="owner",
)


def _clamp_mb(value: int | None) -> int | None:
    if value is None:
        return None
    return max(0, min(MAX_DOCS_STORAGE_MB, int(value)))


def _mb_to_quota(value_mb: int | None, source: str) -> DocsQuota:
    if value_mb is None:
        return DocsQuota(
            docs_storage_mb=None,
            quota_bytes=None,
            unlimited=True,
            source=source,
        )
    clamped = max(0, int(value_mb))
    return DocsQuota(
        docs_storage_mb=clamped,
        quota_bytes=clamped * MIB,
        unlimited=False,
        source=source,
    )


def get_role_quota(db: Session, role_id: int) -> dict[str, int | None]:
    """Gespeicherte Rollenwerte; ohne Zeile gilt keine Grenze."""
    row = db.get(RoleDocsQuota, role_id)
    if row is None:
        return {"docs_storage_mb": None}
    return {"docs_storage_mb": row.docs_storage_mb}


def upsert_role_quota(
    db: Session,
    role_id: int,
    *,
    docs_storage_mb: int | None,
) -> RoleDocsQuota:
    row = db.get(RoleDocsQuota, role_id)
    if row is None:
        row = RoleDocsQuota(role_id=role_id)
        db.add(row)
    row.docs_storage_mb = _clamp_mb(docs_storage_mb)
    db.flush()
    return row


def resolve_role_for_user(db: Session, user: User | None) -> DocsQuota:
    """Grosszuegigstes Docs-Speicherlimit der konfigurierten Rollen (Pass AUS)."""
    if user is None:
        return DocsQuota(None, None, True, "none")
    role_ids = role_service.effective_user_role_ids(db, user)
    if not role_ids:
        return DocsQuota(None, None, True, "none")
    rows = (
        db.query(RoleDocsQuota)
        .filter(RoleDocsQuota.role_id.in_(list(role_ids)))
        .all()
    )
    if not rows:
        return DocsQuota(None, None, True, "none")
    # Nur Rollen mit eigener Zeile tragen bei (Muster monitoring_quota_service).
    if any(row.docs_storage_mb is None for row in rows):
        return _mb_to_quota(None, "role")
    return _mb_to_quota(max(int(row.docs_storage_mb) for row in rows if row.docs_storage_mb is not None), "role")


def resolve(db: Session, user: User | None) -> DocsQuota:
    """Effektives Docs-Speicherlimit eines Kontos (Owner / Pass AN / Pass AUS)."""
    if user is None:
        return DocsQuota(None, None, True, "none")
    if getattr(user, "is_owner", False):
        return _UNBEGRENZT_OWNER
    if not passes_enabled(db=db):
        return resolve_role_for_user(db, user)
    plan: PassPlan | None = pass_entitlement_service.get_effective_pass_plan(db, user)
    if plan is None:
        return DocsQuota(None, None, True, "none")
    return _mb_to_quota(plan.docs_storage_mb, "pass")


def sperre_owner_quota(db: Session, owner_user_id: int) -> None:
    """Owner-weite Advisory-Sperre fuer Docs-Speicherpruefungen (vor Team-/Doc-Lock).

    Dieselbe Sperren-Hierarchie wie ``vault_blob_service.sperre_owner_quota``:
    immer vor ``_team_sperren`` und ``Document.with_for_update()``, damit
    parallele Schreibvorgaenge in verschiedenen Teams eines Kontos das Limit
    nicht gemeinsam ueberschreiten koennen und keine Deadlocks entstehen.
    """
    schluessel = int.from_bytes(
        hashlib.sha256(f"docs-owner-quota:{owner_user_id}".encode()).digest()[:8],
        "big",
        signed=True,
    )
    db.execute(text("SELECT pg_advisory_xact_lock(:schluessel)"), {"schluessel": schluessel})


def owner_id_for_team(db: Session, team_id: int) -> int | None:
    """Liefert die Eigentuemer-ID des Teams (Quota-Traeger)."""
    return db.scalar(select(Team.owner_user_id).where(Team.id == team_id))


def owner_belegt_gesamt(db: Session, owner_user_id: int) -> int:
    """Gesamter Docs-Speicherverbrauch eines Kontos ueber alle eigenen Teams."""
    gesamt = db.scalar(
        select(
            func.coalesce(
                func.sum(
                    func.coalesce(Document.state_bytes, 0)
                    + func.coalesce(Document.asset_bytes, 0)
                    + func.coalesce(Document.revision_bytes, 0)
                ),
                0,
            )
        )
        .select_from(Document)
        .join(Team, Team.id == Document.team_id)
        .where(Team.owner_user_id == owner_user_id)
    )
    return int(gesamt or 0)


def usage_summary(db: Session, user: User) -> dict[str, int | bool | str | None]:
    """Kompakter Verbrauchs-/Grenzwert-Stand fuer ``/api/docs/status`` und ``/api/passes/overview``."""
    quota = resolve(db, user)
    used = owner_belegt_gesamt(db, user.id)
    return {
        "used_bytes": used,
        "quota_bytes": quota.quota_bytes,
        "docs_storage_mb": quota.docs_storage_mb,
        "unlimited": quota.unlimited,
        "source": quota.source,
    }


def _raise_voll(*, used_bytes: int, limit_bytes: int, delta_bytes: int) -> None:
    raise HTTPException(
        status_code=507,
        detail={
            "code": DOCS_QUOTA_EXCEEDED_CODE,
            "message": (
                "Das Speicher-Limit für Mounting Docs ist erreicht. "
                "Lesen, Exportieren und Löschen bleiben möglich."
            ),
            "used_bytes": int(used_bytes),
            "limit_bytes": int(limit_bytes),
            "requested_bytes": int(max(0, delta_bytes)),
        },
    )


def ensure_space(
    db: Session,
    owner_user_id: int | None,
    delta_bytes: int,
    *,
    require_below_limit: bool = False,
    lock: bool = True,
) -> None:
    """Prueft (und sperrt optional), ob ``owner_user_id`` noch Platz hat.

    * Bei ``delta_bytes < 0`` (Verkleinerung) immer erlaubt.
    * Bei ``delta_bytes == 0`` wird nur geblockt, wenn ``require_below_limit=True``
      und der Verbrauch bereits ``>= limit_bytes`` ist (z. B. nach Downgrade oder
      Limit ``0`` beim Anlegen/Duplizieren leerer Dokumente oder Checkpoints).
    * Wirft HTTP ``507`` mit Code ``DOCS_SPEICHER_VOLL``.
    """
    if owner_user_id is None:
        return
    if lock:
        sperre_owner_quota(db, owner_user_id)
    owner = db.get(User, owner_user_id)
    quota = resolve(db, owner)
    if quota.unlimited or quota.quota_bytes is None:
        return
    used = owner_belegt_gesamt(db, owner_user_id)
    limit = quota.quota_bytes
    if delta_bytes > 0:
        if used + delta_bytes > limit:
            _raise_voll(used_bytes=used, limit_bytes=limit, delta_bytes=delta_bytes)
    elif require_below_limit and used >= limit:
        _raise_voll(used_bytes=used, limit_bytes=limit, delta_bytes=0)
