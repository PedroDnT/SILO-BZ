"""Check live API v2 reads and access gates.

    python scripts/smoke_api_v2.py                  # standard operations
    python scripts/smoke_api_v2.py --scope session  # seven session-only POSTs
    python scripts/smoke_api_v2.py --scope all      # both sets
    python scripts/smoke_api_v2.py --only /fidc/    # one group in the selected scope
    python scripts/smoke_api_v2.py --list           # preview calls, send nothing

The gateway registries operations.json and signed_reads.json define the
inventory. Every path needs a bounded case, checked offline before any call.
Set SILO_TOKEN privately to a user session to exercise signed reads.

For every operation the script checks:

  1. HTTP 200 and a JSON envelope: `data` is a list, `meta` is an object;
  2. meta.tier: "anonymous" with no token, else the --expect-tier value
     (any signed-in tier when --expect-tier is not given);
  3. the RateLimit-Limit header is a positive integer;
  4. at least one row, unless the case says empty is a correct answer.

Without a token, standard screens and portfolio reads must return 403
forbidden_for_tier. Session-only POSTs must return 401 unauthorized. With
a user session, verify the signed route, endpoint and nonempty sample.
The script retries one 504 and reports it. It never follows redirects.
For live checks, `--expect-tier` requires `SILO_TOKEN` and `--only` must
match at least one operation.

Anonymous calls are rate limited (10 per minute at the time of writing). On a
429 the script waits for Retry-After and tries again, so an anonymous run of
every operation takes several minutes. A signed-in run is faster.

Read-only: every call is a GET or a POST that only reads. Stdlib only.
Exit 1 when any operation fails.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = ROOT / "supabase/functions/silo-api/operations.json"
SIGNED_READS = OPERATIONS.with_name("signed_reads.json")
DEFAULT_BASE = "https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-api/v2"

# Real identifiers, picked from production on 2026-11-30.
FUND = "00322699000106"  # a fund that files CDA holdings and debentures
FIDC = "05754060000113"  # a FIDC that files tranches, aging, cedentes and sacados
FII = "07122725000100"  # a FII that files its properties and FNET documents
PERFIL_FUND = "05943661000174"  # an FI fund that files its monthly investor profile (checked 2026-12-01)
RJ_PROCESS = "00010288220268160159"  # retained notice published 2026-10-16
# Pin both ends. Open-ended probes grow beyond the anonymous three-month window.
WINDOW = {"from": "2026-11-01", "to": "2026-11-30"}

# config.ts: these resources answer 403 forbidden_for_tier to the anonymous tier.
SIGNED_IN_ONLY = {"screens", "portfolio"}


@dataclass(frozen=True)
class Case:
    params: dict[str, Any] = field(default_factory=dict)
    body: dict[str, Any] | None = None
    empty_ok: bool = False  # True when no rows is a correct answer for these inputs


# Pin both ends of each daily credit window. Session POSTs accept no query
# parameters on the first page, including the standard ?limit=1.
CREDIT = {"code": "AEGE17", "from": "2026-10-02", "to": "2026-10-08"}
SESSION_CASES = {
    "/funds/class-statistics": Case(body={"from": "2026-10-01", "to": "2026-10-31", "level": "category"}),
    "/funds/class-return-distribution": Case(body={
        "classe_anbima": "MULTIMERCADO - ESTRATÉGIA - LIVRE", "fundo_cotas": "S", "month": "2026-10-01",
    }),
    "/prices/credit-implied-rate": Case(body=CREDIT),
    "/prices/credit-market-history": Case(body=CREDIT),
    "/prices/credit-market-sessions": Case(body={"from": CREDIT["from"], "to": CREDIT["to"]}),
    "/fidc/subordination": Case(body={
        "cnpjs": [FIDC], "date_from": "2026-10-01", "date_to": "2026-10-31",
    }),
    "/portfolio/credit-returns": Case(body={"codes": ["25L3104624"], "end_month": "2026-10-01"}),
}

# Standard probes request limit=1.
CASES: dict[str, Case] = {
    "/search/any": Case({"q": "PETR4"}),
    "/search/company": Case({"q": "PETR4"}),
    "/search/fund": Case({"q": FUND}),
    "/search/universe": Case(),
    "/prices/history": Case({"ticker": "PETR4", **WINDOW}),
    "/prices/latest": Case({"ticker": "PETR4"}),
    "/prices/session": Case({"ticker": "PETR4"}),
    "/prices/index": Case({"index": "IBOV", **WINDOW}),
    "/prices/forward": Case({"ticker": "IMAB11", **WINDOW}),  # FORWARD segment only
    "/prices/risk": Case({"ticker": "ITUB4"}),
    "/statements/all": Case({"identifier": "PETR4"}),
    "/statements/income": Case({"identifier": "PETR4"}),
    "/statements/balance": Case({"identifier": "PETR4"}),
    "/statements/cashflow": Case({"identifier": "PETR4"}),
    "/statements/headline": Case({"identifier": "PETR4"}),
    "/statements/versions": Case({"identifier": "PETR4"}),
    "/statements/shares": Case({"identifier": "PETR4"}),
    "/statements/free-float": Case({"identifier": "PETR4"}),
    "/statements/debt-issues": Case({"identifier": "PETR4"}),
    "/statements/governance": Case({"identifier": "PETR4", "section": "board"}),
    "/statements/bank": Case({"identifier": "28195667", "report": "1"}),
    "/funds/profile": Case({"cnpj": FUND}),
    "/funds/nav": Case({"cnpj": FUND, **WINDOW}),
    "/funds/holdings": Case({"cnpj": FUND}),
    "/funds/debentures": Case({"cnpj": FUND}),
    "/funds/properties": Case({"cnpj": FII}),
    "/funds/investors": Case({"cnpj": PERFIL_FUND}),
    "/funds/performance": Case({"cnpj": FUND}),
    "/funds/scorecard": Case({"category": "Ações"}),
    "/fidc/portfolio": Case({"cnpj": FIDC}),
    "/fidc/tranches": Case({"cnpj": FIDC}),
    "/fidc/aging": Case({"cnpj": FIDC}),
    "/fidc/cedentes": Case({"cnpj": FIDC}),
    "/fidc/sacados": Case({"cnpj": FIDC}),
    "/derivatives/chain": Case({"prefix": "PETRA"}),
    "/derivatives/history": Case({"ticker": "PETRA104"}),
    "/derivatives/exercises": Case({"prefix": "PETR", **WINDOW}),
    "/derivatives/termo": Case({"ticker": "PETR4", **WINDOW}, empty_ok=True),
    "/derivatives/futures": Case({"ticker": "DI1F27", **WINDOW}),
    "/derivatives/futures-nth": Case({"root": "DOL", "rank": 2, **WINDOW}),
    "/derivatives/futures-curve": Case({"root": "DI1"}),
    "/derivatives/di-settlement": Case({"ticker": "DI1F27", **WINDOW}),
    "/curves/snapshot": Case(),
    "/curves/history": Case(WINDOW),
    "/curves/vertices": Case(),
    "/curves/treasury": Case({"title": "Tesouro IPCA+", **WINDOW}),
    "/macro/series": Case({"series": "CDI", **WINDOW}),
    "/macro/inflation": Case({"series": "IPCA", "from": "2026-01-01"}),
    "/macro/inflation-items": Case({"from": "2026-01-01"}),
    "/macro/fx": Case(WINDOW),
    "/macro/expectations": Case({"indicator": "IPCA", **WINDOW}),
    "/positioning/short-interest": Case({"ticker": "PETR4", **WINDOW}),
    "/positioning/short-by-sector": Case(WINDOW),
    "/positioning/lending": Case({"ticker": "PETR4", **WINDOW}),
    "/positioning/lending-brokers": Case({"ticker": "PETR4", **WINDOW}),
    "/positioning/investor-flow": Case(WINDOW),
    "/positioning/insiders": Case({"identifier": "PETR4"}),
    "/events/company": Case({"identifier": "PETR4"}),
    "/events/fund": Case({"cnpj": FII}),  # FNET documents: FIIs file them
    "/events/restatements": Case({"cnpj": FUND}, empty_ok=True),
    "/events/restatement-diff": Case({"cnpj": FUND}, empty_ok=True),
    "/events/judicial-recovery": Case(),
    "/events/dividends": Case({"identifier": "PETR4"}),
    "/events/legal-fiscal-pulse": Case({"cnpj_or_root_or_process": RJ_PROCESS}),
    "/events/rj-cases": Case({"process_number": RJ_PROCESS, "from": "2026-10-01", "to": "2026-10-16"}),
    "/screens/list": Case(),
    "/screens/captive-vehicles": Case(),
    # Narrow the candidate set in SQL. A small HTTP limit alone cannot
    # make a screen with over 1,000 qualifying rows fit its database page.
    "/screens/delinquency-drivers": Case({"driver": "consistent_worsening"}),
    "/screens/dormant-funds": Case({"dormancy": "parked_capital", "min_nav": 1000000000}),
    "/screens/dormant-trend": Case({"history_months": 3}),
    "/screens/evergreen-aging": Case(),
    "/screens/late-filers": Case({"months": 3, "family": "fii", "min_late": 1}),
    "/screens/overdue-securit": Case({"min_volume": 10000000}),
    "/screens/restatements": Case({"months": 2, "min_restatements": 2}),
    "/screens/silent-filers": Case(),
    "/screens/zombie-growth": Case(),
    "/screens/forced-sellers": Case({"asset_type": "debenture"}, empty_ok=True),
    "/screens/mark-dispersion": Case({"asset_type": "debenture", "basis": "peer_median", "min_dispersion_bps": 2000}),
    "/screens/carveout-radar": Case({"focus": "fnet", "days_back": 7}),
    "/panel/panel": Case({"identifiers": "PETR4", **WINDOW}),
    "/portfolio/resolve": Case(body={"cnpjs": [FUND], "names": [None]}),
    "/portfolio/fees": Case(body={"cnpjs": [FUND]}),
    "/portfolio/fee-peers": Case(body={"cnpjs": [FUND]}),
    "/portfolio/lookthrough": Case(body={"cnpjs": [FUND]}),
    "/portfolio/movement": Case(body={"cnpjs": [FUND]}),
    "/portfolio/instruments": Case(body={"codes": ["CRA0260025T"]}),
    "/portfolio/fund-terms": Case(body={"cnpjs": [FUND]}),
    "/portfolio/equivalents": Case(body={"classes": ["Renda Fixa"]}),
    "/portfolio/debenture-returns": Case({"month": "2026-08-31"}, body={"tickers": ["VALE18"]}),
    "/coverage/freshness": Case(),
    "/coverage/metrics": Case(),
    "/coverage/catalog": Case(),
    **SESSION_CASES,
}


def load_operations() -> list[dict[str, Any]]:
    operations = json.loads(OPERATIONS.read_text())
    for name, spec in json.loads(SIGNED_READS.read_text()).items():
        operations.append({
            "path": "/" + name, "resource": name.split("/")[0], "method": "POST",
            "parameters": [], "body": [{"name": key} for key in spec["fields"]],
            "required": spec["required"], "session_endpoint": spec["endpoint"],
        })
    return operations


def check_cases(operations: list[dict[str, Any]]) -> list[str]:
    """Return the problems between CASES and the gateway registries (empty when they agree)."""
    problems = []
    paths = {o["path"] for o in operations}
    if len(paths) != len(operations):
        problems.append("a path appears more than once in the gateway registries")
    for path in sorted(paths - CASES.keys()):
        problems.append(f"{path}: operation has no case in CASES")
    for path in sorted(CASES.keys() - paths):
        problems.append(f"{path}: case for an operation that does not exist")
    for op in operations:
        case = CASES.get(op["path"])
        if case is None:
            continue
        if ("session_endpoint" in op) != (op["path"] in SESSION_CASES):
            problems.append(f"{op['path']}: case and registry disagree about user sessions")
        for name in op.get("required", []):
            if name not in (case.body or {}):
                problems.append(f"{op['path']}: required body field {name} missing")
        names = {p["name"] for p in op["parameters"]}
        body_names = {b["name"] for b in op["body"]}
        for name in case.params:
            if name not in names:
                problems.append(f"{op['path']}: unknown parameter {name}")
        for name in (case.body or {}):
            if name not in body_names:
                problems.append(f"{op['path']}: unknown body field {name}")
        for p in op["parameters"]:
            if p["required"] and p["name"] not in case.params:
                problems.append(f"{op['path']}: required parameter {p['name']} missing")
        if op["method"] == "POST" and case.body is None:
            problems.append(f"{op['path']}: POST operation needs a body")
        if op["method"] == "GET" and case.body is not None:
            problems.append(f"{op['path']}: GET operation takes no body")
    return problems


def request_url(base: str, path: str, case: Case) -> str:
    if path in SESSION_CASES:
        return base.rstrip("/") + path
    params = {"limit": 1, **case.params}
    return base.rstrip("/") + path + "?" + urllib.parse.urlencode(params)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect must never receive the original request's Bearer token."""

    def redirect_request(self, *args, **kwargs):
        return None


