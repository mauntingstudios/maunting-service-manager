"""Tests für die neutrale KI-Suchzusammenfassung (`ai_search_summary_service.py`

und `routers/browser_suche.py`).
"""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace
from typing import AsyncIterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dependencies import get_current_user, get_db, verify_csrf
from models.ai_provider import AiProvider
from models.user import User
from routers import browser_suche
from services import ai_search_summary_service
from services.openai_compatible_adapter import StreamChunk, StreamUsage


def test_baue_suchkontext_leere_treffer() -> None:
    text = ai_search_summary_service.baue_suchkontext([])
    assert "Keine Suchergebnisse" in text


def test_baue_suchkontext_nummeriert_und_kuerzt() -> None:
    treffer = [
        {"index": 1, "titel": "Erster Treffer", "url": "https://example.com/1", "inhalt": "Wichtiges Wissen 1"},
        {"index": 2, "titel": "Zweiter Treffer", "url": "https://example.com/2", "inhalt": "A" * 1000},
    ]
    kontext = ai_search_summary_service.baue_suchkontext(treffer)
    assert "[1] Erster Treffer" in kontext
    assert "https://example.com/1" in kontext
    assert "[2] Zweiter Treffer" in kontext
    assert len(kontext) < 1500  # Auszug 2 wurde gekürzt


def test_baue_nachrichten_ohne_und_mit_verlauf() -> None:
    treffer = [{"index": 1, "titel": "Test", "url": "https://example.com", "inhalt": "Inhalt"}]
    # 1. Ohne Verlauf
    msgs = ai_search_summary_service.baue_nachrichten("Wie backe ich Brot?", treffer)
    assert len(msgs) == 2
    assert msgs[0]["role"] == "system"
    assert msgs[1]["role"] == "user"
    assert "Nutzeranfrage:\nWie backe ich Brot?" in msgs[1]["content"]

    # 2. Mit Verlauf (Nachfrage)
    verlauf = [
        {"role": "assistant", "content": "Brot backt man mit Mehl und Hefe."},
        {"role": "user", "content": "Und wie viel Wasser?"},
    ]
    msgs_verlauf = ai_search_summary_service.baue_nachrichten("Wie backe ich Brot?", treffer, verlauf)
    assert len(msgs_verlauf) == 4
    assert msgs_verlauf[0]["role"] == "system"
    assert msgs_verlauf[1]["role"] == "user"
    assert msgs_verlauf[2]["role"] == "assistant"
    assert msgs_verlauf[3]["role"] == "user"
    assert msgs_verlauf[3]["content"] == "Und wie viel Wasser?"


@pytest.fixture
def db():
    class MockDb:
        def __init__(self):
            self.items = []

        def add(self, item):
            if not hasattr(item, "id") or item.id is None:
                item.id = len(self.items) + 1
            if item not in self.items:
                self.items.append(item)

        def flush(self):
            pass

        def get(self, model, ident):
            for it in self.items:
                if isinstance(it, model) and getattr(it, "id", None) == ident:
                    return it
            return None

        def query(self, *entities):
            class Query:
                def __init__(self, pool):
                    self.pool = pool

                def filter(self, *conds):
                    if len(entities) == 1 and isinstance(entities[0], type):
                        model = entities[0]
                        res = [
                            x
                            for x in self.pool
                            if isinstance(x, model)
                            and getattr(x, "enabled", False) is True
                            and getattr(x, "search_summary_enabled", False) is True
                        ]
                    else:
                        res = []
                    return Query(res)

                def order_by(self, *args):
                    return self

                def all(self):
                    return list(self.pool)

                def first(self):
                    return self.pool[0] if self.pool else None

            if len(entities) == 1 and isinstance(entities[0], type):
                return Query([x for x in self.items if isinstance(x, entities[0])])
            return Query([])

    return MockDb()


def test_suchzusammenfassung_anbieter_auswahl(db) -> None:
    # 1. Kein Anbieter eingerichtet -> None
    user = User(
        username="searcher",
        password_hash="pw",
        is_active=True,
        is_owner=True,
    )
    db.add(user)
    db.flush()

    assert ai_search_summary_service.suchzusammenfassung_anbieter(db, user) is None

    # 2. Anbieter ohne search_summary_enabled -> None
    p1 = AiProvider(
        name="OpenAI Standard",
        provider_kind="openai",
        default_model="gpt-4o",
        enabled=True,
        requires_api_key=False,
        search_summary_enabled=False,
        search_summary_model="gpt-4o-mini",
    )
    db.add(p1)
    db.flush()
    assert ai_search_summary_service.suchzusammenfassung_anbieter(db, user) is None

    # 3. Anbieter mit search_summary_enabled -> Gefunden!
    p1.search_summary_enabled = True
    db.flush()
    gefunden = ai_search_summary_service.suchzusammenfassung_anbieter(db, user)
    assert gefunden is not None
    prov, model = gefunden
    assert prov.id == p1.id
    assert model == "gpt-4o-mini"


@pytest.mark.asyncio
async def test_stream_suchzusammenfassung_deaktiviert(db, monkeypatch, caplog) -> None:
    user = User(
        username="stream_user",
        password_hash="pw",
        is_active=True,
        is_owner=True,
    )
    db.add(user)
    db.flush()

    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)

    # Keine Anbieter aktiv
    with caplog.at_level(logging.WARNING, logger="services.ai_search_summary_service"):
        events = [
            event async for event in ai_search_summary_service.stream_suchzusammenfassung(
                db=db,
                user=user,
                q="Geheimnisvolle Suchanfrage",
                treffer=[],
            )
        ]
    assert len(events) == 1
    assert "disabled" in events[0]
    assert "not_configured" in events[0]
    # Der Grund steht im Log, der Suchtext nicht.
    assert "grund=not_configured" in caplog.text
    assert "Geheimnisvolle Suchanfrage" not in caplog.text


