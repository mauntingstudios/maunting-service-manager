"""Tests fuer Teil B: Kaputte oder unbekannte Tool-Aufrufe brechen den Lauf nicht ab.

Prueft alle vier Provider-Adapter (OpenAI-kompatibel, OpenAI Responses HTTP,
Anthropic Messages, OpenAI Responses WebSocket) sowie die Engine-Tool-Schleife:
- unbekanntes Werkzeug -> AI_TOOL_UNKNOWN an das Modell, Lauf endet mit Textantwort
- Tool-Call ohne Namen -> AI_TOOL_INVALID_CALL an das Modell, Lauf endet mit Textantwort
- kaputtes JSON / Nicht-Objekt-Argumente -> AI_TOOL_INVALID_ARGUMENTS, Lauf endet mit Textantwort
- vereinzelter kaputter SSE-Frame wird uebersprungen; komplett unbrauchbarer Stream bleibt AI_PROVIDER_PROTOCOL_ERROR.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import AiConversation, AiMessage, AiProvider, AiRun, Role, RolePermission, User
from services import ai_run_broker, ai_stream_service
from services.ai_limit_service import LIMIT_FIELDS, set_role_limit
from services.anthropic_messages_adapter import stream_messages
from services.openai_compatible_adapter import (
    AiProviderRequestError,
    ProviderToolCall,
    StreamChunk,
    StreamUsage,
    stream_chat_completion,
)
from services.openai_responses_adapter import stream_responses_http
from services.openai_responses_websocket import OpenAiResponsesWsSession
from services.role_service import set_user_roles


# ── Hilfsmittel fuer Adapter-Streams ─────────────────────────────────────────


class _FakeStreamResponse:
    def __init__(self, body: bytes, status_code: int = 200) -> None:
        self._body = body
        self.status_code = status_code
        self.headers: dict[str, str] = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def aiter_text(self):
        yield self._body.decode("utf-8")

    async def aread(self):
        return self._body


class _FakeHttpClient:
    def __init__(self, body: bytes, status_code: int = 200) -> None:
        self._body = body
        self._status_code = status_code

    def stream(self, method: str, url, **kwargs):
        del method, url, kwargs
        return _FakeStreamResponse(self._body, self._status_code)


def _sse_lines(*lines: str) -> bytes:
    return "".join(f"data: {line}\n\n" for line in lines).encode("utf-8")


def _provider(kind: str, model: str = "test-model"):
    return SimpleNamespace(
        id=1,
        name="Test",
        provider_kind=kind,
        base_url=None,
        resource_name=None,
        default_model=model,
        requires_api_key=False,
        extra_headers_json=None,
    )


# ── 1. OpenAI-kompatibler Adapter ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_openai_compatible_marks_nameless_and_broken_tool_calls() -> None:
    body = _sse_lines(
        json.dumps({
            "choices": [{
                "delta": {
                    "tool_calls": [
                        {"index": 0, "id": "call_noname", "function": {"name": "", "arguments": "{}"}},
                        {"index": 1, "id": "call_badjson", "function": {"name": "read_monitoring_overview", "arguments": "{kaputt"}},
                        {"index": 2, "id": "call_list", "function": {"name": "read_monitoring_overview", "arguments": "[1,2]"}},
                    ]
                },
                "finish_reason": "tool_calls",
            }]
        }),
        "[DONE]",
    )
    usage = StreamUsage()
    chunks = [
        c
        async for c in stream_chat_completion(
            _FakeHttpClient(body),
            provider=_provider("openrouter"),
            api_key="sk-test",
            messages=[{"role": "user", "content": "hi"}],
            usage=usage,
        )
    ]
    assert [c for c in chunks if c.kind == "tool_ready"] == []
    assert [(tc.id, tc.name, tc.parse_error, tc.arguments) for tc in usage.tool_calls] == [
        ("call_noname", "", "missing_name", {}),
        ("call_badjson", "read_monitoring_overview", "invalid_json", {}),
        ("call_list", "read_monitoring_overview", "arguments_not_object", {}),
    ]


@pytest.mark.asyncio
async def test_openai_compatible_skips_isolated_corrupt_sse_frame_and_fails_on_unusable_stream() -> None:
    usable_body = _sse_lines(
        "{kaputter-frame",
        json.dumps({"choices": [{"delta": {"content": "Antwort ok"}, "finish_reason": None}]}),
        "[DONE]",
    )
    usage = StreamUsage()
    chunks = [
        c
        async for c in stream_chat_completion(
            _FakeHttpClient(usable_body),
            provider=_provider("openrouter"),
            api_key="sk-test",
            messages=[{"role": "user", "content": "hi"}],
            usage=usage,
        )
    ]
    assert "".join(c.text for c in chunks if c.kind == "content") == "Antwort ok"

    unusable_body = _sse_lines("{kaputt-1", "{kaputt-2", "[DONE]")
    with pytest.raises(AiProviderRequestError) as err:
        async for _ in stream_chat_completion(
            _FakeHttpClient(unusable_body),
            provider=_provider("openrouter"),
            api_key="sk-test",
            messages=[{"role": "user", "content": "hi"}],
            usage=StreamUsage(),
        ):
            pass
    assert err.value.code == "AI_PROVIDER_PROTOCOL_ERROR"


# ── 2. OpenAI Responses HTTP Adapter ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_openai_responses_http_marks_malformed_tool_calls_and_tolerates_single_bad_frame() -> None:
    body = _sse_lines(
        "{kaputter-frame",
        json.dumps({
            "type": "response.output_item.done",
            "item": {"id": "fc_1", "type": "function_call", "call_id": "c_noname", "name": "", "arguments": "{}"},
        }),
        json.dumps({
            "type": "response.output_item.done",
            "item": {"id": "fc_2", "type": "function_call", "call_id": "c_list", "name": "t", "arguments": '"text"'},
        }),
        json.dumps({"type": "response.completed", "response": {"usage": {}}}),
    )
    usage = StreamUsage()
    chunks = [
        c
        async for c in stream_responses_http(
            _FakeHttpClient(body),
            provider=_provider("openai", "gpt-5"),
            api_key="sk-test",
            messages=[{"role": "user", "content": "hi"}],
            usage=usage,
        )
    ]
    assert [c for c in chunks if c.kind == "tool_ready"] == []
    assert [(tc.id, tc.parse_error) for tc in usage.tool_calls] == [
        ("c_noname", "missing_name"),
        ("c_list", "arguments_not_object"),
    ]


# ── 3. Anthropic Messages Adapter ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_anthropic_messages_marks_malformed_tool_calls_and_rejects_unusable_stream() -> None:
    body = _sse_lines(
        json.dumps({"type": "message_start", "message": {"usage": {"input_tokens": 5}}}),
        "{kaputter-frame",
        json.dumps({"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "tu_1", "name": ""}}),
        json.dumps({"type": "content_block_stop", "index": 0}),
        json.dumps({"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tu_2", "name": "t"}}),
        json.dumps({"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{kaputt"}}),
        json.dumps({"type": "content_block_stop", "index": 1}),
        json.dumps({"type": "message_stop"}),
    )
    usage = StreamUsage()
    chunks = [
        c
        async for c in stream_messages(
            _FakeHttpClient(body),
            provider=_provider("anthropic", "claude-sonnet-4-6"),
            api_key="sk-test",
            messages=[{"role": "user", "content": "hi"}],
            usage=usage,
        )
    ]
    assert [c for c in chunks if c.kind == "tool_ready"] == []
    assert [(tc.id, tc.parse_error) for tc in usage.tool_calls] == [
        ("tu_1", "missing_name"),
        ("tu_2", "invalid_json"),
    ]

    unusable = _sse_lines("{kaputt-1")
    with pytest.raises(AiProviderRequestError) as err:
        async for _ in stream_messages(
            _FakeHttpClient(unusable),
            provider=_provider("anthropic", "claude-sonnet-4-6"),
            api_key="sk-test",
            messages=[{"role": "user", "content": "hi"}],
            usage=StreamUsage(),
        ):
            pass
    assert err.value.code == "AI_PROVIDER_PROTOCOL_ERROR"


# ── 4. OpenAI Responses WebSocket Adapter ────────────────────────────────────


class _FakeWs:
    def __init__(self, frames: list[str]) -> None:
        self._frames = list(frames)
        self.sent: list[str] = []

    async def send(self, msg: str) -> None:
        self.sent.append(msg)

    async def recv(self) -> str:
        return self._frames.pop(0)

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_openai_responses_ws_marks_malformed_tool_calls() -> None:
    session = OpenAiResponsesWsSession("https://api.openai.com/v1", "sk-test")
    fake_ws = _FakeWs([
        "{kaputter-ws-frame",
        json.dumps({
            "type": "response.output_item.done",
            "item": {"id": "fc_1", "type": "function_call", "call_id": "ws_bad", "name": "t", "arguments": "{kaputt"},
        }),
        json.dumps({"type": "response.completed", "response": {"id": "resp_1", "usage": {}}}),
    ])
    session._ws = fake_ws

    async def _noop_connect():
        return None

    session.connect = _noop_connect  # type: ignore[method-assign]
    usage = StreamUsage()
    chunks = [c async for c in session.stream_turn({"model": "gpt-5"}, usage)]
    assert [c for c in chunks if c.kind == "tool_ready"] == []
    assert len(usage.tool_calls) == 1
    assert usage.tool_calls[0].id == "ws_bad"
    assert usage.tool_calls[0].parse_error == "invalid_json"


# ── 5. Engine-Tool-Loop End-to-End ───────────────────────────────────────────


def _setup_engine_user(db: Session) -> tuple[User, AiProvider, AiConversation]:
    tag = uuid4().hex[:8]
    user = User(
        username=f"mal_{tag}",
        email=f"mal_{tag}@example.com",
        password_hash="not-used",
        is_owner=False,
        is_active=True,
    )
    db.add(user)
    db.flush()
    role = Role(name=f"mal-role-{tag}", is_system=False)
    db.add(role)
    db.flush()
    db.add(RolePermission(role_id=role.id, permission_key="ai.chat.use"))
    set_role_limit(db, role.id, {field: None for field in LIMIT_FIELDS})
    db.commit()
    set_user_roles(db, user, [role.id])

    provider = AiProvider(
        name=f"MalProvider-{tag}",
        provider_kind="openrouter",
        default_model="model-a",
        enabled=True,
        requires_api_key=False,
    )
    db.add(provider)
    db.commit()
    db.refresh(provider)

    conv = AiConversation(id=str(uuid4()), user_id=user.id, title="Malformed")
    db.add(conv)
    db.commit()
    return user, provider, conv


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_call,expected_code",
    [
        (
            ProviderToolCall(id="c_unk", name="create_monitoring_incident_nonexistent", arguments={}),
            "AI_TOOL_UNKNOWN",
        ),
        (
            ProviderToolCall(id="c_noname", name="", arguments={}, parse_error="missing_name"),
            "AI_TOOL_INVALID_CALL",
        ),
        (
            ProviderToolCall(
                id="c_badjson",
                name="propose_monitoring_incident",
                arguments={},
                parse_error="invalid_json",
            ),
            "AI_TOOL_INVALID_ARGUMENTS",
        ),
        (
            ProviderToolCall(
                id="c_notobj",
                name="propose_monitoring_incident",
                arguments={},
                parse_error="arguments_not_object",
            ),
            "AI_TOOL_INVALID_ARGUMENTS",
        ),
    ],
)
async def test_engine_recovers_from_unknown_and_malformed_tool_calls(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    bad_call: ProviderToolCall,
    expected_code: str,
) -> None:
    user, provider, conv = _setup_engine_user(db)
    seen_rounds: list[list[dict]] = []
    state = {"round": 0}

    async def fake_stream(
        _client, *, provider, api_key, messages, usage: StreamUsage, **kwargs
    ):
        del provider, api_key, kwargs
        seen_rounds.append([dict(m) for m in messages])
        idx = state["round"]
        state["round"] += 1
        usage.total_tokens = 12
        if idx == 0:
            usage.tool_calls = [bad_call]
            return
        yield StreamChunk("content", "Alles klar, ich antworte direkt im Text.")

    monkeypatch.setattr(ai_stream_service, "stream_chat_completion", fake_stream)

    run, fehler = ai_stream_service.lauf_beginnen(
        db,
        user=user,
        conversation=conv,
        provider=provider,
        request_id=uuid4(),
        content="Bitte lege einen Vorfall an.",
        reasoning=False,
    )
    assert fehler is None and run is not None
    ai_run_broker.eroeffnen(run.id)
    await ai_stream_service.segment_ausfuehren(run.id, client=object())

    db.expire_all()
    refreshed_run = db.get(AiRun, run.id)
    assert refreshed_run is not None
    assert refreshed_run.status == "completed"
    assert refreshed_run.stop_reason == "done"

    # Zweite Runde hat den Tool-Fehler mit genau dem erwarteten Code bekommen.
    assert len(seen_rounds) == 2
    tool_replies = [m for m in seen_rounds[1] if m.get("role") == "tool"]
    assert len(tool_replies) == 1
    assert tool_replies[0]["tool_call_id"] == bad_call.id
    payload = json.loads(tool_replies[0]["content"])
    assert payload["error"] == expected_code

    # Bei leerem Namen steht in der Assistentennachricht ein gueltiger Ersatzname.
    if bad_call.parse_error == "missing_name":
        assistant_calls = [
            m for m in seen_rounds[1] if m.get("role") == "assistant" and m.get("tool_calls")
        ]
        assert assistant_calls[-1]["tool_calls"][0]["function"]["name"] == "invalid_tool_call"

    # Endgueltige Textantwort wurde im Verlauf gespeichert.
    last_msg = (
        db.query(AiMessage)
        .filter(AiMessage.conversation_id == conv.id, AiMessage.role == "assistant")
        .order_by(AiMessage.created_at.desc())
        .first()
    )
    assert last_msg is not None
    assert "Alles klar, ich antworte direkt im Text." in (last_msg.content or "")


# ── 6. Obergrenze bei wiederholten kaputten Tool-Runden (Fund 5) ─────────────


@pytest.mark.asyncio
async def test_engine_stops_after_repeated_malformed_tool_rounds_at_round_budget(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wiederholte kaputte Tool-Runden muessen am Rundenbudget sauber enden."""
    user, provider, conv = _setup_engine_user(db)
    seen_choices: list[object] = []

    async def fake_stream(
        _client, *, provider, api_key, messages, usage: StreamUsage, tool_choice=None, **kwargs
    ):
        del provider, api_key, messages, kwargs
        seen_choices.append(tool_choice)
        usage.total_tokens = 10
        if tool_choice == "none":
            yield StreamChunk("content", "Schlussantwort nach Rundenlimit.")
            return
        usage.tool_calls = [
            ProviderToolCall(
                id=f"c_bad_{len(seen_choices)}",
                name="propose_monitoring_incident",
                arguments={},
                parse_error="invalid_json",
            )
        ]

    monkeypatch.setattr(ai_stream_service, "stream_chat_completion", fake_stream)
    monkeypatch.setattr("services.ai_stream.lifecycle.MAX_TOOL_ROUNDS", 3, raising=False)
    monkeypatch.setattr("services.ai_stream.engine.MAX_TOOL_ROUNDS", 3, raising=False)
    monkeypatch.setattr("services.ai_stream.types.MAX_TOOL_ROUNDS", 3, raising=False)
    monkeypatch.setattr("services.ai_worker_limits.leserunden_je_lauf", lambda: 3)
    monkeypatch.setattr("services.ai_worker_limits.schreibrunden_je_lauf", lambda: 3)

    run, fehler = ai_stream_service.lauf_beginnen(
        db,
        user=user,
        conversation=conv,
        provider=provider,
        request_id=uuid4(),
        content="Bitte lege einen Vorfall an.",
        reasoning=False,
    )
    assert fehler is None and run is not None
    ai_run_broker.eroeffnen(run.id)
    await ai_stream_service.segment_ausfuehren(run.id, client=object())

    db.expire_all()
    refreshed_run = db.get(AiRun, run.id)
    assert refreshed_run is not None
    assert refreshed_run.status == "completed"
    # Nach Erreichen des Budgets wird die Schlussrunde mit tool_choice="none" erzwungen.
    assert seen_choices[-1] == "none"
    assert len(seen_choices) <= 25


