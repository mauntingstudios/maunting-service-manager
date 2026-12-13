# Maunting Search (die Suchseite von Maunting Pontis)

> Schreibweise: **Maunting** — immer mit „au“. Nie „Mounting“. Im Deutschen heißt
> die Oberfläche *Maunting Search* bzw. *Maunting Suche*, nie „MSM-Suche“ und
> nie mit einem Hinweis auf SearXNG. Die SearXNG-Herkunft steht ausschließlich in
> der Dokumentation und in der Datenschutzerklärung.

## Was es ist

Maunting Search ist die Suchseite von Maunting Pontis
(`pontis://suche?q=…`). Sie ist ein eigener Dienst des Browsers, kein eingebettetes
Fenster auf eine fremde Suchmaschine: Layout, Suchleiste, Kategorien, Dropdowns,
Kacheln und Fußzeile sind Bausteine der MSM-Design-DNA.

Zwei Hälften greifen ineinander:

| Hälfte | Zuständig | Datei |
|---|---|---|
| Treffer, Vorschläge, Wissens-Panel, Autocomplete, Medien-Proxy | Backend (`routers/browser_suche.py`) | `backend/routers/browser_suche.py` |
| KI-Zusammenfassung, selbständige Weiterrecherche, Folgefragen | `ai_search_summary_service.py` | `frontend/src/browser/seite/suchzusammenfassung/` |

Die Seite selbst liegt in `frontend/src/browser/seite/MsmSuche.tsx`. Der Name der
Datei ist historisch; die Oberfläche zeigt „Maunting Search“.

## Seitenstruktur

Die Seite folgt einem festen Aufbau, der auf Desktop und Handy gleich bleibt:

```
┌──────────────────────────────────────────────────────────────┐
│ Tageszeit-Atmosphäre (Morgen · Tag · Abend · Nacht, oben)    │
│ ┌──────────────────────────────────────────────────────────┐ │
│ │ Kopfzeile (sticky + scroll-state)                        │ │
│ │   Logo · Maunting Search · Suchleiste (glass) · Region   │ │
│ │   Alle · Bilder · Videos · Nachrichten       + Statistik │ │
│ └──────────────────────────────────────────────────────────┘ │
├──────────────────────────────────────────────────────────────┤
│ Links (680 px Lesebreite)         │ Rechts (320 px)          │
│  1. KI-Zusammenfassung            │  Wissenskarte            │
│     · Quellen-Chips · Folgefragen │  · Bild, Quelle          │
│     · ChatInputBar (glass)        │  · Steckbrief            │
│  2. Weitere Fragen (eingeklappt)  │  · Verwandte Themen      │
│  3. Trefferliste (flach)          │  · Aktuelle Schlagzeilen │
│  4. Bilderstreifen                │                          │
│  5. Ähnliche Suchanfragen (Cards) │                          │
│  6. Weitere Ergebnisse + Seiten   │                          │
├──────────────────────────────────────────────────────────────┤
│ Fußzeile: Region · optionales Impressum · Maunting Search    │
└──────────────────────────────────────────────────────────────┘
```

Am Handy wird das Raster einspaltig: Die Wissenskarte reiht sich einklappbar
unter der KI-Box ein, Snippets werden auf zwei Zeilen gekürzt, Tabs und
Quellen-Chips lassen sich seitlich wischen. Es gibt nie waagerechtes Scrollen.
Über `TageszeitHintergrund` und `headerHintergrundWaehlen` greift der obere
Kopfbereich die jeweilige Tageszeit-Stimmung aus Dashboard und Singra-Chat auf
und läuft über `.msm-tageszeit-verlauf` ruhig in `--mui-canvas` aus.

## Datenfluss

```text
Browser: pontis://suche?q=…
  │  POST /api/browser/suche          { q, seite, sicher, sprache, kategorie }
  │  POST /api/browser/suche/autocomplete
  │  POST /api/browser/suche/wissen
  │  GET  /api/browser/suche/bild?u=…
  ▼
Backend (eigener Server)
  ├── SearXNG-Instanz des Servers   → Treffer, Vorschläge, Infobox
  ├── Wikipedia (REST)             → Zusammenfassung, Bild, Infobox-Felder
  ├── /suche/bild (Proxy)          → nur freigegebene Bildadressen
  └── /suche/zusammenfassung (SSE) → KI-Zusammenfassung
```

