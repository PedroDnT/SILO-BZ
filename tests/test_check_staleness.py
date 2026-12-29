"""Tests for scripts/check_staleness.py — the watchdog's staleness logic.

DB is stubbed: a fake cursor returns a single `MAX(finished_at)` value so we can
drive is_stale() across fresh / stale / never-ran / weekend cases offline.

Time is pinned: cs.datetime.now() is patched to a fixed instant T with a chosen
weekday, and the stubbed "last finished" timestamp is expressed relative to that
same T so age arithmetic is deterministic.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import scripts.check_staleness as cs

# 2024-01-01 is a Monday (weekday 0); add `weekday` days to land on any day.
_BASE_MONDAY = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _no_github_output(monkeypatch):
    """main() appends heal_* flags to $GITHUB_OUTPUT; keep CI's own file clean."""
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)


def _fixed_now(weekday: int) -> datetime:
    return _BASE_MONDAY + timedelta(days=weekday)


class _Cursor:
    def __init__(self, conn):
        self._conn = conn
        self._sql = ""

    def execute(self, sql, params=None):
        self._sql = sql

    def fetchone(self):
        if ") stuck" in self._sql:
            return [self._conn._stuck]
        if "unhealed" in self._sql:
            return [self._conn._unhealed]
        return [self._conn._last]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


class _Conn:
    def __init__(self, last_finished, unhealed=0, stuck=0):
        self._last = last_finished
        self._unhealed = unhealed
        self._stuck = stuck

    def cursor(self):
        return _Cursor(self)

    def close(self):
        pass


def _patch_now(weekday: int):
    """Patch cs.datetime so now(tz) returns a fixed instant on `weekday`."""
    fixed = _fixed_now(weekday)

    class _DT:
        @staticmethod
        def now(tz=None):
            return fixed

    return patch.object(cs, "datetime", _DT), fixed


def test_last_success_age_none_when_never_ran():
    conn = _Conn(None)
    assert cs.last_success_age_hours(conn, "fi", "inf_diario") is None


def test_last_success_age_computes_hours():
    p, fixed = _patch_now(weekday=1)  # Tuesday
    with p:
        conn = _Conn(fixed - timedelta(hours=5))
        age = cs.last_success_age_hours(conn, "fi", "inf_diario")
    assert age == pytest.approx(5.0, abs=1e-6)


def test_fresh_run_is_not_stale():
    p, fixed = _patch_now(weekday=2)  # Wednesday
    with p:
        conn = _Conn(fixed - timedelta(hours=2))  # within 26h
        assert cs.is_stale(conn, "fi", "inf_diario", 26) is False


def test_old_run_is_stale_on_weekday():
    p, fixed = _patch_now(weekday=2)
    with p:
        conn = _Conn(fixed - timedelta(hours=40))  # older than 26h
        assert cs.is_stale(conn, "fi", "inf_diario", 26) is True


def test_never_ran_is_stale():
    p, _ = _patch_now(weekday=2)
    with p:
        conn = _Conn(None)
        assert cs.is_stale(conn, "fi", "inf_diario", 26) is True


def test_weekend_suppresses_staleness():
    p, fixed = _patch_now(weekday=5)  # Saturday
    with p:
        conn = _Conn(fixed - timedelta(hours=40))  # stale on a weekday
        assert cs.is_stale(conn, "fi", "inf_diario", 26, weekday_only=True) is False


def test_weekend_not_suppressed_when_flag_off():
    p, fixed = _patch_now(weekday=6)  # Sunday
    with p:
        conn = _Conn(fixed - timedelta(hours=40))
        assert cs.is_stale(conn, "fi", "inf_diario", 26, weekday_only=False) is True


def test_naive_timestamp_treated_as_utc():
    # cvm_ingest_log stores TIMESTAMPTZ, but guard against a naive value too.
    p, fixed = _patch_now(weekday=1)
    with p:
        naive = (fixed - timedelta(hours=3)).replace(tzinfo=None)
        conn = _Conn(naive)
        age = cs.last_success_age_hours(conn, "fi", "inf_diario")
    assert age == pytest.approx(3.0, abs=1e-6)


def test_unhealed_error_slices_reads_the_count():
    conn = _Conn(last_finished=None, unhealed=44)
    assert cs.unhealed_error_slices(conn) == 44


