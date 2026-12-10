"""Websuche — endlich mit Wirkung, und mit klaren Grenzen.

`ai.web_search.use` stand seit Monaten im Rechtekatalog und wurde an keiner
Stelle geprueft. Ein Schalter, der nichts bewirkt, ist schlimmer als ein
fehlender: der Betreiber haelt etwas fuer freigeschaltet oder begrenzt, was es
nicht ist.

Die Tests halten drei Dinge fest: das Recht greift, Fremdtext aus dem Web wird
wie Fremdtext behandelt, und ein fehlender Schluessel legt nichts lahm.
"""

from __future__ import annotations

import json
import socket
import httpx
import pytest
from sqlalchemy.orm import Session

from models import Role, RolePermission, Server, ServerPermission, User
from services import ai_action_errors, ai_action_service, ai_web_search_service
from services.role_service import set_user_roles


def _allow_search(db: Session, user: User) -> None:
    role = Role(name=f"suche-{user.id}", description=None, is_system=False)
    db.add(role)
    db.flush()
    db.add(RolePermission(role_id=role.id, permission_key="ai.web_search.use"))
    db.commit()
    set_user_roles(db, user, [role.id])


def _mock_response(monkeypatch: pytest.MonkeyPatch, payload: dict, status: int = 200) -> dict:
    """Ersetzt den Suchaufruf und gibt zurueck, was tatsaechlich gesendet wurde."""
    seen: dict = {}

    def fake_get(url, *, params=None, headers=None):
        seen["url"] = url
        seen["params"] = params or {}
        seen["headers"] = headers or {}
        return httpx.Response(status, json=payload)

    class FakeClient:
        get = staticmethod(fake_get)

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "test-schluessel")
    return seen


# ── Das Recht greift ──────────────────────────────────────────────────────

def test_search_without_the_permission_is_rejected(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_response(monkeypatch, {"web": {"results": []}})

    with pytest.raises(ai_action_errors.AiActionValidationError):
        ai_action_service.execute_read_tool(
            db, user=regular_user, tool_name="web_search",
            arguments={"query": "irgendwas"},
        )


def test_a_missing_key_is_reported_honestly_not_as_no_results(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Eine leere Trefferliste waere eine falsche Aussage ueber das Web."""
    _allow_search(db, regular_user)
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: None)
    # Ohne weitere Quelle bleibt nur der fehlende Brave-Schluessel. Sonst
    # traegt eine SearXNG-Seitenwagen-Instanz die Suche.
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: None)

    result = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="web_search",
        arguments={"query": "minecraft port"},
    )

    assert result["available"] is False
    assert result["reason"] == "AI_WEB_SEARCH_NOT_CONFIGURED"
    assert result["results"] == []


# ── Der Katalog ───────────────────────────────────────────────────────────

def test_without_a_key_the_tool_is_not_even_offered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ein Werkzeug, das immer scheitert, verwirrt ein Modell mehr als es hilft."""
    monkeypatch.setattr(ai_web_search_service, "is_configured", lambda: False)

    names = {item["function"]["name"] for item in ai_action_service.provider_tool_definitions()}

    assert "web_search" not in names


def test_with_a_key_the_tool_appears(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ai_web_search_service, "is_configured", lambda: True)

    names = {item["function"]["name"] for item in ai_action_service.provider_tool_definitions()}

    assert "web_search" in names


def test_an_unreadable_configuration_never_breaks_the_tool_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Die wichtigste Zusage dieser Datei.

    `is_configured` entscheidet mit, welche Werkzeuge der Katalog enthaelt.
    Laeuft sie in einen Fehler — unerreichbare Datenbank, kaputter Sidecar —
    waere ohne diesen Schutz nicht nur die Suche weg, sondern der ganze Chat.
    """
    def boom():
        raise RuntimeError("Datenbank nicht erreichbar")

    monkeypatch.setattr(ai_web_search_service, "api_key", boom)

    assert ai_web_search_service.is_configured() is False
    # Und der Katalog steht trotzdem.
    assert len(ai_action_service.provider_tool_definitions()) > 0


# ── Fremdtext bleibt Fremdtext ────────────────────────────────────────────

def test_results_are_shortened_and_redacted(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Treffer stammen aus dem offenen Web und werden wie Logzeilen behandelt."""
    _allow_search(db, regular_user)
    _mock_response(monkeypatch, {"web": {"results": [{
        "title": "T" * 500,
        "url": "https://example.invalid/hilfe",
        "description": "Nimm api_key=sk-abcdefghijklmnopqrstuvwxyz012345 " + "x" * 900,
    }]}})

    result = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="web_search",
        arguments={"query": "fehler"},
    )

    hit = result["results"][0]
    assert len(hit["title"]) <= ai_web_search_service.MAX_TITLE_CHARS
    assert len(hit["snippet"]) <= ai_web_search_service.MAX_SNIPPET_CHARS
    assert "sk-abcdefghijklmnopqrstuvwxyz012345" not in hit["snippet"]


def test_non_http_targets_are_dropped(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ein javascript:-Ziel hat in einer spaeter verlinkten Liste nichts verloren."""
    _allow_search(db, regular_user)
    _mock_response(monkeypatch, {"web": {"results": [
        {"title": "Boese", "url": "javascript:alert(1)", "description": "x"},
        {"title": "Gut", "url": "https://example.invalid/ok", "description": "y"},
    ]}})

    result = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="web_search",
        arguments={"query": "test"},
    )

    assert [hit["url"] for hit in result["results"]] == ["https://example.invalid/ok"]


def test_the_target_is_fixed_and_the_key_travels_in_the_header(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Der Benutzer steuert die Anfrage, niemals das Ziel — keine SSRF-Flaeche."""
    _allow_search(db, regular_user)
    seen = _mock_response(monkeypatch, {"web": {"results": []}})

    ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="web_search",
        arguments={"query": "https://interner-host.invalid/admin"},
    )

    assert seen["url"] == ai_web_search_service._ENDPOINT
    assert seen["headers"]["X-Subscription-Token"] == "test-schluessel"
    # Die Anfrage landet als Parameter, nicht als Ziel.
    assert seen["params"]["q"] == "https://interner-host.invalid/admin"


def test_session_scoped_cache_reuses_only_the_same_voice_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    class FakeClient:
        def get(self, *_args, **_kwargs):
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={"web": {"results": []}})

    ai_web_search_service.shutdown_http_client()
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "test-schluessel")
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    # Nur Brave: eine Seitenwagen-SearXNG wuerde je Suche einen zweiten
    # Aufruf ausloesen und die Zaehlung verwischen.
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: None)

    assert ai_web_search_service.search("MSM update", cache_scope="voice:1:a") == []
    assert ai_web_search_service.search("MSM update", cache_scope="voice:1:a") == []
    assert ai_web_search_service.search("MSM update", cache_scope="voice:1:b") == []

    assert calls == 2


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "AI_WEB_SEARCH_AUTH_FAILED"),
        (429, "AI_WEB_SEARCH_RATE_LIMITED"),
        (500, "AI_WEB_SEARCH_REJECTED"),
    ],
)
def test_each_failure_gets_its_own_code(
    status: int, code: str, db: Session, regular_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_search(db, regular_user)
    _mock_response(monkeypatch, {"error": "nope"}, status=status)

    result = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="web_search", arguments={"query": "test"},
    )

    assert result["available"] is False
    assert result["reason"] == code


