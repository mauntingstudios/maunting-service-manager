import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Activity, ArrowLeft, ExternalLink, ShieldCheck } from 'lucide-react'
import {
  PageHeader,
  SPRUNGZIEL_ABSTAND,
  Sprungleiste,
  buttonClasses,
} from '@maunting/ui'

const SECTIONS = [
  { id: 'overview', labelKey: 'docsMonitoring.nav.overview' },
  { id: 'targetsVsChannels', labelKey: 'docsMonitoring.nav.targetsVsChannels' },
  { id: 'probeTypes', labelKey: 'docsMonitoring.nav.probeTypes' },
  { id: 'scopes', labelKey: 'docsMonitoring.nav.scopes' },
  { id: 'maintenance', labelKey: 'docsMonitoring.nav.maintenance' },
  { id: 'statusPages', labelKey: 'docsMonitoring.nav.statusPages' },
  { id: 'quotas', labelKey: 'docsMonitoring.nav.quotas' },
  { id: 'ai', labelKey: 'docsMonitoring.nav.ai' },
  { id: 'glossary', labelKey: 'docsMonitoring.nav.glossary' },
] as const

function SectionHeading({
  id,
  title,
  intro,
}: {
  id: string
  title: string
  intro?: string
}) {
  return (
    <div id={id} className={`space-y-1.5 ${SPRUNGZIEL_ABSTAND}`}>
      <h2 className="font-headline text-title-md font-semibold text-on-surface">
        {title}
      </h2>
      {intro && (
        <p className="max-w-3xl text-sm leading-relaxed text-on-surface-variant">
          {intro}
        </p>
      )}
    </div>
  )
}

function DefinitionTable({
  items,
}: {
  items: ReadonlyArray<{ term: string; detail: string }>
}) {
  return (
    <dl className="divide-y divide-outline-variant/25 rounded-xl border border-outline-variant/30 bg-surface-container-low/50">
      {items.map((item) => (
        <div
          key={item.term}
          className="grid grid-cols-1 gap-1.5 p-3.5 sm:grid-cols-[minmax(12rem,17rem)_1fr] sm:gap-4"
        >
          <dt className="text-sm font-medium text-on-surface">{item.term}</dt>
          <dd className="text-sm leading-relaxed text-on-surface-variant">
            {item.detail}
          </dd>
        </div>
      ))}
    </dl>
  )
}

