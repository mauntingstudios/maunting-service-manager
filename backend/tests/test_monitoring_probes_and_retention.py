"""Fokussierte Tests fuer Phase 4.2: Proben, Betreiber-Pruefer, Rollups, Retention."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from blueprints.schema import load_blueprint_dict
from config import settings
from models import (
    MonitoringAlertChannel,
    MonitoringAlertDelivery,
    MonitoringAlertState,
    MonitoringMaintenanceWindow,
    MonitoringProbeSample,
    MonitoringRollupDaily,
    MonitoringRollupHourly,
    MonitoringTarget,
    Node,
    Role,
    Server,
    User,
)
from models.server_port import ServerPort
from services import (
    ai_web_search_service,
    guardian_sync_service,
    health_service,
    livekit_service,
    monitoring_alert_service,
    monitoring_operator_service,
    monitoring_probe_service,
    monitoring_quota_service,
    monitoring_rollup_service,
    redis_backplane,
    role_service,
)
from services.guardian_runtime_compiler import canonical_payload_hash
from services.panel_settings_service import (
    MONITORING_RETENTION_DEFAULTS,
    PanelSettingsService,
)


def _set_setting(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _reset_monitoring_settings(db: Session):
    yield
    for key, default in MONITORING_RETENTION_DEFAULTS.items():
        _set_setting(db, key, str(default))
    _set_setting(db, "monitoring_operator_enabled", "true")
    _set_setting(db, "monitoring_customer_enabled", "true")
    _set_setting(db, "passes_enabled", "true")
    _set_setting(db, "docs_enabled", "true")
    _set_setting(db, "shop_enabled", "false")


@pytest.fixture
def passes_on(db: Session):
    from services import pass_entitlement_service

    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    _set_setting(db, "passes_enabled", "true")
    return db


def _role_id(db: Session, user: User) -> int:
    role_ids = role_service.effective_user_role_ids(db, user)
    if role_ids:
        return role_ids[0]
    role = Role(name=f"mon-{uuid4().hex[:8]}", is_system=False)
    db.add(role)
    db.flush()
    user.role_id = role.id
    db.commit()
    return role.id


# ── Intervall-Deckelung ─────────────────────────────────────────────────────


def test_effective_interval_pass_on_uses_plan_minimum_and_ignores_addons(
    passes_on: Session, regular_user: User
) -> None:
    assert monitoring_quota_service.effective_interval_seconds(passes_on, regular_user, 30) == 300
    assert monitoring_quota_service.effective_interval_seconds(passes_on, regular_user, 900) == 900
    assert monitoring_quota_service.effective_interval_seconds(passes_on, regular_user, None) == 300
    # Owner bleibt unbegrenzt (kuerzestes Intervall 1 s).
    owner = passes_on.query(User).filter(User.is_owner.is_(True)).first()
    if owner is not None:
        assert monitoring_quota_service.effective_interval_seconds(passes_on, owner, 30) == 30


def test_effective_interval_pass_off_uses_role_quota_and_owner_is_unlimited(
    passes_on: Session, regular_user: User, owner_user: User
) -> None:
    _set_setting(passes_on, "passes_enabled", "false")
    role_id = _role_id(passes_on, regular_user)
    monitoring_quota_service.upsert_role_quota(
        passes_on,
        role_id,
        monitoring_min_interval_seconds=120,
        monitoring_max_servers=5,
        monitoring_max_endpoints=5,
        monitoring_custom_domain_enabled=True,
        monitoring_uptime_history_days=30,
        monitoring_discord_alerts_enabled=True,
    )
    passes_on.commit()
    assert monitoring_quota_service.effective_interval_seconds(passes_on, regular_user, 30) == 120
    assert monitoring_quota_service.effective_interval_seconds(passes_on, regular_user, 600) == 600
    assert monitoring_quota_service.effective_interval_seconds(passes_on, owner_user, 30) == 30


def test_effective_interval_addon_does_not_lower_minimum(
    passes_on: Session, regular_user: User, owner_user: User
) -> None:
    from schemas.shop import ShopAddonWrite
    from models import ShopAddon, ShopEntitlement, ShopOrder, ShopOrderItem
    from services import shop_addon_service

    addon = shop_addon_service.create_addon(
        passes_on,
        ShopAddonWrite(
            slug=f"mon-{uuid4().hex[:8]}",
            name="Monitoring Extra",
            category="monitoring",
            price_cents=399,
            extra_monitored_servers=3,
            extra_monitoring_endpoints=2,
        ),
        actor_id=owner_user.id,
    )
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=regular_user.id,
        status="paid",
        months=1,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
    )
    passes_on.add(order)
    passes_on.flush()
    item = ShopOrderItem(
        order_id=order.id,
        kind="addon",
        addon_id=addon.id,
        game_type=f"addon:{addon.category}",
        name=addon.name,
        quantity=1,
        unit_price_cents=119,
        tax_rate_percent=19,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
    )
    passes_on.add(item)
    passes_on.flush()
    passes_on.add(
        ShopEntitlement(
            user_id=regular_user.id,
            order_id=order.id,
            order_item_id=item.id,
            kind="addon",
            label=addon.name,
            addon_id=addon.id,
            status="active",
        )
    )
    passes_on.commit()
    quota = monitoring_quota_service.resolve(passes_on, regular_user)
    assert quota.monitoring_max_servers == 5
    assert quota.monitoring_min_interval_seconds == 300
    assert monitoring_quota_service.effective_interval_seconds(passes_on, regular_user, 30) == 300


# ── Agent-Ziele + Sync ──────────────────────────────────────────────────────


def test_compile_desired_state_adds_monitoring_checks_with_capped_interval(
    passes_on: Session, regular_user: User, owner_user: User, db: Session
) -> None:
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
        name="MonServer",
        game_type="minecraft",
        install_dir="/tmp/mon",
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
            "interval_seconds": 300.0,
            "timeout_seconds": 10.0,
            "target_host": "127.0.0.1",
            "target_port": 25565,
        }
    ]
    assert payload["payload_hash"] == canonical_payload_hash(payload)

    # Ohne aktive Ziele bleibt der Payload unveraendert (kein leeres Feld).
    target.enabled = False
    db.commit()
    with patch("services.guardian_sync_service.get_plugin", return_value=plugin):
        payload_without = guardian_sync_service.compile_desired_state(db, server)
    assert "monitoring_checks" not in payload_without


def test_ingest_agent_samples_updates_target_is_idempotent_and_tenant_safe(
    db: Session, test_server: Server, owner_user: User
) -> None:
    other_server = Server(
        name="Andere",
        game_type="dayz",
        install_dir="/tmp/other",
        status="stopped",
    )
    db.add(other_server)
    db.commit()
    db.refresh(other_server)
    target = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name="Game",
        user_id=owner_user.id,
        server_id=test_server.id,
        target_host="127.0.0.1",
        target_port=25565,
    )
    foreign = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name="Fremd",
        user_id=owner_user.id,
        server_id=other_server.id,
        target_host="127.0.0.1",
        target_port=25566,
    )
    db.add_all([target, foreign])
    db.commit()
    db.refresh(target)
    db.refresh(foreign)

    now = datetime.now(timezone.utc)
    first = {
        "sample_uid": "s-1",
        "target_id": target.id,
        "checked_at": (now - timedelta(minutes=5)).isoformat(),
        "success": True,
        "latency_ms": 12.5,
        "status_code": 200,
        "error_code": None,
    }
    result = monitoring_probe_service.ingest_agent_samples(
        db, test_server, [first, {**first, "sample_uid": "fremd", "target_id": foreign.id}], commit=True
    )
    assert result == {"inserted": 1, "skipped": 0, "rejected": 1}
    db.refresh(target)
    assert target.last_status == "ok"
    assert target.last_success is True
    assert target.last_latency_ms == 12.5
    assert target.last_checked_at is not None
    assert db.query(MonitoringProbeSample).count() == 1

    # Erneuter Lauf mit derselben Kennung legt nichts doppelt an.
    again = monitoring_probe_service.ingest_agent_samples(db, test_server, [first], commit=True)
    assert again == {"inserted": 0, "skipped": 1, "rejected": 0}
    assert db.query(MonitoringProbeSample).count() == 1

    # Probe in einem aktiven Wartungsfenster: als Wartung markiert, nicht als Ausfall.
    db.add(
        MonitoringMaintenanceWindow(
            scope="server",
            server_id=test_server.id,
            title="Geplante Wartung",
            starts_at=now - timedelta(minutes=10),
            ends_at=now + timedelta(minutes=10),
            status="active",
        )
    )
    db.commit()
    second = {
        "sample_uid": "s-2",
        "target_id": target.id,
        "checked_at": now.isoformat(),
        "success": False,
        "latency_ms": None,
        "status_code": None,
        "error_code": "tcp_connect_failed",
    }
    monitoring_probe_service.ingest_agent_samples(db, test_server, [second], commit=True)
    rows = db.query(MonitoringProbeSample).order_by(MonitoringProbeSample.id.asc()).all()
    assert len(rows) == 2
    assert rows[1].maintenance is True
    assert rows[1].source == "agent"
    db.refresh(target)
    assert target.last_status == "maintenance"
    assert target.last_success is None
    assert target.last_error_code is None


# ── Betreiber-Pruefer ───────────────────────────────────────────────────────


def test_operator_checker_uses_health_service_and_only_active_modules(
    db: Session, test_server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_health(deep: bool = False):
        return 200, {"status": "ok"}

    async def fake_db(timeout: float = 2.0):
        return True, "ok"

    async def fake_dis(timeout: float = 2.0):
        return False, "nicht erreichbar"

    async def fake_redis():
        return True, "ok"

    async def fake_worker():
        return True, "ok"

    monkeypatch.setattr(health_service, "pruefe_gesundheit", fake_health)
    monkeypatch.setattr(health_service, "_pruefe_datenbank", fake_db)
    monkeypatch.setattr(health_service, "_pruefe_dis_sidecar", fake_dis)
    monkeypatch.setattr(
        health_service, "_pruefe_festplatte", lambda: (True, {"status": "ok"})
    )
    monkeypatch.setattr(health_service, "_pruefe_redis", fake_redis)
    monkeypatch.setattr(health_service, "_pruefe_worker", fake_worker)
    monkeypatch.setattr(redis_backplane, "is_redis_enabled", lambda: True)
    monkeypatch.setattr(settings, "worker_mode", "api")
    monkeypatch.setattr(ai_web_search_service, "ai_web_search_enabled", lambda: False)
    monkeypatch.setattr(livekit_service, "konfiguration", lambda db=None: MagicMock(konfiguriert=False))
    _set_setting(db, "docs_enabled", "false")
    _set_setting(db, "shop_enabled", "false")

    now = datetime.now(timezone.utc)
    node = Node(
        name="Node-A",
        host="http://127.0.0.1:9000",
        auth_token_enc="enc",
        is_local=True,
        status="online",
        last_heartbeat=now,
        docker_connected=True,
        public_ping_url="https://ping.example.test/health",
    )
    db.add(node)
    db.commit()
    db.refresh(node)

    monkeypatch.setattr(
        monitoring_operator_service,
        "_http_probe",
        lambda url, timeout: monitoring_operator_service.CheckOutcome(True, 4.2, 200, None),
    )

    result = monitoring_operator_service.run_operator_checks(db, now=now, force=True)
    assert result["checked"] >= 9
    assert result["inserted"] == result["checked"]

    targets = {
        t.target_key: t
        for t in db.query(MonitoringTarget).filter(MonitoringTarget.scope == "operator").all()
    }
    for key in ("core:panel_api", "core:database", "core:dis_sidecar", "core:disk"):
        assert targets[key].enabled is True
    assert targets["core:redis"].enabled is True
    assert targets["core:worker"].enabled is True
    # Module sind aus -> Ziele existieren, aber deaktiviert.
    for key in ("module:search", "module:docs_collab", "module:calls_livekit", "module:shop"):
        assert targets[key].enabled is False
    assert targets[f"node:{node.id}:heartbeat"].enabled is True
    assert targets[f"node:{node.id}:docker"].enabled is True
    assert targets[f"node:{node.id}:reachability"].enabled is True

    samples = db.query(MonitoringProbeSample).all()
    assert len(samples) == result["inserted"]
    assert all(sample.source == "panel" for sample in samples)
    db.refresh(targets["core:dis_sidecar"])
    assert targets["core:dis_sidecar"].last_status == "failed"
    db.refresh(targets["core:database"])
    assert targets["core:database"].last_status == "ok"
    assert targets["core:database"].last_latency_ms is not None

    # Dokumente-Modul einschalten: Ziel wird beim naechsten Lauf aktiv.
    _set_setting(db, "docs_enabled", "true")
    monkeypatch.setattr(
        monitoring_operator_service,
        "_internal_http_probe",
        lambda url, timeout, headers=None: monitoring_operator_service.CheckOutcome(
            True, 3.0, 200, None
        ),
    )
    monitoring_operator_service.sync_operator_targets(db)
    db.refresh(targets["module:docs_collab"])
    assert targets["module:docs_collab"].enabled is True

    # Betreiberschalter aus: keine Proben.
    _set_setting(db, "monitoring_operator_enabled", "false")
    count_before = db.query(MonitoringProbeSample).count()
    stopped = monitoring_operator_service.run_operator_checks(
        db, now=now + timedelta(minutes=5), force=True
    )
    assert stopped == {"checked": 0, "inserted": 0, "skipped": 0}
    assert db.query(MonitoringProbeSample).count() == count_before


def test_probe_survives_alert_evaluation_error_and_keeps_target_status(
    db: Session, regular_user: User, test_server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name="Game",
        user_id=regular_user.id,
        server_id=test_server.id,
        target_host="127.0.0.1",
        target_port=25565,
        check_interval_seconds=60,
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    def failing_evaluate(db_session, alert_target, **kwargs):
        db_session.add(MonitoringAlertState(target_id=alert_target.id))
        db_session.flush()
        raise RuntimeError("alarmboom")

    monkeypatch.setattr(monitoring_alert_service, "evaluate_probe_result", failing_evaluate)
    scheduled: list[int] = []
    monkeypatch.setattr(
        monitoring_alert_service,
        "schedule_deliveries",
        lambda ids: scheduled.extend(ids),
    )

    sample = monitoring_probe_service.record_probe_sample(
        db,
        target,
        checked_at=datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc),
        success=False,
        latency_ms=250.0,
        status_code=503,
        error_code="tcp_connect_failed",
        source="panel",
        commit=True,
    )
    assert sample is not None
    db.expire_all()
    assert db.query(MonitoringProbeSample).count() == 1
    assert db.query(MonitoringAlertState).count() == 0
    fresh = db.get(MonitoringTarget, target.id)
    assert fresh is not None
    assert fresh.last_status == "failed"
    assert fresh.last_error_code == "tcp_connect_failed"
    assert scheduled == []


def test_ingest_batch_commits_once_before_scheduling_deliveries(
    db: Session,
    regular_user: User,
    test_server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_setting(db, "monitoring_alert_failure_threshold", "1")
    _set_setting(db, "monitoring_alert_recovery_threshold", "1")
    _set_setting(db, "monitoring_alert_cooldown_seconds", "0")
    target = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name="Game",
        user_id=regular_user.id,
        server_id=test_server.id,
        target_host="127.0.0.1",
        target_port=25565,
        check_interval_seconds=60,
    )
    channel = MonitoringAlertChannel(
        scope="customer",
        owner_user_id=regular_user.id,
        channel_type="email",
        label="Mail",
        email_address=regular_user.email,
        enabled=True,
    )
    db.add_all([target, channel])
    db.commit()
    db.refresh(target)

    commits: list[int] = []
    scheduled_at_commit: list[tuple[int, list[int]]] = []
    original_commit = db.commit

    def counting_commit() -> None:
        commits.append(len(commits) + 1)
        original_commit()

    monkeypatch.setattr(db, "commit", counting_commit)
    monkeypatch.setattr(
        monitoring_alert_service,
        "schedule_deliveries",
        lambda ids: scheduled_at_commit.append((len(commits), list(ids))),
    )
    base = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    samples = [
        {
            "sample_uid": f"batch-{index}",
            "target_id": target.id,
            "checked_at": (base + timedelta(seconds=10 * index)).isoformat(),
            "success": False,
            "latency_ms": 250.0,
            "status_code": 503,
            "error_code": "tcp_connect_failed",
        }
        for index in range(2)
    ]
    result = monitoring_probe_service.ingest_agent_samples(
        db, test_server, samples, commit=True
    )
    assert result == {"inserted": 2, "skipped": 0, "rejected": 0}
    assert commits == [1]
    assert len(scheduled_at_commit) == 1
    assert scheduled_at_commit[0][0] == 1
    delivery_ids = scheduled_at_commit[0][1]
    assert len(delivery_ids) == 1
    db.expire_all()
    assert db.query(MonitoringProbeSample).count() == 2
    delivery = db.query(MonitoringAlertDelivery).one()
    assert delivery.id == delivery_ids[0]
    assert delivery.event_type == "outage"


def test_slow_success_is_degraded_and_triggers_degraded_alert(
    db: Session,
    regular_user: User,
    test_server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name="Game",
        user_id=regular_user.id,
        server_id=test_server.id,
        target_host="127.0.0.1",
        target_port=25565,
        check_interval_seconds=60,
    )
    channel = MonitoringAlertChannel(
        scope="customer",
        owner_user_id=regular_user.id,
        channel_type="email",
        label="Mail",
        email_address=regular_user.email,
        enabled=True,
    )
    db.add_all([target, channel])
    db.commit()
    db.refresh(target)
    scheduled: list[int] = []
    monkeypatch.setattr(
        monitoring_alert_service,
        "schedule_deliveries",
        lambda ids: scheduled.extend(ids),
    )
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    sample = monitoring_probe_service.record_probe_sample(
        db,
        target,
        checked_at=now,
        success=True,
        latency_ms=1000.0,
        status_code=200,
        source="panel",
        commit=True,
    )
    assert sample is not None
    db.expire_all()
    fresh = db.get(MonitoringTarget, target.id)
    assert fresh is not None and fresh.last_status == "degraded"
    delivery = db.query(MonitoringAlertDelivery).one()
    assert delivery.event_type == "degraded"
    assert scheduled == [delivery.id]

    # Normal schnelle Erfolgsprobe setzt den Zustand wieder auf ok.
    monitoring_probe_service.record_probe_sample(
        db,
        target,
        checked_at=now + timedelta(seconds=10),
        success=True,
        latency_ms=500.0,
        status_code=200,
        source="panel",
        commit=True,
    )
    db.expire_all()
    fresh = db.get(MonitoringTarget, target.id)
    assert fresh is not None and fresh.last_status == "ok"
    assert db.query(MonitoringAlertDelivery).count() == 1


def test_operator_slow_success_is_marked_degraded(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = MonitoringTarget(
        scope="operator",
        probe_type="http",
        name="Langsame API",
        target_url="https://example.test/health",
        timeout_seconds=5,
    )
    monkeypatch.setattr(
        monitoring_operator_service,
        "_http_probe",
        lambda url, timeout: monitoring_operator_service.CheckOutcome(True, 1500.0, 200, None),
    )
    outcome = monitoring_operator_service.evaluate_operator_target(db, target)
    assert outcome.success is True
    assert outcome.degraded is True


def test_module_shop_check_uses_real_shop_services(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services import shop_catalog_service, shop_lifecycle_settings_service

    calls: list[str] = []

    def fake_policy(db=None):
        calls.append("policy")
        return {}

    def fake_list_plans(db_session, *, active_only=False):
        calls.append("plans")
        assert active_only is True
        return []

    monkeypatch.setattr(shop_lifecycle_settings_service, "public_policy", fake_policy)
    monkeypatch.setattr(shop_catalog_service, "list_plans", fake_list_plans)
    healthy = monitoring_operator_service._module_check(db, "module:shop")
    assert healthy.success is True and healthy.status_code == 200
    assert calls == ["policy", "plans"]

    def broken_list_plans(db_session, *, active_only=False):
        raise RuntimeError("shop kaputt")

    monkeypatch.setattr(shop_catalog_service, "list_plans", broken_list_plans)
    broken = monitoring_operator_service._module_check(db, "module:shop")
    assert broken.success is False
    assert broken.error_code == "shop_unavailable"


def test_custom_operator_endpoints_enforce_ssrf_protection(db: Session) -> None:
    http_target = MonitoringTarget(
        scope="operator",
        probe_type="http",
        name="Interner HTTP-Endpunkt",
        target_url="http://127.0.0.1:8000/api/health",
        timeout_seconds=2,
    )
    tcp_target = MonitoringTarget(
        scope="operator",
        probe_type="tcp",
        name="Interner TCP-Endpunkt",
        target_host="127.0.0.1",
        target_port=5432,
        timeout_seconds=2,
    )
    db.add_all([http_target, tcp_target])
    db.commit()
    http_outcome = monitoring_operator_service.evaluate_operator_target(db, http_target)
    tcp_outcome = monitoring_operator_service.evaluate_operator_target(db, tcp_target)
    assert http_outcome.success is False
    assert http_outcome.error_code == "invalid_or_private_url"
    assert tcp_outcome.success is False
    assert tcp_outcome.error_code == "invalid_or_private_url"


# ── Rollups + Retention ─────────────────────────────────────────────────────


def _rollup_target(db: Session, user: User, server: Server) -> MonitoringTarget:
    target = MonitoringTarget(
        scope="customer",
        probe_type="tcp",
        name="Rollup-Ziel",
        user_id=user.id,
        server_id=server.id,
        target_host="127.0.0.1",
        target_port=25565,
        check_interval_seconds=60,
    )
    db.add(target)
    db.commit()
    db.refresh(target)
    return target


@pytest.mark.parametrize(
    ("target_key", "component_key"),
    [
        ("module:shop", "shop"),
        ("module:search", "search"),
        ("module:docs_collab", "docs"),
        ("module:calls_livekit", "calls"),
    ],
)
def test_component_maintenance_covers_module_targets_in_alert_probe_and_rollup(
    db: Session, target_key: str, component_key: str
) -> None:
    bucket = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    target = MonitoringTarget(
        scope="operator",
        probe_type="module_check",
        target_key=target_key,
        name="Modul",
        enabled=True,
        check_interval_seconds=60,
    )
    db.add(target)
    db.flush()
    db.add(
        MonitoringMaintenanceWindow(
            scope="component",
            component_key=component_key,
            title="Modul-Wartung",
            starts_at=bucket + timedelta(minutes=10),
            ends_at=bucket + timedelta(minutes=20),
            status="active",
        )
    )
    db.add_all(
        [
            MonitoringProbeSample(
                target_id=target.id,
                checked_at=bucket + timedelta(minutes=5),
                success=False,
                latency_ms=None,
                maintenance=False,
                source="panel",
            ),
            MonitoringProbeSample(
                target_id=target.id,
                checked_at=bucket + timedelta(minutes=25),
                success=True,
                latency_ms=10.0,
                maintenance=False,
                source="panel",
            ),
        ]
    )
    db.commit()
    at = bucket + timedelta(minutes=15)

    assert monitoring_alert_service.active_maintenance(db, target, at=at).active is True
    assert monitoring_probe_service.target_matches_maintenance(db, target, at=at) is True
    assert monitoring_rollup_service.compute_hourly_rollups(
        db, now=bucket + timedelta(hours=1), lookback_hours=2
    ) == 1
    row = (
        db.query(MonitoringRollupHourly)
        .filter(MonitoringRollupHourly.target_id == target.id)
        .one()
    )
    assert row.maintenance_minutes == pytest.approx(10.0)
    assert row.downtime_minutes == pytest.approx(10.0)


def test_hourly_rollup_computes_p95_downtime_and_maintenance_and_is_idempotent(
    db: Session, regular_user: User, test_server: Server
) -> None:
    target = _rollup_target(db, regular_user, test_server)
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    bucket = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    latencies = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    for index, latency in enumerate(latencies):
        failed = index in (7, 8)
        db.add(
            MonitoringProbeSample(
                target_id=target.id,
                checked_at=bucket + timedelta(minutes=index),
                success=not failed,
                latency_ms=None if failed else float(latency),
                maintenance=False,
                source="agent",
            )
        )
    # Wartungsprobe am Stundenende (deckt 60 s bis zum Stundenende ab).
    db.add(
        MonitoringProbeSample(
            target_id=target.id,
            checked_at=bucket + timedelta(minutes=59),
            success=False,
            latency_ms=None,
            maintenance=True,
            source="agent",
        )
    )
    # Zusaetzlich ein geplantes Wartungsfenster (10:30-10:31) ohne Probe.
    db.add(
        MonitoringMaintenanceWindow(
            scope="server",
            server_id=test_server.id,
            title="Wartung",
            starts_at=bucket + timedelta(minutes=30),
            ends_at=bucket + timedelta(minutes=31),
            status="scheduled",
        )
    )
    db.commit()

    processed = monitoring_rollup_service.compute_hourly_rollups(db, now=now)
    assert processed == 1
    row = (
        db.query(MonitoringRollupHourly)
        .filter(MonitoringRollupHourly.target_id == target.id)
        .one()
    )
    assert row.bucket_start.replace(tzinfo=timezone.utc) == bucket
    assert row.probe_count == 10
    assert row.success_count == 8
    assert row.uptime_percent == pytest.approx(80.0)
    assert row.avg_latency_ms == pytest.approx(47.5)
    assert row.p95_latency_ms == pytest.approx(100.0)
    assert row.downtime_minutes == pytest.approx(2.0)
    assert row.maintenance_minutes == pytest.approx(2.0)
    row_id = row.id

    # Idempotent: zweiter Lauf aktualisiert dieselbe Zeile, keine Duplikate.
    processed_again = monitoring_rollup_service.compute_hourly_rollups(db, now=now)
    assert processed_again == 1
    rows = db.query(MonitoringRollupHourly).filter(MonitoringRollupHourly.target_id == target.id).all()
    assert len(rows) == 1
    assert rows[0].id == row_id
    assert rows[0].p95_latency_ms == pytest.approx(100.0)
    assert rows[0].maintenance_minutes == pytest.approx(2.0)

    # Tages-Verdichtung aus den Stundenwerten, idempotent.
    daily_processed = monitoring_rollup_service.compute_daily_rollups(db, now=now, days=1)
    assert daily_processed == 1
    daily = (
        db.query(MonitoringRollupDaily)
        .filter(MonitoringRollupDaily.target_id == target.id)
        .one()
    )
    assert daily.day == bucket.date()
    assert daily.probe_count == 10
    assert daily.success_count == 8
    assert daily.uptime_percent == pytest.approx(80.0)
    assert daily.avg_latency_ms == pytest.approx(47.5)
    assert daily.p95_latency_ms == pytest.approx(100.0)
    assert daily.downtime_minutes == pytest.approx(2.0)
    assert daily.maintenance_minutes == pytest.approx(2.0)
    daily_id = daily.id
    assert monitoring_rollup_service.compute_daily_rollups(db, now=now, days=1) == 1
    assert db.query(MonitoringRollupDaily).filter(MonitoringRollupDaily.target_id == target.id).count() == 1
    assert db.query(MonitoringRollupDaily).filter(MonitoringRollupDaily.target_id == target.id).one().id == daily_id


def test_hourly_rollup_counts_downtime_across_hour_boundary_without_double_count(
    db: Session, regular_user: User, test_server: Server
) -> None:
    target = _rollup_target(db, regular_user, test_server)
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    db.add_all(
        [
            MonitoringProbeSample(
                target_id=target.id,
                checked_at=datetime(2026, 12, 16, 10, 59, 50, tzinfo=timezone.utc),
                success=False,
                latency_ms=None,
                maintenance=False,
                source="agent",
            ),
            MonitoringProbeSample(
                target_id=target.id,
                checked_at=datetime(2026, 12, 16, 11, 0, 20, tzinfo=timezone.utc),
                success=True,
                latency_ms=10.0,
                maintenance=False,
                source="agent",
            ),
        ]
    )
    db.commit()
    assert monitoring_rollup_service.compute_hourly_rollups(
        db, now=now, lookback_hours=4
    ) == 2
    rows = {
        row.bucket_start.replace(tzinfo=timezone.utc): row
        for row in db.query(MonitoringRollupHourly)
        .filter(MonitoringRollupHourly.target_id == target.id)
        .all()
    }
    ten = rows[datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)]
    eleven = rows[datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc)]
    assert ten.downtime_minutes == pytest.approx(10.0 / 60.0, abs=1e-3)
    assert eleven.downtime_minutes == pytest.approx(20.0 / 60.0, abs=1e-3)
    assert ten.downtime_minutes + eleven.downtime_minutes == pytest.approx(0.5, abs=1e-3)

    # Erneuter Lauf ueberschreibt idempotent und zaehlt die Grenze nicht doppelt.
    assert monitoring_rollup_service.compute_hourly_rollups(
        db, now=now, lookback_hours=4
    ) == 2
    db.expire_all()
    eleven_again = (
        db.query(MonitoringRollupHourly)
        .filter(
            MonitoringRollupHourly.target_id == target.id,
            MonitoringRollupHourly.bucket_start
            == datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc),
        )
        .one()
    )
    assert eleven_again.downtime_minutes == pytest.approx(20.0 / 60.0, abs=1e-3)


def test_hourly_rollup_uses_predecessor_before_lookback_window(
    db: Session, regular_user: User, test_server: Server
) -> None:
    target = _rollup_target(db, regular_user, test_server)
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    db.add_all(
        [
            MonitoringProbeSample(
                target_id=target.id,
                checked_at=datetime(2026, 12, 16, 7, 59, 50, tzinfo=timezone.utc),
                success=False,
                latency_ms=None,
                maintenance=False,
                source="agent",
            ),
            MonitoringProbeSample(
                target_id=target.id,
                checked_at=datetime(2026, 12, 16, 8, 0, 20, tzinfo=timezone.utc),
                success=True,
                latency_ms=10.0,
                maintenance=False,
                source="agent",
            ),
        ]
    )
    db.commit()
    assert monitoring_rollup_service.compute_hourly_rollups(
        db, now=now, lookback_hours=4
    ) == 1
    row = db.query(MonitoringRollupHourly).filter_by(target_id=target.id).one()
    assert row.bucket_start.replace(tzinfo=timezone.utc) == datetime(
        2026, 12, 16, 8, 0, tzinfo=timezone.utc
    )
    assert row.downtime_minutes == pytest.approx(20.0 / 60.0, abs=1e-3)


def test_daily_rollup_latency_weights_successful_probes_only(
    db: Session, regular_user: User, test_server: Server
) -> None:
    target = _rollup_target(db, regular_user, test_server)
    day = date(2026, 12, 16)
    base = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    db.add_all(
        [
            MonitoringRollupHourly(
                target_id=target.id,
                bucket_start=base,
                probe_count=100,
                success_count=19,
                avg_latency_ms=100.0,
                p95_latency_ms=100.0,
            ),
            MonitoringRollupHourly(
                target_id=target.id,
                bucket_start=base + timedelta(hours=1),
                probe_count=10,
                success_count=1,
                avg_latency_ms=500.0,
                p95_latency_ms=500.0,
            ),
        ]
    )
    db.commit()
    assert monitoring_rollup_service.compute_daily_rollups(db, day=day) == 1
    daily = (
        db.query(MonitoringRollupDaily)
        .filter(
            MonitoringRollupDaily.target_id == target.id,
            MonitoringRollupDaily.day == day,
        )
        .one()
    )
    assert daily.probe_count == 110
    assert daily.success_count == 20
    assert daily.avg_latency_ms == pytest.approx(120.0)
    assert daily.p95_latency_ms == pytest.approx(100.0)


def test_scheduler_rollup_lookback_processes_late_samples_beyond_three_hours(
    db: Session, regular_user: User, test_server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services import scheduler_service

    target = _rollup_target(db, regular_user, test_server)
    now = datetime.now(timezone.utc)
    bucket = monitoring_rollup_service.floor_hour(now) - timedelta(hours=6)
    db.add(
        MonitoringProbeSample(
            target_id=target.id,
            checked_at=bucket + timedelta(minutes=5),
            success=True,
            latency_ms=10.0,
            maintenance=False,
            source="agent",
        )
    )
    db.commit()

    class _SessionProxy:
        def __getattr__(self, name):
            return getattr(db, name)

        def close(self) -> None:
            return None

    monkeypatch.setattr(scheduler_service, "SessionLocal", lambda: _SessionProxy())
    result = scheduler_service._run_monitoring_rollup_sync()
    assert result["hourly"] == 1
    row = (
        db.query(MonitoringRollupHourly)
        .filter(
            MonitoringRollupHourly.target_id == target.id,
            MonitoringRollupHourly.bucket_start == bucket,
        )
        .one()
    )
    assert row.success_count == 1


def test_daily_retention_keeps_exactly_configured_days(
    db: Session, regular_user: User, test_server: Server
) -> None:
    target = _rollup_target(db, regular_user, test_server)
    _set_setting(db, "monitoring_daily_retention_days", "365")
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    db.add_all(
        [
            MonitoringRollupDaily(
                target_id=target.id,
                day=date(2025, 12, 16),
                probe_count=1,
                success_count=1,
            ),
            MonitoringRollupDaily(
                target_id=target.id,
                day=date(2025, 12, 17),
                probe_count=1,
                success_count=1,
            ),
            MonitoringRollupDaily(
                target_id=target.id,
                day=date(2026, 12, 16),
                probe_count=1,
                success_count=1,
            ),
        ]
    )
    db.commit()
    deleted = monitoring_rollup_service.cleanup_expired_monitoring_data(db, now=now)
    assert deleted["rollups_daily"] == 1
    remaining = {
        row.day
        for row in db.query(MonitoringRollupDaily)
        .filter(MonitoringRollupDaily.target_id == target.id)
        .all()
    }
    assert remaining == {date(2025, 12, 17), date(2026, 12, 16)}


def test_retention_cleanup_respects_configured_days_and_is_idempotent(
    db: Session, regular_user: User, test_server: Server
) -> None:
    target = _rollup_target(db, regular_user, test_server)
    _set_setting(db, "monitoring_probe_retention_days", "2")
    _set_setting(db, "monitoring_hourly_retention_days", "5")
    _set_setting(db, "monitoring_daily_retention_days", "10")
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    db.add_all(
        [
            MonitoringProbeSample(
                target_id=target.id,
                checked_at=now - timedelta(days=3),
                success=True,
                latency_ms=5.0,
            ),
            MonitoringProbeSample(
                target_id=target.id,
                checked_at=now - timedelta(hours=1),
                success=True,
                latency_ms=5.0,
            ),
        ]
    )
    db.add_all(
        [
            MonitoringRollupHourly(
                target_id=target.id,
                bucket_start=now - timedelta(days=6),
                probe_count=1,
                success_count=1,
            ),
            MonitoringRollupHourly(
                target_id=target.id,
                bucket_start=now - timedelta(days=1),
                probe_count=1,
                success_count=1,
            ),
        ]
    )
    db.add_all(
        [
            MonitoringRollupDaily(
                target_id=target.id,
                day=(now - timedelta(days=12)).date(),
                probe_count=1,
                success_count=1,
            ),
            MonitoringRollupDaily(
                target_id=target.id,
                day=(now - timedelta(days=2)).date(),
                probe_count=1,
                success_count=1,
            ),
        ]
    )
    db.commit()

    deleted = monitoring_rollup_service.cleanup_expired_monitoring_data(db, now=now)
    assert deleted == {"probe_samples": 1, "rollups_hourly": 1, "rollups_daily": 1}
    assert db.query(MonitoringProbeSample).count() == 1
    assert db.query(MonitoringRollupHourly).count() == 1
    assert db.query(MonitoringRollupDaily).count() == 1
    again = monitoring_rollup_service.cleanup_expired_monitoring_data(db, now=now)
    assert again == {"probe_samples": 0, "rollups_hourly": 0, "rollups_daily": 0}


def test_scheduler_ensures_monitoring_jobs() -> None:
    from services import scheduler_service

    scheduler = scheduler_service.get_scheduler()
    ids = {
        "global_monitoring_operator_checks",
        "global_monitoring_customer_panel_checks",
        "global_monitoring_rollups",
        "global_monitoring_retention",
    }
    scheduler_service._ensure_monitoring_jobs()
    try:
        present = {job.id for job in scheduler.get_jobs()}
        assert ids <= present
    finally:
        for job_id in ids:
            try:
                scheduler.remove_job(job_id)
            except Exception:
                pass
