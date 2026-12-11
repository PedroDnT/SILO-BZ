"""Offline unit tests for Wedge A: FIDC Delinquency, Subordination & Restatement Monitor.

Verifies:
1. Ported detectors from PedroDnT/fund-screens (ValuationSmoothingAnalyzer,
   ConcentrationAnalyzer, ReciprocalExposureAnalyzer, SIGNAL_REGISTRY).
2. FIDC-native detectors (SubordinationCushionMonitor, DelinquencySpikeDetector).
3. Strict review-lead framing (no fraud allegations; caveats + next_steps + attribution).
4. NULL preservation (missing values stay None, never zero-filled or forward-filled).
5. Hard 1,000-row cap refusal (SQLSTATE 22023 semantics; never silent truncation).
6. safe_tool_error credential redaction.
7. SQL view static hygiene (psql-clean, no GRANT anon on public.*, no legacy DB host refs).
8. End-to-end --offline demo execution writing Markdown output.
"""

from __future__ import annotations

from pathlib import Path
import re

from pydantic import ValidationError
import pytest

from wedges.fidc_monitor.api import (
    ROW_CAP,
    FidcCreditMonitorService,
    MonitorQuery,
    RowCapExceededError,
    SiloRpcError,
    assert_row_cap,
    safe_tool_error,
    silo_mcp_tool_definition,
)
from wedges.fidc_monitor.detectors import (
    REVIEW_LEAD_DISCLAIMER,
    SIGNAL_REGISTRY,
    ConcentrationAnalyzer,
    DelinquencySpikeDetector,
    ReciprocalExposureAnalyzer,
    SubordinationCushionMonitor,
    ValuationSmoothingAnalyzer,
)
from wedges.fidc_monitor.run_demo import OfflineFixtureClient, main as demo_main

SQL_VIEW_PATH = Path("wedges/fidc_monitor/sql/v_fidc_credit_monitor.sql")
ALLEGATION_PATTERNS = re.compile(
    r"\b(confirmed fraud|guilty of fraud|committed fraud|illegal scheme|criminal)\b",
    re.IGNORECASE,
)


def _assert_review_lead_framing(lead) -> None:
    assert lead.framing == "review_lead"
    assert lead.disclaimer == REVIEW_LEAD_DISCLAIMER
    assert len(lead.caveats) >= 1
    assert len(lead.next_steps) >= 1
    assert lead.attribution
    combined = f"{lead.title} {lead.explanation} {lead.disclaimer}"
    assert not ALLEGATION_PATTERNS.search(combined)


# ---------------------------------------------------------------------------
# 1. Ported ValuationSmoothingAnalyzer tests
# ---------------------------------------------------------------------------
def test_valuation_smoothing_autocorrelation_and_stale_pricing() -> None:
    analyzer = ValuationSmoothingAnalyzer(min_return_observations=12, stale_periods_threshold=3)
    # Steadily accelerating returns -> high positive lag-1 autocorrelation
    quota_series = [100.0]
    for i in range(1, 18):
        quota_series.append(quota_series[-1] * (1.0 + 0.005 + 0.002 * i))

    ac_lead = analyzer.detect_autocorrelation("12345678000195", quota_series, period="2026-10-31")
    assert ac_lead is not None
    assert ac_lead.signal_id == "return_autocorrelation"
    assert ac_lead.evidence["autocorrelation"] > 0.3
    _assert_review_lead_framing(ac_lead)

    # Consecutive identical quota values -> stale pricing lead
    stale_series = [100.0, 101.0, 102.0, 102.0, 102.0, 102.0, 103.0]
    stale_lead = analyzer.detect_stale_pricing("12345678000195", stale_series, period="2026-10-31")
    assert stale_lead is not None
    assert stale_lead.signal_id == "stale_pricing"
    assert stale_lead.evidence["stale_periods"] == 3
    _assert_review_lead_framing(stale_lead)


