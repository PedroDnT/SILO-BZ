"use client";
import { useEffect, useState } from "react";
import { ApiError, fetchRows, type Result, type Row } from "./api";
import { useAuth } from "./auth";
import { VIA_SERVER } from "./config";

export interface ApiState<T> {
  data: Result<T> | null;
  error: ApiError | Error | null;
  loading: boolean;
}

// Session-wide memory cache, so moving between tabs and pages does not spend
// the visitor's per-minute requests twice on the same call.
const cache = new Map<string, Result<Row>>();

/** Fetch one API v2 path. Pass null to skip. Waits until auth is known. */
export function useApi<T = Row>(path: string | null, maxPages = 1): ApiState<T> {
  const { session, ready } = useAuth();
  // Server mode: the site's route holds the key, so no visitor token is sent.
  const token = VIA_SERVER ? null : (session?.access_token ?? null);
  const key = path ? `${token ? "u" : "a"}|${maxPages}|${path}` : null;
  const [done, setDone] = useState<{ key: string; error: ApiError | Error | null } | null>(null);

  useEffect(() => {
    if (!key || !path || !ready || cache.has(key)) return;
    const ctrl = new AbortController();
    fetchRows<T>(path, token, { maxPages, signal: ctrl.signal })
      .then((r) => {
        cache.set(key, r as unknown as Result<Row>);
        setDone({ key, error: null });
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) setDone({ key, error: e });
      });
    return () => ctrl.abort();
  }, [key, path, token, ready, maxPages]);

  if (!key) return { data: null, error: null, loading: false };
  const hit = cache.get(key) as unknown as Result<T> | undefined;
  if (hit) return { data: hit, error: null, loading: false };
  if (done?.key === key && done.error) return { data: null, error: done.error, loading: false };
  return { data: null, error: null, loading: true };
}

/** A stable empty list, so memoised charts do not rebuild on every render. */
export const NO_ROWS: Row[] = [];

/**
 * How far back a daily series can go for this visitor, and how many pages to
 * follow. Server mode (Pro key): 5 years, 1,000 rows a page. Signed in: 24
 * months, 100 rows a page. Anonymous: 50 rows a call, oldest first, so start
 * ~65 days back to reach today.
 */
export function useDailyWindow(): { from: string; pages: number; full: boolean; label: string } {
  const { session } = useAuth();
  const d = new Date();
  if (VIA_SERVER) {
    d.setFullYear(d.getFullYear() - 5);
    return { from: d.toISOString().slice(0, 10), pages: 2, full: true, label: "Last 5 years" };
  }
  if (session) {
    d.setMonth(d.getMonth() - 24);
    return { from: d.toISOString().slice(0, 10), pages: 6, full: true, label: "Last 24 months" };
  }
  d.setDate(d.getDate() - 65);
  return { from: d.toISOString().slice(0, 10), pages: 5, full: false, label: "About 2 months. Sign in for 24 months." };
}

export function daysAgo(n: number): string {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return d.toISOString().slice(0, 10);
}

export function today(): string {
  // UTC-3, as the API dates its days.
  return new Date(Date.now() - 3 * 3600_000).toISOString().slice(0, 10);
}
