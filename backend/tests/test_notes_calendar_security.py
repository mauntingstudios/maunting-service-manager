"""Sicherheits-, Berechtigungs-, SSRF-, Konflikt- und Token-Tests fuer Notizen & Kalender (Paket 4D)."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy.orm import Session

from dependencies import get_current_user, get_db, verify_csrf
from main import app
from models import Role, RolePermission, User
from models.user_calendar import UserCalendar
from services import e2ee_device_service, team_service
from services.auth_service import AuthService
from services.calendar_service import CalendarConflictError, CalendarService
from services.dis_client import DisClient
from services.notes_service import NotesConflictError, NotesService
from services.role_service import set_user_roles


def _setup_user(db: Session, username: str, *, is_owner: bool = False) -> User:
    user = AuthService.create_user(db, username, f"{username}@example.test", "SecretPass123!")
    user.is_owner = is_owner
    user.email_verified = True
    role = db.query(Role).filter_by(name="nc-sec-role").first()
    if role is None:
        role = Role(name="nc-sec-role", is_system=False)
        db.add(role)
        db.flush()
        for perm in ("notes.use", "calendar.use", "teams.create"):
            db.add(RolePermission(role_id=role.id, permission_key=perm))
        db.commit()
    set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user


def _ecdsa_paar():
    priv = ec.generate_private_key(ec.SECP256R1())
    zahlen = priv.public_key().public_numbers()

    def b64url(b: bytes) -> str:
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")

    jwk = json.dumps({
        "kty": "EC",
        "crv": "P-256",
        "x": b64url(zahlen.x.to_bytes(32, "big")),
        "y": b64url(zahlen.y.to_bytes(32, "big")),
    })
    return priv, jwk


def _unterschreibe(priv, daten: str) -> str:
    der = priv.sign(daten.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(der)
    return base64.b64encode(r.to_bytes(32, "big") + s.to_bytes(32, "big")).decode("ascii")


def test_owner_cannot_read_or_modify_other_users_personal_notes_or_events(db: Session, clean_db):
    owner = _setup_user(db, "sec_owner", is_owner=True)
    alice = _setup_user(db, "sec_alice", is_owner=False)

    note = NotesService.create_note(
        db,
        alice,
        title="sv-note-v1:geheim",
        content="sv-note-v1:inhalt",
        note_type="personal",
    )
    ev = CalendarService.create_event(
        db,
        alice,
        title="sv-cal-v1:privatertermin",
        start_time="2026-10-10T10:00:00Z",
        end_time="2026-10-10T11:00:00Z",
        event_type="personal",
    )

    # Admin/Owner darf weder persoenliche Notiz noch persoenlichen Termin lesen, aendern oder loeschen
    with pytest.raises(ValueError, match="Keine Berechtigung"):
        NotesService.get_note(db, owner, note["note_uid"])
    with pytest.raises(ValueError, match="Keine Berechtigung"):
        NotesService.update_note(db, owner, note["note_uid"], title="sv-note-v1:kapern")
    with pytest.raises(ValueError, match="Keine Berechtigung"):
        NotesService.toggle_pin(db, owner, note["note_uid"])
    with pytest.raises(ValueError, match="Keine Berechtigung"):
        NotesService.toggle_archive(db, owner, note["note_uid"])
    with pytest.raises(ValueError, match="Keine Berechtigung"):
        NotesService.delete_note(db, owner, note["note_uid"])

    owner_notes = NotesService.get_notes(db, owner)
    assert all(n["note_uid"] != note["note_uid"] for n in owner_notes)

    owner_events = CalendarService.get_events(db, owner)
    assert all(e["event_id"] != ev["event_id"] for e in owner_events)
    with pytest.raises(ValueError, match="Keine Berechtigung"):
        CalendarService.update_event(db, owner, ev["event_id"], title="sv-cal-v1:fremd")
    with pytest.raises(ValueError, match="Keine Berechtigung"):
        CalendarService.delete_event(db, owner, ev["event_id"])

    # Team-Notiz / Team-Termin durch Team-Owner funktioniert weiterhin
    team = team_service.create_team(db, user=owner, name="CalSecTeam")
    team_note = NotesService.create_note(
        db, owner, title="Team-Notiz", content="Geteilt", note_type="team", team_id=team.id
    )
    assert team_note["can_edit"] is True
    updated_team = NotesService.update_note(db, owner, team_note["note_uid"], title="Team-Notiz 2")
    assert updated_team["title"] == "Team-Notiz 2"


def test_optimistic_concurrency_409_for_notes_and_calendar(db: Session, clean_db):
    alice = _setup_user(db, "occ_alice")
    note = NotesService.create_note(db, alice, title="Stand 1", content="A")
    stale_note_ts = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()

    # Passender Stand klappt
    ok_note = NotesService.update_note(
        db, alice, note["note_uid"], title="Stand 2", expected_updated_at=note["updated_at"]
    )
    assert ok_note["title"] == "Stand 2"

    # Veralteter Stand wirft NotesConflictError
    with pytest.raises(NotesConflictError):
        NotesService.update_note(
            db, alice, note["note_uid"], title="Ueberschreiben", expected_updated_at=stale_note_ts
        )

    ev = CalendarService.create_event(
        db, alice, title="Termin 1", start_time="2026-10-12T09:00:00Z", end_time="2026-10-12T10:00:00Z"
    )
    listed = CalendarService.get_events(db, alice)
    assert listed[0]["updated_at"] is not None

    with pytest.raises(CalendarConflictError):
        CalendarService.update_event(
            db, alice, ev["event_id"], title="Alt", expected_updated_at=stale_note_ts
        )

    ok_ev = CalendarService.update_event(
        db, alice, ev["event_id"], title="Termin 2", expected_updated_at=listed[0]["updated_at"]
    )
    assert ok_ev["title"] == "Termin 2"


def test_notes_key_envelope_persists_and_clears_on_reset(db: Session, clean_db):
    user = _setup_user(db, "env_user")
    priv, ecdsa_jwk = _ecdsa_paar()
    rsa_jwk = json.dumps({"kty": "RSA", "n": "A" * 350, "e": "AQAB"})
    e2ee_device_service.veroeffentlichen(db, user, "web-env-0001", rsa_jwk, "Web", ecdsa_jwk, familie="fam-e1")

    sig = _unterschreibe(priv, NotesService.kontoschluessel_daten(user.id, "abdruck-1", 1, "web-env-0001"))
    stand = NotesService.kontoschluessel_setzen(
        db,
        user,
        "abdruck-1",
        1,
        "web-env-0001",
        sig,
        envelope="sv-e2ee-v1:sealed-notes-key",
        envelope_signature="env-sig-1",
    )
    assert stand["envelope"] == "sv-e2ee-v1:sealed-notes-key"
    assert stand["envelope_signature"] == "env-sig-1"
    assert stand["envelope_signer_device_id"] == "web-env-0001"

    with pytest.raises(PermissionError):
        NotesService.kontoschluessel_setzen(
            db, user, "abdruck-2", 2, "web-env-0001", "ungueltig", envelope="sv-e2ee-v1:evil"
        )

    e2ee_device_service.zuruecksetzen(db, user, None)
    after_reset = NotesService.kontoschluessel_lesen(db, user)
    assert after_reset["abdruck"] is None
    assert after_reset["envelope"] is None
    assert after_reset["stand"] == 1


def test_caldav_ssrf_guard_and_ical_escaping_and_partial_merge(db: Session, clean_db, monkeypatch):
    monkeypatch.delenv("MSM_CALDAV_ALLOW_PRIVATE_ENDPOINTS", raising=False)

    for blocked in (
        "http://127.0.0.1:8080/dav/",
        "http://[::1]/dav/",
        "http://localhost/dav/",
        "http://sub.localhost/dav/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/dav/",
        "http://192.168.1.10/dav/",
        "file:///etc/passwd",
        "https://user:pass@caldav.example.com/dav/",
    ):
        with pytest.raises(ValueError):
            CalendarService.validate_caldav_url(blocked)

    # Unaufgeloester Test-Hostname wird durchgereicht
    assert CalendarService.validate_caldav_url("https://calendar.invalid/dav/") == "https://calendar.invalid/dav/"

    # Opt-in erlaubt nur RFC1918/ULA/CGNAT — Loopback und IMDS bleiben blockiert
    monkeypatch.setenv("MSM_CALDAV_ALLOW_PRIVATE_ENDPOINTS", "true")
    assert CalendarService.validate_caldav_url("http://10.0.0.5/dav/") == "http://10.0.0.5/dav/"
    for always_blocked in ("http://127.0.0.1/dav/", "http://[::1]/dav/", "http://169.254.169.254/"):
        with pytest.raises(ValueError):
            CalendarService.validate_caldav_url(always_blocked)
    monkeypatch.delenv("MSM_CALDAV_ALLOW_PRIVATE_ENDPOINTS", raising=False)

    # iCal Escaping + Partial-Update Merge ueber gemockten HTTP-Client
    user = _setup_user(db, "caldav_user")
    cal = UserCalendar(
        user_id=user.id,
        name="RemoteCal",
        provider_type="caldav",
        is_default=True,
        caldav_url="https://calendar.invalid/dav/",
        caldav_username="u",
    )
    cal.set_credentials("pw")
    db.add(cal)
    db.commit()
    db.refresh(cal)

    existing_ics = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
        "UID:ev-partial-1\r\n"
        "DTSTART:20261101T090000Z\r\nDTEND:20261101T100000Z\r\n"
        "RRULE:FREQ=WEEKLY;COUNT=4\r\n"
        "SUMMARY:Alter Titel\r\n"
        "DESCRIPTION:Wichtige Notiz\r\n"
        "LOCATION:Raum 42\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    mock_client = MagicMock()
    mock_client.get.return_value = SimpleNamespace(status_code=200, text=existing_ics)
    mock_client.put.return_value = SimpleNamespace(status_code=200)

    with patch("services.calendar_service._caldav_http_client", return_value=mock_client):
        CalendarService.update_event(
            db,
            user,
            "ev-partial-1",
            title="Neuer Titel\r\nSUMMARY:INJECTED",
            calendar_id=cal.id,
        )

    sent_ics = mock_client.put.call_args.kwargs["content"]
    assert "\r\nSUMMARY:INJECTED\r\n" not in sent_ics
    assert "SUMMARY:Neuer Titel\\nSUMMARY:INJECTED" in sent_ics
    assert "DESCRIPTION:Wichtige Notiz" in sent_ics
    assert "LOCATION:Raum 42" in sent_ics
    assert "RRULE:FREQ=WEEKLY;COUNT=4" in sent_ics


def test_caldav_ip_pinning_and_partial_update_unescaping(db: Session, clean_db, monkeypatch):
    """CalDAV pinnt aufgeloeste Ziel-IPs und verhindert Doppel-Escaping sowie Serien-DTSTART-Verlust."""
    import services.calendar_service as cal_mod

    monkeypatch.delenv("MSM_CALDAV_ALLOW_PRIVATE_ENDPOINTS", raising=False)

    # 1. DNS-Aufloesungsfehler schlaegt beim Verbinden fail-closed fehl (kein Durchreichen von .invalid)
    with patch("services.calendar_service.socket.getaddrinfo", side_effect=cal_mod.socket.gaierror("nxdomain")):
        with pytest.raises(ValueError):
            cal_mod.resolve_caldav_target("https://calendar.invalid/dav/")

    # 2. _caldav_request mit echtem HTTPTransport pinnt die aufgeloeste IP via PinnedSyncTransport
    fake_addrinfo = [(2, 1, 6, "", ("93.184.216.34", 443))]
    captured: dict = {}

    class _FakePinnedClient:
        def __init__(self, *, transport=None, timeout=None, follow_redirects=None, trust_env=None, **_kw):
            captured["transport"] = transport
            captured["follow_redirects"] = follow_redirects
            captured["trust_env"] = trust_env

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def request(self, method, url, **kwargs):
            captured["method"] = method
            captured["url"] = url
            return SimpleNamespace(status_code=207, text="")

    real_base = httpx.Client(follow_redirects=False, trust_env=False)
    try:
        with (
            patch("services.calendar_service.socket.getaddrinfo", return_value=fake_addrinfo),
            patch("services.calendar_service._caldav_http_client", return_value=real_base),
            patch("services.calendar_service.httpx.Client", _FakePinnedClient),
        ):
            resp = cal_mod._caldav_request("PROPFIND", "https://cal.example.com/dav/", headers={"Depth": "0"})
            assert resp.status_code == 207
            assert isinstance(captured["transport"], cal_mod.PinnedSyncTransport)
            assert captured["transport"].pinned_ip == "93.184.216.34"
            assert captured["transport"].original_host == "cal.example.com"
            assert captured["follow_redirects"] is False
            assert captured["trust_env"] is False
    finally:
        real_base.close()

    # 3. Teil-Update eines CalDAV-Serientermins ohne Doppel-Escaping und mit rohem DTSTART/DTEND
    user = _setup_user(db, "caldav_partial_user")
    cal = UserCalendar(
        user_id=user.id,
        name="RemoteSeriesCal",
        provider_type="caldav",
        is_default=True,
        caldav_url="https://calendar.invalid/dav/",
        caldav_username="u",
    )
    cal.set_credentials("pw")
    db.add(cal)
    db.commit()
    db.refresh(cal)

    existing_ics = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
        "UID:ev-series-1\r\n"
        "DTSTART:20240115T090000Z\r\n"
        "DTEND:20240115T103000Z\r\n"
        "RRULE:FREQ=WEEKLY;COUNT=3\r\n"
        "SUMMARY:Alt\\, Serie\r\n"
        "DESCRIPTION:Zeile 1\\nZeile 2\\; Ende\r\n"
        "LOCATION:Berlin\\, Raum 1\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    mock_client = MagicMock()
    mock_client.get.return_value = SimpleNamespace(status_code=200, text=existing_ics)
    mock_client.put.return_value = SimpleNamespace(status_code=200)

    with patch("services.calendar_service._caldav_http_client", return_value=mock_client):
        CalendarService.update_event(
            db,
            user,
            "ev-series-1",
            title="Neu, Serie",
            calendar_id=cal.id,
        )

    sent_ics = mock_client.put.call_args.kwargs["content"]
    assert "SUMMARY:Neu\\, Serie\r\n" in sent_ics
    # Bestehende Escapes duerfen beim Erhalten nicht doppelt escaped werden (`\\n` -> `\\\\n`)
    assert "DESCRIPTION:Zeile 1\\nZeile 2\\; Ende\r\n" in sent_ics
    assert "\\\\n" not in sent_ics
    assert "LOCATION:Berlin\\, Raum 1\r\n" in sent_ics
    # Original-DTSTART/DTEND der Serie bleiben erhalten
    assert "DTSTART:20240115T090000Z\r\n" in sent_ics
    assert "DTEND:20240115T103000Z\r\n" in sent_ics


def test_calendar_feed_token_invalidated_on_password_change_even_with_same_argon_prefix(db: Session, clean_db):
    user = AuthService.create_user(db, "feed_user", "feed@example.test", "FirstPass123!")
    user.password_hash = "$argon2id$v=19$m=65536,t=3,p=4$FIRSTSALTFIRST"
    db.commit()
    old_prefix = user.password_hash[:16]

    token = CalendarService.generate_feed_token(user)
    assert CalendarService.verify_feed_token(token, db).id == user.id

    # Passwort auf neues mit identischem Argon2-Präfix [:16] rotieren
    user.password_hash = "$argon2id$v=19$m=65536,t=3,p=4$SECONDSALTSECOND"
    assert user.password_hash[:16] == old_prefix
    db.commit()

    # Neues Token-Format muss nach Passwortwechsel ungueltig sein
    assert CalendarService.verify_feed_token(token, db) is None

    # Abwaertskompatibler 16-Zeichen Legacy-Token greift nur solange Prefix passt
    legacy_token = DisClient.encrypt(f"{user.id}:{user.password_hash[:16]}", aad="msm:calendar:feed")
    assert CalendarService.verify_feed_token(legacy_token, db).id == user.id


def test_calendar_router_enforces_csrf_on_mutations(db: Session, clean_db):
    user = _setup_user(db, "cal_csrf_user", is_owner=True)

    with TestClient(app) as client:
        res = client.post(
            "/api/auth/login",
            json={"username": "cal_csrf_user", "password": "SecretPass123!", "otp_code": None},
        )
        assert res.status_code == 200
        cookies = dict(res.cookies)
        csrf_headers = {"X-CSRF-Token": cookies["__Secure-csrf_token"]}

        payload = {
            "title": "CSRF Termin",
            "start_time": "2026-10-15 09:00",
            "end_time": "2026-10-15 10:00",
        }
        assert client.post("/api/calendar/events", json=payload, cookies=cookies).status_code == 403
        created = client.post("/api/calendar/events", json=payload, cookies=cookies, headers=csrf_headers)
        assert created.status_code == 201
        ev_id = created.json()["event_id"]

        assert client.put(f"/api/calendar/events/{ev_id}", json={"title": "X"}, cookies=cookies).status_code == 403
        assert client.delete(f"/api/calendar/events/{ev_id}", cookies=cookies).status_code == 403
        assert client.post("/api/calendar/test-reminder", cookies=cookies).status_code == 403