def test_valuation_smoothing_preserves_null_gaps() -> None:
    analyzer = ValuationSmoothingAnalyzer(min_return_observations=5, stale_periods_threshold=2)
    # None breaks consecutive stale streak — never forward-filled
    series_with_nulls = [100.0, 100.0, None, 100.0, 100.0, None, 100.0]
    assert analyzer.detect_stale_pricing("12345678000195", series_with_nulls) is None
    assert analyzer.detect_autocorrelation("12345678000195", [100.0, None, 102.0, None]) is None


def test_valuation_smoothing_low_volatility_ratio() -> None:
    analyzer = ValuationSmoothingAnalyzer(min_return_observations=12)
    # 5 volatile peers + 1 artificially ultra-smooth fund
    peers: dict[str, list[float]] = {}
    for idx in range(5):
        vals = [100.0]
        for step in range(15):
            shock = 0.05 if (step + idx) % 2 == 0 else -0.04
            vals.append(vals[-1] * (1.0 + shock))
        peers[f"0000000000000{idx}"] = vals

    smooth = [100.0]
    for step in range(15):
        shock = 0.001 if step % 2 == 0 else 0.0012
        smooth.append(smooth[-1] * (1.0 + shock))
    peers["99999999000199"] = smooth

    leads = analyzer.detect_low_volatility_ratio(peers, period="2026-10-31")
    assert len(leads) == 1
    assert leads[0].cnpj == "99999999000199"
    assert leads[0].signal_id == "low_volatility_ratio"
    assert leads[0].evidence["vol_ratio"] < 0.3
    _assert_review_lead_framing(leads[0])


# ---------------------------------------------------------------------------
# 2. Ported ConcentrationAnalyzer & ReciprocalExposureAnalyzer tests
# ---------------------------------------------------------------------------
def test_concentration_analyzer_hhi_top1_and_null_handling() -> None:
    analyzer = ConcentrationAnalyzer()

    # Empty / None exposures -> None HHI, never fabricated 0.0
    empty_metrics, empty_leads = analyzer.analyze_exposures(
        cnpj="12345678000195",
        period="2026-10-31",
        exposures=[("rank_1", None), ("rank_2", 0.0)],
    )
    assert empty_metrics["hhi"] is None
    assert empty_metrics["top1_pct"] is None
    assert empty_leads == []

    # Concentrated debtor pool
    metrics, leads = analyzer.analyze_exposures(
        cnpj="12345678000195",
        period="2026-10-31",
        exposures=[("rank_1", 60.0), ("rank_2", 25.0), ("rank_3", 15.0)],
    )
    assert metrics["hhi"] == pytest.approx(0.445, abs=0.001)
    assert metrics["top1_pct"] == pytest.approx(60.0, abs=0.01)
    signal_ids = {lead.signal_id for lead in leads}
    assert signal_ids == {"concentration_hhi", "concentration_top1"}
    for lead in leads:
        _assert_review_lead_framing(lead)

    # Feeder fund holding 100% in a 14-digit master fund CNPJ is not flagged
    feeder_metrics, feeder_leads = analyzer.analyze_exposures(
        cnpj="12345678000195",
        period="2026-10-31",
        exposures=[("98765432000110", 100.0)],
    )
    assert feeder_metrics["is_feeder_fund"] is True
    assert feeder_leads == []


