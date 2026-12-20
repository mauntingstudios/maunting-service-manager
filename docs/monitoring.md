# Monitoring, Maintenance Mode and Public Status Pages

This reference covers the Phase 4 monitoring module: what it checks, which
switches and permissions exist, how pass tiers set quotas, how maintenance mode
works for customers and operators, and how public status pages and custom
domains are operated. The canonical German edition is
[docs/de-docs/monitoring.md](de-docs/monitoring.md).

The module has two scopes that share the same tables, probe pipeline, alert
logic and status-page renderer:

- **Operator monitoring** (`monitoring_operator_enabled`): checks the panel
  infrastructure (core services, active modules, nodes) and publishes the
  operator status page at `/status`.
- **Customer monitoring** (`monitoring_customer_enabled`): checks targets on
  customer servers through the Guardian and publishes one status page per
  account at `/s/<slug>`.

Both switches default to `true` and can be turned off independently.

## What It Checks

### Operator Targets

The panel-side checker (`monitoring_operator_service`) derives managed operator
targets from the current panel and node state and syncs them idempotently into
`monitoring_targets` (`scope = operator`, stable `target_key`):

| Group | Checks |
| --- | --- |
| Panel core | Panel API/Web UI, PostgreSQL, DIS sidecar, disk reserve; Redis and `msm-worker` only when active |
| Modules | Maunting Search (SearXNG), Documents collab (Hocuspocus), Calls (LiveKit), Shop; only when the module is active. The shop is healthy only when its catalog and public policy are reachable in the panel process |
| Nodes | Agent heartbeat and Docker per node, plus reachability when `public_ping_url` is set |

Removed or disabled targets are switched off; history is kept. The worker
scheduler writes due checks every 30 seconds. The checker accepts only
`http`/`https` and TCP and uses SSRF protection with DNS pinning for HTTP/TCP
targets, so internal addresses stay blocked.

### Customer Targets and Agent Probes

Customer targets belong to a server (`scope = customer`, `server_id`, `user_id`)
and are compiled into the Guardian desired state (`monitoring_checks`).
Supported probe types are `http`, `tcp`, `udp_mapping`, `process`,
`minecraft_status`, `minecraft_query` and `source_query`. The compiled interval
is capped to the target owner's quota and the timeout is clamped to 1–30
seconds. HTTPS targets are not silently downgraded to HTTP. The Guardian
compiler skips them and the scheduler
(`global_monitoring_customer_panel_checks`, every 30 s) checks due HTTPS
targets panel-side through `run_panel_customer_https_checks` with SSRF
protection and DNS pinning (public addresses only, source `panel`). Successful
probes at 1000 ms or more count as `degraded`; samples pass through the same
alert evaluation and status incident logic as agent probes. With
`monitoring_customer_enabled` off, the Guardian payload contains no
`monitoring_checks`.

The agent returns probe samples during sync. The panel verifies that the target
belongs to the server and to `scope = customer`; foreign or deleted targets are
dropped. Duplicate samples with the same `sample_uid` are ignored.

### Rollups and Retention

Raw samples are condensed hourly into hourly values and daily values (successes,
failures, latency, maintenance minutes). Three settings control retention:

| Setting | Default | Range |
| --- | --- | --- |
| `monitoring_probe_retention_days` | 7 days | 1 to 3650 |
| `monitoring_hourly_retention_days` | 90 days | 1 to 3650 |
| `monitoring_daily_retention_days` | 365 days | 1 to 3650 |

Hourly values carry outage and maintenance intervals across the hour
boundary without counting time twice; the last sample before the evaluation
window is loaded as predecessor. Daily values weight average and p95 latency
only by successful probes (`success_count`), not by all probes. Daily
retention keeps exactly the configured number of calendar days (default 365).

The public uptime history on a customer page is additionally limited by the
account's `monitoring_uptime_history_days`; the operator page always shows 90
days.

## Switches, Settings and Permissions

### Settings

All values are panel settings, read through `/api/settings` and changed with
`panel.settings.write`:

