import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { gerufen } = vi.hoisted(() => ({ gerufen: [] as { befehl: string; args: Record<string, unknown> }[] }))

vi.mock('@tauri-apps/api/core', () => ({
  invoke: (befehl: string, args: Record<string, unknown>) => {
    gerufen.push({ befehl, args })
    if (befehl === 'konfig_aendern') return Promise.resolve({ ...(args.felder as object) })
    if (befehl === 'download_pruefen') return Promise.resolve(true)
    return Promise.resolve(null)
  },
}))

const { useDownloadsStore } = await import('../services/downloadsStore')
const { DownloadsPanel } = await import('./Downloads')
const { Downloads } = await import('../einstellungen/Downloads')

const melde = (nr: number, stand: 'start' | 'pruefung' | 'fertig' | 'blockiert' | 'fehler' | 'speicher' | 'abgebrochen', datei: string) =>
  useDownloadsStore.getState().ereignis({ art: 'download', id: 'tab-a', nr, stand, url: 'https://example.com/datei.zip', datei })

beforeEach(() => {
  ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
  useDownloadsStore.setState({ downloads: [], neu: 0 })
  gerufen.length = 0
})

describe('Downloads mit Virenschutz', () => {
  it('führt zwei Downloads derselben Adresse getrennt bis zum Ergebnis', () => {
    melde(1, 'start', 'datei.zip')
    melde(2, 'start', 'datei.zip')
    melde(2, 'pruefung', 'datei.zip')
    melde(1, 'pruefung', 'datei.zip')
    melde(1, 'blockiert', 'datei.zip')
    melde(2, 'fertig', 'C:\\Downloads\\datei (1).zip')
    const { downloads } = useDownloadsStore.getState()
    expect(downloads.map((d) => [d.nr, d.stand, d.datei])).toEqual([
      [2, 'fertig', 'C:\\Downloads\\datei (1).zip'],
      [1, 'blockiert', 'datei.zip'],
    ])
  })

  it('sagt, was der Virenschutz tut, und zeigt nur fertige Dateien im Ordner', () => {
    melde(1, 'start', 'gut.pdf')
    melde(1, 'pruefung', 'gut.pdf')
    melde(2, 'start', 'eicar.com')
    melde(2, 'blockiert', 'eicar.com')
    render(<DownloadsPanel />)
    const gut = screen.getByText('gut.pdf').closest('li')!
    expect(within(gut).getByText('Wird vom Virenschutz geprüft')).toBeInTheDocument()
    const boese = screen.getByText('eicar.com').closest('li')!
    expect(within(boese).getByText('Vom Virenschutz blockiert und gelöscht')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /im Ordner zeigen/ })).toBeNull()
    // „Liste leeren“ lässt laufende Prüfungen stehen.
    fireEvent.click(screen.getByRole('button', { name: 'Liste leeren' }))
    expect(useDownloadsStore.getState().downloads.map((d) => d.nr)).toEqual([1])
  })

  it('sagt, wenn ein Download am vollen Gerät abbricht', () => {
    melde(1, 'start', 'gross.iso')
    melde(1, 'speicher', 'gross.iso')
    render(<DownloadsPanel />)
    const zeile = screen.getByText('gross.iso').closest('li')!
    expect(within(zeile).getByText('Abgebrochen: zu wenig Speicher auf dem Gerät')).toBeInTheDocument()
  })

  it('öffnet eine fertige Datei, zeigt sie im Ordner und öffnet den Download-Ordner', async () => {
    melde(1, 'fertig', 'C:\\Downloads\\test.pdf')
    render(<DownloadsPanel />)
    const zeile = screen.getByText('test.pdf').closest('li')!
    // Klick auf Dateinamen öffnet die Datei
    fireEvent.click(within(zeile).getByRole('button', { name: 'test.pdf' }))
    expect(gerufen).toContainEqual({ befehl: 'download_oeffnen', args: { pfad: 'C:\\Downloads\\test.pdf' } })

    // Klick auf Öffnen-Icon-Button öffnet ebenfalls
    fireEvent.click(within(zeile).getByRole('button', { name: 'test.pdf öffnen' }))
    expect(gerufen.filter((g) => g.befehl === 'download_oeffnen')).toHaveLength(2)

    // Klick auf Ordner-Button zeigt im Explorer
    fireEvent.click(within(zeile).getByRole('button', { name: 'test.pdf im Ordner zeigen' }))
    expect(gerufen).toContainEqual({ befehl: 'download_zeigen', args: { pfad: 'C:\\Downloads\\test.pdf' } })

    // Kopfzeilen-Button öffnet Download-Ordner
    fireEvent.click(screen.getByRole('button', { name: 'Ordner öffnen' }))
    expect(gerufen).toContainEqual({ befehl: 'download_ordner_oeffnen', args: undefined })
  })

  it('löscht eine Datei und entfernt sie aus der Liste', async () => {
    melde(1, 'fertig', 'C:\\Downloads\\test.pdf')
    render(<DownloadsPanel />)
    expect(screen.getByText('test.pdf')).toBeInTheDocument()

    // Klick auf Lösch-Button
    fireEvent.click(screen.getByRole('button', { name: 'test.pdf von der Festplatte löschen' }))
    await waitFor(() => {
      expect(gerufen).toContainEqual({ befehl: 'download_loeschen', args: { pfad: 'C:\\Downloads\\test.pdf' } })
      expect(screen.queryByText('test.pdf')).toBeNull()
    })
  })

  it('schaltet „Bei jedem Download fragen“ in der Gerätekonfiguration', async () => {
    render(<Downloads />)
    fireEvent.click(screen.getByRole('switch', { name: 'Bei jedem Download fragen' }))
    await waitFor(() => expect(gerufen.find((g) => g.befehl === 'konfig_aendern')?.args).toEqual({ felder: { download_fragen: true } }))
  })
})

