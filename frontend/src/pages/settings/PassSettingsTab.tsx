import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, Spinner, Switch, Zustandsflaeche } from '@maunting/ui'
import { api, SanitizedApiError } from '@/api/client'
import { listPassesAdmin, type PassDetailResponse } from '@/api/passes'
import { shopStripeApi } from '@/api/shop'
import { PassAdminPanel } from '@/components/passes/PassAdminPanel'
import { useHasPermission } from '@/hooks/useHasPermission'
import { still } from '@/lib/still'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

export interface PassSettingsTabProps {
  onOpenShopSetup?: () => void
  onOpenShopCosmetics?: () => void
}

export function PassSettingsTab({
  onOpenShopSetup,
  onOpenShopCosmetics,
}: PassSettingsTabProps = {}) {
  const { t } = useTranslation()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const canWriteSettings = useHasPermission('panel.settings.write')
  const [passes, setPasses] = useState<PassDetailResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [toggling, setToggling] = useState(false)
  const [stripeConfigured, setStripeConfigured] = useState<boolean | null>(null)

  const loadPasses = useCallback(async () => {
    if (!passesEnabled) {
      setPasses([])
      setLoading(false)
      return
    }
    setLoading(true)
    try {
      const data = await listPassesAdmin()
      setPasses(data)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [passesEnabled, t])

  useEffect(() => {
    void loadPasses()
  }, [loadPasses])

  useEffect(() => {
    let active = true
    void shopStripeApi
      .status()
      .then((res) => {
        if (active && typeof res?.configured === 'boolean') {
          setStripeConfigured(res.configured)
        }
      })
      .catch((err: unknown) => {
        still(err, 'PassSettingsTab.stripeStatus')
        if (active) setStripeConfigured(null)
      })
    return () => {
      active = false
    }
  }, [])

  const handleTogglePassesEnabled = async (nextValue: boolean) => {
    if (!canWriteSettings || toggling) return
    setToggling(true)
    try {
      await api('/settings', {
        method: 'PATCH',
        body: JSON.stringify({ passes_enabled: nextValue }),
      })
      await usePublicSettingsStore.getState().refresh()
      toast.success(
        nextValue ? t('settings.passesModuleActivated') : t('settings.passesModuleDeactivated'),
      )
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('settings.loadFailed'))
    } finally {
      setToggling(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <h2 className="font-headline text-lg font-bold text-on-surface">
            {t('passes.admin.heading')}
          </h2>
          <p className="mt-1 max-w-3xl text-sm leading-relaxed text-on-surface-variant">
            {t('passes.admin.subtitle')}
          </p>
        </div>

        <label className="flex shrink-0 items-center gap-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/80 px-3.5 py-2">
          <Badge variant={passesEnabled ? 'success' : 'warning'}>
            {passesEnabled ? t('settings.shop.aktiv') : t('settings.shop.inaktiv')}
          </Badge>
          <Switch
            checked={passesEnabled}
            onCheckedChange={(checked) => void handleTogglePassesEnabled(checked)}
            disabled={!canWriteSettings || toggling}
            aria-label={t('settings.passesEnabled')}
          />
        </label>
      </div>

      {passesEnabled && stripeConfigured === false && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-status-warning/35 bg-status-warning/10 px-4 py-2.5 text-xs text-on-surface">
          <span>{t('passes.admin.paymentLinkHint')}</span>
          {onOpenShopSetup && (
            <Button type="button" size="sm" variant="secondary" onClick={onOpenShopSetup}>
              {t('passes.admin.openShopPaymentSettings')}
            </Button>
          )}
        </div>
      )}

      {!passesEnabled ? (
        <Zustandsflaeche
          art="leer"
          titel={t('passes.emptyTitle')}
          text={t('settings.passesDisabledManageHint')}
        />
      ) : loading && passes.length === 0 ? (
        <div className="flex min-h-[12rem] items-center justify-center">
          <Spinner size="lg" className="text-primary" />
        </div>
      ) : (
        <PassAdminPanel
          passes={passes}
          stripeConfigured={stripeConfigured}
          onOpenShopSetup={onOpenShopSetup}
          onOpenShopCosmetics={onOpenShopCosmetics}
          onRefresh={loadPasses}
        />
      )}
    </div>
  )
}
