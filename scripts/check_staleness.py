"""Ingest-staleness check for the headless watchdog.

The pipeline normally runs once a day via the 06:00 UTC GitHub Actions cron
(`.github/workflows/daily_ingest.yml`). If that run is delayed, fails, or is
skipped, data silently goes stale. The `watchdog.yml` workflow runs a couple of
hours later, calls this module, and — if a slice is stale **or** the health
gate's unhealed-error query would fire — re-runs the daily ingest to self-heal.

This is deliberately a plain GitHub-Actions job (reusing the existing
`POSTGRES_URL` secret) rather than a DB-side pg_cron+pg_net trigger: it keeps all
logic in the repo (testable, no GitHub PAT stored in the database).

Staleness is measured against `cvm_ingest_log`, which carries exactly one row per
ingest run (`_log_start`/`_log_finish` in `src/pipeline/cvm_pipeline.py`). A slice
is *fresh* when its most recent `status='ok'` row finished within the threshold.

Exit codes (consumed by the workflow's `if:` steps):
    0   — no full replay needed (check individual recovery flags)
    10  — the daily FI slice or the B3 lending slice is stale, or unhealed
          ingest errors remain → re-run daily ingest
    11  — only the monthly ANBIMA/ETF slice is stale → re-run daily ingest

FNET and FNET diffs (#870) are not healed by run_daily, so they are kept
out of the exit code and out of the counts above. Each gets its own verdict,
printed and, under GitHub Actions, written to $GITHUB_OUTPUT as
``heal_fnet`` / ``heal_fnet_diff``; the watchdog re-runs only the
source whose flag is ``true``. RJ (``rj_collect.yml``, daily at 08:07 UTC-3,
11:07 UTC) is a side source too (#1382): its verdict is printed and written as
``heal_rj``, and it stays out of the exit code, since run_daily never writes
it. FNET distribution notices (#1445) are judged the same way and written as
``heal_fnet_distribution``, with their own bounded recovery job (#1536). Before #870 an FNET error re-ran run_daily,
which never touches FNET, so it could never heal. The indicative price
scans also run outside run_daily. Each has its own flag and only flagged
assets enter the `indicative_assets` recovery matrix. The daily bank import
also runs separately when flagged and no full recovery is needed. A full
run already reads both closed quarters.

Run standalone:
    POSTGRES_URL=... python scripts/check_staleness.py
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Optional

# Reuse the single sanctioned DB entry point — never open a raw connection here
# (data-integrity rule: all DB access goes through pg_client).
from src.store.pg_client import get_pg_client
from src.fetchers.conditional import UNCHANGED_PREFIX
from src.pipeline import daily_window

# Proxy slices. The daily FI snapshot is the canonical "did the daily run happen"
# signal; re-running run_daily recovers every daily slice (FI/FIDC/FIAGRO/ETF
# registry + ANBIMA). ANBIMA is monthly, so it gets a much longer threshold.
DAILY_ENTITY, DAILY_DOC = "fi", "inf_diario"
DAILY_THRESHOLD_HOURS = 26          # one cron period + slack

MONTHLY_ENTITY, MONTHLY_DOC = "anbima_etf", "boletim_mensal"
MONTHLY_THRESHOLD_HOURS = 35 * 24   # ~35 days — boletim is published monthly

# The B3 securities-lending slice, and the ONE place in this file where
# staleness is not merely inconvenient.
#
# Every other slice here can be healed by re-running the ingest: CVM, BACEN and
# ANBIMA all keep their archives, so a slice missed today is fetched tomorrow
# with nothing lost. B3 keeps roughly 21 BUSINESS DAYS of the lending tables
# and publishes no archive at all (verified 2026-09-16: 2026-08-17 returns
# rows, 2026-08-14 returns "Nenhum resultado"). A session that ages out of
# that window is gone at any price.
#
# So this gets the TIGHTEST threshold in the file, not the loosest. A gap of a
# day or two is still recoverable by the gap-aware window in
# src/pipeline/ingest_b3_lending.py; the point of alarming early is to make
# sure recovery happens while it still can.
LENDING_ENTITY, LENDING_DOC = "b3", "lending_open_position"
LENDING_THRESHOLD_HOURS = 26        # same as the daily slice: one cron + slack

# Same window as health.yml MAX_INGEST_ERROR_HOURS. Unhealed error slices in
# this window are exactly what turns DB Health red; the watchdog must retry
# them, including on weekends.
UNHEALED_ERROR_HOURS = 26
# Same bound as health.yml MAX_RUNNING_AGE_HOURS: a row still 'running' after
# this long belongs to a process that died (the longest job is 300 minutes).
STUCK_RUNNING_HOURS = 6

# Same bound as health.yml DAILY_LOOKBACK_MONTHS / CVM_DAILY_LOOKBACK_MONTHS.
# Historical backfill errors outside this window cannot be healed by run_daily
# (DB Health #14: 31 fi/cda_* hist slices). Watchdog must not re-run daily for
# them either — that recovery never touches 2010.
DAILY_LOOKBACK_MONTHS = daily_window.DAILY_LOOKBACK_MONTHS
# The slices daily_update retries: the lookback above, the four CDA blocks
# through M+5, both closed bank quarters and last year's FII files in Q1.
# The pipeline and watchdog share src/pipeline/daily_window.py. Health
# restates the same predicate as DAILY_WINDOW.
_DAILY_WINDOW_SQL = daily_window.daily_window_sql("e")

EXIT_FRESH = 0
EXIT_DAILY_STALE = 10
EXIT_MONTHLY_STALE = 11

# Each source has its own recovery step in watchdog.yml and stays out of
# the full daily replay decision. name ->
# (entity, doc_types whose errors/stuck rows count (None = every doc_type),
# doc_type whose latest ok/skipped row is the freshness signal (None = any)).
# FNET, fnet-diff and fnet-distribution run in every scheduled daily run, so none is weekday-gated. A run that wants no work still writes ok.
INDICATIVE_ASSETS = ("debentures", "cri_cra")
SIDE_SOURCES = {
    "fnet": ("fnet", ("register", "fund_link"), "register"),
    "fnet_diff": ("fnet", ("diff",), "diff"),
    # daily_ingest.yml's fnet-distribution job (#1433). Judged and written as
    # heal_fnet_distribution (#1445, #1536). Before #1445 no side source covered
    # fnet / distribution, and MAIN_SCOPE leaves entity fnet out.
    "fnet_distribution": ("fnet", ("distribution",), "distribution"),
    # rj_collect.yml, daily at 08:07 UTC-3 (11:07 UTC). It logs one row per site,
    # per DJEN tribunal and for the resolver, so every doc_type counts and the
    # freshness signal is the latest ok or skipped row of any of them (#1382).
    "rj": ("rj", None, None),
    # A register outage alone must not replay healthy lending or credit
    # exports. The workflow leaves this to run_daily on a full retry.
    "ifdata": ("bcb_ifdata", ("ifdata",), "ifdata"),
    # Only the complete daily price scan uses the bare asset key. The weekly
    # capture, explicit subsets and one-off chart backfill have their own keys.
    # DB Health still reports those failures. run_daily cannot repair them.
    **{f"indicative_{asset}": ("anbima", (asset,), asset) for asset in INDICATIVE_ASSETS},
}
SIDE_ENTITIES = tuple(sorted({entity for entity, _, _ in SIDE_SOURCES.values()}))
SIDE_THRESHOLD_HOURS = 26           # one daily period + slack, like the FI slice


def _scope(
    entity: Optional[str] = None,
    doc_types: Optional[tuple] = None,
    exclude_entities: tuple = (),
) -> tuple[str, tuple]:
    """SQL (on alias ``e``) and params narrowing the slices a count reads."""
    sql, params = "", []
    if exclude_entities:
        sql += " AND NOT (e.entity = ANY(%s))"
        params.append(list(exclude_entities))
    if entity is not None:
        sql += " AND e.entity = %s"
        params.append(entity)
    if doc_types is not None:
        sql += " AND e.doc_type = ANY(%s)"
        params.append(list(doc_types))
    return sql, tuple(params)


# Failures requiring the full run_daily and market recovery path.
MAIN_SCOPE = _scope(exclude_entities=SIDE_ENTITIES)


def last_success_age_hours(
    conn: Any, entity: str, doc_type: str
) -> Optional[float]:
    """Hours since the most recent successful ingest of (entity, doc_type).

    A ``skipped`` row that says the source file is unchanged (#874) counts as a
    success: the file is the one an earlier ``ok`` run loaded, so the slice is
    as fresh as that file. Any other ``skipped`` (not published) does not.

    Returns None when no successful run has ever been recorded (treated as
    stale by callers — a slice that never ran needs attention).
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT MAX(finished_at) FROM cvm_ingest_log "
            "WHERE entity = %s AND doc_type = %s "
            "AND (status = 'ok' OR (status = 'skipped' AND error_msg LIKE %s)) "
            "AND finished_at IS NOT NULL",
            (entity, doc_type, UNCHANGED_PREFIX + "%"),
        )
        row = cur.fetchone()

    last = row[0] if row else None
    if last is None:
        return None
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - last).total_seconds() / 3600.0


