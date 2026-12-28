"""Isolated Code Mode sandbox execution over authenticated WebSocket.

Runs inside `msm-agent` (which owns the rootless Docker socket for `msm-docker`)
so the panel backend (`msm`) never needs direct access to Docker under 3-User
Isolation.

Security invariants:
- Auth enforced by `BearerAuthMiddleware` on WS upgrade (close code 4401).
  Note: `MSM_AGENT_TOKEN` is the trusted panel control-plane boundary.
- `network_mode="none"`, `read_only=True`, no host volumes, non-root `65534:65534`.
- `cap_drop=["ALL"]`, `privileged=False`, `no-new-privileges`, seccomp (`allow_userns=False`).
- Code passed as first NDJSON frame on `stdin` (no `ARG_MAX` / `E2BIG`).
- Strict RPC allowlist: only `tool.search` and `tool.call`.
- Auto-detects isolated runtimes (`runsc` / gVisor, `kata`, `kata-qemu`, `kata-fc`).
- Container is killed and removed on every exit path (done, timeout, disconnect, error).
- Keep protocol constants/helpers in sync with `backend/services/code_mode/runner.py`.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import re
import socket
import struct
import threading
import time
from typing import Any

from fastapi import APIRouter, WebSocket

from config import settings
from security.seccomp import container_security_options
from services import docker_service
from services.docker_service import DockerUnavailableError, HardeningError, ImageNotFound

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/containers", tags=["code-mode"])

_SANDBOX_ENTRY_PATH = Path(__file__).resolve().parents[1] / "security" / "code_mode_entry.py"
try:
    _SANDBOX_ENTRY_SOURCE: str | None = _SANDBOX_ENTRY_PATH.read_text(encoding="utf-8")
except OSError:
    _SANDBOX_ENTRY_SOURCE = None

MAX_RPC_FRAME_BYTES = 256 * 1024
MAX_INIT_FRAME_BYTES = 512 * 1024
MAX_CODE_BYTES = 128 * 1024
MAX_OUTPUT_CHARS = 32_000
DEFAULT_TIMEOUT_SECONDS = 30.0
MIN_TIMEOUT_SECONDS = 2.0
MAX_TIMEOUT_SECONDS = 120.0
MIN_MEM_LIMIT_BYTES = 32 * 1024 * 1024
MAX_MEM_LIMIT_BYTES = 1024 * 1024 * 1024
ALLOWED_RPC_METHODS = frozenset({"tool.search", "tool.call"})
_MEM_LIMIT_RE = re.compile(r"^([1-9][0-9]*)([kmgKMG]?)$")
_ISOLATED_RUNTIMES = ("runsc", "kata", "kata-qemu", "kata-fc")

_SANDBOX_TMPFS = {"/tmp": "rw,noexec,nosuid,nodev,size=64m,mode=1777"}
_SANDBOX_ENV = {
    "HOME": "/tmp",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONNOUSERSITE": "1",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
}

_RUNTIME_LOCK = threading.Lock()
_DETECTED_RUNTIME: tuple[bool, str | None] = (False, None)
_RUNTIME_WARNED = False


def _timeout_result(timeout: float) -> dict[str, Any]:
    return {
        "type": "done",
        "ok": False,
        "result": None,
        "stdout": "",
        "error": f"Zeitueberschreitung in der Code-Mode-Sandbox ({timeout:.0f}s).",
    }


def _detect_preferred_runtime(client: Any, requested: str | None = None) -> str | None:
    """Auto-detect isolated runtimes (`runsc`, `kata*`) in the agent's Docker daemon."""
    global _DETECTED_RUNTIME
    explicit = (requested or "").strip()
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
        logger.debug("Agent Docker runtime detection skipped: %s", type(exc).__name__)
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
        "Code-Mode-Sandbox (msm-agent) runs on runtime '%s' (shared host kernel). "
        "Install 'runsc' (gVisor) or 'kata' for multi-tenant isolation.",
        validated_rt or "runc",
    )


