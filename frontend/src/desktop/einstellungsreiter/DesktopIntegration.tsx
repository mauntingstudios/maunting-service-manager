import { useEffect, useState } from 'react'
import { emit } from '@tauri-apps/api/event'
import { disable, enable, isEnabled } from '@tauri-apps/plugin-autostart'
import { Activity, MonitorCog, Package } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Button, Switch, TabBar, type TabDef } from '@maunting/ui'
import { istAndroid } from '@/lib/istAndroid'
import { toast } from '@/stores/toastStore'
import { OVERLAY_ZUSTAND_TEST } from '../sprachKoordination'
import {
  konfigAendern,
  overlayTesten,
  setzeStatus,
  updateHerunterladen,
  updatePruefen,
  type AgentStatus,
} from '../tauri'
import { ComputerUseSektion } from './ComputerUseSektion'
import { ArtefaktInstallationSektion } from './ArtefaktInstallationSektion'
import { BrowserInstallationSektion } from './BrowserInstallationSektion'
import { Systembereich } from './Systembereich'
import { Hotkeys } from './Hotkeys'

const STATUS_REIHE: AgentStatus[] = ['bereit', 'hoert', 'denkt', 'spricht']

type DesktopTab = 'system' | 'modules' | 'diagnostics'

const DESKTOP_TABS: TabDef<DesktopTab>[] = [
  { id: 'system', labelKey: 'mss.einstellungen.desktopTabs.system', icon: MonitorCog },
  { id: 'modules', labelKey: 'mss.einstellungen.desktopTabs.modules', icon: Package },
  { id: 'diagnostics', labelKey: 'mss.einstellungen.desktopTabs.diagnostics', icon: Activity },
]

export function DesktopIntegration({
  onKonfigAenderung,
  offline = false,
}: {
  onKonfigAenderung?: () => void
  offline?: boolean
}) {
  const { t } = useTranslation()
  const isAndroid = typeof navigator !== 'undefined' && /android/i.test(navigator.userAgent)
  const [activeTab, setActiveTab] = useState<DesktopTab>('system')
  const [autostart, setAutostart] = useState<boolean | null>(null)
  const [status, setStatus] = useState<AgentStatus>('bereit')
  const [prueftUpdate, setPrueftUpdate] = useState(false)

  useEffect(() => {
    if (isAndroid) return
    void isEnabled()
      .then(setAutostart)
      .catch(() => setAutostart(null))
  }, [isAndroid])

  async function autostartUmschalten(an: boolean) {
    try {
      if (an) {
        await enable()
      } else {
        await disable()
      }
      await konfigAendern({ autostart_aktiv: an })
      setAutostart(an)
      onKonfigAenderung?.()
    } catch {
      toast.error(t('mss.einstellungen.autostartFehler'))
    }
  }

  async function statusWechseln(neu: AgentStatus) {
    setStatus(neu)
    await setzeStatus(neu).catch(() => {})
    await emit(OVERLAY_ZUSTAND_TEST, neu).catch(() => {})
  }

  return (
    <section className="msm-card space-y-5 p-5 sm:p-6">
      <div className="space-y-3">
        <h2 className="text-sm font-medium text-on-surface">
          {isAndroid ? t('mss.einstellungen.tab.app') : t('mss.einstellungen.desktopIntegration')}
        </h2>
        <div className="border-b border-outline-variant/25 pb-1">
          <TabBar
            tabs={DESKTOP_TABS}
            active={activeTab}
            onChange={setActiveTab}
            variante="underline"
            einzeilig
            ariaLabel={t('mss.einstellungen.desktopTabs.ariaLabel')}
          />
        </div>
      </div>

      {activeTab === 'system' && (
        <div className="space-y-5">
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            {!isAndroid && (
              <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/35 px-4 py-3">
                <p className="text-sm text-on-surface">{t('mss.einstellungen.autostart')}</p>
                <Switch
                  checked={autostart === true}
                  disabled={autostart === null}
                  onCheckedChange={(an) => void autostartUmschalten(an)}
                  aria-label={t('mss.einstellungen.autostart')}
                />
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/35 px-4 py-3">
              <p className="text-sm font-medium text-on-surface">{t('mss.einstellungen.systemUpdates')}</p>
              <Button
                variant="secondary"
                size="sm"
                disabled={prueftUpdate}
                onClick={() => {
                  void (async () => {
                    setPrueftUpdate(true)
                    try {
                      const res = await updatePruefen()
                      if (!res.verfuegbar) {
                        toast.success(t('mss.einstellungen.updateUpToDate'))
                        return
                      }
                      if (istAndroid()) {
                        toast.success(t('mss.einstellungen.updateAvailableVersion', { version: res.neue_version }))
                        return
                      }
                      try {
                        await updateHerunterladen()
                        toast.success(t('mss.einstellungen.updatePreparing', { version: res.neue_version }))
                      } catch {
                        toast.error(t('mss.einstellungen.updatePrepareError'))
                      }
                    } catch {
                      toast.error(t('mss.einstellungen.updateCheckError'))
                    } finally {
                      setPrueftUpdate(false)
                    }
                  })()
                }}
              >
                {prueftUpdate ? t('mss.einstellungen.checkingUpdates') : t('mss.einstellungen.checkForUpdates')}
              </Button>
            </div>
          </div>

          {!isAndroid && (
            <div className="space-y-4">
              <Hotkeys />
              {!offline && <Systembereich />}
            </div>
          )}
        </div>
      )}

      {activeTab === 'modules' && (
        <div className="space-y-4">
          <ComputerUseSektion onKonfigAenderung={onKonfigAenderung} />
          {!isAndroid && <ArtefaktInstallationSektion onKonfigAenderung={onKonfigAenderung} />}
          <BrowserInstallationSektion />
        </div>
      )}

      {activeTab === 'diagnostics' && (
        <div className="space-y-3">
          <p className="text-sm text-on-surface">{t('mss.einstellungen.diagnose')}</p>
          <div className="flex flex-wrap gap-2">
            {STATUS_REIHE.map((s) => (
              <button
                key={s}
                onClick={() => void statusWechseln(s)}
                className={`rounded-lg border px-3.5 py-2 text-sm transition-colors ${
                  status === s
                    ? 'border-primary/40 bg-primary/10 text-primary'
                    : 'border-outline-variant/40 bg-surface-container-low/40 text-on-surface-variant hover:text-on-surface'
                }`}
              >
                {t(`mss.einstellungen.status.${s}`)}
              </button>
            ))}
          </div>
          <div className="pt-1">
            <Button variant="secondary" onClick={() => void overlayTesten().catch(() => {})}>
              {t('mss.einstellungen.overlayTesten')}
            </Button>
          </div>
        </div>
      )}
    </section>
  )
}
