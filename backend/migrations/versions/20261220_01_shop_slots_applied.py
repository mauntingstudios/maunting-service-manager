"""Merkt sich, wie viele Extra-Slots ein Add-on schon auf den Server gelegt hat.

Ohne diesen Wert laesst sich bei Servern ohne aktiven Server-Vertrag nicht
zwischen Basis-Slots und bereits geschriebenen Add-on-Slots unterscheiden.
Analog zu ``disk_applied_gb`` (Migration 20261214_03).

Revision ID: 20261220_01
Revises: 20261219_02
Create Date: 2026-12-20
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261220_01"
down_revision: Union[str, None] = "20261219_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def _backfill_slots_applied(tables: set[str]) -> None:
    """Setzt fuer Bestandszeilen den bereits angewandten Extra-Slot-Stand.

    Frueher schrieb der Admin-Aufruf Basis plus Extras in die Serverkonfiguration,
    ohne den Extra-Anteil zu merken. Ohne diesen Backfill wuerden aktive
    Slot-Add-ons nach der Umstellung ein zweites Mal oben drauf gezaehlt.
    Nur NULL-Zeilen werden angefasst, damit ein erneuter Lauf idempotent ist.
    """
    if "shop_addons" in tables:
        op.execute(
            sa.text(
                "UPDATE shop_entitlements AS ent "
                "SET slots_applied = GREATEST(COALESCE(addon.extra_slots, 0), 0) "
                "FROM shop_addons AS addon "
                "WHERE addon.id = ent.addon_id "
                "AND ent.slots_applied IS NULL "
                "AND ent.kind = 'addon' "
                "AND ent.status = 'active' "
                "AND ent.paused_at IS NULL "
                "AND ent.server_id IS NOT NULL "
                "AND addon.category = 'slots' "
                "AND addon.extra_slots IS NOT NULL "
                "AND NOT EXISTS ("
                "SELECT 1 FROM shop_entitlements AS srv "
                "WHERE srv.kind = 'server' "
                "AND srv.server_id = ent.server_id "
                "AND srv.paused_at IS NOT NULL"
                ")"
            )
        )
    op.execute(
        "UPDATE shop_entitlements SET slots_applied = 0 "
        "WHERE slots_applied IS NULL"
    )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "shop_entitlements" not in tables:
        return
    if "slots_applied" not in _columns(inspector, "shop_entitlements"):
        op.add_column(
            "shop_entitlements",
            sa.Column("slots_applied", sa.Integer(), nullable=True),
        )
    _backfill_slots_applied(tables)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "shop_entitlements" not in set(inspector.get_table_names()):
        return
    if "slots_applied" not in _columns(inspector, "shop_entitlements"):
        return
    op.drop_column("shop_entitlements", "slots_applied")
