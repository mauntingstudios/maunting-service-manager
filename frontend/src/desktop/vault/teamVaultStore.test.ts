import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { teamsApi } from '@/api/teams'
import { SanitizedApiError } from '@/api/client'
import { setzeAngemeldetesKonto } from '@/lib/angemeldetesKonto'
import { erzeugeSignaturPaar, pruefe, signiere } from '@/services/absenderSignatur'
import { useTeamVaultStore } from './teamVaultStore'
import { useVaultStore } from './vaultStore'
import { ensureAccountKeys, kontoOeffentlichViele } from '@/services/accountKeys'
import { generateLocalE2eeKeyPair, encryptE2eeHybrid } from '@/services/e2eeCrypto'
import { bytesToBase64, encryptVaultEntry } from './vaultCrypto'
import { erzeugeTeamSchluessel, teamFingerprint, teamSchluesselAuspacken, teamSchluesselVerpacken } from './teamVaultKeys'
import { VAULT_TOMBSTONE_MARKER } from './vaultEintrag'

const sigState = vi.hoisted(() => ({
  pairs: new Map<number, { publicKeyJwk: string; privateKeyJwk: string }>(),
}))

vi.mock('@/api/teams', () => ({
  teamsApi: {
    get: vi.fn(),
    getVaultStatus: vi.fn(),
    setupVault: vi.fn(),
    uploadKeyslots: vi.fn(),
    getOwnKeyslot: vi.fn(),
    rotationPrepare: vi.fn(),
    rotationCommit: vi.fn(),
    rotationAbort: vi.fn(),
    rotationRollback: vi.fn(),
    resetVault: vi.fn(),
    syncVault: vi.fn(),
  },
}))

vi.mock('./vaultStore', () => ({
  useVaultStore: { getState: vi.fn() },
}))

vi.mock('@/services/accountKeys', () => ({
  ensureAccountKeys: vi.fn(),
  kontoOeffentlichViele: vi.fn(),
  signiereKonto: vi.fn(async (daten: string) => {
    const p = sigState.pairs.get(7)!
    return signiere(daten, p.privateKeyJwk)
  }),
  pruefeKonto: vi.fn(async (daten: string, sig: string, userId: number) => {
    const p = sigState.pairs.get(userId)
    if (!p) return false
    return pruefe(daten, sig, p.publicKeyJwk)
  }),
}))

const persoenlich = { isUnlocked: true, autoLockMinutes: 15, lockOnWindowBlur: false }

