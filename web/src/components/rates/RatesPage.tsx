"use client";
import { useMemo, useState } from "react";
import { qs, type Row } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { num, pct } from "@/lib/format";
import { daysAgo, today, NO_ROWS, useApi, useDailyWindow } from "@/lib/useApi";
import { DataState, Figure, Section, Segmented, Source } from "@/components/ui";
import { PageHead, Tabs } from "@/components/ui-tabs";
import { CurveChart } from "@/components/CurveChart";
import { TimeChart } from "@/components/TimeChart";

type Tab = "curves" | "history" | "inflation" | "fx" | "focus";

export function RatesPage() {
  const [tab, setTab] = useState<Tab>("curves");
  return (
    <>
      <PageHead kicker="/ Rates and macro" title="Rates and macro" sub="B3 reference curves, IPCA inflation, the PTAX dollar and the Focus survey." />
      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { value: "curves", label: "Curves" },
          { value: "history", label: "Curve history" },
          { value: "inflation", label: "Inflation" },
          { value: "fx", label: "Dollar" },
          { value: "focus", label: "Focus survey" },
        ]}
      />
      {tab === "curves" && <Curves />}
      {tab === "history" && <CurveHistory />}
      {tab === "inflation" && <Inflation />}
      {tab === "fx" && <Fx />}
      {tab === "focus" && <Focus />}
    </>
  );
}

function toCurve(rows: Row[], name: string) {
  // Fixed vertices only: B3's moving vertices shift every day and crowd the line.
  const fixed = rows.filter((r) => r.vertex_type === "F");
  const use = fixed.length >= 3 ? fixed : rows;
  return {
    name,
    points: use
      .map((r) => ({ years: Number(r.calendar_days) / 365, rate: Number(r.rate) }))
      .filter((p) => Number.isFinite(p.years) && Number.isFinite(p.rate) && p.years <= 30),
  };
}

function Curves() {
  // Anonymous visitors get 10 rows a page and 10 requests a minute: 3 pages
  // each reach the short end only. Signed in, 2 pages of 100 hold the curve.
  const win = useDailyWindow();
  const pages = win.signedIn ? 2 : 3;
  const pre = useApi(`/curves${qs({ kind: "snapshot", curve: "PRE" })}`, pages);
  const dpl = useApi(`/curves${qs({ kind: "snapshot", curve: "DPL" })}`, pages);

  const date = (pre.data?.rows[0]?.trade_date as string) ?? "";
  const nominal = useMemo(() => toCurve(pre.data?.rows ?? [], "Nominal, DI x pré"), [pre.data]);
  const real = useMemo(() => toCurve(dpl.data?.rows ?? [], "Real, DI x IPCA"), [dpl.data]);
  return (
    <>
      <Section title="The curve today" path="Curves" aside={date ? `Session ${date}. % a year, 252-day basis.` : undefined}>
        {!win.signedIn && <ShortEndNotice />}
        <DataState state={pre} empty="No curve for the last session.">
          {() => <CurveChart curves={[nominal, real].filter((c) => c.points.length > 0)} unit="%" />}
        </DataState>
      </Section>
    </>
  );
}

function ShortEndNotice() {
  const { signIn } = useAuth();
  return (
    <div className="mb-5 flex flex-wrap items-center justify-between gap-3 bg-field px-4 py-3 font-mono text-xs">
      <span className="text-ink-2">Without sign-in the API serves 50 vertices a call, so this chart shows the first months of the curve only.</span>
      <button onClick={signIn} className="bg-ink px-3 py-1.5 text-paper">
        Sign in for the full curve
      </button>
    </div>
  );
}

function CurveHistory() {
  const [tenor, setTenor] = useState<"360" | "720" | "1800">("360");
  const win = useDailyWindow();
  const hPre = useApi(`/curves${qs({ kind: "history", curve: "PRE", tenor, from: win.from })}`, win.pages);
  const hDpl = useApi(`/curves${qs({ kind: "history", curve: "DPL", tenor, from: win.from })}`, win.pages);
  const hist = useMemo(
    () => [
      { name: "Nominal", points: (hPre.data?.rows ?? []).map((r) => ({ time: String(r.trade_date), value: Number(r.rate) })) },
      { name: "Real", points: (hDpl.data?.rows ?? []).map((r) => ({ time: String(r.trade_date), value: Number(r.rate) })) },
    ],
    [hPre.data, hDpl.data],
  );

  return (
    <Section
        title="One tenor over time"
        path="Curves"
        aside={<Segmented label="Tenor" value={tenor} onChange={setTenor} options={[{ value: "360", label: "1 year" }, { value: "720", label: "2 years" }, { value: "1800", label: "5 years" }]} />}
      >
        <DataState state={hPre} empty="No sessions in this window.">
          {() => <TimeChart series={hist} valueFormat={(v) => `${num(v)}%`} />}
        </DataState>
        <p className="mt-2 font-mono text-[11px] text-ink-3">
          {win.signedIn ? "Last 24 months." : "About 2 months. Sign in for 24 months."} The gap between the lines is roughly the inflation the market expects.
        </p>
      </Section>
  );
}

