"use client";
import { use, useMemo, useState } from "react";
import { qs, type Row } from "@/lib/api";
import { brl, num, pct, toneOf } from "@/lib/format";
import { NO_ROWS, useApi } from "@/lib/useApi";
import { DataState, Figure, Figures, Section, Source } from "@/components/ui";
import { PageHead, Tabs } from "@/components/ui-tabs";
import { TimeChart } from "@/components/TimeChart";

type Tab = "overview" | "holdings" | "fidc";

const FAMILY: Record<string, string> = {
  fi: "Investment fund (FI)",
  fidc: "Credit receivables fund (FIDC)",
  fii: "Real estate fund (FII)",
  fip: "Private equity fund (FIP)",
  fiagro: "Agribusiness fund (Fiagro)",
};

function fmtCnpj(c: string): string {
  return c.length === 14 ? `${c.slice(0, 2)}.${c.slice(2, 5)}.${c.slice(5, 8)}/${c.slice(8, 12)}-${c.slice(12)}` : c;
}

export function FundPage({ params }: { params: Promise<{ cnpj: string }> }) {
  const { cnpj: raw } = use(params);
  const cnpj = decodeURIComponent(raw).replace(/\D/g, "");
  const [tab, setTab] = useState<Tab>("overview");

  const profile = useApi(`/funds${qs({ kind: "profile", id: cnpj })}`);
  const profiles = profile.data?.rows ?? [];
  // A CNPJ can file under more than one family; show the one with the newest filing.
  const p = [...profiles].sort((a, b) => String(b.last_period).localeCompare(String(a.last_period)))[0];
  const family = p ? String(p.entity_type) : null;

  const nav = useApi(family ? `/funds${qs({ kind: "nav", id: cnpj, family })}` : null, 5);
  const rows = nav.data?.rows ?? NO_ROWS;

  const hasQuota = rows.some((r) => r.quota !== null && r.quota !== undefined);
  const series = useMemo(
    () => [
      {
        name: hasQuota ? "Quota" : "Net assets",
        points: rows
          .map((r) => ({ time: String(r.period), value: Number(hasQuota ? r.quota : r.nav) }))
          .filter((x) => Number.isFinite(x.value)),
      },
    ],
    [rows, hasQuota],
  );

  const tabs: { value: Tab; label: string }[] = [{ value: "overview", label: "Overview" }];
  if (family === "fi") tabs.push({ value: "holdings", label: "Listed holdings" });
  if (family === "fidc") tabs.push({ value: "fidc", label: "Tranches and aging" });

  return (
    <>
      <PageHead
        kicker={`/ ${family ? FAMILY[family] ?? family : "Fund"} / ${fmtCnpj(cnpj)}`}
        title={<span className="block max-w-5xl text-3xl leading-tight tracking-[-0.03em] sm:text-4xl">{p ? String(p.fund_name) : profile.loading ? "…" : fmtCnpj(cnpj)}</span>}
      />
      {profile.error || (!profile.loading && !p) ? (
        <DataState state={profile} empty="SILO holds no fund under this CNPJ. Check the number, or search by name.">
          {() => null}
        </DataState>
      ) : (
        <Figures>
          <Figure label="Net assets" value={p ? brl(p.latest_aum) : "…"} sub={p ? `filed for ${p.last_period}` : " "} />
          <Figure label="Peak net assets" value={p ? brl(p.peak_aum) : "…"} />
          <Figure label="Status" value={p ? String(p.status ?? "–") : "…"} sub={p ? (p.is_active ? "active" : "not active") : " "} />
          <Figure label="Filing since" value={p ? String(p.first_period) : "…"} sub={p ? `${num(p.n_months_reported, 0)} filings held` : " "} />
          <Figure label="Quotaholders" value={rows.length ? num(lastWith(rows, "quotaholders")?.quotaholders, 0) : "…"} />
          <Figure label="Family" value={family ? family.toUpperCase() : "…"} />
        </Figures>
      )}

      {p && <Tabs value={tab} onChange={setTab} tabs={tabs} />}

      {p && tab === "overview" && (
        <>
          <Section title={hasQuota ? "Quota value, month end" : "Net assets, month end"} path="NAV" aside={<Source meta={nav.data?.meta ?? null} />}>
            <DataState state={nav} empty="No monthly filings in the last 36 months.">
              {() => <TimeChart series={series} area valueFormat={(v) => (hasQuota ? num(v, 2) : brl(v))} />}
            </DataState>
          </Section>
          {hasQuota && <Performance rows={rows} />}
          <Section title="Monthly filings" path="NAV">
            <DataState state={nav}>{(r) => <NavTable rows={r} />}</DataState>
          </Section>
        </>
      )}
      {p && tab === "holdings" && <HoldingsTab cnpj={cnpj} />}
      {p && tab === "fidc" && <FidcTab cnpj={cnpj} lastPeriod={String(p.last_period)} />}
    </>
  );
}

function lastWith(rows: Row[], key: string): Row | undefined {
  for (let i = rows.length - 1; i >= 0; i--) if (rows[i][key] !== null && rows[i][key] !== undefined) return rows[i];
  return undefined;
}

