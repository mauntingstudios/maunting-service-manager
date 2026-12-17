"""Fokussierte Tests fuer Monitoring-Proben auf dem Agenten (Phase 4.2)."""

from __future__ import annotations

import asyncio
import socket
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config import settings
from services import guardian_monitoring, guardian_service
from services.guardian_contract import (
    GuardianContractError,
    canonical_payload_hash,
    validate_desired_state,
)
from services.guardian_service import DesiredStateRejected


def _payload(
    *,
    generation: int = 1,
    startup_grace_seconds: int = 30,
    monitoring_checks: list[dict] | None = None,
) -> dict:
    value = {
        "schema_version": 1,
        "server_id": 42,
        "generation": generation,
        "desired_power_state": "running",
        "guardian_enabled": True,
        "recovery_suspension": None,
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
                "grace_period_seconds": startup_grace_seconds,
                "timeout_seconds": max(5, startup_grace_seconds + 5),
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
                "max_attempts": 3,
                "attempt_window_seconds": 1800,
                "cooldown_seconds": 1,
            },
            "backups": {"before_risky_action": True, "protected_paths": []},
        },
    }
    if monitoring_checks is not None:
        value["monitoring_checks"] = monitoring_checks
    value["payload_hash"] = canonical_payload_hash(value)
    return value


@pytest.fixture()
def guardian_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    server_root = tmp_path / "servers"
    server_root.mkdir()
    (server_root / "42").mkdir()
    guardian_root = tmp_path / "guardian"
    monkeypatch.setattr(settings, "servers_dir", str(server_root))
    monkeypatch.setattr(settings, "guardian_state_dir", str(guardian_root))
    guardian_service.reset_guardian_service_for_tests()
    yield guardian_root
    guardian_service.reset_guardian_service_for_tests()


def _running_inspect(_name: str) -> dict:
    return {
        "status": "running",
        "running": True,
        "oom_killed": False,
        "started_at": "2026-12-16T12:00:00Z",
        "port_bindings": {},
    }


def _closed_tcp_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_monitoring_probe_contract_validation() -> None:
    payload = _payload(
        monitoring_checks=[
            {"target_id": 1, "probe_type": "process", "interval_seconds": 60, "timeout_seconds": 1},
            {
                "target_id": 2,
                "probe_type": "tcp",
                "interval_seconds": 300,
                "timeout_seconds": 2,
                "target_host": "127.0.0.1",
                "target_port": 25565,
            },
        ]
    )
    desired = validate_desired_state(payload, expected_server_id=42)
    assert [check.target_id for check in desired.monitoring_checks] == [1, 2]

    duplicate = _payload(
        monitoring_checks=[
            {"target_id": 1, "probe_type": "process"},
            {"target_id": 1, "probe_type": "process"},
        ]
    )
    with pytest.raises(GuardianContractError):
        validate_desired_state(duplicate, expected_server_id=42)

    unsafe = _payload(
        monitoring_checks=[
            {
                "target_id": 3,
                "probe_type": "http",
                "target_host": "169.254.169.254",
                "target_port": 80,
                "path": "/",
            }
        ]
    )
    with pytest.raises(GuardianContractError):
        validate_desired_state(unsafe, expected_server_id=42)


def test_monitoring_checks_run_with_interval_latency_and_guardian_isolation(
    monkeypatch: pytest.MonkeyPatch, guardian_paths: Path
) -> None:
    monkeypatch.setattr(guardian_service.docker_service, "inspect_container_state", _running_inspect)
    checks = [
        {
            "target_id": 7,
            "probe_type": "process",
            "interval_seconds": 60,
            "timeout_seconds": 1,
        }
    ]
    guardian_service.accept_desired_state(42, _payload(startup_grace_seconds=0, monitoring_checks=checks))

    asyncio.run(guardian_service.reconcile_server(42))

    samples = guardian_monitoring.pending_monitoring_samples(42)
    assert len(samples) == 1
    assert samples[0]["target_id"] == 7
    assert samples[0]["success"] is True
    assert samples[0]["latency_ms"] >= 0.0
    assert samples[0]["error_code"] is None
    assert samples[0]["sample_uid"]

    # Innerhalb des Intervalls laeuft keine neue Probe.
    asyncio.run(guardian_service.reconcile_server(42))
    assert len(guardian_monitoring.pending_monitoring_samples(42)) == 1

    # Nach Ablauf des Intervalls entsteht genau eine weitere Probe.
    desired = guardian_service._load_desired(42)
    assert desired is not None
    runtime = guardian_service._load_runtime(42, desired)
    runtime["monitoring_states"]["7"]["next_run_at"] = "2000-01-01T00:00:00Z"
    guardian_service._save_runtime(42, runtime)
    asyncio.run(guardian_service.reconcile_server(42))
    samples_after = guardian_monitoring.pending_monitoring_samples(42)
    assert len(samples_after) == 2
    assert {sample["sample_uid"] for sample in samples_after} == {
        samples[0]["sample_uid"],
        samples_after[1]["sample_uid"],
    }


