from datetime import datetime, timezone
import hashlib
import json
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, String, DateTime, ForeignKey, Integer, text, true, false, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


AI_STYLE_PRESETS = ("singra", "casual", "professional", "concise")
AI_STYLE_PRESET_STANDARD = "singra"
AI_CUSTOM_INSTRUCTIONS_MAX_CHARS = 1500


#: Wie weit die KI auf dem Rechner des Benutzers **ausserhalb** des freigegebenen
#: Ordners gehen darf. Die drei Werte sind aufsteigend zu lesen:
#:
#: * ``aus``       — der Systembereich ist fuer die KI nicht da.
#: * ``lesen``     — sie darf hineinsehen, aber nichts aendern.
#: * ``schreiben`` — sie darf dort arbeiten (nach Bestaetigung durch den Menschen).
#:
#: Wahrheitsquelle wie ueberall im Haus: der CheckConstraint unten wird daraus
#: erzeugt (`models/ai_meldung.MELDUNGSARTEN` geht denselben Weg).
SYSTEMBEREICHE = ("aus", "lesen", "schreiben")

#: Der Wert, auf den ein neues Konto und jeder unlesbare Bestandswert faellt.
#:
#: ``lesen`` ist hier **nicht** die goldene Mitte, sondern der heutige Zustand:
#: ``desktop_system`` listet seit dem 21.08.2026 jedes Verzeichnis des Rechners
#: auf, auch ``C:\Windows``. Ein Standard ``aus`` waere damit eine stille
#: Verschaerfung von etwas, das laeuft — der Betreiber verloere ohne sein Zutun
#: Auskuenfte, die er gestern noch bekommen hat. Ein Standard ``schreiben`` waere
#: die stille Lockerung in die andere Richtung. Beide Schritte darf nur der
#: Betreiber selbst gehen, und zwar sichtbar in den Einstellungen.
SYSTEMBEREICH_STANDARD = "lesen"

#: Womit ``users.email_encrypted`` beginnt. Dahinter steht dasselbe DIS-Chiffrat
#: wie hinter ``msm-dis-v1:`` (AES-256-GCM, AAD ``msm:user:email``); nur das
#: Praefix sagt in der Tabelle, was es ist. Bis 09/2026 stand dort
#: ``msm-dis-v1:`` oder gar nichts (Migration 20260928_01).
EMAIL_PRAEFIX = "msm-email-v1:"

MAX_FAVORITE_IDS = 200
MAX_DASHBOARD_TABS = 5
VALID_DASHBOARD_TABS: frozenset[str] = frozenset({
    "/servers",
    "/admin/nodes",
    "/admin/ai-providers",
    "/users",
    "/roles",
    "/admin/audit",
    "/settings",
    "/blueprints",
    "/panel-backups",
    "/panel-database",
    "/settings?tab=general",
    "/settings?tab=imprint",
    "/settings?tab=announcements",
    "/settings?tab=security",
    "/settings?tab=oauth",
    "/settings?tab=gameIntegrations",
    "/settings?tab=shop",
    "/settings?tab=communication",
    "/settings?tab=ai",
    "/settings?tab=storage",
})


def _dedupe_limited(items: Any, predicate: Any, limit: int) -> list[Any]:
    if not isinstance(items, list):
        return []
    seen: set[Any] = set()
    result: list[Any] = []
    for item in items:
        if predicate(item) and item not in seen:
            seen.add(item)
            result.append(item)
            if len(result) >= limit:
                break
    return result


def _is_positive_int(item: Any) -> bool:
    return type(item) is int and item > 0


def _is_valid_dashboard_tab(item: Any) -> bool:
    return isinstance(item, str) and item in VALID_DASHBOARD_TABS


