import AsyncStorage from "@react-native-async-storage/async-storage";
import * as SecureStore from "expo-secure-store";
import { storageKey } from "./api-config";

export async function readSession(): Promise<string | null> {
  // Remove the plaintext session left by earlier versions of the app.
  await AsyncStorage.removeItem("@pulseguard/access-token").catch(() => undefined);
  return SecureStore.getItemAsync(storageKey);
}

export async function writeSession(value: string | null) {
  if (value === null) await SecureStore.deleteItemAsync(storageKey);
  else await SecureStore.setItemAsync(storageKey, value);
}

export function watchSession(_listener: (value: string | null) => void) {
  return () => undefined;
}
