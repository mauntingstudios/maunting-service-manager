import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import {
  ArrowLeft,
  Award,
  Bot,
  CreditCard,
  Eye,
  Layers,
  Palette,
  Plug,
  Plus,
  ShieldCheck,
  Store,
  Ticket,
} from 'lucide-react'
import { PageHeader, Sprungleiste, SPRUNGZIEL_ABSTAND, buttonClasses } from '@maunting/ui'

const SECTIONS = [
  ['activation', 'activation'],
  ['plans', 'plans'],
  ['storefront', 'storefront'],
  ['addons', 'addons'],
  ['privacy', 'privacy'],
  ['cosmetics', 'cosmetics'],
  ['singra', 'singra'],
] as const

const NAMING_ITEMS = [
  'passes_enabled',
  'branding.custom_name',
  'roles_vs_passes',
  'passes_disabled_fallback',
  'one_way_rule',
  'soft_cap_downgrade',
  'quota_lock',
] as const

const PLAN_ITEMS = [
  'presets',
  'billing_intervals',
  'reconcile_user_after_pass_change',
  'account_level',
  'tier_roles',
  'conflict_limits',
] as const

const STOREFRONT_ITEMS = [
  '/pass',
  'GET /api/passes/public',
  'PassShowcase',
] as const

const ADDON_ITEMS = [
  'extra_*',
  'ShopEntitlement',
  'pass_entitlement_service',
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
  'custom_uploads',
  'GET /api/cosmetics/templates/{kind}',
] as const

const SINGRA_ITEMS = [
  'read_pass_planning_context',
  'propose_pass_plan_upsert',
  'passes.use / passes.manage / ai.passes.manage',
  'POST /api/passes/admin/assign & revoke',
] as const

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

      <section aria-labelledby="plans" className="mb-10">
        <SectionHeading id="plans" icon={<CreditCard className="h-5 w-5" />} title={t('docsPasses.plans.title')} />
        <p className="mb-3 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.plans.tiersIntro')}
        </p>
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.plans.billingIntro')}
        </p>
        <DefinitionTable
          rows={PLAN_ITEMS.map((item) => ({
            term: item,
            badge: t(`docsPasses.plans.items.${item}.badge`),
            body: t(`docsPasses.plans.items.${item}.body`),
          }))}
        />
      </section>

      <section aria-labelledby="storefront" className="mb-10">
        <SectionHeading
          id="storefront"
          icon={<Store className="h-5 w-5" />}
          title={t('docsPasses.storefront.title')}
        />
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.storefront.intro')}
        </p>
        <DefinitionTable
          rows={STOREFRONT_ITEMS.map((item) => ({
            term: item,
            badge: t(`docsPasses.storefront.items.${item}.badge`),
            body: t(`docsPasses.storefront.items.${item}.body`),
          }))}
        />
      </section>

      <section aria-labelledby="addons" className="mb-10">
        <SectionHeading
          id="addons"
          icon={<Plus className="h-5 w-5" />}
          title={t('docsPasses.addons.title')}
        />
        <p className="mb-4 max-w-3xl text-sm leading-6 text-on-surface-variant">
          {t('docsPasses.addons.intro')}
        </p>
        <DefinitionTable
          rows={ADDON_ITEMS.map((item) => ({
            term: item,
            badge: t(`docsPasses.addons.items.${item}.badge`),
            body: t(`docsPasses.addons.items.${item}.body`),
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
