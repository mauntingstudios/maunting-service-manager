from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy.orm import Session
from fastapi import HTTPException
from fastapi.testclient import TestClient

from uuid import uuid4
from models import User, UserAchievement, UserActivityTime, UserFriend, UserPresence, E2eeMessage, AiConversation, DirectChat, ChatGroup, ChatGroupMember
from services.achievement_service import AchievementService, ACHIEVEMENTS_CATALOG
from services.social_service import SocialService
from services.panel_settings_service import PanelSettingsService
from services.ai_action_errors import AiActionValidationError
from services.ai_proposals.lifecycle import create_proposal
from services import ai_proposal_service


# Die Schlüsselkennung im Kopf eines Gruppenumschlags: seit 09/2026 trägt
# `sv-e2ee-group-v1:` sie vor dem Chiffretext, weil ein Gerät mehrere
# Schlüsselgenerationen hält. Ein Umschlag ohne sie stammt aus der Zeit, als
# sich der Gruppenschlüssel aus der Gruppenkennung ableiten ließ, und wird
# beim Schreiben abgewiesen.
_GRUPPEN_KEY = "00112233445566ff."


def test_achievement_catalog_and_dynamic_rarity(db: Session, owner_user: User):
    """Prüft den Meilenstein-Katalog und die dynamische Seltenheitsberechnung."""
    catalog = AchievementService.get_catalog()
    # 104 bis 09/2026; neun ohne Funktion dahinter sind seither raus.
    assert len(catalog) == 95
    assert any(a["id"] == "starter_first_step" for a in catalog)
    assert any(a["id"] == "social_zero_knowledge" for a in catalog)
    assert any(a["id"] == "activity_hour_500" for a in catalog)

    # Schalte Meilenstein frei
    unlocked = AchievementService.unlock_achievement(db, owner_user.id, "starter_first_step")
    assert unlocked is True

    # Zweiter Freischaltversuch darf nicht erneut anlegen (Systemweit genau einmal)
    second_unlock = AchievementService.unlock_achievement(db, owner_user.id, "starter_first_step")
    assert second_unlock is False

    # Seltenheitsberechnung
    rarity = AchievementService.get_rarity_stats(db)
    assert "starter_first_step" in rarity
    assert rarity["starter_first_step"]["unlocked_count"] == 1
    assert "Nur von " in rarity["starter_first_step"]["rarity_text"]

    # User Achievements
    user_achs = AchievementService.get_user_achievements(db, owner_user.id)
    first_step = next(a for a in user_achs if a["id"] == "starter_first_step")
    assert first_step["unlocked"] is True
    assert first_step["unlocked_at"] is not None


def test_activity_time_tracking_and_auto_unlock(db: Session, owner_user: User):
    """Prüft die aktive Nutzungszeiterfassung und das automatische Freischalten über realistische Takte."""
    basis = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    owner_user.created_at = basis - timedelta(hours=3)
    db.commit()

    jetzt = basis
    # 6 x 300s (1800s) Allgemein mit jeweils 5 Minuten Wanduhr-Abstand
    for _ in range(6):
        res1 = AchievementService.record_activity_time(
            db, owner_user.id, "general", 300, now=jetzt
        )
        jetzt += timedelta(seconds=300)
    assert res1["total_seconds"] == 1800

    # Weitere 7 x 300s (2100s) KI-Chat -> 3900s (> 1 Stunde)
    for _ in range(7):
        res2 = AchievementService.record_activity_time(
            db, owner_user.id, "ai_chat", 300, now=jetzt
        )
        jetzt += timedelta(seconds=300)
    assert res2["total_seconds"] == 3900
    assert res2["total_hours"] >= 1.0

    # activity_hour_1 muss automatisch freigeschaltet sein
    record = db.query(UserAchievement).filter_by(
        user_id=owner_user.id, achievement_id="activity_hour_1"
    ).first()
    assert record is not None


