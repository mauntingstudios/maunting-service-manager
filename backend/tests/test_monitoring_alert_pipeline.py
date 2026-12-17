"""Fokussierte Tests fuer Phase 4.4: Alarm-Pipeline, Kanaele und Zustellprotokoll."""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

import database as db_module
from models import (
    Incident,
    MonitoringAlertChannel,
    MonitoringAlertDelivery,
    MonitoringAlertState,
    MonitoringMaintenanceWindow,
    MonitoringStatusIncident,
    MonitoringStatusIncidentUpdate,
    MonitoringStatusPage,
    MonitoringTarget,
    Role,
    RolePermission,
    User,
)
from services import (
    monitoring_alert_channel_service,
    monitoring_alert_service,
    monitoring_quota_service,
    monitoring_status_incident_service,
    outbound_webhook_service,
    role_service,
)
from services.email_service import EmailService
from services.outbound_webhook_service import (
    DiscordWebhookValidationError,
    resolve_discord_webhook_target,
    validate_discord_webhook_url,
)
from services.panel_settings_service import (
    MONITORING_ALERT_DEFAULTS,
    PanelSettingsService,
    monitoring_alert_settings,
)

VALID_DISCORD_URL = "https://discord.com/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz"
SECRET_DISCORD_URL = "https://discord.com/api/webhooks/987654321/SuperGeheimerTokenXYZ"


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _set_setting(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _reset_monitoring_alert_settings(db: Session):
    yield
    for key, default in MONITORING_ALERT_DEFAULTS.items():
        _set_setting(db, key, str(default))
    _set_setting(db, "monitoring_maintenance_notifications_enabled", "true")
    _set_setting(db, "monitoring_operator_enabled", "true")
    _set_setting(db, "monitoring_customer_enabled", "true")
    _set_setting(db, "default_language", "de")
    _set_setting(db, "passes_enabled", "true")


def _grant_permission(db: Session, user: User, *keys: str) -> int:
    role = Role(name=f"mon-{uuid4().hex[:8]}", is_system=False)
    db.add(role)
    db.flush()
    for key in keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.flush()
    role_service.set_user_roles(db, user, [role.id])
    user.email_verified = True
    db.commit()
    db.refresh(user)
    return role.id


def _make_target(
    db: Session,
    *,
    user: User | None = None,
    scope: str = "customer",
    name: str = "Web-Dienst",
    server_id: int | None = None,
    server: object | None = None,
    public_visible: bool = False,
    status_page_id: int | None = None,
    **kwargs,
) -> MonitoringTarget:
    target = MonitoringTarget(
        scope=scope,
        probe_type=kwargs.pop("probe_type", "http"),
        name=name,
        user_id=user.id if scope == "customer" and user is not None else None,
        server_id=server_id,
        public_visible=public_visible,
        status_page_id=status_page_id,
        target_url="https://example.test/health",
        **kwargs,
    )
    db.add(target)
    db.commit()
    db.refresh(target)
    return target


def _email_channel(
    db: Session,
    *,
    user: User | None = None,
    scope: str = "customer",
    address: str | None = None,
) -> MonitoringAlertChannel:
    if scope == "customer":
        assert user is not None
        address = address or user.email
    channel = MonitoringAlertChannel(
        scope=scope,
        owner_user_id=user.id if scope == "customer" and user is not None else None,
        channel_type="email",
        label="E-Mail",
        email_address=address or "ops@example.test",
        enabled=True,
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    return channel


def _discord_channel(
    db: Session,
    *,
    user: User | None = None,
    scope: str = "customer",
    url: str = VALID_DISCORD_URL,
) -> MonitoringAlertChannel:
    channel = MonitoringAlertChannel(
        scope=scope,
        owner_user_id=user.id if scope == "customer" and user is not None else None,
        channel_type="discord_webhook",
        label="Discord",
        enabled=True,
    )
    channel.webhook_url = url
    db.add(channel)
    db.commit()
    db.refresh(channel)
    return channel


def _capture_emails(monkeypatch) -> list[dict]:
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


class _Resp:
    def __init__(self, status_code: int, body=None, headers: dict | None = None) -> None:
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("kein JSON")
        return self._body


def _capture_discord(monkeypatch, responses: list | None = None):
    calls: list[dict] = []
    sleeps: list[float] = []
    queue = list(responses) if responses is not None else [_Resp(204)]

    monkeypatch.setattr(
        outbound_webhook_service,
        "resolve_discord_webhook_target",
        lambda url: ("162.159.135.232", "discord.com"),
    )

    async def fake_post(url, payload, *, pinned_ip, host, timeout=10.0):
        calls.append({"url": url, "payload": payload, "pinned_ip": pinned_ip, "host": host})
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(outbound_webhook_service, "_post_discord_webhook_once", fake_post)
    monkeypatch.setattr(outbound_webhook_service, "_sleep", fake_sleep)
    return calls, sleeps


def _fail_n(db: Session, target: MonitoringTarget, base: datetime, count: int):
    evaluation = None
    for index in range(count):
        evaluation = monitoring_alert_service.evaluate_probe_result(
            db,
            target,
            success=False,
            checked_at=base + timedelta(seconds=10 * index),
        )
    return evaluation


def _ok_n(db: Session, target: MonitoringTarget, base: datetime, count: int, *, degraded: bool = False):
    evaluation = None
    for index in range(count):
        evaluation = monitoring_alert_service.evaluate_probe_result(
            db,
            target,
            success=True,
            checked_at=base + timedelta(seconds=10 * index),
            degraded=degraded,
        )
    return evaluation


# ── Hysterese ────────────────────────────────────────────────────────────────


def test_hysterese_drei_fehler_zwei_erfolge_standard(
    db: Session, regular_user: User, monkeypatch
) -> None:
    assert monitoring_alert_settings(db=db) == {
        "monitoring_alert_failure_threshold": 3,
        "monitoring_alert_recovery_threshold": 2,
        "monitoring_alert_cooldown_seconds": 300,
    }
    sent = _capture_emails(monkeypatch)
    _email_channel(db, user=regular_user)
    target = _make_target(db, user=regular_user)
    base = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    ev1 = _fail_n(db, target, base, 1)
    ev2 = _fail_n(db, target, base + timedelta(seconds=10), 1)
    assert ev1.events == [] and ev2.events == []
    ev3 = _fail_n(db, target, base + timedelta(seconds=20), 1)
    assert ev3.events == ["outage"]
    assert ev3.outage_confirmed is True
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev3.delivery_ids))
    assert [m["event_type"] for m in sent] == ["outage"]

    # Weitere Fehlschlaege fluten nicht (Dedup waehrend desselben Ausfalls).
    ev4 = _fail_n(db, target, base + timedelta(seconds=30), 1)
    assert ev4.events == [] and ev4.delivery_ids == []
    assert len(sent) == 1

    # Ein Erfolg reicht nicht, zwei erfolgreiche Pruefungen entwarnen.
    ev5 = _ok_n(db, target, base + timedelta(seconds=40), 1)
    assert ev5.events == [] and ev5.recovery_confirmed is False
    ev6 = _ok_n(db, target, base + timedelta(seconds=50), 1)
    assert ev6.events == ["recovery"] and ev6.recovery_confirmed is True
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev6.delivery_ids))
    assert [m["event_type"] for m in sent] == ["outage", "recovery"]
    assert any(label == "Ausfalldauer" for label, _value in sent[1]["fakten"])


