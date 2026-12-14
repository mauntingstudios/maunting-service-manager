"""Wendet gebuchte Server-Extras auf einen bestehenden Server an.

Bisher kam die Extra-Platte nur beim Anlegen eines Servers an. Hier wird sie
nachgezogen: die Platte waechst um die gebuchten Add-on-GB. Der Weg geht ueber
``server_update_service``, damit Knoten-Kapazitaet, Quota und Soft-Limit genau
wie bei einer normalen Ressourcen-Aenderung geprueft werden.

Verkleinern lehnt der Dienst ab. Wer weniger Platte will, aendert das im
Server-Dialog, wo der belegte Platz geprueft wird.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import Server, ShopAddon, ShopEntitlement, User
from schemas import ServerUpdate
from services import server_update_service


def _disk_rows(db: Session, server_id: int) -> list[tuple[ShopEntitlement, ShopAddon]]:
    return (
        db.query(ShopEntitlement, ShopAddon)
        .join(ShopAddon, ShopAddon.id == ShopEntitlement.addon_id)
        .filter(
            ShopEntitlement.server_id == server_id,
            ShopEntitlement.kind == "addon",
            ShopEntitlement.status == "active",
            ShopAddon.category == "disk",
            ShopAddon.extra_storage_mb.isnot(None),
        )
        .all()
    )


def _gb(mb: int | None) -> int:
    return int(mb or 0) // 1024


def disk_addon_gb(db: Session, server_id: int) -> int:
    """Summe der gebuchten Add-on-Platte in GB (abgerundet)."""
    return sum(_gb(addon.extra_storage_mb) for _, addon in _disk_rows(db, server_id))


def apply_disk_addons(db: Session, server_id: int, user: User) -> dict[str, object]:
    """Setzt die gebuchte Add-on-Platte auf den Server. Gibt den Stand zurueck."""
    server = db.query(Server).filter(Server.id == server_id).first()
    if server is None:
        raise HTTPException(status_code=404, detail="Server nicht gefunden")

    rows = _disk_rows(db, server_id)
    gebucht = sum(_gb(addon.extra_storage_mb) for _, addon in rows)
    bereits = sum(int(ent.disk_applied_gb or 0) for ent, _ in rows)
    delta = gebucht - bereits

    if delta == 0:
        return {
            "changed": False,
            "disk_limit_gb": server.disk_limit_gb,
            "applied_gb": bereits,
        }
    if delta < 0:
        raise HTTPException(
            status_code=409,
            detail=(
                "Die gebuchte Platte ist kleiner als die bereits gesetzte. "
                "Verkleinern geht nur im Server-Dialog, weil dort der belegte "
                "Platz geprueft wird."
            ),
        )

    ziel = int(server.disk_limit_gb or 0) + delta
    server_update_service.execute_server_update(
        server_id, ServerUpdate(disk_limit_gb=ziel), db, user
    )

    for ent, addon in rows:
        ent.disk_applied_gb = _gb(addon.extra_storage_mb)
    db.commit()

    return {"changed": True, "disk_limit_gb": ziel, "applied_gb": gebucht}
