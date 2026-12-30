"""Lokale Satz-Vektoren fuer die Gedaechtnissuche.

Warum ueberhaupt lokal: Der KI-Provider koennte Embeddings liefern, aber
gemessen hat OpenRouter kein kostenloses Embedding-Modell (402 bei
`text-embedding-3-small`, 400 bei `openrouter/free`). Ein Gedaechtnis, dessen
Suche einen bezahlten Account voraussetzt, waere fuer einen Teil der Betreiber
schlicht tot. Deshalb rechnet MSM selbst — offline, ohne Tokenkosten, ohne dass
Erinnerungen fuer die *Suche* das Haus verlassen.

Warum dieses Modell: `paraphrase-multilingual-MiniLM-L12-v2` ist ein kleines
Satzmodell (118 Mio. Parameter, Apache-2.0), das über 50 Sprachen in einen Raum
legt. Gerechnet wird es mit der ONNX-Runtime, ohne torch; die Runtime ist über
die Sprachpipeline (pipecat) ohnehin im Prozess, `tokenizers` zerlegt den Text.

Bis zum 07.10.2026 rechnete hier `potion-multilingual-128M`, statische
Embeddings — eine Tabelle je Wort, gemittelt. Gemessen an 20.000 Störsätzen,
16 harten Störern und 16 Fragen (deutsch und englisch) auf acht Erinnerungen:
die richtige stand bei potion 11-mal auf Platz 1, hier 14-mal; die übrigen
zwei sind echte Zweideutigkeiten („Backup der Fotos“ gegen das des Servers)
und stehen auf Platz 2. potion fand „Was für ein Auto fahre ich?“ gegen
„roten Kombi“ erst auf Platz 1.025 und „memory“ gegen „Arbeitsspeicher“ auf
Platz 179, weil ein Wortmittel keinen Satz kennt. Der Preis: rund 6 ms je
Frage statt 0,2 ms und etwa 300 Einträge je Sekunde beim Nachrechnen.

**Was diese Suche nicht ist.** Ein Satzmodell ist kein Sprachmodell: es misst
Nähe, nicht Zutreffen. Deshalb ist die Ähnlichkeit in `ai_gedaechtnis_abruf`
nur *ein* Signal neben dem Wortabgleich.

**Fehlt das Modell, faellt nichts aus.** Ein abgebrochener Download oder ein
unvollstaendiges Update darf das Panel nicht lahmlegen: dann liefert
``encode`` schlicht ``None`` und der Abruf nutzt die Kriterien ohne Vektoren.
Dieser Zustand ist aber weder endgültig noch unsichtbar: ``_load`` versucht es
nach ``NEUVERSUCH_NACH_SEKUNDEN`` erneut, und ``is_ready`` sagt jederzeit, ob
gerade gerechnet werden kann. Vorher war beides nicht so — ein einziger
schlechter Moment beim Laden schaltete die Bedeutungssuche bis zum
Prozess-Neustart ab, und der Betreiber erfuhr davon nur als eine Warnzeile im
Log.

**Der Rückfall ist eine Entscheidung des Betreibers.** Fehlt das lokale Modell,
darf `encode` bei Google AI Studio oder OpenAI rechnen lassen — aber nur bei
dem Anbieter, den der Betreiber unter `RUECKFALL_SCHLUESSEL` gewählt hat.
Standard ist keiner. Der Rückfall schickt Gedächtnistexte, Skillbeschreibungen
und jede Chatfrage im Klartext an diesen Anbieter, auch wenn im Chat ein ganz
anderer gewählt ist; bis zum 24.09.2026 geschah das bei Google ohne jede Frage,
sobald irgendein Google-Zugang aktiv war. Ist kein Rückfall gewählt, gilt der
Satz oben wieder wörtlich: für die Suche verlässt nichts das Haus.

Das lokale Modell bleibt immer der erste Weg. Ein Rückfallanbieter ersetzt es
nur, solange es fehlt — sonst verließe jede Suche das Haus, nur weil ein
Schlüssel eingetragen ist.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from array import array
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from config import settings

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


logger = logging.getLogger(__name__)

# Ausgabegroesse des lokalen Modells. Fest verdrahtet, damit ein gespeicherter
# Vektor erkennbar nicht mehr zum geladenen Modell passt. Der Rückfall fragt
# dieselbe Länge an (`encode_ueber_anbieter`). Bis zum 07.10.2026 waren es 256
# (potion); solche Vektoren bestehen die Längenprüfung nicht mehr und werden im
# Takt neu gerechnet (`ai_gedaechtnis_abruf.nachziehen`).
EMBEDDING_DIMENSIONS = 384

# Wieviele Bytes ein gespeicherter Vektor belegt: 384 Zahlen zu je vier. Auch
# diese Zahl ist fest, und deshalb ist eine abweichende Länge kein kurzer
# Vektor, sondern ein beschädigter — siehe `bytes_zu_vektor`.
EMBEDDING_BYTES = EMBEDDING_DIMENSIONS * 4

# Kennung des Modells, mit dem ein gespeicherter Vektor entstanden ist. Wechselt
# der Betreiber das Modell, passen alte Vektoren nicht mehr — sie werden dann
# ignoriert statt falsche Ähnlichkeiten zu liefern. Sie steht hier und nicht in
# den beiden Diensten, die sie brauchen: Gedächtnis und Fertigkeiten lasen die
# Kennung früher je als eigenes Literal, und wer eines davon beim Modellwechsel
# übersieht, bekommt in genau einem der beiden Bereiche stille Falschtreffer.
MODEL_TAG = "paraphrase-multilingual-MiniLM-L12-v2"

# Wie viele Tokens das Modell von einem Text liest; der Rest fällt weg. Es ist
# auf 128 trainiert, kann 512. 256 decken rund 1.000 Zeichen — mehr hat eine
# Erinnerung praktisch nie, und für jedes Wort darüber hinaus gibt es den
# Wortindex.
MAX_TOKENS = 256

# Wie viele Kerne eine Rechnung höchstens belegt. Das Panel teilt sich die
# Maschine mit Gameservern; eine Frage braucht mit zwei Kernen rund 6 ms.
THREADS = 2

# Die Anbieter, bei denen `encode` ersatzweise rechnen darf, mit dem
# Einbettungsmodell, das genommen wird, wenn der Zugang keines vorgibt. Beide
# sprechen denselben OpenAI-kompatiblen `/embeddings`-Endpunkt und kürzen per
# `dimensions` auf `EMBEDDING_DIMENSIONS` — deshalb ein Weg für beide
# (`encode_ueber_anbieter`). Azure OpenAI fehlt, weil dort jede Ressource ihr
# eigenes Einbettungs-Deployment braucht, das MSM nicht kennt.
RUECKFALL_MODELLE: dict[str, str] = {
    "google": "text-embedding-004",
    "openai": "text-embedding-3-small",
}

# Breite der Spalte `embedding_model` in beiden Tabellen. Ein Rückfallvektor
# trägt `<anbieter>:<modell>` (`_tag`). Alle Räume haben gleich viele Zahlen und
# bestehen jede Längenprüfung — getrennt hält sie allein diese Kennung. Vorher
# trug auch ein Google-Vektor `MODEL_TAG`, und sobald das lokale Modell zurück
# war, verglich die Suche lokale Fragen mit Google-Einträgen: Zahlen ohne
# Bedeutung, und nichts meldete es.
_TAG_MAX = 64

# Panel-Einstellungen fuer die Bedeutungssuche:
# - `ai_embedding_mode`: "local_first" | "local_only" | "provider_only"
# - `ai_embedding_provider_id`: ID eines aktiven `AiProvider` (leer = keiner / legacy)
# - `ai_embedding_model`: vom Betreiber gewaehltes Embedding-Modell beim Anbieter
MODE_SCHLUESSEL = "ai_embedding_mode"
PROVIDER_ID_SCHLUESSEL = "ai_embedding_provider_id"
MODELL_SCHLUESSEL = "ai_embedding_model"
EMBEDDING_MODI = ("local_first", "local_only", "provider_only")
EMBEDDING_FAEHIGE_ARTEN = frozenset({
    "openai",
    "google",
    "openrouter",
    "mistral",
    "azure_openai",
    "custom",
})

# Alt-Einstellung: bei welchem Anbieter `encode` ohne lokales Modell rechnen
# darf, ein Schlüssel aus `RUECKFALL_MODELLE` oder "off". Bleibt fuer
# Abwaertskompatibilitaet erhalten, solange keine `provider_id` gesetzt ist.
RUECKFALL_SCHLUESSEL = "ai_embedding_fallback"

# Der Vorgänger, ein Ja/Nein nur für Google, stand einen Tag lang in new-feat.
# Ein dort gesetztes Ja gilt weiter als "google", solange nichts Neues gewählt
# ist.
_ALTER_SCHLUESSEL = "ai_embedding_google_fallback"


@dataclass(frozen=True)
class Kodierung:
    """Vektoren samt dem Modell, das sie gerechnet hat.

    Die Kennung gehört an den Vektor und nicht an eine Konstante: `encode` hat
    zwei Quellen, und welche gerade antwortet, weiß nur `encode`. Wer speichert,
    legt ``modell`` daneben ab; wer vergleicht, nimmt nur gespeicherte Vektoren
    mit derselben Kennung wie seine Frage.
    """

    vektoren: list[list[float]]
    modell: str


# Wie lange ein gescheiterter Ladeversuch gilt, bevor MSM es noch einmal
# probiert. Vorher galt er für immer: wer die halb entpackten Gewichte
# nachträglich vervollständigte oder den knappen Speicher freiräumte, bekam die
# Bedeutungssuche trotzdem erst nach einem Neustart des Panels zurück. Zehn
# Minuten sind so gewählt, dass die ursprüngliche Sorge — ein Ladeversuch von
# rund fünf Sekunden je Chatnachricht — ausgeschlossen bleibt: schlimmstenfalls
# kostet ein dauerhaft defektes Modell alle zehn Minuten einmal diese fünf
# Sekunden, und in der Zwischenzeit läuft alles wie bisher ohne Vektoren.
NEUVERSUCH_NACH_SEKUNDEN = 600.0

_lock = threading.Lock()
_model = None
#: Zeitpunkt des letzten gescheiterten Ladeversuchs auf der monotonen Uhr, oder
#: ``None``, solange es keinen gab. Ein einziger Merker für beide Fehlerarten —
#: fehlende Dateien wie beschädigte Gewichte —, weil beide auf demselben Weg
#: heilen: jemand legt das Verzeichnis in Ordnung, ohne das Panel anzufassen.
#: Der frühere ``_load_failed`` unterschied sie ebenfalls nicht, hielt aber bis
#: zum Prozess-Neustart. Teuer ist ohnehin nur das Laden selbst; ``is_available``
#: kostet zwei Dateiblicke und darf deshalb bei jedem Versuch neu antworten.
_letzter_fehlschlag: float | None = None


def model_path() -> Path:
    """Verzeichnis des lokalen Modells.

    Bewusst ein Verzeichnis und *kein* Modellname, der zur Laufzeit aufgelöst
    wird. Ein Panel, das im Betrieb Gewichte aus dem Internet nachlaedt, ist
    eine Supply-Chain-Flaeche, die wir nicht wollen. Das Modell kommt einmalig
    beim Update (`scripts/fetch_embedding_model.py`).
    """
    configured = (settings.ai_embedding_model_dir or "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parent.parent / "ml-models" / MODEL_TAG


#: Die beiden Dateien, ohne die nichts gerechnet wird — relativ zu `model_path`,
#: in der Anordnung des Modell-Repositorys.
GEWICHTE = "onnx/model.onnx"
ZERLEGER = "tokenizer.json"


def is_available() -> bool:
    """Laesst sich hier ein Vektor berechnen? Ohne das Modell zu laden.

    Geprueft werden **beide** Voraussetzungen: die Gewichte auf der Platte und
    die Bibliotheken im Interpreter. Vorher zaehlten nur die Dateien — in einer
    Umgebung mit heruntergeladenem Modell, aber fehlender Bibliothek meldete
    die Funktion "verfuegbar", und `encode` lieferte trotzdem nichts. Wer sich
    darauf verliess (etwa eine Testvorbedingung), bekam einen Fehlschlag
    gemeldet, wo ein sauberes Ueberspringen richtig gewesen waere.

    `find_spec` importiert nicht, es sucht nur — die Kosten sind ein
    Dateisystemblick, nicht das Laden der Bibliothek.

    Was diese Funktion **nicht** beantwortet: ob das Laden dieser Dateien auch
    gelingt. Beschädigte Gewichte bestehen sie anstandslos. Wer den tatsächlich
    einsatzbereiten Zustand braucht, fragt ``is_ready``.
    """
    from importlib.util import find_spec

    path = model_path()
    if not ((path / GEWICHTE).is_file() and (path / ZERLEGER).is_file()):
        return False
    try:
        return find_spec("onnxruntime") is not None and find_spec("tokenizers") is not None
    except (ImportError, ValueError):
        return False


def _fehlschlag_gilt_noch() -> bool:
    """Ist der letzte Fehlschlag jung genug, um einen neuen Versuch zu sparen?

    Dieselbe Frist beantwortet zwei Fragen: ob ``_load`` es noch einmal
    probiert und was ``is_ready`` meldet. Zwei Fristen wären zwei Wahrheiten
    über denselben Zustand.
    """
    if _letzter_fehlschlag is None:
        return False
    return (time.monotonic() - _letzter_fehlschlag) < NEUVERSUCH_NACH_SEKUNDEN


def rueckfall(db: Session | None = None) -> str | None:
    """Der gewählte Rückfallanbieter, oder ``None``. Standard: keiner."""
    from services.panel_settings_service import PanelSettingsService

    wert = PanelSettingsService.get(RUECKFALL_SCHLUESSEL, "", db=db).strip().lower()
    if not wert:
        alt = PanelSettingsService.get(_ALTER_SCHLUESSEL, "false", db=db)
        wert = "google" if alt.strip().lower() == "true" else "off"
    return wert if wert in RUECKFALL_MODELLE else None


def set_rueckfall(anbieter: str | None, db: Session) -> str | None:
    """Wählt den Rückfallanbieter; gespeichert wird mit dem Commit des Aufrufers.

    ``None`` schaltet den Rückfall ab. Ein unbekannter Anbieter ist ein
    ``ValueError`` — lieber abgelehnt als still als „aus" gespeichert.
    """
    from services.panel_settings_service import PanelSettingsService

    if anbieter is not None and anbieter not in RUECKFALL_MODELLE:
        raise ValueError(f"unbekannter Rückfallanbieter: {anbieter}")
    PanelSettingsService.set(RUECKFALL_SCHLUESSEL, anbieter or "off", db=db)
    if anbieter is None:
        PanelSettingsService.set(MODE_SCHLUESSEL, "local_only", db=db)
    else:
        PanelSettingsService.set(MODE_SCHLUESSEL, "local_first", db=db)
    return anbieter


def konfiguration(db: Session | None = None) -> dict[str, Any]:
    """Liefert den aktuellen Embedding-Modus samt optionalem Anbieter und Modell."""
    from services.panel_settings_service import PanelSettingsService

    alt_fallback = rueckfall(db)
    raw_mode = PanelSettingsService.get(MODE_SCHLUESSEL, "", db=db).strip().lower()
    if raw_mode in EMBEDDING_MODI:
        mode = raw_mode
    else:
        mode = "local_first" if alt_fallback is not None else "local_only"

    raw_pid = PanelSettingsService.get(PROVIDER_ID_SCHLUESSEL, "", db=db).strip()
    provider_id: int | None = None
    if raw_pid:
        try:
            parsed = int(raw_pid)
            if parsed > 0:
                provider_id = parsed
        except ValueError:
            provider_id = None

    raw_model = PanelSettingsService.get(MODELL_SCHLUESSEL, "", db=db).strip()
    model = raw_model or None

    return {
        "mode": mode,
        "provider_id": provider_id,
        "model": model,
        "fallback": alt_fallback or "off",
    }


def set_konfiguration(
    db: Session,
    *,
    mode: str,
    provider_id: int | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Speichert Modus, Provider-ID und konkretes Embedding-Modell."""
    from services.panel_settings_service import PanelSettingsService

    if mode not in EMBEDDING_MODI:
        raise ValueError(f"Unbekannter Embedding-Modus: {mode}")
    PanelSettingsService.set(MODE_SCHLUESSEL, mode, db=db)
    PanelSettingsService.set(
        PROVIDER_ID_SCHLUESSEL, str(provider_id) if provider_id else "", db=db
    )
    clean_model = (model or "").strip()
    PanelSettingsService.set(MODELL_SCHLUESSEL, clean_model, db=db)
    # Alt-Schluessel konsistent nachziehen, damit aeltere Aufrufer synchron bleiben.
    if mode == "local_only":
        PanelSettingsService.set(RUECKFALL_SCHLUESSEL, "off", db=db)
    elif provider_id:
        from models import AiProvider

        prov = db.get(AiProvider, provider_id)
        if prov is not None and prov.provider_kind in RUECKFALL_MODELLE:
            PanelSettingsService.set(RUECKFALL_SCHLUESSEL, prov.provider_kind, db=db)
    return konfiguration(db)


