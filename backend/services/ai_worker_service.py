"""Worker: die Auftraege des Gehirns als eigene Hintergrundlaeufe.

docs/agentic-framework.md (Abschnitt 3): Das Gehirn fuehrt nichts aus — es
deklariert. `worker_start` legt je Auftrag ein eigenes Fenster
(``kind='worker'``) samt Lauf an und stoesst ihn an; der Worker arbeitet dann
unter dem vollen Vorschlagsfluss mit den Rechten und aus dem Kontingent des
Benutzers. `worker_cancel` faengt ihn wieder ein.

Beide laufen als ``delegation``-Werkzeuge im Lesepfad des Werkzeug-Dispatches:
eigene Session, Commit danach, 60-Sekunden-Grenze. Deshalb die wichtigste
Regel dieses Moduls: **nie auf den Worker warten.** Anlegen, anstossen,
zurueckkehren — sonst frisst ein einziger Auftrag die Zeitgrenze des
Gehirn-Zugs, und genau die Stille, die v3 abschafft, waere wieder da.

Die Worker-ID ist die Unterhaltungs-ID. Sie bleibt stabil, wenn ein Neustart
den Lauf neu saet (der Lauf wechselt, das Fenster nicht) — und sie ist es,
worueber Rueckfragen und Ergebnisse spaeter geroutet werden.

Der Anbieter wird ueber `worker_anbieter` aufgeloest: bevorzugt wird der
zuletzt benutzte Zugang des Benutzers (`anbieter_ohne_auswahl`), sofern dort
ein Worker aktiv ist; andernfalls greift der erste aktive Zugang mit
konfiguriertem Worker (analog zu Ethik, Gedaechtnis und Suchzusammenfassung),
und erst danach faellt er auf den Ein-Modell-Betrieb zurueck. Welches
Modell darauf arbeitet (``worker_model`` oder der Ein-Modell-Fallback),
entscheidet der Sendepfad je Segment, nicht diese Datei.
"""

from __future__ import annotations

import logging
from uuid import uuid4

from sqlalchemy.orm import Session

from models import AiActionProposal, AiConversation, AiProject, AiRun, User
# Die Kanaele der **Meldestelle**, nicht die der stehenden Auftraege. Der Wert
# wandert von hier in den Worker-Rahmen und wird am Ende von
# `ai_meldestelle.melden` verbraucht; deren Liste ist bewusst eine eigene Kopie,
# „damit eine dortige Erweiterung nicht stillschweigend hier gilt"
# (models/ai_meldung.py). Wer hier gegen `ai_task.KANAELE` prueft, macht diese
# Trennung zur Falle: ein dort ergaenzter Kanal kaeme durch, das Gehirn sagte
# dem Benutzer die Zustellung darueber zu — und `melden` fiele still auf 'chat'
# zurueck. Beide Listen sind heute gleich; das ist kein Vertrag, sondern Zufall.
from models.ai_meldung import KANAELE
from models.ai_run import BEENDET
from services.ai_latency_metrics import measure

logger = logging.getLogger(__name__)


#: Grenzen der Argumente. Der Auftragstext ist die einzige Wissensquelle des
#: Workers und muss auch ausfuehrliche Briefings (z. B. Tabellen, Vorgaben)
#: tragen koennen, ohne das Kontextfenster mit Endlostext zu fluten.
MAX_AUFTRAG_CHARS = 16_000
MAX_TITEL_CHARS = 120

#: Wie lange `wait_until` einen Lauf hoechstens parkt. Eine Woche deckt
#: "pruef das am Wochenende" ab; was laenger warten soll, ist kein Auftrag
#: mehr, sondern ein stehender Auftrag (`propose_task_set`) — der hat einen
#: Zeitplan und ueberlebt beliebig lange.
WAIT_MIN_MINUTEN = 1
WAIT_MAX_MINUTEN = 7 * 24 * 60


def aktive_worker(db: Session, *, user_id: int) -> list[AiRun]:
    """Die nicht beendeten Worker-Laeufe eines Benutzers.

    Geparkte (`waiting_*`) zaehlen mit: ein wartender Langlaeufer ist ein
    offener Auftrag, kein freier Platz. Genau diese Zaehlung traegt den
    Betreiber-Deckel — und die Worker-Liste der Oberflaeche.
    """
    return (
        db.query(AiRun)
        .join(AiConversation, AiConversation.id == AiRun.conversation_id)
        .filter(
            AiConversation.kind == "worker",
            AiRun.user_id == user_id,
            AiRun.status.notin_(BEENDET),
        )
        .order_by(AiRun.created_at.asc())
        .all()
    )


