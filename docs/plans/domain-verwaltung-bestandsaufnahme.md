# Domain-Verwaltung: Bestandsaufnahme und Umbauplan

Stand: 17.12.2026
Basis: `36549765` (`feat/phase3-profile-cleanup`), Branch `wt/domain-research`
Umfang: reine Bestandsaufnahme. Kein Code umgebaut.

Zielbild laut Konzept: Domains werden einmal zentral in den Profileinstellungen
(z. B. Bereich „Arbeit“) hinterlegt, vom Inhaber beim Anbieter konfiguriert und
vom System auf Verifikation und Funktion geprüft. Danach ist dieselbe verifizierte
Domain für KI-Projekte in Produktion, Server-Domains (statt IP) und
Monitoring-Statusseiten auswählbar. Betreiber- und Nutzer-Domains müssen
physisch getrennt sein. Ohne eigene Domain läuft alles über die Betreiber-Domain
mit Pfad, z. B. `msm.mauntingstudios.de/<server-id>/status`.

## Kurzfassung

Im aktuellen Stand gibt es keine zentrale Domain-Verwaltung. Stattdessen liegen
vier getrennte Domain-Speicher vor:

1. `FrontendSettings.domain` für das Webfrontend eines Servers (`backend/models/frontend_settings.py:27-29`).
2. `MonitoringStatusPage.custom_domain` für Statusseiten (`backend/models/monitoring.py:128-135`).
3. `Server.public_hostname` für die Spielserver-Verbindungsdomain über Cloudflare (`backend/models/server.py:210-214`).
4. `prod_domain` eines KI-Projekts nur in der Workspace-Meta `.singra-env.json`, nicht in der Datenbank (`backend/services/singra/runner.py:554-573`).

Dazu kommen mehrere Betreiber- und Basis-Domain-Quellen:
`panel_url`/`MSM_PANEL_URL`, `cloudflare_default_zone`,
`monitoring_status_base_domain`, das versteckte `frontend_preview_domain` und
`shop_policy_auto_subdomain_zone`.

Es gibt bereits gute Bausteine, die weiterverwendet werden sollten:
Normalisierung, Reserviertenschutz, Panel-IP-Ermittlung und der gemeinsame
TXT/A-Nachweis in `frontend_domain_service.py`. Die Statusseiten-Logik nutzt
diese Helfer bereits. Es fehlen aber ein gemeinsamer Inhaberbezug, globale
Hostnamen-Eindeutigkeit, eine symmetrische Trennung von Betreiber- und
Nutzer-Namensraum, ein Zweckmodell und ein gemeinsamer Verifikations- und
Caddy-Schreibpfad.

## 1. Karte der bestehenden Domain-Bausteine

### 1.1 Zweck-Domains

