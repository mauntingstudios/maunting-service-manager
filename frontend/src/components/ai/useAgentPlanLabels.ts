import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import type { AgentPlanBarLabels } from '@maunting/ui'

export function useAgentPlanLabels(): AgentPlanBarLabels {
  const { t } = useTranslation()
  return useMemo(
    () => ({
      regionLabel: t('ai.plan.regionLabel', 'Aufgabenliste'),
      completedTitle: t('ai.plan.completedTitle', 'Erledigt'),
      idleTitle: t('ai.plan.idleTitle', 'Aufgabenliste'),
      toggleExpand: t('ai.plan.toggleExpand', 'Aufgabenliste ausklappen'),
      toggleCollapse: t('ai.plan.toggleCollapse', 'Aufgabenliste einklappen'),
      dismiss: t('ai.plan.dismiss', 'Aufgabenliste ausblenden'),
    }),
    [t],
  )
}