def verfuegbare_anbieter(db: Session) -> list[dict[str, Any]]:
    """Alle aktivierten, embedding-faehigen Provider (inkl. OpenRouter, Mistral, Custom)."""
    from models import AiProvider

    rows = (
        db.query(AiProvider)
        .filter(
            AiProvider.enabled.is_(True),
            AiProvider.provider_kind.in_(EMBEDDING_FAEHIGE_ARTEN),
        )
        .order_by(AiProvider.id.asc())
        .all()
    )
    ergebnis: list[dict[str, Any]] = []
    for row in rows:
        if row.provider_kind != "custom" and row.operator_api_key_encrypted is None:
            continue
        ergebnis.append({
            "id": int(row.id),
            "name": str(row.name or row.provider_kind),
            "provider_kind": str(row.provider_kind),
        })
    return ergebnis


def lokal_bereit() -> bool:
    """Kann das lokale Modell gerade rechnen? Ohne es zu laden.

    Der lokale Teil von `is_ready`, einzeln gefragt von der Einstellungsseite:
    dort entscheidet er, ob der Google-Schalter überhaupt etwas bewirkt.
    """
    if _model is not None:
        return True
    if _fehlschlag_gilt_noch():
        return False
    return is_available()


def is_ready() -> bool:
    """Kann die Bedeutungssuche gerade rechnen? Einschließlich Ladefehlern."""
    try:
        from database import SessionLocal

        with SessionLocal() as db:
            cfg = konfiguration(db)
            if cfg["mode"] == "provider_only":
                return _rueckfall_zugang(db) is not None
            if lokal_bereit():
                return True
            if cfg["mode"] == "local_only":
                return False
            return _rueckfall_zugang(db) is not None
    except Exception:
        return lokal_bereit()


