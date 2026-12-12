"""Zentraler Suchmaschinen-Dienst fuer Maunting Search und Singra (`ai_web_search_service.py`).

Eine gemeinsame Suchschicht fuer Maunting Pontis (`POST /api/browser/suche`)
und das Werkzeug `web_search` der KI:

1. **Lokaler SearXNG-Sidecar oder eigener SearXNG-Endpunkt** als private
   Metasuche (Web, Bilder, Videos, News, Autocomplete, Infoboxen und
   Direktantworten `answers`).
2. **Optionale offizielle Such-API** (Brave Search API), verschlüsselt im Panel
   hinterlegt (`AuthService.encrypt_secret` mit gebundener AAD). Ist ein
   Schlüssel hinterlegt und die API-Nutzung nicht bei externer Instanz
   abgeschaltet, bereichert er **sowohl Maunting Search im Browser als auch die
   KI-Websuche**.
3. **Schalter fuer die KI (`ai_web_search_enabled`)**: Unter den KI-Einstellungen
   wird kein eigener Schlüssel und keine zweite SearXNG-Adresse mehr gepflegt,
   sondern nur noch festgelegt, ob Singra auf Maunting Search zugreifen darf
   (zusätzlich zum Rollenrecht `ai.web_search.use`).
4. **Intelligentes Wikipedia-Wissens-Panel**: Natuerlichsprachliche Fragen
   werden ueber Kandidatensuche und sprachneutrale Titel-in-Anfrage-Pruefung
   aufgeloest, damit rechts verlaesslich der passende Wissensgraph samt
   aufgeloesten Infobox-Eckdaten erscheint.
"""

from __future__ import annotations

import base64
import concurrent.futures
from datetime import datetime, timezone
import hashlib
import html
import ipaddress
import json
import logging
import os
import re
import socket
import threading
import time
import unicodedata
import urllib.parse

import httpx

from services.ai_latency_metrics import measure
from services.ai_redaction import redact_sensitive_text

logger = logging.getLogger(__name__)

SETTINGS_KEY = "ai_web_search_api_key_encrypted"
SEARXNG_SETTINGS_KEY = "ai_searxng_url"
AI_WEB_SEARCH_ENABLED_KEY = "ai_web_search_enabled"
EXTERNAL_APIS_ON_CUSTOM_KEY = "search_external_apis_on_custom"

DEFAULT_SEARXNG_URL = "http://127.0.0.1:8888"
_AAD = "msm:settings:ai_web_search_api_key"

_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
_BRAVE_IMAGES_ENDPOINT = "https://api.search.brave.com/res/v1/images/search"
_BRAVE_VIDEOS_ENDPOINT = "https://api.search.brave.com/res/v1/videos/search"
_BRAVE_NEWS_ENDPOINT = "https://api.search.brave.com/res/v1/news/search"

# Kompatibilitaetskonstante fuer Fremdimporte (z. B. `ai_tools/server_tools.py`).
MAX_RESULTS = 15
SCRAPE_MAX_WORKERS = 8
MAX_QUERY_CHARS = 500
MAX_TITLE_CHARS = 160
MAX_SNIPPET_CHARS = 1200
MAX_URL_CHARS = 2048
_TIMEOUT = 8.0
_CACHE_TTL_SECONDS = 15.0
_CACHE_MAX = 256
#: Suchtreffer sind öffentlich; Nachrichten veralten schneller als Bilder.
_BROWSER_CACHE_TTL = {"general": 60.0, "images": 300.0, "videos": 300.0, "news": 30.0}
_BILD_CACHE_MAX = 64
_BILD_MAX_BYTES = 2 * 1024 * 1024
_BILD_TYPEN = {
    "image/jpeg": b"\xff\xd8\xff",
    "image/png": b"\x89PNG\r\n\x1a\n",
    "image/webp": b"RIFF",
    "image/gif": b"GIF8",
}
#: So viel Wikitext wird höchstens gelesen — die Infobox steht am Anfang.
_WIKITEXT_MAX = 20000

#: Ein Wissenseintrag gilt erst ab dieser Zuordnungssicherheit als passend.
_WIKI_RELEVANZ_MIN = 0.75
_WIKI_KANDIDATEN_MAX = 6
_WIKI_CACHE_TTL = 600.0
_WIKI_CACHE_TTL_OHNE = 120.0
_WIKI_CACHE_MAX = 128
_WIKI_HEADERS = {
    "User-Agent": "MauntingSearch/1.0 (https://mauntingstudios.com; privacy-proxy)",
    "Accept": "application/json",
}
_SCRAPE_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml,text/plain",
}
_SCRAPE_CLIENT_HEADERS = {
    "User-Agent": _WIKI_HEADERS["User-Agent"],
    "Accept": "text/html,application/xhtml+xml,application/xml,text/plain",
}
_SEARXNG_HEADERS = {
    "Accept": "application/json",
    "X-Forwarded-For": "127.0.0.1",
    "X-Real-IP": "127.0.0.1",
}

_client: httpx.Client | None = None
_client_lock = threading.Lock()
_cache: dict[tuple, tuple[float, object]] = {}
_inflight: dict[tuple, threading.Event] = {}
_cache_lock = threading.Lock()
_wissen_cache: dict[tuple[str, str], tuple[float, dict | None]] = {}
_wissen_lock = threading.Lock()
_sidecar_status_cache: dict[str, tuple[float, bool]] = {}
_sidecar_cache_lock = threading.Lock()
_bild_urls: dict[str, tuple[float, str]] = {}
_bild_daten_cache: dict[str, tuple[float, bytes, str]] = {}
_bild_inflight: dict[str, threading.Event] = {}
_bild_lock = threading.Lock()
_vorwaerm_sem = threading.Semaphore(2)


class WebSearchUnavailable(RuntimeError):
    """Die Suche ist nicht durchfuehrbar. Traegt einen stabilen Code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _http_client() -> httpx.Client:
    global _client
    with _client_lock:
        if _client is None:
            _client = httpx.Client(
                timeout=httpx.Timeout(connect=2.5, read=_TIMEOUT, write=4.0, pool=2.5),
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=8),
                follow_redirects=True,
            )
        return _client


def shutdown_http_client() -> None:
    global _client
    with _client_lock:
        if _client is not None:
            _client.close()
            _client = None
    with _cache_lock:
        _cache.clear()
        _inflight.clear()
    with _wissen_lock:
        _wissen_cache.clear()
    with _sidecar_cache_lock:
        _sidecar_status_cache.clear()


def _cache_abrufen(schluessel: tuple, ttl: float, hole) -> tuple[bool, object | None]:
    """Cache und Einzel-Flug: gleiche Anfragen zugleich teilen sich einen Lauf.

    Wartende bekommen das Ergebnis des Eigentümers. Scheitert er, werden sie im
    `finally` freigegeben und versuchen es selbst; ein Fehler wird nie
    gespeichert.
    """
    owner = False
    pending: threading.Event | None = None
    with _cache_lock:
        eintrag = _cache.get(schluessel)
        if eintrag and eintrag[0] > time.monotonic():
            return True, eintrag[1]
        pending = _inflight.get(schluessel)
        if pending is None:
            pending = threading.Event()
            _inflight[schluessel] = pending
            owner = True
    if not owner:
        pending.wait(_TIMEOUT + 0.5)
        with _cache_lock:
            eintrag = _cache.get(schluessel)
            if eintrag and eintrag[0] > time.monotonic():
                return True, eintrag[1]
        return False, None
    try:
        wert = hole()
    finally:
        with _cache_lock:
            _inflight.pop(schluessel, None)
            pending.set()
    with _cache_lock:
        _cache.pop(schluessel, None)
        _cache[schluessel] = (time.monotonic() + ttl, wert)
        while len(_cache) > _CACHE_MAX:
            _cache.pop(next(iter(_cache)), None)
    return True, wert


def _ip_ist_oeffentlich(ip_obj: ipaddress._BaseAddress) -> bool:
    """Prueft, ob eine IP-Adresse oeffentlich routbar ist."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    ):
        return False
    if ip_obj.version == 4 and ip_obj in ipaddress.ip_network("100.64.0.0/10"):
        return False
    return True


def _ist_oeffentliche_anzeige_url(url: str) -> bool:
    """Syntaktische Pruefung fuer Such- und Bild-Anzeige-URLs ohne blockierenden DNS-Lookup."""
    try:
        parsed = urllib.parse.urlparse(url)
        scheme = (parsed.scheme or "").lower()
        if scheme not in ("http", "https"):
            return False
        hostname = parsed.hostname
        if not hostname:
            return False
        host_lower = hostname.lower()
        if host_lower in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
            return False
        if host_lower.endswith((".local", ".localhost", ".internal", ".lan", ".home")):
            return False
        try:
            ip_literal = ipaddress.ip_address(hostname)
            return _ip_ist_oeffentlich(ip_literal)
        except ValueError:
            return True
    except Exception:
        return False


def _is_safe_public_url(url: str) -> bool:
    """Verhindert SSRF: Erlaubt nur oeffentliche http(s)-Ziele (Fail-Closed)."""
    return _resolve_safe_public_target(url) is not None


def _resolve_safe_public_target(url: str) -> tuple[str, int, str, bool] | None:
    """Loest eine URL auf und gibt ``(pinned_ip, port, host, is_https)`` nur fuer oeffentliche Ziele zurueck."""
    try:
        if not _ist_oeffentliche_anzeige_url(url):
            return None
        parsed = urllib.parse.urlparse(url)
        scheme = (parsed.scheme or "").lower()
        hostname = parsed.hostname
        if not hostname:
            return None
        is_https = scheme == "https"
        port = parsed.port or (443 if is_https else 80)

        try:
            ip_literal = ipaddress.ip_address(hostname)
            if not _ip_ist_oeffentlich(ip_literal):
                return None
            return str(ip_literal), port, hostname, is_https
        except ValueError:
            pass

        addr_info = socket.getaddrinfo(hostname, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
        resolved: list[str] = []
        for _, _, _, _, sockaddr in addr_info:
            raw_ip = sockaddr[0].split("%", 1)[0]
            ip_obj = ipaddress.ip_address(raw_ip)
            if not _ip_ist_oeffentlich(ip_obj):
                return None
            resolved.append(raw_ip)
        if not resolved:
            return None
        return resolved[0], port, hostname, is_https
    except Exception:
        return None


def _get_mit_ssrf_pinning(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str],
) -> httpx.Response:
    """Fuehrt GET ueber ``PinnedSyncTransport`` aus, sofern kein Test-MockTransport aktiv ist."""
    from services.ai_custom_ssrf import PinnedSyncTransport

    transport = getattr(client, "_transport", None)
    if not isinstance(transport, httpx.HTTPTransport):
        if isinstance(client, httpx.Client):
            return client.get(url, headers=headers, follow_redirects=False)
        try:
            return client.get(url, headers=headers, follow_redirects=False)
        except TypeError:
            return client.get(url, headers=headers)

    ziel = _resolve_safe_public_target(url)
    if ziel is None:
        raise ValueError("invalid_or_private_url")
    pinned_ip, port, original_host, is_https = ziel
    pinned_transport = PinnedSyncTransport(
        pinned_ip=pinned_ip,
        original_host=original_host,
        port=port,
        is_https=is_https,
    )
    with httpx.Client(
        transport=pinned_transport,
        timeout=client.timeout,
        follow_redirects=False,
        trust_env=False,
    ) as pinned_client:
        return pinned_client.get(url, headers=headers, follow_redirects=False)


def _clean_table_cell(cell_html: str) -> str:
    """Bereinigt den Inhalt einer Tabellenzelle fuer Markdown."""
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", cell_html, flags=re.DOTALL | re.IGNORECASE)
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.replace("|", r"\|")
    return s


def _parse_single_table_to_markdown(table_html: str, max_rows: int = 50) -> str:
    """Wandelt ein einzelnes <table>...</table> HTML-Fragment in eine GitHub-Flavored Markdown-Tabelle um."""
    # Zeilen finden: sowohl geschlossene <tr>...</tr> als auch ungeschlossene <tr>...(?=<tr|$)
    raw_rows = re.findall(r"<tr[^>]*>(.*?)(?:</tr>|(?=<tr[^>]*>)|$)", table_html, re.DOTALL | re.IGNORECASE)
    raw_rows = [r for r in raw_rows if r.strip()]
    if not raw_rows:
        return ""

    table_data: list[list[tuple[str, str]]] = []
    for r in raw_rows:
        cells = re.findall(r"<(th|td)[^>]*>(.*?)(?:</\1>|(?=<(?:th|td)[^>]*>)|$)", r, re.DOTALL | re.IGNORECASE)
        row_cells = [(tag.lower(), _clean_table_cell(c)) for tag, c in cells]
        if any(txt for _, txt in row_cells):
            table_data.append(row_cells)

    if not table_data:
        return ""

    first_row_is_th = any(tag == "th" for tag, _ in table_data[0])
    has_header = first_row_is_th or (len(table_data) > 1 and not all(tag == "td" for tag, _ in table_data[0]))

    if has_header or len(table_data) >= 2:
        header_cells = [txt or f"Spalte {i+1}" for i, (_, txt) in enumerate(table_data[0])]
        body_rows = [[txt for _, txt in row] for row in table_data[1:]]
    else:
        header_cells = [f"Spalte {i+1}" for i in range(len(table_data[0]))]
        body_rows = [[txt for _, txt in row] for row in table_data]

    num_cols = max(len(header_cells), max((len(r) for r in body_rows), default=0))
    if num_cols == 0:
        return ""

    while len(header_cells) < num_cols:
        header_cells.append(f"Spalte {len(header_cells)+1}")

    md_lines: list[str] = [
        "| " + " | ".join(header_cells) + " |",
        "| " + " | ".join(["---"] * num_cols) + " |",
    ]

    gekuerzt = 0
    if len(body_rows) > max_rows:
        gekuerzt = len(body_rows) - max_rows
        body_rows = body_rows[:max_rows]

    for row in body_rows:
        while len(row) < num_cols:
            row.append("")
        if len(row) > num_cols:
            row = row[:num_cols]
        md_lines.append("| " + " | ".join(row) + " |")

    if gekuerzt > 0:
        placeholder_row = ["..."] * num_cols
        placeholder_row[0] = f"... ({gekuerzt} weitere Zeilen gekürzt)"
        md_lines.append("| " + " | ".join(placeholder_row) + " |")

    return "\n\n" + "\n".join(md_lines) + "\n\n"


def _convert_tables_to_markdown(html_content: str) -> str:
    """Ersetzt alle HTML-Tabellen (auch verschachtelte) durch saubere Markdown-Tabellen."""
    if "<table" not in html_content.lower():
        return html_content

    pattern = re.compile(r"<table[^>]*>((?:(?!<table).)*?)</table>", re.DOTALL | re.IGNORECASE)
    res = html_content
    for _ in range(25):
        match = pattern.search(res)
        if not match:
            break
        full_table = match.group(0)
        md_table = _parse_single_table_to_markdown(full_table)
        res = res[:match.start()] + md_table + res[match.end():]

    return res