| Key | Default | Purpose |
| --- | --- | --- |
| `monitoring_operator_enabled` | `true` | Operator monitoring, operator maintenance, `/status` |
| `monitoring_customer_enabled` | `true` | Customer monitoring, customer maintenance, `/s/<slug>` |
| `monitoring_alert_failure_threshold` | `3` | Failures before an outage is confirmed (1–100) |
| `monitoring_alert_recovery_threshold` | `2` | Successes before recovery (1–100) |
| `monitoring_alert_cooldown_seconds` | `300` | Minimum alert interval per target (0–86400) |
| `monitoring_maintenance_notifications_enabled` | `true` | Start and end notification per maintenance window |
| `monitoring_status_base_domain` | empty | Operator base domain for status page paths, automatic customer subdomains and server/shop subdomains; empty = path routes only (no fallback to `cloudflare_default_zone`) |
| `monitoring_status_auto_subdomain_enabled` | `false` | Wildcard DNS/TLS of the operator base domain confirmed; only then `<slug>.<zone>` becomes canonical |

A target or status page can override the three alert values with
`alert_failure_threshold`, `alert_recovery_threshold` and
`alert_cooldown_seconds`. Precedence is target, status page, global setting.

When a scope switch is off, its management routes answer `404` (read/create,
operator overview and status-page management) or `409` with
`monitoring_customer_disabled` or `monitoring_operator_disabled` (maintenance
start, schedule, end and cancel). The matching AI maintenance tools are neither
offered nor can proposals be created or executed for that scope. Public pages
of that scope return `404` with `noindex,nofollow`, as do embed and badge; the
sitemap omits the scope. Customer and operator maintenance also keep checking
the switch when a window is ended or cancelled. The other scope stays
available.

### Permissions

| Permission | Scope | Purpose |
| --- | --- | --- |
| `monitoring.status_page.manage` | global | Customer status page, domain, alert channels, delivery log and manual incidents |
| `monitoring.operator.manage` | global | Operator status page/domain, operator maintenance, free operator targets and incidents, operator alert channels, access during panel maintenance |
| `server.monitoring.manage` | server | Manage monitoring targets for a server |
| `server.maintenance.manage` | server | Start, schedule and end customer maintenance windows for a server |
| `ai.maintenance.manage` | global | Use AI maintenance tools (together with the matching domain permission) |
| `ai.monitoring.manage` | global | Use AI monitoring tools (incidents, targets, alert channels and status page, together with the matching domain permission) |

Owners bypass permission checks. Team delegation through `team_server_grants`
remains capped by the founder's direct permission: a member has
`server.monitoring.manage` or `server.maintenance.manage` only while the founder
holds the same permission directly on that server. If the founder loses it, the
delegation ends immediately. `/api/permissions/me` therefore includes effective
server permissions, including team delegation, in `server_keys`; the UI and
desktop app see the same permissions as the server endpoint.

`/api/monitoring/quota` requires only a signed-in account. Status-page and alert
routes additionally require the global permission; customers see only their own
channels and deliveries, and operator routes are limited to accounts with
`monitoring.operator.manage`. The operator maintenance overview
(`GET /api/monitoring/operator/maintenance`) includes the server and node
target lists needed by the UI, so `monitoring.operator.manage` alone suffices
for the operator maintenance screen without `nodes.read` or `servers.create`;
`/api/nodes` and `/api/servers` keep their own permissions.

### Role Fallback Without Passes

When `passes_enabled` is off, an account gets the most generous monitoring quota
of its roles (`RoleMonitoringQuota`). Without role values or a matching role the
account stays unlimited. Owners are always unlimited. Values are read and set
through `GET` and `PUT /api/roles/{role_id}/monitoring-quota` (`PUT` also needs
`roles.manage`); while passes are active, `PUT` answers `409` because only the
pass tier counts. Role administration shows these fields while passes are off;
with passes active it only shows the reference to pass tiers.

## Pass Tiers and Quotas

With passes active, the pass tier supplies the monitoring values:

| Tier | Minimum interval | Servers | Endpoints | Custom domain | Uptime history | Discord |
| --- | --- | --- | --- | --- | --- | --- |
| Free | 300 s | 2 | 2 | no | 7 days | no |
| Plus | 60 s | 5 | 5 | yes | 30 days | yes |
| Pro | 30 s | 15 | 15 | yes | 90 days | yes |
| Max | 15 s | unlimited | unlimited | yes | 365 days | yes |

The values live in the `pass_plans` columns
`monitoring_min_interval_seconds`, `monitoring_max_servers`,
`monitoring_max_endpoints`, `monitoring_custom_domain_enabled`,
`monitoring_uptime_history_days` and `monitoring_discord_alerts_enabled` and can
be edited in pass administration. Shop add-ons with category `monitoring` add
to `monitoring_max_servers` and `monitoring_max_endpoints` through
`extra_monitored_servers` and `extra_monitoring_endpoints`; unlimited stays
unlimited, and add-ons never lower the minimum interval.

