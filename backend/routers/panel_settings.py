import os
import asyncio
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.orm import Session

from config import settings
from database import get_db
from dependencies import require_global, verify_csrf
from middleware.rate_limit import auth_rate_limit
from schemas.panel_settings import (
    PanelLanguage,
    PanelSettingsResponse,
    PanelSettingsUpdate,
    TestEmailRequest,
    ResendKeyRequest,
    SteamApiKeyRequest,
    CurseForgeApiKeyRequest,
    ModrinthApiKeyRequest,
    CloudflareApiTokenRequest,
    SteamAccountRequest,
    SingraWidgetInstallIdRequest,
    SingraWebhookSecretRequest,
    SEASON_WINDOW_DEFAULTS,
)
from models import User
from services import audit_service, branding_service, vault_blob_service
from services.media_gallery_service import build_webp_response
from services.panel_settings_service import (
    MONITORING_ALERT_DEFAULTS,
    MONITORING_RETENTION_DEFAULTS,
    PanelSettingsService,
    docs_enabled,
    monitoring_alert_settings,
    monitoring_customer_enabled,
    monitoring_maintenance_notifications_enabled,
    monitoring_operator_enabled,
    monitoring_retention_days,
    passes_enabled,
    validate_monitoring_alert_setting,
    validate_monitoring_retention_days,
)
from services.rate_limit_settings import (
    KEY_AUTH as RATE_LIMIT_AUTH_KEY,
    KEY_GLOBAL as RATE_LIMIT_GLOBAL_KEY,
    resolve_auth_limit,
    resolve_global_limit,
    validate_auth_limit,
    validate_global_limit,
)
from services.email_service import EmailService
from services.auth_service import AuthService
from services.steam_account_service import SteamAccountService
from services.sync_event_service import SyncEventService
from services.steam_api_key_service import (
    clear_panel_key as clear_steam_panel_key,
    current_source as steam_api_source,
    resolve_key as resolve_steam_api_key,
    set_panel_key,
    status as steam_api_status,
)
from services.curseforge_api_key_service import (
    current_source as curseforge_api_source,
    resolve_key as resolve_curseforge_api_key,
    set_panel_key as set_curseforge_panel_key,
    clear_panel_key as clear_curseforge_panel_key,
    status as curseforge_api_status,
)
from services.modrinth_api_key_service import (
    current_source as modrinth_api_source,
    resolve_key as resolve_modrinth_api_key,
    set_panel_key as set_modrinth_panel_key,
    clear_panel_key as clear_modrinth_panel_key,
    status as modrinth_api_status,
)
from services.cloudflare_api_key_service import (
    current_source as cloudflare_api_source,
    resolve_key as resolve_cloudflare_api_key,
    set_panel_key as set_cloudflare_panel_key,
    clear_panel_key as clear_cloudflare_panel_key,
    status as cloudflare_api_status,
)
from services import singra_webhook_secret_service as singra_secret
from services import singra_widget_install_service as singra_install

router = APIRouter(prefix="/api/settings", tags=["settings"])

# Saisonale Akzente: Die Modi und Fenster sind einfach genug, um sie als
# Zeichenketten in den bestehenden Panel-Einstellungen zu halten. Die Fenster
# gelten jaehrlich und werden auf den Geraeten in Ortszeit ausgewertet.
SEASON_MODES = ("off", "auto", "on")
_SEASON_WINDOW = re.compile(
    r"^(?P<month>0[1-9]|1[0-2])-(?P<day>0[1-9]|[12][0-9]|3[01])"
    r"T(?P<hour>[01][0-9]|2[0-3]):(?P<minute>[0-5][0-9])$"
)


def _season_mode(value: str | None, default: str = "auto") -> str:
    """Liest einen gespeicherten Modus und faellt bei Altbestand auf den Default zurueck."""
    mode = (value or "").strip().lower()
    return mode if mode in SEASON_MODES else default


def _parse_season_window(value: object) -> str | None:
    """Liest ein jaehrliches Fenster oder gibt ``None`` zurueck."""
    text = str(value).strip()
    match = _SEASON_WINDOW.fullmatch(text)
    if not match:
        return None
    try:
        # 2000 ist ein Schaltjahr; so bleibt der 29.02. ein gueltiger Tag.
        datetime(2000, int(match.group("month")), int(match.group("day")))
    except ValueError:
        return None
    return text


def _season_window(value: str | None, default: str) -> str:
    """Gibt ein gespeichertes Fenster nur zurueck, wenn es noch gueltig ist."""
    return _parse_season_window(value) or default


def _validate_season_window(value: object) -> str:
    """Prueft ein jaehrliches Fenster im Format ``MM-DDTHH:MM``."""
    text = _parse_season_window(value)
    if not text:
        raise HTTPException(status_code=400, detail="Ungueltiges Saison-Zeitfenster")
    return text


def _seasonal_settings(all_db: dict[str, str]) -> dict:
    """Die saisonalen Einstellungen als flache, typisierte Werte."""
    return {
        "seasonal_enabled": all_db.get("seasonal_enabled", "true") != "false",
        "season_birthday_mode": _season_mode(all_db.get("season_birthday_mode")),
        "season_birthday_start": _season_window(
            all_db.get("season_birthday_start"),
            SEASON_WINDOW_DEFAULTS["season_birthday_start"],
        ),
        "season_birthday_end": _season_window(
            all_db.get("season_birthday_end"),
            SEASON_WINDOW_DEFAULTS["season_birthday_end"],
        ),
        "season_halloween_mode": _season_mode(all_db.get("season_halloween_mode")),
        "season_halloween_start": _season_window(
            all_db.get("season_halloween_start"),
            SEASON_WINDOW_DEFAULTS["season_halloween_start"],
        ),
        "season_halloween_end": _season_window(
            all_db.get("season_halloween_end"),
            SEASON_WINDOW_DEFAULTS["season_halloween_end"],
        ),
        "season_christmas_mode": _season_mode(all_db.get("season_christmas_mode")),
        "season_christmas_start": _season_window(
            all_db.get("season_christmas_start"),
            SEASON_WINDOW_DEFAULTS["season_christmas_start"],
        ),
        "season_christmas_end": _season_window(
            all_db.get("season_christmas_end"),
            SEASON_WINDOW_DEFAULTS["season_christmas_end"],
        ),
    }


