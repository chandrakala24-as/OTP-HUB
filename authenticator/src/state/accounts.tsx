import * as Notifications from "expo-notifications";
import { router } from "expo-router";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AppState, Platform } from "react-native";

import { pullCodes, type LiveCode } from "../lib/codes";
import { HubRequestError, hubNow, removeDevice, updateDevice } from "../lib/hub";
import { destroyKey } from "../lib/keys";
import { configureNotifications, otpPushFrom, providerFor } from "../lib/notifications";
import { deleteAccount, loadAccounts, saveAccount, type Account } from "../lib/storage";

// Accounts without push are checked this often while the app is open. Phones behind one office
// IP share the hub's per-IP device limit (600 requests/hour by default), so keep this modest.
const POLL_WITHOUT_PUSH_MS = 30_000;

interface AccountsState {
  ready: boolean;
  accounts: Account[];
  codes: LiveCode[];
  refreshing: boolean;
  /** Last problem per account id, shown on its card. */
  problems: Record<string, string | undefined>;
  refresh: (accountId?: string) => Promise<void>;
  addAccount: (account: Account) => void;
  /** Tells the hub to forget this phone (when it still can), then deletes the key and account. */
  removeAccount: (accountId: string) => Promise<{ remoteRemoved: boolean }>;
  dismissCode: (requestId: string) => void;
}

const AccountsContext = createContext<AccountsState | null>(null);

function describe(error: unknown): string {
  if (error instanceof HubRequestError) {
    if (error.code === "network") return error.message;
    if (error.status === 429) return "Too many requests right now. Try again in a minute.";
    if (error.code === "stale_request") return "Your phone's clock is wrong. Set it to automatic and try again.";
    if (error.code === "bad_signature") return "The server did not accept this phone's key. Link the account again.";
    return error.message;
  }
  return "Something went wrong while checking for codes.";
}

