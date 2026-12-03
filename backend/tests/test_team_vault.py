"""Tests fuer den Team-Tresor (Setup, Dual-Gate Autorisierung, Sync und Rotation)."""

from __future__ import annotations

import secrets
import pytest
from sqlalchemy.orm import Session

from models import Team, TeamMember, TeamMemberRole, TeamRole, TeamRolePermission, TeamVaultKey, User, VaultEntry, VaultUserSetting
from models.vault_bucket_tombstone import VaultBucketTombstone
from services import team_service
from tests.conftest import native_cookies_for


@pytest.fixture
def owner_cookies(native_owner_cookies: dict) -> dict:
    return native_owner_cookies


@pytest.fixture
def user_cookies(native_user_cookies: dict) -> dict:
    return native_user_cookies


def _valid_bucket_id() -> str:
    return secrets.token_hex(32)


def _huelle() -> str:
    # Echte Huellen baut der Client per Hybridumschlag; dem Server genuegt
    # das Praefix als Gueltigkeitsnachweis.
    return "sv-e2ee-hybrid-v1:" + secrets.token_hex(48)


def _headers(cookies: dict) -> dict[str, str]:
    token = cookies.get("__Secure-csrf_token") or cookies.get("csrf_token") or ""
    return {"X-CSRF-Token": token}


def _mitglied_mit_tresor_anlegen(
    db: Session,
    team_id: int,
    user_id: int,
    *,
    darf_tresor: bool,
    permissions: tuple[str, ...] | None = None,
) -> TeamRole:
    rolle = TeamRole(
        team_id=team_id,
        name="Tresor" if darf_tresor else "Basis",
        color="#3b82f6",
        is_default=True,
    )
    db.add(rolle)
    db.flush()
    perms = permissions if permissions is not None else (("vault.read", "vault.write", "vault.files") if darf_tresor else ())
    for perm in perms:
        db.add(TeamRolePermission(role_id=rolle.id, permission_key=perm))
    mitglied = TeamMember(
        team_id=team_id, user_id=user_id, role="member", team_role_id=rolle.id
    )
    db.add(mitglied)
    db.flush()
    db.add(TeamMemberRole(team_member_id=mitglied.id, team_role_id=rolle.id))
    return rolle