def _load():
    """Laedt das Modell; ein Fehlschlag gilt, bis die Frist abgelaufen ist.

    Das Laden dauert rund fuenf Sekunden. Ohne den Merker wuerde jede Anfrage
    es erneut versuchen — bei einem defekten Modellverzeichnis waere das ein
    Timeout je Chatnachricht statt einer einzelnen Warnung. Ohne Frist am
    Merker wäre es das andere Extrem, und das war der Zustand bis eben: ein
    einziger schlechter Moment — halb entpackte Gewichte, kurzzeitig zu wenig
    Speicher — schaltete die Bedeutungssuche bis zum Prozess-Neustart ab.
    """
    global _model, _letzter_fehlschlag
    if _model is not None:
        return _model
    with _lock:
        if _model is not None or _fehlschlag_gilt_noch():
            return _model
        path = model_path()
        if not is_available():
            logger.warning(
                "AI-Embeddingmodell fehlt unter %s — Gedaechtnissuche laeuft ohne Vektoren", path
            )
            _letzter_fehlschlag = time.monotonic()
            return None
        try:
            _model = _Modell(path)
            _letzter_fehlschlag = None
            logger.info("AI-Embeddingmodell geladen: %s", path)
        except Exception as exc:
            # Beschaedigte Gewichte, fehlende Bibliothek, zu wenig Speicher:
            # alles Gruende, ohne Vektoren weiterzumachen statt abzustuerzen.
            logger.warning(
                "AI-Embeddingmodell konnte nicht geladen werden (%s) — "
                "Gedaechtnissuche laeuft ohne Vektoren", type(exc).__name__,
            )
            _letzter_fehlschlag = time.monotonic()
            return None
    return _model


