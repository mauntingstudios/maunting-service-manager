"""Minimaler, stdlib-only Sandbox-Runner fuer MSM Code Mode.

Laeuft ausschliesslich **innerhalb** des isolierten Docker-Containers:
- `network_mode="none"`, `read_only=True`, keine Host-Volumes, keine Secrets.
- Spricht NDJSON (JSON-RPC) ausschliesslich ueber den echten stdin/stdout-Kanal.
- Leitet `print()` / `sys.stdout` des Nutzercodes in einen begrenzten Puffer um,
  damit Nutzerausgaben das RPC-Protokoll nicht korrumpieren koennen.
"""

from __future__ import annotations

import base64
import io
import json
import sys
import traceback

_MAX_BUFFER_CHARS = 32_000
_MAX_RESULT_CHARS = 32_000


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
        line = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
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
        payload = {
            "type": "done",
            "ok": bool(ok),
            "result": result,
            "stdout": stdout[:_MAX_BUFFER_CHARS],
        }
        if error:
            payload["error"] = str(error)[:4000]
        self._send(payload)


class _ToolsClient:
    def __init__(self, rpc: _RpcBridge) -> None:
        self._rpc = rpc

    def search(self, query: str, limit: int | None = None, offset: int = 0):
        params: dict = {"query": str(query or ""), "offset": int(offset or 0)}
        if limit is not None:
            params["limit"] = int(limit)
        return self._rpc.request("tool.search", params)

    def call(self, name: str, args: dict | None = None):
        return self._rpc.request(
            "tool.call",
            {"name": str(name or ""), "arguments": args if isinstance(args, dict) else {}},
        )


def _safe_json_value(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, str) and len(value) > _MAX_RESULT_CHARS:
            return value[:_MAX_RESULT_CHARS] + "\n...[truncated]"
        return value
    try:
        encoded = json.dumps(value, ensure_ascii=False, default=str)
        if len(encoded) > _MAX_RESULT_CHARS:
            return encoded[:_MAX_RESULT_CHARS] + "...[truncated]"
        return json.loads(encoded)
    except Exception:
        text = repr(value)
        return text[:_MAX_RESULT_CHARS]


def _main() -> int:
    raw_in = sys.stdin.buffer
    raw_out = sys.stdout.buffer
    rpc = _RpcBridge(raw_in, raw_out)
    stdout_buf = _BoundedStringIO()
    stderr_buf = _BoundedStringIO()

    code_b64 = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        code = base64.b64decode(code_b64.encode("ascii")).decode("utf-8")
    except Exception as exc:
        rpc.done(ok=False, error=f"Ungueltige Code-Nutzlast: {type(exc).__name__}")
        return 1

    tools = _ToolsClient(rpc)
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
