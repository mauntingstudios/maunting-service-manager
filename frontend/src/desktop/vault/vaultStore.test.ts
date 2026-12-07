import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import i18n from '@/i18n'
import {
  useVaultStore,
  blindVaultSync,
  getPendingQueue,
  cleanseVulnerableBiometricData,
  runBiometricsMigration,
} from './vaultStore'
import {
  biometrieLoeschen,
  biometrieSpeichern,
  biometrieSpeicherFragtSelbst,
  pruefeBiometrieVerfuegbar,
  verifiziereBiometrie,
} from '../tauri'

vi.mock('../tauri', () => ({
  FACH_TRESOR: 'vault_biometric_key',
  biometrieSpeichern: vi.fn().mockResolvedValue(undefined),
  biometrieEntsperren: vi.fn().mockImplementation(async () => 'super-strong-master-password-2026'),
  biometrieLoeschen: vi.fn().mockResolvedValue(undefined),
  pruefeBiometrieVerfuegbar: vi.fn().mockResolvedValue(true),
  // Seit 09/2026 fragt `isBiometricsAvailable` zweierlei: ob sich jemand
  // bestätigen lässt **und** ob ein Geheimnis verwahrt werden kann. Auf Android
  // gilt nur das erste, und der Tresor bot dort einen Schnelleinstieg an, der
  // beim Einrichten scheiterte.
  biometrieSpeicherVerfuegbar: vi.fn().mockResolvedValue(true),
  // Windows-Verhalten: der Credential Store fragt beim Ablegen nicht von sich
  // aus, also muss die Anwendung vorher bestätigen lassen. Auf Android ist das
  // umgekehrt — dafür der Test weiter unten.
  biometrieSpeicherFragtSelbst: vi.fn().mockResolvedValue(false),
  verifiziereBiometrie: vi.fn().mockResolvedValue(true),
  setzeTresorSchutz: vi.fn().mockResolvedValue(undefined),
}))

