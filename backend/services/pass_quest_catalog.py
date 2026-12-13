"""Zentraler Aufgabenkatalog fuer das modulare Pass-System.

Definiert einmalig Metadaten zu allen nativen Oekosystem-Aufgaben und
Betreiber-Aufgaben (Modulbindung, Kategorie, Ziel-Route, Erklaerung), damit
Pass-Service, API-Validierung und Singra KI dieselbe Quelle nutzen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class QuestTypeMeta:
    quest_type: str
    default_module: str | None
    category: str
    route_hint: str | None
    description_de: str


QUEST_TYPE_META: dict[str, QuestTypeMeta] = {
    "daily_checkin": QuestTypeMeta(
        quest_type="daily_checkin",
        default_module=None,
        category="general",
        route_hint="/paesse",
        description_de="Zaehlt automatisch, sobald sich der Spieler taeglich im Pass eincheckt.",
    ),
    "profile_update": QuestTypeMeta(
        quest_type="profile_update",
        default_module=None,
        category="general",
        route_hint="/settings?tab=profile",
        description_de="Zaehlt automatisch, wenn das eigene Profil oder ausgeruestete Kosmetik aktualisiert wird.",
    ),
    "server_start": QuestTypeMeta(
        quest_type="server_start",
        default_module="server",
        category="server",
        route_hint="/servers",
        description_de="Zaehlt automatisch beim Starten oder Neustarten eines Servers.",
    ),
    "server_command": QuestTypeMeta(
        quest_type="server_command",
        default_module="server",
        category="server",
        route_hint="/servers",
        description_de="Zaehlt automatisch, wenn ein Befehl ueber die Server-Konsole gesendet wird.",
    ),
    "backup_action": QuestTypeMeta(
        quest_type="backup_action",
        default_module="server",
        category="server",
        route_hint="/servers",
        description_de="Zaehlt automatisch beim Erstellen eines Server-Backups.",
    ),
    "mod_install": QuestTypeMeta(
        quest_type="mod_install",
        default_module="server",
        category="server",
        route_hint="/servers",
        description_de="Zaehlt automatisch beim Installieren einer Mod oder eines Modpacks.",
    ),
    "ai_chat": QuestTypeMeta(
        quest_type="ai_chat",
        default_module="ai",
        category="ai",
        route_hint="/ai",
        description_de="Zaehlt automatisch beim Senden einer Nachricht an Singra KI.",
    ),
    "ai_voice": QuestTypeMeta(
        quest_type="ai_voice",
        default_module="ai",
        category="ai",
        route_hint="/ai",
        description_de="Zaehlt automatisch bei Nutzung des Sprachmodus mit Singra.",
    ),
    "social_message": QuestTypeMeta(
        quest_type="social_message",
        default_module="social",
        category="social",
        route_hint="/chat",
        description_de="Zaehlt automatisch beim Senden einer Nachricht im Messenger.",
    ),
    "social_story": QuestTypeMeta(
        quest_type="social_story",
        default_module="social",
        category="social",
        route_hint="/chat",
        description_de="Zaehlt automatisch beim Veroeffentlichen einer 24h-Story im Messenger.",
    ),
    "social_friend": QuestTypeMeta(
        quest_type="social_friend",
        default_module="social",
        category="social",
        route_hint="/chat",
        description_de="Zaehlt automatisch beim Annehmen einer Freundschaftsanfrage.",
    ),
    "docs_action": QuestTypeMeta(
        quest_type="docs_action",
        default_module="docs",
        category="docs",
        route_hint="/dokumente",
        description_de="Zaehlt automatisch beim Erstellen oder Bearbeiten eines Maunting-Docs-Dokuments.",
    ),
    "notes_action": QuestTypeMeta(
        quest_type="notes_action",
        default_module="notes",
        category="notes",
        route_hint="/notizen",
        description_de="Zaehlt automatisch beim Erstellen einer Notiz.",
    ),
    "calendar_action": QuestTypeMeta(
        quest_type="calendar_action",
        default_module="calendar",
        category="calendar",
        route_hint="/kalender",
        description_de="Zaehlt automatisch beim Anlegen eines Kalendereintrags.",
    ),
    "team_action": QuestTypeMeta(
        quest_type="team_action",
        default_module="teams",
        category="teams",
        route_hint="/teams",
        description_de="Zaehlt automatisch beim Erstellen eines Teams oder Einladen/Beitreten.",
    ),
    "vault_check": QuestTypeMeta(
        quest_type="vault_check",
        default_module="vault",
        category="vault",
        route_hint="/vault",
        description_de="Zaehlt automatisch beim Anlegen oder Aktualisieren eines Tresor-Eintrags.",
    ),
    "shop_order": QuestTypeMeta(
        quest_type="shop_order",
        default_module="shop",
        category="shop",
        route_hint="/shop",
        description_de="Zaehlt automatisch bei einer abgeschlossenen Bestellung im Shop.",
    ),
    "link_visit": QuestTypeMeta(
        quest_type="link_visit",
        default_module=None,
        category="custom",
        route_hint=None,
        description_de="Betreiber-Aufgabe mit externem HTTPS-Link (z. B. Discord, Regeln, Umfrage). Zaehlt beim Klick.",
    ),
    "secret_code": QuestTypeMeta(
        quest_type="secret_code",
        default_module=None,
        category="custom",
        route_hint=None,
        description_de="Betreiber-Aufgabe mit geheimem Codewort (z. B. aus Stream, Event oder Discord). Zaehlt beim Einloesen.",
    ),
    "manual": QuestTypeMeta(
        quest_type="manual",
        default_module=None,
        category="custom",
        route_hint=None,
        description_de="Individuelle Aufgabe, die durch ein Teammitglied fuer den Spieler abgehakt wird.",
    ),
}

SELF_COMPLETABLE_QUEST_TYPES = frozenset({"link_visit", "secret_code"})


def get_quest_type_meta(quest_type: str) -> QuestTypeMeta | None:
    return QUEST_TYPE_META.get(quest_type)


def default_module_for_quest_type(quest_type: str) -> str | None:
    meta = QUEST_TYPE_META.get(quest_type)
    return meta.default_module if meta is not None else None


def available_quest_catalog_for_flags(
    module_flags: dict[str, bool],
    *,
    include_secret_code: bool = True,
) -> list[dict[str, Any]]:
    """Gibt alle aktuell nutzbaren Aufgabentypen passend zu den aktiven Modulen zurueck."""
    rows: list[dict[str, Any]] = []
    for meta in QUEST_TYPE_META.values():
        if not include_secret_code and meta.quest_type == "secret_code":
            continue
        if meta.default_module is not None and not module_flags.get(meta.default_module, False):
            continue
        rows.append(
            {
                "quest_type": meta.quest_type,
                "module": meta.default_module,
                "category": meta.category,
                "route_hint": meta.route_hint,
                "description": meta.description_de,
            }
        )
    return rows