| Baustein | Datenhaltung und Migration | Logik, API und UI | Verifikation, DNS und Routing |
| --- | --- | --- | --- |
| **Server-Webfrontend** | `FrontendSettings.server_id` (PK), `domain` (unique), `domain_verified`, `domain_verify_token`; `backend/models/frontend_settings.py:17-29`; Migration `backend/migrations/versions/20261116_02_frontend_deployments.py:62-77` | `frontend_domain_service.py:148-177` (`set_custom_domain`), `:266-326` (`verify_custom_domain`); API `GET/PATCH /api/servers/{server_id}/frontend`, `POST .../domain/verify` in `backend/routers/frontend_deployments.py:91-138,141-177,179-191`; UI `frontend/src/components/frontend/FrontendSettingsPanel.tsx:19-35,65,79-93,160-180`; KI-Werkzeug `propose_frontend_settings` in `backend/services/ai_proposals/lifecycle.py:878-895` | TXT `_msm-verify.<domain>` mit `msm-verify=<token>` und A-Record auf Server-IP (`_expected_server_ip`: `server.public_bind_ip` oder `server.node.public_ip`, `frontend_domain_service.py:232-238`). Danach Caddy-Proxy-VHost auf den Web-Port, Schlüssel `server_id` (`generate_proxy_vhost`, `apply_vhost`). Online-Sync schreibt/entfernt denselben VHost (`backend/services/frontend_deploy_service.py:972-988`). |
| **Monitoring-Statusseite, eigene Domain** | `MonitoringStatusPage.custom_domain` (unique, partiell), `custom_domain_verified`, `custom_domain_verification_token`; `backend/models/monitoring.py:88-110,128-135`; Migration `backend/migrations/versions/20261216_03_monitoring_foundation.py:93-136` | `monitoring_status_domain_service.py:20-53` (Kollisionen), `:67-89` (`set_custom_domain`), `:91-148` (`verify_custom_domain`); Kunden-Endpunkte `PUT /api/monitoring/status-page/domain`, `POST .../verify`, `DELETE .../domain` in `backend/routers/monitoring.py:258-326`; Betreiber-Endpunkte `PUT/POST/DELETE /api/monitoring/operator/status-page/domain...` in `:373-443`; UI `frontend/src/features/monitoring/StatusPageSection.tsx:54-56,127-`; Quote `monitoring_custom_domain_enabled` in `backend/routers/monitoring.py:178-185` | TXT `_msm-verify.<domain>` plus A-Record auf Panel-IP (`expected_panel_ips`, `frontend_domain_service.py:110-121`). Danach Caddy-Status-VHost mit `generate_status_vhost`/`apply_status_vhost` (Schlüssel `page_id`, Access-Log `discard`, nur Statuspfade; `backend/services/caddy_service.py:254-343,495`). Middleware `StatusHostMiddleware` löst verifizierte Custom-Domains auf Statusseite auf und leitet `/` auf `/status` bzw. `/s/<slug>` um (`backend/middleware/status_host.py:38-59,119-165`). |
| **Monitoring-Statusseite, Auto-Subdomain** | `MonitoringStatusPage.auto_subdomain` (`models/monitoring.py:128`); Einstellungen `monitoring_status_base_domain`, `monitoring_status_auto_subdomain_enabled` (`backend/schemas/panel_settings.py:112-113,185-186`) | `status_page_service.py:176-186` (`refresh_auto_subdomain`), `:188-216` (`ensure_customer_page`), `:274-301` (`public_urls`); API/Settings in `backend/routers/panel_settings.py:286-291,461,571-575`; UI `frontend/src/pages/settings/GeneralTab.tsx:589-619`; Locale `frontend/src/locales/de.json:5601-5604`; Doku `docs/de-docs/monitoring.md:427-451`, `docs/de-docs/self-hosting.md:2607-2617` | Auto-Subdomain `<slug>.<zone>`, wobei `slug` aus dem Benutzernamen abgeleitet ist (`status_page_service.py:151-168`). Es werden **kein DNS und kein TLS** angelegt; die Einstellung schaltet nur die kanonische URL um. `resolve_status_base_domain` fällt auf `cloudflare_default_zone` zurück (`frontend_domain_service.py:62-71`). Middleware erkennt Zonen-Hosts unabhängig von der Freigabe (`status_host.py:64-73`). |
| **Shop-/Server-Verbindungsdomain** | `Server.public_hostname`, `cloudflare_zone_id`, `cloudflare_a_record_id`, `cloudflare_srv_record_id`; `backend/models/server.py:210-214`; Migration `backend/migrations/versions/20261122_03_phase6_transparency_and_prepaid.py:95-108` | `server_dns_service.py:38-45` (Hostname-Slug), `:103-178` (`provision_server_subdomain`), `:180-190` (Update nach Node-Umzug), `:193-202` (Cleanup); Aufrufer: `shop_fulfillment_service.py:562`, `server_node_migration_service.py:217`, `server_update_service.py:433`, `server_deletion_service.py:218`; Einstellungen `shop_policy_auto_subdomain_enabled/zone` in `shop_lifecycle_settings_service.py:53-54,89,212,293-302,485-491`; Admin-API `GET/PUT /api/shop/admin/lifecycle-settings` in `backend/routers/shop.py:1988-2016`; UI `frontend/src/pages/settings/ShopLifecycleKarte.tsx:304-335`; Locale `de.json:5752-5755` | Best-effort über Cloudflare-API: A oder AAAA auf Server-IP und optional SRV (`_resolve_public_ip`, `_srv_spec`). Keine TXT-Verifikation, keine Domain-Eigentumsprüfung. Verbraucher: `frontend/src/lib/serverConnect.ts:112-123` wählt `public_hostname` vor `public_bind_ip`; Anzeige `ServerTechnikPanel.tsx:330-338`; Monitoring-Liste `CustomerServersSection.tsx`. |
| **KI-Projekt, Produktionsdomain** | Keine Datenbankspalte. Domain wird nur in `.singra-env.json` als `prod_domain` gespeichert (`backend/services/singra/runner.py:554-573`). `prod_web_url` wird in `ai_project_service.py:1344` gelesen, aber im untersuchten Stand nirgends geschrieben. | Request-Feld `domain` in `backend/routers/ai_projects.py:128,673-708` und `backend/services/ai_tools/project_tools.py:497-521`; `ai_project_publish.py:293-312,519-531` reicht es an den Runner weiter; Runner nutzt es roh in `generate_caddy_config` (`runner.py:417-454`) und setzt Caddy-VHost über `apply_vhost(fe_server_id, ...)`; bei fehlender globaler Berechtigung geht es in den Rented-Server-Pfad, der `domain` gar nicht entgegennimmt (`ai_project_publish.py:323-336`); UI `SingraPublishModal.tsx:368-460`, `SingraProjectsView.tsx:150-159,757-764,1182-1228`, API-Typen `frontend/src/api/ai/projectsApi.ts:126-139` | Keine Normalisierung, keine Domainprüfung, keine Kollisionsprüfung, kein TXT/A-Nachweis. Caddy-Header wird direkt aus `domain` gebaut (`caddy_service.py:169-181`; `generate_proxy_vhost` prüft ebenfalls nicht, `:221-252`). Nach erfolgreichem Deployment legt der Runner best-effort einen Cloudflare-A-Record an (`zone_id=None`, `proxied=True`; `runner.py:554-573`). Kein Cleanup des DNS-Records beim Domainwechsel oder Projektlöschen (`ai_project_service.py:445` entfernt nur VHosts). |
| **Frontend-Preview-Subdomain (Betreiber)** | Keine Tabelle. `frontend_preview_domain` wird nur in `frontend_domain_service.py:51-59` gelesen; Einstellung existiert nicht in Settings-Schema, API oder UI, nur in Tests (`test_frontend_domains_and_api.py:32-44`). | `build_preview_subdomain` (`frontend_domain_service.py:124-130`); Preview-URLs in `backend/routers/frontend_deployments.py:31-43`; VHost über `generate_proxy_vhost`/`apply_vhost` | `<branch>--<server>.<basis>`, Basis aus `frontend_preview_domain` oder Fallback `cloudflare_default_zone`. Kein automatisches DNS/TLS. |

### 1.2 Betreiber-, Basis- und Auto-Subdomain-Einstellungen

