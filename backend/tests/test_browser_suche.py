"""Die MSM-Suche von Maunting Pontis (`routers/browser_suche.py`).

Eigene kleine App mit dem Router: die Anmeldung kommt per Override, SearXNG
ist nachgestellt. So prüft der Test die Route selbst, ohne Datenbank.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from dependencies import get_current_user, verify_csrf
from routers import browser_suche
from services import ai_web_search_service


class _Antwort:
    def __init__(self, daten: dict, status: int = 200) -> None:
        self.status_code = status
        self._daten = daten

    def json(self) -> dict:
        return self._daten


def _app(angemeldet: bool = True, konto: int = 1) -> TestClient:
    app = FastAPI()
    app.include_router(browser_suche.router)

    def nutzer():
        if not angemeldet:
            raise HTTPException(status_code=401)
        return SimpleNamespace(id=konto)

    app.dependency_overrides[get_current_user] = nutzer
    app.dependency_overrides[verify_csrf] = lambda: None
    return TestClient(app)


@pytest.fixture
def searxng(monkeypatch: pytest.MonkeyPatch) -> dict:
    gesehen: dict = {"anfragen": [], "antwort": _Antwort({"results": []})}

    class Client:
        def get(self, url, params=None, headers=None):
            gesehen["anfragen"].append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
            antwort = gesehen["antwort"]
            if isinstance(antwort, Exception):
                raise antwort
            return antwort

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: Client())
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    return gesehen


def test_ohne_anmeldung_gibt_es_keine_suche(searxng: dict) -> None:
    antwort = _app(angemeldet=False).post("/api/browser/suche", json={"q": "wetter"})
    assert antwort.status_code == 401
    assert searxng["anfragen"] == []


def test_sichere_suche_seite_und_sprache_gehen_an_searxng(searxng: dict) -> None:
    antwort = _app(konto=11).post(
        "/api/browser/suche", json={"q": "wetter berlin", "seite": 2, "sicher": True, "sprache": "de"}
    )
    assert antwort.status_code == 200
    params = searxng["anfragen"][0]["params"]
    assert params["q"] == "wetter berlin"
    assert params["pageno"] == 2
    assert params["safesearch"] == 2
    assert params["language"] == "de"
    assert searxng["anfragen"][0]["url"] == "http://127.0.0.1:8888/search"
    assert searxng["anfragen"][0]["headers"].get("X-Forwarded-For") == "127.0.0.1"
    assert searxng["anfragen"][0]["headers"].get("X-Real-IP") == "127.0.0.1"


def test_ohne_sichere_suche_bestimmt_die_instanz(searxng: dict) -> None:
    _app(konto=12).post("/api/browser/suche", json={"q": "wetter"})
    assert "safesearch" not in searxng["anfragen"][0]["params"]


def test_nur_oeffentliche_http_adressen_und_keine_gekuerzten(searxng: dict) -> None:
    lang = "https://example.com/" + "a" * ai_web_search_service.MAX_URL_CHARS
    searxng["antwort"] = _Antwort({"results": [
        {"url": "https://example.com/a", "title": "A", "content": "Text A"},
        {"url": "javascript:alert(1)", "title": "B"},
        {"url": "file:///etc/passwd", "title": "C"},
        {"url": "http://127.0.0.1:8000/api", "title": "D"},
        {"url": "http://192.168.1.1/", "title": "E"},
        {"url": lang, "title": "F"},
        "kein Objekt",
        {"url": "http://example.org/b", "title": "G", "img_src": "https://tracker.example/bild.png"},
    ]})
    antwort = _app(konto=13).post("/api/browser/suche", json={"q": "x"})
    assert antwort.status_code == 200
    assert antwort.json() == {
        "treffer": [
            {"titel": "A", "url": "https://example.com/a", "inhalt": "Text A"},
            {"titel": "G", "url": "http://example.org/b", "inhalt": "", "bild": "https://tracker.example/bild.png"},
        ],
        "vorschlaege": [],
        "seite": 1,
        "anzahl": 2,
        "hat_mehr": True,
    }


def test_alle_kombinierten_treffer_und_tiefe_seiten_werden_durchgereicht(searxng: dict) -> None:
    """Positivtest: Keine 15er-Trefferkappe und keine 20-Seiten-Sperre in Maunting Search."""
    searxng["antwort"] = _Antwort({"results": [
        {"url": f"https://example.com/{i}", "title": str(i)} for i in range(42)
    ]})
    antwort = _app(konto=14).post("/api/browser/suche", json={"q": "x"})
    daten = antwort.json()
    assert len(daten["treffer"]) == 42
    assert daten["anzahl"] == 42
    assert daten["seite"] == 1
    assert daten["hat_mehr"] is True

    # Tiefe Seite weit jenseits von 20 wird sauber akzeptiert und an SearXNG gereicht
    tiefe = _app(konto=14).post("/api/browser/suche", json={"q": "x", "seite": 150})
    assert tiefe.status_code == 200
    assert tiefe.json()["seite"] == 150
    assert searxng["anfragen"][-1]["params"]["pageno"] == 150


# --- Kategorien, Vorschläge, Wissen und Bilder ------------------------------


def test_kategorie_geht_als_categories_an_searxng(searxng: dict) -> None:
    _app(konto=21).post("/api/browser/suche", json={"q": "sterne", "kategorie": "images"})
    assert searxng["anfragen"][0]["params"]["categories"] == "images"


def test_infobox_wird_zum_wissenspanel(searxng: dict) -> None:
    searxng["antwort"] = _Antwort({
        "results": [],
        "infoboxes": [{
            "infobox": "wikipedia",
            "id": "https://de.wikipedia.org/wiki/SpaceX",
            "content": "SpaceX ist ein US-amerikanisches Raumfahrtunternehmen.",
            "img_src": "https://upload.wikimedia.org/wikipedia/commons/2/2e/SpaceX_logo.png",
            "attributes": [{"label": "Gründung", "value": "14. März 2002"}],
            "urls": [{"title": "Website", "url": "https://spacex.com"}],
        }],
    })
    antwort = _app(konto=22).post("/api/browser/suche", json={"q": "spacex"})
    infobox = antwort.json()["infobox"]
    # Der Titel kommt aus der Adresse des Eintrags, nicht aus dem Feld `infobox`
    # — dort nennt SearXNG nur die Herkunft.
    assert infobox["titel"] == "SpaceX"
    assert infobox["inhalt"] == "SpaceX ist ein US-amerikanisches Raumfahrtunternehmen."
    assert infobox["attribute"] == [{"label": "Gründung", "value": "14. März 2002"}]
    assert {"title": "Wikipedia", "url": "https://de.wikipedia.org/wiki/SpaceX"} in infobox["urls"]
    assert {"title": "Website", "url": "https://spacex.com"} in infobox["urls"]


def test_autocomplete_fragt_den_autocompleter_der_instanz(monkeypatch: pytest.MonkeyPatch, searxng: dict) -> None:
    class Antwort:
        status_code = 200

        @staticmethod
        def json() -> list:
            return ["wetter", ["wetter berlin", "wetter hamburg"]]

    class Client:
        def get(self, url, params=None, headers=None):
            searxng["anfragen"].append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
            return Antwort()

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: Client())
    antwort = _app(konto=23).post("/api/browser/suche/autocomplete", json={"q": "wetter", "sprache": "de"})
    assert antwort.status_code == 200
    assert antwort.json()["vorschlaege"] == ["wetter berlin", "wetter hamburg"]
    assert searxng["anfragen"][-1]["url"] == "http://127.0.0.1:8888/autocompleter"
    assert searxng["anfragen"][-1]["params"]["q"] == "wetter"
    assert searxng["anfragen"][-1]["headers"].get("X-Forwarded-For") == "127.0.0.1"
    assert searxng["anfragen"][-1]["headers"].get("X-Real-IP") == "127.0.0.1"


def test_wissen_holt_zusammenfassung_und_eckdaten(monkeypatch: pytest.MonkeyPatch) -> None:
    gesehen: dict = {}

    class Antwort:
        def __init__(self, daten: dict) -> None:
            self.status_code = 200
            self._daten = daten

        def json(self) -> dict:
            return self._daten

    class Client:
        def get(self, url, params=None, headers=None):
            gesehen[url] = {"params": dict(params or {}), "headers": dict(headers or {})}
            if url.endswith("/w/api.php") and params.get("prop") == "revisions":
                return Antwort({"query": {"pages": {"1": {"revisions": [{"slots": {"main": {"*":
                    "{{Infobox Unternehmen\n| Gruendung = 14. März 2002\n"
                    "| Sitz = Starbase (Boca Chica), Texas\n"
                    "| Umsatz = {{USD|4.6e9}}\n}}\nText"
                }}}]}}}})
            if url.endswith("/w/api.php") and params.get("titles"):
                return Antwort({"query": {"pages": [{"title": "SpaceX"}]}})
            if url.endswith("/w/api.php") and params.get("generator"):
                return Antwort({"query": {"pages": []}})
            if "/page/summary/" in url:
                return Antwort({
                    "title": "SpaceX",
                    "description": "Raumfahrtunternehmen",
                    "extract": "SpaceX ist ein US-amerikanisches Raumfahrtunternehmen.",
                    "content_urls": {"desktop": {"page": "https://de.wikipedia.org/wiki/SpaceX"}},
                    "thumbnail": {"source": "https://upload.wikimedia.org/wikipedia/commons/2/2e/SpaceX_logo.png"},
                })
            raise AssertionError(f"unerwartete Adresse: {url}")

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: Client())
    antwort = _app(konto=24).post("/api/browser/suche/wissen", json={"q": "spacex", "sprache": "de"})
    wissen = antwort.json()["wissen"]
    assert wissen["titel"] == "SpaceX"
    assert wissen["untertitel"] == "Raumfahrtunternehmen"
    assert {"label": "Gruendung", "value": "14. März 2002"} in wissen["attribute"]
    assert {"label": "Sitz", "value": "Starbase (Boca Chica), Texas"} in wissen["attribute"]
    # Ein Wert mit verschachtelter Vorlage ist nicht lesbar und wird nicht gezeigt.
    assert all(f["label"] != "Umsatz" for f in wissen["attribute"])
    assert wissen["urls"] == [{"title": "Wikipedia", "url": "https://de.wikipedia.org/wiki/SpaceX"}]
    # Ein eigener User-Agent, damit Wikipedia den Proxy nicht abweist.
    assert "MauntingSearch" in next(iter(gesehen.values()))["headers"]["User-Agent"]


def test_bild_liefert_nur_adressen_die_die_suche_freigegeben_hat(monkeypatch: pytest.MonkeyPatch) -> None:
    fremd = "https://example.org/freigegeben.png"

    class Antwort:
        status_code = 200
        content = b"\x89PNG\r\n\x1a\n" + b"0" * 32

    class Client:
        def get(self, url, params=None, headers=None):
            return Antwort()

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: Client())

    # Ohne eine Suche ist die Adresse für den Proxy unbekannt.
    antwort = _app(konto=25).get("/api/browser/suche/bild", params={"u": fremd})
    assert antwort.status_code == 404

    ai_web_search_service._merke_bild_url(fremd)
    antwort = _app(konto=26).get("/api/browser/suche/bild", params={"u": fremd})
    assert antwort.status_code == 200
    assert antwort.headers["content-type"] == "image/png"
    assert antwort.headers["cache-control"] == "private, max-age=900"
    assert antwort.headers["x-content-type-options"] == "nosniff"

    # Eine private Adresse geht nie durch.
    antwort = _app(konto=27).get("/api/browser/suche/bild", params={"u": "http://127.0.0.1/x.png"})
    assert antwort.status_code == 404


@pytest.mark.parametrize(
    "koerper",
    [
        {"q": ""},
        {"q": "   "},
        {"q": "x" * 501},
        {"q": "x", "seite": True},
        {"q": "x", "seite": 0},
        {"q": "x", "seite": -5},
        {"q": "x", "seite": "2"},
        {"q": "x", "sicher": "ja"},
        {"q": "x", "sprache": "de_DE"},
        {"q": "x", "ziel": "http://evil.example"},
    ],
)
def test_unpassende_anfragen_erreichen_searxng_nicht(searxng: dict, koerper: dict) -> None:
    antwort = _app(konto=15).post("/api/browser/suche", json=koerper)
    assert antwort.status_code == 422
    assert searxng["anfragen"] == []


def test_zusammenfassung_akzeptiert_ueber_50_treffer_und_reicht_sicher_durch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Positivtest: Keine 50-Treffer-Sperre am Zusammenfassungs-Endpunkt und SafeSearch-Durchreichung."""
    app = FastAPI()
    app.include_router(browser_suche.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=99)
    app.dependency_overrides[verify_csrf] = lambda: None

    gesehen: dict = {}

    async def fake_stream(**kwargs):
        gesehen.update(kwargs)
        yield 'data: {"type": "done"}\n\n'

    monkeypatch.setattr(browser_suche.ai_search_summary_service, "stream_suchzusammenfassung", fake_stream)
    client = TestClient(app)

    grosse_liste = [
        {"index": i + 1, "titel": f"T{i+1}", "url": f"https://example.org/{i+1}", "inhalt": "Text"}
        for i in range(80)
    ]
    resp = client.post(
        "/api/browser/suche/zusammenfassung",
        json={"q": "Kopfhörer", "treffer": grosse_liste, "verlauf": [], "sicher": True, "sprache": "de"},
    )
    assert resp.status_code == 200
    assert len(gesehen["treffer"]) == 80
    assert gesehen["sicher"] is True
    assert gesehen["sprache"] == "de"

    # Negativtest: ungültiges sicher-Feld -> 422
    bad = client.post(
        "/api/browser/suche/zusammenfassung",
        json={"q": "Kopfhörer", "treffer": [], "verlauf": [], "sicher": "ja"},
    )
    assert bad.status_code == 422


