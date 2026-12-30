"""API-Verträge für rollenbasierte KI-Kontingente."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, SecretStr

from services.ai_limit_service import (
    DICTATION_MINUTES_LIMIT_MAX,
    KONTEXT_DECKEL_MAX,
    KONTEXT_DECKEL_MIN,
    MAX_ATTACHMENT_STORAGE_MB_MAX,
    MAX_MEMORY_ENTRIES_MAX,
    MAX_REASONING_EFFORT_MAX,
    REALTIME_MINUTES_LIMIT_MAX,
    TOKEN_LIMIT_MAX,
)


TokenLimit = Annotated[int | None, Field(ge=0, le=TOKEN_LIMIT_MAX)]
RealtimeMinutesLimit = Annotated[int | None, Field(ge=0, le=REALTIME_MINUTES_LIMIT_MAX)]
DictationMinutesLimit = Annotated[int | None, Field(ge=0, le=DICTATION_MINUTES_LIMIT_MAX)]
#: Denktiefe als Rang: 0 = gar nicht, 1 = minimal … 6 = max. ``None`` heißt
#: unbegrenzt — dieselbe Bedeutung wie bei den Kontingenten darüber.
ReasoningLimit = Annotated[int | None, Field(ge=0, le=MAX_REASONING_EFFORT_MAX)]
#: Memory-Einträge je Bereich. ``None`` heißt unbegrenzt, wie bei den
#: Kontingenten darüber. Die Obergrenze für eine *Zahl* ist keine Willkür und
#: liegt deutlich unter den Kontingenten — warum, steht bei
#: ``ai_limit_service.MAX_MEMORY_ENTRIES_MAX``.
MemoryLimit = Annotated[int | None, Field(ge=0, le=MAX_MEMORY_ENTRIES_MAX)]
AttachmentStorageLimit = Annotated[int | None, Field(ge=0, le=MAX_ATTACHMENT_STORAGE_MB_MAX)]
#: Anfragedeckel je Rolle. Anders als die Felder darüber heißt ``None`` hier
#: „nichts hinterlegt“ und nicht „unbegrenzt“: dann gilt
#: ``ai_context_window.ANFRAGE_DECKEL_TOKENS``. Die Untergrenze ist kein
#: Geschmack — darunter füllt der Systemprompt den Großteil des Budgets, und der
#: Verlauf würde dauerhaft abgeschnitten statt gefaltet.
ContextCeiling = Annotated[int | None, Field(ge=KONTEXT_DECKEL_MIN, le=KONTEXT_DECKEL_MAX)]


class AiLimitsBase(BaseModel):
    """Vollständiges Limit-Set; ``None`` bedeutet in jedem Feld explizit
    unbegrenzt."""

    five_hour_token_limit: TokenLimit = None
    daily_token_limit: TokenLimit
    weekly_token_limit: TokenLimit
    monthly_token_limit: TokenLimit
    monthly_realtime_minutes_limit: RealtimeMinutesLimit = None
    monthly_dictation_minutes_limit: DictationMinutesLimit = None
    # Kein Kontingent, sondern eine Obergrenze. Steht trotzdem hier, weil der
    # Betreiber sie an derselben Stelle setzt und dieselbe Auflösung über
    # mehrere Rollen gilt.
    max_reasoning_effort: ReasoningLimit = None
    # Ebenfalls kein Kontingent, sondern ein Vorrat: wieviele Memory-Einträge
    # ein Bereich fasst. Der Default steht hier aus demselben Grund wie eine
    # Zeile darüber — ``set_role_limit`` verlangt *alle* ``LIMIT_FIELDS``, also
    # muss auch ein Aufrufer ohne dieses Feld ein vollständiges Set liefern.
    max_memory_entries: MemoryLimit = None
    # Maximaler Speicherplatz für KI-Dateianhänge in MB.
    max_attachment_storage_mb: AttachmentStorageLimit = None


class RoleAiModelAccessItem(BaseModel):
    """Modell-Zugriffsdefinition für genau einen Provider."""

    provider_id: int
    allow_all: bool = True
    allowed_models: list[str] = Field(default_factory=list)


class RoleAiModelAccessResponse(RoleAiModelAccessItem):
    """Provider-Modellfreigabe mit Name zur UI-Darstellung."""

    provider_name: str | None = None


class AiRoleLimitsUpdate(AiLimitsBase):
    """Ersetzt die KI-Limits genau einer Rolle."""

    allow_all_models: bool | None = None
    router_only: bool | None = None
    soft_cap_downgrade: bool | None = None
    model_access: list[RoleAiModelAccessItem] | None = None
    # Steht bewusst nicht in ``AiLimitsBase``: dort heißt ``None`` in jedem Feld
    # „unbegrenzt“, hier heißt es „Standard“. Fehlt das Feld im Rumpf, bleibt
    # der gespeicherte Wert stehen (siehe Router).
    max_context_tokens: ContextCeiling = None


class AiRoleLimitsResponse(AiLimitsBase):
    """Konfiguration einer Rolle inklusive UI-Metadaten."""

    role_id: int
    role_name: str
    configured: bool
    allow_all_models: bool = True
    router_only: bool = False
    soft_cap_downgrade: bool = False
    model_access: list[RoleAiModelAccessResponse] = Field(default_factory=list)
    updated_at: datetime | None = None
    max_context_tokens: ContextCeiling = None


class EffectiveAiLimitsResponse(AiLimitsBase):
    """Backendseitig aufgelöste Grenzen des aktuellen Benutzers."""

    role_ids: list[int] = Field(default_factory=list)
    router_only: bool = False
    soft_cap_downgrade: bool = False


class AiWebSearchKeyUpdate(BaseModel):
    """Suchschluessel, SearXNG-URL und KI-Schalter setzen oder entfernen."""

    api_key: SecretStr | None = Field(default=None, max_length=512)
    searxng_url: str | None = Field(default=None, max_length=512)
    ai_enabled: bool | None = None
    external_apis_on_custom: bool | None = None


class AiWebSearchStatus(BaseModel):
    """Zustand der zentralen Maunting-Search- und KI-Websuch-Konfiguration."""

    configured: bool
    search_engine_configured: bool = False
    ai_enabled: bool = True
    has_api_key: bool = False
    external_apis_on_custom: bool = False
    searxng_url: str | None = None
    default_searxng_url: str = "http://127.0.0.1:8888"
    is_default_searxng: bool = True
    custom_searxng_url: str | None = None
    sidecar_running: bool = False


class AiSatelliteCredentialsUpdate(BaseModel):
    """Zugangsdaten für Copernicus Data Space Ecosystem (CDSE)."""

    client_id: SecretStr | None = Field(default=None, max_length=256)
    client_secret: SecretStr | None = Field(default=None, max_length=512)


class AiSatelliteStatus(BaseModel):
    """Nur der Zustand — Zugangsdaten verlassen das Backend nie."""

    configured: bool


class AiMapTilerKeyUpdate(BaseModel):
    """Browser-Key fuer eine optional hochaufgeloeste Kartenansicht."""

    api_key: SecretStr | None = Field(default=None, max_length=512)


class AiMapTilerStatus(BaseModel):
    configured: bool


class AiMapTilerMapConfig(BaseModel):
    configured: bool
    style_url: str | None = None


class AiTomTomKeyUpdate(BaseModel):
    """Operator-Schluessel fuer den rein lesenden TomTom-Verkehrsdienst."""

    api_key: SecretStr | None = Field(default=None, max_length=512)


class AiTomTomStatus(BaseModel):
    configured: bool
    traffic_status: Literal["available", "not_configured", "unavailable"] | None = None
    reason: Literal[
        "invalid_key", "traffic_not_enabled", "no_coverage", "rate_limited",
        "network_error", "provider_error", "invalid_response",
    ] | None = None


class AiLearningPolicyUpdate(BaseModel):
    """Wie die KI global gueltige Skills anlegen darf.

    ``off`` = nur der Betreiber. ``review`` = Personal sofort, Kunden in die
    Warteschlange. ``instant`` = jedes Gespraech wirkt sofort panelweit.
    """

    policy: Literal["off", "review", "instant"]


class AiContextPolicyUpdate(BaseModel):
    """Ab wieviel Prozent des Kontextfensters zusammengefasst wird.

    Die Grenzen stehen auch im Service (`ai_context_window.set_schwelle_prozent`)
    und sind dort die verbindlichen. Hier wiederholt, damit ein Tippfehler eine
    422 mit Feldbezug ergibt statt einer Fehlermeldung ohne Ort.
    """

    compaction_percent: int = Field(ge=50, le=95)


class AiContextPolicyStatus(BaseModel):
    compaction_percent: int
    #: Die zulaessigen Grenzen, damit die Oberflaeche sie nicht selbst kennen
    #: muss. Unter 50 % faltet der Chat staendig und verliert mehr Verlauf, als
    #: er Kosten spart; ueber 95 % bleibt kein Platz mehr fuer die Antwort und
    #: fuer die Anfrage, die das Falten ausloest.
    min_percent: int
    max_percent: int
    #: Ob die Bedeutungssuche des Gedächtnisses gerade rechnen kann
    #: (``ai_embedding_service.is_ready``). Nur eine Anzeige, nichts zum
    #: Einstellen: das lokale Modell kommt mit dem Update, nicht über die API.
    #:
    #: Steht in dieser Antwort statt in einer eigenen, weil sie dieselbe Frage
    #: beantwortet — wie MSM mit dem Kontext einer Anfrage umgeht — und weil
    #: eine zweite Route für ein einzelnes Ja/Nein reine Fläche wäre. Fehlt oder
    #: bricht das Modell, arbeitet das Gedächtnis ohne Vektoren weiter
    #: (Wortabgleich, Nutzung, Aktualität), findet aber über Sprachgrenzen
    #: hinweg nichts mehr. Sichtbar war das bisher allein als eine Warnzeile im
    #: Log beim ersten Ladeversuch.
    memory_search_ready: bool


#: Die Rückfallanbieter der Bedeutungssuche. Dieselbe Liste wie
#: `ai_embedding_service.RUECKFALL_MODELLE`, plus "off".
MemorySearchFallback = Literal["off", "google", "openai"]


MemorySearchMode = Literal["local_first", "local_only", "provider_only"]


class AiEmbeddingProviderOption(BaseModel):
    id: int
    name: str
    provider_kind: str


class AiMemorySearchUpdate(BaseModel):
    fallback: MemorySearchFallback | None = None
    mode: MemorySearchMode | None = None
    provider_id: int | None = None
    model: str | None = Field(default=None, max_length=200)


class AiMemorySearchStatus(BaseModel):
    """Womit die Bedeutungssuche rechnet — und ob sie das Haus verlassen darf."""

    fallback: MemorySearchFallback
    available: list[Literal["google", "openai"]]
    local_ready: bool
    ready: bool
    mode: MemorySearchMode = "local_only"
    provider_id: int | None = None
    model: str | None = None
    active_model: str | None = None
    providers: list[AiEmbeddingProviderOption] = Field(default_factory=list)


from services import ai_worker_limits


class AiWorkerPolicyUpdate(BaseModel):
    """Die zentralen Betreiber-Deckel fuer Worker, Agenten-Loops und Autonomie."""

    max_parallel_workers: int = Field(ge=ai_worker_limits.MIN_WORKER, le=ai_worker_limits.MAX_WORKER)
    rounds_per_worker: int = Field(ge=ai_worker_limits.MIN_RUNDEN, le=ai_worker_limits.MAX_RUNDEN)
    read_rounds_per_run: int | None = Field(default=None, ge=ai_worker_limits.MIN_LESERUNDEN, le=ai_worker_limits.MAX_LESERUNDEN)
    write_rounds_per_run: int | None = Field(default=None, ge=ai_worker_limits.MIN_SCHREIBRUNDEN, le=ai_worker_limits.MAX_SCHREIBRUNDEN)
    max_same_tool_calls: int | None = Field(default=None, ge=ai_worker_limits.MIN_GLEICHE_AUFRUFE, le=ai_worker_limits.MAX_GLEICHE_AUFRUFE)
    max_polling_calls: int | None = Field(default=None, ge=ai_worker_limits.MIN_POLLING_AUFRUFE, le=ai_worker_limits.MAX_POLLING_AUFRUFE)
    autonomy_default_max_actions_per_hour: int | None = Field(default=None, ge=ai_worker_limits.MIN_AUTONOMIE_AKTIONEN, le=ai_worker_limits.MAX_AUTONOMIE_AKTIONEN)
    tool_mode: str | None = Field(default=None, pattern="^(legacy|code_mode)$")


class AiWorkerPolicyStatus(BaseModel):
    max_parallel_workers: int
    rounds_per_worker: int
    read_rounds_per_run: int
    write_rounds_per_run: int
    max_same_tool_calls: int
    max_polling_calls: int
    autonomy_default_max_actions_per_hour: int
    tool_mode: str = ai_worker_limits.STANDARD_TOOL_MODE
    min_workers: int
    max_workers: int
    min_rounds: int
    max_rounds: int
    min_read_rounds: int
    max_read_rounds: int
    min_write_rounds: int
    max_write_rounds: int
    min_same_tool_calls: int
    max_same_tool_calls_limit: int
    min_polling_calls: int
    max_polling_calls_limit: int
    min_autonomy_actions: int
    max_autonomy_actions: int


class AiCostPolicyUpdate(BaseModel):
    """Waehrung und Kurs fuer die **Anzeige**. Gebucht wird weiter in USD.

    ``usd_rate`` darf bei ``USD`` fehlen — dort gibt es keinen Kurs. Die
    verbindliche Pruefung steht in `services/ai_kosten.setzen`; hier nur die
    Form, damit ein Tippfehler eine 422 mit Feldbezug ergibt.
    """

    currency: str = Field(min_length=3, max_length=3)
    usd_rate: str | None = Field(default=None, max_length=16)


class AiCostPolicyStatus(BaseModel):
    """Wie Betraege angezeigt werden — die Antwort haengt an jeder Verbrauchszahl.

    Sie steht bewusst neben den Zahlen und nicht in einem eigenen Aufruf: eine
    Oberflaeche, die Betraege rendert, bevor sie die Waehrung kennt, zeigt fuer
    einen Wimpernschlag Dollar dort, wo Euro stehen — und beim Nachladen
    umgekehrt.
    """

    currency: str
    #: Als Zeichenkette, nicht als Fliesskommazahl: ein Kurs ist eine
    #: Dezimalzahl, und der Umweg ueber ``float`` waere genau die Ungenauigkeit,
    #: gegen die diese ganze Aenderung angeht.
    usd_rate: str
    available_currencies: list[str] = Field(default_factory=list)
    min_rate: str
    max_rate: str


class AiUsageEntry(BaseModel):
    """Der Verbrauch eines Benutzers, in denselben Zeitraeumen wie die Grenzen.

    Kosten stehen in **US-Cent-Microunits** (1 Cent = 10.000) — der Einheit, in
    der auch gebucht wird. Frueher standen hier ganze Cent, und das war fuer
    eine Einzelanfrage unbrauchbar: die meisten kosten weniger als einen Cent,
    und aufgerundet sah jede gleich teuer aus. Die Waehrung liefert
    ``AiCostPolicyStatus`` daneben; umgerechnet wird in der Oberflaeche.
    """

    user_id: int
    username: str
    tokens_5h: int = 0
    tokens_today: int
    tokens_week: int
    tokens_month: int
    cost_month_micro_usd: int
    requests_month: int
    last_request_at: datetime | None = None
    #: Sprach- und Diktiersekunden der letzten 30 Tage.
    realtime_seconds_month: int = 0
    dictation_seconds_month: int = 0


class AiUsageEventEntry(BaseModel):
    """Eine einzelne Anfrage, so wie der Anbieter sie gemeldet hat.

    Der Nachweis hinter den Summen. Er existiert, weil die Summen allein sich
    nicht gegen das Dashboard des Anbieters halten lassen — und weil eine
    geschaetzte Zahl darin bis dahin genauso aussah wie eine gemessene.

    Alle Tokenfelder ausser ``tokens`` sind optional: fuer Zeilen aus der Zeit
    vor der Aufschluesselung gibt es sie nicht, und eine erfundene Null waere
    dort eine Behauptung.
    """

    id: int
    created_at: datetime
    user_id: int
    username: str
    model: str | None = None
    #: Die verbuchte Gesamtzahl — die, an der die Kontingente haengen.
    tokens: int
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    #: Teilmenge von ``prompt_tokens``: aus dem Zwischenspeicher gelesen und
    #: deshalb rund ein Zehntel so teuer. Wer sie addiert, zaehlt doppelt.
    cached_tokens: int | None = None
    #: Die Gegenzahl dazu: was in den Zwischenspeicher geschrieben wurde. Warum
    #: es beide braucht, steht bei der Spalte in `models/ai_usage_event.py`.
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    realtime_text_input_tokens: int | None = None
    realtime_text_output_tokens: int | None = None
    realtime_audio_input_tokens: int | None = None
    realtime_audio_output_tokens: int | None = None
    #: Wieviele Anbieteranfragen in dieser Zeile stecken. Eine Chatnachricht ist
    #: nicht eine Anfrage: jede Werkzeugrunde ruft den Anbieter erneut.
    provider_requests: int | None = None
    cost_micro_usd: int
    #: 'provider' | 'estimate' | 'none' | None (Bestandszeile ohne Herkunft).
    cost_source: str | None = None
    #: Wozu MSM die Anfrage fuer den Benutzer gestellt hat: 'ethik' (Beratung
    #: vor einem Werkzeug) oder 'gedaechtnis' (der Gedaechtnisschreiber liest
    #: im Hintergrund). ``None`` hat der Benutzer selbst gefragt. Ohne die
    #: Angabe stuende eine Zeile da, zu der niemand eine Frage findet.
    zweck: str | None = None


class AiUsageEvents(BaseModel):
    """Ein Ausschnitt der Einzelaufstellung, mit der Politik zum Formatieren."""

    entries: list[AiUsageEventEntry] = Field(default_factory=list)
    #: Ob hinter diesem Ausschnitt noch mehr liegt. Bewusst kein Gesamtzaehler:
    #: der kostet eine zweite Abfrage ueber dieselbe Tabelle fuer eine Zahl, die
    #: niemand braucht, um weiterzublaettern.
    has_more: bool = False
    cost_policy: AiCostPolicyStatus


class AiUsageOverview(BaseModel):
    """Alle Benutzer mit Verbrauch, plus die Summe darueber."""

    entries: list[AiUsageEntry] = Field(default_factory=list)
    total_tokens_month: int = 0
    total_cost_month_micro_usd: int = 0
    cost_policy: AiCostPolicyStatus


class AiUsageMine(AiUsageEntry):
    """Der eigene Verbrauch — mit den Grenzen daneben, gegen die er laeuft.

    Getrennt vom reinen Verbrauch, weil erst das Paar eine Aussage ergibt:
    50.000 Tokens sind viel oder wenig, je nachdem was erlaubt ist.
    """

    limits: EffectiveAiLimitsResponse
    cost_policy: AiCostPolicyStatus
    reset_5h_at: datetime | None = None
    reset_today_at: datetime | None = None
    reset_week_at: datetime | None = None
    reset_month_at: datetime | None = None


class AiLearningPolicyStatus(BaseModel):
    policy: Literal["off", "review", "instant"]
    # Wie viele global gelernte Skills gerade auf Freigabe warten. Steht hier,
    # damit die Einstellungsseite den Handlungsbedarf zeigt, ohne dass die
    # Oberflaeche eine zweite Abfrage braucht.
    pending_count: int = 0


class AiDesktopSettings(BaseModel):
    """Wie weit die KI auf dem Rechner des Benutzers gehen darf.

    Eine Einstellung **je Konto**, nicht je Panel: der Rechner gehoert dem
    Benutzer, und niemand sonst soll darueber bestimmen — auch der Betreiber
    nicht. Die Werte kommen aus `models.user.SYSTEMBEREICHE`.
    """

    systembereich: Literal["aus", "lesen", "schreiben"]


class AiGuardianPolicyStatus(BaseModel):
    """Ob die KI mit der Guardian Engine interagieren darf."""

    enabled: bool


class AiGuardianPolicyUpdate(BaseModel):
    enabled: bool


class AiPersonalizationSettings(BaseModel):
    """Persoenliche Stilvorgaben und eigene Hinweise fuer Singra."""

    style_preset: Literal["singra", "casual", "professional", "concise"] = "singra"
    custom_instructions: str = Field(default="", max_length=1500)
