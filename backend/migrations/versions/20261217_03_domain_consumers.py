"""Domain-Verbraucher: Status-Domains und Basiszone in den zentralen Kern ueberfuehren.

Uebernimmt bestehende, eindeutig einem Konto zugeordnete Status-Custom-Domains
(idempotent) nach ``user_domains``/``domain_assignments`` und fuehrt doppelte
Basiszonen-Einstellungen in ``monitoring_status_base_domain`` zusammen.
FrontendSettings-Domains bleiben wegen fehlender Eigentuemerzuordnung im
Kompatibilitaets-Adapter, bis sie durch einen berechtigten Nutzer uebernommen
werden.

Revision ID: 20261217_03
Revises: 20261217_02
Create Date: 2026-12-17
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261217_03"
down_revision: Union[str, None] = "20261217_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DOMAIN_RE = re.compile(
    r"^(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)
_LEGACY_SETTINGS = (
    "monitoring_status_base_domain",
    "shop_policy_auto_subdomain_zone",
    "frontend_preview_domain",
    "cloudflare_default_zone",
)


def _tables(inspector) -> set[str]:
    return set(inspector.get_table_names())


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def _clean(value: object) -> str:
    return str(value or "").strip().lower().rstrip(".")


def _valid_domain(value: str) -> bool:
    return bool(value and _DOMAIN_RE.match(value))


def _normalize_settings(bind) -> None:
    inspector = sa.inspect(bind)
    if "panel_settings" not in _tables(inspector):
        return
    rows = {
        row.key: row.value
        for row in bind.execute(
            sa.text("SELECT key, value FROM panel_settings WHERE key IN :keys").bindparams(
                sa.bindparam("keys", expanding=True)
            ),
            {"keys": list(_LEGACY_SETTINGS)},
        ).all()
    }
    canonical = _clean(rows.get("monitoring_status_base_domain"))
    if not canonical:
        for key in (
            "shop_policy_auto_subdomain_zone",
            "frontend_preview_domain",
            "cloudflare_default_zone",
        ):
            candidate = _clean(rows.get(key))
            if _valid_domain(candidate):
                canonical = candidate
                break
    if canonical:
        bind.execute(
            sa.text(
                "INSERT INTO panel_settings (key, value, updated_at) "
                "VALUES ('monitoring_status_base_domain', :value, :now) "
                "ON CONFLICT (key) DO UPDATE SET value = :value, updated_at = :now"
            ),
            {"value": canonical, "now": datetime.now(timezone.utc)},
        )
    for key in ("shop_policy_auto_subdomain_zone", "frontend_preview_domain"):
        bind.execute(
            sa.text("DELETE FROM panel_settings WHERE key = :key"), {"key": key}
        )


def upgrade() -> None:
    bind = op.get_bind()
    _normalize_settings(bind)
    inspector = sa.inspect(bind)
    tables = _tables(inspector)
    if not {
        "user_domains",
        "domain_assignments",
        "monitoring_status_pages",
        "users",
    }.issubset(tables):
        return
    page_columns = _columns(inspector, "monitoring_status_pages")
    if not {"custom_domain", "custom_domain_verified"}.issubset(page_columns):
        return
    owner_id = bind.execute(
        sa.text(
            "SELECT id FROM users WHERE is_owner IS TRUE ORDER BY id ASC LIMIT 1"
        )
    ).scalar()
    now = datetime.now(timezone.utc)
    pages = bind.execute(
        sa.text(
            "SELECT id, scope, owner_user_id, custom_domain, custom_domain_verified, "
            "custom_domain_verification_token FROM monitoring_status_pages "
            "WHERE custom_domain IS NOT NULL"
        )
    ).mappings().all()
    for page in pages:
        domain = _clean(page["custom_domain"])
        if not _valid_domain(domain):
            continue
        owner_user_id = page["owner_user_id"]
        if owner_user_id is None:
            if page["scope"] != "operator":
                continue
            owner_user_id = owner_id
        if owner_user_id is None:
            continue
        # Kollisionen nicht ueberschreiben: Altspalte bleibt als Fallback intakt.
        conflict = bind.execute(
            sa.text(
                "SELECT id, owner_user_id FROM user_domains WHERE domain = :domain"
            ),
            {"domain": domain},
        ).mappings().first()
        if conflict is not None and int(conflict["owner_user_id"]) != int(owner_user_id):
            continue
        verified = bool(page["custom_domain_verified"])
        token = (page["custom_domain_verification_token"] or "").strip() or secrets.token_urlsafe(18)
        if conflict is None:
            domain_id = bind.execute(
                sa.text(
                    "INSERT INTO user_domains "
                    "(owner_user_id, domain, verify_token, verified, verified_at, "
                    " created_at, updated_at) "
                    "VALUES (:owner, :domain, :token, :verified, :verified_at, :now, :now) "
                    "RETURNING id"
                ),
                {
                    "owner": owner_user_id,
                    "domain": domain,
                    "token": token,
                    "verified": verified,
                    "verified_at": now if verified else None,
                    "now": now,
                },
            ).scalar_one()
        else:
            domain_id = int(conflict["id"])
        target_id = str(page["id"])
        existing_assignment = bind.execute(
            sa.text(
                "SELECT id, hostname FROM domain_assignments "
                "WHERE target_type = 'status_page' AND target_id = :target_id "
                "AND purpose = 'monitoring_status'"
            ),
            {"target_id": target_id},
        ).mappings().first()
        if existing_assignment is not None:
            continue
        hostname_taken = bind.execute(
            sa.text("SELECT id FROM domain_assignments WHERE hostname = :hostname"),
            {"hostname": domain},
        ).first()
        if hostname_taken is not None:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO domain_assignments "
                "(domain_id, purpose, hostname, target_type, target_id, state, "
                " created_at, updated_at) "
                "VALUES (:domain_id, 'monitoring_status', :hostname, 'status_page', "
                " :target_id, :state, :now, :now)"
            ),
            {
                "domain_id": domain_id,
                "hostname": domain,
                "target_id": target_id,
                "state": "active" if verified else "pending_dns",
                "now": now,
            },
        )


def downgrade() -> None:
    # Datenmigration bleibt reversibel im Sinne der Idempotenz: zentrale
    # Eintraege werden nicht geloescht, damit ein erneutes Upgrade keine
    # Nutzer-Domains vernichtet oder doppelt anlegt.
    return