class _Modell:
    """Das lokale Satzmodell: Zerleger, ONNX-Sitzung, Mittelung.

    Gemittelt wird über die Tokens ohne Füllzeichen — so ist das Modell
    trainiert (`1_Pooling` im Modell-Repository). Normalisiert wird erst in
    `encode`, für beide Quellen gleich.
    """

    #: Wie viele Texte eine Rechnung zusammen nimmt. Begrenzt den Speicher,
    #: wenn der Takt tausend Erinnerungen auf einmal nachrechnet.
    STAPEL = 32

    def __init__(self, path: Path) -> None:
        import onnxruntime
        from tokenizers import Tokenizer

        zerleger = Tokenizer.from_file(str(path / ZERLEGER))
        zerleger.enable_truncation(MAX_TOKENS)
        if zerleger.padding is None:
            zerleger.enable_padding()
        optionen = onnxruntime.SessionOptions()
        optionen.intra_op_num_threads = THREADS
        optionen.inter_op_num_threads = 1
        self._sitzung = onnxruntime.InferenceSession(
            str(path / GEWICHTE), optionen, providers=["CPUExecutionProvider"]
        )
        self._eingaenge = {e.name for e in self._sitzung.get_inputs()}
        self._zerleger = zerleger

    def encode(self, texts: list[str]):
        import numpy as np

        teile = []
        for anfang in range(0, len(texts), self.STAPEL):
            zerlegt = self._zerleger.encode_batch(texts[anfang:anfang + self.STAPEL])
            ids = np.array([z.ids for z in zerlegt], dtype=np.int64)
            maske = np.array([z.attention_mask for z in zerlegt], dtype=np.int64)
            eingabe = {"input_ids": ids, "attention_mask": maske}
            if "token_type_ids" in self._eingaenge:
                eingabe["token_type_ids"] = np.zeros_like(ids)
            tokens = self._sitzung.run(None, eingabe)[0]
            gewicht = maske[..., None].astype(np.float32)
            teile.append((tokens * gewicht).sum(axis=1) / np.maximum(gewicht.sum(axis=1), 1.0))
        return np.vstack(teile)


