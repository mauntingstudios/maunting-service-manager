# Maunting Docs im Passsystem: Konzept

Stand: 15.12.2026. Frage von Maik: Wie kommt Maunting Docs an den Pass, ohne
die Anzahl der Dokumente zu begrenzen? Zugang über die Pass-Stufe, abgerechnet
wird der Speicherplatz. Diese Notiz hält den IST-Stand im Code fest und schlägt
einen kleinen ersten Schritt vor. Gebaut ist noch nichts.

## 1. Wie Dokumente heute gespeichert werden

Alles liegt in PostgreSQL, nicht auf der Platte. Die Inhalte sind mit DIS
(AES-256-GCM) verschlüsselt und stehen als Text in der Datenbank
(`backend/models/doc.py`). Der docs-sidecar hält Yjs-Dokumente nur im
Arbeitsspeicher (`docs-sidecar/collab.mjs`, `loaded`, `contexts`,
`undoManagers`) und lädt bzw. speichert über das Backend
(`docs-sidecar/persist.mjs`). Auf der Platte hat er nur eine Sperrdatei
(`docs-sidecar/instance_lock.mjs`).

| Tabelle / Feld | Inhalt | Größe und Grenze |
| --- | --- | --- |
| `documents.team_id` | Team des Dokuments, ohne Team das persönliche Team | `models/doc.py:114` |
| `documents.state_encrypted`, `state_bytes` | Yjs-Zustand, gzip + Base64, dann DIS | roh höchstens 4 MiB (`docs_crypto.py:17`, `docs_collab_service.py:319`) |
| `documents.content_text_encrypted`, `content_chars`, `content_truncated` | Klartext für Suche und KI | höchstens 1 Mio. Zeichen (`docs_collab_service.py:350`) |
| `documents.title_encrypted`, `icon`, `schema_version` | Metadaten | Titel bis 200 Zeichen |
| `documents.asset_bytes`, `revision_bytes` | mitgeführte Zähler in Rohbytes | siehe unten |
| `doc_revisions` | `state_encrypted`, `state_bytes`, Vorschau (2000 Zeichen), Grund | höchstens 100 je Dokument und 64 MiB Rohzustand (`docs_service.py:67-68`); Autosave spätestens alle 10 Minuten (`docs_collab_service.py:50`) |
| `doc_assets` | `ciphertext_blob` (Base64 + DIS), `size_bytes` | 4 MiB je Datei, 100 je Dokument, 50 MiB je Dokument, 2 GiB je Team; nur Bilder und PDF (`docs_service.py:63-66`, `1499`) |
| `doc_comments` | `body_encrypted`, `anchor_encrypted`, Status | unbegrenzt, Soft-Delete |
| `doc_pending_edits` | KI-Vorschläge, `payload_encrypted` | bis Ablauf bzw. Entscheidung |
| `doc_folders` | `name_encrypted` | höchstens 20 Ebenen |

Heute gibt es nur feste Schutzgrenzen, kein Pass-Kontingent:
`MAX_DOCUMENTS_PER_TEAM = 2000` (`docs_service.py:60`, geprüft beim Anlegen
`383`, Kopieren `745`, Verschieben `603`), dazu die Asset- und
Revisionsgrenzen oben. Beim Schreiben von Zustand, Anhang oder Revision wird
kein Speicherkontingent geprüft.

Messbar ist der Verbrauch bereits über vorhandene Zähler:

- `Document.state_bytes` = roher Yjs-Zustand, gesetzt in
  `docs_collab_service.store` (`357`) und `ai_store`.
- `Document.asset_bytes` = rohe Anhangsbytes, gepflegt in
  `upload_asset` (`1559`) und `delete_asset` (`1621`).
- `Document.revision_bytes` = Summe der Revisions-Rohbytes, neu berechnet in
  `prune_revisions` (`1641-1668`).

Lücken dieser Zähler: `content_text_encrypted` wird nicht mitgezählt, ebenso
wenig Titel, Kommentare und KI-Vorschläge. Weil Chiffrat (Base64, gzip) anders
groß ist als der Rohwert, sind die Zähler keine exakte Datenbankgröße. Anhänge
liegen als Base64-Text in der Datenbank und brauchen dort etwa das 1,8-Fache
ihrer Rohgröße. Papierkorb-Dokumente bleiben 30 Tage (`PURGE_TAGE = 30`) und
werden dann vom Scheduler gelöscht (`scheduler_service.py:629`).

## 2. Teams, Eigentümer und bestehende Kontingente

- Das persönliche Team legt `team_service.personal_team` (`66`) bei Bedarf an;
  es gehört dem Benutzer und lässt sich nicht löschen (`delete_team`, `791`).
  In der Team-Übersicht ist es ausgefiltert (`TeamsOverview.tsx:97`), im
  Dokumente-Baum heißt es „Persönlich“ und steht für `team_id = null`
  (`DocTree.tsx:115-126`).
