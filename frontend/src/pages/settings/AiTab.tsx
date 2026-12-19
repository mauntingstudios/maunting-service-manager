import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { ArrowRight, BarChart3, Bot, KeyRound, Search, Sliders, Sparkles } from 'lucide-react'

import { AiMemoryManager } from '@/components/ai/AiMemoryManager'
import { AiSkillManager } from '@/components/ai/AiSkillManager'
import { TabBar, TabDef, buttonClasses } from '@maunting/ui'
import { useHasPermission } from '@/hooks/useHasPermission'
import { PassActiveQuotaBanner } from '@/components/passes/PassActiveQuotaBanner'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { AiContextSettings } from './AiContextSettings'
import { AiCostSettings } from './AiCostSettings'
import { AiWorkerSettings } from './AiWorkerSettings'
import { AiGuardianSettings } from './AiGuardianSettings'
import { AiMemorySearchSettings } from './AiMemorySearchSettings'
import { AiLearningSettings } from './AiLearningSettings'
import { AiProvidersSettings } from './AiProvidersSettings'
import { AiRouterSettingsCard } from './AiRouterSettingsCard'
import { AiUsageSettings } from './AiUsageSettings'
import { AiWebSearchSettings } from './AiWebSearchSettings'
import { AiSatelliteSettings } from './AiSatelliteSettings'
import { AiMapTilerSettings } from './AiMapTilerSettings'
import { AiTomTomSettings } from './AiTomTomSettings'
import { SearchEngineTab } from './SearchEngineTab'

export type AiSubTab = 'providers' | 'features' | 'limits' | 'usage' | 'searchEngine'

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

export function AiTab({ includeSearchEngine = false, initialTab }: AiTabProps = {}) {
  const { t } = useTranslation()
  const canRead = useHasPermission('panel.settings.read')
  const canWrite = useHasPermission('panel.settings.write')
  const canManageSkills = useHasPermission('ai.skills.manage')
  const canReadUsage = useHasPermission('ai.usage.read.all')
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const resolvedInitialTab: AiSubTab =
    initialTab === 'searchEngine' && !includeSearchEngine ? 'providers' : (initialTab ?? 'providers')
  const [activeTab, setActiveTab] = useState<AiSubTab>(resolvedInitialTab)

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
    <div className="space-y-6">
      <TabBar
        tabs={visibleTabs}
        active={activeTab}
        onChange={setActiveTab}
        ariaLabel={t('aiSettings.tabsAriaLabel')}
      />

      {activeTab === 'providers' && (
        <div className="space-y-6">
          <AiRouterSettingsCard canWrite={canWrite} />
          <AiProvidersSettings canWrite={canWrite} />
          <AiWorkerSettings canWrite={canWrite} />
          <AiContextSettings canWrite={canWrite} />
          <AiMemorySearchSettings canWrite={canWrite} />
          <AiCostSettings canWrite={canWrite} />
        </div>
      )}

      {activeTab === 'features' && (
        <div className="space-y-6">
          <AiGuardianSettings canWrite={canWrite} />
          <AiWebSearchSettings canWrite={canWrite} />
          <AiSatelliteSettings canWrite={canWrite} />
          <AiMapTilerSettings canWrite={canWrite} />
          <AiTomTomSettings canWrite={canWrite} />
          <AiLearningSettings canWrite={canWrite} />
          {canManageSkills && <AiSkillManager scope={{ kind: 'panel', canManage: canWrite }} />}
          <AiMemoryManager scope={{ kind: 'panel', canManage: canWrite }} />
        </div>
      )}

      {activeTab === 'limits' && (
        <div className="space-y-6">
          <div className="msm-card p-6">
            <div className="mb-3 flex items-center gap-2">
              <Bot className="h-5 w-5 text-primary" aria-hidden="true" />
              <h3 className="font-headline text-title-lg font-semibold text-on-surface">{t('aiSettings.title')}</h3>
            </div>
            <p className="max-w-3xl text-sm text-on-surface-variant">{t('aiSettings.description')}</p>
            <p className="mt-2 max-w-3xl text-xs text-on-surface-variant">{t('aiSettings.ruleHelp')}</p>
          </div>

          {passesEnabled ? (
            <PassActiveQuotaBanner scope="ai" />
          ) : (
            <section className="msm-card space-y-4 p-6">
              <p className="max-w-2xl text-sm text-on-surface-variant">
                {t('aiSettings.movedToRolesHint')}
              </p>
              <Link to="/roles" className={buttonClasses('primary', 'sm')}>
                {t('aiSettings.openRolesLink')}
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
            </section>
          )}
        </div>
      )}

      {activeTab === 'usage' && canReadUsage && (
        <div className="space-y-6">
          <AiUsageSettings />
        </div>
      )}

      {activeTab === 'searchEngine' && includeSearchEngine && (
        <SearchEngineTab />
      )}
    </div>
  )
}
