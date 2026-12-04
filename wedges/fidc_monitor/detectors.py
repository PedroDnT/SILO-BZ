"""Deterministic FIDC credit & valuation review-lead detectors.

Attribution:
    Ported and adapted from ``PedroDnT/fund-screens`` (master branch):
    - ``src/analyzers/valuation_smoothing.py`` -> ``ValuationSmoothingAnalyzer``
    - ``src/analyzers/concentration.py`` -> ``ConcentrationAnalyzer``
    - ``src/analyzers/fraud_schemes.py`` -> ``ReciprocalExposureAnalyzer``
      (reciprocal same-administrator fund-link logic from ``FraudSchemeDetector.detect_circular_flow``)
    - ``src/explain/signal_registry.py`` -> ``SignalDefinition``, ``SIGNAL_REGISTRY``
    - ``config/constants.py`` -> threshold constants

Data-integrity & compliance contract:
    1. **NULL stays NULL.** Missing values are never imputed, zero-filled, or
       forward-filled.
    2. **Review-lead framing only.** Every emitted object carries
       ``framing="review_lead"`` and ``disclaimer=REVIEW_LEAD_DISCLAIMER``.
       Signals highlight statistical or structural patterns for analyst triage
       and never assert fraud, misconduct, or regulatory violation.
    3. **Pure & deterministic.** No network I/O, no DB writes, no random state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
import statistics
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------------------
# Constants ported from PedroDnT/fund-screens/config/constants.py
# ---------------------------------------------------------------------------
AUTOCORRELATION_THRESHOLD: float = 0.3
STALE_PRICE_PERIODS_DAILY: int = 5
STALE_PRICE_PERIODS_MONTHLY: int = 3
VOLATILITY_RATIO_MIN: float = 0.3
CONCENTRATION_LIMIT_SINGLE_ISSUER: float = 0.20
HHI_LOW: float = 0.10
HHI_MODERATE: float = 0.18
HHI_HIGH: float = 0.25
HHI_CRITICAL: float = 0.40

# FIDC credit-cushion defaults (Wedge A)
DEFAULT_SUBORDINATION_FLOOR_PCT: float = 15.0
DEFAULT_SUBORDINATION_EROSION_PP: float = 3.0
DEFAULT_DELINQUENCY_FLOOR_PCT: float = 10.0
DEFAULT_DELINQUENCY_SPIKE_PP: float = 3.0

REVIEW_LEAD_DISCLAIMER: str = (
    "Review lead only — deterministic statistical/structural signal for analyst "
    "verification; not a verdict, rating, or allegation of misconduct."
)


def _to_float(value: Any) -> float | None:
    """Convert numeric input to finite float, preserving None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(parsed) or math.isinf(parsed):
        return None
    return parsed


