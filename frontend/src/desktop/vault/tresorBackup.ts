/**
 * Verschlüsseltes Tresor-Backup vor einer Passwort-Rotation.
 *
 * Dateiformat v2 (von der Recovery-App lesbar):
 *   Zeile 1: `MSM-VAULT-BACKUP-v2 <base64 Salt>\n`
 *   Zeile 2: `MSMBKP2\n`
 *   danach:  64-KiB-Frames `[4B Länge][12B Nonce][Ciphertext+Tag]` mit
 *            41-Byte-AAD `[8B Frame-Index][1B Final-Flag][32B SHA-256(Zeile 1)]`.
 * Legacy v1 (`MSM-VAULT-BACKUP-v1`) bleibt im Lesepfad vollständig erhalten.
 */

import { argon2idRaw, importAesGcmKey } from '@msdis/shield/kdf'
import { aesGcmDecrypt, aesGcmEncrypt } from '@msdis/shield/aead'
import { sha256Bytes } from '@msdis/shield/integrity'
import { fillRandom } from '@msdis/shield/random'
import { base64ToBytes, bytesToBase64 } from './vaultCrypto'

export const BACKUP_MAGIC = 'MSM-VAULT-BACKUP-v1'
export const BACKUP_MAGIC_V2 = 'MSM-VAULT-BACKUP-v2'
const STREAM_MAGIC_V2 = new Uint8Array([0x4d, 0x53, 0x4d, 0x42, 0x4b, 0x50, 0x32, 0x0a]) // "MSMBKP2\n"
const FRAME_KLARTEXT_V1 = 1024 * 1024
const FRAME_KLARTEXT_V2 = 64 * 1024
const NONCE_LEN = 12
const TAG_LEN = 16

function buildFrameAad(index: number, isFinal: boolean, contextHash: Uint8Array): Uint8Array {
  const aad = new Uint8Array(9 + contextHash.length)
  new DataView(aad.buffer).setBigUint64(0, BigInt(index), false)
  aad[8] = isFinal ? 1 : 0
  aad.set(contextHash, 9)
  return aad
}

function hasMagicV2(daten: Uint8Array, ab: number): boolean {
  if (daten.length - ab < STREAM_MAGIC_V2.length) return false
  for (let i = 0; i < STREAM_MAGIC_V2.length; i++) {
    if (daten[ab + i] !== STREAM_MAGIC_V2[i]) return false
  }
  return true
}

async function backupKey(passwort: string, salt: Uint8Array): Promise<CryptoKey> {
  const roh = await argon2idRaw({
    password: passwort,
    salt,
    memorySize: 131072,
    iterations: 3,
    parallelism: 4,
    hashLength: 32,
  })
  try {
    return await importAesGcmKey(roh)
  } finally {
    roh.fill(0)
  }
}

export async function erstelleBackupBytes(
  eintraege: Record<string, unknown>[],
  altesPasswort: string,
): Promise<Uint8Array> {
  const salt = new Uint8Array(32)
  fillRandom(salt)
  const key = await backupKey(altesPasswort, salt)
  const kopfBytes = new TextEncoder().encode(`${BACKUP_MAGIC_V2} ${bytesToBase64(salt)}\n`)
  const contextHash = await sha256Bytes(kopfBytes)
  const klartext = new TextEncoder().encode(
    JSON.stringify({
      art: 'msm-vault-backup',
      version: 2,
      erstellt_am: new Date().toISOString(),
      anzahl: eintraege.length,
      eintraege,
    }),
  )
  const teile: Uint8Array[] = [kopfBytes, STREAM_MAGIC_V2]
  try {
    for (let ab = 0, idx = 0; ab < klartext.length || idx === 0; ab += FRAME_KLARTEXT_V2, idx += 1) {
      const ende = Math.min(klartext.length, ab + FRAME_KLARTEXT_V2)
      const isFinal = ende >= klartext.length
      const nonce = new Uint8Array(NONCE_LEN)
      fillRandom(nonce)
      const chiffrat = await aesGcmEncrypt(
        key,
        nonce,
        klartext.subarray(ab, ende),
        buildFrameAad(idx, isFinal, contextHash),
      )
      const kopf = new Uint8Array(4)
      new DataView(kopf.buffer).setUint32(0, nonce.length + chiffrat.length)
      teile.push(kopf, nonce, chiffrat)
      if (isFinal) break
    }
  } finally {
    klartext.fill(0)
  }
  const gesamt = teile.reduce((n, t) => n + t.length, 0)
  const ergebnis = new Uint8Array(gesamt)
  let ab = 0
  for (const t of teile) {
    ergebnis.set(t, ab)
    ab += t.length
  }
  return ergebnis
}

