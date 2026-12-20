# Monitoring, Wartungsmodus und öffentliche Statusseiten

Diese Seite beschreibt das Monitoring-Modul (Phase 4): was es prüft, welche
Schalter und Rechte es gibt, wie Pass-Stufen die Kontingente bestimmen, wie der
Wartungsmodus für Kunden und Betreiber abläuft und wie öffentliche Statusseiten
mit eigener Domain betrieben werden. Die englische Fassung liegt unter
[docs/monitoring.md](../monitoring.md).

Das Modul hat zwei Bereiche, die dieselben Tabellen, dieselbe Proben-Pipeline,
dieselbe Alarmlogik und denselben Statusseiten-Renderer nutzen:

- **Betreiber-Monitoring** (`monitoring_operator_enabled`): überwacht die eigene
  Infrastruktur (Panel-Dienste, aktive Module, Nodes) und veröffentlicht die
  Betreiber-Statusseite unter `/status`.
- **Kunden-Monitoring** (`monitoring_customer_enabled`): überwacht Ziele der
  Kunden-Server über den Guardian und veröffentlicht je Konto genau eine
  Statusseite unter `/s/<slug>`.

Beide Schalter stehen ab Werk auf `true`. Jeder Bereich lässt sich unabhängig
abschalten.

## Was das Modul prüft

### Betreiber-Ziele

Der panelseitige Prüfer (`monitoring_operator_service`) leitet die Betreiber-Ziele
aus dem aktuellen Zustand von Panel und Nodes ab und synchronisiert sie
idempotent in `monitoring_targets` (`scope = operator`, stabiler `target_key`):

| Gruppe | Prüfpunkte |
| --- | --- |
| Panel-Kern | Panel-API/Web-UI, PostgreSQL, DIS-Sidecar, Festplattenreserve; Redis und `msm-worker` nur, wenn aktiv |
| Module | Maunting Search (SearXNG), Dokumente-Collab (Hocuspocus), Anrufe (LiveKit), Shop; jeweils nur, wenn das Modul aktiv ist. Der Shop gilt erst als gesund, wenn Katalog und öffentliche Richtlinien im Panel-Prozess erreichbar sind |
| Nodes | Agent-Heartbeat und Docker je Node, Erreichbarkeit zusätzlich bei gesetzter `public_ping_url` |

Nicht mehr vorhandene oder deaktivierte Ziele werden abgeschaltet, die Historie
bleibt erhalten. Fällige Prüfungen legt der Scheduler im 30-Sekunden-Takt an.
Der Prüfer verwendet ausschließlich `http`/`https` und TCP; HTTP- und
TCP-Ziele werden mit SSRF-Schutz und DNS-Pinning geprüft, interne Adressen sind
ausgeschlossen.

### Kunden-Ziele und Agent-Proben

Kunden-Ziele hängen an einem Server (`scope = customer`, `server_id`,
`user_id`) und werden vom Guardian-Compiler in die Guardian-Konfiguration
übernommen (`monitoring_checks`). Unterstützt werden die Prüfarten `http`,
`tcp`, `udp_mapping`, `process`, `minecraft_status`, `minecraft_query` und
`source_query`. Das Prüfintervall wird beim Kompilieren auf das Kontingent des
Zielinhabers gedeckelt; deswegen steht im kompilierten Check immer das
wirksame Mindestintervall. Timeouts sind auf 1 bis 30 Sekunden begrenzt.
HTTPS-Ziele werden nicht still auf HTTP umgebogen. Der Guardian-Compiler lässt
sie aus und der Scheduler (`global_monitoring_customer_panel_checks`, alle 30 s)
prüft fällige HTTPS-Ziele panelseitig über `run_panel_customer_https_checks`
mit SSRF-Schutz und DNS-Pinning (nur öffentliche Adressen, Quelle `panel`).
Erfolgsproben ab 1000 ms gelten als `degraded`; die Proben laufen durch
dieselbe Alarmauswertung und Statusvorfall-Logik wie Agent-Proben. Ist der
Kunden-Schalter aus, enthält der Guardian-Payload keine `monitoring_checks`.

Der Agent liefert die Proben beim Sync zurück. Das Panel prüft dabei, dass das
Ziel zum Server und zum Geltungsbereich `customer` gehört; fremde oder
gelöschte Ziele werden verworfen. Doppelte Einsendungen mit derselben
`sample_uid` werden ignoriert.

### Verdichtung und Aufbewahrung

Rohproben werden stündlich zu Stundenwerten und daraus zu Tageswerten
verdichtet (Erfolge, Fehlschläge, Latenz, Wartungsminuten). Drei Einstellungen
steuern die Aufbewahrung:

| Einstellung | Standard | Bereich |
| --- | --- | --- |
| `monitoring_probe_retention_days` | 7 Tage | 1 bis 3650 |
| `monitoring_hourly_retention_days` | 90 Tage | 1 bis 3650 |
| `monitoring_daily_retention_days` | 365 Tage | 1 bis 3650 |

Stundenwerte zählen Ausfall- und Wartungsintervalle über die Stundengrenze
fort, ohne Zeit doppelt zu zählen; dafür wird der letzte Stand vor dem
Auswertungsfenster als Vorgänger geladen. Tageswerte gewichten
Durchschnitts- und p95-Latenz nur mit erfolgreichen Proben
(`success_count`), nicht mit allen Proben. Die Tagesaufbewahrung behält genau
die eingestellte Zahl Kalendertage (Standard 365).

Die öffentliche Uptime-Historie einer Kunden-Seite ist zusätzlich auf
`monitoring_uptime_history_days` des Kontos begrenzt; die Betreiber-Seite zeigt
immer 90 Tage.

## Schalter, Einstellungen und Rechte

### Einstellungen

Alle Werte liegen in den Panel-Einstellungen und werden über
`/api/settings` gelesen und mit `panel.settings.write` geändert:

| Schlüssel | Standard | Bedeutung |
| --- | --- | --- |
| `monitoring_operator_enabled` | `true` | Betreiber-Monitoring, Betreiber-Wartung, `/status` |
| `monitoring_customer_enabled` | `true` | Kunden-Monitoring, Kunden-Wartung, `/s/<slug>` |
| `monitoring_alert_failure_threshold` | `3` | Fehlschläge bis zur Ausfallbestätigung (1 bis 100) |
| `monitoring_alert_recovery_threshold` | `2` | Erfolge bis zur Entwarnung (1 bis 100) |
| `monitoring_alert_cooldown_seconds` | `300` | Mindestabstand zwischen Alarmen je Ziel (0 bis 86400) |
| `monitoring_maintenance_notifications_enabled` | `true` | Start- und Endmeldung je Wartungsfenster |
| `monitoring_status_base_domain` | leer | Betreiber-Basisdomain für Statusseiten-Pfade, automatische Kunden-Subdomains sowie Server- und Shop-Subdomains; leer = nur Pfad-Routen (kein Fallback auf `cloudflare_default_zone`) |
| `monitoring_status_auto_subdomain_enabled` | `false` | Wildcard-DNS/TLS der Betreiber-Basisdomain bestätigt; nur dann wird `<slug>.<zone>` kanonisch |

