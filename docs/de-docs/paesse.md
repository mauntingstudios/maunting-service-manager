# Modulares Pass-System, Kosmetik-Katalog und Profil-Level

Diese Dokumentation beschreibt die Phase-3-Funktionen von Maunting Service Manager (MSM): das modulare Pass-System, das dauerhafte Konto-Level samt Profil-Privatsphäre, den gemeinsamen Kosmetik-Katalog für Shop und Pässe, DIS-verschlüsselte Code-Pools, signierte Outbound-Webhooks sowie das Singra-Planungswerkzeug.

Die englische Fassung liegt unter [docs/passes.md](../passes.md). Im Panel sind die wichtigsten Verträge zusätzlich unter **Dokumentation → Pässe** (`/docs/passes`) abrufbar.

---

## Überblick, Aktivierung und Whitelabeling

### Modul-Schalter (`passes_enabled`)

Das Pass-System ist standardmäßig aktiv (`passes_enabled = true`) und lässt sich jederzeit unter **Einstellungen → Allgemein** (`GeneralTab`) oder direkt im Kopf von **Einstellungen → Pässe** (`PassSettingsTab`, benötigt `panel.settings.write`) umschalten.

Bei `passes_enabled = false` greift der Schalter durchgängig auf API, Oberfläche und Hintergrund-Hooks:

- Sämtliche Endpunkte unter `/api/passes*` antworten mit HTTP `404` (`Das Pass-Modul ist deaktiviert.`).
- Der Quest-Hook `pass_service.record_quest_event` bricht sofort wirkungslos ab (`0`).
- Im Web-Panel leiten `/passes` und `/paesse` auf die Startseite um; in **Maunting Smart System (MSS)** verschwindet der Navigationspunkt und die Route leitet um; in **Maunting Pontis** blendet die Seitenleiste das Pass-Panel aus.
- In den Profileinstellungen entfällt der Privatsphäre-Schalter `social_show_passes`, und öffentliche Profile liefern kein `pass_summary`-Objekt mehr aus.

### Dreistufiges Namensmodell

MSM trennt die Bezeichnungen sauber in drei Ebenen:

1. **Systembereich:** Die Navigation und die Seitenleiste führen den Bereich stabil als **Pässe** (`Passes`).
2. **Whitelabel-Standardname (`default_pass_name`):** Ohne eigenes Branding heißt der Haupt-Pass `Maunting Pass`. Sobald in den Branding-Einstellungen ein `brand_name` (`branding.custom_name`) gesetzt ist, erzeugt `branding_service.get_default_pass_name()` automatisch `<custom_name> Pass`.
3. **Freie Pass-Felder:** Jeder einzelne `Pass` trägt frei wählbare Werte für `title`, `season_name`, optional `chapter_name` sowie `token_name` (Standard `Pass-Token`).

### Erreichbarkeit auf allen Clients

- **Web-Panel:** Nutzeransicht unter `/passes` (Alias `/paesse`), Sammlung unter `/profile?tab=collection`, Betreiberverwaltung unter `/settings?tab=passes`.
- **Maunting Smart System (MSS):** Eigener Navigationsbereich (`paesse`, `/paesse`), nur im Online-Modus aktiv.
- **Maunting Pontis:** Eingebunden als Seitenpanel (`id: "paesse"`) über `/paesse` oder `/passes` in der Seitenleiste.

### Automatische Modul-Kopplung

Quests können optional ein `required_module` angeben (`vault`, `docs`, `ai`, `shop`, `social`, `server`, `notes`, `calendar`, `teams`). Über `pass_service.active_module_flags` prüft das Backend `vault_enabled`, `docs_enabled`, `social_enabled`, `shop_enabled`, `notes_enabled` und `calendar_enabled` (`ai`, `server` und `teams` sind stets aktiv). Ist ein gekoppeltes Modul deaktiviert, blendet `/api/passes` betroffene Quests aus und `record_quest_event` zählt keine Abschlüsse für dieses Modul.

