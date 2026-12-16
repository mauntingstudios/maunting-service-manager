import type { AiUsageMine } from '@/api/ai'

export type KontingentFenster = 'fiveHours' | 'today' | 'week' | 'month'

export interface ChatKontingentSperre {
  art: 'permanently_blocked' | 'exhausted'
  fensterKey: KontingentFenster
  used: number
  limit: number
  resetAt: string | null
  softCapAktiv: boolean
}

interface FensterDefinition {
  key: KontingentFenster
  limitField:
    | 'five_hour_token_limit'
    | 'daily_token_limit'
    | 'weekly_token_limit'
    | 'monthly_token_limit'
  usedField: 'tokens_5h' | 'tokens_today' | 'tokens_week' | 'tokens_month'
  resetField: 'reset_5h_at' | 'reset_today_at' | 'reset_week_at' | 'reset_month_at'
  code: string
}

const FENSTER: readonly FensterDefinition[] = [
  {
    key: 'fiveHours',
    limitField: 'five_hour_token_limit',
    usedField: 'tokens_5h',
    resetField: 'reset_5h_at',
    code: 'AI_QUOTA_FIVE_HOUR_TOKEN_LIMIT',
  },
  {
    key: 'today',
    limitField: 'daily_token_limit',
    usedField: 'tokens_today',
    resetField: 'reset_today_at',
    code: 'AI_QUOTA_DAILY_TOKEN_LIMIT',
  },
  {
    key: 'week',
    limitField: 'weekly_token_limit',
    usedField: 'tokens_week',
    resetField: 'reset_week_at',
    code: 'AI_QUOTA_WEEKLY_TOKEN_LIMIT',
  },
  {
    key: 'month',
    limitField: 'monthly_token_limit',
    usedField: 'tokens_month',
    resetField: 'reset_month_at',
    code: 'AI_QUOTA_MONTHLY_TOKEN_LIMIT',
  },
]

/** Gehört ein Fehlercode zu einem der vier Token-Fenster, die der Chat als Banner sperrt? */
export function istChatKontingentCode(code: string): boolean {
  return FENSTER.some((fenster) => fenster.code === code)
}

function resetWert(resetAt: string | null): number {
  if (!resetAt) return Number.POSITIVE_INFINITY
  const ms = Date.parse(resetAt)
  return Number.isFinite(ms) ? ms : Number.POSITIVE_INFINITY
}

/**
 * Errechnet die harte Kontingentsperre des KI-Chats.
 *
 * Ein 5-Stunden-Limit sperrt nur, wenn der Router-Soft-Cap nicht greift. Ist
 * Soft-Cap aktiv und laeuft der Chat ueber den Singra Router, darf der Router
 * auf den Fallback-Pool ausweichen, solange kein groesseres Fenster voll ist.
 * Ein abgelaufener Freigabezeitpunkt gilt als entsperrt, auch wenn der letzte
 * Verbrauchsstand noch nicht neu geladen wurde.
 */
export function ermittleChatKontingentSperre(
  usage: AiUsageMine | null,
  opts: {
    istSingraRouter: boolean
    letzterQuotaFehlerCode: string | null
    jetztMs?: number
  },
): ChatKontingentSperre | null {
  if (!usage) return null
  const jetztMs = opts.jetztMs ?? Date.now()
  const limits = usage.limits
  const softCap = Boolean(limits?.soft_cap_downgrade)
  const letzterCode = opts.letzterQuotaFehlerCode

  const zustaende = FENSTER.map((fenster) => {
    const rohLimit = limits?.[fenster.limitField] ?? null
    const limit = typeof rohLimit === 'number' ? rohLimit : null
    const used = Number(usage[fenster.usedField] ?? 0)
    const resetAt = usage[fenster.resetField] ?? null
    const resetMs = resetAt ? Date.parse(resetAt) : null
    const abgelaufen =
      limit !== null &&
      limit > 0 &&
      resetMs !== null &&
      Number.isFinite(resetMs) &&
      resetMs <= jetztMs
    const erreicht =
      !abgelaufen &&
      (limit === 0 ||
        (limit !== null && limit > 0 && used >= limit) ||
        (limit !== null && letzterCode === fenster.code))
    return { ...fenster, limit, used, resetAt, erreicht }
  })

  const [fuenfStunden, ...groessere] = zustaende
  const groesserErschoepft = groessere.some((z) => z.erreicht)
  const fiveLimit = fuenfStunden.limit
  const softCapAktiv =
    fuenfStunden.erreicht &&
    fiveLimit !== null &&
    fiveLimit > 0 &&
    softCap &&
    opts.istSingraRouter &&
    !groesserErschoepft
  const fuenfStundenSperrt =
    fuenfStunden.erreicht &&
    (fiveLimit === 0 || !(softCap && opts.istSingraRouter))

  const sperrend = zustaende.filter((z) =>
    z.key === 'fiveHours' ? fuenfStundenSperrt : z.erreicht,
  )
  if (sperrend.length === 0) return null

  const art = sperrend.some((z) => z.limit === 0)
    ? 'permanently_blocked'
    : 'exhausted'
  const gewaehlt = [...sperrend].sort(
    (a, b) => resetWert(b.resetAt) - resetWert(a.resetAt),
  )[0]

  return {
    art,
    fensterKey: gewaehlt.key,
    used: gewaehlt.used,
    limit: gewaehlt.limit ?? 0,
    resetAt: gewaehlt.resetAt,
    softCapAktiv,
  }
}

export function formatiereUhrzeit(iso: string, sprache: string): string {
  const datum = new Date(iso)
  if (Number.isNaN(datum.getTime())) return ''
  return new Intl.DateTimeFormat(sprache, {
    hour: '2-digit',
    minute: '2-digit',
  }).format(datum)
}

export function formatiereDatumZeit(iso: string, sprache: string): string {
  const datum = new Date(iso)
  if (Number.isNaN(datum.getTime())) return ''
  return new Intl.DateTimeFormat(sprache, {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(datum)
}
