import { readSession, watchSession, writeSession } from "./session-persistence";

type Session = { token: string; expiresAt: number };
const listeners = new Set<(token: string | null) => void>();
let cached: Session | null | undefined;
let pendingWrite = Promise.resolve();
let timer: ReturnType<typeof setTimeout> | undefined;
let stopWatching: (() => void) | undefined;
let sessionExpired = false;

function deserialize(stored: string | null): Session | null {
  if (!stored) return null;
  try {
    const session: Partial<Session> | null = JSON.parse(stored);
    if (typeof session?.token !== "string" || !session.token ||
      typeof session.expiresAt !== "number" || !Number.isFinite(session.expiresAt)) return null;
    return { token: session.token, expiresAt: session.expiresAt };
  } catch {
    return null;
  }
}

function applySession(session: Session | null, expired = false) {
  cached = session;
  sessionExpired = expired;
  clearTimeout(timer);
  if (session) {
    timer = setTimeout(() => clearRejectedToken(session.token), Math.max(0, session.expiresAt - Date.now()));
  }
  listeners.forEach((listener) => listener(session?.token ?? null));
}

function persistSession(session: Session | null, expired = false) {
  // Serialize writes so a slow sign-in cannot restore storage after sign-out.
  pendingWrite = pendingWrite.then(() => writeSession(session === null ? null : JSON.stringify(session)).catch(() => undefined));
  applySession(session, expired);
  return pendingWrite;
}

export async function getToken(): Promise<string | null> {
  if (cached === undefined) {
    const stored = deserialize(await readSession().catch(() => null));
    if (cached === undefined) applySession(stored);
  }
  if (cached && cached.expiresAt <= Date.now()) clearRejectedToken(cached.token);
  return cached?.token ?? null;
}

export function setToken(token: null): Promise<void>;
export function setToken(token: string, expiresIn: number): Promise<void>;
export function setToken(token: string | null, expiresIn = 0): Promise<void> {
  return persistSession(token === null ? null : { token, expiresAt: Date.now() + expiresIn * 1000 });
}

export function clearRejectedToken(token: string) {
  if (cached?.token === token) void persistSession(null, true);
}

export function didSessionExpire() {
  return sessionExpired;
}

export function onTokenChange(listener: (token: string | null) => void) {
  listeners.add(listener);
  stopWatching ??= watchSession((stored) => {
    const session = deserialize(stored);
    const expired = session !== null && session.expiresAt <= Date.now();
    applySession(expired ? null : session, expired);
  });
  return () => {
    listeners.delete(listener);
    if (!listeners.size) {
      stopWatching?.();
      stopWatching = undefined;
    }
  };
}