def test_friends_workflow_and_handshake(db: Session):
    """Prüft Freundschaftsanfragen, Annahme, Ablehnung und Meilenstein 'social_handshake'."""
    u1 = User(username="alice", password_hash="hash1", is_active=True)
    u2 = User(username="bob", password_hash="hash2", is_active=True)
    db.add_all([u1, u2])
    db.commit()

    # Alice sendet Anfrage an Bob
    req_res = SocialService.send_friend_request(db, u1.id, "bob")
    assert req_res["status"] == "pending"
    # Senden ist kein Einverstaendnis: erst Bobs Annahme macht sie zu Freunden.
    assert SocialService.is_confirmed_friend(db, u1.id, u2.id) is False
    assert SocialService.get_friends(db, u1.id) == []

    # Bob sieht eingehende Anfrage
    requests = SocialService.get_requests(db, u2.id)
    assert len(requests["incoming"]) == 1
    assert requests["incoming"][0]["username"] == "alice"

    # Bob nimmt an
    acc_res = SocialService.accept_friend_request(db, u2.id, requests["incoming"][0]["id"])
    assert acc_res["status"] == "accepted"

    # Beide sind nun Freunde
    assert SocialService.is_confirmed_friend(db, u1.id, u2.id) is True
    alice_friends = SocialService.get_friends(db, u1.id)
    assert len(alice_friends) == 1
    assert alice_friends[0]["username"] == "bob"

    # Achievement 'social_handshake' muss für beide freigeschaltet sein
    assert db.query(UserAchievement).filter_by(user_id=u1.id, achievement_id="social_handshake").first() is not None
    assert db.query(UserAchievement).filter_by(user_id=u2.id, achievement_id="social_handshake").first() is not None


def test_gespiegelte_freundschaft_ergibt_einen_eintrag(db: Session):
    """Eine Freundschaft in beiden Richtungen bleibt ein Freund.

    ``user_friends`` ist je Richtung eindeutig: ``(a, b)`` und ``(b, a)`` sind
    zwei erlaubte Zeilen, und beide passen auf die Abfrage der Freundesliste.
    Auf der Dev-Instanz lag am 20.09.2026 genau so ein Paar, und der Messenger
    zeigte jeden Freund zweimal.
    """
    anna = User(username="anna_spiegel", password_hash="hash", is_active=True)
    bert = User(username="bert_spiegel", password_hash="hash", is_active=True)
    db.add_all([anna, bert])
    db.commit()

    db.add_all(
        [
            UserFriend(user_id=anna.id, friend_id=bert.id, status="accepted"),
            UserFriend(user_id=bert.id, friend_id=anna.id, status="accepted"),
        ]
    )
    db.commit()

    assert [f["user_id"] for f in SocialService.get_friends(db, anna.id)] == [bert.id]
    # Aus der Gegenrichtung gilt dasselbe.
    assert [f["user_id"] for f in SocialService.get_friends(db, bert.id)] == [anna.id]


def _gespiegeltes_paar(db: Session, name_a: str, name_b: str) -> tuple[User, User]:
    """Zwei Konten mit einer Freundschaft, die in beiden Richtungen eingetragen ist."""
    a = User(username=name_a, password_hash="hash", is_active=True)
    b = User(username=name_b, password_hash="hash", is_active=True)
    db.add_all([a, b])
    db.commit()
    db.add_all(
        [
            UserFriend(user_id=a.id, friend_id=b.id, status="accepted"),
            UserFriend(user_id=b.id, friend_id=a.id, status="accepted"),
        ]
    )
    db.commit()
    return a, b


def test_entfernen_loest_auch_die_gespiegelte_freundschaft(db: Session):
    """Entfernen muss die Beziehung beenden, nicht nur eine ihrer Zeilen."""
    a, b = _gespiegeltes_paar(db, "anna_entfernt", "bert_entfernt")

    SocialService.remove_friend(db, a.id, b.id)

    assert SocialService.is_confirmed_friend(db, a.id, b.id) is False
    assert db.query(UserFriend).filter(UserFriend.user_id.in_([a.id, b.id])).count() == 0


def test_blockieren_laesst_keine_freundschaftszeile_stehen(db: Session):
    """Wer blockiert ist, darf über keine zweite Zeile Freund bleiben.

    ``social_privacy="friends"`` hängt an ``is_confirmed_friend``: bliebe die
    Spiegelzeile auf "accepted" stehen, sähe der Blockierte das Profil weiter.
    """
    a, b = _gespiegeltes_paar(db, "anna_blockiert", "bert_blockiert")

    SocialService.block_user(db, a.id, b.id)

    zeilen = db.query(UserFriend).filter(UserFriend.user_id.in_([a.id, b.id])).all()
    assert [(z.user_id, z.friend_id, z.status) for z in zeilen] == [(a.id, b.id, "blocked")]
    assert SocialService.is_confirmed_friend(db, a.id, b.id) is False


def _sperre(db: Session, name_a: str, name_b: str) -> tuple[User, User]:
    """Zwei Konten; das erste hat das zweite blockiert."""
    a = User(username=name_a, password_hash="hash", is_active=True)
    b = User(username=name_b, password_hash="hash", is_active=True)
    db.add_all([a, b])
    db.commit()
    SocialService.block_user(db, a.id, b.id)
    return a, b


def test_blockierter_hebt_sperre_nicht_ueber_freund_entfernen_auf(db: Session):
    a, b = _sperre(db, "anna_sperrt_1", "bert_gesperrt_1")

    with pytest.raises(HTTPException) as fehler:
        SocialService.remove_friend(db, b.id, a.id)
    assert fehler.value.status_code == 404
    sperre = db.query(UserFriend).filter_by(user_id=a.id, friend_id=b.id).one()
    # Auch über die Zeilenkennung, die `remove_friend` ebenfalls annimmt.
    with pytest.raises(HTTPException):
        SocialService.remove_friend(db, b.id, sperre.id)
    assert SocialService.is_blocked(db, a.id, b.id) is True


def test_blockierter_hebt_sperre_nicht_ueber_anfrage_ablehnen_auf(db: Session):
    a, b = _sperre(db, "anna_sperrt_2", "bert_gesperrt_2")
    sperre = db.query(UserFriend).filter_by(user_id=a.id, friend_id=b.id).one()

    with pytest.raises(HTTPException) as fehler:
        SocialService.decline_or_cancel_request(db, b.id, sperre.id)
    assert fehler.value.status_code == 404
    assert SocialService.is_blocked(db, a.id, b.id) is True


def test_gegensperre_zieht_die_fremde_sperre_nicht_an_sich(db: Session):
    """Blockiert der Blockierte zurück und hebt seine Sperre wieder auf,
    bleibt die ursprüngliche Sperre stehen."""
    a, b = _sperre(db, "anna_sperrt_3", "bert_gesperrt_3")

    SocialService.block_user(db, b.id, a.id)
    SocialService.unblock_user(db, b.id, a.id)

    assert SocialService.is_blocked(db, a.id, b.id) is True
    assert [r["user_id"] for r in SocialService.get_blocked_users(db, a.id)] == [b.id]
    with pytest.raises(HTTPException):
        SocialService.send_friend_request(db, b.id, a.username)


def test_blockierender_hebt_eigene_sperre_auf(db: Session):
    a, b = _sperre(db, "anna_sperrt_4", "bert_gesperrt_4")

    assert SocialService.unblock_user(db, b.id, a.id) is False
    assert SocialService.unblock_user(db, a.id, b.id) is True
    assert SocialService.is_blocked(db, a.id, b.id) is False


def test_privacy_three_tier_model(db: Session):
    """Prüft das 3-Stufen-Modell (private, friends, public)."""
    owner = User(username="charlie", password_hash="hash3", is_active=True, social_privacy="private")
    friend = User(username="dave", password_hash="hash4", is_active=True)
    stranger = User(username="eve", password_hash="hash5", is_active=True)
    db.add_all([owner, friend, stranger])
    db.commit()

    # Freundschaft zwischen charlie und dave
    SocialService.send_friend_request(db, owner.id, "dave")
    req = db.query(UserFriend).filter_by(user_id=owner.id, friend_id=friend.id).first()
    req.status = "accepted"
    db.commit()

    # 1. Privat: Weder Freund noch Fremder dürfen Details sehen
    prof_friend = SocialService.get_profile(db, friend.id, owner)
    assert prof_friend["restricted"] is True
    assert prof_friend["stats"] is None
    assert prof_friend["presence"] is None

    prof_stranger = SocialService.get_profile(db, stranger.id, owner)
    assert prof_stranger["restricted"] is True
    assert prof_stranger["presence"] is None

    prof_self = SocialService.get_profile(db, owner.id, owner)
    assert prof_self["restricted"] is False
    assert prof_self["stats"] is not None
    assert prof_self["presence"] is not None

    # 2. Friends: Freund darf sehen, Fremder nicht
    SocialService.update_privacy(db, owner.id, "friends")
    prof_friend_2 = SocialService.get_profile(db, friend.id, owner)
    assert prof_friend_2["restricted"] is False
    assert prof_friend_2["stats"] is not None
    assert prof_friend_2["presence"] is not None

    prof_stranger_2 = SocialService.get_profile(db, stranger.id, owner)
    assert prof_stranger_2["restricted"] is True
    assert prof_stranger_2["presence"] is None  # Kein Presence-Leak an Fremde!

    # 3. Public: Jeder darf sehen
    SocialService.update_privacy(db, owner.id, "public")
    prof_stranger_3 = SocialService.get_profile(db, stranger.id, owner)
    assert prof_stranger_3["restricted"] is False
    assert prof_stranger_3["stats"] is not None
    assert prof_stranger_3["presence"] is not None


def test_operator_master_toggle_disables_social(db: Session, client: TestClient, owner_user: User):
    """Prüft den globalen Betreiber-Schalter (social_enabled)."""
    # Deaktiviere Social-System
    PanelSettingsService.set("social_enabled", "false", db)

    assert SocialService.is_social_enabled(db) is False

    with pytest.raises(Exception) as exc_info:
        SocialService.assert_social_enabled(db)
    assert "deaktiviert" in str(exc_info.value.detail)

    # Re-aktiviere
    PanelSettingsService.set("social_enabled", "true", db)
    assert SocialService.is_social_enabled(db) is True


def test_die_ki_kann_keine_nachricht_mehr_senden(db: Session, owner_user: User):
    """Der Server erzeugt kein Chiffretext mehr — auch nicht im Auftrag der KI.

    Bis 09/2026 bildete `_ausfuehren_message_friend` den Kanalschlüssel selbst
    (`sha256("msm:dm:key:<a>:<b>")`), verschlüsselte den Nachrichtentext und legte
    ihn in die Mailbox. Beide Zutaten kannte der Server, er konnte also jede so
    entstandene Nachricht wieder öffnen. Das war keine
    Ende-zu-Ende-Verschlüsselung, sondern eine, die niemanden aussperrte.

    Die drei Werkzeuge sind ersatzlos entfernt. Dieser Test hält fest, dass sie
    nicht zurückkommen, ohne dass es jemand merkt.
    """
    from services.ai_proposals import lifecycle
    from services import ai_tool_registry

    entfernt = ("propose_message_friend", "propose_message_contact", "propose_message_group")

    for name in entfernt:
        assert name not in lifecycle._AUSFUEHRUNGEN, f"{name} hat wieder einen Ausführer"
        assert name not in ai_tool_registry.WERKZEUGE, f"{name} steht wieder im Katalog"

    conv = AiConversation(id=str(uuid4()), user_id=owner_user.id, title="Test Chat", kind="primary")
    db.add(conv)
    db.commit()

    with pytest.raises(AiActionValidationError):
        create_proposal(
            db,
            user=owner_user,
            conversation=conv,
            correlation_id=str(uuid4()),
            tool_name="propose_message_friend",
            arguments={"friend_username": "frank", "message_text": "Hallo", "rationale": "Test"},
        )

    # Und nichts davon hat eine Mailbox berührt.
    assert db.query(E2eeMessage).count() == 0


def test_kein_serverseitiger_kanalschluessel_mehr_im_code():
    """Die Ableitung selbst muss aus dem Produktivcode verschwunden sein.

    Ein Test gegen die Registrierung allein genügt nicht: die Funktionen könnten
    ohne Werkzeug weiterleben und von irgendwo sonst aufgerufen werden.
    """
    import pathlib

    wurzel = pathlib.Path(__file__).resolve().parent.parent
    treffer = []
    for datei in wurzel.rglob("*.py"):
        if "tests" in datei.parts or "migrations" in datei.parts:
            continue
        text = datei.read_text(encoding="utf-8", errors="ignore")
        if 'f"msm:dm:key:' in text or 'f"msm:group:key:' in text:
            treffer.append(str(datei.relative_to(wurzel)))
    assert treffer == [], f"Serverseitige Kanalableitung noch vorhanden in: {treffer}"


def test_presence_offline_timeout(db: Session, owner_user: User):
    """Ohne Lebenszeichen gilt ein Gerät nach 120 s als geschlossen."""
    from datetime import datetime, timedelta, timezone, timedelta
    from models import UserPresenceSession

    # 1. Frische Sitzung -> online, mit Client und Plattform
    SocialService.upsert_session(
        db,
        owner_user.id,
        geraet="geraet-test-1",
        client="mss",
        plattform="desktop",
        zustand="online",
        activity_key="panel",
        vorn=True,
    )
    pres = SocialService.get_presence(db, owner_user.id)
    assert pres["status"] == "online"
    assert pres["device_type"] == "desktop"
    assert pres["client"] == "mss"
    assert pres["activity_key"] == "panel"

    # 2. Veraltetes Lebenszeichen (200 Sekunden her) -> offline, ohne Plattform
    sitzung = db.query(UserPresenceSession).filter_by(user_id=owner_user.id).first()
    sitzung.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=200)
    db.commit()

    pres_after = SocialService.get_presence(db, owner_user.id)
    assert pres_after["status"] == "offline"
    # Wer offline ist, hat auch keine Plattform und keine Aktivität.
    assert pres_after["client"] is None
    assert pres_after["activity_key"] is None
    assert pres_after["device_type"] == "web"

    # 3. Nicht existierender Benutzer -> offline
    missing_pres = SocialService.get_presence(db, user_id=999999)
    assert missing_pres["status"] == "offline"
    assert missing_pres["updated_at"] is None


def test_chat_group_create_join_invite(db: Session, owner_user: User, regular_user: User) -> None:
    # 1. Gruppe erstellen
    group = SocialService.create_group(db, user=owner_user)
    assert group.id is not None
    # Seit Stufe 6 legt der Server keinen Namen mehr ab, und seit Stufe 6c gibt
    # es die Spalte nicht einmal mehr. Was er zu einer Gruppe weiss, ist ihre
    # Kennung, ihr Gruender und ihr Einladungscode.
    assert not hasattr(group, "name")
    assert len(group.invite_code) >= 16
    assert group.owner_user_id == owner_user.id

    # 2. Öffentliche Einladung abrufen (ohne Auth)
    invite_info = SocialService.get_group_by_invite_code(db, group.invite_code)
    assert invite_info.id == group.id
    # Ein Einladungscode fuehrt zu einer Gruppe, nicht zu ihrem Namen. Was der
    # Eingeladene sieht, steht in der verschluesselten Karte
    # (`test_gruppen_einladungskarte.py`) und geht nur mit dem Schluessel aus
    # dem Link auf.
    assert not hasattr(invite_info, "name")

    # 3. Zweiter Nutzer tritt über Einladungslink bei
    joined_group = SocialService.join_group_by_invite_code(db, regular_user, group.invite_code)
    assert joined_group.id == group.id

    # Gruppen auflisten
    owner_groups = SocialService.list_user_groups(db, owner_user.id)
    assert len(owner_groups) == 1
    assert owner_groups[0]["member_count"] == 2
    assert owner_groups[0]["role"] == "owner"

    regular_groups = SocialService.list_user_groups(db, regular_user.id)
    assert len(regular_groups) == 1
    assert regular_groups[0]["role"] == "member"

    # 4. Zweite Gruppe erstellen (unbegrenzt)
    group2 = SocialService.create_group(db, user=owner_user)
    all_groups = SocialService.list_user_groups(db, owner_user.id)
    assert len(all_groups) == 2

    # 6. Nicht-Eigentümer darf nicht löschen
    with pytest.raises(Exception) as excinfo:
        SocialService.delete_group(db, regular_user, group.id)
    assert "403" in str(excinfo.value) or "Eigentümer" in str(excinfo.value)

    # 7. Eigentümer löscht Gruppe
    SocialService.delete_group(db, owner_user, group.id)
    after_delete = SocialService.list_user_groups(db, owner_user.id)
    assert len(after_delete) == 1
    assert after_delete[0]["id"] == group2.id


def test_chat_stories_creation_and_expiration(db: Session, owner_user: User, regular_user: User) -> None:
    # 1. Beiden Nutzern Freundschaft geben
    req = SocialService.send_friend_request(db, owner_user.id, regular_user.username)
    SocialService.accept_friend_request(db, regular_user.id, req["id"])

    # 1b. Avatar-Rahmen ausrüsten -> muss in Stories mitgeliefert werden
    from models import CosmeticItem, UserCosmetic

    frame = CosmeticItem(
        slug=f"story-frame-{uuid4().hex[:6]}",
        title="Story Rahmen",
        kind="avatar_frame",
        file_name="story_frame.webp",
        static_file_name="story_frame_static.webp",
        is_animated=False,
        width=512,
        height=512,
        active=True,
        created_by=owner_user.id,
    )
    db.add(frame)
    db.flush()
    db.add(UserCosmetic(user_id=owner_user.id, cosmetic_id=frame.id, source="admin"))
    owner_user.equipped_frame_id = frame.id
    db.commit()

    # 2. Story anlegen
    story = SocialService.create_story(
        db,
        user=owner_user,
        content="Guten Morgen Panel!",
        media_url=None,
        background="gradient-1",
    )
    assert story.id is not None
    assert story.expires_at > story.created_at

    # 3. Freund sieht die aktive Story inkl. Avatar-Rahmen
    stories = SocialService.list_active_stories(db, regular_user.id)
    assert len(stories) >= 1
    my_story = next(s for s in stories if s["id"] == story.id)
    assert my_story["content"] == "Guten Morgen Panel!"
    assert my_story["username"] == owner_user.username
    assert my_story["is_self"] is False
    assert my_story["avatar_frame_url"] == f"/api/cosmetics/{frame.id}/asset"

    # 4. Ersteller sieht sie mit is_self=True
    owner_stories = SocialService.list_active_stories(db, owner_user.id)
    own = next(s for s in owner_stories if s["id"] == story.id)
    assert own["is_self"] is True

    # 5. Story löschen
    SocialService.delete_story(db, owner_user, story.id)
    assert not any(s["id"] == story.id for s in SocialService.list_active_stories(db, owner_user.id))


