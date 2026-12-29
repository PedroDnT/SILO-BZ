"""Lossless translations that need more than the generated 1:1 RPC map."""

from __future__ import annotations

from typing import Any

import httpx

_FAMILIES = ("fi", "fidc", "fii", "fip", "fiagro")
_PRICE = {"quote_latest": "latest", "quote_history": "history",
          "trade_consolidated_history": "forward", "index_history": "index"}
_FOCUS = {
    "ExpectativasMercadoAnuais": "annual",
    "ExpectativaMercadoMensais": "monthly",
    "ExpectativasMercadoSelic": "selic",
    "ExpectativasMercadoInflacao12Meses": "inflation_12m",
}
_STATEMENTS = {
    "financials": "all", "company_financials": "headline",
    "income_statements": "income", "balance_sheets": "balance",
    "cash_flow_statements": "cashflow", "financial_statement_history": "versions",
}
_ADJUSTED = {"close_adj", "close_total_return", "close_total_return_null_reason"}


def _csv(items: Any) -> str | None:
    if not isinstance(items, (list, tuple)) or not items:
        return None
    if any(not isinstance(x, str) or not x.strip() or "," in x for x in items):
        return None
    return ",".join(items)


def operation(fn: str, params: dict) -> str | None:
    """Return a GET path only when every supplied argument can be represented."""
    args = params.copy()
    if fn == "coverage" and not args:
        return "/coverage/freshness"
    if fn in ("quote_latest", "curve"):
        query = {}
    else:
        if not args.get("p_from"):
            return None  # the gateway's calendar window differs from SQL
        query = {"from": args.pop("p_from")}
        if "p_to" in args:
            query["to"] = args.pop("p_to")

    if fn in _PRICE:
        path = "/prices/" + _PRICE[fn]
        key = "index" if fn == "index_history" else "ticker"
        identifier = args.pop("p_" + key, None)
        if not isinstance(identifier, str) or not identifier.strip():
            return None
        query[key] = identifier
        query["fields"] = "all"
        if fn in ("quote_latest", "quote_history") and "p_board" in args:
            query["board"] = args.pop("p_board")
        if fn == "quote_history":
            fields = args.pop("p_fields", ["close_adj"])
            if not _csv(fields) or "adjusted" in fields:
                return None
            requested = {f.strip().lower() for f in fields}
            query["adjust"] = "split" if _ADJUSTED.intersection(requested) else "none"
    elif fn in _STATEMENTS:
        path = "/statements/" + _STATEMENTS[fn]
        identifier = args.pop("p_id", None)
        if not isinstance(identifier, str) or not identifier.strip():
            return None
        query["identifier"] = identifier
        scope = args.pop("p_scope", "con")
        if scope not in ("con", "ind"):
            return None
        query["scope"] = "individual" if scope == "ind" else "consolidated"
        if fn == "financial_statement_history":
            statement = args.pop("p_statement", None)
            if statement not in ("DRE", "BPA", "BPP", "DFC_MD", "DFC_MI", "DMPL", "DRA", "DVA"):
                return None
            query["statement"] = statement
        elif "p_as_of" in args:
            query["as_of"] = args.pop("p_as_of")
        if fn != "company_financials" and "p_doc_type" in args:
            doc = args.pop("p_doc_type")
            if doc not in ("itr", "dfp"):
                return None
            query["period"] = "annual" if doc == "dfp" else "quarterly"
    elif fn in ("company_governance", "bank_financials"):
        identifier = args.pop("p_id", None)
        if not isinstance(identifier, str) or not identifier.strip():
            return None
        query["identifier"] = identifier
        if fn == "company_governance":
            path = "/statements/governance"
            section = args.pop("p_section", None)
            if section not in ("shareholders", "pay", "related_party", "board"):
                return None
            query["section"] = section
        else:
            path = "/statements/bank"
            report = args.pop("p_report", None)  # omitted means every report in SQL
            if report not in tuple(map(str, range(1, 17))):
                return None
            query["report"] = report
    elif fn in ("curve", "curve_history"):
        curve = args.pop("p_curve", "PRE" if fn == "curve" else None)
        if curve not in ("PRE", "DOC", "DPL"):
            return None
        query["curve"] = curve
        if fn == "curve":
            path = "/curves/snapshot"
            if "p_trade_date" in args:
                query["date"] = args.pop("p_trade_date")
        else:
            path = "/curves/history"
            tenor = args.pop("p_tenor_days", None)
            if type(tenor) is not int or tenor < 1:
                return None
            query["tenor"] = tenor
    elif fn == "focus_expectations":
        # p_endpoint is mandatory but the generated route rejects enum values.
        # Never let a missing horizon turn into the current calendar year.
        endpoint = args.pop("p_endpoint", None)
        horizon = args.pop("p_horizon", None)
        if not isinstance(endpoint, str) or endpoint not in _FOCUS:
            return None
        if not isinstance(horizon, str) or not horizon.strip():
            return None
        path = "/macro/expectations"
        query.update(family=_FOCUS[endpoint], horizon=horizon)
        if "p_indicator" in args:
            query["indicator"] = args.pop("p_indicator")
    elif fn == "fund_restatements":
        # SQL uppercases the type. V2 uses lowercase and drops "all", which
        # would silently broaden the query. Only translate the shared types.
        family = args.pop("p_tipo_fundo", None)
        if not isinstance(family, str) or family.upper() not in ("FII", "FIDC", "ETF"):
            return None
        path = "/events/restatements"
        query["family"] = family.lower()
        if "p_cnpj" in args:
            query["cnpj"] = args.pop("p_cnpj")
    elif fn == "inflation_items":
        # The item filter forces p_level=NULL on v2. Only the default
        # group-level query without an item preserves the SQL filter.
        level = args.pop("p_level", 1)
        if type(level) is not int or level != 1 or "p_item" in args:
            return None
        path = "/macro/inflation-items"
    elif fn == "panel":
        path = "/panel/panel"
        ids = _csv(args.pop("p_ids", None))
        freq = args.pop("p_freq", "month")
        if not ids or freq not in ("day", "month"):
            return None
        query.update(identifiers=ids, freq=freq)
        metrics = args.pop("p_metrics", [])
        if metrics != []:
            names = _csv(metrics)
            if not names or "auto" in metrics:
                return None
            query["metric"] = names
        if "p_entity_type" in args:
            family = args.pop("p_entity_type")
            if family not in _FAMILIES:
                return None
            query["family"] = family
    elif fn == "fund_nav":
        path = "/funds/nav"
        family = args.pop("p_entity_type", None)
        cnpj = args.pop("p_cnpj", None)
        if family not in _FAMILIES or not cnpj:
            return None
        query.update(cnpj=cnpj, family=family)
    else:
        return None
    if args:
        return None
    return path + "?" + str(httpx.QueryParams(query))


def restore(fn: str, params: dict, rows: list[dict]) -> list[dict]:
    """Reconstruct the public Python shape without filling missing fields."""
    if fn == "coverage":
        if any("data_through" not in r or "as_of" in r for r in rows):
            raise ValueError("unexpected coverage/freshness columns")
        return [{("as_of" if k == "data_through" else k): v for k, v in r.items()} for r in rows]
    if fn == "quote_history":
        fields = {"ticker", "trade_date"} | {f.strip().lower() for f in params.get("p_fields", ["close_adj"])}
        if "adjusted" in fields or any(not fields.issubset(r) for r in rows):
            raise ValueError("unexpected prices/history projection")
        return [{k: v for k, v in r.items() if k in fields} for r in rows]
    if fn in _PRICE:
        return [{k: v for k, v in r.items() if k != "adjusted"} for r in rows]
    return rows
