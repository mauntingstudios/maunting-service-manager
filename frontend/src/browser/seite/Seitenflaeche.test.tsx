import { MemoryRouter } from 'react-router-dom'
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { invokeMock } = vi.hoisted(() => ({
  invokeMock: vi.fn(async () => null),
}))

vi.mock('@tauri-apps/api/core', () => ({
  invoke: invokeMock,
}))

vi.mock('../services/ueberdeckung', () => ({
  bilderEntfernen: vi.fn(),
  useStandbild: Object.assign(() => ({}), {
    getState: () => ({ bilder: {} }),
  }),
}))

const { useTabsStore } = await import('../services/tabsStore')
const { Seitenflaeche } = await import('./Seitenflaeche')

describe('Seitenflaeche Fehlerzustand', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        disconnect() {}
        unobserve() {}
      },
    )
    invokeMock.mockClear()
    ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
    const tabId = useTabsStore.getState().aktivId!
    useTabsStore.setState((s) => ({
      tabs: s.tabs.map((t) =>
        t.id === tabId
          ? {
              ...t,
              url: 'https://beispiel.de/',
              fehler: 'webviewUmgebung',
              nativDa: false,
            }
          : t,
      ),
    }))
  })

  it('zeigt bei WebView2-Umgebungsfehler Neu laden und Browser neu starten', () => {
    render(
      <MemoryRouter>
        <Seitenflaeche />
      </MemoryRouter>,
    )

    expect(screen.getByText('Browserbereich konnte nicht gestartet werden')).toBeInTheDocument()
    const neustart = screen.getByRole('button', { name: 'Browser neu starten' })
    expect(neustart).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Neu laden' })).toBeInTheDocument()

    fireEvent.click(neustart)
    expect(invokeMock).toHaveBeenCalledWith('fenster_aktion', { aktion: 'neustarten' })
  })
})
