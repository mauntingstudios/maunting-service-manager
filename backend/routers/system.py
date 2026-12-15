import asyncio
import re
import subprocess
import time

import httpx
import psutil
from sqlalchemy import text

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from config import settings
from database import SessionLocal, get_db
from dependencies import get_current_user, get_optional_user, require_global, verify_csrf
from games import list_game_info
from models import User
from services import drain_service, network_interfaces_service
from services.panel_settings_service import PanelSettingsService

router = APIRouter(prefix="/api/system", tags=["system"])


# ── Passiver Cache für den GitHub-Release-Check in /version ──
# Die Fusszeile fragt /version bei jedem Seitenaufbau ab. Ohne Cache löst
# das pro Aufruf eine ausgehende HTTPS-Anfrage aus; GitHub erlaubt
# unangemeldet nur 60 pro Stunde und IP. Gleiches Muster wie
# _UPDATE_CACHE in routers/servers.py. Kein Lock nötig: im schlechtesten
# Fall laufen zwei Anfragen parallel gegen GitHub, das ist harmlos.
_GITHUB_RELEASE_CACHE: tuple[float, dict] | None = None
_GITHUB_RELEASE_CACHE_TTL_SECONDS = 3600


@router.get("/legal")
def legal_settings() -> dict:
    """Oeffentliche Legal-Metadaten fuer Footer und Hilfe.

    Absichtlich schmal: keine anderen Panel-Settings oeffentlich machen.
    """
    enabled = PanelSettingsService.get("imprint_enabled", "false") == "true"
    url = PanelSettingsService.get("imprint_url", "")
    return {
        "imprint_enabled": enabled,
        "imprint_url": url if enabled else "",
    }


@router.get("/support-widget")
def public_support_widget() -> dict:
    """Oeffentliche Widget-Konfiguration fuer Script-Injektion (keine Webhook-Secrets)."""
    from services.support_widget_service import public_widget_config

    return public_widget_config()


_CADDY_CACHE_TTL_SECONDS = 300.0
_caddy_cache: tuple[float, dict] | None = None


def reset_caddy_cache_for_tests() -> None:
    global _caddy_cache
    _caddy_cache = None


def _check_docker_local() -> dict:
    """Prüft die lokale Docker-Verfügbarkeit via `docker info`."""
    try:
        result = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            version = result.stdout.strip() or "unknown"
            return {"status": "ok", "detail": f"v{version}"}
        return {"status": "error", "detail": result.stderr.strip()[:120] or "docker info failed"}
    except FileNotFoundError:
        return {"status": "error", "detail": "docker not found in PATH"}
    except subprocess.TimeoutExpired:
        return {"status": "error", "detail": "docker info timed out"}
    except Exception as exc:
        return {"status": "error", "detail": str(exc)[:120]}


def _check_docker(db: Session | None = None) -> dict:
    """Prüft die Erreichbarkeit von Docker auf allen Nodes oder lokal."""
    if db is not None:
        try:
            from models import Node

            nodes = db.query(Node).all()
            if nodes:
                total_nodes = len(nodes)
                online_nodes = sum(1 for n in nodes if n.status == "online")
                if online_nodes == total_nodes:
                    return {"status": "ok", "detail": f"{online_nodes}/{total_nodes} online"}
                if online_nodes == 0:
                    return {"status": "error", "detail": f"0/{total_nodes} online"}
                return {"status": "degraded", "detail": f"{online_nodes}/{total_nodes} online"}
        except Exception:
            pass
    return _check_docker_local()


