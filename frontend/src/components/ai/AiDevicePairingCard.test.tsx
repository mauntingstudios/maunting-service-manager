/**
 * Die Rückfrage, bevor der Verlauf auf ein neues Gerät zieht.
 *
 * Für welches Gerät versiegelt wird, sagt der Server — genau dort könnte er ein
 * eigenes unterschieben. Bis 09/2026 ging der ganze Verlauf samt
 * Notizschlüssel ohne Nachfrage an jedes Gerät, das er nach dem Einlösen
 * nannte. Jetzt zeigt die Karte Name und Sicherheitsnummer und übergibt erst
 * auf Bestätigung; bei mehr als einem Gerät gar nicht.
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { useToastStore } from '@/stores/toastStore'

const CODE = 'ABCD-EFGH-JKLM'

const { lage, uebergabe, entzogen, batchEntzogen, confirmMock, ausDerZustellung, freigegeben } = vi.hoisted(() => ({
  /** Was der Status-Endpunkt gerade antwortet. */
  lage: {
    status: null as Record<string, unknown> | null,
    geraete: [] as Record<string, unknown>[],
    batchRevoked: null as string[] | null,
  },
  uebergabe: vi.fn(async () => true),
  /** Die Familien, deren Anmeldung widerrufen wurde. */
  entzogen: [] as string[],
  batchEntzogen: [] as string[][],
  confirmMock: vi.fn(async () => true),
  ausDerZustellung: vi.fn(async (_geraet: { device_id: string }) => undefined),
  freigegeben: vi.fn(async (_geraet: { device_id: string }) => ({ schluesselOffen: false })),
}))

vi.mock('@/stores/confirmStore', () => ({
  confirm: confirmMock,
}))

vi.mock('@/api/client', () => ({
  api: vi.fn(async (pfad: string, opt?: { method?: string; body?: string }) => {
    if (pfad === '/auth/devices') return lage.geraete
    if (pfad === '/auth/devices/pairing' && opt?.method === 'POST') {
      return { code: CODE, qr_data_uri: null }
    }
    if (pfad.endsWith('/status')) return lage.status
    if (pfad === '/auth/devices/revoke-batch' && opt?.method === 'POST') {
      const parsed = JSON.parse(opt.body || '{}') as { families?: string[] }
      const fams = parsed.families ?? []
      batchEntzogen.push(fams)
      const revoked = lage.batchRevoked ?? fams
      return { revoked, not_found: fams.filter((f) => !revoked.includes(f)) }
    }
    if (pfad.startsWith('/auth/devices/') && opt?.method === 'DELETE') {
      entzogen.push(decodeURIComponent(pfad.slice('/auth/devices/'.length)))
      return { message: 'Gerät entkoppelt' }
    }
    throw new Error(`unerwartet: ${pfad}`)
  }),
}))

// Das Verzeichnis, wie der Server es hält: das gekoppelte Gerät wartet.
vi.mock('@/api/social', () => ({
  getE2eeGeraete: vi.fn(async () => [
    {
      device_id: 'neu-0001',
      public_key: 'schluessel-neu',
      signing_public_key: 'sig-neu',
      label: 'Arbeitsrechner',
      is_approved: false,
    },
  ]),
}))

vi.mock('@/lib/angemeldetesKonto', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/angemeldetesKonto')>()),
  angemeldetesKonto: () => 10,
}))

vi.mock('@/services/geraet/kopplung', () => ({ uebergebeVerlauf: uebergabe }))

vi.mock('@/services/e2eeGeraet', () => ({
  // Die Rechnung selbst prüft `e2eeGeraet.test.ts`. Hier zählt, dass die
  // Nummer aus dem Schlüssel des gemeldeten Geräts kommt.
  sicherheitsnummer: vi.fn(async (schluessel: string) =>
    schluessel === 'schluessel-neu' ? '11111 22222 33333 44444' : '99999 99999 99999 99999',
  ),
  entferneGeraet: ausDerZustellung,
  gebeGeraetFrei: freigegeben,
}))