An owner gets the unlimited quota (1 second minimum interval, no count limits,
custom domain, 365 days history, Discord). The minimum interval is enforced when
Guardian checks are compiled. `GET /api/monitoring/quota` reports the count
limits and feature flags together with the pass and switch state. Target
management enforces the limits on create: `monitoring_max_endpoints` counts all
customer targets of the account, `monitoring_max_servers` counts distinct
server IDs; a new server counts against the server limit. Violations are
rejected with `403` and a German message.

## Target Management, Incidents and Status Page Overrides

Customer targets are managed per server through these routes (permission
`server.monitoring.manage`, audit `monitoring.target.create/update/delete`):

- `GET`/`POST /api/monitoring/servers/{server_id}/targets`
- `PUT`/`DELETE /api/monitoring/servers/{server_id}/targets/{target_id}`

Allowed types are `http` (`http://` or `https://` only), `tcp`, `udp_mapping`,
`process`, `minecraft_status`, `minecraft_query` and `source_query`. Setting
`public_visible` links the target to the account's customer status page
(`status_page_id`) or removes the link; hidden targets keep being checked.
Operators create free check targets (`http` or `tcp`) through
`GET`/`POST /api/monitoring/operator/targets` and
`PUT`/`DELETE /api/monitoring/operator/targets/{target_id}` (permission
`monitoring.operator.manage`); `public_visible` links them to the operator
status page. Automatically managed targets with `target_key` are read-only
(`409`). The sync sets managed operator targets to `public_visible = true` and
links them to the operator page.

Status incidents are reachable through the API:

- `GET /api/monitoring/incidents?scope=customer|operator`
- `POST /api/monitoring/incidents` with `scope`, `title`, `summary`, `impact`
  and `status`
- `POST /api/monitoring/incidents/{incident_id}/updates` with `status` and
  `message`
- `DELETE /api/monitoring/incidents/{incident_id}` (same permission as
  resolving, audit `monitoring.incident.delete`)
- `DELETE /api/servers/{server_id}/incidents/{inc_id}` for Guardian incidents
  (permission `server.start` like resolving, audit `guardian.incident.delete`,
  change event `recovery`)

Customers need `monitoring.status_page.manage` and only see their own
incidents; operators need `monitoring.operator.manage`. Manual incidents are
linked to the matching status page and appear there like automatic incidents;
every change adds a timeline update and an audit entry
(`monitoring.incident.create/update`). Incidents can also be deleted in the UI
and via AI; deletion always requires confirmation and the same permissions as
resolving. Deletion removes dependent timeline updates and clears delivery
references; Guardian incidents are removed together with their delivery, AI
note and repair entries. Automatic incidents still come from
alert evaluation when a public target with a status page reaches the failure
threshold. The three alert values (`alert_failure_threshold`,
`alert_recovery_threshold`, `alert_cooldown_seconds`) can also be set per
status page through `PUT /api/monitoring/status-page` (or the operator route);
an explicit `null` removes the override.

## Maintenance Mode

A maintenance window (`monitoring_maintenance_windows`) suppresses alerts for
its scope, shows a maintenance badge on public status pages and keeps the
Guardian from healing or opening incidents. `operator_note` is internal and
never appears in public responses. Every maintenance action writes an audit
entry: `monitoring.maintenance.start`, `.schedule`, `.end` and `.cancel` with
`target_type = monitoring_maintenance_window` and the affected scope, target IDs
and restart flags. The entry carries the acting user for API and AI actions,
origin `direct` or `ai`, and origin `system` with no user for scheduler actions
(activation, automatic end and cancellation when a scope switch is off).

### Customer Maintenance for a Server

Required are `server.maintenance.manage` on the server and the customer switch.
Endpoints:

- `POST /api/monitoring/servers/{server_id}/maintenance/start`
- `POST /api/monitoring/servers/{server_id}/maintenance/schedule`
- `POST /api/monitoring/servers/{server_id}/maintenance/end`
- `GET /api/monitoring/servers/{server_id}/maintenance`

Optional fields are `title`, `public_reason`, `ends_at` and `restart_on_end`.
Starting the window stops the server immediately (lifecycle queue `stop`,
desired state `stopped`). The Guardian receives state `maintenance` with
`operation_id`, reason and optional end time; the 4-hour cap does not apply. The
server stays in maintenance until the window ends or `ends_at` passes. A
scheduled window must start in the future; overlapping windows return `409`.
Ending the window removes the badge and Guardian state; `restart` starts the
server afterwards. Customers only end their own windows; operator windows on
the same server stay hidden from them (`404`).

