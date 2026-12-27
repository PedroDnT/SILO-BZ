"""Source lifecycle: receipts supply the facts, a dated decision is the only suspension (#1404)."""
import asyncio
import re
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from src.fetchers.rj.client import PoliteClient
from src.fetchers.rj import sites
from src.fetchers.rj.sites import (ACCESS, ADAPTERS, DECISIONS, HOLD, OUTAGE, Decision,
                                   collection_plan, decision_at)
from src.pipeline.resolve_rj import Resolution, _site_for, resolve_case
from src.pipeline import ingest_log, ingest_rj
from src.pipeline.ingest_rj import RJIngestor
from src.pipeline.rj_lifecycle import (ACTIVE, DOWN, FAILING, GRACE, SUSPENDED, UNOBSERVED, Receipt,
                                       read_receipts, state_at)

ROOT = Path(__file__).resolve().parents[1]
DOWN_NOW = ("flyrec.com.br", "ecconsultoria.com.br", "fatorfiscal.com.br")
FLY = next(s for s in ADAPTERS if s.domain == "flyrec.com.br")
FLY_LIST = (ROOT / "tests/fixtures/rj/flyrec.com.br__list.html").read_text(encoding="utf-8")


def site_of(domain):
    return next(s for s in ADAPTERS if s.domain == domain)


def http_500(request):
    return httpx.Response(500)


def nxdomain(request):
    raise httpx.ConnectError("[Errno -2] Name or service not known", request=request)


def pages(body, status=200):
    def respond(request):
        return httpx.Response(404) if request.url.path == "/robots.txt" else httpx.Response(status, text=body)
    return respond


class Ingestor(RJIngestor):
    """The database is a few counts; ``written`` records every upsert."""

    def __init__(self, routes, last_ok, stored=2):
        self._pg, self._head_budget = object(), 0
        self._client_factory = lambda: PoliteClient(transport=httpx.MockTransport(routes), sleep=lambda _: None)
        self._last, self._stored = last_ok, stored

    def _last_ok(self, source, as_of):
        return self._last

    def _stored_cases(self, source):
        return self._stored

    def _has_stored_documents(self, source):
        return self._stored > 0

    def _known_cases(self, source, numbers):
        return min(self._stored, len(numbers))

    def _check_documents(self, client, source):
        return 0


NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)


def collect(site, routes, days_down, decisions=(), *, seen_at=NOW, dead=None):
    """One run. Returns (audit status, audit message, tables written, whether the run failed)."""
    audit, written = [], {}

    def finish(client, run_id, entity, doc_type, *, status, rows, error, **_):
        audit.append((status, error))

    ing = Ingestor(routes, seen_at - timedelta(days=days_down))
    with patch.object(ingest_log, "start", lambda *a, **k: None), \
            patch.object(ingest_log, "finish", finish), \
            patch.object(sites, "DECISIONS", tuple(decisions)), \
            patch.object(ingest_rj, "upsert_rows",
                         side_effect=lambda pg, t, r, **k: written.setdefault(t, r) and len(r)):
        try:
            asyncio.run(ing.collect([site], dead, seen_at=seen_at))
            failed = False
        except RuntimeError:
            failed = True
    (status, message), = audit
    return status, message, written, failed


def outage(domain=FLY.domain, decided=-1, review=10, **kw):
    today = NOW.astimezone(ingest_rj.BRT).date()
    return Decision(domain, OUTAGE, today + timedelta(days=decided), "#1404", "site down", "owner",
                    review_by=today + timedelta(days=review), **kw)


# The 25 December decision governs dispatch, never historical observations.

