import { describe, it, expect } from 'vitest';
import { aesGcmEncrypt } from '@msdis/shield/aead';
import { sha256Bytes } from '@msdis/shield/integrity';
import { randomBytes } from '@msdis/shield/random';
import { deriveTestKey, bytesToBase64, base64ToBytes } from './test-fixture';
import {
  istTresorBackup,
  entschluesseleTresorBackup,
  VAULT_BACKUP_MAGIC,
  VAULT_BACKUP_MAGIC_V2,
} from './vaultBackup';

const STREAM_MAGIC_V2 = new TextEncoder().encode('MSMBKP2\n');

function buildAad41(index: number, isFinal: boolean, contextHash: Uint8Array): Uint8Array {
  const aad = new Uint8Array(9 + contextHash.length);
  new DataView(aad.buffer).setBigUint64(0, BigInt(index), false);
  aad[8] = isFinal ? 1 : 0;
  aad.set(contextHash, 9);
  return aad;
}

/** Baut eine .msmvault-Datei im Legacy-v1-Format. */
async function baueTresorBackup(
  eintraege: unknown,
  passwort: string,
  innen?: { art?: unknown; version?: unknown },
): Promise<Uint8Array> {
  const salt = randomBytes(32);
  const key = await deriveTestKey(passwort, salt);
  const klartext = new TextEncoder().encode(
    JSON.stringify({ art: 'msm-vault-backup', version: 1, ...innen, eintraege }),
  );
  const nonce = randomBytes(12);
  const chiffrat = await aesGcmEncrypt(key, nonce, klartext);
  const kopf = new TextEncoder().encode(`${VAULT_BACKUP_MAGIC} ${bytesToBase64(salt)}\n`);
  const frame = new Uint8Array(4 + nonce.length + chiffrat.length);
  new DataView(frame.buffer).setUint32(0, nonce.length + chiffrat.length);
  frame.set(nonce, 4);
  frame.set(chiffrat, 4 + nonce.length);
  const out = new Uint8Array(kopf.length + frame.length);
  out.set(kopf, 0);
  out.set(frame, kopf.length);
  return out;
}

/** Baut eine .msmvault-Datei im v2-Format (MSMBKP2 + 64 KiB Frames + 41B AAD). */
async function baueTresorBackupV2(
  eintraege: Record<string, unknown>[],
  passwort: string,
  options?: { anzahl?: number; version?: number; art?: string },
): Promise<Uint8Array> {
  const salt = randomBytes(32);
  const key = await deriveTestKey(passwort, salt);
  const kopf = new TextEncoder().encode(`${VAULT_BACKUP_MAGIC_V2} ${bytesToBase64(salt)}\n`);
  const contextHash = await sha256Bytes(kopf);
  const klartext = new TextEncoder().encode(
    JSON.stringify({
      art: options?.art ?? 'msm-vault-backup',
      version: options?.version ?? 2,
      anzahl: options?.anzahl ?? eintraege.length,
      eintraege,
    }),
  );
  const teile: Uint8Array[] = [kopf, STREAM_MAGIC_V2];
  const chunkSize = 64 * 1024;
  for (let ab = 0, idx = 0; ab < klartext.length || idx === 0; ab += chunkSize, idx += 1) {
    const ende = Math.min(klartext.length, ab + chunkSize);
    const isFinal = ende >= klartext.length;
    const nonce = randomBytes(12);
    const chiffrat = await aesGcmEncrypt(
      key,
      nonce,
      klartext.subarray(ab, ende),
      buildAad41(idx, isFinal, contextHash),
    );
    const len = new Uint8Array(4);
    new DataView(len.buffer).setUint32(0, nonce.length + chiffrat.length);
    teile.push(len, nonce, chiffrat);
    if (isFinal) break;
  }
  const gesamt = teile.reduce((n, t) => n + t.length, 0);
  const out = new Uint8Array(gesamt);
  let pos = 0;
  for (const t of teile) {
    out.set(t, pos);
    pos += t.length;
  }
  return out;
}

