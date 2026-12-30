# -*- coding: utf-8 -*-
"""Tests fuer die universelle Agenten-Aufgabenliste (`update_plan`)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from services import ai_prompt, ai_run_broker
from services.ai_stream import engine, lifecycle, read_tools
from services.ai_tool_registry import (
    GEHIRN_TOOLS,
    PLAN_TOOLS,
    VOICE_CONTROL_TOOLS,
    WERKZEUGE,
    docs_kontext_schnitt,
    worker_ausschluss,
)
from services.ai_tools.plan_tools import (
    MAX_PLAN_SCHRITTE,
    MAX_TITEL_ZEICHEN,
    handle_update_plan,
    normalisiere_plan_schritte,
    parse_update_plan_steps,
    plan_modell_antwort,
    plan_zusammenfassung,
)
from services.ai_voice.gemini_live_session import GeminiLiveSitzung
from services.ai_voice.run_output import VoiceRunOutput
from services.openai_compatible_adapter import StreamUsage
from services.tool_selection_port import HOTSET


def test_normalisiere_plan_schritte_kleinmodell_varianten():
    roh = [
        {"title": "Schritt 1: Dateien pruefen", "status": "completed"},
        {"text": "2. Backend anpassen", "status": "running"},
        {"content": "Step 3 - Tests starten", "state": "offen"},
        {"step": "- Fehler behandeln", "status": "error"},
        {"label": "Aufgabe 5: Altlast entfernen", "status": "cancelled"},
        "Einfacher String-Eintrag",
        {"title": "   ", "status": "pending"},
        {"title": "1. 2. Doppelte Nummer", "status": "erledigt"},
        {"title": "x" * 200, "status": "aktiv"},
        {"title": "Per Bool erledigt", "completed": True},
        {"title": "Per done-Flag", "done": True},
    ]

    ergebnis = normalisiere_plan_schritte(roh)

    assert len(ergebnis) == 10
    assert ergebnis[0] == {"title": "Dateien pruefen", "status": "done"}
    assert ergebnis[1] == {"title": "Backend anpassen", "status": "in_progress"}
    assert ergebnis[2] == {"title": "Tests starten", "status": "pending"}
    assert ergebnis[3] == {"title": "Fehler behandeln", "status": "failed"}
    assert ergebnis[4] == {"title": "Altlast entfernen", "status": "skipped"}
    assert ergebnis[5] == {"title": "Einfacher String-Eintrag", "status": "pending"}
    assert ergebnis[6] == {"title": "Doppelte Nummer", "status": "done"}
    assert ergebnis[7]["status"] == "in_progress"
    assert len(ergebnis[7]["title"]) == MAX_TITEL_ZEICHEN
    assert ergebnis[7]["title"].endswith("…")
    assert ergebnis[8] == {"title": "Per Bool erledigt", "status": "done"}
    assert ergebnis[9] == {"title": "Per done-Flag", "status": "done"}


def test_normalisiere_plan_schritte_begrenzt_anzahl_reihenfolge_und_dos():
    assert normalisiere_plan_schritte(None) == []
    assert normalisiere_plan_schritte("kein array") == []
    assert normalisiere_plan_schritte({"steps": []}) == []

    zu_viele = [{"title": f"Punkt {i}", "status": "pending"} for i in range(20)]
    ergebnis = normalisiere_plan_schritte(zu_viele)
    assert len(ergebnis) == MAX_PLAN_SCHRITTE
    assert ergebnis[0]["title"] == "Punkt 0"
    assert ergebnis[-1]["title"] == f"Punkt {MAX_PLAN_SCHRITTE - 1}"

    # DoS-Schutz: sehr langer Prefix-String + riesiges invalides Array
    langer_string = [{"title": "1. " * 5000 + "Ende", "status": "pending"}]
    res_lang = normalisiere_plan_schritte(langer_string)
    assert len(res_lang) == 1
    assert len(res_lang[0]["title"]) <= MAX_TITEL_ZEICHEN

    viele_leere = [None] * 5000 + [{"title": "Spaet", "status": "pending"}]
    assert normalisiere_plan_schritte(viele_leere) == []


def test_parse_update_plan_steps_trennt_leeren_von_fehlern():
    assert parse_update_plan_steps({"steps": []}) == ([], None)
    assert parse_update_plan_steps(
        {"steps": json.dumps([{"title": "JSON-String", "status": "done"}])}
    ) == ([{"title": "JSON-String", "status": "done"}], None)

    for kaputt in (None, {}, {"steps": None}, {"steps": 123}, {"steps": "kein json"}, {"steps": [{}]}):
        schritte, fehler = parse_update_plan_steps(kaputt)
        assert schritte is None
        assert fehler is not None

    fehler_antwort = handle_update_plan(None, None, {"steps": None})
    assert fehler_antwort["ok"] is False
    assert "error" in fehler_antwort

    ok_antwort = handle_update_plan(None, None, {"steps": [{"title": "Pruefen", "status": "done"}]})
    assert ok_antwort["ok"] is True
    assert ok_antwort["steps"] == [{"title": "Pruefen", "status": "done"}]


def test_plan_zusammenfassung_und_modell_antwort():
    schritte = [
        {"title": "Analysieren", "status": "done"},
        {"title": "Umsetzen", "status": "in_progress"},
        {"title": "Pruefen", "status": "pending"},
        {"title": "Uebersprungen", "status": "skipped"},
        {"title": "Fehler", "status": "failed"},
    ]
    zusammen = plan_zusammenfassung(schritte)
    assert zusammen["ok"] is True
    assert zusammen["total"] == 5
    assert zusammen["done"] == 1
    assert zusammen["in_progress"] == 1
    assert zusammen["pending"] == 1
    assert zusammen["skipped"] == 1
    assert zusammen["failed"] == 1
    assert zusammen["steps"] == schritte

    antwort = plan_modell_antwort(schritte)
    assert "steps" not in antwort
    assert antwort["total"] == 5


def test_update_plan_in_allen_kontexten_verfuegbar():
    from services.ai_tools.server_tools import (
        provider_tool_definitions,
        reset_tool_definitions_cache_for_tests,
    )

    reset_tool_definitions_cache_for_tests()
    provider_names = {
        (entry.get("function") or {}).get("name")
        for entry in provider_tool_definitions()
    }
    assert "update_plan" in provider_names
    assert "update_plan" in WERKZEUGE
    assert "update_plan" in PLAN_TOOLS
    assert "update_plan" in GEHIRN_TOOLS
    assert "update_plan" in HOTSET
    assert "update_plan" in docs_kontext_schnitt(False)
    assert "update_plan" in docs_kontext_schnitt(True)
    assert "update_plan" not in worker_ausschluss()
    assert "update_plan" not in VOICE_CONTROL_TOOLS


def test_prompt_enthaelt_arbeitsplan_in_allen_rollen():
    for rolle in ("voll", "gehirn", "worker"):
        prompt = ai_prompt.build(rolle=rolle)
        assert "Aufgabenliste (update_plan):" in prompt
        assert prompt.count("Aufgabenliste (update_plan):") == 1

    docs_prompt = ai_prompt.build(rolle="voll", docs=True)
    assert docs_prompt.count("Aufgabenliste (update_plan):") == 1

    for rolle in ("realtime", "live"):
        prompt = ai_prompt.build(rolle=rolle, gesprochen=True)
        assert prompt.count("Aufgabenliste (update_plan):") == 1


def test_broker_speichert_plan_snapshot_leeren_und_tiefkopie():
    ai_run_broker.zuruecksetzen_fuer_tests()
    run_id = "test-plan-run"
    steps = [
        {"title": "Dateien lesen", "status": "done"},
        {"title": "Aenderung bauen", "status": "in_progress"},
    ]

    ai_run_broker.eroeffnen(run_id)
    ai_run_broker.veroeffentlichen(run_id, "plan", {"steps": steps})

    abo = ai_run_broker.abonnieren(run_id)
    assert abo is not None
    abzug, _queue = abo
    assert abzug.plan == steps
    assert abzug.als_ereignis()["plan"] == steps
    assert abzug.abschnitte == []

    # Tiefkopie schuetzt vor Mutation
    abzug.plan[0]["title"] = "Mutiert"
    assert ai_run_broker.abonnieren(run_id)[0].plan[0]["title"] == "Dateien lesen"

    # Leeren per steps: []
    ai_run_broker.veroeffentlichen(run_id, "plan", {"steps": []})
    assert ai_run_broker.abonnieren(run_id)[0].plan == []

    # Legacy-Snapshot ohne plan-Key + ungueltiges plan
    rekonstruiert = ai_run_broker._abzug_aus_snapshot(run_id, {"status": "running"})
    assert rekonstruiert.plan == []
    rekonstruiert_invalid = ai_run_broker._abzug_aus_snapshot(run_id, {"plan": "kaputt"})
    assert rekonstruiert_invalid.plan == []

    ai_run_broker.zuruecksetzen_fuer_tests()


def test_alle_aufrufe_autonom_erlaubt_fuer_update_plan_ohne_budget():
    plan_call = SimpleNamespace(id="p1", name="update_plan", arguments={"steps": []})
    fake_db = MagicMock()
    fake_db.__enter__.return_value = fake_db
    fake_db.__exit__.return_value = False
    fake_db.get.return_value = SimpleNamespace(id=1, is_active=True)

    with (
        patch.object(engine, "SessionLocal", return_value=fake_db),
        patch("services.ai_autonomy_service.autonomy_allows", return_value=False),
    ):
        assert engine._alle_aufrufe_autonom_erlaubt(1, [plan_call]) is True


def test_runde_filtern_reine_planrunde_verbraucht_kein_rundendeckel():
    plan_call = SimpleNamespace(id="p1", name="update_plan", arguments={"steps": [{"title": "Start", "status": "in_progress"}]})
    usage = StreamUsage()
    usage.tool_calls = [plan_call]
    zustand = {"rounds": 0}
    signaturen: dict[str, int] = {}

    deferred, signal = lifecycle._runde_filtern(
        kinds={"read"},
        current_usage=usage,
        signaturen=signaturen,
        zustand=zustand,
        run_id="r1",
        rundendeckel=1,
    )
    assert deferred == []
    assert signal is None
    assert zustand["rounds"] == 0
    assert zustand["plan_rounds"] == 1


def test_read_tools_unterdrueckt_fruehstart_und_gemischtes_tool_plan():
    plan_call = SimpleNamespace(
        id="c1",
        name="update_plan",
        arguments={"steps": [{"title": "Status pruefen", "status": "in_progress"}]},
    )
    server_call = SimpleNamespace(id="c2", name="list_my_servers", arguments={})

    assert (
        read_tools._fruehstart_lesewerkzeug_erlaubt(
            run_id="r1",
            user_id=1,
            conversation_id="conv1",
            call=plan_call,
            angebotene_werkzeuge=frozenset({"update_plan"}),
        )
        is False
    )

    with patch.object(read_tools.ai_run_broker, "veroeffentlichen") as mocked_pub:
        read_tools._werkzeuge_ansagen("r1", [plan_call])
        mocked_pub.assert_not_called()

        read_tools._werkzeuge_ansagen("r1", [plan_call, server_call])
        mocked_pub.assert_called_once()
        _run, event_name, payload = mocked_pub.call_args.args
        assert event_name == "tool_plan"
        assert [a["tool_name"] for a in payload["aufrufe"]] == ["list_my_servers"]


def test_voice_werkzeug_ausfuehren_laeuft_ohne_bestaetigungskarte_und_mit_fehlerfall():
    call_ok = SimpleNamespace(
        id="vc1",
        name="update_plan",
        arguments={
            "steps": [
                {"title": "Schritt 1: Logs laden", "status": "completed"},
                {"title": "Ursache erklaeren", "status": "running"},
            ]
        },
    )
    call_bad = SimpleNamespace(id="vc2", name="update_plan", arguments={"steps": None})
    fake_user = SimpleNamespace(id=1, is_active=True)
    fake_db = MagicMock()
    fake_db.__enter__.return_value = fake_db
    fake_db.__exit__.return_value = False
    fake_db.get.return_value = fake_user

    with (
        patch.object(read_tools, "SessionLocal", return_value=fake_db),
        patch.object(read_tools, "angebotene_werkzeuge", return_value=frozenset({"update_plan"})),
        patch("services.achievement_service.AchievementService.melde"),
    ):
        wert, fehler, anzeige, vorschlaege = read_tools.voice_werkzeug_ausfuehren(1, call_ok)
        assert fehler is None
        assert vorschlaege == []
        assert wert["ok"] is True
        assert "steps" not in wert
        assert anzeige["tool_name"] == "update_plan"
        assert anzeige["plan_steps"] == [
            {"title": "Logs laden", "status": "done"},
            {"title": "Ursache erklaeren", "status": "in_progress"},
        ]

        wert_bad, fehler_bad, anzeige_bad, vorschlaege_bad = read_tools.voice_werkzeug_ausfuehren(1, call_bad)
        assert wert_bad["ok"] is False
        assert fehler_bad is not None
        assert anzeige_bad["failed"] is True
        assert vorschlaege_bad == []


def test_voice_run_output_leitet_plan_weiter_und_gemini_live_ueberspringt_tool_start():
    sent: list[dict] = []

    async def _collect():
        out = VoiceRunOutput.__new__(VoiceRunOutput)
        out._senden = AsyncMock(side_effect=lambda payload: sent.append(payload))
        res_ok = await out._ereignis("plan", {"steps": [{"title": "Schritt", "status": "done"}]}, None, None)
        res_bad = await out._ereignis("plan", {"steps": "invalid"}, None, None)
        assert res_ok == (True, False)
        assert res_bad == (True, False)

        gl = GeminiLiveSitzung.__new__(GeminiLiveSitzung)
        gl._gestartet = set()
        gl._panel_senden = AsyncMock()
        await gl._tool_start("c1", "update_plan")
        gl._panel_senden.assert_not_called()

    asyncio.run(_collect())
    assert sent == [
        {"art": "plan", "steps": [{"title": "Schritt", "status": "done"}]},
        {"art": "plan", "steps": []},
    ]
