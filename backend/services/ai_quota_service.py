"""Der eine KI-Rechner: jede KI-Menge eines Kontos kommt aus dieser Datei.

Hier liegen die Tokenfenster, die Sprach- und Diktier-Minuten, die Denkstufe,
der Gedaechtnis-Vorrat, der Anhang-Speicher und die Zahl der KI-Projekte. Kein
anderer Dienst rechnet ein KI-Kontingent selbst aus; alle lesen
``resolve`` (oder die Huelle ``ai_limit_service.resolve_effective_limits``).

Die Reihenfolge ist fest und fuer jedes Feld gleich:

1. Owner: unbegrenzt.
2. Grundwert: **Pass an** -> die Werte der Pass-Stufe. **Pass aus** -> je Feld
   der hoechste Wert der Rollen des Kontos; hat keine Rolle etwas hinterlegt,
   gilt unbegrenzt (so war es schon vor dem Pass).
3. Add-ons kommen additiv dazu (Maik, 14.12.2026: "Pass-Stufe plus gekaufte
   Extras ergeben das Kontingent"). Ein Add-on mit Rolle liest die Werte dieser
   Rolle zur Laufzeit, damit eine Preisaenderung sofort gilt und die Zahlen
   nicht doppelt in der Datenbank stehen.
4. Eine Rolle, die aus einem Add-on stammt, zaehlt genau einmal: bei aktivem
   Pass ueber das Add-on (Rollen sind dann stumm), ohne Pass ueber die Rolle
   selbst (dann ist die Add-on-Rolle schon in den Rollen enthalten).
5. ``None`` heisst unbegrenzt und bleibt nach dem Addieren unbegrenzt.

Zwei bewusste Ausnahmen:

- Eine **Add-on-Rolle** mit leerem Feld gibt nichts dazu (``0``), nicht
  "unbegrenzt". Eine im Shop gepflegte Rolle ohne Kontingent darf kein
  unbegrenztes Kontingent verkaufen.
- Die Denkstufe ist ein Rang und wird nicht addiert, sondern der hoechste Wert
  gewinnt. Router-Zwang und Soft-Cap sind Schalter und kommen aus dem
  Grundwert; Add-ons aendern sie nicht.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from models import RoleAiLimit, RoleAiProjectQuota, User
from services import addon_quota_service, role_service
from services.ai_limit_service import LIMIT_MAXIMA

ORIGIN_OWNER = "owner"
ORIGIN_PASS = "pass"
ORIGIN_ROLES = "roles"
ORIGIN_NONE = "none"
ORIGIN_ADDONS = "addons"

#: Projektzahl, wenn weder Pass noch Rolle etwas hinterlegt hat.
DEFAULT_PROJECT_COUNT = 3

#: Felder, die eine Menge sind und darum addiert werden.
AMOUNT_FIELDS = (
    "five_hour_token_limit",
    "daily_token_limit",
    "weekly_token_limit",
    "monthly_token_limit",
    "monthly_realtime_minutes_limit",
    "monthly_dictation_minutes_limit",
    "max_memory_entries",
    "max_attachment_storage_mb",
)

_PLAN_FIELDS = {
    "five_hour_token_limit": "ai_five_hour_token_limit",
    "daily_token_limit": "ai_daily_token_limit",
    "weekly_token_limit": "ai_weekly_token_limit",
    "monthly_token_limit": "ai_monthly_token_limit",
    "monthly_realtime_minutes_limit": "ai_monthly_realtime_minutes_limit",
    "monthly_dictation_minutes_limit": "ai_monthly_dictation_minutes_limit",
    "max_reasoning_effort": "ai_max_reasoning_effort",
    "max_memory_entries": "ai_max_memory_entries",
    "max_attachment_storage_mb": "ai_max_attachment_storage_mb",
}

_SOURCE_FIELDS = AMOUNT_FIELDS + ("max_reasoning_effort", "project_count")


@dataclass(frozen=True)
class AiQuota:
    """Die gueltigen KI-Mengen eines Kontos samt ihrer Herkunft."""

    five_hour_token_limit: int | None
    daily_token_limit: int | None
    weekly_token_limit: int | None
    monthly_token_limit: int | None
    monthly_realtime_minutes_limit: int | None
    monthly_dictation_minutes_limit: int | None
    max_reasoning_effort: int | None
    max_memory_entries: int | None
    max_attachment_storage_mb: int | None
    #: Zahl der KI-Projekte; ``0`` heisst unbegrenzt.
    project_count: int
    router_only: bool
    soft_cap_downgrade: bool
    #: Je Feld die Herkunft, z. B. ``pass``, ``roles`` oder ``pass+addons``.
    sources: dict[str, str] = field(default_factory=dict)

    def source_of(self, field_name: str) -> str:
        return self.sources.get(field_name, ORIGIN_NONE)


def _unlimited(origin: str) -> AiQuota:
    """Alle Mengen unbegrenzt, Projektzahl unbegrenzt."""
    return AiQuota(
        five_hour_token_limit=None,
        daily_token_limit=None,
        weekly_token_limit=None,
        monthly_token_limit=None,
        monthly_realtime_minutes_limit=None,
        monthly_dictation_minutes_limit=None,
        max_reasoning_effort=None,
        max_memory_entries=None,
        max_attachment_storage_mb=None,
        project_count=0,
        router_only=False,
        soft_cap_downgrade=False,
        sources={name: origin for name in _SOURCE_FIELDS},
    )


def _role_limits(db: Session, role_ids: list[int]) -> list[RoleAiLimit]:
    if not role_ids:
        return []
    return (
        db.query(RoleAiLimit)
        .filter(RoleAiLimit.role_id.in_(list(role_ids)))
        .all()
    )


def _role_max(rows: list[RoleAiLimit], field_name: str) -> int | None:
    """Hoechster Wert der konfigurierten Rollen.

    ``rows`` ist hier hoechstens dann leer, wenn keine Rolle etwas hinterlegt
    hat — dann gilt unbegrenzt. Ein leeres Feld einer vorhandenen Zeile ist
    ebenfalls unbegrenzt und gewinnt darum.
    """
    values = [getattr(row, field_name) for row in rows]
    if not values or any(value is None for value in values):
        return None
    return max(int(value) for value in values)


def _addon_amount(rows: list[RoleAiLimit], field_name: str) -> int:
    """Was die Rollen der Add-ons dazugeben; ein leeres Feld gibt nichts dazu."""
    return sum(int(getattr(row, field_name) or 0) for row in rows)


def _add(base: int | None, bonus: int) -> int | None:
    return None if base is None else int(base) + bonus


def _role_project_count(db: Session, role_ids: list[int]) -> int:
    """Projektzahl der Rollen; ohne gepflegte Rolle gilt der Standard."""
    if not role_ids:
        return DEFAULT_PROJECT_COUNT
    rows = (
        db.query(RoleAiProjectQuota)
        .filter(RoleAiProjectQuota.role_id.in_(list(role_ids)))
        .all()
    )
    if not rows:
        return DEFAULT_PROJECT_COUNT
    values = [int(row.max_projects) for row in rows]
    return 0 if any(value == 0 for value in values) else max(values)


def resolve(db: Session, user: User | None) -> AiQuota:
    """Die gueltigen KI-Mengen dieses Kontos, mit Herkunft je Wert."""
    if user is None:
        return _unlimited(ORIGIN_NONE)
    if getattr(user, "is_owner", False):
        return _unlimited(ORIGIN_OWNER)

    from services import pass_entitlement_service

    plan = pass_entitlement_service.get_effective_pass_plan(db, user)
    addon_rows = addon_quota_service.account_rows(db, user.id)
    addon_role_ids = set(addon_quota_service.role_ids(addon_rows))
    addon_tokens = sum(row.extra_ai_tokens for row in addon_rows)

    if plan is not None:
        origin = ORIGIN_PASS
        base = {name: getattr(plan, attr) for name, attr in _PLAN_FIELDS.items()}
        project_count = (
            0 if plan.ai_max_projects is None else max(0, int(plan.ai_max_projects))
        )
        router_only = bool(plan.ai_router_only)
        soft_cap_downgrade = bool(plan.ai_soft_cap_downgrade)
        # Rollen sind bei aktivem Pass stumm; die gekaufte Rolle zaehlt hier.
        addon_limits = _role_limits(db, sorted(addon_role_ids))
    else:
        origin = ORIGIN_ROLES
        role_ids = role_service.effective_user_role_ids(db, user)
        role_rows = _role_limits(db, role_ids)
        base = {name: _role_max(role_rows, name) for name in _PLAN_FIELDS}
        project_count = _role_project_count(db, role_ids)
        router_only = bool(role_rows) and all(
            bool(row.router_only) for row in role_rows
        )
        soft_cap_downgrade = any(
            bool(row.soft_cap_downgrade) for row in role_rows
        )
        # Die Add-on-Rolle steckt schon in den Rollen; nicht zweimal zaehlen.
        addon_limits = []

    bonus = {name: _addon_amount(addon_limits, name) for name in AMOUNT_FIELDS}
    bonus["monthly_token_limit"] += addon_tokens

    values: dict[str, int | None] = {}
    sources: dict[str, str] = {}
    for name in AMOUNT_FIELDS:
        value = _add(base[name], bonus[name])
        if value is not None:
            value = max(0, min(int(value), LIMIT_MAXIMA[name]))
        values[name] = value
        sources[name] = f"{origin}+{ORIGIN_ADDONS}" if bonus[name] > 0 else origin

    reasoning_base = base["max_reasoning_effort"]
    addon_reasoning = max(
        (int(row.max_reasoning_effort or 0) for row in addon_limits),
        default=0,
    )
    max_reasoning_effort = (
        None if reasoning_base is None else max(int(reasoning_base), addon_reasoning)
    )

    sources["max_reasoning_effort"] = origin
    sources["project_count"] = origin

    return AiQuota(
        project_count=project_count,
        router_only=router_only,
        soft_cap_downgrade=soft_cap_downgrade,
        sources=sources,
        max_reasoning_effort=max_reasoning_effort,
        **values,
    )
