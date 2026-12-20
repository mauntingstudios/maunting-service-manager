"""Geteilte Rechnungs- und Stripe-Checkout-Helfer für Pass- und Kosmetik-Käufe."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from models import ShopCoupon, ShopOrder, ShopOrderItem, User
from services import (
    shop_coupon_service,
    shop_order_service,
    shop_seller_settings_service,
    stripe_service,
    stripe_settings_service,
)

WITHDRAWAL_CONSENT_TEXT_VERSION = "2026-12-v1"
WITHDRAWAL_CONSENT_ERROR = (
    "Bitte bestätige vor dem Kauf den sofortigen Leistungsbeginn und den "
    "Verlust des 14-tägigen Widerrufsrechts (§ 356 Abs. 5 BGB)."
)


class BillingValidationError(ValueError):
    """Rechnungs- oder Gutscheineingabe ist ungültig."""


class BillingConflictError(ValueError):
    """Zahlungskonfiguration oder Gutschein blockiert den Checkout."""


class BillingServiceError(ValueError):
    """Stripe-Integration meldet einen vorgelagerten Fehler."""


def record_withdrawal_consent(
    *,
    confirm_immediate_execution: bool,
    confirm_withdrawal_loss: bool,
) -> tuple[datetime, str]:
    """Prüft beide Bestätigungen nach § 356 Abs. 5 BGB und liefert (Zeitpunkt, Textversion)."""
    if confirm_immediate_execution is not True or confirm_withdrawal_loss is not True:
        raise BillingValidationError(WITHDRAWAL_CONSENT_ERROR)
    return datetime.now(timezone.utc), WITHDRAWAL_CONSENT_TEXT_VERSION


def resolve_payment_mode(*, debug_mode: bool) -> str:
    if stripe_settings_service.configured():
        return "stripe"
    return "demo" if debug_mode else "unconfigured"


def load_billing_defaults(db: Session, user: User) -> dict[str, str | None] | None:
    """Liest vorhandene Rechnungsdaten aus der letzten Bestellung oder der Konto-E-Mail."""
    last_order = (
        db.query(ShopOrder)
        .filter(
            ShopOrder.user_id == user.id,
            ShopOrder.buyer_name.isnot(None),
            ShopOrder.buyer_street.isnot(None),
            ShopOrder.buyer_postal_code.isnot(None),
            ShopOrder.buyer_city.isnot(None),
            ShopOrder.buyer_country.isnot(None),
            ShopOrder.buyer_email.isnot(None),
        )
        .order_by(ShopOrder.created_at.desc(), ShopOrder.id.desc())
        .first()
    )
    if last_order is not None:
        return {
            "buyer_name": last_order.buyer_name,
            "buyer_street": last_order.buyer_street,
            "buyer_postal_code": last_order.buyer_postal_code,
            "buyer_city": last_order.buyer_city,
            "buyer_country": last_order.buyer_country,
            "buyer_email": last_order.buyer_email,
        }
    user_email = getattr(user, "email", None)
    if isinstance(user_email, str) and user_email.strip():
        return {"buyer_email": user_email.strip()}
    return None


def normalize_buyer_fields(
    *,
    buyer_name: str | None,
    buyer_street: str | None,
    buyer_postal_code: str | None,
    buyer_city: str | None,
    buyer_country: str | None,
    buyer_email: str | None,
) -> dict[str, str | None]:
    vals = {
        "buyer_name": (buyer_name or "").strip() or None,
        "buyer_street": (buyer_street or "").strip() or None,
        "buyer_postal_code": (buyer_postal_code or "").strip() or None,
        "buyer_city": (buyer_city or "").strip() or None,
        "buyer_country": ((buyer_country or "").strip().upper() or None),
        "buyer_email": (buyer_email or "").strip() or None,
    }
    # Die Anschrift ist optional; die Rechnungs-E-Mail darf allein stehen.
    anschrift = (
        vals["buyer_name"],
        vals["buyer_street"],
        vals["buyer_postal_code"],
        vals["buyer_city"],
        vals["buyer_country"],
    )
    if any(anschrift) and not all(anschrift):
        raise BillingValidationError("Bitte alle Rechnungsfelder vollständig ausfüllen")
    if vals["buyer_country"] and (
        len(vals["buyer_country"]) != 2 or not vals["buyer_country"].isalpha()
    ):
        raise BillingValidationError("Ländercode muss aus genau 2 Buchstaben bestehen (z. B. DE)")
    if vals["buyer_email"] and "@" not in vals["buyer_email"]:
        raise BillingValidationError("Bitte eine gültige Rechnungs-E-Mail angeben")
    return vals


def validate_coupon_and_urls(
    db: Session,
    *,
    coupon_code: str | None,
    kind: str,
    gross_before_coupon_cents: int,
    use_demo: bool,
    debug_mode: bool,
    return_url: str | None,
    cancel_url: str | None,
) -> tuple[ShopCoupon | None, str | None, int, int, str | None, str | None]:
    from services.shop_catalog_service import ShopConfigurationError

    coupon: ShopCoupon | None = None
    clean_coupon_code: str | None = None
    coupon_discount_cents = 0
    if coupon_code and coupon_code.strip():
        try:
            coupon, coupon_discount_cents = shop_coupon_service.validate_coupon_for_order(
                db,
                coupon_code,
                kind=kind,
                plan_id=None,
                gross_before_coupon_cents=gross_before_coupon_cents,
            )
            clean_coupon_code = coupon.code
        except ShopConfigurationError as exc:
            raise BillingValidationError(str(exc)) from exc

    gross_cents = max(0, gross_before_coupon_cents - coupon_discount_cents)

    if use_demo:
        if not debug_mode:
            raise BillingConflictError("Demo-Zahlung ist im Produktivbetrieb deaktiviert")
        if stripe_settings_service.configured():
            raise BillingConflictError("Stripe ist konfiguriert; Demo-Zahlung ist deaktiviert")

    resolved_return_url: str | None = None
    resolved_cancel_url: str | None = None
    if not use_demo and gross_cents > 0:
        try:
            resolved_return_url = stripe_service.validate_redirect_url(return_url)
            resolved_cancel_url = stripe_service.validate_redirect_url(cancel_url)
        except stripe_service.StripeError as exc:
            raise BillingValidationError(str(exc)) from exc

    return (
        coupon,
        clean_coupon_code,
        coupon_discount_cents,
        gross_cents,
        resolved_return_url,
        resolved_cancel_url,
    )


def compute_tax_breakdown(gross_cents: int) -> tuple[int, int, int]:
    small_business = bool(shop_seller_settings_service.read().get("small_business"))
    tax_rate = 0 if small_business else 19
    net_cents = round(gross_cents * 100 / (100 + tax_rate)) if tax_rate else gross_cents
    tax_cents = gross_cents - net_cents
    return tax_rate, net_cents, tax_cents


def finalize_one_time_order_checkout(
    db: Session,
    *,
    order: ShopOrder,
    order_item: ShopOrderItem,
    user: User,
    coupon: ShopCoupon | None,
    use_demo: bool,
    resolved_return_url: str | None,
    resolved_cancel_url: str | None,
    idempotency_prefix: str,
) -> tuple[ShopOrder, str | None]:
    if use_demo:
        return shop_order_service.mark_demo_paid(db, order), None

    if order.gross_cents == 0:
        paid_order = shop_order_service.apply_payment(
            db, order, provider="coupon", reference=f"coupon-{order.number}"
        )
        db.commit()
        return paid_order, None

    stripe_promo_id: str | None = None
    if coupon is not None:
        is_abo = stripe_service.is_recurring_subscription_order(order)
        if (
            (coupon.max_redemptions is not None or is_abo)
            and not coupon.stripe_promotion_code_id
            and stripe_settings_service.resolve_secret_key()
        ):
            try:
                coupon = shop_coupon_service.sync_coupon_to_stripe(
                    db, coupon, actor_id=user.id, commit=False
                )
            except stripe_service.StripeError as exc:
                db.rollback()
                raise BillingServiceError(str(exc)) from exc
        if coupon.stripe_promotion_code_id:
            stripe_promo_id = coupon.stripe_promotion_code_id

    try:
        session_id, url = stripe_service.create_checkout_session(
            order,
            order_item,
            success_url=resolved_return_url,
            cancel_url=resolved_cancel_url,
            stripe_promotion_code_id=stripe_promo_id,
            idempotency_key=f"{idempotency_prefix}-{order.id}",
        )
    except stripe_service.StripeNotConfigured as exc:
        db.rollback()
        raise BillingConflictError(str(exc)) from exc
    except stripe_service.StripeError as exc:
        db.rollback()
        raise BillingServiceError(str(exc)) from exc

    order.payment_reference = session_id
    db.commit()
    return order, url
