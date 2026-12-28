# Self-Hosting & Deployment Guide (Summary)

> [!NOTE]
> **Kanonische Dokumentation:** Die vollständige, kanonische Betriebsdokumentation befindet sich auf Deutsch unter [docs/de-docs/self-hosting.md](de-docs/self-hosting.md) (im Panel unter `/docs/self-hosting`).
> Diese englische Fassung dient als zusammenfassender Überblick („Summary“) der Architektur und Deployment-Artefakte.
> PostgreSQL 16 ist die einzige unterstützte Panel-Runtime-Datenbank.

This guide is an operational summary for deploying, configuring, and maintaining the Maunting Service Manager (MSM) ecosystem. For the authoritative, comprehensive documentation (including MSS, Pontis, Search, Vault Cloud, DB Encryption, AI, Voice, E2EE, Push Notifications, and Kubernetes), refer to the German canonical manual at [docs/de-docs/self-hosting.md](de-docs/self-hosting.md). While the repository is structured as a monorepo, its architectural components are built and packaged as decoupled, modular deployment artifacts.

The documents sidecar is installed as one process. Its exclusive startup lock is stored in `$MSM_DIR/data/docs-sidecar/docs-sidecar.lock`; collaborative state remains process-local, so running multiple instances is unsupported.

---

## Architecture Overview

A production MSM deployment consists of a centralized **Control Plane** (the Web Panel) and one or more **Worker Nodes**:

```mermaid
flowchart TD
    subgraph ControlPlane["Control Plane (Panel Server)"]
        WebUI["Web Frontend (Vite / React)"]
        BackendAPI["FastAPI Backend & Orchestrator"]
        Postgres[("PostgreSQL 16 (Panel Runtime)")]
        Redis[("Redis (Pub/Sub & Cache)")]
        DISSidecar["DIS Sidecar (AI Inference)"]
        DocsSidecar["Docs Sidecar (Realtime Collab)"]
        LiveKit["LiveKit Sidecar (Voice/WebRTC)"]
        WeatherSidecar["Weather Sidecar (DWD & Forecasts)"]
        LocalAgent["Local Worker Agent"]
    end

    subgraph ClientLayer["Clients & Endpoints"]
        Browser["Pontis Web Browser"]
        Desktop["MSM Smart System Desktop"]
        Mobile["Android Mobile App (Widgets)"]
    end

    subgraph WorkerNodes["Distributed Infrastructure"]
        Node1["Worker Node 01 (Rootless Docker)"]
        Node2["Worker Node 02 (Rootless Docker)"]
        NodeN["Worker Node N (Rootless Docker)"]
    end

    ClientLayer -->|HTTPS / WSS| WebUI
    ClientLayer -->|REST / WebRTC| BackendAPI
    BackendAPI --> Postgres
    BackendAPI --> Redis
    BackendAPI --> DISSidecar
    BackendAPI --> DocsSidecar
    BackendAPI --> LiveKit
    BackendAPI --> WeatherSidecar
    BackendAPI -->|mTLS + TLS Pinning| LocalAgent
    BackendAPI -->|mTLS + TLS Pinning| Node1
    BackendAPI -->|mTLS + TLS Pinning| Node2
    BackendAPI -->|mTLS + TLS Pinning| NodeN
```

### Component Roles

| Component | Responsibility | Repository Requirement |
| :--- | :--- | :--- |
| **Panel / Control Plane** | Backend orchestrator, DIS sidecar, docs sidecar, LiveKit sidecar, Weather sidecar, Panel PostgreSQL, Vite frontend, and local worker agent. | No. The production release archive `msm-panel-<VERSION>.tar.gz` contains only the required services. |
| **Separate Frontend** | Pre-built static Vite bundle served via Caddy, Nginx, or CDN. | No. `msm-frontend-<VERSION>.tar.gz` is sufficient. |
| **Remote Worker Nodes** | Worker agent, rootless Docker engine, TLS termination, and node-local game server data. | No. Nodes fetch their self-contained agent archive directly from the control plane during enrollment (weder einen Repository-Clone noch manuelles Kopieren). |

---

## System Requirements

- **Operating System:** Ubuntu 22.04 LTS / 24.04 LTS or Debian 12 (Bookworm) recommended.
- **CPU & RAM:**
  - *Minimal (Control Plane only):* 2 vCPUs, 4 GB RAM, 20 GB SSD storage.
  - *Recommended (Control Plane + Local Instances):* 4+ vCPUs, 8–16 GB RAM, NVMe storage.
  - *Remote Nodes:* Dependent on hosted game workloads (e.g., Ark, Minecraft, Palworld).