def _mask_secret(value: str) -> str:
    """Zeigt nur die letzten 4 Zeichen eines Secrets, falls vorhanden."""
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return "*" * (len(value) - 4) + value[-4:]


def _panel_language(value: str | None) -> PanelLanguage:
    """Liest eine gespeicherte Panelsprache und gibt immer eine gültige zurück.

    Bis 09/2026 kannte das Panel elf Sprachen, von denen neun nie vollständig
    übersetzt waren. In der Datenbank einer bestehenden Anlage kann deshalb
    `fr`, `zh` oder `ar` stehen. Ohne diese Stelle würde die Einstellungsseite
    dort mit einem Validierungsfehler antworten statt mit Einstellungen — das
    Panel wäre für den Betreiber unbenutzbar, weil vor Monaten jemand die
    Sprache umgestellt hat.

    Zwei verschiedene Fälle, zwei verschiedene Antworten: ist gar nichts
    gespeichert, bleibt es beim bisherigen Auslieferungszustand Deutsch. Steht
    dort eine abgeschaffte Sprache, wird daraus Englisch — dieselbe Regel, die
    `normalizePanelLanguage` im Frontend anwendet.
    """
    if value is None:
        return "de"
    return "de" if value == "de" else "en"


@router.get("", response_model=PanelSettingsResponse)
def get_settings(db: Session = Depends(get_db), _=Depends(require_global("panel.settings.read"))) -> dict:
    """Liest alle Panel-Einstellungen (DB-Werte mit Fallback auf Defaults).

    Passwoerter und API-Keys werden maskiert zurueckgegeben.
    """
    all_db = PanelSettingsService.get_all()
    SteamAccountService.migrate_legacy_if_needed()
    steam_key = resolve_steam_api_key()
    api_st = steam_api_status()
    curseforge_key = resolve_curseforge_api_key()
    cf_st = curseforge_api_status()
    modrinth_key = resolve_modrinth_api_key()
    mr_st = modrinth_api_status()
    cf_token = resolve_cloudflare_api_key()
    cfl_st = cloudflare_api_status()
    return {
        "panel_url": all_db.get("panel_url", ""),
        "imprint_enabled": all_db.get("imprint_enabled", "false") == "true",
        "imprint_url": all_db.get("imprint_url", ""),
        "smtp_host": all_db.get("smtp_host", ""),
        "smtp_port": all_db.get("smtp_port", "587"),
        "smtp_user": all_db.get("smtp_user", ""),
        "smtp_password": _mask_secret(EmailService._get_setting("smtp_password")),
        "smtp_from": all_db.get("smtp_from", ""),
        "smtp_tls": all_db.get("smtp_tls", "true"),
        "resend_api_key": _mask_secret(EmailService._get_setting("resend_api_key")),
        "default_language": _panel_language(all_db.get("default_language")),
        "email_configured": EmailService.is_configured(),
        "email_provider": EmailService._get_provider(),
        "steam_api_key": _mask_secret(steam_key),
        "steam_api_configured": bool(steam_key),
        "steam_api_source": api_st.get("source", "none"),
        "curseforge_api_key": _mask_secret(curseforge_key),
        "curseforge_api_configured": bool(curseforge_key),
        "curseforge_api_source": cf_st.get("source", "none"),
        "modrinth_api_key": _mask_secret(modrinth_key),
        "modrinth_api_configured": bool(modrinth_key),
        "modrinth_api_source": mr_st.get("source", "none"),
        "steam_account_username": SteamAccountService.get_username(),
        "steam_account_configured": SteamAccountService.is_configured(),
        "time_format": all_db.get("time_format", "24h"),
        "support_widget_enabled": all_db.get("support_widget_enabled", "false") == "true",
        "support_widget_mode": all_db.get("support_widget_mode", "singra"),
        "support_widget_crisp_website_id": all_db.get("support_widget_crisp_website_id", ""),
        "support_widget_tawk_property_id": all_db.get("support_widget_tawk_property_id", ""),
        "support_widget_tawk_widget_id": all_db.get("support_widget_tawk_widget_id", ""),
        "support_widget_custom_snippet": all_db.get("support_widget_custom_snippet", ""),
        "singra_widget_install_configured": bool(singra_install.resolve_install_id()),
        "singra_widget_install_masked": _mask_secret(singra_install.resolve_install_id()),
        "singra_widget_install_source": singra_install.current_source(),
        "singra_webhook_secret_configured": bool(singra_secret.resolve_secret()),
        "singra_webhook_secret_source": singra_secret.current_source(),
        "updates_automatic": all_db.get("updates_automatic", "false") == "true",
        "desktop_app_download_enabled": all_db.get("desktop_app_download_enabled", "true") != "false",
        "browser_download_enabled": all_db.get("browser_download_enabled", "true") != "false",
        # Vorgabe aus: Der Download zeigt auf ein GitHub-Release, das erst existieren muss.
        "story_fable_download_enabled": all_db.get("story_fable_download_enabled", "false") == "true",
        "calendar_enabled": all_db.get("calendar_enabled", "true") != "false",
        "notes_enabled": all_db.get("notes_enabled", "true") != "false",
        "docs_enabled": docs_enabled(),
        "vault_enabled": all_db.get("vault_enabled", "true") != "false",
        "social_enabled": all_db.get("social_enabled", "true") != "false",
        "passes_enabled": passes_enabled(),
        "monitoring_operator_enabled": monitoring_operator_enabled(),
        "monitoring_customer_enabled": monitoring_customer_enabled(),
        **{key: value for key, value in monitoring_retention_days(db=db).items()},
        **monitoring_alert_settings(db=db),
        "monitoring_maintenance_notifications_enabled": monitoring_maintenance_notifications_enabled(db=db),
        "default_pass_name": branding_service.get_default_pass_name(all_db),
        "shop_enabled": all_db.get("shop_enabled", "false") == "true",
        "external_shop_url": all_db.get("external_shop_url", ""),
        **_seasonal_settings(all_db),
        "captcha_enabled": all_db.get("captcha_enabled", "true") == "true",
        "captcha_provider": all_db.get("captcha_provider", "altcha"),
        "captcha_site_key": all_db.get("captcha_site_key", ""),
        "captcha_secret_key": _mask_secret(
            AuthService.decrypt_secret(
                all_db.get("captcha_secret_key_encrypted", ""),
                aad="msm:settings:captcha_secret_key"
            ) if all_db.get("captcha_secret_key_encrypted", "") else all_db.get("captcha_secret_key", "")
        ),
        "cloudflare_enabled": all_db.get("cloudflare_enabled", "true") != "false",
        "cloudflare_api_token": _mask_secret(cf_token),
        "cloudflare_api_configured": bool(cf_token),
        "cloudflare_api_source": cfl_st.get("source", "none"),
        "cloudflare_default_zone": all_db.get("cloudflare_default_zone", ""),
        "monitoring_status_base_domain": all_db.get("monitoring_status_base_domain", ""),
        "monitoring_status_auto_subdomain_enabled": all_db.get(
            "monitoring_status_auto_subdomain_enabled", "false"
        )
        == "true",
        "proactive_enabled": True,
        # Rate-Limits: immer resolved (Default wenn unset/invalid), nie Rohmüll
        "rate_limit_auth": resolve_auth_limit(all_db.get(RATE_LIMIT_AUTH_KEY, "")),
        "rate_limit_global": resolve_global_limit(all_db.get(RATE_LIMIT_GLOBAL_KEY, "")),
        "allow_localhost_connections": all_db.get("allow_localhost_connections", "false") == "true",
        **branding_service.get_branding_settings(all_db),
    }


