/**
 * @vitest-environment node
 *
 * Das Siegel über den lokalen Ablagen. Was hier schiefgeht, merkt niemand: ein
 * Datensatz, der versehentlich im Klartext landet, sieht von außen genauso aus
 * wie einer, der zu ist. Deshalb prüfen diese Tests nicht nur, dass Lesen und
 * Schreiben zusammenpassen, sondern auch, dass im Geheimtext wirklich nichts
 * mehr steht.
 */

import { generateAesGcmKey } from '@msdis/shield/aead'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { setzeAngemeldetesKonto } from '@/lib/angemeldetesKonto'

const fachMock = vi.hoisted(() => ({
  schluesselfachVerfuegbar: vi.fn(async () => false),
  geraeteGeheimnis: vi.fn(async (_erzeugen?: boolean) => null as Uint8Array | null),
}))
vi.mock('./geraeteSchluesselfach', () => fachMock)

import {
  MessengerVerschlossenError,
  SIEGEL_GERAET_VERSION,
  SIEGEL_VERSION,
  bestaetigeGeraeteZeileGespeichert,
  entferneGeraeteSiegelStatus,
  entsiegleGeraeteZeile,
  entsiegleZeile,
  entsiegleZeilen,
  geraeteSiegelSchluessel,
  irgendeinKontoNutztOsGeraeteSiegel,
  istGeraetMigriert,
  istOffen,
  markiereGeraetMigriert,
  setzeInhaltsSchluessel,
  setzeSiegelAktiv,
  setzeVerschlussMelder,
  siegelAktiv,
  versiegleGeraeteZeile,
  versiegleZeile,
} from './lokaleVersiegelung'
import { runSessionCleanups } from '@/stores/sessionCleanupRegistry'

const KLARFELDER = ['blindMailboxId', 'id'] as const
const AAD = 'msm-nachricht:mailbox-a:7'

function nachricht() {
  return {
    blindMailboxId: 'mailbox-a',
    id: 7,
    text: 'Treffen wir uns um acht?',
    senderName: 'Jules',
    isSelf: false,
  }
}

/** Ein localStorage, das nur im Arbeitsspeicher lebt. */
function installiereAblage() {
  const daten = new Map<string, string>()
  ;(globalThis as any).localStorage = {
    getItem: (k: string) => daten.get(k) ?? null,
    setItem: (k: string, v: string) => daten.set(k, v),
    removeItem: (k: string) => daten.delete(k),
    clear: () => daten.clear(),
  }
}

