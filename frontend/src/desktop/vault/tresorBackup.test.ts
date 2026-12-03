// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { base64ToBytes } from '@msdis/shield/core'
import { BACKUP_MAGIC_V2, erstelleBackupBytes, leseBackupBytes } from './tresorBackup'

describe('tresorBackup', () => {
  it('schreibt und liest mehrteilige v2-Backups (>64 KiB) fehlerfrei', async () => {
    const eintraege = Array.from({ length: 420 }, (_, i) => ({
      id: `id-${i}`,
      service: `Dienst ${i}`,
      notes: 'Z'.repeat(240),
    }))
    const bytes = await erstelleBackupBytes(eintraege, 'altes-master-passwort')
    const header = new TextDecoder().decode(bytes.subarray(0, bytes.indexOf(0x0a)))
    expect(header.startsWith(`${BACKUP_MAGIC_V2} `)).toBe(true)

    const gelesen = await leseBackupBytes(bytes, 'altes-master-passwort')
    expect(gelesen).toEqual(eintraege)
  }, 60_000)

  it('liest Legacy-v1-Backups weiterhin abwärtskompatibel', async () => {
    const vectorB64 =
      'TVNNLVZBVUxULUJBQ0tVUC12MSBJYUM0YnpDaHpEdUJJcUphYllsd2cvcDZkUFFUWXh2OUFicEVGQzhER0pvPQoAAACVb27w64zYj7wLvA0hMo5nPcFjKeIqtc1BJESJCwQsAYBjhQv6L13xZjqSi74cZI3GdLzt+B/4l58DGGtl4mhSC7DvljHBE3LzHY0T9cZbjjqDmmTzrpqGtZeAPgktRqv2jSDgsxORjh5fHC3e9S/jFyk389gtIxnCZ1UlhSF/5iZYnKprQgM+a3rpZ1RIai7qYO9LAL8='
    const eintraege = await leseBackupBytes(base64ToBytes(vectorB64), 'altes-passwort-123')
    expect(eintraege).toEqual([{ id: 'a', service: 'Mail' }])
  }, 60_000)

  it('lehnt manipulierte Header, getauschte/duplizierte/gekürzte Frames und Anhang ab', async () => {
    const eintraege = Array.from({ length: 360 }, (_, i) => ({ id: `x-${i}`, pad: 'A'.repeat(250) }))
    const pw = 'starkes-backup-pw'
    const bytes = await erstelleBackupBytes(eintraege, pw)
    const nl = bytes.indexOf(0x0a)
    const f0 = nl + 1 + 8
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    const f0Len = 4 + dv.getUint32(f0)
    const f1 = f0 + f0Len
    const f1Len = 4 + dv.getUint32(f1)

    const badHdr = bytes.slice()
    badHdr[25] ^= 1
    await expect(leseBackupBytes(badHdr, pw)).rejects.toThrow()

    const swapped = bytes.slice()
    swapped.set(bytes.subarray(f1, f1 + f1Len), f0)
    swapped.set(bytes.subarray(f0, f0 + f0Len), f0 + f1Len)
    await expect(leseBackupBytes(swapped, pw)).rejects.toThrow()

    const dup = new Uint8Array(bytes.length + f0Len)
    dup.set(bytes.subarray(0, f1), 0)
    dup.set(bytes.subarray(f0, f1), f1)
    dup.set(bytes.subarray(f1), f1 + f0Len)
    await expect(leseBackupBytes(dup, pw)).rejects.toThrow()

    await expect(leseBackupBytes(bytes.subarray(0, f1), pw)).rejects.toThrow()

    const trailing = new Uint8Array(bytes.length + 8)
    trailing.set(bytes, 0)
    await expect(leseBackupBytes(trailing, pw)).rejects.toThrow()

    // Bei manipuliertem 2. Frame werden bereits entschlüsselte Frame-Puffer im finally genullt.
    const badSecondFrame = bytes.slice()
    badSecondFrame[f1 + 4 + 12 + 2] ^= 0xff
    const gewischteLaengen: number[] = []
    const origFill = Uint8Array.prototype.fill
    const fillSpy = function (this: Uint8Array, value: number, ...rest: number[]) {
      if (value === 0 && this.length > 100) gewischteLaengen.push(this.length)
      return origFill.apply(this, [value, ...rest] as [number, number?, number?])
    }
    Uint8Array.prototype.fill = fillSpy as typeof Uint8Array.prototype.fill
    try {
      await expect(leseBackupBytes(badSecondFrame, pw)).rejects.toThrow()
    } finally {
      Uint8Array.prototype.fill = origFill
    }
    expect(gewischteLaengen.some((n) => n === 64 * 1024)).toBe(true)
  }, 60_000)

  it('lehnt falsches Passwort, leere Einträge im Randfall, fehlerhafte Header und v2->v1-Downgrade ab', async () => {
    // Leeres Array [] als Grenzfall im v2-Format (genau ein Final-Frame)
    const leerBytes = await erstelleBackupBytes([], 'randfall-pw')
    expect(await leseBackupBytes(leerBytes, 'randfall-pw')).toEqual([])

    // Falsches Passwort im v2-Format -> Fehler
    await expect(leseBackupBytes(leerBytes, 'falsches-pw')).rejects.toThrow()

    // Fehlerhafte Header (ohne Zeilenumbruch, falsche Magie, kaputtes Salt, Extra-Token)
    const enc = new TextEncoder()
    await expect(leseBackupBytes(enc.encode(`${BACKUP_MAGIC_V2} AAAA`), 'randfall-pw')).rejects.toThrow()
    await expect(leseBackupBytes(enc.encode('MSM-VAULT-BACKUP-v99 AAAA\nMSMBKP2\n'), 'randfall-pw')).rejects.toThrow()
    await expect(leseBackupBytes(enc.encode(`${BACKUP_MAGIC_V2} !!!\nMSMBKP2\n`), 'randfall-pw')).rejects.toThrow()
    await expect(leseBackupBytes(enc.encode(`${BACKUP_MAGIC_V2} AAAA extra\nMSMBKP2\n`), 'randfall-pw')).rejects.toThrow()

    // Downgrade: v2-Header, aber ohne MSMBKP2\n-Stream-Header
    const nl = leerBytes.indexOf(0x0a)
    const ohneStreamMagic = new Uint8Array(nl + 1 + 16)
    ohneStreamMagic.set(leerBytes.subarray(0, nl + 1), 0)
    ohneStreamMagic.set(new TextEncoder().encode('KEIN_V2_STREAM!!'), nl + 1)
    await expect(leseBackupBytes(ohneStreamMagic, 'randfall-pw')).rejects.toThrow()

    // Ungueltige Frame-Laenge (kleiner als NONCE_LEN + TAG_LEN = 28 Byte)
    const zuKleinFrame = leerBytes.slice(0, nl + 1 + 8 + 4 + 10)
    new DataView(zuKleinFrame.buffer, zuKleinFrame.byteOffset, zuKleinFrame.byteLength).setUint32(nl + 1 + 8, 10)
    await expect(leseBackupBytes(zuKleinFrame, 'randfall-pw')).rejects.toThrow()
  }, 60_000)
})
