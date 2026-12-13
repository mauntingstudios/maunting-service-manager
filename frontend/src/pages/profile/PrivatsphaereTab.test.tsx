import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as socialApi from '@/api/social'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { PrivatsphaereTab } from './PrivatsphaereTab'

vi.mock('@/api/social', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/social')>()
  return {
    ...actual,
    updatePrivacy: vi.fn(),
  }
})

const t = (key: string) => i18n.t(key)

function setUser(overrides: Partial<ReturnType<typeof useAuthStore.getState>['user']> = {}) {
  useAuthStore.setState({
    user: {
      id: 1,
      username: 'test-user',
      email: 'test-user@example.invalid',
      is_owner: false,
      is_active: true,
      email_verified: true,
      two_factor_enabled: false,
      email_notifications: false,
      ai_notifications: false,
      role_id: null,
      created_at: '2026-08-28T00:00:00Z',
      social_privacy: 'friends',
      social_show_info: true,
      social_show_activity: true,
      social_show_achievements: true,
      social_show_passes: true,
      ...overrides,
    },
  })
}

describe('PrivatsphaereTab', () => {
  beforeEach(async () => {
    vi.clearAllMocks()
    await i18n.changeLanguage('de')
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: true })
    setUser()
  })

  it('sagt neben der Profil-Sichtbarkeit, dass Anrufe Freunden vorbehalten bleiben', () => {
    render(<PrivatsphaereTab />)

    expect(screen.getByText(t('profile.privacyCallsFriendsOnly'))).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: t('social.privacy.receipts') })).toBeInTheDocument()
  })

  it('schaltet einzelne Profilbereiche über Switch-Schalter um', async () => {
    vi.mocked(socialApi.updatePrivacy).mockResolvedValue({
      ok: true,
      social_privacy: 'friends',
      social_show_info: true,
      social_show_activity: false,
      social_show_achievements: true,
    })

    render(<PrivatsphaereTab />)

    const activitySwitch = screen.getByRole('switch', {
      name: t('profile.privacySections.activityLabel'),
    })
    expect(activitySwitch).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(activitySwitch)

    await waitFor(() => {
      expect(socialApi.updatePrivacy).toHaveBeenCalledWith({ social_show_activity: false })
    })
    expect(useAuthStore.getState().user?.social_show_activity).toBe(false)
  })

  it('deaktiviert Bereichs-Schalter, wenn das Profil auf Privat steht', () => {
    setUser({ social_privacy: 'private' })
    render(<PrivatsphaereTab />)

    expect(screen.getByText(t('profile.privacySections.privateHint'))).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: t('profile.privacySections.infoLabel') })).toBeDisabled()
    expect(screen.getByRole('switch', { name: t('profile.privacySections.activityLabel') })).toBeDisabled()
    expect(screen.getByRole('switch', { name: t('profile.privacySections.achievementsLabel') })).toBeDisabled()
    expect(screen.getByRole('switch', { name: t('profile.privacySections.passesLabel') })).toBeDisabled()
  })

  it('schaltet social_show_passes um und blendet es bei deaktiviertem Pass-Modul aus', async () => {
    vi.mocked(socialApi.updatePrivacy).mockResolvedValue({
      ok: true,
      social_privacy: 'friends',
      social_show_passes: false,
    })

    const { unmount } = render(<PrivatsphaereTab />)
    const passesSwitch = screen.getByRole('switch', {
      name: t('profile.privacySections.passesLabel'),
    })
    fireEvent.click(passesSwitch)
    await waitFor(() => {
      expect(socialApi.updatePrivacy).toHaveBeenCalledWith({ social_show_passes: false })
    })
    unmount()

    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: false })
    render(<PrivatsphaereTab />)
    expect(screen.queryByRole('switch', { name: t('profile.privacySections.passesLabel') })).toBeNull()
  })
})
