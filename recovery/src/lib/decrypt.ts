/**
 * DIS decryption logic for MSM backup `.enc` files.
 *
 * Uses @msdis/shield (Defensive Integration Shield) for all cryptography:
 * - Argon2id key derivation (password + salt -> 256-bit AES key)
 * - AES-256-GCM frame-by-frame decryption
 *
 * The `.enc` frame format (matches the MSM DIS Sidecar `encrypt-stream`):
 * ```
 * [Frame 1]
 *   [4 bytes: frame_length (big-endian uint32)]   // 12 + len(ciphertext||tag)
 *   [12 bytes: nonce]
 *   [frame_length - 12 bytes: ciphertext + 16-byte auth tag]
 * [Frame 2]
 *   ...
 * ```
 *
 * Each frame is independently encrypted with its own random 12-byte nonce and
 * authenticated by a 16-byte AES-GCM tag. The stream is self-delimiting: the
 * decryptor reads 4 bytes of length, then `frame_length` bytes, until EOF.
 *
 * Plaintext chunks are concatenated in order to reproduce the original tar.gz.
 */

import { argon2idRaw, importAesGcmKey } from '@msdis/shield/kdf';
import { aesGcmDecrypt } from '@msdis/shield/aead';

/** Argon2id parameters MUST match the MSM DIS Sidecar exactly. */
export const KDF_PARAMS = {
  memorySize: 131072, // 128 MiB
  iterations: 3,
  parallelism: 4,
  hashLength: 32, // 256-bit AES key
} as const;

/** Frame format constants. */
const FRAME_LEN_FIELD = 4; // big-endian uint32
const NONCE_LEN = 12; // AES-GCM 96-bit nonce
const TAG_LEN = 16; // AES-GCM auth tag (appended to ciphertext)
const STREAM_CHUNK = 64 * 1024;
const STREAM_MAGIC_V2 = new Uint8Array([0x4d, 0x53, 0x4d, 0x42, 0x4b, 0x50, 0x32, 0x0a]); // "MSMBKP2\n"

export interface DecryptFramesOptions {
  contextHash?: Uint8Array;
  maxFramePayload?: number;
  requireV2?: boolean;
}

function buildFrameAad(index: number, isFinal: boolean, contextHash?: Uint8Array): Uint8Array {
  const aad = new Uint8Array(9 + (contextHash?.length ?? 0));
  const view = new DataView(aad.buffer);
  view.setBigUint64(0, BigInt(index), false);
  aad[8] = isFinal ? 1 : 0;
  if (contextHash) {
    aad.set(contextHash, 9);
  }
  return aad;
}

function hasMagicV2(data: Uint8Array): boolean {
  if (data.length < STREAM_MAGIC_V2.length) {
    return false;
  }
  for (let i = 0; i < STREAM_MAGIC_V2.length; i++) {
    if (data[i] !== STREAM_MAGIC_V2[i]) {
      return false;
    }
  }
  return true;
}