def normalize_ui_preferences(raw: Any) -> dict[str, Any]:
    """Bereinigt gespeicherte oder eingehende UI-Vorlieben auf minimale IDs/Routen."""
    data = raw if isinstance(raw, dict) else {}
    raw_tabs = data.get("dashboard_tabs")
    tabs = (
        _dedupe_limited(raw_tabs, _is_valid_dashboard_tab, MAX_DASHBOARD_TABS)
        if isinstance(raw_tabs, list)
        else None
    )
    return {
        "server_favorites": _dedupe_limited(
            data.get("server_favorites"), _is_positive_int, MAX_FAVORITE_IDS
        ),
        "node_favorites": _dedupe_limited(
            data.get("node_favorites"), _is_positive_int, MAX_FAVORITE_IDS
        ),
        "dashboard_tabs": tabs,
    }


def email_chiffrat_speichern(dis_chiffrat: str) -> str:
    """Aus ``DisClient.encrypt`` die Form fuer ``email_encrypted``."""
    from services.dis_client import DisClient

    return EMAIL_PRAEFIX + dis_chiffrat.removeprefix(DisClient.PRAEFIX)


def email_chiffrat_fuer_dis(gespeichert: str) -> str:
    """Aus ``email_encrypted`` die Form, die ``DisClient.decrypt`` liest.

    Altbestand mit ``msm-dis-v1:`` oder ohne Praefix geht unveraendert durch.
    Eine spaetere Fassung (``msm-email-v2:``) ist nicht kaputt, sondern von
    einem neueren Panel: sie meldet sich laut und nicht als falscher Schluessel.
    """
    from services.dis_client import DisClient, DisSidecarError

    if gespeichert.startswith(EMAIL_PRAEFIX):
        return DisClient.PRAEFIX + gespeichert[len(EMAIL_PRAEFIX):]
    if gespeichert.startswith("msm-email-"):
        raise DisSidecarError("E-Mail in unbekannter Fassung")
    return gespeichert


def systembereich_des_benutzers(user: "User") -> str:
    """Was dieses Konto der KI im Systembereich erlaubt — nie mehr als hinterlegt.

    Steht in der Spalte etwas, das diese Fassung des Panels nicht kennt (ein
    Downgrade auf eine aeltere Version, ein direkter Datenbankzugriff, ein
    Tippfehler in einer kuenftigen Migration), faellt die Antwort auf
    `SYSTEMBEREICH_STANDARD` zurueck und nicht auf den hoechsten Wert. Ein
    eingefrorener Wert darf nie mehr freigeben als der Betreiber gewaehlt hat —
    dieselbe Richtung wie bei den Rollenlimits und beim Autonomiezustand.

    ``getattr`` statt direktem Zugriff wie in `ai_lage.zone_des_benutzers`: die
    Testdoubles der Werkzeugschicht sind keine echten ORM-Zeilen, und eine
    fehlende Spalte darf dort keinen AttributeError werfen, sondern muss zur
    engeren Antwort fuehren.
    """
    wert = (getattr(user, "ai_desktop_systembereich", None) or "").strip()
    if wert in SYSTEMBEREICHE:
        return wert
    return SYSTEMBEREICH_STANDARD


