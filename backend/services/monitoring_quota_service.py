"""Zentrale Aufloesung der Monitoring-Kontingente (Phase 4.1).

Zwei Wege, ein Ergebnis:

* **Pass AN** (``passes_enabled``): Die Werte kommen aus den typisierten
  Monitoring-Spalten der wirksamen ``PassPlan``-Stufe. Aktive Shop-Add-ons der
  Kategorie ``monitoring`` setzen additiv ueber ``addon_quota_service`` auf
  (Server/Endpunkte kommen dazu); ``None`` bleibt unbegrenzt.
* **Pass AUS**: Die Rolle regelt das Kontingent ueber ``RoleMonitoringQuota``.
  Bei mehreren Rollen gewinnt die grosszuegigste Aufloesung: kuerzestes
  Intervall, hoechste Server-/Endpunktzahl, laengste Historie, und ein
  freigeschaltetes Boolean gilt, sobald es eine Rolle freigibt. Rollen ohne
  Zeile tragen nichts bei; hat keine Rolle eine Zeile, gilt keine Grenze.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from sqlalchemy.orm import Session

from models import PassPlan, RoleMonitoringQuota, User
from services import addon_quota_service, pass_entitlement_service, role_service
from services.panel_settings_service import passes_enabled


@dataclass(frozen=True)
class MonitoringQuota:
    """Effektive Monitoring-Grenzen eines Kontos."""

    monitoring_min_interval_seconds: int
    monitoring_max_servers: int | None
    monitoring_max_endpoints: int | None
    monitoring_custom_domain_enabled: bool
    monitoring_uptime_history_days: int
    monitoring_discord_alerts_enabled: bool

    def as_dict(self) -> dict[str, int | bool | None]:
        return asdict(self)


#: Keine Grenze: Owner, Pass AUS ohne konfigurierte Rolle oder Pass AN ohne
#: wirksame Stufe. Das kuerzeste moegliche Intervall ist eine Sekunde.
_UNBEGRENZT = MonitoringQuota(
    monitoring_min_interval_seconds=1,
    monitoring_max_servers=None,
    monitoring_max_endpoints=None,
    monitoring_custom_domain_enabled=True,
    monitoring_uptime_history_days=365,
    monitoring_discord_alerts_enabled=True,
)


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


def get_role_quota(db: Session, role_id: int) -> dict[str, int | bool | None]:
    """Gespeicherte Rollenwerte; ohne Zeile gilt keine Grenze (wie bei RoleResourceQuota)."""
    row = db.get(RoleMonitoringQuota, role_id)
    if row is None:
        return _UNBEGRENZT.as_dict()
    return MonitoringQuota(
        monitoring_min_interval_seconds=int(row.monitoring_min_interval_seconds),
        monitoring_max_servers=row.monitoring_max_servers,
        monitoring_max_endpoints=row.monitoring_max_endpoints,
        monitoring_custom_domain_enabled=bool(row.monitoring_custom_domain_enabled),
        monitoring_uptime_history_days=int(row.monitoring_uptime_history_days),
        monitoring_discord_alerts_enabled=bool(row.monitoring_discord_alerts_enabled),
    ).as_dict()


def upsert_role_quota(
    db: Session,
    role_id: int,
    *,
    monitoring_min_interval_seconds: int,
    monitoring_max_servers: int | None,
    monitoring_max_endpoints: int | None,
    monitoring_custom_domain_enabled: bool,
    monitoring_uptime_history_days: int,
    monitoring_discord_alerts_enabled: bool,
) -> RoleMonitoringQuota:
    row = db.get(RoleMonitoringQuota, role_id)
    if row is None:
        row = RoleMonitoringQuota(role_id=role_id)
        db.add(row)
    row.monitoring_min_interval_seconds = int(
        _clamp(monitoring_min_interval_seconds, 1, 86_400) or 300
    )
    row.monitoring_max_servers = _clamp(monitoring_max_servers, 0, 10_000)
    row.monitoring_max_endpoints = _clamp(monitoring_max_endpoints, 0, 10_000)
    row.monitoring_custom_domain_enabled = bool(monitoring_custom_domain_enabled)
    row.monitoring_uptime_history_days = int(
        _clamp(monitoring_uptime_history_days, 1, 3650) or 7
    )
    row.monitoring_discord_alerts_enabled = bool(monitoring_discord_alerts_enabled)
    db.flush()
    return row


def resolve_role_for_user(db: Session, user: User | None) -> MonitoringQuota:
    """Grosszuegigstes Monitoring-Kontingent der konfigurierten Rollen (Pass AUS)."""
    if user is None:
        return _UNBEGRENZT
    role_ids = role_service.effective_user_role_ids(db, user)
    if not role_ids:
        return _UNBEGRENZT
    rows = (
        db.query(RoleMonitoringQuota)
        .filter(RoleMonitoringQuota.role_id.in_(list(role_ids)))
        .all()
    )
    if not rows:
        return _UNBEGRENZT
    return MonitoringQuota(
        monitoring_min_interval_seconds=min(
            int(row.monitoring_min_interval_seconds) for row in rows
        ),
        monitoring_max_servers=_merge_optional_max(
            [row.monitoring_max_servers for row in rows]
        ),
        monitoring_max_endpoints=_merge_optional_max(
            [row.monitoring_max_endpoints for row in rows]
        ),
        monitoring_custom_domain_enabled=any(
            bool(row.monitoring_custom_domain_enabled) for row in rows
        ),
        monitoring_uptime_history_days=max(
            int(row.monitoring_uptime_history_days) for row in rows
        ),
        monitoring_discord_alerts_enabled=any(
            bool(row.monitoring_discord_alerts_enabled) for row in rows
        ),
    )


def _apply_addons(
    quota: MonitoringQuota,
    *,
    extra_servers: int = 0,
    extra_endpoints: int = 0,
) -> MonitoringQuota:
    """Addiert Konto-Add-on-Mengen auf ein Basis-Kontingent (``None`` bleibt unbegrenzt)."""
    return MonitoringQuota(
        monitoring_min_interval_seconds=int(quota.monitoring_min_interval_seconds),
        monitoring_max_servers=(
            None
            if quota.monitoring_max_servers is None
            else max(0, int(quota.monitoring_max_servers)) + max(0, int(extra_servers))
        ),
        monitoring_max_endpoints=(
            None
            if quota.monitoring_max_endpoints is None
            else max(0, int(quota.monitoring_max_endpoints)) + max(0, int(extra_endpoints))
        ),
        monitoring_custom_domain_enabled=bool(quota.monitoring_custom_domain_enabled),
        monitoring_uptime_history_days=int(quota.monitoring_uptime_history_days),
        monitoring_discord_alerts_enabled=bool(quota.monitoring_discord_alerts_enabled),
    )


def _plan_quota(
    plan: PassPlan,
    *,
    extra_servers: int = 0,
    extra_endpoints: int = 0,
) -> MonitoringQuota:
    """Werte einer Pass-Stufe plus additive Add-on-Mengen (``None`` bleibt unbegrenzt)."""
    base = MonitoringQuota(
        monitoring_min_interval_seconds=int(plan.monitoring_min_interval_seconds),
        monitoring_max_servers=(
            None if plan.monitoring_max_servers is None else max(0, int(plan.monitoring_max_servers))
        ),
        monitoring_max_endpoints=(
            None
            if plan.monitoring_max_endpoints is None
            else max(0, int(plan.monitoring_max_endpoints))
        ),
        monitoring_custom_domain_enabled=bool(plan.monitoring_custom_domain_enabled),
        monitoring_uptime_history_days=int(plan.monitoring_uptime_history_days),
        monitoring_discord_alerts_enabled=bool(plan.monitoring_discord_alerts_enabled),
    )
    return _apply_addons(
        base, extra_servers=extra_servers, extra_endpoints=extra_endpoints
    )


def resolve(db: Session, user: User | None) -> MonitoringQuota:
    """Effektives Monitoring-Kontingent eines Kontos (Pass AN vs. AUS + Add-ons)."""
    if user is None:
        return _UNBEGRENZT
    if getattr(user, "is_owner", False):
        return _UNBEGRENZT
    if not passes_enabled(db=db):
        base = resolve_role_for_user(db, user)
    else:
        plan = pass_entitlement_service.get_effective_pass_plan(db, user)
        if plan is None:
            return _UNBEGRENZT
        base = _plan_quota(plan)
    addon_rows = addon_quota_service.account_rows(db, user.id)
    extra_servers = sum(
        int(getattr(row, "extra_monitored_servers", 0) or 0) for row in addon_rows
    )
    extra_endpoints = sum(
        int(getattr(row, "extra_monitoring_endpoints", 0) or 0) for row in addon_rows
    )
    return _apply_addons(
        base, extra_servers=extra_servers, extra_endpoints=extra_endpoints
    )


def clamp_interval_seconds(
    quota: MonitoringQuota,
    requested_seconds: int | None,
    *,
    default_seconds: int = 300,
) -> int:
    """Deckelt ein Check-Intervall nach unten auf das Kontingent (kuerzestes erlaubtes Intervall)."""
    raw = default_seconds if requested_seconds is None else int(requested_seconds)
    raw = max(1, raw)
    return max(raw, max(1, int(quota.monitoring_min_interval_seconds)))


def effective_interval_seconds(
    db: Session,
    user: User | None,
    requested_seconds: int | None,
    *,
    default_seconds: int = 300,
) -> int:
    """Wirksames Check-Intervall eines Ziels (Pass-Stufe, Rollen-Fallback, Add-ons)."""
    quota = resolve(db, user)
    return clamp_interval_seconds(
        quota, requested_seconds, default_seconds=default_seconds
    )