def test_schwellen_override_ziel_vor_statusseite_vor_einstellung(
    db: Session, regular_user: User, monkeypatch
) -> None:
    _capture_emails(monkeypatch)
    _email_channel(db, user=regular_user)
    page = MonitoringStatusPage(
        scope="customer",
        owner_user_id=regular_user.id,
        slug="seite-override",
        alert_failure_threshold=4,
        alert_recovery_threshold=3,
    )
    db.add(page)
    db.commit()
    db.refresh(page)
    base = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    target_override = _make_target(
        db,
        user=regular_user,
        name="Ziel-Override",
        status_page_id=page.id,
        alert_failure_threshold=2,
    )
    ev1 = _fail_n(db, target_override, base, 1)
    assert ev1.events == []
    ev2 = _fail_n(db, target_override, base + timedelta(seconds=10), 1)
    assert ev2.events == ["outage"]

    target_page = _make_target(
        db,
        user=regular_user,
        name="Seiten-Override",
        status_page_id=page.id,
    )
    assert _fail_n(db, target_page, base, 3).events == []
    ev4 = _fail_n(db, target_page, base + timedelta(seconds=30), 1)
    assert ev4.events == ["outage"]


# ── Anti-Flapping / Cooldown / Dedup ─────────────────────────────────────────


