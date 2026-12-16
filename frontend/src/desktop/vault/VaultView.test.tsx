/**
 * Tresor-Ansichten: Tresor, Archiv, Papierkorb (09/2026).
 *
 * Löschen legt in den Papierkorb und fragt nicht, weil es sich zurücknehmen
 * lässt. Endgültig gelöscht wird nur im Papierkorb, nach Rückfrage. Einträge
 * einer Art, die diese App nicht kennt, erscheinen nirgends.
 */

import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { Profiler } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { zurueckStapelLeeren } from '@maunting/ui'

import i18n from '@/i18n'
import * as transport from '@/desktop/transport'
import { VaultView, restTageImPapierkorb } from './VaultView'
import { extractMedienIdAusUri, useTresorOeffnenAnfrage } from './tresorOeffnenAnfrage'
import { useKameraSicherung } from './kameraSicherung'
import { kameraJetzt, kameraStand, medienAufnahmeVorschau } from '../tauri'
import { useConfirmStore } from '@/stores/confirmStore'
import { useToastStore } from '@/stores/toastStore'
import { quelleVon } from './TresorGalerie'
import { useVaultStore } from './vaultStore'
import { useTeamVaultStore } from './teamVaultStore'
import { type VaultItem } from './vaultEintrag'
import { usePromptStore } from '@/stores/promptStore'

vi.mock('../tauri', () => ({
  FACH_TRESOR: 'vault_biometric_key',
  biometrieSpeichern: vi.fn().mockResolvedValue(undefined),
  biometrieEntsperren: vi.fn().mockResolvedValue(''),
  biometrieLoeschen: vi.fn().mockResolvedValue(undefined),
  pruefeBiometrieVerfuegbar: vi.fn().mockResolvedValue(false),
  biometrieSpeicherVerfuegbar: vi.fn().mockResolvedValue(false),
  biometrieSpeicherFragtSelbst: vi.fn().mockResolvedValue(false),
  verifiziereBiometrie: vi.fn().mockResolvedValue(false),
  setzeTresorSchutz: vi.fn().mockResolvedValue(undefined),
  kameraStand: vi.fn().mockResolvedValue(null),
  medienAufnahmeVorschau: vi.fn().mockResolvedValue(null),
  kameraJetzt: vi.fn().mockResolvedValue(undefined),
}))

vi.mock('./tresorBlobApi', () => ({
  speicherAbfragen: vi.fn().mockResolvedValue({ belegt: 1024 * 1024, quote: 10 * 1024 * 1024 * 1024, in_loeschung: 0 }),
  bucketMelderSetzen: vi.fn(),
  zurueckgesetztFrage: vi.fn(),
  blobBasisSetzen: vi.fn(),
}))

vi.mock('./tresorMiniaturen', async (original) => ({
  ...(await original<typeof import('./tresorMiniaturen')>()),
  useMiniatur: () => null,
  useMiniaturStatus: () => ({ url: null, status: 'leer' as const, erneut: vi.fn() }),
  miniaturenVorladen: vi.fn(async () => undefined),
}))

const geladen = vi.hoisted(() => ({ blobs: [] as string[] }))
vi.mock('./tresorDateien', async (original) => ({
  ...(await original<typeof import('./tresorDateien')>()),
  blobLesen: vi.fn(async (kopf: { id: string }) => {
    geladen.blobs.push(kopf.id)
    return new Blob(['bild'], { type: 'image/webp' })
  }),
}))

vi.mock('./tresorAehnlich', async (original) => ({
  ...(await original<typeof import('./tresorAehnlich')>()),
  // jsdom kann keine Bilder dekodieren: 1 und 3 sehen gleich aus, 2 anders.
  hashesBerechnen: vi.fn(async (items: VaultItem[]) => new Map(items.map((i) => [i.id, i.id === '2' ? [0xffff, 0, 0x646464] : [0, 0, 0x646464]]))),
}))

const TAG = 24 * 60 * 60 * 1000

function eintrag(id: string, service: string, extra: Partial<VaultItem> = {}): VaultItem {
  return { id, service, username: 'ich', password: 'pw', category: 'login', createdAt: 1, updatedAt: 1, revision: 1, ...extra }
}

