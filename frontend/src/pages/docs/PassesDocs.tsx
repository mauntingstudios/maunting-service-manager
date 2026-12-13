import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import {
  ArrowLeft,
  Award,
  Bot,
  Eye,
  KeyRound,
  Layers,
  Palette,
  Plug,
  Radio,
  ShieldCheck,
  Ticket,
} from 'lucide-react'
import { CodeBlock } from '@/components/docs/CodeBlock'
import { PageHeader, Sprungleiste, SPRUNGZIEL_ABSTAND, buttonClasses } from '@maunting/ui'

const SECTIONS = [
  ['activation', 'activation'],
  ['progression', 'progression'],
  ['privacy', 'privacy'],
  ['cosmetics', 'cosmetics'],
  ['codePools', 'codePools'],
  ['webhooks', 'webhooks'],
  ['singra', 'singra'],
] as const

const NAMING_ITEMS = [
  'passes_enabled',
  'branding.custom_name',
  'title / season_name',
  'active_module_flags',
] as const

const LEVEL_ITEMS = [
  '200 + 10 * (L - 1)',
  'ACTIVITY_XP_PER_MINUTE = 2',
  '/profile?tab=collection',
  'reconcile_account_xp_integrity',
] as const

const PRIVACY_ITEMS = [
  'social_show_info',
  'social_show_activity',
  'social_show_achievements',
  'social_show_passes',
] as const

const COSMETIC_SPECS = [
  'avatar_frame',
  'profile_banner',
  'profile_background',
  'GET /api/cosmetics/templates/{kind}',
] as const

const CODE_POOL_KEYS = ['atomic', 'emptyPool', 'noRecycle', 'ownerDecrypt'] as const

const SINGRA_ITEMS = [
  'read_pass_planning_context',
  'propose_pass_draft',
  'propose_pass_update',
  'passes.use / passes.manage / ai.passes.manage',
  'POST /api/passes/admin/rewards/{id}/revoke',
] as const

const PASS_WEBHOOK_EVENTS = [
  'pass.tier_claimed',
  'pass.level_up',
  'pass.completed',
  'pass.paid_unlocked',
  'pass.test',
].join('\n')

const PASS_WEBHOOK_HEADERS = `Content-Type: application/json
X-MSM-Event: pass.tier_claimed
X-MSM-Timestamp: 1786120930
X-MSM-Signature: sha256=<hex>
X-MSM-Delivery-Id: <uuid4>
User-Agent: MSM-Pass-Webhook/1.0`

const VERIFY_PASS_WEBHOOK_PYTHON = `import hashlib
import hmac
import os
import time

SECRET = os.environ["MSM_PASS_WEBHOOK_SECRET"].encode()
TOLERANCE_SECONDS = 300


def verify(raw_body: bytes, timestamp: str, signature: str) -> bool:
    if not timestamp.isdigit() or abs(time.time() - int(timestamp)) > TOLERANCE_SECONDS:
        return False
    expected = "sha256=" + hmac.new(
        SECRET, f"{timestamp}.".encode() + raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)`

function SectionHeading({ id, icon, title }: { id: string; icon: React.ReactNode; title: string }) {
  return (
    <div className="mb-4 flex items-center gap-2">
      <span className="text-primary">{icon}</span>
      <h2 id={id} className={`${SPRUNGZIEL_ABSTAND} font-headline text-headline-md text-on-surface`}>
        {title}
      </h2>
    </div>
  )
}

function DefinitionTable({ rows }: { rows: { term: string; body: string; badge?: string }[] }) {
  return (
    <dl className="grid gap-px overflow-hidden rounded-xl border border-outline-variant bg-outline-variant md:grid-cols-2">
      {rows.map((row) => (
        <div key={row.term} className="bg-surface-container p-4">
          <dt className="flex flex-wrap items-center gap-2 text-sm font-semibold text-on-surface">
            <code className="rounded bg-surface-container-highest px-1.5 py-0.5 font-mono text-xs">
              {row.term}
            </code>
            {row.badge && (
              <span className="rounded-full bg-surface-container-highest px-2 py-0.5 font-mono text-label-sm text-on-surface-variant">
                {row.badge}
              </span>
            )}
          </dt>
          <dd className="mt-1 text-sm leading-6 text-on-surface-variant">{row.body}</dd>
        </div>
      ))}
    </dl>
  )
}

