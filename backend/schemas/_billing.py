"""Geteilte Rechnungs- und Checkout-Basisschemas für Pass- und Kosmetik-Käufe."""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel, Field, StrictBool, model_validator


class BuyerBillingDefaults(BaseModel):
    buyer_name: str | None = None
    buyer_street: str | None = None
    buyer_postal_code: str | None = None
    buyer_city: str | None = None
    buyer_country: str | None = None
    buyer_email: str | None = None


class BuyerBillingCheckoutBase(BaseModel):
    use_demo: StrictBool = False
    coupon_code: str | None = Field(default=None, max_length=48)
    buyer_name: str | None = Field(default=None, max_length=160)
    buyer_street: str | None = Field(default=None, max_length=160)
    buyer_postal_code: str | None = Field(default=None, max_length=16)
    buyer_city: str | None = Field(default=None, max_length=120)
    buyer_country: str | None = Field(default=None, max_length=2)
    buyer_email: str | None = Field(default=None, max_length=254)
    return_url: str | None = Field(default=None, max_length=512)
    cancel_url: str | None = Field(default=None, max_length=512)
    confirm_immediate_execution: StrictBool = False
    confirm_withdrawal_loss: StrictBool = False

    @model_validator(mode="after")
    def _validate_billing(self) -> Self:
        for field_name in (
            "coupon_code",
            "buyer_name",
            "buyer_street",
            "buyer_postal_code",
            "buyer_city",
            "buyer_country",
            "buyer_email",
        ):
            val = getattr(self, field_name)
            if isinstance(val, str):
                cleaned = val.strip()
                setattr(self, field_name, cleaned or None)
        if self.buyer_country:
            self.buyer_country = self.buyer_country.upper()
            if len(self.buyer_country) != 2 or not self.buyer_country.isalpha():
                raise ValueError("Ländercode muss aus genau 2 Buchstaben bestehen (z. B. DE)")
        # Die Anschrift ist optional; die Rechnungs-E-Mail darf allein stehen.
        # Sobald ein Anschriftfeld gefüllt ist, muss die Anschrift vollständig sein.
        anschrift = (
            self.buyer_name,
            self.buyer_street,
            self.buyer_postal_code,
            self.buyer_city,
            self.buyer_country,
        )
        if any(anschrift) and not all(anschrift):
            raise ValueError("Bitte alle Rechnungsfelder vollständig ausfüllen")
        if self.buyer_email and "@" not in self.buyer_email:
            raise ValueError("Bitte eine gültige Rechnungs-E-Mail angeben")
        return self
