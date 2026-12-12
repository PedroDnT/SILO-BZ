"""Deterministic statistical screens for FIDC subordination tracking.

Ported from the deterministic detector primitives in ``funds_fraud_alert``
(statistics, severity classification, and anomaly detection). Pure Python:
no LLM calls, no network I/O, and zero silent backfill of missing values.

All emitted records are framed strictly as ``analyst_review_lead`` items with
factual, numeric rationales — never allegations of breach, default, or fraud.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
import math
from statistics import mean, median, stdev
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

DISCLAIMER = (
    "Deterministic statistical analyst review lead only; "
    "not an allegation of breach, default, or fraud."
)

Severity = Literal["LOW", "MEDIUM", "HIGH"]

_SEVERITY_RANK: dict[str, int] = {
    "HIGH": 3,
    "MEDIUM": 2,
    "LOW": 1,
}

_MODIFIED_Z_CONSTANT = 0.6745

_CORE_SUBORDINATION_FIELDS = frozenset(
    {
        "subordination_ratio_pct",
        "subordinated_plus_mezz_ratio_pct",
        "cushion_vs_min_bps",
        "vl_cota",
        "qt_cota",
        "implied_tranche_pl",
        "fund_vl_patrim_liq",
    }
)


class SubordinationReviewLead(BaseModel):
    """Non-accusatory statistical review lead produced by FIDC screens."""

    model_config = ConfigDict(frozen=True)

    detector: str
    severity: Severity
    cnpj: str
    period: str
    classe_serie: str | None
    id_subclasse: str | None = None
    metric_name: str
    observed_value: float | None
    baseline_value: float | None
    z_score: float | None = None
    rationale: str
    framing: Literal["analyst_review_lead"] = "analyst_review_lead"
    disclaimer: str = DISCLAIMER


class ScreenConfig(BaseModel):
    """Thresholds and window parameters for the 4 deterministic FIDC screens."""

    model_config = ConfigDict(frozen=True)

    # 1. structural_subordination_drop
    step_drop_abs_pp: float = 5.0
    step_drop_rel_pct: float = 25.0
    step_drop_min_abs_for_rel_pp: float = 0.5
    step_drop_high_abs_pp: float = 10.0
    step_drop_high_rel_pct: float = 40.0

    # 2. rolling_zscore_erosion
    rolling_window: int = 12
    min_rolling_window: int = 4
    zscore_threshold: float = 3.0
    zscore_high_threshold: float = 4.0
    min_ratio_erosion_pp: float = 1.0
    min_cushion_erosion_bps: float = 50.0

    # 3. cross_tranche_divergence
    cross_tranche_spread_pp: float = 5.0
    cross_tranche_high_spread_pp: float = 10.0


# ---------------------------------------------------------------------------
# Statistical primitives (ported from funds_fraud_alert/statistics.py)
# ---------------------------------------------------------------------------


def calculate_mad(values: Sequence[float]) -> float:
    """Calculate Median Absolute Deviation (MAD) for a non-empty sequence."""
    if not values:
        return 0.0
    med = median(values)
    return float(median([abs(v - med) for v in values]))


def calculate_z_score(
    value: float,
    baseline: Sequence[float],
    *,
    robust: bool = False,
) -> float | None:
    """Compute classic or modified (median/MAD) Z-score against *baseline*.

    Returns ``None`` when the baseline has fewer than 2 observations or zero
    dispersion, rather than fabricating a finite score or dividing by zero.
    """
    if len(baseline) < 2:
        return None

    if robust:
        med = float(median(baseline))
        mad = calculate_mad(baseline)
        if mad == 0.0:
            return None
        return _MODIFIED_Z_CONSTANT * (value - med) / mad

    avg = float(mean(baseline))
    sd = float(stdev(baseline))
    if sd == 0.0:
        return None
    return (value - avg) / sd


# ---------------------------------------------------------------------------
# Row access & normalization helpers (zero silent backfill)
# ---------------------------------------------------------------------------


def _get_field(row: Mapping[str, Any] | Any, name: str) -> Any:
    if isinstance(row, Mapping):
        return row.get(name)
    return getattr(row, name, None)


def _to_float_or_none(value: Any) -> float | None:
    """Convert numeric values to finite float; preserve None/NaN as None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _to_int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_bool_or_none(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "t", "1", "yes"}:
            return True
        if lowered in {"false", "f", "0", "no"}:
            return False
    return None


