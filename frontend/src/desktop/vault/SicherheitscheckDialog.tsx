import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ChevronRight,
  Copy,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  WifiOff,
} from 'lucide-react'
import { Button, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, ProgressBar } from '@maunting/ui'
import { TresorVorschau } from './TresorVorschau'
import { analysierePasswortSicherheit, type PasswortSicherheitsAnalyse } from './vaultSicherheit'
import type { VaultItem } from './vaultEintrag'

export type SicherheitscheckTab = 'lecks' | 'schwach' | 'mehrfach'

const TABS: SicherheitscheckTab[] = ['lecks', 'schwach', 'mehrfach']

export interface SicherheitscheckDialogProps {
  offen: boolean
  onSchliessen: () => void
  eintraege: VaultItem[]
  /** Vorab oder im Hintergrund ermittelte HIBP-Treffer (itemId -> Fundanzahl). */
  leckTreffer?: Record<string, number>
  /** Status des automatischen oder manuellen Online-Checks. */
  checkLaeuft?: boolean
  checkGeprueft?: number
  checkGesamt?: number
  checkStatus?: 'idle' | 'aus' | 'offline' | 'leer' | 'laeuft' | 'fertig'
  /** Lokale Analyse (falls nicht übergeben, wird sie direkt berechnet). */
  analyse?: PasswortSicherheitsAnalyse
  onErneutPruefen?: () => void
  /** Öffnet den betroffenen Eintrag direkt in der Passwortliste und markiert ihn. */
  onEintragWaehlen?: (item: VaultItem) => void
}

