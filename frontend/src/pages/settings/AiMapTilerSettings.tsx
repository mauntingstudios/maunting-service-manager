import { useEffect, useState, type FormEvent } from 'react'
import { ChevronDown, Map, Save, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { aiApi } from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { Badge, Button, PasswordInput } from '@maunting/ui'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

/** Optionaler Browser-Key. Ohne ihn bleibt die Sentinel-Ansicht unverändert. */
export function AiMapTilerSettings({ canWrite, embedded = false }: { canWrite: boolean; embedded?: boolean }) {
  const { t } = useTranslation()
  const [configured, setConfigured] = useState(false)
  const [apiKey, setApiKey] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    let active = true
    aiApi.getMapTilerStatus()
      .then((s) => { if (active) setConfigured(s.configured) })
      .catch(() => { if (active) toast.error(t('ai.maptiler.errors.load')) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [t])

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (!canWrite || busy || !apiKey.trim()) return
    setBusy(true)
    try {
      const status = await aiApi.setMapTilerKey(apiKey.trim())
      setConfigured(status.configured)
      setApiKey('')
      toast.success(t('ai.maptiler.saved'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.maptiler.errors.save'))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!canWrite || busy || !await confirm({ message: t('ai.maptiler.removeConfirm'), confirmText: t('common.delete'), danger: true })) return
    setBusy(true)
    try {
      const status = await aiApi.setMapTilerKey('')
      setConfigured(status.configured)
      toast.success(t('ai.maptiler.removed'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.maptiler.errors.save'))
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
            label={t('ai.maptiler.apiKey')}
            autoComplete="new-password"
            maxLength={512}
            value={apiKey}
            disabled={!canWrite || busy}
            placeholder={configured ? t('ai.maptiler.configured') : t('ai.maptiler.placeholder')}
            onChange={(event) => setApiKey(event.target.value)}
            aria-label={t('ai.maptiler.apiKey')}
          />
        </div>
        {canWrite && (
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Button type="submit" size="sm" disabled={busy || !apiKey.trim()}>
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
      <p className="text-xs text-on-surface-variant">{t('ai.maptiler.hint')}</p>
    </>
  )

  if (embedded) {
    return (
      <div className="py-3" aria-labelledby="ai-maptiler-title">
        <button
          type="button"
          onClick={() => setOpen((prev) => !prev)}
          aria-expanded={open}
          className="flex w-full items-center justify-between gap-3 rounded-lg px-1 py-1 text-left transition-colors hover:bg-surface-container-low/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          <div className="min-w-0 space-y-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <Map className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
              <h4 id="ai-maptiler-title" className="text-sm font-semibold text-on-surface">
                {t('ai.maptiler.title')}
              </h4>
              <Badge variant={configured ? 'success' : 'default'}>
                {configured ? t('aiSettings.integrations.connected') : t('aiSettings.integrations.optional')}
              </Badge>
            </div>
            <p className="text-xs text-on-surface-variant">{t('ai.maptiler.description')}</p>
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
    <section className="msm-card space-y-4 p-6" aria-labelledby="ai-maptiler-title">
      <div className="flex items-center gap-2">
        <Map className="h-5 w-5 text-secondary" aria-hidden="true" />
        <h3 id="ai-maptiler-title" className="font-headline text-title-lg font-semibold text-on-surface">
          {t('ai.maptiler.title')}
        </h3>
      </div>
      <p className="max-w-3xl text-sm text-on-surface-variant">{t('ai.maptiler.description')}</p>
      {formContent}
    </section>
  )
}
