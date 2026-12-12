/**
 * Spiegelung von KI-Chat-Dateianhängen in den persönlichen Tresor.
 *
 * Wenn die Option aktiv ist, werden im Singra-Chat hochgeladene Dateien
 * automatisch in einen gesonderten Ordner („KI-Anhänge“) im persönlichen
 * Tresor abgelegt. Nur der Haupt-Chat spiegelt — der Maunting-Docs-Chat
 * ruft die Spiegelung nicht auf.
 *
 * Ist der Tresor gerade gesperrt, bleiben die Anhänge ausschließlich flüchtig
 * und kontogebunden im Arbeitsspeicher (keine Klartext-IndexedDB-Ablage).
 * Bei Sperre, Abmeldung oder Kontowechsel wird die Warteschlange geleert und
 * vorhandene Bytes genullt.
 */

import { angemeldetesKonto, beiKontowechsel } from '@/lib/angemeldetesKonto'
import { still } from '@/lib/still'
import { registerSessionCleanup } from '@/stores/sessionCleanupRegistry'
import { useVaultStore } from './vaultStore'

export const KI_SPIEGELUNG_KEY = 'msm_vault_mirror_chat_attachments'
export const KI_ORDNER_NAME = 'KI-Anhänge'

const ALT_DB_NAME = 'msm_ki_spiegelung_db'
export const MAX_WARTENDE_DATEIEN = 20
export const MAX_WARTENDE_BYTES = 50 * 1024 * 1024

interface WartendeDatei {
  id: string
  name: string
  type: string
  lastModified: number
  daten: Uint8Array
  erstelltAm: number
  versuche: number
}

let warteschlange: { kontoId: number | null; eintraege: WartendeDatei[]; gesamtBytes: number } = {
  kontoId: null,
  eintraege: [],
  gesamtBytes: 0,
}

let altDbBereinigt = false
let warteschlangenEpoche = 0
let ordnerAnlageLauf: Promise<string> | null = null

function spiegelungSchluessel(kontoId: number | null): string {
  return kontoId !== null ? `${KI_SPIEGELUNG_KEY}:konto:${kontoId}` : KI_SPIEGELUNG_KEY
}

function loescheAlteKlartextDb(): void {
  if (altDbBereinigt) return
  altDbBereinigt = true
  try {
    if (typeof indexedDB !== 'undefined' && typeof indexedDB.deleteDatabase === 'function') {
      indexedDB.deleteDatabase(ALT_DB_NAME)
    }
  } catch (err) {
    still(err, 'kiAnhangSpiegelung:altDbLoeschen')
  }
}

export function leereSpiegelWarteschlange(): void {
  warteschlangenEpoche += 1
  for (const eintrag of warteschlange.eintraege) {
    try {
      eintrag.daten.fill(0)
    } catch (err) {
      still(err, 'kiAnhangSpiegelung:wischeBytes')
    }
  }
  warteschlange = { kontoId: null, eintraege: [], gesamtBytes: 0 }
}

registerSessionCleanup(leereSpiegelWarteschlange)
beiKontowechsel(() => {
  leereSpiegelWarteschlange()
})