def _freigabe_fehlt(db, user, anbieter) -> bool:
    """Der Worker haelt dieselbe Modellfreigabe ein wie der Chat.

    Sonst waere der Hintergrundlauf ein Nebenweg um die Stufenpruefung: ein
    Konto mit enger Modellfreigabe koennte dort trotzdem jedes Modell nutzen.
    """
    from services import ai_limit_service

    if anbieter is None:
        return False
    erlaubt = ai_limit_service.resolve_effective_allowed_models(db, user)
    if erlaubt is None:
        return False
    modelle = erlaubt.get(int(anbieter.id))
    if modelle is None:
        return True
    modell = (anbieter.worker_model or anbieter.default_model or "").strip()
    return "*" not in modelle and modell not in modelle


def _text(arguments: dict, feld: str, maximum: int) -> str | None:
    """Nachsichtig lesen: Rand-Leerzeichen weg, leer heisst „nicht angegeben"."""
    wert = arguments.get(feld)
    if wert is None:
        return None
    text = str(wert).strip()
    if not text:
        return None
    return text[:maximum]


def _projekt_des_laufs(
    db: Session, user: User, conversation_id: str | None
) -> str | None:
    """Das Projekt des aufrufenden Laufs, wenn es dem Benutzer gehört.

    Eine fremde oder gelöschte Kennung wird zu ``None``: der Auftrag läuft
    dann ohne Projektbezug weiter, statt an einer Vererbung zu scheitern, die
    er nicht beeinflussen kann.
    """
    if not conversation_id:
        return None
    eltern = db.get(AiConversation, conversation_id)
    if eltern is None or eltern.user_id != user.id or not eltern.project_id:
        return None
    from services import ai_project_service
    from services.ai_project_errors import AiProjectError

    try:
        projekt = ai_project_service.get_project(db, user, eltern.project_id)
    except AiProjectError:
        return None
    return projekt.id


def aktiver_auftrag_im_projekt(
    db: Session, project_id: str
) -> tuple[AiRun, AiConversation] | None:
    """Der erste nicht beendete Worker, der an diesem Projekt arbeitet.

    Projektweit und nicht je Benutzer: an einem Team-Projekt koennen mehrere
    Mitglieder Auftraege stellen, und zwei schreibende Auftraege am selben
    Dateibaum sind genau der Wettlauf, den die Sperre verhindert.
    """
    zeile = (
        db.query(AiRun, AiConversation)
        .join(AiConversation, AiConversation.id == AiRun.conversation_id)
        .filter(
            AiConversation.project_id == project_id,
            AiConversation.kind == "worker",
            AiRun.status.notin_(BEENDET),
        )
        .order_by(AiRun.created_at.asc())
        .first()
    )
    return (zeile[0], zeile[1]) if zeile is not None else None


