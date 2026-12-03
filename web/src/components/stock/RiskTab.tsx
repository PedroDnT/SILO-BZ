"use client";
import { qs, type Row } from "@/lib/api";
import { num, pct } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import { DataState, Figure, Figures, Section, Source } from "@/components/ui";

// One row from prices?kind=risk (api.risk_decompose): the share's daily
// return variance split into IBOV, a sector index and the rest, over the last
// 12 months. Shown as the API returns it; nothing is computed here except
// shares and volatilities written as percentages.

const asPct = (v: unknown) => (v === null || v === undefined ? null : Number(v) * 100);

export function RiskTab({ ticker }: { ticker: string }) {
  const risk = useApi(`/prices${qs({ kind: "risk", id: ticker })}`);
  return (
    <Section title="What moves this share" path="Risk" aside={<Source meta={risk.data?.meta ?? null} />}>
      <DataState state={risk} empty="No risk split for this ticker.">
        {(rows) => <RiskBody r={rows[0]} />}
      </DataState>
    </Section>
  );
}

function RiskBody({ r }: { r: Row }) {
  if (r.status !== "ok") {
    return <p className="font-mono text-xs text-ink-3">The API could not split this share: {String(r.status)}.</p>;
  }
  const parts = [
    { key: "market", label: "Market (IBOV)", value: asPct(r.market_share), color: "var(--accent-1)" },
    { key: "sector", label: "Sector index", value: asPct(r.sector_share), color: "var(--accent-3)" },
    { key: "residual", label: "Own news", value: asPct(r.residual_share), color: "var(--ink-3)" },
  ];
  const flags = (r.flags as string[] | null) ?? [];
  const shocks = (r.shock_dates as string[] | null) ?? [];

  return (
    <>
      <p className="mb-5 max-w-3xl text-sm text-ink-2">
        Share of the daily price swings that came from the whole market, from the sector and from the company itself,{" "}
        {String(r.window_from)} to {String(r.window_to)} ({num(r.n_returns, 0)} daily returns). Realized history, not advice.
      </p>

      <div className="mb-2 flex h-8 w-full gap-px" role="img" aria-label="Variance split">
        {parts.map((p) =>
          p.value ? (
            <div key={p.key} style={{ width: `${p.value}%`, background: p.color }} title={`${p.label}: ${pct(p.value, 1)}`} />
          ) : null,
        )}
      </div>
      <div className="mb-8 flex flex-wrap gap-x-6 gap-y-1 font-mono text-[11px] text-ink-2">
        {parts.map((p) => (
          <span key={p.key} className="flex items-center gap-1.5">
            <span className="inline-block size-2.5" style={{ background: p.color }} />
            {p.label} {p.value === null ? "– (no sector index)" : pct(p.value, 1)}
          </span>
        ))}
      </div>

      <Figures>
        <Figure label="Beta to IBOV" value={num(r.beta_market)} sub={`Dimson ${num(r.beta_dimson)}`} />
        <Figure label="Beta to sector" value={num(r.beta_sector)} sub={r.sector_leg ? String(r.sector_leg) : "no sector index"} />
        <Figure label="Volatility, a year" value={pct(asPct(r.vol_total), 1)} sub={`own news ${pct(asPct(r.vol_residual), 1)}`} />
        <Figure label="IBOV hedge per R$ 1" value={num(r.hedge_ibov)} sub={r.hedge_sector == null ? "IBOV only" : `plus ${num(r.hedge_sector)} in ${String(r.sector_leg ?? "sector")}`} />
        <Figure label="Without shock days" value={`beta ${num(r.ex_shock_beta_market)}`} sub={`market ${pct(asPct(r.ex_shock_market_share), 1)}`} />
        <Figure label="Sector" value={String(r.setor_current ?? "–")} sub={r.illiquid ? "illiquid" : "liquid"} />
      </Figures>

      {(shocks.length > 0 || flags.length > 0) && (
        <p className="mt-4 font-mono text-[11px] text-ink-3">
          {shocks.length > 0 && <>Shock days left out in the second split: {shocks.join(", ")}. </>}
          {flags.length > 0 && <>Flags: {flags.join(", ")}.</>}
        </p>
      )}
      <p className="mt-2 font-mono text-[11px] text-ink-3">Method: {String(r.method ?? "–")}</p>
    </>
  );
}
