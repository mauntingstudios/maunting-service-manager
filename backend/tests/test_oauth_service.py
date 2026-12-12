"""Tests fuer den OAuth-Service (Phase 4 — Social Login).

Schwerpunkt: Security-Invarianten
- Secret niemals im Klartext
- Maskierte Werte werden nicht ueberschrieben
- Resolution: Default OFF fuer Auto-Registration und Linking
- 2FA wird nicht umgangen
- State-Cookie ist DIS-encrypted und verfaellt nach Timeout
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from models import OAuthProvider, OAuthUserLink, User
from services import login_challenge_service, oauth_service
from services.auth_service import AuthService
from services.oauth_presets import get_preset, known_preset, list_presets
from services.panel_settings_service import PanelSettingsService
from services.permission_catalog import (
    ALL_KEYS,
    GLOBAL_KEYS,
    GLOBAL_PERMISSIONS,
    is_known_key,
)
from services.role_service import ensure_system_roles


# ── Preset-Tests ───────────────────────────────────────────────────────

class TestOAuthPresets:
    def test_all_presets_known(self):
        expected = {
            "google",
            "discord",
            "github",
            "microsoft",
            "twitter",
            "gitlab",
            "twitch",
            "openai",
            "huggingface",
            "slack",
            "linkedin",
            "spotify",
            "bitbucket",
            "patreon",
            "reddit",
            "facebook",
            "zoom",
            "atlassian",
            "figma",
            "yahoo",
            "paypal",
            "vercel",
            "custom_oidc",
            "custom_oauth2",
        }
        assert set(p.key for p in list_presets()) == expected

    def test_openai_chatgpt_preset_uses_oidc(self):
        openai = get_preset("openai")
        assert openai is not None
        assert openai.is_oidc is True
        assert openai.issuer == "https://auth.openai.com"
        assert "auth.openai.com/api/accounts/authorize" in (openai.authorization_endpoint or "")
        assert "auth.openai.com/api/accounts/oauth/token" in (openai.token_endpoint or "")

    def test_slack_and_huggingface_presets_are_oidc(self):
        slack = get_preset("slack")
        hf = get_preset("huggingface")
        assert slack is not None and slack.is_oidc is True
        assert hf is not None and hf.is_oidc is True
        assert slack.issuer == "https://slack.com"
        assert hf.issuer == "https://huggingface.co"

    def test_preset_lookup(self):
        g = get_preset("google")
        assert g is not None
        assert "accounts.google.com" in (g.authorization_endpoint or "")

    def test_apple_preset_not_included(self):
        """Apple braucht form_post und ein signiertes Client-Secret; beides fehlt noch."""
        assert not known_preset("apple")
        assert not known_preset("apple_id")

    def test_steam_preset_not_included(self):
        """Steam spricht OpenID 2.0 ohne E-Mail und passt nicht in den OAuth-Flow."""
        assert not known_preset("steam")

    def test_gitlab_preset_uses_oidc(self):
        gitlab = get_preset("gitlab")
        assert gitlab is not None
        assert gitlab.is_oidc is True
        assert "gitlab.com/oauth/authorize" in (gitlab.authorization_endpoint or "")
        assert gitlab.issuer == "https://gitlab.com"

    def test_twitch_preset_reads_the_helix_list(self):
        twitch = get_preset("twitch")
        assert twitch is not None
        assert twitch.is_oidc is False
        assert twitch.client_id_header == "Client-Id"
        profile = {"data": [{"id": "42", "login": "kanal", "email": "a@b.de"}]}
        normalisiert = oauth_service.normalize_profile(twitch, profile)
        assert normalisiert.subject == "42"
        assert normalisiert.username == "kanal"
        assert normalisiert.email == "a@b.de"

    def test_twitch_userinfo_sends_the_client_id_header(self, monkeypatch):
        client = oauth_service.get_http_client()
        gesehen: dict[str, object] = {}

        class Antwort:
            status_code = 200

            @staticmethod
            def json():
                return {"data": [{"id": "42"}]}

        def fake_get(url, **kwargs):
            gesehen.update(kwargs.get("headers") or {})
            return Antwort()

        monkeypatch.setattr(client, "get", fake_get)
        oauth_service._fetch_userinfo(
            "https://api.twitch.tv/helix/users",
            "token",
            client_id="oeffentlich",
            client_id_header="Client-Id",
        )
        assert gesehen["Client-Id"] == "oeffentlich"
        assert gesehen["Authorization"] == "Bearer token"

    def test_pkce_enabled_for_all_presets(self):
        for p in list_presets():
            assert p.pkce is True, f"PKCE fehlt fuer Preset {p.key}"


# ── Secret-Encryption + Masking ───────────────────────────────────────

class TestSecretHandling:
    def test_mask_short_secret(self):
        assert oauth_service.mask_secret(None) == ""
        assert oauth_service.mask_secret("") == ""
        # <= 8 Zeichen: voll maskiert
        assert oauth_service.mask_secret("abc") == "***"
        assert oauth_service.mask_secret("12345678") == "********"

    def test_mask_long_secret_shows_last_4(self):
        assert oauth_service.mask_secret("abcdefghij") == "******ghij"
        # 20 Zeichen → 16 Sterne + "cdef"
        assert oauth_service.mask_secret("GHO_1234567890abcdef") == "****************cdef"

    def test_is_masked(self):
        assert oauth_service.is_masked("***")
        assert oauth_service.is_masked("********1234")
        assert not oauth_service.is_masked("")
        assert not oauth_service.is_masked("plain-secret")
        assert not oauth_service.is_masked(None)

    def test_encrypt_decrypt_roundtrip(self):
        plain = "GHO_my-super-secret"
        enc = oauth_service.encrypt_secret(plain)
        assert enc != plain
        assert oauth_service.decrypt_secret(enc) == plain


# ── State-Cookie (DIS) ──────────────────────────────────────────────

class TestStateCookie:
    def test_pack_unpack_roundtrip(self):
        payload = {"state": "abc", "code_verifier": "v", "user_id": 42}
        encrypted = oauth_service.pack_state_cookie(payload)
        # DIS-mock encrypt produces "test-enc-" prefix
        assert encrypted.startswith("test-enc-")
        assert oauth_service.unpack_state_cookie(encrypted) == payload

    def test_unpack_tampered_returns_none(self):
        payload = {"state": "x", "code_verifier": "v"}
        encrypted = oauth_service.pack_state_cookie(payload)
        # Mutieren → entschluesselung muss fehlschlagen
        tampered = encrypted[:-4] + "AAAA"
        assert oauth_service.unpack_state_cookie(tampered) is None

    def test_unpack_empty_returns_none(self):
        assert oauth_service.unpack_state_cookie(None) is None
        assert oauth_service.unpack_state_cookie("") is None

    def test_unpack_unusable_ciphertext_returns_none(self, monkeypatch: pytest.MonkeyPatch):
        """Ein Cookie, das gar kein brauchbarer Ciphertext ist, ist kein Serverfehler.

        Der Callback bekommt den Cookiewert vom Browser, also von aussen. "!!!"
        ist kein Base64, "AAAA" sind drei Bytes und damit kuerzer als der
        12-Byte-IV. Der Sidecar meldet dafuer InvalidCharacterError bzw.
        DisInvalidArgumentError statt DisDecryptionError. Weil
        DisDecryptionError die *Unter*klasse von DisSidecarError ist, lief die
        Ausnahme frueher an `except (DisDecryptionError, ValueError)` vorbei und
        der Benutzer bekam HTTP 500 statt der Umleitung auf
        'oauth_invalid_callback'.

        Der Test geht bewusst durch das echte `DisClient._post`; ersetzt ist nur
        der HTTP-Sprung zum Sidecar, denn genau dort wird der Fehlername
        ausgewertet. Ein Test gegen einen selbstgebauten Fehler haette den
        eigentlich fehlenden Schritt nicht geprueft.
        """
        from services import dis_client as dis_client_modul
        from services.dis_client import DisClient

        class _SidecarAntwort:
            """Die 400er-Antwort des Sidecars: {"error": <Name der JS-Ausnahme>}."""

            status_code = 400
            headers = {"content-type": "application/json"}

            def __init__(self, fehlername: str) -> None:
                self._fehlername = fehlername

            def json(self) -> dict:
                return {"error": self._fehlername}

        # conftest ersetzt DisClient.decrypt durch eine Attrappe. Hier wird der
        # echte Weg wiederhergestellt, damit die Fehlerauswertung in _post
        # ueberhaupt zur Ausfuehrung kommt.
        monkeypatch.setattr(
            DisClient,
            "decrypt",
            staticmethod(
                lambda ciphertext, aad=None: DisClient._post(
                    "/decrypt", {"ciphertext": ciphertext}
                )["plaintext"]
            ),
        )
        for fehlername in ("InvalidCharacterError", "DisInvalidArgumentError"):
            # `_post` benutzt den gehaltenen Client des Moduls, nicht mehr die
            # Modulfunktion httpx.post. Ersetzt wird deshalb der Client.
            monkeypatch.setattr(
                dis_client_modul,
                "_client",
                SimpleNamespace(post=lambda *a, _n=fehlername, **k: _SidecarAntwort(_n)),
            )
            assert oauth_service.unpack_state_cookie("!!!") is None


# ── Panel-Switches ────────────────────────────────────────────────────

class TestPanelSwitches:
    def test_defaults_are_off(self):
        PanelSettingsService.invalidate_cache()
        # Defaults aus dem Service-Modul
        assert oauth_service.is_registration_allowed() is False
        assert oauth_service.is_linking_allowed() is False
        assert oauth_service.requires_verified_email() is True

    def test_toggle_registration(self):
        PanelSettingsService.invalidate_cache()
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_REGISTRATION, "true")
        assert oauth_service.is_registration_allowed() is True
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_REGISTRATION, "false")
        assert oauth_service.is_registration_allowed() is False

    def test_toggle_linking(self):
        PanelSettingsService.invalidate_cache()
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_LINKING, "true")
        assert oauth_service.is_linking_allowed() is True
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_LINKING, "false")
        assert oauth_service.is_linking_allowed() is False


# ── Claim-Normalisierung ──────────────────────────────────────────────

class TestNormalizeProfile:
    def test_google_oidc_claims(self):
        preset = get_preset("google")
        assert preset is not None
        raw = {"sub": "12345", "email": "a@b.com", "email_verified": True, "name": "Alice"}
        profile = oauth_service.normalize_profile(preset, raw)
        assert profile.subject == "12345"
        assert profile.email == "a@b.com"
        assert profile.email_verified is True
        # Google hat keinen Benutzernamen; die E-Mail ist keiner.
        assert profile.username is None

    def test_github_always_verified(self):
        preset = get_preset("github")
        assert preset is not None
        raw = {"id": "67890", "login": "alicegh", "email": "a@gh.com"}
        profile = oauth_service.normalize_profile(preset, raw)
        assert profile.subject == "67890"
        assert profile.email_verified is True
        assert profile.username == "alicegh"

    def test_twitter_nested_data_path(self):
        preset = get_preset("twitter")
        assert preset is not None
        raw = {"data": {"id": "111", "username": "alicex", "email": "a@x.com"}}
        profile = oauth_service.normalize_profile(preset, raw)
        assert profile.subject == "111"
        assert profile.username == "alicex"
        assert profile.email == "a@x.com"

    def test_override_mapping(self):
        preset = get_preset("github")
        assert preset is not None
        # Override: GitHub's "login" soll als "id" dienen (seltsames Mapping, aber erlaubt)
        raw = {"login": "my-id-123", "email": "a@gh.com"}
        profile = oauth_service.normalize_profile(
            preset, raw, claims_override_json=json.dumps({"id": "login"})
        )
        assert profile.subject == "my-id-123"

    def test_missing_subject_raises(self):
        preset = get_preset("google")
        assert preset is not None
        with pytest.raises(ValueError):
            oauth_service.normalize_profile(preset, {"email": "a@b.com"})

    def test_invalid_override_json_ignored(self):
        preset = get_preset("github")
        assert preset is not None
        raw = {"id": "123", "login": "alice"}
        # Tippfehler im JSON → Fallback auf Preset-Mapping (kein Crash)
        profile = oauth_service.normalize_profile(preset, raw, claims_override_json="not-json")
        assert profile.subject == "123"


# ── Provider-CRUD ──────────────────────────────────────────────────────

class TestProviderCRUD:
    def test_create_google_provider(self, db: Session):
        p = oauth_service.create_provider(
            db, slug="google-main", name="Google", preset="google",
            enabled=True, client_id="G-123", client_secret="GHO_xyz",
            issuer=None, authorization_endpoint=None, token_endpoint=None,
            userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=1,
        )
        assert p.id is not None
        assert p.client_secret_encrypted != "GHO_xyz"
        assert oauth_service.decrypt_secret(p.client_secret_encrypted) == "GHO_xyz"

    def test_create_unknown_preset_rejected(self, db: Session):
        with pytest.raises(ValueError):
            oauth_service.create_provider(
                db, slug="x", name="X", preset="apple", enabled=True,
                client_id="cid", client_secret=None, issuer=None,
                authorization_endpoint=None, token_endpoint=None,
                userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
            )

    def test_create_invalid_slug_rejected(self, db: Session):
        with pytest.raises(ValueError):
            oauth_service.create_provider(
                db, slug="A B", name="X", preset="google", enabled=True,
                client_id="cid", client_secret=None, issuer=None,
                authorization_endpoint=None, token_endpoint=None,
                userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
            )

    def test_create_duplicate_slug_rejected(self, db: Session):
        oauth_service.create_provider(
            db, slug="gh", name="GH", preset="github", enabled=True,
            client_id="cid", client_secret=None, issuer=None,
            authorization_endpoint=None, token_endpoint=None,
            userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
        )
        with pytest.raises(ValueError):
            oauth_service.create_provider(
                db, slug="gh", name="GH2", preset="github", enabled=True,
                client_id="cid", client_secret=None, issuer=None,
                authorization_endpoint=None, token_endpoint=None,
                userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
            )

    def test_update_secret_with_masked_value_is_noop(self, db: Session):
        p = oauth_service.create_provider(
            db, slug="gh2", name="GH", preset="github", enabled=True,
            client_id="cid", client_secret="GHO_orig", issuer=None,
            authorization_endpoint=None, token_endpoint=None,
            userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
        )
        original_enc = p.client_secret_encrypted
        oauth_service.update_provider(db, p, client_secret="****orig")
        assert p.client_secret_encrypted == original_enc

    def test_update_secret_with_empty_string_clears(self, db: Session):
        p = oauth_service.create_provider(
            db, slug="gh3", name="GH", preset="github", enabled=True,
            client_id="cid", client_secret="GHO_orig", issuer=None,
            authorization_endpoint=None, token_endpoint=None,
            userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
        )
        oauth_service.update_provider(db, p, client_secret="")
        assert p.client_secret_encrypted is None

    def test_update_secret_with_plaintext(self, db: Session):
        p = oauth_service.create_provider(
            db, slug="gh4", name="GH", preset="github", enabled=True,
            client_id="cid", client_secret="GHO_orig", issuer=None,
            authorization_endpoint=None, token_endpoint=None,
            userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
        )
        oauth_service.update_provider(db, p, client_secret="GHO_new")
        assert oauth_service.decrypt_secret(p.client_secret_encrypted) == "GHO_new"

    def test_custom_oidc_requires_issuer_or_endpoint(self, db: Session):
        with pytest.raises(ValueError):
            oauth_service.create_provider(
                db, slug="oidc1", name="OIDC", preset="custom_oidc", enabled=True,
                client_id="cid", client_secret="sec", issuer=None,
                authorization_endpoint=None, token_endpoint=None,
                userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
            )

    def test_custom_oauth2_requires_authorization_endpoint(self, db: Session):
        with pytest.raises(ValueError):
            oauth_service.create_provider(
                db, slug="oa21", name="OAuth2", preset="custom_oauth2", enabled=True,
                client_id="cid", client_secret="sec", issuer=None,
                authorization_endpoint=None, token_endpoint=None,
                userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
            )


# ── User-Resolution ───────────────────────────────────────────────────

class TestResolveUser:
    def test_forbidden_when_no_match_and_default_off(self, db: Session, regular_user: User):
        provider = _make_provider(db, slug="gh", preset="github")
        profile = _make_profile("111", "new@user.com", email_verified=True)
        # Default: registration + linking OFF
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_REGISTRATION, "false")
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_LINKING, "false")
        result = oauth_service.resolve_user(db, provider, profile)
        assert result.action == "forbidden"
        assert result.reason is not None

    def test_login_via_existing_link(self, db: Session, regular_user: User):
        provider = _make_provider(db, slug="gh", preset="github")
        link = OAuthUserLink(
            provider_id=provider.id, user_id=regular_user.id, subject=OAuthUserLink._hash_subject("123")
        )
        db.add(link)
        db.commit()
        profile = _make_profile("123", regular_user.email, email_verified=True)
        result = oauth_service.resolve_user(db, provider, profile)
        assert result.action == "login"
        assert result.user == regular_user

    def test_needs_2fa_when_user_has_2fa(self, db: Session, regular_user: User):
        # 2FA einrichten (plain secret + enable flag)
        regular_user.two_factor_secret_encrypted = AuthService.encrypt_secret("JBSWY3DPEHPK3PXP", aad=f"msm:user:{regular_user.id}:2fa")
        regular_user.two_factor_enabled = True
        db.commit()
        provider = _make_provider(db, slug="gh", preset="github")
        link = OAuthUserLink(
            provider_id=provider.id, user_id=regular_user.id, subject=OAuthUserLink._hash_subject("123")
        )
        db.add(link)
        db.commit()
        profile = _make_profile("123", regular_user.email, email_verified=True)
        result = oauth_service.resolve_user(db, provider, profile)
        assert result.action == "needs_2fa"
        assert result.user == regular_user
        assert result.challenge_token is None  # wird vom Router erzeugt

    def test_register_when_allowed(self, db: Session):
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_REGISTRATION, "true")
        provider = _make_provider(db, slug="gh", preset="github")
        profile = _make_profile("999", "new@user.com", email_verified=True)
        result = oauth_service.resolve_user(db, provider, profile)
        assert result.action == "register"
        assert result.user is None

    def test_register_rejected_when_email_unverified(self, db: Session):
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_REGISTRATION, "true")
        PanelSettingsService.set(oauth_service.SWITCH_REQUIRE_VERIFIED_EMAIL, "true")
        provider = _make_provider(db, slug="gh", preset="github")
        profile = _make_profile("999", "new@user.com", email_verified=False)
        result = oauth_service.resolve_user(db, provider, profile)
        assert result.action == "forbidden"
        assert "verifiziert" in (result.reason or "").lower() or "verified" in (result.reason or "").lower()

    def test_register_allowed_when_verification_not_required(self, db: Session):
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_REGISTRATION, "true")
        PanelSettingsService.set(oauth_service.SWITCH_REQUIRE_VERIFIED_EMAIL, "false")
        provider = _make_provider(db, slug="gh", preset="github")
        profile = _make_profile("999", "new@user.com", email_verified=False)
        result = oauth_service.resolve_user(db, provider, profile)
        assert result.action == "register"

    def test_link_by_email_when_linking_enabled(self, db: Session, regular_user: User):
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_LINKING, "true")
        provider = _make_provider(db, slug="gh", preset="github")
        profile = _make_profile("999", regular_user.email, email_verified=True)
        result = oauth_service.resolve_user(db, provider, profile)
        assert result.action == "link"
        assert result.user == regular_user

    def test_link_by_email_rejected_when_email_unverified(
        self, db: Session, regular_user: User
    ):
        """Defense-in-Depth: Email-Match-Linking darf NUR greifen, wenn der
        IdP die E-Mail verifiziert hat. Sonst kann ein Angreifer ueber einen
        schwach konfigurierten (Custom-)IdP ein OAuth-Profil mit der Mail
        eines bestehenden Users einspielen und sich so ohne dessen Wissen
        einlinken → Account-Takeover.
        """
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_LINKING, "true")
        provider = _make_provider(db, slug="gh", preset="github")
        profile = _make_profile("999", regular_user.email, email_verified=False)
        result = oauth_service.resolve_user(db, provider, profile)
        # Muss verboten sein (kein Link), nicht aber auto-registrieren,
        # weil Allow-Registration standardmaessig OFF ist.
        assert result.action == "forbidden", (
            f"Erwartet forbidden, bekam: action={result.action!r}, "
            f"reason={result.reason!r}"
        )


# ── Register / Link ───────────────────────────────────────────────────

class TestRegisterAndLink:
    def test_register_creates_user_with_verified_email(self, db: Session):
        profile = _make_profile("1", "new1@user.com", email_verified=True)
        user = oauth_service.register_user_from_oauth(db, profile)
        assert user.email == "new1@user.com"
        assert user.email_verified is True
        # Random-Passwort: Hash != plain, aber verifizierbar
        assert user.password_hash != ""

    def test_register_rejects_duplicate_email(self, db: Session, regular_user: User):
        profile = _make_profile("1", regular_user.email, email_verified=True)
        with pytest.raises(ValueError):
            oauth_service.register_user_from_oauth(db, profile)

    def test_register_rejects_missing_email(self, db: Session):
        profile = _make_profile("1", None, email_verified=True)
        with pytest.raises(ValueError):
            oauth_service.register_user_from_oauth(db, profile)

    def test_link_is_idempotent(self, db: Session, regular_user: User):
        provider = _make_provider(db, slug="gh", preset="github")
        profile = _make_profile("123", regular_user.email, email_verified=True)
        l1 = oauth_service.link_provider_to_user(db, provider, regular_user, profile)
        l2 = oauth_service.link_provider_to_user(db, provider, regular_user, profile)
        assert l1.id == l2.id

    def test_cannot_have_two_links_for_same_provider(self, db: Session, regular_user: User):
        provider = _make_provider(db, slug="gh", preset="github")
        # Versuche, mit einer anderen subject trotzdem zu linken → muss fehlschlagen
        p1 = _make_profile("sub-1", regular_user.email, email_verified=True)
        oauth_service.link_provider_to_user(db, provider, regular_user, p1)
        p2 = _make_profile("sub-2", regular_user.email, email_verified=True)
        with pytest.raises(ValueError):
            oauth_service.link_provider_to_user(db, provider, regular_user, p2)

    def test_unlink(self, db: Session, regular_user: User):
        provider = _make_provider(db, slug="gh", preset="github")
        profile = _make_profile("123", regular_user.email, email_verified=True)
        oauth_service.link_provider_to_user(db, provider, regular_user, profile)
        assert oauth_service.unlink_user_from_provider(db, regular_user.id, provider.id) is True
        assert oauth_service.unlink_user_from_provider(db, regular_user.id, provider.id) is False


# ── LoginChallenge ────────────────────────────────────────────────────

class TestLoginChallenge:
    def test_create_and_lookup(self, db: Session, regular_user: User):
        token = login_challenge_service.create_challenge(
            db, purpose="oauth_2fa", user_id=regular_user.id, payload={"k": "v"}
        )
        assert len(token) > 20
        row = login_challenge_service.lookup_valid(db, token, "oauth_2fa")
        assert row is not None
        assert row.user_id == regular_user.id

    def test_lookup_wrong_purpose_fails(self, db: Session, regular_user: User):
        token = login_challenge_service.create_challenge(
            db, purpose="oauth_2fa", user_id=regular_user.id
        )
        assert login_challenge_service.lookup_valid(db, token, "wrong_purpose") is None

    def test_consume_makes_reusable_invalid(self, db: Session, regular_user: User):
        token = login_challenge_service.create_challenge(
            db, purpose="oauth_2fa", user_id=regular_user.id
        )
        row = login_challenge_service.lookup_valid(db, token, "oauth_2fa")
        assert row is not None
        login_challenge_service.consume(db, row)
        assert login_challenge_service.lookup_valid(db, token, "oauth_2fa") is None

    def test_expired_challenge_invalid(self, db: Session, regular_user: User):
        token = login_challenge_service.create_challenge(
            db, purpose="oauth_2fa", user_id=regular_user.id, ttl_seconds=-1
        )
        assert login_challenge_service.lookup_valid(db, token, "oauth_2fa") is None

    def test_cleanup_expired(self, db: Session, regular_user: User):
        login_challenge_service.create_challenge(
            db, purpose="oauth_2fa", user_id=regular_user.id, ttl_seconds=-10
        )
        # Frische bleibt erhalten
        token_fresh = login_challenge_service.create_challenge(
            db, purpose="oauth_2fa", user_id=regular_user.id, ttl_seconds=60
        )
        deleted = login_challenge_service.cleanup_expired(db)
        assert deleted >= 1
        # Fresh bleibt
        assert login_challenge_service.lookup_valid(db, token_fresh, "oauth_2fa") is not None


# ── 2FA-Challenge-Complete ────────────────────────────────────────────

class TestComplete2FAChallenge:
    def _enable_2fa(self, db: Session, user: User, secret: str = "JBSWY3DPEHPK3PXP") -> None:
        user.two_factor_secret_encrypted = AuthService.encrypt_secret(secret, aad=f"msm:user:{user.id}:2fa")
        user.two_factor_enabled = True
        db.commit()

    def test_completes_with_correct_otp(self, db: Session, regular_user: User):
        from tests._totp import totp_now, random_totp_secret
        secret = "JBSWY3DPEHPK3PXP"
        self._enable_2fa(db, regular_user, secret)
        provider = _make_provider(db, slug="gh", preset="github")
        token = oauth_service.create_2fa_challenge(db, regular_user, provider)
        otp = totp_now(secret)
        result = oauth_service.complete_2fa_challenge(db, token, otp)
        assert result is not None
        user, prov = result
        assert user == regular_user
        assert prov == provider

    def test_wrong_otp_returns_none(self, db: Session, regular_user: User):
        self._enable_2fa(db, regular_user)
        provider = _make_provider(db, slug="gh", preset="github")
        token = oauth_service.create_2fa_challenge(db, regular_user, provider)
        result = oauth_service.complete_2fa_challenge(db, token, "000000")
        assert result is None

    def test_challenge_reusable_after_consume(self, db: Session, regular_user: User):
        from tests._totp import totp_now, random_totp_secret
        secret = "JBSWY3DPEHPK3PXP"
        self._enable_2fa(db, regular_user, secret)
        provider = _make_provider(db, slug="gh", preset="github")
        token = oauth_service.create_2fa_challenge(db, regular_user, provider)
        otp = totp_now(secret)
        first = oauth_service.complete_2fa_challenge(db, token, otp)
        second = oauth_service.complete_2fa_challenge(db, token, otp)
        assert first is not None
        assert second is None


    def test_drei_fehlversuche_verbrauchen_die_challenge(self, db: Session, regular_user: User):
        """Bis 09/2026 blieb die Challenge bei falschem Code offen — TOTP ohne Grenze zu raten."""
        from tests._totp import totp_now
        secret = "JBSWY3DPEHPK3PXP"
        self._enable_2fa(db, regular_user, secret)
        provider = _make_provider(db, slug="gh", preset="github")
        token = oauth_service.create_2fa_challenge(db, regular_user, provider)
        for falsch in ("000000", "000001", "000002"):
            assert oauth_service.complete_2fa_challenge(db, token, falsch) is None
        assert oauth_service.complete_2fa_challenge(db, token, totp_now(secret)) is None

    def test_parallele_fehlversuche_zaehlen_alle(self, db: Session, regular_user: User, monkeypatch):
        """Bis 27.09.2026 las jede Anfrage den Zaehler, pruefte den Code und schrieb
        den Zaehler dann zurueck. Zwei Anfragen zugleich zaehlten als eine, und die
        Challenge blieb nach drei Fehlversuchen gueltig."""
        import database as db_module
        from services import passkey_service
        from tests._totp import totp_now

        secret = "JBSWY3DPEHPK3PXP"
        self._enable_2fa(db, regular_user, secret)
        provider = _make_provider(db, slug="gh", preset="github")
        token = oauth_service.create_2fa_challenge(db, regular_user, provider)

        echt = passkey_service.zweiter_faktor_bestaetigt
        pruefungen: list[str] = []

        def pruefen(sitzung, user, **kw):
            pruefungen.append(kw["otp_code"])
            if len(pruefungen) == 1:
                # Eine zweite Anfrage kommt an, waehrend die erste noch prueft.
                andere = db_module.SessionLocal()
                try:
                    assert oauth_service.complete_2fa_challenge(andere, token, "000001") is None
                finally:
                    andere.close()
            return echt(sitzung, user, **kw)

        monkeypatch.setattr(passkey_service, "zweiter_faktor_bestaetigt", pruefen)
        assert oauth_service.complete_2fa_challenge(db, token, "000000") is None
        assert oauth_service.complete_2fa_challenge(db, token, "000002") is None
        assert oauth_service.complete_2fa_challenge(db, token, totp_now(secret)) is None
        # Drei Pruefungen, nicht mehr: der vierte Code wird gar nicht erst angesehen.
        assert len(pruefungen) == 3

    def test_backup_code_gilt_wie_beim_passwort_login(self, db: Session, regular_user: User):
        from services.backup_code_service import BackupCodeService
        self._enable_2fa(db, regular_user)
        codes = BackupCodeService.generate_backup_codes(db, regular_user.id)
        provider = _make_provider(db, slug="gh", preset="github")
        token = oauth_service.create_2fa_challenge(db, regular_user, provider)
        assert oauth_service.complete_2fa_challenge(db, token, codes[0]) is not None


# ── Permission-Catalog Self-Heal ──────────────────────────────────────

class TestPermissionCatalogOAuth:
    def test_six_oauth_keys_present(self):
        oauth_keys = {p.key for p in GLOBAL_PERMISSIONS if p.key.startswith("panel.oauth.")}
        assert oauth_keys == {
            "panel.oauth.read",
            "panel.oauth.create",
            "panel.oauth.update",
            "panel.oauth.delete",
            "panel.oauth.secret_update",
            "panel.oauth.test",
        }

    def test_admin_role_gets_oauth_keys_via_self_heal(self, db: Session):
        ensure_system_roles(db)
        from services.role_service import role_permission_keys
        from services.role_service import get_role_by_name
        from services.permission_catalog import SYSTEM_ROLE_ADMIN
        admin = get_role_by_name(db, SYSTEM_ROLE_ADMIN)
        assert admin is not None
        keys = set(role_permission_keys(db, admin.id))
        for k in (
            "panel.oauth.read", "panel.oauth.create", "panel.oauth.update",
            "panel.oauth.delete", "panel.oauth.secret_update", "panel.oauth.test",
        ):
            assert k in keys, f"admin role missing {k}"
            assert is_known_key(k)


# ── build_authorization_url ──────────────────────────────────────────

class TestBuildAuthorizationURL:
    def test_google_url_contains_required_params(self, db: Session):
        provider = _make_provider(db, slug="gh", preset="github")
        auth_url, encrypted = oauth_service.build_authorization_url(db, provider)
        assert "https://github.com/login/oauth/authorize" in auth_url
        assert "code_challenge=" in auth_url
        assert "code_challenge_method=S256" in auth_url
        assert "state=" in auth_url
        # State-Cookie ist DIS-encrypted
        assert encrypted.startswith("test-enc-")
        # Payload enthaelt code_verifier + state
        payload = oauth_service.unpack_state_cookie(encrypted)
        assert payload is not None
        assert "code_verifier" in payload
        assert "redirect_uri" in payload

    def test_disabled_provider_works_at_url_build_level(self, db: Session):
        """URL-Build prueft nicht den enabled-Status — das macht der Router."""
        provider = _make_provider(db, slug="gh", preset="github", enabled=False)
        auth_url, _ = oauth_service.build_authorization_url(db, provider)
        assert auth_url.startswith("https://github.com/")

    def test_link_mode_payload_contains_user_id_and_unified_callback(
        self, db: Session, regular_user: User
    ):
        """Im link-Mode MUSS das State-Payload user_id enthalten und die
        redirect_uri MUSS der geteilte /callback sein (nicht /link/callback)."""
        provider = _make_provider(db, slug="gh-link", preset="github")
        _auth_url, encrypted = oauth_service.build_authorization_url(
            db, provider, mode=oauth_service.OAUTH_MODE_LINK, user=regular_user
        )
        payload = oauth_service.unpack_state_cookie(encrypted)
        assert payload is not None
        assert payload["mode"] == oauth_service.OAUTH_MODE_LINK
        assert payload["user_id"] == regular_user.id
        assert payload["redirect_uri"].endswith("/api/oauth/gh-link/callback")
        assert "next" not in payload  # Login-only Feld

    def test_login_mode_default_uses_unified_callback(self, db: Session):
        provider = _make_provider(db, slug="gh-log", preset="github")
        _auth_url, encrypted = oauth_service.build_authorization_url(db, provider)
        payload = oauth_service.unpack_state_cookie(encrypted)
        assert payload["mode"] == oauth_service.OAUTH_MODE_LOGIN
        assert payload["redirect_uri"].endswith("/api/oauth/gh-log/callback")

    def test_link_mode_requires_user(self, db: Session):
        provider = _make_provider(db, slug="gh-x", preset="github")
        with pytest.raises(ValueError, match="user ist Pflicht"):
            oauth_service.build_authorization_url(
                db, provider, mode=oauth_service.OAUTH_MODE_LINK
            )

    def test_unknown_mode_rejected(self, db: Session):
        provider = _make_provider(db, slug="gh-x", preset="github")
        with pytest.raises(ValueError, match="Unknown mode"):
            oauth_service.build_authorization_url(
                db, provider, mode="bogus"
            )


# ── Public-Listing ────────────────────────────────────────────────────

class TestPublicListing:
    def test_only_enabled_providers_listed(self, db: Session):
        _make_provider(db, slug="aaa", preset="github", enabled=True)
        _make_provider(db, slug="bbb", preset="github", enabled=False)
        public = oauth_service.list_public_providers(db)
        slugs = [p["slug"] for p in public]
        assert "aaa" in slugs
        assert "bbb" not in slugs

    def test_public_does_not_leak_client_id(self, db: Session):
        _make_provider(db, slug="ccc", preset="github", enabled=True)
        public = oauth_service.list_public_providers(db)
        for p in public:
            assert "client_id" not in p
            assert "client_secret" not in p
            assert "client_secret_encrypted" not in p



# ── OIDC Discovery Caching & Client-Pooling Tests ─────────────────────

class TestOidcDiscoveryCachingAndPooling:
    def test_state_ttl_is_reduced_to_300(self):
        assert oauth_service.STATE_TTL_SECONDS == 300

    def test_discovery_caching(self, monkeypatch):
        oauth_service.clear_oidc_discovery_cache()
        call_count = 0

        def fake_get(url, **kwargs):
            nonlocal call_count
            call_count += 1
            class FakeResp:
                def raise_for_status(self):
                    pass
                def json(self):
                    return {
                        "authorization_endpoint": "https://auth.example.com/oauth/authorize",
                        "token_endpoint": "https://auth.example.com/oauth/token",
                        "userinfo_endpoint": "https://auth.example.com/oauth/userinfo",
                    }
            return FakeResp()

        client = oauth_service.get_http_client()
        monkeypatch.setattr(client, "get", fake_get)

        # 1. First call: fetches via client.get
        data1 = oauth_service._fetch_oidc_discovery("https://auth.example.com")
        assert call_count == 1
        assert data1["authorization_endpoint"] == "https://auth.example.com/oauth/authorize"

        # 2. Second call: served from cache (no extra HTTP call)
        data2 = oauth_service._fetch_oidc_discovery("https://auth.example.com")
        assert call_count == 1
        assert data2 == data1

        # 3. Clear cache and call again: fetches again
        oauth_service.clear_oidc_discovery_cache("https://auth.example.com")
        data3 = oauth_service._fetch_oidc_discovery("https://auth.example.com")
        assert call_count == 2
        assert data3 == data1

    def test_discovery_fallback_to_stale_cache_on_error(self, monkeypatch):
        oauth_service.clear_oidc_discovery_cache()
        client = oauth_service.get_http_client()

        # Initial successful fetch to populate cache
        class FakeSuccessResp:
            def raise_for_status(self):
                pass
            def json(self):
                return {"authorization_endpoint": "https://auth.example.com/auth"}

        monkeypatch.setattr(client, "get", lambda url, **kwargs: FakeSuccessResp())
        data = oauth_service._fetch_oidc_discovery("https://auth.example.com")
        assert data["authorization_endpoint"] == "https://auth.example.com/auth"

        # Now simulate network failure
        import httpx
        def failing_get(url, **kwargs):
            raise httpx.ConnectTimeout("Network unreachable")

        monkeypatch.setattr(client, "get", failing_get)

        # Stale cache is used as resilient fallback
        fallback_data = oauth_service._fetch_oidc_discovery("https://auth.example.com")
        assert fallback_data["authorization_endpoint"] == "https://auth.example.com/auth"

    def test_http_client_pooling(self):
        c1 = oauth_service.get_http_client()
        c2 = oauth_service.get_http_client()
        assert c1 is c2
        oauth_service.close_http_client()
        c3 = oauth_service.get_http_client()
        assert c3 is not c1
        oauth_service.close_http_client()

    def test_provider_creation_clears_discovery_cache(self, db: Session, monkeypatch):
        # Pre-seed cache
        oauth_service.clear_oidc_discovery_cache()
        with oauth_service._discovery_cache_lock:
            oauth_service._discovery_cache["https://auth.example.com"] = (100.0, {"authorization_endpoint": "https://auth.example.com/old"})

        # Creating provider with that issuer clears cache
        oauth_service.create_provider(
            db,
            slug="test-oidc-cache",
            name="Test OIDC",
            preset="custom_oidc",
            enabled=True,
            client_id="cid",
            client_secret="sec",
            issuer="https://auth.example.com",
            authorization_endpoint=None,
            token_endpoint=None,
            userinfo_endpoint=None,
            scope=None,
            claims_mapping_json=None,
            position=0,
        )
        with oauth_service._discovery_cache_lock:
            assert "https://auth.example.com" not in oauth_service._discovery_cache

    def test_fetch_userinfo_handles_exceptions_gracefully(self, monkeypatch):
        client = oauth_service.get_http_client()
        def crash_get(url, **kwargs):
            raise OSError("Socket error")
        monkeypatch.setattr(client, "get", crash_get)
        assert oauth_service._fetch_userinfo("https://example.com/userinfo", "token") is None


# ── Auto-Linking & OIDC Fail-Closed Härtung ──────────────────────────

class TestAutoLinkHardening:
    def test_link_by_email_rejected_when_local_user_unverified(self, db: Session, regular_user: User):
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_LINKING, "true")
        regular_user.email_verified = False
        db.commit()
        provider = _make_provider(db, slug="goog-unv", preset="google")
        profile = _make_profile("goog-sub-1", regular_user.email, email_verified=True)
        result = oauth_service.resolve_user(db, provider, profile)
        assert result.action == "forbidden"

    def test_presets_without_verified_claim_default_to_unverified_and_block_autolink(
        self, db: Session, regular_user: User
    ):
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_LINKING, "true")
        for slug, raw in (
            ("twitter", {"data": {"id": "tw-1", "email": regular_user.email, "username": "tw"}}),
            ("twitch", {"data": [{"id": "tv-1", "email": regular_user.email, "login": "tv"}]}),
            ("spotify", {"id": "sp-1", "email": regular_user.email, "display_name": "sp"}),
            ("facebook", {"id": "fb-1", "email": regular_user.email, "name": "fb"}),
        ):
            preset = oauth_service.get_preset(slug)
            assert preset is not None
            profile = oauth_service.normalize_profile(preset, raw)
            assert profile.email_verified is False, slug
            prov = _make_provider(db, slug=f"p-{slug}", preset=slug)
            assert oauth_service.resolve_user(db, prov, profile).action == "forbidden"

    def test_github_assumed_verification_blocks_anonymous_autolink(
        self, db: Session, regular_user: User
    ):
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_LINKING, "true")
        gh_preset = oauth_service.get_preset("github")
        assert gh_preset is not None
        profile = oauth_service.normalize_profile(
            gh_preset, {"id": "gh-999", "login": "ghuser", "email": regular_user.email}
        )
        assert profile.email_verified is True
        assert profile.email_verified_assumed is True
        prov = _make_provider(db, slug="gh-autolink", preset="github")
        assert oauth_service.resolve_user(db, prov, profile).action == "forbidden"

    def test_complete_2fa_challenge_executes_deferred_link_only_on_success(
        self, db: Session, regular_user: User
    ):
        from tests._totp import totp_now
        secret = "JBSWY3DPEHPK3PXP"
        regular_user.two_factor_secret_encrypted = AuthService.encrypt_secret(
            secret, aad=f"msm:user:{regular_user.id}:2fa"
        )
        regular_user.two_factor_enabled = True
        regular_user.email_verified = True
        db.commit()
        PanelSettingsService.set(oauth_service.SWITCH_ALLOW_LINKING, "true")
        provider = _make_provider(db, slug="goog-def", preset="google")
        pending = _make_profile("goog-sub-deferred", regular_user.email, email_verified=True)
        token = oauth_service.create_2fa_challenge(db, regular_user, provider, pending_link=pending)

        # Vor Bestandener 2FA existiert noch kein Link
        assert db.query(OAuthUserLink).filter_by(user_id=regular_user.id).count() == 0
        assert oauth_service.complete_2fa_challenge_with_link(db, token, "000000") is None
        assert db.query(OAuthUserLink).filter_by(user_id=regular_user.id).count() == 0

        res = oauth_service.complete_2fa_challenge_with_link(db, token, totp_now(secret))
        assert res is not None
        user, prov, did_link = res
        assert user == regular_user
        assert prov == provider
        assert did_link is True
        assert db.query(OAuthUserLink).filter_by(user_id=regular_user.id, provider_id=provider.id).count() == 1


class TestOidcIdTokenAndUserInfoValidation:
    @staticmethod
    def _rsa_keypair():
        from cryptography.hazmat.primitives.asymmetric import rsa
        import jwt as pyjwt
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = pyjwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key(), as_dict=True)
        jwk["kid"] = "test-kid-1"
        jwk["use"] = "sig"
        jwk["alg"] = "RS256"
        return priv, jwk

    @staticmethod
    def _mock_http(monkeypatch, routes: dict[str, tuple[int, dict]]):
        client = oauth_service.get_http_client()
        class FakeResp:
            def __init__(self, status: int, body: dict):
                self.status_code = status
                self._body = body
            def raise_for_status(self):
                if self.status_code >= 400:
                    raise RuntimeError(f"HTTP {self.status_code}")
            def json(self):
                return self._body
        def fake_get(url, **kwargs):
            if url not in routes:
                raise RuntimeError(f"Unmocked URL: {url}")
            st, payload = routes[url]
            return FakeResp(st, payload)
        monkeypatch.setattr(client, "get", fake_get)

    def test_verifies_rs256_id_token_and_rejects_bad_claims_or_alg(self, db: Session, monkeypatch):
        import time
        import jwt as pyjwt
        oauth_service.clear_oidc_discovery_cache()
        priv, jwk = self._rsa_keypair()
        priv_other, _ = self._rsa_keypair()
        prov = _make_provider(db, slug="goog-jwks", preset="google")
        self._mock_http(
            monkeypatch,
            {
                "https://accounts.google.com/.well-known/openid-configuration": (
                    200,
                    {"issuer": "https://accounts.google.com", "jwks_uri": "https://accounts.google.com/jwks"},
                ),
                "https://accounts.google.com/jwks": (200, {"keys": [jwk]}),
                "https://openidconnect.googleapis.com/v1/userinfo": (
                    200,
                    {"sub": "sub-1", "email": "ok@test.de", "email_verified": True},
                ),
            },
        )
        now = int(time.time())
        good_tok = pyjwt.encode(
            {"sub": "sub-1", "aud": "cid", "iss": "https://accounts.google.com", "exp": now + 300},
            priv, algorithm="RS256", headers={"kid": "test-kid-1"},
        )
        prof = oauth_service.fetch_user_profile(db, prov, {"id_token": good_tok, "access_token": "at"})
        assert prof["sub"] == "sub-1"

        # Manipulierte Signatur darf nicht durchfallen (auch wenn /userinfo 200 liefert)
        bad_sig = pyjwt.encode(
            {"sub": "sub-1", "aud": "cid", "iss": "https://accounts.google.com", "exp": now + 300},
            priv_other, algorithm="RS256", headers={"kid": "test-kid-1"},
        )
        with pytest.raises(ValueError):
            oauth_service.fetch_user_profile(db, prov, {"id_token": bad_sig, "access_token": "at"})

        # Falsche Audience / abgelaufen / HS256 abgelehnt
        for claims_override, hdr, key, alg in [
            ({"aud": "other-client"}, {"kid": "test-kid-1"}, priv, "RS256"),
            ({"exp": now - 10}, {"kid": "test-kid-1"}, priv, "RS256"),
            ({"iss": "https://evil.example"}, {"kid": "test-kid-1"}, priv, "RS256"),
            ({}, {}, "secret-hs", "HS256"),
        ]:
            tok = pyjwt.encode(
                {"sub": "sub-1", "aud": "cid", "iss": "https://accounts.google.com", "exp": now + 300, **claims_override},
                key, algorithm=alg, headers=hdr,
            )
            with pytest.raises(ValueError):
                oauth_service.fetch_user_profile(db, prov, {"id_token": tok, "access_token": "at"})

    def test_microsoft_tenant_id_issuer_template_and_sub_mismatch_rejected(self, db: Session, monkeypatch):
        import time
        import jwt as pyjwt
        oauth_service.clear_oidc_discovery_cache()
        priv, jwk = self._rsa_keypair()
        ms_prov = _make_provider(db, slug="ms-oidc", preset="microsoft")
        self._mock_http(
            monkeypatch,
            {
                "https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration": (
                    200,
                    {"issuer": "https://login.microsoftonline.com/{tenantid}/v2.0", "jwks_uri": "https://login.microsoftonline.com/common/jwks"},
                ),
                "https://login.microsoftonline.com/common/jwks": (200, {"keys": [jwk]}),
                "https://graph.microsoft.com/oidc/userinfo": (200, {"sub": "user-a", "email": "ms@test.de"}),
            },
        )
        now = int(time.time())
        tid = "11111111-2222-3333-4444-555555555555"
        ms_ok = pyjwt.encode(
            {"sub": "user-a", "aud": "cid", "tid": tid, "iss": f"https://login.microsoftonline.com/{tid}/v2.0", "exp": now + 300},
            priv, algorithm="RS256", headers={"kid": "test-kid-1"},
        )
        assert oauth_service.fetch_user_profile(db, ms_prov, {"id_token": ms_ok, "access_token": "at"})["sub"] == "user-a"

        # sub-Mismatch zwischen verifiziertem ID-Token und /userinfo muss hart scheitern
        ms_mismatch = pyjwt.encode(
            {"sub": "user-b", "aud": "cid", "tid": tid, "iss": f"https://login.microsoftonline.com/{tid}/v2.0", "exp": now + 300},
            priv, algorithm="RS256", headers={"kid": "test-kid-1"},
        )
        with pytest.raises(ValueError, match="sub mismatch"):
            oauth_service.fetch_user_profile(db, ms_prov, {"id_token": ms_mismatch, "access_token": "at"})

        # Ungueltiges tid mit Traversal wird abgelehnt
        ms_bad_tid = pyjwt.encode(
            {"sub": "user-a", "aud": "cid", "tid": "../evil", "iss": "https://login.microsoftonline.com/../evil/v2.0", "exp": now + 300},
            priv, algorithm="RS256", headers={"kid": "test-kid-1"},
        )
        with pytest.raises(ValueError):
            oauth_service.fetch_user_profile(db, ms_prov, {"id_token": ms_bad_tid, "access_token": "at"})

    def test_without_jwks_userinfo_is_required_and_id_token_cannot_override_claims(self, db: Session, monkeypatch):
        import jwt as pyjwt
        oauth_service.clear_oidc_discovery_cache()
        prov = oauth_service.create_provider(
            db, slug="custom-no-jwks", name="Custom", preset="custom_oidc", enabled=True,
            client_id="cid", client_secret="sec",
            issuer=None,
            authorization_endpoint="https://idp.example.com/auth",
            token_endpoint="https://idp.example.com/token",
            userinfo_endpoint="https://idp.example.com/userinfo",
            scope=None, claims_mapping_json=None, position=0,
        )
        fake_id_tok = pyjwt.encode({"sub": "u1", "email": "victim@test.de", "email_verified": True}, "k", algorithm="HS256")

        # 1. /userinfo liefert email_verified=False -> unverified id_token darf das nicht ueberschreiben
        self._mock_http(monkeypatch, {"https://idp.example.com/userinfo": (200, {"sub": "u1", "email": "u1@test.de", "email_verified": False})})
        prof = oauth_service.fetch_user_profile(db, prov, {"id_token": fake_id_tok, "access_token": "at"})
        assert prof["email_verified"] is False
        assert prof["email"] == "u1@test.de"

        # 2. /userinfo sub-Mismatch -> harter Fehler (kein Fallback)
        self._mock_http(monkeypatch, {"https://idp.example.com/userinfo": (200, {"sub": "u2", "email": "u2@test.de"})})
        with pytest.raises(ValueError, match="sub mismatch"):
            oauth_service.fetch_user_profile(db, prov, {"id_token": fake_id_tok, "access_token": "at"})

        # 3. /userinfo Fehler -> kein Fallback auf unverified id_token
        self._mock_http(monkeypatch, {"https://idp.example.com/userinfo": (500, {})})
        with pytest.raises(ValueError):
            oauth_service.fetch_user_profile(db, prov, {"id_token": fake_id_tok, "access_token": "at"})



# ── Helpers (lokal, NICHT in conftest) ────────────────────────────────

def _make_provider(
    db: Session, *, slug: str, preset: str, enabled: bool = True
) -> OAuthProvider:
    return oauth_service.create_provider(
        db, slug=slug, name=slug, preset=preset, enabled=enabled,
        client_id="cid", client_secret="sec" if preset.startswith("custom_") else None,
        issuer=None, authorization_endpoint=None, token_endpoint=None,
        userinfo_endpoint=None, scope=None, claims_mapping_json=None, position=0,
    )


def _make_profile(subject: str, email: str | None, *, email_verified: bool) -> oauth_service.NormalizedProfile:
    return oauth_service.NormalizedProfile(
        subject=subject,
        email=email,
        email_verified=email_verified,
        username=email or subject,
        name=None,
        avatar=None,
        raw={},
    )
