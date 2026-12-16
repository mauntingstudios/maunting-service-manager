# Maunting Docs in the pass system: concept

Status: 15.12.2026. Maik's question: how does Maunting Docs fit into the pass
without limiting the number of documents? Access comes from the pass tier, and
storage is billed. This note records the current code state and proposes a
small first step. Nothing is built yet.

## 1. How documents are stored today

Everything lives in PostgreSQL, not on disk. Content is encrypted with DIS
(AES-256-GCM) and stored as text columns (`backend/models/doc.py`). The docs
sidecar keeps Yjs documents only in memory (`docs-sidecar/collab.mjs`,
`loaded`, `contexts`, `undoManagers`) and loads or stores through the backend
(`docs-sidecar/persist.mjs`). On disk it only has a lock file
(`docs-sidecar/instance_lock.mjs`).

| Table / field | Content | Size and limit |
| --- | --- | --- |
| `documents.team_id` | team of the document; without a team, the personal team | `models/doc.py:114` |
| `documents.state_encrypted`, `state_bytes` | Yjs state, gzip + Base64, then DIS | at most 4 MiB raw (`docs_crypto.py:17`, `docs_collab_service.py:319`) |
| `documents.content_text_encrypted`, `content_chars`, `content_truncated` | plain text for search and AI | at most 1 million characters (`docs_collab_service.py:350`) |
| `documents.title_encrypted`, `icon`, `schema_version` | metadata | title up to 200 characters |
| `documents.asset_bytes`, `revision_bytes` | maintained raw byte counters | see below |
| `doc_revisions` | `state_encrypted`, `state_bytes`, preview (2000 characters), reason | at most 100 per document and 64 MiB raw state (`docs_service.py:67-68`); autosave at least every 10 minutes (`docs_collab_service.py:50`) |
| `doc_assets` | `ciphertext_blob` (Base64 + DIS), `size_bytes` | 4 MiB per file, 100 per document, 50 MiB per document, 2 GiB per team; images and PDF only (`docs_service.py:63-66`, `1499`) |
| `doc_comments` | `body_encrypted`, `anchor_encrypted`, status | unbounded, soft delete |
| `doc_pending_edits` | AI proposals, `payload_encrypted` | until expiry or decision |
| `doc_folders` | `name_encrypted` | at most 20 levels |

Today there are only fixed safety limits, no pass quota:
`MAX_DOCUMENTS_PER_TEAM = 2000` (`docs_service.py:60`, checked on create `383`,
duplicate `745`, move `603`), plus the asset and revision limits above. Saving
state, assets or revisions does not check a storage quota.

Consumption can already be measured from existing counters:

- `Document.state_bytes` = raw Yjs state, set in `docs_collab_service.store`
  (`357`) and `ai_store`.
- `Document.asset_bytes` = raw asset bytes, maintained in `upload_asset`
  (`1559`) and `delete_asset` (`1621`).
- `Document.revision_bytes` = sum of raw revision bytes, recalculated in
  `prune_revisions` (`1641-1668`).

Gaps in these counters: `content_text_encrypted` is not counted, nor are
titles, comments and AI proposals. Ciphertext (Base64, gzip) has a different
size than the raw value, so the counters are not exact database sizes. Assets
live as Base64 text in the database and need about 1.8 times their raw size
there. Trashed documents stay for 30 days (`PURGE_TAGE = 30`) and are then
deleted by the scheduler (`scheduler_service.py:629`).

## 2. Teams, owners and existing quotas

- `team_service.personal_team` (`66`) creates the personal team on demand. It
  belongs to the user and cannot be deleted (`delete_team`, `791`). It is
  filtered out of the team overview (`TeamsOverview.tsx:97`); in the document
  tree it is labelled "Persönlich" and means `team_id = null`
  (`DocTree.tsx:115-126`).
- Real teams are created by `create_team` (`680`) only with `teams.create` and
  a free slot (`assert_can_lead_team`, `532`). Slots already come from the
  pass: `team_ownership_limit` (`465`) calls
  `pass_entitlement_service.resolve_team_limits_for_user` (`624`). Default
  tiers are Free 0, Plus 5, Pro 10, Max unlimited
  (`pass_entitlement_service.py:118/167/216/265`). So the earlier "no quantity
  limit" is no longer true.
- Document access is based on team membership or a share link
  (`docs_access.resolve_access`, `66`); the router also requires the global
  permission `docs.use` (`routers/docs.py:52-67`).
- Roles from the pass tier already act as a permission source without being
  copied into `user_roles`
  (`pass_entitlement_service.effective_pass_role_ids_for_users`, `368`; read in
  `permission_service.py:498`). There is no docs field in `PassPlan` and no
  docs add-on.
- **No team or business subscription:** `ShopOrder`, `ShopSubscription` and
  `ShopEntitlement` have no `team_id` (`models/shop.py`); the pass hangs off
  `user_pass_subscriptions.user_id`. A team only has `owner_user_id`. Invoice
  and pass always belong to one person. Deleting a team cascades all its
  documents (`team_service.py:791-818`, `documents.team_id ON DELETE CASCADE`).