def test_cooldown_anti_flapping_und_dedup(
    db: Session, regular_user: User, monkeypatch
) -> None:
    sent = _capture_emails(monkeypatch)
    _email_channel(db, user=regular_user)
    _set_setting(db, "monitoring_alert_cooldown_seconds", "600")
    target = _make_target(db, user=regular_user)
    base = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    ev_outage = _fail_n(db, target, base, 3)
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev_outage.delivery_ids))
    ev_recovery = _ok_n(db, target, base + timedelta(seconds=40), 2)
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev_recovery.delivery_ids))
    assert [m["event_type"] for m in sent] == ["outage", "recovery"]

    # Schneller Rueckfall innerhalb des Cooldowns: Ausfall bestaetigt, aber kein Alarm.
    start = base + timedelta(seconds=70)
    ev_flap = _fail_n(db, target, start, 3)
    assert ev_flap.outage_confirmed is True
    assert ev_flap.cooldown_suppressed is True
    assert ev_flap.delivery_ids == []
    assert len(sent) == 2

    # Dauert der Ausfall ueber den Cooldown hinaus, kommt der Alarm genau einmal.
    later = base + timedelta(seconds=50 + 600 + 1)
    ev_late = _fail_n(db, target, later, 1)
    assert ev_late.events == ["outage"]
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev_late.delivery_ids))
    assert [m["event_type"] for m in sent] == ["outage", "recovery", "outage"]
    ev_again = _fail_n(db, target, later + timedelta(seconds=10), 1)
    assert ev_again.events == [] and ev_again.delivery_ids == []
    assert len(sent) == 3


# ── Wartungsunterdrueckung ───────────────────────────────────────────────────


def test_keine_entwarnung_ohne_versandten_ausfallalarm(
    db: Session, regular_user: User, monkeypatch
) -> None:
    sent = _capture_emails(monkeypatch)
    _email_channel(db, user=regular_user)
    _set_setting(db, "monitoring_alert_cooldown_seconds", "600")
    target = _make_target(db, user=regular_user)
    base = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    ev_outage = _fail_n(db, target, base, 3)
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev_outage.delivery_ids))
    ev_recovery = _ok_n(db, target, base + timedelta(seconds=40), 2)
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev_recovery.delivery_ids))
    assert [m["event_type"] for m in sent] == ["outage", "recovery"]

    # Schneller Rueckfall im Cooldown: Ausfall bestaetigt, aber kein Ausfallalarm.
    start = base + timedelta(seconds=70)
    ev_flap = _fail_n(db, target, start, 3)
    assert ev_flap.outage_confirmed is True
    assert ev_flap.cooldown_suppressed is True
    assert ev_flap.delivery_ids == []

    # Entwarnung schliesst den Vorfall, verschickt aber nichts ohne Ausfallalarm.
    ev_calm = _ok_n(db, target, start + timedelta(seconds=40), 2)
    assert ev_calm.recovery_confirmed is True
    assert ev_calm.events == []
    assert ev_calm.delivery_ids == []
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev_calm.delivery_ids))
    assert [m["event_type"] for m in sent] == ["outage", "recovery"]
    recovery_deliveries = (
        db.query(MonitoringAlertDelivery)
        .filter(
            MonitoringAlertDelivery.target_id == target.id,
            MonitoringAlertDelivery.event_type == "recovery",
        )
        .count()
    )
    assert recovery_deliveries == 1


# ── Wartungsunterdrueckung ───────────────────────────────────────────────────


@pytest.mark.echte_nebenlaeufigkeit
def test_alarmzustand_ist_gegen_parallele_auswertungen_gesperrt(
    db: Session, regular_user: User, monkeypatch
) -> None:
    _capture_emails(monkeypatch)
    _email_channel(db, user=regular_user)
    _set_setting(db, "monitoring_alert_failure_threshold", "1")
    _set_setting(db, "monitoring_alert_cooldown_seconds", "0")
    target = _make_target(db, user=regular_user)
    base = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    concurrent_engine = create_engine(db_module.engine.url, poolclass=NullPool)
    observer_engine = create_engine(
        db_module.engine.url, poolclass=NullPool, isolation_level="AUTOCOMMIT"
    )
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=concurrent_engine)
    started = threading.Event()
    outcome: dict = {}
    first_session = SessionMaker()
    try:
        first_target = first_session.get(MonitoringTarget, target.id)
        first_eval = monitoring_alert_service.evaluate_probe_result(
            first_session,
            first_target,
            success=False,
            checked_at=base,
            commit=False,
        )
        assert first_eval.events == ["outage"]

        def run_second() -> None:
            with SessionMaker() as second_session:
                started.set()
                try:
                    second_target = second_session.get(MonitoringTarget, target.id)
                    outcome["eval"] = monitoring_alert_service.evaluate_probe_result(
                        second_session,
                        second_target,
                        success=False,
                        checked_at=base + timedelta(seconds=10),
                        commit=True,
                    )
                except Exception as exc:  # noqa: BLE001
                    outcome["error"] = exc

        worker = threading.Thread(target=run_second)
        worker.start()
        assert started.wait(5)
        deadline = time.time() + 5
        blocked = False
        with observer_engine.connect() as observer:
            while time.time() < deadline:
                waiting = observer.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() "
                        "AND state = 'active' AND wait_event_type = 'Lock'"
                    )
                ).scalar_one()
                if waiting:
                    blocked = True
                    break
                time.sleep(0.02)
        assert blocked, f"zweite Auswertung wartet nicht auf die Sperre: {outcome!r}"
        first_session.commit()
        worker.join(10)
        assert not worker.is_alive()
        assert "error" not in outcome, outcome.get("error")
        assert outcome["eval"].events == []
        assert outcome["eval"].delivery_ids == []
    finally:
        first_session.close()
        observer_engine.dispose()
        concurrent_engine.dispose()

    db.expire_all()
    assert db.query(MonitoringAlertState).filter_by(target_id=target.id).count() == 1
    assert (
        db.query(MonitoringAlertDelivery)
        .filter(
            MonitoringAlertDelivery.target_id == target.id,
            MonitoringAlertDelivery.event_type == "outage",
        )
        .count()
        == 1
    )


