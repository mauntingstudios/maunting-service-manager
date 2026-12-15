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

import json
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from models import AiProvider, RoleAiLimit, RoleAiModelAccess, RoleAiProjectQuota, User
from services import addon_quota_service, ai_provider_service, role_service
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
    "max_context_tokens": "ai_max_context_tokens",
    "max_memory_entries": "ai_max_memory_entries",
    "max_attachment_storage_mb": "ai_max_attachment_storage_mb",
}

_SOURCE_FIELDS = AMOUNT_FIELDS + (
    "max_reasoning_effort",
    "max_context_tokens",
    "project_count",
    "allowed_models",
    "router_only",
)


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
    #: Kontextgroesse einer Anfrage; ``None`` heisst "nichts hinterlegt".
    max_context_tokens: int | None
    max_memory_entries: int | None
    max_attachment_storage_mb: int | None
    #: Zahl der KI-Projekte; ``0`` heisst unbegrenzt.
    project_count: int
    #: Zwingt auf den Singra-Router; kommt aus dem Grundwert (Pass oder Rolle).
    router_only: bool
    soft_cap_downgrade: bool
    #: Erlaubte Provider/Modelle; ``None`` heisst unbeschraenkt.
    allowed_models: dict[int, set[str]] | None = None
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
        max_context_tokens=None,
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


def _effektive_rollen_ids(db: Session, user: User) -> list[int]:
    """Rollen, die Rechte liefern: eigene Rollen plus Rollen der wirksamen Pass-Stufe.

    Die Stufenrollen stehen nie in ``user_roles``; ``role_service`` nimmt sie
    nur bei der Rechtepruefung dazu. Fuer die Modellwahl muss dieselbe Menge
    gelten, sonst sieht der Chat Rechte, die der Kontingentrechner nicht kennt.
    """
    from services import pass_entitlement_service

    role_ids = set(role_service.effective_user_role_ids(db, user))
    role_ids.update(
        pass_entitlement_service.effective_pass_role_ids_for_users(db, [user]).get(
            user.id, set()
        )
    )
    return sorted(role_ids)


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


def _hoechste_grenze(rollen_wert: int | None, plan_wert: int | None) -> int | None:
    """Rolle und Free-Stufe zusammengelegt: der hoechste Wert gilt.

    ``None`` heisst je Feld unterschiedlich: bei der Free-Stufe unbegrenzt,
    bei einer Rolle "nichts hinterlegt". Darum gewinnt ein unbegrenzter
    Planwert, und eine Rolle ohne Wert laesst den Planwert stehen. Eine Rolle
    ohne Kontingent verkauft so nie unbegrenzt.
    """
    if plan_wert is None:
        return None
    if rollen_wert is None:
        return int(plan_wert)
    return max(int(rollen_wert), int(plan_wert))


def _projekt_boden(rollen_wert: int, plan_wert: int) -> int:
    """Projektzahl: ``0`` heisst unbegrenzt und bleibt es."""
    if rollen_wert == 0:
        return 0
    return max(int(rollen_wert), int(plan_wert))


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


def _addon_project_count(db: Session, addon_role_ids: set[int]) -> int:
    """Projektzahl der Add-on-Rollen; ``0`` heisst unbegrenzt."""
    if not addon_role_ids:
        return 0
    rows = (
        db.query(RoleAiProjectQuota)
        .filter(RoleAiProjectQuota.role_id.in_(sorted(addon_role_ids)))
        .all()
    )
    if not rows:
        return 0
    values = [int(row.max_projects) for row in rows]
    return 0 if any(value == 0 for value in values) else max(values)


