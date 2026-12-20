"""Zieht den bereits angewandten Extra-Slot-Anteil im Bestand nach.

Revision 20261220_01 hat die Spalte ``slots_applied`` nur angelegt und war
schon ausgeliefert; bestehende Zeilen stehen dort auf NULL. Diese Revision
laeuft deshalb als eigene Revision nach und befuellt nur NULL-Zeilen.

Der tatsaechlich angewandte Anteil wird aus der Serverkonfiguration bestimmt:
- Mit aktivem Server-Vertrag ist die Basis bekannt (``slots``); angewandt sind
  hoechstens ``angezeigt - Basis``, begrenzt auf die aktiven Extras.
- Ohne Vertrag ist die Basis nicht gespeichert. Nur ein passender Audit-Eintrag
  des frueheren Admin-Aufrufs (``base_slots`` + ``slots``) belegt, dass die
  Extras schon in der Konfiguration standen. Sonst gelten sie als noch nicht
  angewandt (0), damit die Basis nicht verkleinert wird; der naechste Abgleich
  schreibt Basis plus Extras.

Revision ID: 20261220_02
Revises: 20261220_01
Create Date: 2026-12-20
"""

from __future__ import annotations

import json
import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261220_02"
down_revision: Union[str, None] = "20261220_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def _wishes(raw: str | None) -> list[dict]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [entry for entry in data[:64] if isinstance(entry, dict)]


def _extract_regex(template: str, actual: str) -> int | None:
    parts = template.split("{SLOTS}", 1)
    if len(parts) != 2:
        return None
    match = re.fullmatch(f"^{re.escape(parts[0])}(\\d+){re.escape(parts[1])}$", actual)
    return int(match.group(1)) if match else None


def _applied_slots(bind, server_id: int, game_type: str, wishes_raw: str | None) -> int | None:
    from blueprints.registry import get_registry

    entry = get_registry().get(game_type)
    players = getattr(entry.blueprint, "players", None) if entry is not None else None
    if players is None:
        return None
    target = players.configTarget
    wishes = _wishes(wishes_raw)
    if target.type == "ini" and target.file and target.section and target.key:
        for wish in wishes:
            if (
                str(wish.get("art", "ini")) == "ini"
                and str(wish.get("datei", "")).casefold() == target.file.casefold()
                and str(wish.get("sektion", "")).casefold() == target.section.casefold()
                and str(wish.get("schluessel", "")).casefold() == target.key.casefold()
                and str(wish.get("wert", "")).isdigit()
            ):
                return int(wish["wert"])
    elif target.type == "regex" and target.file and target.regex and target.replacement:
        for wish in wishes:
            if (
                str(wish.get("art", "")) == "regex"
                and str(wish.get("datei", "")).casefold() == target.file.casefold()
                and wish.get("finde") == target.regex
            ):
                parsed = _extract_regex(target.replacement, str(wish.get("setze", "")))
                if parsed is not None:
                    return parsed
    elif target.type == "env" and target.key:
        row = bind.execute(
            sa.text("SELECT env_encrypted FROM server_runtime_env WHERE server_id = :sid"),
            {"sid": server_id},
        ).first()
        if row is not None and row[0]:
            try:
                from services.auth_service import AuthService

                decrypted = AuthService.decrypt_secret(
                    row[0], f"msm:server:runtime-env:{server_id}"
                )
                env = json.loads(decrypted)
                value = env.get(target.key) if isinstance(env, dict) else None
                if isinstance(value, str) and value.isdigit():
                    return int(value)
            except Exception:
                return None
    return None


def _audit_applied_extra(bind, server_id: int, applied: int | None, extra: int) -> int:
    if applied is None:
        return 0
    row = bind.execute(
        sa.text(
            "SELECT details FROM audit_logs "
            "WHERE action = 'shop.server.slots_updated' "
            "AND target_type = 'server' AND target_id = :tid "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        ),
        {"tid": str(server_id)},
    ).first()
    if row is None or not row[0]:
        return 0
    try:
        details = json.loads(row[0])
    except (TypeError, ValueError):
        return 0
    if not isinstance(details, dict):
        return 0
    try:
        audit_slots = int(details.get("slots"))
        audit_base = int(details.get("base_slots"))
    except (TypeError, ValueError):
        return 0
    if audit_slots != applied:
        return 0
    return min(extra, max(0, applied - audit_base))


def _backfill(bind) -> None:
    rows = bind.execute(
        sa.text(
            "SELECT s.id AS server_id, s.game_type, s.config_wishes_json, "
            " e.id AS ent_id, e.status, e.paused_at, e.slots_applied, "
            " a.extra_slots "
            "FROM shop_entitlements e "
            "JOIN shop_addons a ON a.id = e.addon_id "
            "JOIN servers s ON s.id = e.server_id "
            "WHERE e.kind = 'addon' AND e.server_id IS NOT NULL "
            "AND a.category = 'slots' AND a.extra_slots IS NOT NULL "
            "ORDER BY s.id, e.id"
        )
    ).mappings().all()

    by_server: dict[int, list] = {}
    for row in rows:
        by_server.setdefault(int(row["server_id"]), []).append(row)

    for server_id, server_rows in by_server.items():
        if not any(row["slots_applied"] is None for row in server_rows):
            continue
        first = server_rows[0]
        paused = bind.execute(
            sa.text(
                "SELECT 1 FROM shop_entitlements "
                "WHERE kind = 'server' AND server_id = :sid "
                "AND paused_at IS NOT NULL LIMIT 1"
            ),
            {"sid": server_id},
        ).first() is not None
        active_rows = [
            row
            for row in server_rows
            if row["status"] == "active"
            and row["paused_at"] is None
            and not paused
        ]
        extra = sum(max(0, int(row["extra_slots"] or 0)) for row in active_rows)
        existing = sum(
            max(0, int(row["slots_applied"] or 0))
            for row in server_rows
            if row["slots_applied"] is not None
        )
        applied = _applied_slots(
            bind, server_id, str(first["game_type"]), first["config_wishes_json"]
        )
        base_row = bind.execute(
            sa.text(
                "SELECT slots FROM shop_entitlements "
                "WHERE server_id = :sid AND kind = 'server' AND status = 'active' "
                "AND slots IS NOT NULL ORDER BY id DESC LIMIT 1"
            ),
            {"sid": server_id},
        ).first()
        if applied is None:
            target_total = 0
        elif base_row is not None:
            target_total = min(extra, max(0, applied - int(base_row[0])))
        else:
            target_total = _audit_applied_extra(bind, server_id, applied, extra)

        remaining = max(0, target_total - existing)
        active_ids = {int(row["ent_id"]) for row in active_rows}
        for row in server_rows:
            if row["slots_applied"] is not None:
                continue
            ent_id = int(row["ent_id"])
            if ent_id in active_ids:
                portion = min(remaining, max(0, int(row["extra_slots"] or 0)))
                remaining -= portion
            else:
                portion = 0
            bind.execute(
                sa.text("UPDATE shop_entitlements SET slots_applied = :v WHERE id = :id"),
                {"v": portion, "id": ent_id},
            )

    bind.execute(
        sa.text("UPDATE shop_entitlements SET slots_applied = 0 WHERE slots_applied IS NULL")
    )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "shop_entitlements" not in tables or "shop_addons" not in tables:
        return
    if "slots_applied" not in _columns(inspector, "shop_entitlements"):
        return
    _backfill(bind)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "shop_entitlements" not in tables:
        return
    if "slots_applied" not in _columns(inspector, "shop_entitlements"):
        return
    op.execute("UPDATE shop_entitlements SET slots_applied = NULL")
