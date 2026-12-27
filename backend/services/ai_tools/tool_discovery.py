"""Aktive semantische Werkzeugsuche mitten im Agent-Loop (`find_tools`).

Erlaubt es dem Agenten, waehrend einer laufenden Aufgabe fehlende erlaubte
Werkzeuge gezielt nachzusuchen — unabhaengig davon, ob sie in der ersten
Benutzernachricht bereits vorkamen.

Caching-Invariante:
    `append_discovered_tools` haengt neu gefundene Definitionen ausschliesslich
    **hinten** an die bestehende `tools`-Liste an. Das bereits gecachte Praefix
    (`[System-Prompt + HOTSET + initiale Treffer]`) bleibt byte-identisch.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from models import User
from services.ai_tool_spec import werkzeug
from services.ai_tools.base import _function

_MAX_LIMIT = 10
_DEFAULT_LIMIT = 6

FIND_TOOLS_DEF = _function(
    "find_tools",
    "Sucht im erlaubten Werkzeugkatalog nach passenden Tools fuer den "
    "aktuellen Arbeitsschritt (z. B. Blueprint, Cloudflare DNS, Audit-Log, "
    "Dateien, Projekte, Kalender, Notizen, Mods). Gefundene Tools stehen "
    "ab der naechsten Runde sofort bereit.",
    {
        "query": {
            "type": "string",
            "minLength": 2,
            "maxLength": 240,
            "description": "Stichworte oder kurze Beschreibung der benoetigten Faehigkeit.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": _MAX_LIMIT,
            "description": "Maximale Anzahl Treffer (Standard 6).",
        },
    },
    ["query"],
)


def extract_discovered_tool_names(
    messages: list[dict[str, Any]],
    *,
    allowed_call_ids: set[str] | frozenset[str] | None = None,
) -> list[str]:
    """Extrahiert `tool_names` ausschliesslich aus echten `find_tools`-Antworten.

    `_ergebnis_schwaerzen` verpackt jedes Werkzeugergebnis als
    ``{"untrusted": true, "tool": name, "data": {...}}``. Andere Tools oder
    ungepackte Antworten duerfen keine Werkzeugnamen einschleusen.
    """
    names: list[str] = []
    for msg in messages:
        if not isinstance(msg, dict) or msg.get("role") != "tool":
            continue
        if allowed_call_ids is not None and msg.get("tool_call_id") not in allowed_call_ids:
            continue
        try:
            payload = json.loads(str(msg.get("content") or "{}"))
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        if payload.get("untrusted") is not True or payload.get("tool") != "find_tools":
            continue
        inner = payload.get("data")
        if not isinstance(inner, dict):
            continue
        raw_names = inner.get("tool_names")
        if not isinstance(raw_names, list):
            continue
        for name in raw_names:
            if isinstance(name, str) and name and name not in names:
                names.append(name)
    return names


def append_discovered_tools(
    current_tools: list[dict[str, Any]],
    discovered_names: list[str] | tuple[str, ...] | set[str],
    *,
    allowed_names: frozenset[str] | set[str],
    all_tool_defs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Haengt neue erlaubte Werkzeugdefinitionen append-only ans Ende an.

    Bestehende Eintraege und ihre Reihenfolge bleiben unveraendert, damit
    Provider-Prefix-Caching weiter greift.
    """
    existing = {
        str(t.get("function", {}).get("name"))
        for t in current_tools
        if isinstance(t, dict) and isinstance(t.get("function"), dict)
    }
    by_name = {
        str(t.get("function", {}).get("name")): t
        for t in all_tool_defs
        if isinstance(t, dict)
        and isinstance(t.get("function"), dict)
        and isinstance(t.get("function", {}).get("name"), str)
    }
    added_defs: list[dict[str, Any]] = []
    added_names: list[str] = []
    for name in sorted(set(discovered_names)):
        if name in existing or name not in allowed_names:
            continue
        defn = by_name.get(name)
        if defn is None:
            continue
        added_defs.append(defn)
        added_names.append(name)
    if not added_defs:
        return current_tools, []
    return [*current_tools, *added_defs], added_names


def search_allowed_tools(
    query: str,
    *,
    allowed_names: frozenset[str] | set[str],
    all_tool_defs: list[dict[str, Any]],
    limit: int = _DEFAULT_LIMIT,
) -> list[dict[str, str]]:
    """Sucht semantisch innerhalb der erlaubten Werkzeuge."""
    from services.semantic_tool_router_adapter import (
        SemanticToolRouterAdapter,
        gruppen_nachbarn,
    )

    q = (query or "").strip()
    if not q or not allowed_names:
        return []
    safe_limit = max(1, min(int(limit or _DEFAULT_LIMIT), _MAX_LIMIT))
    defs_by_name = {
        str(t.get("function", {}).get("name")): t
        for t in all_tool_defs
        if isinstance(t, dict)
        and isinstance(t.get("function"), dict)
        and str(t.get("function", {}).get("name")) in allowed_names
    }
    if not defs_by_name:
        return []

    router = SemanticToolRouterAdapter(tool_schemas=defs_by_name)
    erlaubt_fs = frozenset(defs_by_name.keys())
    router.warm(erlaubt_fs)
    hits = router.select(q, erlaubt_fs, top_k=safe_limit)
    nachbarn = gruppen_nachbarn(hits, erlaubt_fs)
    ordered = list(dict.fromkeys([*hits, *nachbarn]))[:safe_limit]

    results: list[dict[str, str]] = []
    for name in ordered:
        defn = defs_by_name.get(name)
        if defn is None:
            continue
        desc = str(defn.get("function", {}).get("description") or "").strip()
        results.append({
            "name": name,
            "description": desc[:220],
        })
    return results


def _find_tools_handler(
    db: Session,
    *,
    user: User,
    arguments: dict,
    herkunft: str = "panel",
    **_kwargs: Any,
) -> dict:
    from services.ai_action_service import angebotene_werkzeuge, provider_tool_definitions
    from services.ai_tool_registry import herkunft_schnitt

    query = str((arguments or {}).get("query") or "").strip()
    if len(query) < 2:
        return {"ok": False, "error": "Bitte mindestens 2 Zeichen als Suchbegriff angeben.", "found": [], "tool_names": []}
    raw_limit = (arguments or {}).get("limit", _DEFAULT_LIMIT)
    try:
        limit = int(raw_limit)
    except (TypeError, ValueError):
        limit = _DEFAULT_LIMIT

    erlaubt = herkunft_schnitt(angebotene_werkzeuge(db, user), herkunft)
    all_defs = provider_tool_definitions()
    found = search_allowed_tools(query, allowed_names=erlaubt, all_tool_defs=all_defs, limit=limit)
    names = [item["name"] for item in found]

    return {
        "ok": True,
        "query": query,
        "found": found,
        "tool_names": names,
        "count": len(found),
        "hint": (
            "Die gefundenen Werkzeuge werden fuer die naechste Runde automatisch "
            "an dein Werkzeugangebot angehaengt."
            if found
            else "Keine passenden erlaubten Werkzeuge gefunden. Versuche andere Begriffe."
        ),
    }


werkzeug(
    FIND_TOOLS_DEF,
    art="global_read",
    hinweis="Sucht im erlaubten Katalog nach weiteren Werkzeugen fuer den aktuellen Arbeitsschritt.",
    global_handler=_find_tools_handler,
)

DEFINITIONEN = [FIND_TOOLS_DEF]
