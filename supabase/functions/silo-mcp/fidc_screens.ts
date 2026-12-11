// Deterministic TypeScript port of the 4 FIDC subordination screens
// (matching src/fidc_subordination_screens.py):
//   1. structural_step_change_drop
//   2. rolling_zscore_erosion
//   3. cross_tranche_return_divergence
//   4. restatement_or_newly_null_jump
//
// Rules:
//   * Strict NULL preservation: missing/null/non-finite values are NEVER imputed as 0.
//   * Non-accusatory framing: every lead carries category="analyst_review_lead"
//     and an explicit disclaimer that it is a filing signal, not a verdict.

export interface FidcSubordinationRow {
  cnpj: string;
  period: string | null;
  classe_serie: string | null;
  tranche_tier: string | null;
  qt_cota: number | null;
  vl_cota: number | null;
  implied_tranche_pl: number | null;
  fund_vl_patrim_liq: number | null;
  fund_vl_total: number | null;
  fund_vl_inadimpl: number | null;
  subordination_ratio_pct: number | null;
  subordinated_plus_mezz_ratio_pct: number | null;
  cushion_vs_min_bps: number | null;
  vl_rentab_mes: number | null;
  pr_desemp_esperado: number | null;
  pr_desemp_real: number | null;
  fetched_at: string | null;
  restatement_count: number | null;
  latest_restatement_delivered_at: string | null;
  latest_restatement_version: number | null;
  has_fnet_diff: boolean | null;
  missing_source_fields: string[] | null;
}

export interface AnalystReviewLead {
  category: "analyst_review_lead";
  screen:
    | "structural_step_change_drop"
    | "rolling_zscore_erosion"
    | "cross_tranche_return_divergence"
    | "restatement_or_newly_null_jump";
  cnpj: string;
  period: string | null;
  classe_serie: string | null;
  summary: string;
  metrics: Record<string, unknown>;
  disclaimer: string;
}

export const SCREEN_DISCLAIMER =
  "Deterministic screening signal from public filings for analyst review — not a compliance verdict or accusation.";

const TRACKED_NULLABLE_FIELDS: ReadonlyArray<keyof FidcSubordinationRow> = [
  "subordination_ratio_pct",
  "subordinated_plus_mezz_ratio_pct",
  "vl_cota",
  "qt_cota",
  "vl_rentab_mes",
  "fund_vl_patrim_liq",
];

function isFiniteNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

function periodKey(period: string | null): string {
  return period ?? "";
}

function round4(n: number): number {
  return Math.round(n * 10000) / 10000;
}

function isSeniorTier(tier: string | null): boolean {
  if (!tier) return false;
  const norm = tier.toLowerCase();
  return norm.includes("senior") || norm.includes("sênior");
}

function isSubordinatedTier(tier: string | null): boolean {
  if (!tier) return false;
  const norm = tier.toLowerCase();
  return norm.includes("subord") || norm.includes("junior") || norm.includes("júnior");
}

export interface ScreenThresholds {
  stepDropPctPts?: number;
  zscoreThreshold?: number;
  zscoreMinHistory?: number;
  zscoreWindow?: number;
  returnDivergencePctPts?: number;
}