@pytest.mark.asyncio
async def test_stream_suchzusammenfassung_erfolg(db, monkeypatch, caplog) -> None:
    user = User(
        username="stream_user_ok",
        password_hash="pw",
        is_active=True,
        is_owner=True,
    )
    p = AiProvider(
        name="Search Provider",
        provider_kind="openai",
        default_model="gpt-4o",
        enabled=True,
        requires_api_key=False,
        search_summary_enabled=True,
        search_summary_model="gpt-4o-mini",
    )
    db.add(user)
    db.add(p)
    db.flush()

    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(kind="content", text="Hier ist ")
        yield StreamChunk(kind="content", text="die Zusammenfassung [1].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    with caplog.at_level(logging.INFO, logger="services.ai_search_summary_service"):
        events = [
            event async for event in ai_search_summary_service.stream_suchzusammenfassung(
                db=db,
                user=user,
                q="Test",
                treffer=[{"index": 1, "titel": "Titel", "url": "https://example.com", "inhalt": "Text"}],
            )
        ]

    # Optionales Keepalive-Kommentar-Event vorab zulassen; danach start, content 1, content 2, done
    data_events = [e for e in events if e.lstrip().startswith("data:")]
    assert len(data_events) == 4
    assert '"type": "start"' in data_events[0]
    assert '"text": "Hier ist "' in data_events[1]
    assert '"text": "die Zusammenfassung [1]."' in data_events[2]
    assert '"type": "done"' in data_events[3]
    # Fertig-Lauf ist mit Modell und Zeichenzahl nachvollziehbar, ohne Inhalt.
    assert "Suchzusammenfassung fertig modell=gpt-4o-mini" in caplog.text
    assert "zeichen=33" in caplog.text
    assert "die Zusammenfassung" not in caplog.text


@pytest.mark.asyncio
async def test_stream_sendet_thought_bei_reasoning_chunk(db, monkeypatch) -> None:
    """Die Adapter emittieren Denktexte als `reasoning`, nicht als `thought`.

    Der Strom muss sie trotzdem als SSE-`thought` herausgeben, sonst sieht die
    Oberfläche den Denkprozess nie, obwohl das Modell denkt.
    """
    user = User(
        username="stream_user_denkt",
        password_hash="pw",
        is_active=True,
        is_owner=True,
    )
    p = AiProvider(
        name="Search Provider",
        provider_kind="openai",
        default_model="gpt-4o",
        enabled=True,
        requires_api_key=False,
        search_summary_enabled=True,
        search_summary_model="gpt-4o-mini",
    )
    db.add(user)
    db.add(p)
    db.flush()

    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(kind="reasoning", text="Ich wäge die Quellen ab. ")
        yield StreamChunk(kind="content", text="Die Antwort [1].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    events = [
        event async for event in ai_search_summary_service.stream_suchzusammenfassung(
            db=db,
            user=user,
            q="Test",
            treffer=[{"index": 1, "titel": "Titel", "url": "https://example.com", "inhalt": "Text"}],
        )
    ]

    gedanken = [json.loads(e.removeprefix("data: ")) for e in events if '"type": "thought"' in e]
    assert gedanken, "reasoning-Chunks müssen als thought-Ereignis ankommen"
    assert gedanken[0]["text"] == "Ich wäge die Quellen ab. "
    assert any('"type": "content"' in e for e in events)
    assert any('"type": "done"' in e for e in events)


@pytest.mark.asyncio
async def test_denkstufe_kommt_aus_dem_anbieter_nicht_aus_der_anfrage(db, monkeypatch) -> None:
    """Die Suche denkt nur, wenn der Betreiber am Zugang eine Stufe gesetzt hat."""
    user = User(
        username="stream_user_stufe",
        password_hash="pw",
        is_active=True,
        is_owner=True,
    )
    p = AiProvider(
        name="Search Provider",
        provider_kind="openai",
        default_model="gpt-4o",
        enabled=True,
        requires_api_key=False,
        search_summary_enabled=True,
        search_summary_model="gpt-4o-mini",
        search_summary_reasoning_effort="high",
    )
    db.add(user)
    db.add(p)
    db.flush()

    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)

    erfasst: dict = {}

    async def fake_vorgabe(client, _db, *, user, provider, aktiv, wunsch):
        erfasst["aktiv"] = aktiv
        erfasst["wunsch"] = wunsch
        return aktiv, wunsch

    monkeypatch.setattr(ai_search_summary_service.ai_reasoning, "vorgabe", fake_vorgabe)

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(kind="content", text="Antwort [1].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    async def lauf() -> list[str]:
        return [
            event async for event in ai_search_summary_service.stream_suchzusammenfassung(
                db=db,
                user=user,
                q="Test",
                treffer=[{"index": 1, "titel": "Titel", "url": "https://example.com", "inhalt": "Text"}],
            )
        ]

    events = await lauf()
    assert erfasst == {"aktiv": True, "wunsch": "high"}
    assert '"denkstufen"' not in events[0]
    assert '"max_denkstufe"' not in events[0]

    p.search_summary_reasoning_effort = None
    events = await lauf()
    assert erfasst == {"aktiv": False, "wunsch": None}


def test_zusammenfassung_route_lehnt_denkstufe_feld_ab(db) -> None:
    """Die Stufe ist keine Wahl je Anfrage mehr; das Feld ist hart entfernt."""
    app = FastAPI()
    app.include_router(browser_suche.router)

    user = User(
        username="route_user_stufe",
        password_hash="pw",
        is_active=True,
        is_owner=True,
    )
    db.add(user)
    db.flush()

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[verify_csrf] = lambda: None

    client = TestClient(app)
    resp = client.post(
        "/api/browser/suche/zusammenfassung",
        json={"q": "Test", "treffer": [], "verlauf": [], "denkstufe": "high"},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_stream_suchzusammenfassung_leere_antwort(db, monkeypatch, caplog) -> None:
    """Ein Lauf, der nur denkt und nichts schreibt, ist ein Fehler, kein Erfolg."""
    user = User(
        username="stream_user_leer",
        password_hash="pw",
        is_active=True,
        is_owner=True,
    )
    p = AiProvider(
        name="Search Provider",
        provider_kind="openai",
        default_model="gpt-4o",
        enabled=True,
        requires_api_key=False,
        search_summary_enabled=True,
        search_summary_model="gpt-4o-mini",
    )
    db.add(user)
    db.add(p)
    db.flush()

    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(kind="reasoning", text="Ich denke nur.")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    with caplog.at_level(logging.WARNING, logger="services.ai_search_summary_service"):
        events = [
            event async for event in ai_search_summary_service.stream_suchzusammenfassung(
                db=db,
                user=user,
                q="Test",
                treffer=[{"index": 1, "titel": "Titel", "url": "https://example.com", "inhalt": "Text"}],
            )
        ]

    data_events = [e for e in events if e.lstrip().startswith("data:")]
    assert '"type": "start"' in data_events[0]
    assert '"type": "error"' in data_events[-1]
    assert "AI_PROVIDER_EMPTY_RESPONSE" in data_events[-1]
    assert "fehler=leere_antwort" in caplog.text


def test_deute_recherche_plan_gueltig_und_rueckfall() -> None:
    gut = ai_search_summary_service._deute_recherche_plan(
        '{"genuegt_kontext": false, "themenwechsel": true, "suchanfragen": ["GTA 6 Release Datum", "GTA 6 Preis", "GTA 6 Editionen", "GTA 6 Trailer"], "seiten_lesen": [1, 14], "deep_dive_indices": [14], "folgefragen": ["Welche Edition lohnt sich?"], "verwandte_suchen": ["GTA 6 Systemanforderungen"]}',
        "Wann kommt das raus?",
        True,
    )
    assert gut["genuegt_kontext"] is False
    assert gut["themenwechsel"] is True
    # Keine kuenstliche 3er-Kappe auf Suchanfragen
    assert len(gut["suchanfragen"]) == 4
    assert gut["seiten_lesen"] == [1, 14]
    assert gut["deep_dive_indices"] == [14]
    assert gut["folgefragen"] == ["Welche Edition lohnt sich?"]
    assert gut["verwandte_suchen"] == ["GTA 6 Systemanforderungen"]

    # Markdown-Zaun wird abgestreift
    zaun = ai_search_summary_service._deute_recherche_plan(
        '```json\n{"suchanfragen": ["Gulasch Rezept"], "themenwechsel": true}\n```',
        "Gulaschrezept?",
        True,
    )
    assert zaun["suchanfragen"] == ["Gulasch Rezept"]
    assert zaun["themenwechsel"] is True
    assert zaun["genuegt_kontext"] is False

    # Kaputter Output fällt im Verlauf auf wörtliche Nachsuche und bei Erstsuche auf genuegt_kontext=True zurück
    for kaputt in ["", "kein json", "[1, 2]"]:
        fb_verlauf = ai_search_summary_service._deute_recherche_plan(kaputt, "Originalfrage", True)
        assert fb_verlauf["suchanfragen"] == ["Originalfrage"]
        assert fb_verlauf["genuegt_kontext"] is False

        fb_erst = ai_search_summary_service._deute_recherche_plan(kaputt, "Originalfrage", False)
        assert fb_erst["suchanfragen"] == []
        assert fb_erst["genuegt_kontext"] is True


def _nutzer_mit_anbieter(db) -> tuple:
    user = User(username="recherche_user", password_hash="pw", is_active=True, is_owner=True)
    p = AiProvider(
        name="Search Provider",
        provider_kind="openai",
        default_model="gpt-4o",
        enabled=True,
        requires_api_key=False,
        search_summary_enabled=True,
        search_summary_model="gpt-4o-mini",
    )
    db.add(user)
    db.add(p)
    db.flush()
    return user, p


async def _ereignisse_sammeln(service, **kwargs) -> list[str]:
    return [event async for event in service.stream_suchzusammenfassung(**kwargs)]


def _ereignis_typen(events: list[str]) -> list[str]:
    return [json.loads(e.split("data:", 1)[1])["type"] for e in events if e.lstrip().startswith("data:")]


@pytest.mark.asyncio
async def test_folgefrage_plant_frei_ohne_2er_oder_3er_kappe(db, monkeypatch) -> None:
    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)

    anfragen: list[dict] = []

    def fake_ergebnis(query: str, *, limit=None, sicher: bool = False, sprache=None, **_kwargs):
        anfragen.append({"query": query, "limit": limit, "sicher": sicher, "sprache": sprache})
        return {
            "treffer": [
                {"title": f"Treffer zu {query}", "url": f"https://example.com/{len(anfragen)}", "snippet": "Auszug"}
            ]
        }

    monkeypatch.setattr(ai_search_summary_service.ai_web_search_service, "searxng_ergebnis", fake_ergebnis)

    ge_scrapet: list[str] = []

    def fake_scrape_parallel(urls, max_chars=3000, limit=8, deep=False, timeout=3.5):
        ge_scrapet.extend(urls)
        return {u: f"Voller Seiteninhalt {u}" for u in urls}

    monkeypatch.setattr(ai_search_summary_service.ai_web_search_service, "scrape_top_urls_parallel", fake_scrape_parallel)

    planer_runden = {"n": 0}

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        messages = kwargs.get("messages", [])
        if messages and messages[0].get("role") == "system" and "Recherche-Planer" in messages[0].get("content", ""):
            planer_runden["n"] += 1
            if planer_runden["n"] == 1:
                yield StreamChunk(
                    kind="content",
                    text=json.dumps({
                        "genuegt_kontext": False,
                        "themenwechsel": True,
                        "suchanfragen": [
                            "Grafikkarte einbauen Anleitung",
                            "Grafikkarte Stromanschluss 12VHPWR",
                            "PCIe Slot Verriegelung",
                        ],
                        "seiten_lesen": [1, 2, 3],
                        "folgefragen": ["Welches Netzteil reicht aus?"],
                        "verwandte_suchen": ["PCIe 5.0 Netzteil"],
                    }),
                )
            else:
                yield StreamChunk(kind="content", text='{"genuegt_kontext": true, "suchanfragen": []}')
        else:
            yield StreamChunk(kind="content", text="Antwort [3].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    events = await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Und wie baue ich eine Grafikkarte ein?",
        treffer=[{"index": 1, "titel": "GTA 6", "url": "https://example.com/gta", "inhalt": "Release"}],
        verlauf=[{"role": "user", "content": "Wann kommt GTA 6?"}],
        sicher=True,
        sprache="de",
    )
    typen = _ereignis_typen(events)

    assert [a["query"] for a in anfragen] == [
        "Grafikkarte einbauen Anleitung",
        "Grafikkarte Stromanschluss 12VHPWR",
        "PCIe Slot Verriegelung",
    ]
    assert all(a["limit"] is None and a["sicher"] is True and a["sprache"] == "de" for a in anfragen)
    assert typen.count("recherche") == 3
    assert "neue_treffer" in typen
    assert "vorschlaege" in typen
    assert "done" in typen
    assert len(ge_scrapet) == 3
    # Themenwechsel: alte GTA-Treffer sind raus, Kennziffern beginnen frisch mit [1, 2, 3]
    treffer_event = json.loads([e for e in events if '"neue_treffer"' in e][0].split("data:", 1)[1])
    assert [t["index"] for t in treffer_event["treffer"]] == [1, 2, 3]


@pytest.mark.asyncio
async def test_vertiefung_behaelt_alte_treffer_und_trennt_abschnitte(db, monkeypatch) -> None:
    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "searxng_ergebnis",
        lambda query, limit=None, **_kw: {"treffer": [{"title": "Neu", "url": "https://example.com/neu", "snippet": "Frisch"}]},
    )
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "scrape_top_urls_parallel",
        lambda urls, *a, **kw: {},
    )

    gesehen: dict = {}
    planer_runden = {"n": 0}

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        messages = kwargs.get("messages", [])
        if messages and messages[0].get("role") == "system" and "Recherche-Planer" in messages[0].get("content", ""):
            planer_runden["n"] += 1
            if planer_runden["n"] == 1:
                yield StreamChunk(kind="content", text='{"genuegt_kontext": false, "suchanfragen": ["Brot Wasser Menge"], "themenwechsel": false}')
            else:
                yield StreamChunk(kind="content", text='{"genuegt_kontext": true, "suchanfragen": []}')
        else:
            gesehen["messages"] = messages
            yield StreamChunk(kind="content", text="Antwort [1] [2].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    alter = [{"index": 1, "titel": "Brot", "url": "https://example.com/brot", "inhalt": "Mehl und Hefe"}]
    events = await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Und wie viel Wasser?",
        treffer=alter,
        verlauf=[{"role": "user", "content": "Wie backe ich Brot?"}],
    )
    assert "done" in _ereignis_typen(events)
    nutzer_text = [m for m in gesehen["messages"] if m["role"] == "user"][0]["content"]
    assert "Treffer zur Ausgangssuche:" in nutzer_text
    assert "Frische Treffer zur Nachfrage:" in nutzer_text
    assert "Mehl und Hefe" in nutzer_text
    assert "Frisch" in nutzer_text


