import { useEffect, useState } from 'react'
import { Gauge } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useInRouterContext } from 'react-router-dom'

import { aiApi, type AiUsageMine } from '@/api/ai'
import { ProgressBar } from '@maunting/ui'
import { getPassBrandName } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { betragFormatieren } from '@/utils/geld'

function formatResetZeit(iso: string, language: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime()) || date.getTime() <= Date.now()) return ''
  const innerhalb24h = date.getTime() - Date.now() < 24 * 3600 * 1000
  return new Intl.DateTimeFormat(
    language,
    innerhalb24h
      ? { hour: '2-digit', minute: '2-digit' }
      : { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' },
  ).format(date)
}

/**
 * Der eigene KI-Verbrauch, mit der eigenen Grenze daneben.
 *
 * Bewusst ohne Sonderrecht erreichbar: Wer von der KI ein „Kontingent
 * ausgeschöpft" bekommt, muss nachsehen können, woran es lag. Eine Grenze, die
 * ihre eigene Begründung verbirgt, ist für den Betroffenen nicht von einem
 * Fehler zu unterscheiden.
 *
 * Ohne hinterlegte Grenze steht hier nur der Verbrauch. Das ist der Normalfall
 * auf einer frischen Installation — „unbegrenzt" ist dort keine Nachlässigkeit,
 * sondern die ausdrückliche Voreinstellung (siehe `ai_limit_service`).
 */