def test_ohne_eingerichtete_instanz_503_mit_code(monkeypatch: pytest.MonkeyPatch, searxng: dict) -> None:
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: None)
    antwort = _app(konto=16).post("/api/browser/suche", json={"q": "x"})
    assert antwort.status_code == 503
    assert antwort.json()["detail"]["code"] == "BROWSER_SUCHE_NICHT_EINGERICHTET"


@pytest.mark.parametrize("fehler", [_Antwort({}, status=500), ConnectionError("weg")])
def test_eine_instanz_die_nicht_antwortet_ist_ein_fehler_keine_leere_liste(searxng: dict, fehler) -> None:
    searxng["antwort"] = fehler
    antwort = _app(konto=17).post("/api/browser/suche", json={"q": "x"})
    assert antwort.status_code == 502
    assert antwort.json()["detail"]["code"] == "BROWSER_SUCHE_NICHT_ERREICHBAR"


def test_die_ki_bekommt_bei_fehlern_weiter_eine_leere_liste(searxng: dict) -> None:
    searxng["antwort"] = ConnectionError("weg")
    assert ai_web_search_service._search_searxng("x") == []


def test_die_grenze_gilt_je_konto(searxng: dict) -> None:
    client = _app(konto=18)
    stati = [client.post("/api/browser/suche", json={"q": "x"}).status_code for _ in range(61)]
    assert stati[:60] == [200] * 60
    assert stati[60] == 429
    assert _app(konto=19).post("/api/browser/suche", json={"q": "x"}).status_code == 200