| Einstellung | Wo gelesen/geschrieben | Aktueller Effekt und Probleme |
| --- | --- | --- |
| **`panel_url` / `MSM_PANEL_URL`** | `backend/config.py:42-57,310-323,432-449`; `install.sh:160-161,1667`; Admin-GET `backend/routers/panel_settings.py:216` (DB-Wert), Public-GET `:310` (Env-Wert); UI `GeneralTab.tsx:243-253` (readOnly); `_panel_own_hostname`/`panel_public_base_url` in `frontend_domain_service.py:37-48,93-108` | Kanonische Panel-Adresse für Login/CORS/Cookies, aber mit getrennten Quellen: Admin-API liefert DB-Wert, Public-API Env-Wert, Pfad-Fallback bevorzugt DB vor Env vor Request. `_panel_own_hostname` sperrt nur exakte Gleichheit in `normalize_domain` (`frontend_domain_service.py:143-145`), keine Sub- oder Elterndomains. |
| **`cloudflare_default_zone`** | Schema/API: `backend/routers/panel_settings.py:285,569-570` (nur `strip()[:253]`); UI `frontend/src/pages/settings/CloudflareTab.tsx:22-36,107` (Dropdown speichert `z.id`); Verwendung in `frontend_domain_service.py:55-70`, `cloudflare_service.py:60-100`, `shop_lifecycle_settings_service.py` | Dient gleichzeitig als Cloudflare-Zonen-ID (UI/API), als DNS-Hostname-Fallback für Status-/Preview-Zonen und als Default für KI-DNS-Werkzeuge (`ai_proposals/network_proposals.py:23-36,76-90`). `resolve_status_base_domain`/`resolve_operator_preview_base_domain` prüfen den Wert mit `_DOMAIN_RE` als Hostname (`frontend_domain_service.py:23-25`). Wird im UI eine Zonen-ID gewählt, schlägt der Hostname-Regex fehl und der Fallback greift still nicht. Tests setzen dagegen Hostnamen (`test_monitoring_status_pages.py:760`, `test_frontend_domains_and_api.py:36`). |
| **`monitoring_status_base_domain` + `_auto_subdomain_enabled`** | `backend/schemas/panel_settings.py:112-113,185-186`; `backend/routers/panel_settings.py:286-291,461,571-575`; UI `GeneralTab.tsx:589-619`; Locale `de.json:5601-5604` | Status-Zone für `<slug>.<zone>`. Validiert über `normalize_status_base_domain` (`frontend_domain_service.py:73-86`). Kein DNS/TLS. Beeinflusst nur die kanonische URL/`auto_subdomain`-Spalte. |
| **`shop_policy_auto_subdomain_enabled` + `_zone`** | `backend/services/shop_lifecycle_settings_service.py:53-54,89,212,293-302,485-491`; API `backend/routers/shop.py:1988-2016`; UI `ShopLifecycleKarte.tsx:304-335`; Locale `de.json:5752-5755` | Eigene Zone mit eigener Regex `_DOMAIN_ZONE_RE` (`shop_lifecycle_settings_service.py:89`). Erzeugt echte DNS-Einträge über Cloudflare, im Gegensatz zur Status-Auto-Subdomain. Kein Fallback auf `cloudflare_default_zone`. |
| **`frontend_preview_domain`** | Nur `frontend_domain_service.py:51-59`; Test `test_frontend_domains_and_api.py:32-44` | Versteckte Einstellung ohne Schema/API/UI. Fallback auf `cloudflare_default_zone`. |

### 1.3 Profil, UI und vorhandene Berechtigungen

- Profilgruppen: Identität, Schutz, Arbeit, Shop, Gefahr (`frontend/src/pages/Profile.tsx:125-150`; Locale `de.json:6441-6460`). In der Gruppe „Arbeit“ existieren aktuell nur die Tabs `audio` und `ai`; es gibt keine Domain-Felder in `User`- oder Profilmodellen.
- Domain-Eingaben liegen heute getrennt in drei Oberflächen:
  - Server-Webfrontend: `FrontendSettingsPanel.tsx:160-180`.
  - Statusseite: `StatusPageSection.tsx` (Custom-Domain, TXT/A-Hinweise, Verify/Remove, Auto-Subdomain-Anzeige bei `:344`).
  - KI-Projekt: `SingraPublishModal.tsx:368-460`; Modus `ip|cloudflare|external` ist nur lokaler State (`SingraProjectsView.tsx:150-151`), wird nicht gespeichert und bietet keine Auswahl verifizierter Domains.
- Monitoring-bezogene Domain-Berechtigung: `monitoring_custom_domain_enabled` aus Pass/Rolle (`backend/models/passes.py:189`, `backend/models/role_monitoring_quota.py:52`; zusammengeführt in `monitoring_quota_service.py:34,136-138,169`; Prüfung am Endpunkt `routers/monitoring.py:178-185`).
- Weitere DNS-Schreibpfade: KI-Werkzeuge `propose_cloudflare_dns_record`/`propose_cloudflare_dns_delete` schreiben/löschen Cloudflare-Records mit `ai.cloudflare.manage` und fallen ohne `zone_id` auf `cloudflare_default_zone` zurück (`ai_proposals/network_proposals.py:23-36,76-120`; Einordnung in `docs/singra-ai.md:439`). Sie sind nicht an Domain-Eigentum oder Zwecke gebunden.

### 1.4 Caddy und Host-Routing

- `generate_caddy_config` (`caddy_service.py:169-218`) und `generate_proxy_vhost` (`:221-252`) übernehmen die Domain ungeprüft in den Site-Header.
- Nur die Status-Domain wird vor dem Caddy-Schreiben mit `_STATUS_DOMAIN_RE`/`_validate_status_domain` geprüft (`:254-264`).
- Proxy-VHosts sind an `server_id` gebunden (`apply_vhost`, `:347`), Status-VHosts an `page_id` (`apply_status_vhost`, `:495`). Ein KI-Frontend legt eine `Server`-Zeile an und nutzt denselben `server_id`-Schlüssel (`runner.py:421-454`). Spätere Frontend-Settings oder Online-Sync (`frontend_deploy_service.py:972-988`) können denselben VHost überschreiben.
- `StatusHostMiddleware` wird in `backend/main.py:590-591` eingebunden. Sie behandelt nur Status-Hosts; die Panel-Domain wird ausgenommen (`status_host.py:21-24,119-165`).
- Öffentliche Statusrouten: `/status` (Betreiber) und `/s/{slug}` (Kunde) in `backend/routers/status_pages.py`; die Pfad-Fallbacks werden in `status_page_service.py:274-301` gebildet.

