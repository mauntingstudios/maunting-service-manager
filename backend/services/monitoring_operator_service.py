"""Panelseitiger Betreiber-Pruefer (Phase 4.2).

Wertet die vorhandenen Pruefungen aus ``health_service.py`` und
``node_service.py`` einheitlich aus und speist dieselbe Proben-Pipeline wie die
Agent-Proben. Automatisch verwaltete Ziele tragen einen stabilen ``target_key``
(z. B. ``core:database``, ``node:3:heartbeat``, ``module:search``); frei
anlegbare HTTP/HTTPS- und TCP-Pruefpunkte des Betreibers bleiben ohne
``target_key`` und laufen mit SSRF-Schutz ueber ``_get_mit_ssrf_pinning``.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from config import settings
from models import MonitoringTarget, Node
from services import health_service, livekit_service, monitoring_alert_service, monitoring_probe_service
from services.panel_settings_service import (
    PanelSettingsService,
    docs_enabled,
    monitoring_operator_enabled,
)

CORE_INTERVAL_SECONDS = 60
DEFAULT_TIMEOUT_SECONDS = 5

_CORE_KEYS = (
    "core:panel_api",
    "core:database",
    "core:dis_sidecar",
    "core:disk",
)
_OPTIONAL_CORE_KEYS = ("core:redis", "core:worker")
_MODULE_KEYS = (
    "module:search",
    "module:docs_collab",
    "module:calls_livekit",
    "module:shop",
)

_CORE_NAMES = {
    "core:panel_api": "Panel-API/Web-UI",
    "core:database": "PostgreSQL",
    "core:dis_sidecar": "DIS-Sidecar",
    "core:disk": "Festplattenreserve",
    "core:redis": "Redis",
    "core:worker": "msm-worker",
    "module:search": "Maunting Search (SearXNG)",
    "module:docs_collab": "Dokumente-Collab (Hocuspocus)",
    "module:calls_livekit": "Anrufe (LiveKit)",
    "module:shop": "Shop",
}


@dataclass(frozen=True)
class CheckOutcome:
    success: bool
    latency_ms: float
    status_code: int | None = None
    error_code: str | None = None
    degraded: bool = False


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _ms_since(started: float) -> float:
    return max(0.0, round((time.perf_counter() - started) * 1000.0, 3))


def _run_async(coro):
    return asyncio.run(coro)


def _http_probe(url: str, *, timeout: float) -> CheckOutcome:
    """SSRF-geschuetzter HTTP/HTTPS-Abruf ueber das bestehende Pinning-Muster."""
    from services.ai_web_search_service import (
        _get_mit_ssrf_pinning,
        _resolve_safe_public_target,
    )

    started = time.perf_counter()
    target = _resolve_safe_public_target(url)
    if target is None:
        return CheckOutcome(False, _ms_since(started), None, "invalid_or_private_url")
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
            response = _get_mit_ssrf_pinning(
                client, url, headers={"User-Agent": "MSM-Monitoring/1.0"}
            )
        code = int(response.status_code)
        healthy = 200 <= code < 400
        return CheckOutcome(
            healthy,
            _ms_since(started),
            code,
            None if healthy else f"http_status_{code}",
        )
    except Exception:
        return CheckOutcome(False, _ms_since(started), None, "http_request_failed")


def _tcp_probe_public(host: str, port: int, *, timeout: float) -> CheckOutcome:
    """TCP-Verbindungstest mit oeffentlicher IP-Pruefung (SSRF-Schutz)."""
    from services.ai_web_search_service import _ip_ist_oeffentlich

    started = time.perf_counter()
    raw_host = (host or "").strip().strip("[]")
    if not raw_host or not (1 <= int(port) <= 65535):
        return CheckOutcome(False, _ms_since(started), None, "invalid_target")
    addresses: list[str] = []
    try:
        literal = ipaddress.ip_address(raw_host)
        addresses = [str(literal)]
    except ValueError:
        try:
            for info in socket.getaddrinfo(raw_host, int(port), socket.AF_UNSPEC, socket.SOCK_STREAM):
                candidate = str(info[4][0]).split("%", 1)[0]
                if candidate not in addresses:
                    addresses.append(candidate)
        except OSError:
            return CheckOutcome(False, _ms_since(started), None, "tcp_resolve_failed")
    if not addresses:
        return CheckOutcome(False, _ms_since(started), None, "tcp_resolve_failed")
    pinned: str | None = None
    for candidate in addresses:
        try:
            if _ip_ist_oeffentlich(ipaddress.ip_address(candidate)):
                pinned = candidate
                break
        except ValueError:
            continue
    if pinned is None:
        return CheckOutcome(False, _ms_since(started), None, "invalid_or_private_url")
    try:
        with socket.create_connection((pinned, int(port)), timeout=timeout):
            return CheckOutcome(True, _ms_since(started), None, None)
    except OSError:
        return CheckOutcome(False, _ms_since(started), None, "tcp_connect_failed")


def _internal_http_probe(url: str, *, timeout: float, headers: dict[str, str] | None = None) -> CheckOutcome:
    """Einfacher HTTP-Check fuer fest konfigurierte interne Sidecars."""
    started = time.perf_counter()
    try:
        response = httpx.get(
            url,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            headers=headers or {},
        )
        code = int(response.status_code)
        healthy = 200 <= code < 400
        return CheckOutcome(
            healthy,
            _ms_since(started),
            code,
            None if healthy else f"http_status_{code}",
        )
    except Exception:
        return CheckOutcome(False, _ms_since(started), None, "http_request_failed")


def _internal_tcp_probe(url: str, *, timeout: float) -> CheckOutcome:
    started = time.perf_counter()
    try:
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname
        if not host:
            return CheckOutcome(False, _ms_since(started), None, "invalid_target")
        port = parsed.port or (443 if (parsed.scheme or "").startswith(("https", "wss")) else 7880)
        with socket.create_connection((host, int(port)), timeout=timeout):
            return CheckOutcome(True, _ms_since(started), None, None)
    except (OSError, ValueError):
        return CheckOutcome(False, _ms_since(started), None, "tcp_connect_failed")


def _ok_from_tuple(success: bool, detail: Any, started: float) -> CheckOutcome:
    code: int | None = None
    error: str | None = None
    if isinstance(detail, int):
        code = detail if 100 <= detail <= 599 else None
    elif isinstance(detail, str):
        if detail == "ok":
            error = None
        else:
            error = detail[:64]
    else:
        error = None if success else "check_failed"
    if success:
        code = code or 200
    return CheckOutcome(bool(success), _ms_since(started), code, error)


def _core_check(key: str) -> CheckOutcome:
    started = time.perf_counter()
    if key == "core:panel_api":
        status, body = _run_async(health_service.pruefe_gesundheit(deep=False))
        healthy = status == 200
        return CheckOutcome(healthy, _ms_since(started), status, None if healthy else "degraded")
    if key == "core:database":
        ok, message = _run_async(health_service._pruefe_datenbank(timeout=2.0))
        return _ok_from_tuple(ok, message, started)
    if key == "core:dis_sidecar":
        ok, message = _run_async(health_service._pruefe_dis_sidecar(timeout=2.0))
        return _ok_from_tuple(ok, message, started)
    if key == "core:disk":
        ok, info = health_service._pruefe_festplatte()
        return CheckOutcome(
            bool(ok),
            _ms_since(started),
            200 if ok else 507,
            None if ok else str(info.get("status") or "disk_low")[:64],
        )
    if key == "core:redis":
        ok, message = _run_async(health_service._pruefe_redis())
        if message == "disabled":
            return CheckOutcome(True, _ms_since(started), 200, "disabled")
        return _ok_from_tuple(ok, message, started)
    if key == "core:worker":
        ok, message = _run_async(health_service._pruefe_worker())
        if message == "local":
            return CheckOutcome(True, _ms_since(started), 200, "local")
        return _ok_from_tuple(ok, message, started)
    return CheckOutcome(False, _ms_since(started), None, "unsupported_target")


def _redis_active() -> bool:
    try:
        from services import redis_backplane

        return bool(redis_backplane.is_redis_enabled())
    except Exception:
        return False


def _worker_active() -> bool:
    mode = (getattr(settings, "worker_mode", "all") or "all").strip().lower()
    return mode == "api" and _redis_active()


def _module_active(db: Session, key: str) -> bool:
    if key == "module:search":
        try:
            from services import ai_web_search_service

            return bool(
                ai_web_search_service.ai_web_search_enabled()
                and ai_web_search_service.searxng_url()
            )
        except Exception:
            return False
    if key == "module:docs_collab":
        return bool(docs_enabled(db=db) and (settings.docs_sidecar_url or "").strip())
    if key == "module:calls_livekit":
        try:
            return bool(livekit_service.konfiguration(db).konfiguriert)
        except Exception:
            return False
    if key == "module:shop":
        return PanelSettingsService.get("shop_enabled", "false", db=db).strip().lower() == "true"
    return False


def _module_check(db: Session, key: str) -> CheckOutcome:
    started = time.perf_counter()
    timeout = float(DEFAULT_TIMEOUT_SECONDS)
    if key == "module:search":
        from services import ai_web_search_service

        base = (ai_web_search_service.searxng_url() or "").strip().rstrip("/")
        if not base:
            return CheckOutcome(False, _ms_since(started), None, "not_configured")
        return _internal_http_probe(f"{base}/", timeout=timeout)
    if key == "module:docs_collab":
        base = (settings.docs_sidecar_url or "").strip().rstrip("/")
        headers: dict[str, str] = {}
        if settings.docs_sidecar_token:
            headers["Authorization"] = f"Bearer {settings.docs_sidecar_token}"
        return _internal_http_probe(
            f"{base}/internal/docs/health", timeout=timeout, headers=headers
        )
    if key == "module:calls_livekit":
        try:
            config = livekit_service.konfiguration(db)
        except Exception:
            return CheckOutcome(False, _ms_since(started), None, "not_configured")
        if not config.konfiguriert:
            return CheckOutcome(False, _ms_since(started), None, "not_configured")
        return _internal_tcp_probe(config.api_url, timeout=timeout)
    if key == "module:shop":
        try:
            from services import shop_catalog_service, shop_lifecycle_settings_service

            # Echte Shop-Pfade statt nur Datenbank-Ping: Katalog und oeffentliche
            # Richtlinien laufen im selben Prozess wie das Panel.
            shop_lifecycle_settings_service.public_policy(db=db)
            shop_catalog_service.list_plans(db, active_only=True)
            return CheckOutcome(True, _ms_since(started), 200, None)
        except Exception:
            return CheckOutcome(False, _ms_since(started), None, "shop_unavailable")
    return CheckOutcome(False, _ms_since(started), None, "unsupported_target")


def _node_check(db: Session, target: MonitoringTarget) -> CheckOutcome:
    started = time.perf_counter()
    key = target.target_key or ""
    parts = key.split(":")
    if len(parts) < 3 or parts[0] != "node":
        return CheckOutcome(False, _ms_since(started), None, "unsupported_target")
    try:
        node_id = int(parts[1])
    except ValueError:
        return CheckOutcome(False, _ms_since(started), None, "unsupported_target")
    node = db.get(Node, node_id)
    if node is None:
        return CheckOutcome(False, _ms_since(started), None, "node_missing")
    kind = ":".join(parts[2:])
    if kind == "heartbeat":
        if (node.status or "").lower() != "online" or node.last_heartbeat is None:
            return CheckOutcome(False, _ms_since(started), None, "heartbeat_missing")
        last = node.last_heartbeat
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        try:
            grace = max(5.0, float(getattr(settings, "node_heartbeat_grace_period_seconds", 60.0)))
        except Exception:
            grace = 60.0
        age = (_utc() - last.astimezone(timezone.utc)).total_seconds()
        if age > grace * 3:
            return CheckOutcome(False, _ms_since(started), None, "heartbeat_stale")
        return CheckOutcome(True, _ms_since(started), 200, None)
    if kind == "docker":
        if node.docker_connected is True:
            return CheckOutcome(True, _ms_since(started), 200, None)
        if node.docker_connected is None:
            return CheckOutcome(False, _ms_since(started), None, "docker_unknown")
        return CheckOutcome(False, _ms_since(started), None, "docker_disconnected")
    if kind == "reachability":
        url = (node.public_ping_url or target.target_url or "").strip()
        if not url:
            return CheckOutcome(False, _ms_since(started), None, "not_configured")
        return _http_probe(url, timeout=float(target.timeout_seconds or DEFAULT_TIMEOUT_SECONDS))
    return CheckOutcome(False, _ms_since(started), None, "unsupported_target")


def evaluate_operator_target(db: Session, target: MonitoringTarget) -> CheckOutcome:
    """Fuehrt einen einzelnen Betreiber-Pruefpunkt aus."""
    started = time.perf_counter()
    probe_type = (target.probe_type or "").lower()
    if probe_type == "health_check":
        outcome = _core_check(target.target_key or "")
    elif probe_type == "module_check":
        outcome = _module_check(db, target.target_key or "")
    elif probe_type == "node_check":
        outcome = _node_check(db, target)
    elif probe_type == "http":
        url = (target.target_url or "").strip()
        if not url:
            outcome = CheckOutcome(False, _ms_since(started), None, "not_configured")
        else:
            outcome = _http_probe(url, timeout=float(target.timeout_seconds or DEFAULT_TIMEOUT_SECONDS))
    elif probe_type == "tcp":
        host = (target.target_host or "").strip()
        port = target.target_port or 0
        if not host or not port:
            outcome = CheckOutcome(False, _ms_since(started), None, "not_configured")
        else:
            outcome = _tcp_probe_public(
                host, int(port), timeout=float(target.timeout_seconds or DEFAULT_TIMEOUT_SECONDS)
            )
    else:
        outcome = CheckOutcome(False, _ms_since(started), None, "unsupported_probe")
    if not outcome.degraded and monitoring_probe_service.is_degraded_latency(
        outcome.success, outcome.latency_ms
    ):
        outcome = CheckOutcome(
            outcome.success,
            outcome.latency_ms,
            outcome.status_code,
            outcome.error_code,
            True,
        )
    return outcome


def _managed_definitions(db: Session) -> list[dict[str, Any]]:
    """Alle automatisch verwalteten Betreiber-Pruefpunkte im aktuellen Zustand."""
    definitions: list[dict[str, Any]] = []

    def add(key: str, probe_type: str, *, enabled: bool = True, **extra: Any) -> None:
        definitions.append(
            {
                "target_key": key,
                "name": _CORE_NAMES.get(key, key),
                "probe_type": probe_type,
                "enabled": bool(enabled),
                "check_interval_seconds": CORE_INTERVAL_SECONDS,
                "timeout_seconds": DEFAULT_TIMEOUT_SECONDS,
                **extra,
            }
        )

    for key in _CORE_KEYS:
        add(key, "health_check")
    add("core:redis", "health_check", enabled=_redis_active())
    add("core:worker", "health_check", enabled=_worker_active())
    for key in _MODULE_KEYS:
        add(key, "module_check", enabled=_module_active(db, key))

    nodes = db.query(Node).order_by(Node.id.asc()).all()
    for node in nodes:
        prefix = f"node:{node.id}"
        add(
            f"{prefix}:heartbeat",
            "node_check",
            name=f"Node {node.name}: Agent-Heartbeat",
            node_id=node.id,
        )
        add(
            f"{prefix}:docker",
            "node_check",
            name=f"Node {node.name}: Docker",
            node_id=node.id,
        )
        ping_url = (node.public_ping_url or "").strip()
        if ping_url:
            add(
                f"{prefix}:reachability",
                "node_check",
                name=f"Node {node.name}: Erreichbarkeit",
                node_id=node.id,
                target_url=ping_url,
            )
    return definitions


def sync_operator_targets(db: Session, *, commit: bool = True) -> list[MonitoringTarget]:
    """Legt verwaltete Betreiber-Ziele idempotent an und schaltet inaktive ab."""
    from services import status_page_service

    definitions = _managed_definitions(db)
    operator_page = status_page_service.ensure_operator_page(db)
    wanted_keys = {item["target_key"] for item in definitions if item.get("enabled")}
    all_managed_keys = {item["target_key"] for item in definitions}
    existing = (
        db.query(MonitoringTarget)
        .filter(MonitoringTarget.scope == "operator")
        .all()
    )
    by_key = {t.target_key: t for t in existing if t.target_key}

    for item in definitions:
        key = item["target_key"]
        target = by_key.get(key)
        if target is None:
            target = MonitoringTarget(
                scope="operator",
                probe_type=item["probe_type"],
                name=item["name"],
                target_key=key,
                check_interval_seconds=item["check_interval_seconds"],
                timeout_seconds=int(item["timeout_seconds"]),
                enabled=bool(item["enabled"]),
                public_visible=True,
                status_page_id=operator_page.id,
                target_url=item.get("target_url"),
                target_host=item.get("target_host"),
                target_port=item.get("target_port"),
                node_id=item.get("node_id"),
            )
            db.add(target)
            by_key[key] = target
            continue
        target.probe_type = item["probe_type"]
        target.name = item["name"]
        target.enabled = bool(item["enabled"])
        target.public_visible = True
        target.status_page_id = operator_page.id
        target.target_url = item.get("target_url")
        target.node_id = item.get("node_id")
        if target.check_interval_seconds is None:
            target.check_interval_seconds = item["check_interval_seconds"]
        if not target.timeout_seconds:
            target.timeout_seconds = int(item["timeout_seconds"])

    for target in existing:
        key = target.target_key
        if not key:
            continue  # frei anlegbarer Betreiber-Endpunkt
        if key in all_managed_keys and key not in wanted_keys:
            target.enabled = False
        elif key not in all_managed_keys:
            # Verwaistes Ziel (z. B. geloeschter Node) abschalten, Historie bleibt.
            if key.startswith(("core:", "module:", "node:")):
                target.enabled = False

    db.flush()
    if commit:
        db.commit()
    return (
        db.query(MonitoringTarget)
        .filter(MonitoringTarget.scope == "operator")
        .order_by(MonitoringTarget.id.asc())
        .all()
    )


def run_operator_checks(
    db: Session,
    *,
    now: datetime | None = None,
    force: bool = False,
    commit: bool = True,
) -> dict[str, int]:
    """Prueft faellige Betreiber-Ziele und legt Proben in die gemeinsame Pipeline."""
    if not monitoring_operator_enabled(db=db):
        return {"checked": 0, "inserted": 0, "skipped": 0}
    point = _utc(now)
    targets = sync_operator_targets(db, commit=False)
    checked = 0
    inserted = 0
    skipped = 0
    pending_delivery_ids: list[int] = []
    for target in targets:
        if not target.enabled:
            continue
        interval = int(target.check_interval_seconds or CORE_INTERVAL_SECONDS)
        last = target.last_checked_at
        if last is not None:
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if not force and (point - last.astimezone(timezone.utc)).total_seconds() < interval:
                skipped += 1
                continue
        outcome = evaluate_operator_target(db, target)
        checked += 1
        sample = monitoring_probe_service.record_probe_sample(
            db,
            target,
            checked_at=point,
            success=outcome.success,
            latency_ms=outcome.latency_ms,
            status_code=outcome.status_code,
            error_code=outcome.error_code,
            degraded=outcome.degraded,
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
            monitoring_alert_service.schedule_deliveries(pending_delivery_ids)
    return {"checked": checked, "inserted": inserted, "skipped": skipped}
