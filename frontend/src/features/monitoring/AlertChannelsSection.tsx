import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Bell, Pencil, Plus, Send, Trash2 } from 'lucide-react'
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  Dropdown,
  Input,
  Spinner,
  Switch,
  Zustandsflaeche,
} from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import {
  createAlertChannel,
  deleteAlertChannel,
  listAlertChannels,
  testAlertChannel,
  updateAlertChannel,
  type AlertChannelType,
  type MonitoringAlertChannel,
  type MonitoringAlertChannelCreate,
  type MonitoringAlertChannelUpdate,
  type MonitoringScope,
} from '@/api/monitoring'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'
import { formatZeitpunkt } from '@/lib/format'
import { alertChannelName, deliveryErrorLabel } from './format'

interface ChannelFormValues {
  channelType: AlertChannelType
  label: string
  email: string
  webhookUrl: string
  enabled: boolean
}

interface ChannelDialogProps {
  open: boolean
  channel: MonitoringAlertChannel | null
  scope: MonitoringScope
  discordAllowed: boolean
  busy: boolean
  onClose: () => void
  onSubmit: (values: ChannelFormValues) => void
}

function ChannelDialog({
  open,
  channel,
  scope,
  discordAllowed,
  busy,
  onClose,
  onSubmit,
}: ChannelDialogProps) {
  const { t } = useTranslation()
  const [type, setType] = useState<AlertChannelType>('email')
  const [label, setLabel] = useState('')
  const [email, setEmail] = useState('')
  const [webhookUrl, setWebhookUrl] = useState('')
  const [enabled, setEnabled] = useState(true)

  useEffect(() => {
    if (!open) return
    setType(channel?.channel_type ?? 'email')
    setLabel(channel?.label ?? '')
    setEmail(channel?.email_address ?? '')
    setWebhookUrl('')
    setEnabled(channel?.enabled ?? true)
  }, [open, channel])

  const effType = channel ? channel.channel_type : type
  const heading = channel ? t('monitoring.alerts.editTitle') : t('monitoring.alerts.addTitle')
  const discordLocked = !channel && type === 'discord_webhook' && !discordAllowed
  const canSubmit = effType === 'email' ? email.trim().length > 0 : !!channel || webhookUrl.trim().length > 0

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onClose() }}>
      <DialogContent aria-label={heading} className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (!canSubmit || discordLocked) return
            onSubmit({
              channelType: effType,
              label: label.trim(),
              email: email.trim(),
              webhookUrl: webhookUrl.trim(),
              enabled,
            })
          }}
          className="space-y-4 p-6"
        >
          <h2 className="pr-10 font-headline text-headline-sm text-primary">{heading}</h2>
          {!channel && (
            <div>
              <label className="mb-1.5 block font-label-md text-label-md uppercase tracking-wider text-on-surface-variant">
                {t('monitoring.alerts.typeLabel')}
              </label>
              <Dropdown
                value={type}
                onChange={(value) => setType(value as AlertChannelType)}
                disabled={busy}
                options={[
                  { value: 'email', label: t('monitoring.alerts.typeEmail') },
                  {
                    value: 'discord_webhook',
                    label: t('monitoring.alerts.typeDiscord'),
                    disabled: !discordAllowed,
                  },
                ]}
                aria-label={t('monitoring.alerts.typeLabel')}
              />
            </div>
          )}
          {discordLocked && (
            <p className="text-xs text-status-warning">{t('monitoring.alerts.discordLocked')}</p>
          )}
          <Input
            label={t('monitoring.alerts.labelField')}
            value={label}
            onChange={(event) => setLabel(event.target.value)}
            maxLength={120}
            disabled={busy}
            placeholder={t('monitoring.alerts.labelPlaceholder')}
          />
          {effType === 'email' ? (
            <>
              <Input
                label={t('monitoring.alerts.emailField')}
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                maxLength={254}
                disabled={busy}
                required
              />
              <p className="text-xs text-on-surface-variant">
                {scope === 'customer'
                  ? t('monitoring.alerts.emailCustomerHint')
                  : t('monitoring.alerts.emailOperatorHint')}
              </p>
            </>
          ) : (
            <>
              <Input
                label={t('monitoring.alerts.webhookField')}
                type="url"
                value={webhookUrl}
                onChange={(event) => setWebhookUrl(event.target.value)}
                maxLength={512}
                disabled={busy}
                required={!channel}
                placeholder="https://discord.com/api/webhooks/…"
              />
              <p className="text-xs text-on-surface-variant">
                {channel ? t('monitoring.alerts.webhookKeepHint') : t('monitoring.alerts.webhookHint')}
              </p>
            </>
          )}
          <label className="flex items-center justify-between gap-3">
            <span className="text-sm font-medium text-on-surface">
              {t('monitoring.alerts.enabledField')}
            </span>
            <Switch
              checked={enabled}
              onCheckedChange={setEnabled}
              disabled={busy}
              aria-label={t('monitoring.alerts.enabledField')}
            />
          </label>
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={busy || !canSubmit || discordLocked}>
              {busy ? <Spinner /> : null}
              {t('common.save')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

interface AlertChannelsSectionProps {
  scope: MonitoringScope
  discordAllowed: boolean
}

/** Alarmkanäle (E-Mail, optional Discord-Webhook) mit Test und Löschen. */
export function AlertChannelsSection({ scope, discordAllowed }: AlertChannelsSectionProps) {
  const { t, i18n } = useTranslation()
  const [channels, setChannels] = useState<MonitoringAlertChannel[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [editing, setEditing] = useState<MonitoringAlertChannel | null>(null)
  const [saving, setSaving] = useState(false)
  const [testingId, setTestingId] = useState<number | null>(null)
  const [togglingId, setTogglingId] = useState<number | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(false)
    try {
      const res = await listAlertChannels(scope)
      setChannels(Array.isArray(res) ? res : [])
    } catch (err: unknown) {
      setLoadError(true)
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.alerts.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [scope, t])

  useEffect(() => {
    void load()
  }, [load])

  const openCreate = () => {
    setEditing(null)
    setDialogOpen(true)
  }

  const openEdit = (channel: MonitoringAlertChannel) => {
    setEditing(channel)
    setDialogOpen(true)
  }

  const handleSubmit = async (values: ChannelFormValues) => {
    setSaving(true)
    try {
      if (editing) {
        const payload: MonitoringAlertChannelUpdate = {
          label: values.label || null,
          enabled: values.enabled,
        }
        if (editing.channel_type === 'email') {
          payload.email_address = values.email || null
        } else if (values.webhookUrl) {
          payload.webhook_url = values.webhookUrl
        }
        await updateAlertChannel(editing.id, payload)
        toast.success(t('monitoring.alerts.updated'))
      } else {
        const payload: MonitoringAlertChannelCreate = {
          scope,
          channel_type: values.channelType,
          label: values.label || null,
          email_address: values.channelType === 'email' ? values.email : null,
          webhook_url: values.channelType === 'discord_webhook' ? values.webhookUrl : null,
          enabled: values.enabled,
        }
        await createAlertChannel(payload)
        toast.success(t('monitoring.alerts.created'))
      }
      setDialogOpen(false)
      setEditing(null)
      await load()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.alerts.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  const handleToggle = async (channel: MonitoringAlertChannel, enabled: boolean) => {
    setTogglingId(channel.id)
    try {
      const res = await updateAlertChannel(channel.id, { enabled })
      setChannels((prev) => prev.map((item) => (item.id === channel.id ? res : item)))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.alerts.saveFailed'))
    } finally {
      setTogglingId(null)
    }
  }

  const handleTest = async (channel: MonitoringAlertChannel) => {
    setTestingId(channel.id)
    try {
      const delivery = await testAlertChannel(channel.id)
      if (delivery.status === 'sent') {
        toast.success(t('monitoring.alerts.testSent'))
      } else {
        toast.error(delivery.error ? deliveryErrorLabel(delivery.error, t) : t('monitoring.alerts.testFailed'))
      }
      await load()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.alerts.testFailed'))
    } finally {
      setTestingId(null)
    }
  }

  const handleDelete = async (channel: MonitoringAlertChannel) => {
    const name = alertChannelName(channel, t)
    const ok = await confirm({
      title: t('monitoring.alerts.deleteTitle'),
      message: t('monitoring.alerts.deleteMessage', { name }),
      confirmText: t('common.delete'),
      danger: true,
    })
    if (!ok) return
    try {
      await deleteAlertChannel(channel.id)
      toast.success(t('monitoring.alerts.deleted'))
      await load()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.alerts.deleteFailed'))
    }
  }

  return (
    <div className="msm-card space-y-4 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-headline text-headline-sm text-primary">
            {t('monitoring.alerts.title')}
          </h2>
          <p className="mt-1 text-xs text-on-surface-variant">{t('monitoring.alerts.hint')}</p>
        </div>
        <Button type="button" onClick={openCreate} className="gap-1.5">
          <Plus className="h-4 w-4" aria-hidden="true" />
          {t('monitoring.alerts.addButton')}
        </Button>
      </div>

      {loading ? (
        <div className="flex min-h-[8rem] items-center justify-center">
          <Spinner size="md" className="text-primary" />
        </div>
      ) : loadError ? (
        <Zustandsflaeche
          art="fehler"
          titel={t('monitoring.alerts.loadFailed')}
          erneutLabel={t('monitoring.retry')}
          onErneut={() => void load()}
        />
      ) : channels.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('monitoring.alerts.emptyTitle')}
          text={t('monitoring.alerts.emptyText')}
        />
      ) : (
        <div className="space-y-2">
          {channels.map((channel) => {
            const name = alertChannelName(channel, t)
            return (
              <div
                key={channel.id}
                className="flex flex-col gap-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/80 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Bell className="h-4 w-4 text-primary" aria-hidden="true" />
                    <span className="font-semibold text-on-surface">{name}</span>
                    <Badge variant="info">
                      {channel.channel_type === 'email'
                        ? t('monitoring.alerts.typeEmail')
                        : t('monitoring.alerts.typeDiscord')}
                    </Badge>
                    {!channel.enabled && (
                      <Badge variant="default">{t('monitoring.alerts.disabledBadge')}</Badge>
                    )}
                  </div>
                  <p className="break-all text-xs text-on-surface-variant">
                    {channel.channel_type === 'email'
                      ? channel.email_address
                      : channel.webhook_configured
                        ? t('monitoring.alerts.webhookConfigured')
                        : t('monitoring.alerts.webhookMissing')}
                    {' · '}
                    {channel.last_tested_at
                      ? t('monitoring.alerts.lastTested', {
                          time: formatZeitpunkt(new Date(channel.last_tested_at), i18n.language),
                        })
                      : t('monitoring.alerts.neverTested')}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Switch
                    checked={channel.enabled}
                    onCheckedChange={(checked) => void handleToggle(channel, checked)}
                    disabled={togglingId === channel.id}
                    aria-label={t('monitoring.alerts.toggleLabel', { name })}
                  />
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => void handleTest(channel)}
                    disabled={testingId === channel.id}
                  >
                    <Send className="h-3.5 w-3.5" aria-hidden="true" />
                    {testingId === channel.id
                      ? t('monitoring.alerts.testing')
                      : t('monitoring.alerts.test')}
                  </Button>
                  <Button type="button" size="sm" variant="ghost" onClick={() => openEdit(channel)}>
                    <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                    {t('common.edit')}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="text-status-destructive"
                    onClick={() => void handleDelete(channel)}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    {t('common.delete')}
                  </Button>
                </div>
              </div>
            )
          })}
        </div>
      )}

      <ChannelDialog
        open={dialogOpen}
        channel={editing}
        scope={scope}
        discordAllowed={discordAllowed}
        busy={saving}
        onClose={() => {
          setDialogOpen(false)
          setEditing(null)
        }}
        onSubmit={(values) => void handleSubmit(values)}
      />
    </div>
  )
}