## 2. Doppellogik, Inkonsistenzen und Lücken

1. **Vier Domain-Speicher, keine gemeinsame Identität.** Dieselbe Domain kann theoretisch in mehreren Tabellen stehen. `FrontendSettings.domain` ist nur innerhalb der Tabelle unique, `MonitoringStatusPage.custom_domain` nur partiell unique, `Server.public_hostname` hat keine Unique-Bedingung, die KI-Domain liegt nur in Workspace-Meta. Ein globales „eine Domain, ein Inhaber, ein Zweck“ gibt es nicht.
2. **Verifikation ist geteilt, aber nicht zentral.** `verify_domain_records` (`frontend_domain_service.py:240-263`) wird von beiden Services genutzt; Token-Erzeugung (`secrets.token_urlsafe(18)`), Zustandswechsel und Caddy-Anwendung sind in `frontend_domain_service.py:148-177,266-326` und `monitoring_status_domain_service.py:67-89,91-148` doppelt. Unterschiede: Webfrontend prüft gegen die Server-IP, Status gegen Panel-IPs; beide prüfen nur TXT plus IPv4-A, kein AAAA/CNAME und keinen HTTP-Funktionstest. Bei fehlgeschlagener erneuter Verifikation entfernt der Status-Service den VHost, der Frontend-Service lässt einen bestehenden VHost stehen (`frontend_domain_service.py:290-300`).
3. **Kollisionsprüfungen sind asymmetrisch.**
   - Webfrontend prüft nur `FrontendSettings.domain` (`frontend_domain_service.py:158-168`).
   - Statusseite prüft `MonitoringStatusPage`, `FrontendSettings` und reservierte Auto-Subdomain-Labels (`monitoring_status_domain_service.py:20-53`).
   - Server-Verbindungsdomain und KI-Domain werden gegen nichts geprüft.
   - Panel-Host wird nur auf exakte Gleichheit geprüft (`frontend_domain_service.py:143-145`), nicht auf Subdomains oder Elterndomains. Nutzer- und Betreiber-Namensräume sind damit nicht getrennt.
   - `shop_policy_auto_subdomain_zone`, `monitoring_status_base_domain`, `frontend_preview_domain` und `cloudflare_default_zone` werden nicht gegeneinander oder gegen Nutzer-Domains geprüft.
4. **Normalisierung und Zonenvalidierung sind verstreut.** `_DOMAIN_RE` plus Reserved-Suffixe in `frontend_domain_service.py:23-34`, `_STATUS_DOMAIN_RE` in `caddy_service.py:254-264`, `_DOMAIN_ZONE_RE` in `shop_lifecycle_settings_service.py:89`, Hostname-Slug in `server_dns_service.py:38-45`. `cloudflare_default_zone` wird nur getrimmt und gekürzt (`panel_settings.py:569-570`). Zusätzlich ist die Doppelnutzung als Zonen-ID und Hostname-Fallback widersprüchlich (siehe 1.2).
5. **KI-Domain ist ein ungeprüfter Freitextpfad.** `domain` kommt mit `max_length=160` aus dem API-Schema (`routers/ai_projects.py:128`) oder als String aus dem KI-Werkzeug (`ai_tools/project_tools.py:509`) und landet roh im Caddy-Site-Header (`runner.py:443-449`) und in der Cloudflare-Anlage (`runner.py:554-573`). Keine Normalisierung, keine Reserviertenschutz-Prüfung, keine Inhaberprüfung, kein Cleanup. `generate_caddy_config` und `generate_proxy_vhost` selbst validieren ebenfalls nicht.
6. **KI-Erfolg wird nicht als Produktions-URL abgebildet.** Der Runner schreibt `prod_domain` in `.singra-env.json`, aber `get_project_environment` liest `prod_web_url` (`ai_project_service.py:1344`). Ein Schreiber für `prod_web_url` wurde nicht gefunden; die Produktionsdomain ist weder in der DB noch über die API/UI als URL verfügbar. Der Rented-Server-Pfad ignoriert `domain` vollständig (`ai_project_publish.py:323-336`).
7. **Mehrere Basiszonen für denselben Zweck.** Status-Auto-Subdomain und Frontend-Preview fallen beide auf `cloudflare_default_zone` zurück (`frontend_domain_service.py:51-71`), Shop-Subdomains nutzen eine eigene Zone. `frontend_preview_domain` ist versteckt, `monitoring_status_auto_subdomain_enabled` steuert nur die URL, während `shop_policy_auto_subdomain_enabled` echte DNS-Einträge anlegt. Wildcard-DNS/TLS wird nirgends automatisch eingerichtet (`docs/de-docs/self-hosting.md:2607-2617`).
8. **Statusmodell passt nicht zum Zielpfad.** Kunden-Statusseite ist pro Konto (`owner_user_id` unique, `models/monitoring.py:88-110`), der Slug kommt aus dem Benutzernamen (`status_page_service.py:151-168`), der Pfad ist `/s/<slug>` beziehungsweise `/status` (Betreiber). Ein Pfad `msm.mauntingstudios.de/<server-id>/status` pro Server ist damit nicht abbildbar; `MonitoringStatusPage` hat keinen `server_id`-Bezug. Außerdem ist `auto_subdomain` eine gespeicherte, ableitbare Spalte.
9. **VHost-Besitz ist nicht geschützt.** KI-Frontend, Server-Webfrontend und Online-Sync schreiben VHosts über `server_id`; Statusseiten über `page_id`. Der VHost-Schlüssel ist an die Ressource, nicht an den Hostnamen gebunden. Domainwechsel oder parallele Nutzung desselben Hosts können VHosts überschreiben.
10. **Betreiber-Domain hat mehrere Wahrheiten.** Admin-GET liefert DB-`panel_url`, Public-GET den Env-Wert, der Pfad-Fallback bevorzugt DB vor Env, UI zeigt DB-Wert oder `window.location.origin`, Cookies/OAuth/CORS hängen an `MSM_API_URL`/`MSM_PANEL_URL` (`config.py:42-57,432-449`). `install.sh` schreibt `MSM_PANEL_URL` (`install.sh:1667`). Je nach Quelle können kanonische Links und tatsächliche Login-Domain auseinanderlaufen.
11. **Regel für Monitoring-Domains darf nicht verloren gehen.** `monitoring_custom_domain_enabled` ist eine bezahlte/rollenabhängige Freigabe. Eine zentrale Domain-Verwaltung muss diese Prüfung beim Zuordnungszweck Statusseite erhalten; für Webfrontend/Server/KI gibt es heute keine solche Freigabe.

