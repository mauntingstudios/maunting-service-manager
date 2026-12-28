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

# 1. Binary installieren: offizielles APT-Repo (Debian/Ubuntu), sonst gvisor.tar.zstd (SHA-512-geprueft).
if ! command -v runsc >/dev/null 2>&1; then
    INSTALLED=false
    if command -v apt-get >/dev/null 2>&1 && command -v gpg >/dev/null 2>&1; then
        echo "gVisor: Installiere runsc ueber offizielles gVisor-APT-Repository..."
        if curl -fsSL --retry 2 --max-time 30 https://gvisor.dev/archive.key \
            | gpg --dearmor --yes -o /usr/share/keyrings/gvisor-archive-keyring.gpg 2>/dev/null; then
            echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/gvisor-archive-keyring.gpg] https://storage.googleapis.com/gvisor/releases release main" \
                > /etc/apt/sources.list.d/gvisor.list
            if apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq runsc >/dev/null 2>&1; then
                INSTALLED=true
            fi
        fi
    fi

    if [[ "$INSTALLED" != "true" ]] && command -v zstd >/dev/null 2>&1; then
        TMP_DIR="$(mktemp -d)"
        trap 'rm -rf "$TMP_DIR"' EXIT
        BASE_URL="https://storage.googleapis.com/gvisor/releases/release/latest/${ARCH}"
        echo "gVisor: Lade gvisor.tar.zstd fuer ${ARCH}..."
        if (
            cd "$TMP_DIR" &&
            curl -fsSL --retry 2 --max-time 90 -O "${BASE_URL}/gvisor.tar.zstd" &&
            curl -fsSL --retry 2 --max-time 30 -O "${BASE_URL}/gvisor.tar.zstd.sha512" &&
            sha512sum -c gvisor.tar.zstd.sha512 &&
            tar --zstd -xf gvisor.tar.zstd -C /usr/local/bin
        ); then
            INSTALLED=true
        fi
    fi

    if [[ "$INSTALLED" != "true" ]]; then
        echo "gVisor: WARNUNG — Installation fehlgeschlagen. Code Mode nutzt weiter die gehaertete runc-Sandbox." >&2
        exit 0
    fi
fi

RUNSC_PATH="$(command -v runsc)"

# 2. Rootless daemon.json aktualisieren (nur wenn `runsc` noch nicht eingetragen ist).
DAEMON_DIR="${MSM_DOCKER_HOME}/.config/docker"
DAEMON_JSON="${DAEMON_DIR}/daemon.json"
if [[ -L "$DAEMON_DIR" || -L "$DAEMON_JSON" ]]; then
    echo "gVisor: Symlink unter $DAEMON_JSON abgelehnt (Sicherheitsschutz)." >&2
    exit 1
fi
mkdir -p "$DAEMON_DIR"
CHANGED="$(python3 - "$DAEMON_JSON" "$RUNSC_PATH" <<'PYEOF'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
runsc_path = sys.argv[2]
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
    "path": runsc_path,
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
    echo "gVisor: 'runsc' ($RUNSC_PATH) in $DAEMON_JSON registriert."
    exit 10
fi
echo "gVisor: 'runsc' bereits bereit ($CHANGED)."
exit 0