export function MonitoringDocs() {
  const { t } = useTranslation()

  const probeTypes = [
    { term: t('docsMonitoring.probeTypes.http.term'), detail: t('docsMonitoring.probeTypes.http.detail') },
    { term: t('docsMonitoring.probeTypes.tcp.term'), detail: t('docsMonitoring.probeTypes.tcp.detail') },
    { term: t('docsMonitoring.probeTypes.udp.term'), detail: t('docsMonitoring.probeTypes.udp.detail') },
    { term: t('docsMonitoring.probeTypes.minecraft.term'), detail: t('docsMonitoring.probeTypes.minecraft.detail') },
    { term: t('docsMonitoring.probeTypes.source.term'), detail: t('docsMonitoring.probeTypes.source.detail') },
    { term: t('docsMonitoring.probeTypes.process.term'), detail: t('docsMonitoring.probeTypes.process.detail') },
  ]

  const targetsVsChannels = [
    { term: t('docsMonitoring.targetsVsChannels.target.term'), detail: t('docsMonitoring.targetsVsChannels.target.detail') },
    { term: t('docsMonitoring.targetsVsChannels.channel.term'), detail: t('docsMonitoring.targetsVsChannels.channel.detail') },
    { term: t('docsMonitoring.targetsVsChannels.webhook.term'), detail: t('docsMonitoring.targetsVsChannels.webhook.detail') },
    { term: t('docsMonitoring.targetsVsChannels.events.term'), detail: t('docsMonitoring.targetsVsChannels.events.detail') },
  ]

  const scopes = [
    { term: t('docsMonitoring.scopes.customer.term'), detail: t('docsMonitoring.scopes.customer.detail') },
    { term: t('docsMonitoring.scopes.operator.term'), detail: t('docsMonitoring.scopes.operator.detail') },
  ]

  const glossary = [
    { term: t('docsMonitoring.glossary.probeType.term'), detail: t('docsMonitoring.glossary.probeType.detail') },
    { term: t('docsMonitoring.glossary.probe.term'), detail: t('docsMonitoring.glossary.probe.detail') },
    { term: t('docsMonitoring.glossary.target.term'), detail: t('docsMonitoring.glossary.target.detail') },
    { term: t('docsMonitoring.glossary.channel.term'), detail: t('docsMonitoring.glossary.channel.detail') },
    { term: t('docsMonitoring.glossary.incident.term'), detail: t('docsMonitoring.glossary.incident.detail') },
    { term: t('docsMonitoring.glossary.maintenance.term'), detail: t('docsMonitoring.glossary.maintenance.detail') },
    { term: t('docsMonitoring.glossary.statusPage.term'), detail: t('docsMonitoring.glossary.statusPage.detail') },
    { term: t('docsMonitoring.glossary.webhook.term'), detail: t('docsMonitoring.glossary.webhook.detail') },
  ]

  return (
    <div className="mx-auto max-w-4xl space-y-8 pb-12">
      <div className="flex flex-wrap items-center gap-3">
        <Link to="/docs" className={buttonClasses('ghost', 'sm')}>
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          {t('docsMonitoring.backToDocs')}
        </Link>
        <Link to="/monitoring" className={buttonClasses('secondary', 'sm')}>
          <Activity className="h-4 w-4" aria-hidden="true" />
          {t('docsMonitoring.openMonitoring')}
        </Link>
        <Link to="/docs/passes" className={buttonClasses('ghost', 'sm')}>
          {t('docsMonitoring.openPassesDocs')}
          <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>

      <PageHeader
        title={t('docsMonitoring.title')}
        description={t('docsMonitoring.subtitle')}
      />

      <Sprungleiste
        label={t('docsMonitoring.nav.ariaLabel')}
        ziele={SECTIONS.map((s) => ({ id: s.id, label: t(s.labelKey) }))}
      />

      <aside className="flex gap-3 rounded-xl border border-primary/25 bg-primary/5 p-4 text-sm text-on-surface-variant">
        <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
        <p className="leading-relaxed">{t('docsMonitoring.note')}</p>
      </aside>

      <section className="space-y-4">
        <SectionHeading
          id="overview"
          title={t('docsMonitoring.sections.overview.title')}
          intro={t('docsMonitoring.sections.overview.body')}
        />
      </section>

      <section className="space-y-4">
        <SectionHeading
          id="targetsVsChannels"
          title={t('docsMonitoring.sections.targetsVsChannels.title')}
          intro={t('docsMonitoring.sections.targetsVsChannels.intro')}
        />
        <DefinitionTable items={targetsVsChannels} />
      </section>

      <section className="space-y-4">
        <SectionHeading
          id="probeTypes"
          title={t('docsMonitoring.sections.probeTypes.title')}
          intro={t('docsMonitoring.sections.probeTypes.intro')}
        />
        <DefinitionTable items={probeTypes} />
      </section>

      <section className="space-y-4">
        <SectionHeading
          id="scopes"
          title={t('docsMonitoring.sections.scopes.title')}
          intro={t('docsMonitoring.sections.scopes.intro')}
        />
        <DefinitionTable items={scopes} />
      </section>

      <section className="space-y-4">
        <SectionHeading
          id="maintenance"
          title={t('docsMonitoring.sections.maintenance.title')}
          intro={t('docsMonitoring.sections.maintenance.body')}
        />
      </section>

      <section className="space-y-4">
        <SectionHeading
          id="statusPages"
          title={t('docsMonitoring.sections.statusPages.title')}
          intro={t('docsMonitoring.sections.statusPages.body')}
        />
      </section>

      <section className="space-y-4">
        <SectionHeading
          id="quotas"
          title={t('docsMonitoring.sections.quotas.title')}
          intro={t('docsMonitoring.sections.quotas.body')}
        />
      </section>

      <section className="space-y-4">
        <SectionHeading
          id="ai"
          title={t('docsMonitoring.sections.ai.title')}
          intro={t('docsMonitoring.sections.ai.body')}
        />
      </section>

      <section className="space-y-4">
        <SectionHeading
          id="glossary"
          title={t('docsMonitoring.sections.glossary.title')}
          intro={t('docsMonitoring.sections.glossary.intro')}
        />
        <DefinitionTable items={glossary} />
      </section>
    </div>
  )
}