def test_invalid_result_counts_and_pages_are_rejected(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Negativtest: ungueltige Parameter (<=0, bool, string, unbekannte Args) werden streng abgelehnt."""
    _allow_search(db, regular_user)

    for bad_args in (
        {"query": "test", "count": 0},
        {"query": "test", "count": -5},
        {"query": "test", "count": 251},
        {"query": "test", "count": True},
        {"query": "test", "page": 0},
        {"query": "test", "page": -1},
        {"query": "test", "page": 1001},
        {"query": "test", "page": True},
        {"query": "test", "page": "2"},
        {"query": "   "},
        {"query": "test", "evil": 1},
    ):
        with pytest.raises(ai_action_errors.AiActionValidationError):
            ai_action_service.execute_read_tool(
                db, user=regular_user, tool_name="web_search", arguments=bad_args,
            )


def test_web_search_tool_supports_large_counts_and_pages(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Positivtest: Keine kuenstliche 15er-Trefferkappe fuer Singra, echtes Paging via page."""
    _allow_search(db, regular_user)
    seen: list[dict] = []

    def fake_search(query: str, count: int | None = None, *, seite: int = 1, **_kwargs):
        seen.append({"query": query, "count": count, "seite": seite})
        return [
            {"title": f"Treffer {i}", "url": f"https://example.org/{seite}/{i}", "snippet": "ok"}
            for i in range(40)
        ]

    monkeypatch.setattr(ai_web_search_service, "search", fake_search)

    res = ai_action_service.execute_read_tool(
        db,
        user=regular_user,
        tool_name="web_search",
        arguments={"query": "kopfhörer vergleich", "count": 40, "page": 3},
    )
    assert res["available"] is True
    assert res["page"] == 3
    assert len(res["results"]) == 40
    assert seen == [{"query": "kopfhörer vergleich", "count": 40, "seite": 3}]


# ── Die Abgrenzung: oeffentlich dokumentiert oder selbstgebaut ─────────────
#
# Vorgabe des Betreibers: die KI soll offizielle Dokumentation holen, wenn es um
# ein Spiel geht — aber nicht, wenn der Server etwas Eigenes faehrt, "z.B. ein
# Discord-Bot". Dann soll sie nachfragen.
#
# Entschieden wird das an einer Tatsache aus den Daten, nicht an der
# Einschaetzung des Modells: mitgelieferte Blueprints beschreiben oeffentlich
# dokumentierte Spiele, selbst importierte koennen alles sein.


def _server_mit_typ(db: Session, user: User, game_type: str) -> Server:
    row = Server(
        name=f"Server {game_type}",
        game_type=game_type,
        install_dir=f"/tmp/{game_type}",
        container_name=f"msm-{game_type}",
        status="stopped",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    db.add(ServerPermission(
        user_id=user.id, server_id=row.id, permission_key="server.view",
    ))
    db.commit()
    return row


def test_a_search_about_a_self_built_server_goes_through_as_well(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Die Websuche haengt am Recht des Benutzers, an sonst nichts.

    Frueher entschied die **Herkunft des Blueprints** darueber: mitgeliefert
    hiess suchbar, selbst importiert hiess gesperrt. Die Annahme dahinter war
    "nativ = oeffentlich dokumentiert, community = privater Discord-Bot" — und
    sie ist im Betrieb umgekippt. Ein selbst gepflegter ARK-Blueprint ist
    community und beschreibt trotzdem ein Spiel mit oeffentlichem Wiki; die
    Suche war dort gesperrt, und das Modell fiel auf sein Trainingswissen
    zurueck. Genau das war der Anlass: falsche Werte in einer Datei, die es
    nicht gab.

    Die Vorgabe des Betreibers ist deshalb ausnahmslos: wer das Recht hat,
    darf suchen lassen — unabhaengig von Blueprint, Spiel oder Geraet. Der
    Schutz sensibler Werte haengt nicht mehr an einer Herkunftsvermutung,
    sondern an der Schwaerzung der Anfrage (Test unten).
    """
    _allow_search(db, regular_user)
    server = _server_mit_typ(db, regular_user, "mein_discord_bot")
    gesucht: list[str] = []

    def merken(q: str, c: int) -> list[dict]:
        gesucht.append(q)
        return [{"title": "T", "url": "https://x.invalid", "snippet": "s"}]

    monkeypatch.setattr(ai_web_search_service, "search", merken)

    ergebnis = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="web_search",
        arguments={"query": "discord bot config", "server_id": server.id},
    )

    assert ergebnis["available"] is True
    assert ergebnis["results"]
    assert gesucht == ["discord bot config"]


def test_the_search_query_is_redacted_before_it_leaves_the_panel(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ein echter Wert in der Anfrage geht nicht an den Suchanbieter.

    Solange die Herkunftssperre bestand, war sie der faktische Schutz davor,
    dass etwas Vertrauliches nach draussen wandert. Sie faellt weg — der
    Schutz darf es nicht. Die Anfrage laeuft deshalb durch dieselbe
    Schwaerzung wie die Treffer.

    Die Grenze ist bewusst eng gezogen: geschwaerzt wird der **Wert hinter dem
    Schluessel**, nicht der Schluessel selbst. Ohne diese Trennung waere die
    Websuche fuer ihren haeufigsten Zweck unbrauchbar — nach einem
    Konfigurationsnamen zu suchen ist der Normalfall.
    """
    _allow_search(db, regular_user)
    gesucht: list[str] = []

    def merken(q: str, c: int) -> list[dict]:
        gesucht.append(q)
        return []

    monkeypatch.setattr(ai_web_search_service, "search", merken)

    ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="web_search",
        arguments={"query": "warum geht ServerAdminPassword=Maik1234 nicht"},
    )

    assert gesucht, "Die Suche haette laufen muessen"
    assert "Maik1234" not in gesucht[0]
    # Der Schluesselname bleibt stehen, sonst sucht niemand mehr etwas.
    assert "ServerAdminPassword" in gesucht[0]


def test_a_harmless_query_reaches_the_provider_unchanged(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Die Gegenprobe zur Schwaerzung — ohne sie waere sie nicht messbar.

    Eine Schwaerzung, die zu viel greift, macht die Suche schlechter statt
    sicherer. Fachbegriffe wie `ServerAdminPassword` oder `RCONPort` sind
    genau das, wonach jemand sucht.
    """
    _allow_search(db, regular_user)
    gesucht: list[str] = []

    def merken(q: str, c: int) -> list[dict]:
        gesucht.append(q)
        return []

    monkeypatch.setattr(ai_web_search_service, "search", merken)

    frage = "ARK ServerAdminPassword in welcher Datei RCONPort Standardwert"
    ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="web_search",
        arguments={"query": frage},
    )

    assert gesucht == [frage]


def test_a_search_about_a_shipped_game_goes_through(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bei einem mitgelieferten Blueprint ist die Suche der richtige Weg."""
    _allow_search(db, regular_user)
    server = _server_mit_typ(db, regular_user, "minecraft_forge")
    monkeypatch.setattr(
        ai_web_search_service,
        "search",
        lambda q, c: [{"title": "Forge", "url": "https://x.invalid", "snippet": "s"}],
    )

    ergebnis = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="web_search",
        arguments={"query": "forge server.properties", "server_id": server.id},
    )

    assert ergebnis["available"] is True
    assert ergebnis["results"]


def test_a_foreign_server_id_reveals_nothing(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Die `server_id` laeuft ueber `_resolve_server`.

    Sonst waere sie ein Orakel: wer keinen Zugriff hat, koennte an der Antwort
    ablesen, ob ein Server existiert und was er faehrt.
    """
    _allow_search(db, regular_user)
    fremd = Server(
        name="Fremd", game_type="minecraft_forge",
        install_dir="/tmp/fremd", container_name="msm-fremd", status="stopped",
    )
    db.add(fremd)
    db.commit()
    db.refresh(fremd)
    monkeypatch.setattr(ai_web_search_service, "search", lambda q, c: [])

    with pytest.raises(ai_action_errors.AiActionValidationError):
        ai_action_service.execute_read_tool(
            db, user=regular_user, tool_name="web_search",
            arguments={"query": "irgendwas", "server_id": fremd.id},
        )


def test_the_server_list_no_longer_carries_a_search_verdict(
    db: Session, regular_user: User
) -> None:
    """`docs_searchable` ist ersatzlos weg — es gibt kein Urteil mehr zu faellen.

    Das Feld trug frueher die Herkunftsvermutung in die Serverliste, damit das
    Modell die Tatsache vor sich hat, statt sie am Namen zu erraten. Der
    Gedanke war richtig; die Tatsache war es nicht. Sie hat einen Server
    gesperrt, dessen Spiel ein oeffentliches Wiki hat.

    Ein Feld, das immer `true` waere, ist keine Information — es ist Ballast
    im Kontextfenster und eine Einladung, die Sperre spaeter wieder
    einzufuehren. Deshalb faellt es ganz.
    """
    _allow_search(db, regular_user)
    _server_mit_typ(db, regular_user, "minecraft_forge")
    _server_mit_typ(db, regular_user, "mein_discord_bot")

    liste = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="list_my_servers", arguments={},
    )

    assert liste["servers"]
    for row in liste["servers"]:
        assert "docs_searchable" not in row


# ── SearXNG Sidecar & Default-Endpunkt ──────────────────────────────────────

def test_searxng_defaults_to_local_sidecar_when_running(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ai_web_search_service, "_panel_searxng_url", lambda: None)
    # Die Umgebung des Testlaufs darf die Vorgabe nicht ueberschreiben.
    monkeypatch.delenv("MSM_SEARXNG_URL", raising=False)
    monkeypatch.delenv("SEARXNG_URL", raising=False)
    import config

    monkeypatch.setattr(config.settings, "searxng_url", "")
    monkeypatch.setattr(ai_web_search_service, "is_sidecar_running", lambda *_: True)

    assert ai_web_search_service.default_searxng_url() == "http://127.0.0.1:8888"
    assert ai_web_search_service.searxng_url() == "http://127.0.0.1:8888"
    assert ai_web_search_service.is_default_searxng() is True
    assert ai_web_search_service.is_configured() is True


def test_searxng_custom_url_overrides_default_sidecar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ai_web_search_service, "_panel_searxng_url", lambda: "http://searxng.internal:8080")
    monkeypatch.setattr(ai_web_search_service, "is_sidecar_running", lambda *_: True)

    assert ai_web_search_service.custom_searxng_url() == "http://searxng.internal:8080"
    assert ai_web_search_service.searxng_url() == "http://searxng.internal:8080"
    assert ai_web_search_service.is_default_searxng() is False


def test_searxng_search_parses_json_results(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {}

    def fake_get(url, *, params=None, headers=None):
        seen["url"] = url
        seen["params"] = params
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Minecraft Server Guide",
                        "url": "https://example.com/mc",
                        "content": "Default port is 25565.",
                    }
                ]
            },
        )

    class FakeClient:
        get = staticmethod(fake_get)

    ai_web_search_service.shutdown_http_client()
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: None)
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")

    hits = ai_web_search_service.search("minecraft port")

    assert seen["url"] == "http://127.0.0.1:8888/search"
    assert seen["params"]["q"] == "minecraft port"
    assert seen["params"]["format"] == "json"
    assert len(hits) == 1
    assert hits[0]["title"] == "Minecraft Server Guide"
    assert hits[0]["url"] == "https://example.com/mc"
    assert "25565" in hits[0]["snippet"]


def test_additive_multi_engine_fusion(monkeypatch: pytest.MonkeyPatch) -> None:
    """SearXNG und Brave liefern beide Treffer und werden additiv verschmolzen."""
    def fake_get(url, *, params=None, headers=None):
        if "api.search.brave.com" in url:
            return httpx.Response(
                200,
                json={
                    "web": {
                        "results": [
                            {"title": "Brave Hit 1", "url": "https://example.com/shared", "description": "Brave snippet"},
                            {"title": "Brave Hit 2", "url": "https://example.com/brave-only", "description": "Brave exclusive"},
                        ]
                    }
                },
            )
        elif "127.0.0.1:8888" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"title": "SearXNG Hit 1", "url": "https://example.com/shared/", "content": "SearXNG snippet", "thumbnail": "https://example.com/img.png"},
                        {"title": "SearXNG Hit 2", "url": "https://example.com/searx-only", "content": "SearXNG exclusive"},
                    ]
                },
            )
        return httpx.Response(404)

    class FakeClient:
        get = staticmethod(fake_get)

    ai_web_search_service.shutdown_http_client()
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "brave-key")
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    monkeypatch.setattr(ai_web_search_service, "ai_web_search_enabled", lambda: True)

    # In searxng_ergebnis
    ergebnis = ai_web_search_service.searxng_ergebnis("the witcher 4", limit=15)
    treffer = ergebnis["treffer"]

    # Dedupliziert: shared URL taucht nur einmal auf
    urls = [t["url"] for t in treffer]
    assert urls.count("https://example.com/shared") == 1
    assert "https://example.com/brave-only" in urls
    assert "https://example.com/searx-only" in urls
    # Vorschaubild aus SearXNG angereichert
    shared_hit = next(t for t in treffer if t["url"] == "https://example.com/shared")
    assert shared_hit.get("bild") == "https://example.com/img.png"

    # In search() fuer Singra
    singra_hits = ai_web_search_service.search("the witcher 4", count=10)
    singra_urls = [t["url"] for t in singra_hits]
    assert singra_urls.count("https://example.com/shared") == 1
    assert "https://example.com/brave-only" in singra_urls
    assert "https://example.com/searx-only" in singra_urls


def test_scrape_top_urls_parallel(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_scrape(url, max_chars=3500):
        if "forbidden" in url:
            return {"error": "http_status_403", "url": url}
        return {"title": f"Titel {url}", "url": url, "content": f"Volltext Inhalt {url}"}

    monkeypatch.setattr(ai_web_search_service, "scrape_url", fake_scrape)

    urls = [
        "https://example.com/seite1",
        "https://example.com/forbidden",
        "https://example.com/seite2",
    ]
    res = ai_web_search_service.scrape_top_urls_parallel(urls, max_chars=1000, limit=3)
    assert "https://example.com/seite1" in res
    assert "Volltext Inhalt https://example.com/seite1" in res["https://example.com/seite1"]
    assert "https://example.com/seite2" in res
    assert "https://example.com/forbidden" not in res


def test_read_web_page_tool(db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Ohne Berechtigung abgelehnt
    with pytest.raises(ai_action_errors.AiActionValidationError):
        ai_action_service.execute_read_tool(
            db, user=regular_user, tool_name="read_web_page", arguments={"url": "https://example.com/page"}
        )

    # 2. Mit Berechtigung ausfuehrbar
    _allow_search(db, regular_user)
    monkeypatch.setattr(
        ai_web_search_service,
        "scrape_url",
        lambda url, max_chars=8000, deep=False: {"title": "Artikel", "url": url, "content": "Grosser Textinhalt"},
    )

    res = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="read_web_page", arguments={"url": "https://example.com/page", "server_id": 42}
    )
    assert res["success"] is True
    assert res["title"] == "Artikel"
    assert res["content"] == "Grosser Textinhalt"

    # 3. Mit deep=True
    gesehen_deep: dict = {}

    def fake_scrape_deep(url, max_chars=8000, deep=False):
        gesehen_deep["url"] = url
        gesehen_deep["max_chars"] = max_chars
        gesehen_deep["deep"] = deep
        return {"title": "Deep Artikel", "url": url, "content": "Sehr langer Textinhalt"}

    monkeypatch.setattr(ai_web_search_service, "scrape_url", fake_scrape_deep)
    res_deep = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="read_web_page", arguments={"url": "https://example.com/deep", "deep": True}
    )
    assert res_deep["success"] is True
    assert gesehen_deep["deep"] is True
    assert gesehen_deep["max_chars"] == 25000

    # 4. Wenn Websuche global deaktiviert ist
    monkeypatch.setattr(ai_web_search_service, "ai_web_search_enabled", lambda: False)
    res_disabled = ai_action_service.execute_read_tool(
        db, user=regular_user, tool_name="read_web_page", arguments={"url": "https://example.com/page"}
    )
    assert res_disabled["success"] is False
    assert res_disabled["error"] == "AI_WEB_SEARCH_NOT_CONFIGURED"


def test_multi_engine_fusion_brave_fuehrt_vor_searxng_mit_konsens() -> None:
    """Bei hinterlegtem Brave-Key führt Brave vor SearXNG; Konsens-Treffer stehen ganz vorn."""
    brave_hits = [
        {"title": f"Brave {i}", "url": f"https://b.example.com/{i}"} for i in range(20)
    ]
    searx_hits = [
        {"title": "Konsens B5", "url": "https://b.example.com/5", "bild": "https://img.example/5.png"},
        *[{"title": f"Searx {i}", "url": f"https://s.example.com/{i}"} for i in range(25)],
    ]

    fused = ai_web_search_service._mische_treffer([brave_hits, searx_hits], limit=None)
    assert len(fused) == 45

    # Konsens-Treffer zuerst (mit Bild angereichert), danach Brave, danach eindeutige SearXNG-Treffer
    assert fused[0]["url"] == "https://b.example.com/5"
    assert fused[0]["bild"] == "https://img.example/5.png"
    assert fused[1]["title"] == "Brave 0"
    assert fused[19]["title"] == "Brave 19"
    assert fused[20]["title"] == "Searx 0"
    assert fused[44]["title"] == "Searx 24"
    assert sum(1 for r in fused if "Brave" in r["title"]) == 20
    assert sum(1 for r in fused if "Searx" in r["title"]) == 25


def test_normalisiere_url_strips_tracking_params() -> None:
    u1 = "https://example.com/artikel?utm_source=brave&utm_medium=cpc&id=123"
    u2 = "https://example.com/artikel/?id=123"
    norm1 = ai_web_search_service._normalisiere_url(u1)
    norm2 = ai_web_search_service._normalisiere_url(u2)
    assert norm1 == norm2 == "https://example.com/artikel?id=123"


def test_scrape_url_blocks_dns_rebinding_ssrf_and_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. DNS Rebinding zu Loopback
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, family=0, socktype=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))
        ],
    )
    res_local = ai_web_search_service.scrape_url("http://rebind.attacker.com/secret")
    assert res_local.get("error") == "invalid_or_private_url"

    # 2. Redirect zu privater IP wird blockiert
    calls = []

    def fake_redirect_get(url, headers=None, follow_redirects=False):
        calls.append(url)
        if url == "https://example.com/redirect-to-internal":
            return httpx.Response(
                302,
                headers={"Location": "http://127.0.0.1:15499/internal"},
                request=httpx.Request("GET", url),
            )
        return httpx.Response(200, text="OK", request=httpx.Request("GET", url))

    class FakeClient:
        get = staticmethod(fake_redirect_get)

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, family=0, socktype=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 80))
        ],
    )
    res_redir = ai_web_search_service.scrape_url("https://example.com/redirect-to-internal")
    assert res_redir.get("error") == "invalid_or_private_url"


def test_convert_tables_to_markdown() -> None:
    # 1. Standard-Tabelle mit Header
    html_tab = """
    <div>
        <h3>GPU Benchmarks</h3>
        <table>
            <thead>
                <tr><th>GPU</th><th>TimeSpy (Punkte)</th><th>FPS 4K</th></tr>
            </thead>
            <tbody>
                <tr><td>RTX 4090</td><td>19500</td><td>115.4</td></tr>
                <tr><td>RX 7900 XTX</td><td>16800</td><td>98.2</td></tr>
            </tbody>
        </table>
    </div>
    """
    clean = ai_web_search_service.html_to_clean_text(html_tab)
    assert "| GPU | TimeSpy (Punkte) | FPS 4K |" in clean
    assert "| --- | --- | --- |" in clean
    assert "| RTX 4090 | 19500 | 115.4 |" in clean
    assert "| RX 7900 XTX | 16800 | 98.2 |" in clean

    # 2. Verschachtelte Tabelle und Pipes im Zelleninhalt
    nested_html = """
    <table>
        <tr><th>Kategorie</th><th>Details | Optionen</th></tr>
        <tr><td>Modelle</td><td><table><tr><th>Sub</th></tr><tr><td>Sub-Val</td></tr></table></td></tr>
    </table>
    """
    clean_nested = ai_web_search_service.html_to_clean_text(nested_html)
    assert "| Kategorie | Details \\| Optionen |" in clean_nested
    assert "Sub-Val" in clean_nested


def test_convert_definition_lists() -> None:
    html_dl = """
    <dl>
        <dt>Architektur</dt>
        <dd>Ada Lovelace</dd>
        <dt>TDP</dt>
        <dd>450 Watt</dd>
    </dl>
    """
    clean = ai_web_search_service.html_to_clean_text(html_dl)
    assert "- **Architektur**: Ada Lovelace" in clean
    assert "- **TDP**: 450 Watt" in clean

    # Unclosed <dt> and <dd> tags as common in HTML5
    html_dl_unclosed = """
    <dl>
        <dt>Architektur<dd>Ada Lovelace
        <dt>TDP<dd>450 Watt
    </dl>
    """
    clean_unclosed = ai_web_search_service.html_to_clean_text(html_dl_unclosed)
    assert "- **Architektur**: Ada Lovelace" in clean_unclosed
    assert "- **TDP**: 450 Watt" in clean_unclosed


def test_json_ld_schema_org_extraction() -> None:
    html_doc = """
    <html>
        <head>
            <script type="application/ld+json">
            {
                "@context": "https://schema.org",
                "@type": "Product",
                "name": "Nvidia GeForce RTX 4090",
                "description": "High-End Gaming-Grafikkarte",
                "aggregateRating": {
                    "@type": "AggregateRating",
                    "ratingValue": 4.9,
                    "reviewCount": 85
                },
                "offers": {
                    "@type": "Offer",
                    "price": "1899.00",
                    "priceCurrency": "EUR"
                },
                "additionalProperty": [
                    {"name": "VRAM", "value": "24 GB GDDR6X"},
                    {"name": "TDP", "value": "450 W"}
                ]
            }
            </script>
        </head>
        <body>
            <p>Ein kurzer Artikelueberblick.</p>
        </body>
    </html>
    """
    json_ld = ai_web_search_service._extract_json_ld_and_meta(html_doc)
    assert "**Product: Nvidia GeForce RTX 4090**" in json_ld
    assert "- Wertung: 4.9/5 (85 Bewertungen)" in json_ld
    assert "- Preis: 1899.00 EUR" in json_ld
    assert "- **VRAM**: 24 GB GDDR6X" in json_ld
    assert "- **TDP**: 450 W" in json_ld


def test_xml_content_parsing() -> None:
    # 1. RSS Feed
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
        <channel>
            <title>Tech Benchmarks RSS</title>
            <description>Aktuelle Hardware-News</description>
            <item>
                <title>RTX 5090 Test veroeffentlicht</title>
                <link>https://example.com/rtx5090</link>
                <description>Enorme Performance-Steigerung gemessen.</description>
            </item>
        </channel>
    </rss>
    """
    res_rss = ai_web_search_service._parse_xml_content(rss_xml)
    assert res_rss["title"] == "Tech Benchmarks RSS"
    assert "RTX 5090 Test veroeffentlicht" in res_rss["content"]
    assert "https://example.com/rtx5090" in res_rss["content"]

    # 2. Generisches Benchmark XML
    bench_xml = """<benchmarks>
        <gpu name="RTX 4090">
            <timespy>19500</timespy>
            <power>450W</power>
        </gpu>
    </benchmarks>
    """
    res_bench = ai_web_search_service._parse_xml_content(bench_xml)
    assert "- **timespy**: 19500" in res_bench["content"]
    assert "- **power**: 450W" in res_bench["content"]


def test_youtube_video_id_and_content_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Video-ID Erkennung
    assert ai_web_search_service._extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert ai_web_search_service._extract_youtube_video_id("https://youtu.be/dQw4w9WgXcQ?t=42") == "dQw4w9WgXcQ"
    assert ai_web_search_service._extract_youtube_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"

    # 2. Mocking YouTube Extraction mit PlayerResponse und Timedtext
    fake_player_response = {
        "videoDetails": {
            "title": "RTX 4090 vs RX 7900 XTX Benchmark",
            "author": "Hardware Channel",
            "lengthSeconds": "630",
            "shortDescription": "00:00 Intro\n01:30 4K Benchmarks\nTest-Setup: Ryzen 7800X3D",
        },
        "captions": {
            "playerCaptionsTracklistRenderer": {
                "captionTracks": [
                    {
                        "languageCode": "de",
                        "baseUrl": "https://www.youtube.com/api/timedtext?v=fake_de",
                    }
                ]
            }
        },
    }
    html_page = f"""
    <html>
        <script>var ytInitialPlayerResponse = {json.dumps(fake_player_response)};</script>
    </html>
    """
    timedtext_xml = """<?xml version="1.0" encoding="utf-8" ?>
    <transcript>
        <text dur="2.5" start="0.0">Willkommen zum grossen GPU Vergleich.</text>
        <text dur="3.0" id="1" start="90.0">Hier sehen wir die 4K FPS Ergebnisse.</text>
    </transcript>
    """

    def fake_get(url, headers=None):
        if "timedtext" in url:
            return httpx.Response(200, text=timedtext_xml)
        return httpx.Response(200, text=html_page)

    class FakeClient:
        get = staticmethod(fake_get)

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())

    scraped = ai_web_search_service._extract_youtube_content("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert "[YouTube-Video & Transkript]: RTX 4090 vs RX 7900 XTX Benchmark" in scraped["content"]
    assert "**Kanal / Ersteller**: Hardware Channel" in scraped["content"]
    assert "01:30 4K Benchmarks" in scraped["content"]
    assert "Willkommen zum grossen GPU Vergleich." in scraped["content"]
    assert "Hier sehen wir die 4K FPS Ergebnisse." in scraped["content"]


def test_scrape_url_deep_and_effective_max(monkeypatch: pytest.MonkeyPatch) -> None:
    grosser_text = "Benchmark Zahl: " + ("123456789 " * 3000)  # > 27.000 Zeichen
    html_content = f"<html><title>Testseite</title><body><p>{grosser_text}</p></body></html>"

    def fake_get(url, headers=None, follow_redirects=False):
        return httpx.Response(200, text=html_content, headers={"Content-Type": "text/html"})

    class FakeClient:
        get = staticmethod(fake_get)

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, family=0, socktype=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 80))
        ],
    )

    # 1. Standard-Scrape (max_chars = 3500)
    normal = ai_web_search_service.scrape_url("https://example.com/test", max_chars=3500, deep=False)
    assert len(normal["content"]) <= 3500

    # 2. Deep-Scrape (deep = True -> bis zu 25.000 Zeichen)
    deep_res = ai_web_search_service.scrape_url("https://example.com/test", max_chars=3500, deep=True)
    assert len(deep_res["content"]) > 15000
    assert len(deep_res["content"]) <= 25000


