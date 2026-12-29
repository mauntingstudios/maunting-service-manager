import { useEffect, useState } from 'react'
import { ChevronDown, Globe2, Save, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { aiApi } from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { Badge, Button, PasswordInput } from '@maunting/ui'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

/**
 * Zugangsdaten für das Copernicus Data Space Ecosystem (CDSE / Sentinel).
 *
 * Die Zugangsdaten verlassen das Backend nie — die API meldet ausschließlich,
 * ob sie hinterlegt sind.
 */
export function AiSatelliteSettings({ canWrite, embedded = false }: { canWrite: boolean; embedded?: boolean }) {
  const { t } = useTranslation()
  const [configured, setConfigured] = useState(false)
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    let active = true
    aiApi.getSatelliteStatus()
      .then((status) => { if (active) setConfigured(status.configured) })
      .catch(() => { if (active) toast.error(t('ai.satellite.errors.load')) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [t])

  const save = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!canWrite || busy || !clientId.trim() || !clientSecret.trim()) return
    setBusy(true)
    try {
      const status = await aiApi.setSatelliteCredentials(clientId.trim(), clientSecret.trim())
      setConfigured(status.configured)
      setClientId('')
      setClientSecret('')
      toast.success(t('ai.satellite.saved'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.satellite.errors.save'))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!canWrite || busy) return
    if (!await confirm({
      message: t('ai.satellite.removeConfirm'),
      confirmText: t('common.delete'),
      danger: true,
    })) return
    setBusy(true)
    try {
      const status = await aiApi.setSatelliteCredentials('', '')
      setConfigured(status.configured)
      toast.success(t('ai.satellite.removed'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.satellite.errors.save'))
    } finally {
      setBusy(false)
    }
  }

  if (loading) return null

  const formContent = (
    <>
      <form className="space-y-3" onSubmit={save}>
        <div className="flex flex-wrap gap-3">
          <label className="min-w-[14rem] flex-1 space-y-1.5">
            <span className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              {t('ai.satellite.clientId')}
            </span>
            <input
              className="msm-input"
              type="text"
              autoComplete="off"
              maxLength={256}
              value={clientId}
              disabled={!canWrite || busy}
              placeholder={configured ? t('ai.satellite.configured') : t('ai.satellite.clientIdPlaceholder')}
              onChange={(event) => setClientId(event.target.value)}
              aria-label={t('ai.satellite.clientId')}
            />
          </label>

          <div className="min-w-[14rem] flex-1">
            <PasswordInput
              label={t('ai.satellite.clientSecret')}
              autoComplete="new-password"
              maxLength={512}
              value={clientSecret}
              disabled={!canWrite || busy}
              placeholder={configured ? t('ai.satellite.configured') : t('ai.satellite.clientSecretPlaceholder')}
              onChange={(event) => setClientSecret(event.target.value)}
              aria-label={t('ai.satellite.clientSecret')}
            />
          </div>
        </div>

        {canWrite && (
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Button type="submit" size="sm" disabled={busy || !clientId.trim() || !clientSecret.trim()}>
              <Save className="h-4 w-4" aria-hidden="true" />
              {t('common.save')}
            </Button>
            {configured && (
              <Button type="button" size="sm" variant="destructive" disabled={busy} onClick={() => void remove()}>
                <Trash2 className="h-4 w-4" aria-hidden="true" />
                {t('common.delete')}
              </Button>
            )}
          </div>
        )}
      </form>
      <p className="text-xs text-on-surface-variant">{t('ai.satellite.hint')}</p>
    </>
  )

  if (embedded) {
    return (
      <div className="py-3" aria-labelledby="ai-satellite-title">
        <button
          type="button"
          onClick={() => setOpen((prev) => !prev)}
          aria-expanded={open}
          className="flex w-full items-center justify-between gap-3 rounded-lg px-1 py-1 text-left transition-colors hover:bg-surface-container-low/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          <div className="min-w-0 space-y-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <Globe2 className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
              <h4 id="ai-satellite-title" className="text-sm font-semibold text-on-surface">
                {t('ai.satellite.title')}
              </h4>
              <Badge variant={configured ? 'success' : 'default'}>
                {configured ? t('aiSettings.integrations.connected') : t('aiSettings.integrations.optional')}
              </Badge>
            </div>
            <p className="text-xs text-on-surface-variant">{t('ai.satellite.description')}</p>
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
    <section className="msm-card space-y-4 p-6" aria-labelledby="ai-satellite-title">
      <div className="flex items-center gap-2">
        <Globe2 className="h-5 w-5 text-secondary" aria-hidden="true" />
        <h3 id="ai-satellite-title" className="font-headline text-title-lg font-semibold text-on-surface">
          {t('ai.satellite.title')}
        </h3>
      </div>
      <p className="max-w-3xl text-sm text-on-surface-variant">
        {t('ai.satellite.description')}
      </p>
      {formContent}
    </section>
  )
}
