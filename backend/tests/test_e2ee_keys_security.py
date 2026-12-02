"""Sicherheits-, CSRF-, Signatur-, Gruppen-Key- und Sync-Tests fuer E2EE-Schluessel (Paket 4A-4C)."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from dependencies import get_current_user, get_db, verify_csrf
from main import app
from models import E2eeAccountKeyVault, E2eeChatKey, Role, RolePermission, User
from services import e2ee_device_service
from services.auth_service import AuthService
from services.social import messages_service
from services.social_service import SocialService
from services.role_service import set_user_roles


def _rsa_jwk(marker: str = "A") -> str:
    return json.dumps({
        "kty": "RSA",
        "n": marker * 350,
        "e": "AQAB",
        "alg": "RSA-OAEP-256",
        "use": "enc",
        "key_ops": ["encrypt"],
    })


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
        "use": "sig",
        "key_ops": ["verify"],
    })
    return priv, jwk


def _unterschreibe(priv, daten: str) -> str:
    der = priv.sign(daten.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(der)
    return base64.b64encode(r.to_bytes(32, "big") + s.to_bytes(32, "big")).decode("ascii")


def _social_user(db: Session, username: str) -> User:
    user = AuthService.create_user(db, username, f"{username}@example.test", "StrongPass123!")
    user.email_verified = True
    role = db.query(Role).filter_by(name="e2ee-sec-messenger").first()
    if role is None:
        role = Role(name="e2ee-sec-messenger", is_system=False)
        db.add(role)
        db.flush()
        db.add(RolePermission(role_id=role.id, permission_key="messenger.use"))
        db.add(RolePermission(role_id=role.id, permission_key="teams.create"))
        db.commit()
    set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user


def _login_cookies(client: TestClient, username: str) -> tuple[dict, str]:
    res = client.post(
        "/api/auth/login",
        json={"username": username, "password": "StrongPass123!", "otp_code": None},
    )
    assert res.status_code == 200
    cookies = dict(res.cookies)
    return cookies, cookies.get("__Secure-csrf_token") or ""


def test_e2ee_account_and_chat_keys_enforce_csrf_and_persist_signatures(db: Session, clean_db):
    user = _social_user(db, "alice_csrf")
    dev1_priv, dev1_ecdsa = _ecdsa_paar()
    dev2_priv, dev2_ecdsa = _ecdsa_paar()
    dev1_rsa = _rsa_jwk("A")
    dev2_rsa = _rsa_jwk("B")

    e2ee_device_service.veroeffentlichen(db, user, "dev-00000001", dev1_rsa, "Dev1", dev1_ecdsa, familie="fam-1")
    e2ee_device_service.veroeffentlichen(db, user, "dev-00000002", dev2_rsa, "Dev2", dev2_ecdsa, familie="fam-2")
    sig_approve = _unterschreibe(
        dev1_priv,
        e2ee_device_service.freigabe_daten(user.id, "dev-00000002", dev2_rsa, dev2_ecdsa),
    )
    assert e2ee_device_service.bestaetigen(
        db, user, "dev-00000002", approver_device_id="dev-00000001", signature=sig_approve
    )

    _, acct_ecdsa = _ecdsa_paar()
    acct_rsa = _rsa_jwk("K")

    with TestClient(app) as client:
        cookies, csrf = _login_cookies(client, "alice_csrf")
        csrf_headers = {"X-CSRF-Token": csrf}

        # Negativ: PUT /e2ee/account ohne CSRF -> 403
        res_no_csrf = client.put(
            "/api/social/e2ee/account",
            json={
                "device_id": "dev-00000001",
                "public_key": acct_rsa,
                "signing_public_key": acct_ecdsa,
                "encrypted_bundle": "sv-e2ee-v1:bundle1",
            },
            cookies=cookies,
        )
        assert res_no_csrf.status_code == 403

        # Positiv: PUT /e2ee/account mit CSRF und bundle_signature
        res_pub = client.put(
            "/api/social/e2ee/account",
            json={
                "device_id": "dev-00000001",
                "public_key": acct_rsa,
                "signing_public_key": acct_ecdsa,
                "encrypted_bundle": "sv-e2ee-v1:bundle1",
                "bundle_signature": "sig-self-1",
            },
            cookies=cookies,
            headers=csrf_headers,
        )
        assert res_pub.status_code == 200
        self_vault = db.query(E2eeAccountKeyVault).filter_by(user_id=user.id, device_id="dev-00000001").first()
        assert self_vault is not None
        assert self_vault.bundle_signature == "sig-self-1"

        # Negativ: POST /e2ee/account/bundle/{target_device_id} ohne CSRF -> 403
        res_bundle_no_csrf = client.post(
            "/api/social/e2ee/account/bundle/dev-00000002",
            json={"encrypted_bundle": "sv-e2ee-v1:bundle2", "bundle_signature": "sig-bundle-1"},
            cookies=cookies,
            headers={"X-Device-Id": "dev-00000001"},
        )
        assert res_bundle_no_csrf.status_code == 403

        # Positiv: Bundle-Transfer speichert sender_device_id und bundle_signature
        res_bundle = client.post(
            "/api/social/e2ee/account/bundle/dev-00000002",
            json={"encrypted_bundle": "sv-e2ee-v1:bundle2", "bundle_signature": "sig-bundle-1"},
            cookies=cookies,
            headers={**csrf_headers, "X-Device-Id": "dev-00000001"},
        )
        assert res_bundle.status_code == 200

        own = client.get(
            "/api/social/e2ee/account/self/bundle?device_id=dev-00000002",
            cookies=cookies,
        )
        assert own.status_code == 200
        assert own.json()["sender_device_id"] == "dev-00000001"
        assert own.json()["bundle_signature"] == "sig-bundle-1"

        vault_row = db.query(E2eeAccountKeyVault).filter_by(user_id=user.id, device_id="dev-00000002").first()
        assert vault_row is not None
        assert vault_row.sender_device_id == "dev-00000001"
        assert vault_row.bundle_signature == "sig-bundle-1"

        # Gruppe anlegen fuer chat-keys CSRF & Signature-Check
        gruppe = SocialService.create_group(db, user)

        # Negativ: PUT /e2ee/chat-keys ohne CSRF -> 403
        res_ck_no_csrf = client.put(
            "/api/social/e2ee/chat-keys",
            json={
                "chat_type": "group",
                "chat_id": gruppe.id,
                "key_version": 1,
                "keys": [
                    {
                        "user_id": user.id,
                        "encrypted_chat_key": "sv-e2ee-v1:ck1",
                        "key_signature": "sig-ck-1",
                    }
                ],
            },
            cookies=cookies,
        )
        assert res_ck_no_csrf.status_code == 403

        # Positiv: PUT /e2ee/chat-keys speichert sender_user_id und key_signature
        res_ck = client.put(
            "/api/social/e2ee/chat-keys",
            json={
                "chat_type": "group",
                "chat_id": gruppe.id,
                "key_version": 1,
                "keys": [
                    {
                        "user_id": user.id,
                        "encrypted_chat_key": "sv-e2ee-v1:ck1",
                        "key_signature": "sig-ck-1",
                    }
                ],
            },
            cookies=cookies,
            headers=csrf_headers,
        )
        assert res_ck.status_code == 200

        res_list = client.get(
            f"/api/social/e2ee/chat-keys?chat_type=group&chat_id={gruppe.id}",
            cookies=cookies,
        )
        assert res_list.status_code == 200
        data = res_list.json()
        rows = data["keys"]
        assert len(rows) == 1
        assert rows[0]["sender_user_id"] == user.id
        assert rows[0]["key_signature"] == "sig-ck-1"


def test_group_leave_and_kick_purge_chat_keys_and_signal_rotation(db: Session, clean_db):
    owner = _social_user(db, "grp_owner")
    member1 = _social_user(db, "grp_mem1")
    member2 = _social_user(db, "grp_mem2")

    gruppe = SocialService.create_group(db, owner)
    SocialService.join_group_by_invite_code(db, member1, gruppe.invite_code)
    SocialService.join_group_by_invite_code(db, member2, gruppe.invite_code)

    messages_service.store_chat_keys(
        db,
        owner,
        "group",
        gruppe.id,
        1,
        [
            {"user_id": owner.id, "encrypted_chat_key": "k-owner", "key_signature": "sig-o"},
            {"user_id": member1.id, "encrypted_chat_key": "k-m1", "key_signature": "sig-m1"},
            {"user_id": member2.id, "encrypted_chat_key": "k-m2", "key_signature": "sig-m2"},
        ],
    )

    events: list[dict] = []
    with patch("services.social.gruppen.SyncEventService.publish", side_effect=lambda payload, **_: events.append(payload)):
        SocialService.leave_group(db, member1, gruppe.id)
        SocialService.kick_group_member(db, gruppe.id, member2.id, owner)

    remaining = db.query(E2eeChatKey).filter_by(chat_type="group", chat_id=gruppe.id).all()
    assert [r.user_id for r in remaining] == [owner.id]
    left_events = [e for e in events if e.get("type") in ("chat_group_member_left", "chat_group_member_kicked")]
    assert any(e.get("user_id") == member1.id and e.get("type") == "chat_group_member_left" for e in left_events)
    assert any(e.get("user_id") == member2.id and e.get("type") == "chat_group_member_kicked" for e in left_events)
    assert all(e.get("key_rotation_required") is True for e in left_events if e.get("type") == "chat_group_member_left")


def test_messages_incremental_sync_and_reaction_key_version(db: Session, clean_db):
    alice = _social_user(db, "msg_alice")
    bob = _social_user(db, "msg_bob")
    req = SocialService.send_friend_request(db, alice.id, bob.username)
    SocialService.accept_friend_request(db, bob.id, req["id"])
    chat = SocialService.ensure_direct_chat(db, alice.id, bob.id)

    messages_service.store_chat_keys(
        db,
        alice,
        "direct",
        chat.id,
        2,
        [
            {"user_id": alice.id, "encrypted_chat_key": "k-a2", "key_signature": "s-a2"},
            {"user_id": bob.id, "encrypted_chat_key": "k-b2", "key_signature": "s-b2"},
        ],
    )

    msg1 = messages_service.send_message(db, alice, "direct", chat.id, "uuid-inc-1", 2, "sv-e2ee-v1:m1")
    t_mid = datetime.now(timezone.utc) + timedelta(seconds=1)
    msg2 = messages_service.send_message(db, alice, "direct", chat.id, "uuid-inc-2", 2, "sv-e2ee-v1:m2")

    # Reaktion mit expliziter key_version (1 auf v2-Nachricht) und Default auf message.key_version (2)
    reacted = messages_service.set_reaction(db, bob, "uuid-inc-1", "sv-e2ee-v1:react1", key_version=1)
    assert reacted["reactions"][0]["key_version"] == 1
    default_reacted = messages_service.set_reaction(db, alice, "uuid-inc-2", "sv-e2ee-v1:react2")
    assert any(r["user_id"] == alice.id and r["key_version"] == 2 for r in default_reacted["reactions"])

    # msg1 hatte nach t_mid eine Reaktion -> updated_since filtert msg1 (neu aktualisiert) + msg2
    all_after = messages_service.list_messages(
        db, alice, "direct", chat.id, updated_since=datetime.fromisoformat(msg1["created_at"])
    )
    assert [m["client_uuid"] for m in all_after["messages"]] == ["uuid-inc-1", "uuid-inc-2"]

    future = datetime.now(timezone.utc) + timedelta(hours=1)
    assert messages_service.list_messages(db, alice, "direct", chat.id, updated_since=future)["messages"] == []