## 3. Vorschlag für einen zentralen Domain-Eintrag

### 3.1 Ort und Bausteine

- **Backend:** neues Modul `backend/services/domain_service.py` als einzige Fachlogik für Normalisierung, Reserviertenschutz, Verifikation, Zuordnung, Funktionsprüfung und URL-Auflösung; neues Modell `backend/models/domain.py`; neuer Router `/api/domains`.
- **Wiederverwenden statt neu bauen:** `_DOMAIN_RE`, Reserved-Suffixe, `expected_panel_ips`, `verify_domain_records`, `panel_public_base_url` aus `frontend_domain_service.py` in den neuen Service überführen. `monitoring_status_domain_service.py` wird ein dünner Adapter oder entfällt. `caddy_service` bleibt Renderer, prüft Hostnamen aber zusätzlich selbst. `cloudflare_service` bleibt Provider-Adapter.
- **Frontend:** neuer Tab `domains` in der Profilgruppe „Arbeit“ (`Profile.tsx:125-150`; neue TabId, z. B. `DomainsTab.tsx`). Keine Admin-Domainverwaltung im Profil; Betreiber-Einstellungen bleiben in den Panel-Settings.
- **Betreiber-Domains** bleiben Konfiguration (`panel_url`, eine einheitliche Betreiber-Basiszone), nicht Teil der Nutzerliste.

### 3.2 Datenmodell

Vorschlag mit zwei Tabellen, weil eine verifizierte Basisdomain mehrere Ressourcen mit unterschiedlichen Hostnamen (Subdomains) versorgen kann.

**`user_domains`** – der zentrale Eintrag pro Nutzer und Domain:

| Feld | Typ/Regel | Zweck |
| --- | --- | --- |
| `id` | Integer, Primary Key | Technischer Schlüssel |
| `owner_user_id` | FK `users.id`, `ON DELETE CASCADE`, not null, indexiert | **Inhaber**. Neue Einträge gehören genau einem Nutzer; Teams sind eine spätere Erweiterung. |
| `domain` | String(253), not null, normalisiert (lowercase, kein Punkt am Ende), global unique | Vom Nutzer hinterlegte Domain, z. B. `example.de` oder `app.example.de`. |
| `verify_token` | String(128), not null | Token für `_msm-verify.<domain>`; nur für den Inhaber sichtbar. |
| `verified` | Boolean, not null, default false | Ergebnis der Eigentumsprüfung (TXT). |
| `verified_at` | Timestamp mit Zeitzone, nullable | Zeitpunkt der letzten erfolgreichen Eigentumsprüfung. |
| `last_checked_at` | Timestamp mit Zeitzone, nullable | Zeitpunkt der letzten DNS-/Funktionsprüfung. |
| `last_error` | Text, nullable | Letzter Prüf- oder Providerfehler für die UI. |
| `created_at`, `updated_at` | Timestamp mit Zeitzone, not null | Standardfelder |

**`domain_assignments`** – Zuordnung einer Domain zu einer Ressource und einem Zweck:

| Feld | Typ/Regel | Zweck |
| --- | --- | --- |
| `id` | Integer, Primary Key | Technischer Schlüssel |
| `domain_id` | FK `user_domains.id`, `ON DELETE CASCADE`, not null | Bezug zum zentralen Eintrag |
| `purpose` | String(32), not null, Check: `ai_project_prod`, `server_connect`, `server_web`, `monitoring_status` | **Zweck**. `server_connect` ist die Spielserver-Adresse, `server_web` das Webfrontend eines Servers; beide brauchen unterschiedliche DNS-Ziele und bleiben daher getrennt. |
| `hostname` | String(253), not null, global unique | Vollständiger Hostname der Zuordnung, z. B. `mc.example.de`; verhindert Kollisionen über alle Zwecke und Ressourcen. Ein Hostname darf nur einem Zweck dienen. |
| `label` | String(63), nullable | Optionales Subdomain-Label; leer bedeutet Apex (`example.de`). |
| `target_type` | String(32), not null, Check: `server`, `ai_project`, `status_page` | Ressourcentyp |
| `target_id` | String(64), not null | Server-ID, Statusseiten-ID oder KI-Projekt-ID (String, weil KI-IDs nicht numerisch sind) |
| `state` | String(24), not null, Check: `pending_dns`, `active`, `error`, `disabled` | Zustand der Zuordnung; nur `active` wird öffentlich geroutet. |
| `last_checked_at`, `last_error` | Timestamp/Text, nullable | Ergebnis der letzten Funktionsprüfung |
| `provider_zone_id`, `provider_record_ids` | String/JSON, nullable | Optionale Cloudflare-Referenzen für Cleanup bei automatisch angelegten Einträgen |
| `created_at`, `updated_at` | Timestamp mit Zeitzone, not null | Standardfelder |

