import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setzeAngemeldetesKonto } from '@/lib/angemeldetesKonto'
import { runSessionCleanups } from '@/stores/sessionCleanupRegistry'
import {
  KI_ORDNER_NAME,
  KI_SPIEGELUNG_KEY,
  kiSpiegelungAktiv,
  leereSpiegelWarteschlange,
  MAX_WARTENDE_DATEIEN,
  setKiSpiegelungAktiv,
  spiegleAnhangInTresor,
  spiegelWarteschlangeAbarbeiten,
} from './kiAnhangSpiegelung'
import { useVaultStore } from './vaultStore'

describe('kiAnhangSpiegelung', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.clearAllMocks()
    leereSpiegelWarteschlange()
    setzeAngemeldetesKonto(10)
    useVaultStore.setState({
      isUnlocked: false,
      userKey: null,
      items: [],
      ordnerAnlegen: vi.fn().mockResolvedValue('ordner-uuid-1'),
      dateiHinzufuegen: vi.fn().mockResolvedValue('datei-uuid-1'),
    })
  })

  it('liest und setzt den Schalter in localStorage', () => {
    expect(kiSpiegelungAktiv()).toBe(false)
    setKiSpiegelungAktiv(true)
    expect(localStorage.getItem(`${KI_SPIEGELUNG_KEY}:konto:10`)).toBe('true')
    expect(kiSpiegelungAktiv()).toBe(true)

    // Konto 11 hat eigene isolierte Einstellung
    setzeAngemeldetesKonto(11)
    expect(kiSpiegelungAktiv()).toBe(false)
    setzeAngemeldetesKonto(10)
    expect(kiSpiegelungAktiv()).toBe(true)

    setKiSpiegelungAktiv(false)
    expect(localStorage.getItem(`${KI_SPIEGELUNG_KEY}:konto:10`)).toBe('false')
    expect(kiSpiegelungAktiv()).toBe(false)
  })

  it('tut nichts, wenn die Spiegelung ausgeschaltet ist', async () => {
    setKiSpiegelungAktiv(false)
    const file = new File(['inhalt'], 'test.txt', { type: 'text/plain' })
    await spiegleAnhangInTresor(file)

    expect(useVaultStore.getState().dateiHinzufuegen).not.toHaveBeenCalled()
  })

  it('legt Ordner KI-Anhänge an und fuegt Datei hinzu, wenn Tresor entsperrt ist', async () => {
    setKiSpiegelungAktiv(true)
    const mockUserKey = {} as CryptoKey
    useVaultStore.setState({
      isUnlocked: true,
      userKey: mockUserKey,
      items: [],
    })

    const file = new File(['hallo'], 'bericht.pdf', { type: 'application/pdf' })
    await spiegleAnhangInTresor(file)

    expect(useVaultStore.getState().ordnerAnlegen).toHaveBeenCalledWith(KI_ORDNER_NAME)
    expect(useVaultStore.getState().dateiHinzufuegen).toHaveBeenCalledWith(file, 'ordner-uuid-1')
  })

  it('verwendet bestehenden KI-Anhänge Ordner, wenn vorhanden', async () => {
    setKiSpiegelungAktiv(true)
    const mockUserKey = {} as CryptoKey
    useVaultStore.setState({
      isUnlocked: true,
      userKey: mockUserKey,
      items: [
        {
          id: 'existierender-ordner-id',
          service: KI_ORDNER_NAME,
          category: 'ordner',
          username: '',
          password: '',
          createdAt: Date.now(),
          updatedAt: Date.now(),
          revision: 1,
        },
      ],
    })

    const file = new File(['bild'], 'foto.png', { type: 'image/png' })
    await spiegleAnhangInTresor(file)

    expect(useVaultStore.getState().ordnerAnlegen).not.toHaveBeenCalled()
    expect(useVaultStore.getState().dateiHinzufuegen).toHaveBeenCalledWith(file, 'existierender-ordner-id')
  })

  it('puffert Anhänge bei gesperrtem Tresor nur flüchtig im RAM und spiegelt beim Entsperren', async () => {
    setKiSpiegelungAktiv(true)
    const file = new File(['geheim-ram'], 'notfall.txt', { type: 'text/plain' })
    await spiegleAnhangInTresor(file)
    expect(useVaultStore.getState().dateiHinzufuegen).not.toHaveBeenCalled()

    useVaultStore.setState({ isUnlocked: true, userKey: {} as CryptoKey })
    await vi.waitFor(() => {
      expect(useVaultStore.getState().dateiHinzufuegen).toHaveBeenCalledWith(
        expect.objectContaining({ name: 'notfall.txt' }),
        'ordner-uuid-1',
      )
    })
  })

  it('begrenzt die RAM-Warteschlange und leert sie bei Kontowechsel oder Session-Cleanup', async () => {
    setKiSpiegelungAktiv(true)
    for (let i = 0; i < MAX_WARTENDE_DATEIEN + 3; i++) {
      await spiegleAnhangInTresor(new File([`inhalt-${i}`], `doc-${i}.txt`, { type: 'text/plain' }))
    }

    // Kontowechsel verwirft fremde RAM-Warteschlange komplett.
    setzeAngemeldetesKonto(11)
    useVaultStore.setState({ isUnlocked: true, userKey: {} as CryptoKey })
    await spiegelWarteschlangeAbarbeiten()
    expect(useVaultStore.getState().dateiHinzufuegen).not.toHaveBeenCalled()

    // Zurück auf Konto 10 mit neuem Anhang, dann Session-Cleanup -> leer.
    useVaultStore.setState({ isUnlocked: false, userKey: null })
    setzeAngemeldetesKonto(10)
    await spiegleAnhangInTresor(new File(['abc'], 'cleanup.txt', { type: 'text/plain' }))
    runSessionCleanups()
    useVaultStore.setState({ isUnlocked: true, userKey: {} as CryptoKey })
    await spiegelWarteschlangeAbarbeiten()
    expect(useVaultStore.getState().dateiHinzufuegen).not.toHaveBeenCalled()
  })

  it('verwirft und nullt gelesene Bytes, wenn während arrayBuffer() abgemeldet oder gewechselt wird', async () => {
    setKiSpiegelungAktiv(true)
    const daten = new TextEncoder().encode('geheimes-pdf')
    let loeseBuffer!: (buf: ArrayBuffer) => void
    const datei = new File([daten], 'waehrend-logout.pdf', { type: 'application/pdf' })
    vi.spyOn(datei, 'arrayBuffer').mockImplementation(
      () => new Promise<ArrayBuffer>((r) => { loeseBuffer = r }),
    )

    const lauf = spiegleAnhangInTresor(datei)
    await vi.waitFor(() => expect(loeseBuffer).toBeTypeOf('function'))
    runSessionCleanups()
    setzeAngemeldetesKonto(11)
    loeseBuffer(daten.buffer)
    await lauf

    useVaultStore.setState({ isUnlocked: true, userKey: {} as CryptoKey })
    await spiegelWarteschlangeAbarbeiten()
    expect(useVaultStore.getState().dateiHinzufuegen).not.toHaveBeenCalled()
    expect(daten.every((b) => b === 0)).toBe(true)
  })

  it('puffert im catch nicht nach, wenn der Tresor gesperrt oder das Konto gewechselt wurde, und ignoriert konto=null', async () => {
    setKiSpiegelungAktiv(true)

    // 1. Sperre während dateiHinzufuegen -> Fehler landet nicht wieder in der Warteschlange
    useVaultStore.setState({
      isUnlocked: true,
      userKey: {} as CryptoKey,
      dateiHinzufuegen: vi.fn().mockImplementation(async () => {
        useVaultStore.setState({ isUnlocked: false, userKey: null })
        throw new Error('Tresor gesperrt')
      }),
    })
    await spiegleAnhangInTresor(new File(['geheim-1'], 'gesperrt.pdf', { type: 'application/pdf' }))

    const spyUnlock = vi.fn().mockResolvedValue('datei-uuid-2')
    useVaultStore.setState({ isUnlocked: true, userKey: {} as CryptoKey, dateiHinzufuegen: spyUnlock })
    await spiegelWarteschlangeAbarbeiten()
    expect(spyUnlock).not.toHaveBeenCalled()

    // 2. Kontowechsel (10 -> 11) während dateiHinzufuegen -> Anhang landet nicht bei Konto 11
    setzeAngemeldetesKonto(10)
    useVaultStore.setState({
      isUnlocked: true,
      userKey: {} as CryptoKey,
      dateiHinzufuegen: vi.fn().mockImplementation(async () => {
        setzeAngemeldetesKonto(11)
        throw new Error('Konto gewechselt')
      }),
    })
    await spiegleAnhangInTresor(new File(['geheim-2'], 'wechsel.pdf', { type: 'application/pdf' }))

    const spyKonto11 = vi.fn().mockResolvedValue('datei-uuid-3')
    useVaultStore.setState({ isUnlocked: true, userKey: {} as CryptoKey, dateiHinzufuegen: spyKonto11 })
    await spiegelWarteschlangeAbarbeiten()
    expect(spyKonto11).not.toHaveBeenCalled()

    // 3. Ohne aktives Konto (null) wird nichts im RAM gepuffert
    setzeAngemeldetesKonto(null)
    useVaultStore.setState({ isUnlocked: false, userKey: null })
    const datenNull = new TextEncoder().encode('abgemeldet')
    const dateiNull = new File([datenNull], 'logout.txt', { type: 'text/plain' })
    const bufSpy = vi.spyOn(dateiNull, 'arrayBuffer')
    await spiegleAnhangInTresor(dateiNull)
    expect(bufSpy).not.toHaveBeenCalled()
  })

  it('bricht laufenden Warteschlangen-Drain bei Lock+Re-Unlock während ordnerAnlegen ab und nullt Bytes', async () => {
    setKiSpiegelungAktiv(true)
    const datei = new File(['streng-geheim'], 'drain-race.txt', { type: 'text/plain' })
    await spiegleAnhangInTresor(datei)

    let loeseOrdner!: (id: string) => void
    const spyDatei = vi.fn().mockResolvedValue('datei-uuid-x')
    useVaultStore.setState({
      isUnlocked: true,
      userKey: {} as CryptoKey,
      items: [],
      ordnerAnlegen: vi.fn().mockImplementation(
        () => new Promise<string>((r) => { loeseOrdner = r }),
      ),
      dateiHinzufuegen: spyDatei,
    })

    const lauf = spiegelWarteschlangeAbarbeiten()
    await vi.waitFor(() => expect(loeseOrdner).toBeTypeOf('function'))

    // Lock + sofortiges erneutes Entsperren während ordnerAnlegen noch läuft.
    useVaultStore.setState({ isUnlocked: false, userKey: null })
    useVaultStore.setState({ isUnlocked: true, userKey: {} as CryptoKey })
    loeseOrdner('ordner-spaet')
    await lauf

    expect(spyDatei).not.toHaveBeenCalled()
  })

  it('versucht transienten Upload-Fehler begrenzt erneut, statt die Bytes sofort zu verwerfen', async () => {
    setKiSpiegelungAktiv(true)
    const uploadSpy = vi
      .fn()
      .mockRejectedValueOnce(new Error('Temporärer Netzfehler'))
      .mockResolvedValueOnce('datei-uuid-ok')
    useVaultStore.setState({
      isUnlocked: true,
      userKey: {} as CryptoKey,
      items: [],
      dateiHinzufuegen: uploadSpy,
    })

    await spiegleAnhangInTresor(new File(['wiederholen'], 'retry.txt', { type: 'text/plain' }))
    expect(uploadSpy).toHaveBeenCalledTimes(1)

    await spiegelWarteschlangeAbarbeiten()
    expect(uploadSpy).toHaveBeenCalledTimes(2)
  })
})