def test_unhealed_error_sql_matches_the_health_gate():
    """A later skipped/ok must heal; NULL period keys must match."""
    import inspect
    src = inspect.getsource(cs.unhealed_error_slices)
    assert "s.status IN ('ok', 'skipped')" in src
    assert "IS NOT DISTINCT FROM e.entity" in src
    assert "IS NOT DISTINCT FROM e.period_month" in src
    # DB Health #14: historical backfill errors outside the daily lookback
    # must not page the watchdog into a useless run_daily.
    assert "_DAILY_WINDOW_SQL" in src
    assert "daily_window_params()" in src
    window = cs._DAILY_WINDOW_SQL
    assert "make_date(e.period_year, e.period_month, 1)" in window
    assert "EXTRACT(YEAR FROM CURRENT_DATE)::int" in window
    assert "e.period_year IS NULL" in window


def test_daily_lookback_months_matches_the_health_gate():
    yaml = pytest.importorskip("yaml")
    from pathlib import Path
    spec = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / ".github/workflows/health.yml")
        .read_text(encoding="utf-8")
    )
    assert spec["jobs"]["health"]["env"]["DAILY_LOOKBACK_MONTHS"] == str(
        cs.DAILY_LOOKBACK_MONTHS
    )


def test_main_unhealed_errors_recover_on_weekend(monkeypatch, capsys):
    """Run 33242821803 (Saturday 08:18) no-op'd; health stayed red on 44 errors."""
    p, fixed = _patch_now(weekday=5)  # Saturday
    conn = _Conn(last_finished=fixed - timedelta(hours=2), unhealed=44)
    monkeypatch.setattr(cs, "get_pg_client", lambda: conn)
    with p:
        code = cs.main()
    assert code == cs.EXIT_DAILY_STALE
    assert "unhealed ingest errors" in capsys.readouterr().out


def test_main_weekend_without_errors_is_still_a_noop(monkeypatch):
    p, fixed = _patch_now(weekday=5)
    conn = _Conn(last_finished=fixed - timedelta(hours=40), unhealed=0)
    monkeypatch.setattr(cs, "get_pg_client", lambda: conn)
    with p:
        assert cs.main() == cs.EXIT_FRESH


# --- stuck 'running' rows (health check 1b) ---------------------------------
#
# A job killed by timeout-minutes / a runner loss never writes its finish
# row. Check 1 reads status='error' only, so until 2026-09-04 such a slice
# was invisible to the watchdog until a backfill dispatch swept it.


def test_stuck_running_slices_reads_the_count():
    conn = _Conn(last_finished=None, stuck=3)
    assert cs.stuck_running_slices(conn) == 3


def test_stuck_running_sql_matches_the_health_gate():
    import inspect
    src = inspect.getsource(cs.stuck_running_slices)
    assert "e.status = 'running'" in src
    assert "s.status IN ('ok', 'skipped')" in src, "a later ok/skipped heals a stuck row"
    assert "IS NOT DISTINCT FROM e.period_month" in src
    assert "_DAILY_WINDOW_SQL" in src, "historical slices must not page the watchdog"
    assert "daily_window_params()" in src


def test_stuck_running_hours_matches_the_health_gate():
    yaml = pytest.importorskip("yaml")
    from pathlib import Path
    spec = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / ".github/workflows/health.yml")
        .read_text(encoding="utf-8")
    )
    assert spec["jobs"]["health"]["env"]["MAX_RUNNING_AGE_HOURS"] == str(cs.STUCK_RUNNING_HOURS)


def test_main_pages_on_stuck_running_rows_even_when_everything_else_is_fresh(monkeypatch, capsys):
    p, fixed = _patch_now(weekday=5)  # Saturday: weekday gating must not hide it
    conn = _Conn(last_finished=fixed - timedelta(hours=2), unhealed=0, stuck=1)
    monkeypatch.setattr(cs, "get_pg_client", lambda: conn)
    with p:
        code = cs.main()
    assert code == cs.EXIT_DAILY_STALE
    assert "stuck at running" in capsys.readouterr().out


# ── the B3 lending ratchet ────────────────────────────────────────────────


