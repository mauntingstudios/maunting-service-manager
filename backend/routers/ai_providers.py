"""Provider-Routen mit strikt getrennten Berechtigungen.

Zwei Haelften: `/settings/providers/*` gehoert dem Betreiber (`panel.settings.*`),
`/providers` ist die Auswahlliste fuer den Chat (`ai.chat.use`).

Es gab hier eine dritte Haelfte — vier Endpunkte, unter denen jeder Benutzer
einen eigenen API-Key hinterlegen konnte. Sie sind entfallen: Schluessel, Modell
und Providerkonfiguration liegen beim Betreiber, weil ein Nutzerschluessel in
einem gehosteten Panel ein zweiter Abrechnungspfad neben dem kalkulierten waere.
"""

import logging
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from database import get_db
from dependencies import require_global, verify_csrf
from models import AiProvider, User
from schemas.ai_provider import (
    AiCatalogModelResponse,
    AiProviderAvailableResponse,
    AiProviderCreate,
    AiProviderKindResponse,
    AiProviderModelOption,
    AiProviderResponse,
    AiProviderTestResponse,
    AiProviderUpdate,
    AiRouterConfigResponse,
    AiRouterConfigUpdate,
    AiSprachwegResponse,
    CustomModelsPreviewRequest,
)
from services import (
    ai_limit_service,
    ai_model_catalog,
    ai_provider_registry,
    ai_provider_service,
    ai_reasoning,
    ai_router_service,
    ai_stt,
    ai_stt_endpunkt,
    ai_tts,
    audit_service,
)
from services.ai_custom_ssrf import validate_custom_base_url
from services.ai_provider_service import AiProviderConfigurationError
from services.ai_voice import sprachwege
from services.dis_client import DisSidecarError
from services.openai_compatible_adapter import (
    AiProviderRequestError,
    StreamUsage,
    stream_chat_completion,
)


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai", tags=["ai-providers"])


def _adresse_zum_anzeigen(provider: AiProvider) -> str | None:
    """Die Adresse dieses Zugangs, oder ``None`` — aber nie ein Fehler.

    ``None`` deckt zwei Fälle ab, und beide sind Zeilen, die der Betreiber
    **sehen** muss, um sie zu reparieren:

    * Diese Version kennt den Anbieter nicht. Genau solche Zeilen parkt die
      Migration `20260811_01` mit leerem `provider_kind`.
    * Der Anbieter braucht einen Ressourcennamen, und in der Zeile steht
      keiner oder ein unbrauchbarer. Das kann eine halb angelegte Zeile sein
      oder eine, die auf einem anderen Weg als über das Formular entstanden
      ist.

    Der zweite Fall ist der Grund für diese Funktion. `base_url()` wirft dort
    inzwischen — richtig so, denn sie steht unmittelbar vor dem HTTP-Aufruf —,
    und ein geworfener Fehler beim blossen **Auflisten** hätte die ganze
    Einstellungsseite mit einer 500 beantwortet: eine unbrauchbare Zeile hätte
    alle anderen mitgenommen, und ausgerechnet die Seite, auf der man sie
    korrigiert, wäre nicht mehr erreichbar gewesen.
    """
    if not ai_provider_registry.bekannt(provider.provider_kind):
        return None
    try:
        return ai_provider_service.base_url(provider)
    except AiProviderConfigurationError:
        return None