describe('VaultView: Archiv und Papierkorb', () => {
  const trashItem = vi.fn(async () => undefined)
  const restoreItem = vi.fn(async () => undefined)
  const deleteItem = vi.fn(async () => undefined)

  beforeEach(() => {
    trashItem.mockClear()
    restoreItem.mockClear()
    deleteItem.mockClear()
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      isDeviceAuthorized: true,
      hasHint: true,
      searchQuery: '',
      syncWithServer: vi.fn(async () => undefined),
      fetchVaultSalt: vi.fn(async () => null),
      checkHintStatus: vi.fn(async () => true),
      trashItem,
      restoreItem,
      deleteItem,
      items: [
        eintrag('a', 'Bank'),
        eintrag('b', 'Altes Forum', { archivedAt: 5 }),
        eintrag('c', 'Weg damit', { trashedAt: Date.now() - 3 * TAG }),
        eintrag('d', 'urlaub.jpg', { category: 'datei' }),
        eintrag('o', 'Belege', { category: 'ordner', username: '', password: '', trashedAt: Date.now() }),
        eintrag('o1', 'quittung.pdf', { category: 'datei', ordner: 'o' }),
        eintrag('o2', '2025', { category: 'ordner', ordner: 'o' }),
        eintrag('o3', 'januar.pdf', { category: 'datei', ordner: 'o2' }),
      ],
    })
  })

  const reiter = (schluessel: string) => screen.getByRole('tab', { name: new RegExp(i18n.t(schluessel)) })
  const mitTresor = () => {
    render(<VaultView />)
    fireEvent.click(reiter('mss.vault.ansicht.tresor'))
  }

  it('zeigt im Tresor nur, was weder archiviert noch gelöscht ist, und trennt Dateien von Passwörtern', () => {
    mitTresor()
    expect(screen.getByText('Bank')).toBeInTheDocument()
    // „Alle“ mischt keine Dateien/Fotos in die Passwortliste; „Dateien“ zeigt sie gezielt an.
    expect(screen.queryByText('urlaub.jpg')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.dashboard.filterDateien') }))
    expect(screen.getByText('urlaub.jpg')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.dashboard.filterPasswoerter') }))
    expect(screen.queryByText('urlaub.jpg')).not.toBeInTheDocument()
    expect(screen.queryByText('Altes Forum')).not.toBeInTheDocument()
    expect(screen.queryByText('Weg damit')).not.toBeInTheDocument()
  })

  it('zeichnet bei bloßer Aktivität nicht neu', () => {
    // Bis 02.10.2026 hing die Ansicht am ganzen Store: jede Mausbewegung setzte
    // `lastActivityTime`, und der Tresor mit allen Einträgen zeichnete neu.
    let gezeichnet = 0
    render(
      <Profiler id="tresor" onRender={() => gezeichnet++}>
        <VaultView />
      </Profiler>,
    )
    const vorher = gezeichnet
    act(() => {
      for (let i = 0; i < 5; i++) useVaultStore.setState({ lastActivityTime: Date.now() + i })
    })
    expect(gezeichnet).toBe(vorher)
  })

  it('zeigt das Archiv für sich', () => {
    render(<VaultView />)
    fireEvent.click(reiter('mss.vault.ansicht.archiv'))
    expect(screen.getByText('Altes Forum')).toBeInTheDocument()
    expect(screen.queryByText('Bank')).not.toBeInTheDocument()
  })

  it('zeigt im Papierkorb die Restfrist und stellt wieder her', () => {
    render(<VaultView />)
    fireEvent.click(reiter('mss.vault.ansicht.papierkorb'))
    const zeile = screen.getByText('Weg damit').closest('div.group') as HTMLElement
    expect(within(zeile).getByText(i18n.t('mss.vault.nochTage', { count: 27 }))).toBeInTheDocument()

    fireEvent.click(within(zeile).getByRole('button', { name: new RegExp(i18n.t('mss.vault.wiederherstellen')) }))
    expect(restoreItem).toHaveBeenCalledWith('c')
    expect(deleteItem).not.toHaveBeenCalled()
  })

  it('nennt vor dem endgültigen Löschen eines Ordners, wie viel darin mitgeht', async () => {
    render(<VaultView />)
    fireEvent.click(reiter('mss.vault.ansicht.papierkorb'))
    const zeile = screen.getByText('Belege').closest('div.group') as HTMLElement
    fireEvent.click(within(zeile).getByRole('button', { name: new RegExp(i18n.t('mss.vault.endgueltigLoeschen')) }))

    await vi.waitFor(() =>
      expect(useConfirmStore.getState().pending?.message).toBe(i18n.t('mss.vault.loeschenFrageOrdner', { name: 'Belege', count: 3 })),
    )
    useConfirmStore.getState().resolve(false)
    expect(deleteItem).not.toHaveBeenCalled()
  })

  it('legt aus dem Bearbeiten-Dialog in den Papierkorb, ohne endgültig zu löschen', async () => {
    mitTresor()
    const zeile = screen.getByText('Bank').closest('div.group') as HTMLElement
    const knoepfe = within(zeile).getAllByRole('button')
    fireEvent.click(knoepfe[knoepfe.length - 1])

    fireEvent.click(screen.getByRole('button', { name: new RegExp(i18n.t('mss.vault.inPapierkorb')) }))
    await vi.waitFor(() => expect(trashItem).toHaveBeenCalledWith('a'))
    expect(deleteItem).not.toHaveBeenCalled()
  })

  it('schließt den Bearbeiten-Dialog mit der Zurück-Taste', async () => {
    await vi.waitFor(() => expect(window.history.state?.msmTiefe ?? 0).toBe(0))
    mitTresor()
    const zeile = screen.getByText('Bank').closest('div.group') as HTMLElement
    const knoepfe = within(zeile).getAllByRole('button')
    fireEvent.click(knoepfe[knoepfe.length - 1])
    expect(screen.getByText(i18n.t('common.edit'))).toBeInTheDocument()
    await vi.waitFor(() => expect(window.history.state?.msmTiefe).toBe(1))
    act(() => window.history.back())
    await vi.waitFor(() => expect(screen.queryByText(i18n.t('common.edit'))).toBeNull())
  })

  it('nimmt das Verschieben in den Papierkorb am Toast zurück', async () => {
    useToastStore.setState({ toasts: [] })
    mitTresor()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.eintragBearbeiten', { name: 'Bank' }) }))
    fireEvent.click(screen.getByRole('button', { name: new RegExp(i18n.t('mss.vault.inPapierkorb')) }))
    await vi.waitFor(() => expect(trashItem).toHaveBeenCalledWith('a'))

    const meldung = useToastStore.getState().toasts.find((t) => t.message === i18n.t('mss.vault.inPapierkorbGelegt'))
    expect(meldung?.aktion?.label).toBe(i18n.t('common.undo'))
    meldung!.aktion!.ausfuehren()
    await vi.waitFor(() => expect(restoreItem).toHaveBeenCalledWith('a'))
  })

  it('fragt vor dem Schließen, wenn im Dialog schon getippt wurde, und behält die Eingabe', async () => {
    mitTresor()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.eintragBearbeiten', { name: 'Bank' }) }))
    const dienst = screen.getByLabelText(i18n.t('mss.vault.dienstBezeichnung'))
    fireEvent.change(dienst, { target: { value: 'Bank neu' } })

    // Tippen neben den Dialog
    fireEvent.click(screen.getByRole('dialog'))
    await vi.waitFor(() => expect(useConfirmStore.getState().pending?.message).toBe(i18n.t('mss.vault.verwerfenFrage')))
    act(() => useConfirmStore.getState().resolve(false))
    await vi.waitFor(() => expect(useConfirmStore.getState().pending).toBeNull())
    expect(screen.getByLabelText(i18n.t('mss.vault.dienstBezeichnung'))).toHaveValue('Bank neu')

    // Ohne Änderung schließt Abbrechen sofort.
    fireEvent.change(dienst, { target: { value: 'Bank' } })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('common.cancel') }))
    await vi.waitFor(() => expect(screen.queryByLabelText(i18n.t('mss.vault.dienstBezeichnung'))).toBeNull())
    expect(useConfirmStore.getState().pending).toBeNull()
  })

  it('Tippen im Benutzernamen lässt den Fokus dort', () => {
    // Bis 02.10.2026 sprang der Fokus bei jedem Buchstaben auf „Dienst“.
    mitTresor()
    const knopf = screen.getByRole('button', { name: i18n.t('mss.vault.eintragBearbeiten', { name: 'Bank' }) })
    knopf.focus()
    fireEvent.click(knopf)
    const feld = screen.getByLabelText(i18n.t('mss.vault.benutzernameBezeichnung'))
    feld.focus()
    fireEvent.change(feld, { target: { value: 'ich2' } })
    expect(feld).toHaveValue('ich2')
    expect(document.activeElement).toBe(feld)
  })

  it('bietet neue Einträge nur im Tresor an, nicht im Archiv und Papierkorb', () => {
    render(<VaultView />)
    const neu = () => screen.queryByRole('button', { name: i18n.t('mss.vault.neuerEintrag') })
    expect(neu()).toBeInTheDocument()
    fireEvent.click(reiter('mss.vault.ansicht.archiv'))
    expect(neu()).toBeNull()
    fireEvent.click(reiter('mss.vault.ansicht.papierkorb'))
    expect(neu()).toBeNull()
  })

  it('sagt, wenn der Tresor offline ist, und gleicht auf Wunsch neu ab', () => {
    const syncWithServer = vi.fn(async () => undefined)
    useVaultStore.setState({ syncStatus: 'offline', syncWithServer })
    render(<VaultView />)
    const zeile = screen.getByText(i18n.t('mss.vault.offlineHinweis')).closest('[role="status"]') as HTMLElement
    fireEvent.click(within(zeile).getByRole('button', { name: i18n.t('common.retry') }))
    expect(syncWithServer).toHaveBeenCalled()
    useVaultStore.setState({ syncStatus: 'synced' })
  })

  it('benennt jeden Knopf für Screenreader und setzt keine Browser-Tooltips', () => {
    const { container } = render(<VaultView />)
    expect(container.querySelectorAll('[title]')).toHaveLength(0)
    for (const knopf of screen.getAllByRole('button')) {
      expect(knopf.textContent?.trim() || knopf.getAttribute('aria-label')).toBeTruthy()
    }
  })

  it('rechnet die Restfrist in ganzen Tagen und nie unter null', () => {
    const jetzt = 1_000 * TAG
    expect(restTageImPapierkorb(jetzt, jetzt)).toBe(30)
    expect(restTageImPapierkorb(jetzt - 29.5 * TAG, jetzt)).toBe(1)
    expect(restTageImPapierkorb(jetzt - 40 * TAG, jetzt)).toBe(0)
  })
})

