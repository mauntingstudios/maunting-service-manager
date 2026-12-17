import secrets
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from database import SessionLocal
from models import PanelSetting
from models.login_challenge import LoginChallenge, hash_challenge_token

#: Zweck des Einmal-Nachweises zur Localhost-Freigabe (Befund 46).
LOCALHOST_FREIGABE_ZWECK = "localhost_freigabe"
#: Wie lange der Bestätigungs-Link gilt (Muster: Passwort-Link).
LOCALHOST_FREIGABE_STUNDEN = 1


class PanelSettingsService:
    """Panel-Einstellungen aus der Datenbank mit In-Memory-Cache.

    DB-Werte haben Vorrang vor Umgebungsvariablen.
    """

    _cache: dict[str, str] = {}
    _cache_loaded: bool = False
    _cache_version: str | None = None
    _last_remote_check: float = 0.0
    _REMOTE_VERSION_CHECK_INTERVAL_S: float = 5.0

    @classmethod
    def _remote_version(cls) -> str | None:
        from services import redis_backplane

        client = redis_backplane.get_sync_redis()
        if client is None:
            return None
        try:
            val = client.get("msm:panel_settings:version")
            return str(val) if val is not None else "0"
        except Exception:
            return None

    @classmethod
    def _bump_remote_version(cls) -> None:
        from services import redis_backplane

        client = redis_backplane.get_sync_redis()
        if client is None:
            return
        try:
            ver = client.incr("msm:panel_settings:version")
            cls._cache_version = str(ver)
            redis_backplane.publish_sync(
                redis_backplane.CHANNEL_SETTINGS_INVALIDATE,
                {"version": str(ver)},
            )
        except Exception:
            pass

    @classmethod
    def _load_cache(cls, db: Session | None = None) -> None:
        now = time.monotonic()
        if cls._cache_loaded and (now - cls._last_remote_check) < cls._REMOTE_VERSION_CHECK_INTERVAL_S:
            return
        remote_ver = cls._remote_version()
        cls._last_remote_check = now
        if cls._cache_loaded:
            if remote_ver is None or remote_ver == cls._cache_version:
                return
            cls._cache.clear()
            cls._cache_loaded = False
        if db is not None:
            for row in db.query(PanelSetting).all():
                cls._cache[row.key] = row.value
            cls._cache_loaded = True
            cls._cache_version = remote_ver
            cls._last_remote_check = time.monotonic()
            return
        db_session = SessionLocal()
        try:
            for row in db_session.query(PanelSetting).all():
                cls._cache[row.key] = row.value
            cls._cache_loaded = True
            cls._cache_version = remote_ver
            cls._last_remote_check = time.monotonic()
        finally:
            db_session.close()

    @classmethod
    def get(cls, key: str, default: str = "", db: Session | None = None) -> str:
        cls._load_cache(db)
        return cls._cache.get(key, default)

    @classmethod
    def set_many(
        cls,
        updates: dict[str, str],
        db: Session | None = None,
        *,
        bump_remote: bool = True,
    ) -> None:
        """Schreibt mehrere Panel-Einstellungen in genau einem Batch-SELECT.

        Wird ``db`` übergeben, überlässt die Methode ``db.commit()`` dem
        Aufrufer (z. B. zusammen mit dem Audit-Log in einer Transaktion).
        """
        if not updates:
            return
        keys = list(updates.keys())
        own_session = db is None
        target_db = SessionLocal() if own_session else db
        try:
            existing_rows = (
                target_db.query(PanelSetting)
                .filter(PanelSetting.key.in_(keys))
                .all()
            )
            by_key = {row.key: row for row in existing_rows}
            for key, value in updates.items():
                cls._cache[key] = value
                row = by_key.get(key)
                if row is not None:
                    row.value = value
                else:
                    target_db.add(PanelSetting(key=key, value=value))
            if own_session:
                target_db.commit()
            if bump_remote:
                cls._bump_remote_version()
        finally:
            if own_session:
                target_db.close()

    @classmethod
    def set(cls, key: str, value: str, db: Session | None = None) -> None:
        cls._cache[key] = value
        if db is not None:
            row = db.query(PanelSetting).filter_by(key=key).first()
            if row:
                row.value = value
            else:
                db.add(PanelSetting(key=key, value=value))
            cls._bump_remote_version()
            return
        db_session = SessionLocal()
        try:
            row = db_session.query(PanelSetting).filter_by(key=key).first()
            if row:
                row.value = value
            else:
                db_session.add(PanelSetting(key=key, value=value))
            db_session.commit()
            cls._bump_remote_version()
        finally:
            db_session.close()

    @classmethod
    def get_all(cls, db: Session | None = None) -> dict[str, str]:
        cls._load_cache(db)
        return dict(cls._cache)

    @classmethod
    def delete(cls, key: str, db: Session | None = None) -> None:
        cls._cache.pop(key, None)
        if db is not None:
            row = db.query(PanelSetting).filter_by(key=key).first()
            if row:
                db.delete(row)
            cls._bump_remote_version()
            return
        db_session = SessionLocal()
        try:
            row = db_session.query(PanelSetting).filter_by(key=key).first()
            if row:
                db_session.delete(row)
                db_session.commit()
            cls._bump_remote_version()
        finally:
            db_session.close()

    @classmethod
    def invalidate_cache(cls) -> None:
        cls._cache_loaded = False
        cls._cache_version = None
        cls._last_remote_check = 0.0
        cls._cache.clear()

    # ── Localhost-Freigabe per Einmal-Link (Befund 46) ─────────────────────

    @classmethod
    def localhost_freigabe_anfordern(cls, db: Session, user_id: int) -> str:
        """Legt einen Einmal-Nachweis an und gibt den Klartext-Token zurück.

        Der Token reist nur per E-Mail; gespeichert wird nur der Hash.
        Committet selbst, damit der Link auch dann gilt, wenn der Aufrufer
        danach mit 403 abbricht.
        """
        token = secrets.token_urlsafe(32)
        db.add(LoginChallenge(
            token_hash=hash_challenge_token(token),
            purpose=LOCALHOST_FREIGABE_ZWECK,
            user_id=user_id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=LOCALHOST_FREIGABE_STUNDEN),
        ))
        db.commit()
        return token

    @classmethod
    def localhost_freigabe_bestaetigen(cls, db: Session, user_id: int, token: str) -> bool:
        """Verbraucht den Einmal-Nachweis und schaltet die Freigabe ein.

        Genau einmal: ein bedingtes UPDATE belegt den Nachweis, ein zweiter
        Aufruf mit demselben Link findet ihn schon verbraucht. Bei Erfolg
        steht der Schalter und der Audit-Eintrag in derselben Transaktion.
        """
        from services import audit_service

        treffer = (
            db.query(LoginChallenge)
            .filter(
                LoginChallenge.token_hash == hash_challenge_token(token),
                LoginChallenge.purpose == LOCALHOST_FREIGABE_ZWECK,
                LoginChallenge.user_id == user_id,
            )
            .first()
        )
        if treffer is None:
            return False
        jetzt = datetime.now(timezone.utc)
        abgelaufen = treffer.expires_at
        if abgelaufen.tzinfo is None:
            abgelaufen = abgelaufen.replace(tzinfo=timezone.utc)
        if abgelaufen <= jetzt:
            return False
        belegt = (
            db.query(LoginChallenge)
            .filter(LoginChallenge.id == treffer.id, LoginChallenge.consumed_at.is_(None))
            .update({"consumed_at": jetzt}, synchronize_session=False)
        )
        if not belegt:
            return False
        cls.set("allow_localhost_connections", "true", db=db)
        audit_service.record_privileged_action(
            db,
            user_id=user_id,
            action="panel.settings.localhost.confirm",
            target_type="setting",
            target_id="allow_localhost_connections",
            details={"via": "email-link"},
            commit=True,
        )
        return True