Alle Begriffe gehen per **POST**, damit sie in keinem Zugriffslog stehen. Das
Backend protokolliert keinen Suchbegriff. Die Grenzen je Konto stehen in
`backend/routers/browser_suche.py` (60 Anfragen je Minute, davon getrennt
Autocomplete, Wissen, Bilder und Zusammenfassung).

### Warum der Medien-Proxy existiert

Eine Trefferseite darf keine fremden Adressen nachladen: Sonst sieht jede
gefundene Seite die IP-Adresse jedes Nutzers. Gleichzeitig sollen Vorschauen und
Wikipedia-Bilder erscheinen. Deshalb:

1. Die Suche (oder das Wissens-Panel) liefert Adressen von Bildern.
2. Das Backend merkt sie sich für 15 Minuten (`_merke_bild_url`) — sonst nichts.
3. `GET /api/browser/suche/bild?u=…` lädt eine solche Adresse **nur**, wenn sie
   freigegeben ist, öffentlich ist und wirklich ein PNG/JPEG/WebP/GIF ist
   (Magic-Bytes-Prüfung, höchstens 2 MB).
4. Lädt ein Bild nicht, verschwindet der Bildcontainer — oder zeigt eine
   DNA-Kachel. Ein kaputtes Bildsymbol gibt es nie.

Favicons nehmen einen anderen Weg: Rust holt sie bei der Seite selbst, dekodiert
sie um und gibt ein PNG zurück (`frontend/src/browser/seite/start/KachelSymbol.tsx`
→ `browser/src-tauri/src/kachelsymbol.rs`). Der Browser spricht nie mit einer
Favicon-API.

### Bilddaten

Brave liefert Vorschau (`thumbnail.src`), Breite/Höhe und Original
(`properties.url`). `bild` ist die Vorschau über den Proxy; `bildOriginal`,
`bildBreite`, `bildHoehe` und `quelle` stehen nur bei Bildtreffern. Die Vorschau
zeigt Auflösung, Format (nur bei erkennbarer Endung), Quelle und die
Originaladresse. Lizenzen liefert Brave nicht; es wird keine erfunden. Bilder
laden `loading="lazy"` und mit stabiler Fläche.

## Kategorien

| Kategorie | Parameter | Was die Seite zeigt |
|---|---|---|
| Alle | (keiner) | KI-Überblick, Fragen, flache Trefferliste, Bilderstreifen, ähnliche Anfragen, Pager |
| Bilder | `categories: images` | Masonry-Raster; Vorschau mit Auflösung, Quelle und Originaladresse |
| Videos | `categories: videos` | Karten mit Wiedergabe-Symbol und Domain |
| Nachrichten | `categories: news` | Flache Meldungsliste, lokal gefiltert |

Kategorien brauchen **keine** eigene Freigabe in der Instanz: Die Tabs schicken
`categories=…` als Suchparameter, SearXNG filtert danach selbst. Leere Tabs
bedeuten, dass keine Engine der Kategorie gerade etwas liefert. Was MAUNTING
SEARCH tun kann: Zusätzliche Engine-Gruppen (z. B. wissenschaftliche Suche)
über `engines:` in `settings.yml` definieren und in der Tabelle oben
nachtragen — dazu mehr unter „Instanz anpassen“.

Die Suche bleibt immer auf dem eigenen Server. „Mit DuckDuckGo suchen“ gibt es
nur als Rückfall, wenn der eigene Suchdienst nicht eingerichtet ist (`503`).

## Wissens-Panel

Reihenfolge der Quellen:

1. **SearXNG-Infobox.** Liefert die Instanz ein `infoboxes`-Element, enthält es
   bereits Zusammenfassung, Artikelbild und strukturierte Felder (Gründung, CEO,
   Hauptsitz …). Der Titel wird aus der Adresse des Eintrags gelesen — im Feld
   `infobox` nennt SearXNG nur die Herkunft.
2. **Wikipedia-Fallback.** Gibt es keine Infobox, fragt das Backend die
   Wikipedia-REST-API der eingestellten Sprache und liest zusätzlich den
   Wikitext der Seite, um die Felder der Infobox-Vorlage zu lesen.