def unhealed_error_slices(
    conn: Any, hours: float = UNHEALED_ERROR_HOURS, scope: tuple = MAIN_SCOPE
) -> int:
    """Count ingest slices whose latest attempt in the window is still ``error``.

    Same predicate as ``.github/workflows/health.yml`` check 1: a later ``ok``
    or ``skipped`` heals; ``IS NOT DISTINCT FROM`` matches NULL period keys
    (yearly FII/SECURIT). Only slices ``daily_update`` would retry count —
    undated, current-year yearly, monthly periods inside
    ``DAILY_LOOKBACK_MONTHS``, the last two closed bank quarters, CDA through
    M+5 and last year's FII files in Q1 (``daily_window.daily_window_sql``).
    Watchdog recovery on 2026-08-29 no-op'd because
    ``fi/inf_diario`` still had Friday's ``ok`` and Saturday is weekday-gated,
    while DB Health failed on 44 unhealed ``CVMHostUnreachable`` slices from
    the 06:00 run (33237536770). Those are a failed cron, not a quiet weekend.
    DB Health #14 (33507857471) then failed on 31 historical ``fi/cda_*``
    backfill errors daily will never retry; those must not page the watchdog.
    ``scope`` (``_scope``) narrows the count; the default leaves out the
    ``SIDE_SOURCES``, which have their own recovery steps.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT count(*) FROM (
              SELECT DISTINCT entity, doc_type, period_year, period_month
                FROM cvm_ingest_log e
               WHERE e.status = 'error'
                 AND e.started_at > now() - (%s * interval '1 hour')
                 AND NOT EXISTS (
                       SELECT 1 FROM cvm_ingest_log s
                        WHERE s.status IN ('ok', 'skipped')
                          AND s.entity       IS NOT DISTINCT FROM e.entity
                          AND s.doc_type     IS NOT DISTINCT FROM e.doc_type
                          AND s.period_year  IS NOT DISTINCT FROM e.period_year
                          AND s.period_month IS NOT DISTINCT FROM e.period_month
                          AND s.started_at   > e.started_at)""" + scope[0] + """
                 AND """ + _DAILY_WINDOW_SQL + """
            ) unhealed
            """,
            (hours, *scope[1], *daily_window.daily_window_params()),
        )
        row = cur.fetchone()
    return int(row[0] if row and row[0] is not None else 0)