def docs_enabled(db: Session | None = None) -> bool:
    """Ob das Dokumente-Modul eingeschaltet ist — die einzige Wahrheit.

    Alle Vergleichsstellen nutzen sie, damit "an" ueberall dasselbe heisst:
    Vorgabe an, nur der gespeicherte Wert "false" schaltet ab (Befund 18).
    """
    return PanelSettingsService.get("docs_enabled", "true", db=db) != "false"


def passes_enabled(db: Session | None = None) -> bool:
    """Ob das modulare Pass-System aktiviert ist (Standard: an)."""
    return PanelSettingsService.get("passes_enabled", "true", db=db) != "false"


def monitoring_operator_enabled(db: Session | None = None) -> bool:
    """Ob Betreiber-Monitoring, Betreiber-Statusseite, -Wartungen und -Alarme laufen (Standard: an)."""
    return PanelSettingsService.get("monitoring_operator_enabled", "true", db=db) != "false"


def monitoring_customer_enabled(db: Session | None = None) -> bool:
    """Ob Kunden-Monitoring, Kunden-Statusseiten und Kunden-Alarme laufen (Standard: an).

    Unabhaengig vom Betreiberschalter: ist nur dieser aus, laufen Betreiber-
    Statusseite und -Monitoring unveraendert weiter; Kunden-Statusseiten
    antworten spaeter mit 404.
    """
    return PanelSettingsService.get("monitoring_customer_enabled", "true", db=db) != "false"