During the window, failed probes are stored as `maintenance` and trigger neither
an alert nor a public incident. The status page shows the maintenance badge,
title and public reason. On customer pages, server, node, component and panel
windows apply equally; the operator page resolves the server node and the
component mapping. If the latest probe remains a maintenance probe, both pages
keep showing `maintenance` instead of an outage. After the window ends, new
failed probes count normally again.

### Operator Maintenance

Operator maintenance requires `monitoring.operator.manage` and the operator
switch. It has four scopes:

- **Server**: `POST /api/monitoring/operator/maintenance/servers/{server_id}/start|schedule|end`
- **Node**: `.../nodes/{node_id}/start|schedule|end`; sets the node to
  `maintenance` and optionally stops its servers with `shutdown_servers`. On end,
  `restart_servers` starts them again. A scheduled node window stops the servers
  at activation when `shutdown_servers` is set and starts them again when the
  window expires when `restart_on_end` is set, matching a manual end with
  `restart_servers`.
- **Component**: `.../components/{component_key}/start|schedule|end` with
  `shop`, `search`, `docs` or `calls`. Module targets use the same mapping:
  `module:shop` → `shop`, `module:search` → `search`, `module:docs_collab` →
  `docs`, `module:calls_livekit` → `calls`. Alerts, probes, rollups and status
  pages all use this mapping.
- **Panel**: `.../panel/start|schedule|end`.

Operator end endpoints only match operator windows (`user_id IS NULL`), never
customer windows; customer AI tools only end their own windows.

Panel maintenance enables the drain with its own reason. Regular users and API
callers get `503` with `Retry-After` and JSON code `panel_maintenance`; HTML
requests get a maintenance page. Accounts with `monitoring.operator.manage`
continue through access cookie or Bearer token. Exempt are `/api/auth/*`,
`/api/health`, `/api/version`, `/api/monitoring/maintenance/public`, `/status*`,
`/s/*` and `/assets/*`, so public status pages and the public maintenance status
stay reachable. WebSocket connections (such as `/api/events/ws`) are rejected
for non-operators with close code `1013`; operators with
`monitoring.operator.manage` pass through the Bearer subprotocol as well.
Ending panel maintenance removes the drain.

The operator maintenance UI reads servers, nodes and windows from the overview
and needs only `monitoring.operator.manage`. Scheduled windows are shown with
status and time range and are cancelled instead of ended. End dialogs only
offer switches that have an effect: `restart` for an active server window,
`restart_servers` for an active node window, and no restart switches for
component or panel windows; planned windows show no switches. The maintenance
dialog offers `restart_on_end` only for server and node maintenance.

`GET /api/monitoring/maintenance/public` returns active and planned windows
without `operator_note`; the middleware uses the same snapshot. Anonymous
callers and operators only see operator, panel and component windows; signed-in
customers additionally see only their own server maintenance, never server IDs
or names of other accounts. The scheduler starts due and ends expired windows
every 30 seconds; if a scope is switched off meanwhile, due scheduled windows of
that scope are cancelled.

### Maintenance via AI

The AI uses three tools (`read_maintenance_windows` read-only; both write tools only through confirmation cards):

- `read_maintenance_windows` (`global_read`): lists active and scheduled windows according to permissions (`ai.maintenance.manage` together with `monitoring.operator.manage`, `panel.maintenance.access`, or `server.maintenance.manage`). Holders of `panel.maintenance.access` without `monitoring.operator.manage` only see panel windows without `operator_note`.
- `propose_server_maintenance` for customer servers (`start`, `schedule` with future `starts_at`, `end`, `cancel`); requires `ai.maintenance.manage`, `server.maintenance.manage` anywhere on a server, and the customer switch.
- `propose_operator_maintenance` for servers, nodes, components and the panel (`start`, `schedule` with future `starts_at`, `end`, `cancel`); requires `ai.maintenance.manage`, `monitoring.operator.manage`, and the operator switch. Exception: `scope="panel"` with `action="end"` or `"cancel"` also works while operator monitoring is off and is additionally allowed for holders of `panel.maintenance.access` (+ `ai.maintenance.manage`).

