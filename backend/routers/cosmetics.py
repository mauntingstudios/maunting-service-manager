"""REST-API für den gemeinsamen Kosmetik-Katalog (Stufe 3b — Teil 1)."""

from __future__ import annotations

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_current_user, get_optional_user, verify_csrf
from models import COSMETIC_KINDS, User
from schemas.cosmetics import (
    CosmeticAdminUpdate,
    CosmeticCheckoutRequest,
    CosmeticCheckoutResponse,
    CosmeticEquipRequest,
    CosmeticItemResponse,
    CosmeticMeResponse,
    CosmeticShopListResponse,
    UserCosmeticEntryResponse,
)
from services import cosmetic_service, permission_service
from services.media_gallery_service import MediaValidationError, build_webp_response


router = APIRouter(prefix="/api/cosmetics", tags=["cosmetics"])

_MAX_UPLOAD_READ_BYTES = 26 * 1024 * 1024


def _require_cosmetic_admin_perm(*keys: str):
    """Erlaubt Pass-Admins sowie Shop-/Settings-Admins den Zugriff auf den gemeinsamen Kosmetik-Katalog."""

    def _dep(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        if any(permission_service.has_global_permission(db, user, key) for key in keys):
            return user
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Keine Berechtigung",
        )

    return _dep


def _handle_cosmetic_error(exc: Exception) -> HTTPException:
    if isinstance(exc, MediaValidationError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message)
    if isinstance(exc, cosmetic_service.CosmeticNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, cosmetic_service.CosmeticForbiddenError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, cosmetic_service.CosmeticConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, cosmetic_service.CosmeticValidationError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/templates/{kind}")
def download_cosmetic_template(
    kind: str,
    _: User = Depends(get_current_user),
) -> Response:
    if kind not in COSMETIC_KINDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ungültiger Vorlagen-Typ.",
        )
    try:
        png_bytes = cosmetic_service.generate_template_png(kind)
    except cosmetic_service.CosmeticError as exc:
        raise _handle_cosmetic_error(exc) from exc
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Content-Disposition": f'attachment; filename="{kind}-template.png"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.get("/shop", response_model=CosmeticShopListResponse)
def list_cosmetics_shop(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> dict:
    return cosmetic_service.get_cosmetics_shop(db, user)


@router.get("/me", response_model=CosmeticMeResponse)
def get_my_cosmetics(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    return cosmetic_service.get_user_cosmetics_me(db, user)


@router.patch(
    "/me/equip",
    response_model=CosmeticMeResponse,
    dependencies=[Depends(verify_csrf)],
)
def equip_my_cosmetics(
    payload: CosmeticEquipRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    try:
        return cosmetic_service.equip_cosmetics(
            db,
            user,
            fields_set=set(payload.model_fields_set),
            frame_id=payload.frame_id,
            banner_id=payload.banner_id,
            background_id=payload.background_id,
        )
    except cosmetic_service.CosmeticError as exc:
        raise _handle_cosmetic_error(exc) from exc


@router.post(
    "/me/custom",
    response_model=UserCosmeticEntryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_csrf)],
)
async def upload_my_custom_cosmetic(
    file: UploadFile = File(...),
    title: str = Form(...),
    kind: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    raw_bytes = await file.read(_MAX_UPLOAD_READ_BYTES + 1)
    if len(raw_bytes) > _MAX_UPLOAD_READ_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Die Datei ist zu groß (maximal 25 MB erlaubt).",
        )
    try:
        return cosmetic_service.create_custom_cosmetic(
            db,
            user,
            title=title,
            kind=kind,
            raw_bytes=raw_bytes,
        )
    except (MediaValidationError, cosmetic_service.CosmeticError) as exc:
        raise _handle_cosmetic_error(exc) from exc


@router.delete(
    "/me/custom/{cosmetic_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_csrf)],
)
def delete_my_custom_cosmetic(
    cosmetic_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    try:
        cosmetic_service.delete_custom_cosmetic(db, user, cosmetic_id)
    except cosmetic_service.CosmeticError as exc:
        raise _handle_cosmetic_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/admin", response_model=list[CosmeticItemResponse])
def list_cosmetics_admin(
    db: Session = Depends(get_db),
    _: User = Depends(_require_cosmetic_admin_perm("passes.manage", "shop.read", "panel.settings.read")),
) -> list[dict]:
    return cosmetic_service.list_cosmetics_admin(db)


@router.post(
    "/admin",
    response_model=CosmeticItemResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_csrf)],
)
async def create_cosmetic_admin(
    file: UploadFile = File(...),
    title: str = Form(...),
    kind: str = Form(...),
    slug: str | None = Form(default=None),
    description: str | None = Form(default=None),
    shop_enabled: bool = Form(default=False),
    price_cents: int = Form(default=0),
    currency: str = Form(default="EUR"),
    active: bool = Form(default=True),
    db: Session = Depends(get_db),
    actor: User = Depends(_require_cosmetic_admin_perm("passes.manage", "shop.write", "panel.settings.write")),
) -> dict:
    raw_bytes = await file.read(_MAX_UPLOAD_READ_BYTES + 1)
    if len(raw_bytes) > _MAX_UPLOAD_READ_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Die Datei ist zu groß (maximal 25 MB erlaubt).",
        )
    try:
        return cosmetic_service.create_cosmetic_admin(
            db,
            actor,
            title=title,
            kind=kind,
            raw_bytes=raw_bytes,
            slug=slug,
            description=description,
            shop_enabled=shop_enabled,
            price_cents=price_cents,
            currency=currency,
            active=active,
        )
    except (MediaValidationError, cosmetic_service.CosmeticError) as exc:
        raise _handle_cosmetic_error(exc) from exc


