"""Fokussierte Tests fuer Phase 4.1: Monitoring-Grundlagen.

Decken die beiden Modulschalter samt Aufbewahrungsfristen, die neuen
Permissions, die Pass-AN/AUS-Aufloesung inklusive Add-ons und 409 bei aktivem
Pass, die CheckConstraints sowie die Verschluesselung der Alarm-Webhooks ab.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    MonitoringAlertChannel,
    MonitoringMaintenanceWindow,
    MonitoringProbeSample,
    MonitoringStatusPage,
    MonitoringTarget,
    PassPlan,
    Role,
    RoleMonitoringQuota,
    ShopAddon,
    ShopEntitlement,
    ShopOrder,
    ShopOrderItem,
    User,
)
from schemas.shop import ShopAddonWrite
from services import (
    monitoring_quota_service,
    pass_entitlement_service,
    role_service,
    shop_addon_service,
)
from services.panel_settings_service import (
    MONITORING_RETENTION_DEFAULTS,
    PanelSettingsService,
    monitoring_customer_enabled,
    monitoring_operator_enabled,
    monitoring_retention_days,
)
from services.permission_catalog import ALL_KEYS, GLOBAL_KEYS, SERVER_KEYS

NEW_GLOBAL_PERMISSIONS = (
    "monitoring.status_page.manage",
    "monitoring.operator.manage",
    "ai.maintenance.manage",
)
NEW_SERVER_PERMISSIONS = (
    "server.monitoring.manage",
    "server.maintenance.manage",
)


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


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


@pytest.fixture
def passes_on(db: Session):
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    _set_setting(db, "passes_enabled", "true")
    return db


def _plan(db: Session, slug: str) -> PassPlan:
    return db.query(PassPlan).filter(PassPlan.slug == slug).one()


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


def _addon_entitlement(
    db: Session, user: User, addon: ShopAddon
) -> ShopEntitlement:
    order = ShopOrder(
        number=f"ORD-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        status="paid",
        months=1,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
    )
    db.add(order)
    db.flush()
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
    db.add(item)
    db.flush()
    entitlement = ShopEntitlement(
        user_id=user.id,
        order_id=order.id,
        order_item_id=item.id,
        kind="addon",
        label=addon.name,
        addon_id=addon.id,
        status="active",
    )
    db.add(entitlement)
    db.commit()
    return entitlement


# ── Modulschalter + Aufbewahrungsfristen ────────────────────────────────────


def test_monitoring_switches_default_true_and_retention_defaults(
    db: Session, client: TestClient, owner_cookies: dict
) -> None:
    assert monitoring_operator_enabled(db=db) is True
    assert monitoring_customer_enabled(db=db) is True
    retention = monitoring_retention_days(db=db)
    assert retention == {
        "monitoring_probe_retention_days": 7,
        "monitoring_hourly_retention_days": 90,
        "monitoring_daily_retention_days": 365,
    }

    res = client.get("/api/settings", cookies=owner_cookies)
    assert res.status_code == 200
    body = res.json()
    assert body["monitoring_operator_enabled"] is True
    assert body["monitoring_customer_enabled"] is True
    assert body["monitoring_probe_retention_days"] == 7
    assert body["monitoring_hourly_retention_days"] == 90
    assert body["monitoring_daily_retention_days"] == 365

    public = client.get("/api/settings/public")
    assert public.status_code == 200
    pbody = public.json()
    assert pbody["monitoring_operator_enabled"] is True
    assert pbody["monitoring_customer_enabled"] is True


def test_customer_switch_off_leaves_operator_running(
    db: Session, client: TestClient, owner_cookies: dict
) -> None:
    res = client.post(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"monitoring_customer_enabled": False},
    )
    assert res.status_code == 200

    PanelSettingsService.invalidate_cache()
    assert monitoring_customer_enabled(db=db) is False
    assert monitoring_operator_enabled(db=db) is True

    body = client.get("/api/settings/public").json()
    assert body["monitoring_customer_enabled"] is False
    assert body["monitoring_operator_enabled"] is True


def test_monitoring_operator_switch_can_be_toggled_independently(
    db: Session, client: TestClient, owner_cookies: dict
) -> None:
    res = client.post(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"monitoring_operator_enabled": False},
    )
    assert res.status_code == 200
    PanelSettingsService.invalidate_cache()
    assert monitoring_operator_enabled(db=db) is False
    assert monitoring_customer_enabled(db=db) is True


def test_monitoring_retention_settings_accept_valid_values(
    db: Session, client: TestClient, owner_cookies: dict
) -> None:
    res = client.post(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "monitoring_probe_retention_days": 14,
            "monitoring_hourly_retention_days": 120,
            "monitoring_daily_retention_days": 730,
        },
    )
    assert res.status_code == 200
    PanelSettingsService.invalidate_cache()
    assert monitoring_retention_days(db=db) == {
        "monitoring_probe_retention_days": 14,
        "monitoring_hourly_retention_days": 120,
        "monitoring_daily_retention_days": 730,
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"monitoring_probe_retention_days": 0},
        {"monitoring_hourly_retention_days": 0},
        {"monitoring_daily_retention_days": 9999},
    ],
)
def test_monitoring_retention_settings_reject_out_of_range(
    client: TestClient, owner_cookies: dict, payload: dict
) -> None:
    res = client.post(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json=payload,
    )
    assert res.status_code == 400


# ── Permissions ─────────────────────────────────────────────────────────────


def test_new_monitoring_permissions_are_catalogued() -> None:
    for key in NEW_GLOBAL_PERMISSIONS:
        assert key in GLOBAL_KEYS, f"{key} muss global sein"
        assert key in ALL_KEYS
    for key in NEW_SERVER_PERMISSIONS:
        assert key in SERVER_KEYS, f"{key} muss serverbezogen sein"
        assert key in ALL_KEYS


# ── Pass-Presets + CheckConstraints ─────────────────────────────────────────


def test_pass_plan_monitoring_presets(passes_on: Session) -> None:
    expected = {
        "free": (300, 2, 2, False, 7, False),
        "plus": (60, 5, 5, True, 30, True),
        "pro": (30, 15, 15, True, 90, True),
        "max": (15, None, None, True, 365, True),
    }
    for slug, values in expected.items():
        plan = _plan(passes_on, slug)
        assert (
            plan.monitoring_min_interval_seconds,
            plan.monitoring_max_servers,
            plan.monitoring_max_endpoints,
            plan.monitoring_custom_domain_enabled,
            plan.monitoring_uptime_history_days,
            plan.monitoring_discord_alerts_enabled,
        ) == values


def test_pass_plan_monitoring_check_constraints(passes_on: Session) -> None:
    plan = _plan(passes_on, "free")
    plan.monitoring_min_interval_seconds = 0
    with pytest.raises(IntegrityError):
        passes_on.commit()
    passes_on.rollback()

    plan = _plan(passes_on, "free")
    plan.monitoring_uptime_history_days = 0
    with pytest.raises(IntegrityError):
        passes_on.commit()
    passes_on.rollback()

    plan = _plan(passes_on, "free")
    plan.monitoring_max_servers = -1
    with pytest.raises(IntegrityError):
        passes_on.commit()
    passes_on.rollback()


def test_role_monitoring_quota_check_constraints(
    passes_on: Session, regular_user: User
) -> None:
    row = RoleMonitoringQuota(
        role_id=_role_id(passes_on, regular_user),
        monitoring_min_interval_seconds=0,
    )
    passes_on.add(row)
    with pytest.raises(IntegrityError):
        passes_on.commit()
    passes_on.rollback()


def test_pass_plan_admin_endpoint_exposes_and_updates_monitoring_fields(
    client: TestClient, owner_cookies: dict, passes_on: Session
) -> None:
    listed = client.get("/api/passes/admin/plans", cookies=owner_cookies)
    assert listed.status_code == 200
    by_slug = {plan["slug"]: plan for plan in listed.json()}
    assert by_slug["free"]["monitoring_min_interval_seconds"] == 300
    assert by_slug["plus"]["monitoring_max_servers"] == 5
    assert by_slug["max"]["monitoring_max_servers"] is None
    assert by_slug["max"]["monitoring_uptime_history_days"] == 365

    free_id = by_slug["free"]["id"]
    updated = client.put(
        f"/api/passes/admin/plans/{free_id}",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "monitoring_min_interval_seconds": 45,
            "monitoring_max_servers": 4,
            "monitoring_max_endpoints": 6,
            "monitoring_custom_domain_enabled": True,
            "monitoring_uptime_history_days": 14,
            "monitoring_discord_alerts_enabled": True,
        },
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["monitoring_min_interval_seconds"] == 45
    assert body["monitoring_max_servers"] == 4
    assert body["monitoring_max_endpoints"] == 6
    assert body["monitoring_custom_domain_enabled"] is True
    assert body["monitoring_uptime_history_days"] == 14
    assert body["monitoring_discord_alerts_enabled"] is True


# ── Aufloesung: Pass AN + Add-ons, Pass AUS + Rolle ─────────────────────────


def test_resolve_with_pass_on_uses_plan_values(
    passes_on: Session, regular_user: User
) -> None:
    quota = monitoring_quota_service.resolve(passes_on, regular_user)
    assert quota.monitoring_min_interval_seconds == 300
    assert quota.monitoring_max_servers == 2
    assert quota.monitoring_max_endpoints == 2
    assert quota.monitoring_custom_domain_enabled is False
    assert quota.monitoring_uptime_history_days == 7
    assert quota.monitoring_discord_alerts_enabled is False


def test_resolve_with_pass_on_adds_account_monitoring_addons(
    passes_on: Session, regular_user: User, owner_user: User
) -> None:
    addon = shop_addon_service.create_addon(
        passes_on,
        ShopAddonWrite(
            slug=f"mon-{uuid4().hex[:8]}",
            name="Monitoring Plus",
            category="monitoring",
            price_cents=499,
            extra_monitored_servers=3,
            extra_monitoring_endpoints=2,
        ),
        actor_id=owner_user.id,
    )
    assert addon.scope == "account"
    _addon_entitlement(passes_on, regular_user, addon)

    quota = monitoring_quota_service.resolve(passes_on, regular_user)
    assert quota.monitoring_max_servers == 5
    assert quota.monitoring_max_endpoints == 4
    # Nicht-monitoring Felder bleiben aus der Stufe.
    assert quota.monitoring_min_interval_seconds == 300


def test_resolve_unlimited_plan_stays_unlimited_with_addon(
    passes_on: Session, regular_user: User, owner_user: User
) -> None:
    max_plan = _plan(passes_on, "max")
    max_plan.is_default_free = True
    free_plan = _plan(passes_on, "free")
    free_plan.is_default_free = False
    passes_on.commit()

    addon = shop_addon_service.create_addon(
        passes_on,
        ShopAddonWrite(
            slug=f"mon-{uuid4().hex[:8]}",
            name="Monitoring Extra",
            category="monitoring",
            price_cents=399,
            extra_monitored_servers=5,
        ),
        actor_id=owner_user.id,
    )
    _addon_entitlement(passes_on, regular_user, addon)

    quota = monitoring_quota_service.resolve(passes_on, regular_user)
    assert quota.monitoring_max_servers is None
    assert quota.monitoring_max_endpoints is None
    assert quota.monitoring_uptime_history_days == 365


def test_owner_bypass_is_unlimited(passes_on: Session, owner_user: User) -> None:
    quota = monitoring_quota_service.resolve(passes_on, owner_user)
    assert quota.monitoring_min_interval_seconds == 1
    assert quota.monitoring_max_servers is None
    assert quota.monitoring_max_endpoints is None
    assert quota.monitoring_custom_domain_enabled is True
    assert quota.monitoring_discord_alerts_enabled is True


def test_resolve_with_pass_off_uses_role_quota(
    passes_on: Session, regular_user: User
) -> None:
    _set_setting(passes_on, "passes_enabled", "false")
    role_id = _role_id(passes_on, regular_user)
    monitoring_quota_service.upsert_role_quota(
        passes_on,
        role_id,
        monitoring_min_interval_seconds=120,
        monitoring_max_servers=7,
        monitoring_max_endpoints=3,
        monitoring_custom_domain_enabled=True,
        monitoring_uptime_history_days=30,
        monitoring_discord_alerts_enabled=True,
    )
    passes_on.commit()

    quota = monitoring_quota_service.resolve(passes_on, regular_user)
    assert quota.monitoring_min_interval_seconds == 120
    assert quota.monitoring_max_servers == 7
    assert quota.monitoring_max_endpoints == 3
    assert quota.monitoring_custom_domain_enabled is True
    assert quota.monitoring_uptime_history_days == 30
    assert quota.monitoring_discord_alerts_enabled is True


# ── Rollen-Endpunkte + 409 bei aktivem Pass ─────────────────────────────────


def test_role_monitoring_quota_put_returns_409_when_passes_enabled(
    client: TestClient, owner_cookies: dict, regular_user: User, passes_on: Session
) -> None:
    role_id = _role_id(passes_on, regular_user)
    res = client.put(
        f"/api/roles/{role_id}/monitoring-quota",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "monitoring_min_interval_seconds": 60,
            "monitoring_max_servers": 5,
            "monitoring_max_endpoints": 5,
            "monitoring_custom_domain_enabled": True,
            "monitoring_uptime_history_days": 30,
            "monitoring_discord_alerts_enabled": True,
        },
    )
    assert res.status_code == 409


def test_role_monitoring_quota_roundtrip_when_passes_disabled(
    client: TestClient, owner_cookies: dict, regular_user: User, passes_on: Session
) -> None:
    _set_setting(passes_on, "passes_enabled", "false")
    role_id = _role_id(passes_on, regular_user)

    payload = {
        "monitoring_min_interval_seconds": 45,
        "monitoring_max_servers": 9,
        "monitoring_max_endpoints": 4,
        "monitoring_custom_domain_enabled": True,
        "monitoring_uptime_history_days": 60,
        "monitoring_discord_alerts_enabled": True,
    }
    put = client.put(
        f"/api/roles/{role_id}/monitoring-quota",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json=payload,
    )
    assert put.status_code == 200
    assert put.json() == payload

    got = client.get(
        f"/api/roles/{role_id}/monitoring-quota", cookies=owner_cookies
    )
    assert got.status_code == 200
    assert got.json() == payload


def test_role_monitoring_quota_invalid_interval_rejected(
    client: TestClient, owner_cookies: dict, regular_user: User, passes_on: Session
) -> None:
    _set_setting(passes_on, "passes_enabled", "false")
    role_id = _role_id(passes_on, regular_user)
    res = client.put(
        f"/api/roles/{role_id}/monitoring-quota",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"monitoring_min_interval_seconds": 0},
    )
    assert res.status_code == 422


# ── Monitoring-Quota-Endpunkt ───────────────────────────────────────────────


def test_monitoring_quota_endpoint_requires_auth(client: TestClient) -> None:
    assert client.get("/api/monitoring/quota").status_code == 401


def test_monitoring_quota_endpoint_returns_switches_and_quota(
    client: TestClient, user_cookies: dict, passes_on: Session
) -> None:
    res = client.get("/api/monitoring/quota", cookies=user_cookies)
    assert res.status_code == 200
    body = res.json()
    assert body["passes_enabled"] is True
    assert body["monitoring_operator_enabled"] is True
    assert body["monitoring_customer_enabled"] is True
    assert body["quota"]["monitoring_min_interval_seconds"] == 300
    assert body["quota"]["monitoring_max_servers"] == 2
    assert body["quota"]["monitoring_max_endpoints"] == 2
    assert body["quota"]["monitoring_uptime_history_days"] == 7


# ── Datenmodell: Webhook-Verschluesselung + Constraints ─────────────────────


def test_alert_channel_webhook_encrypts_and_hides_url_in_repr(
    db: Session, regular_user: User
) -> None:
    url = "https://discord.com/api/webhooks/123456/secret-token"
    channel = MonitoringAlertChannel(
        scope="customer",
        owner_user_id=regular_user.id,
        channel_type="discord_webhook",
        label="Discord",
    )
    channel.webhook_url = url
    db.add(channel)
    db.commit()
    db.refresh(channel)

    assert channel.webhook_url_encrypted
    assert url not in channel.webhook_url_encrypted
    assert channel.webhook_url == url
    assert url not in repr(channel)
    assert "secret-token" not in repr(channel)


def test_alert_channel_check_constraint_requires_matching_target(
    db: Session, regular_user: User
) -> None:
    channel = MonitoringAlertChannel(
        scope="customer",
        owner_user_id=regular_user.id,
        channel_type="email",
    )
    db.add(channel)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_monitoring_target_check_constraint_rejects_unknown_probe_type(
    db: Session, regular_user: User
) -> None:
    target = MonitoringTarget(
        scope="customer",
        probe_type="gibt-es-nicht",
        name="Kaputt",
        user_id=regular_user.id,
    )
    db.add(target)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_monitoring_maintenance_window_requires_matching_scope(
    db: Session, test_server
) -> None:
    window = MonitoringMaintenanceWindow(
        scope="server",
        server_id=None,
        title="Ohne Server",
        starts_at=datetime.now(timezone.utc),
    )
    db.add(window)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_monitoring_tables_accept_core_rows(db: Session, regular_user: User) -> None:
    page = MonitoringStatusPage(
        scope="customer", owner_user_id=regular_user.id, slug="kunde-test"
    )
    db.add(page)
    db.flush()
    target = MonitoringTarget(
        scope="customer",
        probe_type="http",
        name="Web",
        user_id=regular_user.id,
        status_page_id=page.id,
        target_url="https://example.test",
        public_visible=True,
    )
    db.add(target)
    db.flush()
    sample = MonitoringProbeSample(
        target_id=target.id,
        success=True,
        latency_ms=42.0,
        status_code=200,
    )
    db.add(sample)
    db.commit()
    assert sample.id is not None
