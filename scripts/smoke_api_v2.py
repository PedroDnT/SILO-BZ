"""Call every live API v2 operation once and check the answer.

    python scripts/smoke_api_v2.py                      # anonymous tier
    SILO_TOKEN=<jwt> python scripts/smoke_api_v2.py     # your own tier
    python scripts/smoke_api_v2.py --only /fidc/        # one group
    python scripts/smoke_api_v2.py --list               # print the calls, send nothing

The operation list comes from supabase/functions/silo-api/operations.json, the
same file the gateway routes on, so a new operation without a case in CASES
fails here and in tests/test_smoke_api_v2.py. Cases use source-verified inputs
and check whether the deployed operation can return its documented envelope.

For every operation the script checks:

  1. HTTP 200 and a JSON envelope: `data` is a list, `meta` is an object;
  2. meta.tier: "anonymous" with no token, else the --expect-tier value
     (any signed-in tier when --expect-tier is not given);
  3. the RateLimit-Limit header is a positive integer;
  4. at least one row, unless the case says empty is a correct answer.

With no token, screens and portfolio must answer 403 forbidden_for_tier:
the anonymous tier does not get them (config.ts). A 504 is tried once more,
because a cold statement can pass the timeout on the second call; the line
then says "passed on retry after 504".

The token: sign in at https://silo-wev.vercel.app/signin and copy
the access token (it expires after about 1 hour). The script sends only
`Authorization: Bearer <token>`. It never prints the token.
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


# One case per operation path in operations.json. limit=1 is added to every call.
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
}


def load_operations() -> list[dict[str, Any]]:
    return json.loads(OPERATIONS.read_text())


def check_cases(operations: list[dict[str, Any]]) -> list[str]:
    """Return the problems between CASES and operations.json (empty when they agree)."""
    problems = []
    paths = {o["path"] for o in operations}
    for path in sorted(paths - CASES.keys()):
        problems.append(f"{path}: operation has no case in CASES")
    for path in sorted(CASES.keys() - paths):
        problems.append(f"{path}: case for an operation that does not exist")
    for op in operations:
        case = CASES.get(op["path"])
        if case is None:
            continue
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
    params = {"limit": 1, **case.params}
    return base.rstrip("/") + path + "?" + urllib.parse.urlencode(params)


def call(url: str, method: str, body: dict[str, Any] | None, token: str | None,
         timeout: float, retries: int) -> tuple[int, dict[str, str], bytes, float]:
    headers = {"Accept": "application/json", "User-Agent": "silo-smoke-v2"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        start = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status, hdrs, raw = resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as err:
            status, hdrs, raw = err.code, dict(err.headers), err.read()
        elapsed = time.monotonic() - start
        if status == 429 and attempt < retries:
            wait = int(hdrs.get("Retry-After") or hdrs.get("retry-after") or 60)
            print(f"    429, waiting {wait}s", flush=True)
            time.sleep(min(max(wait, 1), 120))
            continue
        return status, {k.lower(): v for k, v in hdrs.items()}, raw, elapsed
    raise AssertionError("unreachable")


def judge(status: int, headers: dict[str, str], raw: bytes, case: Case,
          expect_tier: str | None, token: bool,
          signed_in_only: bool = False) -> tuple[list[str], int, str | None]:
    """Return (problems, rows, tier)."""
    problems: list[str] = []
    try:
        payload = json.loads(raw)
    except ValueError:
        return [f"HTTP {status}, body is not JSON: {raw[:120]!r}"], 0, None
    if signed_in_only and not token:
        code = payload.get("error", {}).get("code") if isinstance(payload, dict) else None
        if status == 403 and code == "forbidden_for_tier":
            return [], 0, None
        return [f"HTTP {status} {code}: expected 403 forbidden_for_tier with no token"], 0, None
    if status != 200:
        err = payload.get("error", {}) if isinstance(payload, dict) else {}
        return [f"HTTP {status} {err.get('code')}: {str(err.get('message'))[:160]}"], 0, None
    data = payload.get("data") if isinstance(payload, dict) else None
    meta = payload.get("meta") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        problems.append("data is not a list")
        data = []
    if not isinstance(meta, dict):
        problems.append("meta is not an object")
        meta = {}
    tier = meta.get("tier")
    if not token and tier != "anonymous":
        problems.append(f"tier {tier!r}, expected 'anonymous' with no token")
    elif token and expect_tier and tier != expect_tier:
        problems.append(f"tier {tier!r}, expected {expect_tier!r}")
    elif token and not expect_tier and tier == "anonymous":
        problems.append("token sent but tier is 'anonymous' (expired or invalid token?)")
    limit = headers.get("ratelimit-limit", "")
    if not (limit.isdigit() and int(limit) > 0):
        problems.append(f"RateLimit-Limit header missing or bad: {limit!r}")
    if not data and not case.empty_ok:
        problems.append("no rows")
    return problems, len(data), tier


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", default=os.environ.get("SILO_API_BASE", DEFAULT_BASE))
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
        print("CASES does not match operations.json:")
        print("\n".join("  " + p for p in problems))
        return 1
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
                                   op["resource"] in SIGNED_IN_ONLY)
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