Der Fallback ist bewusst konservativ: Nur Felder, deren Wert ohne verschachtelte
Vorlage lesbar ist, kommen durch. `Gründung = 14. März 2002` erscheint,
`Umsatz = {{USD|4.6e9}}` fällt weg. Ein Wert, den das Panel nicht lesen kann,
wird nicht durch eine Schätzung ersetzt. Kein Treffer bedeutet: kein Panel.

### Zuordnung und Extraktion (v8.2.0)

Der Wikipedia-Fallback nimmt nicht mehr den ersten Volltexttreffer. Er prüft zuerst den
Titel samt Weiterleitung, danach bis zu sechs Kandidaten — und nutzt zusätzlich eine
sprachneutrale Spannenauflösung (`_wiki_spannen_pruefen`) über OpenSearch und
Treffertitel, wenn Such-Modifikatoren oder Fragewörter vorliegen (z. B. `GTA 6 Release`
oder `Wann kommt GTA 6?` → `Grand Theft Auto VI`). Ein Zahlen-Guard (`_wiki_zahl`)
prüft, ob Zahlenangaben der Anfrage zum Titel passen. Eine Begriffsklärung und alles
unter 0,75 werden verworfen; dann bleibt die Karte leer (und zeigt auch keinen leeren
Initialen-Platzhalter). Aus dem Wikitext übernimmt der Fallback zusätzlich bis zu vier
interne „Verwandte Themen“ (`verwandte`) für klickbare Anschluss-Suchen in der
Wissenskarte. Das Ergebnis liegt 10 Minuten im Prozesscache, eine negative Antwort
2 Minuten. Eine Infobox, deren Titel nur ein Teil der Anfrage ist (`GTA` bei `GTA 6`),
wird ebenfalls verworfen.

Beim Einlesen von Trefferseiten (`scrape_url`) greift bei HTTP 403 auf den
Browser-User-Agent genau ein zweiter Versuch mit dem Client-User-Agent
(`_SCRAPE_CLIENT_HEADERS`), ebenfalls geschützt gegen SSRF-Redirects. Vor der HTML-Bereinigung
extrahiert `_extract_json_ld_and_meta` strukturierte Daten aus JSON-LD (`brand`,
`Offer`, `AggregateOffer`, bis zu 8 Offers inkl. Verfügbarkeit und Verkäufer,
`ItemList` bis zu 15 Einträge, `FAQPage` bis zu 8 Frage-Antwort-Paare) und fällt
auf OpenGraph-/Produkt-Meta-Tags (`og:title`, `og:description`,
`product:price:amount` / `og:price:amount`) zurück, wenn kein JSON-LD vorliegt oder
vorhandenes JSON-LD keine Preisdaten enthält.

## Kontextfragen statt Satz-Schablonen

Früher baute die Seite aus dem Suchbegriff Sätze wie *„Was sind die wichtigsten
Details zu X?“* oder leitete Fragen über Treffer-Titel-Heuristiken ab. Heute:

- In der Hauptansicht der Suchzusammenfassung liefert der autonome Recherche-Planer
  (`PLANER_SYSTEM` in `ai_search_summary_service.py`) passende Folgefragen und
  verwandte Suchbegriffe über das SSE-Event `vorschlaege` direkt aus dem Kontext.
- Ergänzend stehen Suchvorschläge der eigenen Instanz zur Verfügung; es gibt keine
  starre Wort- oder Sperrliste. Bleibt beides leer, erscheint die Box nicht.

## KI-Zusammenfassung

Die Zusammenfassung ist neutral und flüchtig: 0 Bytes in der Datenbank, nur im
Speicher des Tabs. Quellenverweise `[1]`, `[2]` heben die passende Quellen-Chip
bzw. -Karte hervor und springen zum Treffer; die „Quellen:“-Zeile lässt sich bei
Bedarf auf drei Vorschaukarten aufklappen. Für den Startkontext liest das
Backend vor dem ersten Token die besten Trefferseiten parallel ein, begrenzt
durch ein Zeitbudget von 3,5 Sekunden je Pre-Scrape-Durchlauf, damit langsame
Zielseiten den Stream-Start nicht blockieren. Der Recherche-Modus (Schnell/Tiefgehend)
steht als DNA-Dropdown in der `ChatInputBar` (`variant="glass"`) für Folgefragen.