describe('vaultBackup', () => {
  it('erkennt und entschlüsselt ein Tresor-Backup der Haupt-App', async () => {
    const daten = await baueTresorBackup([{ id: 'a', service: 'Mail', username: 'u' }], 'altes-passwort-123');
    expect(istTresorBackup(daten)).toBe(true);
    const gelesen = await entschluesseleTresorBackup(daten, 'altes-passwort-123');
    expect(gelesen).toEqual([{ id: 'a', service: 'Mail', username: 'u' }]);
  });

  it('falsches Passwort scheitert, Panel-Backup wird nicht als Tresor erkannt', async () => {
    const daten = await baueTresorBackup([{ id: 'a' }], 'altes-passwort-123');
    await expect(entschluesseleTresorBackup(daten, 'falsch-falsch-falsch')).rejects.toThrow();
    expect(istTresorBackup(new Uint8Array([0x1f, 0x8b, 1, 2, 3]))).toBe(false);
  });

  it('weist fremde Art und unbekannte Version ab, auch mit Einträgen', async () => {
    const passwort = 'altes-passwort-123';
    const fremd = await baueTresorBackup([{ id: 'a' }], passwort, { art: 'msm-panel-backup' });
    await expect(entschluesseleTresorBackup(fremd, passwort)).rejects.toThrow('not a vault backup');
    const neu = await baueTresorBackup([{ id: 'a' }], passwort, { version: 2 });
    await expect(entschluesseleTresorBackup(neu, passwort)).rejects.toThrow('not a vault backup');
    const ohne = await baueTresorBackup([{ id: 'a' }], passwort, { art: undefined, version: undefined });
    await expect(entschluesseleTresorBackup(ohne, passwort)).rejects.toThrow('not a vault backup');
  });

  it('entschlüsselt echten Test-Vektor aus tresorBackup (Cross-Package Kompatibilität)', async () => {
    const vectorB64 =
      'TVNNLVZBVUxULUJBQ0tVUC12MSBJYUM0YnpDaHpEdUJJcUphYllsd2cvcDZkUFFUWXh2OUFicEVGQzhER0pvPQoAAACVb27w64zYj7wLvA0hMo5nPcFjKeIqtc1BJESJCwQsAYBjhQv6L13xZjqSi74cZI3GdLzt+B/4l58DGGtl4mhSC7DvljHBE3LzHY0T9cZbjjqDmmTzrpqGtZeAPgktRqv2jSDgsxORjh5fHC3e9S/jFyk389gtIxnCZ1UlhSF/5iZYnKprQgM+a3rpZ1RIai7qYO9LAL8=';
    const daten = base64ToBytes(vectorB64);
    expect(istTresorBackup(daten)).toBe(true);
    const eintraege = await entschluesseleTresorBackup(daten, 'altes-passwort-123');
    expect(eintraege).toEqual([{ id: 'a', service: 'Mail' }]);
  });

  it('entschlüsselt mehrstufige v2-Tresor-Backups (>64 KiB) über mehrere Frames', async () => {
    const gross = Array.from({ length: 400 }, (_, i) => ({
      id: `item-${i}`,
      service: `Dienst-${i}`,
      note: 'x'.repeat(240),
    }));
    const daten = await baueTresorBackupV2(gross, 'starkes-passwort-2026');
    expect(istTresorBackup(daten)).toBe(true);
    const gelesen = await entschluesseleTresorBackup(daten, 'starkes-passwort-2026');
    expect(gelesen).toEqual(gross);
  });

  it('weist Manipulationen an Header, Frame-Reihenfolge, Kürzung, Anhang oder anzahl in v2 ab', async () => {
    const gross = Array.from({ length: 350 }, (_, i) => ({
      id: `item-${i}`,
      note: 'y'.repeat(260),
    }));
    const pw = 'starkes-passwort-2026';
    const daten = await baueTresorBackupV2(gross, pw);
    const nl = daten.indexOf(0x0a);
    const streamStart = nl + 1;
    const f0Start = streamStart + 8;
    const dv = new DataView(daten.buffer, daten.byteOffset, daten.byteLength);
    const f0Len = 4 + dv.getUint32(f0Start);
    const f1Start = f0Start + f0Len;
    const f1Len = 4 + dv.getUint32(f1Start);

    // 1. Header-Salt-Manipulation (v2-AAD schlägt fehl)
    const kopfManipuliert = daten.slice();
    kopfManipuliert[20] ^= 0x01;
    await expect(entschluesseleTresorBackup(kopfManipuliert, pw)).rejects.toThrow();

    // 2. Frame-Reihenfolge getauscht
    const getauscht = daten.slice();
    getauscht.set(daten.subarray(f1Start, f1Start + f1Len), f0Start);
    getauscht.set(daten.subarray(f0Start, f0Start + f0Len), f0Start + f1Len);
    await expect(entschluesseleTresorBackup(getauscht, pw)).rejects.toThrow();

    // 3. Frame dupliziert
    const dupliziert = new Uint8Array(daten.length + f0Len);
    dupliziert.set(daten.subarray(0, f0Start + f0Len), 0);
    dupliziert.set(daten.subarray(f0Start, f0Start + f0Len), f0Start + f0Len);
    dupliziert.set(daten.subarray(f0Start + f0Len), f0Start + f0Len * 2);
    await expect(entschluesseleTresorBackup(dupliziert, pw)).rejects.toThrow();

    // 4. Truncation vor dem letzten Frame
    const gekuerzt = daten.subarray(0, f1Start);
    await expect(entschluesseleTresorBackup(gekuerzt, pw)).rejects.toThrow(/missing final frame/);

    // 5. Trailing Bytes nach dem letzten Frame
    const anhang = new Uint8Array(daten.length + 10);
    anhang.set(daten, 0);
    await expect(entschluesseleTresorBackup(anhang, pw)).rejects.toThrow(/unexpected data after final frame/);

    // 6. Downgrade von v2-Header auf ungerahmten v1-Body ohne MSMBKP2\n
    const kopfBytes = daten.subarray(0, streamStart);
    const key = await deriveTestKey(pw, base64ToBytes(new TextDecoder().decode(daten.subarray(0, nl)).split(' ')[1]));
    const nonce = randomBytes(12);
    const plain = new TextEncoder().encode(JSON.stringify({ art: 'msm-vault-backup', version: 2, anzahl: 1, eintraege: [{ id: 'a' }] }));
    const enc = await aesGcmEncrypt(key, nonce, plain);
    const downgrade = new Uint8Array(kopfBytes.length + 4 + nonce.length + enc.length);
    downgrade.set(kopfBytes, 0);
    new DataView(downgrade.buffer).setUint32(kopfBytes.length, nonce.length + enc.length);
    downgrade.set(nonce, kopfBytes.length + 4);
    downgrade.set(enc, kopfBytes.length + 4 + nonce.length);
    await expect(entschluesseleTresorBackup(downgrade, pw)).rejects.toThrow(/missing v2 stream header/);

    // 7. manipulate anzahl
    const badAnzahl = await baueTresorBackupV2([{ id: 'x' }], pw, { anzahl: 2 });
    await expect(entschluesseleTresorBackup(badAnzahl, pw)).rejects.toThrow(/count mismatch/);

    // 8. Bei Fehler im 2. Frame werden bereits entschlüsselte Frame-Puffer im finally gewischt.
    const badSecondFrame = daten.slice();
    badSecondFrame[f1Start + 4 + 12 + 2] ^= 0xff;
    const wipedLengths: number[] = [];
    const origFill = Uint8Array.prototype.fill;
    Uint8Array.prototype.fill = function (this: Uint8Array, value: number, ...rest: number[]) {
      if (value === 0 && this.length > 100) wipedLengths.push(this.length);
      return origFill.apply(this, [value, ...rest] as [number, number?, number?]);
    } as typeof Uint8Array.prototype.fill;
    try {
      await expect(entschluesseleTresorBackup(badSecondFrame, pw)).rejects.toThrow();
    } finally {
      Uint8Array.prototype.fill = origFill;
    }
    expect(wipedLengths.some((n) => n === 64 * 1024)).toBe(true);
  });
});
