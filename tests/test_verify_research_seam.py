"""scripts/verify_research_seam.py judges the rest of the spec's test list correctly (#420).

The script runs against the live API, which the offline suite cannot reach, so a
small simulator of the documented interface stands in. A healthy simulator must
produce no problem line (with the 6-decimal rounding real levels carry), and each
test switches ONE defect on and requires the matching line to fail. A verifier that
cannot fail is not a verifier.

The simulator covers `run_extras` and the v2 page boundary. Price pins also
run against the live gateway.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sdk"))

from silo_client import SiloError  # noqa: E402

_spec = importlib.util.spec_from_file_location("verify_research_seam", ROOT / "scripts/verify_research_seam.py")
vrs = importlib.util.module_from_spec(_spec)
sys.modules["verify_research_seam"] = vrs
_spec.loader.exec_module(vrs)

TODAY = dt.date(2026, 9, 30)
LAST = "2026-09-29"


def weekdays(a: str, b: str):
    d, end = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    while d <= end:
        if d.weekday() < 5:
            yield d.isoformat()
        d += dt.timedelta(days=1)


def _ratio(date: str) -> float:
    """total return / close_adj, flat between ex-dates like the real one: it can only rise, in steps,
    to 1.0 on the last session (0.6875 on 2023-12-28, the value measured on 2026-09-30)."""
    steps = [("2019-01-02", 0.45), ("2020-06-01", 0.50), ("2021-06-01", 0.56), ("2022-06-01", 0.62),
             ("2023-06-01", 0.6875), ("2024-06-01", 0.80), ("2025-06-01", 0.90), ("2026-06-01", 1.0)]
    level = steps[0][1]
    for start, value in steps:
        if date >= start:
            level = value
    return level


class FakeSilo:
    """The documented public interface, in memory, with switchable defects."""

    def __init__(self, **defects):
        self.defects = defects
        self.universe = self._universe()

    # -- universe -----------------------------------------------------------
    def _universe(self):
        rows = []
        for i in range(400):
            t = f"{chr(65 + i // 26 % 26)}{chr(65 + i % 26)}XX3"
            rows.append({"ticker": t, "isin": f"BR{t[:4]}ACNOR{i % 10}", "cnpj": f"{i:014d}",
                         "cnpj_basis": "fca_issuer_stem" if i % 7 == 0 else "fca_ticker",
                         "first_observed": "2019-01-02", "last_observed": LAST, "n_sessions": 1900 - i})
        rows += [
            {"ticker": "PETR4", "isin": "BRPETRACNPR6", "cnpj": "33000167000101", "cnpj_basis": "fca_ticker",
             "first_observed": "2019-01-02", "last_observed": LAST, "n_sessions": 1960},
            {"ticker": "NATU3", "isin": "BRNATUACNOR6", "cnpj": "71673990000177", "cnpj_basis": "fca_ticker",
             "first_observed": "2019-01-02", "last_observed": LAST, "n_sessions": 554},
            {"ticker": "ELET3", "isin": "BRELETACNOR6", "cnpj": "00001180000126", "cnpj_basis": "fca_ticker",
             "first_observed": "2019-01-02", "last_observed": "2025-11-07", "n_sessions": 1709},
            {"ticker": "AXIA3", "isin": "BRAXIAACNOR0", "cnpj": "00001180000126", "cnpj_basis": "fca_ticker",
             "first_observed": "2025-11-10", "last_observed": LAST, "n_sessions": 220},
        ]
        if self.defects.get("receipt"):
            rows.append({"ticker": "XXXX9", "isin": "BRXXXXR01001", "cnpj": None, "cnpj_basis": None,
                         "first_observed": "2019-01-02", "last_observed": LAST, "n_sessions": 9})
        if self.defects.get("natu3_two_rows"):
            rows.append(dict(next(r for r in rows if r["ticker"] == "NATU3"), isin="BRNATUACNOR7"))
        if self.defects.get("stem_two_cnpj"):
            rows.append({"ticker": "AAXX4", "isin": "BRAAXXACNPR1", "cnpj": "99999999999999",
                         "cnpj_basis": "fca_issuer_stem", "first_observed": "2019-01-02",
                         "last_observed": LAST, "n_sessions": 100})
        if self.defects.get("index_in_universe"):
            rows.append({"ticker": "IBOV11", "isin": "BRIBOVACNOR1", "cnpj": None, "cnpj_basis": None,
                         "first_observed": "2019-01-02", "last_observed": LAST, "n_sessions": 50})
        return rows

    def research_universe(self, as_of=None):
        if as_of is None or self.defects.get("as_of_ignored"):
            return list(self.universe)
        return [r for r in self.universe if r["first_observed"] <= as_of <= r["last_observed"]]

    # -- quotes -------------------------------------------------------------
    def _petr4(self, start, end):
        out = []
        for i, d in enumerate(d for d in weekdays(max(start, "2019-01-02"), end)):
            adj = round(20.0 + (i % 50) * 0.137, 6)            # 6 decimals, like the real levels
            ratio = _ratio(d)
            if self.defects.get("tr_above_adjusted") and d == "2021-03-01":
                ratio = 1.2
            if self.defects.get("tr_ratio_falls") and d == "2022-06-01":
                ratio *= 0.9
            tr = round(adj * ratio, 6)
            if self.defects.get("tr_last_differs") and d == LAST:
                tr = round(adj * 0.98, 6)
            row = {"ticker": "PETR4", "trade_date": d, "close_adj": adj, "close_total_return": tr,
                   "close_total_return_null_reason": None}
            if self.defects.get("tr_null") and d == "2023-12-28":
                row.update(close_total_return=None, close_total_return_null_reason="issuer corporate events not proven swept")
            out.append(row)
        return out

    def quote_history(self, ticker, start=None, end=None, board=None, fields=None):
        start, end = str(start), str(end)
        if ticker == "PETR4":
            return self._petr4(start, end)
        raise AssertionError(f"unexpected quote_history call: {ticker}")

    def quote_history_all(self, ticker, start=None, end=None, board=None, fields=None):
        start, end = str(start or "2019-01-02"), str(end or LAST)
        if ticker == "PETR4":
            return self._petr4(start, min(end, LAST))
        if ticker == "IBOV11":
            levels = {r["trade_date"]: r["level"] for r in self._ibov()}
            dates = [d for d in weekdays(start, end) if d in levels]
            return [{"ticker": "IBOV11", "trade_date": d,
                     "close": levels[d] if self.defects.get("ibov11_equals_index") else levels[d] * (1.0015 + 0.0005 * (i % 3)),
                     "asset_class": "index"} for i, d in enumerate(dates)]
        raise AssertionError(f"unexpected quote_history_all call: {ticker}")

    # -- index --------------------------------------------------------------
    def _ibov(self):
        steps = set(vrs.IBOV_DIVISOR_STEPS)
        if self.defects.get("missing_step"):
            steps.discard("1985-12-03")
        rows = []
        for d in weekdays("1968-01-02", LAST):
            level = 161125.37 if d == "2025-12-30" else 1000.0 + len(rows) * 0.01
            rows.append({"index_code": "IBOV", "trade_date": d, "level": level,
                         "divisor_step": d in steps, "source": "b3_index_statistics"})
        return rows

    def index_history(self, index, start=None, end=None):
        if index != "IBOV":
            if self.defects.get("ticker_substitutes"):
                return [{"index_code": index, "trade_date": "2025-12-30", "level": 1.0, "divisor_step": False}]
            raise SiloError(400, '{"code":"22023","message":"index_history: p_index must be a B3 index code"}', "u")
        start, end = str(start or "2025-09-30"), str(end or TODAY.isoformat())
        rows = [r for r in self._ibov() if start <= r["trade_date"] <= end]
        if len(rows) > 1000 and self.defects.get("partial_index"):
            return rows[:1000]
        return rows

    def index_history_all(self, index, start=None, end=None):
        return [r for r in self._ibov() if str(start or "1968-01-02") <= r["trade_date"] <= str(end or LAST)]

    # -- fundamentals -------------------------------------------------------
    DOCS = [("2023-09-30", "itr", 1, "2023-11-09"), ("2023-12-31", "dfp", 1, "2024-03-08"),
            ("2023-12-31", "dfp", 2, "2024-03-25"), ("2024-03-31", "itr", 1, "2024-05-09")]

    def _visible(self, as_of):
        docs = list(self.DOCS)
        if as_of is not None and not self.defects.get("leak"):
            docs = [d for d in docs if d[3] < as_of]
        best = {}
        for ref, doc, ver, recv in docs:
            if (ref, doc) not in best or ver > best[(ref, doc)][2]:
                best[(ref, doc)] = (ref, doc, ver, recv)
        return sorted(best.values())

    def financials(self, id, statement=None, start=None, end=None, scope="con", doc_type=None, as_of=None):
        return [{"ref_date": ref, "doc_type": doc, "version": ver, "statement": "DRE", "account_code": "3.01", "value": 1.0}
                for ref, doc, ver, _ in self._visible(as_of) if str(start or "") <= ref <= str(end or "9999")]

    def company_financials(self, id, start=None, end=None, scope="con", as_of=None):
        if self.defects.get("sibling_ignores_as_of"):
            as_of = None
        return [{"ref_date": ref, "doc_type": doc, "version": ver, "revenue": 1.0}
                for ref, doc, ver, _ in self._visible(as_of) if str(start or "") <= ref <= str(end or "9999")]

    def income_statements(self, id, start=None, end=None, scope="con", doc_type=None, as_of=None):
        return self.company_financials(id, start, end, scope, as_of)

    def financial_statement_history(self, id, statement, start=None, end=None, scope="con", doc_type=None):
        return [{"ref_date": ref, "doc_type": doc, "version": ver, "filing_received_date": recv}
                for ref, doc, ver, recv in sorted(self.DOCS) if str(start or "") <= ref <= str(end or "9999")]

    # -- macro and coverage ---------------------------------------------------
    def macro_series(self, series, start=None, end=None):
        rows = [{"reference_date": d, "value": 0.04} for d in weekdays(str(start), str(end))]
        if len(rows) > 1000 and self.defects.get("partial_macro"):
            return rows[:1000]
        return rows

    def coverage(self):
        note = ("B3 COTAHIST cash tape from 2019-01-02. quote_history refuses a window that starts before an "
                "instrument's first session" if not self.defects.get("no_tape_note") else "")
        return [{"dataset": "quotes", "notes": note}, {"dataset": "index_history", "notes": "IBOV from 1968-01-02"}]


@pytest.fixture(autouse=True)
def _clock_and_problems(monkeypatch):
    monkeypatch.setattr(vrs, "_today", lambda: TODAY)
    vrs.problems.clear()
    yield
    vrs.problems.clear()


def run(silo=None, **defects):
    vrs.problems.clear()
    vrs.run_extras(silo or FakeSilo(**defects))
    return list(vrs.problems)


def test_a_healthy_interface_has_no_problem_line_even_with_six_decimal_levels():
    assert run() == []


@pytest.mark.parametrize("defect,needle", [
    ("receipt", "only shares and units"),
    ("index_in_universe", "BOVA11 and IBOV11 are not in it"),
    ("natu3_two_rows", "NATU3 is 2 row(s)"),
    ("stem_two_cnpj", "fca_issuer_stem stems, each with one CNPJ"),
    ("as_of_ignored", "a rename is two rows"),
    ("tr_null", "has no level"),
    ("tr_above_adjusted", "never above close_adj"),
    ("tr_ratio_falls", "the ratio never falls"),
    ("tr_last_differs", "equal on the latest session"),
    ("missing_step", "divisor steps flagged"),
    ("ticker_substitutes", "index_history refuses BOVA11"),
    ("partial_index", "complete index history agrees"),
    ("ibov11_equals_index", "a settlement index, never the benchmark"),
    ("leak", "none from a filing received on or after 2024-02-29"),
    ("sibling_ignores_as_of", "company_financials honours as_of"),
    ("partial_macro", "gateway pagination matches"),
    ("no_tape_note", "the quotes row names the tape start"),
])
def test_each_defect_fails_its_line_and_names_it(defect, needle):
    problems = run(**{defect: True})
    assert any(needle in p for p in problems), (defect, problems)


def test_a_crash_in_one_section_is_a_fail_line_and_the_other_sections_still_run():
    class Broken(FakeSilo):
        def index_history_all(self, *a, **k):
            raise RuntimeError("boom")

    problems = run(Broken(leak=True))
    assert any("benchmark: stopped by RuntimeError: boom" in p for p in problems)
    # the as-of section after it still ran and still caught its own defect
    assert any("none from a filing received on or after" in p for p in problems)


def test_the_tolerances_catch_a_real_fall_and_ignore_rounding():
    # one distribution moves the ratio about 0.5%; six-decimal rounding moves it about 1e-7
    assert run(tr_ratio_falls=True), "a 10% fall in the ratio must be caught"
    assert run() == [], "rounding noise must not be"


def test_the_script_uses_only_the_public_sdk_and_never_a_database():
    src = (ROOT / "scripts/verify_research_seam.py").read_text(encoding="utf-8")
    assert "from silo_client import" in src
    for forbidden in ("._rpc(", "p_after", ".view(", "psycopg2", "POSTGRES_URL", "cur.execute", "requests.post("):
        assert forbidden not in src


# -- the first list (#461's sections 1 to 7) and the other-classes section ---------
#
# The first live run of the whole script (2026-10-03, #420) stopped at section 4 with an
# IndexError, which hid sections 5 to 7, and the MGLU3 line then raised a TypeError of its
# own. These tests keep both fixed, and keep the sections isolated from each other.

SECTIONS = ["eter3", "prices_two", "page_edge", "hundred_tickers", "close_adj", "refusals", "ibov", "other_classes"]


def _pull(rows):
    import polars as pl
    return pl.DataFrame({"ticker": [r[0] for r in rows], "trade_date": [r[1] for r in rows],
                         "prior_no_trade_sessions": [r[2] for r in rows]})


TAPE = ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"]


def test_a_name_with_no_print_in_the_window_is_silent_only_when_its_own_walk_agrees():
    big = _pull([("AAAA3", d, 0) for d in TAPE])
    # BPAR3 traded twice in all (2019-02-21 and 2026-05-04): known ticker, empty window
    walk = {"BPAR3": ["2019-02-21", "2026-05-04"], "LOST3": ["2021-03-01"]}
    unexplained, silent = vrs.absences(["AAAA3", "BPAR3", "LOST3"], big, TAPE, lambda t: walk[t])
    assert silent == ["BPAR3"]
    assert unexplained == ["LOST3"], "a session the pull lost is an absence nothing explains"


def test_a_missing_session_between_prints_is_still_unexplained():
    big = _pull([("AAAA3", "2020-01-02", 0), ("AAAA3", "2020-01-07", 0)])   # two sessions skipped, none counted
    assert vrs.absences(["AAAA3"], big, TAPE, lambda t: [])[0] == ["AAAA3"]
    counted = _pull([("AAAA3", "2020-01-02", 0), ("AAAA3", "2020-01-07", 2)])
    assert vrs.absences(["AAAA3"], counted, TAPE, lambda t: [])[0] == []


def test_a_crash_in_any_first_list_section_is_its_own_fail_line_and_the_next_still_runs():
    class Boom:
        def __getattr__(self, name):
            def call(*a, **k):
                raise RuntimeError("boom")
            return call

    vrs.problems.clear()
    vrs.run_sections(Boom())
    for name in SECTIONS:
        assert any(p.startswith(f"{name}: stopped by RuntimeError: boom") for p in vrs.problems), (name, vrs.problems)
    assert len(vrs.problems) == len(SECTIONS)


class CloseSilo:
    """BBAS3's split, MGLU3's grouping and PETR4's raw close, as the live API serves them."""

    def __init__(self, grouping=True):
        self.grouping = grouping

    def quote_history(self, ticker, start=None, end=None, board=None, fields=None):
        days = [d for d in weekdays(str(start), str(end))]
        if ticker == "BBAS3":
            out = []
            for d in days:
                close = 56.0 if d < "2024-04-15" else (56.46 if d == "2024-04-15" else 27.91)
                adj = close / 2 if d <= "2024-04-15" else close
                out.append({"ticker": ticker, "trade_date": d, "close": close, "close_adj": adj})
            keep = set(fields or ["ticker", "trade_date", "close_adj"]) | {"ticker", "trade_date"}
            return [{k: v for k, v in r.items() if k in keep} for r in out]
        if ticker == "MGLU3":
            return [{"ticker": ticker, "trade_date": d, "close": 1.9 if d <= "2024-05-24" else 9.4,
                     "close_adj": (1.9 * 8 if self.grouping else 1.9) if d <= "2024-05-24" else 9.4} for d in days]
        if ticker == "PETR4":
            return [{"ticker": ticker, "trade_date": d, "close": 31.0} for d in days]
        raise AssertionError(ticker)


