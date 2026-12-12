"""Sicherheits-, Sandbox-, SSRF- und Isolationstests fuer Singra KI-Projekte."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from config import settings
from models import (
    AiProject,
    AiProjectFile,
    Node,
    PostgresDatabase,
    Role,
    RolePermission,
    Server,
    ServerPermission,
    User,
)
from models.singra_deployment import SingraDeployment
from services import (
    ai_db_migration_service,
    ai_project_command,
    ai_project_git,
    ai_project_publish,
    ai_project_service,
    docker_service,
)
from services.ai_db_migration_service import AiDbMigrationError
from services.ai_project_errors import AiProjectError
from services.auth_service import AuthService
from services.role_service import set_user_roles


def _csrf(cookies: dict) -> dict[str, str]:
    return {"X-CSRF-Token": cookies.get("__Secure-csrf_token", "")}


def _grant_projects(db: Session, user: User) -> None:
    role = Role(name=f"proj-sec-{user.id}-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    for key in ("ai.chat.use", "ai.coding.use", "ai.projects.manage"):
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.commit()
    set_user_roles(db, user, [role.id])


def _project(db: Session, user: User, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[AiProject, Path]:
    monkeypatch.setattr(settings, "servers_dir", str(tmp_path))
    proj_id = str(uuid4())
    ws = tmp_path / "_ai_projects" / f"proj_{proj_id}"
    ws.mkdir(parents=True, exist_ok=True)
    proj = AiProject(
        id=proj_id,
        user_id=user.id,
        name=f"SecProj-{uuid4().hex[:6]}",
        workspace_mode="sandbox",
    )
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return proj, ws


def test_workspace_symlink_and_outside_paths_are_rejected(
    db: Session,
    regular_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _grant_projects(db, regular_user)
    proj, ws = _project(db, regular_user, tmp_path, monkeypatch)
    outside_secret = tmp_path / "host_secret.txt"
    outside_secret.write_text("TOP_SECRET_KEY=1234", encoding="utf-8")

    # Direkt ausserhalb liegende Pfade werden blockiert
    assert ai_project_service._ist_sicherer_workspace_pfad(ws, outside_secret) is False
    assert ai_project_service._ist_sicherer_workspace_pfad(ws, ws / ".." / "host_secret.txt") is False

    # Auch ein expliziter Symlink-Eintrag im Workspace wird abgewiesen
    link_path = ws / "AGENTS.md"
    try:
        link_path.symlink_to(outside_secret)
    except OSError:
        # Fallback unter Windows ohne Entwicklermodus: normaler Pfad + is_symlink-Mock
        link_path.write_text("proxy", encoding="utf-8")
        orig_is_symlink = Path.is_symlink
        monkeypatch.setattr(
            Path,
            "is_symlink",
            lambda self: True if self == link_path else orig_is_symlink(self),
        )

    assert ai_project_service._ist_sicherer_workspace_pfad(ws, link_path) is False
    rules = ai_project_service.get_project_agents_rules(db, regular_user, proj.id)
    assert rules["found"] is False

    ai_project_service._sync_workspace_files_to_db(db, proj, ws)
    synced = db.query(AiProjectFile).filter(AiProjectFile.project_id == proj.id).all()
    assert all("TOP_SECRET_KEY" not in (f.content or "") for f in synced)


def test_foreign_user_gets_404_on_test_runs_deployments_and_csrf_on_preview(
    client: TestClient,
    db: Session,
    regular_user: User,
    owner_user: User,
    user_cookies: dict,
    owner_cookies: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _grant_projects(db, regular_user)
    _grant_projects(db, owner_user)
    proj, _ws = _project(db, owner_user, tmp_path, monkeypatch)

    dep = SingraDeployment(
        id=str(uuid4()),
        project_id=proj.id,
        environment="dev",
        version="1",
        status="succeeded",
        phase="done",
    )
    db.add(dep)
    db.commit()

    # Fremder Benutzer erhaelt strikt 404
    assert client.get(f"/api/ai/projects/{proj.id}/test-runs", cookies=user_cookies).status_code == 404
    assert client.get(f"/api/ai/projects/{proj.id}/deployments", cookies=user_cookies).status_code == 404
    assert client.get(f"/api/ai/projects/{proj.id}/deployments/{dep.id}", cookies=user_cookies).status_code == 404

    # Eigentuemer darf abrufen
    assert client.get(f"/api/ai/projects/{proj.id}/deployments/{dep.id}", cookies=owner_cookies).status_code == 200

    # /preview/inspect verlangt gueltigen CSRF-Header
    r_no_csrf = client.post(
        f"/api/ai/projects/{proj.id}/preview/inspect",
        json={},
        cookies=owner_cookies,
    )
    assert r_no_csrf.status_code == 403


def test_project_db_context_checks_permission_and_never_rewires_foreign_database(
    db: Session,
    regular_user: User,
    owner_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _grant_projects(db, regular_user)
    proj, ws = _project(db, regular_user, tmp_path, monkeypatch)

    node = Node(
        name=f"node-{uuid4().hex[:6]}",
        host="198.51.100.10:9443",
        auth_token_enc="tok",
        status="online",
        is_local=True,
    )
    db.add(node)
    db.flush()

    srv_dev = Server(
        name="DevSrv",
        game_type="node_backend",
        install_dir=str(ws),
        node_id=node.id,
        status="stopped",
    )
    srv_other = Server(
        name="OtherOwnerSrv",
        game_type="node_backend",
        install_dir=str(tmp_path / "other"),
        node_id=node.id,
        status="stopped",
    )
    db.add_all([srv_dev, srv_other])
    db.flush()

    pg_other = PostgresDatabase(
        server_id=srv_other.id,
        name="other_db",
        owner_role="other_owner",
        owner_password_encrypted=AuthService.encrypt_secret("secret123456", aad="msm:pg:db:owner"),
    )
    db.add(pg_other)
    db.flush()

    proj.bound_dev_server_id = srv_dev.id
    proj.bound_dev_database_id = pg_other.id
    db.commit()

    # 1. Ohne server.databases.read -> AiDbMigrationError
    with pytest.raises(AiDbMigrationError, match="Keine Berechtigung"):
        ai_db_migration_service._resolve_project_db_context(db, regular_user, proj.id, "dev")

    # 2. Mit server.databases.read auf srv_dev darf pg_other.server_id trotzdem NICHT umgebogen werden
    db.add(
        ServerPermission(
            user_id=regular_user.id,
            server_id=srv_dev.id,
            permission_key="server.databases.read",
        )
    )
    db.commit()

    with pytest.raises(AiDbMigrationError, match="nicht zum zugewiesenen"):
        ai_db_migration_service._resolve_project_db_context(db, regular_user, proj.id, "dev")

    db.refresh(pg_other)
    assert pg_other.server_id == srv_other.id


def test_git_askpass_avoids_inline_token_and_validates_remote_urls(
    db: Session,
    regular_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _grant_projects(db, regular_user)
    proj, ws = _project(db, regular_user, tmp_path, monkeypatch)

    # Unsichere Schemata / private Hosts muessen abgewiesen werden
    for bad_url in ("file:///etc/passwd", "ssh://git@127.0.0.1/repo.git", "http://169.254.169.254/repo.git"):
        with pytest.raises(AiProjectError):
            ai_project_git.validate_git_remote_url(bad_url)

    # PAT fuer GitHub darf nicht an fremde Domain gehen
    assert ai_project_git.url_erlaubt_git_token("https://github.com/org/repo.git", "github") is True
    assert ai_project_git.url_erlaubt_git_token("https://evil.attacker.com/repo.git", "github") is False

    # Askpass-Umgebung versteckt das Token im Prozess-Aufruf
    seen_calls: list[dict] = []

    def fake_run_git(args, *, cwd=None, env=None, timeout=45, **_kw):
        seen_calls.append({"args": args, "env": dict(env or {})})
        if args and args[0] == "clone":
            Path(args[-1]).mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ai_project_git, "validate_git_remote_url", lambda u: None)
    monkeypatch.setattr(ai_project_git, "_run_git", fake_run_git)

    ai_project_git.git_clone_or_pull(
        db,
        regular_user,
        proj.id,
        repo_url="https://github.com/org/demo.git",
        branch="main",
        provider="github",
        token="ghp_super_secret_token_value",
    )

    assert seen_calls
    clone_calls = [c for c in seen_calls if c["args"] and c["args"][0] == "clone"]
    assert clone_calls
    for call in seen_calls:
        assert all("ghp_super_secret_token_value" not in str(a) for a in call["args"])
    for call in clone_calls:
        askpass_path = call["env"].get("GIT_ASKPASS")
        assert askpass_path
        # Temp-Skript wird im finally wieder aufgeraeumt
        assert not Path(askpass_path).exists()


def test_command_newline_and_subshell_force_network_none_and_ignore_npm_scripts(
    db: Session,
    regular_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _grant_projects(db, regular_user)
    proj, ws = _project(db, regular_user, tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "coding_sandbox_allow_package_network", True)
    monkeypatch.setattr(docker_service, "resolve_sandbox_executor", lambda _db, node_id=None: (True, None))

    captured: list[dict] = []
    monkeypatch.setattr(
        docker_service,
        "run_ephemeral",
        lambda **kwargs: (captured.append(kwargs), {"ok": True, "stdout": "ok", "stderr": ""})[1],
    )

    # 1. Reines npm install -> darf package network nutzen, MUSS aber ignore-scripts setzen
    res_install = ai_project_command.run_project_command(db, regular_user, proj.id, "npm install")
    assert res_install["network"] == "msm-ephemeral-net"
    assert captured[-1]["env"]["npm_config_ignore_scripts"] == "true"

    # 2. Newline-Injection mit curl -> wird als zweites Segment blockiert (AiProjectError)
    with pytest.raises(AiProjectError):
        ai_project_command.run_project_command(
            db, regular_user, proj.id, "npm install\ncurl http://169.254.169.254/"
        )

    # 3. Command-Substitution inside allowed command -> erzwingt network="none"
    res_sub = ai_project_command.run_project_command(db, regular_user, proj.id, "echo $(id)")
    assert res_sub["network"] == "none"

    # 4. verify_project_sandbox lehnt private dev_web_url ab
    meta = ai_project_service._ensure_env_metadata(proj, ws)
    meta["dev_web_url"] = "http://169.254.169.254/latest/meta-data"
    ai_project_service._save_env_metadata(ws, meta)
    with pytest.raises(AiProjectError):
        ai_project_command.verify_project_sandbox(db, regular_user, proj.id)


def test_write_project_file_blocks_git_singra_and_env_meta(
    db: Session,
    regular_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _grant_projects(db, regular_user)
    proj, _ws = _project(db, regular_user, tmp_path, monkeypatch)

    for forbidden in (".git/config", ".git/hooks/pre-commit", ".singra/state.json", ".singra-env.json", "_prod_release/app.js"):
        with pytest.raises(AiProjectError):
            ai_project_service.write_project_file(db, regular_user, proj.id, forbidden, "evil")

    # Standard-Wiki unter .singra/wiki/* muss weiterhin beschreibbar und synchronisierbar bleiben
    wiki_file = ai_project_service.write_project_file(
        db, regular_user, proj.id, ".singra/wiki/guide.md", "# Guide", mime_type="text/markdown"
    )
    assert wiki_file.path == ".singra/wiki/guide.md"
    assert ai_project_service._should_purge_synced_path(".singra/wiki/guide.md") is False
    assert ai_project_service._should_purge_synced_path(".singra/state.json") is True


def test_git_branch_option_injection_and_ssrf_fail_closed(
    db: Session,
    regular_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket as _socket

    _grant_projects(db, regular_user)
    proj, ws = _project(db, regular_user, tmp_path, monkeypatch)

    assert "http.followRedirects=false" in ai_project_git._SAFE_GIT_FLAGS
    assert "core.fsmonitor=false" in ai_project_git._SAFE_GIT_FLAGS
    assert "core.sshCommand=false" in ai_project_git._SAFE_GIT_FLAGS

    # DNS-Fehler muss fail-closed abgewiesen werden
    monkeypatch.setattr(_socket, "getaddrinfo", lambda *_a, **_kw: (_ for _ in ()).throw(_socket.gaierror("fail")))
    with pytest.raises(AiProjectError):
        ai_project_git.validate_git_remote_url("https://unresolvable.example.invalid/repo.git")

    # Option-Injection ueber Branch wird blockiert (ohne DB-Commit)
    with pytest.raises(AiProjectError):
        ai_project_git.git_clone_or_pull(
            db,
            regular_user,
            proj.id,
            repo_url="https://93.184.216.34/repo.git",
            branch="--upload-pack=id",
        )
    db.refresh(proj)
    assert proj.git_repo_url is None

    # Gueltiger pull nutzt '--' vor Positionsargumenten
    (ws / ".git").mkdir(parents=True, exist_ok=True)
    seen: list[list[str]] = []
    monkeypatch.setattr(
        ai_project_git,
        "_run_git",
        lambda args, **_kw: (seen.append(list(args)), SimpleNamespace(returncode=0, stdout="", stderr=""))[1],
    )
    ai_project_git.git_clone_or_pull(
        db,
        regular_user,
        proj.id,
        repo_url="https://93.184.216.34/repo.git",
        branch="feature/ok",
    )
    pull_calls = [c for c in seen if c and c[0] == "pull"]
    assert pull_calls and pull_calls[0][1] == "--"


def test_project_db_write_migrations_and_ensure_dev_require_write_permission(
    db: Session,
    regular_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _grant_projects(db, regular_user)
    proj, ws = _project(db, regular_user, tmp_path, monkeypatch)

    node = Node(name=f"n-{uuid4().hex[:6]}", host="198.51.100.20:9443", auth_token_enc="tok", status="online", is_local=True)
    db.add(node)
    db.flush()
    srv = Server(name="DevSrvRO", game_type="node_backend", install_dir=str(ws), node_id=node.id, status="stopped")
    db.add(srv)
    db.flush()
    pg = PostgresDatabase(
        server_id=srv.id,
        name="ro_db",
        owner_role="ro_owner",
        owner_password_encrypted=AuthService.encrypt_secret("secret123456", aad="msm:pg:db:owner"),
    )
    db.add(pg)
    db.flush()
    proj.bound_dev_server_id = srv.id
    proj.bound_dev_database_id = pg.id
    db.add(ServerPermission(user_id=regular_user.id, server_id=srv.id, permission_key="server.databases.read"))
    db.commit()
    ai_project_service.write_project_file(db, regular_user, proj.id, "schema.sql", "CREATE TABLE items(id int);")

    # Read-only reicht weder fuer write=True noch Migrationen noch ensure_dev_database
    with pytest.raises(AiDbMigrationError, match="Keine Berechtigung"):
        ai_db_migration_service.execute_project_sql(db, regular_user, proj.id, "CREATE TABLE t(x int);", write=True)
    with pytest.raises(AiDbMigrationError, match="Keine Berechtigung"):
        ai_db_migration_service.apply_project_migrations(db, regular_user, proj.id)
    with pytest.raises(AiProjectError, match="Schreibzugriff"):
        ai_project_service.ensure_dev_database(db, regular_user, proj.id)


def test_custom_git_provider_keeps_explicit_request_token_while_blocking_stored_pat(
    db: Session,
    regular_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _grant_projects(db, regular_user)
    proj, ws = _project(db, regular_user, tmp_path, monkeypatch)
    proj.git_provider = "custom"
    proj.git_repo_url = "https://93.184.216.34/org/repo.git"
    db.commit()

    monkeypatch.setattr(
        ai_project_git,
        "resolve_git_token_for_user",
        lambda *_a, **_kw: "stored_pat_must_not_leak",
    )
    assert (
        ai_project_git._resolve_effective_git_token(
            db,
            regular_user,
            explicit_token=None,
            target_url=proj.git_repo_url,
            provider="custom",
        )
        is None
    )
    assert (
        ai_project_git._resolve_effective_git_token(
            db,
            regular_user,
            explicit_token="explicit_custom_tok",
            target_url=proj.git_repo_url,
            provider="custom",
        )
        == "explicit_custom_tok"
    )