export function PassesDocs() {
  const { t } = useTranslation()

  return (
    <div className="msm-page mx-auto max-w-6xl">
      <PageHeader
        eyebrow={t('docsPasses.eyebrow')}
        title={t('docsPasses.title')}
        description={t('docsPasses.subtitle')}
        status={<Ticket className="h-6 w-6 text-primary" aria-hidden="true" />}
      />

      <div className="mb-6 flex flex-wrap gap-3">
        <Link to="/docs" className={buttonClasses('secondary', 'md')}>
          <ArrowLeft className="h-4 w-4" />
          {t('docsPasses.backToDocs')}
        </Link>
        <Link to="/passes" className={buttonClasses('secondary', 'md')}>
          <Award className="h-4 w-4" />
          {t('docsPasses.openPassesLink')}
        </Link>
        <Link to="/docs/hoster-api" className={buttonClasses('secondary', 'md')}>
          <Plug className="h-4 w-4" />
          {t('docsPasses.openHosterLink')}
        </Link>
      </div>

      <Sprungleiste
        label={t('docsPasses.navigationLabel')}
        ziele={SECTIONS.map(([id, key]) => ({ id, label: t(`docsPasses.${key}.title`) }))}
      />

      <aside
        className="mb-8 flex gap-3 rounded-xl border border-outline-variant bg-surface-container p-4"
        aria-labelledby="passes-optional-note"
      >
        <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
        <p id="passes-optional-note" className="text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.optionalNote')}
        </p>
      </aside>

      <section aria-labelledby="activation" className="mb-10">
        <SectionHeading id="activation" icon={<Layers className="h-5 w-5" />} title={t('docsPasses.activation.title')} />
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.activation.intro')}
        </p>
        <DefinitionTable
          rows={NAMING_ITEMS.map((item) => ({
            term: item,
            badge: t(`docsPasses.activation.namingItems.${item}.badge`),
            body: t(`docsPasses.activation.namingItems.${item}.body`),
          }))}
        />
      </section>

      <section aria-labelledby="progression" className="mb-10">
        <SectionHeading id="progression" icon={<Award className="h-5 w-5" />} title={t('docsPasses.progression.title')} />
        <p className="mb-3 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.progression.tracks')}
        </p>
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.progression.quests')}
        </p>
        <DefinitionTable
          rows={LEVEL_ITEMS.map((item) => ({
            term: item,
            badge: t(`docsPasses.progression.levelItems.${item}.badge`),
            body: t(`docsPasses.progression.levelItems.${item}.body`),
          }))}
        />
      </section>

      <section aria-labelledby="privacy" className="mb-10">
        <SectionHeading id="privacy" icon={<Eye className="h-5 w-5" />} title={t('docsPasses.privacy.title')} />
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.privacy.intro')}
        </p>
        <DefinitionTable
          rows={PRIVACY_ITEMS.map((item) => ({
            term: item,
            badge: t(`docsPasses.privacy.items.${item}.badge`),
            body: t(`docsPasses.privacy.items.${item}.body`),
          }))}
        />
      </section>

      <section aria-labelledby="cosmetics" className="mb-10">
        <SectionHeading id="cosmetics" icon={<Palette className="h-5 w-5" />} title={t('docsPasses.cosmetics.title')} />
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.cosmetics.intro')}
        </p>
        <DefinitionTable
          rows={COSMETIC_SPECS.map((spec) => ({
            term: spec,
            badge: t(`docsPasses.cosmetics.specs.${spec}.badge`),
            body: t(`docsPasses.cosmetics.specs.${spec}.body`),
          }))}
        />
      </section>

      <section aria-labelledby="codePools" className="mb-10">
        <SectionHeading id="codePools" icon={<KeyRound className="h-5 w-5" />} title={t('docsPasses.codePools.title')} />
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.codePools.intro')}
        </p>
        <DefinitionTable
          rows={CODE_POOL_KEYS.map((key) => ({
            term: t(`docsPasses.codePools.items.${key}.term`),
            badge: t(`docsPasses.codePools.items.${key}.badge`),
            body: t(`docsPasses.codePools.items.${key}.body`),
          }))}
        />
      </section>

      <section aria-labelledby="webhooks" className="mb-10">
        <SectionHeading id="webhooks" icon={<Radio className="h-5 w-5" />} title={t('docsPasses.webhooks.title')} />
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.webhooks.intro')}
        </p>
        <CodeBlock code={PASS_WEBHOOK_EVENTS} label={t('docsPasses.webhooks.eventsLabel')} testId="passes-webhook-events" />
        <CodeBlock code={PASS_WEBHOOK_HEADERS} label={t('docsPasses.webhooks.headersLabel')} testId="passes-webhook-headers" />
        <div className="my-4">
          <DefinitionTable
            rows={(['secret', 'retries'] as const).map((key) => ({
              term: t(`docsPasses.webhooks.delivery.${key}.term`),
              body: t(`docsPasses.webhooks.delivery.${key}.body`),
            }))}
          />
        </div>
        <CodeBlock
          code={VERIFY_PASS_WEBHOOK_PYTHON}
          label={t('docsPasses.webhooks.verifyLabel')}
          testId="passes-webhook-verify-python"
        />
      </section>

      <section aria-labelledby="singra" className="mb-10">
        <SectionHeading id="singra" icon={<Bot className="h-5 w-5" />} title={t('docsPasses.singra.title')} />
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.singra.intro')}
        </p>
        <DefinitionTable
          rows={SINGRA_ITEMS.map((item) => ({
            term: item,
            badge: t(`docsPasses.singra.items.${item}.badge`),
            body: t(`docsPasses.singra.items.${item}.body`),
          }))}
        />
      </section>
    </div>
  )
}
