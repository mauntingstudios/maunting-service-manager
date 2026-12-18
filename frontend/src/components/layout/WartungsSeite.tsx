import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Clock, RefreshCw, Wrench } from 'lucide-react'
import { Badge, Button, Card } from '@maunting/ui'
import { api, apiUrl } from '@/api/client'
import { Logo } from '@/components/Logo'
import { usePanelWartungStore } from '@/stores/panelWartungStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

interface PublicMaintenanceAntwort {
  panel?: Record<string, unknown> | null
}

function endsText(wert: string | null, sprache: string | undefined, hinweis: string): string | null {
  if (!wert) return null
  const datum = new Date(wert)
  if (Number.isNaN(datum.getTime())) return null
  try {
    return hinweis.replace(
      '{zeit}',
      new Intl.DateTimeFormat(sprache, { dateStyle: 'medium', timeStyle: 'short' }).format(datum),
    )
  } catch {
    return null
  }
}

/**
 * Vollbild-Wartungsseite für normale Nutzer während einer Panel-Wartung.
 * Nutzt Designsystem-Bausteine und Tokens, zeigt Betreiber-Branding
 * (Whitelabel) und folgt Hell/Dunkel dem System. Betreiber mit
 * `monitoring.operator.manage` umgeht die Middleware und erreicht diese Seite
 * nicht.
 */
export function WartungsSeite() {
  const { t, i18n } = useTranslation()
  const titel = usePanelWartungStore((s) => s.titel)
  const grund = usePanelWartungStore((s) => s.grund)
  const wiederholenIn = usePanelWartungStore((s) => s.wiederholenIn)
  const endsAt = usePanelWartungStore((s) => s.endsAt)
  const wartungBranding = usePanelWartungStore((s) => s.branding)
  const publicBranding = usePublicSettingsStore((s) => s.branding)
  const [prueft, setPrueft] = useState(false)
  const [hinweis, setHinweis] = useState<string | null>(null)
  const [logoFehler, setLogoFehler] = useState(false)

  const anzeigeName = wartungBranding?.name || publicBranding.name || t('wartungsseite.brandDefault')
  const tagline = wartungBranding?.tagline || publicBranding.tagline || ''
  const eigenesLogo =
    !logoFehler &&
    ((wartungBranding?.logoMode === 'custom' && wartungBranding.logoUrl) ||
      (publicBranding.logo_mode === 'custom' && publicBranding.logo_url) ||
      null)

  const pruefe = useCallback(async () => {
    setPrueft(true)
    setHinweis(null)
    try {
      const antwort = await api<PublicMaintenanceAntwort>('/monitoring/maintenance/public')
      const panel = antwort?.panel
      if (panel && typeof panel === 'object' && panel.active) {
        usePanelWartungStore.getState().melde(panel)
        setHinweis(t('wartungsseite.stillActive'))
      } else {
        usePanelWartungStore.getState().beende()
      }
    } catch {
      setHinweis(t('wartungsseite.retryFailed'))
    } finally {
      setPrueft(false)
    }
  }, [t])

  useEffect(() => {
    const takt = Math.max(5_000, Math.min(30_000, wiederholenIn * 1_000))
    const interval = window.setInterval(() => void pruefe(), takt)
    return () => window.clearInterval(interval)
  }, [pruefe, wiederholenIn])

  const ende = endsText(endsAt, i18n.language || undefined, t('wartungsseite.endsAt'))

  return (
    <div className="msm-wartungsseite relative isolate flex min-h-[100dvh] w-full items-center justify-center overflow-hidden px-4 py-10 sm:py-16">
      <main className="relative z-10 w-full max-w-xl">
        <Card
          className="msm-wartungsseite-karte relative overflow-hidden rounded-[1.35rem] border p-0"
          style={{
            background: 'var(--w-card)',
            borderColor: 'var(--w-line)',
          }}
        >
          <div
            className="h-0.5 w-full"
            style={{ background: 'linear-gradient(90deg, transparent, var(--w-accent), transparent)' }}
            aria-hidden="true"
          />
          <div className="flex flex-col items-center gap-2 px-6 py-10 text-center sm:px-10 sm:py-12">
            {eigenesLogo ? (
              <img
                src={apiUrl(eigenesLogo)}
                alt={anzeigeName}
                width={80}
                height={80}
                className="msm-wartungsseite-logo h-20 w-20 rounded-full border object-cover"
                onError={() => setLogoFehler(true)}
              />
            ) : (
              <Logo size="lg" />
            )}

            <p className="mt-2 font-headline text-xs font-bold uppercase tracking-[0.16em] text-[var(--w-accent)]">
              {anzeigeName}
            </p>
            {tagline && <p className="text-xs text-[var(--w-muted)]">{tagline}</p>}

            <Badge variant="warning" className="mt-4 gap-1.5 px-3 py-1 uppercase tracking-[0.18em]">
              <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
              {t('wartungsseite.badge')}
            </Badge>

            <h1 className="mt-3 font-headline text-3xl font-extrabold tracking-tight text-[var(--w-text)] sm:text-4xl">
              {titel || t('wartungsseite.defaultTitle')}
            </h1>
            <p className="max-w-md text-base leading-relaxed text-[var(--w-muted)]">
              {grund || t('wartungsseite.defaultReason')}
            </p>

            {ende && (
              <p className="mt-1 inline-flex items-center gap-1.5 text-sm text-[var(--w-muted)]">
                <Clock className="h-4 w-4" aria-hidden="true" />
                {ende}
              </p>
            )}

            <div className="mt-6 flex flex-col items-center gap-3">
              <Button
                variant="primary"
                size="lg"
                onClick={() => void pruefe()}
                disabled={prueft}
                className="min-w-44"
              >
                <RefreshCw
                  className={`h-4 w-4 ${prueft ? 'animate-spin' : ''}`}
                  aria-hidden="true"
                />
                {prueft ? t('wartungsseite.checking') : t('wartungsseite.retry')}
              </Button>
              {hinweis && (
                <p role="status" className="text-sm text-[var(--w-muted)]">
                  {hinweis}
                </p>
              )}
            </div>
          </div>
        </Card>
      </main>
    </div>
  )
}
