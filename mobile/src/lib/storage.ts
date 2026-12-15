import AsyncStorage from "@react-native-async-storage/async-storage";

const tokenKey = "@pulseguard/access-token";
const listeners = new Set<(token: string | null) => void>();
let cachedToken: string | null | undefined;
let pendingWrite = Promise.resolve();

export async function getToken(): Promise<string | null> {
  if (cachedToken === undefined) {
    const stored = await AsyncStorage.getItem(tokenKey).catch(() => null);
    if (cachedToken === undefined) cachedToken = stored;
  }
  return cachedToken;
}

export function setToken(token: string | null): Promise<void> {
  cachedToken = token;
  pendingWrite = pendingWrite.then(async () => {
    try {
      if (token === null) await AsyncStorage.removeItem(tokenKey);
      else await AsyncStorage.setItem(tokenKey, token);
    } catch {
      // Storage can be disabled by the browser. Keep this session in memory.
    }
  });
  listeners.forEach((listener) => listener(token));
  return pendingWrite;
}

export function clearRejectedToken(token: string) {
  if (cachedToken === token) void setToken(null);
}

export function onTokenChange(listener: (token: string | null) => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