def _digits_only(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _is_fund_cota(asset_code: Any) -> bool:
    """Ported from PedroDnT/fund-screens/src/analyzers/concentration.py::_is_fund_cota.

    True when an asset identifier is a 14-digit fund CNPJ (feeder/master structure).
    """
    return len(_digits_only(asset_code)) == 14


def _pct_returns(values: Sequence[float | None]) -> list[float]:
    """Compute period-over-period percentage returns without forward-filling gaps."""
    returns: list[float] = []
    prev: float | None = None
    for raw in values:
        curr = _to_float(raw)
        if curr is None:
            # Break the chain on NULL so we never bridge across missing periods.
            prev = None
            continue
        if prev is not None and prev > 0:
            returns.append((curr - prev) / prev)
        prev = curr
    return returns


def _lag1_autocorrelation(series: Sequence[float]) -> float | None:
    """Sample lag-1 Pearson autocorrelation (matches pandas Series.autocorr(lag=1))."""
    n = len(series)
    if n < 3:
        return None
    x = series[:-1]
    y = series[1:]
    mean_x = statistics.fmean(x)
    mean_y = statistics.fmean(y)
    cov = sum((a - mean_x) * (b - mean_y) for a, b in zip(x, y))
    var_x = sum((a - mean_x) ** 2 for a in x)
    var_y = sum((b - mean_y) ** 2 for b in y)
    denom = math.sqrt(var_x * var_y)
    if denom == 0.0:
        return None
    return cov / denom


def _sample_excess_kurtosis(series: Sequence[float]) -> float | None:
    """Unbiased sample excess kurtosis (Fisher definition, matches pandas .kurtosis())."""
    n = len(series)
    if n < 4:
        return None
    mean_val = statistics.fmean(series)
    diffs = [v - mean_val for v in series]
    m2 = sum(d * d for d in diffs) / (n - 1)
    if m2 <= 0.0:
        return None
    std = math.sqrt(m2)
    z4_sum = sum((d / std) ** 4 for d in diffs)
    term1 = (n * (n + 1)) / ((n - 1) * (n - 2) * (n - 3)) * z4_sum
    term2 = (3 * ((n - 1) ** 2)) / ((n - 2) * (n - 3))
    return term1 - term2


@dataclass(frozen=True)
class SignalDefinition:
    """Ported from PedroDnT/fund-screens/src/explain/signal_registry.py::SignalDefinition."""

    signal_id: str
    title: str
    plain_language_explanation: str
    evidence_fields: tuple[str, ...]
    primary_entities: tuple[str, ...]
    next_steps: tuple[str, ...]
    caveats: tuple[str, ...]
    attribution: str


@dataclass(frozen=True)
class ReviewLeadRecord:
    """Standardized review-lead output emitted by all Wedge A detectors."""

    cnpj: str
    period: str | None
    signal_id: str
    severity: str  # LOW | MEDIUM | HIGH | CRITICAL
    title: str
    explanation: str
    evidence: dict[str, Any]
    next_steps: tuple[str, ...]
    caveats: tuple[str, ...]
    attribution: str
    framing: str = "review_lead"
    disclaimer: str = field(default=REVIEW_LEAD_DISCLAIMER)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cnpj": self.cnpj,
            "period": self.period,
            "signal_id": self.signal_id,
            "severity": self.severity,
            "framing": self.framing,
            "title": self.title,
            "explanation": self.explanation,
            "evidence": self.evidence,
            "next_steps": list(self.next_steps),
            "caveats": list(self.caveats),
            "attribution": self.attribution,
            "disclaimer": self.disclaimer,
        }