- Echte Teams legt `create_team` (`680`) nur mit Recht `teams.create` und
  freiem Platz an (`assert_can_lead_team`, `532`). Der Platz kommt bereits aus
  dem Pass: `team_ownership_limit` (`465`) fragt
  `pass_entitlement_service.resolve_team_limits_for_user` (`624`). Die
  Standardstufen haben Free 0, Plus 5, Pro 10, Max unbegrenzt
  (`pass_entitlement_service.py:118/167/216/265`). Ein früheres „kein
  Mengenlimit“ gilt also nicht mehr.
- Zugriff auf ein Dokument läuft über Team-Mitgliedschaft oder Freigabelink
  (`docs_access.resolve_access`, `66`), zusätzlich verlangt der Router das
  globale Recht `docs.use` (`routers/docs.py:52-67`).
- Rollen aus der Pass-Stufe wirken schon heute als Rechtequelle, ohne Kopie in
  `user_roles` (`pass_entitlement_service.effective_pass_role_ids_for_users`,
  `368`; gelesen in `permission_service.py:498`). Ein Docs-Feld in `PassPlan`
  oder ein Docs-Add-on gibt es nicht.
- **Kein Team-Abo und kein Business-Abo:** `ShopOrder`, `ShopSubscription` und
  `ShopEntitlement` kennen kein `team_id` (`models/shop.py`), der Pass hängt an
  `user_pass_subscriptions.user_id`. Ein Team hat nur `owner_user_id`. Rechnung
  und Pass laufen immer über eine Person. Wird ein Team gelöscht, kaskadiert die
  Datenbank alle Dokumente des Teams (`team_service.py:791-818`,
  `documents.team_id ON DELETE CASCADE`).
- **Bestehendes Muster für Speicher:** `storage_quota_service.resolve_account`
  (`137`) rechnet Tresor- und Projekt-Speicher aus: Owner unbegrenzt, sonst
  Pass-Stufe plus Add-ons, ohne Pass die Rollen. Der Tresor zählt die Belegung
  eines Owners über privaten Tresor **und alle seine Teams**
  (`vault_blob_service.owner_belegt_gesamt`, `280`) und blockiert beim Schreiben,
  nicht beim Lesen (`anlegen`, `320`, `SpeicherVoll`). Backup-Speicher wird
  kontoweit über die Server des Kontos gemessen
  (`used_backup_storage_mb`, `296`). Die Pass-Übersicht zeigt KI-Monatstokens,
  Tresor, KI-Projekte (Anzahl und Speicher), aktive Lifetime-Server und eigene
  Kosmetik-Uploads (`pass_service._compute_usage_summary`); Backups und Teams
  fehlen dort noch.

## 3. Vorschlag

### Zugang (kleinster Schritt, ohne Migration)

Die Stufe Plus und höher bekommt über `PassPlanRole` eine Rolle mit
`docs.use` (und für Singra in Dokumenten `ai.docs.use`). Das ist reine
Konfiguration im Admin: keine Migration, keine neue Spalte. Endet der Pass,
verschwinden die Rechte automatisch. Free bekommt diese Rolle nicht.

Wichtig: `docs.use` kann auch aus einer eigenen oder vom Admin vergebenen Rolle
kommen. Wer so eine Rolle hat, nutzt Docs unabhängig vom Pass. Wenn Docs strikt
nur mit Pass gehen soll, braucht es zusätzlich eine Prüfung auf die
Pass-Stufe oder eine reine Pass-Rolle ohne manuelle Vergabe.

### Kontingent (ein neues Feld, nach dem Tresor-Muster)

`PassPlan` bekommt `docs_storage_mb` mit derselben Bedeutung wie
`vault_quota_mb`: `0` sperrt das Schreiben, `null` heißt unbegrenzt, Owner sind
unbegrenzt. Standardwerte als Vorschlag: Plus 1 GB, Pro 5 GB, Max 25 GB (Maik
entscheidet die Zahlen). Ein Docs-Add-on (`ShopAddon.extra_docs_mb`) kann
später nach demselben Muster dazukommen.

Vorschlag für die Rechnung: **kontoweit über den Team-Eigentümer**, also die
Summe aller Teams mit `owner_user_id = user` plus persönliches Team. Das ist
dasselbe Muster wie `owner_belegt_gesamt` im Tresor, verhindert das verteilte
Ausweichen auf viele Teams und passt dazu, dass es keine Team-Abrechnung gibt.
Die festen Grenzen je Team (2000 Dokumente, 2 GiB Anhänge, 64 MiB Revisionen)
bleiben als Schutz gegen Ausreißer. Alternative: ein eigenes Budget je Team;
das braucht mehr Sperren, mehr Oberfläche und eine Verteilungsregel.

Messgröße: eine neue Funktion neben `storage_quota_service`, die je Dokument
`state_bytes + asset_bytes + revision_bytes` summiert und den fehlenden
Textanteil (z. B. `content_chars` oder ein neuer Zähler beim Speichern)
ergänzt. Die Rohbytes sind eine stabile Abrechnungsgröße; die tatsächliche
Datenbankgröße weicht durch Chiffrat und gzip ab. Papierkorb und Alt-Revisionen
zählen mit, bis sie gelöscht sind.

