import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Copy,
  History,
  KeyRound,
  Pencil,
  Plus,
  RefreshCw,
  Send,
  Trash2,
  Webhook,
  X,
} from 'lucide-react'
import {
  Badge,
  Button,
  Checkbox,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Dropdown,
  Input,
  Spinner,
  Switch,
  Zustandsflaeche,
} from '@maunting/ui'
import {
  createPassWebhookAdmin,
  deletePassWebhookAdmin,
  listPassWebhookDeliveriesAdmin,
  listPassWebhooksAdmin,
  rotatePassWebhookSecretAdmin,
  testPassWebhookAdmin,
  updatePassWebhookAdmin,
  type PassDetailResponse,
  type PassWebhookDeliveryResponse,
  type PassWebhookEndpointResponse,
  type PassWebhookEvent,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

const WEBHOOK_EVENTS: readonly PassWebhookEvent[] = [
  'pass.tier_claimed',
  'pass.level_up',
  'pass.completed',
  'pass.paid_unlocked',
]

export interface PassWebhooksTabProps {
  passes: PassDetailResponse[]
}

export function PassWebhooksTab({ passes }: PassWebhooksTabProps) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'

  const [endpoints, setEndpoints] = useState<PassWebhookEndpointResponse[]>([])
  const [loading, setLoading] = useState(true)

  const [formOpen, setFormOpen] = useState(false)
  const [editingEndpoint, setEditingEndpoint] = useState<PassWebhookEndpointResponse | null>(null)
  const [name, setName] = useState('')
  const [url, setUrl] = useState('')
  const [selectedEvents, setSelectedEvents] = useState<PassWebhookEvent[]>([
    'pass.tier_claimed',
    'pass.level_up',
  ])
  const [passFilterId, setPassFilterId] = useState('')
  const [active, setActive] = useState(true)
  const [saving, setSaving] = useState(false)

  const [revealedSecret, setRevealedSecret] = useState<{ label: string; secret: string } | null>(
    null,
  )
  const [testingId, setTestingId] = useState<number | null>(null)
  const [expandedEndpointId, setExpandedEndpointId] = useState<number | null>(null)
  const [deliveries, setDeliveries] = useState<PassWebhookDeliveryResponse[]>([])
  const [loadingDeliveries, setLoadingDeliveries] = useState(false)

  const loadEndpoints = useCallback(async () => {
    setLoading(true)
    try {
      const list = await listPassWebhooksAdmin()
      setEndpoints(Array.isArray(list) ? list : [])
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [t])

  useEffect(() => {
    void loadEndpoints()
  }, [loadEndpoints])

  const loadDeliveries = useCallback(
    async (endpointId: number) => {
      setLoadingDeliveries(true)
      try {
        const list = await listPassWebhookDeliveriesAdmin(endpointId, 30)
        setDeliveries(Array.isArray(list) ? list : [])
      } catch (err: unknown) {
        toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
      } finally {
        setLoadingDeliveries(false)
      }
    },
    [t],
  )

  const passOptions = useMemo(
    () => [
      { value: '', label: t('passes.webhooks.allPasses') },
      ...passes.map((p) => ({
        value: String(p.id),
        label: p.title,
      })),
    ],
    [passes, t],
  )

  const openCreate = () => {
    setEditingEndpoint(null)
    setName('')
    setUrl('')
    setSelectedEvents(['pass.tier_claimed', 'pass.level_up'])
    setPassFilterId('')
    setActive(true)
    setFormOpen(true)
  }

  const openEdit = (ep: PassWebhookEndpointResponse) => {
    setEditingEndpoint(ep)
    setName(ep.name)
    setUrl(ep.url)
    setSelectedEvents(ep.events.length ? ep.events : ['pass.tier_claimed'])
    setPassFilterId(ep.pass_id ? String(ep.pass_id) : '')
    setActive(ep.active)
    setFormOpen(true)
  }

  const toggleEvent = (ev: PassWebhookEvent, checked: boolean) => {
    setSelectedEvents((prev) => {
      if (checked) {
        return prev.includes(ev) ? prev : [...prev, ev]
      }
      return prev.filter((item) => item !== ev)
    })
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim() || !url.trim() || selectedEvents.length === 0) return
    setSaving(true)
    try {
      const payload = {
        name: name.trim(),
        url: url.trim(),
        events: selectedEvents,
        pass_id: passFilterId ? Number(passFilterId) : null,
        active,
      }
      if (editingEndpoint) {
        await updatePassWebhookAdmin(editingEndpoint.id, payload)
      } else {
        const created = await createPassWebhookAdmin(payload)
        setRevealedSecret({ label: created.name, secret: created.secret })
      }
      toast.success(t('passes.webhooks.saved'))
      setFormOpen(false)
      await loadEndpoints()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSaving(false)
    }
  }

  const handleToggleActive = async (ep: PassWebhookEndpointResponse, nextActive: boolean) => {
    try {
      await updatePassWebhookAdmin(ep.id, { active: nextActive })
      setEndpoints((prev) =>
        prev.map((item) => (item.id === ep.id ? { ...item, active: nextActive } : item)),
      )
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const handleRotateSecret = async (ep: PassWebhookEndpointResponse) => {
    const ok = await confirm({
      title: t('passes.webhooks.rotateSecret'),
      message: t('passes.webhooks.rotateConfirm', { name: ep.name }),
      danger: true,
    })
    if (!ok) return
    try {
      const rotated = await rotatePassWebhookSecretAdmin(ep.id)
      setRevealedSecret({ label: ep.name, secret: rotated.secret })
      toast.success(t('passes.webhooks.secretRotated'))
      await loadEndpoints()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const handleSendTest = async (ep: PassWebhookEndpointResponse) => {
    setTestingId(ep.id)
    try {
      const result = await testPassWebhookAdmin(ep.id)
      if (result.status === 'delivered') {
        toast.success(t('passes.webhooks.testDelivered', { status: result.last_http_status ?? 200 }))
      } else {
        toast.error(
          t('passes.webhooks.testFailed', {
            error: result.last_error ?? String(result.last_http_status ?? 'error'),
          }),
        )
      }
      setExpandedEndpointId(ep.id)
      await loadDeliveries(ep.id)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setTestingId(null)
    }
  }

  const handleDelete = async (ep: PassWebhookEndpointResponse) => {
    const ok = await confirm({
      title: t('passes.webhooks.delete'),
      message: t('passes.webhooks.deleteConfirm', { name: ep.name }),
      danger: true,
    })
    if (!ok) return
    try {
      await deletePassWebhookAdmin(ep.id)
      if (expandedEndpointId === ep.id) {
        setExpandedEndpointId(null)
        setDeliveries([])
      }
      toast.success(t('passes.webhooks.deleted'))
      await loadEndpoints()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const toggleDeliveries = (endpointId: number) => {
    if (expandedEndpointId === endpointId) {
      setExpandedEndpointId(null)
      return
    }
    setExpandedEndpointId(endpointId)
    void loadDeliveries(endpointId)
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-on-surface">{t('passes.webhooks.heading')}</h3>
          <p className="text-xs text-on-surface-variant">{t('passes.webhooks.subtitle')}</p>
        </div>
        <Button type="button" size="sm" variant="primary" onClick={openCreate} className="gap-1.5">
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{t('passes.webhooks.create')}</span>
        </Button>
      </div>

      {revealedSecret && (
        <div
          data-testid="webhook-secret-once"
          className="rounded-2xl border border-primary/40 bg-primary/10 p-4 space-y-2.5"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-sm font-semibold text-on-surface">
                <KeyRound className="h-4 w-4 text-primary" aria-hidden="true" />
                <span>{t('passes.webhooks.secretOnceTitle', { name: revealedSecret.label })}</span>
              </div>
              <p className="text-xs text-on-surface-variant">{t('passes.webhooks.secretOnceHint')}</p>
            </div>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => setRevealedSecret(null)}
              aria-label={t('common.close')}
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <code className="flex-1 break-all rounded-xl border border-outline-variant/40 bg-surface-container-lowest px-3 py-2 font-mono text-xs font-semibold text-primary select-all">
              {revealedSecret.secret}
            </code>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => {
                void navigator.clipboard?.writeText(revealedSecret.secret)
                toast.success(t('passes.webhooks.secretCopied'))
              }}
              className="gap-1.5"
            >
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t('passes.webhooks.copySecret')}</span>
            </Button>
          </div>
        </div>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-10" role="status">
          <Spinner size="md" className="text-primary" />
          <span className="sr-only">{t('common.loading')}</span>
        </div>
      ) : endpoints.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('passes.webhooks.emptyTitle')}
          text={t('passes.webhooks.emptyText')}
        />
      ) : (
        <div className="space-y-3">
          {endpoints.map((ep) => {
            const expanded = expandedEndpointId === ep.id
            return (
              <div
                key={ep.id}
                data-testid={`webhook-endpoint-row-${ep.id}`}
                className="rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-4 space-y-3"
              >
                <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                  <div className="min-w-0 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Webhook className="h-4 w-4 text-primary" aria-hidden="true" />
                      <span className="font-semibold text-on-surface">{ep.name}</span>
                      <Badge variant={ep.active ? 'success' : 'default'}>
                        {ep.active ? t('passes.webhooks.active') : t('passes.webhooks.inactive')}
                      </Badge>
                      <Badge variant="default" className="font-mono">
                        {ep.secret_hint}
                      </Badge>
                      <Badge variant="info">
                        {ep.pass_title ?? t('passes.webhooks.allPasses')}
                      </Badge>
                    </div>
                    <p className="truncate font-mono text-xs text-on-surface-variant">{ep.url}</p>
                    <div className="flex flex-wrap gap-1.5">
                      {ep.events.map((ev) => (
                        <Badge key={ev} variant="default">
                          {t(`passes.webhooks.events.${ev}`, { defaultValue: ev })}
                        </Badge>
                      ))}
                    </div>
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    <Switch
                      checked={ep.active}
                      onCheckedChange={(checked) => void handleToggleActive(ep, checked)}
                      aria-label={t('passes.webhooks.toggleActive', { name: ep.name })}
                    />
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      onClick={() => void handleSendTest(ep)}
                      disabled={testingId === ep.id}
                      className="gap-1.5"
                    >
                      <Send className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{t('passes.webhooks.sendTest')}</span>
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      onClick={() => toggleDeliveries(ep.id)}
                      className="gap-1.5"
                    >
                      <History className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{t('passes.webhooks.deliveries')}</span>
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => void handleRotateSecret(ep)}
                      aria-label={t('passes.webhooks.rotateSecret')}
                    >
                      <RefreshCw className="h-4 w-4" aria-hidden="true" />
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => openEdit(ep)}
                      aria-label={t('passes.webhooks.edit')}
                    >
                      <Pencil className="h-4 w-4" aria-hidden="true" />
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => void handleDelete(ep)}
                      aria-label={t('passes.webhooks.delete')}
                    >
                      <Trash2 className="h-4 w-4 text-status-destructive" aria-hidden="true" />
                    </Button>
                  </div>
                </div>

                {expanded && (
                  <div
                    data-testid={`webhook-deliveries-${ep.id}`}
                    className="rounded-xl border border-outline-variant/25 bg-surface-container p-3 space-y-2"
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-on-surface">
                        {t('passes.webhooks.recentDeliveries')}
                      </span>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => void loadDeliveries(ep.id)}
                        disabled={loadingDeliveries}
                      >
                        {t('common.refresh')}
                      </Button>
                    </div>
                    {loadingDeliveries ? (
                      <div className="flex justify-center py-4" role="status">
                        <Spinner size="sm" className="text-primary" />
                        <span className="sr-only">{t('common.loading')}</span>
                      </div>
                    ) : deliveries.length === 0 ? (
                      <p className="text-xs text-on-surface-variant">
                        {t('passes.webhooks.noDeliveries')}
                      </p>
                    ) : (
                      <div className="space-y-1.5">
                        {deliveries.map((d) => (
                          <div
                            key={d.id}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-outline-variant/20 bg-surface-container-low px-3 py-2 text-xs"
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge
                                variant={
                                  d.status === 'delivered'
                                    ? 'success'
                                    : d.status === 'failed'
                                      ? 'destructive'
                                      : 'warning'
                                }
                              >
                                {t(`passes.webhooks.deliveryStatus.${d.status}`)}
                              </Badge>
                              <span className="font-medium text-on-surface">
                                {t(`passes.webhooks.events.${d.event_type}`, {
                                  defaultValue: d.event_type,
                                })}
                              </span>
                              <span className="text-on-surface-variant">
                                {t('passes.webhooks.attemptCount', { count: d.attempt })}
                              </span>
                              {d.last_http_status !== null && d.last_http_status !== undefined && (
                                <span className="font-mono text-on-surface-variant">
                                  HTTP {d.last_http_status}
                                </span>
                              )}
                              {d.last_error && (
                                <span className="text-status-destructive">{d.last_error}</span>
                              )}
                            </div>
                            <span className="text-on-surface-variant">
                              {new Date(d.created_at).toLocaleString(locale)}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      <Dialog open={formOpen} onOpenChange={setFormOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {editingEndpoint ? t('passes.webhooks.edit') : t('passes.webhooks.create')}
            </DialogTitle>
          </DialogHeader>
          <form onSubmit={(e) => void handleSave(e)} className="flex min-h-0 flex-1 flex-col">
            <div className="flex-1 space-y-4 overflow-y-auto p-6">
              <Input
                label={t('passes.webhooks.fields.name')}
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={120}
                required
              />
              <Input
                label={t('passes.webhooks.fields.url')}
                type="url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://example.com/webhooks/pass"
                maxLength={500}
                required
              />
              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.webhooks.fields.passFilter')}
                </span>
                <Dropdown
                  value={passFilterId}
                  onChange={setPassFilterId}
                  options={passOptions}
                  aria-label={t('passes.webhooks.fields.passFilter')}
                />
              </div>
              <div className="space-y-2">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.webhooks.fields.events')}
                </span>
                <div className="grid gap-2 sm:grid-cols-2">
                  {WEBHOOK_EVENTS.map((ev) => {
                    const checked = selectedEvents.includes(ev)
                    return (
                      <label
                        key={ev}
                        className="flex cursor-pointer items-center gap-2 rounded-xl border border-outline-variant/30 bg-surface-container px-3 py-2 text-xs font-medium text-on-surface"
                      >
                        <Checkbox
                          checked={checked}
                          onCheckedChange={(next) => toggleEvent(ev, next)}
                        />
                        <span>{t(`passes.webhooks.events.${ev}`)}</span>
                      </label>
                    )
                  })}
                </div>
              </div>
              <label className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container p-3">
                <span className="text-sm font-medium text-on-surface">
                  {t('passes.webhooks.fields.active')}
                </span>
                <Switch
                  checked={active}
                  onCheckedChange={setActive}
                  aria-label={t('passes.webhooks.fields.active')}
                />
              </label>
            </div>
            <DialogFooter>
              <Button
                type="button"
                variant="secondary"
                onClick={() => setFormOpen(false)}
                disabled={saving}
              >
                {t('common.cancel')}
              </Button>
              <Button
                type="submit"
                variant="primary"
                disabled={saving || !name.trim() || !url.trim() || selectedEvents.length === 0}
              >
                {t('common.save')}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  )
}