# ---------------------------------------------------------------------------
# Signal Registry (ported & expanded from PedroDnT/fund-screens/src/explain/signal_registry.py)
# ---------------------------------------------------------------------------
SIGNAL_REGISTRY: dict[str, SignalDefinition] = {
    "return_autocorrelation": SignalDefinition(
        signal_id="return_autocorrelation",
        title="Elevated quota-return autocorrelation (review lead)",
        plain_language_explanation=(
            "Observed lag-1 autocorrelation in periodic quota returns exceeded the "
            "review threshold. In credit funds this pattern warrants verifying whether "
            "receivables pricing reflects current impairment and market conditions."
        ),
        evidence_fields=("autocorrelation", "threshold", "observations"),
        primary_entities=("FUND",),
        next_steps=(
            "Review the fund's pricing manual and accrual methodology for illiquid receivables.",
            "Cross-check quota stability against aging-bucket migration and provisioning.",
            "Compare return autocorrelation against peer FIDCs in the same receivables sector.",
        ),
        caveats=(
            "Accrual-priced private credit receivables can legitimately exhibit high serial correlation.",
            "Autocorrelation is a statistical review lead and does not establish mispricing.",
        ),
        attribution="Ported from PedroDnT/fund-screens (src/analyzers/valuation_smoothing.py, src/explain/signal_registry.py)",
    ),
    "stale_pricing": SignalDefinition(
        signal_id="stale_pricing",
        title="Consecutive flat quota periods (review lead)",
        plain_language_explanation=(
            "The fund reported identical quota values across multiple consecutive "
            "periods. Analysts should verify whether this reflects closed/frozen share "
            "classes, delayed marking, or an administrative filing carry-forward."
        ),
        evidence_fields=("stale_periods", "threshold", "observations"),
        primary_entities=("FUND",),
        next_steps=(
            "Check whether the tranche is closed, amortizing, or awaiting formal revaluation.",
            "Confirm whether FNET filings include explanatory notes or restatements for the window.",
        ),
        caveats=(
            "Subordinate or closed tranches may legitimately carry unchanged unit values between valuation dates.",
        ),
        attribution="Ported from PedroDnT/fund-screens (src/analyzers/valuation_smoothing.py, src/explain/signal_registry.py)",
    ),
    "low_volatility_ratio": SignalDefinition(
        signal_id="low_volatility_ratio",
        title="Low return volatility relative to peer median (review lead)",
        plain_language_explanation=(
            "Return standard deviation is materially below the cross-sectional peer "
            "median. Worth reviewing alongside credit quality and tranche seniority."
        ),
        evidence_fields=("vol_ratio", "fund_vol", "peer_median_vol", "peer_count"),
        primary_entities=("FUND",),
        next_steps=(
            "Compare tranche seniority (senior vs. subordinate) and benchmark structure against peers.",
            "Check whether PDD / impairment adjustments are reflected in quota moves.",
        ),
        caveats=(
            "Senior tranches with CDI-linked targets legitimately exhibit much lower volatility than subordinate tranches.",
        ),
        attribution="Ported from PedroDnT/fund-screens (src/analyzers/valuation_smoothing.py, src/explain/signal_registry.py)",
    ),
    "return_distribution_anomaly": SignalDefinition(
        signal_id="return_distribution_anomaly",
        title="Platykurtic return distribution (review lead)",
        plain_language_explanation=(
            "Observed quota returns show negative excess kurtosis below -1.0, indicating "
            "unusually thin tails relative to a normal distribution. Review alongside "
            "tranche accrual rules and credit events."
        ),
        evidence_fields=("excess_kurtosis", "threshold", "observations"),
        primary_entities=("FUND",),
        next_steps=(
            "Inspect monthly return history and verify whether credit losses are absorbed by subordinate tranches.",
        ),
        caveats=(
            "Fixed-rate or CDI-capped senior tranches can naturally produce thin-tailed return distributions.",
        ),
        attribution="Ported from PedroDnT/fund-screens (src/analyzers/valuation_smoothing.py, src/explain/signal_registry.py)",
    ),
    "concentration_hhi": SignalDefinition(
        signal_id="concentration_hhi",
        title="Elevated debtor/originator concentration (HHI review lead)",
        plain_language_explanation=(
            "The Herfindahl-Hirschman Index (HHI) across reported exposures exceeded "
            "the review threshold, indicating that portfolio credit performance is "
            "heavily driven by a small number of counterparties."
        ),
        evidence_fields=("hhi", "top1_pct", "top5_pct", "num_positions", "threshold"),
        primary_entities=("FUND",),
        next_steps=(
            "Verify concentration limits in the fund's regulamento (e.g., single-sacado or single-cedente caps).",
            "Assess whether subordination cushion is sized to absorb top-1 / top-5 counterparty default.",
        ),
        caveats=(
            "Single-originator (FIDC mono-cedente) or captive-supply-chain structures are common and explicitly disclosed.",
            "Concentration alone is a risk-sizing review lead, not a compliance breach.",
        ),
        attribution="Ported from PedroDnT/fund-screens (src/analyzers/concentration.py, src/explain/signal_registry.py)",
    ),
    "concentration_top1": SignalDefinition(
        signal_id="concentration_top1",
        title="Single-counterparty exposure above review threshold (review lead)",
        plain_language_explanation=(
            "The largest single reported debtor or originator share exceeds the "
            "baseline diversification threshold. Review against the fund's mandate and "
            "credit enhancement."
        ),
        evidence_fields=("top1_pct", "threshold_pct", "hhi", "num_positions", "is_feeder_fund"),
        primary_entities=("FUND",),
        next_steps=(
            "Check regulamento exemptions (e.g., professional-investor FIDC or co-obligation guarantees).",
            "Cross-check top-1 exposure against subordinate tranche NAV.",
        ),
        caveats=(
            "Qualified/professional FIDCs may legally hold concentrated positions when disclosed in the regulamento.",
        ),
        attribution="Ported from PedroDnT/fund-screens (src/analyzers/concentration.py, src/explain/signal_registry.py)",
    ),
    "reciprocal_fund_link": SignalDefinition(
        signal_id="reciprocal_fund_link",
        title="Reciprocal same-administrator fund link (review lead)",
        plain_language_explanation=(
            "Two funds under the same administrator hold reciprocal positions in each "
            "other. Structural review is warranted to confirm permitted cross-holdings "
            "and independent valuation."
        ),
        evidence_fields=("admin_cnpj", "counterparty_cnpj", "forward_value", "reverse_value", "total_value"),
        primary_entities=("ADMINISTRATOR", "FUND"),
        next_steps=(
            "Inspect fund regulations for permitted inter-fund allocations and fee-rebate rules.",
            "Verify independent valuation and liquidity terms for both vehicles.",
        ),
        caveats=(
            "Same-administrator structures can be legitimate; internal records are required to assess economic substance.",
        ),
        attribution="Adapted from PedroDnT/fund-screens (src/analyzers/fraud_schemes.py::FraudSchemeDetector.detect_circular_flow)",
    ),
    "subordination_cushion_erosion": SignalDefinition(
        signal_id="subordination_cushion_erosion",
        title="Subordination cushion below floor or eroding (review lead)",
        plain_language_explanation=(
            "Reported subordinate-tranche share of total tranche NAV fell below the "
            "monitoring floor or declined materially over the lookback window. "
            "Credit-enhancement coverage for senior holders merits analyst review."
        ),
        evidence_fields=(
            "subordination_ratio_pct",
            "prior_subordination_ratio_pct",
            "delta_pp",
            "floor_pct",
            "erosion_threshold_pp",
        ),
        primary_entities=("FUND",),
        next_steps=(
            "Check the fund's regulamento for minimum subordination ratio (indice de subordinação) covenants.",
            "Verify whether subordinate redemptions, amortizations, or credit losses drove the ratio move.",
            "Check recent FNET assemblies or Fatos Relevantes for covenant waivers.",
        ),
        caveats=(
            "Tranche labels are parsed as filed in CVM tab X; non-standard naming can affect automated classification.",
            "Scheduled senior amortization or planned restructuring can alter ratios without credit stress.",
        ),
        attribution="Wedge A FIDC Credit Monitor over SILO-BZ cvm_fidc_tranche",
    ),
    "delinquency_spike": SignalDefinition(
        signal_id="delinquency_spike",
        title="Elevated or rising FIDC delinquency ratio (review lead)",
        plain_language_explanation=(
            "Reported overdue receivables as a share of NAV exceeded the monitoring "
            "floor or increased materially over the lookback window."
        ),
        evidence_fields=(
            "delinquency_pct",
            "prior_delinquency_pct",
            "delta_pp",
            "overdue_90d_plus_share_pct",
            "floor_pct",
        ),
        primary_entities=("FUND",),
        next_steps=(
            "Inspect the aging ladder (1-30d through >1080d) to distinguish short-term operational lag from structural default.",
            "Compare overdue balance against subordinate tranche NAV and provisioning (PDD).",
            "Check if NAV contraction (denominator effect) drove the ratio jump.",
        ),
        caveats=(
            "Distressed/NPL FIDCs (FIDC-NP) structurally hold high overdue balances by mandate.",
            "Denominator effects from planned senior redemptions can raise delinquency % without new defaults.",
        ),
        attribution="Wedge A FIDC Credit Monitor over SILO-BZ cvm_fidc_aging / cvm_fidc_mensal",
    ),
    "restatement_material_change": SignalDefinition(
        signal_id="restatement_material_change",
        title="FNET restatement filing detected (review lead)",
        plain_language_explanation=(
            "A fund re-filed a regulatory report (versao > 1, modality RE or RC) in "
            "FNET. Review the version diff to verify whether delinquency, NAV, or "
            "tranche figures changed materially."
        ),
        evidence_fields=("fnet_id", "previous_fnet_id", "versao", "modalidade", "lag_days", "n_fields_changed"),
        primary_entities=("FUND",),
        next_steps=(
            "Inspect field-level XML diffs via api.fund_restatement_diff(fnet_id, previous_fnet_id).",
            "Distinguish CVM-required restatements (RC) from voluntary administrative corrections (RE).",
        ),
        caveats=(
            "Most RE filings correct minor formatting or administrative fields; always inspect the diff before escalating.",
        ),
        attribution="Wedge A FIDC Credit Monitor over SILO-BZ fnet_document / fnet_document_diff",
    ),
}


