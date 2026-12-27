import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { aiApi, type AiAutonomyGrant } from '@/api/ai'
import i18n from '@/i18n'
import { useConfirmStore } from '@/stores/confirmStore'
import { AiAutonomyButton } from './AiAutonomyButton'

vi.mock('@/api/ai', () => ({
  aiApi: {
    listAutonomyGrants: vi.fn(),
    saveAutonomyGrant: vi.fn(),
  },
}))

const SERVER = [
  { id: 7, name: 'valheim-01' },
  { id: 9, name: 'minecraft-02' },
]

function freigabe(serverId: number | null, enabled: boolean): AiAutonomyGrant {
  return {
    id: serverId ?? 0,
    server_id: serverId,
    enabled,
    max_actions_per_hour: 10,
    used_last_hour: 0,
    created_at: '2026-08-12T09:00:00Z',
    updated_at: '2026-08-12T09:00:00Z',
  }
}

/** Rendert den Knopf, klappt das Panel auf und wartet, bis die geladenen
 *  Freigaben angekommen sind — vorher steht der Schalter noch auf „aus" und
 *  ein Klick träfe den falschen Zweig von `save`. */
async function panelOeffnen(vorhandene: AiAutonomyGrant[]) {
  vi.mocked(aiApi.listAutonomyGrants).mockResolvedValue(vorhandene)
  render(<AiAutonomyButton servers={SERVER} />)
  fireEvent.click(screen.getByRole('button', { name: 'Autonomer Modus' }))
  await screen.findByRole('switch')
  const erwartetAn = vorhandene.some((row) => row.server_id === null && row.enabled)
  await waitFor(() => expect(screen.getByRole('switch'))
    .toHaveAttribute('aria-checked', String(erwartetAn)))
}

describe('AiAutonomyButton', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    useConfirmStore.setState({ pending: null })
    vi.mocked(aiApi.listAutonomyGrants).mockReset().mockResolvedValue([])
    vi.mocked(aiApi.saveAutonomyGrant).mockReset()
  })

  it('zeigt keinen Geltungsbereich mehr und erklärt die panelweite Freigabe', async () => {
    render(<AiAutonomyButton servers={SERVER} />)
    fireEvent.click(screen.getByRole('button', { name: 'Autonomer Modus' }))

    expect(await screen.findByText(/auf allen deinen Servern/i)).toBeInTheDocument()
    expect(screen.queryByLabelText('Geltungsbereich')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Kontingent speichern' })).not.toBeInTheDocument()
  })

  it('zeigt im Dokument keine Serverauswahl, sondern die Vorschau-Erklärung', async () => {
    vi.mocked(aiApi.listAutonomyGrants).mockResolvedValue([])
    render(<AiAutonomyButton servers={SERVER} bereich="docs" />)
    fireEvent.click(screen.getByRole('button', { name: 'Autonomer Modus' }))

    expect(await screen.findByText(/Jede KI-Änderung erscheint zuerst als ausgegraute Vorschau/)).toBeInTheDocument()
    expect(screen.queryByLabelText('Geltungsbereich')).not.toBeInTheDocument()
  })

  it('schließt das Panel weiterhin bei einem echten Klick daneben', async () => {
    render(<AiAutonomyButton servers={SERVER} />)
    fireEvent.click(screen.getByRole('button', { name: 'Autonomer Modus' }))
    expect(await screen.findByRole('switch')).toBeInTheDocument()

    fireEvent.pointerDown(document.body)
    await waitFor(() =>
      expect(screen.queryByRole('switch')).not.toBeInTheDocument())
  })

  /**
   * Wer „Abbrechen" drückt, hat nichts eingeschaltet.
   */
  it('schaltet nichts ein, wenn die Rückfrage abgelehnt wird', async () => {
    await panelOeffnen([])
    const schalter = screen.getByRole('switch')

    fireEvent.click(schalter)

    const dialog = useConfirmStore.getState().pending
    expect(dialog?.title).toBe(i18n.t('ai.autonomy.confirmTitle'))
    expect(dialog?.title).toBe('Autonomen Modus einschalten?')
    expect(dialog?.message).toBe(i18n.t('ai.autonomy.confirmPanel'))
    // Einschalten erweitert Rechte — das ist der Fall, in dem MSM rot werden darf.
    expect(dialog?.danger).toBe(true)
    expect(aiApi.saveAutonomyGrant).not.toHaveBeenCalled()

    await act(async () => { useConfirmStore.getState().resolve(false) })

    expect(aiApi.saveAutonomyGrant).not.toHaveBeenCalled()
    expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'false')
  })

  it('speichert nach Bestätigung immer panelweit ohne doppeltes Stundenlimit', async () => {
    vi.mocked(aiApi.saveAutonomyGrant).mockResolvedValue(freigabe(null, true))
    await panelOeffnen([])

    fireEvent.click(screen.getByRole('switch'))
    await act(async () => { useConfirmStore.getState().resolve(true) })

    await waitFor(() => expect(aiApi.saveAutonomyGrant).toHaveBeenCalledWith({
      server_id: null,
      enabled: true,
    }))
    expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'true')
  })

  /**
   * Auch das AUSschalten fragt nach.
   */
  it('fragt auch beim Ausschalten nach und lässt die Freigabe bei Ablehnung an', async () => {
    await panelOeffnen([freigabe(null, true)])

    fireEvent.click(screen.getByRole('switch'))

    const dialog = useConfirmStore.getState().pending
    expect(dialog?.title).toBe(i18n.t('ai.autonomy.disableTitle'))
    expect(dialog?.title).toBe('Autonomen Modus ausschalten?')
    expect(dialog?.message).toBe(i18n.t('ai.autonomy.disablePanel'))
    expect(aiApi.saveAutonomyGrant).not.toHaveBeenCalled()

    await act(async () => { useConfirmStore.getState().resolve(false) })

    expect(aiApi.saveAutonomyGrant).not.toHaveBeenCalled()
    expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'true')
  })

  /**
   * Rot bedeutet in MSM unumkehrbar.
   */
  it('färbt den Ausschalt-Dialog nicht destruktiv ein', async () => {
    await panelOeffnen([freigabe(null, true)])

    fireEvent.click(screen.getByRole('switch'))

    const dialog = useConfirmStore.getState().pending
    expect(dialog?.title).toBe(i18n.t('ai.autonomy.disableTitle'))
    expect(dialog?.danger).toBeFalsy()
    expect(dialog?.confirmText).toBe(i18n.t('ai.autonomy.disable'))
    await act(async () => { useConfirmStore.getState().resolve(false) })
  })
})
