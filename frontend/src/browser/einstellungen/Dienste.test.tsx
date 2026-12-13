import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { Dienste } from './Dienste'
import { useSitzung } from '../services/sitzung'

vi.mock('@/api/client', () => ({
  api: vi.fn().mockResolvedValue({ sidecar_laeuft: true, bereit: true }),
}))

describe('Dienste Einstellungen', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useSitzung.setState({ stand: 'aus', adresse: '' })
  })

  it('zeigt Kopplungsstatus und Wetterdienst ohne doppelte Geräteliste', async () => {
    render(
      <MemoryRouter>
        <Dienste />
      </MemoryRouter>,
    )

    await screen.findByText('Bereit')
    expect(screen.getByText('MSM-Kopplung')).toBeInTheDocument()
    expect(screen.queryByText('Geräte')).not.toBeInTheDocument()
  })

  it('zeigt Kopplungsadresse wenn mit MSM gekoppelt', async () => {
    useSitzung.setState({ stand: 'an', adresse: 'https://msm.example.com' })

    render(
      <MemoryRouter>
        <Dienste />
      </MemoryRouter>,
    )

    await screen.findByText('Bereit')
    expect(screen.getByText('Gekoppelt mit https://msm.example.com')).toBeInTheDocument()
  })
})
