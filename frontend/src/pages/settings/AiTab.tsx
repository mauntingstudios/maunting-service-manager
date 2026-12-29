import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import {
  ArrowRight,
  BarChart3,
  BookOpen,
  Bot,
  Brain,
  ChevronDown,
  KeyRound,
  Plug,
  Route,
  Search,
  Sliders,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react'

import { AiMemoryManager } from '@/components/ai/AiMemoryManager'
import { AiSkillManager } from '@/components/ai/AiSkillManager'
import { TabBar, TabDef, buttonClasses } from '@maunting/ui'
import { useHasPermission } from '@/hooks/useHasPermission'
import { PassActiveQuotaBanner } from '@/components/passes/PassActiveQuotaBanner'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { AiIntegrationsPanel } from './AiIntegrationsPanel'
import { AiLearningSettings } from './AiLearningSettings'
import { AiProvidersSettings } from './AiProvidersSettings'
import { AiRouterSettingsCard } from './AiRouterSettingsCard'
import { AiSystemSettingsCard } from './AiSystemSettingsCard'
import { AiUsageSettings } from './AiUsageSettings'
import { SearchEngineTab } from './SearchEngineTab'

export type AiSubTab = 'providers' | 'features' | 'limits' | 'usage' | 'searchEngine'
type ProviderSectionTab = 'access' | 'router' | 'system'
type FeatureSectionTab = 'integrations' | 'skills' | 'memory'

export interface AiTabProps {
  includeSearchEngine?: boolean
  initialTab?: AiSubTab
}

const AI_TABS: TabDef<AiSubTab>[] = [
  { id: 'providers', labelKey: 'aiSettings.subtabs.providers', icon: KeyRound },
  { id: 'features', labelKey: 'aiSettings.subtabs.features', icon: Sparkles },
  { id: 'limits', labelKey: 'aiSettings.subtabs.limits', icon: Sliders },
  { id: 'usage', labelKey: 'aiSettings.subtabs.usage', icon: BarChart3 },
  { id: 'searchEngine', labelKey: 'settings.tabs.searchEngine', icon: Search },
]

const PROVIDER_SECTIONS: TabDef<ProviderSectionTab>[] = [
  { id: 'access', labelKey: 'aiSettings.providerSections.access', icon: KeyRound },
  { id: 'router', labelKey: 'aiSettings.providerSections.router', icon: Route },
  { id: 'system', labelKey: 'aiSettings.providerSections.system', icon: SlidersHorizontal },
]

const FEATURE_SECTIONS: TabDef<FeatureSectionTab>[] = [
  { id: 'integrations', labelKey: 'aiSettings.featureSections.integrations', icon: Plug },
  { id: 'skills', labelKey: 'aiSettings.featureSections.skills', icon: BookOpen },
  { id: 'memory', labelKey: 'aiSettings.featureSections.memory', icon: Brain },
]

export function AiTab({ includeSearchEngine = true, initialTab }: AiTabProps = {}) {
  const { t } = useTranslation()
  const canRead = useHasPermission('panel.settings.read')
  const canWrite = useHasPermission('panel.settings.write')
  const canManageSkills = useHasPermission('ai.skills.manage')
  const canReadUsage = useHasPermission('ai.usage.read.all')
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const resolvedInitialTab: AiSubTab =
    initialTab === 'searchEngine' && !includeSearchEngine ? 'providers' : (initialTab ?? 'providers')
  const [activeTab, setActiveTab] = useState<AiSubTab>(resolvedInitialTab)
  const [providerSection, setProviderSection] = useState<ProviderSectionTab>('access')
  const [featureSection, setFeatureSection] = useState<FeatureSectionTab>('integrations')

  useEffect(() => {
    if (!initialTab) return
    if (initialTab === 'searchEngine' && !includeSearchEngine) return
    if (initialTab === 'usage' && !canReadUsage) return
    setActiveTab(initialTab)
  }, [initialTab, includeSearchEngine, canReadUsage])

  const visibleTabs = useMemo(() => {
    return AI_TABS.filter((tab) => {
      if (tab.id === 'usage') return canReadUsage
      if (tab.id === 'searchEngine') return includeSearchEngine
      return true
    })
  }, [canReadUsage, includeSearchEngine])

  useEffect(() => {
    if (!visibleTabs.some((tab) => tab.id === activeTab)) {
      setActiveTab('providers')
    }
  }, [visibleTabs, activeTab])

  if (!canRead) {
    return <div className="msm-card p-6 text-sm text-on-surface-variant">{t('aiSettings.noPermission')}</div>
  }

  return (
    <div className="space-y-5">
      <TabBar
        tabs={visibleTabs}
        active={activeTab}
        onChange={setActiveTab}
        ariaLabel={t('aiSettings.tabsAriaLabel')}
      />

      {activeTab === 'providers' && (
        <div className="space-y-4">
          <div className="border-b border-outline-variant/25 pb-1">
            <TabBar
              tabs={PROVIDER_SECTIONS}
              active={providerSection}
              onChange={setProviderSection}
              variante="underline"
              einzeilig
              ariaLabel={t('aiSettings.providerSectionsAriaLabel')}
            />
          </div>

          {providerSection === 'access' && <AiProvidersSettings canWrite={canWrite} />}
          {providerSection === 'router' && <AiRouterSettingsCard canWrite={canWrite} />}
          {providerSection === 'system' && <AiSystemSettingsCard canWrite={canWrite} />}
        </div>
      )}

      {activeTab === 'features' && (
        <div className="space-y-4">
          <div className="border-b border-outline-variant/25 pb-1">
            <TabBar
              tabs={FEATURE_SECTIONS}
              active={featureSection}
              onChange={setFeatureSection}
              variante="underline"
              einzeilig
              ariaLabel={t('aiSettings.featureSectionsAriaLabel')}
            />
          </div>

          {featureSection === 'integrations' && (
            <AiIntegrationsPanel
              canWrite={canWrite}
              onOpenSearchEngineTab={includeSearchEngine ? () => setActiveTab('searchEngine') : undefined}
            />
          )}
          {featureSection === 'skills' && (
            <div className="space-y-4">
              <AiLearningSettings canWrite={canWrite} />
              {canManageSkills && <AiSkillManager scope={{ kind: 'panel', canManage: canWrite }} />}
            </div>
          )}
          {featureSection === 'memory' && (
            <AiMemoryManager scope={{ kind: 'panel', canManage: canWrite }} compactModalForm />
          )}
        </div>
      )}

      {activeTab === 'limits' && (
        <section className="msm-card space-y-4 p-5 sm:p-6">
          <div className="space-y-1.5">
            <div className="flex items-center gap-2">
              <Bot className="h-5 w-5 text-primary" aria-hidden="true" />
              <h3 className="font-headline text-title-lg font-semibold text-on-surface">
                {t('aiSettings.title')}
              </h3>
            </div>
            <p className="max-w-2xl text-sm text-on-surface-variant">{t('aiSettings.description')}</p>
          </div>

          {passesEnabled ? (
            <PassActiveQuotaBanner scope="ai" />
          ) : (
            <div className="flex flex-col gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/35 p-4 sm:flex-row sm:items-center sm:justify-between">
              <p className="max-w-xl text-sm text-on-surface-variant">
                {t('aiSettings.movedToRolesHint')}
              </p>
              <Link to="/roles" className={buttonClasses('primary', 'sm')}>
                {t('aiSettings.openRolesLink')}
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
            </div>
          )}

          <details className="group rounded-xl border border-outline-variant/25 bg-surface-container-low/25 px-4 py-2.5">
            <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-xs font-medium text-on-surface-variant hover:text-on-surface [&::-webkit-details-marker]:hidden">
              <span>{t('aiSettings.ruleHelpToggle')}</span>
              <ChevronDown className="h-4 w-4 transition-transform group-open:rotate-180" aria-hidden="true" />
            </summary>
            <p className="mt-2 max-w-3xl pb-1 text-xs leading-5 text-on-surface-variant">
              {t('aiSettings.ruleHelp')}
            </p>
          </details>
        </section>
      )}

      {activeTab === 'usage' && canReadUsage && (
        <AiUsageSettings canWrite={canWrite} />
      )}

      {activeTab === 'searchEngine' && includeSearchEngine && (
        <SearchEngineTab />
      )}
    </div>
  )
}