describe('teamVaultStore', () => {
  let besitzer: { publicKeyJwk: string; privateKeyJwk: string }
  let mitglied: { publicKeyJwk: string; privateKeyJwk: string }
  let besitzerSig: { publicKeyJwk: string; privateKeyJwk: string }
  let mitgliedSig: { publicKeyJwk: string; privateKeyJwk: string }

  beforeAll(async () => {
    besitzer = await generateLocalE2eeKeyPair()
    mitglied = await generateLocalE2eeKeyPair()
    besitzerSig = await erzeugeSignaturPaar()
    mitgliedSig = await erzeugeSignaturPaar()
    sigState.pairs.set(7, besitzerSig)
    sigState.pairs.set(9, mitgliedSig)
  })

  const mitglieder = [
    { user_id: 7, username: 'gruen', role: 'owner', can_access_vault: true },
    { user_id: 9, username: 'blau', role: 'member', can_access_vault: true },
  ]

  beforeEach(() => {
    localStorage.clear()
    setzeAngemeldetesKonto(7)
    vi.clearAllMocks()
    persoenlich.isUnlocked = true
    persoenlich.autoLockMinutes = 15
    vi.mocked(useVaultStore.getState).mockReturnValue(persoenlich as never)
    vi.mocked(ensureAccountKeys).mockResolvedValue({
      kontoPaar: { publicKeyJwk: besitzer.publicKeyJwk, privateKeyJwk: besitzer.privateKeyJwk },
      kontoSignaturPaar: besitzerSig,
    } as never)
    vi.mocked(teamsApi.get).mockResolvedValue({ owner_user_id: 7, members: mitglieder } as never)
    vi.mocked(kontoOeffentlichViele).mockResolvedValue(
      new Map([
        [7, { user_id: 7, public_key: besitzer.publicKeyJwk, signing_public_key: besitzerSig.publicKeyJwk }],
        [9, { user_id: 9, public_key: mitglied.publicKeyJwk, signing_public_key: mitgliedSig.publicKeyJwk }],
      ]) as never,
    )
    vi.mocked(teamsApi.uploadKeyslots).mockResolvedValue({ status: 'ok', count: 2 })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: 'sv-e2ee-hybrid-v1:setup' })
    useTeamVaultStore.setState({
      teamId: null,
      bucketId: null,
      keyVersion: null,
      fingerprint: null,
      isInitialized: false,
      isUnlocked: false,
      isUnlocking: false,
      needsRotation: false,
      needsSlot: false,
      isOwner: false,
      canAccessVault: true,
      userKey: null,
      items: [],
      serverRevision: 0,
      syncStatus: 'idle',
      error: null,
      rotationState: null,
      pendingBucketId: null,
      lastActivityTime: Date.now(),
    })
  })

  it('lädt den Status eines nicht eingerichteten Team-Tresors', async () => {
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: false,
      bucket_id: null,
      key_version: null,
      needs_rotation: false,
      is_owner: true,
    })

    const status = await useTeamVaultStore.getState().loadStatus(42)

    expect(status?.is_setup).toBe(false)
    const state = useTeamVaultStore.getState()
    expect(state.teamId).toBe(42)
    expect(state.isInitialized).toBe(false)
    expect(state.isOwner).toBe(true)
    expect(state.keyVersion).toBeNull()
  })

  it('verweigert Setup und Unlock bei gesperrtem Privattresor (Karte steckt nicht)', async () => {
    persoenlich.isUnlocked = false

    expect(await useTeamVaultStore.getState().setup(42)).toBe(false)
    expect(teamsApi.setupVault).not.toHaveBeenCalled()
    expect(useTeamVaultStore.getState().error).toMatch(/persönlichen Tresor/)

    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(teamsApi.getOwnKeyslot).not.toHaveBeenCalled()
  })

  it('richtet ein und verpackt den Schlüssel pro Mitglied (echter Roundtrip)', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })

    const ok = await useTeamVaultStore.getState().setup(42)

    expect(ok).toBe(true)
    const state = useTeamVaultStore.getState()
    expect(state.isInitialized).toBe(true)
    expect(state.isUnlocked).toBe(true)
    expect(state.keyVersion).toBe(1)
    expect(state.userKey).not.toBeNull()
    expect(teamsApi.setupVault).toHaveBeenCalledWith(42, { bucket_id: state.bucketId })
    expect(teamsApi.uploadKeyslots).toHaveBeenCalledWith(
      42,
      expect.objectContaining({ key_version: 1, slots: expect.any(Array) }),
    )
    // Beide Hüllen öffnen sich mit dem jeweils eigenen Konto-Schlüssel zum selben Tresor.
    const hochgeladen = vi.mocked(teamsApi.uploadKeyslots).mock.calls[0][1].slots
    expect(hochgeladen).toHaveLength(2)
    for (const [slot, paar, userId] of [
      [hochgeladen.find((s) => s.user_id === 7)!, besitzer, 7],
      [hochgeladen.find((s) => s.user_id === 9)!, mitglied, 9],
    ] as const) {
      const geoeffnet = await teamSchluesselAuspacken(
        slot.wrapped_dek,
        paar.privateKeyJwk,
        { teamId: 42, bucketId: state.bucketId!, keyVersion: 1, recipientUserId: userId, issuerUserId: 7 },
        async (d, s, uid) => {
          const p = sigState.pairs.get(uid)
          return p ? pruefe(d, s, p.publicKeyJwk) : false
        },
      )
      expect(geoeffnet.bucketId).toBe(state.bucketId)
      expect(geoeffnet.huelleVersion).toBe(2)
    }
    expect(state.fingerprint).toBe(await teamFingerprint(42, state.bucketId!))
  })

  it('öffnet per eigener Hülle und meldet needsSlot ohne Freischaltung', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const huelle = vi.mocked(teamsApi.uploadKeyslots).mock.calls[0][1].slots.find((s) => s.user_id === 7)!
    const bucketId = useTeamVaultStore.getState().bucketId
    useTeamVaultStore.getState().lock()
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 0, entries: [], has_more: false })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelle.wrapped_dek })

    expect(await useTeamVaultStore.getState().unlock(42)).toBe(true)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)
    expect(useTeamVaultStore.getState().needsSlot).toBe(false)

    // Ohne Hülle (404 des Servers) wartet das Mitglied auf den Gründer.
    useTeamVaultStore.getState().lock()
    vi.mocked(teamsApi.getOwnKeyslot).mockRejectedValue(new SanitizedApiError('nichts', { status: 404 }))
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().needsSlot).toBe(true)

    // Andere Fehler (Netz, Server) sind keine fehlende Freischaltung.
    vi.mocked(teamsApi.getOwnKeyslot).mockRejectedValue(new SanitizedApiError('kaputt', { status: 500 }))
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().needsSlot).toBe(false)
    expect(useTeamVaultStore.getState().error).toBeTruthy()
  })

  it('bricht das Setup ab, wenn die eigene Hülle danach fehlt', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.getOwnKeyslot).mockRejectedValue(new SanitizedApiError('nichts', { status: 404 }))

    expect(await useTeamVaultStore.getState().setup(42)).toBe(false)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(false)
    expect(useTeamVaultStore.getState().error).toMatch(/unvollständig/)
  })

  it('weist eine Hülle ab, die nicht zu diesem Tresor gehört', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const bucketId = useTeamVaultStore.getState().bucketId
    // Hülle eines ANDEREN (frischen) Schlüssels, verpackt für den Besitzer.
    const { erzeugeTeamSchluessel } = await import('./teamVaultKeys')
    const fremd = await erzeugeTeamSchluessel()
    const fremdeHuelle = await teamSchluesselVerpacken(
      fremd.dek,
      besitzer.publicKeyJwk,
      { teamId: 42, bucketId: fremd.bucketId, keyVersion: 1, recipientUserId: 7, issuerUserId: 7 },
      async (d) => signiere(d, besitzerSig.privateKeyJwk),
    )
    useTeamVaultStore.getState().lock()
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: fremdeHuelle })

    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().error).toBeTruthy()
  })

  it('sperrt den Team-Tresor und leert sensible Daten', () => {
    useTeamVaultStore.setState({
      isUnlocked: true,
      userKey: {} as CryptoKey,
      items: [{ id: '1', service: 'Test', username: '', password: '', createdAt: 0, updatedAt: 0, revision: 1 }],
    })

    useTeamVaultStore.getState().lock()

    const state = useTeamVaultStore.getState()
    expect(state.isUnlocked).toBe(false)
    expect(state.userKey).toBeNull()
    expect(state.items).toEqual([])
  })

  it('folgt der Karte: Privattresor zu heißt Team-Tresor zu', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)

    persoenlich.isUnlocked = false
    useTeamVaultStore.getState().checkAutoLock()
    expect(useTeamVaultStore.getState().isUnlocked).toBe(false)
  })

  it('nutzt die zentrale Sperrfrist aus dem privaten Tresor', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    useTeamVaultStore.setState({ lastActivityTime: Date.now() - 20 * 60_000 })

    persoenlich.autoLockMinutes = 15
    useTeamVaultStore.getState().checkAutoLock()
    expect(useTeamVaultStore.getState().isUnlocked).toBe(false)
  })

  it('ignoriert eine Löschung ohne Tombstone-Beweis und einen Revisions-Rückschritt', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const key = useTeamVaultStore.getState().userKey!
    const lebendig = await encryptVaultEntry({ service: 'Mail', username: 'u', password: 'p' }, key, 'e1')
    useTeamVaultStore.setState({
      items: [{ id: 'e1', service: 'Mail', username: 'u', password: 'p', createdAt: 0, updatedAt: 0, revision: 5 }],
      serverRevision: 5,
    })

    // Server behauptet Löschung, Umschlag ist aber ein normaler Eintrag.
    vi.mocked(teamsApi.syncVault).mockResolvedValue({
      server_revision: 6,
      has_more: false,
      entries: [{ id: 'e1', ciphertext: lebendig, revision: 6, is_deleted: true, updated_at: '' }],
    })
    await useTeamVaultStore.getState().syncWithServer(42)
    expect(useTeamVaultStore.getState().items.map((i) => i.id)).toEqual(['e1'])

    // Ältere Revision darf den neueren Stand nicht ersetzen.
    const alt = await encryptVaultEntry({ service: 'Alt', username: '', password: '' }, key, 'e1')
    vi.mocked(teamsApi.syncVault).mockResolvedValue({
      server_revision: 6,
      has_more: false,
      entries: [{ id: 'e1', ciphertext: alt, revision: 3, is_deleted: false, updated_at: '' }],
    })
    await useTeamVaultStore.getState().syncWithServer(42)
    expect(useTeamVaultStore.getState().items[0].service).toBe('Mail')
  })

  it('befolgt eine Löschung mit Tombstone-Beweis im Umschlag', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const key = useTeamVaultStore.getState().userKey!
    const grab = await encryptVaultEntry({ [VAULT_TOMBSTONE_MARKER]: true, deletedAt: 1, updatedAt: 1 }, key, 'e1')
    useTeamVaultStore.setState({
      items: [{ id: 'e1', service: 'Mail', username: 'u', password: 'p', createdAt: 0, updatedAt: 0, revision: 5 }],
      serverRevision: 5,
    })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({
      server_revision: 6,
      has_more: false,
      entries: [{ id: 'e1', ciphertext: grab, revision: 6, is_deleted: true, updated_at: '' }],
    })
    await useTeamVaultStore.getState().syncWithServer(42)
    expect(useTeamVaultStore.getState().items).toEqual([])
  })

  it('legt ein Album an und ändert dessen Einträge', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 2, entries: [], has_more: false })

    await useTeamVaultStore.getState().setup(42)
    const albumId = await useTeamVaultStore.getState().albumAnlegen('Urlaub 2026', ['img-1', 'img-2'])

    const album = useTeamVaultStore.getState().items.find((i) => i.id === albumId)
    expect(album).toBeDefined()
    expect(album?.service).toBe('Urlaub 2026')
    expect(album?.category).toBe('album')
    expect(album?.album?.eintraege).toEqual(['img-1', 'img-2'])

    // Ändern: img-1 entfernen, img-3 hinzufügen
    await useTeamVaultStore.getState().albumAendern(albumId, { hinzu: ['img-3'], weg: ['img-1'] })

    const aktualisiert = useTeamVaultStore.getState().items.find((i) => i.id === albumId)
    expect(aktualisiert?.album?.eintraege).toEqual(['img-2', 'img-3'])
  })

  it('ändert Einträge atomar über aendern', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 2, entries: [], has_more: false })

    await useTeamVaultStore.getState().setup(42)
    const id = await useTeamVaultStore.getState().saveItem({ service: 'Vorher', username: 'user1' })

    await useTeamVaultStore.getState().aendern(id, (frisch) => ({
      service: `${frisch.service} Nachher`,
    }))

    const geaendert = useTeamVaultStore.getState().items.find((i) => i.id === id)
    expect(geaendert?.service).toBe('Vorher Nachher')
  })

  it('wirft einen Fehler und synchronisiert neu bei Konflikt auf einem Eintrag', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)

    // Bei saveItem meldet der Server einen Konflikt auf 'e1'
    vi.mocked(teamsApi.syncVault)
      .mockResolvedValueOnce({
        server_revision: 3,
        entries: [],
        has_more: false,
        conflicts: ['e1'],
      })
      .mockResolvedValueOnce({
        server_revision: 3,
        entries: [],
        has_more: false,
      })

    await expect(
      useTeamVaultStore.getState().saveItem({ id: 'e1', service: 'Test' }),
    ).rejects.toThrow('Konflikt: Eintrag wurde zwischenzeitlich geändert. Neueste Fassung wurde geladen.')

    // saveItem mit Konflikt(1) + automatisches syncWithServer(2)
    expect(teamsApi.syncVault).toHaveBeenCalledTimes(2)
  })

  it('erneuert Schlüssel und Hüllen mit frischem Kontonachweis', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const alterBucket = useTeamVaultStore.getState().bucketId
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: alterBucket,
      key_version: 1,
      needs_rotation: true,
      is_owner: true,
    })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 1, entries: [], has_more: false })
    vi.mocked(teamsApi.rotationAbort).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.rotationPrepare).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.rotationCommit).mockResolvedValue({ status: 'ok' })

    const ok = await useTeamVaultStore.getState().rotateVault(42, { password: 'owner-pw' })

    expect(ok).toBe(true)
    expect(teamsApi.rotationPrepare).toHaveBeenCalledWith(42, {
      bucket_id: expect.any(String),
      password: 'owner-pw',
    })
    expect(teamsApi.rotationCommit).toHaveBeenCalledWith(42, { password: 'owner-pw' })
    // Hüllen für Stand 2 liegen für beide Mitglieder vor dem Commit.
    const v2 = vi.mocked(teamsApi.uploadKeyslots).mock.calls.filter((c) => c[1].key_version === 2)
    expect(v2).toHaveLength(1)
    expect(v2[0][1].slots).toHaveLength(2)
    const state = useTeamVaultStore.getState()
    expect(state.keyVersion).toBe(2)
    expect(state.bucketId).not.toBe(alterBucket)
    expect(state.needsRotation).toBe(false)
    // Die neue Hülle des Mitglieds öffnet den neuen Tresor.
    const slotBlau = v2[0][1].slots.find((s) => s.user_id === 9)!
    const geoeffnet = await teamSchluesselAuspacken(
      slotBlau.wrapped_dek,
      mitglied.privateKeyJwk,
      { teamId: 42, bucketId: state.bucketId!, keyVersion: 2, recipientUserId: 9, issuerUserId: 7 },
      async (d, s, uid) => {
        const p = sigState.pairs.get(uid)
        return p ? pruefe(d, s, p.publicKeyJwk) : false
      },
    )
    expect(geoeffnet.bucketId).toBe(state.bucketId)
  })

  it('lehnt v1-Downgrade nach einmal gesehenem v2 sowie Bucket-Tausch am Trust-Anchor ab', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const bucketId = useTeamVaultStore.getState().bucketId!
    const { erzeugeTeamSchluessel } = await import('./teamVaultKeys')
    const rogue = await erzeugeTeamSchluessel()
    const v1Huelle = await teamSchluesselVerpacken(rogue.dek, besitzer.publicKeyJwk)
    useTeamVaultStore.getState().lock()

    // 1. Server versucht bei unverändertem keyVersion=1 einen anderen Bucket unterzuschieben -> Trust-Anchor blockt.
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: rogue.bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: v1Huelle })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().error).toMatch(/gemerkten Schlüsselstand/)

    // 2. Auch bei keyVersion=2 wird ein unsigniertes v1-Downgrade abgewiesen.
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: rogue.bucketId,
      key_version: 2,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 2, wrapped_dek: v1Huelle })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().error).toMatch(/Schlüsselhülle lässt sich nicht öffnen/)
  })

  it('übergibt beim Rollback den Kontonachweis und sperrt den Team-Tresor', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    vi.mocked(teamsApi.rotationRollback).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: useTeamVaultStore.getState().bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })

    const ok = await useTeamVaultStore.getState().rollbackRotation(42, { password: 'owner-pw' })
    expect(ok).toBe(true)
    expect(teamsApi.rotationRollback).toHaveBeenCalledWith(42, { password: 'owner-pw' })
    expect(useTeamVaultStore.getState().isUnlocked).toBe(false)
    expect(useTeamVaultStore.getState().fingerprint).toBeNull()
  })

  it('bricht ein laufendes Entsperren sauber ab, wenn zwischenzeitlich gesperrt wird', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const huelle = vi.mocked(teamsApi.uploadKeyslots).mock.calls[0][1].slots.find((s) => s.user_id === 7)!
    const bucketId = useTeamVaultStore.getState().bucketId!
    useTeamVaultStore.getState().lock()

    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    let aufloesen!: (v: { key_version: number; wrapped_dek: string }) => void
    vi.mocked(teamsApi.getOwnKeyslot).mockImplementation(
      () => new Promise((r) => {
        aufloesen = r
        useTeamVaultStore.getState().lock()
      }),
    )

    const lauf = useTeamVaultStore.getState().unlock(42)
    await vi.waitFor(() => expect(aufloesen).toBeTypeOf('function'))
    aufloesen({ key_version: 1, wrapped_dek: huelle.wrapped_dek })

    expect(await lauf).toBe(false)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(false)
  })

  it('schlägt fail-closed fehl wenn issuerUserId fehlt, weist Key-Version-Downgrade ab und pinnt Owner-Signaturschlüssel (TOFU)', async () => {
    const { erzeugeTeamSchluessel } = await import('./teamVaultKeys')
    const fremdSig = await erzeugeSignaturPaar()
    sigState.pairs.set(99, fremdSig)

    const k1 = await erzeugeTeamSchluessel()
    const k2 = await erzeugeTeamSchluessel()
    const angreiferHuelle = await teamSchluesselVerpacken(
      k1.dek,
      mitglied.publicKeyJwk,
      { teamId: 42, bucketId: k1.bucketId, keyVersion: 1, recipientUserId: 9, issuerUserId: 99 },
      async (d) => signiere(d, fremdSig.privateKeyJwk),
    )

    // Als Mitglied (user 9) ohne Trust-Anchor anmelden.
    setzeAngemeldetesKonto(9)
    vi.mocked(ensureAccountKeys).mockResolvedValue({
      kontoPaar: { publicKeyJwk: mitglied.publicKeyJwk, privateKeyJwk: mitglied.privateKeyJwk },
      kontoSignaturPaar: mitgliedSig,
    } as never)

    // 1. teamsApi.get schlägt beim ersten Unlock fehl -> issuerUserId unbekannt -> fail-closed (kein Pinning).
    vi.mocked(teamsApi.get).mockRejectedValueOnce(new Error('network down'))
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: k1.bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: false,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: angreiferHuelle })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(localStorage.getItem('mss:team_vault_anchor:konto:9:team:42')).toBeNull()

    // 2. status.key_version != slot.key_version wird abgewiesen.
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: k1.bucketId,
      key_version: 2,
      needs_rotation: false,
      is_owner: false,
      can_access_vault: true,
    })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().error).toMatch(/gemerkten Schlüsselstand/)

    // 3. Echter Owner (user 7) signiert v2 (keyVersion = 2) -> Erfolg & Signaturschlüssel wird gepinnt.
    const echteHuelleV2 = await teamSchluesselVerpacken(
      k2.dek,
      mitglied.publicKeyJwk,
      { teamId: 42, bucketId: k2.bucketId, keyVersion: 2, recipientUserId: 9, issuerUserId: 7 },
      async (d) => signiere(d, besitzerSig.privateKeyJwk),
    )
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: k2.bucketId,
      key_version: 2,
      needs_rotation: false,
      is_owner: false,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 2, wrapped_dek: echteHuelleV2 })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 0, entries: [], has_more: false })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(true)

    const anker = JSON.parse(localStorage.getItem('mss:team_vault_anchor:konto:9:team:42')!)
    expect(anker.ownerSigningPublicKey).toBe(besitzerSig.publicKeyJwk)
    useTeamVaultStore.getState().lock()

    // 4. Key-Version-Downgrade (2 -> 1 mit altem gültigen v1-Slot) wird abgewiesen.
    const echteHuelleV1 = await teamSchluesselVerpacken(
      k1.dek,
      mitglied.publicKeyJwk,
      { teamId: 42, bucketId: k1.bucketId, keyVersion: 1, recipientUserId: 9, issuerUserId: 7 },
      async (d) => signiere(d, besitzerSig.privateKeyJwk),
    )
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: k1.bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: false,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: echteHuelleV1 })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().error).toMatch(/gemerkten Schlüsselstand/)

    // 5. TOFU-Pinning: Server tauscht im Verzeichnis Owner-Public-Key aus und liefert v3 mit fremdem Signaturschlüssel -> abgelehnt!
    const k3 = await erzeugeTeamSchluessel()
    vi.mocked(kontoOeffentlichViele).mockResolvedValue(
      new Map([
        [7, { user_id: 7, public_key: besitzer.publicKeyJwk, signing_public_key: fremdSig.publicKeyJwk }],
      ]) as never,
    )
    sigState.pairs.set(7, fremdSig)
    const gefaelschteHuelleV3 = await teamSchluesselVerpacken(
      k3.dek,
      mitglied.publicKeyJwk,
      { teamId: 42, bucketId: k3.bucketId, keyVersion: 3, recipientUserId: 9, issuerUserId: 7 },
      async (d) => signiere(d, fremdSig.privateKeyJwk),
    )
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: k3.bucketId,
      key_version: 3,
      needs_rotation: false,
      is_owner: false,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 3, wrapped_dek: gefaelschteHuelleV3 })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().error).toMatch(/Signatur/)

    // Cleanup sigState
    sigState.pairs.set(7, besitzerSig)
    sigState.pairs.delete(99)
  })

  it('verhindert das Signieren von Team-Keyslots, wenn das angemeldete Konto nicht der Team-Gründer ist', async () => {
    const { erzeugeTeamSchluessel } = await import('./teamVaultKeys')
    const { dek } = await erzeugeTeamSchluessel()
    try {
      setzeAngemeldetesKonto(1) // z. B. Panel-Owner, aber Team-Owner ist user 7
      await expect(useTeamVaultStore.getState().huellenHinterlegen(42, dek, 1)).rejects.toThrow(
        /Nur der Team-Gründer/,
      )
      expect(teamsApi.uploadKeyslots).not.toHaveBeenCalled()
    } finally {
      dek.fill(0)
    }
  })

  it('überschreibt beim Abbruch einer alten Epoche nicht isUnlocking eines neueren Unlocks', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const huelle = vi.mocked(teamsApi.uploadKeyslots).mock.calls[0][1].slots.find((s) => s.user_id === 7)!
    const bucketId = useTeamVaultStore.getState().bucketId!
    useTeamVaultStore.getState().lock()

    let loeseAltStatus!: (v: any) => void
    let loeseNeuStatus!: (v: any) => void
    vi.mocked(teamsApi.getVaultStatus)
      .mockImplementationOnce(() => new Promise((r) => { loeseAltStatus = r }))
      .mockImplementationOnce(() => new Promise((r) => { loeseNeuStatus = r }))
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelle.wrapped_dek })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 0, entries: [], has_more: false })

    const altLauf = useTeamVaultStore.getState().unlock(42)
    await vi.waitFor(() => expect(loeseAltStatus).toBeTypeOf('function'))
    useTeamVaultStore.getState().lock()

    const neuLauf = useTeamVaultStore.getState().unlock(42)
    await vi.waitFor(() => expect(loeseNeuStatus).toBeTypeOf('function'))
    expect(useTeamVaultStore.getState().isUnlocking).toBe(true)

    loeseAltStatus({
      is_setup: true,
      bucket_id: bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    expect(await altLauf).toBe(false)
    // Der neuere laufende Unlock darf weiterhin isUnlocking=true behalten.
    expect(useTeamVaultStore.getState().isUnlocking).toBe(true)

    loeseNeuStatus({
      is_setup: true,
      bucket_id: bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    expect(await neuLauf).toBe(true)
    expect(useTeamVaultStore.getState().isUnlocking).toBe(false)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)
  })

  it('behält den Trust-Anchor bei fehlgeschlagenem resetVault und löscht ihn erst nach Erfolg', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const ankerKey = 'mss:team_vault_anchor:konto:7:team:42'
    expect(localStorage.getItem(ankerKey)).not.toBeNull()

    vi.mocked(teamsApi.resetVault).mockRejectedValueOnce(new Error('Falsches Passwort'))
    await expect(
      useTeamVaultStore.getState().resetVault(42, { password: 'falsch' }, 'RESET'),
    ).rejects.toThrow('Falsches Passwort')
    expect(localStorage.getItem(ankerKey)).not.toBeNull()

    vi.mocked(teamsApi.resetVault).mockResolvedValueOnce({ status: 'ok' } as never)
    await useTeamVaultStore.getState().resetVault(42, { password: 'richtig' }, 'RESET')
    expect(localStorage.getItem(ankerKey)).toBeNull()
  })

  it('weist huellenHinterlegen fail-closed ab, wenn owner_user_id und owner-Rolle fehlen', async () => {
    const { erzeugeTeamSchluessel } = await import('./teamVaultKeys')
    const { dek } = await erzeugeTeamSchluessel()
    try {
      vi.mocked(teamsApi.get).mockResolvedValueOnce({
        members: [{ user_id: 9, username: 'blau', role: 'member', can_access_vault: true }],
      } as never)
      await expect(useTeamVaultStore.getState().huellenHinterlegen(42, dek, 1)).rejects.toThrow(
        /Nur der Team-Gründer/,
      )
      expect(teamsApi.uploadKeyslots).not.toHaveBeenCalled()
    } finally {
      dek.fill(0)
    }
  })

  it('trennt zwei überlappende unlock-Aufrufe ohne lock() sauber per eigener Epoche', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const huelle = vi.mocked(teamsApi.uploadKeyslots).mock.calls[0][1].slots.find((s) => s.user_id === 7)!
    const bucketId = useTeamVaultStore.getState().bucketId!
    useTeamVaultStore.getState().lock()

    let loeseAltStatus!: (v: any) => void
    let loeseNeuStatus!: (v: any) => void
    vi.mocked(teamsApi.getVaultStatus)
      .mockImplementationOnce(() => new Promise((r) => { loeseAltStatus = r }))
      .mockImplementationOnce(() => new Promise((r) => { loeseNeuStatus = r }))
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelle.wrapped_dek })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 0, entries: [], has_more: false })

    const altLauf = useTeamVaultStore.getState().unlock(42)
    await vi.waitFor(() => expect(loeseAltStatus).toBeTypeOf('function'))
    const neuLauf = useTeamVaultStore.getState().unlock(42)
    await vi.waitFor(() => expect(loeseNeuStatus).toBeTypeOf('function'))

    loeseAltStatus({
      is_setup: true,
      bucket_id: bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    expect(await altLauf).toBe(false)
    expect(useTeamVaultStore.getState().isUnlocking).toBe(true)

    loeseNeuStatus({
      is_setup: true,
      bucket_id: bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    expect(await neuLauf).toBe(true)
    expect(useTeamVaultStore.getState().isUnlocking).toBe(false)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)
  })

  it('setzt anchorConflictFingerprint bei Anker-Konflikt (Rollback, Bucket-Tausch, Signing-Key-Wechsel) und entsperrt nach ankerBestaetigen', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const huelleV1 = vi.mocked(teamsApi.uploadKeyslots).mock.calls[0][1].slots.find((s) => s.user_id === 7)!
    const bucketV1 = useTeamVaultStore.getState().bucketId!
    useTeamVaultStore.getState().lock()

    // Auf v2 rotieren, sodass lokaler Anker v2 + gepinnten Signing-Key hält.
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketV1,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelleV1.wrapped_dek })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 0, entries: [], has_more: false })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(true)

    vi.mocked(teamsApi.rotationAbort).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.rotationPrepare).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.rotationCommit).mockResolvedValue({ status: 'ok' })
    expect(await useTeamVaultStore.getState().rotateVault(42, { password: 'pw' })).toBe(true)
    const bucketV2 = useTeamVaultStore.getState().bucketId!
    useTeamVaultStore.getState().lock()

    // 1. Versions-Rückschritt (z. B. nach Owner-Rollback auf v1): blockiert mit Prüfwert von v1.
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketV1,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelleV1.wrapped_dek })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBe(await teamFingerprint(42, bucketV1))

    // 2. Gleiche Version (2), aber fremder/zurückgesetzter Bucket: blockiert mit Prüfwert des neuen Buckets.
    const andererBucket = 'f'.repeat(64)
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: andererBucket,
      key_version: 2,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 2, wrapped_dek: huelleV1.wrapped_dek })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBe(await teamFingerprint(42, andererBucket))

    // 3. Signing-Key-Wechsel beim Owner (gleicher Bucket v2, neue Signatur): blockiert mit Prüfwert von v2.
    const neuerOwnerSig = await erzeugeSignaturPaar()
    const { dek: v2Dek } = await teamSchluesselAuspacken(
      vi.mocked(teamsApi.uploadKeyslots).mock.calls[1][1].slots.find((s) => s.user_id === 7)!.wrapped_dek,
      besitzer.privateKeyJwk,
      { teamId: 42, bucketId: bucketV2, keyVersion: 2, recipientUserId: 7, issuerUserId: 7 },
      async (d, s) => pruefe(d, s, besitzerSig.publicKeyJwk),
    )
    const neuSigniert = await teamSchluesselVerpacken(
      v2Dek,
      besitzer.publicKeyJwk,
      { teamId: 42, bucketId: bucketV2, keyVersion: 2, recipientUserId: 7, issuerUserId: 7 },
      async (d) => signiere(d, neuerOwnerSig.privateKeyJwk),
    )
    v2Dek.fill(0)
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketV2,
      key_version: 2,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 2, wrapped_dek: neuSigniert })
    vi.mocked(kontoOeffentlichViele).mockResolvedValue(
      new Map([[7, { user_id: 7, public_key: besitzer.publicKeyJwk, signing_public_key: neuerOwnerSig.publicKeyJwk }]]) as never,
    )
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBe(await teamFingerprint(42, bucketV2))

    // Nach expliziter Bestätigung über ankerBestaetigen() wird der neue Stand akzeptiert und gepinnt.
    expect(await useTeamVaultStore.getState().ankerBestaetigen(42)).toBe(true)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBeNull()
  })

  it('lehnt v2-Schlüsselhülle fail-closed ab, wenn kein Signaturschlüssel geladen werden kann', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const huelle = vi.mocked(teamsApi.uploadKeyslots).mock.calls[0][1].slots.find((s) => s.user_id === 7)!
    const bucketId = useTeamVaultStore.getState().bucketId!
    useTeamVaultStore.getState().lock()
    localStorage.removeItem('mss:team_vault_anchor:konto:7:team:42')

    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketId,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelle.wrapped_dek })
    // Server liefert keinen signing_public_key -> darf NICHT ungepinnt auf pruefeKonto zurückfallen.
    vi.mocked(kontoOeffentlichViele).mockResolvedValueOnce(
      new Map([[7, { user_id: 7, public_key: besitzer.publicKeyJwk, signing_public_key: '' }]]) as never,
    )

    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(false)
  })

  it('pinnt ankerBestaetigen an den bestätigten Prüfwert, behält bei Fehler den alten Anker und erlaubt Re-Trust bei Issuer-Wechsel', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const huelleAlt = vi.mocked(teamsApi.uploadKeyslots).mock.calls[0][1].slots.find((s) => s.user_id === 7)!
    const bucketAlt = useTeamVaultStore.getState().bucketId!
    useTeamVaultStore.getState().lock()

    const ankerKey = 'mss:team_vault_anchor:konto:7:team:42'
    const ankerVorher = localStorage.getItem(ankerKey)
    expect(ankerVorher).toBeTruthy()

    // Konflikt provozieren (z. B. Bucket-Tausch bei gleicher Version 1)
    const { erzeugeTeamSchluessel } = await import('./teamVaultKeys')
    const neu = await erzeugeTeamSchluessel()
    const bucketNeu = neu.bucketId
    const huelleNeu = await teamSchluesselVerpacken(
      neu.dek,
      besitzer.publicKeyJwk,
      { teamId: 42, bucketId: bucketNeu, keyVersion: 1, recipientUserId: 7, issuerUserId: 9 },
      async (d) => signiere(d, mitgliedSig.privateKeyJwk),
    )
    neu.dek.fill(0)

    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketNeu,
      key_version: 1,
      needs_rotation: false,
      is_owner: false,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelleNeu })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    const erwarteterFp = await teamFingerprint(42, bucketNeu)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBe(erwarteterFp)

    // 1. Netzwerkfehler während ankerBestaetigen -> alter Anker bleibt unangetastet erhalten
    vi.mocked(teamsApi.getOwnKeyslot).mockRejectedValueOnce(new Error('offline'))
    expect(await useTeamVaultStore.getState().ankerBestaetigen(42)).toBe(false)
    expect(localStorage.getItem(ankerKey)).toBe(ankerVorher)

    // Konflikt erneut auslösen, damit ankerBestaetigen für den TOCTOU-Test aktiv ist.
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBe(erwarteterFp)

    // 2. TOCTOU: Server liefert beim Bestätigen plötzlich einen anderen Bucket -> blockiert, alter Anker bleibt
    const fremdBucket = 'e'.repeat(64)
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValueOnce({
      is_setup: true,
      bucket_id: fremdBucket,
      key_version: 1,
      needs_rotation: false,
      is_owner: false,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValueOnce({ key_version: 1, wrapped_dek: huelleNeu })
    expect(await useTeamVaultStore.getState().ankerBestaetigen(42)).toBe(false)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(false)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBeNull()
    expect(localStorage.getItem(ankerKey)).toBe(ankerVorher)

    // 3. Re-Trust bei passendem Prüfwert + neuem Issuer (User 9 statt 7):
    // Zunächst Konflikt erneut auslösen, um anchorConflictFingerprint wieder zu setzen.
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketNeu,
      key_version: 1,
      needs_rotation: false,
      is_owner: false,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelleNeu })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBe(erwarteterFp)

    vi.mocked(teamsApi.get).mockResolvedValueOnce({
      owner_user_id: 9,
      members: [
        { user_id: 7, username: 'gruen', role: 'member', can_access_vault: true },
        { user_id: 9, username: 'blau', role: 'owner', can_access_vault: true },
      ],
    } as never)
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 0, entries: [], has_more: false })
    expect(await useTeamVaultStore.getState().ankerBestaetigen(42)).toBe(true)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBeNull()

    const neuerAnker = JSON.parse(localStorage.getItem(ankerKey)!)
    expect(neuerAnker.lastBucketId).toBe(bucketNeu)
    expect(neuerAnker.ownerUserId).toBe(9)
    expect(neuerAnker.ownerSigningPublicKey).toBe(mitgliedSig.publicKeyJwk)

    // 4. Auch reiner Issuer-Wechsel auf demselben Bucket setzt anchorConflictFingerprint
    useTeamVaultStore.getState().lock()
    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketAlt,
      key_version: 1,
      needs_rotation: false,
      is_owner: true,
      can_access_vault: true,
    })
    localStorage.setItem(
      ankerKey,
      JSON.stringify({
        lastBucketId: bucketAlt,
        lastKeyVersion: 1,
        hasSeenV2: true,
        ownerUserId: 9,
        ownerSigningPublicKey: mitgliedSig.publicKeyJwk,
      }),
    )
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelleAlt.wrapped_dek })
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBe(await teamFingerprint(42, bucketAlt))
  })

  it('aktualisiert beim rotateVault den gepinnten Signing-Key auf das aktuelle Konto-Signaturpaar und abortet nicht fremd nach Kontowechsel', async () => {
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const neuerOwnerSig = await erzeugeSignaturPaar()
    sigState.pairs.set(7, neuerOwnerSig)
    vi.mocked(ensureAccountKeys).mockResolvedValue({
      kontoPaar: { publicKeyJwk: besitzer.publicKeyJwk, privateKeyJwk: besitzer.privateKeyJwk },
      kontoSignaturPaar: neuerOwnerSig,
    } as never)
    vi.mocked(teamsApi.rotationAbort).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.rotationPrepare).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.rotationCommit).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 0, entries: [], has_more: false })

    expect(await useTeamVaultStore.getState().rotateVault(42, { password: 'pw' })).toBe(true)
    const anker = JSON.parse(localStorage.getItem('mss:team_vault_anchor:konto:7:team:42')!)
    expect(anker.ownerSigningPublicKey).toBe(neuerOwnerSig.publicKeyJwk)
    sigState.pairs.set(7, besitzerSig)

    // Kontowechsel während Staging darf rotationAbort nicht im Namen von Konto 9 senden.
    vi.mocked(teamsApi.rotationAbort).mockClear()
    vi.mocked(teamsApi.syncVault).mockImplementationOnce(async () => {
      setzeAngemeldetesKonto(9)
      return { server_revision: 0, entries: [], has_more: false }
    })
    expect(await useTeamVaultStore.getState().rotateVault(42, { password: 'pw' })).toBe(false)
    // Nur der initiale Cleanup-Abort vor prepare wurde (noch unter Konto 7) aufgerufen, kein Abort nach dem Kontowechsel.
    expect(teamsApi.rotationAbort).toHaveBeenCalledTimes(1)
  })

  it('bricht Rotation serverseitig ab, wenn huellenHinterlegen nach rotationPrepare fehlschlägt', async () => {
    setzeAngemeldetesKonto(7)
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)

    vi.mocked(teamsApi.rotationAbort).mockClear()
    vi.mocked(teamsApi.rotationAbort).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.rotationPrepare).mockResolvedValue({ status: 'ok' })
    vi.mocked(teamsApi.uploadKeyslots).mockRejectedValueOnce(new Error('Keyslot-Upload fehlgeschlagen'))

    expect(await useTeamVaultStore.getState().rotateVault(42, { password: 'pw' })).toBe(false)
    // 1x initialer Cleanup-Abort + 1x Abort nach fehlgeschlagenem huellenHinterlegen
    expect(teamsApi.rotationAbort).toHaveBeenCalledTimes(2)
  })

  it('verwendet bei fehlgeschlagenem loadStatus(teamB) keinen Restzustand von teamA und blockt fremdes ankerBestaetigen', async () => {
    setzeAngemeldetesKonto(7)
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    useTeamVaultStore.getState().lock()
    useTeamVaultStore.setState({ anchorConflictFingerprint: 'AAAA-BBBB-CCCC' })

    // Team 99 anfordern, während Team 42 im Store liegt, aber loadStatus(99) fehlschlägt.
    vi.mocked(teamsApi.getVaultStatus).mockRejectedValueOnce(new Error('Netzwerkfehler'))
    expect(await useTeamVaultStore.getState().unlock(99)).toBe(false)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(false)
    expect(useTeamVaultStore.getState().teamId).toBe(42)

    // ankerBestaetigen für fremde teamId 99 lehnt ab.
    expect(await useTeamVaultStore.getState().ankerBestaetigen(99)).toBe(false)
  })

  it('überschreibt nach Kontowechsel während rollbackRotation oder resetVault nicht das neue Konto', async () => {
    setzeAngemeldetesKonto(7)
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)
    const ankerKey7 = 'mss:team_vault_anchor:konto:7:team:42'
    expect(localStorage.getItem(ankerKey7)).toBeTruthy()

    vi.mocked(teamsApi.rotationRollback).mockImplementationOnce(async () => {
      setzeAngemeldetesKonto(9)
      useTeamVaultStore.setState({ teamId: 77, isUnlocked: true })
      return { status: 'ok' }
    })
    expect(await useTeamVaultStore.getState().rollbackRotation(42, { password: 'pw' })).toBe(true)
    expect(localStorage.getItem(ankerKey7)).toBeNull()
    expect(useTeamVaultStore.getState().teamId).toBe(77)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)

    setzeAngemeldetesKonto(7)
    localStorage.setItem(ankerKey7, JSON.stringify({ lastBucketId: 'a'.repeat(64), lastKeyVersion: 1, hasSeenV2: true }))
    vi.mocked(teamsApi.resetVault).mockImplementationOnce(async () => {
      setzeAngemeldetesKonto(9)
      useTeamVaultStore.setState({ teamId: 88, isUnlocked: true })
      return { status: 'ok' }
    })
    await useTeamVaultStore.getState().resetVault(42, { password: 'pw' }, 'delete')
    expect(localStorage.getItem(ankerKey7)).toBeNull()
    expect(useTeamVaultStore.getState().teamId).toBe(88)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)
  })

  it('lehnt rotateVault für ein anderes Team ab, ohne Rotations-Endpunkte aufzurufen', async () => {
    setzeAngemeldetesKonto(7)
    vi.mocked(teamsApi.setupVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().setup(42)

    expect(await useTeamVaultStore.getState().rotateVault(99, { password: 'pw' })).toBe(false)
    expect(teamsApi.rotationAbort).not.toHaveBeenCalled()
    expect(teamsApi.rotationPrepare).not.toHaveBeenCalled()
    expect(teamsApi.rotationCommit).not.toHaveBeenCalled()
  })

  it('entsperrt ein von v2 auf v1 zurückgerolltes Team nach ankerBestaetigen dauerhaft (setzt hasSeenV2 zurück)', async () => {
    setzeAngemeldetesKonto(7)
    const team = await erzeugeTeamSchluessel()
    const bucketV1 = team.bucketId
    // Legacy-v1-Keyslot ohne Signatur
    const huelleV1 = await encryptE2eeHybrid(
      JSON.stringify({ v: 1, dek: bytesToBase64(team.dek) }),
      besitzer.publicKeyJwk,
    )
    team.dek.fill(0)

    const ankerKey = 'mss:team_vault_anchor:konto:7:team:42'
    localStorage.setItem(
      ankerKey,
      JSON.stringify({
        lastBucketId: 'f'.repeat(64),
        lastKeyVersion: 2,
        hasSeenV2: true,
        ownerUserId: 7,
        ownerSigningPublicKey: besitzerSig.publicKeyJwk,
      }),
    )

    vi.mocked(teamsApi.getVaultStatus).mockResolvedValue({
      is_setup: true,
      bucket_id: bucketV1,
      key_version: 1,
      needs_rotation: false,
      is_owner: false,
      can_access_vault: true,
    })
    vi.mocked(teamsApi.getOwnKeyslot).mockResolvedValue({ key_version: 1, wrapped_dek: huelleV1 })
    vi.mocked(teamsApi.get).mockResolvedValue({
      owner_user_id: 7,
      members: [{ user_id: 7, username: 'gruen', role: 'owner', can_access_vault: true }],
    } as never)
    vi.mocked(teamsApi.syncVault).mockResolvedValue({ server_revision: 0, entries: [], has_more: false })

    // 1. Erster Unlock meldet Anker-Konflikt (Rollback v2 -> v1)
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(false)
    expect(useTeamVaultStore.getState().anchorConflictFingerprint).toBe(await teamFingerprint(42, bucketV1))

    // 2. Explizites ankerBestaetigen muss Legacy-v1 entsperren und hasSeenV2 zurücksetzen
    expect(await useTeamVaultStore.getState().ankerBestaetigen(42)).toBe(true)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)
    const aktualisierterAnker = JSON.parse(localStorage.getItem(ankerKey)!)
    expect(aktualisierterAnker.hasSeenV2).toBe(false)

    // 3. Nach erneutem Sperren klappt auch der nächste reguläre Unlock
    useTeamVaultStore.getState().lock()
    expect(await useTeamVaultStore.getState().unlock(42)).toBe(true)
    expect(useTeamVaultStore.getState().isUnlocked).toBe(true)
  })

  it('bricht deleteItem bei Server-Konflikt ab, laedt Serverstand neu und leert Blob-Cache bei resetVault', async () => {
    const { erzeugeTeamSchluessel } = await import('./teamVaultKeys')
    const { encryptVaultEntry } = await import('./vaultCrypto')
    const { blobsLesen } = await import('./tresorAblage')
    setzeAngemeldetesKonto(7)
    const team = await erzeugeTeamSchluessel()
    const eintragCipher = await encryptVaultEntry({ service: 'ServerStand', username: 'u', password: 'p' }, team.schluessel, 'item-1')

    useTeamVaultStore.setState({
      teamId: 42,
      bucketId: team.bucketId,
      keyVersion: 1,
      userKey: team.schluessel,
      isInitialized: true,
      isUnlocked: true,
      serverRevision: 1,
      items: [{ id: 'item-1', service: 'Lokal', username: 'u', password: 'p', revision: 1, createdAt: 1, updatedAt: 1 }],
    })

    vi.mocked(teamsApi.syncVault)
      .mockResolvedValueOnce({ server_revision: 2, entries: [], conflicts: ['item-1'], has_more: false })
      .mockResolvedValueOnce({
        server_revision: 2,
        entries: [{ id: 'item-1', ciphertext: eintragCipher, revision: 2, is_deleted: false }],
        has_more: false,
      })

    await expect(useTeamVaultStore.getState().deleteItem('item-1')).rejects.toThrow(/Konflikt/)
    expect(useTeamVaultStore.getState().items.find((i) => i.id === 'item-1')?.service).toBe('ServerStand')
    expect(blobsLesen(team.bucketId).length).toBe(1)

    vi.mocked(teamsApi.resetVault).mockResolvedValue({ status: 'ok' })
    await useTeamVaultStore.getState().resetVault(42, { password: 'pw' }, 'delete')
    expect(blobsLesen(team.bucketId)).toEqual([])
  })

  it('trennt Netzausfälle als offline von Auth-Fehlern und erholt sich per Netz-Event, 20s-Loop und msm:session-restored', async () => {
    vi.useFakeTimers()
    try {
      setzeAngemeldetesKonto(7)
      const team = await erzeugeTeamSchluessel()
      useTeamVaultStore.setState({
        teamId: 42,
        bucketId: team.bucketId,
        keyVersion: 1,
        userKey: team.schluessel,
        isInitialized: true,
        isUnlocked: true,
        serverRevision: 0,
        syncStatus: 'idle',
        error: null,
      })

      // 1) Netzwerkfehler -> syncStatus='offline' (nicht 'error')
      vi.mocked(teamsApi.syncVault).mockRejectedValueOnce(new TypeError('Failed to fetch'))
      await useTeamVaultStore.getState().syncWithServer(42)
      expect(useTeamVaultStore.getState().syncStatus).toBe('offline')

      // 2) Periodischer 20s-Loop probiert weiter; beim Erfolg -> syncStatus='idle'
      vi.mocked(teamsApi.syncVault).mockRejectedValueOnce(new TypeError('Failed to fetch'))
      await vi.advanceTimersByTimeAsync(20_000)
      expect(useTeamVaultStore.getState().syncStatus).toBe('offline')

      vi.mocked(teamsApi.syncVault).mockResolvedValueOnce({ server_revision: 1, entries: [], has_more: false })
      await vi.advanceTimersByTimeAsync(20_000)
      expect(useTeamVaultStore.getState().syncStatus).toBe('idle')

      // 3) Echter Auth-Fehler -> syncStatus='error', wird durch online NICHT geheilt, wohl aber durch msm:session-restored
      vi.mocked(teamsApi.syncVault).mockRejectedValueOnce(new SanitizedApiError('Unauthorized', { status: 401 }))
      await useTeamVaultStore.getState().syncWithServer(42)
      expect(useTeamVaultStore.getState().syncStatus).toBe('error')

      const callsVorOnline = vi.mocked(teamsApi.syncVault).mock.calls.length
      window.dispatchEvent(new CustomEvent('msm:network-online'))
      expect(vi.mocked(teamsApi.syncVault).mock.calls.length).toBe(callsVorOnline)

      vi.mocked(teamsApi.syncVault).mockResolvedValueOnce({ server_revision: 2, entries: [], has_more: false })
      window.dispatchEvent(new CustomEvent('msm:session-restored'))
      await vi.advanceTimersByTimeAsync(0)
      expect(useTeamVaultStore.getState().syncStatus).toBe('idle')
    } finally {
      useTeamVaultStore.getState().lock()
      vi.useRealTimers()
    }
  })

  it('teilt Single-Flight pro Sitzungsepoche, bricht alte Epochen bei lock() nicht ins neue Entsperren durch und holt msm:session-restored nach', async () => {
    setzeAngemeldetesKonto(7)
    const team = await erzeugeTeamSchluessel()
    const visibilityDescriptor = Object.getOwnPropertyDescriptor(document, 'visibilityState')
    try {
      useTeamVaultStore.setState({
        teamId: 42,
        bucketId: team.bucketId,
        keyVersion: 1,
        userKey: team.schluessel,
        isInitialized: true,
        isUnlocked: true,
        serverRevision: 0,
        syncStatus: 'idle',
        error: null,
      })

      // 1) Parallele Aufrufe in derselben Epoche teilen genau 1 syncVault-Request
      let resolveErster!: (v: { server_revision: number; entries: []; has_more: boolean }) => void
      vi.mocked(teamsApi.syncVault).mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveErster = resolve
          }),
      )
      const callsVorParallel = vi.mocked(teamsApi.syncVault).mock.calls.length
      const p1 = useTeamVaultStore.getState().syncWithServer(42)
      const p2 = useTeamVaultStore.getState().syncWithServer(42)
      expect(vi.mocked(teamsApi.syncVault).mock.calls.length).toBe(callsVorParallel + 1)

      resolveErster({ server_revision: 3, entries: [], has_more: false })
      await Promise.all([p1, p2])
      expect(useTeamVaultStore.getState().serverRevision).toBe(3)
      expect(useTeamVaultStore.getState().syncStatus).toBe('idle')

      // 2) lock() während hängendem Sync: nächstes Entsperren startet neuen Request statt das alte Promise zu erben
      let resolveAlt!: (v: { server_revision: number; entries: []; has_more: boolean }) => void
      vi.mocked(teamsApi.syncVault).mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveAlt = resolve
          }),
      )
      const altPromise = useTeamVaultStore.getState().syncWithServer(42)
      expect(useTeamVaultStore.getState().syncStatus).toBe('syncing')

      useTeamVaultStore.getState().lock()
      expect(useTeamVaultStore.getState().syncStatus).toBe('idle')

      useTeamVaultStore.setState({
        teamId: 42,
        bucketId: team.bucketId,
        keyVersion: 1,
        userKey: team.schluessel,
        isInitialized: true,
        isUnlocked: true,
        serverRevision: 3,
        syncStatus: 'idle',
        error: null,
      })
      vi.mocked(teamsApi.syncVault).mockResolvedValueOnce({ server_revision: 4, entries: [], has_more: false })
      const neuPromise = useTeamVaultStore.getState().syncWithServer(42)
      expect(neuPromise).not.toBe(altPromise)
      await neuPromise
      expect(useTeamVaultStore.getState().serverRevision).toBe(4)

      resolveAlt({ server_revision: 99, entries: [], has_more: false })
      await altPromise
      expect(useTeamVaultStore.getState().serverRevision).toBe(4)

      // 3) msm:session-restored während laufendem Sync, der mit 401 endet -> Nachholen startet automatisch mit 'sitzung'
      let rejectLaufend!: (e: unknown) => void
      vi.mocked(teamsApi.syncVault)
        .mockImplementationOnce(
          () =>
            new Promise((_, reject) => {
              rejectLaufend = reject
            }),
        )
        .mockResolvedValueOnce({ server_revision: 5, entries: [], has_more: false })

      const fehlerSync = useTeamVaultStore.getState().syncWithServer(42)
      window.dispatchEvent(new CustomEvent('msm:session-restored'))
      rejectLaufend(new SanitizedApiError('Unauthorized', { status: 401 }))
      await fehlerSync
      await new Promise((r) => setTimeout(r, 0))
      expect(useTeamVaultStore.getState().syncStatus).toBe('idle')
      expect(useTeamVaultStore.getState().serverRevision).toBe(5)

      // 4) Recovery aus 'offline' über msm:network-online sowie visibilitychange ('visible')
      useTeamVaultStore.setState({ syncStatus: 'offline' })
      vi.mocked(teamsApi.syncVault).mockResolvedValueOnce({ server_revision: 6, entries: [], has_more: false })
      window.dispatchEvent(new CustomEvent('msm:network-online'))
      await new Promise((r) => setTimeout(r, 0))
      expect(useTeamVaultStore.getState().syncStatus).toBe('idle')
      expect(useTeamVaultStore.getState().serverRevision).toBe(6)

      useTeamVaultStore.setState({ syncStatus: 'offline' })
      Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' })
      vi.mocked(teamsApi.syncVault).mockResolvedValueOnce({ server_revision: 7, entries: [], has_more: false })
      document.dispatchEvent(new Event('visibilitychange'))
      await new Promise((r) => setTimeout(r, 0))
      expect(useTeamVaultStore.getState().syncStatus).toBe('idle')
      expect(useTeamVaultStore.getState().serverRevision).toBe(7)
    } finally {
      if (visibilityDescriptor) {
        Object.defineProperty(document, 'visibilityState', visibilityDescriptor)
      } else {
        delete (document as unknown as Record<string, unknown>).visibilityState
      }
      useTeamVaultStore.getState().lock()
    }
  })

  it('setzt syncStatus bei Team-Wechsel in loadStatus zurück und lässt alten Sync Team 99 nicht überschreiben', async () => {
    setzeAngemeldetesKonto(7)
    const team = await erzeugeTeamSchluessel()
    try {
      useTeamVaultStore.setState({
        teamId: 42,
        bucketId: team.bucketId,
        keyVersion: 1,
        userKey: team.schluessel,
        isInitialized: true,
        isUnlocked: true,
        serverRevision: 0,
        syncStatus: 'idle',
        error: null,
      })

      let resolveTeam42!: (v: { server_revision: number; entries: []; has_more: boolean }) => void
      vi.mocked(teamsApi.syncVault).mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveTeam42 = resolve
          }),
      )
      const sync42 = useTeamVaultStore.getState().syncWithServer(42)
      expect(useTeamVaultStore.getState().syncStatus).toBe('syncing')

      vi.mocked(teamsApi.getVaultStatus).mockResolvedValueOnce({
        is_setup: true,
        bucket_id: 'c'.repeat(64),
        key_version: 1,
        needs_rotation: false,
        is_owner: true,
      })
      await useTeamVaultStore.getState().loadStatus(99)
      expect(useTeamVaultStore.getState().teamId).toBe(99)
      expect(useTeamVaultStore.getState().syncStatus).toBe('idle')
      expect(useTeamVaultStore.getState().isUnlocked).toBe(false)

      resolveTeam42({ server_revision: 12, entries: [], has_more: false })
      await sync42
      expect(useTeamVaultStore.getState().teamId).toBe(99)
      expect(useTeamVaultStore.getState().syncStatus).toBe('idle')
      expect(useTeamVaultStore.getState().serverRevision).toBe(0)
    } finally {
      useTeamVaultStore.getState().lock()
    }
  })
})