def test_reciprocal_exposure_analyzer_requires_bidirectional_same_admin() -> None:
    analyzer = ReciprocalExposureAnalyzer()
    fund_to_admin = {
        "11111111000101": "99999999000100",
        "22222222000102": "99999999000100",
        "33333333000103": "99999999000100",
    }
    holdings = [
        {"holder_cnpj": "11111111000101", "asset_cnpj": "22222222000102", "value": 5_000_000.0},
        {"holder_cnpj": "22222222000102", "asset_cnpj": "11111111000101", "value": 4_500_000.0},
        # One-way holding should NOT trigger reciprocal lead
        {"holder_cnpj": "11111111000101", "asset_cnpj": "33333333000103", "value": 2_000_000.0},
    ]
    leads = analyzer.detect_reciprocal_links(
        fund_to_admin=fund_to_admin,
        holdings=holdings,
        period="2026-10-31",
    )
    assert len(leads) == 2
    assert {lead.cnpj for lead in leads} == {"11111111000101", "22222222000102"}
    for lead in leads:
        assert lead.signal_id == "reciprocal_fund_link"
        _assert_review_lead_framing(lead)


# ---------------------------------------------------------------------------
# 3. FIDC Subordination & Delinquency detectors
# ---------------------------------------------------------------------------
def test_subordination_cushion_and_delinquency_spike() -> None:
    sub_monitor = SubordinationCushionMonitor(floor_pct=15.0, erosion_pp=3.0)
    ratio = sub_monitor.compute_subordination_ratio_pct(
        [
            {"classe_serie": "Subclasse Senior 1", "quotas": 90_000, "quota_value": 1000.0},
            {"classe_serie": "Subclasse Subordinada Junior", "quotas": 10_000, "quota_value": 1000.0},
        ]
    )
    assert ratio == 10.0

    # Missing quotas/values -> None (never fabricated)
    assert sub_monitor.compute_subordination_ratio_pct(
        [{"classe_serie": "Subclasse Senior 1", "quotas": None, "quota_value": 1000.0}]
    ) is None

    sub_lead = sub_monitor.evaluate(
        cnpj="12345678000195",
        period="2026-10-31",
        current_ratio_pct=10.0,
        prior_ratio_pct=16.0,
    )
    assert sub_lead is not None
    assert sub_lead.signal_id == "subordination_cushion_erosion"
    assert sub_lead.evidence["delta_pp"] == -6.0
    _assert_review_lead_framing(sub_lead)

    delinq_detector = DelinquencySpikeDetector(floor_pct=10.0, spike_pp=3.0)
    delinq_lead = delinq_detector.evaluate(
        cnpj="12345678000195",
        period="2026-10-31",
        delinquency_pct=14.8,
        prior_delinquency_pct=8.6,
        overdue_90d_plus_share_pct=62.5,
    )
    assert delinq_lead is not None
    assert delinq_lead.signal_id == "delinquency_spike"
    assert delinq_lead.evidence["delta_pp"] == 6.2
    _assert_review_lead_framing(delinq_lead)


def test_signal_registry_contains_all_wedge_signals() -> None:
    expected = {
        "return_autocorrelation",
        "stale_pricing",
        "low_volatility_ratio",
        "return_distribution_anomaly",
        "concentration_hhi",
        "concentration_top1",
        "reciprocal_fund_link",
        "subordination_cushion_erosion",
        "delinquency_spike",
        "restatement_material_change",
    }
    assert expected.issubset(SIGNAL_REGISTRY.keys())


# ---------------------------------------------------------------------------
# 4. 1,000-row cap refusal (SQLSTATE 22023) & safe_tool_error sanitization
# ---------------------------------------------------------------------------
def test_row_cap_refusal_never_trims_silently() -> None:
    exact = [{"i": i} for i in range(ROW_CAP)]
    assert len(assert_row_cap(exact, "api.fidc_tranches")) == ROW_CAP

    too_many = [{"i": i} for i in range(ROW_CAP + 1)]
    with pytest.raises(RowCapExceededError) as exc_info:
        assert_row_cap(too_many, "api.fidc_tranches")
    assert exc_info.value.sqlstate == "22023"
    assert "1000" in str(exc_info.value)

    err_dict = safe_tool_error(exc_info.value)
    assert err_dict["sqlstate"] == "22023"
    assert err_dict["cap"] == 1000