def test_register_and_adapter_partition():
    previous, access = collection_plan(date(2026, 12, 24))
    active, dead = collection_plan(date(2026, 12, 25))
    assert len(previous) == len(ADAPTERS) == 73
    assert len(active) == 70 and len(dead) == 6
    assert set(access) == {"mdse.com.br", "administracaojudicialrs.com.br", "ativosajce.com.br"}
    assert set(dead) - set(access) == set(DOWN_NOW)
    assert not {s.domain for s in active} & dead.keys()
    assert all(decision_at(d, date(2026, 12, 25)).kind == ACCESS for d in access)
    for domain in DOWN_NOW:
        d = decision_at(domain, date(2026, 12, 25))
        assert (d.kind, d.evidence, d.decided_by, d.ended_on, d.review_by) == (
            HOLD, "#1404", "owner, #1508", None, None)
        assert decision_at(domain, date(2026, 12, 24)) is None
        assert site_of(domain).guard_document_loss
        assert _site_for(domain) is site_of(domain)
        assert domain in collection_plan(date(2027, 2, 1))[1]


@pytest.mark.parametrize("domain", DOWN_NOW)
def test_owner_hold_blocks_direct_collection_and_resolver(domain):
    def forbidden(*args):
        pytest.fail("no HTTP, not even robots.txt")

    site = site_of(domain)
    d = decision_at(domain, NOW.date())
    # A stale explicit selection must produce exactly one audit row.
    result = collect(site, forbidden, 40, DECISIONS, dead={domain: "stale"})
    assert result == ("skipped", d.reason, {}, False)
    ing = RJIngestor(pg=object(), client_factory=forbidden)
    assert ing._collect_sync(site, NOW).status == "skipped"
    out = Resolution()
    assert not resolve_case(None, "1" * 20, domain, site.aj_name, NOW, out)
    assert out == Resolution()


@pytest.mark.parametrize("kind", [ACCESS, HOLD])
def test_brt_boundaries_future_start_and_future_end_in_one_process(kind, monkeypatch):
    start = datetime(2026, 12, 25, 3, tzinfo=timezone.utc)
    end = start + timedelta(days=2)
    d = Decision(FLY.domain, kind, start.date(), "#1404", "hold", "owner", ended_on=end.date())
    monkeypatch.setattr(sites, "DECISIONS", (d,))
    for cutoff, suspended in [(start - timedelta(microseconds=1), False), (start, True),
                              (end - timedelta(microseconds=1), True), (end, False)]:
        day = cutoff.astimezone(sites.BRT).date()
        active, dead = collection_plan(day)
        assert (FLY.domain in dead) == suspended
        assert (FLY in active) != suspended
        result = collect(FLY, pages(FLY_LIST), 20, [d], seen_at=cutoff)
        if suspended:
            assert result == ("skipped", "hold", {}, False)
        else:
            assert result[0] == "ok" and len(result[2]["rj_document"]) == 2


def test_ended_hold_rechecks_a_stale_skip_and_requires_real_recovery(monkeypatch):
    ended = replace(decision_at(FLY.domain, NOW.date()), ended_on=date(2026, 12, 27))
    monkeypatch.setattr(sites, "DECISIONS", (ended,))
    ing = Ingestor(pages(FLY_LIST), NOW - timedelta(days=30))
    with patch.object(ingest_log, "upsert_rows") as audit, patch.object(
            ingest_rj, "upsert_rows", side_effect=lambda pg, t, rows, **kw: len(rows)):
        result = asyncio.run(ing.collect([], {FLY.domain: ended.reason}, seen_at=NOW + timedelta(days=1)))
    assert result == {FLY.domain: 4}
    start, finish = [call.args[2][0] for call in audit.call_args_list]
    assert start["run_id"] == finish["run_id"] and finish["status"] == "ok"
    assert collect(FLY, http_500, 20, [ended], seen_at=NOW + timedelta(days=1))[0] == "error"


def test_no_silent_overlap_or_empty_interval():
    d = decision_at(FLY.domain, NOW.date())
    with pytest.raises(ValueError, match="overlapping"):
        decision_at(FLY.domain, NOW.date(), (d, replace(d, kind=ACCESS)))
    for day in (d.decided_on, d.decided_on - timedelta(days=1)):
        with pytest.raises(ValueError):
            replace(d, ended_on=day)
    with pytest.raises(ValueError):
        replace(d, review_by=NOW.date())
    assert decision_at(FLY.domain, NOW.date(), (replace(d, ended_on=NOW.date()),
                                                replace(d, decided_on=NOW.date(), kind=ACCESS))).kind == ACCESS


