"""Zentrale Saison-, Tageszeit- und Frontend-Asset-Aufloesung fuer das Backend.

Spiegelt exakt die Regeln aus ``frontend/src/season/zeitfenster.ts``,
``frontend/src/season/assets.ts`` und ``frontend/src/lib/tageszeit.ts``, damit
Panel, Dashboard und oeffentliche SSR-Statusseiten dieselbe Quelle und
dieselben Bilddateien nutzen — ohne Kopien im Repository.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from schemas.panel_settings import SEASON_WINDOW_DEFAULTS

SEASON_MODES: tuple[str, ...] = ("off", "auto", "on")
#: Kanonische Panel-Zeitzone fuer die serverseitigen Statusseiten. Die Seiten
#: laufen ohne JavaScript und kennen keine Geraetezeit; Europe/Berlin inkl.
#: Sommerzeit trifft das Dashboard fuer Betreiber in dieser Zeitzone.
PANEL_TIMEZONE_NAME = "Europe/Berlin"
PANEL_TIMEZONE = ZoneInfo(PANEL_TIMEZONE_NAME)
SEASON_IDS: tuple[str, ...] = ("christmas", "halloween", "birthday")
METEO_SEASONS: tuple[str, ...] = ("fruehling", "sommer", "herbst", "winter")
DAY_PHASE_FILES: tuple[str, ...] = ("morning", "day", "evening", "night")

_SEASON_WINDOW_RE = re.compile(
    r"^(?P<month>0[1-9]|1[0-2])-(?P<day>0[1-9]|[12][0-9]|3[01])"
    r"T(?P<hour>[01][0-9]|2[0-3]):(?P<minute>[0-5][0-9])$"
)

_PHASE_TO_FILE = {
    "morgen": "morning",
    "tag": "day",
    "abend": "evening",
    "nacht": "night",
}

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _BACKEND_DIR.parent
_FRONTEND_ASSET_ROOTS: tuple[Path, ...] = (
    _REPO_ROOT / "frontend" / "public",
    Path("/opt/msm/frontend/dist"),
)
_MAIL_LOGO_FALLBACK = _BACKEND_DIR / "assets" / "mail" / "msm-logo.png"


@dataclass(frozen=True)
class DashboardBackground:
    """Aufgeloestes Dashboard-Hintergrundmotiv fuer Tages- und Jahreszeit."""

    phase: str
    phase_file: str
    meteo_season: str
    url: str
    asset_rel_path: str


def _utc_now() -> datetime:
    """Aktuelle UTC-Zeit (eigene Funktion fuer deterministische Tests)."""
    return datetime.now(timezone.utc)


def _now() -> datetime:
    """Aktuelle Zeit in der Panel-Zeitzone (Europe/Berlin), testbar ueber ``_utc_now``."""
    return _utc_now().astimezone(PANEL_TIMEZONE)


def season_mode(value: str | None, default: str = "auto") -> str:
    """Liest einen gespeicherten Saison-Modus und faellt sicher auf den Default zurueck."""
    mode = (value or "").strip().lower()
    return mode if mode in SEASON_MODES else default


def parse_season_window(value: object) -> str | None:
    """Prueft ein jaehrliches Fenster im Format ``MM-DDTHH:MM``."""
    text = str(value).strip()
    match = _SEASON_WINDOW_RE.fullmatch(text)
    if not match:
        return None
    try:
        # 2000 ist ein Schaltjahr; so bleibt der 29.02. ein gueltiger Tag.
        datetime(2000, int(match.group("month")), int(match.group("day")))
    except ValueError:
        return None
    return text


def season_window(value: str | None, default: str) -> str:
    """Gibt ein gespeichertes Fenster nur zurueck, wenn es gueltig ist."""
    return parse_season_window(value) or default


def get_seasonal_settings(all_db: dict[str, str]) -> dict[str, Any]:
    """Flache, typisierte Saison-Einstellungen aus den Panel-Settings."""
    return {
        "seasonal_enabled": all_db.get("seasonal_enabled", "true") != "false",
        "season_birthday_mode": season_mode(all_db.get("season_birthday_mode")),
        "season_birthday_start": season_window(
            all_db.get("season_birthday_start"),
            SEASON_WINDOW_DEFAULTS["season_birthday_start"],
        ),
        "season_birthday_end": season_window(
            all_db.get("season_birthday_end"),
            SEASON_WINDOW_DEFAULTS["season_birthday_end"],
        ),
        "season_halloween_mode": season_mode(all_db.get("season_halloween_mode")),
        "season_halloween_start": season_window(
            all_db.get("season_halloween_start"),
            SEASON_WINDOW_DEFAULTS["season_halloween_start"],
        ),
        "season_halloween_end": season_window(
            all_db.get("season_halloween_end"),
            SEASON_WINDOW_DEFAULTS["season_halloween_end"],
        ),
        "season_christmas_mode": season_mode(all_db.get("season_christmas_mode")),
        "season_christmas_start": season_window(
            all_db.get("season_christmas_start"),
            SEASON_WINDOW_DEFAULTS["season_christmas_start"],
        ),
        "season_christmas_end": season_window(
            all_db.get("season_christmas_end"),
            SEASON_WINDOW_DEFAULTS["season_christmas_end"],
        ),
    }


def _window_minutes(text: str) -> int | None:
    parsed = parse_season_window(text)
    if parsed is None:
        return None
    month = int(parsed[0:2])
    day = int(parsed[3:5])
    hour = int(parsed[6:8])
    minute = int(parsed[9:11])
    return ((month - 1) * 32 + (day - 1)) * 1440 + hour * 60 + minute


def is_in_window(start: str, end: str, now: datetime | None = None) -> bool:
    """Entspricht ``istImFenster`` in ``frontend/src/season/zeitfenster.ts``."""
    start_min = _window_minutes(start)
    end_min = _window_minutes(end)
    if start_min is None or end_min is None:
        return False
    current = now or _now()
    now_min = ((current.month - 1) * 32 + (current.day - 1)) * 1440 + current.hour * 60 + current.minute
    if start_min <= end_min:
        return start_min <= now_min <= end_min
    return now_min >= start_min or now_min <= end_min


def active_season(all_db: dict[str, str], now: datetime | None = None) -> str | None:
    """Ermittelt die aktive Event-Saison (Prioritaet: christmas, halloween, birthday)."""
    cfg = get_seasonal_settings(all_db)
    if not cfg["seasonal_enabled"]:
        return None
    current = now or _now()
    for season_id in SEASON_IDS:
        mode = cfg[f"season_{season_id}_mode"]
        if mode == "on":
            return season_id
        if mode == "auto" and is_in_window(
            cfg[f"season_{season_id}_start"],
            cfg[f"season_{season_id}_end"],
            current,
        ):
            return season_id
    return None


def day_phase(hour: int) -> str:
    """Entspricht ``tageszeit`` in ``frontend/src/lib/tageszeit.ts``."""
    if 5 <= hour < 11:
        return "morgen"
    if 11 <= hour < 17:
        return "tag"
    if 17 <= hour < 22:
        return "abend"
    return "nacht"


def meteorological_season(now: datetime | None = None) -> str:
    """Entspricht ``jahreszeit`` in ``frontend/src/lib/tageszeit.ts``."""
    month = (now or _now()).month
    if 3 <= month <= 5:
        return "fruehling"
    if 6 <= month <= 8:
        return "sommer"
    if 9 <= month <= 11:
        return "herbst"
    return "winter"


def dashboard_background_rel_path(meteo_season: str, phase_file: str) -> str | None:
    """Validierter relativer Pfad zum zentralen Dashboard-Hintergrundbild."""
    if meteo_season not in METEO_SEASONS or phase_file not in DAY_PHASE_FILES:
        return None
    if meteo_season == "sommer":
        return f"assets/singra/singra-bg-{phase_file}.jpg"
    return f"assets/singra/jahreszeiten/{meteo_season}/singra-bg-{phase_file}.jpg"


def dashboard_background(now: datetime | None = None) -> DashboardBackground:
    """Aktuelles Dashboard-Motiv fuer Tageszeit und Jahreszeit."""
    current = now or _now()
    phase = day_phase(current.hour)
    phase_file = _PHASE_TO_FILE[phase]
    meteo = meteorological_season(current)
    rel_path = dashboard_background_rel_path(meteo, phase_file) or f"assets/singra/singra-bg-{phase_file}.jpg"
    return DashboardBackground(
        phase=phase,
        phase_file=phase_file,
        meteo_season=meteo,
        url=f"/status/background/{meteo}/{phase_file}.jpg",
        asset_rel_path=rel_path,
    )


def resolve_frontend_asset(rel_path: str) -> Path | None:
    """Loest einen relativen Pfad sicher aus ``frontend/public`` (Fallback ``dist``) auf."""
    clean = (rel_path or "").strip().lstrip("/")
    if not clean or "\\" in clean or "\x00" in clean or ".." in clean.split("/"):
        return None
    for root in _FRONTEND_ASSET_ROOTS:
        try:
            root_resolved = root.resolve()
            candidate = (root_resolved / clean).resolve()
            if candidate.is_relative_to(root_resolved) and candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def season_particle_path(season: str) -> Path | None:
    """Pfad zum zentralen Partikelbild fuer eine Event-Saison."""
    if season not in SEASON_IDS:
        return None
    return resolve_frontend_asset(f"season/{season}-hintergrund.png")


def default_logo_path(season: str | None = None) -> Path | None:
    """Pfad zum zentralen Maunting-Standardlogo bzw. dessen Saisonvariante."""
    if season in SEASON_IDS:
        seasonal_path = resolve_frontend_asset(f"season/{season}-logo-msm.png")
        if seasonal_path is not None:
            return seasonal_path
    logo = resolve_frontend_asset("logo.png")
    if logo is not None:
        return logo
    return _MAIL_LOGO_FALLBACK if _MAIL_LOGO_FALLBACK.is_file() else None


def default_icon_path(kind: str) -> Path | None:
    """Pfad zum zentralen Standard-Icon (Favicon / Apple Touch Icon / PWA-Icon)."""
    mapping = {
        "favicon.ico": "favicon.ico",
        "apple-touch-icon.png": "apple-touch-icon.png",
        "icon-192.png": "pwa-192.png",
    }
    rel = mapping.get(kind)
    if rel is None:
        return None
    return resolve_frontend_asset(rel)