def worker_start(
    db: Session, *, user: User, arguments: dict, herkunft: str = "panel",
    familie: str | None = None, docs_document_uid: str | None = None,
    docs_team_id: int | None = None, conversation_id: str | None = None,
    project_id: str | None = None,
) -> dict:
    """Deklariert einen Auftrag: eigenes Fenster, eigener Lauf, sofort zurueck.

    Gibt bei allem, was kein Programmierfehler ist, ein **Ergebnis** zurueck
    statt zu werfen: „Deckel erreicht" oder „kein Anbieter" sind Antworten,
    die das Gehirn dem Menschen erklaeren soll — eine Ausnahme wuerde als
    Werkzeugfehler im Verlauf landen und nichts erklaeren (Nachsicht am
    Werkzeugrand: ein Formfehler kostet eine Runde, nie die Antwort).

    ``herkunft`` ist die Welt des beauftragenden Laufs und wird **vererbt**.
    Sie stand hier bis zum 22.08.2026 nicht, und der Auftrag fiel damit auf
    den Standardwert "panel": `herkunft_schnitt` nahm ihm alle
    Desktop-Werkzeuge, `ai_prompt.build` liess den DESKTOP-Block weg, und auf
    "wie voll ist meine C-Platte" meldete er, er koenne auf den Rechner des
    Benutzers nicht zugreifen. Weil das Gehirn damals selbst keine
    Desktop-Werkzeuge hatte, waren sie im Gehirn/Worker-Betrieb vollstaendig
    unerreichbar.

    Seit dem 23.08.2026 sieht das Gehirn selbst hin (`GEHIRN_DESKTOP`), aber
    die Vererbung bleibt tragend: Dateien und Aufraeumen gehoeren weiterhin
    dem Worker, und ohne die Herkunft haette er sie nicht.

    Der Wert kommt aus dem Laufzustand des Aufrufers und niemals aus
    ``arguments``: was das Modell schreiben kann, ist keine Tatsache ueber die
    Welt, aus der es spricht.

    ``familie`` ist die zweite Hälfte derselben Vererbung und wird genauso
    weitergereicht. Die Herkunft sagt „aus der App", die Familie sagt „aus
    **dieser** App" — und ohne sie erbt der Auftrag zwar die
    Desktop-Werkzeuge, seine Aufträge holt aber wieder der Rechner ab, der
    zuerst fragt (`desktop_job_service.naechster`). Weil `worker_antwort` die
    Familie des Vorgängerlaufs weiterreicht, ist dieser Aufruf hier die
    **einzige** Stelle, an der ein Worker-Fenster sie je bekommt: fehlte sie
    hier, bliebe sie in jeder Fortsetzung des Auftrags leer.
    """
    with measure("ai_worker", "worker_start"):
        return _worker_start_impl(
            db,
            user=user,
            arguments=arguments,
            herkunft=herkunft,
            familie=familie,
            docs_document_uid=docs_document_uid,
            docs_team_id=docs_team_id,
            conversation_id=conversation_id,
            project_id=project_id,
        )


