"""REST-API für das Konto-Abo-Pass-System (`Maunting Pass` / `<Marke> Pass`)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_current_user, verify_csrf
from models import User
from services.panel_settings_service import passes_enabled
from services.permission_service import has_global_permission
from schemas.passes import (
    PassAdminAssignRequest,
    PassAdminRevokeRequest,
    PassAdminSubscriberEntry,
    PassAiProviderOption,
    PassCheckoutRequest,
    PassCheckoutResponse,
    PassesOverviewResponse,
    PassPlanCapabilitiesResponse,
    PassPlanCreateRequest,
    PassPlanResponse,
    PassPlanUpdateRequest,
    PassSubscriptionSummary,
    PassUserLookupEntry,
    PublicPassesCatalogResponse,
)
from services import pass_icon_service, pass_service
from services.media_gallery_service import MediaValidationError, build_webp_response


router = APIRouter(prefix="/api/passes", tags=["passes"])


def _handle_pass_error(exc: pass_service.PassServiceError) -> HTTPException:
    return HTTPException(
        status_code=getattr(exc, "status_code", status.HTTP_400_BAD_REQUEST),
        detail=str(exc),
    )


def _require_passes_use(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> User:
    if not passes_enabled(db=db):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Das Pass-Modul ist deaktiviert.",
        )
    if not has_global_permission(db, user, "passes.use"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Keine Berechtigung",
        )
    return user


def _require_passes_manage(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> User:
    if not passes_enabled(db=db):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Das Pass-Modul ist deaktiviert.",
        )
    if not has_global_permission(db, user, "passes.manage"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Keine Berechtigung",
        )
    return user


@router.get("/public", response_model=PublicPassesCatalogResponse)
def get_public_pass_catalog(db: Session = Depends(get_db)) -> dict:
    if not passes_enabled(db=db):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Das Pass-Modul ist deaktiviert.",
        )
    return pass_service.get_public_pass_catalog(db)


@router.get("/plans/{plan_id}/icon")
def get_pass_plan_icon(
    plan_id: int,
    request: Request,
    static: int = 0,
    v: str | None = None,
    db: Session = Depends(get_db),
) -> Response:
    if not passes_enabled(db=db):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Das Pass-Modul ist deaktiviert.",
        )
    try:
        raw, etag, is_versioned = pass_service.get_plan_icon_asset(
            db, plan_id, static=bool(static), version=v
        )
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc
    return build_webp_response(
        data=raw,
        etag=etag,
        if_none_match=request.headers.get("if-none-match"),
        versioned=is_versioned,
    )


@router.get("/plans/{plan_id}/capabilities", response_model=PassPlanCapabilitiesResponse)
def get_pass_plan_capabilities(plan_id: int, db: Session = Depends(get_db)) -> dict:
    """Laedt die Rechte einer Stufe nach — ohne Rollennamen oder interne IDs."""
    if not passes_enabled(db=db):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Das Pass-Modul ist deaktiviert.",
        )
    try:
        return pass_service.get_plan_capabilities(db, plan_id)
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.get("/overview", response_model=PassesOverviewResponse)
def get_passes_overview(
    db: Session = Depends(get_db),
    user: User = Depends(_require_passes_use),
) -> dict:
    return pass_service.get_passes_overview(db, user)


@router.post(
    "/checkout",
    response_model=PassCheckoutResponse,
    dependencies=[Depends(verify_csrf)],
)
def create_pass_checkout(
    payload: PassCheckoutRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_require_passes_use),
) -> dict:
    try:
        return pass_service.create_pass_checkout(
            db,
            user,
            plan_id=payload.plan_id,
            billing_interval=payload.billing_interval,
            target_username=payload.target_username,
            use_demo=payload.use_demo,
            coupon_code=payload.coupon_code,
            buyer_name=payload.buyer_name,
            buyer_street=payload.buyer_street,
            buyer_postal_code=payload.buyer_postal_code,
            buyer_city=payload.buyer_city,
            buyer_country=payload.buyer_country,
            buyer_email=payload.buyer_email,
            return_url=payload.return_url,
            cancel_url=payload.cancel_url,
            confirm_immediate_execution=payload.confirm_immediate_execution,
            confirm_withdrawal_loss=payload.confirm_withdrawal_loss,
        )
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.post(
    "/cancel",
    response_model=PassSubscriptionSummary,
    dependencies=[Depends(verify_csrf)],
)
def cancel_my_pass(
    db: Session = Depends(get_db),
    user: User = Depends(_require_passes_use),
) -> dict:
    try:
        return pass_service.cancel_my_pass_subscription(db, user)
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.post(
    "/reactivate",
    response_model=PassSubscriptionSummary,
    dependencies=[Depends(verify_csrf)],
)
def reactivate_my_pass(
    db: Session = Depends(get_db),
    user: User = Depends(_require_passes_use),
) -> dict:
    try:
        return pass_service.reactivate_my_pass_subscription(db, user)
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


# ── Admin-Verwaltung (`passes.manage`) ────────────────────────────────────────


@router.get("/admin/ai-providers", response_model=list[PassAiProviderOption])
def admin_list_pass_ai_providers(
    db: Session = Depends(get_db),
    _: User = Depends(_require_passes_manage),
) -> list[dict]:
    return pass_service.list_plan_ai_providers_admin(db)


@router.get("/admin/plans", response_model=list[PassPlanResponse])
def admin_list_plans(
    db: Session = Depends(get_db),
    _: User = Depends(_require_passes_manage),
) -> list[dict]:
    return pass_service.list_plans_admin(db)


@router.post(
    "/admin/plans",
    response_model=PassPlanResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_csrf)],
)
def admin_create_plan(
    payload: PassPlanCreateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_require_passes_manage),
) -> dict:
    try:
        return pass_service.create_plan_admin(db, actor, payload)
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.put(
    "/admin/plans/{plan_id}",
    response_model=PassPlanResponse,
    dependencies=[Depends(verify_csrf)],
)
def admin_update_plan(
    plan_id: int,
    payload: PassPlanUpdateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_require_passes_manage),
) -> dict:
    try:
        return pass_service.update_plan_admin(db, actor, plan_id, payload)
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.post(
    "/admin/plans/{plan_id}/icon",
    response_model=PassPlanResponse,
    dependencies=[Depends(verify_csrf)],
)
async def admin_upload_plan_icon(
    plan_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    actor: User = Depends(_require_passes_manage),
) -> dict:
    raw_bytes = await file.read(pass_icon_service.MAX_PASS_ICON_BYTES + 1)
    if len(raw_bytes) > pass_icon_service.MAX_PASS_ICON_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ungültige Dateigröße (erlaubt bis max. 5 MB).",
        )
    try:
        return pass_service.upload_plan_icon_admin(db, actor, plan_id, raw_bytes)
    except MediaValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=exc.message,
        ) from exc
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.delete(
    "/admin/plans/{plan_id}/icon",
    response_model=PassPlanResponse,
    dependencies=[Depends(verify_csrf)],
)
def admin_delete_plan_icon(
    plan_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_require_passes_manage),
) -> dict:
    try:
        return pass_service.delete_plan_icon_admin(db, actor, plan_id)
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.delete(
    "/admin/plans/{plan_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_csrf)],
)
def admin_delete_plan(
    plan_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_require_passes_manage),
) -> Response:
    try:
        pass_service.delete_plan_admin(db, actor, plan_id)
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/admin/plans/reset-defaults",
    response_model=list[PassPlanResponse],
    dependencies=[Depends(verify_csrf)],
)
def admin_reset_default_plans(
    db: Session = Depends(get_db),
    actor: User = Depends(_require_passes_manage),
) -> list[dict]:
    return pass_service.reset_default_plans_admin(db, actor)


@router.get("/admin/subscribers", response_model=list[PassAdminSubscriberEntry])
def admin_list_subscribers(
    db: Session = Depends(get_db),
    _: User = Depends(_require_passes_manage),
) -> list[dict]:
    return pass_service.list_subscribers_admin(db)


@router.get("/admin/users", response_model=list[PassUserLookupEntry])
def admin_search_users(
    q: str = Query(default="", max_length=64),
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
    _: User = Depends(_require_passes_manage),
) -> list[dict]:
    return pass_service.search_users_admin(db, query=q, limit=limit)


@router.post(
    "/admin/assign",
    response_model=PassAdminSubscriberEntry,
    dependencies=[Depends(verify_csrf)],
)
def admin_assign_plan(
    payload: PassAdminAssignRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_require_passes_manage),
) -> dict:
    try:
        return pass_service.assign_plan_admin(
            db,
            actor,
            username=payload.username,
            plan_id=payload.plan_id,
            duration_days=payload.duration_days,
            note=payload.note,
        )
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.post("/admin/revoke", dependencies=[Depends(verify_csrf)])
def admin_revoke_plan(
    payload: PassAdminRevokeRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_require_passes_manage),
) -> dict:
    try:
        return pass_service.revoke_plan_admin(
            db,
            actor,
            username=payload.username,
            reason=payload.reason,
        )
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc
