// Protocol crypto shared with the hub (hub/hub/crypto.py). The private key itself lives in
// ./keys.ts; this file only needs "sign these bytes" and "ECDH with this point" from it.
import { gcm } from "@noble/ciphers/aes.js";
import { hkdf } from "@noble/hashes/hkdf.js";
import { hmac } from "@noble/hashes/hmac.js";
import { sha1 } from "@noble/hashes/legacy.js";
import { sha256 } from "@noble/hashes/sha2.js";

import { fromBase32, fromBase64, toHex, utf8Decode, utf8Encode } from "./encoding";

export const SIGNATURE_PREAMBLE = "MT-OTP-DEVICE-V1";
export const SEAL_ALG = "ECDH-P256+HKDF-SHA256+A256GCM";
const SEAL_INFO = utf8Encode("mt-otp-hub/v1/device-seal");

/** The exact bytes a device signs for each hub request. */
export function signingString(
  method: string,
  path: string,
  timestamp: string,
  nonce: string,
  deviceId: string | null,
  body: Uint8Array,
): Uint8Array {
  return utf8Encode(
    [SIGNATURE_PREAMBLE, method.toUpperCase(), path, timestamp, nonce, deviceId ?? "-", toHex(sha256(body))].join("\n"),
  );
}

export interface SealedBox {
  alg: string;
  epk: string;
  nonce: string;
  ct: string;
  aad: string;
}

/** Computes the raw ECDH shared secret (32-byte x-coordinate) with an ephemeral public key. */
export type Agree = (ephemeralPublicKey: Uint8Array) => Promise<Uint8Array>;

/**
 * Opens a box the hub sealed for this device. `expectedAad` binds the box to its purpose
 * (a code for one request, or this device's TOTP secret), so a box cannot be replayed elsewhere.
 */
export async function openSealed(sealed: SealedBox, agree: Agree, expectedAad: string): Promise<string> {
  if (sealed.alg !== SEAL_ALG) throw new Error(`Unsupported seal algorithm: ${sealed.alg}`);
  if (sealed.aad !== expectedAad) throw new Error("Sealed box is not addressed to this request");
  const epk = fromBase64(sealed.epk);
  if (epk.length !== 65 || epk[0] !== 4) throw new Error("Sealed box has an invalid ephemeral key");
  const shared = await agree(epk);
  const key = hkdf(sha256, shared, undefined, SEAL_INFO, 32);
  const plain = gcm(key, fromBase64(sealed.nonce), utf8Encode(sealed.aad)).decrypt(fromBase64(sealed.ct));
  shared.fill(0);
  key.fill(0);
  return utf8Decode(plain);
}

export interface TotpConfig {
  secret: string; // base32, as the hub sends it
  period: number;
  digits: number;
  algorithm: string;
}

/** RFC 6238 TOTP (HMAC-SHA1, the hub's configuration). */
export function totp(config: TotpConfig, unixSeconds: number): string {
  if (config.algorithm.toUpperCase() !== "SHA1") throw new Error(`Unsupported TOTP algorithm: ${config.algorithm}`);
  const counter = Math.floor(unixSeconds / config.period);
  const msg = new Uint8Array(8);
  // Counter as a 64-bit big-endian integer (JS bit ops are 32-bit, so split it).
  const high = Math.floor(counter / 2 ** 32);
  const low = counter >>> 0;
  new DataView(msg.buffer).setUint32(0, high);
  new DataView(msg.buffer).setUint32(4, low);
  const mac = hmac(sha1, fromBase32(config.secret), msg);
  const offset = mac[mac.length - 1] & 0x0f;
  const binary =
    ((mac[offset] & 0x7f) << 24) | (mac[offset + 1] << 16) | (mac[offset + 2] << 8) | mac[offset + 3];
  return String(binary % 10 ** config.digits).padStart(config.digits, "0");
}

/** Seconds left in the current TOTP step. */
export function totpRemaining(config: TotpConfig, unixSeconds: number): number {
  return config.period - (Math.floor(unixSeconds) % config.period);
}

export function randomNonce(bytes: Uint8Array): string {
  return toHex(bytes);
}
