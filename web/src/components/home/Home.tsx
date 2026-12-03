"use client";
import Link from "next/link";
import { qs, type Row } from "@/lib/api";
import { num, pct } from "@/lib/format";
import { daysAgo, today, useApi } from "@/lib/useApi";
import { DataState, Figure, Figures, Section } from "@/components/ui";

const START = [
  { href: "/stock/PETR4", label: "PETR4", note: "Petrobras preferred share" },
  { href: "/stock/VALE3", label: "VALE3", note: "Vale common share" },
  { href: "/stock/ITUB4", label: "ITUB4", note: "Itaú Unibanco preferred share" },
  { href: "/fund/73232530000139", label: "Dynamo Cougar", note: "Equity fund (FI)" },
  { href: "/fund/05754060000113", label: "Caterpillar FIDC", note: "Credit receivables fund" },
  { href: "/rates", label: "Rates and macro", note: "PRE and IPCA curves, inflation, FX" },
];

const FRESHNESS = "quotes,index_history,reference_curves,macro_series,ptax,inflation,focus_expectations,financials,fund_nav";

function last<T>(rows: T[]): T | undefined {
  return rows[rows.length - 1];
}

export function Home() {
  const ibov = useApi(`/prices${qs({ kind: "index", id: "IBOV", from: daysAgo(14) })}`);
  const selic = useApi(`/macro${qs({ kind: "series", id: "SELIC_META", from: daysAgo(3), to: today() })}`);
  const ipca = useApi(`/macro${qs({ kind: "inflation", id: "IPCA_12M", from: daysAgo(100) })}`);
  const usd = useApi(`/macro${qs({ kind: "fx", currency: "USD", from: daysAgo(10) })}`);
  const fresh = useApi(`/coverage${qs({ kind: "freshness", dataset: FRESHNESS })}`);

  const ib = ibov.data?.rows ?? [];
  const ibLast = last(ib) as Row | undefined;
  const ibPrev = ib[ib.length - 2] as Row | undefined;
  const ibChg = ibLast && ibPrev ? (Number(ibLast.level) / Number(ibPrev.level) - 1) * 100 : null;
  const se = last(selic.data?.rows ?? []) as Row | undefined;
  const ip = last(ipca.data?.rows ?? []) as Row | undefined;
  const fx = last(usd.data?.rows ?? []) as Row | undefined;

  return (
    <>
      <div className="pt-16 pb-10 sm:pt-24">
        <h1 className="max-w-5xl text-4xl leading-[1.05] font-normal tracking-[-0.03em] sm:text-6xl">
          Brazilian market data, straight from the source.{" "}
          <span className="text-ink-3">Shares, funds, FIDC, curves and macro, with the source of every number.</span>
        </h1>
      </div>

      <Figures>
        <Figure
          label="Ibovespa"
          value={ibLast ? num(ibLast.level, 0) : "…"}
          sub={ibChg !== null ? `${pct(ibChg, 2, true)} on ${String(ibLast?.trade_date)}` : ibov.error?.message ?? " "}
          tone=""
        />
        <Figure label="Selic target" value={se ? pct(se.value, 2) : "…"} sub={se ? "Copom target, % a year" : " "} />
        <Figure label="IPCA, 12 months" value={ip ? pct(ip.value, 2) : "…"} sub={ip ? `to ${String(ip.reference_date).slice(0, 7)}` : " "} />
        <Figure label="USD / BRL PTAX" value={fx ? num(fx.sell_rate, 4) : "…"} sub={fx ? `sell, ${fx.reference_date}` : " "} />
        <Figure label="B3 tape" value={freshOf(fresh.data?.rows, "quotes")} sub="last session held" />
        <Figure label="Fund NAV" value={freshOf(fresh.data?.rows, "fund_nav")} sub="newest filing held" />
      </Figures>

      <Section title="Start here" path="Examples">
        <ul className="grid gap-px sm:grid-cols-2 lg:grid-cols-3">
          {START.map((s) => (
            <li key={s.href}>
              <Link href={s.href} className="flex h-full flex-col bg-field px-4 py-3.5 hover:bg-field-hover">
                <span className="font-mono text-[11px] text-ink-3">{s.note}</span>
                <span className="mt-1 text-lg">{s.label}</span>
              </Link>
            </li>
          ))}
        </ul>
        <p className="mt-4 font-mono text-[11px] text-ink-3">
          Press <kbd className="bg-field px-1.5 py-0.5">⌘K</kbd> or <kbd className="bg-field px-1.5 py-0.5">/</kbd> to find any share, company or fund.
        </p>
      </Section>

      <Section title="How fresh the data is" path="Coverage" aside="Times in UTC-3">
        <DataState state={fresh}>
          {(rows) => (
            <div className="overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Dataset</th>
                    <th>Data through</th>
                    <th>Complete through</th>
                    <th>Loaded at</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={String(r.dataset)}>
                      <td>{String(r.dataset)}</td>
                      <td>{String(r.data_through ?? "–")}</td>
                      <td>{String(r.complete_through ?? "–")}</td>
                      <td>{brt(r.landed_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </DataState>
      </Section>
    </>
  );
}

function freshOf(rows: Row[] | undefined, dataset: string): string {
  const r = rows?.find((x) => x.dataset === dataset);
  return r ? String(r.data_through ?? "–") : "…";
}

/** timestamptz (UTC) shown in UTC-3. */
function brt(v: unknown): string {
  if (!v) return "–";
  const t = Date.parse(String(v));
  if (!Number.isFinite(t)) return String(v);
  return new Date(t - 3 * 3600_000).toISOString().slice(0, 16).replace("T", " ");
}