Ein Ziel oder eine Statusseite kann die drei Alarmwerte mit
`alert_failure_threshold`, `alert_recovery_threshold` und
`alert_cooldown_seconds` überschreiben. Die Reihenfolge ist: Ziel, Statusseite,
globale Einstellung.

Ist ein Modulschalter aus, antworten die zugehörigen Verwaltungsrouten mit
`404` (Lesen/Anlegen, Betreiber-Übersicht und Statusseiten-Verwaltung) oder
`409` mit `monitoring_customer_disabled` bzw. `monitoring_operator_disabled`
(Wartung starten, planen, beenden und absagen). Die passenden KI-Wartungswerkzeuge
werden nicht angeboten, und Vorschläge lassen sich für diesen Bereich weder
anlegen noch ausführen. Die öffentlichen Statusseiten dieses Bereichs liefern
`404` mit `noindex,nofollow`, Embed und Badge ebenso; die Sitemap lässt den
Bereich aus. Kunden- und Betreiber-Wartung prüfen den Schalter auch beim Beenden
oder Absagen eines Fensters. Der andere Bereich bleibt unabhängig erreichbar.

### Rechte

| Recht | Geltung | Umfang |
| --- | --- | --- |
| `monitoring.status_page.manage` | global | eigene Kunden-Statusseite, Domain, Alarmkanäle, Zustellprotokoll und manuelle Vorfälle |
| `monitoring.operator.manage` | global | Betreiber-Statusseite und Domain, Betreiber-Wartung, freie Betreiber-Prüfziele und -Vorfälle, Betreiber-Alarmkanäle, Zugang während Panel-Wartung |
| `server.monitoring.manage` | serverbezogen | Überwachungsziele eines Servers verwalten |
| `server.maintenance.manage` | serverbezogen | Kunden-Wartungsfenster für einen Server starten, planen und beenden |
| `ai.maintenance.manage` | global | KI-Wartungswerkzeuge nutzen (zusätzlich zum jeweiligen Fachrecht) |
| `ai.monitoring.manage` | global | KI-Monitoring-Werkzeuge nutzen (Vorfälle, Prüfziele, Alarmkanäle und Statusseite, zusätzlich zum jeweiligen Fachrecht) |

Owner umgehen die Rechteprüfung. Team-Weitergaben laufen über
`team_server_grants` und bleiben durch die direkten Rechte des Gründers
gedeckelt: Ein Mitglied erhält `server.monitoring.manage` oder
`server.maintenance.manage` nur, solange der Gründer dasselbe Recht auf dem
Server selbst hält. Verliert der Gründer es, erlischt die Weitergabe sofort.
`/api/permissions/me` liefert wirksame Serverrechte daher samt Team-Weitergaben
in `server_keys`; Oberfläche und Desktop-App sehen dieselben Rechte wie der
Server-Endpunkt.

Der Abruf von `/api/monitoring/quota` genügt einem angemeldeten Konto. Die
Statusseiten- und Alarmrouten prüfen zusätzlich das globale Recht; Kunden sehen
nur ihre eigenen Kanäle und Zustellungen, Betreiberrouten sind ausschließlich
für Konten mit `monitoring.operator.manage` erreichbar. Die Betreiber-Übersicht
(`GET /api/monitoring/operator/maintenance`) enthält die Server- und Node-Listen,
die die Oberfläche braucht; für die Betreiber-Wartungsoberfläche genügt damit
`monitoring.operator.manage` ohne `nodes.read` oder `servers.create`. Die Routen
`/api/nodes` und `/api/servers` behalten ihre eigenen Rechte.

### Rollen-Fallback ohne Pass

Ist `passes_enabled` aus, gilt je Konto das großzügigste Monitoring-Kontingent
seiner Rollen (`RoleMonitoringQuota`). Ohne Rollenwert oder ohne passende Rolle
bleibt das Konto unbegrenzt. Owner sind immer unbegrenzt. Die Werte werden über
`GET` und `PUT /api/roles/{role_id}/monitoring-quota` gelesen und gesetzt (für
`PUT` ist zusätzlich `roles.manage` nötig); bei aktivem Pass antwortet `PUT` mit
`409`, weil dann allein die Pass-Stufe zählt. Die Rollenverwaltung zeigt diese
Felder an, solange der Pass aus ist; bei aktivem Pass erscheint nur der Hinweis
auf die Pass-Stufen.

## Pass-Stufen und Kontingente

Bei aktivem Pass liefert die Pass-Stufe die Monitoring-Werte. Die vier
Standardstufen sind:

| Stufe | Mindestintervall | Server | Endpunkte | Eigene Domain | Uptime-Historie | Discord |
| --- | --- | --- | --- | --- | --- | --- |
| Free | 300 s | 2 | 2 | nein | 7 Tage | nein |
| Plus | 60 s | 5 | 5 | ja | 30 Tage | ja |
| Pro | 30 s | 15 | 15 | ja | 90 Tage | ja |
| Max | 15 s | unbegrenzt | unbegrenzt | ja | 365 Tage | ja |

Die Stufenwerte stehen in den `pass_plans`-Spalten `monitoring_min_interval_seconds`,
`monitoring_max_servers`, `monitoring_max_endpoints`,
`monitoring_custom_domain_enabled`, `monitoring_uptime_history_days` und
`monitoring_discord_alerts_enabled` und lassen sich im Admin für Pässe ändern.
Shop-Add-ons der Kategorie `monitoring` erhöhen `monitoring_max_servers` und
`monitoring_max_endpoints` additiv über `extra_monitored_servers` und
`extra_monitoring_endpoints`; `unbegrenzt` bleibt unbegrenzt, und Add-ons
senken nie das Mindestintervall.

Ein Owner erhält das unbeschränkte Kontingent (1 Sekunde Mindestintervall,
keine Mengengrenzen, eigene Domain, 365 Tage Historie, Discord). Das
Mindestintervall wird beim Kompilieren der Guardian-Prüfungen erzwungen. Die
Mengengrenzen und Funktionsflags meldet `GET /api/monitoring/quota` zusammen
mit dem Pass- und Schalterstatus. Die Zielverwaltung setzt die Grenzen beim
Anlegen durch: `monitoring_max_endpoints` zählt alle Kunden-Ziele des Kontos,
`monitoring_max_servers` zählt verschiedene Server-IDs; ein neuer Server zählt
gegen das Server-Limit. Überschreitungen lehnt die API mit `403` und einer
deutschen Meldung ab.