function Inflation() {
  const ip12 = useApi(`/macro${qs({ kind: "inflation", id: "IPCA_12M" })}`, 5);
  const ipm = useApi(`/macro${qs({ kind: "inflation", id: "IPCA", from: daysAgo(400) })}`, 2);
  const s = useMemo(() => [{ name: "IPCA 12 months", points: (ip12.data?.rows ?? []).map((r) => ({ time: String(r.reference_date), value: Number(r.value) })) }], [ip12.data]);
  const last = ip12.data?.rows[ip12.data.rows.length - 1];
  return (
    <>
      <Section title="IPCA, 12 months" path="Inflation" aside={<Source meta={ip12.data?.meta ?? null} />}>
        {last && (
          <div className="mb-6 max-w-xs">
            <Figure label={`IPCA 12 months to ${String(last.reference_date).slice(0, 7)}`} value={pct(last.value)} sub="target 3%, band 1.5% to 4.5%" />
          </div>
        )}
        <DataState state={ip12}>{() => <TimeChart series={s} area valueFormat={(v) => `${num(v)}%`} />}</DataState>
      </Section>
      <Section title="IPCA by month" path="Inflation">
        <DataState state={ipm}>
          {(rows) => (
            <div className="overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Month</th>
                    <th className="num">In the month</th>
                    <th className="num">12 months</th>
                  </tr>
                </thead>
                <tbody>
                  {[...rows].reverse().map((r, i) => (
                    <tr key={i}>
                      <td>{String(r.reference_date).slice(0, 7)}</td>
                      <td className="num">{pct(r.value)}</td>
                      <td className="num">{pct(r.acc_12m)}</td>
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

function Fx() {
  const win = useDailyWindow();
  const fx = useApi(`/macro${qs({ kind: "fx", currency: "USD", from: win.from })}`, win.pages);
  const rows = fx.data?.rows ?? NO_ROWS;
  const s = useMemo(() => [{ name: "USD/BRL", points: rows.map((r) => ({ time: String(r.reference_date), value: Number(r.sell_rate) })) }], [rows]);
  const last = rows[rows.length - 1];
  return (
    <Section title="PTAX dollar, sell rate" path="FX" aside={win.signedIn ? "Last 24 months" : "About 2 months. Sign in for 24 months."}>
      {last && (
        <div className="mb-6 grid max-w-md grid-cols-2 gap-px">
          <Figure label="Sell" value={num(last.sell_rate, 4)} sub={String(last.reference_date)} />
          <Figure label="Buy" value={num(last.buy_rate, 4)} sub="R$ per US$" />
        </div>
      )}
      <DataState state={fx}>{() => <TimeChart series={s} area valueFormat={(v) => num(v, 4)} />}</DataState>
    </Section>
  );
}

function Focus() {
  // In December the useful annual horizon is next year.
  const t = today();
  const year = Number(t.slice(0, 4)) + (t.slice(5, 7) === "12" ? 1 : 0);
  const [ind, setInd] = useState<"IPCA" | "Selic" | "PIB Total" | "Câmbio">("IPCA");
  const f = useApi(`/macro${qs({ kind: "expectations", id: ind, family: "annual", horizon: String(year), from: daysAgo(70) })}`, 5);
  const rows = useMemo(() => (f.data?.rows ?? NO_ROWS).filter((r) => String(r.sample_basis ?? "").startsWith("baseCalculo=0") || !r.sample_basis), [f.data]);
  const s = useMemo(() => [{ name: `${ind} ${year}`, points: rows.map((r) => ({ time: String(r.survey_date), value: Number(r.median) })) }], [rows, ind, year]);
  const last = rows[rows.length - 1];
  return (
    <Section
      title={`Market median for ${year}`}
      path="Focus"
      aside={
        <Segmented
          label="Indicator"
          value={ind}
          onChange={setInd}
          options={[
            { value: "IPCA", label: "IPCA" },
            { value: "Selic", label: "Selic" },
            { value: "PIB Total", label: "GDP" },
            { value: "Câmbio", label: "Dollar" },
          ]}
        />
      }
    >
      {last && (
        <div className="mb-6 grid max-w-lg grid-cols-3 gap-px">
          <Figure label="Median" value={num(last.median, 2)} sub={`survey ${last.survey_date}`} />
          <Figure label="Mean" value={num(last.mean_value, 2)} />
          <Figure label="Std. deviation" value={num(last.std_dev, 2)} />
        </div>
      )}
      <DataState state={f} empty="No surveys for this horizon in the last 10 weeks.">
        {() => <TimeChart series={s} valueFormat={(v) => num(v, 2)} />}
      </DataState>
    </Section>
  );
}
