import { useFocusEffect } from "expo-router";
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { messageFrom } from "./monitoring";

type Loader<T> = (signal: AbortSignal) => Promise<T>;
type Snapshot<T> = { load: Loader<T>; revision: number; data?: T; error?: string };

export function useFocusData<T>(load: Loader<T>) {
  const [revision, refresh] = useReducer((previous: number) => previous + 1, 0);
  const [snapshot, setSnapshot] = useState<Snapshot<T>>();
  const focusedOnce = useRef(false);

  useFocusEffect(useCallback(() => {
    if (focusedOnce.current) refresh();
    focusedOnce.current = true;
  }, []));

  // Initial data is needed on mount, even while the router is establishing focus.
  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then((data) => {
      if (!controller.signal.aborted) setSnapshot({ load, revision, data });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) {
        setSnapshot((previous) => ({
          load,
          revision,
          error: messageFrom(error),
          data: previous?.load === load ? previous.data : undefined,
        }));
      }
    });
    return () => controller.abort();
  }, [load, revision]);

  const current = snapshot?.load === load ? snapshot : undefined;
  const loading = current?.revision !== revision;
  return { data: current?.data, error: loading ? undefined : current.error, loading, refresh };
}