def _convert_definition_lists(html_content: str) -> str:
    """Konvertiert <dl><dt>Schluessel</dt><dd>Wert</dd></dl> in Markdown-Listen."""
    if "<dl" not in html_content.lower():
        return html_content

    def _replace_dl(match: re.Match) -> str:
        dl_body = match.group(1)
        items: list[tuple[str, str]] = []
        current_dt = ""
        for tag, val in re.findall(
            r"<(dt|dd)[^>]*>(.*?)(?:</\1>|(?=<(?:dt|dd)[^>]*>|$))",
            dl_body,
            re.DOTALL | re.IGNORECASE,
        ):
            clean_val = re.sub(r"<[^>]+>", " ", val)
            clean_val = html.unescape(clean_val)
            clean_val = re.sub(r"\s+", " ", clean_val).strip()
            if tag.lower() == "dt":
                current_dt = clean_val
            elif tag.lower() == "dd":
                if current_dt:
                    items.append((current_dt, clean_val))
                    current_dt = ""
                elif clean_val:
                    items.append(("Eigenschaft", clean_val))
        if not items:
            return ""
        lines = [f"- **{k}**: {v}" for k, v in items if k and v]
        return "\n\n" + "\n".join(lines) + "\n\n"

    return re.sub(r"<dl[^>]*>(.*?)(?:</dl>|(?=<dl[^>]*>)|$)", _replace_dl, html_content, flags=re.DOTALL | re.IGNORECASE)


def _non_empty_scalar(val: Any) -> str:
    """Normalisiert skalare Angebotswerte und schliesst leere Strings sowie Container aus."""
    if val is None or isinstance(val, (bool, dict, list)):
        return ""
    return str(val).strip()


def _format_offer(offer: dict[str, Any]) -> str | None:
    """Formatiert ein Schema.org Offer- oder AggregateOffer-Objekt kompakt."""
    curr = _non_empty_scalar(offer.get("priceCurrency"))
    low = _non_empty_scalar(offer.get("lowPrice"))
    high = _non_empty_scalar(offer.get("highPrice"))
    price = _non_empty_scalar(offer.get("price"))
    offer_count = _non_empty_scalar(offer.get("offerCount"))

    if low or high:
        if low and high and low != high:
            price_text = f"{low}-{high} {curr}".strip()
        elif low:
            price_text = f"ab {low} {curr}".strip()
        else:
            price_text = f"bis {high} {curr}".strip()
    elif price:
        price_text = f"{price} {curr}".strip()
    else:
        price_text = ""

    avail = offer.get("availability")
    avail_clean = avail.strip().rsplit("/", 1)[-1] if isinstance(avail, str) and avail.strip() else ""

    seller = offer.get("seller")
    seller_raw = seller.get("name") if isinstance(seller, dict) else (seller if isinstance(seller, str) else "")
    seller_name = html.unescape(str(seller_raw or "")).strip()

    extras: list[str] = []
    if avail_clean:
        extras.append(avail_clean)
    if seller_name:
        extras.append(seller_name)
    if offer_count:
        extras.append(f"{offer_count} Angebote")

    if not price_text and not extras:
        return None
    if price_text:
        line = f"- Preis: {price_text}"
        if extras:
            line += f" ({', '.join(extras)})"
        return line
    return f"- Angebot: {', '.join(extras)}"