def _normalize_period(row: Mapping[str, Any] | Any) -> str:
    raw = _get_field(row, "period")
    if raw is None:
        raw = _get_field(row, "reference_date")
    if raw is None:
        return ""
    if isinstance(raw, datetime):
        return raw.date().isoformat()
    if isinstance(raw, date):
        return raw.isoformat()
    text = str(raw).strip()
    if "T" in text:
        return text.split("T", 1)[0]
    if " " in text:
        return text.split(" ", 1)[0]
    return text


def _normalize_str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _parse_missing_fields(value: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(",") if p.strip()]
        return frozenset(parts)
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return frozenset(str(item).strip() for item in value if item is not None and str(item).strip())
    if isinstance(value, (set, frozenset)):
        return frozenset(str(item).strip() for item in value if item is not None and str(item).strip())
    return frozenset()


def _classify_tranche_role(row: Mapping[str, Any] | Any) -> str | None:
    """Classify a row into 'senior', 'subordinated', 'mezzanine', or None."""
    tier = _normalize_str_or_none(_get_field(row, "tranche_tier"))
    classe = _normalize_str_or_none(_get_field(row, "classe_serie"))
    candidate = (tier or classe or "").lower()
    if not candidate:
        return None
    if "mezz" in candidate or "mezanino" in candidate:
        return "mezzanine"
    if "senior" in candidate or "sênior" in candidate or candidate in {"sr", "sen"}:
        return "senior"
    if "subordin" in candidate or "junior" in candidate or "júnior" in candidate or candidate in {"sub", "jr"}:
        return "subordinated"
    return None


