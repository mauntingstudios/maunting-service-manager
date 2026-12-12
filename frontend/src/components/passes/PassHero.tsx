import { useTranslation } from 'react-i18next'
import { CalendarClock, CheckCircle2, Flame, Gift, Layers, Sparkles, Unlock } from 'lucide-react'
import { Badge, Button, ProgressBar, ProgressRing } from '@maunting/ui'
import type { AccountLevelResponse, PassDetailResponse, PassOrderKind } from '@/api/passes'
import {
  computePassXpProgress,
  formatPassCurrency,
  formatPassRemainingTime,
  parseInstantPerks,
} from './passHelpers'

export interface PassHeroProps {
  pass: PassDetailResponse
  defaultPassName: string
  accountLevel: AccountLevelResponse
  claimableCount: number
  checkingIn: boolean
  claimingAll: boolean
  previewOnly?: boolean
  onCheckin?: () => void
  onClaimAll?: () => void
  onOpenCheckout?: (kind: PassOrderKind) => void
}

export function PassHero({
  pass,
  defaultPassName,
  accountLevel,
  claimableCount,
  checkingIn,
  claimingAll,
  previewOnly = false,
  onCheckin,
  onClaimAll,
  onOpenCheckout,
}: PassHeroProps) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'
  const title = pass.title?.trim() || defaultPassName
  const xpProgress = computePassXpProgress(pass)
  const remainingLabel = formatPassRemainingTime(pass.ends_at, t)
  const perks = parseInstantPerks(pass.instant_perks)
  const hasPerks = perks.vaultMb > 0 || perks.aiMb > 0 || perks.xpMultiplier !== null
  const accountPercent =
    accountLevel.next_level_points > 0
      ? Math.min(100, Math.round((accountLevel.current_level_points / accountLevel.next_level_points) * 100))
      : 100

  const paidPriceLabel = formatPassCurrency(pass.paid_price_cents, pass.currency, locale)
  const levelPriceLabel = formatPassCurrency(pass.level_price_cents, pass.currency, locale)
  const canBuyMoreLevels = pass.progress.level < pass.max_level

  return (
    <section
      className="relative overflow-hidden rounded-2xl border border-outline-variant/40 bg-gradient-to-br from-surface-container-low/95 via-surface-container/90 to-primary/10 p-5 sm:p-6 shadow-sm backdrop-blur-xl"
      aria-labelledby="pass-hero-title"
    >
      <div className="flex flex-col gap-5 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0 flex-1 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="info">{pass.season_name}</Badge>
            {pass.chapter_name && <Badge variant="default">{pass.chapter_name}</Badge>}
            <span className="inline-flex items-center gap-1 rounded-full border border-outline-variant/40 bg-surface-container-high/70 px-2.5 py-0.5 text-xs text-on-surface-variant">
              <CalendarClock className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{remainingLabel}</span>
            </span>
            {pass.progress.has_paid && (
              <Badge variant="success">
                <Sparkles className="mr-1 h-3 w-3" aria-hidden="true" />
                {pass.progress.paid_source === 'gift'
                  ? t('passes.hero.paidGifted')
                  : t('passes.hero.paidActive')}
              </Badge>
            )}
          </div>

          <div>
            <h2
              id="pass-hero-title"
              className="font-headline text-2xl sm:text-3xl font-bold tracking-tight text-on-surface"
            >
              {title}
            </h2>
            {pass.description && (
              <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant leading-relaxed">
                {pass.description}
              </p>
            )}
          </div>

          <div className="max-w-xl space-y-2 pt-1">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-headline font-semibold text-on-surface">
                {t('passes.hero.passLevel', { level: xpProgress.level, max: xpProgress.maxLevel })}
              </span>
              <span className="font-mono text-on-surface-variant">
                {t('passes.hero.xpProgress', {
                  xp: pass.progress.xp,
                  token: pass.token_name,
                  current: xpProgress.currentStepXp,
                  step: xpProgress.stepXp,
                })}
              </span>
            </div>
            <ProgressBar
              value={xpProgress.percent}
              ariaLabel={t('passes.hero.passLevel', { level: xpProgress.level, max: xpProgress.maxLevel })}
            />
          </div>

          {hasPerks && (
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <span className="text-xs font-medium text-on-surface-variant">
                {t('passes.hero.instantPerksTitle')}:
              </span>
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
        </div>

        <div className="flex shrink-0 flex-col gap-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/80 p-4 sm:min-w-[15rem]">
          <ProgressRing
            value={accountPercent}
            size={52}
            label={t('passes.hero.accountLevel')}
            displayValue={String(accountLevel.account_level)}
            hint={t('passes.hero.accountPoints', {
              earned: accountLevel.current_level_points,
              next: accountLevel.next_level_points,
            })}
          />
          {pass.progress.checkin_streak > 0 && (
            <div className="flex items-center gap-1.5 border-t border-outline-variant/25 pt-2.5 text-xs font-medium text-on-surface-variant">
              <Flame className="h-3.5 w-3.5 text-status-warning shrink-0" aria-hidden="true" />
              <span>{t('passes.hero.streak', { count: pass.progress.checkin_streak })}</span>
            </div>
          )}
        </div>
      </div>

      {!previewOnly && pass.is_currently_open && (
        <div className="mt-5 flex flex-wrap items-center gap-2.5 border-t border-outline-variant/25 pt-4">
          <Button
            type="button"
            variant={pass.progress.checked_in_today ? 'secondary' : 'primary'}
            size="sm"
            disabled={pass.progress.checked_in_today || checkingIn}
            onClick={onCheckin}
            className="gap-1.5"
          >
            <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
            <span>
              {pass.progress.checked_in_today
                ? t('passes.actions.checkedInToday')
                : t('passes.actions.checkin')}
            </span>
          </Button>

          {claimableCount > 0 && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={claimingAll}
              onClick={onClaimAll}
              className="gap-1.5"
            >
              <Gift className="h-4 w-4" aria-hidden="true" />
              <span>{t('passes.actions.claimAll', { count: claimableCount })}</span>
            </Button>
          )}

          {!pass.progress.has_paid && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => onOpenCheckout?.('paid_pass')}
              className="gap-1.5"
            >
              <Unlock className="h-4 w-4" aria-hidden="true" />
              <span>
                {t('passes.actions.unlockPaid')} · {paidPriceLabel}
              </span>
            </Button>
          )}

          {canBuyMoreLevels && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => onOpenCheckout?.('levels')}
              className="gap-1.5"
            >
              <Layers className="h-4 w-4" aria-hidden="true" />
              <span>
                {t('passes.actions.buyLevels')} · {levelPriceLabel}
              </span>
            </Button>
          )}

          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => onOpenCheckout?.('gift_pass')}
            className="gap-1.5"
          >
            <Gift className="h-4 w-4" aria-hidden="true" />
            <span>{t('passes.actions.giftPass')}</span>
          </Button>
        </div>
      )}
    </section>
  )
}
