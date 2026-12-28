"""Gehärteter Docker-Runner fuer Code-Mode-`execute` mit NDJSON stdin/stdout RPC.

Sicherheitsgrenzen:
- Kein Host-Zugriff: `network_mode="none"`, `read_only=True`, keine Host-Volumes.
- Keine Secrets im Environment: nur `PYTHONNOUSERSITE`, `PYTHONDONTWRITEBYTECODE`, `HOME=/tmp`.
- Nicht-root im Container (`user="65534:65534"`).
- `cap_drop=["ALL"]`, `privileged=False`, `no-new-privileges`, OCI-`seccomp` (`allow_userns=False`).
- Code wird als erstes NDJSON-Frame ueber `stdin` geschickt (kein Linux-`ARG_MAX`/`E2BIG`).
- Strenge RPC-Allowlist: ausschliesslich `tool.search` und `tool.call`.
- Fail-Closed: ohne aktive Container-Runtime niemals Fallback auf Host-`subprocess`.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import socket
import struct
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse

from config import settings
from services import docker_service
from services.ai_redaction import redact_sensitive_text

logger = logging.getLogger(__name__)

_SANDBOX_ENTRY_PATH = Path(__file__).resolve().parent / "sandbox_entry.py"
_SANDBOX_ENTRY_SOURCE = _SANDBOX_ENTRY_PATH.read_text(encoding="utf-8")

#: Echte Sicherheits-/DoS-Schutzgrenzen (keine Tool-Discovery-Limits!).
#: Hinweis: Konstanten/Protokoll muessen mit `msm-agent/routers/code_mode.py` synchron bleiben.
MAX_RPC_FRAME_BYTES = 256 * 1024
MAX_INIT_FRAME_BYTES = 512 * 1024
MAX_CODE_BYTES = 128 * 1024
MAX_OUTPUT_CHARS = 32_000
DEFAULT_TIMEOUT_SECONDS = 30.0
MIN_TIMEOUT_SECONDS = 2.0
MAX_TIMEOUT_SECONDS = 120.0
ALLOWED_RPC_METHODS = frozenset({"tool.search", "tool.call"})

_SANDBOX_TMPFS = {"/tmp": "rw,noexec,nosuid,nodev,size=64m,mode=1777"}
_SANDBOX_ENV = {
    "HOME": "/tmp",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONNOUSERSITE": "1",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
}

_DIRECT_CONCURRENCY_LIMIT = threading.BoundedSemaphore(2)


def _timeout_result(timeout: float) -> dict[str, Any]:
    return {
        "ok": False,
        "result": None,
        "stdout": "",
        "error": f"Zeitueberschreitung in der Code-Mode-Sandbox ({timeout:.0f}s).",
    }


def _sandbox_image() -> str:
    return str(
        getattr(settings, "coding_sandbox_python_image", "python:3.12-slim")
        or "python:3.12-slim"
    )


_RUNTIME_LOCK = threading.Lock()
_RUNTIME_WARNED = False
_DETECTED_RUNTIME: tuple[bool, str | None] = (False, None)
_ISOLATED_RUNTIMES = ("runsc", "kata", "kata-qemu", "kata-fc")


def _detect_preferred_runtime(client: Any) -> str | None:
    """Erkennt automatisch isolierte Runtimes (`runsc`/gVisor, `kata`) im Docker-Daemon."""
    global _DETECTED_RUNTIME
    explicit = _sandbox_runtime()
    if explicit and explicit != "runc":
        return docker_service._validated_runtime(explicit)
    with _RUNTIME_LOCK:
        if _DETECTED_RUNTIME[0]:
            return _DETECTED_RUNTIME[1]
    chosen: str | None = None
    succeeded = False
    try:
        info = client.info() if hasattr(client, "info") else {}
        if isinstance(info, dict):
            succeeded = True
            runtimes = info.get("Runtimes")
            if isinstance(runtimes, dict):
                for candidate in _ISOLATED_RUNTIMES:
                    if candidate in runtimes:
                        chosen = docker_service._validated_runtime(candidate)
                        if chosen:
                            break
    except Exception as exc:
        logger.debug("Docker-Runtime-Erkennung uebersprungen: %s", type(exc).__name__)
    if succeeded:
        with _RUNTIME_LOCK:
            _DETECTED_RUNTIME = (True, chosen)
    return chosen


def _warn_if_shared_kernel_runtime(validated_rt: str | None) -> None:
    global _RUNTIME_WARNED
    if validated_rt in _ISOLATED_RUNTIMES:
        return
    with _RUNTIME_LOCK:
        if _RUNTIME_WARNED:
            return
        _RUNTIME_WARNED = True
    logger.warning(
        "Code-Mode-Sandbox laeuft auf Runtime '%s' (geteilter Host-Kernel). "
        "Fuer Mandanten-Produktionsserver wird 'runsc' (gVisor) oder 'kata' empfohlen.",
        validated_rt or "runc",
    )


def _sandbox_runtime() -> str | None:
    raw = (
        getattr(settings, "coding_sandbox_runtime", "")
        or getattr(settings, "default_untrusted_runtime", "")
        or ""
    ).strip()
    return raw or None


def _raw_socket(attached: Any) -> Any:
    """Holt das zugrundeliegende socket-Objekt aus docker-py's SocketIO-Wrapper."""
    if hasattr(attached, "_sock"):
        return attached._sock
    return attached


