# -*- coding: utf-8 -*-
"""Tests fuer flexible Embedding-Konfiguration (Modus, Provider, dynamisches Modell)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services import ai_embedding_service


def test_konfiguration_legacy_fallback_abwaertskompatibel():
    store: dict[str, str] = {"ai_embedding_fallback": "openai"}

    with patch(
        "services.panel_settings_service.PanelSettingsService.get",
        side_effect=lambda key, default="", db=None: store.get(key, default),
    ):
        cfg = ai_embedding_service.konfiguration(None)
        assert cfg["mode"] == "local_first"
        assert cfg["fallback"] == "openai"
        assert cfg["provider_id"] is None
        assert cfg["model"] is None

    store["ai_embedding_fallback"] = "off"
    with patch(
        "services.panel_settings_service.PanelSettingsService.get",
        side_effect=lambda key, default="", db=None: store.get(key, default),
    ):
        cfg = ai_embedding_service.konfiguration(None)
        assert cfg["mode"] == "local_only"
        assert cfg["fallback"] == "off"


def test_konfiguration_provider_only_und_openrouter_base_url():
    store = {
        "ai_embedding_mode": "provider_only",
        "ai_embedding_provider_id": "7",
        "ai_embedding_model": "openai/text-embedding-3-large",
    }
    prov = SimpleNamespace(
        id=7,
        name="OpenRouter",
        provider_kind="openrouter",
        enabled=True,
        base_url=None,
        default_model="anthropic/claude-sonnet-4",
    )
    fake_db = MagicMock()
    fake_db.get.return_value = prov

    with (
        patch(
            "services.panel_settings_service.PanelSettingsService.get",
            side_effect=lambda key, default="", db=None: store.get(key, default),
        ),
        patch("services.ai_provider_service.resolve_api_key", return_value="or-key"),
    ):
        cfg = ai_embedding_service.konfiguration(fake_db)
        assert cfg["mode"] == "provider_only"
        assert cfg["provider_id"] == 7
        assert cfg["model"] == "openai/text-embedding-3-large"

        zugang = ai_embedding_service._rueckfall_zugang(fake_db)
        assert zugang == (
            "openrouter",
            "or-key",
            "https://openrouter.ai/api/v1",
            "openai/text-embedding-3-large",
        )


def test_encode_provider_only_ueberspringt_lokales_modell():
    fake_db = MagicMock()
    with (
        patch.object(
            ai_embedding_service,
            "konfiguration",
            return_value={
                "mode": "provider_only",
                "provider_id": 5,
                "model": "mistral-embed",
                "fallback": "off",
            },
        ),
        patch.object(ai_embedding_service, "_load") as mocked_load,
        patch.object(
            ai_embedding_service,
            "_rueckfall_zugang",
            return_value=("mistral", "m-key", "https://api.mistral.ai/v1", "mistral-embed"),
        ),
        patch.object(
            ai_embedding_service,
            "encode_ueber_anbieter",
            return_value=[[1.0] + [0.0] * (ai_embedding_service.EMBEDDING_DIMENSIONS - 1)],
        ),
    ):
        ai_embedding_service.embedding_cache_leeren_fuer_tests()
        kod = ai_embedding_service.encode(["Hallo Welt"], db=fake_db)
        mocked_load.assert_not_called()
        assert kod is not None
        assert kod.modell == "mistral:mistral-embed"


def test_encode_local_only_ruft_keinen_provider_auf():
    fake_db = MagicMock()
    with (
        patch.object(
            ai_embedding_service,
            "konfiguration",
            return_value={"mode": "local_only", "provider_id": None, "model": None, "fallback": "off"},
        ),
        patch.object(ai_embedding_service, "_load", return_value=None),
        patch.object(ai_embedding_service, "_rueckfall_zugang") as mocked_fb,
    ):
        assert ai_embedding_service.encode(["Test"], db=fake_db) is None
        mocked_fb.assert_not_called()


def test_encode_ueber_anbieter_wiederholt_ohne_dimensions_bei_400():
    resp_400 = SimpleNamespace(status_code=400, text="unknown field: dimensions")
    resp_200 = SimpleNamespace(
        status_code=200,
        text="",
        json=lambda: {"data": [{"index": 0, "embedding": [1.0, 0.0, 0.0]}]},
    )
    client = MagicMock()
    client.post.side_effect = [resp_400, resp_200]

    vecs = ai_embedding_service.encode_ueber_anbieter(
        ["test"],
        api_key="",
        base_url="http://localhost:11434/v1",
        model="nomic-embed-text",
        client=client,
    )
    assert vecs is not None
    assert len(vecs) == 1
    assert len(vecs[0]) == ai_embedding_service.EMBEDDING_DIMENSIONS
    assert client.post.call_count == 2
    first_json = client.post.call_args_list[0].kwargs["json"]
    second_json = client.post.call_args_list[1].kwargs["json"]
    assert "dimensions" in first_json
    assert "dimensions" not in second_json
    assert "Authorization" not in client.post.call_args_list[0].kwargs["headers"]