def _extract_page_image(html_content: str, base_url: str) -> str | None:
    """Extrahiert das beste oeffentliche Vorschaubild aus OpenGraph/Twitter-Meta oder JSON-LD."""
    candidates: list[str] = []
    meta = _extract_meta_tags(html_content)
    for key in ("og:image", "og:image:secure_url", "twitter:image", "twitter:image:src"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val)

    def _collect_ld_image(raw_img: Any) -> None:
        if isinstance(raw_img, str):
            if raw_img.strip():
                candidates.append(raw_img)
        elif isinstance(raw_img, dict):
            url_val = raw_img.get("url")
            if isinstance(url_val, str) and url_val.strip():
                candidates.append(url_val)
        elif isinstance(raw_img, list):
            for entry in raw_img:
                if isinstance(entry, str) and entry.strip():
                    candidates.append(entry)
                elif isinstance(entry, dict):
                    url_val = entry.get("url")
                    if isinstance(url_val, str) and url_val.strip():
                        candidates.append(url_val)

    def _walk_ld(node: Any) -> None:
        if isinstance(node, dict):
            if "image" in node:
                _collect_ld_image(node.get("image"))
            graph = node.get("@graph")
            if isinstance(graph, list):
                for item in graph:
                    _walk_ld(item)
        elif isinstance(node, list):
            for item in node:
                _walk_ld(item)

    if "application/ld+json" in html_content.lower():
        script_blocks = re.findall(
            r"""<script[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
            html_content,
            re.DOTALL | re.IGNORECASE,
        )
        for block in script_blocks:
            block_clean = block.strip()
            if not block_clean:
                continue
            try:
                data = json.loads(block_clean)
            except Exception:
                continue
            _walk_ld(data)

    for raw_candidate in candidates:
        cleaned = html.unescape(raw_candidate).strip()
        if not cleaned:
            continue
        resolved = urllib.parse.urljoin(base_url, cleaned)
        if resolved and len(resolved) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(resolved):
            return resolved
    return None


def _extract_meta_tags(html_content: str) -> dict[str, str]:
    """Extrahiert OpenGraph- und Produkt-Meta-Tags unabhaengig von der Attributreihenfolge."""
    meta: dict[str, str] = {}
    for tag in re.findall(r"""<meta\b(?:[^>"']+|"[^"]*"|'[^']*')*>""", html_content, flags=re.IGNORECASE):
        key_match = re.search(
            r"""(?<![\w-])(?:property|name)\s*=\s*(?:"([^"]+)"|'([^']+)')""",
            tag,
            flags=re.IGNORECASE,
        )
        val_match = re.search(
            r"""(?<![\w-])content\s*=\s*(?:"([^"]*)"|'([^']*)')""",
            tag,
            flags=re.IGNORECASE,
        )
        if not key_match or not val_match:
            continue
        raw_key = key_match.group(1) if key_match.group(1) is not None else key_match.group(2)
        raw_val = val_match.group(1) if val_match.group(1) is not None else val_match.group(2)
        key = (raw_key or "").strip().lower()
        if key and key not in meta:
            meta[key] = raw_val
    return meta


def _extract_json_ld_and_meta(html_content: str) -> str:
    """Liest strukturierte Daten (JSON-LD und als Fallback OpenGraph/Meta) vor der Bereinigung aus."""
    structured_items: list[str] = []
    has_json_ld_price = False

    def _clean_text(raw: Any, limit: int) -> str:
        if raw is None:
            return ""
        stripped = re.sub(r"<[^>]+>", " ", str(raw))
        return re.sub(r"\s+", " ", html.unescape(stripped)).strip()[:limit]

    def _parse_entity(entity: dict[str, Any]) -> None:
        nonlocal has_json_ld_price
        if not isinstance(entity, dict):
            return
        etype = entity.get("@type")
        if isinstance(etype, list):
            etype = "/".join(str(x) for x in etype)
        name = entity.get("name") or entity.get("headline") or entity.get("title")
        desc = entity.get("description")
        lines: list[str] = []
        if name:
            label = f"{etype}: " if etype else ""
            lines.append(f"**{label}{html.unescape(str(name)).strip()}**")

        brand = entity.get("brand")
        brand_raw = brand.get("name") if isinstance(brand, dict) else (brand if isinstance(brand, str) else "")
        brand_clean = html.unescape(str(brand_raw or "")).strip()
        if brand_clean:
            lines.append(f"- Marke: {brand_clean[:120]}")

        if desc and len(str(desc).strip()) > 10:
            clean_desc = _clean_text(desc, 300)
            if clean_desc:
                lines.append(f"- Beschreibung: {clean_desc}")

        rating = entity.get("aggregateRating")
        if isinstance(rating, dict):
            val = rating.get("ratingValue")
            best = rating.get("bestRating", 5)
            count = rating.get("reviewCount") or rating.get("ratingCount")
            if val is not None:
                lines.append(f"- Wertung: {val}/{best}" + (f" ({count} Bewertungen)" if count else ""))

        offers = entity.get("offers")
        offer_list = [offers] if isinstance(offers, dict) else (offers[:8] if isinstance(offers, list) else [])
        for offer in offer_list:
            if isinstance(offer, dict):
                formatted_offer = _format_offer(offer)
                if formatted_offer:
                    if formatted_offer.startswith("- Preis:"):
                        has_json_ld_price = True
                    lines.append(formatted_offer)

        item_list = entity.get("itemListElement")
        if isinstance(item_list, list):
            for entry in item_list[:15]:
                if isinstance(entry, dict):
                    inner = entry.get("item")
                    if isinstance(inner, dict):
                        ename = entry.get("name") or inner.get("name") or inner.get("headline") or inner.get("title")
                        eurl = entry.get("url") or inner.get("url")
                        eoffers = inner.get("offers")
                    else:
                        ename = entry.get("name") or entry.get("headline") or entry.get("title")
                        eurl = entry.get("url") or (inner if isinstance(inner, str) else None)
                        eoffers = entry.get("offers")
                    pos = entry.get("position")
                elif isinstance(entry, str):
                    ename, eurl, eoffers, pos = entry, None, None, None
                else:
                    continue
                clean_ename = _clean_text(ename, 160)
                if not clean_ename:
                    continue
                prefix = f"{pos}. " if pos is not None else ""
                parts = [f"- {prefix}{clean_ename}"]
                first_offer = eoffers if isinstance(eoffers, dict) else (
                    eoffers[0] if isinstance(eoffers, list) and eoffers and isinstance(eoffers[0], dict) else None
                )
                if first_offer is not None:
                    offer_txt = _format_offer(first_offer)
                    if offer_txt:
                        if offer_txt.startswith("- Preis:"):
                            has_json_ld_price = True
                        parts.append(offer_txt.removeprefix("- "))
                if isinstance(eurl, str) and eurl.strip():
                    parts.append(eurl.strip()[:240])
                lines.append(" | ".join(parts))

        main_entity = entity.get("mainEntity")
        faq_items = [main_entity] if isinstance(main_entity, dict) else (main_entity if isinstance(main_entity, list) else [])
        faq_count = 0
        for q_entry in faq_items:
            if faq_count >= 8:
                break
            if not isinstance(q_entry, dict):
                continue
            q_text = _clean_text(q_entry.get("name") or q_entry.get("text"), 200)
            ans = q_entry.get("acceptedAnswer")
            if isinstance(ans, list) and ans:
                ans = ans[0]
            a_text = _clean_text(ans.get("text") or ans.get("name"), 300) if isinstance(ans, dict) else ""
            if q_text and a_text:
                lines.append(f"- Frage: {q_text} -> Antwort: {a_text}")
                faq_count += 1

        props = entity.get("additionalProperty")
        if isinstance(props, list):
            for p in props:
                if isinstance(p, dict) and p.get("name") and p.get("value"):
                    pname = html.unescape(str(p["name"])).strip()
                    pval = html.unescape(str(p["value"])).strip()
                    lines.append(f"- **{pname}**: {pval}")

        if lines:
            structured_items.append("\n".join(lines))

    if "application/ld+json" in html_content.lower():
        script_blocks = re.findall(
            r"""<script[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
            html_content,
            re.DOTALL | re.IGNORECASE,
        )
        for block in script_blocks:
            block_clean = block.strip()
            if not block_clean:
                continue
            try:
                data = json.loads(block_clean)
            except Exception:
                continue
            if isinstance(data, list):
                for item in data:
                    _parse_entity(item)
            elif isinstance(data, dict):
                if "@graph" in data and isinstance(data["@graph"], list):
                    for item in data["@graph"]:
                        _parse_entity(item)
                else:
                    _parse_entity(data)

    if not structured_items or not has_json_ld_price:
        meta = _extract_meta_tags(html_content)
        og_title = _clean_text(meta.get("og:title"), 200)
        og_desc = _clean_text(meta.get("og:description"), 300)
        price_amt = _clean_text(meta.get("product:price:amount") or meta.get("og:price:amount"), 40)
        price_cur = _clean_text(meta.get("product:price:currency") or meta.get("og:price:currency"), 16)
        if not structured_items:
            if price_amt or og_desc:
                meta_lines: list[str] = []
                if og_title:
                    meta_lines.append(f"**{og_title}**")
                if og_desc:
                    meta_lines.append(f"- Beschreibung: {og_desc}")
                if price_amt:
                    meta_lines.append(f"- Preis: {price_amt} {price_cur}".strip())
                if meta_lines:
                    structured_items.append("\n".join(meta_lines))
        elif price_amt:
            meta_lines = []
            if og_title:
                meta_lines.append(f"**{og_title}**")
            meta_lines.append(f"- Preis: {price_amt} {price_cur}".strip())
            structured_items.append("\n".join(meta_lines))

    if not structured_items:
        return ""

    return "### Strukturdaten & Spezifikationen:\n" + "\n\n".join(structured_items) + "\n\n"


def _parse_xml_content(raw_text: str, max_chars: int = 8000) -> dict[str, str]:
    """Wandelt XML-Inhalte (RSS, Atom, Feeds, XML-Schnittstellen) in lesbaren Markdown-Text um."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(raw_text)
    except Exception:
        cleaned = re.sub(r"<[^>]+>", " ", raw_text)
        cleaned = re.sub(r"\s+", " ", html.unescape(cleaned)).strip()
        return {
            "title": "XML-Dokument",
            "content": cleaned[:max_chars],
        }

    tag_lower = root.tag.lower()
    title = ""
    lines: list[str] = []

    if "rss" in tag_lower:
        channel = root.find("channel")
        if channel is not None:
            c_title = channel.findtext("title") or ""
            title = c_title.strip()
            c_desc = channel.findtext("description") or ""
            if c_desc:
                lines.append(f"Feed-Beschreibung: {c_desc.strip()}\n")
            for item in channel.findall("item")[:20]:
                i_title = item.findtext("title") or ""
                i_link = item.findtext("link") or ""
                i_desc = item.findtext("description") or ""
                clean_desc = re.sub(r"<[^>]+>", " ", i_desc)
                clean_desc = re.sub(r"\s+", " ", html.unescape(clean_desc)).strip()
                lines.append(f"### {i_title.strip()}\nLink: {i_link.strip()}\n{clean_desc[:500]}\n")
    elif "feed" in tag_lower:
        title = (root.findtext("{http://www.w3.org/2005/Atom}title") or root.findtext("title") or "").strip()
        entries = root.findall("{http://www.w3.org/2005/Atom}entry") or root.findall("entry")
        for entry in entries[:20]:
            e_title = (entry.findtext("{http://www.w3.org/2005/Atom}title") or entry.findtext("title") or "").strip()
            summary = (entry.findtext("{http://www.w3.org/2005/Atom}summary") or entry.findtext("summary") or entry.findtext("content") or "").strip()
            clean_sum = re.sub(r"<[^>]+>", " ", summary)
            clean_sum = re.sub(r"\s+", " ", html.unescape(clean_sum)).strip()
            lines.append(f"### {e_title}\n{clean_sum[:500]}\n")
    else:
        title = root.tag.split("}")[-1] if "}" in root.tag else root.tag
        for elem in root.iter():
            text = (elem.text or "").strip()
            if text and len(text) > 1 and elem != root:
                tag_name = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
                lines.append(f"- **{tag_name}**: {text}")

    content = "\n".join(lines).strip()
    return {
        "title": title or "XML-Dokument",
        "content": content[:max_chars],
    }


_YOUTUBE_SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})
_YOUTUBE_HOSTS = frozenset({
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
})


def _ist_erlaubter_youtube_caption_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").rstrip(".").lower()
        if parsed.scheme != "https" or not host:
            return False
        return (
            host in _YOUTUBE_HOSTS
            or host.endswith(".youtube.com")
            or host == "googlevideo.com"
            or host.endswith(".googlevideo.com")
        )
    except Exception:
        return False


def _extract_youtube_video_id(url: str) -> str | None:
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return None
        host = (parsed.hostname or "").rstrip(".").lower()
        if host in _YOUTUBE_SHORT_HOSTS:
            path = parsed.path.strip("/").split("/")[0]
            return path if path else None
        if host in _YOUTUBE_HOSTS:
            if parsed.path.startswith("/watch"):
                qs = urllib.parse.parse_qs(parsed.query)
                v = qs.get("v")
                return v[0] if v else None
            for prefix in ("/shorts/", "/embed/", "/v/", "/live/"):
                if parsed.path.startswith(prefix):
                    parts = parsed.path[len(prefix):].strip("/").split("/")
                    return parts[0] if parts and parts[0] else None
    except Exception:
        pass
    return None


def _format_seconds(seconds_val: str | int | float) -> str:
    try:
        sec = int(float(seconds_val))
        m, s = divmod(sec, 60)
        h, m = divmod(m, 60)
        if h > 0:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"
    except Exception:
        return str(seconds_val)


def _extract_youtube_content(url: str, max_chars: int = 8000) -> dict:
    """Extrahiert Titel, Metadaten, Beschreibung, Kapitel und Untertitel/Transkripte eines YouTube-Videos."""
    video_id = _extract_youtube_video_id(url)
    canonical_url = f"https://www.youtube.com/watch?v={video_id}" if video_id else url

    client = _http_client()
    title = ""
    author = ""
    duration_str = ""
    description = ""
    transcript_blocks: list[str] = []

    # 1. HTML der YouTube-Watch-Seite abrufen (mit SSRF-Pinning & Redirect-Sperre)
    try:
        resp = _get_mit_ssrf_pinning(
            client,
            canonical_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                "Accept-Language": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
            },
        )
        raw_html = resp.text if resp.status_code == 200 else ""
    except Exception as exc:
        logger.info("YouTube Watch-Seite nicht erreichbar url=%s error=%s", url, exc)
        raw_html = ""

    player_data: dict[str, Any] | None = None
    if raw_html:
        idx = raw_html.find("ytInitialPlayerResponse")
        if idx != -1:
            eq_idx = raw_html.find("=", idx)
            if eq_idx != -1:
                brace_idx = raw_html.find("{", eq_idx)
                if brace_idx != -1:
                    try:
                        player_data, _ = json.JSONDecoder().raw_decode(raw_html[brace_idx:])
                    except Exception:
                        player_data = None

    if isinstance(player_data, dict):
        details = player_data.get("videoDetails", {})
        title = str(details.get("title") or "").strip()
        author = str(details.get("author") or "").strip()
        length_sec = details.get("lengthSeconds")
        if length_sec:
            duration_str = _format_seconds(length_sec)
        description = str(details.get("shortDescription") or "").strip()

        # Untertitel / Captions auslesen
        captions_obj = player_data.get("captions", {}).get("playerCaptionsTracklistRenderer", {})
        caption_tracks = captions_obj.get("captionTracks", [])
        chosen_track = None
        for t in caption_tracks:
            lang = t.get("languageCode", "").lower()
            if lang in ("de", "de-de"):
                chosen_track = t
                break
        if not chosen_track:
            for t in caption_tracks:
                lang = t.get("languageCode", "").lower()
                if lang in ("en", "en-us", "en-gb"):
                    chosen_track = t
                    break
        if not chosen_track and caption_tracks:
            chosen_track = caption_tracks[0]

        if chosen_track and chosen_track.get("baseUrl") and _ist_erlaubter_youtube_caption_url(str(chosen_track["baseUrl"])):
            try:
                cap_resp = _get_mit_ssrf_pinning(
                    client,
                    str(chosen_track["baseUrl"]),
                    headers={"Accept": "text/xml,application/xml"},
                )
                if cap_resp.status_code == 200 and cap_resp.text:
                    import xml.etree.ElementTree as ET
                    parsed_captions = False
                    current_bucket_min = -1
                    bucket_text: list[str] = []

                    try:
                        root = ET.fromstring(cap_resp.text)
                        for elem in root.findall(".//text"):
                            start_str = elem.attrib.get("start", "0")
                            try:
                                start_float = float(start_str)
                            except Exception:
                                start_float = 0.0
                            minute = int(start_float // 60)
                            txt = "".join(elem.itertext())
                            clean_line = html.unescape(re.sub(r"\s+", " ", txt)).strip()
                            if not clean_line:
                                continue
                            if minute != current_bucket_min:
                                if bucket_text:
                                    transcript_blocks.append(f"[{_format_seconds(int(current_bucket_min * 60))}] {' '.join(bucket_text)}")
                                    bucket_text = []
                                current_bucket_min = minute
                            bucket_text.append(clean_line)
                        parsed_captions = True
                    except Exception:
                        parsed_captions = False

                    if not parsed_captions:
                        matches = re.finditer(
                            r"""<text\b[^>]*?\bstart=["'](?P<start>[^"']+)["'][^>]*>(?P<txt>.*?)</text>""",
                            cap_resp.text,
                            re.DOTALL | re.IGNORECASE,
                        )
                        current_bucket_min = -1
                        bucket_text = []
                        for m in matches:
                            try:
                                start_float = float(m.group("start"))
                            except Exception:
                                start_float = 0.0
                            minute = int(start_float // 60)
                            clean_line = html.unescape(re.sub(r"<[^>]+>", " ", m.group("txt")))
                            clean_line = re.sub(r"\s+", " ", clean_line).strip()
                            if not clean_line:
                                continue
                            if minute != current_bucket_min:
                                if bucket_text:
                                    transcript_blocks.append(f"[{_format_seconds(int(current_bucket_min * 60))}] {' '.join(bucket_text)}")
                                    bucket_text = []
                                current_bucket_min = minute
                            bucket_text.append(clean_line)

                    if bucket_text:
                        transcript_blocks.append(f"[{_format_seconds(int(current_bucket_min * 60))}] {' '.join(bucket_text)}")
            except Exception as cap_exc:
                logger.debug("YouTube Captions Abruf fehlgeschlagen: %s", cap_exc)

    # Fallback via oEmbed, falls Titel oder Autor noch fehlen
    if not title or not author:
        try:
            oembed_url = f"https://www.youtube.com/oembed?url={urllib.parse.quote(canonical_url)}&format=json"
            oembed_resp = _get_mit_ssrf_pinning(
                client,
                oembed_url,
                headers={"Accept": "application/json"},
            )
            if oembed_resp.status_code == 200:
                oe_data = oembed_resp.json()
                if not title:
                    title = oe_data.get("title", "")
                if not author:
                    author = oe_data.get("author_name", "")
        except Exception:
            pass

    if not title:
        title = f"YouTube Video ({video_id})" if video_id else "YouTube Video"

    sections: list[str] = [
        f"# [YouTube-Video & Transkript]: {title}",
        f"- **Kanal / Ersteller**: {author or 'Unbekannt'}",
    ]
    if duration_str:
        sections.append(f"- **Dauer**: {duration_str}")
    sections.append(f"- **Video-URL**: {canonical_url}\n")

    if description:
        sections.append("### Beschreibung & Kapitel:\n" + description.strip() + "\n")

    if transcript_blocks:
        sections.append("### Video-Transkript / Gesprochener Inhalt:\n" + "\n".join(transcript_blocks) + "\n")

    final_content = "\n".join(sections).strip()[:max_chars]

    return {
        "title": redact_sensitive_text(title)[:MAX_TITLE_CHARS],
        "url": canonical_url[:MAX_URL_CHARS],
        "content": redact_sensitive_text(final_content),
    }


def html_to_clean_text(html_content: str, max_len: int = 3000) -> str:
    """Extrahiert sauberen Text/Markdown aus HTML ohne Bloat, inklusive Tabellen und Listen."""
    if not html_content:
        return ""
    # 1. Definition-Lists in Markdown-Listen wandeln
    content = _convert_definition_lists(html_content)
    # 2. HTML-Tabellen in GitHub-Flavored-Markdown Tabellen wandeln
    content = _convert_tables_to_markdown(content)
    # 3. Skripte, Styles, Navigation etc. entfernen
    cleaned = re.sub(
        r"<(script|style|svg|noscript|header|footer|nav)[^>]*>.*?</\1>",
        " ",
        content,
        flags=re.DOTALL | re.IGNORECASE,
    )
    cleaned = re.sub(r"<(h[1-6]|p|div|li|tr|br)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n\s*\n+", "\n\n", cleaned)
    return cleaned.strip()[:max_len]


def _scrape_hole_antwort(
    client: httpx.Client,
    start_url: str,
    headers: dict[str, str],
) -> tuple[httpx.Response | None, str, str | None]:
    """Folgt bis zu 4 Redirects mit SSRF-Pinning vor jedem Hop."""
    current_url = start_url
    resp = None
    for _ in range(4):
        if not _is_safe_public_url(current_url):
            return None, current_url, "invalid_or_private_url"
        try:
            resp = _get_mit_ssrf_pinning(client, current_url, headers=headers)
        except ValueError:
            return None, current_url, "invalid_or_private_url"
        if getattr(resp, "is_redirect", False):
            location = resp.headers.get("location")
            if not location:
                break
            current_url = urllib.parse.urljoin(current_url, location)
            continue
        break
    if resp is None or getattr(resp, "is_redirect", False):
        return None, start_url, "redirect_loop"
    return resp, current_url, None


def scrape_url(url: str, max_chars: int = 3500, deep: bool = False) -> dict:
    """Liest eine URL direkt per HTTP ein und liefert bereinigten Inhalt.

    Unterstuetzt HTML-Tabellen (GitHub-Flavored-Markdown), Definitionslisten,
    JSON-LD Strukturdaten, XML/Feeds sowie YouTube-Videos samt Transkripten.
    Bei `deep=True` wird das Leselimit auf bis zu 25.000 Zeichen erweitert.
    """
    clean_url = str(url or "").strip()
    if not _is_safe_public_url(clean_url):
        return {"error": "invalid_or_private_url", "url": clean_url}

    effective_max = max(max_chars, 25000) if deep else max_chars

    # 1. YouTube-Erkennung
    if _extract_youtube_video_id(clean_url):
        return _extract_youtube_content(clean_url, max_chars=effective_max)

    try:
        client = _http_client()
        resp, current_url, fehler = _scrape_hole_antwort(client, clean_url, _SCRAPE_BROWSER_HEADERS)
        if fehler:
            return {"error": fehler, "url": current_url}
        # Seiten mit Bot-/Client-Policy (z. B. Wikimedia) lehnen generische Browser-UAs
        # mit 403 ab — genau ein zweiter Versuch mit transparentem Client-User-Agent.
        if resp is not None and resp.status_code == 403:
            retry_resp, retry_url, retry_fehler = _scrape_hole_antwort(
                client, clean_url, _SCRAPE_CLIENT_HEADERS
            )
            if retry_fehler:
                return {"error": retry_fehler, "url": retry_url}
            if retry_resp is not None:
                resp, current_url = retry_resp, retry_url

        if resp is None:
            return {"error": "redirect_loop", "url": clean_url}
        if resp.status_code >= 400:
            return {"error": f"http_status_{resp.status_code}", "url": current_url}

        content_type = (resp.headers.get("content-type") or "").lower()
        if content_type and not any(t in content_type for t in ("text/", "html", "xml", "json")):
            return {"error": "unsupported_content_type", "url": current_url}

        raw_text = resp.text
        max_download_len = 1_000_000 if deep else 500_000
        if len(raw_text) > max_download_len:
            raw_text = raw_text[:max_download_len]

        # 2. XML / Feed Erkennung
        if "xml" in content_type or raw_text.lstrip().startswith("<?xml"):
            parsed_xml = _parse_xml_content(raw_text, max_chars=effective_max)
            return {
                "title": redact_sensitive_text(parsed_xml["title"])[:MAX_TITLE_CHARS],
                "url": current_url[:MAX_URL_CHARS],
                "content": redact_sensitive_text(parsed_xml["content"]),
            }

        # 3. HTML-Verarbeitung: JSON-LD vorab sichern, Tabellen & Definition-Lists wandeln
        json_ld_header = _extract_json_ld_and_meta(raw_text)
        title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_text, re.IGNORECASE | re.DOTALL)
        title = html.unescape(title_m.group(1)).strip() if title_m else current_url

        clean_body = html_to_clean_text(raw_text, max_len=effective_max)
        full_content = (json_ld_header + clean_body).strip()[:effective_max]
        img = _extract_page_image(raw_text, current_url)

        result: dict[str, Any] = {
            "title": redact_sensitive_text(title)[:MAX_TITLE_CHARS],
            "url": current_url[:MAX_URL_CHARS],
            "content": redact_sensitive_text(full_content),
        }
        if img:
            _merke_bild_url(img)
            result["image"] = img
        return result
    except Exception as exc:
        logger.info("Scrape URL fehlgeschlagen url=%s error=%s", clean_url, exc)
        return {"error": str(exc), "url": clean_url}


def scrape_top_urls_parallel(
    urls: list[str],
    max_chars: int = 3500,
    limit: int = 8,
    deep: bool = False,
    timeout: float | None = 3.5,
) -> dict[str, str]:
    """Liest mehrere Webseiten parallel im Thread-Pool ein und liefert bereinigten Text."""
    gueltige_urls: list[str] = []
    gesehen: set[str] = set()
    for u in urls:
        if len(gueltige_urls) >= limit:
            break
        u_clean = str(u or "").strip()
        if u_clean and u_clean not in gesehen and _is_safe_public_url(u_clean):
            gesehen.add(u_clean)
            gueltige_urls.append(u_clean)

    if not gueltige_urls:
        return {}

    ergebnisse: dict[str, str] = {}
    executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=max(1, min(SCRAPE_MAX_WORKERS, limit, len(gueltige_urls)))
    )
    try:
        if deep:
            future_zu_url = {
                executor.submit(scrape_url, u, max_chars, deep=True): u
                for u in gueltige_urls
            }
        else:
            future_zu_url = {
                executor.submit(scrape_url, u, max_chars): u
                for u in gueltige_urls
            }
        try:
            for future in concurrent.futures.as_completed(future_zu_url, timeout=timeout):
                u = future_zu_url[future]
                try:
                    scraped = future.result()
                    if isinstance(scraped, dict) and "error" not in scraped:
                        text = (scraped.get("content") or "").strip()
                        if text:
                            ergebnisse[u] = text
                except Exception as exc:
                    logger.debug("Paralleles Scraping fehlgeschlagen url=%s: %s", u, exc)
        except concurrent.futures.TimeoutError:
            logger.debug(
                "Paralleles Scraping nach %.1fs abgekürzt (%d/%d Seiten)",
                timeout or 0.0,
                len(ergebnisse),
                len(gueltige_urls),
            )
    finally:
        # Hängende Fremdseiten dürfen die KI-Übersicht nicht blockieren.
        executor.shutdown(wait=False, cancel_futures=True)
    return ergebnisse


def _panel_api_key() -> str | None:
    from services.auth_service import AuthService
    from services.panel_settings_service import PanelSettingsService

    stored = PanelSettingsService.get(SETTINGS_KEY, "")
    if not stored:
        return None
    try:
        dec = AuthService.decrypt_secret(stored, aad=_AAD)
        return dec.strip() if dec and dec.strip() else None
    except Exception as exc:
        logger.warning("Websuch-Schluessel nicht lesbar error=%s", type(exc).__name__)
        return None


def _env_api_key() -> str | None:
    from config import settings

    return (
        (getattr(settings, "brave_search_api_key", "") or "").strip()
        or os.getenv("MSM_BRAVE_SEARCH_API_KEY", "").strip()
        or os.getenv("BRAVE_SEARCH_API_KEY", "").strip()
        or os.getenv("BRAVE_API_KEY", "").strip()
    ) or None


def api_key() -> str | None:
    """Liest den hinterlegten Brave-Schluessel (Panel-DB zuerst, ENV-Fallback)."""
    return _panel_api_key() or _env_api_key()


def ai_web_search_enabled() -> bool:
    """Darf Singra (die KI) das Werkzeug `web_search` über Maunting Search nutzen?"""
    from services.panel_settings_service import PanelSettingsService

    raw = (PanelSettingsService.get(AI_WEB_SEARCH_ENABLED_KEY, "true") or "true").strip().lower()
    return raw not in ("false", "0", "no", "off")


def store_ai_web_search_enabled(enabled: bool) -> None:
    """Schaltet die Websuche für Singra global ein oder aus."""
    from services.panel_settings_service import PanelSettingsService

    PanelSettingsService.set(AI_WEB_SEARCH_ENABLED_KEY, "true" if enabled else "false")


def external_apis_on_custom_searxng() -> bool:
    """Soll ein hinterlegter Brave-API-Schlüssel auch dann zusätzlich abgefragt
    werden, wenn eine fremde/externe SearXNG-URL eingetragen ist? Standard: False,
    damit bei fremder Instanz nicht ungewollt eigenes API-Guthaben verbraucht wird."""
    from services.panel_settings_service import PanelSettingsService

    raw = (PanelSettingsService.get(EXTERNAL_APIS_ON_CUSTOM_KEY, "false") or "false").strip().lower()
    return raw in ("true", "1", "yes", "on")


def store_external_apis_on_custom_searxng(enabled: bool) -> None:
    from services.panel_settings_service import PanelSettingsService

    PanelSettingsService.set(EXTERNAL_APIS_ON_CUSTOM_KEY, "true" if enabled else "false")


def _apis_aktiv_fuer_instanz(s_url: str | None = None) -> bool:
    """Entscheidet, ob der Panel-API-Key (Brave Search) bei dieser Suche aktiv ist.

    Bei lokalem Sidecar (oder wenn gar kein SearXNG läuft) ist er immer aktiv.
    Bei einer fremden SearXNG-Adresse kann die fremde Instanz mit dem Panel-Key
    nichts anfangen — deshalb wird er dort standardmäßig nicht verbraucht,
    außer der Betreiber schaltet `external_apis_on_custom_searxng` explizit ein.
    """
    eff = s_url or searxng_url()
    if not eff or eff == default_searxng_url():
        return True
    try:
        parsed = urllib.parse.urlparse(eff)
        if (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1"):
            return True
    except Exception:
        pass
    return external_apis_on_custom_searxng()


def is_sidecar_running(url: str | None = None, timeout: float = 0.2) -> bool:
    """Prueft, ob der SearXNG-Sidecar erreichbar ist (mit kurzem Caching)."""
    target = url or default_searxng_url()
    try:
        parsed = urllib.parse.urlparse(target)
        hostname = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if hostname.lower() not in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
            return True

        cache_key = f"{hostname}:{port}"
        now = time.monotonic()
        with _sidecar_cache_lock:
            cached = _sidecar_status_cache.get(cache_key)
            if cached and cached[0] > now:
                return cached[1]

        import socket

        running = False
        try:
            with socket.create_connection((hostname, port), timeout=timeout):
                running = True
        except OSError:
            running = False

        with _sidecar_cache_lock:
            _sidecar_status_cache[cache_key] = (now + 5.0, running)
        return running
    except Exception:
        return False


def _panel_searxng_url() -> str | None:
    from services.panel_settings_service import PanelSettingsService

    raw = PanelSettingsService.get(SEARXNG_SETTINGS_KEY, "")
    return str(raw).strip() or None


def _env_searxng_url() -> str | None:
    from config import settings

    return (
        (getattr(settings, "searxng_url", "") or "").strip()
        or os.getenv("MSM_SEARXNG_URL", "").strip()
        or os.getenv("SEARXNG_URL", "").strip()
    ) or None


def custom_searxng_url() -> str | None:
    """Liest die explizit in der Panel-DB gespeicherte benutzerdefinierte URL."""
    return _panel_searxng_url()


def default_searxng_url() -> str:
    """Liest die Standard-URL fuer den Sidecar (Env/Config-Default oder 127.0.0.1:8888)."""
    return _env_searxng_url() or DEFAULT_SEARXNG_URL


def is_default_searxng() -> bool:
    """True, wenn kein benutzerdefinierter Override in den Panel-Einstellungen aktiv ist."""
    custom = _panel_searxng_url()
    return custom is None or custom == default_searxng_url()


def searxng_url() -> str | None:
    """Liest die effektive SearXNG URL (Panel-DB zuerst, ENV-Fallback, dann Default-Sidecar)."""
    custom = _panel_searxng_url()
    if custom:
        return custom

    from config import settings

    configured = (
        (getattr(settings, "searxng_url", "") or "").strip()
        or os.getenv("MSM_SEARXNG_URL", "").strip()
        or os.getenv("SEARXNG_URL", "").strip()
    )
    if configured and configured != DEFAULT_SEARXNG_URL:
        return configured

    if is_sidecar_running(DEFAULT_SEARXNG_URL):
        return DEFAULT_SEARXNG_URL

    if os.getenv("MSM_SEARXNG_URL", "").strip() == DEFAULT_SEARXNG_URL:
        return DEFAULT_SEARXNG_URL

    return None


def store_api_key(plaintext: str) -> None:
    """Legt den Schluessel verschluesselt ab. Leerer Wert entfernt ihn."""
    from services.auth_service import AuthService
    from services.panel_settings_service import PanelSettingsService

    value = (plaintext or "").strip()
    if not value:
        PanelSettingsService.set(SETTINGS_KEY, "")
        return
    PanelSettingsService.set(SETTINGS_KEY, AuthService.encrypt_secret(value, aad=_AAD))


def store_searxng_url(url: str) -> None:
    """Speichert oder entfernt die konfigurierte SearXNG-Endpunkt-URL."""
    from services.panel_settings_service import PanelSettingsService

    clean = (url or "").strip()
    PanelSettingsService.set(SEARXNG_SETTINGS_KEY, clean)


def is_search_engine_configured() -> bool:
    """Ist Maunting Search überhaupt einsatzbereit (SearXNG oder Brave Search API)?"""
    try:
        return (
            api_key() is not None
            or searxng_url() is not None
        )
    except Exception as exc:
        logger.warning("Suchmaschinen-Konfiguration nicht lesbar error=%s", type(exc).__name__)
        return False


def is_configured() -> bool:
    """Ist die Websuche für Singra (KI) aktiviert und eine Suchquelle vorhanden?"""
    try:
        if not ai_web_search_enabled():
            return False
        return (
            api_key() is not None
            or searxng_url() is not None
        )
    except Exception as exc:
        logger.warning("Websuch-Konfiguration nicht lesbar error=%s", type(exc).__name__)
        return False


def _bild_allow_redis_key(clean_url: str) -> str:
    return f"msm:suchbild:allow:{hashlib.sha256(clean_url.encode('utf-8')).hexdigest()}"


def _bild_data_redis_key(clean_url: str) -> str:
    return f"msm:suchbild:data:{hashlib.sha256(clean_url.encode('utf-8')).hexdigest()}"


_ERLAUBTE_BILD_MIMES = frozenset((*_BILD_TYPEN.keys(), "image/avif"))


def _cache_such_bild_lokal(clean_url: str, data: bytes, media_type: str) -> None:
    with _bild_lock:
        _bild_daten_cache[clean_url] = (time.monotonic() + 900.0, data, media_type)
        if len(_bild_daten_cache) > _BILD_CACHE_MAX:
            aelteste = sorted(_bild_daten_cache.items(), key=lambda kv: kv[1][0])[:16]
            for k, _ in aelteste:
                _bild_daten_cache.pop(k, None)


def _hole_such_bild_aus_redis(clean_url: str) -> tuple[bytes, str] | None:
    client = _redis_bild_client()
    if client is None:
        return None
    try:
        raw = client.get(_bild_data_redis_key(clean_url))
        if not isinstance(raw, str) or not raw:
            return None
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return None
        mime = parsed.get("mime")
        b64 = parsed.get("b64")
        if mime not in _ERLAUBTE_BILD_MIMES or not isinstance(b64, str) or not b64:
            return None
        data = base64.b64decode(b64, validate=True)
        if not data or len(data) > _BILD_MAX_BYTES:
            return None
        return data, mime
    except Exception:
        return None


def _schreibe_such_bild_nach_redis(clean_url: str, data: bytes, media_type: str) -> None:
    if len(data) > _BILD_MAX_BYTES or media_type not in _ERLAUBTE_BILD_MIMES:
        return
    client = _redis_bild_client()
    if client is None:
        return
    try:
        payload = json.dumps(
            {"mime": media_type, "b64": base64.b64encode(data).decode("ascii")},
            separators=(",", ":"),
        )
        client.setex(_bild_data_redis_key(clean_url), 900, payload)
    except Exception:
        pass


def _merke_bild_url_lokal(clean_url: str) -> None:
    jetzt = time.monotonic()
    with _bild_lock:
        _bild_urls[clean_url] = (jetzt + 900.0, clean_url)
        if len(_bild_urls) > 256:
            aelteste = sorted(_bild_urls.items(), key=lambda kv: kv[1][0])[:64]
            for k, _ in aelteste:
                _bild_urls.pop(k, None)


def _redis_bild_client():
    """Liefert bei aktivem Redis-Backplane den Sync-Client für gemeinsame Bildfreigaben."""
    try:
        from services import redis_backplane

        return redis_backplane.get_sync_redis()
    except Exception:
        return None


def _merke_bild_url(url: str) -> None:
    clean = (url or "").strip()
    if not clean or not _ist_oeffentliche_anzeige_url(clean):
        return
    _merke_bild_url_lokal(clean)
    client = _redis_bild_client()
    if client is not None:
        try:
            client.setex(_bild_allow_redis_key(clean), 900, "1")
        except Exception:
            pass


def _such_bild_vorwaermen(url: str) -> None:
    """Lädt freigegebene Wikipedia-/Infobox-Bilder asynchron in den Proxy-Cache vor."""
    clean = (url or "").strip()
    if not clean or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    jetzt = time.monotonic()
    with _bild_lock:
        cached = _bild_daten_cache.get(clean)
        if (cached and cached[0] > jetzt) or clean in _bild_inflight:
            return
    if not _vorwaerm_sem.acquire(blocking=False):
        return

    def _lauf() -> None:
        try:
            hole_such_bild(clean)
        finally:
            _vorwaerm_sem.release()

    threading.Thread(target=_lauf, name="suchbild-vorwaerm", daemon=True).start()


def hole_such_bild(url: str, *, require_allowlist: bool = True) -> tuple[bytes, str] | None:
    """Lädt ein Bild über den Server-Proxy; standardmäßig nur nach Such-/Panel-Freigabe."""
    clean = (url or "").strip()
    if not clean or len(clean) > MAX_URL_CHARS or not _is_safe_public_url(clean):
        return None
    jetzt = time.monotonic()
    wartender: threading.Event | None = None
    eigener_event: threading.Event | None = None
    if require_allowlist:
        with _bild_lock:
            erlaubt = _bild_urls.get(clean)
        lokal_erlaubt = bool(erlaubt and erlaubt[0] > jetzt)
        if not lokal_erlaubt:
            redis_erlaubt = False
            client = _redis_bild_client()
            if client is not None:
                try:
                    redis_erlaubt = bool(client.exists(_bild_allow_redis_key(clean)))
                except Exception:
                    redis_erlaubt = False
            if not redis_erlaubt:
                return None
            _merke_bild_url_lokal(clean)

    with _bild_lock:
        cached = _bild_daten_cache.get(clean)
        if cached and cached[0] > jetzt:
            return cached[1], cached[2]

    redis_treffer = _hole_such_bild_aus_redis(clean)
    if redis_treffer is not None:
        _cache_such_bild_lokal(clean, redis_treffer[0], redis_treffer[1])
        return redis_treffer

    with _bild_lock:
        cached = _bild_daten_cache.get(clean)
        if cached and cached[0] > time.monotonic():
            return cached[1], cached[2]
        wartender = _bild_inflight.get(clean)
        if wartender is None:
            eigener_event = threading.Event()
            _bild_inflight[clean] = eigener_event

    if wartender is not None:
        wartender.wait(timeout=8.0)
        jetzt_danach = time.monotonic()
        with _bild_lock:
            cached = _bild_daten_cache.get(clean)
            if cached and cached[0] > jetzt_danach:
                return cached[1], cached[2]
        return None

    try:
        client = _http_client()
        current_url = clean
        resp = None
        for _ in range(4):
            if not _is_safe_public_url(current_url):
                return None
            resp = _get_mit_ssrf_pinning(
                client,
                current_url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Accept": "image/webp,image/png,image/jpeg,image/avif,image/*;q=0.8",
                },
            )
            if getattr(resp, "is_redirect", False):
                location = resp.headers.get("location")
                if not location:
                    break
                current_url = urllib.parse.urljoin(current_url, location)
                continue
            break
        if resp is None or resp.status_code != 200 or len(resp.content) > _BILD_MAX_BYTES:
            return None
        data = resp.content
        media_type = None
        for mime, magic in _BILD_TYPEN.items():
            if data.startswith(magic):
                media_type = mime
                break
        if not media_type and len(data) >= 12 and data[4:8] == b"ftyp":
            box_size = int.from_bytes(data[0:4], "big")
            effective_size = len(data) if box_size == 0 else box_size
            if effective_size >= 12:
                box_end = min(len(data), effective_size, 128)
                major_brand = data[8:12]
                compatible_brands = (
                    data[pos : pos + 4] for pos in range(16, box_end - 3, 4)
                )
                if major_brand in (b"avif", b"avis") or any(
                    brand in (b"avif", b"avis") for brand in compatible_brands
                ):
                    media_type = "image/avif"
        if not media_type:
            return None
        _cache_such_bild_lokal(clean, data, media_type)
        _schreibe_such_bild_nach_redis(clean, data, media_type)
        return data, media_type
    except Exception:
        return None
    finally:
        with _bild_lock:
            _bild_inflight.pop(clean, None)
        if eigener_event is not None:
            eigener_event.set()


def _infobox_titel(box: dict, id_url: str) -> str:
    """Der Titel einer SearXNG-Infobox.

    SearXNG nennt im Feld ``infobox`` nur die Herkunft („wikipedia“), keinen
    Titel. Der Artikelname steckt stattdessen in der Adresse des Eintrags —
    ``…/wiki/Grand_Theft_Auto_VI`` wird zu „Grand Theft Auto VI“.
    """
    if id_url:
        slug = urllib.parse.unquote(id_url.rstrip("/").split("/")[-1]).replace("_", " ").strip()
        worte = slug.split()
        if 1 <= len(worte) <= 8 and len(slug) >= 2:
            return slug[:MAX_TITLE_CHARS]
    urls = box.get("urls")
    if isinstance(urls, list):
        for eintrag in urls:
            if not isinstance(eintrag, dict):
                continue
            name = redact_sensitive_text(str(eintrag.get("title") or "")).strip()
            if name:
                return name[:MAX_TITLE_CHARS]
    return ""


def _parse_infobox(raw_boxes: object) -> dict | None:
    if not isinstance(raw_boxes, list) or not raw_boxes:
        return None
    for box in raw_boxes:
        if not isinstance(box, dict):
            continue
        inhalt = redact_sensitive_text(str(box.get("content") or "")).strip()[:1200]
        id_url = str(box.get("id") or "").strip()
        if id_url and (len(id_url) > MAX_URL_CHARS or not _ist_oeffentliche_anzeige_url(id_url)):
            id_url = ""
        if not inhalt and not id_url:
            continue
        titel = _infobox_titel(box, id_url)
        bild = str(box.get("img_src") or "").strip()
        sicheres_bild = bild if (bild and len(bild) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(bild)) else None
        if sicheres_bild:
            _merke_bild_url(sicheres_bild)
            _such_bild_vorwaermen(sicheres_bild)
        attribute = []
        raw_attrs = box.get("attributes")
        if isinstance(raw_attrs, list):
            for attr in raw_attrs[:10]:
                if not isinstance(attr, dict):
                    continue
                lbl = redact_sensitive_text(str(attr.get("label") or "")).strip()[:80]
                val = redact_sensitive_text(str(attr.get("value") or "")).strip()[:200]
                if lbl and val:
                    attribute.append({"label": lbl, "value": val})
        urls = []
        raw_urls = box.get("urls")
        if isinstance(raw_urls, list):
            for u_obj in raw_urls[:6]:
                if not isinstance(u_obj, dict):
                    continue
                u_str = str(u_obj.get("url") or "").strip()
                u_lbl = redact_sensitive_text(str(u_obj.get("title") or "")).strip()[:80]
                if u_str and len(u_str) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(u_str):
                    urls.append({"title": u_lbl or u_str, "url": u_str})
        if id_url:
            host = (urllib.parse.urlsplit(id_url).hostname or "").replace("www.", "")
            name = "Wikipedia" if "wikipedia.org" in host else host
            if not any(u["url"] == id_url for u in urls):
                urls.insert(0, {"title": name, "url": id_url})
            else:
                urls[0] = {"title": name, "url": id_url}
        return {
            "titel": titel,
            "inhalt": inhalt,
            **({"bild": sicheres_bild} if sicheres_bild else {}),
            "attribute": attribute,
            "urls": urls,
        }
    return None


def _parse_answers(raw_answers: object) -> list[str]:
    """Liest Direktantworten (`answers`) aus SearXNG (Rechner, Einheiten, Hashes usw.)."""
    if not isinstance(raw_answers, list) or not raw_answers:
        return []
    antworten: list[str] = []
    for eintrag in raw_answers[:4]:
        if isinstance(eintrag, str):
            text = redact_sensitive_text(eintrag).strip()
        elif isinstance(eintrag, dict):
            text = redact_sensitive_text(str(eintrag.get("answer") or eintrag.get("content") or "")).strip()
        else:
            continue
        if text and text not in antworten:
            antworten.append(text[:600])
    return antworten


def extrahiere_wissens_begriff(query: str) -> str:
    """Bereinigt eine Suchanfrage rein strukturell (ohne starre Wort- oder Regex-Listen).

    Nimmt bei mehreren Fragezeichen den ersten Satzteil und entfernt lediglich
    äußere Satzzeichen sowie Anführungszeichen.
    """
    roh = (query or "").strip()
    if not roh:
        return ""
    text = re.sub(r"[?!.;,]+$", "", roh).strip()
    if "?" in text:
        erster_teil = text.split("?", 1)[0].strip()
        if len(erster_teil) >= 2:
            text = erster_teil
    kandidat = re.sub(r"\s+", " ", text).strip(" \"'„“”‚‘?!.,;:")
    return kandidat if len(kandidat) >= 2 else text


def _wiki_markup_sauber(wert: str) -> str:
    """Wikitext-Auszeichnung zu lesbarem Text; was bleibt, ist geprüfter Text."""
    text = re.sub(r"<ref[^>/]*/>", "", wert)
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    text = re.sub(r"\[\[[^\]|]*\|([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[\[([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[(?:https?)://\S+\s+([^\]]*)\]", r"\1", text)
    text = re.sub(r"\[((?:https?)://\S+)\]", r"\1", text)
    text = re.sub(r"'''|''", "", text)
    text = text.replace("&nbsp;", " ").replace("<br>", " ").replace("<br />", " ")
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", text).strip(" ,;")


def _wiki_wert_ende(block: str, start: int) -> int:
    """Bis zum nächsten Feldzeichen auf oberster Klammer-Ebene."""
    tiefe = 0
    i = start
    while i < len(block):
        if block.startswith("{{", i) or block.startswith("[[", i):
            tiefe += 1
            i += 2
            continue
        if block.startswith("}}", i) or block.startswith("]]", i):
            if tiefe == 0:
                return i
            tiefe -= 1
            i += 2
            continue
        if block[i] == "|" and tiefe == 0:
            return i
        i += 1
    return len(block)


_INFOBOX_IGNORIEREN = frozenset({
    "bild", "image", "logo", "foto", "photo", "bildgröße", "bildgroesse", "bildbreite",
    "bildhöhe", "bildhoehe", "bildbeschreibung", "caption", "alt", "width", "size",
    "wappen", "flagge", "karte", "map", "poskarte", "signatur", "unterschrift",
})


def _wiki_infobox_felder(wikitext: str) -> list[dict]:
    """Eckdaten aus der Infobox-Vorlage einer Wikipedia-Seite.

    Absichtlich konservativ: nur Felder, deren Wert ohne verschachtelte Vorlage
    lesbar ist, kommen durch. Höchstens zehn Felder, damit die Kachel nicht wächst.
    """
    text = wikitext or ""
    # Unterstützt sowohl `{{Infobox ...` als auch `{{Chemische Elemente` / `{{Taxobox`
    anfang = -1
    for muster in ("{{infobox", "{{chemobox", "{{elementbox", "{{taxobox", "{{unternehmen"):
        pos = text.lower().find(muster)
        if pos >= 0 and (anfang < 0 or pos < anfang):
            anfang = pos
    if anfang < 0:
        return []
    tiefe = 0
    i = anfang
    ende = len(text)
    while i < len(text):
        if text.startswith("{{", i):
            tiefe += 1
            i += 2
            continue
        if text.startswith("}}", i):
            tiefe -= 1
            i += 2
            if tiefe == 0:
                ende = i
                break
            continue
        i += 1
    block = text[anfang:ende]
    felder: list[dict] = []
    for treffer in re.finditer(r"\n\s*\|\s*([^=|{}\[\]]{2,60}?)\s*=\s*", block):
        name = _wiki_markup_sauber(treffer.group(1))
        if not name or name.casefold() in _INFOBOX_IGNORIEREN or len(felder) >= 10:
            continue
        wert_roh = block[treffer.end() : _wiki_wert_ende(block, treffer.end())]
        if "{{" in wert_roh:
            continue
        wert = _wiki_markup_sauber(wert_roh)
        if not wert or len(wert) > 200:
            continue
        felder.append({"label": name[:80], "value": wert})
    return felder


_WIKI_LINK_NAMENSRAUM = re.compile(
    r"^(?:datei|file|bild|image|kategorie|category|wikipedia|hilfe|help|"
    r"vorlage|template|portal|diskussion|talk|spezial|special|benutzer|user|"
    r"modul|module|mediawiki|[a-z]{2,3}):",
    re.IGNORECASE,
)


def _wiki_verwandte_themen(wikitext: str, titel: str) -> list[str]:
    """Echte verwandte Wikipedia-Artikel aus Infobox und Einleitung, ohne Erfindung."""
    abschnitt = (wikitext or "")[:4000]
    eigen = _wiki_normalisiere(titel)
    gesehen: set[str] = set()
    ergebnis: list[str] = []
    for treffer in re.finditer(r"\[\[([^\]|#\n]+)(?:\|[^\]]*)?\]\]", abschnitt):
        ziel = treffer.group(1).strip()
        if not ziel or _WIKI_LINK_NAMENSRAUM.match(ziel) or len(ziel) < 3 or len(ziel) > 60:
            continue
        if ziel.isdigit():
            continue
        norm = _wiki_normalisiere(ziel)
        if not norm or norm == eigen or norm in gesehen:
            continue
        gesehen.add(norm)
        ergebnis.append(redact_sensitive_text(ziel))
        if len(ergebnis) >= 4:
            break
    return ergebnis


def _wiki_wikitext(lang: str, page_title: str) -> str:
    """Der Wikitext der Seite, höchstens eine Anfrage und nur für die Infobox."""
    try:
        resp = _http_client().get(
            f"https://{lang}.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "revisions",
                "titles": page_title,
                "rvslots": "main",
                "rvprop": "content",
                "format": "json",
            },
            headers={
                "User-Agent": "MauntingSearch/1.0 (https://mauntingstudios.com; privacy-proxy)",
                "Accept": "application/json",
            },
        )
        if resp.status_code != 200:
            return ""
        daten = resp.json()
        pages = daten.get("query", {}).get("pages", {}) if isinstance(daten, dict) else {}
        if not isinstance(pages, dict):
            return ""
        for seite in pages.values():
            if not isinstance(seite, dict):
                continue
            revisionen = seite.get("revisions")
            if isinstance(revisionen, list) and revisionen and isinstance(revisionen[0], dict):
                slots = revisionen[0].get("slots")
                if isinstance(slots, dict) and isinstance(slots.get("main"), dict):
                    text = str(slots["main"].get("*") or "")
                    return text[:_WIKITEXT_MAX]
        return ""
    except Exception:
        return ""


_RÖMISCHE_ZAHLEN = {
    "i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8,
    "ix": 9, "x": 10, "xi": 11, "xii": 12, "xiii": 13, "xiv": 14, "xv": 15,
    "xvi": 16, "xvii": 17, "xviii": 18, "xix": 19, "xx": 20,
}


def _wiki_normalisiere(text: str) -> str:
    """Vergleichsform eines Begriffs; Schreibweise und Satzzeichen fallen weg."""
    wert = unicodedata.normalize("NFKC", text or "").casefold()
    wert = re.sub(r"[^\w\s]+", " ", wert, flags=re.UNICODE)
    return re.sub(r"\s+", " ", wert).strip()


def _wiki_tokens(text: str) -> list[str]:
    return [t for t in _wiki_normalisiere(text).split(" ") if t]


def _wiki_zahl(token: str) -> int | None:
    wert = (token or "").strip().casefold()
    if wert.isdigit():
        return int(wert)
    return _RÖMISCHE_ZAHLEN.get(wert)


def _wiki_wort_passt(begriff: str, titel_wort: str) -> bool:
    if begriff == titel_wort:
        return True
    b_zahl, t_zahl = _wiki_zahl(begriff), _wiki_zahl(titel_wort)
    if b_zahl is not None and b_zahl == t_zahl:
        return True
    if len(begriff) >= 4 and titel_wort.startswith(begriff):
        return True
    if len(titel_wort) >= 4 and begriff.startswith(titel_wort):
        return True
    return False


def _wiki_akronym_ende(anfang: str, titel_tokens: list[str], start: int) -> int | None:
    """Endindex einer Wortgruppe, deren Anfangsbuchstaben das Kürzel ergeben."""
    if not (2 <= len(anfang) <= 10) or not anfang.isalpha():
        return None
    gesammelt = ""
    for i in range(start, min(len(titel_tokens), start + 8)):
        wort = titel_tokens[i]
        if not wort:
            continue
        gesammelt += wort[0]
        if gesammelt == anfang:
            return i + 1
        if not anfang.startswith(gesammelt):
            return None
    return None


def _wiki_klammer(text: str) -> str:
    treffer = re.search(r"\(([^()]{1,60})\)\s*$", text or "")
    return treffer.group(1) if treffer else ""


def _titel_in_frage_spanne(q: list[str], start_qi: int, t: list[str]) -> int | None:
    """Prüft, ob alle Tokens von `t` geschlossen ab `start_qi` in `q` passen; liefert Endindex."""
    titel_hat_zahl = any(_wiki_zahl(tok) is not None for tok in t)

    def _ist_gesperrte_nachbarzahl(token: str) -> bool:
        zahl = _wiki_zahl(token)
        if zahl is None:
            return False
        if len(t) <= 1:
            return True
        # Kleine Teil-/Versionsnummern (z. B. „GTA 6“, „PlayStation 5“) schließen
        # den Basisartikel ohne Zahl aus; 4-stellige Jahreszahlen bleiben erlaubt.
        return zahl < 1000

    def _schritt(qi: int, ti: int) -> int | None:
        if ti == len(t):
            if not titel_hat_zahl:
                if qi < len(q) and _ist_gesperrte_nachbarzahl(q[qi]):
                    return None
                if start_qi > 0 and _ist_gesperrte_nachbarzahl(q[start_qi - 1]):
                    return None
            return qi
        if qi >= len(q):
            return None
        bestes_ende: int | None = None
        kandidaten_enden: list[int | None] = []
        if _wiki_wort_passt(q[qi], t[ti]):
            kandidaten_enden.append(_schritt(qi + 1, ti + 1))
        ende_t = _wiki_akronym_ende(q[qi], t, ti)
        if ende_t is not None:
            kandidaten_enden.append(_schritt(qi + 1, ende_t))
        ende_q = _wiki_akronym_ende(t[ti], q, qi)
        if ende_q is not None:
            kandidaten_enden.append(_schritt(ende_q, ti + 1))
        for ende in kandidaten_enden:
            if ende is not None and (bestes_ende is None or ende > bestes_ende):
                bestes_ende = ende
        return bestes_ende

    return _schritt(start_qi, 0)


def _wiki_match_guete(begriff: str, titel: str) -> float:
    """Bewertet, ob der Artikel die Anfrage (oder die geschlossene Entität einer Satzfrage) trägt."""
    klammer = _wiki_klammer(titel)
    if klammer:
        q_menge = set(_wiki_tokens(begriff))
        for wort in _wiki_tokens(klammer):
            if wort not in q_menge and not any(_wiki_wort_passt(wort, q) for q in q_menge):
                return 0.0
    q = _wiki_tokens(begriff)
    t = _wiki_tokens(titel)
    if not q or not t:
        return 0.0

    if len(t) <= len(q) + 2:
        def passen(qi: int, ti: int, extras: int) -> bool:
            if qi == len(q):
                return True
            if ti >= len(t):
                return False
            if _wiki_wort_passt(q[qi], t[ti]) and passen(qi + 1, ti + 1, extras):
                return True
            ende = _wiki_akronym_ende(q[qi], t, ti)
            if ende is not None and passen(qi + 1, ende, extras):
                return True
            return extras > 0 and passen(qi, ti + 1, extras - 1)

        if passen(0, 0, 2):
            return 0.85

    # Sprachneutrale Entitätserkennung in Satzfragen (ohne gepflegte Wortlisten):
    # „Wann kommt GTA 6?“ / „Wie koche ich Gulasch?“ -> „Grand Theft Auto VI“ / „Gulasch“.
    if len(q) > 1:
        if len(t) == 1 and _wiki_zahl(t[0]) is not None:
            return 0.0
        roh_tokens = re.findall(r"\w+", unicodedata.normalize("NFKC", begriff or ""), flags=re.UNICODE)
        gross_tokens = {
            _wiki_normalisiere(rt)
            for rt in roh_tokens
            if len(rt) >= 2 and rt.isupper() and any(ch.isalpha() for ch in rt)
        }
        bester_wert = 0.0
        for start_qi in range(len(q)):
            if len(t) == 1:
                ist_gross = q[start_qi] in gross_tokens
                if len(t[0]) < 4 and not ist_gross:
                    continue
                if len(q) >= 3 and start_qi == 0 and len(t[0]) <= 5 and not ist_gross:
                    continue
            ende_qi = _titel_in_frage_spanne(q, start_qi, t)
            if ende_qi is not None:
                span_len = ende_qi - start_qi
                abdeckung = span_len / len(q)
                if len(t) >= 2 or span_len >= 2:
                    wert = 0.78 + min(0.06, 0.06 * abdeckung)
                else:
                    wert = 0.75 + min(0.025, len(t[0]) / 300.0)
                if wert > bester_wert:
                    bester_wert = wert
        return bester_wert

    return 0.0


def _wiki_titel_passt(begriff: str, titel: str) -> bool:
    """Jedes Wort der Anfrage (oder die geschlossene Entität innerhalb einer Satzfrage) trägt den Titel."""
    return _wiki_match_guete(begriff, titel) > 0.0


def _wiki_relevanz(begriff: str, titel: str, beschreibung: str = "", weiterleitung_von: str = "") -> float:
    """Wie sicher der Artikel zur Anfrage gehört: 0 bis 1, Schwelle `_WIKI_RELEVANZ_MIN`."""
    b = _wiki_normalisiere(begriff)
    t = _wiki_normalisiere(titel)
    if not b or not t:
        return 0.0
    if b == t:
        return 1.0
    if weiterleitung_von and _wiki_normalisiere(weiterleitung_von) == b:
        return 0.95
    basis = _wiki_match_guete(begriff, titel)
    if weiterleitung_von and len(_wiki_tokens(weiterleitung_von)) >= 2:
        klammer = _wiki_klammer(titel)
        klammer_ok = True
        if klammer:
            q_menge = set(_wiki_tokens(begriff))
            klammer_ok = all(
                wort in q_menge or any(_wiki_wort_passt(wort, q_tok) for q_tok in q_menge)
                for wort in _wiki_tokens(klammer)
            )
        if klammer_ok:
            basis = max(basis, _wiki_match_guete(begriff, weiterleitung_von))
    if basis <= 0.0:
        return 0.0
    wert = basis
    besch = _wiki_normalisiere(beschreibung)
    if besch:
        b_tokens = _wiki_tokens(begriff)
        besch_tokens = set(_wiki_tokens(beschreibung))
        if b in besch or (b_tokens and all(tok in besch_tokens for tok in b_tokens)):
            wert += 0.08
    return min(wert, 0.92)


def _wiki_pages(daten: object) -> list[dict]:
    if not isinstance(daten, dict):
        return []
    query = daten.get("query")
    pages = query.get("pages") if isinstance(query, dict) else None
    if isinstance(pages, list):
        return [p for p in pages if isinstance(p, dict)]
    if isinstance(pages, dict):
        return [p for p in pages.values() if isinstance(p, dict)]
    return []


def _wiki_titel_pruefen(lang: str, begriff: str) -> tuple[str, bool, str] | None:
    """Direkter Titeltreffer samt Weiterleitung; `None`, wenn es die Seite nicht gibt."""
    antwort = _http_client().get(
        f"https://{lang}.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "titles": begriff,
            "redirects": "1",
            "prop": "pageprops",
            "ppprop": "disambiguation",
            "format": "json",
            "formatversion": "2",
        },
        headers=_WIKI_HEADERS,
    )
    if antwort.status_code != 200:
        return None
    daten = antwort.json()
    pages = _wiki_pages(daten)
    if not pages:
        return None
    seite = pages[0]
    if seite.get("missing"):
        return None
    titel = str(seite.get("title") or "").strip()
    if not titel:
        return None
    props = seite.get("pageprops") if isinstance(seite.get("pageprops"), dict) else {}
    weiterleitung = ""
    query = daten.get("query") if isinstance(daten, dict) else None
    redirects = query.get("redirects") if isinstance(query, dict) else None
    ziel = _wiki_normalisiere(begriff)
    for eintrag in redirects if isinstance(redirects, list) else []:
        if not isinstance(eintrag, dict):
            continue
        von = str(eintrag.get("from") or "").strip()
        if von and _wiki_normalisiere(von) == ziel:
            weiterleitung = von
            break
    return titel, "disambiguation" in props, weiterleitung


def _wiki_spannen_pruefen(lang: str, begriff: str) -> list[dict]:
    """Prüft zusammenhängende Mehrwort-Spannen einer längeren Anfrage per Batch-Request."""
    worte = [
        t.strip("?!.,;:\"„“”‚‘()[]")
        for t in (begriff or "").split()
    ]
    worte = [w for w in worte if w]
    if len(worte) < 3:
        return []
    spannen: list[str] = []
    gesehen: set[str] = set()
    max_len = min(len(worte) - 1, 5)
    for laenge in range(max_len, 1, -1):
        for i in range(len(worte) - laenge + 1):
            span = " ".join(worte[i : i + laenge])
            key = span.casefold()
            if key not in gesehen:
                gesehen.add(key)
                spannen.append(span)
                if len(spannen) >= 25:
                    break
        if len(spannen) >= 25:
            break
    if not spannen:
        return []

    antwort = _http_client().get(
        f"https://{lang}.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "titles": "|".join(spannen),
            "redirects": "1",
            "prop": "pageprops|description",
            "ppprop": "disambiguation",
            "format": "json",
            "formatversion": "2",
        },
        headers=_WIKI_HEADERS,
    )
    if antwort.status_code != 200:
        return []
    daten = antwort.json()
    query = daten.get("query") if isinstance(daten, dict) else None
    norm_map = {
        str(e.get("from")): str(e.get("to"))
        for e in (query.get("normalized") if isinstance(query, dict) else []) or []
        if isinstance(e, dict) and e.get("from") and e.get("to")
    }
    redir_map = {
        str(e.get("from")): str(e.get("to"))
        for e in (query.get("redirects") if isinstance(query, dict) else []) or []
        if isinstance(e, dict) and e.get("from") and e.get("to")
    }
    weiterleitungen_zu: dict[str, list[str]] = {}
    for span in spannen:
        cur = norm_map.get(span, span)
        hat_redirect = False
        for _ in range(4):
            if cur in redir_map:
                cur = redir_map[cur]
                hat_redirect = True
            else:
                break
        if hat_redirect:
            weiterleitungen_zu.setdefault(cur, []).append(span)

    treffer: list[dict] = []
    for seite in _wiki_pages(daten):
        if seite.get("missing"):
            continue
        titel = str(seite.get("title") or "").strip()
        if not titel:
            continue
        props = seite.get("pageprops") if isinstance(seite.get("pageprops"), dict) else {}
        if "disambiguation" in props:
            continue
        treffer.append(
            {
                "titel": titel,
                "beschreibung": str(seite.get("description") or "").strip(),
                "weiterleitungen": weiterleitungen_zu.get(titel, []),
            }
        )
    return treffer