Es gibt keinen 15-Treffer-Kontextdeckel mehr: Alle gefundenen Quellen `[1..N]`
bleiben mit ihren Nummern erhalten (`KONTEXT_SNIPPET = 1200`, `KONTEXT_VOLLTEXT = 3000`,
`KONTEXT_VOLLTEXT_DEEP = 25_000`). Bis `DIREKT_KONTEXT_ZEICHEN = 60_000` strömt der
Kontext direkt an das Modell; größere Textmengen verdichtet vorab eine parallele
Map-Phase (`MAP_BATCH_ZEICHEN = 22_000`, `MAP_PARALLEL_LIMIT = 4`) unter
Beibehaltung aller `[n]`-Verweise. Für Folgefragen und offene Informationslücken
steuert `PLANER_SYSTEM` selbstständig Nachsuchen und Volltext-/Deep-Dive-Abrufe
(Details in `docs/ai-system-architecture.md`). Interne Modellnamen oder technische
Sitzungshinweise erscheinen nicht in der Oberfläche.

## Seitennavigation

Die Paginierung ist nicht mehr auf 10 Seiten begrenzt (`max_page: 0` in
`searxng-sidecar/settings.yml`). `SeitenPager` zeigt ein dynamisch mitwachsendes
Fenster von fünf Seiten um die aktuelle Seite (inklusive Seiten > 10) und blendet
ab Seite 4 einen Schnellrücksprung auf Seite 1 ein; bei Brave bleibt lediglich der
API-`offset` technisch auf bis zu 9 begrenzt. „Weitere Ergebnisse“ hängt die nächste
Seite an und entfernt Doppelte; ein Seitenwechsel ersetzt die Liste. Veraltete
Paginierungs-Antworten werden beim Suchbegriff-, Kategorie- oder Regionswechsel
verworfen (`AbortController` plus Generationszähler). Bilder, Videos und Nachrichten
zeigen keine Seitennavigation.

## Cache und Tempo

- Der Browser cached Treffer 60 s (Bilder/Videos 300 s, Nachrichten 30 s) im
  Prozess, geschlüsselt nach Anfrage, Seite, Kategorie, Sprache, Safe-Search
  und Zeitraum. Ohne Nutzerkennung; gespeichert werden nur öffentliche Treffer.
- Gleichzeitige gleiche Anfragen teilen einen Lauf (Einzel-Flug). Fehler werden
  nicht gespeichert.
- SearXNG und Brave laufen parallel; jede Anfrage hat ihre HTTP-Frist, die
  gemeinsame Wartezeit bleibt 10 s. Eine langsame Quelle hält die andere nicht
  auf. Brave nutzt die Regionszuordnung inklusive `de-AT` (`at`) und `de-CH` (`ch`)
  sowie `extra_snippets`, `discussions`, `faq` und `infobox`.
- `_mische_treffer` kombiniert die Listen mit Brave als Primärquelle und zieht
  Konsens-Treffer (von mehreren Quellen unabhängig genannt) nach vorn; danach
  folgt die Primärquelle vor den übrigen Treffern.
- Der Schutzstand (SafeSearch) wird 30 s gemerkt, damit nicht jede Suche auf
  die IPC wartet.

## Fußzeile und SafeSearch

Schmale einzeilige Produkt-Fußzeile am Seitenende (`SuchFooter.tsx`): aktive Region
und ein direkter SafeSearch-Schalter links, dazu „Impressum“ nur dann, wenn
`/api/system/legal` `imprint_enabled` und eine `imprint_url` liefert, sowie dezent
die Wortmarke „Maunting Search“ rechts. Ist Jugendschutz aktiv oder erkennt
Maunting Pontis eine erzwungene SafeSearch-Auflösung im Netzwerk-DNS
(`browser/src-tauri/src/schild/dns_safesearch.rs`), wird der Schalter gesperrt,
als aktiv angezeigt und über den Header `X-MSM-SafeSearch: 1` serverseitig auf
`safesearch=2` für Maunting Search, den KI-Überblick und Singras `web_search`
durchgesetzt. Browser-Einstellungslinks, Slogans und Lizenzhinweise erscheinen
hier bewusst nicht; die vollständige SearXNG-/AGPLv3-Zuschreibung steht zentral
in der Datenschutzerklärung (`privacyPolicy.sections.browser.items.mauntingSearch`).

## Instanz anpassen

SearXNG ist stark konfigurierbar, und alles davon wirkt sich direkt auf die
Treffer von Maunting Search aus. Zwei Ebenen, die sauber getrennt sind:

| Ebene | Was hier eingestellt wird | Wo |
|---|---|---|
| **Daten** (SearXNG) | Welche Engines, in welcher Kategorie, mit welchem Gewicht, Timeout, Sprache, SafeSearch | `searxng-sidecar/settings.yml` |
| **Darstellung** (Maunting Search) | Layout, KI-Box, Wissens-Panel, Medien-Proxy, DNA | eigenes Frontend/Backend |

Die SearXNG-eigene Oberfläche spielt bei uns **keine** Rolle (`ui:`-Optionen,
Themes, Plugins für die HTML-UI): Der Nutzer sieht nie SearXNG, sondern Maunting
Search. Nützlich ist deshalb vor allem der Datenteil.

### Engines zusammenstellen

```yaml
use_default_settings: true
engines:
  # Nur diese Engines behalten (alles andere fällt weg)
  keep_only: [duckduckgo, wikipedia, wikidata, brave]
  # Oder gezielt einzelne entfernen
  # remove: [google, qwant]
```

Reihenfolge und Dichte der Treffer steuert `weight` — ein größerer Wert hebt
die Ergebnisse dieser Engine in der Liste an:

```yaml
engines:
  - name: duckduckgo
    weight: 2.0
  - name: wikipedia
    weight: 1.0
```

### Kategorien je Engine

Welche Engine im Bilder-, Video- oder News-Tab sucht, steht pro Engine:

```yaml
engines:
  - name: duckduckgo
    categories: [general, images, videos, news]
  - name: wikidata
    categories: [general]
```

Leere Tabs bedeuten: keine Engine dieser Kategorie liefert gerade etwas.

### Sprache, SafeSearch, Zeitverhalten

```yaml
search:
  default_lang: "de"          # ohne Region-Auswahl
  # languages: [de, en]      # nur diese Sprachen anbieten
  safe_search: 0              # 0/1/2; 2 = streng, nutzt der Jugendschutz
  method: "GET"               # bessere Upstream-Kompatibilität als POST; bleibt auf 127.0.0.1
  max_page: 0                 # 0 = unbegrenzte Paginierung in SearXNG
  ban_time_on_fail: 5         # Sekunden vor erneuter Pruefung einer ausgefallenen Engine
outgoing:
  request_timeout: 3.5        # globaler Timeout je Engine-Anfrage
  retries: 1                  # erneuter Versuch bei Fehlern
```

Maunting Search schickt die Sprache aus seinem Regions-Dropdown (derzeit
`de`, `en`, `at`, `ch`, `fr`, `es`, `it`, `nl`); `default_lang` greift nur, wenn
der Browser keine eigene Region mitgibt.

### Eigene Engines und Datenschutz-Plugins

Was unser Backend nicht abbildet, lässt sich über SearXNG nachbauen:

```yaml
engines:
  - name: meine-interne-suche
    engine: xpath
    search_url: https://wiki.example.de/index.php?search={query}
    url_xpath: //div[@class="result"]/a/@href
    title_xpath: //div[@class="result"]/a
    categories: [general]
    shortcut: my
```

Plugins arbeiten auf den Ergebnissen, bevor das Backend sie sieht:

```yaml
plugins:
  - tracker_url_remover     # utm_*, fbclid … aus Links entfernen
  - hash_finder             # MD5/SHA ansehen, ohne den Tab zu wechseln
  - unit_converter          # 10 kg in lb
  - tor_check
```

`tracker_url_remover` ist für unsere Suchseite der wertvollste: die Links in den
Treffern werden sauber, bevor sie beim Nutzer ankommen.

### Was SearXNG **nicht** kann

Das sollte man vor dem Umbau wissen, damit keine falsche Erwartung entsteht:

- **Ranking wie Google.** SearXNG aggregiert und gewichtet grob (`weight`), aber
  es kennt die Signale einer kommerziellen Suche nicht. Die Trefferqualität
  hängt an den Quellen-Engines.
- **Wartung.** Engines brechen regelmäßig, wenn eine Seite ihr HTML oder ihre
  API ändert. `display_error_messages: true` zeigt das im Instanz-Log; ein
  Update von SearXNG bringt meist Reparaturen mit.
- **KI und Zusammenfassung.** SearXNG tut das nicht — die KI-Box, die
  Folgefragen und die selbständige Weiterrecherche sind unsere Schicht
  (`ai_search_summary_service.py`).