Durchsetzung an den Schreibstellen:

- `docs_collab_service.store` und `ai_store` vor dem Speichern (neuer Zustand
  plus eventuelle Revision),
- `docs_service.upload_asset` vor dem Anlegen,
- `duplicate_document`, `create_checkpoint`, `restore` und `ai_store`, weil
  sie Revisionen oder Kopien erzeugen.

Die Prüfung braucht eine Sperre über alle Teams des Owners (wie
`sperre_owner_quota` in `vault_blob_service.py:253`), sonst laufen zwei
Uploads in zwei Teams am Limit vorbei. Die vorhandene Team-Sperre `_team_sperren`
reicht dafür nicht.

Verhalten bei vollem Speicher oder Downgrade: lesen und exportieren bleibt,
neue Schreibvorgänge und Uploads werden mit klarem Fehlercode abgelehnt. Nichts
wird gelöscht. Das entspricht dem Tresor. Die Grenze und der Verbrauch gehören
in `/api/passes/overview` (`usage`) und in die Dokumente-Oberfläche.

### Teams und spätere Stufe

Der erste Schritt braucht kein Team-Abo: Die Stufe des Eigentümers bezahlt die
Dokumente aller seiner Teams, `max_teams_owned` begrenzt die Zahl der Teams
schon. Eine Business-/Team-Stufe mit zentraler Abrechnung wäre ein eigener
Schritt: `team_id` an Bestellung/Abo/Freischaltung, Eigentümerwechsel und
Mitgliedergrenzen, Rechnungsempfänger Team, Kündigung durch Team-Admins. Das
ist deutlich mehr Arbeit und sollte erst kommen, wenn Teams wirklich getrennt
zahlen sollen.

### Reihenfolge

1. Rollen mit `docs.use`/`ai.docs.use` an Plus/Pro/Max binden (heute möglich).
2. `docs_storage_mb` in `PassPlan`, Schema, Frontend-Vertrag, Builder, Doku
   (Pflicht laut Lektion 251) und in die Standardstufen.
3. Speicherrechner und Prüfung an den Schreibstellen, Anzeige in Pass- und
   Docs-UI, Tests für Grenze, Parallelität, Downgrade und Papierkorb.
4. Später: Add-on für Docs-Speicher, optional eine gemeinsame Kontogröße über
   Tresor, Backups und Docs, noch später Team-Abrechnung.

## 4. Offene Entscheidungen für Maik

- Bekommt Free gar keinen Docs-Zugang oder nur Lesen? Welche Speicherwerte
  gelten für Plus, Pro und Max?
- Kontoweite Summe über alle Teams des Eigentümers (Vorschlag) oder Budget je
  Team?
- Zählen Rohbytes (Vorschlag, einfach und stabil) oder geschätzte echte
  Datenbankbytes? Zählen Papierkorb, Revisionen und Suchtext mit?
- Was passiert mit Bestandsdokumenten über dem neuen Limit: weiter lesbar und
  exportierbar, aber schreibgeschützt (Vorschlag)?
- Soll Docs wirklich nur mit Pass gehen, auch wenn jemand eine eigene Rolle mit
  `docs.use` hat?
- Team-Abrechnung jetzt oder erst später als eigene Stufe?

## 5. Risiken und was nicht geprüft wurde

- **Rechte am Pass vorbei:** `docs.use` ist ein normales Recht. Eigene Rollen
  oder Admin-Zuweisungen können es unabhängig vom Pass vergeben.
- **Datenbankgröße:** Anhänge und Revisionen liegen als Text in PostgreSQL.
  2 GiB Anhänge je Team sind roh erlaubt und bedeuten in der Datenbank deutlich
  mehr; auch Backups der Datenbank wachsen mit. Eine Speichergrenze ist deshalb
  auch ein Schutz für die Datenbank.
- **Löschen und Umziehen:** Team-Löschen entfernt alle Dokumente (Kaskade).
  Ein Eigentümerwechsel verschiebt den Zahler des Kontingents.
- **Zählerlücken:** `content_text_encrypted`, Titel, Kommentare und
  KI-Vorschläge werden nicht gezählt; `revision_bytes` wird nur beim Kürzen neu
  berechnet. Vor der Abrechnung muss die Messgröße feststehen und getestet
  sein.
- **Nebenläufigkeit:** Ohne Owner-Sperre können parallele Uploads in
  verschiedenen Teams das Kontingent überschreiten.
- Nicht geprüft: echte Datenbankgrößen oder Bestandsnutzung (keine Abfrage auf
  einer laufenden Instanz), alle Frontend-Docs-Komponenten im Detail, Tests
  oder Laufzeitverhalten. Diese Notiz beruht nur auf Code lesen.
