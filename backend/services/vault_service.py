from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import html
import json
import secrets
from typing import Sequence
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from fastapi import HTTPException

from models.team import Team, TeamMember, TeamVaultKey
from models.user import User
from models.vault_entry import VaultEntry
from models.vault_hint import VaultHint
from models.vault_user_setting import VaultUserSetting
from models.vault_blind_bucket import VaultBlindBucket
from models.vault_bucket_format import VaultBucketFormat
from models.vault_bucket_tombstone import VaultBucketTombstone
from models.vault_sicherungszugang import VaultSicherungszugang
from schemas.vault import (
    VaultBlindSyncRequest,
    VaultEntryOut,
    VaultHintStatusResponse,
    VaultMutation,
    VaultSaltResponse,
    VaultSyncRequest,
    VaultSyncResponse,
)
from services import vault_blob_service
from services.auth_service import AuthService
from services.dis_client import DisClient, DisSidecarError


def _now() -> datetime:
    return datetime.now(timezone.utc)


class VaultBucketAccessDenied(Exception):
    """Raised when a user attempts to access a bucket not belonging to them."""


class VaultBucketUnauthorized(Exception):
    """Raised when an invalid auth_token is supplied for a blind vault bucket."""


class VaultBucketAlreadyBound(Exception):
    """Raised when a blind verifier already exists and must not be overwritten."""


class VaultClientZuAlt(Exception):
    """Die App ist aelter als das Format, das dieser Bucket verlangt."""


class VaultZurueckgesetzt(Exception):
    """Der Bucket wurde zurueckgesetzt oder mit seinem Konto geloescht (410)."""


class VaultOhneBucket(Exception):
    """Das Konto hat keinen Bucket; die Dateien wissen nicht, wohin."""


class VaultSalzGesetzt(Exception):
    """Das Konto hat schon ein anderes Salz; ein neues gibt es nur ueber das Zuruecksetzen (409)."""


class VaultUngebundenVoll(Exception):
    """Ein verwaister blinder Bucket ohne Kontobindung hat das Sicherheitslimit erreicht (507)."""


UNBOUND_BUCKET_MAX_BYTES = 64 * 1024 * 1024
UNBOUND_BUCKET_MAX_ENTRIES = 10_000


# ─── Das Konto in den Tresortabellen ─────────────────────────────────────────
#
# Die Tresortabellen nennen kein Konto im Klartext. Bis 01.10.2026 stand die
# `user_id` in `vault_user_settings`, `vault_hints` und `vault_blobs`: wer die
# Datenbank las, sah, wem welcher Tresor gehoert und wie viele und wie grosse
# Dateien darin liegen. Heute steht dort ein HMAC der Kontonummer, den nur der
# DIS-Sidecar rechnen kann. Der Server erfaehrt die Zuordnung, solange eine
# angemeldete Anfrage laeuft.
#
# Abbau des Altbestands: Die Spalte `user_id` in `vault_user_settings` und
# `vault_hints` bleibt nur fuer Installationen, die von einem Stand vor
# Migration 20261001_01 kommen; der Start stellt sie um (`kontoindex_nachziehen`).
# Ein Release, nachdem jede Installation einmal mit 20261001_01 gestartet ist
# (fruehestens das uebernaechste nach dem, das sie bringt), loescht per
# Migration beide Spalten und mit ihnen genau diese Stellen:
# `_eigene_zeile` (Rueckfall), `kontoindex_nachziehen` samt Aufruf in
# `dis_altbestand`, `_bucket_besitzer` (`alt:`), `konto_umstellen` samt seinen
# Aufrufern (Export, Kontoloeschung) und die Felder in beiden Modellen.

_KONTO_INDEX: dict[int, str] = {}


@dataclass(frozen=True)
class TresorKonto:
    """Ein Konto, wie die Tresortabellen es kennen.

    ``index`` steht in der Datenbank. ``user_id`` dient nur dem Altbestand
    und der AAD des Hinweises; geschrieben wird sie nie.
    """

    user_id: int
    index: str


def tresor_konto(user_id: int) -> TresorKonto:
    """Rechnet den Index ueber den Sidecar und merkt ihn sich im Prozess.

    Der Wert haengt nur an Kontonummer und Sidecar-Schluessel, er aendert sich
    also nie. Scheitert der Sidecar, fliegt ``DisSidecarError``, und nichts
    wird gemerkt.
    """
    index = _KONTO_INDEX.get(user_id)
    if index is None:
        index = DisClient.blind_index([f"vault:konto\n{user_id}"])[0]
        _KONTO_INDEX[user_id] = index
    return TresorKonto(user_id=user_id, index=index)


def tresor_konto_oder_503(user_id: int, meldung: str = "Der Tresor ist gerade nicht erreichbar.") -> TresorKonto:
    """``tresor_konto`` fuer Routen: ohne Sidecar 503 mit ``meldung`` statt 500.

    Auch fuer Wege, die vor einem Einmal-Nachweis pruefen (Export, Loeschung),
    damit der Nachweis nicht verbraucht wird, wenn danach nichts gehen kann.
    """
    from fastapi import HTTPException

    try:
        return tresor_konto(user_id)
    except DisSidecarError as exc:
        raise HTTPException(status_code=503, detail=meldung) from exc


def _eigene_zeile(db: Session, modell, konto: TresorKonto):
    """Die Zeile des Kontos in ``vault_user_settings`` bzw. ``vault_hints``.

    Findet sie den Index nicht, sucht sie nach der alten ``user_id`` und
    stellt die Zeile gleich um. Ohne diesen Rueckfall waere ein Tresor
    zwischen Update und Nachzug beim Start unsichtbar.
    """
    # Frisch aus der Datenbank, auch wenn die Sitzung die Zeile schon kennt:
    # wer unter einer Sperre liest, braucht den Stand danach.
    zeile = db.scalar(
        select(modell).where(modell.konto_index == konto.index).execution_options(populate_existing=True)
    )
    if zeile is None:
        zeile = db.scalar(select(modell).where(modell.user_id == konto.user_id))
        if zeile is not None:
            zeile.konto_index = konto.index
            zeile.user_id = None
            db.flush()
    return zeile


def kontoindex_nachziehen(db: Session) -> set[str]:
    """Setzt den Index im Altbestand und leert die ``user_id``. Laeuft beim Start.

    Gibt die Tabellen zurueck, in denen sich etwas geaendert hat: dort liegt
    die alte Zeilenversion mit ``user_id`` noch in der Datei, bis VACUUM FULL
    sie entfernt.
    """
    geaendert: set[str] = set()
    for modell in (VaultUserSetting, VaultHint):
        zeilen = db.scalars(select(modell).where(modell.user_id.isnot(None))).all()
        for anfang in range(0, len(zeilen), 1000):
            teil = zeilen[anfang:anfang + 1000]
            indizes = DisClient.blind_index([f"vault:konto\n{z.user_id}" for z in teil])
            for zeile, index in zip(teil, indizes):
                _KONTO_INDEX[zeile.user_id] = index
                zeile.konto_index = index
                zeile.user_id = None
            db.commit()
        if zeilen:
            geaendert.add(modell.__tablename__)
    return geaendert


def einstellung(db: Session, konto: TresorKonto) -> VaultUserSetting | None:
    return _eigene_zeile(db, VaultUserSetting, konto)


def konto_umstellen(db: Session, konto: TresorKonto) -> None:
    """Stellt den Altbestand eines Kontos auf den Index um. Committet nicht."""
    _eigene_zeile(db, VaultUserSetting, konto)
    _eigene_zeile(db, VaultHint, konto)


def eigener_bucket(db: Session, konto: TresorKonto) -> str:
    """Der Bucket des Kontos, an dem seine Dateien haengen."""
    zeile = einstellung(db, konto)
    if zeile is None or not zeile.bucket_id:
        raise VaultOhneBucket("Zu diesem Konto ist kein Tresor hinterlegt.")
    return zeile.bucket_id


def _pruefe_format(db: Session, bucket_id: str, client_format: int | None, min_client_format: int | None) -> None:
    """Laesst nur Apps an den Bucket, die seine Eintraege beim Speichern nicht verstuemmeln.

    Eine App vor 09/2026 schreibt jeden Eintrag aus einer festen Feldliste neu
    und verliert dabei Papierkorb, Archiv und Dateiverweise. Hat eine neuere App
    den Bucket einmal hochgestuft, weist der Server aeltere ab, lesend wie
    schreibend: sie wuerde die fremden Eintraege sonst als ihre eigenen zeigen.
    Herabstufen geht nicht.
    """
    eigenes = client_format or 0
    zeile = db.get(VaultBucketFormat, bucket_id)
    verlangt = zeile.min_client_format if zeile is not None else 0
    if eigenes < verlangt:
        raise VaultClientZuAlt("Diese App ist zu alt fuer diesen Tresor. Bitte aktualisieren.")
    if min_client_format and min_client_format > verlangt and min_client_format <= eigenes:
        # Zwei Geraete koennen zugleich zum ersten Mal hochstufen: einfuegen
        # oder anheben in einem Schritt, nie herabsetzen.
        anweisung = pg_insert(VaultBucketFormat).values(
            bucket_id=bucket_id, min_client_format=min_client_format, updated_at=_now()
        )
        db.execute(
            anweisung.on_conflict_do_update(
                index_elements=[VaultBucketFormat.bucket_id],
                set_={
                    "min_client_format": func.greatest(VaultBucketFormat.min_client_format, anweisung.excluded.min_client_format),
                    "updated_at": anweisung.excluded.updated_at,
                },
            )
        )
        db.commit()


# ─── Gemeinsamer Kern beider Sync-Pfade ──────────────────────────────────────
#
# Die Leitregel des Tresors, aus der die Autorisierung beider Endpunkte folgt:
#
#     Ein Bucket, der bereits Daten traegt, darf niemals von einem neuen
#     Prinzipal beansprucht werden — weder blind noch angemeldet.
#
# Bis zum Audit vom 22.09.2026 galt das an keiner der beiden Stellen: der blinde
# Pfad registrierte jeden unbekannten Bucket per Trust-On-First-Use und loeste
# dabei die Kontokopplung, der Cookie-Pfad nahm jeden ungekoppelten Bucket in
# Besitz. Zusammen ergab das eine unauthentifizierte Uebernahme fremder Tresore.


