"""Tests für docs.edit-Berechtigung und Konto-Speicherlimit in Mounting Docs."""

from __future__ import annotations

import base64
import hashlib
import threading

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import (
    Document,
    PassPlan,
    Role,
    RoleDocsQuota,
    RolePermission,
    Team,
    TeamMember,
    User,
    UserPassSubscription,
    UserRole,
)
from services import (
    docs_access,
    docs_quota_service,
    docs_service,
    pass_service,
    team_service,
)
from services.panel_settings_service import PanelSettingsService


def _make_user(db: Session, username: str, *, is_owner: bool = False, perms: tuple[str, ...] = ()) -> tuple[User, Role | None]:
    user = User(
        username=username,
        email=f"{username}@example.invalid",
        password_hash="x",
        is_active=True,
        is_owner=is_owner,
    )
    db.add(user)
    db.flush()
    role = None
    if perms:
        role = Role(name=f"role_{username}", description="test", is_system=False)
        db.add(role)
        db.flush()
        for key in perms:
            db.add(RolePermission(role_id=role.id, permission_key=key))
        db.add(UserRole(user_id=user.id, role_id=role.id))
    db.commit()
    db.refresh(user)
    return user, role


def _set_passes(db: Session, enabled: bool) -> None:
    PanelSettingsService.set("passes_enabled", "true" if enabled else "false", db=db)
    PanelSettingsService.invalidate_cache()


def _make_team(db: Session, owner: User, name: str) -> Team:
    team = Team(name=name, owner_user_id=owner.id, personal_for_user_id=None)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner.id, role="owner"))
    db.commit()
    db.refresh(team)
    return team


