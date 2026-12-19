# Konto-Abo-Pass, Kontingente, Kosmetik & Profil-Level

Diese Dokumentation beschreibt das Konto-Abonnement-System von Maunting Service Manager (MSM Phase 3): den whitelabel-fähigen Konto-Pass (`Maunting Pass` bzw. `<Markenname> Pass`), die saubere Trennung zwischen Rollen und Pass-Stufen, die zentrale Kontingentprüfung über alle Module, benutzerdefinierte Kosmetik mit 1:1-Zonen-Vorlagen, das dauerhafte Konto-Level sowie Singras Planungswerkzeug.

Die englische Fassung liegt unter [docs/passes.md](../passes.md). Im Panel steht die kompakte Referenz unter **Dokumentation → Pässe** (`/docs/passes`) bereit.

---

## Aktivierung, Whitelabeling & Rollen-Trennung

### Modul-Schalter (`passes_enabled`)

Das Pass-Modul lässt sich jederzeit unter **Einstellungen → Allgemein** oder direkt im Kopf von **Einstellungen → Pässe** (`panel.settings.write`) umschalten.

- **`passes_enabled = false`:** Alle Endpunkte unter `/api/passes*` antworten mit HTTP `404` (`Das Pass-Modul ist deaktiviert.`). `pass_entitlement_service.get_effective_pass_plan` gibt `None` zurück, wodurch sämtliche Kontingente wieder über die jeweiligen Rollen-Limits (`RoleAiLimit`, `RoleVaultQuota`, `RoleAiProjectQuota`, `RoleFrontendBuildQuota`, `RoleResourceQuota`, `RoleMonitoringQuota`, `RoleDomainQuota`, `RoleDocsQuota`) laufen.
- **Oberflächen-Steuerung:** Web-Panel (`/pass`; `/passes` und `/paesse` leiten auf `/pass` um), Maunting Smart System (`MSS`) und Maunting Pontis blenden Pass-Navigation aus; in den Privatsphäre-Einstellungen entfällt `social_show_passes` und öffentliche Profile liefern keinen `pass_summary`-Block aus.

### Whitelabel-Namensregel

Beim Whitelabeling ersetzt MSM ausschließlich das Wort **`Maunting`** durch `branding.custom_name` — **`Pass`** bleibt stets erhalten (`branding_service.get_default_pass_name`):

- Ohne eigenes Branding: **`Maunting Pass`**
- Mit Branding (z. B. `CloudForge`): **`CloudForge Pass`**

### Saubere Trennung: Rollen vs. Pass-Stufen

Bei aktivem Pass-System (`passes_enabled = true`) und vorhandenen `PassPlan`-Einträgen gilt:

- **Rollen (`Role`)** steuern ausschließlich **Berechtigungen** (Zugriff auf Seiten, Serveraktionen und Verwaltungsbereiche).
- **Pass-Stufen (`PassPlan`)** liefern als einzige Quelle (`pass_entitlement_service`) sämtliche Konto-**Kontingente und Vorteile**: KI-Token-Fenster, erlaubte KI-Modelle, Echtzeit-/Diktatminuten, Reasoning-Stufe, Memory-Limit, Tresor-Speicher, Mounting-Docs-Speicherlimit (`docs_storage_mb`), KI-Coding-Projekte, Frontend-Deploy-Builds, Server-Backup-Slots & -Speicher, automatische Backup-Zeitpläne, Lifetime-Server-Slots, Monitoring- und Domain-Grenzen, Team-Limits, eigene Kosmetik-Uploads, Animationen sowie das Profil-Abzeichen.
- **Ein-Weg-Regel:** Auch die Free-Stufe liefert alle Mengen, Limits, Modellfreigaben, den Kontextdeckel und den Soft-Cap allein. Rollen-Kontingente werden bei aktivem Pass nie als Boden gemischt (kein `ohne_abo`, kein `is_default_fallback`). Erst `passes_enabled = false` schaltet wieder auf Rollen um; gespeicherte Werte bleiben erhalten.
- **5-Stunden-Soft-Cap (`ai_soft_cap_downgrade` ↔ `soft_cap_downgrade`):** Ist der Soft-Cap aus, sperrt das 5-Stunden-Limit hart. Ist er an, weicht nur der Singra Router auf den Fallback-Pool aus, solange 24h-, 7d- und 30d-Limit frei sind. Direkte Einzel-Provider sperren beim 5h-Limit auch mit Soft-Cap hart.
- **Sichtbare Kontingentsperre im KI-Chat:** Der Chat zeigt das erschöpfte Fenster als Banner (`role="status"`), sperrt Texteingabe, Diktat, Sprachmodus und Anhänge und nennt die exakte Freigabe-Uhrzeit aus `next_window_resets`. Nach Ablauf entsperrt er von selbst; das Modell bleibt wählbar.
- **Inhaber-Konten (`is_owner = true`):** Besitzen immer unbegrenzte Kontingente.