describe('VaultView: Dateien', () => {
  const ordnerAnlegen = vi.fn(async () => 'neu')

  beforeEach(() => {
    ordnerAnlegen.mockClear()
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      isDeviceAuthorized: true,
      hasHint: true,
      searchQuery: '',
      syncWithServer: vi.fn(async () => undefined),
      fetchVaultSalt: vi.fn(async () => null),
      checkHintStatus: vi.fn(async () => true),
      ordnerAnlegen,
      items: [
        eintrag('a', 'Bank'),
        eintrag('o1', 'Urlaub', { category: 'ordner', username: '', password: '' }),
        eintrag('f1', 'strand.jpg', { category: 'datei', ordner: 'o1', username: '', password: '' }),
        eintrag('f2', 'vertrag.pdf', { category: 'datei', username: '', password: '' }),
        eintrag('f3', 'weg.txt', { category: 'datei', trashedAt: Date.now(), username: '', password: '' }),
      ],
    })
  })

  const reiter = (schluessel: string) => screen.getByRole('tab', { name: new RegExp(i18n.t(schluessel)) })

  const liste = () => within(screen.getByRole('list', { name: i18n.t('mss.vault.dateien.inhalt') }))

  it('zeigt Ordner und Dateien der Ebene, nichts aus dem Papierkorb, und keine Passwörter', async () => {
    render(<VaultView />)
    fireEvent.click(reiter('mss.vault.ansicht.dateien'))

    expect(liste().getByText('Urlaub')).toBeInTheDocument()
    expect(liste().getByText('vertrag.pdf')).toBeInTheDocument()
    expect(screen.queryByText('strand.jpg')).not.toBeInTheDocument()
    expect(screen.queryByText('weg.txt')).not.toBeInTheDocument()
    expect(screen.queryByText('Bank')).not.toBeInTheDocument()

    fireEvent.click(liste().getByText('Urlaub'))
    expect(liste().getByText('strand.jpg')).toBeInTheDocument()
    expect(screen.queryByText('vertrag.pdf')).not.toBeInTheDocument()
  })

  it('führt im Ordnerbaum vom Stammverzeichnis in den Ordner und zurück', () => {
    render(<VaultView />)
    fireEvent.click(reiter('mss.vault.ansicht.dateien'))
    const baum = within(screen.getByRole('navigation', { name: i18n.t('mss.vault.dateien.ordnerBaum') }))

    fireEvent.click(baum.getByRole('button', { name: 'Urlaub' }))
    expect(liste().getByText('strand.jpg')).toBeInTheDocument()
    expect(baum.getByRole('button', { name: 'Urlaub' })).toHaveAttribute('aria-current', 'page')

    fireEvent.click(baum.getByRole('button', { name: i18n.t('mss.vault.dateien.stamm') }))
    expect(liste().getByText('vertrag.pdf')).toBeInTheDocument()
  })

  it('legt einen Ordner in der geöffneten Ebene an', async () => {
    render(<VaultView />)
    fireEvent.click(reiter('mss.vault.ansicht.dateien'))
    fireEvent.click(liste().getByText('Urlaub'))
    fireEvent.click(screen.getByRole('button', { name: new RegExp(i18n.t('mss.vault.dateien.ordnerAnlegen')) }))

    await vi.waitFor(() => expect(usePromptStore.getState().pending).not.toBeNull())
    usePromptStore.getState().resolve('Strandbilder')
    await vi.waitFor(() => expect(ordnerAnlegen).toHaveBeenCalledWith('Strandbilder', 'o1'))
  })

  it('führt Dateien im Papierkorb mit den Passwörtern zusammen', () => {
    render(<VaultView />)
    fireEvent.click(reiter('mss.vault.ansicht.papierkorb'))
    expect(screen.getByText('weg.txt')).toBeInTheDocument()
  })
})