Both write tools are in `ALWAYS_CONFIRM_TOOLS` and always require a user click, even with autonomy or voice mode enabled. They are excluded from Guardian healing tools and scheduled AI tasks. The confirmation card displays action, scope, target, and `starts_at`/`ends_at`.

When starting or scheduling, `create_calendar_event` (`event_type` `server`/`node`, otherwise `personal`) and `create_note` can optionally invoke the existing calendar and notes services with their own permissions (`calendar.use`, `notes.use`). Missing permissions or side-effect errors never block or silently abort maintenance; the response returns an explicit warning. Recurrence is not part of `MonitoringMaintenanceWindow`.

### Monitoring via AI

For monitoring outside maintenance, the AI follows the same rules as the panel: it inherits only the signed-in user's permissions and acts only when both `ai.monitoring.manage` and the matching domain permission (`monitoring.operator.manage`, `monitoring.status_page.manage`, or `server.monitoring.manage`) plus the scope switch are active:

- `read_monitoring_overview` (`global_read`): reads status page, incidents, targets, alert channels, deliveries, and quotas for permitted scopes (operator and/or customer).
- `propose_monitoring_status_page`: proposes status page settings updates (title, description, visibility, alert thresholds) as well as setting, verifying, or removing a custom domain.
- `propose_monitoring_incident`: creates manual incidents, updates/resolves them (`investigating`, `identified`, `monitoring`, `resolved`), or deletes them (`action="delete"`, always confirmation-required, same permissions as resolving).
- `propose_guardian_incident_delete`: deletes a server's Guardian incident together with its delivery, AI note and repair entries; requires `ai.monitoring.manage` and `server.start`, the Guardian AI integration switched on, and is always confirmation-required (`immer_bestaetigen=True`).
- `propose_monitoring_target`: creates, updates, or deletes monitoring targets (free operator `http`/`tcp` targets or customer server targets; managed operator targets remain read-only).
- `propose_monitoring_alert_channel`: creates, updates, deletes, or tests email and Discord alert channels (Discord webhook URLs are never exposed in previews, logs, or responses).

All four write tools are marked `immer_bestaetigen=True` (confirmation card / batch confirmation, never autonomous) and execute the same backend service functions as `routers/monitoring.py`.

## Alert Channels and Delivery

Alerts are triggered by state changes, not by every failed probe. After
`monitoring_alert_failure_threshold` failures the outage is confirmed: an outage
alert is created and, if the target is publicly visible and linked to a status
page, a neutral automatic status incident is opened. After
`monitoring_alert_recovery_threshold` successes, recovery is sent and the
incident is resolved; a recovery message is delivered only when an outage
alert was actually sent before. A success with at least 1000 ms latency counts
as `degraded` and triggers the `degraded` event type on state change. Within
the cooldown no further outage alert is delivered for the same target; if the
outage lasts beyond the cooldown, the alert is sent once more. An automatic
incident is never duplicated. Active maintenance suppresses alerts and
incidents. Alert evaluation is serialized per target through the alert state;
an evaluation error does not discard an already stored probe.

Channels are managed through `/api/monitoring/alert-channels` (`scope=customer`
or `operator`), test messages through
`POST /api/monitoring/alert-channels/{id}/test`, and the log through
`GET /api/monitoring/alert-deliveries`. Event types are `outage`, `degraded`,
`recovery`, `maintenance_start`, `maintenance_end` and `test`; delivery states
are `pending`, `sent`, `failed` and `skipped`. Maintenance start and end are
notified once per channel and window when
`monitoring_maintenance_notifications_enabled` is on and a channel exists.

**Email.** Customers may only send to their own verified account address; the
API rejects foreign or unverified addresses. Operators may use any address.
Delivery requires configured email (SMTP with host and user, or a Resend API
key; `EmailService.is_configured`). Without configuration the delivery ends as
`failed` with `email_not_configured`; the alert stays visible in the log but is
not delivered. The UI shows known error codes in the delivery log as translated
messages; unknown technical values remain plain text.

**Discord.** The webhook must point to `discord.com/api/webhooks/` or
`discordapp.com/api/webhooks/`. The URL is stored encrypted and never returned
in responses, logs or the delivery log. Delivery re-checks the target and DNS
(SSRF and DNS rebinding protection). Customers can use Discord only when their
tier or role enables `monitoring_discord_alerts_enabled`; for operators the
owner quota applies. Deliveries make up to three attempts with backoff on `429`
and `5xx`; other `4xx` responses fail immediately.

## Public Status Pages