@pytest.mark.asyncio
async def test_kaputtes_umschreiben_faellt_auf_woertliche_suche_zurueck(db, monkeypatch) -> None:
    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "searxng_ergebnis",
        lambda query, limit=None, **_kw: {"treffer": []},
    )
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "scrape_top_urls_parallel",
        lambda urls, *a, **kw: {},
    )

    # Planer liefert kein JSON, die Antwort danach läuft normal
    aufrufe = {"n": 0}

    async def zaehlender_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        aufrufe["n"] += 1
        if aufrufe["n"] == 1:
            yield StreamChunk(kind="content", text="kein json, nur text")
        else:
            yield StreamChunk(kind="content", text="Antwort")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", zaehlender_stream)

    events = await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Irgendwas?",
        treffer=[],
        verlauf=[{"role": "user", "content": "Hallo"}],
    )
    assert "done" in _ereignis_typen(events)
    assert aufrufe["n"] == 2  # Planer + Antwort, kein Abbruch


def test_browser_suche_zusammenfassung_route(db, monkeypatch) -> None:
    app = FastAPI()
    app.include_router(browser_suche.router)

    user = User(
        username="route_user",
        password_hash="pw",
        is_active=True,
        is_owner=True,
    )
    db.add(user)
    db.flush()

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[verify_csrf] = lambda: None

    async def fake_stream_svc(*args, **kwargs) -> AsyncIterator[str]:
        yield 'data: {"type": "content", "text": "Antwort"}\n\n'
        yield 'data: {"type": "done"}\n\n'

    monkeypatch.setattr(ai_search_summary_service, "stream_suchzusammenfassung", fake_stream_svc)

    client = TestClient(app)
    resp = client.post(
        "/api/browser/suche/zusammenfassung",
        json={
            "q": "Wie funktioniert das?",
            "treffer": [{"index": 1, "titel": "Doku", "url": "https://test.local", "inhalt": "Info"}],
            "verlauf": [],
        },
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    body = resp.text
    assert 'data: {"type": "content", "text": "Antwort"}' in body
    assert 'data: {"type": "done"}' in body


def test_zusammenfassung_route_streamt_nach_dem_ende_der_request_sitzung(clean_db, monkeypatch) -> None:
    """FastAPI gibt die Request-Session frei, bevor der Strom läuft.

    Bis 11/2026 griff der Generator danach auf `user.is_owner` zu und starb mit
    `DetachedInstanceError`; der Client sah nur eine leere Antwort. Hier läuft
    die echte Rechteprüfung (kein Mock) über die Route.
    """
    from database import SessionLocal

    sitzung = SessionLocal()
    try:
        user = User(
            username="stream_owner",
            password_hash="pw",
            is_active=True,
            is_owner=True,
        )
        p = AiProvider(
            name="Stream Provider",
            provider_kind="openai",
            default_model="gpt-4o",
            enabled=True,
            requires_api_key=False,
            search_summary_enabled=True,
            search_summary_model="gpt-4o-mini",
        )
        sitzung.add(user)
        sitzung.add(p)
        sitzung.commit()
        user_id = user.id
    finally:
        sitzung.close()

    app = FastAPI()
    app.include_router(browser_suche.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=user_id)
    app.dependency_overrides[verify_csrf] = lambda: None

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(kind="content", text="Antwort")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    client = TestClient(app)
    with client.stream(
        "POST",
        "/api/browser/suche/zusammenfassung",
        json={
            "q": "Wann kommt GTA 6?",
            "treffer": [{"index": 1, "titel": "GTA 6", "url": "https://test.local", "inhalt": "19.11.2026"}],
            "verlauf": [],
        },
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())

    assert '"type": "start"' in body
    assert "Antwort" in body
    assert '"type": "done"' in body


def test_browser_suche_konfig_route(db, monkeypatch) -> None:
    app = FastAPI()
    app.include_router(browser_suche.router)

    user = User(
        username="konfig_user",
        password_hash="pw",
        is_active=True,
        is_owner=True,
    )
    db.add(user)
    db.flush()

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db

    monkeypatch.setattr(
        ai_search_summary_service,
        "suchzusammenfassung_konfig",
        lambda db, user: {"aktiviert": True, "modell": "test-model"},
    )

    client = TestClient(app)
    resp = client.get("/api/browser/suche/konfig")
    assert resp.status_code == 200
    daten = resp.json()
    assert daten["aktiviert"] is True
    assert daten["modell"] == "test-model"
    # Die Denkstufe ist eine Anbieter-Einstellung, keine Wahl je Anfrage.
    assert "denkstufen" not in daten
    assert "max_denkstufe" not in daten


def test_baue_suchkontext_mit_volltext() -> None:
    treffer = [
        {
            "index": 1,
            "titel": "Witcher 4 News",
            "url": "https://example.com/w4",
            "inhalt": "Kurzes Snippet",
            "volltext": "Das Spiel wird auf Basis der Unreal Engine 5 entwickelt. Release nicht vor 2026.",
        }
    ]
    kontext = ai_search_summary_service.baue_suchkontext(treffer)
    assert "[1] Witcher 4 News" in kontext
    assert "Auszug: Kurzes Snippet" in kontext
    assert "Volltext-Auszug: Das Spiel wird auf Basis der Unreal Engine 5 entwickelt" in kontext


@pytest.mark.asyncio
async def test_stream_suchzusammenfassung_scrapes_initial_top_results(db, monkeypatch) -> None:
    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)

    scraped_urls = []

    def fake_scrape_parallel(urls, max_chars=2500, limit=4, **_kwargs):
        scraped_urls.extend(urls)
        return {u: f"Extrahierter Volltext fuer {u}" for u in urls}

    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "scrape_top_urls_parallel",
        fake_scrape_parallel,
    )

    gesehen: dict = {}

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        gesehen["messages"] = kwargs.get("messages", [])
        yield StreamChunk(kind="content", text="Antwort basierend auf Volltext.")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    treffer = [
        {"index": 1, "titel": "Witcher 4 Info", "url": "https://example.com/1", "inhalt": "Snippet 1"},
        {"index": 2, "titel": "CDPR Ankündigung", "url": "https://example.com/2", "inhalt": "Snippet 2"},
    ]

    events = await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Wann kommt The Witcher 4 raus?",
        treffer=treffer,
        verlauf=[],
    )
    assert "done" in _ereignis_typen(events)
    assert "https://example.com/1" in scraped_urls
    assert "https://example.com/2" in scraped_urls

    nutzer_msg = [m for m in gesehen["messages"] if m["role"] == "user"][0]["content"]
    assert "Volltext-Auszug: Extrahierter Volltext fuer https://example.com/1" in nutzer_msg


