"""Wendet gebuchte Server-Extras auf einen bestehenden Server an.

Die Extra-Platte eines serverseitigen Add-ons gilt laufend. Gekauft, verlaengert,
ausgelaufen oder gekuendigt: `reconcile_server` zieht den Server auf den gebuchten
Stand nach. Der Wert kommt aus den aktiven Add-on-Freischaltungen des Servers,
die schon angekommenen GB stehen je Freischaltung in `disk_applied_gb`. Damit
legt ein zweiter Kauf nichts doppelt und eine Ruecknahme nimmt nur weg, was noch
nicht gesetzt ist.

Eine Aenderung laeuft ueber den normalen Ressourcen-Weg: Kapazitaetspruefung,
Disk-Quota auf dem Node, Soft-Limit. Scheitert ein Aufruf, bleibt der alte Wert
stehen, die Freischaltung bekommt `provisioning_error="disk_pending"` und der
naechste Lauf versucht es erneut. Nichts wird hart abgeschnitten: laesst der
belegte Platz eine Verkleinerung nicht zu, bleibt die Platte gross und der
Kunde sieht den Hinweis.
"""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import Server, ShopAddon, ShopEntitlement, User
from schemas import ServerUpdate
from services import server_update_service

logger = logging.getLogger(__name__)

#: Sichtbarer Zustand, wenn der Hoster-Aufruf nicht durchging.
DISK_PENDING = "disk_pending"
#: Die Ruecknahme passt nicht, weil der belegte Platz groesser ist.
DISK_OVER_QUOTA = "disk_over_quota"


def _all_disk_rows(
    db: Session, server_id: int
) -> list[tuple[ShopEntitlement, ShopAddon]]:
    """Alle Platten-Add-ons des Servers, auch ausgelaufene.

    Auch eine ausgelaufene Freischaltung zaehlt bei ``disk_applied_gb`` mit,
    sonst wuesste die Ruecknahme nicht, was sie wegnehmen soll.
    """
    return (
        db.query(ShopEntitlement, ShopAddon)
        .join(ShopAddon, ShopAddon.id == ShopEntitlement.addon_id)
        .filter(
            ShopEntitlement.server_id == server_id,
            ShopEntitlement.kind == "addon",
            ShopAddon.category == "disk",
            ShopAddon.extra_storage_mb.isnot(None),
        )
        .all()
    )


def _disk_rows(db: Session, server_id: int) -> list[tuple[ShopEntitlement, ShopAddon]]:
    return [
        (ent, addon)
        for ent, addon in _all_disk_rows(db, server_id)
        if ent.status == "active"
    ]


def _gb(mb: int | None) -> int:
    # Unter 1024 MB wird beim Anlegen abgelehnt; hier bleibt nur die ganze GB.
    return int(mb or 0) // 1024


def _set_disk(db: Session, server: Server, ziel: int) -> None:
    """Setzt die Platte ueber den normalen Weg. Bei Fehler bleibt der alte Wert."""
    from services.node_capacity import ensure_strict_capacity_fits, sync_node_disk_quota

    ensure_strict_capacity_fits(
        db,
        server.node,
        new_disk_limit_gb=ziel,
        exclude_server_id=server.id,
    )

    alt = server.disk_limit_gb
    server.disk_limit_gb = ziel
    db.flush()
    try:
        sync_node_disk_quota(
            server.node,
            server.id,
            ziel,
            enforce=True,
            install_dir=server.install_dir,
        )
        import routers.servers as srv

        srv.evaluate_disk_soft_limit(db, server)
    except Exception:
        server.disk_limit_gb = alt
        db.flush()
        raise


