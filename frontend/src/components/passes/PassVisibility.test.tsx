import { fireEvent, render, screen, renderHook } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { PassDashboardCard } from './PassDashboardCard'
import { DashboardReiter } from '@/components/layout/DashboardReiter'
import { useSichtbareModule } from '@/browser/leiste/eintraege'
import { useSitzung } from '@/browser/services/sitzung'
import { useAuthStore } from '@/stores/authStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'

const getPassesOverviewMock = vi.fn()
vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    getPassesOverview: (...args: unknown[]) => getPassesOverviewMock(...args),
  }
})

function setGlobalKeys(global_keys: string[]) {
  useAuthStore.setState({
    isAuthenticated: true,
    user: { id: 2, username: 'mod', is_owner: false } as never,
  })
  usePermissionsStore.setState({
    isLoading: false,
    error: null,
    me: { is_owner: false, role_id: 2, role_name: 'PassAdmin', global_keys, server_keys: {} } as never,
  })
  usePublicSettingsStore.setState({
    ...DEFAULT_PUBLIC_SETTINGS,
    passes_enabled: true,
    shop_enabled: false,
    isLoading: false,
    error: null,
  })
}

describe('Pass-Einstieg Sichtbarkeit (#13)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getPassesOverviewMock.mockResolvedValue({
      brand_name: 'MSM Pass',
      current_plan: {
        id: 1,
        slug: 'free',
        name: 'Free',
        is_default_free: true,
        ai_monthly_token_limit: 100000,
        vault_quota_mb: 1024,
        max_active_lifetime_servers: 0,
      },
    })
  })

  it('blendet PassDashboardCard ohne passes.use aus (auch mit passes.manage)', () => {
    setGlobalKeys(['passes.manage'])
    render(
      <MemoryRouter>
        <PassDashboardCard />
      </MemoryRouter>,
    )
    expect(screen.queryByTestId('dashboard-pass-card')).toBeNull()
    expect(getPassesOverviewMock).not.toHaveBeenCalled()
  })

  it('blendet den Pass-Reiter in DashboardReiter ohne passes.use aus', () => {
    setGlobalKeys(['passes.manage'])
    render(
      <MemoryRouter initialEntries={['/']}>
        <DashboardReiter />
      </MemoryRouter>,
    )
    expect(screen.queryByRole('tab', { name: /Pass/i })).toBeNull()
    const mehr = screen.queryByRole('button', { name: /Mehr/i })
    if (mehr) {
      fireEvent.click(mehr)
      expect(screen.queryByText(/Pass/i)).toBeNull()
    }
  })

  it('zeigt den Pass-Reiter in DashboardReiter mit passes.use an', () => {
    setGlobalKeys(['passes.use'])
    render(
      <MemoryRouter initialEntries={['/']}>
        <DashboardReiter />
      </MemoryRouter>,
    )
    const mehr = screen.getByRole('button', { name: /Mehr/i })
    fireEvent.click(mehr)
    expect(screen.getByText(/Pass/i)).toBeInTheDocument()
  })

  it('blendet das Pass-Modul in der Browser-Leiste ohne passes.use aus', () => {
    setGlobalKeys(['passes.manage'])
    useSitzung.setState({ stand: 'an' } as never)
    const { result } = renderHook(() => useSichtbareModule())
    expect(result.current.has('paesse')).toBe(false)

    setGlobalKeys(['passes.use'])
    const { result: withUse } = renderHook(() => useSichtbareModule())
    expect(withUse.current.has('paesse')).toBe(true)
  })
})
