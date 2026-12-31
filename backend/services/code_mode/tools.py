"""Die genau zwei Code-Mode-Werkzeuge (`search` + `execute`) und ihr RBAC-Dispatcher."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any
from uuid import uuid4

from models import User
from services.ai_action_errors import AiActionStateError, AiActionValidationError
from services.ai_action_service import execute_read_tool
from services.ai_chat_service import get_owned_conversation
from services.ai_proposal_service import (
    AufgabenKontext,
    GuardianKontext,
    create_proposal,
    execute_autonomously,
    proposal_response,
)
from services import ai_worker_limits
from services.ai_redaction import redact_sensitive_text
from services.ai_stream.lifecycle import _werkzeug_signatur
from services.ai_stream.read_tools import _ergebnis_schwaerzen, werkzeugergebnis_umschlag
from services.ai_stream.types import (
    MAX_GLEICHE_AUFRUFE,
    MAX_GLEICHE_POLLING_AUFRUFE,
    POLLING_WERKZEUGE,
    _FREITEXT_WERKZEUGE,
)
from services.ai_tool_registry import (
    ALWAYS_CONFIRM_TOOLS,
    ASK_TOOLS,
    DESKTOP_TOOLS,
    PLAN_TOOLS,
    READ_TOOLS,
    WRITE_TOOLS,
    verlangt_klick,
)
from services.code_mode.catalog import (
    DEFAULT_SEARCH_LIMIT,
    CatalogEntry,
    search_catalog,
)
from services.code_mode.runner import DEFAULT_TIMEOUT_SECONDS, run_sandboxed_code
from services.mcp import ausfuehrung as mcp_ausfuehrung

logger = logging.getLogger(__name__)

CODE_MODE_TOOL_NAMES = frozenset({"search", "execute"})
MAX_RPC_CALLS_PER_EXECUTE = 64

SEARCH_TOOL_DEF: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search",
        "description": (
            "Sucht im vollstaendigen erlaubten Werkzeugkatalog (eingebaute MSM-Tools "
            "und verbundene MCP-Konnektoren). Liefert kompakte Signaturen mit Name, "
            "Namensraum, Modus (`read`, `write`, `always_confirm`, `interactive`, "
            "`desktop_job`), Kurzbeschreibung und Parameter-Schema. "
            "Nutze `offset` fuer weitere Treffer."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Stichworte, Aufgabe oder `*` fuer alle Werkzeuge.",
                },
                "namespace": {
                    "type": "string",
                    "description": "Optionaler Namensraum-Filter (z. B. `server`, `mods`, `mcp.1`).",
                },
                "limit": {
                    "type": "integer",
                    "description": f"Optionale Anzahl Treffer pro Seite (Standard {DEFAULT_SEARCH_LIMIT}).",
                },
                "offset": {
                    "type": "integer",
                    "description": "Optionaler Start-Offset fuer Paginierung.",
                },
            },
            "required": ["query"],
        },
    },
}

EXECUTE_TOOL_DEF: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "execute",
        "description": (
            "Fuehrt synchronen Python-Code (KEIN JavaScript, kein `const`/`await`) in einer "
            "isolierten Offline-Sandbox ohne Host-Zugriff aus. "
            "Verfuegbar sind `tools.search(query, limit=None, offset=0, namespace=None)` und "
            "`tools.call(name, args)` (auch als `search(...)` und `call(...)`). "
            "Setze `result = ...` oder definiere `main()` und gib nur das verdichtete "
            "Endergebnis zurueck. Alle Berechtigungen, Bestaetigungspflichten "
            "(`always_confirm`) und Autonomie-Regeln werden serverseitig erzwungen."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Auszufuehrender Python-Code.",
                },
            },
            "required": ["code"],
        },
    },
}

CODE_MODE_TOOL_DEFS: list[dict[str, Any]] = [SEARCH_TOOL_DEF, EXECUTE_TOOL_DEF]


@dataclass
class CodeModeExecutionOutcome:
    ok: bool
    result: Any = None
    stdout: str = ""
    error: str | None = None
    executed_calls: list[dict[str, Any]] = field(default_factory=list)
    proposals_created: list[dict[str, Any]] = field(default_factory=list)
    pending_proposal_ids: list[str] = field(default_factory=list)
    pending_questions: list[dict[str, Any]] = field(default_factory=list)
    pending_wake: dict[str, Any] | None = None
    pending_desktop_calls: list[dict[str, Any]] = field(default_factory=list)
    plan_updates: list[list[dict[str, str]]] = field(default_factory=list)
    sandbox_unavailable: bool = False


def execute_code_mode_search(
    catalog: list[CatalogEntry],
    arguments: dict[str, Any],
) -> dict[str, Any]:
    args = arguments or {}
    query = str(args.get("query") or "").strip()
    namespace = args.get("namespace")
    limit = args.get("limit")
    offset = args.get("offset", 0)
    try:
        limit_int = int(limit) if limit is not None else None
    except (TypeError, ValueError):
        limit_int = None
    try:
        offset_int = int(offset or 0)
    except (TypeError, ValueError):
        offset_int = 0
    return search_catalog(
        catalog,
        query,
        limit=limit_int,
        offset=offset_int,
        namespace=str(namespace) if isinstance(namespace, str) else None,
    )


def execute_code_mode_script(
    *,
    db_factory: Any,
    user_id: int,
    conversation_id: str,
    run_id: str | None,
    code: str,
    catalog: list[CatalogEntry],
    herkunft: str = "panel",
    rolle: str = "voll",
    familie: str | None = None,
    safe_search: bool | None = None,
    hat_anhaenge: bool = False,
    desktop_absicht: bool | None = None,
    sieht: bool | None = None,
    guardian: GuardianKontext | None = None,
    aufgabe: AufgabenKontext | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    tool_signatures: dict[str, int] | None = None,
) -> CodeModeExecutionOutcome:
    """Fuehrt ein `execute`-Skript in der Sandbox aus und routet jeden `tool.call` durch MSM-Gates."""
    by_name = {entry.name: entry for entry in catalog}
    outcome = CodeModeExecutionOutcome(ok=False)
    correlation_id = str(uuid4())
    rpc_count = 0
    in_script_counts: dict[str, int] = {}

    try:
        same_limit = ai_worker_limits.max_gleiche_aufrufe()
        polling_limit = ai_worker_limits.max_polling_aufrufe()
    except Exception:
        same_limit = MAX_GLEICHE_AUFRUFE
        polling_limit = MAX_GLEICHE_POLLING_AUFRUFE

    def _handle_rpc(method: str, params: dict[str, Any]) -> Any:
        nonlocal rpc_count
        rpc_count += 1
        if rpc_count > MAX_RPC_CALLS_PER_EXECUTE:
            raise AiActionValidationError(
                f"RPC-Limit erreicht (max. {MAX_RPC_CALLS_PER_EXECUTE} Aufrufe je execute)."
            )

        if method == "tool.search":
            return execute_code_mode_search(catalog, params)

        if method != "tool.call":
            raise AiActionValidationError(f"Unbekannte RPC-Methode: {method}")

        tool_name = str(params.get("name") or "").strip()
        arguments = params.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}

        if tool_name in PLAN_TOOLS:
            from services.ai_tools.plan_tools import parse_update_plan_steps, plan_modell_antwort

            schritte, plan_fehler = parse_update_plan_steps(arguments)
            if plan_fehler is not None or schritte is None:
                err_msg = plan_fehler or "Ungueltiges Argument 'steps'."
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": err_msg})
                return {"ok": False, "error": err_msg}
            outcome.plan_updates.append(schritte)
            return plan_modell_antwort(schritte)

        entry = by_name.get(tool_name)
        if entry is None:
            outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "nicht_erlaubt"})
            return {
                "ok": False,
                "error": f"Werkzeug '{tool_name}' existiert nicht oder ist fuer dieses Konto nicht erlaubt.",
            }

        # Schleifenerkennung gemaess Betreiber-Limits (`ai_worker_limits`),
        # analog zur Legacy-Schleife in `lifecycle._runde_filtern`.
        if (
            tool_signatures is not None
            and tool_name not in ASK_TOOLS
            and tool_name != "wait_until"
        ):
            sig = _werkzeug_signatur(tool_name, arguments)
            limit = polling_limit if tool_name in POLLING_WERKZEUGE else same_limit
            prior = tool_signatures.get(sig, 0)
            local = in_script_counts.get(sig, 0)
            if prior >= limit or local >= limit:
                seen = max(prior, local)
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "loop_limit"})
                return {
                    "ok": False,
                    "error": (
                        f"Dieser Aufruf lief mit genau diesen Argumenten bereits in {seen} "
                        "Runden/Wiederholungen und liefert nichts Neues. Analysiere die Ursache, "
                        "waehle einen anderen Ansatz oder berichte dem Benutzer ehrlich ueber das Hindernis."
                    ),
                }
            in_script_counts[sig] = local + 1

        # Interaktive / Park-Werkzeuge: pro `execute`-Skript hoechstens eine Park-Aktion
        # (mehrere Desktop-Calls derselben Runde bleiben gemeinsam erlaubt).
        def _has_non_desktop_park() -> bool:
            return bool(
                outcome.pending_proposal_ids
                or outcome.pending_questions
                or outcome.pending_wake is not None
            )

        def _has_any_park() -> bool:
            return _has_non_desktop_park() or bool(outcome.pending_desktop_calls)

        if tool_name in ASK_TOOLS:
            if _has_any_park():
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "already_parking"})
                return {"ok": False, "status": "already_parking", "error": "In dieser Runde ist bereits eine andere Park-Aktion vorgemerkt."}
            from services.ai_action_service import question_payload

            unbeaufsichtigt = (guardian is not None) or (aufgabe is not None) or (rolle == "worker")
            if unbeaufsichtigt and not (rolle == "worker" and tool_name == "worker_frage"):
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "unbeaufsichtigt"})
                return {"ok": False, "error": "Rueckfragen sind in unbeaufsichtigten Laeufen nicht erlaubt."}
            try:
                question_payload(arguments)
            except AiActionValidationError as exc:
                safe_err = redact_sensitive_text(str(exc))[:300]
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": safe_err})
                return {"ok": False, "error": safe_err}
            call_rec = {"id": f"cm_ask_{uuid4().hex[:10]}", "name": tool_name, "arguments": arguments}
            outcome.pending_questions.append(call_rec)
            outcome.executed_calls.append({"tool": tool_name, "ok": True, "deferred": "waiting_user"})
            return {"ok": True, "status": "pending_user_question", "tool": tool_name}

        if tool_name == "wait_until":
            if rolle != "worker":
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "nur_worker"})
                return {"ok": False, "error": "`wait_until` ist nur in Hintergrund-Workern verfuegbar."}
            if _has_any_park():
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "already_parking"})
                return {"ok": False, "status": "already_parking", "error": "In dieser Runde ist bereits eine andere Park-Aktion vorgemerkt."}
            from services.ai_worker_service import WAIT_MAX_MINUTEN, WAIT_MIN_MINUTEN

            roh_min = arguments.get("minuten")
            try:
                min_val = int(roh_min) if not isinstance(roh_min, bool) else None
            except (TypeError, ValueError):
                min_val = None
            if min_val is None or not WAIT_MIN_MINUTEN <= min_val <= WAIT_MAX_MINUTEN:
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "AI_WAIT_INVALID"})
                return {
                    "ok": False,
                    "error": f"`minuten` muss eine ganze Zahl zwischen {WAIT_MIN_MINUTEN} und {WAIT_MAX_MINUTEN} sein.",
                }
            outcome.pending_wake = {"id": f"cm_wait_{uuid4().hex[:10]}", "name": tool_name, "arguments": arguments}
            outcome.executed_calls.append({"tool": tool_name, "ok": True, "deferred": "waiting_wake"})
            return {"ok": True, "status": "pending_wake", "tool": tool_name}

        if tool_name in DESKTOP_TOOLS or entry.is_stdio_mcp:
            if herkunft != "desktop":
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "nur_desktop"})
                return {"ok": False, "error": f"Werkzeug '{tool_name}' ist nur ueber den Desktop-Client verfuegbar."}
            if _has_non_desktop_park():
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "already_parking"})
                return {"ok": False, "status": "already_parking", "error": "In dieser Runde ist bereits eine andere Park-Aktion vorgemerkt."}
            if hat_anhaenge and not bool(desktop_absicht):
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "AI_ATTACHMENT_DESKTOP_BLOCKED"})
                return {
                    "ok": False,
                    "error": "Nicht an den Rechner uebergeben: Der Anhang liegt bereits als Datei oder Bild in diesem Gespraech.",
                }
            if sieht is False:
                from services.ai_stream.interactions import _sieht_nicht

                if _sieht_nicht({"sieht": sieht}, type("_CmShot", (), {"name": tool_name, "arguments": arguments})()):
                    outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "KEIN_BLICK_GRUND"})
                    return {"ok": False, "error": "Dieses Modell kann keine Bildschirmfotos auswerten."}
            call_rec = {"id": f"cm_desk_{uuid4().hex[:10]}", "name": tool_name, "arguments": arguments}
            outcome.pending_desktop_calls.append(call_rec)
            outcome.executed_calls.append({"tool": tool_name, "ok": True, "deferred": "desktop_job"})
            return {"ok": True, "status": "pending_desktop_job", "tool": tool_name}

        with db_factory() as db:
            user = db.get(User, user_id)
            if user is None or not user.is_active:
                return {"ok": False, "error": "AI-Zugriff wurde entzogen."}

            # Schreibende Werkzeuge (inkl. MCP-Writes) IMMER ueber create_proposal + Autonomie-Gate.
            if entry.mode in {"write", "always_confirm"} or (not entry.is_mcp and tool_name in WRITE_TOOLS):
                conversation = get_owned_conversation(db, conversation_id, user)
                if conversation is None:
                    return {"ok": False, "error": "Gespraech nicht gefunden."}
                try:
                    proposal = create_proposal(
                        db,
                        user=user,
                        conversation=conversation,
                        tool_name=tool_name,
                        arguments=arguments,
                        correlation_id=correlation_id,
                        guardian=guardian,
                        aufgabe=aufgabe,
                    )
                    if run_id is not None:
                        proposal.run_id = run_id
                except (AiActionValidationError, AiActionStateError) as exc:
                    db.rollback()
                    safe_err = redact_sensitive_text(str(exc))[:300]
                    outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": safe_err})
                    return {"ok": False, "error": safe_err}

                prop_dict = proposal_response(proposal).model_dump(mode="json")
                is_always = (
                    (entry.mode == "always_confirm")
                    or (tool_name in ALWAYS_CONFIRM_TOOLS)
                    or verlangt_klick(tool_name, prop_dict.get("preview"))
                )
                if getattr(proposal, "autonomous", False) and not is_always:
                    db.commit()
                    try:
                        executed, exec_result = execute_autonomously(
                            db, proposal_id=proposal.id, user=user
                        )
                        exec_dict = proposal_response(executed).model_dump(mode="json")
                        outcome.proposals_created.append(exec_dict)
                        redacted = _ergebnis_schwaerzen(
                            exec_result if exec_result is not None else {"ok": True},
                            freitext=(tool_name in _FREITEXT_WERKZEUGE),
                        )
                        ok_exec = executed.status in {"succeeded", "executing"}
                        outcome.executed_calls.append({
                            "tool": tool_name,
                            "ok": ok_exec,
                            "executed": (executed.status == "succeeded"),
                            "proposal_id": str(executed.id),
                        })
                        return {
                            "ok": ok_exec,
                            "status": executed.status,
                            "executed": (executed.status == "succeeded"),
                            "proposal_id": str(executed.id),
                            "result": redacted,
                        }
                    except (AiActionValidationError, AiActionStateError) as exc:
                        safe_err = redact_sensitive_text(str(exc))[:300]
                        outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": safe_err})
                        return {"ok": False, "error": safe_err}

                # Bestaetigung erforderlich -> vor db.commit() pruefen, damit keine verwaiste Zeile entsteht.
                if outcome.pending_questions or outcome.pending_wake is not None or outcome.pending_desktop_calls:
                    db.rollback()
                    outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": "already_parking"})
                    return {"ok": False, "status": "already_parking", "error": "In dieser Runde ist bereits eine andere Park-Aktion vorgemerkt."}
                db.commit()
                outcome.proposals_created.append(prop_dict)
                outcome.pending_proposal_ids.append(str(proposal.id))
                outcome.executed_calls.append({
                    "tool": tool_name,
                    "ok": True,
                    "executed": False,
                    "status": "pending_confirmation",
                    "proposal_id": str(proposal.id),
                })
                return {
                    "ok": True,
                    "executed": False,
                    "status": "pending_confirmation",
                    "proposal_id": str(proposal.id),
                    "hint": "Vorschlag wurde erstellt und wartet auf Bestaetigung des Benutzers.",
                }

            # Lesende Werkzeuge (Built-in + HTTP/SSE MCP)
            try:
                if entry.is_mcp:
                    raw_res = mcp_ausfuehrung.rufe(db, user, tool_name, arguments)
                elif tool_name in READ_TOOLS:
                    raw_res = execute_read_tool(
                        db,
                        user=user,
                        tool_name=tool_name,
                        arguments=arguments,
                        herkunft=herkunft,
                        familie=familie,
                        safe_search=bool(safe_search),
                    )
                else:
                    return {"ok": False, "error": f"Unbekannter Werkzeugtyp: {tool_name}"}
            except (AiActionValidationError, AiActionStateError) as exc:
                safe_err = redact_sensitive_text(str(exc))[:300]
                outcome.executed_calls.append({"tool": tool_name, "ok": False, "error": safe_err})
                return {"ok": False, "error": safe_err}

            is_freitext = tool_name in _FREITEXT_WERKZEUGE
            redacted = _ergebnis_schwaerzen(raw_res, freitext=is_freitext)
            wrapped = werkzeugergebnis_umschlag(tool_name, redacted)
            outcome.executed_calls.append({
                "tool": tool_name,
                "ok": True,
                **({"freitext": True} if is_freitext else {}),
                **({"injection_signals": wrapped["injection_signals"]} if wrapped.get("injection_signals") else {}),
            })
            return redacted

    try:
        raw_sandbox = run_sandboxed_code(
            code=code,
            on_rpc=_handle_rpc,
            timeout_seconds=timeout_seconds,
        )
    finally:
        if tool_signatures is not None:
            for sig in in_script_counts:
                tool_signatures[sig] = tool_signatures.get(sig, 0) + 1
    outcome.ok = bool(raw_sandbox.get("ok"))
    saw_freitext = any(bool(c.get("freitext")) for c in outcome.executed_calls)
    outcome.result = _ergebnis_schwaerzen(raw_sandbox.get("result"), freitext=saw_freitext)
    outcome.stdout = str(_ergebnis_schwaerzen(raw_sandbox.get("stdout") or "", freitext=saw_freitext))
    raw_err = raw_sandbox.get("error")
    outcome.error = redact_sensitive_text(str(raw_err))[:4000] if raw_err else None
    outcome.sandbox_unavailable = bool(raw_sandbox.get("sandbox_unavailable"))
    return outcome
