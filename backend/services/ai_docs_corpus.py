"""Die Dokumentation des Panels, lesbar fuer das Modell.

**Warum es dieses Modul gibt.** Im Systemprompt steht ueber MSM selbst kein
Satz ausser der Rollenzeile. Auf jede Frage nach Blueprints, Social-Login,
Self-Hosting, der Hoster-API oder dem Datenschutz antwortete das Modell bisher
aus seinem Training — also mit Wissen ueber *andere* Panels. Das klingt richtig
und ist es fast nie.

**Warum die Sprachdatei allein nicht reicht.** Der naheliegende Weg waere,
`frontend/src/locales/de.json` zu lesen: dort liegen 53.000 Zeichen Prosa der
Doku-Seiten. Der harte Vertrag steht aber nicht darin, sondern als Konstante in
den TSX-Dateien. `docsHosterApi.statusCode.port_conflict` erklaert, *was*
`port_conflict` bedeutet — die Zeichenkette `port_conflict` selbst ist nur der
JSON-Schluessel und kommt in keinem Text vor. Dasselbe gilt fuer Endpunktpfade,
Headernamen, `desired_state`-Werte und die Admin-Permissions. Ein reiner
i18n-Leser kann zusammenfassen und muss bei jeder konkreten Frage raten.

**Woher der Text also kommt: je Seite von dort, wo er heute schon gepflegt
wird.** Fuer Blueprints, Hoster-API und Self-Hosting ist das `docs/*.md` — es
wird mitausgeliefert (`install.sh` rsyncht `docs/` nach `$MSM_DIR/docs/`), ist
laenger als die Seite und `docs/hoster-api.md` wird von
`test_hoster_api_docs_contract.py` gegen die echten Router gehalten. Fuer
Social-Login und Datenschutz gibt es keine Markdown-Fassung; dort ist die
Sprachdatei die einzige Quelle. Zwei Quellen, beide vorhanden — keine dritte,
die jemand nachpflegen muesste.

Immer `de.json`, nie eine der neun uebrigen Sprachdateien: die tragen nur einen
veralteten Teil von `docs` und keinen der anderen Namensraeume.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# Dieselbe Hoehe, die im Repo und unter /opt/msm stimmt: services/ -> backend/
# -> Wurzel. Vorbild ist `routers/nodes.py`, das die Helper-Skripte genauso
# findet.
WURZEL = Path(__file__).resolve().parents[2]
DOCS_DE_DIR = WURZEL / "docs" / "de-docs"
DOCS_EN_DIR = WURZEL / "docs"
LOCALE_DE = WURZEL / "frontend" / "src" / "locales" / "de.json"

_AUSGESCHLOSSENE_DATEIEN = frozenset({"readme.md"})
_EN_ALIAS_ZU_DE: dict[str, str] = {
    "blueprints": "blueprints",
    "hoster-api": "hoster-api",
    "self-hosting": "self-hosting",
    "monitoring": "monitoring",
    "passes": "passes",
    "features": "funktionen",
    "vault-architecture": "tresor-architektur",
    "smartcard-architecture": "smartcard-architektur",
    "singra-ai-agent-harness": "singra-ki-agentenharnisch",
    "singra-ai-complete-documentation": "singra-ki-komplette-dokumentation",
}

# Ein Abschnitt am Stueck. Grosszuegig genug fuer jeden vorkommenden Abschnitt
# (der laengste liegt bei rund 4.000 Zeichen), aber weit unter dem Budget einer
# Werkzeugrunde (48.000) — eine ganze Seite auf einmal wuerde alle anderen
# Ergebnisse aus dem Folgekontext draengen.
MAX_ABSCHNITT_ZEICHEN = 12_000
MAX_TREFFER = 12
SCHNIPSEL_ZEICHEN = 320

# Die Marke stammt aus `ai_context_service`. Ohne sie haelt das Modell den
# Ausschnitt fuer das vollstaendige Ergebnis.
GEKUERZT = " [...gekuerzt]"


@dataclass(frozen=True)
class Abschnitt:
    schluessel: str
    titel: str
    text: str


@dataclass(frozen=True)
class Seite:
    schluessel: str
    titel: str
    route: str | None
    quelle: str  # "markdown" | "i18n"
    datei: Path | None = None
    namensraum: str | None = None
    # Nur fuer i18n-Seiten: die Reihenfolge, in der die Seite ihre Abschnitte
    # **rendert**. Sie ist nicht die Reihenfolge der Sprachdatei — bei
    # `privacyPolicy` stehen `hoster` und `credentials` im JSON am Ende und auf
    # der Seite in der Mitte. Wer die JSON-Reihenfolge ausgibt, behauptet eine
    # Gliederung, die niemand zu sehen bekommt.
    reihenfolge: tuple[str, ...] = ()


# Nur Routen, die im Frontend (`frontend/src/App.tsx`) wirklich existieren.
PANEL_ROUTEN: dict[str, str] = {
    "blueprints": "/docs/blueprints",
    "hoster-api": "/docs/hoster-api",
    "self-hosting": "/docs/self-hosting",
    "passes": "/docs/passes",
    "oauth": "/docs/oauth",
    "troubleshooting": "/docs/troubleshooting",
    "datenschutz": "/privacy",
}


# Die Zuordnung Namensraum <-> Route ist **nicht** ableitbar: die
# Blueprint-Doku haengt am Namensraum `docs`, die Datenschutzseite an
# `privacyPolicy`, und `/docs` selbst an `docsIndex`. Drei von sechs brechen
# jede Konvention, deshalb steht die Tabelle hier ausgeschrieben.
SEITEN: dict[str, Seite] = {
    "blueprints": Seite(
        schluessel="blueprints",
        titel="Blueprints",
        route=PANEL_ROUTEN["blueprints"],
        quelle="markdown",
        datei=(
            WURZEL / "docs" / "de-docs" / "blueprints.md"
            if (WURZEL / "docs" / "de-docs" / "blueprints.md").is_file()
            else WURZEL / "docs" / "blueprints.md"
        ),
    ),
    "hoster-api": Seite(
        schluessel="hoster-api",
        titel="Hoster-API (Shop-Anbindung)",
        route=PANEL_ROUTEN["hoster-api"],
        quelle="markdown",
        datei=(
            WURZEL / "docs" / "de-docs" / "hoster-api.md"
            if (WURZEL / "docs" / "de-docs" / "hoster-api.md").is_file()
            else WURZEL / "docs" / "hoster-api.md"
        ),
    ),
    "self-hosting": Seite(
        schluessel="self-hosting",
        titel="Self-Hosting und Betrieb",
        route=PANEL_ROUTEN["self-hosting"],
        quelle="markdown",
        datei=(
            WURZEL / "docs" / "de-docs" / "self-hosting.md"
            if (WURZEL / "docs" / "de-docs" / "self-hosting.md").is_file()
            else WURZEL / "docs" / "self-hosting.md"
        ),
    ),
    "passes": Seite(
        schluessel="passes",
        titel="Maunting Pass, Kontingente und Kosmetik",
        route=PANEL_ROUTEN["passes"],
        quelle="markdown",
        datei=(
            DOCS_DE_DIR / "paesse.md"
            if (DOCS_DE_DIR / "paesse.md").is_file()
            else DOCS_EN_DIR / "passes.md"
        ),
    ),
    "monitoring": Seite(
        schluessel="monitoring",
        titel="Monitoring, Wartungsmodus und Statusseiten",
        route=None,
        quelle="markdown",
        datei=(
            DOCS_DE_DIR / "monitoring.md"
            if (DOCS_DE_DIR / "monitoring.md").is_file()
            else DOCS_EN_DIR / "monitoring.md"
        ),
    ),
    "oauth": Seite(
        schluessel="oauth",
        titel="Social-Login (OAuth / OIDC)",
        route=PANEL_ROUTEN["oauth"],
        quelle="i18n",
        namensraum="docsOAuth",
        reihenfolge=("intro", "presets", "create", "security", "troubleshooting"),
    ),
    "datenschutz": Seite(
        schluessel="datenschutz",
        titel="Datenschutzerklaerung",
        route=PANEL_ROUTEN["datenschutz"],
        quelle="i18n",
        namensraum="privacyPolicy",
        # Wie `Privacy.tsx` rendert, nicht wie `de.json` sortiert.
        reihenfolge=(
            "scope", "accounts", "infrastructure", "protection", "messenger", "vault",
            "providers", "ai", "desktopApp", "browser", "hoster", "credentials", "storage",
            "retention", "responsibility",
        ),
    ),
}

# Stand der Datenschutzerklaerung. Er steht als Literal in
# `frontend/src/pages/datenschutzStand.ts` und in keiner Sprachdatei — also
# genau die zwei Angaben, die ein Modell sonst erfindet. Ein Test haelt sie
# gegen diese Datei.
DATENSCHUTZ_VERSION = "3.52"
DATENSCHUTZ_STAND = "2026-12-18"

# `de.json` fuehrt neben `privacyPolicy` einen zweiten, **toten** Namensraum
# `privacy` — sieben Schluessel, darunter "6. Verschluesselte Cloud-Backups
# (S3)". Keine Seite rendert ihn, und `privacyPolicy.sections.ai.heading`
# traegt bereits die Nummer 6. Wer beide liest, meldet zwei Abschnitte 6 und
# zitiert einen S3-Abschnitt, den es nicht gibt.
TOTE_NAMENSRAEUME = frozenset({"privacy"})


# ── Zwischenspeicher ─────────────────────────────────────────────────────

_Signatur = tuple[int, int, str]  # (size, mtime_ns, sha256_hex)


@dataclass
class _Eintrag:
    datei: str
    signatur: _Signatur
    abschnitte: list[Abschnitt] = field(default_factory=list)


_cache: dict[str, _Eintrag] = {}
_locale_cache: tuple[_Signatur, dict] | None = None


def _datei_lesen_und_signieren(quelle: Path) -> tuple[bytes, _Signatur]:
    raw = quelle.read_bytes()
    st = quelle.stat()
    return raw, (st.st_size, st.st_mtime_ns, hashlib.sha256(raw).hexdigest())


def _locale() -> dict:
    """`de.json` einmal je Inhaltsstand lesen (Groesse, mtime_ns, SHA-256)."""
    global _locale_cache
    raw, signatur = _datei_lesen_und_signieren(LOCALE_DE)
    if _locale_cache is None or _locale_cache[0] != signatur:
        _locale_cache = (signatur, json.loads(raw.decode("utf-8")))
    return _locale_cache[1]


# ── Normalisierung fuer die Suche ────────────────────────────────────────

_FALTUNG = (
    ("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "s"),
    ("ae", "a"), ("oe", "o"), ("ue", "u"), ("ss", "s"),
)


def falten(text: str) -> str:
    """Umlaute **und** ihre ASCII-Umschreibung auf dieselbe Form bringen.

    Vier Schluessel der Sprachdatei stehen als `Massgeblich`, `ausschliesslich`,
    `verschluesselt` und `standardmaessig` da, waehrend der Benutzer
    "massgeblich" oder "Gedaechtnis" oder "Gedächtnis" schreibt. Ohne Faltung
    findet die Suche den Absatz nicht — und "nichts gefunden" ist hier die
    gefaehrlichste aller Antworten, weil sie wie eine Auskunft aussieht.

    Die Faltung ist bewusst grob: `ue -> u` macht aus "Quelle" ein "qlle". Weil
    sie auf Suchbegriff **und** Text gleich angewendet wird, entstehen dadurch
    hoechstens zusaetzliche Treffer, nie fehlende. In dieser Richtung ist der
    Fehler harmlos, in der anderen nicht.
    """
    gefaltet = unicodedata.normalize("NFC", text.lower())
    for von, nach in _FALTUNG:
        gefaltet = gefaltet.replace(von, nach)
    return gefaltet


def _slug(text: str) -> str:
    roh = falten(text)
    roh = re.sub(r"[^a-z0-9]+", "-", roh).strip("-")
    return roh[:64] or "abschnitt"


# ── Markdown ─────────────────────────────────────────────────────────────

_H2 = re.compile(r"^## +(.+?)\s*$", re.M)


def _markdown_abschnitte(text: str) -> list[Abschnitt]:
    """An `##` schneiden, `###` bleibt beim Elternabschnitt.

    Bewusst nicht auch an `###`: "PHP" und "Python" unter "Signatur nachrechnen"
    sind ohne ihre Ueberschrift sinnlos, und ein Verzeichnis aus 90 Eintraegen
    ist keine Gliederung mehr.
    """
    treffer = list(_H2.finditer(text))
    abschnitte: list[Abschnitt] = []
    kopf = text[: treffer[0].start()].strip() if treffer else text.strip()
    if kopf:
        # Alles vor der ersten `##` — Titelzeile und Vorspann. Der traegt bei
        # allen drei Dateien die Einordnung, wofuer die Seite ueberhaupt da ist.
        abschnitte.append(Abschnitt("einleitung", "Einleitung", kopf))
    for i, m in enumerate(treffer):
        ende = treffer[i + 1].start() if i + 1 < len(treffer) else len(text)
        titel = m.group(1).strip()
        koerper = text[m.end():ende].strip()
        abschnitte.append(Abschnitt(_slug(titel), titel, f"## {titel}\n\n{koerper}"))
    return abschnitte


_H1 = re.compile(r"^# +(.+?)\s*$", re.M)


def _markdown_titel(datei: Path) -> str | None:
    try:
        kopf = datei.read_text(encoding="utf-8")[:2048]
    except (OSError, UnicodeDecodeError):
        return None
    treffer = _H1.search(kopf)
    if treffer:
        return treffer.group(1).strip()
    return datei.stem.replace("-", " ").replace("_", " ").strip().title() or datei.stem


def _datei_relevant(datei: Path) -> bool:
    name = datei.name.lower()
    if name in _AUSGESCHLOSSENE_DATEIEN:
        return False
    if name.endswith("-roadmap.md"):
        return False
    return datei.is_file()


def aktuelle_seiten() -> dict[str, Seite]:
    """Feste Kuratierungsliste plus automatisch erkannte Markdown-Doku.

    `SEITEN` bleibt die Auswahl und Reihenfolge der bekannten Panel-Seiten
    (und gewinnt bei Namensgleichheit, damit Monkeypatches und Sonderrouten
    stabil bleiben). Neue `.md`-Dateien in `docs/de-docs/` (und `docs/` als
    Fallback) tauchen ohne manuelles Nachtragen auf.
    """
    ergebnis: dict[str, Seite] = dict(SEITEN)
    belegte_dateien: set[Path] = set()
    for seite in SEITEN.values():
        if seite.quelle == "markdown" and seite.datei is not None:
            try:
                belegte_dateien.add(seite.datei.resolve())
            except OSError:
                pass

    for ordner, ist_en in ((DOCS_DE_DIR, False), (DOCS_EN_DIR, True)):
        if not ordner.is_dir():
            continue
        try:
            kandidaten = sorted(ordner.glob("*.md"), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for datei in kandidaten:
            if not _datei_relevant(datei):
                continue
            try:
                resolved = datei.resolve()
            except OSError:
                continue
            if resolved in belegte_dateien:
                continue
            roh_stem = datei.stem.lower()
            schluessel = (
                _EN_ALIAS_ZU_DE.get(roh_stem, _slug(roh_stem))
                if ist_en
                else _slug(roh_stem)
            )
            if schluessel in ergebnis:
                continue
            titel = _markdown_titel(datei)
            if not titel:
                continue
            ergebnis[schluessel] = Seite(
                schluessel=schluessel,
                titel=titel,
                route=PANEL_ROUTEN.get(schluessel),
                quelle="markdown",
                datei=datei,
            )
            belegte_dateien.add(resolved)
    return ergebnis


# ── i18n ─────────────────────────────────────────────────────────────────

def _oauth_abschnitte(ns: dict) -> list[Abschnitt]:
    """Die OAuth-Seite hat fuenf Abschnitte mit je eigener Form.

    Bewusst je Abschnitt von Hand gebaut statt generisch geplaettet: die
    Preset-Namen kommen aus einem **fremden** Namensraum
    (`settings.oauth.preset.*`). Wer nur `docsOAuth` liest, bekommt sieben
    Beschreibungen ohne die Namen, zu denen sie gehoeren.
    """
    presets = _locale().get("settings", {}).get("oauth", {}).get("preset", {})
    toc = ns.get("toc", {})

    zeilen_presets = [
        f"- {presets.get(key, key)}: {wert}"
        for key, wert in ns.get("presets", {}).items()
        if key != "title"
    ]
    return [
        Abschnitt("intro", toc.get("intro", "Einleitung"), ns.get("intro", {}).get("body", "")),
        Abschnitt(
            "presets",
            ns.get("presets", {}).get("title", "Preset-Uebersicht"),
            "\n".join(zeilen_presets),
        ),
        Abschnitt(
            "create",
            ns.get("create", {}).get("title", "Provider anlegen"),
            "\n".join(
                f"{i}. {ns['create'][f'step{i}']}"
                for i in range(1, 99)
                if f"step{i}" in ns.get("create", {})
            ),
        ),
        Abschnitt(
            "security",
            ns.get("security", {}).get("title", "Sicherheit"),
            "\n".join(
                f"- {ns['security'][f'rule{i}']}"
                for i in range(1, 99)
                if f"rule{i}" in ns.get("security", {})
            ),
        ),
        Abschnitt(
            "troubleshooting",
            toc.get("troubleshooting", "Troubleshooting"),
            "\n\n".join(
                f"{ns['troubleshooting'][f'err{i}Title']}\n{ns['troubleshooting'][f'err{i}Body']}"
                for i in range(1, 99)
                if f"err{i}Title" in ns.get("troubleshooting", {})
            ),
        ),
    ]


def _datenschutz_abschnitte(ns: dict) -> list[Abschnitt]:
    sections = ns.get("sections", {})
    abschnitte = [
        Abschnitt(
            "stand",
            "Stand des Dokuments",
            f"Version {DATENSCHUTZ_VERSION}, Stand {DATENSCHUTZ_STAND}.\n\n"
            f"{ns.get('intro', '')}\n\n{ns.get('callout', '')}".strip(),
        )
    ]
    for key in SEITEN["datenschutz"].reihenfolge:
        eintrag = sections.get(key)
        if not isinstance(eintrag, dict):
            continue
        teile = [eintrag.get("body", "")]
        teile += [f"- {wert}" for wert in eintrag.get("items", {}).values()]
        abschnitte.append(
            Abschnitt(key, eintrag.get("heading", key), "\n".join(t for t in teile if t))
        )
    return abschnitte


def _i18n_abschnitte(seite: Seite) -> list[Abschnitt]:
    daten = _locale()
    ns = daten.get(seite.namensraum or "")
    if not isinstance(ns, dict):
        return []
    if seite.schluessel == "oauth":
        return _oauth_abschnitte(ns)
    return _datenschutz_abschnitte(ns)


# ── Zugriff ──────────────────────────────────────────────────────────────

class DokuNichtVerfuegbar(RuntimeError):
    """Die Quelle fehlt oder ist nicht lesbar.

    Ausdruecklich **kein** leeres Ergebnis: "in der Doku steht nichts dazu" und
    "ich konnte die Doku nicht lesen" sind zwei verschiedene Auskuenfte, und nur
    eine davon darf das Modell weitergeben. Dasselbe Muster wie `web_search`,
    das bei Ausfall `available: false` meldet statt einer leeren Trefferliste.
    """


def abschnitte(seiten_schluessel: str) -> list[Abschnitt]:
    seiten = aktuelle_seiten()
    seite = seiten.get(seiten_schluessel)
    if seite is None:
        _cache.pop(seiten_schluessel, None)
        raise DokuNichtVerfuegbar(f"Unbekannte Seite: {seiten_schluessel}")
    quelle = seite.datei if seite.quelle == "markdown" else LOCALE_DE
    if quelle is None:
        _cache.pop(seiten_schluessel, None)
        raise DokuNichtVerfuegbar(f"Quelle fehlt fuer Seite: {seiten_schluessel}")
    try:
        raw, signatur = _datei_lesen_und_signieren(quelle)
    except OSError as exc:
        _cache.pop(seiten_schluessel, None)
        raise DokuNichtVerfuegbar(f"Quelle nicht lesbar: {quelle.name}") from exc

    quelle_key = str(quelle)
    eintrag = _cache.get(seiten_schluessel)
    if eintrag is None or eintrag.datei != quelle_key or eintrag.signatur != signatur:
        try:
            gebaut = (
                _markdown_abschnitte(raw.decode("utf-8"))
                if seite.quelle == "markdown"
                else _i18n_abschnitte(seite)
            )
        except (OSError, ValueError, KeyError) as exc:
            _cache.pop(seiten_schluessel, None)
            raise DokuNichtVerfuegbar(f"Quelle nicht lesbar: {quelle.name}") from exc
        if not gebaut:
            _cache.pop(seiten_schluessel, None)
            raise DokuNichtVerfuegbar(f"Quelle ohne Abschnitte: {quelle.name}")
        eintrag = _Eintrag(datei=quelle_key, signatur=signatur, abschnitte=gebaut)
        _cache[seiten_schluessel] = eintrag
    return eintrag.abschnitte


def verzeichnis(seiten_schluessel: str) -> dict:
    """Die Gliederung einer Seite — billig, damit das Modell nicht raten muss.

    Ohne diesen Schritt muesste es Abschnittsnamen erfinden, um lesen zu
    koennen. Genau das soll die Belegpflicht verhindern.
    """
    seite = aktuelle_seiten().get(seiten_schluessel)
    if seite is None:
        raise DokuNichtVerfuegbar(f"Unbekannte Seite: {seiten_schluessel}")
    rows = abschnitte(seiten_schluessel)
    return {
        "page": seite.schluessel,
        "title": seite.titel,
        **({"panel_page": seite.route} if seite.route else {}),
        "sections": [
            {"section": a.schluessel, "title": a.titel, "chars": len(a.text)}
            for a in rows
        ],
    }


def abschnitt(seiten_schluessel: str, abschnitts_schluessel: str) -> dict:
    seite = aktuelle_seiten().get(seiten_schluessel)
    if seite is None:
        raise DokuNichtVerfuegbar(f"Unbekannte Seite: {seiten_schluessel}")
    rows = abschnitte(seiten_schluessel)
    treffer = next((a for a in rows if a.schluessel == abschnitts_schluessel), None)
    if treffer is None:
        raise KeyError(abschnitts_schluessel)
    text = treffer.text
    gekuerzt = len(text) > MAX_ABSCHNITT_ZEICHEN
    return {
        "page": seite.schluessel,
        "section": treffer.schluessel,
        "title": treffer.titel,
        **({"panel_page": seite.route} if seite.route else {}),
        "text": (text[:MAX_ABSCHNITT_ZEICHEN] + GEKUERZT) if gekuerzt else text,
        "truncated": gekuerzt,
        "total_chars": len(text),
    }


def suche(begriff: str, seiten_schluessel: str | None = None) -> list[dict]:
    """Volltext ueber alle Seiten, gefaltet auf beiden Seiten.

    Liefert Abschnittskennungen, mit denen `read_docs` weiterarbeiten kann —
    die Kombination ist dieselbe wie `search_server_files` vor `read_config`.
    """
    nadel = falten(begriff.strip())
    if not nadel:
        return []
    seiten = aktuelle_seiten()
    if seiten_schluessel and seiten_schluessel not in seiten:
        return []
    kandidaten = [seiten_schluessel] if seiten_schluessel else list(seiten)
    # Geloeschte Eintraege aus dem Cache abraeumen.
    for veraltet in set(_cache) - set(seiten):
        _cache.pop(veraltet, None)
    treffer: list[dict] = []
    for key in kandidaten:
        seite = seiten[key]
        try:
            rows = abschnitte(key)
        except DokuNichtVerfuegbar:
            # Eine unlesbare Seite darf die Suche ueber die uebrigen nicht
            # abbrechen; dass sie fehlt, meldet der Aufrufer gesondert.
            continue
        for a in rows:
            heuhaufen = falten(f"{a.titel}\n{a.text}")
            if heuhaufen.find(nadel) < 0:
                continue
            # Der Schnipsel kommt aus dem **ungefalteten** Text: was das
            # Modell zu sehen bekommt, muss lesbar sein und der Seite
            # entsprechen, nicht der Suchform.
            #
            # Die Fundstelle wird dafuer im Original **neu** gesucht. Hier
            # wurde einmal die gefaltete Position weiterverwendet — zwei
            # Koordinatenfehler auf einmal: der Titel steckt im Heuhaufen,
            # aber nicht im Text, und die Faltung kuerzt („ue"→„u", „ss"→„s";
            # die Docs sind durchgaengig ASCII-transkribiert). Ein Treffer
            # 8.000 Zeichen tief lag real Hunderte Zeichen hinter der
            # gefalteten Position, und der Schnipsel zeigte den Suchbegriff
            # gar nicht. Findet die Rohsuche nichts (der Treffer lebt nur in
            # der Faltung oder im Titel), zeigt der Schnipsel den
            # Abschnittsanfang — ehrlich ungenau statt praezise falsch.
            pos = a.text.lower().find(begriff.strip().lower())
            start = max(0, pos - SCHNIPSEL_ZEICHEN // 3) if pos >= 0 else 0
            treffer.append({
                "page": seite.schluessel,
                "section": a.schluessel,
                "title": a.titel,
                **({"panel_page": seite.route} if seite.route else {}),
                "snippet": a.text[start:start + SCHNIPSEL_ZEICHEN].strip(),
            })
            if len(treffer) >= MAX_TREFFER:
                return treffer
    return treffer
