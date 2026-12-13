"""Service zur Verwaltung und Interaktion mit verknüpften und nativen Benutzer-Kalendern.

Unterstützt native MSM-Kalender (in der internen Datenbank) sowie CalDAV
(Nextcloud, iCloud, Mailbox.org, ownCloud) und Google/Microsoft Calendar.

Sicherheitsinvariante:
  - Schreibende Aktionen (Erstellen, Ändern, Löschen) erfordern immer ein autorisiertes
    und HMAC-bestätigtes Proposal bzw. autorisierte REST-Endpunkte.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hmac
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import threading
import time
from typing import Any
import urllib.parse
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, defer, noload

from models.calendar_event import CalendarEvent
from models.dis_text import gebuendelt_entschluesseln
from models.user import User
from models.user_calendar import UserCalendar
from services.dis_client import DisClient, DisDecryptionError
from services.ai_custom_ssrf import PinnedSyncTransport
from services.email_service import EmailService
from services.kalender_serie import (
    LEERE_SERIE,
    LEERES_DOKUMENT,
    Serie,
    SerienRegelFehler,
    ausbreiten,
    regel_lesen,
    regel_schreiben,
    serie_lesen,
    zeitzone_von,
)
from services import permission_service, team_service
from services.ai_latency_metrics import measure
from services.sync_event_service import SyncEventService

_log = logging.getLogger("msm.calendar")

# Dedup-Speicher für gesendete Terminerinnerungen (im Speicher je Server-Lauf)
_sent_reminder_keys: set[str] = set()
# Seit die Schluessel das Vorkommen tragen, waechst die Menge mit jeder Serie
# weiter statt sich auf die Zahl der Termine einzupendeln. Bei 20.000 wird
# geleert: ein doppelt verschickter Hinweis ist ein kleiner Schaden, ein
# unbegrenzt wachsender Prozessspeicher ein grosser.
_MAX_DEDUP_SCHLUESSEL = 20_000
_CALDAV_CACHE_TTL_SECONDS = 10.0
_caldav_cache: dict[tuple[int, int, str | None, str | None], tuple[float, list[dict[str, Any]]]] = {}
_caldav_cache_lock = threading.Lock()
_caldav_client: httpx.Client | None = None
_caldav_client_lock = threading.Lock()


class CalendarConflictError(Exception):
    """Wird geworfen, wenn expected_updated_at nicht mit dem Terminstand uebereinstimmt."""


_CALDAV_UNCONDITIONAL_BLOCKED_NETS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
    ipaddress.ip_network("fd00:ec2::/112"),
)

_CALDAV_PRIVATE_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fc00::/7"),
)


def _check_caldav_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, allow_private: bool) -> None:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    for net in _CALDAV_UNCONDITIONAL_BLOCKED_NETS:
        if ip_obj in net:
            raise ValueError("CalDAV-URL verweist auf eine blockierte Netzwerkadresse.")
    if not allow_private:
        for net in _CALDAV_PRIVATE_NETS:
            if ip_obj in net:
                raise ValueError("CalDAV-URL verweist auf ein internes oder privates Netzwerk.")


def validate_caldav_url(url: str) -> str:
    """Prüft CalDAV-URLs auf zulässige Schemata und schützt vor SSRF auf Loopback/Metadata/Privatnetze."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Keine gültige CalDAV-URL angegeben.")
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("CalDAV-URL muss mit http:// oder https:// beginnen.")
    if parsed.username or parsed.password:
        raise ValueError("CalDAV-URL darf keine eingebetteten Zugangsdaten enthalten.")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("CalDAV-URL enthält keinen gültigen Hostnamen.")
    if (
        hostname in ("localhost", "ip6-localhost", "metadata.google.internal", "metadata.goog")
        or hostname.endswith(".localhost")
    ):
        raise ValueError("CalDAV-URL verweist auf einen blockierten Hostnamen.")

    allow_private = os.getenv("MSM_CALDAV_ALLOW_PRIVATE_ENDPOINTS", "").strip().lower() in ("1", "true", "yes")
    try:
        ip_literal = ipaddress.ip_address(hostname.split("%", 1)[0])
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        _check_caldav_ip(ip_literal, allow_private)
        return cleaned

    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        # Unaufgelöste Hostnamen (z. B. Test-Domains wie calendar.invalid) an HTTP-Client durchreichen
        return cleaned

    for _, _, _, _, sockaddr in infos:
        addr_str = sockaddr[0].split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        _check_caldav_ip(resolved_ip, allow_private)
    return cleaned


def resolve_caldav_target(url: str) -> tuple[str, str, int, str, bool]:
    """Löst eine CalDAV-URL via DNS auf, prüft alle IPs gegen SSRF und liefert ``(url, ip, port, host, is_https)``."""
    cleaned = validate_caldav_url(url)
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    is_https = scheme == "https"
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    port = parsed.port or (443 if is_https else 80)
    allow_private = os.getenv("MSM_CALDAV_ALLOW_PRIVATE_ENDPOINTS", "").strip().lower() in ("1", "true", "yes")

    try:
        ip_literal = ipaddress.ip_address(hostname.split("%", 1)[0])
    except ValueError:
        ip_literal = None
    if ip_literal is not None:
        _check_caldav_ip(ip_literal, allow_private)
        return cleaned, str(ip_literal), port, hostname, is_https

    try:
        infos = socket.getaddrinfo(hostname, port, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"CalDAV-Host '{hostname}' konnte nicht aufgelöst werden.") from exc

    resolved: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    seen: set[str] = set()
    for _, _, _, _, sockaddr in infos:
        addr_str = sockaddr[0].split("%", 1)[0]
        if addr_str in seen:
            continue
        seen.add(addr_str)
        try:
            ip_obj = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        _check_caldav_ip(ip_obj, allow_private)
        resolved.append(ip_obj)
    if not resolved:
        raise ValueError(f"Keine gültige IP-Adresse für CalDAV-Host '{hostname}' gefunden.")
    return cleaned, str(resolved[0]), port, hostname, is_https


def _caldav_http_client() -> httpx.Client:
    """Langlebiger, TLS-prüfender Client für CalDAV-Rundreisen."""
    global _caldav_client
    with _caldav_client_lock:
        if _caldav_client is None:
            _caldav_client = httpx.Client(
                timeout=httpx.Timeout(connect=5.0, read=15.0, write=15.0, pool=5.0),
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=8),
                verify=True,
                follow_redirects=False,
                trust_env=False,
            )
        return _caldav_client


