"""Typed models, validation, and safe error redaction for the FIDC subordination tracker.

Wraps `api.get_fidc_subordination_tracker` with:
  * strict 14-digit CNPJ normalization and validation (never pads CPFs or guesses);
  * strict `p_limit` bounds check (1..1000);
  * defense-in-depth >1000 row refusal (`SILO_ROW_CAP_EXCEEDED`);
  * strict NULL preservation (never imputes 0 for missing filing fields);
  * optional lazy execution of deterministic screens (`src.fidc_subordination_screens`);
  * `safe_tool_error(exc)` to strip credentials, Postgres URLs, JWTs, Bearer tokens,
    and Supabase URLs/keys before surfacing errors to tools or agents.
"""

from __future__ import annotations

import importlib
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

ROW_CAP = 1000
ROW_CAP_ERROR_CODE = "SILO_ROW_CAP_EXCEEDED"

FIDC_DISCLAIMER = (
    "Signals and tracker metrics are deterministic outputs from public CVM/FNET "
    "filings for analyst review — not compliance verdicts, credit ratings, or "
    "investment advice. NULL indicates a field was not declared at source and is "
    "never imputed as zero."
)

# Only digits and standard Brazilian CNPJ punctuation are accepted before stripping.
_CNPJ_ALLOWED_RE = re.compile(r"^[0-9.\-/\s]+$")
_NON_DIGIT_RE = re.compile(r"\D+")

# Redaction patterns for safe_tool_error (order matters: specific URLs/tokens first).
_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"postgres(?:ql)?://[^\s'\"<>]+", re.IGNORECASE), "[REDACTED_POSTGRES_URL]"),
    (re.compile(r"https?://[a-z0-9-]+\.supabase\.(?:co|in|net)(?:/[^\s'\"<>]*)?", re.IGNORECASE), "[REDACTED_SUPABASE_URL]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]*)?"), "[REDACTED_JWT]"),
    (re.compile(r"\bsb_(?:publishable|secret)_[A-Za-z0-9_-]+"), "[REDACTED_KEY]"),
    (re.compile(r"\bsbp_[A-Za-z0-9_-]+"), "[REDACTED_KEY]"),
    (
        re.compile(
            r"(?i)\b(apikey|api[_-]?key|x-api-key|authorization|password|passwd|secret|access[_-]?token|service[_-]?role[_-]?key)"
            r"(\s*[:=]\s*)(['\"]?)[^\s'\",;&}]+\3"
        ),
        r"\1\2[REDACTED]",
    ),
)


class FidcRowCapExceededError(RuntimeError):
    """Raised when `get_fidc_subordination_tracker` exceeds the 1,000-row cap."""

    def __init__(self, row_count: int, row_cap: int = ROW_CAP, detail: str = "") -> None:
        self.code = ROW_CAP_ERROR_CODE
        self.row_count = row_count
        self.row_cap = row_cap
        msg = (
            f"{ROW_CAP_ERROR_CODE}: returned {row_count} rows, exceeding the "
            f"{row_cap}-row cap. Narrow p_cnpjs, p_date_from/p_date_to, or p_limit."
        )
        if detail:
            msg = f"{msg} ({detail})"
        super().__init__(msg)


def normalize_cnpj(raw: Any) -> str:
    """Normalize a Brazilian CNPJ to 14 digits; raise ValueError on invalid input.

    Accepts formatted CNPJs (e.g. '05.754.060/0001-13') or 14-digit strings.
    Rejects non-strings, letters, 11-digit CPFs, or any length != 14.
    """
    if not isinstance(raw, str):
        raise ValueError(f"Invalid CNPJ {raw!r}: expected a 14-digit CNPJ string.")
    stripped = raw.strip()
    if not stripped or not _CNPJ_ALLOWED_RE.match(stripped):
        raise ValueError(
            f"Invalid CNPJ {raw!r}: must contain only digits and standard CNPJ punctuation (.-/)."
        )
    digits = _NON_DIGIT_RE.sub("", stripped)
    if len(digits) != 14:
        raise ValueError(
            f"Invalid CNPJ {raw!r}: expected exactly 14 digits after normalization, got {len(digits)}."
        )
    return digits


def normalize_cnpjs(cnpjs: Union[str, Sequence[str], None]) -> Optional[List[str]]:
    """Normalize a single CNPJ or sequence of CNPJs; returns None if input is None."""
    if cnpjs is None:
        return None
    if isinstance(cnpjs, str):
        return [normalize_cnpj(cnpjs)]
    items = list(cnpjs)
    if not items:
        raise ValueError("p_cnpjs cannot be an empty list; pass None to omit the filter.")
    return [normalize_cnpj(item) for item in items]


def validate_limit(limit: Any) -> int:
    """Validate p_limit is an integer in 1..1000 (booleans rejected)."""
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError(f"Invalid p_limit {limit!r}: must be an integer between 1 and {ROW_CAP}.")
    if limit < 1 or limit > ROW_CAP:
        raise ValueError(f"Invalid p_limit {limit}: must be between 1 and {ROW_CAP}.")
    return limit


def redact_sensitive_text(text: str) -> str:
    """Strip Postgres URLs, Supabase URLs, Bearer tokens, JWTs, and API keys."""
    out = text
    for pattern, replacement in _REDACTION_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def safe_tool_error(exc: Union[BaseException, str]) -> Dict[str, Any]:
    """Build a credential-safe error payload suitable for tool/agent responses."""
    raw_msg = str(exc)
    redacted = redact_sensitive_text(raw_msg)
    error_type = type(exc).__name__ if isinstance(exc, BaseException) else "Error"
    code = getattr(exc, "code", None)
    if code is None and ROW_CAP_ERROR_CODE in raw_msg:
        code = ROW_CAP_ERROR_CODE
    elif code is None and "22023" in raw_msg:
        code = "22023"
    return {
        "isError": True,
        "error_type": error_type,
        "code": code,
        "message": redacted,
    }