def test_team_vault_lifecycle(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
) -> None:
    # 1. Team anlegen mit owner_user als Gruender und regular_user als Mitglied
    team = Team(name="Familie Mueller", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    _mitglied_mit_tresor_anlegen(db, team.id, regular_user.id, darf_tresor=True)
    db.commit()

    # 2. Status abrufen vor Setup (noch nicht eingerichtet)
    resp = client.get(f"/api/teams/{team.id}/vault/status", cookies=owner_cookies)
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_setup"] is False
    assert data["bucket_id"] is None
    assert data["key_version"] is None
    assert data["needs_rotation"] is False
    assert data["is_owner"] is True

    # 3. Regular member darf den Tresor NICHT einrichten (nur Owner)
    bucket_id = _valid_bucket_id()
    resp = client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": bucket_id},
        cookies=user_cookies,
        headers=_headers(user_cookies),
    )
    assert resp.status_code == 403

    # 4. Owner richtet den Team-Tresor ein
    resp = client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": bucket_id},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    # 5. Regular member ruft Status ab -> hat Zugriff, is_owner ist False
    resp = client.get(f"/api/teams/{team.id}/vault/status", cookies=user_cookies)
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_setup"] is True
    assert data["bucket_id"] == bucket_id
    assert data["key_version"] == 1
    assert data["needs_rotation"] is False
    assert data["is_owner"] is False

    # 6. Regular member darf Mutations syncen
    mutation_id = "team-entry-1"
    sync_payload = {
        "bucket_id": bucket_id,
        "since_revision": 0,
        "mutations": [
            {
                "id": mutation_id,
                "ciphertext": "sv-vault-v1:c2VjcmV0ZGF0YQ==",
                "revision": 0,
                "is_deleted": False,
            }
        ],
    }
    resp = client.post(
        f"/api/teams/{team.id}/vault/sync",
        json=sync_payload,
        cookies=user_cookies,
        headers=_headers(user_cookies),
    )
    assert resp.status_code == 200
    sync_data = resp.json()
    assert sync_data["server_revision"] >= 1
    assert len(sync_data["entries"]) == 1
    assert sync_data["entries"][0]["id"] == mutation_id

    # 7. Mitglied wird aus Team entfernt -> Rotation wird getriggert
    db.refresh(team)
    team_service.remove_member(db, team=team, user=owner_user, member_user_id=regular_user.id)

    # 8. Owner sieht, dass Rotation nötig ist
    resp = client.get(f"/api/teams/{team.id}/vault/status", cookies=owner_cookies)
    assert resp.status_code == 200
    assert resp.json()["needs_rotation"] is True

    # 9. Entferntes Mitglied hat KEINEN Zugriff mehr (Gate 1 sperrt sofort)
    resp = client.get(f"/api/teams/{team.id}/vault/status", cookies=user_cookies)
    assert resp.status_code == 404

    resp = client.post(
        f"/api/teams/{team.id}/vault/sync",
        json=sync_payload,
        cookies=user_cookies,
        headers=_headers(user_cookies),
    )
    assert resp.status_code == 404

    # 10. Owner rotiert (Zwei-Phasen: prepare -> staging-sync -> commit, mit Nachweis M3).
    new_bucket = _valid_bucket_id()
    resp = client.post(
        f"/api/teams/{team.id}/vault/rotation/prepare",
        json={"bucket_id": new_bucket, "password": "OwnerPass123!"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert resp.status_code == 200
    resp = client.post(
        f"/api/teams/{team.id}/vault/sync",
        json={
            "bucket_id": new_bucket,
            "since_revision": 0,
            "mutations": [
                {
                    "id": mutation_id,
                    "ciphertext": "sv-vault-v1:cm90aWVydA==",
                    "revision": 0,
                    "is_deleted": False,
                }
            ],
        },
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert resp.status_code == 200
    resp = client.post(
        f"/api/teams/{team.id}/vault/rotation/commit",
        json={"password": "OwnerPass123!"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert resp.status_code == 200

    resp = client.get(f"/api/teams/{team.id}/vault/status", cookies=owner_cookies)
    assert resp.status_code == 200
    assert resp.json()["needs_rotation"] is False
    assert resp.json()["bucket_id"] == new_bucket
    assert resp.json()["key_version"] == 2


def test_team_setup_und_prepare_beanspruchen_keinen_fremdbucket(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
) -> None:
    # 1. Fremder befuellter Bucket eines Benutzers
    fremder_bucket = _valid_bucket_id()
    db.add(VaultUserSetting(konto_index="index_opfer_123", bucket_id=fremder_bucket))
    db.add(VaultEntry(id="e-opfer", bucket_id=fremder_bucket, ciphertext="sv-vault-v1:geheim", revision=1, is_deleted=False))
    # Beerdigter Bucket
    tomb_bucket = _valid_bucket_id()
    db.add(VaultBucketTombstone(bucket_id=tomb_bucket))
    db.commit()

    team = Team(name="Attacker Team", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    db.commit()

    # Setup mit befuelltem Fremdbucket muss mit 403 abgewiesen werden
    res = client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": fremder_bucket},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert res.status_code == 403

    # Setup mit beerdigtem Bucket muss mit 410 abgewiesen werden
    res_tomb = client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": tomb_bucket},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert res_tomb.status_code == 410

    # Legitimer Setup
    eigener_bucket = _valid_bucket_id()
    assert client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": eigener_bucket},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200

    # Prepare mit Fremdbucket muss mit 403 abgewiesen werden
    res_rot = client.post(
        f"/api/teams/{team.id}/vault/rotation/prepare",
        json={"bucket_id": fremder_bucket, "password": "OwnerPass123!"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert res_rot.status_code == 403


def test_team_vault_keyslots_lifecycle(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
) -> None:
    """Schluesselhuellen: vergeben, lesen, entziehen, rotieren, aufraeumen."""
    team = Team(name="Schluessel Team", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    _mitglied_mit_tresor_anlegen(db, team.id, regular_user.id, darf_tresor=True)
    db.commit()
    bucket_id = _valid_bucket_id()
    assert client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": bucket_id},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200

    def keyslots(cookies: dict, version: int, slots: list) -> object:
        return client.post(
            f"/api/teams/{team.id}/vault/keyslots",
            json={"key_version": version, "slots": slots},
            cookies=cookies,
            headers=_headers(cookies),
        )

    # 1. Noch keine Huelle -> 404 (Mitglied wartet auf Freischaltung)
    assert client.get(f"/api/teams/{team.id}/vault/keyslot", cookies=user_cookies).status_code == 404

    # 2. Nur der Gruender hinterlegt Huellen
    assert keyslots(user_cookies, 1, [{"user_id": regular_user.id, "wrapped_dek": _huelle()}]).status_code == 403

    # 3. Fremde bekommen keine Huellen, Muell keine Huellen, falscher Stand keine Huellen
    assert keyslots(owner_cookies, 1, [{"user_id": 999999, "wrapped_dek": _huelle()}]).status_code == 400
    assert keyslots(owner_cookies, 1, [{"user_id": regular_user.id, "wrapped_dek": "x" * 40}]).status_code == 422
    assert keyslots(owner_cookies, 2, [{"user_id": regular_user.id, "wrapped_dek": _huelle()}]).status_code == 409

    # 4. Gruender hinterlegt Stand 1 fuer beide; jeder liest nur die eigene
    huelle_owner, huelle_member = _huelle(), _huelle()
    res = keyslots(
        owner_cookies,
        1,
        [
            {"user_id": owner_user.id, "wrapped_dek": huelle_owner},
            {"user_id": regular_user.id, "wrapped_dek": huelle_member},
        ],
    )
    assert res.status_code == 200
    assert res.json()["count"] == 2
    eigen = client.get(f"/api/teams/{team.id}/vault/keyslot", cookies=user_cookies)
    assert eigen.status_code == 200
    assert eigen.json() == {"key_version": 1, "wrapped_dek": huelle_member}
    eigen_owner = client.get(f"/api/teams/{team.id}/vault/keyslot", cookies=owner_cookies)
    assert eigen_owner.json() == {"key_version": 1, "wrapped_dek": huelle_owner}

    # 5. Rauswurf entzieht die Huelle und markiert zur Rotation
    db.refresh(team)
    team_service.remove_member(db, team=team, user=owner_user, member_user_id=regular_user.id)
    db.expire_all()
    assert db.query(TeamVaultKey).filter_by(team_id=team.id, user_id=regular_user.id).count() == 0
    assert client.get(f"/api/teams/{team.id}/vault/status", cookies=owner_cookies).json()["needs_rotation"] is True

    # 6. Rotation: Staging-Huellen sind waehrend prepare erlaubt ...
    neu = _valid_bucket_id()
    assert client.post(
        f"/api/teams/{team.id}/vault/rotation/prepare",
        json={"bucket_id": neu, "password": "OwnerPass123!"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    huelle_owner_v2 = _huelle()
    assert keyslots(owner_cookies, 2, [{"user_id": owner_user.id, "wrapped_dek": huelle_owner_v2}]).status_code == 200

    # 7. ... und Abbruch raeumt sie wieder ab
    assert client.post(
        f"/api/teams/{team.id}/vault/rotation/abort",
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    assert db.query(TeamVaultKey).filter_by(team_id=team.id, key_version=2).count() == 0

    # 8. Erneut vorbereiten, Huellen hinterlegen, committen -> Stand 2
    assert client.post(
        f"/api/teams/{team.id}/vault/rotation/prepare",
        json={"bucket_id": neu, "password": "OwnerPass123!"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    assert keyslots(owner_cookies, 2, [{"user_id": owner_user.id, "wrapped_dek": huelle_owner_v2}]).status_code == 200
    assert client.post(
        f"/api/teams/{team.id}/vault/rotation/commit",
        json={"password": "OwnerPass123!"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    status = client.get(f"/api/teams/{team.id}/vault/status", cookies=owner_cookies).json()
    assert status["key_version"] == 2
    assert status["needs_rotation"] is False
    eigen_owner = client.get(f"/api/teams/{team.id}/vault/keyslot", cookies=owner_cookies)
    assert eigen_owner.json() == {"key_version": 2, "wrapped_dek": huelle_owner_v2}
    # Vorgaengerhuelle bleibt fuers Rollback-Fenster
    assert db.query(TeamVaultKey).filter_by(team_id=team.id, key_version=1).count() == 1

    # 9. Rollback stellt Stand 1 wieder her und verwirft Stand 2 (mit frischem Nachweis)
    assert client.post(
        f"/api/teams/{team.id}/vault/rotation/rollback",
        json={"password": "OwnerPass123!"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    status = client.get(f"/api/teams/{team.id}/vault/status", cookies=owner_cookies).json()
    assert status["key_version"] == 1
    assert status["bucket_id"] == bucket_id
    assert db.query(TeamVaultKey).filter_by(team_id=team.id, key_version=2).count() == 0
    eigen_owner = client.get(f"/api/teams/{team.id}/vault/keyslot", cookies=owner_cookies)
    assert eigen_owner.json()["key_version"] == 1

    # 10. Nach Commit + Frist raeumt der Scheduler Alt-Bucket und Althuelle
    assert client.post(
        f"/api/teams/{team.id}/vault/rotation/prepare",
        json={"bucket_id": neu, "password": "OwnerPass123!"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    assert keyslots(owner_cookies, 2, [{"user_id": owner_user.id, "wrapped_dek": huelle_owner_v2}]).status_code == 200
    assert client.post(
        f"/api/teams/{team.id}/vault/rotation/commit",
        json={"password": "OwnerPass123!"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    from datetime import datetime, timezone

    from services import vault_service

    db.refresh(team)
    team.vault_rotation_cleanup_after = datetime(2000, 1, 1, tzinfo=timezone.utc)
    db.commit()
    assert vault_service.bereinige_faellige_rotationen(db) >= 1
    assert db.query(TeamVaultKey).filter_by(team_id=team.id, key_version=1).count() == 0
    assert db.query(TeamVaultKey).filter_by(team_id=team.id, key_version=2).count() == 1


def test_beitritt_markiert_tresor_zur_rotation(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
) -> None:
    """Ein neues Mitglied braucht eine Schluesselhuelle — also Rotation.

    Die naechste Rotation verpackt den neuen Schluesselstand auch fuer das
    neue Mitglied; bis dahin meldet der Status `needs_rotation`.
    """
    team = Team(name="Beitritt Team", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    db.commit()
    assert client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": _valid_bucket_id()},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    assert client.get(f"/api/teams/{team.id}/vault/status", cookies=owner_cookies).json()["needs_rotation"] is False

    team_service.invite_member(
        db, team=team, user=owner_user, new_user_id=regular_user.id,
    )
    team_service.accept_invitation(db, user=regular_user, team_id=team.id)
    assert client.get(f"/api/teams/{team.id}/vault/status", cookies=owner_cookies).json()["needs_rotation"] is True


def test_team_blobs_quota_und_lifecycle(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
    tmp_path,
    monkeypatch,
) -> None:
    import hashlib
    from config import settings
    from models import Role, RoleVaultQuota
    from services.vault_blob_service import CHUNK_UEBERHANG

    blob_dir = tmp_path / "vault-blobs"
    monkeypatch.setattr(settings, "vault_blob_dir", str(blob_dir))

    # Team anlegen (regular_user ist Team-Owner ohne Rolle -> Quote 0; owner_user hat Tresor-Rolle im Team)
    team = Team(name="Blob Team", owner_user_id=regular_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=regular_user.id, role="owner"))
    _mitglied_mit_tresor_anlegen(
        db, team.id, owner_user.id, darf_tresor=True, permissions=("vault.read", "vault.files")
    )
    db.commit()

    team_bucket = _valid_bucket_id()
    client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": team_bucket},
        cookies=user_cookies,
        headers=_headers(user_cookies),
    )

    # 1. Owner hat keine Speicher-Rolle -> Upload scheitert mit 507
    blob_id = secrets.token_hex(16)
    roh_key = secrets.token_bytes(32)
    schluessel = roh_key.hex()
    verifier = hashlib.sha256(roh_key).hexdigest()
    bytes_total = CHUNK_UEBERHANG + 10

    res_no_quota = client.post(
        f"/api/teams/{team.id}/vault/blobs",
        json={"id": blob_id, "chunk_count": 1, "bytes_total": bytes_total, "delete_verifier": verifier},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert res_no_quota.status_code == 507
    assert "Der Team-Owner hat keinen Tresorspeicher" in res_no_quota.json()["detail"]

    # 2. Owner erhaelt Rolle mit 50 MiB Speicher
    rolle = Role(name="Tresor-Team-Owner", description=None, is_system=False)
    db.add(rolle)
    db.flush()
    db.add(RoleVaultQuota(role_id=rolle.id, quota_bytes=50 * 1024 * 1024))
    regular_user.role_id = rolle.id
    db.commit()

    # 3. Mitglied laedt Blob an
    res_anlegen = client.post(
        f"/api/teams/{team.id}/vault/blobs",
        json={"id": blob_id, "chunk_count": 1, "bytes_total": bytes_total, "delete_verifier": verifier},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert res_anlegen.status_code == 201
    assert res_anlegen.json() == {"id": blob_id}

    # 4. Chunk hochladen
    chunk_daten = b"x" * bytes_total
    res_chunk = client.put(
        f"/api/teams/{team.id}/vault/blobs/{blob_id}/chunks/0",
        content=chunk_daten,
        headers={"Content-Type": "application/octet-stream", **_headers(owner_cookies)},
        cookies=owner_cookies,
    )
    assert res_chunk.status_code == 204

    # 5. Fertigstellen
    res_fertig = client.post(
        f"/api/teams/{team.id}/vault/blobs/{blob_id}/fertig",
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert res_fertig.status_code == 200
    assert res_fertig.json() == {"state": "fertig"}

    # 6. Speicher pruefen (rechnet auf Owner-Quota)
    res_speicher = client.get(
        f"/api/teams/{team.id}/vault/speicher",
        cookies=owner_cookies,
    )
    assert res_speicher.status_code == 200
    from services import vault_blob_service
    sp = res_speicher.json()
    assert sp["belegt"] == bytes_total + vault_blob_service.BLOCK_OVERHEAD
    assert sp["quote"] == 50 * 1024 * 1024

    # 7. Chunk lesen
    res_get = client.get(
        f"/api/teams/{team.id}/vault/blobs/{blob_id}/chunks/0",
        cookies=owner_cookies,
    )
    assert res_get.status_code == 200
    assert res_get.content == chunk_daten

    # 8. Kleine Blobs Batch-Lesen
    res_klein = client.post(
        f"/api/teams/{team.id}/vault/blobs/klein",
        json={"ids": [blob_id]},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert res_klein.status_code == 200

    # 9. Loeschen mit falschem Schluessel scheitert mit 403 (LoeschnachweisFalsch)
    falscher_key = secrets.token_bytes(32).hex()
    res_del_falsch = client.request(
        "DELETE",
        f"/api/teams/{team.id}/vault/blobs/{blob_id}",
        json={"schluessel": falscher_key},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert res_del_falsch.status_code == 403

    # 10. Nicht-Teammitglied darf keine Team-Blobs anlegen (404)
    fremdes_team = Team(name="Anderes Team", owner_user_id=owner_user.id)
    db.add(fremdes_team)
    db.commit()
    res_fremd = client.post(
        f"/api/teams/{fremdes_team.id}/vault/blobs",
        json={"id": secrets.token_hex(16), "chunk_count": 1, "bytes_total": bytes_total, "delete_verifier": verifier},
        cookies=user_cookies,
        headers=_headers(user_cookies),
    )
    assert res_fremd.status_code == 404

    # 11. Loeschen mit korrektem Schluessel
    res_del = client.request(
        "DELETE",
        f"/api/teams/{team.id}/vault/blobs/{blob_id}",
        json={"schluessel": schluessel},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert res_del.status_code == 200
    assert res_del.json() == {"status": "ok"}


def test_team_vault_access_barrier_when_disabled(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
) -> None:
    # 1. Team anlegen, regular_user ohne Tresor-Berechtigung
    team = Team(name="Security Restricted Team", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    _mitglied_mit_tresor_anlegen(db, team.id, regular_user.id, darf_tresor=False)
    rolle_mit_tresor = TeamRole(team_id=team.id, name="Tresor-Voll", color="#10b981")
    db.add(rolle_mit_tresor)
    db.flush()
    db.add(TeamRolePermission(role_id=rolle_mit_tresor.id, permission_key="vault.read"))
    db.add(TeamRolePermission(role_id=rolle_mit_tresor.id, permission_key="vault.write"))
    db.commit()

    # 2. Owner richtet Tresor ein
    bucket_id = _valid_bucket_id()
    resp = client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": bucket_id},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert resp.status_code == 200

    # 3. Owner hat vollen Zugriff
    resp_owner = client.get(f"/api/teams/{team.id}/vault/status", cookies=owner_cookies)
    assert resp_owner.status_code == 200
    data_owner = resp_owner.json()
    assert data_owner["can_access_vault"] is True
    assert data_owner["key_version"] == 1
    assert data_owner["bucket_id"] == bucket_id

    # 4. Member mit can_access_vault=False erhaelt Schranke (kein Bucket/Stand, kein Slot)
    resp_member = client.get(f"/api/teams/{team.id}/vault/status", cookies=user_cookies)
    assert resp_member.status_code == 200
    data_member = resp_member.json()
    assert data_member["can_access_vault"] is False
    assert data_member["bucket_id"] is None
    assert data_member["key_version"] is None
    assert client.get(f"/api/teams/{team.id}/vault/keyslot", cookies=user_cookies).status_code == 403

    # 5. Member Sync-Versuch wird mit 403 Forbidden abgewiesen
    sync_payload = {
        "bucket_id": bucket_id,
        "since_revision": 0,
        "mutations": [
            {
                "id": "unauthorized-entry",
                "ciphertext": "sv-vault-v1:bm9wZQ==",
                "revision": 0,
                "is_deleted": False,
            }
        ],
    }
    resp_sync = client.post(
        f"/api/teams/{team.id}/vault/sync",
        json=sync_payload,
        cookies=user_cookies,
        headers=_headers(user_cookies),
    )
    assert resp_sync.status_code == 403

    # 6. Member Speicherabfrage wird mit 403 Forbidden abgewiesen
    resp_speicher = client.get(f"/api/teams/{team.id}/vault/speicher", cookies=user_cookies)
    assert resp_speicher.status_code == 403

    # 7. Owner weist Rolle mit vault.read zu
    resp_update = client.put(
        f"/api/teams/{team.id}/members/{regular_user.id}/roles",
        json={"role_ids": [rolle_mit_tresor.id]},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    )
    assert resp_update.status_code == 200

    # 8. Member hat nun Zugriff — aber noch keine Huelle (Freischaltung ist Client-Sache)
    resp_member_unlocked = client.get(f"/api/teams/{team.id}/vault/status", cookies=user_cookies)
    assert resp_member_unlocked.status_code == 200
    data_unlocked = resp_member_unlocked.json()
    assert data_unlocked["can_access_vault"] is True
    assert data_unlocked["bucket_id"] == bucket_id
    assert client.get(f"/api/teams/{team.id}/vault/keyslot", cookies=user_cookies).status_code == 404

    # 9. Sync klappt nun
    resp_sync_ok = client.post(
        f"/api/teams/{team.id}/vault/sync",
        json=sync_payload,
        cookies=user_cookies,
        headers=_headers(user_cookies),
    )
    assert resp_sync_ok.status_code == 200


def _darf_teams_gruenden(db: Session, user: User) -> None:
    from models import Role, RolePermission
    from services.role_service import set_user_roles

    rolle = Role(name=f"rolle-{user.username}-15", description="Test")
    db.add(rolle)
    db.commit()
    db.refresh(rolle)
    db.add(RolePermission(role_id=rolle.id, permission_key="teams.create"))
    db.commit()
    set_user_roles(db, user, [rolle.id])
    db.commit()


def test_rollenentzug_senkt_tresorzugriff(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
) -> None:
    """Befund 15: Rolle entziehen senkt can_access_vault — Sync antwortet 403.

    Bislang hoben Zuteilungen nur an: Wer die Tresor-Rolle verlor, behielt
    den Schalter und damit den Tresor. Zuteilen hebt weiter an (Rueckweg).
    Der Entzug loescht zusaetzlich die Schluesselhuelle und markiert zur
    Rotation; die neue Huelle nach Wiederanhebung schreibt der Client.
    """
    _darf_teams_gruenden(db, owner_user)
    team = team_service.create_team(db, user=owner_user, name="Tresor-Team")
    team_service.invite_member(
        db, team=team, user=owner_user, new_user_id=regular_user.id,
    )
    team_service.accept_invitation(db, user=regular_user, team_id=team.id)

    tresor_rolle = team_service.create_team_role(
        db, team=team, user=owner_user, name="Tresor", permission_keys=["vault.read"],
    )
    team_service.set_member_roles(
        db, team=team, user=owner_user,
        member_user_id=regular_user.id, role_ids=[tresor_rolle.id],
    )
    db.expire_all()
    assert team_service.has_team_permission(db, team.id, regular_user, "vault.read") is True

    bucket_id = _valid_bucket_id()
    assert client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": bucket_id},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    assert client.post(
        f"/api/teams/{team.id}/vault/keyslots",
        json={"key_version": 1, "slots": [{"user_id": regular_user.id, "wrapped_dek": _huelle()}]},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    sync_payload = {"bucket_id": bucket_id, "since_revision": 0, "mutations": []}

    # Entzug: Rolle ohne vault.read — Keyslot faellt, Sync sperrt.
    leser_rolle = team_service.create_team_role(
        db, team=team, user=owner_user, name="Leser", permission_keys=["ai.memory.read"],
    )
    team_service.set_member_roles(
        db, team=team, user=owner_user,
        member_user_id=regular_user.id, role_ids=[leser_rolle.id],
    )
    db.expire_all()
    assert team_service.has_team_permission(db, team.id, regular_user, "vault.read") is False
    assert db.query(TeamVaultKey).filter_by(team_id=team.id, user_id=regular_user.id).count() == 0
    assert client.post(
        f"/api/teams/{team.id}/vault/sync",
        json=sync_payload,
        cookies=user_cookies,
        headers=_headers(user_cookies),
    ).status_code == 403

    # Rueckweg: Tresor-Rolle zurueck — Anheben geht weiter.
    team_service.set_member_roles(
        db, team=team, user=owner_user,
        member_user_id=regular_user.id, role_ids=[tresor_rolle.id],
    )
    db.expire_all()
    assert team_service.has_team_permission(db, team.id, regular_user, "vault.read") is True
    assert client.get(f"/api/teams/{team.id}/vault/keyslot", cookies=user_cookies).status_code == 404
    assert client.post(
        f"/api/teams/{team.id}/vault/sync",
        json=sync_payload,
        cookies=user_cookies,
        headers=_headers(user_cookies),
    ).status_code == 200


def test_m2_team_chunk_upload_deckel_503(db: Session, client, owner_user: User, owner_cookies: dict, monkeypatch) -> None:
    """M2: Team-Chunk-Upload nutzt denselben CHUNKS_ZUGLEICH-Deckel (503 + Retry-After)."""
    import secrets
    from routers import vault_chunks

    team = Team(name="Chunk Team", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    db.commit()

    bucket = _valid_bucket_id()
    assert client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": bucket},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200

    blob_id = secrets.token_hex(16)
    assert client.post(
        f"/api/teams/{team.id}/vault/blobs",
        json={
            "id": blob_id,
            "chunk_count": 1,
            "bytes_total": 64,
            "delete_verifier": "a" * 64,
        },
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 201

    monkeypatch.setattr(vault_chunks, "_chunks_laufend", vault_chunks.CHUNKS_ZUGLEICH)
    resp = client.put(
        f"/api/teams/{team.id}/vault/blobs/{blob_id}/chunks/0",
        content=b"x" * 64,
        cookies=owner_cookies,
        headers={**_headers(owner_cookies), "Content-Type": "application/octet-stream"},
    )
    assert resp.status_code == 503
    assert resp.headers.get("retry-after")


def test_n2_team_reset_passwortlos_braucht_email_code(
    db: Session, client, owner_user: User, owner_cookies: dict, monkeypatch
) -> None:
    """N2: Passwortloser Team-Owner ohne 2FA braucht auch für Team-Reset einen E-Mail-Code."""
    import re
    from services.email_service import EmailService

    gesendet: list[str] = []

    async def fake_send_email(to_addr, subject, body, html_content=None):
        gesendet.append(body)
        return True

    monkeypatch.setattr(EmailService, "send_email", staticmethod(fake_send_email))
    owner_user.has_password = False
    team = Team(name="Reset Team", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    db.commit()

    assert client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": _valid_bucket_id()},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200

    assert client.post(
        f"/api/teams/{team.id}/vault/reset",
        json={"confirmation": "delete"},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 403

    assert client.post(
        "/api/vault/reset-code",
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200
    code = re.search(r"(\d{6})", gesendet[0]).group(1)

    assert client.post(
        f"/api/teams/{team.id}/vault/reset",
        json={"confirmation": "delete", "email_code": code},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200


def test_team_vault_berechtigungen_read_write_files(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
    tmp_path,
    monkeypatch,
) -> None:
    """Befund #1: Gast/Leser (vault.read) darf nur lesen; Schreiben braucht vault.write; Dateien brauchen vault.files."""
    from config import settings

    monkeypatch.setattr(settings, "vault_blob_dir", str(tmp_path / "vault-blobs-perms"))

    team = Team(name="Rechte Team", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    rolle = _mitglied_mit_tresor_anlegen(
        db, team.id, regular_user.id, darf_tresor=True, permissions=("vault.read",)
    )
    db.commit()

    bucket_id = _valid_bucket_id()
    assert client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": bucket_id},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200

    # 1. Reiner Leser (vault.read): leerer Sync 200, Mutation 403, Blob-Operationen 403
    read_sync = client.post(
        f"/api/teams/{team.id}/vault/sync",
        json={"bucket_id": bucket_id, "since_revision": 0, "mutations": []},
        cookies=user_cookies,
        headers=_headers(user_cookies),
    )
    assert read_sync.status_code == 200

    write_sync = client.post(
        f"/api/teams/{team.id}/vault/sync",
        json={
            "bucket_id": bucket_id,
            "since_revision": 0,
            "mutations": [
                {"id": "gast-versuch", "ciphertext": "sv-vault-v2:dGVzdA==", "revision": 0, "is_deleted": False}
            ],
        },
        cookies=user_cookies,
        headers=_headers(user_cookies),
    )
    assert write_sync.status_code == 403

    import hashlib

    blob_id = secrets.token_hex(16)
    delete_secret = "a" * 64
    delete_verifier = hashlib.sha256(bytes.fromhex(delete_secret)).hexdigest()
    blob_payload = {"id": blob_id, "chunk_count": 1, "bytes_total": 32, "delete_verifier": delete_verifier}
    assert client.post(
        f"/api/teams/{team.id}/vault/blobs",
        json=blob_payload,
        cookies=user_cookies,
        headers=_headers(user_cookies),
    ).status_code == 403
    assert client.get(f"/api/teams/{team.id}/vault/speicher", cookies=user_cookies).status_code == 200

    # 2. Schreiber (vault.read + vault.write): Sync-Mutation 200, Blob-Anlage weiterhin 403
    db.add(TeamRolePermission(role_id=rolle.id, permission_key="vault.write"))
    db.commit()

    assert client.post(
        f"/api/teams/{team.id}/vault/sync",
        json={
            "bucket_id": bucket_id,
            "since_revision": 0,
            "mutations": [
                {"id": "schreiber-1", "ciphertext": "sv-vault-v2:dGVzdA==", "revision": 0, "is_deleted": False}
            ],
        },
        cookies=user_cookies,
        headers=_headers(user_cookies),
    ).status_code == 200
    assert client.post(
        f"/api/teams/{team.id}/vault/blobs",
        json=blob_payload,
        cookies=user_cookies,
        headers=_headers(user_cookies),
    ).status_code == 403

    # Owner legt Blob an -> reiner Schreiber ohne vault.files darf weder Chunk hochladen noch fertigstellen noch loeschen
    assert client.post(
        f"/api/teams/{team.id}/vault/blobs",
        json=blob_payload,
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 201
    assert client.put(
        f"/api/teams/{team.id}/vault/blobs/{blob_id}/chunks/0",
        content=b"x" * 32,
        cookies=user_cookies,
        headers={**_headers(user_cookies), "Content-Type": "application/octet-stream"},
    ).status_code == 403
    assert client.post(
        f"/api/teams/{team.id}/vault/blobs/{blob_id}/fertig",
        cookies=user_cookies,
        headers=_headers(user_cookies),
    ).status_code == 403
    assert client.request(
        "DELETE",
        f"/api/teams/{team.id}/vault/blobs/{blob_id}",
        json={"schluessel": "a" * 64},
        cookies=user_cookies,
        headers=_headers(user_cookies),
    ).status_code == 403

    # 3. Dateirecht (vault.files): Chunk hochladen, fertigstellen und loeschen erlaubt
    db.add(TeamRolePermission(role_id=rolle.id, permission_key="vault.files"))
    db.commit()
    assert client.put(
        f"/api/teams/{team.id}/vault/blobs/{blob_id}/chunks/0",
        content=b"x" * 32,
        cookies=user_cookies,
        headers={**_headers(user_cookies), "Content-Type": "application/octet-stream"},
    ).status_code == 204


def test_team_vault_verlangt_natives_geraet(
    db: Session,
    client,
    owner_user: User,
    native_owner_cookies: dict,
) -> None:
    """Web-Panel-Sitzungen (ohne geraet) bekommen 403 auf allen Team-Tresor-Routen."""
    web_cookies = native_cookies_for(db, owner_user, geraet=None)
    team = Team(name="NativeOnly", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    db.commit()

    assert client.get(f"/api/teams/{team.id}/vault/status", cookies=web_cookies).status_code == 403
    assert (
        client.post(
            f"/api/teams/{team.id}/vault/sync",
            json={"bucket_id": _valid_bucket_id(), "since_revision": 0, "mutations": []},
            cookies=web_cookies,
            headers=_headers(web_cookies),
        ).status_code
        == 403
    )

    pontis_cookies = native_cookies_for(db, owner_user, geraet="browser")
    assert client.get(f"/api/teams/{team.id}/vault/status", cookies=pontis_cookies).status_code == 200
    assert client.get(f"/api/teams/{team.id}/vault/status", cookies=native_owner_cookies).status_code == 200


def test_global_owner_cannot_bypass_team_vault_isolation_and_delete_team_purges_vault(
    db: Session,
    client,
    owner_user: User,
    native_owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
) -> None:
    """Globaler Admin (user.is_owner) hat keinen Bypass auf fremde Team-Tresore; delete_team raeumt Tresor restlos ab."""
    team = Team(name="Isoliertes Team", owner_user_id=regular_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=regular_user.id, role="owner"))
    db.commit()

    bucket_id = _valid_bucket_id()
    assert (
        client.post(
            f"/api/teams/{team.id}/vault/setup",
            json={"bucket_id": bucket_id},
            cookies=user_cookies,
            headers=_headers(user_cookies),
        ).status_code
        == 200
    )

    # Nicht-Mitglied (selbst globaler owner_user) erhaelt 404 auf Status und Setup/Keyslots
    assert client.get(f"/api/teams/{team.id}/vault/status", cookies=native_owner_cookies).status_code == 404
    assert (
        client.post(
            f"/api/teams/{team.id}/vault/keyslots",
            json={"key_version": 1, "slots": [{"user_id": owner_user.id, "wrapped_dek": _huelle()}]},
            cookies=native_owner_cookies,
            headers=_headers(native_owner_cookies),
        ).status_code
        == 404
    )

    # Auch wenn globaler Admin als normales Mitglied drin ist, darf er NICHT keyslots/rotation/reset steuern (403)
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="member"))
    db.add(TeamVaultKey(team_id=team.id, user_id=regular_user.id, key_version=1, wrapped_dek=_huelle()))
    db.add(VaultEntry(bucket_id=bucket_id, id="e-del", ciphertext="sv-vault-v2:x", revision=1))
    db.commit()

    assert (
        client.post(
            f"/api/teams/{team.id}/vault/keyslots",
            json={"key_version": 1, "slots": [{"user_id": owner_user.id, "wrapped_dek": _huelle()}]},
            cookies=native_owner_cookies,
            headers=_headers(native_owner_cookies),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/teams/{team.id}/vault/rotation/abort",
            cookies=native_owner_cookies,
            headers=_headers(native_owner_cookies),
        ).status_code
        == 403
    )

    # Team loeschen raeumt TeamVaultKey, VaultEntry und setzt Tombstone
    team_service.delete_team(db, team=team, user=regular_user)
    assert db.query(TeamVaultKey).filter(TeamVaultKey.team_id == team.id).count() == 0
    assert db.query(VaultEntry).filter(VaultEntry.bucket_id == bucket_id).count() == 0
    assert db.get(VaultBucketTombstone, bucket_id) is not None


def test_team_vault_spoofed_geraet_und_rechte_matrix(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
    tmp_path,
    monkeypatch,
) -> None:
    """Gespoofte geraet-Claims werden abgewiesen; vault.files ohne vault.write darf keine Eintraege mutieren, vault.read darf Blobs lesen."""
    from config import settings

    monkeypatch.setattr(settings, "vault_blob_dir", str(tmp_path / "vault-blobs-matrix"))
    for spoofed in ("web", "", "mobile", "admin"):
        bad_cookies = native_cookies_for(db, owner_user, geraet=spoofed)
        team_tmp = Team(name="SpoofTest", owner_user_id=owner_user.id)
        db.add(team_tmp)
        db.flush()
        db.add(TeamMember(team_id=team_tmp.id, user_id=owner_user.id, role="owner"))
        db.commit()
        assert client.get(f"/api/teams/{team_tmp.id}/vault/status", cookies=bad_cookies).status_code == 403

    team = Team(name="FilesOnlyTeam", owner_user_id=owner_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=owner_user.id, role="owner"))
    rolle = _mitglied_mit_tresor_anlegen(
        db, team.id, regular_user.id, darf_tresor=True, permissions=("vault.files",)
    )
    db.commit()
    bucket_id = _valid_bucket_id()
    assert client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": bucket_id},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200

    user_cookies = native_cookies_for(db, regular_user, geraet="desktop")
    # vault.files ohne vault.write darf keine Eintraege im Tresor mutieren
    assert client.post(
        f"/api/teams/{team.id}/vault/sync",
        json={
            "bucket_id": bucket_id,
            "since_revision": 0,
            "mutations": [
                {"id": "files-only-deny", "ciphertext": "sv-vault-v2:dGVzdA==", "revision": 0, "is_deleted": False}
            ],
        },
        cookies=user_cookies,
        headers=_headers(user_cookies),
    ).status_code == 403

    # Owner legt Blob + Chunk an; reiner Leser (vault.read) darf Chunk herunterladen
    import hashlib
    blob_id = secrets.token_hex(16)
    delete_verifier = hashlib.sha256(bytes.fromhex("a" * 64)).hexdigest()
    assert client.post(
        f"/api/teams/{team.id}/vault/blobs",
        json={"id": blob_id, "chunk_count": 1, "bytes_total": 32, "delete_verifier": delete_verifier},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 201
    assert client.put(
        f"/api/teams/{team.id}/vault/blobs/{blob_id}/chunks/0",
        content=b"z" * 32,
        cookies=owner_cookies,
        headers={**_headers(owner_cookies), "Content-Type": "application/octet-stream"},
    ).status_code == 204
    assert client.post(
        f"/api/teams/{team.id}/vault/blobs/{blob_id}/fertig",
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 200

    reader_role = db.query(TeamRolePermission).filter(TeamRolePermission.role_id == rolle.id).all()
    for p in reader_role:
        db.delete(p)
    db.add(TeamRolePermission(role_id=rolle.id, permission_key="vault.read"))
    db.commit()

    dl = client.get(f"/api/teams/{team.id}/vault/blobs/{blob_id}/chunks/0", cookies=user_cookies)
    assert dl.status_code == 200
    assert dl.content == b"z" * 32


def test_global_panel_owner_without_team_vault_permission_gets_403(
    db: Session,
    client,
    owner_user: User,
    owner_cookies: dict,
    regular_user: User,
    user_cookies: dict,
) -> None:
    """Globaler Panel-Owner als eingeschraenktes Team-Mitglied darf fremden Team-Tresor nicht umgehen."""
    team = Team(name="ForeignOwnerRestrictedTeam", owner_user_id=regular_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=regular_user.id, role="owner"))
    _mitglied_mit_tresor_anlegen(db, team.id, owner_user.id, darf_tresor=False)
    db.commit()

    bucket_id = _valid_bucket_id()
    assert client.post(
        f"/api/teams/{team.id}/vault/setup",
        json={"bucket_id": bucket_id},
        cookies=user_cookies,
        headers=_headers(user_cookies),
    ).status_code == 200

    assert client.get(f"/api/teams/{team.id}/vault/keyslot", cookies=owner_cookies).status_code == 403
    assert client.post(
        f"/api/teams/{team.id}/vault/sync",
        json={"bucket_id": bucket_id, "since_revision": 0, "mutations": []},
        cookies=owner_cookies,
        headers=_headers(owner_cookies),
    ).status_code == 403
    assert client.get(f"/api/teams/{team.id}/vault/speicher", cookies=owner_cookies).status_code == 403
