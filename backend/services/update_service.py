from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import tarfile
import subprocess
import logging
import threading
import time
from pathlib import Path
from sqlalchemy.orm import Session

from models import Node
from services.node_client import NodeClient
from services.panel_backup_service import create_panel_backup

logger = logging.getLogger(__name__)

# Zwischenspeicher für get_update_status(): {"ts": float, "data": dict}
_STATUS_CACHE: dict = {}
_STATUS_CACHE_LOCK = threading.Lock()
_STATUS_CACHE_TTL_SECONDS = 60

PANEL_UPDATE_UNIT = "msm-panel-update.service"
_UPDATE_STATUS_FILE_NAME = ".update-status.json"
_PANEL_UPDATE_UNIT_PATHS = (
    f"/etc/systemd/system/{PANEL_UPDATE_UNIT}",
    f"/lib/systemd/system/{PANEL_UPDATE_UNIT}",
    f"/usr/lib/systemd/system/{PANEL_UPDATE_UNIT}",
)


def _get_repo_root() -> str:
    # backend/services/update_service.py -> msm root
    return str(Path(__file__).resolve().parent.parent.parent)


def get_update_status() -> dict:
    """Ermittelt den aktuellen Git-Update-Status des Panels.

    Das Ergebnis wird 60 Sekunden zwischengespeichert. Jeder Aufruf startet
    sonst ein `git fetch` über das Netz, das bis zu 15 Sekunden hängen kann,
    während der Endpunkt beim Update-Fortschritt im Sekundentakt abgefragt
    wird. Auch Fehlschläge werden zwischengespeichert, damit ein hängendes
    Remote nicht bei jeder Anfrage erneut abgewartet wird.
    """
    now = time.time()
    with _STATUS_CACHE_LOCK:
        if _STATUS_CACHE and now - _STATUS_CACHE["ts"] < _STATUS_CACHE_TTL_SECONDS:
            return dict(_STATUS_CACHE["data"])

    result = _read_update_status()
    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE["ts"] = now
        _STATUS_CACHE["data"] = result
    return dict(result)


def _read_update_status() -> dict:
    repo_root = _get_repo_root()
    try:
        # 1. Fetch remote changes
        subprocess.run(["git", "fetch"], check=True, capture_output=True, text=True, cwd=repo_root, timeout=15)

        # 2. Always check main branch
        branch = "main"

        # 3. Get local SHA
        local_res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, cwd=repo_root, timeout=10
        )
        local_sha = local_res.stdout.strip()

        # 4. Get remote SHA of origin/main
        upstream_res = subprocess.run(
            ["git", "rev-parse", "origin/main"],
            capture_output=True, text=True, cwd=repo_root, timeout=10
        )
        remote_sha = upstream_res.stdout.strip() if upstream_res.returncode == 0 else ""

        if not remote_sha:
            return {"update_available": False, "error": "Could not determine remote commit hash", "ok": False}

        update_available = (local_sha != remote_sha)
        return {
            "update_available": update_available,
            "local_sha": local_sha[:8],
            "remote_sha": remote_sha[:8],
            "branch": branch,
            "ok": True
        }
    except Exception as e:
        logger.warning("Git-Update-Check fehlgeschlagen: %s", e)
        return {"update_available": False, "error": str(e), "ok": False}


def _update_status_path() -> Path:
    return Path(_get_repo_root()) / "backend" / _UPDATE_STATUS_FILE_NAME


def get_update_execution_status() -> dict:
    """Liest den vom Updater geschriebenen Ausführungszustand.

    `update.sh` schreibt `running` vor dem Pull/Neustart, `success` am Ende
    und `error` im Fehler-Trap. Fehlt die Datei, ist noch nichts gelaufen.
    """
    try:
        data = json.loads(_update_status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"state": "idle", "updated_at": None}
    if not isinstance(data, dict):
        return {"state": "idle", "updated_at": None}
    state = data.get("state")
    if state not in {"running", "success", "error"}:
        return {"state": "idle", "updated_at": None}
    updated_at = data.get("updated_at")
    return {
        "state": state,
        "updated_at": updated_at if isinstance(updated_at, str) else None,
    }


def _clear_update_execution_status() -> None:
    try:
        _update_status_path().unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("Alte Update-Statusdatei konnte nicht entfernt werden: %s", exc)


def _find_systemctl() -> str | None:
    for path in ("/usr/bin/systemctl", "/bin/systemctl"):
        if os.path.isfile(path):
            return path
    return shutil.which("systemctl")


def _panel_update_unit_installed() -> bool:
    return any(os.path.isfile(path) for path in _PANEL_UPDATE_UNIT_PATHS)


def _ensure_executable(path: str) -> None:
    """Git kann den Ausführungs-Bit von update.sh verlieren (Mode 100644)."""
    try:
        mode = os.stat(path).st_mode
        if not mode & stat.S_IXUSR:
            os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        logger.warning("Ausführungs-Bit für %s konnte nicht gesetzt werden.", path)


