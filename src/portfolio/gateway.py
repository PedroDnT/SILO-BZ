"""Authenticated diagnosis reads. The engine image contains no SDK or SQL client."""

from __future__ import annotations

import base64
import json
import os
import time
from collections import deque
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx

from src.portfolio.client import Clock, SiloClient, ToolError
from src.portfolio.common import SiloUnavailable

BASE = "https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-api/v2"

# Operation, query aliases, body fields. The engine's SQL names lose only their
# p_ prefix unless an alias is listed. Test these against the published registry.
_ROUTES = {
    "portfolio_resolve": ("portfolio/resolve", {}, ("names", "cnpjs", "quotas", "quota_dates")),
    "portfolio_fees": ("portfolio/fees", {"month": "month"}, ("cnpjs",)),
    "portfolio_fee_peers": ("portfolio/fee-peers", {"as_of": "as_of"}, ("cnpjs",)),
    "portfolio_movement": ("portfolio/movement", {"month": "month"}, ("cnpjs",)),
    "portfolio_lookthrough": ("portfolio/lookthrough", {"month": "month", "max_depth": "max_depth"}, ("cnpjs",)),
    "portfolio_fund_terms": ("portfolio/fund-terms", {}, ("cnpjs",)),
    "portfolio_instruments": ("portfolio/instruments", {}, ("codes",)),
    "portfolio_equivalents": ("portfolio/equivalents", {"as_of": "as_of"}, ("classes",)),
    "portfolio_debenture_returns": ("portfolio/debenture-returns",
                                    {"end_month": "month", "max_monthly_drop_pct": "max_monthly_drop_pct"}, ("tickers",)),
    "short_interest": ("positioning/short-interest", {"ticker": "ticker"}, ()),
    "lookup": ("search/any", {"query": "q"}, ()),
    "quote_latest": ("prices/latest", {"ticker": "ticker"}, ()),
    "quote_history": ("prices/history", {"ticker": "ticker"}, ()),
    "trade_consolidated_history": ("prices/forward", {"ticker": "ticker"}, ()),
    "company_financials": ("statements/headline", {"id": "identifier", "as_of": "as_of"}, ()),
    "fidc_portfolio": ("fidc/portfolio", {"cnpj": "cnpj", "kind": "item"}, ()),
    "fund_nav": ("funds/nav", {"cnpj": "cnpj", "entity_type": "family"}, ()),
    "fund_restatements": ("events/restatements", {"cnpj": "cnpj"}, ()),
    "fund_restatement_diff": ("events/restatement-diff", {"cnpj": "cnpj"}, ()),
    "company_events": ("events/company", {"id": "identifier", "category": "category"}, ()),
    "macro_series": ("macro/series", {"series": "series"}, ()),
    "inflation": ("macro/inflation", {"series": "series"}, ()),
    "screen_dormant_funds": ("screens/dormant-funds", {
        "dormancy": "dormancy", "lookback_months": "lookback_months", "min_nav": "min_nav"}, ()),
    "screen_delinquency_drivers": ("screens/delinquency-drivers", {"driver": "driver"}, ()),
    **{f"screen_{name}": ("screens/" + name.replace("_", "-"), {}, ()) for name in (
        "zombie_growth", "captive_vehicles", "evergreen_aging", "restatements", "late_filers", "silent_filers")},
}
_SIGNED = {
    "portfolio_credit_returns": ("portfolio/credit-returns", {"codes", "end_month"}, {"series", "classes"}),
    "class_return_distribution": ("funds/class-return-distribution", {"classe_anbima", "fundo_cotas"}, {"month"}),
}
_WINDOWED = {"short_interest", "fund_nav", "quote_history", "trade_consolidated_history", "macro_series", "inflation",
             "company_financials", "company_events", "fidc_portfolio", "fund_restatements", "fund_restatement_diff"}


def _plan(tool: str, args: dict):
    if tool in _SIGNED:
        route, required, optional = _SIGNED[tool]
        if any(not key.startswith("p_") for key in args):
            raise ToolError(tool, "Unsupported argument for v2")
        body = {k[2:]: v for k, v in args.items() if v is not None}
        if not required <= body.keys() or not body.keys() <= required | optional:
            raise ToolError(tool, "Missing or unsupported fields")
        if "codes" in body:
            codes = body["codes"]
            if (not isinstance(codes, list) or not 1 <= len(codes) <= 70 or
                    any(not isinstance(body[k], list) or len(body[k]) != len(codes) for k in optional & body.keys())):
                raise ToolError(tool, "Misaligned portfolio inputs")
        return route, {}, body
    if tool not in _ROUTES:
        raise ToolError(tool, "No equivalent v2 operation for this calculation")
    path, aliases, lists = _ROUTES[tool]
    if tool in _WINDOWED:
        if not args.get("p_from"):
            raise ToolError(tool, "Explicit start required for v2")
        aliases = {**aliases, "from": "from", "to": "to"}
    query, body = {}, {}
    if tool == "short_interest":
        query["limit"] = 1  # descending by trade_date, only the latest sector is requested
    if path.startswith("prices/"):
        query["fields"] = "all"
    if tool == "quote_history":
        fields = args.pop("p_fields", None)
        if fields == ["close"]:
            query["adjust"] = "none"
        elif fields == ["close_total_return", "close_total_return_null_reason"]:
            query["adjust"] = "split"
        else:
            raise ToolError(tool, "Unsupported price projection")
    if tool == "fund_restatement_diff" and not (args.pop("p_fnet_id", None) and args.get("p_cnpj") and args.get("p_to")):
        raise ToolError(tool, "Missing restatement identity")
    for key, value in args.items():
        name = key.removeprefix("p_")
        if key == name or (name not in aliases and name not in lists):
            raise ToolError(tool, "Unsupported argument for v2")
        if name in lists:
            if not isinstance(value, list) or not value:
                raise ToolError(tool, "Expected a nonempty list")
            body[name] = value
        elif value is not None:
            query[aliases[name]] = value
    if lists and lists[0] not in body:
        raise ToolError(tool, "Missing portfolio input list")
    if tool == "portfolio_resolve" and any(len(v) != len(body["names"]) for v in body.values()):
        raise ToolError(tool, "Misaligned portfolio inputs")
    return path, query, body or None