def test_legacy_google_cse_settings_and_env_have_no_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Alte Google-CSE-Reste in panel_settings oder ENV werden vollstaendig ignoriert."""
    import config
    from services.auth_service import AuthService
    from services.panel_settings_service import PanelSettingsService

    monkeypatch.setattr(config.settings, "searxng_url", "")
    for var in (
        "MSM_BRAVE_SEARCH_API_KEY",
        "BRAVE_SEARCH_API_KEY",
        "BRAVE_API_KEY",
        "MSM_SEARXNG_URL",
        "SEARXNG_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(ai_web_search_service, "is_sidecar_running", lambda *_: False)

    # Altdaten in panel_settings + Umgebungsvariablen hinterlegen
    PanelSettingsService.set(
        "search_google_cse_credentials_encrypted",
        AuthService.encrypt_secret(
            json.dumps({"api_key": "synthetic-legacy-google-key", "cx": "synthetic-cx"}),
            aad="msm:panel:ai:web_search:google_cse:v1",
        ),
    )
    monkeypatch.setenv("MSM_GOOGLE_CSE_API_KEY", "synthetic-legacy-google-key")
    monkeypatch.setenv("MSM_GOOGLE_CSE_CX", "synthetic-cx")
    monkeypatch.setenv("GOOGLE_CSE_API_KEY", "synthetic-legacy-google-key")
    monkeypatch.setenv("GOOGLE_CSE_CX", "synthetic-cx")

    assert ai_web_search_service.is_search_engine_configured() is False
    assert ai_web_search_service.is_configured() is False

    seen_urls: list[str] = []

    def fake_get(url, *, params=None, headers=None):
        seen_urls.append(url)
        if "127.0.0.1:8888" in url:
            return httpx.Response(200, json={"results": [{"title": "SearXNG Hit", "url": "https://example.com/ok", "content": "ok"}]})
        raise AssertionError(f"Unerwartetes Suchziel aufgerufen: {url}")

    class FakeClient:
        get = staticmethod(fake_get)

    ai_web_search_service.shutdown_http_client()
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())

    with pytest.raises(ai_web_search_service.WebSearchUnavailable) as exc_info:
        ai_web_search_service.search("synthetic query without searxng")
    assert exc_info.value.code == "AI_WEB_SEARCH_NOT_CONFIGURED"
    assert seen_urls == []

    # Auch mit aktivem SearXNG darf niemals customsearch.googleapis.com angefragt werden
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    erg = ai_web_search_service.searxng_ergebnis("synthetic query with searxng")
    hits = ai_web_search_service.search("synthetic query with searxng")
    assert len(erg["treffer"]) == 1
    assert len(hits) == 1
    assert all("customsearch.googleapis.com" not in u for u in seen_urls)
    assert all("127.0.0.1:8888" in u for u in seen_urls)


def test_web_search_settings_api_rbac_and_schema_without_google_cse(
    client,
    owner_cookies: dict,
    csrf_token: str | None,
    user_cookies: dict,
    user_csrf_token: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """/api/ai/settings/web-search prueft Rechte, leakt kein Secret und fuehrt kein Google CSE."""
    monkeypatch.setattr(ai_web_search_service, "is_sidecar_running", lambda *_: False)

    # Ohne Anmeldung -> 401
    assert client.get("/api/ai/settings/web-search").status_code == 401

    # Ohne panel.settings.read / panel.settings.write -> 403
    assert client.get("/api/ai/settings/web-search", cookies=user_cookies).status_code == 403
    assert (
        client.put(
            "/api/ai/settings/web-search",
            json={"api_key": "synthetic-unauthorized-key"},
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token or ""},
        ).status_code
        == 403
    )

    # Owner liest Status: keine Google-CSE-Felder in der Antwort
    resp_get = client.get("/api/ai/settings/web-search", cookies=owner_cookies)
    assert resp_get.status_code == 200
    data_get = resp_get.json()
    assert "has_google_cse" not in data_get
    assert "google_cse_cx" not in data_get
    assert data_get["has_api_key"] is False

    # Owner speichert Brave-API-Schluessel: Status true, Klartext nie in Response
    synthetic_secret = "synthetic-brave-secret-not-real-01"
    resp_put = client.put(
        "/api/ai/settings/web-search",
        json={"api_key": synthetic_secret},
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token or ""},
    )
    assert resp_put.status_code == 200
    assert synthetic_secret not in resp_put.text
    data_put = resp_put.json()
    assert data_put["has_api_key"] is True
    assert "has_google_cse" not in data_put
    assert "google_cse_cx" not in data_put

    # Owner entfernt Brave-API-Schluessel sauber
    resp_clear = client.put(
        "/api/ai/settings/web-search",
        json={"api_key": None},
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf_token or ""},
    )
    assert resp_clear.status_code == 200
    assert resp_clear.json()["has_api_key"] is False


def test_web_extract_blocks_dns_rebinding_and_pins_resolved_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append({"url": str(request.url), "host": request.headers.get("host")})
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><body><h1>Titel</h1><p>Inhalt</p></body></html>",
        )

    real_client = httpx.Client(transport=httpx.HTTPTransport())
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: real_client)

    # 1. DNS loest auf private Adresse auf -> blockiert
    monkeypatch.setattr(
        ai_web_search_service.socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
    )
    blocked = ai_web_search_service.scrape_url("https://evil.example/page")
    assert blocked["error"] == "invalid_or_private_url"

    # 2. DNS schlaegt fehl -> fail closed
    def _boom(*_a, **_kw):
        raise socket.gaierror("fail")

    monkeypatch.setattr(ai_web_search_service.socket, "getaddrinfo", _boom)
    assert ai_web_search_service._resolve_safe_public_target("https://missing.example/p") is None

    # 3. Oeffentliche IP wird direkt aufgelöst und an PinnedSyncTransport uebergeben
    target = ai_web_search_service._resolve_safe_public_target("https://93.184.216.34/docs")
    assert target == ("93.184.216.34", 443, "93.184.216.34", True)
    real_client.close()


def test_youtube_host_spoofing_and_is_safe_public_url_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ai_web_search_service._extract_youtube_video_id("https://youtube.com.evil.tld/watch?v=abc") is None
    assert ai_web_search_service._extract_youtube_video_id("https://youtu.be.evil.tld/abc") is None
    assert ai_web_search_service._ist_erlaubter_youtube_caption_url("https://evil.tld/api/timedtext") is False
    assert ai_web_search_service._ist_erlaubter_youtube_caption_url("https://www.youtube.com/api/timedtext?v=1") is True

    assert ai_web_search_service._is_safe_public_url("http://[::ffff:100.64.0.1]/") is False
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: (_ for _ in ()).throw(socket.gaierror("fail")))
    assert ai_web_search_service._is_safe_public_url("https://unknown.example.invalid/") is False


# ── Phase 1 Positiv-, Negativ- & Architektur-Tests ──────────────────────────


def test_parallel_brave_und_searxng_genau_ein_aufruf_je_quelle_ohne_deckel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positivtest: search() ruft Brave und SearXNG genau je 1x parallel auf (kein Doppelabruf) und behält alle 45 Treffer."""
    aufrufe: list[dict] = []

    def fake_get(url, *, params=None, headers=None):
        aufrufe.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        if "api.search.brave.com" in url:
            return httpx.Response(200, json={
                "web": {
                    "results": [
                        {"title": f"Brave {i}", "url": f"https://b.example.org/{i}", "description": f"B {i}"}
                        for i in range(20)
                    ]
                }
            })
        if "127.0.0.1:8888" in url:
            return httpx.Response(200, json={
                "results": [
                    {"title": f"SearX {i}", "url": f"https://s.example.org/{i}", "content": f"S {i}"}
                    for i in range(25)
                ]
            })
        return httpx.Response(404)

    class FakeClient:
        get = staticmethod(fake_get)

    ai_web_search_service.shutdown_http_client()
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "server-brave-key")
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    monkeypatch.setattr(ai_web_search_service, "ai_web_search_enabled", lambda: True)

    hits = ai_web_search_service.search("kopfhörer test")
    brave_calls = [a for a in aufrufe if "api.search.brave.com" in a["url"]]
    searx_calls = [a for a in aufrufe if "127.0.0.1:8888" in a["url"]]

    assert len(brave_calls) == 1
    assert len(searx_calls) == 1
    assert brave_calls[0]["params"]["count"] == 20
    assert brave_calls[0]["params"]["safesearch"] == "off"
    assert brave_calls[0]["headers"]["X-Subscription-Token"] == "server-brave-key"
    assert len(hits) == 45
    assert hits[0]["title"] == "Brave 0"
    assert hits[19]["title"] == "Brave 19"
    assert hits[20]["title"] == "SearX 0"


