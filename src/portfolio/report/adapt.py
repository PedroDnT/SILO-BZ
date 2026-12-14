"""The engine's JSON (schema 1.x and 2.x) as the report's view.

The Redator, the Revisor and the renderer were written against a view of the engine's output
(``tests/fixtures/portfolio/report_provisional_engine_output.json``: ``lines``, ``fees.by_line``,
``lookthrough.shared_exposure``, ``indexer.buckets``...). The engine's own schema is richer and
named differently (``docs/reference/portfolio/engine-output.md``), so this module is the mapping
table of that page as code: it renames, selects and reshapes. It computes no figure, with one exception
(``cda_age_months``, two engine dates subtracted): every number
is copied from the engine document (percentages the view needs are fields the engine writes,
``portfolio_pct`` and friends), and every label that says what a fee is comes from the engine. The return, tax and
market-equivalent blocks write codes only (engine 2.0): their reader text is ``report/labels.py``'s, added here.

The view holds no holder, account or statement-file identifier (the engine's ``statement.holder``
is not copied), so the Redator's ``assert_masked`` stays true.

Each section's projection is in ``report/sections/<section>.py`` (its ``project``), beside the HTML that reads
it; this module holds the shared header, the provenance list and ``to_view``.

The view's ``sections`` and ``gaps`` come from ``src/portfolio/sections.py``, where every diagnosis section is declared.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.portfolio.sections import dated_keys, report_gaps, sections_view
# Each section's projection and its helpers live in report/sections/; imported back under the names this
# module always had, so to_view and every caller of adapt.<name> stay as they were.
from src.portfolio.report.sections._view import (  # noqa: F401
    _prov,
    _line_ids,
    _pick,
    _opt_reason,
    _section_reason,
)
from src.portfolio.report.sections.identification import (  # noqa: F401
    BADGES,
    BADGE_LABEL,
    _asset_type,
    project as _line_view,
    _badges,
)
from src.portfolio.report.sections.fees import (  # noqa: F401
    FEES_BASIS,
    _fee_line_view,
    project as _fees_view,
    _fee_comparison_view,
    _fee_summary_view,
)
from src.portfolio.report.sections.exposure import (  # noqa: F401
    SHARED_GROUPS_SHOWN,
    LEVEL_BY_KIND,
    project as _lookthrough_view,
    ORIGIN_ASSETS,
    ORIGIN_MAX_LINES,
    ORIGIN_SHOWN_LINES,
    CENTAVO,
    _month_index,
    cda_age_months,
    _asset_match,
    _num,
    _origin_segment,
    _mark_overflow,
    _exposure_origin,
    TREE_FUNDS,
    TREE_ASSETS,
    _lookthrough_tree,
    _allocation_view,
    _buckets,
)
from src.portfolio.report.sections.concentration import (  # noqa: F401
    project as _concentration_view,
    _manager_view,
)
from src.portfolio.report.sections.credit import (  # noqa: F401
    _CREDIT_COPY,
    project as _credit_view,
)
from src.portfolio.report.sections.liquidity import (  # noqa: F401
    _LIQUIDITY_LINE_COPY,
    _LIQUIDITY_COPY,
    project as _liquidity_view,
)
from src.portfolio.report.sections.risks import (  # noqa: F401
    _RISKS_COPY,
    project as _risks_view,
)
from src.portfolio.report.sections.restatements import (  # noqa: F401
    project as _restatements_view,
)
from src.portfolio.report.sections.risk_screens import (  # noqa: F401
    project as _risk_view,
)
from src.portfolio.report.sections.movement import (  # noqa: F401
    _MOVEMENT_LINE_COPY,
    _MOVEMENT_COPY,
    _MOVEMENT_NOT_EVAL_KEYS,
    _movement_line_view,
    project as _movement_view,
)
from src.portfolio.report.sections.returns import (  # noqa: F401
    RETURN_WINDOW_DROP,
    _CONTRACTED_COPY,
    _RETURN_FEE_COPY,
    _RETURN_LINE_COPY,
    _RETURN_TOP_COPY,
    _RETURN_CDI_COPY,
    _RETURN_WIN_META,
    _RETURN_COV_COPY,
    _CONTRIB_WIN_COPY,
    _CONTRIB_LINE_COPY,
    _BENCHMARK_COPY,
    _contracted_view,
    project as _returns_view,
    _contribution_view,
    _benchmark_view,
)
from src.portfolio.report.sections.equivalents import (  # noqa: F401
    EQUIVALENT_WINDOW_DROP,
    _EQUIVALENT_LINE_COPY,
    _EQUIVALENT_TOP_COPY,
    _EQUIVALENT_WIN_META,
    project as _equivalents_view,
)
from src.portfolio.report.sections.tax import (  # noqa: F401
    _no_rule_source,
    _TAX_TOP_COPY,
    _TAX_RULES_FILE_COPY,
    _TAX_FLAG_COPY,
    project as _tax_view,
)

VIEW_VERSION = "report-view-2"

# The report names the source of each tool for its footer and the Revisor's citation rule.
SOURCE_BY_TOOL = {
    "lookup": "CVM", "company_financials": "CVM", "portfolio_resolve": "CVM", "portfolio_fees": "CVM",
    "portfolio_lookthrough": "CVM", "portfolio_movement": "CVM", "fidc_portfolio": "CVM", "quote_latest": "B3", "short_interest": "B3",
    "portfolio_instruments": "CVM", "portfolio_fund_terms": "CVM",
    "fund_restatements": "FNET", "fund_restatement_diff": "FNET", "screen_restatements": "FNET",
    "screen_late_filers": "FNET",
    # engine 1.10: the return block's series (fund quota from CVM, closes from B3, the CDI from BCB's SGS 12)
    "fund_nav": "CVM", "quote_history": "B3", "trade_consolidated_history": "B3", "macro_series": "BCB",
    # engine 1.13: the class distribution is CVM's quotas; the equivalents list is SILO's ETF registry (CVM) with the
    # etfsbrasil PL and fee, listed apart as ETFSBRASIL with the snapshot date (see _provenance_view)
    "class_return_distribution": "CVM", "portfolio_equivalents": "ETFSBRASIL",
    # schema 2.1 (#766): the CRA / CRI curve is the securitizer's CVM filing; the IPCA of a contracted rate is BCB's
    "portfolio_credit_returns": "CVM", "inflation": "BCB",
}


def _provenance_view(eng: dict) -> tuple[list[dict], dict[str, str]]:
    dates: dict[int, str] = {}

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            if x.get("tool") not in (None, "statement") and x.get("call_id") is not None and x.get("data_date"):
                dates.setdefault(x["call_id"], x["data_date"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    for key in dated_keys():
        walk(eng.get(key))
    prov = []
    by_source: dict[str, str] = {}
    for p in eng["provenance"]:
        src = SOURCE_BY_TOOL.get(p["tool"], "CVM")
        when = dates.get(p["call_id"])
        if when is None and p["tool"] != "portfolio_equivalents":  # its date is the ETF snapshot's or none, never the run's
            when = (p.get("requested_at_utc") or "")[:10] or None
        # engine 1.7: the request params and any error text stay in the engine JSON; the report's view has neither
        prov.append({"id": p.get("id") or f"p{p['call_id']}", "endpoint": f"api.{p['tool']}", "source": src,
                     "data_date": when, "failed": p.get("error") is not None})
        if when and (src not in by_source or when > by_source[src]):
            by_source[src] = when
    # engine 1.5: an ETF's fee comes through portfolio_fees but from etfsbrasil.com.br, a third-party site; it is
    # listed as its own source with the snapshot date, so the report never dates or credits it as CVM's
    fees = eng.get("fees") or {}
    fee_lines = [*(fees.get("lines") or []), *(fees.get("underlying") or [])]
    site_dates = [str(h["as_of"]) for h in ((ln.get("headline") or {}) for ln in fee_lines)
                  if h.get("kind") == "etf_site" and h.get("as_of")]
    # engine 1.6: the site's cotistas and PL date it too, whatever the fee's state
    site_dates += [str(es["as_of"]) for es in ((ln.get("etf_site") or {}) for ln in fee_lines)
                   if es.get("as_of") and (es.get("nr_cotistas") is not None or es.get("pl_brl") is not None)]
    # engine 1.13: the equivalent ETF's PL and fee are the same site's, dated by their snapshots
    for ln in (eng.get("equivalents") or {}).get("lines") or []:
        etf = ln.get("etf") or {}
        site_dates += [str(etf[k]) for k in ("pl_as_of", "fee_as_of") if etf.get(k)]
    if site_dates:
        by_source["ETFSBRASIL"] = max(site_dates)
    return prov, by_source


def is_engine_output(doc: dict) -> bool:
    return str(doc.get("schema_version", "")).startswith(("1.", "2.")) and "statement" in doc and "identification" in doc


# Optional sections attached to the view when present in the engine document (declared in view order).
_OPTIONAL_SECTIONS: tuple[tuple[str, Callable[[dict[str, Any]], Any]], ...] = (
    ("movement", _movement_view),
    ("concentration", _concentration_view),
    ("allocation", _allocation_view),
    ("risks", _risks_view),
    ("credit", _credit_view),
    ("liquidity", _liquidity_view),
    ("returns", _returns_view),
    ("tax", _tax_view),
    ("equivalents", _equivalents_view),
)


def to_view(eng: dict) -> dict:
    """The report's view of an engine document (schema 1.x or 2.x)."""
    positions = eng["statement"]["positions"]
    idents = {ln["line_no"]: ln for ln in eng["identification"]["lines"]}
    lines = [_line_view(p, idents.get(p["line_no"]) or {}) for p in positions]
    names = {p["line_no"]: (idents.get(p["line_no"], {}).get("identity") or {}).get("name") or p.get("linha_extrato") for p in positions}
    counts = eng["identification"]["counts"]
    provenance, data_dates = _provenance_view(eng)
    view = {
        "schema_version": VIEW_VERSION,
        "engine_schema_version": eng.get("schema_version"),
        "generated_at": eng.get("generated_at_utc"),
        "valuation_date": eng["statement"].get("position_date"),
        "masked": True,
        "illustrative": eng["engine"].get("client") == "fake",  # canned rows: the report says so on its cover
        "portfolio": {
            "total_brl": eng["statement"].get("sum_of_lines_brl"),
            "n_lines": eng["statement"].get("n_lines"),
            "n_identified": counts.get("identified"),
            "n_ambiguous": counts.get("ambiguous"),
            "n_unknown": counts.get("unknown"),
            "n_lines_read": eng["statement"].get("n_lines_read"),
            "n_positions_merged": eng["statement"].get("n_positions_merged"),
            "notes": eng["statement"].get("notes"),
        },
        "lines": lines,
        "fees": _fees_view(eng, names),
        "lookthrough": _lookthrough_view(eng, names),
        "indexer": _buckets(eng["indexer"], "classes", "indexer_class", "indexer"),
        "sector": _buckets(eng["sector"], "sectors", "sector", "sector"),
        "restatements": _restatements_view(eng, names),
        "risk_screens": _risk_view(eng),
        "sections": sections_view(eng, lines),
        "provenance": provenance,
        "data_dates": data_dates,
    }
    for key, builder in _OPTIONAL_SECTIONS:
        adapted = builder(eng)
        if adapted is not None:
            view[key] = adapted
    if "client_fit" in eng:
        view["client_fit"] = eng["client_fit"]
    view["gaps"] = report_gaps(eng, view)
    return view