@pytest.mark.asyncio
async def test_stream_suchzusammenfassung_followup_preserves_fulltext(db, monkeypatch) -> None:
    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)

    runden = {"n": 0}

    async def fake_planer(*args, **kwargs):
        runden["n"] += 1
        if runden["n"] == 1:
            return {
                "genuegt_kontext": False,
                "themenwechsel": False,
                "suchanfragen": ["Witcher 4 Release"],
                "seiten_lesen": [1, 2],
                "deep_dive_indices": [],
                "folgefragen": [],
                "verwandte_suchen": [],
            }
        return {
            "genuegt_kontext": True,
            "themenwechsel": False,
            "suchanfragen": [],
            "seiten_lesen": [2],
            "deep_dive_indices": [],
            "folgefragen": [],
            "verwandte_suchen": [],
        }

    monkeypatch.setattr(ai_search_summary_service, "plane_recherche", fake_planer)
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "searxng_ergebnis",
        lambda query, limit=None, **_kw: {
            "treffer": [{
                "title": "Frische News",
                "url": "https://example.com/frisch",
                "snippet": "Neuer Snippet-Text",
            }]
        },
    )
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "scrape_top_urls_parallel",
        lambda urls, *a, **kw: {u: "Volltext ueber 1000 Zeichen: " + ("Detail " * 150) for u in urls},
    )

    gesehen: dict = {}

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        gesehen["messages"] = kwargs.get("messages", [])
        yield StreamChunk(kind="content", text="Antwort basierend auf Volltext.")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    treffer = [{"index": 1, "titel": "Alte News", "url": "https://example.com/alt", "inhalt": "Alt"}]
    verlauf = [{"role": "user", "content": "Erste Frage"}, {"role": "assistant", "content": "Erste Antwort"}]

    events = await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Gibt es schon einen Trailer?",
        treffer=treffer,
        verlauf=verlauf,
    )
    assert "done" in _ereignis_typen(events)
    nutzer_msg = [m for m in gesehen["messages"] if m["role"] == "user"][0]["content"]
    assert "Volltext-Auszug: Volltext ueber 1000 Zeichen:" in nutzer_msg


