import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, ExternalLink, LogIn, ShieldCheck, UserPlus } from 'lucide-react'
import { Badge, Button, Dropdown } from '@maunting/ui'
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

const EMAIL_MUSTER = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
export const APP_DEEPLINK_MUSTER = /^(maunting|msm):\/\/\S+$/i

export interface KassenAdresse {
  buyer_email: string
  buyer_name?: string
  buyer_street?: string
  buyer_postal_code?: string
  buyer_city?: string
  buyer_country?: string
}

export interface KassenZahlungsdaten {
  adresse: KassenAdresse
  gutscheinCode?: string
  idempotencyKey: string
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
  const [email, setEmail] = useState(vorgabe?.email ?? '')
  const [name, setName] = useState(vorgabe?.name ?? '')
  const [strasse, setStrasse] = useState(vorgabe?.strasse ?? '')
  const [plz, setPlz] = useState(vorgabe?.plz ?? '')
  const [stadt, setStadt] = useState(vorgabe?.stadt ?? '')
  const [land, setLand] = useState(vorgabe?.land?.trim() || 'DE')
  const [gutscheinEingabe, setGutscheinEingabe] = useState(queryCoupon)
  const [gutscheinVorschau, setGutscheinVorschau] =
    useState<ShopCouponPreviewResponse | null>(null)
  const [gutscheinFehler, setGutscheinFehler] = useState('')
  const [gutscheinBusy, setGutscheinBusy] = useState(false)
  const [fehler, setFehler] = useState('')
  const [busy, setBusy] = useState(false)
  const submittingRef = useRef(false)
  const orderIdempotencyKeyRef = useRef<string | null>(null)
  const [erfolg, setErfolg] = useState<string | null>(null)

  useEffect(() => {
    if (istAngemeldet && user?.email && !email) {
      setEmail(user.email)
    }
  }, [istAngemeldet, user?.email, email])

  const planIdFuerVorschau = couponKind === 'plan' ? (couponPlanId ?? null) : null

  useEffect(() => {
    if (!queryCoupon || basisSumme <= 0) return
    const previewFn = shopCatalogApi.previewCoupon
    if (!previewFn) return
    let aktiv = true
    void previewFn({
      code: queryCoupon,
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
        still(err, 'shopKasse.queryCouponPreview')
      })
    return () => {
      aktiv = false
    }
  }, [queryCoupon, basisSumme, couponKind, planIdFuerVorschau, t])

  // Ein bereits eingeloester Gutschein wird bei geaenderter Basis neu gerechnet.
  useEffect(() => {
    if (!(gutscheinVorschau?.valid && basisSumme > 0)) return
    const previewFn = shopCatalogApi.previewCoupon
    if (!previewFn) return
    const code = gutscheinVorschau.code
    let aktiv = true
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
        still(err, 'shopKasse.revalidateCoupon')
      })
    return () => {
      aktiv = false
    }
    // Nur Basis, Kontext und der aktuell gueltige Code loesen eine Neupruefung aus.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [basisSumme, couponKind, planIdFuerVorschau, gutscheinVorschau?.code])

  useEffect(() => {
    orderIdempotencyKeyRef.current = null
  }, [resetKey, email, name, strasse, plz, stadt, land, gutscheinVorschau?.code])

  const gutscheinAbzug = gutscheinVorschau?.valid ? gutscheinVorschau.discount_cents : 0
  const endSumme = Math.max(0, basisSumme - gutscheinAbzug)
  const redirectZiel = encodeURIComponent(`${location.pathname}${location.search}`)

  const gutscheinPruefen = async () => {
    const code = gutscheinEingabe.trim().toUpperCase()
    if (!code || gutscheinBusy) return
    const previewFn = shopCatalogApi.previewCoupon
    if (!previewFn) return
    setGutscheinBusy(true)
    setGutscheinFehler('')
    try {
      const res = await previewFn({
        code,
        kind: couponKind,
        plan_id: planIdFuerVorschau,
        gross_cents: basisSumme,
      })
      if (res.valid) {
        setGutscheinVorschau(res)
      } else {
        setGutscheinVorschau(null)
        setGutscheinFehler(res.reason || t('shop.kasse.gutscheinFehler'))
      }
    } catch (err) {
      still(err, 'shopKasse.previewCoupon')
      setGutscheinVorschau(null)
      setGutscheinFehler(t('shop.kasse.gutscheinFehler'))
    } finally {
      setGutscheinBusy(false)
    }
  }

