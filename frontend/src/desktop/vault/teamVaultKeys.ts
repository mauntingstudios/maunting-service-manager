/**
 * Team-Tresor-Schlüssel (DEK): erzeugen, kryptographisch gebunden verpacken und auspacken.
 *
 * Seit 11/2026 existiert pro Team ein zufälliger 256-Bit-Schlüssel (DEK).
 * Hüllen v2 binden Team-ID, Bucket-ID, Key-Version, Empfänger-ID und Zweck sowohl
 * in die verschlüsselte Nutzlast als auch in die AAD des Hybrid-Umschlags und
 * tragen eine ECDSA-P-256-Signatur des Team-Owners. Ein kompromittierter Server
 * kann dadurch keinen eigenen DEK samt passendem Bucket unterschieben.
 */

import { importAesGcmKey } from '@msdis/shield/kdf'
import { sha256Hex } from '@msdis/shield/integrity'
import { fillRandom } from '@msdis/shield/random'
import { base64ToBytes, bytesToBase64 } from '@msdis/shield/core'

import { decryptE2eeHybrid, encryptE2eeHybrid } from '@/services/e2eeCrypto'
import { pruefeKonto, signiereKonto } from '@/services/accountKeys'

export interface TeamSchluessel {
  /** Die 32 rohen Schlüssel-Bytes (nur zum Verpacken; Aufrufer nullt sie danach). */
  dek: Uint8Array
  /** Derselbe Schlüssel als AES-GCM CryptoKey für Ein-/Auspacken der Einträge. */
  schluessel: CryptoKey
  /** Blinde Bucket-Kennung: SHA-256-Hex des DEK. */
  bucketId: string
}

export interface TeamHuelleKontext {
  teamId: number
  bucketId: string
  keyVersion: number
  recipientUserId: number
  issuerUserId: number
}

export interface TeamHuelleErwartung {
  teamId: number
  bucketId: string
  keyVersion: number
  recipientUserId: number
  issuerUserId?: number
  erlaubeLegacyV1?: boolean
}

export type SignierFn = (daten: string) => Promise<string>
export type PruefFn = (daten: string, signatur: string, userId: number) => Promise<boolean>

export class TeamHuelleVertrauensFehler extends Error {
  readonly grund: 'issuer' | 'signatur'

  constructor(grund: 'issuer' | 'signatur', message: string) {
    super(message)
    this.name = 'TeamHuelleVertrauensFehler'
    this.grund = grund
  }
}

export const HUELLE_VERSION_V1 = 1
export const HUELLE_VERSION_V2 = 2
export const TEAM_KEYSLOT_ZWECK = 'msm-team-vault-dek'

interface HuellenNutzlastV1 {
  v: 1
  dek: string
}

interface HuellenNutzlastV2 {
  v: 2
  zweck: typeof TEAM_KEYSLOT_ZWECK
  teamId: number
  bucketId: string
  keyVersion: number
  recipientUserId: number
  issuerUserId: number
  issuerSig: string
  dek: string
}

function istHuellenNutzlastV1(wert: unknown): wert is HuellenNutzlastV1 {
  if (typeof wert !== 'object' || wert === null) return false
  const { v, dek } = wert as Record<string, unknown>
  return v === HUELLE_VERSION_V1 && typeof dek === 'string'
}

function istHuellenNutzlastV2(wert: unknown): wert is HuellenNutzlastV2 {
  if (typeof wert !== 'object' || wert === null) return false
  const w = wert as Record<string, unknown>
  return (
    w.v === HUELLE_VERSION_V2 &&
    w.zweck === TEAM_KEYSLOT_ZWECK &&
    typeof w.teamId === 'number' &&
    typeof w.bucketId === 'string' &&
    typeof w.keyVersion === 'number' &&
    typeof w.recipientUserId === 'number' &&
    typeof w.issuerUserId === 'number' &&
    typeof w.issuerSig === 'string' &&
    typeof w.dek === 'string'
  )
}

export function teamHuelleAad(k: {
  teamId: number
  bucketId: string
  keyVersion: number
  recipientUserId: number
}): string {
  return `msm:team-vault-keyslot:v2:${k.teamId}:${k.keyVersion}:${k.bucketId.toLowerCase()}:${k.recipientUserId}`
}

export function teamHuelleSignaturText(k: TeamHuelleKontext): string {
  return `${TEAM_KEYSLOT_ZWECK}:v2|${k.teamId}|${k.keyVersion}|${k.bucketId.toLowerCase()}|${k.recipientUserId}|${k.issuerUserId}`
}

/** Kurzer, deterministischer Team-Fingerprint (XXXX-XXXX-XXXX) für Out-of-Band-Abgleich. */
export async function teamFingerprint(teamId: number, bucketId: string): Promise<string> {
  const hash = await sha256Hex(new TextEncoder().encode(`msm-team-fp-v1:${teamId}:${bucketId.toLowerCase()}`))
  const kurz = hash.slice(0, 12).toUpperCase()
  return `${kurz.slice(0, 4)}-${kurz.slice(4, 8)}-${kurz.slice(8, 12)}`
}

/**
 * Erzeugt einen frischen Team-Schlüssel: 32 Zufalls-Bytes, daraus der
 * AES-GCM-Schlüssel und die blinde Bucket-Kennung.
 */
export async function erzeugeTeamSchluessel(): Promise<TeamSchluessel> {
  const dek = new Uint8Array(32)
  fillRandom(dek)
  const schluessel = await importAesGcmKey(dek)
  const bucketId = await sha256Hex(dek)
  return { dek, schluessel, bucketId }
}

/**
 * Verpackt den DEK für ein Mitglied gegen dessen öffentliche E2EE-Konto-Identität.
 * Mit `kontext` wird Format v2 inkl. AAD-Bindung und Owner-Signatur geschrieben.
 */
