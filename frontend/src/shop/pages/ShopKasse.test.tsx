import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { SanitizedApiError } from '@/api/client'
import { useAuthStore } from '@/stores/authStore'

const hoisted = vi.hoisted(() => ({
  katalog: [] as Record<string, unknown>[],
  addons: [] as Record<string, unknown>[],
  previewCoupon: vi.fn(),
  getPublicPolicy: vi.fn(),
  createOrder: vi.fn(),
  payDemo: vi.fn(),
  checkout: vi.fn(),
}))

vi.mock('@/components/app/CaptchaWidget', () => ({
  captchaSperrt: (status: string) => status !== 'verified' && status !== 'disabled',
  CaptchaWidget: ({
    onVerify,
    onStatusChange,
    scope,
  }: {
    onVerify: (token: string) => void
    onStatusChange?: (status: 'verified' | 'ready') => void
    scope?: string
  }) => (
    <button
      type="button"
      onClick={() => {
        onVerify('pow-token-7')
        onStatusChange?.('verified')
      }}
    >
      {`ALTCHA (${scope ?? 'default'})`}
    </button>
  ),
}))

vi.mock('@/api/shop', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/shop')>()
  return {
    ...actual,
    shopCatalogApi: {
      getCatalog: vi.fn(async () => hoisted.katalog),
      listAddons: vi.fn(async () => hoisted.addons),
      previewCoupon: hoisted.previewCoupon,
      getPublicPolicy: hoisted.getPublicPolicy,
    },
    shopOrderApi: {
      ...actual.shopOrderApi,
      createOrder: hoisted.createOrder,
      payDemo: hoisted.payDemo,
      checkout: hoisted.checkout,
    },
  }
})

import { ShopKasse } from './ShopKasse'

const PALWORLD_PLAN = {
  id: 7,
  game_type: 'palworld',
  game_name: 'Palworld API',
  game_description: 'Testbeschreibung',
  game_category: 'Survival',
  supports_mods: true,
  supports_workshop: true,
  name: 'Standard',
  description: 'Testtarif',
  price_cents: 699,
  currency: 'EUR',
  billing_interval: 'month',
  tax_rate_percent: 19,
  ram_included_mb: 8192,
  ram_max_mb: 16384,
  ram_step_mb: 1024,
  price_per_ram_step_cents: 90,
  cpu_included: 2,
  cpu_max: 4,
  cpu_step: 1,
  price_per_cpu_step_cents: 150,
  slots_included: 8,
  slots_max: 32,
  slots_step: 1,
  price_per_slot_step_cents: 30,
  artwork: { source: 'none', url: null, version: null },
}

const KI_ADDON = {
  id: 12,
  slug: 'singra-pro',
  name: 'Singra KI Pro',
  description: 'KI-Paket fuer direkten Chat.',
  category: 'ai_quota',
  price_cents: 499,
  currency: 'EUR',
  billing_interval: 'month',
  tax_rate_percent: 19,
  extra_slots: null,
  extra_storage_mb: null,
  extra_backups: null,
  extra_ai_tokens: 250000,
  grants_role: true,
}

function zeige(start = '/shop/palworld/kasse') {
  return render(
    <MemoryRouter initialEntries={[start]}>
      <Routes>
        <Route path="/shop/:spielId/kasse" element={<ShopKasse />} />
        <Route path="/shop/addon/:addonId/kasse" element={<ShopKasse />} />
      </Routes>
    </MemoryRouter>,
  )
}

function bestaetigeWiderruf() {
  const sofort = screen.getByLabelText(i18n.t('shop.kasse.widerruf.sofortBeginn'))
  const verlust = screen.getByLabelText(i18n.t('shop.kasse.widerruf.verlustWiderruf'))
  if (!(sofort as HTMLInputElement).checked) fireEvent.click(sofort)
  if (!(verlust as HTMLInputElement).checked) fireEvent.click(verlust)
}