---

## Fortschritt, Shop-Abrechnung und Konto-Level

### Free-Track, Paid-Track und Belohnungsabholung

Jeder Pass besitzt eine kostenlose Spur (`free`) und eine kostenpflichtige Spur (`paid`) bis `max_level` (Standard `50`, zulässig `1` bis `500`, `xp_per_level` Standard `100`).

- **Einzelabholung & Sammel-Claim:** Erreichte Stufen lassen sich einzeln über `POST /api/passes/{pass_id}/claims/{tier_id}` oder rückwirkend gesammelt über `POST /api/passes/{pass_id}/claim-all` einlösen. `claim_all_tiers` prüft nach jedem Durchlauf erneut, ob eine `xp_boost`-Belohnung weitere Stufen im selben Pass freigeschaltet hat.
- **Belohnungstypen (`PASS_REWARD_TYPES`):** `coupon`, `vault_quota_mb`, `ai_quota_mb`, `xp_boost`, `badge`, `title`, `cosmetic`, `code_pool`.
- **Meine Sammlung (`/profile?tab=collection`):** `GET /api/passes/collection` fasst `member_since_season`, `completed_passes_count`, addierte `total_vault_bonus_mb` und `total_ai_bonus_mb`, das `account_level` sowie alle erhaltenen Belohnungen zusammen. Speicherboni (`vault_quota_mb` und `ai_quota_mb`) wirken additiv auf die jeweilige Rollen-Quote (`RoleVaultQuota` bzw. `RoleAiProjectQuota`).

### Täglicher Check-in, Ökosystem-Quests und Betreiber-Aufgaben

- **Tages-Check-in (`POST /api/passes/{pass_id}/checkin`):** Einmal je UTC-Kalendertag möglich. Vergibt `daily_checkin_xp` (Standard `25`). Aufeinanderfolgende Tage erhöhen `checkin_streak`; an jedem siebten Tag in Folge (`checkin_streak % 7 == 0`) kommt `streak_bonus_xp` (Standard `50`) hinzu. Löst zusätzlich `daily_checkin`-Quests automatisch aus.
- **Ökosystem-Quests (`PassQuest`):** Jede Aufgabe besitzt `target_count` (`1..1000`, Schritte pro Abschluss), `max_completions_per_period` (`1..100`, wie oft pro Periode lösbar), `period` (`daily`, `weekly`, `season`), eine optionale `description` und eine sichere `config_json`. Fortschritte und Abschlüsse werden je `(quest_id, user_id, period_key)` unter Zeilen-Lock (`SELECT ... FOR UPDATE`) in `PassQuestCompletion` (`current_progress`, `completion_count`) erfasst. Automatische Hooks decken alle Module ab: `daily_checkin`, `profile_update`, `server_start`, `server_command`, `backup_action`, `mod_install`, `ai_chat`, `ai_voice`, `social_message`, `social_story`, `social_friend`, `docs_action`, `notes_action`, `calendar_action`, `team_action`, `vault_check` und `shop_order`.
- **Erfüllbare Betreiber-Aufgaben (`link_visit`, `secret_code`, `manual`):**
  - `link_visit`: Hinterlegt eine strikte `https://`-Adresse sowie einen optionalen Button-Text; Nutzer schließen sie beim Öffnen über `POST /api/passes/{pass_id}/quests/{quest_id}/complete` ab.
  - `secret_code`: Speichert ein Codewort ausschließlich per `HMAC-SHA256` mit Zufalls-Salt (`config_json`), ohne Klartext an Spieler auszuliefern; ein Rate-Limit begrenzt Fehlversuche (max. 5 je Minute).
  - `manual`: Administratoren können Team-Aufgaben direkt per Benutzername über `POST /api/passes/admin/quests/{quest_id}/grant` für einzelne Spieler abhaken (mit Audit-Eintrag `passes.quest.granted`).