/** Base64 -> Uint8Array decoder (browser-safe, no Buffer). */
function base64ToBytes(base64: string): Uint8Array {
  const bin = atob(base64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

/**
 * Derives a 256-bit AES-GCM CryptoKey from a backup password and a raw salt.
 *
 * Uses @msdis/shield `argon2idRaw` with the MSM parameters, then imports the
 * 32-byte raw output as a non-extractable AES-GCM key. The raw key buffer is
 * wiped (`.fill(0)`) immediately after import so it never lingers in memory.
 */
export async function deriveKey(
  password: string,
  salt: Uint8Array,
): Promise<CryptoKey> {
  const rawKey = await argon2idRaw({
    password,
    salt,
    ...KDF_PARAMS,
  });
  try {
    return await importAesGcmKey(rawKey);
  } finally {
    rawKey.fill(0); // wipe raw key material even if import throws
  }
}

/**
 * Frame-by-frame decryptor. Yields plaintext chunks in order.
 *
 * Throws a clear `Invalid frame format` error when:
 * - the 4-byte length field cannot be read (truncated input),
 * - `frameLength < 12` (cannot contain a nonce),
 * - the frame body extends past the end of the buffer (truncated frame),
 * - the ciphertext region is shorter than the 16-byte auth tag.
 *
 * Throws `Decryption failed` (via @msdis/shield `DisDecryptionError`) when
 * AES-GCM authentication fails (wrong key, tampered ciphertext, AAD mismatch).
 */
export async function* decryptFrames(
  data: Uint8Array,
  key: CryptoKey,
  onProgress?: (progress: number) => void,
  options?: DecryptFramesOptions,
): AsyncGenerator<Uint8Array> {
  const isV2 = hasMagicV2(data);
  if (options?.requireV2 && !isV2) {
    throw new Error('Invalid frame format: missing v2 stream header');
  }
  const version: 1 | 2 = isV2 ? 2 : 1;
  const maxFrameLen = NONCE_LEN + (options?.maxFramePayload ?? STREAM_CHUNK) + TAG_LEN + 64;
  let offset = version === 2 ? STREAM_MAGIC_V2.length : 0;
  let frameIndex = 0;
  let sawFinalFrame = false;
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength);

  while (offset < data.length) {
    if (sawFinalFrame) {
      throw new Error('Invalid frame format: unexpected data after final frame');
    }
    if (offset + FRAME_LEN_FIELD > data.length) {
      throw new Error('Invalid frame format: truncated frame length');
    }
    const frameLength = view.getUint32(offset);
    offset += FRAME_LEN_FIELD;

    if (frameLength < NONCE_LEN) {
      throw new Error('Invalid frame format: frame length too small for nonce');
    }
    if (frameLength > maxFrameLen) {
      throw new Error('Invalid frame format: frame length exceeds maximum');
    }
    if (offset + frameLength > data.length) {
      throw new Error('Invalid frame format: frame extends past end of data');
    }

    const nonce = data.subarray(offset, offset + NONCE_LEN);
    const ciphertext = data.subarray(offset + NONCE_LEN, offset + frameLength);
    offset += frameLength;

    if (ciphertext.length < TAG_LEN) {
      throw new Error('Invalid frame format: ciphertext shorter than auth tag');
    }

    if (version === 1) {
      yield await aesGcmDecrypt(key, nonce, ciphertext);
    } else {
      let plain: Uint8Array | null = null;
      try {
        plain = await aesGcmDecrypt(
          key,
          nonce,
          ciphertext,
          buildFrameAad(frameIndex, false, options?.contextHash),
        );
      } catch {
        plain = await aesGcmDecrypt(
          key,
          nonce,
          ciphertext,
          buildFrameAad(frameIndex, true, options?.contextHash),
        );
        sawFinalFrame = true;
      }
      frameIndex += 1;
      yield plain;
    }

    onProgress?.(offset / data.length);
  }

  if (version === 2 && !sawFinalFrame) {
    throw new Error('Invalid frame format: missing final frame');
  }
}

/** Error thrown for a structurally invalid (e.g. empty) `.enc` input. */
export class DecryptError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'DecryptError';
  }
}

/**
 * Progress update emitted by {@link decryptBackup}.
 * - `stage: 'deriving'`  – Argon2id key derivation (0 → 1)
 * - `stage: 'decrypting' – frame-by-frame AES-GCM decryption (0 → 1)
 */
export type DecryptProgress = { stage: 'deriving' | 'decrypting'; progress: number };

/**
 * Decrypts a complete MSM backup `.enc` file to the original tar.gz bytes.
 *
 * @param encryptedFile  raw bytes of the `.enc` file
 * @param password       backup password (utf-8 string)
 * @param saltBase64     base64-encoded salt (stored in the MSM database
 *                       panel_settings table under key `backup.salt`;
 *                       the salt itself is not sensitive)
 * @param onProgress     optional callback receiving {@link DecryptProgress}
 *                       updates so the UI can show a determinate bar.
 * @returns              the decrypted tar.gz bytes
 *
 * @throws {@link DecryptError} for empty/structurally invalid input.
 * @throws `DisDecryptionError` (from @msdis/shield) on wrong password / tamper.
 */
export async function decryptBackup(
  encryptedFile: Uint8Array,
  password: string,
  saltBase64: string,
  onProgress?: (update: DecryptProgress) => void,
): Promise<Uint8Array> {
  if (encryptedFile.length === 0) {
    throw new DecryptError('Die Datei ist leer oder ungültig.');
  }

  onProgress?.({ stage: 'deriving', progress: 0 });
  const salt = base64ToBytes(saltBase64);
  const key = await deriveKey(password, salt);
  onProgress?.({ stage: 'deriving', progress: 1 });

  const chunks: Uint8Array[] = [];
  let totalLength = 0;
  try {
    for await (const chunk of decryptFrames(encryptedFile, key, (p) => {
      onProgress?.({ stage: 'decrypting', progress: p });
    })) {
      chunks.push(chunk);
      totalLength += chunk.length;
    }

    const result = new Uint8Array(totalLength);
    let offset = 0;
    for (const chunk of chunks) {
      result.set(chunk, offset);
      offset += chunk.length;
    }
    return result;
  } finally {
    for (const chunk of chunks) {
      chunk.fill(0);
    }
  }
}
