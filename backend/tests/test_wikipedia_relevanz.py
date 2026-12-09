"""Die Wissenskarte zeigt nur, was zur Anfrage gehört.

Der alte Weg nahm den ersten MediaWiki-Volltexttreffer. „GTA 6“ konnte so bei
einem Lied oder einer Band landen. Diese Tests halten die Zuordnung fest:
Titel, Weiterleitung, Kürzel und Zahl müssen die Anfrage tragen; eine
Begriffsklärung bleibt leer.
"""

from __future__ import annotations

import urllib.parse

import pytest

from services import ai_web_search_service as dienst


class Antwort:
    def __init__(self, daten: dict, status: int = 200) -> None:
        self.status_code = status
        self._daten = daten

    def json(self) -> dict:
        return self._daten


class Client:
    """Bildet die drei Wikipedia-Aufrufe nach und zählt sie."""

    def __init__(
        self,
        *,
        titel: dict[str, dict] | None = None,
        kandidaten: dict[str, list[dict]] | None = None,
        summaries: dict[str, dict] | None = None,
        wikitext: str = "Text ohne Infobox",
    ) -> None:
        self.titel = titel or {}
        self.kandidaten = kandidaten or {}
        self.summaries = summaries or {}
        self.wikitext = wikitext
        self.anfragen: list[dict] = []

    def get(self, url: str, *, params=None, headers=None) -> Antwort:
        p = dict(params or {})
        self.anfragen.append({"url": url, "params": p})
        if "/api/rest_v1/page/summary/" in url:
            roh = url.rsplit("/", 1)[-1]
            name = urllib.parse.unquote(roh).replace("_", " ")
            return Antwort(self.summaries.get(name, {}))
        if p.get("prop") == "revisions":
            return Antwort(
                {"query": {"pages": {"1": {"revisions": [{"slots": {"main": {"*": self.wikitext}}}]}}}}
            )
        if p.get("titles"):
            roh_titles = str(p["titles"])
            if "|" in roh_titles:
                pages: list[dict] = []
                redirects: list[dict] = []
                for einzel in roh_titles.split("|"):
                    treffer = self.titel.get(einzel)
                    if treffer is None:
                        pages.append({"title": einzel, "missing": True})
                        continue
                    q = treffer.get("query") or {}
                    pages.extend(q.get("pages") or [])
                    redirects.extend(q.get("redirects") or [])
                return Antwort({"query": {"pages": pages, **({"redirects": redirects} if redirects else {})}})
            treffer = self.titel.get(roh_titles)
            if treffer is None:
                return Antwort({"query": {"pages": [{"title": roh_titles, "missing": True}]}})
            return Antwort(treffer)
        if p.get("generator") == "search":
            return Antwort({"query": {"pages": self.kandidaten.get(str(p["gsrsearch"]), [])}})
        raise AssertionError(f"unerwartete Anfrage: {url} {p}")


def _seite(titel: str, *, begriffsklaerung: bool = False, aliase: tuple[str, ...] = ()) -> dict:
    daten: dict = {
        "query": {
            "pages": [
                {
                    "title": titel,
                    "pageprops": {"disambiguation": ""} if begriffsklaerung else {},
                }
            ]
        }
    }
    if aliase:
        daten["query"]["redirects"] = [{"from": alias, "to": titel} for alias in aliase]
    return daten


def _kandidat(titel: str, beschreibung: str = "", *, begriffsklaerung: bool = False) -> dict:
    return {
        "title": titel,
        "description": beschreibung,
        "pageprops": {"disambiguation": ""} if begriffsklaerung else {},
    }


def _summary(titel: str, beschreibung: str = "", *, typ: str = "standard") -> dict:
    return {
        "title": titel,
        "description": beschreibung,
        "type": typ,
        "extract": f"{titel} ist ein Artikel.",
        "content_urls": {
            "desktop": {"page": f"https://de.wikipedia.org/wiki/{urllib.parse.quote(titel.replace(' ', '_'))}"}
        },
    }


@pytest.fixture(autouse=True)
def _cache_leeren() -> None:
    with dienst._wissen_lock:
        dienst._wissen_cache.clear()


def _einbauen(monkeypatch: pytest.MonkeyPatch, client: Client) -> Client:
    monkeypatch.setattr(dienst, "_http_client", lambda: client)
    return client