def _make_doc_with_bytes(
    db: Session,
    owner: User,
    team: Team,
    *,
    state_bytes: int = 0,
    asset_bytes: int = 0,
    revision_bytes: int = 0,
) -> Document:
    doc = Document(
        team_id=team.id,
        owner_user_id=owner.id,
        title_encrypted="enc",
        default_role="editor",
        rev=1,
        schema_version=1,
        state_bytes=state_bytes,
        asset_bytes=asset_bytes,
        revision_bytes=revision_bytes,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def test_docs_access_caps_docs_use_only_user_to_viewer(db: Session):
    owner, _ = _make_user(db, "docs_owner_cap", is_owner=True)
    reader, _ = _make_user(db, "docs_reader_only", perms=("docs.use",))
    editor, _ = _make_user(db, "docs_editor_full", perms=("docs.use", "docs.edit"))

    team = _make_team(db, owner, "DocsTeamCap")
    db.add(TeamMember(team_id=team.id, user_id=reader.id, role="member"))
    db.add(TeamMember(team_id=team.id, user_id=editor.id, role="member"))
    db.commit()
    doc = _make_doc_with_bytes(db, owner, team)

    reader_acc = docs_access.resolve_access(db, reader, doc)
    assert reader_acc is not None
    assert reader_acc.role == "viewer"
    assert reader_acc.can_edit is False
    assert reader_acc.can_manage is False

    editor_acc = docs_access.resolve_access(db, editor, doc)
    assert editor_acc is not None
    assert editor_acc.role == "editor"
    assert editor_acc.can_edit is True


def test_docs_quota_pass_off_on_owner_and_multi_team_sum(db: Session):
    owner, _ = _make_user(db, "dq_owner", is_owner=True)
    user, role = _make_user(db, "dq_user", perms=("docs.use", "docs.edit"))
    assert role is not None

    team_a = _make_team(db, user, "TeamA")
    team_b = _make_team(db, user, "TeamB")
    _make_doc_with_bytes(db, user, team_a, state_bytes=300_000, asset_bytes=200_000, revision_bytes=100_000)
    _make_doc_with_bytes(db, user, team_b, state_bytes=400_000, asset_bytes=48_576, revision_bytes=0)
    # exakt 1 MiB = 1_048_576 Bytes über beide Teams
    assert docs_quota_service.owner_belegt_gesamt(db, user.id) == docs_quota_service.MIB

    # Pass AUS: Rollen-Fallback gilt
    _set_passes(db, False)
    docs_quota_service.upsert_role_quota(db, role.id, docs_storage_mb=1)
    db.commit()
    quota = docs_quota_service.resolve(db, user)
    assert quota.source == "role"
    assert quota.quota_bytes == docs_quota_service.MIB

    # Exakt am Limit: +0 ohne require_below_limit ok, +1 Byte => 507 DOCS_SPEICHER_VOLL
    docs_quota_service.ensure_space(db, user.id, 0, require_below_limit=False)
    with pytest.raises(HTTPException) as exc:
        docs_quota_service.ensure_space(db, user.id, 1)
    assert exc.value.status_code == 507
    assert exc.value.detail["code"] == "DOCS_SPEICHER_VOLL"

    # Owner bleibt immer unbegrenzt
    assert docs_quota_service.resolve(db, owner).unlimited is True
    docs_quota_service.ensure_space(db, owner.id, 10**12)

    # Pass AN: Pass-Stufe gewinnt vor Rolle (auch wenn Rolle kleiner ist)
    plan = PassPlan(
        slug="docs_test_pro",
        name="Docs Pro",
        accent_color="#10b981",
        sort_order=10,
        is_default_free=False,
        active=True,
        monthly_price_cents=999,
        currency="EUR",
        tax_rate_percent=19,
        docs_storage_mb=2,
    )
    db.add(plan)
    db.flush()
    db.add(
        UserPassSubscription(
            user_id=user.id,
            plan_id=plan.id,
            status="active",
            source="admin",
            billing_interval="month",
        )
    )
    db.commit()
    _set_passes(db, True)
    pass_quota = docs_quota_service.resolve(db, user)
    assert pass_quota.source == "pass"
    assert pass_quota.quota_bytes == 2 * docs_quota_service.MIB
    docs_quota_service.ensure_space(db, user.id, 1024)

    # /api/passes/overview enthält Verbrauch + Limit
    overview = pass_service.get_passes_overview(db, user)
    assert overview["usage"]["docs_used_bytes"] == docs_quota_service.MIB
    assert overview["usage"]["docs_quota_bytes"] == 2 * docs_quota_service.MIB


def test_docs_quota_downgrade_blocks_growth_allows_shrink(db: Session):
    user, role = _make_user(db, "dq_downgrade", perms=("docs.use", "docs.edit"))
    assert role is not None
    team = _make_team(db, user, "TeamDown")
    _make_doc_with_bytes(db, user, team, state_bytes=2 * docs_quota_service.MIB)

    _set_passes(db, False)
    docs_quota_service.upsert_role_quota(db, role.id, docs_storage_mb=1)
    db.commit()

    # Bereits über Limit (Downgrade): Anlegen neuer Dokumente / +Bytes gesperrt
    with pytest.raises(HTTPException) as exc:
        docs_service.DocsService.create_document(db, user, team_id=team.id, title="Neu")
    assert exc.value.status_code == 507
    assert exc.value.detail["code"] == "DOCS_SPEICHER_VOLL"

    # Verkleinern bleibt immer erlaubt
    docs_quota_service.ensure_space(db, user.id, -100, require_below_limit=False)


def test_docs_quota_concurrent_writes_serialized(db: Session):
    import os
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    url = db.get_bind().engine.url
    eng1 = create_engine(url)
    eng2 = create_engine(url)
    S1 = sessionmaker(bind=eng1)
    S2 = sessionmaker(bind=eng2)

    user, role = _make_user(db, "dq_conc", perms=("docs.use", "docs.edit"))
    assert role is not None
    team = _make_team(db, user, "TeamConc")
    _set_passes(db, False)
    docs_quota_service.upsert_role_quota(db, role.id, docs_storage_mb=1)
    db.commit()

    # Zwei getrennte PostgreSQL-Verbindungen fordern gleichzeitig je 700 KiB an (zusammen > 1 MiB).
    # Note: In conftest laufen Sessions oft innerhalb einer Savepoint-Transaktion;
    # hier testen wir die Advisory-Lock-Serialisierung direkt auf den committed-Zeilen.
    s_check = S1()
    try:
        assert s_check.get(Team, team.id) is not None
    except Exception:
        eng1.dispose()
        eng2.dispose()
        pytest.skip("Separate Test-DB-Verbindung sieht Savepoint-Zeile nicht")
    finally:
        s_check.close()

    results: list[str] = []
    barrier = threading.Barrier(2)

    def worker(factory) -> None:
        s = factory()
        try:
            barrier.wait()
            try:
                docs_quota_service.ensure_space(s, user.id, 700 * 1024)
                doc = Document(
                    team_id=team.id,
                    owner_user_id=user.id,
                    title_encrypted="enc",
                    default_role="editor",
                    rev=1,
                    schema_version=1,
                    state_bytes=700 * 1024,
                )
                s.add(doc)
                s.commit()
                results.append("ok")
            except HTTPException as exc:
                s.rollback()
                assert exc.status_code == 507
                results.append("blocked")
        finally:
            s.close()

    t1 = threading.Thread(target=worker, args=(S1,))
    t2 = threading.Thread(target=worker, args=(S2,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    eng1.dispose()
    eng2.dispose()

    assert sorted(results) == ["blocked", "ok"]
    db.expire_all()
    assert docs_quota_service.owner_belegt_gesamt(db, user.id) <= docs_quota_service.MIB
