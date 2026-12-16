"""Wendet gebuchte Server-Extras auf einen bestehenden Server an.

Die Extra-Platte eines serverseitigen Add-ons gilt laufend. Gekauft, verlaengert,
ausgelaufen oder gekuendigt: `reconcile_server` zieht den Server auf den gebuchten
Stand nach. Der Wert kommt aus den aktiven Add-on-Freischaltungen des Servers,
die schon angekommenen GB stehen je Freischaltung in `disk_applied_gb`. Damit
legt ein zweiter Kauf nichts doppelt und eine Ruecknahme nimmt nur weg, was noch
nicht gesetzt ist.

Platte und Merker laufen in **einer** Transaktion unter einer Zeilensperre: ein
Doppelklick kann den Wert nicht zweimal legen.

Eine Aenderung laeuft ueber den normalen Ressourcen-Weg: Kapazitaetspruefung,
Disk-Quota auf dem Node, Soft-Limit. Scheitert ein Aufruf, bleibt der alte Wert
stehen, die Freischaltung bekommt `provisioning_error="disk_pending"` und der
naechste Lauf versucht es erneut. Nichts wird hart abgeschnitten: laesst der
belegte Platz eine Verkleinerung nicht zu, bleibt die Platte gross und der
Kunde sieht den Hinweis.
"""

from __future__ import annotations

import logging
import time

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import Server, ShopAddon, ShopEntitlement, User
from services import addon_quota_service

logger = logging.getLogger(__name__)

#: Sichtbarer Zustand, wenn der Hoster-Aufruf nicht durchging.
DISK_PENDING = "disk_pending"
#: Die Ruecknahme passt nicht, weil der belegte Platz groesser ist.
DISK_OVER_QUOTA = "disk_over_quota"
#: Beide Codes gehoeren dem Abgleich; andere Codes einer Zeile bleiben stehen.
_DISK_CODES = (DISK_PENDING, DISK_OVER_QUOTA)

#: Automatische Versuche je Server, danach bleibt der Knopf im Konto.
DISK_RETRY_MAX = 5
#: Pause zwischen zwei Versuchen in Sekunden (der Job laeuft alle 15 Minuten).
DISK_RETRY_COOLDOWN_SECONDS = 1800

_disk_retry_state: dict[int, tuple[int, float]] = {}
_disk_retry_give_up: set[int] = set()


def reset_disk_retry(server_id: int) -> None:
    """Neuer Kauf, Klick oder Erfolg: der Server ist wieder im Automatiklauf."""
    _disk_retry_state.pop(int(server_id), None)
    _disk_retry_give_up.discard(int(server_id))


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


def _pausiert(db: Session, server_id: int) -> bool:
    """Ein pausierter Server zaehlt seine Extras nicht als gebucht."""
    return addon_quota_service.server_pausiert(db, server_id)


def _disk_rows(db: Session, server_id: int) -> list[tuple[ShopEntitlement, ShopAddon]]:
    """Gebuchte Platten-Zeilen; die Regel steht in `addon_quota_service`."""
    pausiert = _pausiert(db, server_id)
    return [
        (ent, addon)
        for ent, addon in _all_disk_rows(db, server_id)
        if addon_quota_service.zaehlt(ent, server_pausiert=pausiert)
    ]


def disk_totals(db: Session, server_id: int) -> tuple[int, int]:
    """Gebuchte und schon angekommene GB dieses Servers.

    Die einzige Stelle, die die Platten-Summe rechnet.
    """
    gebucht = sum(_gb(addon.extra_storage_mb) for _, addon in _disk_rows(db, server_id))
    bereits = sum(
        int(ent.disk_applied_gb or 0) for ent, _ in _all_disk_rows(db, server_id)
    )
    return gebucht, bereits


def _set_applied(db: Session, server_id: int) -> None:
    """Schreibt den angekommenen Stand je Zeile.

    Auch ausgelaufene und pausierte Zeilen werden auf 0 gesetzt. Sonst zaehlt
    ein alter Wert beim naechsten Lauf noch mit und die Platte schrumpft erneut.
    Fremde Fehlercodes einer Zeile bleiben stehen; nur die Codes des Abgleichs
    werden geraeumt.
    """
    rows = _all_disk_rows(db, server_id)
    aktiv = {(ent.id, addon.id): (ent, addon) for ent, addon in rows}
    zaehlt = {ent.id for ent, _ in _disk_rows(db, server_id)}
    for (ent_id, _), (ent, addon) in aktiv.items():
        ent.disk_applied_gb = _gb(addon.extra_storage_mb) if ent_id in zaehlt else 0
        if ent.provisioning_error in _DISK_CODES:
            ent.provisioning_error = None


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


