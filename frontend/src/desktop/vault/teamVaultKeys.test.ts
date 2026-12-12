import { beforeAll, describe, expect, it } from 'vitest'

import { generateLocalE2eeKeyPair, encryptE2eeHybrid } from '@/services/e2eeCrypto'
import { erzeugeSignaturPaar, pruefe, signiere } from '@/services/absenderSignatur'
import { bytesToBase64 } from '@msdis/shield/core'
import {
  erzeugeTeamSchluessel,
  teamFingerprint,
  teamHuelleAad,
  teamSchluesselAuspacken,
  teamSchluesselVerpacken,
  type TeamHuelleKontext,
} from './teamVaultKeys'
import { decryptVaultEntry, encryptVaultEntry } from './vaultCrypto'

describe('teamVaultKeys', () => {
  // Einmal pro Datei: RSA-4096 kostet Sekunden, unter Volllauf-Last zu viel pro Test.
  let alice: { publicKeyJwk: string; privateKeyJwk: string }
  let bob: { publicKeyJwk: string; privateKeyJwk: string }
  let ownerSig: { publicKeyJwk: string; privateKeyJwk: string }
  let fremdSig: { publicKeyJwk: string; privateKeyJwk: string }

  beforeAll(async () => {
    alice = await generateLocalE2eeKeyPair()
    bob = await generateLocalE2eeKeyPair()
    ownerSig = await erzeugeSignaturPaar()
    fremdSig = await erzeugeSignaturPaar()
  })

  it('erzeugt Schlüssel mit 32 Bytes und blinder Bucket-Kennung', async () => {
    const { dek, schluessel, bucketId } = await erzeugeTeamSchluessel()
    expect(dek).toHaveLength(32)
    expect(bucketId).toMatch(/^[0-9a-f]{64}$/)
    // Der Schlüssel ver- und entschlüsselt Tresor-Einträge wie ein abgeleiteter.
    const chiffrat = await encryptVaultEntry({ service: 't', password: 'p' }, schluessel, 'e1')
    expect(await decryptVaultEntry(chiffrat, schluessel, 'e1')).toMatchObject({ service: 't' })
  })

  it('verpackt und öffnet den Schlüssel je Mitglied (Roundtrip)', async () => {
    const { dek, schluessel, bucketId } = await erzeugeTeamSchluessel()

    const huelleAlice = await teamSchluesselVerpacken(dek, alice.publicKeyJwk)
    const huelleBob = await teamSchluesselVerpacken(dek, bob.publicKeyJwk)
    expect(huelleAlice.startsWith('sv-e2ee-hybrid-v1:')).toBe(true)
    expect(huelleAlice).not.toBe(huelleBob)

    const beiAlice = await teamSchluesselAuspacken(huelleAlice, alice.privateKeyJwk)
    expect(beiAlice.bucketId).toBe(bucketId)
    // Alices Schlüssel öffnet, was der Original-Schlüssel versiegelt hat.
    const chiffrat = await encryptVaultEntry({ service: 't' }, schluessel, 'e1')
    expect(await decryptVaultEntry(chiffrat, beiAlice.schluessel, 'e1')).toMatchObject({ service: 't' })
    // Bobs Hülle öffnet Bob, nicht Alice.
    await expect(teamSchluesselAuspacken(huelleBob, alice.privateKeyJwk)).rejects.toThrow()
  })

  it('weist defekte Hüllen mit verständlichem Fehler ab', async () => {
    await expect(teamSchluesselAuspacken('kein-umschlag', alice.privateKeyJwk)).rejects.toThrow(
      'Schlüsselhülle lässt sich nicht öffnen.',
    )
    const { dek } = await erzeugeTeamSchluessel()
    const fremd = await teamSchluesselVerpacken(dek, bob.publicKeyJwk)
    await expect(teamSchluesselAuspacken(fremd, alice.privateKeyJwk)).rejects.toThrow(
      'Schlüsselhülle lässt sich nicht öffnen.',
    )
    const falschFormatiert = await encryptE2eeHybrid(JSON.stringify({ x: 1 }), alice.publicKeyJwk)
    await expect(teamSchluesselAuspacken(falschFormatiert, alice.privateKeyJwk)).rejects.toThrow(
      'Schlüsselhülle hat ein unbekanntes Format.',
    )
    const kurz = await encryptE2eeHybrid(
      JSON.stringify({ v: 1, dek: bytesToBase64(new Uint8Array(8)) }),
      alice.publicKeyJwk,
    )
    await expect(teamSchluesselAuspacken(kurz, alice.privateKeyJwk)).rejects.toThrow(
      'Schlüsselhülle ist beschädigt.',
    )
  })

  it('bindet v2-Hüllen kryptographisch an Team, Bucket, Version, Empfänger und Owner-Signatur', async () => {
    const { dek, bucketId } = await erzeugeTeamSchluessel()
    const kontext: TeamHuelleKontext = {
      teamId: 42,
      bucketId,
      keyVersion: 2,
      recipientUserId: 9,
      issuerUserId: 7,
    }
    const signiereText = (daten: string) => signiere(daten, ownerSig.privateKeyJwk)
    const pruefeSig = (daten: string, sig: string, userId: number) =>
      userId === 7 ? pruefe(daten, sig, ownerSig.publicKeyJwk) : Promise.resolve(false)

    const wrapped = await teamSchluesselVerpacken(dek, alice.publicKeyJwk, kontext, signiereText)
    const ausgepackt = await teamSchluesselAuspacken(wrapped, alice.privateKeyJwk, kontext, pruefeSig)
    expect(ausgepackt.bucketId).toBe(bucketId)
    expect(ausgepackt.huelleVersion).toBe(2)
    expect(ausgepackt.issuerUserId).toBe(7)

    // Falsche Team-ID, Bucket-ID, Key-Version, Empfänger-ID oder Issuer-ID werden abgewiesen.
    await expect(
      teamSchluesselAuspacken(wrapped, alice.privateKeyJwk, { ...kontext, teamId: 99 }, pruefeSig),
    ).rejects.toThrow()
    await expect(
      teamSchluesselAuspacken(wrapped, alice.privateKeyJwk, { ...kontext, keyVersion: 3 }, pruefeSig),
    ).rejects.toThrow()
    await expect(
      teamSchluesselAuspacken(wrapped, alice.privateKeyJwk, { ...kontext, recipientUserId: 10 }, pruefeSig),
    ).rejects.toThrow()
    await expect(
      teamSchluesselAuspacken(wrapped, alice.privateKeyJwk, { ...kontext, issuerUserId: 8 }, pruefeSig),
    ).rejects.toThrow()

    // AAD allein reicht nicht bei falscher Owner-Signatur.
    const fremdWrapped = await teamSchluesselVerpacken(dek, alice.publicKeyJwk, kontext, (d) =>
      signiere(d, fremdSig.privateKeyJwk),
    )
    await expect(
      teamSchluesselAuspacken(fremdWrapped, alice.privateKeyJwk, kontext, pruefeSig),
    ).rejects.toThrow(/Signatur/)

    // AAD-String-Hilfsfunktion ist deterministisch normalisiert.
    expect(teamHuelleAad(kontext)).toBe(teamHuelleAad({ ...kontext, bucketId: bucketId.toUpperCase() }))
  })

  it('unterstützt Legacy-v1 nur solange explizit erlaubt und erzeugt deterministischen Fingerprint', async () => {
    const { dek, bucketId } = await erzeugeTeamSchluessel()
    const v1 = await teamSchluesselVerpacken(dek, alice.publicKeyJwk)
    const erwartet = { teamId: 42, bucketId, keyVersion: 1, recipientUserId: 9 }

    const erlaubt = await teamSchluesselAuspacken(v1, alice.privateKeyJwk, { ...erwartet, erlaubeLegacyV1: true })
    expect(erlaubt.huelleVersion).toBe(1)

    await expect(
      teamSchluesselAuspacken(v1, alice.privateKeyJwk, { ...erwartet, erlaubeLegacyV1: false }),
    ).rejects.toThrow(/Schlüsselhülle lässt sich nicht öffnen/)

    const fp1 = await teamFingerprint(42, bucketId)
    const fp2 = await teamFingerprint(42, bucketId.toUpperCase())
    expect(fp1).toMatch(/^[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}$/)
    expect(fp1).toBe(fp2)
  })
})