describe('useVaultStore - Security & Operations', () => {
  beforeEach(() => {
    localStorage.clear()
    sessionStorage.clear()
    useVaultStore.setState({
      isInitialized: false,
      isUnlocked: false,
      isUnlocking: false,
      failedUnlockAttempts: 0,
      lockedUntilMs: 0,
      userKey: null,
      bucketId: null,
      kdfVersion: 1,
      items: [],
      selectedItemId: null,
      autoLockMinutes: 15,
      lockOnWindowBlur: false,
      isBiometricsEnabled: false,
      lastActivityTime: Date.now(),
    })
  })

  it('updates autoLockMinutes and persists to localStorage', () => {
    const store = useVaultStore.getState()
    store.setAutoLockMinutes(30)
    expect(useVaultStore.getState().autoLockMinutes).toBe(30)
    expect(localStorage.getItem('mss:vault_autolock_minutes')).toBe('30')
  })

  it('updates lockOnWindowBlur and persists to localStorage', () => {
    const store = useVaultStore.getState()
    store.setLockOnWindowBlur(true)
    expect(useVaultStore.getState().lockOnWindowBlur).toBe(true)
    expect(localStorage.getItem('mss:vault_lock_on_blur')).toBe('true')
  })

  it('records activity and updates lastActivityTime', () => {
    const past = Date.now() - 10000
    useVaultStore.setState({ lastActivityTime: past })
    useVaultStore.getState().recordActivity()
    expect(useVaultStore.getState().lastActivityTime).toBeGreaterThanOrEqual(past + 5000)
  })

  it('memory hygiene on lock() clears all sensitive state from RAM (SEC-05)', () => {
    const fakeKey = {} as CryptoKey
    useVaultStore.setState({
      isUnlocked: true,
      userKey: fakeKey,
      bucketId: 'abcdef',
      selectedItemId: 'item-1',
      items: [
        { id: 'item-1', service: 'SecretService', username: 'admin', password: 'secretpassword', createdAt: 1, updatedAt: 1, revision: 1 },
      ],
    })

    useVaultStore.getState().lock()

    const state = useVaultStore.getState()
    expect(state.isUnlocked).toBe(false)
    expect(state.userKey).toBeNull()
    expect(state.bucketId).toBeNull()
    expect(state.selectedItemId).toBeNull()
    expect(state.items).toHaveLength(0)
  })

  it('auto-locks when inactivity exceeds autoLockMinutes', () => {
    const fakeKey = {} as CryptoKey
    useVaultStore.setState({
      isUnlocked: true,
      userKey: fakeKey,
      items: [{ id: '1', service: 'Test', username: '', password: 'abc', createdAt: 1, updatedAt: 1, revision: 1 }],
      autoLockMinutes: 10,
      lastActivityTime: Date.now() - 11 * 60 * 1000, // 11 minutes ago
    })

    const locked = useVaultStore.getState().checkAutoLock()
    expect(locked).toBe(true)

    const state = useVaultStore.getState()
    expect(state.isUnlocked).toBe(false)
    expect(state.userKey).toBeNull()
    expect(state.items).toHaveLength(0)
  })

  it('does not auto-lock when within autoLockMinutes threshold', () => {
    const fakeKey = {} as CryptoKey
    useVaultStore.setState({
      isUnlocked: true,
      userKey: fakeKey,
      autoLockMinutes: 15,
      lastActivityTime: Date.now() - 5 * 60 * 1000, // 5 minutes ago
    })

    const locked = useVaultStore.getState().checkAutoLock()
    expect(locked).toBe(false)

    const state = useVaultStore.getState()
    expect(state.isUnlocked).toBe(true)
    expect(state.userKey).toBe(fakeKey)
  })

  it('startet die Untätigkeitsfrist beim Entsperren neu, nicht beim Laden der Seite', async () => {
    const masterPassword = 'super-strong-master-password-2026'
    await useVaultStore.getState().initializeVault(masterPassword)
    useVaultStore.getState().lock()

    // Der Sperrbildschirm stand eine halbe Stunde, bevor jemand sein Passwort
    // eingetippt hat.
    useVaultStore.setState({
      autoLockMinutes: 15,
      lastActivityTime: Date.now() - 30 * 60 * 1000,
    })

    expect(await useVaultStore.getState().unlock(masterPassword)).toBe(true)

    // Ohne das Nachstellen der Uhr gilt der Tresor im selben Moment als „seit
    // 30 Minuten untätig": er geht auf und beim nächsten Takt sofort wieder zu.
    expect(useVaultStore.getState().checkAutoLock()).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(true)

    useVaultStore.getState().recordActivity()
    expect(useVaultStore.getState().isUnlocked).toBe(true)
  })

  it('blocks brute-force attempts with lockout window (SEC-07)', async () => {
    useVaultStore.setState({
      lockedUntilMs: Date.now() + 5000, // locked for 5 seconds
      failedUnlockAttempts: 3,
    })

    const success = await useVaultStore.getState().unlock('any-password')
    expect(success).toBe(false)
    expect(useVaultStore.getState().unlockError).toMatch(/Zu viele Fehlversuche/)
  })

  it('disables biometrics, clears enabled flag, and cleanses biometric data from keyring', async () => {
    localStorage.setItem('mss:vault_bio_wrapped', 'some_envelope')
    localStorage.setItem('mss:vault_biometrics_enabled', 'true')
    useVaultStore.setState({ isBiometricsEnabled: true })

    await useVaultStore.getState().disableBiometrics()

    expect(useVaultStore.getState().isBiometricsEnabled).toBe(false)
    expect(localStorage.getItem('mss:vault_bio_wrapped')).toBeNull()
    expect(localStorage.getItem('mss:vault_biometrics_enabled')).toBe('false')
  })

  it('cleanseVulnerableBiometricData unconditionally removes mss:vault_bio_wrapped and mss:vault_device_salt (SEC-CRIT-01)', async () => {
    localStorage.setItem('mss:vault_bio_wrapped', 'bad_legacy_envelope')
    localStorage.setItem('mss:vault_device_salt', 'bad_legacy_salt')

    await cleanseVulnerableBiometricData()

    expect(localStorage.getItem('mss:vault_bio_wrapped')).toBeNull()
    expect(localStorage.getItem('mss:vault_device_salt')).toBeNull()
    expect(biometrieLoeschen).toHaveBeenCalled()
  })

  it('runBiometricsMigration cleanses legacy envelopes, resets biometrics_enabled flag, and marks migrated (SEC-CRIT-01)', () => {
    localStorage.setItem('mss:vault_bio_wrapped', 'bad_legacy_envelope')
    localStorage.setItem('mss:vault_device_salt', 'bad_legacy_salt')
    localStorage.setItem('mss:vault_biometrics_enabled', 'true')
    localStorage.removeItem('mss:vault_bio_migrated_v2')

    runBiometricsMigration()

    expect(localStorage.getItem('mss:vault_bio_wrapped')).toBeNull()
    expect(localStorage.getItem('mss:vault_device_salt')).toBeNull()
    expect(localStorage.getItem('mss:vault_biometrics_enabled')).toBeNull()
    expect(localStorage.getItem('mss:vault_bio_migrated_v2')).toBe('true')
  })

  it('runBiometricsMigration cleanses re-introduced legacy keys even if VAULT_BIO_MIGRATED_KEY is present (SEC-CRIT-01)', () => {
    localStorage.setItem('mss:vault_bio_migrated_v2', 'true')
    localStorage.setItem('mss:vault_bio_wrapped', 'bad_legacy_envelope')
    localStorage.setItem('mss:vault_device_salt', 'bad_legacy_salt')
    localStorage.setItem('mss:vault_biometrics_enabled', 'true')

    runBiometricsMigration()

    expect(localStorage.getItem('mss:vault_bio_wrapped')).toBeNull()
    expect(localStorage.getItem('mss:vault_device_salt')).toBeNull()
    expect(localStorage.getItem('mss:vault_biometrics_enabled')).toBeNull()
  })

  it('enableBiometrics rejects when biometrics is not supported (SEC-CRIT-01)', async () => {
    vi.mocked(pruefeBiometrieVerfuegbar).mockResolvedValue(false)
    try {
      const store = useVaultStore.getState()
      await store.initializeVault('master-password-123')

      await expect(store.enableBiometrics('master-password-123')).rejects.toThrow(i18n.t('mss.vault.errors.biometricsNotSupported'))
    } finally {
      vi.mocked(pruefeBiometrieVerfuegbar).mockResolvedValue(true)
    }
  })

  it('unlockWithBiometrics fails safely when biometrics is not supported on the device (SEC-CRIT-01)', async () => {
    vi.mocked(pruefeBiometrieVerfuegbar).mockResolvedValue(false)
    try {
      const store = useVaultStore.getState()

      const ok = await store.unlockWithBiometrics()
      expect(ok).toBe(false)
      expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.biometricsNotSupportedShort'))
    } finally {
      vi.mocked(pruefeBiometrieVerfuegbar).mockResolvedValue(true)
    }
  })

  it('checkBiometricsSupport synchronizes isBiometricsEnabled with platform support', async () => {
    localStorage.setItem('mss:vault_biometrics_enabled', 'true')
    vi.mocked(pruefeBiometrieVerfuegbar).mockResolvedValue(false)
    try {
      const supported = await useVaultStore.getState().checkBiometricsSupport()
      expect(supported).toBe(false)
      expect(useVaultStore.getState().isBiometricsSupported).toBe(false)
      expect(useVaultStore.getState().isBiometricsEnabled).toBe(false)
    } finally {
      vi.mocked(pruefeBiometrieVerfuegbar).mockResolvedValue(true)
    }
  })

  it('enableBiometrics persists secrets exclusively in hardware Credential Store, never in localStorage (SEC-CRIT-01)', async () => {
    const masterPassword = 'super-strong-master-password-2026'
    const store = useVaultStore.getState()
    await store.initializeVault(masterPassword)

    await store.enableBiometrics(masterPassword)

    expect(useVaultStore.getState().isBiometricsEnabled).toBe(true)
    expect(localStorage.getItem('mss:vault_biometrics_enabled')).toBe('true')
    // Crucial: master password or wrapped envelopes MUST NOT exist in localStorage
    expect(localStorage.getItem('mss:vault_bio_wrapped')).toBeNull()
    expect(localStorage.getItem('mss:vault_device_salt')).toBeNull()

    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i)
      const val = localStorage.getItem(key!)
      expect(val).not.toContain(masterPassword)
      expect(val).not.toContain('sv-bio-v1:')
    }
  })

  it('fragt vor dem Ablegen, wenn der Schlüsselspeicher es nicht selbst tut (Windows)', async () => {
    const masterPassword = 'super-strong-master-password-2026'
    const store = useVaultStore.getState()
    await store.initializeVault(masterPassword)
    vi.mocked(verifiziereBiometrie).mockClear()

    await store.enableBiometrics(masterPassword)

    // Der Credential Store nimmt ein Geheimnis wortlos entgegen. Ohne diese
    // Abfrage könnte jemand an einem unbeaufsichtigten Rechner seinen eigenen
    // Finger an ein fremdes Master-Passwort binden.
    expect(verifiziereBiometrie).toHaveBeenCalledOnce()
    expect(biometrieSpeichern).toHaveBeenCalledWith(masterPassword, 'vault_biometric_key')
  })

  it('fragt nicht doppelt, wenn der Schlüsselspeicher selbst fragt (Android)', async () => {
    const masterPassword = 'super-strong-master-password-2026'
    const store = useVaultStore.getState()
    await store.initializeVault(masterPassword)
    vi.mocked(verifiziereBiometrie).mockClear()
    vi.mocked(biometrieSpeicherFragtSelbst).mockResolvedValueOnce(true)

    await store.enableBiometrics(masterPassword)

    // Der Android-Keystore verlangt die Bestätigung schon zum Verschlüsseln.
    // Eine zusätzliche davor wäre derselbe Fingerabdruck zweimal hintereinander
    // — das sieht nicht nach Sorgfalt aus, sondern nach einem Fehler.
    expect(verifiziereBiometrie).not.toHaveBeenCalled()
    expect(biometrieSpeichern).toHaveBeenCalledWith(masterPassword, 'vault_biometric_key')
    expect(useVaultStore.getState().isBiometricsEnabled).toBe(true)
  })

  it('enableBiometrics rejects wrong password even when canary is missing from localStorage', async () => {
    const store = useVaultStore.getState()
    await store.initializeVault('correct-password-123')

    const currentBucket = useVaultStore.getState().bucketId
    expect(currentBucket).toBeTruthy()

    // Simulate missing canary (e.g. storage clear or sync from another device)
    localStorage.removeItem(`mss:vault_canary_${currentBucket}`)

    // Attempting to enable biometrics with wrong password must throw and not save to keyring
    await expect(store.enableBiometrics('wrong-password-456')).rejects.toThrow(i18n.t('mss.vault.errors.wrongMasterPassword'))
    expect(useVaultStore.getState().isBiometricsEnabled).toBe(false)
  })

  it('unlockWithBiometrics unlocks using OS Credential Store without reading from localStorage (SEC-CRIT-01)', async () => {
    const masterPassword = 'super-strong-master-password-2026'
    await useVaultStore.getState().initializeVault(masterPassword)
    useVaultStore.getState().lock()
    expect(useVaultStore.getState().isUnlocked).toBe(false)

    // Ensure localStorage contains no biometric secret
    expect(localStorage.getItem('mss:vault_bio_wrapped')).toBeNull()
    expect(localStorage.getItem('mss:vault_device_salt')).toBeNull()

    // Unlock via biometrics
    const success = await useVaultStore.getState().unlockWithBiometrics()
    expect(success).toBe(true)
    expect(useVaultStore.getState().isUnlocked).toBe(true)
  })

  it('resetLocalVaultState removes all sensitive keys including legacy salts and resets initialized status', () => {
    localStorage.setItem('mss:vault_setup_done', 'true')
    localStorage.setItem('mss:vault_salt', '0123456789abcdef')
    localStorage.setItem('mss:vault_server_bucket', 'bucket-123')
    localStorage.setItem('mss:vault_biometrics_enabled', 'true')
    localStorage.setItem('mss:vault_bio_wrapped', 'envelope-xyz')
    localStorage.setItem('mss:vault_device_salt', 'salt-xyz')

    useVaultStore.setState({ isInitialized: true, isUnlocked: true })
    useVaultStore.getState().resetLocalVaultState()

    expect(useVaultStore.getState().isInitialized).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
    expect(localStorage.getItem('mss:vault_setup_done')).toBeNull()
    expect(localStorage.getItem('mss:vault_salt')).toBeNull()
    expect(localStorage.getItem('mss:vault_server_bucket')).toBeNull()
    expect(localStorage.getItem('mss:vault_biometrics_enabled')).toBeNull()
    expect(localStorage.getItem('mss:vault_bio_wrapped')).toBeNull()
    expect(localStorage.getItem('mss:vault_device_salt')).toBeNull()
  })

  it('rejects unlock when derived bucket does not match server bucket (ZKP validation)', async () => {
    localStorage.setItem('mss:vault_salt', '00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff')
    localStorage.setItem('mss:vault_server_bucket', 'different-server-bucket-id')

    const success = await useVaultStore.getState().unlock('master-password-123')
    expect(success).toBe(false)
    expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.wrongMasterPassword'))
  })

  it('blindVaultSync sends POST to /api/vault/blind-sync with credentials: omit and auth_token', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce({
      ok: true,
      json: async () => ({ server_revision: 4, entries: [] }),
    } as Response)

    const payload = {
      bucket_id: 'a'.repeat(64),
      auth_token: 'b'.repeat(64),
      since_revision: 2,
      mutations: [],
    }

    const response = await blindVaultSync(payload)
    expect(response.server_revision).toBe(4)
    expect(fetchSpy).toHaveBeenCalledTimes(1)

    const [calledUrl, calledInit] = fetchSpy.mock.calls[0]
    expect(String(calledUrl)).toContain('/api/vault/blind-sync')
    expect(calledInit?.method).toBe('POST')
    expect(calledInit?.credentials).toBe('omit')
    // No Authorization or X-CSRF-Token headers
    const headers = calledInit?.headers as Record<string, string>
    expect(headers?.['Authorization']).toBeUndefined()
    expect(headers?.['X-CSRF-Token']).toBeUndefined()
    expect(headers?.['Content-Type']).toBe('application/json')
  })

  it('unlock does not make background call to checkHintStatus', async () => {
    const checkHintSpy = vi.spyOn(useVaultStore.getState(), 'checkHintStatus')
    localStorage.setItem('mss:vault_salt', '00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff')

    await useVaultStore.getState().unlock('test-password-check')

    // checkHintStatus should not be triggered during unlock
    expect(checkHintSpy).not.toHaveBeenCalled()
  })

  it('syncWithServer sends in-flight pending mutations in a follow-up round and writes canary if missing', async () => {
    const bucketId = 'e'.repeat(64)
    const rawKey = new Uint8Array(32).fill(7)
    const userKey = await window.crypto.subtle.importKey(
      'raw',
      rawKey,
      { name: 'AES-GCM', length: 256 },
      false,
      ['encrypt', 'decrypt'],
    )

    useVaultStore.setState({
      userKey,
      bucketId,
      bucketAuthToken: 'token-' + 'e'.repeat(58),
      syncStatus: 'synced',
      items: [],
    })

    const initialMutation = { id: 'mut-1', ciphertext: 'sv-vault-v1:c1', revision: 1, is_deleted: false }
    localStorage.setItem(`mss:vault_pending_${bucketId}`, JSON.stringify([initialMutation]))

    // Mock blindVaultSync to simulate an in-flight mutation added while request is awaiting response
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    fetchSpy.mockClear()
    fetchSpy.mockImplementationOnce(async () => {
      // Simulate concurrent mutation added in flight
      const inFlightMutation = { id: 'mut-2', ciphertext: 'sv-vault-v1:c2', revision: 2, is_deleted: false }
      const current = JSON.parse(localStorage.getItem(`mss:vault_pending_${bucketId}`) || '[]')
      localStorage.setItem(`mss:vault_pending_${bucketId}`, JSON.stringify([...current, inFlightMutation]))

      return {
        ok: true,
        json: async () => ({
          server_revision: 5,
          entries: [{ id: 'mut-1', ciphertext: 'sv-vault-v1:c1', revision: 5, is_deleted: false }],
        }),
      } as Response
    })
    fetchSpy.mockImplementationOnce(async () => ({
      ok: true,
      json: async () => ({
        server_revision: 6,
        entries: [{ id: 'mut-2', ciphertext: 'sv-vault-v1:c2', revision: 6, is_deleted: false }],
      }),
    }) as Response)

    await useVaultStore.getState().syncWithServer()

    // mut-2 was added in flight: it must survive the first round and go out
    // in the second, not wait for the next save to trigger a sync.
    expect(fetchSpy).toHaveBeenCalledTimes(2)
    const zweiteRunde = JSON.parse(String(fetchSpy.mock.calls[1][1]?.body))
    expect(zweiteRunde.mutations.map((m: { id: string }) => m.id)).toEqual(['mut-2'])
    expect(localStorage.getItem(`mss:vault_pending_${bucketId}`)).toBeNull()

    // Canary should be created since it was missing
    const canary = localStorage.getItem(`mss:vault_canary_${bucketId}`)
    expect(canary).not.toBeNull()
    expect(canary?.startsWith('sv-vault-v2:')).toBe(true)
  })

  it('syncWithServer sets syncStatus to error on 401 response', async () => {
    const bucketId = 'd'.repeat(64)
    const rawKey = new Uint8Array(32).fill(8)
    const userKey = await window.crypto.subtle.importKey(
      'raw',
      rawKey,
      { name: 'AES-GCM', length: 256 },
      false,
      ['encrypt', 'decrypt'],
    )

    useVaultStore.setState({
      userKey,
      bucketId,
      bucketAuthToken: 'token-' + 'd'.repeat(58),
      syncStatus: 'synced',
    })

    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce({
      ok: false,
      status: 401,
    } as Response)

    await useVaultStore.getState().syncWithServer()

    expect(useVaultStore.getState().syncStatus).toBe('error')
  })

  it('unlock succeeds and does not lock out user when canary is valid but a cached blob is corrupted', async () => {
    const masterPassword = 'correct-master-password-123'

    // Initialize vault with canary and derives bucketId
    await useVaultStore.getState().initializeVault(masterPassword)
    const bucketId = useVaultStore.getState().bucketId!
    expect(useVaultStore.getState().isUnlocked).toBe(true)

    // Lock the store
    useVaultStore.getState().lock()
    expect(useVaultStore.getState().isUnlocked).toBe(false)

    // Inject a corrupted/tampered ciphertext blob into local storage cache
    const corruptedBlobs = [
      {
        id: 'corrupted-item-1',
        ciphertext: 'sv-vault-v1:bad_ciphertext_data_tampered',
        revision: 1,
        is_deleted: false,
      },
    ]
    localStorage.setItem(`mss:vault_blobs_${bucketId}`, JSON.stringify(corruptedBlobs))

    // Re-unlocking with the correct master password MUST succeed because canary is valid!
    await expect(useVaultStore.getState().unlock(masterPassword)).resolves.not.toThrow()

    const state = useVaultStore.getState()
    expect(state.isUnlocked).toBe(true)
    expect(state.failedUnlockAttempts).toBe(0)
    // The corrupted item was safely skipped
    expect(state.items).toHaveLength(0)
  })

  it('unlock succeeds when cached blobs contain corrupted non-JSON data', async () => {
    const masterPassword = 'correct-master-password-456'

    await useVaultStore.getState().initializeVault(masterPassword)
    const bucketId = useVaultStore.getState().bucketId!
    useVaultStore.getState().lock()

    // Write malformed non-JSON data to local storage
    localStorage.setItem(`mss:vault_blobs_${bucketId}`, '{not valid json!!!')

    await expect(useVaultStore.getState().unlock(masterPassword)).resolves.not.toThrow()
    expect(useVaultStore.getState().isUnlocked).toBe(true)
    expect(useVaultStore.getState().failedUnlockAttempts).toBe(0)
  })

  it('getPendingQueue handles corrupted JSON gracefully without throwing', () => {
    const bucketId = 'test-corrupt-pending-bucket'
    localStorage.setItem(`mss:vault_pending_${bucketId}`, 'corrupted [[ not json')

    const queue = getPendingQueue(bucketId)
    expect(queue).toEqual([])
  })

  it('rejects unlock with wrong password and does not open empty vault after initializeVault', async () => {
    const store = useVaultStore.getState()
    const initialized = await store.initializeVault('my-correct-master-password')
    expect(initialized).toBe(true)

    await store.saveItem({ service: 'RealService', username: 'realuser', password: 'realpassword' })
    expect(useVaultStore.getState().items).toHaveLength(1)

    // Lock the vault
    store.lock()
    expect(useVaultStore.getState().isUnlocked).toBe(false)
    expect(useVaultStore.getState().items).toHaveLength(0)

    // Attempting unlock with wrong password (e.g. 1 2 3) must be rejected and MUST NOT open empty vault!
    const wrongSuccess = await store.unlock('123')
    expect(wrongSuccess).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
    expect(useVaultStore.getState().items).toHaveLength(0)
    expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.wrongMasterPassword'))

    // Also misspellings must be rejected
    const typoSuccess = await store.unlock('my-correct-master-passwrd')
    expect(typoSuccess).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
    expect(useVaultStore.getState().items).toHaveLength(0)
    expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.wrongMasterPassword'))

    // Unlocking with the actual correct password must succeed and restore items
    const correctSuccess = await store.unlock('my-correct-master-password')
    expect(correctSuccess).toBe(true)
    expect(useVaultStore.getState().isUnlocked).toBe(true)
    expect(useVaultStore.getState().items).toHaveLength(1)
    expect(useVaultStore.getState().items[0].service).toBe('RealService')
  }, 30_000)

  it('rejects unlock when vault has not been initialized yet and does not create phantom vault', async () => {
    const store = useVaultStore.getState()
    expect(store.isInitialized).toBe(false)
    expect(localStorage.getItem('mss:vault_setup_done')).toBeNull()
    expect(localStorage.getItem('mss:vault_salt')).toBeNull()

    const success = await store.unlock('123')
    expect(success).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
    expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.notSetup'))

    // Crucial: unlock must NOT have created a salt or marked vault as set up
    expect(localStorage.getItem('mss:vault_setup_done')).toBeNull()
    expect(localStorage.getItem('mss:vault_salt')).toBeNull()
    expect(localStorage.getItem('mss:vault_canary')).toBeNull()
  })

  it('rejects wrong password on legacy canary and migrates on correct password', async () => {
    const { deriveVaultKeys, encryptVaultEntry } = await import('./vaultCrypto')
    const salt = new Uint8Array(32).fill(9)
    const saltHex = Array.from(salt).map((b) => b.toString(16).padStart(2, '0')).join('')
    localStorage.setItem('mss:vault_salt', saltHex)
    localStorage.setItem('mss:vault_setup_done', 'true')

    const { userKey, bucketId } = await deriveVaultKeys('legacy-correct-password', salt)
    const legacyCanary = await encryptVaultEntry(
      { canary: 'mss-vault-initialized-v1', createdAt: Date.now() },
      userKey,
      'vault-canary',
    )
    localStorage.setItem(`mss:vault_canary_${bucketId}`, legacyCanary)
    localStorage.setItem('mss:vault_server_bucket', bucketId)

    const store = useVaultStore.getState()

    // Wrong password must be rejected
    const wrongSuccess = await store.unlock('wrong-master-password')
    expect(wrongSuccess).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
    expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.wrongMasterPassword'))
    expect(localStorage.getItem('mss:vault_canary')).toBeNull()

    // Correct password must unlock and migrate canary
    const correctSuccess = await store.unlock('legacy-correct-password')
    expect(correctSuccess).toBe(true)
    expect(useVaultStore.getState().isUnlocked).toBe(true)
    expect(localStorage.getItem('mss:vault_canary')).toBe(legacyCanary)
  })

  it('rejects unlock when salt exists in localStorage but vault is not initialized', async () => {
    // Simulate leftover or pre-seeded salt without initialized vault
    localStorage.setItem('mss:vault_salt', 'aabbccddeeff00112233445566778899aabbccddeeff00112233445566778899')
    const store = useVaultStore.getState()
    expect(store.isInitialized).toBe(false)
    expect(localStorage.getItem('mss:vault_setup_done')).toBeNull()

    const success = await store.unlock('123')
    expect(success).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
    expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.notSetup'))
    expect(localStorage.getItem('mss:vault_setup_done')).toBeNull()
    expect(localStorage.getItem('mss:vault_canary')).toBeNull()
  })

  it('rejects wrong password on newly initialized vault with 0 items and keeps canary intact', async () => {
    const store = useVaultStore.getState()
    const initialized = await store.initializeVault('real-master-password-123')
    expect(initialized).toBe(true)
    expect(store.items).toHaveLength(0)

    const originalCanary = localStorage.getItem('mss:vault_canary')
    expect(originalCanary).not.toBeNull()

    store.lock()
    expect(useVaultStore.getState().isUnlocked).toBe(false)

    // Entering 123 when vault has 0 items must NOT unlock an empty vault
    const wrongSuccess = await store.unlock('123')
    expect(wrongSuccess).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
    expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.wrongMasterPassword'))
    expect(localStorage.getItem('mss:vault_canary')).toBe(originalCanary)
  })

  // „Master-Passwort vergessen?": bis 09/2026 ging das nur über die Datenbank.
  describe('Tresor zurücksetzen', () => {
    const tresorDaten = () => {
      localStorage.setItem('mss:vault_salt', 'ab'.repeat(32))
      localStorage.setItem('mss:vault_setup_done', 'true')
      localStorage.setItem('mss:vault_canary', 'sv-vault-v1:c')
      localStorage.setItem('mss:vault_canary_' + 'a'.repeat(64), 'sv-vault-v1:c')
      localStorage.setItem('mss:vault_server_bucket', 'a'.repeat(64))
      localStorage.setItem('mss:vault_blobs_' + 'a'.repeat(64), '[{"id":"x","ciphertext":"sv-vault-v1:x"}]')
      localStorage.setItem('mss:vault_pending_' + 'a'.repeat(64), '[{"id":"y","ciphertext":"sv-vault-v1:y"}]')
      localStorage.setItem('mss:vault_rev_' + 'a'.repeat(64), '7')
      localStorage.setItem('mss:vault_autolock_minutes', '5')
      useVaultStore.setState({ isInitialized: true })
    }

    it('fragt zuerst den Server und räumt danach die ganze lokale Kopie weg', async () => {
      tresorDaten()
      const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(JSON.stringify({ status: 'ok' }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
      )
      try {
        await useVaultStore.getState().resetVault({ password: 'konto-pw' }, 'delete')
        const aufruf = spy.mock.calls.find(([url]) => String(url).includes('/api/vault/reset'))
        expect(aufruf).toBeDefined()
        expect(JSON.parse(String(aufruf![1]?.body))).toEqual({ password: 'konto-pw', confirmation: 'delete' })

        const uebrig = Object.keys(localStorage).filter((k) => k.startsWith('mss:vault'))
        // Nur die Einstellungen bleiben; alles, was zum alten Tresor gehört, ist weg.
        const einstellungen = new Set(['mss:vault_autolock_minutes', 'mss:vault_lock_on_blur', 'mss:vault_bio_migrated_v2'])
        expect(uebrig.filter((k) => !einstellungen.has(k))).toEqual([])
        expect(uebrig).toContain('mss:vault_autolock_minutes')
        expect(useVaultStore.getState().isInitialized).toBe(false)
      } finally {
        spy.mockRestore()
      }
    })

    it('lässt die lokale Kopie stehen, wenn der Server ablehnt', async () => {
      tresorDaten()
      const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Bitte dein Passwort bestätigen.' }), {
          status: 403,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      try {
        await expect(useVaultStore.getState().resetVault({ password: 'falsch' }, 'delete')).rejects.toThrow()
        expect(localStorage.getItem('mss:vault_salt')).toBe('ab'.repeat(32))
        expect(localStorage.getItem('mss:vault_blobs_' + 'a'.repeat(64))).not.toBeNull()
        expect(useVaultStore.getState().isInitialized).toBe(true)
      } finally {
        spy.mockRestore()
      }
    })
  })

  // Der Zustand eines neuen Geräts für einen blinden Tresor: das Salz kommt
  // vom Server, der Bucket nicht (blinde Tresore hängen an keinem Konto), und
  // einen Canary gibt es hier noch nicht. Bis 09/2026 hieß das bei jeder
  // Eingabe „falsches Master-Passwort".
  describe('neues Gerät eines blinden Tresors', () => {
    const salzHex = '39'.repeat(32)
    beforeEach(() => {
      localStorage.setItem('mss:vault_salt', salzHex)
      localStorage.setItem('mss:vault_setup_done', 'true')
    })

    const pruefAufrufe = (spy: ReturnType<typeof vi.spyOn>) =>
      spy.mock.calls.filter(([url]) => String(url).includes('/api/vault/blind-check'))

    it('entsperrt mit dem richtigen Passwort, wenn der Server den Nachweis bestätigt', async () => {
      const { deriveVaultKeys } = await import('./vaultCrypto')
      const salz = Uint8Array.from(salzHex.match(/../g)!.map((h) => parseInt(h, 16)))
      const { bucketId, bucketAuthToken } = await deriveVaultKeys('richtiges-passwort', salz)
      const spy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
        if (String(url).includes('/api/vault/blind-check')) {
          const body = JSON.parse(String(init?.body))
          const passt = body.bucket_id === bucketId && body.auth_token === bucketAuthToken
          return { ok: passt, status: passt ? 200 : 401, json: async () => ({}) } as Response
        }
        return { ok: true, status: 200, json: async () => ({ server_revision: 0, entries: [] }) } as Response
      })
      try {
        expect(await useVaultStore.getState().unlock('richtiges-passwort')).toBe(true)
        expect(useVaultStore.getState().isUnlocked).toBe(true)
        expect(localStorage.getItem('mss:vault_server_bucket')).toBe(bucketId)
        const [[, init]] = pruefAufrufe(spy)
        expect(init?.credentials).toBe('omit')
        // Der hier angelegte Canary geht zum Server. `/blind-check` bestätigt
        // nur Buckets mit Eintrag, ein leer gebliebener Tresor hieße auf dem
        // nächsten Gerät sonst „falsches Passwort".
        await vi.waitFor(() => {
          const gesendet = spy.mock.calls
            .filter(([url]) => String(url).includes('/api/vault/blind-sync'))
            .flatMap(([, i]) => JSON.parse(String(i?.body)).mutations as { id: string }[])
          expect(gesendet.map((m) => m.id)).toContain('vault-canary')
        })
      } finally {
        spy.mockRestore()
      }
    })

    it('meldet ein falsches Passwort, wenn der Server den Nachweis ablehnt', async () => {
      const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
        ok: false,
        status: 401,
        json: async () => ({}),
      } as Response)
      try {
        expect(await useVaultStore.getState().unlock('falsches-passwort')).toBe(false)
        expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.wrongMasterPassword'))
        expect(useVaultStore.getState().isUnlocked).toBe(false)
        expect(localStorage.getItem('mss:vault_server_bucket')).toBeNull()
        expect(localStorage.getItem('mss:vault_canary')).toBeNull()
        // Geprüft wird ausschließlich über die Probe, nie über `/blind-sync`:
        // das legte für ein falsches Passwort einen leeren Bucket an.
        expect(spy.mock.calls.some(([url]) => String(url).includes('/api/vault/blind-sync'))).toBe(false)
      } finally {
        spy.mockRestore()
      }
    })

    it('nennt ein unerreichbares Panel nicht „falsches Passwort"', async () => {
      const spy = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'))
      try {
        expect(await useVaultStore.getState().unlock('richtiges-passwort')).toBe(false)
        expect(useVaultStore.getState().unlockError).toBe(i18n.t('mss.vault.errors.serverCheckFailed'))
      } finally {
        spy.mockRestore()
      }
    })
  })

  it('queues vault-canary in pendingQueue upon initializeVault for server sync', async () => {
    const store = useVaultStore.getState()
    const initialized = await store.initializeVault('sync-canary-password-999')
    expect(initialized).toBe(true)

    const bucketId = useVaultStore.getState().bucketId
    expect(bucketId).toBeTruthy()

    const { getPendingQueue } = await import('./vaultStore')
    const queue = getPendingQueue(bucketId!)
    expect(queue.some((entry) => entry.id === 'vault-canary')).toBe(true)
  })
})