---

## Pass-Stufen, Abrechnung & Downgrade-Verhalten

### Standard-Tarife (`pass_plans`)

Administratoren können alle Stufen unter **Einstellungen → Pässe → Stufen** (`passes.manage`) anpassen oder über `POST /api/passes/admin/plans/reset-defaults` wiederherstellen:

| Stufe | Standardpreis | Tresor / Backups | Lifetime-Slots | Teams | Kosmetik |
| --- | --- | --- | --- | --- | --- |
| `free` (`is_default_free`) | `0 €` | `128 MB` / `2` Backups je Server (`5 GB` Speicher), manuell | `1` aktiver Lifetime-Server | `0` eigene Teams (max. `5` Mitglieder) | Kein Katalog-Zugang, keine eigenen Uploads, keine Animation |
| `plus` | `4,99 €/Monat` (`49,90 €/Jahr`) | `1 GB` / `5` je Server (`50 GB`), Auto-Backups | `3` aktive Lifetime-Server | `5` eigene Teams (max. `15` Mitglieder) | `5` eigene Uploads + Animation (Abzeichen `Plus`) |
| `pro` (`is_featured`) | `9,99 €/Monat` (`99,90 €/Jahr`) | `4 GB` / `15` je Server (`250 GB`), Auto-Backups | `8` aktive Lifetime-Server | `10` eigene Teams (max. `40` Mitglieder) | `15` eigene Uploads + Katalog + Animation (Abzeichen `Pro`) |
| `max` | `14,99 €/Monat` (`149,90 €/Jahr`) | `10 GB` / `50` je Server (`1.000 GB`), Auto-Backups | unbegrenzt (`null`) | unbegrenzt (`null`) | `50` eigene Uploads + Katalog + Animation (Abzeichen `Max`) |

Leere Zahlenfelder stehen für unbegrenzte Kontingente (`null`). In allen vier Standardstufen ist `ai_allow_all_models` gesetzt (`True`); die Free-Stufe bleibt mit `ai_router_only = True` auf den Singra Router begrenzt, Plus, Pro und Max erlauben auch direkte Provider.

### Stufenrollen (`PassPlanRole`) und Grenzen der Stufenverwaltung

Eine Pass-Stufe kann bestehende Rollen tragen (`pass_plan_roles`, Migration `20261215_02`). Die Bindung wird über `role_ids` an `POST /api/passes/admin/plans` gesetzt und an `PUT /api/passes/admin/plans/{plan_id}` mit `role_ids` ersetzt; unbekannte Rollen-IDs lehnt der Dienst mit HTTP `422` ab.

