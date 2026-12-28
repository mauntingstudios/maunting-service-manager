#!/usr/bin/env bash
# Installiert gVisor (runsc) automatisch und registriert es in Rootless Docker daemon.json.
# Idempotent: laeuft nur beim ersten Mal (oder fehlender Registrierung) wirklich an.
# Rueckgabecode:
#   0 = bereits eingerichtet oder keine Aenderung noetig (bzw. Best-Effort-Skip)
#   10 = daemon.json wurde geaendert -> Aufrufer darf Docker-Daemon neu laden
set -euo pipefail

MSM_DOCKER_USER="${1:-msm-docker}"
MSM_DOCKER_HOME="$(getent passwd "$MSM_DOCKER_USER" 2>/dev/null | cut -d: -f6 || true)"
if [[ -z "$MSM_DOCKER_HOME" || ! -d "$MSM_DOCKER_HOME" ]]; then
    echo "gVisor: Docker-User '$MSM_DOCKER_USER' nicht gefunden — uebersprungen."
    exit 0
fi

ARCH="$(uname -m)"
case "$ARCH" in
    x86_64|aarch64) ;;
    *)
        echo "gVisor: Architektur '$ARCH' nicht unterstuetzt — uebersprungen."
        exit 0
        ;;
esac

# 1. Binary installieren (SHA-512-geprueft vom offiziellen Google-gVisor-Release-Host).
if ! command -v runsc >/dev/null 2>&1 || ! command -v containerd-shim-runsc-v1 >/dev/null 2>&1; then
    TMP_DIR="$(mktemp -d)"
    trap 'rm -rf "$TMP_DIR"' EXIT
    BASE_URL="https://storage.googleapis.com/gvisor/releases/release/latest/${ARCH}"
    echo "gVisor: Lade runsc fuer ${ARCH}..."
    if ! (
        cd "$TMP_DIR" &&
        curl -fsSL --retry 2 --max-time 60 -O "${BASE_URL}/runsc" &&
        curl -fsSL --retry 2 --max-time 60 -O "${BASE_URL}/runsc.sha512" &&
        curl -fsSL --retry 2 --max-time 60 -O "${BASE_URL}/containerd-shim-runsc-v1" &&
        curl -fsSL --retry 2 --max-time 60 -O "${BASE_URL}/containerd-shim-runsc-v1.sha512" &&
        sha512sum -c runsc.sha512 -c containerd-shim-runsc-v1.sha512 &&
        chmod 0755 runsc containerd-shim-runsc-v1 &&
        mv -f runsc containerd-shim-runsc-v1 /usr/local/bin/
    ); then
        echo "gVisor: WARNUNG — Download oder SHA-512-Pruefung fehlgeschlagen. Code Mode nutzt weiter die gehaertete runc-Sandbox." >&2
        exit 0
    fi
fi

# 2. Rootless daemon.json aktualisieren (nur wenn `runsc` noch nicht eingetragen ist).
DAEMON_JSON="${MSM_DOCKER_HOME}/.config/docker/daemon.json"
mkdir -p "$(dirname "$DAEMON_JSON")"
CHANGED="$(python3 - "$DAEMON_JSON" <<'PYEOF'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
data = {}
if p.exists():
    try:
        loaded = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except Exception:
        print("parse_error")
        sys.exit(0)
runtimes = data.setdefault("runtimes", {})
if not isinstance(runtimes, dict):
    print("skip")
    sys.exit(0)
desired = {
    "path": "/usr/local/bin/runsc",
    "runtimeArgs": [
        "--platform=systrap",
        "--ignore-cgroups",
        "--network=none",
    ],
}
if runtimes.get("runsc") == desired:
    print("unchanged")
    sys.exit(0)
runtimes["runsc"] = desired
p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
print("changed")
PYEOF
)"

if [[ "$CHANGED" == "changed" ]]; then
    chown "$MSM_DOCKER_USER:$MSM_DOCKER_USER" "$DAEMON_JSON"
    chmod 0644 "$DAEMON_JSON"
    echo "gVisor: 'runsc' in $DAEMON_JSON registriert."
    exit 10
fi
echo "gVisor: 'runsc' bereits bereit ($CHANGED)."
exit 0