### Visibility and Routes

Status pages do not run as panel routes; they are public backend routes. The
customer area is visible in the panel only with the matching permission
(`monitoring.status_page.manage` or the server permission
`server.monitoring.manage` or `server.maintenance.manage`). The operator area
lives in the panel settings (switches, base domain, retention, alert thresholds)
and requires `monitoring.operator.manage`.

- Operator status page: `/status` (embed `/status/embed`, badge
  `/status/badge.svg`, stylesheet `/status/status.css`, plus `/status/robots.txt`
  and `/status/sitemap.xml`).
- Customer status page: `/s/<slug>`, and `/<server-id>/status` when linked to a
  publicly visible server.

Without a custom domain, a status page runs on the operator domain with a path
(operator base domain; for customers `/<server-id>/status`, otherwise
`/s/<slug>`). With a custom domain, it runs on the custom domain
(`https://<domain>/`). All public links point to the backend host that serves
the routes (`MSM_API_URL`, otherwise `MSM_PANEL_URL`).

### Operator Page

The operator page is served at `/status` and uses branding (name, logo, tagline)
from the existing branding system. It also provides:

- `/status/embed` as an embeddable view (no `X-Frame-Options`,
  `frame-ancestors *`, `noindex`)
- `/status/badge.svg` as a self-hosted SVG badge
- `/status/status.css` as the only stylesheet
- `/status/robots.txt` and `/status/sitemap.xml`

The page shows published operator targets by group, active and planned
maintenance, and public incidents. Only operator targets with
`public_visible = true` appear (managed targets are synced that way; operators
enable free targets). The maintenance section only includes operator, panel,
component and server windows with `user_id IS NULL`; customer server
maintenance never appears on the operator page. The page is visible even before
a page row is stored, as long as `monitoring_operator_enabled` is on. Slow successful probes
of at least 1000 ms appear as `degraded`; latest maintenance probes remain
visible as `maintenance`.

### Customer Page

Each account has at most one status page, managed through
`GET`/`PUT /api/monitoring/status-page` (title, description, `published` and
optional alert overrides) and served at `/s/<slug>` or, when linked to a server,
at `/<server-id>/status`. The page shows the account's publicly visible targets
(`enabled` and `public_visible`), stacked by server; a server's visible state is
the worst state of its targets. Customers have no branding or widget of their
own. Only published pages are public; unpublished pages, unknown slugs and
switched-off scopes return `404` with `noindex,nofollow` and no old page
content. The sitemap lists only published pages of enabled scopes. In the
management UI, drafts show no active status page links, operator badge, embed
or sitemap links; the address stays visible as text with a copy button.

### Operator Base Domain and Automatic Subdomains

`monitoring_status_base_domain` sets the unified operator base domain for
status page paths, automatic customer subdomains (`<slug>.<zone>`) and server and
shop subdomains. When empty, there are no automatic subdomains; there is no
fallback to `cloudflare_default_zone`. The default Cloudflare zone is only used
for Cloudflare DNS records such as game subdomains. Custom domains are managed
centrally in the profile under "Domains" (`/api/domains`, see
[self-hosting.md](self-hosting.md)). The automatic subdomain is only used when
`monitoring_status_auto_subdomain_enabled` is `true` and a base domain is
configured. The canonical URL order is: verified custom domain,
automatic subdomain (only with wildcard enablement), path `/<server-id>/status`
or `/s/<slug>`. Without
enablement `auto_subdomain` stays empty; the API and UI then use the path link
as the canonical address. Path links use the public backend origin
(`MSM_API_URL`, otherwise `MSM_PANEL_URL`), because the status routes are
served by the backend; the backend host itself is never treated as a status
host by `StatusHostMiddleware`.
For status hosts, `StatusHostMiddleware` only rewrites the internal path (`/`
to `/status` or `/s/<slug>`, plus `/robots.txt`, `/sitemap.xml` and
`/badge.svg` for the operator). A status host only serves status paths (`/`,
`/robots.txt`, `/sitemap.xml`, `/badge.svg` for the operator,
`/status/status.css` and its own status page); every other path such as
`/login`, `/api/...` or `/assets/...` gets `404` from the middleware. A status
domain therefore never serves the panel.

