"""Zentrale Aufloesung des Domain-Kontingents (analog Monitoring-Quota).

Zwei Wege, ein Ergebnis:

* **Pass AN** (``passes_enabled``): Die Anzahl kommt aus ``PassPlan.max_domains``.
  Das Recht zum Anlegen regelt die globale Permission ``domains.manage``.
* **Pass AUS**: Die Rolle regelt beides ueber ``RoleDomainQuota`` (Schalter
  ``domains_enabled`` und ``max_domains``). Bei mehreren Rollen gewinnt die
  grosszuegigste Aufloesung; eine freigeschaltete Boolean gilt, sobald eine
  Rolle sie freigibt. Rollen ohne Zeile tragen nichts bei; hat keine Rolle eine
  Zeile, gilt keine Grenze.
* Owner bleibt in beiden Faellen unbegrenzt.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from sqlalchemy import func
from sqlalchemy.orm import Session

from models import PassPlan, RoleDomainQuota, User, UserDomain
from services import pass_entitlement_service, role_service
from services.panel_settings_service import passes_enabled


@dataclass(frozen=True)
class DomainQuota:
    """Effektive Domain-Grenzen eines Kontos."""

    domains_enabled: bool
    max_domains: int | None

    def as_dict(self) -> dict[str, int | bool | None]:
        return asdict(self)


_UNBEGRENZT = DomainQuota(domains_enabled=True, max_domains=None)


def _clamp(value: int | None, low: int, high: int) -> int | None:
    if value is None:
        return None
    return max(low, min(high, int(value)))


def _merge_optional_max(values: list[int | None]) -> int | None:
    if not values:
        return None
    if any(value is None for value in values):
        return None
    return max(int(value) for value in values if value is not None)


def count_user_domains(db: Session, user_id: int) -> int:
    return int(
        db.query(func.count(UserDomain.id))
        .filter(UserDomain.owner_user_id == user_id)
        .scalar()
        or 0
    )


def get_role_quota(db: Session, role_id: int) -> dict[str, int | bool | None]:
    """Gespeicherte Rollenwerte; ohne Zeile gilt keine Grenze."""
    row = db.get(RoleDomainQuota, role_id)
    if row is None:
        return _UNBEGRENZT.as_dict()
    return DomainQuota(
        domains_enabled=bool(row.domains_enabled),
        max_domains=row.max_domains,
    ).as_dict()


def upsert_role_quota(
    db: Session,
    role_id: int,
    *,
    max_domains: int | None,
    domains_enabled: bool = True,
) -> RoleDomainQuota:
    row = db.get(RoleDomainQuota, role_id)
    if row is None:
        row = RoleDomainQuota(role_id=role_id)
        db.add(row)
    row.domains_enabled = bool(domains_enabled)
    row.max_domains = _clamp(max_domains, 0, 10_000)
    db.flush()
    return row


def resolve_role_for_user(db: Session, user: User | None) -> DomainQuota:
    """Grosszuegigstes Domain-Kontingent der konfigurierten Rollen (Pass AUS)."""
    if user is None:
        return _UNBEGRENZT
    role_ids = role_service.effective_user_role_ids(db, user)
    if not role_ids:
        return _UNBEGRENZT
    rows = (
        db.query(RoleDomainQuota)
        .filter(RoleDomainQuota.role_id.in_(list(role_ids)))
        .all()
    )
    if not rows:
        return _UNBEGRENZT
    enabled_rows = [row for row in rows if bool(row.domains_enabled)]
    if not enabled_rows:
        return DomainQuota(domains_enabled=False, max_domains=0)
    return DomainQuota(
        domains_enabled=True,
        max_domains=_merge_optional_max([row.max_domains for row in enabled_rows]),
    )


def resolve(db: Session, user: User | None) -> DomainQuota:
    """Effektives Domain-Kontingent eines Kontos (Pass AN vs. AUS)."""
    if user is None:
        return _UNBEGRENZT
    if getattr(user, "is_owner", False):
        return _UNBEGRENZT
    if not passes_enabled(db=db):
        return resolve_role_for_user(db, user)
    plan: PassPlan | None = pass_entitlement_service.get_effective_pass_plan(db, user)
    if plan is None:
        return _UNBEGRENZT
    return DomainQuota(
        domains_enabled=True,
        max_domains=(
            None if plan.max_domains is None else max(0, int(plan.max_domains))
        ),
    )