def ai_style_preset_des_benutzers(user: "User | None") -> str:
    """Liefert das gespeicherte Stil-Preset des Kontos oder sicher ``singra``."""
    if user is None:
        return AI_STYLE_PRESET_STANDARD
    wert = (getattr(user, "ai_style_preset", None) or "").strip()
    if wert in AI_STYLE_PRESETS:
        return wert
    return AI_STYLE_PRESET_STANDARD


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "ai_desktop_systembereich IN ("
            + ", ".join(f"'{bereich}'" for bereich in SYSTEMBEREICHE)
            + ")",
            name="ck_users_ai_desktop_systembereich",
        ),
        CheckConstraint(
            "ai_style_preset IN ("
            + ", ".join(f"'{preset}'" for preset in AI_STYLE_PRESETS)
            + ")",
            name="ck_users_ai_style_preset",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    # Hat der Mensch den Namen selbst gewaehlt? False bei Social Login und
    # Hoster-Shop: dort vergibt das Panel einen vorlaeufigen Namen, und das
    # Frontend fragt einmal nach dem richtigen (PATCH /api/auth/me/username).
    username_gewaehlt: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )

    # E-Mail: verschluesselt mit DIS (AES-256-GCM, AAD msm:user:email),
    # gespeichert als ``msm-email-v1:...`` (siehe EMAIL_PRAEFIX).
    # email_hash (SHA-256 mit Pepper) fuer SQL-Lookup (WHERE email_hash = ?).
    # Die alte Klartext-Spalte "email" ist seit 20260928_03 weg.
    email_encrypted: Mapped[str | None] = mapped_column(String(4096), nullable=True)
    email_hash: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)

    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    # Hat der Benutzer ein echtes, nutzbares Passwort gesetzt?
    # False bei Konten, die ausschließlich über OAuth / Social Login registriert wurden.
    has_password: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )

    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Globale Rolle (Phase 3 RBAC). NULL fuer Owner-Bootstrap akzeptabel, da is_owner alles bypassed.
    role_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("roles.id", ondelete="SET NULL"), nullable=True, index=True
    )

    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)

    # Das TOTP-Geheimnis, das gilt. Steht hier eines, ist die Authenticator-App aktiv.
    two_factor_secret_encrypted: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Ein Geheimnis in Einrichtung (`/2fa/setup`). Es oeffnet nichts, bis
    # `/2fa/enable` einen Code dazu sieht und es nach oben verschiebt.
    two_factor_secret_pending_encrypted: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Schreibt nur `passkey_service.faktoren_nachziehen`: an, solange ein
    # Faktor aktiv ist (TOTP oder mindestens ein Passkey).
    two_factor_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Mit welchem Faktor zuletzt angemeldet ("totp"/"passkey"). Der Login
    # fragt diesen zuerst.
    two_factor_last_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # 30-s-Schritt des zuletzt angenommenen App-Codes. Ein Code gilt nur, wenn
    # sein Schritt danach liegt; belegt wird per bedingtem UPDATE
    # (`AuthService.verify_totp`). Bis 5.0.1 galt ein Code 90 s lang beliebig oft.
    two_factor_totp_last_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # Fingerabdruck des Notiz- und Kalenderschluessels, der fuer alle Geraete
    # dieses Kontos gilt (`abdruckVon` im Frontend). Nie der Schluessel selbst:
    # der Server entscheidet damit nur, welcher gewinnt, lesen kann er nichts.
    # Bis 30.09.2026 behielt jedes Geraet seinen eigenen.
    notes_key_abdruck: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Wer ihn gesetzt hat, als wievielten Stand, und dessen Unterschrift
    # (`notes_service.kontoschluessel_daten`). Die Geraete glauben dem Abdruck
    # nur mit dieser Unterschrift eines vertrauten eigenen Geraets. Der Stand
    # waechst nur: eine alte Unterschrift passt auf keinen spaeteren.
    notes_key_stand: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes_key_geraet: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes_key_signatur: Mapped[str | None] = mapped_column(String(128), nullable=True)
    notes_key_envelope: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes_key_envelope_device: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes_key_envelope_sig: Mapped[str | None] = mapped_column(Text, nullable=True)

    email_notifications: Mapped[bool] = mapped_column(Boolean, default=True)
    # Meldungen der KI im Panel — getrennt von den E-Mails, weil es zwei
    # verschiedene Dinge sind: die KI verschickt keine E-Mails, und wer keine
    # Post will, will deswegen nicht auch keine Hinweise mehr sehen, dass ein
    # laufender Auftrag auf seine Bestaetigung wartet.
    ai_notifications: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False,
                                                  server_default=true())
    # Geräte-Benachrichtigungen (Pop-ups auf Windows und Android).
    device_notifications: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False,
                                                      server_default=true())
    # IANA-Zeitzone des Benutzers (z. B. 'Europe/Berlin').
    # Einzige kanonische Zeitzonen-Quelle für Lageblock, Chat-Zeitstempel und Aufgaben.
    time_zone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Ausschließlich eine Einwilligung. Eine konkrete Position gehört nie in
    # das Konto; sie darf nur für die aktuelle Ortsanfrage im Speicher leben.
    location_sharing_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, server_default=false(),
    )

    # Vom Benutzer gewählter KI-Zugang — für Chat **und** Sprachmodus. Die Wahl
    # folgt dem Konto, nicht dem Browser: localStorage gehört der Herkunft, und
    # die Desktop-App (tauri.localhost) lief vor diesem Feld still auf dem
    # erstbesten Zugang — ein anderes (womöglich langsameres) Modell, als der
    # Benutzer im Panel gewählt hatte. NULL heißt: keine Wahl getroffen, es
    # gilt die bisherige Reihenfolge. SET NULL: ein gelöschter Zugang nimmt
    # nur die Wahl mit, nie das Konto.
    ai_provider_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("ai_providers.id", ondelete="SET NULL"), nullable=True
    )

    # Wie weit die KI auf dem Rechner dieses Benutzers aus dem freigegebenen
    # Ordner heraus darf (`SYSTEMBEREICHE` oben). Die Einstellung haengt am
    # Konto und nicht am Rechner: derselbe Mensch sitzt abends an einem anderen
    # Geraet, und was er der KI ueber seine Systemordner erlaubt, ist eine
    # Aussage ueber ihn, nicht ueber die Maschine.
    #
    # ``NOT NULL`` mit ``server_default``: es gibt keinen Zustand "nicht
    # eingestellt". Ein ``NULL`` muesste an jeder Lesestelle erneut gedeutet
    # werden, und die erste Stelle, die es als "darf alles" liest, hat die
    # Einstellung dann ausgehebelt.
    ai_desktop_systembereich: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=SYSTEMBEREICH_STANDARD,
        server_default=SYSTEMBEREICH_STANDARD,
    )
    ai_style_preset: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=AI_STYLE_PRESET_STANDARD,
        server_default=AI_STYLE_PRESET_STANDARD,
    )
    ai_custom_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)

    password_reset_token: Mapped[str | None] = mapped_column(String(255), nullable=True)
    password_reset_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # 3-Stufen Privatsphäre: "private" | "friends" | "public"
    social_privacy: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="friends",
        server_default="friends",
    )
    # Bereichsbezogene Sichtbarkeit für das öffentliche Profil (für Fremde/Freunde).
    # Der Kontoinhaber sieht sein eigenes Profil immer vollständig.
    social_show_info: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    social_show_activity: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    social_show_achievements: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    social_show_passes: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    # Der E2EE-Schlüssel hängt am Gerät, nicht am Konto: siehe
    # `models/user_e2ee_device.py`. Ein Kontoschlüssel stand dem Double Ratchet
    # im Weg — zwei Geräte mit demselben privaten Schlüssel entschlüsseln
    # dieselbe Nachricht und driften auseinander.

    avatar_url: Mapped[str | None] = mapped_column(String(512), nullable=True)

    equipped_frame_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "cosmetic_items.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_users_equipped_frame_id",
        ),
        nullable=True,
    )
    equipped_banner_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "cosmetic_items.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_users_equipped_banner_id",
        ),
        nullable=True,
    )
    equipped_background_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "cosmetic_items.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_users_equipped_background_id",
        ),
        nullable=True,
    )

    # Kompakte geraeteuebergreifende UI-Vorlieben (Server-/Node-Favoriten-IDs und
    # angepinnte Dashboard-Reiter). Enthaelt ausschliesslich IDs/Routen-Schluessel.
    ui_preferences_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    role: Mapped["Role | None"] = relationship("Role", back_populates="users")
    role_assignments: Mapped[list["UserRole"]] = relationship(
        "UserRole",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    server_permissions: Mapped[list["ServerPermission"]] = relationship(
        "ServerPermission",
        foreign_keys="ServerPermission.user_id",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship("RefreshToken", back_populates="user", cascade="all, delete-orphan")
    backup_codes: Mapped[list["BackupCode"]] = relationship("BackupCode", back_populates="user", cascade="all, delete-orphan")
    passkeys: Mapped[list["UserPasskey"]] = relationship(
        "UserPasskey", back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def ui_preferences(self) -> dict[str, Any] | None:
        if not self.ui_preferences_json:
            return None
        try:
            return normalize_ui_preferences(json.loads(self.ui_preferences_json))
        except (ValueError, TypeError):
            return None

    @property
    def two_factor_totp_aktiv(self) -> bool:
        return bool(self.two_factor_secret_encrypted)

    @property
    def two_factor_methods(self) -> list[str]:
        """Die aktiven zweiten Faktoren, ``"passkey"`` vor ``"totp"``.

        Bis 29.09.2026 hatte ein Konto genau einen (`two_factor_method`): wer
        einen Passkey anlegte, verlor die Authenticator-App, und ein Passkey
        nur auf dem PC liess am neuen Handy nur den Backup-Code.
        """
        if not self.two_factor_enabled:
            return []
        methoden = ["passkey"] if self.passkeys else []
        if self.two_factor_totp_aktiv:
            methoden.append("totp")
        return methoden

    @property
    def role_ids(self) -> list[int]:
        """Liefert alle Rollen-IDs inklusive der kompatiblen Legacy-Primärrolle."""
        assigned = {assignment.role_id for assignment in self.role_assignments}
        if self.role_id is not None:
            assigned.add(self.role_id)
        return sorted(assigned)

    def _resolved_cosmetic_urls(self) -> dict[str, str | None]:
        key = (
            self.equipped_frame_id,
            self.equipped_banner_id,
            self.equipped_background_id,
        )
        cached = self.__dict__.get("_resolved_cosmetics_pair")
        if cached is not None and cached[0] == key:
            return cached[1]
        if key == (None, None, None):
            urls = {
                "avatar_frame_url": None,
                "profile_banner_url": None,
                "profile_background_url": None,
            }
            self.__dict__["_resolved_cosmetics_pair"] = (key, urls)
            return urls
        from sqlalchemy.orm import object_session

        sess = object_session(self)
        if sess is None:
            return {
                "avatar_frame_url": None,
                "profile_banner_url": None,
                "profile_background_url": None,
            }
        from services import cosmetic_service

        urls = cosmetic_service.resolve_user_cosmetic_urls(sess, self)
        self.__dict__["_resolved_cosmetics_pair"] = (key, urls)
        return urls

    @property
    def avatar_frame_url(self) -> str | None:
        return self._resolved_cosmetic_urls()["avatar_frame_url"]

    @property
    def profile_banner_url(self) -> str | None:
        return self._resolved_cosmetic_urls()["profile_banner_url"]

    @property
    def profile_background_url(self) -> str | None:
        return self._resolved_cosmetic_urls()["profile_background_url"]

    # ── E-Mail Property (transparente DIS-Ver-/Entschluesselung) ──

    @staticmethod
    def _email_hash(email: str) -> str:
        """SHA-256(email + pepper) fuer SQL-Lookup. Pepper = settings.secret_key."""
        from config import settings
        return hashlib.sha256((email + settings.secret_key).encode()).hexdigest()

    @property
    def email(self) -> str | None:
        cached = getattr(self, "_predecrypted_email_pair", None)
        if cached is not None and cached[0] == self.email_encrypted:
            return cached[1]
        if self.email_encrypted:
            from services.dis_client import DisClient
            return DisClient.decrypt(email_chiffrat_fuer_dis(self.email_encrypted), aad="msm:user:email")
        if self.email_hash:
            # Pruefwert ohne Chiffrat: die Adresse ist verloren, nicht leer.
            from services.dis_client import DisDecryptionError
            raise DisDecryptionError("Inconsistent database state: email_encrypted is missing but email_hash is set.")
        return None

    @email.setter
    def email(self, value: str | None) -> None:
        if value:
            from services.dis_client import DisClient
            self.email_encrypted = email_chiffrat_speichern(DisClient.encrypt(value, aad="msm:user:email"))
            self.email_hash = self._email_hash(value)
            self._predecrypted_email_pair = (self.email_encrypted, value)
        else:
            self.email_encrypted = None
            self.email_hash = None
            self._predecrypted_email_pair = None