def encode_ueber_anbieter(
    texts: list[str],
    *,
    api_key: str,
    base_url: str,
    model: str,
    client: Any | None = None,
) -> list[list[float]] | None:
    """Berechnet normalisierte Vektoren in `EMBEDDING_DIMENSIONS` über `/embeddings`.

    Google AI Studio und OpenAI sprechen hier dieselbe Form; der Unterschied
    liegt allein in ``base_url`` und ``model``.
    """
    if not texts:
        return []
    clean_model = model[len("models/"):] if model.startswith("models/") else model
    try:
        import httpx
        import numpy as np

        url = f"{base_url.rstrip('/')}/embeddings"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: dict[str, Any] = {
            "model": clean_model,
            "input": texts,
            "dimensions": EMBEDDING_DIMENSIONS,
        }

        def _send(c: Any, body: dict[str, Any]) -> Any:
            return c.post(url, headers=headers, json=body, timeout=30.0)

        if client is not None:
            resp = _send(client, payload)
            if resp.status_code == 400 and "dimension" in (resp.text or "").lower():
                body_no_dim = {"model": clean_model, "input": texts}
                resp = _send(client, body_no_dim)
        else:
            with httpx.Client() as temp_c:
                resp = _send(temp_c, payload)
                if resp.status_code == 400 and "dimension" in (resp.text or "").lower():
                    body_no_dim = {"model": clean_model, "input": texts}
                    resp = _send(temp_c, body_no_dim)

        if resp.status_code != 200:
            logger.warning(
                "Embedding-Rückfall fehlgeschlagen: model=%s status=%s body=%s",
                clean_model,
                resp.status_code,
                resp.text[:200],
            )
            return None

        data = resp.json().get("data", [])
        if not isinstance(data, list) or len(data) != len(texts):
            return None
        indices = [item.get("index") if isinstance(item, dict) else None for item in data]
        if any(type(index) is not int for index in indices) or set(indices) != set(range(len(texts))):
            return None
        data = sorted(data, key=lambda item: item["index"])
        raw_vectors = []
        for item in data:
            vec = item.get("embedding", [])
            vec = vec[:EMBEDDING_DIMENSIONS]
            if len(vec) < EMBEDDING_DIMENSIONS:
                vec = vec + [0.0] * (EMBEDDING_DIMENSIONS - len(vec))
            raw_vectors.append(vec)

        if not raw_vectors:
            return None

        matrix = np.asarray(raw_vectors, dtype="float32")
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (matrix / norms).astype("float32").tolist()
    except Exception as exc:
        logger.warning("Embedding-Rückfall fehlgeschlagen: error=%s", type(exc).__name__)
        return None