def stuck_running_slices(
    conn: Any, hours: float = STUCK_RUNNING_HOURS, scope: tuple = MAIN_SCOPE
) -> int:
    """Count daily-window slices whose latest attempt is a ``running`` row older than ``hours``.

    Same slice scope and heal rule as ``unhealed_error_slices`` / health check
    1b: a later ``ok`` or ``skipped`` for the same key heals it; historical
    backfill slices are excluded (daily cannot heal 2010). A job killed by
    ``timeout-minutes`` or a runner loss never writes its finish row, and
    until 2026-09-04 nothing but a backfill dispatch's 24 h sweep noticed.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT count(*) FROM (
              SELECT DISTINCT entity, doc_type, period_year, period_month
                FROM cvm_ingest_log e
               WHERE e.status = 'running'
                 AND e.started_at < now() - (%s * interval '1 hour')
                 AND NOT EXISTS (
                       SELECT 1 FROM cvm_ingest_log s
                        WHERE s.status IN ('ok', 'skipped')
                          AND s.entity       IS NOT DISTINCT FROM e.entity
                          AND s.doc_type     IS NOT DISTINCT FROM e.doc_type
                          AND s.period_year  IS NOT DISTINCT FROM e.period_year
                          AND s.period_month IS NOT DISTINCT FROM e.period_month
                          AND s.started_at   > e.started_at)""" + scope[0] + """
                 AND """ + _DAILY_WINDOW_SQL + """
            ) stuck
            """,
            (hours, *scope[1], *daily_window.daily_window_params()),
        )
        row = cur.fetchone()
    return int(row[0] if row and row[0] is not None else 0)