def _wiki_kandidaten(lang: str, begriff: str) -> list[dict]:
    antwort = _http_client().get(
        f"https://{lang}.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "generator": "search",
            "gsrsearch": begriff,
            "gsrlimit": _WIKI_KANDIDATEN_MAX,
            "gsrnamespace": 0,
            "prop": "pageprops|description",
            "ppprop": "disambiguation",
            "format": "json",
            "formatversion": "2",
        },
        headers=_WIKI_HEADERS,
    )
    if antwort.status_code != 200:
        return []
    ergebnis: list[dict] = []
    for seite in _wiki_pages(antwort.json()):
        titel = str(seite.get("title") or "").strip()
        if not titel:
            continue
        props = seite.get("pageprops") if isinstance(seite.get("pageprops"), dict) else {}
        ergebnis.append(
            {
                "titel": titel,
                "beschreibung": str(seite.get("description") or "").strip(),
                "begriffsklaerung": "disambiguation" in props,
            }
        )
    return ergebnis


def _wiki_ziel_titel(lang: str, begriff: str) -> tuple[str, str] | None:
    """Der Artikel, der die Anfrage trägt — oder `None`, statt einen fremden zu zeigen."""
    direkt = _wiki_titel_pruefen(lang, begriff)
    if direkt is not None:
        titel, begriffsklaerung, weiterleitung = direkt
        if begriffsklaerung:
            return None
        if _wiki_relevanz(begriff, titel, "", weiterleitung) >= _WIKI_RELEVANZ_MIN:
            return titel, weiterleitung
    bester: tuple[float, str, str] | None = None
    for eintrag in _wiki_spannen_pruefen(lang, begriff):
        titel = eintrag["titel"]
        beschreibung = eintrag["beschreibung"]
        for wl in ("", *eintrag["weiterleitungen"]):
            wert = _wiki_relevanz(begriff, titel, beschreibung, wl)
            if wert >= _WIKI_RELEVANZ_MIN and (bester is None or wert > bester[0]):
                bester = (wert, titel, wl)
    if bester is not None:
        return bester[1], bester[2]
    bester_kandidat: tuple[float, str] | None = None
    for kandidat in _wiki_kandidaten(lang, begriff):
        if kandidat["begriffsklaerung"]:
            continue
        wert = _wiki_relevanz(begriff, kandidat["titel"], kandidat["beschreibung"])
        if wert >= _WIKI_RELEVANZ_MIN and (bester_kandidat is None or wert > bester_kandidat[0]):
            bester_kandidat = (wert, kandidat["titel"])
    return (bester_kandidat[1], "") if bester_kandidat else None