  const absenden = async (event: FormEvent) => {
    event.preventDefault()
    if (submittingRef.current || busy || !istAngemeldet) return

    if (!email.trim()) {
      setFehler(t('shop.kasse.emailFehlt'))
      return
    }
    if (!EMAIL_MUSTER.test(email.trim())) {
      setFehler(t('shop.kasse.emailUngueltig'))
      return
    }

    const anschrift = [name, strasse, plz, stadt].map((wert) => wert.trim())
    const anschriftAngefangen = anschrift.some((wert) => wert.length > 0)
    const anschriftVollstaendig = anschrift.every((wert) => wert.length > 0)
    if (anschriftAngefangen && !anschriftVollstaendig) {
      setFehler(t('shop.kasse.adresseFehlt'))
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
      const adresse: KassenAdresse = {
        buyer_email: email.trim(),
        ...(anschriftVollstaendig
          ? {
              buyer_name: anschrift[0],
              buyer_street: anschrift[1],
              buyer_postal_code: anschrift[2],
              buyer_city: anschrift[3],
              buyer_country: land,
            }
          : {}),
      }
      const ergebnis = await onZahlen({
        adresse,
        ...(gutscheinVorschau?.valid ? { gutscheinCode: gutscheinVorschau.code } : {}),
        idempotencyKey,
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
        <div className="space-y-4">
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
              className="msm-card space-y-4 rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-5"
            >
              {produktAbschnitt}

              <div className="space-y-1.5">
                <label htmlFor="kasse-email" className="block text-sm font-semibold text-on-surface">
                  {t('shop.kasse.email')}
                </label>
                <input
                  id="kasse-email"
                  type="email"
                  autoComplete="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder={t('shop.kasse.emailPlatzhalter')}
                  className="msm-input w-full"
                />
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1.5 sm:col-span-2">
                  <label htmlFor="kasse-name" className="block text-sm font-semibold text-on-surface">
                    {t('shop.kasse.name')}
                  </label>
                  <input
                    id="kasse-name"
                    autoComplete="name"
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    className="msm-input w-full"
                  />
                </div>
                <div className="space-y-1.5 sm:col-span-2">
                  <label htmlFor="kasse-strasse" className="block text-sm font-semibold text-on-surface">
                    {t('shop.kasse.strasse')}
                  </label>
                  <input
                    id="kasse-strasse"
                    autoComplete="street-address"
                    value={strasse}
                    onChange={(event) => setStrasse(event.target.value)}
                    className="msm-input w-full"
                  />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="kasse-plz" className="block text-sm font-semibold text-on-surface">
                    {t('shop.kasse.plz')}
                  </label>
                  <input
                    id="kasse-plz"
                    autoComplete="postal-code"
                    value={plz}
                    onChange={(event) => setPlz(event.target.value)}
                    className="msm-input w-full"
                  />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="kasse-stadt" className="block text-sm font-semibold text-on-surface">
                    {t('shop.kasse.stadt')}
                  </label>
                  <input
                    id="kasse-stadt"
                    autoComplete="address-level2"
                    value={stadt}
                    onChange={(event) => setStadt(event.target.value)}
                    className="msm-input w-full"
                  />
                </div>
                <div className="space-y-1.5 sm:col-span-2">
                  <span className="block text-sm font-semibold text-on-surface">
                    {t('shop.kasse.land')}
                  </span>
                  <Dropdown
                    value={land}
                    onChange={setLand}
                    aria-label={t('shop.kasse.land')}
                    options={[
                      { value: 'DE', label: 'Deutschland' },
                      { value: 'AT', label: 'Österreich' },
                      { value: 'CH', label: 'Schweiz' },
                    ]}
                  />
                </div>
              </div>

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

              {fehler && (
                <p role="alert" className="text-sm font-medium text-status-destructive">
                  {fehler}
                </p>
              )}

              <Button type="submit" variant="primary" size="lg" className="w-full" disabled={busy}>
                {busy ? t('shop.kasse.laeuft') : t('shop.kasse.zahlen')}
              </Button>
            </form>
          )}
        </div>

        <aside className="msm-card space-y-4 rounded-2xl border border-outline-variant/30 bg-surface-container-low/90 p-5 lg:sticky lg:top-24 lg:self-start">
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
            <div className="space-y-2 border-t border-outline-variant/30 pt-3">
              <label
                htmlFor="kasse-gutschein"
                className="block text-xs font-semibold text-on-surface"
              >
                {t('shop.kasse.gutscheinLabel')}
              </label>
              <div className="flex gap-2">
                <input
                  id="kasse-gutschein"
                  value={gutscheinEingabe}
                  onChange={(event) =>
                    setGutscheinEingabe(event.target.value.toUpperCase())
                  }
                  placeholder={t('shop.kasse.gutscheinPlatzhalter')}
                  className="msm-input w-full"
                />
                {gutscheinVorschau?.valid ? (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      setGutscheinVorschau(null)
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
                    onClick={() => void gutscheinPruefen()}
                  >
                    {t('shop.kasse.gutscheinPruefen')}
                  </Button>
                )}
              </div>
              {gutscheinFehler && (
                <p className="text-xs text-status-destructive">{gutscheinFehler}</p>
              )}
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
