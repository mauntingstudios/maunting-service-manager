/**
 * Die Leck-Prüfung schickt einen Teil des Passwort-Prüfwerts an Have I Been
 * Pwned. Bis 02.10.2026 ließ sie sich nirgends abschalten, und die
 * Datenschutzerklärung nannte GitHub als einzige Ausnahme.
 */

import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { TresorSicherheitTab } from './TresorSicherheitTab'
import { checkPasswordLeak, VAULT_LEAK_CHECK_ENABLED_KEY } from './leakChecker'
import { useVaultStore } from './vaultStore'

vi.mock('../tauri', () => ({
  FACH_TRESOR: 'vault_biometric_key',
  pruefeBiometrieVerfuegbar: vi.fn().mockResolvedValue(false),
  biometrieSpeicherVerfuegbar: vi.fn().mockResolvedValue(false),
  biometrieSpeicherFragtSelbst: vi.fn().mockResolvedValue(false),
}))

describe('Tresor-Sicherheit: Leck-Prüfung', () => {
  beforeEach(() => {
    localStorage.clear()
    useVaultStore.setState({ checkBiometricsSupport: vi.fn(async () => undefined) })
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('ist an und lässt sich abschalten; danach geht nichts mehr hinaus', async () => {
    const anfragen = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('', { status: 200 }))
    render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )
    const schalter = screen.getByRole('switch', { name: i18n.t('mss.vault.leckPruefung') })
    expect(schalter).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(schalter)
    expect(schalter).toHaveAttribute('aria-checked', 'false')
    expect(localStorage.getItem(VAULT_LEAK_CHECK_ENABLED_KEY)).toBe('false')
    expect(await checkPasswordLeak('ein-langes-passwort')).toEqual({ isLeaked: false, count: 0, checked: false })
    expect(anfragen).not.toHaveBeenCalled()

    fireEvent.click(schalter)
    expect(localStorage.getItem(VAULT_LEAK_CHECK_ENABLED_KEY)).toBe('true')
  })

  it('nennt jeden Schalter beim Namen, auch für Screenreader', () => {
    render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )
    // Bis 03.10.2026 standen Fensterwechsel und Fingerabdruck ohne Namen da.
    for (const schalter of screen.getAllByRole('switch')) expect(schalter).toHaveAccessibleName()
    expect(screen.getByRole('switch', { name: i18n.t('mss.vault.beiFensterwechsel') })).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: i18n.t('mss.vault.biometrieSchalter') })).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: i18n.t('mss.vault.kiSpiegelung') })).toBeInTheDocument()
  })

  it('erlaubt das Umschalten der KI-Dateianhang-Spiegelung', () => {
    render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )
    const kiSchalter = screen.getByRole('switch', { name: i18n.t('mss.vault.kiSpiegelung') })
    expect(kiSchalter).toHaveAttribute('aria-checked', 'false')

    fireEvent.click(kiSchalter)
    expect(kiSchalter).toHaveAttribute('aria-checked', 'true')
    expect(localStorage.getItem('msm_vault_mirror_chat_attachments')).toBe('true')

    fireEvent.click(kiSchalter)
    expect(kiSchalter).toHaveAttribute('aria-checked', 'false')
    expect(localStorage.getItem('msm_vault_mirror_chat_attachments')).toBe('false')
  })

  it('öffnet den Biometrie-Aktivierungsdialog mit Dialog und PasswordInput, unterstützt Bestätigung und Abbruch', async () => {
    const enableBiometrics = vi.fn().mockResolvedValue(true)
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      isBiometricsSupported: true,
      isBiometricsEnabled: false,
      enableBiometrics,
    })

    render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )

    const bioSchalter = screen.getByRole('switch', { name: i18n.t('mss.vault.biometrieSchalter') })
    await act(async () => {
      fireEvent.click(bioSchalter)
    })

    // Dialog ist offen
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toBeInTheDocument()
    expect(screen.getByText(i18n.t('mss.vault.biometrieEinrichten'))).toBeInTheDocument()

    // PasswordInput existiert (hat das Auge-Symbol und placeholder)
    const pwInput = screen.getByPlaceholderText(i18n.t('mss.vault.masterPasswort'))
    expect(pwInput).toBeInTheDocument()
    expect(pwInput).toHaveAttribute('type', 'password')

    // Abbrechen schließt den Dialog und leert das Passwort
    await act(async () => {
      fireEvent.change(pwInput, { target: { value: 'geheimes-passwort' } })
    })
    const abbrechenKnopf = screen.getByRole('button', { name: i18n.t('common.cancel') })
    await act(async () => {
      fireEvent.click(abbrechenKnopf)
    })

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(enableBiometrics).not.toHaveBeenCalled()

    // Erneut öffnen: Passwortfeld ist leer
    await act(async () => {
      fireEvent.click(bioSchalter)
    })
    const pwInputNeu = await screen.findByPlaceholderText(i18n.t('mss.vault.masterPasswort'))
    expect(pwInputNeu).toHaveValue('')

    // Absenden ruft enableBiometrics auf
    await act(async () => {
      fireEvent.change(pwInputNeu, { target: { value: 'richtiges-passwort' } })
    })
    const aktivierenKnopf = screen.getByRole('button', { name: i18n.t('mss.vault.biometrieAktivieren') })
    await act(async () => {
      fireEvent.click(aktivierenKnopf)
    })

    expect(enableBiometrics).toHaveBeenCalledWith('richtiges-passwort')
  })

  it('Schließen über Schließen-Symbol (X) schließt den Dialog und leert den Entwurf', async () => {
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      isBiometricsSupported: true,
      isBiometricsEnabled: false,
    })

    render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )

    const bioSchalter = screen.getByRole('switch', { name: i18n.t('mss.vault.biometrieSchalter') })
    await act(async () => {
      fireEvent.click(bioSchalter)
    })

    const pwInput = await screen.findByPlaceholderText(i18n.t('mss.vault.masterPasswort'))
    await act(async () => {
      fireEvent.change(pwInput, { target: { value: 'nicht-abgesendet' } })
    })

    const xKnopf = screen.getByRole('button', { name: i18n.t('common.close') })
    await act(async () => {
      fireEvent.click(xKnopf)
    })

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    // Erneut öffnen: Passwort ist leer
    await act(async () => {
      fireEvent.click(bioSchalter)
    })
    const pwInputNeu = await screen.findByPlaceholderText(i18n.t('mss.vault.masterPasswort'))
    expect(pwInputNeu).toHaveValue('')
  })

  it('zeigt kein Reset-Menü: „Master-Passwort vergessen?" gehört an das Schloss in der Tresor-Ansicht', () => {
    useVaultStore.setState({ isInitialized: true, isUnlocked: true })
    render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )
    expect(screen.queryByText(i18n.t('mss.vault.zuruecksetzen.titel'))).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: i18n.t('mss.vault.zuruecksetzen.link') })).not.toBeInTheDocument()
  })

  it('fragt vor Rollback nach Kontopasswort und übermittelt den Nachweis', async () => {
    const rollbackRotation = vi.fn().mockResolvedValue(true)
    useAuthStore.setState({ user: { id: 1, username: 'u', has_password: true, totp_enabled: false, passkeys_count: 0 } as never })
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      rotationState: 'committed',
      rollbackRotation,
    })

    render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )

    const openBtn = screen.getByRole('button', { name: i18n.t('mss.vault.rotationRollback') })
    await act(async () => {
      fireEvent.click(openBtn)
    })

    const pwInput = await screen.findByLabelText(i18n.t('mss.vault.rotationKontoPasswort'))
    await act(async () => {
      fireEvent.change(pwInput, { target: { value: 'mein-konto-pw' } })
    })

    const confirmBtns = screen.getAllByRole('button', { name: i18n.t('mss.vault.rotationRollback') })
    await act(async () => {
      fireEvent.click(confirmBtns[confirmBtns.length - 1])
    })

    expect(rollbackRotation).toHaveBeenCalledWith({ password: 'mein-konto-pw' })
  })

  it('zeigt den Profil-v2-Upgrade-Hinweis bei KDF v1 und blendet ihn bei v2 aus', () => {
    useVaultStore.setState({ isInitialized: true, isUnlocked: true, kdfVersion: 1 })
    const { rerender } = render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )
    expect(screen.getByText(i18n.t('mss.vault.kdfUpgradeHinweis'))).toBeInTheDocument()
    expect(screen.getByRole('button', { name: i18n.t('mss.vault.kdfUpgradeKnopf') })).toBeInTheDocument()

    act(() => {
      useVaultStore.setState({ kdfVersion: 2 })
    })
    rerender(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )
    expect(screen.queryByText(i18n.t('mss.vault.kdfUpgradeHinweis'))).not.toBeInTheDocument()
  })

  it('fängt fehlgeschlagenen Kontonachweis beim Rollback sauber ab und setzt rbBusy zurück', async () => {
    const rollbackRotation = vi.fn().mockRejectedValue(new Error('Passkey abgebrochen'))
    useAuthStore.setState({ user: { id: 1, username: 'u', has_password: true, totp_enabled: false, passkeys_count: 0 } as never })
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      rotationState: 'committed',
      rollbackRotation,
    })

    render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.rotationRollback') }))
    })
    const pwInput = await screen.findByLabelText(i18n.t('mss.vault.rotationKontoPasswort'))
    await act(async () => {
      fireEvent.change(pwInput, { target: { value: 'mein-konto-pw' } })
    })

    const confirmBtns = screen.getAllByRole('button', { name: i18n.t('mss.vault.rotationRollback') })
    const confirmBtn = confirmBtns[confirmBtns.length - 1]
    await act(async () => {
      fireEvent.click(confirmBtn)
    })

    expect(rollbackRotation).toHaveBeenCalled()
    expect(confirmBtn).not.toBeDisabled()
  })

  it('blockiert leeres Kontopasswort beim Rollback, setzt rbBusy bei false zurück und erlaubt passwortloses Konto', async () => {
    const rollbackRotation = vi.fn().mockResolvedValue(false)
    useAuthStore.setState({ user: { id: 1, username: 'u', has_password: true, totp_enabled: false, passkeys_count: 0 } as never })
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      rotationState: 'committed',
      rollbackRotation,
    })

    const { unmount } = render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.rotationRollback') }))
    })
    const confirmBtns = screen.getAllByRole('button', { name: i18n.t('mss.vault.rotationRollback') })
    const confirmBtn = confirmBtns[confirmBtns.length - 1]
    expect(confirmBtn).toBeDisabled()

    const pwInput = await screen.findByLabelText(i18n.t('mss.vault.rotationKontoPasswort'))
    await act(async () => {
      fireEvent.change(pwInput, { target: { value: 'ok-pw' } })
    })
    expect(confirmBtn).not.toBeDisabled()
    await act(async () => {
      fireEvent.click(confirmBtn)
    })
    expect(rollbackRotation).toHaveBeenCalledWith({ password: 'ok-pw' })
    expect(confirmBtn).not.toBeDisabled()
    unmount()

    // Passwortloses Konto zeigt Warnhinweis ohne Nachweis (has_password=false, totp=false, passkeys=0)
    useAuthStore.setState({ user: { id: 1, username: 'u', has_password: false, totp_enabled: false, passkeys_count: 0 } as never })
    render(
      <MemoryRouter>
        <TresorSicherheitTab />
      </MemoryRouter>,
    )
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.vault.rotationRollback') }))
    })
    expect(screen.getByText(i18n.t('mss.vault.rotationKeinNachweis'))).toBeInTheDocument()
  })
})

