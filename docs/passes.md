# Modular Passes, Cosmetics Catalog, Profile Level & Webhooks

This document is the technical reference for MSM Phase 3 features: the modular pass system, permanent account leveling and granular profile privacy, the unified cosmetics catalog shared between passes and the shop, DIS-encrypted code pools, signed outbound webhooks, and Singra's pass drafting tools.

The German edition is available at [docs/de-docs/paesse.md](de-docs/paesse.md). A compact reference is also built into the panel under **Documentation → Passes** (`/docs/passes`).

---

## Overview, Activation & Whitelabeling

### Module Toggle (`passes_enabled`)

The pass module is enabled by default (`passes_enabled = true`) and can be toggled at any time under **Settings → General** or in the header of **Settings → Passes** (requires `panel.settings.write`).

Setting `passes_enabled = false` gates the entire feature across backend, web panel, desktop app, and browser:

- All endpoints under `/api/passes*` respond with HTTP `404`.
- `pass_service.record_quest_event` returns `0` immediately without writing to the database.
- The web panel redirects `/passes` and `/paesse` to the home page; **Maunting Smart System (MSS)** hides the navigation item and redirects away; **Maunting Pontis** hides the passes side panel.
- Profile privacy hides the `social_show_passes` switch, and public profile responses omit `pass_summary`.

### Three-Tier Naming Model

1. **System section:** Navigation and sidebars use **Passes** (`Pässe`).
2. **Whitelabel default pass name (`default_pass_name`):** Defaults to `Maunting Pass`. When a custom panel `brand_name` (`branding.custom_name`) is configured, `branding_service.get_default_pass_name()` resolves to `<custom_name> Pass`.
3. **Per-pass labels:** Each `Pass` defines its own `title`, `season_name`, optional `chapter_name`, and `token_name` (default `Pass-Token`).

### Client Availability & Module Coupling

- **Web panel:** `/passes` (alias `/paesse`), personal collection at `/profile?tab=collection`, administration at `/settings?tab=passes`.
- **Maunting Smart System (MSS):** Dedicated section (`paesse`), active while online.
- **Maunting Pontis:** Side panel (`id: "paesse"`) mapped to `/paesse` and `/passes`.
- **Automatic module coupling:** Quests may specify `required_module` (`vault`, `docs`, `ai`, `shop`, `social`, `server`, `notes`, `calendar`, `teams`). `pass_service.active_module_flags` checks `vault_enabled`, `docs_enabled`, `social_enabled`, `shop_enabled`, `notes_enabled`, and `calendar_enabled` (`ai`, `server`, and `teams` are always enabled); disabled modules filter out matching quests from overviews and skip quest progression.

---

## Progression, Shop Billing & Account Level

### Tracks, Claiming & Collection

Each pass supports a `free` track and a `paid` track up to `max_level` (default `50`, range `1..500`, `xp_per_level` default `100`).

- **Single & batch claim:** Claim individual unlocked tiers via `POST /api/passes/{pass_id}/claims/{tier_id}` or claim all unlocked tiers retroactively via `POST /api/passes/{pass_id}/claim-all`. `claim_all_tiers` loops until no additional tiers become claimable, so an `xp_boost` reward claimed in the batch can unlock higher tiers within the same request.
- **Reward types (`PASS_REWARD_TYPES`):** `coupon`, `vault_quota_mb`, `ai_quota_mb`, `xp_boost`, `badge`, `title`, `cosmetic`, `code_pool`.
- **My collection (`/profile?tab=collection`):** `GET /api/passes/collection` returns `member_since_season`, `completed_passes_count`, summed `total_vault_bonus_mb` and `total_ai_bonus_mb`, `account_level`, and all `UserPassReward` entries. Active `vault_quota_mb` and `ai_quota_mb` rewards apply additively on top of `RoleVaultQuota` and `RoleAiProjectQuota`.

### Daily Check-In, Ecosystem Quests & Operator Tasks