export function AccountsProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [codes, setCodes] = useState<LiveCode[]>([]);
  const [refreshing, setRefreshing] = useState(false);
  const [problems, setProblems] = useState<Record<string, string | undefined>>({});
  const accountsRef = useRef<Account[]>([]);
  // Codes the user closed with "Done"; the hub keeps them until they expire, so filter them out.
  const dismissed = useRef(new Set<string>());
  useEffect(() => {
    accountsRef.current = accounts;
  }, [accounts]);

  const replaceAccount = useCallback(async (next: Account) => {
    await saveAccount(next);
    setAccounts((list) => list.map((a) => (a.id === next.id ? next : a)));
  }, []);

  const refreshOne = useCallback(
    async (account: Account) => {
      if (account.removedByHub) return;
      try {
        const fresh = await pullCodes(account);
        setCodes((current) => {
          const others = current.filter((c) => c.accountId !== account.id);
          return [...others, ...fresh.filter((c) => !dismissed.current.has(c.requestId))];
        });
        setProblems((p) => ({ ...p, [account.id]: undefined }));
      } catch (error) {
        if (error instanceof HubRequestError && error.deviceRemoved) {
          await replaceAccount({ ...account, removedByHub: true });
          setCodes((current) => current.filter((c) => c.accountId !== account.id));
          setProblems((p) => ({ ...p, [account.id]: undefined }));
          return;
        }
        setProblems((p) => ({ ...p, [account.id]: describe(error) }));
      }
    },
    [replaceAccount],
  );

  const refresh = useCallback(
    async (accountId?: string) => {
      const targets = accountsRef.current.filter((a) => !accountId || a.id === accountId);
      if (targets.length === 0) return;
      setRefreshing(true);
      try {
        await Promise.all(targets.map(refreshOne));
      } finally {
        setRefreshing(false);
      }
    },
    [refreshOne],
  );

  // Keeps every account's push token current (tokens rotate; the hub must have the newest).
  const syncPushToken = useCallback(
    async (token: Notifications.DevicePushToken | null) => {
      const provider = token ? providerFor(token.type) : "none";
      const value = token && typeof token.data === "string" && provider !== "none" ? token.data : null;
      if (!value) return;
      for (const account of accountsRef.current) {
        if (account.removedByHub || (account.pushToken === value && account.pushProvider === provider)) continue;
        try {
          await updateDevice(account, { push_token: value, push_provider: provider });
          await replaceAccount({ ...account, pushToken: value, pushProvider: provider });
        } catch {
          // Retried on the next start or token change.
        }
      }
    },
    [replaceAccount],
  );

  // Start-up: load accounts, show waiting codes, and make sure the hub has the current token.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      await configureNotifications().catch(() => undefined);
      const stored = await loadAccounts();
      if (cancelled) return;
      accountsRef.current = stored;
      setAccounts(stored);
      setReady(true);
      await refresh();
      if (Platform.OS !== "web" && stored.length > 0) {
        const permission = await Notifications.getPermissionsAsync().catch(() => null);
        if (permission?.granted) {
          const token = await Notifications.getDevicePushTokenAsync().catch(() => null);
          await syncPushToken(token);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [refresh, syncPushToken]);

  useEffect(() => {
    const appState = AppState.addEventListener("change", (state) => {
      if (state === "active") void refresh();
    });
    const received = Notifications.addNotificationReceivedListener((notification) => {
      const push = otpPushFrom(notification.request.content.data);
      const account = push && accountsRef.current.find((a) => a.deviceId === push.deviceId);
      if (account) void refreshOne(account);
    });
    const tapped = Notifications.addNotificationResponseReceivedListener((response) => {
      if (otpPushFrom(response.notification.request.content.data)) {
        router.navigate("/");
        void refresh();
      }
    });
    const tokens = Notifications.addPushTokenListener((token) => void syncPushToken(token));
    return () => {
      appState.remove();
      received.remove();
      tapped.remove();
      tokens.remove();
    };
  }, [refresh, refreshOne, syncPushToken]);

  // Without push, check now and then while the app is open.
  const needsPolling = accounts.some((a) => a.pushProvider === "none" && !a.removedByHub);
  useEffect(() => {
    if (!needsPolling) return;
    const timer = setInterval(() => {
      if (AppState.currentState !== "active") return;
      for (const account of accountsRef.current) {
        if (account.pushProvider === "none" && !account.removedByHub) void refreshOne(account);
      }
    }, POLL_WITHOUT_PUSH_MS);
    return () => clearInterval(timer);
  }, [needsPolling, refreshOne]);

  // Drop codes once they expire.
  useEffect(() => {
    const timer = setInterval(() => {
      setCodes((current) => {
        const live = current.filter((c) => c.expiresAt > hubNow(c.hub));
        return live.length === current.length ? current : live;
      });
    }, 1000);
    return () => clearInterval(timer);
  }, []);

  const addAccount = useCallback((account: Account) => {
    setAccounts((list) => [...list.filter((a) => a.id !== account.id), account]);
    accountsRef.current = [...accountsRef.current.filter((a) => a.id !== account.id), account];
  }, []);

  const removeAccount = useCallback(async (accountId: string) => {
    const account = accountsRef.current.find((a) => a.id === accountId);
    if (!account) return { remoteRemoved: true };
    let remoteRemoved = Boolean(account.removedByHub);
    if (!remoteRemoved) {
      try {
        await removeDevice(account);
        remoteRemoved = true;
      } catch (error) {
        // Already gone on the hub counts as removed; anything else is reported to the user.
        if (error instanceof HubRequestError && (error.deviceRemoved || error.status === 404)) remoteRemoved = true;
        else throw error;
      }
    }
    await destroyKey(account.key).catch(() => undefined);
    await deleteAccount(account.id);
    setAccounts((list) => list.filter((a) => a.id !== accountId));
    setCodes((list) => list.filter((c) => c.accountId !== accountId));
    return { remoteRemoved };
  }, []);

  const dismissCode = useCallback((requestId: string) => {
    dismissed.current.add(requestId);
    setCodes((list) => list.filter((c) => c.requestId !== requestId));
  }, []);

  const value = useMemo(
    () => ({ ready, accounts, codes, refreshing, problems, refresh, addAccount, removeAccount, dismissCode }),
    [ready, accounts, codes, refreshing, problems, refresh, addAccount, removeAccount, dismissCode],
  );
  return <AccountsContext.Provider value={value}>{children}</AccountsContext.Provider>;
}

export function useAccounts(): AccountsState {
  const value = useContext(AccountsContext);
  if (!value) throw new Error("useAccounts must be used inside AccountsProvider");
  return value;
}

/** Re-renders every second; for countdowns. */
export function useTick(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return now;
}
