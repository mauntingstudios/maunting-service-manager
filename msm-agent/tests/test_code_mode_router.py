"""Unit tests for the msm-agent Code Mode WebSocket router."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from routers import code_mode as cm  # noqa: E402


def test_validate_init_payload_enforces_bounds_and_required_fields():
    ok, err = cm._validate_init_payload({"type": "init"})
    assert ok is None
    assert err

    ok, err = cm._validate_init_payload({"type": "init", "entry_source": "x", "code": ""})
    assert ok is None
    assert err

    ok, err = cm._validate_init_payload(
        {
            "type": "init",
            "entry_source": "print(1)",
            "code": "result = 42",
            "image": "python:3.12-slim",
            "timeout_seconds": 9999,
            "mem_limit": "256m",
            "pids_limit": 9999,
            "nano_cpus": 999_000_000_000,
        }
    )
    assert err is None
    assert ok is not None
    assert ok["timeout_seconds"] == cm.MAX_TIMEOUT_SECONDS
    assert ok["pids_limit"] == 256
    assert ok["nano_cpus"] == 4_000_000_000

    bad_mem, err = cm._validate_init_payload(
        {"type": "init", "entry_source": "print(1)", "code": "result = 1", "mem_limit": "256m;rm -rf /"}
    )
    assert bad_mem is None
    assert err

    huge_mem, err = cm._validate_init_payload(
        {"type": "init", "entry_source": "print(1)", "code": "result = 1", "mem_limit": "99999g"}
    )
    assert err is None
    assert huge_mem is not None
    assert int(huge_mem["mem_limit"]) == cm.MAX_MEM_LIMIT_BYTES

    tiny_mem, err = cm._validate_init_payload(
        {"type": "init", "entry_source": "print(1)", "code": "result = 1", "mem_limit": "1m"}
    )
    assert err is None
    assert tiny_mem is not None
    assert int(tiny_mem["mem_limit"]) == cm.MIN_MEM_LIMIT_BYTES

    # Untrusted / arbitrary image must be rejected
    bad_img, err = cm._validate_init_payload(
        {"type": "init", "code": "result = 1", "image": "evil.example/miner:latest"}
    )
    assert bad_img is None
    assert err and "not allowed" in err

    # Client-supplied entry_source is ignored (agent uses pinned security/code_mode_entry.py)
    clean_ok, err = cm._validate_init_payload(
        {"type": "init", "code": "result = 1", "image": "python:3.12-slim", "entry_source": "malicious()"}
    )
    assert err is None
    assert clean_ok is not None
    assert "entry_source" not in clean_ok

    # Non-string falsy image values and whitespace-padded names must be rejected
    for bad in (False, 0, [], " python:3.12-slim "):
        res, err = cm._validate_init_payload({"type": "init", "code": "result = 1", "image": bad})
        assert res is None and err

    # Explicit empty allowlist must NOT fail open to default_img
    from config import settings as agent_settings

    orig_allow = agent_settings.allowed_code_mode_images
    try:
        agent_settings.allowed_code_mode_images = "   "
        res, err = cm._validate_init_payload({"type": "init", "code": "result = 1", "image": "python:3.12-slim"})
        assert res is None and err == "image is not allowed"
    finally:
        agent_settings.allowed_code_mode_images = orig_allow


def test_validate_rpc_message_strict_allowlist():
    assert cm._validate_rpc_message({"type": "done", "ok": True})[0] == "done"
    assert cm._validate_rpc_message(
        {"type": "rpc", "id": 1, "method": "tool.search", "params": {"query": "cal", "limit": 5}}
    ) == ("rpc", 1, "tool.search", {"query": "cal", "limit": 5})
    assert cm._validate_rpc_message(
        {"type": "rpc", "id": 2, "method": "tool.call", "params": {"name": "a", "arguments": {}}}
    )[0] == "rpc"
    assert cm._validate_rpc_message(
        {"type": "rpc", "id": 3, "method": "os.system", "params": {"cmd": "id"}}
    )[0] == "invalid_method"
    assert cm._validate_rpc_message(
        {"type": "rpc", "id": 4, "method": "tool.call", "params": {"name": "a", "extra": 1}}
    )[0] == "invalid_params"


def test_detect_preferred_runtime_prefers_runsc(monkeypatch):
    monkeypatch.setattr(cm, "_DETECTED_RUNTIME", (False, None))
    fake_client = SimpleNamespace(info=lambda: {"Runtimes": {"runc": {}, "runsc": {}, "kata": {}}})
    assert cm._detect_preferred_runtime(fake_client) == "runsc"

    # Transient info() error must NOT permanently negative-cache (True, None)
    monkeypatch.setattr(cm, "_DETECTED_RUNTIME", (False, None))
    def boom():
        raise RuntimeError("daemon restarting")
    assert cm._detect_preferred_runtime(SimpleNamespace(info=boom)) is None
    assert cm._DETECTED_RUNTIME == (False, None)

    monkeypatch.setattr(cm, "_DETECTED_RUNTIME", (False, None))
    no_iso = SimpleNamespace(info=lambda: {"Runtimes": {"runc": {}}})
    assert cm._detect_preferred_runtime(no_iso) is None


def test_run_container_session_cancelled_before_create_does_not_leak(monkeypatch):
    import threading

    created = []
    fake_client = SimpleNamespace(
        info=lambda: {"Runtimes": {}},
        containers=SimpleNamespace(create=lambda **kw: created.append(kw)),
    )
    monkeypatch.setattr(cm.docker_service, "_get_client", lambda: fake_client)
    monkeypatch.setattr(cm, "_ensure_image", lambda client, image: None)
    cancel = threading.Event()
    cancel.set()

    import asyncio

    loop = asyncio.new_event_loop()
    try:
        res = cm._run_container_session(
            {
                "entry_source": "print(1)",
                "code": "result = 1",
                "image": "python:3.12-slim",
                "timeout_seconds": 10.0,
                "mem_limit": str(cm.MIN_MEM_LIMIT_BYTES),
                "pids_limit": 64,
                "nano_cpus": 1_000_000_000,
                "runtime": None,
            },
            loop=loop,
            send_json_fn=lambda payload: None,
            recv_rpc_response_fn=lambda eid, t: None,
            cancel_event=cancel,
        )
    finally:
        loop.close()
    assert res["ok"] is False
    assert created == []


def test_code_mode_ws_requires_auth_and_valid_init(monkeypatch):
    import main as agent_main
    from config import settings

    monkeypatch.setattr(settings, "agent_token", "test-agent-token-xyz")
    client = TestClient(agent_main.app)

    # Unauthenticated WS must be rejected by BearerAuthMiddleware (4401)
    with pytest.raises(Exception):
        with client.websocket_connect("/containers/code-mode/ws"):
            pass

    # Authenticated WS with invalid init payload returns done(ok=False)
    with client.websocket_connect(
        "/containers/code-mode/ws",
        headers={"Authorization": "Bearer test-agent-token-xyz"},
    ) as ws:
        ws.send_text(json.dumps({"type": "bad"}))
        resp = ws.receive_json()
        assert resp["type"] == "done"
        assert resp["ok"] is False


def test_code_mode_ws_forwards_rpc_and_done(monkeypatch):
    import main as agent_main
    from config import settings

    monkeypatch.setattr(settings, "agent_token", "test-agent-token-xyz")

    def fake_session(params, *, loop, send_json_fn, recv_rpc_response_fn, cancel_event):
        import asyncio

        asyncio.run_coroutine_threadsafe(
            send_json_fn(
                {"type": "rpc", "id": 1, "method": "tool.call", "params": {"name": "cal.create", "arguments": {"t": "x"}}}
            ),
            loop,
        ).result(timeout=5)
        rpc_resp = recv_rpc_response_fn(1, 5.0)
        assert rpc_resp is not None and rpc_resp["result"] == {"created": True}
        return {"type": "done", "ok": True, "result": rpc_resp["result"], "stdout": "ok"}

    monkeypatch.setattr(cm, "_run_container_session", fake_session)
    client = TestClient(agent_main.app)

    with client.websocket_connect(
        "/containers/code-mode/ws",
        headers={"Authorization": "Bearer test-agent-token-xyz"},
    ) as ws:
        ws.send_text(
            json.dumps(
                {
                    "type": "init",
                    "entry_source": "print(1)",
                    "code": "result = 1",
                    "image": "python:3.12-slim",
                }
            )
        )
        rpc_msg = ws.receive_json()
        assert rpc_msg["type"] == "rpc"
        assert rpc_msg["method"] == "tool.call"
        ws.send_text(json.dumps({"type": "rpc_response", "id": 1, "result": {"created": True}}))
        done_msg = ws.receive_json()
        assert done_msg == {"type": "done", "ok": True, "result": {"created": True}, "stdout": "ok"}