# --- #1376: the outage policy of a site nobody suspended ------------------------

@pytest.mark.parametrize("domain", DOWN_NOW)
@pytest.mark.parametrize("routes", [http_500, nxdomain], ids=["http", "dns"])
@pytest.mark.parametrize("days, status", [(6.9, "skipped"), (7.1, "error")])
def test_grace_then_alert(domain, routes, days, status):
    got, message, written, failed = collect(site_of(domain), routes, days)
    assert (got, written, failed) == (status, {}, status == "error")
    assert "site unreachable: robots.txt" in message


@pytest.mark.parametrize("domain", DOWN_NOW)
@pytest.mark.parametrize("routes", [pages("<h1>Domain for sale</h1>"), pages("gone", 404)],
                         ids=["parked page", "404"])
def test_an_answer_without_cases_is_not_a_recovery(domain, routes):
    status, _, written, failed = collect(site_of(domain), routes, 20)
    assert (status, written, failed) == ("error", {}, True)


def test_a_return_without_documents_fails_before_any_write():
    # Without its case text the block is not a case, so keep the text and break only the links' target.
    body = FLY_LIST.replace("https://flyrec.com.br/flwp/wp-content/uploads", "https://cdn.example/wp-content/uploads")
    status, message, written, failed = collect(FLY, pages(body), 20)
    assert (status, written, failed) == ("error", {}, True)
    assert "MissingDocumentsError" in message


def test_an_unsuspended_site_with_real_documents_recovers():
    status, _, written, failed = collect(FLY, pages(FLY_LIST), 20)
    assert (status, failed) == ("ok", False)
    assert len(written["rj_case"]) == 2 and len(written["rj_document"]) == 2
    assert not any("first_seen_at" in row for rows in written.values() for row in rows)


# --- A separately authorized OUTAGE probe never writes cases or links ---------

def test_a_suspended_site_that_is_down_is_skipped_and_says_who_decided():
    status, message, written, failed = collect(FLY, http_500, 20, [outage()])
    assert (status, written, failed) == ("skipped", {}, False)
    assert "suspended by owner" in message and "#1404" in message and "review by" in message


def test_the_alarm_returns_after_the_review_date():
    last_day = collect(FLY, http_500, 40, [outage(decided=-10, review=0)])
    overdue = collect(FLY, http_500, 40, [outage(decided=-10, review=-1)])
    assert last_day[0] == "skipped"
    assert (overdue[0], overdue[2], overdue[3]) == ("error", {}, True)
    assert "ReviewOverdueError" in overdue[1]


@pytest.mark.parametrize("routes, cases", [(pages(FLY_LIST), 2), (pages("<h1>Domain for sale</h1>"), 0)],
                         ids=["the site", "another page"])
def test_a_suspended_site_that_answers_alerts_and_never_writes_or_logs_ok(routes, cases):
    status, message, written, failed = collect(FLY, routes, 20, [outage()])
    assert (status, written, failed) == ("error", {}, True)
    assert f"answers again: cases={cases} already_stored={cases}" in message


def test_a_suspended_site_that_answers_404_alerts():
    status, _, written, failed = collect(FLY, pages("gone", 404), 20, [outage()])
    assert (status, written, failed) == ("error", {}, True)


def test_an_ended_decision_returns_the_site_to_the_normal_policy():
    ended = replace(outage(), ended_on=NOW.astimezone(ingest_rj.BRT).date())
    assert collect(FLY, pages(FLY_LIST), 20, [ended])[0] == "ok"
    assert collect(FLY, http_500, 20, [ended])[0] == "error"