export async function leseBackupBytes(
  daten: Uint8Array,
  passwort: string,
): Promise<Record<string, unknown>[]> {
  const zeilenende = daten.indexOf(0x0a)
  if (zeilenende < 0) throw new Error('Ungültiges Backup-Format')
  const kopfBytes = daten.subarray(0, zeilenende + 1)
  const kopf = new TextDecoder().decode(daten.subarray(0, zeilenende)).trim()
  const [magic, saltB64, extra] = kopf.split(' ')
  const istV2 = magic === BACKUP_MAGIC_V2
  if ((!istV2 && magic !== BACKUP_MAGIC) || !saltB64 || extra !== undefined) {
    throw new Error('Ungültiges Backup-Format')
  }
  const key = await backupKey(passwort, base64ToBytes(saltB64))
  const contextHash = istV2 ? await sha256Bytes(kopfBytes) : null
  const teile: Uint8Array[] = []
  let klartext: Uint8Array | null = null
  let parsed: {
    art?: unknown
    version?: unknown
    anzahl?: unknown
    eintraege?: Record<string, unknown>[]
  }
  try {
    let ab = zeilenende + 1
    if (istV2) {
      if (!hasMagicV2(daten, ab)) throw new Error('Ungültiges Backup-Format')
      ab += STREAM_MAGIC_V2.length
    }
    const maxFrameLen = NONCE_LEN + (istV2 ? FRAME_KLARTEXT_V2 : FRAME_KLARTEXT_V1) + TAG_LEN + 64
    const sicht = new DataView(daten.buffer, daten.byteOffset, daten.byteLength)
    let frameIndex = 0
    let sawFinal = false
    while (ab < daten.length) {
      if (sawFinal) throw new Error('Ungültiges Backup-Format')
      if (ab + 4 > daten.length) throw new Error('Ungültiges Backup-Format')
      const laenge = sicht.getUint32(ab)
      ab += 4
      if (laenge < NONCE_LEN + TAG_LEN || laenge > maxFrameLen || ab + laenge > daten.length) {
        throw new Error('Ungültiges Backup-Format')
      }
      const nonce = daten.subarray(ab, ab + NONCE_LEN)
      const chiffrat = daten.subarray(ab + NONCE_LEN, ab + laenge)
      if (!istV2) {
        teile.push(await aesGcmDecrypt(key, nonce, chiffrat))
      } else {
        let plain: Uint8Array
        try {
          plain = await aesGcmDecrypt(key, nonce, chiffrat, buildFrameAad(frameIndex, false, contextHash!))
        } catch {
          plain = await aesGcmDecrypt(key, nonce, chiffrat, buildFrameAad(frameIndex, true, contextHash!))
          sawFinal = true
        }
        frameIndex += 1
        teile.push(plain)
      }
      ab += laenge
    }
    if (istV2 && !sawFinal) throw new Error('Ungültiges Backup-Format')
    const gesamt = teile.reduce((n, t) => n + t.length, 0)
    klartext = new Uint8Array(gesamt)
    let pos = 0
    for (const t of teile) {
      klartext.set(t, pos)
      pos += t.length
      t.fill(0)
    }
    parsed = JSON.parse(new TextDecoder().decode(klartext)) as typeof parsed
  } finally {
    for (const t of teile) t.fill(0)
    klartext?.fill(0)
  }
  const erwartet = istV2 ? 2 : 1
  // Wie in der Recovery-App: der innere Kopf entscheidet, was das ist.
  if (parsed.art !== 'msm-vault-backup' || parsed.version !== erwartet) throw new Error('Ungültiges Backup-Format')
  if (!Array.isArray(parsed.eintraege)) throw new Error('Ungültiges Backup-Format')
  if (istV2 && parsed.anzahl !== parsed.eintraege.length) throw new Error('Ungültiges Backup-Format')
  return parsed.eintraege
}

/** Legt das Backup automatisch in `tresor-backups/` im App-Ordner ab (Rust). */
export async function speichereBackupImAppOrdner(bytes: Uint8Array, name: string): Promise<void> {
  const { invoke } = await import('@tauri-apps/api/core')
  await invoke('tresor_backup_speichern', { name, inhaltBase64: bytesToBase64(bytes) })
}

export function backupDateiname(art: 'team' | 'privat'): string {
  const zeit = new Date().toISOString().replace(/[:.]/g, '-')
  return `tresor-${art}-${zeit}.msmvault`
}