def _caldav_request(
    method: str,
    url: str,
    *,
    client: httpx.Client | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """Führt eine CalDAV-Anfrage aus und pinnt im Live-Betrieb auf die geprüfte Ziel-IP."""
    base_client = client or _caldav_http_client()
    transport = getattr(base_client, "_transport", None)
    if type(transport) is not httpx.HTTPTransport:
        method_lower = method.lower()
        fn = getattr(base_client, method_lower, None)
        if method_lower in ("get", "put", "delete") and callable(fn):
            return fn(url, **kwargs)
        return base_client.request(method, url, **kwargs)

    cleaned, pinned_ip, port, original_host, is_https = resolve_caldav_target(url)
    pinned_transport = PinnedSyncTransport(
        pinned_ip=pinned_ip,
        original_host=original_host,
        port=port,
        is_https=is_https,
        verify=True,
    )
    with httpx.Client(
        transport=pinned_transport,
        timeout=base_client.timeout,
        follow_redirects=False,
        trust_env=False,
    ) as pinned_client:
        return pinned_client.request(method, cleaned, **kwargs)


def shutdown_caldav_client() -> None:
    """Wird beim App-Shutdown aufgerufen; Tests können den Prozesszustand leeren."""
    global _caldav_client
    with _caldav_client_lock:
        if _caldav_client is not None:
            _caldav_client.close()
            _caldav_client = None
    with _caldav_cache_lock:
        _caldav_cache.clear()


def _invalidate_caldav_cache(calendar_id: int) -> None:
    with _caldav_cache_lock:
        for key in list(_caldav_cache):
            if key[1] == calendar_id:
                _caldav_cache.pop(key, None)


def _caldav_time_range(start_date: str | None, end_date: str | None, *, user: User) -> str:
    if not start_date and not end_date:
        return ""
    attrs: list[str] = []
    if start_date:
        attrs.append(f'start="{_parse_datetime(start_date, user=user).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}"')
    if end_date:
        attrs.append(f'end="{_parse_datetime(end_date, user=user).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}"')
    return "      <C:time-range " + " ".join(attrs) + " />\n"


def _default_color_for_type(event_type: str | None) -> str:
    """Liefert die semantische Standardfarbe für einen Termintyp."""
    et = (event_type or "personal").lower().strip()
    if et == "team":
        return "green"
    elif et == "server":
        return "purple"
    elif et == "node":
        return "amber"
    return "blue"


CALENDAR_CIPHERTEXT_PREFIX = "sv-cal-v1:"


def _cal_aad(user_id: int, event_uid: str) -> str:
    return f"msm:cal:{user_id}:{event_uid}"


def _dis_paare(events: list[CalendarEvent], spalten: tuple[str, ...]) -> list[tuple[str, str]]:
    """Chiffrat und AAD der DIS-Felder, fuer `gebuendelt_entschluesseln`."""
    return [
        (roh, _cal_aad(ev.user_id, ev.event_uid))
        for ev in events
        for spalte in spalten
        if (roh := getattr(ev, spalte)) and not roh.startswith(CALENDAR_CIPHERTEXT_PREFIX)
    ]


def _feld_entschluesseln(
    db: Session,
    ev: CalendarEvent,
    spalte: str,
    aad: str,
    klartexte: dict[tuple[str, str], str] | None = None,
) -> str:
    """Ein einzelnes Feld lesen, Altbestand dabei nachziehen.

    Drei Faelle, in dieser Reihenfolge:
      1. E2EE-Ciphertext (`sv-cal-v1:`) — bleibt unangetastet, der Server hat
         den Schluessel nicht und reicht ihn blind an den Client durch.
      2. DIS-Ciphertext — wird entschluesselt.
      3. Klartext aus der Zeit vor der Verschluesselung — wird gelesen **und**
         gleich verschluesselt zurueckgeschrieben.

    `klartexte` haelt vorab gebuendelt Entschluesseltes; was fehlt, geht einzeln.
    """
    roh = getattr(ev, spalte) or ""
    if roh.startswith(CALENDAR_CIPHERTEXT_PREFIX):
        return roh
    if not roh:
        return ""
    try:
        return (klartexte or {}).get((roh, aad)) or DisClient.decrypt(roh, aad=aad)
    except DisDecryptionError:
        setattr(ev, spalte, DisClient.encrypt(roh, aad=aad))
        try:
            db.commit()
            db.refresh(ev)
        except Exception as e:
            _log.warning(
                "Fehler bei Altdaten-Verschluesselung von %s am Termin %s: %s",
                spalte,
                ev.event_uid,
                e,
            )
            db.rollback()
        return roh


def _wiederholung_entschluesseln(
    db: Session, ev: CalendarEvent, klartexte: dict[tuple[str, str], str] | None = None
) -> str:
    """Liest das Wiederholungsdokument und legt es bei Altbestand erst an.

    Anders als Titel oder Ort darf dieses Feld **nie** leer bleiben: eine leere
    Spalte neben lauter gefuellten wuerde verraten, dass diese Zeile keine
    Serie ist — und damit umgekehrt, dass die gefuellten welche sind. Wo noch
    nichts steht, wird deshalb der verschluesselte Satz "keine Wiederholung"
    nachgetragen (Betreiberentscheid 22.09.2026).
    """
    aad = _cal_aad(ev.user_id, ev.event_uid)
    roh = ev.recurrence or ""

    if roh.startswith(CALENDAR_CIPHERTEXT_PREFIX):
        return roh

    if not roh:
        try:
            ev.recurrence = DisClient.encrypt(LEERES_DOKUMENT, aad=aad)
            db.commit()
            db.refresh(ev)
        except Exception as e:
            # Fehlschlag ist nicht schlimm: der naechste Lesevorgang versucht
            # es erneut, und die Antwort stimmt in beiden Faellen.
            _log.warning(
                "Konnte Wiederholungsfeld des Termins %s nicht nachtragen: %s", ev.event_uid, e
            )
            db.rollback()
        return LEERES_DOKUMENT

    try:
        return (klartexte or {}).get((roh, aad)) or DisClient.decrypt(roh, aad=aad)
    except DisDecryptionError:
        # Klartext aus einer aelteren Fassung — lesen und verschluesselt
        # zurueckschreiben, wie bei den uebrigen Feldern.
        try:
            ev.recurrence = DisClient.encrypt(roh, aad=aad)
            db.commit()
            db.refresh(ev)
        except Exception as e:
            _log.warning(
                "Fehler bei Altdaten-Verschluesselung der Wiederholung des Termins %s: %s",
                ev.event_uid,
                e,
            )
            db.rollback()
        return roh


def _dedup_beschneiden() -> None:
    """Haelt den Dedup-Speicher endlich."""
    if len(_sent_reminder_keys) > _MAX_DEDUP_SCHLUESSEL:
        _sent_reminder_keys.clear()


def _anzeigetitel(roh: str | None) -> str:
    """Titel fuer etwas, das der Server verschickt (Mail, Geraetemeldung).

    Bei einem E2EE-Termin steht in `title` der Umschlag `sv-cal-v1:…`, und
    ohne diese Stelle stuende genau das in der Erinnerungsmail. Der Server hat
    den Schluessel nicht und wird ihn nie haben; er kann den Termin nur
    ankuendigen, nicht benennen.
    """
    text = (roh or "").strip()
    if not text or text.startswith(CALENDAR_CIPHERTEXT_PREFIX):
        return "Ein Termin"
    return text


def _anzeigeort(roh: str | None) -> str:
    """Wie `_anzeigetitel`, aber ein unlesbarer Ort entfaellt ersatzlos."""
    text = (roh or "").strip()
    if not text or text.startswith(CALENDAR_CIPHERTEXT_PREFIX):
        return ""
    return text


def _wiederholung_verschluesseln(roh: str | None, aad: str) -> str:
    """Schreibfassung des Wiederholungsfelds.

    `None` und leer heissen "keine Wiederholung" — und werden trotzdem
    gespeichert, nicht weggelassen.
    """
    text = (roh or "").strip()
    if text.startswith(CALENDAR_CIPHERTEXT_PREFIX):
        return text
    if not text:
        text = LEERES_DOKUMENT
    return DisClient.encrypt(text, aad=aad)


def _decrypt_or_migrate_calendar_event(
    db: Session, ev: CalendarEvent, klartexte: dict[tuple[str, str], str] | None = None
) -> tuple[str, str, str]:
    """Entschluesselt title, description und location eines nativen Termins bei Altdaten; E2EE-Ciphertexte bleiben unangetastet."""
    aad = _cal_aad(ev.user_id, ev.event_uid)
    return (
        _feld_entschluesseln(db, ev, "title", aad, klartexte),
        _feld_entschluesseln(db, ev, "description", aad, klartexte),
        _feld_entschluesseln(db, ev, "location", aad, klartexte),
    )


def _user_timezone(user: User | None = None, user_tz: str | None = None) -> timezone | ZoneInfo:
    """Bestimmt die Zeitzone des Benutzers oder UTC als Fallback."""
    tz_str = user_tz or (getattr(user, "time_zone", None) or "").strip()
    if tz_str:
        try:
            return ZoneInfo(tz_str)
        except (ZoneInfoNotFoundError, ValueError, ModuleNotFoundError):
            pass
    return timezone.utc


def _iso_utc(dt: datetime) -> str:
    """Gibt ein ISO-8601-Format mit explizitem Z-Suffix in UTC zurück."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_reminder_time(dt: datetime, user: User | None = None, all_day: bool = False) -> str:
    """Formatiert einen Zeitpunkt für Erinnerungen (E-Mail, Push, Desktop) in der Zeitzone des Benutzers."""
    tz = _user_timezone(user)
    lokal = dt.astimezone(tz)
    if all_day:
        return lokal.strftime("%d.%m.%Y (ganztägig)")
    return lokal.strftime("%d.%m.%Y um %H:%M Uhr")


def _parse_datetime(
    dt_input: str | datetime,
    user: User | None = None,
    user_tz: str | None = None,
) -> datetime:
    """Parst Eingabedaten in ein timezone-aware UTC datetime-Objekt.

    Wenn der Eingabestring KEINE Zeitzoneninformation enthält (z. B. '2026-08-27 12:00'
    oder '2026-08-27T12:00:00'), wird er als Uhrzeit in der Benutzerzeitzone
    (z. B. Europe/Berlin) interpretiert und anschließend sauber nach UTC konvertiert.
    """
    tz = _user_timezone(user, user_tz)

    if isinstance(dt_input, datetime):
        if dt_input.tzinfo is not None:
            return dt_input.astimezone(timezone.utc)
        return dt_input.replace(tzinfo=tz).astimezone(timezone.utc)

    dt_str = str(dt_input).strip()
    # 1. Prüfe auf explizites ISO-Format mit Z oder Offset (+02:00, -05:00)
    try:
        if "Z" in dt_str or "+" in dt_str or re.search(r"-\d\d:\d\d$", dt_str):
            dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                return dt.astimezone(timezone.utc)
            return dt.replace(tzinfo=tz).astimezone(timezone.utc)
    except Exception:
        pass

    # 2. Formate ohne Zeitzone (gelten als lokale Benutzerzeit!)
    for fmt in (
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(dt_str, fmt)
            return dt.replace(tzinfo=tz).astimezone(timezone.utc)
        except Exception:
            continue

    # Fallback ISO-Parsing
    try:
        dt = datetime.fromisoformat(dt_str)
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc)
        return dt.replace(tzinfo=tz).astimezone(timezone.utc)
    except Exception:
        pass

    return datetime.now(timezone.utc)


def _escape_ical_text(text: str | None) -> str:
    """Escaped Sonderzeichen für iCalendar-Textfelder nach RFC 5545."""
    if not text:
        return ""
    return str(text).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


_ICAL_UNESCAPE_RE = re.compile(r"\\([\\;,nN])")


def _unescape_ical_text(text: str | None) -> str:
    """Entfernt RFC-5545-Escaping für iCalendar-Textfelder in einem Durchgang."""
    if not text:
        return ""
    return _ICAL_UNESCAPE_RE.sub(
        lambda m: "\n" if m.group(1) in ("n", "N") else m.group(1),
        str(text),
    )


def _raw_vevent_start_end(
    ical_text: str,
    *,
    user: User,
) -> tuple[str | None, str | None, datetime | None, datetime | None]:
    """Liest die ursprünglichen DTSTART/DTEND-Zeilen und Zeitpunkte eines rohen VEVENT-Blocks."""
    block_m = re.search(r"BEGIN:VEVENT(.*?)END:VEVENT", ical_text, re.DOTALL)
    block = block_m.group(1) if block_m else ical_text
    dtstart_m = re.search(r"^(DTSTART(?:;[^:]+)?:.+)$", block, re.MULTILINE)
    dtend_m = re.search(r"^(DTEND(?:;[^:]+)?:.+)$", block, re.MULTILINE)
    tz = _user_timezone(user)
    tz_name = getattr(user, "time_zone", None)

    def _parse_line(line_match: re.Match[str] | None, tag: str) -> tuple[str | None, datetime | None]:
        if not line_match:
            return None, None
        raw_line = line_match.group(1).strip()
        parts = re.search(rf"^{tag}(;[^:]+)?:(.+)$", raw_line)
        if not parts:
            return raw_line, None
        param, val = parts.group(1), parts.group(2).strip()
        ganztaegig = (
            _ical_parameter(param, "VALUE").upper() == "DATE"
            or re.fullmatch(r"\d{8}", val) is not None
        )
        zone = tz if ganztaegig else zeitzone_von(_ical_zone(param, tz_name))
        return raw_line, _ical_zeit_lesen(val, zone)

    dtstart_line, start_dt = _parse_line(dtstart_m, "DTSTART")
    dtend_line, ende_dt = _parse_line(dtend_m, "DTEND")
    return dtstart_line, dtend_line, start_dt, ende_dt


def _format_ical_date(dt_input: str | datetime, user: User | None = None) -> str:
    """Konvertiert Datums-Strings oder datetime in iCal UTC Format (YYYYMMDDTHHMMSSZ)."""
    dt = _parse_datetime(dt_input, user=user)
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _ical_zeit_lesen(roh: str, tz: timezone | ZoneInfo) -> datetime | None:
    """Liest DTSTART/DTEND/EXDATE im iCal-Kompaktformat.

    `20260314T090000Z` ist UTC, `20260314T090000` gilt als Ortszeit des
    Benutzers, `20260314` als ganzer Tag ab Mitternacht Ortszeit.
    """
    text = (roh or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            return datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        if "T" in text:
            return datetime.strptime(text, "%Y%m%dT%H%M%S").replace(tzinfo=tz).astimezone(timezone.utc)
        return datetime.strptime(text, "%Y%m%d").replace(tzinfo=tz).astimezone(timezone.utc)
    except ValueError:
        return None


def _ical_zeit_schreiben(dt: datetime, ganztaegig: bool, tz: timezone | ZoneInfo) -> str:
    """Ein Zeitpunkt im iCal-Kompaktformat, fuer Export und CalDAV-Schreiben.

    Bei einem ganzen Tag zaehlt das **lokale** Datum. Ueber UTC formatiert
    verliert jede Zone oestlich von Greenwich einen Tag: Berliner Mitternacht
    ist 23:00 UTC des Vortags, und aus `DTSTART;VALUE=DATE:20260314` wuerde
    `20260313` — der Geburtstag saesse einen Tag zu frueh im Kalender.
    """
    if ganztaegig:
        return dt.astimezone(tz).strftime("%Y%m%d")
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _ical_serienzeilen(
    serie: Serie, start_dt: datetime, ganztaegig: bool, tz: timezone | ZoneInfo
) -> list[str]:
    """RRULE und EXDATE eines Serientermins, fuer den Export und fuer CalDAV.

    Die Serie geht als Regel hinaus, nicht als Liste von Vorkommen: das
    empfangende Programm rechnet selbst, und ein Geburtstag ohne Ende braucht
    so keine kuenstliche Grenze.

    Der Ausnahmetag ist ein **lokales** Datum, die Uhrzeit steht am Start.
    Beides muss in der Benutzerzone zusammengesetzt und erst dann nach UTC
    gerechnet werden. Lokales Datum mit UTC-Uhrzeit zu verkleben geht ueber
    die Sommerzeit um eine Stunde daneben, bei Terminen um Mitternacht um
    einen ganzen Tag. Das empfangende Programm findet das Vorkommen dann
    nicht und zeigt den abgesagten Termin trotzdem an.
    """
    if not serie.ist_serie:
        return []
    zeilen = [f"RRULE:{serie.rrule}"]
    start_lokal = start_dt.astimezone(tz)
    for tag in sorted(serie.ausnahmen):
        if ganztaegig:
            zeilen.append(f"EXDATE;VALUE=DATE:{tag.replace('-', '')}")
            continue
        try:
            datum = date.fromisoformat(tag)
        except ValueError:
            continue
        treffer = datetime.combine(datum, start_lokal.time()).replace(tzinfo=tz)
        zeilen.append(f"EXDATE:{treffer.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}")
    return zeilen


def _serie_fuer_caldav(recurrence: str | None) -> Serie:
    """Das Wiederholungsdokument eines Termins, der zum CalDAV-Anbieter geht.

    Bis zum 29.09.2026 fiel es dort einfach weg: eine Serie, die die KI in
    einem angebundenen Kalender anlegte, stand beim Anbieter als ein einziger
    Termin.

    Ein E2EE-Umschlag bleibt ein Einzeltermin, wie im Export: die Regel kann
    der Server nicht lesen. Eine lesbare Regel, die nicht passt, wird dagegen
    abgewiesen statt verworfen, sonst stuende eine Serie unter ihrem Namen
    als Einzeltermin beim Anbieter. Abweichende Einzeltermine kann dieser
    Weg nicht schreiben, auch sie werden abgewiesen.
    """
    text = (recurrence or "").strip()
    if not text or text.startswith(CALENDAR_CIPHERTEXT_PREFIX):
        return LEERE_SERIE
    try:
        roh = json.loads(text)
    except ValueError as e:
        raise SerienRegelFehler("Die Wiederholung ist kein lesbares Dokument.") from e
    if not isinstance(roh, dict):
        raise SerienRegelFehler("Die Wiederholung ist kein lesbares Dokument.")
    if roh.get("rrule"):
        regel_lesen(str(roh["rrule"]))
    serie = serie_lesen(text)
    if serie.abweichungen:
        raise SerienRegelFehler(
            "Abweichende Einzeltermine lassen sich nicht in einen CalDAV-Kalender schreiben."
        )
    return serie


def _ical_parameter(parameter: str | None, name: str) -> str:
    """Der Wert eines Eigenschaftsparameters (``;TZID=Europe/Berlin``) oder ``""``."""
    for teil in (parameter or "").split(";"):
        schluessel, _, wert = teil.partition("=")
        if schluessel.strip().upper() == name:
            return wert.strip().strip('"')
    return ""


def _ical_zone(parameter: str | None, ersatz: str | None) -> str | None:
    """Die Zone einer Zeitangabe: ihre TZID, wenn sie eine IANA-Kennung ist.

    Google und Nextcloud schreiben ``DTSTART;TZID=Europe/Berlin:…``. Bis zum
    05.10.2026 wurde der Parameter verworfen und jede naive Zeit als Ortszeit
    des **Benutzers** gelesen — ein Termin aus einem New Yorker Kalender sass
    damit sechs Stunden daneben. Eine TZID, die keine IANA-Kennung ist (Outlook
    schreibt gern ``W. Europe Standard Time``), faellt auf die Benutzerzone
    zurueck: das ist das bisherige Verhalten, und fuer die meisten dieser
    Kalender auch die richtige Zone.
    """
    kennung = _ical_parameter(parameter, "TZID")
    if kennung:
        try:
            ZoneInfo(kennung)
            return kennung
        except (ZoneInfoNotFoundError, ValueError, ModuleNotFoundError):
            pass
    return ersatz


def _parse_vevents(
    ical_text: str,
    *,
    von: datetime | None = None,
    bis: datetime | None = None,
    tz_name: str | None = None,
) -> list[dict[str, Any]]:
    """Extrahiert VEVENT-Blöcke aus einer iCalendar-Antwort und breitet Serien aus.

    Bis zum 22.09.2026 stand `RRULE` nicht in der Liste der gelesenen Felder.
    Wer seinen Google- oder Nextcloud-Kalender angebunden hatte, sah eine
    jaehrliche Geburtstagsserie deshalb **einmal**, am Ursprungsdatum, und nie
    wieder — kein fehlendes Merkmal, sondern eine stille Falschauskunft.

    Regeln ausserhalb der unterstuetzten Teilmenge (`BYSETPOS` & Co., die
    andere Kalender durchaus schreiben) fallen auf das bisherige Verhalten
    zurueck: ein Vorkommen am Ursprungsdatum. Das ist unvollstaendig, aber es
    erfindet nichts.

    **Ausgegeben wird dieselbe Form wie bei nativen Terminen**
    (`_iso_utc`, dazu ``all_day``). Bis zum 05.10.2026 kamen DTSTART und DTEND
    roh aus der ICS-Datei: ``20261026T090000Z``, eine naive Ortszeit ohne ihre
    TZID oder ``20261026``. Die Kalenderansicht machte daraus mit
    ``new Date(…)`` ein ungueltiges Datum, und Singra bekam Zeitpunkte, die
    `ai_lage.ortszeit_anhaengen` nicht umrechnen konnte. Ein ganzer Tag beginnt
    wie nativ um Mitternacht der Benutzerzone und endet exklusiv um Mitternacht
    des Folgetags; das lokale Datum bleibt dabei erhalten. Was sich nicht
    lesen laesst, bleibt roh stehen, statt erfunden zu werden.
    """
    events: list[dict[str, Any]] = []
    tz = zeitzone_von(tz_name)
    vevent_matches = re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", ical_text, re.DOTALL)

    for block in vevent_matches:
        uid_m = re.search(r"UID:(.+)", block)
        summary_m = re.search(r"SUMMARY:(.+)", block)
        dtstart_m = re.search(r"DTSTART(;[^:]+)?:(.+)", block)
        dtend_m = re.search(r"DTEND(;[^:]+)?:(.+)", block)
        desc_m = re.search(r"DESCRIPTION:(.+)", block)
        loc_m = re.search(r"LOCATION:(.+)", block)
        rrule_m = re.search(r"^RRULE:(.+)$", block, re.MULTILINE)

        start_roh = dtstart_m.group(2).strip() if dtstart_m else ""
        ende_roh = dtend_m.group(2).strip() if dtend_m else ""
        start_parameter = dtstart_m.group(1) if dtstart_m else None
        ganztaegig = (
            _ical_parameter(start_parameter, "VALUE").upper() == "DATE"
            or re.fullmatch(r"\d{8}", start_roh) is not None
        )

        # Die Zone, in der dieser Termin gedacht ist: seine TZID, sonst die
        # des Benutzers. Ein ganzer Tag hat keine — er liegt im lokalen Datum.
        terminzone_name = tz_name if ganztaegig else _ical_zone(start_parameter, tz_name)
        terminzone = zeitzone_von(terminzone_name)
        endzone_name = (
            tz_name if ganztaegig
            else _ical_zone(dtend_m.group(1) if dtend_m else None, terminzone_name)
        )

        start_dt = _ical_zeit_lesen(start_roh, terminzone)
        ende_dt = _ical_zeit_lesen(ende_roh, zeitzone_von(endzone_name))
        if ende_dt is None and start_dt is not None and not ende_roh:
            # RFC 5545: ohne DTEND dauert ein ganzer Tag einen Tag, ein
            # Zeitpunkt keine Zeit.
            ende_dt = (
                (start_dt.astimezone(tz) + timedelta(days=1)).astimezone(timezone.utc)
                if ganztaegig else start_dt
            )

        grund = {
            "event_id": uid_m.group(1).strip() if uid_m else str(uuid.uuid4()),
            "title": _unescape_ical_text(summary_m.group(1).strip()) if summary_m else "Ohne Titel",
            "start": _iso_utc(start_dt) if start_dt is not None else start_roh,
            "end": _iso_utc(ende_dt) if ende_dt is not None else ende_roh,
            "all_day": ganztaegig,
            "description": _unescape_ical_text(desc_m.group(1).strip()) if desc_m else "",
            "location": _unescape_ical_text(loc_m.group(1).strip()) if loc_m else "",
        }

        if not rrule_m or start_dt is None:
            events.append(grund)
            continue

        ende_dt = ende_dt or start_dt

        try:
            regel = regel_lesen(rrule_m.group(1).strip())
        except SerienRegelFehler:
            _log.debug("RRULE ausserhalb der Teilmenge, Termin bleibt einmalig: %s", rrule_m.group(1))
            events.append(grund)
            continue

        # Ausnahmetage im lokalen Datum **der Terminzone** — derselben, in der
        # `ausbreiten` die Vorkommen rechnet. Jede EXDATE-Zeile kann ihre
        # eigene TZID tragen.
        ausnahmen: set[str] = set()
        for parameter, zeile in re.findall(r"^EXDATE(;[^:]+)?:(.+)$", block, re.MULTILINE):
            zeilenzone = zeitzone_von(
                terminzone_name if ganztaegig else _ical_zone(parameter, terminzone_name)
            )
            for stueck in zeile.split(","):
                ausgenommen = _ical_zeit_lesen(stueck, zeilenzone)
                if ausgenommen is not None:
                    ausnahmen.add(ausgenommen.astimezone(terminzone).date().isoformat())

        serie = Serie(rrule=regel_schreiben(regel), ausnahmen=frozenset(ausnahmen))
        for v in ausbreiten(
            serie,
            start_dt,
            ende_dt,
            ganztaegig=ganztaegig,
            zeitzone=terminzone_name,
            fenster_von=von,
            fenster_bis=bis,
        ):
            eintrag = dict(grund)
            eintrag["start"] = _iso_utc(v.start)
            eintrag["end"] = _iso_utc(v.ende)
            eintrag["vorkommen"] = v.schluessel
            eintrag["ist_serie"] = True
            events.append(eintrag)

    return events


class CalendarService:
    validate_caldav_url = staticmethod(validate_caldav_url)

    @staticmethod
    def get_or_create_native_calendar(db: Session, user: User) -> UserCalendar:
        """Stellt sicher, dass ein nativer Standard-Kalender für den Benutzer existiert."""
        native_cal = db.scalar(
            select(UserCalendar).where(
                UserCalendar.user_id == user.id,
                UserCalendar.provider_type == "native",
            )
        )
        if native_cal:
            return native_cal

        has_other_default = db.scalar(
            select(UserCalendar).where(
                UserCalendar.user_id == user.id,
                UserCalendar.is_default == True,  # noqa: E712
            )
        )

        new_cal = UserCalendar(
            user_id=user.id,
            name="Persönlicher Kalender",
            provider_type="native",
            is_default=not bool(has_other_default),
        )
        db.add(new_cal)
        db.commit()
        db.refresh(new_cal)
        return new_cal

    @classmethod
    def get_calendar(cls, db: Session, user: User, calendar_id: int | None = None) -> UserCalendar | None:
        if calendar_id is not None:
            return db.scalar(
                select(UserCalendar).where(
                    UserCalendar.id == calendar_id,
                    UserCalendar.user_id == user.id,
                )
            )
        default_cal = db.scalar(
            select(UserCalendar).where(
                UserCalendar.user_id == user.id,
                UserCalendar.is_default == True,  # noqa: E712
            )
        )
        if default_cal:
            return default_cal

        first_cal = db.scalar(
            select(UserCalendar).where(UserCalendar.user_id == user.id).order_by(UserCalendar.id.asc())
        )
        if first_cal:
            return first_cal

        # Wenn noch kein Kalender existiert, automatisch nativen Standard-Kalender anlegen
        return cls.get_or_create_native_calendar(db, user)

    @staticmethod
    def test_connection(calendar: UserCalendar) -> tuple[bool, str]:
        """Prüft die Erreichbarkeit und Authentifizierung des Kalenders."""
        if calendar.provider_type == "native":
            from services.branding_service import get_effective_short_brand_name

            return True, f"Nativer {get_effective_short_brand_name()}-Kalender aktiv"

        if not calendar.caldav_url:
            return False, "Keine Kalender-URL hinterlegt"

        try:
            target_url = validate_caldav_url(calendar.caldav_url)
        except ValueError as e:
            return False, str(e)

        secret = calendar.get_credentials()
        if not secret:
            return False, "Keine Zugangsdaten hinterlegt"

        try:
            auth = None
            headers = {"Depth": "0"}
            if calendar.provider_type in ("oauth_google", "oauth_microsoft"):
                headers["Authorization"] = f"Bearer {secret}"
            else:
                auth = (calendar.caldav_username or "", secret)

            with measure("calendar", "caldav_connection_test"):
                resp = _caldav_request("PROPFIND", target_url, auth=auth, headers=headers)
                if resp.status_code in (200, 207):
                    return True, "Verbindung zum Kalender erfolgreich"
                return False, f"CalDAV meldet HTTP {resp.status_code}"
        except Exception as e:
            return False, f"Verbindungsfehler: {e}"

    @classmethod
    def get_events(
        cls,
        db: Session,
        user: User,
        calendar_id: int | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        event_type: str | None = None,
        team_id: int | None = None,
        server_id: int | None = None,
        *,
        _vorkommen_fenster: tuple[datetime | None, datetime | None] | None = None,
        _nur_erinnerung: bool = False,
    ) -> list[dict[str, Any]]:
        """Liest Termine aus dem nativen oder CalDAV-Kalender.

        Nativer Kalender berücksichtigt persönliche Termine, Team-Termine des Nutzers,
        Server-Wartungstermine für zugängliche Server und Node-Termine.

        **Serien werden hier nicht ausgebreitet.** Geliefert wird der Termin
        selbst, mitsamt seinem Feld `recurrence`; die einzelnen Vorkommen
        rechnet der Client aus. Das ist kein Versehen, sondern die einzige
        Stelle, an der beides zusammenpasst: der Server kann die Regel eines
        E2EE-Termins nicht lesen, und breitete er die uebrigen aus, stuende
        jedes Vorkommen doppelt in der Ansicht — einmal vom Server, einmal vom
        Client.

        Wer ausgebreitete Vorkommen braucht und serverseitig laeuft
        (Erinnerungen, `calendar_read`), nimmt `vorkommen_im_fenster`.

        Die Zeitraumgrenzen filtern deshalb den **Termin**, nicht seine
        Vorkommen: ein Geburtstag von 1995 faellt aus einer Abfrage fuer 2026
        heraus. Der Client holt seinen Grundbestand einmal ohne Grenzen und
        haelt ihn vor.
        """
        calendar = cls.get_calendar(db, user, calendar_id)
        if not calendar:
            # Falls noch kein nativer Kalender existiert, automatisch anlegen
            calendar = cls.get_or_create_native_calendar(db, user)

        # 1. Nativer Kalender
        if calendar.provider_type == "native":
            user_teams = team_service.list_user_teams(db, user)
            user_team_ids = [t.id for t in user_teams]

            # Nur die IDs: die volle Serverliste samt Ports braucht hier niemand.
            user_server_ids = permission_service.list_visible_server_ids(db, user)

            has_nodes_access = user.is_owner or permission_service.has_global_permission(db, user, "nodes.read")

            # Sichtbarkeits-Filter:
            # 1. Eigene Termine
            visibility_filters = [CalendarEvent.user_id == user.id]
            # 2. Team-Termine für Teams, in denen der User Mitglied ist
            if user_team_ids:
                visibility_filters.append(
                    (CalendarEvent.event_type == "team") & (CalendarEvent.team_id.in_(user_team_ids))
                )
            # 3. Server-Termine für Server, auf die der User Zugriff hat
            # (`None` heisst: alle Server; verwaiste Termine ohne Server nicht)
            if user_server_ids is None:
                visibility_filters.append(
                    (CalendarEvent.event_type == "server") & CalendarEvent.server_id.is_not(None)
                )
            elif user_server_ids:
                visibility_filters.append(
                    (CalendarEvent.event_type == "server") & (CalendarEvent.server_id.in_(user_server_ids))
                )
            # 4. Node-Termine für Admins / Operator mit nodes.read
            if has_nodes_access:
                visibility_filters.append(CalendarEvent.event_type == "node")

            query = select(CalendarEvent).where(or_(*visibility_filters))
            if _nur_erinnerung:
                # Erinnerungen brauchen weder verknuepfte Tabellen noch description.
                query = query.options(
                    noload(CalendarEvent.calendar),
                    noload(CalendarEvent.user),
                    noload(CalendarEvent.team),
                    noload(CalendarEvent.server),
                    defer(CalendarEvent.description),
                )

            if event_type:
                query = query.where(CalendarEvent.event_type == event_type)
            if team_id is not None:
                query = query.where(CalendarEvent.team_id == team_id)
            if server_id is not None:
                query = query.where(CalendarEvent.server_id == server_id)

            if start_date:
                start_dt = _parse_datetime(start_date, user=user)
                query = query.where(CalendarEvent.end_time >= start_dt)
            if end_date:
                end_dt = _parse_datetime(end_date, user=user)
                query = query.where(CalendarEvent.start_time <= end_dt)

            query = query.order_by(CalendarEvent.start_time.asc())
            rows = db.scalars(query).all()

            # Das Serienmerkmal selbst ist verschluesselt (auch bei
            # Einzelterminen). Deshalb muessen wir die Regel lesen, bevor
            # wir nach dem Fenster filtern; Titel, Ort und Beschreibung
            # brauchen dagegen nur tatsaechlich faellige Vorkommen. Beides
            # geht je in einem Aufruf zum Sidecar, nicht einzeln je Termin:
            # die Erinnerungsschleife fragt jede Minute alle Kalender ab.
            klartexte = gebuendelt_entschluesseln(_dis_paare(rows, ("recurrence",)))
            behalten: list[tuple[CalendarEvent, str, Serie | None, list | None]] = []
            for ev in rows:
                recurrence = _wiederholung_entschluesseln(db, ev, klartexte)
                serie = None
                vorkommen = None
                if _vorkommen_fenster is not None:
                    try:
                        serie = serie_lesen(recurrence)
                        von, bis = _vorkommen_fenster
                        vorkommen = list(ausbreiten(
                            serie,
                            _parse_datetime(_iso_utc(ev.start_time), user=user),
                            _parse_datetime(_iso_utc(ev.end_time), user=user),
                            ganztaegig=bool(ev.all_day),
                            zeitzone=getattr(user, "time_zone", None),
                            fenster_von=von,
                            fenster_bis=bis,
                        ))
                    except Exception:
                        _log.warning("Terminregel nicht ausbreitbar: %s", ev.event_uid)
                        continue
                    if not vorkommen:
                        continue
                behalten.append((ev, recurrence, serie, vorkommen))

            spalten: tuple[str, ...] = ("title", "location") if _nur_erinnerung else ("title", "description", "location")
            if behalten:
                klartexte.update(gebuendelt_entschluesseln(
                    _dis_paare([ev for ev, *_ in behalten], spalten)
                ))
            result: list[dict[str, Any]] = []
            for ev, recurrence, serie, vorkommen in behalten:
                ev_type = ev.event_type or "personal"
                ev_color = ev.color or _default_color_for_type(ev_type)

                if _nur_erinnerung:
                    aad = _cal_aad(ev.user_id, ev.event_uid)
                    title = _feld_entschluesseln(db, ev, "title", aad, klartexte)
                    desc = ""
                    loc = _feld_entschluesseln(db, ev, "location", aad, klartexte)
                    can_edit = ev.user_id == user.id
                    team_name = None
                    server_name = None
                    creator_name = None
                else:
                    can_edit = ev.user_id == user.id
                    if ev.event_type == "team" and ev.team and ev.team.owner_user_id == user.id:
                        can_edit = True
                    title, desc, loc = _decrypt_or_migrate_calendar_event(db, ev, klartexte)
                    team_name = ev.team.name if ev.team else None
                    server_name = ev.server.name if ev.server else None
                    creator_name = ev.user.username if ev.user else None

                formatted = {
                    "event_id": ev.event_uid,
                    "id": ev.id,
                    "title": title,
                    "start": _iso_utc(ev.start_time),
                    "end": _iso_utc(ev.end_time),
                    "description": desc,
                    "location": loc,
                    "recurrence": recurrence,
                    "all_day": ev.all_day,
                    "color": ev_color,
                    "event_type": ev_type,
                    "team_id": ev.team_id,
                    "team_name": team_name,
                    "server_id": ev.server_id,
                    "server_name": server_name,
                    "creator_name": creator_name,
                    "user_id": ev.user_id,
                    "can_edit": can_edit,
                    "updated_at": _iso_utc(ev.updated_at) if ev.updated_at else None,
                    "calendar": (
                        calendar.name
                        if calendar
                        else f"{get_effective_short_brand_name(db=db)} Kalender"
                    ),
                }
                if vorkommen is None:
                    result.append(formatted)
                else:
                    for v in vorkommen:
                        result.append({
                            **formatted,
                            "start": _iso_utc(v.start),
                            "end": _iso_utc(v.ende),
                            "vorkommen": v.schluessel,
                            "ist_serie": serie.ist_serie,
                            "title": v.titel or title,
                        })
            if _vorkommen_fenster is not None:
                result.sort(key=lambda e: e.get("start") or "")
            return result

        # 2. Externer CalDAV-Kalender
        if not calendar.caldav_url:
            return []

        validated_caldav_url = validate_caldav_url(calendar.caldav_url)

        cache_key = (user.id, calendar.id, start_date, end_date)
        with _caldav_cache_lock:
            cached = _caldav_cache.get(cache_key)
            if cached and cached[0] > time.monotonic():
                return cached[1]

        secret = calendar.get_credentials()
        if not secret:
            return []

        headers = {
            "Depth": "1",
            "Content-Type": "application/xml; charset=utf-8",
        }
        auth = None
        if calendar.provider_type in ("oauth_google", "oauth_microsoft"):
            headers["Authorization"] = f"Bearer {secret}"
        else:
            auth = (calendar.caldav_username or "", secret)

        query_body = (
            '<?xml version="1.0" encoding="utf-8" ?>\n'
            '<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">\n'
            "  <D:prop>\n"
            "    <D:getetag/>\n"
            "    <C:calendar-data/>\n"
            "  </D:prop>\n"
            "  <C:filter>\n"
            '    <C:comp-filter name="VCALENDAR">\n'
            '      <C:comp-filter name="VEVENT">\n'
            + _caldav_time_range(start_date, end_date, user=user)
            + '      </C:comp-filter>\n'
            "    </C:comp-filter>\n"
            "  </C:filter>\n"
            "</C:calendar-query>"
        )

        try:
            with measure("calendar", "caldav_read"):
                resp = _caldav_request(
                    "REPORT", validated_caldav_url, auth=auth, headers=headers, content=query_body
                )
                if resp.status_code in (200, 207):
                    # Fenster und Zeitzone muessen mit: eine Serie breitet der
                    # Anbieter nicht aus, das tun wir, und ohne Grenzen waere
                    # "jaehrlich, ohne Ende" nicht zu beenden.
                    events = _parse_vevents(
                        resp.text,
                        von=_parse_datetime(start_date, user=user) if start_date else None,
                        bis=_parse_datetime(end_date, user=user) if end_date else None,
                        tz_name=getattr(user, "time_zone", None),
                    )
                    with _caldav_cache_lock:
                        _caldav_cache[cache_key] = (time.monotonic() + _CALDAV_CACHE_TTL_SECONDS, events)
                    return events
                _log.warning("CalDAV REPORT HTTP %d für %s", resp.status_code, calendar.name)
        except Exception as e:
            _log.warning("Fehler beim Abruf von Terminen für %s: %s", calendar.name, e)

        return []

    @classmethod
    def vorkommen_im_fenster(
        cls,
        db: Session,
        user: User,
        *,
        von: datetime | None = None,
        bis: datetime | None = None,
        calendar_id: int | None = None,
        event_type: str | None = None,
        team_id: int | None = None,
        server_id: int | None = None,
        _nur_erinnerung: bool = False,
    ) -> list[dict[str, Any]]:
        """Termine im Fenster, Serien ausgebreitet — soweit der Server sie lesen kann.

        Fuer alles, was serverseitig laeuft und echte Vorkommen braucht:
        Erinnerungen und `calendar_read`. Die Ansicht nimmt `get_events` und
        breitet selbst aus.

        Zwei Grenzen, die hier zusammenkommen:

        * **E2EE-Serien bleiben ein Termin.** Der Server hat den Schluessel
          nicht, `serie_lesen` findet kein JSON und liefert "keine
          Wiederholung". Das ist die ehrliche Antwort — der Server weiss es
          wirklich nicht — und nicht schlechter als heute, wo er bei solchen
          Terminen schon den Titel nicht lesen kann.
        * **Der Termin selbst wird ohne Zeitraumgrenze geladen.** Ein
          Geburtstag von 1995 traegt bis heute, also darf ihn kein Filter
          vorher wegnehmen. Das ist der Preis der Metadaten-Entscheidung; der
          Erinnerungslauf zahlte ihn schon vorher, weil er `get_events` ohnehin
          ohne Zeitraum aufruft.
        """
        kalender = cls.get_calendar(db, user, calendar_id)

        # CalDAV filtert der Anbieter selbst, und `_parse_vevents` breitet die
        # dort gelieferten RRULEs bereits aus.
        if kalender is not None and kalender.provider_type != "native":
            return cls.get_events(
                db,
                user,
                calendar_id=calendar_id,
                start_date=_iso_utc(von) if von else None,
                end_date=_iso_utc(bis) if bis else None,
                event_type=event_type,
                team_id=team_id,
                server_id=server_id,
            )

        return cls.get_events(
            db,
            user,
            calendar_id=calendar_id,
            event_type=event_type,
            team_id=team_id,
            server_id=server_id,
            _vorkommen_fenster=(von, bis),
            _nur_erinnerung=_nur_erinnerung,
        )

    @classmethod
    def create_event(
        cls,
        db: Session,
        user: User,
        title: str,
        start_time: str,
        end_time: str,
        event_uid: str | None = None,
        description: str | None = None,
        location: str | None = None,
        calendar_id: int | None = None,
        all_day: bool = False,
        color: str | None = None,
        event_type: str = "personal",
        team_id: int | None = None,
        server_id: int | None = None,
        recurrence: str | None = None,
    ) -> dict[str, Any]:
        """Erstellt einen neuen Termin im nativen oder CalDAV-Kalender.

        `recurrence` ist das Wiederholungsdokument — entweder Klartext-JSON
        (dann verschluesselt es der Server) oder ein fertiger E2EE-Umschlag
        (`sv-cal-v1:`, dann reicht der Server ihn blind durch). Fehlt es, wird
        trotzdem etwas gespeichert: der verschluesselte Satz "keine
        Wiederholung". Ein leeres Feld neben lauter gefuellten waere selbst
        eine Auskunft.
        """
        calendar = cls.get_calendar(db, user, calendar_id)
        if not calendar:
            calendar = cls.get_or_create_native_calendar(db, user)

        # 1. Nativer Kalender
        if calendar.provider_type == "native":
            start_dt = _parse_datetime(start_time, user=user)
            end_dt = _parse_datetime(end_time, user=user)
            if end_dt <= start_dt:
                end_dt = start_dt + timedelta(minutes=30)

            # Validierung event_type & Verknüpfungen
            norm_type = (event_type or "personal").lower().strip()
            if norm_type not in ("personal", "team", "server", "node"):
                norm_type = "personal"

            if norm_type == "node":
                if not (user.is_owner or permission_service.has_global_permission(db, user, "nodes.manage")):
                    raise ValueError("Keine Berechtigung zum Erstellen von Node-Terminen.")

            final_team_id = None
            if norm_type == "team" and team_id:
                user_teams = team_service.list_user_teams(db, user)
                if not any(t.id == team_id for t in user_teams) and not user.is_owner:
                    raise ValueError(f"Sie sind kein Mitglied von Team {team_id}.")
                final_team_id = team_id

            final_server_id = None
            if norm_type == "server" and server_id:
                visible_servers = permission_service.list_visible_servers(db, user)
                if not any(s.id == server_id for s in visible_servers) and not user.is_owner:
                    raise ValueError(f"Kein Zugriff auf Server {server_id}.")
                final_server_id = server_id

            final_color = color or _default_color_for_type(norm_type)

            if event_uid and event_uid.strip():
                final_event_uid = event_uid.strip()
                existing = db.scalar(select(CalendarEvent).where(CalendarEvent.event_uid == final_event_uid))
                if existing:
                    if existing.user_id == user.id:
                        dec_title, dec_desc, dec_loc = _decrypt_or_migrate_calendar_event(db, existing)
                        return {
                            "status": "created",
                            "event_id": existing.event_uid,
                            "id": existing.id,
                            "title": dec_title,
                            "start": _iso_utc(existing.start_time),
                            "end": _iso_utc(existing.end_time),
                            "description": dec_desc,
                            "location": dec_loc,
                            "recurrence": _wiederholung_entschluesseln(db, existing),
                            "all_day": existing.all_day,
                            "color": existing.color or "",
                            "event_type": existing.event_type,
                            "team_id": existing.team_id,
                            "team_name": existing.team.name if existing.team else None,
                            "server_id": existing.server_id,
                            "server_name": existing.server.name if existing.server else None,
                            "creator_name": user.username,
                            "user_id": user.id,
                            "can_edit": True,
                            "calendar": calendar.name,
                        }
                    raise ValueError(f"Termin mit UID '{final_event_uid}' existiert bereits.")
            else:
                final_event_uid = str(uuid.uuid4())

            aad = _cal_aad(user.id, final_event_uid)

            clean_title = title.strip()
            if clean_title.startswith(CALENDAR_CIPHERTEXT_PREFIX):
                encrypted_title = clean_title
            else:
                encrypted_title = DisClient.encrypt(clean_title, aad=aad)

            if description and description.startswith(CALENDAR_CIPHERTEXT_PREFIX):
                encrypted_desc = description
            elif description:
                encrypted_desc = DisClient.encrypt(description, aad=aad)
            else:
                encrypted_desc = None

            if location and location.startswith(CALENDAR_CIPHERTEXT_PREFIX):
                encrypted_loc = location
            elif location:
                encrypted_loc = DisClient.encrypt(location, aad=aad)
            else:
                encrypted_loc = None

            encrypted_recurrence = _wiederholung_verschluesseln(recurrence, aad)

            ev = CalendarEvent(
                calendar_id=calendar.id,
                user_id=user.id,
                event_uid=final_event_uid,
                title=encrypted_title,
                description=encrypted_desc,
                location=encrypted_loc,
                recurrence=encrypted_recurrence,
                start_time=start_dt,
                end_time=end_dt,
                all_day=all_day,
                color=final_color,
                event_type=norm_type,
                team_id=final_team_id,
                server_id=final_server_id,
            )
            db.add(ev)
            from services import pass_service

            pass_service.record_quest_event(db, user.id, "calendar_action")
            db.commit()
            db.refresh(ev)
            res = {
                "status": "created",
                "event_id": ev.event_uid,
                "id": ev.id,
                "title": clean_title,
                "start": _iso_utc(ev.start_time),
                "end": _iso_utc(ev.end_time),
                "description": description or "",
                "location": location or "",
                "recurrence": (recurrence or "").strip() or LEERES_DOKUMENT,
                "all_day": ev.all_day,
                "color": ev.color or "",
                "event_type": ev.event_type,
                "team_id": ev.team_id,
                "team_name": ev.team.name if ev.team else None,
                "server_id": ev.server_id,
                "server_name": ev.server.name if ev.server else None,
                "creator_name": user.username,
                "user_id": user.id,
                "can_edit": True,
                "calendar": calendar.name,
            }
            SyncEventService.publish(
                {
                    "entity": "calendar",
                    "action": "created",
                    "id": ev.event_uid,
                    "event_id": ev.event_uid,
                    "team_id": ev.team_id,
                    "user_id": user.id,
                    "data": res,
                },
                user_id=user.id,
                team_id=ev.team_id,
            )
            return res

        # 2. Externer CalDAV-Kalender
        if not calendar.caldav_url:
            raise ValueError(f"Kein Kalender für Benutzer {user.id} konfiguriert")

        validated_caldav_url = validate_caldav_url(calendar.caldav_url)

        secret = calendar.get_credentials()
        if not secret:
            raise ValueError(f"Keine Zugangsdaten für Kalender {calendar.name}")

        serie = _serie_fuer_caldav(recurrence)
        event_uid = str(uuid.uuid4())
        dt_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        # Ohne Zeitzone gilt die Eingabe als Ortszeit des Benutzers, wie im
        # nativen Kalender und beim Bearbeiten. Die Ausnahmen der Serie werden
        # an diesem Start ausgerichtet.
        start_dt = _parse_datetime(start_time, user=user)
        dt_start = start_dt.strftime("%Y%m%dT%H%M%SZ")
        dt_end = _format_ical_date(end_time, user=user)
        serien_zeilen = "".join(
            f"{z}\r\n" for z in _ical_serienzeilen(serie, start_dt, False, _user_timezone(user))
        )

        ical_payload = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//Maunting Studios//MSM AI//DE\r\n"
            "BEGIN:VEVENT\r\n"
            f"UID:{event_uid}\r\n"
            f"DTSTAMP:{dt_stamp}\r\n"
            f"DTSTART:{dt_start}\r\n"
            f"DTEND:{dt_end}\r\n"
            f"{serien_zeilen}"
            f"SUMMARY:{_escape_ical_text(title)}\r\n"
            f"DESCRIPTION:{_escape_ical_text(description or '')}\r\n"
            f"LOCATION:{_escape_ical_text(location or '')}\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )

        target_url = validated_caldav_url.rstrip("/") + f"/{event_uid}.ics"
        headers = {"Content-Type": "text/calendar; charset=utf-8"}
        auth = None
        if calendar.provider_type in ("oauth_google", "oauth_microsoft"):
            headers["Authorization"] = f"Bearer {secret}"
        else:
            auth = (calendar.caldav_username or "", secret)

        with measure("calendar", "caldav_create"):
            resp = _caldav_request("PUT", target_url, auth=auth, headers=headers, content=ical_payload)
            if resp.status_code not in (200, 201, 204):
                raise RuntimeError(f"CalDAV Erstellung fehlgeschlagen (HTTP {resp.status_code})")
        _invalidate_caldav_cache(calendar.id)

        res = {
            "status": "created",
            "event_id": event_uid,
            "title": title,
            "start": start_time,
            "end": end_time,
            "calendar": calendar.name,
        }
        SyncEventService.publish(
            {
                "entity": "calendar",
                "action": "created",
                "id": event_uid,
                "event_id": event_uid,
                "user_id": user.id,
                "data": res,
            },
            user_id=user.id,
        )
        return res

    @classmethod
    def update_event(
        cls,
        db: Session,
        user: User,
        event_id: str,
        title: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        description: str | None = None,
        location: str | None = None,
        calendar_id: int | None = None,
        all_day: bool | None = None,
        color: str | None = None,
        event_type: str | None = None,
        team_id: int | None = None,
        server_id: int | None = None,
        recurrence: str | None = None,
        expected_updated_at: str | None = None,
    ) -> dict[str, Any]:
        """Aktualisiert einen bestehenden Termin.

        `recurrence=None` heisst "die Wiederholung bleibt, wie sie ist" — wie
        bei allen anderen Feldern hier. Wer eine Serie **aufloesen** will,
        schickt das Dokument "keine Wiederholung", nicht `None`: ein Termin,
        der seine Serie verliert, weil jemand nur den Titel geaendert hat,
        waere genau die Art stiller Datenverlust, die niemand bemerkt.
        """
        calendar = cls.get_calendar(db, user, calendar_id)
        if not calendar:
            calendar = cls.get_or_create_native_calendar(db, user)

        # 1. Nativer Kalender
        if calendar.provider_type == "native":
            # Match by event_uid or integer ID
            if event_id.isdigit():
                query = select(CalendarEvent).where(
                    (CalendarEvent.event_uid == event_id) | (CalendarEvent.id == int(event_id))
                )
            else:
                query = select(CalendarEvent).where(CalendarEvent.event_uid == event_id)

            ev = db.scalar(query)
            if not ev:
                raise ValueError(f"Termin '{event_id}' wurde nicht gefunden.")

            # Berechtigungsprüfung: User selbst oder Team-Owner
            can_edit = ev.user_id == user.id
            if ev.event_type == "team" and ev.team and ev.team.owner_user_id == user.id:
                can_edit = True

            if not can_edit:
                raise ValueError("Keine Berechtigung zur Bearbeitung dieses Termins.")

            if expected_updated_at is not None and ev.updated_at is not None:
                expected_dt = _parse_datetime(expected_updated_at, user=user)
                if _iso_utc(expected_dt) != _iso_utc(ev.updated_at):
                    raise CalendarConflictError(
                        "Termin wurde zwischenzeitlich auf einem anderen Gerät geändert."
                    )

            if ev.event_type == "node" or (event_type is not None and event_type.lower().strip() == "node"):
                if not (user.is_owner or permission_service.has_global_permission(db, user, "nodes.manage")):
                    raise ValueError("Keine Berechtigung zur Bearbeitung von Node-Terminen.")

            aad = _cal_aad(ev.user_id, ev.event_uid)

            if title is not None:
                clean_title = title.strip()
                if clean_title.startswith(CALENDAR_CIPHERTEXT_PREFIX):
                    ev.title = clean_title
                else:
                    ev.title = DisClient.encrypt(clean_title, aad=aad)
            if start_time is not None:
                ev.start_time = _parse_datetime(start_time, user=user)
            if end_time is not None:
                ev.end_time = _parse_datetime(end_time, user=user)
            if description is not None:
                if description.startswith(CALENDAR_CIPHERTEXT_PREFIX):
                    ev.description = description
                elif description:
                    ev.description = DisClient.encrypt(description, aad=aad)
                else:
                    ev.description = None
            if location is not None:
                if location.startswith(CALENDAR_CIPHERTEXT_PREFIX):
                    ev.location = location
                elif location:
                    ev.location = DisClient.encrypt(location, aad=aad)
                else:
                    ev.location = None
            if all_day is not None:
                ev.all_day = all_day
            if recurrence is not None:
                ev.recurrence = _wiederholung_verschluesseln(recurrence, aad)

            if event_type is not None:
                norm_type = event_type.lower().strip()
                if norm_type in ("personal", "team", "server", "node"):
                    ev.event_type = norm_type
                    if norm_type in ("personal", "node"):
                        ev.team_id = None
                        ev.server_id = None
                    elif norm_type == "team":
                        ev.server_id = None
                    elif norm_type == "server":
                        ev.team_id = None

            if team_id is not None:
                if team_id <= 0:
                    ev.team_id = None
                else:
                    if not user.is_owner:
                        user_teams = team_service.list_user_teams(db, user)
                        if not any(t.id == team_id for t in user_teams):
                            raise ValueError(f"Sie sind kein Mitglied des Teams {team_id}.")
                    ev.team_id = team_id

            if server_id is not None:
                if server_id <= 0:
                    ev.server_id = None
                else:
                    if not user.is_owner:
                        visible_servers = permission_service.list_visible_servers(db, user)
                        if not any(s.id == server_id for s in visible_servers):
                            raise ValueError(f"Sie haben keinen Zugriff auf Server {server_id}.")
                    ev.server_id = server_id

            if color is not None:
                ev.color = color if color.strip() else _default_color_for_type(ev.event_type)

            if ev.end_time <= ev.start_time:
                ev.end_time = ev.start_time + timedelta(minutes=30)

            db.commit()
            db.refresh(ev)

            dec_title, dec_desc, dec_loc = _decrypt_or_migrate_calendar_event(db, ev)

            res = {
                "status": "updated",
                "event_id": ev.event_uid,
                "id": ev.id,
                "title": dec_title,
                "start": _iso_utc(ev.start_time),
                "end": _iso_utc(ev.end_time),
                "description": dec_desc,
                "location": dec_loc,
                "recurrence": _wiederholung_entschluesseln(db, ev),
                "all_day": ev.all_day,
                "color": ev.color or _default_color_for_type(ev.event_type),
                "event_type": ev.event_type,
                "team_id": ev.team_id,
                "team_name": ev.team.name if ev.team else None,
                "server_id": ev.server_id,
                "server_name": ev.server.name if ev.server else None,
                "creator_name": ev.user.username if ev.user else None,
                "user_id": ev.user_id,
                "can_edit": True,
                "updated_at": _iso_utc(ev.updated_at) if ev.updated_at else None,
                "calendar": calendar.name,
            }
            SyncEventService.publish(
                {
                    "entity": "calendar",
                    "action": "updated",
                    "id": ev.event_uid,
                    "event_id": ev.event_uid,
                    "team_id": ev.team_id,
                    "user_id": ev.user_id,
                    "data": res,
                },
                user_id=ev.user_id,
                team_id=ev.team_id,
            )
            return res

        # 2. Externer CalDAV-Kalender
        if not calendar.caldav_url:
            raise ValueError(f"Kein Kalender für Benutzer {user.id} konfiguriert")

        validated_caldav_url = validate_caldav_url(calendar.caldav_url)

        secret = calendar.get_credentials()
        if not secret:
            raise ValueError(f"Keine Zugangsdaten für Kalender {calendar.name}")

        target_url = validated_caldav_url.rstrip("/") + f"/{event_id}.ics"
        headers = {"Content-Type": "text/calendar; charset=utf-8"}
        auth = None
        if calendar.provider_type in ("oauth_google", "oauth_microsoft"):
            headers["Authorization"] = f"Bearer {secret}"
        else:
            auth = (calendar.caldav_username or "", secret)

        http_client = _caldav_http_client()
        existing_raw = ""
        if (
            title is None
            or start_time is None
            or end_time is None
            or description is None
            or location is None
            or recurrence is None
        ) and callable(getattr(http_client, "get", None)):
            try:
                get_resp = _caldav_request("GET", target_url, client=http_client, auth=auth, headers=headers)
                if getattr(get_resp, "status_code", 0) == 200 and getattr(get_resp, "text", None):
                    existing_raw = get_resp.text
            except Exception:
                existing_raw = ""

        existing_parsed = (
            _parse_vevents(existing_raw, tz_name=getattr(user, "time_zone", None)) if existing_raw else []
        )
        existing_ev = existing_parsed[0] if existing_parsed else {}
        raw_dtstart_line, raw_dtend_line, raw_start_dt, raw_end_dt = (
            _raw_vevent_start_end(existing_raw, user=user) if existing_raw else (None, None, None, None)
        )
        eff_title = title if title is not None else (existing_ev.get("title") or "Termin")
        eff_desc = description if description is not None else (existing_ev.get("description") or "")
        eff_loc = location if location is not None else (existing_ev.get("location") or "")
        eff_start = start_time if start_time is not None else (
            _iso_utc(raw_start_dt) if raw_start_dt is not None else (existing_ev.get("start") or None)
        )
        eff_end = end_time if end_time is not None else (
            _iso_utc(raw_end_dt) if raw_end_dt is not None else (existing_ev.get("end") or None)
        )

        jetzt = datetime.now(timezone.utc)
        dt_stamp = jetzt.strftime("%Y%m%dT%H%M%SZ")
        if start_time is not None:
            start_dt = _parse_datetime(start_time, user=user)
            dtstart_line = f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%SZ')}"
        elif raw_dtstart_line is not None:
            start_dt = raw_start_dt or (_parse_datetime(eff_start, user=user) if eff_start else jetzt)
            dtstart_line = raw_dtstart_line
        else:
            start_dt = _parse_datetime(eff_start, user=user) if eff_start else jetzt
            dtstart_line = f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%SZ')}"

        if end_time is not None:
            dtend_line = f"DTEND:{_format_ical_date(end_time, user=user)}"
        elif raw_dtend_line is not None:
            dtend_line = raw_dtend_line
        else:
            dtend_line = f"DTEND:{_format_ical_date(eff_end, user=user) if eff_end else dt_stamp}"

        if recurrence is not None:
            serie = _serie_fuer_caldav(recurrence)
            serien_zeilen = "".join(
                f"{z}\r\n" for z in _ical_serienzeilen(serie, start_dt, False, _user_timezone(user))
            )
        elif existing_raw:
            preserved_lines = re.findall(r"^(?:RRULE|EXDATE(?:;[^:]+)?):.+", existing_raw, re.MULTILINE)
            serien_zeilen = "".join(f"{line.strip()}\r\n" for line in preserved_lines)
        else:
            serien_zeilen = ""

        ical_payload = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//Maunting Studios//MSM AI//DE\r\n"
            "BEGIN:VEVENT\r\n"
            f"UID:{event_id}\r\n"
            f"DTSTAMP:{dt_stamp}\r\n"
            f"{dtstart_line}\r\n"
            f"{dtend_line}\r\n"
            f"{serien_zeilen}"
            f"SUMMARY:{_escape_ical_text(eff_title)}\r\n"
            f"DESCRIPTION:{_escape_ical_text(eff_desc)}\r\n"
            f"LOCATION:{_escape_ical_text(eff_loc)}\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )

        with measure("calendar", "caldav_update"):
            resp = _caldav_request("PUT", target_url, client=http_client, auth=auth, headers=headers, content=ical_payload)
            if resp.status_code not in (200, 201, 204):
                raise RuntimeError(f"CalDAV Aktualisierung fehlgeschlagen (HTTP {resp.status_code})")
        _invalidate_caldav_cache(calendar.id)

        res = {
            "status": "updated",
            "event_id": event_id,
            "title": eff_title,
            "start": eff_start or "",
            "end": eff_end or "",
            "calendar": calendar.name,
        }
        SyncEventService.publish(
            {
                "entity": "calendar",
                "action": "updated",
                "id": event_id,
                "event_id": event_id,
                "user_id": user.id,
                "data": res,
            },
            user_id=user.id,
        )
        return res

    @staticmethod
    def neu_verschluesseln(
        db: Session, user: User, auftraege: list[tuple[str, dict[str, tuple[str, str]]]]
    ) -> dict[str, list[str]]:
        """Tauscht E2EE-Chiffrate eigener persoenlicher Termine gegen neue.

        Wie `NotesService.neu_verschluesseln`: je Termin nur, solange jedes Feld
        noch das ``alt`` hat, ohne ``updated_at`` anzufassen, und ein Ereignis
        fuer den ganzen Auftrag.
        """
        for _, felder in auftraege:
            for alt, neu in felder.values():
                if not alt.startswith(CALENDAR_CIPHERTEXT_PREFIX) or not neu.startswith(CALENDAR_CIPHERTEXT_PREFIX):
                    raise ValueError("Neu verschluesselt wird nur, was E2EE war und bleibt.")
        spalten = {
            "title": CalendarEvent.title,
            "description": CalendarEvent.description,
            "location": CalendarEvent.location,
            "recurrence": CalendarEvent.recurrence,
        }
        geschrieben: list[str] = []
        uebersprungen: list[str] = []
        for event_uid, felder in auftraege:
            bedingungen = [spalten[name] == alt for name, (alt, _) in felder.items()]
            werte: dict[Any, Any] = {spalten[name]: neu for name, (_, neu) in felder.items()}
            # Die Spalte auf sich selbst setzen haelt `onupdate` fern.
            werte[CalendarEvent.updated_at] = CalendarEvent.updated_at
            geaendert = (
                db.query(CalendarEvent)
                .filter(
                    CalendarEvent.event_uid == event_uid,
                    CalendarEvent.user_id == user.id,
                    CalendarEvent.event_type == "personal",
                    *bedingungen,
                )
                .update(werte, synchronize_session=False)
            ) if felder else 0
            (geschrieben if geaendert else uebersprungen).append(event_uid)
        db.commit()
        if geschrieben:
            SyncEventService.publish({"entity": "calendar", "action": "updated", "user_id": user.id}, user_id=user.id)
        return {"geschrieben": geschrieben, "uebersprungen": uebersprungen}

    @classmethod
    def delete_event(
        cls,
        db: Session,
        user: User,
        event_id: str,
        calendar_id: int | None = None,
    ) -> dict[str, Any]:
        """Löscht einen Termin aus dem nativen oder CalDAV-Kalender."""
        calendar = cls.get_calendar(db, user, calendar_id)
        if not calendar:
            calendar = cls.get_or_create_native_calendar(db, user)

        # 1. Nativer Kalender
        if calendar.provider_type == "native":
            if event_id.isdigit():
                query = select(CalendarEvent).where(
                    (CalendarEvent.event_uid == event_id) | (CalendarEvent.id == int(event_id))
                )
            else:
                query = select(CalendarEvent).where(CalendarEvent.event_uid == event_id)

            ev = db.scalar(query)
            team_id = None
            event_user_id = user.id
            if ev:
                can_delete = ev.user_id == user.id
                if ev.event_type == "team" and ev.team and ev.team.owner_user_id == user.id:
                    can_delete = True

                if not can_delete:
                    raise ValueError("Keine Berechtigung zum Löschen dieses Termins.")

                team_id = ev.team_id
                event_uid = ev.event_uid
                event_user_id = ev.user_id
                db.delete(ev)
                db.commit()
            else:
                event_uid = event_id

            SyncEventService.publish(
                {
                    "entity": "calendar",
                    "action": "deleted",
                    "id": event_uid,
                    "event_id": event_uid,
                    "team_id": team_id,
                    "user_id": event_user_id,
                },
                user_id=event_user_id,
                team_id=team_id,
            )

            return {
                "status": "deleted",
                "event_id": event_uid,
                "calendar": calendar.name,
            }

        # 2. Externer CalDAV-Kalender
        if not calendar.caldav_url:
            raise ValueError(f"Kein Kalender für Benutzer {user.id} konfiguriert")

        validated_caldav_url = validate_caldav_url(calendar.caldav_url)

        secret = calendar.get_credentials()
        if not secret:
            raise ValueError(f"Keine Zugangsdaten für Kalender {calendar.name}")

        target_url = validated_caldav_url.rstrip("/") + f"/{event_id}.ics"
        headers = {}
        auth = None
        if calendar.provider_type in ("oauth_google", "oauth_microsoft"):
            headers["Authorization"] = f"Bearer {secret}"
        else:
            auth = (calendar.caldav_username or "", secret)

        with measure("calendar", "caldav_delete"):
            resp = _caldav_request("DELETE", target_url, auth=auth, headers=headers)
            if resp.status_code not in (200, 204, 404):
                raise RuntimeError(f"CalDAV Löschung fehlgeschlagen (HTTP {resp.status_code})")
        _invalidate_caldav_cache(calendar.id)

        SyncEventService.publish(
            {
                "entity": "calendar",
                "action": "deleted",
                "id": event_id,
                "event_id": event_id,
                "user_id": user.id,
            },
            user_id=user.id,
        )

        return {
            "status": "deleted",
            "event_id": event_id,
            "calendar": calendar.name,
        }

    @classmethod
    def export_ical(cls, db: Session, user: User, calendar_id: int | None = None) -> str:
        """Exportiert alle Termine des Benutzers als RFC-5545-konformen iCalendar (.ics) String."""
        from services.branding_service import get_effective_short_brand_name

        default_cal_name = f"{get_effective_short_brand_name(db=db)} Kalender"
        if calendar_id is not None:
            c = cls.get_calendar(db, user, calendar_id)
            calendars_to_export = [c] if c else []
            cal_name = calendars_to_export[0].name if calendars_to_export else default_cal_name
        else:
            calendars_to_export = db.scalars(
                select(UserCalendar).where(UserCalendar.user_id == user.id)
            ).all()
            if not calendars_to_export:
                calendars_to_export = [cls.get_or_create_native_calendar(db, user)]
            cal_name = default_cal_name

        tz_name = getattr(user, "time_zone", None) or "Europe/Berlin"
        tz = _user_timezone(user)

        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Maunting Studios//MSM Calendar//DE",
            f"X-WR-CALNAME:{_escape_ical_text(cal_name)}",
            f"X-WR-TIMEZONE:{tz_name}",
            "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH",
        ]

        seen_uids = set()
        dt_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

        for cal in calendars_to_export:
            events = cls.get_events(db, user, cal.id)
            for ev in events:
                raw_uid = str(ev.get("event_id") or uuid.uuid4())
                if raw_uid in seen_uids:
                    continue
                seen_uids.add(raw_uid)

                is_all_day = bool(ev.get("all_day"))
                start_dt = _parse_datetime(ev.get("start", ""), user=user)
                end_dt = _parse_datetime(ev.get("end", ""), user=user)

                # `_parse_datetime` liefert **immer** UTC. Ein ganzer Tag in
                # Berlin beginnt um 23:00 UTC des Vortags — ohne Ruecksprung in
                # die Benutzerzone wuerde aus dem Geburtstag am 14.03. ein
                # `DTSTART;VALUE=DATE:20270313` im abonnierten Kalender.
                if is_all_day:
                    dt_start_line = f"DTSTART;VALUE=DATE:{_ical_zeit_schreiben(start_dt, True, tz)}"
                    dt_end_line = f"DTEND;VALUE=DATE:{_ical_zeit_schreiben(end_dt, True, tz)}"
                else:
                    dt_start_line = f"DTSTART:{_ical_zeit_schreiben(start_dt, False, tz)}"
                    dt_end_line = f"DTEND:{_ical_zeit_schreiben(end_dt, False, tz)}"

                uid = f"{raw_uid}@msm.mauntingstudios.de" if "@" not in raw_uid else raw_uid
                title = _escape_ical_text(ev.get("title", "Termin"))
                desc = _escape_ical_text(ev.get("description", ""))
                loc = _escape_ical_text(ev.get("location", ""))

                event_lines = [
                    "BEGIN:VEVENT",
                    f"UID:{uid}",
                    f"DTSTAMP:{dt_stamp}",
                    dt_start_line,
                    dt_end_line,
                    f"SUMMARY:{title}",
                ]
                if desc:
                    event_lines.append(f"DESCRIPTION:{desc}")
                if loc:
                    event_lines.append(f"LOCATION:{loc}")

                # Nur fuer Serien, deren Regel der Server lesen kann. Bei
                # E2EE-Terminen fehlt sie, so wie dort schon heute der Titel
                # fehlt: der Feed ist fuer sie ohnehin unbrauchbar, weil in
                # SUMMARY der Umschlag steht.
                event_lines.extend(
                    _ical_serienzeilen(serie_lesen(ev.get("recurrence")), start_dt, is_all_day, tz)
                )

                event_lines.append("END:VEVENT")

                lines.extend(event_lines)

        lines.append("END:VCALENDAR")
        return "\r\n".join(lines) + "\r\n"

    @classmethod
    def generate_feed_token(cls, user: User) -> str:
        """Erzeugt ein mit DIS (AES-256-GCM) verschlüsseltes Feed-Token für externe Kalender-Abonnements."""
        pwd_digest = hashlib.sha256((user.password_hash or "").encode("utf-8")).hexdigest()
        payload = f"{user.id}:{pwd_digest}"
        return DisClient.encrypt(payload, aad="msm:calendar:feed")

    @classmethod
    def verify_feed_token(cls, token: str, db: Session) -> User | None:
        """Validiert und entschlüsselt ein iCal-Feed-Token über DIS (AES-256-GCM)."""
        if not token:
            return None
        # URL-Decoding und Reparatur von `+` zu ` ` Ersetzungen durch Query-Parser
        token = urllib.parse.unquote(token.strip())
        if " " in token:
            token = token.replace(" ", "+")

        try:
            decrypted = DisClient.decrypt(token, aad="msm:calendar:feed")
            user_id_str, pwd_token_part = decrypted.split(":", 1)
            user_id = int(user_id_str)
        except Exception:
            return None

        user = db.get(User, user_id)
        if not user or not user.is_active:
            return None

        current_digest = hashlib.sha256((user.password_hash or "").encode("utf-8")).hexdigest()
        if len(pwd_token_part) == 64:
            if not hmac.compare_digest(pwd_token_part, current_digest):
                return None
        elif hmac.compare_digest(pwd_token_part, (user.password_hash or "")[:16]):
            pass
        else:
            # Passwort wurde geändert -> altes Feed-Token ungültig
            return None

        return user

    @classmethod
    async def check_and_send_due_reminders(cls, db: Session) -> int:
        """Prüft anstehende Kalendertermine auf 48h- und 24h-Erinnerungen und versendet Benachrichtigungen."""
        now = datetime.now(timezone.utc)
        users = db.scalars(select(User)).all()
        sent_count = 0

        for user in users:
            # Wenn weder E-Mail noch Geräte-Benachrichtigung aktiv ist, überspringen
            if not user.email_notifications and not user.device_notifications:
                continue

            try:
                # Nur das Fenster, in dem ueberhaupt erinnert wird (48h/24h
                # voraus, mit etwas Luft). Ohne Grenzen wuerde eine Serie ohne
                # Ende bis an die Schrittgrenze ausgebreitet — je Benutzer, je
                # Takt.
                events = cls.vorkommen_im_fenster(
                    db, user, von=now, bis=now + timedelta(hours=50)
                )
            except Exception as e:
                _log.warning("Konnte Termine für Benutzer %s nicht laden: %s", user.id, e)
                continue

            for ev in events:
                start_raw = ev.get("start")
                if not start_raw:
                    continue
                try:
                    start_dt = _parse_datetime(start_raw, user=user)
                except Exception:
                    continue

                diff = start_dt - now
                diff_hours = diff.total_seconds() / 3600.0

                time_hint = None
                key_suffix = None

                # 48h Fenster (zwischen 47 und 49 Stunden vor Termin)
                if 47.0 <= diff_hours <= 49.0:
                    time_hint = "in 2 Tagen"
                    key_suffix = "48h"
                # 24h Fenster (zwischen 23 und 25 Stunden vor Termin)
                elif 23.0 <= diff_hours <= 25.0:
                    time_hint = "in 1 Tag"
                    key_suffix = "24h"

                if not time_hint or not key_suffix:
                    continue

                event_id = str(ev.get("event_id", ""))
                # Das Vorkommen gehoert in den Schluessel. Ohne es traegt jede
                # Serie denselben Schluessel wie beim ersten Mal — der
                # Geburtstag 2027 gilt als schon erinnert, weil 2026 erinnert
                # wurde, und meldet sich nie wieder.
                vorkommen = str(ev.get("vorkommen") or "")
                dedup_key = f"{user.id}_{event_id}_{vorkommen}_{key_suffix}"
                if dedup_key in _sent_reminder_keys:
                    continue

                title = _anzeigetitel(ev.get("title", ""))
                loc = _anzeigeort(ev.get("location", ""))
                all_day = bool(ev.get("all_day"))
                start_formatted = _format_reminder_time(start_dt, user=user, all_day=all_day)

                # 1. E-Mail Benachrichtigung
                if user.email_notifications and user.email:
                    try:
                        await EmailService.send_calendar_reminder_notification(
                            to=user.email,
                            username=user.username,
                            title=title,
                            start_str=start_formatted,
                            location_str=loc,
                            time_hint=time_hint,
                        )
                    except Exception as e:
                        _log.error("Fehler beim Senden der Terminerinnerungs-Mail an %s: %s", user.email, e)

                _sent_reminder_keys.add(dedup_key)
                sent_count += 1

        _dedup_beschneiden()
        return sent_count

    @classmethod
    async def send_test_reminder(cls, db: Session, user: User) -> dict[str, Any]:
        """Sendet einen sofortigen Test-Erinnerungsdurchlauf für den eingeloggten Benutzer."""
        from services.branding_service import get_effective_short_brand_name

        title = "Test-Termin: Server-Wartung & Backup-Check"
        tz = _user_timezone(user)
        tomorrow = datetime.now(tz) + timedelta(days=1)
        start_formatted = tomorrow.strftime("%d.%m.%Y um 14:00 Uhr")
        loc = f"{get_effective_short_brand_name(db=db)} Leitstand"
        time_hint = "in 1 Tag"

        email_sent = False
        if user.email_notifications and user.email:
            try:
                email_sent = await EmailService.send_calendar_reminder_notification(
                    to=user.email,
                    username=user.username,
                    title=title,
                    start_str=start_formatted,
                    location_str=loc,
                    time_hint=time_hint,
                )
            except Exception as e:
                _log.error("Fehler beim Test-Senden der Terminerinnerungs-Mail an %s: %s", user.email, e)

        return {
            "status": "success",
            "email_sent": email_sent,
            "device_notifications_enabled": bool(user.device_notifications),
            "email_notifications_enabled": bool(user.email_notifications),
            "title": title,
            "start": start_formatted,
            "location": loc,
            "time_hint": time_hint,
        }

    @classmethod
    def get_due_reminders(cls, db: Session, user: User) -> list[dict[str, Any]]:
        """Liefert anstehende Termine für Push-Benachrichtigungen (48h / 24h vor Beginn).

        Titel und Ort gehen **unveraendert** hinaus, auch als E2EE-Umschlag:
        Empfaenger ist der Client, und der hat den Schluessel. Anders als bei
        der Erinnerungsmail (`_anzeigetitel`) ist hier nichts zu ersetzen.

        Serien, deren Regel der Server nicht lesen kann, fehlen in dieser
        Liste. Der Client ergaenzt sie aus seinem eigenen Bestand — er ist die
        einzige Stelle, die sie ausbreiten kann.
        """
        if not user.device_notifications:
            return []

        now = datetime.now(timezone.utc)
        reminders: list[dict[str, Any]] = []

        try:
            events = cls.vorkommen_im_fenster(
                db, user, von=now, bis=now + timedelta(hours=50), _nur_erinnerung=True
            )
        except Exception:
            return []

        for ev in events:
            start_raw = ev.get("start")
            if not start_raw:
                continue
            try:
                start_dt = _parse_datetime(start_raw, user=user)
            except Exception:
                continue

            diff = start_dt - now
            diff_hours = diff.total_seconds() / 3600.0

            time_hint = None
            key_suffix = None
            if 0.0 <= diff_hours <= 49.0:
                if 25.0 < diff_hours <= 49.0:
                    time_hint = "in 2 Tagen"
                    key_suffix = "48h"
                elif 0.0 <= diff_hours <= 25.0:
                    time_hint = "in 1 Tag" if diff_hours > 2.0 else "in Kürze"
                    key_suffix = "24h"

            if not time_hint or not key_suffix:
                continue

            event_id = str(ev.get("event_id", ""))
            vorkommen = str(ev.get("vorkommen") or "")
            all_day = bool(ev.get("all_day"))
            reminders.append(
                {
                    "event_id": event_id,
                    "title": ev.get("title", "Termin"),
                    "start": _format_reminder_time(start_dt, user=user, all_day=all_day),
                    "start_iso": _iso_utc(start_dt),
                    "location": ev.get("location", ""),
                    "time_hint": time_hint,
                    "vorkommen": vorkommen,
                    # Derselbe Schluesselbau wie in `check_and_send_due_reminders`:
                    # ohne das Vorkommen gilt die Serie nach dem ersten Mal als
                    # erledigt, und der Client blendet sie fuer immer aus.
                    "key": f"{user.id}_{event_id}_{vorkommen}_{key_suffix}",
                }
            )

        return reminders
