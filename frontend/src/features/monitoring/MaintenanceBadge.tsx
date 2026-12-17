import { useTranslation } from 'react-i18next'
import { Wrench } from 'lucide-react'
import { Badge, Kurzinfo } from '@maunting/ui'
import type { PublicMaintenanceEntry } from '@/api/monitoring'
import { formatZeitpunkt } from '@/lib/format'
import { useNodeMaintenance } from '@/stores/maintenanceStore'

/** Wartungs-Badge für Server- und Node-Karten. */
export function MaintenanceBadge({ entry }: { entry: PublicMaintenanceEntry }) {
  const { t, i18n } = useTranslation()
  const titel = entry.title || t('monitoring.badge.maintenance')
  const ende = entry.ends_at ? formatZeitpunkt(new Date(entry.ends_at), i18n.language) : null
  const hint = ende
    ? t('monitoring.badge.maintenanceUntil', { title: titel, ends: ende })
    : t('monitoring.badge.maintenanceTitle', { title: titel })
  return (
    <Kurzinfo text={hint} seite="mitte" aussen="relative z-10 shrink-0">
      <Badge variant="warning" data-testid="maintenance-badge">
        <Wrench className="w-3 h-3 mr-1 inline" aria-hidden="true" />
        {t('monitoring.badge.maintenance')}
      </Badge>
    </Kurzinfo>
  )
}

/** Liest den Wartungsstatus eines Nodes aus dem öffentlichen Snapshot. */
export function NodeMaintenanceBadge({ nodeId }: { nodeId: number }) {
  const entry = useNodeMaintenance(nodeId)
  if (!entry) return null
  return <MaintenanceBadge entry={entry} />
}
