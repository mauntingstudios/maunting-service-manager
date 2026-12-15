from datetime import datetime
import re
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, EmailStr, field_validator

from models.user import MAX_DASHBOARD_TABS, MAX_FAVORITE_IDS, VALID_DASHBOARD_TABS


def _validate_time_zone(value: str | None) -> str | None:
    if value is None or value.strip() == "":
        return None
    cleaned = value.strip()
    try:
        ZoneInfo(cleaned)
        return cleaned
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"'{cleaned}' ist keine gültige IANA-Zeitzone.") from exc


# Benutzernamen: dieselbe Zeichenmenge wie die Erwaehnungen im Messenger
# (frontend/src/services/erwaehnungen.ts), sonst liesse sich ein Name nicht
# mit @ ansprechen. Kein @, damit niemand wieder eine E-Mail als Namen
# bekommt. Die Frontend-Kopie steht in frontend/src/lib/benutzername.ts.
BENUTZERNAME_MUSTER = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{1,10}[A-Za-z0-9_]$")
#: Worte, die in Erwaehnungen alle meinen. Als Name waeren sie nie ansprechbar.
BENUTZERNAME_GESPERRT = frozenset({"everyone", "here", "alle"})


def benutzername_fehler(value: str) -> str | None:
    """Warum ``value`` kein Benutzername sein darf, oder None."""
    if not BENUTZERNAME_MUSTER.match(value):
        return (
            "Der Benutzername muss 3-12 Zeichen lang sein: Buchstaben, Ziffern, "
            "Unterstrich, Punkt oder Bindestrich, nicht am Anfang oder Ende "
            "ein Punkt oder Bindestrich."
        )
    if value.lower() in BENUTZERNAME_GESPERRT:
        return f"„{value}“ ist reserviert."
    return None


def _validate_username(value: str) -> str:
    cleaned = value.strip()
    fehler = benutzername_fehler(cleaned)
    if fehler:
        raise ValueError(fehler)
    return cleaned


class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=12)
    email: EmailStr
    password: str = Field(..., min_length=8)
    captcha_token: str | None = None
    time_zone: str | None = None

    @field_validator("username")
    @classmethod
    def check_username(cls, v: str) -> str:
        return _validate_username(v)

    @field_validator("time_zone")
    @classmethod
    def check_time_zone(cls, v: str | None) -> str | None:
        return _validate_time_zone(v)


class UserUpdate(BaseModel):
    email: EmailStr | None = None
    is_active: bool | None = None
    two_factor_enabled: bool | None = None
    email_notifications: bool | None = None
    ai_notifications: bool | None = None
    device_notifications: bool | None = None
    time_zone: str | None = None

    @field_validator("time_zone")
    @classmethod
    def check_time_zone(cls, v: str | None) -> str | None:
        return _validate_time_zone(v)


class TimezoneUpdateRequest(BaseModel):
    time_zone: str | None = None

    @field_validator("time_zone")
    @classmethod
    def check_time_zone(cls, v: str | None) -> str | None:
        return _validate_time_zone(v)


class LocationSharingUpdateRequest(BaseModel):
    """Explizite Konto-Einwilligung, ohne Standortdaten selbst."""

    enabled: bool


class UsernameUpdateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=12)

    @field_validator("username")
    @classmethod
    def check_username(cls, v: str) -> str:
        return _validate_username(v)


class AiProviderChoiceRequest(BaseModel):
    """Die Modellwahl des Benutzers — `None` löscht sie (Panel-Reihenfolge gilt)."""

    provider_id: int | None = None


class UiPreferences(BaseModel):
    """Kompakte geräteübergreifende UI-Vorlieben (nur IDs und kanonische Routen)."""

    server_favorites: list[int] = Field(default_factory=list)
    node_favorites: list[int] = Field(default_factory=list)
    dashboard_tabs: list[str] | None = None


