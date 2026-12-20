"""Tests für Server-Umbenennung (Schema-Härtung, PATCH, Shop-Kunde, KI-Tool)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from pydantic import ValidationError

from schemas import ServerUpdate
from services.ai_proposals.base import AiActionStateError, AiActionValidationError, _AusfuehrungsRahmen
from services.ai_proposals.server_proposals import (
    _ausfuehren_server_rename,
    _server_rename_payload,
)
from services.hoster_service_lifecycle import CUSTOMER_SERVER_PERMISSIONS


class _DummyServer:
    def __init__(self, server_id: int = 1, name: str = "Alter Name") -> None:
        self.id = server_id
        self.name = name


class _DummyUser:
    id = 42
    username = "kunde"


class TestServerUpdateNameValidation:
    def test_trims_surrounding_whitespace(self) -> None:
        parsed = ServerUpdate(name="  Mein Server  ")
        assert parsed.name == "Mein Server"

    @pytest.mark.parametrize("raw", ["", "   ", "\t  "])
    def test_rejects_empty_or_whitespace_name(self, raw: str) -> None:
        with pytest.raises(ValidationError):
            ServerUpdate(name=raw)

    @pytest.mark.parametrize("raw", ["Name\nZeile", "Name\x00Null", "Name\rCR", "Name\x7fDel"])
    def test_rejects_control_characters(self, raw: str) -> None:
        with pytest.raises(ValidationError):
            ServerUpdate(name=raw)


class TestShopCustomerPermissions:
    def test_customer_server_permissions_include_config_write(self) -> None:
        assert "server.config.write" in CUSTOMER_SERVER_PERMISSIONS


class TestAiServerRenameProposal:
    def test_payload_validates_and_builds_preview(self) -> None:
        server = _DummyServer(7, "Alt")
        payload, preview = _server_rename_payload(server, {"new_name": "  Neu  "})
        assert payload == {"new_name": "Neu"}
        assert preview == {
            "operation": "rename",
            "server_name": "Alt",
            "old_name": "Alt",
            "new_name": "Neu",
            "restart_required": False,
        }

    def test_payload_rejects_same_name(self) -> None:
        server = _DummyServer(7, "Gleich")
        with pytest.raises(AiActionValidationError):
            _server_rename_payload(server, {"new_name": "  Gleich  "})

    def test_payload_rejects_control_characters(self) -> None:
        server = _DummyServer(7, "Alt")
        with pytest.raises(AiActionValidationError):
            _server_rename_payload(server, {"new_name": "Alt\nEvil"})

    def test_execute_delegates_to_execute_server_update(self) -> None:
        updated = _DummyServer(7, "Neu")
        actor = _DummyUser()
        rahmen = _AusfuehrungsRahmen(
            payload={"new_name": "Neu"},
            server_id=7,
            active_user=actor,
            correlation_id="corr-1",
            expected_revision=None,
            row_id="row-1",
            guardian=None,
            tool_name="propose_server_rename",
        )
        with patch("services.server_update_service.execute_server_update", return_value=updated) as mock_update:
            result = _ausfuehren_server_rename(object(), rahmen)

        assert mock_update.call_count == 1
        call_server_id, call_req, _call_db, call_actor = mock_update.call_args.args
        assert call_server_id == 7
        assert isinstance(call_req, ServerUpdate)
        assert call_req.name == "Neu"
        assert call_actor is actor
        assert result.result == {"server_id": 7, "name": "Neu"}

    def test_execute_maps_404_to_target_missing(self) -> None:
        from fastapi import HTTPException

        rahmen = _AusfuehrungsRahmen(
            payload={"new_name": "Neu"},
            server_id=999,
            active_user=_DummyUser(),
            correlation_id=None,
            expected_revision=None,
            row_id="row-2",
            guardian=None,
            tool_name="propose_server_rename",
        )
        with patch(
            "services.server_update_service.execute_server_update",
            side_effect=HTTPException(status_code=404, detail="Server nicht gefunden"),
        ):
            with pytest.raises(AiActionStateError):
                _ausfuehren_server_rename(object(), rahmen)
