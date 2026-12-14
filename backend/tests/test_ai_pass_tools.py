"""Tests fuer die Singra-Pass-Planungswerkzeuge (Konto-Abo-Stufen lesen & vorschlagen)."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    AiActionProposal,
    AiConversation,
    PassPlan,
    Role,
    RolePermission,
    ShopCoupon,
    User,
)
from services import (
    ai_action_service,
    ai_memory_service,
    ai_proposal_service,
    ai_tool_registry,
    pass_entitlement_service,
    role_service,
    team_service,
)
from services.ai_action_errors import AiActionValidationError
from services.dis_client import DisSidecarError
from services.panel_settings_service import PanelSettingsService


def _conversation(db: Session, user: User) -> AiConversation:
    conv = AiConversation(
        id=str(uuid4()), user_id=user.id, server_id=None, title="Pass Planung"
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def _grant_perms(db: Session, user: User, *perms: str) -> None:
    role = Role(name=f"pass-ai-{uuid4().hex[:6]}", is_system=False)
    db.add(role)
    db.flush()
    for key in perms:
        db.add(RolePermission(role_id=role.id, permission_key=key))
    db.commit()
    role_service.set_user_roles(db, user, [role.id])


def _set_panel_flag(db: Session, key: str, value: str) -> None:
    PanelSettingsService.set(key, value, db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()


def test_pass_tools_require_dual_permission_and_active_module(
    db: Session, regular_user: User, owner_user: User
) -> None:
    conv = _conversation(db, regular_user)

    angeboten_ohne = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "read_pass_planning_context" not in angeboten_ohne
    assert "propose_pass_plan_upsert" not in angeboten_ohne

    with pytest.raises(AiActionValidationError, match="ai.passes.manage"):
        ai_action_service.execute_read_tool(
            db, user=regular_user, tool_name="read_pass_planning_context", arguments={}
        )

    with pytest.raises(AiActionValidationError, match="AI-Aktion ist nicht erlaubt"):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_pass_plan_upsert",
            arguments={"name": "Creator", "monthly_price_cents": 1999, "reason": "Test", "expected_effect": "Test"},
            correlation_id=str(uuid4()),
        )

    # Nur passes.manage ohne ai.passes.manage reicht NICHT.
    _grant_perms(db, regular_user, "passes.manage", "ai.chat.use")
    angeboten_nur_pass = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "read_pass_planning_context" not in angeboten_nur_pass
    assert "propose_pass_plan_upsert" not in angeboten_nur_pass

    # Nur ai.passes.manage ohne passes.manage reicht ebenfalls NICHT.
    _grant_perms(db, regular_user, "ai.passes.manage", "ai.chat.use")
    angeboten_nur_ai = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "read_pass_planning_context" not in angeboten_nur_ai
    assert "propose_pass_plan_upsert" not in angeboten_nur_ai

    # Beide Rechte -> Werkzeuge sichtbar.
    _grant_perms(db, regular_user, "passes.manage", "ai.passes.manage", "ai.chat.use")
    angeboten_mit = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "read_pass_planning_context" in angeboten_mit
    assert "propose_pass_plan_upsert" in angeboten_mit

    # Deaktiviertes Pass-Modul blockiert auch den Owner (fail-closed).
    _set_panel_flag(db, "passes_enabled", "false")
    try:
        owner_conv = _conversation(db, owner_user)
        with pytest.raises(AiActionValidationError, match="deaktiviert"):
            ai_action_service.execute_read_tool(
                db, user=owner_user, tool_name="read_pass_planning_context", arguments={}
            )
        with pytest.raises(AiActionValidationError, match="deaktiviert"):
            ai_proposal_service.create_proposal(
                db,
                user=owner_user,
                conversation=owner_conv,
                tool_name="propose_pass_plan_upsert",
                arguments={"name": "Studio", "monthly_price_cents": 2499, "reason": "Test", "expected_effect": "Test"},
                correlation_id=str(uuid4()),
            )
    finally:
        _set_panel_flag(db, "passes_enabled", "true")


def test_read_pass_planning_context_reads_plans_coupons_and_memories(
    db: Session, owner_user: User, regular_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_panel_flag(db, "vault_enabled", "false")
    _set_panel_flag(db, "shop_enabled", "true")
    _set_panel_flag(db, "brand_name", "CloudForge")

    try:
        team = team_service.create_team(db, user=owner_user, name="PassOps Team")
        coupon = ShopCoupon(
            code="PASS20",
            name="20% Pass Rabatt",
            discount_type="percent",
            discount_value=20,
            currency="EUR",
            scope="all",
            active=True,
        )
        db.add(coupon)
        db.commit()

        class _MemRow:
            def __init__(self, scope: str, titel: str | None) -> None:
                self.scope = scope
                self.titel = titel

        class _Page:
            def __init__(self, eintraege):
                self.eintraege = eintraege

        monkeypatch.setattr(
            ai_memory_service,
            "personal_entries",
            lambda _db, _u, offset=0, status="aktiv": _Page(
                [(_MemRow("personal", "Strategie"), "Preise gestaffelt nach Speicher.")]
            ),
        )
        monkeypatch.setattr(
            ai_memory_service,
            "scope_entries",
            lambda _db, _u, scope, _sid, tid, offset=0, status="aktiv": _Page(
                [(_MemRow("team", "Zielgruppe"), f"Team {tid} fokus auf Lifetime-Slots")]
            ),
        )

        ctx = ai_action_service.execute_read_tool(
            db, user=owner_user, tool_name="read_pass_planning_context", arguments={}
        )
        assert ctx["brand_name"] == "CloudForge Pass"
        assert ctx["active_modules"]["vault"] is False
        slugs = [p["slug"] for p in ctx["plans"]]
        assert slugs == ["free", "plus", "pro", "max"]
        assert any(c["code"] == "PASS20" for c in ctx["active_coupons"])
        assert ctx["memories_unavailable"] is False
        assert len(ctx["personal_memories"]) == 1
        assert len(ctx["team_memories"]) == 1

        # DIS-Ausfall setzt memories_unavailable=True ohne Crash
        def _dis_down(*_a, **_kw):
            raise DisSidecarError("offline")

        monkeypatch.setattr(ai_memory_service, "personal_entries", _dis_down)
        monkeypatch.setattr(ai_memory_service, "scope_entries", _dis_down)
        ctx_degraded = ai_action_service.execute_read_tool(
            db, user=owner_user, tool_name="read_pass_planning_context", arguments={}
        )
        assert ctx_degraded["memories_unavailable"] is True
        assert ctx_degraded["personal_memories"] == []
        assert ctx_degraded["team_memories"] == []
        assert team.id > 0
    finally:
        _set_panel_flag(db, "vault_enabled", "true")
        _set_panel_flag(db, "brand_name", "")


def test_propose_pass_plan_upsert_validates_creates_and_updates(
    db: Session, owner_user: User
) -> None:
    conv = _conversation(db, owner_user)

    assert "propose_pass_plan_upsert" in ai_tool_registry.ALWAYS_CONFIRM_TOOLS
    assert ai_tool_registry.WERKZEUGE["propose_pass_plan_upsert"].immer_bestaetigen is True

    # Negativ: Neue Stufe ohne Namen
    with pytest.raises(AiActionValidationError, match="name"):
        ai_proposal_service.create_proposal(
            db,
            user=owner_user,
            conversation=conv,
            tool_name="propose_pass_plan_upsert",
            arguments={"monthly_price_cents": 1999, "reason": "Fehlendes Feld", "expected_effect": "Fehlendes Feld"},
            correlation_id=str(uuid4()),
        )

    # Negativ: nicht existierende plan_id
    with pytest.raises(AiActionValidationError, match="existiert nicht"):
        ai_proposal_service.create_proposal(
            db,
            user=owner_user,
            conversation=conv,
            tool_name="propose_pass_plan_upsert",
            arguments={"plan_id": 999999, "name": "Ghost", "reason": "Test", "expected_effect": "Test"},
            correlation_id=str(uuid4()),
        )

    # Positiv 1: Neue Stufe anlegen (Studio) & bestätigen
    proposal = ai_proposal_service.create_proposal(
        db,
        user=owner_user,
        conversation=conv,
        tool_name="propose_pass_plan_upsert",
        arguments={
            "slug": "studio",
            "name": "Studio",
            "tagline": "Für Teams & Agenturen",
            "monthly_price_cents": 2499,
            "yearly_price_cents": 24900,
            "vault_quota_mb": 51200,
            "max_backups_per_server": 30,
            "auto_backups_enabled": True,
            "max_active_lifetime_servers": 15,
            "can_upload_custom_cosmetics": True,
            "max_custom_cosmetics": 25,
            "can_use_animated_cosmetics": True,
            "includes_catalog_cosmetics": True,
            "profile_badge_text": "STUDIO",
            "reason": "Neue Top-Stufe für Agentur-Teams",
            "expected_effect": "Legt Tarif Studio an",
        },
        correlation_id=str(uuid4()),
    )
    assert isinstance(proposal, AiActionProposal)
    assert proposal.status == "proposed"
    assert "Studio" in proposal.preview_json
    assert db.query(PassPlan).filter(PassPlan.slug == "studio").first() is None

    confirmed, token = ai_proposal_service.confirm_proposal(
        db, proposal_id=proposal.id, user=owner_user
    )
    assert confirmed.status == "confirmed"
    executed, res = ai_proposal_service.execute_proposal(
        db, proposal_id=proposal.id, user=owner_user, confirmation_token=token
    )
    assert executed.status == "succeeded", res
    studio = db.query(PassPlan).filter(PassPlan.slug == "studio").first()
    assert studio is not None
    assert studio.monthly_price_cents == 2499
    assert studio.max_active_lifetime_servers == 15
    assert studio.profile_badge_text == "STUDIO"

    # Positiv 2: Bestehende Stufe per slug aktualisieren
    upd_prop = ai_proposal_service.create_proposal(
        db,
        user=owner_user,
        conversation=conv,
        tool_name="propose_pass_plan_upsert",
        arguments={
            "slug": "studio",
            "monthly_price_cents": 2999,
            "max_active_lifetime_servers": 25,
            "reason": "Kapazität und Preis anheben",
            "expected_effect": "Aktualisiert Tarif Studio",
        },
        correlation_id=str(uuid4()),
    )
    confirmed_upd, token_upd = ai_proposal_service.confirm_proposal(
        db, proposal_id=upd_prop.id, user=owner_user
    )
    assert confirmed_upd.status == "confirmed"
    executed_upd, res_upd = ai_proposal_service.execute_proposal(
        db, proposal_id=upd_prop.id, user=owner_user, confirmation_token=token_upd
    )
    assert executed_upd.status == "succeeded", res_upd
    db.refresh(studio)
    assert studio.monthly_price_cents == 2999
    assert studio.max_active_lifetime_servers == 25
