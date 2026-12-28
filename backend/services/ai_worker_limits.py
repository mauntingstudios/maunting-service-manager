"""Die Betreiber-Deckel der Worker: wie viele gleichzeitig, wie viele Runden.

docs/agentic-framework.md (Abschnitt 5) verlangt beides beim Betreiber, weil
er zahlt: ohne Deckel wird „schau die Server nach, mach den Kalender, und noch
drei Sachen" zum unsichtbaren Dauerverbraucher.

**Panelweit und nicht je Rolle** — bewusst gegen das `role_ai_limits`-Muster
entschieden. Dort heisst „keine Rolle konfiguriert" unbegrenzt, und ein
unbegrenzter Worker-Deckel ist genau der Zustand, den es hier nie geben darf:
diese Deckel muessen **ohne jede Konfiguration** gelten. Ausserdem sagt die
Doku ausdruecklich „Der Kunde stellt Worker nicht ein" — es gibt nichts je
Rolle zu verkaufen. Sollte ein Tarif spaeter Worker-Kapazitaet verkaufen,
zieht der Deckel nach `role_ai_limits` um; die Maschinerie dort steht bereit.

Das Muster ist woertlich `ai_context_window.schwelle_prozent`: eine Konstante
als Vorgabe, ein validierender Leser, der bei allem Unlesbaren auf die Vorgabe
zurueckfaellt (die Frage faellt beim Start jedes Worker-Laufs — eine kaputte
Einstellung darf dort nichts umwerfen), und ein Setter, der wirft.

Prozesslokal wie alle `PanelSettingsService`-Werte: bei mehreren
Backend-Prozessen sieht ein anderer Prozess eine Aenderung erst nach
Invalidierung/Neustart — dieselbe Betriebsgrenze wie bei der Faltmarke.
"""

from __future__ import annotations

import logging


logger = logging.getLogger(__name__)


#: Wie viele Worker ein Benutzer gleichzeitig laufen lassen darf.
#: Gezaehlt werden nicht beendete Laeufe in Unterhaltungen ``kind='worker'`` —
#: auch geparkte (`waiting_*`): ein geparkter Langlaeufer ist ein offener
#: Auftrag, kein freier Platz.
MAX_WORKER_KEY = "ai_worker_max_parallel"
STANDARD_WORKER = 25
MIN_WORKER = 1
MAX_WORKER = 200

RUNDEN_KEY = "ai_worker_rundenbudget"
STANDARD_RUNDEN = 150
MIN_RUNDEN = 4
MAX_RUNDEN = 2_000

LESERUNDEN_KEY = "ai_max_read_rounds"
STANDARD_LESERUNDEN = 250
MIN_LESERUNDEN = 4
MAX_LESERUNDEN = 5_000

SCHREIBRUNDEN_KEY = "ai_max_write_rounds"
STANDARD_SCHREIBRUNDEN = 120
MIN_SCHREIBRUNDEN = 1
MAX_SCHREIBRUNDEN = 2_000

GLEICHE_AUFRUFE_KEY = "ai_max_same_tool_calls"
STANDARD_GLEICHE_AUFRUFE = 12
MIN_GLEICHE_AUFRUFE = 2
MAX_GLEICHE_AUFRUFE = 1_000

POLLING_AUFRUFE_KEY = "ai_max_polling_calls"
STANDARD_POLLING_AUFRUFE = 40
MIN_POLLING_AUFRUFE = 2
MAX_POLLING_AUFRUFE = 1_000

AUTONOMIE_AKTIONEN_KEY = "ai_autonomy_default_max_actions_per_hour"
STANDARD_AUTONOMIE_AKTIONEN = 250
MIN_AUTONOMIE_AKTIONEN = 0
MAX_AUTONOMIE_AKTIONEN = 1_000


def _lesen(key: str, standard: int, minimum: int, maximum: int) -> int:
    """Ein Deckel aus den Panel-Einstellungen — im Zweifel die Vorgabe."""
    try:
        from services.panel_settings_service import PanelSettingsService

        roh = (PanelSettingsService.get(key, "") or "").strip()
    except Exception as exc:
        logger.warning("Worker-Deckel %s nicht lesbar error=%s", key, type(exc).__name__)
        return standard
    try:
        wert = int(roh)
    except ValueError:
        return standard
    return wert if minimum <= wert <= maximum else standard


def _setzen(key: str, wert: int, minimum: int, maximum: int) -> int:
    if isinstance(wert, bool) or not isinstance(wert, int):
        raise ValueError("Der Deckel muss eine Zahl sein")
    if not minimum <= wert <= maximum:
        raise ValueError("Der Deckel liegt ausserhalb des zulässigen Bereichs")
    from services.panel_settings_service import PanelSettingsService

    PanelSettingsService.set(key, str(wert))
    return wert


