import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { AiTab } from './AiTab'

vi.mock('./AiProvidersSettings', () => ({ AiProvidersSettings: () => <div data-testid="providers" /> }))
vi.mock('./AiRouterSettingsCard', () => ({ AiRouterSettingsCard: () => null }))
vi.mock('./AiWorkerSettings', () => ({ AiWorkerSettings: () => null }))
vi.mock('./AiContextSettings', () => ({ AiContextSettings: () => null }))
vi.mock('./AiMemorySearchSettings', () => ({ AiMemorySearchSettings: () => null }))
vi.mock('./AiCostSettings', () => ({ AiCostSettings: () => null }))
vi.mock('./AiGuardianSettings', () => ({ AiGuardianSettings: () => null }))
vi.mock('./AiWebSearchSettings', () => ({
  AiWebSearchSettings: ({ onOpenSearchEngineTab }: { onOpenSearchEngineTab?: () => void }) => (
    <button type="button" data-testid="open-search-engine" onClick={onOpenSearchEngineTab}>
      Suchmaschine öffnen
    </button>
  ),
}))
vi.mock('./AiSatelliteSettings', () => ({ AiSatelliteSettings: () => null }))
vi.mock('./AiMapTilerSettings', () => ({ AiMapTilerSettings: () => null }))
vi.mock('./AiTomTomSettings', () => ({ AiTomTomSettings: () => null }))
vi.mock('./AiLearningSettings', () => ({ AiLearningSettings: () => null }))
vi.mock('./AiUsageSettings', () => ({ AiUsageSettings: () => <div data-testid="usage" /> }))
vi.mock('@/components/passes/PassActiveQuotaBanner', () => ({
  PassActiveQuotaBanner: ({ scope }: { scope?: string }) => (
    <div data-testid="pass-banner" data-scope={scope ?? 'default'} />
  ),
}))
vi.mock('@/components/ai/AiSkillManager', () => ({
  AiSkillManager: ({ scope }: { scope: { kind: string } }) => (
    <div data-testid="skills" data-scope={scope.kind} />
  ),
}))
vi.mock('@/components/ai/AiMemoryManager', () => ({
  AiMemoryManager: ({ scope }: { scope: { kind: string } }) => (
    <div data-testid="memory" data-scope={scope.kind} />
  ),
}))

const permissions = vi.fn((_key: string): boolean => true)
vi.mock('@/hooks/useHasPermission', () => ({
  useHasPermission: (key: string) => permissions(key),
}))

describe('AiTab', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    usePublicSettingsStore.setState({ passes_enabled: false })
    permissions.mockReturnValue(true)
  })

  it('verlinkt im Reiter Limits bei deaktiviertem Pass auf die zentrale Rollenverwaltung', () => {
    render(<MemoryRouter><AiTab initialTab="limits" /></MemoryRouter>)
    expect(screen.getByText(i18n.t('aiSettings.movedToRolesHint'))).toBeInTheDocument()
    expect(screen.getByRole('link', { name: i18n.t('aiSettings.openRolesLink') })).toHaveAttribute('href', '/roles')
  })

  it('zeigt im Reiter Limits bei aktivem Pass den Pass-Hinweis', () => {
    usePublicSettingsStore.setState({ passes_enabled: true })
    render(<MemoryRouter><AiTab initialTab="limits" /></MemoryRouter>)
    expect(screen.getByTestId('pass-banner')).toHaveAttribute('data-scope', 'ai')
    expect(screen.queryByRole('link', { name: i18n.t('aiSettings.openRolesLink') })).toBeNull()
  })

  it('rendert Skills und Memory im Reiter Features panelweit', () => {
    render(<MemoryRouter><AiTab initialTab="features" /></MemoryRouter>)
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('aiSettings.featureSections.skills') }))
    expect(screen.getByTestId('skills')).toHaveAttribute('data-scope', 'panel')
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('aiSettings.featureSections.memory') }))
    expect(screen.getByTestId('memory')).toHaveAttribute('data-scope', 'panel')
  })

  it('wechselt aus Integrationen direkt in den Tab Suchmaschine', () => {
    render(<MemoryRouter><AiTab initialTab="features" /></MemoryRouter>)
    fireEvent.click(screen.getByTestId('open-search-engine'))
    expect(screen.getByRole('tab', { name: i18n.t('settings.tabs.searchEngine') }))
      .toHaveAttribute('aria-selected', 'true')
  })

  it('wechselt zwischen Reitern und sperrt ohne Leserecht', () => {
    const { unmount } = render(<MemoryRouter><AiTab /></MemoryRouter>)
    expect(screen.getByTestId('providers')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('aiSettings.subtabs.usage') }))
    expect(screen.getByTestId('usage')).toBeInTheDocument()
    unmount()

    permissions.mockReturnValue(false)
    render(<MemoryRouter><AiTab /></MemoryRouter>)
    expect(screen.getByText(i18n.t('aiSettings.noPermission'))).toBeInTheDocument()
  })
})
