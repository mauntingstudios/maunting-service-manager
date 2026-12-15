import io
import json
import subprocess
import tarfile
from unittest.mock import MagicMock, patch

import pytest

from models import Node
from services import update_service
from services.update_service import (
    generate_agent_package,
    get_update_execution_status,
    get_update_status,
    trigger_node_updates,
    trigger_panel_update,
)


@pytest.fixture(autouse=True)
def _leerer_zwischenspeicher(tmp_path, monkeypatch):
    """Jeder Test startet und endet mit leerem Update-Zwischenspeicher."""
    update_service._STATUS_CACHE.clear()
    monkeypatch.setattr(update_service, "_update_status_path", lambda: tmp_path / ".update-status.json")
    yield
    update_service._STATUS_CACHE.clear()


@patch("subprocess.run")
def test_get_update_status_no_update(mock_run):
    # Mocking git fetch, local SHA, remote SHA
    mock_run.side_effect = [
        MagicMock(returncode=0),
        MagicMock(returncode=0, stdout="abc12345\n"),
        MagicMock(returncode=0, stdout="abc12345\n"),
    ]
    
    res = get_update_status()
    assert res["update_available"] is False
    assert res["local_sha"] == "abc12345"
    assert res["remote_sha"] == "abc12345"
    assert res["branch"] == "main"


@patch("subprocess.run")
def test_get_update_status_update_available(mock_run):
    mock_run.side_effect = [
        MagicMock(returncode=0),
        MagicMock(returncode=0, stdout="localsha\n"),
        MagicMock(returncode=0, stdout="remotesh\n"),
    ]
    
    res = get_update_status()
    assert res["update_available"] is True
    assert res["local_sha"] == "localsha"
    assert res["remote_sha"] == "remotesh"
    assert res["branch"] == "main"


@patch("subprocess.run")
def test_zweiter_aufruf_startet_kein_zweites_git_fetch(mock_run):
    """Innerhalb der TTL darf kein weiterer Netzaufruf entstehen."""
    mock_run.side_effect = [
        MagicMock(returncode=0),
        MagicMock(returncode=0, stdout="localsha\n"),
        MagicMock(returncode=0, stdout="remotesh\n"),
    ]

    erster = get_update_status()
    zweiter = get_update_status()

    assert zweiter == erster
    assert mock_run.call_count == 3


@patch("subprocess.run")
def test_aufrufer_bekommt_eine_kopie_des_zwischenspeichers(mock_run):
    """Der Aufrufer ergänzt Felder (z. B. updates_automatic) am Ergebnis."""
    mock_run.side_effect = [
        MagicMock(returncode=0),
        MagicMock(returncode=0, stdout="localsha\n"),
        MagicMock(returncode=0, stdout="remotesh\n"),
    ]

    erster = get_update_status()
    erster["updates_automatic"] = True

    assert "updates_automatic" not in get_update_status()


@patch("services.update_service.create_panel_backup")
@patch("services.update_service._queue_panel_update", return_value={"mode": "systemd"})
@patch("subprocess.run")
def test_trigger_panel_update_leert_den_zwischenspeicher(
    mock_run, mock_queue, mock_backup, db
):
    """Nach dem Anstoßen eines Updates zählt nur noch der frische Stand."""
    mock_backup.return_value = MagicMock(local_path="backups/panel/backup.tar.gz")
    mock_run.side_effect = [
        MagicMock(returncode=0),
        MagicMock(returncode=0, stdout="alterloc\n"),
        MagicMock(returncode=0, stdout="neuerrem\n"),
        MagicMock(returncode=0),
        MagicMock(returncode=0, stdout="neuerrem\n"),
        MagicMock(returncode=0, stdout="neuerrem\n"),
    ]

    assert get_update_status()["update_available"] is True
    trigger_panel_update(db)

    assert get_update_status()["update_available"] is False
    assert mock_run.call_count == 6
    mock_queue.assert_called_once()


@patch("services.update_service.create_panel_backup")
def test_trigger_panel_update_starts_systemd_unit_outside_panel_cgroup(mock_backup, db):
    mock_backup.return_value = MagicMock(local_path="backups/panel/backup.tar.gz")

    with patch("services.update_service._find_systemctl", return_value="/usr/bin/systemctl"), patch(
        "services.update_service._panel_update_unit_installed", return_value=True
    ), patch("services.update_service._ensure_executable") as ensure, patch(
        "subprocess.run", return_value=MagicMock(returncode=0)
    ) as run:
        res = trigger_panel_update(db)

    assert res["ok"] is True
    assert res["trigger"] == {"mode": "systemd", "unit": "msm-panel-update.service"}
    mock_backup.assert_called_once_with(db, name="Pre-Update Auto-Backup")
    ensure.assert_called_once()
    assert run.call_args[0][0] == [
        "sudo",
        "-n",
        "/usr/bin/systemctl",
        "start",
        "--no-block",
        "msm-panel-update.service",
    ]