def test_lange_produkt_urls_und_komplettes_json_ld_ohne_kappe() -> None:
    """Positivtest: Lange Produkt-URLs (> 300 Zeichen) und große JSON-LD-Listen bleiben voll erhalten."""
    lange_url = "https://shop.example.org/produkt?" + ("filter=wert&" * 80) + "id=42"
    assert 400 < len(lange_url) <= ai_web_search_service.MAX_URL_CHARS
    assert ai_web_search_service._ist_oeffentliche_anzeige_url(lange_url) is True

    entities = [
        {
            "@type": "Product",
            "name": f"Kopfhörer Modell {i}",
            "offers": {"price": f"{100 + i}.00", "priceCurrency": "EUR"},
            "additionalProperty": [
                {"name": f"Spec {k}", "value": f"Wert {k}"} for k in range(20)
            ],
        }
        for i in range(10)
    ]
    html_doc = f'<script type="application/ld+json">{json.dumps(entities)}</script>'
    extracted = ai_web_search_service._extract_json_ld_and_meta(html_doc)
    assert "Kopfhörer Modell 9" in extracted
    assert "**Spec 19**: Wert 19" in extracted


def test_tiefe_paginierung_ueber_seite_10_und_safesearch_und_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positiv- & Negativtest: Seite 15/50 läuft nahtlos über SearXNG; Brave-429 bricht Suche nicht ab."""
    aufrufe: list[dict] = []

    def fake_get(url, *, params=None, headers=None):
        aufrufe.append({"url": url, "params": dict(params or {})})
        if "api.search.brave.com" in url:
            return httpx.Response(429, json={"error": "rate_limited"})
        return httpx.Response(200, json={
            "results": [{"title": "SearX Seite N", "url": "https://s.example.org/n", "content": "ok"}]
        })

    class FakeClient:
        get = staticmethod(fake_get)

    ai_web_search_service.shutdown_http_client()
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "server-brave-key")
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")

    # 1. Brave 429 fällt sauber auf SearXNG zurück; sicher=True wird übergeben
    erg_p1 = ai_web_search_service.searxng_ergebnis("test", seite=1, sicher=True, sprache="de")
    assert len(erg_p1["treffer"]) == 1
    brave_p1 = [a for a in aufrufe if "api.search.brave.com" in a["url"]][0]
    searx_p1 = [a for a in aufrufe if "127.0.0.1:8888" in a["url"]][0]
    assert brave_p1["params"]["safesearch"] == "strict"
    assert brave_p1["params"]["search_lang"] == "de"
    assert searx_p1["params"]["safesearch"] == 2

    # 2. Tiefe Seite > 10 überspringt Brave sauber (API-Offsetlimit 0..9) und paginiert in SearXNG weiter
    aufrufe.clear()
    erg_p50 = ai_web_search_service.searxng_ergebnis("test", seite=50, sicher=False)
    assert len(erg_p50["treffer"]) == 1
    assert erg_p50["seite"] == 50
    assert all("127.0.0.1:8888" in a["url"] for a in aufrufe)
    assert aufrufe[0]["params"]["pageno"] == 50


def test_secret_redaction_und_kaputte_json_ld_und_architektur_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negativ- & Guard-Tests: Secret-Schwärzung vor Ausgang, kaputtes JSON-LD, keine starren Wortlisten."""
    seen: list[dict] = []

    def fake_get(url, *, params=None, headers=None):
        seen.append({"url": url, "params": dict(params or {})})
        return httpx.Response(200, json={"results": []})

    class FakeClient:
        get = staticmethod(fake_get)

    ai_web_search_service.shutdown_http_client()
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "server-key")
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")

    ai_web_search_service.search("Verbindung mit api_key=sk-supersecretkey1234567890abcdef")
    assert all("sk-supersecretkey1234567890abcdef" not in call["params"]["q"] for call in seen)

    # Kaputtes JSON-LD stürzt nie ab
    kaputt = '<script type="application/ld+json">{kaputt</script><script type="application/ld+json">["x", 123]</script>'
    assert ai_web_search_service._extract_json_ld_and_meta(kaputt) == ""

    # Architektur-Guard: keine starren Regex-Listen und max_page: 0 in settings.yml
    for altes_symbol in (
        "_FRAGE_PRAEFIXE_DE",
        "_FRAGE_PRAEFIXE_EN",
        "_FRAGE_SUFFIXE",
        "_SUCHMODIFIER_ENDE",
    ):
        assert not hasattr(ai_web_search_service, altes_symbol)

    from pathlib import Path
    settings_text = Path(__file__).resolve().parents[2].joinpath("searxng-sidecar", "settings.yml").read_text(encoding="utf-8")
    assert "max_page: 0" in settings_text