@pytest.mark.asyncio
async def test_autonome_erstsuche_und_quellen_jenseits_15_mit_map_vorverdichtung(db, monkeypatch) -> None:
    """Positivtest: Autonome Nachrecherche auf Erstsuche (ohne Verlauf) + 25. Quelle und Map-Vorverdichtung."""
    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "scrape_top_urls_parallel",
        lambda urls, *a, **kw: {},
    )
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "searxng_ergebnis",
        lambda query, limit=None, **_kw: {
            "treffer": [
                {"title": f"Zusatzquelle zu {query}", "url": "https://example.org/26", "snippet": "Wichtiger Zusatzfakt"}
            ]
        },
    )
    # Niedriges direktes Budget erzwingt die parallele Map-Vorverdichtung
    monkeypatch.setattr(ai_search_summary_service, "DIREKT_KONTEXT_ZEICHEN", 1200)
    monkeypatch.setattr(ai_search_summary_service, "MAP_BATCH_ZEICHEN", 900)

    gesehen: dict = {"planer": 0, "map": 0}

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        messages = kwargs.get("messages", [])
        sys_prompt = messages[0].get("content", "") if messages else ""
        if "Recherche-Planer" in sys_prompt:
            gesehen["planer"] += 1
            if gesehen["planer"] == 1:
                yield StreamChunk(
                    kind="content",
                    text=json.dumps({
                        "genuegt_kontext": False,
                        "suchanfragen": ["Nischen-Detailfrage"],
                        "folgefragen": ["Welche Alternative gibt es?"],
                        "verwandte_suchen": ["Kopfhörer Test 2026"],
                    }),
                )
            else:
                yield StreamChunk(kind="content", text='{"genuegt_kontext": true, "suchanfragen": []}')
        elif "verdichtest einen Teilblock" in sys_prompt:
            gesehen["map"] += 1
            user_txt = messages[1].get("content", "")
            if "[25]" in user_txt:
                yield StreamChunk(kind="content", text="- Fakt aus Quelle 25: Schluesselwert=999 [25]")
            else:
                yield StreamChunk(kind="content", text="- Allgemeine Eckdaten")
        else:
            gesehen["final_messages"] = messages
            yield StreamChunk(kind="content", text="Empfehlung auf Basis von [25] und [26].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)

    grosse_treffer = [
        {
            "index": i + 1,
            "titel": f"Quelle {i + 1}",
            "url": f"https://example.org/{i + 1}",
            "inhalt": f"Langer Text Nr {i + 1} " * 25,
        }
        for i in range(25)
    ]

    events = await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Welche Option ist besser?",
        treffer=grosse_treffer,
        verlauf=[],
    )
    typen = _ereignis_typen(events)
    assert "recherche" in typen
    assert "neue_treffer" in typen
    assert "vorschlaege" in typen
    assert "done" in typen
    assert gesehen["map"] >= 2
    final_user = [m for m in gesehen["final_messages"] if m["role"] == "user"][0]["content"]
    assert "Schluesselwert=999 [25]" in final_user