- **Network & DNS:** A fully qualified domain name (FQDN, e.g. `panel.example.com`) with DNS A/AAAA records resolving to the server. Ports `80/tcp` and `443/tcp` must be open for automatic Let's Encrypt TLS issuance via Caddy.

---

## Recommended Quickstart Installation

Run the unified bootstrap script on your fresh server with root privileges:

```bash
curl -fsSL https://raw.githubusercontent.com/mauntingstudios/maunting-service-manager/main/scripts/bootstrap.sh \
  | sudo bash -s -- --domain panel.example.com
```

### What the Bootstrap Does Automatically

1. **Package Verification:** Downloads `msm-panel-<VERSION>.tar.gz` from the latest GitHub release and verifies its cryptographic hash against `SHA256SUMS`.
2. **System Dependencies:** Installs required runtime dependencies (`curl`, `tar`, `python3`, `git`, `caddy`, `postgresql`, `redis`, `docker.io`).
3. **Database Configuration:** Configures a dedicated, unprivileged PostgreSQL database and role (`msm`), enforcing secure authentication.
4. **Rootless Docker:** Configures user namespaces and rootless Docker to ensure hosted containers execute without host root privileges.
5. **Systemd Services:** Registers and enables systemd service units for the FastAPI backend, sidecars, and local agent.
6. **TLS Reverse Proxy:** Configures Caddy to reverse-proxy traffic to the internal backend and frontend while provisioning automatic SSL certificates and enforcing an outer `request_body { max_size 128MB }` limit (the backend middleware enforces tighter per-route limits such as 16 MiB default, 9 MiB for `/api/vault/blind-sync`, and 112 MiB for file uploads).

### Resuming a Partial Installation

If an installation attempt is interrupted after creating the database role but before completing the environment configuration, resume safely without wiping existing data:

```bash
sudo bash install.sh --simple --domain panel.example.com --resume-partial
```

> [!NOTE]
> PostgreSQL 16 is the sole supported runtime database for the MSM panel. Legacy SQLite deployments are not supported and must be migrated prior to upgrading.

---

## Release Artifacts

The automated GitHub release pipeline publishes modular release archives for every tagged version (`v*`):

- `msm-panel-<VERSION>.tar.gz`: Complete Control Plane bundle (backend, sidecars, frontend, agent bootstrap, installation scripts).
- `msm-frontend-<VERSION>.tar.gz`: Pre-built static UI assets (`frontend/dist`) and configuration templates.
- `msm-agent-<VERSION>.tar.gz`: Standalone worker agent package for air-gapped or automated node enrollment.
- `SHA256SUMS`: Cryptographic checksums of all release archives.

---

## Connecting Remote Worker Nodes

Remote nodes allow you to scale server hosting across multiple physical or virtual hosts from a single panel.

1. Navigate to **Infrastructure → Nodes → Add Node** inside the MSM web panel.
2. Enter the node's hostname, public IP, and allocated port range.
3. The panel generates a one-line enrollment token:

```bash
curl -fsSL https://panel.example.com/api/agent/bootstrap.sh \
  | sudo bash -s -- --token <ENROLLMENT_TOKEN> --fingerprint <PANEL_TLS_FINGERPRINT>
```

### Security & Isolation Model