export async function teamSchluesselVerpacken(
  dek: Uint8Array,
  publicKeyJwk: string,
  kontext?: TeamHuelleKontext,
  signiere: SignierFn = signiereKonto,
): Promise<string> {
  if (!kontext) {
    const nutzlast: HuellenNutzlastV1 = { v: HUELLE_VERSION_V1, dek: bytesToBase64(dek) }
    return encryptE2eeHybrid(JSON.stringify(nutzlast), publicKeyJwk)
  }

  const normKontext: TeamHuelleKontext = {
    ...kontext,
    bucketId: kontext.bucketId.toLowerCase(),
  }
  const issuerSig = await signiere(teamHuelleSignaturText(normKontext))
  const nutzlast: HuellenNutzlastV2 = {
    v: HUELLE_VERSION_V2,
    zweck: TEAM_KEYSLOT_ZWECK,
    teamId: normKontext.teamId,
    bucketId: normKontext.bucketId,
    keyVersion: normKontext.keyVersion,
    recipientUserId: normKontext.recipientUserId,
    issuerUserId: normKontext.issuerUserId,
    issuerSig,
    dek: bytesToBase64(dek),
  }
  return encryptE2eeHybrid(JSON.stringify(nutzlast), publicKeyJwk, undefined, teamHuelleAad(normKontext))
}

/**
 * Öffnet die eigene Hülle mit dem privaten Konto-Schlüssel und prüft bei v2
 * kryptographische Kontext-Bindung (Team-ID, Bucket, Key-Version, Empfänger)
 * sowie die ECDSA-Signatur des Ausstellers (Owner).
 */
export async function teamSchluesselAuspacken(
  wrapped: string,
  privateKeyJwk: string,
  erwartet?: TeamHuelleErwartung,
  pruefeSignatur: PruefFn = pruefeKonto,
): Promise<TeamSchluessel & { huelleVersion: 1 | 2; issuerUserId?: number }> {
  let klar: string | null = null
  let genutzteVersion: 1 | 2 = 1

  if (erwartet) {
    try {
      klar = await decryptE2eeHybrid(wrapped, privateKeyJwk, teamHuelleAad(erwartet))
      genutzteVersion = 2
    } catch {
      klar = null
    }
  }

  if (klar === null && (!erwartet || erwartet.erlaubeLegacyV1 !== false)) {
    try {
      klar = await decryptE2eeHybrid(wrapped, privateKeyJwk)
      genutzteVersion = 1
    } catch {
      klar = null
    }
  }

  if (klar === null) {
    throw new Error('Schlüsselhülle lässt sich nicht öffnen.')
  }

  let nutzlast: unknown
  try {
    nutzlast = JSON.parse(klar)
  } catch {
    throw new Error('Schlüsselhülle ist beschädigt.')
  }

  if (istHuellenNutzlastV2(nutzlast)) {
    if (genutzteVersion !== 2 || !erwartet) {
      throw new Error('Schlüsselhülle hat eine ungültige Kontextbindung.')
    }
    const erwartetBucket = erwartet.bucketId.toLowerCase()
    if (
      nutzlast.teamId !== erwartet.teamId ||
      nutzlast.bucketId.toLowerCase() !== erwartetBucket ||
      nutzlast.keyVersion !== erwartet.keyVersion ||
      nutzlast.recipientUserId !== erwartet.recipientUserId
    ) {
      throw new Error('Schlüsselhülle passt nicht zu diesem Team oder Schlüsselstand.')
    }
    if (erwartet.issuerUserId !== undefined && nutzlast.issuerUserId !== erwartet.issuerUserId) {
      throw new TeamHuelleVertrauensFehler('issuer', 'Schlüsselhülle stammt von einem unerwarteten Aussteller.')
    }
    const sigText = teamHuelleSignaturText({
      teamId: nutzlast.teamId,
      bucketId: nutzlast.bucketId,
      keyVersion: nutzlast.keyVersion,
      recipientUserId: nutzlast.recipientUserId,
      issuerUserId: nutzlast.issuerUserId,
    })
    const sigOk = await pruefeSignatur(sigText, nutzlast.issuerSig, nutzlast.issuerUserId)
    if (!sigOk) {
      throw new TeamHuelleVertrauensFehler('signatur', 'Signatur der Schlüsselhülle ist ungültig.')
    }
    const dek = base64ToBytes(nutzlast.dek)
    if (dek.length !== 32) {
      dek.fill(0)
      throw new Error('Schlüsselhülle ist beschädigt.')
    }
    try {
      const bucketId = await sha256Hex(dek)
      if (bucketId.toLowerCase() !== erwartetBucket) {
        throw new Error('Schlüsselhülle ist beschädigt.')
      }
      const schluessel = await importAesGcmKey(dek)
      return { dek, schluessel, bucketId, huelleVersion: 2, issuerUserId: nutzlast.issuerUserId }
    } catch (err) {
      dek.fill(0)
      throw err
    }
  }

  if (!istHuellenNutzlastV1(nutzlast)) {
    throw new Error('Schlüsselhülle hat ein unbekanntes Format.')
  }
  if (erwartet?.erlaubeLegacyV1 === false) {
    throw new Error('Veraltete Schlüsselhülle ohne Kontextbindung wird nicht akzeptiert.')
  }
  const dek = base64ToBytes(nutzlast.dek)
  if (dek.length !== 32) {
    dek.fill(0)
    throw new Error('Schlüsselhülle ist beschädigt.')
  }
  try {
    const schluessel = await importAesGcmKey(dek)
    const bucketId = await sha256Hex(dek)
    return { dek, schluessel, bucketId, huelleVersion: 1 }
  } catch (err) {
    dek.fill(0)
    throw err
  }
}