# --- Nachrichten -------------------------------------------------------------

from services import browser_nachrichten_service  # noqa: E402


@pytest.fixture
def nachrichten(searxng: dict, monkeypatch: pytest.MonkeyPatch) -> dict:
    browser_nachrichten_service.vergessen()
    uhr = {"jetzt": 1000.0}
    monkeypatch.setattr(browser_nachrichten_service.time, "monotonic", lambda: uhr["jetzt"])
    searxng["uhr"] = uhr
    yield searxng
    browser_nachrichten_service.vergessen()


def _news(*urls: str) -> _Antwort:
    return _Antwort({"results": [
        {"url": u, "title": f"T {u}", "content": "x" * 500, "publishedDate": "2026-10-09T08:15:00Z"} for u in urls
    ]})


def test_nachrichten_nur_angemeldet(nachrichten: dict) -> None:
    assert _app(angemeldet=False).get("/api/browser/nachrichten").status_code == 401
    assert nachrichten["anfragen"] == []


def test_nachrichten_fragen_je_thema_nach_news_des_tages_mit_sicherer_suche(nachrichten: dict) -> None:
    nachrichten["antwort"] = _news("https://a.example/1")
    antwort = _app(konto=31).get("/api/browser/nachrichten?sprache=de")
    assert antwort.status_code == 200
    assert len(nachrichten["anfragen"]) == len(browser_nachrichten_service.THEMEN)
    begriffe = sorted(a["params"]["q"] for a in nachrichten["anfragen"])
    assert begriffe == sorted(t["de"] for t in browser_nachrichten_service.THEMEN.values())
    for a in nachrichten["anfragen"]:
        assert a["params"]["categories"] == "news"
        assert a["params"]["time_range"] == "day"
        assert a["params"]["safesearch"] == 2
        assert a["params"]["language"] == "de"
    eintrag = antwort.json()["themen"]["technik"][0]
    assert eintrag == {
        "titel": "T https://a.example/1",
        "url": "https://a.example/1",
        "inhalt": "x" * browser_nachrichten_service.INHALT_MAX,
        "zeit": "2026-10-09T08:15:00+00:00",
    }