export function runFidcScreens(
  rows: ReadonlyArray<FidcSubordinationRow>,
  thresholds: ScreenThresholds = {},
): AnalystReviewLead[] {
  const stepDropPctPts = thresholds.stepDropPctPts ?? 5.0;
  const zscoreThreshold = thresholds.zscoreThreshold ?? -2.0;
  const zscoreMinHistory = thresholds.zscoreMinHistory ?? 4;
  const zscoreWindow = thresholds.zscoreWindow ?? 12;
  const returnDivergencePctPts = thresholds.returnDivergencePctPts ?? 2.0;

  const leads: AnalystReviewLead[] = [];

  // Group by (cnpj, classe_serie) for time-series screens (1, 2, 4).
  const bySeries = new Map<string, FidcSubordinationRow[]>();
  for (const row of rows) {
    const key = `${row.cnpj}::${row.classe_serie ?? ""}`;
    const list = bySeries.get(key);
    if (list) list.push(row);
    else bySeries.set(key, [row]);
  }

  for (const series of bySeries.values()) {
    series.sort((a, b) => periodKey(a.period).localeCompare(periodKey(b.period)));

    const priorSubRatios: number[] = [];

    for (let i = 0; i < series.length; i++) {
      const curr = series[i];
      const prev = i > 0 ? series[i - 1] : null;
      const currSub = curr.subordination_ratio_pct;

      // Screen 1: structural_step_change_drop (strictly non-NULL consecutive pair)
      if (prev && isFiniteNum(prev.subordination_ratio_pct) && isFiniteNum(currSub)) {
        const drop = prev.subordination_ratio_pct - currSub;
        if (drop >= stepDropPctPts) {
          leads.push({
            category: "analyst_review_lead",
            screen: "structural_step_change_drop",
            cnpj: curr.cnpj,
            period: curr.period,
            classe_serie: curr.classe_serie,
            summary:
              `Subordination ratio dropped by ${round4(drop)} pct pts (${round4(prev.subordination_ratio_pct)}% -> ${round4(currSub)}%) between ${prev.period ?? "unknown"} and ${curr.period ?? "unknown"}.`,
            metrics: {
              prev_period: prev.period,
              prev_subordination_ratio_pct: prev.subordination_ratio_pct,
              curr_subordination_ratio_pct: currSub,
              drop_pct_pts: round4(drop),
              threshold_pct_pts: stepDropPctPts,
            },
            disclaimer: SCREEN_DISCLAIMER,
          });
        }
      }

      // Screen 2: rolling_zscore_erosion (trailing non-NULL window only)
      if (isFiniteNum(currSub) && priorSubRatios.length >= zscoreMinHistory) {
        const win = priorSubRatios.slice(-zscoreWindow);
        const mean = win.reduce((acc, x) => acc + x, 0) / win.length;
        const variance = win.reduce((acc, x) => acc + (x - mean) ** 2, 0) / (win.length - 1);
        const std = Math.sqrt(variance);
        if (std > 0) {
          const z = (currSub - mean) / std;
          if (z <= zscoreThreshold) {
            leads.push({
              category: "analyst_review_lead",
              screen: "rolling_zscore_erosion",
              cnpj: curr.cnpj,
              period: curr.period,
              classe_serie: curr.classe_serie,
              summary:
                `Subordination ratio (${round4(currSub)}%) is ${round4(z)} std below its trailing ${win.length}-period mean (${round4(mean)}%).`,
              metrics: {
                curr_subordination_ratio_pct: currSub,
                rolling_mean_pct: round4(mean),
                rolling_std_pct: round4(std),
                z_score: round4(z),
                window_n: win.length,
                threshold_z: zscoreThreshold,
              },
              disclaimer: SCREEN_DISCLAIMER,
            });
          }
        }
      }
      if (isFiniteNum(currSub)) {
        priorSubRatios.push(currSub);
      }

      // Screen 4: restatement_or_newly_null_jump
      const newlyNullFields: string[] = [];
      if (prev) {
        for (const field of TRACKED_NULLABLE_FIELDS) {
          if (prev[field] !== null && prev[field] !== undefined && (curr[field] === null || curr[field] === undefined)) {
            newlyNullFields.push(field);
          }
        }
      }
      const hasRestatement = (isFiniteNum(curr.restatement_count) && curr.restatement_count > 0) || curr.has_fnet_diff === true;
      if (hasRestatement || newlyNullFields.length > 0) {
        const reasons: string[] = [];
        if (hasRestatement) {
          reasons.push(`restatement_count=${curr.restatement_count ?? 0}, has_fnet_diff=${String(curr.has_fnet_diff)}`);
        }
        if (newlyNullFields.length > 0) {
          reasons.push(`newly NULL fields: ${newlyNullFields.join(", ")}`);
        }
        leads.push({
          category: "analyst_review_lead",
          screen: "restatement_or_newly_null_jump",
          cnpj: curr.cnpj,
          period: curr.period,
          classe_serie: curr.classe_serie,
          summary: `Filing metadata or completeness change observed (${reasons.join("; ")}).`,
          metrics: {
            restatement_count: curr.restatement_count,
            latest_restatement_version: curr.latest_restatement_version,
            latest_restatement_delivered_at: curr.latest_restatement_delivered_at,
            has_fnet_diff: curr.has_fnet_diff,
            newly_null_fields: newlyNullFields,
            missing_source_fields: curr.missing_source_fields,
          },
          disclaimer: SCREEN_DISCLAIMER,
        });
      }
    }
  }

  // Screen 3: cross_tranche_return_divergence (per cnpj + period, non-NULL returns only)
  const byFundPeriod = new Map<string, FidcSubordinationRow[]>();
  for (const row of rows) {
    if (!row.period) continue;
    const key = `${row.cnpj}::${row.period}`;
    const list = byFundPeriod.get(key);
    if (list) list.push(row);
    else byFundPeriod.set(key, [row]);
  }

  for (const group of byFundPeriod.values()) {
    const seniorReturns = group
      .filter((r) => isSeniorTier(r.tranche_tier) && isFiniteNum(r.vl_rentab_mes))
      .map((r) => r.vl_rentab_mes as number);
    const subRows = group.filter((r) => isSubordinatedTier(r.tranche_tier) && isFiniteNum(r.vl_rentab_mes));
    if (seniorReturns.length === 0 || subRows.length === 0) continue;

    const seniorMean = seniorReturns.reduce((a, b) => a + b, 0) / seniorReturns.length;
    for (const sub of subRows) {
      const subRet = sub.vl_rentab_mes as number;
      const spread = seniorMean - subRet;
      if (spread >= returnDivergencePctPts) {
        leads.push({
          category: "analyst_review_lead",
          screen: "cross_tranche_return_divergence",
          cnpj: sub.cnpj,
          period: sub.period,
          classe_serie: sub.classe_serie,
          summary:
            `Subordinated tranche return (${round4(subRet)}%) trailed senior tranche average (${round4(seniorMean)}%) by ${round4(spread)} pct pts.`,
          metrics: {
            senior_mean_return_pct: round4(seniorMean),
            subordinated_return_pct: round4(subRet),
            spread_pct_pts: round4(spread),
            threshold_pct_pts: returnDivergencePctPts,
          },
          disclaimer: SCREEN_DISCLAIMER,
        });
      }
    }
  }

  return leads;
}
