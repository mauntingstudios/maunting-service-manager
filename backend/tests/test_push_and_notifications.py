"""Tests fuer Benachrichtigungen, Push-Sicherheit, Kanal-Widerruf und Presence (Paket 5)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from dependencies import get_current_user, get_db, verify_csrf
from main import app
from models import Role, RolePermission, User
from services import notification_channel_service, webpush_service
from services.auth_service import AuthService
from services.role_service import set_user_roles
from services.social import messages_service
from services.social.messages_push import push_message
from services.social_service import SocialService
from services.sync_event_service import SyncEventService


def _social_user(db: Session, username: str) -> User:
    user = AuthService.create_user(db, username, f"{username}@example.test", "StrongPass123!")
    user.email_verified = True
    user.device_notifications = True
    role = db.query(Role).filter_by(name="push-sec-role").first()
    if role is None:
        role = Role(name="push-sec-role", is_system=False)
        db.add(role)
        db.flush()
        for perm in ("messenger.use", "teams.create", "calls.use"):
            db.add(RolePermission(role_id=role.id, permission_key=perm))
        db.commit()
    set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user


def _add_push_sub(db: Session, user: User, endpoint: str, family: str = "fam-a") -> None:
    webpush_service.eintragen(
        db,
        user.id,
        endpoint,
        "B" * 87,
        "C" * 22,
        familie=family,
    )


def test_session_cleanup_revokes_notification_channels_for_family_and_all(db: Session, clean_db):
    user = _social_user(db, "chan_user")
    k1, _ = notification_channel_service.anlegen(db, user, familie="fam-stolen", label="Android 1")
    k2, _ = notification_channel_service.anlegen(db, user, familie="fam-clean", label="Android 2")

    # Einzel-Familie widerrufen: nur fam-stolen faellt weg
    AuthService._sitzung_abraeumen(db, user.id, "fam-stolen")
    db.expire_all()
    assert len(notification_channel_service.liste(db, user.id)) == 1
    assert notification_channel_service.liste(db, user.id)[0].id == k2.id

    # family=None (Passwort-Reset / alle Sitzungen sperren): verbleibender Kanal faellt auch weg
    AuthService._sitzung_abraeumen(db, user.id, None)
    db.expire_all()
    assert notification_channel_service.liste(db, user.id) == []


def test_push_message_skips_active_zusteller_and_includes_deep_link_and_ereignis(
    db: Session, clean_db, monkeypatch
):
    SyncEventService.clear_all_for_testing()
    alice = _social_user(db, "push_alice")
    bob = _social_user(db, "push_bob")
    req = SocialService.send_friend_request(db, alice.id, bob.username)
    SocialService.accept_friend_request(db, bob.id, req["id"])
    chat = SocialService.ensure_direct_chat(db, alice.id, bob.id)

    messages_service.store_chat_keys(
        db,
        alice,
        "direct",
        chat.id,
        1,
        [
            {"user_id": alice.id, "encrypted_chat_key": "k-a", "key_signature": "s-a"},
            {"user_id": bob.id, "encrypted_chat_key": "k-b", "key_signature": "s-b"},
        ],
    )

    gesendet: list[tuple[int, dict]] = []
    monkeypatch.setattr(
        webpush_service,
        "sende_an_konto",
        lambda _db, uid, nutzlast: gesendet.append((uid, nutzlast)) or 1,
    )

    # 1. Kein aktiver Zusteller bei Bob -> WebPush wird gesendet (inkl. ereignis + url)
    messages_service.send_message(db, alice, "direct", chat.id, "uuid-push-1", 1, "sv-e2ee-v1:hi")
    assert len(gesendet) == 1
    uid, payload = gesendet[0]
    assert uid == bob.id
    assert payload["ereignis"] == "msg:uuid-push-1"
    assert payload["url"] == f"/chat?type=direct&id={chat.id}"
    assert "hi" not in json.dumps(payload)

    # 2. Bob hat aktiven SSE-Vordergrund-Zusteller -> kein doppelter WebPush
    gesendet.clear()
    conn_id, _queue = SyncEventService.subscribe(bob.id, [], False)
    SyncEventService.set_praesenz(conn_id, "vordergrund", user_id=bob.id)
    try:
        messages_service.send_message(db, alice, "direct", chat.id, "uuid-push-2", 1, "sv-e2ee-v1:hi2")
        assert gesendet == []
    finally:
        SyncEventService.unsubscribe(conn_id)


def test_call_invitation_and_group_call_dispatch_webpush_when_offline(db: Session, clean_db, monkeypatch):
    SyncEventService.clear_all_for_testing()
    alice = _social_user(db, "call_alice")
    bob = _social_user(db, "call_bob")
    req = SocialService.send_friend_request(db, alice.id, bob.username)
    SocialService.accept_friend_request(db, bob.id, req["id"])

    gruppe = SocialService.create_group(db, alice)
    gruppe.default_permissions = "send_messages,attach_media,invite_members,join_group_calls"
    db.commit()
    SocialService.join_group_by_invite_code(db, bob, gruppe.invite_code)

    pushes: list[tuple[int, dict]] = []
    monkeypatch.setattr(
        webpush_service,
        "sende_an_konto",
        lambda _db, uid, nutzlast: pushes.append((uid, nutzlast)) or 1,
    )
    monkeypatch.setattr("routers.social_calls._konfiguration_oder_fehler", lambda _db: None)

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: alice
    app.dependency_overrides[verify_csrf] = lambda: None
    try:
        with TestClient(app) as client:
            r1 = client.post(f"/api/social/calls/invite/{bob.id}?mode=video")
            assert r1.status_code == 200
            r2 = client.post(f"/api/social/calls/groups/{gruppe.id}/start")
            assert r2.status_code == 200
    finally:
        app.dependency_overrides.clear()

    assert len(pushes) == 2
    assert pushes[0][0] == bob.id
    assert pushes[0][1]["type"] == "incoming_call"
    assert "call_alice" not in json.dumps(pushes[0][1])
    assert pushes[1][0] == bob.id
    assert pushes[1][1]["type"] == "incoming_call"
    assert pushes[1][1]["url"] == f"/chat?type=group&id={gruppe.id}"


def test_friend_request_push_omits_sender_name_and_marks_privacy(db: Session, clean_db, monkeypatch):
    SyncEventService.clear_all_for_testing()
    alice = _social_user(db, "fr_alice")
    bob = _social_user(db, "fr_bob")

    pushes: list[dict] = []
    monkeypatch.setattr(
        webpush_service,
        "sende_an_konto",
        lambda _db, uid, nutzlast: pushes.append(nutzlast) or 1,
    )
    SocialService.send_friend_request(db, alice.id, bob.username)
    assert len(pushes) == 1
    assert pushes[0]["is_e2ee"] is True
    assert pushes[0]["privacy_filtered"] is True
    assert "fr_alice" not in pushes[0]["body"]
    assert "from_user_id" not in pushes[0]


def test_sync_event_refresh_presence_extends_redis_ttl(monkeypatch):
    SyncEventService.clear_all_for_testing()
    mock_redis = MagicMock()
    mock_pipe = MagicMock()
    mock_redis.pipeline.return_value = mock_pipe
    monkeypatch.setattr("services.redis_backplane.get_sync_redis", lambda: mock_redis)

    conn_id, _ = SyncEventService.subscribe(42, [], False)
    SyncEventService.refresh_presence(conn_id, 42)
    mock_pipe.expire.assert_any_call(f"msm:sync:conn:{conn_id}", 300)
    mock_pipe.expire.assert_any_call("msm:sync:uconns:42", 300)
    SyncEventService.unsubscribe(conn_id)