def test_nachrichten_nur_https_ohne_doppelte(nachrichten: dict) -> None:
    nachrichten["antwort"] = _news("http://a.example/1", "https://b.example/2", "https://b.example/2", "https://c.example/3")
    themen = _app(konto=32).get("/api/browser/nachrichten").json()["themen"]
    assert [e["url"] for e in themen["sport"]] == ["https://b.example/2", "https://c.example/3"]


def test_nachrichten_holen_hoechstens_alle_dreissig_minuten(nachrichten: dict) -> None:
    nachrichten["antwort"] = _news("https://a.example/1")
    client = _app(konto=33)
    client.get("/api/browser/nachrichten?sprache=de")
    themen = len(browser_nachrichten_service.THEMEN)
    nachrichten["uhr"]["jetzt"] += browser_nachrichten_service.FRISCH_S - 1
    client.get("/api/browser/nachrichten?sprache=de")
    _app(konto=34).get("/api/browser/nachrichten?sprache=de")
    assert len(nachrichten["anfragen"]) == themen
    nachrichten["uhr"]["jetzt"] += 2
    client.get("/api/browser/nachrichten?sprache=de")
    assert len(nachrichten["anfragen"]) == 2 * themen


def test_nachrichten_kennen_nur_zwei_sprachen(nachrichten: dict) -> None:
    _app(konto=35).get("/api/browser/nachrichten?sprache=fr")
    _app(konto=35).get("/api/browser/nachrichten?sprache=xy")
    assert {a["params"]["language"] for a in nachrichten["anfragen"]} == {"en"}
    assert len(nachrichten["anfragen"]) == len(browser_nachrichten_service.THEMEN)
    assert _app(konto=35).get("/api/browser/nachrichten?sprache=deu").status_code == 422