@router.get("/public", status_code=200)
def get_public_settings() -> dict:
    """Öffentlich abfragbare Panel-Einstellungen (z. B. Desktop-Download-Banner, Kalender, Notizen, Tresor)."""
    all_db = PanelSettingsService.get_all()
    seasonal = _seasonal_settings(all_db)
    return {
        # Die kanonische Adresse des Panels. Sie ist oeffentlich — sie steht
        # ohnehin in Mails und OAuth-Rueckleitungen — und wird fuer
        # Einladungslinks gebraucht, damit die App nicht ihre WebView-Origin
        # (tauri.localhost) teilt.
        "panel_url": (settings.panel_url or "").rstrip("/"),
        "desktop_app_download_enabled": all_db.get("desktop_app_download_enabled", "true") != "false",
        "browser_download_enabled": all_db.get("browser_download_enabled", "true") != "false",
        # Vorgabe aus: Der Download zeigt auf ein GitHub-Release, das erst existieren muss.
        "story_fable_download_enabled": all_db.get("story_fable_download_enabled", "false") == "true",
        "imprint_enabled": all_db.get("imprint_enabled", "false") == "true",
        "imprint_url": all_db.get("imprint_url", ""),
        "calendar_enabled": all_db.get("calendar_enabled", "true") != "false",
        "notes_enabled": all_db.get("notes_enabled", "true") != "false",
        "docs_enabled": docs_enabled(),
        "vault_enabled": all_db.get("vault_enabled", "true") != "false",
        "social_enabled": all_db.get("social_enabled", "true") != "false",
        "passes_enabled": passes_enabled(),
        "monitoring_operator_enabled": monitoring_operator_enabled(),
        "monitoring_customer_enabled": monitoring_customer_enabled(),
        "default_pass_name": branding_service.get_default_pass_name(all_db),
        "shop_enabled": all_db.get("shop_enabled", "false") == "true",
        "external_shop_url": all_db.get("external_shop_url", ""),
        # Die Clients werten das Fenster in ihrer eigenen Ortszeit aus. Sie
        # bekommen deshalb die Rohdaten und keinen serverseitig eingefrorenen
        # Aktiv-Zustand: eine Zeitzone auf dem Server waere fuer ein Geraet in
        # einer anderen Zeitzone schlicht falsch.
        "seasonal": {
            "enabled": seasonal["seasonal_enabled"],
            "birthday": {
                "mode": seasonal["season_birthday_mode"],
                "start": seasonal["season_birthday_start"],
                "end": seasonal["season_birthday_end"],
            },
            "halloween": {
                "mode": seasonal["season_halloween_mode"],
                "start": seasonal["season_halloween_start"],
                "end": seasonal["season_halloween_end"],
            },
            "christmas": {
                "mode": seasonal["season_christmas_mode"],
                "start": seasonal["season_christmas_start"],
                "end": seasonal["season_christmas_end"],
            },
        },
        "branding": branding_service.get_public_branding(all_db),
    }


def _is_masked(value: str) -> bool:
    """Prueft ob ein Wert maskiert ist (von GET /settings zurueckgegeben)."""
    return bool(value) and value.startswith("*")


def _validate_imprint_url(value: str) -> str:
    """Validiert die optionale Betreiber-Impressum-URL."""
    url = value.strip()
    if not url:
        return ""
    if len(url) > 2048 or any(ord(ch) < 32 for ch in url):
        raise HTTPException(status_code=400, detail="Ungueltige Impressum-URL")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Ungueltige Impressum-URL")
    return url


def _validate_external_shop_url(value: str) -> str:
    """Validiert die optionale externe Shop-URL."""
    url = value.strip()
    if not url:
        return ""
    if len(url) > 512 or any(ord(ch) < 32 for ch in url):
        raise HTTPException(status_code=400, detail="Ungueltige externe Shop-URL")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Ungueltige externe Shop-URL")
    return url.rstrip("/")