@pytest.mark.parametrize("change", [
    {"review_by": None}, {"review_by": date(2027, 2, 1)}, {"review_by": date(2026, 12, 25)},
    {"evidence": ""}, {"reason": ""}, {"decided_by": ""}, {"kind": "dead"}])
def test_a_decision_without_evidence_or_a_near_review_date_is_refused(change):
    good = Decision(FLY.domain, OUTAGE, date(2026, 12, 25), "#1404", "site down", "owner", review_by=date(2027, 1, 24))
    with pytest.raises(ValueError):
        replace(good, **change)


# --- State on a past date ---------------------------------------------------------

OK = "cases=2 documents=2 checked=0 no_number=0 failed=0"
UNREACHABLE = "site unreachable: robots.txt HTTP 500"
TOO_LONG = "SiteDownTooLongError: flyrec.com.br: " + UNREACHABLE + "; last ok run 2026-12-09"
TIMEOUT = "FetchError: https://flyrec.com.br/robots.txt: HTTP None (ConnectTimeout: timed out)"
BARRED = "RobotsDisallowed: https://flyrec.com.br/processos/"


def r(stamp, status, message=OK):
    return Receipt(datetime.fromisoformat(stamp + "+00:00"), status, message)


# Rows of cvm_ingest_log for one site, copied on 2026-12-25 (UTC; not every row).
RECEIPTS = [
    r("2026-10-14T07:41:38", "ok"), r("2026-10-14T11:04:56", "error", TIMEOUT), r("2026-10-14T12:09:42", "ok"),
    r("2026-10-18T12:05:08", "ok"),
    # no row from 2026-10-19 to 2026-12-06: the collector was stopped (#877)
    r("2026-12-07T11:33:02", "ok"), r("2026-12-08T11:53:16", "error", TIMEOUT), r("2026-12-09T07:36:29", "ok"),
    r("2026-12-09T12:27:13", "error", BARRED), r("2026-12-10T11:32:59", "error", BARRED),
    r("2026-12-10T18:52:43", "skipped", UNREACHABLE), r("2026-12-12T12:08:06", "skipped", UNREACHABLE),
    r("2026-12-14T11:33:18", "skipped", UNREACHABLE), r("2026-12-15T12:14:10", "skipped", UNREACHABLE),
    r("2026-12-16T11:58:07", "error", TOO_LONG), r("2026-12-20T11:29:46", "error", TOO_LONG),
    r("2026-12-25T11:31:23", "error", TOO_LONG)]


def when(stamp):
    return datetime.fromisoformat(stamp + "+00:00")


@pytest.mark.parametrize("as_of, state, last_ok", [
    ("2026-10-14T11:30:00", DOWN, "2026-10-14T07:41:38"),       # logged as an error before #1376
    ("2026-10-14T13:00:00", ACTIVE, "2026-10-14T12:09:42"),
    ("2026-11-15T12:00:00", UNOBSERVED, "2026-10-18T12:05:08"),  # our gap, not the site's
    ("2026-12-09T08:00:00", ACTIVE, "2026-12-09T07:36:29"),
    ("2026-12-10T12:00:00", FAILING, "2026-12-09T07:36:29"),     # the documented limit of the old rows
    ("2026-12-14T12:00:00", GRACE, "2026-12-09T07:36:29"),
    ("2026-12-20T12:00:00", DOWN, "2026-12-09T07:36:29"),
    ("2026-12-25T12:00:00", DOWN, "2026-12-09T07:36:29")])
def test_the_state_on_a_date_from_the_pr_receipts(as_of, state, last_ok):
    s = state_at(RECEIPTS, when(as_of))
    assert (s.state, s.last_ok) == (state, when(last_ok))


