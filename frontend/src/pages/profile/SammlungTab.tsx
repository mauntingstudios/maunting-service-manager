import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Award } from 'lucide-react'
import { Button, Spinner, Zustandsflaeche } from '@maunting/ui'
import { getPassCollection, type PassCollectionResponse } from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { PassCollectionPanel } from '@/components/passes/PassCollectionPanel'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

export function SammlungTab() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const defaultPassName = usePublicSettingsStore((s) => s.default_pass_name)
  const [collection, setCollection] = useState<PassCollectionResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (!passesEnabled) {
      setLoading(false)
      return
    }
    setLoading(true)
    setLoadError(null)
    try {
      const data = await getPassCollection()
      setCollection(data)
    } catch (err: unknown) {
      setLoadError(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [passesEnabled, t])

  useEffect(() => {
    void load()
  }, [load])

  if (!passesEnabled) {
    return (
      <Zustandsflaeche
        art="leer"
        titel={t('passes.collection.rewardsHeading')}
        text={t('passes.emptyHint')}
      />
    )
  }

  if (loading && !collection) {
    return (
      <div className="flex min-h-[12rem] items-center justify-center">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (loadError && !collection) {
    return (
      <Zustandsflaeche
        art="fehler"
        titel={t('passes.loadFailed')}
        text={loadError}
        erneutLabel={t('common.retry')}
        onErneut={() => void load()}
      />
    )
  }

  if (!collection) return null

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-headline text-xl font-bold text-on-surface">
            {t('profile.tabs.collection')}
          </h2>
          <p className="mt-0.5 text-sm text-on-surface-variant">
            {t('profile.collectionSubtitle', { passName: defaultPassName })}
          </p>
        </div>
        <Button
          type="button"
          size="sm"
          variant="secondary"
          className="gap-1.5"
          onClick={() => navigate('/passes')}
        >
          <Award className="h-4 w-4" aria-hidden="true" />
          <span>{defaultPassName}</span>
        </Button>
      </div>

      <PassCollectionPanel collection={collection} />
    </div>
  )
}
