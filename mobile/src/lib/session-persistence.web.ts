import AsyncStorage from "@react-native-async-storage/async-storage";
import { storageKey } from "./api-config";

export async function readSession(): Promise<string | null> {
  await AsyncStorage.removeItem("@pulseguard/access-token").catch(() => undefined);
  return AsyncStorage.getItem(storageKey);
}

export async function writeSession(value: string | null) {
  if (value === null) await AsyncStorage.removeItem(storageKey);
  else await AsyncStorage.setItem(storageKey, value);
}

export function watchSession(listener: (value: string | null) => void) {
  if (typeof window === "undefined") return () => undefined;
  const onStorage = (event: StorageEvent) => {
    if (event.key === storageKey || event.key === null) listener(event.newValue);
  };
  window.addEventListener("storage", onStorage);
  return () => window.removeEventListener("storage", onStorage);
}