describe('Abgleich, wenn das Netz zurückkommt', () => {
  const original = useVaultStore.getState().syncWithServer
  let sync: ReturnType<typeof vi.fn>

  const offen = (stand: Partial<ReturnType<typeof useVaultStore.getState>> = {}) =>
    useVaultStore.setState({
      isUnlocked: true,
      userKey: {} as CryptoKey,
      bucketId: 'b'.repeat(64),
      syncStatus: 'offline',
      lastSyncTime: null,
      syncWithServer: sync as unknown as () => Promise<void>,
      ...stand,
    })

  const sichtbar = () => {
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
    document.dispatchEvent(new Event('visibilitychange'))
  }

  beforeEach(() => {
    sync = vi.fn().mockResolvedValue(undefined)
  })

  afterEach(() => {
    useVaultStore.setState({ userKey: null, bucketId: null, isUnlocked: false, syncStatus: 'synced', syncWithServer: original })
  })

  it('gleicht einen offenen Tresor ab, sobald das Netz zurück ist', () => {
    offen()
    window.dispatchEvent(new Event('online'))
    expect(sync).toHaveBeenCalledTimes(1)
  })

  it('fasst einen gesperrten Tresor nicht an', () => {
    offen({ isUnlocked: false, userKey: null, bucketId: null })
    window.dispatchEvent(new Event('online'))
    expect(sync).not.toHaveBeenCalled()
  })

  it('versucht es nach einer Abweisung nicht von selbst', () => {
    offen({ syncStatus: 'error' })
    window.dispatchEvent(new Event('online'))
    expect(sync).not.toHaveBeenCalled()
  })

  it('holt nach, wenn das Netz während eines laufenden Abgleichs zurückkommt', () => {
    offen({ syncStatus: 'syncing' })
    window.dispatchEvent(new Event('online'))
    expect(sync).not.toHaveBeenCalled()
    // Der laufende scheitert noch am alten Netz.
    useVaultStore.setState({ syncStatus: 'offline' })
    expect(sync).toHaveBeenCalledTimes(1)
  })

  it('gleicht beim Zurückholen der App ab, aber nicht direkt nach einem Abgleich', () => {
    offen({ syncStatus: 'synced', lastSyncTime: Date.now() - 5_000 })
    sichtbar()
    expect(sync).not.toHaveBeenCalled()

    useVaultStore.setState({ lastSyncTime: Date.now() - 60_000 })
    sichtbar()
    expect(sync).toHaveBeenCalledTimes(1)

    useVaultStore.setState({ syncStatus: 'offline', lastSyncTime: Date.now() - 5_000 })
    sichtbar()
    expect(sync).toHaveBeenCalledTimes(2)
  })

  it('gleicht einen offline-Tresor bei msm:network-online automatisch ab', () => {
    offen({ syncStatus: 'offline' })
    window.dispatchEvent(new CustomEvent('msm:network-online'))
    expect(sync).toHaveBeenCalledTimes(1)
  })

  it('heilt syncStatus error bei msm:session-restored und gleicht sofort ab (außer bei zurückgesetztem Tresor)', () => {
    offen({ syncStatus: 'error', zurueckgesetzt: false })
    window.dispatchEvent(new CustomEvent('msm:session-restored'))
    expect(sync).toHaveBeenCalledTimes(1)
    expect(useVaultStore.getState().syncStatus).not.toBe('error')

    sync.mockClear()
    offen({ syncStatus: 'error', zurueckgesetzt: true })
    window.dispatchEvent(new CustomEvent('msm:session-restored'))
    expect(sync).not.toHaveBeenCalled()
  })

  it('gleicht einen offline-Tresor trotz navigator.onLine=false periodisch endlos weiter ab, bis er synced ist', async () => {
    vi.useFakeTimers()
    const origOnLine = navigator.onLine
    Object.defineProperty(navigator, 'onLine', { value: false, configurable: true })
    try {
      offen({ syncStatus: 'offline', zurueckgesetzt: false })
      for (let i = 0; i < 12; i++) {
        await vi.advanceTimersByTimeAsync(20_000)
      }
      expect(sync).toHaveBeenCalledTimes(12)

      useVaultStore.setState({ syncStatus: 'synced' })
      sync.mockClear()
      await vi.advanceTimersByTimeAsync(20_000)
      expect(sync).not.toHaveBeenCalled()
    } finally {
      Object.defineProperty(navigator, 'onLine', { value: origOnLine, configurable: true })
      vi.useRealTimers()
    }
  })

  it('wartet bei parallelem syncWithServer-Aufruf auf das laufende Promise statt leer zurückzukehren (Single-Flight)', async () => {
    let resolveSync!: (v: Response) => void
    const okBody = JSON.stringify({ server_revision: 1, entries: [], conflicts: [], has_more: false })
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveSync = resolve
          }),
      )
      .mockImplementation(async () => {
        return new Response(okBody, { status: 200, headers: { 'Content-Type': 'application/json' } })
      })
    try {
      const { api } = await import('@/api/client')
      // Setzt einen ggf. aus vorigen Tests offenen client.ts-Offline-Merker zurück,
      // damit der 200-Response des Syncs nicht mitten im Sync msm:network-online auslöst.
      await api('/ping').catch(() => {})
      fetchSpy.mockClear()

      const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'])
      useVaultStore.setState({
        isUnlocked: true,
        userKey: key,
        bucketId: 'b'.repeat(64),
        bucketAuthToken: null,
        syncStatus: 'offline',
        zurueckgesetzt: false,
        items: [],
        serverRevision: 0,
        syncWithServer: original,
      })

      const erstes = useVaultStore.getState().syncWithServer()
      const zweites = useVaultStore.getState().syncWithServer()
      expect(fetchSpy).toHaveBeenCalledTimes(1)

      let zweitesFertig = false
      void zweites.then(() => {
        zweitesFertig = true
      })
      await Promise.resolve()
      expect(zweitesFertig).toBe(false)

      resolveSync(
        new Response(okBody, {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      await Promise.all([erstes, zweites])
      expect(zweitesFertig).toBe(true)
      expect(useVaultStore.getState().syncStatus).toBe('synced')
    } finally {
      fetchSpy.mockRestore()
    }
  })
})