def test_lending_slice_is_checked_and_escalates_like_the_daily_slice():
    """A stale lending slice is a countdown, not an inconvenience.

    Every other source here keeps an archive, so a missed slice is late. B3
    retains ~21 business days of the lending tables and publishes none of it
    afterwards, so a session that ages out is unrecoverable. The check must
    therefore fire at the DAILY threshold (not the monthly one) and return the
    exit code that re-runs the ingest.
    """
    import scripts.check_staleness as cs

    assert (cs.LENDING_ENTITY, cs.LENDING_DOC) == ("b3", "lending_open_position")
    assert cs.LENDING_THRESHOLD_HOURS <= cs.DAILY_THRESHOLD_HOURS, (
        "the lending slice must not be given a looser threshold than the daily slice"
    )
    assert cs.LENDING_THRESHOLD_HOURS < cs.MONTHLY_THRESHOLD_HOURS


def test_stale_lending_returns_the_recovery_exit_code(monkeypatch, capsys):
    import scripts.check_staleness as cs

    monkeypatch.setattr(cs, "get_pg_client", lambda: _Conn(None))
    monkeypatch.setattr(cs, "unhealed_error_slices", lambda *a, **k: 0)
    monkeypatch.setattr(cs, "stuck_running_slices", lambda *a, **k: 0)
    # Everything fresh except the lending slice.
    monkeypatch.setattr(
        cs, "is_stale",
        lambda conn, entity, doc, hours, weekday_only=True: entity == cs.LENDING_ENTITY,
    )

    assert cs.main() == cs.EXIT_DAILY_STALE
    out = capsys.readouterr().out
    assert "lending slice is stale" in out
    assert "cannot be backfilled" in out



# ── #870: FNET, FNET diffs and RJ heal on their own flags ─────────────────


def test_side_sources_name_what_the_pipelines_log():
    assert cs.SIDE_SOURCES["fnet"][0] == "fnet"
    assert set(cs.SIDE_SOURCES["fnet"][1]) == {"register", "fund_link"}
    assert cs.SIDE_SOURCES["fnet_diff"][:2] == ("fnet", ("diff",))
    # #1445: the distribution notices were in no side source and out of MAIN_SCOPE.
    assert cs.SIDE_SOURCES["fnet_distribution"] == ("fnet", ("distribution",), "distribution")
    # #1382: rj_collect.yml runs daily, so RJ is a side source again, every doc_type.
    assert cs.SIDE_SOURCES["rj"] == ("rj", None, None)
    assert not hasattr(cs, "RETIRED_ENTITIES")
    for asset in ("debentures", "cri_cra"):
        assert cs.SIDE_SOURCES[f"indicative_{asset}"] == ("anbima", (asset,), asset)
    assert cs.SIDE_SOURCES["ifdata"] == ("bcb_ifdata", ("ifdata",), "ifdata")
    assert cs.SIDE_ENTITIES == ("anbima", "bcb_ifdata", "fnet", "rj")


def test_main_counts_leave_the_side_sources_out():
    """Before #870 an FNET error re-ran run_daily, which never touches FNET."""
    sql, params = cs.MAIN_SCOPE
    assert "NOT (e.entity = ANY(%s))" in sql
    assert params == (["anbima", "bcb_ifdata", "fnet", "rj"],)
    import inspect
    for fn in (cs.unhealed_error_slices, cs.stuck_running_slices):
        assert inspect.signature(fn).parameters["scope"].default is cs.MAIN_SCOPE
        assert "*scope[1]" in inspect.getsource(fn)


def test_scope_params_follow_the_sql_order():
    sql, params = cs._scope(entity="fnet", doc_types=("diff",))
    assert sql.index("e.entity = %s") < sql.index("e.doc_type = ANY(%s)")
    assert params == ("fnet", ["diff"])


class _SideConn(_Conn):
    """Answers the side freshness query with `side_last`, the rest as _Conn."""

    def __init__(self, last_finished, side_last, unhealed=0, stuck=0):
        super().__init__(last_finished, unhealed, stuck)
        self._side_last = side_last

    def cursor(self):
        conn = self

        class _C(_Cursor):
            def fetchone(self):
                if "status IN ('ok', 'skipped')" in self._sql and "unhealed" not in self._sql \
                        and ") stuck" not in self._sql:
                    return [conn._side_last]
                return super().fetchone()

        return _C(self)


def test_side_sources_fresh_write_false_flags(monkeypatch, tmp_path, capsys):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    p, fixed = _patch_now(weekday=2)
    conn = _SideConn(fixed - timedelta(hours=2), fixed - timedelta(hours=3))
    monkeypatch.setattr(cs, "get_pg_client", lambda: conn)
    with p:
        assert cs.main() == cs.EXIT_FRESH
    assert out.read_text().splitlines() == [
        "heal_fnet=false", "heal_fnet_diff=false", "heal_fnet_distribution=false",
        "heal_rj=false", "heal_ifdata=false", "heal_indicative_debentures=false", "heal_indicative_cri_cra=false",
        "indicative_assets=[]",
    ]


