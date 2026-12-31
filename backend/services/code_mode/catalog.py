"""Einheitlicher, RBAC-gepruefter Werkzeugkatalog fuer den Code Mode.

Fuehrt eingebaute Werkzeuge (`angebotene_werkzeuge` / `provider_tool_definitions`)
und MCP-Werkzeuge (`mcp.ausfuehrung.katalog`) in **einem** Such- und
Signaturkatalog zusammen — ohne kuenstliche Obergrenze auf 8 MCP-Tools oder
5 Router-Treffer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from models import User
from services.ai_tool_registry import (
    ALWAYS_CONFIRM_TOOLS,
    ASK_TOOLS,
    DESKTOP_TOOLS,
    DOCUMENTS_TOOLS,
    DOCUMENTS_WRITE_TOOLS,
    GEHIRN_TOOLS,
    GUARDIAN_HEILUNG_TOOLS,
    NUR_WORKER,
    WERKZEUGE,
    WORKER_STEUERUNG,
    WRITE_TOOLS,
    VOICE_CONTROL_TOOLS,
    aufgaben_tools,
    docs_kontext_schnitt,
    herkunft_schnitt,
    worker_ausschluss,
)
from services.tool_selection_port import desktop_erlaubt


@dataclass(frozen=True)
class CatalogEntry:
    name: str
    namespace: str
    mode: str  # "read" | "write" | "always_confirm" | "interactive" | "desktop_job"
    description: str
    parameters: dict[str, Any]
    schema: dict[str, Any]
    is_mcp: bool = False
    is_stdio_mcp: bool = False


DEFAULT_SEARCH_LIMIT = 15
_MAX_ENUM_VALUES = 30
_MAX_PARAM_DESC_CHARS = 180
_MAX_TOOL_DESC_CHARS = 280


def _namespace_for_tool(name: str, *, is_mcp: bool = False) -> str:
    if is_mcp:
        parts = name.split("_", 2)
        if len(parts) >= 2 and parts[1].isdigit():
            return f"mcp.{parts[1]}"
        return "mcp"
    spec = WERKZEUGE.get(name)
    if spec is not None and spec.gruppe:
        return spec.gruppe
    if name.startswith(("propose_server_", "read_server_", "list_server_", "search_server_")):
        return "server"
    if "cloudflare" in name:
        return "cloudflare"
    if (
        "curseforge" in name
        or "workshop" in name
        or "steam_collection" in name
        or name.startswith(("read_mod_", "read_server_mods", "propose_mod_", "propose_modpack_"))
    ):
        return "mods"
    if "blueprint" in name:
        return "blueprints"
    if "database" in name or name.startswith("db_"):
        return "database"
    if "hoster" in name:
        return "hoster"
    if "guardian" in name:
        return "guardian"
    return "panel"


def _mode_for_tool(
    name: str,
    *,
    is_mcp: bool,
    mcp_write_names: frozenset[str],
    stdio_mcp_names: frozenset[str],
) -> str:
    if name in ASK_TOOLS or name == "wait_until":
        return "interactive"
    if name in DESKTOP_TOOLS or name in stdio_mcp_names:
        return "desktop_job"
    if is_mcp:
        return "always_confirm" if name in mcp_write_names else "read"
    if name in ALWAYS_CONFIRM_TOOLS:
        return "always_confirm"
    if name in WRITE_TOOLS:
        return "write"
    return "read"


def _compact_parameters(parameters: dict[str, Any] | None) -> dict[str, Any]:
    """Kuerzt ein JSON-Schema auf das, was das Modell fuer korrekte Aufrufe braucht."""
    if not isinstance(parameters, dict):
        return {"type": "object", "properties": {}}
    props = parameters.get("properties")
    compact_props: dict[str, Any] = {}
    if isinstance(props, dict):
        for key, spec in props.items():
            if not isinstance(spec, dict):
                continue
            item: dict[str, Any] = {}
            if "type" in spec:
                item["type"] = spec["type"]
            if "enum" in spec and isinstance(spec["enum"], list):
                vals = spec["enum"]
                if len(vals) > _MAX_ENUM_VALUES:
                    item["enum"] = vals[:_MAX_ENUM_VALUES]
                    item["enum_truncated"] = len(vals) - _MAX_ENUM_VALUES
                else:
                    item["enum"] = vals
            if "items" in spec and isinstance(spec["items"], dict):
                item["items"] = {k: v for k, v in spec["items"].items() if k in {"type", "enum"}}
            if "description" in spec and isinstance(spec["description"], str):
                item["description"] = spec["description"][:_MAX_PARAM_DESC_CHARS]
            compact_props[str(key)] = item
    out: dict[str, Any] = {"type": "object", "properties": compact_props}
    required = parameters.get("required")
    if isinstance(required, list) and required:
        out["required"] = [str(r) for r in required]
    return out


def build_allowed_catalog(
    db: Session,
    user: User,
    *,
    angebotene_werkzeuge: frozenset[str] | set[str],
    mcp_schemas: list[dict[str, Any]] | None = None,
    mcp_write_names: frozenset[str] = frozenset(),
    stdio_mcp_names: frozenset[str] = frozenset(),
    rolle: str = "voll",
    herkunft: str = "panel",
    guardian: Any | None = None,
    aufgabe: Any | None = None,
    docs_kontext: dict[str, Any] | None = None,
    hat_anhaenge: bool = False,
    computer_use_aktiv: bool | None = None,
    desktop_intent: bool | None = None,
    query: str = "",
) -> list[CatalogEntry]:
    """Erzeugt die vollstaendige erlaubte Werkzeugliste (Built-in + MCP) ohne Discovery-Cap."""
    from services.ai_action_service import provider_tool_definitions

    mcp_list = list(mcp_schemas or [])
    mcp_by_name: dict[str, dict[str, Any]] = {}
    for item in mcp_list:
        fn = item.get("function") if isinstance(item, dict) else None
        if isinstance(fn, dict) and isinstance(fn.get("name"), str):
            mcp_by_name[str(fn["name"])] = item

    erlaubt: frozenset[str] = (frozenset(angebotene_werkzeuge) - VOICE_CONTROL_TOOLS) | frozenset(mcp_by_name.keys())
    if isinstance(docs_kontext, dict) and docs_kontext.get("document_uid"):
        erlaubt = erlaubt & docs_kontext_schnitt(bool(docs_kontext.get("team_mitglied")))
    else:
        if rolle == "gehirn":
            erlaubt = (erlaubt & GEHIRN_TOOLS) - DOCUMENTS_WRITE_TOOLS
        elif rolle == "worker":
            erlaubt = erlaubt - worker_ausschluss()
        else:
            erlaubt = erlaubt - (WORKER_STEUERUNG | NUR_WORKER)
        erlaubt = erlaubt - DOCUMENTS_TOOLS

    erlaubt = herkunft_schnitt(erlaubt, herkunft)
    if guardian is not None:
        erlaubt = erlaubt & GUARDIAN_HEILUNG_TOOLS
    elif aufgabe is not None:
        erlaubt = erlaubt & aufgaben_tools(aufgabe.kind)

    if not desktop_erlaubt(
        query=query,
        hat_anhaenge=hat_anhaenge,
        computer_use_aktiv=computer_use_aktiv,
        desktop_intent=desktop_intent,
    ):
        erlaubt = erlaubt - DESKTOP_TOOLS - stdio_mcp_names

    # Meta-Tools selbst niemals rekursiv im Katalog anbieten.
    # `execute_server_action` ist der Voice-Dispatcher und gehoert nicht in den Code Mode.
    from services.code_mode.tools import CODE_MODE_TOOL_NAMES

    erlaubt = erlaubt - CODE_MODE_TOOL_NAMES - {"find_tools", "execute_server_action"}

    builtin_by_name: dict[str, dict[str, Any]] = {}
    for item in provider_tool_definitions():
        fn = item.get("function") if isinstance(item, dict) else None
        if isinstance(fn, dict) and isinstance(fn.get("name"), str):
            builtin_by_name[str(fn["name"])] = item

    entries: list[CatalogEntry] = []
    for name in sorted(erlaubt):
        is_mcp = name in mcp_by_name
        schema = mcp_by_name[name] if is_mcp else builtin_by_name.get(name)
        if schema is None:
            continue
        fn = schema.get("function") or {}
        desc = str(fn.get("description") or "").strip()
        params = fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {"type": "object", "properties": {}}
        entries.append(
            CatalogEntry(
                name=name,
                namespace=_namespace_for_tool(name, is_mcp=is_mcp),
                mode=_mode_for_tool(
                    name,
                    is_mcp=is_mcp,
                    mcp_write_names=mcp_write_names,
                    stdio_mcp_names=stdio_mcp_names,
                ),
                description=desc,
                parameters=_compact_parameters(params),
                schema=schema,
                is_mcp=is_mcp,
                is_stdio_mcp=(name in stdio_mcp_names),
            )
        )
    return entries


_NAMESPACE_HINTS: dict[str, str] = {
    "docs": "Panel-Doku/Anleitungen",
    "dokumente": "eigene/Team-Dokumente",
}


def namespace_overview(entries: list[CatalogEntry]) -> str:
    """Kurze, stabile Uebersicht der verfuegbaren Namensraeume fuer den Systemprompt."""
    if not entries:
        return "Verfuegbare Werkzeug-Bereiche: keine."
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry.namespace] = counts.get(entry.namespace, 0) + 1
    parts = [
        f"{ns} ({count}, {_NAMESPACE_HINTS[ns]})" if ns in _NAMESPACE_HINTS else f"{ns} ({count})"
        for ns, count in sorted(counts.items())
    ]
    return (
        f"Verfuegbare Werkzeug-Bereiche ({len(entries)} Werkzeuge gesamt, alle ueber `search` auffindbar): "
        + ", ".join(parts)
        + "."
    )


def search_catalog(
    entries: list[CatalogEntry],
    query: str,
    *,
    limit: int | None = None,
    offset: int = 0,
    namespace: str | None = None,
) -> dict[str, Any]:
    """Sucht semantisch + exakt im vollstaendigen erlaubten Katalog."""
    from services.semantic_tool_router_adapter import SemanticToolRouterAdapter

    pool = entries
    ns_filter = (namespace or "").strip().lower()
    if ns_filter:
        pool = [e for e in pool if e.namespace.lower() == ns_filter or e.namespace.lower().startswith(ns_filter + ".")]

    q = (query or "").strip()
    safe_offset = max(0, int(offset or 0))
    if not pool:
        return {"ok": True, "query": q, "total": 0, "offset": safe_offset, "tools": []}

    if not q or q == "*":
        ordered = pool
    else:
        q_low = q.lower()
        exact = [
            e for e in pool
            if q_low in e.name.lower() or q_low in e.namespace.lower()
        ]
        exact_names = {e.name for e in exact}
        schemas_map = {e.name: e.schema for e in pool}
        erlaubt_fs = frozenset(schemas_map.keys())
        semantic_names: list[str] = []
        try:
            router = SemanticToolRouterAdapter(tool_schemas=schemas_map)
            router.warm(erlaubt_fs)
            semantic_names = router.select(q, erlaubt_fs, top_k=len(pool))
        except Exception:
            semantic_names = []
        by_name = {e.name: e for e in pool}
        ordered = list(exact)
        for name in semantic_names:
            if name not in exact_names and name in by_name:
                ordered.append(by_name[name])
                exact_names.add(name)
        for entry in pool:
            if entry.name not in exact_names:
                desc_low = entry.description.lower()
                if any(tok in desc_low for tok in q_low.split() if len(tok) >= 3):
                    ordered.append(entry)
                    exact_names.add(entry.name)

    total = len(ordered)
    if limit is not None and int(limit) > 0:
        sliced = ordered[safe_offset : safe_offset + int(limit)]
    else:
        # Ohne explizites Limit standardmaessig bis zu `DEFAULT_SEARCH_LIMIT` kompakte Signaturen,
        # mit `total` und `offset` zur vollstaendigen Durchsuchung.
        sliced = ordered[safe_offset : safe_offset + DEFAULT_SEARCH_LIMIT]

    return {
        "ok": True,
        "query": q,
        "total": total,
        "offset": safe_offset,
        "tools": [
            {
                "name": e.name,
                "namespace": e.namespace,
                "mode": e.mode,
                "description": e.description[:_MAX_TOOL_DESC_CHARS],
                "parameters": e.parameters,
            }
            for e in sliced
        ],
    }
