import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { usePermissionsStore } from '@/stores/permissionsStore'

vi.mock('@/pages/Docs', () => ({ Docs: () => <div data-testid="hilfe-index" /> }))
vi.mock('@/pages/docs/BlueprintsDocs', () => ({ BlueprintsDocs: () => <div data-testid="hilfe-blueprints" /> }))
vi.mock('@/pages/docs/OAuthDocs', () => ({ OAuthDocs: () => <div data-testid="hilfe-oauth" /> }))
vi.mock('@/pages/docs/SelfHostingDocs', () => ({ SelfHostingDocs: () => <div data-testid="hilfe-self-hosting" /> }))
vi.mock('@/pages/docs/HosterApiDocs', () => ({ HosterApiDocs: () => <div data-testid="hilfe-hoster-api" /> }))
vi.mock('@/pages/docs/PassesDocs', () => ({ PassesDocs: () => <div data-testid="hilfe-passes" /> }))
vi.mock('@/pages/docs/MonitoringDocs', () => ({ MonitoringDocs: () => <div data-testid="hilfe-monitoring" /> }))
vi.mock('@/pages/docs/TroubleshootingDocs', () => ({ TroubleshootingDocs: () => <div data-testid="hilfe-troubleshooting" /> }))

import { HilfeBereich, istHilfeRoute } from './HilfeBereich'

function zeige(pfad: string) {
  return render(
    <MemoryRouter initialEntries={[pfad]}>
      <Routes>
        <Route path="/*" element={<HilfeBereich />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('HilfeBereich', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    usePermissionsStore.setState({
      me: { is_owner: true, role_id: null, role_name: null, global_keys: [], server_keys: {} },
      isLoading: false,
      error: null,
    })
  })

  it.each([
    ['/docs', 'hilfe-index'],
    ['/docs/blueprints', 'hilfe-blueprints'],
    ['/docs/oauth', 'hilfe-oauth'],
    ['/docs/self-hosting', 'hilfe-self-hosting'],
    ['/docs/hoster-api', 'hilfe-hoster-api'],
    ['/docs/passes', 'hilfe-passes'],
    ['/docs/monitoring', 'hilfe-monitoring'],
    ['/docs/troubleshooting', 'hilfe-troubleshooting'],
  ])('zeigt unter %s die Dokumentationsseite %s', async (pfad, testid) => {
    zeige(pfad)
    expect(await screen.findByTestId(testid)).toBeInTheDocument()
  })

  it('erlaubt /docs für normale Nutzer ohne Doku-Recht, blockiert aber /docs/*-Unterseiten', async () => {
    usePermissionsStore.setState({
      me: { is_owner: false, role_id: 2, role_name: 'User', global_keys: [], server_keys: {} },
      isLoading: false,
      error: null,
    })

    const { unmount } = zeige('/docs')
    expect(await screen.findByTestId('hilfe-index')).toBeInTheDocument()
    unmount()

    zeige('/docs/blueprints')
    expect(await screen.findByText(i18n.t('routes.forbiddenTitle'))).toBeInTheDocument()
    expect(screen.queryByTestId('hilfe-blueprints')).toBeNull()
  })

  it('führt einen unbekannten Hilfe-Pfad zur Übersicht der Hilfe', async () => {
    zeige('/docs/gibt-es-nicht')
    expect(await screen.findByTestId('hilfe-index')).toBeInTheDocument()
  })

  it('erkennt die Hilfe-Pfade für Wiederherstellung und Navigation', () => {
    for (const pfad of ['/docs', '/docs/blueprints', '/docs/self-hosting']) {
      expect(istHilfeRoute(pfad), pfad).toBe(true)
    }
    for (const pfad of ['/', '/dokumente', '/einstellungen', '/docsx']) {
      expect(istHilfeRoute(pfad), pfad).toBe(false)
    }
  })
})
