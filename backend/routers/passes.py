"""REST-API fuer das modulare Pass-System (Stufe 3a)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_current_user, verify_csrf
from models import User
from schemas.passes import (
    PassAdminGrantRequest,
    PassAdminUserOption,
    PassCheckinResponse,
    PassCheckoutRequest,
    PassCheckoutResponse,
    PassClaimResponse,
    PassCollectionResponse,
    PassCreateRequest,
    PassDetailResponse,
    PassesOverviewResponse,
    PassProgressResponse,
    PassQuestResponse,
    PassQuestUpdate,
    PassQuestWrite,
    PassRewardRevokeRequest,
    PassTierResponse,
    PassTierUpdate,
    PassTierWrite,
    PassUpdateRequest,
    UserPassRewardResponse,
)
from services import pass_service, permission_service
from services.panel_settings_service import passes_enabled

router = APIRouter(prefix="/api/passes", tags=["passes"])


def _require_passes_enabled() -> None:
    if not passes_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Das Pass-Modul ist deaktiviert.",
        )


def _passes_user(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> User:
    _require_passes_enabled()
    if not permission_service.has_global_permission(db, user, "passes.use"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Keine Berechtigung für das Pass-System (passes.use).",
        )
    return user


def _passes_admin(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> User:
    _require_passes_enabled()
    if not permission_service.has_global_permission(db, user, "passes.manage"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Keine Berechtigung für die Pass-Verwaltung (passes.manage).",
        )
    return user


def _handle_pass_error(exc: pass_service.PassServiceError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": str(exc)},
    )


# ── Nutzer-Endpunkte (passes.use) ────────────────────────────────────────────


@router.get("", response_model=PassesOverviewResponse)
def list_passes(
    include_archived: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(_passes_user),
) -> dict:
    return pass_service.get_passes_overview(
        db, user, include_archived=include_archived
    )


@router.get("/collection", response_model=PassCollectionResponse)
def get_my_collection(
    db: Session = Depends(get_db),
    user: User = Depends(_passes_user),
) -> dict:
    return pass_service.get_user_collection(db, user)


# ── Admin-Endpunkte (passes.manage) ──────────────────────────────────────────


@router.get("/admin/passes", response_model=list[PassDetailResponse])
def admin_list_passes(
    db: Session = Depends(get_db),
    _: User = Depends(_passes_admin),
) -> list[dict]:
    return pass_service.list_all_passes_admin(db)


@router.get("/admin/users", response_model=list[PassAdminUserOption])
def admin_search_users(
    q: str = "",
    limit: int = 40,
    db: Session = Depends(get_db),
    _: User = Depends(_passes_admin),
) -> list[dict]:
    return pass_service.search_users_admin(db, query=q, limit=limit)


@router.get(
    "/admin/users/{user_id}/rewards",
    response_model=list[UserPassRewardResponse],
)
def admin_list_user_rewards(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(_passes_admin),
) -> list[dict]:
    try:
        return pass_service.list_user_rewards_admin(db, user_id)
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.post(
    "/admin/passes",
    response_model=PassDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def admin_create_pass(
    payload: PassCreateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.create_pass_admin(db, actor, payload)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.patch("/admin/passes/{pass_id}", response_model=PassDetailResponse)
def admin_update_pass(
    pass_id: int,
    payload: PassUpdateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.update_pass_admin(db, actor, pass_id, payload)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.delete(
    "/admin/passes/{pass_id}", status_code=status.HTTP_204_NO_CONTENT
)
def admin_delete_pass(
    pass_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> Response:
    try:
        pass_service.delete_pass_admin(db, actor, pass_id)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/admin/passes/{pass_id}/tiers",
    response_model=PassTierResponse,
    status_code=status.HTTP_201_CREATED,
)
def admin_create_tier(
    pass_id: int,
    payload: PassTierWrite,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.create_tier_admin(db, actor, pass_id, payload)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.patch("/admin/tiers/{tier_id}", response_model=PassTierResponse)
def admin_update_tier(
    tier_id: int,
    payload: PassTierUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.update_tier_admin(db, actor, tier_id, payload)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.delete(
    "/admin/tiers/{tier_id}", status_code=status.HTTP_204_NO_CONTENT
)
def admin_delete_tier(
    tier_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> Response:
    try:
        pass_service.delete_tier_admin(db, actor, tier_id)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/admin/passes/{pass_id}/quests",
    response_model=PassQuestResponse,
    status_code=status.HTTP_201_CREATED,
)
def admin_create_quest(
    pass_id: int,
    payload: PassQuestWrite,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.create_quest_admin(db, actor, pass_id, payload)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.patch("/admin/quests/{quest_id}", response_model=PassQuestResponse)
def admin_update_quest(
    quest_id: int,
    payload: PassQuestUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.update_quest_admin(db, actor, quest_id, payload)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.delete(
    "/admin/quests/{quest_id}", status_code=status.HTTP_204_NO_CONTENT
)
def admin_delete_quest(
    quest_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> Response:
    try:
        pass_service.delete_quest_admin(db, actor, quest_id)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/admin/passes/{pass_id}/grant", response_model=PassProgressResponse
)
def admin_grant_paid_pass(
    pass_id: int,
    payload: PassAdminGrantRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.grant_paid_pass_admin(
            db,
            actor,
            pass_id,
            payload.user_id,
            target_username=payload.target_username,
        )
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.post(
    "/admin/rewards/{reward_id}/revoke", response_model=UserPassRewardResponse
)
def admin_revoke_reward(
    reward_id: int,
    payload: PassRewardRevokeRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.revoke_reward_admin(
            db, actor, reward_id, reason=payload.reason
        )
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


# ── Pass-Aktionen (Check-in, Claim, Checkout) ────────────────────────────────


@router.post("/{pass_id}/checkin", response_model=PassCheckinResponse)
def checkin_pass(
    pass_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(_passes_user),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.daily_checkin(db, user, pass_id)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.post("/{pass_id}/claims/{tier_id}", response_model=PassClaimResponse)
def claim_pass_tier(
    pass_id: int,
    tier_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(_passes_user),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.claim_tier(db, user, pass_id, tier_id)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.post("/{pass_id}/claim-all", response_model=PassClaimResponse)
def claim_all_pass_tiers(
    pass_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(_passes_user),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.claim_all_tiers(db, user, pass_id)
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.post("/{pass_id}/checkout", response_model=PassCheckoutResponse)
def checkout_pass(
    pass_id: int,
    payload: PassCheckoutRequest,
    db: Session = Depends(get_db),
    user: User = Depends(_passes_user),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.create_pass_checkout(
            db,
            user=user,
            pass_id=pass_id,
            kind=payload.kind,
            levels_count=payload.levels_count,
            target_user_id=payload.target_user_id,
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
        )
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc
