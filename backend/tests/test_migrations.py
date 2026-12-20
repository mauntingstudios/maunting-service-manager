"""Tests fuer einzelne Alembic-Migrationen mit Datenumwandlung.

Jeder Test baut sein Schema in einer eigenen, leeren PostgreSQL-Datenbank
(`pg_wegwerf`), stempelt es auf `head`, faehrt auf den Stand vor der
Migration zurueck, legt Bestandszeilen an und prueft Hin- und Rueckweg.
"""
from __future__ import annotations

import pytest


# ── 20260819_01 — Gedächtnisvektoren von JSON auf float32-Bytes ─────────────


def _memory_migration_config(backend_dir):
    from alembic.config import Config

    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "migrations"))
    return config





def test_stored_vectors_are_repacked_without_the_embedding_model(pg_wegwerf):
    """Der Bestand wechselt das Format, ohne dass jemand rechnen muss.

    Die Umrechnung ist das eigentliche Versprechen dieser Migration: dieselben
    Zahlen, andere Form. Sie muss deshalb ohne das Embeddingmodell auskommen —
    ein Betreiber muss die 507 MB nicht installiert haben, um sein Gedächtnis
    schnell zu bekommen. Der zweite Teil des Versprechens ist die alte Spalte:
    sie bleibt stehen, damit das Panel zwischen Code-Update und diesem Lauf
    nicht blind wird und ein Rückbau möglich bleibt.
    """
    import json
    import struct
    from array import array
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("memory-vektor")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20260818_04")

        spalten = {c["name"] for c in inspect(engine).get_columns("ai_memory_entries")}
        assert "embedding_bytes" not in spalten, "Vorbedingung: der Stand vor 20260819_01"

        # Drei Bestandszeilen: eine gute, eine mit halbem Vektor und eine ohne.
        # Die beiden letzten dürfen die Migration nicht anhalten — und sie
        # dürfen auch nicht geraten werden.
        werte = [0.5, -0.25, 0.125] + [0.0] * 253
        with engine.begin() as conn:
            for kennung, vektor_json in (
                ("aaa", json.dumps(werte)),
                ("bbb", json.dumps([0.1, 0.2, 0.3])),
                ("ccc", None),
            ):
                conn.execute(
                    text(
                        "INSERT INTO ai_memory_entries "
                        "(id, scope, scope_identity, key, value_encrypted, origin, "
                        " aad_version, use_count, embedding_json, embedding_model, "
                        " created_at, updated_at) "
                        "VALUES (:id, 'user', 'user:1', :key, 'x', 'user', 2, 0, "
                        " :vektor, 'potion-multilingual-128M', "
                        " '2026-08-19 00:00:00', '2026-08-19 00:00:00')"
                    ),
                    {"id": kennung, "key": f"k-{kennung}", "vektor": vektor_json},
                )

        command.upgrade(config, "20260819_01")

        with engine.connect() as conn:
            zeilen = {
                zeile.id: (zeile.embedding_bytes, zeile.embedding_json)
                for zeile in conn.execute(
                    text(
                        "SELECT id, embedding_bytes, embedding_json "
                        "FROM ai_memory_entries"
                    )
                ).fetchall()
            }

        gepackt, alt = zeilen["aaa"]
        gepackt = bytes(gepackt)  # psycopg2 liefert bytea als memoryview
        assert gepackt == struct.pack("<256f", *werte), "andere Zahlen als vorher"
        assert alt is not None, "die alte Spalte trägt den Rückbau und die Übergangszeit"
        assert list(array("f", gepackt)) == werte
        # Ein halber Vektor wird übersprungen, nicht aufgefüllt: geraten
        # wären 253 Nullen, und die beschrieben einen anderen Text.
        assert zeilen["bbb"][0] is None
        assert zeilen["ccc"][0] is None

        command.downgrade(config, "20260818_04")
        with engine.connect() as conn:
            uebrig = conn.execute(
                text("SELECT embedding_json FROM ai_memory_entries WHERE id = 'aaa'")
            ).scalar()
        spalten = {c["name"] for c in inspect(engine).get_columns("ai_memory_entries")}
        assert "embedding_bytes" not in spalten
        assert uebrig is not None, "der Rückbau darf den Vektor nicht mitnehmen"
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_dis_praefix_wird_nur_an_reines_chiffrat_gesetzt(pg_wegwerf):
    """20260926_09: der Altbestand bekommt `msm-dis-v1:`, aber nur dort, wo
    sicher DIS-Chiffrat steht.

    Fernet-Werte (`gAAAAA`) muss `scripts/migrate_to_dis.py` noch erkennen,
    und Klartext-Einstellungen in `panel_settings` sind kein Chiffrat.
    """
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("dis-praefix")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20260926_08")
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO panel_settings (key, value, updated_at) VALUES "
                "('smtp_password_encrypted', 'QUJDREVG', '2026-09-26'), "
                "('steam_account_password_enc', 'gAAAAAalt', '2026-09-26'), "
                "('smtp_host', 'mail.example.org', '2026-09-26'), "
                "('github_clone_token_enc', 'msm-dis-v1:schon', '2026-09-26')"
            ))

        command.upgrade(config, "20260926_09")

        with engine.connect() as conn:
            werte = dict(conn.execute(text("SELECT key, value FROM panel_settings")).all())
        assert werte["smtp_password_encrypted"] == "msm-dis-v1:QUJDREVG"
        assert werte["steam_account_password_enc"] == "gAAAAAalt"
        assert werte["smtp_host"] == "mail.example.org"
        assert werte["github_clone_token_enc"] == "msm-dis-v1:schon"

        command.downgrade(config, "20260926_08")

        with engine.connect() as conn:
            werte = dict(conn.execute(text("SELECT key, value FROM panel_settings")).all())
        assert werte["smtp_password_encrypted"] == "QUJDREVG"
        assert werte["github_clone_token_enc"] == "schon"
        assert werte["smtp_host"] == "mail.example.org"
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_email_praefix_und_namenswahl_fuer_den_altbestand(pg_wegwerf):
    """20260928_01/02: jede E-Mail traegt `msm-email-v1:`, und Konten aus dem
    Social Login muessen ihren Namen einmal selbst waehlen.

    Fernet-Werte (`gAAAAA`) bleiben stehen, damit `scripts/migrate_to_dis.py`
    sie noch erkennt. Konten aus Registrierung oder Admin bleiben unberuehrt.
    """
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import User
    from models.audit_log import AuditLog

    db_url = pg_wegwerf("email-praefix")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            for name in ("dis", "nackt", "fernet", "sozial"):
                db.add(User(username=name, password_hash="msm-pw-v1:x:y:v2"))
            db.flush()
            sozial = db.query(User).filter(User.username == "sozial").one()
            db.add(AuditLog(user_id=sozial.id, action="oauth_user.registered"))
            db.commit()
        command.stamp(config, "head")
        command.downgrade(config, "20260927_02")
        with engine.begin() as conn:
            for name, wert in (("dis", "msm-dis-v1:QUJD"), ("nackt", "REVG"), ("fernet", "gAAAAAalt")):
                conn.execute(
                    text("UPDATE users SET email_encrypted = :w WHERE username = :n"),
                    {"w": wert, "n": name},
                )

        command.upgrade(config, "20260928_02")

        with engine.connect() as conn:
            zeilen = {
                name: (email, gewaehlt)
                for name, email, gewaehlt in conn.execute(
                    text("SELECT username, email_encrypted, username_gewaehlt FROM users")
                )
            }
        assert zeilen["dis"] == ("msm-email-v1:QUJD", True)
        assert zeilen["nackt"] == ("msm-email-v1:REVG", True)
        assert zeilen["fernet"] == ("gAAAAAalt", True)
        assert zeilen["sozial"][1] is False

        command.downgrade(config, "20260927_02")

        with engine.connect() as conn:
            emails = dict(conn.execute(text("SELECT username, email_encrypted FROM users")).all())
        assert emails["dis"] == "msm-dis-v1:QUJD"
        assert emails["nackt"] == "msm-dis-v1:REVG"
        assert emails["fernet"] == "gAAAAAalt"
    finally:
        engine.dispose()
        settings.database_url = vorher


@pytest.mark.parametrize("stand", ["20260926_08", "20260928_02"])
def test_email_spalte_faellt_erst_nach_dem_verschluesseln(pg_wegwerf, monkeypatch, stand):
    """20260928_03: `users.email` faellt nur, wenn keine Adresse mehr allein
    dort steht. Sonst bricht die Migration ab, statt die Adresse zu verlieren.

    Der Panelstart ruft `email_altbestand.klartext_verschluesseln` vor den
    Migrationen; danach laeuft sie durch, und die Adresse ist lesbar. Der
    Sidecar ist hier so nachgestellt, wie er schreibt (`msm-dis-v1:` +
    Base64): Auf einem Stand vor 20260926_09 stand so am 28.09. ein doppeltes
    `msm-email-v1:msm-email-v1:` in der Kopie der Dev-DB.
    """
    import base64
    from pathlib import Path

    from alembic import command
    from services.dis_client import DisClient, DisDecryptionError

    def verschluesseln(klartext, aad=None):
        return "msm-dis-v1:" + base64.b64encode(f"{aad}|{klartext}".encode()).decode()

    def entschluesseln(chiffrat, aad=None):
        try:
            gebunden, _, klartext = base64.b64decode(chiffrat.removeprefix("msm-dis-v1:"), validate=True).decode().partition("|")
        except ValueError as exc:
            raise DisDecryptionError("kaputt") from exc
        if gebunden != str(aad):
            raise DisDecryptionError("falsche AAD")
        return klartext

    monkeypatch.setattr(DisClient, "encrypt", staticmethod(verschluesseln))
    monkeypatch.setattr(DisClient, "decrypt", staticmethod(entschluesseln))
    monkeypatch.setattr(DisClient, "PRAEFIX", "msm-dis-v1:")
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import User
    from services.email_altbestand import klartext_verschluesseln

    db_url = pg_wegwerf(f"email-spalte-{stand}")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            neu = User(username="neu", password_hash="msm-pw-v1:x:y:v2")
            neu.email = "neu@example.invalid"
            db.add_all([neu, User(username="uralt", password_hash="msm-pw-v1:x:y:v2")])
            db.commit()
        command.stamp(config, "head")
        command.downgrade(config, stand)
        with engine.begin() as conn:
            assert conn.execute(text("SELECT email FROM users WHERE username = 'neu'")).scalar() == User._email_hash(
                "neu@example.invalid"
            )
            conn.execute(text("UPDATE users SET email = 'uralt@example.invalid' WHERE username = 'uralt'"))

        with pytest.raises(RuntimeError, match="noch im Klartext"):
            command.upgrade(config, "head")
        assert "email" in {s["name"] for s in inspect(engine).get_columns("users")}

        with engine.begin() as conn:
            assert klartext_verschluesseln(conn) == 1
            assert klartext_verschluesseln(conn) == 0
        command.upgrade(config, "head")

        assert "email" not in {s["name"] for s in inspect(engine).get_columns("users")}
        with Session(engine) as db:
            uralt = db.query(User).filter(User.username == "uralt").one()
            assert uralt.email_encrypted.startswith("msm-email-v1:")
            assert not uralt.email_encrypted.startswith("msm-email-v1:msm-")
            assert uralt.email == "uralt@example.invalid"
            assert uralt.email_hash == User._email_hash("uralt@example.invalid")
            assert db.query(User).filter(User.username == "neu").one().email == "neu@example.invalid"
        # Ohne die Spalte gibt es nichts mehr zu tun.
        with engine.begin() as conn:
            assert klartext_verschluesseln(conn) == 0
    finally:
        engine.dispose()
        settings.database_url = vorher


# ── 20261006_01 — Gedächtnis v2: Sätze statt Schlüssel ──────────────────────


def test_gedaechtnis_saetze_hin_und_zurueck(pg_wegwerf):
    """Altbestand behält seinen Namen, und der Rückbau lässt nichts Namenloses zurück.

    Hinweg: jede bestehende Zeile gilt (``aktiv``), steht in Fassung 1 und hat
    eine Quelle — was die KI gemerkt hat, kommt aus einem Gespräch.

    Rückweg: der alte Stand kennt weder namenlose Zeilen noch ``vergessen``.
    Eine namenlose bekommt einen Namen im Klartext, den der alte Stand beim
    Start selbst verschlüsselt; eine vergessene fällt weg, statt nach dem
    Rückbau wieder zu gelten.
    """
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.exc import IntegrityError

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("gedaechtnis-v2")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    zeitpunkt = "'2026-10-01 00:00:00+00'"
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261005_01")

        tabellen = set(inspect(engine).get_table_names())
        assert "ai_memory_themen" not in tabellen and "ai_memory_versionen" not in tabellen
        spalten = {s["name"]: s for s in inspect(engine).get_columns("ai_memory_entries")}
        assert "titel_encrypted" not in spalten and "status" not in spalten
        assert spalten["key_encrypted"]["nullable"] is False

        with engine.begin() as conn:
            for kennung, herkunft in (("alt-ki", "ai"), ("alt-mensch", "user")):
                conn.execute(text(
                    "INSERT INTO ai_memory_entries (id, scope, scope_identity, key_encrypted, "
                    "value_encrypted, origin, aad_version, use_count, created_at, updated_at) "
                    f"VALUES (:id, 'user', 'user:1', :name, 'x', :herkunft, 2, 0, {zeitpunkt}, {zeitpunkt})"
                ), {"id": kennung, "name": f"name-{kennung}", "herkunft": herkunft})

        command.upgrade(config, "20261006_01")

        with engine.connect() as conn:
            zeilen = {
                z.id: z for z in conn.execute(text(
                    "SELECT id, quelle, status, fassung, wichtigkeit, key_encrypted "
                    "FROM ai_memory_entries"
                ))
            }
        assert zeilen["alt-ki"].quelle == "gespraech"
        assert zeilen["alt-mensch"].quelle == "eingetragen"
        for zeile in zeilen.values():
            assert (zeile.status, zeile.fassung, zeile.wichtigkeit) == ("aktiv", 1, 3)
            # Der Name bleibt, wo er war; umgeschrieben wird erst in Stufe 2.
            assert zeile.key_encrypted.startswith("name-")
        spalten = {s["name"]: s for s in inspect(engine).get_columns("ai_memory_entries")}
        assert spalten["key_encrypted"]["nullable"] is True
        # Die Prüfungen stehen in der Datenbank und nicht nur im Modell.
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(text("UPDATE ai_memory_entries SET status = 'weg' WHERE id = 'alt-ki'"))

        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO ai_memory_entries (id, scope, scope_identity, key_encrypted, "
                "value_encrypted, origin, aad_version, use_count, created_at, updated_at, status) "
                "VALUES ('1234567890abcdef', 'user', 'user:1', NULL, 'x', 'user', 2, 0, "
                f"{zeitpunkt}, {zeitpunkt}, 'aktiv'), "
                "('vergessen-1', 'user', 'user:1', NULL, 'x', 'ai', 2, 0, "
                f"{zeitpunkt}, {zeitpunkt}, 'vergessen')"
            ))
            conn.execute(text(
                "INSERT INTO ai_memory_versionen (id, memory_id, scope_identity, text_encrypted, "
                f"grund, von, created_at) VALUES ('f1', 'alt-ki', 'user:1', 'x', 'bearbeitet', 'user', {zeitpunkt})"
            ))

        command.downgrade(config, "20261005_01")

        with engine.connect() as conn:
            zeilen = {
                z.id: z for z in conn.execute(text(
                    "SELECT id, key_encrypted, key_index FROM ai_memory_entries"
                ))
            }
        assert set(zeilen) == {"alt-ki", "alt-mensch", "1234567890abcdef"}
        assert zeilen["1234567890abcdef"].key_encrypted == "erinnerung-1234567890abcdef"
        assert zeilen["1234567890abcdef"].key_index is None
        assert "ai_memory_versionen" not in set(inspect(engine).get_table_names())
        spalten = {s["name"]: s for s in inspect(engine).get_columns("ai_memory_entries")}
        assert spalten["key_encrypted"]["nullable"] is False

        # Und wieder hinauf: der Hinweg verträgt einen Stand, der schon einmal oben war.
        command.upgrade(config, "head")
        assert {"ai_memory_themen", "ai_memory_versionen"} <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
        settings.database_url = vorher


# ── 20261006_02 — Gedächtnis v2: der Hintergrund schreibt ───────────────────


def test_gedaechtnis_schreiber_hin_und_zurueck(pg_wegwerf):
    """Bestehende Gespräche beginnen beim Update, und der Zweck kommt mit.

    Hinweg: jedes vorhandene Gespräch bekommt die Marke „jetzt“ — sonst läse
    der erste Takt nach dem Update den ganzen Verlauf jedes Benutzers auf
    einmal. Die Verbrauchszeile kennt den Zweck ``gedaechtnis``.

    Rückweg: der alte Stand kennt nur ``ethik``. Eine Zeile mit
    ``gedaechtnis`` bleibt und zählt dort als Anfrage, die MSM für den
    Benutzer stellt, statt den Rückbau an der Prüfung scheitern zu lassen.
    """
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.exc import IntegrityError

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("gedaechtnis-schreiber")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261006_01")
        spalten = {s["name"] for s in inspect(engine).get_columns("ai_conversations")}
        assert "gedaechtnis_bis" not in spalten, "Vorbedingung: der Stand vor 20261006_02"

        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO users "
                "(id, username, password_hash, is_owner, is_active, email_verified, two_factor_enabled, email_notifications, created_at) "
                "VALUES (1, 'jonas', 'x', false, true, false, false, true, NOW())"
            ))
            conn.execute(text(
                "INSERT INTO ai_conversations (id, kind, user_id, title, created_at, updated_at) "
                "VALUES ('g1', 'primary', 1, 'x', '2026-10-01 00:00:00+00', '2026-10-01 00:00:00+00')"
            ))

        command.upgrade(config, "20261006_02")

        with engine.connect() as conn:
            zeile = conn.execute(text(
                "SELECT gedaechtnis_bis, gedaechtnis_bis_id, gedaechtnis_faellig, "
                "gedaechtnis_fehlversuche, updated_at FROM ai_conversations"
            )).one()
        assert zeile.gedaechtnis_bis is not None and zeile.gedaechtnis_bis_id is None
        assert (zeile.gedaechtnis_faellig, zeile.gedaechtnis_fehlversuche) == (None, 0)
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO ai_usage_events (request_id, user_id, status, reserved_tokens, "
                "reserved_cost_microunits, accounted_tokens, accounted_cost_microunits, "
                "zweck, created_at) VALUES ('r1', 1, 'completed', 1, 0, 1, 0, 'gedaechtnis', now())"
            ))
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO ai_usage_events (request_id, user_id, status, reserved_tokens, "
                    "reserved_cost_microunits, accounted_tokens, accounted_cost_microunits, "
                    "zweck, created_at) VALUES ('r2', 1, 'completed', 1, 0, 1, 0, 'erfunden', now())"
                ))

        command.downgrade(config, "20261006_01")

        with engine.connect() as conn:
            assert conn.execute(text("SELECT zweck FROM ai_usage_events")).scalar_one() == "ethik"
        spalten = {s["name"] for s in inspect(engine).get_columns("ai_conversations")}
        assert not {s for s in spalten if s.startswith("gedaechtnis_")}

        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


# ── 20261007_01 — Gedächtnis v2: ein eigenes Modell ─────────────────────────


def test_gedaechtnismodell_hin_und_zurueck(pg_wegwerf):
    """Ein bestehender Zugang bekommt den Platz leer und ausgeschaltet.

    Dann liest das Gedächtnis mit dem eines anderen Zugangs oder dem
    Standardmodell weiter — das Update ändert nichts am laufenden Betrieb.
    """
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("gedaechtnis-modell")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    neue = {
        "memory_model", "memory_enabled", "memory_input_price_micro_usd_per_million",
        "memory_output_price_micro_usd_per_million", "memory_cache_price_micro_usd_per_million",
    }
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261006_02")
        assert not neue & {s["name"] for s in inspect(engine).get_columns("ai_providers")}

        with engine.begin() as conn:
            # Von Hand statt über die Tabelle des Modells: die kennt den Platz
            # schon und schriebe ihn mit, den es auf diesem Stand nicht gibt.
            conn.execute(text(
                "INSERT INTO ai_providers (id, name, provider_kind, default_model, enabled, "
                "requires_api_key, created_at, updated_at) "
                "VALUES (1, 'Bestand', 'openrouter', 'model-a', true, false, now(), now())"
            ))
        command.upgrade(config, "20261007_01")

        assert neue <= {s["name"] for s in inspect(engine).get_columns("ai_providers")}
        with engine.connect() as conn:
            zeile = conn.execute(text(
                "SELECT memory_model, memory_enabled, memory_input_price_micro_usd_per_million "
                "FROM ai_providers"
            )).one()
        assert tuple(zeile) == (None, False, None)

        command.downgrade(config, "20261006_02")
        assert not neue & {s["name"] for s in inspect(engine).get_columns("ai_providers")}
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher



def test_gedaechtnisabruf_hin_und_zurueck(pg_wegwerf):
    """Bestehende Erinnerungen sind nicht angeheftet und warten aufs Nachziehen.

    ``indiziert_am`` bleibt NULL — daran erkennt der Takt, was er noch
    rechnen muss (`ai_gedaechtnis_abruf.nachziehen`). Der Wortindex startet
    leer und verschwindet beim Zurückgehen samt Index.
    """
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("gedaechtnis-abruf")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    neue = {"angeheftet", "indiziert_am"}

    def spalten() -> set[str]:
        return {s["name"] for s in inspect(engine).get_columns("ai_memory_entries")}

    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261007_01")
        assert not neue & spalten()
        assert not inspect(engine).has_table("ai_memory_begriffe")

        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO ai_memory_entries (id, scope, scope_identity, value_encrypted, "
                "origin, aad_version, use_count, created_at, updated_at) "
                "VALUES ('e1', 'panel', 'panel', 'x', 'user', 2, 0, now(), now())"
            ))
        command.upgrade(config, "20261008_01")

        assert neue <= spalten()
        assert "ix_ai_memory_kopf" in {
            i["name"] for i in inspect(engine).get_indexes("ai_memory_entries")
        }
        with engine.connect() as conn:
            zeile = conn.execute(text(
                "SELECT angeheftet, indiziert_am FROM ai_memory_entries"
            )).one()
            assert conn.execute(text("SELECT count(*) FROM ai_memory_begriffe")).scalar() == 0
        assert tuple(zeile) == (False, None)

        command.downgrade(config, "20261007_01")
        assert not neue & spalten()
        assert not inspect(engine).has_table("ai_memory_begriffe")
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_gedaechtnispflege_hin_und_zurueck(pg_wegwerf):
    """Bestehende Erinnerungen bekommen ihren Kopfrang gleich beim Update.

    Sonst stünden sie alle bei 0 hinter jedem neuen Eintrag, bis die Pflege
    zum ersten Mal rechnet. Die Haltbarkeit bleibt leer: es gilt der
    Startwert der Wichtigkeit.
    """
    import math
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("gedaechtnis-pflege")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    neue = {"haltbarkeit_tage", "kopf_rang"}

    def spalten() -> set[str]:
        return {s["name"] for s in inspect(engine).get_columns("ai_memory_entries")}

    def kopfindex() -> list[str]:
        return next(
            i["column_names"] for i in inspect(engine).get_indexes("ai_memory_entries")
            if i["name"] == "ix_ai_memory_kopf"
        )

    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261008_01")
        assert not neue & spalten()
        assert "wichtigkeit" in kopfindex()

        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO ai_memory_entries (id, scope, scope_identity, value_encrypted, "
                "origin, aad_version, use_count, wichtigkeit, created_at, updated_at) "
                "VALUES ('e1', 'panel', 'panel', 'x', 'user', 2, 0, 4, "
                "now() - interval '90 days', now())"
            ))
        command.upgrade(config, "20261008_02")

        assert neue <= spalten()
        assert "kopf_rang" in kopfindex() and "wichtigkeit" not in kopfindex()
        assert inspect(engine).has_table("ai_memory_pflege")
        with engine.connect() as conn:
            rang, haltbarkeit = conn.execute(text(
                "SELECT kopf_rang, haltbarkeit_tage FROM ai_memory_entries"
            )).one()
        assert rang == pytest.approx(4 * math.exp(-1), rel=1e-3)
        assert haltbarkeit is None

        command.downgrade(config, "20261008_01")
        assert not neue & spalten()
        assert not inspect(engine).has_table("ai_memory_pflege")
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher

def test_jeder_erlaubte_zweck_passt_in_seine_spalte(db) -> None:
    """AGENTS.md 119: jeder Wert, den die Prüfung erlaubt, wird einmal gespeichert."""
    from datetime import datetime, timezone
    from uuid import uuid4

    from models import AiUsageEvent, User
    from services.ai_usage_service import ZWECKE

    benutzer = User(username=f"zweck-{uuid4().hex[:6]}", email=f"{uuid4().hex[:6]}@test.de", password_hash="x")
    db.add(benutzer)
    db.flush()
    for zweck in ZWECKE:
        db.add(AiUsageEvent(
            request_id=str(uuid4()), user_id=benutzer.id, status="completed",
            reserved_tokens=1, reserved_cost_microunits=0, accounted_tokens=1,
            accounted_cost_microunits=0, zweck=zweck, created_at=datetime.now(timezone.utc),
        ))
    db.commit()
    assert {e.zweck for e in db.query(AiUsageEvent).filter(AiUsageEvent.user_id == benutzer.id)} == set(ZWECKE)


def test_ki_limits_umbau_hin_und_zurueck(pg_wegwerf):
    """Ein gesperrtes Echtzeitbudget bleibt gesperrt, jeder Betrag wird unbegrenzt.

    Cent lassen sich nicht in Minuten umrechnen, ohne einen Preis zu raten.
    """
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("ki-limits-umbau")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    alte = {"requests_per_minute", "concurrent_operations", "monthly_cost_limit_cents",
            "monthly_realtime_cost_limit_cents"}

    def spalten(tabelle: str) -> set[str]:
        return {s["name"] for s in inspect(engine).get_columns(tabelle)}

    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261008_02")
        assert alte <= spalten("role_ai_limits")
        assert "monthly_realtime_minutes_limit" not in spalten("role_ai_limits")
        assert "realtime_seconds" not in spalten("ai_usage_events")

        with engine.begin() as conn:
            for rid, cent in ((1, 0), (2, 500), (3, None)):
                conn.execute(text(
                    "INSERT INTO roles (id, name, color, is_system, created_at) "
                    "VALUES (:i, :n, '#3b82f6', false, now())"
                ), {"i": rid, "n": f"rolle-{rid}"})
                conn.execute(text(
                    "INSERT INTO role_ai_limits (role_id, daily_token_limit, requests_per_minute, "
                    "monthly_realtime_cost_limit_cents, updated_at) VALUES (:i, 100, 5, :c, now())"
                ), {"i": rid, "c": cent})
            for rid, feld in ((4, "requests_per_minute"), (5, "concurrent_operations"),
                              (6, "monthly_cost_limit_cents")):
                conn.execute(text(
                    "INSERT INTO roles (id, name, color, is_system, created_at) "
                    "VALUES (:i, :n, '#3b82f6', false, now())"
                ), {"i": rid, "n": f"rolle-{rid}"})
                conn.execute(text(
                    f"INSERT INTO role_ai_limits (role_id, daily_token_limit, {feld}, updated_at) "
                    "VALUES (:i, NULL, 0, now())"
                ), {"i": rid})
        command.upgrade(config, "20261008_03")

        assert not alte & spalten("role_ai_limits")
        assert "realtime_seconds" in spalten("ai_usage_events")
        with engine.connect() as conn:
            zeilen = dict(conn.execute(text(
                "SELECT role_id, monthly_realtime_minutes_limit FROM role_ai_limits"
            )).all())
            tokens = conn.execute(text("SELECT DISTINCT daily_token_limit FROM role_ai_limits ORDER BY 1")).all()
        assert zeilen == {1: 0, 2: None, 3: None, 4: 0, 5: 0, 6: 0}
        assert tokens == [(0,), (100,)]
        with engine.connect() as conn:
            gesperrt = conn.execute(text(
                "SELECT role_id FROM role_ai_limits WHERE daily_token_limit = 0 "
                "AND weekly_token_limit = 0 AND monthly_token_limit = 0 "
                "AND monthly_dictation_minutes_limit = 0 ORDER BY role_id"
            )).scalars().all()
        # Eine 0 in einem entfallenden Feld sperrte — und sperrt weiter.
        assert gesperrt == [4, 5, 6]

        command.downgrade(config, "20261008_02")
        assert alte <= spalten("role_ai_limits")
        assert "realtime_seconds" not in spalten("ai_usage_events")
        with engine.connect() as conn:
            gesperrt = conn.execute(text(
                "SELECT role_id FROM role_ai_limits WHERE monthly_realtime_cost_limit_cents = 0"
            )).scalars().all()
        assert sorted(gesperrt) == [1, 4, 5, 6]
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_gedaechtnisschluesse_hin_und_zurueck(pg_wegwerf):
    """Die Art fasst ``schluss`` erst nach dem Update; zurück gehen die Schlüsse mit.

    Ohne ihre Belege sähen sie im alten Stand aus wie Gesagtes.
    """
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.exc import IntegrityError

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("gedaechtnis-schluesse")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    zeile = (
        "INSERT INTO ai_memory_entries (id, scope, scope_identity, value_encrypted, origin, "
        "aad_version, use_count, wichtigkeit, art, created_at, updated_at) "
        "VALUES (:i, 'panel', 'panel', 'x', 'ai', 2, 0, 3, :a, now(), now())"
    )

    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261008_03")
        assert not inspect(engine).has_table("ai_memory_belege")
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(text(zeile), {"i": "s0", "a": "schluss"})

        command.upgrade(config, "20261008_04")

        assert inspect(engine).has_table("ai_memory_belege")
        with engine.begin() as conn:
            for kennung, art in (("b1", "fakt"), ("b2", None), ("s1", "schluss")):
                conn.execute(text(zeile), {"i": kennung, "a": art})
            for beleg in ("b1", "b2"):
                conn.execute(text(
                    "INSERT INTO ai_memory_belege (schluss_id, beleg_id) VALUES ('s1', :b)"
                ), {"b": beleg})
            # Ein gelöschter Beleg nimmt seine Zeile mit, der Schluss bleibt.
            conn.execute(text("DELETE FROM ai_memory_entries WHERE id = 'b2'"))
        with engine.connect() as conn:
            assert conn.execute(text("SELECT beleg_id FROM ai_memory_belege")).scalars().all() == ["b1"]

        command.downgrade(config, "20261008_03")
        assert not inspect(engine).has_table("ai_memory_belege")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT id FROM ai_memory_entries ORDER BY id")).scalars().all() == ["b1"]
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_team_schalter_backfill_hin_und_zurueck(pg_wegwerf):
    """20261103_01: Der Bestand rechnet die Schalter aus den Rollen neu.

    Hinweg: Ein Mitglied mit Rolle, dessen Schalter ueber die Rolle hinaus
    stehen (entzogene Rolle vor dem Fix), faellt auf das Rollen-ODER zurueck —
    ueber Mehrfach- wie Legacy-Zuweisung. Ein Mitglied ohne Rolle (Legacy)
    bleibt unangetastet. Rueckweg: no-op, die Werte bleiben stehen; erneut
    hoch: idempotent, dieselben Werte.
    """
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import Team, TeamMember, TeamMemberRole, TeamRole, User

    db_url = pg_wegwerf("team-schalter")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)

    def schalter():
        with Session(engine) as db:
            rows = db.execute(
                text(
                    "SELECT user_id, can_access_vault, can_manage_skills, can_manage_memory "
                    "FROM team_members ORDER BY user_id"
                )
            ).all()
            return {row[0]: (bool(row[1]), bool(row[2]), bool(row[3])) for row in rows}

    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261103_02")

        with Session(engine) as db:
            user_sql = text(
                "INSERT INTO users (username, username_gewaehlt, password_hash, has_password, "
                "is_owner, is_active, email_verified, two_factor_enabled, email_notifications, "
                "ai_notifications, device_notifications, location_sharing_enabled, social_privacy, "
                "ai_desktop_systembereich, created_at) "
                "VALUES (:u, true, 'msm-pw-v1:x:y:v2', true, false, true, false, false, "
                "true, true, true, false, 'friends', 'lesen', now()) RETURNING id"
            )
            gr_id = db.execute(user_sql, {"u": "gr"}).scalar_one()
            a_id = db.execute(user_sql, {"u": "a"}).scalar_one()
            b_id = db.execute(user_sql, {"u": "b"}).scalar_one()
            db.execute(text(
                "INSERT INTO teams (id, name, owner_user_id, vault_needs_rotation, "
                "created_at, updated_at) "
                "VALUES (1, 'T', :owner, false, now(), now())"
            ), {"owner": gr_id})
            db.flush()
            mit_id = db.execute(text(
                "INSERT INTO team_roles (team_id, name, color, can_access_vault, can_manage_skills, can_manage_memory, is_default, is_admin, created_at) "
                "VALUES (1, 'Mit', '#3b82f6', true, true, false, false, false, now()) RETURNING id"
            )).scalar_one()
            ohne_id = db.execute(text(
                "INSERT INTO team_roles (team_id, name, color, can_access_vault, can_manage_skills, can_manage_memory, is_default, is_admin, created_at) "
                "VALUES (1, 'Ohne', '#3b82f6', false, false, false, true, false, now()) RETURNING id"
            )).scalar_one()
            ma_id = db.execute(text(
                "INSERT INTO team_members (team_id, user_id, role, can_access_vault, can_manage_skills, can_manage_memory, team_role_id, joined_at) "
                "VALUES (1, :uid, 'member', false, false, true, :rid, now()) RETURNING id"
            ), {"uid": a_id, "rid": ohne_id}).scalar_one()
            db.execute(text(
                "INSERT INTO team_member_roles (team_member_id, team_role_id, assigned_at) VALUES (:mid, :rid, now())"
            ), {"mid": ma_id, "rid": mit_id})
            db.execute(text(
                "INSERT INTO team_members (team_id, user_id, role, can_access_vault, can_manage_skills, can_manage_memory, team_role_id, joined_at) "
                "VALUES (1, :uid, 'member', false, true, true, NULL, now())"
            ), {"uid": b_id})
            db.commit()

        command.upgrade(config, "20261103_01")
        nachher = schalter()
        assert nachher[a_id] == (True, True, False)
        assert nachher[b_id] == (False, True, True)

        command.downgrade(config, "20261103_02")
        assert schalter() == nachher

        command.upgrade(config, "head")
        # 20261118_01 hat die Rollen-Flags nach team_role_permissions ueberfuehrt,
        # rollenlosen Mitgliedern die Standardrolle gegeben und die Schalterspalten entfernt.
        inspector = inspect(engine)
        assert "team_media" in inspector.get_table_names()
        member_cols = {c["name"] for c in inspector.get_columns("team_members")}
        assert not ({"can_access_vault", "can_manage_skills", "can_manage_memory"} & member_cols)
        with Session(engine) as db:
            mit_perms = {
                row[0]
                for row in db.execute(
                    text("SELECT permission_key FROM team_role_permissions WHERE role_id = :rid"),
                    {"rid": mit_id},
                ).all()
            }
            assert {"vault.read", "ai.skills.manage"} <= mit_perms
            b_role = db.execute(
                text("SELECT team_role_id FROM team_members WHERE user_id = :uid"),
                {"uid": b_id},
            ).scalar_one()
            assert b_role == ohne_id
    finally:
        engine.dispose()
        settings.database_url = vorher