## Zielverwaltung, Vorfälle und Statusseiten-Overrides

Kunden-Ziele werden je Server über folgende Routen verwaltet (Recht
`server.monitoring.manage`, Audit `monitoring.target.create/update/delete`):

- `GET`/`POST /api/monitoring/servers/{server_id}/targets`
- `PUT`/`DELETE /api/monitoring/servers/{server_id}/targets/{target_id}`

Erlaubt sind `http` (nur `http://` oder `https://`), `tcp`, `udp_mapping`,
`process`, `minecraft_status`, `minecraft_query` und `source_query`. Das Setzen
von `public_visible` verknüpft das Ziel mit der eigenen Kunden-Statusseite
(`status_page_id`) bzw. entfernt die Verknüpfung wieder; ausgeblendete Ziele
werden weiter überwacht. Betreiber legen freie Prüfziele (`http` oder `tcp`)
über `GET`/`POST /api/monitoring/operator/targets` und
`PUT`/`DELETE /api/monitoring/operator/targets/{target_id}` an (Recht
`monitoring.operator.manage`); `public_visible` verknüpft sie mit der
Betreiber-Statusseite. Automatisch verwaltete Ziele mit `target_key` sind
schreibgeschützt (`409`). Die Synchronisation setzt verwaltete Betreiber-Ziele
auf `public_visible = true` und verknüpft sie mit der Betreiber-Seite.

Statusvorfälle sind über die API erreichbar:

- `GET /api/monitoring/incidents?scope=customer|operator`
- `POST /api/monitoring/incidents` mit `scope`, `title`, `summary`, `impact`
  und `status`
- `POST /api/monitoring/incidents/{incident_id}/updates` mit `status` und
  `message`
- `DELETE /api/monitoring/incidents/{incident_id}` (Recht wie beim Auflösen,
  Audit `monitoring.incident.delete`)
- `DELETE /api/servers/{server_id}/incidents/{inc_id}` für Guardian-Vorfälle
  (Recht `server.start` wie beim Auflösen, Audit `guardian.incident.delete`,
  Change-Event `recovery`)

Kunden benötigen `monitoring.status_page.manage` und sehen nur ihre eigenen
Vorfälle; Betreiber benötigen `monitoring.operator.manage`. Manuelle Vorfälle
werden mit der jeweiligen Statusseite verknüpft und erscheinen dort wie
automatische Vorfälle; jede Änderung schreibt ein Update in die Timeline und
einen Audit-Eintrag (`monitoring.incident.create/update`). Vorfälle lassen sich
in der Oberfläche und über die KI auch löschen; das Löschen verlangt immer eine
Bestätigung und dieselben Rechte wie das Auflösen. Beim Löschen werden
abhängige Timeline-Updates entfernt und Zustellverweise gelöst; Guardian-
Vorfälle werden samt Zustell-, KI-Notiz- und Reparatureinträgen entfernt.
Automatische
Vorfälle entstehen weiterhin aus der Alarmauswertung, sobald ein öffentliches
Ziel mit Statusseite den Ausfallschwellwert erreicht. Die drei Alarmwerte
(`alert_failure_threshold`, `alert_recovery_threshold`,
`alert_cooldown_seconds`) lassen sich zusätzlich je Statusseite über
`PUT /api/monitoring/status-page` (bzw. die Betreiber-Route) setzen; ein
explizites `null` entfernt den Override.

## Wartungsmodus

Ein Wartungsfenster (`monitoring_maintenance_windows`) unterdrückt Alarme für
seinen Geltungsbereich, zeigt auf den öffentlichen Statusseiten ein
Wartungs-Badge und hält den Guardian von Heilversuchen und Incidents fern.
`operator_note` ist ausschließlich für Betreiber bestimmt und erscheint nie in
öffentlichen Antworten. Jede Wartungsaktion schreibt einen Audit-Eintrag:
`monitoring.maintenance.start`, `.schedule`, `.end` und `.cancel` mit
`target_type = monitoring_maintenance_window` sowie Geltungsbereich, Ziel-IDs und
Restart-Schaltern. Der Eintrag speichert bei API- und KI-Aktionen den handelnden
Benutzer und die Herkunft `direct` oder `ai`; Scheduler-Aktionen (Aktivierung,
automatisches Ende und Abbruch bei ausgeschaltetem Modulschalter) laufen mit
Herkunft `system` ohne Benutzer.

### Kunden-Wartung für einen Server

Voraussetzungen sind `server.maintenance.manage` auf dem Server und der
Kundenschalter. Endpunkte:

- `POST /api/monitoring/servers/{server_id}/maintenance/start`
- `POST /api/monitoring/servers/{server_id}/maintenance/schedule`
- `POST /api/monitoring/servers/{server_id}/maintenance/end`
- `GET /api/monitoring/servers/{server_id}/maintenance`

Optionale Felder sind `title`, `public_reason`, `ends_at` (danach) und
`restart_on_end`. Beim Start wird der Server sofort gestoppt (Lifecycle-Queue
`stop`, gewünschter Zustand `stopped`). Der Guardian erhält den Zustand
`maintenance` mit `operation_id`, Grund und optionalem Endzeitpunkt; es gilt
kein 4-Stunden-Deckel. Der Server bleibt in Wartung, bis das Fenster beendet
wird oder `ends_at` abläuft. Ein geplantes Fenster muss in der Zukunft
beginnen; überschneidende Fenster werden mit `409` abgelehnt. Beim Ende
verschwindet das Badge, der Guardian-Zustand wird entfernt und mit `restart`
lässt sich der Server danach starten. Kunden beenden nur eigene Fenster;
Betreiberfenster auf demselben Server bleiben ihnen verborgen (`404`).

Während des Fensters werden Fehlproben als `maintenance` gespeichert und lösen
weder Alarm noch öffentlichen Vorfall aus. Die Statusseite zeigt das
Wartungs-Badge, den Titel und den öffentlichen Grund. Auf der Kunden-Seite
wirken Server-, Node-, Komponenten- und Panel-Fenster gleichermaßen; auf der
Betreiber-Seite werden Server-Node und Komponenten-Mapping berücksichtigt.
Bleibt die letzte Probe eine Wartungsprobe, zeigen beide Seiten weiter
`Wartung` statt eines Ausfalls. Nach dem Ende zählen neue Fehlproben wieder
normal.

### Betreiber-Wartung

Die Betreiber-Wartung benötigt `monitoring.operator.manage` und den
Betreiber-Schalter. Sie kennt vier Geltungsbereiche:

