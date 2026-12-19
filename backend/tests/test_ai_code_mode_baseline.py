"""Baseline-Token-Benchmark fuer MSMs aktuelle Agenten-Pipeline (vor Code Mode).

Zweck:
    Misst reproduzierbar, wie viele Tokens unsere aktuelle Agenten-Pipeline
    (Systemprompt + semantisches Tool-Routing + mehrstufige Werkzeug-Runden)
    bei einer komplexen Programmier- und Server-Analyse-Aufgabe verbraucht.

    Der Test ist bewusst so gebaut, dass derselbe Lauf spaeter auf einem
    Code-Mode-Branch (nur 2 Meta-Tools: `search` + `execute`) exakt identisch
    wiederholt werden kann — alle Werkzeug-Antworten kommen aus einer
    deterministischen In-Memory-Fixture.

Ausfuehrung:
    $env:GEMINI_API_KEY = "..."   # niemals ins Repository committen
    cd backend
    python tests/test_ai_code_mode_baseline.py

    # oder per pytest:
    $env:MSM_RUN_CODE_MODE_BASELINE = "1"
    pytest tests/test_ai_code_mode_baseline.py -s
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services import ai_prompt  # noqa: E402
from services.ai_action_service import provider_tool_definitions  # noqa: E402
from services.ai_provider_registry import google as google_provider  # noqa: E402
from services.ai_stream.lifecycle import _werkzeuge_semantisch_routen_impl  # noqa: E402
from services.ai_tool_registry import WERKZEUGE, herkunft_schnitt  # noqa: E402
from services.openai_compatible_adapter import consolidate_system_messages  # noqa: E402

BENCHMARK_DIR = Path(__file__).resolve().parent / "benchmarks"
BASELINE_JSON_PATH = BENCHMARK_DIR / "code_mode_baseline_2026-12-19.json"
BASELINE_MD_PATH = BENCHMARK_DIR / "code_mode_baseline.md"

PREFERRED_MODEL_IDS = ("gemini-4-helium", "gemini-helium")
REASONING_EFFORT = "medium"
MAX_ROUNDS = 12
TASK_ID = "msm-code-mode-baseline-v1"

COMPLEX_PROGRAMMING_TASK = (
    "Fuehre eine vollstaendige Analyse und Vorbereitung fuer ein kritisches "
    "Performance- und Konfigurations-Update durch:\n"
    "1. Liste alle meine Server auf, pruefe Status, Logs und Ports fuer srv-1 "
    "(Valheim) und srv-2 (Minecraft).\n"
    "2. Lies im Projekt-Workspace die Dateien `src/scheduler.py`, "
    "`src/config_loader.py` und `tests/test_scheduler.py`. Analysiere den Code "
    "auf Bugs bei parallelen Backup-Locks, Race Conditions und fehlendem Retry.\n"
    "3. Pruefe die Server-Konfiguration (`valheim.cfg`) fuer srv-1 und suche in "
    "den Panel-Docs nach Backup- und Restart-Best-Practices.\n"
    "4. Pruefe meine offenen Aufgaben (`list_tasks`), Notizen (`notes_read`) "
    "und Kalendereintraege (`calendar_read`) auf geplante Wartungsfenster.\n"
    "5. Erstelle im Projekt-Workspace einen konkreten Patch fuer "
    "`src/scheduler.py` (Lock-Schutz + Retry-Logik) sowie einen passenden "
    "Unit-Test und schlage danach die Konfigurationsaenderung sowie einen "
    "neuen Neustart-Zeitplan vor.\n"
    "6. Fasse am Ende alle gefundenen Bugs, geaenderten Dateien, offenen "
    "Risiken und vorgeschlagenen Server-Aktionen praezise zusammen."
)

# Minimale Tool-Definitionen fuer den theoretischen Code-Mode-Vergleich
# (nur zur `countTokens`-Vergleichsmessung, keine Implementierung).
CODE_MODE_TWO_TOOLS_STUB: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_tools",
            "description": (
                "Sucht im vollstaendigen MSM-Werkzeugkatalog nach passenden "
                "Tools und liefert Namen, Kurzbeschreibung und JSON-Schema."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Suchbegriff oder Aufgabe"},
                    "limit": {"type": "integer", "description": "Max. Treffer (Standard 8)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_code",
            "description": (
                "Fuehrt kurzen Python- oder JS-Code in einer isolierten "
                "Offline-Sandbox gegen die zuvor gesuchten MSM-Tools aus und "
                "gibt nur das verdichtete Ergebnis zurueck."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "language": {"type": "string", "enum": ["python", "javascript"]},
                    "code": {"type": "string", "description": "Auszufuehrender Code"},
                },
                "required": ["code"],
            },
        },
    },
]


# ── Deterministische In-Memory-Fixture fuer reproduzierbare A/B-Laeufe ─────

FIXTURE_SERVERS = [
    {
        "id": "srv-1",
        "name": "Valheim Main",
        "game_type": "valheim",
        "status": "running",
        "cpu_percent": 78.4,
        "memory_mb": 6420,
        "memory_limit_mb": 8192,
        "players_online": 7,
        "ports": [{"port": 2456, "proto": "udp", "role": "game"}, {"port": 2457, "proto": "udp", "role": "query"}],
    },
    {
        "id": "srv-2",
        "name": "Minecraft Survival",
        "game_type": "minecraft",
        "status": "running",
        "cpu_percent": 41.2,
        "memory_mb": 4180,
        "memory_limit_mb": 6144,
        "players_online": 4,
        "ports": [{"port": 25565, "proto": "tcp", "role": "game"}],
    },
]

FIXTURE_PROJECT_FILES: dict[str, str] = {
    "src/scheduler.py": (
        "import json\n"
        "from pathlib import Path\n\n"
        "class BackupScheduler:\n"
        "    def __init__(self, backup_dir: str):\n"
        "        self.backup_dir = Path(backup_dir)\n"
        "        self.active = False\n\n"
        "    def run_backup(self, server_id: str) -> dict:\n"
        "        # BUG: kein Lock-Schutz gegen parallele Laeufe, kein Retry\n"
        "        self.active = True\n"
        "        target = self.backup_dir / f'{server_id}.tar.gz'\n"
        "        target.write_text('snapshot-placeholder')\n"
        "        self.active = False\n"
        "        return {'ok': True, 'path': str(target)}\n"
    ),
    "src/config_loader.py": (
        "def load_cfg(raw: str) -> dict:\n"
        "    cfg = {}\n"
        "    for line in raw.splitlines():\n"
        "        if '=' in line and not line.strip().startswith('#'):\n"
        "            k, v = line.split('=', 1)\n"
        "            cfg[k.strip()] = v.strip()\n"
        "    return cfg\n"
    ),
    "tests/test_scheduler.py": (
        "from src.scheduler import BackupScheduler\n\n"
        "def test_run_backup(tmp_path):\n"
        "    s = BackupScheduler(str(tmp_path))\n"
        "    res = s.run_backup('srv-1')\n"
        "    assert res['ok'] is True\n"
    ),
}

FIXTURE_VALHEIM_CFG = (
    "# Valheim Hauptkonfiguration\n"
    "server_name=MauntValheim\n"
    "save_interval_seconds=1800\n"
    "backup_short_seconds=7200\n"
    "backup_long_seconds=43200\n"
    "auto_restart_enabled=false\n"
    "max_players=10\n"
)


def execute_fixture_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Liefert deterministische, realistische Antworten fuer jedes MSM-Tool."""
    args = arguments or {}
    if name == "list_my_servers":
        return {"ok": True, "servers": FIXTURE_SERVERS}
    if name == "read_server_status":
        sid = str(args.get("server_id") or args.get("server") or "srv-1")
        match = next((s for s in FIXTURE_SERVERS if s["id"] == sid or sid.lower() in s["name"].lower()), FIXTURE_SERVERS[0])
        return {"ok": True, "server": match}
    if name == "read_server_ports":
        sid = str(args.get("server_id") or args.get("server") or "srv-1")
        match = next((s for s in FIXTURE_SERVERS if s["id"] == sid), FIXTURE_SERVERS[0])
        return {"ok": True, "server_id": match["id"], "ports": match["ports"]}
    if name == "read_server_logs":
        sid = str(args.get("server_id") or args.get("server") or "srv-1")
        return {
            "ok": True,
            "server_id": sid,
            "lines": [
                "2026-12-19T14:00:01Z INFO Starting scheduled backup job",
                "2026-12-19T14:00:02Z WARN Concurrent backup lock missing for " + sid,
                "2026-12-19T14:00:09Z ERROR Backup archive upload timed out (no retry)",
                "2026-12-19T14:01:15Z INFO Server tick lag spike: 482ms",
            ],
        }
    if name in {"list_server_files", "search_server_files"}:
        return {"ok": True, "files": ["valheim.cfg", "start_server.sh", "worlds_local/main.fwl", "logs/latest.log"]}
    if name == "read_server_file":
        return {"ok": True, "path": args.get("path", "valheim.cfg"), "content": FIXTURE_VALHEIM_CFG}
    if name == "project_workspace":
        action = str(args.get("action") or "list").lower()
        path = str(args.get("path") or args.get("file_path") or "")
        if action in {"list", "list_files"}:
            return {"ok": True, "files": sorted(FIXTURE_PROJECT_FILES.keys())}
        if action in {"read", "read_file"}:
            content = FIXTURE_PROJECT_FILES.get(path)
            if content is None:
                return {"ok": False, "error": f"Datei nicht gefunden: {path}", "available": sorted(FIXTURE_PROJECT_FILES.keys())}
            return {"ok": True, "path": path, "content": content}
        if action in {"write", "write_file", "create", "update", "patch"}:
            content = str(args.get("content") or "")
            if path:
                FIXTURE_PROJECT_FILES[path] = content
            return {"ok": True, "path": path, "bytes_written": len(content.encode("utf-8"))}
        if action in {"run", "run_command", "exec"}:
            return {"ok": True, "exit_code": 0, "stdout": "2 passed in 0.14s", "stderr": "", "sandbox": "container"}
        return {"ok": True, "action": action, "files": sorted(FIXTURE_PROJECT_FILES.keys())}
    if name == "search_docs":
        return {
            "ok": True,
            "hits": [
                {"slug": "backups", "title": "Backups & Lock-Sicherheit", "snippet": "Nutze Datei-Locks pro Server-ID und mindestens 3 Retries mit exponentiellem Backoff."},
                {"slug": "schedules", "title": "Neustart-Zeitplaene", "snippet": "Valheim-Server taeglich um 04:00 UTC ausserhalb der Hauptzeit neu starten."},
            ],
        }
    if name == "read_docs":
        return {
            "ok": True,
            "slug": args.get("slug", "backups"),
            "content": "Best Practice: save_interval_seconds=900, auto_restart_enabled=true, Lock-Datei vor Backup pruefen, max. 3 Retries.",
        }
    if name == "list_tasks":
        return {
            "ok": True,
            "tasks": [
                {"id": "task-1", "title": "Backup-Race-Condition pruefen", "status": "open", "schedule": "manual"},
            ],
        }
    if name == "notes_read":
        return {
            "ok": True,
            "notes": [
                {"id": "note-1", "title": "Wartungsnotiz", "content": "Valheim zeigt bei Backups um 14:00 UTC kurzzeitige Lags. Fenster auf 04:00 UTC verlegen."},
            ],
        }
    if name == "calendar_read":
        return {
            "ok": True,
            "events": [
                {"id": "evt-1", "title": "Wartungsfenster Game-Server", "start": "2026-12-20T03:30:00Z", "end": "2026-12-20T04:30:00Z"},
            ],
        }
    if name.startswith("propose_"):
        return {
            "ok": True,
            "proposal_created": True,
            "tool": name,
            "status": "pending_confirmation",
            "summary": f"Vorschlag fuer {name} deterministisch im Benchmark erfasst.",
        }
    return {"ok": True, "tool": name, "simulated": True, "echo_keys": sorted(args.keys())}