def _write_line(sock: Any, payload: dict[str, Any], *, max_bytes: int = MAX_RPC_FRAME_BYTES) -> None:
    raw = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode("utf-8")
    if len(raw) > max_bytes:
        if payload.get("type") == "init":
            raise ValueError("Init-Frame ueberschreitet Maximalgroesse")
        err_payload = {"id": payload.get("id"), "error": "RPC-Antwort ueberschreitet Frame-Limit"}
        raw = (json.dumps(err_payload, ensure_ascii=False) + "\n").encode("utf-8")
    sock.sendall(raw)


def _read_exact(sock: Any, count: int) -> bytes:
    buf = bytearray()
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def _validate_rpc_message(msg: Any) -> tuple[str | None, Any, str | None, dict[str, Any] | None]:
    """Validiert ein eingehendes NDJSON-Frame strikt gegen die Allowlist."""
    if not isinstance(msg, dict):
        return None, None, None, None
    msg_type = msg.get("type")
    if msg_type == "done":
        return "done", None, None, None
    if msg_type != "rpc":
        return None, None, None, None
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params")
    if not isinstance(req_id, int) or isinstance(req_id, bool):
        return None, None, None, None
    if not isinstance(method, str) or method not in ALLOWED_RPC_METHODS:
        return "invalid_method", req_id, str(method or ""), None
    if not isinstance(params, dict):
        return "invalid_params", req_id, method, None
    allowed_keys = (
        {"query", "limit", "offset", "namespace"}
        if method == "tool.search"
        else {"name", "arguments"}
    )
    if not set(params.keys()).issubset(allowed_keys):
        return "invalid_params", req_id, method, None
    return "rpc", req_id, method, params


def _resolve_local_agent_client() -> Any | None:
    """Liefert einen `NodeClient` fuer den lokalen `msm-agent`, falls in der DB konfiguriert."""
    try:
        from database import SessionLocal
        from services.node_service import client_for_node, get_local_node

        with SessionLocal() as db:
            node = get_local_node(db)
            if node is None:
                return None
            return client_for_node(node, skip_offline_check=True)
    except Exception as exc:
        logger.debug("Lokaler msm-agent konnte nicht aufgeloest werden: %s", type(exc).__name__)
        return None


