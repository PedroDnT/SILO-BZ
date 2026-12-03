"use client";
import type { ReactNode } from "react";

/** Underlined text tabs, as in the kit's Wallet / Transactions switch. */
export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: { value: T; label: string }[]; value: T; onChange: (v: T) => void }) {
  return (
    <div role="tablist" className="mt-12 flex gap-6 overflow-x-auto border-b border-rule font-mono text-xs">
      {tabs.map((t) => (
        <button
          key={t.value}
          role="tab"
          aria-selected={t.value === value}
          onClick={() => onChange(t.value)}
          className={`-mb-px whitespace-nowrap border-b pb-2.5 ${t.value === value ? "border-ink text-ink" : "border-transparent text-ink-3 hover:text-ink"}`}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function PageHead({ kicker, title, sub, right }: { kicker: ReactNode; title: ReactNode; sub?: ReactNode; right?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-6 pt-12 pb-8 sm:pt-16">
      <div className="min-w-0">
        <div className="font-mono text-[11px] text-ink-3">{kicker}</div>
        <h1 className="mt-3 text-5xl leading-none font-normal tracking-[-0.04em] sm:text-7xl">{title}</h1>
        {sub && <p className="mt-3 max-w-3xl text-lg text-ink-3">{sub}</p>}
      </div>
      {right}
    </header>
  );
}