def _infobox_ist_teilbegriff(begriff: str, titel: str) -> bool:
    """Eine Infobox, deren Titel nur ein Teil der Anfrage ist, gehört zu etwas anderem."""
    anfrage = set(_wiki_tokens(begriff))
    eintrag = set(_wiki_tokens(titel))
    return bool(eintrag) and eintrag < anfrage


def _wissen_cache_holen(schluessel: tuple[str, str]) -> tuple[bool, dict | None]:
    with _wissen_lock:
        eintrag = _wissen_cache.get(schluessel)
        if eintrag and eintrag[0] > time.monotonic():
            return True, eintrag[1]
    return False, None


def _wissen_cache_legen(schluessel: tuple[str, str], wert: dict | None) -> None:
    ttl = _WIKI_CACHE_TTL if wert is not None else _WIKI_CACHE_TTL_OHNE
    with _wissen_lock:
        _wissen_cache.pop(schluessel, None)
        if len(_wissen_cache) >= _WIKI_CACHE_MAX:
            _wissen_cache.pop(next(iter(_wissen_cache)), None)
        _wissen_cache[schluessel] = (time.monotonic() + ttl, wert)


def wikipedia_wissen(query: str, sprache: str = "de") -> dict | None:
    """Holt eine kompakte Wikipedia-Zusammenfassung, aber nur bei belegter Zuordnung."""
    q_roh = (query or "").strip()
    if not q_roh or len(q_roh) > MAX_QUERY_CHARS:
        return None
    q = extrahiere_wissens_begriff(q_roh)[:120]
    if not q:
        return None
    lang = sprache if sprache in ("de", "en", "fr", "es", "it", "nl", "pl", "pt") else "de"
    schluessel = (lang, _wiki_normalisiere(q))
    getroffen, gemerkt = _wissen_cache_holen(schluessel)
    if getroffen:
        return gemerkt
    try:
        ziel = _wiki_ziel_titel(lang, q)
        if ziel is None:
            _wissen_cache_legen(schluessel, None)
            return None
        page_title, weiterleitung = ziel

        encoded_title = urllib.parse.quote(page_title.replace(" ", "_"), safe="")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            sum_fut = executor.submit(
                _http_client().get,
                f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{encoded_title}",
                headers=_WIKI_HEADERS,
            )
            wt_fut = executor.submit(_wiki_wikitext, lang, page_title)
            sum_resp = sum_fut.result()
            if sum_resp.status_code != 200:
                return None
            w = sum_resp.json()
            if not isinstance(w, dict):
                return None
            titel = redact_sensitive_text(str(w.get("title") or page_title)).strip()[:MAX_TITLE_CHARS]
            untertitel = redact_sensitive_text(str(w.get("description") or "")).strip()[:200]
            inhalt = redact_sensitive_text(str(w.get("extract") or "")).strip()[:1200]
            if not inhalt:
                return None
            # Die Zusammenfassung kann einen anderen Artikel nennen als die Suche.
            if str(w.get("type") or "") == "disambiguation":
                _wissen_cache_legen(schluessel, None)
                return None
            if _wiki_relevanz(q, titel, untertitel, weiterleitung) < _WIKI_RELEVANZ_MIN:
                _wissen_cache_legen(schluessel, None)
                return None
            page_url = (
                str(w.get("content_urls", {}).get("desktop", {}).get("page") or "")
                if isinstance(w.get("content_urls"), dict)
                else ""
            )
            if not page_url or not _is_safe_public_url(page_url):
                page_url = f"https://{lang}.wikipedia.org/wiki/{encoded_title}"
            thumb = w.get("thumbnail")
            bild = str(thumb.get("source") or "").strip() if isinstance(thumb, dict) else ""
            sicheres_bild = bild if (bild and len(bild) <= MAX_URL_CHARS and _is_safe_public_url(bild)) else None
            if sicheres_bild:
                _merke_bild_url(sicheres_bild)
                _such_bild_vorwaermen(sicheres_bild)
            wikitext = wt_fut.result()
        attribute = _wiki_infobox_felder(wikitext)
        verwandte = _wiki_verwandte_themen(wikitext, titel)
        ergebnis = {
            "titel": titel,
            "untertitel": untertitel,
            "inhalt": inhalt,
            **({"bild": sicheres_bild} if sicheres_bild else {}),
            "attribute": attribute,
            "urls": [{"title": "Wikipedia", "url": page_url}],
            **({"verwandte": verwandte} if verwandte else {}),
        }
        _wissen_cache_legen(schluessel, ergebnis)
        return ergebnis
    except Exception as exc:
        logger.debug("Wikipedia-Wissensabruf fehlgeschlagen: %s", type(exc).__name__)
        return None


