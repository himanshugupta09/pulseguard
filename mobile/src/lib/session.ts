import { useEffect, useState } from "react";
import { getToken, onTokenChange } from "./storage";

export function useSessionToken() {
  const [session, setSession] = useState<{ token?: string | null; revision: number }>({ revision: 0 });
  useEffect(() => {
    let active = true;
    const setSessionToken = (token: string | null) => {
      setSession((current) => current.token === token ? current : { token, revision: current.revision + 1 });
    };
    const unsubscribe = onTokenChange(setSessionToken);
    void getToken().then((stored) => {
      if (active) setSessionToken(stored);
    });
    return () => {
      active = false;
      unsubscribe();
    };
  }, []);
  return session;
}