def test_team_server_roles_backfill_preserves_existing_strict_teams(pg_wegwerf):
    """Bestehende Teams mit Rollen-Grants bleiben nach der Migration streng."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import Server, Team, TeamRole, TeamRoleServerGrant, User

    db_url = pg_wegwerf("team-server-rollen")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        with Session(engine) as session:
            owner = User(username="gruender", password_hash="x")
            session.add(owner)
            session.flush()
            mit_rolle = Team(name="Mit-Rolle", owner_user_id=owner.id)
            ohne_rolle = Team(name="Ohne-Rolle", owner_user_id=owner.id)
            server = Server(name="srv", game_type="dayz", install_dir="/tmp/srv")
            session.add_all([mit_rolle, ohne_rolle, server])
            session.flush()
            rolle = TeamRole(team_id=mit_rolle.id, name="Rolle")
            session.add(rolle)
            session.flush()
            session.add(TeamRoleServerGrant(
                role_id=rolle.id, server_id=server.id, permission_key="server.view"
            ))
            session.commit()
            ids = (mit_rolle.id, ohne_rolle.id)

        command.downgrade(config, "20261103_03")
        spalten = {c["name"] for c in inspect(engine).get_columns("teams")}
        assert "server_roles_active" not in spalten

        command.upgrade(config, "head")

        from sqlalchemy import text
        with engine.connect() as conn:
            werte = dict(conn.execute(text(
                "SELECT id, server_roles_active FROM teams ORDER BY id"
            )).all())
        assert werte == {ids[0]: True, ids[1]: False}
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_vault_kdf_version_migration_roundtrip(pg_wegwerf):
    """Migration 20261201_01 ergaenzt kdf_version mit Default 1 fuer Bestandszeilen."""
    from pathlib import Path

    from alembic import command
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("vault-kdf-v2")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    try:
        script = ScriptDirectory.from_config(config)
        assert len(script.get_heads()) == 1

        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261128_01")

        spalten = {c["name"] for c in inspect(engine).get_columns("vault_user_settings")}
        assert "kdf_version" not in spalten

        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO vault_user_settings (konto_index, bucket_id, kdf_salt, created_at, updated_at) "
                    "VALUES (:k, :b, :s, NOW(), NOW())"
                ),
                {"k": "a" * 64, "b": "b" * 64, "s": "c" * 32},
            )

        command.upgrade(config, "20261201_01")
        spalten_neu = {c["name"] for c in inspect(engine).get_columns("vault_user_settings")}
        assert {"kdf_version", "pending_kdf_version", "old_kdf_version"}.issubset(spalten_neu)

        with engine.connect() as conn:
            wert = conn.execute(text("SELECT kdf_version FROM vault_user_settings WHERE konto_index = :k"), {"k": "a" * 64}).scalar_one()
        assert wert == 1
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_shop_payment_hardening_migration_roundtrip(pg_wegwerf):
    """Migration 20261202_01 ergaenzt Idempotency-/Stripe-Invoice-Spalten und dispute_lost."""
    from pathlib import Path

    from alembic import command
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from datetime import date
    from models import ShopInvoice

    db_url = pg_wegwerf("shop-hardening")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    try:
        script = ScriptDirectory.from_config(config)
        assert len(script.get_heads()) == 1

        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261201_01")

        insp_down = inspect(engine)
        assert "idempotency_key" not in {c["name"] for c in insp_down.get_columns("shop_orders")}
        assert "stripe_invoice_id" not in {c["name"] for c in insp_down.get_columns("shop_invoices")}

        command.upgrade(config, "20261202_02")
        insp_up = inspect(engine)
        order_cols = {c["name"] for c in insp_up.get_columns("shop_orders")}
        assert "idempotency_key" in order_cols
        # Spalten aus 20261219_01 duerfen auf 20261202_02 nach dem Downgrade fehlen.
        assert "withdrawal_immediate_consent_at" not in order_cols
        assert "withdrawal_consent_text_version" not in order_cols
        assert "stripe_invoice_id" in {c["name"] for c in insp_up.get_columns("shop_invoices")}
        order_indexes = {idx["name"] for idx in insp_up.get_indexes("shop_orders")}
        invoice_indexes = {idx["name"] for idx in insp_up.get_indexes("shop_invoices")}
        assert "uq_shop_orders_user_idempotency" in order_indexes
        assert "uq_shop_invoices_stripe_invoice_id" in invoice_indexes

        with Session(engine) as session:
            uid = session.execute(
                text(
                    "INSERT INTO users "
                    "(username, password_hash, is_owner, is_active, email_verified, two_factor_enabled, email_notifications, created_at) "
                    "VALUES ('shopmig', 'msm-pw-v1:x:y:v2', false, true, false, false, true, NOW()) "
                    "RETURNING id"
                )
            ).scalar_one()
            # Rohes SQL: ShopOrder kennt Spalten aus spaeteren Migrationen
            # (20261219_01), die es auf dieser Stufe noch nicht gibt.
            oid = session.execute(
                text(
                    "INSERT INTO shop_orders "
                    "(number, user_id, status, currency, billing_interval, billing_mode, "
                    "months, discount_percent, coupon_discount_cents, net_cents, tax_cents, "
                    "gross_cents, payment_provider, idempotency_key, created_at, updated_at) "
                    "VALUES ('MSM-2026-999001', :uid, 'refunded', 'EUR', 'month', 'prepaid', "
                    "1, 0, 0, 100, 19, 119, 'stripe', 'idem-mig-1', NOW(), NOW()) "
                    "RETURNING id"
                ),
                {"uid": uid},
            ).scalar_one()
            oi_id = session.execute(
                text(
                    "INSERT INTO shop_order_items "
                    "(order_id, kind, game_type, name, quantity, unit_price_cents, tax_rate_percent, net_cents, tax_cents, gross_cents, node_surcharge_cents) "
                    "VALUES (:oid, 'plan', 'palworld', 'Test', 1, 119, 19, 100, 19, 119, 0) "
                    "RETURNING id"
                ),
                {"oid": oid},
            ).scalar_one()
            # Rohes SQL: das Modell kennt Spalten aus spaeteren Migrationen,
            # die es auf dieser Stufe des Verlaufs noch nicht gibt.
            ent_id = session.execute(
                text(
                    "INSERT INTO shop_entitlements "
                    "(user_id, order_id, order_item_id, kind, label, status, "
                    "provisioning_status, purge_reason, created_at) "
                    "VALUES (:uid, :oid, :iid, 'server', 'Test', 'revoked', "
                    "'revoked', 'dispute_lost', NOW()) RETURNING id"
                ),
                {"uid": uid, "oid": oid, "iid": oi_id},
            ).scalar_one()
            session.commit()
            user_id = uid
            order_id = oid

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text("UPDATE shop_entitlements SET purge_reason = 'invalid_reason' WHERE id = :id"),
                    {"id": ent_id},
                )

        # Negativ: doppelter (user_id, idempotency_key) in shop_orders verletzt Unique-Constraint.
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO shop_orders "
                        "(number, user_id, status, currency, billing_interval, billing_mode, "
                        "months, discount_percent, coupon_discount_cents, net_cents, tax_cents, "
                        "gross_cents, payment_provider, idempotency_key, created_at, updated_at) "
                        "VALUES ('MSM-2026-999002', :uid, 'pending_payment', 'EUR', 'month', 'prepaid', "
                        "1, 0, 0, 100, 19, 119, 'stripe', 'idem-mig-1', NOW(), NOW())"
                    ),
                    {"uid": user_id},
                )

        # Positiv + Negativ: mehrere NULLs in stripe_invoice_id erlaubt, doppelte ID verboten.
        def _inv(num: str, stripe_id: str | None) -> ShopInvoice:
            return ShopInvoice(
                number=num,
                stripe_invoice_id=stripe_id,
                order_id=order_id,
                user_id=user_id,
                type="invoice",
                status="issued",
                due_date=date(2026, 12, 31),
                currency="EUR",
                buyer_reference="REF",
                seller_name="Seller",
                seller_street="Str 1",
                seller_postal_code="12345",
                seller_city="Berlin",
                seller_country="DE",
                seller_email="s@example.test",
                small_business=False,
                buyer_name="Buyer",
                buyer_street="Str 2",
                buyer_postal_code="54321",
                buyer_city="Hamburg",
                buyer_country="DE",
                buyer_email="b@example.test",
                net_cents=100,
                tax_cents=19,
                gross_cents=119,
                xml_text="<xml/>",
                xml_sha256="a" * 64,
                pdf_bytes=b"%PDF",
                pdf_sha256="b" * 64,
            )

        with Session(engine) as session:
            session.add_all([_inv("INV-MIG-1", None), _inv("INV-MIG-2", None), _inv("INV-MIG-3", "in_dup_1")])
            session.commit()

        with pytest.raises(IntegrityError):
            with Session(engine) as session:
                session.add(_inv("INV-MIG-4", "in_dup_1"))
                session.commit()

        # Downgrade mit bestehendem purge_reason='dispute_lost' muss sauber auf 'refund' umschreiben.
        command.downgrade(config, "20261201_01")
        with engine.connect() as conn:
            reason_after_down = conn.execute(
                text("SELECT purge_reason FROM shop_entitlements WHERE id = :id"),
                {"id": ent_id},
            ).scalar_one()
        assert reason_after_down == "refund"
        command.upgrade(config, "head")
        head_order_cols = {c["name"] for c in inspect(engine).get_columns("shop_orders")}
        assert "withdrawal_immediate_consent_at" in head_order_cols
        assert "withdrawal_consent_text_version" in head_order_cols
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_security_e2ee_sync_hardening_migration_roundtrip(pg_wegwerf):
    """Migration 20261202_02 ergaenzt Freeze-, Signatur-, Notizumschlag- und KI-DB-Bindungsspalten abwaertskompatibel."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("sec-e2ee-sync")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261202_01")

        insp_down = inspect(engine)
        assert "freeze_state" not in {c["name"] for c in insp_down.get_columns("vault_blind_buckets")}
        assert "bundle_signature" not in {c["name"] for c in insp_down.get_columns("e2ee_account_key_vault")}
        assert "key_signature" not in {c["name"] for c in insp_down.get_columns("e2ee_chat_keys")}
        assert "key_version" not in {c["name"] for c in insp_down.get_columns("e2ee_message_reactions")}
        assert "notes_key_envelope" not in {c["name"] for c in insp_down.get_columns("users")}
        assert "bound_dev_database_id" not in {c["name"] for c in insp_down.get_columns("ai_projects")}

        # Bestandsdaten auf Stand 20261202_01 einfuegen
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO vault_blind_buckets (bucket_id, auth_verifier, created_at, updated_at) "
                    "VALUES (:bid, :av, NOW(), NOW())"
                ),
                {"bid": "a" * 64, "av": "b" * 64},
            )
            uid = conn.execute(
                text(
                    "INSERT INTO users (username, username_gewaehlt, password_hash, has_password, is_owner, is_active, "
                    "email_verified, two_factor_enabled, email_notifications, ai_notifications, device_notifications, "
                    "location_sharing_enabled, ai_desktop_systembereich, social_privacy, created_at) "
                    "VALUES ('miguser2', true, 'msm-pw-v1:x:y:v2', true, false, true, false, false, true, true, true, "
                    "false, 'lesen', 'friends', NOW()) RETURNING id"
                )
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO e2ee_chat_keys (chat_type, chat_id, user_id, key_version, encrypted_chat_key, created_at) "
                    "VALUES ('direct', 77, :uid, 1, 'sv-e2ee-hybrid-v1:test', NOW())"
                ),
                {"uid": uid},
            )

        command.upgrade(config, "20261202_02")
        insp_up = inspect(engine)
        assert "freeze_state" in {c["name"] for c in insp_up.get_columns("vault_blind_buckets")}
        assert {"sender_device_id", "bundle_signature"} <= {c["name"] for c in insp_up.get_columns("e2ee_account_key_vault")}
        assert {"sender_user_id", "key_signature"} <= {c["name"] for c in insp_up.get_columns("e2ee_chat_keys")}
        assert "key_version" in {c["name"] for c in insp_up.get_columns("e2ee_message_reactions")}
        assert {"notes_key_envelope", "notes_key_envelope_device", "notes_key_envelope_sig"} <= {c["name"] for c in insp_up.get_columns("users")}
        assert {"bound_dev_server_id", "bound_dev_database_id", "bound_prod_server_id", "bound_prod_database_id"} <= {c["name"] for c in insp_up.get_columns("ai_projects")}

        with engine.connect() as conn:
            assert conn.execute(text("SELECT freeze_state FROM vault_blind_buckets WHERE bucket_id = :b"), {"b": "a" * 64}).scalar_one() is None
            assert conn.execute(text("SELECT key_signature FROM e2ee_chat_keys WHERE chat_id = 77")).scalar_one() is None

        command.downgrade(config, "20261202_01")
        assert "freeze_state" not in {c["name"] for c in inspect(engine).get_columns("vault_blind_buckets")}
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_email_verification_attempts_migration_roundtrip(pg_wegwerf):
    """Migration 20261202_03 ergaenzt attempts mit server_default=0 abwaertskompatibel."""
    from pathlib import Path

    from alembic import command
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("email-verify-attempts")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    try:
        script = ScriptDirectory.from_config(config)
        assert len(script.get_heads()) == 1

        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261202_02")

        assert "attempts" not in {c["name"] for c in inspect(engine).get_columns("email_verifications")}

        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO email_verifications "
                    "(email_hash, code_hash, purpose, verified, expires_at, created_at) "
                    "VALUES (:eh, :ch, 'register', false, NOW() + interval '10 minutes', NOW())"
                ),
                {"eh": "a" * 64, "ch": "b" * 64},
            )

        command.upgrade(config, "head")
        assert "attempts" in {c["name"] for c in inspect(engine).get_columns("email_verifications")}
        with engine.connect() as conn:
            attempts_val = conn.execute(
                text("SELECT attempts FROM email_verifications WHERE email_hash = :eh"),
                {"eh": "a" * 64},
            ).scalar_one()
        assert attempts_val == 0

        command.downgrade(config, "20261202_02")
        assert "attempts" not in {c["name"] for c in inspect(engine).get_columns("email_verifications")}
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_user_ai_personalization_migration_roundtrip(pg_wegwerf):
    """Migration 20261210_01 ergaenzt ai_style_preset und ai_custom_instructions abwaertskompatibel."""
    from pathlib import Path

    from alembic import command
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("ai-personalization")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    try:
        script = ScriptDirectory.from_config(config)
        assert len(script.get_heads()) == 1

        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261202_03")

        cols_before = {c["name"] for c in inspect(engine).get_columns("users")}
        assert "ai_style_preset" not in cols_before
        assert "ai_custom_instructions" not in cols_before

        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (username, password_hash, is_owner, is_active, email_verified, two_factor_enabled, email_notifications, created_at) "
                    "VALUES ('bestand-user', 'pw', false, true, true, false, true, NOW())"
                )
            )

        command.upgrade(config, "20261210_01")
        cols_after = {c["name"] for c in inspect(engine).get_columns("users")}
        assert "ai_style_preset" in cols_after
        assert "ai_custom_instructions" in cols_after
        checks_after = {
            c["name"] for c in inspect(engine).get_check_constraints("users") if c.get("name")
        }
        assert "ck_users_ai_style_preset" in checks_after

        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT ai_style_preset, ai_custom_instructions FROM users WHERE username = 'bestand-user'")
            ).one()
        assert row[0] == "singra"
        assert row[1] is None

        command.downgrade(config, "20261202_03")
        cols_down = {c["name"] for c in inspect(engine).get_columns("users")}
        assert "ai_style_preset" not in cols_down
        assert "ai_custom_instructions" not in cols_down

        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_user_social_section_privacy_migration_roundtrip(pg_wegwerf):
    """Migration 20261211_01 ergaenzt bereichsbezogene Profil-Schalter mit Default True."""
    from pathlib import Path

    from alembic import command
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("social-section-privacy")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    try:
        script = ScriptDirectory.from_config(config)
        assert script.get_revision("20261211_01") is not None

        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261210_01")

        cols_before = {c["name"] for c in inspect(engine).get_columns("users")}
        assert "social_show_info" not in cols_before
        assert "social_show_activity" not in cols_before
        assert "social_show_achievements" not in cols_before

        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (username, password_hash, is_owner, is_active, email_verified, two_factor_enabled, email_notifications, created_at) "
                    "VALUES ('bestand-social', 'pw', false, true, true, false, true, NOW())"
                )
            )

        command.upgrade(config, "20261211_01")
        cols_after = {c["name"] for c in inspect(engine).get_columns("users")}
        assert {"social_show_info", "social_show_activity", "social_show_achievements"} <= cols_after

        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT social_show_info, social_show_activity, social_show_achievements "
                    "FROM users WHERE username = 'bestand-social'"
                )
            ).one()
        assert row == (True, True, True)

        command.downgrade(config, "20261210_01")
        cols_down = {c["name"] for c in inspect(engine).get_columns("users")}
        assert "social_show_info" not in cols_down
        assert "social_show_activity" not in cols_down
        assert "social_show_achievements" not in cols_down

        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_passes_core_migration_roundtrip(pg_wegwerf):
    """Der Pass-Umbau ersetzt die alten Battle-Pass-Tabellen durch die neuen.

    Ab 20261214_01 gibt es `pass_plans` und `user_pass_subscriptions`; die elf
    alten Tabellen sind weg. Ein Downgrade unter 20261214_01 ist nicht
    umkehrbar (siehe Warnung im Kopf dieser Migration) — der Test prueft darum
    nur ab dieser Stufe.
    """
    from pathlib import Path

    from alembic import command
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("passes-core")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    neue_tabellen = {"pass_plans", "user_pass_subscriptions"}
    alte_tabellen = {
        "passes",
        "pass_tiers",
        "pass_quests",
        "pass_user_progress",
        "pass_quest_completions",
        "user_pass_rewards",
        "pass_orders",
    }
    try:
        script = ScriptDirectory.from_config(config)
        assert len(script.get_heads()) == 1

        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261213_03")

        tables_before = set(inspect(engine).get_table_names())
        assert neue_tabellen.isdisjoint(tables_before)

        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (username, password_hash, is_owner, is_active, email_verified, two_factor_enabled, email_notifications, created_at) "
                    "VALUES ('bestand-pass', 'pw', false, true, true, false, true, NOW())"
                )
            )

        command.upgrade(config, "head")
        tables_after = set(inspect(engine).get_table_names())
        assert neue_tabellen <= tables_after
        # Die alten Battle-Pass-Tabellen sind am neuen Kopf weg.
        assert alte_tabellen.isdisjoint(tables_after)

        command.downgrade(config, "20261213_03")
        assert neue_tabellen.isdisjoint(set(inspect(engine).get_table_names()))

        command.upgrade(config, "head")
        assert neue_tabellen <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_cosmetics_catalog_migration_roundtrip(pg_wegwerf):
    """Migration 20261213_01 legt Kosmetik-Tabellen, FK-Spalten und Constraints idempotent an."""
    from pathlib import Path

    from alembic import command
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("cosmetics-catalog")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    cosmetic_tables = {"cosmetic_items", "user_cosmetics"}
    cosmetic_user_cols = {
        "equipped_frame_id",
        "equipped_banner_id",
        "equipped_background_id",
    }
    try:
        script = ScriptDirectory.from_config(config)
        assert len(script.get_heads()) == 1

        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261212_02")

        assert cosmetic_tables.isdisjoint(set(inspect(engine).get_table_names()))
        assert cosmetic_user_cols.isdisjoint(
            {c["name"] for c in inspect(engine).get_columns("users")}
        )
        assert cosmetic_user_cols.isdisjoint(
            {c["name"] for c in inspect(engine).get_columns("users")}
        )
        assert "cosmetic_id" not in {
            c["name"] for c in inspect(engine).get_columns("shop_order_items")
        }

        # Ein Weg zurueck ueber die Kette gibt es nicht: unter 20261214_01
        # stellt der Downgrade die alten Pass-Tabellen nicht wieder her, und
        # 20261213_02 verweist auf sie. Eine Installation mit diesem Stand
        # baut neu auf (create_all plus Stempel), sie faehrt nicht zurueck.
        # Der Vorwaertsweg bis head steht in test_migration_chain_upgrade.
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_pass_code_pools_and_webhooks_migration_roundtrip(pg_wegwerf):
    """Migration 20261213_02 legt Code-Pool- und Pass-Webhook-Tabellen idempotent an."""
    from pathlib import Path

    from alembic import command
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("pass-code-pools-webhooks")
    vorher = settings.database_url
    settings.database_url = db_url
    backend_dir = Path(__file__).resolve().parent.parent
    config = _memory_migration_config(backend_dir)
    engine = create_engine(db_url)
    ext_tables = {
        "pass_code_pools",
        "pass_code_entries",
        "pass_webhook_endpoints",
        "pass_webhook_deliveries",
    }
    try:
        script = ScriptDirectory.from_config(config)
        assert script.get_heads() == ["20261220_02"]

        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261213_01")

        assert ext_tables.isdisjoint(set(inspect(engine).get_table_names()))
        # Zurueck geht es nur ueber einen Neuaufbau (siehe Kosmetik-Test).
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_shop_slots_applied_migration_roundtrip(pg_wegwerf):
    """20261220_01/02: Spalte plus nachgezogener Bestand ab gestempelter Revision."""
    import json
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import Server, ShopAddon, ShopOrder, ShopOrderItem, User

    db_url = pg_wegwerf("shop-slots-applied")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261219_02")
        assert "slots_applied" not in {
            c["name"] for c in inspect(engine).get_columns("shop_entitlements")
        }

        def _wish(wert: str) -> str:
            return json.dumps(
                [
                    {
                        "datei": "Pal/Saved/Config/LinuxServer/PalWorldSettings.ini",
                        "art": "ini",
                        "sektion": "/Script/Pal.PalGameWorldSettings",
                        "schluessel": "ServerPlayerMaxNum",
                        "wert": wert,
                    }
                ]
            )

        with Session(engine) as session:
            user = User(username="slot-mig", password_hash="x", is_active=True)
            s1 = Server(
                name="mig-ohne-vertrag-16",
                game_type="palworld",
                install_dir="/tmp/mig-s1",
                status="stopped",
                config_wishes_json=_wish("16"),
            )
            s2 = Server(
                name="mig-ohne-vertrag-21",
                game_type="palworld",
                install_dir="/tmp/mig-s2",
                status="stopped",
                config_wishes_json=_wish("21"),
            )
            s3 = Server(
                name="mig-mit-vertrag",
                game_type="palworld",
                install_dir="/tmp/mig-s3",
                status="stopped",
                config_wishes_json=_wish("21"),
            )
            s4 = Server(
                name="mig-pausiert",
                game_type="palworld",
                install_dir="/tmp/mig-s4",
                status="stopped",
                config_wishes_json=_wish("21"),
            )
            s5 = Server(
                name="mig-bereits-gesetzt",
                game_type="palworld",
                install_dir="/tmp/mig-s5",
                status="stopped",
                config_wishes_json=_wish("21"),
            )
            session.add_all([user, s1, s2, s3, s4, s5])
            session.flush()
            addon = ShopAddon(
                slug="mig-slots",
                name="+5 Slots",
                category="slots",
                scope="server",
                price_cents=199,
                currency="EUR",
                billing_interval="month",
                tax_rate_percent=19,
                extra_slots=5,
                active=True,
            )
            order = ShopOrder(
                number="ORD-MIG-SLOTS",
                user_id=user.id,
                status="paid",
                months=1,
                net_cents=100,
                tax_cents=19,
                gross_cents=119,
            )
            session.add_all([addon, order])
            session.flush()
            items = []
            for index in range(8):
                item = ShopOrderItem(
                    order_id=order.id,
                    kind="addon" if index < 6 else "plan",
                    game_type="addon:slots" if index < 6 else "palworld",
                    addon_id=addon.id if index < 6 else None,
                    name="Migration",
                    quantity=1,
                    unit_price_cents=119,
                    tax_rate_percent=19,
                    net_cents=100,
                    tax_cents=19,
                    gross_cents=119,
                    slots=5 if index < 6 else 10,
                )
                session.add(item)
                items.append(item)
            session.flush()
            ids = {
                "user": user.id,
                "order": order.id,
                "addon": addon.id,
                "s1": s1.id,
                "s2": s2.id,
                "s3": s3.id,
                "s4": s4.id,
                "s5": s5.id,
                "items": [item.id for item in items],
            }
            session.commit()

        with engine.begin() as conn:
            ent_rows = (
                (9001, "addon", ids["addon"], ids["s1"], "active", False, 5),
                (9002, "addon", ids["addon"], ids["s2"], "active", False, 5),
                (9003, "addon", ids["addon"], ids["s3"], "active", False, 5),
                (9004, "addon", ids["addon"], ids["s4"], "active", False, 5),
                (9005, "addon", ids["addon"], ids["s5"], "active", False, 5),
                (9006, "server", None, ids["s3"], "active", False, 16),
                (9007, "server", None, ids["s4"], "active", True, 16),
                (9008, "addon", ids["addon"], ids["s1"], "revoked", False, 5),
            )
            for index, (ent_id, kind, addon_id, server_id, status, paused, slots) in enumerate(
                ent_rows
            ):
                conn.execute(
                    text(
                        "INSERT INTO shop_entitlements "
                        "(id, user_id, order_id, order_item_id, kind, label, addon_id, "
                        " server_id, slots, status, provisioning_status, created_at, paused_at) "
                        "VALUES (:id, :user_id, :order_id, :item_id, :kind, 'Migration', "
                        " :addon_id, :server_id, :slots, :status, 'ready', now(), "
                        " CASE WHEN :paused THEN now() ELSE NULL END)"
                    ),
                    {
                        "id": ent_id,
                        "user_id": ids["user"],
                        "order_id": ids["order"],
                        "item_id": ids["items"][index],
                        "kind": kind,
                        "addon_id": addon_id,
                        "server_id": server_id,
                        "slots": slots,
                        "status": status,
                        "paused": paused,
                    },
                )
            for server_id in (ids["s2"], ids["s5"]):
                conn.execute(
                    text(
                        "INSERT INTO audit_logs "
                        "(user_id, action, target_type, target_id, origin, details, created_at) "
                        "VALUES (:user_id, 'shop.server.slots_updated', 'server', :tid, "
                        " 'direct', :details, now())"
                    ),
                    {
                        "user_id": ids["user"],
                        "tid": str(server_id),
                        "details": json.dumps(
                            {"slots": 21, "base_slots": 16, "extra_slots": 5}
                        ),
                    },
                )

        # Ausgelieferter Stand: 01 ist gestempelt, Spalte da, Werte NULL.
        command.upgrade(config, "20261220_01")
        with engine.connect() as conn:
            version = conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar()
            assert version == "20261220_01"
            assert (
                conn.execute(
                    text("SELECT COUNT(*) FROM shop_entitlements WHERE slots_applied IS NULL")
                ).scalar()
                == len(ent_rows)
            )
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE shop_entitlements SET slots_applied = 99 WHERE id = 9005")
            )

        command.upgrade(config, "head")
        with engine.connect() as conn:
            version = conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar()
            assert version == "20261220_02"
            werte = dict(
                conn.execute(
                    text(
                        "SELECT id, slots_applied FROM shop_entitlements "
                        "WHERE id BETWEEN 9001 AND 9008"
                    )
                ).all()
            )
        # s1: Basis-only 16 -> Extra nicht angewandt; s2: Audit belegt 16+5;
        # s3: Vertrag 16 + 5; s4: Server pausiert; s5: gesetzter Wert bleibt.
        assert werte == {
            9001: 0,
            9002: 5,
            9003: 5,
            9004: 0,
            9005: 99,
            9006: 0,
            9007: 0,
            9008: 0,
        }

        # Rueckwaerts auf 01 laesst Werte stehen: gesetzte (9005 = 99), vor
        # 02 gesetzte und nach 02 gefuellte Werte ueberleben auch ein
        # erneutes Upgrade.
        erwartet = {
            9001: 0,
            9002: 5,
            9003: 5,
            9004: 0,
            9005: 99,
            9006: 0,
            9007: 0,
            9008: 0,
        }
        command.downgrade(config, "20261220_01")
        with engine.connect() as conn:
            werte = dict(
                conn.execute(
                    text(
                        "SELECT id, slots_applied FROM shop_entitlements "
                        "WHERE id BETWEEN 9001 AND 9008"
                    )
                ).all()
            )
        assert werte == erwartet
        command.upgrade(config, "head")
        with engine.connect() as conn:
            werte = dict(
                conn.execute(
                    text(
                        "SELECT id, slots_applied FROM shop_entitlements "
                        "WHERE id BETWEEN 9001 AND 9008"
                    )
                ).all()
            )
        assert werte == erwartet

        command.downgrade(config, "20261219_02")
        assert "slots_applied" not in {
            c["name"] for c in inspect(engine).get_columns("shop_entitlements")
        }
        command.upgrade(config, "head")
        assert "slots_applied" in {
            c["name"] for c in inspect(engine).get_columns("shop_entitlements")
        }
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_docs_edit_and_quota_migration_roundtrip(pg_wegwerf):
    """20261219_02: Pass-Stufen erhalten Docs-Standardwerte, Rollen docs.edit."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import Role
    from services.shop_fulfillment_service import ensure_shop_role_allowed

    db_url = pg_wegwerf("docs-edit-quota")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261219_01")
        insp = inspect(engine)
        assert "docs_storage_mb" not in {
            c["name"] for c in insp.get_columns("pass_plans")
        }
        assert not insp.has_table("role_docs_quotas")

        plan_insert = text(
            "INSERT INTO pass_plans ("
            "slug, name, accent_color, sort_order, is_default_free, is_featured, active, "
            "monthly_price_cents, currency, tax_rate_percent, "
            "ai_router_only, ai_soft_cap_downgrade, ai_allow_all_models, "
            "frontend_max_cpu_cores, frontend_max_memory_mb, frontend_build_timeout_seconds, "
            "frontend_max_concurrent_builds, frontend_max_previews_per_server, "
            "auto_backups_enabled, max_teams_owned, "
            "can_use_animated_cosmetics, can_upload_custom_cosmetics, max_custom_cosmetics, "
            "includes_catalog_cosmetics, created_at, updated_at"
            ") VALUES ("
            ":slug, :slug, '#10b981', 0, false, false, true, "
            "0, 'EUR', 19, "
            "false, false, true, "
            "2, 2048, 900, "
            "1, 5, "
            "false, 2, "
            "false, false, 0, "
            "false, NOW(), NOW()"
            ")"
        )
        with engine.begin() as conn:
            for slug in ("free", "plus", "pro", "max"):
                conn.execute(plan_insert, {"slug": slug})
        with Session(engine) as db:
            role = Role(name="shop-mig-role", is_system=False)
            db.add(role)
            db.flush()
            from models import RolePermission

            db.add(RolePermission(role_id=role.id, permission_key="docs.use"))
            db.commit()
            role_id = role.id

        command.upgrade(config, "head")
        with engine.connect() as conn:
            werte = dict(
                conn.execute(
                    text("SELECT slug, docs_storage_mb FROM pass_plans")
                ).all()
            )
        assert werte == {"free": 100, "plus": 512, "pro": 2048, "max": 10_240}
        with Session(engine) as db:
            from services import role_service

            keys = set(role_service.role_permission_keys(db, role_id))
            assert {"docs.use", "docs.edit"} <= keys
            # Bestehende Shop-Rolle bleibt nach der Migration shop-konform.
            assert ensure_shop_role_allowed(db, role_id).id == role_id
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_pass_plan_roles_migration_roundtrip(pg_wegwerf):
    """Migration 20261215_02 legt Stufen-Rollen an und senkt Alt-Free auf 0 Teams."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import PassPlanRole, Role

    db_url = pg_wegwerf("pass-plan-rollen")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261215_01")
        assert not inspect(engine).has_table("pass_plan_roles")

        # Das ORM-Modell PassPlan enthaelt Spalten spaeterer Migrationen. Auf
        # dem alten Schema daher nur mit den Spalten dieser Revision arbeiten.
        plan_insert = text(
            "INSERT INTO pass_plans ("
            "slug, name, accent_color, sort_order, is_default_free, is_featured, active, "
            "monthly_price_cents, currency, tax_rate_percent, "
            "ai_router_only, ai_soft_cap_downgrade, ai_allow_all_models, "
            "frontend_max_cpu_cores, frontend_max_memory_mb, frontend_build_timeout_seconds, "
            "frontend_max_concurrent_builds, frontend_max_previews_per_server, "
            "auto_backups_enabled, max_teams_owned, "
            "can_use_animated_cosmetics, can_upload_custom_cosmetics, max_custom_cosmetics, "
            "includes_catalog_cosmetics, created_at, updated_at"
            ") VALUES ("
            ":slug, :name, '#10b981', 0, :is_default_free, false, true, "
            "0, 'EUR', 19, "
            "false, false, true, "
            "2, 2048, 900, "
            "1, 5, "
            "false, 2, "
            "false, false, 0, "
            "false, NOW(), NOW()"
            ") RETURNING id"
        )
        with engine.begin() as conn:
            free_id = conn.execute(
                plan_insert,
                {"slug": "free", "name": "Free", "is_default_free": True},
            ).scalar_one()
            paid_id = conn.execute(
                plan_insert,
                {"slug": "plus", "name": "Plus", "is_default_free": False},
            ).scalar_one()
        with Session(engine) as db:
            role = Role(name="mig-ai", is_system=False)
            db.add(role)
            db.commit()
            role_id = role.id

        command.upgrade(config, "20261215_02")
        insp = inspect(engine)
        assert insp.has_table("pass_plan_roles")
        cols = {c["name"] for c in insp.get_columns("pass_plan_roles")}
        assert {"plan_id", "role_id", "origin", "created_at"} <= cols
        with engine.connect() as conn:
            teams = dict(
                conn.execute(
                    text("SELECT id, max_teams_owned FROM pass_plans WHERE id IN (:free, :paid)"),
                    {"free": free_id, "paid": paid_id},
                ).all()
            )
            assert teams[free_id] == 0
            assert teams[paid_id] == 2
        with Session(engine) as db:
            db.add(PassPlanRole(plan_id=free_id, role_id=role_id, origin="operator"))
            db.commit()
            db.add(PassPlanRole(plan_id=free_id, role_id=role_id, origin="operator"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

        command.downgrade(config, "20261215_01")
        assert not inspect(engine).has_table("pass_plan_roles")
        with engine.connect() as conn:
            assert conn.execute(
                text("SELECT max_teams_owned FROM pass_plans WHERE id = :id"),
                {"id": free_id},
            ).scalar_one() == 0
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_shop_coupon_pass_scope_migration_roundtrip(pg_wegwerf):
    """Migration 20261215_03 erweitert den Gutschein-Bereich um den Maunting Pass."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect

    import models  # noqa: F401
    from config import settings
    from database import Base

    def scope_constraint(engine) -> str:
        for constraint in inspect(engine).get_check_constraints("shop_coupons"):
            if constraint.get("name") == "ck_shop_coupons_scope":
                return constraint.get("sqltext") or ""
        raise AssertionError("ck_shop_coupons_scope fehlt")

    db_url = pg_wegwerf("shop-coupon-pass-scope")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        assert "'pass'" in scope_constraint(engine)

        command.downgrade(config, "20261215_02")
        assert "'pass'" not in scope_constraint(engine)

        command.upgrade(config, "20261215_03")
        assert "'pass'" in scope_constraint(engine)
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_monitoring_foundation_migration_roundtrip(pg_wegwerf):
    """Migration 20261216_03 legt Monitoring-Tabellen an und fuellt Pass-Presets."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import PassPlan

    db_url = pg_wegwerf("monitoring-foundation")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    monitoring_tables = {
        "monitoring_status_pages",
        "monitoring_targets",
        "monitoring_maintenance_windows",
        "monitoring_alert_channels",
        "monitoring_probe_samples",
        "monitoring_rollups_hourly",
        "monitoring_rollups_daily",
        "monitoring_status_incidents",
        "monitoring_status_incident_updates",
        "role_monitoring_quotas",
    }
    monitoring_cols = {
        "monitoring_min_interval_seconds",
        "monitoring_max_servers",
        "monitoring_max_endpoints",
        "monitoring_custom_domain_enabled",
        "monitoring_uptime_history_days",
        "monitoring_discord_alerts_enabled",
    }
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        with Session(engine) as db:
            for slug, name, is_free in (
                ("free", "Free", True),
                ("plus", "Plus", False),
                ("pro", "Pro", False),
                ("max", "Max", False),
            ):
                db.add(PassPlan(slug=slug, name=name, is_default_free=is_free))
            db.commit()

        command.downgrade(config, "20261216_02")
        insp = inspect(engine)
        assert monitoring_tables.isdisjoint(set(insp.get_table_names()))
        assert monitoring_cols.isdisjoint(
            {c["name"] for c in insp.get_columns("pass_plans")}
        )

        command.upgrade(config, "20261216_03")
        insp = inspect(engine)
        assert monitoring_tables <= set(insp.get_table_names())
        cols = {c["name"] for c in insp.get_columns("pass_plans")}
        assert monitoring_cols <= cols
        # max_domains kommt erst mit 20261217_02; auf 20261216_03 darf sie nicht existieren.
        assert "max_domains" not in cols
        pass_checks = {
            ck["name"] for ck in insp.get_check_constraints("pass_plans") if ck.get("name")
        }
        assert {
            "ck_pass_plans_monitoring_min_interval",
            "ck_pass_plans_monitoring_max_servers",
            "ck_pass_plans_monitoring_max_endpoints",
            "ck_pass_plans_monitoring_history_days",
        } <= pass_checks
        shop_checks = {
            ck["name"]: ck.get("sqltext") or ""
            for ck in insp.get_check_constraints("shop_addons")
        }
        assert "monitoring" in shop_checks.get("ck_shop_addons_category", "")
        assert "extra_monitored_servers" in {
            c["name"] for c in insp.get_columns("shop_addons")
        }
        incident_uniques = {
            u["name"] for u in insp.get_unique_constraints("monitoring_status_incidents")
        }
        assert "uq_monitoring_status_incidents_uuid" in incident_uniques
        incident_indexes = {
            i["name"]: i for i in insp.get_indexes("monitoring_status_incidents")
        }
        assert "ix_monitoring_status_incidents_uuid" in incident_indexes
        assert not incident_indexes["ix_monitoring_status_incidents_uuid"].get("unique")

        # Das ORM-Modell PassPlan enthaelt inzwischen max_domains (20261217_02).
        # Auf 20261216_03 daher nur die Spalten dieser Revision lesen.
        with engine.connect() as conn:
            expected = {
                "free": (300, 2, 2, False, 7, False),
                "plus": (60, 5, 5, True, 30, True),
                "pro": (30, 15, 15, True, 90, True),
                "max": (15, None, None, True, 365, True),
            }
            for slug, values in expected.items():
                row = conn.execute(
                    text(
                        "SELECT monitoring_min_interval_seconds, "
                        "monitoring_max_servers, monitoring_max_endpoints, "
                        "monitoring_custom_domain_enabled, "
                        "monitoring_uptime_history_days, "
                        "monitoring_discord_alerts_enabled "
                        "FROM pass_plans WHERE slug = :slug"
                    ),
                    {"slug": slug},
                ).one()
                assert tuple(row) == values

        command.downgrade(config, "20261216_02")
        insp = inspect(engine)
        assert monitoring_tables.isdisjoint(set(insp.get_table_names()))
        assert monitoring_cols.isdisjoint(
            {c["name"] for c in insp.get_columns("pass_plans")}
        )

        command.upgrade(config, "head")
        head_insp = inspect(engine)
        assert monitoring_tables <= set(head_insp.get_table_names())
        assert "max_domains" in {
            c["name"] for c in head_insp.get_columns("pass_plans")
        }
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_monitoring_probes_migration_roundtrip(pg_wegwerf):
    """Migration 20261216_04 ergaenzt Zielstatus, target_key und sample_uid."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.exc import IntegrityError

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("monitoring-probes")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    target_cols = {
        "target_key",
        "last_checked_at",
        "last_status",
        "last_latency_ms",
        "last_error_code",
        "last_success",
    }
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261216_03")
        insp = inspect(engine)
        assert target_cols.isdisjoint(
            {c["name"] for c in insp.get_columns("monitoring_targets")}
        )
        assert "sample_uid" not in {
            c["name"] for c in insp.get_columns("monitoring_probe_samples")
        }
        assert "uq_monitoring_targets_operator_key" not in {
            i["name"] for i in insp.get_indexes("monitoring_targets")
        }

        command.upgrade(config, "20261216_04")
        insp = inspect(engine)
        assert target_cols <= {
            c["name"] for c in insp.get_columns("monitoring_targets")
        }
        assert "sample_uid" in {
            c["name"] for c in insp.get_columns("monitoring_probe_samples")
        }
        index_names = {i["name"] for i in insp.get_indexes("monitoring_targets")}
        index_names |= {i["name"] for i in insp.get_indexes("monitoring_probe_samples")}
        assert {
            "uq_monitoring_targets_operator_key",
            "uq_monitoring_probe_samples_uid",
        } <= index_names

        # Partieller Unique-Index: mehrere NULL erlaubt, doppelte Schluessel nicht.
        insert = text(
            "INSERT INTO monitoring_targets (scope, probe_type, name, target_key, "
            "public_visible, timeout_seconds, enabled, created_at, updated_at) "
            "VALUES ('operator', 'http', :name, :key, false, 10, true, now(), now())"
        )
        with engine.begin() as conn:
            conn.execute(insert, {"name": "frei-a", "key": None})
            conn.execute(insert, {"name": "frei-b", "key": None})
            conn.execute(insert, {"name": "kern", "key": "core:database"})
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(insert, {"name": "kern-doppelt", "key": "core:database"})

        command.downgrade(config, "20261216_03")
        insp = inspect(engine)
        assert target_cols.isdisjoint(
            {c["name"] for c in insp.get_columns("monitoring_targets")}
        )
        assert "sample_uid" not in {
            c["name"] for c in insp.get_columns("monitoring_probe_samples")
        }
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_monitoring_alert_pipeline_migration_roundtrip(pg_wegwerf):
    """Migration 20261216_05 legt Alarmzustand, Zustellprotokoll und Overrides an."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.exc import IntegrityError

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("monitoring-alert-pipeline")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    alert_tables = {"monitoring_alert_states", "monitoring_alert_deliveries"}
    override_cols = {
        "alert_failure_threshold",
        "alert_recovery_threshold",
        "alert_cooldown_seconds",
    }
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261216_04")
        insp = inspect(engine)
        assert alert_tables.isdisjoint(set(insp.get_table_names()))
        for table in ("monitoring_targets", "monitoring_status_pages"):
            assert override_cols.isdisjoint(
                {c["name"] for c in insp.get_columns(table)}
            )
            checks = {ck["name"] for ck in insp.get_check_constraints(table)}
            assert f"ck_{table}_alert_thresholds" not in checks

        command.upgrade(config, "20261216_05")
        insp = inspect(engine)
        assert alert_tables <= set(insp.get_table_names())
        for table in ("monitoring_targets", "monitoring_status_pages"):
            assert override_cols <= {c["name"] for c in insp.get_columns(table)}
            checks = {ck["name"] for ck in insp.get_check_constraints(table)}
            assert f"ck_{table}_alert_thresholds" in checks
        index_names = {i["name"] for i in insp.get_indexes("monitoring_alert_states")}
        index_names |= {
            i["name"] for i in insp.get_indexes("monitoring_alert_deliveries")
        }
        assert {
            "ix_monitoring_alert_states_outage",
            "ix_monitoring_alert_deliveries_channel_created",
            "ix_monitoring_alert_deliveries_scope_created",
            "ix_monitoring_alert_deliveries_target",
            "uq_monitoring_alert_deliveries_dedup",
        } <= index_names

        with engine.begin() as conn:
            target_id = conn.execute(
                text(
                    "INSERT INTO monitoring_targets (scope, probe_type, name, "
                    "public_visible, timeout_seconds, enabled, created_at, updated_at) "
                    "VALUES ('operator', 'http', 'kern', false, 10, true, now(), now()) "
                    "RETURNING id"
                )
            ).scalar_one()
        alert_state_insert = text(
            "INSERT INTO monitoring_alert_states (target_id, created_at, updated_at) "
            "VALUES (:target_id, now(), now())"
        )
        with engine.begin() as conn:
            conn.execute(alert_state_insert, {"target_id": target_id})
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(alert_state_insert, {"target_id": target_id})

        delivery_insert = text(
            "INSERT INTO monitoring_alert_deliveries "
            "(channel_type, scope, event_type, dedup_key) "
            "VALUES ('email', 'operator', 'test', :dedup_key)"
        )
        with engine.begin() as conn:
            conn.execute(delivery_insert, {"dedup_key": None})
            conn.execute(delivery_insert, {"dedup_key": None})
            conn.execute(delivery_insert, {"dedup_key": "kanal-1:test"})
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(delivery_insert, {"dedup_key": "kanal-1:test"})

        command.downgrade(config, "20261216_04")
        insp = inspect(engine)
        assert alert_tables.isdisjoint(set(insp.get_table_names()))
        for table in ("monitoring_targets", "monitoring_status_pages"):
            assert override_cols.isdisjoint(
                {c["name"] for c in insp.get_columns(table)}
            )
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_maintenance_mode_migration_roundtrip(pg_wegwerf):
    """Migration 20261217_01 ergaenzt Guardian-Wartungszustand und shutdown_servers."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text

    import models  # noqa: F401
    from config import settings
    from database import Base

    db_url = pg_wegwerf("maintenance-mode")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261216_05")
        insp = inspect(engine)
        assert "guardian_maintenance_json" not in {
            c["name"] for c in insp.get_columns("servers")
        }
        assert "shutdown_servers" not in {
            c["name"] for c in insp.get_columns("monitoring_maintenance_windows")
        }

        command.upgrade(config, "20261217_01")
        insp = inspect(engine)
        assert "guardian_maintenance_json" in {
            c["name"] for c in insp.get_columns("servers")
        }
        window_cols = {
            c["name"]: c for c in insp.get_columns("monitoring_maintenance_windows")
        }
        assert "shutdown_servers" in window_cols
        assert window_cols["shutdown_servers"]["nullable"] is False

        with engine.begin() as conn:
            window_id = conn.execute(
                text(
                    "INSERT INTO monitoring_maintenance_windows "
                    "(scope, title, starts_at, status, restart_on_end, created_at, updated_at) "
                    "VALUES ('panel', 'Wartung', now(), 'scheduled', false, now(), now()) "
                    "RETURNING id"
                )
            ).scalar_one()
            shutdown = conn.execute(
                text(
                    "SELECT shutdown_servers FROM monitoring_maintenance_windows "
                    "WHERE id = :id"
                ),
                {"id": window_id},
            ).scalar_one()
            assert shutdown is False

        command.downgrade(config, "20261216_05")
        insp = inspect(engine)
        assert "guardian_maintenance_json" not in {
            c["name"] for c in insp.get_columns("servers")
        }
        assert "shutdown_servers" not in {
            c["name"] for c in insp.get_columns("monitoring_maintenance_windows")
        }
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_domain_consumers_migration_adopts_status_domains_and_unifies_base_domain(pg_wegwerf):
    """Migration 20261217_03 uebernimmt Status-Domains idempotent in den Domain-Kern."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import (
        DomainAssignment,
        MonitoringStatusPage,
        PanelSetting,
        User,
        UserDomain,
    )

    db_url = pg_wegwerf("domain-consumers")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261217_02")

        with Session(engine) as session:
            owner = User(
                username="dc-owner",
                password_hash="x",
                is_owner=True,
                is_active=True,
            )
            customer = User(
                username="dc-customer",
                password_hash="x",
                is_active=True,
            )
            session.add_all([owner, customer])
            session.flush()
            session.add_all(
                [
                    PanelSetting(
                        key="shop_policy_auto_subdomain_zone",
                        value="shop.example.de",
                    ),
                    PanelSetting(
                        key="frontend_preview_domain", value="preview.example.de"
                    ),
                    PanelSetting(
                        key="cloudflare_default_zone", value="cf.example.de"
                    ),
                    # Kollision: Domain gehoert bereits einem anderen Konto.
                    UserDomain(
                        owner_user_id=customer.id,
                        domain="status.operator.de",
                        verify_token="other-token",
                        verified=True,
                    ),
                ]
            )
            customer_page = MonitoringStatusPage(
                scope="customer",
                owner_user_id=customer.id,
                slug="dc-customer",
                title="Kunde",
                published=True,
                custom_domain="status.kunde.de",
                custom_domain_verified=True,
                custom_domain_verification_token="kunden-token",
            )
            operator_page = MonitoringStatusPage(
                scope="operator",
                title="Betreiber",
                published=True,
                custom_domain="status.operator.de",
                custom_domain_verified=False,
            )
            session.add_all([customer_page, operator_page])
            session.commit()
            owner_id = owner.id
            customer_id = customer.id
            customer_page_id = customer_page.id

        command.upgrade(config, "head")

        with engine.connect() as conn:
            settings_map = dict(
                conn.execute(
                    text("SELECT key, value FROM panel_settings")
                ).all()
            )
            assert settings_map.get("monitoring_status_base_domain") == "shop.example.de"
            assert "shop_policy_auto_subdomain_zone" not in settings_map
            assert "frontend_preview_domain" not in settings_map
            assert settings_map.get("cloudflare_default_zone") == "cf.example.de"

            adopted = conn.execute(
                text(
                    "SELECT owner_user_id, verified, verify_token FROM user_domains "
                    "WHERE domain = 'status.kunde.de'"
                )
            ).mappings().one()
            assert adopted["owner_user_id"] == customer_id
            assert adopted["verified"] is True
            assert adopted["verify_token"] == "kunden-token"

            assignment = conn.execute(
                text(
                    "SELECT domain_id, purpose, hostname, target_type, target_id, state "
                    "FROM domain_assignments WHERE hostname = 'status.kunde.de'"
                )
            ).mappings().one()
            assert assignment["purpose"] == "monitoring_status"
            assert assignment["target_type"] == "status_page"
            assert assignment["target_id"] == str(customer_page_id)
            assert assignment["state"] == "active"

            # Kollision wird uebersprungen; Altspalte bleibt unangetastet.
            operator_assignment = conn.execute(
                text(
                    "SELECT COUNT(*) FROM domain_assignments "
                    "WHERE hostname = 'status.operator.de'"
                )
            ).scalar_one()
            assert operator_assignment == 0
            operator_domain_owner = conn.execute(
                text(
                    "SELECT owner_user_id FROM user_domains "
                    "WHERE domain = 'status.operator.de'"
                )
            ).scalar_one()
            assert operator_domain_owner == customer_id

        # Erneuter Lauf (Downgrade ist datenerhaltend) legt nichts doppelt an.
        command.downgrade(config, "20261217_02")
        command.upgrade(config, "head")
        with Session(engine) as session:
            domains = (
                session.query(UserDomain)
                .filter(UserDomain.domain == "status.kunde.de")
                .all()
            )
            assignments = (
                session.query(DomainAssignment)
                .filter(DomainAssignment.hostname == "status.kunde.de")
                .all()
            )
            assert len(domains) == 1
            assert len(assignments) == 1
            assert owner_id is not None
    finally:
        engine.dispose()
        settings.database_url = vorher


def test_user_domains_migration_roundtrip(pg_wegwerf):
    """Migration 20261217_02 legt user_domains, domain_assignments und Rollen-Kontingent an."""
    from pathlib import Path

    from alembic import command
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session

    import models  # noqa: F401
    from config import settings
    from database import Base
    from models import User

    db_url = pg_wegwerf("user-domains")
    vorher = settings.database_url
    settings.database_url = db_url
    config = _memory_migration_config(Path(__file__).resolve().parent.parent)
    engine = create_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        command.stamp(config, "head")
        command.downgrade(config, "20261217_01")
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        assert "user_domains" not in tables
        assert "domain_assignments" not in tables
        assert "role_domain_quotas" not in tables
        assert "max_domains" not in {
            c["name"] for c in insp.get_columns("pass_plans")
        }

        command.upgrade(config, "20261217_02")
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        assert {"user_domains", "domain_assignments", "role_domain_quotas"}.issubset(
            tables
        )
        assert "max_domains" in {
            c["name"] for c in insp.get_columns("pass_plans")
        }
        assert "ck_pass_plans_max_domains" in {
            ck["name"] for ck in insp.get_check_constraints("pass_plans")
        }

        with Session(engine) as session:
            owner = User(
                username="migration-owner",
                password_hash="x",
                is_owner=True,
                is_active=True,
            )
            session.add(owner)
            session.commit()
            user_id = owner.id

        with engine.begin() as conn:
            domain_id = conn.execute(
                text(
                    "INSERT INTO user_domains "
                    "(owner_user_id, domain, verify_token, verified, created_at, updated_at) "
                    "VALUES (:owner, 'migration.de', 'tok', false, now(), now()) "
                    "RETURNING id"
                ),
                {"owner": user_id},
            ).scalar_one()
            assignment_id = conn.execute(
                text(
                    "INSERT INTO domain_assignments "
                    "(domain_id, purpose, hostname, target_type, target_id, state, created_at, updated_at) "
                    "VALUES (:domain, 'server_web', 'web.migration.de', 'server', '1', 'pending_dns', now(), now()) "
                    "RETURNING id"
                ),
                {"domain": domain_id},
            ).scalar_one()
            assert assignment_id

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO user_domains "
                        "(owner_user_id, domain, verify_token, verified, created_at, updated_at) "
                        "VALUES (:owner, 'migration.de', 'tok2', false, now(), now())"
                    ),
                    {"owner": user_id},
                )

        command.downgrade(config, "20261217_01")
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        assert "user_domains" not in tables
        assert "domain_assignments" not in tables
        assert "role_domain_quotas" not in tables
        assert "max_domains" not in {
            c["name"] for c in insp.get_columns("pass_plans")
        }
        command.upgrade(config, "head")
    finally:
        engine.dispose()
        settings.database_url = vorher