def searxng_autocomplete(query: str, sprache: str = "de", s_url: str | None = None) -> list[str]:
    """Holt Live-Suchvorschläge über SearXNG (/autocompleter) ohne Direktkontakt des Browsers zu Dritten."""
    q = (query or "").strip()[:MAX_QUERY_CHARS]
    if not q:
        return []
    target_url = s_url or searxng_url()
    if not target_url:
        return []
    try:
        resp = _http_client().get(
            f"{target_url.rstrip('/')}/autocompleter",
            params={"q": q, "language": sprache},
            headers=_SEARXNG_HEADERS,
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list):
                items = data[1] if (len(data) >= 2 and isinstance(data[1], list)) else data
                return [
                    redact_sensitive_text(str(s).strip())[:MAX_QUERY_CHARS]
                    for s in items
                    if isinstance(s, str) and s.strip()
                ][:8]
    except Exception:
        pass
    return []


def _bildmass(wert: object) -> int | None:
    """Eine Pixelangabe, die als Platzhalter taugt; alles andere fällt weg."""
    if isinstance(wert, bool):
        return None
    try:
        zahl = int(wert)
    except (TypeError, ValueError):
        return None
    return zahl if 1 <= zahl <= 20000 else None


def _bild_felder_brave(entry: dict) -> dict:
    """Vorschau, Original, Auflösung und Quelle aus einem Brave-Treffer."""
    felder: dict = {}
    thumb = entry.get("thumbnail")
    props = entry.get("properties")
    vorschau = ""
    breite = hoehe = None
    if isinstance(thumb, dict):
        vorschau = str(thumb.get("src") or "").strip()
        breite = _bildmass(thumb.get("width"))
        hoehe = _bildmass(thumb.get("height"))
    elif isinstance(thumb, str):
        vorschau = thumb.strip()
    original = str(props.get("url") or "").strip() if isinstance(props, dict) else ""
    if not vorschau:
        vorschau = original
    if vorschau and len(vorschau) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(vorschau):
        felder["bild"] = vorschau
        _merke_bild_url(vorschau)
    if original and len(original) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(original):
        felder["bildOriginal"] = original
    if breite and hoehe:
        felder["bildBreite"] = breite
        felder["bildHoehe"] = hoehe
    meta = entry.get("meta_url")
    if isinstance(meta, dict):
        host = str(meta.get("hostname") or "").strip()
        if host:
            felder["quelle"] = host[:MAX_QUERY_CHARS]
    return felder