def _make_lead(
    *,
    cnpj: str,
    period: str | None,
    signal_id: str,
    severity: str,
    evidence: dict[str, Any],
) -> ReviewLeadRecord:
    defn = SIGNAL_REGISTRY[signal_id]
    return ReviewLeadRecord(
        cnpj=cnpj,
        period=period,
        signal_id=signal_id,
        severity=severity,
        title=defn.title,
        explanation=defn.plain_language_explanation,
        evidence=evidence,
        next_steps=defn.next_steps,
        caveats=defn.caveats,
        attribution=defn.attribution,
    )


class ValuationSmoothingAnalyzer:
    """Ported from PedroDnT/fund-screens/src/analyzers/valuation_smoothing.py.

    Detects return autocorrelation, stale pricing, low peer volatility ratio,
    and platykurtic return distributions, emitting review leads only.
    """

    def __init__(
        self,
        *,
        autocorr_threshold: float = AUTOCORRELATION_THRESHOLD,
        stale_periods_threshold: int = STALE_PRICE_PERIODS_MONTHLY,
        volatility_ratio_min: float = VOLATILITY_RATIO_MIN,
        min_return_observations: int = 12,
        min_kurtosis_observations: int = 24,
    ) -> None:
        self.autocorr_threshold = autocorr_threshold
        self.stale_periods_threshold = stale_periods_threshold
        self.volatility_ratio_min = volatility_ratio_min
        self.min_return_observations = min_return_observations
        self.min_kurtosis_observations = min_kurtosis_observations

    @staticmethod
    def _autocorr_severity(autocorr: float) -> str:
        if autocorr > 0.7:
            return "CRITICAL"
        if autocorr > 0.5:
            return "HIGH"
        if autocorr > 0.3:
            return "MEDIUM"
        return "LOW"

    def detect_autocorrelation(
        self,
        cnpj: str,
        quota_series: Sequence[float | None],
        period: str | None = None,
    ) -> ReviewLeadRecord | None:
        returns = _pct_returns(quota_series)
        if len(returns) < self.min_return_observations:
            return None
        autocorr = _lag1_autocorrelation(returns)
        if autocorr is None or autocorr <= self.autocorr_threshold:
            return None
        return _make_lead(
            cnpj=cnpj,
            period=period,
            signal_id="return_autocorrelation",
            severity=self._autocorr_severity(autocorr),
            evidence={
                "autocorrelation": round(autocorr, 4),
                "threshold": self.autocorr_threshold,
                "observations": len(returns),
            },
        )

    def detect_stale_pricing(
        self,
        cnpj: str,
        quota_series: Sequence[float | None],
        period: str | None = None,
    ) -> ReviewLeadRecord | None:
        cleaned = [_to_float(v) for v in quota_series]
        max_stale = 0
        current_stale = 0
        prev: float | None = None
        valid_count = 0
        for val in cleaned:
            if val is None:
                prev = None
                current_stale = 0
                continue
            valid_count += 1
            if prev is not None and val == prev:
                current_stale += 1
                if current_stale > max_stale:
                    max_stale = current_stale
            else:
                current_stale = 0
            prev = val

        if valid_count < self.stale_periods_threshold + 1 or max_stale < self.stale_periods_threshold:
            return None
        severity = "CRITICAL" if max_stale >= 15 else "HIGH" if max_stale >= 10 else "MEDIUM"
        return _make_lead(
            cnpj=cnpj,
            period=period,
            signal_id="stale_pricing",
            severity=severity,
            evidence={
                "stale_periods": max_stale,
                "threshold": self.stale_periods_threshold,
                "observations": valid_count,
            },
        )

    def detect_low_volatility_ratio(
        self,
        peer_quota_series: Mapping[str, Sequence[float | None]],
        period: str | None = None,
    ) -> list[ReviewLeadRecord]:
        fund_vols: dict[str, float] = {}
        for cnpj, series in peer_quota_series.items():
            returns = _pct_returns(series)
            if len(returns) < self.min_return_observations:
                continue
            fund_vols[cnpj] = statistics.stdev(returns)

        if len(fund_vols) < 5:
            return []

        median_vol = statistics.median(fund_vols.values())
        if median_vol <= 0.0:
            return []

        leads: list[ReviewLeadRecord] = []
        for cnpj, vol in sorted(fund_vols.items()):
            ratio = vol / median_vol
            if 0.0 < ratio < self.volatility_ratio_min:
                leads.append(
                    _make_lead(
                        cnpj=cnpj,
                        period=period,
                        signal_id="low_volatility_ratio",
                        severity="HIGH" if ratio < 0.15 else "MEDIUM",
                        evidence={
                            "vol_ratio": round(ratio, 4),
                            "fund_vol": round(vol, 6),
                            "peer_median_vol": round(median_vol, 6),
                            "peer_count": len(fund_vols),
                        },
                    )
                )
        return leads

    def detect_distribution_anomaly(
        self,
        cnpj: str,
        quota_series: Sequence[float | None],
        period: str | None = None,
    ) -> ReviewLeadRecord | None:
        returns = _pct_returns(quota_series)
        if len(returns) < self.min_kurtosis_observations:
            return None
        kurt = _sample_excess_kurtosis(returns)
        if kurt is None or kurt >= -1.0:
            return None
        return _make_lead(
            cnpj=cnpj,
            period=period,
            signal_id="return_distribution_anomaly",
            severity="MEDIUM",
            evidence={
                "excess_kurtosis": round(kurt, 4),
                "threshold": -1.0,
                "observations": len(returns),
            },
        )


