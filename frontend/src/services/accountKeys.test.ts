import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * Der Konto-Schluesselbund darf nie unter einem anderen Konto landen.
 *
 * Zwischen Abruf und Ablegen liegt ein Netzweg. Meldet sich in dieser Zeit ein
 * anderes Konto an, ist der gelieferte Bund fuer das vorige Konto. Er wird
 * verworfen, statt unter dem neuen Konto zu landen.
 */

const api = vi.hoisted(() => ({
  getE2eeAccount: vi.fn(async () => ({
    user_id: 1,
    public_key: '{"kty":"RSA"}',
    signing_public_key: '{"kty":"EC"}',
  })),
  getOwnE2eeAccountBundle: vi.fn(),
  publishE2eeAccount: vi.fn(async () => ({})),
  lookupE2eeAccounts: vi.fn(async () => ({ accounts: [] })),
  transferE2eeAccountBundle: vi.fn(async () => ({})),
}))

const geraet = vi.hoisted(() => ({
  eigenesGeraet: vi.fn(),
  geraetVeroeffentlichen: vi.fn(async () => ({})),
}))

const ablage = vi.hoisted(() => ({
  speichereKontoPaar: vi.fn(async () => ({ kennung: 'dev-1' })),
  kontoPaar: vi.fn(),
}))

const crypto = vi.hoisted(() => ({
  decryptE2eeHybrid: vi.fn(async () =>
    JSON.stringify({
      publicKeyJwk: '{"kty":"RSA"}',
      privateKeyJwk: '{"kty":"RSA","d":"x"}',
      signingPublicKeyJwk: '{"kty":"EC"}',
      signingPrivateKeyJwk: '{"kty":"EC","d":"y"}',
    }),
  ),
  encryptE2eeHybrid: vi.fn(async () => 'gepackt'),
  generateLocalE2eeKeyPair: vi.fn(),
}))

vi.mock('@/api/social', () => api)
vi.mock('./e2eeGeraet', () => geraet)
vi.mock('./geraet/geraeteAblage', () => ablage)
vi.mock('./e2eeCrypto', () => crypto)
vi.mock('./geraet/geraeteFreigabe', () => ({ geraetVeroeffentlichen: geraet.geraetVeroeffentlichen }))

import { setzeAngemeldetesKonto } from '@/lib/angemeldetesKonto'
import { erzeugeSignaturPaar, signiere } from './absenderSignatur'
import {
  ensureAccountKeys,
  KontoSchluesselNichtUebertragenError,
  leereKontoCache,
  sendeKontoSchluesselAnGeraet,
} from './accountKeys'

let aufloesen: (wert: unknown) => void = () => {}

