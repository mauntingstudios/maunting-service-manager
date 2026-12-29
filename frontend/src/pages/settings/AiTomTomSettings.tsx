import { useEffect, useState, type FormEvent } from 'react'
import { Car, ChevronDown, CircleCheck, CircleX, Save, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { aiApi } from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { Badge, Button, PasswordInput } from '@maunting/ui'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

/** Der TomTom-Schlüssel bleibt verschlüsselt im Backend und wird nie zurückgelesen. */
export function AiTomTomSettings({ canWrite, embedded = false }: { canWrite: boolean; embedded?: boolean }) {
  const { t } = useTranslation()
  const [configured, setConfigured] = useState(false)
  const [apiKey, setApiKey] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const [testStatus, setTestStatus] = useState<Awaited<ReturnType<typeof aiApi.testTomTomConnection>> | null>(null)

  useEffect(() => {
    let active = true
    aiApi.getTomTomStatus()
      .then((status) => {
        if (active) setConfigured(status.configured)
      })
      .catch(() => {
        if (active) toast.error(t('ai.tomtom.errors.load'))
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [t])

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (!canWrite || busy || !apiKey.trim()) return
    setBusy(true)
    try {
      const status = await aiApi.setTomTomKey(apiKey.trim())
      setConfigured(status.configured)
      setApiKey('')
      toast.success(t('ai.tomtom.saved'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.tomtom.errors.save'))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (
      !canWrite
      || busy
      || !await confirm({
        message: t('ai.tomtom.removeConfirm'),
        confirmText: t('common.delete'),
        danger: true,
      })
    ) return
    setBusy(true)
    try {
      const status = await aiApi.setTomTomKey('')
      setConfigured(status.configured)
      toast.success(t('ai.tomtom.removed'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.tomtom.errors.save'))
    } finally {
      setBusy(false)
    }
  }

  const testConnection = async () => {
    if (!canWrite || busy || !configured) return
    setBusy(true)
    setTestStatus(null)
    try {
      const status = await aiApi.testTomTomConnection()
      setTestStatus(status)
      if (status.traffic_status === 'available') toast.success(t('ai.tomtom.testAvailable'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.tomtom.errors.test'))
    } finally {
      setBusy(false)
    }
  }

  if (loading) return null

  const formContent = (
    <>
      <form className="space-y-3" onSubmit={save}>
        <div className="max-w-2xl">
          <PasswordInput
            label={t('ai.tomtom.apiKey')}
            autoComplete="new-password"
            maxLength={512}
            value={apiKey}
            disabled={!canWrite || busy}
            placeholder={configured ? t('ai.tomtom.configured') : t('ai.tomtom.placeholder')}
            onChange={(event) => setApiKey(event.target.value)}
            aria-label={t('ai.tomtom.apiKey')}
          />
        </div>
        {canWrite && (
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Button type="submit" size="sm" disabled={busy || !apiKey.trim()}>
              <Save className="h-4 w-4" aria-hidden="true" />
              {t('common.save')}
            </Button>
            {configured && (
              <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={() => void testConnection()}>
                <Car className="h-4 w-4" aria-hidden="true" />
                {t('ai.tomtom.test')}
              </Button>
            )}
            {configured && (
              <Button type="button" size="sm" variant="destructive" disabled={busy} onClick={() => void remove()}>
                <Trash2 className="h-4 w-4" aria-hidden="true" />
                {t('common.delete')}
              </Button>
            )}
          </div>
        )}
      </form>
      {testStatus && (
        <p className={`flex items-center gap-2 rounded-lg border p-3 text-xs ${
          testStatus.traffic_status === 'available'
            ? 'border-status-success/30 bg-status-success/10 text-status-success'
            : 'border-status-destructive/30 bg-status-destructive/10 text-status-destructive'
        }`} role="status">
          {testStatus.traffic_status === 'available'
            ? <CircleCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
            : <CircleX className="h-4 w-4 shrink-0" aria-hidden="true" />}
          {testStatus.traffic_status === 'available'
            ? t('ai.tomtom.testAvailable')
            : t(`ai.tomtom.testReasons.${testStatus.reason ?? 'provider_error'}`)}
        </p>
      )}
      <p className="text-xs text-on-surface-variant">{t('ai.tomtom.hint')}</p>
    </>
  )

  if (embedded) {
    return (
      <div className="py-3" aria-labelledby="ai-tomtom-title">
        <button
          type="button"
          onClick={() => setOpen((prev) => !prev)}
          aria-expanded={open}
          className="flex w-full items-center justify-between gap-3 rounded-lg px-1 py-1 text-left transition-colors hover:bg-surface-container-low/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          <div className="min-w-0 space-y-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <Car className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
              <h4 id="ai-tomtom-title" className="text-sm font-semibold text-on-surface">
                {t('ai.tomtom.title')}
              </h4>
              <Badge variant={configured ? 'success' : 'default'}>
                {configured ? t('aiSettings.integrations.connected') : t('aiSettings.integrations.optional')}
              </Badge>
            </div>
            <p className="text-xs text-on-surface-variant">{t('ai.tomtom.description')}</p>
          </div>
          <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-on-surface-variant">
            <span className="hidden sm:inline">{t(open ? 'aiSettings.integrations.collapse' : 'aiSettings.integrations.configure')}</span>
            <ChevronDown className={`h-4 w-4 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden="true" />
          </span>
        </button>
        {open && <div className="mt-3 space-y-3 border-t border-outline-variant/20 pt-3">{formContent}</div>}
      </div>
    )
  }

  return (
    <section className="msm-card space-y-4 p-6" aria-labelledby="ai-tomtom-title">
      <div className="flex items-center gap-2">
        <Car className="h-5 w-5 text-secondary" aria-hidden="true" />
        <h3 id="ai-tomtom-title" className="font-headline text-title-lg font-semibold text-on-surface">
          {t('ai.tomtom.title')}
        </h3>
      </div>
      <p className="max-w-3xl text-sm text-on-surface-variant">{t('ai.tomtom.description')}</p>
      {formContent}
    </section>
  )
}