def test_stale_side_source_flags_heal_without_rerunning_daily(monkeypatch, tmp_path, capsys):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    p, fixed = _patch_now(weekday=5)  # Saturday: side sources are not weekday-gated
    conn = _SideConn(fixed - timedelta(hours=2), fixed - timedelta(hours=40))
    monkeypatch.setattr(cs, "get_pg_client", lambda: conn)
    with p:
        assert cs.main() == cs.EXIT_FRESH, "a stale FNET/RJ must not re-run run_daily"
    assert "heal_ifdata=false" in out.read_text()  # bank age alone did not fail the daily check
    assert "heal_fnet=true" in out.read_text()
    assert "heal_rj=true" in out.read_text()
    assert "last ok 40h ago" in capsys.readouterr().out


def test_stale_rj_is_reported_and_leaves_the_daily_verdict_alone(monkeypatch, tmp_path, capsys):
    """#1382: a stopped RJ collector is reported; the daily exit code does not move."""
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    p, fixed = _patch_now(weekday=2)
    rj_age = {"rj": 50.0}

    def side_age(conn, entity, doc_type):
        if entity == "rj":
            assert doc_type is None, "RJ freshness reads every doc_type"
            return rj_age["rj"]
        return 3.0

    monkeypatch.setattr(cs, "side_success_age_hours", side_age)
    conn = _Conn(fixed - timedelta(hours=2))
    monkeypatch.setattr(cs, "get_pg_client", lambda: conn)
    with p:
        assert cs.main() == cs.EXIT_FRESH
    printed = capsys.readouterr().out
    assert "[staleness] rj: HEAL (last ok 50h ago)" in printed
    assert "[staleness] fnet: fresh" in printed
    assert out.read_text().splitlines() == [
        "heal_fnet=false", "heal_fnet_diff=false", "heal_fnet_distribution=false",
        "heal_rj=true", "heal_ifdata=false", "heal_indicative_debentures=false", "heal_indicative_cri_cra=false",
        "indicative_assets=[]",
    ]

    rj_age["rj"] = None
    with p:
        assert cs.main() == cs.EXIT_FRESH
    assert "[staleness] rj: HEAL (never ran)" in capsys.readouterr().out


def test_side_errors_flag_only_their_source(monkeypatch):
    seen = []

    def unhealed(conn, hours=0, scope=cs.MAIN_SCOPE):
        seen.append(scope)
        return 2 if scope == cs._scope(entity="fnet", doc_types=("diff",)) else 0

    monkeypatch.setattr(cs, "unhealed_error_slices", unhealed)
    monkeypatch.setattr(cs, "stuck_running_slices", lambda *a, **k: 0)
    monkeypatch.setattr(cs, "side_success_age_hours", lambda *a: 1.0)
    verdicts = cs.side_source_verdicts(object())
    assert verdicts == {"fnet": "", "fnet_diff": "2 unhealed error slice(s)",
                        "fnet_distribution": "", "rj": "",
                        "ifdata": "", "indicative_debentures": "", "indicative_cri_cra": ""}
    assert cs.MAIN_SCOPE not in seen


def test_no_github_output_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.chdir(tmp_path)
    cs.write_github_output({"fnet": True})
    assert list(tmp_path.iterdir()) == []


def test_a_site_that_stays_down_flags_rj_from_its_error_row(monkeypatch):
    """#1397: an RJ site down leaves an unhealed error row; RJ is flagged, nothing else.

    The row stays until a later ok/skipped heals it, so every watchdog run on
    that day flags RJ again; watchdog.yml runs its rj job once per run.
    """
    rj_scope = cs._scope(entity="rj", doc_types=None)
    monkeypatch.setattr(
        cs, "unhealed_error_slices",
        lambda conn, hours=0, scope=cs.MAIN_SCOPE: 1 if scope == rj_scope else 0,
    )
    monkeypatch.setattr(cs, "stuck_running_slices", lambda *a, **k: 0)
    monkeypatch.setattr(cs, "side_success_age_hours", lambda *a: 1.0)
    verdicts = cs.side_source_verdicts(object())
    assert verdicts == {"fnet": "", "fnet_diff": "", "fnet_distribution": "",
                        "rj": "1 unhealed error slice(s)",
                        "ifdata": "", "indicative_debentures": "", "indicative_cri_cra": ""}