def _worker_start_impl(
    db: Session, *, user: User, arguments: dict, herkunft: str = "panel",
    familie: str | None = None, docs_document_uid: str | None = None,
    docs_team_id: int | None = None, conversation_id: str | None = None,
    project_id: str | None = None,
) -> dict:
    from services import ai_run_service, ai_worker_limits, permission_service
    from services.ai_action_service import AiActionValidationError

    # Dieselbe Pruefung wie am Angebot — hier verbindlich. Das Angebot ist
    # eine Bitte, keine Zusage (Muster der Memory-Handler).
    if not permission_service.has_global_permission(db, user, "ai.background.use"):
        raise AiActionValidationError("Hintergrund-Worker sind nicht erlaubt")

    auftrag = _text(arguments, "auftrag", MAX_AUFTRAG_CHARS)
    if not auftrag:
        raise AiActionValidationError("worker_start braucht einen Auftragstext")
    titel = _text(arguments, "titel", MAX_TITEL_CHARS) or auftrag[:MAX_TITEL_CHARS]
    kanal = _text(arguments, "kanal", 16) or "chat"
    if kanal not in KANAELE:
        raise AiActionValidationError(
            "Unbekannter Meldekanal. Zulässig sind: " + ", ".join(KANAELE)
        )

    # **Zählen und Anlegen unter einer Sperre.** Das Gehirn ruft die Werkzeuge
    # einer Welle nebenläufig auf, bis zu acht gleichzeitig und jedes in einer
    # eigenen Sitzung: zwei `worker_start` derselben Runde sähen ohne diese
    # Zeile beide denselben freien Platz und belegten ihn beide. Dieselbe
    # Zeilensperre wie in `ai_usage_service.reserve_ai_usage` — sie
    # serialisiert den Abschnitt.
    db.query(User.id).filter(User.id == user.id).with_for_update().one()
    deckel = ai_worker_limits.max_worker_je_benutzer()
    laufend = aktive_worker(db, user_id=user.id)
    if len(laufend) >= deckel:
        return {
            "started": False,
            "reason": "worker_limit",
            "detail": (
                f"Es laufen bereits {len(laufend)} Aufträge — mehr als {deckel} "
                "gleichzeitig sind nicht vorgesehen. Sag dem Benutzer, welche "
                "laufen, und biete an, einen abzubrechen oder zu warten."
            ),
        }

    from services import ai_chat_service, ai_context_window, ai_limit_service, ai_model_catalog, ai_provider_service, ai_router_service

    anbieter = ai_provider_service.worker_anbieter(db, user)
    effective_limits = ai_limit_service.resolve_effective_limits(db, user)
    is_router_anbieter = ai_router_service.is_router_provider(anbieter)
    parent_routed = False
    if conversation_id and not is_router_anbieter and not effective_limits.router_only:
        parent_run = (
            db.query(AiRun)
            .filter(AiRun.conversation_id == conversation_id)
            .order_by(AiRun.created_at.desc(), AiRun.id.desc())
            .first()
        )
        if parent_run is not None:
            parent_routed = isinstance(
                ai_run_service.zustand_lesen(parent_run).get("routing"), dict
            )

    should_route = (
        parent_routed
        or is_router_anbieter
        or bool(effective_limits.router_only)
    )

    if not should_route and _freigabe_fehlt(db, user, anbieter):
        return {
            "started": False,
            "reason": "kein_anbieter",
            "detail": (
                "Dieses Konto darf den hinterlegten KI-Zugang nicht nutzen. "
                "Sag dem Benutzer, dass die Modellfreigabe das Modell nicht "
                "umfasst, und erledige den Auftrag nicht im Hintergrund."
            ),
        }

    worker_requested_model: str | None = None
    worker_routing_meta: dict | None = None

    if anbieter is None and not should_route:
        return {
            "started": False,
            "reason": "kein_anbieter",
            "detail": (
                "Es ist kein eindeutiger KI-Zugang bestimmbar. Der Auftrag "
                "kann nicht im Hintergrund laufen — erledige ihn in diesem "
                "Gespräch oder bitte den Betreiber, einen Zugang einzurichten."
            ),
        }

    # Das Projekt erbt der Auftrag vom aufrufenden Lauf — wie Herkunft und
    # Familie, und ebenso aus dem Laufzustand statt aus den Argumenten. Die
    # Kennung kommt aus der Unterhaltung, nicht aus dem Modell: was ein Modell
    # schreiben kann, ist keine Tatsache über die Welt, aus der es spricht.
    project_id = project_id or _projekt_des_laufs(db, user, conversation_id)

    if should_route:
        stufe_vorab = anbieter.worker_reasoning_effort if anbieter is not None else None
        routed = ai_router_service.resolve_route_for_text(
            db,
            user=user,
            text=auftrag,
            has_images=False,
            reasoning=bool(stufe_vorab),
            history_len=0,
        )
        if routed is None:
            return {
                "started": False,
                "reason": "kein_anbieter",
                "detail": (
                    "Der Singra KI-Router hat derzeit kein verfügbares Zielmodell "
                    "für diesen Auftrag."
                ),
            }
        anbieter, worker_requested_model, worker_routing_meta = routed

    # Der Auftrag behaelt den gewaehlten Anbieter. Ohne Worker-Modell
    # verwendet der Sendepfad dessen default_model.
    if anbieter.requires_api_key and not anbieter.operator_api_key_encrypted:
        return {
            "started": False,
            "reason": "kein_schluessel",
            "detail": "Am KI-Zugang fehlt der Schlüssel des Betreibers.",
        }

    if project_id:
        # Die Projektzeile sperren, bevor geprueft wird: zwei gleichzeitige
        # Starts — auch von zwei Teammitgliedern — saehen sonst beide keinen
        # laufenden Auftrag und legten zwei an. Dieselbe Reihenfolge wie beim
        # Benutzerdeckel (erst sperren, dann lesen), nur auf der Projektzeile.
        gesperrt = (
            db.query(AiProject.id)
            .filter(AiProject.id == project_id)
            .with_for_update()
            .first()
        )
        if gesperrt is None:
            # Zwischen Lesen und Sperren geloescht: ohne Projekt kein Bezug.
            project_id = None
    if project_id:
        laufend = aktiver_auftrag_im_projekt(db, project_id)
        if laufend is not None:
            _, fenster = laufend
            projekt = db.get(AiProject, project_id)
            name = str(projekt.name) if projekt is not None else project_id
            return {
                "started": False,
                "reason": "project_busy",
                "detail": (
                    f"Am Projekt {name!r} arbeitet bereits "
                    f"der Auftrag {fenster.title!r} (worker_id={fenster.id}). "
                    "Warte auf sein Ergebnis oder brich ihn mit worker_cancel ab; "
                    "zwei schreibende Auftraege am selben Projekt wuerden sich "
                    "gegenseitig ueberschreiben."
                ),
            }

    # Nur geflusht, nicht committet: ein Commit hier gäbe die Benutzersperre
    # frei, bevor der neue Lauf überhaupt existiert — genau in dem Fenster,
    # das die Sperre schließen soll. Den einen Commit setzt `lauf_beginnen`
    # am Ende, und der schließt dann Fenster und Lauf gemeinsam ab.
    fenster = ai_chat_service.worker_unterhaltung_anlegen(
        db,
        user,
        titel,
        project_id=project_id,
        parent_conversation_id=conversation_id,
    )
    db.flush()

    # Dokumentkontext: die UID kommt aus dem Laufkontext (Server-Injektion),
    # nicht aus einem Modellargument. Rechte werden hier erneut geprueft.
    docs_document_uid = str(docs_document_uid or "") or None
    if docs_document_uid:
        from services.docs_service import DocsService
        from services.docs_collab_service import DocsCollabService

        if not DocsCollabService.module_enabled():
            raise AiActionValidationError("Das Dokumente-Modul ist deaktiviert")
        if not permission_service.has_global_permission(db, user, "docs.use") or not permission_service.has_global_permission(db, user, "ai.docs.use"):
            raise AiActionValidationError("Dokumente sind fuer Singra nicht freigegeben")
        zugriff = DocsService.access(db, user, docs_document_uid)
        fenster.document_id = zugriff.document.id
        docs_team_id = zugriff.document.team_id

    # Spaeter Import: `ai_stream_service` importiert `ai_action_service`, und
    # der Dispatch dort ruft dieses Modul — ein Import am Dateikopf waere der
    # naechste Zyklus.
    from services.ai_stream_service import lauf_beginnen

    # Die Denkstufe der Worker legt der Betreiber am Zugang fest; ``None``
    # heisst „nicht nachdenken" — derselbe Standard wie bei jedem
    # unbeaufsichtigten Lauf. Geklemmt wird sie je Segment gegen das dann
    # geltende Modell (nie teurer, nie unbekannt), nicht hier.
    stufe = anbieter.worker_reasoning_effort
    worker_context_chars: int | None = None
    worker_modell_sieht: bool | None = None
    try:
        ziel_modell_id = (
            worker_requested_model
            or getattr(anbieter, "worker_model", None)
            or anbieter.default_model
            or ""
        )
        cached_modell = ai_model_catalog.cached_finde(
            anbieter.provider_kind,
            ziel_modell_id,
            provider=anbieter,
        )
        if cached_modell is not None:
            deckel_tokens = ai_limit_service.resolve_context_ceiling(db, user)
            fenster_cached = ai_context_window.aus_modell(cached_modell, deckel_tokens)
            if fenster_cached.bekannt:
                worker_context_chars = fenster_cached.zeichen
            worker_modell_sieht = fenster_cached.sieht
    except Exception:
        pass

    run, fehler = lauf_beginnen(
        db,
        user=user,
        conversation=fenster,
        provider=anbieter,
        request_id=uuid4(),
        content=auftrag,
        reasoning=bool(stufe),
        reasoning_effort=stufe,
        context_chars=worker_context_chars,
        herkunft=herkunft,
        familie=familie,
        # Eine Vorfallsmeldung gehoert ins Gespraech mit dem Menschen, nicht
        # in einen Auftrag — sonst gaelte sie als besprochen, ohne dass je
        # jemand sie gesehen hat (dasselbe Argument wie bei den Aufgaben).
        guardian_briefing_unterdruecken=True,
        unbeaufsichtigt=True,
        docs_document_uid=docs_document_uid,
        docs_team_id=docs_team_id,
        modell_sieht=worker_modell_sieht,
        requested_model=worker_requested_model,
        routing_meta=worker_routing_meta,
        worker_rahmen={
            "conversation_id": fenster.id,
            "titel": titel,
            "kanal": kanal,
        },
    )
    if run is None:
        # Das eben angelegte Fenster wieder wegraeumen: ohne Lauf ist es in
        # keiner Liste sichtbar, aber jeder gescheiterte Versuch liesse sonst
        # eine Leiche zurueck. Weil es nur geflusht ist, genügt das
        # Zurücknehmen der Transaktion — ein `db.delete` auf einem Objekt,
        # das `lauf_beginnen` in seinen Fehlerzweigen bereits weggerollt hat,
        # würde stattdessen selbst werfen.
        db.rollback()
        return {
            "started": False,
            "reason": (fehler or ("unbekannt",))[0],
            "detail": (
                "Der Lauf konnte nicht angelegt werden — meist ist das "
                "Kontingent erschoepft. Sag dem Benutzer ehrlich, dass der "
                "Auftrag gerade nicht laufen kann."
            ),
        }

    if not ai_run_service.anlauf(db, run):
        return {
            "started": False,
            "reason": "no_runtime",
            "detail": "Es läuft keine Anwendung, die den Auftrag tragen könnte.",
        }

    logger.info(
        "Worker gestartet (worker_id=%s, run_id=%s, kanal=%s)",
        fenster.id, run.id, kanal,
    )
    return {
        "started": True,
        "worker_id": fenster.id,
        "titel": titel,
        "kanal": kanal,
        "detail": (
            "Der Auftrag läuft jetzt im Hintergrund. Das Ergebnis kommt als "
            "Meldung, sobald es fertig ist — versprich dem Benutzer nichts "
            "über die Dauer."
        ),
    }