def test_chat_group_roles_and_permissions(db: Session, owner_user: User, regular_user: User) -> None:
    # 1. Gruppe erstellen
    group = SocialService.create_group(db, user=owner_user)
    SocialService.join_group_by_invite_code(db, regular_user, group.invite_code)

    # 2. Rolle von regular_user zu Moderator befördern mit Rechten
    updated = SocialService.update_member_role_permissions(
        db,
        group_id=group.id,
        target_user_id=regular_user.id,
        role="moderator",
        permissions="send_messages,delete_messages,kick_members",
        caller=owner_user,
    )
    assert updated["role"] == "moderator"
    assert "kick_members" in updated["permissions"]

    # 3. Standard-Gruppenrechte für @everyone anpassen
    updated_grp = SocialService.update_group_default_permissions(
        db,
        group_id=group.id,
        default_permissions="send_messages,invite_members,delete_messages",
        caller=owner_user,
    )
    assert "delete_messages" in updated_grp.default_permissions

    # 4. Nicht-Admin darf keine Rollen ändern
    with pytest.raises(Exception) as exc:
        SocialService.update_member_role_permissions(
            db,
            group_id=group.id,
            target_user_id=owner_user.id,
            role="member",
            permissions=None,
            caller=regular_user,
        )
    assert "403" in str(exc.value)

    # 5. Moderator mit kick_members darf Mitglied kicken (wir fügen einen 3. Nutzer hinzu)
    user3 = User(
        username="third_user",
        email="third@example.com",
        password_hash="hashed",
        is_active=True,
    )
    db.add(user3)
    db.commit()
    SocialService.join_group_by_invite_code(db, user3, group.invite_code)

    # Regular_user kickt user3
    SocialService.kick_group_member(
        db,
        group_id=group.id,
        target_user_id=user3.id,
        caller=regular_user,
    )

    members = SocialService.list_user_groups(db, owner_user.id)[0]["members"]
    assert not any(m["user_id"] == user3.id for m in members)


def test_public_profiles_discovery(db: Session, owner_user: User, regular_user: User) -> None:
    """Prüft die Auffindbarkeit von Benutzern mit öffentlicher Privatsphäre."""
    owner_user.social_privacy = "public"
    regular_user.social_privacy = "friends"

    user_pub = User(
        username="public_sam",
        email="sam@example.com",
        password_hash="hash_sam",
        is_active=True,
        social_privacy="public",
    )
    db.add(user_pub)
    db.commit()

    # Aus Sicht von owner_user
    profiles = SocialService.get_public_profiles(db, viewer_user_id=owner_user.id)
    usernames = [p["username"] for p in profiles]
    assert "public_sam" in usernames
    assert regular_user.username not in usernames  # Da nur friends
    assert owner_user.username not in usernames   # Da viewer_id gefiltert

    # Suche mit Filter
    filtered = SocialService.get_public_profiles(db, viewer_user_id=owner_user.id, search="sam")
    assert len(filtered) == 1
    assert filtered[0]["username"] == "public_sam"


def test_die_ki_hat_keinen_zugang_zum_messenger(db: Session, owner_user: User) -> None:
    """Die KI kommt an den Messenger nicht heran — nicht per Prompt, sondern gar nicht.

    Senden fiel zuerst (die drei `propose_message_*` verschlüsselten
    serverseitig), Lesen folgte 09/2026: `search_messenger_contacts` und
    `search_messenger_groups` sind mitsamt ihrem Kontaktauflöser entfernt. Der
    Auflöser las dafür Gedächtniseinträge, um „bester Freund" auf ein Konto
    abzubilden — eine Brücke zwischen zwei Bereichen, die einander nichts
    angehen.

    Geprüft wird die Abwesenheit auf allen vier Ebenen, auf denen ein Werkzeug
    entstehen kann: Katalog, Angebot an das Modell, Handler und Recht. Ein
    Prompt ist hier ausdrücklich **kein** Nachweis: er beschreibt nur, was der
    Fall ist, und ein Modell kann sich über Text hinwegsetzen. Über einen
    fehlenden Handler nicht.
    """
    from services import ai_tool_registry
    from services.ai_action_service import _execute_global_read_tool, provider_tool_definitions
    from services.ai_tools.base import AiActionValidationError
    from services import permission_catalog
    from models import ChatGroup, ChatGroupMember

    verboten = (
        "search_messenger_contacts",
        "search_messenger_groups",
        "propose_message_friend",
        "propose_message_contact",
        "propose_message_group",
    )

    # 1. Katalog: kein Eintrag.
    for name in verboten:
        assert name not in ai_tool_registry.WERKZEUGE, f"{name} steht wieder im Katalog"

    # 2. Angebot: das Modell sieht kein Werkzeug, das nach Messenger klingt.
    angeboten = {w["function"]["name"] for w in provider_tool_definitions()}
    assert angeboten.isdisjoint(verboten)
    assert not [n for n in angeboten if "messenger" in n], sorted(angeboten)

    # 3. Handler: es gibt echte Kontakte und eine echte Gruppe, und trotzdem
    #    führt kein Aufruf irgendwohin. Das ist der Teil, der auch dann hält,
    #    wenn ein Modell den Namen frei erfindet.
    alice = User(username="alice_wonder", password_hash="hasha", is_active=True)
    db.add(alice)
    db.commit()
    db.add(UserFriend(user_id=owner_user.id, friend_id=alice.id, status="accepted"))
    gruppe = ChatGroup(owner_user_id=owner_user.id, invite_code="testinv123")
    db.add(gruppe)
    db.commit()
    db.add_all([
        ChatGroupMember(group_id=gruppe.id, user_id=owner_user.id, role="admin"),
        ChatGroupMember(group_id=gruppe.id, user_id=alice.id, role="member"),
    ])
    db.commit()

    for name in ("search_messenger_contacts", "search_messenger_groups"):
        with pytest.raises(AiActionValidationError):
            _execute_global_read_tool(
                db, user=owner_user, tool_name=name, arguments={"query": "alice"}
            )

    # 4. Recht: `ai.social.message_friend` ist aus dem Katalog raus. Ein Recht
    #    ohne Abnehmer ist ein Versprechen, das niemand einlöst.
    rechte = set(permission_catalog.ALL_KEYS)
    assert "ai.social.message_friend" not in rechte
    assert not [k for k in rechte if k.startswith("ai.social.")], sorted(rechte)

    # 5. Der Kontaktauflöser ist weg, nicht bloß unbenutzt.
    with pytest.raises(ModuleNotFoundError):
        __import__("services.social_matching_service")

    # Und nichts davon hat einen Umschlag erzeugt.
    assert db.query(E2eeMessage).count() == 0