describe('lokaleVersiegelung', () => {
  beforeEach(() => {
    installiereAblage()
    setzeAngemeldetesKonto(1)
    setzeSiegelAktiv(false)
    setzeInhaltsSchluessel(null)
  })

  describe('ohne PIN', () => {
    it('lässt den Datensatz unverändert durch', async () => {
      const zeile = await versiegleZeile(nachricht(), KLARFELDER, AAD)
      expect(zeile).toEqual(nachricht())
      expect(zeile.blob).toBeUndefined()
      expect(await entsiegleZeile(zeile, AAD)).toEqual(nachricht())
    })

    it('meldet sich als offen', () => {
      expect(siegelAktiv()).toBe(false)
      expect(istOffen()).toBe(true)
    })
  })

  describe('mit PIN', () => {
    beforeEach(async () => {
      setzeSiegelAktiv(true)
      setzeInhaltsSchluessel(await generateAesGcmKey())
    })

    it('lässt nur die Schlüsselfelder stehen und verpackt den Rest', async () => {
      const zeile = await versiegleZeile(nachricht(), KLARFELDER, AAD)

      expect(zeile.blindMailboxId).toBe('mailbox-a')
      expect(zeile.id).toBe(7)
      expect(zeile.v).toBe(1)
      expect(typeof zeile.blob).toBe('string')

      // Weder Text noch Absender dürfen die Zeile verlassen haben.
      expect(zeile.text).toBeUndefined()
      expect(zeile.senderName).toBeUndefined()
      const alsText = JSON.stringify(zeile)
      expect(alsText).not.toContain('Treffen wir uns')
      expect(alsText).not.toContain('Jules')
    })

    it('gibt beim Öffnen genau das zurück, was hineinging', async () => {
      const zeile = await versiegleZeile(nachricht(), KLARFELDER, AAD)
      expect(await entsiegleZeile(zeile, AAD)).toEqual(nachricht())
    })

    it('öffnet eine Zeile nicht an einem fremden Platz', async () => {
      // Zwei Zeilen zu vertauschen, ergibt keine gültige Zeile mehr, sondern
      // gar keine. Das ist der Zweck der Bindung.
      const zeile = await versiegleZeile(nachricht(), KLARFELDER, AAD)
      expect(await entsiegleZeile(zeile, 'msm-nachricht:mailbox-b:7')).toBeNull()
    })

    it('öffnet eine Zeile nicht mit einem fremden Schlüssel', async () => {
      const zeile = await versiegleZeile(nachricht(), KLARFELDER, AAD)
      setzeInhaltsSchluessel(await generateAesGcmKey())
      expect(await entsiegleZeile(zeile, AAD)).toBeNull()
    })

    it('liest alte Zeilen im Klartext weiter', async () => {
      // Der Zustand mitten in der Umstellung: halb versiegelt, halb nicht.
      // Beides muss lesbar bleiben, sonst wäre ein Abbruch ein Datenverlust.
      expect(await entsiegleZeile(nachricht(), AAD)).toEqual(nachricht())
    })

    it('lässt beim Öffnen mehrerer Zeilen die unlesbaren aus', async () => {
      const gut = await versiegleZeile(nachricht(), KLARFELDER, AAD)
      const kaputt = { blindMailboxId: 'mailbox-a', id: 8, v: 1, blob: 'kein gueltiger Geheimtext' }
      const offen = await entsiegleZeilen([gut, kaputt], (z) =>
        z.id === 7 ? AAD : 'msm-nachricht:mailbox-a:8',
      )
      expect(offen).toHaveLength(1)
      expect(offen[0]).toEqual(nachricht())
    })
  })

  describe('gesperrt', () => {
    beforeEach(() => {
      setzeSiegelAktiv(true)
      setzeInhaltsSchluessel(null)
    })

    it('meldet sich als zu', () => {
      expect(istOffen()).toBe(false)
    })

    it('schreibt nichts, sondern wirft', async () => {
      // Der wichtigste Test der Datei. Ein Schreibweg, der hier still
      // Klartext ablegte, sähe von außen aus wie Schutz und wäre keiner.
      await expect(versiegleZeile(nachricht(), KLARFELDER, AAD)).rejects.toBeInstanceOf(
        MessengerVerschlossenError,
      )
    })

    it('gibt versiegelte Zeilen nicht heraus', async () => {
      setzeInhaltsSchluessel(await generateAesGcmKey())
      const zeile = await versiegleZeile(nachricht(), KLARFELDER, AAD)
      setzeInhaltsSchluessel(null)

      expect(await entsiegleZeile(zeile, AAD)).toBeNull()
    })
  })

  describe('Kontotrennung', () => {
    it('hält den Schalter je Konto getrennt', () => {
      setzeAngemeldetesKonto(1)
      setzeSiegelAktiv(true)
      expect(siegelAktiv()).toBe(true)

      // Zweites Konto im selben Browser: dessen Messenger ist nicht versiegelt,
      // nur weil das erste einen PIN hat.
      setzeAngemeldetesKonto(2)
      expect(siegelAktiv()).toBe(false)

      setzeAngemeldetesKonto(1)
      expect(siegelAktiv()).toBe(true)
    })

    it('behauptet ohne angemeldetes Konto nichts', () => {
      setzeAngemeldetesKonto(null)
      expect(siegelAktiv()).toBe(false)
    })
  })

  describe('Gerätesiegel (v2 ohne PIN)', () => {
    function installiereNodeUmgebung() {
      const speicher = new Map<string, string>()
      ;(globalThis as any).localStorage = {
        getItem: (k: string) => speicher.get(k) ?? null,
        setItem: (k: string, v: string) => speicher.set(k, v),
        removeItem: (k: string) => speicher.delete(k),
        clear: () => speicher.clear(),
        get length() {
          return speicher.size
        },
        key: (i: number) => [...speicher.keys()][i] ?? null,
      }
      const platte = new Map<string, any>()
      const store = (name: string, tx: any) => ({
        get: (schluessel: string) => {
          const req: any = { onsuccess: null, onerror: null, result: platte.get(`${name}:${schluessel}`) }
          queueMicrotask(() => req.onsuccess?.())
          return req
        },
        put: (wert: any) => {
          platte.set(`${name}:${wert.id}`, wert)
          const req: any = { onsuccess: null, onerror: null }
          queueMicrotask(() => {
            req.onsuccess?.()
            tx.oncomplete?.()
          })
          return req
        },
        add: (wert: any) => {
          const schluessel = `${name}:${wert.id}`
          const req: any = { onsuccess: null, onerror: null, error: null }
          queueMicrotask(() => {
            if (platte.has(schluessel)) {
              req.error = Object.assign(new Error('ConstraintError'), { name: 'ConstraintError' })
              let prevented = false
              let stopped = false
              req.onerror?.({
                preventDefault: () => { prevented = true },
                stopPropagation: () => { stopped = true },
              })
              if (!stopped) {
                tx.onerror?.()
              }
              if (prevented) tx.oncomplete?.()
              else tx.onabort?.()
            } else {
              platte.set(schluessel, wert)
              req.onsuccess?.()
              tx.oncomplete?.()
            }
          })
          return req
        },
      })
      const closeSpy = vi.fn()
      ;(globalThis as any).indexedDB = {
        open: () => {
          const db = {
            objectStoreNames: { contains: () => false },
            createObjectStore: () => {},
            close: closeSpy,
            transaction: (name: string) => {
              const tx: any = {
                oncomplete: null,
                onerror: null,
                onabort: null,
                error: null,
              }
              tx.objectStore = () => store(name, tx)
              return tx
            },
          }
          const req: any = { onsuccess: null, onerror: null, onupgradeneeded: null, result: db }
          queueMicrotask(() => {
            req.onupgradeneeded?.()
            req.onsuccess?.()
          })
          return req
        },
      }
      return { speicher, platte, closeSpy }
    }

    it('versiegelt Gerätezeilen automatisch mit v2 ohne PIN und lehnt Klartext nach Migration ab', async () => {
      const { platte, closeSpy } = installiereNodeUmgebung()
      runSessionCleanups()
      setzeAngemeldetesKonto(77)
      setzeSiegelAktiv(false)
      expect(istGeraetMigriert(77)).toBe(false)

      const altZeile = { id: 'konto:77', kennung: 'k1', privateKeyJwk: '{"kty":"RSA","d":"secret"}' }
      const vorMigration = await entsiegleGeraeteZeile(77, altZeile, 'msm-geraet:konto:77')
      expect(vorMigration).toEqual({ daten: altZeile, mussMigrieren: true })

      const versiegelt = await versiegleGeraeteZeile(77, altZeile, ['id'], 'msm-geraet:konto:77')
      expect(versiegelt.v).toBe(SIEGEL_GERAET_VERSION)
      expect(versiegelt.id).toBe('konto:77')
      expect(versiegelt.privateKeyJwk).toBeUndefined()
      expect(versiegelt.kennung).toBeUndefined()
      expect(JSON.stringify(versiegelt)).not.toContain('secret')
      // Vor erfolgreicher IDB-Persistenz bleibt der Altbestand noch lesbar,
      // damit ein fehlgeschlagener Schreibvorgang das Gerät nicht aussperrt.
      expect(istGeraetMigriert(77)).toBe(false)
      expect(await entsiegleGeraeteZeile(77, altZeile, 'msm-geraet:konto:77')).toEqual({
        daten: altZeile,
        mussMigrieren: true,
      })
      bestaetigeGeraeteZeileGespeichert(77, versiegelt.v)
      expect(istGeraetMigriert(77)).toBe(true)
      expect(platte.has('device_seal_keys:konto:77')).toBe(true)
      expect(closeSpy).toHaveBeenCalledTimes(1)

      const geoeffnet = await entsiegleGeraeteZeile(77, versiegelt, 'msm-geraet:konto:77')
      expect(geoeffnet).toEqual({ daten: altZeile, mussMigrieren: false })

      // Fremde AAD schlägt fehl.
      expect(await entsiegleGeraeteZeile(77, versiegelt, 'msm-geraet:konto:78')).toBeNull()

      // Injizierter Klartext wird nach abgeschlossener Migration abgewiesen.
      expect(await entsiegleGeraeteZeile(77, altZeile, 'msm-geraet:konto:77')).toBeNull()
    })

    it('verwendet v1 mit Inhalts-Schlüssel sobald ein Messenger-PIN aktiv ist', async () => {
      installiereNodeUmgebung()
      runSessionCleanups()
      fachMock.schluesselfachVerfuegbar.mockResolvedValue(false)
      fachMock.geraeteGeheimnis.mockResolvedValue(null)
      setzeAngemeldetesKonto(78)
      setzeInhaltsSchluessel(await generateAesGcmKey())
      setzeSiegelAktiv(true)
      markiereGeraetMigriert(78)

      const daten = { id: 'konto:78', privateKeyJwk: '{"d":"pin-geheim"}' }
      const zeile = await versiegleGeraeteZeile(78, daten, ['id'], 'msm-geraet:konto:78')
      expect(zeile.v).toBe(SIEGEL_VERSION)
      expect(await entsiegleGeraeteZeile(78, zeile, 'msm-geraet:konto:78')).toEqual({
        daten,
        mussMigrieren: false,
      })
    })

    it('schützt OS-Keystore-Gerätesiegel fail-closed und markiert aktives OS-Siegel', async () => {
      const { platte } = installiereNodeUmgebung()
      runSessionCleanups()
      let osSecret: Uint8Array | null = null
      fachMock.schluesselfachVerfuegbar.mockResolvedValue(true)
      fachMock.geraeteGeheimnis.mockImplementation(async (erzeugen?: boolean) => {
        if (!osSecret && erzeugen) osSecret = new Uint8Array(32).fill(0x42)
        return osSecret ? osSecret.slice() : null
      })

      setzeAngemeldetesKonto(79)
      setzeSiegelAktiv(false)
      const daten = { id: 'konto:79', privateKeyJwk: '{"d":"os-geheim"}' }
      const zeile = await versiegleGeraeteZeile(79, daten, ['id'], 'msm-geraet:konto:79')
      expect(zeile.v).toBe(SIEGEL_GERAET_VERSION)
      expect(irgendeinKontoNutztOsGeraeteSiegel()).toBe(true)
      expect(platte.has('device_seal_keys:konto:79')).toBe(false)

      // Nach Session-Cleanup wird bei nicht erreichbarem OS-Keystore fail-closed abgelehnt
      // (kein stiller Rückfall auf WebCrypto-IDB!).
      runSessionCleanups()
      osSecret = null
      expect(await entsiegleGeraeteZeile(79, zeile, 'msm-geraet:konto:79')).toBeNull()
      expect(platte.has('device_seal_keys:konto:79')).toBe(false)

      // Wird auf PIN (v1) umgestellt, bleibt der OS-Marker bis zur bestätigten Ablage erhalten
      // und erlischt erst nach bestaetigeGeraeteZeileGespeichert(..., SIEGEL_VERSION).
      setzeInhaltsSchluessel(await generateAesGcmKey())
      setzeSiegelAktiv(true)
      const zeileV1 = await versiegleGeraeteZeile(79, daten, ['id'], 'msm-geraet:konto:79')
      expect(irgendeinKontoNutztOsGeraeteSiegel()).toBe(true)
      bestaetigeGeraeteZeileGespeichert(79, zeileV1.v)
      expect(irgendeinKontoNutztOsGeraeteSiegel()).toBe(false)
    })

    it('blockiert v2-Gerätezeilen wenn Messenger-PIN aktiv und gesperrt ist', async () => {
      installiereNodeUmgebung()
      runSessionCleanups()
      fachMock.schluesselfachVerfuegbar.mockResolvedValue(false)
      fachMock.geraeteGeheimnis.mockResolvedValue(null)
      setzeAngemeldetesKonto(80)
      setzeSiegelAktiv(false)

      const daten = { id: 'konto:80', privateKeyJwk: '{"d":"geheim"}' }
      const zeileV2 = await versiegleGeraeteZeile(80, daten, ['id'], 'msm-geraet:konto:80')
      expect(zeileV2.v).toBe(SIEGEL_GERAET_VERSION)

      const gemeldet = vi.fn()
      setzeVerschlussMelder(gemeldet)
      setzeSiegelAktiv(true)
      setzeInhaltsSchluessel(null)

      expect(await entsiegleGeraeteZeile(80, zeileV2, 'msm-geraet:konto:80')).toBeNull()
      expect(gemeldet).toHaveBeenCalledTimes(1)

      setzeInhaltsSchluessel(await generateAesGcmKey())
      expect(await entsiegleGeraeteZeile(80, zeileV2, 'msm-geraet:konto:80')).toEqual({
        daten,
        mussMigrieren: true,
      })
      setzeVerschlussMelder(null)
    })

    it('setzt den OS-Gerätesiegel-Marker bei v2 -> PIN -> v2 in derselben Sitzung wieder und respektiert Session-Cleanup', async () => {
      installiereNodeUmgebung()
      runSessionCleanups()
      const osSecret = new Uint8Array(32).fill(0x5a)
      fachMock.schluesselfachVerfuegbar.mockResolvedValue(true)
      fachMock.geraeteGeheimnis.mockImplementation(async () => osSecret.slice())

      setzeAngemeldetesKonto(81)
      setzeSiegelAktiv(false)
      const daten = { id: 'konto:81', privateKeyJwk: '{"d":"os-sitzung"}' }

      // 1. Erstes v2-Versiegeln: OS-Marker gesetzt
      await versiegleGeraeteZeile(81, daten, ['id'], 'msm-geraet:konto:81')
      expect(irgendeinKontoNutztOsGeraeteSiegel()).toBe(true)

      // 2. Wechsel auf PIN (v1) in derselben Sitzung: OS-Marker erst nach Bestätigung gelöscht
      setzeInhaltsSchluessel(await generateAesGcmKey())
      setzeSiegelAktiv(true)
      const zeileV1 = await versiegleGeraeteZeile(81, daten, ['id'], 'msm-geraet:konto:81')
      expect(irgendeinKontoNutztOsGeraeteSiegel()).toBe(true)
      bestaetigeGeraeteZeileGespeichert(81, zeileV1.v)
      expect(irgendeinKontoNutztOsGeraeteSiegel()).toBe(false)

      // 3. Rückwechsel auf v2 in derselben Sitzung (ohne Session-Cleanup): Marker muss wieder true sein
      setzeSiegelAktiv(false)
      setzeInhaltsSchluessel(null)
      const wiederV2 = await versiegleGeraeteZeile(81, daten, ['id'], 'msm-geraet:konto:81')
      expect(wiederV2.v).toBe(SIEGEL_GERAET_VERSION)
      expect(irgendeinKontoNutztOsGeraeteSiegel()).toBe(true)

      // 4. Session-Cleanup während laufender OS-Ableitung bricht fail-closed ab und befüllt Cache/Marker nicht
      runSessionCleanups()
      setzeAngemeldetesKonto(82)
      let loeseGeheimnis!: (v: Uint8Array | null) => void
      fachMock.geraeteGeheimnis.mockImplementationOnce(
        () => new Promise<Uint8Array | null>((r) => { loeseGeheimnis = r }),
      )
      const lauf = versiegleGeraeteZeile(82, { id: 'konto:82', privateKeyJwk: '{"d":"race"}' }, ['id'], 'msm-geraet:konto:82')
      await vi.waitFor(() => expect(loeseGeheimnis).toBeTypeOf('function'))
      runSessionCleanups()
      loeseGeheimnis(osSecret.slice())
      await expect(lauf).rejects.toThrow(/abgebrochen/)
      expect(irgendeinKontoNutztOsGeraeteSiegel()).toBe(true) // nur Konto 81
      expect(localStorage.getItem('mss:geraet_siegel_os_gebunden:konto:82')).toBeNull()
      expect(istGeraetMigriert(82)).toBe(false)
    })

    it('erzeugt bei geraeteSiegelSchluessel(..., false) keinen neuen Web-Key und übernimmt bei ConstraintError den vorhandenen Eintrag', async () => {
      const { platte } = installiereNodeUmgebung()
      runSessionCleanups()
      fachMock.schluesselfachVerfuegbar.mockResolvedValue(false)
      fachMock.geraeteGeheimnis.mockResolvedValue(null)
      setzeAngemeldetesKonto(84)
      setzeSiegelAktiv(false)

      await expect(geraeteSiegelSchluessel(84, false)).rejects.toThrow(/nicht vorhanden/)
      expect(platte.has('device_seal_keys:konto:84')).toBe(false)

      // Simuliert paralleles Tab-add(): ein fremder Key wird genau vor dem add() eingetragen.
      const siegerKey = await generateAesGcmKey()
      const origOpen = (globalThis as any).indexedDB.open
      ;(globalThis as any).indexedDB.open = () => {
        const req = origOpen()
        const origSuccess = () => {
          const db = req.result
          const origTx = db.transaction.bind(db)
          db.transaction = (name: string) => {
            const tx = origTx(name)
            const origObj = tx.objectStore.bind(tx)
            tx.objectStore = () => {
              const s = origObj()
              const origAdd = s.add.bind(s)
              s.add = (wert: any) => {
                platte.set(`${name}:${wert.id}`, { id: wert.id, key: siegerKey })
                return origAdd(wert)
              }
              return s
            }
            return tx
          }
        }
        queueMicrotask(origSuccess)
        return req
      }

      const gewaehlterKey = await geraeteSiegelSchluessel(84, true)
      expect(gewaehlterKey).toBe(siegerKey)
    })

    it('teilt kein erzeugen=false-Promise an einen parallelen erzeugen=true-Aufruf', async () => {
      installiereNodeUmgebung()
      runSessionCleanups()
      setzeAngemeldetesKonto(83)
      setzeSiegelAktiv(false)
      let osSecret: Uint8Array | null = null
      fachMock.schluesselfachVerfuegbar.mockResolvedValue(true)
      let loeseLese!: (v: Uint8Array | null) => void
      fachMock.geraeteGeheimnis
        .mockImplementationOnce(() => new Promise<Uint8Array | null>((r) => { loeseLese = r }))
        .mockImplementationOnce(async (erzeugen?: boolean) => {
          if (!osSecret && erzeugen) osSecret = new Uint8Array(32).fill(0x61)
          return osSecret ? osSecret.slice() : null
        })

      const nurLesen = geraeteSiegelSchluessel(83, false)
      await vi.waitFor(() => expect(loeseLese).toBeTypeOf('function'))
      const mitErzeugen = geraeteSiegelSchluessel(83, true)

      loeseLese(null)
      await expect(nurLesen).rejects.toThrow(/nicht erreichbar/)
      await expect(mitErzeugen).resolves.toBeDefined()
    })

    it('verwirft Web-Gerätesiegel bei tx.onabort und prüft PIN-Status je kontoId statt angemeldetesKonto()', async () => {
      const { platte } = installiereNodeUmgebung()
      runSessionCleanups()
      fachMock.schluesselfachVerfuegbar.mockResolvedValue(false)
      fachMock.geraeteGeheimnis.mockResolvedValue(null)
      setzeAngemeldetesKonto(85)
      setzeSiegelAktiv(false)

      const origOpen = (globalThis as any).indexedDB.open
      ;(globalThis as any).indexedDB.open = () => {
        const req = origOpen()
        queueMicrotask(() => {
          const db = req.result
          const origTx = db.transaction.bind(db)
          db.transaction = (name: string) => {
            const tx = origTx(name)
            const origObj = tx.objectStore.bind(tx)
            tx.objectStore = () => {
              const s = origObj()
              s.add = (wert: any) => {
                const addReq: any = { onsuccess: null, onerror: null }
                queueMicrotask(() => {
                  tx.error = new Error('QuotaExceededError')
                  tx.onabort?.()
                  expect(wert).toBeDefined()
                })
                return addReq
              }
              return s
            }
            return tx
          }
        })
        return req
      }

      await expect(geraeteSiegelSchluessel(85, true)).rejects.toThrow(/QuotaExceededError/)
      expect(platte.has('device_seal_keys:konto:85')).toBe(false)

      // Konto 86 hat PIN aktiv, Konto 87 (angemeldet) hat keinen PIN:
      // Gerätezeile von Konto 86 darf weder still v2 versiegeln noch als ungesichert entsiegeln.
      installiereNodeUmgebung()
      runSessionCleanups()
      setzeAngemeldetesKonto(86)
      setzeSiegelAktiv(true)
      setzeInhaltsSchluessel(await generateAesGcmKey())
      const zeile86 = await versiegleGeraeteZeile(86, { id: 'konto:86', privateKeyJwk: '{"d":"p"}' }, ['id'], 'msm-geraet:konto:86')
      expect(zeile86.v).toBe(SIEGEL_VERSION)

      setzeAngemeldetesKonto(87)
      setzeSiegelAktiv(false)
      setzeInhaltsSchluessel(null)
      await expect(
        versiegleGeraeteZeile(86, { id: 'konto:86', privateKeyJwk: '{"d":"p"}' }, ['id'], 'msm-geraet:konto:86'),
      ).rejects.toBeInstanceOf(MessengerVerschlossenError)
      expect(await entsiegleGeraeteZeile(86, zeile86, 'msm-geraet:konto:86')).toBeNull()
    })

    it('ermöglicht nach entferntem OS-Gerätesiegel-Status die Neuanlage bei verlorenem OS-Keystore', async () => {
      installiereNodeUmgebung()
      runSessionCleanups()
      setzeAngemeldetesKonto(88)
      setzeSiegelAktiv(false)
      setzeInhaltsSchluessel(null)

      localStorage.setItem('mss:geraet_siegel_os_gebunden:konto:88', 'true')
      fachMock.schluesselfachVerfuegbar.mockResolvedValue(true)
      fachMock.geraeteGeheimnis.mockImplementation(async (erzeugen = false) =>
        erzeugen ? new Uint8Array(32).fill(4) : null,
      )

      // Ohne Reset wird kein neues Geheimnis erzeugt (fail-closed bei verlorenem Keystore)
      await expect(geraeteSiegelSchluessel(88, true)).rejects.toThrow(/nicht erreichbar/)

      // Nach entferneGeraeteSiegelStatus (Gerätereset) wird das neue Geheimnis angelegt
      entferneGeraeteSiegelStatus(88)
      const neu = await geraeteSiegelSchluessel(88, true)
      expect(neu).toBeTruthy()
      expect(localStorage.getItem('mss:geraet_siegel_os_gebunden:konto:88')).toBe('true')
    })
  })
})
