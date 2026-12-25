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
from src.fetchers.rj.sites import ACCESS, DECISIONS, KNOWN_DEAD, OUTAGE, SITES, Decision, decision_at
from src.pipeline import ingest_log, ingest_rj
from src.pipeline.ingest_rj import RJIngestor
from src.pipeline.rj_lifecycle import (ACTIVE, DOWN, FAILING, GRACE, SUSPENDED, UNOBSERVED, Receipt,
                                       read_receipts, state_at)

ROOT = Path(__file__).resolve().parents[1]
DOWN_NOW = ("flyrec.com.br", "ecconsultoria.com.br", "fatorfiscal.com.br")
FLY = next(s for s in SITES if s.domain == "flyrec.com.br")
FLY_LIST = (ROOT / "tests/fixtures/rj/flyrec.com.br__list.html").read_text(encoding="utf-8")


def site_of(domain):
    return next(s for s in SITES if s.domain == domain)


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

    def _last_ok(self, source):
        return self._last

    def _stored_cases(self, source):
        return self._stored

    def _has_stored_documents(self, source):
        return self._stored > 0

    def _known_cases(self, source, numbers):
        return min(self._stored, len(numbers))

    def _check_documents(self, client, source):
        return 0


def collect(site, routes, days_down, decisions=()):
    """One run. Returns (audit status, audit message, tables written, whether the run failed)."""
    audit, written = [], {}

    def finish(client, run_id, entity, doc_type, *, status, rows, error, **_):
        audit.append((status, error))

    ing = Ingestor(routes, datetime.now(timezone.utc) - timedelta(days=days_down))
    at = lambda domain, day: decision_at(domain, day, tuple(decisions))  # noqa: E731
    with patch.object(ingest_log, "start", lambda *a, **k: None), \
            patch.object(ingest_log, "finish", finish), \
            patch.object(ingest_rj, "decision_at", at), \
            patch.object(ingest_rj, "upsert_rows",
                         side_effect=lambda pg, t, r, **k: written.setdefault(t, r) and len(r)):
        try:
            asyncio.run(ing.collect([site]))
            failed = False
        except RuntimeError:
            failed = True
    (status, message), = audit
    return status, message, written, failed


def outage(domain=FLY.domain, decided=-1, review=10, **kw):
    today = datetime.now(ingest_rj.BRT).date()
    return Decision(domain, OUTAGE, today + timedelta(days=decided), "#1404", "site down",
                    review_by=today + timedelta(days=review), **kw)


# --- What ships: no source is suspended by this change ---------------------------

def test_the_three_sites_stay_active_and_guarded():
    for domain in DOWN_NOW:
        assert site_of(domain).guard_document_loss
        assert domain not in KNOWN_DEAD
        assert not [d for d in DECISIONS if d.domain == domain]


def test_the_register_holds_only_the_three_access_decisions_already_in_force():
    assert {(d.domain, d.kind, d.evidence) for d in DECISIONS} == {
        ("mdse.com.br", ACCESS, "#943"), ("administracaojudicialrs.com.br", ACCESS, "#943"),
        ("ativosajce.com.br", ACCESS, "#1334")}
    assert KNOWN_DEAD == {d.domain: d.reason for d in DECISIONS}


def test_an_outage_decision_names_a_collected_site():
    assert {d.domain for d in DECISIONS if d.kind == OUTAGE and d.ended_on is None} <= {s.domain for s in SITES}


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


def test_a_real_return_is_collected_without_help():
    status, _, written, failed = collect(FLY, pages(FLY_LIST), 20)
    assert (status, failed) == ("ok", False)
    assert len(written["rj_case"]) == 2 and len(written["rj_document"]) == 2
    assert not any("first_seen_at" in row for rows in written.values() for row in rows)


# --- A suspension mutes the alarm for a limited time, and nothing else ----------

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
    ended = replace(outage(), ended_on=datetime.now(ingest_rj.BRT).date())
    assert collect(FLY, pages(FLY_LIST), 20, [ended])[0] == "ok"
    assert collect(FLY, http_500, 20, [ended])[0] == "error"


@pytest.mark.parametrize("change", [
    {"review_by": None}, {"review_by": date(2027, 2, 1)}, {"review_by": date(2026, 12, 25)},
    {"evidence": ""}, {"reason": ""}, {"decided_by": ""}, {"kind": "dead"}])
def test_a_decision_without_evidence_or_a_near_review_date_is_refused(change):
    good = Decision(FLY.domain, OUTAGE, date(2026, 12, 25), "#1404", "site down", review_by=date(2027, 1, 24))
    with pytest.raises(ValueError):
        replace(good, **change)


# --- State on a past date ---------------------------------------------------------

def at(day, hour=12):
    return datetime(2026, 12, day, hour, tzinfo=timezone.utc)


OK = "cases=2 documents=2 checked=0 no_number=0 failed=0"
UNREACHABLE = "site unreachable: robots.txt HTTP 500"
# The real shape of the outage: ok, seven days skipped, then error (cvm_ingest_log, December 2026).
RECEIPTS = ([Receipt(at(d), "ok", OK) for d in (8, 9)]
            + [Receipt(at(d), "skipped", UNREACHABLE) for d in range(10, 16)]
            + [Receipt(at(d), "error", f"SiteDownTooLongError: x: {UNREACHABLE}") for d in range(16, 26)])


@pytest.mark.parametrize("day, state", [(9, ACTIVE), (12, GRACE), (20, DOWN)])
def test_the_state_follows_the_receipts(day, state):
    s = state_at(FLY.domain, RECEIPTS, at(day, 13))
    assert s.state == state and s.last_ok == at(min(day, 9))
    assert s.failing_since == (None if state == ACTIVE else at(10))


def test_recovery_is_the_first_ok_after_a_failure_and_later_runs_do_not_move_it():
    back = RECEIPTS + [Receipt(at(26), "ok", OK), Receipt(at(27), "ok", OK)]
    s = state_at(FLY.domain, back, at(27, 13))
    assert (s.state, s.recovered_at, s.failing_since, s.last_ok) == (ACTIVE, at(26), None, at(27))


def test_later_receipts_and_decisions_do_not_change_an_earlier_state():
    decision = Decision(FLY.domain, OUTAGE, date(2026, 12, 26), "#1404", "site down", review_by=date(2027, 1, 20))
    before = state_at(FLY.domain, RECEIPTS, at(20, 13), ())
    later = RECEIPTS + [Receipt(at(26), "skipped", "suspended by owner: " + UNREACHABLE)]
    assert state_at(FLY.domain, later, at(20, 13), (decision,)) == before
    assert state_at(FLY.domain, later, at(26, 13), (decision,)).state == SUSPENDED
    # Ending the decision keeps the entry, so the day it was in force still reads suspended.
    ended = replace(decision, ended_on=date(2026, 12, 28))
    assert state_at(FLY.domain, later, at(26, 13), (ended,)).state == SUSPENDED


def test_an_alarm_is_not_hidden_by_a_decision():
    decision = Decision(FLY.domain, OUTAGE, date(2026, 12, 19), "#1404", "site down", review_by=date(2027, 1, 10))
    answers = [Receipt(at(20), "error", "SuspendedSiteAnswersError: x: answers again")]
    assert state_at(FLY.domain, answers, at(20, 13), (decision,)).state == FAILING


def test_our_own_gap_is_unobserved_not_an_outage():
    assert state_at(FLY.domain, [], at(9)).state == UNOBSERVED
    s = state_at(FLY.domain, RECEIPTS[:2], at(12, 13))
    assert (s.state, s.failing_since) == (UNOBSERVED, None)


def test_a_parser_failure_is_not_reported_as_an_outage():
    broken = [Receipt(at(16), "error", "EmptySiteError: x: no case found but 8 cases are stored")]
    assert state_at(FLY.domain, broken, at(16, 13)).state == FAILING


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
            return [("aj_site:flyrec.com.br", at(9), "ok", OK)]

    class Pg:
        def cursor(self):
            return Cur()

    assert read_receipts(Pg(), at(10)) == {FLY.domain: [Receipt(at(9), "ok", OK)]}
    (sql, params), = seen
    assert sql.startswith("SELECT") and "finished_at <= ?" in sql and params == (at(10),)


# --- The internal view ---------------------------------------------------------------

def test_the_observation_view_is_internal_and_leaves_rj_coverage_alone():
    sql = (ROOT / "src/store/analytical/36_rj_coverage.sql").read_text(encoding="utf-8")
    assert "REVOKE ALL ON public.rj_source_observation FROM PUBLIC" in sql
    assert not re.search(r"^\s*GRANT\b", sql, re.M)
    assert sql.count("CREATE OR REPLACE VIEW") == 2
    workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
    assert "-f tests/sql/rj_source_observation_behaviour.sql" in workflow