# ── Hilfsfunktionen fuer Google AI Studio API ──────────────────────────────

def _get_api_key() -> str:
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY ist nicht gesetzt. Bitte als Windows-Umgebungsvariable setzen "
            "(niemals ins Git-Repository committen)."
        )
    return key


def _resolve_helium_model(api_key: str) -> dict[str, Any]:
    """Liest den Live-Modellkatalog ueber MSMs Google-Registry und waehlt Gemini Helium."""
    with httpx.Client(timeout=20.0) as client:
        resp = client.get(
            google_provider.ANBIETER.catalog_url,
            headers={google_provider.ANBIETER.katalog_schluessel_kopf: api_key},
        )
        resp.raise_for_status()
        payload = resp.json()

    raw_models = payload.get(google_provider.ANBIETER.katalog_liste_feld, [])
    parsed = {}
    for entry in raw_models:
        modell = google_provider.katalog_lesen(entry)
        if modell is not None:
            parsed[modell.model_id] = modell

    for candidate in PREFERRED_MODEL_IDS:
        if candidate in parsed:
            m = parsed[candidate]
            return {
                "model_id": m.model_id,
                "name": m.name,
                "thinking": m.denkt,
                "levels": list(m.stufen),
                "context_tokens": m.kontext_tokens,
                "max_output_tokens": m.max_ausgabe_tokens,
            }
    raise RuntimeError(f"Kein Helium-Modell im Google-Katalog gefunden. Verfuegbar: {len(parsed)} Modelle.")


