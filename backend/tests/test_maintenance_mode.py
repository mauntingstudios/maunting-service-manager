"""Fokussierte Tests fuer Phase 4.3: Wartungsmodus (Kunde, Betreiber, KI).

Deckt Kunden-Server-Wartung, alle vier Betreiberstufen, Schalter, Rechte und
Team-Deckel, Scheduler-Ticks, Guardian-Zustand sowie die beiden immer
bestaetigungspflichtigen KI-Werkzeuge ab.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

import config
from cookies import lies_zugangstoken
from models import (
    AiActionProposal,
    AiConversation,
    AuditLog,
    Node,
    Role,
    RolePermission,
    Server,
    ServerPermission,
    Team,
    TeamMember,
    TeamServerGrant,
    User,
)
from services import (
    ai_action_service,
    ai_autonomy_service,
    ai_proposal_service,
    ai_tool_registry,
    drain_service,
    guardian_restart_service,
    guardian_runtime_compiler,
    guardian_sync_service,
    monitoring_maintenance_service,
    permission_service,
    scheduler_service,
    server_lifecycle_service,
)
from services.ai_action_errors import AiActionStateError, AiActionValidationError
from services.ai_proposals import maintenance_proposals
from services.ai_proposals.base import AufgabenKontext, GuardianKontext, _AusfuehrungsRahmen
from services.ai_voice import interactions as voice_interactions
from services.auth_service import AuthService
from services.guardian_runtime_compiler import canonical_payload_hash
from services.guardian_state_service import set_desired_power_state
from services.node_placement_service import evaluate_node_capacity, find_candidate_nodes
from services.openai_compatible_adapter import ProviderToolCall
from services.panel_settings_service import PanelSettingsService
from services.role_service import set_user_roles
from tests.test_guardian_engine import _blueprint


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _set_switch(db: Session, key: str, value: bool) -> None:
    PanelSettingsService.set(key, "true" if value else "false", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _maintenance_env(db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("MSM_DRAIN_FLAG_FILE", str(tmp_path / "drain.json"))
    drain_service.disable_drain()
    PanelSettingsService.invalidate_cache()
    _set_switch(db, "monitoring_customer_enabled", True)
    _set_switch(db, "monitoring_operator_enabled", True)
    monitoring_maintenance_service.invalidate_panel_cache()
    yield
    drain_service.disable_drain()
    monitoring_maintenance_service.invalidate_panel_cache()
    _set_switch(db, "monitoring_customer_enabled", True)
    _set_switch(db, "monitoring_operator_enabled", True)


def _server(
    db: Session,
    *,
    name: str | None = None,
    status: str = "running",
    node: Node | None = None,
) -> Server:
    label = name or f"srv-{uuid.uuid4().hex[:8]}"
    server = Server(
        name=label,
        game_type="dayz",
        install_dir=f"/tmp/{label}",
        container_name=f"msm-{label}",
        status=status,
        desired_power_state="running",
        desired_state_generation=1,
        public_bind_ip="127.0.0.1",
        auto_restart=True,
        node_id=node.id if node is not None else None,
    )
    db.add(server)
    db.commit()
    db.refresh(server)
    return server


def _node(db: Session, *, status: str = "online") -> Node:
    node = Node(
        name=f"node-{uuid.uuid4().hex[:6]}",
        host="https://node.invalid:9000",
        auth_token_enc="enc",
        is_local=False,
        status=status,
        ram_total=32768,
        cpu_total=8,
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _allow_server(db: Session, user: User, server: Server, *keys: str) -> None:
    for key in keys:
        db.add(ServerPermission(user_id=user.id, server_id=server.id, permission_key=key))
    db.commit()


def _grant_global(db: Session, user: User, *keys: str) -> Role:
    role = Role(name=f"maint-{user.id}-{uuid.uuid4().hex[:6]}", description="Test", is_system=False)
    db.add(role)
    db.flush()
    for key in keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.commit()
    set_user_roles(db, user, [role.id])
    db.commit()
    return role


def _fake_lifecycle(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, str]]:
    ops: list[tuple[int, str]] = []

    def _queue(db: Session, server: Server, operation: str, *_args, **_kwargs):
        ops.append((server.id, operation))
        if operation in ("start", "restart"):
            set_desired_power_state(db, server, "running")
            server.status = "queued"
        elif operation == "stop":
            set_desired_power_state(db, server, "stopped")
            server.status = "stopped"
        db.commit()
        return {"status": "queued", "operation": operation}

    monkeypatch.setattr(server_lifecycle_service, "queue_lifecycle_operation", _queue)
    monkeypatch.setattr(
        server_lifecycle_service, "sync_desired_state_to_agent", lambda *_a, **_k: True
    )
    return ops


def _start_customer(db: Session, server: Server, user: User, **kwargs):
    return monitoring_maintenance_service.start_server_maintenance(
        db, server=server, user=user, **kwargs
    )


# ── Kunden-Server-Wartung ──────────────────────────────────────────────────


def test_customer_maintenance_start_stops_server_and_sets_guardian_without_4h_cap(
    db: Session,
    client: TestClient,
    regular_user: User,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    server = _server(db)
    _allow_server(db, regular_user, server, "server.view", "server.maintenance.manage")
    ends_at = datetime.now(timezone.utc) + timedelta(hours=5)

    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"title": "Patchtag", "public_reason": "Update", "ends_at": ends_at.isoformat()},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["scope"] == "server"
    assert body["status"] == "active"
    assert body["public_reason"] == "Update"

    db.expire_all()
    server = db.get(Server, server.id)
    assert ops == [(server.id, "stop")]
    assert server.desired_power_state == "stopped"
    assert server.guardian_maintenance_json is not None
    state = json.loads(server.guardian_maintenance_json)
    assert state["reason"] == "maintenance"
    assert state["ends_at"].endswith("Z")
    assert datetime.fromisoformat(state["ends_at"].replace("Z", "+00:00")) == ends_at
    assert monitoring_maintenance_service.is_server_in_maintenance(db, server.id)

    with patch.object(
        guardian_runtime_compiler, "compile_guardian_config", return_value={"health_checks": []}
    ):
        payload = guardian_runtime_compiler.compile_desired_state(server, _blueprint())
    assert payload["maintenance"]["reason"] == "maintenance"
    assert payload["payload_hash"] == canonical_payload_hash(payload)


def test_compiled_payload_omits_maintenance_when_inactive(db: Session) -> None:
    server = _server(db)
    with patch.object(
        guardian_runtime_compiler, "compile_guardian_config", return_value={"health_checks": []}
    ):
        payload = guardian_runtime_compiler.compile_desired_state(server, _blueprint())
    assert "maintenance" not in payload


def test_customer_maintenance_blocks_start_and_restart_but_allows_stop(
    db: Session,
    regular_user: User,
    test_server: Server,
) -> None:
    server = test_server
    # Wartung direkt ueber den Dienst starten (ohne echten Lifecycle-Thread).
    with patch.object(
        server_lifecycle_service, "queue_lifecycle_operation"
    ) as start_queue, patch.object(
        server_lifecycle_service, "sync_desired_state_to_agent", return_value=True
    ):
        start_queue.side_effect = lambda db_, srv, op, *a, **k: (
            set_desired_power_state(db_, srv, "stopped"),
            srv.__setattr__("status", "stopped"),
            db_.commit(),
            {"status": "queued"},
        )[-1]
        _start_customer(db, server, regular_user)

    for operation in ("start", "restart"):
        with pytest.raises(HTTPException) as exc:
            server_lifecycle_service.queue_lifecycle_operation(db, server, operation)
        assert exc.value.status_code == 409
        assert exc.value.detail["code"] == "server_in_maintenance"

    with patch.object(server_lifecycle_service, "_start_lifecycle_thread") as thread, patch.object(
        server_lifecycle_service, "sync_desired_state_to_agent", return_value=True
    ):
        result = server_lifecycle_service.queue_lifecycle_operation(db, server, "stop")
    assert result["operation"] == "stop"
    assert server.desired_power_state == "stopped"
    thread.assert_called_once()
    server_lifecycle_service.reset_lifecycle_jobs_for_tests()


def test_maintenance_suppresses_guardian_and_scheduler_auto_restart(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_lifecycle(monkeypatch)
    server = _server(db)
    server.status = "running"
    server.guardian_observed_state = "stopped"
    server.guardian_accepted_generation = server.desired_state_generation
    db.commit()
    _start_customer(db, server, regular_user)

    with patch("services.guardian_restart_service.queue_lifecycle_operation") as eager:
        guardian_restart_service._trigger_guardian_auto_restart(db, server.id)
        eager.assert_not_called()

    class _SessionProxy:
        def __init__(self, inner: Session) -> None:
            self._inner = inner

        def close(self) -> None:
            return None

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

    restart_mock = AsyncMock()
    with patch.object(scheduler_service, "SessionLocal", return_value=_SessionProxy(db)), patch.object(
        scheduler_service, "restart_server_with_updates", restart_mock
    ):
        asyncio.run(scheduler_service._restart_server_task(server.id))
    restart_mock.assert_not_awaited()


def test_guardian_sync_keeps_running_status_when_maintenance_observed(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_lifecycle(monkeypatch)
    server = _server(db)
    _start_customer(db, server, regular_user)
    server.status = "running"
    db.commit()
    assert "maintenance" in guardian_sync_service._OBSERVED_STATES

    parsed = {
        "accepted_generation": server.desired_state_generation,
        "accepted_payload_hash": "sha256:" + "a" * 64,
        "observed_state": "maintenance",
        "container_state": "exited",
        "q_data": None,
        "q_json": None,
        "rs_json": None,
        "probe_dt": None,
        "trans_dt": datetime.now(timezone.utc),
        "active_incident_uuid": None,
    }
    guardian_sync_service._apply_observed_to_server(
        db, server, parsed, desired_acknowledgement=None, payload=None
    )
    assert server.status == "running"
    assert server.guardian_observed_state == "maintenance"


def test_customer_maintenance_end_without_and_with_restart(
    db: Session,
    client: TestClient,
    regular_user: User,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    server = _server(db)
    _allow_server(db, regular_user, server, "server.view", "server.maintenance.manage")

    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert res.status_code == 200
    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/end",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"restart": False},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "ended"
    db.expire_all()
    server = db.get(Server, server.id)
    assert server.guardian_maintenance_json is None
    assert server.desired_power_state == "stopped"
    assert ops == [(server.id, "stop")]

    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert res.status_code == 200
    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/end",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"restart": True},
    )
    assert res.status_code == 200
    db.expire_all()
    server = db.get(Server, server.id)
    assert ops[-1] == (server.id, "start")
    assert server.guardian_maintenance_json is None
    assert server.desired_power_state == "running"


def test_customer_cannot_end_operator_maintenance_and_operator_cannot_end_customer_window(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_lifecycle(monkeypatch)
    server = _server(db)
    _allow_server(db, regular_user, server, "server.view", "server.maintenance.manage")

    res = client.post(
        f"/api/monitoring/operator/maintenance/servers/{server.id}/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200, res.text
    denied = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/end",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert denied.status_code == 404
    db.expire_all()
    assert monitoring_maintenance_service.is_server_in_maintenance(db, server.id)

    rahmen = _AusfuehrungsRahmen(
        payload={"action": "end", "restart": False},
        server_id=server.id,
        active_user=regular_user,
        correlation_id=None,
        expected_revision=None,
        row_id="test",
        guardian=None,
        tool_name="propose_server_maintenance",
    )
    with pytest.raises(AiActionStateError):
        maintenance_proposals.ausfuehren_server_maintenance(db, rahmen)
    db.expire_all()
    assert monitoring_maintenance_service.is_server_in_maintenance(db, server.id)

    ended = client.post(
        f"/api/monitoring/operator/maintenance/servers/{server.id}/end",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert ended.status_code == 200, ended.text
    db.expire_all()
    assert not monitoring_maintenance_service.is_server_in_maintenance(db, server.id)

    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert res.status_code == 200, res.text
    operator_miss = client.post(
        f"/api/monitoring/operator/maintenance/servers/{server.id}/end",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert operator_miss.status_code == 404
    db.expire_all()
    assert monitoring_maintenance_service.is_server_in_maintenance(db, server.id)
    own_end = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/end",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert own_end.status_code == 200, own_end.text
    db.expire_all()
    assert not monitoring_maintenance_service.is_server_in_maintenance(db, server.id)


def test_public_maintenance_endpoint_shows_customer_windows_only_to_owner(
    db: Session,
    client: TestClient,
    regular_user: User,
    user_cookies: dict,
    owner_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_lifecycle(monkeypatch)
    server_a = _server(db, name="Kunde-A-Server")
    server_b = _server(db, name="Kunde-B-Server")
    _allow_server(db, regular_user, server_a, "server.view", "server.maintenance.manage")
    other = AuthService.create_user(db, "maint-other", "maint-other@test.de", "OtherPass123!")
    other.email_verified = True
    db.commit()
    _allow_server(db, other, server_b, "server.view", "server.maintenance.manage")
    from tests.conftest import native_cookies_for

    other_cookies = native_cookies_for(db, other)

    res_a = client.post(
        f"/api/monitoring/servers/{server_a.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"title": "Wartung A", "public_reason": "Nur fuer A"},
    )
    assert res_a.status_code == 200, res_a.text
    res_b = client.post(
        f"/api/monitoring/servers/{server_b.id}/maintenance/start",
        cookies=other_cookies,
        headers=_csrf(other_cookies),
        json={"title": "Wartung B", "public_reason": "Nur fuer B"},
    )
    assert res_b.status_code == 200, res_b.text
    comp = client.post(
        "/api/monitoring/operator/maintenance/components/shop/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"public_reason": "Shop-Update"},
    )
    assert comp.status_code == 200, comp.text

    anonymous = client.get("/api/monitoring/maintenance/public")
    assert anonymous.status_code == 200
    anon_text = anonymous.text
    assert "Shop-Update" in anon_text
    assert "Wartung A" not in anon_text and "Wartung B" not in anon_text
    assert "Kunde-A-Server" not in anon_text and "Kunde-B-Server" not in anon_text
    assert server_a.id not in {item.get("server_id") for item in anonymous.json()["active"]}

    own_a = client.get("/api/monitoring/maintenance/public", cookies=user_cookies)
    assert own_a.status_code == 200
    a_text = own_a.text
    assert "Wartung A" in a_text
    assert "Wartung B" not in a_text
    assert "Kunde-B-Server" not in a_text
    assert server_a.id in {item.get("server_id") for item in own_a.json()["active"]}
    assert server_b.id not in {item.get("server_id") for item in own_a.json()["active"]}

    own_b = client.get("/api/monitoring/maintenance/public", cookies=other_cookies)
    assert own_b.status_code == 200
    b_text = own_b.text
    assert "Wartung B" in b_text
    assert "Wartung A" not in b_text
    assert "Kunde-A-Server" not in b_text

    snapshot = monitoring_maintenance_service.public_status_snapshot(db)
    assert all(item["scope"] != "server" for item in snapshot["active"])
    own_snapshot = monitoring_maintenance_service.public_status_snapshot(
        db, customer_user_id=regular_user.id
    )
    assert [
        item["title"] for item in own_snapshot["active"] if item["scope"] == "server"
    ] == ["Wartung A"]


def test_scheduled_customer_maintenance_starts_and_ends_via_tick(
    db: Session,
    client: TestClient,
    regular_user: User,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    server = _server(db)
    _allow_server(db, regular_user, server, "server.view", "server.maintenance.manage")
    starts_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    ends_at = starts_at + timedelta(hours=1)

    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/schedule",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"starts_at": starts_at.isoformat(), "ends_at": ends_at.isoformat()},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "scheduled"
    assert ops == []

    result = monitoring_maintenance_service.process_due_maintenance_windows(
        db, now=starts_at + timedelta(seconds=1)
    )
    assert result["activated"] == 1
    db.expire_all()
    server = db.get(Server, server.id)
    assert monitoring_maintenance_service.is_server_in_maintenance(
        db, server.id, now=starts_at + timedelta(seconds=2)
    )
    assert json.loads(server.guardian_maintenance_json)["reason"] == "maintenance"
    assert ops == [(server.id, "stop")]

    result = monitoring_maintenance_service.process_due_maintenance_windows(
        db, now=ends_at + timedelta(seconds=1)
    )
    assert result["ended"] == 1
    db.expire_all()
    server = db.get(Server, server.id)
    assert server.guardian_maintenance_json is None
    assert ops == [(server.id, "stop")]


def test_scheduled_customer_maintenance_with_restart_on_end(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    server = _server(db)
    starts_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    ends_at = starts_at + timedelta(minutes=30)
    monitoring_maintenance_service.schedule_server_maintenance(
        db,
        server=server,
        user=regular_user,
        starts_at=starts_at,
        ends_at=ends_at,
        restart_on_end=True,
    )
    monitoring_maintenance_service.process_due_maintenance_windows(
        db, now=starts_at + timedelta(seconds=1)
    )
    db.expire_all()
    server = db.get(Server, server.id)
    monitoring_maintenance_service.process_due_maintenance_windows(
        db, now=ends_at + timedelta(seconds=1)
    )
    db.expire_all()
    server = db.get(Server, server.id)
    assert ops == [(server.id, "stop"), (server.id, "start")]
    assert server.desired_power_state == "running"


# ── Rechte, Team, Schalter ─────────────────────────────────────────────────


def test_customer_maintenance_requires_server_permission(
    db: Session, client: TestClient, regular_user: User, user_cookies: dict
) -> None:
    server = _server(db)
    _allow_server(db, regular_user, server, "server.view")
    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert res.status_code == 403


def test_team_server_grant_allows_maintenance_but_founder_cap_holds(
    db: Session, client: TestClient, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_lifecycle(monkeypatch)
    server = _server(db)
    member = AuthService.create_user(db, "maint-member", "maint-member@test.de", "MemberPass123!")
    member.email_verified = True
    db.commit()
    founder = AuthService.create_user(db, "maint-founder", "maint-founder@test.de", "FounderPass123!")
    founder.email_verified = True
    db.commit()

    # Der Gruender haelt server.maintenance.manage nicht: die Team-Weitergabe
    # bleibt wirkungslos (bestehender Gruender-Deckel in permission_service).
    _allow_server(db, founder, server, "server.view")
    team = Team(name="Wartungsteam", owner_user_id=founder.id, server_roles_active=False)
    db.add(team)
    db.flush()
    member_row = TeamMember(team_id=team.id, user_id=member.id, role="member", added_by=founder.id)
    db.add(member_row)
    db.add(
        TeamServerGrant(
            team_id=team.id,
            server_id=server.id,
            permission_key="server.maintenance.manage",
            granted_by=founder.id,
        )
    )
    db.add(
        TeamServerGrant(
            team_id=team.id,
            server_id=server.id,
            permission_key="server.view",
            granted_by=founder.id,
        )
    )
    db.commit()
    assert not permission_service.has_server_permission(
        db, member, server.id, "server.maintenance.manage"
    )

    # Gibt der Gruender sich das Recht selbst, wirkt die Team-Weitergabe.
    _allow_server(db, founder, server, "server.maintenance.manage")
    assert permission_service.has_server_permission(
        db, member, server.id, "server.maintenance.manage"
    )
    from tests.conftest import native_cookies_for

    cookies = native_cookies_for(db, member)
    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/start",
        cookies=cookies,
        headers=_csrf(cookies),
        json={},
    )
    assert res.status_code == 200, res.text


def test_monitoring_switches_gate_maintenance_and_cancel_when_off(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    server = _server(db)
    _allow_server(db, regular_user, server, "server.view", "server.maintenance.manage")
    node = _node(db)

    _set_switch(db, "monitoring_customer_enabled", False)
    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "monitoring_customer_disabled"
    # Betreiber-Wartung bleibt bei ausgeschaltetem Kunden-Monitoring erlaubt.
    res = client.post(
        f"/api/monitoring/operator/maintenance/servers/{server.id}/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200

    _set_switch(db, "monitoring_operator_enabled", False)
    for path in (
        f"/api/monitoring/operator/maintenance/nodes/{node.id}/start",
        "/api/monitoring/operator/maintenance/components/shop/start",
        "/api/monitoring/operator/maintenance/panel/start",
    ):
        res = client.post(
            path,
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert res.status_code == 409, path
        assert res.json()["detail"]["code"] == "monitoring_operator_disabled"

    # Laufende Wartung wird beim Ausschalten sauber beendet, ohne Serverstart.
    _set_switch(db, "monitoring_customer_enabled", True)
    _set_switch(db, "monitoring_operator_enabled", True)
    server2 = _server(db)
    _allow_server(db, regular_user, server2, "server.view", "server.maintenance.manage")
    res = client.post(
        f"/api/monitoring/servers/{server2.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert res.status_code == 200
    _set_switch(db, "monitoring_customer_enabled", False)
    ops_before = list(ops)
    result = monitoring_maintenance_service.process_due_maintenance_windows(db)
    assert result["ended"] >= 1
    db.expire_all()
    server2 = db.get(Server, server2.id)
    assert server2.guardian_maintenance_json is None
    assert ops == ops_before

    # Geplantes Fenster wird bei ausgeschaltetem Schalter abgebrochen.
    _set_switch(db, "monitoring_customer_enabled", True)
    starts_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    monitoring_maintenance_service.schedule_server_maintenance(
        db, server=server2, user=regular_user, starts_at=starts_at
    )
    _set_switch(db, "monitoring_customer_enabled", False)
    result = monitoring_maintenance_service.process_due_maintenance_windows(
        db, now=starts_at + timedelta(seconds=1)
    )
    assert result["cancelled"] == 1


# ── Betreiber: Einzelserver ─────────────────────────────────────────────────


def test_operator_server_maintenance_carries_operator_note(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    server = _server(db)
    res = client.post(
        f"/api/monitoring/operator/maintenance/servers/{server.id}/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"operator_note": "Nur intern", "public_reason": "Geplante Arbeiten"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["operator_note"] == "Nur intern"
    assert body["user_id"] is None
    assert ops == [(server.id, "stop")]
    db.expire_all()
    server = db.get(Server, server.id)
    assert json.loads(server.guardian_maintenance_json)["reason"] == "maintenance"


def test_operator_server_maintenance_requires_operator_permission(
    db: Session, client: TestClient, user_cookies: dict
) -> None:
    server = _server(db)
    res = client.post(
        f"/api/monitoring/operator/maintenance/servers/{server.id}/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert res.status_code == 403


# ── Betreiber: Node ─────────────────────────────────────────────────────────


def test_node_maintenance_shutdown_blocks_placement_and_protects_heartbeat(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    node = _node(db)
    server = _server(db, node=node)
    res = client.post(
        f"/api/monitoring/operator/maintenance/nodes/{node.id}/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"shutdown_servers": True, "operator_note": "RAM-Tausch"},
    )
    assert res.status_code == 200, res.text
    db.expire_all()
    node = db.get(Node, node.id)
    server = db.get(Server, server.id)
    assert node.status == "maintenance"
    assert monitoring_maintenance_service.is_node_in_maintenance(db, node.id)
    assert monitoring_maintenance_service.is_server_in_maintenance(db, server.id)
    assert json.loads(server.guardian_maintenance_json)["reason"] == "node_maintenance"
    assert ops == [(server.id, "stop")]

    placement = evaluate_node_capacity(db, node, ram_mb=1024)
    assert placement.fits is False
    assert placement.reason == "node_offline"
    candidates, reason = find_candidate_nodes(db, ram_mb=512, shop_only=True)
    assert candidates == []
    assert reason == "node_offline"

    snapshot = monitoring_maintenance_service.public_status_snapshot(db)
    assert any(item["node_id"] == node.id for item in snapshot["nodes_in_maintenance"])

    class _SessionProxy:
        def __init__(self, inner: Session) -> None:
            self._inner = inner

        def close(self) -> None:
            return None

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

    with patch.object(scheduler_service, "SessionLocal", return_value=_SessionProxy(db)):
        scheduler_service._apply_node_heartbeat_outcomes_sync(
            [(node.id, datetime.now(timezone.utc), False, None)]
        )
    db.expire_all()
    assert db.get(Node, node.id).status == "maintenance"

    res = client.post(
        f"/api/monitoring/operator/maintenance/nodes/{node.id}/end",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"restart_servers": True},
    )
    assert res.status_code == 200
    db.expire_all()
    node = db.get(Node, node.id)
    server = db.get(Server, server.id)
    assert node.status == "unknown"
    assert server.guardian_maintenance_json is None
    assert ops[-1] == (server.id, "start")
    assert not monitoring_maintenance_service.is_node_in_maintenance(db, node.id)


def test_node_maintenance_without_shutdown_leaves_servers_running(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    node = _node(db)
    server = _server(db, node=node)
    monitoring_maintenance_service.start_node_maintenance(
        db, node=node, user=regular_user, shutdown_servers=False
    )
    db.expire_all()
    server = db.get(Server, server.id)
    assert ops == []
    assert server.status == "running"
    assert json.loads(server.guardian_maintenance_json)["reason"] == "node_maintenance"
    monitoring_maintenance_service.end_window_by_id(db, db.query(
        monitoring_maintenance_service.MonitoringMaintenanceWindow
    ).filter_by(scope="node", node_id=node.id).one().id)
    db.expire_all()
    assert db.get(Server, server.id).guardian_maintenance_json is None
    assert ops == []


# ── Betreiber: Komponente ───────────────────────────────────────────────────


def test_component_maintenance_badge_and_overview(
    db: Session, client: TestClient, owner_cookies: dict
) -> None:
    res = client.post(
        "/api/monitoring/operator/maintenance/components/shop/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"public_reason": "Shop aktualisieren"},
    )
    assert res.status_code == 200
    assert monitoring_maintenance_service.is_component_in_maintenance(db, "shop")
    snapshot = monitoring_maintenance_service.public_status_snapshot(db)
    assert snapshot["component_badges"]["shop"] is not None
    assert snapshot["component_badges"]["search"] is None
    overview = client.get(
        "/api/monitoring/operator/maintenance", cookies=owner_cookies
    ).json()
    shop = next(item for item in overview["components"] if item["key"] == "shop")
    assert shop["maintenance"] is True
    assert shop["window"]["public_reason"] == "Shop aktualisieren"
    assert "operator_note" in shop["window"]

    res = client.post(
        "/api/monitoring/operator/maintenance/components/shop/end",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200
    assert not monitoring_maintenance_service.is_component_in_maintenance(db, "shop")

    res = client.post(
        "/api/monitoring/operator/maintenance/components/unbekannt/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 400


# ── Betreiber: Panel-Wartung ────────────────────────────────────────────────


def test_panel_maintenance_drain_503_retry_after_and_operator_bypass(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    user_cookies: dict,
) -> None:
    ends_at = datetime.now(timezone.utc) + timedelta(seconds=120)
    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"public_reason": "Systemupdate", "ends_at": ends_at.isoformat()},
    )
    assert res.status_code == 200, res.text
    drain = drain_service.read_drain_state()
    assert drain is not None
    assert drain["reason"] == "panel_maintenance"
    assert monitoring_maintenance_service.is_panel_in_maintenance(db)
    snapshot = monitoring_maintenance_service.public_status_snapshot(db)
    assert snapshot["panel"]["active"] is True
    assert 1 <= snapshot["panel"]["retry_after_seconds"] <= 120
    db.commit()

    blocked_api = client.get("/api/settings/public", cookies=user_cookies)
    assert blocked_api.status_code == 503
    assert int(blocked_api.headers["Retry-After"]) >= 1
    detail = blocked_api.json()["detail"]
    assert detail["code"] == "panel_maintenance"
    assert detail["retry_after_seconds"] >= 1

    spa_shell = client.get("/", cookies=user_cookies)
    assert spa_shell.status_code != 503
    assert "msm-wartungsseite" not in spa_shell.text

    public_status = client.get("/api/monitoring/maintenance/public")
    assert public_status.status_code == 200
    assert public_status.json()["panel"]["active"] is True

    operator_ok = client.get("/api/settings/public", cookies=owner_cookies)
    assert operator_ok.status_code == 200
    token = lies_zugangstoken(owner_cookies)
    bearer_ok = client.get(
        "/api/settings/public", headers={"Authorization": f"Bearer {token}"}
    )
    assert bearer_ok.status_code == 200

    # Scheduler erneuert einen abgelaufenen/fehlenden Drain waehrend der Wartung.
    drain_service.disable_drain()
    result = monitoring_maintenance_service.process_due_maintenance_windows(db)
    assert result["panel_renewed"] is True
    assert drain_service.read_drain_state()["reason"] == "panel_maintenance"

    res = client.post(
        "/api/monitoring/operator/maintenance/panel/end",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200
    assert drain_service.read_drain_state() is None
    assert not monitoring_maintenance_service.is_panel_in_maintenance(db)
    assert client.get("/api/settings/public", cookies=user_cookies).status_code == 200


def test_panel_maintenance_api_and_page_tragen_branding_und_oeffentlichen_grund(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    user_cookies: dict,
) -> None:
    PanelSettingsService.set("brand_name", "CloudCraft Hosting", db=db)
    PanelSettingsService.set("brand_tagline", "Server mit Ruhe", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()
    try:
        ends_at = datetime.now(timezone.utc) + timedelta(seconds=120)
        res = client.post(
            "/api/monitoring/operator/maintenance/panel/start",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={
                "title": "Systemupdate",
                "public_reason": "Datenbank wird aktualisiert",
                "ends_at": ends_at.isoformat(),
            },
        )
        assert res.status_code == 200, res.text
        db.commit()

        blocked_api = client.get("/api/settings/public", cookies=user_cookies)
        assert blocked_api.status_code == 503
        detail = blocked_api.json()["detail"]
        assert detail["code"] == "panel_maintenance"
        assert detail["title"] == "Systemupdate"
        assert detail["public_reason"] == "Datenbank wird aktualisiert"
        assert detail["ends_at"] is not None
        assert detail["branding"]["name"] == "CloudCraft Hosting"
        assert detail["branding"]["tagline"] == "Server mit Ruhe"

        # Die SPA-Shell bleibt frei; die HTML-Wartungsseite erscheint nur bei
        # tatsaechlich gesperrten Routen.
        spa_shell = client.get("/", cookies=user_cookies)
        assert spa_shell.status_code != 503
        assert "msm-wartungsseite" not in spa_shell.text

        # Das Marken-Logo bleibt fuer die Wartungsseite erreichbar.
        logo = client.get("/api/settings/public/branding/logo/default", cookies=user_cookies)
        assert logo.status_code != 503
        default_logo = client.get("/logo.png", cookies=user_cookies)
        assert default_logo.status_code != 503

        res = client.post(
            "/api/monitoring/operator/maintenance/panel/end",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert res.status_code == 200
    finally:
        PanelSettingsService.set("brand_name", "", db=db)
        PanelSettingsService.set("brand_tagline", "", db=db)
        db.commit()
        PanelSettingsService.invalidate_cache()


def test_panel_maintenance_traegt_cors_kopf_fuer_erlaubte_origin(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    allowed_origin = "https://msm.mauntingstudios.de"
    monkeypatch.setattr(
        config.settings, "cors_allowed_origins", allowed_origin, raising=False
    )
    ends_at = datetime.now(timezone.utc) + timedelta(seconds=120)
    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"public_reason": "Systemupdate", "ends_at": ends_at.isoformat()},
    )
    assert res.status_code == 200, res.text
    db.commit()
    try:
        api = client.get(
            "/api/settings/public",
            cookies=user_cookies,
            headers={"Origin": allowed_origin},
        )
        assert api.status_code == 503
        assert api.headers["access-control-allow-origin"] == allowed_origin
        assert api.headers["access-control-allow-credentials"] == "true"
        assert "origin" in api.headers["vary"].lower()
        assert "retry-after" in api.headers["access-control-expose-headers"].lower()

        page = client.get("/", cookies=user_cookies, headers={"Origin": allowed_origin})
        assert page.status_code != 503
        assert "msm-wartungsseite" not in page.text

        denied = client.get(
            "/api/settings/public",
            cookies=user_cookies,
            headers={"Origin": "https://evil.example"},
        )
        assert denied.status_code == 503
        assert "access-control-allow-origin" not in denied.headers
        assert "origin" in denied.headers["vary"].lower()

        preflight = client.options(
            "/api/settings/public",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "http://localhost:3000"
    finally:
        ended = client.post(
            "/api/monitoring/operator/maintenance/panel/end",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert ended.status_code == 200


def test_panel_maintenance_blocks_websockets_for_non_operators(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    user_cookies: dict,
) -> None:
    ends_at = datetime.now(timezone.utc) + timedelta(seconds=120)
    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"public_reason": "Systemupdate", "ends_at": ends_at.isoformat()},
    )
    assert res.status_code == 200, res.text
    db.commit()

    user_token = lies_zugangstoken(user_cookies)

    # Nicht-Kern-WebSockets (Events/Messenger) laufen waehrend der Wartung durch.
    with client.websocket_connect(
        "/api/events/ws", subprotocols=["msm.bearer", user_token]
    ) as ws:
        assert ws.receive_json()["type"] == "ready"

    # Panel-Kern-WebSockets werden fuer Nicht-Betreiber mit 1013 abgelehnt.
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(
            "/api/servers/1/console/ws", subprotocols=["msm.bearer", user_token]
        ) as ws:
            ws.receive_json()
    assert exc_info.value.code == 1013

    owner_token = lies_zugangstoken(owner_cookies)
    with client.websocket_connect(
        "/api/events/ws", subprotocols=["msm.bearer", owner_token]
    ) as ws:
        assert ws.receive_json()["type"] == "ready"

    res = client.post(
        "/api/monitoring/operator/maintenance/panel/end",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200
    db.commit()
    with client.websocket_connect(
        "/api/events/ws", subprotocols=["msm.bearer", user_token]
    ) as ws:
        assert ws.receive_json()["type"] == "ready"


def test_panel_maintenance_sperrt_nur_den_panel_kern_und_laesst_module_frei(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    user_cookies: dict,
) -> None:
    # Start ohne Enddatum ist erlaubt und bleibt in der Statusantwort null.
    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"public_reason": "Systemupdate"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["ends_at"] is None
    db.commit()
    snapshot = monitoring_maintenance_service.public_status_snapshot(db)
    assert snapshot["panel"]["active"] is True
    assert snapshot["panel"]["ends_at"] is None

    try:
        core = client.get("/api/settings/public", cookies=user_cookies)
        assert core.status_code == 503
        assert core.json()["detail"]["code"] == "panel_maintenance"

        for path in (
            "/api/vault/salt",
            "/api/social/friends",
            "/api/notes/status",
            "/api/calendar/status",
            "/api/ai/usage/me",
        ):
            response = client.get(path, cookies=user_cookies)
            assert "panel_maintenance" not in response.text, path
            assert response.status_code != 503, (path, response.status_code)

        webhook = client.post("/api/shop/stripe/webhook", json={})
        assert "panel_maintenance" not in webhook.text
        assert webhook.status_code in (400, 503)

        shell = client.get("/", cookies=user_cookies)
        assert shell.status_code != 503
        assert "msm-wartungsseite" not in shell.text
    finally:
        ended = client.post(
            "/api/monitoring/operator/maintenance/panel/end",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert ended.status_code == 200, ended.text


def test_panel_maintenance_laesst_spa_shell_mit_200_durch(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    user_cookies: dict,
) -> None:
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse

    from middleware.panel_maintenance import PanelMaintenanceMiddleware

    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200, res.text
    db.commit()

    mini = FastAPI()
    mini.add_middleware(PanelMaintenanceMiddleware)

    @mini.get("/")
    def _index() -> HTMLResponse:
        return HTMLResponse("<html>MSM</html>")

    @mini.get("/index.html")
    def _index_html() -> HTMLResponse:
        return HTMLResponse("<html>MSM</html>")

    @mini.get("/api/settings/public")
    def _locked_settings() -> dict:
        return {"ok": True}

    try:
        with TestClient(mini) as shell_client:
            assert shell_client.get("/", cookies=user_cookies).status_code == 200
            assert shell_client.get("/index.html", cookies=user_cookies).status_code == 200
            locked = shell_client.get("/api/settings/public", cookies=user_cookies)
            assert locked.status_code == 503
            assert locked.json()["detail"]["code"] == "panel_maintenance"
    finally:
        ended = client.post(
            "/api/monitoring/operator/maintenance/panel/end",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert ended.status_code == 200, ended.text


def test_panel_maintenance_ungueltiges_oder_abgelaufenes_token_gibt_401(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    regular_user: User,
) -> None:
    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200, res.text
    db.commit()
    try:
        invalid = client.get(
            "/api/settings/public", headers={"Authorization": "Bearer kaputt"}
        )
        assert invalid.status_code == 401
        assert invalid.json()["detail"]["code"] == "maintenance_token_invalid"

        expired_token = AuthService.create_access_token(
            {"user_id": regular_user.id, "jti": "expired-jti"},
            expires_delta=timedelta(seconds=-5),
        )
        expired = client.get(
            "/api/settings/public",
            headers={"Authorization": f"Bearer {expired_token}"},
        )
        assert expired.status_code == 401
        assert expired.json()["detail"]["code"] == "maintenance_token_invalid"

        anonymous = client.get("/api/settings/public")
        assert anonymous.status_code == 503
        assert anonymous.json()["detail"]["code"] == "panel_maintenance"
    finally:
        ended = client.post(
            "/api/monitoring/operator/maintenance/panel/end",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert ended.status_code == 200, ended.text


def test_panel_maintenance_access_laesst_waehrend_wartung_durch(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
) -> None:
    from tests.conftest import native_cookies_for

    access_user = AuthService.create_user(
        db, "maint-access", "maint-access@test.de", "AccessPass123!"
    )
    access_user.email_verified = True
    db.commit()
    _grant_global(db, access_user, "panel.maintenance.access")
    access_cookies = native_cookies_for(db, access_user)

    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200, res.text
    db.commit()
    try:
        allowed = client.get("/api/settings/public", cookies=access_cookies)
        assert allowed.status_code == 200, allowed.text
    finally:
        ended = client.post(
            "/api/monitoring/operator/maintenance/panel/end",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert ended.status_code == 200, ended.text


def test_panel_maintenance_ende_geht_auch_bei_ausgeschaltetem_betreiber_monitoring(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
) -> None:
    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200, res.text
    db.commit()
    _set_switch(db, "monitoring_operator_enabled", False)
    try:
        ended = client.post(
            "/api/monitoring/operator/maintenance/panel/end",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert ended.status_code == 200, ended.text
        assert ended.json()["status"] == "ended"
        assert drain_service.read_drain_state() is None
        assert not monitoring_maintenance_service.is_panel_in_maintenance(db)
    finally:
        _set_switch(db, "monitoring_operator_enabled", True)


def test_panel_maintenance_sperre_bleibt_ohne_drainflag_und_erneuert_ihn(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    user_cookies: dict,
) -> None:
    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200, res.text
    db.commit()
    try:
        drain_service.disable_drain()
        assert drain_service.read_drain_state() is None
        blocked = client.get("/api/settings/public", cookies=user_cookies)
        assert blocked.status_code == 503
        assert blocked.json()["detail"]["code"] == "panel_maintenance"
        renewed = drain_service.read_drain_state()
        assert renewed is not None
        assert renewed["reason"] == "panel_maintenance"
    finally:
        ended = client.post(
            "/api/monitoring/operator/maintenance/panel/end",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert ended.status_code == 200, ended.text


def test_panel_maintenance_unlesbare_db_blockiert_nicht_dauerhaft(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 200, res.text
    db.commit()
    try:
        def _kaputt(*_args, **_kwargs):
            raise RuntimeError("DB nicht lesbar")

        monkeypatch.setattr(
            monitoring_maintenance_service, "_load_panel_maintenance_state", _kaputt
        )
        monitoring_maintenance_service.invalidate_panel_cache()
        passed = client.get("/api/settings/public", cookies=user_cookies)
        assert passed.status_code == 200
        assert "panel_maintenance" not in passed.text
    finally:
        monkeypatch.undo()
        monitoring_maintenance_service.invalidate_panel_cache()
        ended = client.post(
            "/api/monitoring/operator/maintenance/panel/end",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={},
        )
        assert ended.status_code == 200, ended.text


def test_panel_maintenance_cache_spart_queries_und_reagiert_sofort_auf_drain_wechsel(
    db: Session,
    client: TestClient,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    fake_now = [1000.0]
    orig_load = monitoring_maintenance_service._load_panel_maintenance_state

    def _counted_load(session: Session):
        nonlocal calls
        calls += 1
        return orig_load(session)

    monkeypatch.setattr(
        monitoring_maintenance_service, "_load_panel_maintenance_state", _counted_load
    )
    from types import SimpleNamespace

    monkeypatch.setattr(
        monitoring_maintenance_service,
        "time",
        SimpleNamespace(monotonic=lambda: fake_now[0]),
    )
    monitoring_maintenance_service.invalidate_panel_cache()

    # Normalfall ohne Drain: erster Aufruf laedt einmal, Folgeaufrufe nutzen Cache
    # auch jenseits des bisherigen 2s-Intervalls (30s TTL).
    assert monitoring_maintenance_service.get_panel_maintenance_state() is None
    fake_now[0] += 5.0
    assert monitoring_maintenance_service.get_panel_maintenance_state() is None
    assert calls == 1

    # Fremder Worker aktiviert Wartungsfenster + Drain ohne lokale Cache-Invalidierung:
    # Drain-Wechsel False -> True erzwingt sofortigen DB-Abruf.
    window = monitoring_maintenance_service.MonitoringMaintenanceWindow(
        scope="panel",
        status="active",
        title="Fremd-Wartung",
        starts_at=datetime.now(timezone.utc) - timedelta(seconds=5),
    )
    db.add(window)
    db.commit()
    drain_service.enable_drain(
        reason=monitoring_maintenance_service.PANEL_MAINTENANCE_DRAIN_REASON,
        ttl_seconds=monitoring_maintenance_service.PANEL_DRAIN_TTL_SECONDS,
    )
    try:
        blocked = client.get("/api/settings/public", cookies=user_cookies)
        assert blocked.status_code == 503
        assert blocked.json()["detail"]["code"] == "panel_maintenance"
        assert calls == 2

        # Drain verschwindet, DB-Fenster bleibt aktiv: Drain-Wechsel True -> False
        # prueft DB erneut, sperrt weiter und erneuert den Drain.
        drain_service.disable_drain()
        still_blocked = client.get("/api/settings/public", cookies=user_cookies)
        assert still_blocked.status_code == 503
        assert still_blocked.json()["detail"]["code"] == "panel_maintenance"
        assert calls == 3
        renewed = drain_service.read_drain_state()
        assert renewed is not None
        assert renewed["reason"] == monitoring_maintenance_service.PANEL_MAINTENANCE_DRAIN_REASON

        # Fremder Worker beendet Wartungsfenster und entfernt Drain: kein 503,
        # kein Wiederbeleben des Drain-Flags.
        window.status = "ended"
        db.commit()
        drain_service.disable_drain()
        recovered = client.get("/api/settings/public", cookies=user_cookies)
        assert recovered.status_code == 200
        assert calls == 4
        assert drain_service.read_drain_state() is None
    finally:
        window.status = "ended"
        db.commit()
        drain_service.disable_drain()
        monitoring_maintenance_service.invalidate_panel_cache()


# ── KI-Werkzeuge ────────────────────────────────────────────────────────────


AI_KEYS = (
    "ai.chat.use",
    "ai.autonomous.use",
    "ai.maintenance.manage",
    "monitoring.operator.manage",
    "ai.voice.use",
)


def _ai_setup(
    db: Session,
    user: User,
    *,
    global_keys: tuple[str, ...] = AI_KEYS,
    server_keys: tuple[str, ...] = ("server.view", "server.maintenance.manage"),
):
    role = Role(name=f"ai-maint-{user.id}-{uuid.uuid4().hex[:6]}", description="Test", is_system=False)
    db.add(role)
    db.flush()
    for key in global_keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.commit()
    set_user_roles(db, user, [role.id])
    db.commit()
    server = _server(db)
    for key in server_keys:
        db.add(ServerPermission(user_id=user.id, server_id=server.id, permission_key=key))
    conv = AiConversation(id=str(uuid4()), user_id=user.id, server_id=None, title="Wartung")
    db.add(conv)
    db.commit()
    return server, conv


def _grant_autonomy(db: Session, user: User) -> None:
    ai_autonomy_service.set_grant(
        db,
        user=user,
        server_id=None,
        enabled=True,
        max_actions_per_hour=50,
        granted_by=user.id,
    )
    db.commit()


def test_ai_maintenance_tools_always_confirm_and_excluded_from_healing_and_tasks(
    db: Session, regular_user: User, owner_user: User
) -> None:
    assert "propose_server_maintenance" in ai_tool_registry.ALWAYS_CONFIRM_TOOLS
    assert "propose_operator_maintenance" in ai_tool_registry.ALWAYS_CONFIRM_TOOLS
    for name in ("propose_server_maintenance", "propose_operator_maintenance"):
        assert ai_tool_registry.verlangt_klick(name, {}) is True
        assert name not in ai_tool_registry.GUARDIAN_HEILUNG_TOOLS
        assert name not in ai_tool_registry.aufgaben_tools("report")
        assert name not in ai_tool_registry.aufgaben_tools("act")
        assert not ai_autonomy_service.autonomy_allows(
            db, user=regular_user, server_id=None, tool_name=name
        )
    for name in ("propose_server_maintenance", "propose_operator_maintenance"):
        assert name in ai_action_service.angebotene_werkzeuge(db, owner_user)

    server, conv = _ai_setup(db, regular_user)
    _grant_autonomy(db, regular_user)
    for autonom in (False, True):
        if not autonom:
            ai_autonomy_service.clear_grant(db, user_id=regular_user.id)
            db.commit()
        else:
            _grant_autonomy(db, regular_user)
        assert not ai_autonomy_service.autonomy_allows(
            db,
            user=regular_user,
            server_id=server.id,
            tool_name="propose_server_maintenance",
        )
        assert not ai_autonomy_service.autonomy_allows(
            db,
            user=regular_user,
            server_id=None,
            tool_name="propose_operator_maintenance",
        )
        server_prop = ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_server_maintenance",
            arguments={
                "action": "start",
                "server_id": server.id,
                "public_reason": "Wartung",
                "reason": "Server braucht ein Update.",
                "expected_effect": "Server ist kurz in Wartung.",
            },
            correlation_id=str(uuid4()),
        )
        operator_prop = ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_operator_maintenance",
            arguments={
                "action": "start",
                "scope": "component",
                "component_key": "shop",
                "reason": "Shop aktualisieren.",
                "expected_effect": "Shop zeigt Wartungs-Badge.",
            },
            correlation_id=str(uuid4()),
        )
        for prop in (server_prop, operator_prop):
            assert prop.requires_confirmation is True
            assert prop.autonomous is False
            db.refresh(prop)
            assert prop.status == "proposed"


def test_ai_maintenance_proposal_requires_both_permissions(
    db: Session, regular_user: User
) -> None:
    server, conv = _ai_setup(
        db,
        regular_user,
        global_keys=("ai.chat.use", "ai.maintenance.manage", "monitoring.operator.manage"),
        server_keys=("server.view",),
    )
    offered = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "propose_server_maintenance" not in offered
    assert "propose_operator_maintenance" in offered
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_server_maintenance",
            arguments={
                "action": "start",
                "server_id": server.id,
                "reason": "Wartung",
                "expected_effect": "Wartung",
            },
            correlation_id=str(uuid4()),
        )
    # Operator-Wartung haengt global an ai.maintenance.manage +
    # monitoring.operator.manage und ist ohne Server-Fachrecht nutzbar.
    assert "propose_operator_maintenance" in offered
    operator_prop = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_operator_maintenance",
        arguments={
            "action": "start",
            "scope": "component",
            "component_key": "shop",
            "reason": "Wartung",
            "expected_effect": "Wartung",
        },
        correlation_id=str(uuid4()),
    )
    assert operator_prop.requires_confirmation is True

    # Fachrecht allein ohne ai.maintenance.manage genuegt ebenfalls nicht.
    second = AuthService.create_user(db, "maint-second", "maint-second@test.de", "SecondPass123!")
    second.email_verified = True
    db.commit()
    server2, conv2 = _ai_setup(
        db,
        second,
        global_keys=("ai.chat.use", "monitoring.operator.manage"),
        server_keys=("server.view", "server.maintenance.manage"),
    )
    offered2 = ai_action_service.angebotene_werkzeuge(db, second)
    assert "propose_server_maintenance" not in offered2
    assert "propose_operator_maintenance" not in offered2
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=second,
            conversation=conv2,
            tool_name="propose_server_maintenance",
            arguments={
                "action": "start",
                "server_id": server2.id,
                "reason": "Wartung",
                "expected_effect": "Wartung",
            },
            correlation_id=str(uuid4()),
        )


def test_ai_maintenance_executes_confirmed_server_and_component_actions(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    server, conv = _ai_setup(db, regular_user)
    _grant_autonomy(db, regular_user)

    start_prop = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_server_maintenance",
        arguments={
            "action": "start",
            "server_id": server.id,
            "public_reason": "KI-Wartung",
            "reason": "Wartung nötig.",
            "expected_effect": "Server wird gestoppt.",
        },
        correlation_id=str(uuid4()),
    )
    db.commit()
    start_prop, token = ai_proposal_service.confirm_proposal(
        db, proposal_id=start_prop.id, user=regular_user
    )
    finished, result = ai_proposal_service.execute_proposal(
        db, proposal_id=start_prop.id, user=regular_user, confirmation_token=token
    )
    assert finished.status == "succeeded"
    assert result["action"] == "start"
    assert ops == [(server.id, "stop")]
    db.expire_all()
    assert monitoring_maintenance_service.is_server_in_maintenance(db, server.id)

    end_prop = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_server_maintenance",
        arguments={
            "action": "end",
            "server_id": server.id,
            "restart": True,
            "reason": "Wartung fertig.",
            "expected_effect": "Server startet wieder.",
        },
        correlation_id=str(uuid4()),
    )
    db.commit()
    end_prop, token = ai_proposal_service.confirm_proposal(
        db, proposal_id=end_prop.id, user=regular_user
    )
    finished, result = ai_proposal_service.execute_proposal(
        db, proposal_id=end_prop.id, user=regular_user, confirmation_token=token
    )
    assert finished.status == "succeeded"
    assert result["action"] == "end"
    assert ops[-1] == (server.id, "start")

    # Betreiber-Werkzeug (global) startet und beendet eine Komponente.
    start_op = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_operator_maintenance",
        arguments={
            "action": "start",
            "scope": "component",
            "component_key": "shop",
            "operator_note": "KI-Betreiber",
            "reason": "Shop-Wartung.",
            "expected_effect": "Shop in Wartung.",
        },
        correlation_id=str(uuid4()),
    )
    db.commit()
    start_op, token = ai_proposal_service.confirm_proposal(
        db, proposal_id=start_op.id, user=regular_user
    )
    finished, result = ai_proposal_service.execute_proposal(
        db, proposal_id=start_op.id, user=regular_user, confirmation_token=token
    )
    assert finished.status == "succeeded"
    assert result["scope"] == "component"
    assert monitoring_maintenance_service.is_component_in_maintenance(db, "shop")

    end_op = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_operator_maintenance",
        arguments={
            "action": "end",
            "scope": "component",
            "component_key": "shop",
            "reason": "Shop fertig.",
            "expected_effect": "Shop wieder normal.",
        },
        correlation_id=str(uuid4()),
    )
    db.commit()
    end_op, token = ai_proposal_service.confirm_proposal(
        db, proposal_id=end_op.id, user=regular_user
    )
    finished, result = ai_proposal_service.execute_proposal(
        db, proposal_id=end_op.id, user=regular_user, confirmation_token=token
    )
    assert finished.status == "succeeded"
    assert not monitoring_maintenance_service.is_component_in_maintenance(db, "shop")


def test_ai_maintenance_is_refused_in_guardian_healing_and_scheduled_tasks(
    db: Session, regular_user: User
) -> None:
    server, conv = _ai_setup(db, regular_user)
    guardian = GuardianKontext(
        server_id=server.id,
        incident_id=1,
        incident_created_at=datetime.now(timezone.utc),
    )
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_server_maintenance",
            arguments={
                "action": "start",
                "server_id": server.id,
                "reason": "Wartung",
                "expected_effect": "Wartung",
            },
            correlation_id=str(uuid4()),
            guardian=guardian,
        )
    aufgabe = AufgabenKontext(task_id="task-1", kind="act", channel="notes", title="Wartung")
    for name, args in (
        (
            "propose_server_maintenance",
            {"action": "start", "server_id": server.id},
        ),
        (
            "propose_operator_maintenance",
            {"action": "start", "scope": "panel"},
        ),
    ):
        with pytest.raises(AiActionValidationError):
            ai_proposal_service.create_proposal(
                db,
                user=regular_user,
                conversation=conv,
                tool_name=name,
                arguments={**args, "reason": "Wartung", "expected_effect": "Wartung"},
                correlation_id=str(uuid4()),
                aufgabe=aufgabe,
            )


def test_ai_maintenance_offered_in_voice_and_needs_click_even_with_autonomy(
    db: Session, regular_user: User
) -> None:
    server, conv = _ai_setup(db, regular_user)
    _grant_autonomy(db, regular_user)
    offered = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert {"propose_server_maintenance", "propose_operator_maintenance"} <= offered
    from services.ai_voice.realtime_session import REALTIME_SCHWER

    assert "propose_server_maintenance" not in REALTIME_SCHWER
    assert "propose_operator_maintenance" not in REALTIME_SCHWER

    db.commit()
    karte = voice_interactions.freigabe_einholen(
        regular_user.id,
        ProviderToolCall(
            id="ruf-maint",
            name="propose_server_maintenance",
            arguments={
                "action": "start",
                "server_id": server.id,
                "reason": "Wartung",
                "expected_effect": "Wartung",
            },
        ),
        conversation_id=conv.id,
    )
    assert karte is not None
    wert, fehler, _anzeige, vorschlaege = karte
    assert fehler is None
    assert wert["status"] == "needs_confirmation"
    assert [v["tool_name"] for v in vorschlaege] == ["propose_server_maintenance"]
    assert vorschlaege[0]["requires_confirmation"] is True
    assert vorschlaege[0]["autonomous"] is False
    assert wert["hinweis"] == voice_interactions.KLICK_NOETIG


# ── Nachschliff P2: Schalter, Audit, geplante Node-Wartung, Betreiberziele ──


def test_maintenance_actions_write_audit_log(
    db: Session,
    client: TestClient,
    regular_user: User,
    user_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_lifecycle(monkeypatch)
    server = _server(db)
    _allow_server(db, regular_user, server, "server.view", "server.maintenance.manage")

    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"title": "Audit-Start"},
    )
    assert res.status_code == 200, res.text
    start_window = res.json()
    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/end",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"restart": True},
    )
    assert res.status_code == 200, res.text

    starts_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/schedule",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"starts_at": starts_at.isoformat(), "title": "Audit-Plan"},
    )
    assert res.status_code == 200, res.text
    scheduled_window = res.json()
    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/end",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "cancelled"

    rows = (
        db.query(AuditLog)
        .filter(AuditLog.target_type == "monitoring_maintenance_window")
        .order_by(AuditLog.id.asc())
        .all()
    )
    assert [row.action for row in rows] == [
        "monitoring.maintenance.start",
        "monitoring.maintenance.end",
        "monitoring.maintenance.schedule",
        "monitoring.maintenance.cancel",
    ]
    assert all(row.user_id == regular_user.id for row in rows)
    assert all(row.origin == "direct" for row in rows)
    assert [row.target_id for row in rows] == [
        str(start_window["id"]),
        str(start_window["id"]),
        str(scheduled_window["id"]),
        str(scheduled_window["id"]),
    ]
    assert json.loads(rows[0].details)["scope"] == "server"
    assert json.loads(rows[0].details)["operator"] is False
    assert json.loads(rows[1].details)["restart"] is True


def test_maintenance_switches_gate_management_routes_ai_tools_and_proposals(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
) -> None:
    server, conv = _ai_setup(db, regular_user)
    _set_switch(db, "monitoring_customer_enabled", False)

    assert client.get(
        f"/api/monitoring/servers/{server.id}/maintenance", cookies=user_cookies
    ).status_code == 404
    res = client.post(
        f"/api/monitoring/servers/{server.id}/maintenance/end",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={},
    )
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "monitoring_customer_disabled"
    assert client.get("/api/monitoring/status-page", cookies=owner_cookies).status_code == 404
    assert client.get(
        "/api/monitoring/alert-channels?scope=customer", cookies=owner_cookies
    ).status_code == 404

    offered = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "propose_server_maintenance" not in offered
    assert "propose_operator_maintenance" in offered
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_server_maintenance",
            arguments={
                "action": "start",
                "server_id": server.id,
                "reason": "Wartung",
                "expected_effect": "Wartung",
            },
            correlation_id=str(uuid4()),
        )
    with pytest.raises(AiActionValidationError):
        maintenance_proposals.propose_server_maintenance_payload(
            db, server, {"action": "start", "reason": "Wartung", "expected_effect": "Wartung"}
        )

    _set_switch(db, "monitoring_operator_enabled", False)
    assert client.get(
        "/api/monitoring/operator/status-page", cookies=owner_cookies
    ).status_code == 404
    assert client.get(
        "/api/monitoring/operator/maintenance", cookies=owner_cookies
    ).status_code == 404
    res = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={},
    )
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "monitoring_operator_disabled"
    offered = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "propose_operator_maintenance" not in offered
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_operator_maintenance",
            arguments={
                "action": "start",
                "scope": "panel",
                "reason": "Wartung",
                "expected_effect": "Wartung",
            },
            correlation_id=str(uuid4()),
        )
    with pytest.raises(AiActionValidationError):
        maintenance_proposals.propose_operator_maintenance_payload(
            db, regular_user, {"action": "start", "scope": "panel", "reason": "x", "expected_effect": "y"}
        )


def test_operator_overview_lists_servers_and_nodes_without_nodes_read(
    db: Session, client: TestClient
) -> None:
    server = _server(db, name="Ziel-Server")
    node = _node(db)
    server.node_id = node.id
    db.commit()
    viewer = AuthService.create_user(db, "maint-viewer", "maint-viewer@test.de", "ViewerPass123!")
    viewer.email_verified = True
    db.commit()
    _grant_global(db, viewer, "monitoring.operator.manage")
    from tests.conftest import native_cookies_for

    cookies = native_cookies_for(db, viewer)
    res = client.get("/api/monitoring/operator/maintenance", cookies=cookies)
    assert res.status_code == 200, res.text
    body = res.json()
    assert any(
        item["id"] == server.id
        and item["name"] == "Ziel-Server"
        and item["status"] == "running"
        and item["node_id"] == node.id
        for item in body["servers"]
    )
    assert any(
        item["id"] == node.id and item["name"] == node.name and item["status"] == "online"
        for item in body["nodes"]
    )
    assert client.get("/api/nodes", cookies=cookies).status_code == 403


def test_scheduled_node_maintenance_stops_and_restarts_servers(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    node = _node(db)
    server = _server(db, node=node)
    starts_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    ends_at = starts_at + timedelta(minutes=30)

    window = monitoring_maintenance_service.schedule_node_maintenance(
        db,
        node=node,
        user=regular_user,
        starts_at=starts_at,
        ends_at=ends_at,
        shutdown_servers=True,
        restart_on_end=True,
    )
    assert window.status == "scheduled"
    assert ops == []

    result = monitoring_maintenance_service.process_due_maintenance_windows(
        db, now=starts_at + timedelta(seconds=1)
    )
    assert result["activated"] == 1
    assert ops == [(server.id, "stop")]

    result = monitoring_maintenance_service.process_due_maintenance_windows(
        db, now=ends_at + timedelta(seconds=1)
    )
    assert result["ended"] == 1
    db.expire_all()
    assert db.get(Node, node.id).status == "unknown"
    assert db.get(Server, server.id).guardian_maintenance_json is None
    assert ops == [(server.id, "stop"), (server.id, "start")]


def test_ai_maintenance_writes_audit_with_ai_origin(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops = _fake_lifecycle(monkeypatch)
    server, conv = _ai_setup(db, regular_user)
    _grant_autonomy(db, regular_user)

    start_prop = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_server_maintenance",
        arguments={
            "action": "start",
            "server_id": server.id,
            "reason": "KI-Wartung.",
            "expected_effect": "Server wird gestoppt.",
        },
        correlation_id=str(uuid4()),
    )
    db.commit()
    start_prop, token = ai_proposal_service.confirm_proposal(
        db, proposal_id=start_prop.id, user=regular_user
    )
    finished, _ = ai_proposal_service.execute_proposal(
        db, proposal_id=start_prop.id, user=regular_user, confirmation_token=token
    )
    assert finished.status == "succeeded"

    end_prop = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_server_maintenance",
        arguments={
            "action": "end",
            "server_id": server.id,
            "restart": True,
            "reason": "KI-Wartung fertig.",
            "expected_effect": "Server startet wieder.",
        },
        correlation_id=str(uuid4()),
    )
    db.commit()
    end_prop, token = ai_proposal_service.confirm_proposal(
        db, proposal_id=end_prop.id, user=regular_user
    )
    finished, _ = ai_proposal_service.execute_proposal(
        db, proposal_id=end_prop.id, user=regular_user, confirmation_token=token
    )
    assert finished.status == "succeeded"
    assert ops == [(server.id, "stop"), (server.id, "start")]

    rows = (
        db.query(AuditLog)
        .filter(AuditLog.action.like("monitoring.maintenance.%"))
        .order_by(AuditLog.id.asc())
        .all()
    )
    assert [row.action for row in rows] == [
        "monitoring.maintenance.start",
        "monitoring.maintenance.end",
    ]
    assert all(row.origin == "ai" for row in rows)
    assert all(row.user_id == regular_user.id for row in rows)
    assert all(row.target_type == "monitoring_maintenance_window" for row in rows)


def test_ai_panel_maintenance_end_with_switch_off_and_panel_access_right(
    db: Session, owner_user: User
) -> None:
    """Gap 2: Panel-Ende bei Schalter aus erlaubt; panel.maintenance.access darf lesen/beenden, nicht starten."""
    panel_user = AuthService.create_user(
        db, "maint-panel-access", "maint-panel-access@test.de", "PanelAccess123!"
    )
    panel_user.email_verified = True
    no_right_user = AuthService.create_user(
        db, "maint-no-right", "maint-no-right@test.de", "NoRight123!"
    )
    no_right_user.email_verified = True
    db.commit()

    # panel.maintenance.access + ai.maintenance.manage (OHNE monitoring.operator.manage)
    _grant_global(db, panel_user, "ai.chat.use", "ai.maintenance.manage", "panel.maintenance.access", "ai.autonomous.use")
    _grant_autonomy(db, panel_user)

    # nur ai.chat.use + ai.maintenance.manage (OHNE Fachrecht)
    _grant_global(db, no_right_user, "ai.chat.use", "ai.maintenance.manage")

    owner_conv = AiConversation(id=str(uuid4()), user_id=owner_user.id, server_id=None, title="Owner")
    panel_conv = AiConversation(id=str(uuid4()), user_id=panel_user.id, server_id=None, title="Panel")
    no_right_conv = AiConversation(id=str(uuid4()), user_id=no_right_user.id, server_id=None, title="NoRight")
    db.add_all([owner_conv, panel_conv, no_right_conv])
    db.commit()

    # Owner startet Panel-Wartung (auch ohne ends_at erlaubt)
    start_prop = ai_proposal_service.create_proposal(
        db,
        user=owner_user,
        conversation=owner_conv,
        tool_name="propose_operator_maintenance",
        arguments={
            "action": "start",
            "scope": "panel",
            "operator_note": "Geheime Betreiber-Notiz",
            "reason": "Panel-Update",
            "expected_effect": "Panel-Kern in Wartung",
        },
        correlation_id=str(uuid4()),
    )
    assert start_prop.requires_confirmation is True
    assert start_prop.autonomous is False
    _, token = ai_proposal_service.confirm_proposal(db, proposal_id=start_prop.id, user=owner_user)
    finished, res = ai_proposal_service.execute_proposal(
        db, proposal_id=start_prop.id, user=owner_user, confirmation_token=token
    )
    assert finished.status == "succeeded"
    panel_window_id = res["window_id"]

    # Komponente starten, um Scope-Spoofing zu testen
    comp_win = monitoring_maintenance_service.start_component_maintenance(
        db, component_key="shop", user=owner_user, operator_note="Nur fuer Operatoren"
    )

    # Betreiber-Monitoring abschalten
    _set_switch(db, "monitoring_operator_enabled", False)
    try:
        # Start bei Schalter aus abgelehnt (auch fuer Owner)
        with pytest.raises(AiActionValidationError, match="deaktiviert"):
            ai_proposal_service.create_proposal(
                db,
                user=owner_user,
                conversation=owner_conv,
                tool_name="propose_operator_maintenance",
                arguments={
                    "action": "start",
                    "scope": "panel",
                    "reason": "Sollte blockiert sein",
                    "expected_effect": "Kein Start",
                },
                correlation_id=str(uuid4()),
            )

        # panel.maintenance.access darf nicht starten (auch wenn Schalter an waere)
        _set_switch(db, "monitoring_operator_enabled", True)
        with pytest.raises(AiActionValidationError):
            ai_proposal_service.create_proposal(
                db,
                user=panel_user,
                conversation=panel_conv,
                tool_name="propose_operator_maintenance",
                arguments={
                    "action": "start",
                    "scope": "panel",
                    "reason": "Kein Startrecht",
                    "expected_effect": "Blockiert",
                },
                correlation_id=str(uuid4()),
            )
        # Scope-Spoofing: fremde Komponenten-window_id ueber scope=panel verweigert
        with pytest.raises(AiActionValidationError):
            ai_proposal_service.create_proposal(
                db,
                user=panel_user,
                conversation=panel_conv,
                tool_name="propose_operator_maintenance",
                arguments={
                    "action": "end",
                    "scope": "panel",
                    "window_id": comp_win.id,
                    "reason": "Spoofing",
                    "expected_effect": "Blockiert",
                },
                correlation_id=str(uuid4()),
            )
        _set_switch(db, "monitoring_operator_enabled", False)

        # Ohne Fachrecht darf auch bei Schalter aus nicht beendet werden
        assert "propose_operator_maintenance" not in ai_action_service.angebotene_werkzeuge(
            db, no_right_user
        )
        with pytest.raises(AiActionValidationError):
            ai_proposal_service.create_proposal(
                db,
                user=no_right_user,
                conversation=no_right_conv,
                tool_name="propose_operator_maintenance",
                arguments={
                    "action": "end",
                    "scope": "panel",
                    "reason": "Kein Recht",
                    "expected_effect": "Blockiert",
                },
                correlation_id=str(uuid4()),
            )

        # panel.maintenance.access sieht NUR Panel-Fenster, OHNE operator_note
        assert "propose_operator_maintenance" in ai_action_service.angebotene_werkzeuge(
            db, panel_user
        )
        assert "read_maintenance_windows" in ai_action_service.angebotene_werkzeuge(
            db, panel_user
        )
        read_res = ai_action_service.execute_read_tool(
            db, user=panel_user, tool_name="read_maintenance_windows", arguments={}
        )
        assert read_res["panel_maintenance_active"] is True
        assert read_res["recurrence_supported"] is False
        assert [w["id"] for w in read_res["windows"]] == [panel_window_id]
        assert "operator_note" not in read_res["windows"][0]
        with pytest.raises(AiActionValidationError):
            ai_action_service.execute_read_tool(
                db,
                user=panel_user,
                tool_name="read_maintenance_windows",
                arguments={"scope": "component"},
            )

        # panel.maintenance.access darf Panel-Wartung bei Schalter aus beenden (mit Bestaetigung trotz Autonomie!)
        end_prop = ai_proposal_service.create_proposal(
            db,
            user=panel_user,
            conversation=panel_conv,
            tool_name="propose_operator_maintenance",
            arguments={
                "action": "end",
                "scope": "panel",
                "reason": "Panel-Wartung fertig",
                "expected_effect": "Panel wieder frei",
            },
            correlation_id=str(uuid4()),
        )
        assert end_prop.requires_confirmation is True
        assert end_prop.autonomous is False
        _, end_token = ai_proposal_service.confirm_proposal(
            db, proposal_id=end_prop.id, user=panel_user
        )
        ended, _ = ai_proposal_service.execute_proposal(
            db, proposal_id=end_prop.id, user=panel_user, confirmation_token=end_token
        )
        assert ended.status == "succeeded"
        assert not monitoring_maintenance_service.is_panel_in_maintenance(db)

        # Owner darf bei Schalter aus ebenfalls Panel-Wartung beenden
        _set_switch(db, "monitoring_operator_enabled", True)
        monitoring_maintenance_service.start_panel_maintenance(db, user=owner_user)
        _set_switch(db, "monitoring_operator_enabled", False)
        owner_end = ai_proposal_service.create_proposal(
            db,
            user=owner_user,
            conversation=owner_conv,
            tool_name="propose_operator_maintenance",
            arguments={
                "action": "end",
                "scope": "panel",
                "reason": "Owner beendet",
                "expected_effect": "Panel frei",
            },
            correlation_id=str(uuid4()),
        )
        _, owner_tok = ai_proposal_service.confirm_proposal(
            db, proposal_id=owner_end.id, user=owner_user
        )
        owner_done, _ = ai_proposal_service.execute_proposal(
            db, proposal_id=owner_end.id, user=owner_user, confirmation_token=owner_tok
        )
        assert owner_done.status == "succeeded"
    finally:
        _set_switch(db, "monitoring_operator_enabled", True)


def test_ai_maintenance_schedule_cancel_and_validation(
    db: Session, regular_user: User
) -> None:
    """Gap 3: Planen, Abbrechen, Lesen, Vorschau mit starts_at/action und Validierungen."""
    node = _node(db)
    server, conv = _ai_setup(db, regular_user)
    _grant_autonomy(db, regular_user)
    other = AuthService.create_user(db, "maint-cancel-other", "maint-cancel-other@test.de", "OtherPass123!")
    other.email_verified = True
    db.commit()
    other_conv = AiConversation(id=str(uuid4()), user_id=other.id, server_id=None, title="Other")
    db.add(other_conv)
    db.commit()

    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    future_start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    future_end = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat().replace("+00:00", "Z")
    before_start = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat().replace("+00:00", "Z")

    # Negativ: starts_at in der Vergangenheit
    with pytest.raises(AiActionValidationError, match="Zukunft"):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_operator_maintenance",
            arguments={
                "action": "schedule",
                "scope": "node",
                "node_id": node.id,
                "starts_at": past,
                "reason": "Vergangenheit",
                "expected_effect": "Abgelehnt",
            },
            correlation_id=str(uuid4()),
        )

    # Negativ: ends_at vor starts_at
    with pytest.raises(AiActionValidationError, match="nach 'starts_at'"):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_operator_maintenance",
            arguments={
                "action": "schedule",
                "scope": "panel",
                "starts_at": future_start,
                "ends_at": before_start,
                "reason": "Falscher Bereich",
                "expected_effect": "Abgelehnt",
            },
            correlation_id=str(uuid4()),
        )

    # Negativ: falscher Scope
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_operator_maintenance",
            arguments={
                "action": "schedule",
                "scope": "cluster",
                "starts_at": future_start,
                "reason": "Ungueltig",
                "expected_effect": "Abgelehnt",
            },
            correlation_id=str(uuid4()),
        )

    # Positiv: Node-Wartung planen (autonomer Modus verlangt trotzdem Bestaetigung)
    sched_prop = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_operator_maintenance",
        arguments={
            "action": "schedule",
            "scope": "node",
            "node_id": node.id,
            "starts_at": future_start,
            "ends_at": future_end,
            "title": "Kernel-Neustart",
            "reason": "Sicherheitspatch",
            "expected_effect": "Wartung geplant",
        },
        correlation_id=str(uuid4()),
    )
    assert sched_prop.requires_confirmation is True
    assert sched_prop.autonomous is False
    preview = json.loads(sched_prop.preview_json)
    assert preview["action"] == "schedule"
    assert preview["starts_at"] is not None
    assert preview["ends_at"] is not None
    _, tok = ai_proposal_service.confirm_proposal(db, proposal_id=sched_prop.id, user=regular_user)
    done, res = ai_proposal_service.execute_proposal(
        db, proposal_id=sched_prop.id, user=regular_user, confirmation_token=tok
    )
    assert done.status == "succeeded"
    assert res["status"] == "scheduled"
    win_id = res["window_id"]

    # Lesewerkzeug liefert geplantes Fenster
    listed = ai_action_service.execute_read_tool(
        db,
        user=regular_user,
        tool_name="read_maintenance_windows",
        arguments={"scope": "node", "status": "scheduled"},
    )
    assert any(w["id"] == win_id for w in listed["windows"])

    # Unberechtigter darf nicht abbrechen
    with pytest.raises(AiActionValidationError):
        ai_proposal_service.create_proposal(
            db,
            user=other,
            conversation=other_conv,
            tool_name="propose_operator_maintenance",
            arguments={
                "action": "cancel",
                "scope": "node",
                "node_id": node.id,
                "window_id": win_id,
                "reason": "Fremdabbruch",
                "expected_effect": "Blockiert",
            },
            correlation_id=str(uuid4()),
        )

    # Berechtigter darf abbrechen
    cancel_prop = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_operator_maintenance",
        arguments={
            "action": "cancel",
            "scope": "node",
            "node_id": node.id,
            "window_id": win_id,
            "reason": "Verschoben",
            "expected_effect": "Fenster abgebrochen",
        },
        correlation_id=str(uuid4()),
    )
    assert cancel_prop.requires_confirmation is True
    _, ctok = ai_proposal_service.confirm_proposal(db, proposal_id=cancel_prop.id, user=regular_user)
    cdone, cres = ai_proposal_service.execute_proposal(
        db, proposal_id=cancel_prop.id, user=regular_user, confirmation_token=ctok
    )
    assert cdone.status == "succeeded"
    assert cres["status"] == "cancelled"

    # Kunden-Server planen ohne Ende + abbrechen
    srv_sched = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_server_maintenance",
        arguments={
            "action": "schedule",
            "server_id": server.id,
            "starts_at": future_start,
            "reason": "Patch",
            "expected_effect": "Server-Wartung geplant",
        },
        correlation_id=str(uuid4()),
    )
    assert srv_sched.requires_confirmation is True
    assert json.loads(srv_sched.preview_json)["action"] == "schedule"
    _, stok = ai_proposal_service.confirm_proposal(db, proposal_id=srv_sched.id, user=regular_user)
    sdone, sres = ai_proposal_service.execute_proposal(
        db, proposal_id=srv_sched.id, user=regular_user, confirmation_token=stok
    )
    assert sdone.status == "succeeded"
    assert sres["status"] == "scheduled"
    assert sres["ends_at"] is None


def test_ai_maintenance_optional_calendar_and_note_coupling(
    db: Session, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gap 4: Kalender/Notiz nur mit Recht; Fehler brechen Wartung nicht stumm ab."""
    from services.calendar_service import CalendarService
    from services.notes_service import NotesService

    server, conv = _ai_setup(db, regular_user)
    future_start = (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat().replace("+00:00", "Z")
    future_end = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat().replace("+00:00", "Z")

    # 1. Ohne calendar.use und notes.use -> Wartung laeuft trotzdem mit klaren Warnungen
    cal_calls: list[dict] = []
    note_calls: list[dict] = []
    monkeypatch.setattr(
        CalendarService,
        "create_event",
        classmethod(lambda cls, *a, **kw: cal_calls.append(kw) or {"event_id": "ev-1", "event_type": kw.get("event_type")}),
    )
    monkeypatch.setattr(
        NotesService,
        "create_note",
        classmethod(lambda cls, *a, **kw: note_calls.append(kw) or {"note_uid": "n-1"}),
    )

    p1 = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_server_maintenance",
        arguments={
            "action": "schedule",
            "server_id": server.id,
            "starts_at": future_start,
            "ends_at": future_end,
            "create_calendar_event": True,
            "create_note": True,
            "reason": "Mit Kalender ohne Recht",
            "expected_effect": "Wartung geplant, Hinweis auf fehlende Rechte",
        },
        correlation_id=str(uuid4()),
    )
    _, t1 = ai_proposal_service.confirm_proposal(db, proposal_id=p1.id, user=regular_user)
    done1, res1 = ai_proposal_service.execute_proposal(
        db, proposal_id=p1.id, user=regular_user, confirmation_token=t1
    )
    assert done1.status == "succeeded"
    assert res1["calendar_event"]["created"] is False
    assert res1["note"]["created"] is False
    assert cal_calls == []
    assert note_calls == []
    assert len(res1["warnings"]) == 2

    # 2. Mit calendar.use und notes.use -> beide werden mit event_type='server' angelegt
    _grant_global(db, regular_user, *AI_KEYS, "calendar.use", "notes.use")
    future_start_2 = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat().replace("+00:00", "Z")
    future_end_2 = (datetime.now(timezone.utc) + timedelta(hours=9)).isoformat().replace("+00:00", "Z")
    p2 = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_server_maintenance",
        arguments={
            "action": "schedule",
            "server_id": server.id,
            "starts_at": future_start_2,
            "ends_at": future_end_2,
            "create_calendar_event": True,
            "create_note": True,
            "reason": "Mit Kalenderrecht",
            "expected_effect": "Wartung, Termin und Notiz",
        },
        correlation_id=str(uuid4()),
    )
    _, t2 = ai_proposal_service.confirm_proposal(db, proposal_id=p2.id, user=regular_user)
    done2, res2 = ai_proposal_service.execute_proposal(
        db, proposal_id=p2.id, user=regular_user, confirmation_token=t2
    )
    assert done2.status == "succeeded"
    assert res2["calendar_event"]["created"] is True
    assert res2["calendar_event"]["event_type"] == "server"
    assert res2["note"]["created"] is True
    assert len(cal_calls) == 1 and cal_calls[0]["server_id"] == server.id
    assert len(note_calls) == 1

    # 3. Fehler im Kalenderdienst bricht Wartung NICHT ab und meldet Warnung
    def _boom(cls, *a, **kw):
        raise ValueError("Kalender nicht erreichbar")

    monkeypatch.setattr(CalendarService, "create_event", classmethod(_boom))
    future_start_3 = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat().replace("+00:00", "Z")
    future_end_3 = (datetime.now(timezone.utc) + timedelta(hours=13)).isoformat().replace("+00:00", "Z")
    p3 = ai_proposal_service.create_proposal(
        db,
        user=regular_user,
        conversation=conv,
        tool_name="propose_server_maintenance",
        arguments={
            "action": "schedule",
            "server_id": server.id,
            "starts_at": future_start_3,
            "ends_at": future_end_3,
            "create_calendar_event": True,
            "reason": "Kalender kaputt",
            "expected_effect": "Wartung trotzdem aktiv",
        },
        correlation_id=str(uuid4()),
    )
    _, t3 = ai_proposal_service.confirm_proposal(db, proposal_id=p3.id, user=regular_user)
    done3, res3 = ai_proposal_service.execute_proposal(
        db, proposal_id=p3.id, user=regular_user, confirmation_token=t3
    )
    assert done3.status == "succeeded"
    assert res3["status"] == "scheduled"
    assert res3["calendar_event"]["created"] is False
    assert "Kalender nicht erreichbar" in res3["calendar_event"]["error"]
    assert any("Kalender nicht erreichbar" in w for w in res3["warnings"])


