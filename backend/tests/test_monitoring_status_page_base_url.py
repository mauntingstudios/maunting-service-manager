"""Fokussierte Tests fuer die oeffentliche Panel-Basis der Statusseiten.

Decken `frontend_domain_service.panel_public_base_url` und den Aufruf ueber
`status_page_service.public_urls` mit gesetztem und ungesetztem `panel_url`
ab, ohne Datenbank-Fixtures.
"""

from __future__ import annotations

from types import SimpleNamespace

from config import settings
from services import frontend_domain_service, status_page_service
from services.panel_settings_service import PanelSettingsService


def _patch_panel_url(monkeypatch, *, db_value: str, env_value: str) -> None:
    def fake_get(cls, key: str, default: str = "", db=None) -> str:
        if key == "panel_url":
            return db_value
        return default

    monkeypatch.setattr(PanelSettingsService, "get", classmethod(fake_get))
    monkeypatch.setattr(settings, "panel_url", env_value)


def _page() -> SimpleNamespace:
    return SimpleNamespace(
        scope="operator",
        slug=None,
        custom_domain=None,
        custom_domain_verified=False,
    )


def test_panel_public_base_url_nutzt_gesetzte_panel_einstellung(monkeypatch) -> None:
    _patch_panel_url(monkeypatch, db_value="https://panel.example.de/", env_value="https://env.example.de")
    monkeypatch.setattr(settings, "api_url", "")
    request = SimpleNamespace(base_url="https://request.example.de/")

    assert frontend_domain_service.panel_public_base_url() == "https://panel.example.de"
    assert frontend_domain_service.panel_public_base_url(request) == "https://panel.example.de"

    urls = status_page_service.public_urls(None, _page(), request=request)
    assert urls["canonical_url"] == "https://panel.example.de/status"


def test_panel_public_base_url_nutzt_env_fallback_ohne_einstellung(monkeypatch) -> None:
    _patch_panel_url(monkeypatch, db_value="", env_value="panel.env.example.de")
    monkeypatch.setattr(settings, "api_url", "")
    request = SimpleNamespace(base_url="https://request.example.de/")

    assert frontend_domain_service.panel_public_base_url() == "https://panel.env.example.de"
    assert frontend_domain_service.panel_public_base_url(request) == "https://panel.env.example.de"

    urls = status_page_service.public_urls(None, _page())
    assert urls["canonical_url"] == "https://panel.env.example.de/status"


def test_panel_public_base_url_faellt_auf_request_zurueck_wenn_panel_url_leer(monkeypatch) -> None:
    _patch_panel_url(monkeypatch, db_value="", env_value="")
    monkeypatch.setattr(settings, "api_url", "")
    request = SimpleNamespace(base_url="https://request.example.de/")

    assert frontend_domain_service.panel_public_base_url() == ""
    assert frontend_domain_service.panel_public_base_url(request) == "https://request.example.de"

    urls = status_page_service.public_urls(None, _page(), request=request)
    assert urls["canonical_url"] == "https://request.example.de/status"


def test_status_pfade_nutzen_api_host_statt_frontend_host(monkeypatch) -> None:
    _patch_panel_url(monkeypatch, db_value="https://msm.example.de", env_value="https://msm.example.de")
    monkeypatch.setattr(settings, "api_url", "https://api.example.de/")
    request = SimpleNamespace(base_url="https://request.example.de/")

    assert frontend_domain_service.api_public_base_url(request) == "https://api.example.de"
    assert frontend_domain_service.panel_public_base_url(request) == "https://msm.example.de"

    operator_urls = status_page_service.public_urls(None, _page(), request=request)
    assert operator_urls["canonical_url"] == "https://api.example.de/status"

    customer = SimpleNamespace(
        scope="customer",
        slug="kunde",
        custom_domain=None,
        custom_domain_verified=False,
    )
    customer_urls = status_page_service.public_urls(None, customer, request=request)
    assert customer_urls["canonical_url"] == "https://api.example.de/s/kunde"

    custom = SimpleNamespace(
        scope="customer",
        slug="kunde",
        custom_domain="status.kunde.example",
        custom_domain_verified=True,
    )
    assert (
        status_page_service.public_urls(None, custom, request=request)["canonical_url"]
        == "https://status.kunde.example/"
    )
    assert "Sitemap: https://api.example.de/status/sitemap.xml" in status_page_service.robots_txt(request=request)