Constraints und Regeln:

- `hostname` ist global eindeutig; zusätzlich unique `(target_type, target_id, purpose)` für genau eine aktive Zuordnung pro Ressource und Zweck. Alte Zuordnungen werden beim Wechsel ersetzt oder auf `disabled` gesetzt und bereinigt.
- Beim Anlegen einer Zuordnung werden Inhaber und Zielberechtigung geprüft: Nutzer muss Eigentümer der Domain sein und Schreibrechte am Ziel besitzen (`server.config.write`/`server.files.write`, `ai.projects.manage` bzw. Projektzugriff, `monitoring.status_page.manage`). Für `monitoring_status` bleibt `monitoring_custom_domain_enabled` als zusätzliche Freigabe erhalten.
- Neue Domains werden erst nach TXT-Nachweis `verified=true`. Eine Zuordnung wird erst nach bestandener Funktionsprüfung `active`.
- `domain_service.resolve_public_url(purpose, target, request)` kapselt die Reihenfolge: aktive eigene Zuordnung vor Betreiber-Fallback. Für Statusseiten ist der Betreiber-Fallback `<panel_base>/<server_id>/status`; für Server-Verbindungen bleibt IP:Port; für KI/Webfrontend ist das Pfadschema noch festzulegen. Keine UI baut URLs selbst zusammen.

### 3.3 Trennung Betreiber/Nutzer und Basiszonen

- **Symmetrische Namensraumprüfung:** Ein Nutzer-Eintrag wird abgelehnt, wenn seine Domain mit der Panel-Domain, einer Betreiber-Basiszone oder einer reservierten Endung identisch ist, darunter liegt oder deren Elterndomain ist. Umgekehrt lehnt das Speichern einer Betreiber-Basiszone ab, wenn sie mit einer verifizierten Nutzer-Domain oder einer Elterndomain davon kollidiert.
- Reservierte Betreiber-Namensräume sind: Panel-Host aus `MSM_PANEL_URL`/`panel_url`, `monitoring_status_base_domain`, die konfigurierte Shop-Auto-Subdomain-Zone und die einheitliche Betreiber-Basiszone. `cloudflare_default_zone` ist primär eine Cloudflare-Zonenreferenz und sollte nicht mehr unbemerkt als DNS-Hostname-Fallback dienen.
- **Aufräumen der Basiszonen:** eine explizite Betreiber-Basisdomain als einzige Quelle; alle automatischen Betreiber-Subdomains (Status, Preview, Shop) leiten sich daraus mit festen Präfixen ab oder werden als Betreiber-Einträge mit `owner=NULL`/Scope `operator` geführt. `frontend_preview_domain` wird entfernt oder sichtbar gemacht. `monitoring_status_base_domain` und `shop_policy_auto_subdomain_zone` werden in dieses Modell überführt. Wildcard-DNS/TLS bleibt dokumentierte Betreiberpflicht und wird nicht vorgetäuscht.

### 3.4 Verifikation und Funktionsprüfung

- **Eigentum:** TXT unter `_msm-verify.<domain>` mit `msm-verify=<verify_token>`, einmal pro zentralem Eintrag. Bestehende `verify_domain_records` bleibt Basis und wird um AAAA/CNAME-Unterstützung sowie getrennte Zielprüfung erweitert.
- **Funktion je Zuordnung:** erwartetes Ziel aus dem Zweck ableiten: Panel-IP/Caddy für Web, KI und Status; Server-IP plus optional SRV für `server_connect`. `state=active` nur bei passendem Nachweis und erfolgreicher Caddy-Anwendung. Bei DNS-Abfallback oder Caddy-Fehler `state=error`, VHost entfernen und Fehler sichtbar machen.
- **Provider-Automatik:** Cloudflare-Records nur mit expliziter Zone und nur nach Inhaberprüfung schreiben. Record-IDs an der Zuordnung speichern und bei Unassign/Delete best-effort löschen. Der bisherige Fallback in `cloudflare_service._resolve_zone_id` auf die erste Zone (`cloudflare_service.py:60-100`) darf für Nutzer- und KI-Flows nicht verwendet werden.

## 4. Umbauplan in Etappen

### Etappe 0 – Bestandsaufnahme (erledigt)

Dieses Dokument im Worktree `wt/domain-research`. Keine Codeänderung.

### Etappe 1 – Zentrales Modell, Service und Profil-UI (additiv)

- Neue Migration (Vorschlag `20261217_02_user_domains.py`; letzte vorhandene Migration ist `20261217_01_maintenance_mode.py`) mit `user_domains` und `domain_assignments`.
- `domain_service.py` mit Normalisierung, Reserviertenschutz, Token/TXT-Prüfung, Zuordnungs-CRUD, Funktionsprüfung und URL-Resolver; bestehende Helfer aus `frontend_domain_service.py` übernehmen.
- `/api/domains`: Liste, Anlegen, Verifizieren, Löschen, Zuordnung anlegen/entfernen. Inhaberprüfung, CSRF, Rate-Limit und Audit-Log (wie bei Status-Domain-Aktionen in `routers/monitoring.py:270-281`).
- Profil-Tab „Domains“ unter „Arbeit“ mit Liste, TXT-Anleitung, Status, Fehlermeldung und Zuordnungsübersicht.
- Noch keine bestehenden Flows umstellen. Damit bleibt das Risiko klein; die neuen Tabellen sind additiv.

