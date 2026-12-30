# -*- coding: utf-8 -*-
"""Universelle Aufgabenliste (To-Do-Plan) fuer KI-Laeufe.

Ein einzelnes, zustandsersetzendes Werkzeug ``update_plan`` nach dem Muster von
Claude Code (``TodoWrite``), Codex (``update_plan``) und Antigravity
(``update_steps``). Es ersetzt bei jedem Aufruf die gesamte Liste atomar —
kein ID-Tracking, keine Diff-Fehler, dadurch auch fuer kleinere lokale und
30B-Open-Source-Modelle zuverlaessig nutzbar.
"""

from __future__ import annotations

import itertools
import json
import re
from typing import Any

from services.ai_tool_spec import werkzeug

PLAN_STATUS_WERTE = ("pending", "in_progress", "done", "skipped", "failed")
MAX_PLAN_SCHRITTE = 12
MAX_TITEL_ZEICHEN = 120
_MAX_ROH_TITEL_ZEICHEN = 4096
_MAX_PRAEFIX_DURCHLAEUFE = 8

_STATUS_ALIASE: dict[str, str] = {
    "pending": "pending",
    "todo": "pending",
    "open": "pending",
    "queued": "pending",
    "waiting": "pending",
    "offen": "pending",
    "wartend": "pending",
    "ausstehend": "pending",
    "in_progress": "in_progress",
    "in-progress": "in_progress",
    "in progress": "in_progress",
    "inprogress": "in_progress",
    "running": "in_progress",
    "active": "in_progress",
    "working": "in_progress",
    "doing": "in_progress",
    "current": "in_progress",
    "aktiv": "in_progress",
    "laeuft": "in_progress",
    "läuft": "in_progress",
    "done": "done",
    "completed": "done",
    "complete": "done",
    "finished": "done",
    "erledigt": "done",
    "fertig": "done",
    "success": "done",
    "ok": "done",
    "skipped": "skipped",
    "skip": "skipped",
    "cancelled": "skipped",
    "canceled": "skipped",
    "uebersprungen": "skipped",
    "übersprungen": "skipped",
    "abgebrochen": "skipped",
    "failed": "failed",
    "fail": "failed",
    "error": "failed",
    "fehlgeschlagen": "failed",
    "fehler": "failed",
}

_NUMMER_PRAEFIX_RE = re.compile(
    r"^\s*(?:(?:schritt|step|task|aufgabe|punkt)\s*\d+\s*[:.\-–—)]\s*"
    r"|\d+\s*[.):\-–—]\s*"
    r"|[-*•]\s+)",
    re.IGNORECASE,
)

_TITEL_SCHLUESSEL = ("title", "text", "step", "content", "label", "description")


def _status_normalisieren(roh: Any) -> str:
    if not isinstance(roh, str):
        return "pending"
    schluessel = " ".join(roh.strip().lower().split())
    return _STATUS_ALIASE.get(schluessel, "pending")


def _status_aus_eintrag(eintrag: dict[str, Any]) -> str:
    roh_status = eintrag.get("status")
    if roh_status is None:
        roh_status = eintrag.get("state")
    if isinstance(roh_status, str) and roh_status.strip():
        return _status_normalisieren(roh_status)
    # Kleinmodell-Ergonomie: {"title": "...", "completed": true} / {"done": true}
    if eintrag.get("done") is True or eintrag.get("completed") is True:
        return "done"
    if eintrag.get("failed") is True:
        return "failed"
    if eintrag.get("skipped") is True:
        return "skipped"
    if eintrag.get("in_progress") is True or eintrag.get("active") is True:
        return "in_progress"
    return "pending"


def _titel_bereinigen(roh: Any) -> str:
    if not isinstance(roh, str):
        return ""
    # Hart vor split()/re.sub() deckeln, um O(n^2)-Last bei bösartigen Inputs zu verhindern.
    text = " ".join(roh[:_MAX_ROH_TITEL_ZEICHEN].split())
    for _ in range(_MAX_PRAEFIX_DURCHLAEUFE):
        neu = _NUMMER_PRAEFIX_RE.sub("", text).strip()
        if neu == text:
            break
        text = neu
    if len(text) > MAX_TITEL_ZEICHEN:
        text = text[: MAX_TITEL_ZEICHEN - 1].rstrip() + "…"
    return text


def normalisiere_plan_schritte(raw_steps: Any) -> list[dict[str, str]]:
    """Bereinigt eine Modell-Aufgabenliste fehlertolerant.

    Akzeptiert auch typische Abweichungen kleiner Modelle: Alias-Statuswerte
    (z. B. ``completed``, ``running``, ``erledigt``), boolesche Flags
    (``completed: true``, ``done: true``), versehentliche Nummerierungen
    (``Schritt 1: ...``, ``1. ...``), alternative Titelfelder
    (``content``, ``text``, ``step``) oder reine Zeichenketten.
    """
    if not isinstance(raw_steps, list):
        return []
    ergebnis: list[dict[str, str]] = []
    # Obergrenze gegen riesige Arrays aus leeren/ungueltigen Eintraegen.
    for eintrag in itertools.islice(raw_steps, MAX_PLAN_SCHRITTE * 4):
        if len(ergebnis) >= MAX_PLAN_SCHRITTE:
            break
        if isinstance(eintrag, str):
            titel = _titel_bereinigen(eintrag)
            status = "pending"
        elif isinstance(eintrag, dict):
            roh_titel = next(
                (
                    eintrag.get(k)
                    for k in _TITEL_SCHLUESSEL
                    if isinstance(eintrag.get(k), str) and eintrag.get(k).strip()
                ),
                "",
            )
            titel = _titel_bereinigen(roh_titel)
            status = _status_aus_eintrag(eintrag)
        else:
            continue
        if not titel:
            continue
        ergebnis.append({"title": titel, "status": status})
    return ergebnis


