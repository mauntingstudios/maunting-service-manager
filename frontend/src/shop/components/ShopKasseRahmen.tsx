import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, ExternalLink, LogIn, ShieldCheck, UserPlus } from 'lucide-react'
import { Badge, Button } from '@maunting/ui'
import {
  createIdempotencyKey,
  shopCatalogApi,
  type ShopCouponPreviewResponse,
} from '@/api/shop'
import { useAuthStore } from '@/stores/authStore'
import { still } from '@/lib/still'
import { shopFehlerText } from '../fehler'
import { formatEuro } from '../preis'
import { KONTO_WEGE } from '../kontoWege'
import {
  CheckoutAdresseFelder,
  CheckoutGutscheinFeld,
  checkoutAdresseZuPayload,
  normiereCheckoutLand,
  pruefeCheckoutAdresse,
  type CheckoutAdresse,
  type CheckoutAdressePayload,
} from '@/components/passes/CheckoutBillingFields'

import {
  CheckoutWiderrufCheckboxen,
  type CheckoutWiderrufState,
} from '@/components/passes/CheckoutWiderrufCheckboxen'

export const APP_DEEPLINK_MUSTER = /^(maunting|msm):\/\/\S+$/i

export type KassenAdresse = CheckoutAdressePayload

export interface KassenZahlungsdaten {
  adresse: KassenAdresse
  gutscheinCode?: string
  idempotencyKey: string
  widerruf: CheckoutWiderrufState
}

export type KassenZahlungErgebnis = { orderNumber: string } | { weitergeleitet: true }

export interface KassenVorgabe {
  email?: string | null
  name?: string | null
  strasse?: string | null
  plz?: string | null
  stadt?: string | null
  land?: string | null
}

export interface ShopKasseRahmenProps {
  zurueckLink: string
  zurueckLabel?: string
  zusammenfassung: ReactNode
  basisSumme: number
  couponKind: 'plan' | 'addon' | 'pass'
  couponPlanId?: number | null
  produktAbschnitt?: ReactNode
  formHinweis?: ReactNode
  captcha?: ReactNode
  vorgabe?: KassenVorgabe | null
  resetKey: string
  vorAbsenden?: () => string | null
  onFehler?: () => void
  onZahlen: (daten: KassenZahlungsdaten) => Promise<KassenZahlungErgebnis>
  erfolgZurueckLink: string
  erfolgZurueckLabel?: string
  appReturn?: string
}