- **Nur bei aktiver Stufe:** Die Rollen einer Stufe wirken ausschließlich für Konten, deren wirksame Stufe diese Stufe ist (`pass_entitlement_service.effective_pass_role_ids_for_users`: aktives Abo, sonst die Standard-Free-Stufe). Sie werden nie in `user_roles` geschrieben. Endet der Pass oder wechselt die Stufe, ändert sich die wirksame Rollenmenge automatisch; eigene Rollen der Nutzer bleiben unberührt.
- **Rechteanzeige:** `GET /api/passes/plans/{plan_id}/capabilities` liefert die Rechte der gebundenen Rollen ohne Rollennamen und IDs. In der Benutzerverwaltung zeigt `effective_pass_info_for_users` die wirksamen Stufenrollen neben den eigenen Rollen.
- **Höchstens 6 Stufen:** `MAX_PASS_PLANS = 6` gilt für alle Stufen, auch inaktive. Ein weiteres `POST /api/passes/admin/plans` antwortet mit HTTP `409`.
- **Eindeutiger Slug:** Der Slug wird normalisiert (Kleinbuchstaben, Bindestriche) und ist ohne Rücksicht auf Groß-/Kleinschreibung eindeutig; ein doppelter Slug liefert HTTP `409`.
- **Löschen nur ohne Abos:** `DELETE /api/passes/admin/plans/{plan_id}` antwortet mit HTTP `409`, solange irgendeine `UserPassSubscription` (aktiv, `past_due` oder historisch) auf die Stufe zeigt; stattdessen wird die Stufe deaktiviert. Die Standard-Free-Stufe lässt sich weder löschen noch deaktivieren (HTTP `422`).
- **Rollen-Quota-Endpunkte gesperrt:** Solange `passes_enabled` aktiv ist, antworten alle PUT-Routen der Rollen-Kontingente mit HTTP `409`:
  - `PUT /api/ai/settings/role-limits/{role_id}`
  - `PUT /api/settings/tresor-speicher/{role_id}`
  - `PUT /api/roles/{role_id}/frontend-quota`
  - `PUT /api/roles/{role_id}/ai-project-quota`
  - `PUT /api/roles/{role_id}/resource-quota`
  - `PUT /api/roles/{role_id}/monitoring-quota`
  - `PUT /api/roles/{role_id}/domain-quota`
  - `PUT /api/roles/{role_id}/docs-quota`
  Kontingente werden dann nur in den Pass-Stufen gepflegt; Rollen legen nur Berechtigungen fest. Ist `passes_enabled = false`, werden alle Rollen-Limits zentral unter **Rollen (`/roles`)** bearbeitet (Reiter *Limits* mit einklappbaren Kategorien *KI*, *Tresor*, *Backups*, *Sonstiges* sowie eigener Reiter *Monitoring*). Die früheren Bereiche unter *Einstellungen → KI* und *Einstellungen → Tresor-Speicher* verlinken direkt dorthin.
- **Mounting Docs im Pass- und Rollen-System:** Zwei globale Rechte trennen Nutzung und Bearbeitung: `docs.use` erlaubt Lesen und Exportieren, `docs.edit` erlaubt Anlegen, Bearbeiten, Duplizieren, Checkpoints und Wiederherstellen. Das Speicherlimit pro Konto (`PassPlan.docs_storage_mb` bei aktivem Pass, sonst `RoleDocsQuota.docs_storage_mb`; Owner unbegrenzt) summiert `state_bytes + asset_bytes + revision_bytes` über alle Teams eines Eigentümers (`docs_quota_service`). Bei Erreichen des Limits sperren alle Schreibpfade mit HTTP `507` (`DOCS_SPEICHER_VOLL`); Lesen, Exportieren und Löschen bleiben möglich. Die technischen Schutzgrenzen in `docs_service.py` gelten zusätzlich.

### Monats-/Jahres-Checkout, Geschenke & Stripe-Abgleich

- **`GET /api/passes/overview`:** Liefert `brand_name`, alle aktiven `plans`, den aktuellen Abo-Status (`subscription`), Live-Verbrauchswerte (`usage` für KI-Monatstokens, Tresor-Bytes, Mounting-Docs-Bytes `docs_used_bytes`/`docs_quota_bytes`, KI-Projekte, aktive Lifetime-Server, eigene Kosmetik-Uploads), das dauerhafte `account_level`, `payment_mode` sowie gespeicherte `billing_defaults`.
- **`POST /api/passes/checkout`:** Unterstützt `billing_interval` (`"month"` oder `"year"`), optionales Verschenken per `target_username` (Selbstbeschenkung wird mit HTTP `422` abgewiesen, unbekanntes Ziel mit `404`, deaktiviertes Ziel mit `403`), Shop-Gutscheine (`ShopCoupon`) und Rechnungsdaten (`ShopOrder`, `ShopOrderItem` mit `kind="pass"`, `ShopSubscription`). Die Rechnungsdaten sind optional: Rechnungs-E-Mail allein oder eine vollständige Anschrift (nur vollständig oder leer, sonst HTTP `422`). Produktiv erfolgt die Abrechnung wiederkehrend über Stripe (`stripe_service`); im Entwicklungsmodus (`settings.debug = True`) steht `use_demo` bereit.
- **`POST /api/passes/cancel` & `/reactivate`:** Beendet das Abo zum Periodenende (`cancel_at_period_end = true`) oder reaktiviert es vorher wieder.
- **Doppel-Abo-Schutz & Scheduler:** Ein partieller Unique-Index (`uq_user_pass_subs_active_user` auf `status IN ('active', 'past_due')`) verhindert zwei parallele aktive Pässe pro Konto. Stripe-Webhooks (`on_order_paid`, `sync_from_shop_subscription`, `on_order_refunded`) sowie der Scheduler (`expire_due_pass_subscriptions`) halten den Status automatisch synchron.