### Stufenkauf, Verschenken und gemeinsame Shop-Abrechnung

`POST /api/passes/{pass_id}/checkout` unterstützt drei Bestellarten (`PASS_ORDER_KINDS`):

- `paid_pass`: Schaltet die `paid`-Spur für das eigene Konto frei.
- `levels`: Kauft `levels_count` Stufen (`1..500`, gedeckelt auf `max_level`) als XP-Gutschrift.
- `gift_pass`: Kauft den Paid-Pass für `target_user_id` oder `target_username` (Selbstbeschenkung wird abgelehnt).

Alle Käufe laufen über den nativen Shop (`ShopOrder`, `ShopOrderItem` mit `kind="pass"`, `ShopCoupon` und optionale Rechnungsdaten für `ShopInvoice` / XRechnung). Im Produktivbetrieb erfolgt die Zahlung über Stripe; bei `settings.debug = True` steht optional der lokale Demo-Checkout (`use_demo`) bereit. Bei Erstattungen (`on_order_refunded`) entzieht MSM den Paid-Status bzw. betroffene Stufen fail-closed und widerruft ungenutzte Belohnungen (bereits eingelöste Coupons bleiben unberührt, aufgedeckte Code-Pool-Einträge werden nicht zurückgegeben).

### Dauerhaftes Konto-Level und Anti-Abuse

Unabhängig von zeitlich begrenzten Pass-Seasons berechnet `achievement_service.berechne_konto_level` ein kontoweites Prestige-Level aus Errungenschaftspunkten und verifizierter Aktivitätszeit:

$$\text{Gesamt-XP} = \text{earned\_points} + \left\lfloor \frac{\text{active\_time\_seconds}}{60} \right\rfloor \cdot 2$$

Der Übergang von Stufe $L$ nach $L+1$ kostet `200 + 10 * (L - 1)` XP (`BASE_LEVEL_STEP_XP = 200`, `LEVEL_STEP_INCREMENT_XP = 10`). Für Level 100 summiert sich das auf 68.310 XP (über 500 echte aktive Plattformstunden zuzüglich Errungenschaften).

Gegen Manipulationen bei `POST /api/social/activity/ping` (Alias `/activity-time`) und selbst gemeldeten Meilensteinen gelten serverseitige Schranken:

- **Ping-Deckel:** Einzelne Pings dürfen höchstens `MAX_ACTIVITY_PING_SECONDS = 300` Sekunden melden (Kategorien: `general`, `ai_chat`, `server_admin`, `command_exec`).
- **Globales Wanduhr-Lock:** Über alle Kategorien eines Kontos hinweg wird die Zeit seit `last_active_at` geprüft (`elapsed`), sodass parallele Tabs oder Kategorien keine Zeit verdoppeln.
- **Tagesdeckel:** Maximal `MAX_DAILY_ACTIVITY_SECONDS = 50.400` Sekunden (14 Stunden) pro UTC-Tag über alle Kategorien zusammen.
- **Kontoalter & Startup-Abgleich:** Gutgeschriebene Gesamtzeit darf das physische Kontoalter nie überschreiten. Selbst gemeldete Funken-Streaks (`social_streak_10`, `100`, `1000`, `10000`) prüfen das Mindestalter des Kontos; beim Serverstart bereinigt `reconcile_account_xp_integrity` unplausible Altbestände.

---

## Profil-Privatsphäre und Bereichsschalter

Die Profilsichtbarkeit nutzt weiterhin ein dreistufiges Grundmodell (`social_privacy`: `private`, `friends`, `public`), ergänzt um vier feingranulare Bereichsschalter unter `PATCH /api/social/privacy`:

| Schalter | Standard | Gesteuerter Profilbereich |
| --- | --- | --- |
| `social_show_info` | `true` | Online-Präsenz und freiwilliger Info-Text |
| `social_show_activity` | `true` | Erfasste aktive Nutzungszeit nach Kategorien |
| `social_show_achievements` | `true` | Errungenschaften sowie Anzeige des Konto-Levels |
| `social_show_passes` | `true` | Pass-Zusammenfassung und gesammelte Abzeichen (nur bei `passes_enabled`) |

Der Kontoinhaber sieht sein eigenes Profil immer vollständig (`is_self = True`). Bei `social_privacy = "private"` bleiben alle Bereichsschalter deaktiviert und fremde Zugriffe erhalten eine abgewiesene Ansicht (`restricted` / HTTP `404`). Sicherheitsrelevante Errungenschaften (`nur_fuer_den_inhaber`, z. B. 2FA, Tresor, Biometrie, Auto-Sperre) werden fremden Betrachtern unabhängig von den Schaltern niemals angezeigt und auch nicht in deren Punktezählung eingerechnet.

Die Darstellung ist über **Web**, **MSS** und **Pontis** hinweg vereinheitlicht: `ProfilKopf.tsx` rendert Banner, Avatar mit Rahmen und das `account_level`-Abzeichen, `Benutzerprofil.tsx` nutzt bei gesetztem Hintergrund `SeitenTageszeitHintergrund`, und `MauntingCardView.tsx` übernimmt ausschließlich den aktiven Avatar-Rahmen auf die Smartcard (ohne Banner).

---

## Gemeinsamer Kosmetik-Katalog, Zonen-Vorlagen & Shop-Sortiment

Pässe und Shop teilen sich ein einziges Katalogmodell (`CosmeticItem` und `UserCosmetic`). Unter **Einstellungen → Pässe → Kosmetik** lädst du Rahmen, Banner und Hintergründe für Pässe hoch; Verkaufspreise (€) und Shop-Sichtbarkeit pflegst du getrennt unter **Einstellungen → Shop & Hoster → Sortiment → Kosmetik** (auch wenn Pässe deaktiviert sind, über `passes.manage` oder `shop.read`/`shop.write`).

### Verbindliche Grafikvorgaben, Auto-Skalierung und Sanitisierung

Jeder Admin-Upload (`POST /api/cosmetics/admin`) durchläuft `cosmetic_service.sanitize_cosmetic_upload` mit klaren Limits und automatischer Herunterskalierung bei passendem Seitenverhältnis (`±10 %`):

| Typ (`kind`) | Zielmaß (Mindestmaß) | Max. Dateigröße | Erlaubte Formate | Zusatzprüfung |
| --- | --- | --- | --- | --- |
| `avatar_frame` | `512 × 512 px` | 10 MiB (`10.485.760` Bytes) | PNG, APNG, WebP, GIF | Kein JPEG; Alpha-Kanal mit mind. 95 % Transparenz im Innenkreis (Radius 32 % der Breite, Alpha ≤ 10) |
| `profile_banner` | `1200 × 320 px` | 15 MiB (`15.728.640` Bytes) | PNG, APNG, WebP, GIF, JPEG | Größere Bilder mit 15:4-Verhältnis werden je Frame per Lanczos skaliert |
| `profile_background` | `1920 × 1080 px` | 25 MiB (`26.214.400` Bytes) | PNG, APNG, WebP, GIF, JPEG | Größere Bilder mit 16:9-Verhältnis werden je Frame per Lanczos skaliert |

Weitere technische Grenzen der Upload-Pipeline (`cosmetic_service.py` / `body_limit.py` mit 30 MiB Limit):

- Mindestgröße `MIN_MEDIA_BYTES = 32` Bytes, maximal `MAX_COSMETIC_FRAMES = 180` Animationsframes (Frame-Dauer auf `20..10.000` ms begrenzt).
- Nach `Image.verify()` kopiert MSM ausschließlich die rohen Pixeldaten in ein frisches Bild ohne EXIF-, ICC- oder Text-Metadaten und speichert alles als WebP (`WEBP_QUALITY = 85`).
- Zusätzlich zur Hauptdatei entsteht immer eine statische Standbild-Fassung (`_static.webp` aus Frame 0).

