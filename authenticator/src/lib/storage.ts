// Linked accounts, one per (hub, app, user) the phone is registered with. Everything is kept in
// expo-secure-store (Keychain / Keystore-encrypted) because it includes the TOTP secret.
import * as SecureStore from "expo-secure-store";

import type { TotpConfig } from "./crypto";
import { STORE_OPTIONS, type KeyRef } from "./keys";

export type PushProvider = "fcm" | "apns" | "none";

export interface Account {
  /** Local id; also names the key. */
  id: string;
  deviceId: string;
  /** Hub base URL without a trailing slash, e.g. https://otp.example.com */
  hub: string;
  appId: string;
  appName: string;
  userRef: string;
  key: KeyRef;
  pushProvider: PushProvider;
  pushToken: string | null;
  totp: TotpConfig | null;
  linkedAt: number;
  /** Set when the hub reports that this phone was removed (from the dashboard or another app). */
  removedByHub?: boolean;
}

const INDEX_KEY = "mt.accounts";
const accountKey = (id: string) => `mt.account.${id}`;

async function readIndex(): Promise<string[]> {
  const raw = await SecureStore.getItemAsync(INDEX_KEY, STORE_OPTIONS);
  if (!raw) return [];
  try {
    const ids = JSON.parse(raw);
    return Array.isArray(ids) ? ids.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

async function writeIndex(ids: string[]): Promise<void> {
  await SecureStore.setItemAsync(INDEX_KEY, JSON.stringify(ids), STORE_OPTIONS);
}

export async function loadAccounts(): Promise<Account[]> {
  const ids = await readIndex();
  const accounts: Account[] = [];
  for (const id of ids) {
    const raw = await SecureStore.getItemAsync(accountKey(id), STORE_OPTIONS);
    if (!raw) continue;
    try {
      accounts.push(JSON.parse(raw) as Account);
    } catch {
      // A corrupt record is skipped rather than blocking every other account.
    }
  }
  return accounts.sort((a, b) => a.linkedAt - b.linkedAt);
}

export async function saveAccount(account: Account): Promise<void> {
  await SecureStore.setItemAsync(accountKey(account.id), JSON.stringify(account), STORE_OPTIONS);
  const ids = await readIndex();
  if (!ids.includes(account.id)) await writeIndex([...ids, account.id]);
}

export async function deleteAccount(id: string): Promise<void> {
  await SecureStore.deleteItemAsync(accountKey(id), STORE_OPTIONS);
  await writeIndex((await readIndex()).filter((v) => v !== id));
}

export async function findAccountByDeviceId(deviceId: string): Promise<Account | undefined> {
  return (await loadAccounts()).find((a) => a.deviceId === deviceId);
}