- **Daily check-in (`POST /api/passes/{pass_id}/checkin`):** Available once per UTC date, granting `daily_checkin_xp` (default `25`). Consecutive UTC days advance `checkin_streak`; every seventh consecutive day (`checkin_streak % 7 == 0`) adds `streak_bonus_xp` (default `50`), and triggers any active `daily_checkin` quest.
- **Ecosystem quests (`PassQuest`):** Each quest tracks `target_count` (`1..1000` steps per completion), `max_completions_per_period` (`1..100`), `period` (`daily`, `weekly`, `season`), optional `description`, and structured `config_json`. Progress (`current_progress` and `completion_count`) is locked and counted per `(quest_id, user_id, period_key)` in `PassQuestCompletion`. Automated hooks cover all native modules: `daily_checkin`, `profile_update`, `server_start`, `server_command`, `backup_action`, `mod_install`, `ai_chat`, `ai_voice`, `social_message`, `social_story`, `social_friend`, `docs_action`, `notes_action`, `calendar_action`, `team_action`, `vault_check`, and `shop_order`.
- **Interactive operator quests (`link_visit`, `secret_code`, `manual`):**
  - `link_visit`: Stores a strict `https://` URL plus optional button label; players complete it from the quest card via `POST /api/passes/{pass_id}/quests/{quest_id}/complete`.
  - `secret_code`: Stores only an `HMAC-SHA256` hash + per-quest salt in `config_json`, never exposing plaintext codes in read APIs, with per-user rate limiting (max 5 wrong attempts per minute).
  - `manual`: Admins can credit manual quests for players by username via `POST /api/passes/admin/quests/{quest_id}/grant` (`passes.quest.granted` audit log).

### Checkout, Gifting & Refunds

`POST /api/passes/{pass_id}/checkout` accepts `kind` in `("paid_pass", "levels", "gift_pass")`:

- `paid_pass` unlocks the paid track for the caller; `levels` purchases `1..500` levels (capped at `max_level`); `gift_pass` unlocks the paid track for `target_user_id` or `target_username` (self-gifting is rejected).
- Orders route through the native billing pipeline (`ShopOrder`, `ShopOrderItem` with `kind="pass"`, `ShopCoupon`, and optional `ShopInvoice` / XRechnung fields) using Stripe in production or demo mode (`use_demo`) when `settings.debug` is enabled.
- On refund or chargeback (`on_order_refunded`), MSM revokes the paid grant or purchased levels and revokes unused rewards fail-closed (redeemed coupons stay intact and revealed code-pool entries remain consumed).

### Permanent Account Level & Anti-Abuse

Across seasons, `achievement_service.berechne_konto_level` calculates a permanent account level from achievement points and verified active time:

$$\text{Total XP} = \text{earned\_points} + \left\lfloor \frac{\text{active\_time\_seconds}}{60} \right\rfloor \cdot 2$$

Advancing from level $L$ to $L+1$ requires `200 + 10 * (L - 1)` XP (`BASE_LEVEL_STEP_XP = 200`, `LEVEL_STEP_INCREMENT_XP = 10`), totaling 68,310 XP for level 100 (over 500 active hours plus achievements).

`record_activity_time` (`POST /api/social/activity/ping` / `/activity-time`) and `claim_self_reported` enforce server-side anti-abuse limits:

- **Per-ping cap:** `MAX_ACTIVITY_PING_SECONDS = 300` seconds across `general`, `ai_chat`, `server_admin`, and `command_exec`.
- **Global wall-clock lock:** Credits at most the elapsed wall-clock seconds since `last_active_at` across all categories combined, preventing multi-tab or multi-category inflation.
- **Daily cap:** `MAX_DAILY_ACTIVITY_SECONDS = 50,400` seconds (14 hours) per UTC day across all categories.
- **Account-age & startup reconciliation:** Total active time cannot exceed physical account age; self-reported friend streaks (`social_streak_10`, `100`, `1000`, `10000`) verify minimum account age; `reconcile_account_xp_integrity` clamps implausible legacy records on startup.

---

## Profile Privacy & Section Toggles

Profile visibility keeps the three-level baseline (`social_privacy`: `private`, `friends`, `public`) and adds four per-section switches via `PATCH /api/social/privacy`:

| Flag | Default | Controlled profile section |
| --- | --- | --- |
| `social_show_info` | `true` | Presence status and voluntary info text |
| `social_show_activity` | `true` | Active usage time statistics |
| `social_show_achievements` | `true` | Unlocked achievements and `account_level` |
| `social_show_passes` | `true` | Pass summary and earned pass badges (only when `passes_enabled`) |

Owners always see their full profile (`is_self = True`). Setting `social_privacy = "private"` disables section toggles and blocks external viewers (`restricted` / HTTP `404`). Security-sensitive badges (`nur_fuer_den_inhaber`, such as 2FA, vault, biometrics, or auto-lock) are always excluded from external views and point totals.

`ProfilKopf.tsx`, `Benutzerprofil.tsx`, `TageszeitHintergrund.tsx`, and `MauntingCardView.tsx` (avatar frame only, no banner) share this rendering consistently across Web, MSS, and Pontis.

---

## Shared Cosmetics Catalog, Zoned Templates & Shop Assortment

