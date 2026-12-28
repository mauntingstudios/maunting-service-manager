"""Minimaler, stdlib-only Sandbox-Runner fuer MSM Code Mode.

Laeuft ausschliesslich **innerhalb** des isolierten Docker-Containers:
- `network_mode="none"`, `read_only=True`, keine Host-Volumes, keine Secrets.
- Empfaengt den auszufuehrenden Code als **erstes NDJSON-Frame** ueber `stdin`
  (kein Linux-`ARG_MAX`/`E2BIG`-Limit bei grossen Skripten).
- Spricht NDJSON (JSON-RPC) ausschliesslich ueber den echten stdin/stdout-Kanal.
- Leitet `print()` / `sys.stdout` des Nutzercodes in einen begrenzten Puffer um,
  damit Nutzerausgaben das RPC-Protokoll nicht korrumpieren koennen.
"""

from __future__ import annotations

import io
import json
import math
import os
import sys
import traceback

_MAX_BUFFER_CHARS = 32_000
_MAX_RESULT_CHARS = 32_000
_MAX_RESULT_BYTES = 96_000


class _BoundedStringIO(io.StringIO):
    def __init__(self, limit: int = _MAX_BUFFER_CHARS) -> None:
        super().__init__()
        self._limit = limit
        self._written = 0

    def write(self, s: str) -> int:
        if not s or self._written >= self._limit:
            return 0
        chunk = s[: self._limit - self._written]
        self._written += len(chunk)
        return super().write(chunk)


class _RpcBridge:
    def __init__(self, raw_in, raw_out) -> None:
        self._in = raw_in
        self._out = raw_out
        self._next_id = 0

    def _send(self, payload: dict) -> None:
        line = (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        ).encode("utf-8")
        self._out.write(line)
        self._out.flush()

    def request(self, method: str, params: dict) -> dict:
        self._next_id += 1
        req_id = self._next_id
        self._send({"type": "rpc", "id": req_id, "method": method, "params": params})
        while True:
            raw_line = self._in.readline()
            if not raw_line:
                raise RuntimeError("RPC-Kanal vom Host geschlossen")
            resp = json.loads(raw_line.decode("utf-8", errors="replace"))
            if not isinstance(resp, dict):
                continue
            if resp.get("id") != req_id:
                continue
            if resp.get("error"):
                raise RuntimeError(str(resp["error"]))
            return resp.get("result")

    def done(self, *, ok: bool, result=None, stdout: str = "", error: str | None = None) -> None:
        safe_stdout = _trim_utf8(stdout, _MAX_RESULT_BYTES)
        safe_error = _trim_utf8(str(error), 12_000) if error else None
        payload = {
            "type": "done",
            "ok": bool(ok),
            "result": result,
            "stdout": safe_stdout,
        }
        if safe_error:
            payload["error"] = safe_error
        self._send(payload)


def _make_tools_client(rpc: _RpcBridge):
    """Schliesst `_RpcBridge` in einer Closure ein, sodass Nutzercode kein `tools._rpc` erreicht."""

    class _ToolsClient:
        def search(
            self,
            query: str,
            limit: int | None = None,
            offset: int = 0,
            namespace: str | None = None,
        ):
            params: dict = {"query": str(query or ""), "offset": int(offset or 0)}
            if limit is not None:
                params["limit"] = int(limit)
            if namespace is not None:
                params["namespace"] = str(namespace)
            return rpc.request("tool.search", params)

        def call(self, name: str, args: dict | None = None):
            return rpc.request(
                "tool.call",
                {"name": str(name or ""), "arguments": args if isinstance(args, dict) else {}},
            )

    return _ToolsClient()


def _trim_utf8(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore") + "\n...[truncated]"


def _sanitize_for_json(value):
    if value is None or isinstance(value, (bool, int, str)):
        if isinstance(value, str):
            return _trim_utf8(value[:_MAX_RESULT_CHARS], _MAX_RESULT_BYTES)
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        return [_sanitize_for_json(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _sanitize_for_json(v) for k, v in value.items()}
    return _trim_utf8(repr(value)[:_MAX_RESULT_CHARS], _MAX_RESULT_BYTES)


def _safe_json_value(value):
    sanitized = _sanitize_for_json(value)
    try:
        encoded = json.dumps(sanitized, ensure_ascii=False, default=str, allow_nan=False)
        if len(encoded.encode("utf-8")) > _MAX_RESULT_BYTES:
            return _trim_utf8(encoded[:_MAX_RESULT_CHARS], _MAX_RESULT_BYTES)
        return json.loads(encoded)
    except Exception:
        return _trim_utf8(repr(value)[:_MAX_RESULT_CHARS], _MAX_RESULT_BYTES)


def _read_initial_code(raw_in) -> str:
    first_line = raw_in.readline()
    if not first_line:
        raise ValueError("Kein Code-Frame erhalten")
    frame = json.loads(first_line.decode("utf-8", errors="replace"))
    if not isinstance(frame, dict) or frame.get("type") != "init" or not isinstance(frame.get("code"), str):
        raise ValueError("Ungueltiges Code-Init-Frame")
    return frame["code"]


def _main() -> int:
    # Echten RPC-Ausgabekanal auf ein privates FD duplizieren und fd 1 sofort
    # auf /dev/null umlenken, damit Nutzercode weder ueber `sys.__stdout__`
    # noch ueber `os.write(1, ...)` gefaelschte NDJSON-Frames injizieren kann.
    raw_in = sys.stdin.buffer
    rpc_fd = os.dup(1)
    os.set_inheritable(rpc_fd, False)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull_fd, 1)
    finally:
        os.close(devnull_fd)
    raw_out = os.fdopen(rpc_fd, "wb", buffering=0)
    rpc = _RpcBridge(raw_in, raw_out)
    stdout_buf = _BoundedStringIO()
    stderr_buf = _BoundedStringIO()

    try:
        code = _read_initial_code(raw_in)
    except Exception as exc:
        rpc.done(ok=False, error=f"Ungueltige Code-Nutzlast: {type(exc).__name__}")
        return 1

    tools = _make_tools_client(rpc)
    namespace: dict = {
        "__name__": "__code_mode__",
        "tools": tools,
        "call": tools.call,
        "search": tools.search,
        "json": json,
        "result": None,
    }

    old_stdout, old_stderr = sys.stdout, sys.stderr
    sys.stdout = stdout_buf
    sys.stderr = stderr_buf
    ok = True
    error_text = None
    result_val = None
    try:
        compiled = compile(code, "<code_mode>", "exec")
        exec(compiled, namespace, namespace)  # noqa: S102 — isolierter Docker-Container
        if "main" in namespace and callable(namespace["main"]) and namespace.get("result") is None:
            ret = namespace["main"]()
            if ret is not None:
                result_val = ret
        if result_val is None:
            result_val = namespace.get("result")
    except BaseException as exc:  # noqa: BLE001
        ok = False
        tb = traceback.format_exception(type(exc), exc, exc.__traceback__, limit=6)
        error_text = "".join(tb)[-4000:]
    finally:
        sys.stdout = old_stdout
        sys.stderr = old_stderr

    stdout_text = stdout_buf.getvalue()
    err_out = stderr_buf.getvalue()
    if err_out:
        stdout_text = (stdout_text + ("\n" if stdout_text else "") + "[stderr]\n" + err_out)[:_MAX_BUFFER_CHARS]

    rpc.done(
        ok=ok,
        result=_safe_json_value(result_val),
        stdout=stdout_text,
        error=error_text,
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