- **Server**: `POST /api/monitoring/operator/maintenance/servers/{server_id}/start|schedule|end`
- **Node**: `.../nodes/{node_id}/start|schedule|end`; setzt den Node auf
  `maintenance` und stoppt auf Wunsch mit `shutdown_servers` die Server des
  Nodes. Beim Ende werden die Server bei `restart_servers` wieder gestartet. Ein
  geplantes Node-Fenster stoppt die Server bei der Aktivierung mit
  `shutdown_servers` und startet sie beim Ablauf mit `restart_on_end` wieder,
  entsprechend einem manuellen Ende mit `restart_servers`.
- **Komponente**: `.../components/{component_key}/start|schedule|end` mit
  `shop`, `search`, `docs` oder `calls`. Modulziele werden über dasselbe
  Mapping abgedeckt: `module:shop` → `shop`, `module:search` → `search`,
  `module:docs_collab` → `docs`, `module:calls_livekit` → `calls`. Alarme,
  Proben, Rollups und Statusseiten nutzen dieses Mapping.
- **Panel**: `.../panel/start|schedule|end`.

Die Betreiber-Endpunkte treffen nur Betreiberfenster (`user_id IS NULL`), nie
Kundenfenster; Kunden-KI-Werkzeuge beenden nur eigene Fenster.

Die Panel-Wartung aktiviert den Drain mit eigenem Grund. Reguläre Benutzer und
API-Aufrufer erhalten `503` mit `Retry-After` und im JSON den Code
`panel_maintenance`; HTML-Aufrufe bekommen eine Wartungsseite. Konten mit
`monitoring.operator.manage` kommen über Access-Cookie oder Bearer-Token weiter
durch. Freigestellt sind außerdem `/api/auth/*`, `/api/health`, `/api/version`,
`/api/monitoring/maintenance/public`, `/status*`, `/s/*` und `/assets/*`.
Öffentliche Statusseiten und der öffentliche Wartungsstatus bleiben damit
erreichbar. WebSocket-Verbindungen (etwa `/api/events/ws`) lehnt die Middleware
für Nicht-Betreiber mit Close-Code `1013` ab; Betreiber mit
`monitoring.operator.manage` werden auch über das Bearer-Subprotokoll
durchgelassen. Beim Ende wird der Drain entfernt.

Die Betreiber-Wartungsoberfläche liest Server, Nodes und Fenster aus der
Übersicht und braucht nur `monitoring.operator.manage`. Geplante Fenster werden
mit Status und Zeitraum angezeigt und abgesagt statt beendet. End-Dialoge bieten
nur wirksame Schalter an: `restart` für ein aktives Server-Fenster,
`restart_servers` für ein aktives Node-Fenster und keine Restart-Schalter für
Komponenten- oder Panel-Fenster; geplante Fenster zeigen keine Schalter. Der
Wartungsdialog bietet `restart_on_end` nur für Server- und Node-Wartung an.

`GET /api/monitoring/maintenance/public` liefert aktive und geplante Fenster
ohne `operator_note`; die Middleware nutzt denselben Snapshot. Anonym und für
Betreiber erscheinen nur Betreiber-, Panel- und Komponentenfenster; angemeldete
Kunden sehen zusätzlich ausschließlich ihre eigenen Server-Wartungen, nie
Server-IDs oder Namen fremder Konten. Der Scheduler prüft alle 30 Sekunden
fällige und abgelaufene Fenster; wird ein Bereich währenddessen abgeschaltet,
werden fällige geplante Fenster dieses Bereichs abgebrochen.

### Wartung durch die KI

Die KI arbeitet über drei Werkzeuge (`read_maintenance_windows` lesend; die beiden Schreibwerkzeuge nur als Vorschlag mit Bestätigungskarte):

- `read_maintenance_windows` (`global_read`): listet aktive und geplante Wartungsfenster passend zu den eigenen Rechten (`ai.maintenance.manage` zusammen mit `monitoring.operator.manage`, `panel.maintenance.access` oder `server.maintenance.manage`). Träger von `panel.maintenance.access` ohne `monitoring.operator.manage` sehen nur Panel-Fenster ohne `operator_note`.
- `propose_server_maintenance` für Kunden-Server (`start`, `schedule` mit `starts_at` in der Zukunft, `end`, `cancel`); benötigt `ai.maintenance.manage` und `server.maintenance.manage` (irgendwo auf einem Server) sowie den Kunden-Schalter.
- `propose_operator_maintenance` für Server, Nodes, Komponenten und Panel (`start`, `schedule` mit `starts_at` in der Zukunft, `end`, `cancel`); benötigt `ai.maintenance.manage` und `monitoring.operator.manage` sowie den Betreiber-Schalter. Ausnahme: `scope="panel"` mit `action="end"` oder `"cancel"` funktioniert auch bei deaktiviertem Betreiber-Monitoring und ist zusätzlich für Träger von `panel.maintenance.access` (+ `ai.maintenance.manage`) erlaubt.

Beide Schreibwerkzeuge stehen in `ALWAYS_CONFIRM_TOOLS` und verlangen immer einen Klick des Benutzers, auch bei aktivem Autonomiemodus oder im Sprachmodus. Aus Guardian-Heilungswerkzeugen und geplanten KI-Aufgaben sind sie ausgeschlossen. Die Bestätigungskarte zeigt Aktion, Bereich, Ziel sowie `starts_at`/`ends_at`.

Beim Starten oder Planen können optional `create_calendar_event` (`event_type` `server`/`node`, sonst `personal`) und `create_note` über die bestehenden Kalender- und Notizdienste mit ihren Rechten (`calendar.use`, `notes.use`) mitausgelöst werden. Fehlt das Recht oder schlägt der Nebenschritt fehl, bleibt die Wartung davon unberührt und die Antwort nennt eine klare Warnung. Wiederholungen gibt es im Wartungsmodell (`MonitoringMaintenanceWindow`) nicht.

### Monitoring durch die KI

Für den übrigen Monitoring-Bereich gelten dieselben Regeln wie im Panel: Die KI erbt ausschließlich die Rechte des angemeldeten Kontos und darf nur handeln, wenn sowohl `ai.monitoring.manage` als auch das jeweilige Fachrecht (`monitoring.operator.manage`, `monitoring.status_page.manage` oder `server.monitoring.manage`) sowie der zugehörige Bereichsschalter aktiv sind:

- `read_monitoring_overview` (`global_read`): liest Statusseite, Vorfälle, Prüfziele, Alarmkanäle, Zustellungen und Kontingente im erlaubten Bereich (Betreiber und/oder Kunde).
- `propose_monitoring_status_page`: schlägt Änderungen an Statusseiten-Einstellungen (Titel, Beschreibung, Sichtbarkeit, Alarmschwellen) sowie Setzen, Prüfen oder Entfernen einer eigenen Domain vor.
- `propose_monitoring_incident`: legt manuelle Vorfälle an, aktualisiert bzw. löst sie (`investigating`, `identified`, `monitoring`, `resolved`) oder löscht sie (`action="delete"`, immer bestätigungspflichtig, Rechte wie beim Auflösen).
- `propose_guardian_incident_delete`: löscht einen Guardian-Vorfall eines Servers samt Zustell-, KI-Notiz- und Reparatureinträgen; benötigt `ai.monitoring.manage` und `server.start` sowie die aktive Guardian-KI-Anbindung und ist immer bestätigungspflichtig (`immer_bestaetigen=True`).
- `propose_monitoring_target`: legt Prüfziele an, ändert sie oder löscht sie (freie Betreiber-Ziele `http`/`tcp` oder Kunden-Server-Ziele; automatisch verwaltete Betreiber-Ziele bleiben schreibgeschützt).
- `propose_monitoring_alert_channel`: richtet E-Mail- oder Discord-Alarmkanäle ein, ändert oder löscht sie und sendet Testnachrichten (Discord-Webhook-URLs werden nie in Vorschau, Logs oder Antworten ausgegeben).

Alle vier schreibenden Werkzeuge tragen `immer_bestaetigen=True` (Bestätigungskarte bzw. Sammel-Bestätigung, nie autonom) und führen nach Freigabe dieselben Service-Funktionen wie die REST-Endpunkte in `routers/monitoring.py` aus.

## Alarmkanäle und Zustellung

Alarme entstehen nur bei Zustandswechseln, nicht bei jeder einzelnen
Fehlprobe. Nach `monitoring_alert_failure_threshold` Fehlschlägen wird der
Ausfall bestätigt: Es entsteht ein Ausfallalarm und, sofern das Ziel öffentlich
sichtbar und mit einer Statusseite verknüpft ist, ein neutraler automatischer
Statusvorfall. Nach `monitoring_alert_recovery_threshold` Erfolgen folgt die
Entwarnung und der Vorfall wird geschlossen; eine Entwarnungsnachricht wird
nur zugestellt, wenn zuvor tatsächlich ein Ausfallalarm versendet wurde. Ein
Erfolg mit mindestens 1000 ms Latenz gilt als `degraded` (Beeinträchtigung)
und löst beim Zustandswechsel den Ereignistyp `degraded` aus. Innerhalb des
Cooldowns wird kein weiterer Ausfallalarm für dasselbe Ziel zugestellt; hält
der Ausfall über den Cooldown hinaus an, kommt der Alarm einmal erneut. Ein
automatischer Vorfall wird nicht doppelt angelegt. Bei aktiver Wartung sind
Alarme und Vorfall unterdrückt. Die Alarmauswertung ist je Ziel über den
Alarmzustand serialisiert; ein Fehler in der Auswertung verwirft die bereits
gespeicherte Probe nicht.

Kanäle werden über `/api/monitoring/alert-channels` verwaltet (`scope=customer`
oder `operator`), Testnachrichten über `POST /api/monitoring/alert-channels/{id}/test`,
das Protokoll über `GET /api/monitoring/alert-deliveries`. Ereignistypen sind
`outage`, `degraded`, `recovery`, `maintenance_start`, `maintenance_end` und
`test`; Status einer Zustellung sind `pending`, `sent`, `failed` und `skipped`.
Start und Ende einer Wartung werden je Kanal und Fenster genau einmal
gemeldet, sofern `monitoring_maintenance_notifications_enabled` an ist und ein
Kanal existiert.

**E-Mail.** Kunden dürfen nur an die eigene, verifizierte Konto-Adresse senden;
fremde oder unverifizierte Adressen lehnt die API ab. Betreiber können eine
beliebige Adresse eintragen. Für den Versand muss E-Mail im Panel konfiguriert
sein (SMTP mit Host und Benutzer oder Resend-API-Key, `EmailService.is_configured`).
Fehlt die Konfiguration, endet die Zustellung mit `failed` und
`email_not_configured`; der Alarm bleibt im Protokoll sichtbar, wird aber nicht
zugestellt. Bekannte Fehlercodes im Zustellprotokoll zeigt die Oberfläche als
übersetzte Meldung; unbekannte technische Werte bleiben im Klartext.

**Discord.** Der Webhook muss auf `discord.com/api/webhooks/` oder
`discordapp.com/api/webhooks/` zeigen. Die URL wird verschlüsselt gespeichert
und nie in Antworten, Logs oder im Zustellprotokoll ausgegeben. Bei der
Zustellung prüft das Panel Ziel und DNS erneut (SSRF- und DNS-Rebinding-Schutz).
Discord ist für Kunden nur freigeschaltet, wenn Stufe oder Rolle
`monitoring_discord_alerts_enabled` erlauben; bei Betreibern gilt das
Kontingent des Owners. Zustellungen unternehmen bei `429` und `5xx` bis zu drei
Versuche mit Backoff; andere `4xx`-Antworten gelten sofort als Fehlschlag.

## Öffentliche Statusseiten

### Sichtbarkeit und Routen

Statusseiten laufen nicht als Panel-Routen, sondern als öffentliche
Backend-Routen. Der Kundenbereich ist im Panel nur mit der passenden
Berechtigung sichtbar (`monitoring.status_page.manage` oder serverbezogen
`server.monitoring.manage` bzw. `server.maintenance.manage`). Der Betreiberbereich
liegt in den Panel-Einstellungen (Schalter, Basisdomain, Aufbewahrung,
Alarm-Schwellen) und erfordert `monitoring.operator.manage`.

- Betreiber-Statusseite: `/status` (Embed `/status/embed`, Badge
  `/status/badge.svg`, Stylesheet `/status/status.css`, dazu `/status/robots.txt`
  und `/status/sitemap.xml`).
- Kunden-Statusseite: `/s/<slug>`, mit Bezug auf einen öffentlich sichtbaren
  Server zusätzlich `/<server-id>/status`.

Ohne eigene Domain läuft eine Statusseite über die Betreiber-Domain mit Pfad
(Betreiber-Basisdomain; für Kunden `/<server-id>/status`, sonst `/s/<slug>`).
Mit eigener Domain läuft sie über die eigene Domain (`https://<domain>/`). Alle
öffentlichen Links zeigen auf den Backend-Host, auf dem die Routen laufen
(`MSM_API_URL`, sonst `MSM_PANEL_URL`).

### Betreiber-Seite

Die Betreiber-Seite liegt unter `/status` und nutzt Branding (Name, Logo,
Tagline) aus dem bestehenden Branding-System. Dazu gehören:

- `/status/embed` als einbettbare Ansicht (ohne `X-Frame-Options`,
  `frame-ancestors *`, `noindex`)
- `/status/badge.svg` als selbst gehostetes SVG-Badge
- `/status/status.css` als einziges Stylesheet
- `/status/robots.txt` und `/status/sitemap.xml`

