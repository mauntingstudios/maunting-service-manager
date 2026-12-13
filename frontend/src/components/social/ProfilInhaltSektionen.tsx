import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Award, Clock } from 'lucide-react'

import type { PublicProfileResponse } from '@/api/social'
import { Meilensteine } from '@/components/social/Meilensteine'
import { Nutzungszeit } from '@/components/social/Nutzungszeit'
import { Badge } from '@maunting/ui'

export interface ProfilInhaltSektionenProps {
  userId: number
  stats?: PublicProfileResponse['stats'] | null
  achievements?: PublicProfileResponse['achievements'] | null
  passesEnabled: boolean
  passSummary?: PublicProfileResponse['pass_summary'] | null
  activityAction?: ReactNode
  passesAction?: ReactNode
}

/**
 * Gemeinsame Profil-Sektionen fuer das oeffentliche Profil (`Benutzerprofil`)
 * und das eigene WYSIWYG-Profil (`ProfilTab`): Nutzungszeit, Meilensteine
 * und Pässe & Abzeichen im identischen `msm-panel`-Kartenrahmen.
 */
export function ProfilInhaltSektionen({
  userId,
  stats,
  achievements,
  passesEnabled,
  passSummary,
  activityAction,
  passesAction,
}: ProfilInhaltSektionenProps) {
  const { t } = useTranslation()
  const erfolge = Array.isArray(achievements) ? achievements : null
  const erfolgePunkte = erfolge
    ? erfolge.filter((a) => a.unlocked).reduce((sum, a) => sum + a.points, 0)
    : 0

  return (
    <>
      {stats && (
        <section className="msm-panel p-6" aria-labelledby="profil-zeit">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Clock className="h-5 w-5 text-secondary" aria-hidden="true" />
              <h2 id="profil-zeit" className="font-headline text-title-lg font-semibold text-on-surface">
                {t('social.profile.activityTitle')}
              </h2>
            </div>
            {activityAction}
          </div>
          <Nutzungszeit stats={stats} />
        </section>
      )}

      {erfolge && erfolge.length > 0 && (
        <Meilensteine
          key={userId}
          cardClassName="msm-panel"
          achievements={erfolge}
          freigeschaltet={stats?.unlocked_achievements ?? erfolge.filter((a) => a.unlocked).length}
          gesamt={stats?.total_achievements ?? erfolge.length}
          punkte={stats?.earned_points ?? erfolgePunkte}
          titel={t('social.profile.achievementsTitle')}
          startFilter={erfolge.some((a) => a.unlocked) ? 'unlocked' : 'all'}
        />
      )}

      {passesEnabled && passSummary && (
        <section className="msm-panel p-6 space-y-4" aria-labelledby="profil-passes">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Award className="h-5 w-5 text-secondary" aria-hidden="true" />
              <h2 id="profil-passes" className="font-headline text-title-lg font-semibold text-on-surface">
                {t('social.profile.passesTitle')}
              </h2>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {passSummary.member_since_season && (
                <Badge variant="info">
                  {t('social.profile.passesSinceSeason', { season: passSummary.member_since_season })}
                </Badge>
              )}
              <Badge variant="default">
                {t('social.profile.passesCompleted', { count: passSummary.completed_passes_count })}
              </Badge>
              {passSummary.active_passes_count > 0 && (
                <Badge variant="success">
                  {t('social.profile.passesActive', { count: passSummary.active_passes_count })}
                </Badge>
              )}
              <Badge variant="default">
                {t('social.profile.passesRewardsCount', { count: passSummary.earned_rewards_count })}
              </Badge>
              {passesAction}
            </div>
          </div>

          {passSummary.badges.length > 0 && (
            <div className="space-y-2 border-t border-outline-variant/25 pt-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('social.profile.passesBadgesTitle')}
              </h3>
              <div className="flex flex-wrap gap-2">
                {passSummary.badges.map((badge) => (
                  <span
                    key={badge.reward_id}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-outline-variant/35 bg-surface-container-high/70 px-3 py-1.5 text-xs font-medium text-on-surface"
                  >
                    <Award className="h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                    <span>{badge.reward_label}</span>
                    <span className="text-on-surface-variant">· {badge.season_name}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
        </section>
      )}
    </>
  )
}