### Öffentliche Verkaufsseite im Shop (`/pass`) und Kasse (`/pass/kasse`)

Der Hoster-Shop bietet eine öffentliche Pass-Seite (`/pass`), die ohne Konto funktioniert. Die alten Pfade `/passes` und `/paesse` leiten auf `/pass` um. Sie liegt im Shop-Layout und nutzt die Darstellung der eigenen Pass-Seite (`PassShowcase.tsx`).

- **Route:** `/pass` (`frontend/src/shop/pages/ShopPass.tsx`) und `/pass/kasse?plan=<id>&interval=month|year` (`frontend/src/shop/pages/ShopPassKasse.tsx`), nachgeladen neben den übrigen Shop-Routen in `App.tsx`. Der Shop-Kopf (`ShopKopf.tsx`), der Footer (`ShopRahmen.tsx`) und ein Teaser auf der Shop-Startseite (`ShopStart.tsx`) verweisen darauf — jeweils nur, solange `passes_enabled` aktiv ist.
- **Gemeinsame Kasse:** Shop- und Pass-Checkout teilen sich `frontend/src/shop/components/ShopKasseRahmen.tsx` (gleiche Felder, optionale Rechnungsanschrift, optionale Gutscheine, gleiche Schritte bis zur Erfolgsmeldung). Passt spezifisch sind nur Produktzusammenfassung und Geschenk-Option; der frühere Dialog (`PassCheckoutDialog`) ist entfernt.
- **Katalog-Endpunkt:** `GET /api/passes/public` liefert eine `PublicPassesCatalogResponse` (`enabled`, `brand_name`, `active_modules`, `plans`) ohne Anmeldung. Bei `passes_enabled = false` antwortet er mit HTTP `404` ("Das Pass-Modul ist deaktiviert.") und serialisiert Stufen mit `subscriber_count=0`, damit Abonnentenzahlen das Panel nie verlassen. Fehlende Standard-Stufen legt der erste Aufruf an (`ensure_default_pass_plans`).
- **Gutschein-Bereich:** `ShopCoupon.scope` kennt neben `all`, `plans` und `addons` den Wert `pass`. Ein Pass-Gutschein wird nur auf der Pass-Seite und in der Pass-Kasse angezeigt/eingelöst; Tarif- und Add-on-Gutscheine gelten nicht für den Pass und umgekehrt (geprüft in `shop_coupon_service.validate_coupon_for_order` und bei der Vorschau). Storefront-Banner filtern nach Route, Rabatt-Badges nach Produktbereich.
- **Gemeinsame Komponenten:** `frontend/src/components/passes/PassShowcase.tsx` enthält `PassPricingSection`, `PassFeatureExplorer` und `PassFaqSection`. `/passes` und `/pass` rendern dieselben Bausteine, damit Preise, Modul-Vorteile und FAQ auf beiden Seiten gleich bleiben.
- **Rückverweis aus dem Profil:** Bei aktivem Pass verlinkt die KI-Verbrauchskarte (`AiUsageCard.tsx`) auf `/passes` und nennt die Marken-Stufe im Beschreibungstext.

### Add-ons zusätzlich zum Pass

Shop-Add-ons bleiben neben dem Konto-Pass verfügbar. Verbindliche Regel: **Pass-Stufe plus gekaufte Extras ergeben das Kontingent**.

