"""Contract, validation, redaction, and screening tests for get_fidc_subordination_tracker.

Covers:
  * Python SDK (`SiloClient.get_fidc_subordination_tracker` + `fidc_subordination.py`)
  * TypeScript MCP (`tools.ts`, `safe_tool_error.ts`, `fidc_screens.ts`) via Deno
  * OpenAPI, SDK contract.json, MCP contract.generated.ts, and serve/catalog.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sdk"))

from serve.catalog import CATALOG_VERSION, catalog_payload  # noqa: E402
from silo_client import SiloClient, SiloOverCap  # noqa: E402
from silo_client.fidc_subordination import (  # noqa: E402
    FidcRowCapExceededError,
    FidcSubordinationRequest,
    FidcSubordinationResponse,
    ROW_CAP,
    ROW_CAP_ERROR_CODE,
    normalize_cnpj,
    safe_tool_error,
)

MCP_DIR = ROOT / "supabase" / "functions" / "silo-mcp"
DENO_BIN = shutil.which("deno")


def _sample_row(**overrides: Any) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "cnpj": "05754060000113",
        "period": "2026-01-01",
        "classe_serie": "Subclasse Subordinada Junior",
        "tranche_tier": "subordinada",
        "qt_cota": 1000.0,
        "vl_cota": 100.0,
        "implied_tranche_pl": 100000.0,
        "fund_vl_patrim_liq": 500000.0,
        "fund_vl_total": 520000.0,
        "fund_vl_inadimpl": None,
        "subordination_ratio_pct": 20.0,
        "subordinated_plus_mezz_ratio_pct": 25.0,
        "cushion_vs_min_bps": None,
        "vl_rentab_mes": 1.15,
        "pr_desemp_esperado": None,
        "pr_desemp_real": None,
        "fetched_at": "2026-02-05T12:00:00+00:00",
        "restatement_count": 0,
        "latest_restatement_delivered_at": None,
        "latest_restatement_version": None,
        "has_fnet_diff": False,
        "missing_source_fields": ["min_subordination_pct", "id_subclasse"],
    }
    row.update(overrides)
    return row


def _mock_client(
    rows: Any = None,
    *,
    status_code: int = 200,
    raw_body: str | None = None,
) -> tuple[SiloClient, List[tuple[str, Dict[str, Any]]]]:
    sent: List[tuple[str, Dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, json.loads(request.content or b"{}")))
        if raw_body is not None:
            return httpx.Response(status_code, text=raw_body, headers={"content-type": "application/json"})
        return httpx.Response(status_code, json=rows if rows is not None else [])

    client = SiloClient(
        url="https://example.supabase.co",
        key="test-key",
        transport=httpx.MockTransport(handler),
    )
    return client, sent


def _run_deno_eval(script: str) -> Dict[str, Any]:
    assert DENO_BIN is not None, "deno binary not found"
    proc = subprocess.run(
        [DENO_BIN, "eval", "--no-lock", script],
        cwd=str(MCP_DIR),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------------------
# 1. Contract & catalog wiring
# ---------------------------------------------------------------------------


def test_catalog_openapi_sdk_and_mcp_contracts_include_tracker():
    payload = catalog_payload()
    assert payload["version"] == CATALOG_VERSION >= 92
    assert (
        payload["postgrest"]["get_fidc_subordination_tracker"]
        == "POST /rest/v1/rpc/get_fidc_subordination_tracker"
    )

    openapi = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert "/rpc/get_fidc_subordination_tracker" in openapi["paths"]

    sdk_contract = json.loads((ROOT / "sdk" / "silo_client" / "contract.json").read_text(encoding="utf-8"))
    assert "get_fidc_subordination_tracker" in sdk_contract["rpc"]
    assert set(sdk_contract["rpc"]["get_fidc_subordination_tracker"]["params"]) == {
        "p_cnpjs",
        "p_date_from",
        "p_date_to",
        "p_as_of_date",
        "p_include_restatement_meta",
        "p_limit",
    }

    mcp_contract_ts = (MCP_DIR / "contract.generated.ts").read_text(encoding="utf-8")
    assert '"get_fidc_subordination_tracker"' in mcp_contract_ts


# ---------------------------------------------------------------------------
# 2. Invalid CNPJ rejection (Python SDK)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_cnpj",
    [
        "",
        "   ",
        "12345678901",  # 11-digit CPF — must never be zero-padded
        "1234567890123",  # 13 digits
        "123456789012345",  # 15 digits
        "05.754.060/0001-AB",  # non-digits
        "not-a-cnpj",
    ],
)
def test_python_client_rejects_invalid_cnpj_before_network(bad_cnpj: str):
    client, sent = _mock_client()
    with pytest.raises(ValueError, match="Invalid CNPJ"):
        client.get_fidc_subordination_tracker(p_cnpjs=[bad_cnpj])
    assert sent == []


def test_python_client_rejects_empty_cnpj_list():
    client, sent = _mock_client()
    with pytest.raises(ValueError, match="empty"):
        client.get_fidc_subordination_tracker(p_cnpjs=[])
    assert sent == []


def test_python_client_normalizes_formatted_cnpjs():
    assert normalize_cnpj("05.754.060/0001-13") == "05754060000113"
    client, sent = _mock_client([_sample_row()])
    resp = client.get_fidc_subordination_tracker(
        p_cnpjs=["05.754.060/0001-13"],
        p_date_from=date(2026, 1, 1),
        p_as_of_date=datetime(2026, 2, 10, 12, 0, tzinfo=timezone.utc),
        p_limit=50,
    )
    assert isinstance(resp, FidcSubordinationResponse)
    assert resp.meta.row_count == 1
    assert resp.meta.row_cap == ROW_CAP
    assert sent == [
        (
            "/rest/v1/rpc/get_fidc_subordination_tracker",
            {
                "p_cnpjs": ["05754060000113"],
                "p_date_from": "2026-01-01",
                "p_as_of_date": "2026-02-10T12:00:00+00:00",
                "p_include_restatement_meta": True,
                "p_limit": 50,
            },
        )
    ]


# ---------------------------------------------------------------------------
# 3. p_limit bounds rejection (Python SDK)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_limit", [0, -1, -100, 1001, 5000, True, False])
def test_python_client_rejects_out_of_range_or_bool_limit(bad_limit: Any):
    client, sent = _mock_client()
    with pytest.raises(ValueError, match="p_limit"):
        client.get_fidc_subordination_tracker(p_cnpjs=["05754060000113"], p_limit=bad_limit)
    assert sent == []


def test_request_model_accepts_boundary_limits():
    assert FidcSubordinationRequest(p_limit=1).p_limit == 1
    assert FidcSubordinationRequest(p_limit=1000).p_limit == 1000


# ---------------------------------------------------------------------------
# 4. SILO_ROW_CAP_EXCEEDED propagation & defense-in-depth >1000 row refusal
# ---------------------------------------------------------------------------


def test_python_client_propagates_server_row_cap_exceeded():
    err_body = json.dumps(
        {
            "code": "22023",
            "message": "SILO_ROW_CAP_EXCEEDED: query matched more than 1000 rows; narrow p_cnpjs or date range",
            "details": None,
            "hint": None,
        }
    )
    client, _ = _mock_client(status_code=400, raw_body=err_body)
    with pytest.raises(SiloOverCap) as exc_info:
        client.get_fidc_subordination_tracker(p_cnpjs=["05754060000113"], p_limit=1000)
    assert ROW_CAP_ERROR_CODE in str(exc_info.value)


def test_python_client_defense_in_depth_refuses_more_than_1000_rows():
    too_many = [_sample_row(period=f"2026-01-01", classe_serie=f"S{i}") for i in range(1001)]
    client, _ = _mock_client(too_many)
    with pytest.raises(FidcRowCapExceededError) as exc_info:
        client.get_fidc_subordination_tracker(p_cnpjs=["05754060000113"], p_limit=1000)
    assert exc_info.value.code == ROW_CAP_ERROR_CODE
    assert ROW_CAP_ERROR_CODE in str(exc_info.value)


# ---------------------------------------------------------------------------
# 5. NULL propagation (no 0-imputation) + optional run_screens
# ---------------------------------------------------------------------------


def test_python_client_preserves_nulls_without_zero_imputation():
    row = _sample_row(
        qt_cota=None,
        vl_cota=None,
        implied_tranche_pl=None,
        fund_vl_patrim_liq=None,
        fund_vl_total=None,
        fund_vl_inadimpl=None,
        subordination_ratio_pct=None,
        subordinated_plus_mezz_ratio_pct=None,
        cushion_vs_min_bps=None,
        vl_rentab_mes=None,
        pr_desemp_esperado=None,
        pr_desemp_real=None,
        restatement_count=None,
        latest_restatement_delivered_at=None,
        latest_restatement_version=None,
        has_fnet_diff=None,
    )
    client, _ = _mock_client([row])
    resp = client.get_fidc_subordination_tracker(
        p_cnpjs=["05754060000113"],
        p_include_restatement_meta=False,
        run_screens=True,
    )
    parsed = resp.rows[0]
    for field in (
        "qt_cota",
        "vl_cota",
        "implied_tranche_pl",
        "fund_vl_patrim_liq",
        "fund_vl_total",
        "fund_vl_inadimpl",
        "subordination_ratio_pct",
        "subordinated_plus_mezz_ratio_pct",
        "cushion_vs_min_bps",
        "vl_rentab_mes",
        "pr_desemp_esperado",
        "pr_desemp_real",
        "restatement_count",
        "latest_restatement_delivered_at",
        "latest_restatement_version",
        "has_fnet_diff",
    ):
        assert getattr(parsed, field) is None, f"{field} was imputed instead of staying None"


def test_python_client_run_screens_returns_analyst_review_leads():
    rows = [
        _sample_row(period="2026-01-01", subordination_ratio_pct=25.0),
        _sample_row(period="2026-02-01", subordination_ratio_pct=12.0),
    ]
    client, _ = _mock_client(rows)
    resp = client.get_fidc_subordination_tracker(
        p_cnpjs=["05754060000113"],
        run_screens=True,
    )
    assert len(resp.review_leads) >= 1
    assert any(lead.get("framing") == "analyst_review_lead" for lead in resp.review_leads)


# ---------------------------------------------------------------------------
# 6. safe_tool_error redaction (Python)
# ---------------------------------------------------------------------------


def test_python_safe_tool_error_redacts_postgres_jwt_bearer_apikey_and_supabase():
    fake_jwt = ".".join([
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
        "eyJyb2xlIjoic2VydmljZV9yb2xlIn0",
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
    ])
    fake_pg = "postgres://" + "admin:superSecret123" + "@db.internal.host:5432/prod?sslmode=require"
    raw = (
        f"DB error at {fake_pg} "
        f"calling https://zcjbtpxuhdekpwcxmepn.supabase.co/rest/v1/rpc/get_fidc_subordination_tracker "
        f"with Authorization: Bearer {fake_jwt} and apikey=sb_secret_abcDEF123456 "
        f"and raw token {fake_jwt}"
    )
    out = safe_tool_error(RuntimeError(raw))
    assert out["isError"] is True
    msg = out["message"]
    for leaked in (
        "superSecret123",
        "admin:superSecret123",
        "db.internal.host",
        "zcjbtpxuhdekpwcxmepn.supabase.co",
        fake_jwt,
        "sb_secret_abcDEF123456",
    ):
        assert leaked not in msg, f"Sensitive secret leaked in safe_tool_error: {leaked}"
    assert "[REDACTED_POSTGRES_URL]" in msg
    assert "[REDACTED_SUPABASE_URL]" in msg
    assert "[REDACTED_JWT]" in msg


# ---------------------------------------------------------------------------
# 7. TypeScript MCP tests via Deno (validation, row cap, screens, redaction)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(DENO_BIN is None, reason="deno is required for TS MCP runtime checks")
def test_ts_mcp_rejects_invalid_cnpj_and_limit_without_fetch():
    result = _run_deno_eval(
        """
        import { callTool } from "./tools.ts";
        let calls = 0;
        const stubFetch = () => { calls++; return Promise.resolve(new Response("[]", { status: 200 })); };
        const cfg = { restUrl: "https://example.supabase.co/rest/v1", anonKey: "test-key" };

        const rBadCnpj = await callTool("get_fidc_subordination_tracker", { p_cnpjs: ["12345678901"] }, cfg, stubFetch);
        const rHighLimit = await callTool("get_fidc_subordination_tracker", { p_cnpjs: ["05754060000113"], p_limit: 1001 }, cfg, stubFetch);
        const rLowLimit = await callTool("get_fidc_subordination_tracker", { p_cnpjs: ["05754060000113"], p_limit: 0 }, cfg, stubFetch);

        console.log(JSON.stringify({ calls, rBadCnpj, rHighLimit, rLowLimit }));
        """
    )
    assert result["calls"] == 0
    assert result["rBadCnpj"]["isError"] is True
    assert "Invalid CNPJ" in result["rBadCnpj"]["content"][0]["text"]
    assert result["rHighLimit"]["isError"] is True
    assert "p_limit" in result["rHighLimit"]["content"][0]["text"]
    assert result["rLowLimit"]["isError"] is True
    assert "p_limit" in result["rLowLimit"]["content"][0]["text"]


@pytest.mark.skipif(DENO_BIN is None, reason="deno is required for TS MCP runtime checks")
def test_ts_mcp_defense_in_depth_row_cap_and_null_preserving_screens():
    result = _run_deno_eval(
        """
        import { callTool } from "./tools.ts";
        const cfg = { restUrl: "https://example.supabase.co/rest/v1", anonKey: "test-key" };

        const overCapRows = Array.from({ length: 1001 }, (_, i) => ({
          cnpj: "05754060000113",
          period: "2026-01-01",
          classe_serie: `S${i}`,
          tranche_tier: "subordinada",
          subordination_ratio_pct: 20.0,
        }));
        const overCapRes = await callTool(
          "get_fidc_subordination_tracker",
          { p_cnpjs: ["05.754.060/0001-13"], p_limit: 1000 },
          cfg,
          () => Promise.resolve(new Response(JSON.stringify(overCapRows), { status: 200 })),
        );

        const screenRows = [
          {
            cnpj: "05754060000113",
            period: "2026-01-01",
            classe_serie: "Subordinada Junior",
            tranche_tier: "subordinada",
            qt_cota: 100,
            vl_cota: 10,
            implied_tranche_pl: 1000,
            fund_vl_patrim_liq: 5000,
            fund_vl_total: 5000,
            fund_vl_inadimpl: null,
            subordination_ratio_pct: 25.0,
            subordinated_plus_mezz_ratio_pct: 25.0,
            cushion_vs_min_bps: null,
            vl_rentab_mes: 1.0,
            pr_desemp_esperado: null,
            pr_desemp_real: null,
            fetched_at: "2026-02-01T00:00:00Z",
            restatement_count: 0,
            latest_restatement_delivered_at: null,
            latest_restatement_version: null,
            has_fnet_diff: false,
            missing_source_fields: ["min_subordination_pct"],
          },
          {
            cnpj: "05754060000113",
            period: "2026-02-01",
            classe_serie: "Subordinada Junior",
            tranche_tier: "subordinada",
            qt_cota: null,
            vl_cota: 10,
            implied_tranche_pl: null,
            fund_vl_patrim_liq: 5000,
            fund_vl_total: 5000,
            fund_vl_inadimpl: null,
            subordination_ratio_pct: 14.0,
            subordinated_plus_mezz_ratio_pct: 14.0,
            cushion_vs_min_bps: null,
            vl_rentab_mes: -3.5,
            pr_desemp_esperado: null,
            pr_desemp_real: null,
            fetched_at: "2026-03-01T00:00:00Z",
            restatement_count: 2,
            latest_restatement_delivered_at: "2026-03-05T12:00:00Z",
            latest_restatement_version: 3,
            has_fnet_diff: true,
            missing_source_fields: ["min_subordination_pct", "qt_cota"],
          },
        ];
        const okRes = await callTool(
          "get_fidc_subordination_tracker",
          { p_cnpjs: ["05.754.060/0001-13"], run_screens: true },
          cfg,
          () => Promise.resolve(new Response(JSON.stringify(screenRows), { status: 200 })),
        );

        const bodyLine = okRes.content[0].text.split("\\n").slice(2).join("\\n");
        console.log(JSON.stringify({ overCapRes, envelope: JSON.parse(bodyLine) }));
        """
    )
    assert result["overCapRes"]["isError"] is True
    assert ROW_CAP_ERROR_CODE in result["overCapRes"]["content"][0]["text"]

    env = result["envelope"]
    assert env["meta"]["row_count"] == 2
    assert env["meta"]["row_cap"] == 1000
    assert env["rows"][1]["qt_cota"] is None
    assert env["rows"][1]["cushion_vs_min_bps"] is None
    screens_hit = {lead["detector"] for lead in env["review_leads"]}
    assert "structural_subordination_drop" in screens_hit
    assert "restatement_or_missing_field_jump" in screens_hit
    assert all(lead["framing"] == "analyst_review_lead" for lead in env["review_leads"])
    assert all(lead["severity"] in {"LOW", "MEDIUM", "HIGH"} for lead in env["review_leads"])


@pytest.mark.skipif(DENO_BIN is None, reason="deno is required for TS MCP runtime checks")
def test_ts_safe_tool_error_redacts_credentials_urls_and_jwts():
    result = _run_deno_eval(
        """
        import { safeToolError } from "./safe_tool_error.ts";
        const jwt = [
          "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
          "eyJyb2xlIjoic2VydmljZV9yb2xlIn0",
          "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
        ].join(".");
        const pgUrl = "postgres://" + "user:myPass99" + "@db.example.internal:5432/silo";
        const err = new Error(
          `connect failed ${pgUrl} ` +
          `https://zcjbtpxuhdekpwcxmepn.supabase.co/rest/v1/rpc/x ` +
          `Authorization: Bearer ${jwt} apikey=sb_secret_xyz987 raw ${jwt}`
        );
        console.log(JSON.stringify(safeToolError(err)));
        """
    )
    assert result["isError"] is True
    text = result["content"][0]["text"]
    for leaked in ("myPass99", "db.example.internal", "zcjbtpxuhdekpwcxmepn.supabase.co", "eyJhbGci", "sb_secret_xyz987"):
        assert leaked not in text, f"Leaked secret in TS safeToolError: {leaked}"
    assert "[REDACTED_POSTGRES_URL]" in text
    assert "[REDACTED_SUPABASE_URL]" in text
    assert "[REDACTED_JWT]" in text
