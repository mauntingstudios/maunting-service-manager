"""Tests für erweiterte KI-Rollen-Tools und allgemeine Batch-Bestätigung."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy.orm import Session

from models import (
    AiActionProposal,
    AiConversation,
    AiRun,
    Role,
    RoleDocsQuota,
    RolePermission,
    User,
    UserRole,
)
from routers.ai_actions import execute_actions_batch, reject_actions_batch
from schemas.ai_action import AiActionBatchRequest
from services import docs_quota_service, monitoring_quota_service
from services.ai_action_errors import AiActionValidationError
from services.ai_proposals import lifecycle as proposal_lifecycle
from services.ai_proposals import user_proposals
from services.ai_tools import user_tools
from services.panel_settings_service import PanelSettingsService


def _make_admin(db: Session, username: str) -> User:
    user = User(
        username=username,
        email=f"{username}@example.invalid",
        password_hash="x",
        is_active=True,
        is_owner=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_conv(db: Session, user: User) -> AiConversation:
    conv = AiConversation(id=str(uuid.uuid4()), user_id=user.id, title="Batch test")
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def _set_passes(db: Session, enabled: bool) -> None:
    PanelSettingsService.set("passes_enabled", "true" if enabled else "false", db=db)
    PanelSettingsService.invalidate_cache()


def test_list_roles_includes_all_limits_and_propose_role_set_supports_them(db: Session):
    _set_passes(db, False)
    admin = _make_admin(db, "ai_roles_admin")
    role = Role(name="SupportTier", description="Support", is_system=False)
    db.add(role)
    db.flush()
    docs_quota_service.upsert_role_quota(db, role.id, docs_storage_mb=250)
    monitoring_quota_service.upsert_role_quota(
        db,
        role.id,
        monitoring_min_interval_seconds=120,
        monitoring_max_servers=4,
        monitoring_max_endpoints=6,
        monitoring_custom_domain_enabled=False,
        monitoring_uptime_history_days=14,
        monitoring_discord_alerts_enabled=True,
    )
    db.commit()

    listed = user_tools._execute_list_roles(db, admin, {})
    entry = next(r for r in listed["roles"] if r["role_id"] == role.id)
    assert entry["docs_storage_mb"] == 250
    assert entry["monitoring_quota"]["monitoring_max_servers"] == 4
    assert "ai_limits" in entry
    assert "ai_project_quota" in entry
    assert "resource_quota" in entry
    assert "domain_quota" in entry
    assert "frontend_quota" in entry

    # propose_role_set mit Limits (Pass AUS) erzeugt vorher -> nachher in changes
    payload, preview = user_proposals._role_set_payload(
        db,
        admin,
        {
            "role_id": role.id,
            "docs_storage_mb": 512,
            "monitoring_quota": {"monitoring_max_servers": 10},
        },
    )
    assert any(c["field"] == "docs_storage_mb" and c["before"] == 250 and c["after"] == 512 for c in preview["changes"])
    assert any(c["field"] == "monitoring_quota.monitoring_max_servers" and c["before"] == 4 and c["after"] == 10 for c in preview["changes"])

    # Pass AN sperrt Limits-Änderung über propose_role_set
    _set_passes(db, True)
    with pytest.raises(AiActionValidationError):
        user_proposals._role_set_payload(
            db,
            admin,
            {"role_id": role.id, "docs_storage_mb": 1024},
        )
    _set_passes(db, False)


def test_batch_execute_partial_failure_and_reject_all(db: Session):
    _set_passes(db, False)
    admin = _make_admin(db, "ai_batch_admin")
    conv = _make_conv(db, admin)
    run_id = str(uuid.uuid4())
    db.add(AiRun(id=run_id, conversation_id=conv.id, user_id=admin.id, status="completed"))
    db.commit()

    p1 = proposal_lifecycle.create_proposal(
        db,
        user=admin,
        conversation=conv,
        tool_name="propose_role_set",
        arguments={
            "name": "BatchRoleOne",
            "permissions": ["docs.use"],
            "docs_storage_mb": 128,
            "reason": "Rolle 1",
            "expected_effect": "Rolle anlegen",
        },
        correlation_id=str(uuid.uuid4()),
    )
    p1.run_id = run_id
    # Zweiter Vorschlag mit künstlichem Conflict (Status != proposed -> skipped)
    p2 = proposal_lifecycle.create_proposal(
        db,
        user=admin,
        conversation=conv,
        tool_name="propose_role_set",
        arguments={
            "name": "BatchRoleTwo",
            "permissions": ["docs.use"],
            "reason": "Rolle 2",
            "expected_effect": "Rolle anlegen",
        },
        correlation_id=str(uuid.uuid4()),
    )
    p2.run_id = run_id
    p2_row = db.get(AiActionProposal, p2.id)
    assert p2_row is not None
    p2_row.status = "expired"
    db.commit()

    resp = execute_actions_batch(
        AiActionBatchRequest(proposal_ids=[p1.id, p2.id]),
        db=db,
        user=admin,
        _=None,
    )
    assert resp.succeeded_count == 1
    assert resp.failed_count == 1
    by_id = {r.id: r for r in resp.results}
    assert by_id[p1.id].status == "succeeded"
    assert by_id[p2.id].status == "skipped"

    created = db.query(Role).filter(Role.name == "BatchRoleOne").first()
    assert created is not None
    assert docs_quota_service.get_role_quota(db, created.id)["docs_storage_mb"] == 128

    # Reject all
    p3 = proposal_lifecycle.create_proposal(
        db,
        user=admin,
        conversation=conv,
        tool_name="propose_role_set",
        arguments={
            "name": "BatchRoleRejectA",
            "permissions": ["docs.use"],
            "reason": "Ablehnen A",
            "expected_effect": "Rolle anlegen",
        },
        correlation_id=str(uuid.uuid4()),
    )
    p4 = proposal_lifecycle.create_proposal(
        db,
        user=admin,
        conversation=conv,
        tool_name="propose_role_set",
        arguments={
            "name": "BatchRoleRejectB",
            "permissions": ["docs.use"],
            "reason": "Ablehnen B",
            "expected_effect": "Rolle anlegen",
        },
        correlation_id=str(uuid.uuid4()),
    )
    rej = reject_actions_batch(
        AiActionBatchRequest(proposal_ids=[p3.id, p4.id]),
        db=db,
        user=admin,
        _=None,
    )
    assert rej.rejected_count == 2
    assert rej.failed_count == 0
    assert db.query(Role).filter(Role.name == "BatchRoleRejectA").first() is None
    assert db.query(Role).filter(Role.name == "BatchRoleRejectB").first() is None
