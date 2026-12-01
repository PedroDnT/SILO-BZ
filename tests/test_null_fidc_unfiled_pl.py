"""scripts/null_fidc_unfiled_pl.py NULLs only the PL no valid tab IV row files (#1266).

The script's SQL runs for real against an in-memory DuckDB table with the same
key, through a cursor that only translates psycopg2's %(name)s placeholders.
Tab IV is a fake fetch that returns rows in the source's own header, so the
valid keys come out of the ingest's own validation and mapping.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import date
from unittest.mock import patch

import pytest

from scripts import null_fidc_unfiled_pl as s
from src.parsers.validation import validate_cnpj
from src.pipeline.ingest_fidc import ingest_fidc_mensal

duckdb = pytest.importorskip("duckdb")


def _cnpj(base12: str) -> str:
    """A CNPJ with valid check digits, so tab IV validation keeps the row."""
    digits = [int(c) for c in base12]
    for weights in ([5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]):
        r = sum(d * w for d, w in zip(digits, weights)) % 11
        digits.append(0 if r < 2 else 11 - r)
    out = "".join(map(str, digits))
    assert validate_cnpj(out)
    return out


def _fmt(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


FILED, MISSING, NEGATIVE, ALREADY_NULL, BLANK_PL, OTHER_MONTH = (
    _cnpj(f"{i:08d}0001") for i in range(11, 17)
)
JUN = date(2019, 6, 1)
JUN30, MAY31, JUL31 = date(2019, 6, 30), date(2019, 5, 31), date(2019, 7, 31)


def _iv(cnpj, dt, pl, *, key="CNPJ_FUNDO"):
    return {key: cnpj, "DENOM_SOCIAL": "FUNDO", "DT_COMPTC": dt, "TAB_IV_A_VL_PL": pl}


def _tab_iv(year, month):
    """2019 tab IV: the CNPJ_FUNDO header, punctuated CNPJs, decimal commas."""
    if month == 6:
        return [
            _iv(_fmt(FILED), "2019-06-30", "1222654050,87"),
            _iv(_fmt(NEGATIVE), "2019-06-30", "-500,00"),
            _iv(ALREADY_NULL, "2019-06-30", "10"),
            _iv(BLANK_PL, "2019-06-30", ""),
        ]
    if month == 7:
        # A row dated in June inside the July member still counts as filed.
        return [_iv(OTHER_MONTH, "2019-06-30", "5"), _iv(FILED, "2019-07-31", "7")]
    return [_iv(FILED, f"{year}-{month:02d}-28", "1")]


def _fetch(tab=_tab_iv, calls=None):
    def fetch(year, month):
        if calls is not None:
            calls.append((year, month))
        return tab(year, month)
    return fetch


class _Cur:
    """psycopg2-shaped cursor over DuckDB: placeholders and rowcount only."""

    def __init__(self, con, log):
        self.con, self.log, self.rowcount, self._res = con, log, -1, None

    def execute(self, sql, params=None):
        self.log.append(sql)
        names = re.findall(r"%\((\w+)\)s", sql)
        translated = re.sub(r"%\((\w+)\)s", r"$\1", sql)
        self._res = self.con.execute(translated, {k: params[k] for k in set(names)} if names else None)
        if sql.lstrip().upper().startswith(("DELETE", "UPDATE")):
            self.rowcount = self._res.fetchone()[0]

    def fetchone(self):
        return self._res.fetchone()

    def fetchall(self):
        return self._res.fetchall()


class _Client:
    def __init__(self, rows):
        self.con = duckdb.connect()
        self.con.execute(
            "CREATE TABLE cvm_fidc_mensal (cnpj TEXT NOT NULL, period DATE NOT NULL, "
            "vl_total NUMERIC(20,6), vl_patrim_liq NUMERIC(20,6), vl_inadimpl NUMERIC(20,6), "
            "fetched_at DATE, UNIQUE (cnpj, period))"
        )
        self.con.executemany(
            "INSERT INTO cvm_fidc_mensal VALUES (?, ?, ?, ?, ?, DATE '2026-06-08')", rows)
        self.log: list = []
        self.closed = False

    @contextmanager
    def cursor(self):
        yield _Cur(self.con, self.log)

    def closeall(self):
        self.closed = True

    def rows(self):
        return self.con.execute(
            "SELECT cnpj, period, vl_total, vl_patrim_liq, vl_inadimpl, fetched_at "
            "FROM cvm_fidc_mensal ORDER BY 1, 2").fetchall()

    def pl(self, cnpj, period):
        return self.con.execute(
            "SELECT vl_patrim_liq FROM cvm_fidc_mensal WHERE cnpj = ? AND period = ?",
            [cnpj, period]).fetchone()[0]


SEED = [
    # (cnpj, period, vl_total, vl_patrim_liq, vl_inadimpl)
    (FILED, JUN30, 100, 1222654050.87, 3),         # filed, valid: untouched
    (MISSING, JUN30, 200, 150, 4),                 # no tab IV row: computed PL, nulled
    (NEGATIVE, JUN30, 300, 250, 5),                # filed negative: computed PL, nulled
    (ALREADY_NULL, JUN30, 400, None, 6),           # NULL already: untouched
    (BLANK_PL, JUN30, 500, None, 7),               # blank filed PL, stored NULL: untouched
    (OTHER_MONTH, JUN30, 600, 5, 8),               # filed in the July member: untouched
    (MISSING, MAY31, 210, 160, 9),                 # neighbouring months: not this month's
    (MISSING, JUL31, 220, 170, 10),
    # 2025+: the negative rule
    (FILED, date(2025, 3, 31), 1000, -42, 11),     # negative: nulled
    (MISSING, date(2025, 3, 31), 1100, 0, 12),     # zero: untouched
    (NEGATIVE, date(2025, 3, 31), 1200, 99, 13),   # positive: untouched
]
NULLED_JUN = {(MISSING, JUN30), (NEGATIVE, JUN30)}


def _only_pl_changed(before, after, nulled):
    assert len(before) == len(after)
    for b, a in zip(before, after):
        if (b[0], b[1]) in nulled:
            assert a[3] is None
            assert (a[:3], a[4:]) == (b[:3], b[4:])     # every other column as it was
        else:
            assert a == b


def test_the_keys_match_what_the_ingest_writes():
    """The valid set is exactly the (cnpj, period) the ingest upserts from the same rows."""
    rows = _tab_iv(2019, 6) + _tab_iv(2019, 7)
    captured = []

    def fake_upsert(conn, table, records, conflict_columns=None):
        captured.extend(records)
        return len(records)

    with patch("src.pipeline.ingest_fidc.upsert_rows", fake_upsert):
        ingest_fidc_mensal(None, rows)
    index = s.YearIndex(year=2019)
    s.index_member(index, _tab_iv(2019, 6), 6)
    s.index_member(index, _tab_iv(2019, 7), 7)
    assert index.valid == {(r["cnpj"], r["period"]) for r in captured}
    assert (NEGATIVE, JUN30) not in index.valid and index.rejected[(NEGATIVE, JUN30)] == s.NEGATIVE_FILED
    assert (BLANK_PL, JUN30) in index.valid
    assert index.out_of_month == 1


def test_a_current_header_with_cnpj_fundo_classe_gives_the_same_keys():
    index = s.YearIndex(year=2024)
    s.index_member(index, [_iv(_fmt(FILED), "2024-06-30", "1", key="CNPJ_FUNDO_CLASSE")], 6)
    assert index.valid == {(FILED, date(2024, 6, 30))}


def test_dry_run_reports_and_changes_nothing(caplog):
    client = _Client(SEED)
    before = client.rows()
    index = s.load_year(_fetch(), 2019)
    with caplog.at_level("INFO", logger="null_fidc_unfiled_pl"):
        rep = s.process_month(client, JUN, index, apply=False)
        s.log_month(rep, apply=False)

    assert client.rows() == before
    assert not any(q.lstrip().upper().startswith(("UPDATE", "BEGIN")) for q in client.log)
    assert {(c, p) for c, p, _v, _r in rep.targets} == NULLED_JUN
    assert dict(rep.reasons) == {s.NOT_IN_TAB_IV: 1, s.NEGATIVE_FILED: 1}
    assert (rep.rows_before, rep.pl_before, rep.updated) == (6, 4, 0)
    assert "2019-06: 6 rows before, 6 after; 4 with a PL before, 4 after; would null 2" in caplog.text
    assert f"{MISSING} 2019-06-30 vl_patrim_liq=150" in caplog.text and s.NOT_IN_TAB_IV in caplog.text


def test_apply_nulls_only_the_unfiled_and_negative_pl():
    client = _Client(SEED)
    before = client.rows()
    index = s.load_year(_fetch(), 2019)
    rep = s.process_month(client, JUN, index, apply=True)

    _only_pl_changed(before, client.rows(), NULLED_JUN)
    assert (rep.updated, rep.rows_before, rep.rows_after, rep.pl_after) == (2, 6, 6, 2)
    assert client.pl(FILED, JUN30) is not None             # valid tab IV PL kept
    assert client.pl(OTHER_MONTH, JUN30) is not None        # filed in another member, kept
    marks = [q.strip().split()[0].upper() for q in client.log]
    assert marks.index("BEGIN") < marks.index("UPDATE") < marks.index("COMMIT")
    assert not any(m == "DELETE" for m in marks)


def test_2025_plus_nulls_only_a_negative_pl():
    client = _Client(SEED)
    before = client.rows()
    calls = []
    reports = s.run(client, _fetch(calls=calls), date(2025, 3, 1), date(2025, 3, 1), apply=True)

    assert calls == []                                      # no tab IV for 2025+
    assert [len(r.targets) for r in reports] == [1]
    assert reports[0].targets[0][3] == s.NEGATIVE_2025
    _only_pl_changed(before, client.rows(), {(FILED, date(2025, 3, 31))})


def test_a_second_apply_changes_nothing():
    client = _Client(SEED)
    s.run(client, _fetch(), JUN, date(2025, 3, 1), apply=True)
    after_first = client.rows()
    client.log.clear()

    reports = s.run(client, _fetch(), JUN, date(2025, 3, 1), apply=True)

    assert client.rows() == after_first
    assert sum(len(r.targets) for r in reports) == 0
    assert not any(q.lstrip().upper().startswith("UPDATE") for q in client.log)


@pytest.mark.parametrize("broken", ["raises", "empty", "bad_header"])
def test_a_year_tab_iv_cannot_be_read_in_full_changes_nothing(broken, caplog):
    def tab(year, month):
        if month == 3:
            if broken == "raises":
                raise ConnectionError("download failed")
            if broken == "empty":
                return []
            return [{"SOMETHING_ELSE": "1"}]
        return _tab_iv(year, month)

    client = _Client(SEED)
    before = client.rows()
    with caplog.at_level("INFO", logger="null_fidc_unfiled_pl"):
        reports = s.run(client, _fetch(tab), JUN, JUN, apply=True)

    assert client.rows() == before
    assert reports[0].refused and "2019-03" in reports[0].refused
    assert "REFUSED" in caplog.text


def test_a_month_with_no_valid_key_in_it_changes_nothing():
    """Every member read, but none files June: that is a broken read, not 'nothing filed'."""
    def tab(year, month):
        return [_iv(FILED, f"{year}-{month:02d}-28", "1")] if month != 6 else [
            _iv(FILED, "2019-05-31", "1")]

    client = _Client(SEED)
    before = client.rows()
    rep = s.process_month(client, JUN, s.load_year(_fetch(tab), 2019), apply=True)
    assert client.rows() == before
    assert rep.refused == "tab IV has no valid key dated in this month"


def test_targets_over_the_share_limit_change_nothing():
    rows = [(_cnpj(f"{i:08d}0001"), JUN30, 1, 1, 1) for i in range(100, 160)]
    client = _Client(rows + [(FILED, JUN30, 1, 1, 1)])
    before = client.rows()
    rep = s.process_month(client, JUN, s.load_year(_fetch(), 2019), apply=True)
    assert client.rows() == before
    assert rep.refused and "over the 5% limit" in rep.refused


def test_a_refused_month_shows_its_samples_and_stays_out_of_the_totals(caplog):
    rows = [(_cnpj(f"{i:08d}0001"), JUN30, 1, 1, 1) for i in range(100, 160)]
    client = _Client(rows + [(FILED, JUN30, 1, 1, 1)])
    with caplog.at_level("INFO", logger="null_fidc_unfiled_pl"):
        s.run(client, _fetch(), JUN, JUN, apply=False)
    assert "2019-06: REFUSED" in caplog.text
    assert "refused 60 (not_in_tab_iv 60)" in caplog.text
    assert f"{rows[0][0]} 2019-06-30" in caplog.text
    assert "(dry run): 0 targets (none); 0 nulled; 1 months refused: 2019-06" in caplog.text


def test_a_failed_update_is_rolled_back(monkeypatch):
    client = _Client(SEED)
    before = client.rows()
    # An update wider than one key: it would also null the valid row.
    monkeypatch.setattr(s, "UPDATE_SQL", "UPDATE cvm_fidc_mensal SET vl_patrim_liq = NULL "
                        "WHERE period >= %(first)s AND period < %(next_first)s "
                        "AND vl_patrim_liq IS NOT NULL AND %(cnpj)s = %(cnpj)s AND %(period)s = %(period)s")
    with pytest.raises(RuntimeError, match="rolled back"):
        s.process_month(client, JUN, s.load_year(_fetch(), 2019), apply=True)
    assert client.rows() == before
    assert client.log[-1] == "ROLLBACK"


def test_a_row_restated_between_read_and_update_is_kept_and_the_month_rolled_back():
    """Review finding on #1272: the targets are read before BEGIN, so another writer
    can restate a row in between. The UPDATE re-checks the value it judged."""
    client = _Client(SEED)
    restated = 999

    class _Racing(_Cur):
        def execute(self, sql, params=None):
            if sql == "BEGIN":      # a daily ingest restates MISSING just before the update
                self.con.execute("UPDATE cvm_fidc_mensal SET vl_patrim_liq = ? "
                                 "WHERE cnpj = ? AND period = ?", [restated, MISSING, JUN30])
            super().execute(sql, params)

    @contextmanager
    def cursor():
        yield _Racing(client.con, client.log)

    client.cursor = cursor
    with pytest.raises(RuntimeError, match="rolled back"):
        s.process_month(client, JUN, s.load_year(_fetch(), 2019), apply=True)
    assert client.pl(MISSING, JUN30) == restated         # the restated value survives
    assert client.pl(NEGATIVE, JUN30) == 250             # the month is rolled back as a whole
    assert client.log[-1] == "ROLLBACK"


def test_the_year_is_fetched_once_for_its_months():
    calls = []
    s.run(_Client(SEED), _fetch(calls=calls), date(2019, 5, 1), date(2019, 7, 1), apply=False)
    assert calls == [(2019, m) for m in range(1, 13)]


def test_every_statement_is_bounded_to_one_month():
    for sql in (s.MONTH_ROWS_SQL, s.PL_ROWS_SQL, s.UPDATE_SQL):
        assert "%(first)s" in sql and "%(next_first)s" in sql, sql
    assert "DELETE" not in s.UPDATE_SQL.upper()
    assert "SET vl_patrim_liq = NULL" in s.UPDATE_SQL and "fetched_at" not in s.UPDATE_SQL
    for sql in (s.MONTH_ROWS_SQL, s.PL_ROWS_SQL, s.UPDATE_SQL):
        assert "fetched_at" not in sql


def test_arguments():
    args, start, end = s.parse_args(["--start", "2019-06", "--end", "2019-07"])
    assert (args.apply, start, end) == (False, JUN, date(2019, 7, 1))      # dry run by default
    args, start, _ = s.parse_args(["--apply"])
    assert args.apply is True and start == date(2013, 1, 1)
    for bad in (["--dry-run", "--apply"], ["--start", "2019-13"], ["--start", "2012-12"],
                ["--start", "2019-07", "--end", "2019-06"], ["--max-share", "0"]):
        with pytest.raises(SystemExit):
            s.parse_args(bad)


def test_main_goes_through_pg_client_and_exits_1_on_a_refusal(monkeypatch):
    client = _Client(SEED)
    monkeypatch.setattr("src.store.pg_client.get_pg_client", lambda: client)
    assert s.main(["--start", "2019-06", "--end", "2019-06"], fetch=_fetch()) == 0
    assert client.closed
    assert client.pl(MISSING, JUN30) is not None            # no --apply, nothing changed

    def broken(year, month):
        raise ConnectionError("down")
    assert s.main(["--start", "2019-06", "--end", "2019-06", "--apply"], fetch=broken) == 1
    assert client.pl(MISSING, JUN30) is not None
