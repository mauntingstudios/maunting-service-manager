# Tägliche Tagesplanung durch die KI

Stand: 15.12.2026. Idee von Maik: Eine KI soll proaktiv jeden Tag vor dem
Start den Tag planen, also Kalender, Notizen und Aufgaben lesen, Erinnerungen
aus dem Gedächtnis holen und den Nutzer über den Tagesplan benachrichtigen.
Dieser Ablauf ist heute noch nicht möglich. Die vorhandenen Bausteine tragen
einen täglichen Bericht, aber keinen vollständigen Tagesplan.

## Was schon da ist

- Wiederkehrende KI-Aufträge (`backend/models/ai_task.py`): Planarten `daily`,
  `interval` und `once`, Uhrzeit, Wochentage, IANA-Zeitzone und Zustellkanal
  `chat`, `email` oder `both`. Pro Benutzer sind höchstens 20 Aufgaben erlaubt,
  das kürzeste Intervall liegt bei einer Stunde (`backend/services/ai_task_service.py`).
- Hintergrundlauf: Der Scheduler prüft alle 60 Sekunden fällige Aufgaben
  (`backend/services/scheduler_service.py`) und startet über
  `ai_task_service.aufgabenlauf_starten` einen echten KI-Lauf mit Anbieter,
  Modell, Werkzeugen und eigenem Aufgabenfenster.
- Lesewerkzeuge im Aufgabenlauf: `AUFGABEN_LESEN` enthält unter anderem
  `email_search`, `email_read`, `calendar_read`, `search_docs`, `read_docs`,
  `news_read` und `list_tasks` (`backend/services/ai_tool_registry.py`).
- Gedächtnisabruf: Der Kontextbau ruft bei erteiltem `ai.memory.use` passende
  Erinnerungen ab (`backend/services/ai_context_service.py`,
  `ai_gedaechtnis_abruf`).
- E-Mail-Bericht: `backend/services/ai_task_report.py` verschickt den
  Abschlussbericht per Mail, wenn der Kanal `email` oder `both` ist und der
  Lauf nicht mit `[KEINE_MELDUNG]` endet.

## Was fehlt

- Notizen: `notes_read` fehlt in `AUFGABEN_LESEN`. Das Werkzeug existiert
  (`backend/services/ai_tools/personal_tools.py`), wird in Aufgabenläufen aber
  nicht angeboten.
- Benachrichtigung: Bei Aufgabenende gibt es weder Push noch In-App-Meldung.
  Bei Kanal `chat` bleibt das Ergebnis im Aufgabenfenster, und
  `ai_meldestelle.lauf_beendet` überspringt Aufgaben bewusst
  (`backend/services/ai_meldestelle.py`). Der Aufgabenbericht verschickt nur Mail.
- Gedächtnis über Tage: Der Gedächtnisschreiber merkt nur Gespräche der Arten
  `primary` und `docs` vor (`ai_gedaechtnis_schreiber.vormerken`). Aufgaben
  laufen im Fenster `kind="worker"` (`ai_chat_service`), deshalb lernt der
  Schreiber aus Aufgabenläufen nichts.
- Autonomie-Prüfung: `aufgabenlauf_starten` verlangt `darf_handeln` (Recht
  `ai.autonomous.use` plus aktive `AiAutonomyGrant`) für jede Aufgabe, auch für
  reine Berichtsaufträge `kind="report"`. Ohne Freigabe wird die Aufgabe mit
  Grund `autonomie_entzogen` stillgelegt.