def _aktiver_zugang(db: Session, anbieter: str):
    """Der erste aktive Zugang dieses Anbieters mit Betreiberschlüssel, oder ``None``."""
    from models import AiProvider

    return (
        db.query(AiProvider)
        .filter(
            AiProvider.provider_kind == anbieter,
            AiProvider.enabled.is_(True),
            AiProvider.operator_api_key_encrypted.isnot(None),
        )
        .first()
    )


def zugaenge_mit_schluessel(db: Session) -> list[str]:
    """Welche Rückfallanbieter einen aktiven Zugang mit Schlüssel haben."""
    return [anbieter for anbieter in RUECKFALL_MODELLE if _aktiver_zugang(db, anbieter)]


def _zugang(db: Session, anbieter: str) -> tuple[str, str, str] | None:
    """Schlüssel, Adresse und Einbettungsmodell eines Rückfallanbieters, oder ``None``.

    Das Modell kommt aus dem Zugang, wenn dort ein Einbettungsmodell eingetragen
    ist, sonst aus `RUECKFALL_MODELLE`. Die Adresse steht in der Anbieterdatei
    (`ai_provider_registry`), nicht beim Betreiber.
    """
    from services import ai_provider_registry, ai_provider_service

    zugang = _aktiver_zugang(db, anbieter)
    if zugang is None:
        return None
    key = ai_provider_service.resolve_api_key(db, zugang, 0)
    if not key:
        return None
    modell = RUECKFALL_MODELLE[anbieter]
    if zugang.default_model and "embedding" in zugang.default_model.lower():
        modell = zugang.default_model
    return key, ai_provider_registry.anbieter(anbieter).base_url, modell


def _tag(anbieter: str, modell: str) -> str:
    """Die Kennung eines Rückfallvektors: Anbieter plus gerechnetes Modell.

    Das Modell steht mit darin, weil `text-embedding-004` und
    `text-embedding-3-small` ebenso wenig in einen Raum gehören wie das lokale
    Modell und Google. ``models/`` fällt weg wie in `encode_ueber_anbieter`, damit dieselbe
    Wahl dieselbe Kennung ergibt, gleich wie der Betreiber sie geschrieben hat.
    """
    if modell.startswith("models/"):
        modell = modell[len("models/"):]
    return f"{anbieter}:{modell}"[:_TAG_MAX]


def _anbieter_base_url(zugang: Any) -> str:
    """Loest die OpenAI-kompatible Basis-URL fuer `/embeddings` auf."""
    from services import ai_provider_registry

    custom_url = (getattr(zugang, "base_url", None) or "").strip()
    if custom_url:
        return custom_url.rstrip("/")
    kind = str(getattr(zugang, "provider_kind", "") or "")
    if kind == "openrouter":
        return "https://openrouter.ai/api/v1"
    if kind == "google":
        return "https://generativelanguage.googleapis.com/v1beta/openai"
    if kind == "mistral":
        return "https://api.mistral.ai/v1"
    if kind == "openai":
        return "https://api.openai.com/v1"
    info = ai_provider_registry.anbieter(kind)
    return (getattr(info, "base_url", "") or "").rstrip("/")


def _zugang_aus_id(db: Session, provider_id: int, model: str | None) -> tuple[str, str, str, str] | None:
    """Laedt einen explizit gewaehlten Embedding-Provider samt gewaehltem Modell."""
    from models import AiProvider
    from services import ai_provider_service

    zugang = db.get(AiProvider, provider_id)
    if zugang is None or not zugang.enabled:
        return None
    kind = str(zugang.provider_kind or "")
    if kind not in EMBEDDING_FAEHIGE_ARTEN:
        return None
    key = ai_provider_service.resolve_api_key(db, zugang, 0) or ""
    if not key and kind != "custom":
        return None
    base_url = _anbieter_base_url(zugang)
    if not base_url:
        return None
    eff_model = (model or "").strip()
    if not eff_model:
        if zugang.default_model and "embed" in zugang.default_model.lower():
            eff_model = zugang.default_model.strip()
        elif kind in RUECKFALL_MODELLE:
            eff_model = RUECKFALL_MODELLE[kind]
    if not eff_model:
        return None
    return kind, key, base_url, eff_model


def _rueckfall_zugang(db: Session | None) -> tuple[str, str, str, str] | None:
    """Anbieter, Schlüssel, Adresse und Modell des gewählten Anbieters, oder ``None``."""
    def _aufloesen(s: Session) -> tuple[str, str, str, str] | None:
        cfg = konfiguration(s)
        if cfg["mode"] == "local_only":
            return None
        if cfg["provider_id"] is not None:
            return _zugang_aus_id(s, int(cfg["provider_id"]), cfg["model"])
        anbieter = rueckfall(s)
        if anbieter is None:
            return None
        zugang = _zugang(s, anbieter)
        return None if zugang is None else (anbieter, *zugang)

    try:
        if db is not None:
            return _aufloesen(db)
        from database import SessionLocal

        with SessionLocal() as eigene:
            return _aufloesen(eigene)
    except Exception:
        return None