def worker_antwort(db: Session, *, user: User, arguments: dict) -> dict:
    """Gibt die Antwort des Benutzers an einen fragenden Auftrag zurueck.

    Mechanisch ist das die Abloesung aus dem Dauerchat, nur im Worker-Fenster:
    `lauf_beginnen` legt dort eine neue Benutzernachricht an,
    `vorgaenger_abloesen` ueberholt den auf ``waiting_user`` geparkten Lauf und
    vererbt ihm die Schleifensignaturen — genau so, wie eine getippte Antwort
    im Dauerchat eine Rueckfrage beantwortet. Der ueberholte Lauf endet als
    ``superseded`` und meldet nichts (die Meldestelle uebergeht diesen Grund).

    Kein Deckel: die Antwort setzt einen bestehenden Auftrag fort, sie
    beginnt keinen neuen.
    """
    from services import ai_run_service, permission_service
    from services.ai_action_service import AiActionValidationError

    if not permission_service.has_global_permission(db, user, "ai.background.use"):
        raise AiActionValidationError("Hintergrund-Worker sind nicht erlaubt")

    worker_id = _text(arguments, "worker_id", 36)
    if not worker_id:
        raise AiActionValidationError("worker_antwort braucht eine worker_id")
    antwort = _text(arguments, "antwort", MAX_AUFTRAG_CHARS)
    if not antwort:
        raise AiActionValidationError("worker_antwort braucht die Antwort des Benutzers")

    fenster = db.get(AiConversation, worker_id)
    if fenster is None or fenster.kind != "worker" or fenster.user_id != user.id:
        raise AiActionValidationError("Worker nicht gefunden")

    juengster = (
        db.query(AiRun)
        .filter(AiRun.conversation_id == fenster.id)
        .order_by(AiRun.created_at.desc(), AiRun.id.desc())
        .first()
    )
    if juengster is None or juengster.status in BEENDET:
        return {
            "delivered": False,
            "worker_id": fenster.id,
            "reason": "schon_beendet",
            "detail": (
                "Dieser Auftrag läuft nicht mehr — die Antwort kann ihn "
                "nicht mehr erreichen. Sag das dem Benutzer ehrlich."
            ),
        }

    # Der Auftrag bleibt auf seinem Zugang. Erst wenn der zwischenzeitlich
    # weg oder abgeschaltet ist, gilt der Erbweg von `worker_start`.
    from models import AiProvider
    from services import ai_limit_service, ai_provider_service, ai_router_service

    anbieter = (
        db.get(AiProvider, juengster.provider_id) if juengster.provider_id else None
    )
    if anbieter is None or not anbieter.enabled:
        anbieter = ai_provider_service.worker_anbieter(db, user)

    alter_zustand = ai_run_service.zustand_lesen(juengster)
    effective_limits = ai_limit_service.resolve_effective_limits(db, user)
    should_route = (
        isinstance(alter_zustand.get("routing"), dict)
        or ai_router_service.is_router_provider(anbieter)
        or bool(effective_limits.router_only)
    )

    worker_requested_model: str | None = None
    worker_routing: dict | None = None
    if should_route:
        stufe_vorab = anbieter.worker_reasoning_effort if anbieter is not None else None
        prev_tier = (
            alter_zustand["routing"].get("tier")
            if isinstance(alter_zustand.get("routing"), dict)
            else None
        )
        routed = ai_router_service.resolve_route_for_text(
            db,
            user=user,
            text=antwort,
            has_images=False,
            reasoning=bool(stufe_vorab),
            history_len=0,
            min_tier=prev_tier,
        )
        if routed is None:
            return {
                "delivered": False,
                "worker_id": fenster.id,
                "reason": "kein_anbieter",
                "detail": "Der Singra KI-Router hat derzeit kein verfügbares Zielmodell.",
            }
        anbieter, worker_requested_model, worker_routing = routed
    elif anbieter is None:
        return {
            "delivered": False,
            "worker_id": fenster.id,
            "reason": "kein_anbieter",
            "detail": "Es ist kein KI-Zugang bestimmbar, der die Antwort tragen könnte.",
        }
    elif _freigabe_fehlt(db, user, anbieter):
        return {
            "delivered": False,
            "worker_id": fenster.id,
            "reason": "kein_anbieter",
            "detail": (
                "Die Modellfreigabe dieses Kontos umfasst den Zugang nicht, der "
                "die Antwort tragen sollte."
            ),
        }

    if anbieter.requires_api_key and not anbieter.operator_api_key_encrypted:
        return {
            "delivered": False,
            "worker_id": fenster.id,
            "reason": "kein_schluessel",
            "detail": "Am KI-Zugang fehlt der Schlüssel des Betreibers.",
        }

    # Der Rahmen des Vorgaengers traegt Kanal und Titel — die Antwort aendert
    # daran nichts.
    alter_rahmen = alter_zustand.get("worker")
    if not isinstance(alter_rahmen, dict):
        alter_rahmen = {}
    # Die Herkunft gehoert dem **Fenster**, nicht dem einzelnen Lauf: ein
    # Auftrag, der aus der App kam, bleibt ein Auftrag aus der App, auch wenn
    # die Antwort darauf im Panel getippt wird. Steht der Rechner dann nicht
    # bereit, verfaellt sein Auftrag mit einer benannten Frist — das ist die
    # ehrlichere Auskunft als ein Worker, dem seine Werkzeuge mitten im
    # Vorgang abhandenkommen.
    # Und mit ihr das **Gerät**. Die Herkunft sagt „aus der App", die Familie
    # sagt „aus dieser App": ohne sie verlöre der Auftrag beim Übergang ans
    # Gerät genau die Bindung, die ihn zum richtigen Rechner bringt, und der
    # nächste Blick auf den Bildschirm ginge wieder an den, der zuerst fragt
    # (`desktop_job_service.naechster`). Sie gehört demselben Fenster wie die
    # Herkunft und aus demselben Grund.
    from services.ai_stream_service import (
        familie_aus_zustand,
        herkunft_aus_zustand,
        lauf_beginnen,
    )

    herkunft = herkunft_aus_zustand(alter_zustand)
    familie = familie_aus_zustand(alter_zustand)

    stufe = anbieter.worker_reasoning_effort
    run, fehler = lauf_beginnen(
        db,
        user=user,
        conversation=fenster,
        provider=anbieter,
        request_id=uuid4(),
        content=antwort,
        reasoning=bool(stufe),
        reasoning_effort=stufe,
        context_chars=None,
        herkunft=herkunft,
        familie=familie,
        guardian_briefing_unterdruecken=True,
        unbeaufsichtigt=True,
        requested_model=worker_requested_model,
        routing_meta=worker_routing,
    )
    if run is None:
        return {
            "delivered": False,
            "worker_id": fenster.id,
            "reason": (fehler or ("unbekannt",))[0],
            "detail": (
                "Die Antwort konnte den Auftrag nicht erreichen — meist ist "
                "das Kontingent erschoepft. Sag dem Benutzer ehrlich Bescheid."
            ),
        }

    # Der Rahmen erst nach `lauf_beginnen` — dieselbe Reihenfolge wie bei
    # `worker_start`, und mit denselben Feldern wie beim Vorgaenger.
    zustand = ai_run_service.zustand_lesen(run)
    zustand["worker"] = {
        "conversation_id": fenster.id,
        "titel": str(alter_rahmen.get("titel") or fenster.title or "Auftrag"),
        "kanal": str(alter_rahmen.get("kanal") or "chat"),
    }
    ai_run_service.zustand_schreiben(run, zustand)
    db.commit()

    if not ai_run_service.anlauf(db, run):
        return {
            "delivered": False,
            "worker_id": fenster.id,
            "reason": "no_runtime",
            "detail": "Es läuft keine Anwendung, die den Auftrag tragen könnte.",
        }

    logger.info("Worker-Antwort zugestellt (worker_id=%s, run_id=%s)", fenster.id, run.id)
    return {
        "delivered": True,
        "worker_id": fenster.id,
        "detail": (
            "Die Antwort ist beim Auftrag angekommen; er arbeitet damit "
            "weiter und meldet sich mit dem Ergebnis."
        ),
    }


