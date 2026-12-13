import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Ban, Check, ChevronLeft, ChevronRight, Gift, Lock } from 'lucide-react'
import { Badge, Button, Zustandsflaeche } from '@maunting/ui'
import type { PassTierResponse } from '@/api/passes'
import { CosmeticPreview } from '@/components/cosmetics/CosmeticPreview'
import { useAuthStore } from '@/stores/authStore'
import { renderPassRewardIcon, summarizeRewardValue } from './passHelpers'

export interface PassTierRailProps {
  tiers: PassTierResponse[]
  hasPaid: boolean
  selectedTierId: number | null
  claimingTierId: number | null
  claimingAll: boolean
  claimableCount: number
  onSelectTier: (tierId: number) => void
  onClaimTier: (tierId: number) => void
  onClaimAll: () => void
}

const ITEMS_PER_PAGE = 7

export function PassTierRail({
  tiers,
  hasPaid,
  selectedTierId,
  claimingTierId,
  claimingAll,
  claimableCount,
  onSelectTier,
  onClaimTier,
  onClaimAll,
}: PassTierRailProps) {
  const { t } = useTranslation()
  const user = useAuthStore((s) => s.user)
  const prevBtnRef = useRef<HTMLButtonElement>(null)
  const nextBtnRef = useRef<HTMLButtonElement>(null)

  const sortedTiers = useMemo(
    () =>
      [...tiers].sort((a, b) => {
        if (a.level !== b.level) return a.level - b.level
        if (a.track !== b.track) return a.track === 'free' ? -1 : 1
        return a.id - b.id
      }),
    [tiers],
  )

  const totalPages = Math.max(1, Math.ceil(sortedTiers.length / ITEMS_PER_PAGE))
  const [pageIndex, setPageIndex] = useState(0)

  useEffect(() => {
    setPageIndex((prev) => Math.min(prev, totalPages - 1))
  }, [totalPages])

  const pageTiers = useMemo(() => {
    const start = pageIndex * ITEMS_PER_PAGE
    return sortedTiers.slice(start, start + ITEMS_PER_PAGE)
  }, [sortedTiers, pageIndex])

  const goToPage = (next: number, direction?: 'prev' | 'next') => {
    const clamped = Math.max(0, Math.min(totalPages - 1, next))
    setPageIndex(clamped)
    if (direction === 'prev' && clamped === 0) {
      nextBtnRef.current?.focus()
    } else if (direction === 'next' && clamped === totalPages - 1) {
      prevBtnRef.current?.focus()
    }
  }

  return (
    <section
      className="space-y-4"
      aria-roledescription="carousel"
      aria-labelledby="pass-tiers-heading"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3
          id="pass-tiers-heading"
          className="font-headline text-sm font-bold uppercase tracking-wider text-on-surface"
        >
          {t('passes.tiers.heading')}
        </h3>

        {sortedTiers.length > 0 && (
          <div className="flex items-center gap-2">
            <button
              ref={prevBtnRef}
              type="button"
              disabled={pageIndex === 0}
              onClick={() => goToPage(pageIndex - 1, 'prev')}
              aria-label={t('passes.tiers.prevPage')}
              className="grid h-8 w-8 place-items-center rounded-full border border-outline-variant/40 bg-surface-container-high/80 text-on-surface transition-colors hover:border-primary/50 hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary touch-manipulation"
            >
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            </button>
            <span className="min-w-[6.5rem] text-center font-mono text-xs font-semibold uppercase tracking-wider text-on-surface-variant tabular-nums">
              {t('passes.tiers.pageLabel', { page: pageIndex + 1, total: totalPages })}
            </span>
            <button
              ref={nextBtnRef}
              type="button"
              disabled={pageIndex >= totalPages - 1}
              onClick={() => goToPage(pageIndex + 1, 'next')}
              aria-label={t('passes.tiers.nextPage')}
              className="grid h-8 w-8 place-items-center rounded-full border border-outline-variant/40 bg-surface-container-high/80 text-on-surface transition-colors hover:border-primary/50 hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary touch-manipulation"
            >
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        )}

        <div className="flex items-center">
          {claimableCount > 0 && (
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={claimingAll}
              onClick={onClaimAll}
              className="gap-1.5"
            >
              <Gift className="h-4 w-4" aria-hidden="true" />
              <span>{t('passes.actions.claimAll', { count: claimableCount })}</span>
            </Button>
          )}
        </div>
      </div>

      <p className="sr-only" role="status" aria-live="polite">
        {t('passes.tiers.pageLabel', { page: pageIndex + 1, total: totalPages })}
      </p>

      {sortedTiers.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('passes.tiers.heading')}
          text={t('passes.tiers.empty')}
        />
      ) : (
        <div
          className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7 overscroll-x-contain"
          role="group"
          aria-label={t('passes.tiers.heading')}
        >
          {pageTiers.map((tier) => {
            const valueHint = summarizeRewardValue(tier.reward_type, tier.reward_value)
            const isSelected = selectedTierId === tier.id
            const isLockedPaid = tier.track === 'paid' && !hasPaid && !tier.claimed

            return (
              <article
                key={tier.id}
                data-testid={`pass-tier-card-${tier.id}`}
                className={`flex flex-col justify-between rounded-2xl border-2 p-3 transition-colors ${
                  isSelected
                    ? 'border-primary bg-primary/12 shadow-glow'
                    : tier.claimable
                      ? 'border-primary/55 bg-surface-container-high/90'
                      : tier.revoked
                        ? 'border-status-destructive/35 bg-status-destructive/5 opacity-80'
                        : tier.claimed
                          ? 'border-status-success/35 bg-surface-container/80'
                          : 'border-outline-variant/30 bg-surface-container-low/80'
                }`}
              >
                <button
                  type="button"
                  aria-pressed={isSelected}
                  onClick={() => onSelectTier(tier.id)}
                  className="flex flex-1 flex-col text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary rounded-lg"
                >
                  <div className="flex w-full items-center justify-between gap-1 text-xs font-medium text-on-surface-variant">
                    <span className="truncate">{t('passes.tiers.levelLabel', { level: tier.level })}</span>
                    {tier.claimed ? (
                      <Check className="h-3.5 w-3.5 shrink-0 text-status-success" aria-hidden="true" />
                    ) : tier.revoked ? (
                      <Ban className="h-3.5 w-3.5 shrink-0 text-status-destructive" aria-hidden="true" />
                    ) : !tier.claimable ? (
                      <Lock className="h-3.5 w-3.5 shrink-0 text-on-surface-variant/60" aria-hidden="true" />
                    ) : null}
                  </div>

                  <div className="my-4 flex flex-1 items-center justify-center">
                    {tier.reward_type === 'cosmetic' && tier.cosmetic_asset_url && tier.cosmetic_kind ? (
                      <CosmeticPreview
                        kind={tier.cosmetic_kind}
                        assetUrl={tier.cosmetic_asset_url}
                        label={tier.reward_label}
                        avatarUrl={user?.avatar_url}
                        avatarName={user?.username}
                        size="sm"
                      />
                    ) : (
                      <span
                        className={`grid h-12 w-12 place-items-center rounded-xl border ${
                          tier.claimable || isSelected
                            ? 'border-primary/45 bg-primary/15 text-primary'
                            : 'border-outline-variant/35 bg-surface-container-high/75 text-on-surface-variant'
                        }`}
                      >
                        {renderPassRewardIcon(tier.icon_name, tier.reward_type, 'h-6 w-6')}
                      </span>
                    )}
                  </div>

                  <p className="w-full truncate text-center text-xs font-semibold text-on-surface">
                    {valueHint ?? tier.reward_label}
                  </p>
                </button>

                <div className="mt-2.5 flex justify-center">
                  {tier.claimable ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="primary"
                      disabled={claimingTierId === tier.id}
                      onClick={() => onClaimTier(tier.id)}
                      className="w-full justify-center"
                    >
                      {t('passes.actions.claim')}
                    </Button>
                  ) : tier.revoked ? (
                    <Badge variant="destructive">{t('passes.tiers.revoked')}</Badge>
                  ) : isLockedPaid ? (
                    <Badge variant="warning">{t('passes.tiers.trackPaid')}</Badge>
                  ) : tier.claimed ? (
                    <Badge variant="success">{t('passes.tiers.claimed')}</Badge>
                  ) : (
                    <Badge variant="default">{t('passes.tiers.trackFree')}</Badge>
                  )}
                </div>
              </article>
            )
          })}
        </div>
      )}
    </section>
  )
}
