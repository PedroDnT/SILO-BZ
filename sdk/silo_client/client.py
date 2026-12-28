"""SILO read client. Canonical reads use the v2 gateway. Only signed-in
callers can use the compatibility path for unmapped functions and views.
"""

from __future__ import annotations

import json
import math
import os
import warnings
from datetime import date, datetime
from decimal import Decimal
from importlib import resources
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

import httpx

from . import adapters
from .fidc_subordination import (
    FidcRowCapExceededError,
    FidcSubordinationRequest,
    FidcSubordinationResponse,
    build_fidc_subordination_response,
)

Datish = Union[str, date, None]


#: PostgREST's `db-max-rows`. It is a SERVER-WIDE setting, identical for every
#: caller and every tier — signing in raises ids, page sizes and the statement
#: timeout, never this. A response of exactly this many rows is therefore
#: indistinguishable from a truncated one unless the server tells us the total.
SERVER_ROW_CAP = 1000

#: The public SILO project and its publishable key. The key is public by design
#: (it names the project, not the caller: the user JWT does that) and is printed
#: in the docs, so it ships as the default. `url=`/`key=` or SILO_URL /
#: SILO_ANON_KEY override both, which is also how a rotated key is picked up
#: without a release.
DEFAULT_URL = "https://zcjbtpxuhdekpwcxmepn.supabase.co"
DEFAULT_ANON_KEY = "sb_publishable__yfFQsykAglrvc9GS6_PYw_B24ex437"

#: The catalog version this client was written against (serve/catalog.py
#: CATALOG_VERSION). The server's catalog() carries its own; when the two
#: differ the client warns once — a newer server has endpoints, metrics or
#: limits this client does not know, an older one lacks some this client
#: wraps. Neither is an error, both are worth knowing before a long run.
KNOWN_CATALOG_VERSION = 103  # BLC_5 bank_credit leaves in portfolio_lookthrough (#1523).

#: How many times prices() / quote_history_all() restart a retrieval whose
#: pages came back with different data revisions before giving up.
REVISION_RETRIES = 3


class SiloCatalogDrift(UserWarning):
    """The server's catalog version is not the one this client was built for."""


class SiloError(RuntimeError):
    """An API-level failure. Carries the HTTP status and the server's body —
    the server's error text (e.g. option_chain's required-prefix message) is
    the useful part, so it is never swallowed."""

    def __init__(self, status: int, body: str, url: str):
        self.status = status
        self.body = body
        self.url = url
        super().__init__(f"HTTP {status} from {url}: {body[:500]}")


class SiloTruncated(SiloError):
    """The server returned fewer rows than exist, and said so.

    THIS IS THE DEFECT THE SDK EXISTS TO PREVENT. PostgREST caps every response
    at `db-max-rows` (1000) and answers HTTP 200 with the first page, oldest
    first. A caller asking for six years of daily quotes gets three and a half
    years and no indication of it — the series just appears to end.

    This is raised where the SDK cannot stitch the rest for you: a VIEW read
    without an explicit `limit`/`offset`. Range paging genuinely does not work
    on RPC, but that is not the same as RPC being unpageable — panel,
    quote_history and fund_nav take the server's own `p_after` cursor, which
    `iter_panel` / `iter_quote_history` / `iter_fund_nav` walk, and those
    functions now REFUSE an over-page window (22023, `SiloOverCap`) instead of
    truncating it. Use `view_all`/`iter_view` for views. Raising is the honest
    answer only where no cursor exists.
    """

    def __init__(self, returned: int, total: Optional[int], url: str,
                 rows: Optional[List[Dict[str, Any]]] = None,
                 why: Optional[str] = None):
        self.returned = returned
        self.total = total
        #: The partial page the server did send. Inspectable — to see where the
        #: cut fell, or which ids made it — and never to be treated as the
        #: series: it is the oldest `returned` rows of `total`, nothing more.
        self.rows: List[Dict[str, Any]] = rows if rows is not None else []
        of = f"of {total:,}" if total is not None else "of an unknown total"
        super().__init__(
            206,
            f"the server returned {returned:,} rows {of} and "
            f"{why or f'stopped at its {SERVER_ROW_CAP}-row cap'}. Narrow the window (start/end), ask for "
            f"fewer ids, or request one metric at a time. On a view, page it "
            f"with view_all()/iter_view() instead (they need an `order`); "
            f"panel, quote_history and fund_nav page with "
            f"iter_panel()/iter_quote_history()/iter_fund_nav(). The partial "
            f"rows are on .rows, for inspection, not for use.",
            url,
        )


class SiloOverCap(SiloError):
    """The server REFUSED a function call whose result would exceed the
    1000-row page (SQLSTATE 22023) rather than trim it. Not a bug: page it or
    narrow the window, ids or metrics.

    Three functions page: panel (`iter_panel`/`panel_all`), quote_history
    (`iter_quote_history`/`quote_history_all`) and fund_nav
    (`iter_fund_nav`/`fund_nav_all`, which need an `entity_type`). The rest —
    option_history, termo_history, financials, company_financials,
    anbima_classes, inflation, inflation_items, fidc_cedentes, fidc_sacados,
    fidc_portfolio, fidc_tranches, fidc_aging, fund_investors, fund_performance, fund_scorecard, fund_holdings,
    fund_debentures, fund_documents, fund_restatements,
    fund_restatement_diff, company_events, macro_series, ptax,
    future_curve, future_series, curve, curve_history and the
    screen_* functions — have no cursor: narrow the window instead (the fidc
    concentration trio, fund_holdings and fund_debentures also take an
    explicit `limit` for the newest N rows).

    Since catalog v34 the server says WHY and HOW itself: its fix for the
    function that refused is on `.server_hint` (PostgREST's `hint`), and
    `.hint` leads with it."""

    def __init__(self, body: str, url: str) -> None:
        super().__init__(400, body, url)
        self.server_hint: Optional[str] = None
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            # An API v2 error object: PostgREST's hint is kept in innererror.
            parsed = parsed["error"].get("innererror") or {}
        if isinstance(parsed, dict) and isinstance(parsed.get("hint"), str):
            self.server_hint = parsed["hint"]
        sdk_hint = (
            "the result is larger than one 1000-row page; page it with "
            "p_after via iter_panel()/iter_quote_history()/iter_fund_nav(), "
            "or narrow the request"
        )
        self.hint = f"{self.server_hint} ({sdk_hint})" if self.server_hint else sdk_hint


class SiloRevisionChanged(SiloError):
    """The data changed while a multi-page retrieval was running.

    Every quote_history page carries `data_revision`. Adjusted levels are
    anchored to the latest session, so a load that lands between two pages can
    move every earlier close_adj: combining the pages would splice two
    different adjustment bases into one series. prices() and
    quote_history_all() restart on it (REVISION_RETRIES times); this is raised
    when the revisions still disagree, or from iter_quote_history, which has
    already yielded rows and cannot restart.
    """

    def __init__(self, revisions: Sequence[Any], url: str) -> None:
        self.revisions = list(revisions)
        super().__init__(
            409,
            f"the data changed during the retrieval (data_revision "
            f"{', '.join(str(r) for r in self.revisions)}); pages from different "
            f"revisions are never combined. Retry the call.",
            url,
        )


class SiloRefusals(SiloError):
    """One or more tickers of a multi-ticker retrieval were refused.

    prices() walks every ticker before raising, so a long run reports every
    refusal at once instead of stopping at the first. `.errors` maps each
    refused ticker to its SiloError (the server's message and `reason=`
    detail). No partial result is returned: a panel missing tickers silently
    is the failure this client exists to prevent.
    """

    def __init__(self, errors: Dict[str, SiloError], url: str) -> None:
        self.errors = dict(errors)
        lines = "; ".join(f"{t}: {e.body[:300]}" for t, e in self.errors.items())
        super().__init__(400, f"{len(self.errors)} ticker(s) refused: {lines}", url)


class SiloTimeout(SiloError):
    """SQLSTATE 57014 — the query ran out of the server's time budget.

    The budget is per-role (3s anonymous, 8s signed in) and the caller cannot
    raise it, so the message names what they CAN change.
    """

    def __init__(self, body: str, url: str):
        super().__init__(
            504,
            "the query exceeded the server's time budget. Narrow the window, "
            "ask for fewer ids, or request fewer metrics per call. Signing in "
            f"raises the budget from 3s to 8s. Server said: {body[:200]}",
            url,
        )


_CONTRACT: Optional[Dict[str, Dict[str, List[str]]]] = None


def _contract() -> Dict[str, Dict[str, List[str]]]:
    """{function: {"params": [...], "required": [...]}} from the bundled
    contract.json (scripts/gen_sdk_contract.py, from openapi.json). Read once,
    offline: validating a call never needs the network."""
    global _CONTRACT
    if _CONTRACT is None:
        source = resources.files(__package__).joinpath("contract.json")
        text = source.read_text(encoding="utf-8")
        _CONTRACT = json.loads(text)["rpc"]
    return _CONTRACT


_V2_ROUTES: Optional[Dict[str, Dict[str, Any]]] = None


def _v2_routes() -> Dict[str, Dict[str, Any]]:
    """{function: v2 route} from the bundled contract.json's `v2` block
    (scripts/gen_sdk_contract.py, from the gateway's registry)."""
    global _V2_ROUTES
    if _V2_ROUTES is None:
        source = resources.files(__package__).joinpath("contract.json")
        _V2_ROUTES = json.loads(source.read_text(encoding="utf-8")).get("v2", {})
    return _V2_ROUTES


def _v2_value(v: Any) -> Any:
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [_v2_value(x) for x in v]
    return v


def _v2_query_text(v: Any) -> Any:
    """A float as a fixed-point decimal with every digit of its repr: the v2
    query parser reads only fixed-point decimals, and str(1e-07) is '1e-07'
    (#1416). Never rounded. Anything else is returned as it is."""
    if isinstance(v, float):
        return format(Decimal(repr(v)), "f")
    return v


def _non_finite(v: Any) -> bool:
    if isinstance(v, list):
        return any(_non_finite(x) for x in v)
    return isinstance(v, float) and not math.isfinite(v)


def _v2_plan(fn: str, sent: Dict[str, Any],
             signed_in: bool = False) -> Optional[Tuple[str, str, Optional[Dict[str, Any]], bool]]:
    """(method, path with query, body, single) for a call v2 answers as the
    function would; None when it must stay on /rest/v1.

    A call moves only when every argument it sends has a v2 parameter, every
    argument the gateway would otherwise fill with its own default is sent,
    and it sends no enum argument: the gateway maps, aliases or drops enum
    labels, so the function would not see the value the caller sent (owner
    decision 2026-12-11, #1398). The path is relative to the gateway's /v2
    base."""
    route = _v2_routes().get(fn)
    if route is None:
        return None
    if route.get("signed_in") and not signed_in:
        return None  # portfolio and screens refuse the anonymous tier on v2
    args = route["args"]
    if any(k not in args for k in sent) or any(k not in sent for k in route["needs"]):
        return None
    if any(args[k].get("enum") for k in sent):
        return None  # an enum argument: v2 reads the label its own way, so v1 answers it
    empty = route.get("empty")
    blank = sent.get(empty["arg"]) if empty else None
    if isinstance(blank, str):
        blank = blank.strip()
    if empty and (empty["arg"] not in sent or blank in (empty["value"], "", [])):
        return None  # v2 answers an empty id with a listing, not the function's answer
    query: Dict[str, Any] = dict(route.get("query") or {})
    body: Dict[str, Any] = {}
    for k, v in sent.items():
        spec = args[k]
        v = _v2_value(v)
        if _non_finite(v):
            return None  # nan or inf has no v2 spelling; v1 answers it as it always did
        if "dropped" in spec and (v == spec["dropped"] or (isinstance(v, list) and spec["dropped"] in v)):
            return None  # the gateway drops this value, the function would get (or refuse) it
        if spec["in"] == "body":
            body[spec["name"]] = v
        elif isinstance(v, list) and not v:
            # v2 refuses an empty list and reads a missing one as its default,
            # which is not what an explicit empty list asks the function for.
            return None
        else:
            v = [_v2_query_text(x) for x in v] if isinstance(v, list) else _v2_query_text(v)
            query[spec["name"]] = ",".join(map(str, v)) if isinstance(v, list) else v
    path = route["path"] + ("?" + str(httpx.QueryParams(query)) if query else "")
    return route["method"], path, (body if route["method"] == "POST" else None), bool(route.get("single"))


def _origin(url: str) -> Tuple[str, str, int, str]:
    u = httpx.URL(url)
    port = u.port or (443 if u.scheme == "https" else 80)
    return u.scheme, u.host, port, u.path.rstrip("/")


def _is_canonical(base: str) -> bool:
    """True when `base` is DEFAULT_URL: same scheme, host and port, no path."""
    try:
        return _origin(base) == _origin(DEFAULT_URL)
    except (httpx.InvalidURL, ValueError, TypeError):
        return False


def _iso(d: Datish) -> Optional[str]:
    if d is None:
        return None
    return d.isoformat() if isinstance(d, date) else str(d)


#: What `panel(ids=..., metrics=...)` accepts: one id/metric as a bare string,
#: or any sequence of them.
Listish = Union[str, Sequence[str], None]


