"""Tests fuer den rueckwaertskompatiblen dynamischen Frageblock in `ask_user`."""

from __future__ import annotations

import json
import types

import pytest

from services import ai_action_errors, ai_action_service, ai_context_service, ai_voice_bridge
from services.ai_stream.interactions import _fragen_behandeln
from services.ai_stream.write_tools import _ask_formfehler_messages
from services.openai_compatible_adapter import ProviderToolCall, StreamUsage


def test_question_payload_einzelmodus_bleibt_unveraendert() -> None:
    """Einzelmodus liefert exakt die bekannte Struktur ohne neue Schluessel."""
    payload = ai_action_service.question_payload({
        "question": "Welchen Server meinst du?",
        "options": [
            {"label": "Server A", "hint": "Produktiv"},
            {"label": "Server B"},
        ],
    })

    assert payload == {
        "question": "Welchen Server meinst du?",
        "options": [
            {"label": "Server A", "hint": "Produktiv"},
            {"label": "Server B", "hint": None},
        ],
    }
    assert "questions" not in payload
    assert "allow_free_text" not in payload


def test_question_payload_blockmodus_positiv_und_redaktion() -> None:
    """Blockmodus prueft 2-4 Unterfragen, multi_select, Hints, allow_free_text und schwaerzt Secrets."""
    payload = ai_action_service.question_payload({
        "question": "Zur Eingrenzung deiner Kopfhoerer-Suche:",
        "allow_free_text": False,
        "questions": [
            {
                "id": "bauform",
                "question": "Welche Bauform? (api_key=sk-abcdefghijklmnopqrstuvwxyz012345)",
                "multi_select": False,
                "options": [
                    {"label": "Over-Ear", "hint": "umschliessend"},
                    {"label": "In-Ear"},
                ],
            },
            {
                "id": "funktionen",
                "question": "Welche Funktionen sind wichtig?",
                "multi_select": True,
                "options": [
                    {"label": "ANC", "hint": "Geräuschunterdrückung"},
                    {"label": "Multipoint", "hint": "api_key=sk-abcdefghijklmnopqrstuvwxyz012345"},
                    {"label": "Transparenz"},
                    {"label": "Lange Akkulaufzeit"},
                    {"label": "Kabelbetrieb"},
                ],
            },
        ],
    })

    assert payload["question"] == "Zur Eingrenzung deiner Kopfhoerer-Suche:"
    assert payload["options"] == []
    assert payload["allow_free_text"] is False
    assert len(payload["questions"]) == 2
    assert "sk-abcdefghijklmnopqrstuvwxyz012345" not in payload["questions"][0]["question"]
    assert "sk-abcdefghijklmnopqrstuvwxyz012345" not in (payload["questions"][1]["options"][1]["hint"] or "")
    assert payload["questions"][1]["multi_select"] is True
    assert len(payload["questions"][1]["options"]) == 5