def _admin_response(provider: AiProvider) -> AiProviderResponse:
    return AiProviderResponse(
        id=provider.id,
        name=provider.name,
        provider_kind=provider.provider_kind,
        base_url=_adresse_zum_anzeigen(provider),
        default_model=provider.default_model,
        enabled_models=ai_provider_service.freigegebene_modelle(provider),
        allow_all_models=bool(getattr(provider, "allow_all_models", False)),
        default_voice=provider.default_voice,
        transcription_model=provider.transcription_model,
        realtime_default=provider.realtime_default,
        realtime_model=provider.realtime_model,
        realtime_voice=provider.realtime_voice,
        realtime_reasoning_effort=provider.realtime_reasoning_effort,
        realtime_language=provider.realtime_language,
        realtime_vad_eagerness=provider.realtime_vad_eagerness,
        realtime_text_input_price_micro_usd_per_million=provider.realtime_text_input_price_micro_usd_per_million,
        realtime_text_output_price_micro_usd_per_million=provider.realtime_text_output_price_micro_usd_per_million,
        realtime_audio_input_price_micro_usd_per_million=provider.realtime_audio_input_price_micro_usd_per_million,
        realtime_audio_output_price_micro_usd_per_million=provider.realtime_audio_output_price_micro_usd_per_million,
        realtime_backend_model=provider.realtime_backend_model,
        realtime_minute_price_micro_usd=provider.realtime_minute_price_micro_usd,
        standard_enabled=bool(getattr(provider, "standard_enabled", bool(provider.default_model))),
        worker_enabled=bool(getattr(provider, "worker_enabled", bool(provider.worker_model))),
        ethics_enabled=bool(getattr(provider, "ethics_enabled", bool(provider.ethics_model))),
        memory_enabled=bool(getattr(provider, "memory_enabled", False)),
        search_summary_enabled=bool(getattr(provider, "search_summary_enabled", False)),
        transcription_enabled=bool(getattr(provider, "transcription_enabled", bool(provider.transcription_model))),
        realtime_enabled=bool(getattr(provider, "realtime_enabled", provider.realtime_default)),
        worker_model=provider.worker_model,
        worker_reasoning_effort=provider.worker_reasoning_effort,
        ethics_model=provider.ethics_model,
        ethics_reasoning_effort=provider.ethics_reasoning_effort,
        ethics_mode=provider.ethics_mode or "auto",
        memory_model=provider.memory_model,
        search_summary_model=provider.search_summary_model,
        search_summary_reasoning_effort=getattr(provider, "search_summary_reasoning_effort", None),
        azure_resource_name=provider.azure_resource_name,
        custom_base_url=provider.custom_base_url,
        custom_chat_protocol=getattr(provider, "custom_chat_protocol", None) or "chat_completions",
        custom_reasoning_dialect=getattr(provider, "custom_reasoning_dialect", None) or "none",
        custom_context_tokens=getattr(provider, "custom_context_tokens", None),
        custom_max_output_tokens=getattr(provider, "custom_max_output_tokens", None),
        custom_supports_vision=getattr(provider, "custom_supports_vision", None),
        disable_safety=bool(getattr(provider, "disable_safety", False)),
        enabled=provider.enabled,
        requires_api_key=provider.requires_api_key,
        operator_key_configured=bool(provider.operator_api_key_encrypted),
        operator_key_hint=provider.operator_api_key_hint,
        token_price_micro_usd_per_million=provider.token_price_micro_usd_per_million,
        standard_input_price_micro_usd_per_million=provider.standard_input_price_micro_usd_per_million,
        standard_output_price_micro_usd_per_million=provider.standard_output_price_micro_usd_per_million,
        standard_cache_price_micro_usd_per_million=getattr(provider, "standard_cache_price_micro_usd_per_million", None),
        worker_input_price_micro_usd_per_million=provider.worker_input_price_micro_usd_per_million,
        worker_output_price_micro_usd_per_million=provider.worker_output_price_micro_usd_per_million,
        worker_cache_price_micro_usd_per_million=getattr(provider, "worker_cache_price_micro_usd_per_million", None),
        ethics_input_price_micro_usd_per_million=provider.ethics_input_price_micro_usd_per_million,
        ethics_output_price_micro_usd_per_million=provider.ethics_output_price_micro_usd_per_million,
        ethics_cache_price_micro_usd_per_million=getattr(provider, "ethics_cache_price_micro_usd_per_million", None),
        memory_input_price_micro_usd_per_million=provider.memory_input_price_micro_usd_per_million,
        memory_output_price_micro_usd_per_million=provider.memory_output_price_micro_usd_per_million,
        memory_cache_price_micro_usd_per_million=provider.memory_cache_price_micro_usd_per_million,
        search_summary_input_price_micro_usd_per_million=provider.search_summary_input_price_micro_usd_per_million,
        search_summary_output_price_micro_usd_per_million=provider.search_summary_output_price_micro_usd_per_million,
        search_summary_cache_price_micro_usd_per_million=getattr(provider, "search_summary_cache_price_micro_usd_per_million", None),
        updated_at=provider.updated_at,
    )


@router.get("/settings/providers", response_model=list[AiProviderResponse])
def list_provider_settings(
    db: Session = Depends(get_db),
    _: User = Depends(require_global("panel.settings.read")),
) -> list[AiProviderResponse]:
    providers = db.query(AiProvider).order_by(AiProvider.name.asc()).all()
    return [_admin_response(provider) for provider in providers]


@router.get("/settings/router", response_model=AiRouterConfigResponse)
def get_router_settings(
    db: Session = Depends(get_db),
    _: User = Depends(require_global("panel.settings.read")),
) -> AiRouterConfigResponse:
    """Konfiguration des eingebauten Singra KI-Routers inklusive nutzbarer Modelle."""
    existing_router = (
        db.query(AiProvider)
        .filter(AiProvider.provider_kind == ai_router_service.ROUTER_PROVIDER_KIND)
        .first()
    )
    existing_cfg = db.get(ai_router_service.AiRouterConfig, 1)
    cfg = ai_router_service.get_or_create_router_config(db)
    data = ai_router_service.serialize_router_config(db, cfg, ensure_provider=True)
    if existing_router is None or existing_cfg is None:
        db.commit()
    return AiRouterConfigResponse(**data)