def test_scheitert_searxng_bleibt_der_alte_stand(nachrichten: dict) -> None:
    nachrichten["antwort"] = _news("https://a.example/1")
    client = _app(konto=36)
    erster = client.get("/api/browser/nachrichten").json()
    nachrichten["uhr"]["jetzt"] += browser_nachrichten_service.FRISCH_S + 1
    nachrichten["antwort"] = ConnectionError("weg")
    antwort = client.get("/api/browser/nachrichten")
    assert antwort.status_code == 200
    assert antwort.json() == erster
    # Vor dem nächsten Versuch vergehen zwei Minuten.
    vorher = len(nachrichten["anfragen"])
    client.get("/api/browser/nachrichten")
    assert len(nachrichten["anfragen"]) == vorher


def test_ohne_stand_und_ohne_searxng_ein_fehler_mit_code(nachrichten: dict) -> None:
    nachrichten["antwort"] = ConnectionError("weg")
    antwort = _app(konto=37).get("/api/browser/nachrichten")
    assert antwort.status_code == 502
    assert antwort.json()["detail"]["code"] == "BROWSER_NACHRICHTEN_NICHT_ERREICHBAR"


def test_nachrichten_ohne_eingerichtete_instanz(monkeypatch: pytest.MonkeyPatch, nachrichten: dict) -> None:
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: None)
    antwort = _app(konto=38).get("/api/browser/nachrichten")
    assert antwort.status_code == 503
    assert antwort.json()["detail"]["code"] == "BROWSER_NACHRICHTEN_NICHT_EINGERICHTET"
    assert nachrichten["anfragen"] == []


def test_ein_unlesbares_datum_faellt_weg(nachrichten: dict) -> None:
    nachrichten["antwort"] = _Antwort({"results": [
        {"url": "https://a.example/1", "title": "A", "publishedDate": "gestern"},
        {"url": "https://a.example/2", "title": "B", "publishedDate": 12},
    ]})
    themen = _app(konto=39).get("/api/browser/nachrichten").json()["themen"]
    assert [e["zeit"] for e in themen["politik"]] == [None, None]


