import { requireOptionalNativeModule } from "expo";

export interface GeneratedKey {
  /** Uncompressed P-256 point (65 bytes), base64. */
  publicKey: string;
  /** Where the private key lives: "strongbox", "tee", "keystore-software", "secure-enclave" or "keychain". */
  security: string;
}

export interface MtDeviceKeysNative {
  /** False on Android 11 and older, which cannot run ECDH inside the Keystore. */
  isSupported(): boolean;
  hasKey(alias: string): boolean;
  generateKey(alias: string): Promise<GeneratedKey>;
  /** ECDSA P-256 / SHA-256 over the base64 message; returns a DER signature, base64. */
  sign(alias: string, message: string): Promise<string>;
  /** Raw ECDH shared secret (x-coordinate) with an uncompressed peer point, base64. */
  agree(alias: string, peerPublicKey: string): Promise<string>;
  deleteKey(alias: string): Promise<void>;
}

/** `null` in Expo Go and on web, where the native module is not compiled in. */
const MtDeviceKeys = requireOptionalNativeModule<MtDeviceKeysNative>("MtDeviceKeys");

export default MtDeviceKeys;
