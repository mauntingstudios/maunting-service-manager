"""Bestandsskript fuer Schritt 4: zaehlt, aendert nichts, laesst sich wiederholen."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy.orm import Session

from models import ShopAddon, User
from schemas.shop import ShopAddonWrite
from scripts import shop_inventory_report
from services import shop_addon_service


def _owner(db: Session) -> User:
    user = User(
        username=f"owner-{uuid4().hex[:6]}",
        password_hash="x",
        is_owner=True,
        is_active=True,
    )
    db.add(user)
    db.commit()
    return user


def _addon(db: Session, user: User, *, category: str, slug: str) -> ShopAddon:
    return shop_addon_service.create_addon(
        db,
        ShopAddonWrite(
            slug=slug,
            name=slug,
            category=category,
            price_cents=199,
            extra_storage_mb=1024,
        ),
        actor_id=user.id,
    )


def test_bericht_zaehlt_und_aendert_nichts(db: Session):
    user = _owner(db)
    _addon(db, user, category="disk", slug=f"disk-{uuid4().hex[:6]}")
    addons_vorher = db.query(ShopAddon).count()

    daten = shop_inventory_report.bericht(db)

    assert daten["addons_gesamt"] == addons_vorher
    assert db.query(ShopAddon).count() == addons_vorher
    assert daten["koennte_verloren_gehen"] == 0


def test_bericht_ist_wiederholbar(db: Session):
    user = _owner(db)
    _addon(db, user, category="disk", slug=f"disk-{uuid4().hex[:6]}")

    erst = shop_inventory_report.bericht(db)
    zweit = shop_inventory_report.bericht(db)

    assert erst == zweit


def test_anwenden_meldet_nur_zaehler(db: Session):
    ergebnis = shop_inventory_report.anwenden(db)

    assert set(ergebnis) == {"server_versucht", "server_ok"}
    assert ergebnis["server_versucht"] >= 0