Passes and the native shop share a single catalog (`CosmeticItem`, `UserCosmetic`). Operators upload pass rewards under **Settings → Passes → Cosmetics**, and manage storefront pricing and shop availability separately under **Settings → Shop & Hoster → Catalog → Cosmetics** (accessible with either `passes.manage` or `shop.read`/`shop.write`, even when passes are disabled).

### Graphics Specifications, Auto-Resize & Sanitization

Every admin upload (`POST /api/cosmetics/admin`) is validated by `cosmetic_service.sanitize_cosmetic_upload` with higher limits and automatic downscaling when aspect ratios match (`±10%`):

| Kind | Target Dimensions (Min) | Max File Size | Allowed Formats | Extra Validation |
| --- | --- | --- | --- | --- |
| `avatar_frame` | `512 × 512 px` | 10 MiB (`10,485,760` bytes) | PNG, APNG, WebP, GIF | JPEG rejected; requires alpha channel with >= 95% transparency inside center circle (radius 32% of width, alpha <= 10) |
| `profile_banner` | `1200 × 320 px` | 15 MiB (`15,728,640` bytes) | PNG, APNG, WebP, GIF, JPEG | Larger 15:4 images scale cleanly per frame via Lanczos |
| `profile_background` | `1920 × 1080 px` | 25 MiB (`26,214,400` bytes) | PNG, APNG, WebP, GIF, JPEG | Larger 16:9 images scale cleanly per frame via Lanczos |

Upload pipeline limits (`cosmetic_service.py`, `body_limit.py` allowing 30 MiB): minimum `MIN_MEDIA_BYTES = 32` bytes, maximum `MAX_COSMETIC_FRAMES = 180` frames (frame durations clamped to `20..10,000` ms), Pillow `Image.verify()` followed by a clean pixel copy stripping EXIF/ICC/text metadata, encoded as WebP (`WEBP_QUALITY = 85`) alongside a static first-frame `_static.webp`.

### Labeled Zone Templates, Delivery & Cross-Client Rendering

- **Zoned templates:** `GET /api/cosmetics/templates/{kind}` (accessible for `passes.manage`, `shop.read`, or `panel.settings.read`) generates labeled PNG guide templates (`512×512`, `1200×320`, `1920×1080`): **Red** marks covered/mandatory clear areas, **Green** marks the main safe area visible across devices, and **Amber** marks crop/fade edges.
- **Delivery & reduced motion:** `GET /api/cosmetics/{cosmetic_id}/asset` serves WebP assets with ETag caching. `useReducedMotionUrl` leaves `blob:`/`data:` preview URLs untouched and appends `?static=1` to API URLs when `prefers-reduced-motion: reduce` is active, while `useBildquelle` fetches assets directly or via authenticated `apiStream` blobs.
- **UI integration:** Equipped cosmetics render in `Avatar.tsx` (including `MauntingCardView.tsx` with avatar frame only, no banner), `ProfilKopf.tsx`, and `SeitenTageszeitHintergrund` (`TageszeitHintergrund.tsx` rendering an `<img>` for reliable animated backgrounds). Revoking a pass reward or refunding a shop order calls `revoke_cosmetic_for_source` and unequips the slot only if no other active ownership remains.

---

## Code Pools (DIS-Encrypted Key Stock)

`PassCodePool` and `PassCodeEntry` let operators attach external activation keys or partner vouchers to pass tiers (`reward_type="code_pool"`) without persisting plaintext codes in database columns or logs.

- **Bulk import (`POST /api/passes/admin/code-pools/{pool_id}/codes`):** Splits newline/comma-separated input, trims whitespace, allows up to `MAX_BULK_IMPORT_CODES = 5000` codes per request (`MAX_CODE_LENGTH = 256`, no ASCII control characters), deduplicates via SHA-256 `code_hash` (`uq_pass_code_entries_pool_hash`), and encrypts each entry via `DisClient.encrypt` using AAD `msm:pass:code-pool:{pool_id}:entry`. Only `code_hint` (last characters) is stored unencrypted.
- **Atomic claim & exhaustion:** `claim_code_entry_for_reward` acquires one available entry using `SELECT ... FOR UPDATE SKIP LOCKED`, decrypts it via DIS, and binds it to the user's `UserPassReward`. Empty pools fail cleanly with HTTP `409 Conflict`.
- **Owner-only reveal & safe revocation:** `decrypt_reward_codes_map` decrypts codes only for `claimed_by_user_id == user_id` in **My collection** (`/profile?tab=collection`), masked until toggled. Admin endpoints never return plaintext codes. Revoking a reward marks `UserPassReward.revoked_at` without returning the revealed entry to the pool; pools still referenced by tiers cannot be deleted (`409 Conflict`).

