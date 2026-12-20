"""Fokussierte Tests fuer Teil A: KI-Monitoring-Werkzeuge und `ai.monitoring.manage`.

Deckt Rechte (Fachrecht fehlt, KI-Recht fehlt, beides vorhanden, Modulschalter,
falscher Scope, Kunde nur eigener Server, Verbot fremder Server/Vorfaelle/Kanaele),
Vorschlag/Bestaetigung/Ausfuehrung inkl. Sammel-Bestaetigung, Secret-Schutz bei
Discord-Webhooks sowie Rollen-KI-Werkzeuge (`list_roles`, `propose_role_set`) ab.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    AiConversation,
    AuditLog,
    MonitoringAlertChannel,
    MonitoringStatusIncident,
    MonitoringStatusPage,
    MonitoringTarget,
    Role,
    RolePermission,
    Server,
    ServerPermission,
    User,
)
from services import (
    ai_action_service,
    ai_proposal_service,
    ai_tool_registry,
    monitoring_alert_channel_service,
    permission_catalog,
)
from services.ai_action_errors import AiActionStateError, AiActionValidationError
from services.auth_service import AuthService
from services.panel_settings_service import PanelSettingsService
from services.role_service import set_user_roles


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _set_switch(db: Session, key: str, value: bool) -> None:
    PanelSettingsService.set(key, "true" if value else "false", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _monitoring_switches(db: Session):
    PanelSettingsService.invalidate_cache()
    _set_switch(db, "monitoring_operator_enabled", True)
    _set_switch(db, "monitoring_customer_enabled", True)
    _set_switch(db, "passes_enabled", False)
    yield
    _set_switch(db, "monitoring_operator_enabled", True)
    _set_switch(db, "monitoring_customer_enabled", True)
    _set_switch(db, "passes_enabled", False)
    PanelSettingsService.invalidate_cache()


def _make_user(
    db: Session,
    *,
    prefix: str = "mon",
    global_perms: tuple[str, ...] = (),
    email: str | None = None,
    email_verified: bool = True,
) -> User:
    tag = uuid.uuid4().hex[:8]
    user = User(
        username=f"{prefix}_{tag}",
        email=email or f"{prefix}_{tag}@example.com",
        password_hash=AuthService.hash_password("ValidPass123!"),
        is_owner=False,
        is_active=True,
        email_verified=email_verified,
    )
    db.add(user)
    db.flush()
    if global_perms:
        role = Role(name=f"role-{prefix}-{tag}", is_system=False)
        db.add(role)
        db.flush()
        for key in global_perms:
            db.add(RolePermission(role_id=role.id, permission_key=key))
        db.commit()
        set_user_roles(db, user, [role.id])
    else:
        db.commit()
    db.refresh(user)
    return user


def _make_server(db: Session, *, name: str | None = None) -> Server:
    tag = uuid.uuid4().hex[:8]
    srv = Server(
        name=name or f"srv-{tag}",
        game_type="dayz",
        install_dir=f"/tmp/srv-{tag}",
        container_name=f"msm-srv-{tag}",
        status="running",
        desired_power_state="running",
        desired_state_generation=1,
        public_bind_ip="127.0.0.1",
    )
    db.add(srv)
    db.commit()
    db.refresh(srv)
    return srv


def _grant_server_perms(db: Session, user: User, server: Server, *keys: str) -> None:
    for key in keys:
        db.add(ServerPermission(user_id=user.id, server_id=server.id, permission_key=key))
    db.commit()


def _conversation(db: Session, user: User) -> AiConversation:
    conv = AiConversation(id=str(uuid.uuid4()), user_id=user.id, title="Monitoring")
    db.add(conv)
    db.commit()
    return conv


def _create_proposal(
    db: Session,
    user: User,
    conv: AiConversation,
    tool_name: str,
    arguments: dict,
):
    return ai_proposal_service.create_proposal(
        db,
        user=user,
        conversation=conv,
        tool_name=tool_name,
        arguments={
            "reason": "Testlauf fuer Monitoring-KI-Werkzeug",
            "expected_effect": "Aenderung wird nach Bestaetigung uebernommen",
            **arguments,
        },
        correlation_id=str(uuid.uuid4()),
    )


def _propose_confirm_execute(
    db: Session,
    user: User,
    conv: AiConversation,
    tool_name: str,
    arguments: dict,
):
    proposal = _create_proposal(db, user, conv, tool_name, arguments)
    _, token = ai_proposal_service.confirm_proposal(db, user=user, proposal_id=proposal.id)
    executed, result = ai_proposal_service.execute_proposal(
        db, user=user, proposal_id=proposal.id, confirmation_token=token
    )
    return proposal, executed, result


def _login_cookies(client: TestClient, user: User) -> dict:
    resp = client.post(
        "/api/auth/login",
        json={"username": user.username, "password": "ValidPass123!"},
    )
    assert resp.status_code == 200
    return dict(resp.cookies)


# ── Katalog, immer_bestaetigen & angebotene Werkzeuge ────────────────────────


def test_monitoring_permission_and_always_confirm_invariants() -> None:
    by_key = {p.key: p for p in permission_catalog.GLOBAL_PERMISSIONS}
    assert "ai.monitoring.manage" in by_key
    assert by_key["ai.monitoring.manage"].group == "ai"

    for name in (
        "propose_monitoring_status_page",
        "propose_monitoring_incident",
        "propose_monitoring_target",
        "propose_monitoring_alert_channel",
    ):
        assert name in ai_tool_registry.ALWAYS_CONFIRM_TOOLS
        assert ai_tool_registry.WERKZEUGE[name].immer_bestaetigen is True
        assert ai_tool_registry.verlangt_klick(name) is True


def test_offered_tools_require_both_ai_and_domain_permissions(db: Session) -> None:
    only_ai = _make_user(db, prefix="ai_only", global_perms=("ai.chat.use", "ai.monitoring.manage"))
    only_op = _make_user(db, prefix="op_only", global_perms=("ai.chat.use", "monitoring.operator.manage"))
    op_both = _make_user(
        db,
        prefix="op_both",
        global_perms=("ai.chat.use", "ai.monitoring.manage", "monitoring.operator.manage"),
    )
    cust_page = _make_user(
        db,
        prefix="cust_page",
        global_perms=("ai.chat.use", "ai.monitoring.manage", "monitoring.status_page.manage"),
    )
    cust_srv = _make_user(
        db,
        prefix="cust_srv",
        global_perms=("ai.chat.use", "ai.monitoring.manage"),
    )
    srv = _make_server(db)
    _grant_server_perms(db, cust_srv, srv, "server.view", "server.monitoring.manage")

    all_five = {
        "read_monitoring_overview",
        "propose_monitoring_status_page",
        "propose_monitoring_incident",
        "propose_monitoring_target",
        "propose_monitoring_alert_channel",
    }

    assert ai_action_service.angebotene_werkzeuge(db, only_ai) & all_five == set()
    assert ai_action_service.angebotene_werkzeuge(db, only_op) & all_five == set()
    assert all_five <= ai_action_service.angebotene_werkzeuge(db, op_both)

    cust_page_tools = ai_action_service.angebotene_werkzeuge(db, cust_page) & all_five
    assert cust_page_tools == {
        "read_monitoring_overview",
        "propose_monitoring_status_page",
        "propose_monitoring_incident",
        "propose_monitoring_alert_channel",
    }

    cust_srv_tools = ai_action_service.angebotene_werkzeuge(db, cust_srv) & all_five
    assert cust_srv_tools == {"read_monitoring_overview", "propose_monitoring_target"}

    _set_switch(db, "monitoring_operator_enabled", False)
    assert ai_action_service.angebotene_werkzeuge(db, op_both) & all_five == set()


# ── read_monitoring_overview ─────────────────────────────────────────────────


def test_read_monitoring_overview_permissions_and_isolation(db: Session) -> None:
    no_ai = _make_user(db, prefix="ro_noai", global_perms=("monitoring.operator.manage",))
    no_domain = _make_user(db, prefix="ro_nodom", global_perms=("ai.monitoring.manage",))
    operator = _make_user(
        db,
        prefix="ro_op",
        global_perms=("ai.monitoring.manage", "monitoring.operator.manage"),
    )
    customer = _make_user(
        db,
        prefix="ro_cust",
        global_perms=("ai.monitoring.manage", "monitoring.status_page.manage"),
    )
    own_srv = _make_server(db, name="own-srv")
    foreign_srv = _make_server(db, name="foreign-srv")
    _grant_server_perms(db, customer, own_srv, "server.view", "server.monitoring.manage")

    with pytest.raises(AiActionValidationError):
        ai_action_service.execute_read_tool(
            db, user=no_ai, tool_name="read_monitoring_overview", arguments={}
        )
    with pytest.raises(AiActionValidationError):
        ai_action_service.execute_read_tool(
            db, user=no_domain, tool_name="read_monitoring_overview", arguments={}
        )

    # Betreiber legt Discord-Kanal an — Webhook-URL darf nie im Leseergebnis landen.
    secret_url = "https://discord.com/api/webhooks/123456789/SuperSecretTokenXYZ"
    with patch(
        "services.monitoring_alert_channel_service.validate_discord_webhook_url",
        return_value=secret_url,
    ):
        monitoring_alert_channel_service.create_channel(
            db,
            scope="operator",
            user=operator,
            channel_type="discord_webhook",
            label="Ops Discord",
            webhook_url=secret_url,
        )
    db.commit()

    op_res = ai_action_service.execute_read_tool(
        db,
        user=operator,
        tool_name="read_monitoring_overview",
        arguments={"scope": "operator"},
    )
    assert "operator" in op_res
    assert "customer" not in op_res
    assert secret_url not in str(op_res)
    assert "SuperSecretTokenXYZ" not in str(op_res)

    # Kunde darf Betreiberbereich nicht lesen und fremden Server nicht abfragen.
    with pytest.raises(AiActionValidationError):
        ai_action_service.execute_read_tool(
            db,
            user=customer,
            tool_name="read_monitoring_overview",
            arguments={"scope": "operator"},
        )
    with pytest.raises(AiActionValidationError):
        ai_action_service.execute_read_tool(
            db,
            user=customer,
            tool_name="read_monitoring_overview",
            arguments={"scope": "customer", "server_id": foreign_srv.id},
        )

    cust_res = ai_action_service.execute_read_tool(
        db,
        user=customer,
        tool_name="read_monitoring_overview",
        arguments={"scope": "customer", "server_id": own_srv.id},
    )
    assert "customer" in cust_res
    assert "operator" not in cust_res


# ── propose_monitoring_status_page ───────────────────────────────────────────


def test_propose_monitoring_status_page_operator_and_customer(db: Session) -> None:
    operator = _make_user(
        db,
        prefix="sp_op",
        global_perms=("ai.monitoring.manage", "monitoring.operator.manage"),
    )
    customer = _make_user(
        db,
        prefix="sp_cust",
        global_perms=("ai.monitoring.manage", "monitoring.status_page.manage"),
    )
    no_ai = _make_user(db, prefix="sp_noai", global_perms=("monitoring.operator.manage",))
    op_conv = _conversation(db, operator)
    cust_conv = _conversation(db, customer)
    no_ai_conv = _conversation(db, no_ai)

    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            no_ai,
            no_ai_conv,
            "propose_monitoring_status_page",
            {"action": "update", "scope": "operator", "title": "Fehlrecht"},
        )

    # Kunde darf Betreiber-Statusseite nicht aendern.
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            customer,
            cust_conv,
            "propose_monitoring_status_page",
            {"action": "update", "scope": "operator", "title": "Falscher Scope"},
        )

    _, op_exec, _ = _propose_confirm_execute(
        db,
        operator,
        op_conv,
        "propose_monitoring_status_page",
        {
            "action": "update",
            "scope": "operator",
            "title": "Maunting Status",
            "description": "Live-Betriebsstatus",
            "alert_failure_threshold": 4,
            "alert_recovery_threshold": 2,
            "alert_cooldown_seconds": 600,
        },
    )
    assert op_exec.status == "succeeded"
    op_page = db.query(MonitoringStatusPage).filter(MonitoringStatusPage.scope == "operator").first()
    assert op_page is not None
    assert op_page.title == "Maunting Status"
    assert op_page.alert_failure_threshold == 4
    assert op_page.alert_cooldown_seconds == 600

    _, cust_exec, _ = _propose_confirm_execute(
        db,
        customer,
        cust_conv,
        "propose_monitoring_status_page",
        {
            "action": "update",
            "scope": "customer",
            "title": "Mein Serverstatus",
            "published": True,
        },
    )
    assert cust_exec.status == "succeeded"
    cust_page = (
        db.query(MonitoringStatusPage)
        .filter(
            MonitoringStatusPage.scope == "customer",
            MonitoringStatusPage.owner_user_id == customer.id,
        )
        .first()
    )
    assert cust_page is not None
    assert cust_page.title == "Mein Serverstatus"
    assert cust_page.published is True


# ── propose_monitoring_incident ──────────────────────────────────────────────


def test_propose_monitoring_incident_create_update_resolve_and_isolation(db: Session) -> None:
    operator = _make_user(
        db,
        prefix="inc_op",
        global_perms=("ai.monitoring.manage", "monitoring.operator.manage"),
    )
    cust_a = _make_user(
        db,
        prefix="inc_ca",
        global_perms=("ai.monitoring.manage", "monitoring.status_page.manage"),
    )
    cust_b = _make_user(
        db,
        prefix="inc_cb",
        global_perms=("ai.monitoring.manage", "monitoring.status_page.manage"),
    )
    op_conv = _conversation(db, operator)
    ca_conv = _conversation(db, cust_a)
    cb_conv = _conversation(db, cust_b)

    _, created, _ = _propose_confirm_execute(
        db,
        operator,
        op_conv,
        "propose_monitoring_incident",
        {
            "action": "create",
            "scope": "operator",
            "title": "EU-Node Netzwerkstoerung",
            "summary": "Erste Untersuchungen laufen.",
            "impact": "major",
            "status": "investigating",
        },
    )
    assert created.status == "succeeded"
    op_inc = (
        db.query(MonitoringStatusIncident)
        .filter(MonitoringStatusIncident.scope == "operator")
        .order_by(MonitoringStatusIncident.id.desc())
        .first()
    )
    assert op_inc is not None
    assert op_inc.title == "EU-Node Netzwerkstoerung"
    assert op_inc.status == "investigating"

    # Betreiber aktualisiert und loest den Vorfall.
    _, resolved, _ = _propose_confirm_execute(
        db,
        operator,
        op_conv,
        "propose_monitoring_incident",
        {
            "action": "update",
            "scope": "operator",
            "incident_id": op_inc.id,
            "status": "resolved",
            "message": "Routing wieder stabil.",
        },
    )
    assert resolved.status == "succeeded"
    db.refresh(op_inc)
    assert op_inc.status == "resolved"
    assert op_inc.resolved_at is not None

    # Kunde A legt eigenen Vorfall an.
    _, ca_exec, _ = _propose_confirm_execute(
        db,
        cust_a,
        ca_conv,
        "propose_monitoring_incident",
        {
            "action": "create",
            "scope": "customer",
            "title": "Welt-Neustart",
            "summary": "Kurze Unterbrechung",
            "impact": "minor",
            "status": "identified",
        },
    )
    assert ca_exec.status == "succeeded"
    ca_inc = (
        db.query(MonitoringStatusIncident)
        .filter(
            MonitoringStatusIncident.scope == "customer",
            MonitoringStatusIncident.owner_user_id == cust_a.id,
        )
        .first()
    )
    assert ca_inc is not None

    # Kunde B darf weder Vorfall von Kunde A noch Betreiber-Vorfall aendern.
    for target_scope, target_id in (("customer", ca_inc.id), ("operator", op_inc.id)):
        with pytest.raises(AiActionValidationError):
            _create_proposal(
                db,
                cust_b,
                cb_conv,
                "propose_monitoring_incident",
                {
                    "action": "update",
                    "scope": target_scope,
                    "incident_id": target_id,
                    "status": "resolved",
                    "message": "Fremdzugriff",
                },
            )


# ── propose_monitoring_target ────────────────────────────────────────────────


def test_propose_monitoring_target_operator_and_customer_crud(db: Session) -> None:
    operator = _make_user(
        db,
        prefix="tgt_op",
        global_perms=("ai.monitoring.manage", "monitoring.operator.manage"),
    )
    customer = _make_user(
        db,
        prefix="tgt_cust",
        global_perms=("ai.monitoring.manage",),
    )
    own_srv = _make_server(db, name="cust-own")
    foreign_srv = _make_server(db, name="cust-foreign")
    _grant_server_perms(db, customer, own_srv, "server.view", "server.monitoring.manage")

    op_conv = _conversation(db, operator)
    cust_conv = _conversation(db, customer)

    # Betreiber: freies HTTP-Pruefziel anlegen, aendern, loeschen.
    _, op_create, _ = _propose_confirm_execute(
        db,
        operator,
        op_conv,
        "propose_monitoring_target",
        {
            "action": "create",
            "scope": "operator",
            "name": "Externe API",
            "probe_type": "http",
            "target_url": "https://status.example.com/health",
            "public_visible": True,
        },
    )
    assert op_create.status == "succeeded"
    op_target = (
        db.query(MonitoringTarget)
        .filter(MonitoringTarget.scope == "operator", MonitoringTarget.name == "Externe API")
        .first()
    )
    assert op_target is not None

    _, op_upd, _ = _propose_confirm_execute(
        db,
        operator,
        op_conv,
        "propose_monitoring_target",
        {
            "action": "update",
            "scope": "operator",
            "target_id": op_target.id,
            "name": "Externe API v2",
            "enabled": False,
        },
    )
    assert op_upd.status == "succeeded"
    db.refresh(op_target)
    assert op_target.name == "Externe API v2"
    assert op_target.enabled is False

    _, op_del, _ = _propose_confirm_execute(
        db,
        operator,
        op_conv,
        "propose_monitoring_target",
        {"action": "delete", "scope": "operator", "target_id": op_target.id},
    )
    assert op_del.status == "succeeded"
    assert db.get(MonitoringTarget, op_target.id) is None

    # Verwaltetes Betreiber-Ziel mit target_key bleibt schreibgeschuetzt.
    managed = MonitoringTarget(
        scope="operator",
        target_key="panel_api",
        name="Panel API",
        probe_type="http",
        target_url="https://panel.example.com",
        enabled=True,
        public_visible=True,
    )
    db.add(managed)
    db.commit()
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            operator,
            op_conv,
            "propose_monitoring_target",
            {"action": "delete", "scope": "operator", "target_id": managed.id},
        )

    # Kunde: eigenes Server-Pruefziel anlegen, aendern (auch ohne server_id), loeschen.
    _, c_create, _ = _propose_confirm_execute(
        db,
        customer,
        cust_conv,
        "propose_monitoring_target",
        {
            "action": "create",
            "scope": "customer",
            "server_id": own_srv.id,
            "name": "Spielserver Port",
            "probe_type": "tcp",
            "target_address": "127.0.0.1",
            "target_port": 2302,
        },
    )
    assert c_create.status == "succeeded"
    cust_target = (
        db.query(MonitoringTarget)
        .filter(MonitoringTarget.server_id == own_srv.id)
        .first()
    )
    assert cust_target is not None

    _, c_upd, _ = _propose_confirm_execute(
        db,
        customer,
        cust_conv,
        "propose_monitoring_target",
        {
            "action": "update",
            "scope": "customer",
            "target_id": cust_target.id,
            "enabled": False,
        },
    )
    assert c_upd.status == "succeeded"
    db.refresh(cust_target)
    assert cust_target.enabled is False

    # Kunde darf fremden Server oder Betreiber-Scope nicht anfassen.
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            customer,
            cust_conv,
            "propose_monitoring_target",
            {
                "action": "create",
                "scope": "customer",
                "server_id": foreign_srv.id,
                "name": "Fremd",
                "probe_type": "process",
            },
        )
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            customer,
            cust_conv,
            "propose_monitoring_target",
            {
                "action": "create",
                "scope": "operator",
                "name": "Fremd Op",
                "probe_type": "http",
                "target_url": "https://example.com",
            },
        )

    _, c_del, _ = _propose_confirm_execute(
        db,
        customer,
        cust_conv,
        "propose_monitoring_target",
        {"action": "delete", "scope": "customer", "target_id": cust_target.id},
    )
    assert c_del.status == "succeeded"
    assert db.get(MonitoringTarget, cust_target.id) is None


# ── propose_monitoring_alert_channel ─────────────────────────────────────────


def test_propose_monitoring_alert_channel_secret_redaction_and_isolation(db: Session) -> None:
    operator = _make_user(
        db,
        prefix="ch_op",
        global_perms=("ai.monitoring.manage", "monitoring.operator.manage"),
    )
    cust_a = _make_user(
        db,
        prefix="ch_ca",
        global_perms=("ai.monitoring.manage", "monitoring.status_page.manage"),
        email="alpha@example.com",
        email_verified=True,
    )
    cust_b = _make_user(
        db,
        prefix="ch_cb",
        global_perms=("ai.monitoring.manage", "monitoring.status_page.manage"),
        email="beta@example.com",
        email_verified=True,
    )
    op_conv = _conversation(db, operator)
    ca_conv = _conversation(db, cust_a)
    cb_conv = _conversation(db, cust_b)

    secret_webhook = "https://discord.com/api/webhooks/987654321/NeverLeakThisSecret99"
    with patch(
        "services.ai_proposals.monitoring_proposals.validate_discord_webhook_url",
        return_value=secret_webhook,
    ), patch(
        "services.monitoring_alert_channel_service.validate_discord_webhook_url",
        return_value=secret_webhook,
    ):
        proposal, executed, result = _propose_confirm_execute(
            db,
            operator,
            op_conv,
            "propose_monitoring_alert_channel",
            {
                "action": "create",
                "scope": "operator",
                "channel_type": "discord_webhook",
                "label": "Alarm-Discord",
                "webhook_url": secret_webhook,
            },
        )
    assert executed.status == "succeeded"
    assert "NeverLeakThisSecret99" not in str(proposal.preview_json)
    assert "NeverLeakThisSecret99" not in str(result)

    audit_rows = (
        db.query(AuditLog)
        .filter(AuditLog.action == "monitoring.alert_channel.create")
        .all()
    )
    assert audit_rows
    for row in audit_rows:
        assert "NeverLeakThisSecret99" not in str(row.details)

    # Testnachricht ueber KI-Werkzeug
    op_ch = (
        db.query(MonitoringAlertChannel)
        .filter(MonitoringAlertChannel.scope == "operator")
        .first()
    )
    assert op_ch is not None
    from models import MonitoringAlertDelivery

    fake_delivery = MonitoringAlertDelivery(
        id=99,
        channel_id=op_ch.id,
        channel_type=op_ch.channel_type,
        scope=op_ch.scope,
        event_type="test",
        subject="Test",
        status="sent",
        attempt=1,
    )
    with patch(
        "services.monitoring_alert_service.send_test_alert",
        new=AsyncMock(return_value=fake_delivery),
    ):
        _, test_exec, _ = _propose_confirm_execute(
            db,
            operator,
            op_conv,
            "propose_monitoring_alert_channel",
            {"action": "test", "scope": "operator", "channel_id": op_ch.id},
        )
    assert test_exec.status == "succeeded"

    # Kunde A legt E-Mail-Kanal fuer eigene verifizierte Adresse an.
    _, ca_exec, _ = _propose_confirm_execute(
        db,
        cust_a,
        ca_conv,
        "propose_monitoring_alert_channel",
        {
            "action": "create",
            "scope": "customer",
            "channel_type": "email",
            "label": "Meine Mail",
            "email_address": "alpha@example.com",
        },
    )
    assert ca_exec.status == "succeeded"
    ca_ch = (
        db.query(MonitoringAlertChannel)
        .filter(
            MonitoringAlertChannel.scope == "customer",
            MonitoringAlertChannel.owner_user_id == cust_a.id,
        )
        .first()
    )
    assert ca_ch is not None

    # Kunde B darf Kanal von Kunde A nicht aendern oder loeschen.
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            cust_b,
            cb_conv,
            "propose_monitoring_alert_channel",
            {"action": "delete", "scope": "customer", "channel_id": ca_ch.id},
        )


# ── Sammel-Bestaetigung (Batch-Execution) ────────────────────────────────────


def test_monitoring_proposals_work_in_batch_confirmation(
    client: TestClient, db: Session
) -> None:
    operator = _make_user(
        db,
        prefix="batch_op",
        global_perms=("ai.chat.use", "ai.monitoring.manage", "monitoring.operator.manage"),
    )
    conv = _conversation(db, operator)

    p1 = _create_proposal(
        db,
        operator,
        conv,
        "propose_monitoring_status_page",
        {"action": "update", "scope": "operator", "title": "Batch Statusseite"},
    )
    p2 = _create_proposal(
        db,
        operator,
        conv,
        "propose_monitoring_incident",
        {
            "action": "create",
            "scope": "operator",
            "title": "Batch Vorfall",
            "summary": "Gemeinsam bestaetigt",
            "impact": "minor",
            "status": "investigating",
        },
    )

    cookies = _login_cookies(client, operator)
    resp = client.post(
        "/api/ai/actions/batch/execute",
        json={"proposal_ids": [p1.id, p2.id]},
        cookies=cookies,
        headers=_csrf(cookies),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["succeeded_count"] == 2
    assert body["failed_count"] == 0

    page = db.query(MonitoringStatusPage).filter(MonitoringStatusPage.scope == "operator").first()
    inc = (
        db.query(MonitoringStatusIncident)
        .filter(MonitoringStatusIncident.title == "Batch Vorfall")
        .first()
    )
    assert page is not None and page.title == "Batch Statusseite"
    assert inc is not None and inc.scope == "operator"


# ── Rollen-KI-Werkzeuge & Pass-Ein-Weg-Regel ────────────────────────────────


def test_role_ai_tools_cover_ai_monitoring_manage_and_respect_pass_rule(db: Session) -> None:
    admin = _make_user(
        db,
        prefix="role_adm",
        global_perms=(
            "ai.chat.use",
            "roles.manage",
            "ai.monitoring.manage",
            "monitoring.operator.manage",
        ),
    )
    conv = _conversation(db, admin)

    listed = ai_action_service.execute_read_tool(
        db, user=admin, tool_name="list_roles", arguments={}
    )
    assert "ai.monitoring.manage" in listed["global_permissions"]

    _, created, _ = _propose_confirm_execute(
        db,
        admin,
        conv,
        "propose_role_set",
        {
            "name": "Monitoring-KI-Helfer",
            "permissions": ["ai.chat.use", "ai.monitoring.manage", "monitoring.operator.manage"],
        },
    )
    assert created.status == "succeeded"
    role = db.query(Role).filter(Role.name == "Monitoring-KI-Helfer").first()
    assert role is not None
    keys = {
        row.permission_key
        for row in db.query(RolePermission).filter(RolePermission.role_id == role.id).all()
    }
    assert "ai.monitoring.manage" in keys

    # Pass-Ein-Weg-Regel: bei aktivem Pass lehnt propose_role_set Monitoring-Mengen ab,
    # reine Rechte (inkl. ai.monitoring.manage) bleiben aber erlaubt.
    _set_switch(db, "passes_enabled", True)
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            admin,
            conv,
            "propose_role_set",
            {"role_id": role.id, "monitoring_max_endpoints": 10},
        )


# ── Review-Funde 2, 3, 4 & 5 ────────────────────────────────────────────────


def test_monitoring_previews_show_real_target_data_and_before_after_changes(
    db: Session,
) -> None:
    """Fund 2: Bestaetigungskarte zeigt echte Zieldaten und Aenderungen alt -> neu, Webhooks maskiert."""
    import json

    operator = _make_user(
        db,
        prefix="prev_op",
        global_perms=("ai.monitoring.manage", "monitoring.operator.manage"),
    )
    conv = _conversation(db, operator)

    # 1) Statusseite update: Beschreibung + Schwellwerte + changes alt -> neu
    _, sp_exec, _ = _propose_confirm_execute(
        db,
        operator,
        conv,
        "propose_monitoring_status_page",
        {
            "action": "update",
            "scope": "operator",
            "title": "Alt-Titel",
            "description": "Alte Beschreibung",
            "alert_failure_threshold": 3,
        },
    )
    assert sp_exec.status == "succeeded"

    sp_upd_prop = _create_proposal(
        db,
        operator,
        conv,
        "propose_monitoring_status_page",
        {
            "action": "update",
            "scope": "operator",
            "title": "Neu-Titel",
            "description": "Neue Beschreibung",
            "alert_failure_threshold": 5,
            "alert_recovery_threshold": 2,
            "alert_cooldown_seconds": 600,
        },
    )
    sp_preview = json.loads(sp_upd_prop.preview_json)
    assert sp_preview["description"] == "Neue Beschreibung"
    assert sp_preview["alert_failure_threshold"] == 5
    assert sp_preview["alert_recovery_threshold"] == 2
    assert sp_preview["alert_cooldown_seconds"] == 600
    sp_changes = {c["field"]: c for c in sp_preview["changes"]}
    assert sp_changes["title"] == {"field": "title", "before": "Alt-Titel", "after": "Neu-Titel"}
    assert sp_changes["description"] == {
        "field": "description",
        "before": "Alte Beschreibung",
        "after": "Neue Beschreibung",
    }
    assert sp_changes["alert_failure_threshold"] == {
        "field": "alert_failure_threshold",
        "before": 3,
        "after": 5,
    }

    # 2) Pruefziel create (HTTP) + create (TCP): echte Zieldaten und Schwellwerte
    t_http_prop = _create_proposal(
        db,
        operator,
        conv,
        "propose_monitoring_target",
        {
            "action": "create",
            "scope": "operator",
            "name": "API Check",
            "probe_type": "http",
            "target_url": "https://api.example.com/health",
            "check_interval_seconds": 60,
            "timeout_seconds": 5,
            "alert_failure_threshold": 4,
            "alert_recovery_threshold": 2,
            "alert_cooldown_seconds": 300,
        },
    )
    t_http_preview = json.loads(t_http_prop.preview_json)
    assert t_http_preview["target_url"] == "https://api.example.com/health"
    assert t_http_preview["check_interval_seconds"] == 60
    assert t_http_preview["timeout_seconds"] == 5
    assert t_http_preview["alert_failure_threshold"] == 4
    assert t_http_preview["alert_recovery_threshold"] == 2
    assert t_http_preview["alert_cooldown_seconds"] == 300

    _, tok = ai_proposal_service.confirm_proposal(db, user=operator, proposal_id=t_http_prop.id)
    ai_proposal_service.execute_proposal(
        db, user=operator, proposal_id=t_http_prop.id, confirmation_token=tok
    )
    target = (
        db.query(MonitoringTarget)
        .filter(MonitoringTarget.name == "API Check")
        .first()
    )
    assert target is not None

    t_tcp_prop = _create_proposal(
        db,
        operator,
        conv,
        "propose_monitoring_target",
        {
            "action": "create",
            "scope": "operator",
            "name": "TCP Check",
            "probe_type": "tcp",
            "target_address": "status.example.com",
            "target_port": 443,
        },
    )
    t_tcp_preview = json.loads(t_tcp_prop.preview_json)
    assert t_tcp_preview["target_host"] == "status.example.com"
    assert t_tcp_preview["target_port"] == 443

    # 3) Pruefziel update: neuer Name + changes alt -> neu
    t_upd_prop = _create_proposal(
        db,
        operator,
        conv,
        "propose_monitoring_target",
        {
            "action": "update",
            "scope": "operator",
            "target_id": target.id,
            "name": "API Check Neu",
            "target_url": "https://api.example.com/v2/health",
            "alert_failure_threshold": 6,
            "enabled": False,
        },
    )
    t_upd_preview = json.loads(t_upd_prop.preview_json)
    assert t_upd_preview["name"] == "API Check Neu"
    t_changes = {c["field"]: c for c in t_upd_preview["changes"]}
    assert t_changes["name"] == {"field": "name", "before": "API Check", "after": "API Check Neu"}
    assert t_changes["target_url"] == {
        "field": "target_url",
        "before": "https://api.example.com/health",
        "after": "https://api.example.com/v2/health",
    }
    assert t_changes["alert_failure_threshold"] == {
        "field": "alert_failure_threshold",
        "before": 4,
        "after": 6,
    }
    assert t_changes["enabled"] == {"field": "enabled", "before": True, "after": False}

    # 4) Alarmkanal Discord update: changes maskiert Webhook, niemals Klartext-Token
    secret_old = "https://discord.com/api/webhooks/111/OldSecretTokenABC"
    secret_new = "https://discord.com/api/webhooks/222/NewSecretTokenXYZ"
    with patch(
        "services.ai_proposals.monitoring_proposals.validate_discord_webhook_url",
        side_effect=lambda u: u,
    ), patch(
        "services.monitoring_alert_channel_service.validate_discord_webhook_url",
        side_effect=lambda u: u,
    ):
        _, _, _ = _propose_confirm_execute(
            db,
            operator,
            conv,
            "propose_monitoring_alert_channel",
            {
                "action": "create",
                "scope": "operator",
                "channel_type": "discord_webhook",
                "label": "Ops Alt",
                "webhook_url": secret_old,
            },
        )
        ch = db.query(MonitoringAlertChannel).filter(MonitoringAlertChannel.label == "Ops Alt").first()
        assert ch is not None
        ch_upd_prop = _create_proposal(
            db,
            operator,
            conv,
            "propose_monitoring_alert_channel",
            {
                "action": "update",
                "scope": "operator",
                "channel_id": ch.id,
                "label": "Ops Neu",
                "webhook_url": secret_new,
            },
        )
    ch_preview_raw = ch_upd_prop.preview_json
    assert "OldSecretTokenABC" not in ch_preview_raw
    assert "NewSecretTokenXYZ" not in ch_preview_raw
    ch_preview = json.loads(ch_preview_raw)
    ch_changes = {c["field"]: c for c in ch_preview["changes"]}
    assert ch_changes["label"] == {"field": "label", "before": "Ops Alt", "after": "Ops Neu"}
    assert ch_changes["webhook_url"]["before"] == "••••"
    assert "••••" in ch_changes["webhook_url"]["after"]


def test_customer_target_tools_work_with_server_monitoring_manage_without_server_view(
    db: Session,
) -> None:
    """Fund 3: Kunde mit server.monitoring.manage (OHNE server.view) kann Ziele lesen und anlegen."""
    customer = _make_user(
        db,
        prefix="noview_cust",
        global_perms=("ai.chat.use", "ai.monitoring.manage"),
    )
    srv = _make_server(db, name="only-monitoring-srv")
    # Explizit NUR server.monitoring.manage, KEIN server.view!
    _grant_server_perms(db, customer, srv, "server.monitoring.manage")
    conv = _conversation(db, customer)

    _, created, _ = _propose_confirm_execute(
        db,
        customer,
        conv,
        "propose_monitoring_target",
        {
            "action": "create",
            "scope": "customer",
            "server_id": srv.id,
            "name": "Ohne View Ziel",
            "probe_type": "process",
        },
    )
    assert created.status == "succeeded"

    overview_all = ai_action_service.execute_read_tool(
        db,
        user=customer,
        tool_name="read_monitoring_overview",
        arguments={"scope": "customer", "section": "targets"},
    )
    assert any(t["name"] == "Ohne View Ziel" for t in overview_all["customer"]["targets"])

    overview_srv = ai_action_service.execute_read_tool(
        db,
        user=customer,
        tool_name="read_monitoring_overview",
        arguments={"scope": "customer", "section": "targets", "server_id": srv.id},
    )
    assert len(overview_srv["customer"]["targets"]) == 1


def test_status_page_verify_and_rejected_proposals_create_no_db_row(db: Session) -> None:
    """Fund 4: Vorschlagsbau (insb. verify_domain) erzeugt keine Statusseiten-Zeile in der DB."""
    customer = _make_user(
        db,
        prefix="noside_cust",
        global_perms=("ai.chat.use", "ai.monitoring.manage", "monitoring.status_page.manage"),
    )
    conv = _conversation(db, customer)

    def _cust_pages_count() -> int:
        return (
            db.query(MonitoringStatusPage)
            .filter(
                MonitoringStatusPage.scope == "customer",
                MonitoringStatusPage.owner_user_id == customer.id,
            )
            .count()
        )

    assert _cust_pages_count() == 0

    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            customer,
            conv,
            "propose_monitoring_status_page",
            {"action": "verify_domain", "scope": "customer"},
        )
    assert _cust_pages_count() == 0

    prop = _create_proposal(
        db,
        customer,
        conv,
        "propose_monitoring_status_page",
        {"action": "update", "scope": "customer", "title": "Abgelehnter Entwurf"},
    )
    assert _cust_pages_count() == 0
    ai_proposal_service.reject_proposal(db, proposal_id=prop.id, user=customer)
    assert _cust_pages_count() == 0


def test_permission_revoked_and_switch_disabled_after_proposal_block_execution(
    db: Session,
) -> None:
    """Fund 5: Rechteentzug oder deaktivierter Modulschalter nach Vorschlagsbau blockt mit AI_ACTION_ACCESS_REVOKED."""
    operator = _make_user(
        db,
        prefix="rev_op",
        global_perms=("ai.chat.use", "ai.monitoring.manage", "monitoring.operator.manage"),
    )
    conv = _conversation(db, operator)

    # 1) Rechteentzug zwischen Vorschlag und Bestaetigung
    prop1 = _create_proposal(
        db,
        operator,
        conv,
        "propose_monitoring_incident",
        {
            "action": "create",
            "scope": "operator",
            "title": "Nach Entzug",
            "impact": "minor",
            "status": "investigating",
        },
    )
    set_user_roles(db, operator, [])
    db.commit()
    with pytest.raises(AiActionStateError) as err1:
        ai_proposal_service.confirm_proposal(db, proposal_id=prop1.id, user=operator)
    assert err1.value.code == "AI_ACTION_ACCESS_REVOKED"

    # 2) Rechteentzug zwischen Bestaetigung und Ausfuehrung
    operator_exec = _make_user(
        db,
        prefix="rev_exec_op",
        global_perms=("ai.chat.use", "ai.monitoring.manage", "monitoring.operator.manage"),
    )
    conv_exec = _conversation(db, operator_exec)
    prop_exec = _create_proposal(
        db,
        operator_exec,
        conv_exec,
        "propose_monitoring_incident",
        {
            "action": "create",
            "scope": "operator",
            "title": "Entzug vor Ausfuehrung",
            "impact": "minor",
            "status": "investigating",
        },
    )
    _, token_exec = ai_proposal_service.confirm_proposal(
        db, proposal_id=prop_exec.id, user=operator_exec
    )
    set_user_roles(db, operator_exec, [])
    db.commit()
    with pytest.raises(AiActionStateError) as err_exec:
        ai_proposal_service.execute_proposal(
            db, proposal_id=prop_exec.id, user=operator_exec, confirmation_token=token_exec
        )
    assert err_exec.value.code == "AI_ACTION_ACCESS_REVOKED"

    # 3) Modulschalter nach Vorschlag und Bestaetigung abgeschaltet -> Ausfuehrung geblockt
    operator2 = _make_user(
        db,
        prefix="sw_op",
        global_perms=("ai.chat.use", "ai.monitoring.manage", "monitoring.operator.manage"),
    )
    conv2 = _conversation(db, operator2)
    prop2 = _create_proposal(
        db,
        operator2,
        conv2,
        "propose_monitoring_status_page",
        {"action": "update", "scope": "operator", "title": "Nach Abschalten"},
    )
    _, token2 = ai_proposal_service.confirm_proposal(db, proposal_id=prop2.id, user=operator2)
    _set_switch(db, "monitoring_operator_enabled", False)
    with pytest.raises(AiActionStateError) as err2:
        ai_proposal_service.execute_proposal(
            db, proposal_id=prop2.id, user=operator2, confirmation_token=token2
        )
    assert err2.value.code == "AI_ACTION_ACCESS_REVOKED"


def test_domain_permission_without_ai_monitoring_manage_rejected_for_each_write_tool(
    db: Session,
) -> None:
    """Fund 5: Fachrecht ohne ai.monitoring.manage wird fuer jedes Schreibwerkzeug einzeln abgewiesen."""
    op_no_ai = _make_user(
        db,
        prefix="dom_only_op",
        global_perms=("ai.chat.use", "monitoring.operator.manage"),
    )
    cust_no_ai = _make_user(
        db,
        prefix="dom_only_cust",
        global_perms=("ai.chat.use", "monitoring.status_page.manage"),
    )
    srv = _make_server(db, name="dom-only-srv")
    _grant_server_perms(db, cust_no_ai, srv, "server.monitoring.manage")

    op_conv = _conversation(db, op_no_ai)
    cust_conv = _conversation(db, cust_no_ai)

    # Statusseite (Betreiber & Kunde) ohne ai.monitoring.manage
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            op_no_ai,
            op_conv,
            "propose_monitoring_status_page",
            {"action": "update", "scope": "operator", "title": "Unzulaessig"},
        )
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            cust_no_ai,
            cust_conv,
            "propose_monitoring_status_page",
            {"action": "update", "scope": "customer", "title": "Unzulaessig"},
        )
    # Vorfall ohne ai.monitoring.manage
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            op_no_ai,
            op_conv,
            "propose_monitoring_incident",
            {
                "action": "create",
                "scope": "operator",
                "title": "Unzulaessig",
                "impact": "minor",
                "status": "investigating",
            },
        )
    # Pruefziel (Betreiber & Kunde) ohne ai.monitoring.manage
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            op_no_ai,
            op_conv,
            "propose_monitoring_target",
            {
                "action": "create",
                "scope": "operator",
                "name": "Unzulaessig",
                "probe_type": "http",
                "target_url": "https://example.com",
            },
        )
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            cust_no_ai,
            cust_conv,
            "propose_monitoring_target",
            {
                "action": "create",
                "scope": "customer",
                "server_id": srv.id,
                "name": "Unzulaessig",
                "probe_type": "process",
            },
        )
    # Alarmkanal ohne ai.monitoring.manage
    with pytest.raises(AiActionValidationError):
        _create_proposal(
            db,
            op_no_ai,
            op_conv,
            "propose_monitoring_alert_channel",
            {
                "action": "create",
                "scope": "operator",
                "channel_type": "email",
                "label": "Unzulaessig",
                "email_address": "ops@example.com",
            },
        )
