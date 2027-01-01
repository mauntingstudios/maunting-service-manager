"""Fokussierte Tests fuer Phase 4.5: oeffentliche SSR-Statusseiten.

Decken Betreiber- und Kundenansicht, SEO, Schalter-404, Sichtbarkeit,
Badge/Embed, Domain-Logik (Zone, Custom-Domain, Kollision, Quota), CSP,
Datenschutz (keine externen Assets, keine Leaks), Caddy-`output discard`
und die In-Memory-Drossel ohne IP-Speicherung ab.
"""

from __future__ import annotations

import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from config import settings

from models import (
    FrontendSettings,
    Incident,
    MonitoringMaintenanceWindow,
    MonitoringProbeSample,
    MonitoringRollupDaily,
    MonitoringStatusIncident,
    MonitoringStatusIncidentUpdate,
    MonitoringStatusPage,
    MonitoringTarget,
    Node,
    Server,
    User,
)
from services import (
    caddy_service,
    frontend_domain_service,
    monitoring_quota_service,
    status_page_service,
    status_rate_limit_service,
)
from services.panel_settings_service import PanelSettingsService

ROOT = Path(__file__).resolve().parents[2]


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _set_setting(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _reset_status_state(db: Session, monkeypatch):
    # All-in-one-Fallback (panel_url) testen; der getrennte API-Host hat eigene Tests.
    monkeypatch.setattr(settings, "api_url", "")
    status_rate_limit_service.reset_for_tests()
    for key in (
        "monitoring_operator_enabled",
        "monitoring_customer_enabled",
        "monitoring_status_base_domain",
        "monitoring_status_auto_subdomain_enabled",
        "cloudflare_default_zone",
        "panel_url",
        "brand_name",
    ):
        PanelSettingsService.delete(key, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()
    _set_setting(db, "monitoring_operator_enabled", "true")
    _set_setting(db, "monitoring_customer_enabled", "true")
    _set_setting(db, "panel_url", "https://panel.example.de")
    yield
    status_rate_limit_service.reset_for_tests()


def _epoch(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _make_operator_page(db: Session, **kwargs) -> MonitoringStatusPage:
    defaults = dict(
        scope="operator",
        owner_user_id=None,
        published=True,
        title="Maunting Status",
        description="Aktueller Status der Infrastruktur.",
    )
    defaults.update(kwargs)
    page = MonitoringStatusPage(**defaults)
    db.add(page)
    db.commit()
    db.refresh(page)
    return page


def _make_customer_page(db: Session, user: User, *, slug: str = "kunde-eins", published: bool = True) -> MonitoringStatusPage:
    page = MonitoringStatusPage(
        scope="customer",
        owner_user_id=user.id,
        slug=slug,
        title="Kunde Status",
        description="Status der veröffentlichten Server.",
        published=published,
    )
    db.add(page)
    db.commit()
    db.refresh(page)
    return page


def _make_server(db: Session, name: str, **kwargs) -> Server:
    defaults = dict(
        name=name,
        game_type="minecraft",
        install_dir="/srv/secret-install-path",
        container_name="msm-srv-secret-123",
        status="running",
    )
    defaults.update(kwargs)
    server = Server(**defaults)
    db.add(server)
    db.commit()
    db.refresh(server)
    return server


def _make_target(db: Session, **kwargs) -> MonitoringTarget:
    defaults = dict(
        scope="operator",
        probe_type="http",
        name="Web",
        enabled=True,
        public_visible=True,
        timeout_seconds=10,
    )
    defaults.update(kwargs)
    target = MonitoringTarget(**defaults)
    db.add(target)
    db.commit()
    db.refresh(target)
    return target


def _add_sample(
    db: Session,
    target: MonitoringTarget,
    *,
    success: bool = True,
    when: datetime | None = None,
    latency_ms: float = 12.5,
    maintenance: bool = False,
) -> None:
    db.add(
        MonitoringProbeSample(
            target_id=target.id,
            checked_at=when or datetime.now(timezone.utc),
            success=success,
            latency_ms=latency_ms,
            maintenance=maintenance,
        )
    )
    db.commit()


def _add_rollup(db: Session, target: MonitoringTarget, day: date, uptime: float, maintenance_minutes: float = 0.0) -> None:
    db.add(
        MonitoringRollupDaily(
            target_id=target.id,
            day=day,
            probe_count=10,
            success_count=int(round(uptime / 10)),
            uptime_percent=uptime,
            maintenance_minutes=maintenance_minutes,
        )
    )
    db.commit()


def _no_external_assets(html: str) -> None:
    import re

    lowered = html.lower()
    assert "<script" not in lowered
    assert 'src="http' not in lowered
    assert "url(http" not in lowered
    assert "@import" not in lowered
    assert "font-face" not in lowered
    # Jede absolute URL im HTML muss auf die eigene Panel-/Status-Domain zeigen.
    for url in re.findall(r"https?://[^\s\"'<>]+", html):
        assert url.startswith("https://panel.example.de"), url


# ── Betreiber-Seite: SSR, SEO, Status, Wartung, Vorfaelle, Uptime ────────────


def test_operator_status_ssr_seo_content_and_no_leaks(
    db: Session, client: TestClient, owner_user: User
) -> None:
    _set_setting(db, "brand_name", "Maunting")
    page = _make_operator_page(db)
    now = datetime.now(timezone.utc)

    node = Node(
        name="Node Nord",
        host="10.20.30.40",
        auth_token_enc="node-secret-token",
        status="online",
        last_heartbeat=now,
    )
    db.add(node)
    db.commit()

    web_target = _make_target(
        db,
        probe_type="http",
        name="Panel API",
        node_id=node.id,
        target_url="https://internal.host:8443/secret-health",
        target_host="10.20.30.40",
    )
    _add_sample(db, web_target, success=True)
    _add_rollup(db, web_target, now.date() - timedelta(days=1), 100.0)
    _add_rollup(db, web_target, now.date() - timedelta(days=2), 80.0)

    db.add(
        MonitoringMaintenanceWindow(
            scope="component",
            component_key="edge-network",
            title="Switch-Firmware",
            public_reason="Kurze Unterbrechung der Netzwerkkomponente.",
            operator_note="GEHEIMER_OPERATOR_NOTE",
            starts_at=now - timedelta(minutes=10),
            ends_at=now + timedelta(hours=1),
            status="active",
        )
    )
    db.add(
        MonitoringMaintenanceWindow(
            scope="panel",
            title="Geplantes Update",
            public_reason="Panel-Update am Wochenende.",
            operator_note="GEHEIMER_PLAN_NOTE",
            starts_at=now + timedelta(days=2),
            ends_at=now + timedelta(days=2, hours=1),
            status="scheduled",
        )
    )
    guardian = Incident(
        server_id=_make_server(db, "Interner Server").id,
        title="GUARDIAN_RAW_INCIDENT",
        description="GUARDIAN_COMMAND_OUTPUT_SECRET",
        type="crash",
        status="open",
        fingerprint="fp-1",
        attempts='[{"cmd": "docker logs secret"}]',
    )
    db.add(guardian)
    db.flush()
    incident = MonitoringStatusIncident(
        scope="operator",
        status_page_id=page.id,
        title="API-Verzögerung",
        summary="Antworten dauerten vorübergehend länger.",
        impact="minor",
        status="investigating",
        started_at=now - timedelta(hours=1),
        source_incident_id=guardian.id,
    )
    db.add(incident)
    db.flush()
    db.add(
        MonitoringStatusIncidentUpdate(
            incident_id=incident.id,
            status="investigating",
            message="Wir prüfen die Ursache.",
            created_at=now - timedelta(minutes=30),
        )
    )
    db.commit()

    res = client.get("/status")
    assert res.status_code == 200
    html = res.text
    assert "text/html" in res.headers["content-type"]
    assert "Alle Systeme betriebsbereit" in html
    assert "Panel API" in html
    assert "Node Nord" in html
    assert "Switch-Firmware" in html
    assert "Kurze Unterbrechung der Netzwerkkomponente." in html
    assert "Geplantes Update" in html
    assert "Panel-Update am Wochenende." in html
    assert "API-Verzögerung" in html
    assert "Antworten dauerten vorübergehend länger." in html
    assert "Wir prüfen die Ursache." in html
    assert "Uptime" in html
    assert "80.0 %" in html or "80 %" in html
    # SEO
    assert "<title>Maunting Status</title>" in html
    assert '<meta name="description" content="Aktueller Status der Infrastruktur.">' in html
    assert '<link rel="canonical" href="https://panel.example.de/status">' in html
    assert '<meta name="robots" content="index,follow">' in html
    assert '<meta property="og:title" content="Maunting Status">' in html
    assert 'property="og:description"' in html
    assert 'property="og:url" content="https://panel.example.de/status"' in html
    assert '<meta property="og:site_name" content="Maunting">' in html
    assert "<main" in html and "<section" in html and "<header" in html
    # Keine Leaks / keine externen Assets
    for forbidden in (
        "GUARDIAN_RAW_INCIDENT",
        "GUARDIAN_COMMAND_OUTPUT_SECRET",
        "GEHEIMER_OPERATOR_NOTE",
        "GEHEIMER_PLAN_NOTE",
        "internal.host",
        "10.20.30.40",
        "node-secret-token",
        "secret-health",
        "owner@test.de",
        "msm-srv-secret-123",
        "/srv/secret-install-path",
    ):
        assert forbidden not in html, forbidden
    _no_external_assets(html)
    assert 'href="/status/status.css' in html
    assert "set-cookie" not in {k.lower() for k in res.headers}


def test_status_page_shows_degraded_for_slow_success(
    db: Session, client: TestClient
) -> None:
    _make_operator_page(db)
    target = _make_target(db, probe_type="http", name="Langsame API")
    _add_sample(db, target, success=True, latency_ms=1200.0)
    res = client.get("/status")
    assert res.status_code == 200
    assert "Beeinträchtigt" in res.text
    assert "Alle Systeme betriebsbereit" not in res.text


def test_operator_status_escapes_html_and_handles_empty_state(
    db: Session, client: TestClient
) -> None:
    _make_operator_page(
        db,
        title='<script>alert("x")</script>',
        description='Beschreibung mit <b>HTML</b> & "Zitaten".',
    )
    res = client.get("/status")
    assert res.status_code == 200
    html = res.text
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html
    assert "Beschreibung mit &lt;b&gt;HTML&lt;/b&gt;" in html
    assert "Status wird ermittelt" in html
    _no_external_assets(html)


def test_operator_embed_and_self_hosted_badge(db: Session, client: TestClient) -> None:
    page = _make_operator_page(db)
    target = _make_target(db, probe_type="http", name="Web")
    _add_sample(db, target, success=True)

    embed = client.get("/status/embed")
    assert embed.status_code == 200
    ehtml = embed.text
    assert "Maunting" in ehtml
    assert "Alle Systeme betriebsbereit" in ehtml
    assert '<meta name="robots" content="noindex,nofollow">' in ehtml
    assert "/status/embed" not in ehtml  # kein Selbst-Frame, nur Link auf Statusseite
    assert 'rel="canonical"' in ehtml
    _no_external_assets(ehtml)

    badge = client.get("/status/badge.svg")
    assert badge.status_code == 200
    assert badge.headers["content-type"].startswith("image/svg+xml")
    svg = badge.text
    assert svg.lstrip().startswith("<svg")
    assert "Maunting" in svg
    assert "Alle Systeme betriebsbereit" in svg
    assert "<script" not in svg.lower()
    # xmlns ist eine XML-Namensraum-URI, kein externer Abruf.
    assert 'href="http' not in svg.lower()
    assert "<image" not in svg.lower()

    css = client.get("/status/status.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert "url(" not in css.text.lower()


def test_operator_switch_off_returns_404_for_page_embed_and_badge(
    db: Session, client: TestClient
) -> None:
    _make_operator_page(db)
    _set_setting(db, "monitoring_operator_enabled", "false")
    assert client.get("/status").status_code == 404
    assert client.get("/status/embed").status_code == 404
    assert client.get("/status/badge.svg").status_code == 404
    # Schalter aus: CSS bleibt statisches Asset, Kunden lebt weiter
    _set_setting(db, "monitoring_customer_enabled", "true")
    assert client.get("/status/status.css").status_code == 200


# ── Kunden-Seite: genau eine Seite, gestapelte Server, Sichtbarkeit ──────────


def test_customer_status_stacks_servers_respects_visibility_and_quota_depth(
    db: Session, client: TestClient, regular_user: User, monkeypatch
) -> None:
    page = _make_customer_page(db, regular_user, slug="kunde-eins", published=True)
    server_a = _make_server(db, "MC Alpha")
    server_b = _make_server(db, "MC Beta")
    now = datetime.now(timezone.utc)

    alpha = _make_target(
        db,
        scope="customer",
        user_id=regular_user.id,
        server_id=server_a.id,
        status_page_id=page.id,
        name="Alpha Web",
        target_url="https://private.example:9000/secret",
        target_host="192.168.1.50",
    )
    beta = _make_target(
        db,
        scope="customer",
        user_id=regular_user.id,
        server_id=server_b.id,
        status_page_id=page.id,
        name="Beta Query",
    )
    hidden = _make_target(
        db,
        scope="customer",
        user_id=regular_user.id,
        server_id=server_b.id,
        status_page_id=page.id,
        name="Nicht oeffentlich",
        public_visible=False,
    )
    _add_sample(db, alpha, success=False)
    _add_sample(db, beta, success=True)
    _add_sample(db, hidden, success=True)

    db.add(
        MonitoringMaintenanceWindow(
            scope="server",
            server_id=server_a.id,
            title="Server-Wartung Alpha",
            public_reason="Speicher-Upgrade.",
            operator_note="GEHEIMER_KUNDEN_NOTE",
            starts_at=now - timedelta(minutes=5),
            ends_at=now + timedelta(hours=2),
            status="active",
        )
    )
    db.add(
        MonitoringStatusIncident(
            scope="customer",
            status_page_id=page.id,
            owner_user_id=regular_user.id,
            title="Kurze Störung Alpha",
            summary="Neustart erforderlich.",
            impact="major",
            status="resolved",
            started_at=now - timedelta(days=1),
            resolved_at=now - timedelta(hours=20),
        )
    )
    db.commit()
    _add_rollup(db, alpha, now.date(), 98.0)

    monkeypatch.setattr(
        monitoring_quota_service,
        "resolve",
        lambda _db, _user: SimpleNamespace(
            monitoring_uptime_history_days=14,
            monitoring_custom_domain_enabled=True,
        ),
    )

    res = client.get("/s/kunde-eins")
    assert res.status_code == 200
    html = res.text
    assert "MC Alpha" in html and "MC Beta" in html
    assert "Server-Wartung Alpha" in html
    assert "Speicher-Upgrade." in html
    assert "Wartung" in html
    assert "Kurze Störung Alpha" in html
    assert "Neustart erforderlich." in html
    # Uptime-Leisten bis zur Stufe (14 Tage je Server, 2 Server)
    assert html.count('class="uptime-day ') == 28
    assert "14 Tage" in html
    # SEO
    assert "<title>Kunde Status – Status</title>" in html
    assert '<meta name="description" content="Status der veröffentlichten Server.">' in html
    assert f'<link rel="canonical" href="https://panel.example.de/{server_a.id}/status">' in html
    assert '<meta name="robots" content="index,follow">' in html
    assert 'property="og:url"' in html
    # Sichtbarkeit + keine Leaks + kein Branding/Widget
    for forbidden in (
        "Nicht oeffentlich",
        "GEHEIMER_KUNDEN_NOTE",
        "192.168.1.50",
        "private.example",
        "secret",
        "user1@test.de",
        "msm-srv-secret-123",
        "/srv/secret-install-path",
        "Maunting Service Manager",
        "/status/embed",
        "/status/badge.svg",
    ):
        assert forbidden not in html, forbidden
    _no_external_assets(html)


@pytest.mark.parametrize("scope", ["node", "component", "panel"])
def test_customer_status_includes_effective_node_component_and_panel_maintenance(
    db: Session, regular_user: User, scope: str
) -> None:
    page = _make_customer_page(db, regular_user, slug=f"wartung-{scope}")
    now = datetime.now(timezone.utc)
    node = Node(
        name="Node West",
        host="10.0.0.2",
        auth_token_enc="enc",
        status="online",
        last_heartbeat=now,
    )
    db.add(node)
    db.flush()
    server = _make_server(db, "MC Wartung", node_id=node.id)
    target_kwargs = dict(
        scope="customer",
        user_id=regular_user.id,
        server_id=server.id,
        status_page_id=page.id,
        name="Dienst",
    )
    if scope == "component":
        target_kwargs.update(
            probe_type="module_check", target_key="module:docs_collab"
        )
    target = _make_target(db, **target_kwargs)
    _add_sample(db, target, success=True)
    window_kwargs: dict = dict(
        scope=scope,
        title=f"{scope}-Wartung",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(hours=1),
        status="active",
    )
    if scope == "node":
        window_kwargs["node_id"] = node.id
    elif scope == "component":
        window_kwargs["component_key"] = "docs"
    db.add(MonitoringMaintenanceWindow(**window_kwargs))
    db.commit()

    context = status_page_service.build_customer_context(db, page, regular_user)
    assert context["cards"][0]["status"] == "maintenance"
    assert context["overall"]["status"] == "maintenance"
    assert [item["title"] for item in context["active_maintenance"]] == [
        f"{scope}-Wartung"
    ]


def test_operator_status_applies_mapped_component_and_server_node_maintenance(
    db: Session, regular_user: User
) -> None:
    page = _make_operator_page(db)
    now = datetime.now(timezone.utc)
    node = Node(
        name="Node Sued",
        host="10.0.0.3",
        auth_token_enc="enc",
        status="online",
        last_heartbeat=now,
    )
    db.add(node)
    db.flush()
    server = _make_server(db, "Kunde Server", node_id=node.id)
    docs_target = _make_target(
        db,
        probe_type="module_check",
        target_key="module:docs_collab",
        name="Dokumente-Collab (Hocuspocus)",
    )
    linked_target = _make_target(
        db,
        probe_type="http",
        name="Kunden-API",
        server_id=server.id,
    )
    _add_sample(db, docs_target, success=True)
    _add_sample(db, linked_target, success=True)
    db.add_all(
        [
            MonitoringMaintenanceWindow(
                scope="component",
                component_key="docs",
                title="Doku-Wartung",
                starts_at=now - timedelta(minutes=5),
                ends_at=now + timedelta(hours=1),
                status="active",
            ),
            MonitoringMaintenanceWindow(
                scope="node",
                node_id=node.id,
                title="Node-Wartung",
                starts_at=now - timedelta(minutes=5),
                ends_at=now + timedelta(hours=1),
                status="active",
            ),
        ]
    )
    db.commit()

    context = status_page_service.build_operator_context(db, page)
    items = {
        item["name"]: item
        for group in context["groups"]
        for item in group["items"]
    }
    assert items["Dokumente-Collab (Hocuspocus)"]["status"] == "maintenance"
    assert items["Kunden-API"]["status"] == "maintenance"
    assert items["Node Sued"]["status"] == "maintenance"


def test_status_pages_keep_last_maintenance_probe_after_window_end(
    db: Session, regular_user: User
) -> None:
    operator_page = _make_operator_page(db)
    customer_page = _make_customer_page(db, regular_user, slug="wartung-vorbei")
    now = datetime.now(timezone.utc)
    operator_target = _make_target(db, probe_type="http", name="Ops-Dienst")
    _add_sample(
        db,
        operator_target,
        success=False,
        latency_ms=0.0,
        when=now,
        maintenance=True,
    )
    server = _make_server(db, "MC Vorbei")
    customer_target = _make_target(
        db,
        scope="customer",
        user_id=regular_user.id,
        server_id=server.id,
        status_page_id=customer_page.id,
        name="Kunden-Dienst",
    )
    _add_sample(
        db,
        customer_target,
        success=False,
        latency_ms=0.0,
        when=now,
        maintenance=True,
    )
    db.commit()

    operator_context = status_page_service.build_operator_context(db, operator_page)
    operator_items = {
        item["name"]: item
        for group in operator_context["groups"]
        for item in group["items"]
    }
    assert operator_items["Ops-Dienst"]["status"] == "maintenance"
    assert operator_context["overall"]["status"] == "maintenance"

    customer_context = status_page_service.build_customer_context(
        db, customer_page, regular_user
    )
    assert customer_context["cards"][0]["status"] == "maintenance"
    assert customer_context["overall"]["status"] == "maintenance"


def test_customer_page_requires_publication_and_switch(db: Session, client: TestClient, regular_user: User) -> None:
    page = _make_customer_page(db, regular_user, slug="kunde-eins", published=False)
    assert client.get("/s/kunde-eins").status_code == 404
    page.published = True
    db.commit()
    assert client.get("/s/kunde-eins").status_code == 200
    assert client.get("/s/gibt-es-nicht").status_code == 404

    _set_setting(db, "monitoring_customer_enabled", "false")
    assert client.get("/s/kunde-eins").status_code == 404
    # Betreiber laeuft weiter
    _make_operator_page(db)
    assert client.get("/status").status_code == 200
    assert client.get("/status/embed").status_code == 200
    assert client.get("/status/badge.svg").status_code == 200


def test_operator_switch_does_not_break_customer_page(db: Session, client: TestClient, regular_user: User) -> None:
    _make_customer_page(db, regular_user, slug="kunde-eins", published=True)
    _set_setting(db, "monitoring_operator_enabled", "false")
    assert client.get("/status").status_code == 404
    assert client.get("/s/kunde-eins").status_code == 200


# ── CSP, robots, sitemap ────────────────────────────────────────────────────


def test_status_csp_strict_and_embed_framing_exception(db: Session, client: TestClient) -> None:
    _make_operator_page(db)
    res = client.get("/status")
    csp = res.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["referrer-policy"] == "no-referrer"

    embed = client.get("/status/embed")
    ecsp = embed.headers["content-security-policy"]
    assert "default-src 'self'" in ecsp
    assert "frame-ancestors *" in ecsp
    assert "x-frame-options" not in {k.lower() for k in embed.headers}

    # Normale Panel-API behaelt ihre bisherige CSP
    health = client.get("/api/health")
    assert "frame-ancestors 'none'" in health.headers["content-security-policy"]
    assert health.headers["x-frame-options"] == "DENY"


def test_customer_status_page_uses_server_id_path_fallback(
    db: Session, client: TestClient, regular_user: User, test_server: Server
) -> None:
    page = _make_customer_page(db, regular_user, slug="mein-status", published=True)
    target = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name="Spielserver",
        user_id=regular_user.id,
        server_id=test_server.id,
        status_page_id=page.id,
        target_host="127.0.0.1",
        target_port=25565,
        public_visible=True,
        enabled=True,
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    urls = status_page_service.public_urls(db, page)
    assert urls["path_url"] == f"/{test_server.id}/status"
    assert urls["server_path_url"] == f"/{test_server.id}/status"
    assert urls["canonical_url"] == f"https://panel.example.de/{test_server.id}/status"

    res = client.get(f"/{test_server.id}/status")
    assert res.status_code == 200
    assert "Kunde Status" in res.text
    # Unbekannte IDs liefern weiterhin 404.
    assert client.get("/999999/status").status_code == 404


def test_robots_and_sitemap_only_published_pages(db: Session, client: TestClient, regular_user: User) -> None:
    _make_operator_page(db)
    _make_customer_page(db, regular_user, slug="kunde-sichtbar", published=True)
    _make_customer_page(db, _create_other_user(db), slug="entwurf", published=False)

    robots = client.get("/status/robots.txt")
    assert robots.status_code == 200
    assert "User-agent: *" in robots.text
    assert "Disallow: /api/" in robots.text
    assert "Sitemap: https://panel.example.de/status/sitemap.xml" in robots.text

    sitemap = client.get("/status/sitemap.xml")
    assert sitemap.status_code == 200
    assert "application/xml" in sitemap.headers["content-type"]
    assert "<loc>https://panel.example.de/status</loc>" in sitemap.text
    assert "<loc>https://panel.example.de/s/kunde-sichtbar</loc>" in sitemap.text
    assert "entwurf" not in sitemap.text


# ── Domain-Zone, Custom-Domain, Kollision, Quota, Settings ──────────────────


def test_status_zone_setting_and_auto_subdomain_fallback(
    db: Session, client: TestClient, owner_cookies: dict, csrf_token: str
) -> None:
    _set_setting(db, "cloudflare_default_zone", "panel.example.de")
    created = client.get("/api/monitoring/status-page", cookies=owner_cookies)
    assert created.status_code == 200
    body = created.json()
    assert body["slug"] == "owner"
    assert body["auto_subdomain"] is None
    assert body["path_url"] == "/s/owner"
    assert body["canonical_url"] == "https://panel.example.de/s/owner"

    save = client.post(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "monitoring_status_base_domain": "status.example.de",
            "monitoring_status_auto_subdomain_enabled": True,
        },
    )
    assert save.status_code == 200
    PanelSettingsService.invalidate_cache()
    assert PanelSettingsService.get("monitoring_status_base_domain") == "status.example.de"
    assert PanelSettingsService.get("monitoring_status_auto_subdomain_enabled") == "true"

    got = client.get("/api/monitoring/status-page", cookies=owner_cookies).json()
    assert got["auto_subdomain"] == "owner.status.example.de"
    assert got["canonical_url"] == "https://owner.status.example.de/"
    assert frontend_domain_service.resolve_status_base_domain() == "status.example.de"

    # Ohne bestaetigte Wildcard-DNS/TLS bleibt der Pfad kanonisch.
    off = client.post(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"monitoring_status_auto_subdomain_enabled": False},
    )
    assert off.status_code == 200
    PanelSettingsService.invalidate_cache()
    path_only = client.get("/api/monitoring/status-page", cookies=owner_cookies).json()
    assert path_only["auto_subdomain"] is None
    assert path_only["canonical_url"] == "https://panel.example.de/s/owner"

    # Leere Zone + keine Fallback-Zone -> Pfad-Fallback
    PanelSettingsService.delete("cloudflare_default_zone", db=db)
    db.commit()
    client.post(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"monitoring_status_base_domain": ""},
    )
    PanelSettingsService.invalidate_cache()
    fallback = client.get("/api/monitoring/status-page", cookies=owner_cookies).json()
    assert fallback["auto_subdomain"] is None
    assert fallback["canonical_url"] == "https://panel.example.de/s/owner"

    # Ungueltige Zone wird abgelehnt
    bad = client.post(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"monitoring_status_base_domain": "localhost"},
    )
    assert bad.status_code == 400


def test_custom_status_domain_set_collision_verify_remove_and_caddy(
    db: Session, client: TestClient, owner_cookies: dict, csrf_token: str, test_server: Server, monkeypatch
) -> None:
    _set_setting(db, "panel_url", "https://panel.example.de")
    db.add(
        FrontendSettings(
            server_id=test_server.id,
            domain="used.example.de",
            webhook_url_token=f"tok-{uuid4().hex}",
        )
    )
    db.commit()

    # Panel-Domain und reservierte Namen sind verboten
    for bad_domain in ("panel.example.de", "localhost", "status.local"):
        r_bad = client.put(
            "/api/monitoring/operator/status-page/domain",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={"domain": bad_domain},
        )
        assert r_bad.status_code == 400, bad_domain

    r_set = client.put(
        "/api/monitoring/operator/status-page/domain",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "status.example.de"},
    )
    assert r_set.status_code == 200
    body = r_set.json()
    assert body["custom_domain"] == "status.example.de"
    assert body["custom_domain_verified"] is False
    assert body["expected_txt_host"] == "_msm-verify.status.example.de"
    assert body["expected_txt_value"].startswith("msm-verify=")
    token = body["custom_domain_verification_token"]

    # Kollision mit bestehendem Frontend
    r_col = client.put(
        "/api/monitoring/operator/status-page/domain",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "used.example.de"},
    )
    assert r_col.status_code == 409

    # Kollision mit anderer Statusseite
    other = _make_customer_page(db, db.get(User, 1) or _create_other_user(db), slug="andere")
    other.custom_domain = "belegt.example.de"
    db.commit()
    r_col2 = client.put(
        "/api/monitoring/operator/status-page/domain",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "belegt.example.de"},
    )
    assert r_col2.status_code == 409

    # Verifikation: zuerst ohne Datensaetze -> Fehlschlag
    captured: dict[str, str] = {}

    def fake_lookup_txt(host: str) -> list[str]:
        return [f"msm-verify={token}"] if host == "_msm-verify.status.example.de" else []

    def fake_lookup_a(host: str) -> list[str]:
        if host in ("panel.example.de", "status.example.de"):
            return ["203.0.113.10"]
        return []

    def fake_apply(page_id: int, config_text: str):
        captured["page_id"] = str(page_id)
        captured["config"] = config_text
        return caddy_service.ApplyVhostResult(True, "")

    monkeypatch.setattr(frontend_domain_service, "_default_lookup_txt", lambda _h: [])
    monkeypatch.setattr(frontend_domain_service, "_default_lookup_a", lambda _h: [])
    monkeypatch.setattr(caddy_service, "remove_status_vhost", lambda _id: True)
    fail = client.post(
        "/api/monitoring/operator/status-page/domain/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert fail.status_code == 200
    assert fail.json()["verified"] is False
    assert fail.json()["txt_ok"] is False

    monkeypatch.setattr(frontend_domain_service, "_default_lookup_txt", fake_lookup_txt)
    monkeypatch.setattr(frontend_domain_service, "_default_lookup_a", fake_lookup_a)
    monkeypatch.setattr(caddy_service, "apply_status_vhost", fake_apply)
    ok = client.post(
        "/api/monitoring/operator/status-page/domain/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert ok.status_code == 200
    data = ok.json()
    assert data["verified"] is True
    assert data["txt_ok"] is True and data["a_ok"] is True
    assert data["caddy_applied"] is True
    assert "status.example.de {" in captured["config"]
    assert "output discard" in captured["config"]
    assert "reverse_proxy 127.0.0.1:8000" in captured["config"]

    reloaded = client.get("/api/monitoring/operator/status-page", cookies=owner_cookies).json()
    assert reloaded["custom_domain_verified"] is True
    assert reloaded["canonical_url"] == "https://status.example.de/"

    removed = client.delete(
        "/api/monitoring/operator/status-page/domain",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert removed.status_code == 200
    assert removed.json()["custom_domain"] is None
    assert removed.json()["custom_domain_verified"] is False


def _create_other_user(db: Session) -> User:
    from services.auth_service import AuthService

    user = AuthService.create_user(db, f"andere-{uuid4().hex[:6]}", f"andere-{uuid4().hex[:6]}@test.de", "Pass12345!")
    db.commit()
    db.refresh(user)
    return user


def test_customer_domain_quota_gate_and_permission(
    db: Session, client: TestClient, owner_cookies: dict, user_cookies: dict, regular_user: User, monkeypatch
) -> None:
    # Ohne monitoring.status_page.manage kein Zugriff
    denied = client.get("/api/monitoring/status-page", cookies=user_cookies)
    assert denied.status_code == 403

    # Stufe ohne Custom-Domain -> 403 trotz Owner-Recht
    monkeypatch.setattr(
        monitoring_quota_service,
        "resolve",
        lambda _db, _user: SimpleNamespace(
            monitoring_custom_domain_enabled=False,
            monitoring_uptime_history_days=7,
        ),
    )
    res = client.put(
        "/api/monitoring/status-page/domain",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "mein-status.example.de"},
    )
    assert res.status_code == 403

    # Publish/Hide ueber die Statusseite
    hidden = client.put(
        "/api/monitoring/status-page",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"published": False, "title": "Meine Statusseite"},
    )
    assert hidden.status_code == 200
    assert hidden.json()["published"] is False
    assert client.get("/s/owner").status_code == 404

    shown = client.put(
        "/api/monitoring/status-page",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"published": True},
    )
    assert shown.status_code == 200
    assert client.get("/s/owner").status_code == 200