- **Three-User OS Privilege Separation:** On Linux hosts, MSM isolates components across `msm` (Control Plane API/Worker, DIS, `.env` configs `0600`), `msm-agent` (host agent with narrow `sudoers` access to `/usr/local/sbin/msm-iptables` and `/usr/local/sbin/msm-quota`), and `msm-docker` (rootless Docker daemon and workloads), sharing server directories via group `msm-servers` (`0710`).
- **Systemd QoS Slices & Control-Plane HA:** `msm-control.slice` reserves memory and protects PostgreSQL (`max_connections = 250`, `OOMScoreAdjust=-900`), hardened Redis (`requirepass`, dangerous commands renamed), `msm-panel` (2–4 Uvicorn workers in `MSM_WORKER_MODE=api`), and singleton `msm-worker` (`MSM_WORKER_MODE=worker`). `msm-workloads.slice` caps the `msm-docker` user slice below `MSM_HOST_RESERVED_RAM_MB` (`OOMScoreAdjust=+300`). Even if a game container stalls or crashes, control-plane APIs stay responsive.
- **Mutual TLS with Fingerprint Pinning:** Remote nodes communicate exclusively over encrypted TLS. During enrollment, the worker permanently pins the Control Plane's TLS certificate fingerprint, preventing Man-in-the-Middle (MitM) attacks.
- **Zero Inbound Node Ports Required:** The agent exposes its control port only to the panel. Remote nodes do not require open management ports to the public internet.
- **Rootless Container, Network & Disk Containment:** All game instances run under rootless `msm-docker` (`cap-drop=ALL`, `no-new-privileges`, `icc=false`, `DOCKERD_ROOTLESS_ROOTLESSKIT_DISABLE_HOST_LOOPBACK=true`, AppArmor `msm-container-default`, sysctl hardening, optional `--with-gvisor` `runsc`), per-server disjoint `/29` networks with `msm-iptables` host/netns egress filtering, image registry allowlists, strict host capacity guards, and hard disk quotas via `msm-quota` (`prjquota` or loopback fallback).

---

## Storage & Vault Architecture

<a id="tresor-cloud-dateien-im-tresor"></a>

### Encrypted Vault Storage

MSM includes an integrated Zero-Knowledge Vault for managing configuration files, credentials, secrets, and private game data.

- Encrypted vault binary blobs are stored on disk as `vault-blobs` under `/opt/msm/vault-blobs`.
- File content is encrypted client-side or at the API boundary using AES-256-GCM before reaching the database.
- **Backup Policy:** The PostgreSQL snapshot contains vault metadata and key derivations, but file blobs reside on the filesystem. Always include `/opt/msm/vault-blobs` in your daily host backup schedules.

---

## Splitting an All-in-One Deployment

To split an existing single-host deployment across multiple nodes, execute the migration helper:

```bash
sudo /opt/msm/helper-scripts/migrate-panel-components.sh
```

---

## Database Management & Studio

<a id="postgresql-datenbanken-und-das-studio"></a>

MSM features an integrated, browser-based Database Studio for managing application databases without external tools like phpPgAdmin or pgAdmin:

- **Isolated Server Databases:** Servers can be provisioned with dedicated PostgreSQL databases. Each database operates with separate credentials and strict schema isolation.
- **Direct Web Studio:** Inspect tables, view records, run diagnostic SQL queries, and import/export database dumps directly from the server dashboard.
- **Privilege Separation:** Diagnostic queries run strictly under the unprivileged database user assigned to the server, never with PostgreSQL superuser permissions.

---

## Hoster & Store Integration

<a id="hoster-and-shop-integration"></a>
<a id="hoster--und-shop-anbindung-optional-phase-6"></a>

MSM provides a dedicated API contract for external billing platforms (WHMCS, Blesta, custom e-commerce stores) to automate server lifecycles:

- **Desired State Model:** Billing platforms declare target states (provision, suspend, resume, terminate) rather than low-level operational commands, guaranteeing idempotency.
- **Granular RBAC:** Integration API keys inherit the exact access profile of their assigned service user.
- **Single Sign-On (SSO):** Customers can access their provisioned servers via cryptographically signed one-click handoff tokens without secondary passwords.
- **Detailed Reference:** See [Hoster API Reference](hoster-api.md) for full endpoint specifications, webhook signatures, and implementation examples.

---

## Credentials & Multi-Tenancy

<a id="zugangsdaten-panelweit-pro-benutzer-pro-server-phase-7"></a>

MSM structures credentials across three strict isolation layers:

1. **Panel-Wide Credentials:** System-level API keys (e.g. Anthropic, OpenAI, OpenRouter, ElevenLabs, DWD, weather providers) managed exclusively by Root administrators.
2. **User Credentials:** Personal API tokens, SSH keys, and encrypted vault secrets owned by individual accounts.
3. **Server Credentials:** Instance-specific environment variables, database passwords, and webhook secrets bound to a single container instance.

---

## AI Engine & Low-Latency Voice Mode

<a id="sprachmodus-mit-der-ki-reden"></a>

MSM integrates a native AI orchestration layer designed for server operations, automated troubleshooting, and interactive voice control:

- **Dual Voice Pipeline:** Supports traditional chained pipelines (Speech-to-Text → LLM → Text-to-Speech) as well as bidirectional, low-latency OpenAI Realtime over WebRTC.
- **Guardian Security Boundary:** All autonomous tool execution (restarting containers, editing configuration files, inspecting log streams) requires evaluated permissions. High-risk operations require explicit administrative approval.
- **Safe Key Isolation:** LLM and speech provider API keys reside strictly on the backend and are never transmitted to client browsers or mobile devices.

---

## Local & Self-Hosted AI Endpoints (Custom Provider)

Operators who prefer running models on their own hardware instead of commercial APIs can add **Custom / Lokal (Ollama, vLLM, LM Studio, Whisper)** (`provider_kind="custom"`) under **Settings → AI → Providers**:

- **Supported Targets & Protocols:** Connects Ollama, LM Studio, llama.cpp, vLLM, SGLang, Anthropic-compatible gateways, and Speaches / Whisper STT via `chat_completions`, `responses`, or `anthropic_messages`, plus `<think>...</think>` stream splitting (`custom_reasoning_dialect="think_tags"`).
- **Live Catalog & Nullable Overrides:** Fetches `/models` directly (`custom:<provider_id>` cache or `/api/ai/settings/providers/custom-models-preview` before saving) while letting operators override missing `custom_context_tokens`, `custom_max_output_tokens`, and `custom_supports_vision` (`auto` / `true` / `false`).
- **Whisper STT Without Realtime:** Standard Whisper transcription via `POST /audio/transcriptions` (`multipart/form-data`) works normally. Native bidirectional Realtime Voice (`OpenAI Realtime` / `Gemini Live` over WebRTC) is excluded because no vendor-neutral local streaming standard exists.
- **SSRF Protection & Private Opt-In (`backend/services/ai_custom_ssrf.py`):** Client browsers never see `custom_base_url` or stored credentials and never connect directly to GPU hosts. Loopback, LAN (`10/8`, `172.16/12`, `192.168/16`), CGNAT/Tailscale (`100.64.0.0/10`), IPv6 ULA (`fc00::/7`), and local hostnames are blocked by default unless `MSM_AI_CUSTOM_ALLOW_PRIVATE_ENDPOINTS=true` is set in `backend/.env`. Public targets require HTTPS unless `MSM_AI_CUSTOM_REQUIRE_HTTPS=false`. Link-local/IMDS (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::/112`), multicast, unspecified, 6to4/Teredo, IPv4-mapped IPv6 bypasses, and redirects remain blocked unconditionally, with per-request DNS resolution and IP pinning (`PinnedAsyncTransport`). Changing `custom_base_url` wipes the stored API key automatically on save.

---

## Weather Sidecar & Mobile Widgets

The self-hosted Weather Sidecar provides hyper-local weather data and official severe weather warnings:

- **Forecast Pipeline:** Retrieves forecast data via NOAA GFS and worldwide open weather APIs.
- **Official Severe Weather Warnings:** Directly integrates with official meteorological alerts (Deutscher Wetterdienst / DWD for Germany).
- **Mobile Home Screen Widget:** Powers the Android Home Screen Widget in 2×2 compact format, displaying live temperature, weather icons, hourly forecast pills, and severe warning banners with scoped authentication tokens.

---

## Docs Sidecar (Realtime Collaboration)

The documents module edits texts together in realtime. The Node process `docs-sidecar` holds the shared Yjs document state (Hocuspocus WebSocket), applies AI edits, and renders exports. Without it the module stays dark.

- **Ports (loopback only):** `8100` WebSocket, proxied by Caddy at `/api/docs/collab`; `8101` internal HTTP API, never proxied (`/internal/*` stays on the server).
- **Secrets:** `MSM_DOCS_SIDECAR_TOKEN` and `MSM_DOCS_COLLAB_SECRET` must match in `backend/.env` and `docs-sidecar/.env`; install/update generate missing values. `MSM_DOCS_SIGNING_SECRET` is read by the backend only and belongs in `backend/.env`.
- **Service:** `msm-docs-sidecar.service`, exactly one instance (process-local collab state).
- **Release:** shipped in the panel tarball under `docs-sidecar/` (`server.mjs`, `package.json`, `package-lock.json`); verified on every build.
- **Project Wiki:** The optional AI project wiki (`ai.projects.wiki`, off by default per project) reuses `docs-sidecar` when teams co-edit a Knowledge Card via Maunting Docs (`docs_enabled` required). Without `docs-sidecar`, workspace storage (`.singra/wiki/`), Markdown editing, Mermaid diagrams, worker generation, and semantic search via `ai_embedding_service` remain available.

---

## E-Invoice Toolchain (Factur-X / PDF/A-3 and KoSIT Validator)

For the native shop, `install.sh` and `update.sh` provision the system tools required to embed Factur-X CII XML into PDF/A-3b containers and validate XRechnung documents:

- **System packages (`apt-get`):** `ghostscript`, `default-jre-headless` (Java 11+), `unzip`, and `icc-profiles-free`.
- **Pinned artifacts (`backend/scripts/fetch_einvoice_toolchain.py`):** Installs SHA-256-verified releases of the KoSIT Validator (`v1.6.3`), XRechnung `3.0.2` validation configuration (`v2026-08-31`), and veraPDF Greenfield CLI (`1.30.4`) under `/opt/msm/backend/tools/einvoice/` during setup and updates. Archive extraction rejects path traversal and symlinks.
- **No runtime downloads & fail-closed reporting:** The panel never downloads binaries during runtime. In air-gapped environments, setup/updates emit a warning and continue; the shop still issues human-readable PDFs alongside XRechnung XML, and never claims PDF/A-3 compliance unless veraPDF validates the output (`GET /api/shop/admin/einvoice-toolchain`, `POST /api/shop/admin/invoices/{id}/validate`).

---

## Monitoring & Public Status Pages

The monitoring module (Phase 4) and its operations are documented in [monitoring.md](monitoring.md) (canonical German edition: [de-docs/monitoring.md](de-docs/monitoring.md)). Operational points for existing installations:

- **Migrations:** `20261216_03`, `20261216_04`, `20261216_05`, `20261217_01`, `20261217_02` and `20261217_03` run automatically at panel start through the schema manager and after updates; back up PostgreSQL before updating.
- **Caddy & access logs:** the main site needs `handle /status*` and `handle /s/*` proxied to `localhost:8000` plus `log { output discard }`; `StatusAccessLogFilter` in `backend/main.py` also suppresses `uvicorn.access` entries for public status paths, and all requests on custom status hosts (domains and subdomains), so visitor IPs are not written to `journald`. `update.sh` does not rewrite the site, but adds missing `handle /status*` and `handle /s/*` blocks during an update: it backs up the file first, validates the configuration with `caddy validate` and reloads Caddy. Existing custom blocks and status domain entries stay unchanged. If `log { output discard }` is missing, the update only warns. Rerun `install.sh` with the same parameters to regenerate the site. Custom status domains get separate vhosts under `/etc/caddy/conf.d/` managed by the panel through `/usr/local/sbin/msm-caddy`.
- **Scheduler:** in worker mode the jobs `global_monitoring_operator_checks` (30 s), `global_monitoring_rollups` (hourly at minute 5 UTC), `global_monitoring_retention` (daily 03:30 UTC) and `global_maintenance_windows` (30 s) run in `msm-worker`.
- **Email:** email alerts need configured SMTP (`smtp_host`, `smtp_user`) or a Resend API key (`resend_api_key`); otherwise deliveries are logged as failed with `email_not_configured`. Discord webhooks need outbound HTTPS to Discord.
- **Domain management:** Custom domains are verified and assigned centrally in Profile → Domains (`/api/domains*`). The global permission `domains.manage` controls access; quotas follow `pass_plans.max_domains` (Pass on) or `role_domain_quotas` (Pass off); the owner stays unlimited. Domains are verified via TXT `_msm-verify.<domain>` (`msm-verify=<token>`); assignments for server web, server connection, AI project production and status pages additionally require a matching A record. Migrations `20261217_02` and `20261217_03` create the tables and migrate existing status domains.
- **Operator base domain DNS/TLS:** wildcard DNS and wildcard TLS for `<slug>.<basisdomain>` are **not** automatic. The operator must point `*.<basisdomain>` at the panel and configure Caddy for a valid wildcard or on-demand certificate. The operator base domain (`monitoring_status_base_domain`) has no fallback to `cloudflare_default_zone`; the default Cloudflare zone only applies to Cloudflare DNS records such as game subdomains. Custom domains require TXT `_msm-verify.<domain>` and an A record on a panel IP; after verification the panel writes the Caddy vhost and Caddy issues the certificate for that domain.

---

## Maintenance & Updates

### Upgrading the Control Plane

Updates can be performed automatically via the panel interface (**System Settings → Updates**) or from the command line:

```bash
cd /opt/msm
sudo ./scripts/update.sh
```

The update banner and endpoints require the `panel.settings.write` permission (the owner always has it). The panel triggers `update.sh` through the systemd unit `msm-panel-update.service` (own cgroup, so the panel restart does not kill the updater) and `update.sh` writes its progress (`running`/`success`/`error`) to `/opt/msm/backend/.update-status.json`. The node update sends the agent package to remote nodes; the local agent is updated together with the panel.

The updater pulls the latest tested release archive, verifies checksums, runs database migrations idempotently, restarts systemd service units, and performs health-check verifications.

### Desktop & Mobile Client Updates

- **Windows Desktop App:** Automatically updates silently in the background via Velopack using signed release feeds (`releases.pontis.json` and `releases.mss.json`).
- **Android App:** Delivers APK updates verified against the SHA-256 manifest.

---

## Observability, Logging & Error Tracking

MSM provides structured logging, correlation IDs, Prometheus metrics, and optional Sentry/GlitchTip integration across backend and frontend.

### Log Format & Correlation

- `MSM_LOG_LEVEL`: Log level (`CRITICAL`, `ERROR`, `WARNING`, `INFO`, `DEBUG`). Default is `WARNING`.
- `MSM_LOG_FORMAT`: Output format. Defaults to `text` for readable systemd journal entries. Set to `json` for structured JSON logs with timestamps, `X-Request-ID`, module name, and severity (compatible with Vector, Loki, and ELK).
- Every HTTP request receives or inherits an `X-Request-ID` header, which is attached to log lines, error envelopes, and metrics.

### Error Tracking (Sentry / GlitchTip)

- `MSM_SENTRY_DSN`: Backend Sentry DSN. Unhandled server errors (HTTP 500) are forwarded with automatic PII scrubbing (passwords, auth headers, tokens, and cookies are scrubbed prior to dispatch).
- `VITE_SENTRY_DSN`: Frontend Sentry DSN (configured during frontend build or environment). The frontend error reporter forwards uncaught React exceptions and window errors.

---

## AI Tool Mode (`Legacy` vs. `Code Mode`)

Operators choose panel-wide under **Settings → AI → Agent & safety limits** (or via `MSM_AI_TOOL_MODE=legacy|code_mode`):

- **Legacy (Semantic routing, default):** Pre-selects relevant tools semantically into the prompt. Requires no Docker sandbox and works immediately.
- **Code Mode (`search` + `execute`):** Exposes only two tools (`search` and `execute`). The model discovers all allowed built-in and MCP tools (without the legacy 8-tool per-server cap) and runs Python inside an isolated offline Docker sandbox (`network_mode="none"`, `read_only=True`, `user=65534:65534`, `cap_drop=["ALL"]`, `no-new-privileges`, OCI `seccomp`, no host volumes, no secrets). Keeps prompt caching stable and lowers token cost on long tasks.
- **Security:** RBAC, autonomy rules, `always_confirm` approvals, secret redaction, and `untrusted` wrapping remain strictly enforced on the backend in both modes. Without an active container runtime, `execute` fails closed (no host fallback).
- **Production multi-tenant recommendation:** Standard `runc` shares the host kernel. For multi-tenant commercial hosting, install **gVisor (`runsc`)** or **Kata** and set `MSM_CODING_SANDBOX_RUNTIME=runsc` (or `MSM_DEFAULT_UNTRUSTED_RUNTIME=runsc`). When running on `runc`, the panel logs a one-time warning.

See the canonical German guide in `docs/de-docs/self-hosting.md` for full details.

---

## Diagnostics & Troubleshooting

| Issue | Diagnostic Command | Resolution |
| :--- | :--- | :--- |
| **Backend API Inactive** | `sudo systemctl status msm-backend` | Check logs with `sudo journalctl -u msm-backend -n 50 -e`. Verify database connection parameters in `/opt/msm/backend/.env`. |
| **Agent Disconnected** | `sudo systemctl status msm-agent` | Ensure rootless Docker daemon is running: `systemctl --user status docker`. Verify panel TLS fingerprint matches. |
| **TLS Certificate Failure** | `sudo systemctl status caddy` | Ensure ports 80 and 443 are not blocked by firewall rules (`ufw status`) and DNS A record correctly resolves to server IP. |
| **Database Connection Refused** | `sudo -u postgres psql -c '\l'` | Verify PostgreSQL service is active: `sudo systemctl status postgresql`. Ensure `msm` database user exists. |
