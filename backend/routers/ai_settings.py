"""Rollenbasierte KI-Limits und effektive Benutzergrenzen.

Diese Routen konfigurieren nur Kontingente. Provider-Schlüssel und Chats
folgen in separaten Schnitten, damit Rollenverwaltung und Secret-Flows nicht
zu einem schwer prüfbaren Monolithen werden.
"""

import json
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import SessionLocal, get_db
from dependencies import get_current_user, require_global, verify_csrf
from models import AiProvider, Role, User
from schemas.ai_settings import (
    AiContextPolicyStatus,
    AiContextPolicyUpdate,
    AiCostPolicyStatus,
    AiCostPolicyUpdate,
    AiDesktopSettings,
    AiGuardianPolicyStatus,
    AiGuardianPolicyUpdate,
    AiLearningPolicyStatus,
    AiLearningPolicyUpdate,
    AiMapTilerKeyUpdate,
    AiMapTilerMapConfig,
    AiMapTilerStatus,
    AiMemorySearchStatus,
    AiMemorySearchUpdate,
    AiPersonalizationSettings,
    AiRoleLimitsResponse,
    AiRoleLimitsUpdate,
    RoleAiModelAccessResponse,
    AiSatelliteCredentialsUpdate,
    AiSatelliteStatus,
    AiTomTomKeyUpdate,
    AiTomTomStatus,
    AiUsageEntry,
    AiUsageEventEntry,
    AiUsageEvents,
    AiUsageMine,
    AiUsageOverview,
    AiWebSearchKeyUpdate,
    AiWebSearchStatus,
    AiWorkerPolicyStatus,
    AiWorkerPolicyUpdate,
    EffectiveAiLimitsResponse,
)
from services import ai_kosten, ai_limit_service, ai_usage_service, audit_service
from services.panel_settings_service import passes_enabled
from services.dis_client import DisSidecarError
from services.role_service import effective_user_role_ids


router = APIRouter(prefix="/api/ai", tags=["ai-settings"])


def _role_response(db: Session, role: Role) -> AiRoleLimitsResponse:
    """Zeigt eine unkonfigurierte Rolle mit leeren Feldern statt mit Null-Limits.

    Frueher stand hier 0. Das war doppelt irrefuehrend: es beschrieb weder den
    gespeicherten Zustand (es ist gar nichts gespeichert) noch das tatsaechliche
    Verhalten (bei den Kontingenten gilt ohne jede Rollenkonfiguration
    unbegrenzt, siehe ``ai_limit_service``) — und ein unbeabsichtigtes Speichern
    haette die Rolle hart gesperrt. ``configured`` bleibt der ehrliche
    Unterschied zwischen „nichts hinterlegt“ und „ausdruecklich unbegrenzt
    gesetzt“. Das gilt fuer jedes Feld, seit dem 05.10.2026 auch fuer
    ``max_memory_entries``.
    """
    row = ai_limit_service.get_role_limit(db, role.id)
    values = {
        field: getattr(row, field) if row is not None else None
        for field in ai_limit_service.LIMIT_FIELDS
    }
    access_rows = ai_limit_service.get_role_model_access(db, role.id)
    provs = {p.id: p.name for p in db.query(AiProvider.id, AiProvider.name).all()}
    model_access: list[RoleAiModelAccessResponse] = []
    for ar in access_rows:
        parsed_models: list[str] = []
        if ar.allowed_models_json:
            try:
                raw_m = json.loads(ar.allowed_models_json)
                if isinstance(raw_m, list):
                    parsed_models = [str(x) for x in raw_m if str(x).strip()]
            except Exception:
                pass
        model_access.append(
            RoleAiModelAccessResponse(
                provider_id=ar.provider_id,
                provider_name=provs.get(ar.provider_id),
                allow_all=ar.allow_all,
                allowed_models=parsed_models,
            )
        )
    return AiRoleLimitsResponse(
        role_id=role.id,
        role_name=role.name,
        configured=row is not None,
        allow_all_models=row.allow_all_models if row is not None else True,
        router_only=bool(getattr(row, "router_only", False)) if row is not None else False,
        soft_cap_downgrade=bool(getattr(row, "soft_cap_downgrade", False)) if row is not None else False,
        model_access=model_access,
        updated_at=row.updated_at if row is not None else None,
        max_context_tokens=row.max_context_tokens if row is not None else None,
        **values,
    )


@router.get("/settings/role-limits", response_model=list[AiRoleLimitsResponse])
def list_role_limits(
    db: Session = Depends(get_db),
    _: User = Depends(require_global("panel.settings.read")),
) -> list[AiRoleLimitsResponse]:
    """Listet jede Rolle.

    Unkonfigurierte Rollen erscheinen mit ``configured=false`` und leeren
    Werten — die Begründung dazu steht in ``_role_response``.
    """
    roles = db.query(Role).order_by(Role.is_system.desc(), Role.name.asc()).all()
    return [_role_response(db, role) for role in roles]


