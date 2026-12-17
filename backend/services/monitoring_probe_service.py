"""Proben-Pipeline fuer Monitoring (Phase 4.2).

Nimmt strukturierte Proben aus zwei Quellen an und schreibt sie in dieselbe
Pipeline (``monitoring_probe_samples`` + letzter Stand auf
``monitoring_targets``):

* **Agent-Proben** kommen ueber die Guardian-Synchronisation
  (``ingest_agent_samples``) und sind ueber ``sample_uid`` idempotent.
* **Panel-Proben** (Betreiber-Pruefer, ``monitoring_operator_service``) laufen
  ueber ``record_probe_sample``.

Wartungsfenster werden beim Ablegen ausgewertet: eine Probe waehrend eines
aktiven Wartungsfensters traegt ``maintenance=True`` und zaehlt spaeter nicht
als Ausfall. Die Funktionen sind mandantensicher: Agent-Proben werden nur fuer
Ziele angenommen, die zum meldenden Server gehoeren.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import urllib.parse
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    MonitoringMaintenanceWindow,
    MonitoringProbeSample,
    MonitoringTarget,
    Server,
    User,
)
from services import monitoring_quota_service
from services.monitoring_maintenance_service import component_key_for_target_key
from services.panel_settings_service import monitoring_customer_enabled

logger = logging.getLogger(__name__)


#: Monitoring-Probettyp -> Guardian-Probettyp (Agent-Vertrag).
AGENT_PROBE_TYPE_MAP: dict[str, str] = {
    "http": "http-ping",
    "tcp": "tcp",
    "udp_mapping": "udp_port_mapping",
    "process": "process",
    "minecraft_status": "minecraft-status",
    "minecraft_query": "minecraft-query",
    "source_query": "source-query",
}

_NETWORK_TYPES = frozenset(
    {"tcp", "minecraft_status", "minecraft_query", "source_query"}
)
_TERMINAL_MAINTENANCE_STATUSES = frozenset({"ended", "cancelled"})

#: Erfolgreiche Proben ab dieser Latenz gelten als beeintraechtigt (degraded).
DEGRADED_LATENCY_MS = 1000.0


def is_degraded_latency(success: bool, latency_ms: float | None) -> bool:
    """Wertet einen langsamen, aber erfolgreichen Check als degradiert."""
    if not success or latency_ms is None:
        return False
    try:
        return float(latency_ms) >= DEGRADED_LATENCY_MS
    except (TypeError, ValueError):
        return False


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _parse_iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return _utc(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _utc(datetime.fromisoformat(value.strip().replace("Z", "+00:00")))
    except ValueError:
        return None


def _allowed_target_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Gleiche Politik wie der Guardian-Probe-Vertrag fuer konkrete Ziele."""
    return not (
        address.is_unspecified
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
    )


