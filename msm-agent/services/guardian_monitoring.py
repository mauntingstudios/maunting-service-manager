"""Monitoring-Proben auf dem Agenten (Phase 4.2).

Fuehrt die in ``DesiredState.monitoring_checks`` uebergebenen Ziele mit ihrem
eigenen Intervall ueber die bestehenden Guardian-Probes aus, misst die Latenz
in Millisekunden und legt strukturierte Proben in ``monitoring-samples.json``
ab, bis das Panel sie ueber ``GET /containers/{name}/monitoring-samples``
abholt.

Die Proben sind bewusst vom Guardian-Zustandsautomaten entkoppelt: Fehler
oder langsame Ziele duerfen weder Heilung noch Vorfaelle noch den
Reconciliation-Takt ausbremsen.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from services.guardian_contract import MonitoringProbeConfig, ProbeConfig
from services.guardian_probes import execute_probe

logger = logging.getLogger("msm-agent.guardian.monitoring")

MONITORING_SAMPLE_FILE = "monitoring-samples.json"
MAX_PENDING_SAMPLES = 500

_PROBE_TYPE_MAP: dict[str, str] = {
    "http": "http-ping",
    "tcp": "tcp",
    "udp_mapping": "udp_port_mapping",
    "process": "process",
    "minecraft_status": "minecraft-status",
    "minecraft_query": "minecraft-query",
    "source_query": "source-query",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _utcnow()).isoformat().replace("+00:00", "Z")


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def build_probe_config(check: MonitoringProbeConfig) -> ProbeConfig:
    """Uebersetzt ein Monitoring-Ziel in den bestehenden Guardian-Probe-Vertrag."""
    probe_type = _PROBE_TYPE_MAP[check.probe_type]
    payload: dict[str, Any] = {
        "check_id": f"monitoring-{check.target_id}",
        "type": probe_type,
        "interval_seconds": min(max(1.0, float(check.interval_seconds)), 3600.0),
        "timeout_seconds": min(max(0.1, float(check.timeout_seconds)), 30.0),
        "failure_threshold": 1,
        "success_threshold": 1,
    }
    if check.probe_type == "process":
        pass
    elif check.probe_type == "udp_mapping":
        payload["target_port"] = check.target_port
    elif check.probe_type == "http":
        payload.update(
            target_host=check.target_host,
            target_port=check.target_port,
            path=check.path,
            expected_statuses=check.expected_statuses,
        )
    else:
        payload.update(target_host=check.target_host, target_port=check.target_port)
    return ProbeConfig.model_validate(payload)


async def run_due_monitoring_checks(
    desired: Any,
    runtime: dict[str, Any],
    container_name: str,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Fuehrt faellige Monitoring-Proben aus und gibt neue strukturierte Proben zurueck."""
    checks = list(getattr(desired, "monitoring_checks", None) or [])
    if not checks:
        return []
    point = now or _utcnow()
    states = runtime.setdefault("monitoring_states", {})
    samples: list[dict[str, Any]] = []
    for check in checks:
        state_key = str(check.target_id)
        state = states.setdefault(state_key, {"next_run_at": None})
        next_run = _parse_time(state.get("next_run_at"))
        if next_run is not None and next_run > point:
            continue
        started = time.perf_counter()
        duration_ms = 0.0
        evidence: dict[str, Any] = {}
        try:
            config = build_probe_config(check)
            result = await execute_probe(config, container_name)
            healthy = bool(result.healthy)
            code = str(result.code)[:64]
            duration_ms = float(result.duration_ms)
            evidence = result.evidence if isinstance(result.evidence, dict) else {}
        except Exception as exc:  # Monitoring darf Guardian nie stoppen
            logger.warning(
                "Monitoring probe failed target_id=%s type=%s error=%s",
                check.target_id,
                check.probe_type,
                type(exc).__name__,
            )
            healthy = False
            code = "probe_execution_error"
        elapsed_ms = max(
            0.0, round((time.perf_counter() - started) * 1000.0, 3)
        )
        latency_ms = max(elapsed_ms, duration_ms)
        status_code = evidence.get("status")
        if not isinstance(status_code, int) or isinstance(status_code, bool):
            status_code = None
        sample = {
            "sample_uid": str(uuid.uuid4()),
            "target_id": int(check.target_id),
            "checked_at": _iso(point),
            "success": healthy,
            "latency_ms": round(latency_ms, 3),
            "status_code": status_code,
            "error_code": None if healthy else code,
        }
        samples.append(sample)
        state.update(
            {
                "last_run_at": _iso(point),
                "next_run_at": _iso(
                    point + timedelta(seconds=float(check.interval_seconds))
                ),
                "last_code": code,
                "last_success": healthy,
                "last_latency_ms": sample["latency_ms"],
            }
        )
    return samples


def append_pending_samples(
    store: Any, server_id: int, samples: list[dict[str, Any]]
) -> int:
    """Haengt neue Proben an den begrenzten Puffer an (Deduplizierung per sample_uid)."""
    if not samples:
        return 0
    try:
        raw = store.read_json(server_id, MONITORING_SAMPLE_FILE)
    except Exception:
        raw = None
    existing: list[dict[str, Any]] = []
    if isinstance(raw, dict) and isinstance(raw.get("samples"), list):
        existing = [row for row in raw["samples"] if isinstance(row, dict)]
    known_uids = {str(row.get("sample_uid")) for row in existing if row.get("sample_uid")}
    added = 0
    for sample in samples:
        uid = str(sample.get("sample_uid") or "")
        if uid and uid in known_uids:
            continue
        existing.append(sample)
        if uid:
            known_uids.add(uid)
        added += 1
    combined = existing[-MAX_PENDING_SAMPLES:]
    store.write_json(
        server_id,
        MONITORING_SAMPLE_FILE,
        {"schema_version": 1, "samples": combined},
    )
    return added


def pending_monitoring_samples(server_id: int) -> list[dict[str, Any]]:
    from services.guardian_service import get_state_store

    raw = get_state_store().read_json(server_id, MONITORING_SAMPLE_FILE)
    if not isinstance(raw, dict):
        return []
    rows = raw.get("samples")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]
