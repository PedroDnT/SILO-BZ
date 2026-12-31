"""The state of each RJ source on a given date, from its receipts (#1404).

    python -m src.pipeline.rj_lifecycle                       # now
    python -m src.pipeline.rj_lifecycle --as-of 2026-12-14    # as known at the end of that day, UTC-3

Read-only. ``state_at`` uses only ``cvm_ingest_log`` rows finished by ``as_of``. The
collector writes the decision it obeyed into the row, so this module does not read
``sites.DECISIONS``: a decision added or dated later never changes an earlier answer.

Limits. ``rj_case.last_seen_at`` is overwritten on every run, so it is not read: the
past is in the receipts and in ``first_seen_at``. A receipt is reported as it was
logged: an ``ok`` run that found no document reads ``active``, and a robots.txt 5xx
logged as ``RobotsDisallowed`` before #1376 reads ``failing``, because that row cannot
be told apart from a real robots.txt bar.
"""

from __future__ import annotations

import argparse
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Sequence
from zoneinfo import ZoneInfo

from src.store.pg_client import get_pg_client

BRT = ZoneInfo("America/Sao_Paulo")
# The collector runs daily, so two days without a receipt is our gap, not the site's.
UNOBSERVED_AFTER = timedelta(days=2)

ACTIVE = "active"              # the last run read it
GRACE = "grace"                # down, inside the grace period: skipped (#1376)
DOWN = "down"                  # no answer or a 5xx, logged as an error
FAILING = "failing"            # it answers, but the run failed: adapter, robots.txt, 4xx, lost links
SUSPENDED = "suspended"        # skipped because of a recorded decision
UNOBSERVED = "unobserved"      # we did not try: says nothing about the site

_UNREACHABLE = "site unreachable:"
# How the same outage was logged before #1376.
_OLD_OUTAGE = re.compile(r"^FetchError: \S+: HTTP (5\d\d|None \((\w*Timeout|ConnectError|ReadError|RemoteProtocolError))")


@dataclass(frozen=True)
class Receipt:
    finished_at: datetime
    status: str
    message: str = ""


@dataclass(frozen=True)
class SourceState:
    state: str
    last_ok: Optional[datetime] = None
    failing_since: Optional[datetime] = None
    recovered_at: Optional[datetime] = None  # the ok run that ended the latest failure
    reason: str = ""


def state_at(receipts: Iterable[Receipt], as_of: datetime) -> SourceState:
    """What the receipts of one source said at ``as_of``."""
    if as_of.utcoffset() is None:
        raise ValueError("as_of must include a timezone")
    last_ok = failing_since = recovered_at = None
    last: Optional[Receipt] = None
    for r in sorted((r for r in receipts if r.finished_at <= as_of), key=lambda r: r.finished_at):
        last = r
        if r.status == "ok":
            if failing_since is not None:
                recovered_at = r.finished_at
            last_ok, failing_since = r.finished_at, None
        elif failing_since is None:
            failing_since = r.finished_at

    def as_state(state: str) -> SourceState:
        return SourceState(state, last_ok, failing_since, recovered_at, last.message if last else "")

    if last is None or as_of - last.finished_at > UNOBSERVED_AFTER:
        return as_state(UNOBSERVED)
    if last.status == "ok":
        return as_state(ACTIVE)
    if last.status == "skipped":
        return as_state(GRACE if last.message.startswith(_UNREACHABLE) else SUSPENDED)
    return as_state(DOWN if _UNREACHABLE in last.message or _OLD_OUTAGE.match(last.message) else FAILING)


def read_receipts(pg, as_of: datetime) -> Dict[str, List[Receipt]]:
    out: Dict[str, List[Receipt]] = defaultdict(list)
    with pg.cursor() as cur:
        cur.execute(
            "SELECT doc_type, finished_at, status, COALESCE(error_msg, '') FROM cvm_ingest_log "
            "WHERE entity = 'rj' AND starts_with(doc_type, 'aj_site:') AND finished_at <= %s "
            "ORDER BY finished_at, id", (as_of,))
        for source, finished_at, status, message in cur.fetchall():
            out[source.split(":", 1)[1]].append(Receipt(finished_at, status, message))
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="State of each RJ source, from its receipts (#1404).")
    parser.add_argument("--as-of", type=date.fromisoformat, help="YYYY-MM-DD, end of day in UTC-3; default now")
    args = parser.parse_args(argv)
    as_of = datetime.now(timezone.utc)
    if args.as_of:
        as_of = datetime.combine(args.as_of, time.max, tzinfo=BRT)

    def shown(t: Optional[datetime]) -> str:
        return t.astimezone(BRT).strftime("%Y-%m-%d %H:%M") if t else "-"

    print("domain\tstate\tlast_ok\tfailing_since\trecovered_at\treason")
    for domain, receipts in sorted(read_receipts(get_pg_client(), as_of).items()):
        s = state_at(receipts, as_of)
        print("\t".join((domain, s.state, shown(s.last_ok), shown(s.failing_since),
                         shown(s.recovered_at), "" if s.state == ACTIVE else s.reason)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