def test_wartung_unterdrueckt_alarme_und_meldet_start_ende_einmal(
    db: Session, regular_user: User, test_server, monkeypatch
) -> None:
    sent = _capture_emails(monkeypatch)
    _email_channel(db, user=regular_user)
    target = _make_target(
        db, user=regular_user, name="Server-Ziel", server_id=test_server.id
    )
    now = datetime.now(timezone.utc)
    window = MonitoringMaintenanceWindow(
        scope="server",
        user_id=regular_user.id,
        server_id=test_server.id,
        title="Server-Wartung",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=1),
        status="active",
    )
    db.add(window)
    db.commit()
    db.refresh(window)

    for index in range(5):
        ev = monitoring_alert_service.evaluate_probe_result(
            db,
            target,
            success=False,
            checked_at=now + timedelta(seconds=index),
        )
        assert ev.maintenance_suppressed is True
        assert ev.events == [] and ev.delivery_ids == []
    ev_recovery = monitoring_alert_service.evaluate_probe_result(
        db, target, success=True, checked_at=now + timedelta(seconds=10)
    )
    assert ev_recovery.maintenance_suppressed is True and ev_recovery.events == []

    # Einmalige Meldung bei Wartungsbeginn.
    start_ids = monitoring_alert_service.notify_maintenance_started(db, window)
    start_ids_again = monitoring_alert_service.notify_maintenance_started(db, window)
    assert len(start_ids) == 1 and start_ids_again == []
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, start_ids))
    assert [m["event_type"] for m in sent] == ["maintenance_start"]

    # Einmalige Meldung bei Wartungsende.
    end_ids = monitoring_alert_service.notify_maintenance_ended(db, window)
    end_ids_again = monitoring_alert_service.notify_maintenance_ended(db, window)
    assert len(end_ids) == 1 and end_ids_again == []
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, end_ids))
    assert [m["event_type"] for m in sent] == ["maintenance_start", "maintenance_end"]

    # Option aus: keine weitere Wartungsmeldung.
    _set_setting(db, "monitoring_maintenance_notifications_enabled", "false")
    other = MonitoringMaintenanceWindow(
        scope="server",
        user_id=regular_user.id,
        server_id=test_server.id,
        title="Zweite Wartung",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(minutes=30),
        status="active",
    )
    db.add(other)
    db.commit()
    assert monitoring_alert_service.notify_maintenance_started(db, other) == []

    # Guardian-Zustand "maintenance" unterdrueckt ebenfalls.
    test_server.guardian_observed_state = "maintenance"
    window.status = "ended"
    db.commit()
    ev_guardian = monitoring_alert_service.evaluate_probe_result(
        db,
        target,
        success=False,
        checked_at=now + timedelta(seconds=20),
    )
    assert ev_guardian.maintenance_suppressed is True and ev_guardian.events == []


# ── Kanaele, Embeds und Testnachricht ────────────────────────────────────────