def normalize_model_access_list(raw: Any) -> list[dict[str, Any]]:
    """Bringt Rollen-, Stufen- und Altformat-Freigaben in eine Liste.

    Ein Eintrag ist ``{provider_id, allow_all, allowed_models}``. Das alte
    Stufenformat ``{provider_id: "*" | [modelle]}`` wird dabei mitgelesen.
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        if not raw.strip():
            return []
        try:
            parsed = json.loads(raw)
        except Exception:
            return []
        return normalize_model_access_list(parsed)
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    if isinstance(raw, dict):
        if "provider_id" in raw:
            raw = [raw]
        else:
            converted: list[dict[str, Any]] = []
            for raw_pid, raw_models in raw.items():
                if raw_models == "*" or raw_models == ["*"]:
                    converted.append(
                        {"provider_id": raw_pid, "allow_all": True, "allowed_models": []}
                    )
                elif isinstance(raw_models, list):
                    converted.append(
                        {
                            "provider_id": raw_pid,
                            "allow_all": False,
                            "allowed_models": raw_models,
                        }
                    )
            raw = converted
    if not isinstance(raw, list):
        return []

    result: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in raw:
        if hasattr(item, "model_dump"):
            item = item.model_dump()
        if not isinstance(item, dict):
            continue
        try:
            pid = int(item.get("provider_id"))
        except (TypeError, ValueError):
            continue
        if pid <= 0 or pid in seen:
            continue
        seen.add(pid)
        raw_models = item.get("allowed_models") or []
        models: list[str] = []
        if isinstance(raw_models, list):
            for model in raw_models:
                if isinstance(model, str) and model.strip():
                    clean = model.strip()
                    if clean not in models:
                        models.append(clean)
        result.append(
            {
                "provider_id": pid,
                "allow_all": bool(item.get("allow_all", False)),
                "allowed_models": models,
            }
        )
    return result


def _erlaubte_modelle_aus_freigaben(
    db: Session,
    entries: list[dict[str, Any]],
) -> dict[int, set[str]]:
    """Gemeinsame Provider-/Modellpruefung fuer Rollen und Pass-Stufen."""
    if not entries:
        return {}
    by_prov: dict[int, list[dict[str, Any]]] = {}
    for entry in entries:
        by_prov.setdefault(int(entry["provider_id"]), []).append(entry)

    result: dict[int, set[str]] = {}
    for prov_id, accesses in by_prov.items():
        provider = db.get(AiProvider, prov_id)
        if (
            provider is None
            or not provider.enabled
            or not ai_provider_service.fuer_chat(provider)
        ):
            continue
        prov_allow_all = bool(getattr(provider, "allow_all_models", False))
        prov_models = set(ai_provider_service.freigegebene_modelle(provider))

        if any(bool(access.get("allow_all")) for access in accesses):
            if prov_allow_all:
                result[prov_id] = set(prov_models) | {"*"}
            elif prov_models:
                result[prov_id] = set(prov_models)
            continue

        union_models: set[str] = set()
        for access in accesses:
            for model in access.get("allowed_models") or []:
                if isinstance(model, str) and model.strip():
                    union_models.add(model.strip())
        allowed = union_models if prov_allow_all else (union_models & prov_models)
        if allowed:
            result[prov_id] = allowed
    return result


def _plan_allowed_models(db: Session, plan) -> dict[int, set[str]] | None:
    """Erlaubte Modelle einer Pass-Stufe; ``None`` heisst unbeschraenkt."""
    if plan.ai_router_only or plan.ai_allow_all_models:
        return None
    entries = normalize_model_access_list(plan.ai_allowed_models_json)
    if not entries:
        return {}
    return _erlaubte_modelle_aus_freigaben(db, entries)


def _role_allowed_models(
    db: Session,
    role_ids: list[int],
    rows: list[RoleAiLimit],
) -> dict[int, set[str]] | None:
    """Erlaubte Modelle der Rollen; ``None`` heisst unbeschraenkt."""
    if not role_ids or not rows:
        return None
    if any(bool(row.allow_all_models) for row in rows):
        return None

    restricted = [row.role_id for row in rows if not row.allow_all_models]
    access_rows = (
        db.query(RoleAiModelAccess)
        .filter(RoleAiModelAccess.role_id.in_(restricted))
        .all()
    )
    if not access_rows:
        return {}

    entries: list[dict[str, Any]] = []
    for access in access_rows:
        parsed: Any = []
        if access.allowed_models_json:
            try:
                parsed = json.loads(access.allowed_models_json)
            except Exception:
                parsed = []
        models = parsed if isinstance(parsed, list) else []
        entries.append(
            {
                "provider_id": access.provider_id,
                "allow_all": bool(access.allow_all),
                "allowed_models": models,
            }
        )
    return _erlaubte_modelle_aus_freigaben(db, entries)


def _role_model_rights(
    db: Session, user: User
) -> tuple[bool, dict[int, set[str]] | None]:
    """Router-Zwang und Modellfreigabe aus den wirksamen Rollen.

    Traegt eine Rolle den Router-Zwang, gilt er fuer das Konto: der Zwang ist
    eine ausdrueckliche Beschraenkung und darf nicht von einer zweiten Rolle
    still aufgehoben werden. Mit Router-Zwang sind die Modell-Pools des Routers
    das Ziel; eine alte Einzelmodell-Auswahl in derselben Rolle sperrt ihn
    nicht.
    """
    role_ids = _effektive_rollen_ids(db, user)
    rows = _role_limits(db, role_ids)
    if not rows:
        return False, None
    router_only = any(bool(row.router_only) for row in rows)
    if router_only:
        return True, None
    return False, _role_allowed_models(db, role_ids, rows)


def resolve(db: Session, user: User | None) -> AiQuota:
    """Die gueltigen KI-Mengen dieses Kontos, mit Herkunft je Wert."""
    if user is None:
        return _unlimited(ORIGIN_NONE)
    if getattr(user, "is_owner", False):
        return _unlimited(ORIGIN_OWNER)

    from services import pass_entitlement_service

    plan = pass_entitlement_service.get_effective_pass_plan(db, user)
    # Ohne gebuchtes Abo ist der Default-Free-Plan nur der Boden: die Rolle
    # gibt das Kontingent (Zusage an den Kunden, Maik 15.12.2026).
    ohne_abo = plan is not None and pass_entitlement_service.is_default_fallback(
        db, user, plan
    )
    addon_rows = addon_quota_service.account_rows(db, user.id)
    addon_role_ids = set(addon_quota_service.role_ids(addon_rows))
    addon_tokens_day = sum(row.extra_ai_tokens_day for row in addon_rows)
    addon_tokens_month = sum(row.extra_ai_tokens_month for row in addon_rows)

    if plan is not None and not ohne_abo:
        origin = ORIGIN_PASS
        base = {name: getattr(plan, attr) for name, attr in _PLAN_FIELDS.items()}
        project_count = (
            0 if plan.ai_max_projects is None else max(0, int(plan.ai_max_projects))
        )
        soft_cap_downgrade = bool(plan.ai_soft_cap_downgrade)
        # Rollen sind bei aktivem Pass stumm; die gekaufte Rolle zaehlt hier.
        addon_limits = _role_limits(db, sorted(addon_role_ids))
        # Eine Add-on-Rolle mit Projektkontingent hebt den Deckel an. ``0``
        # heisst unbegrenzt und laesst den Deckel bewusst stehen.
        addon_projects = _addon_project_count(db, addon_role_ids)
        if addon_projects > 0:
            project_count = max(project_count, addon_projects)
    else:
        origin = ORIGIN_ROLES
        role_ids = _effektive_rollen_ids(db, user)
        role_rows = _role_limits(db, role_ids)
        base = {name: _role_max(role_rows, name) for name in _PLAN_FIELDS}
        project_count = _role_project_count(db, role_ids)
        soft_cap_downgrade = any(
            bool(row.soft_cap_downgrade) for row in role_rows
        )
        # Die Add-on-Rolle steckt schon in den Rollen; nicht zweimal zaehlen.
        addon_limits = []
        if ohne_abo and plan is not None:
            if role_rows:
                # Die Rolle gibt das Kontingent, der Free-Plan ist der Boden:
                # nie weniger als ohne Abo, aber nie eine Decke darueber.
                base = {
                    name: _hoechste_grenze(base[name], getattr(plan, attr))
                    for name, attr in _PLAN_FIELDS.items()
                }
                if plan.ai_max_projects is not None:
                    project_count = _projekt_boden(
                        project_count, int(plan.ai_max_projects)
                    )
            else:
                # Nichts in den Rollen hinterlegt: die Free-Stufe deckelt die
                # Mengen wie bisher. Die Modellrechte werden weiter unten
                # geregelt; fuer die Mengen ist die Free-Stufe ein Boden.
                origin = ORIGIN_PASS
                base = {
                    name: getattr(plan, attr) for name, attr in _PLAN_FIELDS.items()
                }
                project_count = (
                    0
                    if plan.ai_max_projects is None
                    else max(0, int(plan.ai_max_projects))
                )
                soft_cap_downgrade = bool(plan.ai_soft_cap_downgrade)

    # Modellrechte: Die Stufe entscheidet, wenn sie Modelle freigibt
    # (Router-Zwang, alle globalen Modelle oder eine eigene Auswahl). Gibt sie
    # nichts frei, gelten die Rollen (eigene und Stufenrollen). Die Mengen
    # bleiben davon unabhaengig: ohne gebuchtes Abo tritt die Rolle als
    # Kontingentgeber vor die Free-Stufe.
    plan_allowed_models = _plan_allowed_models(db, plan) if plan is not None else {}
    stage_has_model_rights = bool(
        plan is not None
        and (plan.ai_router_only or plan.ai_allow_all_models or plan_allowed_models)
    )
    if stage_has_model_rights:
        router_only = bool(plan.ai_router_only)
        allowed_models = plan_allowed_models
        allowed_models_origin = ORIGIN_PASS
        router_only_origin = ORIGIN_PASS
    else:
        role_router_only, role_allowed_models = _role_model_rights(db, user)
        router_only = role_router_only
        allowed_models = role_allowed_models
        if plan is not None:
            # Die Stufe gibt keine Modelle frei: die Rollen uebernehmen.
            router_only_origin = ORIGIN_ROLES if role_router_only else ORIGIN_PASS
            allowed_models_origin = (
                ORIGIN_ROLES
                if (role_router_only or role_allowed_models != {})
                else ORIGIN_PASS
            )
        else:
            router_only_origin = ORIGIN_ROLES
            allowed_models_origin = ORIGIN_ROLES

    bonus = {name: _addon_amount(addon_limits, name) for name in AMOUNT_FIELDS}
    # Getrennt verkauft, getrennt gebucht: kein stilles Umrechnen.
    bonus["daily_token_limit"] += addon_tokens_day
    bonus["monthly_token_limit"] += addon_tokens_month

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

    sources["max_reasoning_effort"] = (
        f"{origin}+{ORIGIN_ADDONS}"
        if reasoning_base is not None and addon_reasoning > int(reasoning_base)
        else origin
    )

    # Kontextgroesse ist ein Deckel wie die Denkstufe: der hoechste Wert gilt.
    context_base = base["max_context_tokens"]
    addon_context = max(
        (int(row.max_context_tokens or 0) for row in addon_limits), default=0
    )
    if context_base is None:
        # Nichts hinterlegt; die Huelle nimmt dann den Standard.
        max_context_tokens = None
        sources["max_context_tokens"] = origin
    else:
        max_context_tokens = max(int(context_base), addon_context)
        sources["max_context_tokens"] = (
            f"{origin}+{ORIGIN_ADDONS}"
            if addon_context > int(context_base)
            else origin
        )
    sources["project_count"] = origin
    sources["allowed_models"] = allowed_models_origin
    sources["router_only"] = router_only_origin

    return AiQuota(
        project_count=project_count,
        router_only=router_only,
        soft_cap_downgrade=soft_cap_downgrade,
        allowed_models=allowed_models,
        sources=sources,
        max_reasoning_effort=max_reasoning_effort,
        max_context_tokens=max_context_tokens,
        **values,
    )