@router.patch(
    "/admin/{cosmetic_id}",
    response_model=CosmeticItemResponse,
    dependencies=[Depends(verify_csrf)],
)
def update_cosmetic_admin(
    cosmetic_id: int,
    payload: CosmeticAdminUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(_require_cosmetic_admin_perm("passes.manage", "shop.write", "panel.settings.write")),
) -> dict:
    try:
        return cosmetic_service.update_cosmetic_admin(
            db,
            actor,
            cosmetic_id,
            fields_set=set(payload.model_fields_set),
            title=payload.title,
            description=payload.description,
            shop_enabled=payload.shop_enabled,
            price_cents=payload.price_cents,
            currency=payload.currency,
            active=payload.active,
        )
    except cosmetic_service.CosmeticError as exc:
        raise _handle_cosmetic_error(exc) from exc


@router.delete(
    "/admin/{cosmetic_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_csrf)],
)
def delete_cosmetic_admin(
    cosmetic_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(_require_cosmetic_admin_perm("passes.manage", "shop.write", "panel.settings.write")),
) -> Response:
    try:
        cosmetic_service.delete_cosmetic_admin(db, actor, cosmetic_id)
    except cosmetic_service.CosmeticError as exc:
        raise _handle_cosmetic_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{cosmetic_id}/checkout",
    response_model=CosmeticCheckoutResponse,
    dependencies=[Depends(verify_csrf)],
)
def checkout_cosmetic(
    cosmetic_id: int,
    payload: CosmeticCheckoutRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    try:
        return cosmetic_service.create_cosmetic_checkout(
            db,
            user,
            cosmetic_id,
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
    except cosmetic_service.CosmeticError as exc:
        raise _handle_cosmetic_error(exc) from exc


@router.get("/{cosmetic_id}/asset")
def get_cosmetic_asset(
    cosmetic_id: int,
    request: Request,
    static: int = 0,
    db: Session = Depends(get_db),
) -> Response:
    try:
        raw, etag = cosmetic_service.get_cosmetic_asset_bytes(
            db, cosmetic_id, static=bool(static)
        )
    except cosmetic_service.CosmeticError as exc:
        raise _handle_cosmetic_error(exc) from exc
    return build_webp_response(
        data=raw,
        etag=etag,
        if_none_match=request.headers.get("if-none-match"),
        versioned=False,
    )