@pytest.mark.asyncio
async def test_endlosschleifen_schutz_und_batch_rueckfall_und_architektur_guards(db, monkeypatch) -> None:
    """Negativ- & Guard-Tests: Planer-Schleife wird per Deduplizierung gestoppt; Batch-Ausfall fällt sicher zurück."""
    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "scrape_top_urls_parallel",
        lambda urls, *a, **kw: {},
    )

    suche_calls = {"n": 0}
    planer_calls = {"n": 0}

    def fake_search(query, limit=None, **_kw):
        suche_calls["n"] += 1
        return {"treffer": [{"title": "Hit", "url": "https://example.org/loop", "snippet": "Text"}]}

    monkeypatch.setattr(ai_search_summary_service.ai_web_search_service, "searxng_ergebnis", fake_search)
    monkeypatch.setattr(ai_search_summary_service, "DIREKT_KONTEXT_ZEICHEN", 500)
    monkeypatch.setattr(ai_search_summary_service, "MAP_BATCH_ZEICHEN", 400)

    async def boser_planer_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        messages = kwargs.get("messages", [])
        sys_prompt = messages[0].get("content", "") if messages else ""
        if "Recherche-Planer" in sys_prompt:
            planer_calls["n"] += 1
            # Schlägt endlos dieselbe Query vor
            yield StreamChunk(kind="content", text='{"genuegt_kontext": false, "suchanfragen": ["Endlos Query"]}')
        elif "verdichtest einen Teilblock" in sys_prompt:
            raise RuntimeError("Map-Modell kurzzeitig nicht erreichbar")
        else:
            yield StreamChunk(kind="content", text="Finale Antwort trotz Map-Ausfall [1].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", boser_planer_stream)

    treffer = [
        {"index": i + 1, "titel": f"T{i+1}", "url": f"https://example.org/{i+1}", "inhalt": "Inhalt " * 30}
        for i in range(6)
    ]
    events = await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Start",
        treffer=treffer,
        verlauf=[],
    )
    assert planer_calls["n"] == 2
    assert suche_calls["n"] == 1  # Danach durch Deduplizierung gestoppt
    assert "neue_treffer" in _ereignis_typen(events)
    assert "done" in _ereignis_typen(events)

    # Architektur-Guard: alte harte Kappen & Regex-Listen existieren nicht mehr
    for alt in (
        "NACHSUCHE_MAX_RUNDEN",
        "UMSCHREIBEN_MAX_ANFRAGEN",
        "SEITEN_MAX",
        "KONTEXT_MAX_TREFFER",
        "_MEHRFACH_FRAGE_MUSTER",
        "erkenne_deep_dive_quellen",
        "ist_zusammengesetzte_anfrage",
    ):
        assert not hasattr(ai_search_summary_service, alt)


