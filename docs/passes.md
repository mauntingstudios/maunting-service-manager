# Account-Subscription Pass, Quotas, Cosmetics & Profile Level

This document is the technical reference for MSM Phase 3: the account-subscription pass (`Maunting Pass` / `<custom_name> Pass`), strict Role vs. Pass separation, unified quota enforcement across AI, Vault, Backups, Lifetime servers, Teams, and Cosmetics, custom cosmetic uploads with 1:1 zoned templates, permanent account leveling, and Singra's pass planning tools.

The German edition is available at [docs/de-docs/paesse.md](de-docs/paesse.md). A compact reference is also built into the panel under **Documentation → Passes** (`/docs/passes`).

---

## Activation, Whitelabeling & Role Separation

### Module Toggle (`passes_enabled`)

The pass system is controlled globally by `passes_enabled` under **Settings → General** or in the header of **Settings → Passes** (`panel.settings.write`).

- **`passes_enabled = false`:** All `/api/passes*` endpoints respond with HTTP `404`. `pass_entitlement_service.get_effective_pass_plan` returns `None`, so all account quotas fall back directly to role-based limits (`RoleAiLimit`, `RoleVaultQuota`, `RoleAiProjectQuota`, `RoleFrontendBuildQuota`, `RoleResourceQuota`, `RoleMonitoringQuota`, `RoleDomainQuota`, `RoleDocsQuota`).
- **UI gating:** Web (`/pass`; `/passes` and `/paesse` redirect to `/pass`), Maunting Smart System (`MSS`), and Maunting Pontis hide pass navigation and omit `pass_summary` from public profiles (`social_show_passes` is also hidden).

### Whitelabel Naming Rule

Only the `Maunting` prefix is replaced by `branding.custom_name`; **`Pass`** is always preserved:

- Default (`branding.custom_name` empty): **`Maunting Pass`**
- Custom brand (e.g. `CloudForge`): **`CloudForge Pass`** (`branding_service.get_default_pass_name`)

### Clean Separation: Roles vs. Pass Tiers

When `passes_enabled = true` and `PassPlan` tiers exist in the database:

- **Roles (`Role`)** control **permissions** only (which routes, servers, and admin actions an account may execute).
- **Pass Tiers (`PassPlan`)** serve as the Single Source of Truth (`pass_entitlement_service`) for account **quotas & perks** across AI tokens/models/realtime, Vault storage, Mounting Docs storage (`docs_storage_mb`), AI coding projects & frontend build limits, server backup slots/storage & scheduled auto-backups, lifetime server slots, monitoring & domain quotas, owned/joined team caps, custom cosmetic uploads, animated cosmetics, and profile badges.
- **One-way rule:** Even the Free tier supplies all amounts, limits, model releases, the context ceiling and soft-cap alone. Role quotas are never mixed in as a floor while passes are active (no `ohne_abo`, no `is_default_fallback`). Only `passes_enabled = false` switches back to roles; stored values stay intact.
- **5-hour soft-cap (`ai_soft_cap_downgrade` ↔ `soft_cap_downgrade`):** With soft-cap off, the 5-hour limit blocks hard. With it on, only Singra Router falls back to the fallback pool while 24h, 7d and 30d limits allow it. Direct single providers block hard on the 5h limit even with soft-cap.
- **Visible quota lock in AI chat:** Chat shows the exhausted window as a banner (`role="status"`), locks text input, dictation, voice mode and attachments, and names the exact release time from `next_window_resets`. It unlocks itself once that time has passed; the model pill stays usable.
- **Owner accounts (`is_owner = true`):** Always bypass tier caps (`unlimited`).

---

## Pass Tiers, Shop Billing & Downgrade Behavior

### Default Presets (`pass_plans`)

Operators can customize any tier under **Settings → Passes → Tiers** (`passes.manage`), or restore defaults via `POST /api/passes/admin/plans/reset-defaults`:

| Tier | Default Price | Vault / Backups | Lifetime Slots | Teams | Cosmetics |
| --- | --- | --- | --- | --- | --- |
| `free` (`is_default_free`) | `0 €` | `128 MB` / `2` backups per server (`5 GB` storage), manual | `1` active lifetime server | `0` owned teams (max `5` members) | Catalog excluded, no custom uploads, no animation |
| `plus` | `4.99 €/mo` (`49.90 €/yr`) | `1 GB` / `5` per server (`50 GB`), auto-backups | `3` active lifetime servers | `5` owned (max `15` members) | `5` custom uploads + animated (badge `Plus`) |
| `pro` (`is_featured`) | `9.99 €/mo` (`99.90 €/yr`) | `4 GB` / `15` per server (`250 GB`), auto-backups | `8` active lifetime servers | `10` owned (max `40` members) | `15` custom + catalog cosmetics + animated (badge `Pro`) |
| `max` | `14.99 €/mo` (`149.90 €/yr`) | `10 GB` / `50` per server (`1,000 GB`), auto-backups | unlimited (`null`) | unlimited (`null`) | `50` custom + catalog + animated (badge `Max`) |