@pytest.mark.parametrize("failed, stuck, expected", [
    ("cri_cra", None, ["cri_cra"]),
    (None, "debentures", ["debentures"]),
    ("debentures", "cri_cra", ["debentures", "cri_cra"]),
    ("indicative_gap_cri_cra", "full_debentures", []),
])
def test_only_the_affected_price_scan_is_recovered(monkeypatch, tmp_path, failed, stuck, expected):
    output = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    p, now = _patch_now(weekday=6)
    conn = _SideConn(now - timedelta(hours=2), now - timedelta(hours=2))
    monkeypatch.setattr(cs, "get_pg_client", lambda: conn)

    def count(doc):
        def inner(conn, hours, scope=cs.MAIN_SCOPE):
            return int(scope == cs._scope(entity="anbima", doc_types=(doc,)))
        return inner

    monkeypatch.setattr(cs, "unhealed_error_slices", count(failed))
    monkeypatch.setattr(cs, "stuck_running_slices", count(stuck))
    with p:
        assert cs.main() == cs.EXIT_FRESH
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert json.loads(outputs["indicative_assets"]) == expected
    assert {k for k, v in outputs.items() if v == "true"} == {f"heal_indicative_{a}" for a in expected}


@pytest.mark.parametrize("errors, stuck, other_error, result", [
    (2, 0, False, cs.EXIT_FRESH),
    (0, 1, False, cs.EXIT_FRESH),
    (1, 0, True, cs.EXIT_DAILY_STALE),
])
def test_failed_bank_quarters_do_not_replay_healthy_market_imports(
    monkeypatch, tmp_path, errors, stuck, other_error, result,
):
    output = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    clock, now = _patch_now(weekday=2)
    conn = _SideConn(now - timedelta(hours=2), now - timedelta(hours=2))
    monkeypatch.setattr(cs, "get_pg_client", lambda: conn)
    banks = cs._scope(entity="bcb_ifdata", doc_types=("ifdata",))
    prices = cs._scope(entity="anbima", doc_types=("cri_cra",))

    def failed(conn, hours, scope=cs.MAIN_SCOPE):
        if scope == banks:
            return errors
        if scope == prices:
            return 1
        return int(scope == cs.MAIN_SCOPE and other_error)

    monkeypatch.setattr(cs, "unhealed_error_slices", failed)
    monkeypatch.setattr(cs, "stuck_running_slices",
                        lambda conn, hours, scope=cs.MAIN_SCOPE: stuck if scope == banks else 0)
    with clock:
        assert cs.main() == result
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert outputs["heal_ifdata"] == "true"
    assert json.loads(outputs["indicative_assets"]) == ["cri_cra"]


def test_every_heal_flag_is_read_by_the_watchdog():
    """#1397: heal_rj was written and never read; each flag must gate a recovery."""
    from pathlib import Path
    text = (
        Path(__file__).resolve().parents[1] / ".github/workflows/watchdog.yml"
    ).read_text(encoding="utf-8")
    for name in cs.SIDE_SOURCES:
        assert f"outputs.heal_{name} == 'true'" in text, f"heal_{name} gates nothing"


def test_distribution_recovery_is_not_report_only():
    """#1445: the last report-only flag must gate a real, separate recovery job."""
    from pathlib import Path
    text = (
        Path(__file__).resolve().parents[1] / ".github/workflows/watchdog.yml"
    ).read_text(encoding="utf-8")
    assert "needs.watchdog.outputs.heal_fnet_distribution == 'true'" in text
    assert text.count("run: python -m src.pipeline.fnet_distribution") == 1


def test_a_distribution_error_flags_only_fnet_distribution(monkeypatch):
    dist = cs._scope(entity="fnet", doc_types=("distribution",))
    monkeypatch.setattr(
        cs, "unhealed_error_slices",
        lambda conn, hours=0, scope=cs.MAIN_SCOPE: 1 if scope == dist else 0,
    )
    monkeypatch.setattr(cs, "stuck_running_slices", lambda *a, **k: 0)
    monkeypatch.setattr(cs, "side_success_age_hours", lambda *a: 1.0)
    verdicts = cs.side_source_verdicts(object())
    assert verdicts["fnet_distribution"] == "1 unhealed error slice(s)"
    assert {k for k, v in verdicts.items() if v} == {"fnet_distribution"}
