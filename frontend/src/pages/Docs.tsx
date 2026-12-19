import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { Activity, BookOpen, KeyRound, ArrowRight, BookOpenCheck, FileText, ExternalLink, Network, Plug, Ticket, Wrench } from 'lucide-react'
import { useEffectivePermissions } from '@/hooks/useHasPermission'
import { usePublicLegalSettings } from '@/hooks/usePublicLegalSettings'
import { resolveRouteAccessState } from '@/services/routeAccess'
import { PageHeader, buttonClasses } from '@maunting/ui'

export function Docs() {
  const { t } = useTranslation()
  const me = useEffectivePermissions()
  const canViewOperatorDocs =
    resolveRouteAccessState({ routeKey: 'docs', me, isLoading: false, error: null }) === 'allowed'
  const legal = usePublicLegalSettings()
  const imprintUrl = legal.imprint_enabled ? legal.imprint_url : ''

  return (
    <div className="msm-page mx-auto max-w-5xl">
      <PageHeader
        eyebrow={t('pageContext.help')}
        title={canViewOperatorDocs ? t('docsIndex.title') : t('docsIndex.helpTitle')}
        description={canViewOperatorDocs ? t('docsIndex.subtitle') : t('docsIndex.helpSubtitle')}
        status={<BookOpen className="h-6 w-6 text-primary" aria-hidden="true" />}
      />

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {canViewOperatorDocs && (
          <>
            <DocCard
              to="/docs/blueprints"
              icon={<BookOpenCheck className="w-6 h-6" />}
              title={t('docsIndex.blueprintsTitle')}
              description={t('docsIndex.blueprintsDesc')}
              cta={t('docsIndex.blueprintsLink')}
            />
            <DocCard
              to="/docs/oauth"
              icon={<KeyRound className="w-6 h-6" />}
              title={t('docsIndex.oauthTitle')}
              description={t('docsIndex.oauthDesc')}
              cta={t('docsIndex.oauthLink')}
            />
            <DocCard
              to="/docs/self-hosting"
              icon={<Network className="w-6 h-6" />}
              title={t('docsIndex.selfHostingTitle')}
              description={t('docsIndex.selfHostingDesc')}
              cta={t('docsIndex.selfHostingLink')}
            />
            <DocCard
              to="/docs/hoster-api"
              icon={<Plug className="w-6 h-6" />}
              title={t('docsIndex.hosterApiTitle')}
              description={t('docsIndex.hosterApiDesc')}
              cta={t('docsIndex.hosterApiLink')}
            />
            <DocCard
              to="/docs/passes"
              icon={<Ticket className="w-6 h-6" />}
              title={t('docsIndex.passesTitle')}
              description={t('docsIndex.passesDesc')}
              cta={t('docsIndex.passesLink')}
            />
            <DocCard
              to="/docs/monitoring"
              icon={<Activity className="w-6 h-6" />}
              title={t('docsIndex.monitoringTitle')}
              description={t('docsIndex.monitoringDesc')}
              cta={t('docsIndex.monitoringLink')}
            />
            <DocCard
              to="/docs/troubleshooting"
              icon={<Wrench className="w-6 h-6" />}
              title={t('docsIndex.troubleshootingTitle')}
              description={t('docsIndex.troubleshootingDesc')}
              cta={t('docsIndex.troubleshootingLink')}
            />
          </>
        )}
        <LegalCard imprintUrl={imprintUrl} />
      </div>
    </div>
  )
}

function DocCard({
  to, icon, title, description, cta,
}: {
  to: string
  icon: React.ReactNode
  title: string
  description: string
  cta: string
}) {
  return (
    <Link
      to={to}
      className="msm-card p-6 hover:border-secondary transition-colors group flex flex-col"
    >
      <div className="flex items-center gap-3 mb-3">
        <div className="w-10 h-10 rounded-full bg-surface-container-highest flex items-center justify-center text-secondary">
          {icon}
        </div>
        <h2 className="font-headline text-headline-sm text-primary">{title}</h2>
      </div>
      <p className="font-body-md text-body-md text-on-surface-variant flex-1 mb-4">
        {description}
      </p>
      <span className="inline-flex items-center gap-2 text-secondary group-hover:text-mint-accent font-label-md text-label-md">
        {cta}
        <ArrowRight className="w-4 h-4 group-hover:translate-x-0.5 transition-transform" />
      </span>
    </Link>
  )
}

function LegalCard({ imprintUrl }: { imprintUrl: string }) {
  const { t } = useTranslation()

  return (
    <div className="msm-card p-6">
      <div className="flex items-center gap-3 mb-3">
        <div className="w-10 h-10 rounded-full bg-surface-container-highest flex items-center justify-center text-secondary">
          <FileText className="w-6 h-6" />
        </div>
        <div>
          <h2 className="font-headline text-headline-sm text-primary">{t('docsIndex.legalTitle')}</h2>
          <p className="font-body-md text-sm text-on-surface-variant">{t('docsIndex.legalDesc')}</p>
        </div>
      </div>
      <div className="flex flex-wrap gap-3 pt-3">
        <Link to="/privacy" className={buttonClasses('secondary')}>
          <FileText className="w-4 h-4" />
          {t('docsIndex.privacyLink')}
        </Link>
        {imprintUrl && (
          <a
            href={imprintUrl}
            target="_blank"
            rel="noopener noreferrer"
            className={buttonClasses('secondary')}
          >
            <ExternalLink className="w-4 h-4" />
            {t('docsIndex.imprintLink')}
          </a>
        )}
      </div>
    </div>
  )
}
