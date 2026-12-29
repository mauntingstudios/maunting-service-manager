import { useEffect, useState } from 'react'
import { BarChart3, List, Users } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { aiApi, type AiCostPolicy, type AiUsageEvents, type AiUsageOverview } from '@/api/ai'
import { Badge, Kurzinfo, TabBar, type TabDef } from '@maunting/ui'
import { toast } from '@/stores/toastStore'
import { betragFormatieren } from '@/utils/geld'

import { AiCostSettings } from './AiCostSettings'

type UsageView = 'users' | 'events'

/**
 * Wer wieviel KI verbraucht — die Wirkung von `ai.usage.read.all`.
 *
 * Auf Desktop als kompakte Tabellen, auf Smartphones als Kartenliste ohne
 * horizontales Scrollen. Die Währungsanzeige liegt kompakt in der Kopfzeile.
 */
export function AiUsageSettings({ canWrite = false }: { canWrite?: boolean }) {
  const { t, i18n } = useTranslation()
  const [data, setData] = useState<AiUsageOverview | null>(null)
  const [events, setEvents] = useState<AiUsageEvents | null>(null)
  const [costPolicyOverride, setCostPolicyOverride] = useState<AiCostPolicy | null>(null)
  const [view, setView] = useState<UsageView>('users')
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let active = true
    aiApi.getUsageOverview()
      .then((result) => { if (active) setData(result) })
      .catch(() => { if (active) toast.error(t('ai.usage.errors.load')) })
      .finally(() => { if (active) setLoading(false) })
    aiApi.getUsageEvents(50)
      .then((result) => { if (active) setEvents(result) })
      .catch(() => { /* still */ })
    return () => { active = false }
  }, [t])

  if (loading || !data) return null

  const activePolicy = costPolicyOverride ?? data.cost_policy
  const numbers = new Intl.NumberFormat(i18n.language)
  const minuten = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 1 })
  const geld = (micro: number) => betragFormatieren(micro, activePolicy, i18n.language)
  const zeitpunkt = new Intl.DateTimeFormat(i18n.language, {
    day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
  })

  const totalRequests = data.entries.reduce((sum, entry) => sum + entry.requests_month, 0)
  const totalCost = geld(data.total_cost_month_micro_usd)
  const hasEvents = Boolean(events && events.entries.length > 0)

  const viewTabs: TabDef<UsageView>[] = [
    { id: 'users', labelKey: 'ai.usage.views.users', icon: Users },
    { id: 'events', labelKey: 'ai.usage.views.events', icon: List },
  ]

  return (
    <section className="msm-card space-y-5 p-5 sm:p-6" aria-labelledby="ai-usage-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <BarChart3 className="h-5 w-5 text-secondary" aria-hidden="true" />
            <h3 id="ai-usage-title" className="font-headline text-title-lg font-semibold text-on-surface">
              {t('ai.usage.title')}
            </h3>
          </div>
          <p className="max-w-2xl text-sm text-on-surface-variant">{t('ai.usage.description')}</p>
        </div>
        {canWrite && (
          <AiCostSettings
            canWrite={canWrite}
            compact
            onChanged={(policy) => setCostPolicyOverride(policy)}
          />
        )}
      </div>

      {data.entries.length === 0 ? (
        <p className="rounded-lg border border-outline-variant/40 bg-surface-container-low/45 p-3 text-sm text-on-surface-variant">
          {t('ai.usage.empty')}
        </p>
      ) : (
        <>
          {/* KPI-Kopfzeile */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="rounded-xl border border-outline-variant/35 bg-surface-container-low/40 p-4">
              <div className="text-xs font-medium text-on-surface-variant">{t('ai.usage.kpi.cost')}</div>
              <div className="mt-1 text-xl font-semibold tabular-nums text-on-surface">
                {totalCost.primaer}
              </div>
              {totalCost.sekundaer && (
                <div className="text-xs tabular-nums text-on-surface-variant">{totalCost.sekundaer}</div>
              )}
            </div>
            <div className="rounded-xl border border-outline-variant/35 bg-surface-container-low/40 p-4">
              <div className="text-xs font-medium text-on-surface-variant">{t('ai.usage.kpi.tokens')}</div>
              <div className="mt-1 text-xl font-semibold tabular-nums text-on-surface">
                {numbers.format(data.total_tokens_month)}
              </div>
              <div className="text-xs text-on-surface-variant">{t('ai.usage.month')}</div>
            </div>
            <div className="rounded-xl border border-outline-variant/35 bg-surface-container-low/40 p-4">
              <div className="text-xs font-medium text-on-surface-variant">{t('ai.usage.kpi.activity')}</div>
              <div className="mt-1 text-xl font-semibold tabular-nums text-on-surface">
                {numbers.format(totalRequests)}
              </div>
              <div className="text-xs text-on-surface-variant">
                {t('ai.usage.kpi.usersCount', { count: data.entries.length })}
              </div>
            </div>
          </div>

          {hasEvents && (
            <div className="border-b border-outline-variant/25 pb-1">
              <TabBar
                tabs={viewTabs}
                active={view}
                onChange={setView}
                variante="underline"
                einzeilig
                ariaLabel={t('ai.usage.viewsAriaLabel')}
              />
            </div>
          )}

          {(view === 'users' || !hasEvents) && (
            <>
              {/* Mobile Kartenliste */}
              <ul className="space-y-2.5 md:hidden">
                {data.entries.map((entry) => {
                  const betrag = geld(entry.cost_month_micro_usd)
                  return (
                    <li
                      key={entry.user_id}
                      className="space-y-2.5 rounded-xl border border-outline-variant/35 bg-surface-container-low/35 p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-sm font-semibold text-on-surface">{entry.username}</span>
                        <span className="shrink-0 text-sm font-semibold tabular-nums text-on-surface">
                          {betrag.primaer}
                        </span>
                      </div>
                      <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
                        <div className="flex justify-between gap-2">
                          <span className="text-on-surface-variant">{t('ai.usage.today')}</span>
                          <span className="tabular-nums text-on-surface">{numbers.format(entry.tokens_today)}</span>
                        </div>
                        <div className="flex justify-between gap-2">
                          <span className="text-on-surface-variant">{t('ai.usage.week')}</span>
                          <span className="tabular-nums text-on-surface">{numbers.format(entry.tokens_week)}</span>
                        </div>
                        <div className="flex justify-between gap-2">
                          <span className="text-on-surface-variant">{t('ai.usage.month')}</span>
                          <span className="tabular-nums font-medium text-on-surface">{numbers.format(entry.tokens_month)}</span>
                        </div>
                        <div className="flex justify-between gap-2">
                          <span className="text-on-surface-variant">{t('ai.usage.requests')}</span>
                          <span className="tabular-nums text-on-surface">{numbers.format(entry.requests_month)}</span>
                        </div>
                      </div>
                    </li>
                  )
                })}
              </ul>

              {/* Desktop Tabelle */}
              <div className="hidden overflow-x-auto md:block">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-outline-variant/40 text-left text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                      <th scope="col" className="py-2 pr-4">{t('ai.usage.user')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.today')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.week')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.month')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.voiceMinutes')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.requests')}</th>
                      <th scope="col" className="py-2 text-right">{t('ai.usage.cost')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.entries.map((entry) => (
                      <tr key={entry.user_id} className="border-b border-outline-variant/20 last:border-0">
                        <td className="py-2 pr-4 text-on-surface">{entry.username}</td>
                        <td className="py-2 pr-4 text-right tabular-nums text-on-surface-variant">{numbers.format(entry.tokens_today)}</td>
                        <td className="py-2 pr-4 text-right tabular-nums text-on-surface-variant">{numbers.format(entry.tokens_week)}</td>
                        <td className="py-2 pr-4 text-right tabular-nums text-on-surface">{numbers.format(entry.tokens_month)}</td>
                        <td className="py-2 pr-4 text-right tabular-nums text-on-surface-variant">{minuten.format((entry.realtime_seconds_month ?? 0) / 60)}</td>
                        <td className="py-2 pr-4 text-right tabular-nums text-on-surface-variant">{numbers.format(entry.requests_month)}</td>
                        <td className="py-2 text-right tabular-nums text-on-surface">{geld(entry.cost_month_micro_usd).primaer}</td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr className="border-t border-outline-variant/40 font-semibold">
                      <td className="py-2 pr-4 text-on-surface">{t('ai.usage.total')}</td>
                      <td colSpan={2} />
                      <td className="py-2 pr-4 text-right tabular-nums text-on-surface">{numbers.format(data.total_tokens_month)}</td>
                      <td colSpan={2} />
                      <td className="py-2 text-right tabular-nums text-on-surface">
                        {totalCost.primaer}
                        {totalCost.sekundaer && (
                          <span className="block text-xs font-normal text-on-surface-variant">
                            {totalCost.sekundaer}
                          </span>
                        )}
                      </td>
                    </tr>
                  </tfoot>
                </table>
              </div>
              <p className="text-xs text-on-surface-variant">{t('ai.usage.hint')}</p>
            </>
          )}

          {view === 'events' && events && events.entries.length > 0 && (
            <div className="space-y-3">
              <p className="max-w-3xl text-xs text-on-surface-variant">
                {t('ai.usage.events.description')}
              </p>

              {/* Mobile Kartenliste */}
              <ul className="space-y-2.5 md:hidden">
                {events.entries.map((event) => {
                  const betrag = betragFormatieren(event.cost_micro_usd, activePolicy, i18n.language)
                  const herkunft = event.cost_source ?? 'unknown'
                  const zweck = event.zweck === 'gedaechtnis'
                    ? t('ai.usage.events.purposes.memory')
                    : event.zweck === 'ethik'
                      ? t('ai.usage.events.purposes.ethics')
                      : null
                  return (
                    <li
                      key={event.id}
                      className="space-y-2 rounded-xl border border-outline-variant/35 bg-surface-container-low/35 p-3.5"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="truncate font-mono text-xs font-medium text-on-surface">
                            {event.model ?? '—'}
                          </div>
                          <div className="mt-0.5 text-label-sm text-on-surface-variant">
                            {event.username} · {zeitpunkt.format(new Date(event.created_at))}
                            {zweck ? ` · ${zweck}` : ''}
                          </div>
                        </div>
                        <span className="shrink-0 text-sm font-semibold tabular-nums text-on-surface">
                          {betrag.primaer}
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-label-sm text-on-surface-variant">
                        <span className="tabular-nums">
                          {t('ai.usage.events.input')}: {event.prompt_tokens === null ? '—' : numbers.format(event.prompt_tokens)}
                          {' · '}
                          {t('ai.usage.events.output')}: {event.completion_tokens === null ? '—' : numbers.format(event.completion_tokens)}
                        </span>
                        <Badge variant={herkunft === 'provider' ? 'default' : 'warning'}>
                          {t(`ai.usage.events.sources.${herkunft}`)}
                        </Badge>
                      </div>
                    </li>
                  )
                })}
              </ul>

              {/* Desktop Tabelle */}
              <div className="hidden overflow-x-auto md:block">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-outline-variant/40 text-left text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                      <th scope="col" className="py-2 pr-4">{t('ai.usage.events.when')}</th>
                      <th scope="col" className="py-2 pr-4">{t('ai.usage.user')}</th>
                      <th scope="col" className="py-2 pr-4">{t('ai.usage.events.model')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.events.input')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.events.output')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.events.cached')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.events.cacheWritten')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.events.calls')}</th>
                      <th scope="col" className="py-2 pr-4 text-right">{t('ai.usage.cost')}</th>
                      <th scope="col" className="py-2">{t('ai.usage.events.source')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {events.entries.map((event) => {
                      const betrag = betragFormatieren(event.cost_micro_usd, activePolicy, i18n.language)
                      const herkunft = event.cost_source ?? 'unknown'
                      const zweck = event.zweck === 'gedaechtnis'
                        ? t('ai.usage.events.purposes.memory')
                        : event.zweck === 'ethik'
                          ? t('ai.usage.events.purposes.ethics')
                          : null
                      return (
                        <tr key={event.id} className="border-b border-outline-variant/20 last:border-0">
                          <td className="whitespace-nowrap py-2 pr-4 text-on-surface-variant">
                            {zeitpunkt.format(new Date(event.created_at))}
                          </td>
                          <td className="py-2 pr-4 text-on-surface-variant">{event.username}</td>
                          <td className="py-2 pr-4 text-on-surface-variant">
                            {event.model ?? '—'}
                            {zweck && <span className="block text-xs">{zweck}</span>}
                          </td>
                          <td className="py-2 pr-4 text-right tabular-nums text-on-surface-variant">
                            {event.prompt_tokens === null ? '—' : numbers.format(event.prompt_tokens)}
                          </td>
                          <td className="py-2 pr-4 text-right tabular-nums text-on-surface-variant">
                            {event.completion_tokens === null ? '—' : numbers.format(event.completion_tokens)}
                          </td>
                          <td className="py-2 pr-4 text-right tabular-nums text-on-surface-variant">
                            {event.cached_tokens === null ? '—' : numbers.format(event.cached_tokens)}
                          </td>
                          <td className="py-2 pr-4 text-right tabular-nums text-on-surface-variant">
                            {event.cache_write_tokens === null ? '—' : numbers.format(event.cache_write_tokens)}
                          </td>
                          <td className="py-2 pr-4 text-right tabular-nums text-on-surface-variant">
                            {event.provider_requests === null ? '—' : numbers.format(event.provider_requests)}
                          </td>
                          <td className="py-2 pr-4 text-right tabular-nums text-on-surface">
                            {betrag.sekundaer
                              ? <Kurzinfo text={betrag.sekundaer} seite="ende">{betrag.primaer}</Kurzinfo>
                              : betrag.primaer}
                          </td>
                          <td className="py-2">
                            <span
                              className={
                                herkunft === 'provider'
                                  ? 'text-xs text-on-surface-variant'
                                  : 'text-xs text-status-warning'
                              }
                            >
                              {t(`ai.usage.events.sources.${herkunft}`)}
                            </span>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
              {events.has_more && (
                <p className="text-xs text-on-surface-variant">{t('ai.usage.events.more')}</p>
              )}
            </div>
          )}
        </>
      )}
    </section>
  )
}
