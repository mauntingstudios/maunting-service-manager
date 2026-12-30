import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { AiMemorySearchPolicy } from '@/api/ai'
import * as client from '@/api/client'
import i18n from '@/i18n'
import { AiMemorySearchSettings } from './AiMemorySearchSettings'

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  api: vi.fn(),
}))

const api = vi.mocked(client.api)
const PFAD = '/ai/settings/memory-search'

function antworte(policy: AiMemorySearchPolicy) {
  api.mockImplementation(((path: string, init?: RequestInit) => {
    if (path === PFAD && init?.method === 'PUT') {
      const body = JSON.parse(String(init.body))
      return Promise.resolve({
        ...policy,
        mode: body.mode ?? policy.mode,
        provider_id: body.provider_id ?? null,
        model: body.model ?? null,
        active_model: body.model ?? null,
        ready: policy.local_ready || Boolean(body.provider_id && body.model),
      })
    }
    if (path === PFAD) return Promise.resolve(policy)
    if (path.includes('/models')) {
      return Promise.resolve([
        { model_id: 'openai/text-embedding-3-small', name: 'text-embedding-3-small' },
        { model_id: 'openai/gpt-4.1', name: 'GPT-4.1' },
      ])
    }
    return Promise.resolve(null)
  }) as unknown as typeof client.api)
}

const modusAuswahl = () => screen.findByRole('button', { name: i18n.t('ai.memorySearch.modeLabel') })

describe('AiMemorySearchSettings', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    api.mockReset()
  })

  it('steht auf Nur lokal und meldet fehlendes lokales Modell', async () => {
    antworte({
      fallback: 'off',
      available: ['openai'],
      local_ready: false,
      ready: false,
      mode: 'local_only',
      provider_id: null,
      model: null,
      active_model: null,
      providers: [{ id: 8, name: 'OpenRouter', provider_kind: 'openrouter' }],
    })

    render(<AiMemorySearchSettings canWrite />)

    expect(await modusAuswahl()).toHaveTextContent(i18n.t('ai.memorySearch.modes.local_only'))
    expect(screen.getByText(new RegExp(i18n.t('ai.memorySearch.searchOff')))).toBeInTheDocument()
  })

  it('ermöglicht Wahl von OpenRouter und konkretem Embedding-Modell im Modus provider_only', async () => {
    antworte({
      fallback: 'off',
      available: [],
      local_ready: false,
      ready: false,
      mode: 'local_only',
      provider_id: null,
      model: null,
      active_model: null,
      providers: [{ id: 8, name: 'OpenRouter', provider_kind: 'openrouter' }],
    })

    render(<AiMemorySearchSettings canWrite />)
    fireEvent.click(await modusAuswahl())
    fireEvent.click(screen.getByRole('option', { name: i18n.t('ai.memorySearch.modes.provider_only') }))

    const provDropdown = await screen.findByRole('button', { name: i18n.t('ai.memorySearch.providerLabel') })
    fireEvent.click(provDropdown)
    fireEvent.click(screen.getByRole('option', { name: /OpenRouter/i }))

    const modelDropdown = await screen.findByRole('button', { name: i18n.t('ai.memorySearch.modelLabel') })
    fireEvent.click(modelDropdown)
    fireEvent.click(screen.getByRole('option', { name: /text-embedding-3-small/i }))

    fireEvent.click(screen.getByRole('button', { name: i18n.t('common.save') }))

    expect(api).toHaveBeenCalledWith(
      PFAD,
      expect.objectContaining({
        method: 'PUT',
        body: JSON.stringify({
          mode: 'provider_only',
          provider_id: 8,
          model: 'openai/text-embedding-3-small',
        }),
      }),
    )
  })

  it('sagt bei laufendem lokalem Modell, dass die Wahl nur bei Ausfall greift', async () => {
    antworte({
      fallback: 'off',
      available: [],
      local_ready: true,
      ready: true,
      mode: 'local_first',
      provider_id: null,
      model: null,
      active_model: 'paraphrase-multilingual-MiniLM-L12-v2',
      providers: [],
    })

    render(<AiMemorySearchSettings canWrite={false} />)

    expect(await screen.findByText(i18n.t('ai.memorySearch.localReady'))).toBeInTheDocument()
    expect(await modusAuswahl()).toBeDisabled()
  })
})