---

## Signed Outbound Webhooks

Operators can register HTTPS webhook receivers under **Settings → Passes → Webhooks** (`/api/passes/admin/webhooks`).

### Events, SSRF Protection & Delivery Semantics

- **Events (`PASS_WEBHOOK_EVENTS`):** `pass.tier_claimed`, `pass.level_up`, `pass.completed`, `pass.paid_unlocked`, plus on-demand `pass.test` (`POST /api/passes/admin/webhooks/{endpoint_id}/test`). Endpoints can optionally filter by `pass_id`.
- **HTTPS & SSRF checks:** URLs (max `500` chars) must pass `validate_webhook_url` (strict `https://`, no credentials, no zone IDs, no local hostnames or private/loopback/link-local/multicast/non-global IPs). Before every delivery attempt, `_assert_public_webhook_target` resolves DNS and re-validates every target IP. Requests run with `follow_redirects=False` and `httpx.Timeout(connect=3.0, read=5.0, write=5.0, pool=3.0)`.
- **Retries & secret hygiene:** Transient errors (`5xx` or network errors) retry persistently up to `MAX_ATTEMPTS = 5` with `RETRY_BACKOFF_SECONDS = (30, 120, 600, 3600)`; `4xx` responses fail permanently. Payloads exceeding `64 KiB` fall back to a minimal truncated summary, and `_FORBIDDEN_PAYLOAD_KEYS` (`revealed_code`, `code_encrypted`, `raw_code`, `secret`, `secret_encrypted`, `plaintext_code`) are stripped recursively so `code_pool` events emit only metadata (`code_pool_id`, `code_pool_name`, `code_entry_id`, `code_hint`).

### Headers & HMAC-SHA256 Verification

Requests include `Content-Type: application/json`, `X-MSM-Event`, `X-MSM-Timestamp`, `X-MSM-Signature`, `X-MSM-Delivery-Id`, and `User-Agent: MSM-Pass-Webhook/1.0`. The signing secret (`whsec_...`) is DIS-encrypted with AAD `msm:pass:webhook:{endpoint_id}:secret` and shown once upon creation or rotation (`POST /api/passes/admin/webhooks/{endpoint_id}/rotate-secret`).

Python signature verification example:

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

## Singra Pass Tools, Permissions & Moderation

### Singra Operator Drafting (`pass_tools.py`, `pass_proposals.py`)

Singra provides three global tools gated on `passes_enabled = true` plus **both** permissions (`passes.manage` and `ai.passes.manage`):

- **`read_pass_planning_context` (`global_read`):** Reads recent passes (up to 25, including pricing, schedules, and instant perks), the filtered `available_quest_types` catalog, active `ShopCoupon` records (when `shop_enabled`), active `CosmeticItem` records (up to 40), `PassCodePool` summaries (up to 30), active `panel_modules`, and up to 20 personal plus 20 team active memories via `ai_memory_service` (redacted; sets `memories_unavailable: true` if DIS is unreachable).
- **`propose_pass_draft` (`global_write`, `immer_bestaetigen=True`):** Proposes a complete pass (1:1 parity with manual UI including optional open-ended schedule without `ends_at`, `instant_perks`, `level_price_cents`, `daily_checkin_xp`, `streak_bonus_xp`, default `status="draft"`), up to `200` tiers and `200` quests. Non-existent `cosmetic_id` references are strictly rejected.
- **`propose_pass_update` (`global_write`, `immer_bestaetigen=True`):** Updates an existing pass's metadata/pricing/schedule/perks and optionally appends up to `200` new tiers or `200` quests after confirmation.

### Permissions & Reward Revocation

| Permission | Scope | Purpose |
| --- | --- | --- |
| `passes.use` | Global (also allowed in `SHOP_ALLOWED_ROLE_PERMISSIONS`) | View passes, run daily check-ins, complete quests, claim rewards, access collection |
| `passes.manage` | Global | Manually manage passes/tiers/quests, cosmetics & templates, code pools, webhooks, grant paid passes/quests, and revoke rewards |
| `ai.passes.manage` | Global (combined with `passes.manage`) | Authorizes Singra to run `read_pass_planning_context`, `propose_pass_draft`, and `propose_pass_update` |

Operators can manually unlock paid access via `POST /api/passes/admin/passes/{pass_id}/grant` (`paid_source = "admin"`) or revoke an issued reward via `POST /api/passes/admin/rewards/{reward_id}/revoke` with a mandatory `reason` (`1..500` chars), recorded via `audit_service.record_privileged_action` (`passes.reward.revoked`).