def _bucket_hat_eintraege(db: Session, bucket_id: str) -> bool:
    """Traegt dieser Bucket bereits Ciphertext — also etwas zu verlieren?"""
    return db.scalar(
        select(VaultEntry.id).where(VaultEntry.bucket_id == bucket_id).limit(1)
    ) is not None


def _bucket_besitzer(db: Session, bucket_id: str) -> str | None:
    """Der Kontoindex, an den dieser Bucket gekoppelt ist — oder None.

    Eine Altzeile ohne Index zaehlt als gekoppelt: sie bekommt ``alt:`` und
    passt damit auf kein Konto. Wer sie besitzt, hat sie vorher beim Lesen
    ueber ``einstellung`` schon umgestellt.
    """
    zeile = db.execute(
        select(VaultUserSetting.konto_index, VaultUserSetting.user_id).where(VaultUserSetting.bucket_id == bucket_id)
    ).first()
    if zeile is None:
        return None
    return zeile.konto_index or f"alt:{zeile.user_id}"


def _pruefe_nicht_beerdigt(db: Session, bucket_id: str) -> None:
    """Ein beerdigter Bucket nimmt nichts mehr an und wird nie neu vergeben (``VaultBucketTombstone``)."""
    if vault_blob_service.ist_beerdigt(db, bucket_id):
        raise VaultZurueckgesetzt("Dieser Tresor wurde zurückgesetzt.")


def _bucket_fremd_belegt(
    db: Session,
    bucket_id: str,
    *,
    ausgenommen_team_id: int | None = None,
    ausgenommen_konto_index: str | None = None,
    erlaubter_staging_bucket: str | None = None,
    erlaube_blind_row: bool = False,
    erlaube_vorhandene_eintraege: bool = False,
) -> bool:
    """Gemeinsames Prädikat für alle Bucket-Anspruchspfade (N4).

    Prüft Blind-Row, Kontobesitzer, fremde Pending/Old-Buckets, Team-Buckets
    (active/pending/old) sowie vorhandene Einträge.
    """
    b = bucket_id.lower()

    if not erlaube_blind_row and db.get(VaultBlindBucket, b) is not None:
        return True

    besitzer = _bucket_besitzer(db, b)
    if besitzer is not None and besitzer != ausgenommen_konto_index:
        return True

    anderes_konto = (
        db.query(VaultUserSetting.konto_index)
        .filter(
            (func.lower(VaultUserSetting.pending_bucket_id) == b)
            | (func.lower(VaultUserSetting.old_bucket_id) == b)
        )
        .first()
    )
    if anderes_konto is not None and anderes_konto[0] != ausgenommen_konto_index:
        return True

    team_query = db.query(Team.id).filter(
        (func.lower(Team.vault_bucket_id) == b)
        | (func.lower(Team.vault_pending_bucket_id) == b)
        | (func.lower(Team.vault_old_bucket_id) == b)
    )
    if ausgenommen_team_id is not None:
        team_query = team_query.filter(Team.id != ausgenommen_team_id)
    if team_query.first() is not None:
        return True

    if (
        not erlaube_vorhandene_eintraege
        and b != (erlaubter_staging_bucket or "").lower()
        and _bucket_hat_eintraege(db, b)
    ):
        return True

    return False


def _pruefe_bucket_nicht_vergeben(
    db: Session,
    bucket_id: str,
    *,
    ausgenommen_team_id: int | None = None,
    ausgenommen_konto_index: str | None = None,
    erlaubter_staging_bucket: str | None = None,
) -> None:
    _pruefe_nicht_beerdigt(db, bucket_id)
    if _bucket_fremd_belegt(
        db,
        bucket_id,
        ausgenommen_team_id=ausgenommen_team_id,
        ausgenommen_konto_index=ausgenommen_konto_index,
        erlaubter_staging_bucket=erlaubter_staging_bucket,
    ):
        raise HTTPException(status_code=403, detail="Der angegebene Tresor-Bucket ist bereits vergeben.")


def _beanspruchen(db: Session, bucket_id: str) -> None:
    """Sperrt den Bucket fuer einen Erstanspruch und prueft danach erneut, ob er beerdigt ist.

    Bis 02.10.2026 lag die Pruefung vor dem Anspruch und ohne Sperre. Lief das
    Zuruecksetzen dazwischen, koppelte ein anderes Geraet den beerdigten Bucket
    wieder ans Konto, und das Einrichten eines neuen Tresors scheiterte danach
    an „Bucket kann nicht nachtraeglich geaendert werden".
    """
    _sperre_bucket(db, bucket_id)
    _pruefe_nicht_beerdigt(db, bucket_id)


