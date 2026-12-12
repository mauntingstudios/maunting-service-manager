import { useTranslation } from 'react-i18next'
import { Copy, ShieldAlert } from 'lucide-react'
import { Badge, Button, Zustandsflaeche } from '@maunting/ui'
import type { PassCollectionResponse } from '@/api/passes'
import { toast } from '@/stores/toastStore'
import { renderPassRewardIcon, summarizeRewardValue } from './passHelpers'

export function PassCollectionPanel({ collection }: { collection: PassCollectionResponse }) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'

  const metrics = [
    {
      label: t('passes.collection.memberSince'),
      value: collection.member_since_season || t('passes.collection.memberSinceEmpty'),
    },
    {
      label: t('passes.collection.completedPasses'),
      value: String(collection.completed_passes_count),
    },
    {
      label: t('passes.collection.vaultBonus'),
      value: `+${collection.total_vault_bonus_mb} MB`,
    },
    {
      label: t('passes.collection.aiBonus'),
      value: `+${collection.total_ai_bonus_mb} MB`,
    },
    {
      label: t('passes.collection.accountLevel'),
      value: String(collection.account_level.account_level),
    },
  ]

  const copyCode = (code: string) => {
    void navigator.clipboard?.writeText(code)
    toast.success(t('passes.collection.copiedCode'))
  }

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        {metrics.map((m) => (
          <div
            key={m.label}
            className="msm-card rounded-2xl border border-outline-variant/35 bg-surface-container-low/80 p-4"
          >
            <p className="text-xs text-on-surface-variant">{m.label}</p>
            <p className="mt-1 font-headline text-lg font-bold text-on-surface tabular-nums truncate">
              {m.value}
            </p>
          </div>
        ))}
      </div>

      <section className="space-y-3" aria-labelledby="pass-collection-rewards-heading">
        <h3
          id="pass-collection-rewards-heading"
          className="font-headline text-base font-semibold text-on-surface"
        >
          {t('passes.collection.rewardsHeading')}
        </h3>

        {collection.rewards.length === 0 ? (
          <Zustandsflaeche
            art="leer"
            titel={t('passes.collection.rewardsHeading')}
            text={t('passes.collection.empty')}
          />
        ) : (
          <div className="space-y-2.5">
            {collection.rewards.map((reward) => {
              const isRevoked = reward.status === 'revoked'
              const valueHint = summarizeRewardValue(reward.reward_type, reward.reward_value)
              return (
                <div
                  key={reward.id}
                  data-testid={`pass-collection-reward-${reward.id}`}
                  className={`msm-card flex flex-col gap-3 rounded-2xl border p-4 sm:flex-row sm:items-center sm:justify-between ${
                    isRevoked
                      ? 'border-status-destructive/35 bg-status-destructive/5'
                      : 'border-outline-variant/35 bg-surface-container-low/80'
                  }`}
                >
                  <div className="flex min-w-0 items-start gap-3">
                    <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl border border-outline-variant/35 bg-surface-container-high text-primary">
                      {renderPassRewardIcon(null, reward.reward_type, 'h-5 w-5')}
                    </span>
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-headline text-sm font-semibold text-on-surface">
                          {reward.reward_label}
                        </span>
                        <Badge variant="default">
                          {t(`passes.rewardTypes.${reward.reward_type}`, {
                            defaultValue: reward.reward_type,
                          })}
                        </Badge>
                        {isRevoked && (
                          <Badge variant="destructive">
                            <ShieldAlert className="mr-1 h-3 w-3" aria-hidden="true" />
                            {t('passes.collection.revokedBadge')}
                          </Badge>
                        )}
                      </div>
                      <p className="text-xs text-on-surface-variant">
                        {reward.pass_title} · {reward.season_name} ·{' '}
                        {new Date(reward.granted_at).toLocaleDateString(locale)}
                        {valueHint && !reward.coupon_code ? ` · ${valueHint}` : ''}
                      </p>
                      {isRevoked && reward.revoked_reason && (
                        <p className="text-xs font-medium text-status-destructive">
                          {t('passes.collection.revokedReason', { reason: reward.revoked_reason })}
                        </p>
                      )}
                    </div>
                  </div>

                  {reward.coupon_code && (
                    <div className="flex shrink-0 flex-wrap items-center gap-2">
                      <span className="rounded-lg border border-outline-variant/40 bg-surface-container-high px-2.5 py-1 font-mono text-xs font-semibold text-primary">
                        {reward.coupon_code}
                      </span>
                      {reward.coupon_redeemed !== null && reward.coupon_redeemed !== undefined && (
                        <Badge variant={reward.coupon_redeemed ? 'default' : reward.coupon_active ? 'success' : 'warning'}>
                          {reward.coupon_redeemed
                            ? t('passes.collection.couponRedeemed')
                            : reward.coupon_active
                              ? t('passes.collection.couponActive')
                              : t('passes.collection.couponInactive')}
                        </Badge>
                      )}
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        onClick={() => copyCode(reward.coupon_code!)}
                        aria-label={t('passes.collection.copyCode')}
                        className="gap-1.5"
                      >
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t('passes.collection.copyCode')}</span>
                      </Button>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}
