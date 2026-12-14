"""Add-on-Umfang, KI-Zeitraum und Serverbindung im Shop.

Jedes Add-on sagt jetzt, ob es am Konto oder an einem Server haengt
(``scope``), in welchem Zeitraum ein KI-Kontingent gilt (``ai_period``) und
wie viel Tresor-Speicher es gibt (``extra_vault_mb``). Bestellungen tragen den
Server mit (``shop_order_items.server_id``).

Bestehende Add-ons werden nicht umgedeutet: ``storage`` bleibt als alte
Kategorie bestehen und bekommt keinen Umfang. Solche Zeilen stehen danach auf
der Legacy-Liste im Admin.

Der Downgrade kennt die Kategorien ``disk`` und ``vault`` nicht mehr. Zeilen
dieser Art werden darum auf ``storage`` zurueckgesetzt, also auf die alte
Sammelkategorie ohne Umfang. Ohne diesen Schritt braeche der Downgrade mit
einem IntegrityError ab, sobald ein Kunde schon ein neues Add-on gekauft hat.

Revision ID: 20261214_02
Revises: 20261214_01
Create Date: 2026-12-14
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261214_02"
down_revision: Union[str, None] = "20261214_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KATEGORIEN = (
    "category IN ('ai_quota', 'slots', 'backups', 'disk', 'vault', 'role', 'storage')"
)


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "shop_addons" in tables:
        cols = _columns(inspector, "shop_addons")
        if "scope" not in cols:
            op.add_column(
                "shop_addons", sa.Column("scope", sa.String(length=16), nullable=True)
            )
        if "ai_period" not in cols:
            op.add_column(
                "shop_addons",
                sa.Column(
                    "ai_period",
                    sa.String(length=8),
                    nullable=False,
                    server_default="month",
                ),
            )
            op.alter_column("shop_addons", "ai_period", server_default=None)
        if "extra_vault_mb" not in cols:
            op.add_column(
                "shop_addons", sa.Column("extra_vault_mb", sa.Integer(), nullable=True)
            )

        op.execute("ALTER TABLE shop_addons DROP CONSTRAINT IF EXISTS ck_shop_addons_category")
        op.create_check_constraint(
            "ck_shop_addons_category", "shop_addons", _KATEGORIEN
        )
        # Umfang aus der Kategorie ableiten. `storage` bleibt absichtlich ohne
        # Umfang: dort standen frueher Tresor und Platte gemischt.
        op.execute(
            "UPDATE shop_addons SET scope = 'server' "
            "WHERE scope IS NULL AND category IN ('slots', 'backups', 'disk')"
        )
        op.execute(
            "UPDATE shop_addons SET scope = 'account' "
            "WHERE scope IS NULL AND category IN ('ai_quota', 'vault', 'role')"
        )

    if "shop_order_items" in tables:
        cols = _columns(inspector, "shop_order_items")
        if "server_id" not in cols:
            op.add_column(
                "shop_order_items", sa.Column("server_id", sa.Integer(), nullable=True)
            )
            op.create_foreign_key(
                "fk_shop_order_items_server_id",
                "shop_order_items",
                "servers",
                ["server_id"],
                ["id"],
                ondelete="SET NULL",
            )
            op.create_index(
                "ix_shop_order_items_server_id", "shop_order_items", ["server_id"]
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "shop_order_items" in tables:
        cols = _columns(inspector, "shop_order_items")
        if "server_id" in cols:
            op.drop_index("ix_shop_order_items_server_id", table_name="shop_order_items")
            op.drop_constraint(
                "fk_shop_order_items_server_id",
                "shop_order_items",
                type_="foreignkey",
            )
            op.drop_column("shop_order_items", "server_id")

    if "shop_addons" in tables:
        # Erst zurueck auf die alte Sammelkategorie, dann der alte Constraint:
        # `disk` und `vault` sind dort unbekannt. Die Zeilen landen damit wieder
        # auf der Legacy-Liste, also im Stand vor dem Upgrade.
        op.execute(
            "UPDATE shop_addons SET category = 'storage' "
            "WHERE category IN ('disk', 'vault')"
        )
        op.execute("ALTER TABLE shop_addons DROP CONSTRAINT IF EXISTS ck_shop_addons_category")
        op.create_check_constraint(
            "ck_shop_addons_category",
            "shop_addons",
            "category IN ('ai_quota', 'slots', 'backups', 'storage', 'role')",
        )
        cols = _columns(inspector, "shop_addons")
        for column in ("extra_vault_mb", "ai_period", "scope"):
            if column in cols:
                op.drop_column("shop_addons", column)
