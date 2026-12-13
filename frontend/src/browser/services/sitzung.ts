/**
 * Die Kopplung des Browsers mit dem MSM-Panel.
 *
 * Ohne Kopplung ist der Browser ein Browser: Tabs, Suche, Schild, Lesezeichen.
 * Gekoppelt kommen Singra, Messenger, Notizen, Kalender und der Tresor dazu,
 * mit denselben Seiten und derselben Sitzungstechnik wie MSS
 * (`desktop/transport.ts`, `desktop/auth.ts`).
 *
 * `stand` sagt, was gerade gilt:
 * - `aus`: nie gekoppelt oder abgemeldet; die Module zeigen die Kopplung.
 * - `pruefen`: beim Start, bis die stille Anmeldung eine Antwort hat.
 * - `an`: angemeldet.
 * - `offline`: gekoppelt, aber das Panel antwortet nicht. Tresor, Notizen und
 *   Kalender arbeiten mit ihrem lokalen Spiegel weiter; alle 20 s wird erneut
 *   gefragt.
 * - `abgelehnt`: das Panel hat die Sitzung verweigert (Gerät entzogen). Nicht
 *   sofort vergessen: auch zwei gleichzeitige Rotationen sehen so aus. Der
 *   Nutzer koppelt neu oder meldet sich ab.
 */
import { useEffect } from 'react'
import { create } from 'zustand'

import { api, isNetworkOrOfflineError, SanitizedApiError } from '@/api/client'
import { ABGEMELDET } from '@/desktop/auth'
import {
  benachrichtigeSitzungWiederhergestellt,
  registriereSitzungsReconnect,
  stillAnmeldenDetail,
} from '@/desktop/transport'
import { useAuthStore } from '@/stores/authStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

import { konfig } from './nativ'

export type SitzungsStand = 'aus' | 'pruefen' | 'an' | 'offline' | 'abgelehnt'

interface SitzungZustand {
  stand: SitzungsStand
  /** Die Panel-Adresse, sobald eine eingetragen ist. */
  adresse: string | null
  setzen: (stand: SitzungsStand) => void
  adresseSetzen: (adresse: string | null) => void
}

export const useSitzung = create<SitzungZustand>()((set) => ({
  stand: 'pruefen',
  adresse: null,
  setzen: (stand) => set({ stand }),
  adresseSetzen: (adresse) => set({ adresse }),
}))

/** Gekoppelt, auch wenn das Panel gerade nicht antwortet. */
export function istGekoppelt(stand: SitzungsStand): boolean {
  return stand === 'an' || stand === 'offline'
}

const HERZSCHLAG_MS = 45_000
const NACHFRAGEN_MS = 20_000
/** So lange darf der Pruefzustand nach dem Start hoechstens stehen. */
const PRUEF_FRIST_MS = 30_000

/**
 * Stille Anmeldung beim Start und beim Wiederanlauf.
 *
 * Ein Fehler beim Wiederherstellen ist kein Beweis fuer eine fehlende Kopplung.
 * Er wird deshalb als `offline` gewertet: die Nachfrageschleife laeuft weiter.
 * Bis 12.12.2026 blieb stattdessen der Pruefzustand stehen — und der blendet
 * den Kopplungshinweis aus, sah also "scheinbar gekoppelt" aus, ohne eine
 * Verbindung zu haben. MSS faengt denselben Fehler an seiner Startstelle ab.
 */
async function anmeldenMitFrist(): Promise<SitzungsStand> {
  try {
    return await anmeldungPruefen()
  } catch {
    return 'offline'
  }
}

async function anmeldungPruefen(): Promise<SitzungsStand> {
  const ergebnis = await stillAnmeldenDetail()
  if (ergebnis.status === 'offline') return 'offline'
  if (ergebnis.status === 'abgelehnt') return ergebnis.grund === 'kein_token' ? 'aus' : 'abgelehnt'
  try {
    await Promise.race([
      useAuthStore.getState().checkAuth(),
      new Promise((_, ablehnen) => setTimeout(() => ablehnen(new Error('timeout')), 15_000)),
    ])
    const auth = useAuthStore.getState()
    // checkAuth schluckt Netz-/Auth-Fehler ohne Exception; ohne gültigen User ist die Sitzung nicht bereit.
    if (!auth.isAuthenticated || !auth.user) return 'offline'
    void usePublicSettingsStore.getState().refresh()
    return 'an'
  } catch {
    return 'offline'
  }
}

let aktiverReconnect: Promise<boolean> | null = null