def test_e2ee_security_public_key_validation(db: Session, owner_user: User):
    """Prüft die Validierung von Public Keys: Private Parameter, zu kurze Schlüssel und falsche Typen werden abgewiesen."""
    import json
    from fastapi import HTTPException
    from schemas.social import validate_rsa_public_key_jwk

    # 1. Privater Parameter 'd' im Public Key -> Sicherheitsverletzung
    leak_d = json.dumps({
        "kty": "RSA",
        "n": "A" * 350,
        "e": "AQAB",
        "d": "private-key-exponent-leak",
    })
    with pytest.raises(ValueError) as exc_d:
        validate_rsa_public_key_jwk(leak_d)
    assert "Sicherheitsverletzung" in str(exc_d.value)
    assert "(d)" in str(exc_d.value)

    # 2. RFC 7517 private Parameter 'dmp1' / 'dmq1' -> abgewiesen
    leak_crt = json.dumps({
        "kty": "RSA",
        "n": "A" * 350,
        "e": "AQAB",
        "dmp1": "crt-exponent",
    })
    with pytest.raises(ValueError) as exc_crt:
        validate_rsa_public_key_jwk(leak_crt)
    assert "Sicherheitsverletzung" in str(exc_crt.value)

    # 3. Zu kleiner Modulus (< 2048 Bit) -> abgewiesen
    weak_key = json.dumps({
        "kty": "RSA",
        "n": "A" * 100,
        "e": "AQAB",
    })
    with pytest.raises(ValueError) as exc_weak:
        validate_rsa_public_key_jwk(weak_key)
    assert "Unsichere Schlüssellänge" in str(exc_weak.value)

    # 4. Nicht-RSA Schlüssel (z. B. oct) -> abgewiesen
    oct_key = json.dumps({
        "kty": "oct",
        "k": "shared-secret",
    })
    with pytest.raises(ValueError) as exc_oct:
        validate_rsa_public_key_jwk(oct_key)
    assert "Ungültiger Schlüsseltyp" in str(exc_oct.value)

    # 5. Algorithm Confusion: alg='none' oder Signatur-Algorithmen
    alg_none = json.dumps({
        "kty": "RSA",
        "n": "A" * 350,
        "e": "AQAB",
        "alg": "none",
    })
    with pytest.raises(ValueError) as exc_none:
        validate_rsa_public_key_jwk(alg_none)
    assert "Sicherheitsverletzung" in str(exc_none.value)
    assert "none" in str(exc_none.value)

    # 6. Unzulässiger Key-Einsatz: use='sig' oder key_ops mit signieren
    sig_use = json.dumps({
        "kty": "RSA",
        "n": "A" * 350,
        "e": "AQAB",
        "use": "sig",
    })
    with pytest.raises(ValueError) as exc_sig:
        validate_rsa_public_key_jwk(sig_use)
    assert "Schlüsselverwendung" in str(exc_sig.value)

    # 7. Derselbe Riegel am Geraetedienst: ein Client, der versehentlich seinen
    #    privaten Teil veroeffentlicht, wird gestoppt statt gespeichert.
    from services import e2ee_device_service
    with pytest.raises(ValueError):
        e2ee_device_service.veroeffentlichen(
            db, owner_user, device_id="a1b2c3d4e5f60718", public_key_jwk=leak_d
        )