@pytest.mark.parametrize(
    "bad_args",
    [
        # Mischung options + questions
        {
            "question": "Titel",
            "options": [{"label": "A"}, {"label": "B"}],
            "questions": [
                {"id": "q1", "question": "F1", "options": [{"label": "X"}, {"label": "Y"}]},
                {"id": "q2", "question": "F2", "options": [{"label": "U"}, {"label": "V"}]},
            ],
        },
        # Weniger als 2 Unterfragen
        {
            "question": "Titel",
            "questions": [
                {"id": "q1", "question": "F1", "options": [{"label": "X"}, {"label": "Y"}]},
            ],
        },
        # Mehr als 4 Unterfragen
        {
            "question": "Titel",
            "questions": [
                {"id": f"q{i}", "question": f"F{i}", "options": [{"label": "X"}, {"label": "Y"}]}
                for i in range(5)
            ],
        },
        # Weniger als 2 Optionen in Unterfrage
        {
            "question": "Titel",
            "questions": [
                {"id": "q1", "question": "F1", "options": [{"label": "X"}]},
                {"id": "q2", "question": "F2", "options": [{"label": "U"}, {"label": "V"}]},
            ],
        },
        # Mehr als 5 Optionen in Unterfrage
        {
            "question": "Titel",
            "questions": [
                {"id": "q1", "question": "F1", "options": [{"label": f"O{i}"} for i in range(6)]},
                {"id": "q2", "question": "F2", "options": [{"label": "U"}, {"label": "V"}]},
            ],
        },
        # Doppelte IDs
        {
            "question": "Titel",
            "questions": [
                {"id": "gleich", "question": "F1", "options": [{"label": "X"}, {"label": "Y"}]},
                {"id": "gleich", "question": "F2", "options": [{"label": "U"}, {"label": "V"}]},
            ],
        },
        # Doppelte Options-Labels
        {
            "question": "Titel",
            "questions": [
                {"id": "q1", "question": "F1", "options": [{"label": "X"}, {"label": "X"}]},
                {"id": "q2", "question": "F2", "options": [{"label": "U"}, {"label": "V"}]},
            ],
        },
        # Ungueltiges allow_free_text
        {
            "question": "Titel",
            "allow_free_text": "ja",
            "questions": [
                {"id": "q1", "question": "F1", "options": [{"label": "X"}, {"label": "Y"}]},
                {"id": "q2", "question": "F2", "options": [{"label": "U"}, {"label": "V"}]},
            ],
        },
        # Ungueltiges multi_select
        {
            "question": "Titel",
            "questions": [
                {"id": "q1", "question": "F1", "multi_select": "true", "options": [{"label": "X"}, {"label": "Y"}]},
                {"id": "q2", "question": "F2", "options": [{"label": "U"}, {"label": "V"}]},
            ],
        },
        # Unbekannter Top-Level-Key
        {
            "question": "Titel",
            "extra": 1,
            "options": [{"label": "A"}, {"label": "B"}],
        },
        # Beide Felder leer
        {
            "question": "Titel",
            "options": [],
            "questions": [],
        },
    ],
)
def test_question_payload_blockmodus_negativ(bad_args: dict) -> None:
    with pytest.raises(ai_action_errors.AiActionValidationError):
        ai_action_service.question_payload(bad_args)


def test_question_payload_einzelmodus_akzeptiert_leeres_questions_array() -> None:
    """Ein leeres `questions: []` neben `options` bricht den Einzelmodus nicht."""
    payload = ai_action_service.question_payload({
        "question": "Welchen Server meinst du?",
        "options": [{"label": "A"}, {"label": "B"}],
        "questions": [],
    })
    assert payload == {
        "question": "Welchen Server meinst du?",
        "options": [
            {"label": "A", "hint": None},
            {"label": "B", "hint": None},
        ],
    }


def test_ask_formfehler_messages_nennt_einzel_und_blockmodus() -> None:
    """AI_ASK_INVALID erklaert dem Modell sowohl `options` als auch `questions`."""
    nachrichten = _ask_formfehler_messages(
        [ProviderToolCall(id="call-1", name="ask_user", arguments={})],
        "Ein Frageblock braucht zwei bis 4 Unterfragen",
        rundentext="",
    )
    tool_msg = next(m for m in nachrichten if m.get("role") == "tool")
    inhalt = str(tool_msg["content"])
    assert "AI_ASK_INVALID" in inhalt
    assert "options" in inhalt
    assert "questions" in inhalt


def test_guardian_weist_auch_frageblock_ab() -> None:
    """Unbeaufsichtigt bleibt `ask_user` auch mit `questions`-Block blockiert."""
    usage = StreamUsage(
        tool_calls=[
            ProviderToolCall(
                id="q-block",
                name="ask_user",
                arguments={
                    "question": "Welche Optionen?",
                    "questions": [
                        {"id": "a", "question": "F1", "options": [{"label": "1"}, {"label": "2"}]},
                        {"id": "b", "question": "F2", "options": [{"label": "3"}, {"label": "4"}]},
                    ],
                },
            )
        ]
    )
    provider_messages: list[dict] = []
    zustand = {"tool_rounds": 0}

    ergebnis = _fragen_behandeln(
        current_usage=usage,
        unbeaufsichtigt=True,
        run_id="guardian-run-1",
        provider_messages=provider_messages,
        zustand=zustand,
        rundentext="",
    )

    assert ergebnis is not None
    assert ergebnis.signal == "weiter"
    assert any(
        msg.get("role") == "tool" and "AI_GUARDIAN_NO_HUMAN" in str(msg.get("content", ""))
        for msg in provider_messages
    )


