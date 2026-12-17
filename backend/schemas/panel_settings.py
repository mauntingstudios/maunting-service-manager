from typing import Any, Literal

from pydantic import BaseModel, Field

BrandLogoMode = Literal["default", "custom"]
BrandSeasonLogoMode = Literal["default", "custom", "disabled"]

# Die beiden Panelsprachen. Das Panel schickt seit jeher nur diese zwei — es
# leitet den Wert durch `normalizePanelLanguage` —, aber als freies `str` war
# das eine Gewohnheit und keine Zusage: ein `"ar"` aus einem Skript wäre
# angenommen worden und hätte eine Sprache eingestellt, für die es keine Texte
# gibt. Steht die Liste hier, sagt die API 422 statt stillschweigend ja.
PanelLanguage = Literal["de", "en"]

# Eine Saison ist entweder aus, folgt ihrem jaehrlichen Zeitfenster oder ist
# dauerhaft an. Mehr Zustaende braucht die Oberflaeche nicht.
SeasonMode = Literal["off", "auto", "on"]

# Eine Quelle fuer die Vorgaben: Router-Validierung und Response-Schema lesen
# beide hier, damit die Fenster nicht auseinanderlaufen koennen.
SEASON_WINDOW_DEFAULTS = {
    "season_birthday_start": "05-18T00:00",
    "season_birthday_end": "05-22T23:59",
    "season_halloween_start": "10-24T00:00",
    "season_halloween_end": "11-01T06:00",
    "season_christmas_start": "12-01T00:00",
    "season_christmas_end": "01-06T23:59",
}