def test_activity_ping_anti_abuse_limits_and_reconciliation(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict
):
    """Negativ- & Grenzfalltests gegen Aktivitätszeit-Flooding, Kontoalter und Altbestände."""
    csrf = {"X-CSRF-Token": owner_cookies.get("__Secure-csrf_token", "")}

    # 1. Negativ: Ungültige Kategorie (400) & ungültige Sekunden (422)
    bad_cat = client.post(
        "/api/social/activity/ping",
        json={"category": "hacked_category", "seconds": 30},
        cookies=owner_cookies,
        headers=csrf,
    )
    assert bad_cat.status_code == 400

    for bad_sec in (0, -15, 301, 99999, True):
        bad_res = client.post(
            "/api/social/activity/ping",
            json={"category": "general", "seconds": bad_sec},
            cookies=owner_cookies,
            headers=csrf,
        )
        assert bad_res.status_code == 422

    # 2. Kontoalter-Deckel: 120s altes Konto darf beim ersten Ping max. 120s gutschreiben (nicht 300s)
    now = datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc)
    owner_user.created_at = now - timedelta(seconds=120)
    db.commit()

    first = AchievementService.record_activity_time(db, owner_user.id, "general", 300, now=now)
    assert first["credited_seconds"] == 120
    # 45 Sekunden später sind trotz 300s-Anfrage höchstens 45s weitere Zeit zulässig
    capped_by_age = AchievementService.record_activity_time(
        db, owner_user.id, "ai_chat", 300, now=now + timedelta(seconds=45)
    )
    assert capped_by_age["credited_seconds"] == 45
    assert capped_by_age["total_seconds"] == 165

    # 3. Flooding über mehrere Kategorien innerhalb von 0s Wanduhrzeit bringt 0s Extra-Gutschrift
    owner_user.created_at = now - timedelta(days=30)
    db.commit()
    flood_ok = AchievementService.record_activity_time(
        db, owner_user.id, "general", 300, now=now + timedelta(minutes=10)
    )
    assert flood_ok["credited_seconds"] == 300
    for cat in ("general", "ai_chat", "server_admin", "command_exec"):
        spam = AchievementService.record_activity_time(
            db, owner_user.id, cat, 300, now=now + timedelta(minutes=10)
        )
        assert spam["credited_seconds"] == 0

    # 4. Tageslimit (max. 14h pro Kalendertag über alle Kategorien)
    for r in db.query(UserActivityTime).filter_by(user_id=owner_user.id).all():
        r.daily_seconds = 0
    row = db.query(UserActivityTime).filter_by(user_id=owner_user.id, category="general").one()
    row.daily_date = (now + timedelta(hours=1)).date()
    row.daily_seconds = 14 * 3600 - 120
    row.last_active_at = now + timedelta(hours=1)
    db.commit()

    near_cap = AchievementService.record_activity_time(
        db, owner_user.id, "server_admin", 300, now=now + timedelta(hours=1, minutes=5)
    )
    assert near_cap["credited_seconds"] == 120
    at_cap = AchievementService.record_activity_time(
        db, owner_user.id, "general", 300, now=now + timedelta(hours=1, minutes=10)
    )
    assert at_cap["credited_seconds"] == 0

    # Nächster Tag gibt wieder Budget frei
    next_day = AchievementService.record_activity_time(
        db, owner_user.id, "general", 60, now=now + timedelta(days=1, minutes=5)
    )
    assert next_day["credited_seconds"] == 60

    # 5. Bestands-Korrektur (reconcile_account_xp_integrity): überzogene Stunden & unmögliche Streaks bereinigen
    owner_user.created_at = now - timedelta(hours=2)
    row.seconds = 600 * 3600  # 600 Stunden auf einem 2h alten Konto
    db.add(UserAchievement(user_id=owner_user.id, achievement_id="activity_hour_500"))
    db.add(UserAchievement(user_id=owner_user.id, achievement_id="social_streak_100"))
    db.commit()

    summary = AchievementService.reconcile_account_xp_integrity(db, now=now)
    assert summary["users_clamped"] >= 1
    assert summary["achievements_revoked"] >= 2
    db.expire_all()
    total_after = sum(
        r.seconds for r in db.query(UserActivityTime).filter_by(user_id=owner_user.id).all()
    )
    assert total_after <= 2 * 3600
    assert (
        db.query(UserAchievement)
        .filter_by(user_id=owner_user.id, achievement_id="activity_hour_500")
        .first()
        is None
    )
    assert (
        db.query(UserAchievement)
        .filter_by(user_id=owner_user.id, achievement_id="social_streak_100")
        .first()
        is None
    )