def monitoring_status_auto_subdomain_enabled(db: Session | None = None) -> bool:
    """Ob Wildcard-DNS/TLS der Status-Zone eingerichtet und erreichbar sind (Standard: aus)."""
    return (
        PanelSettingsService.get(
            "monitoring_status_auto_subdomain_enabled", "false", db=db
        )
        or ""
    ).strip().lower() == "true"


#: Aufbewahrungsfristen in Tagen (Panel-Einstellungen, Defaults = Best Practice).
MONITORING_RETENTION_DEFAULTS: dict[str, int] = {
    "monitoring_probe_retention_days": 7,
    "monitoring_hourly_retention_days": 90,
    "monitoring_daily_retention_days": 365,
}
MONITORING_RETENTION_MAX_DAYS = 3650


def _parse_retention_days(raw: str | None, default: int) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if value < 1 or value > MONITORING_RETENTION_MAX_DAYS:
        return default
    return value


def monitoring_retention_days(db: Session | None = None) -> dict[str, int]:
    """Aufbewahrungsfristen fuer Rohproben, Stunden- und Tages-Verdichtungen."""
    all_db = PanelSettingsService.get_all(db=db)
    return {
        key: _parse_retention_days(all_db.get(key), default)
        for key, default in MONITORING_RETENTION_DEFAULTS.items()
    }


def validate_monitoring_retention_days(key: str, value: object) -> str:
    """Prueft eine Aufbewahrungsfrist (1..3650 Tage) und gibt den Wert als Text zurueck."""
    default = MONITORING_RETENTION_DEFAULTS.get(key)
    if default is None:
        raise ValueError(f"Unbekannte Aufbewahrungsfrist: {key}")
    if isinstance(value, bool):
        raise ValueError("Aufbewahrungsfrist muss eine ganze Zahl in Tagen sein")
    try:
        days = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Aufbewahrungsfrist muss eine ganze Zahl in Tagen sein") from exc
    if days < 1 or days > MONITORING_RETENTION_MAX_DAYS:
        raise ValueError(
            f"Aufbewahrungsfrist muss zwischen 1 und {MONITORING_RETENTION_MAX_DAYS} Tagen liegen"
        )
    return str(days)


#: Schwellenwerte und Cooldown der Alarm-Pipeline (Phase 4.4, Einstellungen mit Defaults).
MONITORING_ALERT_DEFAULTS: dict[str, int] = {
    "monitoring_alert_failure_threshold": 3,
    "monitoring_alert_recovery_threshold": 2,
    "monitoring_alert_cooldown_seconds": 300,
}
MONITORING_ALERT_MAX_THRESHOLD = 100
MONITORING_ALERT_MAX_COOLDOWN_SECONDS = 86400


def _parse_alert_int(raw: str | None, default: int, *, low: int, high: int) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if value < low or value > high:
        return default
    return value


def monitoring_alert_settings(db: Session | None = None) -> dict[str, int]:
    """Globale Alarm-Schwellenwerte samt Cooldown (Defaults: 3 / 2 / 300 s)."""
    all_db = PanelSettingsService.get_all(db=db)
    return {
        "monitoring_alert_failure_threshold": _parse_alert_int(
            all_db.get("monitoring_alert_failure_threshold"),
            MONITORING_ALERT_DEFAULTS["monitoring_alert_failure_threshold"],
            low=1,
            high=MONITORING_ALERT_MAX_THRESHOLD,
        ),
        "monitoring_alert_recovery_threshold": _parse_alert_int(
            all_db.get("monitoring_alert_recovery_threshold"),
            MONITORING_ALERT_DEFAULTS["monitoring_alert_recovery_threshold"],
            low=1,
            high=MONITORING_ALERT_MAX_THRESHOLD,
        ),
        "monitoring_alert_cooldown_seconds": _parse_alert_int(
            all_db.get("monitoring_alert_cooldown_seconds"),
            MONITORING_ALERT_DEFAULTS["monitoring_alert_cooldown_seconds"],
            low=0,
            high=MONITORING_ALERT_MAX_COOLDOWN_SECONDS,
        ),
    }