class PanelSettingsResponse(BaseModel):
    panel_url: str = ""
    imprint_enabled: bool = False
    imprint_url: str = ""
    smtp_host: str = ""
    smtp_port: str = "587"
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_tls: str = "true"
    resend_api_key: str = ""
    default_language: PanelLanguage = "de"
    email_configured: bool = False
    email_provider: str = "none"
    steam_api_key: str = ""
    steam_api_configured: bool = False
    steam_api_source: str = "none"  # "env" | "panel" | "none"
    curseforge_api_key: str = ""
    curseforge_api_configured: bool = False
    curseforge_api_source: str = "none"  # "env" | "panel" | "none"
    modrinth_api_key: str = ""
    modrinth_api_configured: bool = False
    modrinth_api_source: str = "none"  # "env" | "panel" | "none"
    steam_account_username: str = ""
    steam_account_configured: bool = False
    time_format: str = "24h"
    support_widget_enabled: bool = False
    support_widget_mode: str = "singra"
    support_widget_crisp_website_id: str = ""
    support_widget_tawk_property_id: str = ""
    support_widget_tawk_widget_id: str = ""
    support_widget_custom_snippet: str = ""
    singra_widget_install_configured: bool = False
    singra_widget_install_masked: str = ""
    singra_widget_install_source: str = "none"
    singra_webhook_secret_configured: bool = False
    singra_webhook_secret_source: str = "none"
    updates_automatic: bool = False
    desktop_app_download_enabled: bool = True
    browser_download_enabled: bool = True
    story_fable_download_enabled: bool = False
    calendar_enabled: bool = True
    notes_enabled: bool = True
    docs_enabled: bool = True
    vault_enabled: bool = True
    social_enabled: bool = True
    passes_enabled: bool = True
    monitoring_operator_enabled: bool = True
    monitoring_customer_enabled: bool = True
    monitoring_probe_retention_days: int = 7
    monitoring_hourly_retention_days: int = 90
    monitoring_daily_retention_days: int = 365
    monitoring_alert_failure_threshold: int = 3
    monitoring_alert_recovery_threshold: int = 2
    monitoring_alert_cooldown_seconds: int = 300
    monitoring_maintenance_notifications_enabled: bool = True
    default_pass_name: str = "Maunting Pass"
    # Nativer Shop: oeffentliche Storefront unter `/`. Standardmaessig deaktiviert; aus = `/` fuehrt ins Panel.
    shop_enabled: bool = False
    external_shop_url: str = ""
    # Saisonale Akzente. Die Zeitfenster gelten jaehrlich und werden auf dem
    # jeweiligen Geraet in dessen Ortszeit ausgewertet; `MM-DDTHH:MM`.
    seasonal_enabled: bool = True
    season_birthday_mode: SeasonMode = "auto"
    season_birthday_start: str = SEASON_WINDOW_DEFAULTS["season_birthday_start"]
    season_birthday_end: str = SEASON_WINDOW_DEFAULTS["season_birthday_end"]
    season_halloween_mode: SeasonMode = "auto"
    season_halloween_start: str = SEASON_WINDOW_DEFAULTS["season_halloween_start"]
    season_halloween_end: str = SEASON_WINDOW_DEFAULTS["season_halloween_end"]
    season_christmas_mode: SeasonMode = "auto"
    season_christmas_start: str = SEASON_WINDOW_DEFAULTS["season_christmas_start"]
    season_christmas_end: str = SEASON_WINDOW_DEFAULTS["season_christmas_end"]
    captcha_enabled: bool = True
    captcha_provider: str = "altcha"
    captcha_site_key: str = ""
    captcha_secret_key: str = ""
    cloudflare_enabled: bool = True
    cloudflare_api_token: str = ""
    cloudflare_api_configured: bool = False
    cloudflare_api_source: str = "none"
    cloudflare_default_zone: str = ""
    monitoring_status_base_domain: str = ""
    monitoring_status_auto_subdomain_enabled: bool = False
    proactive_enabled: bool = True
    # Rate-Limits (Anfragen pro Minute pro IP); Defaults = Runtime-Fallback
    rate_limit_auth: int = 10
    rate_limit_global: int = 300
    allow_localhost_connections: bool = False
    # Whitelabeling & Branding (Akzentfarben bleiben fest im Design-System).
    brand_name: str = ""
    brand_tagline: str = ""
    brand_ai_name: str = ""
    brand_ai_email: str = ""
    brand_logo_mode: BrandLogoMode = "default"
    brand_season_logo_mode: BrandSeasonLogoMode = "default"
    brand_logos: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PanelSettingsUpdate(BaseModel):
    panel_url: str | None = None
    imprint_enabled: bool | None = None
    imprint_url: str | None = None
    calendar_enabled: bool | None = None
    notes_enabled: bool | None = None
    docs_enabled: bool | None = None
    vault_enabled: bool | None = None
    social_enabled: bool | None = None
    passes_enabled: bool | None = None
    monitoring_operator_enabled: bool | None = None
    monitoring_customer_enabled: bool | None = None
    monitoring_probe_retention_days: int | None = None
    monitoring_hourly_retention_days: int | None = None
    monitoring_daily_retention_days: int | None = None
    monitoring_alert_failure_threshold: int | None = None
    monitoring_alert_recovery_threshold: int | None = None
    monitoring_alert_cooldown_seconds: int | None = None
    monitoring_maintenance_notifications_enabled: bool | None = None
    shop_enabled: bool | None = None
    external_shop_url: str | None = None
    seasonal_enabled: bool | None = None
    season_birthday_mode: str | None = None
    season_birthday_start: str | None = None
    season_birthday_end: str | None = None
    season_halloween_mode: str | None = None
    season_halloween_start: str | None = None
    season_halloween_end: str | None = None
    season_christmas_mode: str | None = None
    season_christmas_start: str | None = None
    season_christmas_end: str | None = None
    smtp_host: str | None = None
    smtp_port: str | None = None
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_tls: str | None = None
    resend_api_key: str | None = None
    default_language: PanelLanguage | None = None
    time_format: str | None = None
    support_widget_enabled: bool | None = None
    support_widget_mode: str | None = None
    support_widget_crisp_website_id: str | None = None
    support_widget_tawk_property_id: str | None = None
    support_widget_tawk_widget_id: str | None = None
    support_widget_custom_snippet: str | None = None
    updates_automatic: bool | None = None
    desktop_app_download_enabled: bool | None = None
    browser_download_enabled: bool | None = None
    story_fable_download_enabled: bool | None = None
    captcha_enabled: bool | None = None
    captcha_provider: str | None = None
    captcha_site_key: str | None = None
    captcha_secret_key: str | None = None
    cloudflare_enabled: bool | None = None
    cloudflare_default_zone: str | None = None
    monitoring_status_base_domain: str | None = None
    monitoring_status_auto_subdomain_enabled: bool | None = None
    proactive_enabled: bool | None = None
    # Optional: nur mitsenden wenn der Security-Tab speichert
    rate_limit_auth: int | None = None
    rate_limit_global: int | None = None
    allow_localhost_connections: bool | None = None
    brand_name: str | None = None
    brand_tagline: str | None = None
    brand_ai_name: str | None = None
    brand_ai_email: str | None = None
    brand_logo_mode: BrandLogoMode | None = None
    brand_season_logo_mode: BrandSeasonLogoMode | None = None
    confirm_password: str | None = None
    confirm_otp_code: str | None = None
    confirm_passkey: dict | None = None


class TestEmailRequest(BaseModel):
    to: str


class ResendKeyRequest(BaseModel):
    resend_api_key: str


class SteamApiKeyRequest(BaseModel):
    steam_api_key: str


class CurseForgeApiKeyRequest(BaseModel):
    curseforge_api_key: str


class ModrinthApiKeyRequest(BaseModel):
    modrinth_api_key: str


class CloudflareApiTokenRequest(BaseModel):
    cloudflare_api_token: str


class SteamAccountRequest(BaseModel):
    username: str
    password: str


class SingraWidgetInstallIdRequest(BaseModel):
    install_id: str


class SingraWebhookSecretRequest(BaseModel):
    webhook_secret: str