@router.put(
    "/settings/role-limits/{role_id}",
    response_model=AiRoleLimitsResponse,
)
def update_role_limits(
    role_id: int,
    req: AiRoleLimitsUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiRoleLimitsResponse:
    """Speichert alle Felder atomar und protokolliert nur nicht-sensible Metadaten."""
    if passes_enabled(db=db):
        raise HTTPException(
            status_code=409,
            detail="Das Pass-System ist aktiv. KI-Kontingente und Modellfreigaben werden in den Pass-Stufen verwaltet; Rollen legen nur Berechtigungen fest.",
        )
    role = db.query(Role).filter(Role.id == role_id).first()
    if role is None:
        raise HTTPException(status_code=404, detail="Rolle nicht gefunden")
    # Nur, was der Aufrufer genannt hat. Ein Feld, das fehlt, behält seinen
    # gespeicherten Wert, statt zu „unbegrenzt“ zu werden: ein noch offenes
    # altes Browserfenster kennt die Minutenfelder nicht und hätte beim
    # Speichern still eine Sperre aufgehoben. Ein ausdrückliches ``null`` ist
    # weiter „unbegrenzt“.
    genannt = req.model_dump(exclude_unset=True)
    bisher = ai_limit_service.get_role_limit(db, role.id)
    values = {
        feld: genannt[feld] if feld in genannt else (getattr(bisher, feld) if bisher else None)
        for feld in ai_limit_service.LIMIT_FIELDS
    }
    allow_all_models = (
        bool(genannt["allow_all_models"])
        if "allow_all_models" in genannt
        else (bisher.allow_all_models if bisher else True)
    )
    router_only = (
        bool(genannt["router_only"])
        if "router_only" in genannt
        else (bool(getattr(bisher, "router_only", False)) if bisher else False)
    )
    soft_cap_downgrade = (
        bool(genannt["soft_cap_downgrade"])
        if "soft_cap_downgrade" in genannt
        else (bool(getattr(bisher, "soft_cap_downgrade", False)) if bisher else False)
    )
    # Wie bei `allow_all_models`: ein fehlendes Feld behaelt den gespeicherten
    # Wert. Ein ausdrueckliches ``null`` heisst hier „nichts hinterlegt“ —
    # dann gilt der Standarddeckel, nicht „unbegrenzt“.
    deckel = (
        genannt["max_context_tokens"]
        if "max_context_tokens" in genannt
        else (bisher.max_context_tokens if bisher else None)
    )
    try:
        ai_limit_service.set_role_limit(
            db,
            role.id,
            values,
            allow_all_models=allow_all_models,
            router_only=router_only,
            soft_cap_downgrade=soft_cap_downgrade,
        )
        ai_limit_service.set_role_context_ceiling(db, role.id, deckel)
        if "model_access" in genannt and genannt["model_access"] is not None:
            ai_limit_service.set_role_model_access(db, role.id, genannt["model_access"])
        # Ein leeres Feld heisst in jedem Feld „unbegrenzt“ — seit dem
        # 05.10.2026 auch bei ``max_memory_entries``. Vorher stand das
        # Memory-Feld hier getrennt unter ``unset_fields``, weil es beim Merken
        # zur Systemgrenze wurde; ein aelterer Trail kann diesen Schluessel
        # deshalb noch tragen.
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="ai.role_limits.updated",
            target_type="role",
            target_id=role.id,
            details={
                "configured_fields": list(ai_limit_service.LIMIT_FIELDS),
                "unlimited_fields": sorted(
                    field for field, value in values.items() if value is None
                ),
                "allow_all_models": allow_all_models,
                # Nicht `max_context_tokens`: `audit_service` maskiert jeden
                # Schlüssel mit „token“, und im Trail stünde dann „[redacted]“
                # statt der eingestellten Zahl.
                "max_context": deckel,
            },
        )
        db.commit()
        db.refresh(role)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="KI-Limits konnten wegen einer gleichzeitigen Änderung nicht gespeichert werden",
        ) from exc
    return _role_response(db, role)


@router.get("/settings/web-search", response_model=AiWebSearchStatus)
def get_web_search_status(
    _: User = Depends(require_global("panel.settings.read")),
) -> AiWebSearchStatus:
    """Zustand der zentralen Maunting-Search- und KI-Websuch-Konfiguration."""
    from services import ai_web_search_service

    return AiWebSearchStatus(
        configured=ai_web_search_service.is_configured(),
        search_engine_configured=ai_web_search_service.is_search_engine_configured(),
        ai_enabled=ai_web_search_service.ai_web_search_enabled(),
        has_api_key=ai_web_search_service.api_key() is not None,
        external_apis_on_custom=ai_web_search_service.external_apis_on_custom_searxng(),
        searxng_url=ai_web_search_service.searxng_url(),
        default_searxng_url=ai_web_search_service.default_searxng_url(),
        is_default_searxng=ai_web_search_service.is_default_searxng(),
        custom_searxng_url=ai_web_search_service.custom_searxng_url(),
        sidecar_running=ai_web_search_service.is_sidecar_running(),
    )