Empty quota inputs represent unlimited (`null`). All four default tiers set `ai_allow_all_models` (`True`); the Free tier stays limited to the Singra Router with `ai_router_only = True`, while Plus, Pro, and Max also allow direct providers.

### Tier Roles (`PassPlanRole`) and Tier Management Limits

A pass tier can carry existing roles (`pass_plan_roles`, migration `20261215_02`). The binding is set via `role_ids` on `POST /api/passes/admin/plans` and replaced with `role_ids` on `PUT /api/passes/admin/plans/{plan_id}`; unknown role IDs are rejected with HTTP `422`.

- **Only while the tier is active:** The roles of a tier apply only to accounts whose effective tier is that tier (`pass_entitlement_service.effective_pass_role_ids_for_users`: active subscription, otherwise the default Free tier). They are never written into `user_roles`. When the pass ends or the tier changes, the effective role set changes automatically; the users' own roles stay untouched.
- **Permission view:** `GET /api/passes/plans/{plan_id}/capabilities` lists the permissions of the linked roles without role names and IDs. In user administration, `effective_pass_info_for_users` shows the effective tier roles next to the own roles.
- **At most 6 tiers:** `MAX_PASS_PLANS = 6` counts all tiers, including inactive ones. Another `POST /api/passes/admin/plans` answers with HTTP `409`.
- **Unique slug:** The slug is normalized (lowercase, hyphens) and unique regardless of case; a duplicate slug returns HTTP `409`.
- **Delete only without subscriptions:** `DELETE /api/passes/admin/plans/{plan_id}` answers with HTTP `409` while any `UserPassSubscription` (active, `past_due`, or historical) points to the tier; deactivate the tier instead. The default Free tier can neither be deleted nor deactivated (HTTP `422`).
- **Role quota endpoints locked:** While `passes_enabled` is true, all PUT routes for role quotas answer with HTTP `409`:
  - `PUT /api/ai/settings/role-limits/{role_id}`
  - `PUT /api/settings/tresor-speicher/{role_id}`
  - `PUT /api/roles/{role_id}/frontend-quota`
  - `PUT /api/roles/{role_id}/ai-project-quota`
  - `PUT /api/roles/{role_id}/resource-quota`
  - `PUT /api/roles/{role_id}/monitoring-quota`
  - `PUT /api/roles/{role_id}/domain-quota`
  - `PUT /api/roles/{role_id}/docs-quota`
  Quotas are then maintained only in the pass tiers; roles only grant permissions. When `passes_enabled = false`, all role limits are managed centrally under **Roles (`/roles`)** (*Limits* tab with collapsible *AI*, *Vault*, *Backups*, and *Other* sections, plus a dedicated *Monitoring* tab). The legacy sections in *Settings → AI* and *Settings → Vault Storage* link directly to `/roles`.
- **Mounting Docs permissions & quota:** Two global permissions separate reading from writing: `docs.use` grants read/export access and `docs.edit` grants creating, editing, duplicating, checkpoints, and restores. The per-account storage limit (`PassPlan.docs_storage_mb` with passes on, `RoleDocsQuota.docs_storage_mb` with passes off, Owner unlimited) sums `state_bytes + asset_bytes + revision_bytes` across all teams owned by the account (`docs_quota_service`). Reaching the limit blocks write operations with HTTP `507` (`DOCS_SPEICHER_VOLL`); reading, exporting, and deleting remain available. Technical safety caps in `docs_service.py` apply additionally.

### Monthly & Yearly Checkout, Gifting & Refunds

