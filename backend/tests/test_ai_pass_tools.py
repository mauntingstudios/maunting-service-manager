"""Tests fuer die Singra-Pass-Planungswerkzeuge (Kontext lesen & Pass-Entwurf)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models import (
    AiActionProposal,
    AiConversation,
    CosmeticItem,
    PanelSetting,
    Pass,
    PassQuest,
    PassTier,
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
    pass_code_pool_service,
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


def test_pass_tools_require_permission_and_active_module(
    db: Session, regular_user: User, owner_user: User
) -> None:
    conv = _conversation(db, regular_user)

    # Ohne Recht wird der Nutzer abgewiesen und die Werkzeuge fehlen im Angebot.
    angeboten_ohne = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "read_pass_planning_context" not in angeboten_ohne
    assert "propose_pass_draft" not in angeboten_ohne
    assert "propose_pass_update" not in angeboten_ohne

    with pytest.raises(AiActionValidationError, match="ai.passes.manage"):
        ai_action_service.execute_read_tool(
            db, user=regular_user, tool_name="read_pass_planning_context", arguments={}
        )

    with pytest.raises(AiActionValidationError, match="AI-Aktion ist nicht erlaubt"):
        ai_proposal_service.create_proposal(
            db,
            user=regular_user,
            conversation=conv,
            tool_name="propose_pass_draft",
            arguments={
                "title": "Frühlings-Pass",
                "season_name": "Frühling",
                "rationale": "Test",
            },
            correlation_id=str(uuid4()),
        )

    # Nur passes.manage ohne ai.passes.manage reicht fuer KI-Werkzeuge NICHT aus.
    _grant_perms(db, regular_user, "passes.manage", "ai.chat.use")
    angeboten_nur_pass = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "read_pass_planning_context" not in angeboten_nur_pass
    assert "propose_pass_draft" not in angeboten_nur_pass
    assert "propose_pass_update" not in angeboten_nur_pass
    with pytest.raises(AiActionValidationError, match="ai.passes.manage"):
        ai_action_service.execute_read_tool(
            db, user=regular_user, tool_name="read_pass_planning_context", arguments={}
        )

    # Nur ai.passes.manage ohne passes.manage reicht ebenfalls NICHT aus.
    _grant_perms(db, regular_user, "ai.passes.manage", "ai.chat.use")
    angeboten_nur_ai = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "read_pass_planning_context" not in angeboten_nur_ai
    assert "propose_pass_draft" not in angeboten_nur_ai
    with pytest.raises(AiActionValidationError, match="passes.manage"):
        ai_action_service.execute_read_tool(
            db, user=regular_user, tool_name="read_pass_planning_context", arguments={}
        )

    # Erst beide Rechte zusammen (passes.manage + ai.passes.manage) schalten die Werkzeuge frei.
    _grant_perms(db, regular_user, "passes.manage", "ai.passes.manage", "ai.chat.use")
    angeboten_mit = ai_action_service.angebotene_werkzeuge(db, regular_user)
    assert "read_pass_planning_context" in angeboten_mit
    assert "propose_pass_draft" in angeboten_mit
    assert "propose_pass_update" in angeboten_mit

    # Ist das Pass-Modul deaktiviert, lehnen beide Werkzeuge ab.
    _set_panel_flag(db, "passes_enabled", "false")
    try:
        with pytest.raises(AiActionValidationError, match="Pass-Modul"):
            ai_action_service.execute_read_tool(
                db, user=owner_user, tool_name="read_pass_planning_context", arguments={}
            )
        owner_conv = _conversation(db, owner_user)
        with pytest.raises(AiActionValidationError, match="Pass-Modul"):
            ai_proposal_service.create_proposal(
                db,
                user=owner_user,
                conversation=owner_conv,
                tool_name="propose_pass_draft",
                arguments={
                    "title": "Frühlings-Pass",
                    "season_name": "Frühling",
                    "reason": "Test",
                    "expected_effect": "Pass-Entwurf",
                },
                correlation_id=str(uuid4()),
            )
    finally:
        _set_panel_flag(db, "passes_enabled", "true")


def test_read_pass_planning_context_reads_resources_memories_and_redacts(
    db: Session, owner_user: User, monkeypatch
) -> None:
    _set_panel_flag(db, "passes_enabled", "true")
    _set_panel_flag(db, "shop_enabled", "true")

    # Vorhandene Daten: Pass, Coupon, Cosmetic, CodePool (ohne Klartext-Leak), Memories.
    existing_pass = Pass(
        slug=f"prev-{uuid4().hex[:6]}",
        title="Winter-Saison",
        season_name="Winter 2026",
        status="ended",
        paid_price_cents=999,
        level_price_cents=199,
        currency="EUR",
        max_level=20,
        xp_per_level=100,
        created_by=owner_user.id,
    )
    coupon = ShopCoupon(
        code=f"WINTER{uuid4().hex[:4].upper()}",
        name="Winter-Rabatt",
        discount_type="percent",
        discount_value=15,
        currency="EUR",
        scope="all",
        active=True,
    )
    cosmetic = CosmeticItem(
        slug=f"frame-{uuid4().hex[:6]}",
        title="Eisrahmen",
        kind="avatar_frame",
        file_name="frame.png",
        static_file_name="frame.png",
        is_animated=False,
        width=256,
        height=256,
        active=True,
        created_by=owner_user.id,
    )
    db.add_all([existing_pass, coupon, cosmetic])
    db.commit()

    pool = pass_code_pool_service.create_pool(
        db,
        actor=owner_user,
        name="Partner-Keys",
        code_format_hint="PARTNER-XXXX",
    )
    pass_code_pool_service.bulk_import_codes(
        db, pool_id=pool["id"], raw_text="GEHEIM-KEY-9876\nGEHEIM-KEY-5432"
    )

    # Persoenliches und Team-Memory sowie Schwaerzung eines enthaltenen Geheimnisses.
    ai_memory_service.erinnerung_anlegen(
        db,
        user=owner_user,
        scope="user",
        titel="Pass-Feedback",
        text="Spieler wünschen sich mehr Kosmetik-Rahmen. Rückfragen an event-partner@example.org.",
    )
    team = team_service.create_team(db, user=owner_user, name="LiveOps")
    ai_memory_service.erinnerung_anlegen(
        db,
        user=owner_user,
        scope="team",
        team_id=team.id,
        titel="Community-Wunsch",
        text="Frühlings-Pass soll maximal 10 Stufen und tägliche Backups belohnen.",
    )

    orig_personal = ai_memory_service.personal_entries

    def _personal_with_legacy_secret(*args, **kwargs):
        page = orig_personal(*args, **kwargs)
        if page.eintraege:
            row, plain = page.eintraege[0]
            page.eintraege[0] = (row, f"{plain} API_KEY=topsecretvalue999")
        return page

    monkeypatch.setattr(ai_memory_service, "personal_entries", _personal_with_legacy_secret)

    ctx = ai_action_service.execute_read_tool(
        db, user=owner_user, tool_name="read_pass_planning_context", arguments={}
    )
    serialized = json.dumps(ctx, ensure_ascii=False)

    assert any(p["id"] == existing_pass.id for p in ctx["passes"])
    assert any(c["id"] == coupon.id for c in ctx["active_coupons"])
    assert any(item["id"] == cosmetic.id for item in ctx["cosmetics"])
    pool_entry = next(cp for cp in ctx["code_pools"] if cp["id"] == pool["id"])
    assert pool_entry["available_codes"] == 2
    assert pool_entry["code_format_hint"] == "PARTNER-XXXX"

    # Niemals Klartext-Codes und geschwaerzte Geheimwerte via redact_sensitive_text.
    assert "GEHEIM-KEY-" not in serialized
    assert "topsecretvalue999" not in serialized
    assert any("Kosmetik-Rahmen" in m["content"] for m in ctx["personal_memories"])
    assert any("Frühlings-Pass" in m["content"] for m in ctx["team_memories"])
    assert ctx["memories_unavailable"] is False
    assert ctx["panel_modules"]["shop_enabled"] is True
    assert ctx["panel_modules"]["notes_enabled"] is True
    assert ctx["panel_modules"]["calendar_enabled"] is True
    quest_types_in_ctx = {q["quest_type"] for q in ctx["available_quest_types"]}
    assert "social_message" in quest_types_in_ctx
    assert "notes_action" in quest_types_in_ctx
    assert "secret_code" not in quest_types_in_ctx

    # DIS-Ausfall bei Memories darf keinen 500er ausloesen.
    monkeypatch.setattr(
        ai_memory_service,
        "personal_entries",
        lambda *a, **kw: (_ for _ in ()).throw(DisSidecarError("sidecar down")),
    )
    monkeypatch.setattr(
        ai_memory_service,
        "scope_entries",
        lambda *a, **kw: (_ for _ in ()).throw(DisSidecarError("sidecar down")),
    )
    degraded = ai_action_service.execute_read_tool(
        db, user=owner_user, tool_name="read_pass_planning_context", arguments={}
    )
    assert degraded["memories_unavailable"] is True
    assert degraded["personal_memories"] == []
    assert degraded["team_memories"] == []


def test_propose_pass_draft_validates_and_enforces_strict_draft_status(
    db: Session, owner_user: User
) -> None:
    _set_panel_flag(db, "passes_enabled", "true")
    assert "propose_pass_draft" in ai_tool_registry.ALWAYS_CONFIRM_TOOLS
    assert ai_tool_registry.WERKZEUGE["propose_pass_draft"].immer_bestaetigen is True

    conv = _conversation(db, owner_user)

    cosmetic = CosmeticItem(
        slug=f"badge-{uuid4().hex[:6]}",
        title="Frühlings-Banner",
        kind="profile_banner",
        file_name="banner.png",
        static_file_name="banner.png",
        is_animated=False,
        width=600,
        height=200,
        active=True,
        created_by=owner_user.id,
    )
    coupon = ShopCoupon(
        code=f"SPRING{uuid4().hex[:4].upper()}",
        name="Frühlings-Gutschein",
        discount_type="percent",
        discount_value=10,
        currency="EUR",
        scope="all",
        active=True,
    )
    db.add_all([cosmetic, coupon])
    db.commit()
    pool = pass_code_pool_service.create_pool(db, actor=owner_user, name="Spring Keys")

    # Ungueltige Zeitraum- oder Referenzwerte werden abgewiesen.
    now = datetime.now(timezone.utc)
    with pytest.raises(AiActionValidationError, match="ends_at"):
        ai_proposal_service.create_proposal(
            db,
            user=owner_user,
            conversation=conv,
            tool_name="propose_pass_draft",
            arguments={
                "title": "Falscher Zeitraum",
                "season_name": "Frühling",
                "starts_at": (now + timedelta(days=5)).isoformat(),
                "ends_at": now.isoformat(),
                "reason": "Test",
                "expected_effect": "Pass-Entwurf",
            },
            correlation_id=str(uuid4()),
        )

    with pytest.raises(AiActionValidationError, match="Kosmetik-Artikel"):
        ai_proposal_service.create_proposal(
            db,
            user=owner_user,
            conversation=conv,
            tool_name="propose_pass_draft",
            arguments={
                "title": "Ungültige Kosmetik",
                "season_name": "Frühling",
                "tiers": [
                    {
                        "level": 1,
                        "track": "free",
                        "title": "Fehlt",
                        "reward_type": "cosmetic",
                        "cosmetic_id": 999999,
                    }
                ],
                "reason": "Test",
                "expected_effect": "Pass-Entwurf",
            },
            correlation_id=str(uuid4()),
        )

    with pytest.raises(
        AiActionValidationError,
        match=r"(Ungültiger Status|Ungueltige Argumente)",
    ):
        ai_proposal_service.create_proposal(
            db,
            user=owner_user,
            conversation=conv,
            tool_name="propose_pass_draft",
            arguments={
                "title": "Status-Trick",
                "season_name": "Frühling",
                "status": "published",
                "reason": "Test",
                "expected_effect": "Pass-Entwurf",
            },
            correlation_id=str(uuid4()),
        )

    # Deaktiviertes Modul darf per Quest nicht eingeplant werden.
    _set_panel_flag(db, "notes_enabled", "false")
    try:
        with pytest.raises(AiActionValidationError, match="deaktiviert"):
            ai_proposal_service.create_proposal(
                db,
                user=owner_user,
                conversation=conv,
                tool_name="propose_pass_draft",
                arguments={
                    "title": "Notiz-Trick",
                    "season_name": "Frühling",
                    "quests": [
                        {
                            "title": "Notiz anlegen",
                            "quest_type": "notes_action",
                            "xp_reward": 20,
                            "period": "daily",
                        }
                    ],
                    "reason": "Test",
                    "expected_effect": "Pass-Entwurf",
                },
                correlation_id=str(uuid4()),
            )
    finally:
        _set_panel_flag(db, "notes_enabled", "true")

    # Gueltiger Vorschlag mit Stufen, Sofort-Vorteilen, Quests (inkl. target_count vs max_completions_per_period).
    proposal = ai_proposal_service.create_proposal(
        db,
        user=owner_user,
        conversation=conv,
        tool_name="propose_pass_draft",
        arguments={
            "title": "Frühlings-Pass 2027",
            "season_name": "Frühling 2027",
            "chapter_name": "Aufbruch",
            "description": "Neuer Saison-Entwurf",
            "starts_at": now.isoformat(),
            "ends_at": (now + timedelta(days=30)).isoformat(),
            "paid_price_cents": 1290,
            "level_price_cents": 249,
            "currency": "EUR",
            "max_level": 25,
            "xp_per_level": 120,
            "daily_checkin_xp": 30,
            "streak_bonus_xp": 70,
            "token_name": "Blüten-Token",
            "is_featured": True,
            "instant_perks": {"vault_quota_mb": 500, "xp_multiplier": 1.25},
            "tiers": [
                {
                    "level": 1,
                    "track": "free",
                    "title": "Frühlings-Banner",
                    "reward_type": "cosmetic",
                    "cosmetic_id": cosmetic.id,
                },
                {
                    "level": 2,
                    "track": "paid",
                    "title": "Partner-Spielcode",
                    "reward_type": "code_pool",
                    "code_pool_id": pool["id"],
                },
                {
                    "level": 3,
                    "track": "free",
                    "title": "10 % Rabatt",
                    "reward_type": "coupon",
                    "coupon_id": coupon.id,
                },
            ],
            "quests": [
                {
                    "title": "Täglicher Check-in",
                    "quest_type": "daily_checkin",
                    "target_count": 1,
                    "xp_reward": 60,
                    "period": "daily",
                },
                {
                    "title": "Backup anlegen",
                    "description": "Erstelle 2 Server-Sicherungen in dieser Woche.",
                    "quest_type": "backup_action",
                    "target_count": 2,
                    "max_completions_per_period": 3,
                    "xp_reward": 100,
                    "period": "weekly",
                    "required_module": "server",
                },
            ],
            "reason": "Aus Team-Memory geplant",
            "expected_effect": "Pass-Entwurf mit 3 Stufen und 2 Quests wird erstellt",
        },
        correlation_id=str(uuid4()),
    )
    assert proposal.requires_confirmation is True

    _, token = ai_proposal_service.confirm_proposal(
        db, proposal_id=proposal.id, user=owner_user
    )
    done, exec_result = ai_proposal_service.execute_proposal(
        db, proposal_id=proposal.id, user=owner_user, confirmation_token=token
    )
    assert done.status == "succeeded"
    assert exec_result["status"] == "draft"
    assert exec_result["tiers_count"] == 3
    assert exec_result["quests_count"] == 2

    created_pass = db.query(Pass).filter(Pass.id == exec_result["pass_id"]).first()
    assert created_pass is not None
    assert created_pass.status == "draft"
    assert created_pass.max_level == 25
    assert created_pass.daily_checkin_xp == 30
    assert created_pass.streak_bonus_xp == 70
    assert created_pass.is_featured is True
    assert json.loads(created_pass.instant_perks_json or "{}") == {
        "vault_quota_mb": 500,
        "xp_multiplier": 1.25,
    }
    assert db.query(PassTier).filter(PassTier.pass_id == created_pass.id).count() == 3
    quests_db = (
        db.query(PassQuest)
        .filter(PassQuest.pass_id == created_pass.id)
        .order_by(PassQuest.id.asc())
        .all()
    )
    assert len(quests_db) == 2
    assert quests_db[1].target_count == 2
    assert quests_db[1].max_completions_per_period == 3
    assert quests_db[1].description == "Erstelle 2 Server-Sicherungen in dieser Woche."

    # Endloser Pass (ohne ends_at), expliziter status='active' nach Bestaetigung und 120 Aufgaben.
    quests_120 = [
        {
            "title": f"Aufgabe #{i + 1}",
            "quest_type": "social_message" if i % 2 == 0 else "server_command",
            "target_count": (i % 5) + 1,
            "xp_reward": 25 + (i % 4) * 10,
            "period": "daily" if i % 3 == 0 else ("weekly" if i % 3 == 1 else "season"),
        }
        for i in range(120)
    ]
    endless_prop = ai_proposal_service.create_proposal(
        db,
        user=owner_user,
        conversation=conv,
        tool_name="propose_pass_draft",
        arguments={
            "title": "Dauer-Pass Community",
            "season_name": "Immergruen",
            "status": "active",
            "paid_price_cents": 0,
            "max_level": 100,
            "xp_per_level": 150,
            "quests": quests_120,
            "reason": "120 Oekosystem-Aufgaben ohne Enddatum",
            "expected_effect": "Aktiver Endlos-Pass mit 120 Aufgaben",
        },
        correlation_id=str(uuid4()),
    )
    _, endless_tok = ai_proposal_service.confirm_proposal(
        db, proposal_id=endless_prop.id, user=owner_user
    )
    endless_done, endless_res = ai_proposal_service.execute_proposal(
        db, proposal_id=endless_prop.id, user=owner_user, confirmation_token=endless_tok
    )
    assert endless_done.status == "succeeded"
    assert endless_res["status"] == "active"
    assert endless_res["quests_count"] == 120
    endless_pass = db.query(Pass).filter(Pass.id == endless_res["pass_id"]).first()
    assert endless_pass is not None
    assert endless_pass.ends_at is None
    assert endless_pass.status == "active"
    assert db.query(PassQuest).filter(PassQuest.pass_id == endless_pass.id).count() == 120

    # propose_pass_update erweitert bestehenden Pass um Preis-Update + neue Aufgaben.
    update_prop = ai_proposal_service.create_proposal(
        db,
        user=owner_user,
        conversation=conv,
        tool_name="propose_pass_update",
        arguments={
            "pass_id": created_pass.id,
            "status": "active",
            "paid_price_cents": 1490,
            "add_quests": [
                {
                    "title": "Discord-Link besuchen",
                    "quest_type": "link_visit",
                    "xp_reward": 50,
                    "period": "season",
                    "action_url": "https://discord.example.org/join",
                    "action_label": "Discord oeffnen",
                }
            ],
            "reason": "Pass veroeffentlichen und Link-Aufgabe ergaenzen",
            "expected_effect": "Pass aktiv und +1 Aufgabe",
        },
        correlation_id=str(uuid4()),
    )
    assert update_prop.requires_confirmation is True
    _, upd_tok = ai_proposal_service.confirm_proposal(
        db, proposal_id=update_prop.id, user=owner_user
    )
    upd_done, upd_res = ai_proposal_service.execute_proposal(
        db, proposal_id=update_prop.id, user=owner_user, confirmation_token=upd_tok
    )
    assert upd_done.status == "succeeded"
    assert upd_res["status"] == "active"
    assert upd_res["added_quests_count"] == 1
    db.refresh(created_pass)
    assert created_pass.paid_price_cents == 1490
    assert db.query(PassQuest).filter(PassQuest.pass_id == created_pass.id).count() == 3