def test_ausfall_entwarnung_beeintraechtigung_email_und_discord_embed(
    db: Session, regular_user: User, monkeypatch
) -> None:
    sent = _capture_emails(monkeypatch)
    calls, _sleeps = _capture_discord(monkeypatch)
    _email_channel(db, user=regular_user)
    discord_channel = _discord_channel(db, user=regular_user)

    assert discord_channel.webhook_url_encrypted
    assert VALID_DISCORD_URL not in discord_channel.webhook_url_encrypted
    assert "abcdefghijklmnopqrstuvwxyz" not in repr(discord_channel)

    target = _make_target(db, user=regular_user, name="Shop-API")
    base = datetime(2026, 12, 16, 14, 0, tzinfo=timezone.utc)

    ev_outage = _fail_n(db, target, base, 3)
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev_outage.delivery_ids))
    assert [m["event_type"] for m in sent] == ["outage"]
    assert sent[0]["to"] == regular_user.email
    assert len(calls) == 1 and calls[0]["pinned_ip"] == "162.159.135.232"
    embed = calls[0]["payload"]["embeds"][0]
    assert embed["title"] == "Ausfall: Shop-API"
    assert embed["color"] == 0xE74C3C
    assert "bestätigt" in embed["description"]
    deliveries = (
        db.query(MonitoringAlertDelivery)
        .filter(MonitoringAlertDelivery.target_id == target.id)
        .order_by(MonitoringAlertDelivery.id.asc())
        .all()
    )
    assert {(d.channel_type, d.status) for d in deliveries} == {
        ("email", "sent"),
        ("discord_webhook", "sent"),
    }

    ev_recovery = _ok_n(db, target, base + timedelta(seconds=40), 2)
    asyncio.run(monitoring_alert_service.dispatch_deliveries(db, ev_recovery.delivery_ids))
    assert [m["event_type"] for m in sent] == ["outage", "recovery"]
    recovery_embed = calls[1]["payload"]["embeds"][0]
    assert recovery_embed["title"] == "Entwarnung: Shop-API"
    assert recovery_embed["color"] == 0x2ECC71
    assert any(field["name"] == "Ausfalldauer" for field in recovery_embed["fields"])

    # Beeintraechtigung (z. B. hohe Latenz) wird einmal gemeldet.
    degraded_at = base + timedelta(seconds=400)
    ev_degraded = monitoring_alert_service.evaluate_probe_result(
        db, target, success=True, degraded=True, checked_at=degraded_at
    )
    assert ev_degraded.events == ["degraded"]
    asyncio.run(
        monitoring_alert_service.dispatch_deliveries(db, ev_degraded.delivery_ids)
    )
    assert [m["event_type"] for m in sent] == ["outage", "recovery", "degraded"]
    degraded_embed = calls[2]["payload"]["embeds"][0]
    assert degraded_embed["title"] == "Beeinträchtigung: Shop-API"
    assert degraded_embed["color"] == 0xF1C40F
    ev_again = monitoring_alert_service.evaluate_probe_result(
        db, target, success=True, degraded=True, checked_at=degraded_at + timedelta(seconds=10)
    )
    assert ev_again.events == []

    # Englische Texte ueber die gemeinsame Vorlage.
    from services.email_service import EmailService as ES

    assert ES.monitoring_alert_labels("recovery", "Shop-API", locale="en")[2] == "Recovered: Shop-API"
    en_payload = monitoring_alert_service.build_discord_alert_payload(
        event_type="outage", target_name="Shop-API", locale="en"
    )
    assert en_payload["embeds"][0]["title"] == "Outage: Shop-API"