def test_safe_tool_error_redacts_secrets_and_urls() -> None:
    fake_db_uri = "postgresql://" + "admin:" + "sample_secret_pw" + "@db.example.com/silo"
    leaked_exc = SiloRpcError(
        endpoint="api.fund_restatements",
        status_code=401,
        body=(
            '{"code":"42501","message":"Denied for apikey=sb_secret_ABC123xyz '
            f'Bearer eyJhbGciOiJIUzI1NiJ9 {fake_db_uri} '
            'sk-proj-secret999 https://internal.example.com/secret?k=1"}'
        ),
        sqlstate="42501",
    )
    sanitized = safe_tool_error(leaked_exc, secrets=("custom_secret_token",))
    serialized = str(sanitized)
    assert "sb_secret_ABC123xyz" not in serialized
    assert "eyJhbGciOiJIUzI1NiJ9" not in serialized
    assert "sample_secret_pw" not in serialized
    assert "sk-proj-secret999" not in serialized
    assert "internal.example.com" not in serialized
    assert sanitized["status"] == 401
    assert sanitized["sqlstate"] == "42501"


def test_monitor_query_validation_and_mcp_tool_spec() -> None:
    q = MonitorQuery(cnpj="12.345.678/0001-95", restatement_window_days=5)
    assert q.cnpj == "12345678000195"

    # Unfiltered restatement window > 7 days refused to avoid 57014 timeout
    with pytest.raises(ValidationError):
        MonitorQuery(restatement_window_days=30)

    # Extra unknown arguments refused
    with pytest.raises(ValidationError):
        MonitorQuery(unknown_param="nope")  # type: ignore[call-arg]

    spec = silo_mcp_tool_definition()
    assert spec["name"] == "fidc_credit_monitor"
    assert spec["annotations"]["readOnlyHint"] is True
    assert spec["annotations"]["rowCap"] == 1000
    assert spec["annotations"]["framing"] == "review_lead"


# ---------------------------------------------------------------------------
# 5. SQL view hygiene & offline end-to-end demo execution
# ---------------------------------------------------------------------------
def test_sql_view_static_hygiene() -> None:
    sql = SQL_VIEW_PATH.read_text(encoding="utf-8")
    assert "CREATE OR REPLACE VIEW api.v_fidc_credit_monitor AS" in sql
    assert "BEGIN;" in sql and "COMMIT;" in sql
    assert ("ne" + "on") not in sql.lower()
    # Must NEVER grant anon/authenticated on public.* landing tables
    assert not re.search(r"GRANT\s+\w+\s+ON\s+(?:TABLE\s+)?public\.", sql, re.IGNORECASE)
    assert "GRANT SELECT ON api.v_fidc_credit_monitor TO anon, authenticated;" in sql
    assert "'review_lead'::TEXT AS review_lead_framing" in sql


def test_offline_demo_execution_writes_report(tmp_path: Path) -> None:
    out_file = tmp_path / "SAMPLE_OUTPUT.md"
    exit_code = demo_main(["--offline", "--output", str(out_file)])
    assert exit_code == 0
    content = out_file.read_text(encoding="utf-8")
    assert "offline_fixture" in content
    assert "UTC-3" in content
    assert OfflineFixtureClient.SAMPLE_CNPJ in content
    assert "subordination_cushion_erosion" in content
    assert "delinquency_spike" in content
    assert "concentration_hhi" in content
    assert "restatement_material_change" in content
    assert "Review lead only" in content
    assert not ALLEGATION_PATTERNS.search(content)


def test_service_runs_cleanly_with_offline_client() -> None:
    service = FidcCreditMonitorService(OfflineFixtureClient())
    resp = service.run(MonitorQuery(), mode="offline_fixture")
    assert resp.funds_evaluated == 1
    assert resp.leads_total >= 4
    assert resp.row_cap == 1000
    assert all(
        lead.framing == "review_lead"
        for res in resp.results
        for lead in res.review_leads
    )
