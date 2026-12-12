import { create } from 'zustand'
import type { AccountLevelResponse, PassDetailResponse, PassesOverviewResponse } from '@/api/passes'

export function selectPrimaryPass(passes: PassDetailResponse[]): PassDetailResponse | null {
  return (
    passes.find((p) => p.is_featured && p.is_currently_open) ??
    passes.find((p) => p.is_currently_open) ??
    passes[0] ??
    null
  )
}

interface PassSummaryState {
  accountLevel: AccountLevelResponse | null
  activePassTitle: string | null
  activePassLevel: number | null
  activePassMaxLevel: number | null
  checkedInToday: boolean | null
  setFromOverview: (overview: PassesOverviewResponse | null | undefined) => void
  reset: () => void
}

export const usePassSummaryStore = create<PassSummaryState>((set) => ({
  accountLevel: null,
  activePassTitle: null,
  activePassLevel: null,
  activePassMaxLevel: null,
  checkedInToday: null,
  setFromOverview: (overview) => {
    if (!overview || typeof overview !== 'object') return
    const passes = Array.isArray(overview.passes) ? overview.passes : []
    const featured = selectPrimaryPass(passes)
    set({
      accountLevel: overview.account_level ?? null,
      activePassTitle: featured?.title ?? null,
      activePassLevel: featured?.progress?.level ?? null,
      activePassMaxLevel: featured?.max_level ?? null,
      checkedInToday: featured?.progress?.checked_in_today ?? null,
    })
  },
  reset: () =>
    set({
      accountLevel: null,
      activePassTitle: null,
      activePassLevel: null,
      activePassMaxLevel: null,
      checkedInToday: null,
    }),
}))