def monitoring_alert_cooldown_seconds(db: Session | None = None) -> int:
    return monitoring_alert_settings(db=db)["monitoring_alert_cooldown_seconds"]


def monitoring_maintenance_notifications_enabled(db: Session | None = None) -> bool:
    """Ob Wartungsbeginn/-ende einmalig gemeldet werden (Standard: an)."""
    return (
        PanelSettingsService.get(
            "monitoring_maintenance_notifications_enabled", "true", db=db
        )
        != "false"
    )


def validate_monitoring_alert_setting(key: str, value: object) -> str:
    """Prueft Schwellenwert/Cooldown und gibt den Wert als Text zurueck."""
    default = MONITORING_ALERT_DEFAULTS.get(key)
    if default is None:
        raise ValueError(f"Unbekannte Alarm-Einstellung: {key}")
    if isinstance(value, bool):
        raise ValueError("Alarm-Einstellung muss eine ganze Zahl sein")
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Alarm-Einstellung muss eine ganze Zahl sein") from exc
    if key == "monitoring_alert_cooldown_seconds":
        if parsed < 0 or parsed > MONITORING_ALERT_MAX_COOLDOWN_SECONDS:
            raise ValueError(
                f"Cooldown muss zwischen 0 und {MONITORING_ALERT_MAX_COOLDOWN_SECONDS} Sekunden liegen"
            )
    elif parsed < 1 or parsed > MONITORING_ALERT_MAX_THRESHOLD:
        raise ValueError(
            f"Schwellenwert muss zwischen 1 und {MONITORING_ALERT_MAX_THRESHOLD} liegen"
        )
    return str(parsed)


class PanelEncryptedKeySetting:
    """Gemeinsame Verwaltung DIS-verschlüsselter Panel-API-Keys mit ENV-Fallback.

    Ersetzt identische Kopien in `steam_api_key_service`,
    `curseforge_api_key_service` und `cloudflare_api_key_service`.
    """

    def __init__(
        self,
        *,
        enc_key: str,
        legacy_key: str,
        aad: str,
        settings_attr: str,
        env_vars: tuple[str, ...],
    ) -> None:
        self.enc_key = enc_key
        self.legacy_key = legacy_key
        self.aad = aad
        self.settings_attr = settings_attr
        self.env_vars = env_vars

    def env_key(self) -> str:
        import os
        from config import settings

        direct = (getattr(settings, self.settings_attr, "") or "").strip()
        if direct:
            return direct
        for var in self.env_vars:
            val = os.getenv(var, "").strip()
            if val:
                return val
        return ""

    def panel_key(self) -> str:
        from services.auth_service import AuthService

        enc = PanelSettingsService.get(self.enc_key, "")
        if enc:
            try:
                dec = AuthService.decrypt_secret(enc, aad=self.aad).strip()
                if dec:
                    return dec
            except Exception:
                pass
        return PanelSettingsService.get(self.legacy_key, "").strip()

    def resolve_key(self) -> str:
        return self.panel_key() or self.env_key()

    def current_source(self) -> str:
        if self.panel_key():
            return "panel"
        if self.env_key():
            return "env"
        return "none"

    def status(self) -> dict[str, str | bool]:
        key = self.resolve_key()
        return {"configured": bool(key), "source": self.current_source()}

    def set_panel_key(self, key: str) -> None:
        from services.auth_service import AuthService

        clean = (key or "").strip()
        if not clean:
            self.clear_panel_key()
            return
        enc = AuthService.encrypt_secret(clean, aad=self.aad)
        PanelSettingsService.set(self.enc_key, enc)
        PanelSettingsService.set(self.legacy_key, "")

    def clear_panel_key(self) -> None:
        PanelSettingsService.set(self.enc_key, "")
        PanelSettingsService.set(self.legacy_key, "")