def _save_panel_settings_batch(
    req: PanelSettingsUpdate,
    *,
    user_id: int,
) -> tuple[dict[str, object], dict[str, str] | None]:
    """Validiert, schreibt alle geänderten Einstellungen in einer Batch-Transaktion und prüft Localhost-Mail."""
    import database
    from services.auth_service import AuthService

    with database.SessionLocal() as db:
        user = db.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=401, detail="User nicht gefunden")
        data = req.model_dump(exclude_none=True)
        updates: dict[str, str] = {}
        for key, value in data.items():
            if key in ("confirm_password", "confirm_otp_code", "confirm_passkey"):
                continue
            if key == "allow_localhost_connections":
                target_val = bool(value)
                current_val = PanelSettingsService.get("allow_localhost_connections", "false", db=db) == "true"
                if target_val and not current_val:
                    from services import passkey_service
                    if user.two_factor_enabled or user.passkeys:
                        confirmed = False
                        if req.confirm_passkey is not None:
                            try:
                                passkey_service.bestaetigen(db, user, req.confirm_passkey, "localhost_connections")
                                confirmed = True
                            except passkey_service.PasskeyFehler as e:
                                raise HTTPException(status_code=401, detail=str(e))
                        elif req.confirm_otp_code:
                            if user.two_factor_totp_aktiv and AuthService.verify_current_2fa_code(user, req.confirm_otp_code):
                                confirmed = True
                            else:
                                raise HTTPException(status_code=401, detail="Der 2FA-Code ist ungültig oder abgelaufen.")
                        if not confirmed:
                            raise HTTPException(status_code=401, detail=passkey_service.nachweis_hinweis(user))
                    elif user.has_password:
                        if not req.confirm_password or not AuthService.verify_password(req.confirm_password, user.password_hash):
                            raise HTTPException(status_code=401, detail="Bitte dein Passwort bestätigen.")
                    else:
                        if not user.email_verified:
                            raise HTTPException(
                                status_code=403,
                                detail="Bitte bestätige zuerst deine E-Mail-Adresse, dann schicken wir dir einen Freigabe-Link.",
                            )
                        if not EmailService.is_configured():
                            raise HTTPException(status_code=503, detail="E-Mail-Versand ist nicht eingerichtet.")
                        token = PanelSettingsService.localhost_freigabe_anfordern(db, user.id)
                        return data, {
                            "email": user.email,
                            "username": user.username,
                            "token": token,
                        }
                updates["allow_localhost_connections"] = "true" if target_val else "false"
                continue
            if key == "time_format" and value not in ("24h", "12h"):
                raise HTTPException(status_code=400, detail="Ungueltiges Zeitformat")
            if key == "imprint_url":
                value = _validate_imprint_url(str(value))
            if key == "external_shop_url":
                value = _validate_external_shop_url(str(value))
            if key in (
                "imprint_enabled",
                "support_widget_enabled",
                "updates_automatic",
                "calendar_enabled",
                "notes_enabled",
                "docs_enabled",
                "vault_enabled",
                "social_enabled",
                "passes_enabled",
                "monitoring_operator_enabled",
                "monitoring_customer_enabled",
                "monitoring_maintenance_notifications_enabled",
                "monitoring_status_auto_subdomain_enabled",
                "shop_enabled",
                "seasonal_enabled",
                "desktop_app_download_enabled",
                "browser_download_enabled",
                "story_fable_download_enabled",
                "captcha_enabled",
            ):
                value = "true" if bool(value) else "false"
            if key in ("season_halloween_mode", "season_christmas_mode", "season_birthday_mode"):
                mode = str(value).strip().lower()
                if mode not in SEASON_MODES:
                    raise HTTPException(status_code=400, detail="Ungueltiger Saison-Modus")
                value = mode
            if key in SEASON_WINDOW_DEFAULTS:
                value = _validate_season_window(value)
            if key == "captcha_provider":
                mode = str(value).strip().lower()
                if mode not in ("none", "altcha", "turnstile", "hcaptcha", "recaptcha"):
                    raise HTTPException(status_code=400, detail="Ungueltiger CAPTCHA-Anbieter")
                value = mode
            if key == "support_widget_mode":
                mode = str(value).strip().lower()
                if mode not in ("singra", "crisp", "tawk", "custom"):
                    raise HTTPException(status_code=400, detail="Ungueltiger Support-Widget-Anbieter")
                value = mode
            if key in (
                "support_widget_crisp_website_id",
                "support_widget_tawk_property_id",
                "support_widget_tawk_widget_id",
            ):
                wid = str(value).strip()
                if len(wid) > 128:
                    raise HTTPException(status_code=400, detail="Wert zu lang")
                value = wid
            if key == "support_widget_custom_snippet":
                snippet = str(value)
                if len(snippet) > 8192:
                    raise HTTPException(status_code=400, detail="Snippet zu lang")
                value = snippet
            if key in MONITORING_RETENTION_DEFAULTS:
                try:
                    value = validate_monitoring_retention_days(key, value)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            if key in MONITORING_ALERT_DEFAULTS:
                try:
                    value = validate_monitoring_alert_setting(key, value)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            if key == RATE_LIMIT_AUTH_KEY:
                try:
                    value = validate_auth_limit(value)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            if key == RATE_LIMIT_GLOBAL_KEY:
                try:
                    value = validate_global_limit(value)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            if key == "brand_ai_name":
                continue
            if key in ("brand_name", "brand_tagline"):
                text_val = str(value)
                if "\r" in text_val or "\n" in text_val or "\x00" in text_val:
                    raise HTTPException(status_code=400, detail="Ungueltige Zeichen in Branding-Einstellung")
                cleaned = text_val.strip()
                max_len = 64 if key == "brand_name" else 160
                if len(cleaned) > max_len:
                    raise HTTPException(status_code=400, detail="Branding-Text ist zu lang")
                updates[key] = cleaned
                continue
            if key == "brand_ai_email":
                email_val = str(value).strip()
                if "\r" in email_val or "\n" in email_val or "\x00" in email_val or len(email_val) > 254:
                    raise HTTPException(status_code=400, detail="Ungueltige KI-E-Mail-Adresse")
                if email_val and not re.fullmatch(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email_val):
                    raise HTTPException(status_code=400, detail="Ungueltige KI-E-Mail-Adresse")
                updates[key] = email_val
                continue
            if key == "brand_logo_mode":
                mode = str(value).strip().lower()
                if mode not in branding_service.BRAND_LOGO_MODES:
                    raise HTTPException(status_code=400, detail="Ungueltiger Logo-Modus")
                updates[key] = mode
                continue
            if key == "brand_season_logo_mode":
                mode = str(value).strip().lower()
                if mode not in branding_service.BRAND_SEASON_LOGO_MODES:
                    raise HTTPException(status_code=400, detail="Ungueltiger Saison-Logo-Modus")
                updates[key] = mode
                continue
            if _is_masked(str(value)):
                continue
            if key == "smtp_password":
                enc = AuthService.encrypt_secret(str(value), aad="msm:settings:smtp_password")
                updates["smtp_password_encrypted"] = enc
                updates["smtp_password"] = ""
            elif key == "resend_api_key":
                enc = AuthService.encrypt_secret(str(value), aad="msm:settings:resend_api_key")
                updates["resend_api_key_encrypted"] = enc
                updates["resend_api_key"] = ""
            elif key == "captcha_secret_key":
                enc = AuthService.encrypt_secret(str(value), aad="msm:settings:captcha_secret_key")
                updates["captcha_secret_key_encrypted"] = enc
                updates["captcha_secret_key"] = ""
            elif key == "cloudflare_enabled":
                updates[key] = "true" if bool(value) else "false"
            elif key == "cloudflare_default_zone":
                from services import domain_service
                from services.frontend_domain_service import _DOMAIN_RE

                cleaned_zone = str(value).strip()[:253]
                candidate = cleaned_zone.lower().rstrip(".")
                if candidate and _DOMAIN_RE.match(candidate):
                    domain_service.assert_operator_domain_allowed(db, candidate)
                updates[key] = cleaned_zone
            elif key == "monitoring_status_base_domain":
                from services import domain_service
                from services.frontend_domain_service import normalize_status_base_domain

                normalized = normalize_status_base_domain(str(value))
                if normalized:
                    domain_service.assert_operator_domain_allowed(db, normalized)
                updates[key] = normalized
            elif key == "panel_url":
                from services import domain_service

                candidate = domain_service._hostname_from_url(str(value))
                if candidate:
                    domain_service.assert_operator_domain_allowed(db, candidate)
                updates[key] = str(value)
            elif key == "proactive_enabled":
                updates["proactive_enabled"] = "true"
            else:
                updates[key] = str(value)

        PanelSettingsService.set_many(updates, db=db, bump_remote=False)
        audit_service.record_privileged_action(
            db,
            user_id=user.id,
            action="panel.settings.update",
            target_type="setting",
            target_id="global",
            details={"keys": sorted(data.keys())},
            commit=True,
        )
        PanelSettingsService._bump_remote_version()
        return data, None


