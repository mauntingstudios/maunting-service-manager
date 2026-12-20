"""Slot-Steuerung ueber Blueprint-Ziele (`players`), `config_wishes` und Runtime-Env.

Schreibt gebuchte oder geaenderte Spieler-Slots an das im Blueprint deklarierte
Ziel: INI- oder Regex-Wunsch auf ``server.config_wishes_json`` (ueberlebt
Server-Autosaves und reist auf Remote-Nodes mit ``prepare_runtime`` mit) oder
verschluesselte Umgebungsvariable via ``ServerRuntimeEnv``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from sqlalchemy.orm import Session

from blueprints.registry import get_registry
from blueprints.schema import BlueprintPlayers
from models import Server, ShopAddon, ShopEntitlement
from services import addon_quota_service, server_config_wishes, server_runtime_env

logger = logging.getLogger(__name__)


class SlotConfigurationError(ValueError):
    """Ungueltige Slot-Anforderung; wird am API-Rand auf HTTP 422 abgebildet."""


def get_blueprint_players(game_type: str) -> BlueprintPlayers | None:
    """Liefert das ``players``-Schema des Blueprints oder ``None``."""
    entry = get_registry().get(game_type)
    if entry is None:
        return None
    return getattr(entry.blueprint, "players", None)


def _extract_regex_slots(replacement_template: str, actual_replacement: str) -> int | None:
    parts = replacement_template.split("{SLOTS}", 1)
    if len(parts) != 2:
        return None
    pattern = f"^{re.escape(parts[0])}(\\d+){re.escape(parts[1])}$"
    match = re.fullmatch(pattern, actual_replacement)
    if not match:
        return None
    return int(match.group(1))


def _entitlement_slots(db: Session, server_id: int) -> int | None:
    """Im Server-Vertrag gebuchte Basis-Slots ohne Add-ons."""
    ent = (
        db.query(ShopEntitlement)
        .filter(
            ShopEntitlement.server_id == server_id,
            ShopEntitlement.kind == "server",
            ShopEntitlement.status == "active",
            ShopEntitlement.slots.isnot(None),
        )
        .order_by(ShopEntitlement.id.desc())
        .first()
    )
    return int(ent.slots or 0) if ent is not None else None


def _applied_slots(db: Session, server: Server) -> int | None:
    """Der zuletzt in das Blueprint-Ziel geschriebene Slot-Wert."""
    players = get_blueprint_players(server.game_type)
    if players is None:
        return None
    target = players.configTarget
    wishes = server_config_wishes.lese(getattr(server, "config_wishes_json", None))
    if target.type == "ini" and target.file and target.section and target.key:
        for wish in wishes:
            if (
                wish.art == server_config_wishes.ART_INI
                and wish.datei.casefold() == target.file.casefold()
                and wish.sektion.casefold() == target.section.casefold()
                and wish.schluessel.casefold() == target.key.casefold()
                and wish.wert.isdigit()
            ):
                return int(wish.wert)
    elif target.type == "regex" and target.file and target.regex and target.replacement:
        for wish in wishes:
            if (
                wish.art == server_config_wishes.ART_REGEX
                and wish.datei.casefold() == target.file.casefold()
                and wish.finde == target.regex
            ):
                parsed = _extract_regex_slots(target.replacement, wish.setze)
                if parsed is not None:
                    return parsed
    elif target.type == "env" and target.key:
        env = server_runtime_env.get_runtime_env(server.id, db=db)
        raw = env.get(target.key)
        if raw and raw.isdigit():
            return int(raw)
    return None


def _all_slot_addon_rows(
    db: Session, server_id: int
) -> list[tuple[ShopEntitlement, ShopAddon]]:
    """Alle Slot-Add-ons eines Servers (inkl. ausgelaufener/widerrufener fuer ``slots_applied``)."""
    return (
        db.query(ShopEntitlement, ShopAddon)
        .join(ShopAddon, ShopAddon.id == ShopEntitlement.addon_id)
        .filter(
            ShopEntitlement.server_id == server_id,
            ShopEntitlement.kind == "addon",
            ShopAddon.category == "slots",
            ShopAddon.extra_slots.isnot(None),
        )
        .all()
    )


def _active_slot_addon_rows(
    db: Session,
    server_id: int,
    *,
    all_rows: list[tuple[ShopEntitlement, ShopAddon]] | None = None,
) -> list[tuple[ShopEntitlement, ShopAddon]]:
    """Aktive, nicht pausierte Slot-Add-on-Zeilen eines Servers."""
    rows = _all_slot_addon_rows(db, server_id) if all_rows is None else all_rows
    pausiert = addon_quota_service.server_pausiert(db, server_id)
    return [
        (ent, addon)
        for ent, addon in rows
        if addon_quota_service.zaehlt(ent, server_pausiert=pausiert)
    ]


def mark_slot_addons_applied(db: Session, server_id: int) -> None:
    """Merkt je Slot-Add-on die aktuell angewandten Extra-Slots (0 fuer inaktive)."""
    all_rows = _all_slot_addon_rows(db, server_id)
    if not all_rows:
        return
    aktiv_ids = {
        ent.id for ent, _ in _active_slot_addon_rows(db, server_id, all_rows=all_rows)
    }
    for ent, addon in all_rows:
        ent.slots_applied = (
            max(0, int(addon.extra_slots or 0)) if ent.id in aktiv_ids else 0
        )
    db.flush()


@dataclass(frozen=True)
class EffektiveSlots:
    """Einheitliche Slot-Berechnung mit klarer Trennung von Basis und Extras.

    - ``basis``: Basis-Slots (aus aktivem Server-Vertrag oder ``applied - bereits``).
    - ``extra``: Summe aktiver servergebundener Slot-Add-ons.
    - ``applied``: Zuletzt in das Blueprint-Ziel (config_wishes / Runtime-Env) geschriebener Wert.
    - ``gesamt``: Wirksame Gesamt-Slots (immer ``basis + extra``, ohne Doppelzaehlung).
    """

    basis: int | None
    extra: int
    applied: int | None
    gesamt: int | None


def effektive_slots(
    db: Session,
    server: Server,
    *,
    basis_override: int | None = None,
) -> EffektiveSlots:
    """Zentrale Slot-Berechnung fuer Lesen, Abgleich und Setzen."""
    all_rows = _all_slot_addon_rows(db, server.id)
    active_rows = _active_slot_addon_rows(db, server.id, all_rows=all_rows)
    extra = sum(max(0, int(addon.extra_slots or 0)) for _, addon in active_rows)
    bereits = sum(max(0, int(ent.slots_applied or 0)) for ent, _ in all_rows)
    applied = _applied_slots(db, server)

    if basis_override is not None:
        basis: int | None = int(basis_override)
    else:
        ent_basis = _entitlement_slots(db, server.id)
        if ent_basis is not None:
            basis = ent_basis
        elif applied is not None:
            basis = max(0, int(applied) - bereits)
        else:
            basis = None

    if basis is not None:
        gesamt: int | None = basis + extra
    elif extra > 0:
        gesamt = extra
    else:
        gesamt = None
    return EffektiveSlots(basis=basis, extra=extra, applied=applied, gesamt=gesamt)


def read_configured_slots(db: Session, server: Server) -> int | None:
    """Spieler-Slots des Servers ueber ``effektive_slots`` (Basis plus Extras)."""
    return effektive_slots(db, server).gesamt


def apply_server_slots(
    db: Session,
    server: Server,
    slots: int,
    *,
    commit_env: bool = True,
) -> dict[str, int | str | bool | None]:
    """Schreibt gebuchte oder geaenderte Slots in das Blueprint-Konfigurationsziel."""
    players = get_blueprint_players(server.game_type)
    if players is None:
        raise SlotConfigurationError(
            "Dieser Blueprint unterstuetzt keine konfigurierbaren Spieler-Slots"
        )
    if not (players.min <= slots <= players.max):
        raise SlotConfigurationError(
            f"Spieler-Slots muessen zwischen {players.min} und {players.max} liegen"
        )

    # Vergleich mit dem tatsaechlich in der Konfiguration stehenden Wert, nicht
    # mit dem effektiven Gesamtwert samt noch nicht angewandter Extras.
    previous_slots = _applied_slots(db, server)
    target = players.configTarget
    slot_text = str(int(slots))

    if target.type == "ini":
        assert target.file and target.section and target.key
        server.config_wishes_json = server_config_wishes.setze(
            server.config_wishes_json,
            datei=target.file,
            eintraege=[(target.section, target.key, slot_text)],
        )
        db.flush()
    elif target.type == "regex":
        assert target.file and target.regex and target.replacement
        ersatz = target.replacement.replace("{SLOTS}", slot_text)
        server.config_wishes_json = server_config_wishes.setze_regex(
            server.config_wishes_json,
            datei=target.file,
            muster=target.regex,
            ersatz=ersatz,
        )
        db.flush()
    elif target.type == "env":
        assert target.key
        env = server_runtime_env.get_runtime_env(server.id, db=db)
        env[target.key] = slot_text
        server_runtime_env.set_runtime_env(
            server.id,
            env,
            managed_by="shop_slots",
            db=db,
            commit=commit_env,
        )

    return {
        "server_id": server.id,
        "slots": int(slots),
        "previous_slots": previous_slots,
        "target_type": target.type,
        "downgrade_warning": bool(previous_slots is not None and slots < previous_slots),
        "restart_required": server.status == "running",
    }


def sync_server_slots(
    db: Session,
    server: Server,
    *,
    base_slots: int,
    commit_env: bool = True,
) -> tuple[EffektiveSlots, dict[str, int | str | bool | None]]:
    """Schreibt Basis plus gebuchte Extra-Slots und merkt sie als angewandt.

    Die eine Stelle fuer Admin, Hoster und Fulfillment: die uebergebene Basis
    zaehlt nie die schon angewandten Extras falsch mit, aktive Slot-Add-ons
    kommen oben drauf, danach steht ``slots_applied`` je Zeile fest. Die
    Serverzeile wird wie im Abgleich gesperrt, damit parallele Aufrufe
    Konfiguration und Merker nicht gegeneinander ueberschreiben.
    """
    locked = (
        db.query(Server)
        .filter(Server.id == server.id)
        .with_for_update()
        .first()
    )
    if locked is None:
        raise SlotConfigurationError("Server nicht gefunden")
    server = locked
    stand = effektive_slots(db, server, basis_override=base_slots)
    ziel = int(stand.gesamt if stand.gesamt is not None else base_slots)
    result = apply_server_slots(db, server, ziel, commit_env=commit_env)
    mark_slot_addons_applied(db, server.id)
    return stand, result


def _reconcile_slots(
    db: Session, server: Server, *, commit: bool
) -> dict[str, object]:
    players = get_blueprint_players(server.game_type)
    if players is None:
        return {"changed": False, "reason": "unsupported"}
    stand = effektive_slots(db, server)
    if stand.gesamt is None:
        return {"changed": False, "slots": None}
    ziel = stand.gesamt
    if not (players.min <= ziel <= players.max):
        logger.warning(
            "Slot-Abgleich fuer Server %s ausserhalb der Blueprint-Grenzen (%s..%s): %s",
            server.id,
            players.min,
            players.max,
            ziel,
        )
        return {"changed": False, "pending": True, "slots": ziel}
    if stand.applied == ziel:
        mark_slot_addons_applied(db, server.id)
        if commit:
            db.commit()
        return {"changed": False, "slots": ziel}
    try:
        apply_server_slots(db, server, ziel, commit_env=False)
        mark_slot_addons_applied(db, server.id)
    except SlotConfigurationError:
        logger.warning(
            "Gebuchte Slots (%s) fuer Server %s konnten nicht gesetzt werden",
            ziel,
            server.id,
        )
        return {"changed": False, "pending": True, "slots": ziel}
    if commit:
        db.commit()
    return {"changed": True, "slots": ziel}


def reconcile_server_slots(
    db: Session, server_id: int, *, commit: bool = True
) -> dict[str, object]:
    """Zieht die Slots eines Servers auf Basis plus gebuchte Add-ons nach."""
    server = (
        db.query(Server)
        .filter(Server.id == server_id)
        .with_for_update()
        .first()
    )
    if server is None:
        return {"changed": False, "reason": "server_missing"}
    return _reconcile_slots(db, server, commit=commit)
