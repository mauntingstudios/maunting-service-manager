"""Reproduktions- und Regressionstests fuer Logik-Review Batch 2 (Funde 3, 6, 7, 11, 19)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    MonitoringAlertChannel,
    MonitoringAlertDelivery,
    MonitoringMaintenanceWindow,
    MonitoringTarget,
    Node,
    Role,
    RolePermission,
    Server,
    ServerPermission,
    User,
)
from services import (
    monitoring_alert_service,
    monitoring_maintenance_service,
    monitoring_probe_service,
    monitoring_rollup_service,
    role_service,
    status_page_service,
)
from services.ai_proposals import maintenance_proposals
from services.ai_proposals.base import AiActionStateError, AiActionValidationError
from services.ai_tools import monitoring_tools
from services.auth_service import AuthService
from services.panel_settings_service import PanelSettingsService


def _make_user(db: Session, *, perms: tuple[str, ...] = (), is_owner: bool = False) -> tuple[User, str]:
    pw = "ReviewBatch2!123"
    uname = f"lb2_{uuid4().hex[:8]}"
    user = AuthService.create_user(db, uname, f"{uname}@test.de", pw)
    user.email_verified = True
    user.is_owner = is_owner
    if perms:
        role = Role(name=f"lb2_role_{uuid4().hex[:6]}", is_system=False)
        db.add(role)
        db.flush()
        for key in perms:
            db.add(RolePermission(role_id=role.id, permission_key=key))
        db.flush()
        role_service.set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user, pw


def _login(client: TestClient, username: str, password: str) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/login",
        json={"username": username, "password": password, "otp_code": None},
    )
    assert res.status_code == 200, res.text
    cookies = dict(res.cookies)
    csrf = cookies.get("__Secure-csrf_token") or cookies.get("msm_csrf_token") or ""
    return cookies, csrf


def _make_node(db: Session, name: str) -> Node:
    node = Node(
        name=f"{name}-{uuid4().hex[:6]}",
        host="127.0.0.1",
        is_local=False,
        status="online",
        auth_token_enc="synthetic-test-token",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _make_server(db: Session, node: Node) -> Server:
    srv = Server(
        name=f"srv-{uuid4().hex[:6]}",
        game_type="minecraft",
        install_dir=f"/srv/{uuid4().hex[:8]}",
        node_id=node.id,
        status="running",
    )
    db.add(srv)
    db.commit()
    db.refresh(srv)
    return srv


# ── Fund 3: Panel-Wartung Zugriff und Beenden einheitlich ─────────────────────


def test_panel_maintenance_access_can_end_panel_maintenance_but_not_other_scopes(
    client: TestClient, db: Session
) -> None:
    PanelSettingsService.invalidate_cache()
    PanelSettingsService.set("monitoring_operator_enabled", "true", db=db)

    access_user, access_pw = _make_user(db, perms=("panel.maintenance.access",))
    plain_user, plain_pw = _make_user(db, perms=())
    node = _make_node(db, "pm")

    now = datetime.now(timezone.utc)
    panel_win = MonitoringMaintenanceWindow(
        scope="panel",
        status="active",
        title="Panel-Wartung",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(hours=1),
    )
    node_win = MonitoringMaintenanceWindow(
        scope="node",
        node_id=node.id,
        status="active",
        title="Node-Wartung",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(hours=1),
    )
    db.add_all([panel_win, node_win])
    db.commit()

    # Plain user darf Panel-Wartung nicht beenden (Middleware 503 oder Endpoint 403).
    plain_cookies, plain_csrf = _login(client, plain_user.username, plain_pw)
    r_plain = client.post(
        "/api/monitoring/operator/maintenance/panel/end",
        cookies=plain_cookies,
        headers={"X-CSRF-Token": plain_csrf},
        json={"restart": False},
    )
    assert r_plain.status_code in (403, 503), r_plain.text

    # panel.maintenance.access darf Node-Wartung NICHT beenden, aber Panel-Wartung schon.
    acc_cookies, acc_csrf = _login(client, access_user.username, access_pw)
    r_node = client.post(
        f"/api/monitoring/operator/maintenance/windows/{node_win.id}/end",
        cookies=acc_cookies,
        headers={"X-CSRF-Token": acc_csrf},
        json={"restart": False},
    )
    assert r_node.status_code == 403, r_node.text

    r_panel = client.post(
        "/api/monitoring/operator/maintenance/panel/end",
        cookies=acc_cookies,
        headers={"X-CSRF-Token": acc_csrf},
        json={"restart": False},
    )
    assert r_panel.status_code == 200, r_panel.text
    db.refresh(panel_win)
    assert panel_win.status == "ended"


# ── Fund 6: Zentrales Wartungs-Praedikat fuer alle vier Services ──────────────


def test_shared_maintenance_predicate_suppresses_alerts_across_authorized_users(
    db: Session,
) -> None:
    user_a, _ = _make_user(db)
    user_b, _ = _make_user(db)
    node = _make_node(db, "m6")
    server = _make_server(db, node)

    now = datetime.now(timezone.utc)
    window = MonitoringMaintenanceWindow(
        scope="server",
        server_id=server.id,
        user_id=user_b.id,
        status="active",
        title="Wartung durch Nutzer B",
        starts_at=now - timedelta(minutes=10),
        ends_at=now + timedelta(minutes=30),
    )
    target = MonitoringTarget(
        scope="customer",
        user_id=user_a.id,
        server_id=server.id,
        target_key=f"customer:{user_a.id}:srv:{server.id}",
        name="Server von A",
        probe_type="tcp",
        target_host="127.0.0.1",
        target_port=25565,
        check_interval_seconds=60,
        enabled=True,
    )
    db.add_all([window, target])
    db.commit()

    # Alle vier Services muessen das Wartungsfenster fuer das Ziel von Nutzer A erkennen.
    assert monitoring_alert_service.active_maintenance(db, target, at=now).active is True
    assert monitoring_probe_service.target_matches_maintenance(db, target, at=now) is True
    assert status_page_service._maintenance_matches(window, target=target) is True
    intervals = monitoring_rollup_service._maintenance_intervals_for_bucket(
        db, target, now - timedelta(minutes=5), now + timedelta(minutes=5)
    )
    assert len(intervals) == 1


# ── Fund 7: Kunden-Wartungsliste zeigt nur eigene Fenster ─────────────────────


def test_customer_maintenance_list_filters_foreign_and_operator_windows(
    client: TestClient, db: Session
) -> None:
    PanelSettingsService.invalidate_cache()
    PanelSettingsService.set("monitoring_customer_enabled", "true", db=db)

    user_a, pw_a = _make_user(db)
    user_b, _ = _make_user(db)
    node = _make_node(db, "m7")
    server = _make_server(db, node)
    db.add(ServerPermission(user_id=user_a.id, server_id=server.id, permission_key="server.maintenance.manage"))
    db.add(ServerPermission(user_id=user_b.id, server_id=server.id, permission_key="server.maintenance.manage"))
    db.flush()

    now = datetime.now(timezone.utc)
    win_op = MonitoringMaintenanceWindow(
        scope="server",
        server_id=server.id,
        user_id=None,
        status="active",
        title="Betreiber-Wartung",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(hours=1),
    )
    win_b = MonitoringMaintenanceWindow(
        scope="server",
        server_id=server.id,
        user_id=user_b.id,
        status="scheduled",
        title="Fremde Kunden-Wartung",
        starts_at=now + timedelta(hours=2),
        ends_at=now + timedelta(hours=3),
    )
    win_a = MonitoringMaintenanceWindow(
        scope="server",
        server_id=server.id,
        user_id=user_a.id,
        status="scheduled",
        title="Eigene Kunden-Wartung",
        starts_at=now + timedelta(hours=4),
        ends_at=now + timedelta(hours=5),
    )
    db.add_all([win_op, win_b, win_a])
    db.commit()

    cookies_a, _ = _login(client, user_a.username, pw_a)
    resp = client.get(f"/api/monitoring/servers/{server.id}/maintenance", cookies=cookies_a)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["in_maintenance"] is True
    assert [w["id"] for w in body["windows"]] == [win_a.id]
    assert body["windows"][0]["can_end"] is True


# ── Fund 11: KI-Operator-Wartung bindet window_id an das Ziel ─────────────────


def test_ai_operator_maintenance_binds_window_id_to_target(db: Session) -> None:
    PanelSettingsService.invalidate_cache()
    PanelSettingsService.set("monitoring_operator_enabled", "true", db=db)

    op, _ = _make_user(db, perms=("monitoring.operator.manage", "ai.maintenance.manage"))
    node1 = _make_node(db, "op-n1")
    node2 = _make_node(db, "op-n2")

    now = datetime.now(timezone.utc)
    win_n2_active = MonitoringMaintenanceWindow(
        scope="node",
        node_id=node2.id,
        status="active",
        title="Node 2 aktiv",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(hours=1),
    )
    win_n2_sched = MonitoringMaintenanceWindow(
        scope="node",
        node_id=node2.id,
        status="scheduled",
        title="Node 2 geplant",
        starts_at=now + timedelta(hours=2),
        ends_at=now + timedelta(hours=3),
    )
    db.add_all([win_n2_active, win_n2_sched])
    db.commit()

    # Vorschlag mit node_id=node1 aber window_id von node2 muss abgewiesen werden.
    with pytest.raises(AiActionValidationError):
        maintenance_proposals.propose_operator_maintenance_payload(
            db,
            op,
            {"action": "end", "scope": "node", "node_id": node1.id, "window_id": win_n2_active.id},
        )

    with pytest.raises(AiActionValidationError):
        maintenance_proposals.propose_operator_maintenance_payload(
            db,
            op,
            {"action": "cancel", "scope": "node", "node_id": node1.id, "window_id": win_n2_sched.id},
        )

    # Auch bei direkter Ausfuehrung eines manipulierten Payloads darf node2 nicht beendet werden.
    rahmen = SimpleNamespace(
        active_user=op,
        payload={
            "action": "end",
            "scope": "node",
            "node_id": node1.id,
            "window_id": win_n2_active.id,
        },
    )
    with pytest.raises(AiActionStateError) as exc:
        maintenance_proposals.ausfuehren_operator_maintenance(db, rahmen)
    assert exc.value.code == "AI_ACTION_TARGET_MISSING"
    db.refresh(win_n2_active)
    assert win_n2_active.status == "active"


# ── Fund 19: KI-Monitoring-Uebersicht enthaelt alert_deliveries bei section=all ──


def test_ai_monitoring_overview_includes_alert_deliveries_for_section_all(
    db: Session,
) -> None:
    PanelSettingsService.invalidate_cache()
    PanelSettingsService.set("monitoring_operator_enabled", "true", db=db)
    PanelSettingsService.set("monitoring_customer_enabled", "true", db=db)

    user, _ = _make_user(
        db,
        perms=(
            "monitoring.operator.manage",
            "monitoring.status_page.manage",
            "ai.monitoring.manage",
        ),
    )
    db.add_all(
        [
            MonitoringAlertDelivery(
                channel_type="email",
                scope="operator",
                owner_user_id=None,
                event_type="outage",
                status="sent",
            ),
            MonitoringAlertDelivery(
                channel_type="email",
                scope="customer",
                owner_user_id=user.id,
                event_type="outage",
                status="sent",
            ),
        ]
    )
    db.commit()

    res = monitoring_tools.lies_monitoring_uebersicht(
        db, user=user, arguments={"section": "all"}
    )
    assert "alert_deliveries" in res["operator"]
    assert len(res["operator"]["alert_deliveries"]) == 1
    assert "alert_deliveries" in res["customer"]
    assert len(res["customer"]["alert_deliveries"]) == 1
