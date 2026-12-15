import { useEffect, useState } from "react";
import { getToken, onTokenChange } from "./storage";

export function useSessionToken() {
  const [token, setSessionToken] = useState<string | null>();
  useEffect(() => {
    let active = true;
    const unsubscribe = onTokenChange(setSessionToken);
    void getToken().then((stored) => {
      if (active) setSessionToken(stored);
    });
    return () => {
      active = false;
      unsubscribe();
    };
  }, []);
  return token;
}