- **Bilder für jedes Ergebnis.** Vorschaubilder kommen aus den Engines
  (`img_src`, `thumbnail`). Wo keine sind, zeigt Maunting Search die Karte ohne
  Bild — das ist normal, kein Fehler.
- **Eigene Anmeldung, Personalisierung, Vorschläge für einzelne Nutzer.** Nicht
  vorgesehen und aus Datenschutzgründen nicht gewollt.
- **Das UI.** Jede Suchmaschinen-Optik, die nicht der eigenen gleicht, müsste in
  Maunting Search gebaut werden — nicht in SearXNG.

### Was bei uns schon eingestellt ist

`searxng-sidecar/settings.yml` im Repository: JSON und HTML als Formate,
`autocomplete: duckduckgo`, `method: GET` (gegen Upstream-CAPTCHAs; Verbindung bleibt lokal),
`max_page: 0` (unbegrenzte Paginierung), `limiter: false` (wir begrenzen im
Backend je Konto), `image_proxy: false` (Bilder laufen über `/suche/bild`),
`debug: false`, Instanzname `MSM Search Sidecar`. Der Port liegt auf `127.0.0.1`
des Servers (`docker-compose.yml`: `127.0.0.1:8888`), das Netz ist also nicht im
Internet erreichbar. `secret_key` kommt aus `searxng-sidecar/.env`.

## Lizenzen

SearXNG ist freie Software unter der **GNU Affero General Public License
(AGPLv3)**. Maunting Search ist eine eigene Oberfläche dafür; die Metasuche-Architektur
basiert technisch auf SearXNG. Der Quellcode der Instanz wird vom Betreiber
vorgehalten und kann Nutzern auf Anfrage angeboten werden — genau dieses
Versprechen verlangt die AGPLv3. Dieser Hinweis steht in der
Datenschutzerklärung (`Privacy.tsx`), während die Suchoberfläche selbst ruhig
und frei von technischen Lizenzbannern bleibt.

Drei Dinge bleiben bei jeder Anpassung der InstanzPflicht:

- Die Wikipedia-Abfragen gehen vom **Server** aus und mit einem eigenen
  User-Agent (`MauntingSearch/1.0`), damit Wikipedia sie nicht abweist.
- Ein eigener SearXNG-Endpunkt wird im Backend gesetzt
  (`ai_web_search_service.store_searxng_url`), nicht im Browser.
- Wird die Instanz umbenannt oder ihr Erscheinungsbild geändert, ändert sich am
  Namen **Maunting Search** im UI nichts.

---

## Quellindex

| Bereich | Datei |
|---|---|
| Suchseite | `frontend/src/browser/seite/MsmSuche.tsx` |
| Bausteine der Suchseite | `frontend/src/browser/seite/suche/` |
| Wikipedia-Zuordnung & Extraktion | `_wiki_*`, `_extract_json_ld_and_meta` in `backend/services/ai_web_search_service.py` |
| Treffer-Cache & Konsens-Ranking | `_cache_abrufen`, `_mische_treffer`, `searxng_ergebnis(cache_scope=…)` |
| Recherche-Planer & Map-Verdichtung | `PLANER_SYSTEM`, `MAP_VERDICHTUNG_SYSTEM` in `ai_search_summary_service.py` |
| DNS-SafeSearch (Pontis) | `browser/src-tauri/src/schild/dns_safesearch.rs`, `frontend/src/browser/services/sichereSuche.ts` |
| KI-Kachel | `frontend/src/browser/seite/suchzusammenfassung/SuchzusammenfassungKachel.tsx` |
| Gemeinsame Suchleiste | `frontend/src/browser/kopf/SuchEingabeLeiste.tsx` (auch auf der Startseite) |
| Medien-Proxy-Anzeige | `frontend/src/browser/seite/SuchBild.tsx` |
| Favicons | `frontend/src/browser/seite/start/KachelSymbol.tsx`, `browser/src-tauri/src/kachelsymbol.rs` |
| Routen | `backend/routers/browser_suche.py` |
| Suche, Autocomplete, Wissen, Bilder | `backend/services/ai_web_search_service.py` |
| KI-Zusammenfassung | `backend/services/ai_search_summary_service.py` |
| Sidecar | `searxng-sidecar/` |
| Datenschutz | `frontend/src/pages/Privacy.tsx`, `privacyPolicy.sections.browser.items.mauntingSearch` |
