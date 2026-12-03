"use client";
import { use, useMemo, useState } from "react";
import { qs, type Row } from "@/lib/api";
import { brl, num, pct, toneOf } from "@/lib/format";
import { NO_ROWS, useApi, useDailyWindow } from "@/lib/useApi";
import { DataState, Figure, Figures, Section, Source } from "@/components/ui";
import { PageHead, Tabs } from "@/components/ui-tabs";
import { TimeChart } from "@/components/TimeChart";
import { RiskTab } from "./RiskTab";

type Tab = "overview" | "risk" | "statements" | "dividends" | "shares";

export function StockPage({ params }: { params: Promise<{ ticker: string }> }) {
  const { ticker: raw } = use(params);
  const ticker = decodeURIComponent(raw).toUpperCase();
  const [tab, setTab] = useState<Tab>("overview");
  const win = useDailyWindow();

  const latest = useApi(`/prices${qs({ kind: "latest", id: ticker })}`);
  const history = useApi(`/prices${qs({ kind: "history", id: ticker, from: win.from })}`, win.pages);
  const headline = useApi(`/statements${qs({ kind: "headline", id: ticker })}`, 2);

  const q = latest.data?.rows[0];
  const hist = history.data?.rows ?? NO_ROWS;
  const company = (headline.data?.rows[0]?.company as string) ?? null;

  // Day change from the two newest adjusted closes. Adjusted and raw closes
  // differ in level, so the change is read from one series only.
  const chg = useMemo(() => {
    if (hist.length < 2) return null;
    const a = Number(hist[hist.length - 1].close_adj);
    const b = Number(hist[hist.length - 2].close_adj);
    return Number.isFinite(a) && Number.isFinite(b) && b !== 0 ? (a / b - 1) * 100 : null;
  }, [hist]);

  const series = useMemo(
    () => [{ name: ticker, points: hist.map((r) => ({ time: String(r.trade_date), value: Number(r.close_adj) })) }],
    [hist, ticker],
  );

  return (
    <>
      <PageHead
        kicker={`/ Share / ${String(q?.isin ?? "")}`}
        title={ticker}
        sub={company ?? (headline.loading ? " " : undefined)}
      />

      {latest.error ? (
        <DataState state={latest}>{() => null}</DataState>
      ) : (
        <Figures>
          <Figure label="Close" value={q ? num(q.close) : "…"} sub={q ? `${q.trade_date}, not adjusted` : " "} />
          <Figure label="Day change" value={chg === null ? "…" : pct(chg, 2, true)} tone={toneOf(chg)} sub="adjusted closes" />
          <Figure label="Low to high" value={q ? `${num(q.low)} – ${num(q.high)}` : "…"} sub={q ? `opened at ${num(q.open)}` : " "} />
          <Figure label="Traded value" value={q ? brl(q.volume) : "…"} />
          <Figure label="Trades" value={q ? num(q.trades, 0) : "…"} />
          <Figure label="Board" value={q ? String(q.board ?? "–") : "…"} sub={q ? String(q.asset_class ?? "") : " "} />
        </Figures>
      )}

      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { value: "overview", label: "Overview" },
          { value: "risk", label: "Risk" },
          { value: "statements", label: "Income statement" },
          { value: "dividends", label: "Dividends" },
          { value: "shares", label: "Share count" },
        ]}
      />

      {tab === "overview" && (
        <>
          <Section
            title="Price, split-adjusted"
            path="Prices"
            aside={win.label}
          >
            <DataState state={history} empty="No sessions in this window.">
              {() => <TimeChart series={series} area valueFormat={(v) => num(v)} />}
            </DataState>
          </Section>
          <Section title="Headline figures" path="Statements" aside={<Source meta={headline.data?.meta ?? null} />}>
            <DataState state={headline} empty="No filings for this ticker. Funds and ETFs file no statements.">
              {(rows) => <HeadlineTable rows={rows} />}
            </DataState>
          </Section>
        </>
      )}
      {tab === "risk" && <RiskTab ticker={ticker} />}
      {tab === "statements" && <IncomeTab ticker={ticker} />}
      {tab === "dividends" && <DividendsTab ticker={ticker} />}
      {tab === "shares" && <SharesTab ticker={ticker} />}
    </>
  );
}

