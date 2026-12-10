import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { FINAL_STATUSES } from "./format";

const POLL_MS = 1500;

/** Loads one inspection and keeps polling while it is PENDING/PROCESSING. */
export function useInspection(id, onError) {
  const [inspection, setInspection] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (!id) {
      setInspection(null);
      return undefined;
    }
    let active = true;
    let timer;
    const load = async () => {
      try {
        const data = await api.inspection(id);
        if (!active) return;
        setInspection(data);
        if (!FINAL_STATUSES.has(data.status)) timer = setTimeout(load, POLL_MS);
      } catch (err) {
        if (active) onError?.(err.message);
      }
    };
    load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [id, reloadKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const update = useCallback((updated) => {
    setInspection(updated);
    setReloadKey((k) => k + 1); // restart polling (e.g. after retry)
  }, []);

  return [inspection, update];
}