def _as_list(v: Listish) -> List[str]:
    """One string or a sequence of them → a list of strings.

    A bare `str` IS a `Sequence[str]`, so `list("PETR4")` is
    `['P','E','T','R','4']` — five ids that do not exist. The server answers
    that with an empty panel and no error, which reads as "no data for PETR4"
    rather than "you were asked for the wrong thing". That is the silent-wrong-
    answer class this client exists to make impossible, so the single-element
    case is spelled out rather than left to sequence semantics.
    """
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    return [str(x) for x in v]


class SiloClient:
    """Thin client for the Silo read API.

    Args:
        url:  Supabase project base (https://<ref>.supabase.co). Defaults to
              the SILO_URL environment variable, then DEFAULT_URL.
        key:  publishable (anon) key. Defaults to SILO_ANON_KEY, then
              DEFAULT_ANON_KEY. It names the project, not the caller; pass
              `token=` (or SILO_TOKEN) to be signed in.
        transport: optional httpx transport (tests inject a MockTransport).
    """

    def __init__(
        self,
        url: Optional[str] = None,
        key: Optional[str] = None,
        token: Optional[str] = None,
        timeout: float = 30.0,
        retries: int = 2,
        transport: Optional[httpx.BaseTransport] = None,
        *, allow_legacy: bool = False,
    ) -> None:
        base = (url or os.environ.get("SILO_URL") or DEFAULT_URL).rstrip("/")
        self._key = key or os.environ.get("SILO_ANON_KEY") or DEFAULT_ANON_KEY
        self._token = (token or os.environ.get("SILO_TOKEN") or "").strip() or None
        self._rest = f"{base}/rest/v1"

        headers = {
            "apikey": self._key,
            "Accept": "application/json",
            # Ask the server for the true row count so a capped response can be
            # told apart from a complete one. Without it a 1000-row answer and a
            # 1,000,000-row answer look identical.
            "Prefer": "count=exact",
        }
        if self._token:
            # The publishable key identifies the PROJECT; the bearer token
            # identifies the CALLER. Sending it moves the request from the anon
            # role to authenticated, which raises the panel id ceiling from 3 to
            # 50, search_funds from 25 to 200, option_chain from 200 to 1000 and
            # the statement timeout from 3s to 8s. It does NOT raise the
            # server-wide 1000-row cap.
            headers["Authorization"] = f"Bearer {self._token}"

        if transport is None and retries:
            # Connection-level retries only. A retried POST is safe here because
            # every endpoint is read-only; httpx retries connect failures, never
            # a response the server already sent.
            transport = httpx.HTTPTransport(retries=retries)

        self._http = httpx.Client(timeout=timeout, transport=transport, headers=headers)
        self._catalog: Optional[Dict[str, Any]] = None
        from .v2 import V2Client
        #: The API v2 gateway. rpc() and the named methods go through it for
        #: every call an operation answers unchanged (contract.json `v2`, #1398).
        self._v2_base = f"{base}/functions/v1/silo-api/v2"
        #: rpc() routes to v2 only on the canonical project host (owner decision
        #: 2026-12-11, #1398). Behind a custom host or reverse proxy the gateway's
        #: next_page_url names its own backend host, which the origin check in
        #: _rpc_v2 refuses, so every call there stays on /rest/v1.
        self._v2_routing = _is_canonical(base)
        self._allow_legacy = allow_legacy is True
        self.v2 = V2Client(self._http, self._v2_base)

    @property
    def tier(self) -> str:
        """'authenticated' when a caller token is set, else 'anon'.

        Mirrors api.caller_tier() so client code can size its own requests
        instead of discovering a ceiling by hitting it.
        """
        return "authenticated" if self._token else "anon"

    # -- plumbing -----------------------------------------------------------

    @staticmethod
    def _total_from_content_range(value: Optional[str]) -> Optional[int]:
        """Parse PostgREST's `Content-Range: 0-999/12345` -> 12345.

        The total is `*` when the server was not asked to count, and the header
        is absent entirely on some responses; both mean "unknown", not "none".
        """
        if not value or "/" not in value:
            return None
        total = value.rsplit("/", 1)[1].strip()
        return int(total) if total.isdigit() else None

    def _check(self, r: httpx.Response, url: str,
               page: bool = False) -> Tuple[Any, Optional[int]]:
        """Turn a response into (rows, total), or into the most useful exception.

        Truncation is checked BEFORE the rows are handed back, because a
        truncated series is not a smaller answer — it is a wrong one, and it
        looks exactly like a company that stopped trading.

        `page=True` is the one exception, and it is a narrow one: the caller
        asked a VIEW for an explicit limit/offset, so a total larger than the
        page is the paging contract working, not the cap firing. RPC calls
        never pass it — Range paging does not work there, so on a function a
        short answer is always a wrong one.
        """
        if r.status_code >= 400:
            body = r.text
            # PostgREST surfaces the SQLSTATE in the body; 57014 is the
            # statement timeout and needs its own advice, not a generic 500.
            if "57014" in body or "canceling statement due to statement timeout" in body:
                raise SiloTimeout(body, url)
            if "22023" in body and "more than 1000 rows" in body:
                raise SiloOverCap(body, url)
            raise SiloError(r.status_code, body, url)

        payload = r.json()
        total = None
        if isinstance(payload, list):
            total = self._total_from_content_range(r.headers.get("Content-Range"))
            n = len(payload)
            if not page:
                if total is not None and total > n:
                    raise SiloTruncated(n, total, url, rows=payload)
                if total is None and n >= SERVER_ROW_CAP:
                    # No count came back and we are sitting exactly on the cap.
                    # Cannot prove completeness, so do not imply it.
                    raise SiloTruncated(n, None, url, rows=payload)
        return payload, total

    def _compat_headers(self, name: str) -> Dict[str, str]:
        if not self._v2_routing:
            return {}
        if not self._token or self._token.startswith(("silo_int_", "sb_")):
            raise SiloError(401, f"{name}: no equivalent anonymous v2 request. "
                            "Use an explicit v2 operation or sign in with SILO_TOKEN.", self._v2_base)
        if not self._allow_legacy:
            raise SiloError(400, f"{name}: no exact v2 operation for these arguments. "
                            "Provide a bounded v2 request or explicitly enable allow_legacy.", self._v2_base)
        return {"Accept-Profile": "api", "Content-Profile": "api"}

    def _get(self, resource: str, params: Dict[str, Any],
             page: bool = False) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        url = f"{self._rest}/{resource}"
        r = self._http.get(url, headers=self._compat_headers(resource), params={k: v for k, v in params.items() if v is not None})
        return self._check(r, url, page=page)

    def _rpc(self, fn: str, body: Dict[str, Any], page: bool = False) -> Any:
        sent = {k: v for k, v in body.items() if v is not None}
        if self._v2_routing:
            from .signed_reads import READS
            if fn == "rate_hit":
                raise SiloError(403, "Rate accounting is internal to the gateway.", self._v2_base)
            if fn == "my_tier":
                # Reuse the verified tier on a normal, rate-accounted call.
                tier = self.v2.get("coverage/catalog").meta.get("tier")
                if tier not in ("anonymous", "signed_in", "pro"):
                    raise SiloError(502, "Missing gateway tier", self._v2_base)
                return tier
            if fn in READS:
                if not self._token or self._token.startswith(("silo_int_", "sb_")):
                    raise SiloError(401, f"{fn} requires a user SILO_TOKEN", self._v2_base)
                route, fields = READS[fn]
                payload = {k.removeprefix("p_"): _v2_value(v) for k, v in sent.items()}
                if not payload.keys() <= fields.keys():
                    raise ValueError(f"Unsupported field for {fn}")
                return self._rpc_v2("POST", self._v2_base + "/" + route, payload, False, expected=fn)
        plan = _v2_plan(fn, sent, signed_in=bool(self._token)) if self._v2_routing else None
        if plan is not None:
            method, path, v2_body, single = plan
            return self._rpc_v2(method, self._v2_base + path, v2_body, single)
        path = adapters.operation(fn, sent) if self._v2_routing else None
        if path:
            rows = self._rpc_v2("GET", self._v2_base + path, None, False)
            if fn == "quote_history":
                if any(not isinstance(row.get("data_revision"), str) or not row["data_revision"] for row in rows):
                    raise SiloError(502, "missing price revision", self._v2_base + path)
                revisions = {row["data_revision"] for row in rows}
                if len(revisions) > 1:
                    raise SiloRevisionChanged(sorted(map(str, revisions)), self._v2_base + path)
            return adapters.restore(fn, sent, rows)
        url = f"{self._rest}/rpc/{fn}"
        r = self._http.post(url, json=sent, headers=self._compat_headers(fn))
        rows, _ = self._check(r, url, page=page)
        return rows

    def _rpc_v2(self, method: str, url: str, body: Optional[Dict[str, Any]], single: bool,
                *, expected: Optional[str] = None) -> Any:
        """One function call through the API v2 gateway, every page of it.

        The answer is the function's rows as the gateway passes them through.
        A result the gateway stopped short of (meta.tier_cap_reached,
        meta.partial) raises SiloTruncated with the rows it did send."""
        rows: List[Dict[str, Any]] = []
        next_url: Optional[str] = url
        first = _origin(url)
        seen = set()
        tier = None
        while next_url:
            if _origin(next_url) != first:
                raise SiloError(502, "next_page_url left the operation", url)
            if next_url in seen:
                raise SiloError(502, "next_page_url repeated", url)
            seen.add(next_url)
            r = self._http.request(method, next_url, json=body, follow_redirects=False)
            payload = self._check_v2(r, next_url)
            meta = payload["meta"]
            if expected and (meta.get("endpoint") != "api." + expected or len(seen) > 100):
                raise SiloError(502, "Unexpected operation or excessive pages", url)
            if tier is not None and tier != meta["tier"]:
                raise SiloError(502, "tier changed during pagination", url)
            tier = meta["tier"]
            if tier == "anonymous" and (method == "POST" or first[3].startswith(
                    httpx.URL(self._v2_base).path + "/screens/")):
                raise SiloError(403, "operation requires a signed-in tier", url)
            rows.extend(payload["data"])
            if meta.get("tier_cap_reached") or meta.get("partial"):
                why = ("stopped at this tier's rows-per-call cap (meta.tier_cap_reached; "
                       "signing in raises it)" if meta.get("tier_cap_reached")
                       else "marked the answer partial (meta.partial)")
                raise SiloTruncated(len(rows), None, url, rows=rows, why=why)
            next_url = payload.get("next_page_url")
        if single and len(rows) > 1:
            raise SiloError(502, "multiple rows for a single object", url)
        if single:
            return rows[0] if rows else None
        return rows

    @staticmethod
    def _check_v2(r: httpx.Response, url: str) -> Dict[str, Any]:
        """The v2 envelope, or the exception its error object names."""
        if r.status_code != 200:
            body = r.text
            try:
                parsed = r.json()
            except ValueError:
                parsed = None
            err = parsed.get("error") if isinstance(parsed, dict) else None
            code = err.get("code") if isinstance(err, dict) else None
            if code == "timeout":
                raise SiloTimeout(body, url)
            if code == "over_limit":
                raise SiloOverCap(body, url)
            raise SiloError(r.status_code, body, url)
        try:
            payload = r.json()
        except ValueError as exc:
            raise SiloError(502, "invalid v2 JSON", url) from exc
        if (not isinstance(payload, dict) or not isinstance(payload.get("data"), list)
                or not isinstance(payload.get("meta"), dict)
                or payload["meta"].get("tier") not in ("anonymous", "signed_in", "pro")
                or not all(isinstance(row, dict) for row in payload["data"])
                or any(type(payload["meta"].get(flag, False)) is not bool
                       for flag in ("partial", "tier_cap_reached"))):
            raise SiloError(r.status_code, f"not an API v2 envelope: {r.text[:200]}", url)
        nxt = payload.get("next_page_url")
        if nxt is not None:
            if not isinstance(nxt, str) or not nxt:
                raise SiloError(502, "invalid next_page_url", url)
            parsed = httpx.URL(nxt)
            if (parsed.userinfo or parsed.fragment or list(parsed.params) != ["cursor"]
                    or not parsed.params["cursor"] or len(parsed.params.multi_items()) != 1):
                raise SiloError(502, "invalid next_page_url cursor", url)
        return payload

    def rpc(self, name: str, /, **params: Any) -> Any:
        """Call any published function by name, checked against the contract.

            silo.rpc("termo_history", p_codneg="PETRT100", p_from="2026-01-02")
            silo.rpc("portfolio_fees", p_cnpjs=["05754060000113"])

        Every endpoint is reachable this way, including the ones with no named
        method; the named methods below are this call with friendlier
        arguments. `name` and every parameter name are checked, before any
        request is sent, against `contract.json`, which ships in this package
        and is generated from the repository's `openapi.json` (the SQL's own
        signatures): an unknown function, an unknown parameter or a required
        one left out raises ValueError naming what the function declares.
        PostgREST resolves a call by argument NAMES, so the same typo sent to
        the server would come back as a 404 against a function that exists.

        Parameters are the SQL names (`p_ticker`, `p_from`, ...). A `date`
        becomes its ISO string; a None is left out, so the server's default
        applies. The answer is returned as the server sends it, under the same
        rules as every method here (SiloOverCap, SiloTruncated, SiloTimeout).
        What each function returns, and every row cap and tier ceiling, is in
        `catalog()` / `limits()` and `openapi.json`.
        """
        spec = _contract().get(name)
        if spec is None:
            raise ValueError(
                f"{name!r} is not a function this client's contract lists. The "
                "server's are catalog()['postgrest']; one newer than this "
                "silo-client needs an upgrade"
            )
        unknown = sorted(set(params) - set(spec["params"]))
        if unknown:
            raise ValueError(
                f"api.{name} declares no parameter {', '.join(unknown)}; it takes "
                f"{', '.join(spec['params']) or 'none'}"
            )
        missing = [p for p in spec["required"] if p not in params]
        if missing:
            raise ValueError(f"api.{name} requires {', '.join(missing)}")
        return self._rpc(name, {
            k: v.isoformat() if isinstance(v, date) else v for k, v in params.items()
        })

    # -- discovery ----------------------------------------------------------

    def catalog(self, refresh: bool = False) -> Dict[str, Any]:
        """The metric map + constraints + limits. Cached; the server tells you the rules.

        Warns (`SiloCatalogDrift`) when the server's catalog version is not
        the one this client was written against. Not an error: an agent that
        reads `limits` and `metrics` off the payload keeps working either
        way — the warning is for the wrappers, which are only as current as
        the catalog they were written from.
        """
        if self._catalog is None or refresh:
            self._catalog = self.rpc("catalog")
            served = self._catalog.get("version")
            if served != KNOWN_CATALOG_VERSION:
                relation = "newer" if isinstance(served, int) and served > KNOWN_CATALOG_VERSION else "older"
                advice = (
                    "the server may publish endpoints, metrics or limits this "
                    "client does not wrap — read catalog() directly, or upgrade "
                    "silo-client"
                    if relation == "newer" else
                    "some wrappers here may call functions that server does "
                    "not have yet"
                )
                warnings.warn(
                    f"the server's catalog is version {served!r}, {relation} than the "
                    f"{KNOWN_CATALOG_VERSION} this client was written against: {advice}.",
                    SiloCatalogDrift, stacklevel=2,
                )
        return self._catalog

    def metrics(self) -> List[str]:
        return sorted(self.catalog()["metrics"].keys())

    def limits(self) -> Dict[str, Any]:
        """Every ceiling as numbers, from the catalog's `limits` block:
        `rows_per_response` (the server-wide 1000 and how to detect it),
        `page` (the page size, which functions page with `p_after` and which
        only refuse, and what the 22023 means) and `tiers` (panel ids,
        search_funds/option_chain/option_exercises rows, statement timeout).

        There is no `sql_sentinel` block: the cap+1 sentinels were removed in
        catalog v24/v26 because PostgREST cut every response at 1000 rows long
        before either was reached, so nobody could ever observe one. Functions
        raise 22023 instead. Empty on a server older than catalog v19, which
        had the same numbers only as prose."""
        return self.catalog().get("limits") or {}

    def coverage(self) -> List[Dict[str, Any]]:
        """Per-dataset freshness and honesty.

        `as_of` is the newest period that has landed AND has actually elapsed;
        `complete_through` is the newest period classified COMPLETE, which is
        what default windows serve; `newest_period` is the newest period KEY
        present, which can sit in the FUTURE when a family files forward-dated
        (FIP is keyed 31-December) — never read it as freshness; `landed_at` is
        when ingest last SUCCEEDED for that source, so a later failed run never
        advances it. `landed_git_sha` is the commit of that same run — which
        code produced the newest data — None when the run recorded none
        (before catalog v34, or run outside GitHub Actions); it is never
        borrowed from an older run. `notes` carries a caveat the dates cannot
        (the `funds_fidc` row: delinquency is on every row from 2020-11), null on rows with
        none.
        """
        return self.rpc("coverage")

    def metric_coverage(self) -> List[Dict[str, Any]]:
        """Which (family, metric) pairs are ACTUALLY filed, and over what span.

        `first_period` / `last_period` are the oldest and newest periods
        carrying a non-null value; `filed_rows` / `total_rows` say how dense it
        is. A pair ABSENT from this list is one the family never files — not
        one whose data is late. Use it instead of inferring from nulls in a
        series, which is how a format change gets read as a credit event.
        """
        return self.rpc("metric_coverage")

    def lookup(self, query: str) -> List[Dict[str, Any]]:
        """Resolve ticker/ISIN/CNPJ/name. Company rows carry a `tickers` array
        from CVM's published FCA map — never a name match."""
        return self.rpc("lookup", p_query=query)

    # -- series -------------------------------------------------------------

    def quote_history(
        self, ticker: str, start: Datish = None, end: Datish = None,
        board: Optional[str] = None, fields: Listish = None,
    ) -> List[Dict[str, Any]]:
        """One page of one ticker's daily series (refuses over 1000 rows).

        `fields=None` returns ticker, trade_date and close_adj (split-,
        grouping- and bonus-adjusted, shares and units only); name fields for
        anything else, e.g. `fields=["close", "volume"]` for the raw close.
        The server refuses (SiloError, 22023) an unknown ticker, a window
        outside the coverage and a close_adj window it cannot adjust, with the
        cause in the message.
        """
        return self.rpc(
            "quote_history", p_ticker=ticker, p_from=_iso(start), p_to=_iso(end),
            p_board=board, p_fields=_as_list(fields) or None,
        )

    def fund_nav(
        self, cnpj: str, start: Datish = None, end: Datish = None,
        entity_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Monthly fundamentals. `end=None` = the honest window (only complete
        periods); pass an explicit end to see partial months verbatim."""
        return self.rpc(
            "fund_nav", p_cnpj=cnpj, p_from=_iso(start), p_to=_iso(end),
            p_entity_type=entity_type,
        )

    def fund_investors(self, cnpj: str, start: Datish = None,
                       end: Datish = None) -> List[Dict[str, Any]]:
        """One FI fund's monthly investor profile (CVM PERFIL_MENSAL), oldest first.

            silo.fund_investors("05943661000174", start="2024-01-01")

        One row per stored month-end `period`. For each of CVM's 16 investor
        types, `holders_<type>` is a headcount and `pl_pct_<type>` that type's
        share of the fund's PL in percent, both as filed. `largest_holder_pl_pct`
        is the largest single holder's share of PL as filed; CVM files 0 for
        most funds, so 0 is not evidence of dispersion. None means the source
        left it blank, never zero. Nothing is merged or totalled. FI only, from
        2019-01. No cursor: narrow the window.
        """
        return self.rpc(
            "fund_investors", p_cnpj=cnpj, p_from=_iso(start), p_to=_iso(end),
        )

    def bank_financials(self, id: str, report: Optional[str] = "1",
                        start: Datish = None, end: Datish = None) -> List[Dict[str, Any]]:
        """One institution's BCB IF.data report values per quarter (2014Q1 on), newest first.

            silo.bank_financials("28195667", report="1", start="2023-01-01")

        `id` is an IF.data code as published: 8 digits, or C + 7 digits for a
        conglomerate; no CNPJ is mapped to a code. One row per quarter,
        institution type, report, account and group, as published; `value` is
        None when IF.data gave none, never zero. Institution types are never
        merged. `report=None` reads every report. No cursor: narrow the window.
        """
        return self.rpc(
            "bank_financials", p_id=id, p_report=report,
            p_from=_iso(start), p_to=_iso(end),
        )

    def insider_trades(self, id: str, start: Datish = None,
                       end: Datish = None) -> List[Dict[str, Any]]:
        """A listed company's CVM VLMO form (2018 on), newest month first.

            silo.insider_trades("PETR4", start="2026-01-01")

        Positions and trades of its controllers, directors, board, fiscal
        council and related people, consolidated by group (`insider_group`),
        so no person is identified. The current version of each month, which
        is not point in time. No cursor: narrow the window.
        """
        return self.rpc(
            "insider_trades", p_id=id, p_from=_iso(start), p_to=_iso(end),
        )

    def company_governance(self, id: str, section: str = "shareholders",
                           start: Datish = None, end: Datish = None) -> List[Dict[str, Any]]:
        """One FRE governance section of a listed company (2010 on), newest first.

            silo.company_governance("PETR4", section="board")

        `section` is shareholders, pay, related_party or board. One row shape
        for all four: a column the section does not file is None. Names as
        filed (`name`, `related_name`, `legal_representative_name`), None where
        the cell holds 11 or more digits; no CPF, birth date or free text. The newest stored
        version of each reference date, not point in time. No cursor.
        """
        return self.rpc(
            "company_governance", p_id=id, p_section=section,
            p_from=_iso(start), p_to=_iso(end),
        )

    def fund_performance(self, cnpj: str) -> List[Dict[str, Any]]:
        """One fund class's trailing performance, from the newest complete run.

            silo.fund_performance("05943661000174")

        One row per horizon (1, 3, 5, 10, 15 years) with a full window.
        `ret_ann`, `bench_ann` and `excess_ann` are compound annual fractions
        (0.12 = 12%), net of fees; `rank` (1 = best) is inside the category.
        The alpha columns repeat on each row (None outside Ações and
        Multimercado). An empty list: the class is outside the universe, or
        no run is complete yet.
        """
        return self.rpc("fund_performance", p_cnpj=cnpj)

    def fund_scorecard(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """The active-versus-benchmark scorecard, from the newest complete run.

            silo.fund_scorecard("Ações")

        One row per category, horizon, benchmark_kind and fee_basis.
        `pct_underperform` counts a fund that died as not beating the
        benchmark. Returns are compound annual fractions.
        """
        return self.rpc("fund_scorecard", p_category=category)

    def _iter_after_pages(
        self,
        fn: str,
        body: Dict[str, Any],
        cursor: Union[str, Callable[[Dict[str, Any]], str]],
    ) -> Iterator[List[Dict[str, Any]]]:
        """Walk every page of a `p_after`-paginated RPC, yielding each raw page."""
        sent = {k: v for k, v in body.items() if v is not None}
        if self._v2_routing and (_v2_plan(fn, sent, bool(self._token)) or adapters.operation(fn, sent)):
            # The gateway owns the opaque cursor. Do not mix it with SQL p_after.
            yield self._rpc(fn, sent)
            return
        key_fn = cursor if callable(cursor) else (lambda row: str(row[cursor]))
        after = ""
        while True:
            rows = self._rpc(fn, {**body, "p_after": after}, page=True)
            yield rows
            if len(rows) < SERVER_ROW_CAP:
                return
            after = key_fn(rows[-1])

    def _iter_after(
        self,
        fn: str,
        body: Dict[str, Any],
        cursor: Union[str, Callable[[Dict[str, Any]], str]],
    ) -> Iterator[Dict[str, Any]]:
        """Walk every row of a `p_after`-paginated RPC."""
        for rows in self._iter_after_pages(fn, body, cursor):
            yield from rows

    def _quote_pages(
        self, ticker: str, start: Datish, end: Datish, board: Optional[str],
        fields: List[str],
    ) -> Iterator[Tuple[List[Dict[str, Any]], Any]]:
        """Yield (rows, data_revision) per page, paged with `p_after`.

        `data_revision` is always requested and stripped from the rows unless
        the caller asked for it, so every page can be checked against the
        first one.
        """
        wanted = list(fields) or ["close_adj"]
        ask = wanted if "data_revision" in wanted else [*wanted, "data_revision"]
        body = {"p_ticker": ticker, "p_from": _iso(start), "p_to": _iso(end),
                "p_board": board, "p_fields": ask}
        keep_rev = "data_revision" in wanted
        for rows in self._iter_after_pages("quote_history", body, "trade_date"):
            revs = {row.get("data_revision") for row in rows}
            if len(revs) > 1:
                raise SiloRevisionChanged(sorted(map(str, revs)), f"{self._rest}/rpc/quote_history")
            rev = next(iter(revs)) if revs else None
            if not keep_rev:
                rows = [{k: v for k, v in row.items() if k != "data_revision"} for row in rows]
            yield rows, rev

    def iter_quote_history(
        self, ticker: str, start: Datish = None, end: Datish = None,
        board: Optional[str] = None, fields: Listish = None,
    ) -> Iterator[Dict[str, Any]]:
        """Every quote row, paged with the server's cursor (`p_after`).

        Page 1 is `p_after=''`; each next page is the last row's `trade_date`.
        A page shorter than the 1000-row cap is the last one — nothing is ever
        cut. Rows arrive oldest first. Raises SiloRevisionChanged when a later
        page carries a different data_revision than the first (the rows
        already yielded were built on another adjustment base); use
        quote_history_all() or prices(), which restart instead.
        """
        first = None
        for rows, rev in self._quote_pages(ticker, start, end, board, _as_list(fields)):
            if rows and first is None:
                first = rev
            elif rows and rev != first:
                raise SiloRevisionChanged([first, rev], f"{self._rest}/rpc/quote_history")
            for row in rows:
                yield row

    def quote_history_all(
        self, ticker: str, start: Datish = None, end: Datish = None,
        board: Optional[str] = None, fields: Listish = None,
    ) -> List[Dict[str, Any]]:
        """Every page of one ticker, all from ONE data revision: when the data
        changes mid-walk it restarts (REVISION_RETRIES times), then raises
        SiloRevisionChanged."""
        return self._collect_one_revision([ticker], start, end, board, _as_list(fields))

    def _collect_one_revision(
        self, tickers: List[str], start: Datish, end: Datish,
        board: Optional[str], fields: List[str],
    ) -> List[Dict[str, Any]]:
        """Every page of every ticker, all carrying the same data_revision.

        A second revision anywhere restarts the whole collection: the rows
        already held were adjusted on the older base.
        """
        last: Optional[SiloRevisionChanged] = None
        for _attempt in range(REVISION_RETRIES):
            rows: List[Dict[str, Any]] = []
            revs: set = set()
            refused: Dict[str, SiloError] = {}
            try:
                for t in tickers:
                    try:
                        for page, rev in self._quote_pages(t, start, end, board, fields):
                            if page:
                                revs.add(rev)
                            if len(revs) > 1:
                                raise SiloRevisionChanged(sorted(map(str, revs)),
                                                          f"{self._rest}/rpc/quote_history")
                            rows.extend(page)
                    except SiloRevisionChanged:
                        raise
                    except SiloError as exc:
                        # Keep walking: report every refused ticker at once.
                        refused[t] = exc

            except SiloRevisionChanged as exc:
                last = exc
                continue
            if refused:
                if len(tickers) == 1:
                    raise next(iter(refused.values()))
                raise SiloRefusals(refused, f"{self._rest}/rpc/quote_history")
            return rows
        assert last is not None
        raise last

    def prices(
        self, tickers: Listish, start: Datish, end: Datish,
        fields: Listish = None,
    ) -> Any:
        """Daily prices for many tickers as one polars DataFrame.

        One quote_history walk per ticker (paged with `p_after`), every page
        from ONE data revision: if a load lands mid-retrieval the whole call
        restarts (REVISION_RETRIES times), because close_adj levels anchored
        before and after an update must never be combined.

        `fields=None` returns ticker, trade_date and close_adj — the split-,
        grouping- and bonus-adjusted close (shares and units only; no dividend
        adjustment). Name fields for anything else: `fields=["close"]` is the
        raw close as traded. Any refusal (unknown ticker, a window outside the
        coverage, a stretch close_adj cannot adjust) is collected, and after
        every ticker is walked SiloRefusals lists each refused ticker with the
        server's reason; nothing is dropped or filled in.

        Returns columns ticker, trade_date (Date) and the requested fields in
        order, sorted by ticker then trade_date. Prices are Float64 (the API
        serves up to 6 decimal places).
        """
        import polars as pl  # a hard dependency (pyproject), imported late

        names = list(dict.fromkeys(_as_list(tickers)))
        if not names:
            raise ValueError("prices() needs at least one ticker")
        wanted = [f for f in _as_list(fields) if f not in ("ticker", "trade_date")] or ["close_adj"]
        rows = self._collect_one_revision(names, start, end, None, wanted)

        cols = ["ticker", "trade_date", *wanted]
        frame = pl.DataFrame(
            {c: [r.get(c) for r in rows] for c in cols},
            schema_overrides={"ticker": pl.Utf8, "trade_date": pl.Utf8},
            strict=False,
        )
        frame = frame.with_columns(pl.col("trade_date").str.to_date("%Y-%m-%d"))
        return frame.sort(["ticker", "trade_date"])

    # -- the research seam (#419) -------------------------------------------

    def research_universe(self, as_of: Datish = None) -> List[Dict[str, Any]]:
        """The research universe: one row per ticker+ISIN pair of shares and
        units traded on the B3 cash tape since 2019-01-02.

        Columns: ticker, isin, instrument_type, cnpj, cnpj_basis,
        first_observed, last_observed, n_sessions, setor_current, built_at.
        The ISIN is the identity: a rename is a NEW row and nothing links it to
        the old one. `first_observed` / `last_observed` are facts about SILO's
        tape, not listing or delisting dates.

        `as_of=T` applies the **survivorship rule** on the client: only pairs
        with `first_observed <= T <= last_observed`, which is what a rebalance
        on T should trade. A pair inside a gap (NATU3: one ISIN, no sessions
        from 2019-12 to 2025-07) still matches that filter, so read
        `n_sessions` against the span, or check the series, before trusting
        that a name traded on T. `last_observed` lags the tape by up to a day
        (the server view is rebuilt daily), so `as_of=today` can miss a name
        that traded this morning. `as_of=None` returns the whole universe,
        including names that no longer trade.
        """
        rows = self.rpc("research_universe")
        if as_of is None:
            return rows
        when = _iso(as_of)
        return [r for r in rows if r["first_observed"] <= when <= r["last_observed"]]

    def index_history(
        self, index: str, start: Datish = None, end: Datish = None,
    ) -> List[Dict[str, Any]]:
        """Daily levels of a B3-published index **as published**: columns
        index_code, trade_date, level, divisor_step, source. IBOV from
        1968-01-02; IBXX, IBXL, IFIX, SMLL, IDIV, ICON, IMOB, UTIL and IMAT
        each from its own first session, IFNC from 2008-01-02 and IEEX from
        2000-01-03 (`coverage()` has the depth).

        `index` is an INDEX CODE ("IBOV"), never a ticker: BOVA11 (an ETF) and
        IBOV11 (the Ibovespa options settlement code, whose price is each
        print's settlement index and never the official close) are refused
        with `SiloError` (22023) naming the codes held. Every code is a
        total-return index as B3 labels it (distributions reinvested), so a
        level already includes dividends: compare it with `close_total_return`
        from `quote_history`, not `close_adj`. The series is not adjusted: B3
        re-scaled IBOV eleven times and `divisor_step` is True on the first
        session after each, where a level ratio is not a return. One page of
        at most 1000 rows; more raises `SiloOverCap`, so use
        `index_history_all` for a long window. `start=None` is the last 365
        days, not the whole history.
        """
        return self.rpc(
            "index_history", p_index=index, p_from=_iso(start), p_to=_iso(end),
        )

    def iter_index_history(
        self, index: str, start: Datish = None, end: Datish = None,
    ) -> Iterator[Dict[str, Any]]:
        """Every index level, paged with the server's cursor (`p_after`).

        Page 1 is `p_after=''`; each next page is the last row's `trade_date`.
        A page shorter than the 1000-row cap is the last one. Rows arrive
        oldest first; IBOV from 1968 is 15 pages.
        """
        body = {"p_index": index, "p_from": _iso(start), "p_to": _iso(end)}
        yield from self._iter_after("index_history", body, "trade_date")

    def index_history_all(
        self, index: str, start: Datish = None, end: Datish = None,
    ) -> List[Dict[str, Any]]:
        """iter_index_history collected into a list."""
        return list(self.iter_index_history(index, start, end))

    def trade_consolidated_history(
        self, ticker: str, start: Datish = None, end: Datish = None,
    ) -> List[Dict[str, Any]]:
        """Daily prints of one ticker of B3's consolidated trade file, segment
        FORWARD only, **as published**: the fixed-income ETFs COTAHIST does not
        carry (IMAB11, B5P211, IRFM11, LFTS11, ...), which `quote_history` has
        nothing for. Columns: ticker, trade_date, isin, segment, min_price,
        max_price, avg_price, last_price, ref_price, oscillation_pct,
        trade_count, quantity, notional_brl, file_status, source.

        The close is `last_price`. `ref_price` is B3's reference price, never a
        trade and never a close: a session with no trade carries only
        `ref_price`, and `last_price` is None there. There is no opening price.
        `notional_brl` is not comparable with COTAHIST's volume. Prices are not
        adjusted for distributions, so a return from `last_price` is price-only
        and understates an ETF that pays coupons. History starts at the
        source's retention edge (2025-06-10). A ticker not held (a COTAHIST
        ticker included) raises `SiloError` (22023). One page of at most 1000
        rows; more raises `SiloOverCap`, so use
        `trade_consolidated_history_all` for a long window. `start=None` is the
        last 365 days.
        """
        return self.rpc(
            "trade_consolidated_history", p_ticker=ticker, p_from=_iso(start),
            p_to=_iso(end),
        )

    def iter_trade_consolidated_history(
        self, ticker: str, start: Datish = None, end: Datish = None,
    ) -> Iterator[Dict[str, Any]]:
        """Every FORWARD print, paged with the server's cursor (`p_after`).

        Page 1 is `p_after=''`; each next page is the last row's `trade_date`.
        A page shorter than the 1000-row cap is the last one. Rows arrive
        oldest first.
        """
        body = {"p_ticker": ticker, "p_from": _iso(start), "p_to": _iso(end)}
        yield from self._iter_after("trade_consolidated_history", body, "trade_date")

    def trade_consolidated_history_all(
        self, ticker: str, start: Datish = None, end: Datish = None,
    ) -> List[Dict[str, Any]]:
        """iter_trade_consolidated_history collected into a list."""
        return list(self.iter_trade_consolidated_history(ticker, start, end))

    def iter_fund_nav(
        self, cnpj: str, entity_type: str, start: Datish = None,
        end: Datish = None,
    ) -> Iterator[Dict[str, Any]]:
        """Every nav row for ONE family, paged with the server's cursor.

        `entity_type` is REQUIRED, and the server enforces it: the cursor is a
        bare period, which is unique only within one family, and 385 CNPJs file
        under two (fi + fidc) in the same month. Paging without it raises
        22023 rather than skipping or repeating a row at a page edge. Use
        `fund_nav()` (no cursor) to see every family at once.
        """
        if not entity_type:
            raise ValueError(
                "iter_fund_nav needs an entity_type (fi, fidc, fii, fip or "
                "fiagro): the cursor is a bare period and one CNPJ can file "
                "under two families in the same month. Use fund_nav() for the "
                "whole result across families."
            )
        body = {"p_cnpj": cnpj, "p_from": _iso(start), "p_to": _iso(end),
                "p_entity_type": entity_type}
        yield from self._iter_after("fund_nav", body, "period")

    def fund_nav_all(
        self, cnpj: str, entity_type: str, start: Datish = None,
        end: Datish = None,
    ) -> List[Dict[str, Any]]:
        """iter_fund_nav collected into a list."""
        return list(self.iter_fund_nav(cnpj, entity_type, start, end))

    def option_chain(self, prefix: str, trade_date: Datish = None,
                     expiry_from: Datish = None,
                     limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """One underlying's option chain.

        `limit=None` asks for the whole chain; the server refuses (22023)
        a chain above the caller's tier ceiling (`limits()["tiers"]`): narrow
        with a longer prefix (one expiry month, e.g. "PETRL"), `expiry_from`
        or `trade_date`. An explicit `limit` (1..ceiling) takes a head; a
        larger one is refused, never reduced (catalog v91, #1119).
        """
        return self.rpc(
            "option_chain", p_prefix=prefix, p_trade_date=_iso(trade_date),
            p_expiry_from=_iso(expiry_from), p_limit=limit,
        )

    def quote_latest(self, ticker: str, board: Optional[str] = None) -> List[Dict[str, Any]]:
        """The most recent session for one instrument."""
        return self.rpc("quote_latest", p_ticker=ticker, p_board=board)

    def option_history(self, codneg: str, start: Datish = None,
                       end: Datish = None) -> List[Dict[str, Any]]:
        """One option contract's own price history, by its B3 code."""
        return self.rpc(
            "option_history", p_codneg=codneg, p_from=_iso(start), p_to=_iso(end),
        )

    def option_exercises(self, prefix: str, start: Datish = None,
                         end: Datish = None,
                         limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Recorded option exercise events (tpmerc 012 call / 013 put).

        `prefix` is a codneg prefix of at least three characters (e.g. "PETR")
        and is REQUIRED — the server raises 22023 without one, since an
        unprefixed scan of every exercise ever printed is the slowest query on
        the API. Checked here so the round trip is not spent on a knowable
        error.

        These are events, not quotes: one print per series, with no return
        semantics. `limit=None` asks for every exercise in the window; the
        server refuses (22023) above the caller's tier ceiling
        (`limits()["tiers"]`): narrow the window or the prefix. An explicit
        `limit` (1..ceiling) takes a head (catalog v91, #1119).
        """
        if len((prefix or "").strip()) < 3:
            raise ValueError(
                "option_exercises needs a codneg prefix of at least 3 "
                f"characters (e.g. 'PETR'); got {prefix!r}"
            )
        return self.rpc(
            "option_exercises", p_prefix=prefix.strip().upper(), p_from=_iso(start),
            p_to=_iso(end), p_limit=limit,
        )

    def termo_history(self, codneg: str, start: Datish = None,
                      end: Datish = None) -> List[Dict[str, Any]]:
        """Forward (termo) contract history, keyed on codneg and term days."""
        return self.rpc(
            "termo_history", p_codneg=codneg, p_from=_iso(start), p_to=_iso(end),
        )

    def fund_profile(self, cnpj: str) -> List[Dict[str, Any]]:
        """Registry and activity facts for one fund.

        Returns `cnpj`, `entity_type`, `fund_name`, `status`, `first_period`,
        `last_period`, `n_months_reported`, `peak_aum`, `latest_aum` and
        `is_active` — what the fund filed and over what span.

        It does NOT return administrator or manager, which this docstring
        claimed for several versions: those columns live on `dim_fund` and were
        never part of api.fund_profile's shape, so code written against the
        promise got a KeyError rather than a name.
        """
        return self.rpc("fund_profile", p_cnpj=cnpj)

    def search_funds(self, query: str, limit: Optional[int] = None,
                     entity_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """Name search over the fund universe.

            silo.search_funds("itau")
            silo.search_funds("itau", entity_type="fidc")   # one family

        `entity_type` (fi | fidc | fii | fip | fiagro) narrows to one family.
        api.search_funds has taken it as its second argument since the function
        was written — the Flask adapter exposes it as `?type=` — but this
        wrapper omitted it, so the only way to search within a family through
        the SDK was to over-fetch and filter client-side, against a row cap
        that made "no results" and "results past the cap" look identical.

        With `limit=None` (the default) every match comes back, and the server
        refuses (22023, raised as SiloError) when more match than the tier
        ceiling, 25 anonymous or 200 signed in: narrow `query` or pass
        `entity_type`. A `limit` of 1..ceiling asks for the largest N funds by
        latest NAV. Until catalog v81 the ceiling cut `limit` silently. Check
        `.tier` to know which ceiling you are under.
        """
        return self.rpc(
            "search_funds", p_query=query, p_entity_type=entity_type, p_limit=limit,
        )

    def fund_holdings(self, cnpj: Optional[str] = None, ticker: Optional[str] = None,
                      start: Datish = None, end: Datish = None,
                      kind: str = "equity",
                      limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """What a fund holds, or which funds hold a ticker.

        Exactly one of `cnpj` or `ticker`. This is the only edge in the
        warehouse joining the fund universe to the quote tape: CDA block 4
        publishes the B3 ticker a fund holds, block 2 the CNPJ of a held fund.

            silo.fund_holdings(ticker="PETR4")          # who holds it
            silo.fund_holdings(cnpj="05754060000113")   # what it holds
            silo.fund_holdings(cnpj=..., kind="fund")   # held FUNDS, not shares

        Rows are as filed — one per (application type, trading intent), never
        summed across them.

        More than 1000 rows raises `SiloOverCap` (22023) — never a silently
        trimmed result (until catalog v41 this clamped at 500 / 5000 without
        saying so). Narrow `start`/`end` (a `ticker` lookup spans many funds,
        so it needs fewer months than one fund), or pass `limit` (1..1000) to
        ask explicitly for the newest N rows.
        """
        if (cnpj is None) == (ticker is None):
            raise ValueError(
                "fund_holdings needs exactly one of cnpj (what this fund holds) "
                "or ticker (which funds hold this ticker)"
            )
        return self.rpc(
            "fund_holdings", p_cnpj=cnpj, p_ticker=ticker, p_from=_iso(start),
            p_to=_iso(end), p_kind=kind, p_limit=limit,
        )

    def fund_debentures(self, cnpj: Optional[str] = None,
                        issuer: Optional[str] = None,
                        start: Datish = None, end: Datish = None,
                        limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """A fund's debenture holdings, or which funds hold an issuer's paper.

        CDA block 6 — its own shape, not a third `kind` of :meth:`fund_holdings`,
        because a debenture's identity is (issuer, maturity, rate structure)
        and those columns have nowhere to go in the equity shape. Exactly one
        of `cnpj` or `issuer`:

            silo.fund_debentures(cnpj="05754060000113")   # what it holds
            silo.fund_debentures(issuer="PETR4")           # who holds Petrobras paper (FCA map)
            silo.fund_debentures(issuer="33000167000101")  # same issuer by CNPJ
            silo.fund_debentures(issuer="02998301000181")  # an UNLISTED issuer — CNPJ is the only way

        Rows are as filed and never summed. `issuer_tickers` is the issuer's
        active listed codes from CVM's published map, None when not listed.

        More than 1000 rows raises `SiloOverCap` (22023) — never a silently
        trimmed result (until catalog v41 this clamped at 500 / 5000 without
        saying so). Narrow `start`/`end` (an `issuer` lookup spans many funds),
        or pass `limit` (1..1000) to ask explicitly for the newest N rows.
        """
        if (cnpj is None) == (issuer is None):
            raise ValueError(
                "fund_debentures needs exactly one of cnpj (what this fund holds) "
                "or issuer (which funds hold this issuer's debentures)"
            )
        return self.rpc(
            "fund_debentures", p_cnpj=cnpj, p_issuer=issuer, p_from=_iso(start),
            p_to=_iso(end), p_limit=limit,
        )

    # -- FIDC concentration (informe tabs I, VIII, II, X) ---------------------

    def fidc_cedentes(self, cnpj: Optional[str] = None,
                      cedente: Optional[str] = None,
                      start: Datish = None, end: Datish = None,
                      limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """A FIDC's named originators, or which FIDCs buy from one originator.

        Informe tab I publishes, per fund and month, the nine largest cedentes
        of each block (A = receivables acquired with substantial retention of
        risks and benefits by the originator, B = without) by their own
        CPF/CNPJ and their share OF THAT BLOCK. Exactly one of `cnpj` or
        `cedente`:

            silo.fidc_cedentes(cnpj="05754060000113")      # who this fund buys from
            silo.fidc_cedentes(cedente="61064911000177")   # which funds buy from this CNPJ
            silo.fidc_cedentes(cedente="PETR4")            # a listed originator, via the FCA map

        `share_pct` is a percent of the block, never of the fund. `cedente_id`
        was checksum-verified at ingest; `cedente_tickers` is its active listed
        codes, None when not listed. Slots exist from 2019-11.

        More than 1000 rows raises `SiloOverCap` (22023) — never a silently
        trimmed result (until catalog v34 this clamped at 500 / 5000 without
        saying so). Narrow `start`/`end` (a `cedente` lookup spans many
        funds, so it needs fewer months than one fund), or pass `limit`
        (1..1000) to ask explicitly for the newest N rows.
        """
        if (cnpj is None) == (cedente is None):
            raise ValueError(
                "fidc_cedentes needs exactly one of cnpj (who this fund buys from) "
                "or cedente (which funds buy from this originator)"
            )
        return self.rpc(
            "fidc_cedentes", p_cnpj=cnpj, p_cedente=cedente, p_from=_iso(start),
            p_to=_iso(end), p_limit=limit,
        )

    def fidc_sacados(self, cnpj: str, start: Datish = None, end: Datish = None,
                     limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """The 25 largest debtors of one FIDC, as CVM publishes them: anonymized.

        Informe tab VIII carries (rank, value) and nothing else — no debtor
        identity exists in the source, so there is no debtor-side lookup.
        `seq` is CVM's rank as filed and is never recomputed; a fund that files
        fewer than 25 ranks has fewer rows. A concentration ratio is
        `valor / receivables` (the panel metric) in the notebook.

        More than 1000 rows raises `SiloOverCap` (22023), never trims: narrow
        `start`/`end` or pass `limit` (1..1000) for the newest N rows.
        """
        return self.rpc(
            "fidc_sacados", p_cnpj=cnpj, p_from=_iso(start), p_to=_iso(end),
            p_limit=limit,
        )

    def fidc_portfolio(self, cnpj: str, kind: Optional[str] = None,
                       start: Datish = None, end: Datish = None,
                       limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """One FIDC's receivables book, long: (kind, code, parent, item, value).

        `kind`: 'sector' (tab II — TOTAL, the lettered sectors A..K and their
        numbered members; `parent` names the letter a numbered code belongs
        to, so sum leaves or parents, never both), 'scr_debtor' /
        'scr_operation' (tab X — BACEN SCR grades AA..H for the same
        receivables graded two ways), 'tax_debt', or None for all. tab X
        exists from 2023-10 only; earlier months have no scr rows.

        More than 1000 rows raises `SiloOverCap` (22023), never trims: narrow
        `start`/`end`, pin one `kind`, or pass `limit` (1..1000) for the
        newest N rows.
        """
        return self.rpc(
            "fidc_portfolio", p_cnpj=cnpj, p_kind=kind, p_from=_iso(start),
            p_to=_iso(end), p_limit=limit,
        )

    def fidc_tranches(self, cnpj: str, start: Datish = None, end: Datish = None,
                      series: Optional[str] = None) -> List[Dict[str, Any]]:
        """One FIDC's tranches, month by month (informe tabs X_2/X_3/X_6 + X_4).

            silo.fidc_tranches("05754060000113")
            silo.fidc_tranches("05754060000113", series="Subclasse Senior 1")

        One row per (month, classe_serie): `quotas`, `quota_value`,
        `return_month`, and `performance_expected` vs `performance_realised`
        (what the series promised vs delivered, percent) — all as filed,
        CVM's outliers included. `flows` is the tranche's tab X_4 operations
        as a list of {tp_oper, value, quotas}, labels verbatim and never
        bucketed; None when none were filed. History begins in 2013-01 (CVM's
        yearly archive through 2024-12, the monthly informe after). No cursor:
        narrow the window.
        """
        return self.rpc(
            "fidc_tranches", p_cnpj=cnpj, p_from=_iso(start), p_to=_iso(end),
            p_series=series,
        )

    def fidc_aging(self, cnpj: str, start: Datish = None,
                   end: Datish = None) -> List[Dict[str, Any]]:
        """One FIDC's receivables aging ladder from informe tab VI, long.

            silo.fidc_aging("05754060000113", start="2025-01-01")

        21 rows per month: kind='to_maturity' (not yet due, by days to
        maturity) and kind='overdue' (by days past due), ten day-bands each
        (`bucket`, `days_from`, `days_to`), plus kind='overdue_total' —
        CVM's FILED total, not a sum of the bands. BRL as filed; a blank is
        None, never 0. History begins in 2013-01. No cursor: narrow the window.
        """
        return self.rpc("fidc_aging", p_cnpj=cnpj, p_from=_iso(start), p_to=_iso(end))

    def get_fidc_subordination_tracker(
        self,
        p_cnpjs: Union[str, Sequence[str], None] = None,
        p_date_from: Datish = None,
        p_date_to: Datish = None,
        p_as_of_date: Union[str, datetime, date, None] = None,
        p_include_restatement_meta: bool = True,
        p_limit: int = 200,
        *,
        run_screens: bool = False,
    ) -> FidcSubordinationResponse:
        """FIDC subordination tracker with strict validation, NULL preservation,
        and optional deterministic analyst review screens.

        Validates 14-digit CNPJs and `p_limit` (1..1000) offline before sending
        a request, enforces a defense-in-depth >1000 row refusal
        (`SILO_ROW_CAP_EXCEEDED`), and never imputes 0 for missing source fields.
        When `run_screens=True`, lazily invokes
        `src.fidc_subordination_screens.run_fidc_screens(rows)` and attaches
        deterministic `review_leads` to the returned `FidcSubordinationResponse`.
        """
        req = FidcSubordinationRequest(
            p_cnpjs=p_cnpjs,  # type: ignore[arg-type]
            p_date_from=p_date_from,
            p_date_to=p_date_to,
            p_as_of_date=p_as_of_date,
            p_include_restatement_meta=p_include_restatement_meta,
            p_limit=p_limit,
        )
        try:
            rows = self.rpc("get_fidc_subordination_tracker", **req.to_rpc_params())
        except SiloTruncated as exc:
            if exc.returned > SERVER_ROW_CAP:
                raise FidcRowCapExceededError(exc.returned, SERVER_ROW_CAP) from exc
            raise
        if not isinstance(rows, list):
            raise ValueError(
                f"get_fidc_subordination_tracker expected a JSON array, got {type(rows).__name__}"
            )
        return build_fidc_subordination_response(
            rows,
            as_of_date=req.p_as_of_date,
            run_screens=run_screens,
        )

    # -- the FNET document register (B3 Fundos.NET) --------------------------

    def fund_documents(self, cnpj: str, start: Datish = None, end: Datish = None,
                       tipo: Optional[str] = None) -> List[Dict[str, Any]]:
        """Every FNET document linked to one fund, newest delivery first.

            silo.fund_documents("07727002000126")
            silo.fund_documents("07727002000126", tipo="Informe Mensal Estruturado")

        One row per document (each version is its own `fnet_id`): categoria,
        tipo_documento, especie, reference, `delivered_at`, `versao`,
        `modalidade` (AP original, RE voluntary restatement, RC CVM-required),
        `status` (AC / IC superseded / CC — as of `fetched_at`) and
        `source_url`, FNET's download link. FNET rows carry no CNPJ: a document
        is this fund's because FNET returned it for that CNPJ in a fortnightly
        sweep, so the newest deliveries may not be listed yet. Window is the
        delivery date, default the last 12 months. No cursor: narrow it.
        """
        return self.rpc(
            "fund_documents", p_cnpj=cnpj, p_from=_iso(start), p_to=_iso(end),
            p_tipo=tipo,
        )

    def fund_restatements(self, cnpj: Optional[str] = None, start: Datish = None,
                          end: Datish = None,
                          tipo_fundo: Optional[str] = None) -> List[Dict[str, Any]]:
        """Re-filed FNET documents (versao > 1), each paired with its predecessor.

            silo.fund_restatements("07727002000126")          # one fund, all history
            silo.fund_restatements(tipo_fundo="FIDC")         # last 30 days, FIDCs

        `previous_fnet_id` / `previous_delivered_at` / `lag_days` come from a
        STATED group key — (cnpj link, categoria, tipo_documento, especie,
        reference_raw), highest lower versao, greatest fnet_id on a tie —
        because FNET links no versions. `cnpj` is None when the fund sweep has
        not linked the document yet; such rows are never paired. `tipo_fundo`
        is 'FII', 'FIDC' or 'ETF'. `diff_status` / `n_fields_changed` say
        whether SILO diffed this exact pair (None = not diffed; see
        `fund_restatement_diff`). No cursor: narrow the window.
        """
        return self.rpc(
            "fund_restatements", p_cnpj=cnpj, p_from=_iso(start), p_to=_iso(end),
            p_tipo_fundo=tipo_fundo,
        )

    def fund_restatement_diff(self, cnpj: Optional[str] = None, start: Datish = None,
                              end: Datish = None, tipo: Optional[str] = None,
                              fnet_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """What a restatement changed: one row per field that differs.

            silo.fund_restatement_diff(fnet_id=857292)           # one re-filed document
            silo.fund_restatement_diff("07727002000126", start="2026-01-01")

        Needs `cnpj` or `fnet_id`. Rows exist only for pairs SILO diffed (the
        FIDC informe mensal, delivered from 2026 on), against the same
        `previous_fnet_id` `fund_restatements` serves. `field_path` addresses
        repeated blocks by declared key or, lacking one, by position
        (`match_basis`; position rows are approximate). `old_value` /
        `new_value` are the text as printed; `old_num` / `new_num` / `delta`
        exist on numeric leaves only. No rows can mean "nothing changed" or
        "not diffed": `fund_restatements`' `diff_status` says which. No cursor:
        narrow the window or pin `fnet_id`.
        """
        return self.rpc(
            "fund_restatement_diff", p_cnpj=cnpj, p_from=_iso(start), p_to=_iso(end),
            p_tipo=tipo, p_fnet_id=fnet_id,
        )

    # -- filing-behaviour screens (v37) --------------------------------------
    # SIGNALS, NOT VERDICTS: every row carries `screen` and `params`; read
    # catalog()["screens"][<name>]["meaning"] for what else looks the same.
    # None leaves the server's default in place.

    def screen_restatements(self, months: Optional[int] = None, end: Datish = None,
                            min_restatements: Optional[int] = None,
                            min_rate_pct: Optional[float] = None,
                            modalidade: Optional[str] = None) -> List[Dict[str, Any]]:
        """Funds with an unusual count AND rate of FNET re-filings (versao > 1).

            silo.screen_restatements()                                  # 12 months, >= 3, >= 20%
            silo.screen_restatements(modalidade="RC", min_restatements=1, min_rate_pct=0)

        `restatements_re` (voluntary) and `restatements_rc` (required by CVM)
        split the count as FNET publishes modalidade. Fund identity is the
        cnpjFundo link only, never the name. No cursor: raise the thresholds.
        """
        return self.rpc(
            "screen_restatements", p_months=months, p_end=_iso(end),
            p_min_restatements=min_restatements, p_min_rate_pct=min_rate_pct,
            p_modalidade=modalidade,
        )

    def screen_late_filers(self, months: Optional[int] = None, end: Datish = None,
                           min_days_late: Optional[int] = None,
                           min_late: Optional[int] = None,
                           family: Optional[str] = None) -> List[Dict[str, Any]]:
        """FIIs / FIDCs whose monthly informe reached FNET past the deadline
        Resolução CVM 175 states for it (15 days after month end).

            silo.screen_late_filers(family="fidc")

        Every row carries `deadline_rule`, the article it was measured against
        (FIDC: Anexo II art. 27, III; FII: Anexo III art. 36, I). Months before
        each family's adaptation deadline are not measured, and a month with no
        informe in the register is not counted. A timestamp compared with a
        rule — not a finding. No cursor: raise the thresholds or pin family.
        """
        return self.rpc(
            "screen_late_filers", p_months=months, p_end=_iso(end),
            p_min_days_late=min_days_late, p_min_late=min_late, p_family=family,
        )

    def screen_silent_filers(self, min_silent_months: Optional[int] = None,
                             max_silent_months: Optional[int] = None,
                             family: Optional[str] = None) -> List[Dict[str, Any]]:
        """Funds the CVM registry lists as active with no periodic informe for
        N complete months (CVM's own tables, anchored on complete_through).

            silo.screen_silent_filers(family="fidc")

        `fnet_last_delivered_at` shows a fund still delivering to FNET. No
        cursor: pin family or narrow the month band.
        """
        return self.rpc(
            "screen_silent_filers", p_min_silent_months=min_silent_months,
            p_max_silent_months=max_silent_months, p_family=family,
        )

    # -- listed companies (CIA Aberta) ---------------------------------------

    def financials(self, id: str, statement: Optional[str] = None,
                   start: Datish = None, end: Datish = None,
                   scope: str = "con",
                   doc_type: Optional[str] = None,
                   as_of: Datish = None) -> List[Dict[str, Any]]:
        """Filed financial-statement lines for one listed company.

        `id` is a B3 ticker, a CNPJ, or a CVM code — they resolve to the same
        company through CVM's published FCA map, so the id you price with is
        the id you read fundamentals with:

            silo.financials("PETR4")                      # every statement
            silo.financials("PETR4", statement="DRE")     # income statement
            silo.financials("PETR4", doc_type="dfp")      # annual filings only
            silo.financials("PETR4", scope="ind")         # individual, not consolidated

        One row per account line, exactly as filed. **Read `period_months`
        before comparing rows**: a quarterly filing publishes the same account
        twice under one `ref_date`, once for the three months and once
        year-to-date, and only that span tells them apart — adding them
        double-counts the quarter. `version` carries the restatement: only the
        newest version of each statement is returned.

        **`as_of` makes the read point-in-time.** Without it every document
        is read at its latest stored version, so a later filing or a
        restatement shows as if it had been known on an earlier date. With
        `as_of=T` only documents CVM had received **before** T are read
        (one received on T is out), the highest remaining version of each is
        kept, and `ref_date` still says which period a row is for. The same
        `as_of` is on `company_financials`, `income_statements`,
        `balance_sheets` and `cash_flow_statements`.

            silo.financials("PETR4", "DRE", as_of="2024-02-29")  # DFP 2023 not out yet

        `setor` and `segmento` ride on every row because CVM's chart of
        accounts is **sector-specific**: `3.01` is `Receita de Venda de Bens
        e/ou Serviços` for PETR4 and `Receitas de Intermediação Financeira`
        for Banco do Brasil. Treat the sector as the partition key for any
        peer comparison, and read the as-filed `account_name` rather than
        assuming a code means the same thing in another chart.
        """
        return self.rpc(
            "financials", p_id=id, p_statement=statement, p_from=_iso(start),
            p_to=_iso(end), p_scope=scope, p_doc_type=doc_type, p_as_of=_iso(as_of),
        )

    def company_financials(self, id: str, start: Datish = None,
                           end: Datish = None,
                           scope: str = "con",
                           as_of: Datish = None,
                           period_kind: Optional[str] = None) -> List[Dict[str, Any]]:
        """Headline financials for one company, one row per filed period.

        The convenience shape over :meth:`financials`: revenue, gross profit,
        net income, total assets, equity, net margin and ROE per
        (document, reference date, period span).

            silo.company_financials("PETR4")

        `roe_pct` is the period's return on equity and is **not** annualised —
        a three-month row divides one quarter's profit by equity; `period_months`
        says which span you are looking at. A balance sheet filed under a
        different version than the income statement reads NULL rather than
        being paired across filings.

        Two things to hold onto before you rank anything:

        * `net_income` is resolved from the **filed label**, as in
          :meth:`income_statements`, so it is on `3.11` for most filers, on
          `3.09` for the bank chart that files no `3.11`, and on `3.13` for
          insurers. No code is ever substituted for another.
        * `revenue` and `gross_profit` are **not like-for-like across
          sectors** — `3.01` is sales for an industrial filer and
          intermediation income for a bank. `setor` and `segmento` are on
          every row for that reason: partition by sector, never rank across.

        Every value is in absolute reais; the filed currency scale is applied
        at ingest, so do not scale by thousands again.

        `period_kind` on every row says which span it is: ``quarter`` (3
        months), ``ytd`` (an ITR's 6 or 9 months to date) or ``annual`` (12).
        Pass `period_kind="quarter"` to get one span only; the default (None)
        returns every span, so never compare a quarter row with a ytd row.
        """
        return self.rpc(
            "company_financials", p_id=id, p_from=_iso(start), p_to=_iso(end),
            p_scope=scope, p_as_of=_iso(as_of), p_period_kind=period_kind,
        )

    def financial_statement_history(self, id: str, statement: str,
                                    start: Datish = None, end: Datish = None,
                                    scope: str = "con",
                                    doc_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """Raw CIA statement lines retaining every stored filing version.

        Unlike :meth:`financials`, this returns restated versions as separate
        rows. `statement` is required; `version` and exact filing-header
        metadata identify the filing when a matching header exists. Values
        already include CVM's filed scale and remain in filed currency.
        """
        if not statement or not statement.strip():
            raise ValueError("statement is required")
        return self.rpc(
            "financial_statement_history", p_id=id, p_statement=statement,
            p_from=_iso(start), p_to=_iso(end), p_scope=scope, p_doc_type=doc_type,
        )

    def fii_property_history(self, cnpj: str, start: Datish = None,
                             end: Datish = None) -> List[Dict[str, Any]]:
        """CVM FII property snapshots for an exact 14-digit CNPJ.

        CVM has no stable property id; `row_hash` identifies the source row
        within a filing. Missing measurements stay ``None``; pr_* fields are
        filed percentages. Results above 1,000 rows are refused.
        """
        if not cnpj or any(not (ch.isdigit() or ch in "./-") for ch in cnpj):
            raise ValueError("cnpj must be 14 digits, optionally punctuated")
        digits = "".join(ch for ch in cnpj if ch.isdigit())
        if len(digits) != 14:
            raise ValueError("cnpj must contain 14 digits")
        return self.rpc(
            "fii_property_history", p_cnpj=digits, p_from=_iso(start), p_to=_iso(end),
        )

    def focus_expectations(self, endpoint: str, horizon: str,
                           indicator: Optional[str] = None,
                           start: Datish = None,
                           end: Datish = None) -> List[Dict[str, Any]]:
        """BCB Focus expectation path across survey dates for one horizon.

        Each ``survey_date`` is one survey observation; successive dates form
        the reported weekly revision path. The endpoint and horizon are
        required because annual and monthly target periods are different
        series. Rows use BACEN's 30-day sample (baseCalculo=0); 12-month
        inflation is unsmoothed. This is not an archive of corrected vintages
        for the same survey date. Results above 1,000 rows are refused.
        """
        if not endpoint or not endpoint.strip():
            raise ValueError("endpoint is required")
        if not horizon or not horizon.strip():
            raise ValueError("horizon is required")
        return self.rpc(
            "focus_expectations", p_endpoint=endpoint, p_horizon=horizon,
            p_indicator=indicator, p_from=_iso(start), p_to=_iso(end),
        )

    def income_statements(self, id: str, start: Datish = None,
                          end: Datish = None, scope: str = "con",
                          doc_type: Optional[str] = None,
                          as_of: Datish = None) -> List[Dict[str, Any]]:
        """The income statement as a period: one row each, with named fields.

            silo.income_statements("PETR4")
            silo.income_statements("PETR4", doc_type="dfp")   # annual only

        Use this rather than :meth:`financials` when you want "the last four
        income statements" instead of the individual filed lines.

        **The fields are resolved from the as-filed account label, not from the
        account code.** CVM ships four income-statement charts and the same code
        is a different concept across them — net income sits on `3.11` for the
        industrial and one bank chart, on `3.09` for the other bank chart (which
        files no `3.11`), and on `3.13` for insurers (whose `3.11` is the
        continuing-operations line). Three codes, one pair of labels.
        :meth:`company_financials` resolves `net_income` the same way.

        `chart` says which layout a filing used. A concept a chart does not file
        reads **null, never zero**: `operating_income` (EBIT) is an industrial
        line only, and insurers get a null `operating_expenses` because their
        filed line is the narrower `Despesas Administrativas`.

        `net_income_controlling` — not `net_income` — is the figure per-share
        numbers are built on. Every value is in absolute reais.
        """
        return self.rpc(
            "income_statements", p_id=id, p_from=_iso(start), p_to=_iso(end),
            p_scope=scope, p_doc_type=doc_type, p_as_of=_iso(as_of),
        )

    def balance_sheets(self, id: str, start: Datish = None,
                       end: Datish = None, scope: str = "con",
                       doc_type: Optional[str] = None,
                       as_of: Datish = None) -> List[Dict[str, Any]]:
        """The balance sheet as a period: one row each, with named fields.

            silo.balance_sheets("PETR4")
            silo.balance_sheets("ITUB4", doc_type="dfp")   # annual only

        Resolved from the as-filed label like :meth:`income_statements`:
        equity alone sits on `2.03`, `2.07` or `2.08` depending on the chart.
        Where a filing files one label twice (industrial `Empréstimos e
        Financiamentos` under both current and non-current liabilities), the
        parent line's label tells them apart.

        Banks file no current/non-current split and no debt line, so those
        fields read **null, never zero** for them. `chart` says which layout
        a filing used. Every value is in absolute reais.
        """
        return self.rpc(
            "balance_sheets", p_id=id, p_from=_iso(start), p_to=_iso(end),
            p_scope=scope, p_doc_type=doc_type, p_as_of=_iso(as_of),
        )

    def cash_flow_statements(self, id: str, start: Datish = None,
                             end: Datish = None, scope: str = "con",
                             doc_type: Optional[str] = None,
                             as_of: Datish = None) -> List[Dict[str, Any]]:
        """The cash flow statement as a period: section totals, one row each.

            silo.cash_flow_statements("PETR4")

        Only the totals are fields — operating, investing, financing, the FX
        effect and the cash reconciliation — because those carry the same
        labels on every chart. Capex and dividends are free text per filer, so
        there is no field for them: read the filed lines from
        :meth:`financials`. `method` is `direct` or `indirect`;
        `operating_cash_generated` and `working_capital_changes` exist only on
        the indirect method and read null otherwise. Absolute reais.
        """
        return self.rpc(
            "cash_flow_statements", p_id=id, p_from=_iso(start), p_to=_iso(end),
            p_scope=scope, p_doc_type=doc_type, p_as_of=_iso(as_of),
        )

    def company_events(self, id: str, start: Datish = None, end: Datish = None,
                       category: Optional[str] = None) -> List[Dict[str, Any]]:
        """A listed company's IPE filings to CVM, newest delivery first (v38).

            silo.company_events("PETR4")                             # last 12 months
            silo.company_events("PETR4", category="Fato Relevante")

        `id` resolves exactly as in `financials` (ticker via CVM's FCA map,
        CNPJ or CVM code — never a name). One row per protocol at its newest
        version, text as filed, `source_url` on CVM's RAD. History starts in
        2015 and filings CVM published without a protocol number are not
        held. An unknown category is a `SiloError` (22023) listing the
        categories held. No cursor: narrow the window.
        """
        return self.rpc(
            "company_events", p_id=id, p_from=_iso(start), p_to=_iso(end),
            p_category=category,
        )

    # -- industry aggregates (ANBIMA) ----------------------------------------

    def anbima_classes(self, category: Optional[str] = None,
                       metric: Optional[str] = None,
                       level: Optional[str] = "category",
                       start: Datish = None,
                       end: Datish = None) -> List[Dict[str, Any]]:
        """ANBIMA Boletim de Fundos class series, as published.

            silo.anbima_classes()                                  # every class, AUM/flows/returns/counts
            silo.anbima_classes("Renda Fixa", metric="pl_brl_mm")  # one class, one metric
            silo.anbima_classes("Ações", level="type")             # the ANBIMA types under a class
            silo.anbima_classes(level="total")                     # the industry total

        One row per (reference_date, category, type, level, metric); `unit`
        is brl_mm (R$ millions, as published), pct (percentage points) or
        count. These are industry aggregates: no fund is mapped to a class
        here, so nothing joins them to `fund_nav` or `panel`. An unknown
        category, metric or level is a `SiloError` (22023) listing what
        exists — never an empty list that looks like "nothing published".
        """
        return self.rpc(
            "anbima_classes", p_category=category, p_metric=metric, p_level=level,
            p_from=_iso(start), p_to=_iso(end),
        )

    # -- inflation (BACEN SGS + IBGE SIDRA) ----------------------------------

    def inflation(self, series: Optional[str] = None,
                  family: Optional[str] = None,
                  start: Datish = None,
                  end: Datish = None) -> List[Dict[str, Any]]:
        """IPCA as BACEN publishes it, long: one row per (month, series).

            silo.inflation()                          # every series, last 36 months
            silo.inflation("IPCA", start="1980-01-01")   # the headline, whole history
            silo.inflation(family="core")             # the five BCB cores
            silo.inflation(family="group")            # IBGE's nine groups (variations)

        `value` is the change in the month in percent as published (`unit`
        pct_month), except IPCA_12M — BACEN's own 12-month accumulation —
        and IPCA_DIFUSAO. `acc_12m` is DERIVED: the trailing twelve monthly
        changes chained, None unless all twelve are present and consecutive.
        Group rows are variations, not contributions — see `inflation_items`
        for the weights. An unknown series or family is a `SiloError`
        (22023) listing what exists. No cursor: narrow the window.
        """
        return self.rpc(
            "inflation", p_series=series, p_family=family, p_from=_iso(start),
            p_to=_iso(end),
        )

    def inflation_items(self, level: Optional[int] = 1,
                        item: Optional[str] = None,
                        start: Datish = None,
                        end: Datish = None) -> List[Dict[str, Any]]:
        """IBGE's IPCA item tree with weights and contributions (SIDRA).

            silo.inflation_items()                    # the nine groups, last 36 months
            silo.inflation_items(level=4, start="2026-08-01")   # every subitem, one month
            silo.inflation_items(level=None, item="1101002")     # one subitem (Arroz)

        One row per (month, node): `weight` (% of the basket), `change_month`,
        `change_ytd`, `change_12m` as published, and `contribution` = weight
        × change_month / 100 in percentage points of the headline. Sum
        contributions within ONE level only. History from 2012-01; SIDRA's
        `item_code` changed with the 2020-01 structure, `item_number` is the
        continuity. Unknown level/item is a `SiloError` (22023). No cursor.
        """
        return self.rpc(
            "inflation_items", p_level=level, p_item=item, p_from=_iso(start),
            p_to=_iso(end),
        )

    # -- BACEN macro and PTAX (v38) -------------------------------------------

    def macro_series(self, series: str, start: Datish = None,
                     end: Datish = None) -> List[Dict[str, Any]]:
        """One non-inflation BACEN SGS series as published, oldest first.

            silo.macro_series("CDI")                       # % per business day, last 12 months
            silo.macro_series("SELIC_META", start="2020-01-01")
            silo.macro_series("4380")                      # monthly GDP by SGS code

        Read `unit` on every row: SELIC_META is % a.a. (published ahead to the
        next Copom date), SELIC_DIARIA / CDI % per business day, IGPM / INPC %
        change in the month, POUPANCA the old-rule return over the month
        starting that anniversary day, USDBRL / EURBRL BRL per unit, PIB R$
        millions, DBGG_PIB / DLSP_PIB / NFSP_PRIMARIO_12M / NFSP_NOMINAL_12M % of GDP
        (NFSP positive = deficit), ICBR / ICBR_AGRO / ICBR_METAL / ICBR_ENERGIA
        the IC-Br commodity index level as published (index_level, monthly). An IPCA code is refused (use `inflation`); an unknown series
        is a `SiloError` (22023) listing what exists. Default window 12 months
        (daily series) or 120 (monthly). No cursor: narrow the window.
        """
        return self.rpc(
            "macro_series", p_series=series, p_from=_iso(start), p_to=_iso(end),
        )

    def ptax(self, currency: str, start: Datish = None,
             end: Datish = None) -> List[Dict[str, Any]]:
        """BACEN's PTAX buy / sell for one currency, oldest first.

            silo.ptax("USD")
            silo.ptax("JPY", start="2025-01-01")

        BRL per ONE unit of the currency, as published — the Fechamento
        bulletin for a completed day. No mid or cross rate is computed; a
        holiday has no row. An unknown currency is a `SiloError` (22023)
        listing the currencies held. Default window 12 months.
        """
        return self.rpc("ptax", p_currency=currency, p_from=_iso(start), p_to=_iso(end))

    def future_curve(self, root: str = "DI1",
                     trade_date: Datish = None) -> List[Dict[str, Any]]:
        """Every outright contract of one root on one B3 session, nearest first.

            silo.future_curve()                          # DI1, the newest session
            silo.future_curve(trade_date="2026-09-25")
            silo.future_curve("DOL")                     # or "WDO"

        `root` is DI1, DOL or WDO; any other raises a `SiloError` (22023).
        DI1 is QUOTED IN RATE: settlement_rate and the open/low/high/avg/close
        columns are % a.a. on 252 business days, settlement_price is the PU.
        DOL and WDO (the mini) are QUOTED IN PRICE, BRL per USD 1,000: their
        quote columns and settlement_price are that price as published, and
        settlement_rate is None where B3 prints none. contract_month is read
        from the ticker with B3's month letters. From 2018-01-02 (B3 Price
        Report); a date with no session returns [].
        """
        return self.rpc("future_curve", p_root=root, p_trade_date=_iso(trade_date))

    def future_series(self, ticker: str, start: Datish = None,
                      end: Datish = None) -> List[Dict[str, Any]]:
        """One DI1, DOL or WDO contract through time, oldest session first.

            silo.future_series("DI1F27", start="2026-01-01")
            silo.future_series("DOLF27", start="2026-01-01")

        The same columns, and the same per-root units, as `future_curve`. Nothing is rolled into a
        continuous series: constant maturities are B3's own curve (`curve`,
        `curve_history`). A malformed code is a `SiloError` (22023). Default
        window 12 months.
        """
        return self.rpc(
            "future_series", p_ticker=ticker, p_from=_iso(start), p_to=_iso(end),
        )

    def future_nth_series(self, root: str, rank: int = 1, start: Datish = None,
                          end: Datish = None) -> List[Dict[str, Any]]:
        """The Nth nearest DI1, DOL or WDO contract through time, oldest first.

            silo.future_nth_series("DOL", rank=2, start="2026-01-01")

        On each session rank 1 is the nearest contract still alive (the
        contract of the session's own month is left out). Each row is that
        contract's published row, with its ticker: nothing is adjusted, so the
        price jumps at each roll. Same columns as `future_series`. Default
        window 12 months.
        """
        return self.rpc(
            "future_nth_series", p_root=root, p_rank=rank,
            p_from=_iso(start), p_to=_iso(end),
        )

    def treasury_direct(self, title: Optional[str] = None, maturity: Datish = None,
                        start: Datish = None, end: Datish = None) -> List[Dict[str, Any]]:
        """Tesouro Direto posted rates and prices per title, newest base date first.

            silo.treasury_direct()                                # every title, newest date
            silo.treasury_direct("Tesouro IPCA+", "2035-05-15", start="2026-01-01")

        Tesouro Nacional open data under ODbL 1.0: credit Tesouro Nacional when
        you reuse it. Rates are posted retail quotes in % a year, not trades;
        a NULL price is a side not on sale. Refuses above 1000 rows.
        """
        return self.rpc(
            "treasury_direct", p_title=title, p_maturity=_iso(maturity),
            p_from=_iso(start), p_to=_iso(end),
        )

    def curve(self, curve: str = "PRE",
              trade_date: Datish = None) -> List[Dict[str, Any]]:
        """One B3 reference curve on one session, every vertex as published.

            silo.curve()                      # PRE, the newest session
            silo.curve("DPL", "2026-09-25")   # the clean IPCA coupon

        PRE (DI x pré) and DPL (real, IPCA) compound on 252 business days;
        DOC (onshore dollar coupon) is LINEAR on 360 calendar days — read
        `rate_basis`. Past the last anchoring contract B3 extrapolates, so the
        long vertices are not prices. From 2008-01-02.
        """
        return self.rpc("curve", p_curve=curve, p_trade_date=_iso(trade_date))

    def curve_history(self, curve: str, tenor_days: int, start: Datish = None,
                      end: Datish = None) -> List[Dict[str, Any]]:
        """One of B3's FIXED vertices of a curve through time, oldest first.

            silo.curve_history("PRE", 360)
            silo.curve_history("DOC", 720, start="2020-01-01")

        `tenor_days` is the vertex's nominal tenor (30, 90, 360, 720 …);
        any other tenor is a `SiloError` (22023) listing the fixed ones —
        interpolate from `curve` in the notebook instead. Default window 12
        months.
        """
        return self.rpc(
            "curve_history", p_curve=curve, p_tenor_days=tenor_days, p_from=_iso(start),
            p_to=_iso(end),
        )

    # -- typed views (GET resources, not functions) --------------------------

    #: The thirteen published views. PostgREST serves these as filterable
    #: resources, so they take horizontal filters (`cd_ativo=eq.PETR4`) and
    #: `select`/`order`/`limit` rather than positional arguments.
    #:
    #: The last five are the B3 securities-lending and investor-flow group.
    #: They were granted to anon/authenticated and answering on the publishable
    #: key well before they were listed here, which meant `view()` refused them
    #: as unknown and nothing in this client could reach them. Each has a named
    #: wrapper below carrying the caveat that makes it readable.
    VIEWS = (
        "quotes", "equities", "bdrs", "units", "fund_quotas",
        "cash_securities", "auctions", "funds",
        "short_interest", "short_interest_by_sector", "lending_trades",
        "lending_participants", "investor_flow",
        "di_settlement", "reference_rate", "ptax_daily",
    )

    def view(self, name: str, **filters: Any) -> List[Dict[str, Any]]:
        """Read one of the typed views — one page.

            client.view("equities", cd_ativo="eq.PETR4", limit=10)
            client.view("funds", entity_type="eq.fidc", order="cnpj.asc",
                        limit=1000, offset=1000)          # page two

        Filter syntax is PostgREST's own, passed through verbatim — the SDK
        does not invent a query language over it.

        Views are the one surface that pages, so the truncation rule bends
        here and nowhere else: with an explicit `limit` or `offset` you asked
        for a page and get that page, whatever the total. Without either, a
        response that hits the server's 1000-row cap raises `SiloTruncated`
        exactly as a function call would — the registry is large, and a
        1000-row `funds` view with no `limit` is a silent cut, not a result.
        Use :meth:`view_all` to walk every page.
        """
        if name not in self.VIEWS:
            raise ValueError(f"unknown view {name!r}; served views are {list(self.VIEWS)}")
        paged = "limit" in filters or "offset" in filters
        rows, _ = self._get(name, filters, page=paged)
        return rows

    def view_all(self, name: str, page_size: int = SERVER_ROW_CAP,
                 **filters: Any) -> List[Dict[str, Any]]:
        """Every row of a view, paged with limit/offset until the server runs out.

            fidcs = client.view_all("funds", entity_type="eq.fidc",
                                    order="cnpj.asc",
                                    select="cnpj,fund_name,first_period,last_period")

        `order` is REQUIRED: offset paging without a total order is not
        stable, and an unstable page boundary duplicates one row and drops
        another with nothing to say so — which is fabrication by omission.
        `page_size` is clamped to the server's 1000-row cap (a larger limit is
        silently reduced server-side anyway). Stops when a page comes back
        short, or when Content-Range says the total has been reached.
        """
        return list(self.iter_view(name, page_size=page_size, **filters))

    # -- B3 securities lending and investor flow -----------------------------
    #
    # Five named wrappers over `view`, so these endpoints are reachable by name
    # and their traps arrive with them. Filters stay PostgREST's own syntax,
    # passed through verbatim like every other view — the SDK does not invent a
    # query language over them. Each returns ONE page; `view_all(name,
    # order=...)` walks every page.
    #
    # ALL FIVE ARE A RATCHET, and it is the only one in this warehouse. B3
    # keeps about 21 BUSINESS DAYS of the underlying tables and publishes no
    # archive, so the history begins at SILO's first capture and cannot be
    # extended backwards at any price. A short window here is the source's
    # retention, not a gap to go and fill; `coverage()` reports the real span
    # per endpoint and says the same thing in `notes`.

    def short_interest(self, **filters: Any) -> List[Dict[str, Any]]:
        """Short interest per (ticker, trade_date) from B3's lending book.

            silo.short_interest(ticker="eq.PETR4", order="trade_date.desc")
            silo.short_interest(trade_date="eq.2026-09-16",
                                float_basis="eq.index_free_float",
                                order="pct_float.desc", limit=25)

        **`pct_float` is two different metrics and `float_basis` says which one
        you have.** `index_free_float` is B3's published free float and exists
        for index constituents only; `shares_outstanding` is capital social, a
        LARGER denominator that yields a SMALLER percentage for the same
        position. They are not comparable, so any ranking or cross-section on
        `pct_float` must filter to ONE basis first — otherwise it sorts index
        members against non-members on an axis they do not share.
        `float_denominator` carries the number actually used.

        `pct_float` and `days_to_cover` are NULL — never 0 — when the
        denominator is missing or the name did not trade in the window. A short
        position in an untraded name is uncoverable, not instantly coverable.
        Rates are percentage points a.a. See the ratchet note above.
        """
        return self.view("short_interest", **filters)

    def short_interest_by_sector(self, **filters: Any) -> List[Dict[str, Any]]:
        """The same short book aggregated by B3 top-level sector, per session.

            silo.short_interest_by_sector(trade_date="eq.2026-09-16",
                                          order="short_value.desc")

        Tickers B3 publishes no sector for — ETFs, BDRs, anything outside the
        index portfolios — are bucketed as ``Não classificado`` rather than
        dropped, so the sectors sum to the whole book and the unclassified
        share is visible instead of silently missing. `short_value_equities`
        restricts to SHARES and UNIT for the single-name view, which is what
        you want if the unclassified bucket would otherwise dominate.
        See the ratchet note above.
        """
        return self.view("short_interest_by_sector", **filters)

    def lending_trades(self, **filters: Any) -> List[Dict[str, Any]]:
        """Daily lending activity per ticker, computed from the trade tape.

            silo.lending_trades(ticker="eq.PETR4", order="trade_date.desc")

        `rate_pct` is QUANTITY-weighted. B3's own published average weights by
        the NUMBER OF TRADES, so the two diverge where one broker does many
        small trades away from the size-weighted middle (measured 2026-09-10
        across 569 tickers: mean absolute difference 0.037pp, max 3.81pp).
        Neither is wrong and this one does not replace B3's — they answer
        different questions.

        `lender_brokers` / `borrower_brokers` count DISTINCT BROKERAGES, not
        owners, and `internal_trades` counts trades one broker crossed with
        itself — about three quarters of the tape. See
        :meth:`lending_participants` and the ratchet note above.
        """
        return self.view("lending_trades", **filters)

    def lending_participants(self, **filters: Any) -> List[Dict[str, Any]]:
        """Per (ticker, session, brokerage) lending flow: lent, borrowed, net.

            silo.lending_participants(ticker="eq.PETR4",
                                      trade_date="eq.2026-09-16",
                                      order="quantity_borrowed.desc")

        **`broker_code` / `broker_name` identify the B3 PARTICIPANT
        intermediating the trade, never the beneficial owner.** B3 names ~33
        participants in a whole session and about three quarters of trades
        carry the same code on both legs (32,197 of 43,165 on 2026-09-10) — a
        broker crossing its own client book. A large `quantity_borrowed`
        through a broker is its CLIENTS' position, not a view that broker took,
        and "the biggest short" read off this view is a statement about order
        routing.

        `internal_legs` / `internal_qty` are what tell the two apart: a high
        internal share is client churn, a low one is flow that actually crossed
        the market. They sit beside the totals rather than being netted away,
        because dropping them makes the remainder look like conviction and
        keeping them silently makes churn look like demand. See the ratchet
        note above.
        """
        return self.view("lending_participants", **filters)

    def investor_flow(self, **filters: Any) -> List[Dict[str, Any]]:
        """Daily buy/sell/net flow by investor type, in R$ THOUSANDS.

            silo.investor_flow(investor_type="eq.Investidor Estrangeiro",
                               reference_date="gte.2026-09-01",
                               order="reference_date.asc")

        **These are a FIRST DIFFERENCE, not a published daily series.** B3
        publishes investor participation as a MONTH-TO-DATE CUMULATIVE snapshot
        with a T+2 lag; the daily figures are consecutive snapshots subtracted
        WITHIN one month, and the difference deliberately never reaches across
        a month boundary — doing so would report a whole month as one day's
        flow.

        **Check `flow_basis` on every row before using it.** ``delta`` is a real
        one-session difference; ``month_open`` is the month's first session,
        where the MTD total IS the day; ``unknown_opening_snapshot`` is a row
        whose predecessor SILO does not hold, and it carries NULL flows BY
        CONSTRUCTION — never read, fill or sum those as zeros. The cumulative
        figures stay on `mtd_buy_value_thousands` /
        `mtd_sell_value_thousands`, so the difference can be checked against
        the published snapshot rather than trusted. See the ratchet note above.
        """
        return self.view("investor_flow", **filters)

    def iter_view(self, name: str, page_size: int = SERVER_ROW_CAP,
                  **filters: Any) -> Iterator[Dict[str, Any]]:
        """:meth:`view_all` as a generator — same contract, row by row."""
        if name not in self.VIEWS:
            raise ValueError(f"unknown view {name!r}; served views are {list(self.VIEWS)}")
        if "limit" in filters or "offset" in filters:
            raise ValueError(
                "view_all/iter_view page for you; pass page_size instead of "
                "limit, and no offset. Use view() for one explicit page."
            )
        if not filters.get("order"):
            raise ValueError(
                "view_all/iter_view need an `order` (e.g. order='cnpj.asc'): "
                "offset paging without a total order can duplicate or drop rows "
                "at page boundaries without saying so"
            )
        size = max(1, min(int(page_size), SERVER_ROW_CAP))
        offset = 0
        while True:
            rows, total = self._get(
                name, {**filters, "limit": size, "offset": offset}, page=True,
            )
            for row in rows:
                yield row
            offset += len(rows)
            if len(rows) < size:
                return
            if total is not None and offset >= total:
                return

    # -- the primitive ------------------------------------------------------

    def _panel_body(self, ids, metrics, start, end, freq, entity_type,
                    min_nav, min_months) -> Dict[str, Any]:
        # Normalise FIRST: a bare string is one id / one metric, never its
        # characters (see _as_list). Validation then runs on the real names,
        # so `metrics="clse"` reports that metric as unknown instead of
        # reporting five unknown letters.
        ids, metrics = _as_list(ids), _as_list(metrics)
        known = set(self.catalog()["metrics"].keys())
        bad = [m for m in metrics if m not in known]
        if bad:
            raise ValueError(
                f"unknown metric(s) {bad}; the catalog serves {sorted(known)}"
            )
        if not ids and not entity_type:
            raise ValueError(
                "pass ids, or entity_type= to walk a whole family (universe "
                "mode, signed-in callers only)"
            )
        return {
            "p_ids": ids, "p_metrics": metrics,
            "p_from": _iso(start), "p_to": _iso(end), "p_freq": freq,
            "p_entity_type": entity_type, "p_min_nav": min_nav,
            "p_min_months": min_months,
        }

    @staticmethod
    def _pivot(rows: List[Dict[str, Any]], entity_type: Optional[str]):
        try:
            # Deferred, not optional: pandas is a hard dependency (pyproject),
            # so this only keeps `import silo_client` cheap for the callers who
            # never pivot. Reaching the handler means a broken environment, not
            # a missing extra.
            import pandas as pd
        except ImportError as exc:  # pragma: no cover - exercised by hand
            raise ImportError(
                "panel(wide=True) needs pandas, which silo-client depends on. "
                "It is missing, so the install is broken — reinstall with "
                "`pip install --force-reinstall silo-client`. To work without "
                "it meanwhile, call panel(..., wide=False) for the long "
                "(id, date, metric, value) rows this pivots."
            ) from exc

        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        # The server's grain is (id, asset_class, date, metric): a CNPJ that
        # files under two families (fi + fidc) comes back twice per month.
        # Averaging or "first"-picking those silently would hand back a
        # vehicle that does not exist — refuse and say how to disambiguate.
        dup = df.duplicated(["date", "id", "metric"], keep=False)
        if dup.any():
            offenders = sorted(df.loc[dup, "id"].unique().tolist())
            raise ValueError(
                f"panel is not unique on (id, date, metric): {offenders} file "
                "under more than one asset_class in the window. Pass "
                "entity_type='fi'|'fidc'|... to keep one family, or use "
                "wide=False and keep asset_class in your own pivot key."
            )
        return df.pivot_table(
            index="date", columns=["id", "metric"], values="value",
            aggfunc="first",  # the grain is unique (checked above); never averages
        ).sort_index()

    def panel(
        self,
        ids: Listish,
        metrics: Listish = ("close", "nav"),
        start: Datish = None,
        end: Datish = None,
        freq: str = "month",
        wide: bool = True,
        entity_type: Optional[str] = None,
        min_nav: Optional[float] = None,
        min_months: Optional[int] = None,
    ):
        """The (id, date, metric, value) panel — the API's one primitive.

        `ids` and `metrics` each take one bare string or any sequence of them:
        `panel("PETR4", "close")` and `panel(["PETR4"], ["close"])` are the
        same call.

        Whole-result mode: the server REFUSES (`SiloOverCap`) a window that
        would exceed one 1000-row page rather than trim it. Use
        `iter_panel` / `panel_all` to page, or narrow the request.

        Metric names are validated against the live catalog so a typo fails
        HERE, loudly, instead of returning an empty panel that looks like
        missing data. `end=None` keeps the server's honest window for fund
        metrics. `entity_type` keeps one fund family (a CNPJ can file under
        two). `ids=None` with `entity_type` is universe mode: the family's
        funds, optionally filtered by `min_nav` (latest NAV, BRL) and
        `min_months` (non-null observations of the first metric); signed-in
        callers only. wide=True pivots to a DataFrame with (date) index and
        (id, metric) columns; missing observations stay NaN — never filled —
        and a duplicate (id, date, metric) raises instead of being averaged.
        """
        rows = self._rpc("panel", self._panel_body(
            ids, metrics, start, end, freq, entity_type, min_nav, min_months,
        ))
        if not wide:
            return rows
        return self._pivot(rows, entity_type)

    def iter_panel(
        self,
        ids: Listish = None,
        metrics: Listish = ("close", "nav"),
        start: Datish = None,
        end: Datish = None,
        freq: str = "month",
        entity_type: Optional[str] = None,
        min_nav: Optional[float] = None,
        min_months: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        """Every panel row, paged with the server's cursor (`p_after`).

        Page 1 is `p_after=''`; each next page is the last row's
        `date|id|metric|asset_class`. A page shorter than the 1000-row cap is
        the last one — nothing is ever cut. Rows arrive ordered by
        (date, id, metric, asset_class).
        """
        body = self._panel_body(ids, metrics, start, end, freq, entity_type,
                                min_nav, min_months)
        yield from self._iter_after(
            "panel",
            body,
            lambda last: f"{last['date']}|{last['id']}|{last['metric']}|{last.get('asset_class') or ''}",
        )

    def panel_all(
        self,
        ids: Listish = None,
        metrics: Listish = ("close", "nav"),
        start: Datish = None,
        end: Datish = None,
        freq: str = "month",
        wide: bool = False,
        entity_type: Optional[str] = None,
        min_nav: Optional[float] = None,
        min_months: Optional[int] = None,
    ):
        """`list(iter_panel(...))`, optionally pivoted wide (same duplicate
        guard as `panel`). The way to pull a whole family: `panel_all(None,
        ["delinquency", "nav"], entity_type="fidc", min_months=12)`."""
        rows = list(self.iter_panel(ids, metrics, start, end, freq,
                                    entity_type, min_nav, min_months))
        if not wide:
            return rows
        return self._pivot(rows, entity_type)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "SiloClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