def _raw_socket(attached: Any) -> Any:
    if hasattr(attached, "_sock"):
        return attached._sock
    return attached


def _write_line(sock: Any, payload: dict[str, Any], *, max_bytes: int = MAX_RPC_FRAME_BYTES) -> None:
    raw = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode("utf-8")
    if len(raw) > max_bytes:
        if payload.get("type") == "init":
            raise ValueError("Init frame exceeds maximum size")
        err_payload = {"id": payload.get("id"), "error": "RPC response exceeds frame limit"}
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


def _parse_and_clamp_mem_limit(raw: str) -> tuple[str | None, str | None]:
    match = _MEM_LIMIT_RE.match(raw)
    if not match:
        return None, "invalid mem_limit"
    amount = int(match.group(1))
    unit = match.group(2).lower()
    mult = {"": 1, "k": 1024, "m": 1024 * 1024, "g": 1024 * 1024 * 1024}[unit]
    total_bytes = amount * mult
    clamped = min(max(MIN_MEM_LIMIT_BYTES, total_bytes), MAX_MEM_LIMIT_BYTES)
    return str(clamped), None


def _allowed_images() -> frozenset[str]:
    raw_setting = getattr(settings, "allowed_code_mode_images", None)
    if raw_setting is None:
        raw = "python:3.12-slim,python:3.13-slim"
    else:
        raw = str(raw_setting)
    items = {part.strip() for part in raw.split(",") if part.strip()}
    if raw_setting is None:
        default_img = str(getattr(settings, "coding_sandbox_python_image", "python:3.12-slim") or "python:3.12-slim").strip()
        if default_img:
            items.add(default_img)
    return frozenset(items)