describe('Download-Fortschritt', () => {
  const fortschritt = (nr: number, empfangen: number, gesamt: number | null, rest = 12) =>
    useDownloadsStore.getState().ereignis({
      art: 'download_fortschritt',
      id: 'tab-a',
      nr,
      empfangen,
      gesamt,
      bytes_pro_sekunde: 102400,
      rest_sekunden: gesamt == null ? null : rest,
      ohne_daten_sekunden: 0,
    })

  it('zeigt Balken, Bytes, Rate und „ca.“-Restzeit statt eines blinden Ladens', () => {
    melde(1, 'start', 'gross.iso')
    fortschritt(1, 512 * 1024, 2 * 1024 * 1024)
    render(<DownloadsPanel />)
    const zeile = screen.getByText('gross.iso').closest('li')!
    expect(within(zeile).getByRole('progressbar', { name: 'Fortschritt von gross.iso' })).toBeInTheDocument()
    expect(within(zeile).getByText(/512.*von 2.*MB/)).toBeInTheDocument()
    expect(within(zeile).getByText(/100.*KB\/s/)).toBeInTheDocument()
    expect(within(zeile).getByText(/ca\. 12 s/)).toBeInTheDocument()
  })

  it('bricht laufende Downloads wirklich ab, statt sie nur auszublenden', async () => {
    melde(1, 'start', 'gross.iso')
    fortschritt(1, 100, 1000)
    render(<DownloadsPanel />)
    const zeile = screen.getByText('gross.iso').closest('li')!
    // Kein Datei-Löschen am laufenden Download.
    expect(within(zeile).queryByRole('button', { name: 'gross.iso von der Festplatte löschen' })).toBeNull()
    fireEvent.click(within(zeile).getByRole('button', { name: 'gross.iso abbrechen' }))
    await waitFor(() => {
      expect(gerufen).toContainEqual({ befehl: 'download_abbrechen', args: { nr: 1 } })
    })
  })

  it('zeigt bei unbekannter Länge nur Bytes und Rate, keine vorgetäuschte ETA', () => {
    melde(1, 'start', 'strom.bin')
    fortschritt(1, 2048, null)
    render(<DownloadsPanel />)
    const zeile = screen.getByText('strom.bin').closest('li')!
    expect(within(zeile).getByText(/2.*KB empfangen/)).toBeInTheDocument()
    expect(within(zeile).queryByText(/ca\./)).toBeNull()
  })

  it('meldet Stillstand ab 15 Sekunden ohne neue Bytes, ohne abzubrechen', () => {
    melde(1, 'start', 'lahm.iso')
    fortschritt(1, 100, 1000)
    useDownloadsStore.setState((s) => ({
      downloads: s.downloads.map((d) => ({ ...d, letzteBytesZeit: Date.now() - 20000 })),
    }))
    render(<DownloadsPanel />)
    const zeile = screen.getByText('lahm.iso').closest('li')!
    expect(within(zeile).getByText(/Wartet seit 20 s/)).toBeInTheDocument()
    expect(gerufen.filter((g) => g.befehl === 'download_abbrechen')).toHaveLength(0)
  })

  it('sagt, wenn der Nutzer abgebrochen hat', () => {
    melde(1, 'start', 'doch-nicht.zip')
    melde(1, 'abgebrochen', 'doch-nicht.zip')
    render(<DownloadsPanel />)
    const zeile = screen.getByText('doch-nicht.zip').closest('li')!
    expect(within(zeile).getByText('Abgebrochen')).toBeInTheDocument()
  })
})