@pytest.mark.asyncio
async def test_endlos_umformulierung_stoppt_an_schutz_runden(db, monkeypatch) -> None:
    """Negativtest: Ein Modell, das in jeder Runde leicht andere Queries liefert, läuft nie endlos."""
    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)
    monkeypatch.setattr(ai_search_summary_service, "_PLANER_SCHUTZ_RUNDEN", 3)
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "scrape_top_urls_parallel",
        lambda urls, *a, **kw: {},
    )
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "searxng_ergebnis",
        lambda query, **_kw: {"treffer": [{"title": query, "url": f"https://example.org/{query}", "snippet": "ok"}]},
    )

    planer_runden = {"n": 0}

    async def umformulier_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        sys_prompt = (kwargs.get("messages") or [{}])[0].get("content", "")
        if "Recherche-Planer" in sys_prompt:
            planer_runden["n"] += 1
            yield StreamChunk(
                kind="content",
                text=json.dumps({"genuegt_kontext": False, "suchanfragen": [f"Variante-{planer_runden['n']}"]}),
            )
        else:
            yield StreamChunk(kind="content", text="Abgeschlossen [1].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", umformulier_stream)
    events = await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Start",
        treffer=[{"index": 1, "titel": "T1", "url": "https://example.org/0", "inhalt": "Basis"}],
        verlauf=[],
    )
    assert planer_runden["n"] == 3
    assert "done" in _ereignis_typen(events)


