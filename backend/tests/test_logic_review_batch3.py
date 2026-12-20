"""Reproduktions- und Regressionstests fuer Logik-Review Block 3 (#4, #8, #10)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    DomainAssignment,
    FrontendSettings,
    MonitoringStatusPage,
    Server,
    User,
    UserDomain,
)
from services import domain_quota_service, domain_service, role_service
from services.panel_settings_service import PanelSettingsService


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _set_setting(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


@pytest.fixture(autouse=True)
def _reset_settings(db: Session):
    yield
    _set_setting(db, "passes_enabled", "true")
    _set_setting(db, "monitoring_status_base_domain", "")


def _make_server_with_frontend(db: Session) -> tuple[Server, FrontendSettings]:
    suffix = uuid4().hex[:8]
    server = Server(
        name=f"dom-srv-{suffix}",
        game_type="minecraft",
        install_dir=f"/tmp/dom-srv-{suffix}",
    )
    db.add(server)
    db.flush()
    fs = FrontendSettings(
        server_id=server.id,
        webhook_url_token=uuid4().hex,
    )
    db.add(fs)
    db.commit()
    db.refresh(server)
    db.refresh(fs)
    return server, fs


# ── Fund 4: Eigene Domain-Projektion blockiert Verifizieren/Update ─────────


def test_projected_subdomain_in_frontend_settings_does_not_block_verify_or_update(
    db: Session, owner_user: User
) -> None:
    server, fs = _make_server_with_frontend(db)
    base = f"proj-{uuid4().hex[:6]}.example.de"
    domain = UserDomain(
        owner_user_id=owner_user.id,
        domain=base,
        verify_token=uuid4().hex,
        verified=True,
    )
    db.add(domain)
    db.commit()
    db.refresh(domain)

    assignment = domain_service.create_or_update_assignment(
        db,
        owner_user,
        domain,
        purpose="server_web",
        target_type="server",
        target_id=str(server.id),
        label="www",
    )
    db.commit()
    db.refresh(fs)
    assert fs.domain == f"www.{base}"

    # 1. Re-Verifizieren der Basisdomain darf nicht an der eigenen Projektion scheitern.
    res = domain_service.verify_user_domain(
        db,
        domain,
        lookup_txt=lambda _host: [f"msm-verify={domain.verify_token}"],
    )
    assert res["verified"] is True

    # 2. Aktualisieren derselben Zuordnung darf nicht mit 409 scheitern.
    updated = domain_service.create_or_update_assignment(
        db,
        owner_user,
        domain,
        purpose="server_web",
        target_type="server",
        target_id=str(server.id),
        label="www",
        provider_zone_id="zone-1",
    )
    assert updated.id == assignment.id
    assert updated.hostname == f"www.{base}"


def test_projected_subdomain_in_status_page_does_not_block_verify_or_update(
    db: Session, owner_user: User
) -> None:
    suffix = uuid4().hex[:6]
    page = MonitoringStatusPage(
        scope="customer",
        owner_user_id=owner_user.id,
        title="Status",
    )
    db.add(page)
    db.commit()
    db.refresh(page)

    base = f"projstat-{suffix}.example.de"
    domain = UserDomain(
        owner_user_id=owner_user.id,
        domain=base,
        verify_token=uuid4().hex,
        verified=True,
    )
    db.add(domain)
    db.commit()
    db.refresh(domain)

    assignment = domain_service.create_or_update_assignment(
        db,
        owner_user,
        domain,
        purpose="monitoring_status",
        target_type="status_page",
        target_id=str(page.id),
        label="status",
    )
    db.commit()
    db.refresh(page)
    assert page.custom_domain == f"status.{base}"

    res = domain_service.verify_user_domain(
        db,
        domain,
        lookup_txt=lambda _host: [f"msm-verify={domain.verify_token}"],
    )
    assert res["verified"] is True

    updated = domain_service.create_or_update_assignment(
        db,
        owner_user,
        domain,
        purpose="monitoring_status",
        target_type="status_page",
        target_id=str(page.id),
        label="status",
    )
    assert updated.id == assignment.id


def test_unmigrated_legacy_subdomain_still_blocks_overlap(
    db: Session, owner_user: User
) -> None:
    _server, fs = _make_server_with_frontend(db)
    suffix = uuid4().hex[:6]
    base = f"legacy-{suffix}.example.de"
    fs.domain = f"alt.{base}"
    db.commit()

    with pytest.raises(HTTPException) as exc:
        domain_service.assert_user_domain_allowed(db, base)
    assert exc.value.status_code == 409


# ── Fund 8: Domain-Verifizierung committet Abbau bei Fehler ────────────────


def test_verify_domain_conflict_commits_unverified_state_after_routing_teardown(
    client: TestClient,
    owner_cookies: dict,
    owner_user: User,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suffix = uuid4().hex[:6]
    base = f"teardown-{suffix}.example.de"
    domain = UserDomain(
        owner_user_id=owner_user.id,
        domain=base,
        verify_token=uuid4().hex,
        verified=True,
    )
    db.add(domain)
    db.flush()
    assignment = DomainAssignment(
        domain_id=domain.id,
        purpose="server_web",
        hostname=f"app.{base}",
        label="app",
        target_type="server",
        target_id="1",
        state="active",
        provider_record_ids={"cloudflare": "rec-1"},
    )
    db.add(assignment)
    db.commit()
    domain_id = domain.id
    assignment_id = assignment.id

    # Kollision mit Betreiber-Domain erzwingen -> assert_user_domain_allowed wirft 400
    _set_setting(db, "monitoring_status_base_domain", base)

    removed: list[int] = []

    def _fake_remove(_db: Session, asgn: DomainAssignment) -> None:
        removed.append(asgn.id)
        asgn.provider_record_ids = None

    monkeypatch.setattr(domain_service, "_remove_assignment_routing", _fake_remove)

    res = client.post(
        f"/api/domains/{domain_id}/verify",
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert res.status_code == 400
    assert removed == [assignment_id]

    db.expire_all()
    fresh_domain = db.get(UserDomain, domain_id)
    fresh_assignment = db.get(DomainAssignment, assignment_id)
    assert fresh_domain is not None
    assert fresh_assignment is not None
    assert fresh_domain.verified is False
    assert fresh_assignment.state == "error"
    assert fresh_assignment.provider_record_ids is None


# ── Fund 10: Deaktivierte Rollen-Domain-Quoten ignorieren ──────────────────


def test_disabled_role_domain_quota_with_none_max_does_not_grant_unlimited(
    db: Session, regular_user: User
) -> None:
    role_active = role_service.create_role(
        db, f"dom-on-{uuid4().hex[:6]}", None, ["domains.manage"], commit=True
    )
    role_disabled = role_service.create_role(
        db, f"dom-off-{uuid4().hex[:6]}", None, ["domains.manage"], commit=True
    )
    domain_quota_service.upsert_role_quota(
        db, role_active.id, domains_enabled=True, max_domains=2
    )
    domain_quota_service.upsert_role_quota(
        db, role_disabled.id, domains_enabled=False, max_domains=None
    )
    role_service.set_user_roles(db, regular_user, [role_active.id, role_disabled.id])
    db.commit()

    quota = domain_quota_service.resolve_role_for_user(db, regular_user)
    assert quota.domains_enabled is True
    assert quota.max_domains == 2


def test_all_disabled_role_domain_quotas_return_zero_max(
    db: Session, regular_user: User
) -> None:
    role_disabled = role_service.create_role(
        db, f"dom-only-off-{uuid4().hex[:6]}", None, ["domains.manage"], commit=True
    )
    domain_quota_service.upsert_role_quota(
        db, role_disabled.id, domains_enabled=False, max_domains=None
    )
    role_service.set_user_roles(db, regular_user, [role_disabled.id])
    db.commit()

    quota = domain_quota_service.resolve_role_for_user(db, regular_user)
    assert quota.domains_enabled is False
    assert quota.max_domains == 0
