import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Info } from 'lucide-react'
import { Button } from '@maunting/ui'
import { useHasPermission } from '@/hooks/useHasPermission'
import { getPassBrandName } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

export type PassActiveQuotaScope = 'ai' | 'vault' | 'roles'

const TEXT_KEYS: Record<PassActiveQuotaScope | 'default', string> = {
  ai: 'passes.activeQuotaNotice.ai',
  vault: 'passes.activeQuotaNotice.vault',
  roles: 'passes.activeQuotaNotice.roles',
  default: 'passes.roleQuotaNotice',
}

export function PassActiveQuotaBanner({ scope }: { scope?: PassActiveQuotaScope }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const defaultPassName = usePublicSettingsStore((s) => s.default_pass_name)
  const customName = usePublicSettingsStore((s) => s.branding?.custom_name)
  const canManagePasses = useHasPermission('passes.manage')
  const canReadSettings = useHasPermission('panel.settings.read')

  if (!passesEnabled) return null
  const brandName = defaultPassName || getPassBrandName(customName)
  const textKey = scope ? TEXT_KEYS[scope] : TEXT_KEYS.default

  return (
    <div
      role="status"
      className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-primary/35 bg-primary/10 px-4 py-3 text-xs text-on-surface"
    >
      <div className="flex items-start gap-2.5 min-w-0 flex-1">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
        <p className="leading-relaxed">
          {t(textKey, { brand: brandName })}
        </p>
      </div>
      {(canManagePasses || canReadSettings) && (
        <Button
          type="button"
          size="sm"
          variant="secondary"
          onClick={() => navigate('/settings?tab=passes')}
        >
          {t('passes.openPassSettingsAction')}
        </Button>
      )}
    </div>
  )
}