def test_api_host_liefert_statuspfade_trotz_status_zone(
    db: Session, client: TestClient, owner_user: User, regular_user: User, monkeypatch
) -> None:
    # Getrenntes Hosting: api.example.de liegt unter derselben Zone wie die
    # Status-Subdomains, ist aber die Backend-Origin und darf nie als
    # unbekannter Status-Host geblockt werden.
    monkeypatch.setattr(settings, "api_url", "https://api.example.de")
    _set_setting(db, "monitoring_status_base_domain", "example.de")
    _make_operator_page(db)
    _make_customer_page(db, regular_user, slug="kunde-api", published=True)
    api_host = {"host": "api.example.de"}

    assert client.get("/status", headers=api_host).status_code == 200
    assert client.get("/status/embed", headers=api_host).status_code == 200
    assert client.get("/status/badge.svg", headers=api_host).status_code == 200
    assert client.get("/s/kunde-api", headers=api_host).status_code == 200

    with pytest.raises(HTTPException) as exc:
        frontend_domain_service.normalize_domain("api.example.de")
    assert exc.value.status_code == 400


def test_host_middleware_routes_auto_subdomain_and_custom_domain(
    db: Session, client: TestClient, owner_user: User, regular_user: User
) -> None:
    _set_setting(db, "monitoring_status_base_domain", "status.example.de")
    _make_operator_page(db)
    _make_customer_page(db, regular_user, slug="kunde-host", published=True)

    auto = client.get("/", headers={"host": "kunde-host.status.example.de"})
    assert auto.status_code == 200
    assert "Kunde Status" in auto.text
    assert client.get("/", headers={"host": "fehlt.status.example.de"}).status_code == 404

    operator = db.query(MonitoringStatusPage).filter(MonitoringStatusPage.scope == "operator").one()
    operator.custom_domain = "status.betreiber.example"
    operator.custom_domain_verified = True
    db.commit()
    custom = client.get("/", headers={"host": "status.betreiber.example"})
    assert custom.status_code == 200
    assert "Maunting.Status" not in custom.text
    assert "Maunting Status" in custom.text
    assert client.get("/badge.svg", headers={"host": "status.betreiber.example"}).status_code == 200