### Zonen-Vorlagen, Auslieferung und Darstellung

Unter **Einstellungen → Pässe → Kosmetik** sowie **Shop & Hoster → Sortiment → Kosmetik** stehen über `GET /api/cosmetics/templates/{kind}` farblich markierte und beschriftete Zonen-Vorlagen (`avatar_frame-template.png`, `profile_banner-template.png`, `profile_background-template.png`) bereit: **Rot** markiert verdeckte bzw. zwingend freie Bereiche (Profilbild-Mitte, Banner-Avatar/Button, Profilkarten-Spalte), **Grün** markiert die überall sichtbare Hauptmotiv-Zone und **Gelb** die Beschnitt-/Auslauf-Ränder.

Die Auslieferung erfolgt ausschließlich über `GET /api/cosmetics/{cosmetic_id}/asset` (mit `ETag` und `Cache-Control`). Im Frontend prüft `useReducedMotionUrl` die Systemeinstellung `prefers-reduced-motion: reduce` (lässt lokale `blob:`/`data:`-Vorschauen unberührt) und hängt bei API-URLs `?static=1` an, sodass animierte Dekorationen als ruhiges Standbild laden. Der Hook `useBildquelle` lädt Bilder im Web direkt und in Tauri/getrennten Frontends als authentifizierten Blob über `apiStream`. Angezeigt werden ausgerüstete Artikel durchgängig in `Avatar.tsx` (samt `MauntingCardView.tsx` ohne Banner), `ProfilKopf.tsx` und `SeitenTageszeitHintergrund` (`TageszeitHintergrund.tsx` mit `<img>` für flüssige animierte Hintergründe).

---

## Code-Pools (DIS-verschlüsselte Gutscheinvorräte)

Über Code-Pools (`PassCodePool`, `PassCodeEntry`) können Betreiber eigene Aktivierungsschlüssel, Steam-Keys oder externe Gutscheincodes als Pass-Belohnung (`reward_type="code_pool"`) vergeben, ohne dass Klartext-Codes ungeschützt in der Datenbank oder in Logs landen.

### Bulk-Import und DIS-Speicherung

- **Endpunkt:** `POST /api/passes/admin/code-pools/{pool_id}/codes` (benötigt `passes.manage`).
- **Parsing & Limits:** Eingaben werden an Zeilenumbrüchen und Kommas getrennt, getrimmt und leere Einträge ignoriert. Maximal `MAX_BULK_IMPORT_CODES = 5000` Codes je Import; jeder Code darf höchstens `MAX_CODE_LENGTH = 256` Zeichen lang sein und keine Steuerzeichen (`\x00-\x1f`, `\x7f`) enthalten.
- **Deduplizierung & Verschlüsselung:** Jeder Code wird über SHA-256 (`code_hash`) gegen bereits im Pool vorhandene Einträge und gegen Duplikate im selben Import abgeglichen (`uq_pass_code_entries_pool_hash`). Neue Einträge werden über `DisClient.encrypt` mit kontextgebundener AAD `msm:pass:code-pool:{pool_id}:entry` verschlüsselt; in Klartext-Spalten steht lediglich `code_hint` (z. B. `...ABCD`).

### Atomare Vergabe, Eigentümer-Ansicht und Widerruf

