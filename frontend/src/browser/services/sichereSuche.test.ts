import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { SchutzStand } from './nativ'

const pontisFlag = { wert: false }

vi.mock('@/services/appUmgebung', async (original) => ({
  ...(await original<object>()),
  istPontisApp: () => pontisFlag.wert,
}))

const { useEinstellungenStore } = await import('./einstellungenStore')
const { nativ } = await import('./nativ')
const { ermittleSuchSchutz, leereSuchSchutzCache, schutzGrund, sichereSuche } = await import('./sichereSuche')

function schutzStandFixture(overrides: Partial<SchutzStand> = {}): SchutzStand {
  return {
    regeln: {
      aktiv: false,
      kategorien: [],
      eigene: [],
      ausnahmen: [],
      wartezeit_stunden: 24,
    },
    antrag: null,
    gebunden_sekunden: 0,
    ungebunden: true,
    abkuehlen_sekunden: 0,
    serie: { tage: 0, rekord: 0 },
    beschaedigt: false,
    dns_safesearch: false,
    listen: [],
    ...overrides,
  }
}

describe('sichereSuche / ermittleSuchSchutz', () => {
  beforeEach(() => {
    pontisFlag.wert = false
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
    useEinstellungenStore.setState({ suchSafeSearch: false })
    leereSuchSchutzCache()
  })

  afterEach(() => {
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
    vi.restoreAllMocks()
    leereSuchSchutzCache()
  })

  it('fragt in der MSS-Desktop-App (istTauri=true, istPontisApp=false) bei nurWennPontis niemals schutzStand ab', async () => {
    ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
    pontisFlag.wert = false
    const spy = vi.spyOn(nativ, 'schutzStand').mockResolvedValue(schutzStandFixture())

    const ergAus = await ermittleSuchSchutz({ timeoutMs: 300, nurWennPontis: true })
    expect(spy).not.toHaveBeenCalled()
    expect(ergAus).toEqual({ sicher: false, erzwungen: false, grund: null })

    useEinstellungenStore.setState({ suchSafeSearch: true })
    const ergAn = await ermittleSuchSchutz({ timeoutMs: 300, nurWennPontis: true })
    expect(spy).not.toHaveBeenCalled()
    expect(ergAn).toEqual({ sicher: true, erzwungen: false, grund: null })
  })

  it('erkennt in Pontis DNS-SafeSearch, Jugendschutz und offenen Stand korrekt', async () => {
    ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
    pontisFlag.wert = true

    vi.spyOn(nativ, 'schutzStand').mockResolvedValueOnce(schutzStandFixture({ dns_safesearch: true }))
    expect(await ermittleSuchSchutz({ nurWennPontis: true })).toEqual({
      sicher: true,
      erzwungen: true,
      grund: 'dns',
    })

    leereSuchSchutzCache()
    vi.spyOn(nativ, 'schutzStand').mockResolvedValueOnce(
      schutzStandFixture({
        regeln: {
          aktiv: true,
          kategorien: ['erwachsene'],
          eigene: [],
          ausnahmen: [],
          wartezeit_stunden: 24,
        },
      }),
    )
    expect(await ermittleSuchSchutz({ nurWennPontis: true })).toEqual({
      sicher: true,
      erzwungen: true,
      grund: 'jugendschutz',
    })

    leereSuchSchutzCache()
    vi.spyOn(nativ, 'schutzStand').mockResolvedValueOnce(schutzStandFixture())
    expect(await ermittleSuchSchutz({ nurWennPontis: true })).toEqual({
      sicher: false,
      erzwungen: false,
      grund: null,
    })
  })

  it('vergiftet nach einem Timeout oder IPC-Fehler den 30s-Cache nicht mit null', async () => {
    ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
    pontisFlag.wert = true

    let resolveSpaet!: (stand: SchutzStand) => void
    const schutzSpy = vi.spyOn(nativ, 'schutzStand').mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSpaet = resolve
        }),
    )

    // 1. Lauf überschreitet das Timeout -> für diesen Einzelaufruf fail-closed
    const timeoutErg = await ermittleSuchSchutz({ timeoutMs: 10, nurWennPontis: true })
    expect(timeoutErg).toEqual({ sicher: true, erzwungen: true, grund: 'jugendschutz' })
    expect(schutzSpy).toHaveBeenCalledTimes(1)

    // Löst der IPC danach regulär offen auf, wärmt er den Cache ohne 30s-Sperre nach
    resolveSpaet(schutzStandFixture())
    await Promise.resolve()
    await Promise.resolve()

    const folgeErg = await ermittleSuchSchutz({ timeoutMs: 10, nurWennPontis: true })
    expect(folgeErg).toEqual({ sicher: false, erzwungen: false, grund: null })

    // 2. Auch ein abgelehnter IPC-Aufruf (null) darf den Cache nicht vergiften
    leereSuchSchutzCache()
    schutzSpy.mockResolvedValueOnce(null).mockResolvedValueOnce(schutzStandFixture())

    const fehlerErg = await ermittleSuchSchutz({ nurWennPontis: true })
    expect(fehlerErg).toEqual({ sicher: true, erzwungen: true, grund: 'jugendschutz' })

    const erholtErg = await ermittleSuchSchutz({ nurWennPontis: true })
    expect(erholtErg).toEqual({ sicher: false, erzwungen: false, grund: null })
    expect(schutzSpy).toHaveBeenCalledTimes(3)
  })

  it('schutzGrund und sichereSuche bewerten null und beschaedigt als Jugendschutz', () => {
    expect(schutzGrund(null)).toBe('jugendschutz')
    expect(sichereSuche(null)).toBe(true)
    expect(schutzGrund(schutzStandFixture({ beschaedigt: true }))).toBe('jugendschutz')
    expect(sichereSuche(schutzStandFixture())).toBe(false)
  })
})