def test_brave_region_mapping_at_ch_und_volle_features(monkeypatch: pytest.MonkeyPatch) -> None:
    """Positivtest: at/ch mappen auf country=AT/CH + search_lang=de; extra_snippets/discussions/faq/infobox werden genutzt."""
    aufrufe: list[dict] = []

    def fake_get(url, *, params=None, headers=None):
        aufrufe.append({"url": url, "params": dict(params or {})})
        return httpx.Response(200, json={
            "query": {"altered": "kopfhörer test"},
            "web": {
                "results": [
                    {
                        "title": "Top Test",
                        "url": "https://test.example.org/a",
                        "description": "Basis-Text.",
                        "extra_snippets": ["Zusatz-Fakt 149 EUR."],
                    }
                ]
            },
            "discussions": {
                "results": [
                    {
                        "data": {
                            "title": "Forum Erfahrung",
                            "url": "https://forum.example.org/t/1",
                            "description": "Langzeittest positiv",
                            "forum_name": "HiFi-Forum",
                        }
                    }
                ]
            },
            "faq": {"results": [{"question": "Laufzeit?", "answer": "30 Stunden"}]},
            "infobox": {"results": [{"title": "Kopfhörer Test", "description": "Akustik-Info"}]},
        })

    class FakeClient:
        get = staticmethod(fake_get)

    ai_web_search_service.shutdown_http_client()
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "k")
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: None)

    for region, expected_country in (("at", "AT"), ("ch", "CH"), ("de", "DE")):
        aufrufe.clear()
        erg = ai_web_search_service.searxng_ergebnis("Kopfhörer Tst", sprache=region)
        p = aufrufe[0]["params"]
        assert p["country"] == expected_country
        assert p["search_lang"] == "de"
        assert p["extra_snippets"] == "true"
        assert "Zusatz-Fakt 149 EUR." in erg["treffer"][0]["snippet"]
        assert any(t["url"] == "https://forum.example.org/t/1" and t.get("quelle") == "HiFi-Forum" for t in erg["treffer"])
        assert erg["antworten"] == ["Laufzeit?: 30 Stunden"]
        assert erg["korrekturen"] == ["kopfhörer test"]


