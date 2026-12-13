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
    PassCodeBulkImportRequest,
    PassCodeBulkImportResponse,
    PassCodePoolCreateRequest,
    PassCodePoolResponse,
    PassCodePoolUpdateRequest,
    PassCollectionResponse,
    PassCreateRequest,
    PassDetailResponse,
    PassesOverviewResponse,
    PassProgressResponse,
    PassQuestCompleteRequest,
    PassQuestCompleteResponse,
    PassQuestResponse,
    PassQuestUpdate,
    PassQuestWrite,
    PassRewardRevokeRequest,
    PassTierResponse,
    PassTierUpdate,
    PassTierWrite,
    PassUpdateRequest,
    PassWebhookCreatedResponse,
    PassWebhookCreateRequest,
    PassWebhookDeliveryResponse,
    PassWebhookEndpointResponse,
    PassWebhookSecretRotateResponse,
    PassWebhookUpdateRequest,
    UserPassRewardResponse,
)
from services import (
    audit_service,
    pass_code_pool_service,
    pass_service,
    pass_webhook_service,
    permission_service,
)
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
    "/admin/quests/{quest_id}/grant", response_model=PassQuestCompleteResponse
)
def admin_grant_quest(
    quest_id: int,
    payload: PassAdminGrantRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.grant_quest_admin(
            db,
            actor,
            quest_id,
            payload.user_id,
            target_username=payload.target_username,
        )
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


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


# ── Admin: Code-Pools ────────────────────────────────────────────────────────


@router.get("/admin/code-pools", response_model=list[PassCodePoolResponse])
def admin_list_code_pools(
    db: Session = Depends(get_db),
    _: User = Depends(_passes_admin),
) -> list[dict]:
    return pass_code_pool_service.list_pools(db)


@router.post(
    "/admin/code-pools",
    response_model=PassCodePoolResponse,
    status_code=status.HTTP_201_CREATED,
)
def admin_create_code_pool(
    payload: PassCodePoolCreateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        pool = pass_code_pool_service.create_pool(
            db,
            actor=actor,
            name=payload.name,
            description=payload.description,
            code_format_hint=payload.code_format_hint,
        )
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="passes.code_pool.created",
            target_type="pass_code_pool",
            target_id=pool["id"],
            details={"name": pool["name"]},
        )
        db.commit()
        return pool
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.patch(
    "/admin/code-pools/{pool_id}",
    response_model=PassCodePoolResponse,
)
def admin_update_code_pool(
    pool_id: int,
    payload: PassCodePoolUpdateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    fields = payload.model_fields_set
    kwargs: dict = {}
    if "name" in fields:
        kwargs["name"] = payload.name
    if "description" in fields:
        kwargs["description"] = payload.description
    if "code_format_hint" in fields:
        kwargs["code_format_hint"] = payload.code_format_hint
    try:
        pool = pass_code_pool_service.update_pool(db, pool_id=pool_id, **kwargs)
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="passes.code_pool.updated",
            target_type="pass_code_pool",
            target_id=pool_id,
            details={"name": pool["name"]},
        )
        db.commit()
        return pool
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.delete("/admin/code-pools/{pool_id}", status_code=status.HTTP_204_NO_CONTENT)
def admin_delete_code_pool(
    pool_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> Response:
    try:
        pass_code_pool_service.delete_pool(db, pool_id=pool_id)
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="passes.code_pool.deleted",
            target_type="pass_code_pool",
            target_id=pool_id,
        )
        db.commit()
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/admin/code-pools/{pool_id}/codes",
    response_model=PassCodeBulkImportResponse,
)
def admin_bulk_import_codes(
    pool_id: int,
    payload: PassCodeBulkImportRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        result = pass_code_pool_service.bulk_import_codes(
            db, pool_id=pool_id, raw_text=payload.codes
        )
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="passes.code_pool.imported",
            target_type="pass_code_pool",
            target_id=pool_id,
            details={
                "added": result["added"],
                "duplicates_skipped": result["duplicates_skipped"],
                "invalid_skipped": result["invalid_skipped"],
            },
        )
        db.commit()
        return result
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


# ── Admin: Outbound-Webhooks ─────────────────────────────────────────────────


