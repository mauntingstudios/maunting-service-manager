import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { aiApi, type AiRouterConfig } from '@/api/ai'
import i18n from '@/i18n'
import { useToastStore } from '@/stores/toastStore'
import { AiRouterSettingsCard } from './AiRouterSettingsCard'

vi.mock('@/api/ai', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/ai')>()
  return {
    ...actual,
    aiApi: {
      ...actual.aiApi,
      getRouterConfig: vi.fn(),
      updateRouterConfig: vi.fn(),
    },
  }
})

const initialConfig: AiRouterConfig = {
  enabled: false,
  routing_mode: 'quality',
  router_provider_id: 77,
  ready: false,
  eco_models: [
    {
      provider_id: 1,
      model: 'google/gemini-2.5-flash',
      is_free: false,
      provider_name: 'OpenRouter',
      available: true,
    },
  ],
  standard_models: [],
  flagship_models: [],
  fallback_models: [],
  eco_weight: 1.0,
  standard_weight: 1.0,
  flagship_weight: 1.0,
  fallback_weight: 1.0,
  available_providers: [
    {
      provider_id: 1,
      provider_name: 'OpenRouter',
      provider_kind: 'openrouter',
      models: ['google/gemini-2.5-flash', 'anthropic/claude-sonnet-4', 'meta-llama/llama-3.3-70b:free'],
    },
  ],
  updated_at: null,
}

describe('AiRouterSettingsCard', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    window.localStorage.clear()
    useToastStore.setState({ toasts: [] })
    vi.mocked(aiApi.getRouterConfig).mockReset()
    vi.mocked(aiApi.updateRouterConfig).mockReset()
    vi.mocked(aiApi.getRouterConfig).mockResolvedValue(initialConfig)
  })

  it('loads router pools, toggles free marker, updates routing mode and saves configuration', async () => {
    vi.mocked(aiApi.updateRouterConfig).mockResolvedValue({
      ...initialConfig,
      enabled: true,
      routing_mode: 'free_first_global',
      ready: true,
      eco_models: [
        {
          provider_id: 1,
          model: 'google/gemini-2.5-flash',
          is_free: true,
          provider_name: 'OpenRouter',
          available: true,
        },
      ],
      standard_models: [
        {
          provider_id: 1,
          model: 'meta-llama/llama-3.3-70b:free',
          is_free: true,
          provider_name: 'OpenRouter',
          available: true,
        },
      ],
    })

    render(<AiRouterSettingsCard canWrite />)

    await screen.findByText('Singra Router')
    // Stufen starten eingeklappt.
    expect(screen.queryByRole('button', { name: /Kostenlos-Markierung für google\/gemini-2\.5-flash/i })).not.toBeInTheDocument()

    // Leicht (Eco) aufklappen (wird in localStorage gespeichert).
    fireEvent.click(screen.getByRole('button', { name: /Leicht \(Eco\)/i }))
    expect(JSON.parse(window.localStorage.getItem('msm.ai.router.openTiers') ?? '{}').eco).toBe(true)
    expect(await screen.findByText('google/gemini-2.5-flash')).toBeInTheDocument()

    // Mittel (Standard) aufklappen für das Hinzufügen eines Modells.
    fireEvent.click(screen.getByRole('button', { name: /Mittel \(Standard\)/i }))

    // Routing-Strategie auf "Immer erst kostenlose Modelle" umstellen
    fireEvent.click(screen.getByRole('button', { name: /Routing-Strategie/i }))
    fireEvent.click(await screen.findByRole('option', { name: 'Immer erst kostenlose Modelle' }))

    // Kostenlos-Markierung umschalten
    fireEvent.click(
      screen.getByRole('button', { name: /Kostenlos-Markierung für google\/gemini-2.5-flash/i }),
    )

    // :free-Modell zum Standard-Pool hinzufuegen -> automatisch als kostenlos markiert
    fireEvent.click(
      screen.getByRole('button', { name: /Modell hinzufügen …: Mittel \(Standard\)/i }),
    )
    fireEvent.click(await screen.findByRole('option', { name: /meta-llama\/llama-3\.3-70b:free/i }))

    // Aktivieren
    fireEvent.click(screen.getByRole('switch', { name: /Singra Router aktivieren/i }))

    // Speichern
    fireEvent.click(screen.getByRole('button', { name: /Speichern/i }))

    await waitFor(() => {
      expect(aiApi.updateRouterConfig).toHaveBeenCalledWith(
        expect.objectContaining({
          enabled: true,
          routing_mode: 'free_first_global',
          eco_models: [{ provider_id: 1, model: 'google/gemini-2.5-flash', is_free: true }],
          standard_models: [
            { provider_id: 1, model: 'meta-llama/llama-3.3-70b:free', is_free: true },
          ],
        }),
      )
    })
  })
})