def is_stale(
    conn: Any,
    entity: str,
    doc_type: str,
    threshold_hours: float,
    weekday_only: bool = True,
) -> bool:
    """True when (entity, doc_type) has no successful run within threshold_hours.

    weekday_only suppresses false positives on weekends, when CVM publishes no
    new data and a re-run would be redundant. Mon–Fri are weekdays 0–4 (UTC).
    """
    if weekday_only and datetime.now(timezone.utc).weekday() >= 5:
        return False
    age = last_success_age_hours(conn, entity, doc_type)
    return age is None or age > threshold_hours


def side_success_age_hours(
    conn: Any, entity: str, doc_type: Optional[str]
) -> Optional[float]:
    """Hours since the latest ``ok`` or ``skipped`` row of a side source.

    ``doc_type`` None reads every doc_type of the entity (RJ logs one row per
    site, per DJEN tribunal and for the resolver). None when it never ran.
    """
    sql = (
        "SELECT MAX(finished_at) FROM cvm_ingest_log "
        "WHERE entity = %s AND status IN ('ok', 'skipped') "
        "AND finished_at IS NOT NULL"
    )
    params: tuple = (entity,)
    if doc_type is not None:
        sql += " AND doc_type = %s"
        params += (doc_type,)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    last = row[0] if row else None
    if last is None:
        return None
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - last).total_seconds() / 3600.0


def side_source_verdicts(conn: Any) -> dict[str, str]:
    """name -> "" when the source is fine, else why the watchdog must re-run it."""
    out: dict[str, str] = {}
    for name, (entity, doc_types, fresh_doc) in SIDE_SOURCES.items():
        scope = _scope(entity=entity, doc_types=doc_types)
        reasons = []
        unhealed = unhealed_error_slices(conn, UNHEALED_ERROR_HOURS, scope)
        if unhealed:
            reasons.append(f"{unhealed} unhealed error slice(s)")
        stuck = stuck_running_slices(conn, STUCK_RUNNING_HOURS, scope)
        if stuck:
            reasons.append(f"{stuck} slice(s) stuck at running")
        # run_daily already covers a missed day for banks. Only a failed
        # or stuck quarter should cause an independent bank retry.
        if name != "ifdata":
            age = side_success_age_hours(conn, entity, fresh_doc)
            if age is None or age > SIDE_THRESHOLD_HOURS:
                reasons.append("never ran" if age is None else f"last ok {age:.0f}h ago")
        out[name] = "; ".join(reasons)
    return out