def aktives_modell(*, db: Session | None = None) -> str | None:
    """Die Kennung, die `encode` jetzt liefern würde, ohne etwas zu rechnen."""
    try:
        cfg = konfiguration(db)
    except Exception:
        cfg = {"mode": "local_first"}
    if cfg["mode"] == "provider_only":
        zugang = _rueckfall_zugang(db)
        return None if zugang is None else _tag(zugang[0], zugang[3])
    if _load() is not None:
        return MODEL_TAG
    if cfg["mode"] == "local_only":
        return None
    zugang = _rueckfall_zugang(db)
    return None if zugang is None else _tag(zugang[0], zugang[3])


_EMBED_CACHE_MAX = 128
_EMBED_CACHE_TTL_SECONDS = 60.0
_EMBED_CACHE_BATCH_LIMIT = 16
_embed_cache_lock = threading.Lock()
_embed_cache: "OrderedDict[tuple[str, str], tuple[float, list[float]]]" = OrderedDict()


def embedding_cache_leeren_fuer_tests() -> None:
    """Leert den Query-Embedding-LRU-Cache (fuer Tests)."""
    with _embed_cache_lock:
        _embed_cache.clear()


def _cache_get(modell_tag: str, text_hash: str, now: float) -> list[float] | None:
    key = (modell_tag, text_hash)
    with _embed_cache_lock:
        entry = _embed_cache.get(key)
        if entry is None:
            return None
        created_at, vec = entry
        if (now - created_at) > _EMBED_CACHE_TTL_SECONDS:
            _embed_cache.pop(key, None)
            return None
        _embed_cache.move_to_end(key)
        return list(vec)


def _cache_put(modell_tag: str, text_hash: str, vec: list[float], now: float) -> None:
    key = (modell_tag, text_hash)
    with _embed_cache_lock:
        _embed_cache[key] = (now, list(vec))
        _embed_cache.move_to_end(key)
        while len(_embed_cache) > _EMBED_CACHE_MAX:
            _embed_cache.popitem(last=False)


def encode(
    texts: list[str], *, db: Session | None = None, nur_lokal: bool = False
) -> Kodierung | None:
    """Wandelt Texte in normalisierte Vektoren um, oder ``None`` ohne Modell.

    Zurück kommt eine `Kodierung`: die Vektoren **und** die Kennung des
    Modells, das sie gerechnet hat — lokal `MODEL_TAG`, im Rückfall
    `<anbieter>:<modell>`. Nur ein Vergleich zwischen gleichen Kennungen hat
    eine Bedeutung.

    Normalisiert wird hier, damit die Aehnlichkeit spaeter ein reines
    Skalarprodukt ist — der Aufrufer muss nichts ueber Vektorlaengen wissen.

    ``db`` ist die Sitzung des Aufrufers. Gebraucht wird sie nur für den
    Rückfall, und wer mitten in einer Schreibarbeit rechnet, muss sie
    mitgeben. Eine zweite, eigene Sitzung liegt in der Testsuite auf derselben
    Verbindung (`StaticPool`), und ihr Schließen rollt die offene Arbeit des
    Aufrufers zurück: `learn_skill` legte das persönliche Team an, der Rückfall
    schloss seine Sitzung, und der Skill zeigte danach auf ein Team, das es
    nicht mehr gab — gemeldet als „parallel geändert". Nur wer keine Sitzung hat
    (Absichtserkennung, Werkzeugauswahl), bekommt hier eine eigene, kurze.

    ``nur_lokal`` schließt den Rückfall aus, auch wenn er gewählt ist.
    Für Aufrufer, die nicht auf das Netz warten dürfen: die Absichtserkennung
    der Stimme rechnet synchron in der Ereignisschleife, je Teiltranskript.
    """
    if not texts:
        return Kodierung([], MODEL_TAG)
    cfg = konfiguration(db) if (db is not None and not nur_lokal) else {"mode": "local_first"}
    model = None if (not nur_lokal and cfg["mode"] == "provider_only") else _load()
    zugang: tuple[str, str, str, str] | None = None
    if model is not None:
        modell_tag = MODEL_TAG
    else:
        if nur_lokal or cfg["mode"] == "local_only":
            return None
        zugang = _rueckfall_zugang(db)
        if zugang is None:
            return None
        anbieter, _key, _base_url, modell = zugang
        modell_tag = _tag(anbieter, modell)

    use_cache = len(texts) <= _EMBED_CACHE_BATCH_LIMIT
    now = time.monotonic()
    hashes: list[str] = []
    cached_vectors: list[list[float] | None] = []
    missing_indices: list[int] = []
    if use_cache:
        for idx, text in enumerate(texts):
            th = hashlib.sha256(text.encode("utf-8")).hexdigest()
            hashes.append(th)
            hit = _cache_get(modell_tag, th, now)
            cached_vectors.append(hit)
            if hit is None:
                missing_indices.append(idx)
        if not missing_indices:
            return Kodierung([v for v in cached_vectors if v is not None], modell_tag)
        texts_to_compute = [texts[idx] for idx in missing_indices]
    else:
        texts_to_compute = texts

    computed: list[list[float]] | None = None
    if model is None:
        assert zugang is not None
        _anbieter, key, base_url, modell = zugang
        computed = encode_ueber_anbieter(
            texts_to_compute, api_key=key, base_url=base_url, model=modell
        )
    else:
        try:
            import numpy as np

            vectors = model.encode(texts_to_compute)
            norms = np.linalg.norm(vectors, axis=1, keepdims=True)
            # Ein Nullvektor entsteht bei reinem Sonderzeichentext. Ohne diesen
            # Schutz waere das Ergebnis NaN und jede Aehnlichkeit unbrauchbar.
            norms[norms == 0] = 1.0
            computed = (vectors / norms).astype("float32").tolist()
        except Exception as exc:
            logger.warning("AI-Embedding fehlgeschlagen error=%s", type(exc).__name__)
            computed = None

    if computed is None or len(computed) != len(texts_to_compute):
        return None

    if not use_cache:
        return Kodierung(computed, modell_tag)

    now_store = time.monotonic()
    for pos, orig_idx in enumerate(missing_indices):
        vec = computed[pos]
        cached_vectors[orig_idx] = vec
        _cache_put(modell_tag, hashes[orig_idx], vec, now_store)
    return Kodierung([v for v in cached_vectors if v is not None], modell_tag)


