import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '@/api/client'
import { vorladenBildquelle } from '@/hooks/useBildquelle'
import { useHasPermission } from '@/hooks/useHasPermission'
import type { Server } from '@/types'
import { ServerCard } from './ServerCard'

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return {
    ...actual,
    api: vi.fn(),
  }
})

vi.mock('@/hooks/useHasPermission', () => ({
  useHasPermission: vi.fn(() => true),
}))

vi.mock('@/hooks/useBildquelle', () => ({
  vorladenBildquelle: vi.fn(),
  useBildquelle: () => ({ quelle: null, fehlgeschlagen: true, bildFehler: () => {} }),
}))

const KARTE = {
  id: 7,
  name: 'Zomboid 1',
  game_type: 'project_zomboid',
  status: 'stopped',
  ports: [],
  wallpaper_url: '/api/servers/7/wallpaper',
  wallpaper_version: 'custom-12',
} as unknown as Server

function karte(server: Server = KARTE) {
  return render(
    <MemoryRouter>
      <ServerCard server={server} gameLabel="Project Zomboid" />
    </MemoryRouter>,
  )
}

describe('ServerCard Titelbild-Blitzstart', () => {
  beforeEach(() => {
    vi.mocked(vorladenBildquelle).mockClear()
  })

  it('lädt das Titelbild beim Hovern mit niedriger Priorität vor', () => {
    karte()
    fireEvent.mouseEnter(screen.getByTestId('server-card-7'))
    expect(vorladenBildquelle).toHaveBeenCalledWith(
      '/api/servers/7/wallpaper?v=custom-12',
      'low',
    )
  })

  it('lädt beim Fokussieren vor (Tastatur)', () => {
    karte()
    fireEvent.focus(screen.getByRole('link', { name: 'Zomboid 1' }))
    expect(vorladenBildquelle).toHaveBeenCalledWith(
      '/api/servers/7/wallpaper?v=custom-12',
      'low',
    )
  })

  it('lädt ohne Titelbild nichts vor', () => {
    karte({ ...KARTE, wallpaper_url: null, wallpaper_version: null })
    fireEvent.mouseEnter(screen.getByTestId('server-card-7'))
    expect(vorladenBildquelle).not.toHaveBeenCalled()
  })

  it('führt weiter auf die Detailseite', () => {
    karte()
    expect(screen.getByRole('link', { name: 'Zomboid 1' }).getAttribute('href')).toBe('/servers/7')
  })
})

describe('ServerCard Inline-Umbenennen', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
    vi.mocked(useHasPermission).mockReturnValue(true)
  })

  it('versteckt den Stift ohne server.config.write', () => {
    vi.mocked(useHasPermission).mockReturnValue(false)
    karte()
    expect(screen.queryByTestId('server-rename-7')).not.toBeInTheDocument()
  })

  it('rendert den Stift links neben dem Favoriten-Stern', () => {
    karte()
    const pencil = screen.getByTestId('server-rename-7')
    const star = screen.getByTestId('server-favorite-7')
    expect(pencil.compareDocumentPosition(star) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('speichert einen neuen Namen per Enter via PATCH', async () => {
    const onRenamed = vi.fn()
    vi.mocked(api).mockResolvedValueOnce({ ...KARTE, name: 'Zomboid Neu' })
    render(
      <MemoryRouter>
        <ServerCard server={KARTE} gameLabel="Project Zomboid" onRenamed={onRenamed} />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByTestId('server-rename-7'))
    const input = screen.getByTestId('server-rename-input-7') as HTMLInputElement
    fireEvent.change(input, { target: { value: '  Zomboid Neu  ' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    await waitFor(() => {
      expect(api).toHaveBeenCalledWith('/servers/7', {
        method: 'PATCH',
        body: JSON.stringify({ name: 'Zomboid Neu' }),
      })
    })
    expect(onRenamed).toHaveBeenCalledWith(expect.objectContaining({ id: 7, name: 'Zomboid Neu' }))
  })

  it('bricht mit Escape ohne PATCH ab', () => {
    karte()
    fireEvent.click(screen.getByTestId('server-rename-7'))
    const input = screen.getByTestId('server-rename-input-7')
    fireEvent.change(input, { target: { value: 'Ganz anders' } })
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByTestId('server-rename-input-7')).not.toBeInTheDocument()
    expect(api).not.toHaveBeenCalled()
  })
})