def _user_token() -> str:
    """Reject accidental privileged or demo credentials. Verification belongs to the gateway."""
    token = os.environ.get("SILO_USER_JWT", "").strip()
    try:
        _, payload, signature = token.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, TypeError):
        raise SiloUnavailable() from None
    if (not isinstance(claims, dict) or claims.get("role") != "authenticated" or not claims.get("sub")
            or not signature or token == os.environ.get("DEMO_ACCESS_TOKEN")):
        raise SiloUnavailable()
    return token


class GatewayClient(SiloClient):
    kind = "v2"

    def __init__(self, *, transport: httpx.BaseTransport | None = None, clock: Clock | None = None):
        super().__init__(clock)
        self._token = _user_token()
        self._transport = transport
        self._tier = None
        self._revision = None
        self.blocked = False
        self._sent = deque()

    def _pace(self):
        # One diagnosis can span many pages. Respect the published per-minute
        # quota within this run. The gateway still enforces the shared quota.
        limit = 300 if self._tier == "pro" else 30
        now = time.monotonic()
        if len(self._sent) >= limit:
            wait = self._sent.popleft() + 60.1 - now
            if wait > 0:
                time.sleep(wait)
        self._sent.append(time.monotonic())

    def _request(self, tool: str, args: dict) -> list[dict]:
        if self.blocked:
            raise ToolError(tool, "Diagnosis stopped after gateway refusal")
        document_id = args.get("p_fnet_id")
        fields = args.get("p_fields")
        path, query, body = _plan(tool, args)
        entry = self.provenance[-1]
        entry.operation = path
        url = BASE + "/" + path
        target = url + ("?" + urlencode(query) if query else "")
        rows, seen = [], set()
        headers = {"Authorization": "Bearer " + self._token, "User-Agent": "silo-portfolio/v2"}
        with httpx.Client(transport=self._transport, timeout=120, follow_redirects=False) as client:
            for _ in range(100):
                self._pace()
                try:
                    response = client.request("POST" if body else "GET", target, json=body, headers=headers)
                except httpx.HTTPError:
                    raise ToolError(tool, "Gateway connection failed", network=True) from None
                entry.pages += 1
                if response.status_code != 200:
                    if response.status_code in (401, 402, 403, 429) or 300 <= response.status_code < 400:
                        self.blocked = True
                    # Never put a response body, cursor, or bearer into traces.
                    raise ToolError(tool, f"Gateway HTTP {response.status_code}", http_status=response.status_code)
                try:
                    data = response.json()
                    meta, page = data["meta"], data["data"]
                    tier = meta["tier"]
                    if (meta.get("endpoint", None if tool in _SIGNED else f"api.{tool}") != f"api.{tool}"
                            or tier not in ("signed_in", "pro") or self._tier not in (None, tier)
                            or not isinstance(page, list) or not all(isinstance(r, dict) for r in page)
                            or meta.get("partial", False) is not False or meta.get("tier_cap_reached", False) is not False):
                        raise ValueError
                    entry.tier = self._tier = tier
                    rows.extend(page)
                    nxt = data.get("next_page_url")
                    if nxt is None or (tool == "short_interest" and len(rows) == 1):
                        break
                    if not isinstance(nxt, str) or not nxt.startswith(url + "?cursor=") or "#" in nxt:
                        raise ValueError
                    params = parse_qsl(urlsplit(nxt).query, keep_blank_values=True, strict_parsing=True)
                    if len(params) != 1 or not params[0][1] or params[0][1] in seen:
                        raise ValueError
                    seen.add(params[0][1])
                    target = nxt
                except (ValueError, KeyError, TypeError, AttributeError):
                    self.blocked = True
                    raise ToolError(tool, "Incomplete or invalid v2 response") from None
            else:
                self.blocked = True
                raise ToolError(tool, "Gateway pagination limit reached")
        if tool == "short_interest":
            if any(not isinstance(r.get("trade_date"), str) or
                   not args["p_from"] <= r["trade_date"] <= args["p_to"] for r in rows):
                raise ToolError(tool, "Invalid sector observation date")
            return rows[:1]
        if tool == "fund_restatement_diff":
            if any("fnet_id" not in r or r.get("cnpj") != args["p_cnpj"] for r in rows):
                raise ToolError(tool, "Invalid restatement identity")
            matches = [r for r in rows if str(r["fnet_id"]) == str(document_id)]
            if any(not args["p_from"] <= str(r.get("delivered_at", ""))[:10] <= args["p_to"] for r in matches):
                raise ToolError(tool, "Invalid restatement delivery date")
            return matches
        if tool == "quote_history":
            for row in rows:
                revision = row.get("data_revision")
                if (not revision or self._revision not in (None, revision)
                        or not all(k in row for k in ("ticker", "trade_date", *fields))):
                    self.blocked = True
                    raise ToolError(tool, "Missing price fields or inconsistent revision")
                self._revision = revision
        return rows