def _lock_server(db: Session, server_id: int) -> Server | None:
    """Sperrt die Serverzeile: zwei Laeufe sehen nie denselben alten Stand."""
    return (
        db.query(Server)
        .filter(Server.id == server_id)
        .with_for_update()
        .first()
    )


def reconcile_server(
    db: Session, server_id: int, *, commit: bool = True
) -> dict[str, object]:
    """Zieht die Add-on-Platte eines Servers nach. Gibt den Stand zurueck.

    Laeuft nach Kauf, Verlaengerung, Auslauf, Kuendigung, Pause und Fortsetzen.
    Doppelt zaehlen ist ausgeschlossen, weil jede Freischaltung ihre schon
    gesetzten GB merkt. ``commit=False`` laesst die Transaktion dem Aufrufer.
    """
    server = _lock_server(db, server_id)
    if server is None:
        return {"changed": False, "reason": "server_missing"}
    ergebnis = _reconcile(db, server, commit=commit)
    # Gekaufte Extra-Slots laufen im selben Abgleich wie die Platte.
    try:
        from services import shop_slot_service

        slot_ergebnis = shop_slot_service.reconcile_server_slots(
            db, server_id, commit=commit
        )
    except Exception:  # noqa: BLE001 - ein Add-on-Abgleich darf den Kauf nicht kippen
        logger.warning("Slot-Abgleich fuer Server %s fehlgeschlagen", server_id)
        slot_ergebnis = {}
    if slot_ergebnis.get("changed"):
        ergebnis["changed"] = True
    return ergebnis


def _reconcile(db: Session, server: Server, *, commit: bool) -> dict[str, object]:
    gebucht, bereits = disk_totals(db, server.id)
    delta = gebucht - bereits
    if delta == 0:
        # Nichts zu tun; ein alter Hinweis wird trotzdem geraeumt.
        _set_applied(db, server.id)
        reset_disk_retry(server.id)
        if commit:
            db.commit()
        return {
            "changed": False,
            "disk_limit_gb": server.disk_limit_gb,
            "applied_gb": bereits,
        }

    ziel = max(1, int(server.disk_limit_gb or 0) + delta)
    try:
        # Platte und Merker in einer Transaktion: ein zweiter Klick sieht
        # entweder beides oder nichts.
        with db.begin_nested():
            _set_disk(db, server, ziel)
            _set_applied(db, server.id)
    except HTTPException as exc:
        # Verkleinern, das der belegte Platz nicht zulaesst: eigener Hinweis.
        _mark_pending(
            db, server.id, code=DISK_OVER_QUOTA if delta < 0 else DISK_PENDING
        )
        logger.warning(
            "Add-on-Platte fuer Server %s nicht angewendet: %s",
            server.id,
            getattr(exc, "detail", "HTTP-Fehler"),
        )
        if commit:
            db.commit()
        return {
            "changed": False,
            "pending": True,
            "reason": "apply_failed",
            "disk_limit_gb": server.disk_limit_gb,
            "applied_gb": bereits,
        }
    except Exception as exc:  # noqa: BLE001 - Hoster-Aufruf darf den Kauf nicht kippen
        _mark_pending(
            db, server.id, code=DISK_OVER_QUOTA if delta < 0 else DISK_PENDING
        )
        logger.warning(
            "Add-on-Platte fuer Server %s nicht angewendet (%s)",
            server.id,
            type(exc).__name__,
        )
        if commit:
            db.commit()
        return {
            "changed": False,
            "pending": True,
            "reason": "apply_failed",
            "disk_limit_gb": server.disk_limit_gb,
            "applied_gb": bereits,
        }

    reset_disk_retry(server.id)
    if commit:
        db.commit()
    return {"changed": True, "disk_limit_gb": ziel, "applied_gb": gebucht}


def _mark_pending(db: Session, server_id: int, *, code: str = DISK_PENDING) -> None:
    """Merkt den Fehlschlag sichtbar, damit der naechste Lauf es erneut versucht.

    Ein gescheiterter Abgleich betrifft auch die schon ausgelaufenen Zeilen, weil
    deren ``disk_applied_gb`` noch auf dem Server liegt.
    """
    for ent, _ in _all_disk_rows(db, server_id):
        ent.provisioning_error = code


