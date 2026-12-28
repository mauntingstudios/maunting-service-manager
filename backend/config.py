import ipaddress
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Maunting Service Manager"
    debug: bool = False

    # Datenbank
    # PostgreSQL is the only supported panel database (see database_policy.py).
    database_url: str = ""
    database_url_async: str = ""

    # Sicherheit
    secret_key: str = "change-me-in-production-please-use-a-256-bit-key"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 15  # 15 Min — kurzlebig fuer Rotation
    refresh_token_expire_days: int = 30  # 30 Tage Refresh-Token
    paired_device_refresh_token_expire_days: int = 3650  # 10 Jahre Refresh-Token fuer gekoppelte Geraete (dauerhaft)
    csrf_token_expire_minutes: int = 60 * 24  # 24h CSRF-Token

    # DIS Sidecar (lokaler Node-Prozess, wrappt @msdis/shield)
    # Alle Krypto-Operationen (AES-256-GCM, Argon2id, TOTP) laufen ueber DIS.
    # Das Panel selbst enthaelt keine eigene Kryptographie.
    dis_sidecar_url: str = "http://127.0.0.1:9100"
    dis_sidecar_token: str = ""

    # Email — SMTP oder Resend (resend.com)
    # Resend API-Key hat Vorrang vor SMTP wenn beides gesetzt
    email_provider: str = "smtp"  # "smtp" | "resend"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_tls: bool = True
    smtp_from: str = "noreply@mauntingstudios.de"
    resend_api_key: str = ""

    # Panel
    panel_url: str = "http://localhost"
    # Public backend origin. Usually identical to panel_url for all-in-one
    # installs; split hosting keeps this on the API host while panel_url points
    # to the user-facing frontend. Cookie domains derive from this origin.
    api_url: str = ""
    setup_completed_file: Path = Path("/opt/msm/.setup_completed")

    # Cookie-Domain fuer cross-subdomain Setups (z.B. app.X.example.com + api.X.example.com).
    # Optionaler Override. Wenn nicht gesetzt (oder leer), wird automatisch aus
    # panel_url / MSM_PANEL_URL abgeleitet (genau die gleiche Logik wie in install.sh).
    # Das macht die Cookie-Domain-Konfiguration autonom für self-hosted Open-Source-Installationen:
    # die Domain, die bei der ersten Installation (oder später per install.sh geändert) hinterlegt wurde,
    # ist die einzige Quelle der Wahrheit (zusammen mit dem schon existierenden MSM_PANEL_URL).
    # LEER lassen für Single-Domain / localhost (dann host-only Cookie).
    # Mit führendem Punkt für Subdomains (Cloudflare, Reverse-Proxy etc.).
    cookie_domain: str = ""

    # Cross-Site Cookies (Phase 4: Frontend auf anderer Domain, z. B. Vercel).
    # true → Session-Cookies mit SameSite=None (erfordert Secure=True / HTTPS).
    # false (Default) → SameSite=Lax/Strict wie bisher (Single-Host / reverse-proxy).
    # Lokale Split-Dev (localhost:3000 → :8000): true setzen, CORS-Origins pflegen.
    cookie_cross_site: bool = False

    # Lokale Entwicklung ueber einfaches HTTP (Loopback).
    #
    # Ein `__Secure-`-Cookie verwirft Chromium ueber http://localhost; die
    # Anmeldung im Dev-Panel waere damit unmoeglich (Login 200, /me 401).
    # true setzt die Sitzungscookies im lokalen Stack ohne Praefix und ohne
    # `Secure`. Wirkt nur zusammen mit `debug` und einer Loopback-Adresse in
    # `panel_url`/`api_url` — in Produktion also folgenlos. Nur der Dev-Stack
    # setzt diesen Wert (docker-compose.dev.yml).
    dev_http_cookies: bool = False

    # Zusaetzliche CORS-Origins (Komma-separiert), z. B. https://maunting-panel.vercel.app
    # panel_url ist immer erlaubt. In debug=True kommen zusaetzlich lokale Dev-Origins.
    cors_allowed_origins: str = ""

    # Backend dient das gebaute React-SPA (StaticFiles unter /opt/msm/frontend/dist).
    # false = reines API-Backend (Vercel / separates Frontend-Hosting). Default true
    # fuer Abwaertskompatibilitaet von Single-Host-Installationen.
    serve_frontend: bool = True

    # Logo — absolute URL used in email templates.
    # Falls back to panel_url + /logo.png when empty.
    logo_url: str = ""

    # Redis (fuer verteiltes Rate-Limiting via slowapi + Backplane)
    redis_url: str = ""

    # Worker- & Connection-Pool-Steuerung (Multi-Worker HA)
    # "all": Einzelprozess (Dev/Test/Default ohne separaten Worker)
    # "api": Nur HTTP/WebSocket/SSE (ohne APScheduler / Hintergrund-Pumpen)
    # "worker": Dedizierter Hintergrund-Worker (APScheduler + Task-/AI-Pump + Heartbeats)
    worker_mode: str = "all"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800
    db_statement_timeout_ms: int = 15000

    # LiveKit — Medienserver fuer Sprach-, Video- und Gruppenanrufe.
    # install.sh erzeugt Schluessel und Geheimnis einmalig und schreibt sie
    # hierher und in livekit-sidecar/.env; beide Seiten muessen dasselbe Paar
    # kennen. Sind sie leer, meldet der Admin-Bereich den integrierten Modus als
    # nicht eingerichtet — der Betreiber kann dann auf einen externen LiveKit
    # umstellen. `livekit_url` ueberschreibt die aus panel_url abgeleitete
    # Adresse und ist nur fuer Sonderaufbauten gedacht (getrennter Reverse
    # Proxy, eigener Hostname fuer den Sidecar).
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    livekit_url: str = ""

    # Server-Verzeichnis (Install-Dir pro Server)
    # Produktion: /opt/msm/servers  |  Dev: ./servers
    servers_dir: str = "/opt/msm/servers"

    # Panel-Backup-Konfiguration
    # Produktion: Config-Dateien (.env, install.sh, ...) liegen unter /opt/msm/
    # und Panel-Backups werden unter /opt/msm/backups/panel/ gespeichert.
    # Dev/Test kann beides ueber env ueberschreiben (z.B. auf tmp_path).
    panel_config_dir: str = "/opt/msm"
    panel_backup_dir: str = "/opt/msm/backups/panel"
    # Chiffrat der Tresor-Cloud (nur verschluesselte Chunks, ohne Namen).
    # Gehoert ins Backup: ohne diese Dateien sind die Tresor-Eintraege Verweise ins Leere.
    vault_blob_dir: str = "/opt/msm/vault-blobs"
    # Server-Wallpapers: Custom-Uploads pro Spiel (data/wallpapers/{game_type}/)
    # und Cache des Steam-Store-Artworks. Dev/Test via MSM_WALLPAPER_DIR bzw.
    # MSM_STEAM_WALLPAPER_CACHE_DIR ueberschreiben (z.B. auf tmp_path).
    wallpaper_dir: str = "/opt/msm/wallpapers"
    steam_wallpaper_cache_dir: str = "/opt/msm/cache/steam_wallpapers"
    # Team-Medien (Profilbilder & Banner, streng von Server-Wallpapers getrennt):
    # team_media_dir/{team_id}/{avatar|banner}/. Dev/Test via MSM_TEAM_MEDIA_DIR.
    team_media_dir: str = "/opt/msm/team-media"
    # Eigene Whitelabel-Logos (default, birthday, halloween, christmas) als WebP.
    # Dev/Test via MSM_BRANDING_DIR ueberschreibbar (z. B. tmp_path).
    branding_dir: str = "/opt/msm/branding"
    # Titelbilder fuer Neuigkeiten-Artikel (WebP, sanitisiert).
    # Dev/Test via MSM_NEWS_COVERS_DIR ueberschreibbar (z. B. tmp_path).
    news_covers_dir: str = "/opt/msm/news-covers"
    local_agent_env_file: str = "/opt/msm/msm-agent/.env"
    # Direkter Enrollment-/Handshake-Token fuer den lokalen Agent (bei 3-User-Isolation
    # kann msm die msm-agent/.env nicht direkt lesen; install.sh setzt ihn hier).
    local_agent_token: str = ""
    # false = reine Control Plane ohne Docker/Agent auf demselben Host.
    # Ein bestehender lokaler Node muss vor dem Start kontrolliert in einen
    # verifizierten Remote-Node umgewandelt werden; kein stiller Fallback.
    local_agent_enabled: bool = True

    # Lokales Embedding-Modell fuer die Gedaechtnissuche der KI. Leer heisst:
    # das mit dem Update ausgelieferte Verzeichnis `backend/ml-models/...`.
    # Ein eigener Pfad ist fuer Betreiber gedacht, die die Gewichte zentral
    # ablegen (Netzlaufwerk, geteiltes Volume) statt je Installation.
    # Fehlt das Modell, laeuft die Suche ohne Vektoren weiter.
    ai_embedding_model_dir: str = ""

    # Lokale mehrsprachige Intent-Erkennung im Sprachmodus. Unterhalb von 0.7
    # wäre ein spekulativer Abruf zu leicht auslösbar und deshalb nicht zulässig.
    ai_intent_prefetch_confidence: float = 0.8

    # Auf welchem Weg der Sprachmodus zuhoert. Leer heisst: der beste, den der
    # gewaehlte Anbieter kann (`Anbieter.gehoer_wege`, nach Guete sortiert).
    #
    # Es gibt genau einen Grund, hier etwas einzutragen, und er ist kein
    # technischer: OpenRouters Transkriptionsendpunkt wird aus **Guthaben**
    # bezahlt und nicht ueber den hinterlegten Fremdschluessel. Ein Konto ohne
    # Guthaben chattet also weiter und hoert nicht mehr. `MSM_AI_STT_WEG=chat`
    # laesst stattdessen ein hoerfaehiges Chatmodell abschreiben — teurer je
    # Aufruf, aber ueber dieselbe Abrechnung wie alles andere, und im Katalog
    # gibt es solche Modelle zum Nulltarif.
    #
    # Ein Weg, den der Anbieter nicht kennt, ist ein **Fehler** und keine stille
    # Rueckkehr zur Vorgabe: sonst laeuft ein Panel monatelang auf dem teuren
    # Weg, weil sich jemand vertippt hat. Siehe `ai_stt.weg_fuer`.
    ai_stt_weg: str = ""

    # Erlaubt beim Custom-Provider (`provider_kind="custom"`) Verbindungen zu
    # Loopback- (`127.0.0.1`, `::1`), LAN- (`10/8`, `172.16/12`, `192.168/16`),
    # IPv6-ULA- (`fc00::/7`) und CGNAT-/Tailscale-Adressen (`100.64.0.0/10`)
    # sowie lokalen Hostnamen (`localhost`, `host.docker.internal`).
    # Standard ``False`` schuetzt Cloud- und Multi-Tenant-Panels gegen SSRF in
    # interne Netze. Cloud-Metadata (`169.254.0.0/16`, `fe80::/10`,
    # `fd00:ec2::254`) bleibt in beiden Modi blockiert.
    ai_custom_allow_private_endpoints: bool = False

    # Erzwingt HTTPS beim Custom-Provider. Bei ``True`` (Standard) ist
    # unverschluesseltes ``http://`` nur fuer explizit erlaubte private/Loopback-
    # Ziele zulaessig (`ai_custom_allow_private_endpoints=True`). Externe Hosts
    # muessen dann zwingend ``https://`` verwenden.
    ai_custom_require_https: bool = True

    # SearXNG Search Sidecar (lokaler Docker-Prozess, lauscht per Default auf Port 8888)
    searxng_url: str = "http://127.0.0.1:8888"

    # Wetter-Sidecar (lokaler Docker-Prozess, lauscht per Default auf Port 8890).
    # Das Gerät fragt nur MSM; MSM liest die Vorhersage hier.
    wetter_url: str = "http://127.0.0.1:8890"

    # Dokumente: Hocuspocus-Sidecar. Der oeffentliche WebSocket laeuft ueber
    # Caddy auf derselben URL (/api/docs/collab); die interne API liegt auf
    # 8101 und ist nur ueber Loopback erreichbar.
    docs_sidecar_url: str = "http://127.0.0.1:8101"
    docs_sidecar_token: str = ""
    docs_collab_secret: str = ""
    docs_collab_public_url: str = ""
    docs_signing_secret: str = ""

    # Verwaltetes PostgreSQL fuer Game-Server-Datenbanken.
    # Der Host-Port ist absichtlich nur an Loopback gebunden. Game-Container
    # erreichen PostgreSQL ueber das interne Docker-Netz und msm-postgres:5432.
    managed_postgres_image: str = "postgres:17-alpine"
    managed_postgres_container_name: str = "msm-postgres"
    managed_postgres_network: str = "msm-pg-hub"
    require_network_isolation: bool = False
    managed_postgres_host: str = "127.0.0.1"
    managed_postgres_port: int = 15432
    managed_postgres_data_dir: str = "/opt/msm/postgres"
    managed_postgres_statement_timeout_ms: int = 5000
    managed_postgres_row_limit: int = 500


    # Rootless Docker. Produktion: unix:///run/user/<msm_uid>/docker.sock
    # Leer = docker_service berechnet den Rootless-Default fuer den laufenden User.
    docker_host: str = ""

    # Blueprint-Verzeichnis (Community-Imports, getrennt von Repo-Code).
    # Produktion: /opt/msm/blueprints/community  |  Dev/Test ggf. via MSM_BLUEPRINTS_DIR
    blueprints_dir: str = "/opt/msm/blueprints/community"

    # Steam — SteamCMD läuft in einem ephemeren Container (cm2network/steamcmd:root per Default
    # als dediziertes Tool-Image mit pre-installed binary). steamcmd_path bleibt nur für Backward-Compat-Tests.
    steamcmd_path: str = "/usr/games/steamcmd"
    steam_api_key: str = ""
    curseforge_api_key: str = ""
    cloudflare_api_token: str = ""
    github_clone_token: str = ""
    """Optional: MSM_GITHUB_CLONE_TOKEN für private GitHub-Repos (source.type=github)."""

    # Auto-Update (GitHub Releases)
    github_owner: str = "mauntingstudios"
    github_repo: str = "maunting-service-manager"
    auto_update: bool = False  # true = systemd-Timer installiert Updates automatisch
    auto_update_interval_hours: int = 24  # Prüfintervall

    # Caddy Reverse Proxy / Static Sites
    caddy_conf_dir: str = ""
    caddy_staging_dir: str = ""
    caddy_path: str = ""

    # RAM left free for OS/agent/docker when booking server.ram_limit_mb on a node.
    # Guard skips entirely when node.ram_total is still unknown (no heartbeat).
    node_ram_headroom_mb: int = 1024

    # Workload container defaults & multi-tenant safety ceilings (never uncapped)
    default_container_cpu_percent: float = 200.0
    default_container_ram_mb: int = 2048
    default_container_pids_limit: int = 512
    host_reserved_ram_mb: int = 1536
    allowed_container_runtimes: str = "runc,runsc,kata,kata-qemu,kata-fc"
    default_untrusted_runtime: str = "runc"

    # Never execute blueprint setupCommands bare-metal inside msm-panel unless
    # explicitly opted-in for legacy single-binary dev environments.
    allow_legacy_bare_metal_setup: bool = False

    # Isolated Docker coding sandbox for Singra AI projects (`project_workspace`).
    coding_sandbox_image: str = "node:22-bookworm-slim"
    coding_sandbox_python_image: str = "python:3.12-slim"
    coding_sandbox_runtime: str = ""
    coding_sandbox_allow_package_network: bool = True
    coding_sandbox_allow_host_fallback: bool = False
    coding_sandbox_mem_limit: str = "1024m"
    coding_sandbox_nano_cpus: int = 1_000_000_000
    coding_sandbox_pids_limit: int = 128

    # Tool exposure mode for Singra AI: "legacy" (semantic routing + find_tools)
    # or "code_mode" (only 2 tools: `search` + `execute` inside isolated Docker sandbox).
    ai_tool_mode: str = "legacy"
    code_mode_timeout_seconds: float = 30.0

    # Enforce strict node RAM/disk capacity ceilings on provisioning/update (409 on overbook)
    strict_resource_capacity_guard: bool = False
    default_container_disk_limit_gb: int = 20

    # Route local node container/filesystem/quota mutations through local msm-agent (3-user isolation)
    local_agent_required: bool = False

    # Allowed OCI image registries for blueprints (comma-separated; "*" allows any registry)
    allowed_image_registries: str = (
        "docker.io,ghcr.io,lscr.io,mcr.microsoft.com,quay.io,gcr.io,public.ecr.aws,registry.gitlab.com"
    )

    model_config = SettingsConfigDict(
        env_prefix="MSM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()

# Harte Fail-Fast für schwachen Default (Security-Finding #14): verhindert JWT-Forgery in Prod bei vergessener .env.
# Dev (debug=True) erlaubt Default für schnellen Start; Prod (debug=False) bricht sofort.
if (
    not settings.secret_key
    or len(settings.secret_key) < 32
    or settings.secret_key == "change-me-in-production-please-use-a-256-bit-key"
) and not settings.debug:
    raise RuntimeError(
        "CRITICAL SECURITY: MSM_SECRET_KEY (or secret_key) must be overridden with a strong >=32 char value in production. "
        "Empty, weak or default placeholder allows JWT forgery. Set in .env or env (prefixed MSM_)."
    )

# Harte Fail-Fast für unkonfigurierten panel_url in Production.
# Hintergrund: panel_url treibt OAuth-redirect_uri, E-Mail-Links (Password-Reset,
# OAuth-Link-Bestaetigungen) und CORS. Mit dem http://localhost-Default in Prod
# wuerden OAuth-Callbacks gegen einen falschen Host laufen, E-Mails zeigen auf
# localhost, und Browser wuerden Mixed-Content-Fehler werfen. install.sh setzt
# panel_url aus der Domain — wenn es nicht gelaufen ist oder .env verloren
# ging, bricht die App hier sauber ab statt spaet in der OAuth-Flow.
# Tests setzen debug=True via conftest und ueberschreiben panel_url explizit.
if settings.panel_url == "http://localhost" and not settings.debug:
    raise RuntimeError(
        "CRITICAL: MSM_PANEL_URL is the 'http://localhost' default in production. "
        "Set it to your HTTPS panel URL via .env or env (prefixed MSM_). "
        "The install.sh script writes it automatically on first install. "
        "Default would break OAuth redirect_uri, email links and CORS."
    )


# Feste Origins der Desktop-App (Smart System, Tauri v2): Windows-WebViews
# melden sich mit http(s)://tauri.localhost, macOS/Linux mit tauri://localhost.
# Bedingungslos erlaubt, weil nur Tauri-WebViews diese Origins erzeugen — ein
# Browser kann sie nicht vortaeuschen, und wer den Origin-Header ausserhalb
# eines Browsers faelscht, unterliegt CORS ohnehin nicht. In die CSP des
# Panels gehoeren sie nicht (main.py filtert sie aus connect-src heraus).
TAURI_ORIGINS = (
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
)


def is_localhost_origin(origin: str | None) -> bool:
    """Prüft, ob eine Herkunft auf localhost, 127.0.0.1 oder [::1] zeigt (beliebiger Port, HTTP oder HTTPS)."""
    if not origin:
        return False
    from urllib.parse import urlparse
    try:
        parsed = urlparse(origin)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").lower()
    return hostname in ("localhost", "127.0.0.1", "::1", "[::1]")


def is_localhost_origin_allowed(origin: str | None) -> bool:
    """Darf ein Request von einer lokalen Herkunft das Backend ansprechen?

    Gesteuert über die Panel-Einstellung `allow_localhost_connections` (Standard: aus).
    Im lokalen Debug-Modus (settings.debug) zusätzlich aktiv.
    """
    if not is_localhost_origin(origin):
        return False

    try:
        from services.panel_settings_service import PanelSettingsService
        if PanelSettingsService.get("allow_localhost_connections", "false") == "true":
            return True
    except Exception:
        pass

    try:
        if getattr(settings, "debug", False):
            return True
    except Exception:
        pass

    return False


def get_cors_origins() -> list[str]:
    """Explizite CORS allowlist: panel_url + MSM_CORS_ALLOWED_ORIGINS + Dev-Defaults.

    Kein Wildcard. Credentials (Cookies) erfordern exakte Origins.
    """
    origins: list[str] = []
    panel = (settings.panel_url or "").rstrip("/")
    if panel:
        origins.append(panel)

    extra = (settings.cors_allowed_origins or "").strip()
    if extra:
        for part in extra.split(","):
            o = part.strip().rstrip("/")
            if o:
                origins.append(o)

    origins.extend(TAURI_ORIGINS)

    if settings.debug:
        for dev in (
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:1430",
            "http://127.0.0.1:1430",
            "http://localhost",
            "http://127.0.0.1",
        ):
            origins.append(dev)

    # Deduplizieren, Reihenfolge behalten
    seen: set[str] = set()
    result: list[str] = []
    for o in origins:
        if o not in seen:
            seen.add(o)
            result.append(o)
    return result


def _is_ip_address(val: str) -> bool:
    """Prueft ob val eine IPv4- oder IPv6-Adresse ist (auch mit Klammern oder fuehrendem Punkt)."""
    cleaned = val.strip("[]").lstrip(".")
    try:
        ipaddress.ip_address(cleaned)
        return True
    except (ValueError, AttributeError):
        return False


def get_effective_cookie_domain() -> str:
    """Return the cookie domain to use for OAuth state cookie and auth cookies.

    If MSM_COOKIE_DOMAIN is explicitly set in .env / env, use it (override).
    Otherwise derive from MSM_API_URL (falling back to MSM_PANEL_URL for legacy
    installations) using the same parent-domain logic that install.sh used for
    the DOMAIN at first install (or on reinstall "keep").

    Split hosting requires the response host, not the separately hosted
    frontend, to own the cookie Domain attribute.

    Special cases:
    - localhost / 127.0.0.1 (any port): return "" → no Domain attr (host-only cookie)
    - IPv4 / IPv6 addresses: return "" → no Domain attr (RFC 6265: Domain on IP is invalid and rejected by browsers)
    - ports are always stripped (Domain= must not contain :port)
    - single-label hostnames without dot: return "" (host-only)
    """
    explicit = getattr(settings, "cookie_domain", None)
    if explicit:
        explicit_clean = explicit.strip()
        if (
            explicit_clean in ("localhost", "127.0.0.1", "::1", "none", "")
            or _is_ip_address(explicit_clean)
            or "." not in explicit_clean.lstrip(".")
        ):
            return ""
        return explicit_clean

    public_api_url: str = (
        getattr(settings, "api_url", "")
        or getattr(settings, "panel_url", "")
        or ""
    )
    if not public_api_url:
        return ""

    # robust host extraction (strip scheme, path, port)
    if "://" in public_api_url:
        host = public_api_url.split("://", 1)[1].split("/", 1)[0]
    else:
        host = public_api_url.split("/", 1)[0]
    host = host.split(":", 1)[0].strip().lower()

    if not host:
        return ""

    # loopback / local dev or any IP address: never set Domain (browsers + TestClient are strict;
    # host-only cookie is correct and prevents cookie rejection on IP hosts per RFC 6265)
    if host in ("localhost", "127.0.0.1", "::1") or _is_ip_address(host):
        return ""

    # single-label hostnames (e.g. "intranet" without dots): host-only cookie
    if "." not in host:
        return ""

    # parent domain logic (mirrors original install.sh derivation):
    # "msm.mauntingstudios.de" → ".mauntingstudios.de"
    # "app.example.com" → ".example.com"
    # "example.com" → ".example.com"
    if host.count(".") >= 2:
        return "." + host.split(".", 1)[1]
    return "." + host