def worker_cancel(db: Session, *, user: User, arguments: dict) -> dict:
    """Faengt einen Auftrag wieder ein: alle offenen Laeufe seines Fensters enden.

    Der Abbruch ist derselbe wie beim Abloesen eines Vorgaengers: Zeile auf
    ``cancelled``, asyncio-Aufgabe anhalten, Arbeitsgedaechtnis leeren. Ein
    ``waiting_user``-Worker gilt hier **nicht** als beantwortet — der Mensch
    hat abgebrochen, nicht geantwortet.
    """
    from services import ai_run_service, permission_service
    from services.ai_action_service import AiActionValidationError

    if not permission_service.has_global_permission(db, user, "ai.background.use"):
        raise AiActionValidationError("Hintergrund-Worker sind nicht erlaubt")

    worker_id = _text(arguments, "worker_id", 36)
    if not worker_id:
        raise AiActionValidationError("worker_cancel braucht eine worker_id")

    fenster = db.get(AiConversation, worker_id)
    # Eine fremde oder falsche ID bekommt dieselbe Antwort wie eine
    # nichtexistente: wem das Fenster nicht gehoert, dem gegenueber existiert
    # es nicht.
    if fenster is None or fenster.kind != "worker" or fenster.user_id != user.id:
        raise AiActionValidationError("Worker nicht gefunden")

    offene = [
        run
        for run in db.query(AiRun)
        .filter(AiRun.conversation_id == fenster.id, AiRun.status.notin_(BEENDET))
        .all()
    ]
    if not offene:
        return {
            "cancelled": False,
            "worker_id": fenster.id,
            "reason": "schon_beendet",
            "detail": "Dieser Auftrag läuft nicht mehr.",
        }

    for run in offene:
        run.status = "cancelled"
        run.stop_reason = "worker_cancel"
        run.wake_at = None
        ai_run_service.aufgabe_abbrechen(run.id)
        ai_run_service.arbeitsspeicher_leeren(run)

    # Offene Karten dieses Fensters gehen mit. Seit ein Worker auf
    # `waiting_confirmation` parkt (22.08.2026), hinterlaesst jeder Abbruch
    # sonst einen Vorschlag auf 'proposed' — und "brich den Auftrag ab" hiesse
    # dann, dass ein Klick Tage spaeter genau das doch noch tut. `expired`
    # statt eines neuen Status: die Gelegenheit zur Bestaetigung ist vorbei,
    # und genau das heisst der Wert.
    zurueckgenommen = (
        db.query(AiActionProposal)
        .filter(
            AiActionProposal.conversation_id == fenster.id,
            AiActionProposal.status.in_(("proposed", "confirmed")),
        )
        .all()
    )
    for vorschlag in zurueckgenommen:
        vorschlag.status = "expired"
        vorschlag.confirmation_token_hash = None
        vorschlag.error_code = "worker_cancel"
    db.commit()

    logger.info(
        "Worker abgebrochen (worker_id=%s, laeufe=%d, vorschlaege=%d)",
        fenster.id, len(offene), len(zurueckgenommen),
    )
    return {
        "cancelled": True,
        "worker_id": fenster.id,
        "detail": "Der Auftrag wurde angehalten.",
    }
