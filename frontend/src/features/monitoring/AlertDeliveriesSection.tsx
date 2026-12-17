import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { RefreshCw } from 'lucide-react'
import { Badge, Button, Dropdown, Spinner, Zustandsflaeche } from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import {
  listAlertChannels,
  listAlertDeliveries,
  type MonitoringAlertChannel,
  type MonitoringAlertDelivery,
  type MonitoringScope,
} from '@/api/monitoring'
import { toast } from '@/stores/toastStore'
import { formatZeitpunkt } from '@/lib/format'
import { still } from '@/lib/still'
import { alertChannelName, deliveryErrorLabel } from './format'

const STATUS_KEYS: Record<string, string> = {
  sent: 'monitoring.status.sent',
  failed: 'monitoring.status.failed',
  pending: 'monitoring.status.pending',
  suppressed: 'monitoring.status.suppressed',
  skipped: 'monitoring.status.skipped',
}

const STATUS_VARIANTS: Record<string, 'success' | 'destructive' | 'warning' | 'default'> = {
  sent: 'success',
  failed: 'destructive',
  pending: 'warning',
  suppressed: 'default',
  skipped: 'default',
}

function deliveryLabel(status: string, t: (key: string) => string): string {
  const key = STATUS_KEYS[status]
  return key ? t(key) : status || t('monitoring.status.unknown')
}

/** Zustellprotokoll der Alarmkanäle (Kunde oder Betreiber). */
export function AlertDeliveriesSection({ scope }: { scope: MonitoringScope }) {
  const { t, i18n } = useTranslation()
  const [deliveries, setDeliveries] = useState<MonitoringAlertDelivery[]>([])
  const [channels, setChannels] = useState<MonitoringAlertChannel[]>([])
  const [channelId, setChannelId] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)

  const loadChannels = useCallback(async () => {
    try {
      const list = await listAlertChannels(scope)
      setChannels(Array.isArray(list) ? list : [])
    } catch (err: unknown) {
      still(err, 'AlertDeliveriesSection.loadChannels')
    }
  }, [scope])

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(false)
    try {
      const list = await listAlertDeliveries(scope, {
        channelId: channelId ? Number(channelId) : null,
        limit: 50,
      })
      setDeliveries(Array.isArray(list) ? list : [])
    } catch (err: unknown) {
      setLoadError(true)
      toast.error(
        err instanceof SanitizedApiError ? err.message : t('monitoring.deliveries.loadFailed'),
      )
    } finally {
      setLoading(false)
    }
  }, [scope, channelId, t])

  useEffect(() => {
    void loadChannels()
  }, [loadChannels])

  useEffect(() => {
    void load()
  }, [load])

  return (
    <div className="msm-card space-y-4 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-headline text-headline-sm text-primary">
            {t('monitoring.deliveries.title')}
          </h2>
          <p className="mt-1 text-xs text-on-surface-variant">{t('monitoring.deliveries.hint')}</p>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <div className="w-52">
            <Dropdown
              value={channelId}
              onChange={setChannelId}
              options={[
                { value: '', label: t('monitoring.deliveries.allChannels') },
                ...channels.map((channel) => ({
                  value: String(channel.id),
                  label: alertChannelName(channel, t),
                })),
              ]}
              aria-label={t('monitoring.deliveries.channelFilter')}
            />
          </div>
          <Button type="button" variant="secondary" size="sm" onClick={() => void load()} disabled={loading}>
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            {t('monitoring.deliveries.refresh')}
          </Button>
        </div>
      </div>

      {loading ? (
        <div className="flex min-h-[8rem] items-center justify-center">
          <Spinner size="md" className="text-primary" />
        </div>
      ) : loadError ? (
        <Zustandsflaeche
          art="fehler"
          titel={t('monitoring.deliveries.loadFailed')}
          erneutLabel={t('monitoring.retry')}
          onErneut={() => void load()}
        />
      ) : deliveries.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('monitoring.deliveries.emptyTitle')}
          text={t('monitoring.deliveries.emptyText')}
        />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-outline-variant/30 text-xs uppercase tracking-wider text-on-surface-variant">
                <th className="py-2 pr-3 font-medium">{t('monitoring.deliveries.time')}</th>
                <th className="py-2 pr-3 font-medium">{t('monitoring.deliveries.channel')}</th>
                <th className="py-2 pr-3 font-medium">{t('monitoring.deliveries.event')}</th>
                <th className="py-2 pr-3 font-medium">{t('monitoring.deliveries.subject')}</th>
                <th className="py-2 pr-3 font-medium">{t('monitoring.deliveries.status')}</th>
                <th className="py-2 pr-3 font-medium">{t('monitoring.deliveries.attempt')}</th>
                <th className="py-2 font-medium">{t('monitoring.deliveries.error')}</th>
              </tr>
            </thead>
            <tbody>
              {deliveries.map((delivery) => (
                <tr key={delivery.id} className="border-b border-outline-variant/20 align-top">
                  <td className="whitespace-nowrap py-2 pr-3 text-xs text-on-surface-variant">
                    {delivery.created_at
                      ? formatZeitpunkt(new Date(delivery.created_at), i18n.language)
                      : '—'}
                  </td>
                  <td className="py-2 pr-3 text-xs">
                    {delivery.channel_type === 'email'
                      ? t('monitoring.alerts.typeEmail')
                      : t('monitoring.alerts.typeDiscord')}
                    {delivery.channel_id != null ? ` #${delivery.channel_id}` : ''}
                  </td>
                  <td className="py-2 pr-3 text-xs">{delivery.event_type || '—'}</td>
                  <td className="py-2 pr-3 text-xs">{delivery.subject || '—'}</td>
                  <td className="py-2 pr-3">
                    <Badge variant={STATUS_VARIANTS[delivery.status] ?? 'default'}>
                      {deliveryLabel(delivery.status, t)}
                    </Badge>
                  </td>
                  <td className="py-2 pr-3 text-xs">
                    {delivery.attempt ?? '—'}
                    {delivery.response_code != null ? ` (${delivery.response_code})` : ''}
                  </td>
                  <td className="break-words py-2 text-xs text-status-destructive">
                    {delivery.error ? deliveryErrorLabel(delivery.error, t) : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