- **Geltungsbereich:** Die Pass-Stufe gehört zum Konto und liefert die kontoweiten Grenzen (`pass_entitlement_service`). Add-ons tragen einen Umfang (`ShopAddon.scope`): kontoweite Add-ons (`ai_quota`, `vault`, `role`) gelten für das ganze Konto, servergebundene (`slots`, `backups`, `disk`) für genau einen Server. Die alte Kategorie `storage` hat keinen Umfang und steht auf der Legacy-Liste.
- **Additive Werte:** `extra_slots`, `extra_ai_tokens` (je Tag oder je Monat), `extra_backups`, `extra_storage_mb` und `extra_vault_mb` kommen auf den Wert der Pass-Stufe oben drauf. Kein Add-on ersetzt einen Stufenwert oder verkauft dasselbe Kontingent doppelt. Ein Add-on ändert weder Modellwahl noch Kontextgröße.
- **Wo die Extras landen:** `ai_quota_service` addiert die KI-Tokens mit ihrem Zeitraum, `storage_quota_service` Tresor-Speicher auf das Konto; Rollen-Add-ons vergeben bei aktivem Pass nur Rechte, keine Mengen (`shop_addon_service.resolve_role_benefits`). Backup-Slots je Server kommen aus `resolve_backup_policy`. `shop_server_apply_service` hält die Platte eines Servers auf der gebuchten Menge. Kontoweite Zeilen zählen nur kontoweit: ein servergebundenes Add-on hebt nie ein Kontingent des ganzen Kontos.
- **Wirkung pro Server:** Extra-Spielerplätze sind servergebunden; `shop_slot_service` führt sie über `read_configured_slots` und `apply_server_slots` in der Konfiguration des jeweiligen Servers.
- **Backup-Speicher nur aus der Stufe:** `max_backup_storage_mb` kommt allein aus der Pass-Stufe; ein Add-on für Backup-Speicher gibt es nicht.
- **Team-Server (offene Entscheidung):** Nur der Eigentümer eines Serververtrags kann für diesen Server Add-ons kaufen. Ein Teammitglied erhält HTTP `422`. Das ist der aktuelle Stand; ob Team-Verträge ein eigenes Modell bekommen, entscheidet Maik.
- **Abos:** Add-ons behalten ihr eigenes `ShopSubscription` und wechseln über `switch_addon_subscription` auf ein günstigeres Add-on; die Pass-Stufe ändern sie nie.

### Schonendes Downgrade (`reconcile_user_after_pass_change`)

Läuft ein bezahlter Pass ab, wird erstattet oder vom Betreiber entzogen, greift ein sicheres Downgrade ohne Datenverlust:

1. **Lifetime-Server:** Überzählige aktive Lifetime-Server oberhalb von `max_active_lifetime_servers` werden **gestoppt** (neueste zuerst) — Serverdateien und Welten bleiben vollständig erhalten. Neue oder weitere Lifetime-Starts über dem Limit werden mit HTTP `403` abgelehnt.
2. **Eigene Kosmetik-Uploads:** Bereits hochgeladene private Rahmen, Banner und Hintergründe (`owner_user_id == user.id`) bleiben erhalten; lediglich neue Uploads oberhalb des kleineren Limits werden blockiert (`403`).
3. **Katalog-Kosmetik:** Artikel, die nur über `includes_catalog_cosmetics` genutzt wurden (ohne eigenen Shop- oder Admin-Besitz), werden automatisch abgelegt.
4. **Backup- & KI-Grenzen:** Überschreitet ein Backup `max_backups_per_server` bzw. `max_backup_storage_mb` oder sind automatische Backups in der Stufe deaktiviert, blockieren Server-Endpunkte mit HTTP `403` und Singras Server-Planer wirft `AiActionValidationError`.

### Dauerhaftes Konto-Level & Anti-Abuse

Unabhängig vom Pass-Abonnement berechnet `achievement_service.berechne_konto_level` ein kontoweites Prestige-Level aus Errungenschaftspunkten und verifizierter Aktivitätszeit:

$$\text{Gesamt-XP} = \text{earned\_points} + \left\lfloor \frac{\text{active\_time\_seconds}}{60} \right\rfloor \cdot 2$$

Der Übergang von Stufe $L$ nach $L+1$ kostet `200 + 10 * (L - 1)` XP (`BASE_LEVEL_STEP_XP = 200`, `LEVEL_STEP_INCREMENT_XP = 10`). Serverseitige Kontrollen (`MAX_ACTIVITY_PING_SECONDS = 300`, globales Wanduhr-Lock über alle Kategorien, Tagesdeckel `MAX_DAILY_ACTIVITY_SECONDS = 50.400` Sekunden, Kontoalter-Deckel und `reconcile_account_xp_integrity`) verhindern Manipulationen.

---

## Profil-Privatsphäre & Bereichsschalter

Die Profilsichtbarkeit ergänzt `social_privacy` (`private`, `friends`, `public`) um vier granulare Schalter unter `PATCH /api/social/privacy`:

| Schalter | Standard | Gesteuerter Profilbereich |
| --- | --- | --- |
| `social_show_info` | `true` | Online-Präsenz und freiwilliger Info-Text |
| `social_show_activity` | `true` | Erfasste aktive Nutzungszeit nach Kategorien |
| `social_show_achievements` | `true` | Errungenschaften sowie Anzeige des Konto-Levels |
| `social_show_passes` | `true` | Aktive Pass-Stufe und Profil-Abzeichen (nur bei `passes_enabled`) |