def reconcile_server(db: Session, server_id: int) -> dict[str, object]:
    """Zieht die Add-on-Platte eines Servers nach. Gibt den Stand zurueck.

    Laeuft nach Kauf, Verlaengerung, Auslauf und Kuendigung. Doppelt zaehlen ist
    ausgeschlossen, weil jede Freischaltung ihre schon gesetzten GB merkt.
    """
    server = db.query(Server).filter(Server.id == server_id).first()
    if server is None:
        return {"changed": False, "reason": "server_missing"}

    rows = _disk_rows(db, server_id)
    bereits = sum(
        int(ent.disk_applied_gb or 0) for ent, _ in _all_disk_rows(db, server_id)
    )
    gebucht = sum(_gb(addon.extra_storage_mb) for _, addon in rows)
    delta = gebucht - bereits
    if delta == 0:
        return {
            "changed": False,
            "disk_limit_gb": server.disk_limit_gb,
            "applied_gb": bereits,
        }

    ziel = max(1, int(server.disk_limit_gb or 0) + delta)
    try:
        _set_disk(db, server, ziel)
    except HTTPException as exc:
        db.rollback()
        # Verkleinern, das der belegte Platz nicht zulaesst: eigener Hinweis.
        _mark_pending(
            db, rows, code=DISK_OVER_QUOTA if delta < 0 else DISK_PENDING
        )
        logger.warning(
            "Add-on-Platte fuer Server %s nicht angewendet: %s",
            server_id,
            getattr(exc, "detail", "HTTP-Fehler"),
        )
        return {
            "changed": False,
            "pending": True,
            "reason": "apply_failed",
            "disk_limit_gb": server.disk_limit_gb,
            "applied_gb": bereits,
        }
    except Exception as exc:  # noqa: BLE001 - Hoster-Aufruf darf den Kauf nicht kippen
        db.rollback()
        _mark_pending(
            db, rows, code=DISK_OVER_QUOTA if delta < 0 else DISK_PENDING
        )
        logger.warning(
            "Add-on-Platte fuer Server %s nicht angewendet (%s)",
            server_id,
            type(exc).__name__,
        )
        return {
            "changed": False,
            "pending": True,
            "reason": "apply_failed",
            "disk_limit_gb": server.disk_limit_gb,
            "applied_gb": bereits,
        }

    for ent, addon in rows:
        ent.disk_applied_gb = _gb(addon.extra_storage_mb)
        ent.provisioning_error = None
    db.commit()

    return {"changed": True, "disk_limit_gb": ziel, "applied_gb": gebucht}


def _mark_pending(
    db: Session,
    rows: list[tuple[ShopEntitlement, ShopAddon]],
    *,
    code: str = DISK_PENDING,
) -> None:
    """Merkt den Fehlschlag sichtbar, damit der naechste Lauf es erneut versucht.

    Ein gescheiterter Abgleich betrifft auch die schon ausgelaufenen Zeilen, weil
    deren ``disk_applied_gb`` noch auf dem Server liegt.
    """
    server_ids = {int(ent.server_id) for ent, _ in rows if ent.server_id is not None}
    for ent, _ in rows:
        ent.provisioning_error = code
    # Die ausgelaufenen Zeilen desselben Servers tragen den Wert noch.
    for server_id in server_ids:
        for ent, _ in _all_disk_rows(db, server_id):
            ent.provisioning_error = code
    try:
        db.commit()
    except Exception:  # noqa: BLE001 - Zustand ist nur ein Hinweis
        db.rollback()


def apply_disk_addons(db: Session, server_id: int, user: User) -> dict[str, object]:
    """Manueller Aufruf aus dem Panel: prueft das Recht und zieht dann nach."""
    server = db.query(Server).filter(Server.id == server_id).first()
    if server is None:
        raise HTTPException(status_code=404, detail="Server nicht gefunden")

    rows = _disk_rows(db, server_id)
    gebucht = sum(_gb(addon.extra_storage_mb) for _, addon in rows)
    bereits = sum(
        int(ent.disk_applied_gb or 0) for ent, _ in _all_disk_rows(db, server_id)
    )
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
                "Verkleinern geht nur ueber den Lauf der Freischaltung, weil dort "
                "der belegte Platz geprueft wird."
            ),
        )

    # Manueller Weg: derselbe Ressourcen-Pfad wie im Server-Dialog, samt Recht.
    ziel = int(server.disk_limit_gb or 0) + delta
    server_update_service.execute_server_update(
        server_id, ServerUpdate(disk_limit_gb=ziel), db, user
    )

    for ent, addon in rows:
        ent.disk_applied_gb = _gb(addon.extra_storage_mb)
        ent.provisioning_error = None
    db.commit()

    return {"changed": True, "disk_limit_gb": ziel, "applied_gb": gebucht}