- Beim Claim einer `code_pool`-Stufe sperrt `claim_code_entry_for_reward` genau einen freien Eintrag mit `SELECT ... FOR UPDATE SKIP LOCKED` (`with_for_update(skip_locked=True)`), entschlüsselt ihn und ordnet ihn der `UserPassReward`-Zeile zu.
- Ist kein freier Code mehr vorhanden, schlägt der Claim mit HTTP `409 Conflict` (`Code-Pool ist erschöpft`) fehl.
- In **Meine Sammlung** (`/profile?tab=collection`) entschlüsselt `decrypt_reward_codes_map` Codes ausschließlich für den eingetragenen Eigentümer (`claimed_by_user_id == user_id`); die UI maskiert den Code bis zum Klick auf **Anzeigen**. Admin-Ansichten sehen niemals Klartext-Codes.
- Beim Entzug einer Belohnung oder bei einem Refund wird `UserPassReward.revoked_at` gesetzt, der zugehörige `PassCodeEntry` bleibt aber als vergeben markiert, damit ein bereits aufgedeckter Code niemals an ein zweites Konto ausgegeben wird. Pools, die noch von mindestens einer Pass-Stufe referenziert werden, lassen sich nicht löschen (`409 Conflict`).

---

## Signierte Outbound-Webhooks

Betreiber können unter **Einstellungen → Pässe → Webhooks** (oder `/api/passes/admin/webhooks`) externe Systeme in Echtzeit über Pass-Ereignisse informieren.

### Ereignisse, Zielprüfung und Zustellgarantien

- **Abonnierbare Ereignisse (`PASS_WEBHOOK_EVENTS`):** `pass.tier_claimed`, `pass.level_up`, `pass.completed`, `pass.paid_unlocked`. Über `POST /api/passes/admin/webhooks/{endpoint_id}/test` lässt sich unabhängig vom `active`-Status ein signiertes Test-Ereignis `pass.test` auslösen. Endpunkte können optional auf eine `pass_id` gefiltert werden.
- **HTTPS-Pflicht & SSRF-Schutz:** URLs sind auf 500 Zeichen begrenzt und müssen `validate_webhook_url` passieren (nur `https://`, keine eingebetteten Zugangsdaten, keine Zone-IDs, keine lokalen Hostnamen oder privaten/internen IP-Bereiche). Vor jedem Zustellversuch prüft `_assert_public_webhook_target` erneut die DNS-Auflösung auf öffentliche Ziel-IPs; HTTP-Clients laufen mit `follow_redirects=False` und kurzen Timeouts (`connect=3.0s`, `read=5.0s`, `write=5.0s`, `pool=3.0s`).
- **Retries & Payload-Schutz:** Bei Netzwerkfehlern oder `5xx`-Antworten greift ein dauerhafter Scheduler-Retry mit maximal `MAX_ATTEMPTS = 5` Versuchen und Backoff von `30`, `120`, `600` und `3600` Sekunden. HTTP `4xx`-Antworten markieren die Zustellung endgültig als `failed`. Payloads über `64 KiB` (`65.536` Bytes) fallen auf eine gekürzte Minimalnutzlast (`truncated: true`) zurück; verbotene Felder (`_FORBIDDEN_PAYLOAD_KEYS`: `revealed_code`, `code_encrypted`, `raw_code`, `secret`, `secret_encrypted`, `plaintext_code`) werden vor dem Versand rekursiv entfernt. Bei `code_pool`-Claims enthält das Event lediglich Metadaten (`code_pool_id`, `code_pool_name`, `code_entry_id`, `code_hint`).

### Header und HMAC-SHA256-Signaturprüfung

Jede Anfrage trägt folgende HTTP-Header:

- `Content-Type: application/json`
- `X-MSM-Event`: Ereignistyp (z. B. `pass.tier_claimed` oder `pass.test`)
- `X-MSM-Timestamp`: Unix-Zeitstempel in Sekunden (String)
- `X-MSM-Signature`: `sha256=<hex>` über `"{timestamp}.{raw_body}"`
- `X-MSM-Delivery-Id`: eindeutige Korrelations-UUID der Zustellung
- `User-Agent: MSM-Pass-Webhook/1.0`

