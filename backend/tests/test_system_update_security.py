from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import Role, RolePermission, User


def _grant(db: Session, user: User, *keys: str) -> None:
    role = Role(name="Synthetic update role", description=None, is_system=False)
    db.add(role)
    db.flush()
    for key in keys:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    user.role_id = role.id
    db.commit()


def test_panel_update_requires_csrf(client: TestClient, owner_cookies: dict):
    with patch("services.update_service.trigger_panel_update") as trigger:
        response = client.post("/api/system/update/panel", cookies=owner_cookies)

    assert response.status_code == 403
    trigger.assert_not_called()


def test_update_status_forbidden_with_only_panel_settings_read(
    db: Session,
    regular_user: User,
    client: TestClient,
    user_cookies: dict,
):
    _grant(db, regular_user, "panel.settings.read")
    response = client.get("/api/system/update/status", cookies=user_cookies)

    assert response.status_code == 403


def test_update_status_requires_panel_settings_write(
    db: Session,
    regular_user: User,
    client: TestClient,
    user_cookies: dict,
):
    _grant(db, regular_user, "panel.settings.write")
    with patch(
        "services.update_service.get_update_status",
        return_value={"ok": True, "update_available": True},
    ), patch(
        "services.update_service.get_update_execution_status",
        return_value={"state": "error", "updated_at": "2026-12-15T10:00:00Z"},
    ), patch("routers.system.PanelSettingsService.get", return_value="false"):
        response = client.get("/api/system/update/status", cookies=user_cookies)

    assert response.status_code == 200
    body = response.json()
    assert body["update_available"] is True
    assert body["update_execution"] == {
        "state": "error",
        "updated_at": "2026-12-15T10:00:00Z",
    }


def test_panel_update_forbidden_with_only_panel_settings_read(
    db: Session,
    regular_user: User,
    client: TestClient,
    user_cookies: dict,
    user_csrf_token: str,
):
    _grant(db, regular_user, "panel.settings.read")
    with patch("services.update_service.trigger_panel_update") as trigger:
        response = client.post(
            "/api/system/update/panel",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )

    assert response.status_code == 403
    trigger.assert_not_called()


def test_panel_update_succeeds_with_panel_settings_write(
    db: Session,
    regular_user: User,
    client: TestClient,
    user_cookies: dict,
    user_csrf_token: str,
):
    _grant(db, regular_user, "panel.settings.write")
    with patch(
        "services.update_service.trigger_panel_update",
        return_value={"ok": True, "message": "Panel-Update und Backup initiiert"},
    ) as trigger:
        response = client.post(
            "/api/system/update/panel",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    trigger.assert_called_once()


def test_panel_update_failure_is_returned_as_error(
    db: Session,
    regular_user: User,
    client: TestClient,
    user_cookies: dict,
    user_csrf_token: str,
):
    _grant(db, regular_user, "panel.settings.write")
    with patch(
        "services.update_service.trigger_panel_update",
        side_effect=RuntimeError("Panel-Update konnte nicht gestartet werden (Exit-Code 1)."),
    ):
        response = client.post(
            "/api/system/update/panel",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )

    assert response.status_code == 500
    assert "Exit-Code 1" in response.json()["detail"]


def test_node_update_requires_panel_write_and_nodes_manage(
    db: Session,
    regular_user: User,
    client: TestClient,
    user_cookies: dict,
    user_csrf_token: str,
):
    _grant(db, regular_user, "panel.settings.write")
    with patch("services.update_service.trigger_node_updates") as trigger:
        response = client.post(
            "/api/system/update/nodes",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )

    assert response.status_code == 403
    trigger.assert_not_called()


def test_node_update_succeeds_with_both_permissions_and_csrf(
    db: Session,
    regular_user: User,
    client: TestClient,
    user_cookies: dict,
    user_csrf_token: str,
):
    _grant(db, regular_user, "panel.settings.write", "nodes.manage")
    with patch(
        "services.update_service.trigger_node_updates",
        return_value={"ok": True, "results": [], "message": "done"},
    ) as trigger:
        response = client.post(
            "/api/system/update/nodes",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    trigger.assert_called_once()


def test_node_update_failure_returns_per_node_error(
    db: Session,
    regular_user: User,
    client: TestClient,
    user_cookies: dict,
    user_csrf_token: str,
):
    _grant(db, regular_user, "panel.settings.write", "nodes.manage")
    with patch(
        "services.update_service.trigger_node_updates",
        return_value={
            "ok": False,
            "results": [
                {
                    "node_id": 2,
                    "name": "Berlin-1",
                    "ok": False,
                    "error": "Agent update archive must contain only msm-agent/",
                }
            ],
            "message": "0/1 Nodes erfolgreich aktualisiert",
        },
    ):
        response = client.post(
            "/api/system/update/nodes",
            cookies=user_cookies,
            headers={"X-CSRF-Token": user_csrf_token},
        )

    assert response.status_code == 500
    assert "Berlin-1" in response.json()["detail"]
    assert "msm-agent/" in response.json()["detail"]