@router.get("/admin/webhooks", response_model=list[PassWebhookEndpointResponse])
def admin_list_pass_webhooks(
    db: Session = Depends(get_db),
    _: User = Depends(_passes_admin),
) -> list[dict]:
    return pass_webhook_service.list_webhook_endpoints(db)


@router.post(
    "/admin/webhooks",
    response_model=PassWebhookCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
def admin_create_pass_webhook(
    payload: PassWebhookCreateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        created = pass_webhook_service.create_webhook_endpoint(
            db,
            name=payload.name,
            url=payload.url,
            events=list(payload.events),
            pass_id=payload.pass_id,
            active=payload.active,
        )
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="passes.webhook.created",
            target_type="pass_webhook_endpoint",
            target_id=created["id"],
            details={"name": created["name"], "events": created["events"]},
        )
        db.commit()
        return created
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.patch(
    "/admin/webhooks/{endpoint_id}",
    response_model=PassWebhookEndpointResponse,
)
def admin_update_pass_webhook(
    endpoint_id: int,
    payload: PassWebhookUpdateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    fields = payload.model_fields_set
    kwargs: dict = {}
    if "name" in fields:
        kwargs["name"] = payload.name
    if "url" in fields:
        kwargs["url"] = payload.url
    if "events" in fields:
        kwargs["events"] = list(payload.events) if payload.events is not None else None
    if "pass_id" in fields:
        kwargs["pass_id"] = payload.pass_id
    if "active" in fields:
        kwargs["active"] = payload.active
    try:
        updated = pass_webhook_service.update_webhook_endpoint(
            db, endpoint_id=endpoint_id, **kwargs
        )
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="passes.webhook.updated",
            target_type="pass_webhook_endpoint",
            target_id=endpoint_id,
            details={"name": updated["name"], "active": updated["active"]},
        )
        db.commit()
        return updated
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.post(
    "/admin/webhooks/{endpoint_id}/rotate-secret",
    response_model=PassWebhookSecretRotateResponse,
)
def admin_rotate_pass_webhook_secret(
    endpoint_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        rotated = pass_webhook_service.rotate_webhook_secret(
            db, endpoint_id=endpoint_id
        )
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="passes.webhook.secret_rotated",
            target_type="pass_webhook_endpoint",
            target_id=endpoint_id,
        )
        db.commit()
        return rotated
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.post(
    "/admin/webhooks/{endpoint_id}/test",
    response_model=PassWebhookDeliveryResponse,
)
def admin_test_pass_webhook(
    endpoint_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        result = pass_webhook_service.send_test_webhook(db, endpoint_id=endpoint_id)
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="passes.webhook.tested",
            target_type="pass_webhook_endpoint",
            target_id=endpoint_id,
            details={"status": result["status"]},
        )
        db.commit()
        return result
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc


@router.get(
    "/admin/webhooks/{endpoint_id}/deliveries",
    response_model=list[PassWebhookDeliveryResponse],
)
def admin_list_pass_webhook_deliveries(
    endpoint_id: int,
    limit: int = 50,
    db: Session = Depends(get_db),
    _: User = Depends(_passes_admin),
) -> list[dict]:
    try:
        return pass_webhook_service.list_webhook_deliveries(
            db, endpoint_id=endpoint_id, limit=limit
        )
    except pass_service.PassServiceError as exc:
        raise _handle_pass_error(exc) from exc


@router.delete(
    "/admin/webhooks/{endpoint_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def admin_delete_pass_webhook(
    endpoint_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_passes_admin),
    _: None = Depends(verify_csrf),
) -> Response:
    try:
        pass_webhook_service.delete_webhook_endpoint(db, endpoint_id=endpoint_id)
        audit_service.record_privileged_action(
            db,
            user_id=actor.id,
            action="passes.webhook.deleted",
            target_type="pass_webhook_endpoint",
            target_id=endpoint_id,
        )
        db.commit()
    except pass_service.PassServiceError as exc:
        db.rollback()
        raise _handle_pass_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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


@router.post(
    "/{pass_id}/quests/{quest_id}/complete",
    response_model=PassQuestCompleteResponse,
)
def complete_pass_quest(
    pass_id: int,
    quest_id: int,
    payload: PassQuestCompleteRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(_passes_user),
    _: None = Depends(verify_csrf),
) -> dict:
    try:
        return pass_service.complete_quest(
            db,
            user,
            pass_id,
            quest_id,
            code=payload.code if payload is not None else None,
        )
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
