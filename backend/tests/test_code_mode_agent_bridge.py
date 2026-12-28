"""Tests that Code Mode runner routes through local msm-agent when configured."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("MSM_ENV", "test")
os.environ.setdefault("MSM_SECRET_KEY", "t" * 40)

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.code_mode import runner  # noqa: E402


def test_run_sandboxed_code_uses_local_agent_without_local_docker(monkeypatch):
    fake_agent = MagicMock()
    monkeypatch.setattr(runner, "_resolve_local_agent_client", lambda: fake_agent)

    def fail_local_docker():
        raise AssertionError("Must NOT access local Docker socket when local msm-agent exists")

    monkeypatch.setattr(runner.docker_service, "_client_or_error", fail_local_docker)

    captured = {}

    def fake_via_agent(agent_client, **kwargs):
        captured["client"] = agent_client
        captured["kwargs"] = kwargs
        return {"ok": True, "result": {"via": "agent"}, "stdout": ""}

    monkeypatch.setattr(runner, "_run_via_local_agent", fake_via_agent)

    out = runner.run_sandboxed_code(code="result = 1", on_rpc=lambda m, p: {})
    assert out == {"ok": True, "result": {"via": "agent"}, "stdout": ""}
    assert captured["client"] is fake_agent


def test_run_sandboxed_code_fails_closed_when_local_agent_unavailable(monkeypatch):
    fake_agent = MagicMock()
    fake_agent._ws_url.return_value = "ws://127.0.0.1:1/containers/code-mode/ws"
    fake_agent._headers.return_value = {"Authorization": "Bearer secret"}
    fake_agent._verify.return_value = True

    monkeypatch.setattr(runner, "_resolve_local_agent_client", lambda: fake_agent)

    def fail_local_docker():
        raise AssertionError("Must NOT fall back to local Docker when local msm-agent fails")

    monkeypatch.setattr(runner.docker_service, "_client_or_error", fail_local_docker)

    out = runner.run_sandboxed_code(code="result = 1", on_rpc=lambda m, p: {})
    assert out["ok"] is False
    assert out.get("sandbox_unavailable") is True