function fuelleFormular() {
  fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.email')), {
    target: { value: 'kunde@example.com' },
  })
  fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.name')), {
    target: { value: 'Max Testkunde' },
  })
  fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.strasse')), {
    target: { value: 'Kundenweg 7' },
  })
  fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.plz')), {
    target: { value: '54321' },
  })
  fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.stadt')), {
    target: { value: 'Kundenstadt' },
  })
  bestaetigeWiderruf()
  fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') }))
}

describe('ShopKasse', () => {
  beforeEach(() => {
    hoisted.katalog = [PALWORLD_PLAN]
    hoisted.addons = [KI_ADDON]
    hoisted.previewCoupon.mockReset()
    hoisted.createOrder.mockReset()
    hoisted.payDemo.mockReset()
    hoisted.checkout.mockReset()
    hoisted.getPublicPolicy.mockReset().mockResolvedValue({
      default_billing_mode: 'prepaid',
      subscription_discount_percent: 12,
      refund_guarantee_days: 14,
      refund_policy_note: '',
      cancel_grace_days: 7,
      auto_subdomain_enabled: false,
      auto_subdomain_zone: '',
      pause_freeze_max_days_per_90d: 0,
      shop_checkout_captcha_enabled: false,
    })
    useAuthStore.setState({ isAuthenticated: false, user: null, isLoading: false })
  })

  it('fordert nicht angemeldete Gaeste zur Anmeldung statt Fake-Demo auf', async () => {
    zeige()
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('shop.kasse.anmeldungTitel'))).toBeInTheDocument()
    expect(
      screen.getByRole('link', { name: i18n.t('shop.kopf.anmelden') }),
    ).toHaveAttribute('href', '/login?redirect=%2Fshop%2Fpalworld%2Fkasse')
  })

  it('verlangt eine gueltige E-Mail von angemeldeten Nutzern', async () => {
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })
    zeige()
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.email')), {
      target: { value: 'keine-mail' },
    })
    bestaetigeWiderruf()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') }))
    expect(screen.getByRole('alert')).toHaveTextContent(i18n.t('shop.kasse.emailUngueltig'))
  })

  it('legt fuer angemeldete Kunden Bestellung an, prueft Handoff-Coupon und App-Return', async () => {
    hoisted.previewCoupon.mockResolvedValue({
      valid: true,
      code: 'SAVE10',
      discount_type: 'percent',
      discount_value: 10,
      discount_cents: 70,
      final_gross_cents: 629,
      reason: null,
    })
    hoisted.createOrder.mockResolvedValue({ id: 42, number: 'MSM-2026-000042' })
    hoisted.checkout.mockRejectedValue(
      new SanitizedApiError('Stripe ist nicht konfiguriert', {
        status: 409,
        code: 'stripe_not_configured',
      }),
    )
    hoisted.payDemo.mockResolvedValue({ id: 42, number: 'MSM-2026-000042' })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/palworld/kasse?coupon=SAVE10&app_return=maunting://checkout/done')
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()
    expect(await screen.findByText(/-0,70\s*€/)).toBeInTheDocument()

    fuelleFormular()

    expect(await screen.findByText('MSM-2026-000042')).toBeInTheDocument()
    expect(hoisted.createOrder).toHaveBeenCalledWith(
      {
        plan_id: 7,
        months: 1,
        billing_mode: 'prepaid',
        ram_mb: 8192,
        cpu: 2,
        slots: 8,
        coupon_code: 'SAVE10',
        buyer_name: 'Max Testkunde',
        buyer_street: 'Kundenweg 7',
        buyer_postal_code: '54321',
        buyer_city: 'Kundenstadt',
        buyer_country: 'DE',
        buyer_email: 'kunde@example.com',
      },
      { idempotencyKey: expect.any(String) },
    )
    expect(hoisted.checkout).toHaveBeenCalledWith(42, {
      return_url: 'maunting://checkout/done',
      confirm_immediate_execution: true,
      confirm_withdrawal_loss: true,
    })
    expect(hoisted.payDemo).toHaveBeenCalledWith(42)
    expect(
      screen.getByRole('link', { name: i18n.t('shop.kasse.zurueckApp') }),
    ).toHaveAttribute('href', 'maunting://checkout/done')
  })

  it('fragt die Gutschein-Vorschau fuer den Handoff-Coupon nur einmal ab', async () => {
    hoisted.previewCoupon.mockResolvedValue({
      valid: true,
      code: 'SAVE10',
      discount_type: 'percent',
      discount_value: 10,
      discount_cents: 70,
      final_gross_cents: 629,
      reason: null,
    })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/palworld/kasse?coupon=SAVE10')
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()
    expect(await screen.findByText(/-0,70\s*€/)).toBeInTheDocument()
    expect(hoisted.previewCoupon).toHaveBeenCalledTimes(1)
  })

  it('bietet im Checkout dieselbe feste Länderliste wie der Kosmetik-Checkout', async () => {
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })
    zeige()
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.land') }))
    expect(await screen.findByRole('option', { name: 'Deutschland' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Österreich' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Schweiz' })).toBeInTheDocument()
  })

  it('verlangt einen Server fuer ein servergebundenes Add-on', async () => {
    hoisted.addons = [
      {
        ...KI_ADDON,
        id: 13,
        slug: 'slots-plus',
        name: 'Slots Plus',
        category: 'slots',
        extra_ai_tokens: null,
        extra_slots: 5,
        grants_role: false,
        scope: 'server',
      },
    ]
    hoisted.createOrder.mockResolvedValue({ id: 90, number: 'MSM-2026-000090' })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/addon/13/kasse')
    expect(await screen.findByText('Slots Plus')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: i18n.t('shop.kasse.serverWahl') }),
    ).toBeInTheDocument()

    fuelleFormular()

    expect(
      await screen.findByText(i18n.t('shop.kasse.serverFehlt')),
    ).toBeInTheDocument()
    expect(hoisted.createOrder).not.toHaveBeenCalled()
  })

  it('unterstuetzt den direkten Checkout eines eigenstaendigen Add-ons', async () => {
    hoisted.createOrder.mockResolvedValue({ id: 88, number: 'MSM-2026-000088' })
    hoisted.checkout.mockRejectedValue(
      new SanitizedApiError('Stripe ist nicht konfiguriert', {
        status: 409,
        code: 'stripe_not_configured',
      }),
    )
    hoisted.payDemo.mockResolvedValue({ id: 88, number: 'MSM-2026-000088' })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/addon/12/kasse')
    expect(await screen.findByText('Singra KI Pro')).toBeInTheDocument()

    fuelleFormular()
    expect(await screen.findByText('MSM-2026-000088')).toBeInTheDocument()
    expect(hoisted.createOrder).toHaveBeenCalledWith(
      expect.objectContaining({
        addon_id: 12,
        months: 1,
      }),
      { idempotencyKey: expect.any(String) },
    )
  })

  it('erzwingt DIS-ALTCHA im Checkout wenn vom Betreiber aktiviert', async () => {
    hoisted.getPublicPolicy.mockResolvedValue({
      default_billing_mode: 'prepaid',
      subscription_discount_percent: 0,
      refund_guarantee_days: 0,
      refund_policy_note: '',
      cancel_grace_days: 7,
      auto_subdomain_enabled: false,
      auto_subdomain_zone: '',
      pause_freeze_max_days_per_90d: 0,
      shop_checkout_captcha_enabled: true,
    })
    hoisted.createOrder.mockResolvedValue({ id: 91, number: 'MSM-2026-000091' })
    hoisted.checkout.mockRejectedValue(
      new SanitizedApiError('Stripe ist nicht konfiguriert', {
        status: 409,
        code: 'stripe_not_configured',
      }),
    )
    hoisted.payDemo.mockResolvedValue({ id: 91, number: 'MSM-2026-000091' })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/palworld/kasse')
    const captchaBtn = await screen.findByRole('button', { name: 'ALTCHA (shop)' })
    fireEvent.click(captchaBtn)
    fuelleFormular()

    expect(await screen.findByText('MSM-2026-000091')).toBeInTheDocument()
    expect(hoisted.createOrder).toHaveBeenCalledWith(
      expect.objectContaining({
        plan_id: 7,
        captcha_token: 'pow-token-7',
      }),
      { idempotencyKey: expect.any(String) },
    )
  })

  it('uebertraegt gewaehlte preferred_node_id und rechnet Standort-Aufpreis in Summe und Zusammenfassung ein', async () => {
    hoisted.createOrder.mockResolvedValue({ id: 99, number: 'MSM-2026-000099' })
    hoisted.checkout.mockRejectedValue(
      new SanitizedApiError('Stripe ist nicht konfiguriert', {
        status: 409,
        code: 'stripe_not_configured',
      }),
    )
    hoisted.payDemo.mockResolvedValue({ id: 99, number: 'MSM-2026-000099' })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: '/shop/palworld/kasse',
            state: {
              spielId: 'palworld',
              tarifId: 7,
              konfiguration: {
                ramGb: 8,
                cpu: 2,
                slots: 8,
                laufzeitMonate: 1,
                abrechnungsModus: 'prepaid',
                mods: false,
                kiZugang: false,
                preferredNodeId: 5,
                standortName: 'Frankfurt Performance',
                standortAufpreisCent: 350,
              },
            },
          },
        ]}
      >
        <Routes>
          <Route path="/shop/:spielId/kasse" element={<ShopKasse />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText(/Frankfurt Performance/)).toBeInTheDocument()
    // 6,99 EUR + 3,50 EUR = 10,49 EUR
    expect(screen.getByText(/10,49/)).toBeInTheDocument()

    fuelleFormular()
    expect(await screen.findByText('MSM-2026-000099')).toBeInTheDocument()
    expect(hoisted.createOrder).toHaveBeenCalledWith(
      expect.objectContaining({
        plan_id: 7,
        preferred_node_id: 5,
      }),
      { idempotencyKey: expect.any(String) },
    )
  })

  it('faellt bei fremdem 409-Fehler nicht auf payDemo zurueck', async () => {
    hoisted.createOrder.mockResolvedValue({ id: 105, number: 'MSM-2026-000105' })
    hoisted.checkout.mockRejectedValue(
      new SanitizedApiError('Gutschein zwischenzeitlich abgelaufen', {
        status: 409,
        code: 'coupon_invalid',
      }),
    )
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/palworld/kasse')
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()
    fuelleFormular()

    expect(await screen.findByText('Gutschein zwischenzeitlich abgelaufen')).toBeInTheDocument()
    expect(hoisted.payDemo).not.toHaveBeenCalled()
  })

  it('verhindert Doppel-Absenden und haelt den Button nach Stripe-Redirect gesperrt', async () => {
    const assignMock = vi.fn()
    const origLocation = window.location
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...origLocation, assign: assignMock },
    })
    try {
      hoisted.createOrder.mockResolvedValue({ id: 112, number: 'MSM-2026-000112' })
      hoisted.checkout.mockResolvedValue({ checkout_url: 'https://checkout.stripe.test/112' })
      useAuthStore.setState({
        isAuthenticated: true,
        user: { id: 1, username: 'kunde', is_owner: false } as never,
        isLoading: false,
      })

      zeige('/shop/palworld/kasse')
      expect(await screen.findByText('Palworld API')).toBeInTheDocument()

      fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.email')), {
        target: { value: 'kunde@example.com' },
      })
      fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.name')), {
        target: { value: 'Max Testkunde' },
      })
      fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.strasse')), {
        target: { value: 'Kundenweg 7' },
      })
      fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.plz')), {
        target: { value: '54321' },
      })
      fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.stadt')), {
        target: { value: 'Kundenstadt' },
      })

      const submitBtn = screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') })
      expect(submitBtn).toBeDisabled()
      expect(screen.getByLabelText(i18n.t('shop.kasse.widerruf.sofortBeginn'))).not.toBeChecked()
      expect(screen.getByLabelText(i18n.t('shop.kasse.widerruf.verlustWiderruf'))).not.toBeChecked()
      fireEvent.click(screen.getByLabelText(i18n.t('shop.kasse.widerruf.sofortBeginn')))
      expect(submitBtn).toBeDisabled()
      fireEvent.click(screen.getByLabelText(i18n.t('shop.kasse.widerruf.verlustWiderruf')))
      expect(submitBtn).not.toBeDisabled()
      fireEvent.click(submitBtn)
      fireEvent.click(submitBtn)

      await vi.waitFor(() => {
        expect(assignMock).toHaveBeenCalledWith('https://checkout.stripe.test/112')
      })
      expect(hoisted.createOrder).toHaveBeenCalledTimes(1)
      expect(submitBtn).toBeDisabled()
    } finally {
      Object.defineProperty(window, 'location', {
        configurable: true,
        value: origLocation,
      })
    }
  })

  it('verwendet denselben Idempotency-Key beim erneuten Versuch nach Checkout-Fehler', async () => {
    hoisted.createOrder.mockResolvedValue({ id: 113, number: 'MSM-2026-000113' })
    hoisted.checkout.mockRejectedValueOnce(
      new SanitizedApiError('Stripe voruebergehend nicht erreichbar', {
        status: 502,
        code: 'stripe_unavailable',
      }),
    )
    hoisted.checkout.mockRejectedValueOnce(
      new SanitizedApiError('Stripe ist nicht konfiguriert', {
        status: 409,
        code: 'stripe_not_configured',
      }),
    )
    hoisted.payDemo.mockResolvedValue({ id: 113, number: 'MSM-2026-000113' })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/palworld/kasse')
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()
    fuelleFormular()

    expect(
      await screen.findByText('Stripe voruebergehend nicht erreichbar'),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') }))

    expect(await screen.findByText('MSM-2026-000113')).toBeInTheDocument()
    expect(hoisted.createOrder).toHaveBeenCalledTimes(2)
    const firstOpts = hoisted.createOrder.mock.calls[0][1] as { idempotencyKey: string }
    const secondOpts = hoisted.createOrder.mock.calls[1][1] as { idempotencyKey: string }
    expect(firstOpts.idempotencyKey).toBe(secondOpts.idempotencyKey)
  })

  it('erzeugt bei geaenderter Rechnungsadresse einen neuen Idempotency-Key', async () => {
    hoisted.createOrder.mockResolvedValue({ id: 114, number: 'MSM-2026-000114' })
    hoisted.checkout.mockRejectedValueOnce(
      new SanitizedApiError('Rechnungsadresse unvollstaendig', { status: 422, code: 'invalid_address' }),
    )
    hoisted.checkout.mockRejectedValueOnce(
      new SanitizedApiError('Stripe ist nicht konfiguriert', { status: 409, code: 'stripe_not_configured' }),
    )
    hoisted.payDemo.mockResolvedValue({ id: 114, number: 'MSM-2026-000114' })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/palworld/kasse')
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()
    fuelleFormular()

    expect(await screen.findByText('Rechnungsadresse unvollstaendig')).toBeInTheDocument()

    // Adresse korrigieren -> neuer Idempotency-Key noetig, sonst prallt Stripe/Backend auf den alten Fehler-Key.
    fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.strasse')), {
      target: { value: 'Neue-Adresse 9' },
    })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') }))

    expect(await screen.findByText('MSM-2026-000114')).toBeInTheDocument()
    const firstOpts = hoisted.createOrder.mock.calls[0][1] as { idempotencyKey: string }
    const secondOpts = hoisted.createOrder.mock.calls[1][1] as { idempotencyKey: string }
    expect(firstOpts.idempotencyKey).not.toBe(secondOpts.idempotencyKey)
  })

  it('blockiert Absenden bei ungueltiger E-Mail und unvollstaendiger Anschrift', async () => {
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/palworld/kasse')
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.email')), {
      target: { value: 'keine-mail' },
    })
    bestaetigeWiderruf()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') }))
    expect(await screen.findByText(i18n.t('shop.kasse.emailUngueltig'))).toBeInTheDocument()
    expect(hoisted.createOrder).not.toHaveBeenCalled()

    // Rechnungsadresse ist optional, aber nie teilweise ausfuellen.
    fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.email')), {
      target: { value: 'kunde@example.com' },
    })
    fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.name')), {
      target: { value: 'Nur Name' },
    })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') }))
    expect(await screen.findByText(i18n.t('shop.kasse.adresseFehlt'))).toBeInTheDocument()
    expect(hoisted.createOrder).not.toHaveBeenCalled()
  })

  it('erlaubt Checkout nur mit Rechnungs-E-Mail ohne Anschrift', async () => {
    hoisted.createOrder.mockResolvedValue({ id: 121, number: 'MSM-2026-000121' })
    hoisted.checkout.mockRejectedValue(
      new SanitizedApiError('Stripe ist nicht konfiguriert', {
        status: 409,
        code: 'stripe_not_configured',
      }),
    )
    hoisted.payDemo.mockResolvedValue({ id: 121, number: 'MSM-2026-000121' })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/shop/palworld/kasse')
    expect(await screen.findByText('Palworld API')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText(i18n.t('shop.kasse.email')), {
      target: { value: 'kunde@example.com' },
    })
    bestaetigeWiderruf()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') }))

    expect(await screen.findByText('MSM-2026-000121')).toBeInTheDocument()
    expect(hoisted.createOrder).toHaveBeenCalledWith(
      expect.objectContaining({ buyer_email: 'kunde@example.com' }),
      { idempotencyKey: expect.any(String) },
    )
    const payload = hoisted.createOrder.mock.calls[0][0] as Record<string, unknown>
    expect(payload).not.toHaveProperty('buyer_name')
    expect(payload).not.toHaveProperty('buyer_street')
    expect(payload).not.toHaveProperty('buyer_postal_code')
    expect(payload).not.toHaveProperty('buyer_city')
    expect(payload).not.toHaveProperty('buyer_country')
  })

  it('lehnt unsichere checkout_url ab und macht Button nach createOrder-Fehler wieder klickbar', async () => {
    const assignMock = vi.fn()
    const origLocation = window.location
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...origLocation, assign: assignMock },
    })
    try {
      useAuthStore.setState({
        isAuthenticated: true,
        user: { id: 1, username: 'kunde', is_owner: false } as never,
        isLoading: false,
      })

      // 1. createOrder wirft 500 -> Button wird wieder frei
      hoisted.createOrder.mockRejectedValueOnce(new SanitizedApiError('Serverfehler', { status: 500 }))
      zeige('/shop/palworld/kasse')
      expect(await screen.findByText('Palworld API')).toBeInTheDocument()
      fuelleFormular()
      expect(await screen.findByText('Serverfehler')).toBeInTheDocument()
      const submitBtn = screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') })
      expect(submitBtn).not.toBeDisabled()

      // 2. Unsichere javascript:-checkout_url wird abgelehnt, kein Redirect, Button frei
      hoisted.createOrder.mockResolvedValueOnce({ id: 201, number: 'MSM-2026-000201' })
      hoisted.checkout.mockResolvedValueOnce({ checkout_url: 'javascript:alert(1)' })
      fireEvent.click(submitBtn)
      await waitFor(() =>
        expect(hoisted.checkout).toHaveBeenCalledWith(201, {
          confirm_immediate_execution: true,
          confirm_withdrawal_loss: true,
        }),
      )
      expect(assignMock).not.toHaveBeenCalled()
      expect(await screen.findByText(i18n.t('shop.kasse.fehler'))).toBeInTheDocument()
      expect(submitBtn).not.toBeDisabled()
    } finally {
      Object.defineProperty(window, 'location', {
        configurable: true,
        value: origLocation,
      })
    }
  })
})