class ConcentrationAnalyzer:
    """Ported from PedroDnT/fund-screens/src/analyzers/concentration.py.

    Computes Herfindahl-Hirschman Index (HHI) and Top-N concentration over FIDC
    debtors (tab VIII) or originators (tab I), preserving NULLs when data is absent.
    """

    def __init__(
        self,
        *,
        hhi_high: float = HHI_HIGH,
        hhi_critical: float = HHI_CRITICAL,
        single_counterparty_limit_pct: float = CONCENTRATION_LIMIT_SINGLE_ISSUER * 100.0,
    ) -> None:
        self.hhi_high = hhi_high
        self.hhi_critical = hhi_critical
        self.single_counterparty_limit_pct = single_counterparty_limit_pct

    @staticmethod
    def calculate_herfindahl_index(values: Sequence[float | None]) -> float | None:
        """HHI = sum(weight_i^2). Returns None when no positive values exist."""
        positive = [v for raw in values if (v := _to_float(raw)) is not None and v > 0.0]
        if not positive:
            return None
        total = sum(positive)
        if total <= 0.0:
            return None
        return sum((v / total) ** 2 for v in positive)

    def analyze_exposures(
        self,
        *,
        cnpj: str,
        period: str | None,
        exposures: Sequence[tuple[str | None, float | None]],
        total_denominator: float | None = None,
    ) -> tuple[dict[str, Any], list[ReviewLeadRecord]]:
        """Analyze counterparty exposures ``(identifier, value)`` and emit review leads."""
        valid: list[tuple[str | None, float]] = [
            (ident, val)
            for ident, raw in exposures
            if (val := _to_float(raw)) is not None and val > 0.0
        ]
        if not valid:
            return (
                {
                    "num_positions": 0,
                    "hhi": None,
                    "top1_pct": None,
                    "top5_pct": None,
                    "top10_pct": None,
                    "is_feeder_fund": False,
                },
                [],
            )

        valid.sort(key=lambda item: item[1], reverse=True)
        exposure_sum = sum(v for _, v in valid)
        denom = _to_float(total_denominator)
        effective_denom = denom if (denom is not None and denom > 0.0) else exposure_sum

        weights = [v / exposure_sum for _, v in valid]
        hhi = sum(w * w for w in weights)
        top1_ident, top1_val = valid[0]
        top1_pct = (top1_val / effective_denom) * 100.0
        top5_pct = (sum(v for _, v in valid[:5]) / effective_denom) * 100.0
        top10_pct = (sum(v for _, v in valid[:10]) / effective_denom) * 100.0
        is_feeder = _is_fund_cota(top1_ident) if top1_ident is not None else False

        metrics = {
            "num_positions": len(valid),
            "hhi": round(hhi, 4),
            "top1_pct": round(top1_pct, 2),
            "top5_pct": round(top5_pct, 2),
            "top10_pct": round(top10_pct, 2),
            "is_feeder_fund": is_feeder,
        }

        leads: list[ReviewLeadRecord] = []
        if not is_feeder and hhi >= self.hhi_high:
            severity = "CRITICAL" if hhi >= self.hhi_critical else "HIGH"
            leads.append(
                _make_lead(
                    cnpj=cnpj,
                    period=period,
                    signal_id="concentration_hhi",
                    severity=severity,
                    evidence={
                        "hhi": metrics["hhi"],
                        "top1_pct": metrics["top1_pct"],
                        "top5_pct": metrics["top5_pct"],
                        "num_positions": metrics["num_positions"],
                        "threshold": self.hhi_high,
                    },
                )
            )

        if not is_feeder and top1_pct > self.single_counterparty_limit_pct:
            severity = "HIGH" if top1_pct >= 50.0 else "MEDIUM"
            leads.append(
                _make_lead(
                    cnpj=cnpj,
                    period=period,
                    signal_id="concentration_top1",
                    severity=severity,
                    evidence={
                        "top1_pct": metrics["top1_pct"],
                        "threshold_pct": self.single_counterparty_limit_pct,
                        "hhi": metrics["hhi"],
                        "num_positions": metrics["num_positions"],
                        "is_feeder_fund": is_feeder,
                    },
                )
            )

        return metrics, leads