/** Quota return over a few horizons. Calculated in the browser from the API's quota. */
function Performance({ rows }: { rows: Row[] }) {
  const q = rows.filter((r) => r.quota !== null && r.quota !== undefined);
  const ret = (months: number) => {
    if (q.length <= months) return null;
    const a = Number(q[q.length - 1].quota);
    const b = Number(q[q.length - 1 - months].quota);
    return b ? (a / b - 1) * 100 : null;
  };
  const h = [
    { label: "1 month", v: ret(1) },
    { label: "3 months", v: ret(3) },
    { label: "12 months", v: ret(12) },
    { label: "24 months", v: ret(24) },
  ];
  return (
    <Section title="Quota return" path="Performance" aside={`To ${String(q[q.length - 1]?.period ?? "")}. Calculated here from the quota.`}>
      <div className="grid grid-cols-2 gap-px sm:grid-cols-4">
        {h.map((x) => (
          <Figure key={x.label} label={x.label} value={x.v === null ? "–" : pct(x.v, 2, true)} tone={toneOf(x.v)} />
        ))}
      </div>
      <p className="mt-3 font-mono text-[11px] text-ink-3">
        Returns before taxes, net of fees. Peer scorecards and risk-adjusted figures will show here when SILO serves them.
      </p>
    </Section>
  );
}

function NavTable({ rows }: { rows: Row[] }) {
  const cols: [string, string, (v: unknown) => string][] = [
    ["nav", "Net assets", brl],
    ["quota", "Quota", (v) => num(v, 6)],
    ["quotaholders", "Quotaholders", (v) => num(v, 0)],
    ["inflows", "Inflows", brl],
    ["redemptions", "Redemptions", brl],
    ["monthly_yield", "Monthly yield", (v) => pct(v)],
    ["delinquency", "Delinquency", brl],
  ];
  // Columns a family does not file are null on every row: hide them.
  const shown = cols.filter(([k]) => rows.some((r) => r[k] !== null && r[k] !== undefined));
  return (
    <div className="max-h-[28rem] overflow-auto">
      <table className="data-table">
        <thead>
          <tr>
            <th>Month</th>
            {shown.map(([k, label]) => (
              <th key={k} className="num">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {[...rows].reverse().map((r, i) => (
            <tr key={i}>
              <td>{String(r.period)}</td>
              {shown.map(([k, , f]) => (
                <td key={k} className="num">
                  {f(r[k])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function HoldingsTab({ cnpj }: { cnpj: string }) {
  const h = useApi(`/funds${qs({ kind: "holdings", id: cnpj })}`, 3);
  return (
    <Section title="Listed holdings" path="Holdings" aside={<Source meta={h.data?.meta ?? null} />}>
      <DataState state={h} empty="No listed equities filed. A feeder fund holds quotas of its master fund, not shares.">
        {(rows) => <GenericTable rows={rows} />}
      </DataState>
    </Section>
  );
}

function FidcTab({ cnpj, lastPeriod }: { cnpj: string; lastPeriod: string }) {
  const from = lastPeriod.slice(0, 7) + "-01";
  const tr = useApi(`/fidc${qs({ kind: "tranches", id: cnpj, from })}`, 2);
  const ag = useApi(`/fidc${qs({ kind: "aging", id: cnpj, from })}`, 3);
  return (
    <>
      <Section title="Tranches" path="FIDC" aside={`Filing for ${lastPeriod}`}>
        <DataState state={tr} empty="No tranche rows filed for the newest month.">
          {(rows) => (
            <div className="overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Class and series</th>
                    <th className="num">Quotas</th>
                    <th className="num">Quota value</th>
                    <th className="num">Return, month</th>
                    <th className="num">Expected</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={i}>
                      <td>{String(r.classe_serie)}</td>
                      <td className="num">{num(r.quotas, 0)}</td>
                      <td className="num">{num(r.quota_value, 6)}</td>
                      <td className={`num ${toneOf(r.return_month)}`}>{pct(r.return_month)}</td>
                      <td className="num">{pct(r.performance_expected)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </DataState>
      </Section>
      <Section title="Receivables by days to maturity and overdue" path="FIDC">
        <DataState state={ag} empty="No aging rows filed for the newest month.">
          {(rows) => <Aging rows={rows} />}
        </DataState>
      </Section>
    </>
  );
}

function Aging({ rows }: { rows: Row[] }) {
  const groups: [string, string][] = [
    ["to_maturity", "To maturity"],
    ["overdue", "Overdue"],
  ];
  return (
    <div className="grid gap-8 md:grid-cols-2">
      {groups.map(([k, label]) => {
        const g = rows.filter((r) => r.kind === k);
        const total = g.reduce((s, r) => s + (Number(r.value) || 0), 0);
        return (
          <div key={k}>
            <h3 className="mb-2 font-mono text-[11px] text-ink-3">{label}</h3>
            {g.length === 0 ? (
              <p className="font-mono text-xs text-ink-3">Not filed.</p>
            ) : (
              <ul className="space-y-1">
                {g.map((r, i) => {
                  const share = total ? (Number(r.value) / total) * 100 : 0;
                  return (
                    <li key={i} className="grid grid-cols-[6rem_1fr_6.5rem] items-center gap-3 font-mono text-xs">
                      <span className="text-ink-2">{String(r.bucket)} d</span>
                      <span className="h-2 bg-field">
                        <span className={`block h-2 ${k === "overdue" ? "bg-down" : "bg-ink"}`} style={{ width: `${share}%` }} />
                      </span>
                      <span className="num">{brl(r.value)}</span>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        );
      })}
    </div>
  );
}

function GenericTable({ rows }: { rows: Row[] }) {
  const keys = Object.keys(rows[0] ?? {}).filter((k) => k !== "cnpj");
  return (
    <div className="max-h-[32rem] overflow-auto">
      <table className="data-table">
        <thead>
          <tr>
            {keys.map((k) => (
              <th key={k} className={typeof rows[0][k] === "number" ? "num" : ""}>
                {k.replace(/_/g, " ")}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {keys.map((k) => (
                <td key={k} className={typeof r[k] === "number" ? "num" : ""}>
                  {typeof r[k] === "number" ? num(r[k], Number.isInteger(r[k]) ? 0 : 2) : String(r[k] ?? "–")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