def test_the_close_adj_section_reads_the_next_session_by_date_not_by_comparing_rows():
    vrs.problems.clear()
    vrs._close_adj(CloseSilo(), {})
    assert vrs.problems == []


def test_the_close_adj_section_fails_when_the_grouping_is_not_adjusted():
    vrs.problems.clear()
    vrs._close_adj(CloseSilo(grouping=False), {})
    assert any("MGLU3 grouping 2024-05-24 lifts the earlier level" in p for p in vrs.problems)


class ClassSilo:
    """A fund quota, an index and a BDR: no close_adj, the raw close when selected."""

    CLASSES = {"BOVA11": "fund_quota", "IBOV11": "index", "AAPL34": "bdr"}

    def __init__(self, serves_default=False, wrong_class=False):
        self.serves_default, self.wrong_class = serves_default, wrong_class

    def quote_history(self, ticker, start=None, end=None, board=None, fields=None):
        if fields is None:
            if self.serves_default:
                return [{"ticker": ticker, "trade_date": "2025-12-01", "close_adj": 1.0}]
            raise SiloError(400, '{"code":"22023","details":"reason=adjustment_unavailable; cause=outside research universe"}', "u")
        cls = "equity" if self.wrong_class else self.CLASSES[ticker]
        return [{"ticker": ticker, "trade_date": "2025-12-01", "close": 10.0, "asset_class": cls}]