def call(url: str, method: str, body: dict[str, Any] | None, token: str | None,
         timeout: float, retries: int) -> tuple[int, dict[str, str], bytes, float]:
    headers = {"Accept": "application/json", "User-Agent": "silo-smoke-v2"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    opener = urllib.request.build_opener(_NoRedirect())
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        start = time.monotonic()
        try:
            with opener.open(req, timeout=timeout) as resp:
                status, hdrs, raw = resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as err:
            with err:
                status, hdrs, raw = err.code, dict(err.headers), err.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            # Keep the other reads testable without logging request details.
            return 0, {}, b'{"error":{"code":"transport_error"}}', time.monotonic() - start
        elapsed = time.monotonic() - start
        if status == 429 and attempt < retries:
            hint = hdrs.get("Retry-After") or hdrs.get("retry-after") or ""
            wait = min(max(int(hint), 1), 120) if hint.isdecimal() else 60
            print(f"    429, waiting {wait}s", flush=True)
            time.sleep(wait)
            continue
        return status, {k.lower(): v for k, v in hdrs.items()}, raw, elapsed
    raise AssertionError("unreachable")


def judge(status: int, headers: dict[str, str], raw: bytes, case: Case,
          expect_tier: str | None, token: bool,
          signed_in_only: bool = False, session_op: dict[str, Any] | None = None) -> tuple[list[str], int, str | None]:
    """Return (problems, rows, tier)."""
    problems: list[str] = []
    try:
        payload = json.loads(raw)
    except ValueError:
        return [f"HTTP {status}, body is not JSON"], 0, None
    err = payload.get("error") if isinstance(payload, dict) else None
    code = err.get("code") if isinstance(err, dict) else None
    if not token and (session_op or signed_in_only):
        expected = (401, "unauthorized") if session_op else (403, "forbidden_for_tier")
        if (status, code) == expected:
            return [], 0, None
        return [f"HTTP {status} {code}: expected {expected[0]} {expected[1]} with no token"], 0, None
    if status != 200:
        return [f"HTTP {status} {code}" if status else "transport error"], 0, None
    data = payload.get("data") if isinstance(payload, dict) else None
    meta = payload.get("meta") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        problems.append("data is not a list")
        data = []
    if not isinstance(meta, dict):
        problems.append("meta is not an object")
        meta = {}
    tier = meta.get("tier")
    if not isinstance(tier, str):
        tier = None
    if session_op:
        if tier not in ("signed_in", "pro"):
            problems.append("expected a user session")
        if (meta.get("source") != "/v2" + session_op["path"]
                or meta.get("endpoint") != "api." + session_op["session_endpoint"]):
            problems.append("unexpected signed operation or endpoint")
        if any(not isinstance(row, dict) or not row for row in data):
            problems.append("invalid session row")
    if not token and tier != "anonymous":
        problems.append(f"tier {tier!r}, expected 'anonymous' with no token")
    elif token and expect_tier and tier != expect_tier:
        problems.append(f"tier {tier!r}, expected {expect_tier!r}")
    elif token and not expect_tier and tier not in ("signed_in", "pro"):
        problems.append(f"token sent but tier is {tier!r} (expired or invalid token?)")
    limit = headers.get("ratelimit-limit", "")
    if not (limit.isdigit() and int(limit) > 0):
        problems.append(f"RateLimit-Limit header missing or bad: {limit!r}")
    if not data and not case.empty_ok:
        problems.append("no rows")
    return problems, len(data), tier


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", default=os.environ.get("SILO_API_BASE", DEFAULT_BASE))
    ap.add_argument("--scope", choices=("standard", "session", "all"), default="standard",
                    help="standard operations (default), user-session POSTs, or both")
    ap.add_argument("--only", help="run only operation paths that contain this text, e.g. /fidc/")
    ap.add_argument("--expect-tier", choices=("anonymous", "signed_in", "pro"),
                    help="tier meta must report with a caller token")
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--retries", type=int, default=3, help="retries after a 429")
    ap.add_argument("--list", action="store_true", help="print the calls and exit")
    args = ap.parse_args(argv)
    token = os.environ.get("SILO_TOKEN") or None

    operations = load_operations()
    problems = check_cases(operations)
    if problems:
        print("CASES does not match the gateway registries:")
        print("\n".join("  " + p for p in problems))
        return 1
    if args.scope != "all":
        operations = [o for o in operations if ("session_endpoint" in o) == (args.scope == "session")]
    if args.only:
        operations = [o for o in operations if args.only in o["path"]]

    if args.list:
        for op in operations:
            case = CASES[op["path"]]
            line = f"{op['method']:4} {request_url(args.base, op['path'], case)}"
            print(line + (f"  {json.dumps(case.body)}" if case.body else ""))
        return 0

    if args.expect_tier and not token:
        ap.error("--expect-tier requires SILO_TOKEN")
    if not operations:
        ap.error("--only did not match any API v2 operation")

    who = "with SILO_TOKEN" if token else "anonymous (set SILO_TOKEN for your tier)"
    print(f"{len(operations)} operations against {args.base}, {who}\n")
    failed, tiers, limits = [], set(), set()
    for op in operations:
        case = CASES[op["path"]]
        url = request_url(args.base, op["path"], case)
        status, headers, raw, elapsed = call(url, op["method"], case.body, token,
                                             args.timeout, args.retries)
        note = ""
        if status == 504:
            status, headers, raw, elapsed = call(url, op["method"], case.body, token,
                                                 args.timeout, args.retries)
            note = "  (504 twice)" if status == 504 else "  passed on retry after 504"
        issues, rows, tier = judge(status, headers, raw, case, args.expect_tier, bool(token),
                                   op["resource"] in SIGNED_IN_ONLY,
                                   op if "session_endpoint" in op else None)
        if tier:
            tiers.add(tier)
        if headers.get("ratelimit-limit"):
            limits.add(headers["ratelimit-limit"])
        mark = "FAIL" if issues else "ok  "
        print(f"{mark} {op['method']:4} {op['path']:32} {status} rows={rows} {elapsed:5.1f}s"
              + (f"  {'; '.join(issues)}" if issues else note), flush=True)
        if issues:
            failed.append(op["path"])

    print(f"\ntier seen: {', '.join(sorted(tiers)) or 'none'}; "
          f"RateLimit-Limit: {', '.join(sorted(limits)) or 'none'}")
    print(f"{len(operations) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
