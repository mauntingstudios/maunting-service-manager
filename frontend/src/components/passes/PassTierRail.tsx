import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Ban, CheckCircle2, Gift, Lock } from 'lucide-react'
import { Badge, Button, Zustandsflaeche } from '@maunting/ui'
import type { PassTierResponse } from '@/api/passes'
import { renderPassRewardIcon, summarizeRewardValue } from './passHelpers'

export interface PassTierRailProps {
  tiers: PassTierResponse[]
  userLevel: number
  hasPaid: boolean
  claimingTierId: number | null
  onClaimTier: (tierId: number) => void
}

interface TierCardProps {
  tier: PassTierResponse
  userLevel: number
  hasPaid: boolean
  claiming: boolean
  onClaim: () => void
}

function TierCard({ tier, userLevel, hasPaid, claiming, onClaim }: TierCardProps) {
  const { t } = useTranslation()
  const valueHint = summarizeRewardValue(tier.reward_type, tier.reward_value)
  const needsPaid = tier.track === 'paid' && !hasPaid
  const levelReached = userLevel >= tier.level

  const statusBadge = tier.revoked ? (
    <Badge variant="destructive">{t('passes.tiers.revoked')}</Badge>
  ) : tier.claimed ? (
    <Badge variant="success">{t('passes.tiers.claimed')}</Badge>
  ) : tier.claimable ? (
    <Badge variant="info">{t('passes.tiers.claimable')}</Badge>
  ) : needsPaid && levelReached ? (
    <Badge variant="warning">{t('passes.tiers.paidRequired')}</Badge>
  ) : (
    <Badge variant="default">{t('passes.tiers.locked')}</Badge>
  )

  return (
    <div
      data-testid={`pass-tier-card-${tier.id}`}
      className={`flex flex-col justify-between gap-2.5 rounded-xl border p-3.5 transition-colors ${
        tier.claimable
          ? 'border-primary/50 bg-primary/10'
          : tier.revoked
            ? 'border-status-destructive/30 bg-status-destructive/5 opacity-80'
            : tier.claimed
              ? 'border-status-success/30 bg-surface-container/80'
              : 'border-outline-variant/30 bg-surface-container-low/75 opacity-80'
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-outline-variant/35 bg-surface-container-high text-primary">
            {renderPassRewardIcon(tier.icon_name, tier.reward_type)}
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={tier.track === 'paid' ? 'warning' : 'default'}>
                {tier.track === 'paid' ? t('passes.tiers.trackPaid') : t('passes.tiers.trackFree')}
              </Badge>
              {statusBadge}
            </div>
            <p className="mt-1 truncate text-sm font-semibold text-on-surface">
              {tier.reward_label}
            </p>
          </div>
        </div>
      </div>

      <div className="flex items-center justify-between gap-2 pt-1">
        <span className="truncate text-xs text-on-surface-variant">
          {valueHint ?? t(`passes.rewardTypes.${tier.reward_type}`, { defaultValue: tier.reward_type })}
        </span>

        {tier.claimable ? (
          <Button
            type="button"
            size="sm"
            variant="primary"
            disabled={claiming}
            onClick={onClaim}
            className="shrink-0 gap-1"
          >
            <Gift className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t('passes.actions.claim')}</span>
          </Button>
        ) : tier.revoked ? (
          <Ban className="h-4 w-4 shrink-0 text-status-destructive" aria-hidden="true" />
        ) : tier.claimed ? (
          <CheckCircle2 className="h-4 w-4 shrink-0 text-status-success" aria-hidden="true" />
        ) : (
          <Lock className="h-4 w-4 shrink-0 text-on-surface-variant/60" aria-hidden="true" />
        )}
      </div>
    </div>
  )
}

export function PassTierRail({
  tiers,
  userLevel,
  hasPaid,
  claimingTierId,
  onClaimTier,
}: PassTierRailProps) {
  const { t } = useTranslation()

  const groupedByLevel = useMemo(() => {
    const map = new Map<number, { free?: PassTierResponse; paid?: PassTierResponse }>()
    for (const tier of tiers) {
      const entry = map.get(tier.level) ?? {}
      if (tier.track === 'free') entry.free = tier
      else entry.paid = tier
      map.set(tier.level, entry)
    }
    return Array.from(map.entries()).sort((a, b) => a[0] - b[0])
  }, [tiers])

  return (
    <section className="space-y-3" aria-labelledby="pass-tiers-heading">
      <div className="flex items-center justify-between gap-2">
        <h3 id="pass-tiers-heading" className="font-headline text-base font-semibold text-on-surface">
          {t('passes.tiers.heading')}
        </h3>
      </div>

      {groupedByLevel.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('passes.tiers.heading')}
          text={t('passes.tiers.empty')}
        />
      ) : (
        <div className="msm-shop-rail">
          {groupedByLevel.map(([level, pair]) => {
            const reached = userLevel >= level
            const hasClaimable = Boolean(pair.free?.claimable || pair.paid?.claimable)
            return (
              <div
                key={level}
                className="flex flex-col gap-2.5 rounded-2xl border border-outline-variant/35 bg-surface-container-low/70 p-3 backdrop-blur-md"
              >
                <div className="flex items-center justify-between gap-2 border-b border-outline-variant/25 pb-2">
                  <span className="font-headline text-sm font-bold text-on-surface">
                    {t('passes.tiers.levelLabel', { level })}
                  </span>
                  {!reached ? (
                    <Badge variant="default">{t('passes.tiers.locked')}</Badge>
                  ) : hasClaimable ? (
                    <Badge variant="info">{t('passes.tiers.claimable')}</Badge>
                  ) : (
                    <CheckCircle2 className="h-4 w-4 text-status-success" aria-hidden="true" />
                  )}
                </div>

                {pair.free && (
                  <TierCard
                    tier={pair.free}
                    userLevel={userLevel}
                    hasPaid={hasPaid}
                    claiming={claimingTierId === pair.free.id}
                    onClaim={() => onClaimTier(pair.free!.id)}
                  />
                )}
                {pair.paid && (
                  <TierCard
                    tier={pair.paid}
                    userLevel={userLevel}
                    hasPaid={hasPaid}
                    claiming={claimingTierId === pair.paid.id}
                    onClaim={() => onClaimTier(pair.paid!.id)}
                  />
                )}
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