def test_read_maintenance_windows_customer_and_operator_switch_visibility(
    db: Session, owner_user: User, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner sieht eigene Kundenfenster bei Betreiber-Schalter aus; fremde Serverfenster bleiben verborgen."""
    _fake_lifecycle(monkeypatch)
    owner_server = _server(db, name="Owner-Cust")
    op_server = _server(db, name="Operator-Srv")
    user_server = _server(db, name="User-Cust")

    _grant_global(db, regular_user, "ai.chat.use", "ai.maintenance.manage")
    db.add(ServerPermission(user_id=regular_user.id, server_id=user_server.id, permission_key="server.view"))
    db.add(ServerPermission(user_id=regular_user.id, server_id=user_server.id, permission_key="server.maintenance.manage"))
    db.commit()

    owner_cust_win = monitoring_maintenance_service.start_server_maintenance(
        db, server=owner_server, user=owner_user, title="Owner Kundenwartung"
    )
    user_cust_win = monitoring_maintenance_service.start_server_maintenance(
        db, server=user_server, user=regular_user, title="User Kundenwartung"
    )
    op_srv_win = monitoring_maintenance_service.start_operator_server_maintenance(
        db, server=op_server, user=owner_user, title="Betreiber Serverwartung", operator_note="intern"
    )
    comp_win = monitoring_maintenance_service.start_component_maintenance(
        db, component_key="shop", user=owner_user, title="Betreiber Shopwartung", operator_note="intern"
    )

    _set_switch(db, "monitoring_operator_enabled", False)
    _set_switch(db, "monitoring_customer_enabled", True)
    try:
        owner_res = ai_action_service.execute_read_tool(
            db, user=owner_user, tool_name="read_maintenance_windows", arguments={}
        )
        owner_ids = {w["id"] for w in owner_res["windows"]}
        assert owner_cust_win.id in owner_ids
        assert op_srv_win.id not in owner_ids
        assert comp_win.id not in owner_ids
        assert user_cust_win.id not in owner_ids
        assert all("operator_note" not in w for w in owner_res["windows"])

        user_res = ai_action_service.execute_read_tool(
            db, user=regular_user, tool_name="read_maintenance_windows", arguments={}
        )
        user_ids = {w["id"] for w in user_res["windows"]}
        assert user_ids == {user_cust_win.id}
        assert owner_cust_win.id not in user_ids
        assert op_srv_win.id not in user_ids

        with pytest.raises(AiActionValidationError):
            ai_action_service.execute_read_tool(
                db,
                user=regular_user,
                tool_name="read_maintenance_windows",
                arguments={"server_id": owner_server.id},
            )

        # Kundenschalter aus blendet auch eigene Kundenfenster aus
        _set_switch(db, "monitoring_customer_enabled", False)
        owner_none = ai_action_service.execute_read_tool(
            db, user=owner_user, tool_name="read_maintenance_windows", arguments={}
        )
        assert owner_none["windows"] == []
    finally:
        _set_switch(db, "monitoring_operator_enabled", True)
        _set_switch(db, "monitoring_customer_enabled", True)