class ReciprocalExposureAnalyzer:
    """Adapted from PedroDnT/fund-screens/src/analyzers/fraud_schemes.py::FraudSchemeDetector.detect_circular_flow.

    Identifies reciprocal fund-to-fund holdings under the same administrator
    (A holds B and B holds A, A != B) and emits strictly framed review leads.
    """

    def detect_reciprocal_links(
        self,
        *,
        fund_to_admin: Mapping[str, str],
        holdings: Sequence[Mapping[str, Any]],
        period: str | None = None,
    ) -> list[ReviewLeadRecord]:
        # Aggregate directed edges (admin, holder, asset) -> total value
        edges: dict[tuple[str, str, str], float] = {}
        for row in holdings:
            holder = str(row.get("holder_cnpj") or "").strip()
            asset = str(row.get("asset_cnpj") or "").strip()
            val = _to_float(row.get("value"))
            if not holder or not asset or holder == asset or val is None or val <= 0.0:
                continue
            holder_admin = fund_to_admin.get(holder)
            asset_admin = fund_to_admin.get(asset)
            if not holder_admin or holder_admin != asset_admin:
                continue
            key = (holder_admin, holder, asset)
            edges[key] = edges.get(key, 0.0) + val

        seen_pairs: set[tuple[str, str, str]] = set()
        leads: list[ReviewLeadRecord] = []
        for (admin_cnpj, fund_a, fund_b), forward_val in sorted(edges.items()):
            reverse_val = edges.get((admin_cnpj, fund_b, fund_a))
            if reverse_val is None:
                continue
            lo, hi = sorted((fund_a, fund_b))
            pair_key = (admin_cnpj, lo, hi)
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            total_val = round(forward_val + reverse_val, 2)
            for primary, counterparty, fwd, rev in (
                (lo, hi, edges[(admin_cnpj, lo, hi)], edges[(admin_cnpj, hi, lo)]),
                (hi, lo, edges[(admin_cnpj, hi, lo)], edges[(admin_cnpj, lo, hi)]),
            ):
                leads.append(
                    _make_lead(
                        cnpj=primary,
                        period=period,
                        signal_id="reciprocal_fund_link",
                        severity="HIGH",
                        evidence={
                            "admin_cnpj": admin_cnpj,
                            "counterparty_cnpj": counterparty,
                            "forward_value": round(fwd, 2),
                            "reverse_value": round(rev, 2),
                            "total_value": total_val,
                        },
                    )
                )
        return leads


