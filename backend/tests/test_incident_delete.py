"""Tests fuer das Loeschen von Statusseiten- und Guardian-Vorfaellen (REST + KI)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    AiActionProposal,
    AiAutonomyGrant,
    AiConversation,
    AiGuardianNotice,
    AiGuardianRepair,
    AuditLog,
    ChangeEvent,
    GuardianIncidentDelivery,
    Incident,
    MonitoringAlertChannel,
    MonitoringAlertDelivery,
    MonitoringStatusIncident,
    MonitoringStatusIncidentUpdate,
    Role,
    RolePermission,
    Server,
    ServerPermission,
    User,
)
from services import (
    ai_action_service,
    ai_autonomy_service,
    ai_guardian_settings,
    ai_proposal_service,
    ai_tool_registry,
    monitoring_status_incident_service,
    panel_settings_service,
    status_page_service,
)
from services.ai_action_errors import AiActionStateError, AiActionValidationError
from services.ai_proposal_service import GuardianKontext
from services.role_service import set_user_roles


def _enable_switches(db: Session, *, operator: bool = True, customer: bool = True) -> None:
    panel_settings_service.PanelSettingsService.set(
        "monitoring_operator_enabled", "true" if operator else "false", db=db
    )
    panel_settings_service.PanelSettingsService.set(
        "monitoring_customer_enabled", "true" if customer else "false", db=db
    )
    panel_settings_service.PanelSettingsService.invalidate_cache()


def _grant_role(db: Session, user: User, keys: list[str], name_prefix: str = "inc-del") -> Role:
    role = Role(name=f"{name_prefix}-{uuid4().hex[:8]}", description=None, is_system=False)
    db.add(role)
    db.flush()
    for key in keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.commit()
    set_user_roles(db, user, [role.id])
    db.refresh(user)
    return role


def _make_user(db: Session, prefix: str = "user") -> User:
    user = User(
        username=f"{prefix}_{uuid4().hex[:8]}",
        email=f"{prefix}_{uuid4().hex[:8]}@example.test",
        password_hash="not-a-real-hash",
        is_active=True,
        is_owner=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_server(db: Session, name: str = "SRV-A") -> Server:
    srv = Server(
        name=name,
        game_type="dayz",
        install_dir=f"/tmp/{uuid4().hex[:8]}",
        container_name=f"msm-{uuid4().hex[:8]}",
        status="running",
    )
    db.add(srv)
    db.commit()
    db.refresh(srv)
    return srv


def _make_conversation(db: Session, user: User, server_id: int | None = None) -> AiConversation:
    conv = AiConversation(
        id=str(uuid4()),
        user_id=user.id,
        server_id=server_id,
        title="Vorfall-Test",
    )
    db.add(conv)
    db.commit()
    return conv


def _csrf_headers(user_cookies: dict, user_csrf_token: str | None) -> tuple[dict, dict[str, str]]:
    return user_cookies, {"X-CSRF-Token": user_csrf_token or ""}


def _make_status_incident_with_children(
    db: Session,
    *,
    scope: str,
    owner: User | None = None,
    title: str = "API-Stoerung",
) -> tuple[MonitoringStatusIncident, MonitoringAlertDelivery]:
    if scope == "operator":
        page = status_page_service.ensure_operator_page(db)
        owner_id = None
    else:
        assert owner is not None
        page = status_page_service.ensure_customer_page(db, owner)
        owner_id = owner.id

    inc = monitoring_status_incident_service.create_manual_incident(
        db,
        scope=scope,
        title=title,
        summary="Erste Meldung",
        impact="major",
        status="investigating",
        owner_user_id=owner_id,
        status_page_id=page.id,
        created_by_user_id=owner.id if owner else None,
    )
    monitoring_status_incident_service.add_incident_update(
        db, inc, status="identified", message="Ursache gefunden"
    )
    ch = MonitoringAlertChannel(
        scope=scope,
        owner_user_id=owner_id,
        channel_type="email",
        label="Alert",
        email_address="ops@example.test",
        enabled=True,
    )
    db.add(ch)
    db.flush()
    delivery = MonitoringAlertDelivery(
        channel_id=ch.id,
        channel_type="email",
        scope=scope,
        owner_user_id=owner_id,
        event_type="outage",
        status="sent",
        status_incident_id=inc.id,
    )
    db.add(delivery)
    db.commit()
    db.refresh(inc)
    db.refresh(delivery)
    return inc, delivery


def _make_guardian_incident_with_children(
    db: Session, server: Server, user: User, *, status: str = "open"
) -> tuple[Incident, MonitoringStatusIncident]:
    inc = Incident(
        uuid=str(uuid4()),
        server_id=server.id,
        title="Autopilot: process_not_running",
        description="GameThread abgestuerzt",
        type="process_not_running",
        status=status,
        fingerprint=f"fp-{uuid4().hex[:8]}",
        created_at=datetime.now(timezone.utc),
        attempts=json.dumps([{"attempt": 1, "action": "restart", "result": "failed"}]),
        occurrences=2,
    )
    db.add(inc)
    db.flush()
    db.add(
        GuardianIncidentDelivery(
            incident_uuid=inc.uuid,
            incident_id=inc.id,
            server_id=server.id,
        )
    )
    db.add(
        AiGuardianNotice(
            incident_id=inc.id,
            user_id=user.id,
            mode="briefed",
        )
    )
    db.add(
        AiGuardianRepair(
            id=str(uuid4()),
            incident_id=inc.id,
            server_id=server.id,
            user_id=user.id,
            phase="diagnose",
            deadline_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
    )
    page = status_page_service.ensure_operator_page(db)
    status_inc = MonitoringStatusIncident(
        scope="operator",
        status_page_id=page.id,
        server_id=server.id,
        title="Verknuepfter Statusvorfall",
        impact="major",
        status="investigating",
        is_automatic=True,
        source_incident_id=inc.id,
    )
    db.add(status_inc)
    db.commit()
    db.refresh(inc)
    db.refresh(status_inc)
    return inc, status_inc


# ── REST: Monitoring Status Incidents ───────────────────────────────────────


def test_rest_delete_operator_status_incident_cascades_and_audits(
    client: TestClient, db: Session, regular_user: User, user_cookies: dict, user_csrf_token: str | None
) -> None:
    _enable_switches(db, operator=True, customer=True)
    _grant_role(db, regular_user, ["monitoring.operator.manage"])
    inc, delivery = _make_status_incident_with_children(db, scope="operator")
    inc_id = inc.id
    cookies, headers = _csrf_headers(user_cookies, user_csrf_token)

    resp = client.delete(f"/api/monitoring/incidents/{inc_id}", cookies=cookies, headers=headers)
    assert resp.status_code == 204

    db.expire_all()
    assert db.query(MonitoringStatusIncident).filter_by(id=inc_id).first() is None
    assert (
        db.query(MonitoringStatusIncidentUpdate)
        .filter(MonitoringStatusIncidentUpdate.incident_id == inc_id)
        .count()
        == 0
    )
    db.refresh(delivery)
    assert delivery.status_incident_id is None

    audit = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "monitoring.incident.delete",
            AuditLog.target_type == "monitoring_status_incident",
            AuditLog.target_id == str(inc_id),
        )
        .first()
    )
    assert audit is not None
    assert audit.user_id == regular_user.id


def test_rest_delete_status_incident_enforces_permissions_and_ownership(
    client: TestClient, db: Session, regular_user: User, user_cookies: dict, user_csrf_token: str | None
) -> None:
    _enable_switches(db, operator=True, customer=True)
    other_user = _make_user(db, "other")
    _grant_role(db, other_user, ["monitoring.status_page.manage"])
    op_inc, _ = _make_status_incident_with_children(db, scope="operator", title="Op-Fall")
    other_cust_inc, _ = _make_status_incident_with_children(
        db, scope="customer", owner=other_user, title="Fremder-Fall"
    )
    own_cust_inc, _ = _make_status_incident_with_children(
        db, scope="customer", owner=regular_user, title="Eigener-Fall"
    )
    op_id = op_inc.id
    other_id = other_cust_inc.id
    own_id = own_cust_inc.id

    # Ohne Recht: 403 auf beiden
    _grant_role(db, regular_user, [])
    cookies, headers = _csrf_headers(user_cookies, user_csrf_token)
    assert client.delete(f"/api/monitoring/incidents/{op_id}", cookies=cookies, headers=headers).status_code == 403
    assert client.delete(f"/api/monitoring/incidents/{own_id}", cookies=cookies, headers=headers).status_code == 403

    # Mit Kundenrecht: eigener loeschbar, fremder Kunde 404, Betreiber 403
    _grant_role(db, regular_user, ["monitoring.status_page.manage"])
    assert client.delete(f"/api/monitoring/incidents/{op_id}", cookies=cookies, headers=headers).status_code == 403
    assert client.delete(f"/api/monitoring/incidents/{other_id}", cookies=cookies, headers=headers).status_code == 404
    assert client.delete(f"/api/monitoring/incidents/{own_id}", cookies=cookies, headers=headers).status_code == 204

    # Modulschalter aus -> 404
    _enable_switches(db, operator=False, customer=False)
    _grant_role(db, regular_user, ["monitoring.operator.manage", "monitoring.status_page.manage"])
    assert client.delete(f"/api/monitoring/incidents/{op_id}", cookies=cookies, headers=headers).status_code == 404
    assert db.query(MonitoringStatusIncident).filter_by(id=op_id).first() is not None
    assert db.query(MonitoringStatusIncident).filter_by(id=other_id).first() is not None
    assert db.query(MonitoringStatusIncident).filter_by(id=own_id).first() is None


# ── REST: Guardian Incidents ────────────────────────────────────────────────


def test_rest_delete_guardian_incident_cascades_audits_and_guards_permissions(
    client: TestClient, db: Session, regular_user: User, user_cookies: dict, user_csrf_token: str | None
) -> None:
    srv_a = _make_server(db, "Server-A")
    srv_b = _make_server(db, "Server-B")
    inc_a, linked_status = _make_guardian_incident_with_children(db, srv_a, regular_user)
    inc_b, _ = _make_guardian_incident_with_children(db, srv_b, regular_user)
    srv_a_id, srv_b_id = srv_a.id, srv_b.id
    inc_a_id, inc_b_id = inc_a.id, inc_b.id

    # Nur server.view -> 403
    db.add(ServerPermission(user_id=regular_user.id, server_id=srv_a_id, permission_key="server.view"))
    db.add(ServerPermission(user_id=regular_user.id, server_id=srv_b_id, permission_key="server.start"))
    db.commit()
    cookies, headers = _csrf_headers(user_cookies, user_csrf_token)

    assert client.delete(f"/api/servers/{srv_a_id}/incidents/{inc_a_id}", cookies=cookies, headers=headers).status_code == 403
    # Cross-Server IDOR: server_b hat server.start, aber inc_a gehoert zu server_a -> 404
    assert client.delete(f"/api/servers/{srv_b_id}/incidents/{inc_a_id}", cookies=cookies, headers=headers).status_code == 404
    assert db.query(Incident).filter_by(id=inc_a_id).first() is not None

    # Mit server.start auf srv_a -> 204 + Cascade + Audit + ChangeEvent
    db.add(ServerPermission(user_id=regular_user.id, server_id=srv_a_id, permission_key="server.start"))
    db.commit()
    resp = client.delete(f"/api/servers/{srv_a_id}/incidents/{inc_a_id}", cookies=cookies, headers=headers)
    assert resp.status_code == 204

    db.expire_all()
    assert db.query(Incident).filter_by(id=inc_a_id).first() is None
    assert db.query(Incident).filter_by(id=inc_b_id).first() is not None
    assert db.query(GuardianIncidentDelivery).filter_by(incident_id=inc_a_id).count() == 0
    assert db.query(AiGuardianNotice).filter_by(incident_id=inc_a_id).count() == 0
    assert db.query(AiGuardianRepair).filter_by(incident_id=inc_a_id).count() == 0
    db.refresh(linked_status)
    assert linked_status.source_incident_id is None

    audit = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "guardian.incident.delete",
            AuditLog.target_type == "incident",
            AuditLog.target_id == str(inc_a_id),
        )
        .first()
    )
    assert audit is not None
    assert audit.user_id == regular_user.id
    event = (
        db.query(ChangeEvent)
        .filter(ChangeEvent.server_id == srv_a_id, ChangeEvent.event_type == "recovery")
        .first()
    )
    assert event is not None


# ── KI: Statusseiten-Vorfall loeschen (`propose_monitoring_incident`) ───────


def test_ai_monitoring_incident_delete_requires_both_perms_and_always_confirms_even_autonomous(
    db: Session, regular_user: User
) -> None:
    _enable_switches(db, operator=True, customer=True)
    conv = _make_conversation(db, regular_user)
    op_inc, delivery = _make_status_incident_with_children(db, scope="operator", title="Op-AI-Fall")
    other = _make_user(db, "cust2")
    _grant_role(db, other, ["monitoring.status_page.manage"])
    other_inc, _ = _make_status_incident_with_children(
        db, scope="customer", owner=other, title="Fremder-AI-Fall"
    )

    # Nur Fachrecht ohne ai.monitoring.manage -> abgelehnt
    _grant_role(db, regular_user, ["monitoring.operator.manage"])
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_monitoring_incident",
            arguments={
                "action": "delete",
                "scope": "operator",
                "incident_id": op_inc.id,
                "reason": "Test",
                "expected_effect": "Weg",
            },
            correlation_id=str(uuid4()),
        )

    # Nur ai.monitoring.manage ohne Fachrecht -> abgelehnt
    _grant_role(db, regular_user, ["ai.monitoring.manage"])
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_monitoring_incident",
            arguments={
                "action": "delete",
                "scope": "operator",
                "incident_id": op_inc.id,
                "reason": "Test",
                "expected_effect": "Weg",
            },
            correlation_id=str(uuid4()),
        )

    # Mit beiden Rechten + Autonomie-Grant: bleibt trotzdem bestaetigungspflichtig
    _grant_role(
        db,
        regular_user,
        [
            "ai.chat.use",
            "ai.monitoring.manage",
            "ai.autonomous.use",
            "monitoring.operator.manage",
            "monitoring.status_page.manage",
        ],
    )
    db.add(
        AiAutonomyGrant(
            user_id=regular_user.id,
            server_id=None,
            enabled=True,
            max_actions_per_hour=20,
        )
    )
    db.commit()

    # Fremder Kundenvorfall bleibt verboten
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_monitoring_incident",
            arguments={
                "action": "delete",
                "scope": "customer",
                "incident_id": other_inc.id,
                "reason": "Fremd",
                "expected_effect": "Verboten",
            },
            correlation_id=str(uuid4()),
        )

    assert "propose_monitoring_incident" in ai_tool_registry.ALWAYS_CONFIRM_TOOLS
    assert ai_autonomy_service.autonomy_allows(
        db, user=regular_user, server_id=None, tool_name="propose_monitoring_incident"
    ) is False

    proposal = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_monitoring_incident",
        arguments={
            "action": "delete",
            "scope": "operator",
            "incident_id": op_inc.id,
            "reason": "Doppelter Testeintrag",
            "expected_effect": "Vorfall und Timeline entfernt",
        },
        correlation_id=str(uuid4()),
    )
    db.commit()
    preview = json.loads(proposal.preview_json)
    assert proposal.autonomous is False
    assert preview["action"] == "delete"
    assert preview["destructive"] is True
    assert ai_tool_registry.verlangt_klick("propose_monitoring_incident", preview) is True

    _, token = ai_proposal_service.confirm_proposal(db, proposal_id=proposal.id, user=regular_user)
    executed, res = ai_proposal_service.execute_proposal(
        db, proposal_id=proposal.id, user=regular_user, confirmation_token=token
    )
    assert executed.status == "succeeded"
    assert res["deleted"] is True

    db.expire_all()
    assert db.get(MonitoringStatusIncident, op_inc.id) is None
    assert (
        db.query(MonitoringStatusIncidentUpdate)
        .filter(MonitoringStatusIncidentUpdate.incident_id == op_inc.id)
        .count()
        == 0
    )
    db.refresh(delivery)
    assert delivery.status_incident_id is None
    audit = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "monitoring.incident.delete",
            AuditLog.origin == "ai",
            AuditLog.target_id == str(op_inc.id),
        )
        .first()
    )
    assert audit is not None


# ── KI: Guardian-Vorfall loeschen (`propose_guardian_incident_delete`) ──────


def test_ai_guardian_incident_delete_gates_autonomy_cascade_and_revocation(
    db: Session, regular_user: User
) -> None:
    ai_guardian_settings.set_guardian_ai_enabled(True, db=db)
    try:
        srv_a = _make_server(db, "Guardian-A")
        srv_b = _make_server(db, "Guardian-B")
        inc_a, linked_status = _make_guardian_incident_with_children(db, srv_a, regular_user)
        inc_b, _ = _make_guardian_incident_with_children(db, srv_b, regular_user)
        conv = _make_conversation(db, regular_user, server_id=srv_a.id)

        assert "propose_guardian_incident_delete" in ai_tool_registry.ALWAYS_CONFIRM_TOOLS
        assert "propose_guardian_incident_delete" in ai_tool_registry.GUARDIAN_TOOLS
        assert "propose_guardian_incident_delete" not in ai_tool_registry.GUARDIAN_HEILUNG_TOOLS

        # 1. Nur server.start ohne ai.monitoring.manage -> nicht angeboten und abgelehnt
        db.add(ServerPermission(user_id=regular_user.id, server_id=srv_a.id, permission_key="server.view"))
        db.add(ServerPermission(user_id=regular_user.id, server_id=srv_a.id, permission_key="server.start"))
        db.commit()
        _grant_role(db, regular_user, ["ai.chat.use"])
        assert "propose_guardian_incident_delete" not in ai_action_service.angebotene_werkzeuge(db, regular_user)
        with pytest.raises(AiActionValidationError):
            ai_proposal_service.create_proposal(
                db,
                user=regular_user,
                conversation=conv,
                tool_name="propose_guardian_incident_delete",
                arguments={
                    "server_id": srv_a.id,
                    "incident_id": inc_a.id,
                    "reason": "Aufraeumen",
                    "expected_effect": "Vorfall entfernt",
                },
                correlation_id=str(uuid4()),
            )

        # 2. Nur ai.monitoring.manage ohne server.start (auf srv_b) -> abgelehnt
        _grant_role(db, regular_user, ["ai.chat.use", "ai.monitoring.manage", "ai.autonomous.use"])
        db.add(ServerPermission(user_id=regular_user.id, server_id=srv_b.id, permission_key="server.view"))
        db.commit()
        with pytest.raises(AiActionValidationError):
            ai_proposal_service.create_proposal(
                db,
                user=regular_user,
                conversation=conv,
                tool_name="propose_guardian_incident_delete",
                arguments={
                    "server_id": srv_b.id,
                    "incident_id": inc_b.id,
                    "reason": "Fremd",
                    "expected_effect": "Verboten",
                },
                correlation_id=str(uuid4()),
            )

        # 3. Cross-Server IDOR (srv_a hat server.start, aber inc_b gehoert zu srv_b) -> abgelehnt
        with pytest.raises(AiActionValidationError):
            ai_proposal_service.create_proposal(
                db,
                user=regular_user,
                conversation=conv,
                tool_name="propose_guardian_incident_delete",
                arguments={
                    "server_id": srv_a.id,
                    "incident_id": inc_b.id,
                    "reason": "IDOR",
                    "expected_effect": "Verboten",
                },
                correlation_id=str(uuid4()),
            )

        # 4. Guardian-KI-Schalter aus -> nicht angeboten und abgelehnt
        ai_guardian_settings.set_guardian_ai_enabled(False, db=db)
        assert "propose_guardian_incident_delete" not in ai_action_service.angebotene_werkzeuge(db, regular_user)
        with pytest.raises(AiActionValidationError, match="Guardian-KI-Integration ist deaktiviert"):
            ai_proposal_service.create_proposal(
                db,
                user=regular_user,
                conversation=conv,
                tool_name="propose_guardian_incident_delete",
                arguments={
                    "server_id": srv_a.id,
                    "incident_id": inc_a.id,
                    "reason": "Schalter aus",
                    "expected_effect": "Verboten",
                },
                correlation_id=str(uuid4()),
            )

        # 5. Wieder an -> angeboten; im Heilungslauf verboten; Autonomie greift NICHT
        ai_guardian_settings.set_guardian_ai_enabled(True, db=db)
        assert "propose_guardian_incident_delete" in ai_action_service.angebotene_werkzeuge(db, regular_user)

        with pytest.raises(AiActionValidationError, match="nicht zur Verfuegung"):
            ai_proposal_service.create_proposal(
                db,
                user=regular_user,
                conversation=conv,
                tool_name="propose_guardian_incident_delete",
                arguments={
                    "server_id": srv_a.id,
                    "incident_id": inc_a.id,
                    "reason": "Heilung",
                    "expected_effect": "Verboten",
                },
                correlation_id=str(uuid4()),
                guardian=GuardianKontext(
                    server_id=srv_a.id,
                    incident_id=inc_a.id,
                    incident_created_at=inc_a.created_at,
                ),
            )

        db.add(
            AiAutonomyGrant(
                user_id=regular_user.id,
                server_id=srv_a.id,
                enabled=True,
                max_actions_per_hour=20,
            )
        )
        db.commit()
        assert ai_autonomy_service.autonomy_allows(
            db, user=regular_user, server_id=srv_a.id, tool_name="propose_guardian_incident_delete"
        ) is False

        proposal = ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_guardian_incident_delete",
            arguments={
                "server_id": srv_a.id,
                "incident_id": inc_a.id,
                "reason": "Fehlalarm bereinigen",
                "expected_effect": "Guardian-Vorfall wird entfernt",
            },
            correlation_id=str(uuid4()),
        )
        db.commit()
        preview = json.loads(proposal.preview_json)
        assert proposal.autonomous is False
        assert preview["destructive"] is True
        assert preview["incident_id"] == inc_a.id
        assert ai_tool_registry.verlangt_klick("propose_guardian_incident_delete", preview) is True

        # 6. Rechteentzug zwischen Bestaetigung und Ausfuehrung -> AI_ACTION_ACCESS_REVOKED
        _, token = ai_proposal_service.confirm_proposal(db, proposal_id=proposal.id, user=regular_user)
        _grant_role(db, regular_user, ["ai.chat.use"])  # ai.monitoring.manage entzogen
        with pytest.raises(AiActionStateError) as exc_info:
            ai_proposal_service.execute_proposal(
                db, proposal_id=proposal.id, user=regular_user, confirmation_token=token
            )
        assert exc_info.value.code == "AI_ACTION_ACCESS_REVOKED"
        assert db.get(Incident, inc_a.id) is not None

        # 7. Recht wieder da -> neuer Vorschlag, bestaetigen & ausfuehren -> Cascade + Audit + ChangeEvent
        _grant_role(db, regular_user, ["ai.chat.use", "ai.monitoring.manage"])
        proposal2 = ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_guardian_incident_delete",
            arguments={
                "server_id": srv_a.id,
                "incident_id": inc_a.id,
                "reason": "Fehlalarm bereinigen",
                "expected_effect": "Guardian-Vorfall wird entfernt",
            },
            correlation_id=str(uuid4()),
        )
        db.commit()
        _, token2 = ai_proposal_service.confirm_proposal(db, proposal_id=proposal2.id, user=regular_user)
        executed, result = ai_proposal_service.execute_proposal(
            db, proposal_id=proposal2.id, user=regular_user, confirmation_token=token2
        )
        assert executed.status == "succeeded"
        assert result["deleted"] is True

        db.expire_all()
        assert db.get(Incident, inc_a.id) is None
        assert db.query(GuardianIncidentDelivery).filter_by(incident_id=inc_a.id).count() == 0
        assert db.query(AiGuardianNotice).filter_by(incident_id=inc_a.id).count() == 0
        assert db.query(AiGuardianRepair).filter_by(incident_id=inc_a.id).count() == 0
        db.refresh(linked_status)
        assert linked_status.source_incident_id is None

        audit = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == "guardian.incident.delete",
                AuditLog.origin == "ai",
                AuditLog.target_id == str(inc_a.id),
            )
            .first()
        )
        assert audit is not None
        assert (
            db.query(ChangeEvent)
            .filter(ChangeEvent.server_id == srv_a.id, ChangeEvent.event_type == "recovery")
            .count()
            >= 1
        )
    finally:
        ai_guardian_settings.set_guardian_ai_enabled(False, db=db)
