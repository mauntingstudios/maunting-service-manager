/**
 * Tresor-Backups (`.msmvault`) aus der Passwort-Rotation der Haupt-App.
 *
 * Unterstützt Format v2 (`MSM-VAULT-BACKUP-v2 <base64 Salt>` mit `MSMBKP2\n`,
 * 64 KiB Frames und 41-Byte-AAD inkl. SHA-256-Kontextbindung des Headers)
 * sowie abwärtskompatibel Legacy v1 (`MSM-VAULT-BACKUP-v1`).
 */

import { sha256Bytes } from '@msdis/shield/integrity';
import { deriveKey, decryptFrames } from './decrypt';

export const VAULT_BACKUP_MAGIC = 'MSM-VAULT-BACKUP-v1';
export const VAULT_BACKUP_MAGIC_V2 = 'MSM-VAULT-BACKUP-v2';
const LEGACY_FRAME_MAX_PAYLOAD = 1024 * 1024;

function base64ToBytes(base64: string): Uint8Array {
  const bin = atob(base64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export function istTresorBackup(daten: Uint8Array): boolean {
  const kopf = new TextDecoder().decode(daten.subarray(0, Math.min(daten.length, 128)));
  return kopf.startsWith(`${VAULT_BACKUP_MAGIC_V2} `) || kopf.startsWith(`${VAULT_BACKUP_MAGIC} `);
}

export async function entschluesseleTresorBackup(
  daten: Uint8Array,
  passwort: string,
): Promise<Record<string, unknown>[]> {
  const zeilenende = daten.indexOf(0x0a);
  if (zeilenende < 0) throw new Error('Invalid frame format: missing vault header');
  const headerBytes = daten.subarray(0, zeilenende + 1);
  const kopf = new TextDecoder().decode(daten.subarray(0, zeilenende)).trim();
  const [magic, saltB64, extra] = kopf.split(' ');
  const isV2 = magic === VAULT_BACKUP_MAGIC_V2;
  if ((!isV2 && magic !== VAULT_BACKUP_MAGIC) || !saltB64 || extra !== undefined) {
    throw new Error('Invalid frame format: bad vault header');
  }
  const key = await deriveKey(passwort, base64ToBytes(saltB64));
  const teile: Uint8Array[] = [];
  let klartext: Uint8Array | null = null;
  let parsed: {
    art?: unknown;
    version?: unknown;
    anzahl?: unknown;
    eintraege?: Record<string, unknown>[];
  };
  try {
    let gesamt = 0;
    const frameOptions = isV2
      ? { contextHash: await sha256Bytes(headerBytes), requireV2: true }
      : { maxFramePayload: LEGACY_FRAME_MAX_PAYLOAD };
    for await (const teil of decryptFrames(daten.subarray(zeilenende + 1), key, undefined, frameOptions)) {
      teile.push(teil);
      gesamt += teil.length;
    }
    klartext = new Uint8Array(gesamt);
    let pos = 0;
    for (const teil of teile) {
      klartext.set(teil, pos);
      pos += teil.length;
      teil.fill(0);
    }
    parsed = JSON.parse(new TextDecoder().decode(klartext)) as typeof parsed;
  } finally {
    for (const teil of teile) teil.fill(0);
    klartext?.fill(0);
  }
  const erwarteteVersion = isV2 ? 2 : 1;
  // Der innere Kopf entscheidet, was das ist: ein fremdes JSON mit
  // `eintraege`-Liste (falsche Art, unbekannte Version) ist kein Backup.
  if (parsed.art !== 'msm-vault-backup' || parsed.version !== erwarteteVersion) {
    throw new Error('Invalid frame format: not a vault backup');
  }
  if (!Array.isArray(parsed.eintraege)) {
    throw new Error('Invalid frame format: no entries in vault backup');
  }
  if (isV2 && parsed.anzahl !== parsed.eintraege.length) {
    throw new Error('Invalid frame format: vault backup entry count mismatch');
  }
  return parsed.eintraege;
}