def _resolve_agent_host(host: str | None) -> str | None:
    """Loest einen Zielhost in eine konkrete, Guardian-zulaessige IP auf."""
    raw = (host or "").strip().strip("[]")
    if not raw:
        return None
    try:
        literal = ipaddress.ip_address(raw)
        return str(literal) if _allowed_target_ip(literal) else None
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(raw, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except OSError:
        return None
    for info in infos:
        candidate = str(info[4][0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if _allowed_target_ip(address):
            return str(address)
    return None


def _http_target_fields(target: MonitoringTarget) -> tuple[str | None, int | None, str]:
    """Zielhost, Port und Pfad fuer den Guardian-HTTP-Probe (nur http://)."""
    parsed = None
    if target.target_url:
        try:
            parsed = urllib.parse.urlparse(target.target_url.strip())
        except ValueError:
            return None, None, "/"
        if (parsed.scheme or "").lower() not in ("http", ""):
            # Der lokale Guardian-HTTP-Probe spricht bewusst nur HTTP.
            return None, None, "/"
    host = target.target_host or (parsed.hostname if parsed else None)
    port = target.target_port or (parsed.port if parsed else None) or 80
    path = "/"
    if parsed is not None:
        raw_path = parsed.path or "/"
        if parsed.query:
            raw_path = f"{raw_path}?{parsed.query}"
        if raw_path.startswith("/") and "://" not in raw_path and "#" not in raw_path:
            path = raw_path
    return _resolve_agent_host(host), int(port), path


def is_https_http_target(target: MonitoringTarget) -> bool:
    """Ob ein Kunden-Ziel ein HTTP-Ziel mit TLS (https://) ist."""
    if (target.probe_type or "").lower() != "http" or not target.target_url:
        return False
    try:
        parsed = urllib.parse.urlparse(target.target_url.strip())
    except ValueError:
        return False
    return (parsed.scheme or "").lower() == "https" and bool(parsed.hostname)


def _target_interval_seconds(
    db: Session, target: MonitoringTarget, *, default_seconds: int = 60
) -> int:
    owner = db.get(User, target.user_id) if target.user_id else None
    return monitoring_quota_service.effective_interval_seconds(
        db, owner, target.check_interval_seconds, default_seconds=default_seconds
    )


def build_agent_monitoring_checks(db: Session, server: Server) -> list[dict[str, Any]]:
    """Kompiliert die aktiven Kunden-Ziele eines Servers fuer den Agenten.

    Das Intervall ist durch das Monitoring-Kontingent des Zielinhabers gedeckelt
    (Pass-Stufe plus Add-ons bzw. Rollen-Fallback). HTTPS-Ziele werden nicht
    still auf HTTP umgebogen; sie werden panelseitig mit SSRF-Schutz geprueft
    (``run_panel_customer_https_checks``).
    """
    if server is None or getattr(server, "id", None) is None:
        return []
    if not monitoring_customer_enabled(db=db):
        return []
    targets = (
        db.query(MonitoringTarget)
        .filter(
            MonitoringTarget.scope == "customer",
            MonitoringTarget.server_id == server.id,
            MonitoringTarget.enabled.is_(True),
        )
        .order_by(MonitoringTarget.id.asc())
        .all()
    )
    checks: list[dict[str, Any]] = []
    for target in targets:
        probe_type = (target.probe_type or "").lower()
        if probe_type not in AGENT_PROBE_TYPE_MAP:
            continue
        if probe_type == "http" and is_https_http_target(target):
            continue
        interval = _target_interval_seconds(db, target)
        timeout = max(1.0, min(30.0, float(target.timeout_seconds or 10)))
        entry: dict[str, Any] = {
            "target_id": int(target.id),
            "probe_type": probe_type,
            "interval_seconds": float(min(interval, 86_400)),
            "timeout_seconds": timeout,
        }
        if probe_type == "process":
            checks.append(entry)
            continue
        if probe_type == "udp_mapping":
            if not target.target_port:
                continue
            entry["target_port"] = int(target.target_port)
            checks.append(entry)
            continue
        if probe_type == "http":
            host, port, path = _http_target_fields(target)
            if not host or not port:
                continue
            entry.update(
                target_host=host,
                target_port=int(port),
                path=path,
                expected_statuses=[200, 204],
            )
            checks.append(entry)
            continue
        if probe_type in _NETWORK_TYPES:
            host = _resolve_agent_host(target.target_host)
            if probe_type == "tcp" and not host and target.target_url:
                try:
                    parsed = urllib.parse.urlparse(target.target_url.strip())
                    host = _resolve_agent_host(parsed.hostname)
                except ValueError:
                    host = None
            if not host or not target.target_port:
                continue
            entry.update(target_host=host, target_port=int(target.target_port))
            checks.append(entry)
    return checks


def active_maintenance_window(
    db: Session,
    *,
    at: datetime | None = None,
    server_id: int | None = None,
    node_id: int | None = None,
    component_key: str | None = None,
) -> MonitoringMaintenanceWindow | None:
    """Aktives Wartungsfenster fuer Server, Node, Komponente oder das Panel."""
    point = _utc(at)
    query = db.query(MonitoringMaintenanceWindow).filter(
        MonitoringMaintenanceWindow.status.notin_(
            list(_TERMINAL_MAINTENANCE_STATUSES)
        ),
        MonitoringMaintenanceWindow.starts_at <= point,
        or_(
            MonitoringMaintenanceWindow.ends_at.is_(None),
            MonitoringMaintenanceWindow.ends_at > point,
        ),
    )
    scope_filters = [MonitoringMaintenanceWindow.scope == "panel"]
    if server_id is not None:
        scope_filters.append(
            (MonitoringMaintenanceWindow.scope == "server")
            & (MonitoringMaintenanceWindow.server_id == server_id)
        )
    if node_id is not None:
        scope_filters.append(
            (MonitoringMaintenanceWindow.scope == "node")
            & (MonitoringMaintenanceWindow.node_id == node_id)
        )
    if component_key:
        scope_filters.append(
            (MonitoringMaintenanceWindow.scope == "component")
            & (MonitoringMaintenanceWindow.component_key == component_key)
        )
    return query.filter(or_(*scope_filters)).order_by(MonitoringMaintenanceWindow.id.asc()).first()


def _component_key_for_target(target: MonitoringTarget) -> str | None:
    return component_key_for_target_key(target.target_key)


def _node_id_for_target(db: Session, target: MonitoringTarget) -> int | None:
    if target.node_id is not None:
        return target.node_id
    if target.server_id is not None:
        server = db.get(Server, target.server_id)
        if server is not None:
            return server.node_id
    return None


def target_matches_maintenance(
    db: Session, target: MonitoringTarget, at: datetime | None = None
) -> bool:
    """Ob ein aktives Wartungsfenster dieses Ziel zum Probenzeitpunkt abdeckt."""
    return (
        active_maintenance_window(
            db,
            at=at,
            server_id=target.server_id,
            node_id=_node_id_for_target(db, target),
            component_key=_component_key_for_target(target),
        )
        is not None
    )


def record_probe_sample(
    db: Session,
    target: MonitoringTarget,
    *,
    checked_at: datetime | None = None,
    success: bool,
    latency_ms: float | None = None,
    status_code: int | None = None,
    error_code: str | None = None,
    degraded: bool | None = None,
    source: str = "panel",
    maintenance: bool | None = None,
    sample_uid: str | None = None,
    update_target_status: bool = True,
    commit: bool = False,
    delivery_ids: list[int] | None = None,
) -> MonitoringProbeSample | None:
    """Legt eine Probe ab und aktualisiert den letzten Zielstand.

    Gibt ``None`` zurueck, wenn ``sample_uid`` bereits vorhanden ist
    (idempotenter erneuter Agent-Sync). Optional sammelt ``delivery_ids`` die
    IDs neuer Alarmzustellungen fuer einen gebuendelten Commit des Aufrufers.
    """
    point = _utc(checked_at)
    clean_latency: float | None = None
    if latency_ms is not None:
        try:
            clean_latency = max(0.0, round(float(latency_ms), 3))
        except (TypeError, ValueError):
            clean_latency = None
    clean_status: int | None = None
    if status_code is not None:
        try:
            value = int(status_code)
        except (TypeError, ValueError):
            value = 0
        if 100 <= value <= 599:
            clean_status = value
    clean_error = None
    if error_code:
        clean_error = str(error_code).strip()[:64] or None
    degraded_value = (
        is_degraded_latency(bool(success), clean_latency)
        if degraded is None
        else bool(success) and bool(degraded)
    )
    uid = (str(sample_uid).strip()[:64] or None) if sample_uid else None
    source_value = "agent" if str(source) == "agent" else "panel"

    if uid:
        existing = (
            db.query(MonitoringProbeSample.id)
            .filter(MonitoringProbeSample.sample_uid == uid)
            .first()
        )
        if existing is not None:
            return None

    in_maintenance = (
        bool(maintenance)
        if maintenance is not None
        else target_matches_maintenance(db, target, point)
    )
    sample = MonitoringProbeSample(
        target_id=target.id,
        checked_at=point,
        success=bool(success),
        latency_ms=clean_latency,
        status_code=clean_status,
        error_code=clean_error,
        maintenance=in_maintenance,
        source=source_value,
        sample_uid=uid,
    )
    try:
        with db.begin_nested():
            db.add(sample)
            db.flush()
    except IntegrityError:
        if uid:
            # Parallel eingetroffene identische Agent-Probe: idempotent verwerfen.
            return None
        raise

    is_latest = True
    if update_target_status:
        previous = target.last_checked_at
        if previous is not None:
            previous = _utc(previous)
        if previous is None or point >= previous:
            target.last_checked_at = point
            target.last_success = bool(success) if not in_maintenance else None
            target.last_status = (
                "maintenance"
                if in_maintenance
                else (
                    "degraded"
                    if success and degraded_value
                    else ("ok" if success else "failed")
                )
            )
            target.last_latency_ms = clean_latency
            target.last_error_code = (
                None if (success or in_maintenance) else clean_error
            )
        else:
            is_latest = False
    db.flush()
    pending_delivery_ids: list[int] = []
    if is_latest:
        try:
            from services import monitoring_alert_service

            # Eigener Savepoint: ein Fehler in der Alarmauswertung rollt nur
            # diesen zurueck und verwirft niemals die bereits geschriebene Probe.
            with db.begin_nested():
                evaluation = monitoring_alert_service.evaluate_probe_result(
                    db,
                    target,
                    success=bool(success),
                    checked_at=point,
                    degraded=degraded_value,
                    commit=False,
                )
            pending_delivery_ids.extend(evaluation.delivery_ids)
        except Exception as exc:  # noqa: BLE001 - Alarme duerfen Proben nicht blockieren
            logger.warning(
                "monitoring-probe: Alarmauswertung fehlgeschlagen (%s)",
                type(exc).__name__,
            )
    if delivery_ids is not None:
        delivery_ids.extend(pending_delivery_ids)
    if commit:
        db.commit()
        if pending_delivery_ids:
            from services import monitoring_alert_service

            monitoring_alert_service.schedule_deliveries(pending_delivery_ids)
    return sample


def run_panel_customer_https_checks(
    db: Session,
    *,
    now: datetime | None = None,
    force: bool = False,
    commit: bool = True,
) -> dict[str, int]:
    """Prueft faellige HTTPS-Kundenziele panelseitig mit SSRF-Schutz.

    Der Guardian kann nur HTTP zu einer gepinnten IP sprechen. HTTPS-Ziele
    bleiben deshalb beim Agent-Compiler aussen vor und werden hier ueber den
    gehaerteten HTTP-Abruf (DNS-Pinning, nur oeffentliche Adressen) geprueft.
    """
    if not monitoring_customer_enabled(db=db):
        return {"checked": 0, "inserted": 0, "skipped": 0}
    point = _utc(now)
    targets = (
        db.query(MonitoringTarget)
        .filter(
            MonitoringTarget.scope == "customer",
            MonitoringTarget.enabled.is_(True),
            MonitoringTarget.probe_type == "http",
        )
        .order_by(MonitoringTarget.id.asc())
        .all()
    )
    due = [target for target in targets if is_https_http_target(target)]
    if not due:
        return {"checked": 0, "inserted": 0, "skipped": 0}
    from services import monitoring_operator_service

    checked = 0
    inserted = 0
    skipped = 0
    pending_delivery_ids: list[int] = []
    for target in due:
        interval = _target_interval_seconds(db, target)
        last = target.last_checked_at
        if last is not None and not force:
            if (point - _utc(last)).total_seconds() < interval:
                skipped += 1
                continue
        timeout = max(1.0, min(30.0, float(target.timeout_seconds or 10)))
        outcome = monitoring_operator_service._http_probe(
            target.target_url.strip(), timeout=timeout
        )
        degraded = outcome.degraded or is_degraded_latency(
            outcome.success, outcome.latency_ms
        )
        checked += 1
        sample = record_probe_sample(
            db,
            target,
            checked_at=point,
            success=outcome.success,
            latency_ms=outcome.latency_ms,
            status_code=outcome.status_code,
            error_code=outcome.error_code,
            degraded=degraded,
            source="panel",
            maintenance=None,
            commit=False,
            delivery_ids=pending_delivery_ids,
        )
        if sample is not None:
            inserted += 1
    db.flush()
    if commit:
        db.commit()
        if pending_delivery_ids:
            from services import monitoring_alert_service

            monitoring_alert_service.schedule_deliveries(pending_delivery_ids)
    return {"checked": checked, "inserted": inserted, "skipped": skipped}


def ingest_agent_samples(
    db: Session,
    server: Server,
    samples: Any,
    *,
    commit: bool = False,
) -> dict[str, int]:
    """Schreibt strukturierte Agent-Proben mandantensicher in die Pipeline."""
    if isinstance(samples, dict):
        samples = samples.get("samples")
    if not isinstance(samples, list) or server is None or server.id is None:
        return {"inserted": 0, "skipped": 0, "rejected": 0}
    candidates: list[dict[str, Any]] = []
    for raw in samples[:500]:
        if not isinstance(raw, dict):
            continue
        target_id = raw.get("target_id")
        if not isinstance(target_id, int) or isinstance(target_id, bool) or target_id <= 0:
            continue
        checked_at = _parse_iso(raw.get("checked_at"))
        if checked_at is None:
            continue
        if not isinstance(raw.get("success"), bool):
            continue
        candidates.append({**raw, "target_id": target_id, "checked_at": checked_at})

    if not candidates:
        return {"inserted": 0, "skipped": 0, "rejected": 0}

    target_ids = {item["target_id"] for item in candidates}
    targets = (
        db.query(MonitoringTarget)
        .filter(
            MonitoringTarget.id.in_(list(target_ids)),
            MonitoringTarget.server_id == server.id,
            MonitoringTarget.scope == "customer",
        )
        .all()
    )
    by_id = {target.id: target for target in targets}

    inserted = 0
    skipped = 0
    rejected = 0
    pending_delivery_ids: list[int] = []
    for item in candidates:
        target = by_id.get(item["target_id"])
        if target is None:
            # Fremdes oder geloeschtes Ziel: niemals in die falsche Mandante schreiben.
            rejected += 1
            continue
        sample = record_probe_sample(
            db,
            target,
            checked_at=item["checked_at"],
            success=item["success"],
            latency_ms=item.get("latency_ms"),
            status_code=item.get("status_code"),
            error_code=item.get("error_code"),
            source="agent",
            maintenance=None,
            sample_uid=item.get("sample_uid"),
            commit=False,
            delivery_ids=pending_delivery_ids,
        )
        if sample is None:
            skipped += 1
        else:
            inserted += 1
    db.flush()
    if commit:
        db.commit()
        if pending_delivery_ids:
            from services import monitoring_alert_service

            monitoring_alert_service.schedule_deliveries(pending_delivery_ids)
    return {"inserted": inserted, "skipped": skipped, "rejected": rejected}