def test_recovery_is_the_first_ok_after_a_failure_and_later_runs_do_not_move_it():
    s = state_at(RECEIPTS, when("2026-12-14T12:00:00"))
    assert (s.failing_since, s.recovered_at) == (when("2026-12-09T12:27:13"), when("2026-12-09T07:36:29"))
    back = RECEIPTS + [r("2026-12-26T11:00:00", "ok"), r("2026-12-27T11:00:00", "ok")]
    s = state_at(back, when("2026-12-27T12:00:00"))
    assert (s.state, s.recovered_at, s.failing_since, s.last_ok) == (
        ACTIVE, when("2026-12-26T11:00:00"), None, when("2026-12-27T11:00:00"))


def test_a_later_receipt_does_not_change_an_earlier_state():
    then = when("2026-12-14T12:00:00")
    later = RECEIPTS + [r("2026-12-26T11:00:00", "skipped", "suspended by owner on 2026-12-26: " + UNREACHABLE)]
    assert state_at(later, then) == state_at([x for x in RECEIPTS if x.finished_at <= then], then)
    assert state_at(later, when("2026-12-26T12:00:00")).state == SUSPENDED


def test_a_backdated_decision_cannot_rewrite_a_past_day(monkeypatch):
    then = when("2026-12-14T12:00:00")
    before = state_at(RECEIPTS, then)
    backdated = Decision(FLY.domain, OUTAGE, date(2026, 12, 10), "#1404", "site down", "owner",
                         review_by=date(2027, 1, 5))
    monkeypatch.setattr("src.fetchers.rj.sites.DECISIONS", (backdated,))
    assert state_at(RECEIPTS, then) == before and before.state == GRACE


@pytest.mark.parametrize("status, message, state", [
    ("skipped", "known dead since 2026-10-13: HTTP 403 to the GitHub runners on every run", SUSPENDED),
    ("skipped", "site unreachable: robots.txt (ConnectError: [Errno -2] Name or service not known)", GRACE),
    ("error", "EmptySiteError: x: no case found (0 case pages read, 0 failed) but 8 cases are stored", FAILING),
    ("error", "FetchError: https://x.example/recuperacoes-judiciais/: HTTP 404", FAILING),
    ("error", "FetchError: https://x.example/processos: HTTP None (TooManyRedirects: loop)", FAILING),
    ("error", "SuspendedSiteAnswersError: x: answers again: cases=2", FAILING),
    ("error", "ReviewOverdueError: x: site unreachable: robots.txt HTTP 500; the decision", DOWN)])
def test_the_state_of_each_kind_of_receipt(status, message, state):
    assert state_at([r("2026-12-16T11:00:00", status, message)], when("2026-12-16T12:00:00")).state == state


def test_no_receipt_is_unobserved():
    assert state_at([], when("2026-12-16T12:00:00")).state == UNOBSERVED


def test_read_receipts_only_reads_and_stops_at_the_date():
    seen = []

    class Cur:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params):
            seen.append((sql % tuple("?" for _ in params), params))

        def fetchall(self):
            return [("aj_site:flyrec.com.br", when("2026-12-09T07:36:29"), "ok", OK)]

    class Pg:
        def cursor(self):
            return Cur()

    as_of = when("2026-12-10T00:00:00")
    assert read_receipts(Pg(), as_of) == {FLY.domain: [r("2026-12-09T07:36:29", "ok")]}
    (sql, params), = seen
    assert sql.startswith("SELECT") and "finished_at <= ?" in sql and params == (as_of,)


# --- The internal view ---------------------------------------------------------------

def test_the_observation_view_is_internal_and_leaves_rj_coverage_alone():
    sql = (ROOT / "src/store/analytical/36_rj_coverage.sql").read_text(encoding="utf-8")
    assert "REVOKE ALL ON public.rj_source_observation FROM PUBLIC" in sql
    assert not re.search(r"^\s*GRANT\b", sql, re.M)
    assert sql.count("CREATE OR REPLACE VIEW") == 2
    workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
    assert "-f tests/sql/rj_source_observation_behaviour.sql" in workflow