def _queue_panel_update(update_script: str) -> dict:
    """Startet das Update aus einem eigenen systemd-Unit statt im Panel-Cgroup.

    `update.sh` beendet am Ende `msm-panel.service` per `systemctl restart`.
    Lief das Skript im Cgroup des Panels, würde systemd es dabei mit beenden,
    bevor Frontend-Tausch, Caddy-Reload und Erfolgsstatus fertig sind. Die
    Oneshot-Unit `msm-panel-update.service` läuft deshalb außerhalb dieses
    Cgroups. Ohne installierte Unit (Entwicklung/WSL) bleibt der direkte Start.
    """
    if not os.path.isfile(update_script):
        raise RuntimeError("Update-Script wurde nicht gefunden.")
    _ensure_executable(update_script)

    systemctl = _find_systemctl()
    if systemctl and _panel_update_unit_installed():
        try:
            result = subprocess.run(
                ["sudo", "-n", systemctl, "start", "--no-block", PANEL_UPDATE_UNIT],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.error("Panel-Update-Dienst konnte nicht gestartet werden: %s", exc)
            raise RuntimeError("Panel-Update konnte nicht gestartet werden.") from exc
        if result.returncode != 0:
            logger.error("Panel-Update-Dienst startete nicht (Exit-Code %s).", result.returncode)
            raise RuntimeError(
                f"Panel-Update konnte nicht gestartet werden (Exit-Code {result.returncode})."
            )
        return {"mode": "systemd", "unit": PANEL_UPDATE_UNIT}

    # Fallback ohne systemd-Unit: Prozess in eigener Session starten und
    # sofortige Exit-Fehler (z. B. sudo verweigert) nicht als Erfolg melden.
    try:
        proc = subprocess.Popen(
            ["sudo", "-n", update_script, "--force"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        logger.error("Fehler beim Starten des Update-Scripts: %s", exc)
        raise RuntimeError("Update-Script konnte nicht gestartet werden.") from exc
    try:
        exit_code = proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        exit_code = None
    if exit_code is not None:
        logger.error("Update-Script wurde sofort beendet (Exit-Code %s).", exit_code)
        raise RuntimeError(
            f"Update-Script wurde sofort beendet (Exit-Code {exit_code})."
        )
    return {"mode": "direct"}


def trigger_panel_update(db: Session) -> dict:
    """Erstellt ein automatisches Backup des Panels und startet den Update-Prozess."""
    # 1. Backup erstellen
    try:
        backup_record = create_panel_backup(db, name="Pre-Update Auto-Backup")
        logger.info("Pre-Update Backup erfolgreich erstellt: %s", os.path.basename(backup_record.local_path))
    except Exception as e:
        logger.error("Pre-Update Backup fehlgeschlagen, Update wird abgebrochen: %s", e)
        raise RuntimeError(f"Backup vor Update fehlgeschlagen: {str(e)}")

    # 2. Update-Script starten. Der msm-User hat dafür enge Sudo-Rechte.
    update_script = os.path.join(_get_repo_root(), "update.sh")
    if not os.path.isfile(update_script):
        update_script = "/opt/msm/update.sh"

    _clear_update_execution_status()
    logger.info("Starte Panel-Update mit %s...", update_script)
    try:
        launch = _queue_panel_update(update_script)
    except Exception:
        _clear_update_execution_status()
        raise

    # Ab hier ist der zwischengespeicherte Stand ungültig: das Skript ändert
    # den Arbeitsbaum oder scheitert. Beides darf der Endpunkt sofort sehen.
    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE.clear()

    return {
        "ok": True,
        "message": "Panel-Update und Backup initiiert",
        "trigger": launch,
    }


def generate_agent_package() -> bytes:
    """Generiert das aktuelle Agenten-Paket als tar.gz im Arbeitsspeicher.

    Das Archiv enthält ausschließlich `msm-agent/`, weil der Agent Updates
    mit anderen Pfaden (z. B. `helper-scripts/`) ablehnt.
    """
    repo_root = Path(_get_repo_root())
    agent_dir = repo_root / "msm-agent"

    if not agent_dir.is_dir():
        raise FileNotFoundError("Agent-Quellen nicht gefunden")

    fd, archive_path = tempfile.mkstemp(prefix="msm-agent-update-", suffix=".tar.gz")
    os.close(fd)

    excluded = {"venv", ".env", ".dev", "__pycache__", ".pytest_cache", "servers", "postgres", "certs", "tests"}

    def package_filter(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        if any(part in excluded for part in Path(info.name).parts):
            return None
        if info.name.endswith((".pyc", ".db", ".sqlite", ".sqlite3")):
            return None
        return info

    try:
        with tarfile.open(archive_path, "w:gz") as archive:
            archive.add(agent_dir, arcname="msm-agent", filter=package_filter)

        with open(archive_path, "rb") as f:
            data = f.read()
        return data
    finally:
        Path(archive_path).unlink(missing_ok=True)


def trigger_node_updates(db: Session) -> dict:
    """Triggert das Update des Agenten auf allen remote Nodes."""
    nodes = db.query(Node).filter(Node.is_local == False).all()
    if not nodes:
        return {"ok": True, "message": "Keine remote Nodes zum Aktualisieren vorhanden", "results": []}

    try:
        archive_bytes = generate_agent_package()
    except Exception as e:
        logger.error("Konnte Agent-Paket fuer Node-Updates nicht generieren: %s", e)
        return {"ok": False, "error": f"Generierung fehlgeschlagen: {str(e)}"}

    results = []
    for node in nodes:
        try:
            logger.info("Sende Agent-Update an Node '%s' (%s)...", node.name, node.host)
            client = NodeClient.from_node(node)
            res = client.update_agent(archive_bytes)
            results.append({"node_id": node.id, "name": node.name, "ok": True, "message": res.get("message", "")})
        except Exception as e:
            logger.warning("Agent-Update an Node '%s' fehlgeschlagen: %s", node.name, e)
            results.append({"node_id": node.id, "name": node.name, "ok": False, "error": str(e)})

    success_count = sum(1 for r in results if r["ok"])
    return {
        "ok": success_count == len(results),
        "results": results,
        "message": f"{success_count}/{len(results)} Nodes erfolgreich aktualisiert"
    }