@patch("services.update_service.create_panel_backup")
def test_trigger_panel_update_does_not_report_systemctl_failure_as_success(mock_backup, db):
    mock_backup.return_value = MagicMock(local_path="backups/panel/backup.tar.gz")

    with patch("services.update_service._find_systemctl", return_value="/usr/bin/systemctl"), patch(
        "services.update_service._panel_update_unit_installed", return_value=True
    ), patch("services.update_service._ensure_executable"), patch(
        "subprocess.run", return_value=MagicMock(returncode=1)
    ):
        with pytest.raises(RuntimeError, match="Exit-Code 1"):
            trigger_panel_update(db)


def test_trigger_panel_update_does_not_report_immediate_exit_as_success(db, tmp_path):
    script = tmp_path / "update.sh"
    script.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    proc = MagicMock()
    proc.wait.return_value = 2

    with patch("services.update_service._get_repo_root", return_value=str(tmp_path)), patch(
        "services.update_service.create_panel_backup",
        return_value=MagicMock(local_path="backups/panel/backup.tar.gz"),
    ), patch("services.update_service._find_systemctl", return_value=None), patch(
        "services.update_service._ensure_executable"
    ), patch("subprocess.Popen", return_value=proc) as popen:
        with pytest.raises(RuntimeError, match="Exit-Code 2"):
            trigger_panel_update(db)

    assert popen.call_args[0][0] == ["sudo", "-n", str(script), "--force"]
    assert popen.call_args.kwargs["start_new_session"] is True


def test_trigger_panel_update_fallback_detaches_long_running_script(db, tmp_path):
    script = tmp_path / "update.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    proc = MagicMock()
    proc.wait.side_effect = subprocess.TimeoutExpired(cmd="update.sh", timeout=1.5)

    with patch("services.update_service._get_repo_root", return_value=str(tmp_path)), patch(
        "services.update_service.create_panel_backup",
        return_value=MagicMock(local_path="backups/panel/backup.tar.gz"),
    ), patch("services.update_service._find_systemctl", return_value=None), patch(
        "services.update_service._ensure_executable"
    ), patch("subprocess.Popen", return_value=proc):
        res = trigger_panel_update(db)

    assert res["ok"] is True
    assert res["trigger"] == {"mode": "direct"}


def test_get_update_execution_status_reads_written_state(tmp_path, monkeypatch):
    status_file = tmp_path / ".update-status.json"
    monkeypatch.setattr(update_service, "_update_status_path", lambda: status_file)

    assert get_update_execution_status() == {"state": "idle", "updated_at": None}
    status_file.write_text(
        json.dumps({"state": "error", "updated_at": "2026-12-15T10:00:00Z"}),
        encoding="utf-8",
    )
    assert get_update_execution_status() == {
        "state": "error",
        "updated_at": "2026-12-15T10:00:00Z",
    }
    status_file.write_text("not-json", encoding="utf-8")
    assert get_update_execution_status() == {"state": "idle", "updated_at": None}


def test_generate_agent_package_contains_only_msm_agent_tree(tmp_path, monkeypatch):
    agent_dir = tmp_path / "msm-agent"
    agent_dir.mkdir()
    (agent_dir / "main.py").write_text("print('agent')\n", encoding="utf-8")
    (agent_dir / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    helper_dir = tmp_path / "helper-scripts"
    helper_dir.mkdir()
    (helper_dir / "install-msm-agent.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(update_service, "_get_repo_root", lambda: str(tmp_path))

    data = generate_agent_package()

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        names = archive.getnames()
    assert names
    assert all(name == "msm-agent" or name.startswith("msm-agent/") for name in names)
    assert not any("helper-scripts" in name for name in names)
    assert "msm-agent/main.py" in names
    assert "msm-agent/requirements.txt" in names


def test_trigger_node_updates_uses_host_and_isolates_each_node_failure(db):
    first = Node(
        name="Broken",
        host="https://198.51.100.50:9000",
        auth_token_enc="enc-one",
        tls_fingerprint="1" * 64,
        is_local=False,
    )
    second = Node(
        name="Healthy",
        host="https://198.51.100.51:9000",
        auth_token_enc="enc-two",
        tls_fingerprint="2" * 64,
        is_local=False,
    )
    db.add_all([first, second])
    db.commit()

    failing = MagicMock()
    failing.update_agent.side_effect = RuntimeError("synthetic failure")
    healthy = MagicMock()
    healthy.update_agent.return_value = {"message": "updated"}
    with patch("services.update_service.generate_agent_package", return_value=b"archive"), patch(
        "services.update_service.NodeClient.from_node", side_effect=[failing, healthy]
    ) as from_node:
        result = trigger_node_updates(db)

    assert result["ok"] is False
    assert [item["ok"] for item in result["results"]] == [False, True]
    assert [call.args[0].host for call in from_node.call_args_list] == [
        first.host,
        second.host,
    ]
