import { Platform } from "react-native";

function isLoopback(host: string) {
  return host === "localhost" || host === "127.0.0.1" || host === "[::1]";
}

function readApiConfig(): { root: string; error?: never } | { root?: never; error: string } {
  try {
    const url = new URL(process.env.EXPO_PUBLIC_API_URL?.trim() || "http://localhost:8000");
    const path = url.pathname.replace(/\/+$/, "");
    if (
      !["https:", "http:"].includes(url.protocol) || url.username || url.password ||
      url.search || url.hash || (path !== "" && path !== "/api/v1")
    ) {
      return { error: "EXPO_PUBLIC_API_URL must be an HTTP(S) API origin." };
    }
    const web = Platform.OS === "web" && typeof window !== "undefined";
    const localWeb = web && isLoopback(window.location.hostname) && isLoopback(url.hostname);
    if (url.protocol !== "https:" && ((web && window.location.protocol === "https:" && !localWeb) || (!__DEV__ && !localWeb))) {
      return { error: "Set EXPO_PUBLIC_API_URL to an HTTPS origin for this build." };
    }
    return { root: `${url.origin}/api/v1` };
  } catch {
    return { error: "EXPO_PUBLIC_API_URL must be an HTTP(S) API origin." };
  }
}

export const apiConfig = readApiConfig();

// SecureStore keys accept alphanumeric characters, dots, hyphens, and underscores.
const originKey = Array.from(apiConfig.root ?? "unconfigured", (char) => char.charCodeAt(0).toString(16).padStart(2, "0")).join("");
export const storageKey = `pulseguard.session.${originKey}`;
