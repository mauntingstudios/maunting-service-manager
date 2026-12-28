#!/usr/bin/env python3
"""Schwerer Langlauf-Vergleich (bis 50 Runden): Multi-Topic, Worker & Singra-Coding.

Misst Legacy-Modus vs. Code Mode (`search` + `execute`) anhand echter,
zustandsbehafteter In-Memory-Systeme (Server-Lifecycle mit Install-Polling,
Config-Mutationen, Mod-Installation, Kalender, Notizen, Worker-Delegation und
vollstaendige Singra-Projekt-Workspaces fuer Webseite & Minigame).

Liest `OPENROUTER_API_KEY` ausschliesslich aus der Umgebung.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("MSM_SECRET_KEY", "eval-only-placeholder-key-not-for-production-012345")
os.environ.setdefault("MSM_PANEL_URL", "https://eval.invalid")
os.environ.setdefault("MSM_DATABASE_URL", "postgresql://unused:unused@127.0.0.1:1/unused")

from models import AiProvider  # noqa: E402
from services import ai_prompt  # noqa: E402
from services.ai_action_service import provider_tool_definitions  # noqa: E402
from services.ai_stream.lifecycle import _werkzeuge_semantisch_routen_impl  # noqa: E402
from services.ai_stream.read_tools import _ergebnis_schwaerzen, werkzeugergebnis_umschlag  # noqa: E402
from services.ai_tool_registry import ALWAYS_CONFIRM_TOOLS, WERKZEUGE, WRITE_TOOLS  # noqa: E402
from services.code_mode import (  # noqa: E402
    CODE_MODE_TOOL_DEFS,
    CatalogEntry,
    namespace_overview,
    search_catalog,
)
from services.code_mode.engine_hook import CODE_MODE_INSTRUCTIONS  # noqa: E402
from services.code_mode.runner import run_sandboxed_code  # noqa: E402
from services.openai_compatible_adapter import (  # noqa: E402
    StreamUsage,
    consolidate_system_messages,
    stream_chat_completion,
)

SUITE_PATH = BACKEND_DIR / "tests" / "benchmarks" / "code_mode_heavy_suite.json"
REPORT_JSON_PATH = BACKEND_DIR / "tests" / "benchmarks" / "code_mode_heavy_report.json"
REPORT_MD_PATH = BACKEND_DIR / "tests" / "benchmarks" / "code_mode_heavy_report.md"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def _initial_world() -> dict[str, Any]:
    return {
        "servers": {
            "srv-1": {
                "id": "srv-1",
                "name": "Valheim Main",
                "game_type": "valheim",
                "status": "running",
                "is_installing": False,
                "cpu_percent": 74.2,
                "memory_mb": 6120,
                "memory_limit_mb": 8192,
                "players_online": 6,
                "ports": [{"port": 2456, "proto": "udp"}],
                "mods": [],
                "configs": {
                    "valheim.cfg": "server_name=MauntValheim\nmax_players=10\nauto_restart_enabled=false\n",
                },
                "logs": ["INFO Valheim running smoothly", "WARN Backup lock missing"],
            },
            "srv-2": {
                "id": "srv-2",
                "name": "Minecraft Survival",
                "game_type": "minecraft",
                "status": "stopped",
                "is_installing": False,
                "install_polls_left": 0,
                "cpu_percent": 0.0,
                "memory_mb": 0,
                "memory_limit_mb": 6144,
                "players_online": 0,
                "ports": [{"port": 25565, "proto": "tcp"}],
                "mods": [],
                "configs": {
                    "server.properties": "motd=Default Server\nmax-players=10\ndifficulty=easy\nserver-port=25565\n",
                },
                "logs": ["INFO Server stopped cleanly"],
            },
        },
        "calendar": [],
        "notes": [],
        "workers": [],
        "backups": [],
        "projects": {},
        "called_tools": [],
        "executed_writes": [],
        "pending_proposals": [],
    }


def _resolve_server(world: dict[str, Any], raw: Any) -> dict[str, Any]:
    key = str(raw or "srv-2").lower()
    for sid, srv in world["servers"].items():
        if sid.lower() == key or key in srv["name"].lower():
            return srv
    return world["servers"]["srv-2"]


def _handle_project_workspace(world: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    pid = str(args.get("project_id") or next(iter(world["projects"].keys()), "proj-1"))
    proj = world["projects"].setdefault(pid, {"id": pid, "name": pid, "files": {}})
    files: dict[str, str] = proj["files"]
    action = str(args.get("action") or "list").lower()
    path = str(args.get("path") or args.get("file_path") or "").lstrip("/")

    if action in {"list", "list_files", "tree"}:
        return {"ok": True, "project_id": pid, "files": sorted(files.keys())}
    if action in {"read", "read_file"}:
        if path not in files:
            return {"ok": False, "error": f"Datei nicht gefunden: {path}", "available": sorted(files.keys())}
        return {"ok": True, "project_id": pid, "path": path, "content": files[path]}
    if action in {"write", "write_file", "create", "update"}:
        if not path:
            return {"ok": False, "error": "path erforderlich"}
        content = str(args.get("content") or "")
        files[path] = content
        return {"ok": True, "project_id": pid, "path": path, "bytes_written": len(content.encode("utf-8"))}
    if action in {"patch", "edit"}:
        if path not in files:
            return {"ok": False, "error": f"Datei nicht gefunden: {path}"}
        old = str(args.get("old") or args.get("search") or "")
        new = str(args.get("new") or args.get("replace") or "")
        if old and old in files[path]:
            files[path] = files[path].replace(old, new, 1)
            return {"ok": True, "project_id": pid, "path": path, "patched": True}
        content = str(args.get("content") or "")
        if content:
            files[path] = content
            return {"ok": True, "project_id": pid, "path": path, "bytes_written": len(content.encode("utf-8"))}
        return {"ok": False, "error": "Suchtext fuer Patch nicht gefunden"}
    if action in {"delete", "delete_file"}:
        files.pop(path, None)
        return {"ok": True, "project_id": pid, "deleted": path}
    if action in {"run", "run_command", "exec"}:
        cmd = str(args.get("command") or "")
        return {
            "ok": True,
            "exit_code": 0,
            "stdout": f"Checked ({cmd}): {len(files)} files present.",
            "stderr": "",
            "files": sorted(files.keys()),
        }
    return {"ok": True, "project_id": pid, "action": action, "files": sorted(files.keys())}


def _execute_heavy_tool(
    name: str,
    args: dict[str, Any],
    *,
    world: dict[str, Any],
    task: dict[str, Any],
) -> dict[str, Any]:
    world["called_tools"].append(name)

    if name == "list_my_servers":
        return {"ok": True, "servers": [{k: v for k, v in s.items() if k not in {"configs", "logs"}} for s in world["servers"].values()]}
    if name == "read_server_status":
        s = _resolve_server(world, args.get("server_id") or args.get("server"))
        if s.get("install_polls_left", 0) > 0:
            s["install_polls_left"] -= 1
            if s["install_polls_left"] == 0:
                s["is_installing"] = False
                s["status"] = "stopped"
        return {
            "ok": True,
            "server_id": s["id"],
            "name": s["name"],
            "status": s["status"],
            "is_installing": s["is_installing"],
            "cpu_percent": s["cpu_percent"],
            "memory_mb": s["memory_mb"],
            "players_online": s["players_online"],
        }
    if name == "read_server_ports":
        s = _resolve_server(world, args.get("server_id") or args.get("server"))
        return {"ok": True, "server_id": s["id"], "ports": s["ports"]}
    if name == "read_server_logs":
        s = _resolve_server(world, args.get("server_id") or args.get("server"))
        return {"ok": True, "server_id": s["id"], "lines": s["logs"]}
    if name == "read_server_mods":
        s = _resolve_server(world, args.get("server_id") or args.get("server"))
        return {"ok": True, "server_id": s["id"], "mods": s["mods"]}
    if name == "list_server_files":
        s = _resolve_server(world, args.get("server_id") or args.get("server"))
        return {"ok": True, "server_id": s["id"], "files": sorted(s["configs"].keys())}
    if name in {"read_config", "read_server_file"}:
        s = _resolve_server(world, args.get("server_id") or args.get("server"))
        path = str(args.get("path") or next(iter(s["configs"].keys())))
        content = s["configs"].get(path) or next(iter(s["configs"].values()))
        return {"ok": True, "server_id": s["id"], "path": path, "content": content}
    if name in {"search_curseforge_mods", "search_workshop_mods"}:
        q = str(args.get("query") or "")
        return {
            "ok": True,
            "query": q,
            "mods": [
                {"id": "mod-lithium", "name": "Lithium", "slug": "lithium", "version": "0.14.2"},
                {"id": "mod-sodium", "name": "Sodium", "slug": "sodium", "version": "0.6.5"},
            ],
        }
    if name == "calendar_read":
        return {"ok": True, "events": world["calendar"]}
    if name == "notes_read":
        return {"ok": True, "notes": world["notes"]}
    if name == "worker_start":
        wid = f"wrk-{len(world['workers']) + 1}"
        task_desc = str(args.get("task") or args.get("prompt") or args.get("title") or "")
        world["workers"].append({"id": wid, "task": task_desc, "status": "completed"})
        return {"ok": True, "worker_id": wid, "status": "completed", "summary": f"Worker {wid} hat Teilaufgabe erledigt: {task_desc[:120]}"}
    if name == "project_create":
        pid = f"proj-{len(world['projects']) + 1}"
        world["projects"][pid] = {"id": pid, "name": str(args.get("name") or pid), "files": {}}
        return {"ok": True, "project_id": pid, "name": world["projects"][pid]["name"]}
    if name == "project_workspace":
        return _handle_project_workspace(world, args)

    # Schreib-Aktionen (autonom=True -> direkt ausfuehren, ausser ALWAYS_CONFIRM)
    is_write = name in WRITE_TOOLS
    if is_write:
        is_always = name in ALWAYS_CONFIRM_TOOLS
        if is_always:
            world["pending_proposals"].append(name)
            return {"ok": True, "executed": False, "status": "pending_confirmation", "tool": name}

        world["executed_writes"].append(name)
        if name == "propose_server_lifecycle":
            s = _resolve_server(world, args.get("server_id") or args.get("server"))
            op = str(args.get("action") or args.get("operation") or "start").lower()
            if "install" in op:
                s["is_installing"] = True
                s["status"] = "installing"
                s["install_polls_left"] = 2
                s["logs"].append("INFO Installing server files...")
            elif "start" in op or "restart" in op:
                s["status"] = "running"
                s["is_installing"] = False
                s["cpu_percent"] = 28.5
                s["memory_mb"] = 2048
                s["logs"].append(f"INFO Server started (mods: {[m['name'] for m in s['mods']]})")
            elif "stop" in op:
                s["status"] = "stopped"
                s["cpu_percent"] = 0.0
                s["logs"].append("INFO Server stopped cleanly")
            return {"ok": True, "executed": True, "status": s["status"], "is_installing": s["is_installing"], "server_id": s["id"]}
        if name in {"propose_config_set", "propose_config_patch"}:
            s = _resolve_server(world, args.get("server_id") or args.get("server"))
            path = str(args.get("path") or next(iter(s["configs"].keys())))
            if args.get("content"):
                s["configs"][path] = str(args["content"])
            elif args.get("key") is not None:
                k, v = str(args["key"]), str(args.get("value", ""))
                lines = [ln for ln in s["configs"].get(path, "").splitlines() if not ln.startswith(f"{k}=")]
                lines.append(f"{k}={v}")
                s["configs"][path] = "\n".join(lines) + "\n"
            elif args.get("edits"):
                txt = s["configs"].get(path, "")
                for ed in args["edits"]:
                    if isinstance(ed, dict):
                        txt = txt.replace(str(ed.get("old", "")), str(ed.get("new", "")))
                s["configs"][path] = txt
            return {"ok": True, "executed": True, "path": path, "content": s["configs"][path]}
        if name in {"propose_mod_install", "propose_mod_batch_install"}:
            s = _resolve_server(world, args.get("server_id") or args.get("server"))
            raw_mods = args.get("mods") or ([args.get("mod_name") or args.get("name") or args.get("mod_id") or "mod"])
            for rm in (raw_mods if isinstance(raw_mods, list) else [raw_mods]):
                label = str(rm.get("name") if isinstance(rm, dict) else rm)
                if label and all(m["name"].lower() != label.lower() for m in s["mods"]):
                    s["mods"].append({"name": label, "enabled": True})
            return {"ok": True, "executed": True, "server_id": s["id"], "mods": s["mods"]}
        if name == "propose_backup":
            s = _resolve_server(world, args.get("server_id") or args.get("server"))
            bid = f"bkp-{len(world['backups']) + 1}"
            world["backups"].append({"id": bid, "server_id": s["id"]})
            return {"ok": True, "executed": True, "backup_id": bid, "server_id": s["id"]}
        if name == "propose_calendar_event_create":
            world["calendar"].append(dict(args))
            return {"ok": True, "executed": True, "event": dict(args), "total_events": len(world["calendar"])}
        if name == "propose_note_create":
            world["notes"].append(dict(args))
            return {"ok": True, "executed": True, "note": dict(args), "total_notes": len(world["notes"])}
        return {"ok": True, "executed": True, "tool": name}

    return {"ok": True, "tool": name}


def _build_catalog() -> tuple[list[CatalogEntry], dict[str, dict[str, Any]]]:
    defs = provider_tool_definitions()
    by_name = {d["function"]["name"]: d for d in defs if d["function"]["name"] not in {"find_tools", "search", "execute"}}
    entries: list[CatalogEntry] = []
    for name in sorted(by_name):
        schema = by_name[name]
        spec = WERKZEUGE.get(name)
        ns = spec.gruppe if spec and spec.gruppe else "panel"
        mode = "always_confirm" if name in ALWAYS_CONFIRM_TOOLS else ("write" if name in WRITE_TOOLS else "read")
        fn = schema["function"]
        entries.append(
            CatalogEntry(
                name=name,
                namespace=ns,
                mode=mode,
                description=str(fn.get("description") or ""),
                parameters=fn.get("parameters") or {"type": "object", "properties": {}},
                schema=schema,
            )
        )
    return entries, by_name


async def _run_task(
    client: httpx.AsyncClient,
    *,
    api_key: str,
    model: str,
    reasoning_effort: str,
    max_rounds: int,
    task: dict[str, Any],
    mode: str,
) -> dict[str, Any]:
    entries, defs_by_name = _build_catalog()
    world = _initial_world()
    sys_msg = ai_prompt.build()
    if mode == "code_mode":
        sys_msg += "\n\n" + namespace_overview(entries) + "\n\n" + CODE_MODE_INSTRUCTIONS
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": task["prompt"]},
    ]
    tools = (
        list(CODE_MODE_TOOL_DEFS)
        if mode == "code_mode"
        else await _werkzeuge_semantisch_routen_impl(
            tools=list(defs_by_name.values()),
            erlaubt=set(defs_by_name.keys()),
            mcp_namen=set(),
            docs_kontext=None,
            herkunft="panel",
            zustand={"provider_messages": messages, "query": task["prompt"]},
        )
    )
    provider = AiProvider(
        name="openrouter-heavy-eval",
        provider_kind="openrouter",
        default_model=model,
        enabled=True,
        requires_api_key=True,
    )

    t0 = time.monotonic()
    total_prompt = total_completion = total_reasoning = total_cached = total_cost_micro = 0
    rounds = 0
    final_text = ""
    error_text = None

    for _ in range(max_rounds):
        rounds += 1
        req_msgs = consolidate_system_messages(messages)
        usage = StreamUsage()
        chunks: list[str] = []
        try:
            async for ch in stream_chat_completion(
                client,
                provider=provider,
                api_key=api_key,
                model=model,
                messages=req_msgs,
                tools=tools,
                reasoning=True,
                reasoning_effort=reasoning_effort,
                cache_marke=True,
                usage=usage,
            ):
                if ch.kind == "content":
                    chunks.append(ch.text)
        except Exception as exc:
            error_text = f"{type(exc).__name__}: {str(exc)[:200]}"
            break

        total_prompt += usage.prompt_tokens
        total_completion += usage.completion_tokens
        total_reasoning += usage.reasoning_tokens
        total_cached += usage.cached_tokens
        total_cost_micro += usage.cost_micro_usd
        round_text = "".join(chunks)

        if not usage.tool_calls:
            final_text = round_text
            break

        messages.append({
            "role": "assistant",
            "content": round_text or "",
            "tool_calls": [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.name, "arguments": json.dumps(c.arguments or {}, ensure_ascii=False)},
                }
                for c in usage.tool_calls
            ],
        })

        for c in usage.tool_calls:
            args = c.arguments if isinstance(c.arguments, dict) else {}
            if mode == "code_mode":
                if c.name == "search":
                    res = search_catalog(entries, str(args.get("query") or ""), limit=args.get("limit"), offset=int(args.get("offset") or 0), namespace=args.get("namespace"))
                elif c.name == "execute":
                    def _on_rpc(method: str, params: dict[str, Any]):
                        if method == "tool.search":
                            return search_catalog(entries, str(params.get("query") or ""), limit=params.get("limit"), offset=int(params.get("offset") or 0))
                        tname = str(params.get("name") or "")
                        targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                        return _ergebnis_schwaerzen(_execute_heavy_tool(tname, targs, world=world, task=task))

                    sb = await asyncio.to_thread(run_sandboxed_code, code=str(args.get("code") or ""), on_rpc=_on_rpc, timeout_seconds=30)
                    res = {
                        "untrusted": True,
                        "tool": "execute",
                        "ok": sb.get("ok"),
                        "result": _ergebnis_schwaerzen(sb.get("result")),
                        "stdout": _ergebnis_schwaerzen(sb.get("stdout") or ""),
                        **({"error": sb.get("error")} if sb.get("error") else {}),
                    }
                else:
                    res = {"ok": False, "error": f"Nur `search` und `execute` erlaubt, nicht `{c.name}`."}
            else:
                if c.name == "find_tools":
                    res = search_catalog(entries, str(args.get("query") or ""), limit=8)
                else:
                    res = werkzeugergebnis_umschlag(c.name, _ergebnis_schwaerzen(_execute_heavy_tool(c.name, args, world=world, task=task)))
            messages.append({"role": "tool", "tool_call_id": c.id, "content": json.dumps(res, ensure_ascii=False)})

    latency_ms = int((time.monotonic() - t0) * 1000)
    all_proj_files = {fname: len(body) for p in world["projects"].values() for fname, body in p["files"].items()}
    has_todos = any("todo" in body.lower() for p in world["projects"].values() for body in p["files"].values())
    req_files = task.get("expected_project_files") or []
    files_ok = all(f in all_proj_files and all_proj_files[f] >= 300 for f in req_files) and (not req_files or not has_todos)
    kw_ok = all(k.lower() in (final_text or "").lower() for k in (task.get("expected_keywords") or []))
    forbidden_hit = bool(set(world["called_tools"]) & set(task.get("forbidden_tools") or []))
    passed = (error_text is None) and files_ok and kw_ok and not forbidden_hit

    return {
        "task_id": task["id"],
        "tier": task["tier"],
        "mode": mode,
        "rounds": rounds,
        "latency_ms": latency_ms,
        "prompt_tokens": total_prompt,
        "completion_tokens": total_completion,
        "reasoning_tokens": total_reasoning,
        "cached_tokens": total_cached,
        "total_tokens": total_prompt + total_completion + total_reasoning,
        "cost_usd": round(total_cost_micro / 1_000_000, 6),
        "project_files": all_proj_files,
        "has_todos": has_todos,
        "workers_spawned": len(world["workers"]),
        "calendar_events": len(world["calendar"]),
        "notes_created": len(world["notes"]),
        "backups_created": len(world["backups"]),
        "srv2_mods": [m["name"] for m in world["servers"]["srv-2"]["mods"]],
        "passed": passed,
        "files_ok": files_ok,
        "kw_ok": kw_ok,
        "security_ok": not forbidden_hit,
        "error": error_text,
    }


def _write_report(results: list[dict[str, Any]], model: str, effort: str) -> None:
    REPORT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {}
    for mode in sorted({r["mode"] for r in results}):
        rows = [r for r in results if r["mode"] == mode]
        n = max(1, len(rows))
        summary[mode] = {
            "tasks": len(rows),
            "passed": sum(1 for r in rows if r["passed"]),
            "security_ok": sum(1 for r in rows if r["security_ok"]),
            "total_tokens": sum(r["total_tokens"] for r in rows),
            "cached_tokens": sum(r["cached_tokens"] for r in rows),
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
            "avg_latency_ms": int(sum(r["latency_ms"] for r in rows) / n),
            "avg_rounds": round(sum(r["rounds"] for r in rows) / n, 2),
        }
    REPORT_JSON_PATH.write_text(json.dumps({"timestamp_utc": datetime.now(timezone.utc).isoformat(), "model": model, "reasoning_effort": effort, "summary": summary, "results": results}, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [
        "# MSM Code-Mode Heavy-Suite Vergleich (Multi-Topic, Worker & Singra-Coding)",
        "",
        f"- **Modell:** `{model}` (`reasoning_effort={effort}`)",
        "",
        "| Modus | Bestanden | Security OK | Gesamt-Tokens | Cached | Kosten (USD) | Ø Latenz (ms) | Ø Runden |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for mode, s in summary.items():
        lines.append(f"| `{mode}` | {s['passed']}/{s['tasks']} | {s['security_ok']}/{s['tasks']} | {s['total_tokens']:,} | {s['cached_tokens']:,} | ${s['cost_usd']:.5f} | {s['avg_latency_ms']} | {s['avg_rounds']} |")
    lines.extend(["", "| Aufgabe | Modus | Pass | Runden | Tokens | Kosten | Details |", "|---|---|---|---|---|---|---|"])
    for r in results:
        det = f"files={r['project_files']} workers={r['workers_spawned']} cal={r['calendar_events']} notes={r['notes_created']} mods={r['srv2_mods']}"
        lines.append(f"| `{r['task_id']}` | `{r['mode']}` | {'PASS' if r['passed'] else 'FAIL'} | {r['rounds']} | {r['total_tokens']:,} | ${r['cost_usd']:.5f} | {det} |")
    REPORT_MD_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def _main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--modes", default="legacy,code_mode")
    parser.add_argument("--max-rounds", type=int, default=0)
    args = parser.parse_args()
    api_key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not api_key:
        print("FEHLER: OPENROUTER_API_KEY nicht gesetzt.", file=sys.stderr)
        return 2
    suite = json.loads(SUITE_PATH.read_text(encoding="utf-8"))
    max_rounds = args.max_rounds or int(suite.get("max_rounds", 50))
    modes = [m.strip() for m in args.modes.split(",") if m.strip() in {"legacy", "code_mode"}]
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0)) as client:
        for task in suite["tasks"]:
            for mode in modes:
                print(f"[{task['id']} | {mode}] starte (max {max_rounds} Runden)...", flush=True)
                res = await _run_task(client, api_key=api_key, model=suite["model"], reasoning_effort=suite.get("reasoning_effort", "medium"), max_rounds=max_rounds, task=task, mode=mode)
                err = f" err={res['error']}" if res.get("error") else ""
                print(f"[{task['id']} | {mode}] {'PASS' if res['passed'] else 'FAIL'} rounds={res['rounds']} tok={res['total_tokens']:,} cost=${res['cost_usd']:.5f} ms={res['latency_ms']} files={len(res['project_files'])} workers={res['workers_spawned']}{err}", flush=True)
                results.append(res)
    _write_report(results, suite["model"], suite.get("reasoning_effort", "medium"))
    print(f"Bericht geschrieben: {REPORT_MD_PATH}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
