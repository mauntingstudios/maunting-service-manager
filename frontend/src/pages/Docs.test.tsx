import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { Docs } from './Docs'
import { usePermissionsStore } from '@/stores/permissionsStore'

vi.mock('@/hooks/usePublicLegalSettings', () => ({
  usePublicLegalSettings: () => ({
    imprint_enabled: true,
    imprint_url: 'https://example.invalid/imprint',
  }),
}))

function zeigeDocs() {
  return render(
    <MemoryRouter>
      <Docs />
    </MemoryRouter>,
  )
}

describe('Docs', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    usePermissionsStore.setState({ me: null, isLoading: false, error: null })
  })

  it('zeigt normalen Nutzern ohne Doku-Recht nur Rechtliches (Datenschutz & Impressum)', () => {
    usePermissionsStore.setState({
      me: { is_owner: false, role_id: 2, role_name: 'Kunde', global_keys: ['ai.chat.use'], server_keys: {} },
      isLoading: false,
      error: null,
    })

    zeigeDocs()

    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.helpTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.legalTitle') })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: i18n.t('docsIndex.privacyLink') })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: i18n.t('docsIndex.imprintLink') })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: i18n.t('docsIndex.blueprintsTitle') })).toBeNull()
    expect(screen.queryByRole('heading', { name: i18n.t('docsIndex.selfHostingTitle') })).toBeNull()
    expect(screen.queryByRole('heading', { name: i18n.t('docsIndex.passesTitle') })).toBeNull()
  })

  it('zeigt alle Dokumentationskarten mit panel.docs.read oder Betreiberrechten', () => {
    usePermissionsStore.setState({
      me: { is_owner: false, role_id: 3, role_name: 'Doku', global_keys: ['panel.docs.read'], server_keys: {} },
      isLoading: false,
      error: null,
    })

    zeigeDocs()

    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.title') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.blueprintsTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.oauthTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.selfHostingTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.hosterApiTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.passesTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.monitoringTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.troubleshootingTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('docsIndex.legalTitle') })).toBeInTheDocument()
  })
})
