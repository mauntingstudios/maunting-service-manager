"""Fokussierte Tests fuer den Guardian-Zustand ``maintenance`` (Phase 4.3).

Prueft: kein 4-Stunden-Deckel, kein Auto-Restart, kein Incident, sauberes
Stoppen bei desired_power_state=stopped, Aufloesen eines bestehenden Incidents
und Verlassen des Wartungszustands.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config import settings
from services import guardian_service
from services.guardian_contract import GuardianConfig, canonical_payload_hash
from services.guardian_incident_store import GuardianIncidentStore
from services.guardian_state_store import GuardianStateStore


def _payload(
    *,
    server_id: int = 42,
    generation: int = 1,
    desired_power_state: str = "running",
    maintenance: dict | None = None,
) -> dict:
    value = {
        "schema_version": 1,
        "server_id": server_id,
        "generation": generation,
        "desired_power_state": desired_power_state,
        "guardian_enabled": True,
        "recovery_suspension": None,
        "maintenance": maintenance,
        "quarantine_control": None,
        "guardian": {
            "health_checks": [
                {
                    "check_id": "process",
                    "type": "process",
                    "interval_seconds": 1,
                    "timeout_seconds": 1,
                    "failure_threshold": 1,
                    "success_threshold": 1,
                    "required_for_startup": True,
                    "required_for_verification": True,
                }
            ],
            "startup": {
                "grace_period_seconds": 0,
                "timeout_seconds": 5,
                "success_patterns": [],
                "failure_patterns": [],
            },
            "verification": {
                "minimum_healthy_duration_seconds": 0,
                "required_consecutive_successes": 1,
                "verification_timeout_seconds": 5,
            },
            "logs": {"sources": [], "redact": [], "max_tail_bytes": 4096},
            "diagnostics": {"parsers": ["linux-oom"]},
            "recovery": {
                "policies": [{"match": "process_not_running", "action": "restart"}],
                "safe_lock_files": [],
                "max_attempts": 1,
                "attempt_window_seconds": 1800,
                "cooldown_seconds": 1,
            },
            "backups": {"before_risky_action": True, "protected_paths": []},
        },
    }
    value["payload_hash"] = canonical_payload_hash(value)
    return value


@pytest.fixture()
def guardian_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    server_root = tmp_path / "servers"
    (server_root / "42").mkdir(parents=True, exist_ok=True)
    guardian_root = tmp_path / "guardian"
    guardian_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "servers_dir", str(server_root))
    monkeypatch.setattr(settings, "guardian_state_dir", str(guardian_root))
    guardian_service.reset_guardian_service_for_tests()
    yield guardian_root
    guardian_service.reset_guardian_service_for_tests()


def _state(running: bool, status: str | None = None) -> dict:
    resolved_status = status or ("running" if running else "exited")
    return {
        "status": resolved_status,
        "running": running,
        "oom_killed": False,
        "started_at": "2026-12-17T00:00:00Z",
        "port_bindings": {},
    }


def test_maintenance_without_4h_cap_stops_and_creates_no_incident(
    guardian_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container = {"running": True}
    stops: list[str] = []
    monkeypatch.setattr(
        guardian_service.docker_service,
        "inspect_container_state",
        lambda _name: _state(container["running"]),
    )

    def _stop(name, **_kwargs):
        stops.append(name)
        container["running"] = False
        return {"ok": True}

    monkeypatch.setattr(guardian_service.docker_service, "stop_container", _stop)
    monkeypatch.setattr(
        guardian_service.docker_service,
        "restart_container",
        lambda *_a, **_k: pytest.fail("Waehrend der Wartung darf nicht neu gestartet werden"),
    )

    maintenance = {
        "operation_id": str(uuid.uuid4()),
        "reason": "maintenance",
        # Deutlich ueber dem 4h-Deckel der recovery_suspension.
        "ends_at": (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat().replace("+00:00", "Z"),
    }
    guardian_service.accept_desired_state(
        42, _payload(desired_power_state="stopped", maintenance=maintenance)
    )
    asyncio.run(guardian_service.reconcile_server(42))

    observed = guardian_service.observed_state(42)
    assert observed["guardian_observed_state"] == "maintenance"
    assert observed["active_incident_uuid"] is None
    assert observed["maintenance"]["reason"] == "maintenance"
    assert observed["maintenance"]["operation_id"] == maintenance["operation_id"]
    assert stops == ["msm-srv-42"]
    store = GuardianIncidentStore(GuardianStateStore(guardian_paths), 42)
    assert store.list_unacknowledged() == []


def test_maintenance_with_crashed_container_does_not_restart_or_open_incident(
    guardian_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        guardian_service.docker_service,
        "inspect_container_state",
        lambda _name: _state(False),
    )
    monkeypatch.setattr(
        guardian_service.docker_service,
        "restart_container",
        lambda *_a, **_k: pytest.fail("Kein Auto-Restart während der Wartung"),
    )
    maintenance = {
        "operation_id": str(uuid.uuid4()),
        "reason": "node_maintenance",
        "ends_at": (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat().replace("+00:00", "Z"),
    }
    guardian_service.accept_desired_state(
        42, _payload(desired_power_state="running", maintenance=maintenance)
    )
    asyncio.run(guardian_service.reconcile_server(42))

    observed = guardian_service.observed_state(42)
    assert observed["guardian_observed_state"] == "maintenance"
    assert observed["active_incident_uuid"] is None
    store = GuardianIncidentStore(GuardianStateStore(guardian_paths), 42)
    assert store.list_unacknowledged() == []


def test_entering_maintenance_resolves_existing_incident(
    guardian_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        guardian_service.docker_service,
        "inspect_container_state",
        lambda _name: _state(False),
    )
    monkeypatch.setattr(
        guardian_service.docker_service,
        "restart_container",
        lambda *_a, **_k: {"ok": False, "error": "still crashed"},
    )
    guardian_service.accept_desired_state(42, _payload())
    asyncio.run(guardian_service.reconcile_server(42))
    state_store = GuardianStateStore(guardian_paths)
    runtime = state_store.read_json(42, "runtime-state.json")
    runtime["startup_started_at"] = (
        datetime.now(timezone.utc) - timedelta(seconds=30)
    ).isoformat().replace("+00:00", "Z")
    state_store.write_json(42, "runtime-state.json", runtime)
    asyncio.run(guardian_service.reconcile_server(42))
    before = guardian_service.observed_state(42)
    assert before["guardian_observed_state"] == "unhealthy"
    assert before["active_incident_uuid"] is not None
    assert GuardianIncidentStore(state_store, 42).list_unacknowledged()

    maintenance = {
        "operation_id": str(uuid.uuid4()),
        "reason": "maintenance",
    }
    guardian_service.accept_desired_state(
        42,
        _payload(generation=2, desired_power_state="stopped", maintenance=maintenance),
    )
    asyncio.run(guardian_service.reconcile_server(42))

    observed = guardian_service.observed_state(42)
    assert observed["guardian_observed_state"] == "maintenance"
    assert observed["active_incident_uuid"] is None
    store = GuardianIncidentStore(GuardianStateStore(guardian_paths), 42)
    records = store.list_unacknowledged()
    assert any(record["status"] == "resolved" for record in records)


def test_leaving_maintenance_transitions_back_to_starting(
    guardian_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = {"value": False}
    monkeypatch.setattr(
        guardian_service.docker_service,
        "inspect_container_state",
        lambda _name: _state(running["value"]),
    )
    maintenance = {
        "operation_id": str(uuid.uuid4()),
        "reason": "maintenance",
    }
    guardian_service.accept_desired_state(
        42, _payload(desired_power_state="stopped", maintenance=maintenance)
    )
    asyncio.run(guardian_service.reconcile_server(42))
    assert guardian_service.observed_state(42)["guardian_observed_state"] == "maintenance"

    guardian_service.accept_desired_state(
        42, _payload(generation=2, desired_power_state="running", maintenance=None)
    )
    running["value"] = True
    asyncio.run(guardian_service.reconcile_server(42))
    observed = guardian_service.observed_state(42)
    assert observed["guardian_observed_state"] != "maintenance"
    assert "maintenance" not in observed
    runtime = guardian_service.get_state_store().read_json(42, "runtime-state.json")
    assert runtime is not None
    assert any(
        entry.get("reason") == "maintenance_ended"
        for entry in runtime.get("transition_history", [])
    )