class SubordinationCushionMonitor:
    """FIDC senior/mezzanine/subordinate cushion monitor over cvm_fidc_tranche."""

    def __init__(
        self,
        *,
        floor_pct: float = DEFAULT_SUBORDINATION_FLOOR_PCT,
        erosion_pp: float = DEFAULT_SUBORDINATION_EROSION_PP,
    ) -> None:
        self.floor_pct = floor_pct
        self.erosion_pp = erosion_pp

    @staticmethod
    def classify_tranche(classe_serie: str | None) -> str:
        label = (classe_serie or "").strip().lower()
        if "subordin" in label:
            return "subordinate"
        if "mezanin" in label:
            return "mezzanine"
        if "senior" in label or "sênior" in label:
            return "senior"
        if "unic" in label or "únic" in label:
            return "single_class"
        return "other"

    @classmethod
    def compute_subordination_ratio_pct(
        cls,
        tranche_rows: Sequence[Mapping[str, Any]],
    ) -> float | None:
        """Compute subordinate NAV / total tranche NAV (%). Returns None if missing."""
        total_nav = 0.0
        sub_nav = 0.0
        has_senior_or_mezz = False
        has_sub = False
        for row in tranche_rows:
            quotas = _to_float(row.get("quotas"))
            quota_value = _to_float(row.get("quota_value"))
            if quotas is None or quota_value is None or quotas <= 0.0 or quota_value <= 0.0:
                continue
            nav = quotas * quota_value
            bucket = cls.classify_tranche(row.get("classe_serie"))
            total_nav += nav
            if bucket == "subordinate":
                sub_nav += nav
                has_sub = True
            elif bucket in ("senior", "mezzanine"):
                has_senior_or_mezz = True

        if total_nav <= 0.0 or (not has_sub and not has_senior_or_mezz):
            return None
        return round((sub_nav / total_nav) * 100.0, 2)

    def evaluate(
        self,
        *,
        cnpj: str,
        period: str | None,
        current_ratio_pct: float | None,
        prior_ratio_pct: float | None = None,
    ) -> ReviewLeadRecord | None:
        curr = _to_float(current_ratio_pct)
        if curr is None:
            return None
        prior = _to_float(prior_ratio_pct)
        delta_pp = round(curr - prior, 2) if prior is not None else None

        breached_floor = curr < self.floor_pct
        eroded = delta_pp is not None and delta_pp <= -self.erosion_pp
        if not breached_floor and not eroded:
            return None

        if curr < 5.0 or (delta_pp is not None and delta_pp <= -10.0):
            severity = "CRITICAL"
        elif curr < 10.0 or (delta_pp is not None and delta_pp <= -5.0):
            severity = "HIGH"
        else:
            severity = "MEDIUM"

        return _make_lead(
            cnpj=cnpj,
            period=period,
            signal_id="subordination_cushion_erosion",
            severity=severity,
            evidence={
                "subordination_ratio_pct": round(curr, 2),
                "prior_subordination_ratio_pct": round(prior, 2) if prior is not None else None,
                "delta_pp": delta_pp,
                "floor_pct": self.floor_pct,
                "erosion_threshold_pp": self.erosion_pp,
            },
        )


