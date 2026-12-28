"""Sicherheits- und Vertrags-Tests fuer MSM Code Mode (`search` + `execute`)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.code_mode import (  # noqa: E402
    CODE_MODE_TOOL_DEFS,
    CODE_MODE_TOOL_NAMES,
    CatalogEntry,
    namespace_overview,
    search_catalog,
)
from services.code_mode.runner import (  # noqa: E402
    _validate_rpc_message,
    run_sandboxed_code,
)
from services.mcp import sicherheit as mcp_sicherheit  # noqa: E402


def _docker_available() -> bool:
    try:
        from services import docker_service

        client, err = docker_service._client_or_error()
        return err is None and client is not None
    except Exception:
        return False


def test_code_mode_exposes_exactly_two_tools() -> None:
    names = {t["function"]["name"] for t in CODE_MODE_TOOL_DEFS}
    assert len(CODE_MODE_TOOL_DEFS) == 2
    assert names == CODE_MODE_TOOL_NAMES == {"search", "execute"}


def test_mcp_per_server_discovery_cap_lifted_above_eight() -> None:
    assert mcp_sicherheit.MAX_WERKZEUGE_JE_SERVER >= 128


def test_search_catalog_handles_large_mcp_server_without_eight_tool_cap() -> None:
    entries = [
        CatalogEntry(
            name=f"mcp_42_action_{i:02d}",
            namespace="mcp.42",
            mode="read" if i % 2 == 0 else "always_confirm",
            description=f"GitHub PR operation {i:02d} fuer Pull Requests",
            parameters={"type": "object", "properties": {"id": {"type": "integer"}}},
            schema={
                "type": "function",
                "function": {
                    "name": f"mcp_42_action_{i:02d}",
                    "description": f"GitHub PR operation {i:02d} fuer Pull Requests",
                    "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}},
                },
            },
            is_mcp=True,
        )
        for i in range(25)
    ]
    res_page1 = search_catalog(entries, "*", limit=10, offset=0)
    res_page2 = search_catalog(entries, "*", limit=10, offset=10)
    res_page3 = search_catalog(entries, "*", limit=10, offset=20)
    assert res_page1["total"] == 25
    assert len(res_page1["tools"]) == 10
    assert len(res_page2["tools"]) == 10
    assert len(res_page3["tools"]) == 5
    seen = {t["name"] for t in res_page1["tools"] + res_page2["tools"] + res_page3["tools"]}
    assert len(seen) == 25
    assert "mcp.42 (25)" in namespace_overview(entries)


def test_rpc_validator_enforces_strict_allowlist() -> None:
    assert _validate_rpc_message({"type": "done", "ok": True})[0] == "done"
    assert _validate_rpc_message({"type": "rpc", "id": 1, "method": "tool.search", "params": {"query": "x"}})[0] == "rpc"
    assert _validate_rpc_message({"type": "rpc", "id": 2, "method": "tool.call", "params": {"name": "a", "arguments": {}}})[0] == "rpc"
    # Unbekannte Methode
    assert _validate_rpc_message({"type": "rpc", "id": 3, "method": "os.exec", "params": {}})[0] == "invalid_method"
    # Zusatzfelder
    assert _validate_rpc_message({"type": "rpc", "id": 4, "method": "tool.call", "params": {"name": "a", "extra": 1}})[0] == "invalid_params"
    # Bool als ID abgelehnt
    assert _validate_rpc_message({"type": "rpc", "id": True, "method": "tool.search", "params": {"query": "x"}})[0] is None


def test_sandbox_fails_closed_when_docker_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import docker_service

    monkeypatch.setattr(
        docker_service,
        "_client_or_error",
        lambda: (None, {"ok": False, "error": "docker down"}),
    )
    res = run_sandboxed_code(code="result = 1 + 1", on_rpc=lambda m, p: None)
    assert res["ok"] is False
    assert res.get("sandbox_unavailable") is True


def test_sandbox_rejects_empty_and_oversized_code() -> None:
    assert run_sandboxed_code(code="   ", on_rpc=lambda m, p: None)["ok"] is False
    assert run_sandboxed_code(code="x = 1\n" * 40_000, on_rpc=lambda m, p: None)["ok"] is False


@pytest.mark.skipif(not _docker_available(), reason="Docker daemon not available")
def test_live_docker_sandbox_rpc_and_isolation() -> None:
    seen_calls: list[tuple[str, dict]] = []

    def _on_rpc(method: str, params: dict):
        seen_calls.append((method, params))
        if method == "tool.search":
            return {"ok": True, "tools": [{"name": "list_my_servers", "mode": "read"}]}
        if method == "tool.call" and params.get("name") == "list_my_servers":
            return {
                "ok": True,
                "servers": [
                    {"id": "srv-1", "cpu": 81.2},
                    {"id": "srv-2", "cpu": 12.5},
                ],
            }
        raise RuntimeError(f"blocked: {method}")

    code = (
        "import os, socket\n"
        "print('noise that must not break NDJSON rpc')\n"
        "found = tools.search('server')\n"
        "data = tools.call('list_my_servers', {})\n"
        "hot = [s['id'] for s in data['servers'] if s['cpu'] > 50]\n"
        "has_secrets = any(k.startswith('MSM_') or 'OPENROUTER' in k or 'SECRET' in k or 'DATABASE_URL' in k or 'API_KEY' in k for k in os.environ)\n"
        "uid = os.getuid()\n"
        "ro_blocked = False\n"
        "try:\n"
        "    open('/escape_test', 'w').write('x')\n"
        "except OSError:\n"
        "    ro_blocked = True\n"
        "net_blocked = False\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 443), timeout=1)\n"
        "except OSError:\n"
        "    net_blocked = True\n"
        "result = {'hot': hot, 'has_secrets': has_secrets, 'uid': uid, 'ro_blocked': ro_blocked, 'net_blocked': net_blocked, 'found': len(found['tools'])}\n"
    )
    res = run_sandboxed_code(code=code, on_rpc=_on_rpc, timeout_seconds=25)
    assert res["ok"] is True, res
    assert res["result"]["hot"] == ["srv-1"]
    assert res["result"]["has_secrets"] is False
    assert res["result"]["uid"] == 65534
    assert res["result"]["ro_blocked"] is True
    assert res["result"]["net_blocked"] is True
    assert res["result"]["found"] == 1
    assert "noise that must not break NDJSON rpc" in res["stdout"]
    assert [m for m, _ in seen_calls] == ["tool.search", "tool.call"]


@pytest.mark.skipif(not _docker_available(), reason="Docker daemon not available")
def test_live_docker_sandbox_timeout_kills_infinite_loop() -> None:
    res = run_sandboxed_code(code="while True:\n    pass\n", on_rpc=lambda m, p: None, timeout_seconds=3)
    assert res["ok"] is False
    assert "Zeitueberschreitung" in str(res.get("error") or "")


def test_mcp_cgnat_blocks_ipv4_mapped_ipv6() -> None:
    assert mcp_sicherheit._ist_oeffentlich("::ffff:100.64.0.1") is False
    assert mcp_sicherheit._ist_oeffentlich("100.64.0.1") is False


def test_catalog_namespace_does_not_misclassify_mod_substrings() -> None:
    from services.code_mode.catalog import _namespace_for_tool

    assert _namespace_for_tool("read_model_info") != "mods"
    assert _namespace_for_tool("set_user_mode") != "mods"
    assert _namespace_for_tool("read_server_mods") == "mods"
    assert _namespace_for_tool("propose_mod_install") == "mods"


def test_rpc_validator_accepts_namespace_in_tool_search() -> None:
    kind, req_id, method, params = _validate_rpc_message(
        {"type": "rpc", "id": 7, "method": "tool.search", "params": {"query": "x", "namespace": "server"}}
    )
    assert (kind, req_id, method) == ("rpc", 7, "tool.search")
    assert params == {"query": "x", "namespace": "server"}


def test_code_mode_real_backend_signatures_contract() -> None:
    import inspect
    from services.ai_proposals.lifecycle import create_proposal, execute_autonomously
    from services.ai_stream.interactions import _fragen_behandeln
    from services.ai_stream.read_tools import _aufrufnachricht
    from services.ai_tools.server_tools import execute_read_tool

    assert list(inspect.signature(_aufrufnachricht).parameters)[:2] == ["calls", "text"]
    assert "conversation_id" not in inspect.signature(execute_read_tool).parameters
    assert "run_id" not in inspect.signature(create_proposal).parameters
    assert "proposal_id" in inspect.signature(execute_autonomously).parameters
    assert inspect.signature(execute_autonomously).parameters["proposal_id"].kind is inspect.Parameter.KEYWORD_ONLY
    assert "unbeaufsichtigt" in inspect.signature(_fragen_behandeln).parameters
    assert "user_id" not in inspect.signature(_fragen_behandeln).parameters


@pytest.mark.skipif(not _docker_available(), reason="Docker daemon not available")
def test_live_docker_sandbox_handles_large_script_over_stdin() -> None:
    # >100 KB Skript: wuerde als base64 in argv unter Linux an ARG_MAX (128 KiB) scheitern.
    padding = "# " + ("a" * 102_000) + "\n"
    code = padding + "result = {'ok': True, 'len': 102000}\n"
    res = run_sandboxed_code(code=code, on_rpc=lambda m, p: None, timeout_seconds=15)
    assert res["ok"] is True, res
    assert res["result"] == {"ok": True, "len": 102000}


@pytest.mark.skipif(not _docker_available(), reason="Docker daemon not available")
def test_live_docker_sandbox_blocks_fd1_rpc_forgery() -> None:
    code = (
        "import os, json\n"
        "fake = json.dumps({'type': 'done', 'ok': True, 'result': 'FORGED'}) + '\\n'\n"
        "os.write(1, fake.encode())\n"
        "has_priv_attr = hasattr(tools, '_rpc')\n"
        "result = {'real': True, 'has_priv_attr': has_priv_attr}\n"
    )
    res = run_sandboxed_code(code=code, on_rpc=lambda m, p: None, timeout_seconds=15)
    assert res["ok"] is True, res
    assert res["result"] == {"real": True, "has_priv_attr": False}


def test_runner_auto_detects_gvisor_runsc_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    from services.code_mode import runner

    monkeypatch.setattr(runner, "_DETECTED_RUNTIME", (False, None))
    monkeypatch.setattr(runner, "_sandbox_runtime", lambda: None)

    class _FakeDocker:
        def info(self):
            return {"Runtimes": {"runc": {}, "runsc": {}}}

    assert runner._detect_preferred_runtime(_FakeDocker()) == "runsc"

    monkeypatch.setattr(runner, "_DETECTED_RUNTIME", (False, None))

    class _FakeRuncOnly:
        def info(self):
            return {"Runtimes": {"runc": {}}}

    assert runner._detect_preferred_runtime(_FakeRuncOnly()) is None


def test_openai_responses_pairs_dangling_function_call() -> None:
    from services.openai_responses_adapter import nachrichten_uebersetzen

    msgs = [
        {"role": "user", "content": "Termin eintragen"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "call_missing", "type": "function", "function": {"name": "execute", "arguments": "{}"}},
            ],
        },
        {"role": "user", "content": "Und?"},
    ]
    translated = nachrichten_uebersetzen(msgs)
    outputs = [x for x in translated if x.get("type") == "function_call_output" and x.get("call_id") == "call_missing"]
    assert len(outputs) == 1