def write_github_output(flags: dict[str, bool]) -> None:
    """Write per-source flags and the allowlisted daily price matrix to $GITHUB_OUTPUT."""
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for name, heal in flags.items():
            fh.write(f"heal_{name}={'true' if heal else 'false'}\n")
        assets = [asset for asset in INDICATIVE_ASSETS if flags.get(f"indicative_{asset}")]
        fh.write(f"indicative_assets={json.dumps(assets)}\n")


def main() -> int:
    conn = get_pg_client()
    try:
        side = side_source_verdicts(conn)
        unhealed = unhealed_error_slices(conn, UNHEALED_ERROR_HOURS)
        stuck = stuck_running_slices(conn, STUCK_RUNNING_HOURS)
        daily_stale = is_stale(
            conn, DAILY_ENTITY, DAILY_DOC, DAILY_THRESHOLD_HOURS,
            weekday_only=True,
        )
        # ANBIMA is monthly and published any day — don't weekday-gate it.
        monthly_stale = is_stale(
            conn, MONTHLY_ENTITY, MONTHLY_DOC, MONTHLY_THRESHOLD_HOURS,
            weekday_only=False,
        )
        # Weekday-gated like the daily slice: B3 publishes no lending file on a
        # Saturday, and a quiet weekend is not a missed capture.
        lending_stale = is_stale(
            conn, LENDING_ENTITY, LENDING_DOC, LENDING_THRESHOLD_HOURS,
            weekday_only=True,
        )
    finally:
        try:
            conn.close()
        except Exception:
            pass

    daily_age = "fresh" if not daily_stale else "STALE"
    monthly_age = "fresh" if not monthly_stale else "STALE"
    print(f"[staleness] daily ({DAILY_ENTITY}/{DAILY_DOC}): {daily_age}")
    print(f"[staleness] monthly ({MONTHLY_ENTITY}/{MONTHLY_DOC}): {monthly_age}")
    lending_age = "fresh" if not lending_stale else "STALE"
    print(f"[staleness] lending ({LENDING_ENTITY}/{LENDING_DOC}): {lending_age}")
    print(f"[staleness] unhealed ingest errors ({UNHEALED_ERROR_HOURS}h): {unhealed}")
    print(f"[staleness] slices stuck at running (>{STUCK_RUNNING_HOURS}h): {stuck}")
    for name, why in side.items():
        print(f"[staleness] {name}: {'fresh' if not why else 'HEAL (' + why + ')'}")
    write_github_output({name: bool(why) for name, why in side.items()})

    # Unhealed errors first, and never weekend-gated. weekday_only exists so a
    # quiet Saturday does not look like a missed cron; 44 CVMHostUnreachable
    # rows from a Saturday 06:00 that DID fire are the opposite.
    if unhealed > 0:
        print("[staleness] -> unhealed ingest errors; recovery required")
        return EXIT_DAILY_STALE
    if stuck > 0:
        print("[staleness] -> slices stuck at running; a job died mid-slice; recovery required")
        return EXIT_DAILY_STALE
    if daily_stale:
        print("[staleness] -> daily ingest is stale; recovery required")
        return EXIT_DAILY_STALE
    # Ahead of the monthly slice on purpose. A stale ANBIMA boletim is a late
    # number; a stale lending slice is a session counting down to being
    # unrecoverable, and run_daily is what claims it back.
    if lending_stale:
        print(
            "[staleness] -> B3 lending slice is stale; recovery required NOW "
            "(B3 retains ~21 business days and keeps no archive — a session "
            "that ages out cannot be backfilled)"
        )
        return EXIT_DAILY_STALE
    if monthly_stale:
        print("[staleness] -> monthly ANBIMA/ETF slice is stale; recovery required")
        return EXIT_MONTHLY_STALE
    if any(side.values()):
        print("[staleness] -> main slices fresh; recover flagged sources only")
    else:
        print("[staleness] -> all slices fresh; no action")
    return EXIT_FRESH


if __name__ == "__main__":
    sys.exit(main())