def _run_via_local_agent(
    agent_client: Any,
    *,
    code: str,
    image: str,
    runtime: str | None,
    timeout: float,
    mem_limit: str,
    pids_limit: int,
    nano_cpus: int,
    on_rpc: Callable[[str, dict[str, Any]], Any],
) -> dict[str, Any]:
    """Fuehrt Code Mode isoliert ueber den lokalen `msm-agent`-WebSocket aus."""
    try:
        from websockets.sync.client import connect as ws_connect
    except ImportError:
        return {
            "ok": False,
            "result": None,
            "stdout": "",
            "error": "Code-Mode-Sandbox nicht verfuegbar (WebSocket-Client fehlt).",
            "sandbox_unavailable": True,
        }

    ws_url = agent_client._ws_url("/containers/code-mode/ws")
    parsed = urlparse(ws_url)
    ssl_opt = None
    if parsed.scheme == "wss":
        verify = agent_client._verify()
        if verify is not True and verify is not False:
            ssl_opt = verify

    headers = agent_client._headers()
    deadline = time.monotonic() + timeout + 10.0
    init_frame = json.dumps(
        {
            "type": "init",
            "entry_source": _SANDBOX_ENTRY_SOURCE,
            "code": code,
            "image": image,
            "timeout_seconds": timeout,
            "mem_limit": mem_limit,
            "pids_limit": pids_limit,
            "nano_cpus": nano_cpus,
            "runtime": runtime,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )

    try:
        with ws_connect(
            ws_url,
            additional_headers=headers,
            ssl=ssl_opt,
            open_timeout=5.0,
            close_timeout=3.0,
            max_size=MAX_RPC_FRAME_BYTES,
        ) as ws:
            ws.send(init_frame)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return _timeout_result(timeout)
                raw = ws.recv(timeout=remaining)
                if not isinstance(raw, str):
                    raw = raw.decode("utf-8", errors="replace")
                if len(raw.encode("utf-8")) > MAX_RPC_FRAME_BYTES:
                    return {
                        "ok": False,
                        "result": None,
                        "stdout": "",
                        "error": "Sandbox-Ausgabe ueberschreitet Frame-Limit.",
                    }
                try:
                    msg = json.loads(raw)
                except (json.JSONDecodeError, RecursionError):
                    continue

                kind, req_id, method, params = _validate_rpc_message(msg)
                if kind == "done":
                    out_err = msg.get("error")
                    resp: dict[str, Any] = {
                        "ok": bool(msg.get("ok")),
                        "result": msg.get("result"),
                        "stdout": str(msg.get("stdout") or "")[:MAX_OUTPUT_CHARS],
                    }
                    if out_err:
                        resp["error"] = redact_sensitive_text(str(out_err))[:4000]
                    if msg.get("sandbox_unavailable"):
                        resp["sandbox_unavailable"] = True
                    return resp
                if kind == "invalid_method":
                    ws.send(json.dumps({"type": "rpc_response", "id": req_id, "error": f"Nicht erlaubte RPC-Methode: {method}"}))
                    continue
                if kind == "invalid_params":
                    ws.send(json.dumps({"type": "rpc_response", "id": req_id, "error": f"Ungueltige RPC-Parameter fuer: {method}"}))
                    continue
                if kind == "rpc" and req_id is not None and method is not None and params is not None:
                    if time.monotonic() >= deadline:
                        return _timeout_result(timeout)
                    try:
                        rpc_result = on_rpc(method, params)
                        encoded = json.dumps(
                            {"type": "rpc_response", "id": req_id, "result": rpc_result},
                            ensure_ascii=False,
                            separators=(",", ":"),
                            allow_nan=False,
                        )
                        if len(encoded.encode("utf-8")) > MAX_RPC_FRAME_BYTES:
                            encoded = json.dumps(
                                {"type": "rpc_response", "id": req_id, "error": "RPC-Antwort ueberschreitet Frame-Limit"}
                            )
                        ws.send(encoded)
                    except Exception as rpc_exc:
                        ws.send(
                            json.dumps(
                                {
                                    "type": "rpc_response",
                                    "id": req_id,
                                    "error": redact_sensitive_text(str(rpc_exc))[:500],
                                },
                                ensure_ascii=False,
                            )
                        )
    except TimeoutError:
        return {
            "ok": False,
            "result": None,
            "stdout": "",
            "error": f"Zeitueberschreitung in der Code-Mode-Sandbox ({timeout:.0f}s).",
        }
    except Exception as exc:
        logger.warning("Code-Mode-Sandbox via msm-agent fehlgeschlagen: %s", type(exc).__name__)
        return {
            "ok": False,
            "result": None,
            "stdout": "",
            "error": "Code-Mode-Sandbox nicht verfuegbar (msm-agent nicht erreichbar oder veraltet).",
            "sandbox_unavailable": True,
        }


def run_sandboxed_code(
    *,
    code: str,
    on_rpc: Callable[[str, dict[str, Any]], Any],
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Fuehrt Python-Code in einem isolierten Docker-Container mit strengem NDJSON-RPC aus.

    Unter 3-User-Isolation (`msm` / `msm-agent` / `msm-docker`) wird der Container
    ausschliesslich ueber den lokalen `msm-agent`-WebSocket gestartet.
    """
    code_bytes = (code or "").encode("utf-8")
    if not code_bytes.strip():
        return {"ok": False, "result": None, "stdout": "", "error": "Code darf nicht leer sein."}
    if len(code_bytes) > MAX_CODE_BYTES:
        return {"ok": False, "result": None, "stdout": "", "error": "Code ueberschreitet die Maximalgroesse."}

    image = _sandbox_image()
    timeout = max(MIN_TIMEOUT_SECONDS, min(float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS), MAX_TIMEOUT_SECONDS))
    eff_mem = str(getattr(settings, "coding_sandbox_mem_limit", "256m") or "256m")
    eff_pids = min(max(16, int(getattr(settings, "coding_sandbox_pids_limit", 64) or 64)), 256)
    eff_nano_cpus = int(getattr(settings, "coding_sandbox_nano_cpus", 1_000_000_000))

    # Produktive 3-User-Isolation: wenn ein lokaler msm-agent registriert ist,
    # MUSS die Sandbox ueber ihn laufen (Fail-Closed, kein Fallback auf lokalen Socket).
    agent_client = _resolve_local_agent_client()
    if agent_client is not None:
        return _run_via_local_agent(
            agent_client,
            code=code,
            image=image,
            runtime=_sandbox_runtime(),
            timeout=timeout,
            mem_limit=eff_mem,
            pids_limit=eff_pids,
            nano_cpus=eff_nano_cpus,
            on_rpc=on_rpc,
        )

    client, err = docker_service._client_or_error()
    if err or client is None:
        detail = err.get("error", "Docker nicht verfuegbar") if isinstance(err, dict) else "Docker nicht verfuegbar"
        logger.warning("Code-Mode-Sandbox verweigert (Fail-Closed): %s", detail)
        return {
            "ok": False,
            "result": None,
            "stdout": "",
            "error": "Code-Mode-Sandbox nicht verfuegbar (Container-Runtime erforderlich).",
            "sandbox_unavailable": True,
        }

    validated_rt = _detect_preferred_runtime(client)
    _warn_if_shared_kernel_runtime(validated_rt)

    kwargs: dict[str, Any] = {
        "image": image,
        "command": ["python3", "-u", "-c", _SANDBOX_ENTRY_SOURCE],
        "detach": True,
        "stdin_open": True,
        "tty": False,
        "user": "65534:65534",
        "working_dir": "/tmp",
        "environment": _SANDBOX_ENV,
        "tmpfs": _SANDBOX_TMPFS,
        "network_mode": "none",
        "read_only": True,
        "privileged": False,
        "cap_drop": list(docker_service._HARDENING_CAP_DROP),
        "security_opt": docker_service._container_security_options(False),
        "pids_limit": eff_pids,
        "nano_cpus": eff_nano_cpus,
        "mem_limit": eff_mem,
        "memswap_limit": eff_mem,
        "oom_score_adj": 500,
    }
    if validated_rt is not None:
        kwargs["runtime"] = validated_rt
    ulimits = docker_service._default_ulimits()
    if ulimits is not None:
        kwargs["ulimits"] = ulimits

    container = None
    attached = None
    sock = None
    deadline = time.monotonic() + timeout
    timed_out = threading.Event()
    cleanup_lock = threading.Lock()
    cleaned_up = False
    kill_timer: threading.Timer | None = None
    stdout_buf = bytearray()
    stderr_buf = bytearray()
    done_payload: dict[str, Any] | None = None

    def _cleanup_container_and_socket() -> None:
        nonlocal cleaned_up
        with cleanup_lock:
            if cleaned_up:
                return
            cleaned_up = True
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            if attached is not None:
                try:
                    attached.close()
                except Exception:
                    pass
            if container is not None:
                try:
                    container.kill()
                except Exception:
                    pass
                try:
                    container.remove(force=True)
                except Exception:
                    pass

    def _force_kill_on_timeout() -> None:
        timed_out.set()
        _cleanup_container_and_socket()

    with _DIRECT_CONCURRENCY_LIMIT:
        try:
            docker_service._ensure_image_available(client, image)
            container = client.containers.create(**kwargs)
            attached = container.attach_socket(params={"stdin": 1, "stdout": 1, "stderr": 1, "stream": 1})
            sock = _raw_socket(attached)
            kill_timer = threading.Timer(timeout, _force_kill_on_timeout)
            kill_timer.daemon = True
            kill_timer.start()
            container.start()

            remaining = deadline - time.monotonic()
            if remaining <= 0 or timed_out.is_set():
                return _timeout_result(timeout)
            try:
                sock.settimeout(remaining)
            except Exception:
                pass
            # Code als erstes NDJSON-Frame ueber stdin uebergeben (vermeidet ARG_MAX / E2BIG).
            _write_line(sock, {"type": "init", "code": code}, max_bytes=MAX_INIT_FRAME_BYTES)

            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or timed_out.is_set():
                    return _timeout_result(timeout)
                try:
                    sock.settimeout(remaining)
                except Exception:
                    pass
                header = _read_exact(sock, 8)
                if timed_out.is_set():
                    return _timeout_result(timeout)
                if len(header) < 8:
                    break
                stream_type, length = struct.unpack(">BxxxI", header)
                if length > MAX_RPC_FRAME_BYTES:
                    return {
                        "ok": False,
                        "result": None,
                        "stdout": "",
                        "error": "Sandbox-Ausgabe ueberschreitet Frame-Limit.",
                    }
                data = _read_exact(sock, length)
                if len(data) < length:
                    break

                if stream_type == 2:
                    if len(stderr_buf) < MAX_OUTPUT_CHARS:
                        stderr_buf.extend(data[: MAX_OUTPUT_CHARS - len(stderr_buf)])
                    continue
                if stream_type != 1:
                    continue

                stdout_buf.extend(data)
                if len(stdout_buf) > MAX_RPC_FRAME_BYTES:
                    return {
                        "ok": False,
                        "result": None,
                        "stdout": "",
                        "error": "Sandbox-Ausgabe ueberschreitet Pufferlimit.",
                    }

                while b"\n" in stdout_buf:
                    nl_idx = stdout_buf.index(b"\n")
                    raw_line = bytes(stdout_buf[:nl_idx])
                    del stdout_buf[: nl_idx + 1]
                    if not raw_line.strip():
                        continue
                    if len(raw_line) > MAX_RPC_FRAME_BYTES:
                        return {
                            "ok": False,
                            "result": None,
                            "stdout": "",
                            "error": "RPC-Zeile ueberschreitet Frame-Limit.",
                        }
                    try:
                        msg = json.loads(raw_line.decode("utf-8", errors="replace"))
                    except (json.JSONDecodeError, RecursionError):
                        continue

                    kind, req_id, method, params = _validate_rpc_message(msg)
                    if kind == "done":
                        done_payload = msg
                        break
                    if kind == "invalid_method":
                        _write_line(sock, {"id": req_id, "error": f"Nicht erlaubte RPC-Methode: {method}"})
                        continue
                    if kind == "invalid_params":
                        _write_line(sock, {"id": req_id, "error": f"Ungueltige RPC-Parameter fuer: {method}"})
                        continue
                    if kind == "rpc" and req_id is not None and method is not None and params is not None:
                        if time.monotonic() >= deadline or timed_out.is_set():
                            return _timeout_result(timeout)
                        try:
                            rpc_result = on_rpc(method, params)
                            _write_line(sock, {"id": req_id, "result": rpc_result})
                        except Exception as rpc_exc:
                            _write_line(sock, {"id": req_id, "error": redact_sensitive_text(str(rpc_exc))[:500]})

                if done_payload is not None:
                    break

            if done_payload is not None:
                out_err = done_payload.get("error")
                stderr_text = stderr_buf.decode("utf-8", errors="replace").strip()
                if not out_err and not done_payload.get("ok") and stderr_text:
                    out_err = stderr_text[:4000]
                return {
                    "ok": bool(done_payload.get("ok")),
                    "result": done_payload.get("result"),
                    "stdout": str(done_payload.get("stdout") or "")[:MAX_OUTPUT_CHARS],
                    **({"error": redact_sensitive_text(str(out_err))[:4000]} if out_err else {}),
                }

            stderr_text = stderr_buf.decode("utf-8", errors="replace").strip()
            return {
                "ok": False,
                "result": None,
                "stdout": "",
                "error": redact_sensitive_text(stderr_text or "Code-Mode-Sandbox ohne Ergebnis beendet.")[:4000],
            }
        except TimeoutError:
            return _timeout_result(timeout)
        except Exception as exc:
            if timed_out.is_set():
                return _timeout_result(timeout)
            logger.warning("Code-Mode-Sandbox-Fehler: %s", type(exc).__name__)
            return {
                "ok": False,
                "result": None,
                "stdout": "",
                "error": f"Sandbox-Fehler: {type(exc).__name__}",
            }
        finally:
            if kill_timer is not None:
                kill_timer.cancel()
            _cleanup_container_and_socket()
