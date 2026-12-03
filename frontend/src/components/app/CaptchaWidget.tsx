import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@maunting/ui'
import { api } from '@/api/client'

declare global {
  interface Window {
    turnstile?: {
      render: (container: HTMLElement, options: any) => any
      reset?: (id: any) => void
      remove: (id: any) => void
    }
    hcaptcha?: {
      render: (container: HTMLElement, options: any) => any
      reset: (id: any) => void
    }
    grecaptcha?: {
      render: (container: HTMLElement, options: any) => any
      reset: (id: any) => void
    }
  }
}

/**
 * - `loading`: Konfiguration oder Anbieterskript noch nicht da
 * - `ready`: Widget steht, wartet auf den Menschen
 * - `verified`: gültiges Token liegt vor
 * - `failed`: Skript oder Konfiguration nicht ladbar
 * - `disabled`: keine Sicherheitsabfrage konfiguriert
 */
export type CaptchaStatus = 'loading' | 'ready' | 'verified' | 'failed' | 'disabled'

/** Solange das gilt, bleiben Anmelden und Social Login gesperrt. */
export function captchaSperrt(status: CaptchaStatus): boolean {
  return status !== 'verified' && status !== 'disabled'
}

interface CaptchaWidgetProps {
  onVerify: (token: string) => void
  onStatusChange?: (status: CaptchaStatus) => void
  resetKey?: any
  scope?: 'shop'
}

interface CaptchaConfig {
  enabled: boolean
  provider: 'altcha' | 'turnstile' | 'hcaptcha' | 'recaptcha' | 'none'
  site_key: string
}

const EXTERNAL_PROVIDER_LABELS: Record<'turnstile' | 'hcaptcha' | 'recaptcha', string> = {
  turnstile: 'Cloudflare Turnstile',
  hcaptcha: 'hCaptcha',
  recaptcha: 'Google reCAPTCHA',
}

function isExternalProvider(
  provider?: CaptchaConfig['provider'] | null,
): provider is 'turnstile' | 'hcaptcha' | 'recaptcha' {
  return provider === 'turnstile' || provider === 'hcaptcha' || provider === 'recaptcha'
}