@pytest.mark.asyncio
async def test_scraping_teilergebnis_und_map_semaphore_und_frische_ab_optimierung(db, monkeypatch) -> None:
    """Positivtest: Hängende Seite verwirft fertige Seite nicht; Map respektiert Semaphore; frische_ab spart Map."""
    import time as pytime

    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)
    monkeypatch.setattr(ai_search_summary_service, "MAP_PARALLEL_LIMIT", 2)

    def fake_scrape_url(url: str, max_chars: int = 3000, deep: bool = False):
        if "slow" in url:
            pytime.sleep(0.5)
            return {"title": "Slow", "url": url, "content": "Langsam"}
        return {"title": "Fast", "url": url, "content": "Schneller Volltext Inhalt"}

    monkeypatch.setattr(ai_search_summary_service.ai_web_search_service, "scrape_url", fake_scrape_url)
    monkeypatch.setattr(ai_search_summary_service.ai_web_search_service, "_is_safe_public_url", lambda _u: True)

    partial = ai_search_summary_service.ai_web_search_service.scrape_top_urls_parallel(
        ["https://fast.example.org/1", "https://slow.example.org/2"],
        max_chars=3000,
        limit=2,
        timeout=0.15,
    )
    assert partial == {"https://fast.example.org/1": "Schneller Volltext Inhalt"}

    # Map-Semaphore-Test
    aktiv = {"jetzt": 0, "max": 0}
    map_calls = {"n": 0}

    async def fake_stream_map(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        sys_prompt = (kwargs.get("messages") or [{}])[0].get("content", "")
        if "verdichtest einen Teilblock" in sys_prompt:
            map_calls["n"] += 1
            aktiv["jetzt"] += 1
            aktiv["max"] = max(aktiv["max"], aktiv["jetzt"])
            await asyncio.sleep(0.02)
            aktiv["jetzt"] -= 1
            yield StreamChunk(kind="content", text="- Verdichtet [1]")
        elif "Recherche-Planer" in sys_prompt:
            yield StreamChunk(kind="content", text='{"genuegt_kontext": true, "suchanfragen": []}')
        else:
            yield StreamChunk(kind="content", text="Fertig [1].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream_map)
    monkeypatch.setattr(ai_search_summary_service, "DIREKT_KONTEXT_ZEICHEN", 400)
    monkeypatch.setattr(ai_search_summary_service, "MAP_BATCH_ZEICHEN", 250)

    viele = [
        {"index": i + 1, "titel": f"Q{i+1}", "url": f"https://example.org/{i+1}", "inhalt": "Fakt " * 25}
        for i in range(8)
    ]
    events = await _ereignisse_sammeln(
        ai_search_summary_service, db=db, user=user, q="Vergleich", treffer=viele, verlauf=[]
    )
    assert map_calls["n"] >= 3
    assert aktiv["max"] <= 2
    assert "done" in _ereignis_typen(events)

    # frische_ab-Optimierung: passt Gesamttext ins Direktbudget, wird kein Map ausgelöst
    map_calls["n"] = 0
    monkeypatch.setattr(ai_search_summary_service, "DIREKT_KONTEXT_ZEICHEN", 60_000)
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "scrape_top_urls_parallel",
        lambda urls, *a, **kw: {},
    )
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "searxng_ergebnis",
        lambda query, **_kw: {"treffer": [{"title": "Neu", "url": "https://example.org/neu", "snippet": "Kurzer Text"}]},
    )

    runden = {"n": 0}

    async def fake_stream_direct(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        sys_prompt = (kwargs.get("messages") or [{}])[0].get("content", "")
        if "Recherche-Planer" in sys_prompt:
            runden["n"] += 1
            if runden["n"] == 1:
                yield StreamChunk(kind="content", text='{"genuegt_kontext": false, "suchanfragen": ["Nachfrage"]}')
            else:
                yield StreamChunk(kind="content", text='{"genuegt_kontext": true, "suchanfragen": []}')
        elif "verdichtest einen Teilblock" in sys_prompt:
            map_calls["n"] += 1
            yield StreamChunk(kind="content", text="- sollte nicht laufen")
        else:
            yield StreamChunk(kind="content", text="Direkt [1].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream_direct)
    await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Und mehr?",
        treffer=[{"index": 1, "titel": "Alt", "url": "https://example.org/alt", "inhalt": "Kurz"}],
        verlauf=[{"role": "user", "content": "Vorher"}],
    )
    assert map_calls["n"] == 0


@pytest.mark.asyncio
async def test_themenwechsel_verwirft_alte_deep_dive_und_seiten_indizes(db, monkeypatch) -> None:
    """Negativtest: Bei themenwechsel=True dürfen seiten_lesen/deep_dive_indices derselben Runde nicht auf neue Treffer zeigen."""
    user, _ = _nutzer_mit_anbieter(db)
    monkeypatch.setattr("services.permission_service.has_global_permission", lambda _db, _u, _k: True)
    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "searxng_ergebnis",
        lambda query, **_kw: {
            "treffer": [
                {"title": "Neu 1", "url": "https://example.org/neu1", "snippet": "Erster neuer Treffer"},
                {"title": "Neu 2", "url": "https://example.org/neu2", "snippet": "Zweiter neuer Treffer"},
            ]
        },
    )
    deep_aufrufe: list[list[str]] = []

    def fake_scrape_parallel(urls, *_a, **kw):
        if kw.get("deep"):
            deep_aufrufe.append(list(urls))
        return {u: f"Volltext {u}" for u in urls}

    monkeypatch.setattr(
        ai_search_summary_service.ai_web_search_service,
        "scrape_top_urls_parallel",
        fake_scrape_parallel,
    )

    runden = {"n": 0}

    async def fake_stream(*args, **kwargs) -> AsyncIterator[StreamChunk]:
        sys_prompt = (kwargs.get("messages") or [{}])[0].get("content", "")
        if "Recherche-Planer" in sys_prompt:
            runden["n"] += 1
            if runden["n"] == 1:
                yield StreamChunk(
                    kind="content",
                    text=json.dumps({
                        "genuegt_kontext": False,
                        "themenwechsel": True,
                        "suchanfragen": ["Neues Thema"],
                        "seiten_lesen": [1],
                        "deep_dive_indices": [1],
                    }),
                )
            else:
                yield StreamChunk(
                    kind="content",
                    text=json.dumps({
                        "genuegt_kontext": True,
                        "suchanfragen": [],
                        "deep_dive_indices": [2],
                    }),
                )
        else:
            yield StreamChunk(kind="content", text="Antwort [2].")

    monkeypatch.setattr(ai_search_summary_service, "stream_chat_completion", fake_stream)
    events = await _ereignisse_sammeln(
        ai_search_summary_service,
        db=db,
        user=user,
        q="Komplett anderes Thema?",
        treffer=[{"index": 1, "titel": "Alt 1", "url": "https://example.org/alt1", "inhalt": "Alt"}],
        verlauf=[{"role": "user", "content": "Altes Thema"}],
    )
    assert "done" in _ereignis_typen(events)
    assert deep_aufrufe == [["https://example.org/neu2"]]




