import { useEffect, useState } from 'react'
import { shopOrderApi, type ShopAddonPreviewDto } from '@/api/shop'

/**
 * Gesamtmenge je Add-on fuer angemeldete Kunden.
 *
 * Ohne Anmeldung oder ohne Server bleibt die Karte wie heute: kein Fehlertext,
 * kein leerer Platz, kein Flackern. Ein Fehlschlag wird still verworfen.
 */
export function useAddonPreviews(serverId?: number | null) {
  const [vorschauen, setVorschauen] = useState<Record<number, ShopAddonPreviewDto>>({})

  useEffect(() => {
    let aktiv = true
    void shopOrderApi
      .listAddonPreviews(serverId ?? undefined)
      .then((rows) => {
        if (!aktiv) return
        const next: Record<number, ShopAddonPreviewDto> = {}
        for (const row of rows) next[row.addon_id] = row
        setVorschauen(next)
      })
      .catch(() => {
        if (aktiv) setVorschauen({})
      })
    return () => {
      aktiv = false
    }
  }, [serverId])

  return vorschauen
}