def test_brave_429_mit_searxng_fallback_und_brave_only_seite_10(monkeypatch: pytest.MonkeyPatch) -> None:
    """Negativ-/Grenzfalltests: Brave 429 blockiert weder _direkt_web_fallback noch gesunde 0-Treffer; Brave-only endet auf Seite 10."""
    def fake_get_unresponsive(url, *, params=None, headers=None):
        if "api.search.brave.com" in url:
            return httpx.Response(429, json={"error": "rate_limit"})
        if "127.0.0.1:8888" in url:
            return httpx.Response(200, json={"results": [], "unresponsive_engines": [["google", "CAPTCHA"]]})
        return httpx.Response(404)

    class FakeClientUnresp:
        get = staticmethod(fake_get_unresponsive)

    ai_web_search_service.shutdown_http_client()
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClientUnresp())
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "k")
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    ddg_seen: list[dict] = []
    monkeypatch.setattr(
        ai_web_search_service,
        "_direkt_web_fallback",
        lambda q, limit=20, sprache=None, sicher=False: (
            ddg_seen.append({"q": q, "sicher": sicher})
            or [{"title": "Fallback", "url": "https://fb.example.org/1", "snippet": "ok"}]
        ),
    )

    erg = ai_web_search_service.searxng_ergebnis("test", seite=1, sicher=True)
    assert len(erg["treffer"]) == 1
    assert ddg_seen == [{"q": "test", "sicher": True}]

    # Gesundes SearXNG mit 0 Treffern + Brave 429 liefert sauberes leeres Ergebnis statt 502
    def fake_get_empty_ok(url, *, params=None, headers=None):
        if "api.search.brave.com" in url:
            return httpx.Response(429, json={"error": "rate_limit"})
        return httpx.Response(200, json={"results": []})

    class FakeClientEmpty:
        get = staticmethod(fake_get_empty_ok)

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClientEmpty())
    erg_empty = ai_web_search_service.searxng_ergebnis("asdfqwertzuiop", seite=1)
    assert erg_empty["treffer"] == []
    assert erg_empty["hat_mehr"] is False

    # Brave-only (ohne SearXNG) auf Seite 10 meldet hat_mehr=False
    def fake_get_brave_only(url, *, params=None, headers=None):
        return httpx.Response(200, json={
            "web": {"results": [{"title": "B10", "url": "https://b.example.org/10", "description": "d"}]}
        })

    class FakeClientBraveOnly:
        get = staticmethod(fake_get_brave_only)

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClientBraveOnly())
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: None)
    erg_p10 = ai_web_search_service.searxng_ergebnis("test", seite=10)
    assert erg_p10["hat_mehr"] is False


def test_duckduckgo_safesearch_und_scrape_worker_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Negativ-/Sicherheits-Tests: DuckDuckGo erzwingt kp=1 bei sicher=True; ThreadPool bleibt gedeckelt."""
    ddg_posts: list[dict] = []

    class DdgClient:
        def post(self, url, *, data=None, headers=None):
            ddg_posts.append({"url": url, "data": dict(data or {})})
            return httpx.Response(200, text="")

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: DdgClient())
    ai_web_search_service._search_duckduckgo("test", limit=5, sicher=True)
    assert ddg_posts[0]["data"].get("kp") == "1"

    observed_workers: list[int] = []
    orig_pool = ai_web_search_service.concurrent.futures.ThreadPoolExecutor

    def tracking_pool(*args, **kwargs):
        if "max_workers" in kwargs:
            observed_workers.append(kwargs["max_workers"])
        elif args:
            observed_workers.append(args[0])
        return orig_pool(*args, **kwargs)

    monkeypatch.setattr(ai_web_search_service.concurrent.futures, "ThreadPoolExecutor", tracking_pool)
    monkeypatch.setattr(ai_web_search_service, "_is_safe_public_url", lambda _u: True)
    monkeypatch.setattr(ai_web_search_service, "scrape_url", lambda u, *_a, **_kw: {"content": f"ok {u}"})

    urls = [f"https://example.org/{i}" for i in range(25)]
    res = ai_web_search_service.scrape_top_urls_parallel(urls, max_chars=500, limit=25)
    assert len(res) == 25
    assert observed_workers == [ai_web_search_service.SCRAPE_MAX_WORKERS]


def test_execute_web_search_reicht_safe_search_durch(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Positivtest: Singras _execute_web_search reicht safe_search=True als sicher=True durch."""
    _allow_search(db, regular_user)
    seen: list[dict] = []

    def fake_search(query: str, count: int | None = None, **kwargs):
        seen.append({"query": query, "count": count, **kwargs})
        return [{"title": "Safe", "url": "https://example.org/safe", "snippet": "ok"}]

    monkeypatch.setattr(ai_web_search_service, "search", fake_search)
    res = ai_action_service.execute_read_tool(
        db,
        user=regular_user,
        tool_name="web_search",
        arguments={"query": "familienfilm"},
        safe_search=True,
    )
    assert res["available"] is True
    assert seen == [{"query": "familienfilm", "count": None, "sicher": True}]


def test_search_duckduckgo_fallback_nur_auf_seite_1(monkeypatch: pytest.MonkeyPatch) -> None:
    """Positiv- & Negativtest: DuckDuckGo-Fallback greift ohne Brave-Key auf Seite 1, nie auf Seite > 1."""
    monkeypatch.setattr(ai_web_search_service, "ai_web_search_enabled", lambda: True)
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: None)
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    monkeypatch.setattr(
        ai_web_search_service,
        "_searxng_ergebnis_berechnen",
        lambda *_a, **_kw: {"treffer": [], "vorschlaege": [], "seite": _kw.get("seite", 1), "hat_mehr": False},
    )

    ddg_calls: list[dict] = []

    def fake_ddg(query: str, limit: int = 15, *, sicher: bool = False):
        ddg_calls.append({"query": query, "limit": limit, "sicher": sicher})
        return [{"title": "DDG 1", "url": "https://example.org/ddg", "snippet": "Fallback"}]

    monkeypatch.setattr(ai_web_search_service, "_search_duckduckgo", fake_ddg)

    s1 = ai_web_search_service.search("testfrage", seite=1, sicher=True)
    assert len(s1) == 1
    assert ddg_calls == [{"query": "testfrage", "limit": 20, "sicher": True}]

    s2 = ai_web_search_service.search("testfrage", seite=2, sicher=True)
    assert s2 == []
    assert len(ddg_calls) == 1


def test_scrape_url_retries_once_on_403_with_client_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positivtest: Bei HTTP 403 auf den Browser-UA folgt genau ein Retry mit Client-UA."""
    seen_ua: list[str] = []

    def fake_get(url: str, headers=None, follow_redirects: bool = False):
        ua = str((headers or {}).get("User-Agent") or "")
        seen_ua.append(ua)
        if len(seen_ua) == 1:
            return httpx.Response(403, text="Forbidden", request=httpx.Request("GET", url))
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><head><title>Eisen – Wikipedia</title></head><body><p>Chemisches Element</p></body></html>",
            request=httpx.Request("GET", url),
        )

    class FakeClient:
        get = staticmethod(fake_get)

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, family=0, socktype=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 80))
        ],
    )

    res = ai_web_search_service.scrape_url("https://de.wikipedia.org/wiki/Eisen")
    assert "error" not in res
    assert res["title"] == "Eisen – Wikipedia"
    assert "Chemisches Element" in res["content"]
    assert len(seen_ua) == 2
    assert "Mozilla/5.0" in seen_ua[0]
    assert seen_ua[1] == ai_web_search_service._WIKI_HEADERS["User-Agent"]


def test_scrape_url_403_retry_stops_after_two_attempts_and_skips_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negativtest: Doppeltes 403 bricht nach 2 Versuchen ab; 404 loest keinen Retry aus."""
    calls: list[str] = []

    def fake_403(url: str, headers=None, follow_redirects: bool = False):
        calls.append(str((headers or {}).get("User-Agent") or ""))
        return httpx.Response(403, text="Forbidden", request=httpx.Request("GET", url))

    class Client403:
        get = staticmethod(fake_403)

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, family=0, socktype=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 80))
        ],
    )
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: Client403())
    res_403 = ai_web_search_service.scrape_url("https://blocked.example.org/page")
    assert res_403.get("error") == "http_status_403"
    assert len(calls) == 2

    calls.clear()

    def fake_404(url: str, headers=None, follow_redirects: bool = False):
        calls.append(url)
        return httpx.Response(404, text="Not Found", request=httpx.Request("GET", url))

    class Client404:
        get = staticmethod(fake_404)

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: Client404())
    res_404 = ai_web_search_service.scrape_url("https://missing.example.org/page")
    assert res_404.get("error") == "http_status_404"
    assert len(calls) == 1


