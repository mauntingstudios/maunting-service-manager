"""Was die KI ueber MSM sagt, muss aus der Doku stammen — also muss die Doku
ankommen.

Diese Datei sichert die Zusagen, an denen der Korpus still scheitern koennte,
ohne dass es jemand merkt: eine Seite, die keine Abschnitte mehr liefert, eine
Gliederung, die von der gerenderten Seite abweicht, ein Suchbegriff, den nur
die ASCII-Umschreibung in der Sprachdatei verhindert. Jeder dieser Faelle
erzeugt beim Benutzer dieselbe Antwort — eine erfundene.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

from services import ai_action_service, ai_context_service
from services import ai_docs_corpus as korpus
from services.ai_action_errors import AiActionValidationError

FRONTEND = korpus.WURZEL / "frontend" / "src"


def test_every_page_delivers_sections() -> None:
    """Keine Seite darf leer ankommen.

    Ein leeres Verzeichnis waere die schlimmste Form des Ausfalls: das Modell
    bekaeme ein gueltiges Ergebnis und schloesse daraus, in der Doku stehe
    nichts.
    """
    for schluessel in korpus.SEITEN:
        verzeichnis = korpus.verzeichnis(schluessel)
        assert verzeichnis["sections"], schluessel
        assert all(a["chars"] > 0 for a in verzeichnis["sections"]), schluessel


def test_a_missing_source_is_reported_not_swallowed() -> None:
    """"Konnte nicht lesen" und "steht nichts drin" sind zwei Auskuenfte.

    Nur eine davon darf das Modell weitergeben. Dieselbe Unterscheidung wie bei
    `web_search`, das bei Ausfall `available: false` meldet statt einer leeren
    Trefferliste.
    """
    with pytest.raises(korpus.DokuNichtVerfuegbar):
        korpus.abschnitte("gibt-es-nicht")


def test_missing_markdown_file_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    fehlend = korpus.SEITEN["hoster-api"].__class__(
        schluessel="hoster-api",
        titel="x",
        route="/docs/hoster-api",
        quelle="markdown",
        datei=Path("/gibt/es/nicht/hoster-api.md"),
    )
    monkeypatch.setitem(korpus.SEITEN, "hoster-api", fehlend)
    korpus._cache.pop("hoster-api", None)
    with pytest.raises(korpus.DokuNichtVerfuegbar):
        korpus.abschnitte("hoster-api")
    korpus._cache.pop("hoster-api", None)


def test_the_privacy_order_is_the_rendered_order_not_the_json_order() -> None:
    """`Privacy.tsx` rendert anders, als `de.json` sortiert.

    Im JSON stehen `hoster` und `credentials` am Ende, auf der Seite in der
    Mitte — und die uebrigen Abschnitte tragen Nummern im Ueberschriftentext.
    Wer die JSON-Reihenfolge ausgibt, behauptet eine Gliederung, die kein
    Mensch je zu sehen bekommt.
    """
    quelle = (FRONTEND / "pages" / "Privacy.tsx").read_text(encoding="utf-8")
    gerendert = tuple(
        dict.fromkeys(re.findall(r"privacyPolicy\.sections\.(\w+)\.heading", quelle))
    )
    assert korpus.SEITEN["datenschutz"].reihenfolge == gerendert


def test_the_oauth_order_is_the_rendered_order() -> None:
    quelle = (FRONTEND / "pages" / "docs" / "OAuthDocs.tsx").read_text(encoding="utf-8")
    gerendert = tuple(
        dict.fromkeys(re.findall(r'id="oauth-docs-([\w-]+)"', quelle))
    )
    assert korpus.SEITEN["oauth"].reihenfolge == gerendert


def test_the_privacy_date_and_version_match_the_page() -> None:
    """Beides steht als Literal in `datenschutzStand.ts` und in keiner Sprachdatei.

    Genau die zwei Angaben, die ein Modell auf die Frage "von wann ist die
    Datenschutzerklaerung?" sonst erfindet. Bis 04.10.2026 standen sie in
    `Privacy.tsx`; seitdem liest auch die App (Einstellungen > Rechtliches)
    dieselbe Datei, vorher nannte sie fest "v2.7".
    """
    quelle = (FRONTEND / "pages" / "datenschutzStand.ts").read_text(encoding="utf-8")
    assert f"DATENSCHUTZ_STAND = '{korpus.DATENSCHUTZ_STAND}'" in quelle
    assert f"DATENSCHUTZ_VERSION = '{korpus.DATENSCHUTZ_VERSION}'" in quelle
    seite = (FRONTEND / "pages" / "Privacy.tsx").read_text(encoding="utf-8")
    assert "lastUpdated: DATENSCHUTZ_STAND" in seite and "version: DATENSCHUTZ_VERSION" in seite


def test_the_dead_privacy_namespace_never_shows_up() -> None:
    """`de.json` fuehrt ein totes `privacy` neben `privacyPolicy`.

    Es enthaelt "6. Verschluesselte Cloud-Backups (S3)", waehrend
    `privacyPolicy.sections.ai.heading` bereits die 6 traegt. Ein Leser, der
    beide nimmt, meldet zwei Abschnitte 6 und zitiert einen S3-Abschnitt, den
    keine Seite rendert.
    """
    assert "privacy" in korpus.TOTE_NAMENSRAEUME
    text = " ".join(a.text for a in korpus.abschnitte("datenschutz"))
    assert "S3" not in text or "Cloud-Backups (S3)" not in text


@pytest.mark.parametrize(
    "begriff,seite,abschnitt",
    [
        # Der Header steht nur in der Markdown-Fassung und in keiner
        # Sprachdatei — die Frage, an der ein reiner i18n-Leser scheitert.
        ("X-MSM-Hoster-Key", "hoster-api", "authentifizierung"),
        # Fehlercodes sind in i18n nur JSON-Schluessel, nie Text.
        ("port_conflict", "hoster-api", "fehler-und-statuscodes"),
        ("Redirect-URI", "oauth", "create"),
        ("propose_pass_plan_upsert", "passes", "singra-pas-werkzeug-rechte-und-moderation"),
    ],
)
def test_hard_contract_facts_are_findable(begriff: str, seite: str, abschnitt: str) -> None:
    treffer = korpus.suche(begriff)
    assert (seite, abschnitt) in [(t["page"], t["section"]) for t in treffer], begriff


@pytest.mark.parametrize("begriff", ["Gedächtnis", "Gedaechtnis", "gedachtnis"])
def test_the_search_folds_umlauts_and_their_ascii_spelling(begriff: str) -> None:
    """Vier Schluessel der Sprachdatei sind ASCII-umgeschrieben.

    `privacyPolicy.sections.ai.items.memory` sagt "verschluesselt", der Benutzer
    schreibt "verschlüsselt". Ohne Faltung findet die Suche nichts — und "steht
    nichts dazu drin" ist hier eine falsche Aussage ueber die eigene Doku.
    """
    treffer = korpus.suche(begriff, "datenschutz")
    assert "ai" in [t["section"] for t in treffer], begriff


def test_a_section_is_returned_whole_or_marked_as_cut() -> None:
    """Ein gekuerzter Abschnitt ohne Marke laesst das Modell aus einem Text
    schliessen, dessen Ende es nie gesehen hat."""
    for schluessel in korpus.SEITEN:
        for eintrag in korpus.verzeichnis(schluessel)["sections"]:
            ergebnis = korpus.abschnitt(schluessel, eintrag["section"])
            assert ergebnis["total_chars"] == eintrag["chars"]
            if ergebnis["truncated"]:
                assert ergebnis["text"].endswith(korpus.GEKUERZT)
            else:
                assert len(ergebnis["text"]) == ergebnis["total_chars"]


def test_a_search_without_hits_says_what_it_searched(db, regular_user) -> None:
    """Eine leere Trefferliste allein laesst offen, ob nichts drinsteht oder
    nichts gelesen wurde.

    Dieselbe Zusage wie bei `web_search`, das bei Ausfall `available: false`
    meldet statt einer leeren Liste — hier als `found` plus `searched_pages`.
    """
    ergebnis = ai_action_service._execute_global_read_tool(
        db,
        user=regular_user,
        tool_name="search_docs",
        arguments={"query": "zaphod beeblebrox"},
    )
    assert ergebnis["found"] == 0
    assert sorted(ergebnis["searched_pages"]) == sorted(korpus.aktuelle_seiten())


def test_the_doc_tools_need_no_extra_permission(db, regular_user) -> None:
    """Dieselben Seiten stehen jedem angemeldeten Benutzer im Panel offen.

    Ein Gate haette ausgerechnet dort gesperrt, wo die Belegpflicht am noetigsten
    ist: bei jemandem, der das Panel noch nicht kennt und deshalb fragt.
    `regular_user` hat keine globalen Rechte.
    """
    verzeichnis = ai_action_service._execute_global_read_tool(
        db, user=regular_user, tool_name="read_docs", arguments={"page": "hoster-api"}
    )
    assert verzeichnis["available"] is True
    assert verzeichnis["sections"]


def test_an_invented_section_is_refused_with_the_real_list(db, regular_user) -> None:
    """Das Modell soll nach einem Fehlgriff weiterarbeiten koennen.

    Eine Ablehnung, die nur "gibt es nicht" sagt, laedt zum naechsten Rateversuch
    ein — die vorhandenen Kennungen mitzugeben beendet die Schleife nach einer
    Runde.
    """
    with pytest.raises(AiActionValidationError) as exc:
        ai_action_service._execute_global_read_tool(
            db,
            user=regular_user,
            tool_name="read_docs",
            arguments={"page": "hoster-api", "section": "gibt-es-nicht"},
        )
    assert "zustandsmodell" in str(exc.value)


def test_an_unreadable_source_is_reported_not_raised(
    db, regular_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ein Ausfall darf den Zug nicht kosten.

    Ein geworfener Fehler beendet die Werkzeugrunde; das Modell wuerde im
    naechsten Anlauf ohne Beleg antworten. Als Feld kann es den Ausfall
    benennen — genau die Auskunft, die der Benutzer braucht.
    """
    def _kaputt(_schluessel: str):
        raise korpus.DokuNichtVerfuegbar("Quelle nicht lesbar: hoster-api.md")

    monkeypatch.setattr(korpus, "verzeichnis", _kaputt)
    ergebnis = ai_action_service._execute_global_read_tool(
        db, user=regular_user, tool_name="read_docs", arguments={"page": "hoster-api"}
    )
    assert ergebnis["available"] is False
    assert "nicht lesbar" in ergebnis["reason"]


