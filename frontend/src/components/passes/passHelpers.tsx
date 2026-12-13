import type { ReactNode } from 'react'
import {
  Award,
  Cpu,
  Crown,
  Gift,
  HardDrive,
  KeyRound,
  Sparkles,
  TicketPercent,
  Zap,
} from 'lucide-react'
import { getRoleIconComponent } from '@maunting/ui'
import type { PassDetailResponse, PassRewardType } from '@/api/passes'

export function formatPassCurrency(cents: number, currency: string, locale: string): string {
  const amount = (Number.isFinite(cents) ? cents : 0) / 100
  const code = (currency || 'EUR').toUpperCase()
  try {
    return new Intl.NumberFormat(locale, {
      style: 'currency',
      currency: code,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(amount)
  } catch {
    return `${amount.toFixed(2)} ${code}`
  }
}

export function formatPassRemainingTime(
  endsAt: string | null | undefined,
  t: (key: string, options?: Record<string, unknown>) => string,
  nowMs: number = Date.now(),
): string {
  if (!endsAt) return t('passes.hero.noEndDate')
  const endMs = new Date(endsAt).getTime()
  if (!Number.isFinite(endMs)) return t('passes.hero.noEndDate')
  const diffMs = endMs - nowMs
  if (diffMs <= 0) return t('passes.hero.ended')
  const hours = Math.floor(diffMs / (1000 * 60 * 60))
  if (hours >= 24) {
    const days = Math.ceil(hours / 24)
    return t('passes.hero.endsInDays', { count: days })
  }
  if (hours >= 1) {
    return t('passes.hero.endsInHours', { count: hours })
  }
  return t('passes.hero.endsSoon')
}

export interface ParsedInstantPerks {
  vaultMb: number
  aiMb: number
  xpMultiplier: number | null
}

export function parseInstantPerks(perks: Record<string, unknown> | null | undefined): ParsedInstantPerks {
  if (!perks || typeof perks !== 'object') {
    return { vaultMb: 0, aiMb: 0, xpMultiplier: null }
  }
  const vaultRaw = Number(perks.vault_quota_mb ?? 0)
  const aiRaw = Number(perks.ai_quota_mb ?? 0)
  const xpRaw = Number(perks.xp_multiplier ?? 0)
  return {
    vaultMb: Number.isFinite(vaultRaw) && vaultRaw > 0 ? Math.floor(vaultRaw) : 0,
    aiMb: Number.isFinite(aiRaw) && aiRaw > 0 ? Math.floor(aiRaw) : 0,
    xpMultiplier: Number.isFinite(xpRaw) && xpRaw > 1 ? xpRaw : null,
  }
}

export function renderPassRewardIcon(
  iconName: string | null | undefined,
  rewardType: PassRewardType | string,
  className = 'h-4 w-4',
): ReactNode {
  const RoleIcon = getRoleIconComponent(iconName)
  if (RoleIcon) {
    return <RoleIcon className={className} aria-hidden="true" />
  }
  switch (rewardType) {
    case 'coupon':
      return <TicketPercent className={className} aria-hidden="true" />
    case 'vault_quota_mb':
      return <HardDrive className={className} aria-hidden="true" />
    case 'ai_quota_mb':
      return <Cpu className={className} aria-hidden="true" />
    case 'xp_boost':
      return <Zap className={className} aria-hidden="true" />
    case 'title':
      return <Crown className={className} aria-hidden="true" />
    case 'badge':
      return <Award className={className} aria-hidden="true" />
    case 'cosmetic':
      return <Sparkles className={className} aria-hidden="true" />
    case 'code_pool':
      return <KeyRound className={className} aria-hidden="true" />
    default:
      return <Gift className={className} aria-hidden="true" />
  }
}

export function summarizeRewardValue(
  rewardType: PassRewardType | string,
  rewardValue: string | null | undefined,
): string | null {
  if (!rewardValue || rewardType === 'cosmetic') return null
  const trimmed = rewardValue.trim()
  if (!trimmed) return null
  if (/^\d+$/.test(trimmed)) {
    const num = Number(trimmed)
    if (num > 0) {
      if (rewardType === 'vault_quota_mb' || rewardType === 'ai_quota_mb') {
        return `+${num} MB`
      }
      if (rewardType === 'xp_boost') {
        return `+${num} XP`
      }
    }
    return rewardType === 'badge' ? null : trimmed
  }
  try {
    const parsed = JSON.parse(trimmed) as Record<string, unknown>
    if (parsed && typeof parsed === 'object') {
      if (rewardType === 'vault_quota_mb' || rewardType === 'ai_quota_mb') {
        const mb = Number(parsed.amount_mb ?? parsed.mb ?? parsed.value ?? 0)
        if (Number.isFinite(mb) && mb > 0) return `+${mb} MB`
      }
      if (rewardType === 'xp_boost') {
        const xp = Number(parsed.xp ?? parsed.amount ?? parsed.value ?? 0)
        if (Number.isFinite(xp) && xp > 0) return `+${xp} XP`
      }
      if (rewardType === 'coupon') {
        if (typeof parsed.code === 'string' && parsed.code) return parsed.code
        const isFixed =
          parsed.discount_type === 'fixed_cents' ||
          (parsed.fixed_cents !== undefined && parsed.discount_type !== 'percent')
        const val = Number(
          parsed.discount_value ??
            (isFixed
              ? parsed.fixed_cents ?? parsed.amount_cents ?? parsed.value
              : parsed.discount_percent ?? parsed.percent ?? parsed.value) ??
            0,
        )
        if (Number.isFinite(val) && val > 0) {
          return isFixed ? `${(val / 100).toFixed(2)} €` : `${val}%`
        }
      }
      if (rewardType === 'code_pool') {
        if (typeof parsed.pool_name === 'string' && parsed.pool_name) {
          return typeof parsed.code_hint === 'string' && parsed.code_hint
            ? `${parsed.pool_name} (${parsed.code_hint})`
            : parsed.pool_name
        }
        return null
      }
      if (rewardType === 'badge') {
        return null
      }
      if (typeof parsed.title === 'string' && parsed.title) return parsed.title
    }
  } catch {
    if (/^\d+$/.test(trimmed) && Number(trimmed) > 0) {
      if (rewardType === 'vault_quota_mb' || rewardType === 'ai_quota_mb') {
        return `+${trimmed} MB`
      }
      if (rewardType === 'xp_boost') {
        return `+${trimmed} XP`
      }
    }
    return trimmed
  }
  return null
}

export function computePassXpProgress(pass: Pick<PassDetailResponse, 'max_level' | 'xp_per_level' | 'progress'>): {
  level: number
  maxLevel: number
  stepXp: number
  currentStepXp: number
  percent: number
} {
  const maxLevel = Math.max(1, pass.max_level || 1)
  const stepXp = Math.max(1, pass.xp_per_level || 1)
  const level = Math.min(maxLevel, Math.max(0, pass.progress?.level ?? 0))
  const totalXp = Math.max(0, pass.progress?.xp ?? 0)
  if (level >= maxLevel) {
    return { level, maxLevel, stepXp, currentStepXp: stepXp, percent: 100 }
  }
  const currentStepXp = totalXp % stepXp
  const percent = Math.min(100, Math.round((currentStepXp / stepXp) * 100))
  return { level, maxLevel, stepXp, currentStepXp, percent }
}

export function isSelfGiftTarget(targetUsername: string, currentUsername?: string | null): boolean {
  const target = targetUsername.trim().toLowerCase()
  const self = (currentUsername || '').trim().toLowerCase()
  return Boolean(target && self && target === self)
}

export function validateLevelPurchaseCount(
  rawCount: string | number,
  currentLevel: number,
  maxLevel: number,
): { valid: boolean; count: number; remaining: number } {
  const remaining = Math.max(0, maxLevel - currentLevel)
  const parsed = typeof rawCount === 'number' ? rawCount : Number(String(rawCount).trim())
  if (!Number.isInteger(parsed) || parsed < 1 || parsed > remaining) {
    return { valid: false, count: 0, remaining }
  }
  return { valid: true, count: parsed, remaining }
}

export function isSafeCheckoutRedirectUrl(url: string | null | undefined): url is string {
  if (!url) return false
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' || parsed.protocol === 'http:'
  } catch {
    return false
  }
}