- **Existing storage pattern:** `storage_quota_service.resolve_account` (`137`)
  computes vault and project storage: owner unlimited, otherwise pass tier plus
  add-ons, roles when the pass is off. The vault counts one owner's usage across
  the private vault **and all teams they own** (`vault_blob_service.owner_belegt_gesamt`,
  `280`) and blocks on write, not read (`anlegen`, `320`, `SpeicherVoll`).
  Backup storage is measured per account across the servers of that account
  (`used_backup_storage_mb`, `296`). The pass overview shows AI monthly tokens,
  vault, AI projects (count and storage), active lifetime servers and custom
  cosmetics uploads (`pass_service._compute_usage_summary`); backups and teams
  are not shown there yet.

## 3. Proposal

### Access (smallest step, no migration)

Tier Plus and higher gets a role with `docs.use` (and `ai.docs.use` for Singra
in documents) through `PassPlanRole`. That is pure admin configuration: no
migration, no new column. When the pass ends the permissions disappear
automatically. Free does not get that role.

Important: `docs.use` can also come from an own or admin-assigned role. Such a
user can use Docs regardless of the pass. If Docs must be pass-only, an extra
check on the pass tier is needed, or a pass-only role that admins cannot assign
manually.

### Quota (one new field, following the vault pattern)

`PassPlan` gets `docs_storage_mb` with the same meaning as `vault_quota_mb`:
`0` blocks writing, `null` means unlimited, owners are unlimited. Suggested
defaults: Plus 1 GB, Pro 5 GB, Max 25 GB (Maik decides the numbers). A docs
add-on (`ShopAddon.extra_docs_mb`) can follow later in the same pattern.

Proposed accounting: **per account through the team owner**, meaning the sum of
all teams with `owner_user_id = user` plus the personal team. This is the same
pattern as `owner_belegt_gesamt` in the vault, prevents spreading usage across
many teams, and fits the fact that there is no team billing. The fixed per-team
limits (2000 documents, 2 GiB assets, 64 MiB revisions) remain as protection
against outliers. Alternative: a separate budget per team; that needs more
locks, more UI and a distribution rule.

Measure: a new function next to `storage_quota_service` that sums
`state_bytes + asset_bytes + revision_bytes` per document and adds the missing
text share (for example `content_chars`, or a new counter written on save).
Raw bytes are a stable billing unit; actual database bytes differ because of
ciphertext and gzip. Trash and old revisions count until they are deleted.

Enforcement at the write points:

- `docs_collab_service.store` and `ai_store` before saving (new state plus any
  revision),
- `docs_service.upload_asset` before creating the asset,
- `duplicate_document`, `create_checkpoint`, `restore` and `ai_store` because
  they create revisions or copies.

The check needs a lock across all teams of the owner (like `sperre_owner_quota`
in `vault_blob_service.py:253`); two uploads in two teams could otherwise pass
the limit together. The existing team lock `_team_sperren` is not enough.

When storage is full or after a downgrade: reading and exporting stay
possible, new writes and uploads fail with a clear error code. Nothing is
deleted. This matches the vault. Limit and usage belong in
`/api/passes/overview` (`usage`) and in the Docs UI.

### Teams and later step

The first step needs no team subscription: the owner's tier pays for documents
in all owned teams, and `max_teams_owned` already limits the number of teams. A
business/team tier with central billing is a separate step: `team_id` on order,
subscription and entitlement, ownership transfer and member limits, team as
invoice recipient, cancellation by team admins. That is much more work and
should only come when teams really pay separately.

### Order

1. Bind roles with `docs.use`/`ai.docs.use` to Plus/Pro/Max (possible today).
2. Add `docs_storage_mb` to `PassPlan`, schema, frontend contract, builder and
   docs (required by lesson 251), plus the default tiers.
3. Storage calculator and checks at the write points, display in pass and docs
   UI, tests for limit, concurrency, downgrade and trash.
4. Later: docs storage add-on, optionally one shared account size across vault,
   backups and docs, much later team billing.

## 4. Open decisions for Maik

- Does Free get no Docs access at all or read-only? Which storage values apply
  to Plus, Pro and Max?
- Per-account sum across all owned teams (proposal) or a budget per team?
- Count raw bytes (proposal, simple and stable) or estimated real database
  bytes? Do trash, revisions and search text count?
- What happens to existing documents above the new limit: still readable and
  exportable, but read-only (proposal)?
- Must Docs really be pass-only even if someone has an own role with
  `docs.use`?
- Team billing now or later as a separate tier?

## 5. Risks and what was not checked

- **Permissions around the pass:** `docs.use` is a normal permission. Own roles
  or admin assignments can grant it independent of the pass.
- **Database size:** assets and revisions are text in PostgreSQL. 2 GiB raw
  assets per team are allowed and mean much more in the database; database
  backups grow with them. A storage limit also protects the database.
- **Deletion and transfer:** deleting a team removes all documents (cascade).
  An ownership transfer moves who pays the quota.
- **Counter gaps:** `content_text_encrypted`, titles, comments and AI proposals
  are not counted; `revision_bytes` is recalculated only on pruning. The
  billing unit must be fixed and tested before charging.
- **Concurrency:** without an owner lock, parallel uploads in different teams
  can exceed the quota.
- Not checked: real database sizes or current usage (no query against a running
  instance), all frontend docs components in detail, tests or runtime
  behaviour. This note is based on reading code only.