def test_status_hosts_only_serve_status_paths_and_vhost_limits_paths(
    db: Session, client: TestClient, regular_user: User
) -> None:
    _set_setting(db, "monitoring_status_base_domain", "status.example.de")
    _make_operator_page(db)
    customer = _make_customer_page(db, regular_user, slug="kunde-host", published=True)
    customer.custom_domain = "status.kunde.example"
    customer.custom_domain_verified = True
    db.commit()
    operator = db.query(MonitoringStatusPage).filter(MonitoringStatusPage.scope == "operator").one()
    operator.custom_domain = "status.betreiber.example"
    operator.custom_domain_verified = True
    db.commit()

    # Automatische Subdomain: nur Statuspfade, nie Panel
    auto_host = {"host": "kunde-host.status.example.de"}
    assert client.get("/", headers=auto_host).status_code == 200
    assert client.get("/status/status.css", headers=auto_host).status_code == 200
    assert client.get("/s/kunde-host", headers=auto_host).status_code == 200
    for blocked in (
        "/login",
        "/api/monitoring/maintenance/public",
        "/assets/index.js",
        "/status",
        "/s/andere",
        "/badge.svg",
    ):
        assert client.get(blocked, headers=auto_host).status_code == 404, blocked
    assert client.post("/", headers=auto_host).status_code == 404
    assert client.get("/login", headers={"host": "fehlt.status.example.de"}).status_code == 404

    # Kunden-Custom-Domain: nur eigene Statusseite
    customer_host = {"host": "status.kunde.example"}
    assert client.get("/", headers=customer_host).status_code == 200
    assert client.get("/status/status.css", headers=customer_host).status_code == 200
    for blocked in (
        "/login",
        "/api/settings/public",
        "/assets/index.js",
        "/status",
        "/badge.svg",
    ):
        assert client.get(blocked, headers=customer_host).status_code == 404, blocked

    # Betreiber-Custom-Domain: Statuspfade inkl. Badge, aber kein Panel
    operator_host = {"host": "status.betreiber.example"}
    assert client.get("/", headers=operator_host).status_code == 200
    assert client.get("/badge.svg", headers=operator_host).status_code == 200
    assert client.get("/status/status.css", headers=operator_host).status_code == 200
    for blocked in (
        "/login",
        "/api/settings/public",
        "/assets/index.js",
        "/s/kunde-host",
    ):
        assert client.get(blocked, headers=operator_host).status_code == 404, blocked

    # Panel-Host bleibt unveraendert erreichbar
    assert client.get("/api/health").status_code == 200

    vhost = caddy_service.generate_status_vhost(
        "status.example.de", page_id=7, scope="operator", server_name="Maunting"
    )
    assert "request_body {" in vhost
    assert "max_size 1MB" in vhost
    assert "handle /badge.svg {" in vhost
    assert "handle /favicon.ico {" in vhost
    assert "handle /apple-touch-icon.png {" in vhost
    assert "handle /status* {" in vhost
    assert "handle /s/* {" in vhost
    assert "handle {" in vhost
    assert "respond 404" in vhost


