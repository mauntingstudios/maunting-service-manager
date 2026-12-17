"""Fokussierte Tests fuer den zentralen Domain-Kern (Etappe 1).

Decken Domain-Kontingent (Permission, Pass AN/AUS, Rollen-Fallback, Owner),
Endpunkte inkl. Quota, symmetrische Kollisionspruefung, Verifikation von
Basisdomain und Zuordnungen samt Caddy-Anbindung, Schema-Constraints sowie
die Betreiber-Trennung ab.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    DomainAssignment,
    FrontendSettings,
    MonitoringStatusPage,
    PassPlan,
    Role,
    RoleDomainQuota,
    Server,
    User,
    UserDomain,
)
from services import (
    caddy_service,
    domain_quota_service,
    domain_service,
    pass_entitlement_service,
    role_service,
    shop_lifecycle_settings_service,
    frontend_domain_service,
)
from services.panel_settings_service import PanelSettingsService
from services.permission_catalog import ALL_KEYS, GLOBAL_KEYS


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _set_setting(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _reset_domain_settings(db: Session):
    yield
    _set_setting(db, "passes_enabled", "true")
    _set_setting(db, "monitoring_status_base_domain", "")
    _set_setting(db, "cloudflare_default_zone", "")


@pytest.fixture
def passes_on(db: Session) -> Session:
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    _set_setting(db, "passes_enabled", "true")
    return db


def _plan(db: Session, slug: str) -> PassPlan:
    return db.query(PassPlan).filter(PassPlan.slug == slug).one()


def _grant_role(db: Session, user: User, keys: list[str]) -> Role:
    role = role_service.create_role(
        db, f"dom-{uuid4().hex[:8]}", None, keys, commit=True
    )
    user.role_id = role.id
    db.commit()
    db.refresh(user)
    return role


def _create_verified_domain(db: Session, user: User, domain: str) -> UserDomain:
    row = UserDomain(
        owner_user_id=user.id,
        domain=domain,
        verify_token=uuid4().hex,
        verified=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# ── Permission + Pass/Rollen-Kontingent ────────────────────────────────────


def test_domains_manage_permission_is_catalogued() -> None:
    assert "domains.manage" in GLOBAL_KEYS
    assert "domains.manage" in ALL_KEYS


def test_pass_plan_domain_presets(passes_on: Session) -> None:
    expected = {"free": 0, "plus": 1, "pro": 5, "max": None}
    for slug, max_domains in expected.items():
        assert _plan(passes_on, slug).max_domains == max_domains


def test_pass_plan_max_domains_check_constraint(passes_on: Session) -> None:
    plan = _plan(passes_on, "free")
    plan.max_domains = -1
    with pytest.raises(IntegrityError):
        passes_on.commit()
    passes_on.rollback()


def test_role_domain_quota_check_constraint(
    passes_on: Session, regular_user: User
) -> None:
    role = _grant_role(passes_on, regular_user, ["domains.manage"])
    row = RoleDomainQuota(role_id=role.id, domains_enabled=True, max_domains=-1)
    passes_on.add(row)
    with pytest.raises(IntegrityError):
        passes_on.commit()
    passes_on.rollback()


def test_pass_plan_admin_endpoint_exposes_and_updates_max_domains(
    client: TestClient, owner_cookies: dict, passes_on: Session
) -> None:
    listed = client.get("/api/passes/admin/plans", cookies=owner_cookies)
    assert listed.status_code == 200
    by_slug = {plan["slug"]: plan for plan in listed.json()}
    assert by_slug["free"]["max_domains"] == 0
    assert by_slug["plus"]["max_domains"] == 1
    assert by_slug["pro"]["max_domains"] == 5
    assert by_slug["max"]["max_domains"] is None

    free_id = by_slug["free"]["id"]
    updated = client.put(
        f"/api/passes/admin/plans/{free_id}",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"max_domains": 2},
    )
    assert updated.status_code == 200
    assert updated.json()["max_domains"] == 2

    unlimited = client.put(
        f"/api/passes/admin/plans/{free_id}",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"max_domains": None},
    )
    assert unlimited.status_code == 200
    assert unlimited.json()["max_domains"] is None


def test_resolve_with_pass_on_uses_plan_values(
    passes_on: Session, regular_user: User
) -> None:
    quota = domain_quota_service.resolve(passes_on, regular_user)
    assert quota.domains_enabled is True
    assert quota.max_domains == 0

    plan = _plan(passes_on, "free")
    plan.is_default_free = False
    pro = _plan(passes_on, "pro")
    pro.is_default_free = True
    passes_on.commit()

    quota = domain_quota_service.resolve(passes_on, regular_user)
    assert quota.max_domains == 5


def test_resolve_with_pass_off_uses_role_quota(
    passes_on: Session, regular_user: User
) -> None:
    _set_setting(passes_on, "passes_enabled", "false")
    role = _grant_role(passes_on, regular_user, ["domains.manage"])
    domain_quota_service.upsert_role_quota(
        passes_on, role.id, domains_enabled=True, max_domains=3
    )
    passes_on.commit()

    quota = domain_quota_service.resolve(passes_on, regular_user)
    assert quota.domains_enabled is True
    assert quota.max_domains == 3

    domain_quota_service.upsert_role_quota(
        passes_on, role.id, domains_enabled=False, max_domains=3
    )
    passes_on.commit()
    quota = domain_quota_service.resolve(passes_on, regular_user)
    assert quota.domains_enabled is False


def test_owner_bypass_is_unlimited(passes_on: Session, owner_user: User) -> None:
    quota = domain_quota_service.resolve(passes_on, owner_user)
    assert quota.domains_enabled is True
    assert quota.max_domains is None


def test_role_domain_quota_put_returns_409_when_passes_enabled(
    client: TestClient, owner_cookies: dict, regular_user: User, passes_on: Session
) -> None:
    role = _grant_role(passes_on, regular_user, ["domains.manage"])
    res = client.put(
        f"/api/roles/{role.id}/domain-quota",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domains_enabled": True, "max_domains": 2},
    )
    assert res.status_code == 409


def test_role_domain_quota_roundtrip_when_passes_disabled(
    client: TestClient, owner_cookies: dict, regular_user: User, passes_on: Session
) -> None:
    _set_setting(passes_on, "passes_enabled", "false")
    role = _grant_role(passes_on, regular_user, ["domains.manage"])
    payload = {"domains_enabled": True, "max_domains": 2}

    put = client.put(
        f"/api/roles/{role.id}/domain-quota",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json=payload,
    )
    assert put.status_code == 200
    assert put.json() == payload

    got = client.get(
        f"/api/roles/{role.id}/domain-quota", cookies=owner_cookies
    )
    assert got.status_code == 200
    assert got.json() == payload


def test_domain_quota_endpoint_requires_auth(client: TestClient) -> None:
    assert client.get("/api/domains/quota").status_code == 401


def test_domain_quota_endpoint_returns_quota(
    client: TestClient, user_cookies: dict, passes_on: Session
) -> None:
    res = client.get("/api/domains/quota", cookies=user_cookies)
    assert res.status_code == 200
    body = res.json()
    assert body["passes_enabled"] is True
    assert body["used_domains"] == 0
    assert body["quota"] == {"domains_enabled": True, "max_domains": 0}

    _set_setting(passes_on, "passes_enabled", "false")
    regular = passes_on.query(User).filter(User.username == "user1").one()
    role = _grant_role(passes_on, regular, ["domains.manage"])
    domain_quota_service.upsert_role_quota(
        passes_on, role.id, domains_enabled=True, max_domains=4
    )
    passes_on.commit()

    res = client.get("/api/domains/quota", cookies=user_cookies)
    assert res.status_code == 200
    body = res.json()
    assert body["passes_enabled"] is False
    assert body["quota"] == {"domains_enabled": True, "max_domains": 4}


# ── Endpunkte: Anlegen, Verifizieren, Kollisionen, Loeschen ─────────────────


def test_create_domain_requires_permission(
    client: TestClient, user_cookies: dict, passes_on: Session
) -> None:
    res = client.post(
        "/api/domains",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"domain": "meine-domain.de"},
    )
    assert res.status_code == 403


def test_create_domain_enforces_role_quota(
    client: TestClient, user_cookies: dict, regular_user: User, passes_on: Session
) -> None:
    _set_setting(passes_on, "passes_enabled", "false")
    regular = passes_on.query(User).filter(User.id == regular_user.id).one()
    role = _grant_role(passes_on, regular, ["domains.manage"])
    domain_quota_service.upsert_role_quota(
        passes_on, role.id, domains_enabled=True, max_domains=1
    )
    passes_on.commit()

    first = client.post(
        "/api/domains",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"domain": "erste-domain.de"},
    )
    assert first.status_code == 201
    assert first.json()["domain"] == "erste-domain.de"
    assert first.json()["verified"] is False
    assert first.json()["verify_token"]
    assert first.json()["expected_txt_host"] == "_msm-verify.erste-domain.de"
    assert first.json()["expected_txt_value"].startswith("msm-verify=")

    second = client.post(
        "/api/domains",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"domain": "zweite-domain.de"},
    )
    assert second.status_code == 403


def test_domain_verify_overlap_and_owner_isolation(
    client: TestClient,
    owner_cookies: dict,
    user_cookies: dict,
    db: Session,
    owner_user: User,
    regular_user: User,
    monkeypatch: pytest.MonkeyPatch,
    passes_on: Session,
) -> None:
    created = client.post(
        "/api/domains",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "Example.COM."},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["domain"] == "example.com"
    domain_id = body["id"]
    token = body["verify_token"]

    # Nutzer mit domains.manage darf weder gleich noch als Sub-/Elterndomain.
    _set_setting(passes_on, "passes_enabled", "false")
    regular = passes_on.query(User).filter(User.id == regular_user.id).one()
    role = _grant_role(passes_on, regular, ["domains.manage"])
    domain_quota_service.upsert_role_quota(
        passes_on, role.id, domains_enabled=True, max_domains=5
    )
    passes_on.commit()
    for candidate in ("example.com", "sub.example.com"):
        res = client.post(
            "/api/domains",
            cookies=user_cookies,
            headers=_csrf(user_cookies),
            json={"domain": candidate},
        )
        assert res.status_code == 409, candidate

    # Der Inhaber kann seine Domain nicht doppelt anlegen.
    duplicate = client.post(
        "/api/domains",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "example.com"},
    )
    assert duplicate.status_code == 409

    # Falscher TXT -> nicht verifiziert, korrekter TXT -> verifiziert.
    monkeypatch.setattr(
        frontend_domain_service, "_default_lookup_txt", lambda name: []
    )
    failed = client.post(
        f"/api/domains/{domain_id}/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert failed.status_code == 200
    assert failed.json()["verified"] is False
    assert failed.json()["txt_ok"] is False

    monkeypatch.setattr(
        frontend_domain_service,
        "_default_lookup_txt",
        lambda name: [f"msm-verify={token}"] if name == "_msm-verify.example.com" else [],
    )
    ok = client.post(
        f"/api/domains/{domain_id}/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert ok.status_code == 200
    assert ok.json()["verified"] is True
    assert ok.json()["txt_ok"] is True

    db.expire_all()
    row = db.get(UserDomain, domain_id)
    assert row is not None and row.verified is True

    # Fremde Domain ist fuer den Nutzer nicht sichtbar/loeschbar.
    foreign = client.delete(
        f"/api/domains/{domain_id}",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert foreign.status_code == 404

    listed = client.get("/api/domains", cookies=owner_cookies)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [domain_id]

    deleted = client.delete(
        f"/api/domains/{domain_id}",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert deleted.status_code == 204


def test_domain_conflicts_with_operator_and_legacy(
    client: TestClient,
    owner_cookies: dict,
    db: Session,
    passes_on: Session,
) -> None:
    _set_setting(passes_on, "monitoring_status_base_domain", "operator-panel.de")
    blocked_operator = client.post(
        "/api/domains",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "operator-panel.de"},
    )
    assert blocked_operator.status_code == 400

    blocked_sub = client.post(
        "/api/domains",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "sub.status.operator-panel.de"},
    )
    assert blocked_sub.status_code == 400

    page = MonitoringStatusPage(
        scope="operator", title="Legacy", custom_domain="legacy-status.de"
    )
    db.add(page)
    db.commit()
    blocked_legacy = client.post(
        "/api/domains",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "legacy-status.de"},
    )
    assert blocked_legacy.status_code == 409


def test_verified_user_domain_blocks_operator_settings(
    client: TestClient,
    owner_cookies: dict,
    db: Session,
    owner_user: User,
    passes_on: Session,
) -> None:
    _create_verified_domain(db, owner_user, "kunden-domain.de")
    with pytest.raises(HTTPException) as exc:
        domain_service.assert_operator_domain_allowed(db, "panel.kunden-domain.de")
    assert exc.value.status_code == 409

    res = client.patch(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"monitoring_status_base_domain": "status.kunden-domain.de"},
    )
    assert res.status_code == 409

    res_panel = client.patch(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"panel_url": "https://panel.kunden-domain.de"},
    )
    assert res_panel.status_code == 409

    with pytest.raises(shop_lifecycle_settings_service.LifecycleSettingsError):
        shop_lifecycle_settings_service.update(
            {"auto_subdomain_zone": "kunden-domain.de"}, db=db
        )


def test_legacy_verified_frontend_domain_blocks_operator_settings(
    client: TestClient,
    owner_cookies: dict,
    db: Session,
    passes_on: Session,
) -> None:
    server = Server(
        name="legacy-web",
        game_type="minecraft",
        install_dir="/tmp/legacy-web",
    )
    db.add(server)
    db.flush()
    db.add(
        FrontendSettings(
            server_id=server.id,
            domain="legacy-kunde.de",
            domain_verified=True,
            domain_verify_token=uuid4().hex,
            webhook_url_token=uuid4().hex,
        )
    )
    db.commit()

    with pytest.raises(HTTPException) as exc:
        domain_service.assert_operator_domain_allowed(db, "status.legacy-kunde.de")
    assert exc.value.status_code == 409

    res = client.patch(
        "/api/settings",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"monitoring_status_base_domain": "legacy-kunde.de"},
    )
    assert res.status_code == 409


# ── Zuordnungen + Verifikation/Funktion ────────────────────────────────────


def test_domain_targets_persist_ensured_status_page(
    client: TestClient,
    owner_cookies: dict,
    db: Session,
    owner_user: User,
) -> None:
    res = client.get("/api/domains/targets", cookies=owner_cookies)
    assert res.status_code == 200
    pages = res.json()["status_pages"]
    customer = next(item for item in pages if item["scope"] == "customer")
    db.expire_all()
    row = db.get(MonitoringStatusPage, customer["id"])
    assert row is not None
    assert row.owner_user_id == owner_user.id


def test_verify_assignment_requires_current_target_permission(
    client: TestClient,
    user_cookies: dict,
    regular_user: User,
    db: Session,
    passes_on: Session,
) -> None:
    _set_setting(db, "passes_enabled", "false")
    domain = _create_verified_domain(db, regular_user, "perm-domain.de")
    page = MonitoringStatusPage(
        scope="customer", owner_user_id=regular_user.id, title="Status"
    )
    db.add(page)
    db.commit()
    db.refresh(page)
    _grant_role(
        db,
        regular_user,
        ["domains.manage", "monitoring.status_page.manage"],
    )
    created = client.post(
        f"/api/domains/{domain.id}/assignments",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "purpose": "monitoring_status",
            "target_type": "status_page",
            "target_id": str(page.id),
            "hostname": "status.perm-domain.de",
        },
    )
    assert created.status_code == 201
    assignment_id = created.json()["id"]

    # Statusseiten-Recht entziehen; die bestehende Zuordnung darf nicht mehr
    # verifiziert/routing-faehig gemacht werden.
    _grant_role(db, regular_user, ["domains.manage"])
    verified = client.post(
        f"/api/domains/{domain.id}/assignments/{assignment_id}/verify",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert verified.status_code == 403


def test_operator_status_domain_belongs_to_site_owner(
    client: TestClient,
    user_cookies: dict,
    regular_user: User,
    owner_user: User,
    db: Session,
    passes_on: Session,
) -> None:
    _grant_role(db, regular_user, ["monitoring.operator.manage"])
    res = client.put(
        "/api/monitoring/operator/status-page/domain",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={"domain": "operator-kunde.de"},
    )
    assert res.status_code == 200
    db.expire_all()
    row = (
        db.query(UserDomain)
        .filter(UserDomain.domain == "operator-kunde.de")
        .one()
    )
    assert row.owner_user_id == owner_user.id


def test_assignment_requires_verified_domain(
    client: TestClient,
    owner_cookies: dict,
    owner_user: User,
    db: Session,
    passes_on: Session,
) -> None:
    created = client.post(
        "/api/domains",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={"domain": "unverifiziert.de"},
    )
    assert created.status_code == 201
    domain_id = created.json()["id"]

    server = Server(
        name="web",
        game_type="minecraft",
        install_dir="/tmp/web",
        public_bind_ip="203.0.113.7",
    )
    db.add(server)
    db.commit()
    db.refresh(server)

    res = client.post(
        f"/api/domains/{domain_id}/assignments",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "purpose": "server_web",
            "target_type": "server",
            "target_id": str(server.id),
            "hostname": "web.unverifiziert.de",
        },
    )
    assert res.status_code == 409


def test_server_web_assignment_verify_applies_and_removes_caddy(
    client: TestClient,
    owner_cookies: dict,
    owner_user: User,
    db: Session,
    passes_on: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    domain = _create_verified_domain(db, owner_user, "server-domain.de")
    server = Server(
        name="web",
        game_type="minecraft",
        install_dir="/tmp/web",
        public_bind_ip="203.0.113.7",
    )
    db.add(server)
    db.commit()
    db.refresh(server)

    applied: list[tuple[int, str]] = []
    removed: list[int] = []
    monkeypatch.setattr(
        caddy_service,
        "apply_vhost",
        lambda server_id, config, **kwargs: (
            applied.append((server_id, config)) or caddy_service.ApplyVhostResult(True)
        ),
    )
    monkeypatch.setattr(
        caddy_service,
        "remove_vhost",
        lambda server_id, **kwargs: removed.append(server_id) or True,
    )
    monkeypatch.setattr(
        frontend_domain_service,
        "_default_lookup_a",
        lambda host: ["203.0.113.10"],
    )

    created = client.post(
        f"/api/domains/{domain.id}/assignments",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "purpose": "server_web",
            "target_type": "server",
            "target_id": str(server.id),
            "hostname": "www.server-domain.de",
        },
    )
    assert created.status_code == 201
    assignment = created.json()
    assert assignment["state"] == "pending_dns"
    assert assignment["label"] == "www"

    # Erneutes Zuordnen desselben Ziels/Zwecks aktualisiert den Eintrag.
    updated = client.post(
        f"/api/domains/{domain.id}/assignments",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "purpose": "server_web",
            "target_type": "server",
            "target_id": str(server.id),
            "label": "play",
        },
    )
    assert updated.status_code == 201
    assert updated.json()["id"] == assignment["id"]
    assert updated.json()["hostname"] == "play.server-domain.de"

    # Panel-IP statt Server-IP genuegt nicht: server_web prueft den Server-A-Record.
    panel_only = client.post(
        f"/api/domains/{domain.id}/assignments/{assignment['id']}/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert panel_only.status_code == 200
    assert panel_only.json()["verified"] is False
    assert panel_only.json()["a_ok"] is False
    assert panel_only.json()["expected_ips"] == ["203.0.113.7"]

    monkeypatch.setattr(
        frontend_domain_service, "_default_lookup_a", lambda host: ["203.0.113.7"]
    )
    verified = client.post(
        f"/api/domains/{domain.id}/assignments/{assignment['id']}/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert verified.status_code == 200
    result = verified.json()
    assert result["verified"] is True
    assert result["state"] == "active"
    assert result["caddy_applied"] is True
    assert applied and applied[0][0] == server.id
    assert "play.server-domain.de" in applied[0][1]

    # A-Record passt nicht -> Fehlerzustand und Caddy-Routing entfernt.
    monkeypatch.setattr(
        frontend_domain_service, "_default_lookup_a", lambda host: ["198.51.100.9"]
    )
    mismatch = client.post(
        f"/api/domains/{domain.id}/assignments/{assignment['id']}/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert mismatch.status_code == 200
    assert mismatch.json()["verified"] is False
    assert mismatch.json()["state"] == "error"
    assert mismatch.json()["a_ok"] is False
    assert server.id in removed

    # Zurueck auf passende IP und aktiven Zustand setzen, dann loeschen.
    monkeypatch.setattr(
        frontend_domain_service, "_default_lookup_a", lambda host: ["203.0.113.7"]
    )
    reactivated = client.post(
        f"/api/domains/{domain.id}/assignments/{assignment['id']}/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert reactivated.json()["state"] == "active"

    deleted = client.delete(
        f"/api/domains/{domain.id}/assignments/{assignment['id']}",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert deleted.status_code == 204
    assert server.id in removed


def test_monitoring_assignment_requires_custom_domain_flag(
    client: TestClient,
    user_cookies: dict,
    regular_user: User,
    db: Session,
    passes_on: Session,
) -> None:
    domain = _create_verified_domain(db, regular_user, "monitor-domain.de")
    page = MonitoringStatusPage(
        scope="customer", owner_user_id=regular_user.id, title="Status"
    )
    db.add(page)
    db.commit()
    db.refresh(page)
    _grant_role(db, regular_user, ["domains.manage", "monitoring.status_page.manage"])
    _set_setting(db, "passes_enabled", "true")

    res = client.post(
        f"/api/domains/{domain.id}/assignments",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
        json={
            "purpose": "monitoring_status",
            "target_type": "status_page",
            "target_id": str(page.id),
            "hostname": "status.monitor-domain.de",
        },
    )
    assert res.status_code == 403


def test_hostname_conflict_and_domain_assignment_constraints(
    client: TestClient,
    owner_cookies: dict,
    owner_user: User,
    db: Session,
    passes_on: Session,
) -> None:
    first = _create_verified_domain(db, owner_user, "eins.de")
    second = _create_verified_domain(db, owner_user, "zwei.de")
    server = Server(
        name="web2",
        game_type="minecraft",
        install_dir="/tmp/web2",
        public_bind_ip="203.0.113.8",
    )
    db.add(server)
    db.commit()
    db.refresh(server)

    created = client.post(
        f"/api/domains/{first.id}/assignments",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "purpose": "server_web",
            "target_type": "server",
            "target_id": str(server.id),
            "hostname": "web.eins.de",
        },
    )
    assert created.status_code == 201

    conflict = client.post(
        f"/api/domains/{first.id}/assignments",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "purpose": "server_connect",
            "target_type": "server",
            "target_id": str(server.id),
            "hostname": "web.eins.de",
        },
    )
    assert conflict.status_code == 409

    other_domain = client.post(
        f"/api/domains/{second.id}/assignments",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "purpose": "server_web",
            "target_type": "server",
            "target_id": str(server.id),
            "hostname": "web.eins.de",
        },
    )
    assert other_domain.status_code == 400

    wrong_domain = client.post(
        f"/api/domains/{second.id}/assignments",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
        json={
            "purpose": "server_web",
            "target_type": "server",
            "target_id": str(server.id),
            "hostname": "web.fremd.de",
        },
    )
    assert wrong_domain.status_code == 400

    bad_state = DomainAssignment(
        domain_id=second.id,
        purpose="server_connect",
        hostname="bad.zwei.de",
        target_type="server",
        target_id="1",
        state="kaputt",
    )
    db.add(bad_state)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    duplicate = UserDomain(
        owner_user_id=owner_user.id,
        domain="eins.de",
        verify_token="token",
    )
    db.add(duplicate)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
