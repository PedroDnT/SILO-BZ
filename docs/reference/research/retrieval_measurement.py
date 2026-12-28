"""Measure a research-sized retrieval on SILO's public interface (wayfinder #376).

Read-only. Set SILO_TOKEN to a Pro user session for complete long windows.

    pip install -e sdk/
    python docs/reference/research/retrieval_measurement.py [--workers 1] [--n 100] [--years 5]

Time HTTP requests through v2, including pagination. Report failures and
rate limits without logging request URLs, credentials or response bodies.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import local

import httpx

from silo_client import SiloClient, SiloError, SiloOverCap, SiloTimeout


def failure(exc: Exception) -> str:
    if isinstance(exc, SiloError):
        return f"{type(exc).__name__} (HTTP {exc.status})"
    return type(exc).__name__


def shift_years(day: dt.date, years: int) -> dt.date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # Feb 29 in a non-leap year
        return day.replace(year=day.year + years, day=28)


class Meter:
    """Counts every HTTP request the SDK makes, with status and latency."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.worker = local()

    @property
    def count(self) -> int:
        return getattr(self.worker, "requests", 0)

    def hook(self, client: SiloClient) -> None:
        http = client._http

        def on_request(req: httpx.Request) -> None:
            self.worker.requests = self.count + 1
            req.extensions["t0"] = time.perf_counter()

        def on_response(resp: httpx.Response) -> None:
            t0 = resp.request.extensions.get("t0", time.perf_counter())
            resp.read()
            self.calls.append({
                "path": resp.request.url.path.rsplit("/", 1)[-1],
                "status": resp.status_code,
                "ms": round((time.perf_counter() - t0) * 1000),
                "code": _error_code(resp),
            })

        http.event_hooks["request"].append(on_request)
        http.event_hooks["response"].append(on_response)


def _error_code(resp: httpx.Response) -> str | None:
    if resp.status_code < 400:
        return None
    try:
        error = resp.json().get("error")
        return error.get("code") if isinstance(error, dict) else None
    except (ValueError, AttributeError):
        return f"http{resp.status_code}"


def pick_universe(s: SiloClient, n: int) -> tuple[str, list[dict]]:
    """Rank standard lots on board 02 for the latest PETR4 trading date."""
    if s.rpc("my_tier") != "pro":
        raise ValueError("Set SILO_TOKEN to a Pro session to measure full research windows.")
    latest = s.quote_latest("PETR4")
    if not latest:
        raise ValueError("No current trading date for PETR4.")
    last = latest[0]["trade_date"]
    rows: list[dict] = []
    for kind in ("equity", "unit"):
        result = s.v2.get("prices/session", asset_class=kind, date=last,
                          board="02", fields="all").collect(max_pages=10)
        if result.incomplete or result.meta.get("tier") != "pro":
            raise ValueError(f"Cannot rank an incomplete {kind} session.")
        rows.extend(r for r in result.data if r["lot"] == "standard" and r["volume"] is not None)
    rows.sort(key=lambda r: (-r["volume"], r["ticker"]))
    if len(rows) < n:
        raise ValueError(f"Only {len(rows)} eligible tickers for a sample of {n}.")
    return last, rows[:n]


def one_ticker(s: SiloClient, meter: Meter, ticker: str, start: str, end: str) -> dict:
    before = meter.count
    t0 = time.perf_counter()
    try:
        rows = s.quote_history_all(ticker, start=start, end=end, fields=["close"])
        err = None
    except (SiloError, httpx.HTTPError) as e:
        rows, err = [], failure(e)
    dates = [r["trade_date"] for r in rows]
    return {
        "ticker": ticker, "rows": len(rows),
        "requests": meter.count - before,
        "first": min(dates) if dates else None, "last": max(dates) if dates else None,
        "dup_dates": len(dates) - len(set(dates)),
        "s": round(time.perf_counter() - t0, 2), "error": err,
    }


def quotes(s: SiloClient, meter: Meter, tickers: list[str], start: str, end: str, workers: int) -> dict:
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        per = list(ex.map(lambda t: one_ticker(s, meter, t, start, end), tickers))
    return {"workers": workers, "wall_s": round(time.perf_counter() - t0, 1),
            "rows": sum(p["rows"] for p in per),
            "errors": [p for p in per if p["error"]], "per_ticker": per}