def test_scrape_url_403_retry_blocks_ssrf_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negativtest: Auch im 403-Retry werden Redirects auf private IPs fail-closed blockiert."""
    attempt = 0

    def fake_get(url: str, headers=None, follow_redirects: bool = False):
        nonlocal attempt
        attempt += 1
        if attempt == 1:
            return httpx.Response(403, text="Forbidden", request=httpx.Request("GET", url))
        return httpx.Response(
            302,
            headers={"Location": "http://127.0.0.1:8080/internal"},
            request=httpx.Request("GET", url),
        )

    class FakeClient:
        get = staticmethod(fake_get)

    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, family=0, socktype=0: [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                ("127.0.0.1" if host == "127.0.0.1" else "93.184.215.14", 80),
            )
        ],
    )

    res = ai_web_search_service.scrape_url("https://example.org/403-then-ssrf")
    assert res.get("error") == "invalid_or_private_url"


def test_extract_json_ld_and_meta_erweitert() -> None:
    """Positiv- & Negativtests fuer brand, AggregateOffer, Multi-Offers, ItemList, FAQPage und Meta-Fallback."""
    html_ld = """
    <html><head>
      <script type="application/ld+json">{
        "@context": "https://schema.org",
        "@graph": [
          {
            "@type": "Product",
            "name": "Sony WH-1000XM5",
            "brand": {"@type": "Brand", "name": "Sony"},
            "offers": {
              "@type": "AggregateOffer",
              "lowPrice": "279.00",
              "highPrice": "349.00",
              "priceCurrency": "EUR",
              "offerCount": 12
            }
          },
          {
            "@type": "Product",
            "name": "Angebot-Liste",
            "offers": [
              {"price": "199", "priceCurrency": "EUR", "availability": "https://schema.org/InStock", "seller": {"name": "ShopA"}},
              {"price": "205", "priceCurrency": "EUR", "availability": "https://schema.org/OutOfStock", "seller": "ShopB"}
            ]
          },
          {
            "@type": "ItemList",
            "name": "Top Kopfhoerer",
            "itemListElement": [
              {"@type": "ListItem", "position": 1, "item": {"name": "Modell A", "url": "https://example.org/a", "offers": {"price": "99", "priceCurrency": "EUR"}}},
              {"@type": "ListItem", "position": 2, "name": "Modell B", "url": "https://example.org/b"}
            ]
          },
          {
            "@type": "FAQPage",
            "mainEntity": [
              {"@type": "Question", "name": "Wie lange haelt der Akku?", "acceptedAnswer": {"@type": "Answer", "text": "<p>Bis zu 30 Stunden.</p>"}}
            ]
          }
        ]
      }</script>
    </head><body></body></html>
    """
    parsed = ai_web_search_service._extract_json_ld_and_meta(html_ld)
    assert "- Marke: Sony" in parsed
    assert "- Preis: 279.00-349.00 EUR (12 Angebote)" in parsed
    assert "- Preis: 199 EUR (InStock, ShopA)" in parsed
    assert "- Preis: 205 EUR (OutOfStock, ShopB)" in parsed
    assert "- 1. Modell A | Preis: 99 EUR | https://example.org/a" in parsed
    assert "- 2. Modell B | https://example.org/b" in parsed
    assert "- Frage: Wie lange haelt der Akku? -> Antwort: Bis zu 30 Stunden." in parsed

    # OpenGraph-/Meta-Fallback (auch bei vertauschter Attributreihenfolge)
    html_meta = """
    <html><head>
      <meta content="Gutes Mikrofon &amp; Stativ" property="og:title">
      <meta property="og:description" content="USB-Kondensatormikrofon fuer Podcasts">
      <meta content="89.90" property="product:price:amount">
      <meta property="product:price:currency" content="EUR">
    </head></html>
    """
    meta_out = ai_web_search_service._extract_json_ld_and_meta(html_meta)
    assert "**Gutes Mikrofon & Stativ**" in meta_out
    assert "- Beschreibung: USB-Kondensatormikrofon fuer Podcasts" in meta_out
    assert "- Preis: 89.90 EUR" in meta_out

    # Negativtest: nur og:title ohne Preis oder Beschreibung erzeugt keinen Fallback-Block
    html_only_title = '<html><head><meta property="og:title" content="Nur Titel"></head></html>'
    assert ai_web_search_service._extract_json_ld_and_meta(html_only_title) == ""


def test_extract_meta_tags_und_format_offer_grenzfaelle() -> None:
    """Prueft Anfuehrungszeichen, spitze Klammern, leere Spannen und gemischtes JSON-LD+Meta."""
    meta_html = """
    <html><head>
      <meta property="og:title" content="Collector's Edition > Deluxe">
      <meta property='og:description' content='27" OLED Monitor fuer Gaming'>
      <meta property="ignored" data-content="falsch" content="richtig">
      <meta property="empty-val" content="">
    </head></html>
    """
    meta = ai_web_search_service._extract_meta_tags(meta_html)
    assert meta["og:title"] == "Collector's Edition > Deluxe"
    assert meta["og:description"] == '27" OLED Monitor fuer Gaming'
    assert meta["ignored"] == "richtig"
    assert meta["empty-val"] == ""

    assert (
        ai_web_search_service._format_offer(
            {"lowPrice": "", "highPrice": "", "price": "199.00", "priceCurrency": "EUR"}
        )
        == "- Preis: 199.00 EUR"
    )
    assert (
        ai_web_search_service._format_offer(
            {"lowPrice": "", "highPrice": "349", "priceCurrency": "EUR"}
        )
        == "- Preis: bis 349 EUR"
    )
    assert (
        ai_web_search_service._format_offer(
            {"lowPrice": 0, "highPrice": 0, "priceCurrency": "EUR"}
        )
        == "- Preis: ab 0 EUR"
    )
    assert (
        ai_web_search_service._format_offer({"price": 0, "priceCurrency": "EUR"})
        == "- Preis: 0 EUR"
    )
    assert (
        ai_web_search_service._format_offer(
            {"lowPrice": {}, "highPrice": [], "price": [], "offerCount": {}}
        )
        is None
    )

    # Nicht-Preis-JSON-LD (z. B. Organization) + Produktpreis-Meta-Tag uebernimmt den Preis
    html_mixed = """
    <html><head>
      <script type="APPLICATION/LD+JSON">{"@type": "Organization", "name": "ShopXY"}</script>
      <meta property="og:title" content="Gaming-Tastatur">
      <meta property="og:description" content="Nur Teaser ohne Preis">
      <meta property="product:price:amount" content="149.99">
      <meta property="product:price:currency" content="EUR">
    </head></html>
    """
    mixed_out = ai_web_search_service._extract_json_ld_and_meta(html_mixed)
    assert "**Organization: ShopXY**" in mixed_out
    assert "**Gaming-Tastatur**" in mixed_out
    assert "- Preis: 149.99 EUR" in mixed_out
    assert "Nur Teaser ohne Preis" not in mixed_out

    # Hat JSON-LD bereits einen Preis, wird kein doppelter Meta-Preisblock angehaengt
    html_ld_price = """
    <html><head>
      <script type="application/ld+json">{"@type": "Product", "name": "Maus", "offers": {"price": "59.00", "priceCurrency": "EUR"}}</script>
      <meta property="og:title" content="Maus Meta">
      <meta property="product:price:amount" content="69.00">
      <meta property="product:price:currency" content="EUR">
    </head></html>
    """
    ld_price_out = ai_web_search_service._extract_json_ld_and_meta(html_ld_price)
    assert "- Preis: 59.00 EUR" in ld_price_out
    assert "69.00" not in ld_price_out


def test_execute_read_web_page_liefert_hint_bei_fehler(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bei blockierter Seite liefert read_web_page einen Ausweich-Hinweis fuer die KI."""
    _allow_search(db, regular_user)
    monkeypatch.setattr(ai_web_search_service, "ai_web_search_enabled", lambda: True)
    monkeypatch.setattr(
        ai_web_search_service,
        "scrape_url",
        lambda *_a, **_kw: {"error": "http_status_403"},
    )

    res = ai_action_service.execute_read_tool(
        db,
        user=regular_user,
        tool_name="read_web_page",
        arguments={"url": "https://example.org/gesperrt"},
    )
    assert res["success"] is False
    assert res["error"] == "http_status_403"
    assert "Weiche auf andere Suchtreffer aus" in res["hint"]


@pytest.mark.parametrize(
    ("time_range", "brave_freshness"),
    [("day", "pd"), ("week", "pw"), ("month", "pm"), ("year", "py")],
)
def test_search_reicht_time_range_an_brave_und_searxng_weiter(
    monkeypatch: pytest.MonkeyPatch,
    time_range: str,
    brave_freshness: str,
) -> None:
    """time_range wird sauber auf Brave freshness und SearXNG time_range abgebildet."""
    gesehene_aufrufe: list[tuple[str, dict]] = []

    class DummyResp:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    class DummyClient:
        def get(self, url: str, params: dict | None = None, headers: dict | None = None):
            gesehene_aufrufe.append((url, dict(params or {})))
            if "api.search.brave.com" in url:
                return DummyResp(
                    200,
                    {"web": {"results": [{"title": "Brave Treffer", "url": "https://example.org/b", "description": "neu"}]}},
                )
            return DummyResp(
                200,
                {"results": [{"title": "SearXNG Treffer", "url": "https://example.org/s", "content": "aktuell"}]},
            )

    monkeypatch.setattr(ai_web_search_service, "ai_web_search_enabled", lambda: True)
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: "brave-test-key")
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: DummyClient())

    treffer = ai_web_search_service.search("rtx 5070 preis", zeitraum=time_range)
    assert len(treffer) == 2

    brave_req = next(p for u, p in gesehene_aufrufe if "api.search.brave.com" in u)
    searxng_req = next(p for u, p in gesehene_aufrufe if "127.0.0.1:8888" in u)
    assert brave_req["freshness"] == brave_freshness
    assert searxng_req["time_range"] == time_range


def test_execute_web_search_und_read_tools_lehnen_ungueltigen_zeitraum_ab(
    db: Session,
    regular_user: User,
) -> None:
    """Ungueltiges time_range wird in Schema, _execute_web_search und read_tools abgewiesen."""
    from services.ai_stream.read_tools import _gueltige_spekulative_argumente
    from services.ai_tools import system_tools
    from services.openai_compatible_adapter import ProviderToolCall

    _allow_search(db, regular_user)

    with pytest.raises(ai_action_service.AiActionValidationError):
        ai_action_service.execute_read_tool(
            db,
            user=regular_user,
            tool_name="web_search",
            arguments={"query": "rtx 5070 preis", "time_range": "decade"},
        )

    with pytest.raises(ai_action_service.AiActionValidationError, match="Ungueltiger Zeitraum"):
        system_tools._execute_web_search(
            db,
            user=regular_user,
            arguments={"query": "rtx 5070 preis", "time_range": "decade"},
        )

    bad_call = ProviderToolCall(
        id="c-bad",
        name="web_search",
        arguments={"query": "rtx 5070 preis", "time_range": "decade"},
    )
    good_call = ProviderToolCall(
        id="c-good",
        name="web_search",
        arguments={"query": "rtx 5070 preis", "time_range": "month"},
    )
    assert _gueltige_spekulative_argumente(bad_call) is False
    assert _gueltige_spekulative_argumente(good_call) is True


