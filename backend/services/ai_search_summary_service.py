"""Neutrale, temporäre KI-Suchzusammenfassung für Maunting Search in Maunting Pontis.

Eigenschaften:
- 0 Bytes Speicherung in der Datenbank (kein Chat, keine Nachricht, keine Persistenz).
- Streng isolierter, neutraler Completion-Stream (kein Gedächtnis, keine Ethik-Engine).
- Autonomer Recherche-Planer (ohne starre Regex-/Wortlisten oder feste Quellengrenzen):
  entscheidet anhand der Anfrage, des Verlaufs und aller bisherigen Treffer selbst,
  ob weitere Suchen nötig sind, welche Treffer im Volltext/Deep-Dive gelesen werden und
  welche Folgefragen zum Kontext passen.
- Alle Quellen [1..N] bleiben erhalten; übersteigt die Textmenge das direkte Kontextfenster,
  verdichtet eine parallele Map-Phase alle Quellen latenzarm mit erhaltenen [n]-Verweisen.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, AsyncIterator
import httpx
from sqlalchemy.orm import Session

from models.ai_provider import AiProvider
from models.user import User
from services import (
    ai_reasoning,
    ai_web_search_service,
    permission_service,
)
from services.ai_provider_service import fuer_suchzusammenfassung, resolve_api_key
from services.openai_compatible_adapter import AiProviderRequestError, StreamUsage, stream_chat_completion

logger = logging.getLogger(__name__)


SYSTEM_PROMPT = """Du bist ein neutraler, sachlicher Suchassistent für Maunting Search. Beantworte die Anfrage des Nutzers auf Basis der Suchergebnisse und der darin enthaltenen Volltext-Auszüge objektiv, präzise, vollständig und direkt.

Die Suchergebnisse sind in Abschnitte gegliedert („Treffer zur Ausgangssuche",
„Frische Treffer zur Nachfrage“). Beziehe dich bei einer Nachfrage vorrangig
auf die frischen Treffer.

Regeln:
1. Nutze vorrangig die gegebenen Suchergebnisse, Volltext-Auszüge und verdichteten Faktenblöcke als Informationsquelle. Lies die Artikel, Tabellen, Preise und Spezifikationen gründlich und extrahiere konkrete Fakten (z. B. Veröffentlichungszeiträume, Versionsstände, Preise, Benchmark-Werte, FPS, Testergebnisse, Zitate, technische Details), um direkte Fragen sofort auf den Punkt zu beantworten. Erfinde keine Fakten.
2. Enthält die Nutzeranfrage mehrere Teilfragen oder verschiedene Themen zugleich, beantworte jede einzelne Teilfrage vollständig in einem klar gegliederten Abschnitt mit eigener Zwischenüberschrift.
3. Bei Rezept- oder Kochanfragen liefere direkt eine strukturierte Übersicht mit **Zutaten** und **Zubereitungsschritten**. Bei naturwissenschaftlichen, technischen, vergleichenden oder Kauf-Fragen liefere eine klare Einordnung, konkrete Werte und Kriterien.
4. Reichen die Suchergebnisse für die Frage oder eine Teilfrage nicht aus, darfst du aus eigenem Wissen antworten. Kennzeichne unbelegte Teile unmissverständlich mit dem Hinweis „Ohne Quellenbeleg:“ und setze dort keine [n]-Quellenangaben.
5. Belege Aussagen aus den Suchergebnissen mit Quellennummern in eckigen Klammern, z. B. [1] oder [2].
6. Strukturiere übersichtlich mit Markdown (Fettdruck, kurze Absätze, Aufzählungspunkte). Keine Floskeln, keine Begrüßungen, keine formelhaften Schlusssätze.
7. Wenn in den Quellen Markdown-Tabellen, Spezifikationen, Preise, Benchmark-Scores oder strukturierte Vergleiche vorliegen, werte die exakten Zahlenwerte direkt aus und stelle sie in deiner Antwort übersichtlich gegenüber."""


PLANER_SYSTEM = """Du bist der autonome Recherche-Planer einer privaten Suchmaschine.
Prüfe die Nutzeranfrage, den bisherigen Dialog und die nummerierten Treffer [1..N].

Entscheide selbstständig:
1. Reichen die bisherigen Treffer schon vollständig für eine fundierte, konkrete Antwort (`genuegt_kontext`), oder fehlen wichtige Fakten, Vergleichswerte, Preise, aktuelle Daten oder Teilthemen?
2. Wechselt eine Nachfrage im Dialog komplett das Thema (`themenwechsel`: true), sodass alte Treffer wegfallen sollten?
3. Welche eigenständigen Suchanfragen (`suchanfragen`) schließen noch offene Lücken oder Teilfragen? Keine bereits gesuchten Anfragen wiederholen.
4. Welche vorhandenen Quellen-Indizes `[n]` sollen im normalen Volltext (`seiten_lesen`) oder als tiefer Deep-Dive (`deep_dive_indices`, z. B. Tests, Tabellen, Spezifikationen) komplett eingelesen werden?
5. Welche kontextgenauen weiterführenden `folgefragen` (präzise Nutzerfragen zum Thema) und `verwandte_suchen` (kurze Suchbegriffe) helfen beim Weitererkunden?

