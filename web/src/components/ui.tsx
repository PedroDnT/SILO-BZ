"use client";
import type { ReactNode } from "react";
import type { ApiState } from "@/lib/useApi";
import { useAuth } from "@/lib/auth";
import { VIA_SERVER } from "@/lib/config";
import type { Meta } from "@/lib/api";

/** A page section: a hairline, a small path label, then the title. */
export function Section({ title, path, aside, children }: { title: string; path?: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="mt-14 border-t border-rule pt-3">
      <div className="mb-5 grid gap-2 sm:grid-cols-[10rem_1fr_auto] sm:items-baseline">
        <span className="font-mono text-[11px] text-ink-3">/ {path ?? title}</span>
        <h2 className="text-2xl font-normal tracking-tight">{title}</h2>
        {aside && <div className="font-mono text-[11px] text-ink-3">{aside}</div>}
      </div>
      {children}
    </section>
  );
}

/** A flat field block: small label on top, mono value under it. */
export function Figure({ label, value, sub, tone = "" }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) {
  return (
    <div className="min-w-0 bg-field px-3.5 py-3">
      <div className="font-mono text-[11px] text-ink-3">{label}</div>
      <div className={`mt-1 truncate font-mono text-lg font-medium ${tone}`}>{value}</div>
      {sub && <div className="mt-0.5 truncate font-mono text-[11px] text-ink-3">{sub}</div>}
    </div>
  );
}

/** A row of field blocks with 1px gaps, like a control group. */
export function Figures({ children }: { children: ReactNode }) {
  return <div className="grid grid-cols-2 gap-px sm:grid-cols-3 lg:grid-cols-6">{children}</div>;
}

/** Mono segmented control, for windows and kinds. */
export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex gap-px font-mono text-[11px]">
      {options.map((o) => (
        <button
          key={o.value}
          role="radio"
          aria-checked={o.value === value}
          onClick={() => onChange(o.value)}
          className={`px-2.5 py-1.5 ${o.value === value ? "bg-ink text-paper" : "bg-field text-ink-2 hover:bg-field-hover"}`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Loading, error and "more rows than this tier" states around any API block. */
export function DataState<T>({
  state,
  empty = "No rows for this request.",
  children,
}: {
  state: ApiState<T>;
  empty?: string;
  children: (rows: T[], meta: Meta | null) => ReactNode;
}) {
  const { session, signIn } = useAuth();
  if (state.loading && !state.data) return <div className="h-24 animate-pulse bg-field" aria-busy="true" />;
  if (state.error) {
    const e = state.error as Error & { code?: string; retryAfter?: number };
    return (
      <p className="border border-down/40 px-3 py-2 font-mono text-xs text-down" role="alert">
        {e.code === "rate_limited"
          ? `Too many requests this minute. Try again in ${e.retryAfter ?? 60} seconds.`
          : e.message}
        {e.code === "rate_limited" && !session && !VIA_SERVER && (
          <>
            {" "}
            <button className="font-semibold underline" onClick={signIn}>
              Sign in
            </button>{" "}
            for 30 requests a minute.
          </>
        )}
      </p>
    );
  }
  const rows = state.data?.rows ?? [];
  if (rows.length === 0) return <p className="font-mono text-xs text-ink-3">{empty}</p>;
  return (
    <>
      {children(rows, state.data?.meta ?? null)}
      {state.data?.truncated && <TierNote />}
    </>
  );
}

export function TierNote() {
  const { session, signIn } = useAuth();
  return (
    <p className="mt-2 font-mono text-[11px] text-ink-3">
      More rows exist than this view loads.
      {!session && !VIA_SERVER ? (
        <>
          {" "}
          <button className="font-semibold text-ink underline" onClick={signIn}>
            Sign in
          </button>{" "}
          for 2 years of daily history and 100 rows a page.
        </>
      ) : (
        <> Pro shows the full history.</>
      )}
    </p>
  );
}

export function Source({ meta }: { meta: Meta | null }) {
  if (!meta?.data_through && !meta?.source) return null;
  return <span title={meta.source ? `Source request: ${meta.source}` : undefined}>{meta.data_through ? `Data through ${meta.data_through}` : "Source"}</span>;
}