Kontoinhaber sehen ihr Profil im WYSIWYG-Modus (`ProfilTab.tsx`) genauso wie externe Besucher (`ProfilKopf.tsx`, `Benutzerprofil.tsx`, `TageszeitHintergrund.tsx`, `MauntingCardView.tsx`). Bei `social_privacy = "private"` bleiben alle Bereichsschalter deaktiviert; sicherheitsrelevante Abzeichen (`nur_fuer_den_inhaber`) werden Dritten nie angezeigt.

---

## Gemeinsamer Kosmetik-Katalog, eigene Uploads & 1:1-Vorlagen

Globale Kosmetik verwalten Betreiber unter **Einstellungen → Pässe → Kosmetik** sowie für den Einzelverkauf unter **Einstellungen → Shop & Hoster → Sortiment → Kosmetik**. Je nach Pass-Stufe erhalten Konten Zugriff auf den gesamten globalen Katalog (`includes_catalog_cosmetics`) und/oder das Hochladen eigener Designs (`can_upload_custom_cosmetics`, `max_custom_cosmetics`, `can_use_animated_cosmetics`).

### Grafikvorgaben, Auto-Skalierung & Sanitisierung

Sowohl Admin-Uploads (`POST /api/cosmetics/admin`) als auch private Nutzer-Uploads (`POST /api/cosmetics/me/custom`) durchlaufen `cosmetic_service.sanitize_cosmetic_upload`:

| Typ (`kind`) | Zielmaß (Mindestmaß) | Max. Dateigröße | Erlaubte Formate | Zusatzprüfung |
| --- | --- | --- | --- | --- |
| `avatar_frame` | `512 × 512 px` | 10 MiB (`10.485.760` Bytes) | PNG, APNG, WebP, GIF | Kein JPEG; Alpha-Kanal mit mind. 95 % Transparenz im Innenkreis (Radius 32 % der Breite, Alpha ≤ 10) |
| `profile_banner` | `1200 × 320 px` | 15 MiB (`15.728.640` Bytes) | PNG, APNG, WebP, GIF, JPEG | Größere 15:4-Bilder werden je Frame per Lanczos skaliert |
| `profile_background` | `1920 × 1080 px` | 25 MiB (`26.214.400` Bytes) | PNG, APNG, WebP, GIF, JPEG | Größere 16:9-Bilder werden je Frame per Lanczos skaliert |

Weitere Grenzen (`cosmetic_service.py` / `body_limit.py` mit 30 MiB Limit): `MIN_MEDIA_BYTES = 32` Bytes, maximal `MAX_COSMETIC_FRAMES = 180` Animationsframes (`20..10.000` ms je Frame), Entfernen sämtlicher EXIF-/ICC-Metadaten, Kodierung als WebP (`WEBP_QUALITY = 85`) sowie zusätzliches Standbild `_static.webp` für `prefers-reduced-motion: reduce`.

### Zonen-Vorlagen & Private Isolation

- **Offene 1:1-Vorlagen:** `GET /api/cosmetics/templates/{kind}` steht jedem angemeldeten Benutzer (`get_current_user`) in der Profil-Sammlung und im Aussehen-Dialog zur Verfügung: **Rot** markiert verdeckte Flächen (Avatar-Mitte, Profilkarten-Spalte), **Grün** das Hauptmotiv und **Gelb** Beschnitt-Ränder.
- **Saubere Isolation (`owner_user_id`):** Eigene Uploads speichern `owner_user_id = user.id` und `source = "custom"` und bleiben im Shop (`/api/cosmetics/shop`) sowie in der Admin-Katalogliste (`/api/cosmetics/admin`) konsequent ausgefiltert (`owner_user_id IS NULL`). Über `DELETE /api/cosmetics/me/custom/{cosmetic_id}` lassen sich eigene Dateien jederzeit entfernen.

---

## Singra-Pass-Werkzeug, Rechte und Moderation

### KI-gestützte Tarifplanung (`pass_tools.py`, `pass_proposals.py`)

Singra unterstützt Administratoren bei der Gestaltung und Anpassung von Pass-Stufen. Voraussetzung sind immer das aktive Pass-Modul (`passes_enabled = true`) sowie **beide** globalen Berechtigungen (`passes.manage` und `ai.passes.manage`):

