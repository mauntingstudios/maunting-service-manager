import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Clock } from 'lucide-react'

import {
  type AchievementsOverview,
  type UserStatsResponse,
  getAchievements,
  getStats,
} from '@/api/social'
import { Meilensteine } from '@/components/social/Meilensteine'
import { Nutzungszeit } from '@/components/social/Nutzungszeit'

/**
 * Reiter „Aktivität": Nutzungszeit nach Bereich und persönliche Meilensteine.
 *
 * Getrennt von Kontakten und Chat-Einstellungen, damit jeder Bereich in den
 * Profileinstellungen eine klare Aufgabe hat.
 */
export function AktivitaetTab() {
  const { t } = useTranslation()
  const [overview, setOverview] = useState<AchievementsOverview | null>(null)
  const [stats, setStats] = useState<UserStatsResponse | null>(null)

  useEffect(() => {
    let aktiv = true
    void Promise.all([
      getAchievements().catch(() => null),
      getStats().catch(() => null),
    ]).then(([ovData, statsData]) => {
      if (!aktiv) return
      setOverview(ovData)
      setStats(statsData)
    })
    return () => {
      aktiv = false
    }
  }, [])

  return (
    <div className="space-y-6">
      <section className="msm-card p-6" aria-labelledby="activity-time-title">
        <div className="flex items-center gap-2 mb-4">
          <Clock className="h-5 w-5 text-secondary" aria-hidden="true" />
          <h2 id="activity-time-title" className="font-headline text-title-lg font-semibold text-on-surface">
            {t('social.profile.activityTitle')}
          </h2>
        </div>
        <Nutzungszeit stats={stats} />
      </section>

      <Meilensteine
        achievements={overview?.achievements ?? []}
        freigeschaltet={overview?.total_unlocked ?? 0}
        gesamt={overview?.total_available ?? 0}
        punkte={overview?.prestige_score ?? 0}
        titel={t('social.milestones.title')}
        beschreibung={t('social.milestones.description')}
      />
    </div>
  )
}