export function ShopKasseRahmen({
  zurueckLink,
  zurueckLabel,
  zusammenfassung,
  basisSumme,
  couponKind,
  couponPlanId,
  produktAbschnitt,
  formHinweis,
  captcha,
  vorgabe,
  resetKey,
  vorAbsenden,
  onFehler,
  onZahlen,
  erfolgZurueckLink,
  erfolgZurueckLabel,
  appReturn,
}: ShopKasseRahmenProps) {
  const { t } = useTranslation()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const istAngemeldet = useAuthStore((s) => s.isAuthenticated)
  const user = useAuthStore((s) => s.user)

  const queryCoupon = (searchParams.get('coupon') ?? '').trim().toUpperCase()
  const [adresse, setAdresse] = useState<CheckoutAdresse>(() => ({
    email: vorgabe?.email ?? '',
    name: vorgabe?.name ?? '',
    strasse: vorgabe?.strasse ?? '',
    plz: vorgabe?.plz ?? '',
    stadt: vorgabe?.stadt ?? '',
    land: normiereCheckoutLand(vorgabe?.land),
  }))
  const [gutscheinEingabe, setGutscheinEingabe] = useState(queryCoupon)
  const [gutscheinCode, setGutscheinCode] = useState(queryCoupon)
  const [gutscheinPruefung, setGutscheinPruefung] = useState(0)
  const [gutscheinVorschau, setGutscheinVorschau] =
    useState<ShopCouponPreviewResponse | null>(null)
  const [gutscheinFehler, setGutscheinFehler] = useState('')
  const [gutscheinBusy, setGutscheinBusy] = useState(false)
  const [fehler, setFehler] = useState('')
  const [busy, setBusy] = useState(false)
  const [immediateExecution, setImmediateExecution] = useState(false)
  const [withdrawalLoss, setWithdrawalLoss] = useState(false)
  const submittingRef = useRef(false)
  const orderIdempotencyKeyRef = useRef<string | null>(null)
  const [erfolg, setErfolg] = useState<string | null>(null)

  useEffect(() => {
    if (istAngemeldet && user?.email && !adresse.email) {
      setAdresse((alt) => (alt.email ? alt : { ...alt, email: user.email ?? '' }))
    }
  }, [istAngemeldet, user?.email, adresse.email])

  const planIdFuerVorschau = couponKind === 'plan' ? (couponPlanId ?? null) : null

  // Eine Wirkung für Code, Basis und Kontext: der Prüfknopf setzt nur den Code,
  // die Vorschau holt sie hier genau einmal.
  useEffect(() => {
    const code = gutscheinCode.trim()
    if (!code || basisSumme <= 0) {
      setGutscheinVorschau(null)
      setGutscheinFehler('')
      setGutscheinBusy(false)
      return
    }
    const previewFn = shopCatalogApi.previewCoupon
    if (!previewFn) return
    let aktiv = true
    setGutscheinBusy(true)
    setGutscheinFehler('')
    void previewFn({
      code,
      kind: couponKind,
      plan_id: planIdFuerVorschau,
      gross_cents: basisSumme,
    })
      .then((res) => {
        if (!aktiv) return
        if (res.valid) {
          setGutscheinVorschau(res)
          setGutscheinFehler('')
        } else {
          setGutscheinVorschau(null)
          setGutscheinFehler(res.reason || t('shop.kasse.gutscheinFehler'))
        }
      })
      .catch((err: unknown) => {
        if (!aktiv) return
        still(err, 'shopKasse.previewCoupon')
        setGutscheinVorschau(null)
        setGutscheinFehler(t('shop.kasse.gutscheinFehler'))
      })
      .finally(() => {
        if (aktiv) setGutscheinBusy(false)
      })
    return () => {
      aktiv = false
    }
  }, [gutscheinCode, gutscheinPruefung, basisSumme, couponKind, planIdFuerVorschau, t])

  useEffect(() => {
    orderIdempotencyKeyRef.current = null
  }, [resetKey, adresse, gutscheinVorschau?.code])

  const prevResetKeyRef = useRef(resetKey)
  useEffect(() => {
    if (prevResetKeyRef.current === resetKey) return
    prevResetKeyRef.current = resetKey
    setImmediateExecution(false)
    setWithdrawalLoss(false)
  }, [resetKey])

  const widerrufOk = immediateExecution && withdrawalLoss

  const gutscheinAbzug = gutscheinVorschau?.valid ? gutscheinVorschau.discount_cents : 0
  const endSumme = Math.max(0, basisSumme - gutscheinAbzug)
  const redirectZiel = encodeURIComponent(`${location.pathname}${location.search}`)

  const gutscheinPruefen = () => {
    const code = gutscheinEingabe.trim().toUpperCase()
    if (!code || gutscheinBusy) return
    setGutscheinEingabe(code)
    setGutscheinCode(code)
    setGutscheinPruefung((zaehler) => zaehler + 1)
  }

  const absenden = async (event: FormEvent) => {
    event.preventDefault()
    if (submittingRef.current || busy || !istAngemeldet) return

    const problem = pruefeCheckoutAdresse(adresse)
    if (problem) {
      setFehler(t(`shop.kasse.${problem}`))
      return
    }
    if (!widerrufOk) {
      setFehler(t('shop.kasse.widerruf.fehler'))
      return
    }
    const extraFehler = vorAbsenden?.() ?? null
    if (extraFehler) {
      setFehler(extraFehler)
      return
    }

    submittingRef.current = true
    setFehler('')
    setBusy(true)
    let weitergeleitet = false

    try {
      const idempotencyKey = (orderIdempotencyKeyRef.current ??= createIdempotencyKey())
      const ergebnis = await onZahlen({
        adresse: checkoutAdresseZuPayload(adresse),
        ...(gutscheinVorschau?.valid ? { gutscheinCode: gutscheinVorschau.code } : {}),
        idempotencyKey,
        widerruf: {
          confirm_immediate_execution: true,
          confirm_withdrawal_loss: true,
        },
      })
      if ('weitergeleitet' in ergebnis) {
        weitergeleitet = true
        return
      }
      orderIdempotencyKeyRef.current = null
      setErfolg(ergebnis.orderNumber)
    } catch (err) {
      still(err, 'shopKasse.absenden')
      onFehler?.()
      setFehler(shopFehlerText(err, t('shop.kasse.fehler')))
    } finally {
      if (!weitergeleitet) {
        submittingRef.current = false
        setBusy(false)
      }
    }
  }

  if (erfolg) {
    return (
      <section className="mx-auto max-w-3xl px-4 py-20 sm:px-6">
        <div
          role="status"
          className="msm-card rounded-2xl border border-primary/30 bg-surface-container-low/90 p-8 text-center"
        >
          <Badge variant="success">{t('shop.kasse.bezahltBadge')}</Badge>
          <h1 className="mt-4 font-headline text-2xl font-extrabold text-on-surface">
            {t('shop.kasse.erfolgEchtTitel')}
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-on-surface-variant">
            {t('shop.kasse.erfolgEchtText')}
          </p>
          <p className="mt-4 font-mono text-sm text-primary">{erfolg}</p>
          <div className="mt-6 flex flex-col justify-center gap-2 sm:flex-row">
            {appReturn && APP_DEEPLINK_MUSTER.test(appReturn) && (
              <a
                href={appReturn}
                className="inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-primary px-4 text-sm font-semibold text-on-primary"
              >
                <ExternalLink className="h-4 w-4" aria-hidden="true" />
                {t('shop.kasse.zurueckApp')}
              </a>
            )}
            <Link
              to={KONTO_WEGE.bestellungen}
              className="inline-flex min-h-11 items-center justify-center rounded-lg bg-primary px-4 text-sm font-semibold text-on-primary"
            >
              {t('shop.kasse.zurBestellung')}
            </Link>
            <Link
              to="/dashboard"
              className="inline-flex min-h-11 items-center justify-center rounded-lg border border-outline-variant/40 px-4 text-sm font-semibold text-on-surface"
            >
              {t('shop.kasse.zumPanel')}
            </Link>
            <Link
              to={erfolgZurueckLink}
              className="inline-flex min-h-11 items-center justify-center rounded-lg border border-outline-variant/40 px-4 text-sm font-semibold text-on-surface"
            >
              {erfolgZurueckLabel ?? t('shop.kasse.zurueck')}
            </Link>
          </div>
        </div>
      </section>
    )
  }

  return (
    <section className="mx-auto max-w-7xl px-4 py-8 sm:px-6 lg:px-8 lg:py-12">
      <Link
        to={zurueckLink}
        className="inline-flex items-center gap-2 rounded-lg text-sm font-medium text-on-surface-variant hover:text-on-surface focus-visible:ring-2 focus-visible:ring-primary/50"
      >
        <ArrowLeft className="h-4 w-4" aria-hidden="true" />
        {zurueckLabel ?? t('shop.kasse.zurueck')}
      </Link>

      <div className="mt-5 grid gap-6 lg:grid-cols-2">
        <div className="min-w-0 space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="info" className="gap-1">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              {t('shop.kasse.stripeSicherBadge')}
            </Badge>
            <h1 className="font-headline text-2xl font-extrabold text-on-surface">
              {t('shop.kasse.titel')}
            </h1>
          </div>

          {!istAngemeldet ? (
            <div className="msm-card space-y-4 rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-6">
              <h2 className="font-headline text-lg font-bold text-on-surface">
                {t('shop.kasse.anmeldungTitel')}
              </h2>
              <p className="text-sm leading-relaxed text-on-surface-variant">
                {t('shop.kasse.anmeldungText')}
              </p>
              <div className="flex flex-wrap gap-3">
                <Link
                  to={`/login?redirect=${redirectZiel}`}
                  className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-primary px-4 text-sm font-semibold text-on-primary"
                >
                  <LogIn className="h-4 w-4" aria-hidden="true" />
                  {t('shop.kopf.anmelden')}
                </Link>
                <Link
                  to={`/register?redirect=${redirectZiel}`}
                  className="inline-flex min-h-11 items-center gap-2 rounded-lg border border-outline-variant/40 px-4 text-sm font-semibold text-on-surface"
                >
                  <UserPlus className="h-4 w-4" aria-hidden="true" />
                  {t('shop.kopf.registrieren')}
                </Link>
              </div>
            </div>
          ) : (
            <form
              noValidate
              onSubmit={absenden}
              className="msm-card min-w-0 space-y-4 rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-5"
            >
              {produktAbschnitt}

              <CheckoutAdresseFelder
                adresse={adresse}
                onChange={(patch) => setAdresse((alt) => ({ ...alt, ...patch }))}
                idPrefix="kasse"
              />

              <p className="text-label-sm text-on-surface-variant">
                {t('shop.kasse.adresseHinweis')}
              </p>
              <p className="rounded-xl border border-outline-variant/30 bg-surface-container px-3.5 py-2.5 text-xs leading-relaxed text-on-surface-variant">
                {t('shop.kasse.zahlungsHinweis')}
              </p>
              {formHinweis}

              {captcha && (
                <div className="rounded-xl border border-outline-variant/30 bg-surface-container p-3.5">
                  {captcha}
                </div>
              )}

              <CheckoutWiderrufCheckboxen
                idPrefix="kasse"
                immediateExecution={immediateExecution}
                withdrawalLoss={withdrawalLoss}
                onImmediateExecutionChange={setImmediateExecution}
                onWithdrawalLossChange={setWithdrawalLoss}
                disabled={busy}
              />

              {fehler && (
                <p role="alert" className="text-sm font-medium text-status-destructive">
                  {fehler}
                </p>
              )}

              <Button
                type="submit"
                variant="primary"
                size="lg"
                className="w-full"
                disabled={busy || !widerrufOk}
              >
                {busy ? t('shop.kasse.laeuft') : t('shop.kasse.zahlen')}
              </Button>
            </form>
          )}
        </div>

        <aside className="msm-card min-w-0 space-y-4 rounded-2xl border border-outline-variant/30 bg-surface-container-low/90 p-5 lg:sticky lg:top-24 lg:self-start">
          <h2 className="font-headline text-lg font-bold text-on-surface">
            {t('shop.kasse.zusammenfassung')}
          </h2>

          <div className="space-y-2 text-sm">
            {zusammenfassung}
            {gutscheinVorschau?.valid && (
              <div className="flex justify-between gap-3 text-status-success">
                <span>{t('shop.kasse.gutscheinAbzug', { code: gutscheinVorschau.code })}</span>
                <span>-{formatEuro(gutscheinAbzug)}</span>
              </div>
            )}
          </div>

          {istAngemeldet && (
            <div className="border-t border-outline-variant/30 pt-3">
              <CheckoutGutscheinFeld
                id="kasse-gutschein"
                wert={gutscheinEingabe}
                onWertChange={setGutscheinEingabe}
                label={t('shop.kasse.gutscheinLabel')}
                placeholder={t('shop.kasse.gutscheinPlatzhalter')}
                fehler={gutscheinFehler || undefined}
                aktion={
                  gutscheinVorschau?.valid ? (
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      onClick={() => {
                        setGutscheinCode('')
                        setGutscheinEingabe('')
                      }}
                    >
                      {t('shop.kasse.gutscheinEntfernen')}
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      disabled={gutscheinBusy || !gutscheinEingabe.trim()}
                      onClick={gutscheinPruefen}
                    >
                      {t('shop.kasse.gutscheinPruefen')}
                    </Button>
                  )
                }
              />
            </div>
          )}

          <div className="border-t border-outline-variant/30 pt-3">
            <div className="flex items-end justify-between gap-3">
              <span className="text-sm font-semibold text-on-surface">
                {t('shop.kasse.summe')}
              </span>
              <span className="font-headline text-2xl font-extrabold tabular-nums text-primary">
                {formatEuro(endSumme)}
              </span>
            </div>
            <p className="mt-1 text-right text-label-sm text-on-surface-variant">
              {t('shop.preis.inklusiveSteuer')}
            </p>
          </div>
        </aside>
      </div>
    </section>
  )
}