@router.post("", status_code=200)
@router.patch("", status_code=200)
async def update_settings(
    req: PanelSettingsUpdate,
    user: User = Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Speichert Panel-Einstellungen in einer einzigen Batch-Transaktion.

    Maskierte Werte (****1234) werden ignoriert — der Admin muss das
    Passwort/API-Key explizit neu eingeben, um es zu aendern.
    """
    data, mail_info = await asyncio.to_thread(_save_panel_settings_batch, req, user_id=user.id)
    if mail_info is not None:
        await EmailService.send_localhost_freigabe_email(
            mail_info["email"],
            mail_info["username"],
            mail_info["token"],
        )
        raise HTTPException(
            status_code=403,
            detail={
                "code": "LOCALHOST_LINK_GESENDET",
                "message": "Wir haben dir einen Bestätigungs-Link an deine E-Mail-Adresse geschickt. Erst nach dem Öffnen wird die Freigabe aktiv.",
            },
        )
    if "docs_enabled" in data and not bool(data["docs_enabled"]):
        # Offene Dokumente flushen, bevor der Sidecar keine Tokens mehr bekommt.
        from services.docs_collab_service import DocsCollabService

        DocsCollabService.flush_and_disconnect_all()
    # Theme-Wechsel gehoert in denselben Echtzeit-Kanal wie Notizen und
    # Kalender: die gekoppelten Apps laden daraufhin /settings/public neu,
    # ohne dass ein App-Update oder Neustart noetig ist.
    if any(key.startswith("season") or key.startswith("brand_") for key in data):
        SyncEventService.publish({"entity": "theme", "action": "changed"})
    return {"message": "Einstellungen gespeichert"}


class LocalhostFreigabeBestaetigen(BaseModel):
    token: str = Field(..., min_length=16, max_length=128)


@router.post("/localhost-connections/confirm", dependencies=[Depends(auth_rate_limit)])
def localhost_freigabe_bestaetigen(
    req: LocalhostFreigabeBestaetigen,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Schaltet Localhost-Verbindungen per Einmal-Link frei (Befund 46).

    Für Konten ohne Passwort und ohne 2FA: Der Link beweist das Postfach, die
    Sitzung belegt weiter den Admin — erst beides zusammen stellt um. Der Link
    gilt genau einmal.
    """
    if not PanelSettingsService.localhost_freigabe_bestaetigen(db, user.id, req.token):
        raise HTTPException(
            status_code=403,
            detail="Dieser Freigabe-Link ist ungültig, abgelaufen oder wurde schon benutzt.",
        )
    return {"freigeschaltet": True}


class TresorSpeicherUpdate(BaseModel):
    """`null` nimmt der Rolle den Speicher; ihre Traeger laden dann nichts mehr hoch."""

    # Strikt: `true` wurde sonst zu 1 und als 1 Byte gespeichert (bis 02.10.2026).
    quota_bytes: StrictInt | None = Field(..., ge=0, le=vault_blob_service.MAX_QUOTE)


@router.get("/tresor-speicher")
def tresor_speicher(
    db: Session = Depends(get_db),
    _=Depends(require_global("panel.settings.read")),
) -> list[dict]:
    """Speicher der Tresor-Cloud je Rolle. Ein Konto bekommt den hoechsten Wert
    seiner Rollen, ohne Rolle mit Speicher keinen."""
    return vault_blob_service.rollen_speicher(db)


@router.put("/tresor-speicher/{role_id}")
def tresor_speicher_setzen(
    role_id: int,
    req: TresorSpeicherUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_global("panel.settings.write")),
    __: None = Depends(verify_csrf),
) -> dict:
    if passes_enabled(db=db):
        raise HTTPException(
            status_code=409,
            detail="Das Pass-System ist aktiv. Der Tresorspeicher wird in den Pass-Stufen verwaltet; Rollen legen nur Berechtigungen fest.",
        )
    try:
        vault_blob_service.rolle_speicher_aendern(db, actor.id, role_id, req.quota_bytes)
    except vault_blob_service.RolleFehlt as fehler:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(fehler)) from fehler
    except vault_blob_service.SpeicherUngueltig as fehler:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(fehler)) from fehler
    db.commit()
    return {"role_id": role_id, "quota_bytes": req.quota_bytes}


