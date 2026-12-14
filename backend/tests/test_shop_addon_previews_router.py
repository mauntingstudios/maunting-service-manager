"""Endpunkt fuer die Storefront-Gesamtmenge: mit und ohne Anmeldung."""

from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import User
from schemas.shop import ShopAddonWrite
from services import shop_addon_service


def _addon(db: Session, actor_id: int, **werte):
    base = {
        "slug": f"a-{uuid4().hex[:8]}",
        "name": "Extra",
        "category": "ai_quota",
        "price_cents": 199,
        "extra_ai_tokens": 1000,
        "ai_period": "month",
    }
    base.update(werte)
    return shop_addon_service.create_addon(db, ShopAddonWrite(**base), actor_id=actor_id)


def test_ohne_anmeldung_abgewiesen(client: TestClient):
    res = client.get("/api/shop/addons/previews")

    assert res.status_code == 401


def test_mit_anmeldung_nur_zahlen(
    client: TestClient, db: Session, user_cookies: dict, regular_user: User
):
    addon = _addon(db, regular_user.id)

    res = client.get("/api/shop/addons/previews", cookies=user_cookies)

    assert res.status_code == 200, res.text
    rows = res.json()
    zeile = next(row for row in rows if row["addon_id"] == addon.id)
    assert set(zeile) == {
        "addon_id",
        "scope",
        "unit",
        "period",
        "current",
        "after",
        "unlimited",
    }
    assert zeile["scope"] == "account"
    assert zeile["unit"] == "tokens"
    assert zeile["period"] == "month"
    assert isinstance(zeile["current"], int) and isinstance(zeile["after"], int)