def test_suche_weicht_bei_unresponsive_engines_auf_direkt_fallback_aus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wenn SearXNG zwar HTTP 200 liefert, alle Upstream-Engines aber in CAPTCHAs/429s
    stecken (`unresponsive_engines`), liefert Maunting Search trotzdem Fallback-Treffer.
    """
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: None)
    monkeypatch.setattr(ai_web_search_service, "_search_duckduckgo", lambda q, limit=15: [])

    class Client:
        def get(self, url, params=None, headers=None):
            if url == "http://127.0.0.1:8888/search":
                return _Antwort({
                    "results": [],
                    "unresponsive_engines": [["duckduckgo", "CAPTCHA"], ["google", "HTTP 403"]],
                })
            if "wikipedia.org/w/api.php" in url:
                return _Antwort({
                    "query": {
                        "search": [
                            {"title": "Grand Theft Auto VI", "snippet": "Angekündigtes Videospiel von Rockstar Games."}
                        ]
                    }
                })
            raise AssertionError(f"Unerwarteter Aufruf: {url}")

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: Client())
    antwort = _app(konto=40).post("/api/browser/suche", json={"q": "wann kommt GTA 6", "sprache": "de"})
    assert antwort.status_code == 200
    treffer = antwort.json()["treffer"]
    assert len(treffer) == 1
    assert treffer[0]["titel"] == "Grand Theft Auto VI"
    assert treffer[0]["url"] == "https://de.wikipedia.org/wiki/Grand_Theft_Auto_VI"


def test_wissen_autocomplete_500_zeichen_header_safesearch_und_treffer_schutzdeckel(
    searxng: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Positiv- & Negativtests für 500er-Anfragen, X-MSM-SafeSearch und DoS-Schutzgrenzen."""
    lang = "q " * 175  # 350 Zeichen
    client = _app(konto=41)

    r_ac = client.post("/api/browser/suche/autocomplete", json={"q": lang.strip()})
    assert r_ac.status_code == 200

    monkeypatch.setattr(ai_web_search_service, "wikipedia_wissen", lambda *_a, **_kw: None)
    r_wi = client.post("/api/browser/suche/wissen", json={"q": lang.strip()})
    assert r_wi.status_code == 200

    # Header X-MSM-SafeSearch erzwingt safesearch=2 selbst bei clientseitigem sicher=False
    r_hdr = client.post(
        "/api/browser/suche",
        json={"q": "test", "sicher": False},
        headers={"X-MSM-SafeSearch": "1"},
    )
    assert r_hdr.status_code == 200
    assert searxng["anfragen"][-1]["params"].get("safesearch") == 2

    # Übermäßige Trefferliste (> 250) wird als DoS-Schutz mit 422 abgewiesen
    app = FastAPI()
    app.include_router(browser_suche.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=42)
    app.dependency_overrides[verify_csrf] = lambda: None
    zu_viele = [
        {"index": i + 1, "titel": f"T{i+1}", "url": f"https://example.org/{i+1}", "inhalt": "x"}
        for i in range(251)
    ]
    r_dos = TestClient(app).post(
        "/api/browser/suche/zusammenfassung",
        json={"q": "test", "treffer": zu_viele, "verlauf": []},
    )
    assert r_dos.status_code == 422


