// The per-account device key (design: "The app creates a key pair in the phone's secure storage
// (Android Keystore, iOS Secure Enclave). The private key never leaves the phone.")
//
// Preferred: the MtDeviceKeys native module, which keeps the key inside the Keystore / Secure
// Enclave so it can sign and run ECDH but never be read. Fallback (Android 11 and older, which
// cannot run ECDH inside the Keystore, or builds without the module): a software key held in
// expo-secure-store, which encrypts it with a Keystore/Keychain key and keeps it on this device.
import { p256 } from "@noble/curves/nist.js";
import { getRandomBytes } from "expo-crypto";
import * as SecureStore from "expo-secure-store";

import MtDeviceKeys from "../../modules/mt-device-keys";
import { fromBase64, fromHex, toBase64, toHex } from "./encoding";

export type KeyRef =
  | { kind: "native"; alias: string; security: string }
  | { kind: "software"; storeKey: string; security: "secure-store" };

/** Readable while locked after the first unlock (background acks), never backed up or migrated. */
export const STORE_OPTIONS: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY,
};

export interface NewKey {
  ref: KeyRef;
  /** Uncompressed P-256 point, 65 bytes. */
  publicKey: Uint8Array;
}

export async function createDeviceKey(localId: string): Promise<NewKey> {
  if (MtDeviceKeys?.isSupported()) {
    const alias = `mt-otp-${localId}`;
    const made = await MtDeviceKeys.generateKey(alias);
    return { ref: { kind: "native", alias, security: made.security }, publicKey: fromBase64(made.publicKey) };
  }
  const secretKey = p256.utils.randomSecretKey(getRandomBytes(48));
  const storeKey = `mt.sk.${localId}`;
  await SecureStore.setItemAsync(storeKey, toHex(secretKey), STORE_OPTIONS);
  const publicKey = p256.getPublicKey(secretKey, false);
  secretKey.fill(0);
  return { ref: { kind: "software", storeKey, security: "secure-store" }, publicKey };
}

async function softwareKey(ref: Extract<KeyRef, { kind: "software" }>): Promise<Uint8Array> {
  const hex = await SecureStore.getItemAsync(ref.storeKey, STORE_OPTIONS);
  if (!hex) throw new Error("This account's key is missing from the phone");
  return fromHex(hex);
}

/** ECDSA P-256 / SHA-256 signature (DER from the native module, raw r||s from software). */
export async function sign(ref: KeyRef, message: Uint8Array): Promise<Uint8Array> {
  if (ref.kind === "native") {
    if (!MtDeviceKeys) throw new Error("This build cannot use the phone's hardware key");
    return fromBase64(await MtDeviceKeys.sign(ref.alias, toBase64(message)));
  }
  const secretKey = await softwareKey(ref);
  try {
    return p256.sign(message, secretKey); // prehash SHA-256, low-S, compact r||s
  } finally {
    secretKey.fill(0);
  }
}

/** Raw ECDH shared secret (x-coordinate) with an ephemeral public key from a sealed box. */
export async function agree(ref: KeyRef, ephemeralPublicKey: Uint8Array): Promise<Uint8Array> {
  if (ref.kind === "native") {
    if (!MtDeviceKeys) throw new Error("This build cannot use the phone's hardware key");
    return fromBase64(await MtDeviceKeys.agree(ref.alias, toBase64(ephemeralPublicKey)));
  }
  const secretKey = await softwareKey(ref);
  try {
    return p256.getSharedSecret(secretKey, ephemeralPublicKey, true).slice(1);
  } finally {
    secretKey.fill(0);
  }
}

export async function destroyKey(ref: KeyRef): Promise<void> {
  if (ref.kind === "native") {
    await MtDeviceKeys?.deleteKey(ref.alias);
  } else {
    await SecureStore.deleteItemAsync(ref.storeKey, STORE_OPTIONS);
  }
}

export function describeKeyStorage(ref: KeyRef): string {
  switch (ref.security) {
    case "secure-enclave":
      return "Secure Enclave";
    case "strongbox":
      return "Android Keystore (StrongBox)";
    case "tee":
      return "Android Keystore (hardware)";
    case "keystore-software":
    case "keystore":
      return "Android Keystore";
    case "keychain":
      return "iOS Keychain";
    default:
      return "Encrypted app storage";
  }
}

export function newLocalId(): string {
  return toHex(getRandomBytes(16));
}