const NACHWEIS = { id: 'k', rawId: 'k', type: 'public-key', response: { signatur: 'echt' } }
vi.mock('@/services/passkeyService', () => ({ passkeyNachweis: vi.fn(async () => NACHWEIS), inDerApp: () => false }))

const { AiDevicePairingCard } = await import('./AiDevicePairingCard')
const { useAuthStore } = await import('@/stores/authStore')

const NEUES_GERAET = {
  device_id: 'neu-0001',
  public_key: 'schluessel-neu',
  label: 'Arbeitsrechner',
  created_at: '2026-09-23T10:00:00+00:00',
}

async function codeErzeugenUndEinloesen(neueGeraete: unknown[]) {
  lage.status = { exists: true, redeemed: false, expired: false }
  render(<AiDevicePairingCard />)
  fireEvent.change(screen.getByLabelText(i18n.t('ai.profile.devicesProofPassword')), {
    target: { value: 'mein-passwort' },
  })
  fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicesPair') }))
  await screen.findByText(CODE)
  lage.status = {
    exists: true,
    redeemed: true,
    expired: false,
    label: 'Laptop',
    family: 'familie-neu',
    neue_geraete: neueGeraete,
    verlauf_abgelegt: false,
  }
}

describe('AiDevicePairingCard — Nachweis vor dem Code', () => {
  it('erzeugt ohne Passwort keinen Code und schickt es mit', async () => {
    const { api } = await import('@/api/client')
    render(<AiDevicePairingCard />)
    const knopf = screen.getByRole('button', { name: i18n.t('ai.profile.devicesPair') })
    expect(knopf).toBeDisabled()
    fireEvent.change(screen.getByLabelText(i18n.t('ai.profile.devicesProofPassword')), {
      target: { value: 'mein-passwort' },
    })
    fireEvent.click(knopf)
    await screen.findByText(CODE)
    expect(api).toHaveBeenCalledWith(
      '/auth/devices/pairing',
      expect.objectContaining({ body: JSON.stringify({ label: '', password: 'mein-passwort' }) }),
    )
  })
})