# ── Caddy / Datenschutz / Rate-Limit ─────────────────────────────────────────


def test_caddy_status_vhost_and_installer_disable_access_logging_with_output_discard() -> None:
    vhost = caddy_service.generate_status_vhost(
        "status.example.de", page_id=7, scope="operator", server_name="Maunting"
    )
    assert "status.example.de {" in vhost
    assert "log {" in vhost
    assert "output discard" in vhost
    assert "reverse_proxy 127.0.0.1:8000" in vhost
    assert "Statusseite #7" in vhost

    template = (ROOT / "Caddyfile.template").read_text(encoding="utf-8")
    installer = (ROOT / "install.sh").read_text(encoding="utf-8")
    updater = (ROOT / "update.sh").read_text(encoding="utf-8")
    for name, text in (("Caddyfile.template", template), ("install.sh", installer)):
        assert "handle /status*" in text, name
        assert "handle /s/*" in text, name
        assert "output discard" in text, name
        assert text.count("output discard") >= 3 if name == "install.sh" else True

    for name, text in (
        ("backend/scripts/msm-caddy", (ROOT / "backend" / "scripts" / "msm-caddy").read_text(encoding="utf-8")),
        ("install.sh", installer),
        ("update.sh", updater),
    ):
        assert "apply-status)" in text, name
        assert "remove-status)" in text, name
        assert 'status_${PAGE_ID}.conf' in text, name
        assert "ensure_caddy_log_ownership()" in text, name
        assert "validate_caddyfile()" in text, name
        assert "su -s /bin/sh caddy -c" in text, name
    assert "output discard" in updater