describe('VaultView: Fotos', () => {
  const kopf = (id: string, echt = 100) => ({ id: id.padEnd(32, '0'), groesse: 65536, echt, schluessel: 'x', loeschen: 'y' })
  const medium = (id: string, service: string, typ: string, extra: Partial<VaultItem> = {}, angaben = {}): VaultItem =>
    eintrag(id, service, {
      category: 'datei',
      username: '',
      password: '',
      datei: { typ, original: kopf(`${id}a`, 5000), vorschau: kopf(`${id}b`), miniatur: kopf(`${id}c`), ...angaben },
      ...extra,
    })

  const albumAnlegen = vi.fn(async () => 'neues-album')
  const albumAendern = vi.fn(async () => undefined)

  beforeEach(() => {
    geladen.blobs = []
    albumAnlegen.mockClear()
    albumAendern.mockClear()
    useVaultStore.setState({
      albumAnlegen,
      albumAendern,
      isInitialized: true,
      isUnlocked: true,
      isDeviceAuthorized: true,
      hasHint: true,
      searchQuery: '',
      userKey: {} as CryptoKey,
      syncWithServer: vi.fn(async () => undefined),
      fetchVaultSalt: vi.fn(async () => null),
      checkHintStatus: vi.fn(async () => true),
      items: [
        eintrag('a', 'Bank'),
        medium('1', 'strand.jpg', 'image/jpeg', {}, { aufgenommen: Date.UTC(2026, 6, 14, 18, 0), kamera: 'Google Pixel 8' }),
        medium('2', 'wellen.mp4', 'video/mp4', {}, { geaendert: new Date(2026, 5, 3).getTime(), dauer: 75 }),
        medium('3', 'Screenshot_20260712.png', 'image/png', {}, { aufgenommen: Date.UTC(2026, 6, 12) }),
        medium('4', 'geloescht.jpg', 'image/jpeg', { trashedAt: Date.now() }),
        medium('5', 'vertrag.pdf', 'application/pdf'),
        eintrag('o', 'Alt', { category: 'ordner', username: '', password: '', trashedAt: Date.now() }),
        medium('6', 'im-ordner.jpg', 'image/jpeg', { ordner: 'o' }),
        eintrag('al', 'Sommer', { category: 'album', username: '', password: '', album: { eintraege: ['1', '4', '3', 'weg'] } }),
      ],
    })
  })

  const reiter = (schluessel: string) => screen.getByRole('tab', { name: new RegExp(i18n.t(schluessel)) })
  const kachel = (name: string) => screen.queryByRole('button', { name })

  it('zeigt Bilder und Videos nach Monaten, ohne Papierkorb, PDFs und Passwörter', () => {
    render(<VaultView />)
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) }))

    const juli = screen.getByRole('region', { name: 'Juli 2026' })
    const juni = screen.getByRole('region', { name: 'Juni 2026' })
    expect(within(juli).getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual([
      'strand.jpg',
      'Screenshot_20260712.png',
    ])
    expect(within(juni).getByRole('button', { name: 'wellen.mp4' })).toHaveTextContent('1:15')
    expect(kachel('geloescht.jpg')).toBeNull()
    expect(kachel('im-ordner.jpg')).toBeNull()
    expect(kachel('vertrag.pdf')).toBeNull()
    expect(screen.queryByText('Bank')).toBeNull()
  })

  it('filtert nach Videos, Quelle und Suchwort', () => {
    render(<VaultView />)
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) }))

    fireEvent.click(reiter('mss.vault.fotos.videos'))
    expect(kachel('wellen.mp4')).not.toBeNull()
    expect(kachel('strand.jpg')).toBeNull()

    fireEvent.click(reiter('common.all'))
    fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.fotos.quelle.titel') }))
    fireEvent.click(screen.getByRole('option', { name: /Screenshots/ }))
    expect(kachel('Screenshot_20260712.png')).not.toBeNull()
    expect(kachel('strand.jpg')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.fotos.quelle.titel') }))
    fireEvent.click(screen.getByRole('option', { name: /Google Pixel 8/ }))
    expect(kachel('strand.jpg')).not.toBeNull()
    expect(kachel('Screenshot_20260712.png')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.fotos.quelle.titel') }))
    fireEvent.click(screen.getByRole('option', { name: /Alle Quellen/ }))
    fireEvent.change(screen.getByPlaceholderText(i18n.t('common.search')), { target: { value: 'pixel' } })
    expect(kachel('strand.jpg')).not.toBeNull()
    expect(kachel('wellen.mp4')).toBeNull()
  })

  it('zeigt ähnliche Fotos in Gruppen', async () => {
    render(<VaultView />)
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) }))
    fireEvent.click(reiter('mss.vault.fotos.aehnlich'))
    const gruppe = await screen.findByRole('region', { name: i18n.t('mss.vault.fotos.aehnlicheGruppe', { count: 2 }) })
    expect(within(gruppe).getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual([
      'strand.jpg',
      'Screenshot_20260712.png',
    ])
    expect(kachel('wellen.mp4')).toBeNull()
  })

  it('öffnet die Lichtbox mit der Vorschau, blättert und lädt das Video erst auf Wunsch', async () => {
    render(<VaultView />)
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) }))
    fireEvent.click(kachel('strand.jpg')!)

    const box = screen.getByRole('dialog', { name: 'strand.jpg' })
    expect(within(box).getByText(/1 von 3/)).toBeInTheDocument()
    await vi.waitFor(() => expect(geladen.blobs).toEqual(['1b'.padEnd(32, '0')]))
    expect(await within(box).findByRole('img', { name: 'strand.jpg' })).toBeInTheDocument()

    fireEvent.click(within(box).getByRole('button', { name: i18n.t('common.lichtbox.info') }))
    expect(within(box).getByText('Google Pixel 8')).toBeInTheDocument()

    fireEvent.keyDown(document, { key: 'ArrowRight' })
    fireEvent.keyDown(document, { key: 'ArrowRight' })
    const video = screen.getByRole('dialog', { name: 'wellen.mp4' })
    await vi.waitFor(() => expect(geladen.blobs).toContain('2b'.padEnd(32, '0')))
    expect(geladen.blobs).not.toContain('2a'.padEnd(32, '0'))
    fireEvent.click(within(video).getByRole('button', { name: i18n.t('mss.vault.fotos.abspielen') }))
    await vi.waitFor(() => expect(geladen.blobs).toContain('2a'.padEnd(32, '0')))

    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('wählt aus und legt daraus ein neues Album an', async () => {
    render(<VaultView />)
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) }))
    fireEvent.click(screen.getByRole('button', { name: new RegExp(i18n.t('mss.vault.dateien.auswaehlen')) }))
    fireEvent.click(kachel('strand.jpg')!)
    fireEvent.click(kachel('wellen.mp4')!)
    expect(kachel('strand.jpg')).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByText(i18n.t('mss.vault.dateien.ausgewaehlt', { count: 2 }))).toBeInTheDocument()

    fireEvent.click(within(screen.getAllByRole('toolbar', { name: /ausgewählt/ })[0]).getByRole('button', { name: new RegExp(i18n.t('mss.vault.fotos.zuAlbum')) }))
    fireEvent.click(screen.getByRole('menuitem', { name: new RegExp(i18n.t('mss.vault.fotos.neuesAlbum')) }))
    await vi.waitFor(() => expect(usePromptStore.getState().pending).not.toBeNull())
    usePromptStore.getState().resolve('Meer')
    await vi.waitFor(() => expect(albumAnlegen).toHaveBeenCalledWith('Meer', ['1', '2']))
  })

  it('beendet die Auswahl mit der Zurück-Taste', async () => {
    await new Promise((resolve) => setTimeout(resolve, 25))
    zurueckStapelLeeren()
    window.history.replaceState({}, '')
    render(<VaultView />)
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) }))
    fireEvent.click(screen.getByRole('button', { name: new RegExp(i18n.t('mss.vault.dateien.auswaehlen')) }))
    fireEvent.click(kachel('strand.jpg')!)
    expect(kachel('strand.jpg')).toHaveAttribute('aria-pressed', 'true')

    await vi.waitFor(() => expect(window.history.state?.msmTiefe).toBe(1))
    act(() => window.history.back())
    await vi.waitFor(() => expect(kachel('strand.jpg')).not.toHaveAttribute('aria-pressed', 'true'))
  })

  it('zeigt im Album nur, was noch da ist, und nimmt Ausgewähltes heraus', async () => {
    render(<VaultView />)
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) }))
    fireEvent.click(reiter('mss.vault.fotos.alben'))
    fireEvent.click(screen.getByRole('button', { name: /Sommer/ }))
    expect(screen.getByRole('heading', { name: 'Sommer' })).toBeInTheDocument()
    expect(kachel('strand.jpg')).not.toBeNull()
    expect(kachel('Screenshot_20260712.png')).not.toBeNull()
    expect(kachel('geloescht.jpg')).toBeNull()
    expect(kachel('wellen.mp4')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: new RegExp(i18n.t('mss.vault.dateien.auswaehlen')) }))
    fireEvent.click(kachel('strand.jpg')!)
    fireEvent.click(within(screen.getAllByRole('toolbar', { name: /ausgewählt/ })[0]).getByRole('button', { name: new RegExp(i18n.t('mss.vault.fotos.ausAlbum')) }))
    await vi.waitFor(() => expect(albumAendern).toHaveBeenCalledWith('al', { weg: ['1'] }))
  })
})

