"""Dienst fuer eigenstaendige Shop-Add-ons ohne Serverbindung."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    Role,
    RoleAiLimit,
    RoleAiModelAccess,
    RoleVaultQuota,
    ShopAddon,
    ShopEntitlement,
    ShopOrderItem,
    ShopSubscription,
    User,
)
from schemas.shop import (
    ShopAddonResponse,
    ShopAddonSwitchResponse,
    ShopAddonUpdate,
    ShopAddonWrite,
    ShopCatalogAddon,
    ShopRoleBenefits,
)
from services import (
    addon_quota_service,
    audit_service,
    shop_fulfillment_service,
    shop_order_service,
)
from services.shop_catalog_service import ShopConfigurationError

logger = logging.getLogger("msm.shop.addon")


_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_NULLABLE_FIELDS = frozenset(
    {
        "description",
        "extra_slots",
        "extra_storage_mb",
        "extra_backups",
        "extra_ai_tokens",
        "extra_vault_mb",
        "extra_monitored_servers",
        "extra_monitoring_endpoints",
        "scope",
        "role_id",
    }
)

#: Diese Arten gelten fuer genau einen Server.
_SERVER_CATEGORIES = frozenset({"slots", "backups", "disk"})
#: Diese Arten gelten fuer das ganze Konto.
_ACCOUNT_CATEGORIES = frozenset({"ai_quota", "vault", "role", "monitoring"})
#: Alte Kategorie ohne eindeutigen Umfang; bleibt unveraendert und steht auf
#: der Legacy-Liste im Admin.
_LEGACY_CATEGORIES = frozenset({"storage"})


class ShopAddonNotFoundError(LookupError):
    """Add-on oder Abo existiert nicht (wird am Rand zu 404)."""


class ShopAddonSwitchError(ValueError):
    """Abo-Wechsel nicht erlaubt oder fachlich ungueltig (wird zu 422/409)."""


def _validate_addon_values(
    db: Session,
    values: dict[str, Any],
    *,
    existing_addon: ShopAddon | None = None,
) -> None:
    slug = values.get("slug")
    if slug is not None:
        normalized = slug.strip()
        if not _SLUG_RE.fullmatch(normalized):
            raise ShopConfigurationError(
                "Slug darf nur Kleinbuchstaben, Ziffern und Bindestriche enthalten"
            )
        values["slug"] = normalized

    currency = values.get("currency")
    if currency is not None:
        if not _CURRENCY_RE.fullmatch(currency):
            raise ShopConfigurationError("Waehrung muss ein dreistelliger ISO-Code sein")
        if currency != "EUR":
            raise ShopConfigurationError("Aktuell wird nur EUR unterstuetzt")

    role_id = values.get("role_id")
    if role_id is not None:
        try:
            shop_fulfillment_service.ensure_shop_role_allowed(db, role_id)
        except shop_fulfillment_service.ShopRoleEscalationError as exc:
            raise ShopConfigurationError(str(exc)) from exc

    def _eff(field: str) -> Any:
        if field in values:
            return values[field]
        return getattr(existing_addon, field, None) if existing_addon is not None else None

    category = _eff("category")
    scope = _eff("scope")
    extra_slots = _eff("extra_slots") or 0
    extra_storage_mb = _eff("extra_storage_mb") or 0
    extra_backups = _eff("extra_backups") or 0
    extra_ai_tokens = _eff("extra_ai_tokens") or 0
    extra_vault_mb = _eff("extra_vault_mb") or 0
    extra_monitored_servers = _eff("extra_monitored_servers") or 0
    extra_monitoring_endpoints = _eff("extra_monitoring_endpoints") or 0
    effective_role_id = _eff("role_id")

    has_any_effect = any(
        (
            extra_slots > 0,
            extra_storage_mb > 0,
            extra_backups > 0,
            extra_ai_tokens > 0,
            extra_vault_mb > 0,
            extra_monitored_servers > 0,
            extra_monitoring_endpoints > 0,
            effective_role_id is not None,
        )
    )
    if not has_any_effect:
        raise ShopConfigurationError(
            "Add-on muss mindestens ein Kontingent oder eine Rolle vergeben"
        )

    # Der Umfang folgt der Kategorie. Fehlt er (aeltere Aufrufer), wird er
    # abgeleitet; ein ausdruecklich falscher Umfang ist ein Fehler.
    if category in _SERVER_CATEGORIES or category in _ACCOUNT_CATEGORIES:
        erwartet = "server" if category in _SERVER_CATEGORIES else "account"
        if scope is None:
            values["scope"] = erwartet
        elif scope != erwartet:
            raise ShopConfigurationError(
                "Diese Add-on-Art gilt "
                + ("pro Server" if erwartet == "server" else "fuer das Konto")
                + "; der Umfang passt nicht zur Kategorie"
            )
    elif category in _LEGACY_CATEGORIES and scope is not None:
        raise ShopConfigurationError(
            "Die alte Kategorie 'storage' hat keinen Umfang; bitte als 'disk' "
            "oder 'vault' neu anlegen"
        )

    # Eine Rolle gilt fuer das Konto. Ein servergebundenes Add-on darf darum
    # keine Rolle vergeben, sonst zaehlt sie kontoweit mit (Maik, 14.12.2026).
    if category in _SERVER_CATEGORIES and effective_role_id is not None:
        raise ShopConfigurationError(
            "Servergebundene Add-ons koennen keine Rolle vergeben; "
            "Rollen gelten fuer das Konto"
        )

    # Mengenfelder gelten nur fuer ihre eigene Add-on-Art. Alte Werte einer
    # anderen Art duerfen nicht still mitzaehlen.
    erlaubte_mengen = addon_quota_service.mengen_fuer_kategorie(category)
    for feld in addon_quota_service.MENGEN_FELDER:
        if feld in erlaubte_mengen:
            continue
        if _eff(feld):
            raise ShopConfigurationError(
                "Dieses Kontingent-Feld passt nicht zur gewaehlten Add-on-Art"
            )

    # Unter 1024 MB ergibt keine ganze GB. Statt still abzurunden lehnen wir ab.
    if category in {"disk", "vault"}:
        mb = extra_storage_mb if category == "disk" else extra_vault_mb
        if 0 < mb < 1024:
            raise ShopConfigurationError(
                "Bitte mindestens 1024 MB angeben; kleinere Werte ergeben keine ganze GB"
            )

    category_checks = (
        ("ai_quota", extra_ai_tokens > 0 or effective_role_id is not None, "KI-Kontingent muss groesser als 0 sein"),
        ("slots", extra_slots > 0, "Extra-Slots muessen groesser als 0 sein"),
        ("backups", extra_backups > 0, "Extra-Backups muessen groesser als 0 sein"),
        ("disk", extra_storage_mb > 0, "Extra-Platte muss groesser als 0 sein"),
        ("vault", extra_vault_mb > 0 or effective_role_id is not None, "Extra-Tresor muss groesser als 0 sein"),
        ("monitoring", extra_monitored_servers > 0 or extra_monitoring_endpoints > 0, "Monitoring-Add-on braucht zusaetzliche Server oder Endpunkte"),
        ("storage", extra_storage_mb > 0 or effective_role_id is not None, "Extra-Speicher muss groesser als 0 sein"),
        ("role", effective_role_id is not None, "Rollen-Add-on benoetigt eine gueltige Rolle"),
    )
    for cat_key, ok, message in category_checks:
        if category == cat_key and not ok:
            raise ShopConfigurationError(message)


def _apply(addon: ShopAddon, values: dict[str, Any]) -> None:
    for field, value in values.items():
        setattr(addon, field, value)


def _audit(
    db: Session,
    actor_id: int,
    action: str,
    addon: ShopAddon,
    extra: dict[str, Any] | None = None,
) -> None:
    details: dict[str, Any] = {
        "addon_id": addon.id,
        "slug": addon.slug,
        "category": addon.category,
        "price_cents": addon.price_cents,
        "active": addon.active,
    }
    if extra:
        details.update(extra)
    audit_service.record_privileged_action(
        db,
        user_id=actor_id,
        action=action,
        target_type="shop_addon",
        target_id=addon.id,
        details=details,
    )


def list_addons(
    db: Session,
    *,
    active_only: bool = False,
    category: str | None = None,
    exclude_legacy: bool = False,
) -> list[ShopAddon]:
    query = db.query(ShopAddon)
    if active_only:
        query = query.filter(ShopAddon.active.is_(True))
    if category:
        query = query.filter(ShopAddon.category == category)
    if exclude_legacy:
        # Alte 'storage'-Add-ons geben keinem Rechner mehr eine Menge. Sie
        # werden nicht mehr verkauft, bis Maik sie zugeordnet hat.
        query = query.filter(ShopAddon.category.notin_(sorted(_LEGACY_CATEGORIES)))
    return query.order_by(ShopAddon.sort_order.asc(), ShopAddon.name.asc()).all()


def get_addon(db: Session, addon_id: int) -> ShopAddon | None:
    return db.query(ShopAddon).filter(ShopAddon.id == addon_id).first()


def legacy_review_list(db: Session) -> list[ShopAddon]:
    """Add-ons ohne eindeutigen Umfang, die Maik im Admin durchgeht.

    Das sind die alten `storage`-Zeilen: dort standen Tresor und Platte
    gemischt. Sie laufen unveraendert weiter und werden nicht umgedeutet.

    Diese Liste ist die eine Definition fuer den Bestand: der Bericht
    (`scripts/shop_inventory_report.py`) zaehlt genau diese Zeilen, damit
    Bericht und Admin-Liste nie auseinanderlaufen.
    """
    return (
        db.query(ShopAddon)
        .filter(ShopAddon.scope.is_(None))
        .order_by(ShopAddon.sort_order.asc(), ShopAddon.name.asc())
        .all()
    )


def legacy_review_rows(db: Session) -> list[tuple[ShopAddon, list[dict[str, Any]]]]:
    """Legacy-Add-ons mit Kaeufern und Servern fuer die Admin-Liste."""
    from models import Server, ShopEntitlement, User

    addons = legacy_review_list(db)
    if not addons:
        return []
    rows = (
        db.query(ShopEntitlement, User.username, Server.name)
        .join(User, User.id == ShopEntitlement.user_id)
        .outerjoin(Server, Server.id == ShopEntitlement.server_id)
        .filter(
            ShopEntitlement.addon_id.in_([addon.id for addon in addons]),
            ShopEntitlement.kind == "addon",
        )
        .all()
    )
    buyers: dict[int, list[dict[str, Any]]] = {}
    for ent, username, server_name in rows:
        buyers.setdefault(ent.addon_id, []).append(
            {
                "user_id": ent.user_id,
                "username": username,
                "server_id": ent.server_id,
                "server_name": server_name,
            }
        )
    return [(addon, buyers.get(addon.id, [])) for addon in addons]


def create_addon(
    db: Session, payload: ShopAddonWrite, *, actor_id: int
) -> ShopAddon:
    values = payload.model_dump()
    values["name"] = values["name"].strip()
    if not values["name"]:
        raise ShopConfigurationError("Name darf nicht leer sein")
    _validate_addon_values(db, values)
    addon = ShopAddon(**values)
    db.add(addon)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ShopConfigurationError("Ein Add-on mit diesem Slug existiert bereits") from exc
    _audit(db, actor_id, "shop.addon.created", addon)
    db.commit()
    db.refresh(addon)
    return addon


def update_addon(
    db: Session, addon: ShopAddon, payload: ShopAddonUpdate, *, actor_id: int
) -> ShopAddon:
    raw = payload.model_dump(exclude_unset=True)
    values = {
        field: value
        for field, value in raw.items()
        if value is not None or field in _NULLABLE_FIELDS
    }
    if "name" in values:
        values["name"] = values["name"].strip()
        if not values["name"]:
            raise ShopConfigurationError("Name darf nicht leer sein")
    erlaubte_mengen = addon_quota_service.mengen_fuer_kategorie(
        values.get("category", addon.category)
    )
    for feld in addon_quota_service.MENGEN_FELDER:
        if feld in erlaubte_mengen:
            continue
        if values.get(feld):
            raise ShopConfigurationError(
                "Dieses Kontingent-Feld passt nicht zur gewaehlten Add-on-Art"
            )
        if getattr(addon, feld, None) is not None:
            # Mengen der vorherigen Add-on-Art werden beim Wechsel geleert.
            values[feld] = None
    if "category" in values and values["category"] != addon.category:
        if "scope" not in values:
            values["scope"] = None
        if (
            values["category"] in _SERVER_CATEGORIES
            and "role_id" not in values
            and addon.role_id is not None
        ):
            values["role_id"] = None
    _validate_addon_values(db, values, existing_addon=addon)
    _apply(addon, values)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ShopConfigurationError("Ein Add-on mit diesem Slug existiert bereits") from exc
    _audit(db, actor_id, "shop.addon.updated", addon)
    db.commit()
    db.refresh(addon)
    return addon


def delete_addon(db: Session, addon: ShopAddon, *, actor_id: int) -> None:
    _audit(db, actor_id, "shop.addon.deleted", addon)
    db.delete(addon)
    db.commit()


def resolve_role_benefits(db: Session, role_id: int | None) -> ShopRoleBenefits | None:
    """Liest die realen Tresor- und KI-Kontingente der verknuepften globalen Rolle."""
    if role_id is None:
        return None
    role = db.query(Role).filter(Role.id == role_id).first()
    if role is None:
        return None
    from services.panel_settings_service import passes_enabled

    if passes_enabled(db=db):
        # Bei aktivem Pass vergeben Rollen nur Berechtigungen; die Menge
        # kommt allein aus der Pass-Stufe.
        return ShopRoleBenefits(role_name=role.name, ai_model_count=0)
    vault_row = db.query(RoleVaultQuota).filter(RoleVaultQuota.role_id == role_id).first()
    ai_row = db.query(RoleAiLimit).filter(RoleAiLimit.role_id == role_id).first()
    ai_model_count = 0
    if ai_row is not None and not ai_row.allow_all_models:
        access_rows = (
            db.query(RoleAiModelAccess)
            .filter(RoleAiModelAccess.role_id == role_id)
            .all()
        )
        for ar in access_rows:
            if not ar.allow_all and ar.allowed_models_json:
                try:
                    parsed = json.loads(ar.allowed_models_json)
                    if isinstance(parsed, list):
                        ai_model_count += sum(1 for item in parsed if str(item).strip())
                except Exception:
                    pass
            elif ar.allow_all:
                ai_model_count += 1
    return ShopRoleBenefits(
        role_name=role.name,
        vault_quota_bytes=vault_row.quota_bytes if vault_row is not None else None,
        ai_daily_tokens=ai_row.daily_token_limit if ai_row is not None else None,
        ai_weekly_tokens=ai_row.weekly_token_limit if ai_row is not None else None,
        ai_monthly_tokens=ai_row.monthly_token_limit if ai_row is not None else None,
        ai_realtime_minutes=ai_row.monthly_realtime_minutes_limit if ai_row is not None else None,
        ai_dictation_minutes=ai_row.monthly_dictation_minutes_limit if ai_row is not None else None,
        ai_model_count=ai_model_count,
    )


def addon_response(addon: ShopAddon, db: Session | None = None) -> ShopAddonResponse:
    role_benefits = resolve_role_benefits(db, addon.role_id) if db is not None else None
    return ShopAddonResponse(
        id=addon.id,
        slug=addon.slug,
        name=addon.name,
        description=addon.description,
        category=addon.category,  # type: ignore[arg-type]
        price_cents=addon.price_cents,
        currency=addon.currency,
        billing_interval=addon.billing_interval,
        tax_rate_percent=addon.tax_rate_percent,
        extra_slots=addon.extra_slots,
        extra_storage_mb=addon.extra_storage_mb,
        extra_backups=addon.extra_backups,
        extra_ai_tokens=addon.extra_ai_tokens,
        extra_vault_mb=addon.extra_vault_mb,
        extra_monitored_servers=addon.extra_monitored_servers,
        extra_monitoring_endpoints=addon.extra_monitoring_endpoints,
        ai_period=addon.ai_period,
        scope=addon.scope,  # type: ignore[arg-type]
        role_id=addon.role_id,
        role_benefits=role_benefits,
        active=addon.active,
        sort_order=addon.sort_order,
        created_at=addon.created_at,
        updated_at=addon.updated_at,
    )


def catalog_addon(addon: ShopAddon, db: Session | None = None) -> ShopCatalogAddon:
    role_benefits = resolve_role_benefits(db, addon.role_id) if db is not None else None
    return ShopCatalogAddon(
        id=addon.id,
        slug=addon.slug,
        name=addon.name,
        description=addon.description,
        category=addon.category,  # type: ignore[arg-type]
        price_cents=addon.price_cents,
        currency=addon.currency,
        billing_interval=addon.billing_interval,
        tax_rate_percent=addon.tax_rate_percent,
        extra_slots=addon.extra_slots,
        extra_storage_mb=addon.extra_storage_mb,
        extra_backups=addon.extra_backups,
        extra_ai_tokens=addon.extra_ai_tokens,
        extra_vault_mb=addon.extra_vault_mb,
        extra_monitored_servers=addon.extra_monitored_servers,
        extra_monitoring_endpoints=addon.extra_monitoring_endpoints,
        ai_period=addon.ai_period,
        scope=addon.scope,  # type: ignore[arg-type]
        grants_role=addon.role_id is not None,
        role_benefits=role_benefits,
    )


def switch_addon_subscription(
    db: Session,
    user: User,
    subscription_id: int,
    target_addon_id: int,
) -> ShopAddonSwitchResponse:
    """Wechselt ein aktives Add-on-Abo auf ein gleichwertiges oder guenstigeres Add-on."""
    sub = (
        db.query(ShopSubscription)
        .filter(
            ShopSubscription.id == subscription_id,
            ShopSubscription.user_id == user.id,
        )
        .with_for_update()
        .first()
    )
    if sub is None:
        raise ShopAddonNotFoundError("Abo nicht gefunden")

    if sub.status != "active":
        raise ShopAddonSwitchError("Nur aktive Abos koennen gewechselt werden")
    if sub.cancel_at_period_end:
        raise ShopAddonSwitchError(
            "Zum Laufzeitende gekuendigtes Abo kann nicht mehr gewechselt werden"
        )
    if sub.provider_reference:
        raise ShopAddonSwitchError(
            "Aktive Stripe-Add-on-Abos koennen nicht direkt umgestellt werden; bitte kuendigen und neu buchen"
        )

    item = (
        db.query(ShopOrderItem)
        .filter(ShopOrderItem.id == sub.order_item_id)
        .first()
    )
    if item is None or item.kind != "addon" or sub.plan_id is not None:
        raise ShopAddonSwitchError(
            "Nur eigenstaendige Add-on-Abos koennen ueber addon-switch gewechselt werden"
        )

    current_addon_id = sub.addon_id if sub.addon_id is not None else item.addon_id
    current_addon = get_addon(db, current_addon_id) if current_addon_id is not None else None
    if current_addon is None:
        raise ShopAddonSwitchError(
            "Das bisher gebuchte Add-on existiert nicht mehr; bitte kuendigen und neu buchen"
        )
    current_price = current_addon.price_cents
    target = get_addon(db, target_addon_id)
    if target is None:
        raise ShopAddonNotFoundError("Ziel-Add-on nicht gefunden")
    if not target.active:
        raise ShopAddonSwitchError("Ziel-Add-on ist nicht aktiv")
    if current_addon_id == target.id:
        raise ShopAddonSwitchError("Abo verwendet dieses Add-on bereits")
    if target.category != current_addon.category:
        raise ShopAddonSwitchError(
            "Ein Add-on-Wechsel ist nur innerhalb derselben Add-on-Art moeglich"
        )
    if target.scope != current_addon.scope:
        raise ShopAddonSwitchError(
            "Ein Add-on-Wechsel ist nur innerhalb desselben Umfangs moeglich"
        )
    if target.price_cents > current_price:
        raise ShopAddonSwitchError(
            "Upgrade auf ein teureres Add-on erfordert eine neue Buchung"
        )

    if target.role_id is not None:
        try:
            shop_fulfillment_service.ensure_shop_role_allowed(db, target.role_id)
        except shop_fulfillment_service.ShopRoleEscalationError as exc:
            raise ShopAddonSwitchError(str(exc)) from exc

    ent = (
        db.query(ShopEntitlement)
        .filter(
            ShopEntitlement.order_item_id == sub.order_item_id,
            ShopEntitlement.kind == "addon",
        )
        .order_by(ShopEntitlement.id.asc())
        .first()
    )
    if ent is None or ent.status != "active":
        raise ShopAddonSwitchError("Aktive Add-on-Freischaltung fehlt")
    if target.scope == "server":
        if ent.server_id is None:
            raise ShopAddonSwitchError("Servergebundenes Add-on ohne Serverbindung")
        eigene = (
            db.query(ShopEntitlement.id)
            .filter(
                ShopEntitlement.server_id == ent.server_id,
                ShopEntitlement.user_id == user.id,
                ShopEntitlement.kind == "server",
            )
            .first()
        )
        if eigene is None:
            raise ShopAddonSwitchError("Dieser Server gehoert nicht zu deinem Konto")
    else:
        ent.server_id = None

    old_role_id = ent.role_id
    sub.addon_id = target.id
    sub.game_type = f"addon:{target.category}"
    sub.name = target.name
    sub.monthly_gross_cents = target.price_cents
    sub.tax_rate_percent = target.tax_rate_percent

    ent.addon_id = target.id
    ent.label = target.name
    ent.role_id = target.role_id
    ent.slots = target.extra_slots
    ent.provisioning_status = "pending"
    ent.provisioning_error = None
    server_id = ent.server_id

    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="shop.addon.switched",
        target_type="shop_subscription",
        target_id=sub.id,
        details={
            "previous_addon_id": current_addon_id,
            "new_addon_id": target.id,
            "old_role_id": old_role_id,
            "new_role_id": target.role_id,
        },
    )
    db.commit()

    shop_fulfillment_service.sync_user_roles(db, user.id, origin="direct")
    if server_id is not None:
        from services import shop_server_apply_service

        try:
            shop_server_apply_service.reconcile_server(db, int(server_id))
        except Exception:  # noqa: BLE001 - der Wechsel ist gebucht, Abgleich wiederholbar
            logger.warning(
                "Add-on-Abgleich fuer Server %s nach Wechsel fehlgeschlagen",
                server_id,
            )
    db.refresh(sub)
    db.refresh(ent)

    return ShopAddonSwitchResponse(
        subscription=shop_order_service.subscription_response(sub),
        entitlement=shop_order_service.entitlement_response(ent),
        previous_addon_id=current_addon_id,
        new_addon_id=target.id,
        role_changed=old_role_id != target.role_id,
    )