Die Betreiber-Seite zeigt die veröffentlichten Betreiber-Ziele nach Gruppen,
aktive und geplante Wartungen sowie öffentliche Vorfälle. Es erscheinen nur
Betreiber-Ziele mit `public_visible = true` (automatisch verwaltete Ziele werden
so synchronisiert, freie Ziele schaltet der Betreiber frei). Für den
Wartungsteil gelten nur Betreiber-, Panel-, Komponenten- und Server-Fenster mit
`user_id IS NULL`; Kunden-Server-Wartungen erscheinen nie auf der
Betreiber-Seite. Die Seite ist auch dann sichtbar, wenn noch keine eigene Seite
gespeichert wurde; der Schalter `monitoring_operator_enabled` muss an sein. Langsame Erfolgsproben ab 1000 ms
erscheinen als `Beeinträchtigt`; letzte Wartungsproben bleiben als `Wartung`
sichtbar.

### Kunden-Seite

Jedes Konto hat höchstens eine Statusseite. Sie wird über
`GET`/`PUT /api/monitoring/status-page` verwaltet (Titel, Beschreibung,
`published` sowie optionale Alarm-Overrides) und ist unter `/s/<slug>` bzw. mit
Serverbezug unter `/<server-id>/status` erreichbar. Auf der Seite erscheinen die
öffentlich sichtbaren Ziele des Kontos (`enabled` und `public_visible`), nach
Servern gestapelt; der sichtbare Zustand eines Servers ist der schlechteste
Zustand seiner Ziele. Kunden haben kein eigenes Branding und kein Widget.
Nur veröffentlichte Seiten stehen öffentlich zur Verfügung; unveröffentlichte
Seiten, unbekannte Slugs und abgeschaltete Bereiche liefern `404` mit
`noindex,nofollow` und ohne alte Seiteninhalte. Die Sitemap führt nur
veröffentlichte, eingeschaltete Seiten. In der Verwaltungsoberfläche erscheinen
bei Entwürfen weder aktive Statusseiten-Links noch Betreiber-Badge oder
Embed-/Sitemap-Links; die Adresse bleibt als Text mit Kopierknopf sichtbar.

### Betreiber-Basisdomain und automatische Subdomains

`monitoring_status_base_domain` legt die einheitliche Betreiber-Basisdomain
fest (Statusseiten-Pfade, automatische Kunden-Subdomains `<slug>.<zone>` sowie
Server- und Shop-Subdomains). Ist sie leer, gibt es keine automatischen
Subdomains; ein Fallback auf `cloudflare_default_zone` findet nicht statt. Die
Cloudflare-Standardzone dient nur Cloudflare-DNS-Einträgen wie
Spiel-Subdomains. Eigene Domains werden zentral im Profil unter „Domains“
gepflegt (`/api/domains`, siehe [self-hosting.md](self-hosting.md)). Die
automatische Subdomain wird nur genutzt, wenn
`monitoring_status_auto_subdomain_enabled` auf `true` steht und eine Zone
gesetzt ist. Die kanonische URL wird in dieser Reihenfolge gewählt:
verifizierte eigene Domain, automatische Subdomain (nur mit aktivierter
Wildcard-Freigabe), Pfad `/<server-id>/status` bzw. `/s/<slug>`. Ohne Freigabe bleibt `auto_subdomain`
leer; die API liefert und die Oberfläche zeigt dann den Pfad-Link als
kanonische Adresse. Pfad-Links nutzen die öffentliche Backend-Origin
(`MSM_API_URL`, sonst `MSM_PANEL_URL`), weil die Statusrouten vom Backend
ausgeliefert werden; der Backend-Host selbst wird von `StatusHostMiddleware`
nie als Status-Host behandelt.
Die Middleware `StatusHostMiddleware` schreibt für Status-Hosts nur den
internen Pfad um (`/` auf `/status` bzw. `/s/<slug>`, dazu `/robots.txt`,
`/sitemap.xml` und beim Betreiber `/badge.svg`). Auf einem Status-Host sind
ausschließlich die Statuspfade erreichbar (`/`, `/robots.txt`, `/sitemap.xml`,
`/badge.svg` beim Betreiber, `/status/status.css` und die eigene Statusseite);
alle anderen Pfade wie `/login`, `/api/...` oder `/assets/...` beantwortet die
Middleware mit `404`. Eine Status-Domain liefert damit nie das Panel.

**Wildcard-DNS und TLS sind nicht automatisch.** Das Panel legt weder
DNS-Einträge noch ein Wildcard-Zertifikat für `<zone>` an. Damit eine
automatische Subdomain tatsächlich lädt, muss der Betreiber beim DNS-Anbieter
`*.<zone>` auf das Panel zeigen lassen und Caddy so konfigurieren, dass es die
Wildcard-Domain samt gültigem Zertifikat ausliefert (Wildcard-Zertifikat oder
On-Demand-TLS). Erst danach darf `monitoring_status_auto_subdomain_enabled`
eingeschaltet werden. Bleibt die Freigabe aus, nutzen Statusseiten den
erreichbaren Pfad `/s/<slug>` als kanonische URL, statt auf einen toten
Auto-Subdomain-Host zu zeigen. Die Middleware `StatusHostMiddleware` leitet
Status-Hosts weiterhin anhand der Zone um, auch wenn die Freigabe aus ist.

### Eigene Domain

Eine eigene Status-Domain wird zentral im Profil unter „Domains“ zugeordnet
(`domain_assignments` mit Zweck `monitoring_status`, API `/api/domains`). Die
früheren Endpunkte werden als Kompatibilitätspfad weiter unterstützt und
pflegen dieselbe zentrale Zuordnung:

- Kunde: `PUT /api/monitoring/status-page/domain`,
  `POST /api/monitoring/status-page/domain/verify`,
  `DELETE /api/monitoring/status-page/domain`
- Betreiber: `PUT /api/monitoring/operator/status-page/domain`, `POST .../verify`,
  `DELETE .../domain`

Kunden benötigen dafür `monitoring_custom_domain_enabled` aus Stufe oder Rolle.
Die Domain wird normalisiert und gegen Panel-Domain, reservierte Namen, andere
Statusseiten, bestehende Frontend-Domains und reservierte automatische
Subdomains geprüft; Kollisionen ergeben `409`. Nach dem Setzen erzeugt das
Panel einen Prüftoken. Für die Verifikation müssen zwei DNS-Einträge stimmen:

1. TXT bei `_msm-verify.<domain>` mit dem Wert `msm-verify=<token>`.
2. A-Record von `<domain>` auf eine öffentliche IP des Panels.