function makeBundle(signing: { publicKeyJwk: string; privateKeyJwk: string }, pubRsa = '{"kty":"RSA"}') {
  return JSON.stringify({
    publicKeyJwk: pubRsa,
    privateKeyJwk: '{"kty":"RSA","d":"x"}',
    signingPublicKeyJwk: signing.publicKeyJwk,
    signingPrivateKeyJwk: signing.privateKeyJwk,
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  leereKontoCache()
  if (typeof localStorage !== 'undefined') localStorage.clear()
  setzeAngemeldetesKonto(1)
  geraet.eigenesGeraet.mockResolvedValue({
    kennung: 'dev-1',
    paar: { publicKeyJwk: '{"kty":"RSA"}', privateKeyJwk: '{"kty":"RSA","d":"x"}' },
    signaturPaar: { publicKeyJwk: '{"kty":"EC"}', privateKeyJwk: '{"kty":"EC","d":"y"}' },
  })
  api.getOwnE2eeAccountBundle.mockImplementation(
    () => new Promise((fertig) => { aufloesen = fertig }),
  )
})

describe('Konto-Schluesselbund', () => {
  it('verwirft einen Bund, der nach einem Kontowechsel eintrifft', async () => {
    const echt = await erzeugeSignaturPaar()
    const payload = makeBundle(echt)
    const sig = await signiere(`msm:account-bundle:v1:1:dev-1:${payload}`, echt.privateKeyJwk)
    api.getE2eeAccount.mockResolvedValueOnce({
      user_id: 1,
      public_key: '{"kty":"RSA"}',
      signing_public_key: echt.publicKeyJwk,
    })
    crypto.decryptE2eeHybrid.mockResolvedValueOnce(payload)

    const lauf = ensureAccountKeys()
    await vi.waitFor(() => expect(api.getOwnE2eeAccountBundle).toHaveBeenCalled())

    setzeAngemeldetesKonto(2)
    aufloesen({ encrypted_bundle: 'gepackt', sender_device_id: 'dev-2', bundle_signature: sig })

    await expect(lauf).rejects.toBeInstanceOf(KontoSchluesselNichtUebertragenError)
    expect(ablage.speichereKontoPaar).not.toHaveBeenCalled()
  })

  it('akzeptiert einen gueltig gegen den Vertrauensanker signierten v2-Bund', async () => {
    const echt = await erzeugeSignaturPaar()
    const payload = makeBundle(echt)
    const sig = await signiere(`msm:account-bundle:v1:1:dev-1:${payload}`, echt.privateKeyJwk)
    api.getE2eeAccount.mockResolvedValueOnce({
      user_id: 1,
      public_key: '{"kty":"RSA"}',
      signing_public_key: echt.publicKeyJwk,
    })
    crypto.decryptE2eeHybrid.mockResolvedValueOnce(payload)
    api.getOwnE2eeAccountBundle.mockResolvedValueOnce({
      user_id: 1,
      device_id: 'dev-1',
      encrypted_bundle: 'gepackt',
      sender_device_id: 'dev-2',
      bundle_signature: sig,
    })

    await ensureAccountKeys()
    expect(ablage.speichereKontoPaar).toHaveBeenCalledWith(
      1,
      { publicKeyJwk: '{"kty":"RSA"}', privateKeyJwk: '{"kty":"RSA","d":"x"}' },
      { publicKeyJwk: echt.publicKeyJwk, privateKeyJwk: echt.privateKeyJwk },
    )
  })

  it('weist einen selbstsignierten Angreifer-Bund ab (abweichend vom E2eeAccount)', async () => {
    const echt = await erzeugeSignaturPaar()
    const angreifer = await erzeugeSignaturPaar()
    const roguePayload = makeBundle(angreifer)
    const rogueSig = await signiere(`msm:account-bundle:v1:1:dev-1:${roguePayload}`, angreifer.privateKeyJwk)

    api.getE2eeAccount.mockResolvedValueOnce({
      user_id: 1,
      public_key: '{"kty":"RSA"}',
      signing_public_key: echt.publicKeyJwk,
    })
    crypto.decryptE2eeHybrid.mockResolvedValueOnce(roguePayload)
    api.getOwnE2eeAccountBundle.mockResolvedValueOnce({
      user_id: 1,
      device_id: 'dev-1',
      encrypted_bundle: 'gepackt',
      sender_device_id: 'dev-2',
      bundle_signature: rogueSig,
    })

    await expect(ensureAccountKeys()).rejects.toBeInstanceOf(KontoSchluesselNichtUebertragenError)
    expect(ablage.speichereKontoPaar).not.toHaveBeenCalled()
  })

  it('weist ein Signature-Stripping bei v2-Bund mit extraAad ab', async () => {
    const echt = await erzeugeSignaturPaar()
    const payload = makeBundle(echt)
    api.getE2eeAccount.mockResolvedValueOnce({
      user_id: 1,
      public_key: '{"kty":"RSA"}',
      signing_public_key: echt.publicKeyJwk,
    })
    crypto.decryptE2eeHybrid.mockResolvedValueOnce(payload)
    api.getOwnE2eeAccountBundle.mockResolvedValueOnce({
      user_id: 1,
      device_id: 'dev-1',
      encrypted_bundle: 'gepackt',
      sender_device_id: 'dev-1',
      bundle_signature: null,
    })

    await expect(ensureAccountKeys()).rejects.toBeInstanceOf(KontoSchluesselNichtUebertragenError)
    expect(ablage.speichereKontoPaar).not.toHaveBeenCalled()
  })

  it('akzeptiert echten Legacy-Bund ohne extraAad und ohne Signatur nur bei passendem E2eeAccount', async () => {
    const echt = await erzeugeSignaturPaar()
    const payload = makeBundle(echt)
    api.getE2eeAccount.mockResolvedValueOnce({
      user_id: 1,
      public_key: '{"kty":"RSA"}',
      signing_public_key: echt.publicKeyJwk,
    })
    crypto.decryptE2eeHybrid
      .mockRejectedValueOnce(new Error('aad mismatch'))
      .mockResolvedValueOnce(payload)
    api.getOwnE2eeAccountBundle.mockResolvedValueOnce({
      user_id: 1,
      device_id: 'dev-1',
      encrypted_bundle: 'gepackt-legacy',
      sender_device_id: null,
      bundle_signature: null,
    })

    await ensureAccountKeys()
    expect(ablage.speichereKontoPaar).toHaveBeenCalledTimes(1)
  })

  it('bricht sendeKontoSchluesselAnGeraet fail-closed ab, wenn Signieren scheitert', async () => {
    geraet.eigenesGeraet.mockResolvedValueOnce({
      kennung: 'dev-1',
      paar: { publicKeyJwk: '{"kty":"RSA"}', privateKeyJwk: '{"kty":"RSA","d":"x"}' },
      signaturPaar: { publicKeyJwk: '{"kty":"EC"}', privateKeyJwk: '{"kty":"EC","d":"y"}' },
      kontoPaar: { publicKeyJwk: '{"kty":"RSA"}', privateKeyJwk: '{"kty":"RSA","d":"x"}' },
      kontoSignaturPaar: { publicKeyJwk: '{"kty":"EC"}', privateKeyJwk: 'kaputter-jwk' },
    })

    await expect(
      sendeKontoSchluesselAnGeraet({ device_id: 'dev-2', public_key: '{"kty":"RSA"}' }),
    ).rejects.toThrow()
    expect(api.transferE2eeAccountBundle).not.toHaveBeenCalled()
  })
})
