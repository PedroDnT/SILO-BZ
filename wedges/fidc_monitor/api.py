"""Typed Pydantic v2 read-only API & silo-mcp tool adapter for Wedge A.

Honors SILO-BZ's serving & security contracts:
- Read-only PostgREST ``api.*`` RPC access via ``apikey`` header only.
- Hard 1,000-row cap: refuses >1,000 rows with ``RowCapExceededError``
  (SQLSTATE ``22023`` semantics) — never trims silently.
- ``safe_tool_error`` strips credentials, keys, tokens, DB URIs, and URLs.
- Narrow windowing / ``p_cnpj`` filtering on ``api.fund_restatements`` to avoid
  PostgREST anonymous statement timeouts (SQLSTATE ``57014``).
- Strict review-lead framing on every emitted signal.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import os
import re
from typing import Any, Literal, Mapping, Protocol, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator
import requests

from wedges.fidc_monitor.detectors import (
    REVIEW_LEAD_DISCLAIMER,
    ConcentrationAnalyzer,
    DelinquencySpikeDetector,
    ReviewLeadRecord,
    SubordinationCushionMonitor,
    ValuationSmoothingAnalyzer,
    _make_lead,
    _to_float,
)

ROW_CAP: int = 1000
MAX_UNFILTERED_RESTATEMENT_DAYS: int = 7
BRT = timezone(timedelta(hours=-3))

DEFAULT_SILO_URL = "https://zcjbtpxuhdekpwcxmepn.supabase.co/rest/v1"
DEFAULT_PUBLISHABLE_KEY = "sb_publishable__yfFQsykAglrvc9GS6_PYw_B24ex437"


class RowCapExceededError(ValueError):
    """Raised when a query or RPC exceeds the hard 1,000-row cap (SQLSTATE 22023)."""

    sqlstate: str = "22023"

    def __init__(self, endpoint: str, row_count: int, cap: int = ROW_CAP) -> None:
        self.endpoint = endpoint
        self.row_count = row_count
        self.cap = cap
        super().__init__(
            f"{endpoint}: result exceeded the {cap}-row hard cap (received {row_count} rows; "
            f"SQLSTATE {self.sqlstate}). Narrow p_cnpj or date window — results are never trimmed silently."
        )


class SiloRpcError(RuntimeError):
    """Structured error returned by a SILO-BZ PostgREST RPC call."""

    def __init__(
        self,
        endpoint: str,
        status_code: int,
        body: str,
        sqlstate: str = "",
    ) -> None:
        self.endpoint = endpoint
        self.status_code = status_code
        self.body = body
        self.sqlstate = sqlstate
        super().__init__(f"RPC {endpoint} failed with HTTP {status_code} ({sqlstate or 'no-code'})")


def assert_row_cap(rows: Sequence[Any], endpoint: str, cap: int = ROW_CAP) -> list[Any]:
    """Enforce SILO-BZ's 1,000-row hard cap. Refuses >cap; never truncates."""
    if len(rows) > cap:
        raise RowCapExceededError(endpoint=endpoint, row_count=len(rows), cap=cap)
    return list(rows)


def safe_tool_error(
    exc: Exception,
    secrets: tuple[str | None, ...] = (),
) -> dict[str, Any]:
    """Sanitize any exception for tool/MCP responses without leaking credentials."""

    def _redact(raw: Any) -> str:
        msg = str(raw)
        env_secrets = (
            os.environ.get("SILO_ANON_KEY"),
            os.environ.get("POSTGRES_URL"),
            os.environ.get("SILO_API_DATABASE_URL"),
            os.environ.get("OPENAI_API_KEY"),
            os.environ.get("SUPABASE_ACCESS_TOKEN"),
        )
        for secret in (*secrets, *env_secrets):
            if secret:
                msg = msg.replace(secret, "[redacted]")
        msg = re.sub(r"postgres(?:ql)?://\S+", "[redacted-db-uri]", msg, flags=re.IGNORECASE)
        msg = re.sub(r"sb_(?:publishable|secret)_[A-Za-z0-9_-]+", "[redacted-key]", msg)
        msg = re.sub(r"sk-[A-Za-z0-9_-]+", "[redacted-key]", msg)
        msg = re.sub(r"(?i)Bearer\s+\S+", "Bearer [redacted]", msg)
        msg = re.sub(
            r"(?i)(?:apikey|authorization|token|password|secret)\s*[:=]\s*\S+",
            "[redacted-credential]",
            msg,
        )
        msg = re.sub(r"https?://\S+", "[redacted-url]", msg)
        return msg[:300]

    if isinstance(exc, RowCapExceededError):
        return {
            "error": "RowCapExceededError",
            "sqlstate": exc.sqlstate,
            "endpoint": exc.endpoint,
            "cap": exc.cap,
            "message": _redact(exc),
        }

    if isinstance(exc, SiloRpcError):
        parsed_msg = exc.body
        parsed_code = exc.sqlstate
        parsed_hint = ""
        try:
            payload = json.loads(exc.body)
            if isinstance(payload, dict):
                parsed_msg = str(payload.get("message") or parsed_msg)
                parsed_code = str(payload.get("code") or parsed_code)
                parsed_hint = str(payload.get("hint") or "")
        except (ValueError, TypeError):
            pass
        result: dict[str, Any] = {
            "error": "SiloRpcError",
            "status": exc.status_code,
            "sqlstate": parsed_code if re.fullmatch(r"[A-Z0-9_]{1,40}", parsed_code) else "",
            "message": _redact(parsed_msg or "API request failed"),
        }
        if parsed_hint:
            result["hint"] = _redact(parsed_hint)
        return result

    return {
        "error": type(exc).__name__,
        "message": _redact(exc) or "Request failed; verify arguments and endpoint availability.",
    }