def _to_iso(value: Union[str, date, datetime, None]) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


class FidcSubordinationRequest(BaseModel):
    """Validated request parameters for `api.get_fidc_subordination_tracker`."""

    model_config = ConfigDict(extra="forbid")

    p_cnpjs: Optional[List[str]] = None
    p_date_from: Optional[Union[str, date]] = None
    p_date_to: Optional[Union[str, date]] = None
    p_as_of_date: Optional[Union[str, datetime, date]] = None
    p_include_restatement_meta: bool = True
    p_limit: int = Field(default=200)

    @field_validator("p_cnpjs", mode="before")
    @classmethod
    def _validate_cnpjs(cls, value: Any) -> Optional[List[str]]:
        return normalize_cnpjs(value)

    @field_validator("p_limit", mode="before")
    @classmethod
    def _validate_limit(cls, value: Any) -> int:
        return validate_limit(value)

    def to_rpc_params(self) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "p_include_restatement_meta": self.p_include_restatement_meta,
            "p_limit": self.p_limit,
        }
        if self.p_cnpjs is not None:
            params["p_cnpjs"] = self.p_cnpjs
        if self.p_date_from is not None:
            params["p_date_from"] = _to_iso(self.p_date_from)
        if self.p_date_to is not None:
            params["p_date_to"] = _to_iso(self.p_date_to)
        if self.p_as_of_date is not None:
            params["p_as_of_date"] = _to_iso(self.p_as_of_date)
        return params


class FidcSubordinationRow(BaseModel):
    """One row from `api.get_fidc_subordination_tracker`, preserving NULLs strictly."""

    model_config = ConfigDict(extra="allow")

    cnpj: str
    period: Optional[Union[date, str]] = None
    classe_serie: Optional[str] = None
    tranche_tier: Optional[str] = None
    qt_cota: Optional[float] = None
    vl_cota: Optional[float] = None
    implied_tranche_pl: Optional[float] = None
    fund_vl_patrim_liq: Optional[float] = None
    fund_vl_total: Optional[float] = None
    fund_vl_inadimpl: Optional[float] = None
    subordination_ratio_pct: Optional[float] = None
    subordinated_plus_mezz_ratio_pct: Optional[float] = None
    cushion_vs_min_bps: Optional[float] = None
    vl_rentab_mes: Optional[float] = None
    pr_desemp_esperado: Optional[float] = None
    pr_desemp_real: Optional[float] = None
    fetched_at: Optional[Union[datetime, str]] = None
    restatement_count: Optional[int] = None
    latest_restatement_delivered_at: Optional[Union[datetime, str]] = None
    latest_restatement_version: Optional[int] = None
    has_fnet_diff: Optional[bool] = None
    missing_source_fields: Optional[List[str]] = None


class FidcSubordinationMeta(BaseModel):
    """Provenance and cap metadata for a subordination tracker response."""

    row_count: int
    row_cap: int = ROW_CAP
    as_of_date: Optional[str] = None
    disclaimer: str = FIDC_DISCLAIMER


class FidcSubordinationResponse(BaseModel):
    """Typed response envelope for `SiloClient.get_fidc_subordination_tracker`."""

    meta: FidcSubordinationMeta
    rows: List[FidcSubordinationRow]
    review_leads: List[Dict[str, Any]] = Field(default_factory=list)


def run_optional_screens(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Lazily invoke `src.fidc_subordination_screens.run_fidc_screens(rows)`."""
    try:
        mod = importlib.import_module("src.fidc_subordination_screens")
    except ImportError as exc:
        raise ImportError(
            "run_screens=True requires `src.fidc_subordination_screens` to be importable."
        ) from exc
    fn = getattr(mod, "run_fidc_screens", None)
    if not callable(fn):
        raise RuntimeError(
            "`src.fidc_subordination_screens.run_fidc_screens` is not available."
        )
    result = fn(rows)
    if isinstance(result, dict) and "review_leads" in result:
        return list(result["review_leads"])
    if isinstance(result, list):
        return [
            item.model_dump() if hasattr(item, "model_dump") else dict(item)
            for item in result
        ]
    return list(result or [])


def build_fidc_subordination_response(
    raw_rows: Sequence[Dict[str, Any]],
    *,
    as_of_date: Optional[Union[str, datetime, date]] = None,
    run_screens: bool = False,
) -> FidcSubordinationResponse:
    """Validate row cap, parse rows without imputing NULLs, and optionally run screens."""
    rows_list = list(raw_rows)
    if len(rows_list) > ROW_CAP:
        raise FidcRowCapExceededError(len(rows_list), ROW_CAP)

    parsed_rows = [FidcSubordinationRow.model_validate(r) for r in rows_list]
    leads: List[Dict[str, Any]] = []
    if run_screens:
        leads = run_optional_screens(rows_list)

    return FidcSubordinationResponse(
        meta=FidcSubordinationMeta(
            row_count=len(parsed_rows),
            row_cap=ROW_CAP,
            as_of_date=_to_iso(as_of_date),
            disclaimer=FIDC_DISCLAIMER,
        ),
        rows=parsed_rows,
        review_leads=leads,
    )
