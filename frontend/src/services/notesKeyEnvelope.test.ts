import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setzeAngemeldetesKonto } from '@/lib/angemeldetesKonto'

const apiMock = vi.hoisted(() => ({
  holeKontoschluessel: vi.fn(),
  setzeKontoschluessel: vi.fn(),
}))

const geraetMock = vi.hoisted(() => ({
  eigenesGeraet: vi.fn(),
  pruefeGeraeteBeleg: vi.fn(),
}))

const cryptoMock = vi.hoisted(() => ({
  decryptE2eeHybrid: vi.fn(),
  encryptE2eeHybrid: vi.fn(),
}))

const sigMock = vi.hoisted(() => ({
  signiere: vi.fn(),
}))

vi.mock('@/api/notizschluessel', () => apiMock)
vi.mock('./e2eeGeraet', () => geraetMock)
vi.mock('./e2eeCrypto', () => cryptoMock)
vi.mock('./absenderSignatur', () => sigMock)
vi.mock('./accountKeys', () => ({ ensureAccountKeys: vi.fn(async () => ({})) }))
vi.mock('@/api/social', () => ({ getE2eeGeraete: vi.fn(async () => []) }))

import {
  clearNotesKeyCache,
  exportUserNotesKey,
  getOrCreateUserNotesKey,
  kontoschluesselAbgleichen,
  setUserNotesKey,
} from './notesCalendarCrypto'

beforeEach(() => {
  localStorage.clear()
  clearNotesKeyCache()
  vi.clearAllMocks()
  geraetMock.eigenesGeraet.mockResolvedValue({
    kennung: 'dev-local',
    paar: { publicKeyJwk: 'dev-pub', privateKeyJwk: 'dev-priv' },
    signaturPaar: { publicKeyJwk: 'sig-pub', privateKeyJwk: 'sig-priv' },
    kontoPaar: { publicKeyJwk: 'acct-pub', privateKeyJwk: 'acct-priv' },
  })
})

describe('Notizschluessel-Envelope-Signatur', () => {
  it('uebernimmt den Envelope erst nach gueltiger pruefeGeraeteBeleg-Pruefung', async () => {
    const userId = 71
    setzeAngemeldetesKonto(userId)
    const zielRoh = btoa(String.fromCharCode(...new Uint8Array(32).fill(11)))
    // Erwarteter SHA-256-Abdruck ueber setUserNotesKey bestimmen und Cache leeren
    await setUserNotesKey(userId, zielRoh)
    const { eigenerAbdruck } = await import('./notesCalendarCrypto')
    const marke = (await eigenerAbdruck(userId))!
    localStorage.clear()
    clearNotesKeyCache()

    apiMock.holeKontoschluessel.mockResolvedValueOnce({
      abdruck: marke,
      stand: 1,
      geraet: 'dev-sender',
      signatur: 'stand-sig',
      envelope: 'enc-env-1',
      envelope_signature: 'env-sig-valid',
      envelope_signer_device_id: 'dev-env-signer',
    })
    geraetMock.pruefeGeraeteBeleg.mockResolvedValue('echt')
    cryptoMock.decryptE2eeHybrid.mockResolvedValueOnce(zielRoh)

    const result = await kontoschluesselAbgleichen(userId)
    expect(result).toBe('uebernommen')
    expect(exportUserNotesKey(userId)).toBe(zielRoh)
    expect(geraetMock.pruefeGeraeteBeleg).toHaveBeenCalledWith(
      userId,
      'dev-env-signer',
      `msm:notes-key-envelope:v1:${userId}:${marke}:1:enc-env-1`,
      'env-sig-valid',
    )
  })

  it('verwirft manipulierten oder unsignierten Envelope fail-closed', async () => {
    const userId = 72
    setzeAngemeldetesKonto(userId)
    const zielRoh = btoa(String.fromCharCode(...new Uint8Array(32).fill(12)))
    await setUserNotesKey(userId, zielRoh)
    const { eigenerAbdruck } = await import('./notesCalendarCrypto')
    const marke = (await eigenerAbdruck(userId))!
    localStorage.clear()
    clearNotesKeyCache()

    apiMock.holeKontoschluessel.mockResolvedValueOnce({
      abdruck: marke,
      stand: 1,
      geraet: 'dev-sender',
      signatur: 'stand-sig',
      envelope: 'enc-env-tampered',
      envelope_signature: 'env-sig-bad',
      envelope_signer_device_id: 'dev-env-signer',
    })
    geraetMock.pruefeGeraeteBeleg
      .mockResolvedValueOnce('echt') // pruefeStand akzeptiert stand.signatur
      .mockResolvedValueOnce('falsch') // pruefeGeraeteBeleg verwirft envelope_signature

    const result = await kontoschluesselAbgleichen(userId)
    expect(result).toBe('wartet')
    expect(cryptoMock.decryptE2eeHybrid).not.toHaveBeenCalled()
    expect(exportUserNotesKey(userId)).toBeNull()
  })

  it('sendet beim Belegen eine getrennte envelope_signature fuer den Envelope', async () => {
    const userId = 73
    setzeAngemeldetesKonto(userId)
    await getOrCreateUserNotesKey(userId)
    apiMock.holeKontoschluessel.mockResolvedValueOnce({
      abdruck: null,
      stand: 0,
      geraet: null,
      signatur: null,
    })
    cryptoMock.encryptE2eeHybrid.mockResolvedValueOnce('enc-env-neu')
    sigMock.signiere
      .mockResolvedValueOnce('stand-sig-neu')
      .mockResolvedValueOnce('env-sig-neu')
    apiMock.setzeKontoschluessel.mockImplementationOnce(async (payload) => payload)

    const result = await kontoschluesselAbgleichen(userId)
    expect(result).toBe('passt')
    expect(apiMock.setzeKontoschluessel).toHaveBeenCalledWith(
      expect.objectContaining({
        signatur: 'stand-sig-neu',
        envelope: 'enc-env-neu',
        envelope_signature: 'env-sig-neu',
      }),
    )
    expect(sigMock.signiere).toHaveBeenNthCalledWith(
      2,
      expect.stringMatching(new RegExp(`^msm:notes-key-envelope:v1:${userId}:.+:1:enc-env-neu$`)),
      'sig-priv',
    )
  })
})