def _validate_init_payload(payload: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(payload, dict) or payload.get("type") != "init":
        return None, "Expected init frame"
    code = payload.get("code")
    default_img = str(getattr(settings, "coding_sandbox_python_image", "python:3.12-slim") or "python:3.12-slim").strip()
    raw_image = payload.get("image")
    if raw_image is None:
        image = default_img
    elif not isinstance(raw_image, str) or raw_image != raw_image.strip():
        return None, "invalid image"
    else:
        image = raw_image
    if not isinstance(code, str) or not code.strip():
        return None, "code is required"
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        return None, "code exceeds size limit"
    if not image or len(image) > 512 or any(ch.isspace() for ch in image):
        return None, "invalid image"
    if image not in _allowed_images():
        return None, "image is not allowed"
    try:
        timeout = float(payload.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SECONDS
    timeout = max(MIN_TIMEOUT_SECONDS, min(timeout, MAX_TIMEOUT_SECONDS))

    mem_limit_raw = str(payload.get("mem_limit") or "256m").strip()
    mem_limit, mem_err = _parse_and_clamp_mem_limit(mem_limit_raw)
    if mem_err or mem_limit is None:
        return None, mem_err or "invalid mem_limit"

    try:
        pids_limit = int(payload.get("pids_limit", 64))
    except (TypeError, ValueError):
        pids_limit = 64
    pids_limit = min(max(16, pids_limit), 256)

    try:
        nano_cpus = int(payload.get("nano_cpus", 1_000_000_000))
    except (TypeError, ValueError):
        nano_cpus = 1_000_000_000
    nano_cpus = min(max(100_000_000, nano_cpus), 4_000_000_000)

    runtime_raw = payload.get("runtime")
    runtime = str(runtime_raw).strip() if isinstance(runtime_raw, str) and runtime_raw.strip() else None

    return {
        "code": code,
        "image": image,
        "timeout_seconds": timeout,
        "mem_limit": mem_limit,
        "pids_limit": pids_limit,
        "nano_cpus": nano_cpus,
        "runtime": runtime,
    }, None


def _ensure_image(client: Any, image: str) -> None:
    if hasattr(client, "images") and hasattr(client.images, "get") and hasattr(client.images, "pull"):
        try:
            client.images.get(image)
        except ImageNotFound:
            client.images.pull(image)


def _run_container_session(
    params: dict[str, Any],
    *,
    loop: asyncio.AbstractEventLoop,
    send_json_fn,
    recv_rpc_response_fn,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    if not _SANDBOX_ENTRY_SOURCE:
        logger.warning("Code-Mode-Sandbox entry script missing in msm-agent")
        return {
            "type": "done",
            "ok": False,
            "result": None,
            "stdout": "",
            "error": "Code-Mode-Sandbox nicht verfuegbar (Entry-Skript fehlt).",
            "sandbox_unavailable": True,
        }
    try:
        client = docker_service._get_client()
    except DockerUnavailableError as exc:
        logger.warning("Code-Mode-Sandbox unavailable in msm-agent: %s", exc.message)
        return {
            "type": "done",
            "ok": False,
            "result": None,
            "stdout": "",
            "error": "Code-Mode-Sandbox nicht verfuegbar (Container-Runtime erforderlich).",
            "sandbox_unavailable": True,
        }

    try:
        validated_rt = _detect_preferred_runtime(client, params.get("runtime"))
    except HardeningError as exc:
        return {
            "type": "done",
            "ok": False,
            "result": None,
            "stdout": "",
            "error": exc.message,
            "sandbox_unavailable": True,
        }

    _warn_if_shared_kernel_runtime(validated_rt)
    timeout = float(params["timeout_seconds"])
    eff_mem = params["mem_limit"]

    # Image pull runs OUTSIDE _EPHEMERAL_CONCURRENCY_LIMIT so slow pulls don't starve slots.
    if cancel_event.is_set():
        return {"type": "done", "ok": False, "result": None, "stdout": "", "error": "Abgebrochen."}
    try:
        _ensure_image(client, params["image"])
    except Exception as exc:
        logger.warning("Code-Mode-Sandbox image unavailable: %s", type(exc).__name__)
        return {
            "type": "done",
            "ok": False,
            "result": None,
            "stdout": "",
            "error": "Code-Mode-Sandbox-Image nicht verfuegbar.",
            "sandbox_unavailable": True,
        }

    kwargs: dict[str, Any] = {
        "image": params["image"],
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
        "security_opt": container_security_options(allow_unprivileged_user_namespaces=False),
        "pids_limit": params["pids_limit"],
        "nano_cpus": params["nano_cpus"],
        "mem_limit": eff_mem,
        "memswap_limit": eff_mem,
        "oom_score_adj": 500,
    }
    if validated_rt is not None:
        kwargs["runtime"] = validated_rt
    ulimits = docker_service._default_nofile_ulimits()
    if ulimits is not None:
        kwargs["ulimits"] = ulimits

    container = None
    attached = None
    sock = None
    deadline = time.monotonic() + timeout
    timed_out = threading.Event()
    cleanup_lock = threading.Lock()
    kill_timer: threading.Timer | None = None
    stdout_buf = bytearray()
    stderr_buf = bytearray()
    done_payload: dict[str, Any] | None = None

    def _cleanup() -> None:
        nonlocal attached, container, sock
        with cleanup_lock:
            local_sock = sock
            local_attached = attached
            local_container = container
            sock = None
            attached = None
            container = None
        if local_sock is not None:
            try:
                local_sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if local_attached is not None:
            try:
                local_attached.close()
            except Exception:
                pass
        if local_container is not None:
            try:
                local_container.kill()
            except Exception:
                pass
            try:
                local_container.remove(force=True)
            except Exception:
                pass

    def _on_timeout() -> None:
        timed_out.set()
        _cleanup()

    def _wait_for_cancel() -> None:
        cancel_event.wait()
        _cleanup()

    cancel_watcher = threading.Thread(target=_wait_for_cancel, daemon=True)
    cancel_watcher.start()

    with docker_service._EPHEMERAL_CONCURRENCY_LIMIT:
        try:
            if cancel_event.is_set():
                return {"type": "done", "ok": False, "result": None, "stdout": "", "error": "Abgebrochen."}
            created = client.containers.create(**kwargs)
            with cleanup_lock:
                container = created
            if cancel_event.is_set():
                return {"type": "done", "ok": False, "result": None, "stdout": "", "error": "Abgebrochen."}
            att = created.attach_socket(params={"stdin": 1, "stdout": 1, "stderr": 1, "stream": 1})
            with cleanup_lock:
                attached = att
                sock = _raw_socket(att)
                active_sock = sock
            if cancel_event.is_set():
                return {"type": "done", "ok": False, "result": None, "stdout": "", "error": "Abgebrochen."}

            kill_timer = threading.Timer(timeout, _on_timeout)
            kill_timer.daemon = True
            kill_timer.start()
            created.start()

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return _timeout_result(timeout)
            try:
                active_sock.settimeout(remaining)
            except Exception:
                pass
            _write_line(active_sock, {"type": "init", "code": params["code"]}, max_bytes=MAX_INIT_FRAME_BYTES)

            while not cancel_event.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0 or timed_out.is_set():
                    return _timeout_result(timeout)
                try:
                    active_sock.settimeout(remaining)
                except Exception:
                    pass
                header = _read_exact(active_sock, 8)
                if timed_out.is_set():
                    return _timeout_result(timeout)
                if len(header) < 8:
                    break
                stream_type, length = struct.unpack(">BxxxI", header)
                if length > MAX_RPC_FRAME_BYTES:
                    return {
                        "type": "done",
                        "ok": False,
                        "result": None,
                        "stdout": "",
                        "error": "Sandbox-Ausgabe ueberschreitet Frame-Limit.",
                    }
                data = _read_exact(active_sock, length)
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
                        "type": "done",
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
                            "type": "done",
                            "ok": False,
                            "result": None,
                            "stdout": "",
                            "error": "RPC-Zeile ueberschreitet Frame-Limit.",
                        }
                    try:
                        msg = json.loads(raw_line.decode("utf-8", errors="replace"))
                    except (json.JSONDecodeError, RecursionError):
                        continue

                    kind, req_id, method, rpc_params = _validate_rpc_message(msg)
                    if kind == "done":
                        done_payload = msg
                        break
                    if kind == "invalid_method":
                        _write_line(active_sock, {"id": req_id, "error": f"Nicht erlaubte RPC-Methode: {method}"})
                        continue
                    if kind == "invalid_params":
                        _write_line(active_sock, {"id": req_id, "error": f"Ungueltige RPC-Parameter fuer: {method}"})
                        continue
                    if kind == "rpc" and req_id is not None and method is not None and rpc_params is not None:
                        rem = deadline - time.monotonic()
                        if rem <= 0 or timed_out.is_set() or cancel_event.is_set():
                            return _timeout_result(timeout)
                        fut_send = asyncio.run_coroutine_threadsafe(
                            send_json_fn({"type": "rpc", "id": req_id, "method": method, "params": rpc_params}),
                            loop,
                        )
                        fut_send.result(timeout=min(rem, 10.0))
                        resp = recv_rpc_response_fn(req_id, rem)
                        if resp is None:
                            return {
                                "type": "done",
                                "ok": False,
                                "result": None,
                                "stdout": "",
                                "error": "RPC-Kanal vom Panel geschlossen.",
                            }
                        if "error" in resp and resp["error"] is not None:
                            _write_line(active_sock, {"id": req_id, "error": str(resp["error"])[:500]})
                        else:
                            _write_line(active_sock, {"id": req_id, "result": resp.get("result")})

                if done_payload is not None:
                    break

            if done_payload is not None:
                out_err = done_payload.get("error")
                stderr_text = stderr_buf.decode("utf-8", errors="replace").strip()
                if not out_err and not done_payload.get("ok") and stderr_text:
                    out_err = stderr_text[:4000]
                return {
                    "type": "done",
                    "ok": bool(done_payload.get("ok")),
                    "result": done_payload.get("result"),
                    "stdout": str(done_payload.get("stdout") or "")[:MAX_OUTPUT_CHARS],
                    **({"error": str(out_err)[:4000]} if out_err else {}),
                }

            stderr_text = stderr_buf.decode("utf-8", errors="replace").strip()
            return {
                "type": "done",
                "ok": False,
                "result": None,
                "stdout": "",
                "error": (stderr_text or "Code-Mode-Sandbox ohne Ergebnis beendet.")[:4000],
            }
        except TimeoutError:
            return _timeout_result(timeout)
        except Exception as exc:
            if timed_out.is_set():
                return _timeout_result(timeout)
            logger.warning("Code-Mode-Sandbox error in msm-agent: %s", type(exc).__name__)
            return {
                "type": "done",
                "ok": False,
                "result": None,
                "stdout": "",
                "error": f"Sandbox-Fehler: {type(exc).__name__}",
            }
        finally:
            if kill_timer is not None:
                kill_timer.cancel()
            cancel_event.set()
            _cleanup()
            cancel_watcher.join(timeout=1.0)


@router.websocket("/code-mode/ws")
async def code_mode_ws(websocket: WebSocket) -> None:
    """Execute one isolated Code Mode script with bidirectional RPC over WebSocket."""
    await websocket.accept()
    try:
        init_raw = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
    except Exception:
        try:
            await websocket.close(code=1008)
        except Exception:
            pass
        return

    if len(init_raw.encode("utf-8")) > MAX_INIT_FRAME_BYTES:
        try:
            await websocket.send_json({"type": "done", "ok": False, "result": None, "stdout": "", "error": "Init frame exceeds limit"})
            await websocket.close(code=1009)
        except Exception:
            pass
        return

    try:
        init_payload = json.loads(init_raw)
    except (json.JSONDecodeError, RecursionError):
        try:
            await websocket.send_json({"type": "done", "ok": False, "result": None, "stdout": "", "error": "Invalid init JSON"})
            await websocket.close(code=1008)
        except Exception:
            pass
        return

    params, err = _validate_init_payload(init_payload)
    if err or params is None:
        try:
            await websocket.send_json({"type": "done", "ok": False, "result": None, "stdout": "", "error": err or "Invalid init"})
            await websocket.close(code=1008)
        except Exception:
            pass
        return

    loop = asyncio.get_running_loop()
    resp_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    cancel_event = threading.Event()

    def _recv_rpc_response(expected_id: int, timeout_s: float) -> dict[str, Any] | None:
        deadline = time.monotonic() + max(0.1, timeout_s)
        while not cancel_event.is_set():
            rem = deadline - time.monotonic()
            if rem <= 0:
                return None
            fut = asyncio.run_coroutine_threadsafe(resp_queue.get(), loop)
            try:
                item = fut.result(timeout=rem)
            except Exception:
                fut.cancel()
                return None
            if item is None:
                return None
            if item.get("id") == expected_id:
                return item
        return None

    async def _reader() -> None:
        try:
            while True:
                text = await websocket.receive_text()
                if len(text.encode("utf-8")) > MAX_RPC_FRAME_BYTES:
                    logger.debug("Code-Mode WS dropped oversized RPC response frame")
                    break
                try:
                    msg = json.loads(text)
                except (json.JSONDecodeError, RecursionError):
                    continue
                if isinstance(msg, dict) and msg.get("type") == "rpc_response":
                    await resp_queue.put(msg)
        except Exception as exc:
            logger.debug("Code-Mode WS reader ended: %s", type(exc).__name__)
        finally:
            cancel_event.set()
            await resp_queue.put(None)

    reader_task = asyncio.create_task(_reader())
    try:
        result = await asyncio.to_thread(
            _run_container_session,
            params,
            loop=loop,
            send_json_fn=websocket.send_json,
            recv_rpc_response_fn=_recv_rpc_response,
            cancel_event=cancel_event,
        )
        try:
            await websocket.send_json(result)
        except Exception:
            pass
    finally:
        cancel_event.set()
        reader_task.cancel()
        try:
            await reader_task
        except asyncio.CancelledError:
            pass
        try:
            await websocket.close()
        except Exception:
            pass