describe('Tresor-Galerie: Quellen', () => {
  const bild = (service: string, kamera?: string, typ = 'image/jpeg') =>
    eintrag('x', service, { category: 'datei', datei: { typ, kamera } as VaultItem['datei'] })

  it('leitet die Quelle aus Name und EXIF ab', () => {
    expect(quelleVon(bild('Screenshot_20260901-101010.png'))).toEqual({ art: 'screenshot' })
    expect(quelleVon(bild('Bildschirmfoto 2026-09-01 um 10.10.10.png'))).toEqual({ art: 'screenshot' })
    expect(quelleVon(bild('IMG-20260901-WA0003.jpg'))).toEqual({ art: 'whatsapp' })
    expect(quelleVon(bild('DALL·E 2026-09-01 10.10.10 - Katze.webp'))).toEqual({ art: 'ki' })
    expect(quelleVon(bild('ChatGPT Image 1. Sep. 2026.png'))).toEqual({ art: 'ki' })
    expect(quelleVon(bild('PXL_20260901_101010.jpg', 'Google Pixel 8 Pro'))).toEqual({ art: 'kamera', modell: 'Google Pixel 8 Pro' })
    expect(quelleVon(bild('PXL_20260901_101010.jpg'))).toEqual({ art: 'kamera' })
    expect(quelleVon(bild('urlaub.jpg'))).toEqual({ art: 'sonstige' })
    // Ein Video mit „Screenshot“ im Namen ist eine Bildschirmaufnahme, kein Screenshot.
    expect(quelleVon(bild('Screenshot-Aufnahme.mp4', undefined, 'video/mp4')).art).not.toBe('screenshot')
  })
})