def test_doc_results_do_not_leak_into_the_next_turn() -> None:
    """Ein Doku-Abschnitt ist bis zu 12.000 Zeichen gross und aendert sich nie.

    Stuende er im Folgekontext, verdraengte er die Messungen des Servers — die
    sich sehr wohl aendern. Braucht das Modell ihn erneut, liest es ihn erneut;
    das ist die Belegpflicht, nicht ihr Umweg.
    """
    from services.ai_tool_registry import DOCS_TOOLS

    assert DOCS_TOOLS == {"read_docs", "search_docs"}
    quelle = inspect.getsource(ai_context_service._recent_tool_results)
    assert "DOCS_TOOLS" in quelle


def test_markdown_pages_do_not_claim_a_deep_link_anchor() -> None:
    """Nur echte Frontend-Routen bekommen `panel_page`, und nie mit Anker."""
    app_tsx = (FRONTEND / "App.tsx").read_text(encoding="utf-8")
    real_routes = {
        f"/{match}" for match in re.findall(r'<Route\s+path="(docs/[\w-]+|privacy)"', app_tsx)
    }
    assert set(korpus.PANEL_ROUTEN.values()) <= real_routes

    for schluessel, seite in korpus.SEITEN.items():
        gliederung = korpus.verzeichnis(schluessel)
        if seite.route is None:
            assert "panel_page" not in gliederung
        else:
            assert gliederung["panel_page"] == seite.route
            assert seite.route in real_routes
            assert "#" not in gliederung["panel_page"]
        for eintrag in gliederung["sections"]:
            ergebnis = korpus.abschnitt(schluessel, eintrag["section"])
            if seite.route is None:
                assert "panel_page" not in ergebnis
            else:
                assert ergebnis["panel_page"] == seite.route
                assert "#" not in ergebnis["panel_page"]


