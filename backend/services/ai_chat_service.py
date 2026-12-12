"""Ownership- und Recovery-Regeln fuer die persistenten AI-Unterhaltungen.

Fuer die `EINZELFENSTER`-Arten hat jeder Benutzer genau einen Chat je Anlass:
der Mensch tippt (`primary`), oder eine Guardian-Stoerung weckt die KI
(`guardian`). Es gibt weiterhin keinen Weg, sich einen weiteren solchen Chat
anzulegen — der Assistent soll wie ein Gespraechspartner funktionieren, nicht
wie eine Ablage, in der man erst den richtigen Ordner suchen muss.

`worker`-Fenster sind die Ausnahme mit eigener Fabrik
(`worker_unterhaltung_anlegen`): ein Fenster je deklariertem Auftrag, mehrere
gleichzeitig (docs/agentic-framework.md, v3).

Warum die Trennung ueberhaupt sein muss, steht am Modell: solange beides in
derselben Zeile stand, schlossen sich Reparatur und Gespraech gegenseitig aus.

Der Serverbezug haengt am einzelnen Werkzeugaufruf
(`ai_action_service._resolve_server`) und nicht an der Unterhaltung — auch nicht
an der Guardian-Unterhaltung.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import AiConversation, AiMessage, AiUsageEvent, User
from models.ai_conversation import ARTEN, EINZELFENSTER
from services.ai_usage_service import complete_ai_usage

logger = logging.getLogger(__name__)

DEFAULT_TITLE = "Singra"
GENERIC_TITLES = frozenset({
    DEFAULT_TITLE,
    "Neue Unterhaltung",
    "Keine Unterhaltung",
    "Unterhaltung",
    "Projekt-Chat",
})

#: Der Titel je Art. Die Spalte gab es laengst und niemand las sie; jetzt traegt
#: sie das, was die Oberflaeche ueber ein Fenster schreibt.
TITEL = {
    "primary": DEFAULT_TITLE,
    "guardian": "Guardian-Reparaturen",
    # Absichtlich generisch: kein Dokumenttitel im Klartext in dieser Tabelle.
    "docs": "Dokument",
}


def canonical_uuid(value: str | UUID) -> str | None:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError):
        return None


def get_owned_conversation(
    db: Session,
    conversation_id: str,
    user: User,
) -> AiConversation | None:
    """Fremde Chats bleiben als 404 verborgen."""
    canonical = canonical_uuid(conversation_id)
    if canonical is None:
        return None
    return (
        db.query(AiConversation)
        .filter(
            AiConversation.id == canonical,
            AiConversation.user_id == user.id,
        )
        .first()
    )


def get_or_create_conversation(
    db: Session, user: User, kind: str = "primary"
) -> AiConversation:
    """Liefert die Unterhaltung dieser Art und legt sie beim ersten Mal an.

    Der eindeutige Index auf ``(user_id, kind)`` ist die eigentliche
    Zusicherung. Zwei gleichzeitige erste Aufrufe (zwei Browsertabs) rennen
    sonst in dieselbe Luecke zwischen Pruefung und Insert; der Verlierer liest
    die Zeile des Gewinners.

    **Der Wiedereinstieg nach der `IntegrityError` filtert auf `kind` mit.** Ohne
    das waere er falsch, seit es mehr als eine Zeile je Benutzer gibt: legt ein
    Browsertab den Dauerchat an, waehrend der Takt die Guardian-Zeile anlegt,
    schlaegt eine der beiden Einfuegungen fehl — und ein `.one()` ohne `kind`
    faende danach zwei Zeilen und riefe `MultipleResultsFound`, oder schlimmer,
    ein `.first()` lieferte die falsche. Ein Reparaturlauf, der in den Dauerchat
    schreibt, ist genau der Zustand, den diese Aenderung beseitigt.

    ``kind`` wird gegen `EINZELFENSTER` geprueft, obwohl die Datenbank einen
    CHECK traegt: ein Tippfehler soll hier auffallen und nicht als
    Integritaetsverletzung mitten in einer fremden Transaktion. ``worker`` ist
    hier bewusst ebenfalls ein Fehler: get-or-create setzt Eindeutigkeit
    voraus — ``.first()`` gaebe irgendeinen Worker zurueck und der
    Wiedereinstieg wuerfe ``MultipleResultsFound``. Wer ein Worker-Fenster
    braucht, ruft `worker_unterhaltung_anlegen`.
    """
    if kind not in EINZELFENSTER and kind != "primary":
        if kind in ARTEN:
            raise ValueError(
                f"Unterhaltungsart {kind!r} ist kein Einzelfenster — "
                "worker_unterhaltung_anlegen benutzen"
            )
        raise ValueError(f"Unbekannte Unterhaltungsart: {kind!r}")

    query = db.query(AiConversation).filter(
        AiConversation.user_id == user.id, AiConversation.kind == kind
    )
    if kind == "primary":
        query = query.order_by(AiConversation.updated_at.desc())
    existing = query.first()
    if existing is not None:
        return existing

    conversation = AiConversation(
        id=str(uuid4()),
        user_id=user.id,
        server_id=None,
        kind=kind,
        title=TITEL.get(kind, DEFAULT_TITLE),
    )
    try:
        with db.begin_nested():
            db.add(conversation)
            db.flush()
    except IntegrityError:
        conversation = (
            db.query(AiConversation)
            .filter(AiConversation.user_id == user.id, AiConversation.kind == kind)
            .order_by(AiConversation.updated_at.desc())
            .first()
        )
        if conversation is None:
            raise
    return conversation


def create_user_conversation(
    db: Session,
    user: User,
    *,
    title: str | None = None,
    project_id: str | None = None,
) -> AiConversation:
    """Legt eine neue Chat-Unterhaltung (Multi-Chat) fuer den Benutzer an."""
    from services.ai_redaction import redact_sensitive_text

    clean_title = redact_sensitive_text(title or DEFAULT_TITLE).strip()[:160] or DEFAULT_TITLE
    conversation = AiConversation(
        id=str(uuid4()),
        user_id=user.id,
        server_id=None,
        project_id=project_id,
        kind="primary",
        title=clean_title,
        pinned=False,
    )
    db.add(conversation)
    db.flush()
    return conversation


def clean_heuristic_title(prompt: str) -> str:
    """Erzeugt aus dem ersten Prompt einen sauberen, lesbaren Kurztitel (max. 45 Zeichen)."""
    if not prompt:
        return "Unterhaltung"
    import re
    from services.ai_redaction import redact_sensitive_text

    # Sensible Daten schwaerzen und erste relevante Zeile nehmen
    erste_zeile = redact_sensitive_text(prompt).strip().splitlines()[0].strip()
    # Code-Bloecke, Sonderzeichen, fuehrende Markdown-Hashes entfernen
    erste_zeile = re.sub(r"^#+\s*", "", erste_zeile)
    erste_zeile = re.sub(r"[`*_{}[\]()]+", "", erste_zeile)

    # Typische Anweisungsfloskeln am Anfang mehrstufig entfernen:
    prefixes = [
        r"^(kannst\s+du|koenntest\s+du|könntest\s+du|wuerdest\s+du|würdest\s+du)\s+(mir\s+)?(bitte\s+)?",
        r"^(bitte\s+)?(erstelle|baue|programmiere|schreibe|hilf\s+mir\s+bei|mach(e)?|zeige|implementiere|generiere)\s+(mir\s+)?(bitte\s+)?",
        r"^(ein[e|en|er|em]?|das|den|die|der)\s+",
        r"^(can\s+you|could\s+you|please)\s+(help\s+me\s+)?",
        r"^(create|build|write|make|implement|generate)\s+(a|an|the)?\s+",
    ]
    for _ in range(3):
        for p in prefixes:
            erste_zeile = re.sub(p, "", erste_zeile, flags=re.IGNORECASE).strip()

    erste_zeile = erste_zeile.rstrip("?.!:")

    if not erste_zeile:
        erste_zeile = "Unterhaltung"
    else:
        erste_zeile = erste_zeile[0].upper() + erste_zeile[1:]

    return erste_zeile[:45].strip()


async def generate_conversation_title_llm(
    conversation_id: str,
    first_prompt: str,
    provider_id: int,
    model: str | None = None,
    user_id: int | None = None,
) -> None:
    """Erzeugt im Hintergrund ueber das gewaehlte KI-Modell einen praegnanten 3-5 Woerter Titel."""
    import httpx
    from database import SessionLocal
    from models.ai_provider import AiProvider
    from models.ai_conversation import AiConversation
    from services import ai_custom_ssrf, ai_provider_registry, ai_provider_service
    from services.ai_provider_service import resolve_api_key
    from services.ai_redaction import redact_sensitive_text

    db = SessionLocal()
    client: httpx.AsyncClient | None = None
    try:
        conv = db.get(AiConversation, conversation_id)
        provider = db.get(AiProvider, provider_id)
        if conv is None or provider is None or not provider.enabled:
            return
        uid = user_id or conv.user_id
        if uid is None or not ai_provider_service.spricht(provider, ai_provider_registry.CHAT):
            return
        if (provider.provider_kind or "").lower() == "anthropic":
            return

        api_key = resolve_api_key(db, provider, uid)
        base_url = ai_provider_service.base_url(provider).rstrip("/")
        chosen_model = model or provider.default_model or "gpt-4o-mini"
        safe_prompt = redact_sensitive_text(first_prompt)[:500]

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        messages = [
            {
                "role": "system",
                "content": (
                    "Du bist ein praeziser Titelgenerator. Fasse das Thema der folgenden Nutzeranfrage "
                    "in genau 3 bis 5 praegnanten deutschen Woertern zusammen. "
                    "Antworte AUSSCHLIESSLICH mit dem Titel. Keine Anfuehrungszeichen, keine Satzzeichen am Ende."
                ),
            },
            {
                "role": "user",
                "content": safe_prompt,
            },
        ]
        payload = {
            "model": chosen_model,
            "messages": messages,
            "max_tokens": 25,
            "temperature": 0.3,
        }

        if (provider.provider_kind or "").lower() == "custom":
            client, _ = await ai_custom_ssrf.pinned_http_client_async(None, base_url)
        else:
            client = httpx.AsyncClient(timeout=10.0, follow_redirects=False)

        resp = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
        if resp.status_code == 200:
            data = resp.json()
            raw_title = data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
            raw_title = redact_sensitive_text(raw_title).strip('"\'`').rstrip(".!?:")
            if raw_title and len(raw_title) >= 3:
                conv.title = raw_title[:80]
                db.commit()
    except Exception as exc:
        logger.debug("Hintergrund-Titelgenerierung fehlgeschlagen: %s", type(exc).__name__)
    finally:
        if client is not None:
            await client.aclose()
        db.close()


def list_user_conversations(
    db: Session,
    user: User,
    *,
    project_id: str | None = None,
    limit: int = 100,
) -> list[AiConversation]:
    """Listet alle Chat-Unterhaltungen des Benutzers, sortiert nach Pin und Aktivitaet."""
    from datetime import datetime, timezone, timedelta
    from models.dis_text import vorab_entschluesselt
    from models import AiMessage

    # Leere Unterhaltungen (0 Nachrichten), die nicht angeheftet sind und älter als 15 Minuten sind,
    # werden bereinigt, damit keine verwaisten Altlasten liegenbleiben.
    # Kürzlich erstellte Unterhaltungen (< 15 Min) bleiben sichtbar, damit neu gestartete Chats sofort erscheinen.
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)

    conv_with_msgs = (
        db.query(AiMessage.conversation_id)
        .join(AiConversation, AiMessage.conversation_id == AiConversation.id)
        .filter(AiConversation.user_id == user.id, AiConversation.kind == "primary")
        .distinct()
    )
    msg_conv_ids = [row[0] for row in conv_with_msgs.all() if row[0]]
    try:
        cleanup_query = db.query(AiConversation).filter(
            AiConversation.user_id == user.id,
            AiConversation.kind == "primary",
            AiConversation.pinned.is_(False),
            AiConversation.created_at < cutoff,
        )
        if msg_conv_ids:
            cleanup_query = cleanup_query.filter(~AiConversation.id.in_(msg_conv_ids))
        cleanup_query.delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()

    query = db.query(AiConversation).filter(
        AiConversation.user_id == user.id,
        AiConversation.kind == "primary",
    )
    if msg_conv_ids:
        query = query.filter(
            (AiConversation.pinned == True)
            | (AiConversation.id.in_(msg_conv_ids))
            | (AiConversation.created_at >= cutoff)
        )
    else:
        query = query.filter(
            (AiConversation.pinned == True)
            | (AiConversation.created_at >= cutoff)
        )
    if project_id is not None:
        query = query.filter(AiConversation.project_id == project_id)
    query = query.order_by(
        AiConversation.pinned.desc(),
        AiConversation.updated_at.desc(),
    ).limit(max(1, min(limit, 250)))
    with vorab_entschluesselt(db, query, AiConversation.title):
        results = query.all()
    for c in results:
        if not getattr(c, "title", None) or not str(c.title).strip():
            c.title = "Hauptchat"
    return results


def update_user_conversation(
    db: Session,
    conversation: AiConversation,
    *,
    title: str | None = None,
    pinned: bool | None = None,
    project_id: str | None = None,
    clear_project: bool = False,
) -> AiConversation:
    """Aktualisiert Titel, Pin-Status oder Projekt-Zuordnung einer Unterhaltung."""
    from services.ai_redaction import redact_sensitive_text

    if title is not None:
        clean_title = redact_sensitive_text(title).strip()[:160]
        if clean_title:
            conversation.title = clean_title
    if pinned is not None:
        conversation.pinned = bool(pinned)
    if clear_project:
        conversation.project_id = None
    elif project_id is not None:
        conversation.project_id = project_id
    conversation.updated_at = datetime.now(timezone.utc)
    db.flush()
    return conversation


def delete_user_conversation(db: Session, conversation: AiConversation) -> None:
    """Loescht eine einzelne Unterhaltung samt Verlauf und offenen Laeufen."""
    from services import ai_run_service

    ai_run_service.vorgaenger_abloesen(db, conversation_id=conversation.id)
    clear_history(db, conversation, user_weit=False, worker_weit=False)
    db.delete(conversation)
    db.flush()


def get_or_create_docs_conversation(
    db: Session, user: User, document_id: int
) -> AiConversation:
    """Ein Fenster je (Benutzer, Dokument). Der Titel bleibt generisch."""
    existing = (
        db.query(AiConversation)
        .filter(
            AiConversation.user_id == user.id,
            AiConversation.kind == "docs",
            AiConversation.document_id == document_id,
        )
        .first()
    )
    if existing is not None:
        return existing
    conversation = AiConversation(
        id=str(uuid4()),
        user_id=user.id,
        server_id=None,
        document_id=document_id,
        kind="docs",
        title=TITEL["docs"],
    )
    try:
        with db.begin_nested():
            db.add(conversation)
            db.flush()
    except IntegrityError:
        conversation = (
            db.query(AiConversation)
            .filter(
                AiConversation.user_id == user.id,
                AiConversation.kind == "docs",
                AiConversation.document_id == document_id,
            )
            .one()
        )
    return conversation


def worker_unterhaltung_anlegen(
    db: Session,
    user: User,
    titel: str,
    *,
    project_id: str | None = None,
    parent_conversation_id: str | None = None,
) -> AiConversation:
    """Legt das Fenster eines neuen Worker-Auftrags an — immer eine neue Zeile.

    Bewusst kein get-or-create: mehrere gleichzeitige Auftraege sind der Zweck
    der Art ``worker``, der eindeutige Index nimmt sie aus. Der Titel kommt aus
    ``worker_start(titel)`` und macht das Fenster in der Liste erkennbar; die
    Kappe (wie viele Auftraege gleichzeitig) liegt beim Aufrufer und beim
    Betreiber-Deckel, nicht hier.
    """
    # Der Titel kommt aus einer Modellausgabe und geht später ungefiltert an
    # die Oberfläche (Worker-Leiste, Fensterkopf) — geschwärzt wird deshalb
    # hier beim Anlegen, nicht bei jedem Leser einzeln.
    from services.ai_redaction import redact_sensitive_text

    fenster = AiConversation(
        id=str(uuid4()),
        user_id=user.id,
        server_id=None,
        kind="worker",
        # Der Auftrag arbeitet im selben Projekt wie der Lauf, der ihn
        # gestellt hat — sonst fehlten ihm Dateibaum, AGENTS.md und Git-Stand.
        project_id=project_id,
        parent_conversation_id=parent_conversation_id,
        title=redact_sensitive_text(titel or "Auftrag").strip()[:160] or "Auftrag",
    )
    db.add(fenster)
    db.flush()
    return fenster


def get_or_create_primary_conversation(db: Session, user: User) -> AiConversation:
    """Der Dauerchat. Duenner Wrapper, damit die vorhandenen Aufrufer bleiben.

    Ein Dutzend Stellen fragt nach "der" Unterhaltung und meint dabei immer den
    Dauerchat. Sie alle in einem Zug umzuschreiben hiesse, an jeder einzelnen zu
    entscheiden, ob sie es wirklich meint — und eine davon falsch zu
    beantworten. Wer eine andere Art braucht, ruft `get_or_create_conversation`
    und sagt welche.
    """
    return get_or_create_conversation(db, user, "primary")


def clear_history(
    db: Session,
    conversation: AiConversation,
    *,
    user_weit: bool = True,
    worker_weit: bool = True,
) -> int:
    """Loescht den Verlauf, behaelt aber die Unterhaltung selbst.

    Die Unterhaltung bleibt, weil sie die Identitaet des Chats ist.
    Geloescht wird, was der Benutzer sieht: Nachrichten, Werkzeugergebnisse,
    Aktionsvorschlaege, Anhaenge und die Zusammenfassung. Bereits ausgefuehrte
    Aktionen bleiben im Audit (audit_logs); die fliegenden Vorschlagskarten
    des Chats werden mit dem Verlauf abgeraeumt, damit kein verwaister
    Zustand im leeren Chat stehenbleibt. Auch Worker-Unterhaltungen und alle
    zugehoerigen Vorschlaege des Benutzers werden restlos bereinigt.
    """
    from models import (
        AiActionProposal,
        AiAttachment,
        AiConversation,
        AiMeldung,
        AiToolResult,
        DocPendingEdit,
    )
    from services import ai_run_service

    worker_conv_ids = (
        [
            row[0]
            for row in db.query(AiConversation.id)
            .filter(
                AiConversation.user_id == conversation.user_id,
                AiConversation.kind == "worker",
            )
            .all()
        ]
        if worker_weit
        else []
    )
    alle_conv_ids = [conversation.id, *worker_conv_ids]

    for cid in alle_conv_ids:
        ai_run_service.vorgaenger_abloesen(db, conversation_id=cid)

    if user_weit:
        db.query(AiMeldung).filter(AiMeldung.user_id == conversation.user_id).delete(
            synchronize_session=False
        )

    removed = (
        db.query(AiMessage)
        .filter(AiMessage.conversation_id.in_(alle_conv_ids))
        .delete(synchronize_session=False)
    )
    db.query(AiToolResult).filter(
        AiToolResult.conversation_id.in_(alle_conv_ids)
    ).delete(synchronize_session=False)
    db.query(AiAttachment).filter(
        AiAttachment.conversation_id.in_(alle_conv_ids)
    ).delete(synchronize_session=False)
    # Ein geloeschter Verlauf darf keine Geistervorschlaege im Editor
    # zuruecklassen; der Vorschlag gehoert zu genau diesem Gespraech.
    db.query(DocPendingEdit).filter(
        DocPendingEdit.conversation_id.in_(alle_conv_ids)
    ).delete(synchronize_session=False)
    vorschlaege = AiActionProposal.conversation_id.in_(alle_conv_ids)
    if user_weit:
        vorschlaege = vorschlaege | (AiActionProposal.user_id == conversation.user_id)
    db.query(AiActionProposal).filter(vorschlaege).delete(synchronize_session=False)

    if worker_conv_ids:
        db.query(AiConversation).filter(
            AiConversation.id.in_(worker_conv_ids)
        ).delete(synchronize_session=False)

    conversation.summary = None
    conversation.summarized_until = None
    conversation.updated_at = datetime.now(timezone.utc)
    db.flush()
    return int(removed)


def truncate_from(db: Session, conversation: AiConversation, message: AiMessage) -> int:
    """Schneidet den Verlauf ab dieser Nachricht ab — sie selbst eingeschlossen.

    Das ist die Grundlage des Bearbeitens: wer eine Frage umformuliert, will
    nicht, dass die alte Fassung und die darauf gegebene Antwort weiter im
    Kontext stehen. Beides zusammen waere widerspruechlich, und das Modell
    wuerde die verworfene Fassung weiter beruecksichtigen.

    Abgeschnitten wird **alles Spaetere**, nicht nur die eine Antwort. Bearbeitet
    jemand die dritte von zehn Nachrichten, beruhen die Nachrichten vier bis
    zehn auf einer Praemisse, die es nicht mehr gibt.

    Was mitgeht und warum:

    - **Werkzeugergebnisse** — sie gehoeren zu den geloeschten Zuegen und wuerden
      sonst als "frueher gelesene Daten" in einen Kontext fliessen, in dem
      niemand mehr danach gefragt hat.
    - **Offene Vorschlaege** — eine Rueckfrage zu einer zurueckgenommenen Bitte
      ist gegenstandslos.

    Was **nicht** mitgeht: bereits ausgefuehrte Aktionen. Ein gestoppter Server
    bleibt gestoppt; den Verlauf umzuschreiben aendert daran nichts. Sie stehen
    unveraendert im Audit-Log — das ist der bestaendige Nachweis, der Chat ist
    eine Arbeitsflaeche.

    Wurde der Verlauf davor bereits gefaltet, bleibt die Zusammenfassung
    stehen: sie beschreibt aeltere Zuege, die von der Bearbeitung gar nicht
    betroffen sind.
    """
    from models import AiActionProposal, AiToolResult
    from services import ai_attachment_service

    cutoff = message.created_at
    # Erst die Kennungen holen, dann loeschen: danach ist nicht mehr
    # feststellbar, welche Anhaenge zu den verschwundenen Nachrichten gehoerten.
    # Blieben sie ungebunden liegen, gaelten sie als "noch nicht gesendet" und
    # haengten sich an die **naechste** Frage — eine Datei aus einer
    # zurueckgenommenen Bitte taucht dann in einem Zusammenhang wieder auf, in
    # dem sie niemand angefordert hat.
    betroffene = [
        row[0] for row in db.query(AiMessage.id).filter(
            AiMessage.conversation_id == conversation.id,
            AiMessage.created_at >= cutoff,
        ).all()
    ]
    # Die bearbeitete Nachricht selbst wird geloescht, ihr Anhang aber nicht:
    # er ist der Grund, warum der Benutzer die Frage nur umformuliert. Er wird
    # entbunden und bindet sich beim naechsten Senden an die neue Fassung.
    # Anhaenge **spaeterer** Nachrichten gehoeren zu einer Praemisse, die es
    # nicht mehr gibt, und fallen mit ihr.
    ai_attachment_service.unbind_for_message(db, message.id)
    ai_attachment_service.drop_for_messages(
        db, [kennung for kennung in betroffene if kennung != message.id]
    )
    removed = (
        db.query(AiMessage)
        .filter(
            AiMessage.conversation_id == conversation.id,
            AiMessage.created_at >= cutoff,
        )
        .delete(synchronize_session=False)
    )
    db.query(AiToolResult).filter(
        AiToolResult.conversation_id == conversation.id,
        AiToolResult.created_at >= cutoff,
    ).delete(synchronize_session=False)
    # Alle Vorschlaege ab dem Schnittpunkt aufraeumen, damit keine verwaisten
    # Karten in frueheren Nachrichten stehen bleiben. Ausgefuehrte Aktionen
    # bleiben unverrueckbar im Audit-Log erhalten.
    db.query(AiActionProposal).filter(
        AiActionProposal.conversation_id == conversation.id,
        AiActionProposal.created_at >= cutoff,
    ).delete(synchronize_session=False)
    conversation.updated_at = datetime.now(timezone.utc)
    db.flush()
    return int(removed)


def owned_message(db: Session, conversation: AiConversation, message_id: str) -> AiMessage:
    """Laedt eine eigene Benutzernachricht dieser Unterhaltung.

    Nur eigene und nur `user`: eine Antwort des Modells umzuschreiben waere
    keine Korrektur, sondern eine Faelschung des Verlaufs — und damit auch des
    Kontexts, aus dem spaetere Antworten entstehen.
    """
    row = db.get(AiMessage, message_id)
    if row is None or row.conversation_id != conversation.id:
        raise HTTPException(status_code=404, detail="Nachricht nicht gefunden")
    if row.role != "user":
        raise HTTPException(
            status_code=409, detail="Nur eigene Nachrichten lassen sich bearbeiten"
        )
    return row


def reconcile_interrupted_ai_streams(db: Session) -> int:
    """Beendet nach Neustart unbestaetigte Streams ohne Quotenfreigabe.

    Bei einem Prozessabbruch ist unbekannt, wie viele Provider-Tokens bereits
    verbraucht wurden. Daher wird konservativ die Reservierung abgerechnet,
    statt sie als kostenlos fehlgeschlagen zu markieren.
    """
    rows = db.query(AiMessage).filter(AiMessage.status == "streaming").all()
    now = datetime.now(timezone.utc)
    for message in rows:
        message.status = "failed"
        if message.request_id:
            event = (
                db.query(AiUsageEvent)
                .filter(AiUsageEvent.request_id == message.request_id)
                .first()
            )
            if event is not None and event.status == "reserved":
                complete_ai_usage(
                    db,
                    event,
                    actual_tokens=event.reserved_tokens,
                    actual_cost_microunits=event.reserved_cost_microunits,
                    now=now,
                )
    if rows:
        db.commit()
    return len(rows)