Erst wenn beide stimmen, schreibt das Panel den Caddy-Vhost über den
Root-Helfer `/usr/local/sbin/msm-caddy apply-status <page_id>` nach
`/etc/caddy/conf.d/status_<page_id>.conf`, prüft die Caddy-Konfiguration und
lädt Caddy neu. Eine bestehende Domain bleibt auch dann entfernbar, wenn die Freigabe nach
einem Downgrade fehlt; die Oberfläche blendet dann nur das Anlegen neuer
Zuordnungen aus, bestehende Zuordnungen lassen sich weiter prüfen und entfernen. Der Vhost enthält `log { output discard }` und
`request_body { max_size 1MB }`, leitet nur die Statuspfade (`/`,
`/robots.txt`, `/sitemap.xml`, `/badge.svg`, `/favicon.ico`, `/apple-touch-icon.png`, `/status*`, `/s/*`) an
`127.0.0.1:8000` weiter, beantwortet alles andere mit `404` und lässt Caddy das
TLS-Zertifikat für die Domain automatisch ausstellen. Schlägt die Verifikation
oder das Anwenden fehl, bleibt die Domain unverifiziert und der Vhost wird
entfernt. Beim Entfernen der Domain
löscht der Helfer `remove-status` den Vhost und lädt Caddy neu. Eine geänderte
Domain muss erneut verifiziert werden.

## Datenschutz und Sicherheit

Öffentliche Statusseiten brauchen weder Anmeldung noch Konto und setzen keine
Cookies. Das Backend liefert sie serverseitig als HTML mit strengen Kopfzeilen
aus: `Content-Security-Policy` mit `default-src 'self'`, `script-src 'none'`,
`style-src 'self'` und `frame-ancestors 'none'` (beim Embed `frame-ancestors *`),
dazu `X-Content-Type-Options: nosniff` und `Referrer-Policy: no-referrer`. Die
Seiten laden keine Schriften, Skripte, Bilder oder Stylesheets von Drittanbietern
und setzen keine Tracker ein; CSS und Badge kommen vom eigenen Host.

Öffentlich erscheinen nur Statusinhalte: Anzeigename, Zustand, Uptime-Verlauf,
Wartungstitel, öffentlicher Wartungsgrund und neutrale Vorfalltexte. Interne
Daten bleiben draußen, insbesondere IP-Adressen, Ziel-Hosts und -Ports,
Prüf-URLs, Fehlercodes, Container- und Installationspfade, Logs, Guardian-Incidents,
E-Mail-Adressen und `operator_note`. Automatische Statusvorfälle tragen neutrale
Texte ohne Fehlerdetails. Ein abgeschalteter oder unbekannter Bereich liefert
`404` mit `noindex,nofollow`.

Die öffentlichen Seiten nutzen dieselben Design-Tokens, denselben Tageszeit- und Jahreszeiten-Hintergrund (aus `frontend/public/assets/singra/`, ohne Bildkopien) und dieselben Event-Saisons (Weihnachten, Halloween, Jubiläum) wie das Dashboard über `backend/services/season_service.py`. Die Betreiber-Statusseite liest Anzeigename, Tagline, Logo und Saison-Logo-Modus bei jedem Seitenaufruf frisch aus der Datenbank (`branding_service.py`) und liefert Logo sowie abgeleitete Icons (`/status/brand-logo`, `/status/favicon.ico`, `/status/apple-touch-icon.png`, `/status/icon-192.png`) über dieselbe Domain aus, auch auf eigenen Status-Domains. Ohne eigenes Whitelabeling zeigt sie das zentrale Maunting-Logo samt Saisonvarianten. Auch das Panel synchronisiert sein Tab- und App-Icon über `/api/settings/public/branding/icon/{kind}`. Kunden-Statusseiten erhalten denselben Hintergrund und dasselbe Design, aber bewusst kein Betreiber-Branding. Da die Seiten ohne JavaScript laufen und keine Gerätezeit kennen, richten sich Tageszeit und Saison nach der festen Panel-Zeitzone `Europe/Berlin` (`PANEL_TIMEZONE` in `backend/services/season_service.py`, inklusive Sommerzeit). Für Betreiber und Besucher in dieser Zeitzone zeigt die Statusseite dieselbe Phase wie das Dashboard, das die Uhrzeit des Geräts nutzt.

Der Caddy-Hauptblock und jeder Status-Vhost schreiben kein Access-Log
(`log { output discard }`), und ein Uvicorn-Logfilter (`StatusAccessLogFilter` in
`backend/main.py`) unterdrückt zusätzlich alle `uvicorn.access`-Einträge für
Statuspfade (`/status`, `/status/*`, `/s/*`, `/<server-id>/status` mit oder ohne
abschließenden Schrägstrich, `/robots.txt`, `/sitemap.xml`, `/badge.svg`) sowie
sämtliche Anfragen auf eigenen Status-Domains und -Subdomains (die
`StatusHostMiddleware` markiert dafür den Request-Kontext), damit Besucher-IPs
weder über Caddy noch über `journald` auf der Platte landen. `update.sh` weist auf fehlende Status-Handler
oder fehlendes `output discard` hin. Die öffentlichen Routen drosseln außerdem im Speicher: 600 Anfragen je
Minute und IP, mit HMAC-gesalzenem Schlüssel, ohne Speicherung der IP und ohne
Logging; über dem Limit antwortet das Panel mit `429` und `Retry-After`. Alarme
und Kanäle sind nur angemeldeten Konten mit passendem Recht zugänglich;
Discord-Webhook-URLs werden verschlüsselt abgelegt und nie zurückgegeben.

## Betrieb

### Migrationen

Phase 4 und die zentrale Domain-Verwaltung bestehen aus sechs Alembic-Revisionen:

- `20261216_03` legt die Monitoring-Tabellen an und ergänzt die
  Monitoring-Spalten der Pass-Stufen samt Werkswerten, den Rollen-Fallback
  (`role_monitoring_quotas`) sowie die Add-on-Kategorie `monitoring`.
- `20261216_04` ergänzt Betreiber-Zielschlüssel, den letzten Zielstand und
  `sample_uid` für idempotente Agent-Proben.
- `20261216_05` legt Alarmzustand und Zustellprotokoll an und ergänzt
  Schwellen-Overrides.
- `20261217_01` ergänzt den Guardian-Wartungszustand und
  `shutdown_servers` für Node-Wartungen.
- `20261217_02` legt die zentralen Domain-Tabellen `user_domains` und
  `domain_assignments` an, ergänzt `pass_plans.max_domains` und führt
  `role_domain_quotas` als Rollen-Fallback ein.
- `20261217_03` überführt bestehende Status-Custom-Domains in den zentralen
  Domain-Kern und führt doppelte Basiszonen-Einstellungen in
  `monitoring_status_base_domain` zusammen.

Die Migrationen laufen beim Panel-Start über den Schema-Manager
(`initialize_or_upgrade_schema`, auch nach einem Update). Vor einem Update
trotzdem ein Datenbank-Backup anlegen. Für einen manuellen Lauf aus
`backend/` dient `alembic upgrade head` mit derselben Datenbank-URL.