describe('VaultView: Gesperrter Zustand & Maunting Card', () => {
  it('zeigt die Maunting Card im gesperrten Zustand', () => {
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: false,
      isDeviceAuthorized: true,
      hasHint: false,
    })

    render(<VaultView />)
    expect(screen.getByRole('heading', { name: i18n.t('mss.vault.titelManager') })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: new RegExp(i18n.t('mss.vault.entsperren')) })).toBeInTheDocument()
  })

  it('zeigt Autorisierungs-Aufforderung wenn Gerät nicht autorisiert ist', () => {
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: false,
      isDeviceAuthorized: false,
      hasHint: false,
    })

    render(<VaultView />)
    expect(screen.getByText(/Dieses Gerät ist noch nicht für deine Maunting Card freigeschaltet/i)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: /Gerät autorisieren/i }).length).toBeGreaterThanOrEqual(1)
  })
})

describe('VaultView: Direktes Öffnen & Kamera-Vorschau', () => {
  const dateiKopf = (id: string, typ: string, extra?: Partial<VaultItem['datei']>) =>
    ({
      id: `b-${id}`,
      schluessel: 'AA==',
      iv: 'AA==',
      hash: `h-${id}`,
      echt: 120,
      laenge: 140,
      typ,
      teilbar: typ.startsWith('image/') || typ.startsWith('video/'),
      erstellt: 1_700_000_000_000,
      original: { id: `b-${id}`, schluessel: 'AA==', iv: 'AA==', hash: `h-${id}`, echt: 120, laenge: 140 },
      vorschau: { id: `v-${id}`, schluessel: 'AA==', iv: 'AA==', hash: `hv-${id}`, echt: 80, laenge: 100 },
      ...extra,
    }) as VaultItem['datei']

  beforeEach(async () => {
    await i18n.changeLanguage('de')
    zurueckStapelLeeren()
    window.history.replaceState(null, '')
    useTresorOeffnenAnfrage.setState({ anfrage: null })
    useKameraSicherung.setState({ stand: null })
    vi.mocked(kameraStand).mockReset()
    vi.mocked(kameraStand).mockResolvedValue(null)
    vi.mocked(medienAufnahmeVorschau).mockReset()
    vi.mocked(medienAufnahmeVorschau).mockResolvedValue(null)
    vi.mocked(kameraJetzt).mockReset()
    vi.mocked(kameraJetzt).mockResolvedValue(undefined)
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      isDeviceAuthorized: true,
      hasHint: true,
      searchQuery: '',
      userKey: 'k' as never,
      syncWithServer: vi.fn(async () => undefined),
      fetchVaultSalt: vi.fn(async () => null),
      checkHintStatus: vi.fn(async () => true),
      items: [
        eintrag('foto-1', 'strand.jpg', {
          category: 'datei',
          username: '',
          password: '',
          updatedAt: 300,
          datei: dateiKopf('foto-1', 'image/jpeg', { quelle: { medienId: 42 } }),
        }),
        eintrag('txt-1', 'notiz.txt', {
          category: 'datei',
          username: '',
          password: '',
          updatedAt: 200,
          datei: dateiKopf('txt-1', 'text/plain'),
        }),
        eintrag('ordner-1', 'Steuern', {
          category: 'ordner',
          username: '',
          password: '',
          updatedAt: 100,
        }),
      ],
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    delete (window as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__
  })

  it('extrahiert Medien-IDs ausschließlich aus MediaStore-URIs', () => {
    expect(extractMedienIdAusUri('content://media/external/images/media/42')).toBe(42)
    expect(extractMedienIdAusUri('content://media/picker/0/com.android.providers.media.photopicker/media/991')).toBe(991)
    expect(extractMedienIdAusUri('file:///storage/emulated/0/Pictures/test.jpg')).toBeNull()
    expect(extractMedienIdAusUri(null)).toBeNull()
  })

  it('öffnet ein Foto aus der Übersicht direkt im Fotomodus und zeigt beim Schließen die Galeriefilter', async () => {
    render(<VaultView />)
    const knopf = screen.getByRole('button', { name: /strand\.jpg/ })
    fireEvent.click(knopf)

    expect(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) })).toHaveAttribute('aria-selected', 'true')
    const dialog = await screen.findByRole('dialog', { name: 'strand.jpg' })
    expect(within(dialog).getByText('strand.jpg')).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.close') }))
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.fotos.videos')) })).toBeInTheDocument()
  })

  it('öffnet eine Textdatei aus der Übersicht direkt in der Leseansicht ohne Herunterladen', async () => {
    render(<VaultView />)
    fireEvent.click(screen.getByRole('button', { name: /notiz\.txt/ }))

    expect(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.dateien')) })).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByTestId('tresor-leseansicht', {}, { timeout: 4000 })).toBeInTheDocument()
  })

  it('öffnet einen Eintrag auch direkt aus der Tresor-Listenansicht', async () => {
    render(<VaultView />)
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.tresor')) }))
    expect(screen.queryByRole('button', { name: /strand\.jpg/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.dashboard.filterDateien') }))
    fireEvent.click(screen.getByRole('button', { name: /notiz\.txt/ }))

    expect(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.dateien')) })).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByTestId('tresor-leseansicht', {}, { timeout: 4000 })).toBeInTheDocument()
  })

  it('behält Kamera-Vorschau bei gesperrtem Tresor, zeigt lokale Vorschau bei noch nicht synchronisiertem Foto und wechselt nahtlos nach Upload', async () => {
    ;(window as { __TAURI_INTERNALS__?: object }).__TAURI_INTERNALS__ = {}
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 (Linux; Android 14)')
    const sicherungStand = { eingerichtet: true, aktiv: true, laeuft: true, ausstehend: 1, gesamt: 1, fehler: 0, warten: null }
    vi.mocked(kameraStand).mockResolvedValue(sicherungStand)
    vi.mocked(medienAufnahmeVorschau).mockResolvedValue({
      medienId: 777,
      name: 'IMG_20261114_190000.jpg',
      typ: 'image/jpeg',
      vorschauDataUrl: 'data:image/webp;base64,AAAA',
    })
    useKameraSicherung.setState({ stand: sicherungStand })

    // Start gesperrt mit eingehender Kamera-Anfrage
    useVaultStore.setState({ isUnlocked: false })
    useTresorOeffnenAnfrage.getState().anfordern({
      ansicht: 'fotos',
      aufnahmeUri: 'content://media/external/images/media/777',
      vonKamera: true,
    })

    render(<VaultView />)
    expect(screen.getByRole('button', { name: new RegExp(i18n.t('mss.vault.entsperren')) })).toBeInTheDocument()

    // Entsperren -> muss automatisch direkt in den Fotomodus + lokale Kamera-Vorschau springen
    act(() => {
      useVaultStore.setState({ isUnlocked: true })
    })

    await vi.waitFor(() => expect(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) })).toHaveAttribute('aria-selected', 'true'))
    const vorschau = await screen.findByRole('img', { name: 'IMG_20261114_190000.jpg' })
    expect(vorschau).toHaveAttribute('src', 'data:image/webp;base64,AAAA')
    expect(within(screen.getByRole('dialog')).getByRole('status')).toHaveTextContent(i18n.t('mss.vault.fotos.wirdGesichert'))
    expect(kameraJetzt).toHaveBeenCalled()

    // Sobald das hochgeladene Foto im Vault-Store ankommt, nahtloser Wechsel auf das echte VaultItem
    act(() => {
      useVaultStore.setState((s) => ({
        items: [
          eintrag('foto-777', 'IMG_20261114_190000.jpg', {
            category: 'datei',
            username: '',
            password: '',
            updatedAt: 500,
            datei: dateiKopf('foto-777', 'image/jpeg', { quelle: { medienId: 777 } }),
          }),
          ...s.items,
        ],
      }))
    })

    await vi.waitFor(() => expect(within(screen.getByRole('dialog')).queryByText(i18n.t('mss.vault.fotos.wirdGesichert'))).toBeNull())
    expect(await screen.findByRole('dialog', { name: 'IMG_20261114_190000.jpg' })).toBeInTheDocument()
  })

  it('zeigt in der Kamera-Vorschau, warum die Sicherung wartet', async () => {
    ;(window as { __TAURI_INTERNALS__?: object }).__TAURI_INTERNALS__ = {}
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 (Linux; Android 14)')
    const stand = {
      eingerichtet: true as const,
      konto: 1,
      bucket: 'b'.repeat(64),
      geraet: 'g',
      nurWlan: false,
      screenshots: false,
      gesichert: 0,
      zuletzt: 0,
      offen: 0,
      warten: 'speicher' as const,
    }
    vi.mocked(kameraStand).mockResolvedValue(stand)
    vi.mocked(medienAufnahmeVorschau).mockResolvedValue({
      medienId: 778,
      name: 'IMG_20261216_120004_000.jpg',
      typ: 'image/jpeg',
      vorschauDataUrl: 'data:image/webp;base64,AAAA',
    })
    useKameraSicherung.setState({ stand })
    useTresorOeffnenAnfrage.getState().anfordern({
      ansicht: 'fotos',
      aufnahmeUri: 'content://media/external/images/media/778',
      vonKamera: true,
    })

    render(<VaultView />)

    await screen.findByRole('img', { name: 'IMG_20261216_120004_000.jpg' })
    expect(within(screen.getByRole('dialog')).getByRole('status')).toHaveTextContent(i18n.t('mss.vault.kamera.warten.speicher'))
  })

  it('zeigt nach Ablauf des Wartens, dass die Aufnahme noch nicht im Tresor ist', async () => {
    vi.useFakeTimers()
    try {
      ;(window as { __TAURI_INTERNALS__?: object }).__TAURI_INTERNALS__ = {}
      vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 (Linux; Android 14)')
      const stand = {
        eingerichtet: true as const,
        konto: 1,
        bucket: 'b'.repeat(64),
        geraet: 'g',
        nurWlan: false,
        screenshots: false,
        gesichert: 0,
        zuletzt: 0,
        offen: 0,
      }
      vi.mocked(kameraStand).mockResolvedValue(stand)
      vi.mocked(medienAufnahmeVorschau).mockResolvedValue({
        medienId: 779,
        name: 'IMG_20261216_120005_000.jpg',
        typ: 'image/jpeg',
        vorschauDataUrl: 'data:image/webp;base64,AAAA',
      })
      useKameraSicherung.setState({ stand })
      useTresorOeffnenAnfrage.getState().anfordern({
        ansicht: 'fotos',
        aufnahmeUri: 'content://media/external/images/media/779',
        vonKamera: true,
      })

      render(<VaultView />)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1)
      })
      expect(within(screen.getByRole('dialog')).getByRole('status')).toHaveTextContent(i18n.t('mss.vault.fotos.wirdGesichert'))

      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000)
      })
      expect(within(screen.getByRole('dialog')).getByRole('status')).toHaveTextContent(i18n.t('mss.vault.fotos.nochNichtImTresor'))
    } finally {
      vi.useRealTimers()
    }
  })

  it('blendet die mobile Kopfzeile beim Runterscrollen aus und schaltet die Suche um', () => {
    useVaultStore.setState({ items: [eintrag('p1', 'Alpha')] })
    const { container } = render(<VaultView />)
    const kopf = container.querySelector('[data-vault-header-versteckt]') as HTMLElement
    expect(kopf).toHaveAttribute('data-vault-header-versteckt', 'false')

    const scroller = kopf.parentElement?.querySelector('.overflow-y-auto') as HTMLElement
    Object.defineProperty(scroller, 'scrollTop', { value: 120, configurable: true, writable: true })
    fireEvent.scroll(scroller)
    expect(kopf).toHaveAttribute('data-vault-header-versteckt', 'true')

    Object.defineProperty(scroller, 'scrollTop', { value: 70, configurable: true, writable: true })
    fireEvent.scroll(scroller)
    expect(kopf).toHaveAttribute('data-vault-header-versteckt', 'false')

    fireEvent.click(screen.getByRole('tab', { name: new RegExp(i18n.t('mss.vault.ansicht.fotos')) }))
    const suchKnopf = screen.getByRole('button', { name: i18n.t('mss.vault.dashboard.sucheOeffnen') })
    expect(suchKnopf).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(suchKnopf)
    expect(screen.getByRole('button', { name: i18n.t('mss.vault.dashboard.sucheSchliessen') })).toHaveAttribute('aria-expanded', 'true')
  })

  it('stellt beim Klick auf Erneut-versuchen zuerst die native Sitzung über sitzungNeuVerbinden wieder her', async () => {
    ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
    const syncSpy = vi.fn(async () => undefined)
    const reconnectSpy = vi.spyOn(transport, 'sitzungNeuVerbinden').mockResolvedValue(true)
    useVaultStore.setState({
      syncStatus: 'offline',
      syncWithServer: syncSpy,
    })

    try {
      render(<VaultView />)
      const retryBtn = screen.getByRole('button', { name: i18n.t('common.retry') })
      await act(async () => {
        fireEvent.click(retryBtn)
      })
      expect(reconnectSpy).toHaveBeenCalledTimes(1)
      expect(syncSpy).toHaveBeenCalledTimes(1)
    } finally {
      delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
      reconnectSpy.mockRestore()
    }
  })

  it('setzt beim Klick auf Erneut-versuchen im Fehlerzustand (abgelehnt) den Abgleich fort und meldet bei anhaltendem Ausfall eine Rückmeldung', async () => {
    useToastStore.setState({ toasts: [] })
    const syncSpy = vi.fn(async () => {
      useVaultStore.setState({ syncStatus: 'offline' })
    })
    useVaultStore.setState({
      syncStatus: 'error',
      zurueckgesetzt: false,
      syncWithServer: syncSpy,
    })

    render(<VaultView />)
    const retryBtn = screen.getByRole('button', { name: i18n.t('common.retry') })
    await act(async () => {
      fireEvent.click(retryBtn)
    })

    expect(syncSpy).toHaveBeenCalledTimes(1)
    expect(useToastStore.getState().toasts.some((toast) => toast.message === i18n.t('mss.vault.offlineHinweis'))).toBe(true)
  })

  it('zeigt auch im Team-Tresor bei anhaltendem Offline- oder Fehlerzustand nach manuellem Retry ein Toast', async () => {
    useToastStore.setState({ toasts: [] })
    const originalTeamSync = useTeamVaultStore.getState().syncWithServer
    const teamSyncSpy = vi.fn(async () => {
      useTeamVaultStore.setState({ syncStatus: 'offline' })
    })
    try {
      useTeamVaultStore.setState({
        teamId: 42,
        bucketId: 'b'.repeat(64),
        isInitialized: true,
        isUnlocked: true,
        isUnlocking: false,
        isOwner: true,
        canAccessVault: true,
        syncStatus: 'offline',
        error: null,
        items: [],
        syncWithServer: teamSyncSpy,
      })

      render(
        <VaultView
          mode="team"
          team={{
            id: 42,
            name: 'Team Test',
            is_personal: false,
            owner_user_id: 1,
            is_owner: true,
            can_manage_skills: true,
            can_manage_memory: true,
            member_count: 2,
            created_at: '2026-10-31T00:00:00Z',
            members: [],
            servers: [],
            invitations: [],
          }}
        />,
      )
      const retryBtn = screen.getByRole('button', { name: i18n.t('common.retry') })
      await act(async () => {
        fireEvent.click(retryBtn)
      })

      expect(teamSyncSpy).toHaveBeenCalledWith(42)
      expect(useToastStore.getState().toasts.some((toast) => toast.message === i18n.t('mss.vault.offlineHinweis'))).toBe(true)
    } finally {
      useTeamVaultStore.setState({
        teamId: null,
        isUnlocked: false,
        syncStatus: 'idle',
        syncWithServer: originalTeamSync,
      })
    }
  })
})