def _check_caddy() -> dict:
    """Prüft ob Caddy installiert ist (5-Minuten-TTL-Cache statt Subprozess je Poll)."""
    global _caddy_cache
    now = time.monotonic()
    if _caddy_cache is not None and (now - _caddy_cache[0]) < _CADDY_CACHE_TTL_SECONDS:
        return dict(_caddy_cache[1])
    try:
        result = subprocess.run(
            ["caddy", "version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            version = result.stdout.strip()[:40] or "unknown"
            res = {"status": "ok", "detail": version}
        else:
            res = {"status": "error", "detail": result.stderr.strip()[:120] or "caddy version failed"}
    except FileNotFoundError:
        res = {"status": "degraded", "detail": "caddy not found (optional)"}
    except subprocess.TimeoutExpired:
        res = {"status": "error", "detail": "caddy version timed out"}
    except Exception as exc:
        res = {"status": "error", "detail": str(exc)[:120]}
    _caddy_cache = (now, res)
    return dict(res)


def _check_database(db: Session | None = None) -> dict:
    """Prüft ob die Datenbankverbindung funktioniert."""
    if db is not None:
        try:
            db.execute(text("SELECT 1"))
            return {"status": "ok", "detail": "reachable"}
        except Exception as exc:
            return {"status": "error", "detail": str(exc)[:120]}
    try:
        own_db = SessionLocal()
        try:
            own_db.execute(text("SELECT 1"))
            return {"status": "ok", "detail": "reachable"}
        finally:
            own_db.close()
    except Exception as exc:
        return {"status": "error", "detail": str(exc)[:120]}


def _strip_version(raw: str) -> str:
    """Normalisiert einen Versions-String fuer den Vergleich.

    Entfernt das optionale 'v'-Prefix und git-describe-Suffixe
    (z.B. 'v1.7.7-2-gabcdef' → '1.7.7').
    """
    v = raw.strip().lstrip("v")
    # git describe haengt '-<commits>-g<hash>' an, wenn HEAD nicht
    # exakt auf dem Tag liegt. Wir brauchen nur den SemVer-Kern.
    match = re.match(r"^(\d+\.\d+\.\d+)", v)
    return match.group(1) if match else v


def _version_newer(latest: str, current: str) -> bool:
    """Prueft, ob 'latest' eine hoehere SemVer-Version als 'current' ist.

    Vergleicht die drei numerischen Segmente (Major.Minor.Patch).
    Gibt False zurueck, wenn eines der Argumente nicht parsbar ist.
    """
    try:
        parts_l = [int(x) for x in latest.split(".")]
        parts_c = [int(x) for x in current.split(".")]
        return parts_l > parts_c
    except (ValueError, AttributeError):
        return False


def _get_current_version() -> str:
    """Liest die aktuelle Version aus Git-Tags oder einer Datei."""
    try:
        result = subprocess.run(
            ["git", "describe", "--tags", "--always"],
            capture_output=True, text=True, timeout=5, cwd="/opt/msm",
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    try:
        with open("/opt/msm/.version", "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        pass
    return "unknown"


@router.get("/resources")
async def system_resources(user: User = Depends(require_global("system.view"))) -> dict:

    cpu = await asyncio.to_thread(psutil.cpu_percent, interval=1)
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("/")

    return {
        "cpu_percent": cpu,
        "cpu_count": psutil.cpu_count(),
        "ram_total_mb": memory.total // (1024 * 1024),
        "ram_used_mb": memory.used // (1024 * 1024),
        "ram_free_mb": memory.available // (1024 * 1024),
        "ram_percent": memory.percent,
        "disk_total_gb": disk.total // (1024 * 1024 * 1024),
        "disk_used_gb": disk.used // (1024 * 1024 * 1024),
        "disk_free_gb": disk.free // (1024 * 1024 * 1024),
        "disk_percent": disk.percent,
    }


@router.get("/games")
def supported_games(user: User = Depends(get_current_user)) -> list[dict]:
    """Dynamische Plugin-Liste inkl. Capability-Flags.

    `mod_support` und `supports_steam_workshop` kommen direkt vom Plugin und
    sind die Quelle der Wahrheit fuer die UI-Sichtbarkeit (z.B. ob der
    Mod-Manager-Tab im Server-Detail erscheint). Backend-Routen bleiben
    zusaetzlich Defensiv-Layer (`require_server_permission` + Plugin-Check).
    """
    return list_game_info()


@router.get("/interfaces")
def host_interfaces(user: User = Depends(require_global("system.view"))) -> dict:
    """Liefert alle IPv4-Host-Interfaces fuer die Bind-IP-Auswahl im UI.

    Erfordert `system.view` — die Liste enthaelt Topologie-Information
    (LAN-Layout) und soll nicht an Standard-Benutzer geraten.
    """
    interfaces = [h.to_dict() for h in network_interfaces_service.list_host_interfaces()]
    return {
        "interfaces": interfaces,
        "default_bind_ip": network_interfaces_service.default_bind_ip(),
    }


def _get_latest_release() -> dict:
    """Liest das neueste GitHub-Release, höchstens einmal pro TTL.

    Gibt ``{"tag_name": ..., "html_url": ...}`` zurück oder ein leeres Dict,
    wenn der Aufruf fehlschlägt. Auch der Fehlschlag wird zwischengespeichert
    — sonst läuft eine abgeschottete Installation ohne Internetausgang bei
    jedem Seitenaufbau in den Zehn-Sekunden-Timeout.
    """
    global _GITHUB_RELEASE_CACHE

    now = time.monotonic()
    cached = _GITHUB_RELEASE_CACHE
    if cached is not None and now - cached[0] < _GITHUB_RELEASE_CACHE_TTL_SECONDS:
        return cached[1]

    release: dict = {}
    try:
        url = (
            f"https://api.github.com/repos/"
            f"{settings.github_owner}/{settings.github_repo}/releases/latest"
        )
        resp = httpx.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=10.0)
        if resp.status_code == 200:
            data = resp.json()
            release = {
                "tag_name": data.get("tag_name", "unknown"),
                "html_url": data.get("html_url", ""),
            }
    except Exception:
        pass

    _GITHUB_RELEASE_CACHE = (now, release)
    return release


@router.get("/version")
def system_version(user: User | None = Depends(get_optional_user)) -> dict:
    """Aktuelle Version + Update-Status (GitHub Releases).

    Für Tauri: derselbe Endpunkt kann als Update-Quelle genutzt werden.
    """
    current = _get_current_version()
    latest = None
    update_available = False
    release_url = None

    release = _get_latest_release()
    if release:
        latest = release["tag_name"]
        release_url = release["html_url"]
        # SemVer-Vergleich: v-Prefix und git-describe-Suffixe
        # normalisieren, dann numerisch prüfen ob latest > current.
        update_available = _version_newer(_strip_version(latest), _strip_version(current))

    return {
        "current_version": current,
        "latest_version": latest,
        "update_available": update_available,
        "release_url": release_url,
        "auto_update_enabled": settings.auto_update,
        "github_repo": f"{settings.github_owner}/{settings.github_repo}",
    }


@router.get("/health")
async def system_health(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Prüft die Verfügbarkeit der kritischen Infrastrukturkomponenten.

    Nutzt die bereits offene Request-Session statt zwei zusätzlicher
    `SessionLocal()`-Verbindungen und cacht `caddy version` (5 min TTL).
    """
    t0 = time.monotonic()

    db_res = _check_database(db)
    docker_res: dict | None = None
    try:
        from models import Node

        nodes = db.query(Node).all()
        if nodes:
            total_nodes = len(nodes)
            online_nodes = sum(1 for n in nodes if n.status == "online")
            if online_nodes == total_nodes:
                docker_res = {"status": "ok", "detail": f"{online_nodes}/{total_nodes} online"}
            elif online_nodes == 0:
                docker_res = {"status": "error", "detail": f"0/{total_nodes} online"}
            else:
                docker_res = {"status": "degraded", "detail": f"{online_nodes}/{total_nodes} online"}
    except Exception:
        docker_res = None

    if docker_res is None:
        docker_res, caddy_res = await asyncio.gather(
            asyncio.to_thread(_check_docker_local),
            asyncio.to_thread(_check_caddy),
        )
    else:
        caddy_res = await asyncio.to_thread(_check_caddy)

    services = {
        "docker": docker_res,
        "caddy": caddy_res,
        "database": db_res,
    }

    from services import redis_backplane

    if redis_backplane.is_redis_enabled():
        redis_ok = await asyncio.to_thread(redis_backplane.ping_redis)
        worker_alive = await asyncio.to_thread(redis_backplane.is_worker_alive)
        services["redis"] = {
            "status": "ok" if redis_ok else "error",
            "detail": "connected" if redis_ok else "unreachable",
        }
        services["worker"] = {
            "status": "ok" if worker_alive else "degraded",
            "detail": "heartbeat active" if worker_alive else "no worker heartbeat",
        }

    # Aggregation: error > degraded > ok
    # Docker + DB sind Pflicht; Caddy ist optional.
    if docker_res["status"] == "error" or db_res["status"] == "error":
        overall = "error"
    elif docker_res["status"] == "degraded" or db_res["status"] == "degraded":
        overall = "degraded"
    elif caddy_res["status"] == "error":
        overall = "degraded"
    else:
        overall = "ok"

    elapsed_ms = round((time.monotonic() - t0) * 1000)

    return {
        "overall": overall,
        "services": services,
        "checked_in_ms": elapsed_ms,
    }


@router.get("/update/status")
def update_status(
    _=Depends(require_global("panel.settings.write")),
) -> dict:
    from services.update_service import get_update_execution_status, get_update_status
    status = get_update_status()
    status["updates_automatic"] = PanelSettingsService.get("updates_automatic", "false") == "true"
    status["update_execution"] = get_update_execution_status()
    return status


@router.post("/update/panel")
def update_panel_endpoint(
    _=Depends(require_global("panel.settings.write")),
    __: None = Depends(verify_csrf),
) -> dict:
    from database import SessionLocal
    from services.update_service import trigger_panel_update
    db = SessionLocal()
    try:
        res = trigger_panel_update(db)
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        db.close()


@router.post("/update/nodes")
def update_nodes_endpoint(
    _=Depends(require_global("panel.settings.write")),
    __=Depends(require_global("nodes.manage")),
    ___: None = Depends(verify_csrf),
) -> dict:
    from database import SessionLocal
    from services.update_service import trigger_node_updates
    db = SessionLocal()
    try:
        res = trigger_node_updates(db)
        if not res["ok"]:
            failures = [
                item
                for item in res.get("results", [])
                if not item.get("ok")
            ]
            details = "; ".join(
                f"{item.get('name') or item.get('node_id') or 'Node'}: "
                f"{item.get('error') or 'Update fehlgeschlagen'}"
                for item in failures
            )
            raise HTTPException(
                status_code=500,
                detail=details or res.get("error") or res.get("message"),
            )
        return res
    finally:
        db.close()


@router.get("/incident-alerts")
def incident_alerts(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Liefert ungelöste Server-Vorfälle für Push & Alert-Benachrichtigungen."""
    if not user.device_notifications:
        return []

    from datetime import datetime, timedelta, timezone
    from models import Incident, Role, Server, ServerPermission

    # Server ermitteln, auf die der User Zugriff hat.
    #
    # Die Rollen kommen über `user.role_ids`, nicht über eine Beziehung am
    # Model: dort steckt neben den Zuweisungen auch die kompatible
    # Legacy-Primärrolle. Eine Abfrage über `role_assignments` allein übersieht
    # jeden Admin, der seine Rolle noch über `users.role_id` trägt.
    def ist_admin() -> bool:
        rollen = user.role_ids
        if not rollen:
            return False
        return (
            db.query(Role.id)
            .filter(Role.id.in_(rollen), Role.name == "admin")
            .first()
            is not None
        )

    if user.is_owner or ist_admin():
        server_rows = (
            db.query(Server.id, Server.name, Server.desired_power_state, Server.status).all()
        )
        server_map = {s[0]: s[1] for s in server_rows}
        server_state_map = {s[0]: (s[2], s[3]) for s in server_rows}
    else:
        perms = (
            db.query(
                ServerPermission.server_id,
                Server.name,
                Server.desired_power_state,
                Server.status,
            )
            .join(Server, ServerPermission.server_id == Server.id)
            .filter(ServerPermission.user_id == user.id)
            .all()
        )
        server_map = {p[0]: p[1] for p in perms}
        server_state_map = {p[0]: (p[2], p[3]) for p in perms}

    if not server_map:
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)

    # Veraltete Vorfälle (> 24h) ignorieren, da Alert-Popups nur für akute
    # Vorfälle bestimmt sind.
    incidents = (
        db.query(Incident)
        .filter(
            Incident.server_id.in_(list(server_map.keys())),
            Incident.status != "resolved",
            Incident.created_at >= cutoff,
        )
        .order_by(Incident.created_at.desc())
        .limit(20)
        .all()
    )

    OFFLINE_INCIDENT_TYPES = {"process_not_running", "container_missing"}

    filtered_incidents = []
    for inc in incidents:
        desired_power, current_status = server_state_map.get(inc.server_id, ("stopped", "stopped"))
        # Wenn der Server gewollt gestoppt oder aus ist, dürfen keine
        # "process_not_running" / "container_missing" Fehlalarme aufpoppen.
        if (desired_power == "stopped" or current_status == "stopped") and inc.type in OFFLINE_INCIDENT_TYPES:
            continue
        filtered_incidents.append(inc)
        if len(filtered_incidents) >= 10:
            break

    return [
        {
            "id": inc.id,
            "uuid": inc.uuid,
            "server_id": inc.server_id,
            "server_name": server_map.get(inc.server_id, f"Server #{inc.server_id}"),
            "title": inc.title,
            "description": inc.description,
            "type": inc.type,
            "status": inc.status,
            "created_at": inc.created_at.isoformat() if inc.created_at else None,
        }
        for inc in filtered_incidents
    ]


class DrainRequest(BaseModel):
    reason: str = Field(default="panel_update", max_length=64)
    ttl_seconds: int = Field(
        default=drain_service.DEFAULT_DRAIN_TTL_SECONDS,
        ge=10,
        le=drain_service.MAX_DRAIN_TTL_SECONDS,
    )


@router.get("/drain-status")
def get_drain_status(
    db: Session = Depends(get_db),
    _: User = Depends(require_global("panel.settings.read")),
) -> dict:
    """Liefert Drain-Status sowie Anzahl aktiver KI-Laeufe und Sandbox-Builds."""
    return drain_service.get_drain_status(db)


@router.post("/drain")
def enable_drain_mode(
    req: DrainRequest | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_global("panel.settings.write")),
    __: None = Depends(verify_csrf),
) -> dict:
    """Aktiviert den Graceful-Drain-Modus vor einem Panel-Neustart."""
    payload = req or DrainRequest()
    state = drain_service.enable_drain(reason=payload.reason, ttl_seconds=payload.ttl_seconds)
    return {**state, **drain_service.count_active_workloads(db)}


@router.delete("/drain")
def disable_drain_mode(
    _: User = Depends(require_global("panel.settings.write")),
    __: None = Depends(verify_csrf),
) -> dict:
    """Beendet den Graceful-Drain-Modus manuell."""
    return drain_service.disable_drain()