export function AiUsageCard() {
  const { t, i18n } = useTranslation()
  const inRouter = useInRouterContext()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const customBrand = usePublicSettingsStore((s) => s.branding?.custom_name)
  const passBrandName = getPassBrandName(customBrand)
  const [data, setData] = useState<AiUsageMine | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    aiApi.getMyUsage()
      .then((result) => { if (active) setData(result) })
      // Still: das Profil soll nicht wegen einer Nebenansicht eine Fehlermeldung
      // werfen. Ohne Zahlen fehlt die Karte, alles andere bleibt bedienbar.
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [])

  if (failed || !data) return null

  const numbers = new Intl.NumberFormat(i18n.language)
  const kosten = betragFormatieren(data.cost_month_micro_usd, data.cost_policy, i18n.language)

  const minuten = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 1 })
  const periods: Array<{
    key: string
    used: number
    limit: number | null
    resetAt?: string | null
    format: Intl.NumberFormat
  }> = []
  if (data.limits.five_hour_token_limit !== null && data.limits.five_hour_token_limit !== undefined) {
    periods.push({
      key: 'fiveHours',
      used: data.tokens_5h ?? 0,
      limit: data.limits.five_hour_token_limit,
      resetAt: data.reset_5h_at ?? null,
      format: numbers,
    })
  }
  periods.push(
    { key: 'today', used: data.tokens_today, limit: data.limits.daily_token_limit, resetAt: data.reset_today_at ?? null, format: numbers },
    { key: 'week', used: data.tokens_week, limit: data.limits.weekly_token_limit, resetAt: data.reset_week_at ?? null, format: numbers },
    { key: 'month', used: data.tokens_month, limit: data.limits.monthly_token_limit, resetAt: data.reset_month_at ?? null, format: numbers },
  )
  // Sprach- und Diktierminuten nur, wo es etwas zu sagen gibt: eine Grenze
  // oder Verbrauch. Wer nie spricht und keine Grenze hat, braucht keine Kachel
  // mit „0 Minuten, keine Grenze".
  const sprache = [
    { key: 'voiceMinutes', sekunden: data.realtime_seconds_month, limit: data.limits.monthly_realtime_minutes_limit ?? null },
    { key: 'dictationMinutes', sekunden: data.dictation_seconds_month, limit: data.limits.monthly_dictation_minutes_limit ?? null },
  ]
  for (const { key, sekunden, limit } of sprache) {
    if (limit !== null || sekunden > 0) periods.push({ key, used: sekunden / 60, limit, format: minuten })
  }

  return (
    <section className="msm-card space-y-4 p-6" aria-labelledby="ai-usage-mine-title">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Gauge className="h-5 w-5 text-secondary" aria-hidden="true" />
          <h2 id="ai-usage-mine-title" className="font-headline text-title-lg font-semibold text-on-surface">
            {t('ai.usage.mineTitle')}
          </h2>
        </div>
        {passesEnabled && inRouter && (
          <Link
            to="/passes"
            className="text-xs font-medium text-primary underline-offset-4 hover:underline"
          >
            {t('ai.usage.viewPassAction', { brand: passBrandName })}
          </Link>
        )}
      </div>
      <p className="max-w-3xl text-sm text-on-surface-variant">
        {passesEnabled
          ? t('ai.usage.mineDescriptionPass', { brand: passBrandName })
          : t('ai.usage.mineDescription')}
      </p>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {periods.map(({ key, used, limit, resetAt, format }) => {
          // Drei Zustände, nicht zwei. `null` heißt „keine Grenze hinterlegt“,
          // 0 heißt „gesperrt“ — und das ist das Gegenteil davon. Vorher fielen
          // beide in denselben Zweig, sodass ausgerechnet der Gesperrte unter
          // seinem „0 / 0“ las, es sei gar keine Grenze gesetzt. Die Sperre ist
          // echt: `_ensure_within` im Backend weist mit 0 jede Anfrage ab.
          // Die 0 bleibt dabei weiterhin aus der Division heraus.
          let share: number | null = null
          if (limit === 0) share = 100
          else if (limit !== null) share = Math.min(100, (used / limit) * 100)
          const resetZeit = limit !== null && limit > 0 && resetAt ? formatResetZeit(resetAt, i18n.language) : ''

          return (
            <div key={key} className="space-y-2 rounded-xl border border-outline-variant/40 bg-surface-container-low/35 p-4">
              <p className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t(`ai.usage.${key}`)}
              </p>
              <p className="text-lg font-semibold tabular-nums text-on-surface">
                {format.format(used)}
                {limit !== null && (
                  <span className="text-sm font-normal text-on-surface-variant">
                    {' / '}{format.format(limit)}
                  </span>
                )}
              </p>
              {share === null ? (
                <p className="text-xs text-on-surface-variant">{t('ai.usage.noLimit')}</p>
              ) : (
                <>
                  {/* Derselbe Balken wie bei CPU und RAM, samt seiner Schwellen
                      (`heat`: ab 70 % warnend, ab 90 % rot). Wer 90 % seines
                      Kontingents verbraucht hat, soll das sehen, ohne die Zahl
                      darüber selbst ins Verhältnis setzen zu müssen. Eine Grenze
                      von 0 landet über die 100 von oben automatisch im Roten.
                      `ariaLabel` statt `label`, weil der Periodenname schon
                      sichtbar darüber steht. */}
                  <ProgressBar value={share} heat ariaLabel={t(`ai.usage.${key}`)} />
                  {limit === 0 && (
                    // Der volle rote Balken allein bliebe zweideutig — er sieht aus
                    // wie „heute aufgebraucht, morgen wieder da“. Der Satz nennt den
                    // Unterschied: hier war nie etwas freigegeben.
                    <p className="text-xs text-status-destructive">{t('ai.usage.blocked')}</p>
                  )}
                  {resetZeit && (
                    <p className="text-xs text-on-surface-variant">
                      {t(used >= limit! ? 'ai.usage.availableAt' : 'ai.usage.nextRefillAt', { time: resetZeit })}
                    </p>
                  )}
                </>
              )}
            </div>
          )
        })}
      </div>

      <p className="text-xs text-on-surface-variant">
        {t('ai.usage.mineCost', {
          cost: kosten.primaer,
          requests: numbers.format(data.requests_month),
        })}
        {/* Der Betrag in der Währung, in der tatsächlich abgerechnet wurde.
            Er steht daneben und nicht anstelle: der Betreiber liest lieber
            Euro, prüfen kann er aber nur gegen die Dollarrechnung seines
            Anbieters. */}
        {kosten.sekundaer && (
          <span className="text-on-surface-variant/70">{` (${kosten.sekundaer})`}</span>
        )}
      </p>
    </section>
  )
}
