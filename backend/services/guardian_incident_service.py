"""Idempotent Incident Ingestion and consolidation."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from models import ChangeEvent, Incident, Server, GuardianIncidentDelivery
from services.node_client import NodeClient


logger = logging.getLogger(__name__)


def _audit_vorfall(
    db: Session,
    server_id: int,
    action: str,
    *,
    incident_type: str,
    status: str,
    incident_uuid: str,
    occurrences: int,
    evidence: str | None = None,
) -> None:
    """Haelt einen Server-Vorfall im zentralen Audit fest.

    Der Vorfall liegt in `incidents`; hier steht die eine Zeile, die ein
    Betreiber im Audit-Protokoll sieht. Die Beschreibung des Agenten wird
    bewusst nicht uebernommen — darin koennen Logzeilen stehen. Art, Status,
    Vorkommen und die kurze Evidenz reichen, um den Absturz einzuordnen.
    """
    try:
        from services import audit_service

        # Vorfall-Aenderung vor dem Savepoint festschreiben: ein Audit-Fehler
        # darf den erkannten Vorfall nicht mit zuruecknehmen.
        db.flush()
        with db.begin_nested():
            audit_service.record_privileged_action(
                db,
                user_id=None,
                action=action,
                target_type="server",
                target_id=server_id,
                details={
                    "type": incident_type,
                    "status": status,
                    "incident_uuid": incident_uuid,
                    "occurrences": occurrences,
                    **({"evidence": evidence} if evidence else {}),
                },
                origin="system",
                commit=False,
            )
    except Exception:
        logger.exception("Server-Vorfall konnte nicht protokolliert werden")


def _evidenz(payload: dict[str, Any]) -> str | None:
    diagnostic = payload.get("diagnostic")
    if not isinstance(diagnostic, dict):
        return None
    text = _safe_text(diagnostic.get("evidence"), fallback="", limit=200)
    return text or None

_INCIDENT_STATUSES = frozenset(
    {"open", "recovering", "verifying", "resolved", "quarantined"}
)


def _safe_text(value: Any, *, fallback: str, limit: int) -> str:
    text = " ".join(str(value or fallback).split())
    return text[:limit]


def _parse_datetime(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _validated_incident(item: dict[str, Any], server_id: int) -> tuple[str, dict[str, Any]]:
    raw_uuid = str(item.get("uuid") or "")
    try:
        incident_uuid = str(uuid.UUID(raw_uuid))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError("Agent incident UUID is invalid") from exc
    if incident_uuid != raw_uuid.lower() or int(item.get("server_id") or 0) != server_id:
        raise ValueError("Agent incident identity is invalid")
    payload = item.get("payload")
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ValueError("Agent incident payload is invalid")
    incident_type = _safe_text(item.get("type"), fallback="unknown", limit=64)
    status = str(item.get("status") or "open")
    if status not in _INCIDENT_STATUSES:
        raise ValueError("Agent incident status is invalid")
    fingerprint = _safe_text(item.get("fingerprint"), fallback=incident_uuid, limit=128)
    
    # Extract attempts from payload
    attempts = payload.get("attempts") or []
    if not isinstance(attempts, list):
        attempts = []

    normalized = {
        "type": incident_type,
        "status": status,
        "fingerprint": fingerprint,
        "created_at": _parse_datetime(item.get("created_at")),
        "payload": payload,
        "attempts": attempts,
    }
    return incident_uuid, normalized


def _attempt_key(att: dict) -> tuple | None:
    """Identitaet eines Wiederherstellungsversuchs ueber mehrere Syncs hinweg.

    Der Agent schreibt ``attempt`` (laufende Nummer) und ``at`` (Zeitpunkt des
    **Beginns**) — msm-agent/services/guardian_service.py. Die alten Namen
    ``attempt_number``/``started_at``/``timestamp``, nach denen hier frueher
    gesucht wurde, kommen dort nirgends vor; der Schluessel war deshalb immer
    ``None``, und die Liste wuchs bei jedem Sync um ihre eigene Laenge. Nach
    einem Tag Betrieb standen dieselben drei Versuche hundertfach darin — und
    genau diese Liste liest die KI, wenn sie einen Vorfall untersucht.

    ``at`` gehoert mit in den Schluessel: nach einem Neustart des Agenten faengt
    ``attempt`` wieder bei 1 an. Ohne den Zeitpunkt loeschte der neue Versuch 1
    den alten Versuch 1 aus der Historie.

    Die alten Namen bleiben als Rueckfall stehen, damit bereits gespeicherte
    Zeilen aus der Zeit davor nicht als schluessellos gelten.
    """
    nummer = att.get("attempt", att.get("attempt_number"))
    zeitpunkt = att.get("at", att.get("started_at", att.get("timestamp")))
    if nummer is None and zeitpunkt is None:
        return None
    return (nummer, zeitpunkt)


def _merge_attempts(existing_json: str | None, new_attempts: list[dict]) -> list[dict]:
    """Vereinigt die gespeicherte Versuchsliste mit der des aktuellen Syncs.

    Der Agent schickt bei jedem Sync seine **vollstaendige** Liste mit
    (``_incident_payload``), und er aendert bestehende Eintraege nach: ein
    Versuch entsteht mit ``result: "running"`` und bekommt danach ``executed``
    oder ``failed``. Deshalb gewinnt bei gleichem Schluessel der **neue**
    Eintrag. Behielte man den alten, stuende in der Historie fuer immer
    "running" — ein Versuch, der nie zu Ende ging, wo in Wahrheit einer
    fehlgeschlagen ist.

    Die Reihenfolge ist die des ersten Auftretens: die Historie bleibt damit
    chronologisch, auch wenn ein Eintrag spaeter ersetzt wird.
    """
    try:
        existing = json.loads(existing_json) if existing_json else []
        if not isinstance(existing, list):
            existing = []
    except Exception:
        existing = []

    reihenfolge: list[tuple] = []
    nach_schluessel: dict[tuple, dict] = {}
    ohne_schluessel: list[dict] = []
    gesehen_ohne: set[str] = set()
    for att in existing + list(new_attempts or []):
        if not isinstance(att, dict):
            continue
        key = _attempt_key(att)
        if key is None:
            # Auch der schluessellose Eintrag wird entdoppelt — ueber seinen
            # eigenen Inhalt. Ohne diese Zeilen war er das letzte Schlupfloch
            # derselben Fehlerklasse: der Agent schickt bei jedem Sync seine
            # vollstaendige Liste, ein Eintrag ohne `attempt` und ohne `at` fiel
            # durch die Entdopplung, und die Liste wuchs auch nach der Behebung
            # weiter — nur eben stiller. `sort_keys` macht die Erkennung
            # unabhaengig davon, in welcher Reihenfolge der Agent seine Felder
            # serialisiert.
            marke = json.dumps(att, sort_keys=True, default=str)
            if marke in gesehen_ohne:
                continue
            gesehen_ohne.add(marke)
            ohne_schluessel.append(att)
            continue
        if key not in nach_schluessel:
            reihenfolge.append(key)
        nach_schluessel[key] = att

    return [nach_schluessel[key] for key in reihenfolge] + ohne_schluessel


def _notify_guardian_incident(server_id: int, incident_type: str, status: str, description: str) -> None:
    import asyncio
    import threading

    def _bg_notify():
        from database import SessionLocal
        from models import Server, ServerPermission, User
        from services.email_service import EmailService
        from services.outbound_webhook_service import (
            dispatch_event,
            build_guardian_incident_payload,
            EVENT_GUARDIAN_INCIDENT,
        )

        db = SessionLocal()
        try:
            server = db.get(Server, server_id)
            if not server:
                return

            payload = build_guardian_incident_payload(server, incident_type, status, description)

            loop = asyncio.new_event_loop()
            try:
                # 1. Outbound Webhook dispatch
                loop.run_until_complete(
                    dispatch_event(db, server=server, event_type=EVENT_GUARDIAN_INCIDENT, payload=payload)
                )

                # 2. Email Notifications to Server Users with email_notifications enabled
                if EmailService.is_configured():
                    perms = db.query(ServerPermission).filter(ServerPermission.server_id == server_id).all()
                    user_ids = {p.user_id for p in perms}
                    users = db.query(User).filter(User.id.in_(user_ids), User.email_notifications.is_(True)).all() if user_ids else []

                    for u in users:
                        if u.email:
                            loop.run_until_complete(
                                EmailService.send_guardian_incident_notification(
                                    to=u.email,
                                    username=u.username,
                                    server_name=server.name,
                                    incident_type=incident_type,
                                    status=status,
                                    details=description,
                                )
                            )

                # Wait for any background tasks (such as HTTP deliveries created by dispatch_event)
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            finally:
                loop.close()
        except Exception as exc:
            logger.warning("Guardian notification bg error for server %s: %s", server_id, exc)
        finally:
            db.close()

    t = threading.Thread(target=_bg_notify, daemon=True)
    t.start()




def ingest_incidents_and_ack(
    db: Session,
    server: Server,
    node_client: NodeClient,
    container_name: str,
    incidents: list[dict[str, Any]],
) -> list[str]:
    """Commit all valid incidents before acknowledging any UUID to the Agent."""
    acknowledged: list[str] = []
    notifications_to_send: list[tuple[str, str, str]] = []

    for raw in incidents:
        try:
            incident_uuid, item = _validated_incident(raw, server.id)
        except (TypeError, ValueError) as exc:
            logger.warning("Guardian rejected malformed incident for server_id=%s: %s", server.id, exc)
            continue

        payload = item["payload"]
        message = _safe_text(
            payload.get("message"),
            fallback="Guardian incident",
            limit=2000,
        )
        evidence = _evidenz(payload)

        # 1. Check if this exact UUID was already delivered (Idempotency)
        delivery = db.query(GuardianIncidentDelivery).filter(GuardianIncidentDelivery.incident_uuid == incident_uuid).first()
        if delivery is not None:
            # A grouped Agent UUID points at the panel's group parent, whose
            # own UUID is intentionally different. Always follow the delivery
            # relation instead of looking up Incident.uuid again.
            existing_inc = db.query(Incident).filter(Incident.id == delivery.incident_id).first()
            if existing_inc:
                merged_att = _merge_attempts(existing_inc.attempts, item["attempts"])
                existing_inc.attempts = json.dumps(merged_att, sort_keys=True, separators=(",", ":"))
                existing_inc.description = message
                old_st = existing_inc.status
                existing_inc.status = item["status"]
                if existing_inc.status == "resolved":
                    existing_inc.resolved_at = datetime.now(timezone.utc)
                elif existing_inc.resolved_at is not None:
                    existing_inc.resolved_at = None
                if old_st != existing_inc.status:
                    notifications_to_send.append((item["type"], item["status"], message))
                    if existing_inc.status == "resolved":
                        _audit_vorfall(
                            db,
                            server.id,
                            "server.incident.resolved",
                            incident_type=item["type"],
                            status=existing_inc.status,
                            incident_uuid=incident_uuid,
                            occurrences=existing_inc.occurrences,
                            evidence=evidence,
                        )
                # Persist the parent update before the delivery ACK bulk update.
                # This also makes grouped UUID status changes observable through
                # the same session immediately and avoids relying on autoflush
                # ordering around the later delivery timestamp update.
                db.flush()
            
            acknowledged.append(incident_uuid)
            continue

        target_incident = None

        # 2. Check for exact UUID match in Incidents
        existing = db.query(Incident).filter(Incident.uuid == incident_uuid).first()
        if existing is not None:
            merged_att = _merge_attempts(existing.attempts, item["attempts"])
            existing.attempts = json.dumps(merged_att, sort_keys=True, separators=(",", ":"))
            existing.description = message
            old_st = existing.status
            existing.status = item["status"]
            if item["status"] == "resolved":
                existing.resolved_at = datetime.now(timezone.utc)
            elif existing.resolved_at is not None and item["status"] != "resolved":
                existing.resolved_at = None
            if old_st != item["status"]:
                notifications_to_send.append((item["type"], item["status"], message))
                if item["status"] == "resolved":
                    _audit_vorfall(
                        db,
                        server.id,
                        "server.incident.resolved",
                        incident_type=item["type"],
                        status=item["status"],
                        incident_uuid=incident_uuid,
                        occurrences=existing.occurrences,
                        evidence=evidence,
                    )
            target_incident = existing
        else:
            # 3. Check for active (unresolved) incident with the same fingerprint (Grouping)
            group_parent = (
                db.query(Incident)
                .filter(
                    Incident.server_id == server.id,
                    Incident.fingerprint == item["fingerprint"],
                    Incident.status != "resolved",
                )
                .first()
            )
            if group_parent is not None:
                group_parent.occurrences += 1
                merged_att = _merge_attempts(group_parent.attempts, item["attempts"])
                old_st = group_parent.status
                group_parent.status = item["status"]
                group_parent.attempts = json.dumps(merged_att, sort_keys=True, separators=(",", ":"))
                group_parent.description = message
                if group_parent.status == "resolved":
                    group_parent.resolved_at = datetime.now(timezone.utc)
                if old_st != item["status"]:
                    notifications_to_send.append((item["type"], item["status"], message))
                _audit_vorfall(
                    db,
                    server.id,
                    "server.incident.recurred",
                    incident_type=item["type"],
                    status=group_parent.status,
                    incident_uuid=incident_uuid,
                    occurrences=group_parent.occurrences,
                    evidence=evidence,
                )
                if old_st != item["status"] and group_parent.status == "resolved":
                    _audit_vorfall(
                        db,
                        server.id,
                        "server.incident.resolved",
                        incident_type=item["type"],
                        status=group_parent.status,
                        incident_uuid=incident_uuid,
                        occurrences=group_parent.occurrences,
                        evidence=evidence,
                    )
                target_incident = group_parent
            else:
                # 4. Create a brand new incident
                merged_att = item["attempts"]
                status = item["status"]

                new_inc = Incident(
                    uuid=incident_uuid,
                    server_id=server.id,
                    title=f"Autopilot: {item['type']}",
                    description=message,
                    type=item["type"],
                    status=status,
                    fingerprint=item["fingerprint"],
                    created_at=item["created_at"],
                    attempts=json.dumps(merged_att, sort_keys=True, separators=(",", ":")),
                    occurrences=1,
                )
                if status == "resolved":
                    new_inc.resolved_at = datetime.now(timezone.utc)
                db.add(new_inc)
                db.flush()
                _audit_vorfall(
                    db,
                    server.id,
                    "server.incident.detected",
                    incident_type=item["type"],
                    status=status,
                    incident_uuid=incident_uuid,
                    occurrences=1,
                    evidence=evidence,
                )
                notifications_to_send.append((item["type"], status, message))
                target_incident = new_inc

        # Record delivery to prevent future duplicate processing
        if target_incident:
            db.add(GuardianIncidentDelivery(
                incident_uuid=incident_uuid,
                incident_id=target_incident.id,
                server_id=server.id,
                received_at=datetime.now(timezone.utc)
            ))

        acknowledged.append(incident_uuid)

    if not acknowledged:
        return []
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    # Dispatch notifications after commit
    for inc_type, inc_status, inc_desc in notifications_to_send:
        _notify_guardian_incident(server.id, inc_type, inc_status, inc_desc)


    # ACK payload to node
    try:
        node_client.acknowledge_incidents(container_name, acknowledged)
        now = datetime.now(timezone.utc)
        db.query(GuardianIncidentDelivery).filter(
            GuardianIncidentDelivery.incident_uuid.in_(acknowledged)
        ).update({"acknowledged_at": now}, synchronize_session=False)
        db.commit()
    except Exception as exc:
        logger.error("Failed to ACK incidents for %s: %s", container_name, exc)
        raise

    return acknowledged


def delete_incident(db: Session, incident: Incident) -> dict[str, Any]:
    """Loescht einen Guardian-Vorfall samt abhaengigen Zustell-, KI-Notiz- und Reparaturzeilen."""
    from models import AiGuardianNotice, AiGuardianRepair, MonitoringStatusIncident

    summary: dict[str, Any] = {
        "id": incident.id,
        "uuid": incident.uuid,
        "server_id": incident.server_id,
        "title": incident.title,
        "type": incident.type,
        "status": incident.status,
        "deleted": True,
    }
    (
        db.query(GuardianIncidentDelivery)
        .filter(GuardianIncidentDelivery.incident_id == incident.id)
        .delete(synchronize_session=False)
    )
    (
        db.query(AiGuardianNotice)
        .filter(AiGuardianNotice.incident_id == incident.id)
        .delete(synchronize_session=False)
    )
    (
        db.query(AiGuardianRepair)
        .filter(AiGuardianRepair.incident_id == incident.id)
        .delete(synchronize_session=False)
    )
    (
        db.query(MonitoringStatusIncident)
        .filter(MonitoringStatusIncident.source_incident_id == incident.id)
        .update({MonitoringStatusIncident.source_incident_id: None}, synchronize_session=False)
    )
    db.delete(incident)
    db.flush()
    return summary