def test_monitoring_doc_is_findable_via_search_and_read_docs(db, regular_user) -> None:
    """Monitoring- und Wartungsdoku ist auffindbar, liefert aber keine tote Panel-Route."""
    assert "monitoring" in korpus.SEITEN
    assert korpus.SEITEN["monitoring"].route is None
    such = ai_action_service._execute_global_read_tool(
        db,
        user=regular_user,
        tool_name="search_docs",
        arguments={"query": "panel.maintenance.access"},
    )
    assert such["found"] >= 1
    monitoring_treffer = [t for t in such["matches"] if t["page"] == "monitoring"]
    assert monitoring_treffer
    assert all("panel_page" not in t for t in monitoring_treffer)
    gliederung = ai_action_service._execute_global_read_tool(
        db,
        user=regular_user,
        tool_name="read_docs",
        arguments={"page": "monitoring"},
    )
    assert gliederung["available"] is True
    assert "panel_page" not in gliederung
    assert gliederung["sections"]


def test_new_doc_file_is_auto_discovered_and_rename_or_delete_does_not_break(
    db, regular_user, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    de_dir = tmp_path / "de-docs"
    en_dir = tmp_path / "docs"
    de_dir.mkdir()
    en_dir.mkdir()
    neue_datei = de_dir / "eigene-wartung.md"
    neue_datei.write_text("# Eigene Wartung\n\n## Ablauf\n\nTestmarker-Alpha.\n", encoding="utf-8")
    en_nur = en_dir / "extra-english.md"
    en_nur.write_text("# Extra English\n\n## Guide\n\nEnglishMarker-Beta.\n", encoding="utf-8")
    (de_dir / "README.md").write_text("# Index\n\nIgnoredMarker.\n", encoding="utf-8")

    monkeypatch.setattr(korpus, "DOCS_DE_DIR", de_dir)
    monkeypatch.setattr(korpus, "DOCS_EN_DIR", en_dir)
    try:
        seiten = korpus.aktuelle_seiten()
        assert "eigene-wartung" in seiten
        assert "extra-english" in seiten
        assert "readme" not in seiten
        assert seiten["eigene-wartung"].route is None
        assert seiten["extra-english"].route is None

        treffer = ai_action_service._execute_global_read_tool(
            db, user=regular_user, tool_name="search_docs", arguments={"query": "Testmarker-Alpha"}
        )
        assert treffer["found"] == 1
        assert treffer["matches"][0]["page"] == "eigene-wartung"
        assert "panel_page" not in treffer["matches"][0]
        gelesen = ai_action_service._execute_global_read_tool(
            db, user=regular_user, tool_name="read_docs", arguments={"page": "eigene-wartung"}
        )
        assert gelesen["available"] is True
        assert "panel_page" not in gelesen

        # Umbenennen und Entfernen bricht weder Suche noch Liste.
        umbenannt = de_dir / "umbenannte-wartung.md"
        neue_datei.rename(umbenannt)
        en_nur.unlink()
        seiten_danach = korpus.aktuelle_seiten()
        assert "eigene-wartung" not in seiten_danach
        assert "umbenannte-wartung" in seiten_danach
        assert "extra-english" not in seiten_danach
        treffer_nach = korpus.suche("Testmarker-Alpha")
        assert [t["page"] for t in treffer_nach] == ["umbenannte-wartung"]
    finally:
        for k in ("eigene-wartung", "umbenannte-wartung", "extra-english"):
            korpus._cache.pop(k, None)


def test_cache_reloads_when_content_changes_with_identical_mtime_and_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    doc = tmp_path / "cache-test.md"
    inhalt_1 = "# Test\n\n## Bereich\n\nWert: AAAA1111.\n"
    inhalt_2 = "# Test\n\n## Bereich\n\nWert: BBBB2222.\n"
    assert len(inhalt_1.encode("utf-8")) == len(inhalt_2.encode("utf-8"))
    doc.write_text(inhalt_1, encoding="utf-8")
    fester_zeitstempel = 1_700_000_000.0
    os.utime(doc, (fester_zeitstempel, fester_zeitstempel))

    monkeypatch.setitem(
        korpus.SEITEN,
        "cache-probe",
        korpus.Seite(
            schluessel="cache-probe",
            titel="Cache Probe",
            route="/docs/cache-probe",
            quelle="markdown",
            datei=doc,
        ),
    )
    korpus._cache.pop("cache-probe", None)
    try:
        assert "AAAA1111" in korpus.abschnitt("cache-probe", "bereich")["text"]

        doc.write_text(inhalt_2, encoding="utf-8")
        os.utime(doc, (fester_zeitstempel, fester_zeitstempel))
        assert "BBBB2222" in korpus.abschnitt("cache-probe", "bereich")["text"]
    finally:
        korpus._cache.pop("cache-probe", None)