- **`GET /api/passes/overview`:** Returns `brand_name`, `plans`, `subscription`, live `usage` (AI monthly tokens, Vault bytes, Mounting Docs bytes `docs_used_bytes`/`docs_quota_bytes`, AI projects, active lifetime servers, custom cosmetics), `account_level`, `payment_mode`, and saved `billing_defaults`.
- **`POST /api/passes/checkout`:** Supports `billing_interval` (`"month"` or `"year"`), optional `target_username` gifting (self-gifting rejected with `422`, unknown target with `404`, disabled target with `403`), shop coupons (`ShopCoupon`), and billing invoice details (`ShopOrder`, `ShopOrderItem` with `kind="pass"`, `ShopSubscription`). Billing details are optional: billing email alone or a complete invoice address (complete or empty, otherwise `422`). Production charges run via Stripe recurring billing (`stripe_service`); development instances with `settings.debug = True` allow local `use_demo` settlement.
- **`POST /api/passes/cancel` & `/reactivate`:** Cancels at period end (`cancel_at_period_end = true`) or reactivates before expiration.
- **Uniqueness & Webhook Sync:** `user_pass_subscriptions` enforces partial unique index `uq_user_pass_subs_active_user` (`WHERE status IN ('active', 'past_due')`) so a user cannot hold two active subscriptions simultaneously. Stripe renewal, cancellation, refund (`on_order_refunded`), and periodic scheduler expiration (`expire_due_pass_subscriptions`) update subscription status automatically.

### Public Storefront (`/pass`) and Checkout (`/pass/kasse`)

The hoster shop serves a public pass page (`/pass`) that works without an account. Legacy paths `/passes` and `/paesse` redirect to `/pass`. It sits inside the shop layout and reuses `PassShowcase.tsx`.

- **Routes:** `/pass` (`frontend/src/shop/pages/ShopPass.tsx`) and `/pass/kasse?plan=<id>&interval=month|year` (`frontend/src/shop/pages/ShopPassKasse.tsx`), lazy-loaded next to the other shop routes in `App.tsx`. The shop header (`ShopKopf.tsx`), the footer (`ShopRahmen.tsx`), and a teaser section on the shop start page (`ShopStart.tsx`) link to it, each only while `passes_enabled` is true.
- **Shared checkout:** Shop and pass checkout both use `frontend/src/shop/components/ShopKasseRahmen.tsx` (same fields, optional invoice address, optional coupon, same steps through the success view). Only the product summary and the gift option are pass-specific; the former `PassCheckoutDialog` is removed.
- **Catalog endpoint:** `GET /api/passes/public` returns a `PublicPassesCatalogResponse` (`enabled`, `brand_name`, `active_modules`, `plans`) without a login. It answers HTTP `404` ("Das Pass-Modul ist deaktiviert.") while `passes_enabled` is false, and serializes plans with `subscriber_count=0`, so subscriber numbers never leave the panel. Missing default tiers are created on the first call (`ensure_default_pass_plans`).
- **Coupon scope:** `ShopCoupon.scope` supports `all`, `plans`, `addons`, and `pass`. A pass coupon is shown and redeemable only on the pass page and pass checkout; plan and add-on coupons do not apply to the pass and vice versa (enforced in `shop_coupon_service.validate_coupon_for_order` and preview). Storefront banners filter by route and discount badges by product area.
- **Shared components:** `frontend/src/components/passes/PassShowcase.tsx` provides `PassPricingSection`, `PassFeatureExplorer`, and `PassFaqSection`. `/passes` and `/pass` both render them, so prices, module features, and FAQ stay identical on both pages.
- **Link-back from the profile:** With passes enabled, the AI usage card (`AiUsageCard.tsx`) links to `/passes` and names the brand tier in its description.

### Shop Add-ons on Top of the Pass

Shop add-ons stay available next to the account pass. The binding rule: **pass tier plus purchased extras make the quota**.

- **Scope:** The pass tier belongs to the account and supplies the account-wide limits (`pass_entitlement_service`). Add-ons carry a scope (`ShopAddon.scope`): account-wide add-ons (`ai_quota`, `vault`, `role`) apply to the whole account, server-bound add-ons (`slots`, `backups`, `disk`) to exactly one server. The old `storage` category has no scope and sits on the legacy list.
- **Additive values:** `extra_slots`, `extra_ai_tokens` (per day or per month), `extra_backups`, `extra_storage_mb`, and `extra_vault_mb` add on top of the tier value. No add-on replaces a tier value or sells the same quota twice. An add-on changes neither the model choice nor the context size.
- **Where the extras land:** `ai_quota_service` adds the AI tokens for their period and `storage_quota_service` adds vault space to the account; with passes active, role add-ons grant permissions only, not amounts (`shop_addon_service.resolve_role_benefits`). Backup slots per server come from `resolve_backup_policy`. `shop_server_apply_service` keeps the disk of a server on the booked amount. Account-wide rows only count account-wide: a server-bound add-on never raises a quota of the whole account.
- **Per-server effect:** Extra player slots are server-bound; `shop_slot_service` manages them in the server configuration through `read_configured_slots` and `apply_server_slots`.
- **Backup storage is tier-only:** `max_backup_storage_mb` comes from the pass tier alone; there is no add-on that sells backup storage.
- **Team servers (open decision):** Only the owner of a server contract can buy add-ons for that server. A team member receives HTTP `422`. This is the current state; whether team contracts get their own model is Maik's decision.
- **Subscriptions:** Add-ons keep their own `ShopSubscription` and can move to a cheaper add-on through `switch_addon_subscription`; they never change the pass tier.