def _sperre_konto(db: Session, konto: TresorKonto) -> None:
    """Sperrt den Tresor eines Kontos bis zum Ende der Transaktion.

    Anders als die Bucket-Sperre greift sie auch, wenn zwei Geraete
    verschiedene Buckets nennen. Wer sie nimmt, nimmt sie vor jeder
    Bucket-Sperre.
    """
    schluessel = int.from_bytes(hashlib.sha256(f"vault-konto:{konto.index}".encode()).digest()[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:schluessel)"), {"schluessel": schluessel})


def _sperre_bucket(db: Session, bucket_id: str) -> None:
    """Serialisiert die Revisionsvergabe eines Buckets gegen parallele Syncs.

    Ohne diese Sperre lesen zwei gleichzeitige Syncs dasselbe ``max(revision)``
    und vergeben beide dieselbe naechste Nummer. Zwei Eintraege mit gleicher
    Revision sind eine Luecke im Wasserzeichen des Clients: wer den einen sieht
    und ``since_revision`` fortschreibt, bekommt den anderen nie wieder
    angeboten — stiller Datenverlust in einem Tresor.

    PostgreSQL haelt die Sperre bis zum Ende der Transaktion, also bis zum
    ``commit`` des Aufrufers. Es ist dieselbe Sperre wie beim Anlegen eines
    Blobs und beim Zuruecksetzen (``vault_blob_service.sperre_bucket``).
    """
    vault_blob_service.sperre_bucket(db, bucket_id)


def _wende_mutationen_an(
    db: Session, bucket_id: str, mutations: Sequence[VaultMutation]
) -> list[str]:
    """Schreibt die Mutationen des Clients und vergibt monoton steigende Revisionen.

    Die naechste Revision kommt ausschliesslich aus dem Serverstand. Das
    ``since_revision`` des Clients geht bewusst **nicht** mehr ein: es ist ein
    frei waehlbares Feld, und mit dem Schema-Maximum (2^53-1) liess sich der
    Zaehler eines Buckets in einem einzigen Request ueber die sichere
    Ganzzahlgrenze von JavaScript heben — danach rechnet jeder Client falsch.

    Liefert die IDs der Mutationen, die an ``expected_revision`` gescheitert sind.
    """
    if not mutations:
        return []

    for versuch in range(2):
        _sperre_bucket(db, bucket_id)
        # Erst unter der Sperre ist sicher, dass kein Zuruecksetzen dazwischenkam.
        _pruefe_nicht_beerdigt(db, bucket_id)

        max_rev_db = db.scalar(
            select(func.max(VaultEntry.revision)).where(VaultEntry.bucket_id == bucket_id)
        ) or 0
        current_rev = int(max_rev_db)

        mutation_ids = [m.id for m in mutations]
        existing_stmt = select(VaultEntry).where(
            VaultEntry.bucket_id == bucket_id,
            VaultEntry.id.in_(mutation_ids),
        )
        existing_map = {row.id: row for row in db.scalars(existing_stmt).all()}

        # Sekundärdeckel für verwaiste registrierte Buckets ohne Kontobindung (H2).
        if _bucket_besitzer(db, bucket_id) is None:
            aktuell_bytes = int(
                db.scalar(
                    select(func.coalesce(func.sum(func.length(VaultEntry.ciphertext)), 0)).where(
                        VaultEntry.bucket_id == bucket_id
                    )
                )
                or 0
            )
            aktuell_anzahl = int(
                db.scalar(
                    select(func.count()).select_from(VaultEntry).where(VaultEntry.bucket_id == bucket_id)
                )
                or 0
            )
            delta_bytes = 0
            neue_ids: set[str] = set()
            for m in mutations:
                vorhanden = existing_map.get(m.id)
                if vorhanden is not None:
                    delta_bytes += len(m.ciphertext) - len(vorhanden.ciphertext or "")
                else:
                    delta_bytes += len(m.ciphertext)
                    neue_ids.add(m.id)
            if (
                aktuell_bytes + delta_bytes > UNBOUND_BUCKET_MAX_BYTES
                or aktuell_anzahl + len(neue_ids) > UNBOUND_BUCKET_MAX_ENTRIES
            ):
                raise VaultUngebundenVoll(
                    "Speicherkontingent für ungebundenen Tresor-Bucket erschöpft."
                )

        konflikte: list[str] = []
        geschriebene_ids: list[str] = []
        for m in mutations:
            existing = existing_map.get(m.id)
            if (
                m.expected_revision is not None
                and existing is not None
                and existing.revision != m.expected_revision
            ):
                konflikte.append(m.id)
                continue
            current_rev += 1
            if existing:
                existing.ciphertext = m.ciphertext
                existing.revision = current_rev
                existing.is_deleted = m.is_deleted
                existing.updated_at = _now()
            else:
                new_entry = VaultEntry(
                    id=m.id,
                    bucket_id=bucket_id,
                    ciphertext=m.ciphertext,
                    revision=current_rev,
                    is_deleted=m.is_deleted,
                    created_at=_now(),
                    updated_at=_now(),
                )
                db.add(new_entry)
                existing_map[m.id] = new_entry
                geschriebene_ids.append(m.id)

        try:
            db.commit()
            return konflikte
        except IntegrityError:
            db.rollback()
            if versuch == 0:
                continue
            # Auch nach Retry nicht möglich -> als Konflikt an Client zurückgeben statt 500 (N1).
            return sorted(set(konflikte + geschriebene_ids))

    return []


# Hoechstens so viele Eintraege je Antwort. Mit der Tresor-Cloud hat ein Tresor
# leicht zehntausende; alles in einer Antwort waeren dutzende Megabyte. Den Rest
# holt der Client in weiteren Runden (``has_more``). Aeltere Clients kennen das
# Feld nicht und holen ihn beim naechsten Sync: ihr Wasserzeichen ist die
# hoechste gelieferte Revision.
SYNC_SEITE = 2000


def _lies_bucket(db: Session, bucket_id: str, since_revision: int) -> VaultSyncResponse:
    """Liefert alles ab ``since_revision`` — und ein Wasserzeichen, das nie zu weit zeigt.

    ``server_revision`` ist die hoechste **tatsaechlich ausgelieferte** Revision.
    Frueher kam sie aus einer zweiten Abfrage ueber ``max(revision)``: committete
    ein anderes Geraet zwischen den beiden Abfragen, meldete der Server einen
    Stand, zu dem er den passenden Eintrag nie geschickt hatte. Der Client
    schreibt so ein Wasserzeichen fort und fragt kuenftig nur noch ``revision >``
    — der fremde Eintrag war damit fuer dieses Geraet dauerhaft unsichtbar.
    """
    entries_db = db.scalars(
        select(VaultEntry)
        .where(
            VaultEntry.bucket_id == bucket_id,
            VaultEntry.revision > since_revision,
        )
        .order_by(VaultEntry.revision.asc())
        .limit(SYNC_SEITE + 1)
    ).all()
    has_more = len(entries_db) > SYNC_SEITE
    entries_db = entries_db[:SYNC_SEITE]

    entries_out = [
        VaultEntryOut(
            id=e.id,
            ciphertext=e.ciphertext,
            revision=e.revision,
            is_deleted=e.is_deleted,
            updated_at=e.updated_at,
        )
        for e in entries_db
    ]

    hoechste_geliefert = max((e.revision for e in entries_out), default=int(since_revision))
    return VaultSyncResponse(
        server_revision=int(hoechste_geliefert),
        entries=entries_out,
        has_more=has_more,
    )


def sync_vault(db: Session, konto: TresorKonto, request: VaultSyncRequest) -> VaultSyncResponse:
    """Führt einen deterministischen Revisions-Sync für einen blinden Tresor-Bucket durch.

    Sicherheits-Invariante:
    - Der Server kennt keine Benutzernamen, Klartexte oder Passwörter.
    - Bucket-Autorisierung: Jeder Benutzer darf ausschließlich seinen eigenen Bucket syncen.
    - Monotone Revision: Jede serverseitige Mutation erhält eine aufsteigende Revisionsnummer.
    """
    bucket_id = request.bucket_id.lower()
    _pruefe_nicht_beerdigt(db, bucket_id)

    # 1. Bucket-Autorisierung (SEC-02: IDOR-Schutz)
    # Prüfe, ob dieser Bucket bereits einem ANDEREN Benutzer gehört. Erst die
    # eigene Zeile lesen: sie stellt einen Altbestand auf den Index um.
    user_setting = einstellung(db, konto)
    besitzer = _bucket_besitzer(db, bucket_id)
    if besitzer is not None and besitzer != konto.index:
        raise VaultBucketAccessDenied("Zugriff auf fremden Tresor-Bucket verweigert.")

    # Ein blind registrierter Bucket gehoert seinem Besitznachweis, nicht einem
    # Konto: ueber den Cookie-Pfad darf ihn nur beruehren, wer auch als Besitzer
    # eingetragen ist. Ohne diese Pruefung war `/sync` der Bypass um
    # `/blind-sync` herum — mit Cookie, aber ganz ohne `auth_token`.
    blind_bucket = db.get(VaultBlindBucket, bucket_id)
    if besitzer is None and blind_bucket is not None:
        raise VaultBucketAccessDenied("Dieser Tresor-Bucket ist an einen blinden Besitznachweis gebunden.")

    if request.mutations and blind_bucket is not None:
        if not request.auth_token or not secrets.compare_digest(
            blind_bucket.auth_verifier,
            hashlib.sha256(request.auth_token.lower().encode("utf-8")).hexdigest(),
        ):
            raise VaultBucketAccessDenied("Blinder Besitznachweis für Mutationen erforderlich.")

    ist_staging = bool(
        user_setting
        and user_setting.rotation_state == "prepared"
        and user_setting.pending_bucket_id
        and user_setting.pending_bucket_id.lower() == bucket_id
    )
    ist_alt = bool(
        user_setting
        and user_setting.old_bucket_id
        and user_setting.old_bucket_id.lower() == bucket_id
    )
    if ist_alt:
        if request.mutations:
            raise HTTPException(status_code=409, detail="Tresor wurde rotiert. Der vorherige Stand ist eingefroren.")
        _pruefe_format(db, bucket_id, request.client_format, request.min_client_format)
        return _lies_bucket(db, bucket_id, request.since_revision)

    if (
        user_setting
        and user_setting.rotation_state == "prepared"
        and user_setting.bucket_id
        and user_setting.bucket_id.lower() == bucket_id
        and request.mutations
    ):
        raise HTTPException(status_code=409, detail="Rotation laeuft: aktiver Bucket ist eingefroren.")
    if user_setting and user_setting.bucket_id and user_setting.bucket_id != bucket_id and not ist_staging:
        raise VaultBucketAccessDenied("Nicht autorisierter Tresor-Bucket für dieses Benutzerkonto.")

    if ist_staging:
        _pruefe_format(db, bucket_id, request.client_format, request.min_client_format)
        konflikte_staging = _wende_mutationen_an(db, bucket_id, request.mutations)
        antwort_staging = _lies_bucket(db, bucket_id, request.since_revision)
        antwort_staging.conflicts = konflikte_staging
        return antwort_staging

    if besitzer is None:
        # Erstanspruch: nur auf einen Bucket, der nirgends belegt ist (N4).
        if _bucket_fremd_belegt(db, bucket_id, ausgenommen_konto_index=konto.index):
            raise VaultBucketAccessDenied("Zugriff auf fremden Tresor-Bucket verweigert.")
        _beanspruchen(db, bucket_id)
        if user_setting:
            user_setting.bucket_id = bucket_id
            user_setting.updated_at = _now()
        else:
            db.add(
                VaultUserSetting(
                    konto_index=konto.index,
                    bucket_id=bucket_id,
                    created_at=_now(),
                    updated_at=_now(),
                )
            )
        db.commit()

    _pruefe_format(db, bucket_id, request.client_format, request.min_client_format)

    # 2. Monotone Mutation & Revisions-Zuweisung (SEC-03)
    konflikte = _wende_mutationen_an(db, bucket_id, request.mutations)
    antwort = _lies_bucket(db, bucket_id, request.since_revision)
    antwort.conflicts = konflikte
    return antwort


def _setze_bucket_freeze_state(db: Session, bucket_id: str | None, state: str | None) -> None:
    if not bucket_id:
        return
    blind = db.get(VaultBlindBucket, bucket_id.lower())
    if blind is not None:
        blind.freeze_state = state


def ist_bucket_eingefroren(db: Session, bucket_id: str) -> bool:
    """Prueft, ob ein Bucket durch aktive/abgeschlossene Rotation schreibgeschuetzt ist."""
    b = bucket_id.lower()
    blind = db.get(VaultBlindBucket, b)
    if blind is not None and blind.freeze_state == "frozen":
        return True
    if (
        db.scalar(
            select(VaultUserSetting.konto_index).where(
                ((VaultUserSetting.rotation_state == "prepared") & (VaultUserSetting.bucket_id == b))
                | (VaultUserSetting.old_bucket_id == b)
            )
        )
        is not None
    ):
        return True
    return (
        db.scalar(
            select(Team.id).where(
                ((Team.vault_rotation_state == "prepared") & (Team.vault_bucket_id == b))
                | (Team.vault_old_bucket_id == b)
            )
        )
        is not None
    )


def sync_vault_blind(db: Session, request: VaultBlindSyncRequest) -> VaultSyncResponse:
    """Führt einen blinden, Cookie- und User-unabhängigen Revisions-Sync durch.

    Sicherheits- und Privacy-Invarianten:
    - Der Endpunkt erfordert und kennt kein Benutzerkonto, keine Session-Cookies und keine CSRF-Tokens.
    - Die Autorisierung erfolgt ausschließlich über den blinden Besitznachweis (auth_token).
    - Der Server speichert nur sha256(auth_token) als auth_verifier in konstanter Zeit geprüft.
    - Nur bereits registrierte Buckets werden akzeptiert (H2: keine anonyme TOFU-Erstregistrierung;
      Ersteinrichtung läuft authentifiziert über `register_blind_bucket`).
    """
    bucket_id = request.bucket_id.lower()
    auth_token = request.auth_token.lower()
    computed_verifier = hashlib.sha256(auth_token.encode("utf-8")).hexdigest()
    _pruefe_nicht_beerdigt(db, bucket_id)

    # 1. Blind Bucket lookup (uniformes 401 bei fehlendem Bucket oder falschem Token -> kein Oracle)
    blind_bucket = db.get(VaultBlindBucket, bucket_id)
    if not blind_bucket or not secrets.compare_digest(blind_bucket.auth_verifier, computed_verifier):
        raise VaultBucketUnauthorized("Ungültiges Authentifizierungs-Token für diesen Tresor-Bucket.")

    if request.mutations and (blind_bucket.freeze_state == "frozen" or ist_bucket_eingefroren(db, bucket_id)):
        raise HTTPException(status_code=409, detail="Rotation läuft: dieser Tresor-Bucket ist eingefroren.")

    _pruefe_format(db, bucket_id, request.client_format, request.min_client_format)

    # 2. Monotone Mutation & Revisions-Zuweisung (SEC-03)
    konflikte = _wende_mutationen_an(db, bucket_id, request.mutations)
    antwort = _lies_bucket(db, bucket_id, request.since_revision)
    antwort.conflicts = konflikte
    return antwort


def pruefe_blind_bucket(db: Session, bucket_id: str, auth_token: str) -> None:
    """Bestaetigt einen blinden Besitznachweis, ohne irgendetwas anzulegen.

    Das neue Geraet eines blinden Tresors hat keinen Canary und vom Server keine
    `bucket_id` — die Kontokopplung ist bei blinden Tresoren leer. Ohne diese
    Probe blieb dem Entsperren nur „falsches Master-Passwort", auch beim
    richtigen. `/blind-sync` taugt dafuer nicht: ein falsches Passwort ergibt
    einen jungfraeulichen Bucket, und den wuerde es anlegen.

    Ein Bucket ohne Eintrag zaehlt nicht: jeder echte Tresor traegt mindestens
    seinen Canary. Leere blinde Buckets sind Geister aus der Zeit vor dem
    11.09.2026, als ein falsches Passwort einen leeren Tresor oeffnete und
    registrierte. Sie zu bestaetigen hiesse, eine alte Tippvariante als das
    richtige Passwort auszugeben — und den Besitzer in einen leeren Tresor zu
    schicken, waehrend seine Eintraege nebenan liegen.

    Unbekannter Bucket, leerer Bucket und falscher Nachweis antworten gleich.
    """
    bucket_id = bucket_id.strip().lower()
    blind_bucket = db.get(VaultBlindBucket, bucket_id)
    verifier = hashlib.sha256(auth_token.lower().encode("utf-8")).hexdigest()
    gespeichert = blind_bucket.auth_verifier if blind_bucket is not None else "0" * 64
    passt = secrets.compare_digest(gespeichert, verifier) and blind_bucket is not None
    if not passt or not _bucket_hat_eintraege(db, bucket_id):
        raise VaultBucketUnauthorized("Ungültiges Authentifizierungs-Token für diesen Tresor-Bucket.")


def register_blind_bucket(db: Session, konto: TresorKonto, bucket_id: str, auth_token: str) -> None:
    """Hinterlegt den blinden Besitznachweis fuer den **eigenen** Bucket.

    Der authentifizierte Weg vom Cookie-Pfad auf den blinden Pfad. Er ersetzt die
    alte „sanfte Migration", die dasselbe unauthentifiziert tat und damit jeden
    bestehenden Tresor zur Uebernahme freigab.

    Drei Regeln:
    - Nur der eingetragene Besitzer darf registrieren; ein fremder Bucket ist 403.
    - Ein jungfraeulicher, herrenloser Bucket darf dabei zugleich beansprucht werden
      (der Normalfall bei der Ersteinrichtung auf einem zweiten Geraet).
    - Ein bereits hinterlegter Verifier wird **nie** ueberschrieben. Sonst waere ein
      uebernommenes Panel-Konto ein Generalschluessel fuer den Tresor — und genau
      davor soll der blinde Pfad schuetzen.
    """
    bucket_id = bucket_id.strip().lower()
    _pruefe_nicht_beerdigt(db, bucket_id)
    setting = einstellung(db, konto)
    besitzer = _bucket_besitzer(db, bucket_id)
    if besitzer is not None and besitzer != konto.index:
        raise VaultBucketAccessDenied("Zugriff auf fremden Tresor-Bucket verweigert.")

    vorhanden = db.get(VaultBlindBucket, bucket_id)
    if vorhanden is not None:
        if secrets.compare_digest(
            vorhanden.auth_verifier, hashlib.sha256(auth_token.lower().encode("utf-8")).hexdigest()
        ):
            return  # Idempotent: derselbe Nachweis, nichts zu tun.
        raise VaultBucketAlreadyBound("Für diesen Tresor-Bucket ist bereits ein Besitznachweis hinterlegt.")

    _beanspruchen(db, bucket_id)
    if besitzer is None:
        if _bucket_fremd_belegt(
            db,
            bucket_id,
            ausgenommen_konto_index=konto.index,
            erlaube_blind_row=True,
        ):
            raise VaultBucketAccessDenied("Zugriff auf fremden Tresor-Bucket verweigert.")
        if setting and setting.bucket_id and setting.bucket_id != bucket_id:
            raise VaultBucketAccessDenied("Nicht autorisierter Tresor-Bucket für dieses Benutzerkonto.")
        if setting:
            setting.bucket_id = bucket_id
            setting.updated_at = _now()
        else:
            db.add(
                VaultUserSetting(
                    konto_index=konto.index,
                    bucket_id=bucket_id,
                    created_at=_now(),
                    updated_at=_now(),
                )
            )

    db.add(
        VaultBlindBucket(
            bucket_id=bucket_id,
            auth_verifier=hashlib.sha256(auth_token.lower().encode("utf-8")).hexdigest(),
            created_at=_now(),
            updated_at=_now(),
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise VaultBucketAlreadyBound("Für diesen Tresor-Bucket ist bereits ein Besitznachweis hinterlegt.")


def get_vault_salt(db: Session, konto: TresorKonto) -> VaultSaltResponse:
    """Liest den hinterlegten KDF-Salt und Bucket-Status des Benutzers."""
    try:
        bereinige_faellige_rotationen(db)
    except Exception:
        db.rollback()
    setting = einstellung(db, konto)
    hint_obj = _eigene_zeile(db, VaultHint, konto)
    canary_entry = (
        db.query(VaultEntry)
        .filter(
            VaultEntry.bucket_id == setting.bucket_id,
            VaultEntry.id == "vault-canary",
            VaultEntry.is_deleted.is_(False),
        )
        .first()
    ) if setting and setting.bucket_id else None
    db.commit()
    has_hint = bool(hint_obj and hint_obj.hint)
    if not setting:
        return VaultSaltResponse(kdf_salt=None, kdf_version=1, bucket_id=None, has_vault=False, has_hint=has_hint)
    return VaultSaltResponse(
        kdf_salt=setting.kdf_salt,
        kdf_version=setting.kdf_version or 1,
        bucket_id=setting.bucket_id,
        has_vault=bool(setting.bucket_id or setting.kdf_salt),
        has_hint=has_hint,
        rotation_state=setting.rotation_state,
        pending_bucket_id=setting.pending_bucket_id,
        pending_salt=setting.pending_salt,
        pending_kdf_version=setting.pending_kdf_version,
        vault_canary=canary_entry.ciphertext if canary_entry else None,
        vault_keys_rotated_at=setting.updated_at.isoformat() if setting and setting.updated_at else None,
    )



def set_vault_salt(
    db: Session,
    konto: TresorKonto,
    kdf_salt: str,
    bucket_id: str,
    auth_token: str | None = None,
    kdf_version: int = 1,
) -> VaultSaltResponse:
    """Hinterlegt den initialen KDF-Salt und Bucket-ID für Multi-Device Synchronisation.

    Ein Bucket ohne Kontobesitzer, der schon blind registriert ist oder schon
    Eintraege traegt, geht nur an den, der den blinden Besitznachweis
    mitbringt. Bis 26.09.2026 genuegte die Kennung: wer sie kannte, wurde hier
    Besitzer und las danach ueber `/sync` jeden Eintrag. Solche Buckets
    entstehen, wenn der erste Abgleich ohne `/salt` lief oder das Konto des
    Besitzers geloescht wurde.

    Ein gesetztes Salz bleibt. Dasselbe noch einmal ist in Ordnung (das
    Nachmelden des Buckets schickt es), ein anderes ist ``VaultSalzGesetzt``;
    ein neues gibt es nur ueber das Zuruecksetzen. Bis 02.10.2026 ueberschrieb
    hier schon das blosse Zugangstoken das Salz, und jedes andere Geraet
    leitete danach aus dem richtigen Master-Passwort einen falschen Schluessel ab.
    """
    clean_bucket = bucket_id.strip().lower()
    clean_salt = kdf_salt.strip()
    _pruefe_nicht_beerdigt(db, clean_bucket)

    # Ein Salz je Konto, einer nach dem anderen: zwei Geraete lasen sonst
    # beide „noch keins" und bekamen beide 200 (bis 02.10.2026). Die Zeile
    # wird erst unter der Sperre gelesen.
    _sperre_konto(db, konto)
    setting = einstellung(db, konto)
    eigener = setting is not None and setting.bucket_id == clean_bucket
    nachweis = False
    if not eigener:
        blind = db.get(VaultBlindBucket, clean_bucket)
        nachweis = bool(auth_token) and blind is not None and secrets.compare_digest(
            blind.auth_verifier,
            hashlib.sha256(auth_token.lower().encode("utf-8")).hexdigest(),
        )
        if blind is not None and not nachweis:
            raise VaultBucketAccessDenied("Der angegebene Tresor-Bucket ist bereits vergeben.")
        if _bucket_fremd_belegt(
            db,
            clean_bucket,
            ausgenommen_konto_index=konto.index,
            erlaube_blind_row=nachweis,
            erlaube_vorhandene_eintraege=nachweis,
        ):
            # Derselbe Wortlaut wie oben: die Antwort verraet nicht, ob es den
            # Bucket gibt.
            raise VaultBucketAccessDenied("Der angegebene Tresor-Bucket ist bereits vergeben.")
    _beanspruchen(db, clean_bucket)
    if not setting:
        setting = VaultUserSetting(
            konto_index=konto.index,
            bucket_id=clean_bucket,
            kdf_salt=clean_salt,
            kdf_version=kdf_version,
            created_at=_now(),
            updated_at=_now(),
        )
        db.add(setting)
    else:
        hatte_salz = bool(setting.kdf_salt)
        if setting.bucket_id and setting.bucket_id != clean_bucket:
            raise VaultBucketAccessDenied("Der Tresor-Bucket kann nicht nachträglich geändert werden.")
        if setting.kdf_salt and setting.kdf_salt != clean_salt:
            raise VaultSalzGesetzt("Für diesen Tresor ist schon ein anderes Salz hinterlegt.")
        if hatte_salz and kdf_version != (setting.kdf_version or 1):
            raise VaultSalzGesetzt("Für diesen Tresor ist bereits eine andere KDF-Version hinterlegt.")
        setting.bucket_id = clean_bucket
        setting.kdf_salt = clean_salt
        if not hatte_salz:
            setting.kdf_version = kdf_version
        setting.updated_at = _now()

    db.commit()
    return VaultSaltResponse(
        kdf_salt=setting.kdf_salt,
        kdf_version=setting.kdf_version or 1,
        bucket_id=setting.bucket_id,
        has_vault=True,
        vault_keys_rotated_at=setting.updated_at.isoformat() if setting and setting.updated_at else None,
    )


def _bucket_entfernen(db: Session, bucket_id: str) -> None:
    """Loescht Eintraege, Posteingang, Sicherungszugaenge, Besitznachweis, Formatsperre und Dateien des Buckets und beerdigt ihn."""
    _sperre_bucket(db, bucket_id)
    vault_blob_service.alle_zur_loeschung(db, bucket_id)
    vault_blob_service.eingang_entfernen(db, bucket_id)
    db.query(VaultSicherungszugang).filter(VaultSicherungszugang.bucket_id == bucket_id).delete(synchronize_session=False)
    db.query(VaultEntry).filter(VaultEntry.bucket_id == bucket_id).delete(synchronize_session=False)
    db.query(VaultBlindBucket).filter(VaultBlindBucket.bucket_id == bucket_id).delete(synchronize_session=False)
    db.query(VaultBucketFormat).filter(VaultBucketFormat.bucket_id == bucket_id).delete(synchronize_session=False)
    db.execute(pg_insert(VaultBucketTombstone).values(bucket_id=bucket_id, created_at=_now()).on_conflict_do_nothing())


def tresor_zuruecksetzen(db: Session, konto: TresorKonto) -> None:
    """Loescht den Tresor des Kontos ganz: Salz, Kontokopplung, Hinweis und den Bucket samt Inhalt. Committet nicht.

    Der Ausweg bei vergessenem Master-Passwort. Danach meldet `/salt` „kein
    Tresor", und die App bietet das Einrichten an.

    Auch der Weg beim Loeschen des Kontos. Bis 01.10.2026 blieben Eintraege
    und Besitznachweis liegen; seither ist der Bucket beerdigt
    (``VaultBucketTombstone``), und ein anderes Geraet behaelt nur seine lokale
    Kopie. Der Dialog nennt vorher, was mitgeht.

    Ein blinder Bucket ohne Kontokopplung bleibt, wo er ist: der Server kann ihn
    keinem Konto zuordnen.
    """
    setting = einstellung(db, konto)
    hinweis = _eigene_zeile(db, VaultHint, konto)
    if setting is not None:
        if setting.bucket_id:
            _bucket_entfernen(db, setting.bucket_id)
        if setting.pending_bucket_id:
            _staging_loeschen(db, setting.pending_bucket_id)
        if setting.old_bucket_id:
            _bucket_entfernen(db, setting.old_bucket_id)
        db.delete(setting)
    if hinweis is not None:
        db.delete(hinweis)
    db.flush()


def team_tresor_zuruecksetzen(db: Session, team: Team) -> None:
    """Loescht den Tresor des Teams ganz: Schluesselhuellen, Bucket samt Inhalt und Rotationsstand. Committet nicht."""
    if team.vault_bucket_id:
        _bucket_entfernen(db, team.vault_bucket_id)
    if team.vault_pending_bucket_id:
        _staging_loeschen(db, team.vault_pending_bucket_id)
    db.query(TeamVaultKey).filter(TeamVaultKey.team_id == team.id).delete(
        synchronize_session=False
    )
    team.vault_bucket_id = None
    team.vault_key_version = 1
    team.vault_needs_rotation = False
    team.vault_pending_bucket_id = None
    team.vault_rotation_state = None
    team.vault_old_bucket_id = None
    team.vault_rotation_cleanup_after = None
    db.flush()


HINT_RATE_LIMIT_SECONDS = 600  # 10 Minuten Cooldown


def set_vault_hint(db: Session, konto: TresorKonto, hint_text: str) -> None:
    """Hinterlegt oder aktualisiert den Passwort-Hinweis (verschlüsselt at rest mit Server-Key und AAD)."""
    encrypted_hint = AuthService.encrypt_secret(
        hint_text.strip(), aad=f"msm:vault:hint:{konto.user_id}"
    )
    hint_obj = _eigene_zeile(db, VaultHint, konto)
    if not hint_obj:
        hint_obj = VaultHint(konto_index=konto.index, hint=encrypted_hint)
        db.add(hint_obj)
    else:
        hint_obj.hint = encrypted_hint
        hint_obj.updated_at = _now()
    db.commit()


def _to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def get_vault_hint_status(db: Session, konto: TresorKonto) -> VaultHintStatusResponse:
    """Prüft, ob ein Hinweis hinterlegt ist und ob die 10-Minuten-Sperrfrist aktiv ist."""
    hint_obj = _eigene_zeile(db, VaultHint, konto)
    db.commit()
    if not hint_obj or not hint_obj.hint:
        return VaultHintStatusResponse(
            has_hint=False,
            last_requested_at=None,
            can_request=False,
            cooldown_seconds_remaining=0,
        )

    cooldown = 0
    can_request = True
    last_req = _to_utc(hint_obj.last_requested_at)
    if last_req:
        diff = (_now() - last_req).total_seconds()
        if diff < HINT_RATE_LIMIT_SECONDS:
            can_request = False
            cooldown = int(HINT_RATE_LIMIT_SECONDS - diff)

    return VaultHintStatusResponse(
        has_hint=True,
        last_requested_at=hint_obj.last_requested_at,
        can_request=can_request,
        cooldown_seconds_remaining=cooldown,
    )


@dataclass(frozen=True)
class _HinweisVersand:
    hint_id: int
    hinweis: str
    name: str
    adresse: str | None


def _hinweis_vormerken(db: Session, user: User, konto: TresorKonto) -> _HinweisVersand | str:
    """Setzt die Sperrfrist und liefert, was die Mail braucht; sonst die Meldung.

    Synchron, im Threadpool: auch Name und Adresse kommen hierher, die Adresse
    entschluesselt der Sidecar.
    """
    hint_obj = _eigene_zeile(db, VaultHint, konto)
    db.commit()
    if not hint_obj or not hint_obj.hint:
        return "Für dein Konto ist kein Passwort-Hinweis hinterlegt."

    now = _now()

    # Die Sperrfrist wird **vor** dem Versand gesetzt, und zwar als bedingtes
    # UPDATE: nur wer die Zeile tatsaechlich aendert, darf senden.
    #
    # Vorher lag zwischen Pruefung und Fortschreibung der komplette
    # SMTP-Dialog — hunderte Millisekunden, in denen jeder weitere Request
    # dieselbe alte `last_requested_at` las und ebenfalls durchging. Ein Dutzend
    # paralleler Aufrufe ergab ein Dutzend E-Mails: ein Mailbombing-Werkzeug im
    # eigenen Panel, das nebenbei die Zustellbarkeit der Absenderdomain
    # verbrennt. Die 10-Minuten-Zusage aus den Patchnotes war damit reine Zierde.
    grenze = now - timedelta(seconds=HINT_RATE_LIMIT_SECONDS)
    getroffen = (
        db.query(VaultHint)
        .filter(
            VaultHint.id == hint_obj.id,
            (VaultHint.last_requested_at.is_(None)) | (VaultHint.last_requested_at <= grenze),
        )
        .update({"last_requested_at": now}, synchronize_session=False)
    )
    db.commit()

    if not getroffen:
        db.refresh(hint_obj)
        last_req = _to_utc(hint_obj.last_requested_at)
        diff = (now - last_req).total_seconds() if last_req else 0
        wait_minutes = max(1, int((HINT_RATE_LIMIT_SECONDS - diff + 59) // 60))
        return f"Der Hinweis kann nur alle 10 Minuten angefordert werden. Bitte warte noch {wait_minutes} Minute(n)."

    # Entschlüsseln mit AAD. Scheitert das, wird **nicht** der Rohwert verschickt:
    # der waere der Ciphertext aus der Datenbank, und den per E-Mail aus dem
    # Vertrauensbereich zu tragen ist schlimmer als gar keine Antwort.
    try:
        raw_hint = AuthService.decrypt_secret(
            hint_obj.hint, aad=f"msm:vault:hint:{user.id}"
        )
    except Exception:
        return "Der hinterlegte Hinweis konnte nicht gelesen werden. Bitte hinterlege ihn erneut."
    return _HinweisVersand(hint_id=hint_obj.id, hinweis=raw_hint, name=user.username, adresse=user.email)


def _sperrfrist_freigeben(db: Session, hint_id: int) -> None:
    db.query(VaultHint).filter(VaultHint.id == hint_id).update(
        {"last_requested_at": None}, synchronize_session=False
    )
    db.commit()


RESET_CODE_PURPOSE = "vault_reset_code"
RESET_CODE_TTL_SECONDS = 600
RESET_CODE_COOLDOWN_SECONDS = 60
RESET_CODE_MAX_ATTEMPTS = 5


def _reset_code_hmac(user_id: int, salt_hex: str, code: str) -> str:
    from config import settings

    msg = f"{user_id}:{salt_hex}:{code}".encode("utf-8")
    return hmac.new(settings.secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _reset_code_vorbereiten(db: Session, user: User) -> tuple[str, str, str, int] | str:
    """Erzeugt unter User-Sperre einen 6-stelligen Reset-Code (nur HMAC gespeichert)."""
    from models import LoginChallenge
    from models.login_challenge import hash_challenge_token

    if not user.email:
        return "Für dein Konto ist keine E-Mail-Adresse hinterlegt."

    schluessel = int.from_bytes(
        hashlib.sha256(f"vault-reset-code:{user.id}".encode()).digest()[:8], "big", signed=True
    )
    db.execute(text("SELECT pg_advisory_xact_lock(:schluessel)"), {"schluessel": schluessel})

    now = _now()
    grenze = now - timedelta(seconds=RESET_CODE_COOLDOWN_SECONDS)
    juengste = (
        db.query(LoginChallenge)
        .filter(
            LoginChallenge.user_id == user.id,
            LoginChallenge.purpose == RESET_CODE_PURPOSE,
            LoginChallenge.consumed_at.is_(None),
            LoginChallenge.created_at > grenze,
        )
        .order_by(LoginChallenge.created_at.desc())
        .first()
    )
    if juengste is not None:
        rest = max(1, int(RESET_CODE_COOLDOWN_SECONDS - (now - _to_utc(juengste.created_at)).total_seconds()))
        return f"Bitte warte noch {rest} Sekunden, bevor du einen neuen Code anforderst."

    # Vorherige offene Reset-Codes des Kontos entwertet, damit nur der neueste gilt.
    db.query(LoginChallenge).filter(
        LoginChallenge.user_id == user.id,
        LoginChallenge.purpose == RESET_CODE_PURPOSE,
        LoginChallenge.consumed_at.is_(None),
    ).update({LoginChallenge.consumed_at: now}, synchronize_session=False)

    code = f"{secrets.randbelow(1_000_000):06d}"
    salt_hex = secrets.token_hex(16)
    code_hmac = _reset_code_hmac(user.id, salt_hex, code)
    plain_token = secrets.token_urlsafe(32)

    row = LoginChallenge(
        token_hash=hash_challenge_token(plain_token),
        purpose=RESET_CODE_PURPOSE,
        user_id=user.id,
        payload_json=json.dumps({"salt": salt_hex, "hmac": code_hmac, "versuche": 0}),
        expires_at=now + timedelta(seconds=RESET_CODE_TTL_SECONDS),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return code, user.username, user.email, row.id


def _reset_code_verwerfen(db: Session, challenge_id: int) -> None:
    from models import LoginChallenge

    db.query(LoginChallenge).filter(LoginChallenge.id == challenge_id).update(
        {LoginChallenge.consumed_at: _now()}, synchronize_session=False
    )
    db.commit()


async def request_vault_reset_code(db: Session, user: User) -> tuple[bool, str]:
    """Sendet einen 6-stelligen Bestätigungscode für passwortlose Tresor-Resets (N2)."""
    vorbereitet = await asyncio.to_thread(_reset_code_vorbereiten, db, user)
    if isinstance(vorbereitet, str):
        return False, vorbereitet
    code, username, adresse, challenge_id = vorbereitet

    from services import branding_service
    from services.email_service import EmailService

    brand = branding_service.get_effective_brand_name(db=db)
    subject = "Tresor zurücksetzen: Dein Bestätigungscode"
    body = f"""Hallo {username},

du hast einen Bestätigungscode zum Zurücksetzen deines Tresors in {brand} angefordert.

Dein Bestätigungscode lautet: {code}

Der Code ist 10 Minuten gültig. Falls du diese Anforderung nicht ausgelöst hast, ignoriere diese E-Mail und prüfe deine Kontosicherheit.

{brand}
"""
    html_content = EmailService._notification_email_html(
        username,
        "Bestätigungscode für Tresor-Reset",
        "Verwende diesen 6-stelligen Code (10 Minuten gültig), um das Zurücksetzen zu bestätigen:",
        f"<strong>{html.escape(code)}</strong>",
        kategorie="Tresor",
    )

    success = await EmailService.send_email(adresse, subject, body, html_content)
    if not success:
        await asyncio.to_thread(_reset_code_verwerfen, db, challenge_id)
        return False, "Die E-Mail konnte nicht gesendet werden. Bitte prüfe die SMTP-Konfiguration."
    return True, "Bestätigungscode wurde an deine E-Mail-Adresse gesendet."


def verify_and_consume_vault_reset_code(db: Session, user: User, email_code: str | None) -> None:
    """Prüft und verbraucht den 6-stelligen E-Mail-Code für passwortlose Tresor-Resets (N2)."""
    from models import LoginChallenge
    from services import login_challenge_service

    if not email_code:
        raise HTTPException(status_code=403, detail="Bitte bestätige den per E-Mail gesendeten Code.")

    now = _now()
    row = (
        db.query(LoginChallenge)
        .filter(
            LoginChallenge.user_id == user.id,
            LoginChallenge.purpose == RESET_CODE_PURPOSE,
            LoginChallenge.consumed_at.is_(None),
            LoginChallenge.expires_at > now,
        )
        .order_by(LoginChallenge.created_at.desc())
        .first()
    )
    if row is None:
        raise HTTPException(
            status_code=403,
            detail="Kein gültiger E-Mail-Code vorhanden. Bitte fordere einen neuen Code an.",
        )

    versuch = login_challenge_service.versuch_belegen(db, row, RESET_CODE_MAX_ATTEMPTS)
    if versuch is None:
        login_challenge_service.consume(db, row)
        raise HTTPException(
            status_code=403,
            detail="Zu viele Fehlversuche. Bitte fordere einen neuen E-Mail-Code an.",
        )

    try:
        daten = json.loads(row.payload_json or "{}")
    except ValueError:
        daten = {}
    salt_hex = str(daten.get("salt") or "")
    erwartet_hmac = str(daten.get("hmac") or "")
    aktuell_hmac = _reset_code_hmac(user.id, salt_hex, email_code.strip())
    if not salt_hex or not erwartet_hmac or not secrets.compare_digest(erwartet_hmac, aktuell_hmac):
        raise HTTPException(status_code=403, detail="Ungültiger E-Mail-Code.")

    login_challenge_service.consume(db, row)


async def request_vault_hint_email(db: Session, user: User, konto: TresorKonto) -> tuple[bool, str]:
    """Sendet den hinterlegten Hinweis an die registrierte E-Mail-Adresse des Benutzers.

    Verbindliche Invariante: Nur 1 Anfrage alle 10 Minuten erlaubt.

    Datenbank und Entschluesseln laufen im Threadpool, nacheinander mit
    derselben Sitzung; die Schleife wartet nur auf den Versand. Bis 02.10.2026
    lief alles in der Ereignisschleife und hielt dabei jede andere Anfrage an.
    """
    versand = await asyncio.to_thread(_hinweis_vormerken, db, user, konto)
    if isinstance(versand, str):
        return False, versand
    raw_hint = versand.hinweis

    from services import branding_service
    from services.email_service import EmailService

    brand = branding_service.get_effective_brand_name(db=db)
    subject = "Tresor: Dein Passwort-Hinweis"
    body = f"""Hallo {versand.name},

du hast den Passwort-Hinweis für deinen Tresor in {brand} angefordert.

Dein hinterlegter Hinweis lautet:
{raw_hint}

Falls du diese Anforderung nicht ausgelöst hast, überprüfe bitte die Sicherheit deines Kontos.

{brand}
"""
    # `raw_hint` ist Freitext des Benutzers und landet in einem HTML-Dokument:
    # ohne Maskierung traegt jedes `<a href=…>` darin ungeprueft in eine Mail,
    # die aus der eigenen, per SPF/DKIM beglaubigten Domain kommt.
    html_content = EmailService._notification_email_html(
        versand.name,
        "Passwort-Hinweis",
        "Hier ist deine persönliche Gedankenstütze für das Master-Passwort deines Tresors:",
        f"<strong>{html.escape(raw_hint)}</strong>",
        kategorie="Tresor",
    )

    success = await EmailService.send_email(versand.adresse, subject, body, html_content)
    if not success:
        # Fehlschlag gibt die Frist wieder frei — sonst kostet ein kaputter
        # SMTP-Server den Benutzer zehn Minuten.
        await asyncio.to_thread(_sperrfrist_freigeben, db, versand.hint_id)
        return False, "E-Mail konnte nicht versendet werden. Bitte prüfe die E-Mail-Konfiguration."

    return True, "Dein Passwort-Hinweis wurde erfolgreich an deine E-Mail-Adresse gesendet."


def setup_team_vault(
    db: Session,
    team: Team,
    user: User,
    bucket_id: str,
) -> None:
    """Richtet den E2EE-Tresor eines Teams ein.

    Der Client erzeugt einen zufaelligen Team-Schluessel (DEK); die
    Bucket-Kennung leitet er daraus ab. Schluesselhuellen pro Mitglied legt
    er danach ueber `keyslots_hinterlegen_team` ab — erst mit der eigenen
    Huelle kann ein Mitglied entsperren.
    """
    if team.vault_bucket_id is not None:
        raise HTTPException(status_code=409, detail="Team-Tresor ist bereits eingerichtet.")
    _pruefe_bucket_nicht_vergeben(db, bucket_id, ausgenommen_team_id=team.id)
    team.vault_bucket_id = bucket_id.lower()
    team.vault_key_version = 1
    team.vault_needs_rotation = False
    db.commit()


HYBRID_UMSCHLAG_PRAEFIX = "sv-e2ee-hybrid-v1:"


def _pruefe_huelle(wrapped_dek: str) -> None:
    """Der Server kann die Huelle nicht oeffnen — aber ihren Umschlag pruefen.

    Ohne diese Schranke legte ein Client (oder ein gestohlenes Token)
    beliebigen Text als "Schluessel" ab, und das Mitglied stuende vor einem
    unbrauchbaren Tresor, ohne dass jemand saehe, warum.
    """
    if not wrapped_dek.startswith(HYBRID_UMSCHLAG_PRAEFIX):
        raise HTTPException(
            status_code=422, detail="Schluesselhuelle ist kein gueltiger Hybridumschlag."
        )


def keyslots_hinterlegen_team(
    db: Session, team: Team, key_version: int, slots: Sequence[tuple[int, str]]
) -> int:
    """Legt Schluesselhuellen pro Mitglied ab (Upsert je Stand). Committet.

    Erlaubt ist der aktive Stand und — waehrend einer vorbereiteten
    Rotation — genau der naechste. Aeltere Staende sind tot, juengere gibt
    es nicht. Nur Mitglieder bekommen Huellen; Fremde waeren totes Gewicht.
    """
    if not team.vault_bucket_id:
        raise HTTPException(status_code=400, detail="Team-Tresor ist noch nicht eingerichtet.")
    aktuell = team.vault_key_version or 1
    staging = (
        team.vault_rotation_state == "prepared"
        and team.vault_pending_bucket_id is not None
    )
    erlaubt = {aktuell, aktuell + 1} if staging else {aktuell}
    if key_version not in erlaubt:
        raise HTTPException(status_code=409, detail="Schluesselstand passt nicht zum Tresor.")
    mitglieder = {
        zeile[0]
        for zeile in db.query(TeamMember.user_id)
        .filter(TeamMember.team_id == team.id)
        .all()
    }
    mitglieder.add(team.owner_user_id)
    angelegt = 0
    for user_id, huelle in slots:
        if user_id not in mitglieder:
            raise HTTPException(
                status_code=400,
                detail=f"Benutzer {user_id} ist kein Mitglied dieses Teams.",
            )
        _pruefe_huelle(huelle)
        zeile = (
            db.query(TeamVaultKey)
            .filter(
                TeamVaultKey.team_id == team.id,
                TeamVaultKey.user_id == user_id,
                TeamVaultKey.key_version == key_version,
            )
            .first()
        )
        if zeile is None:
            db.add(
                TeamVaultKey(
                    team_id=team.id,
                    user_id=user_id,
                    key_version=key_version,
                    wrapped_dek=huelle,
                )
            )
        else:
            zeile.wrapped_dek = huelle
        angelegt += 1
    db.commit()
    return angelegt


def eigener_keyslot_team(db: Session, team: Team, user: User) -> TeamVaultKey:
    """Die eigene Schluesselhuelle zum aktiven Stand — oder 404.

    404 heisst: Tresor nicht eingerichtet oder noch nicht freigeschaltet
    (keine Huelle). Beides loest der Client gleich auf: einrichten lassen
    oder auf die Freischaltung warten.
    """
    if not team.vault_bucket_id:
        raise HTTPException(status_code=404, detail="Team-Tresor ist noch nicht eingerichtet.")
    zeile = (
        db.query(TeamVaultKey)
        .filter(
            TeamVaultKey.team_id == team.id,
            TeamVaultKey.user_id == user.id,
            TeamVaultKey.key_version == (team.vault_key_version or 1),
        )
        .first()
    )
    if zeile is None:
        raise HTTPException(
            status_code=404, detail="Noch keine Schluesselhuelle fuer dieses Mitglied."
        )
    return zeile


def keyslots_entfernen_team(db: Session, team: Team, member_user_id: int) -> None:
    """Loescht alle Huellen eines Mitglieds (alle Staende). Committet nicht."""
    db.query(TeamVaultKey).filter(
        TeamVaultKey.team_id == team.id,
        TeamVaultKey.user_id == member_user_id,
    ).delete(synchronize_session=False)


ROTATION_HALTEFRIST = timedelta(days=7)


def _staging_loeschen(db: Session, bucket_id: str) -> None:
    """Raeumt einen Staging-Bucket restlos, wie `_bucket_entfernen` den aktiven.

    Bislang blieben Dateien, Posteingang, Sicherungszugaenge, Besitznachweis
    und Formatsperre liegen: ein abgebrochener Upload fuellte die Platte
    endgueltig, weil kein Aufraeumen je wieder kam. Committet nicht; das tut
    der Aufrufer (Abbruch, Rollback, erneutes Vorbereiten).

    Auch ein Grabstein auf der Kennung geht mit: Prepare weist beerdigte
    Kennungen ab, hier kann also nur eine verirrte Zeile stehen — und mit ihr
    wuerde ein erneutes Vorbereiten derselben Kennung scheitern. Aktive
    beerdigte Buckets laufen nie hier durch (das Zuruecksetzen ruft diese
    Funktion nicht auf).
    """
    b = bucket_id.lower()
    vault_blob_service.alle_zur_loeschung(db, b)
    vault_blob_service.eingang_entfernen(db, b)
    db.query(VaultSicherungszugang).filter(VaultSicherungszugang.bucket_id == b).delete(synchronize_session=False)
    db.query(VaultEntry).filter(VaultEntry.bucket_id == b).delete(synchronize_session=False)
    db.query(VaultBlindBucket).filter(VaultBlindBucket.bucket_id == b).delete(synchronize_session=False)
    db.query(VaultBucketFormat).filter(VaultBucketFormat.bucket_id == b).delete(synchronize_session=False)
    db.query(VaultBucketTombstone).filter(VaultBucketTombstone.bucket_id == b).delete(synchronize_session=False)


def _blobs_umhaengen(db: Session, alt: str, neu: str) -> None:
    """Blob-Zeilen auf den neuen Bucket haengen (Dateien ziehen nicht um)."""
    from models.vault_blob import VaultBlob
    from models.vault_eingang import VaultEingang

    db.query(VaultBlob).filter(VaultBlob.bucket_id == alt.lower()).update(
        {"bucket_id": neu.lower()}, synchronize_session=False
    )
    db.query(VaultEingang).filter(VaultEingang.bucket_id == alt.lower()).update(
        {"bucket_id": neu.lower()}, synchronize_session=False
    )


def rotation_vorbereiten_team(
    db: Session, team: Team, bucket_id: str, *, commit: bool = True
) -> None:
    gesperrt = db.query(Team).filter(Team.id == team.id).with_for_update().first()
    if gesperrt is not None:
        team = gesperrt
    if not team.vault_bucket_id:
        raise HTTPException(status_code=400, detail="Team-Tresor ist noch nicht eingerichtet.")
    neu = bucket_id.lower()
    if neu == team.vault_bucket_id.lower():
        raise HTTPException(status_code=400, detail="Neuer Bucket entspricht dem aktiven Bucket.")
    _pruefe_bucket_nicht_vergeben(
        db, neu, ausgenommen_team_id=team.id, erlaubter_staging_bucket=team.vault_pending_bucket_id
    )
    if team.vault_pending_bucket_id and team.vault_pending_bucket_id.lower() != neu:
        _staging_loeschen(db, team.vault_pending_bucket_id)
    _setze_bucket_freeze_state(db, team.vault_bucket_id, "frozen")
    team.vault_pending_bucket_id = neu
    team.vault_rotation_state = "prepared"
    if commit:
        db.commit()


def rotation_commit_team(
    db: Session, team: Team, *, commit: bool = True
) -> None:
    gesperrt = db.query(Team).filter(Team.id == team.id).with_for_update().first()
    if gesperrt is not None:
        team = gesperrt
    if not team.vault_pending_bucket_id or not team.vault_bucket_id:
        raise HTTPException(status_code=409, detail="Keine vorbereitete Rotation vorhanden.")
    alt = team.vault_bucket_id
    neu = team.vault_pending_bucket_id
    _blobs_umhaengen(db, alt, neu)
    team.vault_bucket_id = neu
    team.vault_old_bucket_id = alt
    team.vault_key_version = (team.vault_key_version or 1) + 1
    # Nur der Vorgaenger bleibt fuers Rollback-Fenster lesbar; aeltere
    # Huellen sind totes Gewicht. Der Vorgaenger selbst faellt mit dem
    # Alt-Bucket in `bereinige_faellige_rotationen`.
    db.query(TeamVaultKey).filter(
        TeamVaultKey.team_id == team.id,
        TeamVaultKey.key_version < team.vault_key_version - 1,
    ).delete(synchronize_session=False)
    team.vault_rotation_cleanup_after = _now() + ROTATION_HALTEFRIST
    team.vault_pending_bucket_id = None
    team.vault_rotation_state = "committed"
    team.vault_needs_rotation = False
    if commit:
        db.commit()


def _rotation_gesperrt_team(db: Session, team: Team) -> Team:
    """Die Teamzeile unter Sperre neu lesen: abort/rollback pruefen den Stand danach."""
    gesperrt = db.query(Team).filter(Team.id == team.id).with_for_update().first()
    return gesperrt if gesperrt is not None else team


def _rotation_gesperrt_privat(db: Session, konto: TresorKonto) -> VaultUserSetting | None:
    """Die private Zeile unter Sperre neu lesen (mit Altbestands-Rueckfall)."""
    gesperrt = db.scalar(
        select(VaultUserSetting).where(VaultUserSetting.konto_index == konto.index).with_for_update()
    )
    return gesperrt if gesperrt is not None else einstellung(db, konto)


def rotation_abbrechen_team(db: Session, team: Team) -> None:
    team = _rotation_gesperrt_team(db, team)
    if team.vault_rotation_state == "committed":
        # Ein Commit danach ein Abbruch: das Staging ist laengst aktiv, der
        # Abbruch duerfte nur noch den Rollback zerstoeren.
        raise HTTPException(status_code=409, detail="Kein Abbruch mehr moeglich (Rotation bereits abgeschlossen).")
    if team.vault_pending_bucket_id:
        _staging_loeschen(db, team.vault_pending_bucket_id)
        # Staging-Huellen (Stand + 1) sterben mit dem Staging-Bucket.
        db.query(TeamVaultKey).filter(
            TeamVaultKey.team_id == team.id,
            TeamVaultKey.key_version == (team.vault_key_version or 1) + 1,
        ).delete(synchronize_session=False)
    _setze_bucket_freeze_state(db, team.vault_bucket_id, None)
    team.vault_pending_bucket_id = None
    team.vault_rotation_state = None
    db.commit()


def rotation_rollback_team(db: Session, team: Team) -> None:
    team = _rotation_gesperrt_team(db, team)
    if not team.vault_old_bucket_id or team.vault_rotation_state != "committed":
        raise HTTPException(status_code=409, detail="Kein Rollback mehr moeglich.")
    aktuell = team.vault_bucket_id
    _blobs_umhaengen(db, aktuell, team.vault_old_bucket_id)
    if aktuell:
        _staging_loeschen(db, aktuell)
    _setze_bucket_freeze_state(db, team.vault_old_bucket_id, None)
    team.vault_bucket_id = team.vault_old_bucket_id
    # Zurueck auf den Vorgaengerstand; dessen Huellen hat der Commit
    # bewusst behalten. Die Huellen des verworfenen Stands gehen mit.
    team.vault_key_version = max(1, (team.vault_key_version or 1) - 1)
    db.query(TeamVaultKey).filter(
        TeamVaultKey.team_id == team.id,
        TeamVaultKey.key_version > team.vault_key_version,
    ).delete(synchronize_session=False)
    team.vault_old_bucket_id = None
    team.vault_rotation_cleanup_after = None
    team.vault_rotation_state = None
    db.commit()


def sync_team_vault(db: Session, team: Team, user: User, request: VaultSyncRequest) -> VaultSyncResponse:
    """Führt Revisions-Sync für den Team-Tresor durch."""
    if not team.vault_bucket_id:
        raise HTTPException(status_code=400, detail="Team-Tresor ist noch nicht eingerichtet.")
    ziel = request.bucket_id.lower()
    ist_staging = (
        team.vault_rotation_state == "prepared"
        and team.vault_pending_bucket_id is not None
        and ziel == team.vault_pending_bucket_id.lower()
    )
    ist_alt = bool(
        team.vault_old_bucket_id
        and team.vault_old_bucket_id.lower() == ziel
    )
    if ist_alt:
        if request.mutations:
            raise HTTPException(status_code=409, detail="Tresor wurde rotiert. Der vorherige Stand ist eingefroren.")
        _pruefe_nicht_beerdigt(db, ziel)
        _pruefe_format(db, ziel, request.client_format, request.min_client_format)
        return _lies_bucket(db, ziel, request.since_revision)

    if ziel != team.vault_bucket_id.lower() and not ist_staging:
        raise HTTPException(status_code=403, detail="Nicht autorisierter Tresor-Bucket für dieses Team.")
    if (
        team.vault_rotation_state == "prepared"
        and ziel == team.vault_bucket_id.lower()
        and request.mutations
    ):
        raise HTTPException(status_code=409, detail="Rotation laeuft: aktiver Bucket ist eingefroren.")
    _pruefe_nicht_beerdigt(db, ziel)
    _pruefe_format(db, ziel, request.client_format, request.min_client_format)
    konflikte = _wende_mutationen_an(db, ziel, request.mutations)
    antwort = _lies_bucket(db, ziel, request.since_revision)
    antwort.conflicts = konflikte
    return antwort


# ─── Private Rotation (gleiches Protokoll wie Team) ──────────────────────────


def rotation_vorbereiten_privat(
    db: Session,
    konto: TresorKonto,
    bucket_id: str,
    salt: str,
    kdf_version: int = 1,
    *,
    commit: bool = True,
) -> None:
    setting = db.scalar(
        select(VaultUserSetting).where(VaultUserSetting.konto_index == konto.index).with_for_update()
    ) or einstellung(db, konto)
    if setting is None or not setting.bucket_id:
        raise HTTPException(status_code=400, detail="Tresor ist noch nicht eingerichtet.")
    if kdf_version < (setting.kdf_version or 1):
        raise HTTPException(status_code=400, detail="KDF-Version darf bei einer Rotation nicht herabgestuft werden.")
    neu = bucket_id.lower()
    if neu == setting.bucket_id.lower():
        raise HTTPException(status_code=400, detail="Neuer Bucket entspricht dem aktiven Bucket.")
    _pruefe_bucket_nicht_vergeben(
        db, neu, ausgenommen_konto_index=konto.index, erlaubter_staging_bucket=setting.pending_bucket_id
    )
    if setting.pending_bucket_id and setting.pending_bucket_id.lower() != neu:
        _staging_loeschen(db, setting.pending_bucket_id)
    _setze_bucket_freeze_state(db, setting.bucket_id, "frozen")
    setting.pending_bucket_id = neu
    setting.pending_salt = salt
    setting.pending_kdf_version = kdf_version
    setting.rotation_state = "prepared"
    setting.updated_at = _now()
    if commit:
        db.commit()


def rotation_commit_privat(
    db: Session, konto: TresorKonto, *, commit: bool = True
) -> None:
    setting = db.scalar(
        select(VaultUserSetting).where(VaultUserSetting.konto_index == konto.index).with_for_update()
    ) or einstellung(db, konto)
    if setting is None or not setting.pending_bucket_id or not setting.bucket_id:
        raise HTTPException(status_code=409, detail="Keine vorbereitete Rotation vorhanden.")
    alt, alt_salt, alt_kdf = setting.bucket_id, setting.kdf_salt, (setting.kdf_version or 1)
    neu, neu_salt = setting.pending_bucket_id, setting.pending_salt
    neu_kdf = setting.pending_kdf_version or alt_kdf
    _blobs_umhaengen(db, alt, neu)
    setting.bucket_id, setting.kdf_salt, setting.kdf_version = neu, neu_salt, neu_kdf
    setting.old_bucket_id, setting.old_salt, setting.old_kdf_version = alt, alt_salt, alt_kdf
    setting.rotation_cleanup_after = _now() + ROTATION_HALTEFRIST
    setting.pending_bucket_id = None
    setting.pending_salt = None
    setting.pending_kdf_version = None
    setting.rotation_state = "committed"
    setting.updated_at = _now()
    if commit:
        db.commit()


def rotation_abbrechen_privat(db: Session, konto: TresorKonto) -> None:
    setting = _rotation_gesperrt_privat(db, konto)
    if setting is None:
        return
    if setting.rotation_state == "committed":
        raise HTTPException(status_code=409, detail="Kein Abbruch mehr moeglich (Rotation bereits abgeschlossen).")
    if setting.pending_bucket_id:
        _staging_loeschen(db, setting.pending_bucket_id)
    _setze_bucket_freeze_state(db, setting.bucket_id, None)
    setting.pending_bucket_id = None
    setting.pending_salt = None
    setting.pending_kdf_version = None
    setting.rotation_state = None
    setting.updated_at = _now()
    db.commit()


def rotation_rollback_privat(db: Session, konto: TresorKonto) -> None:
    setting = _rotation_gesperrt_privat(db, konto)
    if setting is None or not setting.old_bucket_id or setting.rotation_state != "committed":
        raise HTTPException(status_code=409, detail="Kein Rollback mehr moeglich.")
    aktuell = setting.bucket_id
    _blobs_umhaengen(db, aktuell, setting.old_bucket_id)
    if aktuell:
        _staging_loeschen(db, aktuell)
    _setze_bucket_freeze_state(db, setting.old_bucket_id, None)
    setting.bucket_id, setting.kdf_salt = setting.old_bucket_id, setting.old_salt
    if setting.old_kdf_version is not None:
        setting.kdf_version = setting.old_kdf_version
    setting.old_bucket_id = None
    setting.old_salt = None
    setting.old_kdf_version = None
    setting.rotation_cleanup_after = None
    setting.rotation_state = None
    setting.updated_at = _now()
    db.commit()


def bereinige_faellige_rotationen(db: Session) -> int:
    """Loescht Alt-Buckets und verwaiste Staging-Buckets nach der 7-Tage-Haltefrist."""
    jetzt = _now()
    geloescht = 0
    for team in (
        db.query(Team)
        .filter(
            Team.vault_old_bucket_id.isnot(None),
            Team.vault_rotation_cleanup_after.isnot(None),
            Team.vault_rotation_cleanup_after <= jetzt,
        )
        .with_for_update(skip_locked=True)
        .all()
    ):
        if (
            not team.vault_old_bucket_id
            or not team.vault_rotation_cleanup_after
            or team.vault_rotation_state != "committed"
        ):
            continue
        _bucket_entfernen(db, team.vault_old_bucket_id)
        # Mit dem Alt-Bucket sterben die Huellen des Vorgaengerstands;
        # uebrig bleibt genau der aktive Stand.
        db.query(TeamVaultKey).filter(
            TeamVaultKey.team_id == team.id,
            TeamVaultKey.key_version < (team.vault_key_version or 1),
        ).delete(synchronize_session=False)
        team.vault_old_bucket_id = None
        team.vault_rotation_cleanup_after = None
        team.vault_rotation_state = None
        geloescht += 1
    for setting in (
        db.query(VaultUserSetting)
        .filter(
            VaultUserSetting.old_bucket_id.isnot(None),
            VaultUserSetting.rotation_cleanup_after.isnot(None),
            VaultUserSetting.rotation_cleanup_after <= jetzt,
        )
        .with_for_update(skip_locked=True)
        .all()
    ):
        if (
            not setting.old_bucket_id
            or not setting.rotation_cleanup_after
            or setting.rotation_state != "committed"
        ):
            continue
        _bucket_entfernen(db, setting.old_bucket_id)
        setting.old_bucket_id = None
        setting.old_salt = None
        setting.old_kdf_version = None
        setting.rotation_cleanup_after = None
        setting.rotation_state = None
        geloescht += 1
    # Verwaiste private Rotationen im Zustand 'prepared' nach Haltefrist abraeumen.
    for setting in (
        db.query(VaultUserSetting)
        .filter(
            VaultUserSetting.rotation_state == "prepared",
            VaultUserSetting.pending_bucket_id.isnot(None),
            VaultUserSetting.updated_at <= jetzt - ROTATION_HALTEFRIST,
        )
        .with_for_update(skip_locked=True)
        .all()
    ):
        if setting.rotation_state != "prepared" or not setting.pending_bucket_id:
            continue
        _staging_loeschen(db, setting.pending_bucket_id)
        _setze_bucket_freeze_state(db, setting.bucket_id, None)
        setting.pending_bucket_id = None
        setting.pending_salt = None
        setting.pending_kdf_version = None
        setting.rotation_state = None
        geloescht += 1
    if geloescht:
        db.commit()
    return geloescht