def test_the_other_classes_section_passes_on_the_documented_behaviour():
    vrs.problems.clear()
    vrs._other_classes(ClassSilo(), {})
    assert vrs.problems == []


@pytest.mark.parametrize("kwargs,needle", [
    ({"serves_default": True}, "the default series refuses naming the cause"),
    ({"wrong_class": True}, "raw close is served when selected"),
])
def test_the_other_classes_section_fails_on_each_defect(kwargs, needle):
    vrs.problems.clear()
    vrs._other_classes(ClassSilo(**kwargs), {})
    assert any(needle in p for p in vrs.problems), vrs.problems


def test_a_failing_history_read_fails_only_the_leak_line_and_the_other_as_of_lines_still_run():
    from silo_client import SiloTimeout

    class SlowHistory(FakeSilo):
        def financial_statement_history(self, *a, **k):
            raise SiloTimeout('{"code":"57014"}', "u")

    problems = run(SlowHistory())
    assert len(problems) == 1 and problems[0].startswith("as_of_leak: stopped by SiloTimeout"), problems


@pytest.mark.parametrize("defect", [None, "lost_cursor", "missing_tail", "partial"])
def test_gateway_page_boundary_requires_complete_and_exact_tape(defect):
    tape = list(weekdays("2019-01-02", "2025-01-01"))

    def read(path, **options):
        assert path == "prices/history"
        assert options["limit"] == 1000 and options["from"] == tape[0]
        n = tape.index(options["to"]) + 1
        rows = [{"trade_date": d} for d in tape[:n]]
        cursor = n >= 1000 and defect != "lost_cursor"

        def collect(max_pages):
            assert max_pages == 2
            data = rows[:1000] if defect == "missing_tail" else rows
            return SimpleNamespace(data=data, incomplete=defect == "partial")

        return SimpleNamespace(data=rows[:1000], next_page_url="next" if cursor else None, collect=collect)

    vrs.problems.clear()
    vrs._page_edge(SimpleNamespace(v2=SimpleNamespace(get=read)), {"tape": tape})
    assert bool(vrs.problems) == bool(defect)


def test_failure_keeps_private_gateway_urls_and_bodies_out_of_the_report():
    assert vrs._failure(SiloError(403, "private", "https://example.test/?cursor=private")) == "SiloError: HTTP 403"
