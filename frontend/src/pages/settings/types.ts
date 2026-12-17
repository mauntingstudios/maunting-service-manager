import { DEFAULT_SEASONAL_SETTINGS, type SeasonMode } from '@/season/typen'

export type SupportWidgetProvider = 'singra' | 'crisp' | 'tawk' | 'custom'

export type BrandLogoSlot = 'default' | 'birthday' | 'halloween' | 'christmas'

export interface BrandLogoSlotInfo {
  configured: boolean
  version: string | null
  url: string | null
}

export interface PanelSettings {
  panel_url: string
  smtp_host: string
  smtp_port: string
  smtp_user: string
  smtp_password: string
  smtp_from: string
  smtp_tls: string
  resend_api_key: string
  default_language: string
  email_configured: boolean
  email_provider: string
  steam_api_key: string
  steam_api_configured: boolean
  steam_api_source: 'env' | 'panel' | 'none'
  curseforge_api_key: string
  curseforge_api_configured: boolean
  curseforge_api_source: 'env' | 'panel' | 'none'
  modrinth_api_key: string
  modrinth_api_configured: boolean
  modrinth_api_source: 'env' | 'panel' | 'none'
  steam_account_username: string
  steam_account_configured: boolean
  time_format: '24h' | '12h'
  imprint_enabled: boolean
  imprint_url: string
  support_widget_enabled: boolean
  support_widget_mode: SupportWidgetProvider
  support_widget_crisp_website_id: string
  support_widget_tawk_property_id: string
  support_widget_tawk_widget_id: string
  support_widget_custom_snippet: string
  singra_widget_install_configured: boolean
  singra_widget_install_masked: string
  singra_widget_install_source: 'env' | 'panel' | 'none'
  singra_webhook_secret_configured: boolean
  singra_webhook_secret_source: 'env' | 'panel' | 'none'
  updates_automatic: boolean
  desktop_app_download_enabled: boolean
  browser_download_enabled: boolean
  story_fable_download_enabled: boolean
  calendar_enabled: boolean
  notes_enabled: boolean
  docs_enabled: boolean
  vault_enabled: boolean
  social_enabled: boolean
  passes_enabled: boolean
  monitoring_operator_enabled: boolean
  monitoring_customer_enabled: boolean
  monitoring_status_base_domain: string
  monitoring_status_auto_subdomain_enabled: boolean
  monitoring_probe_retention_days: number
  monitoring_hourly_retention_days: number
  monitoring_daily_retention_days: number
  monitoring_alert_failure_threshold: number
  monitoring_alert_recovery_threshold: number
  monitoring_alert_cooldown_seconds: number
  monitoring_maintenance_notifications_enabled: boolean
  default_pass_name: string
  /** Nativer Shop: oeffentliche Storefront unter `/`; aus = `/` fuehrt ins Panel. */
  shop_enabled: boolean
  external_shop_url: string
  seasonal_enabled: boolean
  season_birthday_mode: SeasonMode
  season_birthday_start: string
  season_birthday_end: string
  season_halloween_mode: SeasonMode
  season_halloween_start: string
  season_halloween_end: string
  season_christmas_mode: SeasonMode
  season_christmas_start: string
  season_christmas_end: string
  captcha_enabled: boolean
  captcha_provider: 'altcha' | 'turnstile' | 'hcaptcha' | 'recaptcha' | 'none'
  captcha_site_key: string
  captcha_secret_key: string
  cloudflare_enabled: boolean
  cloudflare_api_token: string
  cloudflare_api_configured: boolean
  cloudflare_api_source: 'env' | 'panel' | 'none'
  cloudflare_default_zone: string
  proactive_enabled: boolean
  /** Login/Auth-Anfragen pro Minute pro IP (Default 10, Range 3–120) */
  rate_limit_auth: number
  /** Globale API-Anfragen pro Minute pro IP (Default 300, Range 50–5000) */
  rate_limit_global: number
  /** Ob eingehende Verbindungen von localhost auf allen Ports via CORS erlaubt sind */
  allow_localhost_connections: boolean
  brand_name: string
  brand_tagline: string
  brand_ai_name: string
  brand_ai_email: string
  brand_logo_mode: 'default' | 'custom'
  brand_season_logo_mode: 'default' | 'custom' | 'disabled'
  brand_logos: Partial<Record<BrandLogoSlot, BrandLogoSlotInfo>>
}

