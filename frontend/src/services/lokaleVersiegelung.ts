/**
 * Das Siegel über den lokalen Messenger-Ablagen.
 *
 * Der Messenger ist Ende-zu-Ende verschlüsselt: der Server sieht nur Umschläge.
 * Auf dem Gerät galt das bis 09/2026 nicht. Vier IndexedDB-Ablagen lagen offen
 * da — der entschlüsselte Verlauf, der private Geräteschlüssel, die
 * Ratchet-Sitzungen und die Gruppenschlüssel. Wer an das Browser- oder
 * WebView-Profil kam, las mit und konnte sich als das Gerät ausgeben. Die
 * Verschlüsselung auf dem Weg war dicht, die Ablage am Ziel nicht.
 *
 * Diese Datei ist die eine Stelle, an der ein Datensatz zu- und wieder aufgeht.
 * Sie kennt keine der vier Ablagen; sie kennt einen Datensatz, die Felder, die
 * als Schlüssel im Klartext bleiben müssen, und den Schlüssel im Arbeitsspeicher.
 *
 * Zwei Dinge sind hier Absicht:
 *
 * **Ohne PIN bleibt der Chat unversiegelt; Gerätezeilen sind immer versiegelt.**
 * Nachrichten und Verläufe ohne Messenger-PIN bleiben unverändert.
 * Gerätezeilen (`geraeteAblage.ts`) werden dagegen auch ohne PIN automatisch
 * mit `SIEGEL_GERAET_VERSION = 2` (OS-Keystore-HKDF bzw. nicht-extrahierbarer
 * WebCrypto-Schlüssel) versiegelt.
 *
 * **Zu heißt zu.** Ist das Siegel an und kein Schlüssel im Speicher, wirft jeder
 * Schreibweg und jeder Lesweg liefert nichts. Ein Schreibweg, der in diesem
 * Zustand stillschweigend Klartext ablegt, wäre schlimmer als gar kein Siegel:
 * er sähe von außen aus wie Schutz.
 */

import { decryptString, encryptString } from '@msdis/shield/aead'
import { subtle } from '@msdis/shield/core'
import { SecureBuffer } from '@msdis/shield/secure-memory'

import { angemeldetesKonto } from '@/lib/angemeldetesKonto'
import { still } from '@/lib/still'
import { registerSessionCleanup } from '@/stores/sessionCleanupRegistry'
import { geraeteGeheimnis, schluesselfachVerfuegbar } from './geraeteSchluesselfach'

/**
 * Merker im localStorage, ob für dieses Konto auf diesem Gerät ein PIN
 * eingerichtet ist.
 *
 * Er steht bewusst nicht in der IndexedDB: die Ablagen fragen bei **jedem**
 * Zugriff danach, und zwar bevor sie eine Transaktion öffnen. Eine synchrone
 * Antwort ist hier keine Bequemlichkeit, sondern Voraussetzung — eine
 * IndexedDB-Transaktion schließt sich, sobald der Ereignisumlauf leerläuft, und
 * ein `await` mitten drin bricht sie ab.
 *
 * Die Kontokennung gehört in den Namen, nicht in den Wert. Zwei Konten auf
 * einem Rechner haben verschiedene PINs, und wer sich abmeldet und jemand
 * anderen anmeldet, darf dessen Messenger nicht für versiegelt halten.
 */
function siegelAktivKeyFuer(konto: number | null): string | null {
  return konto === null ? null : `mss:messenger_siegel_aktiv:konto:${konto}`
}

export function siegelAktivFuer(konto: number | null): boolean {
  try {
    if (typeof localStorage === 'undefined') return false
    const key = siegelAktivKeyFuer(konto)
    return key !== null && localStorage.getItem(key) === 'true'
  } catch {
    return false
  }
}

function siegelAktivKey(): string | null {
  return siegelAktivKeyFuer(angemeldetesKonto())
}

/** Kennzeichnet eine versiegelte Zeile. Unversiegelte Zeilen haben kein `v`. */
export const SIEGEL_VERSION = 1