/** Stellt die Browser-Sitzung im Single-Flight wieder her und benachrichtigt wartende Module. */
export async function verbindeErneut(): Promise<boolean> {
  if (aktiverReconnect) return aktiverReconnect
  aktiverReconnect = (async () => {
    const aktuellerStand = useSitzung.getState().stand
    if (aktuellerStand === 'aus') return false
    let k: Awaited<ReturnType<typeof konfig.laden>>
    try {
      k = await konfig.laden()
    } catch {
      return false
    }
    if (useSitzung.getState().stand === 'aus') return false
    if (!k?.backend_url || !k.eingerichtet) {
      useSitzung.getState().setzen('aus')
      return false
    }
    useSitzung.getState().adresseSetzen(k.backend_url)
    const neu = await anmeldenMitFrist()
    if (useSitzung.getState().stand === 'aus') return false
    useSitzung.getState().setzen(neu)
    if (neu === 'an') {
      benachrichtigeSitzungWiederhergestellt()
      return true
    }
    return false
  })().finally(() => {
    aktiverReconnect = null
  })
  return aktiverReconnect
}

/** Einmal in der Wurzel: Start, Herzschlag, Wiederanlauf, Abmelden. */
export function useSitzungsLauf(): void {
  const stand = useSitzung((s) => s.stand)

  useEffect(() => {
    registriereSitzungsReconnect(verbindeErneut)
    return () => {
      registriereSitzungsReconnect(null)
    }
  }, [])

  useEffect(() => {
    let aktiv = true
    void (async () => {
      const k = await konfig.laden().catch(() => null)
      if (!aktiv) return
      useSitzung.getState().adresseSetzen(k?.backend_url ?? null)
      if (!k?.backend_url || !k.eingerichtet) {
        useSitzung.getState().setzen('aus')
        return
      }
      const neu = await anmeldenMitFrist()
      if (!aktiv) return
      useSitzung.getState().setzen(neu)
      if (neu === 'an') {
        benachrichtigeSitzungWiederhergestellt()
      }
    })()
    return () => {
      aktiv = false
    }
  }, [])

  // Der Pruefzustand ist ein Durchgang, kein Dauerzustand. Haengt die stille
  // Anmeldung (IPC, Web-Lock, langsames Panel), gilt nach der Frist `offline`;
  // die Nachfrageschleife unten uebernimmt dann von selbst und die Oberflaeche
  // behauptet keine Kopplung mehr, die es gerade nicht gibt.
  useEffect(() => {
    if (stand !== 'pruefen') return
    const frist = setTimeout(() => {
      if (useSitzung.getState().stand === 'pruefen') useSitzung.getState().setzen('offline')
    }, PRUEF_FRIST_MS)
    return () => clearTimeout(frist)
  }, [stand])

  useEffect(() => {
    const abgemeldet = () => useSitzung.getState().setzen('aus')
    window.addEventListener(ABGEMELDET, abgemeldet)
    return () => window.removeEventListener(ABGEMELDET, abgemeldet)
  }, [])

  // Lebenszeichen des Geräts und Netz-/Auth-Überwachung im aktiven Zustand.
  useEffect(() => {
    if (stand !== 'an') return
    // Scheitert ein Herzschlag erst nach dem Abmelden, gilt er nicht mehr:
    // er schrieb sonst „offline“, und der Browser galt wieder als gekoppelt (bis 09.10.2026).
    let aktiv = true
    const aufOfflineSetzen = () => {
      if (aktiv) useSitzung.getState().setzen('offline')
    }
    const takt = setInterval(() => {
      api('/auth/devices/heartbeat', { method: 'POST' }).catch((fehler) => {
        if (!aktiv) return
        if (fehler instanceof SanitizedApiError && (fehler.status === 401 || fehler.status === 403)) {
          useSitzung.getState().setzen('offline')
          return
        }
        if (isNetworkOrOfflineError(fehler)) {
          useSitzung.getState().setzen('offline')
        }
      })
    }, HERZSCHLAG_MS)
    const abmeldenAuthAbo = useAuthStore.subscribe((state) => {
      if (aktiv && (!state.isAuthenticated || !state.user)) {
        useSitzung.getState().setzen('offline')
      }
    })
    window.addEventListener('offline', aufOfflineSetzen)
    window.addEventListener('msm:network-offline', aufOfflineSetzen)
    return () => {
      aktiv = false
      clearInterval(takt)
      abmeldenAuthAbo()
      window.removeEventListener('offline', aufOfflineSetzen)
      window.removeEventListener('msm:network-offline', aufOfflineSetzen)
    }
  }, [stand])

  // Aus dem Offline-Zustand selbst herausfinden: ohne Begrenzung wiederholen,
  // bis die Sitzung inklusive gültigem Benutzerkonto wiederhergestellt ist.
  useEffect(() => {
    if (stand !== 'offline') return
    let aktiv = true
    const nachfragen = () => {
      if (aktiv) void verbindeErneut()
    }
    const beiSichtbarkeit = () => {
      if (document.visibilityState === 'visible') nachfragen()
    }
    const takt = setInterval(nachfragen, NACHFRAGEN_MS)
    window.addEventListener('online', nachfragen)
    window.addEventListener('msm:network-online', nachfragen)
    document.addEventListener('visibilitychange', beiSichtbarkeit)
    return () => {
      aktiv = false
      clearInterval(takt)
      window.removeEventListener('online', nachfragen)
      window.removeEventListener('msm:network-online', nachfragen)
      document.removeEventListener('visibilitychange', beiSichtbarkeit)
    }
  }, [stand])
}
