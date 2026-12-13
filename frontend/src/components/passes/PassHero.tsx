import { useTranslation } from 'react-i18next'
import { CalendarClock, CheckCircle2, Flame, Gift, Layers, Sparkles, Unlock } from 'lucide-react'
import { Badge, Button, ProgressBar } from '@maunting/ui'
import type { PassDetailResponse, PassOrderKind, PassTierResponse } from '@/api/passes'
import { Avatar } from '@/components/app/Avatar'
import { CosmeticPreview } from '@/components/cosmetics/CosmeticPreview'
import { useAuthStore } from '@/stores/authStore'
import {
  computePassXpProgress,
  formatPassRemainingTime,
  parseInstantPerks,
  renderPassRewardIcon,
  summarizeRewardValue,
} from './passHelpers'

export interface PassHeroProps {
  pass: PassDetailResponse
  defaultPassName: string
  featuredTier: PassTierResponse | null
  checkingIn: boolean
  claimingTierId: number | null
  onCheckin: () => void
  onClaimTier: (tierId: number) => void
  onOpenCheckout: (kind: PassOrderKind) => void
}

export function PassHero({
  pass,
  defaultPassName,
  featuredTier,
  checkingIn,
  claimingTierId,
  onCheckin,
  onClaimTier,
  onOpenCheckout,
}: PassHeroProps) {
  const { t } = useTranslation()
  const user = useAuthStore((s) => s.user)
  const title = pass.title?.trim() || defaultPassName
  const xpProgress = computePassXpProgress(pass)
  const remainingLabel = formatPassRemainingTime(pass.ends_at, t)
  const perks = parseInstantPerks(pass.instant_perks)
  const hasPerks = perks.vaultMb > 0 || perks.aiMb > 0 || perks.xpMultiplier !== null
  const canBuyMoreLevels = pass.progress.level < pass.max_level
  const featuredValueHint = featuredTier
    ? summarizeRewardValue(featuredTier.reward_type, featuredTier.reward_value)
    : null

  return (
    <section
      className="relative overflow-hidden rounded-3xl border border-outline-variant/35 bg-gradient-to-br from-surface-container-low/95 via-surface-container/90 to-primary/10 p-6 sm:p-8 shadow-sm backdrop-blur-xl"
      aria-labelledby="pass-hero-title"
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -right-12 top-1/2 h-72 w-72 -translate-y-1/2 rounded-full bg-primary/15 blur-3xl"
      />

      <div className="relative grid grid-cols-1 items-center gap-8 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        {/* Linke Spalte: Season-Titel, Stufe/XP, Check-in & Fokus-CTAs */}
        <div className="min-w-0 space-y-5">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="info">{pass.season_name}</Badge>
              {pass.chapter_name && <Badge variant="default">{pass.chapter_name}</Badge>}
              {pass.progress.has_paid && (
                <Badge variant="success">
                  <Sparkles className="mr-1 h-3 w-3" aria-hidden="true" />
                  {pass.progress.paid_source === 'gift'
                    ? t('passes.hero.paidGifted')
                    : t('passes.hero.paidActive')}
                </Badge>
              )}
            </div>

            <h2
              id="pass-hero-title"
              className="font-headline text-3xl sm:text-4xl font-extrabold tracking-tight text-on-surface"
            >
              {title}
            </h2>

            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-outline-variant/35 bg-surface-container-high/75 px-2.5 py-1 text-xs font-medium text-on-surface-variant">
                <CalendarClock className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span>{remainingLabel}</span>
              </span>
              {pass.description && (
                <span className="text-xs text-on-surface-variant line-clamp-1">
                  {pass.description}
                </span>
              )}
            </div>
          </div>

          <div className="max-w-lg space-y-2.5">
            <div className="flex items-baseline justify-between gap-3">
              <span className="font-headline text-xl font-bold uppercase tracking-wide text-on-surface">
                {t('passes.hero.stageLevel', { level: xpProgress.level })}
              </span>
              <span className="font-mono text-sm font-semibold text-primary tabular-nums">
                {xpProgress.currentStepXp} / {xpProgress.stepXp} {pass.token_name}
              </span>
            </div>
            <ProgressBar
              value={xpProgress.percent}
              ariaLabel={t('passes.hero.passLevel', { level: xpProgress.level, max: xpProgress.maxLevel })}
            />
          </div>

          {pass.is_currently_open && (
            <div className="flex flex-wrap items-center gap-2.5">
              <Button
                type="button"
                variant={pass.progress.checked_in_today ? 'secondary' : 'ghost'}
                size="sm"
                disabled={pass.progress.checked_in_today || checkingIn}
                onClick={onCheckin}
                className="gap-1.5 rounded-full border border-outline-variant/40 bg-surface-container-high/75 px-3.5"
              >
                <CheckCircle2
                  className={`h-4 w-4 ${pass.progress.checked_in_today ? 'text-status-success' : 'text-primary'}`}
                  aria-hidden="true"
                />
                <span>
                  {pass.progress.checked_in_today
                    ? t('passes.actions.checkedInToday')
                    : t('passes.actions.checkinWithXp', { xp: pass.daily_checkin_xp })}
                </span>
              </Button>

              {pass.progress.checkin_streak > 0 && (
                <span className="inline-flex items-center gap-1 rounded-full border border-outline-variant/30 bg-surface-container-low/70 px-2.5 py-1 text-xs font-medium text-on-surface-variant">
                  <Flame className="h-3.5 w-3.5 text-status-warning" aria-hidden="true" />
                  <span>{t('passes.hero.streak', { count: pass.progress.checkin_streak })}</span>
                </span>
              )}
            </div>
          )}

          {hasPerks && (
            <div className="flex flex-wrap items-center gap-2">
              {perks.vaultMb > 0 && (
                <Badge variant="default">{t('passes.hero.perkVaultMb', { mb: perks.vaultMb })}</Badge>
              )}
              {perks.aiMb > 0 && (
                <Badge variant="default">{t('passes.hero.perkAiMb', { mb: perks.aiMb })}</Badge>
              )}
              {perks.xpMultiplier !== null && (
                <Badge variant="info">
                  {t('passes.hero.perkXpMultiplier', { factor: perks.xpMultiplier })}
                </Badge>
              )}
            </div>
          )}

          {pass.is_currently_open && (
            <div className="flex flex-wrap items-center gap-3 pt-1">
              {!pass.progress.has_paid && (
                <Button
                  type="button"
                  variant="primary"
                  size="md"
                  onClick={() => onOpenCheckout('paid_pass')}
                  className="gap-2"
                >
                  <Unlock className="h-4 w-4" aria-hidden="true" />
                  <span>{t('passes.actions.unlockPaid')}</span>
                </Button>
              )}

              {canBuyMoreLevels && (
                <Button
                  type="button"
                  variant="secondary"
                  size="md"
                  onClick={() => onOpenCheckout('levels')}
                  className="gap-2"
                >
                  <Layers className="h-4 w-4" aria-hidden="true" />
                  <span>{t('passes.actions.buyLevels')}</span>
                </Button>
              )}

              <Button
                type="button"
                variant="ghost"
                size="md"
                onClick={() => onOpenCheckout('gift_pass')}
                className="gap-1.5"
              >
                <Gift className="h-4 w-4" aria-hidden="true" />
                <span>{t('passes.actions.giftPass')}</span>
              </Button>
            </div>
          )}
        </div>

        {/* Rechte Spalte: Schwebendes Belohnungs-Podest (Stage Showcase) */}
        <div className="flex flex-col items-center justify-center gap-5 rounded-2xl border border-outline-variant/25 bg-surface-container-low/55 px-6 py-7 backdrop-blur-md">
          {featuredTier ? (
            <>
              <div className="relative flex flex-col items-center">
                {/* Medaillon / Rahmen-Vorschau */}
                {featuredTier.reward_type === 'cosmetic' &&
                featuredTier.cosmetic_asset_url &&
                featuredTier.cosmetic_kind ? (
                  <div className="relative z-10 flex items-center justify-center">
                    {featuredTier.cosmetic_kind === 'avatar_frame' ? (
                      <Avatar
                        src={user?.avatar_url}
                        frameSrc={featuredTier.cosmetic_asset_url}
                        name={user?.username}
                        size="2xl"
                      />
                    ) : (
                      <CosmeticPreview
                        kind={featuredTier.cosmetic_kind}
                        assetUrl={featuredTier.cosmetic_asset_url}
                        label={featuredTier.reward_label}
                        size="lg"
                      />
                    )}
                  </div>
                ) : (
                  <div
                    className={`relative z-10 grid h-28 w-28 place-items-center rounded-2xl border-2 shadow-panel ${
                      featuredTier.track === 'paid'
                        ? 'border-primary/65 bg-gradient-to-b from-primary/25 via-surface-container-high to-surface-container'
                        : 'border-outline-variant/60 bg-gradient-to-b from-surface-container-high to-surface-container'
                    }`}
                  >
                    <span className="text-primary">
                      {renderPassRewardIcon(featuredTier.icon_name, featuredTier.reward_type, 'h-12 w-12')}
                    </span>
                  </div>
                )}

                {/* Podest-Ringe unter der Belohnung */}
                <div aria-hidden="true" className="-mt-2 flex flex-col items-center">
                  <div className="h-5 w-40 rounded-[100%] border border-primary/50 bg-gradient-to-b from-primary/20 to-surface-container-high/90 shadow-glow" />
                  <div className="-mt-2.5 h-4 w-48 rounded-[100%] border border-outline-variant/40 bg-surface-container/90" />
                </div>
              </div>

              <div className="space-y-1.5 text-center">
                <p className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  {t('passes.tiers.levelLabel', { level: featuredTier.level })}
                </p>
                <h3 className="font-headline text-xl font-bold text-on-surface">
                  {featuredTier.reward_label}
                </h3>
                <p className="text-xs text-on-surface-variant">
                  {featuredTier.reward_type === 'cosmetic' && featuredTier.cosmetic_kind
                    ? t(`cosmetics.kinds.${featuredTier.cosmetic_kind}`, {
                        defaultValue: featuredTier.cosmetic_kind,
                      })
                    : featuredValueHint ??
                      t(`passes.rewardTypes.${featuredTier.reward_type}`, {
                        defaultValue: featuredTier.reward_type,
                      })}
                </p>
                <div className="flex items-center justify-center gap-2 pt-1.5">
                  <Badge variant={featuredTier.track === 'paid' ? 'warning' : 'default'}>
                    {featuredTier.track === 'paid'
                      ? t('passes.tiers.trackPaid')
                      : t('passes.tiers.trackFree')}
                  </Badge>
                  {featuredTier.claimable && (
                    <Button
                      type="button"
                      size="sm"
                      variant="primary"
                      disabled={claimingTierId === featuredTier.id}
                      onClick={() => onClaimTier(featuredTier.id)}
                      className="gap-1"
                    >
                      <Gift className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{t('passes.actions.claim')}</span>
                    </Button>
                  )}
                </div>
              </div>
            </>
          ) : (
            <p className="py-10 text-center text-sm text-on-surface-variant">
              {t('passes.tiers.empty')}
            </p>
          )}
        </div>
      </div>
    </section>
  )
}