def test_testnachricht_endpunkte_rechte_isolation_und_schalter(
    db: Session,
    client: TestClient,
    regular_user: User,
    owner_user: User,
    user_cookies: dict,
    owner_cookies: dict,
    monkeypatch,
) -> None:
    sent = _capture_emails(monkeypatch)
    calls, _sleeps = _capture_discord(monkeypatch)

    # Ohne Recht: 403.
    res = client.get("/api/monitoring/alert-channels", cookies=user_cookies)
    assert res.status_code == 403

    _grant_permission(db, regular_user, "monitoring.status_page.manage")

    # Kunde darf nur an die eigene verifizierte Adresse senden.
    res = client.post(
        "/api/monitoring/alert-channels",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "scope": "customer",
            "channel_type": "email",
            "email_address": "fremd@example.test",
        },
    )
    assert res.status_code == 403

    res = client.post(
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
    assert res.status_code == 201
    email_id = res.json()["id"]
    assert res.json()["channel_type"] == "email"

    res = client.post(
        "/api/monitoring/alert-channels",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "scope": "customer",
            "channel_type": "discord_webhook",
            "label": "Discord",
            "webhook_url": VALID_DISCORD_URL,
        },
    )
    assert res.status_code == 201
    discord_body = res.json()
    discord_id = discord_body["id"]
    assert discord_body["webhook_configured"] is True
    assert VALID_DISCORD_URL not in res.text
    assert "webhook_url" not in discord_body
    stored = db.get(MonitoringAlertChannel, discord_id)
    assert stored.webhook_url_encrypted and VALID_DISCORD_URL not in stored.webhook_url_encrypted

    # Test-Button E-Mail + Discord.
    res = client.post(
        f"/api/monitoring/alert-channels/{email_id}/test",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert res.status_code == 200
    assert res.json()["status"] == "sent" and res.json()["event_type"] == "test"
    assert [m["event_type"] for m in sent] == ["test"]

    res = client.post(
        f"/api/monitoring/alert-channels/{discord_id}/test",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert res.status_code == 200
    assert res.json()["status"] == "sent"
    assert len(calls) == 1
    assert calls[0]["payload"]["embeds"][0]["title"].startswith("Testnachricht:")
    db.expire_all()
    stored = db.get(MonitoringAlertChannel, discord_id)
    assert stored.last_tested_at is not None

    # Zustellprotokoll ohne URL.
    res = client.get(
        "/api/monitoring/alert-deliveries?scope=customer", cookies=user_cookies
    )
    assert res.status_code == 200
    assert len(res.json()) == 2
    assert VALID_DISCORD_URL not in res.text

    # Aendern + Loeschen.
    res = client.put(
        f"/api/monitoring/alert-channels/{email_id}",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"label": "Neu", "enabled": False},
    )
    assert res.status_code == 200
    assert res.json()["label"] == "Neu" and res.json()["enabled"] is False

    # Betreiberkanal: Owner darf Verteileradresse anlegen.
    res = client.post(
        "/api/monitoring/alert-channels",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "scope": "operator",
            "channel_type": "email",
            "label": "Betreiber-Verteiler",
            "email_address": "ops@example.test",
        },
    )
    assert res.status_code == 201
    operator_id = res.json()["id"]

    # Isolation: ohne Betreiberrecht kein Zugriff auf Betreiberkanaele.
    res = client.put(
        f"/api/monitoring/alert-channels/{operator_id}",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"label": "Fremd"},
    )
    assert res.status_code == 403
    res = client.post(
        f"/api/monitoring/alert-channels/{operator_id}/test",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert res.status_code == 403

    # Fremder Kundenkanal: 404, keine Preisgabe der Existenz.
    foreign = _email_channel(db, user=owner_user, scope="customer")
    res = client.put(
        f"/api/monitoring/alert-channels/{foreign.id}",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"label": "Fremd"},
    )
    assert res.status_code == 404
    res = client.post(
        f"/api/monitoring/alert-channels/{foreign.id}/test",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert res.status_code == 404

    res = client.delete(
        f"/api/monitoring/alert-channels/{email_id}",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert res.status_code == 204

    # Modulschalter aus: Kunden-Endpunkte antworten 404.
    _set_setting(db, "monitoring_customer_enabled", "false")
    res = client.get("/api/monitoring/alert-channels?scope=customer", cookies=user_cookies)
    assert res.status_code == 404
    res = client.post(
        f"/api/monitoring/alert-channels/{discord_id}/test",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert res.status_code == 404
    # Betreiber laeuft unabhaengig weiter.
    res = client.get("/api/monitoring/alert-channels?scope=operator", cookies=owner_cookies)
    assert res.status_code == 200 and len(res.json()) == 1


def test_discord_nur_mit_stufe_oder_rolle_freigeschaltet(
    db: Session,
    client: TestClient,
    regular_user: User,
    user_cookies: dict,
) -> None:
    role_id = _grant_permission(db, regular_user, "monitoring.status_page.manage")

    # Pass AUS + Rolle ohne Discord-Freigabe: 403.
    _set_setting(db, "passes_enabled", "false")
    monitoring_quota_service.upsert_role_quota(
        db,
        role_id,
        monitoring_min_interval_seconds=60,
        monitoring_max_servers=5,
        monitoring_max_endpoints=5,
        monitoring_custom_domain_enabled=False,
        monitoring_uptime_history_days=30,
        monitoring_discord_alerts_enabled=False,
    )
    db.commit()
    res = client.post(
        "/api/monitoring/alert-channels",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "scope": "customer",
            "channel_type": "discord_webhook",
            "webhook_url": VALID_DISCORD_URL,
        },
    )
    assert res.status_code == 403
    assert "nicht freigeschaltet" in res.json()["detail"]

    # Pass AN: Free-Stufe hat Discord nicht freigeschaltet.
    _set_setting(db, "passes_enabled", "true")
    from services import pass_entitlement_service

    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    res = client.post(
        "/api/monitoring/alert-channels",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "scope": "customer",
            "channel_type": "discord_webhook",
            "webhook_url": VALID_DISCORD_URL,
        },
    )
    assert res.status_code == 403


# ── Discord-Allowlist / SSRF / Logs ──────────────────────────────────────────


def test_discord_allowlist_ssrf_und_keine_url_in_logs(
    db: Session, regular_user: User, monkeypatch, caplog
) -> None:
    assert (
        validate_discord_webhook_url(VALID_DISCORD_URL)
        == VALID_DISCORD_URL
    )
    canonical = validate_discord_webhook_url(
        "https://discordapp.com/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz/"
    )
    assert canonical == "https://discordapp.com/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz"

    invalid_urls = [
        "http://discord.com/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz",
        "https://evil.example/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz",
        "https://discord.com.evil.example/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz",
        "https://discord.com/api/webhooks/123456789",
        "https://discord.com/api/webhooks/abc/abcdefghijklmnopqrstuvwxyz",
        "https://user@discord.com/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz",
        "https://discord.com:8443/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz",
        "https://discord.com/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz?wait=true",
        "https://127.0.0.1/api/webhooks/123456789/abcdefghijklmnopqrstuvwxyz",
    ]
    for bad in invalid_urls:
        with pytest.raises(DiscordWebhookValidationError):
            validate_discord_webhook_url(bad)
        with pytest.raises(monitoring_alert_channel_service.AlertChannelError):
            monitoring_alert_channel_service.create_channel(
                db,
                user=regular_user,
                scope="operator",
                channel_type="discord_webhook",
                webhook_url=bad,
            )

    # DNS-Rebinding-Schutz: erlaubter Host, aber private Ziel-IP.
    monkeypatch.setattr(
        outbound_webhook_service.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 443))],
    )
    with pytest.raises(DiscordWebhookValidationError):
        resolve_discord_webhook_target(VALID_DISCORD_URL)

    channel = _discord_channel(db, user=regular_user, url=SECRET_DISCORD_URL)
    delivery = asyncio.run(monitoring_alert_service.send_test_alert(db, channel))
    db.refresh(delivery)
    assert delivery.status == "failed"
    assert delivery.error == "invalid_webhook_target"
    assert SECRET_DISCORD_URL not in (delivery.error or "")
    assert SECRET_DISCORD_URL not in caplog.text
    assert "SuperGeheimerTokenXYZ" not in caplog.text