### Etappe 2 – Bestehende Web- und Status-Domains übernehmen

- Schreibpfad vereinheitlichen: Bestehende Endpunkte `frontend_deployments.py` und `monitoring.py` delegieren an `domain_service`. Alte Spalten werden nur noch als Kompatibilitätsprojektion von zentralen Zuordnungen aktualisiert und von keinem Code mehr direkt geschrieben.
- Übernahme der vorhandenen Daten:
  - `MonitoringStatusPage`-Kundendomains haben `owner_user_id` und lassen sich eindeutig übernehmen; verifizierte Domains behalten Token/Status, damit keine erneute Verifikation nötig ist. Betreiber-Statusdomains werden Betreiber-Einträge, keine Nutzer-Domains.
  - `FrontendSettings` hat keinen Inhaber (Server haben keine `user_id`). Deshalb keine automatische Zuordnung zu einem beliebigen Nutzer: Domains bleiben vorerst legacy an den Server gebunden und können von einem Nutzer mit `server.config.write` im Profil übernommen werden („In Profil übernehmen“). Bis zur Übernahme bleibt der bestehende Verify-Pfad aktiv. Alternativ kann ein Audit-Log-Eintrag den ursprünglichen Akteur belegen, muss aber geprüft werden.
- Kollisionen im Migrationslauf sammeln und melden statt still zu überschreiben (z. B. Domain in `FrontendSettings` und `MonitoringStatusPage` oder Überschneidung mit Betreiberzone).
- `StatusHostMiddleware` auf zentrale Zuordnung umstellen, mit Übergangs-Fallback auf `MonitoringStatusPage.custom_domain_verified`, bis alle Seiten migriert sind.
- Tests: bestehende Domain-Tests bleiben über die Kompatibilitätsendpunkte grün; zusätzlich zentrale Regeln für Eigentümer, globale Eindeutigkeit und Reserviertenschutz.

### Etappe 3 – KI-Produktion und Server-Verbindungsdomain anschließen

- **KI:** Publish-Payload bekommt `domain_assignment_id` (oder Domain plus Label) statt Freitext; `ai_project_publish` prüft aktive Zuordnung mit Zweck `ai_project_prod` und Projektzugriff. Domain wird vor Caddy/Cloudflare normalisiert und validiert. `prod_web_url` wird geschrieben und in `get_project_environment` geliefert; `prod_domain` bleibt optional als Meta. Bei Domainwechsel/Projektlöschen alten VHost und Cloudflare-Record bereinigen. Rented-Server-Pfad unterstützt Domains entweder explizit oder lehnt den Domainparameter klar ab. Der Modus „Domain über Cloudflare“ im Publish-Modal wird für Nutzer durch die Domainauswahl ersetzt; Betreiber-Subdomains bleiben eine Betreiberfunktion.
- **Server:** `server_dns_service` nutzt für `server_connect` eine aktive Zuordnung. Eigene Nutzer-Domain: manuelle DNS-Prüfung (A/AAAA, optional SRV), kein automatisches Schreiben in die Betreiber-Cloudflare-Zone. Betreiber-Auto-Subdomain bleibt als Betreiber-Funktion erhalten und nutzt die aufgeräumte Basiszone. `Server.public_hostname` bleibt als gecachtes Anzeige-/Kompatibilitätsfeld erhalten, wird aber aus der Zuordnung gespeist; Migration/Update/Delete aktualisieren Zuordnung oder DNS-Referenzen.
- **Caddy:** Validierung zentral vor jedem Schreiben erzwingen und zusätzlich in `generate_caddy_config`/`generate_proxy_vhost` einbauen. Ein Hostname darf nur einen aktiven VHost haben.
- UI: Domainauswahl im `SingraPublishModal` und im `FrontendSettingsPanel`; Server-Detail zeigt die Zuordnung und verlinkt auf das Profil.

### Etappe 4 – Statusseite pro Server und Pfad-Fallback

- Pfad-Fallback auf `msm.mauntingstudios.de/<server-id>/status` umstellen. Dafür braucht das Statusmodell einen Serverbezug oder eine Tabelle `status_page_servers`; die bestehende Kunden-Statusseite pro Konto bleibt als Kompatibilitätsschicht erhalten.
- Middleware/Routen: Die Panel-Domain bleibt unverändert; neue Route für `/<server-id>/status` (nur `GET/HEAD` und Statusunterpfade), status-eigene VHosts nutzen zentrale Status-Zuordnungen. `/s/<slug>` bleibt zunächst erreichbar und leitet auf die neue kanonische URL um.
- Auto-Subdomains: `MonitoringStatusPage.auto_subdomain` wird abgeleitet statt gespeichert; `monitoring_status_auto_subdomain_enabled` wird mit der einheitlichen Betreiber-Basiszone zusammengeführt. Shop- und Preview-Zonen werden auf dieselbe Basis umgestellt oder entfernt.

### Etappe 5 – Altlogik entfernen und Dokumentation nachziehen

- Nach einer Stabilisierungsphase alte Spalten und Dienste entfernen: `FrontendSettings.domain*`, `MonitoringStatusPage.custom_domain*`/`auto_subdomain`, `monitoring_status_domain_service.py`, `frontend_preview_domain`; `frontend_domain_service.py` auf dünne Kompatibilitäts- oder gemeinsame Hilfsfunktionen reduzieren. `Server.public_hostname` nur entfernen, wenn alle Verbraucher auf die Zuordnung umgestellt sind.
- Datenbankänderungen in zwei Releases: erst Schreibpfad umstellen und beobachten, dann Spalten in einer eigenen Migration entfernen.
- Doku und Tests aktualisieren: `docs/de-docs/monitoring.md`, `docs/de-docs/self-hosting.md`, `docs/monitoring.md`, `docs/self-hosting.md`, Locale-Dateien und die bestehenden Testverträge (`test_frontend_domains_and_api.py`, `test_monitoring_status_pages.py`, `test_monitoring_p3.py`, `test_monitoring_status_page_base_url.py`, `test_shop_phase6_transparency.py`, `test_cookie_domain_consistency.py`).