function HeadlineTable({ rows }: { rows: Row[] }) {
  const quarters = rows.filter((r) => r.period_kind === "quarter" || r.period_months === 3);
  const shown = quarters.length ? quarters : rows;
  return (
    <div className="overflow-x-auto">
      <table className="data-table">
        <thead>
          <tr>
            <th>Period end</th>
            <th>Filing</th>
            <th className="num">Revenue</th>
            <th className="num">Gross profit</th>
            <th className="num">Net income</th>
            <th className="num">Net margin</th>
            <th className="num">ROE, period</th>
            <th className="num">Equity</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((r, i) => (
            <tr key={i}>
              <td>{String(r.ref_date)}</td>
              <td>{String(r.doc_type).toUpperCase()} v{String(r.version)}</td>
              <td className="num">{brl(r.revenue)}</td>
              <td className="num">{brl(r.gross_profit)}</td>
              <td className={`num ${toneOf(r.net_income)}`}>{brl(r.net_income)}</td>
              <td className="num">{pct(r.net_margin_pct)}</td>
              <td className="num">{pct(r.roe_pct)}</td>
              <td className="num">{brl(r.equity)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const INCOME_ROWS: [string, string][] = [
  ["revenue", "Revenue"],
  ["cost_of_revenue", "Cost of revenue"],
  ["gross_profit", "Gross profit"],
  ["operating_expenses", "Operating expenses"],
  ["operating_income", "Operating income"],
  ["financial_result", "Financial result"],
  ["pretax_income", "Pre-tax income"],
  ["income_tax", "Income tax"],
  ["net_income", "Net income"],
  ["net_income_controlling", "to controlling holders"],
];

function IncomeTab({ ticker }: { ticker: string }) {
  const st = useApi(`/statements${qs({ kind: "income", id: ticker, period: "quarterly" })}`, 2);
  return (
    <Section title="Income statement, quarterly" path="Statements" aside={<Source meta={st.data?.meta ?? null} />}>
      <DataState state={st} empty="No income statements filed for this ticker.">
        {(rows) => {
          const q = rows.filter((r) => Number(r.period_months) === 3).slice(0, 8);
          return (
            <div className="overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>R$</th>
                    {q.map((r, i) => (
                      <th key={i} className="num">
                        {String(r.period_end)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {INCOME_ROWS.map(([k, label]) => (
                    <tr key={k}>
                      <td className={k === "net_income_controlling" ? "pl-6 text-ink-3" : ""}>{label}</td>
                      {q.map((r, i) => (
                        <td key={i} className={`num ${k.includes("income") ? toneOf(r[k]) : ""}`}>
                          {brl(r[k])}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }}
      </DataState>
    </Section>
  );
}

function DividendsTab({ ticker }: { ticker: string }) {
  const dv = useApi(`/events${qs({ kind: "dividends", id: ticker })}`, 2);
  return (
    <Section title="Cash dividends and interest on equity" path="Events" aside="Yield is the value over the close before the ex date">
      <DataState state={dv} empty="No cash events in the last 5 years.">
        {(rows) => (
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Type</th>
                  <th>Approved</th>
                  <th>Last date with</th>
                  <th>Ex date</th>
                  <th>Payment</th>
                  <th className="num">R$ per share</th>
                  <th className="num">Yield</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    <td>{String(r.action)}</td>
                    <td>{String(r.approved_on ?? "–")}</td>
                    <td>{String(r.last_date_with ?? "–")}</td>
                    <td>{String(r.ex_date ?? "–")}</td>
                    <td>{String(r.payment_date ?? "–")}</td>
                    <td className="num">{num(r.value_per_share, 6)}</td>
                    <td className="num">{pct(r.yield_pct, 2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </DataState>
    </Section>
  );
}

function SharesTab({ ticker }: { ticker: string }) {
  const sh = useApi(`/statements${qs({ kind: "shares", id: ticker })}`);
  return (
    <Section title="Share count" path="Statements" aside="Per company, all classes">
      <DataState state={sh} empty="No share counts filed.">
        {(rows) => (
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Reference date</th>
                  <th>Source</th>
                  <th className="num">Common</th>
                  <th className="num">Preferred</th>
                  <th className="num">Total</th>
                  <th className="num">In treasury</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    <td>{String(r.reference_date)}</td>
                    <td>{String(r.source)}</td>
                    <td className="num">{num(r.shares_on, 0)}</td>
                    <td className="num">{num(r.shares_pn, 0)}</td>
                    <td className="num">{num(r.shares_total, 0)}</td>
                    <td className="num">{num(r.treasury_total, 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </DataState>
    </Section>
  );
}