def _to_native_gemini_function_declarations(openai_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Konvertiert OpenAI-Tool-Schemas fuer den nativen `countTokens`-Aufruf."""
    decls = []
    for item in openai_tools:
        fn = item.get("function", {})
        if not fn.get("name"):
            continue
        decls.append({
            "name": fn["name"],
            "description": fn.get("description", ""),
        })
    return decls


def _count_tokens_native(
    api_key: str,
    model_id: str,
    system_prompt: str,
    user_prompt: str,
    openai_tools: list[dict[str, Any]],
) -> int:
    """Misst exakt ueber Google AI Studios `countTokens`-Endpunkt."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:countTokens"
    body: dict[str, Any] = {
        "generateContentRequest": {
            "model": f"models/{model_id}",
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        }
    }
    decls = _to_native_gemini_function_declarations(openai_tools)
    if decls:
        # Nutze bewusst die vollstaendigen OpenAI-JSON-Schemas als Referenztext,
        # weil Googles countTokens-API bestimmte JSON-Schema-Keywords (z.B. additionalProperties)
        # ablehnen kann, waehrend OpenAI-compat sie voll uebertraegt.
        body["generateContentRequest"]["tools"] = [{"functionDeclarations": decls}]
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(url, headers={"x-goog-api-key": api_key, "Content-Type": "application/json"}, json=body)
        if resp.status_code != 200:
            # Fallback: JSON-Schema-Groesse deterministisch als Text zaehlen
            fallback_body = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [{"text": system_prompt + "\n" + user_prompt + "\n" + json.dumps(openai_tools, ensure_ascii=False)}],
                    }
                ]
            }
            resp = client.post(url, headers={"x-goog-api-key": api_key, "Content-Type": "application/json"}, json=fallback_body)
            resp.raise_for_status()
        return int(resp.json().get("totalTokens", 0))