def test_rate_limit_uses_salted_in_memory_buckets_with_ttl_and_no_ip(
    monkeypatch,
) -> None:
    status_rate_limit_service.reset_for_tests()
    clock = {"now": 1000.0}
    monkeypatch.setattr(status_rate_limit_service, "_clock", lambda: clock["now"])
    monkeypatch.setattr(status_rate_limit_service, "MAX_REQUESTS_PER_WINDOW", 2)
    monkeypatch.setattr(status_rate_limit_service, "WINDOW_SECONDS", 30)

    ip = "203.0.113.77"
    assert status_rate_limit_service.pruefe_anfrage(ip) == (True, 0)
    assert status_rate_limit_service.pruefe_anfrage(ip) == (True, 0)
    allowed, retry_after = status_rate_limit_service.pruefe_anfrage(ip)
    assert allowed is False
    assert 1 <= retry_after <= 30

    buckets = status_rate_limit_service._buckets
    assert len(buckets) == 1
    key = next(iter(buckets))
    assert key != ip
    assert ip not in key
    assert len(key) == 64
    assert ip not in repr(buckets)
    assert "203.0.113.77" not in repr(status_rate_limit_service._salt)

    # TTL: nach Ablauf ist der Bucket weg und die Anfrage wieder erlaubt
    clock["now"] += 31
    assert status_rate_limit_service.pruefe_anfrage(ip) == (True, 0)
    assert len(status_rate_limit_service._buckets) == 1
    clock["now"] += 31
    assert status_rate_limit_service.pruefe_anfrage("198.51.100.4") == (True, 0)
    assert len(status_rate_limit_service._buckets) == 1

    # Reset (Salt-Rotation) verwirft Buckets
    status_rate_limit_service.reset_for_tests()
    assert status_rate_limit_service._buckets == {}