def max_worker_je_benutzer() -> int:
    return _lesen(MAX_WORKER_KEY, STANDARD_WORKER, MIN_WORKER, MAX_WORKER)


def set_max_worker_je_benutzer(wert: int) -> int:
    return _setzen(MAX_WORKER_KEY, wert, MIN_WORKER, MAX_WORKER)


def rundenbudget_je_worker() -> int:
    return _lesen(RUNDEN_KEY, STANDARD_RUNDEN, MIN_RUNDEN, MAX_RUNDEN)


def set_rundenbudget_je_worker(wert: int) -> int:
    return _setzen(RUNDEN_KEY, wert, MIN_RUNDEN, MAX_RUNDEN)


def leserunden_je_lauf() -> int:
    return _lesen(LESERUNDEN_KEY, STANDARD_LESERUNDEN, MIN_LESERUNDEN, MAX_LESERUNDEN)


def set_leserunden_je_lauf(wert: int) -> int:
    return _setzen(LESERUNDEN_KEY, wert, MIN_LESERUNDEN, MAX_LESERUNDEN)


def schreibrunden_je_lauf() -> int:
    return _lesen(SCHREIBRUNDEN_KEY, STANDARD_SCHREIBRUNDEN, MIN_SCHREIBRUNDEN, MAX_SCHREIBRUNDEN)


def set_schreibrunden_je_lauf(wert: int) -> int:
    return _setzen(SCHREIBRUNDEN_KEY, wert, MIN_SCHREIBRUNDEN, MAX_SCHREIBRUNDEN)


def max_gleiche_aufrufe() -> int:
    return _lesen(GLEICHE_AUFRUFE_KEY, STANDARD_GLEICHE_AUFRUFE, MIN_GLEICHE_AUFRUFE, MAX_GLEICHE_AUFRUFE)


def set_max_gleiche_aufrufe(wert: int) -> int:
    return _setzen(GLEICHE_AUFRUFE_KEY, wert, MIN_GLEICHE_AUFRUFE, MAX_GLEICHE_AUFRUFE)


def max_polling_aufrufe() -> int:
    return _lesen(POLLING_AUFRUFE_KEY, STANDARD_POLLING_AUFRUFE, MIN_POLLING_AUFRUFE, MAX_POLLING_AUFRUFE)


def set_max_polling_aufrufe(wert: int) -> int:
    return _setzen(POLLING_AUFRUFE_KEY, wert, MIN_POLLING_AUFRUFE, MAX_POLLING_AUFRUFE)


def autonomie_aktionen_pro_stunde() -> int:
    return _lesen(
        AUTONOMIE_AKTIONEN_KEY,
        STANDARD_AUTONOMIE_AKTIONEN,
        MIN_AUTONOMIE_AKTIONEN,
        MAX_AUTONOMIE_AKTIONEN,
    )


def set_autonomie_aktionen_pro_stunde(wert: int) -> int:
    return _setzen(
        AUTONOMIE_AKTIONEN_KEY,
        wert,
        MIN_AUTONOMIE_AKTIONEN,
        MAX_AUTONOMIE_AKTIONEN,
    )


TOOL_MODE_KEY = "ai_tool_mode"
ALLOWED_TOOL_MODES = ("legacy", "code_mode")
STANDARD_TOOL_MODE = "legacy"


def werkzeugmodus() -> str:
    """Globaler Betreiberschalter: ``legacy`` (semantisches Routing) oder ``code_mode``."""
    try:
        from config import settings
        from services.panel_settings_service import PanelSettingsService

        roh = (PanelSettingsService.get(TOOL_MODE_KEY, "") or "").strip().lower()
        if roh in ALLOWED_TOOL_MODES:
            return roh
        fallback = str(getattr(settings, "ai_tool_mode", STANDARD_TOOL_MODE) or STANDARD_TOOL_MODE).strip().lower()
        return fallback if fallback in ALLOWED_TOOL_MODES else STANDARD_TOOL_MODE
    except Exception as exc:
        logger.warning("Werkzeugmodus %s nicht lesbar error=%s", TOOL_MODE_KEY, type(exc).__name__)
        return STANDARD_TOOL_MODE


def set_werkzeugmodus(wert: str) -> str:
    modus = (wert or "").strip().lower()
    if modus not in ALLOWED_TOOL_MODES:
        raise ValueError("Werkzeugmodus muss 'legacy' oder 'code_mode' sein")
    from services.panel_settings_service import PanelSettingsService

    PanelSettingsService.set(TOOL_MODE_KEY, modus)
    return modus