def _ensure_zugriff(db: Session, server_id: int, user: User) -> None:
    """Eigener Serververtrag oder Shop-Recht; sonst 403.

    Der Kunde hat kein ``server.resources.manage``. Die Platte kommt aus seinem
    gebuchten Vertrag, darum entscheidet der Vertrag — nicht das Server-Recht.
    """
    from services import permission_service

    if permission_service.has_global_permission(db, user, "shop.write"):
        return
    eigen = (
        db.query(ShopEntitlement.id)
        .filter(
            ShopEntitlement.kind == "server",
            ShopEntitlement.server_id == server_id,
            ShopEntitlement.user_id == user.id,
        )
        .first()
    )
    if eigen is None:
        raise HTTPException(status_code=403, detail="Kein Zugriff auf diesen Server")


def apply_disk_addons(db: Session, server_id: int, user: User) -> dict[str, object]:
    """Knopf im Konto: eigener Vertrag, dann derselbe Abgleich wie im Lauf.

    Wachsen und Zuruecknehmen laufen beide hier durch, damit der Kunde vor der
    Ruecknahme genauso geprueft wird wie davor.
    """
    server = _lock_server(db, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="Server nicht gefunden")
    _ensure_zugriff(db, server_id, user)
    return _reconcile(db, server, commit=True)


def retry_pending_disk(db: Session) -> int:
    """Setzt offene Add-on-Platten erneut, begrenzt je Server.

    Laeuft mit dem bestehenden Disk-Job, baut keinen eigenen Scheduler. Nach
    ``DISK_RETRY_MAX`` Versuchen bleibt der Hinweis stehen und der Kunde nutzt
    den Knopf in den Abos; ein neuer Kauf oder ein Klick nimmt den Server
    wieder auf. Liefert die Zahl der versuchten Server.
    """
    jetzt = time.monotonic()
    offene = (
        db.query(ShopEntitlement.server_id)
        .filter(
            ShopEntitlement.kind == "addon",
            ShopEntitlement.server_id.isnot(None),
            ShopEntitlement.provisioning_error.in_(_DISK_CODES),
        )
        .distinct()
        .all()
    )
    versuche = 0
    for (server_id,) in offene:
        server_id = int(server_id)
        if server_id in _disk_retry_give_up:
            continue
        attempts, zuletzt = _disk_retry_state.get(server_id, (0, 0.0))
        if jetzt - zuletzt < DISK_RETRY_COOLDOWN_SECONDS:
            continue
        _disk_retry_state[server_id] = (attempts + 1, jetzt)
        versuche += 1
        try:
            ergebnis = reconcile_server(db, server_id)
        except Exception:  # noqa: BLE001 - ein Server darf den Lauf nicht kippen
            db.rollback()
            logger.warning("Disk-Retry fuer Server %s fehlgeschlagen", server_id)
            continue
        if not ergebnis.get("pending"):
            reset_disk_retry(server_id)
        elif attempts + 1 >= DISK_RETRY_MAX:
            _disk_retry_state.pop(server_id, None)
            _disk_retry_give_up.add(server_id)
            logger.info(
                "Disk-Retry fuer Server %s nach %s Versuchen beendet",
                server_id,
                DISK_RETRY_MAX,
            )
    return versuche


def move_server_addons(
    db: Session, order_id: int, alt_server_id: int, neu_server_id: int
) -> int:
    """Serverwechsel: die Add-ons wandern mit, der alte Server gibt sie zurueck.

    Ohne diesen Schritt bliebe die Extra-Platte auf dem alten Server liegen und
    der neue Server haette sie nicht. Liefert die Zahl der bewegten Zeilen.
    """
    if alt_server_id == neu_server_id:
        return 0
    rows = (
        db.query(ShopEntitlement)
        .filter(
            ShopEntitlement.order_id == order_id,
            ShopEntitlement.kind == "addon",
            ShopEntitlement.server_id == alt_server_id,
        )
        .with_for_update()
        .all()
    )
    if not rows:
        return 0
    weg = sum(int(ent.disk_applied_gb or 0) for ent in rows)
    for ent in rows:
        ent.server_id = neu_server_id
        # Der neue Server faengt ohne Extra an; der naechste Abgleich legt es.
        ent.disk_applied_gb = 0
    db.flush()
    alt = _lock_server(db, alt_server_id)
    if alt is not None and weg > 0:
        alt.disk_limit_gb = max(1, int(alt.disk_limit_gb or 0) - weg)
        db.flush()
    db.commit()
    return len(rows)