def test_status_endpoint_rate_limit_returns_429_with_retry_after(
    db: Session, client: TestClient, monkeypatch
) -> None:
    _make_operator_page(db)
    status_rate_limit_service.reset_for_tests()
    monkeypatch.setattr(status_rate_limit_service, "MAX_REQUESTS_PER_WINDOW", 1)
    first = client.get("/status")
    assert first.status_code == 200
    second = client.get("/status")
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1


def test_status_page_title_rejects_control_characters_and_caddy_comment_is_sanitized(
    db: Session, client: TestClient, owner_cookies: dict
) -> None:
    _make_operator_page(db)
    for bad_title in ("Status\nfoo { respond 200 }", "Status\tTab", "Status\r\nX"):
        res = client.put(
            "/api/monitoring/operator/status-page",
            cookies=owner_cookies,
            headers=_csrf(owner_cookies),
            json={"title": bad_title},
        )
        assert res.status_code == 400, bad_title

    ok = client.put(
        "/api/monitoring/operator/status-page",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"title": "Mein Status"},
    )
    assert ok.status_code == 200
    assert ok.json()["title"] == "Mein Status"

    vhost = caddy_service.generate_status_vhost(
        "status.example.de",
        page_id=3,
        scope="operator",
        server_name="Titel\n{ respond 200 }",
    )
    lines = vhost.splitlines()
    assert lines[0] == "# Managed by MSM: Statusseite #3 (Betreiber) - Titel { respond 200 }"
    assert lines[1] == "status.example.de {"
    assert "\r" not in vhost

    with pytest.raises(ValueError):
        caddy_service.generate_status_vhost(
            "evil.example.de\n{ respond 200 }", page_id=3, scope="operator"
        )
    rejected = caddy_service.apply_status_vhost(3, "evil.example.de\n{ respond 200 }\n")
    assert rejected.success is False
    assert "Status-Domain" in rejected.error