def test_receipts_survive_decision_and_first_true_recovery():
    skip = r("2026-12-26T11:00:00", "skipped", decision_at(FLY.domain, NOW.date()).reason)
    error = r("2026-12-27T11:00:00", "error", "MissingDocumentsError: no links")
    good = r("2026-12-28T11:00:00", "ok")
    rows = [good, error, skip, *RECEIPTS]
    assert state_at(rows, when("2026-12-25T23:59:59")).state == DOWN
    held = state_at(rows, skip.finished_at)
    assert held.state == SUSPENDED and held.last_ok == when("2026-12-09T07:36:29")
    assert held.failing_since == when("2026-12-09T12:27:13")
    assert state_at(rows, error.finished_at).state == FAILING
    assert state_at(rows, good.finished_at).recovered_at == good.finished_at
    assert state_at(rows, good.finished_at - timedelta(microseconds=1)).last_ok == held.last_ok


def test_full_dispatch_one_receipt_per_domain_and_no_duplicate_calls():
    active, dead = collection_plan(NOW.date())
    ing = RJIngestor(pg=object())
    with patch.object(ing, "_collect_sync", return_value=ingest_rj.Outcome(1)) as fetch, \
            patch.object(ingest_log, "upsert_rows") as audit:
        result = asyncio.run(ing.collect([*ADAPTERS, FLY], dead, seen_at=NOW))
    assert len(result) == 76 and fetch.call_count == 70
    assert {call.args[0].domain for call in fetch.call_args_list} == {s.domain for s in active}
    assert all(call.args[1] == NOW for call in fetch.call_args_list)
    rows = [call.args[2][0] for call in audit.call_args_list]
    starts = {row["run_id"] for row in rows if row["status"] == "running"}
    finishes = [row for row in rows if row["status"] != "running"]
    assert len(rows) == 152 and len(starts) == len(finishes) == 76
    assert starts == {row["run_id"] for row in finishes}
    assert len({row["doc_type"] for row in finishes}) == 76
    assert {row["doc_type"]: row["error_msg"] for row in finishes if row["status"] == "skipped"} == {
        "aj_site:" + d: reason for d, reason in dead.items()}


def test_cli_recalculates_plan_across_midnight(monkeypatch):
    start = datetime(2027, 1, 1, 3, tzinfo=timezone.utc)
    stop = start + timedelta(days=1)
    decision = Decision(FLY.domain, ACCESS, start.date(), "#1404", "hold", "owner", ended_on=stop.date())
    monkeypatch.setattr(sites, "DECISIONS", (decision,))
    with patch.object(ingest_rj, "datetime") as clock, patch.object(ingest_rj, "RJIngestor", autospec=True) as cls:
        for when_run, held in [(start - timedelta(seconds=1), False), (start, True), (stop, False)]:
            clock.now.return_value = when_run
            ingest_rj.main(["--site", FLY.domain, "--site", FLY.domain])
            call = cls.return_value.collect.call_args
            assert call.kwargs == {"seen_at": when_run}
            assert call.args == (([], {FLY.domain: "hold"}) if held else ([FLY], {}))


def test_historical_cli_uses_end_of_local_day():
    from src.pipeline import rj_lifecycle
    with patch.object(rj_lifecycle, "get_pg_client", return_value=object()), \
            patch.object(rj_lifecycle, "read_receipts", return_value={}) as read:
        rj_lifecycle.main(["--as-of", "2026-12-25"])
    assert read.call_args.args[1] == datetime(2026, 12, 26, 2, 59, 59, 999999, tzinfo=timezone.utc)


def test_invalid_probe_and_naive_cutoffs_are_rejected(monkeypatch):
    monkeypatch.setattr(sites, "DECISIONS", (outage("missing.example"),))
    with pytest.raises(ValueError, match="needs an adapter"):
        collection_plan(NOW.date())
    with pytest.raises(ValueError, match="timezone"):
        state_at([], NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="timezone"):
        asyncio.run(RJIngestor(pg=object()).collect([FLY], seen_at=NOW.replace(tzinfo=None)))