class UiPreferencesUpdateRequest(BaseModel):
    """Teilaktualisierung der UI-Vorlieben. Nicht gesetzte Felder bleiben unverändert."""

    server_favorites: list[int] | None = None
    node_favorites: list[int] | None = None
    dashboard_tabs: list[str] | None = None

    @field_validator("server_favorites", "node_favorites")
    @classmethod
    def check_favorite_ids(cls, v: list[int] | None) -> list[int] | None:
        if v is None:
            return None
        seen: set[int] = set()
        cleaned: list[int] = []
        for item in v:
            if type(item) is not int or item <= 0:
                raise ValueError("Favoriten-IDs müssen positive Ganzzahlen sein.")
            if item not in seen:
                seen.add(item)
                cleaned.append(item)
        if len(cleaned) > MAX_FAVORITE_IDS:
            raise ValueError(f"Maximal {MAX_FAVORITE_IDS} Favoriten erlaubt.")
        return cleaned

    @field_validator("dashboard_tabs")
    @classmethod
    def check_dashboard_tabs(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        seen: set[str] = set()
        cleaned: list[str] = []
        for item in v:
            if item not in VALID_DASHBOARD_TABS:
                raise ValueError("Unzulässiger Dashboard-Reiter.")
            if item not in seen:
                seen.add(item)
                cleaned.append(item)
        if len(cleaned) > MAX_DASHBOARD_TABS:
            raise ValueError(f"Maximal {MAX_DASHBOARD_TABS} Dashboard-Reiter erlaubt.")
        return cleaned


class UserResponse(BaseModel):
    id: int
    username: str
    # False, solange ein Social-Login- oder Shop-Konto seinen Namen noch nicht
    # selbst gewaehlt hat. Das Frontend fragt dann einmal danach.
    username_gewaehlt: bool = True
    email: str
    is_owner: bool
    is_active: bool
    email_verified: bool
    two_factor_enabled: bool
    # False, wenn das Konto rein über Social Login / OAuth registriert wurde und noch kein Passwort gesetzt hat.
    has_password: bool = True
    # Die aktiven Faktoren ("passkey", "totp") — jede Abfrage zeigt nur Wege,
    # die das Konto eingerichtet hat.
    two_factor_methods: list[Literal["passkey", "totp"]] = []
    # Der zuletzt genutzte Faktor. Die Abfragen im Profil waehlen ihn vor:
    # wer sich am neuen Handy per App-Code angemeldet hat, hat dort meist
    # noch keinen Passkey (Fehler 04.10.2026).
    two_factor_last_method: str | None = None
    email_notifications: bool
    ai_notifications: bool = True
    device_notifications: bool = True
    time_zone: str | None = None
    location_sharing_enabled: bool = False
    # Nur noch fuer installierte Desktop-Apps bis 5.1.3: sie lesen hier den
    # Namen der KI, nehmen ihn als Wake-Word und ueberspringen den alten
    # Namensschritt im Einrichtungsassistenten, solange er gesetzt ist. Ohne das
    # Feld riefen sie den entfernten PATCH /auth/me/agent-name und blieben dort
    # haengen. Fest, seit der Name nicht mehr waehlbar ist (ai_prompt.KI_NAME);
    # das heutige Frontend liest ihn nicht.
    agent_name: Literal["Singra"] = "Singra"
    ai_provider_id: int | None = None
    role_id: int | None = None
    role_ids: list[int] = Field(default_factory=list)
    # Rollen der wirksamen Pass-Stufe und deren Name — nur zur Anzeige in der
    # Benutzerverwaltung. Diese Rollen stehen nie in ``user_roles``.
    pass_role_ids: list[int] = Field(default_factory=list)
    pass_plan_name: str | None = None
    avatar_url: str | None = None
    avatar_frame_url: str | None = None
    profile_banner_url: str | None = None
    profile_background_url: str | None = None
    social_privacy: str = "friends"
    social_show_info: bool = True
    social_show_activity: bool = True
    social_show_achievements: bool = True
    social_show_passes: bool = True
    ui_preferences: UiPreferences | None = None
    created_at: datetime

    class Config:
        from_attributes = True


class OwnerEmailConfig(BaseModel):
    # Der anonyme First-Run erlaubt bewusst keinen frei waehlbaren SMTP-Host:
    # Resend hat einen festen Ziel-Endpunkt und oeffnet damit keinen SSRF-Pfad.
    provider: Literal["resend"]
    from_address: EmailStr
    resend_api_key: str = Field(..., min_length=8, max_length=512)


class OwnerSetupRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=12)
    email: EmailStr
    password: str = Field(..., min_length=8)
    email_config: OwnerEmailConfig | None = None

    @field_validator("username")
    @classmethod
    def check_username(cls, v: str) -> str:
        return _validate_username(v)


class SetupVerifyRequest(BaseModel):
    email: EmailStr
    code: str = Field(..., min_length=6, max_length=6, pattern=r'^\d{6}$')
    # Fuer /register-verify: native Clients bitten um die Tokens im Body
    # (siehe schemas/auth.py LoginRequest.native_client). /setup-verify
    # ignoriert das Feld.
    native_client: bool = False


class AdminUserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=12)
    email: EmailStr
    password: str = Field(..., min_length=8)
    is_owner: bool = False
    auto_verify: bool = False

    @field_validator("username")
    @classmethod
    def check_username(cls, v: str) -> str:
        return _validate_username(v)