Das Signing-Secret (`whsec_...`) wird DIS-verschlüsselt mit AAD `msm:pass:webhook:{endpoint_id}:secret` gespeichert und nur beim Anlegen sowie bei einer Rotation (`POST /api/passes/admin/webhooks/{endpoint_id}/rotate-secret`) genau einmal im Klartext angezeigt.

Beispiel zur Signaturprüfung in Python:

```python
import hashlib
import hmac
import time


def verify_pass_webhook(raw_body: bytes, timestamp: str, signature: str, secret: str) -> bool:
    if not timestamp.isdigit() or abs(time.time() - int(timestamp)) > 300:
        return False
    signed = f"{timestamp}.".encode("utf-8") + raw_body
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
```

---

## Singra-Pass-Werkzeug, Rechte und Moderation

### KI-gestützte Pass-Planung (`pass_tools.py`, `pass_proposals.py`)

Singra stellt Betreibern drei Werkzeuge zur vollständigen Saison- und Aufgabenplanung bereit. Voraussetzung sind immer das aktive Pass-Modul (`passes_enabled = true`) sowie **beide** globalen Berechtigungen (`passes.manage` und `ai.passes.manage`):

- **`read_pass_planning_context` (`global_read`):** Lädt bestehende Pässe (bis zu 25) samt Preisen, Laufzeiten und Sofort-Vorteilen, den Katalog aktuell verfügbarer Aufgabentypen (`available_quest_types`), aktive Shop-Coupons (falls `shop_enabled`), aktive Kosmetik-Artikel (bis zu 40), Code-Pools samt freiem Bestand (bis zu 30), den Status aller Panel-Module sowie persönliche und Team-Memories aus `ai_memory_service` (je bis zu 20 Einträge, redigiert).
- **`propose_pass_draft` (`global_write`, `immer_bestaetigen=True`):** Erzeugt eine Bestätigungskarte für einen vollständigen Pass (1:1 zur manuellen UI: optional ohne Enddatum für endlose Pässe, `status` standardmäßig `draft`, `paid_price_cents`, `level_price_cents`, `max_level`, `xp_per_level`, `daily_checkin_xp`, `streak_bonus_xp`, `token_name`, `is_featured`, `instant_perks`) mit bis zu `200` Stufen und bis zu `200` Aufgaben. Nicht existierende `cosmetic_id`-Referenzen werden strikt abgewiesen.
- **`propose_pass_update` (`global_write`, `immer_bestaetigen=True`):** Aktualisiert einen bestehenden Pass (Metadaten, Laufzeit, Preise, Vorteile) oder ergänzt bis zu `200` neue Stufen bzw. `200` Aufgaben nach Bestätigung.

### Berechtigungen und Moderations-Entzug

| Recht | Geltungsbereich | Zweck |
| --- | --- | --- |
| `passes.use` | Global (auch als Shop-Tarifrecht zulässig) | Pässe ansehen, Tages-Check-in ausführen, Aufgaben einlösen, Belohnungen abholen, Sammlung nutzen |
| `passes.manage` | Global | Pässe, Stufen und Quests manuell verwalten, Kosmetik und Vorlagen pflegen, Code-Pools und Webhooks verwalten, Paid-Pässe/Quests gewähren und Belohnungen entziehen |
| `ai.passes.manage` | Global (zusammen mit `passes.manage`) | Erlaubt Singra den Aufruf von `read_pass_planning_context`, `propose_pass_draft` und `propose_pass_update` |

Über `POST /api/passes/admin/passes/{pass_id}/grant` können Administratoren einem Konto den Paid-Status manuell gewähren (`paid_source = "admin"`). Über `POST /api/passes/admin/rewards/{reward_id}/revoke` lassen sich einzelne Belohnungen moderativ entziehen. Dafür ist ein nicht-leerer `reason` (`1..500` Zeichen) Pflicht; alle Eingriffe werden über `audit_service.record_privileged_action` (`passes.reward.revoked`) revisionssicher protokolliert.
