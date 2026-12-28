"""Parity and delegation contract tests for Code Mode (`backend` <-> `msm-agent`)."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path

os.environ.setdefault("MSM_ENVIRONMENT", "development")
os.environ.setdefault("MSM_SECRET_KEY", "t" * 40)
os.environ.setdefault("MSM_PANEL_URL", "https://test.local")
os.environ.setdefault("MSM_DATABASE_URL", "postgresql://msm:msm@127.0.0.1:15499/msm_test")

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
AGENT_DIR = REPO_ROOT / "msm-agent"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.ai_stream import interactions  # noqa: E402
from services.ai_stream.interactions import StreamUsage  # noqa: E402
from services.code_mode import runner as backend_runner  # noqa: E402
from services.code_mode import tools as cm_tools  # noqa: E402
from services.code_mode.catalog import CatalogEntry  # noqa: E402


def _load_agent_code_mode_source_namespace() -> dict:
    """Extracts top-level constants from `msm-agent/routers/code_mode.py` without config collisions."""
    import ast

    src = (AGENT_DIR / "routers" / "code_mode.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = {
        "MAX_RPC_FRAME_BYTES",
        "MAX_INIT_FRAME_BYTES",
        "MAX_CODE_BYTES",
        "MAX_OUTPUT_CHARS",
        "DEFAULT_TIMEOUT_SECONDS",
        "MIN_TIMEOUT_SECONDS",
        "MAX_TIMEOUT_SECONDS",
        "ALLOWED_RPC_METHODS",
        "_ISOLATED_RUNTIMES",
        "_SANDBOX_TMPFS",
        "_SANDBOX_ENV",
    }
    ns: dict = {"frozenset": frozenset}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in wanted:
                ns[name] = eval(compile(ast.Expression(node.value), "<agent_code_mode>", "eval"), {"frozenset": frozenset})
    return ns


def test_sandbox_entry_file_matches_agent_pinned_copy():
    master = (BACKEND_DIR / "services" / "code_mode" / "sandbox_entry.py").read_bytes()
    pinned = (AGENT_DIR / "security" / "code_mode_entry.py").read_bytes()
    assert master == pinned, (
        "msm-agent/security/code_mode_entry.py drifted from backend/services/code_mode/sandbox_entry.py"
    )


def test_protocol_constants_match_between_backend_and_agent():
    agent_ns = _load_agent_code_mode_source_namespace()
    for name in (
        "MAX_RPC_FRAME_BYTES",
        "MAX_INIT_FRAME_BYTES",
        "MAX_CODE_BYTES",
        "MAX_OUTPUT_CHARS",
        "DEFAULT_TIMEOUT_SECONDS",
        "MIN_TIMEOUT_SECONDS",
        "MAX_TIMEOUT_SECONDS",
        "ALLOWED_RPC_METHODS",
        "_ISOLATED_RUNTIMES",
        "_SANDBOX_TMPFS",
        "_SANDBOX_ENV",
    ):
        assert agent_ns[name] == getattr(backend_runner, name), f"Mismatch for {name}"


def test_fragen_behandeln_skips_round_count_and_synthetic_messages():
    usage = StreamUsage()
    usage.tool_calls = [types.SimpleNamespace(id="cm_ask_1", name="ask_user", arguments={"question": "Weiter?"})]
    messages: list[dict] = []
    zustand = {"rounds": 1}

    res = interactions._fragen_behandeln(
        current_usage=usage,
        run_id="r-1",
        unbeaufsichtigt=True,
        rolle="voll",
        provider_messages=messages,
        zustand=zustand,
        rundentext="",
        rundendeckel=10,
        count_round=False,
        append_messages=False,
    )
    assert res is not None and res.signal == "weiter"
    assert zustand["rounds"] == 1
    assert messages == []


def test_warten_behandeln_skips_round_count_and_synthetic_messages():
    usage = StreamUsage()
    usage.tool_calls = [types.SimpleNamespace(id="cm_wait_1", name="wait_until", arguments={"minuten": 5, "grund": "build"})]
    messages: list[dict] = []
    zustand = {"rounds": 1}

    res = interactions._warten_behandeln(
        current_usage=usage,
        rolle="worker",
        run_id="r-2",
        provider_messages=messages,
        zustand=zustand,
        rundentext="",
        rundendeckel=10,
        count_round=False,
        append_messages=False,
    )
    assert res is not None and res.signal == "parken"
    assert zustand["rounds"] == 1
    assert messages == []


def test_execute_code_mode_script_rejects_second_park_action(monkeypatch):
    def fake_sandbox(*, code, on_rpc, timeout_seconds):
        r1 = on_rpc(
            "tool.call",
            {
                "name": "worker_frage",
                "arguments": {
                    "question": "Welche Option?",
                    "options": [{"label": "Option A"}, {"label": "Option B"}],
                },
            },
        )
        r2 = on_rpc("tool.call", {"name": "wait_until", "arguments": {"minuten": 5, "grund": "danach"}})
        return {"ok": True, "result": {"r1": r1, "r2": r2}, "stdout": ""}

    monkeypatch.setattr(cm_tools, "run_sandboxed_code", fake_sandbox)
    catalog = [
        CatalogEntry(name="worker_frage", namespace="chat", mode="read", description="Frage", parameters={}, schema={}),
        CatalogEntry(name="wait_until", namespace="worker", mode="read", description="Warten", parameters={}, schema={}),
    ]
    out = cm_tools.execute_code_mode_script(
        db_factory=lambda: None,
        user_id=1,
        conversation_id="c-1",
        run_id="r-3",
        code="result = 1",
        catalog=catalog,
        rolle="worker",
    )
    assert out.ok is True
    assert out.result["r1"]["ok"] is True
    assert out.result["r1"]["status"] == "pending_user_question"
    assert out.result["r2"]["ok"] is False
    assert out.result["r2"]["status"] == "already_parking"
    assert len(out.pending_questions) == 1
    assert out.pending_wake is None


def test_worker_ask_user_rejected_immediately_in_code_mode(monkeypatch):
    def fake_sandbox(*, code, on_rpc, timeout_seconds):
        r = on_rpc(
            "tool.call",
            {"name": "ask_user", "arguments": {"question": "Darf ich?", "options": [{"label": "Ja"}]}},
        )
        return {"ok": True, "result": r, "stdout": ""}

    monkeypatch.setattr(cm_tools, "run_sandboxed_code", fake_sandbox)
    catalog = [CatalogEntry(name="ask_user", namespace="chat", mode="read", description="Frage", parameters={}, schema={})]
    out = cm_tools.execute_code_mode_script(
        db_factory=lambda: None,
        user_id=1,
        conversation_id="c-2",
        run_id="r-4",
        code="result = 1",
        catalog=catalog,
        rolle="worker",
    )
    assert out.result["ok"] is False
    assert out.pending_questions == []


def test_desktop_prevalidation_blocks_attachments_and_non_vision_screenshot(monkeypatch):
    def fake_sandbox(*, code, on_rpc, timeout_seconds):
        r1 = on_rpc("tool.call", {"name": "desktop_system", "arguments": {"aktion": "bildschirm"}})
        return {"ok": True, "result": r1, "stdout": ""}

    monkeypatch.setattr(cm_tools, "run_sandboxed_code", fake_sandbox)
    catalog = [
        CatalogEntry(name="desktop_system", namespace="desktop", mode="read", description="System", parameters={}, schema={})
    ]
    out_att = cm_tools.execute_code_mode_script(
        db_factory=lambda: None,
        user_id=1,
        conversation_id="c-3",
        run_id="r-5",
        code="result = 1",
        catalog=catalog,
        herkunft="desktop",
        hat_anhaenge=True,
        desktop_absicht=False,
    )
    assert out_att.result["ok"] is False
    assert out_att.pending_desktop_calls == []

    out_novis = cm_tools.execute_code_mode_script(
        db_factory=lambda: None,
        user_id=1,
        conversation_id="c-4",
        run_id="r-6",
        code="result = 1",
        catalog=catalog,
        herkunft="desktop",
        sieht=False,
    )
    assert out_novis.result["ok"] is False
    assert out_novis.pending_desktop_calls == []


def test_desktop_behandeln_skips_round_count_and_synthetic_messages():
    usage = StreamUsage()
    usage.tool_calls = [types.SimpleNamespace(id="cm_desk_1", name="desktop_screenshot", arguments={})]
    messages: list[dict] = []
    zustand = {"rounds": 2, "hat_anhaenge": True, "desktop_absicht": False}

    frist, budget = interactions._desktop_behandeln(
        current_usage=usage,
        run_id="r-7",
        user_id=1,
        herkunft="desktop",
        provider_messages=messages,
        zustand=zustand,
        rundentext="",
        rundendeckel=10,
        count_round=False,
        append_messages=False,
    )
    assert frist is None and budget is False
    assert zustand["rounds"] == 2
    assert messages == []