@router.post("/test-email", status_code=200)
async def test_email(
    req: TestEmailRequest,
    db: Session = Depends(get_db),
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Sendet eine Test-E-Mail mit den aktuellen Einstellungen."""
    if not EmailService.is_configured():
        raise HTTPException(status_code=503, detail="E-Mail nicht konfiguriert")

    from services import branding_service

    brand = branding_service.get_effective_brand_name(db=db)
    body = f"Dies ist eine Test-E-Mail von {brand}.\n\nDie E-Mail-Konfiguration funktioniert korrekt."
    html = EmailService._notification_email_html(
        "",
        "Test-E-Mail",
        f"dies ist eine Test-E-Mail von {brand}. "
        "Die E-Mail-Konfiguration funktioniert korrekt.",
        kategorie="Einstellungen",
    )

    ok = await EmailService.send_email(req.to, f"{brand} — Test", body, html)
    if not ok:
        raise HTTPException(status_code=503, detail="E-Mail konnte nicht versendet werden")
    return {"message": "Test-E-Mail gesendet"}


# ------------------------------------------------------------------
# Secure .env update for Resend API key
# ------------------------------------------------------------------

_ENV_PATH = Path(".env")


def _update_env_file(key: str, value: str) -> None:
    """Safely updates a single key in .env without destroying other variables.

    Raises OSError if the file is not writable.
    """
    if not _ENV_PATH.exists():
        raise OSError(".env file not found")

    content = _ENV_PATH.read_text(encoding="utf-8")
    lines = content.splitlines()
    pattern = re.compile(rf'^{re.escape(key)}\s*=\s*')

    updated = False
    new_lines = []
    for line in lines:
        if pattern.match(line):
            new_lines.append(f'{key}="{value}"')
            updated = True
        else:
            new_lines.append(line)

    if not updated:
        new_lines.append(f'{key}="{value}"')

    # Ensure trailing newline
    final = "\n".join(new_lines) + "\n"
    _ENV_PATH.write_text(final, encoding="utf-8")


@router.post("/resend-key", status_code=200)
def set_resend_key(
    req: ResendKeyRequest,
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Stores the Resend API key securely in the panel database (DIS-encrypted)."""
    if not req.resend_api_key.startswith("re_"):
        raise HTTPException(status_code=400, detail="Ungueltiger Resend API-Key")

    enc = AuthService.encrypt_secret(req.resend_api_key, aad="msm:email:resend_api_key")
    PanelSettingsService.set("resend_api_key_encrypted", enc)
    PanelSettingsService.set("resend_api_key", "")

    return {"message": "Resend API-Key gespeichert"}


@router.post("/steam-key", status_code=200)
def update_steam_key(
    req: SteamApiKeyRequest,
    db: Session = Depends(get_db),
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Stores or clears the Steam Web API key securely in the panel database (DIS-encrypted)."""
    key = req.steam_api_key.strip()
    if not key:
        clear_steam_panel_key()
        return {"message": "Steam API-Key entfernt", "steam_api_source": steam_api_source()}
    if len(key) < 10:
        raise HTTPException(status_code=400, detail="Ungültiger Steam API-Key")

    set_panel_key(key)

    return {"message": "Steam API-Key gespeichert", "steam_api_source": steam_api_source()}


@router.delete("/steam-key", status_code=200)
def delete_steam_key(
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Removes the Steam Web API key from panel database."""
    clear_steam_panel_key()
    return {"message": "Steam API-Key entfernt", "steam_api_source": steam_api_source()}


@router.post("/steam-account", status_code=200)
def update_steam_account(
    req: SteamAccountRequest,
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    try:
        SteamAccountService.set(req.username, req.password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"message": "Steam-Account gespeichert"}


@router.delete("/steam-account", status_code=200)
def delete_steam_account(
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    SteamAccountService.clear()
    return {"message": "Steam-Account entfernt"}


@router.post("/steam-key/test", status_code=200)
async def test_steam_key(
    db: Session = Depends(get_db),
    _=Depends(require_global("panel.settings.read")),
) -> dict:
    """Tests whether the configured Steam API key is valid."""
    import httpx

    key = resolve_steam_api_key()
    if not key:
        raise HTTPException(status_code=400, detail="Kein Steam API-Key konfiguriert")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.steampowered.com/ISteamWebAPIUtil/GetSupportedAPIList/v1/",
                params={"key": key},
            )
            if resp.status_code == 200:
                return {"message": "Steam API-Key ist gültig", "valid": True}
            else:
                return {"message": "Steam API-Key ist ungültig", "valid": False}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Test fehlgeschlagen: {e}")


@router.post("/curseforge-api-key", status_code=200)
def update_curseforge_api_key(
    req: CurseForgeApiKeyRequest,
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Stores the CurseForge API key securely in panel database (DIS-encrypted)."""
    key = req.curseforge_api_key.strip()
    if not key or len(key) < 10:
        raise HTTPException(status_code=400, detail="Ungültiger CurseForge API-Key")

    set_curseforge_panel_key(key)

    return {"message": "CurseForge API-Key gespeichert", "curseforge_api_source": curseforge_api_source()}


@router.delete("/curseforge-api-key", status_code=200)
def delete_curseforge_api_key(
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Removes the CurseForge API key from panel database."""
    clear_curseforge_panel_key()
    return {"message": "CurseForge API-Key entfernt", "curseforge_api_source": curseforge_api_source()}


@router.post("/modrinth-api-key", status_code=200)
def update_modrinth_api_key(
    req: ModrinthApiKeyRequest,
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Stores the optional Modrinth API token securely in panel database (DIS-encrypted)."""
    key = req.modrinth_api_key.strip()
    if not key or len(key) < 10:
        raise HTTPException(status_code=400, detail="Ungültiger Modrinth API-Token")
    if any(c in key for c in ("\n", "\r", "\0")) or len(key) > 512:
        raise HTTPException(status_code=400, detail="Ungültiger Modrinth API-Token")

    set_modrinth_panel_key(key)
    return {"message": "Modrinth API-Token gespeichert", "modrinth_api_source": modrinth_api_source()}


@router.delete("/modrinth-api-key", status_code=200)
def delete_modrinth_api_key(
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Removes the optional Modrinth API token from panel database."""
    clear_modrinth_panel_key()
    return {"message": "Modrinth API-Token entfernt", "modrinth_api_source": modrinth_api_source()}


@router.post("/modrinth-key/test", status_code=200)
async def test_modrinth_key(
    _=Depends(require_global("panel.settings.read")),
    __=Depends(verify_csrf),
) -> dict:
    """Tests connectivity to Modrinth API (and validates optional token if configured)."""
    from services.modrinth_service import get_modrinth_service

    svc = await get_modrinth_service()
    res = await svc.test_connection()
    if res.get("ok"):
        if res.get("authenticated"):
            return {
                "message": f"Modrinth API-Token ist gültig ({res.get('username')})",
                "valid": True,
                "authenticated": True,
            }
        return {
            "message": "Modrinth API erreichbar (öffentlicher Modus ohne Token)",
            "valid": True,
            "authenticated": False,
        }
    return {
        "message": f"Modrinth Verbindungstest fehlgeschlagen: {res.get('error')}",
        "valid": False,
    }


@router.post("/cloudflare-token", status_code=200)
def set_cloudflare_token(
    req: CloudflareApiTokenRequest,
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Stores the Cloudflare API token securely in panel database (DIS-encrypted)."""
    key = req.cloudflare_api_token.strip()
    if not key or len(key) < 10:
        raise HTTPException(status_code=400, detail="Ungültiger Cloudflare API-Token")
    if any(c in key for c in ("\n", "\r", "\0")):
        raise HTTPException(status_code=400, detail="Ungültige Zeichen")
    if len(key) > 512:
        raise HTTPException(status_code=400, detail="Token zu lang")

    set_cloudflare_panel_key(key)
    return {"message": "Cloudflare API-Token gespeichert", **cloudflare_api_status()}


@router.delete("/cloudflare-token", status_code=200)
def delete_cloudflare_token(
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Removes the Cloudflare API token from panel database."""
    clear_cloudflare_panel_key()
    return {"message": "Cloudflare API-Token entfernt", **cloudflare_api_status()}


@router.post("/cloudflare-token/test", status_code=200)
async def test_cloudflare_token(
    _=Depends(require_global("panel.settings.read")),
) -> dict:
    from services.cloudflare_service import test_connection

    res = await test_connection()
    if res.get("ok"):
        return {"message": "Cloudflare API-Token ist gültig", "valid": True}
    return {"message": "Cloudflare API-Token pruefen fehlgeschlagen", "valid": False}


@router.get("/cloudflare-zones", status_code=200)
async def list_cloudflare_zones(
    _=Depends(require_global("panel.settings.read")),
) -> dict:
    import httpx

    from services.cloudflare_service import CloudflareApiUnavailable, list_zones

    # Fehlender oder abgelehnter Token ist eine Einstellungsfrage (400), ein
    # stummes Cloudflare ein Fehler dahinter (502). Alles andere ist ein Fehler
    # im Panel und bleibt ein protokollierter 500.
    try:
        zones = await list_zones()
    except CloudflareApiUnavailable as exc:
        if exc.code == "cloudflare_api_token_missing":
            raise HTTPException(status_code=400, detail="Kein Cloudflare-API-Token hinterlegt.")
        if exc.code == "cloudflare_api_token_invalid":
            raise HTTPException(status_code=400, detail="Cloudflare hat den API-Token abgelehnt.")
        raise
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Cloudflare ist gerade nicht erreichbar.")
    return {"zones": [{"id": z.get("id"), "name": z.get("name"), "status": z.get("status")} for z in zones]}


@router.post("/curseforge-key/test", status_code=200)
async def test_curseforge_key(
    db: Session = Depends(get_db),
    _=Depends(require_global("panel.settings.read")),
) -> dict:
    """Tests whether the configured CurseForge API key is valid."""
    key = resolve_curseforge_api_key()
    if not key:
        raise HTTPException(status_code=400, detail="Kein CurseForge API-Key konfiguriert")

    from services.curseforge_service import get_curseforge_service

    svc = await get_curseforge_service()
    res = await svc.test_connection()
    if res.get("ok"):
        return {"message": "CurseForge API-Key ist gültig", "valid": True}
    else:
        return {"message": f"CurseForge API-Key ist ungültig: {res.get('error')}", "valid": False}


# ------------------------------------------------------------------
# Singra support widget (installation ID + inbound webhook secret)
# ------------------------------------------------------------------


@router.post("/singra-widget-install-id", status_code=200)
def set_singra_widget_install_id(
    req: SingraWidgetInstallIdRequest,
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Speichert die Widget-Installations-ID (DIS-verschlüsselt, wie Steam API-Key)."""
    raw = (req.install_id or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Installations-ID darf nicht leer sein")
    if any(c in raw for c in ("\n", "\r", "\0")):
        raise HTTPException(status_code=400, detail="Ungültige Zeichen")
    if len(raw) > 256:
        raise HTTPException(status_code=400, detail="Installations-ID zu lang")
    try:
        singra_install.set_panel_install_id(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Installations-ID ungültig")
    return {
        "message": "Widget-Installations-ID gespeichert",
        "configured": True,
        "source": singra_install.current_source(),
    }


@router.delete("/singra-widget-install-id", status_code=200)
def delete_singra_widget_install_id(
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    if singra_install.current_source() == "env":
        raise HTTPException(status_code=400, detail="Installations-ID wird per Umgebungsvariable verwaltet")
    singra_install.clear_panel_install_id()
    return {"message": "Widget-Installations-ID entfernt", **singra_install.status()}


@router.post("/singra-webhook-secret", status_code=200)
def set_singra_webhook_secret(
    req: SingraWebhookSecretRequest,
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Secret aus dem Singra-Widget-Panel (dort „Secret rotieren“) hier hinterlegen."""
    if singra_secret.current_source() == "env":
        raise HTTPException(
            status_code=400,
            detail="Webhook-Secret wird per Umgebungsvariable verwaltet (SINGRA_WEBHOOK_SECRET)",
        )
    raw = (req.webhook_secret or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Secret darf nicht leer sein")
    if any(c in raw for c in ("\n", "\r", "\0")):
        raise HTTPException(status_code=400, detail="Ungültige Zeichen")
    if len(raw) > 512:
        raise HTTPException(status_code=400, detail="Secret zu lang")
    try:
        singra_secret.set_panel_secret(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Secret ungültig")
    return {"message": "Webhook-Secret gespeichert", **singra_secret.status()}


@router.delete("/singra-webhook-secret", status_code=200)
def delete_singra_webhook_secret(
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    if singra_secret.current_source() == "env":
        raise HTTPException(status_code=400, detail="Webhook-Secret wird per Umgebungsvariable verwaltet")
    singra_secret.clear_panel_secret()
    return {"message": "Webhook-Secret entfernt", **singra_secret.status()}


@router.post("/singra-webhook-secret/rotate", status_code=200)
def rotate_singra_webhook_secret(
    _=Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Erzeugt ein neues Webhook-Secret (nur Panel-DB; ENV bleibt unberührt)."""
    if singra_secret.current_source() == "env":
        raise HTTPException(
            status_code=400,
            detail="Webhook-Secret wird per Umgebungsvariable verwaltet",
        )
    plain = singra_secret.rotate_panel_secret()
    return {
        "message": "Webhook-Secret rotiert",
        "secret": plain,
        **singra_secret.status(),
    }


@router.post("/singra-webhook/test", status_code=200)
async def test_singra_webhook(
    db: Session = Depends(get_db),
    _=Depends(require_global("panel.settings.read")),
    __=Depends(verify_csrf),
) -> dict:
    """Verarbeitet ein synthetisches webhook_test-Event (Signaturprüfung inklusive)."""
    import hashlib
    import hmac
    import json
    from datetime import datetime, timezone

    from services.singra_webhook_handler import handle_verified_payload, verify_request

    secret = singra_secret.resolve_secret()
    if not secret:
        raise HTTPException(status_code=400, detail="Webhook-Secret nicht konfiguriert")

    payload = {
        "event": "webhook_test",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": {
            "ticketId": "00000000-0000-0000-0000-000000000000",
            "guestName": "MSM Test",
            "guestEmail": None,
            "subject": "Webhook test",
            "message": "Synthetic webhook_test from MSM panel settings.",
            "isStaff": False,
            "createdAt": datetime.now(timezone.utc).isoformat(),
        },
    }
    body = json.dumps(payload, separators=(",", ":"))
    ts = str(int(datetime.now(timezone.utc).timestamp()))
    signature = hmac.new(
        secret.encode("utf-8"),
        f"{ts}.{body}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    err = verify_request(body.encode("utf-8"), ts, f"sha256={signature}")
    if err:
        return {"valid": False, "message": err}
    await handle_verified_payload(db, event_type="webhook_test", payload=payload)
    return {"valid": True, "message": "Webhook-Signatur und Verarbeitung OK"}


@router.get("/public/branding/logo/{slot}")
def get_public_branding_logo(
    slot: str,
    v: str | None = None,
    if_none_match: str | None = Header(None),
):
    """Liefert ein hinterlegtes Whitelabel-Logo (WebP) fuer den angegebenen Slot."""
    try:
        found = branding_service.branding_logo_bytes(slot)
    except branding_service.BrandingValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if found is None:
        raise HTTPException(status_code=404, detail="Kein eigenes Logo fuer diesen Slot")
    data, version = found
    return build_webp_response(
        data=data,
        etag=f'"{version}"',
        if_none_match=if_none_match,
        versioned=bool(v),
    )


@router.post("/branding/logo/{slot}")
async def upload_branding_logo(
    slot: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Laedt ein eigenes Whitelabel-Logo (JPEG/PNG/WebP) hoch und speichert es als WebP."""
    raw = await file.read(branding_service.BRAND_LOGO_MAX_BYTES + 1)
    try:
        result = branding_service.upload_branding_logo(db, slot, raw)
    except branding_service.BrandingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="panel.branding.logo.upload",
        target_type="setting",
        target_id=f"brand_logo:{result['slot']}",
        commit=True,
    )
    SyncEventService.publish({"entity": "theme", "action": "changed"})
    return result


@router.delete("/branding/logo/{slot}")
def delete_branding_logo(
    slot: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("panel.settings.write")),
    __=Depends(verify_csrf),
) -> dict:
    """Entfernt ein eigenes Whitelabel-Logo und setzt den Slot auf Standard zurueck."""
    try:
        branding_service.delete_branding_logo(db, slot)
    except branding_service.BrandingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="panel.branding.logo.delete",
        target_type="setting",
        target_id=f"brand_logo:{slot}",
        commit=True,
    )
    SyncEventService.publish({"entity": "theme", "action": "changed"})
    return {"message": "Logo entfernt"}