def parse_update_plan_steps(arguments: Any) -> tuple[list[dict[str, str]] | None, str | None]:
    """Trennt gueltiges Leeren (``steps: []``) von kaputter Eingabe.

    Gibt ``(schritte, None)`` bei Erfolg oder ``(None, fehlermeldung)`` zurueck,
    damit fehlerhafte Modell-Aufrufe (z. B. ``{"steps": null}`` oder ``{}``) den
    bestehenden Plan nicht still ueberschreiben.
    """
    if not isinstance(arguments, dict) or "steps" not in arguments or arguments["steps"] is None:
        return None, "Argument 'steps' fehlt oder ist kein Array."
    roh = arguments["steps"]
    if isinstance(roh, str):
        try:
            geparst = json.loads(roh)
        except (ValueError, json.JSONDecodeError):
            return None, "Argument 'steps' muss ein Array aus {title, status}-Objekten sein."
        if not isinstance(geparst, list):
            return None, "Argument 'steps' muss ein Array aus {title, status}-Objekten sein."
        roh = geparst
    if not isinstance(roh, list):
        return None, "Argument 'steps' muss ein Array aus {title, status}-Objekten sein."
    if len(roh) == 0:
        return [], None
    schritte = normalisiere_plan_schritte(roh)
    if not schritte:
        return None, "Keine gueltigen Schritte in 'steps' gefunden. Erwartet wird [{title, status}]."
    return schritte, None


def plan_zusammenfassung(schritte: list[dict[str, str]]) -> dict[str, Any]:
    """Kompaktes Zustands-Feedback fuer Modell und Streaming-Transport."""
    zaehler = {status: 0 for status in PLAN_STATUS_WERTE}
    for schritt in schritte:
        status = schritt.get("status", "pending")
        if status in zaehler:
            zaehler[status] += 1
    return {
        "ok": True,
        "total": len(schritte),
        **zaehler,
        "steps": schritte,
    }


def plan_modell_antwort(schritte: list[dict[str, str]]) -> dict[str, Any]:
    """Schlanke Rueckmeldung ans Modell ohne redundante Schritt-Kopie."""
    zusammenfassung = plan_zusammenfassung(schritte)
    zusammenfassung.pop("steps", None)
    return zusammenfassung


def handle_update_plan(db: Any, user: Any, arguments: dict[str, Any], **_: Any) -> dict[str, Any]:
    """Aktualisiert die sichtbare Aufgabenliste des laufenden Auftrags."""
    schritte, fehler = parse_update_plan_steps(arguments)
    if fehler is not None or schritte is None:
        return {"ok": False, "error": fehler or "Ungueltiges Argument 'steps'."}
    return plan_zusammenfassung(schritte)


_UPDATE_PLAN_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "update_plan",
        "description": (
            "Erstellt oder aktualisiert die sichtbare Aufgabenliste des aktuellen Auftrags "
            "(ersetzt immer die gesamte Liste). Pflicht bei mehrschrittigen Aufgaben ab 3 Schritten "
            "— egal ob Coding, Server, Dokumente, Recherche, Planung oder Sprache. "
            "Bei einfachen Fragen (1-2 Schritte) weglassen. "
            "Direkt zu Beginn anlegen, aktuellen Schritt auf in_progress setzen und nach jedem "
            "erledigten Schritt auf done aktualisieren."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "maxItems": MAX_PLAN_SCHRITTE,
                    "description": "Die komplette aktuelle Aufgabenliste in Ausfuehrungsreihenfolge.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {
                                "type": "string",
                                "description": "Kurzer, klarer Schritt (2-6 Woerter), ohne Nummerierung wie 'Schritt 1:' oder '1.'.",
                            },
                            "status": {
                                "type": "string",
                                "enum": list(PLAN_STATUS_WERTE),
                                "description": "pending, in_progress, done, skipped oder failed.",
                            },
                        },
                        "required": ["title", "status"],
                    },
                },
            },
            "required": ["steps"],
        },
    },
}

DEFINITIONEN = [_UPDATE_PLAN_SCHEMA]

werkzeug(
    _UPDATE_PLAN_SCHEMA,
    art="global_read",
    gruppe="plan",
    global_handler=handle_update_plan,
    hinweis=(
        "Strukturiert mehrschrittige Auftraege (ab 3 Schritten) als sichtbare Aufgabenliste. "
        "Immer die gesamte Liste uebergeben, Titel ohne Nummerierung, Schritte live auf "
        "in_progress und done setzen."
    ),
)