# ── Zustellprotokoll bei Retry / 429 / 5xx ───────────────────────────────────


def test_zustellprotokoll_retry_429_und_5xx(
    db: Session, regular_user: User, monkeypatch
) -> None:
    _calls, sleeps = _capture_discord(
        monkeypatch, [_Resp(429, {"retry_after": 0.25}), _Resp(204)]
    )
    channel = _discord_channel(db, user=regular_user)
    delivery = asyncio.run(monitoring_alert_service.send_test_alert(db, channel))
    db.refresh(delivery)
    assert sleeps == [0.25]
    assert delivery.status == "sent"
    assert delivery.attempt == 2
    assert delivery.response_code == 204
    assert delivery.sent_at is not None
    db.refresh(channel)
    assert channel.last_tested_at is not None

    _calls2, sleeps2 = _capture_discord(
        monkeypatch, [_Resp(500), _Resp(502), _Resp(503)]
    )
    delivery2 = asyncio.run(monitoring_alert_service.send_test_alert(db, channel))
    db.refresh(delivery2)
    assert sleeps2 == [1.0, 4.0]
    assert delivery2.status == "failed"
    assert delivery2.attempt == 3
    assert delivery2.response_code == 503
    assert delivery2.error == "HTTP 503"

    _calls3, sleeps3 = _capture_discord(monkeypatch, [_Resp(400)])
    delivery3 = asyncio.run(monitoring_alert_service.send_test_alert(db, channel))
    db.refresh(delivery3)
    assert sleeps3 == []
    assert delivery3.status == "failed"
    assert delivery3.attempt == 1
    assert delivery3.response_code == 400


# ── Modulschalter / deaktivierte Ziele ───────────────────────────────────────


def test_modulschalter_und_deaktiviertes_ziel_unterdruecken_alarme(
    db: Session, regular_user: User, monkeypatch
) -> None:
    _capture_emails(monkeypatch)
    _email_channel(db, user=regular_user)
    target = _make_target(db, user=regular_user, name="Kunden-Ziel")
    base = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    _set_setting(db, "monitoring_customer_enabled", "false")
    ev = _fail_n(db, target, base, 5)
    assert ev.module_enabled is False
    assert ev.events == [] and ev.delivery_ids == []

    # Betreiber-Monitoring bleibt unabhaengig aktiv.
    _email_channel(db, scope="operator", address="ops@example.test")
    operator_target = _make_target(db, scope="operator", name="Betreiber-Ziel")
    ev_op = _fail_n(db, operator_target, base, 3)
    assert ev_op.module_enabled is True
    assert ev_op.events == ["outage"]

    _set_setting(db, "monitoring_customer_enabled", "true")
    target.enabled = False
    db.commit()
    ev_disabled = _fail_n(db, target, base + timedelta(seconds=100), 5)
    assert ev_disabled.events == [] and ev_disabled.delivery_ids == []