export function CaptchaWidget({ onVerify, onStatusChange, resetKey, scope }: CaptchaWidgetProps) {
  const { t, i18n } = useTranslation()
  const [config, setConfig] = useState<CaptchaConfig | null>(null)
  const [consentedProvider, setConsentedProvider] = useState<string | null>(null)
  const [retryCount, setRetryCount] = useState(0)
  // Ohne diesen Zustand endet ein geblocktes Anbieterskript in einem leeren
  // Kasten: der Benutzer sendet ohne Token, das Backend lehnt ab, und der
  // einzige Hinweis steht in der Browserkonsole.
  const [loadFailed, setLoadFailed] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)
  const widgetIdRef = useRef<any>(null)
  // Die Anbieter behalten die Rückrufe vom ersten Rendern; über Refs sehen sie
  // trotzdem immer die aktuellen Funktionen der Seite.
  const onVerifyRef = useRef(onVerify)
  const onStatusRef = useRef(onStatusChange)
  onVerifyRef.current = onVerify
  onStatusRef.current = onStatusChange

  const melde = (status: CaptchaStatus) => onStatusRef.current?.(status)

  const scopeQuery = scope === 'shop' ? '?scope=shop' : ''
  const isExternal = isExternalProvider(config?.provider)
  const hasConsent = !isExternal || consentedProvider === config?.provider

  useEffect(() => {
    let active = true
    setLoadFailed(false)
    widgetIdRef.current = null
    melde('loading')
    api<CaptchaConfig>(`/auth/captcha-config${scopeQuery}`)
      .then((data) => {
        if (!active) return
        setConfig(data)
        if (!data.enabled || data.provider === 'none') {
          melde('disabled')
        } else if (isExternalProvider(data.provider)) {
          melde('ready')
        }
      })
      .catch((err) => {
        console.error('Failed to load CAPTCHA config:', err)
        // Ohne Konfiguration wissen wir nicht, ob das Backend eine Abfrage
        // verlangt. Gesperrt bleiben ist die ehrliche Antwort.
        if (!active) return
        setLoadFailed(true)
        melde('failed')
      })
    return () => {
      active = false
    }
  }, [scopeQuery])

  useEffect(() => {
    if (resetKey === undefined || !containerRef.current) return
    if (config?.provider === 'altcha') {
      const widget = containerRef.current.querySelector('altcha-widget') as any
      if (widget) {
        api<Record<string, unknown>>(`/auth/captcha-challenge${scopeQuery}`)
          .then((fresh) => {
            widget.setAttribute('challenge', JSON.stringify(fresh))
            if (typeof widget.reset === 'function') {
              widget.reset()
            }
            onVerifyRef.current('')
            melde('ready')
          })
          .catch(() => {
            if (typeof widget.reset === 'function') {
              widget.reset()
            }
            onVerifyRef.current('')
            melde('ready')
          })
      }
    } else if (widgetIdRef.current !== null) {
      if (config?.provider === 'turnstile' && window.turnstile?.reset) {
        window.turnstile.reset(widgetIdRef.current)
        onVerifyRef.current('')
        melde('ready')
      } else if (config?.provider === 'hcaptcha' && window.hcaptcha?.reset) {
        window.hcaptcha.reset(widgetIdRef.current)
        onVerifyRef.current('')
        melde('ready')
      } else if (config?.provider === 'recaptcha' && window.grecaptcha?.reset) {
        window.grecaptcha.reset(widgetIdRef.current)
        onVerifyRef.current('')
        melde('ready')
      }
    }
  }, [resetKey, config?.provider, scopeQuery])

  useEffect(() => {
    if (!config || !config.enabled || !containerRef.current || !hasConsent) return

    const provider = config.provider
    const siteKey = config.site_key

    if (provider === 'altcha') {
      let active = true
      Promise.all([
        import('altcha'),
        api<Record<string, unknown>>(`/auth/captcha-challenge${scopeQuery}`),
      ])
        .then(([_, challengeData]) => {
          if (!active || !containerRef.current) return
          containerRef.current.innerHTML = ''
          const lang = (i18n.language || 'de').startsWith('de') ? 'de' : 'en'
          // ALTCHA 3 kennt kein `strings`-Attribut mehr; die Texte stehen je
          // Sprache in `$altcha.i18n`, und das Hauptpaket bringt nur Englisch
          // mit. Ohne diesen Eintrag stand auch in der deutschen Oberfläche
          // „I'm not a robot“ (bis 03.10.2026).
          const altchaTexte = (globalThis as { $altcha?: { i18n?: { get: (l: string) => Record<string, string> | undefined; set: (l: string, w: Record<string, string>) => void } } }).$altcha?.i18n
          altchaTexte?.set(lang, {
            ...(altchaTexte.get('en') ?? {}),
            label: t('captcha.altcha.label'),
            verifying: t('captcha.altcha.verifying'),
            verified: t('captcha.altcha.verified'),
            error: t('captcha.altcha.error'),
            expired: t('captcha.altcha.expired'),
            loading: t('captcha.altcha.loading'),
            reload: t('common.reload'),
            verificationRequired: t('captcha.altcha.verificationRequired'),
            waitAlert: t('captcha.altcha.waitAlert'),
          })
          const widget = document.createElement('altcha-widget')
          widget.setAttribute('challenge', JSON.stringify(challengeData))
          widget.setAttribute('auto', 'onload')
          widget.setAttribute('configuration', JSON.stringify({ hideFooter: true, hideLogo: true, language: lang }))
          widget.setAttribute('hidefooter', 'true')
          widget.setAttribute('hidelogo', 'true')
          widget.style.setProperty('--altcha-border-radius', '0.75rem')
          widget.style.setProperty('--altcha-max-width', '100%')
          if (typeof (widget as any).configure === 'function') {
            ;(widget as any).configure({ hideFooter: true, hideLogo: true, language: lang })
          }
          widget.setAttribute('language', lang)
          const isDark = typeof document !== 'undefined' && document.documentElement.classList.contains('dark')
          widget.setAttribute('theme', isDark ? 'dark' : 'auto')

          const handleStateChange = (ev: Event) => {
            const customEv = ev as CustomEvent
            const st = customEv.detail?.state
            if (st === 'verified' && customEv.detail?.payload) {
              onVerifyRef.current(customEv.detail.payload)
              melde('verified')
            } else if (st === 'expired' || st === 'unverified') {
              onVerifyRef.current('')
              melde('ready')
            } else if (st === 'error') {
              onVerifyRef.current('')
              setLoadFailed(true)
              melde('failed')
            }
          }
          const handleVerified = (ev: Event) => {
            const customEv = ev as CustomEvent
            if (customEv.detail?.payload) {
              onVerifyRef.current(customEv.detail.payload)
              melde('verified')
            }
          }
          const handleExpired = () => {
            onVerifyRef.current('')
            melde('ready')
            api<Record<string, unknown>>(`/auth/captcha-challenge${scopeQuery}`)
              .then((fresh) => {
                widget.setAttribute('challenge', JSON.stringify(fresh))
                if (typeof widget.reset === 'function') widget.reset()
              })
              .catch(() => {})
          }
          const handleError = () => {
            onVerifyRef.current('')
            setLoadFailed(true)
            melde('failed')
          }

          widget.addEventListener('statechange', handleStateChange)
          widget.addEventListener('verified', handleVerified)
          widget.addEventListener('expired', handleExpired)
          widget.addEventListener('error', handleError)
          containerRef.current.appendChild(widget)
          if (typeof (widget as any).configure === 'function') {
            ;(widget as any).configure({ hideFooter: true, hideLogo: true })
          }
          // Das Widget steht; gesperrt bleibt es, bis es `verified` meldet.
          melde('ready')
        })
        .catch((err) => {
          console.error('Failed to load ALTCHA widget:', err)
          if (!active) return
          setLoadFailed(true)
          melde('failed')
        })

      return () => {
        active = false
        if (containerRef.current) {
          containerRef.current.innerHTML = ''
        }
      }
    }

    let scriptUrl = ''
    let checkGlobal = ''
    if (provider === 'turnstile') {
      scriptUrl = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'
      checkGlobal = 'turnstile'
    } else if (provider === 'hcaptcha') {
      scriptUrl = 'https://js.hcaptcha.com/1/api.js?render=explicit'
      checkGlobal = 'hcaptcha'
    } else if (provider === 'recaptcha') {
      scriptUrl = 'https://www.google.com/recaptcha/api.js?render=explicit'
      checkGlobal = 'grecaptcha'
    } else {
      return
    }

    // Tokens laufen ab (Turnstile nach 300 s) und gelten nur einmal. Ein
    // abgelaufenes Token sperrt deshalb wieder, statt still weiterzugelten.
    const options = {
      sitekey: siteKey,
      callback: (token: string) => {
        onVerifyRef.current(token)
        melde('verified')
      },
      'expired-callback': () => {
        onVerifyRef.current('')
        melde('ready')
      },
      'error-callback': () => {
        onVerifyRef.current('')
        melde('ready')
      },
    }

    const initWidget = () => {
      if (!containerRef.current) return
      containerRef.current.innerHTML = ''
      const widgetDiv = document.createElement('div')
      containerRef.current.appendChild(widgetDiv)

      try {
        if (provider === 'turnstile' && window.turnstile) {
          widgetIdRef.current = window.turnstile.render(widgetDiv, options)
        } else if (provider === 'hcaptcha' && window.hcaptcha) {
          widgetIdRef.current = window.hcaptcha.render(widgetDiv, options)
        } else if (provider === 'recaptcha' && window.grecaptcha) {
          widgetIdRef.current = window.grecaptcha.render(widgetDiv, options)
        }
        melde('ready')
      } catch (err) {
        console.error('Failed to render CAPTCHA:', err)
        setLoadFailed(true)
        melde('failed')
      }
    }

    let checkInterval: ReturnType<typeof setInterval> | null = null
    let scriptEl: HTMLScriptElement | null = null
    let scriptCreatedHere = false
    let handleLoad: (() => void) | null = null

    const scheitern = () => {
      if (scriptCreatedHere && scriptEl?.parentNode) {
        scriptEl.remove()
      }
      setLoadFailed(true)
      melde('failed')
    }

    if ((window as any)[checkGlobal]) {
      initWidget()
    } else {
      const baseSrc = scriptUrl.split('?')[0]
      scriptEl = document.querySelector(`script[src^="${baseSrc}"]`) as HTMLScriptElement | null
      if (!scriptEl) {
        scriptEl = document.createElement('script')
        scriptEl.src = scriptUrl
        scriptEl.async = true
        scriptEl.defer = true
        scriptCreatedHere = true
        document.head.appendChild(scriptEl)
      }

      handleLoad = () => {
        let attempts = 0
        checkInterval = setInterval(() => {
          attempts++
          if ((window as any)[checkGlobal]) {
            if (checkInterval) clearInterval(checkInterval)
            initWidget()
          } else if (attempts > 50) {
            if (checkInterval) clearInterval(checkInterval)
            scheitern()
          }
        }, 100)
      }

      // Wird das Skript geblockt, feuert `load` nie — ohne diesen Listener
      // liefe nicht einmal der Timeout oben, und es bliebe vollständig still.
      scriptEl.addEventListener('load', handleLoad)
      scriptEl.addEventListener('error', scheitern)
    }

    return () => {
      if (checkInterval) clearInterval(checkInterval)
      if (scriptEl && handleLoad) {
        scriptEl.removeEventListener('load', handleLoad)
        scriptEl.removeEventListener('error', scheitern)
      }
      try {
        if (widgetIdRef.current !== null) {
          if (provider === 'turnstile' && window.turnstile) {
            window.turnstile.remove(widgetIdRef.current)
          } else if (provider === 'hcaptcha' && window.hcaptcha) {
            window.hcaptcha.reset(widgetIdRef.current)
          } else if (provider === 'recaptcha' && window.grecaptcha) {
            window.grecaptcha.reset(widgetIdRef.current)
          }
          widgetIdRef.current = null
        }
      } catch (e) {
        // Ignore cleanup errors
      }
    }
  }, [config, hasConsent, scopeQuery, retryCount])

  const erlaubeExternesCaptcha = (provider: CaptchaConfig['provider'], retry = false) => {
    setLoadFailed(false)
    setConsentedProvider(provider)
    if (retry) setRetryCount((c) => c + 1)
  }

  if (loadFailed) {
    return (
      <div className="my-4 flex flex-col items-center gap-2 text-center">
        <p role="alert" className="font-body-md text-sm text-error">
          {t('auth.captchaLoadFailed')}
        </p>
        {isExternal && (
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => erlaubeExternesCaptcha(config.provider, true)}
          >
            {t('captcha.external.retryButton')}
          </Button>
        )}
      </div>
    )
  }

  if (!config || !config.enabled || config.provider === 'none') return null

  if (isExternalProvider(config.provider) && consentedProvider !== config.provider) {
    const providerLabel = EXTERNAL_PROVIDER_LABELS[config.provider]
    return (
      <div className="my-4 rounded-xl border border-outline-variant/35 bg-surface-container/70 p-3.5 text-center space-y-2.5">
        <p className="font-body-md text-xs text-on-surface-variant leading-relaxed">
          {t('captcha.external.notice', { provider: providerLabel })}
        </p>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => erlaubeExternesCaptcha(config.provider)}
        >
          {t('captcha.external.loadButton')}
        </Button>
      </div>
    )
  }

  return (
    <div className="flex flex-col items-center justify-center my-4 gap-2">
      <div ref={containerRef} />
    </div>
  )
}