def macro_cdi(s: SiloClient, start: dt.date, end: dt.date) -> dict:
    """Try the complete CDI window with v2 pagination, then narrower windows."""
    out: dict = {"attempts": []}
    for years in (15, 8, 4, 3):
        t0 = time.perf_counter()
        chunks, rows, err = [], 0, None
        a = start
        while a <= end:
            b = min(shift_years(a, years) - dt.timedelta(days=1), end)
            chunks.append((a, b))
            a = b + dt.timedelta(days=1)
        try:
            got = [s.macro_series("CDI", start=a, end=b) for a, b in chunks]
            rows = sum(len(g) for g in got)
            dates = [r["reference_date"] for g in got for r in g]
            first, last = (min(dates), max(dates)) if dates else (None, None)
        except (SiloError, httpx.HTTPError) as e:
            err, first, last = failure(e), None, None
        out["attempts"].append({"chunk_years": years, "planned_calls": len(chunks), "rows": rows,
                                "first": first, "last": last,
                                "s": round(time.perf_counter() - t0, 2), "error": err})
        if not err:
            break
    return out


def fundamentals(s: SiloClient, ticker: str, start: str, end: str) -> dict:
    """Every statement for one company over the whole window.

    Halve windows on a cap or timeout until reaching a 31-day floor.
    Count logical calls here. The HTTP summary also counts each page.
    """
    out = []
    for st in ("BPA", "BPP", "DRE", "DFC_MI", "DFC_MD", "DVA", "DMPL", "DRA"):
        t0 = time.perf_counter()
        tally = {"calls": 0, "rows": 0, "refused": 0, "timeouts": 0, "errors": []}

        def fetch(a: dt.date, b: dt.date) -> None:
            tally["calls"] += 1
            try:
                tally["rows"] += len(s.financial_statement_history(ticker, st, start=a, end=b))
                return
            except SiloOverCap:
                tally["refused"] += 1
            except SiloTimeout:
                tally["timeouts"] += 1
            except (SiloError, httpx.HTTPError) as e:
                tally["errors"].append(f"{a}..{b}: {failure(e)}")
                return
            if (b - a).days <= 31:
                tally["errors"].append(f"{a}..{b}: still failing at the 31-day floor")
                return
            mid = a + (b - a) / 2
            fetch(a, mid)
            fetch(mid + dt.timedelta(days=1), b)

        fetch(dt.date.fromisoformat(start), dt.date.fromisoformat(end))
        out.append({"statement": st, **tally, "s": round(time.perf_counter() - t0, 2)})
    return {"ticker": ticker, "statements": out}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--skip", default="", help="comma list: quotes,cdi,fund,ibov")
    a = ap.parse_args()
    skip = set(filter(None, a.skip.split(",")))

    if min(a.workers, a.n, a.years) < 1:
        ap.error("--workers, --n and --years must be positive")
    try:
        with SiloClient(retries=0) as s:
            measure(s, a, skip)
    except (SiloError, httpx.HTTPError) as exc:
        ap.error(failure(exc))
    except ValueError as exc:
        ap.error(str(exc))


def measure(s: SiloClient, a: argparse.Namespace, skip: set[str]) -> None:
    meter = Meter()
    meter.hook(s)
    t0 = time.perf_counter()

    last, uni = pick_universe(s, a.n)
    end = dt.date.fromisoformat(last)
    start = shift_years(end, -a.years) + dt.timedelta(days=1)
    res: dict = {"run_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                 "last_trade_date": last, "window": [start.isoformat(), last],
                 "universe": [u["ticker"] for u in uni]}

    if "quotes" not in skip:
        res["quotes"] = quotes(s, meter, res["universe"], start.isoformat(), last, a.workers)
    if "ibov" not in skip:
        res["ibov11"] = one_ticker(s, meter, "IBOV11", start.isoformat(), last)
    if "cdi" not in skip:
        res["cdi"] = macro_cdi(s, shift_years(end, -15), end)
    if "fund" not in skip:
        res["fundamentals"] = fundamentals(s, "PETR4", "2019-01-01", last)

    calls = meter.calls
    ms = sorted(c["ms"] for c in calls)
    res["http"] = {
        "requests": len(calls),
        "by_status": {str(k): sum(1 for c in calls if c["status"] == k)
                      for k in sorted({c["status"] for c in calls})},
        "by_code": {k: sum(1 for c in calls if c["code"] == k)
                    for k in sorted({c["code"] for c in calls if c["code"]})},
        "rate_limited_429": sum(1 for c in calls if c["status"] == 429),
        "latency_ms_p50": ms[len(ms) // 2] if ms else None,
        "latency_ms_p95": ms[int(len(ms) * .95)] if ms else None,
        "latency_ms_max": ms[-1] if ms else None,
        "by_path": {p: sum(1 for c in calls if c["path"] == p)
                    for p in sorted({c["path"] for c in calls})},
    }
    res["total_wall_s"] = round(time.perf_counter() - t0, 1)
    json.dump(res, sys.stdout, indent=1, default=str)


if __name__ == "__main__":
    main()
