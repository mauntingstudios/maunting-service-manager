"""Ende-zu-Ende-Tests fuer das Monitoring-Modul (Roadmap 4.7).

Schliessen die Luecken zwischen den fokussierten Modultests: vollstaendige
Kette Probe -> Alarm -> Zustellprotokoll -> Statusvorfall -> oeffentliche
Seite, Wartung mit Alarmunterdrueckung und oeffentlichem Badge, Schalter aus
mit 404/Noindex/Sitemap, Team-Gruenderdeckel fuer
``server.monitoring.manage`` sowie kompiliertes Agent-Intervall bei
ausgeschaltetem Pass.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from blueprints.schema import load_blueprint_dict
from models import (
    MonitoringAlertChannel,
    MonitoringAlertDelivery,
    MonitoringProbeSample,
    MonitoringStatusIncident,
    MonitoringStatusPage,
    MonitoringTarget,
    Role,
    RolePermission,
    Server,
    ServerPermission,
    Team,
    TeamMember,
    TeamServerGrant,
    User,
)
from models.server_port import ServerPort
from services import (
    drain_service,
    guardian_sync_service,
    monitoring_alert_service,
    monitoring_maintenance_service,
    monitoring_probe_service,
    monitoring_quota_service,
    permission_service,
    role_service,
    server_lifecycle_service,
    status_rate_limit_service,
)
from services.auth_service import AuthService
from services.email_service import EmailService
from services.guardian_state_service import set_desired_power_state
from services.panel_settings_service import (
    MONITORING_ALERT_DEFAULTS,
    PanelSettingsService,
)

DEFAULT_SETTINGS = {
    **{key: str(value) for key, value in MONITORING_ALERT_DEFAULTS.items()},
    "monitoring_maintenance_notifications_enabled": "true",
    "monitoring_operator_enabled": "true",
    "monitoring_customer_enabled": "true",
    "passes_enabled": "true",
    "default_language": "de",
    "panel_url": "https://panel.example.de",
    "brand_name": "Maunting",
    "monitoring_status_base_domain": "",
    "monitoring_status_auto_subdomain_enabled": "false",
    "cloudflare_default_zone": "",
}


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _set_setting(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _reset_monitoring_e2e_state(db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("MSM_DRAIN_FLAG_FILE", str(tmp_path / "drain.json"))
    drain_service.disable_drain()
    status_rate_limit_service.reset_for_tests()
    for key, value in DEFAULT_SETTINGS.items():
        PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()
    monitoring_maintenance_service.invalidate_panel_cache()
    yield
    drain_service.disable_drain()
    for key, value in DEFAULT_SETTINGS.items():
        PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()
    monitoring_maintenance_service.invalidate_panel_cache()
    status_rate_limit_service.reset_for_tests()


def _grant_global(db: Session, user: User, *keys: str) -> None:
    role = Role(name=f"mon-e2e-{uuid4().hex[:8]}", is_system=False)
    db.add(role)
    db.flush()
    for key in keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.flush()
    role_service.set_user_roles(db, user, [role.id])
    user.email_verified = True
    db.commit()


def _make_customer_page(
    db: Session,
    user: User,
    *,
    slug: str,
    published: bool = True,
    title: str = "Kunden-Status-Titel",
) -> MonitoringStatusPage:
    page = MonitoringStatusPage(
        scope="customer",
        owner_user_id=user.id,
        slug=slug,
        title=title,
        description="Status der veroeffentlichten Server.",
        published=published,
    )
    db.add(page)
    db.commit()
    db.refresh(page)
    return page


def _other_user(db: Session) -> User:
    user = AuthService.create_user(
        db, f"andere-{uuid4().hex[:6]}", f"andere-{uuid4().hex[:6]}@test.de", "Pass12345!"
    )
    db.commit()
    db.refresh(user)
    return user


def _make_operator_page(
    db: Session, *, published: bool = True, title: str = "Maunting Status"
) -> MonitoringStatusPage:
    page = MonitoringStatusPage(
        scope="operator",
        owner_user_id=None,
        published=published,
        title=title,
        description="Aktueller Status der Infrastruktur.",
    )
    db.add(page)
    db.commit()
    db.refresh(page)
    return page


def _make_customer_target(
    db: Session,
    *,
    user: User,
    server: Server,
    page: MonitoringStatusPage,
    name: str = "Game-Port",
    **kwargs,
) -> MonitoringTarget:
    target = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name=name,
        user_id=user.id,
        server_id=server.id,
        status_page_id=page.id,
        enabled=True,
        public_visible=True,
        target_host="10.9.8.77",
        target_port=25565,
        check_interval_seconds=30,
        timeout_seconds=5,
        **kwargs,
    )
    db.add(target)
    db.commit()
    db.refresh(target)
    return target


def _make_email_channel(
    db: Session, *, user: User | None = None, scope: str = "customer", address: str | None = None
) -> MonitoringAlertChannel:
    if scope == "customer":
        assert user is not None
        address = address or user.email
    channel = MonitoringAlertChannel(
        scope=scope,
        owner_user_id=user.id if scope == "customer" and user is not None else None,
        channel_type="email",
        label="Alarm-Postfach",
        email_address=address or "ops@example.test",
        enabled=True,
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    return channel


def _capture_emails(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    sent: list[dict] = []

    async def fake_send(to, username, *, event_type, target_name, locale="de", fakten=None):
        sent.append(
            {
                "to": to,
                "username": username,
                "event_type": event_type,
                "target_name": target_name,
                "locale": locale,
                "fakten": fakten or [],
            }
        )
        return True

    monkeypatch.setattr(
        EmailService, "send_monitoring_alert_email", staticmethod(fake_send)
    )
    monkeypatch.setattr(EmailService, "is_configured", staticmethod(lambda: True))
    return sent


def _capture_scheduled_deliveries(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    scheduled: list[int] = []

    def fake_schedule(delivery_ids: list[int]) -> None:
        scheduled.extend(int(i) for i in delivery_ids if i is not None)

    monkeypatch.setattr(monitoring_alert_service, "schedule_deliveries", fake_schedule)
    return scheduled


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


def _assert_public_page_clean(html: str, *, forbidden: tuple[str, ...] = ()) -> None:
    lowered = html.lower()
    assert "<script" not in lowered
    assert 'src="http' not in lowered
    assert "url(http" not in lowered
    assert "@import" not in lowered
    assert "font-face" not in lowered
    # Oeffentliche Status-Links folgen der Backend-Origin (api_public_base_url),
    # in der Testumgebung also http://localhost:8000. Einzige bewusste Ausnahme
    # ist der Datenschutz-Link: er zeigt immer auf die Betreiber-Frontend-URL
    # (`panel_url` + /privacy), nie auf den API-Host.
    expected_privacy_url = f"{DEFAULT_SETTINGS['panel_url'].rstrip('/')}/privacy"
    assert f'href="{expected_privacy_url}"' in html
    assert 'href="http://localhost:8000/privacy"' not in html
    assert 'href="/privacy"' not in html
    for url in re.findall(r"https?://[^\s\"'<>]+", html):
        if url == expected_privacy_url:
            continue
        assert url.startswith("http://localhost:8000"), url
    for secret in forbidden:
        assert secret not in html, secret


def _probe_times(count: int, start: datetime) -> list[datetime]:
    return [start + timedelta(seconds=index * 10) for index in range(count)]


def _dispatch(db: Session, delivery_ids: list[int]) -> None:
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, list(delivery_ids)))


def _automatic_incidents(db: Session, target_id: int) -> list[MonitoringStatusIncident]:
    db.expire_all()
    return (
        db.query(MonitoringStatusIncident)
        .filter(
            MonitoringStatusIncident.target_id == target_id,
            MonitoringStatusIncident.is_automatic.is_(True),
        )
        .order_by(MonitoringStatusIncident.id.asc())
        .all()
    )


# ── Vollstaendige Kette Kunde: Probe -> Alarm -> Protokoll -> Vorfall -> Seite ─


def test_e2e_probe_alarm_zustellung_statusvorfall_oeffentliche_seite(
    db: Session,
    client: TestClient,
    regular_user: User,
    user_cookies: dict,
    test_server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _capture_emails(monkeypatch)
    scheduled = _capture_scheduled_deliveries(monkeypatch)
    _grant_global(db, regular_user, "monitoring.status_page.manage")
    page = _make_customer_page(db, regular_user, slug="kunde-e2e")
    target = _make_customer_target(
        db, user=regular_user, server=test_server, page=page
    )

    # Kanal ueber die API anlegen: Kunde darf nur an die eigene verifizierte Adresse.
    channel = client.post(
        "/api/monitoring/alert-channels",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "scope": "customer",
            "channel_type": "email",
            "label": "Mein Postfach",
            "email_address": regular_user.email,
        },
    )
    assert channel.status_code == 201, channel.text
    assert channel.json()["channel_type"] == "email"

    base = datetime.now(timezone.utc) - timedelta(minutes=2)
    for checked_at in _probe_times(2, base):
        sample = monitoring_probe_service.record_probe_sample(
            db,
            target,
            checked_at=checked_at,
            success=False,
            latency_ms=250.0,
            status_code=503,
            error_code="upstream_10_9_8_77_down",
            source="agent",
            commit=True,
        )
        assert sample is not None and sample.maintenance is False
    assert scheduled == []
    assert _automatic_incidents(db, target.id) == []
    assert db.query(MonitoringAlertDelivery).count() == 0

    third = monitoring_probe_service.record_probe_sample(
        db,
        target,
        checked_at=_probe_times(3, base)[2],
        success=False,
        latency_ms=250.0,
        status_code=503,
        error_code="upstream_10_9_8_77_down",
        source="agent",
        commit=True,
    )
    assert third is not None
    assert len(scheduled) == 1
    db.expire_all()
    incidents = _automatic_incidents(db, target.id)
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident.status == "investigating"
    assert incident.impact == "major"
    assert incident.title == "Störung bei Game-Port"
    assert incident.status_page_id == page.id

    outage_delivery = (
        db.query(MonitoringAlertDelivery)
        .filter(MonitoringAlertDelivery.event_type == "outage")
        .one()
    )
    assert outage_delivery.id == scheduled[0]
    assert outage_delivery.status == "pending"
    assert outage_delivery.status_incident_id == incident.id

    # Oeffentliche Seite zeigt den Vorfall, aber keine internen Daten.
    res = client.get("/s/kunde-e2e")
    assert res.status_code == 200
    html = res.text
    assert "Test Server" in html
    assert "Störung bei Game-Port" in html
    assert "Wird untersucht" in html
    assert "Alle Systeme betriebsbereit" not in html
    assert "content-security-policy" in {k.lower() for k in res.headers.keys()}
    assert "set-cookie" not in {k.lower() for k in res.headers.keys()}
    _assert_public_page_clean(
        html,
        forbidden=(
            "10.9.8.77",
            "25565",
            "upstream_10_9_8_77_down",
            regular_user.email,
        ),
    )

    # Zustellung und Zustellprotokoll ueber die API.
    _dispatch(db, scheduled)
    assert [m["event_type"] for m in sent] == ["outage"]
    assert sent[0]["to"] == regular_user.email
    assert sent[0]["target_name"] == "Game-Port"
    db.expire_all()
    db.refresh(outage_delivery)
    assert outage_delivery.status == "sent"
    assert outage_delivery.sent_at is not None
    assert outage_delivery.attempt == 1

    log = client.get("/api/monitoring/alert-deliveries?scope=customer", cookies=user_cookies)
    assert log.status_code == 200
    entries = {row["id"]: row for row in log.json()}
    assert entries[outage_delivery.id]["event_type"] == "outage"
    assert entries[outage_delivery.id]["status"] == "sent"
    assert entries[outage_delivery.id]["status_incident_id"] == incident.id

    # Entwarnung: zwei erfolgreiche Proben schliessen den Vorfall automatisch.
    recovery_start = _probe_times(3, base)[2] + timedelta(seconds=10)
    for checked_at in _probe_times(2, recovery_start):
        ok_sample = monitoring_probe_service.record_probe_sample(
            db,
            target,
            checked_at=checked_at,
            success=True,
            latency_ms=42.0,
            source="agent",
            commit=True,
        )
        assert ok_sample is not None
    assert len(scheduled) == 2
    db.expire_all()
    incident = db.get(MonitoringStatusIncident, incident.id)
    assert incident.status == "resolved"
    assert incident.resolved_at is not None
    recovery_delivery = (
        db.query(MonitoringAlertDelivery)
        .filter(MonitoringAlertDelivery.event_type == "recovery")
        .one()
    )
    assert recovery_delivery.id == scheduled[1]

    _dispatch(db, [recovery_delivery.id])
    assert [m["event_type"] for m in sent] == ["outage", "recovery"]
    db.expire_all()
    db.refresh(recovery_delivery)
    assert recovery_delivery.status == "sent"

    log_after = client.get(
        "/api/monitoring/alert-deliveries?scope=customer", cookies=user_cookies
    )
    assert log_after.status_code == 200
    statuses = {row["event_type"]: row["status"] for row in log_after.json()}
    assert statuses == {"outage": "sent", "recovery": "sent"}

    recovered = client.get("/s/kunde-e2e")
    assert recovered.status_code == 200
    rhtml = recovered.text
    assert "Alle Systeme betriebsbereit" in rhtml
    assert "Behoben" in rhtml
    assert "Störung bei Game-Port" in rhtml
    _assert_public_page_clean(
        rhtml,
        forbidden=(
            "10.9.8.77",
            "25565",
            "upstream_10_9_8_77_down",
            regular_user.email,
        ),
    )


# ── Wartung: unterdrueckt Alarme, zeigt Badge, danach laufen Alarme wieder ───


def test_e2e_wartung_unterdrueckt_alarme_zeigt_badge_und_alarme_laufen_wieder(
    db: Session,
    client: TestClient,
    regular_user: User,
    user_cookies: dict,
    test_server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _capture_emails(monkeypatch)
    scheduled = _capture_scheduled_deliveries(monkeypatch)
    ops = _fake_lifecycle(monkeypatch)
    _make_email_channel(db, user=regular_user)
    page = _make_customer_page(db, regular_user, slug="kunde-wartung")
    target = _make_customer_target(
        db, user=regular_user, server=test_server, page=page, name="Game-Port"
    )
    test_server.status = "running"
    test_server.desired_power_state = "running"
    db.commit()
    for key in ("server.view", "server.maintenance.manage"):
        db.add(
            ServerPermission(
                user_id=regular_user.id,
                server_id=test_server.id,
                permission_key=key,
            )
        )
    db.commit()

    ends_at = datetime.now(timezone.utc) + timedelta(hours=2)
    start = client.post(
        f"/api/monitoring/servers/{test_server.id}/maintenance/start",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "title": "Patchtag",
            "public_reason": "Update der Spielversion.",
            "ends_at": ends_at.isoformat(),
        },
    )
    assert start.status_code == 200, start.text
    assert start.json()["status"] == "active"
    assert ops and ops[0] == (test_server.id, "stop")
    assert len(scheduled) == 1

    _dispatch(db, scheduled)
    assert [m["event_type"] for m in sent] == ["maintenance_start"]
    assert sent[0]["to"] == regular_user.email
    db.commit()

    # Waehrend der Wartung: Fehlproben werden markiert, loesen aber nichts aus.
    db.expire_all()
    target = db.get(MonitoringTarget, target.id)
    base = datetime.now(timezone.utc) + timedelta(seconds=1)
    for checked_at in _probe_times(3, base):
        sample = monitoring_probe_service.record_probe_sample(
            db,
            target,
            checked_at=checked_at,
            success=False,
            latency_ms=150.0,
            status_code=503,
            error_code="connection_refused_10_9_8_77",
            source="agent",
            commit=True,
        )
        assert sample is not None
        assert sample.maintenance is True
    db.expire_all()
    target = db.get(MonitoringTarget, target.id)
    assert target.last_status == "maintenance"
    assert target.last_error_code is None
    assert len(scheduled) == 1
    assert db.query(MonitoringAlertDelivery).count() == 1
    assert _automatic_incidents(db, target.id) == []

    public_maintenance = client.get("/api/monitoring/maintenance/public")
    assert public_maintenance.status_code == 200
    assert "Patchtag" not in public_maintenance.text
    assert "Update der Spielversion." not in public_maintenance.text
    assert "operator_note" not in public_maintenance.text
    own_maintenance = client.get(
        "/api/monitoring/maintenance/public", cookies=user_cookies
    )
    assert own_maintenance.status_code == 200
    assert "Patchtag" in own_maintenance.text
    assert "Update der Spielversion." in own_maintenance.text
    assert "operator_note" not in own_maintenance.text

    active_page = client.get("/s/kunde-wartung")
    assert active_page.status_code == 200
    html = active_page.text
    assert "Wartung läuft" in html
    assert "Patchtag" in html
    assert "Update der Spielversion." in html
    assert "badge-maintenance" in html
    assert "Störung bei Game-Port" not in html
    _assert_public_page_clean(
        html,
        forbidden=("10.9.8.77", "25565", "connection_refused_10_9_8_77"),
    )

    # Wartung beenden: Ende-Meldung, danach schlagen Fehlproben wieder alarmierend durch.
    end = client.post(
        f"/api/monitoring/servers/{test_server.id}/maintenance/end",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"restart": False},
    )
    assert end.status_code == 200, end.text
    assert end.json()["status"] == "ended"
    assert len(scheduled) == 2
    _dispatch(db, [scheduled[1]])
    assert [m["event_type"] for m in sent] == ["maintenance_start", "maintenance_end"]

    db.expire_all()
    target = db.get(MonitoringTarget, target.id)
    after = base + timedelta(seconds=60)
    for checked_at in _probe_times(3, after):
        sample = monitoring_probe_service.record_probe_sample(
            db,
            target,
            checked_at=checked_at,
            success=False,
            latency_ms=150.0,
            status_code=503,
            error_code="connection_refused_10_9_8_77",
            source="agent",
            commit=True,
        )
        assert sample is not None and sample.maintenance is False
    assert len(scheduled) == 3
    incidents = _automatic_incidents(db, target.id)
    assert len(incidents) == 1
    assert incidents[0].status == "investigating"
    _dispatch(db, [scheduled[2]])
    assert [m["event_type"] for m in sent] == [
        "maintenance_start",
        "maintenance_end",
        "outage",
    ]

    outage_page = client.get("/s/kunde-wartung")
    assert outage_page.status_code == 200
    ohtml = outage_page.text
    assert "Störung bei Game-Port" in ohtml
    assert "Wartung läuft" not in ohtml


def test_panel_wartung_unterdrueckt_betreiber_alarme_und_zeigt_badge(
    db: Session,
    client: TestClient,
    owner_cookies: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _capture_emails(monkeypatch)
    scheduled = _capture_scheduled_deliveries(monkeypatch)
    _make_email_channel(db, scope="operator", address="ops@example.test")
    page = _make_operator_page(db)
    target = MonitoringTarget(
        scope="operator",
        probe_type="health_check",
        name="Panel-API",
        target_key="core:panel_api",
        status_page_id=page.id,
        enabled=True,
        public_visible=True,
        timeout_seconds=5,
        check_interval_seconds=30,
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    start = client.post(
        "/api/monitoring/operator/maintenance/panel/start",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "title": "Panel-Wartung",
            "public_reason": "Datenbank-Update.",
            "operator_note": "GEHEIMER_OPERATOR_NOTE",
        },
    )
    assert start.status_code == 200, start.text
    assert start.json()["status"] == "active"
    assert len(scheduled) == 1
    _dispatch(db, [scheduled[0]])
    assert [m["event_type"] for m in sent] == ["maintenance_start"]
    assert sent[0]["to"] == "ops@example.test"

    base = datetime.now(timezone.utc) + timedelta(seconds=1)
    for checked_at in _probe_times(3, base):
        sample = monitoring_probe_service.record_probe_sample(
            db,
            target,
            checked_at=checked_at,
            success=False,
            latency_ms=80.0,
            error_code="panel_api_500",
            source="panel",
            commit=True,
        )
        assert sample is not None and sample.maintenance is True
    assert len(scheduled) == 1
    assert db.query(MonitoringAlertDelivery).count() == 1
    assert _automatic_incidents(db, target.id) == []

    active = client.get("/status")
    assert active.status_code == 200
    html = active.text
    assert "Wartung läuft" in html
    assert "Panel-Wartung" in html
    assert "Datenbank-Update." in html
    assert "badge-maintenance" in html
    assert "GEHEIMER_OPERATOR_NOTE" not in html
    _assert_public_page_clean(html, forbidden=("panel_api_500", "ops@example.test"))

    end = client.post(
        "/api/monitoring/operator/maintenance/panel/end",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"restart": False},
    )
    assert end.status_code == 200, end.text
    assert end.json()["status"] == "ended"
    assert len(scheduled) == 2
    _dispatch(db, [scheduled[1]])
    assert [m["event_type"] for m in sent] == ["maintenance_start", "maintenance_end"]

    db.expire_all()
    target = db.get(MonitoringTarget, target.id)
    after = base + timedelta(seconds=60)
    for checked_at in _probe_times(3, after):
        sample = monitoring_probe_service.record_probe_sample(
            db,
            target,
            checked_at=checked_at,
            success=False,
            latency_ms=80.0,
            error_code="panel_api_500",
            source="panel",
            commit=True,
        )
        assert sample is not None and sample.maintenance is False
    assert len(scheduled) == 3
    incidents = _automatic_incidents(db, target.id)
    assert len(incidents) == 1
    assert incidents[0].status == "investigating"
    _dispatch(db, [scheduled[2]])
    assert [m["event_type"] for m in sent] == [
        "maintenance_start",
        "maintenance_end",
        "outage",
    ]

    outage = client.get("/status")
    assert outage.status_code == 200
    ohtml = outage.text
    assert "Störung bei Panel-API" in ohtml
    assert "Wartung läuft" not in ohtml


# ── Schalter aus: 404 mit Noindex, kein Altinhalt, Sitemap bereinigt ─────────


def test_schalter_aus_404_ohne_altinhalt_noindex_und_sitemap_ohne_seite(
    db: Session, client: TestClient, regular_user: User
) -> None:
    now = datetime.now(timezone.utc)
    operator_page = _make_operator_page(db)
    op_target = MonitoringTarget(
        scope="operator",
        probe_type="health_check",
        name="Betreiber-Sichtbar",
        target_key="core:panel_api",
        status_page_id=operator_page.id,
        enabled=True,
        public_visible=True,
        check_interval_seconds=60,
        timeout_seconds=5,
    )
    db.add(op_target)
    db.flush()
    db.add(
        MonitoringProbeSample(
            target_id=op_target.id,
            checked_at=now,
            success=True,
            latency_ms=12.0,
            maintenance=False,
        )
    )

    customer_page = _make_customer_page(db, regular_user, slug="kunde-geheim")
    customer_server = Server(
        name="Kundengeheim-Server",
        game_type="minecraft",
        install_dir="/srv/geheim",
        container_name="msm-srv-geheim",
        status="running",
    )
    db.add(customer_server)
    db.flush()
    customer_target = _make_customer_target(
        db,
        user=regular_user,
        server=customer_server,
        page=customer_page,
        name="Geheimer-Dienst",
    )
    db.add(
        MonitoringProbeSample(
            target_id=customer_target.id,
            checked_at=now,
            success=True,
            latency_ms=9.0,
            maintenance=False,
        )
    )
    draft_slug = f"entwurf-{uuid4().hex[:6]}"
    draft_page = _make_customer_page(
        db, _other_user(db), slug=draft_slug, published=False, title="Entwurf-Titel"
    )
    db.commit()

    assert "Betreiber-Sichtbar" in client.get("/status").text
    customer_html = client.get("/s/kunde-geheim").text
    assert "Kundengeheim-Server" in customer_html
    assert "Kunden-Status-Titel" in customer_html
    before_sitemap = client.get("/status/sitemap.xml").text
    customer_path = f"/{customer_server.id}/status"
    assert "http://localhost:8000/status</loc>" in before_sitemap
    assert f"http://localhost:8000{customer_path}</loc>" in before_sitemap
    assert draft_slug not in before_sitemap

    # Betreiber-Schalter aus: Seite, Embed und Badge liefern 404, Sitemap ohne /status.
    _set_setting(db, "monitoring_operator_enabled", "false")
    for path in ("/status", "/status/embed"):
        res = client.get(path)
        assert res.status_code == 404, path
        assert '<meta name="robots" content="noindex,nofollow">' in res.text
        assert "Betreiber-Sichtbar" not in res.text
        assert "Maunting Status" not in res.text
    badge = client.get("/status/badge.svg")
    assert badge.status_code == 404
    assert badge.text == ""
    sitemap_without_operator = client.get("/status/sitemap.xml").text
    assert "http://localhost:8000/status</loc>" not in sitemap_without_operator
    assert f"http://localhost:8000{customer_path}</loc>" in sitemap_without_operator
    # Kunden-Monitoring laeuft bei ausgeschaltetem Betreiber-Schalter weiter.
    assert client.get("/s/kunde-geheim").status_code == 200

    # Kunden-Schalter aus: Kunden-Seite 404 ohne Altinhalt, Sitemap leer.
    _set_setting(db, "monitoring_customer_enabled", "false")
    customer_off = client.get("/s/kunde-geheim")
    assert customer_off.status_code == 404
    assert '<meta name="robots" content="noindex,nofollow">' in customer_off.text
    assert "Kundengeheim-Server" not in customer_off.text
    assert "Kunden-Status-Titel" not in customer_off.text
    sitemap_without_customer = client.get("/status/sitemap.xml").text
    assert f"http://localhost:8000{customer_path}</loc>" not in sitemap_without_customer
    assert "http://localhost:8000/status</loc>" not in sitemap_without_customer

    # Unbekannter Slug und Entwurf: 404, Noindex, keine Reflexion des Pfads.
    _set_setting(db, "monitoring_customer_enabled", "true")
    attack = client.get("/s/%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E")
    assert attack.status_code == 404
    assert '<meta name="robots" content="noindex,nofollow">' in attack.text
    assert "<img src=x onerror=alert(1)>" not in attack.text
    assert "alert(1)" not in attack.text
    draft = client.get(f"/s/{draft_page.slug}")
    assert draft.status_code == 404
    assert '<meta name="robots" content="noindex,nofollow">' in draft.text
    assert "Entwurf-Titel" not in draft.text
    assert draft_slug not in client.get("/status/sitemap.xml").text


# ── Rechte: Team-Weitergabe von server.monitoring.manage bleibt gedeckelt ────


def test_team_grant_server_monitoring_manage_bleibt_durch_gruender_gedeckelt(
    db: Session, test_server: Server
) -> None:
    member = AuthService.create_user(
        db, "mon-member", "mon-member@test.de", "MemberPass123!"
    )
    member.email_verified = True
    founder = AuthService.create_user(
        db, "mon-founder", "mon-founder@test.de", "FounderPass123!"
    )
    founder.email_verified = True
    db.commit()

    # Nur Sichtrecht fuer den Gruender, kein Monitoring-Recht.
    db.add(
        ServerPermission(
            user_id=founder.id,
            server_id=test_server.id,
            permission_key="server.view",
        )
    )
    db.flush()

    team = Team(name="Monitoring-Team", owner_user_id=founder.id, server_roles_active=False)
    db.add(team)
    db.flush()
    db.add(
        TeamMember(
            team_id=team.id,
            user_id=member.id,
            role="member",
            added_by=founder.id,
        )
    )
    for key in ("server.view", "server.monitoring.manage"):
        db.add(
            TeamServerGrant(
                team_id=team.id,
                server_id=test_server.id,
                permission_key=key,
                granted_by=founder.id,
            )
        )
    db.commit()

    assert not permission_service.has_server_permission(
        db, member, test_server.id, "server.monitoring.manage"
    )

    # Haelt der Gruender das Recht selbst, wirkt die Weitergabe.
    db.add(
        ServerPermission(
            user_id=founder.id,
            server_id=test_server.id,
            permission_key="server.monitoring.manage",
        )
    )
    db.commit()
    assert permission_service.has_server_permission(
        db, member, test_server.id, "server.monitoring.manage"
    )
    assert not permission_service.has_server_permission(
        db, member, test_server.id, "server.maintenance.manage"
    )


# ── Pass aus: kompiliertes Agent-Intervall folgt der Rolle, Schalter aus ────


def test_compile_desired_state_nutzt_rollenintervall_wenn_pass_aus_und_switch_aus_entfernt_checks(
    db: Session, regular_user: User
) -> None:
    _set_setting(db, "passes_enabled", "false")
    role = Role(name=f"mon-quota-{uuid4().hex[:8]}", is_system=False)
    db.add(role)
    db.flush()
    role_service.set_user_roles(db, regular_user, [role.id])
    monitoring_quota_service.upsert_role_quota(
        db,
        role.id,
        monitoring_min_interval_seconds=120,
        monitoring_max_servers=5,
        monitoring_max_endpoints=5,
        monitoring_custom_domain_enabled=False,
        monitoring_uptime_history_days=30,
        monitoring_discord_alerts_enabled=False,
    )
    db.commit()

    bp_dict = {
        "version": 1,
        "meta": {
            "id": "minecraft",
            "name": "Minecraft",
            "category": "steam_game",
            "description": "desc",
        },
        "runtime": {"image": "ubuntu:latest", "startup": "echo"},
        "ports": [],
        "source": {"type": "dockerOnly", "updateStrategy": "none"},
        "health": {"process": {"required": True, "id": "proc", "interval": "10s"}},
    }
    blueprint = load_blueprint_dict(bp_dict)
    plugin = MagicMock()
    plugin.get_blueprint.return_value = blueprint
    server = Server(
        name="RollenMon",
        game_type="minecraft",
        install_dir="/tmp/mon-role",
        status="stopped",
        desired_power_state="running",
        desired_state_generation=1,
        guardian_observed_state="unknown",
        public_bind_ip="127.0.0.1",
    )
    server.ports = [ServerPort(role="game", port=25565, protocol="tcp")]
    db.add(server)
    db.commit()
    db.refresh(server)
    target = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name="Game-Port",
        user_id=regular_user.id,
        server_id=server.id,
        target_host="127.0.0.1",
        target_port=25565,
        check_interval_seconds=30,
        timeout_seconds=10,
        enabled=True,
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    with patch("services.guardian_sync_service.get_plugin", return_value=plugin):
        payload = guardian_sync_service.compile_desired_state(db, server)
    assert payload["monitoring_checks"] == [
        {
            "target_id": target.id,
            "probe_type": "tcp",
            "interval_seconds": 120.0,
            "timeout_seconds": 10.0,
            "target_host": "127.0.0.1",
            "target_port": 25565,
        }
    ]

    _set_setting(db, "monitoring_customer_enabled", "false")
    with patch("services.guardian_sync_service.get_plugin", return_value=plugin):
        payload_off = guardian_sync_service.compile_desired_state(db, server)
    assert "monitoring_checks" not in payload_off