def test_kartenbilder_loest_parallel_auf_registriert_proxy_und_respektiert_safesearch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aufrufe: list[dict] = []
    vorab_geladen: list[str] = []

    def fake_searxng_ergebnis(query: str, **kwargs):
        aufrufe.append({"query": query, **kwargs})
        if query == "Sennheiser Accentum Plus":
            return {"treffer": [{"url": "https://shop.example/1", "bild": "https://cdn.example/sennheiser.jpg"}]}
        if query == "Sony WH-1000XM4":
            return {"treffer": [{"url": "https://shop.example/2", "bildOriginal": "https://cdn.example/sony.webp"}]}
        if query == "Offline Produkt":
            raise ai_web_search_service.WebSearchUnavailable("AI_WEB_SEARCH_UNREACHABLE")
        return {"treffer": []}

    def fake_hole_such_bild(url: str, *, require_allowlist: bool = True):
        assert require_allowlist is False
        vorab_geladen.append(url)
        return (b"img", "image/jpeg")

    monkeypatch.setattr(ai_web_search_service, "searxng_ergebnis", fake_searxng_ergebnis)
    monkeypatch.setattr(ai_web_search_service, "hole_such_bild", fake_hole_such_bild)
    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()

    client = _app(konto=43)
    antwort = client.post(
        "/api/browser/suche/kartenbilder",
        json={
            "titel": [
                "Sennheiser Accentum Plus",
                "Sony WH-1000XM4",
                "Sennheiser Accentum Plus",
                "Ohne Bild",
                "Offline Produkt",
            ],
            "sicher": False,
            "sprache": "de",
        },
        headers={"X-MSM-SafeSearch": "1"},
    )
    assert antwort.status_code == 200
    assert antwort.json() == {
        "bilder": {
            "Sennheiser Accentum Plus": "https://cdn.example/sennheiser.jpg",
            "Sony WH-1000XM4": "https://cdn.example/sony.webp",
            "Ohne Bild": None,
            "Offline Produkt": None,
        }
    }
    assert len(aufrufe) == 4
    assert all(
        a["kategorie"] == "images"
        and a["limit"] == 5
        and a["sicher"] is True
        and a.get("nur_searxng") is True
        for a in aufrufe
    )
    assert set(vorab_geladen) == {"https://cdn.example/sennheiser.jpg", "https://cdn.example/sony.webp"}
    with ai_web_search_service._bild_lock:
        assert "https://cdn.example/sennheiser.jpg" in ai_web_search_service._bild_urls
        assert "https://cdn.example/sony.webp" in ai_web_search_service._bild_urls