class DelinquencySpikeDetector:
    """FIDC delinquency level and spike detector over cvm_fidc_aging / cvm_fidc_mensal."""

    def __init__(
        self,
        *,
        floor_pct: float = DEFAULT_DELINQUENCY_FLOOR_PCT,
        spike_pp: float = DEFAULT_DELINQUENCY_SPIKE_PP,
    ) -> None:
        self.floor_pct = floor_pct
        self.spike_pp = spike_pp

    def evaluate(
        self,
        *,
        cnpj: str,
        period: str | None,
        delinquency_pct: float | None,
        prior_delinquency_pct: float | None = None,
        overdue_90d_plus_share_pct: float | None = None,
    ) -> ReviewLeadRecord | None:
        curr = _to_float(delinquency_pct)
        if curr is None:
            return None
        prior = _to_float(prior_delinquency_pct)
        delta_pp = round(curr - prior, 2) if prior is not None else None
        share_90 = _to_float(overdue_90d_plus_share_pct)

        high_level = curr >= self.floor_pct
        spiked = delta_pp is not None and delta_pp >= self.spike_pp
        if not high_level and not spiked:
            return None

        if curr >= 25.0 or (delta_pp is not None and delta_pp >= 10.0):
            severity = "CRITICAL"
        elif curr >= 15.0 or (delta_pp is not None and delta_pp >= 5.0):
            severity = "HIGH"
        else:
            severity = "MEDIUM"

        return _make_lead(
            cnpj=cnpj,
            period=period,
            signal_id="delinquency_spike",
            severity=severity,
            evidence={
                "delinquency_pct": round(curr, 2),
                "prior_delinquency_pct": round(prior, 2) if prior is not None else None,
                "delta_pp": delta_pp,
                "overdue_90d_plus_share_pct": round(share_90, 2) if share_90 is not None else None,
                "floor_pct": self.floor_pct,
            },
        )