describe('Modulare Suche und Dateistatus', () => {
  it('filtert Downloads über das Suchfeld nach Dateiname', () => {
    melde(1, 'fertig', 'C:\\Downloads\\bericht.pdf')
    melde(2, 'fertig', 'C:\\Downloads\\foto.png')
    render(<DownloadsPanel />)

    expect(screen.getByText('bericht.pdf')).toBeInTheDocument()
    expect(screen.getByText('foto.png')).toBeInTheDocument()

    const suchFeld = screen.getByRole('textbox', { name: /downloads durchsuchen/i })
    fireEvent.change(suchFeld, { target: { value: 'foto' } })

    expect(screen.queryByText('bericht.pdf')).toBeNull()
    expect(screen.getByText('foto.png')).toBeInTheDocument()
  })

  it('zeigt fehlende Dateien mit Hinweistext an und deaktiviert das Öffnen', () => {
    melde(1, 'fertig', 'C:\\Downloads\\geloescht.pdf')
    useDownloadsStore.getState().existenzSetzen(1, false)

    render(<DownloadsPanel />)
    const zeile = screen.getByText('geloescht.pdf').closest('li')!
    expect(within(zeile).getByText('Datei nicht mehr vorhanden')).toBeInTheDocument()
    expect(within(zeile).queryByRole('button', { name: /öffnen/i })).toBeNull()
  })

  it('öffnet den Bestätigungsdialog bei vorhandenen Dateien auf der Festplatte', async () => {
    melde(1, 'fertig', 'C:\\Downloads\\aufheben.pdf')
    render(<DownloadsPanel />)

    fireEvent.click(screen.getByRole('button', { name: 'Liste leeren' }))
    expect(await screen.findByText('Download-Liste leeren?')).toBeInTheDocument()

    // Dialog bestätigen ohne Checkbox -> leert nur die Liste, löscht keine Dateien von Platte
    const dialog = screen.getByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Liste leeren' }))
    expect(useDownloadsStore.getState().downloads).toHaveLength(0)
    expect(gerufen.filter((g) => g.befehl === 'download_loeschen')).toHaveLength(0)
  })
})

describe('Quell-URL, Link kopieren, Pause/Fortsetzen und ehrliche ETA', () => {
  it('zeigt die Quell-URL und kopiert den Download-Link in die Zwischenablage', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })

    melde(1, 'fertig', 'C:\\Downloads\\datei.zip')
    render(<DownloadsPanel />)
    const zeile = screen.getByText('datei.zip').closest('li')!
    expect(within(zeile).getByText('https://example.com/datei.zip')).toBeInTheDocument()

    fireEvent.click(within(zeile).getByRole('button', { name: 'Download-Link von datei.zip kopieren' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('https://example.com/datei.zip'))
  })

  it('pausiert laufende Downloads und setzt pausierte fort', async () => {
    melde(1, 'start', 'gross.iso')
    render(<DownloadsPanel />)
    const zeile = screen.getByText('gross.iso').closest('li')!
    fireEvent.click(within(zeile).getByRole('button', { name: 'gross.iso pausieren' }))
    await waitFor(() => {
      expect(gerufen).toContainEqual({ befehl: 'download_pausieren', args: { nr: 1 } })
    })

    useDownloadsStore.getState().ereignis({
      art: 'download',
      id: 'tab-a',
      nr: 1,
      stand: 'pausiert',
      url: 'https://example.com/datei.zip',
      datei: 'gross.iso',
    })
    await waitFor(() => {
      expect(within(zeile).getByRole('button', { name: 'gross.iso fortsetzen' })).toBeInTheDocument()
    })
    fireEvent.click(within(zeile).getByRole('button', { name: 'gross.iso fortsetzen' }))
    await waitFor(() => {
      expect(gerufen).toContainEqual({ befehl: 'download_fortsetzen', args: { nr: 1 } })
    })
  })

  it('zeigt bei extrem hoher Restzeit (> 7 Tage) einen ehrlichen Hinweis statt 100+ Stunden', () => {
    melde(1, 'start', 'riesig.iso')
    useDownloadsStore.getState().ereignis({
      art: 'download_fortschritt',
      id: 'tab-a',
      nr: 1,
      empfangen: 1024,
      gesamt: 400 * 1024 * 1024,
      bytes_pro_sekunde: 100,
      rest_sekunden: 8 * 86400,
      ohne_daten_sekunden: 0,
    })
    render(<DownloadsPanel />)
    const zeile = screen.getByText('riesig.iso').closest('li')!
    expect(within(zeile).getByText(/sehr langsam/)).toBeInTheDocument()
    expect(within(zeile).queryByText(/ca\./)).toBeNull()
  })

  it('speichert das optionale Tempolimit in den Einstellungen', async () => {
    render(<Downloads />)
    const input = screen.getByLabelText('Tempolimit')
    fireEvent.change(input, { target: { value: '2048' } })
    fireEvent.blur(input)
    await waitFor(() =>
      expect(gerufen.find((g) => g.befehl === 'konfig_aendern')?.args).toEqual({
        felder: { download_limit_kbs: 2048 },
      }),
    )
  })
})