- **`read_pass_planning_context` (`global_read`):** Liest den Markennamen, alle `PassPlan`-Tarife (höchstens `6` durch `MAX_PASS_PLANS`) mit ihren Grenzen, gebundenen Stufenrollen (`role_ids`, `roles`, `has_ai_role`, `has_linked_roles`) und Abonnentenzahlen, alle verfügbaren Rollen (`available_roles` mit `assignable`-Hinweis), die aktiven Panel-Module (`active_modules`), bis zu `20` aktive Shop-Coupons (nur bei aktivem Shop) sowie bis zu `20` persönliche und `20` Team-Memories (redigiert).
- **`propose_pass_plan_upsert` (`global_write`, `immer_bestaetigen=True`):** Erstellt nach ausdrücklicher Bestätigung eine neue Pass-Stufe oder aktualisiert einen bestehenden Tarif anhand von `plan_id` bzw. `slug` (Preise für Monat/Jahr, KI-, Tresor-, Backup-, Lifetime-, Team- und Kosmetik-Grenzen sowie `role_ids` inkl. Eskalationsschutz und Admin-Sperre wie im Panel). Werkzeuge für Abos, Zahlungen, Rechnungen oder Erstattungen gibt es für die KI bewusst nicht.

### Berechtigungen & Benutzername-Moderation

| Recht | Geltungsbereich | Zweck |
| --- | --- | --- |
| `passes.use` | Global (auch als Shop-Tarifrecht zulässig) | Pass-Übersicht ansehen, Abo abschließen/verschenken, Kündigung oder Reaktivierung verwalten |
| `passes.manage` | Global | Pass-Stufen pflegen, Standards zurücksetzen, Abonnenten einsehen, Stufen per Benutzername zuweisen oder entziehen, Katalog-Kosmetik verwalten |
| `ai.passes.manage` | Global (zusammen mit `passes.manage`) | Erlaubt Singra den Aufruf von `read_pass_planning_context` und `propose_pass_plan_upsert` |

Betreiber vergeben oder entziehen Pass-Stufen über `POST /api/passes/admin/assign` (per `username`, optional mit `duration_days`) und `POST /api/passes/admin/revoke` (mit Pflichtgrund `reason`). Jeder Eingriff löst `reconcile_user_after_pass_change` sowie einen Audit-Eintrag (`audit_service.record_privileged_action`) aus.

---

## Kontoweit oder servergebunden

Der Pass gilt für dein Konto. Extras gelten für einen Server.

### Pass an und Pass aus

- **Pass an:** Alle Kontingente kommen allein aus der Pass-Stufe, auch in der Free-Stufe. Rollen-Kontingente werden nicht gemischt; die Rolle gibt nur Berechtigungen vor.
- **Pass aus:** Es gelten wieder die Grenzen der Rollen. Es werden keine Daten gelöscht.
- **Ein Extra zählt genau einmal:** Es hängt am Server und wird nicht doppelt gerechnet.

### Modelle und Router

- Modelle und Router kommen nur aus dem Grundwert: Pass-Stufe oder Rolle.
- Extras ändern die Modellwahl nicht.

### Kontextgröße

- Die Pass-Stufe hat ein Feld für die Kontextgröße.
- Der KI-Rechner liefert sie mit Herkunft, so wie jede andere Menge.
- Ist in der Stufe nichts gesetzt (`null`), gilt der Standarddeckel (`ANFRAGE_DECKEL_TOKENS = 44.000` Token). Rollenwerte gelten nur, wenn das Pass-System aus ist.

### Tresor voll

- Ist der Tresor voll, kannst du weiter lesen.
- Speichern geht erst wieder, wenn du Platz frei machst.
- Nichts wird gelöscht.

### Extras am Server

- Platte und Backups hängen an einem Server.
- Die Platte wird bei Kauf, Verlängerung, Auslauf und Kündigung nachgezogen. Eine Pause setzt sie für die Dauer der Pause aus.
- Backups werden nicht nachgezogen. Ihre Grenze gilt ab dem nächsten Backup.
- Passt die kleinere Menge nicht in die Daten, bleibt die Platte groß. In den Abos steht dann ein Hinweis, und der Knopf setzt es erneut.
- Ist der Backup-Platz voll, bleibt alles liegen. Nur ein neues Backup geht nicht.
