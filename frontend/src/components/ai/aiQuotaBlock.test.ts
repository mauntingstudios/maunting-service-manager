import { describe, expect, it } from 'vitest'

import type { AiUsageMine } from '@/api/ai'
import { ermittleChatKontingentSperre, istChatKontingentCode } from './aiQuotaBlock'

const JETZT = Date.parse('2026-12-16T12:00:00Z')

function usage(overrides: Partial<AiUsageMine> = {}, limits: Partial<AiUsageMine['limits']> = {}): AiUsageMine {
  return {
    tokens_5h: 0,
    tokens_today: 0,
    tokens_week: 0,
    tokens_month: 0,
    reset_5h_at: null,
    reset_today_at: null,
    reset_week_at: null,
    reset_month_at: null,
    limits: {
      five_hour_token_limit: 1_000,
      daily_token_limit: 10_000,
      weekly_token_limit: 50_000,
      monthly_token_limit: 100_000,
      monthly_realtime_minutes_limit: null,
      monthly_dictation_minutes_limit: null,
      role_ids: [],
      ...limits,
    },
    ...overrides,
  } as AiUsageMine
}

describe('ermittleChatKontingentSperre', () => {
  it('gibt ohne erreichtes Limit null zurueck', () => {
    expect(ermittleChatKontingentSperre(usage(), {
      istSingraRouter: false,
      letzterQuotaFehlerCode: null,
      jetztMs: JETZT,
    })).toBeNull()
  })

  it('sperrt hart beim 5h-Limit und nennt das Fenster', () => {
    const sperre = ermittleChatKontingentSperre(
      usage({ tokens_5h: 1_000, reset_5h_at: '2026-12-16T15:00:00Z' }),
      { istSingraRouter: false, letzterQuotaFehlerCode: null, jetztMs: JETZT },
    )
    expect(sperre).toMatchObject({
      art: 'exhausted',
      fensterKey: 'fiveHours',
      used: 1_000,
      limit: 1_000,
      resetAt: '2026-12-16T15:00:00Z',
      softCapAktiv: false,
    })
  })

  it('laesst den Singra Router mit Soft-Cap durch, solange kein groesseres Fenster voll ist', () => {
    const sperre = ermittleChatKontingentSperre(
      usage(
        { tokens_5h: 1_200, reset_5h_at: '2026-12-16T15:00:00Z' },
        { soft_cap_downgrade: true },
      ),
      { istSingraRouter: true, letzterQuotaFehlerCode: null, jetztMs: JETZT },
    )
    expect(sperre).toBeNull()
  })

  it('sperrt Einzel-Provider trotz Soft-Cap hart beim 5h-Limit', () => {
    const sperre = ermittleChatKontingentSperre(
      usage(
        { tokens_5h: 1_200, reset_5h_at: '2026-12-16T15:00:00Z' },
        { soft_cap_downgrade: true },
      ),
      { istSingraRouter: false, letzterQuotaFehlerCode: null, jetztMs: JETZT },
    )
    expect(sperre?.fensterKey).toBe('fiveHours')
  })

  it('sperrt den Router hart, wenn ein groesseres Fenster voll ist', () => {
    const sperre = ermittleChatKontingentSperre(
      usage(
        {
          tokens_5h: 1_200,
          tokens_today: 10_000,
          reset_5h_at: '2026-12-16T15:00:00Z',
          reset_today_at: '2026-12-17T00:00:00Z',
        },
        { soft_cap_downgrade: true },
      ),
      { istSingraRouter: true, letzterQuotaFehlerCode: null, jetztMs: JETZT },
    )
    expect(sperre).toMatchObject({
      art: 'exhausted',
      fensterKey: 'today',
      used: 10_000,
      limit: 10_000,
      resetAt: '2026-12-17T00:00:00Z',
    })
  })

  it('waehlt bei mehreren erschoepften Fenstern das spaeteste Reset-Datum', () => {
    const sperre = ermittleChatKontingentSperre(
      usage({
        tokens_today: 10_000,
        tokens_week: 50_000,
        reset_today_at: '2026-12-17T00:00:00Z',
        reset_week_at: '2026-12-20T00:00:00Z',
      }),
      { istSingraRouter: false, letzterQuotaFehlerCode: null, jetztMs: JETZT },
    )
    expect(sperre?.fensterKey).toBe('week')
    expect(sperre?.resetAt).toBe('2026-12-20T00:00:00Z')
  })

  it('behandelt ein Limit 0 als dauerhaft gesperrt', () => {
    const sperre = ermittleChatKontingentSperre(
      usage({}, { monthly_token_limit: 0 }),
      { istSingraRouter: false, letzterQuotaFehlerCode: null, jetztMs: JETZT },
    )
    expect(sperre).toMatchObject({
      art: 'permanently_blocked',
      fensterKey: 'month',
      resetAt: null,
    })
  })

  it('entsperrt nach Ablauf des Freigabezeitpunkts auch ohne neuen Verbrauchsstand', () => {
    const sperre = ermittleChatKontingentSperre(
      usage({ tokens_5h: 1_000, reset_5h_at: '2026-12-16T11:59:00Z' }),
      { istSingraRouter: false, letzterQuotaFehlerCode: null, jetztMs: JETZT },
    )
    expect(sperre).toBeNull()
  })

  it('sperrt bei einem AI_QUOTA_Code, auch wenn der Verbrauch noch nicht nachgezogen ist', () => {
    const sperre = ermittleChatKontingentSperre(
      usage({ reset_today_at: '2026-12-17T00:00:00Z' }),
      {
        istSingraRouter: false,
        letzterQuotaFehlerCode: 'AI_QUOTA_DAILY_TOKEN_LIMIT',
        jetztMs: JETZT,
      },
    )
    expect(sperre?.fensterKey).toBe('today')
  })

  it('erkennt nur die vier Token-Fenster als Banner-Codes, nicht Sprach- und Diktatgrenzen', () => {
    expect(istChatKontingentCode('AI_QUOTA_DAILY_TOKEN_LIMIT')).toBe(true)
    expect(istChatKontingentCode('AI_QUOTA_MONTHLY_DICTATION_MINUTES_LIMIT')).toBe(false)
    expect(istChatKontingentCode('AI_QUOTA_MONTHLY_REALTIME_MINUTES_LIMIT')).toBe(false)
    expect(istChatKontingentCode('AI_QUOTA_REALTIME_SESSION_LIMIT')).toBe(false)
  })
})