def test_gta_6_zeigt_grand_theft_auto_vi(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _einbauen(
        monkeypatch,
        Client(
            titel={"GTA 6": _seite("Grand Theft Auto VI", aliase=("GTA 6",))},
            summaries={"Grand Theft Auto VI": _summary("Grand Theft Auto VI", "Action-Adventure")},
        ),
    )

    wissen = dienst.wikipedia_wissen("GTA 6", sprache="de")

    assert wissen is not None
    assert wissen["titel"] == "Grand Theft Auto VI"
    assert len(client.anfragen) <= 3


def test_gta_6_waehlt_keinen_saenger(monkeypatch: pytest.MonkeyPatch) -> None:
    _einbauen(
        monkeypatch,
        Client(
            titel={},
            kandidaten={
                "GTA 6": [
                    _kandidat("GTA", "Lied des Sängers"),
                    _kandidat("GTA 6 (Lied)", "Lied"),
                    _kandidat("Grand Theft Auto VI", "Action-Adventure-Spiel"),
                ]
            },
            summaries={"Grand Theft Auto VI": _summary("Grand Theft Auto VI", "Action-Adventure-Spiel")},
        ),
    )

    wissen = dienst.wikipedia_wissen("GTA 6", sprache="de")

    assert wissen is not None
    assert wissen["titel"] == "Grand Theft Auto VI"


def test_begriffsklaerung_bleibt_leer(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _einbauen(
        monkeypatch,
        Client(titel={"Mercury": _seite("Mercury", begriffsklaerung=True)}),
    )

    assert dienst.wikipedia_wissen("Mercury", sprache="de") is None
    assert len(client.anfragen) == 1


def test_albert_einstein(monkeypatch: pytest.MonkeyPatch) -> None:
    _einbauen(
        monkeypatch,
        Client(
            titel={"Albert Einstein": _seite("Albert Einstein")},
            summaries={"Albert Einstein": _summary("Albert Einstein", "Physiker")},
        ),
    )

    wissen = dienst.wikipedia_wissen("Albert Einstein", sprache="de")

    assert wissen is not None
    assert wissen["titel"] == "Albert Einstein"


def test_kleinschreibung_und_nvidia(monkeypatch: pytest.MonkeyPatch) -> None:
    _einbauen(
        monkeypatch,
        Client(
            titel={"berlin": _seite("Berlin"), "NVIDIA": _seite("NVIDIA")},
            summaries={"Berlin": _summary("Berlin", "Hauptstadt"), "NVIDIA": _summary("NVIDIA", "Unternehmen")},
        ),
    )

    assert dienst.wikipedia_wissen("berlin", sprache="de")["titel"] == "Berlin"
    with dienst._wissen_lock:
        dienst._wissen_cache.clear()
    assert dienst.wikipedia_wissen("NVIDIA", sprache="de")["titel"] == "NVIDIA"


def test_ohne_treffer_bleibt_leer(monkeypatch: pytest.MonkeyPatch) -> None:
    _einbauen(monkeypatch, Client(titel={}, kandidaten={"asdfgh": []}))

    assert dienst.wikipedia_wissen("asdfgh", sprache="de") is None


def test_zweiter_aufruf_kommt_aus_dem_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _einbauen(
        monkeypatch,
        Client(
            titel={"Berlin": _seite("Berlin")},
            summaries={"Berlin": _summary("Berlin", "Hauptstadt")},
        ),
    )

    erster = dienst.wikipedia_wissen("Berlin", sprache="de")
    anzahl = len(client.anfragen)
    zweiter = dienst.wikipedia_wissen("Berlin", sprache="de")

    assert zweiter == erster
    assert len(client.anfragen) == anzahl


def test_infobox_mit_teilbegriff_wird_verworfen() -> None:
    assert dienst._infobox_ist_teilbegriff("GTA 6", "GTA") is True
    assert dienst._infobox_ist_teilbegriff("GTA 6", "Grand Theft Auto VI") is False
    assert dienst._infobox_ist_teilbegriff("Hauptstadt von Frankreich", "Paris") is False


class SearxClient:
    """Eine SearXNG-Antwort mit Treffern und einer Infobox."""

    def __init__(self, infobox_id: str) -> None:
        self.infobox_id = infobox_id

    def get(self, url: str, *, params=None, headers=None) -> Antwort:
        return Antwort(
            {
                "results": [
                    {"title": "GTA 6 – alles zum Release", "url": "https://example.org/gta6", "content": "Auszug"}
                ],
                "suggestions": [],
                "infoboxes": [
                    {
                        "infobox": "wikipedia",
                        "id": self.infobox_id,
                        "content": "Ein Eintrag aus Wikipedia.",
                        "urls": [{"title": "Wikipedia", "url": self.infobox_id}],
                    }
                ],
            }
        )


def test_searxng_infobox_mit_falscher_entitaet_faellt(monkeypatch: pytest.MonkeyPatch) -> None:
    """„Wann kommt GTA 6?“ darf nicht den Musikproduzenten GTA zeigen.

    Die Such-Infobox lief bisher nur durch die Teilbegriff-Prüfung; der
    Klammerzusatz „(music producer)“ passiert sie. Jetzt gilt dieselbe
    Titelprüfung wie im bewerteten Wikipedia-Pfad.
    """
    monkeypatch.setattr(
        dienst, "_http_client", lambda: SearxClient("https://en.wikipedia.org/wiki/GTA_(music_producer)")
    )
    monkeypatch.setattr(dienst, "api_key", lambda: None)

    erg = dienst._searxng_ergebnis_berechnen("wann kommt gta 6", s_url="http://127.0.0.1:8888", sprache="de")

    assert "infobox" not in erg


def test_searxng_infobox_mit_passender_entitaet_bleibt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        dienst, "_http_client", lambda: SearxClient("https://de.wikipedia.org/wiki/Grand_Theft_Auto_VI")
    )
    monkeypatch.setattr(dienst, "api_key", lambda: None)

    erg = dienst._searxng_ergebnis_berechnen("wann kommt gta 6", s_url="http://127.0.0.1:8888", sprache="de")

    assert erg.get("infobox", {}).get("titel") == "Grand Theft Auto VI"


def test_gta_6_release_modifier_findet_grand_theft_auto_vi(monkeypatch: pytest.MonkeyPatch) -> None:
    # Ohne starre Suffix-Wortlisten bleibt der bereinigte Text erhalten, während
    # Wikipedia über Kandidatensuche und sprachneutrale Titel-in-Anfrage-Prüfung auflöst.
    assert dienst.extrahiere_wissens_begriff("  „GTA 6 Release?!“  ") == "GTA 6 Release"
    assert dienst.extrahiere_wissens_begriff("Test?") == "Test"
    assert dienst._wiki_titel_passt("GTA 6 PC Release 2026", "Grand Theft Auto VI") is True
    assert dienst._wiki_titel_passt("Wie koche ich Gulasch?", "Gulasch") is True
    assert dienst._wiki_titel_passt("Wann kommt GTA 6?", "GTA") is False

    _einbauen(
        monkeypatch,
        Client(
            titel={"GTA 6 Release": None},
            kandidaten={"GTA 6 Release": [_kandidat("Grand Theft Auto VI", "Action-Adventure-Videospiel")]},
            summaries={"Grand Theft Auto VI": _summary("Grand Theft Auto VI", "Action-Adventure-Videospiel")},
            wikitext=(
                "{{Infobox Computer- und Videospiel\n"
                "| Bild = GTA6.png\n"
                "| Genre = [[Action-Adventure]], [[Open World]]\n"
                "| Entwickler = [[Rockstar North]]\n"
                "}}\n"
                "[[Grand Theft Auto VI]] wird von [[Rockstar Games]] veröffentlicht."
            ),
        ),
    )

    wissen = dienst.wikipedia_wissen("GTA 6 Release", sprache="de")

    assert wissen is not None
    assert wissen["titel"] == "Grand Theft Auto VI"
    assert all(a["label"] not in ("Beschreibung", "Description", "Bild") for a in wissen["attribute"])
    assert {"label": "Genre", "value": "Action-Adventure, Open World"} in wissen["attribute"]
    assert wissen.get("verwandte") == ["Action-Adventure", "Open World", "Rockstar North", "Rockstar Games"]


def test_searxng_infobox_bei_satzfrage_und_ablehnung_falscher_einzelwoerter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positiv- & Negativtest: Satzfragen behalten passende Infoboxen, Fragewörter/Zahlen fallen durch."""
    monkeypatch.setattr(dienst, "api_key", lambda: None)

    monkeypatch.setattr(
        dienst, "_http_client", lambda: SearxClient("https://de.wikipedia.org/wiki/Gulasch")
    )
    erg_gulasch = dienst._searxng_ergebnis_berechnen(
        "Wie koche ich Gulasch?", s_url="http://127.0.0.1:8888", sprache="de"
    )
    assert erg_gulasch.get("infobox", {}).get("titel") == "Gulasch"

    monkeypatch.setattr(
        dienst, "_http_client", lambda: SearxClient("https://de.wikipedia.org/wiki/Eisen")
    )
    erg_eisen = dienst._searxng_ergebnis_berechnen(
        "Was ist Eisen?", s_url="http://127.0.0.1:8888", sprache="de"
    )
    assert erg_eisen.get("infobox", {}).get("titel") == "Eisen"

    # Negativtests: Fragewörter, Funktionswörter und Jahreszahlen werden niemals als Entität akzeptiert
    assert dienst._wiki_titel_passt("Wann kommt GTA 6?", "Wann") is False
    assert dienst._wiki_titel_passt("GTA 6 PC Release 2026", "2026") is False
    assert dienst._wiki_titel_passt("Was ist Eisen?", "ist") is False
    assert dienst._wiki_titel_passt("Was ist Eisen?", "Was") is False
    # Großgeschriebene Kurz-Akronyme bleiben erhalten
    assert dienst._wiki_titel_passt("AMD Treiber installieren", "AMD") is True


def test_mehrwort_zahlenschutz_und_abdeckungs_scoring() -> None:
    """Positiv- & Negativtests: Versionszahlen schließen den Basisartikel aus; längere Spannen siegen."""
    assert dienst._wiki_titel_passt("GTA 6 Release", "Grand Theft Auto") is False
    assert dienst._wiki_titel_passt("GTA 6 Release", "Grand Theft Auto VI") is True
    assert dienst._wiki_titel_passt("PlayStation 5 Pro Preis", "PlayStation") is False
    assert dienst._wiki_titel_passt("PlayStation 5 Pro Preis", "PlayStation 5") is True
    assert dienst._wiki_titel_passt("Albert Einstein 1905", "Albert Einstein") is True
    assert (
        dienst._wiki_match_guete("Visual Studio Code installieren", "Visual Studio Code")
        > dienst._wiki_match_guete("Visual Studio Code installieren", "Visual Studio")
    )


def test_gta_6_release_bevorzugt_gta_vi_vor_serienartikel(monkeypatch: pytest.MonkeyPatch) -> None:
    """Selbst wenn Wikipedia zuerst den Serienartikel liefert, gewinnt Grand Theft Auto VI."""
    _einbauen(
        monkeypatch,
        Client(
            titel={},
            kandidaten={
                "GTA 6 Release": [
                    _kandidat("Grand Theft Auto", "Computerspielreihe von Rockstar Games"),
                    _kandidat("Grand Theft Auto VI", "Action-Adventure-Videospiel"),
                ]
            },
            summaries={"Grand Theft Auto VI": _summary("Grand Theft Auto VI", "Action-Adventure-Videospiel")},
        ),
    )

    wissen = dienst.wikipedia_wissen("GTA 6 Release", sprache="de")
    assert wissen is not None
    assert wissen["titel"] == "Grand Theft Auto VI"


def test_satzfrage_loest_per_spannen_batch_trotz_verrauschter_volltextsuche(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Natürliche Satzfrage nutzt den Batch-Lookup vor der verrauschten Volltextsuche."""
    _einbauen(
        monkeypatch,
        Client(
            titel={"GTA 6": _seite("Grand Theft Auto VI", aliase=("GTA 6",))},
            kandidaten={
                "Wann kommt GTA 6": [
                    _kandidat("Mod (Computerspiele)", "Spielmodifikation"),
                    _kandidat("Battle Royale", "Genre"),
                ]
            },
            summaries={"Grand Theft Auto VI": _summary("Grand Theft Auto VI", "Action-Adventure-Videospiel")},
        ),
    )

    wissen = dienst.wikipedia_wissen("Wann kommt GTA 6?", sprache="de")
    assert wissen is not None
    assert wissen["titel"] == "Grand Theft Auto VI"


def test_spannen_batch_lehnt_begriffsklaerung_und_klammer_fremdartikel_ab(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negativtest: Batch-Weiterleitungen auf Fremdartikel mit Klammerzusatz oder BKLs werden verworfen."""
    _einbauen(
        monkeypatch,
        Client(
            titel={
                "GTA 6": _seite("GTA (Band)", aliase=("GTA 6",)),
                "kommt GTA": _seite("Kommt GTA", begriffsklaerung=True),
            },
            kandidaten={"Wann kommt GTA 6": []},
            summaries={"GTA (Band)": _summary("GTA (Band)", "Musikgruppe")},
        ),
    )

    assert dienst.wikipedia_wissen("Wann kommt GTA 6?", sprache="de") is None

