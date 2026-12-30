# -*- coding: utf-8 -*-
"""Tests fuer die universelle Agenten-Aufgabenliste (`update_plan`)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services import ai_prompt, ai_run_broker
from services.ai_stream import read_tools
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
    normalisiere_plan_schritte,
    plan_modell_antwort,
    plan_zusammenfassung,
)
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
    ]

    ergebnis = normalisiere_plan_schritte(roh)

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


def test_normalisiere_plan_schritte_begrenzt_anzahl_und_ignoriert_muell():
    assert normalisiere_plan_schritte(None) == []
    assert normalisiere_plan_schritte("kein array") == []

    zu_viele = [{"title": f"Punkt {i}", "status": "pending"} for i in range(20)]
    ergebnis = normalisiere_plan_schritte(zu_viele)
    assert len(ergebnis) == MAX_PLAN_SCHRITTE


def test_plan_zusammenfassung_und_modell_antwort():
    schritte = [
        {"title": "Analysieren", "status": "done"},
        {"title": "Umsetzen", "status": "in_progress"},
        {"title": "Pruefen", "status": "pending"},
    ]
    zusammen = plan_zusammenfassung(schritte)
    assert zusammen["ok"] is True
    assert zusammen["total"] == 3
    assert zusammen["done"] == 1
    assert zusammen["in_progress"] == 1
    assert zusammen["pending"] == 1
    assert zusammen["steps"] == schritte

    antwort = plan_modell_antwort(schritte)
    assert "steps" not in antwort
    assert antwort["total"] == 3


def test_update_plan_in_allen_kontexten_verfuegbar():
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


def test_broker_speichert_plan_und_snapshot():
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

    # Redis-Snapshot-Rekonstruktion behaelt den Plan
    rekonstruiert = ai_run_broker._abzug_aus_snapshot(run_id, abzug.als_ereignis())
    assert rekonstruiert.plan == steps

    ai_run_broker.zuruecksetzen_fuer_tests()


def test_read_tools_unterdrueckt_fruehstart_und_tool_plan_fuer_update_plan():
    call = SimpleNamespace(
        id="c1",
        name="update_plan",
        arguments={"steps": [{"title": "Status pruefen", "status": "in_progress"}]},
    )

    assert (
        read_tools._fruehstart_lesewerkzeug_erlaubt(
            run_id="r1",
            user_id=1,
            conversation_id="conv1",
            call=call,
            angebotene_werkzeuge=frozenset({"update_plan"}),
        )
        is False
    )

    with patch.object(read_tools.ai_run_broker, "veroeffentlichen") as mocked_pub:
        read_tools._werkzeuge_ansagen("r1", [call])
        mocked_pub.assert_not_called()


def test_voice_werkzeug_ausfuehren_laeuft_ohne_bestaetigungskarte():
    call = SimpleNamespace(
        id="vc1",
        name="update_plan",
        arguments={
            "steps": [
                {"title": "Schritt 1: Logs laden", "status": "completed"},
                {"title": "Ursache erklaeren", "status": "running"},
            ]
        },
    )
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
        wert, fehler, anzeige, vorschlaege = read_tools.voice_werkzeug_ausfuehren(1, call)

    assert fehler is None
    assert vorschlaege == []
    assert wert["ok"] is True
    assert anzeige["tool_name"] == "update_plan"
    assert anzeige["plan_steps"] == [
        {"title": "Logs laden", "status": "done"},
        {"title": "Ursache erklaeren", "status": "in_progress"},
    ]