def _group_rows_by_tranche(
    rows: Sequence[Mapping[str, Any]],
) -> dict[tuple[str, str | None, str | None], list[Mapping[str, Any]]]:
    """Group rows strictly by (cnpj, id_subclasse, classe_serie), ascending by period."""
    grouped: dict[tuple[str, str | None, str | None], list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        cnpj = str(_get_field(row, "cnpj") or "").strip()
        id_subclasse = _normalize_str_or_none(_get_field(row, "id_subclasse"))
        classe_serie = _normalize_str_or_none(_get_field(row, "classe_serie"))
        grouped[(cnpj, id_subclasse, classe_serie)].append(row)

    for key in grouped:
        grouped[key].sort(key=_normalize_period)
    return grouped


# ---------------------------------------------------------------------------
# Detector 1: structural_subordination_drop
# ---------------------------------------------------------------------------


def detect_structural_subordination_drop(
    grouped: Mapping[tuple[str, str | None, str | None], Sequence[Mapping[str, Any]]],
    config: ScreenConfig,
) -> list[SubordinationReviewLead]:
    """Detect single-period step-change drops in subordination ratios."""
    leads: list[SubordinationReviewLead] = []
    metrics = ("subordination_ratio_pct", "subordinated_plus_mezz_ratio_pct")

    for (cnpj, id_subclasse, classe_serie), series in grouped.items():
        if len(series) < 2:
            continue

        for idx in range(1, len(series)):
            prev_row = series[idx - 1]
            curr_row = series[idx]
            prev_period = _normalize_period(prev_row)
            curr_period = _normalize_period(curr_row)

            for metric in metrics:
                prev_val = _to_float_or_none(_get_field(prev_row, metric))
                curr_val = _to_float_or_none(_get_field(curr_row, metric))
                if prev_val is None or curr_val is None:
                    continue

                abs_drop = prev_val - curr_val
                if abs_drop <= 0.0:
                    continue

                rel_drop_pct = (abs_drop / prev_val) * 100.0 if prev_val > 0.0 else None

                abs_triggered = abs_drop >= config.step_drop_abs_pp
                rel_triggered = (
                    rel_drop_pct is not None
                    and rel_drop_pct >= config.step_drop_rel_pct
                    and abs_drop >= config.step_drop_min_abs_for_rel_pp
                )
                if not (abs_triggered or rel_triggered):
                    continue

                if abs_drop >= config.step_drop_high_abs_pp or (
                    rel_drop_pct is not None and rel_drop_pct >= config.step_drop_high_rel_pct
                ):
                    severity: Severity = "HIGH"
                else:
                    severity = "MEDIUM"

                rel_text = f"{rel_drop_pct:.1f}% relative decline" if rel_drop_pct is not None else "n/a relative"
                rationale = (
                    f"{metric} declined by {abs_drop:.2f} pp "
                    f"(from {prev_val:.2f}% in {prev_period} to {curr_val:.2f}% in {curr_period}; "
                    f"{rel_text})."
                )

                leads.append(
                    SubordinationReviewLead(
                        detector="structural_subordination_drop",
                        severity=severity,
                        cnpj=cnpj,
                        period=curr_period,
                        classe_serie=classe_serie,
                        id_subclasse=id_subclasse,
                        metric_name=metric,
                        observed_value=round(curr_val, 6),
                        baseline_value=round(prev_val, 6),
                        z_score=None,
                        rationale=rationale,
                    )
                )

    return leads


# ---------------------------------------------------------------------------
# Detector 2: rolling_zscore_erosion
# ---------------------------------------------------------------------------


def detect_rolling_zscore_erosion(
    grouped: Mapping[tuple[str, str | None, str | None], Sequence[Mapping[str, Any]]],
    config: ScreenConfig,
) -> list[SubordinationReviewLead]:
    """Detect statistically unusual downward erosion using rolling Z-scores."""
    leads: list[SubordinationReviewLead] = []
    metric_specs = (
        ("subordination_ratio_pct", config.min_ratio_erosion_pp, "%"),
        ("cushion_vs_min_bps", config.min_cushion_erosion_bps, " bps"),
    )

    for (cnpj, id_subclasse, classe_serie), series in grouped.items():
        if len(series) <= config.min_rolling_window:
            continue

        for metric, min_erosion, unit in metric_specs:
            # Keep only prior non-NULL observations in the trailing window;
            # never coerce None to 0.0.
            history: list[float] = []
            for row in series:
                curr_val = _to_float_or_none(_get_field(row, metric))
                if curr_val is None:
                    continue

                window = history[-config.rolling_window :]
                if len(window) >= config.min_rolling_window:
                    robust_z = calculate_z_score(curr_val, window, robust=True)
                    if robust_z is not None:
                        z_val = robust_z
                        baseline_val = float(median(window))
                        method = "modified median/MAD"
                    else:
                        classic_z = calculate_z_score(curr_val, window, robust=False)
                        z_val = classic_z
                        baseline_val = float(mean(window))
                        method = "classic mean/std"

                    if (
                        z_val is not None
                        and z_val <= -config.zscore_threshold
                        and (baseline_val - curr_val) >= min_erosion
                    ):
                        severity: Severity = (
                            "HIGH" if abs(z_val) >= config.zscore_high_threshold else "MEDIUM"
                        )
                        curr_period = _normalize_period(row)
                        rationale = (
                            f"{metric} observed at {curr_val:.2f}{unit} in {curr_period} vs "
                            f"trailing {len(window)}-period baseline of {baseline_val:.2f}{unit} "
                            f"(z={z_val:.2f}, {method})."
                        )
                        leads.append(
                            SubordinationReviewLead(
                                detector="rolling_zscore_erosion",
                                severity=severity,
                                cnpj=cnpj,
                                period=curr_period,
                                classe_serie=classe_serie,
                                id_subclasse=id_subclasse,
                                metric_name=metric,
                                observed_value=round(curr_val, 6),
                                baseline_value=round(baseline_val, 6),
                                z_score=round(z_val, 4),
                                rationale=rationale,
                            )
                        )

                history.append(curr_val)

    return leads


# ---------------------------------------------------------------------------
# Detector 3: cross_tranche_divergence
# ---------------------------------------------------------------------------


def detect_cross_tranche_divergence(
    grouped: Mapping[tuple[str, str | None, str | None], Sequence[Mapping[str, Any]]],
    config: ScreenConfig,
) -> list[SubordinationReviewLead]:
    """Detect senior vs subordinated return divergence within the same (cnpj, period)."""
    leads: list[SubordinationReviewLead] = []

    # First derive per-row return within each tranche series (using vl_rentab_mes
    # if present, otherwise period-over-period vl_cota % return).
    # Bucket by (cnpj, period).
    by_fund_period: dict[
        tuple[str, str],
        list[tuple[str, str | None, str | None, float, str]],
    ] = defaultdict(list)

    for (cnpj, id_subclasse, classe_serie), series in grouped.items():
        prev_vl_cota: float | None = None
        for row in series:
            period = _normalize_period(row)
            curr_vl_cota = _to_float_or_none(_get_field(row, "vl_cota"))
            rentab = _to_float_or_none(_get_field(row, "vl_rentab_mes"))

            ret_val: float | None = None
            ret_source: str = ""
            if rentab is not None:
                ret_val = rentab
                ret_source = "vl_rentab_mes"
            elif curr_vl_cota is not None and prev_vl_cota is not None and prev_vl_cota > 0.0:
                ret_val = ((curr_vl_cota - prev_vl_cota) / prev_vl_cota) * 100.0
                ret_source = "vl_cota_return"

            prev_vl_cota = curr_vl_cota

            role = _classify_tranche_role(row)
            if role in {"senior", "subordinated"} and ret_val is not None:
                by_fund_period[(cnpj, period)].append(
                    (role, id_subclasse, classe_serie, ret_val, ret_source)
                )

    for (cnpj, period), entries in by_fund_period.items():
        senior_rets = [ret for role, _, _, ret, _ in entries if role == "senior"]
        sub_entries = [entry for entry in entries if entry[0] == "subordinated"]
        if not senior_rets or not sub_entries:
            continue

        senior_ref = float(median(senior_rets))
        for _, id_subclasse, classe_serie, sub_ret, ret_source in sub_entries:
            spread_pp = abs(sub_ret - senior_ref)
            if spread_pp < config.cross_tranche_spread_pp:
                continue

            severity: Severity = (
                "HIGH" if spread_pp >= config.cross_tranche_high_spread_pp else "MEDIUM"
            )
            metric_name = (
                "vl_rentab_mes_spread_pp"
                if ret_source == "vl_rentab_mes"
                else "vl_cota_return_spread_pp"
            )
            direction = "above" if sub_ret > senior_ref else "below"
            rationale = (
                f"Cross-tranche return spread of {spread_pp:.2f} pp in {period}: "
                f"subordinated tranche return {sub_ret:.2f}% was {direction} "
                f"senior reference return {senior_ref:.2f}% (source: {ret_source})."
            )
            leads.append(
                SubordinationReviewLead(
                    detector="cross_tranche_divergence",
                    severity=severity,
                    cnpj=cnpj,
                    period=period,
                    classe_serie=classe_serie,
                    id_subclasse=id_subclasse,
                    metric_name=metric_name,
                    observed_value=round(sub_ret, 6),
                    baseline_value=round(senior_ref, 6),
                    z_score=None,
                    rationale=rationale,
                )
            )

    return leads


# ---------------------------------------------------------------------------
# Detector 4: restatement_or_missing_field_jump
# ---------------------------------------------------------------------------


def detect_restatement_or_missing_field_jump(
    grouped: Mapping[tuple[str, str | None, str | None], Sequence[Mapping[str, Any]]],
    config: ScreenConfig,
) -> list[SubordinationReviewLead]:
    """Detect filing restatements/FNET diffs and newly NULL critical source fields."""
    _ = config  # reserved for future threshold overrides
    leads: list[SubordinationReviewLead] = []

    for (cnpj, id_subclasse, classe_serie), series in grouped.items():
        prev_missing: frozenset[str] | None = None
        prev_period: str = ""

        for row in series:
            period = _normalize_period(row)
            restatement_count = _to_int_or_none(_get_field(row, "restatement_count"))
            has_fnet_diff = _to_bool_or_none(_get_field(row, "has_fnet_diff"))

            has_restatement = restatement_count is not None and restatement_count > 0
            fnet_diff_flag = has_fnet_diff is True

            if has_restatement or fnet_diff_flag:
                count_val = restatement_count if restatement_count is not None else 0
                if (count_val >= 2 and fnet_diff_flag) or count_val >= 3:
                    severity: Severity = "HIGH"
                elif fnet_diff_flag or count_val >= 2:
                    severity = "MEDIUM"
                else:
                    severity = "LOW"

                metric_name = "restatement_count" if has_restatement else "has_fnet_diff"
                observed = float(count_val) if has_restatement else 1.0
                parts: list[str] = []
                if has_restatement:
                    parts.append(f"restatement_count={count_val}")
                if fnet_diff_flag:
                    parts.append("has_fnet_diff=True")
                rationale = (
                    f"Filing revision indicator observed in {period}: "
                    f"{', '.join(parts)}."
                )
                leads.append(
                    SubordinationReviewLead(
                        detector="restatement_or_missing_field_jump",
                        severity=severity,
                        cnpj=cnpj,
                        period=period,
                        classe_serie=classe_serie,
                        id_subclasse=id_subclasse,
                        metric_name=metric_name,
                        observed_value=observed,
                        baseline_value=0.0,
                        z_score=None,
                        rationale=rationale,
                    )
                )

            curr_missing = _parse_missing_fields(_get_field(row, "missing_source_fields"))
            if prev_missing is not None:
                newly_missing = sorted(curr_missing - prev_missing)
                if newly_missing:
                    touches_core = any(f in _CORE_SUBORDINATION_FIELDS for f in newly_missing)
                    if len(newly_missing) >= 3:
                        miss_severity: Severity = "HIGH"
                    elif len(newly_missing) >= 2 or touches_core:
                        miss_severity = "MEDIUM"
                    else:
                        miss_severity = "LOW"

                    rationale = (
                        f"{len(newly_missing)} source field(s) newly missing in {period} "
                        f"compared to {prev_period}: {', '.join(newly_missing)}."
                    )
                    leads.append(
                        SubordinationReviewLead(
                            detector="restatement_or_missing_field_jump",
                            severity=miss_severity,
                            cnpj=cnpj,
                            period=period,
                            classe_serie=classe_serie,
                            id_subclasse=id_subclasse,
                            metric_name="newly_missing_source_fields",
                            observed_value=float(len(newly_missing)),
                            baseline_value=float(len(prev_missing)),
                            z_score=None,
                            rationale=rationale,
                        )
                    )

            prev_missing = curr_missing
            prev_period = period

    return leads


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def run_fidc_screens(
    rows: Sequence[Mapping[str, Any]],
    *,
    config: ScreenConfig | None = None,
) -> list[SubordinationReviewLead]:
    """Run all 4 deterministic FIDC subordination screens on tracker rows.

    Args:
        rows: Sequence of row mappings matching ``api.get_fidc_subordination_tracker``.
        config: Optional ``ScreenConfig`` overriding default thresholds.

    Returns:
        Deterministically sorted list of ``SubordinationReviewLead`` records.
    """
    if not rows:
        return []

    cfg = config or ScreenConfig()
    grouped = _group_rows_by_tranche(rows)

    leads: list[SubordinationReviewLead] = []
    leads.extend(detect_structural_subordination_drop(grouped, cfg))
    leads.extend(detect_rolling_zscore_erosion(grouped, cfg))
    leads.extend(detect_cross_tranche_divergence(grouped, cfg))
    leads.extend(detect_restatement_or_missing_field_jump(grouped, cfg))

    leads.sort(
        key=lambda lead: (
            -_SEVERITY_RANK.get(lead.severity, 0),
            lead.cnpj,
            lead.period,
            lead.detector,
            lead.id_subclasse or "",
            lead.classe_serie or "",
            lead.metric_name,
        )
    )
    return leads


__all__ = [
    "DISCLAIMER",
    "ScreenConfig",
    "SubordinationReviewLead",
    "calculate_mad",
    "calculate_z_score",
    "detect_cross_tranche_divergence",
    "detect_restatement_or_missing_field_jump",
    "detect_rolling_zscore_erosion",
    "detect_structural_subordination_drop",
    "run_fidc_screens",
]
