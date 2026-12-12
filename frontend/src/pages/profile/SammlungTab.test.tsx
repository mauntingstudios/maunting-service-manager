import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { SammlungTab } from './SammlungTab'

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    getPassCollection: vi.fn(),
  }
})

describe('SammlungTab (Profileinstellungen)', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: true,
      default_pass_name: 'Maunting Pass',
    })
  })

  it('zeigt verdiente Belohnungen, Coupon-Codes und widerrufene Eintraege', async () => {
    vi.mocked(passesApi.getPassCollection).mockResolvedValue({
      member_since_season: 'Season 1',
      completed_passes_count: 2,
      total_vault_bonus_mb: 1024,
      total_ai_bonus_mb: 512,
      account_level: {
        account_level: 4,
        earned_points: 350,
        current_level_points: 50,
        next_level_points: 100,
      },
      rewards: [
        {
          id: 501,
          user_id: 1,
          pass_id: 1,
          pass_tier_id: 10,
          season_name: 'Season 1',
          pass_title: 'Season 1 Pass',
          reward_type: 'coupon',
          reward_label: '10% Rabatt',
          reward_value: null,
          granted_at: '2026-12-05T12:00:00Z',
          revoked_at: null,
          revoked_by: null,
          revoked_reason: null,
          status: 'active',
          coupon_id: 77,
          coupon_code: 'PASS-1-2-ABCD',
          coupon_active: true,
          coupon_redeemed: false,
        },
        {
          id: 502,
          user_id: 1,
          pass_id: 1,
          pass_tier_id: 11,
          season_name: 'Season 1',
          pass_title: 'Season 1 Pass',
          reward_type: 'badge',
          reward_label: 'Entzogenes Abzeichen',
          reward_value: null,
          granted_at: '2026-12-04T12:00:00Z',
          revoked_at: '2026-12-06T12:00:00Z',
          revoked_by: 9,
          revoked_reason: 'Rückbuchung',
          status: 'revoked',
        },
      ],
    })

    render(
      <MemoryRouter>
        <SammlungTab />
      </MemoryRouter>,
    )

    expect(await screen.findByText('PASS-1-2-ABCD')).toBeInTheDocument()
    expect(screen.getByText('+1024 MB')).toBeInTheDocument()
    expect(screen.getByText('+512 MB')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('passes.collection.revokedBadge'))).toBeInTheDocument()
    expect(screen.getByText(i18n.t('passes.collection.revokedReason', { reason: 'Rückbuchung' }))).toBeInTheDocument()
  })

  it('fragt bei deaktiviertem Pass-Modul keine Sammlung ab (Negativtest)', async () => {
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: false })
    render(
      <MemoryRouter>
        <SammlungTab />
      </MemoryRouter>,
    )

    expect(await screen.findByText(i18n.t('passes.emptyHint'))).toBeInTheDocument()
    expect(passesApi.getPassCollection).not.toHaveBeenCalled()
  })
})