async function inWarteschlangeLegen(datei: File): Promise<void> {
  loescheAlteKlartextDb()
  const konto = angemeldetesKonto()
  if (konto === null) return
  if (warteschlange.kontoId !== konto) {
    leereSpiegelWarteschlange()
    warteschlange.kontoId = konto
  }
  const epoche = warteschlangenEpoche
  if (datei.size > MAX_WARTENDE_BYTES) return
  try {
    const roh = new Uint8Array(await datei.arrayBuffer())
    if (
      epoche !== warteschlangenEpoche ||
      angemeldetesKonto() !== konto ||
      warteschlange.kontoId !== konto ||
      roh.byteLength > MAX_WARTENDE_BYTES
    ) {
      roh.fill(0)
      return
    }
    while (
      warteschlange.eintraege.length >= MAX_WARTENDE_DATEIEN ||
      (warteschlange.eintraege.length > 0 && warteschlange.gesamtBytes + roh.byteLength > MAX_WARTENDE_BYTES)
    ) {
      const aelteste = warteschlange.eintraege.shift()
      if (aelteste) {
        warteschlange.gesamtBytes = Math.max(0, warteschlange.gesamtBytes - aelteste.daten.byteLength)
        aelteste.daten.fill(0)
      }
    }
    const eintrag: WartendeDatei = {
      id: typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random()}`,
      name: datei.name,
      type: datei.type,
      lastModified: datei.lastModified,
      daten: roh,
      erstelltAm: Date.now(),
      versuche: 0,
    }
    warteschlange.eintraege.push(eintrag)
    warteschlange.gesamtBytes += roh.byteLength
  } catch (err) {
    still(err, 'kiAnhangSpiegelung:inWarteschlangeLegen')
  }
}

export function kiSpiegelungAktiv(): boolean {
  try {
    const konto = angemeldetesKonto()
    return localStorage.getItem(spiegelungSchluessel(konto)) === 'true'
  } catch {
    return false
  }
}

export function setKiSpiegelungAktiv(aktiv: boolean): void {
  try {
    const konto = angemeldetesKonto()
    localStorage.setItem(spiegelungSchluessel(konto), aktiv ? 'true' : 'false')
    if (konto !== null) {
      localStorage.removeItem(KI_SPIEGELUNG_KEY)
    }
  } catch (err) {
    still(err, 'kiAnhangSpiegelung:setAktiv')
  }
}

/**
 * Findet oder erstellt den Tresor-Ordner „KI-Anhänge“.
 */
async function findeOderErstelleKiOrdner(): Promise<string> {
  const store = useVaultStore.getState()
  const ordner = store.items.find(
    (i) => i.category === 'ordner' && i.service === KI_ORDNER_NAME && !i.trashedAt,
  )
  if (ordner) return ordner.id
  if (ordnerAnlageLauf) return ordnerAnlageLauf
  ordnerAnlageLauf = store.ordnerAnlegen(KI_ORDNER_NAME).finally(() => {
    ordnerAnlageLauf = null
  })
  return await ordnerAnlageLauf
}

/**
 * Spiegelt eine Datei in den Tresor, wenn die Option aktiv ist.
 * Blockiert den Chat-Upload niemals und wirft bei Fehlern keine blockierenden Exceptions.
 */
export async function spiegleAnhangInTresor(datei: File): Promise<void> {
  loescheAlteKlartextDb()
  if (!kiSpiegelungAktiv()) return
  const konto = angemeldetesKonto()
  if (konto === null) return
  const epoche = warteschlangenEpoche

  const store = useVaultStore.getState()
  if (store.isUnlocked && store.userKey) {
    try {
      const ordnerId = await findeOderErstelleKiOrdner()
      if (epoche !== warteschlangenEpoche || angemeldetesKonto() !== konto) return
      await store.dateiHinzufuegen(datei, ordnerId)
    } catch (err) {
      still(err, 'kiAnhangSpiegelung:direktSpiegeln')
      if (epoche !== warteschlangenEpoche || angemeldetesKonto() !== konto) return
      await inWarteschlangeLegen(datei)
    }
  } else {
    await inWarteschlangeLegen(datei)
  }
}

/**
 * Arbeitet die flüchtige Warteschlange ab, sobald der Tresor entsperrt ist.
 */
export async function spiegelWarteschlangeAbarbeiten(): Promise<void> {
  loescheAlteKlartextDb()
  const store = useVaultStore.getState()
  if (!store.isUnlocked || !store.userKey) return

  const konto = angemeldetesKonto()
  if (warteschlange.kontoId !== konto) {
    leereSpiegelWarteschlange()
    return
  }
  if (warteschlange.eintraege.length === 0) return

  const epoche = warteschlangenEpoche
  const zuVerarbeiten = warteschlange.eintraege.splice(0, warteschlange.eintraege.length)
  warteschlange.gesamtBytes = 0

  try {
    const ordnerId = await findeOderErstelleKiOrdner()
    for (const eintrag of zuVerarbeiten) {
      const aktuell = useVaultStore.getState()
      if (
        epoche !== warteschlangenEpoche ||
        !aktuell.isUnlocked ||
        !aktuell.userKey ||
        angemeldetesKonto() !== konto
      ) {
        eintrag.daten.fill(0)
        continue
      }
      let wiedereingereiht = false
      try {
        const file = new File([eintrag.daten as BlobPart], eintrag.name, {
          type: eintrag.type,
          lastModified: eintrag.lastModified,
        })
        await aktuell.dateiHinzufuegen(file, ordnerId)
      } catch (err) {
        still(err, 'kiAnhangSpiegelung:warteschlangeDatei')
        const nachher = useVaultStore.getState()
        if (
          epoche === warteschlangenEpoche &&
          nachher.isUnlocked &&
          nachher.userKey &&
          angemeldetesKonto() === konto &&
          eintrag.versuche < 2 &&
          warteschlange.eintraege.length < MAX_WARTENDE_DATEIEN &&
          warteschlange.gesamtBytes + eintrag.daten.byteLength <= MAX_WARTENDE_BYTES
        ) {
          if (warteschlange.kontoId === null) warteschlange.kontoId = konto
          if (warteschlange.kontoId === konto) {
            eintrag.versuche += 1
            warteschlange.eintraege.push(eintrag)
            warteschlange.gesamtBytes += eintrag.daten.byteLength
            wiedereingereiht = true
          }
        }
      } finally {
        if (!wiedereingereiht) eintrag.daten.fill(0)
      }
    }
  } catch (err) {
    for (const eintrag of zuVerarbeiten) {
      eintrag.daten.fill(0)
    }
    still(err, 'kiAnhangSpiegelung:ordnerErstellen')
  }
}

useVaultStore.subscribe((state, prevState) => {
  if (state.isUnlocked && !prevState.isUnlocked) {
    void spiegelWarteschlangeAbarbeiten().catch(() => {})
  } else if (!state.isUnlocked && prevState.isUnlocked) {
    leereSpiegelWarteschlange()
  }
})