def test_context_service_serialisiert_frageblock_und_einzelfrage() -> None:
    """`_message_content_for_provider` bildet sowohl Block- als auch Einzelfragen lesbar ab."""
    block_row = types.SimpleNamespace(
        role="assistant",
        content="Hier ist eine erste Empfehlung.",
        question_json=json.dumps({
            "question": "Zum Verfeinern:",
            "options": [],
            "questions": [
                {
                    "id": "bauform",
                    "question": "Bauform",
                    "multi_select": False,
                    "options": [{"label": "Over-Ear", "hint": "Buegel"}, {"label": "In-Ear", "hint": None}],
                },
                {
                    "id": "features",
                    "question": "Extras",
                    "multi_select": True,
                    "options": [{"label": "ANC", "hint": None}, {"label": "Multipoint", "hint": None}],
                },
            ],
            "allow_free_text": True,
        }),
    )
    rendered_block = ai_context_service._message_content_for_provider(block_row)
    assert "Rueckfrageblock an den Benutzer: Zum Verfeinern:" in rendered_block
    assert "- [bauform] Bauform (Einzelauswahl): Over-Ear (Buegel), In-Ear" in rendered_block
    assert "- [features] Extras (Mehrfachauswahl): ANC, Multipoint" in rendered_block

    single_row = types.SimpleNamespace(
        role="assistant",
        content="",
        question_json=json.dumps({
            "question": "Welche Version?",
            "options": [{"label": "1.20.1", "hint": "stabil"}, {"label": "1.21.4", "hint": None}],
        }),
    )
    rendered_single = ai_context_service._message_content_for_provider(single_row)
    assert "Rueckfrage an den Benutzer: Welche Version?" in rendered_single
    assert "- 1.20.1 (stabil)" in rendered_single


@pytest.mark.asyncio
async def test_voice_bridge_liest_frageblock_vor() -> None:
    """`_frage_vorlesen` formuliert bei Blockfragen eine natuerliche gesprochene Zusammenfassung."""
    ereignisse: list[dict] = []
    gesagt: list[str] = []

    class DummyStimme:
        async def sagen(self, text: str) -> None:
            gesagt.append(text)

    class DummyBruecke(ai_voice_bridge.Sprachbruecke):
        def __init__(self) -> None:
            super().__init__(
                browser=None,  # type: ignore[arg-type]
                user_id=1,
                conversation_id="c1",
                chat_provider_id=1,
                stimm_kind="elevenlabs",
                stimm_adresse="wss://example.invalid/",
                stimm_schluessel="x",
                http_client=None,  # type: ignore[arg-type]
            )

        async def _senden(self, nutzlast: dict) -> None:
            ereignisse.append(nutzlast)

    bruecke = DummyBruecke()
    await bruecke._frage_vorlesen(
        {
            "question": "Womit koennen wir eingrenzen?",
            "options": [],
            "questions": [
                {
                    "id": "bauform",
                    "question": "Welche Bauform",
                    "multi_select": False,
                    "options": [{"label": "Over-Ear"}, {"label": "In-Ear"}],
                },
                {
                    "id": "anc",
                    "question": "Brauchst du ANC",
                    "multi_select": False,
                    "options": [{"label": "Ja"}, {"label": "Nein"}],
                },
            ],
        },
        DummyStimme(),  # type: ignore[arg-type]
    )

    assert len(gesagt) == 1
    assert "Womit koennen wir eingrenzen?" in gesagt[0]
    assert "Welche Bauform" in gesagt[0]
    assert "Over-Ear oder In-Ear?" in gesagt[0]
    assert "Ja oder Nein?" in gesagt[0]
    assert any(e.get("art") == "antworttext" for e in ereignisse)
