import { StrictMode } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api, SanitizedApiError } from '@/api/client'
import i18n from '@/i18n'
import { toast } from '@/stores/toastStore'
import { AiPersonalizationCard } from './AiPersonalizationCard'

vi.mock('@/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/api/client')>('@/api/client')
  return {
    ...actual,
    api: vi.fn(),
  }
})

vi.mock('@/stores/toastStore', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}))

const mockedApi = vi.mocked(api)

describe('AiPersonalizationCard', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    mockedApi.mockReset()
    vi.mocked(toast.success).mockReset()
    vi.mocked(toast.error).mockReset()
  })

  it('laedt bestehende Vorgaben, wechselt Preset, speichert und setzt zurueck', async () => {
    mockedApi
      .mockResolvedValueOnce({
        style_preset: 'singra',
        custom_instructions: '',
      })
      .mockResolvedValueOnce({
        style_preset: 'casual',
        custom_instructions: 'Antworte kurz und per Du.',
      })
      .mockResolvedValueOnce({
        style_preset: 'singra',
        custom_instructions: '',
      })

    render(<AiPersonalizationCard />)

    const styleGroup = await screen.findByRole('group', { name: 'Gesprächston' })
    expect(styleGroup).toBeInTheDocument()
    const singraTile = await screen.findByRole('button', { name: /Singra/i })
    expect(singraTile).toHaveAttribute('aria-pressed', 'true')

    const saveBtn = screen.getByRole('button', { name: 'Speichern' })
    const resetBtn = screen.getByRole('button', { name: 'Auf Standard zurücksetzen' })
    expect(saveBtn).toBeDisabled()
    expect(resetBtn).toBeDisabled()

    const casualTile = screen.getByRole('button', { name: /Locker/i })
    fireEvent.click(casualTile)
    expect(casualTile).toHaveAttribute('aria-pressed', 'true')

    const textarea = screen.getByLabelText('Eigene Hinweise')
    fireEvent.change(textarea, { target: { value: 'Antworte kurz und per Du.' } })
    expect(screen.getByText('25 / 1500')).toBeInTheDocument()
    expect(saveBtn).toBeEnabled()

    fireEvent.click(saveBtn)

    await waitFor(() => {
      expect(mockedApi).toHaveBeenCalledWith('/ai/settings/personalization', {
        method: 'PUT',
        body: JSON.stringify({
          style_preset: 'casual',
          custom_instructions: 'Antworte kurz und per Du.',
        }),
      })
    })
    expect(toast.success).toHaveBeenCalledWith('Stilvorgaben gespeichert.')
    expect(resetBtn).toBeEnabled()

    fireEvent.click(resetBtn)

    await waitFor(() => {
      expect(mockedApi).toHaveBeenCalledWith('/ai/settings/personalization', {
        method: 'PUT',
        body: JSON.stringify({
          style_preset: 'singra',
          custom_instructions: '',
        }),
      })
    })
    expect(toast.success).toHaveBeenCalledWith('Auf Singra-Standard zurückgesetzt.')
    expect(singraTile).toHaveAttribute('aria-pressed', 'true')
  })

  it('akzeptiert genau 1500 Zeichen und sperrt bei Ueberschreitung mit Validierungshinweis', async () => {
    mockedApi.mockResolvedValueOnce({ style_preset: 'singra', custom_instructions: '' })

    render(<AiPersonalizationCard />)
    await screen.findByRole('button', { name: /Singra/i })

    const textarea = screen.getByLabelText('Eigene Hinweise')
    const saveBtn = screen.getByRole('button', { name: 'Speichern' })

    fireEvent.change(textarea, { target: { value: 'a'.repeat(1500) } })
    expect(screen.getByText('1500 / 1500')).toBeInTheDocument()
    expect(saveBtn).toBeEnabled()
    expect(screen.queryByText('Bitte bleib bei höchstens 1500 Zeichen.')).not.toBeInTheDocument()

    fireEvent.change(textarea, { target: { value: 'a'.repeat(1501) } })
    expect(screen.getByText('1501 / 1500')).toBeInTheDocument()
    expect(screen.getByText('Bitte bleib bei höchstens 1500 Zeichen.')).toBeInTheDocument()
    expect(saveBtn).toBeDisabled()
  })

  it('sperrt Bedienelemente bei Ladefehler, zeigt Wiederholen-Knopf und Fehler-Toast beim Speichern', async () => {
    mockedApi
      .mockRejectedValueOnce(new SanitizedApiError('Server nicht erreichbar', 503))
      .mockResolvedValueOnce({ style_preset: 'singra', custom_instructions: '' })
      .mockRejectedValueOnce(new SanitizedApiError('Speichern verweigert', 422))

    render(<AiPersonalizationCard />)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Server nicht erreichbar')

    // Solange loadError aktiv ist, bleiben Stil-Buttons, Textarea, Speichern & Reset gesperrt
    expect(screen.getByRole('button', { name: /Singra/i })).toBeDisabled()
    expect(screen.getByRole('button', { name: /Locker/i })).toBeDisabled()
    expect(screen.getByLabelText('Eigene Hinweise')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Speichern' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Auf Standard zurücksetzen' })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Erneut laden' }))
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /Kompakt/i }))
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }))

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith('Speichern verweigert')
    })
  })

  it('ignoriert veraltete Fetch-Antworten nach Ueberholung und nach Unmount', async () => {
    let resolveUnmount!: (val: { style_preset: 'casual'; custom_instructions: string }) => void
    mockedApi.mockImplementationOnce(
      () => new Promise((resolve) => { resolveUnmount = resolve }),
    )

    const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    try {
      const { unmount } = render(<AiPersonalizationCard />)
      unmount()
      await act(async () => {
        resolveUnmount({ style_preset: 'casual', custom_instructions: 'Veraltet' })
      })
      expect(consoleErrorSpy).not.toHaveBeenCalled()

      // Ueberholter Fetch: erster Request haengt (z. B. StrictMode-Remount), zweiter ueberholt ihn
      mockedApi.mockReset()
      let resolveAlt!: (val: { style_preset: 'casual'; custom_instructions: string }) => void
      mockedApi
        .mockImplementationOnce(() => new Promise((resolve) => { resolveAlt = resolve }))
        .mockResolvedValueOnce({ style_preset: 'professional', custom_instructions: 'Aktuell' })

      render(
        <StrictMode>
          <AiPersonalizationCard />
        </StrictMode>,
      )

      await waitFor(() => {
        expect(screen.getByLabelText('Eigene Hinweise')).toHaveValue('Aktuell')
      })

      await act(async () => {
        resolveAlt({ style_preset: 'casual', custom_instructions: 'Veraltet' })
      })

      expect(screen.getByLabelText('Eigene Hinweise')).toHaveValue('Aktuell')
      expect(screen.getByRole('button', { name: /Sachlich/i })).toHaveAttribute('aria-pressed', 'true')
    } finally {
      consoleErrorSpy.mockRestore()
    }
  })

  it('behaelt ungespeicherte Eingaben bei UI-Sprachwechsel ohne erneuten API-Abruf', async () => {
    mockedApi.mockResolvedValueOnce({ style_preset: 'singra', custom_instructions: 'Gespeichert' })

    render(<AiPersonalizationCard />)
    const textarea = await screen.findByLabelText('Eigene Hinweise')
    await waitFor(() => expect(textarea).toHaveValue('Gespeichert'))

    fireEvent.click(screen.getByRole('button', { name: /Locker/i }))
    fireEvent.change(textarea, { target: { value: 'Mein ungespeicherter Entwurf' } })

    await act(async () => {
      await i18n.changeLanguage('en')
    })

    expect(mockedApi).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('group', { name: 'Tone' })).toBeInTheDocument()
    expect(screen.getByLabelText('Custom instructions')).toHaveValue('Mein ungespeicherter Entwurf')
    expect(screen.getByRole('button', { name: /Casual/i })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })
})
