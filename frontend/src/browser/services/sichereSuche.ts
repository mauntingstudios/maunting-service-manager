import { istPontisApp } from '@/services/appUmgebung'
import { useEinstellungenStore } from './einstellungenStore'
import { istTauri, nativ, type SchutzStand } from './nativ'

export type SchutzGrund = 'jugendschutz' | 'dns' | null

export interface SuchSchutzErgebnis {
  sicher: boolean
  erzwungen: boolean
  grund: SchutzGrund
}

const SCHUTZ_CACHE_MS = 30_000
let schutzMerker: { stand: SchutzStand | null; bis: number } | null = null

/** Ermittelt den Grund einer erzwungenen SafeSearch-Pflicht (Jugendschutz oder Netzwerk-DNS). */
export function schutzGrund(stand: SchutzStand | null): SchutzGrund {
  if (!stand || stand.beschaedigt) return 'jugendschutz'
  if (stand.regeln.aktiv && stand.regeln.kategorien.includes('erwachsene')) return 'jugendschutz'
  if (stand.dns_safesearch) return 'dns'
  return null
}

/** Sichere Suche, sobald Jugendschutz oder Netzwerk-DNS sie erzwingt; im Zweifel ja. */
export function sichereSuche(stand: SchutzStand | null): boolean {
  return schutzGrund(stand) !== null
}

/** Für Tests und nach Schutzänderungen. */
export function leereSuchSchutzCache(): void {
  schutzMerker = null
}

/**
 * Ermittelt gemeinsam aus Jugendschutz, Router-/DNS-SafeSearch und Nutzereinstellung,
 * ob SafeSearch aktiv bzw. erzwungen ist.
 */
export async function ermittleSuchSchutz(optionen?: {
  timeoutMs?: number
  ohneCache?: boolean
  nurWennPontis?: boolean
}): Promise<SuchSchutzErgebnis> {
  const nutzerSafe = Boolean(useEinstellungenStore.getState().suchSafeSearch)
  if (optionen?.nurWennPontis && !(istTauri() && istPontisApp())) {
    return { sicher: nutzerSafe, erzwungen: false, grund: null }
  }

  const jetzt = Date.now()
  if (!optionen?.ohneCache && schutzMerker && schutzMerker.bis > jetzt) {
    const grund = schutzGrund(schutzMerker.stand)
    const erzwungen = grund !== null
    return { sicher: erzwungen || nutzerSafe, erzwungen, grund }
  }

  const timeoutMs = optionen?.timeoutMs ?? 1500
  let timer: ReturnType<typeof setTimeout> | null = null
  const versprechen = nativ
    .schutzStand()
    .then((ergebnis) => {
      if (ergebnis !== null) {
        schutzMerker = { stand: ergebnis, bis: Date.now() + SCHUTZ_CACHE_MS }
      }
      return ergebnis
    })
    .catch(() => null)
    .finally(() => {
      if (timer !== null) {
        clearTimeout(timer)
        timer = null
      }
    })

  const frist = new Promise<null>((resolve) => {
    timer = setTimeout(() => {
      timer = null
      resolve(null)
    }, timeoutMs)
  })

  const stand = await Promise.race([versprechen, frist])
  const grund = schutzGrund(stand)
  const erzwungen = grund !== null
  return { sicher: erzwungen || Boolean(useEinstellungenStore.getState().suchSafeSearch), erzwungen, grund }
}
