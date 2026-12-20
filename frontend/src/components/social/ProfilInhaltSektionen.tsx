import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Clock } from 'lucide-react'

import type { PublicProfileResponse } from '@/api/social'
import { Meilensteine } from '@/components/social/Meilensteine'
import { Nutzungszeit } from '@/components/social/Nutzungszeit'
import { PassPlanIcon } from '@/components/passes/PassPlanIcon'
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
 * Gemeinsame Profil-Sektionen für das öffentliche Profil (`Benutzerprofil`)
 * und das eigene WYSIWYG-Profil (`ProfilTab`): Nutzungszeit, Meilensteine
 * und aktuelle Pass-Mitgliedschaft im identischen `msm-panel`-Kartenrahmen.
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
        <section className="msm-panel p-6 space-y-3" aria-labelledby="profil-passes">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <PassPlanIcon
                iconUrl={passSummary.icon_url}
                planSlug={passSummary.plan_slug}
                planName={passSummary.plan_name}
                size="sm"
                iconClassName="h-5 w-5 text-secondary"
                decorative
              />
              <h2 id="profil-passes" className="font-headline text-title-lg font-semibold text-on-surface">
                {passSummary.brand_name}
              </h2>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={passSummary.is_paid ? 'success' : 'default'}>
                {passSummary.plan_name}
              </Badge>
              {passSummary.badge_text && (
                <Badge variant="info">{passSummary.badge_text}</Badge>
              )}
              {passesAction}
            </div>
          </div>
        </section>
      )}
    </>
  )
}