### Graceful Downgrade (`reconcile_user_after_pass_change`)

When an account expires, cancels at period end, is refunded, or is revoked:

1. **Lifetime servers:** Excess active lifetime servers above the new tier's `max_active_lifetime_servers` cap are **stopped** (newest first) — never deleted, preserving all world files and server data. Creating or starting additional lifetime servers beyond the cap returns HTTP `403`.
2. **Private custom cosmetics:** Existing uploaded custom frames, banners, and backgrounds (`owner_user_id == user.id`) remain intact and equippable; new uploads are blocked (`403`) until the account regains capacity.
3. **Catalog cosmetics:** Cosmetics granted via `includes_catalog_cosmetics` (without standalone `shop` or `admin` ownership) are unequipped automatically across avatar frame, banner, and background slots.
4. **Backup & AI enforcement:** Manual backup creation exceeding `max_backups_per_server` or `max_backup_storage_mb`, scheduled auto-backups (`ai_proposals/server_proposals.py` raising `AiActionValidationError`), and backup creation on unauthorized tiers fail with HTTP `403`.

### Permanent Account Level & Anti-Abuse

Independent of Pass subscriptions, `achievement_service.berechne_konto_level` tracks lifetime account prestige XP from achievements and verified active time:

$$\text{Total XP} = \text{earned\_points} + \left\lfloor \frac{\text{active\_time\_seconds}}{60} \right\rfloor \cdot 2$$

Advancing from level $L$ to $L+1$ requires `200 + 10 * (L - 1)` XP (`BASE_LEVEL_STEP_XP = 200`, `LEVEL_STEP_INCREMENT_XP = 10`). `record_activity_time` caps each ping (`MAX_ACTIVITY_PING_SECONDS = 300`), enforces a global wall-clock lock across categories, caps daily time at `MAX_DAILY_ACTIVITY_SECONDS = 50,400` (14h), and prevents active time from exceeding account age (`reconcile_account_xp_integrity`).

---

## Profile Privacy & Section Toggles

Profile visibility keeps `social_privacy` (`private`, `friends`, `public`) plus four section toggles via `PATCH /api/social/privacy`:

| Flag | Default | Controlled profile section |
| --- | --- | --- |
| `social_show_info` | `true` | Presence status and voluntary bio text |
| `social_show_activity` | `true` | Active usage time statistics |
| `social_show_achievements` | `true` | Unlocked achievements and `account_level` |
| `social_show_passes` | `true` | Active `<Brand> Pass` tier and profile badge (only when `passes_enabled`) |

Owners always see their full profile (`is_self = True`), and WYSIWYG profile editing (`ProfilTab.tsx`) matches external rendering (`ProfilKopf.tsx`, `Benutzerprofil.tsx`, `TageszeitHintergrund.tsx`, `MauntingCardView.tsx`).

---

## Shared Cosmetics Catalog, Custom Uploads & 1:1 Templates

Operators manage global cosmetics under **Settings → Passes → Cosmetics** and shop pricing under **Settings → Shop & Hoster → Catalog → Cosmetics**. Pass tiers can include global catalog items via `includes_catalog_cosmetics` or unlock user-owned custom uploads (`can_upload_custom_cosmetics`, `max_custom_cosmetics`, `can_use_animated_cosmetics`).

### Graphics Specifications, Auto-Resize & Sanitization

Both admin uploads (`POST /api/cosmetics/admin`) and private custom uploads (`POST /api/cosmetics/me/custom`) pass `cosmetic_service.sanitize_cosmetic_upload`:

| Kind | Target Dimensions (Min) | Max File Size | Allowed Formats | Extra Validation |
| --- | --- | --- | --- | --- |
| `avatar_frame` | `512 × 512 px` | 10 MiB (`10,485,760` bytes) | PNG, APNG, WebP, GIF | JPEG rejected; requires alpha channel with >= 95% transparency inside center circle (radius 32% of width, alpha <= 10) |
| `profile_banner` | `1200 × 320 px` | 15 MiB (`15,728,640` bytes) | PNG, APNG, WebP, GIF, JPEG | Larger 15:4 images downscale cleanly per frame via Lanczos |
| `profile_background` | `1920 × 1080 px` | 25 MiB (`26,214,400` bytes) | PNG, APNG, WebP, GIF, JPEG | Larger 16:9 images downscale cleanly per frame via Lanczos |

