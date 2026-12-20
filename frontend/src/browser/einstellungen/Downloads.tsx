import { useEffect, useState } from 'react'
import { open as ordnerWaehlen } from '@tauri-apps/plugin-dialog'
import { useTranslation } from 'react-i18next'

import { Button, Dropdown, type DropdownOption, Input } from '@maunting/ui'
import { toast } from '@/stores/toastStore'

import { useGeraetKonfig } from '../services/geraetKonfig'
import { nativ } from '../services/nativ'
import { istAndroid } from '../services/plattform'
import { Abschnitt, Aktionszeile, Schalterzeile } from './bausteine'

/** Unter Android lädt der Browser selbst nach „Download“: kein Ordner, keine Rückfrage, kein Virenschutz. */
function DownloadsAndroid() {
  const { t } = useTranslation()
  return (
    <Abschnitt titel={t('browser.einstellungen.kategorie.downloads')}>
      <p className="text-body-sm text-on-surface-variant">{t('browser.einstellungen.downloadsAndroid')}</p>
    </Abschnitt>
  )
}

export function Downloads() {
  return istAndroid() ? <DownloadsAndroid /> : <DownloadsDesktop />
}

function DownloadsDesktop() {
  const { t } = useTranslation()
  const konfig = useGeraetKonfig((s) => s.konfig)
  const aendern = useGeraetKonfig((s) => s.aendern)
  const [ordner, setOrdner] = useState<string | null>(null)
  const [limitEingabe, setLimitEingabe] = useState<string>(String(konfig?.download_limit_kbs ?? 0))

  useEffect(() => {
    void nativ.downloadOrdner().then(setOrdner).catch(() => null)
  }, [konfig?.download_ordner])

  useEffect(() => {
    setLimitEingabe(String(konfig?.download_limit_kbs ?? 0))
  }, [konfig?.download_limit_kbs])

  const setzen = (download_ordner: string | null) =>
    aendern({ download_ordner }).catch((e) => toast.error(e instanceof Error ? e.message : String(e)))

  const limitSpeichern = () => {
    const roh = Number.parseInt(limitEingabe.trim(), 10)
    const wert = Number.isFinite(roh) && roh > 0 ? roh : 0
    setLimitEingabe(String(wert))
    void aendern({ download_limit_kbs: wert }).catch((e) => toast.error(e instanceof Error ? e.message : String(e)))
  }

  const segmentOptionen: DropdownOption[] = [1, 2, 4, 8].map((n) => ({
    value: String(n),
    label: n === 1 ? t('browser.einstellungen.downloadSegmenteEinzeln') : t('browser.einstellungen.downloadSegmenteAnzahl', { anzahl: n }),
  }))

  const waehlen = async () => {
    const gewaehlt = await ordnerWaehlen({ directory: true, multiple: false }).catch(() => null)
    if (typeof gewaehlt === 'string') await setzen(gewaehlt)
  }

  return (
    <Abschnitt titel={t('browser.einstellungen.kategorie.downloads')}>
      <Aktionszeile name={t('browser.einstellungen.ordner')} hinweis={ordner ?? '…'}>
        {konfig?.download_ordner && (
          <Button variant="ghost" size="sm" onClick={() => void setzen(null)}>
            {t('browser.einstellungen.ordnerStandard')}
          </Button>
        )}
        <Button variant="secondary" size="sm" onClick={() => void waehlen()}>
          {t('browser.einstellungen.ordnerWaehlen')}
        </Button>
      </Aktionszeile>
      <Schalterzeile
        name={t('browser.einstellungen.downloadFragen')}
        hinweis={t('browser.einstellungen.downloadFragenHinweis')}
        an={konfig?.download_fragen ?? false}
        aendern={(download_fragen) => void aendern({ download_fragen }).catch((e) => toast.error(e instanceof Error ? e.message : String(e)))}
      />
      <Aktionszeile
        name={t('browser.einstellungen.downloadSegmente')}
        hinweis={t('browser.einstellungen.downloadSegmenteHinweis')}
      >
        <div className="w-40">
          <Dropdown
            value={String(konfig?.download_segmente ?? 4)}
            onChange={(wert) =>
              void aendern({ download_segmente: Number.parseInt(wert, 10) || 4 }).catch((e) =>
                toast.error(e instanceof Error ? e.message : String(e)),
              )
            }
            options={segmentOptionen}
            aria-label={t('browser.einstellungen.downloadSegmente')}
          />
        </div>
      </Aktionszeile>
      <Aktionszeile
        name={t('browser.einstellungen.downloadLimit')}
        hinweis={t('browser.einstellungen.downloadLimitHinweis')}
      >
        <div className="flex items-center gap-2">
          <Input
            type="number"
            min={0}
            step={100}
            value={limitEingabe}
            onChange={(e) => setLimitEingabe(e.target.value)}
            onBlur={limitSpeichern}
            onKeyDown={(e) => {
              if (e.key === 'Enter') limitSpeichern()
            }}
            aria-label={t('browser.einstellungen.downloadLimit')}
            className="w-28"
          />
          <span className="text-label-sm text-on-surface-variant">KB/s</span>
        </div>
      </Aktionszeile>
      <p className="text-label-sm text-on-surface-variant">{t('browser.einstellungen.virenschutzHinweis')}</p>
    </Abschnitt>
  )
}