def test_kartenbilder_probiert_bis_zu_drei_kandidaten_und_faellt_sauber_zurueck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blockierte oder kaputte Bildkandidaten fallen auf den naechsten gültigen Kandidaten zurück."""
    versuche: list[str] = []

    def fake_searxng_ergebnis(query: str, **kwargs):
        if query == "Fallback Produkt":
            return {
                "treffer": [
                    {"bild": "http://127.0.0.1/intern.png"},
                    {"bild": "https://cdn.example/kaputt-1.jpg", "bildOriginal": "https://cdn.example/kaputt-1.jpg"},
                    {"bild": "https://cdn.example/ausnahme.jpg"},
                    {"bild": "https://cdn.example/funktionierendes.webp"},
                    {"bild": "https://cdn.example/vierter.jpg"},
                ]
            }
        return {
            "treffer": [
                {"bild": "https://cdn.example/a.jpg"},
                {"bild": "https://cdn.example/b.jpg"},
                {"bild": "https://cdn.example/c.jpg"},
                {"bild": "https://cdn.example/d.jpg"},
            ]
        }

    def fake_hole_such_bild(url: str, *, require_allowlist: bool = True):
        assert require_allowlist is False
        versuche.append(url)
        if url == "https://cdn.example/ausnahme.jpg":
            raise RuntimeError("kaputt")
        if url == "https://cdn.example/funktionierendes.webp":
            return (b"RIFF....", "image/webp")
        return None

    monkeypatch.setattr(ai_web_search_service, "searxng_ergebnis", fake_searxng_ergebnis)
    monkeypatch.setattr(ai_web_search_service, "hole_such_bild", fake_hole_such_bild)
    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()

    client = _app(konto=45)
    antwort = client.post(
        "/api/browser/suche/kartenbilder",
        json={"titel": ["Fallback Produkt", "Alle Kaputt"]},
    )
    assert antwort.status_code == 200
    assert antwort.json() == {
        "bilder": {
            "Fallback Produkt": "https://cdn.example/funktionierendes.webp",
            "Alle Kaputt": None,
        }
    }
    # Maximal 3 Kandidaten je Titel (ohne private URLs und Duplikate)
    assert versuche == [
        "https://cdn.example/kaputt-1.jpg",
        "https://cdn.example/ausnahme.jpg",
        "https://cdn.example/funktionierendes.webp",
        "https://cdn.example/a.jpg",
        "https://cdn.example/b.jpg",
        "https://cdn.example/c.jpg",
    ]
    # Fehlgeschlagene Kandidaten verschmutzen die Allowlist nicht — nur der Gewinner wird gemerkt.
    with ai_web_search_service._bild_lock:
        assert "https://cdn.example/funktionierendes.webp" in ai_web_search_service._bild_urls
        for gescheitert in (
            "https://cdn.example/kaputt-1.jpg",
            "https://cdn.example/ausnahme.jpg",
            "https://cdn.example/a.jpg",
            "https://cdn.example/b.jpg",
            "https://cdn.example/c.jpg",
        ):
            assert gescheitert not in ai_web_search_service._bild_urls


def test_kartenbilder_spart_brave_api_und_nutzt_redis_bilddatencache_ueber_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`suche_kartenbilder` ruft nie Brave auf; zweiter Worker bedient Bilddaten direkt aus Redis."""
    from services import redis_backplane

    redis_store: dict[str, str] = {}
    http_urls: list[str] = []

    class FakeRedis:
        def setex(self, key: str, ttl: int, value: str) -> None:
            assert ttl == 900
            redis_store[key] = value

        def exists(self, key: str) -> int:
            return 1 if key in redis_store else 0

        def get(self, key: str) -> str | None:
            return redis_store.get(key)

    class FakeResp:
        def __init__(self, status_code: int = 200, *, json_data=None, content: bytes = b"") -> None:
            self.status_code = status_code
            self._json = json_data
            self.content = content
            self.is_redirect = False
            self.headers: dict[str, str] = {}

        def json(self):
            return self._json

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"X" * 24

    class FakeClient:
        def get(self, url: str, params=None, headers=None, follow_redirects=False):
            http_urls.append(url)
            if url == "http://127.0.0.1:8888/search":
                return FakeResp(
                    json_data={
                        "results": [
                            {
                                "url": "https://shop.example/p1",
                                "title": "Produkt",
                                "img_src": "https://cdn.example/gewinner.png",
                            }
                        ]
                    }
                )
            if url == "https://cdn.example/kaputt.png":
                return FakeResp(status_code=404)
            if url == "https://cdn.example/gewinner.png":
                return FakeResp(status_code=200, content=png_bytes)
            raise AssertionError(f"Unerwartete URL (z. B. Brave API): {url}")

    def verbotener_brave_aufruf(*_a, **_kw):
        raise AssertionError("Brave API darf bei suche_kartenbilder nicht aufgerufen werden")

    monkeypatch.setattr(redis_backplane, "get_sync_redis", lambda: FakeRedis())
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "brave-secret-key")
    monkeypatch.setattr(ai_web_search_service, "_apis_aktiv_fuer_instanz", lambda _u: True)
    monkeypatch.setattr(ai_web_search_service, "_brave_kategorie_treffer", verbotener_brave_aufruf)
    monkeypatch.setattr(ai_web_search_service, "_is_safe_public_url", lambda _u: True)
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())

    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()
        ai_web_search_service._bild_daten_cache.clear()

    client = _app(konto=46)
    res = client.post("/api/browser/suche/kartenbilder", json={"titel": ["Nur SearXNG Produkt"]})
    assert res.status_code == 200
    assert res.json() == {"bilder": {"Nur SearXNG Produkt": "https://cdn.example/gewinner.png"}}
    assert http_urls == [
        "http://127.0.0.1:8888/search",
        "https://cdn.example/gewinner.png",
    ]

    # Zweiter Worker hat leeren RAM-Cache -> GET /suche/bild bedient direkt aus Redis ohne HTTP-Fetch
    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()
        ai_web_search_service._bild_daten_cache.clear()

    http_vorher = len(http_urls)
    bild_res = _app(konto=47).get(
        "/api/browser/suche/bild", params={"u": "https://cdn.example/gewinner.png"}
    )
    assert bild_res.status_code == 200
    assert bild_res.content == png_bytes
    assert bild_res.headers["content-type"] == "image/png"
    assert bild_res.headers["x-content-type-options"] == "nosniff"
    assert len(http_urls) == http_vorher


def test_kartenbilder_lehnt_leere_oder_zu_grosse_listen_ab() -> None:
    client = _app(konto=44)
    assert client.post("/api/browser/suche/kartenbilder", json={"titel": []}).status_code == 422
    assert (
        client.post(
            "/api/browser/suche/kartenbilder",
            json={"titel": [f"Produkt {i}" for i in range(7)]},
        ).status_code
        == 422
    )