Uploads enforce `MIN_MEDIA_BYTES = 32`, `MAX_COSMETIC_FRAMES = 180` (frame delays `20..10,000` ms), EXIF/ICC metadata stripping, WebP encoding (`WEBP_QUALITY = 85`), and a static `_static.webp` still frame for `prefers-reduced-motion: reduce`.

### Isolation & Zoned Templates

- **Zoned 1:1 templates:** `GET /api/cosmetics/templates/{kind}` is available to any signed-in user (`get_current_user`), delivering color-coded PNG guides (**Red** = covered/clear center or UI overlap, **Green** = primary visible zone, **Amber** = bleed/crop edges).
- **Private custom isolation:** Custom uploads set `CosmeticItem.owner_user_id = user.id` and `UserCosmetic.source = 'custom'`, and are strictly excluded (`owner_user_id IS NULL`) from `/api/cosmetics/shop` and `/api/cosmetics/admin`. Users can delete their own custom cosmetics at any time via `DELETE /api/cosmetics/me/custom/{cosmetic_id}`.

---

## Singra Pass Tool, Permissions & Admin Moderation

### Singra Pass Planning (`pass_tools.py`, `pass_proposals.py`)

Singra provides two global tools gated on `passes_enabled = true` plus **both** `passes.manage` and `ai.passes.manage`:

- **`read_pass_planning_context` (`global_read`):** Loads the brand name, all `PassPlan` tiers (at most `6` via `MAX_PASS_PLANS`) with their limits, linked tier roles (`role_ids`, `roles`, `has_ai_role`, `has_linked_roles`) and subscriber counts, available roles (`available_roles` with `assignable` flag), the active panel modules (`active_modules`), up to `20` active shop coupons (only while the shop is active), and up to `20` personal plus `20` team memories (`ai_memory_service`, redacted).
- **`propose_pass_plan_upsert` (`global_write`, `immer_bestaetigen=True`):** Proposes creating a new `PassPlan` or updating an existing tier by `plan_id`/`slug` (pricing in cents for monthly/yearly, AI/Vault/Backup/Lifetime/Team limits, custom cosmetic rights, badges, and `role_ids` with the same existence, admin-role, and escalation checks as the panel) after explicit admin confirmation. Subscription, payment, invoice, and refund actions are intentionally excluded from AI tools.

### Permissions & Username Moderation

| Permission | Scope | Purpose |
| --- | --- | --- |
| `passes.use` | Global (also allowed in `SHOP_ALLOWED_ROLE_PERMISSIONS`) | View pass overview, purchase/gift subscriptions, manage cancellation/reactivation |
| `passes.manage` | Global | Create/edit/delete pass plans, reset defaults, inspect subscribers, assign/revoke plans by username, manage catalog cosmetics |
| `ai.passes.manage` | Global (combined with `passes.manage`) | Authorizes Singra to run `read_pass_planning_context` and `propose_pass_plan_upsert` |

Administrators assign or revoke tiers by **`username`** (never raw numeric IDs in the UI) via `POST /api/passes/admin/assign` (`source = "admin"`, optional `duration_days`) and `POST /api/passes/admin/revoke` (mandatory `reason`), triggering `reconcile_user_after_pass_change` and immutable audit logs (`audit_service.record_privileged_action`).

---

## Account-wide or server-bound

The pass belongs to your account. Extras belong to one server.

### Pass on and pass off

- **Pass on:** All quotas come from the pass tier alone, including the Free tier. Role quotas are not mixed in; the role grants permissions only.
- **Pass off:** Role limits apply again. No data is deleted.
- **One extra counts once:** It sits on the server and is not counted twice.

### Models and routers

- Models and routers come only from the base value: pass tier or role.
- Extras do not change the model choice.

### Context size

- The pass tier has a field for the context size.
- The AI calculator returns it with its source, like every other amount.
- If the tier holds no value (`null`), the default ceiling applies (`ANFRAGE_DECKEL_TOKENS = 44,000` tokens). Role values apply only while the pass system is off.

### Vault full

- When the vault is full, you can still read.
- Saving works again after you free space.
- Nothing is deleted.

### Extras on a server

- Disk and backups belong to one server.
- The disk moves with purchase, renewal, expiry and cancel. A pause sets it aside for the length of the pause.
- Backups do not move. Their limit applies from the next backup.
- If the smaller amount does not fit the data, the disk stays large. The subscriptions page then shows a note, and the button sets it again.
- When the backup space is full, everything stays. Only a new backup fails.