# ── 7. Ueberschreiten von MAX_CORRUPT_SSE_FRAMES (Fund 5) ────────────────────


@pytest.mark.asyncio
async def test_adapters_fail_when_exceeding_max_corrupt_sse_frames() -> None:
    """Mehr als MAX_CORRUPT_SSE_FRAMES kaputte Frames brechen auch mit gueltigen Frames ab."""
    from services.openai_compatible_adapter import MAX_CORRUPT_SSE_FRAMES

    bad = ["{kaputt"] * (MAX_CORRUPT_SSE_FRAMES + 1)

    # OpenAI-kompatibel
    compat_body = _sse_lines(
        json.dumps({"choices": [{"delta": {"content": "ok"}, "finish_reason": None}]}),
        *bad,
        "[DONE]",
    )
    with pytest.raises(AiProviderRequestError) as err1:
        async for _ in stream_chat_completion(
            _FakeHttpClient(compat_body),
            provider=_provider("openrouter"),
            api_key="sk-test",
            messages=[{"role": "user", "content": "hi"}],
            usage=StreamUsage(),
        ):
            pass
    assert err1.value.code == "AI_PROVIDER_PROTOCOL_ERROR"

    # OpenAI Responses HTTP
    resp_body = _sse_lines(
        json.dumps({"type": "response.output_text.delta", "delta": "ok"}),
        *bad,
        json.dumps({"type": "response.completed", "response": {"usage": {}}}),
    )
    with pytest.raises(AiProviderRequestError) as err2:
        async for _ in stream_responses_http(
            _FakeHttpClient(resp_body),
            provider=_provider("openai", "gpt-5"),
            api_key="sk-test",
            messages=[{"role": "user", "content": "hi"}],
            usage=StreamUsage(),
        ):
            pass
    assert err2.value.code == "AI_PROVIDER_PROTOCOL_ERROR"

    # Anthropic Messages
    anth_body = _sse_lines(
        json.dumps({"type": "message_start", "message": {"usage": {"input_tokens": 5}}}),
        *bad,
        json.dumps({"type": "message_stop"}),
    )
    with pytest.raises(AiProviderRequestError) as err3:
        async for _ in stream_messages(
            _FakeHttpClient(anth_body),
            provider=_provider("anthropic", "claude-sonnet-4-6"),
            api_key="sk-test",
            messages=[{"role": "user", "content": "hi"}],
            usage=StreamUsage(),
        ):
            pass
    assert err3.value.code == "AI_PROVIDER_PROTOCOL_ERROR"

    # OpenAI Responses WebSocket
    session = OpenAiResponsesWsSession("https://api.openai.com/v1", "sk-test")
    session._ws = _FakeWs([
        json.dumps({"type": "response.output_text.delta", "delta": "ok"}),
        *bad,
        json.dumps({"type": "response.completed", "response": {"id": "resp_1", "usage": {}}}),
    ])

    async def _noop_connect():
        return None

    session.connect = _noop_connect  # type: ignore[method-assign]
    with pytest.raises(AiProviderRequestError) as err4:
        async for _ in session.stream_turn({"model": "gpt-5"}, StreamUsage()):
            pass
    assert err4.value.code == "AI_PROVIDER_PROTOCOL_ERROR"