/** Erlaubte Bereiche — spiegeln backend/services/rate_limit_settings.py */
export const RATE_LIMIT_AUTH_MIN = 3
export const RATE_LIMIT_AUTH_MAX = 120
export const RATE_LIMIT_AUTH_DEFAULT = 10
export const RATE_LIMIT_GLOBAL_MIN = 50
export const RATE_LIMIT_GLOBAL_MAX = 5000
export const RATE_LIMIT_GLOBAL_DEFAULT = 300

export const EMPTY_PANEL_SETTINGS: PanelSettings = {
  panel_url: '',
  smtp_host: '',
  smtp_port: '587',
  smtp_user: '',
  smtp_password: '',
  smtp_from: '',
  smtp_tls: 'true',
  resend_api_key: '',
  default_language: 'de',
  email_configured: false,
  email_provider: 'none',
  steam_api_key: '',
  steam_api_configured: false,
  steam_api_source: 'none',
  curseforge_api_key: '',
  curseforge_api_configured: false,
  curseforge_api_source: 'none',
  modrinth_api_key: '',
  modrinth_api_configured: false,
  modrinth_api_source: 'none',
  steam_account_username: '',
  steam_account_configured: false,
  time_format: '24h',
  imprint_enabled: false,
  imprint_url: '',
  support_widget_enabled: false,
  support_widget_mode: 'singra',
  support_widget_crisp_website_id: '',
  support_widget_tawk_property_id: '',
  support_widget_tawk_widget_id: '',
  support_widget_custom_snippet: '',
  singra_widget_install_configured: false,
  singra_widget_install_masked: '',
  singra_widget_install_source: 'none',
  singra_webhook_secret_configured: false,
  singra_webhook_secret_source: 'none',
  updates_automatic: false,
  desktop_app_download_enabled: true,
  browser_download_enabled: true,
  story_fable_download_enabled: false,
  calendar_enabled: true,
  notes_enabled: true,
  docs_enabled: true,
  vault_enabled: true,
  social_enabled: true,
  passes_enabled: true,
  monitoring_operator_enabled: true,
  monitoring_customer_enabled: true,
  monitoring_status_base_domain: '',
  monitoring_status_auto_subdomain_enabled: false,
  monitoring_probe_retention_days: 7,
  monitoring_hourly_retention_days: 90,
  monitoring_daily_retention_days: 365,
  monitoring_alert_failure_threshold: 3,
  monitoring_alert_recovery_threshold: 2,
  monitoring_alert_cooldown_seconds: 300,
  monitoring_maintenance_notifications_enabled: true,
  default_pass_name: 'Maunting Pass',
  shop_enabled: false,
  external_shop_url: '',
  seasonal_enabled: DEFAULT_SEASONAL_SETTINGS.enabled,
  season_birthday_mode: DEFAULT_SEASONAL_SETTINGS.birthday.mode,
  season_birthday_start: DEFAULT_SEASONAL_SETTINGS.birthday.start,
  season_birthday_end: DEFAULT_SEASONAL_SETTINGS.birthday.end,
  season_halloween_mode: DEFAULT_SEASONAL_SETTINGS.halloween.mode,
  season_halloween_start: DEFAULT_SEASONAL_SETTINGS.halloween.start,
  season_halloween_end: DEFAULT_SEASONAL_SETTINGS.halloween.end,
  season_christmas_mode: DEFAULT_SEASONAL_SETTINGS.christmas.mode,
  season_christmas_start: DEFAULT_SEASONAL_SETTINGS.christmas.start,
  season_christmas_end: DEFAULT_SEASONAL_SETTINGS.christmas.end,
  captcha_enabled: true,
  captcha_provider: 'altcha',
  captcha_site_key: '',
  captcha_secret_key: '',
  cloudflare_enabled: true,
  cloudflare_api_token: '',
  cloudflare_api_configured: false,
  cloudflare_api_source: 'none',
  cloudflare_default_zone: '',
  proactive_enabled: true,
  rate_limit_auth: RATE_LIMIT_AUTH_DEFAULT,
  rate_limit_global: RATE_LIMIT_GLOBAL_DEFAULT,
  allow_localhost_connections: false,
  brand_name: '',
  brand_tagline: '',
  brand_ai_name: '',
  brand_ai_email: '',
  brand_logo_mode: 'default',
  brand_season_logo_mode: 'default',
  brand_logos: {},
}