/** Kennzeichnet eine automatisch versiegelte Gerätezeile ohne Messenger-PIN. */
export const SIEGEL_GERAET_VERSION = 2

const IDB_GERAETE_SIEGEL_DB = 'msm_e2ee_seal_keys'
const IDB_GERAETE_SIEGEL_STORE = 'device_seal_keys'

/** Die Form, in der eine versiegelte Zeile in der IndexedDB liegt. */
export interface VersiegelteZeile {
  v: typeof SIEGEL_VERSION
  blob: string
  [klarfeld: string]: unknown
}

/**
 * Der Inhaltsschlüssel, solange entsperrt ist.
 *
 * Nur hier, nur im Arbeitsspeicher, nicht extrahierbar. `messengerSperre`
 * setzt ihn beim Entsperren und nimmt ihn beim Sperren wieder weg.
 */
let inhaltsSchluessel: CryptoKey | null = null

/** Gerätesiegel-Schlüssel (`v: 2`) pro Konto im Arbeitsspeicher. */
const geraeteSiegelCache = new Map<number, { key: CryptoKey; osGebunden: boolean }>()
const geraeteSiegelLaufend = new Map<number, { promise: Promise<CryptoKey>; erzeugen: boolean }>()
let siegelEpoche = 0

/** Wird gerufen, wenn ein Lesezugriff auf eine Zeile trifft, die zu ist. */
let beiVerschlossenemZugriff: (() => void) | null = null

export function setzeInhaltsSchluessel(schluessel: CryptoKey | null): void {
  inhaltsSchluessel = schluessel
}
registerSessionCleanup(() => {
  siegelEpoche += 1
  setzeInhaltsSchluessel(null)
  geraeteSiegelCache.clear()
  geraeteSiegelLaufend.clear()
})

const OS_GERAETE_SIEGEL_PRAEFIX = 'mss:geraet_siegel_os_gebunden:konto:'

function geraetMigriertKey(kontoId: number): string {
  return `mss:geraet_migriert_v2:konto:${kontoId}`
}

function hatOsGeraeteSiegel(kontoId: number): boolean {
  try {
    if (typeof localStorage === 'undefined') return false
    return localStorage.getItem(`${OS_GERAETE_SIEGEL_PRAEFIX}${kontoId}`) === 'true'
  } catch {
    return false
  }
}

function setzeOsGeraeteSiegel(kontoId: number, aktiv: boolean): void {
  try {
    if (typeof localStorage === 'undefined') return
    const key = `${OS_GERAETE_SIEGEL_PRAEFIX}${kontoId}`
    if (aktiv) localStorage.setItem(key, 'true')
    else localStorage.removeItem(key)
  } catch (err) {
    still(err, 'lokaleVersiegelung:setzeOsGeraeteSiegel')
  }
}

/**
 * Entfernt den Gerätesiegel-Status und den RAM-Schlüsselcache für ein Konto,
 * sodass nach einem Geräte-Reset ein neues Gerätesiegel angelegt werden kann.
 */
export function entferneGeraeteSiegelStatus(kontoId: number): void {
  geraeteSiegelCache.delete(kontoId)
  geraeteSiegelLaufend.delete(kontoId)
  setzeOsGeraeteSiegel(kontoId, false)
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.removeItem(geraetMigriertKey(kontoId))
    }
  } catch (err) {
    still(err, 'lokaleVersiegelung:entferneGeraeteSiegelStatus')
  }
}

/**
 * Prüft, ob mindestens ein Konto auf diesem Gerät ein v2-Gerätesiegel besitzt,
 * das aus dem OS-Schlüsselfach (`FACH_MESSENGER_GERAET`) abgeleitet wird.
 *
 * Im Zweifel `true` (fail-safe): ein liegen gebliebenes Gerätegeheimnis schadet
 * nicht, ein vorzeitig gelöschtes zerstört alle v2-Gerätezeilen auf dem Gerät.
 */
