import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { AktivitaetTab } from './AktivitaetTab'
import * as socialApi from '@/api/social'

beforeAll(async () => {
  await i18n.changeLanguage('de')
})

vi.mock('@/api/social', () => ({
  getAchievements: vi.fn(),
  getStats: vi.fn(),
}))

describe('AktivitaetTab', () => {
  beforeEach(() => {
    vi.clearAllMocks()

    vi.mocked(socialApi.getAchievements).mockResolvedValue({
      total_unlocked: 1,
      total_available: 2,
      prestige_score: 10,
      achievements: [
        {
          id: 'starter_first_step',
          title: 'Erster Schritt',
          description: 'Erste erfolgreiche Anmeldung im MSM Control Panel.',
          category: 'starter',
          points: 10,
          icon: 'award',
          unlocked: true,
          unlocked_at: '2026-09-01T10:00:00Z',
          rarity_percent: 50.0,
          rarity_tier: 'common',
          rarity_text: 'Von 50% der Nutzer freigeschaltet',
        },
        {
          id: 'server_architect',
          title: 'Weltenbauer',
          description: 'Den ersten Spielserver erfolgreich aufgesetzt.',
          category: 'servers',
          points: 25,
          icon: 'server',
          unlocked: false,
          unlocked_at: null,
          rarity_percent: 5.0,
          rarity_tier: 'rare',
          rarity_text: 'Nur von 5% aller Nutzer freigeschaltet',
        },
      ],
    })

    vi.mocked(socialApi.getStats).mockResolvedValue({
      user_id: 1,
      total_achievements: 2,
      unlocked_achievements: 1,
      total_points: 35,
      earned_points: 10,
      achievements_unlocked: 1,
      active_time_seconds: 3600,
      total_activity_seconds: 3600,
      categories: {
        server_admin: 1800,
        ai_chat: 1800,
      },
      active_time_by_category: {
        server_admin: 1800,
        ai_chat: 1800,
      },
    })
  })

  it('rendert Nutzungszeit und Meilensteine ohne Gaming-Jargon', async () => {
    render(<AktivitaetTab />)

    expect(screen.getByText(i18n.t('social.profile.activityTitle'))).toBeInTheDocument()
    expect(screen.getByText(i18n.t('social.milestones.title'))).toBeInTheDocument()

    await waitFor(() => {
      expect(screen.getByText('Erster Schritt')).toBeInTheDocument()
    })
    expect(screen.getByText('Weltenbauer')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('social.milestones.pointsShort', { count: 10 }))).toBeInTheDocument()
    expect(screen.getByText(i18n.t('social.milestones.pointsShort', { count: 25 }))).toBeInTheDocument()
    expect(screen.queryByText(/Steam-Prestige/i)).not.toBeInTheDocument()
  })

  it('filtert Meilensteine nach Status', async () => {
    render(<AktivitaetTab />)

    await waitFor(() => {
      expect(screen.getByText('Erster Schritt')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: i18n.t('social.milestones.filterLocked', { count: 1 }) }))
    expect(screen.getByText('Weltenbauer')).toBeInTheDocument()
    expect(screen.queryByText('Erster Schritt')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('social.milestones.filterUnlocked', { count: 1 }) }))
    expect(screen.getByText('Erster Schritt')).toBeInTheDocument()
    expect(screen.queryByText('Weltenbauer')).not.toBeInTheDocument()
  })
})
