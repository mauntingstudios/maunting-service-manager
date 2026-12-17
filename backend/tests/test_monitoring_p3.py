"""Fokussierte Tests fuer Fix-Paket P3: Zielverwaltung, Vorfaelle, Statusseiten.

Deckt Kunden-Ziel-CRUD samt Kontingent und Sichtbarkeit, freie
Betreiber-Endpunkte, manuelle und automatische Statusvorfaelle,
Statusseiten-Overrides, HTTPS-Kundenziele ueber den panelseitigen Pruefer,
die Sichtbarkeits-/Wartungsfilter der Betreiber-Statusseite und die
Wildcard-Freigabe fuer automatische Kunden-Subdomains ab.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    MonitoringMaintenanceWindow,
    MonitoringProbeSample,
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
    monitoring_alert_service,
    monitoring_operator_service,
    monitoring_probe_service,
    monitoring_quota_service,
    role_service,
    status_page_service,
)
from config import settings
from services.auth_service import AuthService
from services.panel_settings_service import PanelSettingsService

_DEFAULTS = {
    "monitoring_customer_enabled": "true",
    "monitoring_operator_enabled": "true",
    "passes_enabled": "false",
    "monitoring_alert_failure_threshold": "3",
    "monitoring_alert_recovery_threshold": "2",
    "monitoring_alert_cooldown_seconds": "300",
    "monitoring_status_base_domain": "",
    "monitoring_status_auto_subdomain_enabled": "false",
    "cloudflare_default_zone": "",
    "panel_url": "https://panel.example.de",
}


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _set_setting(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _reset_p3_state(db: Session, monkeypatch):
    # All-in-one-Fallback (panel_url) testen; der getrennte API-Host hat eigene Tests.
    monkeypatch.setattr(settings, "api_url", "")
    db.rollback()
    for key, value in _DEFAULTS.items():
        PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()
    yield
    db.rollback()
    for key, value in _DEFAULTS.items():
        PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


def _allow_server(db: Session, user: User, server: Server, *keys: str) -> None:
    for key in keys:
        db.add(
            ServerPermission(
                user_id=user.id,
                server_id=server.id,
                permission_key=key,
            )
        )
    db.commit()


def _grant_global(db: Session, user: User, *keys: str) -> Role:
    role = Role(name=f"p3-{uuid4().hex[:8]}", is_system=False)
    db.add(role)
    db.flush()
    for key in keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.flush()
    role_service.set_user_roles(db, user, [role.id])
    db.commit()
    return role


def _other_user(db: Session) -> User:
    user = AuthService.create_user(
        db,
        f"p3-{uuid4().hex[:6]}",
        f"p3-{uuid4().hex[:6]}@test.de",
        "Pass12345!",
    )
    user.email_verified = True
    db.commit()
    db.refresh(user)
    return user


def _make_server(db: Session, name: str) -> Server:
    server = Server(
        name=name,
        game_type="minecraft",
        install_dir=f"/tmp/{uuid4().hex[:8]}",
        container_name=f"msm-{uuid4().hex[:8]}",
        status="running",
    )
    db.add(server)
    db.commit()
    db.refresh(server)
    return server


def _page_for(db: Session, user: User) -> MonitoringStatusPage:
    page = status_page_service.ensure_customer_page(db, user)
    db.commit()
    db.refresh(page)
    return page


# ── Kunden-Ziel-CRUD, Kontingent und Sichtbarkeit ────────────────────────────


def test_customer_target_crud_sets_public_page_and_scopes_permission(
    db: Session, client: TestClient, regular_user: User, test_server: Server, user_cookies: dict
) -> None:
    _allow_server(db, regular_user, test_server, "server.monitoring.manage")
    base = f"/api/monitoring/servers/{test_server.id}/targets"

    created = client.post(
        base,
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "name": "Kunden-Web",
            "probe_type": "http",
            "target_url": "https://example.test/health",
            "public_visible": True,
            "check_interval_seconds": 120,
            "timeout_seconds": 5,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    page = _page_for(db, regular_user)
    assert body["scope"] == "customer"
    assert body["public_visible"] is True
    assert body["status_page_id"] == page.id
    assert body["target_url"] == "https://example.test/health"
    target_id = body["id"]

    listed = client.get(base, cookies=user_cookies)
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [target_id]

    updated = client.put(
        f"{base}/{target_id}",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"name": "Kunden-Web neu", "public_visible": False},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Kunden-Web neu"
    assert updated.json()["public_visible"] is False
    assert updated.json()["status_page_id"] is None

    shown = client.put(
        f"{base}/{target_id}",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"public_visible": True},
    )
    assert shown.status_code == 200
    assert shown.json()["status_page_id"] == page.id

    # Fremder Nutzer ohne Serverrecht bekommt 404 statt Existenzorakel.
    stranger = _other_user(db)
    from cookies import cookie_name
    from services.session_service import issue_session
    from fastapi import Response

    tokens = issue_session(Response(), db, stranger)
    db.commit()
    stranger_cookies = {
        cookie_name("__Secure-access_token"): tokens.access_token,
        cookie_name("__Secure-refresh_token"): tokens.refresh_token,
        cookie_name("__Secure-csrf_token"): tokens.csrf_token,
    }
    assert client.get(base, cookies=stranger_cookies).status_code == 404
    assert (
        client.put(
            f"{base}/{target_id}",
            cookies=stranger_cookies,
            headers=_csrf(stranger_cookies),
            json={"name": "Hack"},
        ).status_code
        == 404
    )

    deleted = client.delete(
        f"{base}/{target_id}",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert deleted.status_code == 204
    assert client.get(base, cookies=user_cookies).json() == []


def test_customer_target_validation_rejects_bad_type_and_scheme(
    db: Session, client: TestClient, regular_user: User, test_server: Server, user_cookies: dict
) -> None:
    _allow_server(db, regular_user, test_server, "server.monitoring.manage")
    base = f"/api/monitoring/servers/{test_server.id}/targets"
    bad_type = client.post(
        base,
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"name": "Kaputt", "probe_type": "gibt-es-nicht"},
    )
    assert bad_type.status_code == 400
    bad_scheme = client.post(
        base,
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"name": "FTP", "probe_type": "http", "target_url": "ftp://example.test/"},
    )
    assert bad_scheme.status_code == 400
    missing_port = client.post(
        base,
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"name": "TCP", "probe_type": "tcp", "target_host": "example.test"},
    )
    assert missing_port.status_code == 400


def test_customer_target_quota_limits_servers_and_endpoints(
    db: Session, client: TestClient, regular_user: User, test_server: Server, user_cookies: dict
) -> None:
    server_a = test_server
    server_b = _make_server(db, "Zweiter Server")
    _allow_server(db, regular_user, server_a, "server.monitoring.manage")
    _allow_server(db, regular_user, server_b, "server.monitoring.manage")
    role = _grant_global(db, regular_user)
    monitoring_quota_service.upsert_role_quota(
        db,
        role.id,
        monitoring_min_interval_seconds=60,
        monitoring_max_servers=1,
        monitoring_max_endpoints=10,
        monitoring_custom_domain_enabled=True,
        monitoring_uptime_history_days=7,
        monitoring_discord_alerts_enabled=False,
    )
    db.commit()
    _set_setting(db, "passes_enabled", "false")

    def post(server: Server, name: str):
        return client.post(
            f"/api/monitoring/servers/{server.id}/targets",
            cookies=user_cookies,
            headers=_csrf(user_cookies),
            json={"name": name, "probe_type": "process"},
        )

    first = post(server_a, "Prozess A")
    assert first.status_code == 201, first.text
    blocked_server = post(server_b, "Prozess B")
    assert blocked_server.status_code == 403
    assert "Server-Kontingent" in blocked_server.json()["detail"]
    second_same = post(server_a, "Prozess A2")
    assert second_same.status_code == 201

    monitoring_quota_service.upsert_role_quota(
        db,
        role.id,
        monitoring_min_interval_seconds=60,
        monitoring_max_servers=10,
        monitoring_max_endpoints=2,
        monitoring_custom_domain_enabled=True,
        monitoring_uptime_history_days=7,
        monitoring_discord_alerts_enabled=False,
    )
    db.commit()
    blocked_endpoints = post(server_b, "Prozess zu viel")
    assert blocked_endpoints.status_code == 403
    assert "Endpunkt-Kontingent" in blocked_endpoints.json()["detail"]


def test_operator_free_targets_crud_and_managed_protection(
    db: Session, client: TestClient, owner_cookies: dict, regular_user: User, user_cookies: dict
) -> None:
    assert client.get("/api/monitoring/operator/targets", cookies=user_cookies).status_code == 403

    created = client.post(
        "/api/monitoring/operator/targets",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "name": "Externer HTTPS-Dienst",
            "probe_type": "http",
            "target_url": "https://status.example.test/health",
            "public_visible": True,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["scope"] == "operator"
    assert body["target_key"] is None
    assert body["public_visible"] is True
    operator_page = db.query(MonitoringStatusPage).filter_by(scope="operator").one()
    assert body["status_page_id"] == operator_page.id

    updated = client.put(
        f"/api/monitoring/operator/targets/{body['id']}",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"name": "Externer Dienst neu", "public_visible": False},
    )
    assert updated.status_code == 200
    assert updated.json()["status_page_id"] is None
    assert updated.json()["public_visible"] is False

    # Automatisch verwaltete Ziele sind schreibgeschuetzt.
    monitoring_operator_service.sync_operator_targets(db)
    managed = db.query(MonitoringTarget).filter_by(target_key="core:panel_api").one()
    assert managed.public_visible is True
    assert managed.status_page_id is not None
    blocked_put = client.put(
        f"/api/monitoring/operator/targets/{managed.id}",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"name": "Umbenannt"},
    )
    assert blocked_put.status_code == 409
    blocked_delete = client.delete(
        f"/api/monitoring/operator/targets/{managed.id}",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert blocked_delete.status_code == 409

    deleted = client.delete(
        f"/api/monitoring/operator/targets/{body['id']}",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert deleted.status_code == 204


# ── Statusseiten-Overrides und Statusvorfaelle ───────────────────────────────


def test_status_page_alert_overrides_roundtrip_and_precedence(
    db: Session, client: TestClient, owner_cookies: dict, owner_user: User, test_server: Server
) -> None:
    page = _page_for(db, owner_user)
    target = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name="Spiel",
        user_id=owner_user.id,
        server_id=test_server.id,
        status_page_id=page.id,
        public_visible=True,
        target_host="127.0.0.1",
        target_port=25565,
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    saved = client.put(
        "/api/monitoring/status-page",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "alert_failure_threshold": 5,
            "alert_recovery_threshold": 4,
            "alert_cooldown_seconds": 900,
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["alert_failure_threshold"] == 5
    assert saved.json()["alert_recovery_threshold"] == 4
    assert saved.json()["alert_cooldown_seconds"] == 900
    thresholds = monitoring_alert_service.resolve_thresholds(db, target)
    assert thresholds.failure_threshold == 5
    assert thresholds.recovery_threshold == 4
    assert thresholds.cooldown_seconds == 900

    # Ziel-Override schlaegt die Statusseite.
    target.alert_failure_threshold = 7
    db.commit()
    assert monitoring_alert_service.resolve_thresholds(db, target).failure_threshold == 7

    # Explizites null entfernt den Seiten-Override.
    cleared = client.put(
        "/api/monitoring/status-page",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"alert_failure_threshold": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["alert_failure_threshold"] is None
    db.expire_all()
    fresh = db.get(MonitoringTarget, target.id)
    assert monitoring_alert_service.resolve_thresholds(db, fresh).recovery_threshold == 4

    invalid = client.put(
        "/api/monitoring/status-page",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"alert_failure_threshold": 101},
    )
    assert invalid.status_code == 422


def test_manual_incidents_routes_customer_and_operator(
    db: Session, client: TestClient, owner_cookies: dict, owner_user: User, regular_user: User, user_cookies: dict
) -> None:
    _grant_global(db, regular_user, "monitoring.status_page.manage")
    page = _page_for(db, regular_user)

    denied = client.get("/api/monitoring/incidents", cookies=user_cookies, params={"scope": "operator"})
    assert denied.status_code == 403

    created = client.post(
        "/api/monitoring/incidents",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "scope": "customer",
            "title": "Geplante Wartung",
            "summary": "Kurze Unterbrechung.",
            "impact": "major",
            "status": "investigating",
        },
    )
    assert created.status_code == 201, created.text
    incident = created.json()
    assert incident["scope"] == "customer"
    assert incident["status_page_id"] == page.id
    assert incident["is_automatic"] is False
    assert len(incident["updates"]) == 1
    incident_id = incident["id"]

    listed = client.get("/api/monitoring/incidents", cookies=user_cookies, params={"scope": "customer"})
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [incident_id]

    updated = client.post(
        f"/api/monitoring/incidents/{incident_id}/updates",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"status": "resolved", "message": "Wieder online."},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "resolved"
    assert updated.json()["resolved_at"] is not None
    assert len(updated.json()["updates"]) == 2

    # Anderer berechtigter Kunde sieht und aendert den Vorfall nicht.
    other = _other_user(db)
    _grant_global(db, other, "monitoring.status_page.manage")
    from fastapi import Response
    from cookies import cookie_name
    from services.session_service import issue_session

    tokens = issue_session(Response(), db, other)
    db.commit()
    other_cookies = {
        cookie_name("__Secure-access_token"): tokens.access_token,
        cookie_name("__Secure-refresh_token"): tokens.refresh_token,
        cookie_name("__Secure-csrf_token"): tokens.csrf_token,
    }
    assert client.get("/api/monitoring/incidents", cookies=other_cookies).json() == []
    hidden = client.post(
        f"/api/monitoring/incidents/{incident_id}/updates",
        cookies=other_cookies,
        headers=_csrf(other_cookies),
        json={"status": "identified", "message": "Fremd"},
    )
    assert hidden.status_code == 404

    # Manueller Betreiber-Vorfall erscheint auf /status.
    operator_created = client.post(
        "/api/monitoring/incidents",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "scope": "operator",
            "title": "Panel-Update",
            "summary": "Kurz nicht erreichbar.",
            "impact": "minor",
            "status": "investigating",
        },
    )
    assert operator_created.status_code == 201, operator_created.text
    operator_page = db.query(MonitoringStatusPage).filter_by(scope="operator").one()
    assert operator_created.json()["status_page_id"] == operator_page.id
    status = client.get("/status")
    assert status.status_code == 200
    assert "Panel-Update" in status.text
    assert "Kurz nicht erreichbar." in status.text


def test_customer_target_with_public_visible_opens_automatic_incident_on_outage(
    db: Session, client: TestClient, regular_user: User, test_server: Server, user_cookies: dict
) -> None:
    _allow_server(db, regular_user, test_server, "server.monitoring.manage")
    _grant_global(db, regular_user, "monitoring.status_page.manage")
    _set_setting(db, "monitoring_alert_failure_threshold", "1")
    _set_setting(db, "monitoring_alert_recovery_threshold", "1")
    _set_setting(db, "monitoring_alert_cooldown_seconds", "0")

    created = client.post(
        f"/api/monitoring/servers/{test_server.id}/targets",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "name": "Kunden-Web",
            "probe_type": "http",
            "target_url": "http://127.0.0.1:8080/health",
            "public_visible": True,
        },
    )
    assert created.status_code == 201, created.text
    target = db.get(MonitoringTarget, created.json()["id"])
    assert target is not None and target.status_page_id is not None
    page = db.get(MonitoringStatusPage, target.status_page_id)
    assert page is not None
    page.published = True
    db.commit()

    monitored_now = datetime.now(timezone.utc)
    monitoring_probe_service.record_probe_sample(
        db,
        target,
        checked_at=monitored_now,
        success=False,
        error_code="http_request_failed",
        source="agent",
        commit=True,
        maintenance=False,
    )
    db.expire_all()
    incident = (
        db.query(MonitoringStatusIncident)
        .filter(
            MonitoringStatusIncident.target_id == target.id,
            MonitoringStatusIncident.is_automatic.is_(True),
        )
        .one()
    )
    assert incident.status == "investigating"
    assert incident.status_page_id == page.id

    listed = client.get("/api/monitoring/incidents", cookies=user_cookies)
    assert listed.status_code == 200
    assert any(row["id"] == incident.id and row["is_automatic"] for row in listed.json())
    public = client.get(f"/s/{page.slug}")
    assert public.status_code == 200
    assert "Störung bei Kunden-Web" in public.text


# ── HTTPS-Kundenziele: panelseitiger Pruefer ─────────────────────────────────


def test_https_customer_target_uses_panel_checker_instead_of_silent_skip(
    db: Session, regular_user: User, test_server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    https_target = MonitoringTarget(
        scope="customer",
        probe_type="http",
        name="HTTPS-Ziel",
        user_id=regular_user.id,
        server_id=test_server.id,
        target_url="https://example.test/health",
        enabled=True,
        check_interval_seconds=60,
        timeout_seconds=5,
    )
    http_target = MonitoringTarget(
        scope="customer",
        probe_type="http",
        name="HTTP-Ziel",
        user_id=regular_user.id,
        server_id=test_server.id,
        target_url="http://127.0.0.1:8080/health",
        enabled=True,
        check_interval_seconds=60,
        timeout_seconds=5,
    )
    db.add_all([https_target, http_target])
    db.commit()
    db.refresh(https_target)
    db.refresh(http_target)

    checks = monitoring_probe_service.build_agent_monitoring_checks(db, test_server)
    assert [check["target_id"] for check in checks] == [http_target.id]

    calls: list[tuple[str, float]] = []

    def fake_probe(url: str, *, timeout: float):
        calls.append((url, timeout))
        return monitoring_operator_service.CheckOutcome(True, 25.0, 200, None)

    monkeypatch.setattr(monitoring_operator_service, "_http_probe", fake_probe)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
    result = monitoring_probe_service.run_panel_customer_https_checks(
        db, now=now, commit=True
    )
    assert result == {"checked": 1, "inserted": 1, "skipped": 0}
    assert calls == [("https://example.test/health", 5.0)]
    db.expire_all()
    fresh = db.get(MonitoringTarget, https_target.id)
    assert fresh is not None
    assert fresh.last_status == "ok"
    assert fresh.last_latency_ms == 25.0
    sample = (
        db.query(MonitoringProbeSample)
        .filter(MonitoringProbeSample.target_id == https_target.id)
        .one()
    )
    assert sample.source == "panel"
    assert sample.success is True

    second = monitoring_probe_service.run_panel_customer_https_checks(
        db, now=now + timedelta(seconds=5), force=False, commit=True
    )
    assert second == {"checked": 0, "inserted": 0, "skipped": 1}

    # Modul aus: keine Pruefung, keine Proben.
    _set_setting(db, "monitoring_customer_enabled", "false")
    off = monitoring_probe_service.run_panel_customer_https_checks(
        db, now=now + timedelta(hours=1), force=True, commit=True
    )
    assert off == {"checked": 0, "inserted": 0, "skipped": 0}


# ── Betreiber-Statusseite: Sichtbarkeit und Wartungsfilter ───────────────────


def test_operator_status_hides_customer_maintenance_and_private_targets(
    db: Session, regular_user: User, test_server: Server
) -> None:
    operator_page = status_page_service.ensure_operator_page(db)
    customer_page = _page_for(db, regular_user)
    now = datetime.now(timezone.utc)
    hidden = MonitoringTarget(
        scope="operator",
        probe_type="http",
        name="Interner Pruefpunkt",
        target_url="https://internal.example.test/health",
        enabled=True,
        public_visible=False,
    )
    visible = MonitoringTarget(
        scope="operator",
        probe_type="http",
        name="Oeffentlicher Pruefpunkt",
        target_url="https://public.example.test/health",
        enabled=True,
        public_visible=True,
        status_page_id=operator_page.id,
    )
    db.add_all([hidden, visible])
    db.flush()
    db.add(
        MonitoringProbeSample(
            target_id=visible.id,
            checked_at=now,
            success=True,
            latency_ms=10.0,
        )
    )
    db.flush()
    db.add_all(
        [
            MonitoringMaintenanceWindow(
                scope="server",
                server_id=test_server.id,
                user_id=regular_user.id,
                title="KUNDEN_WARTUNG_GEHEIM",
                public_reason="KUNDEN_GRUND_GEHEIM",
                starts_at=now - timedelta(minutes=5),
                ends_at=now + timedelta(hours=1),
                status="active",
            ),
            MonitoringMaintenanceWindow(
                scope="component",
                component_key="shop",
                user_id=None,
                title="Betreiber-Modul-Wartung",
                public_reason="Modul wird aktualisiert.",
                starts_at=now - timedelta(minutes=5),
                ends_at=now + timedelta(hours=1),
                status="active",
            ),
            MonitoringMaintenanceWindow(
                scope="server",
                server_id=test_server.id,
                user_id=None,
                title="Betreiber-Server-Wartung",
                public_reason="Kernel-Update.",
                starts_at=now - timedelta(minutes=5),
                ends_at=now + timedelta(hours=1),
                status="active",
            ),
        ]
    )
    db.commit()

    context = status_page_service.build_operator_context(db, operator_page)
    item_names = {
        item["name"] for group in context["groups"] for item in group["items"]
    }
    assert "Oeffentlicher Pruefpunkt" in item_names
    assert "Interner Pruefpunkt" not in item_names
    maintenance_titles = {item["title"] for item in context["active_maintenance"]}
    assert "Betreiber-Modul-Wartung" in maintenance_titles
    assert "Betreiber-Server-Wartung" in maintenance_titles
    assert "KUNDEN_WARTUNG_GEHEIM" not in maintenance_titles
    assert all(
        "KUNDEN_" not in str(item)
        for item in context["active_maintenance"]
        + context["planned_maintenance"]
    )
    # Auch die oeffentliche HTML-Seite enthaelt keine Kundenwartung.
    html_context = status_page_service.build_operator_context(db, operator_page)
    assert all("GEHEIM" not in item["title"] for item in html_context["active_maintenance"])


def test_managed_operator_targets_become_public_with_operator_page(
    db: Session,
) -> None:
    monitoring_operator_service.sync_operator_targets(db)
    page = db.query(MonitoringStatusPage).filter_by(scope="operator").one()
    managed = (
        db.query(MonitoringTarget)
        .filter(
            MonitoringTarget.scope == "operator",
            MonitoringTarget.target_key == "core:panel_api",
        )
        .one()
    )
    assert managed.public_visible is True
    assert managed.status_page_id == page.id


# ── Auto-Subdomain: nur mit bestaetigter Wildcard-Freigabe kanonisch ─────────


def test_auto_subdomain_canonical_only_when_wildcard_enabled(
    db: Session, regular_user: User
) -> None:
    _set_setting(db, "monitoring_status_base_domain", "status.example.de")
    page = _page_for(db, regular_user)
    # Standard: Wildcard-DNS/TLS nicht bestaetigt -> Pfad-Fallback.
    urls = status_page_service.public_urls(db, page)
    assert urls["auto_subdomain"] is None
    assert urls["canonical_url"] == "https://panel.example.de/s/user1"

    _set_setting(db, "monitoring_status_auto_subdomain_enabled", "true")
    page = _page_for(db, regular_user)
    urls = status_page_service.public_urls(db, page)
    assert urls["auto_subdomain"] == "user1.status.example.de"
    assert urls["canonical_url"] == "https://user1.status.example.de/"
    payload = status_page_service.page_admin_payload(db, page, user=regular_user)
    assert payload["auto_subdomain"] == "user1.status.example.de"
    assert payload["canonical_url"] == "https://user1.status.example.de/"

    _set_setting(db, "monitoring_status_base_domain", "")
    page = _page_for(db, regular_user)
    urls = status_page_service.public_urls(db, page)
    assert urls["auto_subdomain"] is None
    assert urls["canonical_url"] == "https://panel.example.de/s/user1"
