"""Tests fuer Team-Preview-Zugriffssteuerung, dynamische Ports und Firewall."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import (
    FrontendDeployment,
    Server,
    ServerPort,
    Team,
    TeamMember,
    TeamMemberRole,
    TeamRole,
    TeamRolePermission,
    TeamRoleServerGrant,
    TeamServerGrant,
    User,
)
from services import frontend_deploy_service


def _create_frontend_with_preview(db: Session, owner: User, tmp_path: Path) -> tuple[Server, FrontendDeployment]:
    srv = Server(
        name="TeamPreviewApp",
        game_type="web_frontend_github",
        install_dir=str(tmp_path / "srv-pv"),
        status="running",
        desired_power_state="running",
        game_port=28080,
    )
    db.add(srv)
    db.commit()
    db.refresh(srv)
    frontend_deploy_service.get_or_create_settings(db, srv)
    dep = FrontendDeployment(
        server_id=srv.id,
        kind="preview",
        branch="feature/login",
        branch_slug="feature-login",
        status="ready",
        is_live=True,
        port=28101,
        url="http://127.0.0.1:28101",
    )
    db.add(dep)
    db.commit()
    db.refresh(dep)
    return srv, dep


def test_preview_authorize_team_role_plus_server_share_without_server_view(
    client: TestClient,
    db: Session,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
    tmp_path: Path,
) -> None:
    srv, dep = _create_frontend_with_preview(db, owner_user, tmp_path)

    # 1. Nicht angemeldet -> 401 oder 302 Redirect auf Panel-SSO (je nach panel_url)
    r_anon = client.get(
        "/api/frontend-previews/authorize",
        headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
        follow_redirects=False,
    )
    assert r_anon.status_code in (302, 401)

    # 2. Angemeldet, aber nicht im Team / keine Freigabe -> 403
    r_denied = client.get(
        "/api/frontend-previews/authorize",
        cookies=user_cookies,
        headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
    )
    assert r_denied.status_code == 403

    # 3. Team + Rolle + Server-Freigabe NUR fuer server.frontend.preview (ohne server.view)
    team = Team(name="Frontend QA", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    trole = TeamRole(team_id=team.id, name="Tester")
    db.add(trole)
    db.flush()
    db.add(TeamRolePermission(role_id=trole.id, permission_key="server.frontend.preview"))
    db.add(TeamRoleServerGrant(role_id=trole.id, server_id=srv.id, permission_key="server.frontend.preview"))
    db.add(TeamServerGrant(team_id=team.id, server_id=srv.id, permission_key="server.frontend.preview", granted_by=owner_user.id))
    member = TeamMember(team_id=team.id, user_id=regular_user.id, role="member", team_role_id=trole.id)
    db.add(member)
    db.flush()
    db.add(TeamMemberRole(team_member_id=member.id, team_role_id=trole.id))
    db.commit()

    r_ok = client.get(
        "/api/frontend-previews/authorize",
        cookies=user_cookies,
        headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
    )
    assert r_ok.status_code == 200
    assert r_ok.headers.get("X-MSM-Preview-User") == regular_user.username

    # 4. Eigentuemer darf immer
    r_owner = client.get(
        "/api/frontend-previews/authorize",
        cookies=owner_cookies,
        headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
    )
    assert r_owner.status_code == 200

    # 5. Offline-Schalten blockiert auch Vorschau mit 503 und schliesst Ports
    with patch("services.frontend_deploy_service.close_ports") as mock_close:
        frontend_deploy_service.set_online(db, srv, False)
        db.commit()
        assert mock_close.call_count == 1
    r_offline = client.get(
        "/api/frontend-previews/authorize",
        cookies=owner_cookies,
        headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
    )
    assert r_offline.status_code == 503


def test_preview_port_allocation_limit_evicts_oldest_and_closes_firewall(
    db: Session, tmp_path: Path
) -> None:
    srv = Server(
        name="QuotaPreviewApp",
        game_type="web_frontend_github",
        install_dir=str(tmp_path / "srv-lim"),
        status="running",
        desired_power_state="running",
        game_port=28080,
    )
    db.add(srv)
    db.commit()
    db.refresh(srv)

    # 5 aktive Previews anlegen (Blueprint-Default maxPreviews=5)
    allocated_ports = iter([( "preview", 28201, "tcp"), ("preview", 28202, "tcp"), ("preview", 28203, "tcp"), ("preview", 28204, "tcp"), ("preview", 28205, "tcp"), ("preview", 28206, "tcp")])
    with patch(
        "services.port_allocation_service.allocate_ports",
        side_effect=lambda *_a, **_kw: [next(allocated_ports)],
    ), patch("services.frontend_deploy_service.close_ports") as mock_close:
        deps = []
        for idx in range(5):
            d = frontend_deploy_service.enqueue(db, srv, branch=f"feat/b{idx}", source="push")
            d.status = "ready"
            d.is_live = True
            db.commit()
            deps.append(d)

        # 6. Preview verdraengt die aelteste (feat/b0) und schliesst deren Port
        d6 = frontend_deploy_service.enqueue(db, srv, branch="feat/b5", source="push")
        db.commit()
        assert d6.port == 28206
        db.refresh(deps[0])
        assert deps[0].is_live is False
        assert mock_close.call_count >= 1
        assert (
            db.query(ServerPort)
            .filter(ServerPort.server_id == srv.id, ServerPort.port == 28201)
            .count()
            == 0
        )


def test_preview_auth_rejects_logged_out_and_revoked_session_family(
    client: TestClient,
    db: Session,
    owner_user: User,
    tmp_path: Path,
) -> None:
    import time
    from models import RefreshToken

    _srv, dep = _create_frontend_with_preview(db, owner_user, tmp_path)

    login_resp = client.post(
        "/api/auth/login",
        json={"username": owner_user.username, "password": "OwnerPass123!", "otp_code": None},
    )
    assert login_resp.status_code == 200
    cookies = dict(login_resp.cookies)

    # Guetlige Sitzung darf auf /authorize und /sso
    assert (
        client.get(
            "/api/frontend-previews/authorize",
            cookies=cookies,
            headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
            follow_redirects=False,
        ).status_code
        == 200
    )

    # Nach Logout (JwtBlacklist) muessen alte Cookies sofort abgewiesen werden
    logout_resp = client.post(
        "/api/auth/logout",
        cookies=cookies,
        headers={"X-CSRF-Token": cookies["__Secure-csrf_token"]},
    )
    assert logout_resp.status_code == 200

    assert (
        client.get(
            "/api/frontend-previews/authorize",
            cookies=cookies,
            headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
            follow_redirects=False,
        ).status_code
        != 200
    )
    sso_after_logout = client.get(
        f"/api/frontend-previews/sso?server_id={_srv.id}&target=http://127.0.0.1:{dep.port}/",
        cookies=cookies,
        follow_redirects=False,
    )
    assert sso_after_logout.status_code == 302
    assert sso_after_logout.headers["location"].startswith("/login?redirect=")

    # Zweiter Login: Familie in DB sperren (ohne Blacklist-Eintrag fuer Access-JTI)
    login2 = client.post(
        "/api/auth/login",
        json={"username": owner_user.username, "password": "OwnerPass123!", "otp_code": None},
    )
    assert login2.status_code == 200
    cookies2 = dict(login2.cookies)

    from datetime import datetime, timezone
    db.query(RefreshToken).filter(RefreshToken.user_id == owner_user.id).update(
        {"revoked_at": datetime.now(timezone.utc)},
        synchronize_session=False,
    )
    db.commit()

    assert (
        client.get(
            "/api/frontend-previews/authorize",
            cookies=cookies2,
            headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
            follow_redirects=False,
        ).status_code
        != 200
    )


def test_preview_auth_rejects_refresh_token_and_missing_jti_and_accepts_dev_cookie(
    client: TestClient,
    db: Session,
    owner_user: User,
    tmp_path: Path,
    monkeypatch,
) -> None:
    import jwt as pyjwt
    from datetime import datetime, timedelta, timezone
    from config import settings
    from services.auth_service import AuthService

    _srv, dep = _create_frontend_with_preview(db, owner_user, tmp_path)

    # 1. Refresh-Token-Typ im Access-Cookie darf nicht autorisieren
    refresh_like = pyjwt.encode(
        {
            "user_id": owner_user.id,
            "type": "refresh",
            "jti": "fake-jti-1",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
        },
        settings.secret_key,
        algorithm=settings.algorithm,
    )
    assert (
        client.get(
            "/api/frontend-previews/authorize",
            cookies={"__Secure-access_token": refresh_like},
            headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
            follow_redirects=False,
        ).status_code
        != 200
    )

    # 2. Access-Token ohne jti wird abgewiesen
    no_jti = AuthService.create_access_token({"user_id": owner_user.id, "sub": owner_user.username})
    assert (
        client.get(
            "/api/frontend-previews/authorize",
            cookies={"__Secure-access_token": no_jti},
            headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
            follow_redirects=False,
        ).status_code
        != 200
    )

    # 3. Gueltiges Dev-Cookie (HTTP-Loopback) wird ueber lies_zugangstoken erkannt
    monkeypatch.setattr(settings, "dev_http_cookies", True)
    valid_token = AuthService.create_access_token(
        {"user_id": owner_user.id, "sub": owner_user.username, "jti": "dev-jti-ok"}
    )
    r_dev = client.get(
        "/api/frontend-previews/authorize",
        cookies={"msm_dev_access_token": valid_token},
        headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
        follow_redirects=False,
    )
    assert r_dev.status_code == 200
    assert r_dev.headers.get("X-MSM-Preview-User") == owner_user.username


def test_preview_authorize_rejects_inactive_user_even_with_valid_preview_cookie(
    client: TestClient,
    db: Session,
    owner_user: User,
    regular_user: User,
    tmp_path: Path,
) -> None:
    import time
    from routers.frontend_previews_auth import PREVIEW_COOKIE_NAME, _sign_preview_token

    srv, dep = _create_frontend_with_preview(db, owner_user, tmp_path)
    pv_cookie = _sign_preview_token(regular_user.id, srv.id, int(time.time()) + 600)
    regular_user.is_active = False
    db.commit()

    r_res = client.get(
        "/api/frontend-previews/authorize",
        cookies={PREVIEW_COOKIE_NAME: pv_cookie},
        headers={"X-Forwarded-Host": f"127.0.0.1:{dep.port}"},
        follow_redirects=False,
    )
    assert r_res.status_code != 200


def test_preview_sso_redirects_to_redirect_param_and_blocks_foreign_target(
    client: TestClient,
    db: Session,
    owner_user: User,
    owner_cookies: dict,
    tmp_path: Path,
) -> None:
    srv, dep = _create_frontend_with_preview(db, owner_user, tmp_path)

    r_unauth = client.get(
        f"/api/frontend-previews/sso?server_id={srv.id}&target=http://127.0.0.1:{dep.port}/app",
        follow_redirects=False,
    )
    assert r_unauth.status_code == 302
    loc = r_unauth.headers["location"]
    assert loc.startswith("/login?redirect=%2Fapi%2Ffrontend-previews%2Fsso%3F")

    r_foreign = client.get(
        f"/api/frontend-previews/sso?server_id={srv.id}&target=https://evil.example/phish",
        cookies=owner_cookies,
        follow_redirects=False,
    )
    assert r_foreign.status_code == 403
