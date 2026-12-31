"""Tests fuer Code-Mode-Schleifenlimits (ai_worker_limits) und Katalog-Filter."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from services import ai_worker_limits
from services.code_mode import catalog as cm_catalog
from services.code_mode import tools as cm_tools


def _fake_db_factory():
    class _FakeDb:
        def get(self, _model, _uid):
            return SimpleNamespace(id=1, is_active=True)

        def rollback(self):
            pass

        def commit(self):
            pass

    @contextmanager
    def _ctx():
        yield _FakeDb()

    return _ctx


def _make_entry(name: str, mode: str = "read") -> cm_catalog.CatalogEntry:
    return cm_catalog.CatalogEntry(
        name=name,
        namespace="server",
        mode=mode,
        description=f"Test tool {name}",
        parameters={"type": "object", "properties": {}},
        schema={"type": "function", "function": {"name": name, "parameters": {"type": "object", "properties": {}}}},
    )


def test_execute_server_action_is_excluded_from_code_mode_catalog(monkeypatch) -> None:
    """Der Voice-Dispatcher `execute_server_action` darf nicht im Code-Mode-Katalog landen."""
    monkeypatch.setattr(
        "services.ai_action_service.provider_tool_definitions",
        lambda: [
            {"type": "function", "function": {"name": "execute_server_action", "description": "voice", "parameters": {"type": "object", "properties": {}}}},
            {"type": "function", "function": {"name": "read_server_status", "description": "status", "parameters": {"type": "object", "properties": {}}}},
        ],
    )
    entries = cm_catalog.build_allowed_catalog(
        db=None,  # type: ignore[arg-type]
        user=SimpleNamespace(id=1),  # type: ignore[arg-type]
        angebotene_werkzeuge=frozenset({"execute_server_action", "read_server_status"}),
    )
    names = {e.name for e in entries}
    assert "execute_server_action" not in names
    assert "read_server_status" in names


def test_code_mode_enforces_operator_max_same_tool_calls_across_rounds(monkeypatch) -> None:
    """Code Mode erzwingt `ai_worker_limits.max_gleiche_aufrufe()` ueber Runden hinweg."""
    monkeypatch.setattr(ai_worker_limits, "max_gleiche_aufrufe", lambda: 2)
    monkeypatch.setattr(ai_worker_limits, "max_polling_aufrufe", lambda: 5)

    real_calls: list[tuple[str, dict]] = []

    def _fake_read_tool(_db, *, user, tool_name, arguments, **_kwargs):
        real_calls.append((tool_name, arguments))
        return {"ok": True, "status": "online"}

    monkeypatch.setattr(cm_tools, "execute_read_tool", _fake_read_tool)

    def _fake_runner(*, code, on_rpc, timeout_seconds):
        res_cfg = on_rpc("tool.call", {"name": "read_config", "arguments": {"server_id": 1, "path": "a.ini"}})
        res_distinct = on_rpc("tool.call", {"name": "read_config", "arguments": {"server_id": 2, "path": "a.ini"}})
        res_plan = on_rpc("tool.call", {"name": "update_plan", "arguments": {"steps": [{"title": "Status pruefen", "status": "in_progress"}]}})
        return {"ok": True, "result": {"status": res_cfg, "distinct": res_distinct, "plan": res_plan}, "stdout": ""}

    monkeypatch.setattr(cm_tools, "run_sandboxed_code", _fake_runner)

    signatures: dict[str, int] = {}
    entries = [_make_entry("read_config")]

    # Runde 1 -> erlaubt
    out1 = cm_tools.execute_code_mode_script(
        db_factory=_fake_db_factory(),
        user_id=1,
        conversation_id="conv-1",
        run_id="run-1",
        code="",
        catalog=entries,
        tool_signatures=signatures,
    )
    assert out1.result["status"]["ok"] is True
    assert out1.result["distinct"]["ok"] is True
    assert out1.result["plan"]["ok"] is True

    # Runde 2 -> erlaubt (prior=1 < 2)
    out2 = cm_tools.execute_code_mode_script(
        db_factory=_fake_db_factory(),
        user_id=1,
        conversation_id="conv-1",
        run_id="run-1",
        code="",
        catalog=entries,
        tool_signatures=signatures,
    )
    assert out2.result["status"]["ok"] is True
    assert out2.result["plan"]["ok"] is True

    # Runde 3 -> blockiert (prior=2 >= 2), update_plan bleibt frei
    out3 = cm_tools.execute_code_mode_script(
        db_factory=_fake_db_factory(),
        user_id=1,
        conversation_id="conv-1",
        run_id="run-1",
        code="",
        catalog=entries,
        tool_signatures=signatures,
    )
    assert out3.result["status"]["ok"] is False
    assert "2 Runden" in out3.result["status"]["error"]
    assert any(c.get("error") == "loop_limit" for c in out3.executed_calls)
    assert out3.result["plan"]["ok"] is True
    assert len(real_calls) == 4  # 2x server 1 + 2x server 2


def test_code_mode_uses_operator_max_polling_aufrufe_for_polling_tools(monkeypatch) -> None:
    """Polling-Werkzeuge nutzen `ai_worker_limits.max_polling_aufrufe()` statt `max_gleiche_aufrufe()`."""
    polling_tool = next(iter(cm_tools.POLLING_WERKZEUGE))
    monkeypatch.setattr(ai_worker_limits, "max_gleiche_aufrufe", lambda: 1)
    monkeypatch.setattr(ai_worker_limits, "max_polling_aufrufe", lambda: 3)

    monkeypatch.setattr(
        cm_tools,
        "execute_read_tool",
        lambda _db, **kwargs: {"ok": True, "tool": kwargs["tool_name"]},
    )

    def _fake_runner(*, code, on_rpc, timeout_seconds):
        res = on_rpc("tool.call", {"name": polling_tool, "arguments": {"id": 42}})
        return {"ok": True, "result": res, "stdout": ""}

    monkeypatch.setattr(cm_tools, "run_sandboxed_code", _fake_runner)

    signatures: dict[str, int] = {}
    entries = [_make_entry(polling_tool)]

    for _ in range(3):
        out = cm_tools.execute_code_mode_script(
            db_factory=_fake_db_factory(),
            user_id=1,
            conversation_id="conv-1",
            run_id="run-1",
            code="",
            catalog=entries,
            tool_signatures=signatures,
        )
        assert out.result["ok"] is True

    # 4. Runde ueberschreitet max_polling_aufrufe=3
    out4 = cm_tools.execute_code_mode_script(
        db_factory=_fake_db_factory(),
        user_id=1,
        conversation_id="conv-1",
        run_id="run-1",
        code="",
        catalog=entries,
        tool_signatures=signatures,
    )
    assert out4.result["ok"] is False
    assert any(c.get("error") == "loop_limit" for c in out4.executed_calls)