**Wildcard DNS and TLS are not automatic.** The panel creates neither DNS
records nor a wildcard certificate for `<zone>`. For an automatic subdomain to
load, the operator must point `*.<zone>` at the panel at the DNS provider and
configure Caddy to serve the wildcard domain with a valid certificate (wildcard
certificate or on-demand TLS). Only then should
`monitoring_status_auto_subdomain_enabled` be turned on. Without enablement,
status pages use the reachable path `/s/<slug>` as the canonical URL instead of
pointing at a dead auto-subdomain host. `StatusHostMiddleware` still rewrites
status hosts based on the zone even when enablement is off.

### Custom Domain

A custom status domain is assigned centrally in the profile under "Domains"
(`domain_assignments` with purpose `monitoring_status`, API `/api/domains`). The
earlier endpoints remain supported as a compatibility path and maintain the same
central assignment:

- Customer: `PUT /api/monitoring/status-page/domain`,
  `POST /api/monitoring/status-page/domain/verify`,
  `DELETE /api/monitoring/status-page/domain`
- Operator: `PUT /api/monitoring/operator/status-page/domain`, `POST .../verify`,
  `DELETE .../domain`

Customers need `monitoring_custom_domain_enabled` from tier or role. The domain
is normalized and checked against the panel domain, reserved names, other status
pages, existing frontend domains and reserved automatic subdomains; collisions
return `409`. After saving, the panel creates a verification token. Verification
requires two DNS records:

1. TXT at `_msm-verify.<domain>` with value `msm-verify=<token>`.
2. An A record for `<domain>` pointing to a public panel IP.

Only when both match does the panel write the Caddy vhost through the root
helper `/usr/local/sbin/msm-caddy apply-status <page_id>` to
`/etc/caddy/conf.d/status_<page_id>.conf`, validate the Caddy configuration and
reload Caddy. The vhost contains `log { output discard }` and
`request_body { max_size 1MB }`, proxies only the status paths (`/`,
`/robots.txt`, `/sitemap.xml`, `/badge.svg`, `/status*`, `/s/*`) to
`127.0.0.1:8000`, answers everything else with `404` and lets Caddy obtain the
TLS certificate for the domain automatically. If verification or applying
fails, the domain stays unverified and the vhost is removed. An existing domain
can still be removed when the feature is no longer included after a downgrade;
the UI then only hides creating new assignments, existing assignments can still
be verified and removed. Removing the domain deletes the vhost via
`remove-status` and reloads Caddy. A changed domain must be verified again.

## Privacy and Security

Public status pages need no login and set no cookies. The backend renders them
server-side with strict headers: `Content-Security-Policy` with
`default-src 'self'`, `script-src 'none'`, `style-src 'self'` and
`frame-ancestors 'none'` (`frame-ancestors *` for the embed), plus
`X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`. Pages load
no third-party fonts, scripts, images or stylesheets and use no trackers; CSS
and badge are self-hosted.

Only status content is public: display name, state, uptime history, maintenance
title, public maintenance reason and neutral incident texts. Internal data stays
out, including IP addresses, target hosts and ports, probe URLs, error codes,
container and install paths, logs, Guardian incidents, email addresses and
`operator_note`. Automatic status incidents use neutral text without error
details. A switched-off or unknown scope returns `404` with `noindex,nofollow`.

The main Caddy site and every status vhost write no access log
(`log { output discard }`), so visitor IPs do not reach disk. `update.sh` warns
about missing status handlers or missing `output discard`. Public routes are
also rate-limited in memory: 600 requests per minute and IP, with an
HMAC-salted key, no stored IP and no logging; above the limit the panel answers
`429` with `Retry-After`. Alerts and channels are available only to signed-in
accounts with the matching permission; Discord webhook URLs are stored
encrypted and never returned.

## Operations

### Migrations

Phase 4 and the central domain management consist of six Alembic revisions:

- `20261216_03` creates the monitoring tables and adds the monitoring columns
  and defaults to pass tiers, the role fallback (`role_monitoring_quotas`) and
  the `monitoring` add-on category.
- `20261216_04` adds operator target keys, the last target state and
  `sample_uid` for idempotent agent samples.
- `20261216_05` creates alert state and the delivery log and adds threshold
  overrides.
- `20261217_01` adds the Guardian maintenance state and `shutdown_servers` for
  node maintenance.
- `20261217_02` creates the central domain tables `user_domains` and
  `domain_assignments`, adds `pass_plans.max_domains` and introduces
  `role_domain_quotas` as the role fallback.
- `20261217_03` moves existing status custom domains into the central domain
  core and consolidates duplicate base zone settings into
  `monitoring_status_base_domain`.