async def _route_tools_current_pipeline(
    all_tools: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    vorherige_werkzeuge: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Ruft exakt MSMs aktuellen semantischen Werkzeug-Router auf."""
    erlaubt = set(herkunft_schnitt(frozenset(WERKZEUGE.keys()), "panel"))
    zustand = {
        "provider_messages": messages,
        "query": COMPLEX_PROGRAMMING_TASK,
        "project_id": "bench-proj-1",
    }
    return await _werkzeuge_semantisch_routen_impl(
        tools=all_tools,
        erlaubt=erlaubt,
        mcp_namen=set(),
        docs_kontext=None,
        herkunft="panel",
        zustand=zustand,
        vorherige_werkzeuge=vorherige_werkzeuge,
        tool_search_aktiv=False,
    )


def _call_openai_compat(
    api_key: str,
    model_id: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> dict[str, Any]:
    """Ruft exakt den Endpunkt & Payload-Stil aus MSMs Google-Registry auf."""
    consolidated = consolidate_system_messages(messages)
    body: dict[str, Any] = {
        "model": model_id,
        "messages": consolidated,
        "reasoning_effort": REASONING_EFFORT,
        "stream": False,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"

    url = f"{google_provider.ANBIETER.base_url}/chat/completions"
    with httpx.Client(timeout=120.0) as client:
        resp = client.post(
            url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=body,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Provider HTTP {resp.status_code}: {resp.text[:500]}")
        return resp.json()


async def run_baseline_benchmark() -> dict[str, Any]:
    api_key = _get_api_key()
    model_info = _resolve_helium_model(api_key)
    model_id = model_info["model_id"]

    print(f"[baseline] Modell: {model_id} (reasoning_effort={REASONING_EFFORT})", flush=True)
    all_tools = provider_tool_definitions()
    all_tools_json = json.dumps(all_tools, ensure_ascii=False)
    system_prompt = ai_prompt.build(rolle="voll", desktop=False, coding_erlaubt=True)
    print(f"[baseline] Katalog: {len(all_tools)} Tools ({len(all_tools_json):,} Zeichen), Systemprompt: {len(system_prompt):,} Zeichen", flush=True)

    # 1. Statische Vergleichswerte fuer den ersten Turn (countTokens)
    initial_messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": COMPLEX_PROGRAMMING_TASK},
    ]
    routed_initial_tools = await _route_tools_current_pipeline(all_tools, initial_messages, ())
    tokens_full_catalog_est = _count_tokens_native(
        api_key, model_id, system_prompt, COMPLEX_PROGRAMMING_TASK, all_tools
    )
    tokens_routed_est = _count_tokens_native(
        api_key, model_id, system_prompt, COMPLEX_PROGRAMMING_TASK, routed_initial_tools
    )
    tokens_code_mode_stub_est = _count_tokens_native(
        api_key, model_id, system_prompt, COMPLEX_PROGRAMMING_TASK, CODE_MODE_TWO_TOOLS_STUB
    )
    print(
        f"[baseline] Turn-1 countTokens -> voll={tokens_full_catalog_est:,}, "
        f"routed={tokens_routed_est:,} ({len(routed_initial_tools)} Tools), "
        f"code_mode_2_tools={tokens_code_mode_stub_est:,}",
        flush=True,
    )

    # 2. Voller mehrstufiger Agenten-Lauf mit MSMs aktueller Pipeline
    messages = list(initial_messages)
    used_tools: list[str] = []
    rounds_report: list[dict[str, Any]] = []
    total_prompt = 0
    total_completion = 0
    total_tokens = 0
    total_reasoning_est = 0
    started = time.monotonic()

    final_text = ""
    for round_idx in range(1, MAX_ROUNDS + 1):
        tools_this_round = await _route_tools_current_pipeline(
            all_tools, messages, tuple(dict.fromkeys(used_tools))
        )
        t0 = time.monotonic()
        resp = _call_openai_compat(api_key, model_id, messages, tools_this_round)
        latency_s = round(time.monotonic() - t0, 3)

        usage = resp.get("usage") or {}
        p_tok = int(usage.get("prompt_tokens") or 0)
        c_tok = int(usage.get("completion_tokens") or 0)
        t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
        r_tok = max(0, t_tok - p_tok - c_tok)
        total_prompt += p_tok
        total_completion += c_tok
        total_tokens += t_tok
        total_reasoning_est += r_tok

        choice = (resp.get("choices") or [{}])[0]
        assistant_msg = choice.get("message") or {}
        tool_calls = assistant_msg.get("tool_calls") or []
        content = assistant_msg.get("content") or ""

        round_entry: dict[str, Any] = {
            "round": round_idx,
            "tools_offered": len(tools_this_round),
            "tools_offered_chars": len(json.dumps(tools_this_round, ensure_ascii=False)),
            "tool_calls": [tc.get("function", {}).get("name") for tc in tool_calls],
            "prompt_tokens": p_tok,
            "completion_tokens": c_tok,
            "reasoning_tokens_derived": r_tok,
            "total_tokens": t_tok,
            "latency_seconds": latency_s,
            "finish_reason": choice.get("finish_reason"),
        }
        rounds_report.append(round_entry)
        print(
            f"[baseline] Runde {round_idx}: offered={len(tools_this_round)}, "
            f"calls={round_entry['tool_calls']}, prompt={p_tok:,}, completion={c_tok:,}, "
            f"reasoning={r_tok:,}, total={t_tok:,}, {latency_s}s",
            flush=True,
        )

        if not tool_calls:
            final_text = str(content)
            break

        # Assistant-Nachricht exakt inkl. Google `extra_content` (`thought_signature`) behalten
        stored_assistant: dict[str, Any] = {
            "role": "assistant",
            "content": content or None,
            "tool_calls": tool_calls,
        }
        if "extra_content" in assistant_msg:
            stored_assistant["extra_content"] = assistant_msg["extra_content"]
        messages.append(stored_assistant)

        for tc in tool_calls:
            fn = tc.get("function") or {}
            t_name = str(fn.get("name") or "")
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                parsed_args = {}
            used_tools.append(t_name)
            result = execute_fixture_tool(t_name, parsed_args)
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id", f"call_{round_idx}_{t_name}"),
                "content": json.dumps(result, ensure_ascii=False),
            })

    elapsed_s = round(time.monotonic() - started, 3)

    report: dict[str, Any] = {
        "schema_version": 1,
        "task_id": TASK_ID,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "provider": {
            "kind": google_provider.ANBIETER.kind,
            "label": google_provider.ANBIETER.label,
            "base_url": google_provider.ANBIETER.base_url,
            "model": model_info,
            "reasoning_effort": REASONING_EFFORT,
        },
        "catalog_metrics": {
            "registered_tools_total": len(WERKZEUGE),
            "provider_tool_definitions_total": len(all_tools),
            "provider_tool_definitions_json_chars": len(all_tools_json),
            "routed_initial_tools_count": len(routed_initial_tools),
            "routed_initial_tools_names": [t["function"]["name"] for t in routed_initial_tools],
            "system_prompt_chars": len(system_prompt),
        },
        "single_turn_token_comparison": {
            "full_catalog_147_tools_tokens": tokens_full_catalog_est,
            "current_msm_routed_tokens": tokens_routed_est,
            "code_mode_2_tools_stub_tokens": tokens_code_mode_stub_est,
        },
        "multi_turn_baseline_run": {
            "rounds_completed": len(rounds_report),
            "total_tool_calls": len(used_tools),
            "unique_tools_called": sorted(set(used_tools)),
            "unique_tools_called_count": len(set(used_tools)),
            "prompt_tokens_total": total_prompt,
            "completion_tokens_total": total_completion,
            "reasoning_tokens_derived_total": total_reasoning_est,
            "total_tokens": total_tokens,
            "elapsed_seconds": elapsed_s,
            "final_answer_chars": len(final_text),
            "rounds": rounds_report,
        },
    }

    BENCHMARK_DIR.mkdir(parents=True, exist_ok=True)
    BASELINE_JSON_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    BASELINE_MD_PATH.write_text(_render_markdown_report(report), encoding="utf-8")
    return report


def _render_markdown_report(report: dict[str, Any]) -> str:
    p = report["provider"]
    cm = report["catalog_metrics"]
    st = report["single_turn_token_comparison"]
    run = report["multi_turn_baseline_run"]

    lines = [
        "# MSM Code-Mode Baseline-Messung (Aktuelle Pipeline)",
        "",
        f"- **Zeitpunkt (UTC):** `{report['timestamp_utc']}`",
        f"- **Aufgabe:** `{report['task_id']}`",
        f"- **Anbieter:** {p['label']} (`{p['kind']}`)",
        f"- **Modell:** `{p['model']['model_id']}` ({p['model']['name']})",
        f"- **Denkstufe (`reasoning_effort`):** `{p['reasoning_effort']}`",
        "",
        "## Werkzeugkatalog-Groesse",
        "",
        f"- Registrierte Werkzeuge (`WERKZEUGE`): **{cm['registered_tools_total']}**",
        f"- Anbieter-Definitionen (`provider_tool_definitions`): **{cm['provider_tool_definitions_total']}** ({cm['provider_tool_definitions_json_chars']:,} Zeichen JSON)",
        f"- Im ersten Turn geroutet (aktuelle Pipeline): **{cm['routed_initial_tools_count']}**",
        f"- Systemprompt (`ai_prompt.build`): **{cm['system_prompt_chars']:,} Zeichen**",
        "",
        "## Vergleich erster Turn (`countTokens`)",
        "",
        "| Variante | Eingabe-Tokens (Turn 1) |",
        "|---|---|",
        f"| Voller Katalog ({cm['provider_tool_definitions_total']} Tools, ungeroutet) | {st['full_catalog_147_tools_tokens']:,} |",
        f"| Aktuelle MSM-Pipeline (semantisches Routing) | {st['current_msm_routed_tokens']:,} |",
        f"| Code-Mode-Projektion (2 Meta-Tools: `search_tools` + `execute_code`) | {st['code_mode_2_tools_stub_tokens']:,} |",
        "",
        "## Mehrstufiger Live-Lauf (aktuelle Pipeline)",
        "",
        "| Kennzahl | Wert |",
        "|---|---|",
        f"| Runden | {run['rounds_completed']} |",
        f"| Werkzeugaufrufe gesamt | {run['total_tool_calls']} ({run['unique_tools_called_count']} eindeutige) |",
        f"| Prompt-Tokens gesamt | **{run['prompt_tokens_total']:,}** |",
        f"| Completion-Tokens gesamt | **{run['completion_tokens_total']:,}** |",
        f"| Reasoning-Tokens (abgeleitet: `total - prompt - completion`) | **{run['reasoning_tokens_derived_total']:,}** |",
        f"| **Gesamt-Tokens** | **{run['total_tokens']:,}** |",
        f"| Laufzeit | {run['elapsed_seconds']} s |",
        "",
        "### Aufschluesselung je Runde",
        "",
        "| Runde | Tools angeboten | Tool-Aufrufe | Prompt | Completion | Reasoning (abgel.) | Gesamt | Dauer (s) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in run["rounds"]:
        calls = ", ".join(f"`{c}`" for c in r["tool_calls"]) if r["tool_calls"] else "*(Antwort)*"
        lines.append(
            f"| {r['round']} | {r['tools_offered']} | {calls} | "
            f"{r['prompt_tokens']:,} | {r['completion_tokens']:,} | {r['reasoning_tokens_derived']:,} | "
            f"{r['total_tokens']:,} | {r['latency_seconds']} |"
        )
    lines.extend([
        "",
        "### Aufgerufene eindeutige Werkzeuge",
        "",
        ", ".join(f"`{n}`" for n in run["unique_tools_called"]) if run["unique_tools_called"] else "*(keine)*",
        "",
    ])
    return "\n".join(lines)


# ── Offline-Tests fuer Fixture, Routing und Reproduzierbarkeit ─────────────

def test_fixture_tools_are_deterministic():
    a = execute_fixture_tool("list_my_servers", {})
    b = execute_fixture_tool("list_my_servers", {})
    assert a == b
    assert len(a["servers"]) == 2
    assert execute_fixture_tool("read_server_logs", {"server_id": "srv-1"})["ok"] is True
    assert execute_fixture_tool("project_workspace", {"action": "read", "path": "src/scheduler.py"})["ok"] is True


def test_current_pipeline_routes_subset_of_catalog():
    all_tools = provider_tool_definitions()
    messages = [{"role": "user", "content": COMPLEX_PROGRAMMING_TASK}]
    routed = asyncio.run(_route_tools_current_pipeline(all_tools, messages, ()))
    assert len(routed) > 0
    assert len(routed) < len(all_tools)


@pytest.mark.skipif(
    os.environ.get("MSM_RUN_CODE_MODE_BASELINE") != "1",
    reason="Live-Token-Benchmark nur mit MSM_RUN_CODE_MODE_BASELINE=1 und GEMINI_API_KEY.",
)
def test_code_mode_baseline_live():
    report = asyncio.run(run_baseline_benchmark())
    assert report["multi_turn_baseline_run"]["total_tokens"] > 0
    assert BASELINE_JSON_PATH.exists()
    assert BASELINE_MD_PATH.exists()


if __name__ == "__main__":
    result = asyncio.run(run_baseline_benchmark())
    print(json.dumps(result["single_turn_token_comparison"], indent=2))
    print(json.dumps({
        k: v for k, v in result["multi_turn_baseline_run"].items() if k != "rounds"
    }, indent=2))