def _bild_felder_searxng(entry: dict) -> dict:
    """Dieselben Felder aus einem SearXNG-Bildtreffer."""
    felder: dict = {}
    vorschau = str(entry.get("thumbnail_src") or entry.get("thumbnail") or entry.get("img_src") or "").strip()
    original = str(entry.get("img_src") or "").strip()
    if vorschau and len(vorschau) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(vorschau):
        felder["bild"] = vorschau
        _merke_bild_url(vorschau)
    if original and len(original) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(original):
        felder["bildOriginal"] = original
    treffer = re.match(r"^(\d{1,5})\s*[x×]\s*(\d{1,5})$", str(entry.get("resolution") or "").strip())
    if treffer:
        breite, hoehe = int(treffer.group(1)), int(treffer.group(2))
        if _bildmass(breite) and _bildmass(hoehe):
            felder["bildBreite"] = breite
            felder["bildHoehe"] = hoehe
    quelle = str(entry.get("source") or "").strip()
    if quelle:
        felder["quelle"] = quelle[:MAX_QUERY_CHARS]
    return felder


_BRAVE_REGION_MAP: dict[str, tuple[str | None, str]] = {
    "de": ("DE", "de"),
    "at": ("AT", "de"),
    "ch": ("CH", "de"),
    "en": ("US", "en"),
    "us": ("US", "en"),
    "gb": ("GB", "en"),
    "uk": ("GB", "en"),
    "fr": ("FR", "fr"),
    "es": ("ES", "es"),
    "it": ("IT", "it"),
    "nl": ("NL", "nl"),
    "pt": ("PT", "pt"),
    "pl": ("PL", "pl"),
}


def _brave_region_params(sprache: str | None) -> tuple[str | None, str | None]:
    """Löst Pontis-Regions-/Sprachcodes sauber in Brave `(country, search_lang)` auf."""
    roh = (sprache or "").strip()
    if not roh:
        return None, None
    if "-" in roh:
        lang_teil, land_teil = roh.split("-", 1)
        lang_sauber = lang_teil[:2].lower()
        land_sauber = land_teil[:2].upper()
        if re.fullmatch(r"[a-z]{2}", lang_sauber) and re.fullmatch(r"[A-Z]{2}", land_sauber):
            return land_sauber, lang_sauber
    schluessel = roh[:2].lower()
    if schluessel in _BRAVE_REGION_MAP:
        return _BRAVE_REGION_MAP[schluessel]
    if re.fullmatch(r"[a-z]{2}", schluessel):
        return None, schluessel
    return None, None


def _brave_infobox_parsen(raw_boxes: object) -> dict | None:
    """Wandelt Braves `infobox.results` in das einheitliche Infobox-Format."""
    if not isinstance(raw_boxes, list):
        return None
    for box in raw_boxes:
        if not isinstance(box, dict):
            continue
        titel = redact_sensitive_text(str(box.get("title") or box.get("label") or "")).strip()[:MAX_TITLE_CHARS]
        inhalt = redact_sensitive_text(
            str(box.get("long_desc") or box.get("description") or "")
        ).strip()[:1200]
        if not titel or not inhalt:
            continue
        thumb = box.get("thumbnail")
        bild = str(thumb.get("src") or "").strip() if isinstance(thumb, dict) else ""
        sicheres_bild = bild if (bild and len(bild) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(bild)) else None
        if sicheres_bild:
            _merke_bild_url(sicheres_bild)
            _such_bild_vorwaermen(sicheres_bild)
        attribute: list[dict[str, str]] = []
        raw_attrs = box.get("attributes")
        if isinstance(raw_attrs, list):
            for attr in raw_attrs[:10]:
                if isinstance(attr, dict):
                    lbl = redact_sensitive_text(str(attr.get("label") or "")).strip()[:80]
                    val = redact_sensitive_text(str(attr.get("value") or "")).strip()[:200]
                    if lbl and val:
                        attribute.append({"label": lbl, "value": val})
                elif isinstance(attr, list) and len(attr) >= 2:
                    lbl = redact_sensitive_text(str(attr[0] or "")).strip()[:80]
                    val = redact_sensitive_text(str(attr[1] or "")).strip()[:200]
                    if lbl and val:
                        attribute.append({"label": lbl, "value": val})
        urls: list[dict[str, str]] = []
        for u_feld, u_name in (("website_url", "Website"), ("url", "Quelle")):
            u_str = str(box.get(u_feld) or "").strip()
            if u_str and len(u_str) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(u_str):
                if not any(u["url"] == u_str for u in urls):
                    urls.append({"title": u_name, "url": u_str})
        return {
            "titel": titel,
            "inhalt": inhalt,
            **({"bild": sicheres_bild} if sicheres_bild else {}),
            "attribute": attribute,
            "urls": urls,
        }
    return None


_BRAVE_FRESHNESS: dict[str, str] = {
    "day": "pd",
    "week": "pw",
    "month": "pm",
    "year": "py",
}


def _brave_kategorie_treffer(
    query: str,
    *,
    key: str,
    limit: int | None = None,
    seite: int = 1,
    sicher: bool = False,
    sprache: str | None = None,
    kategorie: str | None = None,
    zeitraum: str | None = None,
    korrekturen_out: list[str] | None = None,
    antworten_out: list[str] | None = None,
    infobox_out: list[dict] | None = None,
) -> list[dict]:
    """Fragt die offizielle Brave Search API (Web, Bilder, Videos, News) mit voller Seitenkapazität ab."""
    kat = (kategorie or "general").lower()
    brave_count = 20 if limit is None else max(1, min(limit, 20))
    if kat == "images":
        endpunkt = _BRAVE_IMAGES_ENDPOINT
    elif kat == "videos":
        endpunkt = _BRAVE_VIDEOS_ENDPOINT
    elif kat == "news":
        endpunkt = _BRAVE_NEWS_ENDPOINT
    else:
        endpunkt = _ENDPOINT

    params: dict[str, str | int] = {
        "q": query,
        "count": brave_count,
        "safesearch": "strict" if sicher else "off",
    }
    if seite > 1:
        params["offset"] = min(seite - 1, 9)
    if zeitraum:
        mapped_freshness = _BRAVE_FRESHNESS.get(zeitraum)
        if mapped_freshness:
            params["freshness"] = mapped_freshness
    country, search_lang = _brave_region_params(sprache)
    if search_lang:
        params["search_lang"] = search_lang
    if country and kat in ("general", "web", "news"):
        params["country"] = country
    if endpunkt == _ENDPOINT:
        params["extra_snippets"] = "true"

    with measure("web_search", "provider_request"):
        resp = _http_client().get(
            endpunkt,
            params=params,
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": key,
            },
        )
    if resp.status_code in {401, 403}:
        raise WebSearchUnavailable("AI_WEB_SEARCH_AUTH_FAILED")
    if resp.status_code == 429:
        raise WebSearchUnavailable("AI_WEB_SEARCH_RATE_LIMITED")
    if resp.status_code != 200:
        raise WebSearchUnavailable("AI_WEB_SEARCH_REJECTED")

    payload = resp.json()
    if not isinstance(payload, dict):
        return []

    if korrekturen_out is not None:
        q_meta = payload.get("query")
        if isinstance(q_meta, dict):
            altered = redact_sensitive_text(str(q_meta.get("altered") or "")).strip()[:MAX_QUERY_CHARS]
            if altered and altered.lower() != query.strip().lower() and altered not in korrekturen_out:
                korrekturen_out.append(altered)

    if antworten_out is not None and endpunkt == _ENDPOINT:
        faq_obj = payload.get("faq")
        faq_entries = faq_obj.get("results") if isinstance(faq_obj, dict) else None
        for f_entry in faq_entries if isinstance(faq_entries, list) else []:
            if len(antworten_out) >= 4 or not isinstance(f_entry, dict):
                continue
            frage = redact_sensitive_text(str(f_entry.get("question") or "")).strip()
            antw = redact_sensitive_text(str(f_entry.get("answer") or "")).strip()
            text = f"{frage}: {antw}" if (frage and antw) else (antw or frage)
            if text and text[:600] not in antworten_out:
                antworten_out.append(text[:600])

    if infobox_out is not None and endpunkt == _ENDPOINT and not infobox_out:
        ib_obj = payload.get("infobox")
        ib_entries = ib_obj.get("results") if isinstance(ib_obj, dict) else None
        parsed_ib = _brave_infobox_parsen(ib_entries)
        if parsed_ib is not None:
            infobox_out.append(parsed_ib)

    if kat in ("images", "videos", "news"):
        entries = payload.get("results")
    else:
        web = payload.get("web")
        entries = web.get("results") if isinstance(web, dict) else payload.get("results")

    hits: list[dict] = []
    gesehen_urls: set[str] = set()

    def _uebernimm_entry(entry: dict, *, ist_diskussion: bool = False) -> None:
        if limit is not None and len(hits) >= limit:
            return
        daten = entry.get("data") if (ist_diskussion and isinstance(entry.get("data"), dict)) else entry
        if not isinstance(daten, dict):
            return
        url = str(daten.get("url") or daten.get("page_url") or "").strip()
        if not url or len(url) > MAX_URL_CHARS or not _ist_oeffentliche_anzeige_url(url):
            return
        norm_u = _normalisiere_url(url)
        if norm_u in gesehen_urls:
            return
        gesehen_urls.add(norm_u)

        title = redact_sensitive_text(str(daten.get("title") or "")).strip()[:MAX_TITLE_CHARS]
        teile: list[str] = []
        basis_snip = redact_sensitive_text(
            str(daten.get("description") or daten.get("snippet") or "")
        ).strip()
        if basis_snip:
            teile.append(basis_snip)
        raw_extra = daten.get("extra_snippets") if isinstance(daten.get("extra_snippets"), list) else []
        for ex in raw_extra:
            ex_txt = redact_sensitive_text(str(ex or "")).strip()
            if ex_txt and ex_txt not in teile:
                teile.append(ex_txt)
        snippet = " ".join(teile)[:MAX_SNIPPET_CHARS]
        hit: dict = {"title": title, "url": url, "snippet": snippet}

        if kat == "images":
            hit.update(_bild_felder_brave(daten))
        else:
            img_url = ""
            props = daten.get("properties")
            thumb = daten.get("thumbnail")
            if isinstance(props, dict) and props.get("url"):
                img_url = str(props.get("url") or "").strip()
            elif isinstance(thumb, dict) and thumb.get("src"):
                img_url = str(thumb.get("src") or "").strip()
            elif isinstance(daten.get("thumbnail"), str):
                img_url = str(daten.get("thumbnail") or "").strip()
            if img_url and len(img_url) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(img_url):
                hit["bild"] = img_url
                _merke_bild_url(img_url)

        pub = _zeitpunkt(daten.get("page_age") or daten.get("age"))
        if pub:
            hit["published"] = pub
        if ist_diskussion:
            forum = redact_sensitive_text(str(daten.get("forum_name") or "")).strip()
            if forum:
                hit["quelle"] = forum[:MAX_QUERY_CHARS]
        hits.append(hit)

    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            _uebernimm_entry(entry, ist_diskussion=False)

    if endpunkt == _ENDPOINT:
        disc_obj = payload.get("discussions")
        disc_entries = disc_obj.get("results") if isinstance(disc_obj, dict) else None
        for d_entry in disc_entries if isinstance(disc_entries, list) else []:
            if isinstance(d_entry, dict):
                _uebernimm_entry(d_entry, ist_diskussion=True)

    return hits


def _normalisiere_url(url: str) -> str:
    """Normalisiert eine Web-Adresse fuer die Deduplizierung.

    Entfernt ueberfluessige Schlussslashs, Tracking-Parameter und vereinheitlicht Scheme/Host.
    """
    url_str = (url or "").strip()
    if not url_str:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url_str)
        scheme = parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        path = parsed.path.rstrip("/")
        query_parts = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        filtered_query = [
            (k, v) for k, v in query_parts
            if not k.lower().startswith("utm_") and k.lower() not in ("ref", "fbclid", "gclid")
        ]
        query = urllib.parse.urlencode(filtered_query)
        return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
    except Exception:
        return url_str.rstrip("/").lower()


def _mische_treffer(
    primaer_oder_listen: list[dict] | list[list[dict]],
    zusatz: list[dict] | None = None,
    limit: int | None = None,
) -> list[dict]:
    """Vereint und dedupliziert Treffer mit Führung der Primärquelle (Brave vor SearXNG).

    Konsens-Treffer (von beiden Quellen unabhängig genannt) stehen ganz vorn und
    reichern fehlende Metadaten an; danach folgt die Primärquelle unverwässert,
    gefolgt von allen übrigen eindeutigen Treffern der Sekundärquelle(n).
    """
    if (
        isinstance(primaer_oder_listen, list)
        and primaer_oder_listen
        and isinstance(primaer_oder_listen[0], list)
    ):
        listen = [l for l in primaer_oder_listen if isinstance(l, list)]
    else:
        listen = [primaer_oder_listen, zusatz or []]

    listen_kopien = [[dict(x) for x in l if isinstance(x, dict)] for l in listen]

    nach_norm_url: dict[str, dict] = {}
    reihenfolge: list[str] = []
    gesehen_in: dict[str, set[int]] = {}
    erstquelle: dict[str, int] = {}

    for idx, liste in enumerate(listen_kopien):
        for eintrag in liste:
            u = str(eintrag.get("url") or "").strip()
            if not u:
                continue
            norm_u = _normalisiere_url(u)
            if not norm_u:
                continue
            gesehen_in.setdefault(norm_u, set()).add(idx)
            if norm_u not in nach_norm_url:
                nach_norm_url[norm_u] = dict(eintrag)
                reihenfolge.append(norm_u)
                erstquelle[norm_u] = idx
            else:
                vorhanden = nach_norm_url[norm_u]
                if not vorhanden.get("bild") and eintrag.get("bild"):
                    vorhanden["bild"] = eintrag["bild"]
                if not vorhanden.get("snippet") and eintrag.get("snippet"):
                    vorhanden["snippet"] = eintrag["snippet"]
                if not vorhanden.get("published") and eintrag.get("published"):
                    vorhanden["published"] = eintrag["published"]
                if not vorhanden.get("title") and eintrag.get("title"):
                    vorhanden["title"] = eintrag["title"]
                for feld in ("bildOriginal", "bildBreite", "bildHoehe", "quelle"):
                    if not vorhanden.get(feld) and eintrag.get(feld):
                        vorhanden[feld] = eintrag[feld]

    mehrfach = [u for u in reihenfolge if len(gesehen_in.get(u, ())) > 1]
    primaer_nur = [u for u in reihenfolge if len(gesehen_in.get(u, ())) <= 1 and erstquelle.get(u) == 0]
    sekundaer_nur = [u for u in reihenfolge if len(gesehen_in.get(u, ())) <= 1 and erstquelle.get(u, 0) > 0]
    kombiniert = mehrfach + primaer_nur + sekundaer_nur
    auswahl = kombiniert if limit is None else kombiniert[:limit]
    return [nach_norm_url[norm_u] for norm_u in auswahl]


