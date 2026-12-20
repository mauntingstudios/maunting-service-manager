import { useEffect, useState } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Dropdown, Spinner, Zustandsflaeche } from '@maunting/ui'
import {
  shopCatalogApi,
  shopOrderApi,
  type ShopPublicPolicyDto,
} from '@/api/shop'
import { SanitizedApiError, api } from '@/api/client'
import { CaptchaWidget, captchaSperrt, type CaptchaStatus } from '@/components/app/CaptchaWidget'
import { still } from '@/lib/still'
import { useAuthStore } from '@/stores/authStore'
import {
  formatCpuLabel,
  formatEuro,
  preisAufschluesselung,
  preisNachRabattCent,
  RABATT_PROZENT,
} from '../preis'
import { standardKonfiguration, type KassenEntwurf, type LaufzeitMonate } from '../typen'
import { useShopKatalog } from '../useShopKatalog'
import { isSafeHttpUrl, istStripeNichtKonfiguriert } from '../safeUrl'
import { ShopKasseRahmen } from '../components/ShopKasseRahmen'

const APP_DEEPLINK_MUSTER = /^(maunting|msm):\/\/\S+$/i

export function ShopKasse() {
  const { spielId, addonId } = useParams()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const { t, i18n } = useTranslation()
  const { tarifeFuer, addonFuer, loading } = useShopKatalog()
  const istAngemeldet = useAuthStore((s) => s.isAuthenticated)

  const parsedAddonId = addonId ? Number(addonId) : null
  const istAddon = parsedAddonId !== null && Number.isFinite(parsedAddonId)
  const addon = istAddon && parsedAddonId ? addonFuer(parsedAddonId) : null

  const entwurf = (location.state as KassenEntwurf | null) ?? null
  const tarife = !istAddon && spielId ? tarifeFuer(spielId) : []
  const ausgewaehlt =
    tarife.find((tarif) => tarif.plan.id === entwurf?.tarifId) ?? tarife[0]
  const spiel = ausgewaehlt?.spiel
  const konfiguration =
    spiel && entwurf && entwurf.spielId === spiel.id
      ? entwurf.konfiguration
      : spiel
        ? standardKonfiguration(spiel)
        : null

  const appReturn = (searchParams.get('app_return') ?? '').trim()

  const [addonMonate, setAddonMonate] = useState<LaufzeitMonate>(1)
  const [serverId, setServerId] = useState('')
  const [serverListe, setServerListe] = useState<Array<{ id: number; name: string }>>([])
  const brauchtServer = istAddon && addon?.scope === 'server'
  const [publicPolicy, setPublicPolicy] = useState<ShopPublicPolicyDto | null>(null)
  const [captchaToken, setCaptchaToken] = useState('')
  const [captchaStatus, setCaptchaStatus] = useState<CaptchaStatus>('disabled')
  const [captchaResetKey, setCaptchaResetKey] = useState(0)
  const istCheckoutCaptchaAktiv = Boolean(publicPolicy?.shop_checkout_captcha_enabled)

  useEffect(() => {
    let aktiv = true
    const fetchPolicy = shopCatalogApi.getPublicPolicy
    if (!fetchPolicy) return
    fetchPolicy()
      .then((policy) => {
        if (aktiv) setPublicPolicy(policy)
      })
      .catch((err) => {
        still(err, 'ShopKasse.getPublicPolicy')
      })
    return () => {
      aktiv = false
    }
  }, [])

  // Servergebundene Add-ons gelten fuer genau einen Server. Der Kunde waehlt
  // ihn hier, damit die Bestellung ihn mittragen kann.
  // Wechselt der Kunde das Add-on, gilt keine alte Serverwahl weiter.
  useEffect(() => {
    setServerId('')
  }, [addon?.id, brauchtServer])

  useEffect(() => {
    if (!brauchtServer || !istAngemeldet) return
    let aktiv = true
    api<Array<{ id: number; name: string }>>('/servers')
      .then((rows) => {
        if (aktiv) setServerListe(Array.isArray(rows) ? rows : [])
      })
      .catch((err: unknown) => {
        still(err, 'ShopKasse.servers')
        if (aktiv) setServerListe([])
      })
    return () => {
      aktiv = false
    }
  }, [brauchtServer, istAngemeldet])

  const kurzzeitStufen =
    publicPolicy?.shop_short_durations_enabled && spiel?.allowShortDurations !== false
      ? (publicPolicy.shop_short_duration_tiers ?? [])
      : []

  const basisSumme = (() => {
    if (istAddon && addon) {
      const rabatt = RABATT_PROZENT[addonMonate]
      return preisNachRabattCent(addon.price_cents * addonMonate, rabatt)
    }
    if (spiel && konfiguration) {
      return preisAufschluesselung(
        spiel,
        konfiguration,
        publicPolicy?.subscription_discount_percent ?? 0,
        kurzzeitStufen,
      ).gesamtCent
    }
    return 0
  })()

  if (!istAddon && !(spiel && konfiguration) && loading) {
    return (
      <section className="mx-auto flex max-w-3xl items-center justify-center gap-3 px-4 py-20 text-sm text-on-surface-variant">
        <Spinner size="sm" />
        {t('shop.spiel.laedt')}
      </section>
    )
  }

  if (istAddon ? !addon : !(spiel && konfiguration)) {
    return (
      <section className="mx-auto max-w-3xl px-4 py-20 sm:px-6">
        <Zustandsflaeche
          art="fehler"
          titel={t('shop.spiel.nichtGefundenTitel')}
          text={t('shop.spiel.nichtGefundenText')}
        />
        <div className="mt-6 text-center">
          <Link to="/" className="text-sm font-semibold text-primary hover:underline">
            {t('shop.spiel.zurueck')}
          </Link>
        </div>
      </section>
    )
  }

  const sprache = i18n.language.startsWith('de') ? 'de' : 'en'
  const zurueckLink = istAddon ? '/#shop-addons' : `/shop/${spiel!.id}`
  const billingMode = istAddon ? 'prepaid' : (konfiguration!.abrechnungsModus ?? 'prepaid')
  const hatKurzzeit =
    !istAddon &&
    billingMode === 'prepaid' &&
    konfiguration!.laufzeitTage != null &&
    kurzzeitStufen.some((tier) => tier.enabled && tier.days === konfiguration!.laufzeitTage)

  const produktAbschnitt = (
    <>
      {istAddon && (
        <div className="space-y-2 border-b border-outline-variant/30 pb-4">
          <span className="block text-sm font-semibold text-on-surface">
            {t('shop.kasse.laufzeit')}
          </span>
          <div className="grid grid-cols-3 gap-2">
            {([1, 3, 12] as LaufzeitMonate[]).map((monate) => (
              <button
                key={monate}
                type="button"
                onClick={() => setAddonMonate(monate)}
                className={`rounded-xl border px-3 py-2 text-xs font-semibold transition-colors ${
                  addonMonate === monate
                    ? 'border-primary/60 bg-primary/15 text-primary'
                    : 'border-outline-variant/40 bg-surface-container text-on-surface-variant hover:text-on-surface'
                }`}
              >
                {t('shop.spiel.monate', { count: monate })}
              </button>
            ))}
          </div>
        </div>
      )}

      {brauchtServer && (
        <div className="space-y-1.5 border-b border-outline-variant/30 pb-4">
          <span className="block text-sm font-semibold text-on-surface">
            {t('shop.kasse.serverWahl')}
          </span>
          <Dropdown
            value={serverId}
            onChange={setServerId}
            aria-label={t('shop.kasse.serverWahl')}
            options={[
              { value: '', label: t('shop.kasse.serverWaehlen') },
              ...serverListe.map((server) => ({
                value: String(server.id),
                label: server.name,
              })),
            ]}
          />
          <p className="text-xs text-on-surface-variant">
            {t('shop.kasse.serverHinweis')}
          </p>
        </div>
      )}
    </>
  )

  const formHinweis = (
    <div className="rounded-xl border border-outline-variant/30 bg-surface-container/60 px-3.5 py-2.5 text-xs leading-relaxed text-on-surface-variant space-y-1">
      <p className="font-medium text-on-surface">
        {istAddon || billingMode === 'prepaid'
          ? t('shop.kasse.prepaidHinweis')
          : konfiguration?.abrechnungsModus === 'lifetime'
            ? t('shop.kasse.lifetimeHinweis')
            : t('shop.kasse.aboHinweis')}
      </p>
      {(publicPolicy?.refund_guarantee_days ?? 0) > 0 && (
        <p>
          {t('shop.kasse.erstattungHinweis', { tage: publicPolicy!.refund_guarantee_days })}
          {publicPolicy?.refund_policy_note ? ` ${publicPolicy.refund_policy_note}` : ''}
        </p>
      )}
    </div>
  )

  const zusammenfassung = istAddon && addon ? (
    <>
      <p className="text-sm text-on-surface-variant">
        {addon.description || t('shop.addons.standardBeschreibung')}
      </p>
      <dl className="space-y-2 text-sm">
        <div className="flex justify-between gap-3">
          <dt className="text-on-surface-variant">{t('shop.kasse.produkt')}</dt>
          <dd className="text-on-surface">{addon.name}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-on-surface-variant">{t('shop.kasse.laufzeit')}</dt>
          <dd className="text-on-surface">
            {t('shop.spiel.monate', { count: addonMonate })}
          </dd>
        </div>
        {brauchtServer && (
          <div className="flex justify-between gap-3">
            <dt className="text-on-surface-variant">{t('shop.kasse.serverWahl')}</dt>
            <dd className="text-on-surface">
              {serverListe.find((server) => String(server.id) === serverId)?.name ??
                t('shop.kasse.serverWaehlen')}
            </dd>
          </div>
        )}
      </dl>
    </>
  ) : (
    spiel &&
    konfiguration && (
      <>
        <p className="text-sm text-on-surface-variant">{spiel.beschreibung[sprache]}</p>
        <dl className="space-y-2 text-sm">
          <div className="flex justify-between gap-3">
            <dt className="text-on-surface-variant">{t('shop.kasse.spiel')}</dt>
            <dd className="text-on-surface">{spiel.name}</dd>
          </div>
          {konfiguration.standortName && (
            <div className="flex justify-between gap-3">
              <dt className="text-on-surface-variant">{t('shop.kasse.standort')}</dt>
              <dd className="text-on-surface">
                {konfiguration.standortName}
                {(konfiguration.standortAufpreisCent ?? 0) > 0
                  ? ` (+${formatEuro(konfiguration.standortAufpreisCent ?? 0)} / ${t('shop.kasse.monatKurz')})`
                  : ` (${t('shop.nodeStatus.inklusive')})`}
              </dd>
            </div>
          )}
          <div className="flex justify-between gap-3">
            <dt className="text-on-surface-variant">{t('shop.kasse.ram')}</dt>
            <dd className="text-on-surface">{konfiguration.ramGb} GB</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-on-surface-variant">{t('shop.kasse.cpu')}</dt>
            <dd className="text-on-surface">{formatCpuLabel(konfiguration.cpu, sprache)}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-on-surface-variant">{t('shop.kasse.slots')}</dt>
            <dd className="text-on-surface">{konfiguration.slots}</dd>
          </div>
          {konfiguration.diskGb != null && (
            <div className="flex justify-between gap-3">
              <dt className="text-on-surface-variant">{t('shop.kasse.disk')}</dt>
              <dd className="text-on-surface">{konfiguration.diskGb} GB</dd>
            </div>
          )}
          <div className="flex justify-between gap-3">
            <dt className="text-on-surface-variant">{t('shop.kasse.zahlungsartLabel')}</dt>
            <dd className="text-on-surface">
              {billingMode === 'prepaid'
                ? t('shop.konto.abos.typPrepaid')
                : billingMode === 'lifetime'
                  ? t('shop.konto.abos.typLifetime')
                  : t('shop.konto.abos.typAbo')}
            </dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-on-surface-variant">{t('shop.kasse.laufzeit')}</dt>
            <dd className="text-on-surface">
              {billingMode === 'lifetime'
                ? t('shop.preis.einmalig')
                : hatKurzzeit
                  ? t('shop.spiel.tage', { count: konfiguration!.laufzeitTage })
                  : t('shop.spiel.monate', { count: konfiguration!.laufzeitMonate })}
            </dd>
          </div>
        </dl>
      </>
    )
  )

  const resetKey = [
    istAddon ? `addon:${addon?.id}:${addonMonate}:${brauchtServer ? serverId : ''}` : 'plan',
    spiel?.id,
    ausgewaehlt?.plan.id,
    konfiguration?.ramGb,
    konfiguration?.cpu,
    konfiguration?.slots,
    konfiguration?.diskGb,
    konfiguration?.laufzeitMonate,
    konfiguration?.laufzeitTage,
    konfiguration?.abrechnungsModus,
    konfiguration?.preferredNodeId,
  ].join('|')

  return (
    <ShopKasseRahmen
      zurueckLink={zurueckLink}
      erfolgZurueckLink={zurueckLink}
      appReturn={appReturn}
      zusammenfassung={zusammenfassung}
      basisSumme={basisSumme}
      couponKind={istAddon ? 'addon' : 'plan'}
      couponPlanId={!istAddon ? (ausgewaehlt?.plan.id ?? null) : null}
      produktAbschnitt={produktAbschnitt}
      formHinweis={formHinweis}
      resetKey={resetKey}
      captcha={
        istCheckoutCaptchaAktiv ? (
          <CaptchaWidget
            scope="shop"
            onVerify={setCaptchaToken}
            onStatusChange={setCaptchaStatus}
            resetKey={captchaResetKey}
          />
        ) : undefined
      }
      vorAbsenden={() => {
        if (brauchtServer && !serverId) return t('shop.kasse.serverFehlt')
        if (istCheckoutCaptchaAktiv && captchaSperrt(captchaStatus)) {
          return t('shop.kasse.captchaFehlt')
        }
        return null
      }}
      onFehler={() => {
        if (istCheckoutCaptchaAktiv) {
          setCaptchaToken('')
          setCaptchaResetKey((prev) => prev + 1)
        }
      }}
      onZahlen={async (daten) => {
        const order = await shopOrderApi.createOrder(
          istAddon && addon
            ? {
                months: addonMonate,
                billing_mode: 'prepaid',
                ...(daten.gutscheinCode ? { coupon_code: daten.gutscheinCode } : {}),
                ...(istCheckoutCaptchaAktiv ? { captcha_token: captchaToken } : {}),
                ...daten.adresse,
                addon_id: addon.id,
                ...(brauchtServer && serverId ? { server_id: Number(serverId) } : {}),
              }
            : {
                months:
                  billingMode === 'lifetime' || hatKurzzeit
                    ? (1 as const)
                    : konfiguration!.laufzeitMonate,
                ...(hatKurzzeit && konfiguration!.laufzeitTage != null
                  ? { duration_days: konfiguration!.laufzeitTage }
                  : {}),
                billing_mode: billingMode,
                ...(daten.gutscheinCode ? { coupon_code: daten.gutscheinCode } : {}),
                ...(istCheckoutCaptchaAktiv ? { captcha_token: captchaToken } : {}),
                ...daten.adresse,
                plan_id: ausgewaehlt!.plan.id,
                ram_mb: konfiguration!.ramGb * 1024,
                cpu: konfiguration!.cpu,
                slots: konfiguration!.slots,
                ...(konfiguration!.diskGb != null ? { disk_gb: konfiguration!.diskGb } : {}),
                ...(konfiguration!.preferredNodeId != null
                  ? { preferred_node_id: konfiguration!.preferredNodeId }
                  : {}),
              },
          { idempotencyKey: daten.idempotencyKey },
        )

        try {
          const stripe = await shopOrderApi.checkout(order.id, {
            ...(APP_DEEPLINK_MUSTER.test(appReturn) ? { return_url: appReturn } : {}),
            ...daten.widerruf,
          })
          if (!isSafeHttpUrl(stripe.checkout_url)) {
            throw new SanitizedApiError(t('shop.kasse.fehler'), { status: 502 })
          }
          window.location.assign(stripe.checkout_url)
          return { weitergeleitet: true }
        } catch (error) {
          if (!istStripeNichtKonfiguriert(error)) {
            throw error
          }
        }
        const bezahlt = await shopOrderApi.payDemo(order.id)
        return { orderNumber: bezahlt.number }
      }}
    />
  )
}