describe('Hinweis per E-Mail', () => {
  afterEach(async () => {
    vi.restoreAllMocks()
    await i18n.changeLanguage('de')
  })

  it('sagt in der App-Sprache, dass es nicht ging, nicht mit dem Text des Servers', async () => {
    // Bis 02.10.2026 ging der deutsche Text des Servers in den Toast, auch in der englischen App.
    await i18n.changeLanguage('en')
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Für dein Konto ist kein Passwort-Hinweis hinterlegt.' }), {
        status: 400,
        headers: { 'content-type': 'application/json' },
      }),
    )
    expect(await useVaultStore.getState().requestHintEmail()).toEqual({ ok: false, message: 'The hint could not be sent.' })
  })

  it('meldet die Wartezeit nicht ein zweites Mal', async () => {
    // `api` zeigt bei 429 schon „zu viele Anfragen“; bis 02.10.2026 kam derselbe Toast doppelt.
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status: 429 }))
    expect(await useVaultStore.getState().requestHintEmail()).toEqual({ ok: false, message: '' })
  })
})

describe('Smartcard Wallet Transfer Canary-Pruefung', () => {
  beforeEach(() => {
    localStorage.clear()
    useVaultStore.setState({
      isInitialized: false,
      isUnlocked: false,
      kdfVersion: 1,
      lockedUntilMs: 0,
      failedUnlockAttempts: 0,
      userKey: null,
      bucketId: null,
      vaultCanary: null,
    })
  })

  it('weist ungueltigen Canary bei unlockWithTransferredKey auf Neugeraeten ohne localStorage-Canary ab', async () => {
    localStorage.clear()
    const store = useVaultStore.getState()
    // Server hat einen Canary hinterlegt (z. B. via /api/vault/salt)
    useVaultStore.setState({ vaultCanary: 'sv-vault-v2:fremder-oder-manipulierter-canary' })

    const dummyKeyBase64 = btoa(String.fromCharCode(...new Uint8Array(32).fill(7)))
    const bucketId = 'a'.repeat(64)
    const bucketAuthToken = 'b'.repeat(64)

    const ok = await store.unlockWithTransferredKey({
      keyBase64: dummyKeyBase64,
      bucketId,
      bucketAuthToken,
    })

    // Der Canary laesst sich mit diesem Schluessel nicht entschluesseln.
    // Auf Neugeraeten MUSS der Canary geprueft werden und darf nicht einfach uebersprungen werden!
    expect(ok).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
  })

  it('weist falschen Master-Key bei deriveWalletUnlockPayload auf Neugeraeten ohne lokalen Canary ab, wenn vaultCanary gesetzt ist', async () => {
    localStorage.clear()
    const { deriveVaultKeys, encryptVaultEntry } = await import('./vaultCrypto')
    const salt = new Uint8Array(32).fill(3)
    const saltHex = Array.from(salt).map((b) => b.toString(16).padStart(2, '0')).join('')
    localStorage.setItem('mss:vault_salt', saltHex)

    const { userKey, bucketId } = await deriveVaultKeys('richtiges-passwort-123', salt)
    const realCanary = await encryptVaultEntry(
      { canary: 'mss-vault-initialized-v1', createdAt: Date.now() },
      userKey,
      'vault-canary',
    )

    // Auf dem Neugeraet ist localStorage leer (kein Canary), aber der Store kennt vaultCanary vom Server
    useVaultStore.setState({ vaultCanary: realCanary, bucketId })

    const store = useVaultStore.getState()
    // Falsches Passwort: MUSS abgelehnt werden
    await expect(store.deriveWalletUnlockPayload('falsches-passwort-456')).rejects.toThrow()
    expect(localStorage.getItem('mss:vault_canary')).toBeNull()

    // Richtiges Passwort: MUSS erfolgreich abgeleitet werden und Canary cachen
    const payload = await store.deriveWalletUnlockPayload('richtiges-passwort-123')
    expect(payload).not.toBeNull()
    expect(payload?.keyBase64).toBeDefined()
    expect(localStorage.getItem('mss:vault_canary')).toBe(realCanary)
  })
})