### Caddy

Seit Phase 4 muss der Caddy-Hauptblock die öffentlichen Statusrouten an das
Backend weiterreichen:

```caddyfile
log {
    output discard
}
...
handle /status* {
    reverse_proxy localhost:8000
}
handle /s/* {
    reverse_proxy localhost:8000
}
```

`Caddyfile.template` und `install.sh` enthalten diese Blöcke. `update.sh` fasst
die Caddy-Site nicht an und warnt, wenn `handle /status*`, `handle /s/*` oder
`log { output discard }` fehlt. In diesem Fall `install.sh` mit denselben
Parametern erneut ausführen, etwa:

```bash
sudo bash /opt/msm/install.sh --simple --domain panel.example.de
```

Vorhandene Werte bleiben dabei erhalten, die Site wird neu geschrieben.
Eigene Status-Domains bekommen separate Vhosts unter `/etc/caddy/conf.d/`, die
das Panel über `/usr/local/sbin/msm-caddy` pflegt; `update.sh` und `install.sh`
installieren den Helfer. Nach Änderungen an `Caddyfile.template` oder
`install.sh` muss die Caddy-Site neu erzeugt werden, damit bestehende
Installationen die Statusblöcke erhalten.

### Scheduler-Jobs

Im Worker-Modus (`MSM_WORKER_MODE=worker`) laufen die Monitoring-Jobs:

| Job | Takt | Aufgabe |
| --- | --- | --- |
| `global_monitoring_operator_checks` | alle 30 s | fällige Betreiber-Ziele prüfen und Proben schreiben |
| `global_monitoring_customer_panel_checks` | alle 30 s | fällige HTTPS-Kundenziele panelseitig mit SSRF-Schutz prüfen und Proben schreiben |
| `global_monitoring_rollups` | stündlich, Minute 5 (UTC) | Stundenwerte (48 h Rückblick, idempotent) und Tageswerte (2 Tage) verdichten |
| `global_monitoring_retention` | täglich 03:30 UTC | abgelaufene Proben und Verdichtungen nach den drei Fristen löschen |
| `global_maintenance_windows` | alle 30 s | geplante Fenster starten, abgelaufene beenden, Panel-Drain erneuern, fällige Fenster bei ausgeschaltetem Bereich abbrechen |

Kunden-Proben kommen über die bestehende Guardian-Reconciliation
(`msm-worker`, 30 Sekunden) ins Panel; Heartbeat- und Node-Prüfungen nutzen die
vorhandenen Jobs. Mehrere API-Worker starten keinen eigenen Scheduler.

### E-Mail-Versand

E-Mail-Alarme und Wartungsmeldungen benötigen eine konfigurierte Zustellung:
entweder Resend (`resend_api_key`) oder SMTP mit `smtp_host` und `smtp_user`
samt Zugangsdaten. Ohne diese Konfiguration schreibt der Versand die Zustellung
als `failed` mit `email_not_configured` ins Protokoll; Discord-Zustellungen
funktionieren davon unabhängig, brauchen aber ausgehendes HTTPS zu Discord.
Kunden-E-Mails gehen ausschließlich an die verifizierte Konto-Adresse.

### Betreiber-Basisdomain und TLS

Für die Betreiber-Basisdomain gilt: Wildcard-DNS und Wildcard-TLS für
`<slug>.<basisdomain>` werden nicht vom Panel angelegt. Der Betreiber muss den
Wildcard-Eintrag `*.<basisdomain>` beim DNS-Anbieter auf den Panel-Server
zeigen lassen und Caddy für die Wildcard-Domain konfigurieren, damit Caddy ein
passendes Zertifikat ausstellt. Erst wenn das läuft, schaltet er
`monitoring_status_auto_subdomain_enabled` ein; vorher bleibt `/s/<slug>`
kanonisch. Für eigene Domains legt der Betreiber TXT- und A-Record an; das
Panel verifiziert sie, schreibt den Vhost und Caddy stellt das Zertifikat für
genau diese Domain automatisch aus.

### Tests

Die Backend-Tests laufen gegen PostgreSQL; die Test-URL kommt aus
`MSM_TEST_DATABASE_URL`, zum Beispiel:

```bash
cd backend
MSM_TEST_DATABASE_URL="postgresql://postgres@127.0.0.1:15499/postgres" \
  python -m pytest -q -n 0 \
  tests/test_monitoring_foundation.py \
  tests/test_monitoring_probes_and_retention.py \
  tests/test_monitoring_alert_pipeline.py \
  tests/test_maintenance_mode.py \
  tests/test_monitoring_status_pages.py \
  tests/test_monitoring_end_to_end.py \
  tests/test_monitoring_p3.py
```

Die Agent-Tests für Wartung und Monitoring liegen unter
`msm-agent/tests/test_guardian_monitoring.py` und
`msm-agent/tests/test_guardian_maintenance.py`.

## Glossar

| Begriff | Bedeutung |
| --- | --- |
| **Prüfziel** (`MonitoringTarget`) | Ein Endpunkt oder Prozess, den das Monitoring aktiv prüft: HTTP(S)-URL, Host:Port (`tcp`, `udp_mapping`, `minecraft_status`, `minecraft_query`, `source_query`) oder Prozessname. Kein Webhook-Empfänger. |
| **Prüfart** | Die technische Messmethode eines Prüfziels (`http`, `tcp`, `udp_mapping`, `process`, `minecraft_status`, `minecraft_query`, `source_query`). Einheitlicher Begriff in Oberfläche und Dokumentation (nicht „Prüfprotokoll“). |
| **Probe** | Einzelne Ausführung einer Prüfung zu einem Zeitpunkt; liefert Status (`up`, `degraded`, `down`), Latenz und ggf. Fehlercode. |
| **Alarmkanal** (`MonitoringAlertChannel`) | Das Ziel für Benachrichtigungen (E-Mail oder Discord-Webhook), klar getrennt vom Prüfziel. |
| **Webhook** | Im Monitoring ausschließlich ein ausgehender Discord-Alarmkanal für die Ereignisse `outage`, `degraded`, `recovery`, `maintenance_start`, `maintenance_end` und `test`, kein Prüfziel-Empfänger. |
| **Kunden-Ziel / Betreiber-Ziel** | Kunden-Ziele hängen an einem Server und speisen die Kunden-Statusseite (`/s/<slug>`); Betreiber-Ziele hängen an der Betreiber-Statusseite (`/status`). |
| **Vorfall (Incident)** | Dokumentierter Ausfall oder Störungseintrag auf einer Statusseite mit optionalen Aktualisierungen. |
| **Wartung** | Geplantes Zeitfenster, in dem Prüfziele vorübergehend ohne Fehlalarm gewartet werden. |