## 5. Risiken

| Risiko | Auswirkung | Gegenmaßnahme |
| --- | --- | --- |
| **Unklarer Inhaber bestehender Frontend-Domains** | Falsche Zuordnung oder Rechteverlust, weil `Server` keine Owner-Spalte hat | Kein automatischer Inhaberwechsel; Übernahme durch berechtigten Nutzer („In Profil übernehmen“) oder Nachweis über Audit-Log; Legacy-Zugriff bis zur Übernahme erhalten |
| **Betreiber-/Nutzer-Überschneidung** | Nutzer-Domain kapert Panel/Status/Shop-Traffic oder Betreiber nutzt fremde Domain | Symmetrische Prüfung auf Gleichheit, Sub- und Elterndomain; Prüfung auch beim Ändern der Betreiber-Basiszone; reservierte Endungen |
| **Globale Hostkollision und VHost-Überschreiben** | Falscher Dienst unter einer Domain, Ausfall durch Caddy-Reload | Global unique `hostname`; eine aktive Zuordnung pro Host; VHost-Prüfung vor Apply; Konflikt als 409 melden |
| **Ungeprüfte Hostnamen in Caddy** | Fehlerhafte oder manipulierte Caddy-Konfiguration durch KI-Freitext/API | Normalisierung und Regex zentral erzwingen, zusätzlich in Caddy-Renderern; `max_length` allein reicht nicht |
| **Cloudflare-Fehlzone und verwaiste Records** | Einträge landen in falscher Zone oder bleiben nach Löschen bestehen | Explizite Zone statt „erste Zone“; Record-IDs an Zuordnung; Cleanup mit Wiederholung; KI-DNS-Werkzeuge auf sichere Zonen/Permissions begrenzen |
| **Verifikation täuscht Funktion vor** | Domain gilt als aktiv, ist aber per TLS/HTTP nicht erreichbar | Eigentum (TXT) und Funktion (A/AAAA/CNAME/SRV plus optionaler HTTP-Check) getrennt speichern; Caddy-Apply nur bei Erfolg; Fehlerzustand in UI |
| **Panel-URL-Widerspruch** | Falsche Einladungs-/Statuslinks, Cookie- oder CORS-Fehler | Eine kanonische Quelle (`MSM_PANEL_URL`) für Resolver und Anzeige; DB-Altwerte migrieren oder ignorieren |
| **Monitoring-Quote wird umgangen** | Bezahlte/rollenabhängige Custom-Domain-Freigabe greift nicht mehr | `monitoring_custom_domain_enabled` beim Zuordnungszweck `monitoring_status` prüfen, unabhängig von der UI |
| **Statusmodell-Bruch** | Bestehende `/s/<slug>`-Links, Sitemaps und Status-Hosts brechen | Eigene Etappe mit Redirects und Kompatibilitätsrouten; Middleware-Tests für Custom-, Zonen- und Pfad-Hosts |
| **KI-Publish-Regression** | Veröffentlichung schlägt fehl oder Domain wird still ignoriert (Rented-Server) | API, UI und KI-Werkzeug gemeinsam ändern; Rented-Server-Verhalten explizit machen; IP-Modus als Fallback behalten |
| **Doppelte Wahrheit während der Übergangszeit** | Alte und neue Tabellen laufen auseinander | Zentraler Service ist einziger Schreibpfad; Altspalten nur lesend/projiziert; Vertragstests; Entfernung in Etappe 5 |
| **Wildcard-DNS/TLS nicht vorhanden** | Auto-Subdomain zeigt auf toten Host | Betreiber-Basiszone und Wildcard-Pflicht dokumentieren; ohne bestätigte Wildcard-Freigabe Pfad-Fallback als kanonisch |

## 6. Offene Entscheidungen vor Etappe 1

1. **Inhabermodell:** persönliche Domains pro Nutzer (empfohlen für Profil) oder zusätzlich Teams? Falls Teams: `team_id` optional und Berechtigungsprüfung erweitern.
2. **Domain-Eingabe:** Wird eine Basisdomain eingegeben und das System erzeugt Subdomains (`app.`, `mc.`, `status.`), oder wird jeder Hostname einzeln verifiziert? Das Modell oben unterstützt beides; die UX sollte eine Variante klar führen.
3. **Betreiber-Basiszone:** eine gemeinsame Basisdomain für Status, Preview und Shop oder weiterhin getrennte Betreiber-Zonen? Empfehlung: eine Basis mit festen Präfixen, damit DNS/TLS und Reserviertenschutz einfach bleiben.
4. **Statusseite pro Server:** bestehende Seitenstruktur pro Konto beibehalten und serverseitige Ansichten ergänzen oder auf Seiten pro Server umstellen? Das beeinflusst Route, Sitemap und Datenmigration.
5. **KI-Rented-Server:** Domains dort unterstützen oder Domainparameter klar ablehnen? Heute wird `domain` in diesem Pfad ignoriert.
6. **Cloudflare-Automatik für Nutzer-Domains:** Nur manuelle DNS-Prüfung oder auch automatische Record-Anlage? Automatik setzt voraus, dass die Domain in der Cloudflare-Zone des Betreibers liegt, was der physischen Trennung widersprechen kann.
7. **Altbestand:** Wie werden vorhandene `FrontendSettings`-Domains ohne Owner übernommen, und wer darf eine Domain übernehmen, wenn mehrere Nutzer Rechte am Server haben?