describe('Sitzungsepoche beim Entsperren', () => {
  it('verwirft ein laufendes Entsperren, wenn währenddessen lock() gerufen wird', async () => {
    localStorage.clear()
    let loeseFetch!: (val: Response) => void
    vi.spyOn(globalThis, 'fetch').mockImplementation(
      () => new Promise<Response>((r) => { loeseFetch = r }),
    )
    useVaultStore.setState({ isInitialized: true, isUnlocked: false })

    const lauf = useVaultStore.getState().unlock('beliebiges-pw')
    await Promise.resolve()
    useVaultStore.getState().lock()
    loeseFetch(new Response(JSON.stringify({ kdf_salt: '00'.repeat(32), bucket_id: null, has_vault: false }), { status: 200 }))

    expect(await lauf).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
  })

  it('bricht rotatePassword ab ohne userKey oder localStorage zu setzen, wenn währenddessen lock() gerufen wird', async () => {
    localStorage.clear()
    const { deriveVaultKeys } = await import('./vaultCrypto')
    const salt = new Uint8Array(32).fill(5)
    const saltHex = Array.from(salt).map((b) => b.toString(16).padStart(2, '0')).join('')
    const { userKey, bucketId } = await deriveVaultKeys('altes-pw-1234', salt, 1)
    localStorage.setItem('mss:vault_salt', saltHex)
    localStorage.setItem('mss:vault_server_bucket', bucketId)

    let loeseStatus!: (val: Response) => void
    vi.spyOn(globalThis, 'fetch').mockImplementation(
      () => new Promise<Response>((r) => { loeseStatus = r }),
    )
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      userKey,
      bucketId,
      kdfVersion: 1,
      items: [],
    })

    const lauf = useVaultStore.getState().rotatePassword('altes-pw-1234', 'neues-pw-123456')
    await vi.waitFor(() => expect(loeseStatus).toBeTypeOf('function'))
    useVaultStore.getState().lock()
    loeseStatus(new Response(JSON.stringify({ rotation_state: null }), { status: 200 }))

    expect(await lauf).toBe(false)
    expect(useVaultStore.getState().isUnlocked).toBe(false)
    expect(useVaultStore.getState().userKey).toBeNull()
    expect(localStorage.getItem('mss:vault_salt')).toBe(saltHex)
  })

  it('entfernt mss:vault_kdf_version bei has_vault=false und verwirft verspätete fetchVaultSalt-Antworten nach lock()', async () => {
    localStorage.clear()
    localStorage.setItem('mss:vault_kdf_version', '2')
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ kdf_salt: null, kdf_version: 1, bucket_id: null, has_vault: false }), { status: 200 }),
    )
    await useVaultStore.getState().fetchVaultSalt()
    expect(localStorage.getItem('mss:vault_kdf_version')).toBeNull()

    let loeseFetch!: (val: Response) => void
    vi.spyOn(globalThis, 'fetch').mockImplementationOnce(
      () => new Promise<Response>((r) => { loeseFetch = r }),
    )
    const lauf = useVaultStore.getState().fetchVaultSalt()
    await vi.waitFor(() => expect(loeseFetch).toBeTypeOf('function'))
    useVaultStore.getState().lock()
    loeseFetch(
      new Response(
        JSON.stringify({
          kdf_salt: 'aa'.repeat(32),
          kdf_version: 2,
          bucket_id: 'bb'.repeat(32),
          has_vault: true,
        }),
        { status: 200 },
      ),
    )

    expect(await lauf).toBeNull()
    expect(useVaultStore.getState().isInitialized).toBe(false)
    expect(localStorage.getItem('mss:vault_kdf_version')).toBeNull()
    expect(localStorage.getItem('mss:vault_server_bucket')).toBeNull()
  })

  it('bricht authorizeDevice ab ohne isDeviceAuthorized zu setzen, wenn währenddessen lock() gerufen wird', async () => {
    localStorage.clear()
    let loeseFetch!: (val: Response) => void
    vi.spyOn(globalThis, 'fetch').mockImplementation(
      () => new Promise<Response>((r) => { loeseFetch = r }),
    )
    useVaultStore.setState({ isInitialized: true, isDeviceAuthorized: false })

    const lauf = useVaultStore.getState().authorizeDevice('beliebiges-pw')
    await vi.waitFor(() => expect(loeseFetch).toBeTypeOf('function'))
    useVaultStore.getState().lock()
    loeseFetch(
      new Response(
        JSON.stringify({ kdf_salt: '00'.repeat(32), kdf_version: 1, bucket_id: '11'.repeat(32), has_vault: true }),
        { status: 200 },
      ),
    )

    expect(await lauf).toBe(false)
    expect(useVaultStore.getState().isDeviceAuthorized).toBe(false)
    expect(localStorage.getItem('mss:vault_device_authorized')).toBeNull()
  })

  it('trennt zwei überlappende unlock-Aufrufe per eigener Epoche, sodass alter Fehlschlag den neueren nicht überschreibt', async () => {
    localStorage.clear()
    const salt = new Uint8Array(32).fill(9)
    const saltHex = Array.from(salt).map((b) => b.toString(16).padStart(2, '0')).join('')
    localStorage.setItem('mss:vault_salt', saltHex)
    let loeseAltFetch!: (val: Response) => void
    let loeseNeuFetch!: (val: Response) => void
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
      .mockImplementationOnce(() => new Promise<Response>((r) => { loeseAltFetch = r }))
      .mockImplementationOnce(() => new Promise<Response>((r) => { loeseNeuFetch = r }))
    useVaultStore.setState({ isInitialized: true, isUnlocked: false, isUnlocking: false, unlockError: null, kdfVersion: 1 })

    try {
      const altLauf = useVaultStore.getState().unlock('pw-1')
      await vi.waitFor(() => expect(loeseAltFetch).toBeTypeOf('function'))
      const neuLauf = useVaultStore.getState().unlock('pw-2')
      await vi.waitFor(() => expect(loeseNeuFetch).toBeTypeOf('function'))

      loeseAltFetch(new Response(JSON.stringify({ detail: 'kaputt' }), { status: 500 }))
      expect(await altLauf).toBe(false)
      expect(useVaultStore.getState().isUnlocking).toBe(true)
      expect(useVaultStore.getState().unlockError).toBeNull()

      loeseNeuFetch(new Response(JSON.stringify({ detail: 'nicht gefunden' }), { status: 401 }))
      expect(await neuLauf).toBe(false)
      expect(useVaultStore.getState().isUnlocking).toBe(false)
    } finally {
      fetchSpy.mockRestore()
    }
  })

  it('bereinigt veralteten VAULT_CANARY_KEY bei rollbackRotation + fetchVaultSalt, sodass altes Passwort wieder entsperrt', async () => {
    const { deriveVaultKeys, encryptVaultEntry } = await import('./vaultCrypto')
    const { setzeAngemeldetesKonto } = await import('@/lib/angemeldetesKonto')
    setzeAngemeldetesKonto(21)

    const altSalt = new Uint8Array(32).fill(4)
    const altSaltHex = Array.from(altSalt).map((b) => b.toString(16).padStart(2, '0')).join('')
    const altKeys = await deriveVaultKeys('altes-master-pw-1234', altSalt, 1)
    const altCanary = await encryptVaultEntry({ canary: 'mss-vault-initialized-v1', createdAt: 1 }, altKeys.userKey, 'vault-canary')

    const neuSalt = new Uint8Array(32).fill(5)
    const neuKeys = await deriveVaultKeys('neues-master-pw-5678', neuSalt, 2)
    const neuCanary = await encryptVaultEntry({ canary: 'mss-vault-initialized-v1', createdAt: 2 }, neuKeys.userKey, 'vault-canary')

    localStorage.setItem('mss:vault_server_bucket', neuKeys.bucketId)
    localStorage.setItem('mss:vault_canary', neuCanary)
    localStorage.setItem(`mss:vault_canary_${neuKeys.bucketId}`, neuCanary)
    localStorage.setItem('mss:vault_kdf_version', '2')
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      userKey: neuKeys.userKey,
      bucketId: neuKeys.bucketId,
      kdfVersion: 2,
      rotationState: 'committed',
    })

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const u = String(url)
      if (u.includes('/api/vault/rotation/rollback')) {
        return new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
      }
      if (u.includes('/api/vault/salt')) {
        return new Response(
          JSON.stringify({
            kdf_salt: altSaltHex,
            kdf_version: 1,
            bucket_id: altKeys.bucketId,
            has_vault: true,
            vault_canary: altCanary,
          }),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify({ server_revision: 0, entries: [], has_more: false }), { status: 200 })
    })

    try {
      expect(await useVaultStore.getState().rollbackRotation({ password: 'konto-pw' })).toBe(true)
      expect(localStorage.getItem('mss:vault_canary')).toBe(altCanary)
      expect(localStorage.getItem(`mss:vault_canary_${neuKeys.bucketId}`)).toBeNull()
      expect(useVaultStore.getState().kdfVersion).toBe(1)

      expect(await useVaultStore.getState().unlock('altes-master-pw-1234')).toBe(true)
      expect(useVaultStore.getState().isUnlocked).toBe(true)
    } finally {
      fetchSpy.mockRestore()
    }
  })

  it('sendet bei rotatePassword keinen /rotation/abort-Aufruf nach Kontowechsel', async () => {
    const { deriveVaultKeys } = await import('./vaultCrypto')
    const { setzeAngemeldetesKonto } = await import('@/lib/angemeldetesKonto')
    setzeAngemeldetesKonto(31)

    const altSalt = new Uint8Array(32).fill(6)
    const altSaltHex = Array.from(altSalt).map((b) => b.toString(16).padStart(2, '0')).join('')
    const altKeys = await deriveVaultKeys('altes-master-pw-1234', altSalt, 1)
    localStorage.setItem('mss:vault_salt', altSaltHex)
    localStorage.setItem('mss:vault_server_bucket', altKeys.bucketId)
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      userKey: altKeys.userKey,
      bucketId: altKeys.bucketId,
      kdfVersion: 1,
      items: [{ id: 'i1', service: 'Mail', username: 'u', password: 'p', revision: 1, createdAt: 1, updatedAt: 1 } as any],
    })

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const u = String(url)
      if (u.includes('/api/vault/salt')) {
        return new Response(JSON.stringify({ rotation_state: null }), { status: 200 })
      }
      if (u.includes('/api/vault/rotation/prepare')) {
        return new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
      }
      if (u.includes('/api/vault/sync')) {
        setzeAngemeldetesKonto(32)
        return new Response(JSON.stringify({ server_revision: 1, entries: [] }), { status: 200 })
      }
      return new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
    })

    try {
      expect(await useVaultStore.getState().rotatePassword('altes-master-pw-1234', 'neues-master-pw-5678')).toBe(false)
      expect(fetchSpy.mock.calls.some(([url]) => String(url).includes('/api/vault/rotation/abort'))).toBe(false)
    } finally {
      fetchSpy.mockRestore()
    }
  })

  it('entfernt Biometrie bei rollbackRotation und ignoriert Antwort nach Kontowechsel', async () => {
    const { setzeAngemeldetesKonto } = await import('@/lib/angemeldetesKonto')
    const tauri = await import('../tauri')
    setzeAngemeldetesKonto(41)
    localStorage.setItem('mss:vault_biometrics_enabled', 'true')
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      isBiometricsEnabled: true,
      bucketId: 'b'.repeat(64),
      rotationState: 'committed',
    })

    const loeschSpy = vi.spyOn(tauri, 'biometrieLoeschen').mockResolvedValue(undefined)
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const u = String(url)
      if (u.includes('/api/vault/rotation/rollback')) {
        return new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
      }
      if (u.includes('/api/vault/salt')) {
        return new Response(JSON.stringify({ kdf_salt: null, has_vault: false }), { status: 200 })
      }
      return new Response('{}', { status: 200 })
    })

    try {
      expect(await useVaultStore.getState().rollbackRotation({ password: 'pw' })).toBe(true)
      expect(loeschSpy).toHaveBeenCalled()
      expect(localStorage.getItem('mss:vault_biometrics_enabled')).toBe('false')
      expect(useVaultStore.getState().isBiometricsEnabled).toBe(false)

      // Kontowechsel während rollbackRotation: darf neues Konto nicht sperren
      useVaultStore.setState({ isUnlocked: true })
      fetchSpy.mockImplementationOnce(async () => {
        setzeAngemeldetesKonto(42)
        return new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
      })
      expect(await useVaultStore.getState().rollbackRotation({ password: 'pw' })).toBe(false)
      expect(useVaultStore.getState().isUnlocked).toBe(true)
    } finally {
      loeschSpy.mockRestore()
      fetchSpy.mockRestore()
    }
  })

  it('löscht lokale Salt-, Bucket- und KDF-Kennungen bei rollbackRotation vor fetchVaultSalt', async () => {
    const { setzeAngemeldetesKonto } = await import('@/lib/angemeldetesKonto')
    setzeAngemeldetesKonto(43)
    localStorage.setItem('mss:vault_salt', 'altes-salt')
    localStorage.setItem('mss:vault_server_bucket', 'b'.repeat(64))
    localStorage.setItem('mss:vault_kdf_version', '2')
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      bucketId: 'b'.repeat(64),
      kdfVersion: 2,
      rotationState: 'committed',
    })

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      if (String(url).includes('/api/vault/rotation/rollback')) {
        return new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
      }
      throw new Error('offline')
    })

    try {
      expect(await useVaultStore.getState().rollbackRotation({ password: 'pw' })).toBe(true)
      expect(localStorage.getItem('mss:vault_salt')).toBeNull()
      expect(localStorage.getItem('mss:vault_server_bucket')).toBeNull()
      expect(localStorage.getItem('mss:vault_kdf_version')).toBeNull()
      expect(useVaultStore.getState().kdfVersion).toBe(1)
    } finally {
      fetchSpy.mockRestore()
    }
  })

  it('übernimmt kdfVersion bei unlockWithTransferredKey und synchronisiert Salt/KDF-Profil vom Server', async () => {
    const { setzeAngemeldetesKonto } = await import('@/lib/angemeldetesKonto')
    const { importVaultTransferKey, bytesToBase64 } = await import('./vaultCrypto')
    void importVaultTransferKey
    setzeAngemeldetesKonto(44)

    const keyBytes = new Uint8Array(32).fill(0x21)
    const keyBase64 = bytesToBase64(keyBytes)
    const bucketId = 'c'.repeat(64)

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const u = String(url)
      if (u.includes('/api/vault/salt')) {
        return new Response(
          JSON.stringify({
            kdf_salt: 'server-salt-b64-1234',
            kdf_version: 2,
            bucket_id: bucketId,
            has_vault: true,
          }),
          { status: 200 },
        )
      }
      if (u.includes('/api/vault/sync')) {
        return new Response(JSON.stringify({ server_revision: 0, entries: [] }), { status: 200 })
      }
      return new Response('{}', { status: 200 })
    })

    try {
      const ok = await useVaultStore.getState().unlockWithTransferredKey({
        keyBase64,
        bucketId,
        bucketAuthToken: 'd'.repeat(64),
        kdfVersion: 2,
      })
      expect(ok).toBe(true)
      expect(useVaultStore.getState().kdfVersion).toBe(2)
      expect(localStorage.getItem('mss:vault_kdf_version')).toBe('2')

      // Ohne kdfVersion im Payload greift fetchVaultSalt() nach und hebt auf 2 an.
      useVaultStore.setState({ kdfVersion: 1 })
      localStorage.removeItem('mss:vault_kdf_version')
      const okLegacy = await useVaultStore.getState().unlockWithTransferredKey({
        keyBase64,
        bucketId,
        bucketAuthToken: 'd'.repeat(64),
      })
      expect(okLegacy).toBe(true)
      await vi.waitFor(() => expect(useVaultStore.getState().kdfVersion).toBe(2))
      expect(localStorage.getItem('mss:vault_kdf_version')).toBe('2')
    } finally {
      fetchSpy.mockRestore()
    }
  })

  it('bricht enableBiometrics und deriveWalletUnlockPayload bei Lock/Kontowechsel ab ohne Zustand zu überschreiben', async () => {
    const { setzeAngemeldetesKonto } = await import('@/lib/angemeldetesKonto')
    const { deriveVaultKeys, encryptVaultEntry, bytesToBase64 } = await import('./vaultCrypto')
    const salt = new Uint8Array(32).fill(0x55)
    localStorage.setItem('mss:vault_salt', bytesToBase64(salt))
    const derived = await deriveVaultKeys('starkes-master-pw-1', salt, 1)
    const canary = await encryptVaultEntry({ canary: 'ok' }, derived.userKey, 'vault-canary')
    localStorage.setItem('mss:vault_server_bucket', derived.bucketId)
    localStorage.setItem('mss:vault_canary', canary)

    localStorage.setItem('mss:vault_konto', '45')
    setzeAngemeldetesKonto(45)
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      isBiometricsEnabled: false,
      bucketId: derived.bucketId,
      userKey: derived.userKey,
      kdfVersion: 1,
    })

    // 1. Lock während enableBiometrics -> kein Eintrag in localStorage / Biometrie
    const speichernSpy = vi.mocked(biometrieSpeichern)
    speichernSpy.mockClear()
    const bioMod = vi.mocked(verifiziereBiometrie)
    bioMod.mockImplementationOnce(async () => {
      useVaultStore.getState().lock()
      return true
    })
    expect(await useVaultStore.getState().enableBiometrics('starkes-master-pw-1')).toBe(false)
    expect(speichernSpy).not.toHaveBeenCalled()
    expect(localStorage.getItem('mss:vault_biometrics_enabled')).toBeNull()

    // 2. Kontowechsel während deriveWalletUnlockPayload -> keine LocalStorage-Schreibvorgänge, kein Fehlversuchszähler
    localStorage.setItem('mss:vault_konto', '46')
    setzeAngemeldetesKonto(46)
    localStorage.setItem('mss:vault_salt', bytesToBase64(salt))
    localStorage.setItem('mss:vault_server_bucket', derived.bucketId)
    localStorage.setItem('mss:vault_canary', canary)
    useVaultStore.setState({ bucketId: derived.bucketId, failedUnlockAttempts: 0, kdfVersion: 1 })
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => {
      setzeAngemeldetesKonto(47)
      return new Response(JSON.stringify({ kdf_salt: bytesToBase64(salt), kdf_version: 1, bucket_id: derived.bucketId, has_vault: true }), { status: 200 })
    })
    localStorage.removeItem('mss:vault_salt')
    try {
      await expect(useVaultStore.getState().deriveWalletUnlockPayload('starkes-master-pw-1')).rejects.toThrow()
      expect(useVaultStore.getState().failedUnlockAttempts).toBe(0)
      expect(localStorage.getItem('mss:vault_device_authorized')).toBeNull()
    } finally {
      fetchSpy.mockRestore()
    }
  })

  it('friert isUnlocking nicht ein, wenn kennungenDesKontos bei ungesetztem VAULT_KONTO_KEY parallel zu unlock läuft', async () => {
    const { setzeAngemeldetesKonto } = await import('@/lib/angemeldetesKonto')
    const { deriveVaultKeys, encryptVaultEntry, bytesToBase64 } = await import('./vaultCrypto')
    const { kennungenDesKontos } = await import('./vaultStore')
    setzeAngemeldetesKonto(88)
    const salt = new Uint8Array(32).fill(0x44)
    const derived = await deriveVaultKeys('starkes-passwort-88', salt, 1)
    const canary = await encryptVaultEntry({ canary: 'ok' }, derived.userKey, 'vault-canary')
    localStorage.removeItem('mss:vault_konto')
    localStorage.setItem('mss:vault_salt', bytesToBase64(salt))
    localStorage.setItem('mss:vault_server_bucket', derived.bucketId)
    localStorage.setItem('mss:vault_canary', canary)
    localStorage.setItem('mss:vault_setup_done', 'true')
    useVaultStore.setState({ isInitialized: true, isUnlocked: false, isUnlocking: false })

    let ausgeloesst = false
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
      if (String(url).includes('/api/vault/salt')) {
        if (!ausgeloesst) {
          ausgeloesst = true
          await kennungenDesKontos(88)
        }
        return new Response(
          JSON.stringify({ kdf_salt: bytesToBase64(salt), kdf_version: 1, bucket_id: derived.bucketId, has_vault: true }),
          { status: 200 },
        )
      }
      if (String(url).includes('/api/vault/sync') && (!init?.method || init.method === 'GET')) {
        return new Response(JSON.stringify({ server_revision: 0, entries: [], has_more: false }), { status: 200 })
      }
      return new Response(JSON.stringify({ server_revision: 0, entries: [] }), { status: 200 })
    })

    try {
      const unlockLauf = useVaultStore.getState().unlock('starkes-passwort-88')
      await kennungenDesKontos(88)
      const ok = await unlockLauf
      expect(ok).toBe(true)
      expect(useVaultStore.getState().isUnlocked).toBe(true)
      expect(useVaultStore.getState().isUnlocking).toBe(false)
    } finally {
      fetchSpy.mockRestore()
    }
  }, 30_000)

  it('entsperrt Geraet B nach Passwort-Rotation auf Geraet A trotz veraltetem globalem VAULT_CANARY_KEY', async () => {
    const { setzeAngemeldetesKonto } = await import('@/lib/angemeldetesKonto')
    const { deriveVaultKeys, encryptVaultEntry, bytesToBase64 } = await import('./vaultCrypto')
    setzeAngemeldetesKonto(91)
    const oldSalt = new Uint8Array(32).fill(0x11)
    const newSalt = new Uint8Array(32).fill(0x22)
    const oldDerived = await deriveVaultKeys('altes-passwort-1', oldSalt, 2)
    const newDerived = await deriveVaultKeys('neues-passwort-2', newSalt, 2)
    const oldCanary = await encryptVaultEntry({ canary: 'old' }, oldDerived.userKey, 'vault-canary')
    const newCanary = await encryptVaultEntry({ canary: 'new' }, newDerived.userKey, 'vault-canary')

    // Geraet B hat lokal den alten globalen Canary (und alten Salt), Server meldet schon neuen Salt + Bucket.
    localStorage.setItem('mss:vault_salt', bytesToBase64(oldSalt))
    localStorage.setItem('mss:vault_server_bucket', oldDerived.bucketId)
    localStorage.setItem('mss:vault_canary', oldCanary)
    localStorage.setItem(`mss:vault_canary_${oldDerived.bucketId}`, oldCanary)
    localStorage.setItem('mss:vault_setup_done', 'true')
    useVaultStore.setState({ isInitialized: true, isUnlocked: false, isUnlocking: false, kdfVersion: 2 })

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
      if (String(url).includes('/api/vault/salt')) {
        return new Response(
          JSON.stringify({
            kdf_salt: bytesToBase64(newSalt),
            kdf_version: 2,
            bucket_id: newDerived.bucketId,
            has_vault: true,
          }),
          { status: 200 },
        )
      }
      if (String(url).includes('/api/vault/sync') && init?.method === 'POST') {
        return new Response(
          JSON.stringify({
            server_revision: 1,
            entries: [{ id: 'vault-canary', ciphertext: newCanary, revision: 1, is_deleted: false }],
            has_more: false,
          }),
          { status: 200 },
        )
      }
      return new Response(JSON.stringify({ server_revision: 1, entries: [] }), { status: 200 })
    })

    try {
      await useVaultStore.getState().fetchVaultSalt()
      expect(await useVaultStore.getState().unlock('neues-passwort-2')).toBe(true)
      expect(useVaultStore.getState().isUnlocked).toBe(true)
      expect(useVaultStore.getState().bucketId).toBe(newDerived.bucketId)
    } finally {
      fetchSpy.mockRestore()
    }
  }, 30_000)
})

