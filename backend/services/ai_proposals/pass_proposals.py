"""Vorschläge und Ausführung für KI-gestützte Konto-Pass-Stufen-Planung."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from sqlalchemy import func
from sqlalchemy.orm import Session

from models import PassPlan, Role, User
from schemas.passes import PassPlanCreateRequest, PassPlanUpdateRequest
from services import pass_entitlement_service, pass_service, permission_service
from services._pass_errors import PassServiceError
from services.ai_action_errors import AiActionValidationError
from services.ai_proposals.base import _Ausgefuehrt, _AusfuehrungsRahmen
from services.panel_settings_service import passes_enabled


_ALLOWED_PLAN_FIELDS = frozenset(
    {
        "plan_id",
        "slug",
        "name",
        "tagline",
        "description",
        "accent_color",
        "badge_label",
        "sort_order",
        "is_featured",
        "active",
        "monthly_price_cents",
        "yearly_price_cents",
        "currency",
        "ai_five_hour_token_limit",
        "ai_daily_token_limit",
        "ai_weekly_token_limit",
        "ai_monthly_token_limit",
        "ai_monthly_realtime_minutes_limit",
        "ai_monthly_dictation_minutes_limit",
        "ai_max_reasoning_effort",
        "ai_max_context_tokens",
        "ai_max_memory_entries",
        "ai_max_attachment_storage_mb",
        "ai_router_only",
        "ai_soft_cap_downgrade",
        "ai_allow_all_models",
        "vault_quota_mb",
        "ai_max_projects",
        "ai_project_storage_mb",
        "max_backups_per_server",
        "max_backup_storage_mb",
        "auto_backups_enabled",
        "max_active_lifetime_servers",
        "max_teams_owned",
        "max_team_members",
        "can_use_animated_cosmetics",
        "can_upload_custom_cosmetics",
        "max_custom_cosmetics",
        "includes_catalog_cosmetics",
        "profile_badge_text",
        "role_ids",
    }
)


def require_pass_manage(db: Session, user: User) -> None:
    """Prüft Doppel-Anker (`passes.manage` + `ai.passes.manage`) und aktives Pass-Modul."""
    if not (
        permission_service.has_global_permission(db, user, "passes.manage")
        and permission_service.has_global_permission(db, user, "ai.passes.manage")
    ):
        raise AiActionValidationError(
            "Pass-Verwaltung über die KI erfordert sowohl passes.manage als auch ai.passes.manage"
        )
    if not passes_enabled(db=db):
        raise AiActionValidationError("Das Pass-Modul ist derzeit deaktiviert")


def _pass_plan_upsert_payload(
    db: Session,
    user: User,
    arguments: dict,
) -> tuple[str, dict[str, Any]]:
    require_pass_manage(db, user)
    pass_entitlement_service.ensure_default_pass_plans(db)

    payload = {
        k: v
        for k, v in arguments.items()
        if k in _ALLOWED_PLAN_FIELDS
    }
    plan_id = payload.get("plan_id")
    slug = str(payload.get("slug") or "").strip().lower() or None

    existing: PassPlan | None = None
    if plan_id is not None:
        existing = db.get(PassPlan, int(plan_id))
        if existing is None:
            raise AiActionValidationError(f"Pass-Stufe #{plan_id} existiert nicht")
    elif slug:
        existing = (
            db.query(PassPlan)
            .filter(func.lower(PassPlan.slug) == slug)
            .first()
        )

    if "role_ids" in payload:
        try:
            normalized_role_ids = pass_service._normalize_plan_role_ids(db, payload["role_ids"])
            pass_service._ensure_plan_roles_allowed(db, user, normalized_role_ids)
        except PassServiceError as exc:
            raise AiActionValidationError(str(exc)) from exc
        payload["role_ids"] = normalized_role_ids if normalized_role_ids is not None else []

    if existing is None:
        if not str(payload.get("name") or "").strip():
            raise AiActionValidationError(
                "Für eine neue Pass-Stufe wird mindestens `name` benötigt."
            )
        create_fields = {k: v for k, v in payload.items() if k != "plan_id"}
        try:
            PassPlanCreateRequest(**create_fields)
        except ValidationError as exc:
            raise AiActionValidationError(f"Ungültige Pass-Stufe: {exc}") from exc
        action_verb = "anlegen"
        label = str(payload["name"]).strip()
    else:
        payload["plan_id"] = existing.id
        update_fields = {k: v for k, v in payload.items() if k != "plan_id"}
        try:
            PassPlanUpdateRequest(**update_fields)
        except ValidationError as exc:
            raise AiActionValidationError(f"Ungültige Stufen-Änderung: {exc}") from exc
        action_verb = "aktualisieren"
        label = str(payload.get("name") or existing.name).strip()

    brand = pass_entitlement_service.pass_brand_name(db)
    summary = f"{brand}-Stufe „{label}“ {action_verb}"
    preview: dict[str, Any] = {"summary": summary}
    if "role_ids" in payload:
        role_ids_out = list(payload["role_ids"])
        role_names = (
            [
                r.name
                for r in db.query(Role)
                .filter(Role.id.in_(role_ids_out))
                .order_by(Role.name.asc())
                .all()
            ]
            if role_ids_out
            else []
        )
        preview["role_ids"] = role_ids_out
        preview["roles_after"] = role_names
    return payload, preview


def _ausfuehren_pass_plan_upsert(
    db: Session,
    rahmen: _AusfuehrungsRahmen,
) -> _Ausgefuehrt:
    require_pass_manage(db, rahmen.active_user)
    payload = dict(rahmen.payload)
    plan_id = payload.pop("plan_id", None)
    try:
        if plan_id is not None:
            result = pass_service.update_plan_admin(
                db,
                rahmen.active_user,
                int(plan_id),
                PassPlanUpdateRequest(**payload),
            )
        else:
            result = pass_service.create_plan_admin(
                db,
                rahmen.active_user,
                PassPlanCreateRequest(**payload),
            )
    except PassServiceError as exc:
        raise AiActionValidationError(str(exc)) from exc
    return _Ausgefuehrt(result=result)
