import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, Dropdown, Spinner, Zustandsflaeche } from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import {
  shopAdminApi,
  type AddonScope,
  type ShopAddonCategory,
  type ShopLegacyAddon,
} from '@/api/shop'
import { useHasPermission } from '@/hooks/useHasPermission'
import { toast } from '@/stores/toastStore'

interface LegacyDraft {
  category: ShopAddonCategory
  scope: AddonScope
}

const KATEGORIEN: ShopAddonCategory[] = ['disk', 'vault']

/**
 * Alte Add-ons ohne Umfang. Maik entscheidet pro Zeile, ob die Platte oder der
 * Tresor gemeint ist und ob es am Konto oder an einem Server haengt.
 */
export function ShopLegacyAddons() {
  const { t } = useTranslation()
  const canWrite =
    useHasPermission('shop.write') || useHasPermission('panel.settings.write')
  const [rows, setRows] = useState<ShopLegacyAddon[] | null>(null)
  const [entwuerfe, setEntwuerfe] = useState<Record<number, LegacyDraft>>({})
  const [busyId, setBusyId] = useState<number | null>(null)

  const laden = () => {
    void shopAdminApi
      .listLegacyAddons()
      .then((liste) => {
        setRows(liste)
        const next: Record<number, LegacyDraft> = {}
        for (const addon of liste) {
          next[addon.id] = {
            category: addon.category === 'vault' ? 'vault' : 'disk',
            scope: addon.scope ?? 'account',
          }
        }
        setEntwuerfe(next)
      })
      .catch((error: unknown) => {
        toast.error(
          error instanceof SanitizedApiError
            ? error.message
            : t('settings.shop.addons.legacy.fehler'),
        )
        setRows([])
      })
  }

  useEffect(() => {
    laden()
  }, [])

  const setze = (id: number, feld: keyof LegacyDraft, wert: string) => {
    setEntwuerfe((alt) => ({
      ...alt,
      [id]: { ...alt[id], [feld]: wert },
    }))
  }

  const speichern = async (addon: ShopLegacyAddon) => {
    const entwurf = entwuerfe[addon.id]
    if (!entwurf) return
    setBusyId(addon.id)
    try {
      await shopAdminApi.updateAddon(addon.id, {
        category: entwurf.category,
        scope: entwurf.scope,
      })
      toast.success(t('settings.shop.addons.legacy.gespeichert'))
      laden()
    } catch (error: unknown) {
      toast.error(
        error instanceof SanitizedApiError
          ? error.message
          : t('settings.shop.addons.legacy.fehler'),
      )
    } finally {
      setBusyId(null)
    }
  }

  const kategorieLabel = (category: ShopAddonCategory) =>
    category === 'vault'
      ? t('settings.shop.addons.katVault')
      : t('settings.shop.addons.katDisk')

  const kategorieOptionen = KATEGORIEN.map((kat) => ({
    value: kat,
    label: kategorieLabel(kat),
  }))

  const umfangOptionen = [
    { value: 'account', label: t('settings.shop.addons.umfangKonto') },
    { value: 'server', label: t('settings.shop.addons.umfangServer') },
  ]

  return (
    <section className="space-y-4">
      <div>
        <h3 className="font-headline text-base font-bold text-on-surface">
          {t('settings.shop.addons.legacy.titel')}
        </h3>
        <p className="mt-1 text-sm text-on-surface-variant">
          {t('settings.shop.addons.legacy.untertitel')}
        </p>
        {rows !== null && rows.length > 0 && (
          <p className="mt-2 rounded-xl border border-status-warning/40 bg-status-warning/10 px-3 py-2 text-sm font-medium text-on-surface">
            {t('settings.shop.addons.legacy.hinweis', { count: rows.length })}
          </p>
        )}
      </div>

      {rows === null ? (
        <div className="flex items-center gap-3 text-sm text-on-surface-variant">
          <Spinner size="sm" />
          {t('settings.shop.addons.laedt')}
        </div>
      ) : rows.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('settings.shop.addons.legacy.leer')}
          text={t('settings.shop.addons.legacy.leerText')}
        />
      ) : (
        <div className="space-y-2">
          {rows.map((addon) => {
            const entwurf = entwuerfe[addon.id]
            return (
              <div
                key={addon.id}
                className="msm-card space-y-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-4"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <h4 className="font-headline text-sm font-semibold text-on-surface">
                    {addon.name}
                  </h4>
                  <Badge variant="info">{addon.category}</Badge>
                  {addon.extra_storage_mb !== null && (
                    <Badge variant="default">{addon.extra_storage_mb} MB</Badge>
                  )}
                </div>

                <div className="text-xs text-on-surface-variant">
                  {addon.buyers.length === 0 ? (
                    <span>{t('settings.shop.addons.legacy.keineKaeufer')}</span>
                  ) : (
                    <ul className="space-y-1">
                      {addon.buyers.map((buyer) => (
                        <li key={`${buyer.user_id}-${buyer.server_id ?? 'konto'}`}>
                          {buyer.username}
                          {' · '}
                          {buyer.server_name ?? t('settings.shop.addons.legacy.ohneServer')}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                {entwurf && (
                  <div className="grid gap-3 sm:grid-cols-3">
                    <label className="space-y-1.5">
                      <span className="block text-xs font-medium text-on-surface">
                        {t('settings.shop.addons.kategorie')}
                      </span>
                      <Dropdown
                        value={entwurf.category}
                        onChange={(wert) => setze(addon.id, 'category', wert)}
                        options={kategorieOptionen}
                        aria-label={t('settings.shop.addons.kategorie')}
                      />
                    </label>
                    <label className="space-y-1.5">
                      <span className="block text-xs font-medium text-on-surface">
                        {t('settings.shop.addons.umfang')}
                      </span>
                      <Dropdown
                        value={entwurf.scope}
                        onChange={(wert) => setze(addon.id, 'scope', wert)}
                        options={umfangOptionen}
                        aria-label={t('settings.shop.addons.umfang')}
                      />
                    </label>
                    <div className="flex items-end">
                      <Button
                        variant="primary"
                        size="sm"
                        onClick={() => void speichern(addon)}
                        disabled={!canWrite || busyId === addon.id}
                      >
                        {t('settings.shop.addons.legacy.uebernehmen')}
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