def _searxng_ergebnis_berechnen(
    query: str,
    *,
    limit: int | None = None,
    seite: int = 1,
    sicher: bool = False,
    sprache: str | None = None,
    kategorie: str | None = None,
    zeitraum: str | None = None,
    s_url: str | None = None,
    nur_searxng: bool = False,
) -> dict:
    """Treffer, Vorschläge, Infobox und Direktantworten von Maunting Search.

    Fragt das konfigurierte SearXNG und (sofern Server-Schlüssel gesetzt,
    ``nur_searxng`` aus und 1 <= seite <= 10 gemäß Brave-Offset-API) parallel die
    Brave Search API ab. Bei gesetztem Brave-Schlüssel führt Brave das Ranking,
    ergänzt durch alle eindeutigen SearXNG-Treffer ohne Verlust.
    """
    target_url = s_url if s_url is not None else searxng_url()
    apis_erlaubt = False if nur_searxng else _apis_aktiv_fuer_instanz(target_url)
    brave_key = api_key() if apis_erlaubt else None

    if not target_url and not brave_key:
        raise WebSearchUnavailable("AI_WEB_SEARCH_NOT_CONFIGURED")

    sichere_anfrage = redact_sensitive_text(query)

    searxng_hits: list[dict] = []
    suggestions: list[str] = []
    infobox: dict | None = None
    antworten: list[str] = []
    korrekturen: list[str] = []
    brave_korrekturen: list[str] = []
    brave_antworten: list[str] = []
    brave_infoboxes: list[dict] = []
    searxng_fehler: WebSearchUnavailable | None = None
    searxng_unresponsive: bool = False

    brave_hits: list[dict] = []
    brave_fehler: WebSearchUnavailable | None = None

    def _abfrage_searxng() -> None:
        nonlocal searxng_hits, suggestions, infobox, antworten, korrekturen, searxng_fehler, searxng_unresponsive
        if not target_url:
            return
        params: dict[str, str | int] = {"q": sichere_anfrage, "format": "json", "pageno": seite}
        if sicher:
            params["safesearch"] = 2
        if sprache:
            params["language"] = sprache
        if kategorie:
            params["categories"] = kategorie
        if zeitraum:
            params["time_range"] = zeitraum
        try:
            resp = _http_client().get(
                f"{target_url.rstrip('/')}/search",
                params=params,
                headers=_SEARXNG_HEADERS,
            )
            if resp.status_code != 200:
                raise WebSearchUnavailable("AI_WEB_SEARCH_REJECTED")
            data = resp.json()
            searxng_unresponsive = bool(data.get("unresponsive_engines")) if isinstance(data, dict) else False
            raw = data.get("results") if isinstance(data, dict) else None
            for r in raw if isinstance(raw, list) else []:
                if limit is not None and len(searxng_hits) >= limit:
                    break
                if not isinstance(r, dict):
                    continue
                u = str(r.get("url") or "")
                if len(u) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(u):
                    hit = {
                        "title": redact_sensitive_text(str(r.get("title") or ""))[:MAX_TITLE_CHARS],
                        "url": u,
                        "snippet": redact_sensitive_text(str(r.get("content") or ""))[:MAX_SNIPPET_CHARS],
                    }
                    if kategorie == "images":
                        hit.update(_bild_felder_searxng(r))
                    else:
                        img = str(r.get("thumbnail_src") or r.get("thumbnail") or r.get("img_src") or "").strip()
                        if img and len(img) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(img):
                            hit["bild"] = img
                            _merke_bild_url(img)
                    published = _zeitpunkt(r.get("publishedDate"))
                    if published:
                        hit["published"] = published
                    searxng_hits.append(hit)

            raw_sug = data.get("suggestions") if isinstance(data, dict) else []
            suggestions = (
                [
                    redact_sensitive_text(str(s).strip())[:MAX_QUERY_CHARS]
                    for s in raw_sug
                    if isinstance(s, str) and s.strip() and len(s) <= MAX_QUERY_CHARS
                ]
                if isinstance(raw_sug, list)
                else []
            )
            infobox = _parse_infobox(data.get("infoboxes") if isinstance(data, dict) else None)
            if infobox:
                titel = str(infobox.get("titel") or "")
                kern = extrahiere_wissens_begriff(sichere_anfrage)
                if not _wiki_titel_passt(kern, titel):
                    infobox = None
            raw_korr = data.get("corrections") if isinstance(data, dict) else []
            for k in raw_korr if isinstance(raw_korr, list) else []:
                if not isinstance(k, str):
                    continue
                text = redact_sensitive_text(k).strip()[:MAX_QUERY_CHARS]
                if text and text.lower() != sichere_anfrage.strip().lower() and text not in korrekturen:
                    korrekturen.append(text)
            antworten = _parse_answers(data.get("answers") if isinstance(data, dict) else None)
        except WebSearchUnavailable as exc:
            searxng_fehler = exc
        except Exception as exc:
            logger.debug("SearXNG nicht erreichbar error=%s", type(exc).__name__)
            searxng_fehler = WebSearchUnavailable("AI_WEB_SEARCH_UNAVAILABLE")

    def _abfrage_brave() -> None:
        nonlocal brave_hits, brave_fehler
        if not (brave_key and 1 <= seite <= 10):
            return
        try:
            brave_hits = _brave_kategorie_treffer(
                sichere_anfrage,
                key=brave_key,
                limit=limit,
                seite=seite,
                sicher=sicher,
                sprache=sprache,
                kategorie=kategorie,
                zeitraum=zeitraum,
                korrekturen_out=brave_korrekturen,
                antworten_out=brave_antworten,
                infobox_out=brave_infoboxes,
            )
        except WebSearchUnavailable as exc:
            brave_fehler = exc
        except Exception as exc:
            logger.debug("Brave Zusatzabfrage fehlgeschlagen: %s", type(exc).__name__)
            brave_fehler = WebSearchUnavailable("AI_WEB_SEARCH_UNAVAILABLE")

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        f_s = executor.submit(_abfrage_searxng) if target_url else None
        f_b = executor.submit(_abfrage_brave) if (brave_key and 1 <= seite <= 10) else None
        for f in (f_s, f_b):
            if f:
                try:
                    f.result(timeout=10.0)
                except concurrent.futures.TimeoutError:
                    logger.warning("Suchmaschinen-Abfrage im ThreadPoolExecutor hat das 10.0s Timeout überschritten.")
                except Exception as exc:
                    logger.warning("Suchmaschinen-Abfrage fehlgeschlagen: %s", type(exc).__name__)

    if not searxng_hits and not brave_hits:
        if kategorie in (None, "general") and seite == 1 and searxng_unresponsive:
            fallback_hits = _direkt_web_fallback(
                sichere_anfrage, limit=limit or 20, sprache=sprache, sicher=sicher
            )
            if fallback_hits:
                searxng_hits = fallback_hits

    if not searxng_hits and not brave_hits:
        if not target_url and brave_fehler is not None:
            raise brave_fehler
        if searxng_fehler is not None:
            if brave_fehler is not None and brave_fehler.code in (
                "AI_WEB_SEARCH_AUTH_FAILED",
                "AI_WEB_SEARCH_RATE_LIMITED",
            ):
                raise brave_fehler
            if not (brave_key and 1 <= seite <= 10 and brave_fehler is None):
                raise searxng_fehler

    listen: list[list[dict]] = []
    if brave_hits:
        listen.append(brave_hits)
    if searxng_hits:
        listen.append(searxng_hits)

    hits = _mische_treffer(listen, limit=limit) if listen else []
    for k in brave_korrekturen:
        if k not in korrekturen:
            korrekturen.append(k)
    for a in brave_antworten:
        if len(antworten) >= 4:
            break
        if a not in antworten:
            antworten.append(a)
    if not infobox and brave_infoboxes:
        kandidat_ib = brave_infoboxes[0]
        titel_ib = str(kandidat_ib.get("titel") or "")
        kern = extrahiere_wissens_begriff(sichere_anfrage)
        if _wiki_titel_passt(kern, titel_ib):
            infobox = kandidat_ib

    ergebnis_dict: dict = {
        "treffer": hits,
        "vorschlaege": suggestions,
        "seite": seite,
        "hat_mehr": bool(hits) and (bool(target_url) or seite < 10),
    }
    if infobox:
        ergebnis_dict["infobox"] = infobox
    if antworten:
        ergebnis_dict["antworten"] = antworten
    if korrekturen:
        ergebnis_dict["korrekturen"] = korrekturen
    return ergebnis_dict


def searxng_ergebnis(
    query: str,
    *,
    limit: int | None = None,
    seite: int = 1,
    sicher: bool = False,
    sprache: str | None = None,
    kategorie: str | None = None,
    zeitraum: str | None = None,
    s_url: str | None = None,
    cache_scope: str | None = None,
    nur_searxng: bool = False,
) -> dict:
    """Treffer, Vorschläge, Infobox und Antworten; optional kurz zwischengespeichert.

    Der Browser übergibt `cache_scope="browser"`. Die KI und die Sprachsuche
    rufen ohne Bereich auf und bleiben ungecacht, damit eine Nachfrage nicht die
    Antwort einer früheren Anfrage sieht.
    """
    def _lauf() -> dict:
        return _searxng_ergebnis_berechnen(
            query,
            limit=limit,
            seite=seite,
            sicher=sicher,
            sprache=sprache,
            kategorie=kategorie,
            zeitraum=zeitraum,
            s_url=s_url,
            nur_searxng=nur_searxng,
        )

    if not cache_scope:
        return _lauf()
    schluessel = (
        cache_scope,
        re.sub(r"\s+", " ", (query or "").strip()).casefold(),
        seite,
        limit,
        kategorie or "general",
        sprache or "",
        bool(sicher),
        zeitraum or "",
        bool(nur_searxng),
    )
    ttl = _BROWSER_CACHE_TTL.get(kategorie or "general", _BROWSER_CACHE_TTL["general"])
    gefunden, wert = _cache_abrufen(schluessel, ttl, _lauf)
    if gefunden and isinstance(wert, dict):
        return wert
    return _lauf()


def searxng_treffer(
    query: str,
    *,
    limit: int | None = None,
    seite: int = 1,
    sicher: bool = False,
    sprache: str | None = None,
    kategorie: str | None = None,
    zeitraum: str | None = None,
    s_url: str | None = None,
) -> list[dict]:
    """Treffer der SearXNG-Instanz, fuer die KI und den Browser (Suche, Nachrichten)."""
    return searxng_ergebnis(
        query,
        limit=limit,
        seite=seite,
        sicher=sicher,
        sprache=sprache,
        kategorie=kategorie,
        zeitraum=zeitraum,
        s_url=s_url,
    )["treffer"]


def _zeitpunkt(wert: object) -> str | None:
    """Ein Datum aus SearXNG als ISO in UTC; was sich nicht lesen laesst, faellt weg."""
    if not isinstance(wert, str) or not wert or len(wert) > 40:
        return None
    try:
        zeit = datetime.fromisoformat(wert.replace("Z", "+00:00"))
    except ValueError:
        return None
    if zeit.tzinfo is None:
        zeit = zeit.replace(tzinfo=timezone.utc)
    return zeit.astimezone(timezone.utc).isoformat()


def _search_searxng(query: str, limit: int = MAX_RESULTS, s_url: str | None = None) -> list[dict]:
    try:
        return searxng_treffer(query, limit=limit, s_url=s_url)
    except WebSearchUnavailable:
        return []


def _search_duckduckgo(query: str, limit: int = MAX_RESULTS, *, sicher: bool = False) -> list[dict]:
    try:
        form_data = {"q": query}
        if sicher:
            form_data["kp"] = "1"
        resp = _http_client().post(
            "https://html.duckduckgo.com/html/",
            data=form_data,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml",
            },
        )
        if resp.status_code != 200:
            return []
        matches = re.findall(
            r'<a[^>]+class="result__snippet"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            resp.text,
            flags=re.DOTALL,
        )
        hits = []
        for url_match, snip_raw in matches[:limit]:
            clean_snip = html_to_clean_text(snip_raw, MAX_SNIPPET_CHARS)
            actual_url = url_match
            if "uddg=" in actual_url:
                m = re.search(r"uddg=([^&]+)", actual_url)
                if m:
                    actual_url = urllib.parse.unquote(m.group(1))
            if _ist_oeffentliche_anzeige_url(actual_url):
                hits.append({
                    "title": redact_sensitive_text(clean_snip[:MAX_TITLE_CHARS]),
                    "url": actual_url[:MAX_URL_CHARS],
                    "snippet": redact_sensitive_text(clean_snip)[:MAX_SNIPPET_CHARS],
                })
        return hits
    except Exception as exc:
        logger.debug("DuckDuckGo fallback failed: %s", exc)
        return []


def _direkt_web_fallback(
    query: str,
    limit: int = MAX_RESULTS,
    sprache: str | None = None,
    *,
    sicher: bool = False,
) -> list[dict]:
    """Letzter Rückfall, wenn SearXNG-Engines wegen CAPTCHAs/429s leer bleiben."""
    ddg = (
        _search_duckduckgo(query, limit=limit, sicher=True)
        if sicher
        else _search_duckduckgo(query, limit=limit)
    )
    if ddg:
        return ddg
    lang = (sprache or "de").split("-")[0].lower()
    if not re.fullmatch(r"[a-z]{2}", lang):
        lang = "de"
    try:
        resp = _http_client().get(
            f"https://{lang}.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": min(limit, 8),
                "format": "json",
                "utf8": 1,
            },
            headers=_WIKI_HEADERS,
        )
        if resp.status_code != 200:
            return []
        entries = ((resp.json() or {}).get("query") or {}).get("search") or []
        hits: list[dict] = []
        for item in entries[:limit]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            wiki_url = f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
            if len(wiki_url) <= MAX_URL_CHARS and _ist_oeffentliche_anzeige_url(wiki_url):
                hits.append({
                    "title": redact_sensitive_text(title)[:MAX_TITLE_CHARS],
                    "url": wiki_url,
                    "snippet": redact_sensitive_text(
                        html_to_clean_text(str(item.get("snippet") or ""), MAX_SNIPPET_CHARS)
                    )[:MAX_SNIPPET_CHARS],
                })
        return hits
    except Exception as exc:
        logger.debug("Wikipedia web fallback failed: %s", type(exc).__name__)
        return []


def search(
    query: str,
    count: int | None = None,
    *,
    seite: int = 1,
    sicher: bool = False,
    sprache: str | None = None,
    zeitraum: str | None = None,
    cache_scope: str | None = None,
) -> list[dict]:
    """Fuehrt eine Websuche ueber Maunting Search (SearXNG + Brave 1:1 parallel, genau einmal je Engine) aus."""
    safe_query = redact_sensitive_text((query or "").strip())[:MAX_QUERY_CHARS]
    if not safe_query:
        raise WebSearchUnavailable("AI_WEB_SEARCH_QUERY_EMPTY")
    limit = max(1, int(count)) if count is not None else None
    page = max(1, int(seite or 1))

    if not ai_web_search_enabled():
        raise WebSearchUnavailable("AI_WEB_SEARCH_NOT_CONFIGURED")

    key = api_key()
    s_url = searxng_url()

    if key is None and s_url is None:
        url_match = re.search(r"^https?://[^\s]+$", safe_query)
        if url_match and _is_safe_public_url(url_match.group(0)):
            scraped = scrape_url(url_match.group(0))
            if "error" not in scraped:
                return [{
                    "title": scraped["title"],
                    "url": scraped["url"],
                    "snippet": scraped["content"][:MAX_SNIPPET_CHARS],
                }]
        raise WebSearchUnavailable("AI_WEB_SEARCH_NOT_CONFIGURED")

    cache_key = (
        (cache_scope, safe_query.casefold(), limit, page, bool(sicher), sprache or "", zeitraum or "")
        if cache_scope
        else None
    )

    def _lauf() -> list[dict]:
        ergebnis = _searxng_ergebnis_berechnen(
            safe_query,
            limit=limit,
            seite=page,
            sicher=sicher,
            sprache=sprache,
            zeitraum=zeitraum,
            s_url=s_url,
        )
        hits = list(ergebnis.get("treffer") or [])
        if not hits and page == 1 and not key and s_url:
            return (
                _search_duckduckgo(safe_query, limit=limit or 20, sicher=True)
                if sicher
                else _search_duckduckgo(safe_query, limit=limit or 20)
            )
        return hits

    if cache_key:
        gefunden, wert = _cache_abrufen(cache_key, _CACHE_TTL_SECONDS, _lauf)
        if gefunden and isinstance(wert, list):
            return wert
        return _lauf()
    return _lauf()