# ── 8. Direkte Nutzer von stream_chat_completion/_formular (Fund 1) ──────────


@pytest.mark.asyncio
async def test_gedaechtnis_schreiber_treats_parse_error_as_failure_and_keeps_mark(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kaputtes Tool-JSON im Gedächtnis-Schreiber: kein Erfolg, Marke bleibt, gescheitert=True."""
    from services import ai_gedaechtnis_schreiber

    user, provider, _ = _setup_engine_user(db)
    billed: list[bool] = []
    mark_advanced = {"called": False}

    vorb = SimpleNamespace(
        request_id=uuid4(),
        provider=provider,
        api_key=None,
        modell=provider.default_model,
        messages=[{"role": "user", "content": "Test"}],
        preise=(None, None, None),
        eingabe=10,
        bereiche={},
        kandidaten={},
    )

    async def fake_stream(
        _client, *, provider, api_key, messages, usage: StreamUsage, **kwargs
    ):
        del provider, api_key, messages, kwargs
        usage.tool_calls = [
            ProviderToolCall(
                id="call_mem_bad",
                name=ai_gedaechtnis_schreiber.WERKZEUG_NAME,
                arguments={},
                parse_error="invalid_json",
            )
        ]
        if False:
            yield StreamChunk("content", "")

    def fake_abrechnen(
        _db, _request_id, _usage, _aufruf, *, gescheitert: bool, **kwargs
    ) -> None:
        del kwargs
        billed.append(gescheitert)

    monkeypatch.setattr(ai_gedaechtnis_schreiber, "_vorbereiten", lambda *_a, **_kw: vorb)
    monkeypatch.setattr(ai_gedaechtnis_schreiber, "stream_chat_completion", fake_stream)
    monkeypatch.setattr(ai_gedaechtnis_schreiber, "_abrechnen", fake_abrechnen)

    from datetime import datetime, timezone

    auftrag = ai_gedaechtnis_schreiber.Auftrag(
        user_id=user.id,
        provider_id=provider.id,
        zeilen=(),
        seit=datetime.now(timezone.utc),
    )
    ergebnis = await ai_gedaechtnis_schreiber.schreiben(
        auftrag,
        abschluss=lambda _db, _erg: mark_advanced.__setitem__("called", True),
    )
    assert ergebnis.status == "fehler"
    assert billed == [True]
    assert mark_advanced["called"] is False


@pytest.mark.asyncio
async def test_gedaechtnis_pflege_treats_parse_error_as_failure(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kaputtes Tool-JSON in der Gedächtnis-Pflege zaehlt als Fehler ohne Abschluss."""
    from services import ai_gedaechtnis_pflege, ai_gedaechtnis_schreiber

    user, provider, _ = _setup_engine_user(db)
    billed: list[bool] = []
    closed = {"called": False}

    vorb = SimpleNamespace(
        request_id=uuid4(),
        zahler_id=user.id,
        provider=provider,
        api_key=None,
        modell=provider.default_model,
        messages=[{"role": "user", "content": "Pflege"}],
        preise=(None, None, None),
        eingabe=10,
        posten=[],
        bis=None,
    )

    async def fake_stream(
        _client, *, provider, api_key, messages, usage: StreamUsage, **kwargs
    ):
        del provider, api_key, messages, kwargs
        usage.tool_calls = [
            ProviderToolCall(
                id="call_pflege_bad",
                name=ai_gedaechtnis_pflege.WERKZEUG["function"]["name"],
                arguments={},
                parse_error="invalid_json",
            )
        ]
        if False:
            yield StreamChunk("content", "")

    def fake_abrechnen(
        _db, _request_id, _usage, _aufruf, *, gescheitert: bool, **kwargs
    ) -> None:
        del kwargs
        billed.append(gescheitert)

    monkeypatch.setattr(ai_gedaechtnis_pflege, "_vorbereiten", lambda *_a, **_kw: vorb)
    monkeypatch.setattr(ai_gedaechtnis_schreiber, "stream_chat_completion", fake_stream)
    monkeypatch.setattr(ai_gedaechtnis_schreiber, "_abrechnen", fake_abrechnen)
    monkeypatch.setattr(
        ai_gedaechtnis_pflege,
        "_abschliessen",
        lambda *_a, **_kw: closed.__setitem__("called", True),
    )

    res = await ai_gedaechtnis_pflege._lauf(f"user:{user.id}", 0)
    assert res.status == "fehler"
    assert billed == [True]
    assert closed["called"] is False


@pytest.mark.asyncio
async def test_ai_mail_text_treats_parse_error_as_failure(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kaputtes Tool-JSON in ai_mail_text rechnet als Fehler ab und gibt None zurueck."""
    from services import ai_mail_text

    user, provider, _ = _setup_engine_user(db)
    billed: list[bool] = []

    async def fake_stream(
        _client, *, provider, api_key, messages, usage: StreamUsage, **kwargs
    ):
        del provider, api_key, messages, kwargs
        usage.tool_calls = [
            ProviderToolCall(
                id="call_mail_bad",
                name=ai_mail_text.WERKZEUG_NAME,
                arguments={},
                parse_error="invalid_json",
            )
        ]
        if False:
            yield StreamChunk("content", "")

    monkeypatch.setattr(ai_mail_text, "stream_chat_completion", fake_stream)
    monkeypatch.setattr(
        ai_mail_text,
        "_vorbereiten",
        lambda *_a, **_kw: (provider, None, [{"role": "user", "content": "Test"}], uuid4(), 10),
    )
    monkeypatch.setattr(
        ai_mail_text,
        "_abrechnen",
        lambda _rid, _prov, _usage, _est, *, gescheitert: billed.append(gescheitert),
    )

    res = await ai_mail_text.verfassen(
        user_id=user.id,
        anlass="test",
        fakten="Server laeuft.",
        client=object(),
    )
    assert res is None
    assert billed == [True]