def test_custom_status_domain_apply_failure_removes_vhost(
    db: Session, client: TestClient, owner_cookies: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _make_operator_page(db)
    r_set = client.put(
        "/api/monitoring/operator/status-page/domain",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "status.example.de"},
    )
    assert r_set.status_code == 200
    token = r_set.json()["custom_domain_verification_token"]

    monkeypatch.setattr(
        frontend_domain_service,
        "_default_lookup_txt",
        lambda host: [f"msm-verify={token}"] if host == "_msm-verify.status.example.de" else [],
    )
    monkeypatch.setattr(
        frontend_domain_service,
        "_default_lookup_a",
        lambda host: ["203.0.113.10"] if host in ("panel.example.de", "status.example.de") else [],
    )
    removed: list[int] = []
    monkeypatch.setattr(
        caddy_service, "remove_status_vhost", lambda page_id: removed.append(page_id) or True
    )
    monkeypatch.setattr(
        caddy_service,
        "apply_status_vhost",
        lambda _page_id, _config: caddy_service.ApplyVhostResult(False, "caddy kaputt"),
    )
    res = client.post(
        "/api/monitoring/operator/status-page/domain/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert res.status_code == 200
    data = res.json()
    assert data["verified"] is False
    assert data["caddy_applied"] is False
    assert data["caddy_error"] == "caddy kaputt"
    assert removed == [page.id]
    reloaded = client.get("/api/monitoring/operator/status-page", cookies=owner_cookies).json()
    assert reloaded["custom_domain_verified"] is False


def test_apply_status_vhost_fallback_checks_validate_and_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "status_9.conf"
    monkeypatch.setattr(caddy_service, "_get_msm_caddy_bin", lambda: tmp_path / "missing-msm-caddy")
    monkeypatch.setattr(caddy_service, "get_status_vhost_path", lambda _id: target)
    monkeypatch.setattr(caddy_service, "is_caddy_available", lambda: True)
    monkeypatch.setattr(caddy_service.shutil, "which", lambda _name: None)
    config = caddy_service.generate_status_vhost("status.example.de", page_id=9, scope="operator")

    calls: list[list[str]] = []

    def fake_validate_fail(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[:2] == ["caddy", "validate"]:
            return subprocess.CompletedProcess(cmd, 1, "", "invalid config")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(caddy_service.subprocess, "run", fake_validate_fail)
    failed = caddy_service.apply_status_vhost(9, config)
    assert failed.success is False
    assert "invalid config" in failed.error
    assert not target.exists()
    assert calls and calls[0][:2] == ["caddy", "validate"]
    assert not any(cmd[:2] == ["caddy", "reload"] for cmd in calls)

    calls.clear()

    def fake_reload_fail(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[:2] == ["caddy", "validate"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 1, "", "reload failed")

    monkeypatch.setattr(caddy_service.subprocess, "run", fake_reload_fail)
    failed_reload = caddy_service.apply_status_vhost(9, config)
    assert failed_reload.success is False
    assert "reload failed" in failed_reload.error
    assert target.exists()
    assert any(cmd[:2] == ["caddy", "reload"] for cmd in calls)

    calls.clear()

    def fake_ok(cmd, **kwargs):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(caddy_service.subprocess, "run", fake_ok)
    ok = caddy_service.apply_status_vhost(9, config)
    assert ok.success is True
    assert target.exists()
    assert [cmd[:2] for cmd in calls] == [["caddy", "validate"], ["caddy", "reload"]]


# ── Branding, Favicon, Hintergrund, Saison, Mobile & Access-Log-Datenschutz ──


def _sample_png_bytes(color: tuple[int, int, int, int] = (25, 160, 210, 255)) -> bytes:
    import io
    from PIL import Image

    img = Image.new("RGBA", (96, 64), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_operator_branding_logo_and_derived_icons_in_realtime(
    db: Session, client: TestClient, owner_cookies: dict, csrf_token: str, tmp_path: Path, monkeypatch
) -> None:
    from services import branding_service, season_service

    monkeypatch.setattr(settings, "branding_dir", str(tmp_path / "branding"))
    monkeypatch.setattr(
        season_service,
        "_now",
        lambda: datetime(2026, 7, 15, 14, 0, tzinfo=timezone.utc),
    )
    _make_operator_page(db, title="")

    # Standard ohne Whitelabeling: echtes Logo + Favicon, kein nacktes "M"-Kaestchen
    std = client.get("/status")
    assert std.status_code == 200
    assert 'class="brand-logo"' in std.text
    assert 'class="brand-mark"' not in std.text
    assert '/status/brand-logo?v=' in std.text
    assert '<link rel="icon" href="/status/favicon.ico?v=' in std.text
    assert '<link rel="apple-touch-icon" href="/status/apple-touch-icon.png?v=' in std.text
    assert "style=" not in std.text.lower()
    _no_external_assets(std.text)

    # Whitelabel-Name + eigenes Logo hochladen
    headers = {"X-CSRF-Token": csrf_token}
    saved = client.post(
        "/api/settings",
        cookies=owner_cookies,
        headers=headers,
        json={
            "brand_name": "NordHost Cloud",
            "brand_tagline": "Zuverlaessiges Hosting",
            "brand_season_logo_mode": "disabled",
        },
    )
    assert saved.status_code == 200
    up = client.post(
        "/api/settings/branding/logo/default",
        cookies=owner_cookies,
        headers=headers,
        files={"file": ("nordhost.png", _sample_png_bytes(), "image/png")},
    )
    assert up.status_code == 200

    # Sofort beim naechsten Reload ohne Cache-Pause aktiv
    custom = client.get("/status")
    assert custom.status_code == 200
    assert "NordHost Cloud" in custom.text
    assert "Zuverlaessiges Hosting" in custom.text
    assert "Maunting Service Manager" not in custom.text
    assert 'class="brand-mark"' not in custom.text
    assert "/status/brand-logo?v=" in custom.text

    # Logo & abgeleitete Icons (ICO, Apple-Touch, 192px PNG)
    logo_res = client.get("/status/brand-logo")
    assert logo_res.status_code == 200
    assert logo_res.headers["content-type"] == "image/webp"
    assert logo_res.content[:4] == b"RIFF"

    fav_res = client.get("/status/favicon.ico")
    assert fav_res.status_code == 200
    assert fav_res.headers["content-type"] == "image/x-icon"
    assert fav_res.content[:4] == b"\x00\x00\x01\x00"
    assert "etag" in fav_res.headers
    etag = fav_res.headers["etag"]
    assert client.get("/status/favicon.ico", headers={"If-None-Match": etag}).status_code == 304

    apple_res = client.get("/status/apple-touch-icon.png")
    assert apple_res.status_code == 200
    assert apple_res.headers["content-type"] == "image/png"
    assert apple_res.content[:8] == b"\x89PNG\r\n\x1a\n"

    panel_icon = client.get("/api/settings/public/branding/icon/favicon.ico")
    assert panel_icon.status_code == 200
    assert panel_icon.content == fav_res.content
    assert client.get("/api/settings/public/branding/icon/invalid").status_code == 404

    # Bereinigen
    branding_service._icon_cache.clear()


def test_status_background_day_night_and_seasonal_sync(
    db: Session, client: TestClient, regular_user: User, monkeypatch
) -> None:
    from services import season_service

    _make_operator_page(db)
    _make_customer_page(db, regular_user, slug="kunde-bg", published=True)

    # Dezember, 21:30 -> Winter, Abend, Weihnachten aktiv
    monkeypatch.setattr(
        season_service,
        "_now",
        lambda: datetime(2026, 12, 18, 21, 30, tzinfo=timezone.utc),
    )
    op = client.get("/status")
    assert op.status_code == 200
    assert 'data-season="christmas"' in op.text
    assert "/status/background/winter/evening.jpg" in op.text
    assert "status-bg-overlay-abend" in op.text
    assert "/status/season-particle/christmas.png" in op.text
    _no_external_assets(op.text)

    # Kundenseite bekommt denselben Hintergrund & Saison, aber kein Betreiber-Branding
    cu = client.get("/s/kunde-bg")
    assert cu.status_code == 200
    assert 'data-season="christmas"' in cu.text
    assert "/status/background/winter/evening.jpg" in cu.text
    assert "/status/season-particle/christmas.png" in cu.text
    assert "/status/brand-logo" not in cu.text
    assert "Maunting Service Manager" not in cu.text
    _no_external_assets(cu.text)

    # Asset-Routen liefern die zentralen Bilder direkt und blocken Traversal/unbekannte Namen
    bg = client.get("/status/background/winter/evening.jpg")
    assert bg.status_code == 200
    assert bg.headers["content-type"] == "image/jpeg"
    assert bg.content[:3] == b"\xff\xd8\xff"
    particle = client.get("/status/season-particle/christmas.png")
    assert particle.status_code == 200
    assert particle.headers["content-type"] == "image/png"
    assert client.get("/status/background/evil/evening.jpg").status_code == 404
    assert client.get("/status/season-particle/unknown.png").status_code == 404

    # Juli, 09:00 -> Sommer, Morgen, keine Event-Saison
    monkeypatch.setattr(
        season_service,
        "_now",
        lambda: datetime(2026, 7, 15, 9, 0, tzinfo=timezone.utc),
    )
    summer = client.get("/status")
    assert summer.status_code == 200
    assert "data-season=" not in summer.text
    assert "/status/background/sommer/morning.jpg" in summer.text
    assert "status-bg-overlay-morgen" in summer.text


def test_custom_status_hosts_allow_assets_and_operator_favicon(
    db: Session, client: TestClient, regular_user: User
) -> None:
    _set_setting(db, "monitoring_status_base_domain", "status.example.de")
    operator = _make_operator_page(db)
    operator.custom_domain = "status.betreiber.example"
    operator.custom_domain_verified = True
    _make_customer_page(db, regular_user, slug="kunde-assets", published=True)
    db.commit()

    op_host = {"host": "status.betreiber.example"}
    assert client.get("/status/background/winter/night.jpg", headers=op_host).status_code == 200
    assert client.get("/status/season-particle/christmas.png", headers=op_host).status_code == 200
    assert client.get("/status/brand-logo", headers=op_host).status_code == 200
    assert client.get("/favicon.ico", headers=op_host).status_code == 200
    assert client.get("/apple-touch-icon.png", headers=op_host).status_code == 200

    cu_host = {"host": "kunde-assets.status.example.de"}
    assert client.get("/status/background/winter/night.jpg", headers=cu_host).status_code == 200
    assert client.get("/status/season-particle/christmas.png", headers=cu_host).status_code == 200
    assert client.get("/status/brand-logo", headers=cu_host).status_code == 404
    assert client.get("/favicon.ico", headers=cu_host).status_code == 404


def test_status_access_log_filter_server_csp_and_mobile_css(
    db: Session, client: TestClient, regular_user: User, test_server: Server
) -> None:
    import logging
    from main import StatusAccessLogFilter

    flt = StatusAccessLogFilter()
    for path in (
        "/status",
        "/status?foo=1",
        "/status/brand-logo?v=abc",
        "/status/favicon.ico",
        "/status/",
        "/s/kunde-eins",
        "/42/status",
        "/42/status/",
        "/robots.txt",
        "/sitemap.xml",
        "/badge.svg",
    ):
        rec = logging.LogRecord(
            name="uvicorn.access",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg='%s - "%s %s HTTP/%s" %d',
            args=("203.0.113.99:54321", "GET", path, "1.1", 200),
            exc_info=None,
        )
        assert flt.filter(rec) is False, path

    normal = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("203.0.113.99:54321", "GET", "/api/health", "1.1", 200),
        exc_info=None,
    )
    assert flt.filter(normal) is True

    # /{server_id}/status bekommt ebenfalls die strikte Status-CSP ohne Skripte
    page = _make_customer_page(db, regular_user, slug="csp-test", published=True)
    db.add(
        MonitoringTarget(
            scope="customer",
            probe_type="tcp",
            name="Server CSP",
            user_id=regular_user.id,
            server_id=test_server.id,
            status_page_id=page.id,
            public_visible=True,
            enabled=True,
        )
    )
    db.commit()
    res = client.get(f"/{test_server.id}/status")
    assert res.status_code == 200
    assert "script-src 'none'" in res.headers["content-security-policy"]
    assert res.headers["referrer-policy"] == "no-referrer"

    # Mobile Pixel-7-Schutz: kein min-width: 2px auf 90 Tagesbalken, overflow-x: clip aktiv
    css = client.get("/status/status.css").text
    assert "url(" not in css.lower()
    assert "overflow-x: clip" in css
    assert "min-width: 0;" in css
    assert "min-width: 2px" not in css
    assert "gap: 1px;" in css

def test_status_host_requests_are_excluded_from_access_log_including_custom_hosts(
    db: Session, client: TestClient, regular_user: User
) -> None:
    import asyncio
    import logging

    from main import StatusAccessLogFilter
    from middleware import status_host as status_host_mod
    from middleware.status_host import StatusHostMiddleware, is_status_host_request

    _set_setting(db, "monitoring_status_base_domain", "status.example.de")
    operator = _make_operator_page(db)
    operator.custom_domain = "status.betreiber.example"
    operator.custom_domain_verified = True
    db.commit()

    seen: list[bool] = []

    async def inner(scope, receive, send) -> None:
        seen.append(is_status_host_request())
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def noop_send(message) -> None:
        return None

    mw = StatusHostMiddleware(inner)

    async def run_status_hosts() -> None:
        for host in ("kunde-marke.status.example.de", "status.betreiber.example"):
            scope = {
                "type": "http",
                "method": "GET",
                "path": "/",
                "raw_path": b"/",
                "query_string": b"",
                "headers": [(b"host", host.encode("ascii"))],
            }
            await mw(scope, None, noop_send)

    asyncio.run(run_status_hosts())
    assert seen == [True, True]
    assert is_status_host_request() is False

    flt = StatusAccessLogFilter()

    def record(path: str, status: int = 404) -> logging.LogRecord:
        return logging.LogRecord(
            name="uvicorn.access",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg='%s - "%s %s HTTP/%s" %d',
            args=("203.0.113.99:54321", "GET", path, "1.1", status),
            exc_info=None,
        )

    # Auf einem Status-Host wird keine Anfrage geloggt (auch /, Icons, 404, Slash).
    token = status_host_mod._STATUS_HOST_REQUEST.set(True)
    try:
        for path in (
            "/",
            "/favicon.ico",
            "/apple-touch-icon.png",
            "/apple-touch-icon-precomposed.png",
            "/beliebiger-404-pfad",
            "/42/status/",
        ):
            assert flt.filter(record(path)) is False, path
    finally:
        status_host_mod._STATUS_HOST_REQUEST.reset(token)

    # Normale Panel-Pfade (auch / und /favicon.ico auf dem Panel-Host) bleiben im Log.
    for path in ("/", "/favicon.ico", "/api/health", "/login"):
        assert flt.filter(record(path, 200)) is True, path


def test_status_timezone_uses_panel_time_zone_for_day_night_and_season(monkeypatch) -> None:
    from services import season_service

    # Server laeuft in UTC: 20:30 UTC ist 21:30 deutscher Winterzeit (CET) -> Abend.
    monkeypatch.setattr(
        season_service,
        "_utc_now",
        lambda: datetime(2026, 12, 18, 20, 30, tzinfo=timezone.utc),
    )
    winter = season_service.dashboard_background()
    assert winter.phase == "abend"
    assert winter.phase_file == "evening"
    assert winter.meteo_season == "winter"
    assert season_service.active_season({}) == "christmas"

    # Sommerzeit: 20:30 UTC ist 22:30 CEST -> Nacht (in UTC waere es noch Abend).
    monkeypatch.setattr(
        season_service,
        "_utc_now",
        lambda: datetime(2026, 7, 15, 20, 30, tzinfo=timezone.utc),
    )
    summer = season_service.dashboard_background()
    assert summer.phase == "nacht"
    assert summer.phase_file == "night"
    assert summer.meteo_season == "sommer"
    assert season_service.active_season({}) is None

def test_unhandled_500_on_status_host_writes_no_access_log_with_ip(
    db: Session, client: TestClient, monkeypatch
) -> None:
    import asyncio
    import logging

    import main as main_mod
    from services import status_page_service

    _set_setting(db, "monitoring_status_base_domain", "status.example.de")
    operator = _make_operator_page(db)
    operator.custom_domain = "status.betreiber.example"
    operator.custom_domain_verified = True
    db.commit()

    # Unbehandelte Ausnahme beim Rendern der Betreiber-Statusseite.
    def kaputt(*args, **kwargs):
        raise RuntimeError("simulierter Template-/DB-Fehler")

    monkeypatch.setattr(status_page_service, "build_operator_context", kaputt)

    access_logger = logging.getLogger("uvicorn.access")
    old_level = access_logger.level
    records: list[logging.LogRecord] = []

    class Sammler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    sammler = Sammler()
    access_logger.addHandler(sammler)
    access_logger.setLevel(logging.INFO)
    try:
        def anfrage(host: str, path: str) -> int:
            ergebnis = {"status": 0}

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message) -> None:
                if message["type"] == "http.response.start":
                    ergebnis["status"] = message["status"]
                    # Gleiche Form wie Uvicorn: Originalpfad und Client-IP.
                    access_logger.info(
                        '%s - "%s %s HTTP/%s" %d',
                        "203.0.113.99:54321",
                        "GET",
                        path,
                        "1.1",
                        message["status"],
                    )

            scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": path,
                "raw_path": path.encode("ascii"),
                "query_string": b"",
                "root_path": "",
                "headers": [(b"host", host.encode("ascii"))],
                "client": ("203.0.113.99", 54321),
                "server": ("127.0.0.1", 8000),
                "state": {},
                "app": main_mod.app,
            }
            try:
                asyncio.run(main_mod.app(scope, receive, send))
            except RuntimeError:
                # Starlettes ServerErrorMiddleware sendet erst die 500-Antwort
                # und wirft die Ausnahme danach weiter (wie unter Uvicorn).
                pass
            return ergebnis["status"]

        # Custom-Status-Domain, Originalpfad "/": 500, aber kein Access-Log mit IP.
        assert anfrage("status.betreiber.example", "/") == 500
        assert records == [], [r.getMessage() for r in records]

        # Zone-Subdomain ebenso.
        assert anfrage("kunde-marke.status.example.de", "/") in (500, 404)
        assert records == [], [r.getMessage() for r in records]

        # Panel-Host bleibt im Access-Log.
        assert anfrage("testserver", "/api/health") == 200
        assert len(records) == 1
        assert "203.0.113.99" in records[0].getMessage()
        assert "/api/health" in records[0].getMessage()
    finally:
        access_logger.removeHandler(sammler)
        access_logger.setLevel(old_level)


def test_status_css_nutzt_die_dunkle_maunting_dna_ohne_eigene_light_variante(
    db: Session, client: TestClient
) -> None:
    _make_operator_page(db)
    css = client.get("/status/status.css").text
    # Zentrales Dashboard ist immer dunkel; keine eigene Hell-Variante der Statusseite.
    assert "prefers-color-scheme: light" not in css
    assert "color-scheme: dark light" not in css
    assert "color-scheme: dark;" in css
    # Farbwerte aus @maunting/ui/tokens.css (Dunkel-DNA).
    for token in (
        "--bg: 196 41% 5%;",
        "--fg: 189 43% 94%;",
        "--muted: 192 20% 68%;",
        "--primary: 188 100% 86%;",
        "--accent: 190 92% 62%;",
    ):
        assert token in css, token
    assert "--faint" not in css

    html = client.get("/status").text
    assert '<meta name="color-scheme" content="dark">' in html


def test_status_privacy_link_zeigt_auf_die_betreiber_frontend_url(
    db: Session, client: TestClient, regular_user: User, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "api_url", "https://api.example.de")
    _set_setting(db, "panel_url", "https://msm.example.de")
    operator = _make_operator_page(db)
    _make_customer_page(db, regular_user, slug="kunde-privacy", published=True)

    # API-Host: Link muss absolut auf die Frontend-URL zeigen, nie auf /privacy am API-Host.
    res = client.get("/status", headers={"host": "api.example.de"})
    assert res.status_code == 200
    assert 'href="https://msm.example.de/privacy"' in res.text
    assert 'href="/privacy"' not in res.text

    # Eigene Status-Domain: ebenfalls die Betreiber-Frontend-URL.
    operator.custom_domain = "status.betreiber.example"
    operator.custom_domain_verified = True
    db.commit()
    custom = client.get("/", headers={"host": "status.betreiber.example"})
    assert custom.status_code == 200
    assert 'href="https://msm.example.de/privacy"' in custom.text

    # Kunden-Statusseite traegt denselben Datenschutz-Link.
    customer = client.get("/s/kunde-privacy", headers={"host": "api.example.de"})
    assert customer.status_code == 200
    assert 'href="https://msm.example.de/privacy"' in customer.text


def test_status_privacy_link_ohne_frontend_url_nie_auf_dem_api_host(
    db: Session, client: TestClient, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "api_url", "https://api.example.de")
    PanelSettingsService.delete("panel_url", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()
    monkeypatch.setattr(settings, "panel_url", "")
    _make_operator_page(db)

    # Ohne bekannte Frontend-URL darf auf dem API-Host kein ins Leere zeigender Link stehen.
    on_api = client.get("/status", headers={"host": "api.example.de"})
    assert on_api.status_code == 200
    assert "api.example.de/privacy" not in on_api.text
    assert 'href="/privacy"' not in on_api.text

    # All-in-one/Panel-Host: relativer Standardpfad bleibt gueltig.
    on_panel = client.get("/status")
    assert on_panel.status_code == 200
    assert 'href="/privacy"' in on_panel.text

