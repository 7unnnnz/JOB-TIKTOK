"use client";

import { useEffect, useRef } from "react";

/**
 * Custom polling hook có AbortController, inFlight guard, mounted guard và tự tạm dừng khi tab trình duyệt bị ẩn.
 */
export function usePolling(
  callback: (signal: AbortSignal) => Promise<void> | void,
  intervalMs: number,
  enabled: boolean = true,
  immediate: boolean = false
) {
  const cbRef = useRef(callback);
  cbRef.current = callback;

  useEffect(() => {
    if (!enabled || intervalMs <= 0) return;

    let mounted = true;
    let inFlight = false;
    let activeController: AbortController | null = null;

    const run = async () => {
      if (!mounted || inFlight) return;
      if (typeof document !== "undefined" && document.hidden) return;
      inFlight = true;
      const controller = new AbortController();
      activeController = controller;
      try {
        await cbRef.current(controller.signal);
      } catch {
        // ignore transient polling / abort errors
      } finally {
        if (activeController === controller) {
          activeController = null;
        }
        inFlight = false;
      }
    };

    if (immediate) {
      run();
    }

    const timer = setInterval(run, intervalMs);
    const onVisible = () => {
      if (typeof document !== "undefined" && !document.hidden) {
        run();
      }
    };
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", onVisible);
    }

    return () => {
      mounted = false;
      clearInterval(timer);
      if (activeController) {
        activeController.abort();
      }
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", onVisible);
      }
    };
  }, [intervalMs, enabled, immediate]);
}