def test_failed_monitoring_probe_does_not_affect_guardian_state_or_incidents(
    monkeypatch: pytest.MonkeyPatch, guardian_paths: Path
) -> None:
    monkeypatch.setattr(guardian_service.docker_service, "inspect_container_state", _running_inspect)
    closed_port = _closed_tcp_port()
    checks = [
        {
            "target_id": 9,
            "probe_type": "tcp",
            "interval_seconds": 60,
            "timeout_seconds": 0.2,
            "target_host": "127.0.0.1",
            "target_port": closed_port,
        }
    ]
    guardian_service.accept_desired_state(42, _payload(startup_grace_seconds=0, monitoring_checks=checks))

    asyncio.run(guardian_service.reconcile_server(42))

    observed = guardian_service.observed_state(42)
    assert observed["guardian_observed_state"] == "healthy"
    assert guardian_service.list_incidents(42) == []
    samples = guardian_monitoring.pending_monitoring_samples(42)
    assert len(samples) == 1
    assert samples[0]["success"] is False
    assert samples[0]["error_code"] == "tcp_connect_failed"


def test_monitoring_sample_buffer_is_deduplicated_and_bounded(
    guardian_paths: Path,
) -> None:
    store = guardian_service.get_state_store()
    sample = {
        "sample_uid": "uid-1",
        "target_id": 1,
        "checked_at": "2026-12-16T12:00:00Z",
        "success": True,
        "latency_ms": 1.5,
        "status_code": None,
        "error_code": None,
    }
    assert guardian_monitoring.append_pending_samples(store, 42, [sample]) == 1
    assert guardian_monitoring.append_pending_samples(store, 42, [sample]) == 0
    assert len(guardian_monitoring.pending_monitoring_samples(42)) == 1

    bulk = [
        {**sample, "sample_uid": f"bulk-{index}"}
        for index in range(guardian_monitoring.MAX_PENDING_SAMPLES + 20)
    ]
    guardian_monitoring.append_pending_samples(store, 42, bulk)
    rows = guardian_monitoring.pending_monitoring_samples(42)
    assert len(rows) == guardian_monitoring.MAX_PENDING_SAMPLES
    assert rows[-1]["sample_uid"] == f"bulk-{guardian_monitoring.MAX_PENDING_SAMPLES + 19}"


def test_monitoring_samples_endpoint_returns_pending_samples(
    servers_dir: Path, monkeypatch: pytest.MonkeyPatch, auth_headers: dict[str, str]
) -> None:
    async def nichts() -> None:
        return None

    monkeypatch.setattr(guardian_service, "reconcile_all_servers", nichts)
    guardian_service.reset_guardian_service_for_tests()
    try:
        from main import app

        with TestClient(app) as client:
            sample = {
                "sample_uid": "route-1",
                "target_id": 5,
                "checked_at": "2026-12-16T12:00:00Z",
                "success": True,
                "latency_ms": 2.5,
                "status_code": 200,
                "error_code": None,
            }
            guardian_monitoring.append_pending_samples(
                guardian_service.get_state_store(), 42, [sample]
            )
            res = client.get(
                "/containers/msm-srv-42/monitoring-samples", headers=auth_headers
            )
            assert res.status_code == 200
            assert res.json() == [sample]
            assert (
                client.get("/containers/msm-srv-42/monitoring-samples").status_code
                == 401
            )
    finally:
        guardian_service.reset_guardian_service_for_tests()