def vektor_zu_bytes(vektor: Sequence[float]) -> bytes:
    """Packt einen Vektor in die Form, in der er gespeichert wird.

    **Warum nicht als JSON.** Gemessen am 19.08.2026 an 5.000 Einträgen:
    dieselben Zahlen als Text zu lesen kostet 381 ms und 26,7 MB aus der
    Datenbank, als float32-Bytes 4 ms und 5,1 MB. Das war über die Hälfte
    der gesamten Rechenzeit eines Chatabrufs — für einen reinen
    Formatwechsel. Die Zahlen kommen ohnehin aus einem float32-Modell; JSON
    schrieb sie nur als Ziffernfolge aus und musste sie Ziffer für Ziffer
    zurückrechnen.

    Die Form auf der Platte ist `EMBEDDING_DIMENSIONS` native ``float`` hintereinander, ohne
    Rahmen und ohne Kopf. Auf jeder Plattform, auf der MSM läuft (x86-64,
    ARM64), sind das vier Bytes je Zahl in Little-Endian; ein Umzug der
    Datenbank auf eine Maschine mit anderer Byte-Reihenfolge oder anderer
    ``float``-Breite wäre ein Bruch. Was danach herauskäme, ist aber nicht
    lautlos falsch: eine andere Breite scheitert an der Längenprüfung in
    `bytes_zu_vektor`, und die Zeile gilt dann als vektorlos statt als
    unähnlich. Eine Umrechnung dafür vorzuhalten wäre Aufwand für eine
    Plattform, die es hier nicht gibt.
    """
    return array("f", vektor).tobytes()


def bytes_zu_vektor(roh: bytes | None) -> Sequence[float] | None:
    """Liest einen gespeicherten Vektor, oder ``None``, wenn er nicht taugt.

    ``array`` aus der Standardbibliothek und nicht numpy: das Ergebnis ist
    eine gewöhnliche Zahlenfolge und bleibt damit dieselbe Währung, die
    `encode` liefert — kein Aufrufer muss etwas über Arrays wissen. Schnell
    ist es trotzdem, weil `similarity` den Puffer direkt übernimmt: gemessen
    3,3 ms für 5.000 Vektoren, gegen 30 ms mit ``struct.unpack`` und 381 ms
    mit JSON.

    Eine Länge, die nicht zu `EMBEDDING_BYTES` passt, gilt als beschädigt
    und damit als *fehlend*. Sie klaglos zu lesen hieße, drei Zahlen gegen
    384 zu vergleichen — das schlüge dann irgendwo weit weg von der Ursache
    fehl, statt hier einen Eintrag ohne Bedeutungsanteil zu ergeben. Dasselbe
    gilt für einen Vektor aus einem früheren Modell mit anderer Länge.
    """
    if not roh or len(roh) != EMBEDDING_BYTES:
        return None
    werte = array("f")
    werte.frombytes(roh)
    return werte


def similarity(
    query_vector: Sequence[float], vectors: list[Sequence[float]]
) -> list[float]:
    """Kosinus-Aehnlichkeit gegen bereits normalisierte Vektoren.

    Bei hoechstens einigen hundert Eintraegen ist das ein Skalarprodukt in
    Millisekunden. Ein Vektorindex wie pgvector lohnt sich ab etwa zehntausend
    Eintraegen — und haette hier einen Wechsel des Postgres-Images fuer jede
    Installation bedeutet.
    """
    if not vectors or not query_vector:
        return []
    try:
        import numpy as np

        matrix = np.asarray(vectors, dtype="float32")
        query = np.asarray(query_vector, dtype="float32")
        return matrix.dot(query).tolist()
    except Exception as exc:
        logger.warning("AI-Aehnlichkeit fehlgeschlagen error=%s", type(exc).__name__)
        return []


def reset_for_tests() -> None:
    """Vergisst den geladenen Zustand. Nur fuer Tests."""
    global _model, _letzter_fehlschlag
    with _lock:
        _model = None
        _letzter_fehlschlag = None
    embedding_cache_leeren_fuer_tests()