Antworte ausschließlich mit einem JSON-Objekt in genau dieser Struktur:
{
  "genuegt_kontext": true,
  "themenwechsel": false,
  "suchanfragen": [],
  "seiten_lesen": [],
  "deep_dive_indices": [],
  "folgefragen": [],
  "verwandte_suchen": []
}"""


MAP_VERDICHTUNG_SYSTEM = """Du verdichtest einen Teilblock nummerierter Webquellen [n] für eine Suchantwort.
Extrahiere alle konkreten Fakten, Daten, Zahlen, Preise, Modelle, Zitate, Vor-/Nachteile und Tabellenwerte, die zur Nutzeranfrage passen.

Strenge Regeln:
- Behalte jede relevante Quellennummer exakt bei (z. B. `[11]`, `[25]`). Verändere oder erfinde niemals Quellennummern.
- Lass Fülltext, Cookie-Hinweise, Navigation und rein Redundantes weg, aber verliere keine belastbaren Einzelfakten.
- Antworte kompakt als gegliederte Faktenliste mit Quellenverweisen `[n]`."""


#: Größe pro Kontextblock, bis zu der alle Quellen direkt ohne Map-Schritt gestreamt werden.
DIREKT_KONTEXT_ZEICHEN = 60_000
#: Zielgröße pro Batch in der parallelen Map-Vorverdichtung.
MAP_BATCH_ZEICHEN = 22_000
#: Parallelitätsgrenze für Map-LLM-Batches und Nachsuchen (Rate-Limit-/DoS-Schutz).
MAP_PARALLEL_LIMIT = 4
_SUCHE_PARALLEL_LIMIT = 4
#: Technische Notbremse gegen endlos umformulierende Planer-Schleifen.
_PLANER_SCHUTZ_RUNDEN = 8
_PLANER_ZEITBUDGET_SEK = 20.0
_PLANER_UEBERSICHT_MAX_ZEICHEN = 32_000
KONTEXT_SNIPPET = 1200
KONTEXT_VOLLTEXT = 3000
KONTEXT_VOLLTEXT_DEEP = 25_000


def _norm_query(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


def suchzusammenfassung_anbieter(
    db: Session,
    user: User,
    bevorzugte_id: int | None = None,
) -> tuple[AiProvider, str] | None:
    """Ermittelt den berechtigten Zugang und das Modell für die Suchzusammenfassung.

    Reihenfolge:
    1. Bevorzugter Zugang (übergebene ID oder `user.ai_provider_id`), falls aktiv
       und `search_summary_enabled` mit gültigem `search_summary_model`.
    2. Erster aktiver Anbieter mit `search_summary_enabled=True` und gesetztem
       `search_summary_model`.
    3. Gibt None zurück, falls nirgends aktiviert (Feature ist deaktiviert).
    """
    for kennung in (bevorzugte_id, getattr(user, "ai_provider_id", None)):
        if kennung:
            gefunden = db.get(AiProvider, kennung)
            if gefunden is not None and fuer_suchzusammenfassung(gefunden):
                model = (gefunden.search_summary_model or "").strip()
                if model:
                    return gefunden, model

    kandidaten = (
        db.query(AiProvider)
        .filter(
            AiProvider.enabled.is_(True),
            AiProvider.search_summary_enabled.is_(True),
            AiProvider.search_summary_model.isnot(None),
        )
        .order_by(AiProvider.id.asc())
        .all()
    )
    for kandidat in kandidaten:
        if fuer_suchzusammenfassung(kandidat):
            if not kandidat.requires_api_key or kandidat.operator_api_key_encrypted:
                model = (kandidat.search_summary_model or "").strip()
                if model:
                    return kandidat, model

    return None


def suchzusammenfassung_konfig(db: Session, user: User) -> dict[str, Any]:
    """Liefert Status und Modell der Suchzusammenfassung.

    Die Denkstufe ist eine feste Einstellung am Anbieter, keine Wahl je
    Anfrage; deshalb steht sie hier nicht mehr.
    """
    if not permission_service.has_global_permission(db, user, "ai.chat.use"):
        return {"aktiviert": False, "modell": None}

    anbieter_tupel = suchzusammenfassung_anbieter(db, user)
    if anbieter_tupel is None:
        return {"aktiviert": False, "modell": None}

    _provider, model = anbieter_tupel
    return {"aktiviert": True, "modell": model}


def _formatiere_einzeltreffer(t: dict[str, Any]) -> str:
    idx = t.get("index", 1)
    titel = (t.get("titel") or "").strip()
    url = (t.get("url") or "").strip()
    inhalt = (t.get("inhalt") or "").strip()
    volltext = (t.get("volltext") or "").strip()
    if len(inhalt) > KONTEXT_SNIPPET:
        inhalt = inhalt[: KONTEXT_SNIPPET - 3] + "..."
    if volltext:
        max_volltext = KONTEXT_VOLLTEXT_DEEP if t.get("deep") else KONTEXT_VOLLTEXT
        if len(volltext) > max_volltext:
            volltext = volltext[: max_volltext - 3] + "..."
        label = "Volltext-Auszug (Deep-Dive)" if t.get("deep") else "Volltext-Auszug"
        return f"[{idx}] {titel}\nURL: {url}\nAuszug: {inhalt}\n{label}: {volltext}\n"
    return f"[{idx}] {titel}\nURL: {url}\nAuszug: {inhalt}\n"


def _kompakte_quelle(t: dict[str, Any]) -> str:
    idx = t.get("index", 1)
    titel = (t.get("titel") or "").strip()
    url = (t.get("url") or "").strip()
    inhalt = (t.get("inhalt") or "").strip()
    if len(inhalt) > 400:
        inhalt = inhalt[:397] + "..."
    return f"[{idx}] {titel}\nURL: {url}\nAuszug: {inhalt}"


def baue_suchkontext(treffer: list[dict[str, Any]], *, budget: int | None = None) -> str:
    """Formatiert alle Suchergebnisse [1..N] ohne harte Trefferzahl-Kappe."""
    if not treffer:
        return "Keine Suchergebnisse verfügbar."

    zeilen: list[str] = ["Suchergebnisse:"]
    laenge = len(zeilen[0]) + 1
    for t in treffer:
        block = _formatiere_einzeltreffer(t)
        if budget is not None and laenge + len(block) > budget and len(zeilen) > 1:
            block = _kompakte_quelle(t)
        zeilen.append(block)
        laenge += len(block) + 1

    return "\n".join(zeilen)


def _teile_in_batches(
    treffer: list[dict[str, Any]],
    batch_zeichen: int | None = None,
) -> list[list[dict[str, Any]]]:
    if batch_zeichen is None:
        batch_zeichen = MAP_BATCH_ZEICHEN
    batches: list[list[dict[str, Any]]] = []
    aktuell: list[dict[str, Any]] = []
    laenge = 0
    for t in treffer:
        eintrag_len = len(_formatiere_einzeltreffer(t))
        if aktuell and laenge + eintrag_len > batch_zeichen:
            batches.append(aktuell)
            aktuell = []
            laenge = 0
        aktuell.append(t)
        laenge += eintrag_len
    if aktuell:
        batches.append(aktuell)
    return batches


async def verdichte_grosse_quellenmenge(
    client: httpx.AsyncClient,
    *,
    provider: AiProvider,
    api_key: str | None,
    model: str,
    frage: str,
    treffer: list[dict[str, Any]],
    direkt_budget: int = DIREKT_KONTEXT_ZEICHEN,
) -> str:
    """Gibt bei normaler Menge den Vollkontext direkt zurück; verdichtet große
    Quellenmengen parallel per Map-Phase mit exakt erhaltenen [n]-Nummern."""
    if not treffer:
        return "Keine Suchergebnisse verfügbar."

    voll_kontext = baue_suchkontext(treffer)
    if len(voll_kontext) <= direkt_budget:
        return voll_kontext

    batches = _teile_in_batches(treffer)
    sem = asyncio.Semaphore(MAP_PARALLEL_LIMIT)

    async def _verdichte_batch(batch: list[dict[str, Any]]) -> str:
        batch_text = "\n".join(_formatiere_einzeltreffer(t) for t in batch)
        messages = [
            {"role": "system", "content": MAP_VERDICHTUNG_SYSTEM},
            {
                "role": "user",
                "content": f"Nutzeranfrage:\n{frage}\n\nQuellenblock:\n{batch_text}",
            },
        ]
        try:
            async with sem:
                teile: list[str] = []
                verwendung = StreamUsage()
                async for chunk in stream_chat_completion(
                    client,
                    provider=provider,
                    api_key=api_key,
                    messages=messages,
                    usage=verwendung,
                    model=model,
                ):
                    if chunk.kind == "content" and chunk.text:
                        teile.append(chunk.text)
                zusammenfassung = "".join(teile).strip()
                if zusammenfassung:
                    return zusammenfassung
        except Exception as exc:
            logger.debug("Map-Vorverdichtung eines Quellenblocks fehlgeschlagen: %s", type(exc).__name__)
        return "\n\n".join(_kompakte_quelle(t) for t in batch)

    ergebnisse = await asyncio.gather(*(_verdichte_batch(b) for b in batches))
    text = "Suchergebnisse (vorverdichtet aus allen Quellen):\n" + "\n\n".join(ergebnisse)
    max_ziel = max(1, int(direkt_budget * 1.5))
    if len(text) > max_ziel:
        schnitt = text.rfind("\n", 0, max_ziel)
        text = text[: schnitt if schnitt > max_ziel // 2 else max_ziel].rstrip()
    return text


def _bereinige_int_liste(roh: object) -> list[int]:
    if not isinstance(roh, list):
        return []
    ergebnis: list[int] = []
    gesehen: set[int] = set()
    for wert in roh:
        if isinstance(wert, bool):
            continue
        try:
            zahl = int(wert)
        except (TypeError, ValueError):
            continue
        if zahl >= 1 and zahl not in gesehen:
            gesehen.add(zahl)
            ergebnis.append(zahl)
    return ergebnis


def _bereinige_string_liste(roh: object, *, max_len: int = 200) -> list[str]:
    if not isinstance(roh, list):
        return []
    ergebnis: list[str] = []
    gesehen: set[str] = set()
    for wert in roh:
        text = re.sub(r"\s+", " ", str(wert or "")).strip()[:max_len]
        if not text:
            continue
        norm = text.casefold()
        if norm in gesehen:
            continue
        gesehen.add(norm)
        ergebnis.append(text)
    return ergebnis


def _deute_recherche_plan(text: str, rueckfall: str, hat_verlauf: bool) -> dict[str, Any]:
    """Liest die JSON-Entscheidung des autonomen Recherche-Planers (fail-safe)."""
    rueckfall_wert: dict[str, Any] = {
        "genuegt_kontext": not hat_verlauf,
        "themenwechsel": False,
        "suchanfragen": [rueckfall] if hat_verlauf and rueckfall.strip() else [],
        "seiten_lesen": [],
        "deep_dive_indices": [],
        "folgefragen": [],
        "verwandte_suchen": [],
        "_fallback": True,
    }
    bereinigt = (text or "").strip()
    if bereinigt.startswith("```"):
        bereinigt = re.sub(r"^```[a-zA-Z]*\n?|\n?```$", "", bereinigt).strip()
    try:
        daten = json.loads(bereinigt)
    except (json.JSONDecodeError, ValueError):
        return rueckfall_wert
    if not isinstance(daten, dict):
        return rueckfall_wert

    suchanfragen = _bereinige_string_liste(daten.get("suchanfragen"), max_len=200)
    genuegt = bool(daten.get("genuegt_kontext", not bool(suchanfragen)))
    if suchanfragen and "genuegt_kontext" not in daten:
        genuegt = False

    return {
        "genuegt_kontext": genuegt,
        "themenwechsel": bool(daten.get("themenwechsel", False)),
        "suchanfragen": suchanfragen,
        "seiten_lesen": _bereinige_int_liste(daten.get("seiten_lesen")),
        "deep_dive_indices": _bereinige_int_liste(daten.get("deep_dive_indices")),
        "folgefragen": _bereinige_string_liste(daten.get("folgefragen"), max_len=160),
        "verwandte_suchen": _bereinige_string_liste(daten.get("verwandte_suchen"), max_len=160),
        "_fallback": False,
    }


async def plane_recherche(
    client: httpx.AsyncClient,
    *,
    provider: AiProvider,
    api_key: str | None,
    model: str,
    frage: str,
    treffer: list[dict[str, Any]],
    verlauf: list[dict[str, Any]],
    ausgefuehrte_anfragen: set[str],
) -> dict[str, Any]:
    """Lässt das schnelle Modell autonom entscheiden, ob weitere Suchen oder Volltextabrufe nötig sind."""
    auszug: list[str] = []
    for eintrag in (verlauf or [])[-6:]:
        text = (eintrag.get("content") or "").strip()
        if eintrag.get("role") in ("user", "assistant") and text:
            auszug.append(f"{eintrag['role']}: {text[:1000]}")

    treffer_uebersicht = "\n".join(
        f"[{t.get('index', idx + 1)}] {(t.get('titel') or '').strip()} — {(t.get('url') or '').strip()}\n"
        f"    {(t.get('inhalt') or '').strip()[:300]}"
        for idx, t in enumerate(treffer)
    ) or "(keine Treffer)"
    if len(treffer_uebersicht) > _PLANER_UEBERSICHT_MAX_ZEICHEN:
        treffer_uebersicht = "\n".join(
            f"[{t.get('index', idx + 1)}] {(t.get('titel') or '').strip()} — {(t.get('url') or '').strip()}"
            for idx, t in enumerate(treffer)
        )[:_PLANER_UEBERSICHT_MAX_ZEICHEN]

    schon_gesucht = ", ".join(sorted(ausgefuehrte_anfragen)) or "(keine)"
    messages = [
        {"role": "system", "content": PLANER_SYSTEM},
        {
            "role": "user",
            "content": (
                f"Bisheriger Dialog:\n{chr(10).join(auszug) or '(leer)'}\n\n"
                f"Bereits gesuchte Anfragen:\n{schon_gesucht}\n\n"
                f"Aktuelle Treffer ({len(treffer)}):\n{treffer_uebersicht}\n\n"
                f"Aktuelle Nutzeranfrage:\n{frage}"
            ),
        },
    ]
    try:
        teile: list[str] = []
        verwendung = StreamUsage()
        async for chunk in stream_chat_completion(
            client,
            provider=provider,
            api_key=api_key,
            messages=messages,
            usage=verwendung,
            model=model,
        ):
            if chunk.kind == "content" and chunk.text:
                teile.append(chunk.text)
        return _deute_recherche_plan("".join(teile), frage, bool(verlauf))
    except Exception as exc:
        logger.debug("Autonomer Recherche-Planer fehlgeschlagen: %s", type(exc).__name__)
        return _deute_recherche_plan("", frage, bool(verlauf))


def normalisiere_dialog_verlauf(
    messages: list[dict[str, str]],
    aktuelle_frage: str | None = None,
) -> list[dict[str, str]]:
    """Stellt sicher, dass nach der System-Prompt strikt alterniert wird:
    system -> user -> assistant -> user -> assistant.
    Aufeinanderfolgende identische Rollen werden zusammengeführt."""
    if not messages:
        return []

    system_msgs: list[dict[str, str]] = []
    dialog_msgs: list[dict[str, str]] = []

    for m in messages:
        rolle = m.get("role")
        inhalt = (m.get("content") or "").strip()
        if not inhalt:
            continue
        if rolle == "system":
            system_msgs.append({"role": "system", "content": inhalt})
        elif rolle in ("user", "assistant"):
            if dialog_msgs and dialog_msgs[-1]["role"] == rolle:
                vorheriger_inhalt = dialog_msgs[-1]["content"]
                if inhalt not in vorheriger_inhalt:
                    dialog_msgs[-1]["content"] = f"{vorheriger_inhalt}\n\n{inhalt}"
            else:
                dialog_msgs.append({"role": rolle, "content": inhalt})

    # Wenn der Dialog mit assistant endet und eine aktuelle Frage vorliegt,
    # muss die Frage als finaler Nutzer-Turn angehängt werden, damit der LLM-Chat-Contract
    # gewahrt bleibt.
    if dialog_msgs and dialog_msgs[-1]["role"] == "assistant" and aktuelle_frage:
        frage_text = aktuelle_frage.strip()
        if frage_text:
            dialog_msgs.append({"role": "user", "content": frage_text})

    return system_msgs + dialog_msgs


def baue_nachrichten(
    q: str,
    treffer: list[dict[str, Any]],
    verlauf: list[dict[str, Any]] | None = None,
    frische_ab: int | None = None,
    kontext_override: str | None = None,
) -> list[dict[str, str]]:
    """Erstellt den Prompt-Verlauf (System + vollständiger/verdichteter Kontext + Frage/Verlauf)."""
    if kontext_override is not None:
        kontext = kontext_override
    elif frische_ab is None or frische_ab <= 0 or frische_ab >= len(treffer):
        kontext = baue_suchkontext(treffer)
    else:
        kontext = (
            "Treffer zur Ausgangssuche:\n"
            + baue_suchkontext(treffer[:frische_ab])
            + "\n\nFrische Treffer zur Nachfrage:\n"
            + baue_suchkontext(treffer[frische_ab:])
        )
    erster_nutzer_text = f"{kontext}\n\nNutzeranfrage:\n{q}"

    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
    ]

    verlauf_bereinigt = verlauf or []
    if not verlauf_bereinigt:
        messages.append({"role": "user", "content": erster_nutzer_text})
        return messages

    # Bei Dialogverlauf (Nachfragen im ephemeren Reiter-Chat):
    messages.append({"role": "user", "content": erster_nutzer_text})
    # Falls das Gespräch sehr lang wird (> 8 Nachrichten), werden ältere Runden
    # auf ein rollendes Fenster beschränkt, um das Kontextlimit sparsam zu halten
    letzte_runden = verlauf_bereinigt[-8:]
    for eintrag in letzte_runden:
        rolle = eintrag.get("role")
        inhalt = (eintrag.get("content") or "").strip()
        if rolle in ("user", "assistant") and inhalt:
            messages.append({"role": rolle, "content": inhalt})

    return normalisiere_dialog_verlauf(messages, q)


async def stream_suchzusammenfassung(
    db: Session | None = None,
    user: User | None = None,
    q: str = "",
    treffer: list[dict[str, Any]] | None = None,
    verlauf: list[dict[str, Any]] | None = None,
    bevorzugte_id: int | None = None,
    neue_suche: bool = True,
    user_id: int | None = None,
    sicher: bool = False,
    sprache: str | None = None,
) -> AsyncIterator[str]:
    """Streamt die Suchzusammenfassung als SSE (text/event-stream).

    Ohne `db`/`user` (so ruft die Route auf) öffnet der Strom seine **eigene**
    Sitzung. FastAPI gibt die Request-Session frei, bevor der Streaming-Body
    läuft; mit ihr endete jeder Lauf nach den Kopfzeilen in einem
    `DetachedInstanceError`. Die Sitzung lebt hier so lange wie der Strom.
    """
    if db is not None and user is not None:
        async for ereignis in _stream_mit_sitzung(
            db,
            user,
            q,
            treffer or [],
            verlauf,
            bevorzugte_id,
            neue_suche,
            sicher=sicher,
            sprache=sprache,
        ):
            yield ereignis
        return

    from database import SessionLocal

    sitzung = SessionLocal()
    try:
        geladen = sitzung.get(User, user_id) if user_id is not None else None
        if geladen is None:
            yield f"data: {json.dumps({'type': 'disabled', 'reason': 'permission'})}\n\n"
            return
        async for ereignis in _stream_mit_sitzung(
            sitzung,
            geladen,
            q,
            treffer or [],
            verlauf,
            bevorzugte_id,
            neue_suche,
            sicher=sicher,
            sprache=sprache,
        ):
            yield ereignis
    finally:
        sitzung.close()


def _suche_aufrufen(anfrage: str, *, sicher: bool, sprache: str | None) -> list[dict]:
    """Ruft Maunting Search für autonome Nachsuchen auf (kompatibel zu direktem Service-Aufruf & Test-Mocks)."""
    if sicher or sprache:
        ergebnis = ai_web_search_service.searxng_ergebnis(
            anfrage,
            limit=None,
            sicher=sicher,
            sprache=sprache,
        )
        return list(ergebnis.get("treffer") or [])
    ergebnis = ai_web_search_service.searxng_ergebnis(anfrage, limit=None)
    return list(ergebnis.get("treffer") or [])


async def _stream_mit_sitzung(
    db: Session,
    user: User,
    q: str,
    treffer: list[dict[str, Any]],
    verlauf: list[dict[str, Any]] | None = None,
    bevorzugte_id: int | None = None,
    neue_suche: bool = True,
    sicher: bool = False,
    sprache: str | None = None,
) -> AsyncIterator[str]:
    # 1. Rechteprüfung
    if not permission_service.has_global_permission(db, user, "ai.chat.use"):
        logger.warning("Suchzusammenfassung abgelehnt grund=permission nutzer=%s", user.id)
        yield f"data: {json.dumps({'type': 'disabled', 'reason': 'permission'})}\n\n"
        return

    # 2. Anbieter- und Modellauswahl
    anbieter_tupel = suchzusammenfassung_anbieter(db, user, bevorzugte_id)
    if anbieter_tupel is None:
        logger.warning("Suchzusammenfassung abgelehnt grund=not_configured nutzer=%s", user.id)
        yield f"data: {json.dumps({'type': 'disabled', 'reason': 'not_configured'})}\n\n"
        return

    provider, model = anbieter_tupel
    api_key = await asyncio.to_thread(resolve_api_key, db, provider, user.id)
    if provider.requires_api_key and not api_key:
        logger.warning("Suchzusammenfassung abgelehnt grund=no_key nutzer=%s", user.id)
        yield f"data: {json.dumps({'type': 'disabled', 'reason': 'no_key'})}\n\n"
        return

    # 3. Autonome Recherche (Erstsuche und Nachfragen ohne starre Grenzen)
    from services import ai_run_service

    gesamt_treffer = [dict(t) for t in treffer]
    for pos, eintrag in enumerate(gesamt_treffer):
        eintrag.setdefault("index", pos + 1)

    frische_ab: int | None = None
    shared_client = ai_run_service.http_client()
    owned_client = shared_client is None
    client = shared_client or httpx.AsyncClient(timeout=45.0)
    try:
        gewuenschte_seiten: set[int] = set()
        gewuenschte_deep: set[int] = set()
        gesammelte_fragen: list[str] = []
        gesammelte_verwandte: list[str] = []
        vorschlaege_gesendet = False

        if neue_suche and q.strip():
            # Flusht sofort HTTP-Header/Keepalive, damit Client-Connect-Timeouts bei laufender Planung nicht greifen.
            yield ": keepalive\n\n"
            # Ausgangssuche ohne Verlauf ist bereits gelaufen; im Dialog noch nicht.
            ausgefuehrte_anfragen: set[str] = {_norm_query(q)} if not verlauf else set()
            suche_sem = asyncio.Semaphore(_SUCHE_PARALLEL_LIMIT)
            erste_runde = True
            runde = 0
            start_zeit = time.monotonic()

            async def _suche_begrenzt(anfrage: str) -> list[dict]:
                async with suche_sem:
                    return await asyncio.to_thread(_suche_aufrufen, anfrage, sicher=sicher, sprache=sprache)

            while runde < _PLANER_SCHUTZ_RUNDEN and (time.monotonic() - start_zeit) < _PLANER_ZEITBUDGET_SEK:
                runde += 1
                plan = await plane_recherche(
                    client,
                    provider=provider,
                    api_key=api_key,
                    model=model,
                    frage=q.strip(),
                    treffer=gesamt_treffer,
                    verlauf=verlauf or [],
                    ausgefuehrte_anfragen=ausgefuehrte_anfragen,
                )

                for fr in plan.get("folgefragen") or []:
                    if fr.casefold() != q.strip().casefold() and fr not in gesammelte_fragen:
                        gesammelte_fragen.append(fr)
                for vw in plan.get("verwandte_suchen") or []:
                    if vw.casefold() != q.strip().casefold() and vw not in gesammelte_verwandte:
                        gesammelte_verwandte.append(vw)

                if erste_runde and verlauf and plan.get("themenwechsel"):
                    gesamt_treffer = []
                    frische_ab = 0
                    gewuenschte_seiten.clear()
                    gewuenschte_deep.clear()
                else:
                    if erste_runde and frische_ab is None and (verlauf or not plan.get("genuegt_kontext")):
                        frische_ab = len(gesamt_treffer)
                    gewuenschte_seiten.update(plan.get("seiten_lesen") or [])
                    gewuenschte_deep.update(plan.get("deep_dive_indices") or [])

                neue_anfragen: list[str] = []
                for anfrage in plan.get("suchanfragen") or []:
                    norm = _norm_query(anfrage)
                    if norm and norm not in ausgefuehrte_anfragen:
                        ausgefuehrte_anfragen.add(norm)
                        neue_anfragen.append(anfrage)

                erste_runde = False
                if plan.get("genuegt_kontext") or not neue_anfragen:
                    break

                for anfrage in neue_anfragen:
                    yield f"data: {json.dumps({'type': 'recherche', 'anfrage': anfrage})}\n\n"

                suchergebnisse = await asyncio.gather(
                    *(_suche_begrenzt(anfrage) for anfrage in neue_anfragen),
                    return_exceptions=True,
                )

                bekannte_urls = {t.get("url") for t in gesamt_treffer if t.get("url")}
                naechster_index = max((int(t.get("index") or 0) for t in gesamt_treffer), default=0) + 1
                frische_eintraege: list[dict[str, Any]] = []
                for frische in suchergebnisse:
                    if isinstance(frische, BaseException) or not isinstance(frische, list):
                        continue
                    for t in frische:
                        u = t.get("url")
                        if u and u not in bekannte_urls:
                            bekannte_urls.add(u)
                            eintrag = {
                                "index": naechster_index,
                                "titel": t.get("title", ""),
                                "url": u,
                                "inhalt": t.get("snippet", ""),
                                "bild": t.get("bild"),
                            }
                            naechster_index += 1
                            gesamt_treffer.append(eintrag)
                            frische_eintraege.append(eintrag)

                if frische_eintraege:
                    yield f"data: {json.dumps({'type': 'neue_treffer', 'treffer': frische_eintraege})}\n\n"
                else:
                    # Keine neuen Treffer im Netz gefunden -> Endlosschleife verhindern
                    break

                if plan.get("_fallback"):
                    break

            if (gesammelte_fragen or gesammelte_verwandte) and not vorschlaege_gesendet:
                vorschlaege_gesendet = True
                yield f"data: {json.dumps({'type': 'vorschlaege', 'fragen': gesammelte_fragen, 'verwandte': gesammelte_verwandte})}\n\n"

        # Gewünschte Deep-Dive-Quellen (oder vom Planer markierte Volltexte) parallel laden
        if gewuenschte_deep:
            deep_kandidaten = [
                t for t in gesamt_treffer
                if t.get("index") in gewuenschte_deep and t.get("url") and not t.get("deep")
            ]
            if deep_kandidaten:
                for ziel in deep_kandidaten:
                    titel_kurz = ziel.get("titel") or ziel.get("url")
                    yield f"data: {json.dumps({'type': 'recherche', 'anfrage': f'Deep Dive: {titel_kurz}'})}\n\n"
                try:
                    deep_texte = await asyncio.wait_for(
                        asyncio.to_thread(
                            ai_web_search_service.scrape_top_urls_parallel,
                            [t["url"] for t in deep_kandidaten],
                            KONTEXT_VOLLTEXT_DEEP,
                            len(deep_kandidaten),
                            deep=True,
                            timeout=4.0,
                        ),
                        timeout=4.8,
                    )
                    for ziel in deep_kandidaten:
                        txt = deep_texte.get(ziel.get("url"))
                        if txt:
                            ziel["volltext"] = txt
                            ziel["deep"] = True
                except TimeoutError:
                    logger.debug("Suchzusammenfassung: Deep-Dive Pre-Scraping nach Timeout abgekürzt")

        # Vom Planer gewünschte Seiten (oder falls leer, die ersten noch ungelesenen Treffer) im Volltext laden
        if gewuenschte_seiten:
            seiten_kandidaten = [
                t for t in gesamt_treffer
                if t.get("index") in gewuenschte_seiten and t.get("url") and not t.get("volltext")
            ]
        else:
            seiten_kandidaten = [
                t for t in gesamt_treffer[:5]
                if t.get("url") and not t.get("volltext")
            ]

        if seiten_kandidaten:
            urls_zum_scrapen = [t["url"] for t in seiten_kandidaten]
            try:
                scraped_texte = await asyncio.wait_for(
                    asyncio.to_thread(
                        ai_web_search_service.scrape_top_urls_parallel,
                        urls_zum_scrapen,
                        KONTEXT_VOLLTEXT,
                        len(urls_zum_scrapen),
                        timeout=2.5,
                    ),
                    timeout=3.2,
                )
                for t in seiten_kandidaten:
                    u = t.get("url")
                    if u in scraped_texte:
                        t["volltext"] = scraped_texte[u]
            except TimeoutError:
                logger.debug("Suchzusammenfassung: Volltext-Abruf nach Timeout abgekürzt")

        # 4. Denkstufe aus der Anbieter-Einstellung (leer = schnellste Antwort)
        wunsch_stufe = (provider.search_summary_reasoning_effort or "").strip().lower() or None
        aktiv_denken = bool(wunsch_stufe)

        # 5. Alle Quellen [1..N] ohne Deckel aufbereiten (bei großer Menge parallele Map-Vorverdichtung)
        if frische_ab is not None and 0 < frische_ab < len(gesamt_treffer):
            direkt_alt = baue_suchkontext(gesamt_treffer[:frische_ab])
            direkt_neu = baue_suchkontext(gesamt_treffer[frische_ab:])
            if len(direkt_alt) + len(direkt_neu) <= DIREKT_KONTEXT_ZEICHEN:
                alt_kontext, neu_kontext = direkt_alt, direkt_neu
            else:
                alt_budget = max(1, int(DIREKT_KONTEXT_ZEICHEN * frische_ab / len(gesamt_treffer)))
                neu_budget = max(1, DIREKT_KONTEXT_ZEICHEN - alt_budget)
                alt_kontext, neu_kontext = await asyncio.gather(
                    verdichte_grosse_quellenmenge(
                        client,
                        provider=provider,
                        api_key=api_key,
                        model=model,
                        frage=q,
                        treffer=gesamt_treffer[:frische_ab],
                        direkt_budget=alt_budget,
                    ),
                    verdichte_grosse_quellenmenge(
                        client,
                        provider=provider,
                        api_key=api_key,
                        model=model,
                        frage=q,
                        treffer=gesamt_treffer[frische_ab:],
                        direkt_budget=neu_budget,
                    ),
                )
            kontext_text = f"Treffer zur Ausgangssuche:\n{alt_kontext}\n\nFrische Treffer zur Nachfrage:\n{neu_kontext}"
        else:
            kontext_text = await verdichte_grosse_quellenmenge(
                client,
                provider=provider,
                api_key=api_key,
                model=model,
                frage=q,
                treffer=gesamt_treffer,
                direkt_budget=DIREKT_KONTEXT_ZEICHEN,
            )

        messages = baue_nachrichten(q, gesamt_treffer, verlauf, frische_ab, kontext_override=kontext_text)

        # 6. Streamen
        usage = StreamUsage()
        zeichen = 0
        yield f"data: {json.dumps({'type': 'start', 'model': model, 'provider': provider.name})}\n\n"

        if getattr(ai_reasoning.vorgabe, "__module__", "") == "services.ai_reasoning":
            denken, stufe = await ai_reasoning.vorgabe(
                client,
                db,
                user=user,
                provider=provider,
                aktiv=aktiv_denken,
                wunsch=wunsch_stufe,
                schluessel=api_key,
            )
        else:
            denken, stufe = await ai_reasoning.vorgabe(
                client,
                db,
                user=user,
                provider=provider,
                aktiv=aktiv_denken,
                wunsch=wunsch_stufe,
            )

        async for chunk in stream_chat_completion(
            client,
            provider=provider,
            api_key=api_key,
            messages=messages,
            usage=usage,
            model=model,
            reasoning=denken,
            reasoning_effort=stufe,
        ):
            if chunk.kind == "reasoning" and chunk.text:
                yield f"data: {json.dumps({'type': 'thought', 'text': chunk.text})}\n\n"
            elif chunk.kind == "content" and chunk.text:
                zeichen += len(chunk.text)
                yield f"data: {json.dumps({'type': 'content', 'text': chunk.text})}\n\n"

        if zeichen == 0:
            logger.warning("Suchzusammenfassung fehlgeschlagen fehler=leere_antwort nutzer=%s", user.id)
            yield f"data: {json.dumps({'type': 'error', 'message': 'AI_PROVIDER_EMPTY_RESPONSE'})}\n\n"
            return

        yield f"data: {json.dumps({'type': 'done', 'model': model})}\n\n"
        logger.info(
            "Suchzusammenfassung fertig modell=%s zeichen=%d nutzer=%s",
            model,
            zeichen,
            user.id,
        )
    except Exception as exc:
        fehler = str(exc) if isinstance(exc, AiProviderRequestError) else type(exc).__name__
        logger.warning("Suchzusammenfassung fehlgeschlagen fehler=%s nutzer=%s", fehler, user.id)
        yield f"data: {json.dumps({'type': 'error', 'message': str(exc) or fehler})}\n\n"
    finally:
        if owned_client:
            await client.aclose()