def test_scrape_url_extrahiert_seitenbild_und_verwirft_unsichere_bild_urls(
    db: Session,
    regular_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """scrape_url extrahiert og:image / JSON-LD image, registriert es im Proxy und filtert unsichere URLs."""
    from services.ai_tools import system_tools

    html_og = """
    <html><head>
      <title>Produkt A</title>
      <meta property="og:image" content="/images/gpu.webp">
    </head><body><p>Preis 599 EUR</p></body></html>
    """
    html_ld_list = """
    <html><head>
      <title>Produkt B</title>
      <script type="application/ld+json">{
        "@type": "Product",
        "name": "Produkt B",
        "image": [
          "javascript:alert(1)",
          {"@type": "ImageObject", "url": "https://cdn.example.org/b.jpg"}
        ]
      }</script>
    </head><body><p>Details</p></body></html>
    """
    html_unsafe = """
    <html><head>
      <title>Unsicher</title>
      <meta property="og:image" content="javascript:alert(1)">
      <meta name="twitter:image" content="http://127.0.0.1/intern.png">
      <script type="application/ld+json">{"@type": "Product", "image": "http://192.168.1.5/priv.jpg"}</script>
    </head><body><p>Text</p></body></html>
    """

    assert (
        ai_web_search_service._extract_page_image(html_og, "https://shop.example.org/p/1")
        == "https://shop.example.org/images/gpu.webp"
    )
    assert (
        ai_web_search_service._extract_page_image(html_ld_list, "https://shop.example.org/p/2")
        == "https://cdn.example.org/b.jpg"
    )
    assert ai_web_search_service._extract_page_image(html_unsafe, "https://shop.example.org/p/3") is None

    class DummyResp:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = html_og

    monkeypatch.setattr(ai_web_search_service, "_is_safe_public_url", lambda _u: True)
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: object())
    monkeypatch.setattr(
        ai_web_search_service,
        "_scrape_hole_antwort",
        lambda _c, u, _h: (DummyResp(), u, None),
    )

    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()

    scraped = ai_web_search_service.scrape_url("https://shop.example.org/p/1")
    expected_img = "https://shop.example.org/images/gpu.webp"
    assert scraped["image"] == expected_img
    with ai_web_search_service._bild_lock:
        assert expected_img in ai_web_search_service._bild_urls

    _allow_search(db, regular_user)
    monkeypatch.setattr(ai_web_search_service, "ai_web_search_enabled", lambda: True)
    tool_res = system_tools._execute_read_web_page(
        db,
        user=regular_user,
        arguments={"url": "https://shop.example.org/p/1"},
    )
    assert tool_res["success"] is True
    assert tool_res["image"] == expected_img


def test_suchbild_multi_worker_redis_freigabe_avif_und_thumbnail_src(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multi-Worker-Freigabe über Redis, AVIF-Erkennung, Accept-Header und thumbnail_src."""
    from services import redis_backplane

    fake_store: dict[str, str] = {}
    gesehene_header: list[dict[str, str]] = []

    class FakeRedis:
        def setex(self, key: str, ttl: int, value: str) -> None:
            assert ttl == 900
            if key.startswith("msm:suchbild:allow:"):
                assert value == "1"
            fake_store[key] = value

        def exists(self, key: str) -> int:
            return 1 if key in fake_store else 0

        def get(self, key: str) -> str | None:
            return fake_store.get(key)

    class AvifResp:
        status_code = 200
        is_redirect = False
        content = b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00mif1"

    class FakeClient:
        def get(self, url: str, headers=None, follow_redirects=False):
            gesehene_header.append(dict(headers or {}))
            return AvifResp()

    monkeypatch.setattr(redis_backplane, "get_sync_redis", lambda: FakeRedis())
    monkeypatch.setattr(ai_web_search_service, "_is_safe_public_url", lambda _u: True)
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: FakeClient())

    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()
        ai_web_search_service._bild_daten_cache.clear()

    # Worker A merkt sich das Bild -> schreibt in RAM + Redis
    url = "https://cdn.example.org/produkt.avif"
    ai_web_search_service._merke_bild_url(url)
    assert ai_web_search_service._bild_allow_redis_key(url) in fake_store

    # Worker B hat einen leeren lokalen RAM -> prüft Redis und lädt AVIF
    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()
        ai_web_search_service._bild_daten_cache.clear()

    geladen = ai_web_search_service.hole_such_bild(url)
    assert geladen is not None
    assert geladen[1] == "image/avif"
    assert gesehene_header[0]["Accept"] == "image/webp,image/png,image/jpeg,image/avif,image/*;q=0.8"

    # Worker C hat ebenfalls leeren RAM -> liest validierte Bilddaten direkt aus Redis
    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()
        ai_web_search_service._bild_daten_cache.clear()

    aus_redis = ai_web_search_service.hole_such_bild(url)
    assert aus_redis == geladen
    assert len(gesehene_header) == 1

    # Negativtest: Fehler bei Redis crasht weder _merke_bild_url noch hole_such_bild
    class KaputtRedis:
        def setex(self, *_a):
            raise ConnectionError("redis down")

        def exists(self, *_a):
            raise ConnectionError("redis down")

        def get(self, *_a):
            raise ConnectionError("redis down")

    monkeypatch.setattr(redis_backplane, "get_sync_redis", lambda: KaputtRedis())
    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()
        ai_web_search_service._bild_daten_cache.clear()

    assert ai_web_search_service.hole_such_bild("https://cdn.example.org/unbekannt.png") is None
    ai_web_search_service._merke_bild_url("https://cdn.example.org/lokal-ok.avif")
    assert ai_web_search_service.hole_such_bild("https://cdn.example.org/lokal-ok.avif")[1] == "image/avif"

    # thumbnail_src hat Vorrang vor thumbnail und img_src
    felder = ai_web_search_service._bild_felder_searxng(
        {
            "thumbnail_src": "https://thumb.example.org/1.webp",
            "thumbnail": "https://thumb.example.org/alt.jpg",
            "img_src": "https://orig.example.org/big.png",
        }
    )
    assert felder["bild"] == "https://thumb.example.org/1.webp"
    assert felder["bildOriginal"] == "https://orig.example.org/big.png"


def test_searxng_settings_schaltet_rate_limit_bilder_ab() -> None:
    """brave.images, google images, startpage images und pexels sind in settings.yml deaktiviert."""
    import yaml
    from pathlib import Path

    settings_path = Path(__file__).resolve().parents[2].joinpath("searxng-sidecar", "settings.yml")
    cfg = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
    by_name = {e["name"]: e for e in cfg["engines"] if isinstance(e, dict) and "name" in e}

    for disabled_name in ("brave.images", "google images", "startpage images", "pexels"):
        assert by_name[disabled_name]["disabled"] is True, disabled_name
    assert by_name["startpage images"]["engine"] == "startpage"
    assert by_name["startpage images"]["categories"] == ["images"]
    assert by_name["pexels"]["engine"] == "pexels"
    assert by_name["pexels"]["categories"] == ["images"]
    for enabled_name in ("duckduckgo images", "bing images", "unsplash"):
        assert by_name[enabled_name]["disabled"] is False, enabled_name


def test_hole_such_bild_avif_compatible_brands_und_news_thumbnail_src(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AVIF mit Major-Brand `mif1` und `avif`/`avis` in compatible_brands wird erkannt; fremde `ftyp`-Boxen nicht."""
    antworten = {
        "https://cdn.example.org/mif1.avif": b"\x00\x00\x00\x1cftypmif1\x00\x00\x00\x00mif1avifmiaf",
        "https://cdn.example.org/avis.avif": b"\x00\x00\x00\x1cftypmsf1\x00\x00\x00\x00msf1avis",
        "https://cdn.example.org/fake.mp4": b"\x00\x00\x00\x14ftypmp42\x00\x00\x00\x00mp42avif",
        "https://cdn.example.org/corrupt-size4.avif": b"\x00\x00\x00\x04ftypavif\x00\x00\x00\x00avif",
        "https://cdn.example.org/corrupt-size1.avif": b"\x00\x00\x00\x01ftypavif\x00\x00\x00\x00avif",
    }

    class Resp:
        def __init__(self, content: bytes) -> None:
            self.status_code = 200
            self.is_redirect = False
            self.content = content

    class Client:
        def get(self, url: str, params=None, headers=None, follow_redirects=False):
            if url == "http://127.0.0.1:8888/search":
                return type(
                    "SearchResp",
                    (),
                    {
                        "status_code": 200,
                        "json": staticmethod(
                            lambda: {
                                "results": [
                                    {
                                        "url": "https://news.example/1",
                                        "title": "News",
                                        "thumbnail_src": "https://cdn.example.org/news-thumb.webp",
                                    }
                                ]
                            }
                        ),
                    },
                )()
            return Resp(antworten[url])

    monkeypatch.setattr(ai_web_search_service, "_is_safe_public_url", lambda _u: True)
    monkeypatch.setattr(ai_web_search_service, "_http_client", lambda: Client())
    monkeypatch.setattr(ai_web_search_service, "searxng_url", lambda: "http://127.0.0.1:8888")
    monkeypatch.setattr(ai_web_search_service, "api_key", lambda: None)

    with ai_web_search_service._bild_lock:
        ai_web_search_service._bild_urls.clear()
        ai_web_search_service._bild_daten_cache.clear()

    assert ai_web_search_service.hole_such_bild("https://cdn.example.org/mif1.avif", require_allowlist=False)[1] == "image/avif"
    assert ai_web_search_service.hole_such_bild("https://cdn.example.org/avis.avif", require_allowlist=False)[1] == "image/avif"
    assert ai_web_search_service.hole_such_bild("https://cdn.example.org/fake.mp4", require_allowlist=False) is None
    assert ai_web_search_service.hole_such_bild("https://cdn.example.org/corrupt-size4.avif", require_allowlist=False) is None
    assert ai_web_search_service.hole_such_bild("https://cdn.example.org/corrupt-size1.avif", require_allowlist=False) is None

    erg = ai_web_search_service._searxng_ergebnis_berechnen("news", kategorie="news", nur_searxng=True)
    assert erg["treffer"][0]["bild"] == "https://cdn.example.org/news-thumb.webp"