export function irgendeinKontoNutztOsGeraeteSiegel(): boolean {
  try {
    if (typeof localStorage === 'undefined') return false
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)
      if (k && k.startsWith(OS_GERAETE_SIEGEL_PRAEFIX) && localStorage.getItem(k) === 'true') {
        return true
      }
    }
    return false
  } catch {
    return true
  }
}

export function istGeraetMigriert(kontoId: number): boolean {
  try {
    if (typeof localStorage === 'undefined') return false
    return localStorage.getItem(geraetMigriertKey(kontoId)) === 'true'
  } catch {
    return false
  }
}

export function markiereGeraetMigriert(kontoId: number): void {
  try {
    if (typeof localStorage === 'undefined') return
    localStorage.setItem(geraetMigriertKey(kontoId), 'true')
  } catch (err) {
    still(err, 'lokaleVersiegelung:markiereGeraetMigriert')
  }
}

function oeffneSiegelDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      return reject(new Error('IndexedDB für Gerätesiegel nicht verfügbar.'))
    }
    const req = indexedDB.open(IDB_GERAETE_SIEGEL_DB, 1)
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains(IDB_GERAETE_SIEGEL_STORE)) {
        db.createObjectStore(IDB_GERAETE_SIEGEL_STORE, { keyPath: 'id' })
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

async function leseWebSiegelEintrag(db: IDBDatabase, eintragId: string): Promise<CryptoKey | null> {
  const vorhanden = await new Promise<{ id: string; key: CryptoKey } | null>((resolve, reject) => {
    const tx = db.transaction(IDB_GERAETE_SIEGEL_STORE, 'readonly')
    const req = tx.objectStore(IDB_GERAETE_SIEGEL_STORE).get(eintragId)
    req.onsuccess = () => resolve((req.result as { id: string; key: CryptoKey } | undefined) ?? null)
    req.onerror = () => reject(req.error)
  })
  return vorhanden?.key ?? null
}

async function ladeOderErzeugeWebSiegelSchluessel(kontoId: number, erzeugen: boolean): Promise<CryptoKey> {
  const db = await oeffneSiegelDb()
  try {
    const eintragId = `konto:${kontoId}`
    const vorhanden = await leseWebSiegelEintrag(db, eintragId)
    if (vorhanden) return vorhanden
    if (!erzeugen) {
      throw new Error('Web-Gerätesiegel-Schlüssel nicht vorhanden.')
    }

    const key = await subtle().generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'])
    const kollision = await new Promise<boolean>((resolve, reject) => {
      const tx = db.transaction(IDB_GERAETE_SIEGEL_STORE, 'readwrite')
      let warKollision = false
      const req = tx.objectStore(IDB_GERAETE_SIEGEL_STORE).add({ id: eintragId, key })
      req.onerror = (event: { preventDefault?: () => void; stopPropagation?: () => void }) => {
        if (req.error?.name === 'ConstraintError') {
          event?.preventDefault?.()
          event?.stopPropagation?.()
          warKollision = true
        }
      }
      tx.oncomplete = () => resolve(warKollision)
      tx.onabort = () => reject(tx.error ?? req.error ?? new Error('Web-Gerätesiegel-Transaktion abgebrochen.'))
      tx.onerror = () => {
        if (warKollision) return
        reject(tx.error ?? req.error ?? new Error('Web-Gerätesiegel-Transaktion fehlgeschlagen.'))
      }
    })
    if (kollision) {
      const parallel = await leseWebSiegelEintrag(db, eintragId)
      if (parallel) return parallel
    }
    return key
  } finally {
    db.close?.()
  }
}

/**
 * Liefert den nicht-extrahierbaren Gerätesiegel-Schlüssel (`v: 2`) für dieses Konto:
 * - Tauri/Native: HKDF-SHA256 aus dem OS-Keystore-Gerätegeheimnis (fail-closed bei Keystore-Fehler).
 * - Web/Fallback: nicht-extrahierbarer WebCrypto-CryptoKey aus eigener IndexedDB.
 */
export async function geraeteSiegelSchluessel(kontoId: number, erzeugen = true): Promise<CryptoKey> {
  const gecached = geraeteSiegelCache.get(kontoId)
  if (gecached) {
    if (gecached.osGebunden) setzeOsGeraeteSiegel(kontoId, true)
    return gecached.key
  }
  const aktiv = geraeteSiegelLaufend.get(kontoId)
  if (aktiv && (aktiv.erzeugen || !erzeugen)) return aktiv.promise

  const epoche = siegelEpoche
  const lauf = (async (): Promise<CryptoKey> => {
    const osGebunden = hatOsGeraeteSiegel(kontoId)
    const osFachDa = osGebunden || (await schluesselfachVerfuegbar().catch(() => false))
    if (osFachDa) {
      const rohesGeheimnis = await geraeteGeheimnis(erzeugen && !osGebunden)
      if (!rohesGeheimnis) {
        throw new Error('Geräte-Schlüsselspeicher für Gerätesiegel nicht erreichbar.')
      }
      const safe = SecureBuffer.fromBytes(rohesGeheimnis)
      rohesGeheimnis.fill(0)
      try {
        const key = await safe.useAsync(async (bytes) => {
          const basis = await subtle().importKey('raw', bytes as unknown as BufferSource, 'HKDF', false, ['deriveKey'])
          const enc = new TextEncoder()
          return await subtle().deriveKey(
            {
              name: 'HKDF',
              hash: 'SHA-256',
              salt: enc.encode(`msm:e2ee-geraete-siegel-v2:konto:${kontoId}`),
              info: enc.encode('aes-256-gcm'),
            },
            basis,
            { name: 'AES-GCM', length: 256 },
            false,
            ['encrypt', 'decrypt'],
          )
        })
        if (epoche !== siegelEpoche) {
          throw new Error('Gerätesiegel-Ableitung abgebrochen.')
        }
        setzeOsGeraeteSiegel(kontoId, true)
        geraeteSiegelCache.set(kontoId, { key, osGebunden: true })
        return key
      } finally {
        safe.destroy()
      }
    }

    const webKey = await ladeOderErzeugeWebSiegelSchluessel(kontoId, erzeugen)
    if (epoche !== siegelEpoche) {
      throw new Error('Gerätesiegel-Ableitung abgebrochen.')
    }
    geraeteSiegelCache.set(kontoId, { key: webKey, osGebunden: false })
    return webKey
  })().finally(() => {
    if (geraeteSiegelLaufend.get(kontoId)?.promise === lauf) {
      geraeteSiegelLaufend.delete(kontoId)
    }
  })

  geraeteSiegelLaufend.set(kontoId, { promise: lauf, erzeugen })
  return lauf
}

function teileKlarUndGeheim<T extends Record<string, any>>(
  datensatz: T,
  klarFelder: readonly string[],
): { klar: Record<string, unknown>; geheim: Record<string, unknown> } {
  const klar: Record<string, unknown> = {}
  const geheim: Record<string, unknown> = {}
  for (const [feld, wert] of Object.entries(datensatz)) {
    if (klarFelder.includes(feld)) klar[feld] = wert
    else geheim[feld] = wert
  }
  return { klar, geheim }
}

/**
 * Meldet der Sperre, dass jemand an eine verschlossene Zeile geraten ist.
 *
 * Die Ablagen liefern in dem Fall nichts zurück, und das sieht für den
 * Aufrufer aus wie „nichts da". Ohne diesen Rückkanal bliebe ein falsch
 * gesetzter Sperrzustand unsichtbar, bis jemandem ein leerer Verlauf auffällt.
 */
export function setzeVerschlussMelder(melder: (() => void) | null): void {
  beiVerschlossenemZugriff = melder
}

/** Ist für das angemeldete Konto auf diesem Gerät ein PIN eingerichtet? */
export function siegelAktiv(): boolean {
  return siegelAktivFuer(angemeldetesKonto())
}

export function setzeSiegelAktiv(aktiv: boolean): void {
  try {
    if (typeof localStorage === 'undefined') return
    const key = siegelAktivKey()
    if (key === null) return
    if (aktiv) localStorage.setItem(key, 'true')
    else localStorage.removeItem(key)
  } catch {
    /* Ein privates Fenster ohne Ablage darf den Messenger nicht lahmlegen. */
  }
}

/**
 * Darf gerade gelesen und geschrieben werden?
 *
 * Kein Siegel: immer. Siegel an: nur mit Schlüssel im Speicher.
 */
export function istOffen(): boolean {
  return !siegelAktiv() || inhaltsSchluessel !== null
}

/** Der Fehler, den ein Schreibversuch im verschlossenen Zustand auslöst. */
export class MessengerVerschlossenError extends Error {
  constructor() {
    super('Der Messenger ist gesperrt. Ohne PIN wird nichts geschrieben.')
    this.name = 'MessengerVerschlossenError'
  }
}

/**
 * Versiegelt eine Zeile für die Ablage.
 *
 * `klarFelder` sind die Felder, die IndexedDB als Schlüssel oder Index braucht
 * und die deshalb lesbar bleiben müssen. Alles andere wandert in `blob`.
 *
 * `aad` bindet den Geheimtext an seinen Platz. Zwei Zeilen zu tauschen ergibt
 * damit keine gültige Zeile mehr, sondern einen Entschlüsselungsfehler.
 */
export async function versiegleZeile<T extends Record<string, any>>(
  datensatz: T,
  klarFelder: readonly string[],
  aad: string,
): Promise<Record<string, unknown>> {
  if (!siegelAktiv()) return { ...datensatz }
  if (!inhaltsSchluessel) throw new MessengerVerschlossenError()

  const { klar, geheim } = teileKlarUndGeheim(datensatz, klarFelder)
  const blob = await encryptString(JSON.stringify(geheim), inhaltsSchluessel, aad)
  return { ...klar, v: SIEGEL_VERSION, blob }
}

/**
 * Versiegelt eine Gerätezeile auch ohne aktiven Messenger-PIN (`v: 2`).
 * Ist ein PIN eingerichtet, gilt weiterhin das strengere PIN-Siegel (`v: 1`).
 */
export async function versiegleGeraeteZeile<T extends Record<string, any>>(
  kontoId: number,
  datensatz: T,
  klarFelder: readonly string[],
  aad: string,
): Promise<Record<string, unknown>> {
  if (angemeldetesKonto() !== kontoId) throw new MessengerVerschlossenError()
  if (siegelAktivFuer(kontoId)) {
    return await versiegleZeile(datensatz, klarFelder, aad)
  }
  const key = await geraeteSiegelSchluessel(kontoId, true)
  const { klar, geheim } = teileKlarUndGeheim(datensatz, klarFelder)
  const blob = await encryptString(JSON.stringify(geheim), key, aad)
  return { ...klar, v: SIEGEL_GERAET_VERSION, blob }
}

/**
 * Setzt den Migrationsmarker und bereinigt Cache/OS-Marker erst, nachdem die
 * versiegelte Zeile tatsächlich in IndexedDB persistiert wurde.
 */
export function bestaetigeGeraeteZeileGespeichert(kontoId: number, version: unknown): void {
  if (version === SIEGEL_VERSION || version === SIEGEL_GERAET_VERSION) {
    markiereGeraetMigriert(kontoId)
  }
  if (version === SIEGEL_VERSION) {
    geraeteSiegelCache.delete(kontoId)
    setzeOsGeraeteSiegel(kontoId, false)
  }
}

/**
 * Öffnet eine Zeile aus der Ablage.
 *
 * Versteht beide Formen: die versiegelte und die alte im Klartext. Genau das
 * macht die Umstellung wiederanlauffähig — bricht sie in der Mitte ab, liegen
 * beide Formen nebeneinander und beide sind lesbar.
 *
 * Gibt `null` zurück, wenn die Zeile nicht zu öffnen ist. Das ist kein
 * verschluckter Fehler, sondern die einzige ehrliche Antwort: ein falscher
 * Schlüssel, eine manipulierte Zeile und eine fehlende Zeile sind von hier aus
 * nicht zu unterscheiden, und ein Aufrufer, der das Gegenteil glaubt, baut auf
 * Sand.
 */
export async function entsiegleZeile<T extends Record<string, any>>(
  zeile: Record<string, any> | null | undefined,
  aad: string,
): Promise<T | null> {
  if (!zeile) return null

  // Alte Form: liegt im Klartext da, wie vor der Umstellung.
  if (zeile.v !== SIEGEL_VERSION || typeof zeile.blob !== 'string') {
    return zeile as T
  }

  if (!inhaltsSchluessel) {
    beiVerschlossenemZugriff?.()
    return null
  }

  try {
    const { v: _v, blob, ...klar } = zeile
    const geheim = JSON.parse(await decryptString(blob, inhaltsSchluessel, aad))
    return { ...klar, ...geheim } as T
  } catch {
    return null
  }
}

/**
 * Öffnet eine Gerätezeile (`v: 1` mit PIN, `v: 2` mit Gerätesiegel oder
 * einmalig unversiegelter Altbestand bis zum Setzen des Migrationsmarkers).
 */
export async function entsiegleGeraeteZeile<T extends Record<string, any>>(
  kontoId: number,
  zeile: Record<string, any> | null | undefined,
  aad: string,
): Promise<{ daten: T; mussMigrieren: boolean } | null> {
  if (!zeile) return null

  const pinAktiv = siegelAktivFuer(kontoId)
  const pinOffen = angemeldetesKonto() === kontoId && inhaltsSchluessel !== null

  if (zeile.v === SIEGEL_VERSION && typeof zeile.blob === 'string') {
    if (angemeldetesKonto() !== kontoId) {
      if (pinAktiv) beiVerschlossenemZugriff?.()
      return null
    }
    const daten = await entsiegleZeile<T>(zeile, aad)
    if (!daten) return null
    return { daten, mussMigrieren: !pinAktiv }
  }

  if (zeile.v === SIEGEL_GERAET_VERSION && typeof zeile.blob === 'string') {
    if (pinAktiv && !pinOffen) {
      beiVerschlossenemZugriff?.()
      return null
    }
    try {
      const key = await geraeteSiegelSchluessel(kontoId, false)
      const { v: _v, blob, ...klar } = zeile
      const geheim = JSON.parse(await decryptString(blob, key, aad))
      markiereGeraetMigriert(kontoId)
      return { daten: { ...klar, ...geheim } as T, mussMigrieren: pinAktiv }
    } catch {
      return null
    }
  }

  if (pinAktiv && !pinOffen) {
    beiVerschlossenemZugriff?.()
    return null
  }
  // Unversiegelte Altzeile: nach erfolgter Migration niemals mehr akzeptieren.
  if (istGeraetMigriert(kontoId)) {
    return null
  }
  return { daten: zeile as T, mussMigrieren: true }
}

/** Öffnet mehrere Zeilen und lässt die aus, die nicht aufgehen. */
export async function entsiegleZeilen<T extends Record<string, any>>(
  zeilen: readonly Record<string, any>[],
  aad: (zeile: Record<string, any>) => string,
): Promise<T[]> {
  const offen = await Promise.all(zeilen.map((z) => entsiegleZeile(z, aad(z))))
  return offen.filter((z): z is Record<string, any> => z !== null) as T[]
}

/**
 * Wirft, wenn gerade nicht geschrieben werden darf.
 *
 * Für Schreibwege, die ihre Zeilen selbst zusammenbauen und deshalb nicht über
 * `versiegleZeile` laufen.
 */
export function fordereOffen(): void {
  if (!istOffen()) throw new MessengerVerschlossenError()
}