# ---------------------------------------------------------------------------
# Pydantic v2 Request / Response Models
# ---------------------------------------------------------------------------
class MonitorQuery(BaseModel):
    """Typed query contract for Wedge A FIDC credit monitoring."""

    model_config = ConfigDict(extra="forbid")

    cnpj: str | None = Field(
        default=None,
        description="Optional 14-digit FIDC CNPJ (digits only or formatted). Omit to screen top funds.",
    )
    driver: Literal[
        "consistent_worsening",
        "step_change",
        "volatile",
        "improving",
        "stable",
    ] = Field(
        default="consistent_worsening",
        description="Filter passed to api.screen_delinquency_drivers when cnpj is omitted.",
    )
    min_delta_brl: float = Field(default=100_000_000.0, ge=0.0)
    min_delinquency_delta_pp: float = Field(default=5.0, ge=0.0, le=100.0)
    max_funds: int = Field(default=5, ge=1, le=25)
    from_date: str | None = Field(
        default=None,
        description="ISO YYYY-MM-DD lower bound for tranche/aging/sacado lookback.",
    )
    to_date: str | None = Field(
        default=None,
        description="ISO YYYY-MM-DD upper bound.",
    )
    restatement_window_days: int = Field(
        default=3,
        ge=1,
        le=MAX_UNFILTERED_RESTATEMENT_DAYS,
        description="Market-wide FNET restatement window in days (<= 7 to avoid 57014 timeouts).",
    )

    @field_validator("cnpj")
    @classmethod
    def _validate_cnpj(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        digits = re.sub(r"\D", "", value)
        if len(digits) != 14:
            raise ValueError(f"cnpj must contain 14 digits, got {len(digits)}")
        return digits


class ReviewLeadModel(BaseModel):
    """Pydantic v2 representation of a strictly framed review lead."""

    cnpj: str
    period: str | None = None
    signal_id: str
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    framing: Literal["review_lead"] = "review_lead"
    title: str
    explanation: str
    evidence: dict[str, Any]
    next_steps: list[str]
    caveats: list[str]
    attribution: str
    disclaimer: str = REVIEW_LEAD_DISCLAIMER

    @classmethod
    def from_record(cls, rec: ReviewLeadRecord) -> "ReviewLeadModel":
        return cls(**rec.to_dict())


class RestatementEventModel(BaseModel):
    fnet_id: int
    previous_fnet_id: int | None = None
    cnpj: str | None = None
    fund_name: str | None = None
    tipo_documento: str | None = None
    reference_raw: str | None = None
    reference_date: str | None = None
    versao: int | None = None
    modalidade: str | None = None
    delivered_at: str | None = None
    lag_days: int | None = None
    n_fields_changed: int | None = None
    diff_status: str | None = None


class FidcFundMonitorResult(BaseModel):
    cnpj: str
    fund_name: str | None = None
    latest_period: str | None = None
    nav_brl: float | None = None
    delinquency_pct: float | None = None
    delinquency_delta_pp: float | None = None
    subordination_ratio_pct: float | None = None
    prior_subordination_ratio_pct: float | None = None
    sacado_hhi: float | None = None
    sacado_top1_pct: float | None = None
    sacado_top5_pct: float | None = None
    restatements: list[RestatementEventModel] = Field(default_factory=list)
    review_leads: list[ReviewLeadModel] = Field(default_factory=list)
    framing: Literal["review_lead"] = "review_lead"


class MonitorResponse(BaseModel):
    generated_at_utc3: str
    generated_at_utc: str
    mode: Literal["live_readonly", "offline_fixture"]
    row_cap: int = ROW_CAP
    funds_evaluated: int
    leads_total: int
    results: list[FidcFundMonitorResult]
    restatement_window_sample: list[RestatementEventModel] = Field(default_factory=list)
    disclaimer: str = REVIEW_LEAD_DISCLAIMER


# ---------------------------------------------------------------------------
# Read-only RPC Client Protocol & Implementation
# ---------------------------------------------------------------------------
class RpcTransport(Protocol):
    def call_rpc(self, fn_name: str, payload: Mapping[str, Any]) -> list[dict[str, Any]]: ...


class SiloReadOnlyClient:
    """Read-only PostgREST client for SILO-BZ ``api.*`` RPCs."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float = 20.0,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("SILO_URL") or DEFAULT_SILO_URL).rstrip("/")
        self._api_key = api_key or os.environ.get("SILO_ANON_KEY") or DEFAULT_PUBLISHABLE_KEY
        self.timeout_seconds = timeout_seconds
        self._session = session or requests.Session()

    def call_rpc(self, fn_name: str, payload: Mapping[str, Any]) -> list[dict[str, Any]]:
        url = f"{self.base_url}/rpc/{fn_name}"
        headers = {
            "apikey": self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        resp = self._session.post(url, headers=headers, json=dict(payload), timeout=self.timeout_seconds)
        if resp.status_code >= 400:
            sqlstate = ""
            try:
                err = resp.json()
                if isinstance(err, dict):
                    sqlstate = str(err.get("code") or "")
            except ValueError:
                pass
            if sqlstate == "22023" and "1000" in resp.text:
                raise RowCapExceededError(endpoint=f"api.{fn_name}", row_count=ROW_CAP + 1)
            raise SiloRpcError(
                endpoint=f"api.{fn_name}",
                status_code=resp.status_code,
                body=resp.text,
                sqlstate=sqlstate,
            )

        data = resp.json()
        if not isinstance(data, list):
            raise SiloRpcError(
                endpoint=f"api.{fn_name}",
                status_code=resp.status_code,
                body="Expected JSON array from PostgREST RPC",
            )
        return assert_row_cap(data, endpoint=f"api.{fn_name}")


# ---------------------------------------------------------------------------
# Service Orchestrator & silo-mcp Tool Spec
# ---------------------------------------------------------------------------
class FidcCreditMonitorService:
    """Runs Wedge A detectors over SILO-BZ read-only ``api.*`` RPCs."""

    def __init__(self, client: RpcTransport) -> None:
        self.client = client
        self.smoothing = ValuationSmoothingAnalyzer()
        self.concentration = ConcentrationAnalyzer()
        self.subordination = SubordinationCushionMonitor()
        self.delinquency = DelinquencySpikeDetector()

    def run(
        self,
        query: MonitorQuery,
        *,
        mode: Literal["live_readonly", "offline_fixture"] = "live_readonly",
        now_utc: datetime | None = None,
    ) -> MonitorResponse:
        now = now_utc or datetime.now(timezone.utc)
        now_brt = now.astimezone(BRT)
        today = now_brt.date()

        from_date = query.from_date or (today - timedelta(days=400)).isoformat()
        to_date = query.to_date or today.isoformat()

        # 1. Select candidate FIDCs
        candidates: list[dict[str, Any]]
        if query.cnpj:
            candidates = [{"cnpj": query.cnpj, "fund_name": None}]
        else:
            screen_rows = self.client.call_rpc(
                "screen_delinquency_drivers",
                {
                    "p_driver": query.driver,
                    "p_min_delta_brl": query.min_delta_brl,
                    "p_min_delta_pp": query.min_delinquency_delta_pp,
                },
            )
            candidates = screen_rows[: query.max_funds]

        results: list[FidcFundMonitorResult] = []
        for cand in candidates:
            cnpj = re.sub(r"\D", "", str(cand.get("cnpj") or ""))
            if len(cnpj) != 14:
                continue
            results.append(
                self._evaluate_single_fund(
                    cnpj=cnpj,
                    screen_row=cand,
                    from_date=from_date,
                    to_date=to_date,
                )
            )

        # 2. Market-wide FNET FIDC restatement sample using a narrow window (<= 7d)
        #    so api.fund_restatements never triggers SQLSTATE 57014 timeouts.
        rest_to = date.fromisoformat(to_date)
        rest_from = rest_to - timedelta(days=query.restatement_window_days - 1)
        raw_restatements = self.client.call_rpc(
            "fund_restatements",
            {
                "p_tipo_fundo": "FIDC",
                "p_from": rest_from.isoformat(),
                "p_to": rest_to.isoformat(),
            },
        )
        restatement_sample = [
            RestatementEventModel(
                fnet_id=int(r["fnet_id"]),
                previous_fnet_id=r.get("previous_fnet_id"),
                cnpj=r.get("cnpj"),
                fund_name=r.get("fund_name"),
                tipo_documento=r.get("tipo_documento"),
                reference_raw=r.get("reference_raw"),
                reference_date=r.get("reference_date"),
                versao=r.get("versao"),
                modalidade=r.get("modalidade"),
                delivered_at=r.get("delivered_at"),
                lag_days=r.get("lag_days"),
                n_fields_changed=r.get("n_fields_changed"),
                diff_status=r.get("diff_status"),
            )
            for r in raw_restatements[:15]
            if r.get("fnet_id") is not None
        ]

        leads_total = sum(len(r.review_leads) for r in results)
        return MonitorResponse(
            generated_at_utc3=now_brt.strftime("%Y-%m-%d %H:%M:%S UTC-3"),
            generated_at_utc=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            mode=mode,
            funds_evaluated=len(results),
            leads_total=leads_total,
            results=results,
            restatement_window_sample=restatement_sample,
        )

    def _evaluate_single_fund(
        self,
        *,
        cnpj: str,
        screen_row: Mapping[str, Any],
        from_date: str,
        to_date: str,
    ) -> FidcFundMonitorResult:
        leads: list[ReviewLeadRecord] = []

        # Tranches -> subordination cushion & senior quota smoothing
        tranches = self.client.call_rpc(
            "fidc_tranches",
            {"p_cnpj": cnpj, "p_from": from_date, "p_to": to_date},
        )
        by_period: dict[str, list[dict[str, Any]]] = {}
        for row in tranches:
            p = str(row.get("period") or "")
            if p:
                by_period.setdefault(p, []).append(row)
        sorted_periods = sorted(by_period.keys())

        latest_period = sorted_periods[-1] if sorted_periods else (
            screen_row.get("last_month") or screen_row.get("latest_period")
        )
        current_sub = (
            self.subordination.compute_subordination_ratio_pct(by_period[sorted_periods[-1]])
            if sorted_periods
            else None
        )
        prior_sub = (
            self.subordination.compute_subordination_ratio_pct(by_period[sorted_periods[-2]])
            if len(sorted_periods) >= 2
            else None
        )
        sub_lead = self.subordination.evaluate(
            cnpj=cnpj,
            period=latest_period,
            current_ratio_pct=current_sub,
            prior_ratio_pct=prior_sub,
        )
        if sub_lead is not None:
            leads.append(sub_lead)

        # Valuation smoothing on the largest-observation tranche series
        series_by_label: dict[str, list[tuple[str, float | None]]] = {}
        for row in tranches:
            label = str(row.get("classe_serie") or "")
            p = str(row.get("period") or "")
            if label and p:
                series_by_label.setdefault(label, []).append((p, _to_float(row.get("quota_value"))))
        if series_by_label:
            longest_series = max(series_by_label.values(), key=len)
            longest_series.sort(key=lambda item: item[0])
            quotas = [v for _, v in longest_series]
            ac_lead = self.smoothing.detect_autocorrelation(cnpj, quotas, period=latest_period)
            if ac_lead is not None:
                leads.append(ac_lead)
            stale_lead = self.smoothing.detect_stale_pricing(cnpj, quotas, period=latest_period)
            if stale_lead is not None:
                leads.append(stale_lead)
            dist_lead = self.smoothing.detect_distribution_anomaly(cnpj, quotas, period=latest_period)
            if dist_lead is not None:
                leads.append(dist_lead)

        # Delinquency metrics (from screen_row if present, preserving NULLs)
        nav_brl = _to_float(
            screen_row.get("nav_end") or screen_row.get("latest_nav") or screen_row.get("nav_brl")
        )
        delinq_pct = _to_float(
            screen_row.get("rate_end")
            or screen_row.get("latest_delinquency_pct")
            or screen_row.get("delinquency_pct")
        )
        delinq_delta_pp = _to_float(
            screen_row.get("delta_pp") or screen_row.get("delinquency_delta_pp")
        )
        prior_delinq_pct = (
            round(delinq_pct - delinq_delta_pp, 2)
            if (delinq_pct is not None and delinq_delta_pp is not None)
            else None
        )
        delinq_lead = self.delinquency.evaluate(
            cnpj=cnpj,
            period=latest_period,
            delinquency_pct=delinq_pct,
            prior_delinquency_pct=prior_delinq_pct,
        )
        if delinq_lead is not None:
            leads.append(delinq_lead)

        # Debtor concentration (cvm_fidc_sacado, tab VIII — latest period only)
        sacados = self.client.call_rpc(
            "fidc_sacados",
            {"p_cnpj": cnpj, "p_limit": 25},
        )
        latest_sacado_period = max((str(r.get("period") or "") for r in sacados), default="")
        latest_sacados = [
            (f"rank_{r.get('seq')}", _to_float(r.get("valor")))
            for r in sacados
            if str(r.get("period") or "") == latest_sacado_period
        ]
        conc_metrics, conc_leads = self.concentration.analyze_exposures(
            cnpj=cnpj,
            period=latest_sacado_period or latest_period,
            exposures=latest_sacados,
        )
        leads.extend(conc_leads)

        # Fund-specific FNET restatements (filtered by p_cnpj -> fast, no 57014 timeout)
        fund_rest = self.client.call_rpc(
            "fund_restatements",
            {"p_cnpj": cnpj, "p_from": from_date, "p_to": to_date},
        )
        restatement_models: list[RestatementEventModel] = []
        for r in fund_rest[:10]:
            if r.get("fnet_id") is None:
                continue
            model = RestatementEventModel(
                fnet_id=int(r["fnet_id"]),
                previous_fnet_id=r.get("previous_fnet_id"),
                cnpj=r.get("cnpj") or cnpj,
                fund_name=r.get("fund_name"),
                tipo_documento=r.get("tipo_documento"),
                reference_raw=r.get("reference_raw"),
                reference_date=r.get("reference_date"),
                versao=r.get("versao"),
                modalidade=r.get("modalidade"),
                delivered_at=r.get("delivered_at"),
                lag_days=r.get("lag_days"),
                n_fields_changed=r.get("n_fields_changed"),
                diff_status=r.get("diff_status"),
            )
            restatement_models.append(model)

        if restatement_models:
            top_rest = restatement_models[0]
            sev = "HIGH" if top_rest.modalidade == "RC" else "MEDIUM"
            leads.append(
                _make_lead(
                    cnpj=cnpj,
                    period=top_rest.reference_date or latest_period,
                    signal_id="restatement_material_change",
                    severity=sev,
                    evidence={
                        "fnet_id": top_rest.fnet_id,
                        "previous_fnet_id": top_rest.previous_fnet_id,
                        "versao": top_rest.versao,
                        "modalidade": top_rest.modalidade,
                        "lag_days": top_rest.lag_days,
                        "n_fields_changed": top_rest.n_fields_changed,
                    },
                )
            )

        return FidcFundMonitorResult(
            cnpj=cnpj,
            fund_name=screen_row.get("fund_name") or (restatement_models[0].fund_name if restatement_models else None),
            latest_period=latest_period,
            nav_brl=nav_brl,
            delinquency_pct=delinq_pct,
            delinquency_delta_pp=delinq_delta_pp,
            subordination_ratio_pct=current_sub,
            prior_subordination_ratio_pct=prior_sub,
            sacado_hhi=conc_metrics["hhi"],
            sacado_top1_pct=conc_metrics["top1_pct"],
            sacado_top5_pct=conc_metrics["top5_pct"],
            restatements=restatement_models,
            review_leads=[ReviewLeadModel.from_record(lead) for lead in leads],
        )


def silo_mcp_tool_definition() -> dict[str, Any]:
    """MCP tool descriptor for Wedge A (compatible with silo-mcp tools/list shape)."""
    return {
        "name": "fidc_credit_monitor",
        "description": (
            "Wedge A read-only FIDC Delinquency, Subordination & Restatement Monitor. "
            "Combines SILO-BZ FIDC tranches, delinquency drivers, anonymized debtor "
            "concentration (HHI/Top-N), valuation-smoothing checks, and FNET restatements. "
            "Refuses >1,000 rows (SQLSTATE 22023) without silent truncation. "
            "All flags are strictly review leads for analyst triage, never allegations."
        ),
        "inputSchema": MonitorQuery.model_json_schema(),
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "rowCap": ROW_CAP,
            "framing": "review_lead",
        },
    }
