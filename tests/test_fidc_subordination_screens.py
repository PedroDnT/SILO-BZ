"""Synthetic-injection and contract tests for ``src.fidc_subordination_screens``.

Follows the seeded synthetic-universe + injector pattern from
``funds_fraud_alert/evals/fixtures.py``:
- Clean stationary control universe must produce 0 false positives.
- Each of the 4 deterministic detectors must achieve 100% recall and 100%
  precision on injected episodes (individually and composed).
- Missing / NULL values must propagate cleanly with zero silent 0.0 backfill.
- Every emitted lead must satisfy the Pydantic v2 ``SubordinationReviewLead``
  schema and strictly non-accusatory framing.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
import random
import re
from typing import Any

import pytest

from src.fidc_subordination_screens import (
    DISCLAIMER,
    ScreenConfig,
    SubordinationReviewLead,
    calculate_mad,
    calculate_z_score,
    run_fidc_screens,
)

ACCUSATORY_PATTERN = re.compile(
    r"\b(fraud|fraudulent|breach|default|illegal|manipulation|manipulated|"
    r"criminal|suspicious|violation|scheme|scam|misconduct)\b",
    re.IGNORECASE,
)


def _fund_cnpj(index: int) -> str:
    """Deterministic 14-digit CNPJ string for synthetic FIDC *index*."""
    return f"{index + 20000000:08d}{index % 10000:04d}{(index % 89) + 10:02d}"


def _month_periods(n_months: int, start_year: int = 2024) -> list[str]:
    periods: list[str] = []
    year, month = start_year, 1
    for _ in range(n_months):
        periods.append(f"{year:04d}-{month:02d}-01")
        month += 1
        if month > 12:
            month = 1
            year += 1
    return periods


@dataclass
class LabeledFidcUniverse:
    """Seeded synthetic FIDC tracker universe plus ground-truth labels."""

    rows: list[dict[str, Any]]
    labels: set[tuple[str, str]] = field(default_factory=set)

    def copy(self) -> LabeledFidcUniverse:
        return LabeledFidcUniverse(
            rows=deepcopy(self.rows),
            labels=set(self.labels),
        )

    def funds_labeled(self, detector: str) -> set[str]:
        return {cnpj for cnpj, det in self.labels if det == detector}


def make_clean_fidc_universe(
    n_funds: int = 10,
    n_months: int = 12,
    seed: int = 42,
) -> LabeledFidcUniverse:
    """Build a stationary control universe with zero injected anomalies."""
    rng = random.Random(seed)
    periods = _month_periods(n_months)
    rows: list[dict[str, Any]] = []

    for i in range(n_funds):
        cnpj = _fund_cnpj(i)
        base_sub_ratio = rng.uniform(22.0, 35.0)
        base_mezz_add = rng.uniform(3.0, 6.0)
        base_cushion_bps = rng.uniform(400.0, 900.0)
        base_pl = rng.uniform(50_000_000.0, 250_000_000.0)

        sr_cota = 1000.0
        sub_cota = 1000.0

        for period in periods:
            # Small stationary fluctuations well within normal operating bounds.
            sub_ratio = round(base_sub_ratio + rng.uniform(-0.25, 0.25), 4)
            sub_mezz_ratio = round(sub_ratio + base_mezz_add + rng.uniform(-0.15, 0.15), 4)
            cushion_bps = round(base_cushion_bps + rng.uniform(-12.0, 12.0), 2)

            sr_ret = round(1.0 + rng.uniform(-0.15, 0.15), 4)
            sub_ret = round(sr_ret + rng.uniform(-0.6, 0.6), 4)

            sr_cota = round(sr_cota * (1.0 + sr_ret / 100.0), 6)
            sub_cota = round(sub_cota * (1.0 + sub_ret / 100.0), 6)

            sr_pl = base_pl * (1.0 - sub_ratio / 100.0)
            sub_pl = base_pl * (sub_ratio / 100.0)

            rows.append(
                {
                    "cnpj": cnpj,
                    "period": period,
                    "classe_serie": "Senior 1",
                    "id_subclasse": f"SR-{i:02d}",
                    "tranche_tier": "senior",
                    "qt_cota": round(sr_pl / sr_cota, 4),
                    "vl_cota": sr_cota,
                    "implied_tranche_pl": round(sr_pl, 2),
                    "fund_vl_patrim_liq": round(base_pl, 2),
                    "subordination_ratio_pct": sub_ratio,
                    "subordinated_plus_mezz_ratio_pct": sub_mezz_ratio,
                    "cushion_vs_min_bps": cushion_bps,
                    "vl_rentab_mes": sr_ret,
                    "restatement_count": 0,
                    "has_fnet_diff": False,
                    "missing_source_fields": [],
                }
            )
            rows.append(
                {
                    "cnpj": cnpj,
                    "period": period,
                    "classe_serie": "Subordinada Junior",
                    "id_subclasse": f"SUB-{i:02d}",
                    "tranche_tier": "subordinated",
                    "qt_cota": round(sub_pl / sub_cota, 4),
                    "vl_cota": sub_cota,
                    "implied_tranche_pl": round(sub_pl, 2),
                    "fund_vl_patrim_liq": round(base_pl, 2),
                    "subordination_ratio_pct": sub_ratio,
                    "subordinated_plus_mezz_ratio_pct": sub_mezz_ratio,
                    "cushion_vs_min_bps": cushion_bps,
                    "vl_rentab_mes": sub_ret,
                    "restatement_count": 0,
                    "has_fnet_diff": False,
                    "missing_source_fields": [],
                }
            )

    return LabeledFidcUniverse(rows=rows, labels=set())


# ---------------------------------------------------------------------------
# Synthetic injectors
# ---------------------------------------------------------------------------


def inject_structural_drop(
    universe: LabeledFidcUniverse,
    target_indices: tuple[int, ...] = (0, 1),
    drop_pp: float = 8.5,
    period: str = "2024-08-01",
) -> LabeledFidcUniverse:
    out = universe.copy()
    targets = {_fund_cnpj(i) for i in target_indices}
    for row in out.rows:
        if row["cnpj"] in targets and row["period"] >= period:
            row["subordination_ratio_pct"] = round(row["subordination_ratio_pct"] - drop_pp, 4)
            row["subordinated_plus_mezz_ratio_pct"] = round(
                row["subordinated_plus_mezz_ratio_pct"] - drop_pp, 4
            )
    for cnpj in targets:
        out.labels.add((cnpj, "structural_subordination_drop"))
    return out


def inject_rolling_zscore_erosion(
    universe: LabeledFidcUniverse,
    target_indices: tuple[int, ...] = (2, 3),
    erosion_pp: float = 2.5,
    cushion_erosion_bps: float = 160.0,
    period: str = "2024-10-01",
) -> LabeledFidcUniverse:
    """Inject a statistically unusual downward move below the 5 pp step threshold."""
    out = universe.copy()
    targets = {_fund_cnpj(i) for i in target_indices}
    for row in out.rows:
        if row["cnpj"] in targets and row["period"] == period:
            row["subordination_ratio_pct"] = round(row["subordination_ratio_pct"] - erosion_pp, 4)
            row["cushion_vs_min_bps"] = round(row["cushion_vs_min_bps"] - cushion_erosion_bps, 2)
    for cnpj in targets:
        out.labels.add((cnpj, "rolling_zscore_erosion"))
    return out


def inject_cross_tranche_divergence(
    universe: LabeledFidcUniverse,
    target_indices: tuple[int, ...] = (4, 5),
    spread_pp: float = -8.0,
    period: str = "2024-09-01",
) -> LabeledFidcUniverse:
    out = universe.copy()
    targets = {_fund_cnpj(i) for i in target_indices}
    for row in out.rows:
        if (
            row["cnpj"] in targets
            and row["period"] == period
            and row["tranche_tier"] == "subordinated"
        ):
            row["vl_rentab_mes"] = round(row["vl_rentab_mes"] + spread_pp, 4)
    for cnpj in targets:
        out.labels.add((cnpj, "cross_tranche_divergence"))
    return out


def inject_restatement_and_missing_jump(
    universe: LabeledFidcUniverse,
    restatement_index: int = 6,
    missing_field_index: int = 7,
    period: str = "2024-11-01",
) -> LabeledFidcUniverse:
    out = universe.copy()
    restate_cnpj = _fund_cnpj(restatement_index)
    missing_cnpj = _fund_cnpj(missing_field_index)

    for row in out.rows:
        if row["cnpj"] == restate_cnpj and row["period"] == period:
            row["restatement_count"] = 2
            row["has_fnet_diff"] = True
        if row["cnpj"] == missing_cnpj and row["period"] == period:
            row["missing_source_fields"] = ["vl_cota", "subordination_ratio_pct"]

    out.labels.add((restate_cnpj, "restatement_or_missing_field_jump"))
    out.labels.add((missing_cnpj, "restatement_or_missing_field_jump"))
    return out


# ---------------------------------------------------------------------------
# Tests: Precision / Recall on Synthetic-Injection Universe
# ---------------------------------------------------------------------------


def test_clean_stationary_universe_has_zero_false_positives() -> None:
    clean = make_clean_fidc_universe(n_funds=12, n_months=12, seed=42)
    leads = run_fidc_screens(clean.rows)
    assert leads == []


def test_structural_subordination_drop_precision_and_recall() -> None:
    clean = make_clean_fidc_universe(n_funds=10, n_months=12, seed=42)
    injected = inject_structural_drop(clean, target_indices=(0, 1), drop_pp=8.5)

    leads = run_fidc_screens(injected.rows)
    flagged_cnpjs = {
        lead.cnpj for lead in leads if lead.detector == "structural_subordination_drop"
    }
    expected = injected.funds_labeled("structural_subordination_drop")

    assert flagged_cnpjs == expected
    assert all(
        lead.severity in {"MEDIUM", "HIGH"}
        for lead in leads
        if lead.detector == "structural_subordination_drop"
    )


def test_structural_drop_triggers_on_relative_drop_threshold() -> None:
    """A 3.0 pp drop from 10.0% to 7.0% is a 30% relative drop (>= 25%)."""
    rows = [
        {
            "cnpj": _fund_cnpj(99),
            "period": "2024-01-01",
            "classe_serie": "Subordinada",
            "id_subclasse": None,
            "tranche_tier": "subordinated",
            "subordination_ratio_pct": 10.0,
            "subordinated_plus_mezz_ratio_pct": None,
            "cushion_vs_min_bps": None,
            "vl_rentab_mes": 1.0,
            "vl_cota": 100.0,
            "restatement_count": 0,
            "has_fnet_diff": False,
            "missing_source_fields": [],
        },
        {
            "cnpj": _fund_cnpj(99),
            "period": "2024-02-01",
            "classe_serie": "Subordinada",
            "id_subclasse": None,
            "tranche_tier": "subordinated",
            "subordination_ratio_pct": 7.0,
            "subordinated_plus_mezz_ratio_pct": None,
            "cushion_vs_min_bps": None,
            "vl_rentab_mes": 1.0,
            "vl_cota": 101.0,
            "restatement_count": 0,
            "has_fnet_diff": False,
            "missing_source_fields": [],
        },
    ]
    leads = run_fidc_screens(rows)
    step_leads = [l for l in leads if l.detector == "structural_subordination_drop"]
    assert len(step_leads) == 1
    assert step_leads[0].metric_name == "subordination_ratio_pct"
    assert step_leads[0].observed_value == 7.0
    assert step_leads[0].baseline_value == 10.0
    assert step_leads[0].severity == "MEDIUM"


def test_rolling_zscore_erosion_precision_and_recall() -> None:
    clean = make_clean_fidc_universe(n_funds=10, n_months=12, seed=42)
    injected = inject_rolling_zscore_erosion(
        clean, target_indices=(2, 3), erosion_pp=2.5, cushion_erosion_bps=160.0
    )

    leads = run_fidc_screens(injected.rows)
    z_leads = [l for l in leads if l.detector == "rolling_zscore_erosion"]
    step_leads = [l for l in leads if l.detector == "structural_subordination_drop"]

    # 2.5 pp erosion stays below the 5.0 pp step-change threshold.
    assert step_leads == []
    assert {l.cnpj for l in z_leads} == injected.funds_labeled("rolling_zscore_erosion")
    assert all(l.z_score is not None and l.z_score <= -3.0 for l in z_leads)
    assert {"subordination_ratio_pct", "cushion_vs_min_bps"} == {
        l.metric_name for l in z_leads
    }


def test_cross_tranche_divergence_precision_and_recall() -> None:
    clean = make_clean_fidc_universe(n_funds=10, n_months=12, seed=42)
    injected = inject_cross_tranche_divergence(clean, target_indices=(4, 5), spread_pp=-8.0)

    leads = run_fidc_screens(injected.rows)
    div_leads = [l for l in leads if l.detector == "cross_tranche_divergence"]

    assert {l.cnpj for l in div_leads} == injected.funds_labeled("cross_tranche_divergence")
    assert all(l.metric_name == "vl_rentab_mes_spread_pp" for l in div_leads)


def test_cross_tranche_divergence_falls_back_to_vl_cota_when_rentab_is_null() -> None:
    cnpj = _fund_cnpj(50)
    rows = [
        # Period 1
        {
            "cnpj": cnpj,
            "period": "2024-01-01",
            "classe_serie": "Senior",
            "id_subclasse": "SR",
            "tranche_tier": "senior",
            "vl_cota": 100.0,
            "vl_rentab_mes": None,
        },
        {
            "cnpj": cnpj,
            "period": "2024-01-01",
            "classe_serie": "Subordinada",
            "id_subclasse": "SUB",
            "tranche_tier": "subordinated",
            "vl_cota": 100.0,
            "vl_rentab_mes": None,
        },
        # Period 2: senior +1%, subordinated -9% (10 pp spread -> HIGH)
        {
            "cnpj": cnpj,
            "period": "2024-02-01",
            "classe_serie": "Senior",
            "id_subclasse": "SR",
            "tranche_tier": "senior",
            "vl_cota": 101.0,
            "vl_rentab_mes": None,
        },
        {
            "cnpj": cnpj,
            "period": "2024-02-01",
            "classe_serie": "Subordinada",
            "id_subclasse": "SUB",
            "tranche_tier": "subordinated",
            "vl_cota": 91.0,
            "vl_rentab_mes": None,
        },
    ]
    leads = run_fidc_screens(rows)
    div_leads = [l for l in leads if l.detector == "cross_tranche_divergence"]
    assert len(div_leads) == 1
    assert div_leads[0].metric_name == "vl_cota_return_spread_pp"
    assert div_leads[0].severity == "HIGH"
    assert div_leads[0].observed_value == pytest.approx(-9.0)
    assert div_leads[0].baseline_value == pytest.approx(1.0)


def test_restatement_and_newly_null_field_jump_precision_and_recall() -> None:
    clean = make_clean_fidc_universe(n_funds=10, n_months=12, seed=42)
    injected = inject_restatement_and_missing_jump(
        clean, restatement_index=6, missing_field_index=7
    )

    leads = run_fidc_screens(injected.rows)
    rev_leads = [l for l in leads if l.detector == "restatement_or_missing_field_jump"]

    assert {l.cnpj for l in rev_leads} == injected.funds_labeled(
        "restatement_or_missing_field_jump"
    )
    metrics = {l.metric_name for l in rev_leads}
    assert "restatement_count" in metrics
    assert "newly_missing_source_fields" in metrics


def test_composed_multi_anomaly_universe_precision_and_recall() -> None:
    """All 4 injectors composed on disjoint funds: 100% recall, 0 FP on clean funds."""
    universe = make_clean_fidc_universe(n_funds=10, n_months=12, seed=42)
    universe = inject_structural_drop(universe, target_indices=(0,), drop_pp=8.0)
    universe = inject_rolling_zscore_erosion(universe, target_indices=(2,), erosion_pp=2.5)
    universe = inject_cross_tranche_divergence(universe, target_indices=(4,), spread_pp=-7.5)
    universe = inject_restatement_and_missing_jump(
        universe, restatement_index=6, missing_field_index=7
    )

    leads = run_fidc_screens(universe.rows)

    for detector in (
        "structural_subordination_drop",
        "rolling_zscore_erosion",
        "cross_tranche_divergence",
        "restatement_or_missing_field_jump",
    ):
        expected = universe.funds_labeled(detector)
        observed = {l.cnpj for l in leads if l.detector == detector}
        assert expected.issubset(observed), f"Missed recall for {detector}: {expected - observed}"

    # Uninjected control funds (indices 1, 3, 5, 8, 9) must have zero leads.
    control_cnpjs = {_fund_cnpj(i) for i in (1, 3, 5, 8, 9)}
    flagged_controls = {l.cnpj for l in leads if l.cnpj in control_cnpjs}
    assert flagged_controls == set()


# ---------------------------------------------------------------------------
# Tests: Zero Silent Backfill / NULL Propagation
# ---------------------------------------------------------------------------


def test_null_ratios_never_coerced_to_zero() -> None:
    """Transitioning from valid ratios to None (or NaN) must NEVER emit drop/zscore leads."""
    cnpj = _fund_cnpj(70)
    rows = []
    for idx, period in enumerate(_month_periods(8)):
        is_null = idx == 6
        is_nan = idx == 7
        val: Any = None if is_null else (float("nan") if is_nan else 25.0 + (idx % 2) * 0.1)
        rows.append(
            {
                "cnpj": cnpj,
                "period": period,
                "classe_serie": "Senior",
                "id_subclasse": None,
                "tranche_tier": "senior",
                "subordination_ratio_pct": val,
                "subordinated_plus_mezz_ratio_pct": val,
                "cushion_vs_min_bps": None if is_null else 500.0,
                "vl_rentab_mes": None,
                "vl_cota": None,
                "restatement_count": None,
                "has_fnet_diff": None,
                "missing_source_fields": None,
            }
        )

    assert run_fidc_screens(rows) == []


def test_null_returns_in_one_tranche_never_coerced_to_zero() -> None:
    """Senior return = +8% and subordinated return = None must not look like 8% vs 0%."""
    cnpj = _fund_cnpj(71)
    rows = [
        {
            "cnpj": cnpj,
            "period": "2024-03-01",
            "classe_serie": "Senior",
            "id_subclasse": "SR",
            "tranche_tier": "senior",
            "vl_rentab_mes": 8.0,
            "vl_cota": None,
        },
        {
            "cnpj": cnpj,
            "period": "2024-03-01",
            "classe_serie": "Subordinada",
            "id_subclasse": "SUB",
            "tranche_tier": "subordinated",
            "vl_rentab_mes": None,
            "vl_cota": None,
        },
    ]
    assert run_fidc_screens(rows) == []


# ---------------------------------------------------------------------------
# Tests: Strict Grouping, Ordering, and Alias Handling
# ---------------------------------------------------------------------------


def test_grouping_isolates_distinct_id_subclasse_and_classe_serie() -> None:
    """Two tranches with same cnpj and classe_serie but different id_subclasse do not mix."""
    cnpj = _fund_cnpj(80)
    rows = [
        {
            "cnpj": cnpj,
            "reference_date": date(2024, 1, 1),
            "classe_serie": "Subordinada",
            "id_subclasse": "SUB-A",
            "tranche_tier": "subordinated",
            "subordination_ratio_pct": 30.0,
        },
        {
            "cnpj": cnpj,
            "reference_date": date(2024, 2, 1),
            "classe_serie": "Subordinada",
            "id_subclasse": "SUB-B",
            "tranche_tier": "subordinated",
            "subordination_ratio_pct": 10.0,
        },
        {
            "cnpj": cnpj,
            "reference_date": date(2024, 2, 1),
            "classe_serie": "Subordinada",
            "id_subclasse": None,
            "tranche_tier": "subordinated",
            "subordination_ratio_pct": 5.0,
        },
    ]
    # Each (cnpj, id_subclasse, classe_serie) group has only 1 row -> no drop!
    assert run_fidc_screens(rows) == []


def test_output_is_deterministic_under_row_shuffling() -> None:
    universe = make_clean_fidc_universe(n_funds=6, n_months=10, seed=7)
    universe = inject_structural_drop(universe, target_indices=(0,), drop_pp=9.0, period="2024-07-01")
    universe = inject_cross_tranche_divergence(
        universe, target_indices=(1,), spread_pp=-6.5, period="2024-08-01"
    )

    ordered_leads = run_fidc_screens(universe.rows)
    shuffled = list(universe.rows)
    random.Random(123).shuffle(shuffled)
    shuffled_leads = run_fidc_screens(shuffled)

    assert ordered_leads == shuffled_leads
    assert len(ordered_leads) > 0


# ---------------------------------------------------------------------------
# Tests: Non-Accusatory Framing & Pydantic v2 Schema
# ---------------------------------------------------------------------------


def test_non_accusatory_framing_and_pydantic_schema() -> None:
    universe = make_clean_fidc_universe(n_funds=8, n_months=12, seed=42)
    universe = inject_structural_drop(universe, target_indices=(0,), drop_pp=11.0)
    universe = inject_rolling_zscore_erosion(universe, target_indices=(1,), erosion_pp=2.5)
    universe = inject_cross_tranche_divergence(universe, target_indices=(2,), spread_pp=-11.0)
    universe = inject_restatement_and_missing_jump(
        universe, restatement_index=3, missing_field_index=4
    )

    leads = run_fidc_screens(universe.rows)
    assert len(leads) >= 5

    for lead in leads:
        assert isinstance(lead, SubordinationReviewLead)
        assert lead.framing == "analyst_review_lead"
        assert lead.disclaimer == DISCLAIMER
        assert lead.severity in {"LOW", "MEDIUM", "HIGH"}
        assert lead.rationale.strip() != ""
        assert not ACCUSATORY_PATTERN.search(lead.rationale), (
            f"Accusatory language found in rationale: {lead.rationale}"
        )
        # Round-trip Pydantic v2 JSON serialization
        dumped = lead.model_dump(mode="json")
        rehydrated = SubordinationReviewLead.model_validate(dumped)
        assert rehydrated == lead


# ---------------------------------------------------------------------------
# Tests: Statistical Primitives
# ---------------------------------------------------------------------------


def test_statistical_primitives_edge_cases() -> None:
    assert calculate_mad([]) == 0.0
    assert calculate_mad([5.0, 5.0, 5.0]) == 0.0
    assert calculate_mad([1.0, 2.0, 3.0, 4.0, 5.0]) == pytest.approx(1.0)

    # Zero dispersion returns None rather than inf/nan.
    assert calculate_z_score(10.0, [5.0, 5.0, 5.0], robust=False) is None
    assert calculate_z_score(10.0, [5.0, 5.0, 5.0], robust=True) is None
    # Insufficient sample returns None.
    assert calculate_z_score(10.0, [5.0], robust=False) is None
    assert calculate_z_score(10.0, [5.0], robust=True) is None

    z_classic = calculate_z_score(10.0, [20.0, 21.0, 19.0, 20.0], robust=False)
    z_robust = calculate_z_score(10.0, [20.0, 21.0, 19.0, 20.0], robust=True)
    assert z_classic is not None and z_classic < -10.0
    assert z_robust is not None and z_robust < -10.0