describe('AiDevicePairingCard — Rückfrage vor der Übergabe', () => {
  beforeEach(() => {
    uebergabe.mockClear()
    ausDerZustellung.mockClear()
    freigegeben.mockClear()
    entzogen.length = 0
    useToastStore.setState({ toasts: [] })
  })

  it('zeigt Gerät und Sicherheitsnummer und übergibt erst auf Bestätigung', async () => {
    await codeErzeugenUndEinloesen([NEUES_GERAET])

    await screen.findByText('11111 22222 33333 44444', undefined, { timeout: 6_000 })
    expect(screen.getByText('Arbeitsrechner')).toBeInTheDocument()
    expect(uebergabe).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicePairHandOver') }))

    await waitFor(() => expect(uebergabe).toHaveBeenCalledWith(CODE, [NEUES_GERAET]))
    // Die bestätigte Nummer ist die Freigabe: ohne sie bekäme das neue Gerät
    // den Verlauf, aber keine Nachricht.
    expect(freigegeben).toHaveBeenCalledWith(expect.objectContaining({ device_id: 'neu-0001' }))
  }, 15_000)

  it('übergibt nichts, wenn die Nummer nicht passt und abgelehnt wird', async () => {
    await codeErzeugenUndEinloesen([NEUES_GERAET])
    await screen.findByText('11111 22222 33333 44444', undefined, { timeout: 6_000 })

    fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicePairDecline') }))

    await waitFor(() =>
      expect(screen.queryByText('11111 22222 33333 44444')).not.toBeInTheDocument(),
    )
    expect(uebergabe).not.toHaveBeenCalled()
  }, 15_000)

  it('sagt beim Ablehnen, dass das Gerät gekoppelt bleibt', async () => {
    // Ohne Verlauf ist es trotzdem ein Gerät des Kontos: es bekommt jede neue
    // Nachricht und den Schlüssel für Notizen und Kalender. Wer das nicht will,
    // muss es entfernen — und das muss hier stehen, nicht erst im Kleingedruckten.
    await codeErzeugenUndEinloesen([NEUES_GERAET])
    await screen.findByText('11111 22222 33333 44444', undefined, { timeout: 6_000 })

    fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicePairDecline') }))

    await waitFor(() =>
      expect(useToastStore.getState().toasts.map((t) => t.message)).toContain(
        i18n.t('ai.profile.devicePairDeclined'),
      ),
    )
    expect(i18n.t('ai.profile.devicePairDeclined', { lng: 'de' })).toMatch(/neue Nachrichten.*Notizen/)
    expect(i18n.t('ai.profile.devicePairDeclined', { lng: 'en' })).toMatch(/new messages.*notes/)
    expect(entzogen).toEqual([])
    expect(ausDerZustellung).not.toHaveBeenCalled()
  }, 15_000)

  it('entfernt ein Gerät, dessen Nummer nicht passt — Anmeldung und Zustellung', async () => {
    // Nur die Karte zu schliessen liess das Gerät im Verzeichnis: der nächste
    // Abgleich schickte ihm den Notizschlüssel, und jede neue Nachricht ging
    // auch an seinen Schlüssel. Ohne den Widerruf der Anmeldung trüge es sich
    // beim nächsten Start einfach wieder ein.
    await codeErzeugenUndEinloesen([NEUES_GERAET])
    await screen.findByText('11111 22222 33333 44444', undefined, { timeout: 6_000 })

    fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicePairRemove') }))

    await waitFor(() =>
      expect(ausDerZustellung).toHaveBeenCalledWith(expect.objectContaining({ device_id: 'neu-0001' })),
    )
    expect(freigegeben).not.toHaveBeenCalled()
    expect(entzogen).toEqual(['familie-neu'])
    expect(uebergabe).not.toHaveBeenCalled()
    await waitFor(() =>
      expect(useToastStore.getState().toasts.map((t) => t.message)).toContain(
        i18n.t('ai.profile.devicePairRemoved'),
      ),
    )
    expect(screen.queryByText('11111 22222 33333 44444')).not.toBeInTheDocument()
  }, 15_000)

  it('übergibt gar nicht, wenn sich mehr als ein Gerät gemeldet hat', async () => {
    // Welches wäre das neue? Raten hiesse, den Verlauf womöglich an das
    // untergeschobene zu geben.
    await codeErzeugenUndEinloesen([
      NEUES_GERAET,
      { ...NEUES_GERAET, device_id: 'fremd-0002', public_key: 'schluessel-fremd', label: 'Neu' },
    ])

    await waitFor(
      () =>
        expect(useToastStore.getState().toasts.map((t) => t.message)).toContain(
          i18n.t('ai.profile.devicePairTooMany'),
        ),
      { timeout: 6_000 },
    )
    expect(uebergabe).not.toHaveBeenCalled()
    expect(screen.queryByText('11111 22222 33333 44444')).not.toBeInTheDocument()
  }, 15_000)
})

