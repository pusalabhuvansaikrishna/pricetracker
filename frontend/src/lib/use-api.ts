"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";

interface State<T> { path: string | null; data: T | null; error: ApiError | null }

/** Fetch JSON from the API and optionally refresh on an interval (paused while the tab is hidden). */
export function useApi<T>(path: string | null, refreshMs = 0) {
  const [state, setState] = useState<State<T>>({ path: null, data: null, error: null });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    const load = async () => {
      try {
        const data = await api.get<T>(path);
        if (!cancelled) setState({ path, data, error: null });
      } catch (e) {
        if (!cancelled) setState((s) => ({ path, data: s.path === path ? s.data : null, error: e instanceof ApiError ? e : new ApiError(0, String(e)) }));
      }
    };
    void load();
    const id = refreshMs ? setInterval(() => { if (document.visibilityState === "visible") void load(); }, refreshMs) : undefined;
    return () => { cancelled = true; if (id) clearInterval(id); };
  }, [path, refreshMs, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  const current = state.path === path;
  return {
    // keep showing the previous data while a new path loads (e.g. switching chart range)
    data: state.data,
    error: current ? state.error : null,
    loading: path !== null && !current,
    reload,
  };
}
