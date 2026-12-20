"""Tests for the generic rootless container ownership wrapper and error reporting."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from docker.errors import NotFound


def test_repair_reports_owner_mismatch_instead_of_swallowing(monkeypatch, servers_dir: Path) -> None:
    from services.docker_service import repair_bind_mount_permissions

    target = servers_dir / "155"
    target.mkdir()

    wrapper_mock = MagicMock(return_value={"ok": False, "error": "sudo: password required"})
    monkeypatch.setattr("services.docker_service._align_host_ownership_via_wrapper", wrapper_mock)
    monkeypatch.setattr("services.docker_service.run_ephemeral", lambda **_kw: {"ok": True, "stdout": "", "stderr": ""})
    monkeypatch.setattr(
        "services.docker_service._verify_host_root_owner",
        lambda _path, _pair: (
            False,
            "Server-Verzeichnis '155' gehört Host-UID 992 statt 428679 (Container-UID 1000).",
        ),
    )

    res = repair_bind_mount_permissions(str(target), container_path="/home/container", owner_uid_gid=(1000, 1000))

    wrapper_mock.assert_called_once()
    assert res["ok"] is False
    assert "992" in res["error"]
    assert "428679" in res["error"]
    assert "sudo: password required" in res["error"]


def test_create_container_propagates_repair_errors_on_startup_exit(monkeypatch, servers_dir: Path) -> None:
    from services.docker_service import DockerUnavailableError, create_container

    target = servers_dir / "155"
    target.mkdir()

    fake_container = MagicMock(
        id="deadbeef12345678",
        attrs={"State": {"Status": "exited", "ExitCode": 1}},
    )
    fake_container.logs.return_value = b"wine: '/home/container' is not owned by you"
    docker_client = SimpleNamespace(
        containers=SimpleNamespace(
            get=MagicMock(side_effect=NotFound("missing")),
            run=MagicMock(return_value=fake_container),
        ),
        images=SimpleNamespace(get=MagicMock(return_value=MagicMock())),
    )
    monkeypatch.setattr("services.docker_service._get_client", lambda: docker_client)
    monkeypatch.setattr(
        "services.docker_service.repair_bind_mount_permissions",
        lambda *_a, **_kw: {"ok": False, "error": "Owner-Abweichung 992 statt 428679"},
    )

    with pytest.raises(DockerUnavailableError) as exc_info:
        create_container(
            name="msm-srv-155",
            image="ghcr.io/parkervcp/yolks:wine_10",
            user="1000:1000",
            volumes={str(target): {"bind": "/home/container", "mode": "rw"}},
            startup_check_seconds=0.01,
        )

    msg = str(exc_info.value)
    assert "Owner-Abweichung 992 statt 428679" in msg
    assert "not owned by you" in msg


def test_wrapper_and_sudoers_synced_in_install_and_update() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    wrapper = (repo_root / "backend/scripts/msm-server-chown").read_text(encoding="utf-8")
    sudoers = (repo_root / "backend/scripts/msm-agent.sudoers").read_text(encoding="utf-8")
    install_sh = (repo_root / "install.sh").read_text(encoding="utf-8")
    update_sh = (repo_root / "update.sh").read_text(encoding="utf-8")

    sudo_line = "msm-agent ALL=(root) NOPASSWD: /usr/local/sbin/msm-server-chown"
    assert sudo_line in sudoers
    assert sudo_line in install_sh
    assert sudo_line in update_sh

    for text in (wrapper, install_sh, update_sh):
        assert "/usr/local/sbin/msm-server-chown" in text or "msm-server-chown" in text
        assert "pgdata" in text and "lost+found" in text and ".msm/postgres-data" in text
        assert "chown -h" in text
        assert "chmod g-s" in text