@router.put("/settings/web-search", response_model=AiWebSearchStatus)
def set_web_search_key(
    payload: AiWebSearchKeyUpdate,
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiWebSearchStatus:
    """Hinterlegt oder entfernt den Such-API-Schluessel, die SearXNG-URL und den KI-Schalter."""
    from services import ai_web_search_service

    feldfreigabe = payload.model_fields_set

    if "api_key" in feldfreigabe:
        secret = payload.api_key.get_secret_value() if payload.api_key is not None else ""
        try:
            ai_web_search_service.store_api_key(secret)
        except DisSidecarError as exc:
            raise HTTPException(
                status_code=503, detail="Suchschluessel konnte nicht sicher gespeichert werden"
            ) from exc

    if "searxng_url" in feldfreigabe:
        ai_web_search_service.store_searxng_url(payload.searxng_url or "")

    if payload.ai_enabled is not None:
        ai_web_search_service.store_ai_web_search_enabled(payload.ai_enabled)

    if payload.external_apis_on_custom is not None:
        ai_web_search_service.store_external_apis_on_custom_searxng(payload.external_apis_on_custom)

    configured = ai_web_search_service.is_configured()
    search_engine_configured = ai_web_search_service.is_search_engine_configured()
    ai_enabled = ai_web_search_service.ai_web_search_enabled()
    has_api_key = ai_web_search_service.api_key() is not None
    s_url = ai_web_search_service.searxng_url()

    with SessionLocal() as audit_db:
        audit_service.record_privileged_action(
            audit_db,
            user_id=actor.id,
            action="ai.web_search.key.updated",
            target_type="panel_setting",
            target_id=None,
            details={
                "configured": configured,
                "search_engine_configured": search_engine_configured,
                "ai_enabled": ai_enabled,
                "has_api_key": has_api_key,
                "has_searxng": bool(s_url),
            },
        )
        audit_db.commit()
    return AiWebSearchStatus(
        configured=configured,
        search_engine_configured=search_engine_configured,
        ai_enabled=ai_enabled,
        has_api_key=has_api_key,
        external_apis_on_custom=ai_web_search_service.external_apis_on_custom_searxng(),
        searxng_url=s_url,
        default_searxng_url=ai_web_search_service.default_searxng_url(),
        is_default_searxng=ai_web_search_service.is_default_searxng(),
        custom_searxng_url=ai_web_search_service.custom_searxng_url(),
        sidecar_running=ai_web_search_service.is_sidecar_running(),
    )


@router.get("/settings/satellite", response_model=AiSatelliteStatus)
def get_satellite_status(
    _: User = Depends(require_global("panel.settings.read")),
) -> AiSatelliteStatus:
    """Nur ob Satellitendaten konfiguriert sind — nie Zugangsdaten selbst."""
    from services import ai_satellite_service

    return AiSatelliteStatus(configured=ai_satellite_service.is_configured())


@router.put("/settings/satellite", response_model=AiSatelliteStatus)
def set_satellite_credentials(
    payload: AiSatelliteCredentialsUpdate,
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiSatelliteStatus:
    """Hinterlegt oder entfernt die Copernicus CDSE Zugangsdaten.

    Ein leeres Feldpaar entfernt sie — dann zeigt die Regionsanalyse wieder
    das Kartenbild statt der neuesten Sentinel-2-Szene.
    """
    from services import ai_satellite_service

    cid = payload.client_id.get_secret_value() if payload.client_id else ""
    csec = payload.client_secret.get_secret_value() if payload.client_secret else ""
    try:
        ai_satellite_service.store_credentials(cid, csec)
    except DisSidecarError as exc:
        raise HTTPException(
            status_code=503,
            detail="Satelliten-Zugangsdaten konnten nicht sicher gespeichert werden",
        ) from exc

    configured = ai_satellite_service.is_configured()
    with SessionLocal() as audit_db:
        audit_service.record_privileged_action(
            audit_db,
            user_id=actor.id,
            action="ai.satellite.credentials.updated",
            target_type="panel_setting",
            target_id=None,
            details={"configured": configured},
        )
        audit_db.commit()
    return AiSatelliteStatus(configured=configured)


@router.get("/settings/maptiler", response_model=AiMapTilerStatus)
def get_maptiler_status(
    _: User = Depends(require_global("panel.settings.read")),
) -> AiMapTilerStatus:
    """Meldet nur, ob ein optionaler MapTiler-Browser-Key hinterlegt ist."""
    from services import ai_maptiler_service

    return AiMapTilerStatus(configured=ai_maptiler_service.is_configured())


@router.put("/settings/maptiler", response_model=AiMapTilerStatus)
def set_maptiler_key(
    payload: AiMapTilerKeyUpdate,
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiMapTilerStatus:
    from services import ai_maptiler_service

    key = payload.api_key.get_secret_value() if payload.api_key else ""
    if key.strip():
        ok, detail = ai_maptiler_service.validate_browser_key(key)
        if not ok:
            raise HTTPException(status_code=400, detail=detail or "MapTiler-Key ungueltig")
    try:
        ai_maptiler_service.store_browser_key(key)
    except DisSidecarError as exc:
        raise HTTPException(
            status_code=503,
            detail="MapTiler-Schluessel konnte nicht sicher gespeichert werden",
        ) from exc

    configured = ai_maptiler_service.is_configured()
    with SessionLocal() as audit_db:
        audit_service.record_privileged_action(
            audit_db,
            user_id=actor.id,
            action="ai.maptiler.key.updated",
            target_type="panel_setting",
            target_id=None,
            details={"configured": configured},
        )
        audit_db.commit()
    return AiMapTilerStatus(configured=configured)


@router.get("/maptiler/config", response_model=AiMapTilerMapConfig)
def get_maptiler_map_config(
    _: User = Depends(require_global("ai.satellite.use")),
) -> AiMapTilerMapConfig:
    """Liefert den bewusst origin-beschraenkten Browser-Key nur fuer die Karte."""
    from services import ai_maptiler_service

    config = ai_maptiler_service.browser_map_config()
    if not config:
        return AiMapTilerMapConfig(configured=False)
    return AiMapTilerMapConfig(configured=True, style_url=config["style_url"])


@router.get("/geo/image")
def get_regional_image(
    kind: str = Query(..., pattern="^(map|scene)$"),
    bbox: str | None = Query(None, max_length=120),
    shape: str = Query("landscape", pattern="^(landscape|portrait|square)$"),
    scene_id: str | None = Query(None, min_length=1, max_length=128),
    _: User = Depends(require_global("ai.satellite.use")),
) -> Response:
    """Das Bild einer Regionsanalyse, vom Panel geholt (``ai_geo_image_service``).

    Der Browser fragt nur hier und nie ArcGIS oder Copernicus selbst. Eine
    Adresse nimmt die Route nicht an: ``map`` bekommt einen Ausschnitt — den
    der Analyse oder den, auf den die Kamera gezoomt hat — und eine der drei
    Bildformen, ``scene`` die ID einer gerade gefundenen Szene.
    """
    from services import ai_geo_image_service

    try:
        if kind == "map":
            try:
                werte = [float(teil) for teil in (bbox or "").split(",")]
            except ValueError:
                werte = []
            if len(werte) != 4:
                raise HTTPException(status_code=422, detail="AI_GEO_IMAGE_BBOX_INVALID")
            min_lon, min_lat, max_lon, max_lat = werte
            if not (-180 <= min_lon < max_lon <= 180 and -90 <= min_lat < max_lat <= 90):
                raise HTTPException(status_code=422, detail="AI_GEO_IMAGE_BBOX_INVALID")
            ausschnitt = ai_geo_image_service.image_bbox(
                werte, (min_lat + max_lat) / 2, (min_lon + max_lon) / 2,
            )
            daten, medientyp = ai_geo_image_service.map_image(ausschnitt, shape)
        else:
            if not scene_id:
                raise HTTPException(status_code=422, detail="AI_GEO_IMAGE_SCENE_MISSING")
            daten, medientyp = ai_geo_image_service.scene_image(scene_id)
    except ai_geo_image_service.GeoImageUnavailable as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return Response(
        content=daten,
        media_type=medientyp,
        headers={"Cache-Control": "private, max-age=900", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/settings/tomtom", response_model=AiTomTomStatus)
def get_tomtom_status(
    _: User = Depends(require_global("panel.settings.read")),
) -> AiTomTomStatus:
    """Meldet nur, ob der serverseitige TomTom-Schluessel hinterlegt ist."""
    from services import ai_regional_connectors_service

    return AiTomTomStatus(configured=ai_regional_connectors_service.is_tomtom_configured())


@router.put("/settings/tomtom", response_model=AiTomTomStatus)
def set_tomtom_key(
    payload: AiTomTomKeyUpdate,
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiTomTomStatus:
    from services import ai_regional_connectors_service

    key = payload.api_key.get_secret_value() if payload.api_key else ""
    try:
        ai_regional_connectors_service.store_tomtom_key(key)
    except DisSidecarError as exc:
        raise HTTPException(
            status_code=503,
            detail="TomTom-Schluessel konnte nicht sicher gespeichert werden",
        ) from exc

    configured = ai_regional_connectors_service.is_tomtom_configured()
    with SessionLocal() as audit_db:
        audit_service.record_privileged_action(
            audit_db,
            user_id=actor.id,
            action="ai.tomtom.key.updated",
            target_type="panel_setting",
            target_id=None,
            details={"configured": configured},
        )
        audit_db.commit()
    return AiTomTomStatus(configured=configured)


@router.post("/settings/tomtom/test", response_model=AiTomTomStatus)
def test_tomtom_connection(
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiTomTomStatus:
    """Prueft den hinterlegten Schluessel nach einer ausdruecklichen Panel-Aktion."""
    from services import ai_regional_connectors_service

    result = ai_regional_connectors_service.traffic(52.5200, 13.4050)
    status = result.get("status")
    reason = result.get("reason")
    safe_status = status if status in {"available", "not_configured", "unavailable"} else "unavailable"
    safe_reason = reason if reason in {
        "invalid_key", "traffic_not_enabled", "no_coverage", "rate_limited",
        "network_error", "provider_error", "invalid_response",
    } else None
    with SessionLocal() as audit_db:
        audit_service.record_privileged_action(
            audit_db, user_id=actor.id, action="ai.tomtom.connection.tested",
            target_type="panel_setting", target_id=None,
            details={"status": safe_status, "reason": safe_reason},
        )
        audit_db.commit()
    return AiTomTomStatus(
        configured=ai_regional_connectors_service.is_tomtom_configured(),
        traffic_status=safe_status,
        reason=safe_reason,
    )


@router.get("/settings/learning", response_model=AiLearningPolicyStatus)
def get_learning_policy(
    db: Session = Depends(get_db),
    _: User = Depends(require_global("panel.settings.read")),
) -> AiLearningPolicyStatus:
    from services import ai_learning_policy, ai_skill_service

    return AiLearningPolicyStatus(
        policy=ai_learning_policy.policy(),
        pending_count=len(ai_skill_service.pending_skills(db)),
    )


@router.put("/settings/learning", response_model=AiLearningPolicyStatus)
def set_learning_policy(
    payload: AiLearningPolicyUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiLearningPolicyStatus:
    """Legt fest, ob und wie die KI global gueltige Skills anlegen darf.

    Ein globaler Skill wirkt fuer jeden Benutzer des Panels, bei einem Hoster
    also fuer alle Kunden. Das ist die einzige Stelle, an der ein Gespraech
    Text in den Kontext fremder Gespraeche bringen kann — deshalb eine eigene
    Entscheidung des Betreibers und keine Voreinstellung im Code.
    """
    from services import ai_learning_policy, ai_skill_service

    try:
        current = ai_learning_policy.set_policy(payload.policy)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Unbekannte Lernpolitik") from exc

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="ai.learning.policy.updated",
        target_type="panel_setting",
        target_id=None,
        details={"policy": current},
    )
    db.commit()
    return AiLearningPolicyStatus(
        policy=current, pending_count=len(ai_skill_service.pending_skills(db))
    )


@router.get("/settings/guardian", response_model=AiGuardianPolicyStatus)
def get_guardian_policy(
    _: User = Depends(require_global("panel.settings.read")),
) -> AiGuardianPolicyStatus:
    """Ob die KI mit der Guardian Engine interagieren darf."""
    from services import ai_guardian_settings

    return AiGuardianPolicyStatus(
        enabled=ai_guardian_settings.is_guardian_ai_enabled()
    )


@router.put("/settings/guardian", response_model=AiGuardianPolicyStatus)
def set_guardian_policy(
    payload: AiGuardianPolicyUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiGuardianPolicyStatus:
    """Schaltet die Guardian-KI-Integration panelweit an oder aus.

    Ist sie aus, arbeitet die Guardian Engine vollkommen autark und isoliert
    ohne KI — es werden keine KI-Token verbraucht und keine automatischen
    Heilungsläufe gestartet.
    """
    from services import ai_guardian_settings

    enabled = ai_guardian_settings.set_guardian_ai_enabled(payload.enabled)

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="ai.guardian.integration.updated",
        target_type="panel_setting",
        target_id=None,
        details={"enabled": enabled},
    )
    db.commit()
    return AiGuardianPolicyStatus(enabled=enabled)



@router.get("/settings/context", response_model=AiContextPolicyStatus)
def get_context_policy(
    _: User = Depends(require_global("panel.settings.read")),
) -> AiContextPolicyStatus:
    from services import ai_context_window, ai_embedding_service

    return AiContextPolicyStatus(
        compaction_percent=ai_context_window.schwelle_prozent(),
        min_percent=ai_context_window.MIN_SCHWELLE,
        max_percent=ai_context_window.MAX_SCHWELLE,
        # Der einzige Ort, an dem der Betreiber erfährt, dass die
        # Bedeutungssuche des Gedächtnisses gerade nicht läuft. `is_ready`
        # lädt nichts nach und kostet höchstens zwei Dateiblicke.
        memory_search_ready=ai_embedding_service.is_ready(),
    )


@router.put("/settings/context", response_model=AiContextPolicyStatus)
def set_context_policy(
    payload: AiContextPolicyUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiContextPolicyStatus:
    """Ab wieviel Prozent des Kontextfensters zusammengefasst wird.

    Die Abwaegung dahinter ist Kosten gegen Gedaechtnis, und sie faellt bei
    einem Hoster anders aus als bei einer Privatinstallation: frueh falten heisst
    kleinere und billigere Anfragen, spaet falten heisst, dass die KI mehr vom
    Gespraech woertlich vor sich hat. Beides ist vertretbar — deshalb eine
    Einstellung und keine Konstante.

    Sie wirkt panelweit und nicht je Rolle: sonst waere dieselbe Unterhaltung
    je nachdem, wer sie zuletzt fortgesetzt hat, verschieden stark gefaltet.
    """
    from services import ai_context_window, ai_embedding_service

    try:
        current = ai_context_window.set_schwelle_prozent(payload.compaction_percent)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Ungueltige Faltmarke") from exc

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="ai.context.compaction.updated",
        target_type="panel_setting",
        target_id=None,
        details={"compaction_percent": current},
    )
    db.commit()
    return AiContextPolicyStatus(
        compaction_percent=current,
        min_percent=ai_context_window.MIN_SCHWELLE,
        max_percent=ai_context_window.MAX_SCHWELLE,
        memory_search_ready=ai_embedding_service.is_ready(),
    )


def _memory_search_status(db: Session) -> AiMemorySearchStatus:
    from services import ai_embedding_service

    cfg = ai_embedding_service.konfiguration(db)
    return AiMemorySearchStatus(
        fallback=cfg["fallback"],
        available=ai_embedding_service.zugaenge_mit_schluessel(db),
        local_ready=ai_embedding_service.lokal_bereit(),
        ready=ai_embedding_service.is_ready(),
        mode=cfg["mode"],
        provider_id=cfg["provider_id"],
        model=cfg["model"],
        active_model=ai_embedding_service.aktives_modell(db=db),
        providers=ai_embedding_service.verfuegbare_anbieter(db),
    )


@router.get("/settings/memory-search", response_model=AiMemorySearchStatus)
def get_memory_search_policy(
    db: Session = Depends(get_db),
    _: User = Depends(require_global("panel.settings.read")),
) -> AiMemorySearchStatus:
    return _memory_search_status(db)


@router.put("/settings/memory-search", response_model=AiMemorySearchStatus)
def set_memory_search_policy(
    payload: AiMemorySearchUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiMemorySearchStatus:
    """Konfiguriert Modus (lokal zuerst / nur lokal / nur Anbieter), Provider und Modell."""
    from models import AiProvider
    from services import ai_embedding_service

    if payload.mode is not None:
        provider_id = payload.provider_id
        model = (payload.model or "").strip() or None
        if payload.mode != "local_only" and provider_id is not None:
            prov = db.get(AiProvider, provider_id)
            if prov is None or not prov.enabled or prov.provider_kind not in ai_embedding_service.EMBEDDING_FAEHIGE_ARTEN:
                raise HTTPException(
                    status_code=400,
                    detail="Gewaehlter Anbieter ist nicht aktiv oder unterstuetzt keine Embeddings.",
                )
        if payload.mode == "provider_only" and (provider_id is None or not model):
            raise HTTPException(
                status_code=400,
                detail="Im Modus 'provider_only' muessen Anbieter und Embedding-Modell gewaehlt sein.",
            )
        cfg = ai_embedding_service.set_konfiguration(
            db,
            mode=payload.mode,
            provider_id=None if payload.mode == "local_only" else provider_id,
            model=None if payload.mode == "local_only" else model,
        )
        details: dict = {
            "mode": cfg["mode"],
            "provider_id": cfg["provider_id"],
            "model": cfg["model"],
        }
    elif payload.fallback is not None:
        gewaehlt = ai_embedding_service.set_rueckfall(
            None if payload.fallback == "off" else payload.fallback, db
        )
        details = {"fallback": gewaehlt or "off"}
    else:
        raise HTTPException(status_code=400, detail="Weder 'mode' noch 'fallback' angegeben.")

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="ai.memory_search.fallback.updated",
        target_type="panel_setting",
        target_id=None,
        details=details,
    )
    db.commit()
    return _memory_search_status(db)


def _worker_policy_status() -> AiWorkerPolicyStatus:
    from services import ai_worker_limits

    return AiWorkerPolicyStatus(
        max_parallel_workers=ai_worker_limits.max_worker_je_benutzer(),
        rounds_per_worker=ai_worker_limits.rundenbudget_je_worker(),
        read_rounds_per_run=ai_worker_limits.leserunden_je_lauf(),
        write_rounds_per_run=ai_worker_limits.schreibrunden_je_lauf(),
        max_same_tool_calls=ai_worker_limits.max_gleiche_aufrufe(),
        max_polling_calls=ai_worker_limits.max_polling_aufrufe(),
        autonomy_default_max_actions_per_hour=ai_worker_limits.autonomie_aktionen_pro_stunde(),
        tool_mode=ai_worker_limits.werkzeugmodus(),
        min_workers=ai_worker_limits.MIN_WORKER,
        max_workers=ai_worker_limits.MAX_WORKER,
        min_rounds=ai_worker_limits.MIN_RUNDEN,
        max_rounds=ai_worker_limits.MAX_RUNDEN,
        min_read_rounds=ai_worker_limits.MIN_LESERUNDEN,
        max_read_rounds=ai_worker_limits.MAX_LESERUNDEN,
        min_write_rounds=ai_worker_limits.MIN_SCHREIBRUNDEN,
        max_write_rounds=ai_worker_limits.MAX_SCHREIBRUNDEN,
        min_same_tool_calls=ai_worker_limits.MIN_GLEICHE_AUFRUFE,
        max_same_tool_calls_limit=ai_worker_limits.MAX_GLEICHE_AUFRUFE,
        min_polling_calls=ai_worker_limits.MIN_POLLING_AUFRUFE,
        max_polling_calls_limit=ai_worker_limits.MAX_POLLING_AUFRUFE,
        min_autonomy_actions=ai_worker_limits.MIN_AUTONOMIE_AKTIONEN,
        max_autonomy_actions=ai_worker_limits.MAX_AUTONOMIE_AKTIONEN,
    )


@router.get("/settings/worker", response_model=AiWorkerPolicyStatus)
def get_worker_policy(
    _: User = Depends(require_global("panel.settings.read")),
) -> AiWorkerPolicyStatus:
    return _worker_policy_status()


@router.put("/settings/worker", response_model=AiWorkerPolicyStatus)
def set_worker_policy(
    payload: AiWorkerPolicyUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiWorkerPolicyStatus:
    """Die zentralen Betreiber-Deckel fuer Worker, Agenten-Loops und Autonomie."""
    from services import ai_worker_limits

    try:
        ai_worker_limits.set_max_worker_je_benutzer(payload.max_parallel_workers)
        ai_worker_limits.set_rundenbudget_je_worker(payload.rounds_per_worker)
        if payload.read_rounds_per_run is not None:
            ai_worker_limits.set_leserunden_je_lauf(payload.read_rounds_per_run)
        if payload.write_rounds_per_run is not None:
            ai_worker_limits.set_schreibrunden_je_lauf(payload.write_rounds_per_run)
        if payload.max_same_tool_calls is not None:
            ai_worker_limits.set_max_gleiche_aufrufe(payload.max_same_tool_calls)
        if payload.max_polling_calls is not None:
            ai_worker_limits.set_max_polling_aufrufe(payload.max_polling_calls)
        if payload.autonomy_default_max_actions_per_hour is not None:
            ai_worker_limits.set_autonomie_aktionen_pro_stunde(
                payload.autonomy_default_max_actions_per_hour
            )
        if payload.tool_mode is not None:
            ai_worker_limits.set_werkzeugmodus(payload.tool_mode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Ungültiger Agenten-Deckel") from exc

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="ai.worker.limits.updated",
        target_type="panel_setting",
        target_id=None,
        details=payload.model_dump(exclude_none=True),
    )
    db.commit()
    return _worker_policy_status()


@router.get("/limits/me", response_model=EffectiveAiLimitsResponse)
def get_my_effective_limits(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EffectiveAiLimitsResponse:
    """Zeigt eigene effektive Grenzen; Nutzung bleibt separat permission-gated."""
    limits = ai_limit_service.resolve_effective_limits(db, user)
    return EffectiveAiLimitsResponse(
        role_ids=effective_user_role_ids(db, user),
        **limits.__dict__,
    )


def _kostenpolitik() -> AiCostPolicyStatus:
    """Waehrung und Kurs fuer die Anzeige — haengt an jeder Verbrauchsantwort.

    Hier stand einmal ``_cents``, eine Umrechnung von Mikroeinheiten in
    aufgerundete Cent. Sie ist entfallen: fuer eine Monatssumme war sie
    harmlos, fuer eine einzelne Anfrage nicht. Die meisten kosten weniger als
    einen Cent, und aufgerundet sah jede gleich teuer aus — genau die Ansicht,
    mit der sich eine Rechnung nicht pruefen laesst. Die API liefert jetzt
    durchgehend Mikroeinheiten, gerundet wird erst beim Anzeigen.
    """
    politik = ai_kosten.politik()
    return AiCostPolicyStatus(
        currency=politik.waehrung,
        usd_rate=format(politik.kurs, "f"),
        available_currencies=list(ai_kosten.WAEHRUNGEN),
        min_rate=format(ai_kosten.MIN_KURS, "f"),
        max_rate=format(ai_kosten.MAX_KURS, "f"),
    )


def _entry(row: ai_usage_service.AiUsageSummary) -> AiUsageEntry:
    return AiUsageEntry(
        user_id=row.user_id,
        username=row.username,
        tokens_5h=row.tokens_5h,
        tokens_today=row.tokens_today,
        tokens_week=row.tokens_week,
        tokens_month=row.tokens_month,
        cost_month_micro_usd=row.cost_month_microunits,
        requests_month=row.requests_month,
        last_request_at=row.last_request_at,
        realtime_seconds_month=row.realtime_seconds_month,
        dictation_seconds_month=row.dictation_seconds_month,
    )


def _event(row: ai_usage_service.AiUsageEventRow) -> AiUsageEventEntry:
    return AiUsageEventEntry(**row.__dict__)


@router.get("/usage/me", response_model=AiUsageMine)
def get_my_usage(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AiUsageMine:
    """Der eigene Verbrauch mit den eigenen Grenzen daneben.

    Bewusst **ohne** Sonderrecht: es sind die eigenen Zahlen, und wer wissen
    will, warum die KI ihn abgewiesen hat, muss sie sehen duerfen. Der Zugang
    zur KI selbst haengt an `ai.chat.use`; das hier ist die Rechnung dazu.
    """
    limits = ai_limit_service.resolve_effective_limits(db, user)
    resets = ai_usage_service.next_window_resets(db, user.id, limits)
    return AiUsageMine(
        **_entry(ai_usage_service.usage_for_user(db, user)).model_dump(),
        limits=EffectiveAiLimitsResponse(
            role_ids=effective_user_role_ids(db, user), **limits.__dict__
        ),
        cost_policy=_kostenpolitik(),
        **resets,
    )


@router.get("/usage/me/events", response_model=AiUsageEvents)
def get_my_usage_events(
    limit: int = Query(default=ai_usage_service.STANDARD_EVENT_LIMIT, ge=1, le=ai_usage_service.MAX_EVENT_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AiUsageEvents:
    """Die eigenen Anfragen einzeln — der Nachweis hinter den eigenen Summen.

    Ohne Sonderrecht, aus demselben Grund wie `/usage/me`: es sind die eigenen
    Zahlen. Und es sind die, mit denen sich „das kann nicht stimmen" ueberhaupt
    erst pruefen laesst — Zeile fuer Zeile gegen das Dashboard des Anbieters,
    mit der Spalte, die sagt, ob ueberhaupt gemessen wurde.
    """
    rows, mehr = ai_usage_service.usage_events(db, user_id=user.id, limit=limit, offset=offset)
    return AiUsageEvents(
        entries=[_event(row) for row in rows],
        has_more=mehr,
        cost_policy=_kostenpolitik(),
    )


@router.get("/usage/events", response_model=AiUsageEvents)
def get_usage_events(
    limit: int = Query(default=ai_usage_service.STANDARD_EVENT_LIMIT, ge=1, le=ai_usage_service.MAX_EVENT_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(require_global("ai.usage.read.all")),
) -> AiUsageEvents:
    """Die Anfragen **aller** Benutzer einzeln.

    An demselben Key wie die Uebersicht darueber und nicht an
    `panel.settings.read`: wer fremde Verbraeuche sieht, sieht fremdes
    Nutzungsverhalten — hier sogar zeitlich aufgeloest. Das ist eine eigene
    Entscheidung des Betreibers und kein Nebeneffekt einer Leseberechtigung
    fuer Einstellungen.
    """
    rows, mehr = ai_usage_service.usage_events(db, user_id=None, limit=limit, offset=offset)
    return AiUsageEvents(
        entries=[_event(row) for row in rows],
        has_more=mehr,
        cost_policy=_kostenpolitik(),
    )


@router.get("/usage", response_model=AiUsageOverview)
def get_usage_overview(
    db: Session = Depends(get_db),
    _: User = Depends(require_global("ai.usage.read.all")),
) -> AiUsageOverview:
    """Der Verbrauch **aller** Benutzer — die Wirkung von `ai.usage.read.all`.

    Der Key stand seit dem ersten Entwurf im Katalog und wurde an keiner Stelle
    geprueft; der Rollen-Editor musste ihn als „noch ohne Funktion“ beschriften.
    Das ist derselbe Fall wie frueher bei `ai.web_search.use`: ein Schalter, der
    nichts bewirkt, ist schlimmer als ein fehlender — der Betreiber haelt etwas
    fuer vergeben oder entzogen, was gar nicht existiert.

    Bewusst **nicht** an `panel.settings.read` gehaengt, obwohl die Ansicht dort
    steht: wer Verbraeuche einsehen darf, sieht damit das Nutzungsverhalten
    fremder Kunden. Das ist eine eigene Entscheidung und kein Nebeneffekt der
    Einstellungsberechtigung — genau deswegen gibt es den eigenen Key.
    """
    rows = ai_usage_service.usage_overview(db)
    entries = [_entry(row) for row in rows]
    return AiUsageOverview(
        entries=entries,
        total_tokens_month=sum(entry.tokens_month for entry in entries),
        total_cost_month_micro_usd=sum(row.cost_month_microunits for row in rows),
        cost_policy=_kostenpolitik(),
    )


@router.get("/settings/cost", response_model=AiCostPolicyStatus)
def get_cost_policy(
    _: User = Depends(require_global("panel.settings.read")),
) -> AiCostPolicyStatus:
    return _kostenpolitik()


@router.put("/settings/cost", response_model=AiCostPolicyStatus)
def set_cost_policy(
    payload: AiCostPolicyUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    _: None = Depends(verify_csrf),
) -> AiCostPolicyStatus:
    """In welcher Waehrung der Betreiber seine KI-Kosten liest.

    Ausdruecklich nur die **Anzeige**. Gebucht wird weiter in US-Cent, weil der
    Anbieter in USD abrechnet; eine Umrechnung vor der Buchung waere eine
    zweite Fehlerquelle, und ein Kurs, der sich taeglich aendert, wuerde
    rueckwirkend Zeilen veraendern, die laengst bezahlt sind.

    Der Kurs kommt vom Betreiber und nicht aus dem Netz. Ein Kursdienst waere
    ein weiterer Fremdzugriff, den ein selbstgehostetes Panel weder erklaeren
    noch abschalten kann — fuer eine Zahl, die niemand auf den Cent braucht.
    """
    try:
        politik = ai_kosten.setzen(
            neue_waehrung=payload.currency, neuer_kurs=payload.usd_rate
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="ai.cost.policy.updated",
        target_type="panel_setting",
        target_id=None,
        details={"currency": politik.waehrung, "usd_rate": format(politik.kurs, "f")},
    )
    db.commit()
    return _kostenpolitik()


@router.get("/settings/desktop", response_model=AiDesktopSettings)
def get_desktop_settings(
    user: User = Depends(require_global("ai.desktop.use")),
) -> AiDesktopSettings:
    from models.user import systembereich_des_benutzers

    return AiDesktopSettings(systembereich=systembereich_des_benutzers(user))


@router.put("/settings/desktop", response_model=AiDesktopSettings)
def set_desktop_settings(
    payload: AiDesktopSettings,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.desktop.use")),
    _: None = Depends(verify_csrf),
) -> AiDesktopSettings:
    """Setzt den Systembereich — **nur fuer den Aufrufer selbst**.

    Es gibt hier bewusst keinen Weg, die Einstellung eines fremden Kontos zu
    aendern. Sie entscheidet, ob eine KI in Windows-Ordnern arbeiten darf; wer
    sie fuer andere setzen koennte, verschoebe fremde Grenzen. Dieselbe Regel
    wie bei den Autonomie-Freigaben (`routers/ai_autonomy.py`).

    Das verlangte Recht ist `ai.desktop.use` und nicht `panel.settings.write`:
    eingestellt wird nichts am Panel, sondern die eigene Reichweite am eigenen
    Rechner. Wer die KI dort gar nicht benutzen darf, hat hier nichts zu
    entscheiden.
    """
    user.ai_desktop_systembereich = payload.systembereich
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="ai.desktop.systembereich.updated",
        target_type="user",
        target_id=user.id,
        details={"systembereich": payload.systembereich},
    )
    db.commit()
    return AiDesktopSettings(systembereich=payload.systembereich)


@router.get("/settings/personalization", response_model=AiPersonalizationSettings)
def get_personalization_settings(
    user: User = Depends(require_global("ai.chat.use")),
) -> AiPersonalizationSettings:
    """Liest die persoenlichen KI-Stilvorgaben des angemeldeten Kontos."""
    from models.user import ai_style_preset_des_benutzers

    return AiPersonalizationSettings(
        style_preset=ai_style_preset_des_benutzers(user),
        custom_instructions=getattr(user, "ai_custom_instructions", None) or "",
    )


@router.put("/settings/personalization", response_model=AiPersonalizationSettings)
def update_personalization_settings(
    payload: AiPersonalizationSettings,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.chat.use")),
    _: None = Depends(verify_csrf),
) -> AiPersonalizationSettings:
    """Speichert Stil-Preset und eigene Hinweise fuer das eigene Konto."""
    bereinigt = payload.custom_instructions.strip()
    user.ai_style_preset = payload.style_preset
    user.ai_custom_instructions = bereinigt or None
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="ai.personalization.updated",
        target_type="user",
        target_id=user.id,
        details={
            "style_preset": payload.style_preset,
            "has_custom_instructions": bool(bereinigt),
            "custom_instructions_length": len(bereinigt),
        },
    )
    db.commit()
    return AiPersonalizationSettings(
        style_preset=payload.style_preset,
        custom_instructions=bereinigt,
    )
