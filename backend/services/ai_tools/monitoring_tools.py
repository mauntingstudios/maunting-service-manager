"""KI-Werkzeuge fuer das Monitoring-Modul (Betreiber- und Kundenbereich).

Jedes Werkzeug verlangt ``ai.monitoring.manage`` UND das jeweilige
Benutzerrecht (``monitoring.operator.manage``, ``monitoring.status_page.manage``
oder ``server.monitoring.manage``). Schreibende Werkzeuge verlangen immer eine
menschliche Bestaetigung (``immer_bestaetigen=True``) und fuehren dieselben
Service-Funktionen wie die REST-Endpunkte aus.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from models import (
    MonitoringAlertChannel,
    MonitoringAlertDelivery,
    MonitoringStatusIncident,
    MonitoringStatusPage,
    MonitoringTarget,
    Server,
    User,
)
from services import (
    monitoring_alert_channel_service,
    monitoring_quota_service,
    monitoring_status_incident_service,
    monitoring_target_service,
    permission_service,
    status_page_service,
)
from services.ai_action_errors import AiActionValidationError
from services.ai_redaction import redact_sensitive_text
from services.ai_tool_spec import spaet, spaet_vorschlag, werkzeug
from services.ai_tools.base import (
    _RATIONALE_REQUIRED,
    _RATIONALE_SCHEMA,
    _function,
    _visible_servers,
)
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
    passes_enabled,
)

_MAX_INCIDENTS = 30
_MAX_TARGETS = 100
_MAX_CHANNELS = 50
_MAX_DELIVERIES = 20

_SECTIONS = ("all", "status_page", "incidents", "targets", "alert_channels", "alert_deliveries")


def _status_page_snapshot(
    db: Session, user: User, *, scope: str
) -> dict[str, Any]:
    if scope == "operator":
        page = (
            db.query(MonitoringStatusPage)
            .filter(MonitoringStatusPage.scope == "operator")
            .first()
        )
        if page is None:
            page = MonitoringStatusPage(scope="operator", owner_user_id=None, published=True)
        return status_page_service.page_admin_payload(db, page, user=user)
    page = (
        db.query(MonitoringStatusPage)
        .filter(
            MonitoringStatusPage.scope == "customer",
            MonitoringStatusPage.owner_user_id == user.id,
        )
        .first()
    )
    if page is None:
        page = MonitoringStatusPage(
            scope="customer",
            owner_user_id=user.id,
            slug=status_page_service._slugify_username(user.username, user.id),
            published=False,
        )
    return status_page_service.page_admin_payload(db, page, user=user)


def _redact_incident(item: dict[str, Any]) -> dict[str, Any]:
    item = dict(item)
    item["title"] = redact_sensitive_text(str(item.get("title") or ""))[:160]
    item["summary"] = redact_sensitive_text(str(item.get("summary") or ""))[:500]
    item["updates"] = [
        {
            **u,
            "message": redact_sensitive_text(str(u.get("message") or ""))[:500],
        }
        for u in (item.get("updates") or [])[:10]
    ]
    return item


def _redact_target(item: dict[str, Any]) -> dict[str, Any]:
    item = dict(item)
    item["name"] = redact_sensitive_text(str(item.get("name") or ""))[:120]
    return item


def _redact_channel(item: dict[str, Any]) -> dict[str, Any]:
    item = dict(item)
    if item.get("label"):
        item["label"] = redact_sensitive_text(str(item["label"]))[:120]
    return item


def lies_monitoring_uebersicht(
    db: Session,
    *,
    user: User,
    arguments: dict,
    lauf: dict | None = None,
    tool_name: str = "read_monitoring_overview",
) -> dict[str, Any]:
    if not permission_service.has_global_permission(db, user, "ai.monitoring.manage"):
        raise AiActionValidationError("Monitoring-Einsicht erfordert ai.monitoring.manage")
    unknown = sorted(
        set(arguments) - {"scope", "section", "server_id", "include_resolved_incidents"}
    )
    if unknown:
        raise AiActionValidationError(f"Ungueltige Argumente: {', '.join(unknown)}")

    op_on = monitoring_operator_enabled(db=db)
    cust_on = monitoring_customer_enabled(db=db)
    has_op = permission_service.has_global_permission(db, user, "monitoring.operator.manage")
    has_cust_page = permission_service.has_global_permission(
        db, user, "monitoring.status_page.manage"
    )
    has_cust_srv = permission_service.has_permission_anywhere(
        db, user, "server.monitoring.manage"
    )

    if not (has_op or has_cust_page or has_cust_srv):
        raise AiActionValidationError("Monitoring-Einsicht ist nicht erlaubt")

    req_scope = str(arguments.get("scope") or "").strip().lower() or None
    if req_scope is not None and req_scope not in ("operator", "customer"):
        raise AiActionValidationError("'scope' muss 'operator' oder 'customer' sein")
    section = str(arguments.get("section") or "all").strip().lower()
    if section not in _SECTIONS:
        raise AiActionValidationError(f"'section' muss einer von {', '.join(_SECTIONS)} sein")
    include_resolved = bool(arguments.get("include_resolved_incidents", False))
    req_server_id = arguments.get("server_id")
    if req_server_id is not None:
        if isinstance(req_server_id, str) and req_server_id.strip().isdigit():
            req_server_id = int(req_server_id.strip())
        if isinstance(req_server_id, bool) or not isinstance(req_server_id, int) or req_server_id < 1:
            raise AiActionValidationError("'server_id' ist ungueltig")
        if req_scope == "operator":
            raise AiActionValidationError("'server_id' ist nur fuer scope=customer zulaessig")
        # Exakt dasselbe Recht wie die REST-Endpunkte in routers/monitoring.py
        # (kein zusaetzliches server.view erzwingen).
        if not permission_service.has_server_permission(
            db, user, req_server_id, "server.monitoring.manage"
        ):
            raise AiActionValidationError("Monitoring-Einsicht fuer diesen Server ist nicht erlaubt")
        if db.get(Server, req_server_id) is None:
            raise AiActionValidationError("Server nicht gefunden")

    if req_scope == "operator":
        if not has_op:
            raise AiActionValidationError("Betreiber-Monitoring ist nicht erlaubt")
        if not op_on:
            raise AiActionValidationError("Betreiber-Monitoring ist deaktiviert")
    elif req_scope == "customer":
        if not (has_cust_page or has_cust_srv):
            raise AiActionValidationError("Kunden-Monitoring ist nicht erlaubt")
        if not cust_on:
            raise AiActionValidationError("Kunden-Monitoring ist deaktiviert")
        if section in ("status_page", "incidents", "alert_channels", "alert_deliveries") and not has_cust_page:
            raise AiActionValidationError("Statusseiten- und Alarm-Einsicht ist nicht erlaubt")
        if section == "targets" and not has_cust_srv:
            raise AiActionValidationError("Pruefziel-Einsicht fuer Server ist nicht erlaubt")

    want_op = (req_scope in (None, "operator")) and op_on and has_op
    want_cust = (req_scope in (None, "customer")) and cust_on and (has_cust_page or has_cust_srv)
    if not want_op and not want_cust:
        raise AiActionValidationError("Monitoring ist fuer deine Berechtigungen derzeit deaktiviert")

    def _want(part: str) -> bool:
        return section in ("all", part)

    result: dict[str, Any] = {
        "monitoring_operator_enabled": op_on,
        "monitoring_customer_enabled": cust_on,
        "passes_enabled": passes_enabled(db=db),
        "quota": monitoring_quota_service.resolve(db, user).as_dict(),
    }

    if want_op:
        op_data: dict[str, Any] = {}
        if _want("status_page"):
            op_data["status_page"] = _status_page_snapshot(db, user, scope="operator")
        if _want("incidents"):
            q = db.query(MonitoringStatusIncident).filter(
                MonitoringStatusIncident.scope == "operator"
            )
            if not include_resolved:
                q = q.filter(MonitoringStatusIncident.status != "resolved")
            rows = (
                q.order_by(
                    MonitoringStatusIncident.started_at.desc(),
                    MonitoringStatusIncident.id.desc(),
                )
                .limit(_MAX_INCIDENTS)
                .all()
            )
            op_data["incidents"] = [
                _redact_incident(monitoring_status_incident_service.incident_to_dict(db, r))
                for r in rows
            ]
        if _want("targets"):
            t_rows = (
                db.query(MonitoringTarget)
                .filter(MonitoringTarget.scope == "operator")
                .order_by(MonitoringTarget.id.asc())
                .limit(_MAX_TARGETS)
                .all()
            )
            op_data["targets"] = [
                _redact_target(monitoring_target_service.target_to_dict(t)) for t in t_rows
            ]
        if _want("alert_channels"):
            c_rows = (
                db.query(MonitoringAlertChannel)
                .filter(
                    MonitoringAlertChannel.scope == "operator",
                    MonitoringAlertChannel.owner_user_id.is_(None),
                )
                .order_by(MonitoringAlertChannel.id.asc())
                .limit(_MAX_CHANNELS)
                .all()
            )
            op_data["alert_channels"] = [
                _redact_channel(monitoring_alert_channel_service.channel_to_dict(c))
                for c in c_rows
            ]
        if section == "alert_deliveries":
            d_rows = (
                db.query(MonitoringAlertDelivery)
                .filter(
                    MonitoringAlertDelivery.scope == "operator",
                    MonitoringAlertDelivery.owner_user_id.is_(None),
                )
                .order_by(
                    MonitoringAlertDelivery.created_at.desc(),
                    MonitoringAlertDelivery.id.desc(),
                )
                .limit(_MAX_DELIVERIES)
                .all()
            )
            op_data["alert_deliveries"] = [
                monitoring_alert_channel_service.delivery_to_dict(d) for d in d_rows
            ]
        result["operator"] = op_data

    if want_cust:
        cust_data: dict[str, Any] = {}
        if has_cust_page:
            if _want("status_page"):
                cust_data["status_page"] = _status_page_snapshot(db, user, scope="customer")
            if _want("incidents"):
                q = db.query(MonitoringStatusIncident).filter(
                    MonitoringStatusIncident.scope == "customer",
                    MonitoringStatusIncident.owner_user_id == user.id,
                )
                if not include_resolved:
                    q = q.filter(MonitoringStatusIncident.status != "resolved")
                rows = (
                    q.order_by(
                        MonitoringStatusIncident.started_at.desc(),
                        MonitoringStatusIncident.id.desc(),
                    )
                    .limit(_MAX_INCIDENTS)
                    .all()
                )
                cust_data["incidents"] = [
                    _redact_incident(monitoring_status_incident_service.incident_to_dict(db, r))
                    for r in rows
                ]
            if _want("alert_channels"):
                c_rows = (
                    db.query(MonitoringAlertChannel)
                    .filter(
                        MonitoringAlertChannel.scope == "customer",
                        MonitoringAlertChannel.owner_user_id == user.id,
                    )
                    .order_by(MonitoringAlertChannel.id.asc())
                    .limit(_MAX_CHANNELS)
                    .all()
                )
                cust_data["alert_channels"] = [
                    _redact_channel(monitoring_alert_channel_service.channel_to_dict(c))
                    for c in c_rows
                ]
            if section == "alert_deliveries":
                d_rows = (
                    db.query(MonitoringAlertDelivery)
                    .filter(
                        MonitoringAlertDelivery.scope == "customer",
                        MonitoringAlertDelivery.owner_user_id == user.id,
                    )
                    .order_by(
                        MonitoringAlertDelivery.created_at.desc(),
                        MonitoringAlertDelivery.id.desc(),
                    )
                    .limit(_MAX_DELIVERIES)
                    .all()
                )
                cust_data["alert_deliveries"] = [
                    monitoring_alert_channel_service.delivery_to_dict(d) for d in d_rows
                ]
        if has_cust_srv and _want("targets"):
            if req_server_id is not None:
                allowed_server_ids = [req_server_id]
            else:
                # Gebuendelter Pfad ueber `_visible_servers` + `MAX_LISTED_SERVERS`
                # (kein N+1; prueft exakt `server.monitoring.manage`).
                allowed_server_ids = [
                    s.id
                    for s in _visible_servers(
                        db, user, permission_key="server.monitoring.manage"
                    )
                ]
            if allowed_server_ids:
                t_rows = (
                    db.query(MonitoringTarget)
                    .filter(
                        MonitoringTarget.scope == "customer",
                        MonitoringTarget.server_id.in_(allowed_server_ids),
                    )
                    .order_by(MonitoringTarget.id.asc())
                    .limit(_MAX_TARGETS)
                    .all()
                )
            else:
                t_rows = []
            cust_data["targets"] = [
                _redact_target(monitoring_target_service.target_to_dict(t)) for t in t_rows
            ]
        result["customer"] = cust_data

    return result


# ── Werkzeug-Schemas ────────────────────────────────────────────────────────

_READ_MONITORING_OVERVIEW = _function(
    "read_monitoring_overview",
    "Liest Monitoring-Zustand (Betreiber und/oder Kunde je nach Recht): Statusseite, "
    "Vorfälle, Prüfziele, Alarmkanäle, Zustellprotokoll und Kontingent. "
    "Für Wartungsfenster read_maintenance_windows nutzen.",
    {
        "scope": {"type": "string", "enum": ["operator", "customer"]},
        "section": {
            "type": "string",
            "enum": list(_SECTIONS),
            "description": "Teilbereich (Standard: all).",
        },
        "server_id": {"type": "integer", "minimum": 1},
        "include_resolved_incidents": {"type": "boolean"},
    },
    [],
)

_PROPOSE_MONITORING_STATUS_PAGE = _function(
    "propose_monitoring_status_page",
    "Ändert Betreiber- oder Kunden-Statusseite (Titel, Beschreibung, Veröffentlichung, "
    "Alarmschwellen) oder verwaltet deren eigene Domain (set_domain, verify_domain, remove_domain). "
    "Immer mit Bestätigung.",
    {
        "action": {
            "type": "string",
            "enum": ["update", "set_domain", "verify_domain", "remove_domain"],
        },
        "scope": {"type": "string", "enum": ["operator", "customer"]},
        "title": {"type": ["string", "null"], "maxLength": 160},
        "description": {"type": ["string", "null"], "maxLength": 500},
        "published": {"type": "boolean"},
        "alert_failure_threshold": {"type": ["integer", "null"], "minimum": 1, "maximum": 100},
        "alert_recovery_threshold": {"type": ["integer", "null"], "minimum": 1, "maximum": 100},
        "alert_cooldown_seconds": {"type": ["integer", "null"], "minimum": 0, "maximum": 86400},
        "domain": {"type": ["string", "null"], "maxLength": 253},
        **_RATIONALE_SCHEMA,
    },
    ["scope", *_RATIONALE_REQUIRED],
)

_PROPOSE_MONITORING_INCIDENT = _function(
    "propose_monitoring_incident",
    "Legt einen manuellen Statusvorfall an (action=create), ergänzt ein Update / "
    "setzt den Status bis resolved (action=update) oder löscht einen Statusvorfall "
    "samt Timeline dauerhaft (action=delete) für Betreiber oder Kunde. "
    "Immer mit Bestätigung.",
    {
        "action": {"type": "string", "enum": ["create", "update", "delete"]},
        "scope": {"type": "string", "enum": ["operator", "customer"]},
        "incident_id": {"type": "integer", "minimum": 1},
        "title": {"type": "string", "maxLength": 160},
        "summary": {"type": ["string", "null"], "maxLength": 1000},
        "impact": {"type": "string", "enum": ["none", "minor", "major", "critical"]},
        "status": {
            "type": "string",
            "enum": ["investigating", "identified", "monitoring", "resolved"],
        },
        "message": {"type": ["string", "null"], "maxLength": 1000},
        "started_at": {"type": ["string", "null"], "maxLength": 40},
        **_RATIONALE_SCHEMA,
    },
    ["action", *_RATIONALE_REQUIRED],
)

_PROPOSE_MONITORING_TARGET = _function(
    "propose_monitoring_target",
    "Legt ein Monitoring-Prüfziel an, ändert oder löscht es: freie Betreiber-Ziele "
    "(scope=operator, http/tcp) oder Kunden-Serverziele (scope=customer, server_id Pflicht). "
    "Immer mit Bestätigung.",
    {
        "action": {"type": "string", "enum": ["create", "update", "delete"]},
        "scope": {"type": "string", "enum": ["operator", "customer"]},
        "server_id": {"type": "integer", "minimum": 1},
        "target_id": {"type": "integer", "minimum": 1},
        "name": {"type": "string", "maxLength": 120},
        "probe_type": {
            "type": "string",
            "enum": [
                "http",
                "tcp",
                "udp_mapping",
                "process",
                "minecraft_status",
                "minecraft_query",
                "source_query",
            ],
        },
        "target_url": {"type": ["string", "null"], "maxLength": 1024},
        "target_address": {
            "type": ["string", "null"],
            "maxLength": 255,
            "description": "Ziel-Domain oder IP-Adresse für TCP-/DNS-/PING-Ziele.",
        },
        "target_port": {"type": ["integer", "null"], "minimum": 1, "maximum": 65535},
        "check_interval_seconds": {"type": ["integer", "null"], "minimum": 1, "maximum": 86400},
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 300},
        "enabled": {"type": "boolean"},
        "public_visible": {"type": "boolean"},
        "alert_failure_threshold": {"type": ["integer", "null"], "minimum": 1, "maximum": 100},
        "alert_recovery_threshold": {"type": ["integer", "null"], "minimum": 1, "maximum": 100},
        "alert_cooldown_seconds": {"type": ["integer", "null"], "minimum": 0, "maximum": 86400},
        **_RATIONALE_SCHEMA,
    },
    ["action", "scope", *_RATIONALE_REQUIRED],
)

_PROPOSE_MONITORING_ALERT_CHANNEL = _function(
    "propose_monitoring_alert_channel",
    "Richtet einen Monitoring-Alarmkanal (email oder discord_webhook) ein, ändert, "
    "löscht oder testet ihn für Betreiber oder Kunde. Immer mit Bestätigung.",
    {
        "action": {"type": "string", "enum": ["create", "update", "delete", "test"]},
        "scope": {"type": "string", "enum": ["operator", "customer"]},
        "channel_id": {"type": "integer", "minimum": 1},
        "channel_type": {"type": "string", "enum": ["email", "discord_webhook"]},
        "label": {"type": ["string", "null"], "maxLength": 120},
        "email_address": {"type": ["string", "null"], "maxLength": 254},
        "webhook_url": {"type": ["string", "null"], "maxLength": 512},
        "enabled": {"type": "boolean"},
        **_RATIONALE_SCHEMA,
    },
    ["action", *_RATIONALE_REQUIRED],
)

DEFINITIONEN = [
    _READ_MONITORING_OVERVIEW,
    _PROPOSE_MONITORING_STATUS_PAGE,
    _PROPOSE_MONITORING_INCIDENT,
    _PROPOSE_MONITORING_TARGET,
    _PROPOSE_MONITORING_ALERT_CHANNEL,
]

werkzeug(
    _READ_MONITORING_OVERVIEW,
    art="global_read",
    gruppe="monitoring",
    angebot=(
        "ai.monitoring.manage",
        "monitoring.operator.manage",
        "monitoring.status_page.manage",
        "server.monitoring.manage",
    ),
    hinweis="Liest Monitoring-Statusseite, Vorfälle, Prüfziele und Alarmkanäle.",
    global_handler=lies_monitoring_uebersicht,
)
werkzeug(
    _PROPOSE_MONITORING_STATUS_PAGE,
    art="global_write",
    gruppe="monitoring",
    recht="ai.monitoring.manage",
    recht_global=True,
    immer_bestaetigen=True,
    angebot=("ai.monitoring.manage", "monitoring.operator.manage", "monitoring.status_page.manage"),
    hinweis="Ändert Einstellungen oder Domain einer Statusseite nach Bestätigung.",
    vorschlag=spaet_vorschlag(
        "services.ai_proposals.monitoring_proposals.propose_monitoring_status_page_payload"
    ),
    ausfuehren=spaet(
        "services.ai_proposals.monitoring_proposals.ausfuehren_monitoring_status_page"
    ),
)
werkzeug(
    _PROPOSE_MONITORING_INCIDENT,
    art="global_write",
    gruppe="monitoring",
    recht="ai.monitoring.manage",
    recht_global=True,
    immer_bestaetigen=True,
    angebot=("ai.monitoring.manage", "monitoring.operator.manage", "monitoring.status_page.manage"),
    hinweis="Legt einen Monitoring-Vorfall an, aktualisiert, löst oder löscht ihn nach Bestätigung.",
    vorschlag=spaet_vorschlag(
        "services.ai_proposals.monitoring_proposals.propose_monitoring_incident_payload"
    ),
    ausfuehren=spaet(
        "services.ai_proposals.monitoring_proposals.ausfuehren_monitoring_incident"
    ),
)
werkzeug(
    _PROPOSE_MONITORING_TARGET,
    art="global_write",
    gruppe="monitoring",
    recht="ai.monitoring.manage",
    recht_global=True,
    immer_bestaetigen=True,
    angebot=("ai.monitoring.manage", "monitoring.operator.manage", "server.monitoring.manage"),
    hinweis="Legt ein Monitoring-Prüfziel an, ändert oder löscht es nach Bestätigung.",
    vorschlag=spaet_vorschlag(
        "services.ai_proposals.monitoring_proposals.propose_monitoring_target_payload"
    ),
    ausfuehren=spaet(
        "services.ai_proposals.monitoring_proposals.ausfuehren_monitoring_target"
    ),
)
werkzeug(
    _PROPOSE_MONITORING_ALERT_CHANNEL,
    art="global_write",
    gruppe="monitoring",
    recht="ai.monitoring.manage",
    recht_global=True,
    immer_bestaetigen=True,
    angebot=("ai.monitoring.manage", "monitoring.operator.manage", "monitoring.status_page.manage"),
    hinweis="Richtet einen Monitoring-Alarmkanal ein, ändert, löscht oder testet ihn nach Bestätigung.",
    vorschlag=spaet_vorschlag(
        "services.ai_proposals.monitoring_proposals.propose_monitoring_alert_channel_payload"
    ),
    ausfuehren=spaet(
        "services.ai_proposals.monitoring_proposals.ausfuehren_monitoring_alert_channel"
    ),
)