Migrations run at panel start through the schema manager
(`initialize_or_upgrade_schema`, also after an update). Back up the database
before an update anyway. For a manual run from `backend/`, use
`alembic upgrade head` with the same database URL.

### Caddy

Since Phase 4 the main Caddy site must proxy the public status routes to the
backend:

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

`Caddyfile.template` and `install.sh` contain these blocks. `update.sh` does not
rewrite the Caddy site and warns when `handle /status*`, `handle /s/*` or
`log { output discard }` is missing. In that case run `install.sh` again with the
same parameters, for example:

```bash
sudo bash /opt/msm/install.sh --simple --domain panel.example.de
```

Existing values are preserved and the site is rewritten. Custom status domains
get separate vhosts under `/etc/caddy/conf.d/`, managed by the panel through
`/usr/local/sbin/msm-caddy`; `install.sh` and `update.sh` install that helper.
After changes to `Caddyfile.template` or `install.sh`, regenerate the Caddy site
so existing installations receive the status blocks.

### Scheduler Jobs

In worker mode (`MSM_WORKER_MODE=worker`) the monitoring jobs run:

| Job | Schedule | Task |
| --- | --- | --- |
| `global_monitoring_operator_checks` | every 30 s | check due operator targets and write samples |
| `global_monitoring_customer_panel_checks` | every 30 s | check due HTTPS customer targets panel-side with SSRF protection and write samples |
| `global_monitoring_rollups` | hourly at minute 5 (UTC) | condense hourly (48 h lookback, idempotent) and daily (2 days) values |
| `global_monitoring_retention` | daily at 03:30 UTC | delete expired samples and rollups per the three retention values |
| `global_maintenance_windows` | every 30 s | start due windows, end expired ones, renew panel drain, cancel due windows of switched-off scopes |

Customer samples arrive through the existing Guardian reconciliation
(`msm-worker`, 30 seconds); heartbeat and node checks use the existing jobs.
Additional API workers do not start a second scheduler.

### Email Delivery

Email alerts and maintenance notifications require configured delivery: a
Resend API key (`resend_api_key`) or SMTP with `smtp_host`, `smtp_user` and
credentials. Without it, delivery is recorded as `failed` with
`email_not_configured`; Discord delivery works independently but needs outbound
HTTPS to Discord. Customer email always goes to the verified account address.

### Operator Base Domain and TLS

Wildcard DNS and wildcard TLS for the operator base domain (`<slug>.<basisdomain>`)
are not created by the panel. The operator must point `*.<basisdomain>` at the
panel server at the DNS provider and configure Caddy for the wildcard domain so
it obtains a matching certificate. Only once that works should the operator enable
`monitoring_status_auto_subdomain_enabled`; before that, `/s/<slug>` stays
canonical. For custom domains the operator creates the TXT and A records; the
panel verifies them, writes the vhost and Caddy obtains the certificate for that
exact domain automatically.

### Tests

Backend tests run against PostgreSQL; the URL comes from
`MSM_TEST_DATABASE_URL`, for example:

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

Agent maintenance and monitoring tests are in
`msm-agent/tests/test_guardian_monitoring.py` and
`msm-agent/tests/test_guardian_maintenance.py`.

## Glossary

| Term | Meaning |
| --- | --- |
| **Target** (`MonitoringTarget`) | An endpoint or process actively checked by monitoring: HTTP(S) URL, host:port (`tcp`, `udp_mapping`, `minecraft_status`, `minecraft_query`, `source_query`), or process name. Not a webhook receiver. |
| **Probe type** | The measurement method configured on a target (`http`, `tcp`, `udp_mapping`, `process`, `minecraft_status`, `minecraft_query`, `source_query`). |
| **Probe** | A single execution of a check at a point in time, producing status (`up`, `degraded`, `down`), latency, and optional error code. |
| **Alert channel** (`MonitoringAlertChannel`) | The destination for notifications (email or Discord webhook), strictly separate from monitoring targets. |
| **Webhook** | In monitoring, strictly an outbound Discord alert channel for `outage`, `degraded`, `recovery`, `maintenance_start`, `maintenance_end`, and `test` events — never a probe target receiver. |
| **Customer vs. operator target** | Customer targets belong to a server and feed `/s/<slug>`; operator targets belong to the operator status page `/status`. |
| **Incident** | Recorded outage or degradation notice on a status page with optional status updates. |
| **Maintenance** | Scheduled window during which targets undergo maintenance without triggering false alerts. |
