// @noble/* reads randomness from globalThis.crypto.getRandomValues, which Hermes may not provide.
import { getRandomValues } from "expo-crypto";

const scope = globalThis as { crypto?: { getRandomValues?: unknown } };
if (typeof scope.crypto?.getRandomValues !== "function") {
  const crypto = Object.assign(Object.create(scope.crypto ?? null) as object, { getRandomValues });
  try {
    Object.defineProperty(globalThis, "crypto", { value: crypto, configurable: true, writable: true });
  } catch {
    // Read-only global: the app passes its own random bytes to noble where it needs them.
  }
}