# ── Automatische oeffentliche Statusvorfaelle ────────────────────────────────


def test_automatische_statusvorfaelle_offen_schliessen_ohne_interne_details(
    db: Session, regular_user: User, test_server, monkeypatch
) -> None:
    _capture_emails(monkeypatch)
    _email_channel(db, user=regular_user)
    page = MonitoringStatusPage(
        scope="customer",
        owner_user_id=regular_user.id,
        slug="status-kunde",
        published=True,
    )
    db.add(page)
    db.flush()
    internal = Incident(
        server_id=test_server.id,
        title="Autopilot: container_crash 10.0.0.5",
        description="Traceback im Container auf geheim-host.intern mit Crash-Log",
        type="container_down",
        status="open",
        fingerprint="fp-status-test",
    )
    db.add(internal)
    db.commit()

    target = _make_target(
        db,
        user=regular_user,
        name="Spielserver",
        server_id=test_server.id,
        public_visible=True,
        status_page_id=page.id,
    )
    base = datetime(2026, 12, 16, 16, 0, tzinfo=timezone.utc)
    ev = _fail_n(db, target, base, 3)
    assert ev.status_incident_id is not None
    incident = db.get(MonitoringStatusIncident, ev.status_incident_id)
    assert incident.is_automatic is True
    assert incident.status == "investigating"
    assert incident.source_incident_id == internal.id
    assert incident.target_id == target.id
    assert incident.owner_user_id == regular_user.id
    assert incident.status_page_id == page.id
    updates = (
        db.query(MonitoringStatusIncidentUpdate)
        .filter(MonitoringStatusIncidentUpdate.incident_id == incident.id)
        .all()
    )
    assert [u.status for u in updates] == ["investigating"]
    public_text = " ".join(
        [incident.title, incident.summary or "", *[u.message or "" for u in updates]]
    )
    for secret in (
        "10.0.0.5",
        "Traceback",
        "geheim-host.intern",
        "Crash-Log",
        "container_crash",
        internal.title,
        internal.description,
    ):
        assert secret not in public_text

    # Weitere Fehlschlaege erzeugen keinen zweiten Vorfall.
    ev_more = _fail_n(db, target, base + timedelta(seconds=40), 2)
    assert ev_more.status_incident_id is None
    assert (
        db.query(MonitoringStatusIncident)
        .filter(MonitoringStatusIncident.target_id == target.id)
        .count()
        == 1
    )

    # Entwarnung schliesst den automatischen Vorfall selbst.
    ev_recovery = _ok_n(db, target, base + timedelta(seconds=60), 2)
    assert ev_recovery.status_incident_resolved_ids == [incident.id]
    db.refresh(incident)
    assert incident.status == "resolved" and incident.resolved_at is not None
    statuses = [
        row.status
        for row in db.query(MonitoringStatusIncidentUpdate)
        .filter(MonitoringStatusIncidentUpdate.incident_id == incident.id)
        .order_by(MonitoringStatusIncidentUpdate.id.asc())
        .all()
    ]
    assert statuses == ["investigating", "resolved"]
    db.refresh(internal)
    assert internal.status == "open"

    # Manuelle Vorfaelle + Hinweise (Betreiber/berechtigte Kunden) ueber Service.
    manual = monitoring_status_incident_service.create_manual_incident(
        db,
        scope="customer",
        owner_user_id=regular_user.id,
        status_page_id=page.id,
        title="Geplante Wartung",
        summary="Kurzer Hinweis",
        impact="minor",
        created_by_user_id=regular_user.id,
    )
    monitoring_status_incident_service.add_incident_update(
        db,
        manual,
        status="identified",
        message="Ursache gefunden",
        created_by_user_id=regular_user.id,
    )
    monitoring_status_incident_service.add_incident_update(
        db,
        manual,
        status="monitoring",
        message="Beobachten",
        created_by_user_id=regular_user.id,
    )
    monitoring_status_incident_service.add_incident_update(
        db,
        manual,
        status="resolved",
        message="Erledigt",
        created_by_user_id=regular_user.id,
    )
    db.commit()
    db.refresh(manual)
    assert manual.is_automatic is False
    assert manual.status == "resolved" and manual.resolved_at is not None
    manual_statuses = [
        row.status
        for row in db.query(MonitoringStatusIncidentUpdate)
        .filter(MonitoringStatusIncidentUpdate.incident_id == manual.id)
        .order_by(MonitoringStatusIncidentUpdate.id.asc())
        .all()
    ]
    assert manual_statuses == ["investigating", "identified", "monitoring", "resolved"]
