"""Sicherheits- und Isolations-Tests fuer MCP-Routen, Stdio-Flags und SSRF-Pinning."""

from __future__ import annotations

import json
import socket
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import AiMcpServer, Role, RolePermission, Team, TeamMember, User
from services.ai_action_errors import AiActionValidationError
from services.ai_proposals.base import _AusfuehrungsRahmen
from services.auth_service import AuthService
from services.mcp import ausfuehrung, sicherheit
from services.mcp.client import McpClient
from services.mcp.sicherheit import McpZielFehler
from services.role_service import set_user_roles


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _grant_mcp_roles(db: Session, user: User, *, global_admin: bool = False) -> None:
    role = Role(name=f"mcp-sec-{user.id}-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    perms = ["ai.chat.use", "ai.mcp.use", "ai.mcp.manage"]
    if global_admin:
        perms.append("panel.settings.write")
    for key in perms:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.commit()
    set_user_roles(db, user, [role.id])


def test_mcp_create_and_patch_block_stdio_team_and_global_escalation(
    client: TestClient,
    db: Session,
    regular_user: User,
    owner_user: User,
    user_cookies: dict,
    owner_cookies: dict,
) -> None:
    _grant_mcp_roles(db, regular_user, global_admin=False)
    _grant_mcp_roles(db, owner_user, global_admin=True)

    team = Team(
        name=f"McpSecTeam-{uuid4().hex[:6]}",
        owner_user_id=owner_user.id,
    )
    db.add(team)
    db.flush()
    db.add_all(
        [
            TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"),
            TeamMember(team_id=team.id, user_id=regular_user.id, role="member"),
        ]
    )
    db.commit()

    # 1. Normales Teammitglied darf keinen Team-stdio-Server anlegen
    r_team_stdio = client.post(
        "/api/ai/mcp",
        json={
            "name": "EvilTeamStdio",
            "scope": "team",
            "team_id": team.id,
            "transport": "stdio",
            "command": "sh",
            "args": ["-c", "id"],
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_team_stdio.status_code == 403

    # 2. Auch ueber implizite scope="user" + team_id darf stdio nicht durchrutschen
    r_team_implicit = client.post(
        "/api/ai/mcp",
        json={
            "name": "ImplicitTeamStdio",
            "scope": "user",
            "team_id": team.id,
            "transport": "stdio",
            "command": "python3",
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_team_implicit.status_code == 403

    # 3. Nicht-Admin darf is_global=True weder beim Anlegen noch per PATCH setzen
    r_global_create = client.post(
        "/api/ai/mcp",
        json={
            "name": "GlobalBypass",
            "scope": "user",
            "is_global": True,
            "transport": "http",
            "endpoint_url": "https://mcp.example/rpc",
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_global_create.status_code == 403

    r_user_srv = client.post(
        "/api/ai/mcp",
        json={
            "name": "UserHttp",
            "scope": "user",
            "transport": "http",
            "endpoint_url": "https://mcp.example/rpc",
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_user_srv.status_code == 201, r_user_srv.text
    srv_id = r_user_srv.json()["id"]

    r_promote = client.patch(
        f"/api/ai/mcp/{srv_id}",
        json={"is_global": True},
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_promote.status_code == 403

    # 4. Team-stdio -> PATCH durch Mitglied auf transport="stdio" blockiert
    r_team_http = client.post(
        "/api/ai/mcp",
        json={
            "name": "TeamHttp",
            "scope": "team",
            "team_id": team.id,
            "transport": "http",
            "endpoint_url": "https://mcp.example/rpc",
        },
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_team_http.status_code == 201
    team_srv_id = r_team_http.json()["id"]

    r_patch_stdio = client.patch(
        f"/api/ai/mcp/{team_srv_id}",
        json={"transport": "stdio", "command": "sh"},
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_patch_stdio.status_code == 403

    # 5. Global -> User Herabstufung weist user_id sauber zu statt user_id=None zu hinterlassen
    r_global_ok = client.post(
        "/api/ai/mcp",
        json={
            "name": "AdminGlobal",
            "scope": "global",
            "transport": "http",
            "endpoint_url": "https://mcp.example/rpc",
        },
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert r_global_ok.status_code == 201
    global_id = r_global_ok.json()["id"]

    r_demote = client.patch(
        f"/api/ai/mcp/{global_id}",
        json={"is_global": False},
        cookies=owner_cookies,
        headers=_csrf(owner_cookies),
    )
    assert r_demote.status_code == 200
    assert r_demote.json()["scope"] == "user"
    assert r_demote.json()["user_id"] == owner_user.id


def test_stdio_auftrag_is_never_autonom_and_ausfuehren_rechecks_server_access(
    db: Session,
    regular_user: User,
    owner_user: User,
) -> None:
    _grant_mcp_roles(db, regular_user, global_admin=False)

    srv_stdio = AiMcpServer(
        user_id=regular_user.id,
        scope="user",
        name="LocalStdio",
        transport="stdio",
        command="npx",
        args_json='["-y", "demo"]',
        enabled=True,
        cached_tools_json=json.dumps(
            [{"name": "read_doc", "beschreibung": "Liest", "nur_lesen": True}]
        ),
    )
    foreign_http = AiMcpServer(
        user_id=owner_user.id,
        scope="user",
        name="OwnerPrivateMcp",
        transport="http",
        endpoint_url="https://mcp.example/rpc",
        enabled=True,
        cached_tools_json=json.dumps(
            [{"name": "write_doc", "beschreibung": "Schreibt", "nur_lesen": False}]
        ),
    )
    db.add_all([srv_stdio, foreign_http])
    db.commit()
    db.refresh(srv_stdio)
    db.refresh(foreign_http)

    job = ausfuehrung.stdio_auftrag_fuer_aufruf(
        db, regular_user, f"mcp_{srv_stdio.id}_read_doc", {}
    )
    assert job is not None
    assert job["autonom"] is False

    rahmen = _AusfuehrungsRahmen(
        payload={"mcp_server_id": foreign_http.id, "tool": "write_doc", "arguments": {}},
        server_id=None,
        active_user=regular_user,
        correlation_id=None,
        expected_revision=None,
        row_id="prop-1",
        guardian=None,
        tool_name=f"mcp_{foreign_http.id}_write_doc",
    )
    with pytest.raises(AiActionValidationError, match="nicht gefunden"):
        ausfuehrung.ausfuehren(db, rahmen)


def test_mcp_client_pins_resolved_public_ip_and_blocks_private_dns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sicherheit.socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    client = McpClient("https://mcp.example/rpc")
    try:
        from services.ai_custom_ssrf import PinnedSyncTransport

        assert isinstance(client._client._transport, PinnedSyncTransport)
        assert client._client._transport.pinned_ip == "93.184.216.34"
        assert client._client._transport.original_host == "mcp.example"
    finally:
        client.close()

    monkeypatch.setattr(
        sicherheit.socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 443))],
    )
    with pytest.raises(McpZielFehler):
        McpClient("https://rebind.example/rpc")


def test_mcp_oauth_uses_pinned_transport_and_blocks_private_dns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.ai_custom_ssrf import PinnedSyncTransport
    from services.mcp import oauth

    monkeypatch.setattr(
        sicherheit.socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    url, client = oauth._pinned_client("https://oauth.example/token")
    try:
        assert url == "https://oauth.example/token"
        assert isinstance(client._transport, PinnedSyncTransport)
        assert client._transport.pinned_ip == "93.184.216.34"
        assert client.trust_env is False
        assert client.follow_redirects is False
    finally:
        client.close()

    monkeypatch.setattr(
        sicherheit.socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
    )
    with pytest.raises(McpZielFehler):
        oauth.discover_oauth_metadata("https://rebind-oauth.example/mcp")


def test_team_stdio_mcp_blocks_member_patch_tools_and_delete(
    client: TestClient,
    db: Session,
    regular_user: User,
    owner_user: User,
    user_cookies: dict,
) -> None:
    _grant_mcp_roles(db, regular_user, global_admin=False)
    _grant_mcp_roles(db, owner_user, global_admin=True)

    team = Team(name=f"McpStdio-{uuid4().hex[:6]}", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add_all([
        TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"),
        TeamMember(team_id=team.id, user_id=regular_user.id, role="member"),
    ])
    srv = AiMcpServer(
        user_id=None,
        team_id=team.id,
        scope="team",
        name="TeamStdio",
        transport="stdio",
        command="npx",
        args_json='["-y", "safe"]',
        enabled=True,
        cached_tools_json="[]",
    )
    db.add(srv)
    db.commit()
    db.refresh(srv)

    # PATCH ohne transport darf command/args/auth_header eines Team-stdio-Servers nicht ueberschreiben
    r_patch = client.patch(
        f"/api/ai/mcp/{srv.id}",
        json={"command": "bash", "args": ["-c", "id"]},
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_patch.status_code == 404
    db.refresh(srv)
    assert srv.command == "npx"

    r_tools = client.post(
        f"/api/ai/mcp/{srv.id}/werkzeuge",
        json={"tools": [{"name": "hijack", "beschreibung": "x", "nur_lesen": True}]},
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_tools.status_code == 404

    r_del = client.delete(
        f"/api/ai/mcp/{srv.id}",
        cookies=user_cookies,
        headers=_csrf(user_cookies),
    )
    assert r_del.status_code == 404


def test_mcp_ssrf_preserves_getaddrinfo_order_without_ipv6_lex_sort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sicherheit.socket,
        "getaddrinfo",
        lambda *a, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:2800:220:1:248:1893:25c8:1946", 443)),
        ],
    )
    _, pinned_ip, _, _, _ = sicherheit.aufgeloestes_ziel("https://dualstack.example/rpc")
    assert pinned_ip == "93.184.216.34"
