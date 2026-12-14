import { create } from 'zustand'
import type {
  PassPlanDto,
  PassSubscriptionDto,
  PassUsageDto,
  PassesOverviewResponse,
} from '@/api/passes'

/**
 * Ersetzt bei aktivem Whitelabel ausschließlich `Maunting` durch den Markennamen,
 * z. B. `CloudForge` -> `CloudForge Pass`. `Pass` bleibt immer erhalten.
 */
export function getPassBrandName(customName?: string | null): string {
  const clean = (customName ?? '').trim()
  return clean ? `${clean} Pass` : 'Maunting Pass'
}

interface PassSummaryState {
  brandName: string | null
  currentPlan: PassPlanDto | null
  subscription: PassSubscriptionDto | null
  usage: PassUsageDto | null
  setFromOverview: (overview: PassesOverviewResponse | null | undefined) => void
  reset: () => void
}

export const usePassSummaryStore = create<PassSummaryState>((set) => ({
  brandName: null,
  currentPlan: null,
  subscription: null,
  usage: null,
  setFromOverview: (overview) => {
    if (!overview || typeof overview !== 'object') return
    set({
      brandName: overview.brand_name ?? null,
      currentPlan: overview.current_plan ?? null,
      subscription: overview.subscription ?? null,
      usage: overview.usage ?? null,
    })
  },
  reset: () =>
    set({
      brandName: null,
      currentPlan: null,
      subscription: null,
      usage: null,
    }),
}))