describe('AiDevicePairingCard — nur eingerichtete Faktoren', () => {
  it('Passkey-Konto: kein Code-Feld, der Passkey-Nachweis geht mit', async () => {
    const { api } = await import('@/api/client')
    const { passkeyNachweis } = await import('@/services/passkeyService')
    useAuthStore.setState({
      user: { id: 10, two_factor_enabled: true, two_factor_methods: ['passkey'] } as never,
    })
    render(<AiDevicePairingCard />)

    expect(screen.queryByLabelText(i18n.t('ai.profile.devicesProofOtp'))).not.toBeInTheDocument()
    expect(screen.queryByLabelText(i18n.t('ai.profile.devicesProofPassword'))).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicesProofPasskey') }))

    await screen.findByText(CODE)
    expect(passkeyNachweis).toHaveBeenCalledWith('device_pairing')
    expect(api).toHaveBeenCalledWith(
      '/auth/devices/pairing',
      expect.objectContaining({ body: JSON.stringify({ label: '', passkey: NACHWEIS }) }),
    )
  })

  it('zeigt den Grund, wenn der Passkey-Weg mit einem bloßen String scheitert', async () => {
    const { passkeyNachweis } = await import('@/services/passkeyService')
    vi.mocked(passkeyNachweis).mockRejectedValueOnce('Command oeffne_browser not found')
    useAuthStore.setState({
      user: { id: 10, two_factor_enabled: true, two_factor_methods: ['passkey'] } as never,
    })
    render(<AiDevicePairingCard />)

    fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicesProofPasskey') }))

    await waitFor(() =>
      expect(useToastStore.getState().toasts.map((t) => t.message)).toContain(
        'Command oeffne_browser not found',
      ),
    )
  })

  it('App-Konto: nur das Code-Feld, kein Passkey-Knopf', () => {
    useAuthStore.setState({
      user: { id: 10, two_factor_enabled: true, two_factor_methods: ['totp'] } as never,
    })
    render(<AiDevicePairingCard />)

    expect(screen.getByLabelText(i18n.t('ai.profile.devicesProofOtp'))).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: i18n.t('ai.profile.devicesProofPasskey') }),
    ).not.toBeInTheDocument()
    // Nur ein Faktor: kein Wechsel zu einem Weg, den das Konto nicht hat.
    expect(screen.queryByRole('button', { name: i18n.t('auth.zweitfaktor.wegPasskey') })).not.toBeInTheDocument()
  })

  it('Konto mit beiden: erst der Passkey, per Wechsel der Code', async () => {
    const { api } = await import('@/api/client')
    const { passkeyNachweis } = await import('@/services/passkeyService')
    vi.mocked(passkeyNachweis).mockClear()
    useAuthStore.setState({
      user: { id: 10, two_factor_enabled: true, two_factor_methods: ['passkey', 'totp'] } as never,
    })
    render(<AiDevicePairingCard />)

    expect(screen.queryByLabelText(i18n.t('ai.profile.devicesProofOtp'))).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('auth.zweitfaktor.wegTotp') }))
    fireEvent.change(screen.getByLabelText(i18n.t('ai.profile.devicesProofOtp')), { target: { value: '123456' } })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicesPair') }))

    await screen.findByText(CODE)
    expect(passkeyNachweis).not.toHaveBeenCalled()
    expect(api).toHaveBeenCalledWith(
      '/auth/devices/pairing',
      expect.objectContaining({ body: JSON.stringify({ label: '', otp_code: '123456' }) }),
    )
  })

  it('kennzeichnet widerrufene Geräte eindeutig statt als Offline und erlaubt Entfernen', async () => {
    const { api } = await import('@/api/client')
    vi.mocked(api).mockImplementationOnce(async (pfad: string) => {
      if (pfad === '/auth/devices') {
        return [
          {
            family: 'fam-tot',
            label: 'Alter Laptop',
            paired_at: '2026-10-01T10:00:00Z',
            is_active: false,
            is_revoked: true,
            last_active_at: null,
          },
        ]
      }
      return {}
    })

    render(<AiDevicePairingCard />)

    expect(await screen.findByText('Alter Laptop')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('ai.profile.deviceRevokedBadge'))).toBeInTheDocument()
    expect(screen.queryByText(i18n.t('common.offline'))).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.deviceRemove') }))
    await waitFor(() => expect(entzogen).toContain('fam-tot'))
  })

  it('entkoppelt mehrere Geräte auf einmal über die einheitliche Mehrfachauswahl', async () => {
    batchEntzogen.length = 0
    confirmMock.mockResolvedValueOnce(true)
    lage.geraete = [
      {
        family: 'fam-pc',
        label: 'Arbeitsrechner',
        paired_at: '2026-10-01T10:00:00Z',
        is_active: true,
        is_revoked: false,
      },
      {
        family: 'fam-pontis',
        label: 'Pontis Browser',
        paired_at: '2026-10-02T10:00:00Z',
        is_active: false,
        is_revoked: false,
      },
    ]

    try {
      render(<AiDevicePairingCard />)

      expect(await screen.findByText('Arbeitsrechner')).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicesSelect') }))

      const kopfLeiste = screen.getAllByRole('toolbar')[0]
      fireEvent.click(within(kopfLeiste).getByRole('button', { name: i18n.t('ai.profile.devicesSelectAll') }))
      expect(within(kopfLeiste).getByText('2 ausgewählt')).toBeInTheDocument()

      fireEvent.click(
        within(kopfLeiste).getByRole('button', { name: i18n.t('ai.profile.devicesRevokeSelected') }),
      )

      await waitFor(() => expect(batchEntzogen).toEqual([['fam-pc', 'fam-pontis']]))
      expect(confirmMock).toHaveBeenCalledTimes(1)
    } finally {
      lage.geraete = []
    }
  })

  it('entkoppelt nichts, wenn der Bestätigungsdialog im Batch abgebrochen wird', async () => {
    batchEntzogen.length = 0
    confirmMock.mockResolvedValueOnce(false)
    lage.geraete = [
      { family: 'fam-1', label: 'Gerät A', paired_at: '2026-10-01T10:00:00Z', is_active: true },
      { family: 'fam-2', label: 'Gerät B', paired_at: '2026-10-02T10:00:00Z', is_active: true },
    ]

    try {
      render(<AiDevicePairingCard />)
      await screen.findByText('Gerät A')
      fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicesSelect') }))
      fireEvent.click(screen.getByLabelText('Gerät A auswählen'))
      fireEvent.click(
        within(screen.getAllByRole('toolbar')[0]).getByRole('button', {
          name: i18n.t('ai.profile.devicesRevokeSelected'),
        }),
      )

      await waitFor(() => expect(confirmMock).toHaveBeenCalled())
      expect(batchEntzogen).toEqual([])
    } finally {
      lage.geraete = []
    }
  })

  it('nutzt Singular bei 1 Gerät und meldet Info-Toast, wenn nichts mehr zu entkoppeln war', async () => {
    useToastStore.setState({ toasts: [] })
    confirmMock.mockResolvedValue(true)
    lage.geraete = [
      { family: 'fam-1', label: 'Einzelgerät', paired_at: '2026-10-01T10:00:00Z', is_active: true },
      { family: 'fam-2', label: 'Zweitgerät', paired_at: '2026-10-02T10:00:00Z', is_active: true },
    ]

    try {
      render(<AiDevicePairingCard />)
      await screen.findByText('Einzelgerät')
      fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicesSelect') }))
      fireEvent.click(screen.getByLabelText('Einzelgerät auswählen'))
      fireEvent.click(
        within(screen.getAllByRole('toolbar')[0]).getByRole('button', {
          name: i18n.t('ai.profile.devicesRevokeSelected'),
        }),
      )

      await waitFor(() =>
        expect(confirmMock).toHaveBeenCalledWith(
          expect.objectContaining({
            title: '1 Gerät entkoppeln?',
            message: 'Das gewählte Gerät wird sofort abgemeldet und verliert den Zugang.',
          }),
        ),
      )
      await waitFor(() =>
        expect(useToastStore.getState().toasts.some((item) => item.message === '1 Gerät entkoppelt.')).toBe(true),
      )

      // Fall revoked: [] -> Info-Toast statt falscher Erfolgszahl
      useToastStore.setState({ toasts: [] })
      lage.batchRevoked = []
      fireEvent.click(screen.getByRole('button', { name: i18n.t('ai.profile.devicesSelect') }))
      fireEvent.click(screen.getByLabelText('Einzelgerät auswählen'))
      fireEvent.click(
        within(screen.getAllByRole('toolbar')[0]).getByRole('button', {
          name: i18n.t('ai.profile.devicesRevokeSelected'),
        }),
      )
      await waitFor(() =>
        expect(
          useToastStore.getState().toasts.some((item) => item.message === i18n.t('ai.profile.devicesRevokedBatchNone')),
        ).toBe(true),
      )
    } finally {
      lage.geraete = []
      lage.batchRevoked = null
    }
  })
})