export function SicherheitscheckDialog({
  offen,
  onSchliessen,
  eintraege,
  leckTreffer = {},
  checkLaeuft = false,
  checkGeprueft = 0,
  checkGesamt = 0,
  checkStatus = 'idle',
  analyse: analyseProp,
  onErneutPruefen,
  onEintragWaehlen,
}: SicherheitscheckDialogProps) {
  const { t, i18n } = useTranslation()
  const [tab, setTab] = useState<SicherheitscheckTab>('lecks')
  const prozentFormat = useMemo(
    () => new Intl.NumberFormat(i18n.language, { style: 'percent' }),
    [i18n.language],
  )

  const analyse = useMemo(
    () => analyseProp ?? analysierePasswortSicherheit(eintraege),
    [analyseProp, eintraege],
  )

  const leckListe = useMemo(() => {
    return eintraege
      .filter((item) => (leckTreffer[item.id] ?? 0) > 0)
      .map((item) => ({ item, count: leckTreffer[item.id] }))
      .sort((a, b) => b.count - a.count || a.item.service.localeCompare(b.item.service, 'de'))
  }, [eintraege, leckTreffer])

  const gesamtWarnungen = leckListe.length + analyse.schwach.length + analyse.mehrfach.length

  const waehleEintrag = (item: VaultItem) => {
    if (!onEintragWaehlen) return
    onEintragWaehlen(item)
    onSchliessen()
  }

  const renderEintragZeile = (
    item: VaultItem,
    badge: React.ReactNode,
    key?: string,
  ) => {
    const klickbar = Boolean(onEintragWaehlen)
    const inhalt = (
      <>
        <TresorVorschau item={item} groesse="sm" />
        <div className="min-w-0 flex-1 text-left">
          <div className="truncate text-sm font-medium text-on-surface">{item.service}</div>
          {item.username && (
            <div className="truncate font-mono text-label-sm text-on-surface-variant">
              {item.username}
            </div>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {badge}
          {klickbar && (
            <ChevronRight className="h-4 w-4 text-on-surface-variant/70" aria-hidden="true" />
          )}
        </div>
      </>
    )

    if (!klickbar) {
      return (
        <li key={key ?? item.id} className="flex items-center gap-3 px-3 py-2.5">
          {inhalt}
        </li>
      )
    }

    return (
      <li key={key ?? item.id}>
        <button
          type="button"
          onClick={() => waehleEintrag(item)}
          className="flex min-h-12 w-full items-center gap-3 px-3 py-2 text-left transition-colors hover:bg-surface-container-high/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/60"
        >
          {inhalt}
        </button>
      </li>
    )
  }

  const tabTasten = (e: React.KeyboardEvent<HTMLButtonElement>, aktuell: SicherheitscheckTab) => {
    const idx = TABS.indexOf(aktuell)
    let ziel: number | null = null
    if (e.key === 'ArrowRight') ziel = (idx + 1) % TABS.length
    else if (e.key === 'ArrowLeft') ziel = (idx - 1 + TABS.length) % TABS.length
    else if (e.key === 'Home') ziel = 0
    else if (e.key === 'End') ziel = TABS.length - 1
    if (ziel === null) return
    e.preventDefault()
    const naechster = TABS[ziel]
    setTab(naechster)
    document.getElementById(`sicherheitscheck-tab-${naechster}`)?.focus()
  }

  const reiter = (id: SicherheitscheckTab, label: string, count: number, kritisch = false) => {
    const aktiv = tab === id
    return (
      <button
        key={id}
        id={`sicherheitscheck-tab-${id}`}
        type="button"
        role="tab"
        aria-selected={aktiv}
        aria-controls={`sicherheitscheck-panel-${id}`}
        tabIndex={aktiv ? 0 : -1}
        onClick={() => setTab(id)}
        onKeyDown={(e) => tabTasten(e, id)}
        className={`flex min-h-9 flex-1 items-center justify-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/60 ${
          aktiv
            ? 'bg-surface-container-highest text-on-surface shadow-sm'
            : 'text-on-surface-variant hover:text-on-surface'
        }`}
      >
        <span className="truncate">{label}</span>
        <span
          className={`shrink-0 rounded-full px-1.5 py-0.5 text-label-sm font-semibold ${
            count > 0
              ? kritisch
                ? 'bg-status-destructive/15 text-status-destructive'
                : 'bg-status-warning/15 text-status-warning'
              : 'bg-surface-container text-on-surface-variant/70'
          }`}
        >
          {count}
        </span>
      </button>
    )
  }

  return (
    <Dialog open={offen} onOpenChange={(naechste) => !naechste && onSchliessen()}>
      <DialogContent className="max-w-lg">
        <DialogHeader className="px-5 py-4 pr-14">
          <div className="flex items-center gap-2.5">
            <div
              className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${
                gesamtWarnungen === 0 && checkStatus === 'fertig'
                  ? 'bg-status-success/15 text-status-success'
                  : 'bg-status-warning/15 text-status-warning'
              }`}
            >
              {gesamtWarnungen === 0 && checkStatus === 'fertig' ? (
                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
              ) : (
                <ShieldAlert className="h-4 w-4" aria-hidden="true" />
              )}
            </div>
            <div className="min-w-0">
              <DialogTitle className="text-sm">{t('mss.vault.dashboard.sicherheitscheck')}</DialogTitle>
              <p className="truncate text-label-sm text-on-surface-variant">
                {checkLaeuft
                  ? t('mss.vault.dashboard.sicherheitscheckLaeuft', { geprueft: checkGeprueft, gesamt: checkGesamt })
                  : t('mss.vault.sicherheit.untertitel')}
              </p>
            </div>
          </div>
        </DialogHeader>

        <div className="space-y-3 px-5 pb-4">
          {checkLaeuft && (
            <ProgressBar
              value={checkGesamt ? Math.round((checkGeprueft / checkGesamt) * 100) : 0}
              ariaLabel={t('mss.vault.dashboard.sicherheitscheck')}
            />
          )}

          {/* Einheitliche Reiter: Datenlecks, Schwach, Mehrfach */}
          <div
            role="tablist"
            aria-label={t('mss.vault.dashboard.sicherheitscheck')}
            className="flex gap-1 rounded-xl border border-outline-variant/20 bg-surface-container-low p-1"
          >
            {reiter('lecks', t('mss.vault.sicherheit.tabLecks'), leckListe.length, true)}
            {reiter('schwach', t('mss.vault.sicherheit.tabSchwach'), analyse.schwach.length)}
            {reiter('mehrfach', t('mss.vault.sicherheit.tabMehrfach'), analyse.mehrfach.length)}
          </div>

          <div
            role="tabpanel"
            id={`sicherheitscheck-panel-${tab}`}
            aria-labelledby={`sicherheitscheck-tab-${tab}`}
            className="max-h-[min(52dvh,22rem)] overflow-y-auto space-y-2.5 pr-0.5"
          >
            {tab === 'lecks' && (
              <>
                {checkStatus === 'aus' && (
                  <p className="rounded-xl border border-outline-variant/20 bg-surface-container-low px-3.5 py-3 text-xs text-on-surface-variant">
                    {t('mss.vault.dashboard.sicherheitscheckAus')}
                  </p>
                )}
                {checkStatus === 'offline' && (
                  <p className="flex items-center gap-2 rounded-xl border border-outline-variant/20 bg-surface-container-low px-3.5 py-3 text-xs text-on-surface-variant">
                    <WifiOff className="h-4 w-4 shrink-0" aria-hidden="true" />
                    {t('mss.vault.dashboard.sicherheitscheckOffline')}
                  </p>
                )}
                {checkStatus === 'leer' && (
                  <p className="rounded-xl border border-outline-variant/20 bg-surface-container-low px-3.5 py-3 text-xs text-on-surface-variant">
                    {t('mss.vault.dashboard.sicherheitscheckKeine')}
                  </p>
                )}
                {leckListe.length > 0 ? (
                  <ul className="divide-y divide-outline-variant/20 overflow-hidden rounded-xl border border-status-destructive/30 bg-status-destructive/5">
                    {leckListe.map(({ item, count }) =>
                      renderEintragZeile(
                        item,
                        <span className="rounded-full bg-status-destructive/15 px-2 py-0.5 text-label-sm font-semibold text-status-destructive">
                          {t('mss.vault.leckGefunden', { count, anzahl: count.toLocaleString(i18n.language) })}
                        </span>,
                      ),
                    )}
                  </ul>
                ) : (
                  checkStatus === 'fertig' && (
                    <p className="flex items-center gap-2 rounded-xl border border-status-success/30 bg-status-success/5 px-3.5 py-3 text-xs text-status-success">
                      <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
                      {t('mss.vault.dashboard.lecksKeine')}
                    </p>
                  )
                )}
              </>
            )}

            {tab === 'schwach' && (
              <>
                {analyse.schwach.length > 0 ? (
                  <ul className="divide-y divide-outline-variant/20 overflow-hidden rounded-xl border border-status-warning/30 bg-status-warning/5">
                    {analyse.schwach.map(({ item, punkte }) =>
                      renderEintragZeile(
                        item,
                        <span className="rounded-full bg-status-warning/15 px-2 py-0.5 text-label-sm font-semibold text-status-warning">
                          {prozentFormat.format(punkte / 100)}
                        </span>,
                      ),
                    )}
                  </ul>
                ) : (
                  <p className="flex items-center gap-2 rounded-xl border border-status-success/30 bg-status-success/5 px-3.5 py-3 text-xs text-status-success">
                    <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
                    {t('mss.vault.sicherheit.keineSchwachen')}
                  </p>
                )}
              </>
            )}

            {tab === 'mehrfach' && (
              <>
                {analyse.mehrfach.length > 0 ? (
                  <div className="space-y-2.5">
                    {analyse.mehrfach.map((gruppe) => (
                      <div
                        key={gruppe.id}
                        className="overflow-hidden rounded-xl border border-status-warning/30 bg-status-warning/5"
                      >
                        <div className="flex items-center gap-1.5 border-b border-status-warning/20 px-3 py-1.5 text-label-sm font-semibold text-status-warning">
                          <Copy className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span>{t('mss.vault.sicherheit.gruppeAnzahl', { count: gruppe.anzahl })}</span>
                        </div>
                        <ul className="divide-y divide-outline-variant/20">
                          {gruppe.items.map((item) =>
                            renderEintragZeile(item, null, `${gruppe.id}-${item.id}`),
                          )}
                        </ul>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="flex items-center gap-2 rounded-xl border border-status-success/30 bg-status-success/5 px-3.5 py-3 text-xs text-status-success">
                    <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
                    {t('mss.vault.sicherheit.keineMehrfachen')}
                  </p>
                )}
              </>
            )}
          </div>
        </div>

        <DialogFooter className="flex items-center justify-between gap-2">
          <div>
            {onErneutPruefen && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={checkLaeuft}
                onClick={onErneutPruefen}
              >
                <RefreshCw className={`mr-1.5 h-3.5 w-3.5 ${checkLaeuft ? 'animate-spin' : ''}`} aria-hidden="true" />
                {t('mss.vault.sicherheit.erneutPruefen')}
              </Button>
            )}
          </div>
          <Button type="button" variant="secondary" size="sm" onClick={onSchliessen}>
            {t('common.close')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