@router.put("/settings/router", response_model=AiRouterConfigResponse)
def update_router_settings(
    payload: AiRouterConfigUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiRouterConfigResponse:
    """Aktualisiert die Modellpools, Gewichte und Aktivierung des Singra KI-Routers."""
    try:
        data = ai_router_service.update_router_config(
            db, payload.model_dump(exclude_unset=True)
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="ai.router.updated",
        target_type="ai_router",
        target_id=1,
        details={
            "enabled": data["enabled"],
            "routing_mode": data["routing_mode"],
            "eco_count": len(data["eco_models"]),
            "standard_count": len(data["standard_models"]),
            "flagship_count": len(data["flagship_models"]),
            "fallback_count": len(data["fallback_models"]),
        },
    )
    db.commit()
    return AiRouterConfigResponse(**data)


@contextmanager
def _provider_fehler_uebersetzen(db: Session):
    """Uebersetzt die Fehler des Provider-Service in HTTP-Antworten.

    Stand woertlich gleich in `create_provider` und `update_provider`. Eine
    neue Fehlerklasse im Service musste an beiden Orten nachgezogen werden;
    vergisst man einen, antwortet derselbe Fehler einmal mit 400 und einmal
    als nackter 500.
    """
    try:
        yield
    except ai_provider_service.AiProviderConfigurationError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Provider-Name ist bereits vergeben") from exc
    except DisSidecarError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Provider-Key konnte nicht sicher gespeichert werden") from exc


@router.post("/settings/providers", response_model=AiProviderResponse, status_code=status.HTTP_201_CREATED)
def create_provider(
    payload: AiProviderCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiProviderResponse:
    with _provider_fehler_uebersetzen(db):
        provider = ai_provider_service.create_provider(
            db,
            **payload.model_dump(exclude={"operator_api_key"}),
            operator_api_key=(
                payload.operator_api_key.get_secret_value() if payload.operator_api_key else None
            ),
        )
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="ai.provider.created",
            target_type="ai_provider",
            target_id=provider.id,
            details={
                "name": provider.name,
                "provider_kind": provider.provider_kind,
                "model": provider.default_model,
                "operator_key_configured": bool(provider.operator_api_key_encrypted),
            },
        )
        db.commit()
        db.refresh(provider)
        return _admin_response(provider)


@router.patch("/settings/providers/{provider_id}", response_model=AiProviderResponse)
def update_provider(
    provider_id: int,
    payload: AiProviderUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiProviderResponse:
    provider = db.get(AiProvider, provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail="Provider nicht gefunden")
    values = payload.model_dump(
        exclude_unset=True,
        exclude={"operator_api_key", "clear_operator_api_key"},
    )
    with _provider_fehler_uebersetzen(db):
        ai_provider_service.update_provider(
            db,
            provider,
            values=values,
            operator_api_key=(
                payload.operator_api_key.get_secret_value() if payload.operator_api_key else None
            ),
            clear_operator_api_key=payload.clear_operator_api_key,
        )
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="ai.provider.updated",
            target_type="ai_provider",
            target_id=provider.id,
            details={
                "changed_fields": sorted(values),
                "key_changed": bool(payload.operator_api_key or payload.clear_operator_api_key),
            },
        )
        db.commit()
        db.refresh(provider)
        return _admin_response(provider)


@router.delete("/settings/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_provider(
    provider_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> Response:
    provider = db.get(AiProvider, provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail="Provider nicht gefunden")
    if ai_provider_service.ist_virtuell(provider):
        raise HTTPException(status_code=400, detail="Virtueller KI-Router kann nicht geloescht werden")
    try:
        pid = provider.id
        is_custom = provider.provider_kind == "custom"
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="ai.provider.deleted",
            target_type="ai_provider",
            target_id=provider.id,
            details={"name": provider.name},
        )
        db.delete(provider)
        db.commit()
        if is_custom:
            ai_model_catalog.cache_invalidieren(f"custom:{pid}")
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Provider konnte nicht gelöscht werden") from exc


@router.post("/settings/providers/{provider_id}/test", response_model=AiProviderTestResponse)
async def test_provider(
    provider_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiProviderTestResponse:
    """Prueft die Providerkonfiguration mit einer echten, winzigen Anfrage.

    Warum das noetig ist: eine falsche Basis-URL, ein Tippfehler im Modellnamen
    und ein abgelaufener Key sind im Chat nicht auseinanderzuhalten — dort
    scheitert die Anfrage erst nach dem Absenden, und die Meldung ist fuer alle
    drei Faelle dieselbe. Hier bekommt der Betreiber die konkrete Antwort des
    Anbieters, bevor ein Benutzer darueber stolpert.

    Der Test laeuft ueber denselben Adapter wie ein echter Chat. Gesendet wird
    eine Ein-Wort-Anfrage ohne Werkzeuge; verbraucht wird das, was ein Anbieter
    dafuer berechnet.
    """
    provider = db.get(AiProvider, provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail="Provider nicht gefunden")
    if ai_provider_service.ist_virtuell(provider):
        return AiProviderTestResponse(ok=True, code=None, detail=None)
    try:
        # Im Threadpool wie an jeder anderen Stelle dieses Routers: die
        # Entschluesselung ist ein synchroner HTTP-Gang zum DIS-Sidecar mit
        # 15-s-Timeout, und ein haengender Sidecar friere sonst den gesamten
        # Event-Loop ein.
        api_key = await run_in_threadpool(
            ai_provider_service.resolve_api_key, db, provider, actor.id
        )
    except DisSidecarError as exc:
        raise HTTPException(
            status_code=503, detail="Provider-Key konnte nicht gelesen werden"
        ) from exc
    if provider.requires_api_key and not api_key:
        return AiProviderTestResponse(
            ok=False, code="AI_PROVIDER_KEY_MISSING", detail=None
        )

    # Ein Stimmzugang wird gesprochen geprüft und nicht getippt. Der Chattest
    # unten schickt ein „ping" an `/chat/completions` — eine Adresse, die es
    # bei ElevenLabs gar nicht gibt. Der Betreiber bekäme eine Fehlermeldung
    # für einen völlig richtig eingerichteten Zugang.
    if ai_provider_service.spricht(provider, ai_provider_registry.TTS):
        return await _stimmzugang_pruefen(provider, api_key or "")

    chat_model = (
        provider.default_model
        or provider.worker_model
        or provider.ethics_model
        or provider.memory_model
        or provider.search_summary_model
        or (
            # `bekannt` und nicht `ALLE`: das Paket fuehrt keinen solchen
            # Namen. Die Zeile warf einen AttributeError, sobald ein Zugang
            # weder Standard- noch Worker- noch Ethikmodell trug — der Test-
            # Knopf endete dann in einem 500 statt in einer Auskunft.
            ai_provider_registry.anbieter(provider.provider_kind).empfehlung
            if ai_provider_registry.bekannt(provider.provider_kind)
            else None
        )
    )
    if not chat_model and (provider.transcription_model or "").strip():
        stt_model = provider.transcription_model.strip()
        spec = (
            ai_provider_registry.anbieter(provider.provider_kind)
            if ai_provider_registry.bekannt(provider.provider_kind)
            else None
        )
        if spec is not None and ai_stt.WEG_ENDPUNKT in spec.gehoer_wege:
            silent_wav = ai_stt.wav_verpacken(b"\x00\x00" * (ai_stt.ABTASTRATE // 2))
            try:
                await ai_stt_endpunkt.abschrift(
                    request.app.state.ai_http_client,
                    provider=provider,
                    api_key=api_key,
                    modell=stt_model,
                    wav=silent_wav,
                )
                return AiProviderTestResponse(ok=True, code=None, detail=None)
            except AiProviderConfigurationError as exc:
                return AiProviderTestResponse(
                    ok=False, code="AI_PROVIDER_URL_REJECTED", detail=str(exc)
                )
            except AiProviderRequestError as exc:
                return AiProviderTestResponse(
                    ok=False, code=exc.code, detail=exc.detail
                )
        if spec is not None and "chat" in spec.gehoer_wege:
            chat_model = stt_model
    if not chat_model:
        return AiProviderTestResponse(
            ok=False, code="AI_PROVIDER_MODEL_MISSING", detail=None
        )
    usage = StreamUsage()
    try:
        received = False
        async for _chunk in stream_chat_completion(
            request.app.state.ai_http_client,
            provider=provider,
            api_key=api_key,
            messages=[{"role": "user", "content": "ping"}],
            usage=usage,
            tools=None,
            model=chat_model,
        ):
            received = True
        return AiProviderTestResponse(
            ok=True,
            code=None,
            # Ehrlich bleiben: eine leere, aber technisch erfolgreiche Antwort
            # ist kein Fehler, aber auch kein Beweis, dass das Modell taugt.
            detail=None if received else "Der Anbieter hat eine leere Antwort geliefert.",
        )
    except AiProviderConfigurationError as exc:
        return AiProviderTestResponse(ok=False, code="AI_PROVIDER_URL_REJECTED", detail=str(exc))
    except AiProviderRequestError as exc:
        return AiProviderTestResponse(ok=False, code=exc.code, detail=exc.detail)


async def _stimmzugang_pruefen(
    provider: AiProvider, api_key: str
) -> AiProviderTestResponse:
    """Die Probe für einen Stimmzugang: Sitzung auf, Sitzung zu.

    Geprüft wird dasselbe wie im Betrieb — Adresse, Schlüssel, Stimme und
    Modell zusammen. Schon der Handschlag entscheidet, und er kostet nichts:
    abgerechnet werden Zeichen, und es geht keines hinaus.

    Ohne hinterlegte Stimme wird gar nicht erst gefragt. Die Kennung steht im
    Pfad der Adresse; ohne sie zeigte die Anfrage auf einen Endpunkt, den es
    nicht gibt, und der Betreiber läse „nicht erreichbar", wo „keine Stimme
    ausgewählt" gemeint ist.
    """
    grund = ai_tts.unmoeglich(provider.provider_kind)
    if grund is not None:
        return AiProviderTestResponse(
            ok=False, code="AI_PROVIDER_UNAVAILABLE", detail=grund
        )
    stimme = (provider.default_voice or "").strip()
    if not stimme:
        return AiProviderTestResponse(
            ok=False, code="AI_PROVIDER_VOICE_MISSING", detail=None
        )
    weg = ai_tts.stimmweg(provider.provider_kind)
    adresse = weg.verbindungsadresse(
        ai_provider_service.base_url(provider), stimme, provider.default_model
    )
    try:
        await weg.pruefen(adresse, api_key)
    except Exception as fehler:
        # Der Wortlaut des Anbieters bleibt im Protokoll. Nach aussen geht der
        # Code — er sagt dem Betreiber, was zu tun ist, ohne Kontonamen und
        # Kontingentstände mitzuschicken.
        code = weg.probe_fehlercode(fehler)
        logger.info(
            "Stimmprobe fehlgeschlagen provider=%s code=%s error=%s",
            provider.id, code, type(fehler).__name__,
        )
        return AiProviderTestResponse(ok=False, code=code, detail=None)
    return AiProviderTestResponse(ok=True, code=None, detail=None)


@router.get("/settings/provider-kinds", response_model=list[AiProviderKindResponse])
def list_provider_kinds(
    _: User = Depends(require_global("panel.settings.read")),
) -> list[AiProviderKindResponse]:
    """Die Anbieter, unter denen der Betreiber waehlen kann.

    Statisch aus `ai_provider_registry` — kein Datenbankzugriff. Ein weiterer
    Anbieter ist dort ein Eintrag und erscheint hier von selbst.
    """
    return [
        AiProviderKindResponse(
            kind=spec.kind, label=spec.label, base_url=spec.base_url,
            key_url=spec.key_url, key_prefix=spec.key_prefix,
            protokoll=spec.protokoll,
            katalog_braucht_schluessel=spec.katalog_braucht_schluessel,
            ressource_noetig=spec.ressource_noetig,
            adresse_eintragbar=spec.adresse_eintragbar,
            realtime_tauglich=spec.realtime_tauglich,
            sprachwege=[
                AiSprachwegResponse(**sprachwege.weg(name).als_dict())
                for name in spec.sprachwege
            ],
            fuehrt_katalog=spec.catalog_url is not None,
            kann_hoeren=bool(spec.gehoer_wege),
        )
        for spec in ai_provider_registry.alle()
    ]


@router.get(
    "/settings/provider-kinds/{kind}/models",
    response_model=list[AiCatalogModelResponse],
)
async def list_catalog_models(
    kind: str,
    request: Request,
    refresh: bool = False,
    provider_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("panel.settings.read")),
) -> list[AiCatalogModelResponse]:
    """Die Modelle eines Anbieters — die Auswahl statt eines Textfelds.

    Der Betreiber tippte den Modellnamen bisher ab. Ein Tippfehler fiel erst
    beim Testaufruf auf, und ueber die Faehigkeiten des Modells wusste MSM so
    oder so nichts. Aus dem Katalog gewaehlt ist beides geloest: der Name stimmt,
    und die Denkstufen stehen daneben.

    ``refresh=true`` umgeht den Zwischenspeicher — der Knopf „Modelle neu
    laden“. Der haeufigste Fall ist naemlich nicht das unbekannte Modell,
    sondern der ein paar Stunden alte Katalog.

    ``provider_id`` nennt den Zugang, dessen Schluessel den Katalog holen soll.
    Gebraucht wird das nur von Anbietern mit ``katalog_braucht_schluessel``:
    OpenRouter gibt seine Liste offen heraus, ElevenLabs nicht. Fehlt der Schluessel
    dort, kommt eine **leere Liste** und kein Fehler — beim Anlegen eines
    Zugangs gibt es die Zeile mit dem Schluessel naemlich noch gar nicht, und
    eine Fehlermeldung an dieser Stelle waere die Meldung eines Normalzustands.
    Wird direkt im Formular ein Schlüssel eingetippt, wird der Katalog sofort in
    Echtzeit damit abgerufen. Er kommt dafür **ausschliesslich** im Kopf
    ``X-Provider-Api-Key``.

    **Der Abfrageteil ist kein Weg dafür.** Hier stand daneben ein
    ``api_key``-Parameter, und das Formular schickte den Schlüssel brav in
    beidem. Ein Abfrageteil steht aber in jeder Zugriffszeile, die Caddy und
    uvicorn schreiben, im Verlauf des Browsers und in jedem ``Referer`` —
    also genau in den drei Ablagen, aus denen ein Schlüssel nicht wieder
    herauszubekommen ist. Der Kopf steht in keiner davon.

    Der Parameter ist ersatzlos weg und nicht abgekündigt: ein Client, der ihn
    noch anhängt, schickt den Kopf ohnehin mit (er tat beides), und FastAPI
    übergeht einen unbekannten Abfrageteil. Ihn weiter zu lesen hiesse, die
    Zeile im Protokoll in Kauf zu nehmen, gegen die die Änderung geht.
    """
    if not ai_provider_registry.bekannt(kind):
        raise HTTPException(status_code=404, detail="Unbekannter KI-Anbieter")

    spec = ai_provider_registry.anbieter(kind)
    provider: AiProvider | None = None
    schluessel: str | None = None
    ephemeral_key = (request.headers.get("x-provider-api-key") or "").strip()

    if spec.adresse_eintragbar:
        provider = db.get(AiProvider, provider_id) if provider_id else None
        if provider is None or provider.provider_kind != kind:
            return []
        if ephemeral_key:
            schluessel = ephemeral_key
        elif provider.operator_api_key_encrypted:
            try:
                schluessel = await run_in_threadpool(
                    ai_provider_service.resolve_api_key, db, provider, user.id
                )
            except DisSidecarError as exc:
                raise HTTPException(
                    status_code=503, detail="Provider-Key konnte nicht gelesen werden"
                ) from exc
    elif ephemeral_key:
        try:
            schluessel = ai_provider_service._assert_key_passt(kind, ephemeral_key)
        except Exception:
            schluessel = ephemeral_key
    elif spec.katalog_braucht_schluessel:
        provider = db.get(AiProvider, provider_id) if provider_id else None
        # Der genannte Zugang muss zu **diesem** Anbieter gehoeren. Sonst holte
        # eine falsch gesetzte Kennung den Schluessel eines fremden Zugangs und
        # schickte ihn an eine Adresse, fuer die er nicht ausgestellt wurde.
        if provider is None or provider.provider_kind != kind:
            return []
        try:
            schluessel = await run_in_threadpool(
                ai_provider_service.resolve_api_key, db, provider, user.id
            )
        except DisSidecarError as exc:
            raise HTTPException(
                status_code=503, detail="Provider-Key konnte nicht gelesen werden"
            ) from exc
        if not schluessel:
            return []

    try:
        modelle = await ai_model_catalog.modelle(
            request.app.state.ai_http_client,
            kind,
            erzwingen=refresh,
            schluessel=schluessel,
            **({"provider": provider} if spec.adresse_eintragbar else {}),
        )
    except Exception as exc:
        logger.info("Katalogabruf fuer %s fehlgeschlagen: %s", kind, exc)
        return []
    return [_katalogantwort(kind, modell) for modell in modelle]


def _katalogantwort(kind: str, modell) -> AiCatalogModelResponse:
    """Ein Katalogmodell, wie die Einstellungsseite es zeigt.

    Eine Funktion fuer beide Endpunkte — Liste und Einzelmodell. Vorher stand
    derselbe Aufbau zweimal da, und das naechste Feld haette in einem der
    beiden gefehlt.
    """
    return AiCatalogModelResponse(
        model_id=modell.model_id,
        name=modell.name,
        # ``None`` bleibt ``None``: „der Katalog sagt nichts" ist eine
        # eigene Auskunft und kein „denkt nicht".
        reasoning=modell.denkt,
        # Ohne Deckel: der Betreiber soll sehen, was das Modell **kann**.
        # Was ein einzelner Benutzer davon waehlen darf, entscheidet
        # spaeter seine Rolle — das ist eine andere Frage als diese.
        efforts=ai_reasoning.waehlbare_stufen(modell, None),
        default_effort=modell.standard_stufe,
        mandatory=modell.zwingend,
        # Die Empfehlung steht in der Anbieterliste und wird hier nur
        # zugeordnet. Trifft sie auf kein Modell — weil der Anbieter die
        # Kennung umbenannt oder abgekuendigt hat —, bleibt schlicht jede
        # Zeile ohne Marke. Nie eine erfundene daneben. Bei Anbietern ohne
        # Katalog gibt es keine, weil die Kennung dem Betreiber gehoert.
        recommended=modell.model_id == ai_provider_registry.anbieter(kind).empfehlung,
        # Geliehen wie Fenster und Stufen: heisst ein Azure-Deployment wie das
        # Modell, steht hier die Wahrheit, sonst `null` — und `null` heisst
        # "unbekannt", nicht "sieht nichts".
        vision=modell.sieht,
        context_tokens=modell.kontext_tokens,
        max_output_tokens=modell.max_ausgabe_tokens,
        shutdown_date=modell.abschaltung,
    )


@router.get(
    "/settings/provider-kinds/{kind}/model",
    response_model=AiCatalogModelResponse | None,
)
async def find_catalog_model(
    kind: str,
    name: str,
    request: Request,
    provider_id: int | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_global("panel.settings.read")),
) -> AiCatalogModelResponse | None:
    """Ein **einzelnes** Modell, für Anbieter ohne Liste zum Durchblättern.

    Der Endpunkt daneben gibt einen Katalog heraus. Bei Azure gibt es keinen —
    ein Modell heisst dort so, wie der Betreiber sein Deployment genannt hat.
    Die Folge war eine stille Lücke: das Kontextfenster stand im Chat richtig
    da (der holt es über `ai_model_catalog.finde`), aber im Formular blieb die
    Auswahl der **Worker-Denkstufe** leer, weil sie an der Katalogliste hängt.
    Ein Anbieter, an dem man die Denkstufe des Hintergrund-Workers nicht
    einstellen kann, ist genau so weit unbrauchbar wie einer ohne Nachdenken.

    Derselbe Weg wie im Chat, damit beide dasselbe wissen: `finde` schlägt die
    Kennung im geliehenen Katalog nach (``faehigkeiten_aus``). Heisst das
    Deployment wie das Modell, kommen Fenster und Stufen mit; heisst es anders,
    kommt ``null`` — und die Oberfläche zeigt dann eben keine Stufenauswahl
    statt einer erfundenen.

    Bei Custom-Providern (`adresse_eintragbar`) kann optional `provider_id`
    mitgeschickt werden, um das Modell im gespeicherten Endpunkt-Katalog
    samt Betreiber-Overrides aufzulösen.
    """
    if not ai_provider_registry.bekannt(kind):
        raise HTTPException(status_code=404, detail="Unbekannter KI-Anbieter")

    kennung = name.strip()
    if not kennung:
        return None

    spec = ai_provider_registry.anbieter(kind)
    if spec.adresse_eintragbar:
        if provider_id is None:
            return None
        provider = db.get(AiProvider, provider_id)
        if provider is None or provider.provider_kind != kind:
            return None
        schluessel: str | None = None
        if provider.operator_api_key_encrypted:
            try:
                schluessel = await run_in_threadpool(
                    ai_provider_service.resolve_api_key,
                    db,
                    provider,
                    getattr(_, "id", 0),
                )
            except DisSidecarError as exc:
                raise HTTPException(
                    status_code=503, detail="Provider-Key konnte nicht gelesen werden"
                ) from exc
        modell = await ai_model_catalog.finde(
            request.app.state.ai_http_client,
            kind,
            kennung,
            schluessel=schluessel,
            provider=provider,
        )
        if modell is None:
            return None
        return _katalogantwort(kind, modell)

    modell = await ai_model_catalog.finde(
        request.app.state.ai_http_client, kind, kennung
    )
    if modell is None:
        return None
    return _katalogantwort(kind, modell)


@router.post(
    "/settings/providers/custom-models-preview",
    response_model=list[AiCatalogModelResponse],
)
async def preview_custom_catalog_models(
    payload: CustomModelsPreviewRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> list[AiCatalogModelResponse]:
    """Laedt ``/models`` fuer eine noch ungespeicherte Custom-Konfiguration."""
    try:
        canonical_url = validate_custom_base_url(payload.custom_base_url)
    except AiProviderConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    schluessel: str | None = (
        request.headers.get("x-provider-api-key") or ""
    ).strip() or None
    if schluessel is None and payload.provider_id is not None:
        provider = db.get(AiProvider, payload.provider_id)
        if (
            provider is not None
            and provider.provider_kind == "custom"
            and provider.operator_api_key_encrypted
            and provider.custom_base_url
        ):
            try:
                stored_canonical = validate_custom_base_url(provider.custom_base_url)
            except AiProviderConfigurationError:
                stored_canonical = None
            if stored_canonical == canonical_url:
                try:
                    schluessel = await run_in_threadpool(
                        ai_provider_service.resolve_api_key, db, provider, user.id
                    )
                except DisSidecarError as exc:
                    raise HTTPException(
                        status_code=503,
                        detail="Provider-Key konnte nicht gelesen werden",
                    ) from exc

    try:
        modelle = await ai_model_catalog.modelle_vorschau_custom(
            request.app.state.ai_http_client,
            custom_base_url=canonical_url,
            custom_chat_protocol=payload.custom_chat_protocol,
            schluessel=schluessel,
        )
    except AiProviderConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.info("Custom-Modellvorschau fehlgeschlagen: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="Der Modellkatalog des Endpunkts konnte nicht abgerufen werden",
        ) from exc
    return [_katalogantwort("custom", modell) for modell in modelle]


@router.get("/providers", response_model=list[AiProviderAvailableResponse])
@router.get("/providers/available", response_model=list[AiProviderAvailableResponse])
async def list_available_providers(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.chat.use")),
) -> list[AiProviderAvailableResponse]:
    """Was dieser Benutzer im Chat auswaehlen kann — samt erlaubter Denktiefe.

    Eine Auswahl unter dem, was der Betreiber freigegeben hat — keine
    Konfiguration. Ob ein Provider nutzbar ist, haengt seit dem Wegfall von BYOK
    nur noch am Betreiberschluessel; ein Benutzer kann daran nichts aendern und
    bekommt deshalb auch keinen Knopf dafuer.

    Die Denkstufen kommen **fertig geklemmt** heraus: der Katalog sagt, was das
    Modell kann, die Rolle sagt, wie tief dieser Benutzer gehen darf. Die
    Oberflaeche zeigt damit eine Liste, statt Rechte auszuwerten — und die
    verbindliche Pruefung passiert trotzdem erneut beim Senden.

    Der Katalogabruf laeuft aus dem Zwischenspeicher und kostet nichts. Ist er
    leer und der Anbieter nicht erreichbar, bleiben die Denkangaben schlicht
    aus; die Providerauswahl funktioniert weiter.
    """
    providers = db.query(AiProvider).filter(AiProvider.enabled.is_(True)).order_by(AiProvider.name).all()
    # Ein Sprachzugang gehoert nicht in die Chatauswahl. Er spricht kein
    # `/chat/completions`, und der Katalog haette ueber sein Modell ohnehin
    # nichts zu sagen — die Zeile stuende mit leeren Denkangaben da und liefe
    # beim Absenden in ein 404 aus `_fuer_chat`. Gefiltert wird hier und nicht
    # erst dort, damit gar nicht erst auswaehlbar ist, was nicht funktioniert.
    providers = [
        provider for provider in providers
        if ai_provider_service.fuer_chat(provider)
    ]
    effective_limits = ai_limit_service.resolve_effective_limits(db, user)
    deckel = effective_limits.max_reasoning_effort
    effective_models = ai_limit_service.resolve_effective_allowed_models(db, user)
    if effective_limits.router_only:
        providers = [
            provider for provider in providers
            if ai_router_service.is_router_provider(provider)
        ]
    elif effective_models is not None:
        providers = [
            provider for provider in providers
            if provider.id in effective_models and (bool(effective_models[provider.id]) or "*" in effective_models[provider.id])
        ]

    antworten: list[AiProviderAvailableResponse] = []
    for provider in providers:
        if ai_router_service.is_router_provider(provider):
            routing_allowed = ai_limit_service.resolve_effective_routing_models(db, user)
            router_candidates = ai_router_service.filter_candidates_by_allowed(
                ai_router_service.resolve_candidates(db, tier="standard"),
                routing_allowed,
            )
            effs = [
                r for r in ai_reasoning.RANGFOLGE
                if deckel is None or (ai_reasoning.rang(r) or 99) <= deckel
            ]
            can_think = deckel is None or deckel > 0
            router_opt = AiProviderModelOption(
                model_id=ai_router_service.ROUTER_DEFAULT_MODEL,
                name="Singra Router (Auto)",
                reasoning=can_think,
                efforts=effs if can_think else [],
                can_disable=True,
                default_effort=None,
            )
            antworten.append(
                AiProviderAvailableResponse(
                    id=provider.id,
                    name=provider.name,
                    provider_kind=provider.provider_kind,
                    default_model=ai_router_service.ROUTER_DEFAULT_MODEL,
                    enabled_models=[ai_router_service.ROUTER_DEFAULT_MODEL],
                    allow_all_models=False,
                    models=[router_opt],
                    requires_api_key=False,
                    operator_key_available=True,
                    available=bool(provider.enabled and len(router_candidates) > 0),
                    reasoning=can_think,
                    efforts=effs if can_think else [],
                    can_disable=True,
                    default_effort=None,
                )
            )
            continue

        freigegeben = ai_provider_service.freigegebene_modelle(provider)
        allow_all = bool(getattr(provider, "allow_all_models", False))
        allowed_for_prov = effective_models.get(provider.id) if effective_models is not None else None

        if allowed_for_prov is not None and "*" not in allowed_for_prov:
            allow_all = False
            if getattr(provider, "allow_all_models", False):
                freigegeben = sorted(list(allowed_for_prov))
            else:
                freigegeben = [m for m in freigegeben if m in allowed_for_prov]

        std_model = provider.default_model or (freigegeben[0] if freigegeben else "")
        if allowed_for_prov is not None and "*" not in allowed_for_prov:
            if std_model not in allowed_for_prov:
                std_model = freigegeben[0] if freigegeben else ""

        antwort = AiProviderAvailableResponse(
            id=provider.id,
            name=provider.name,
            provider_kind=provider.provider_kind,
            default_model=std_model,
            enabled_models=freigegeben,
            allow_all_models=allow_all,
            requires_api_key=provider.requires_api_key,
            operator_key_available=bool(provider.operator_api_key_encrypted),
            available=(
                not provider.requires_api_key
                or bool(provider.operator_api_key_encrypted)
            ),
        )
        spec = ai_provider_registry.anbieter(provider.provider_kind)
        schluessel: str | None = None
        if (
            spec.katalog_braucht_schluessel or spec.adresse_eintragbar
        ) and provider.operator_api_key_encrypted:
            schluessel = await run_in_threadpool(
                ai_provider_service.resolve_api_key, db, provider, user.id
            )
        extra_provider = {"provider": provider} if spec.adresse_eintragbar else {}
        modell = await ai_model_catalog.finde(
            request.app.state.ai_http_client,
            provider.provider_kind,
            std_model,
            schluessel=schluessel,
            **extra_provider,
        )
        if modell is not None:
            antwort.reasoning = ai_reasoning.darf_nachdenken(modell, deckel)
            antwort.efforts = ai_reasoning.waehlbare_stufen(modell, deckel)
            antwort.can_disable = ai_reasoning.darf_abschalten(modell)
            antwort.default_effort = (
                modell.standard_stufe if modell.standard_stufe in antwort.efforts else None
            )
        model_options: list[AiProviderModelOption] = []
        if allow_all:
            try:
                katalog_modelle = await ai_model_catalog.modelle(
                    request.app.state.ai_http_client,
                    provider.provider_kind,
                    erzwingen=False,
                    schluessel=schluessel,
                    **extra_provider,
                )
            except Exception:
                katalog_modelle = []
            for km in katalog_modelle:
                m_low = km.model_id.lower()
                if any(x in m_low for x in ("embedding", "dall-e", "tts-", "text-moderation")):
                    continue
                effs = ai_reasoning.waehlbare_stufen(km, deckel)
                model_options.append(
                    AiProviderModelOption(
                        model_id=km.model_id,
                        name=km.name or km.model_id,
                        reasoning=ai_reasoning.darf_nachdenken(km, deckel),
                        efforts=effs,
                        can_disable=ai_reasoning.darf_abschalten(km),
                        default_effort=km.standard_stufe if km.standard_stufe in effs else None,
                    )
                )
                if len(model_options) >= 120:
                    break
        else:
            for mid in freigegeben:
                km = await ai_model_catalog.finde(
                    request.app.state.ai_http_client,
                    provider.provider_kind,
                    mid,
                    schluessel=schluessel,
                    **extra_provider,
                )
                if km is not None:
                    effs = ai_reasoning.waehlbare_stufen(km, deckel)
                    model_options.append(
                        AiProviderModelOption(
                            model_id=km.model_id,
                            name=km.name or km.model_id,
                            reasoning=ai_reasoning.darf_nachdenken(km, deckel),
                            efforts=effs,
                            can_disable=ai_reasoning.darf_abschalten(km),
                            default_effort=km.standard_stufe if km.standard_stufe in effs else None,
                        )
                    )
                else:
                    model_options.append(
                        AiProviderModelOption(
                            model_id=mid,
                            name=mid,
                            reasoning=False,
                            efforts=[],
                            can_disable=True,
                            default_effort=None,
                        )
                    )
        if allowed_for_prov is not None and "*" not in allowed_for_prov:
            model_options = [mo for mo in model_options if mo.model_id in allowed_for_prov]

        if not model_options and std_model:
            model_options.append(
                AiProviderModelOption(
                    model_id=std_model,
                    name=std_model,
                    reasoning=antwort.reasoning,
                    efforts=antwort.efforts,
                    can_disable=antwort.can_disable,
                    default_effort=antwort.default_effort,
                )
            )
        if not model_options:
            continue
        antwort.models = model_options
        antwort.enabled_models = [mo.model_id for mo in model_options]
        antworten.append(antwort)
    return antworten
