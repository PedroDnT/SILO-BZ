"""Offline assertions over 20_short_interest.sql and migration 39.

No database: these parse the SQL text and assert the invariants that make the
short-interest numbers trustworthy. A real apply is still the analytics-only
dispatch's job — a substring test is not proof the SQL runs — but these catch
the specific regressions that would produce a plausible WRONG number, which
is worse than an error.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SQL_PATH = ROOT / "src" / "store" / "analytical" / "20_short_interest.sql"
MIG_PATH = ROOT / "src" / "store" / "migrations" / "39_b3_lending_flow.sql"
SCHEMA_PATH = ROOT / "src" / "store" / "schema.sql"

SQL = SQL_PATH.read_text(encoding="utf-8")
MIG = MIG_PATH.read_text(encoding="utf-8")
SCHEMA = SCHEMA_PATH.read_text(encoding="utf-8")


def strip_comments(text: str) -> str:
    return re.sub(r"--[^\n]*", "", text)


SQL_CODE = strip_comments(SQL)
MIG_CODE = strip_comments(MIG)


# ── the double-count guard ────────────────────────────────────────────────


def test_short_interest_reads_only_b3s_total_rows():
    """B3 publishes per-market rows AND their own 'Total' sum for each group.

    Reading both doubles every short balance, which would look entirely
    plausible on a dashboard. The fact view must filter.
    """
    fact = SQL_CODE.split("CREATE OR REPLACE VIEW fact_short_interest_daily")[1]
    position_cte = fact.split("rate AS")[0]
    assert "b3_lending_open_position" in position_cte
    assert re.search(r"WHERE\s+p\.is_total", position_cte), (
        "fact_short_interest_daily must filter on is_total or it double-counts"
    )


def test_is_total_column_exists_in_both_schema_and_migration():
    for name, text in (("migration 39", MIG_CODE), ("schema.sql", SCHEMA)):
        assert "is_total" in text, f"{name} is missing the is_total double-count guard"


# ── denominators are never faked ──────────────────────────────────────────


@pytest.mark.parametrize("metric", ["pct_float", "days_to_cover"])
def test_ratios_are_null_when_their_denominator_is_missing(metric):
    """A missing float or a name that did not trade yields NULL, never 0.

    0% float reads as "nobody is short"; 0 days to cover sorts an untradeable
    position to the safe end of a risk screen. Both are lies.
    """
    body = SQL_CODE.split(f"END                                   AS {metric}")[0]
    tail = body[-600:]
    assert "THEN NULL" in tail, f"{metric} must resolve to NULL on a missing denominator"


def test_float_basis_is_published_beside_every_percentage():
    """% of free float and % of shares outstanding are different metrics."""
    assert "float_basis" in SQL_CODE
    assert "'index_free_float'" in SQL_CODE
    assert "'shares_outstanding'" in SQL_CODE
    api = SQL_CODE.split("CREATE OR REPLACE VIEW api.short_interest AS")[1]
    assert "float_basis" in api.split(";")[0], (
        "api.short_interest must expose float_basis next to pct_float"
    )


def test_free_float_prefers_the_least_capped_index():
    """Index weight caps only shrink theoretical_qty below the true float.

    Verified 2026-09-16: PETR3 is 3,478,479,815 in IBRA but 2,441,951,100 in
    IBOV. Taking whichever row sorted first would understate the float and so
    overstate every short percentage on the biggest names.
    """
    order = SQL_CODE.split("latest_index AS")[1].split("latest_instrument AS")[0]
    for code in ("'IBRA'", "'SMLL'", "'IBXX'", "'IBOV'"):
        assert code in order, f"index priority is missing {code}"
    assert order.index("'IBRA'") < order.index("'IBOV'"), (
        "IBOV must rank last: its weight caps shrink theoretical_qty below the real float"
    )



def test_dim_ticker_float_is_one_row_per_ticker():
    """Neither company source is keyed by what the join assumes.

    vw_company_ticker is DISTINCT ON (cnpj_cia, codneg) — per (company,
    ticker), not per ticker — and cia_company's primary key is cd_cvm, not
    cnpj_cia. Joined raw, a ticker CVM published under two CNPJs, or a CNPJ
    carrying two registration codes, multiplies dim_ticker_float. Because both
    joins sit to the RIGHT of the aggregation in fact_short_interest_daily,
    every duplicate carries the FULL position, so the short book is summed
    twice and the ticker renders twice in the rankings (observed on /short
    2026-09-16: ITUB3 at ranks 2 and 3 with identical figures).
    """
    dim = SQL_CODE.split("CREATE OR REPLACE VIEW dim_ticker_float")[1].split(
        "COMMENT ON VIEW dim_ticker_float")[0]

    assert "DISTINCT ON (ct.codneg)" in dim, (
        "vw_company_ticker must be collapsed to one row per ticker before the join"
    )
    assert "DISTINCT ON (c.cnpj_cia)" in dim, (
        "cia_company must be collapsed to one row per CNPJ before the join"
    )
    # The raw relations must not be reachable from the join list any more.
    join_list = dim.split("FROM latest_instrument")[1]
    assert "vw_company_ticker" not in join_list, (
        "join vw_company_ticker through the collapsing CTE, not directly"
    )
    assert "cia_company" not in join_list, (
        "join cia_company through the collapsing CTE, not directly"
    )


def test_company_tiebreak_does_not_let_a_null_situacao_outrank_ativo():
    """`situacao = 'ATIVO'` is NULL when situacao is, and DESC sorts NULLs FIRST.

    A bare `(c.situacao = 'ATIVO') DESC` would therefore prefer a company with
    no published situacao over the active registration — picking the wrong
    denom_cia deterministically, which is worse than picking it at random
    because it would never look like a bug.
    """
    dim = SQL_CODE.split("CREATE OR REPLACE VIEW dim_ticker_float")[1].split(
        "COMMENT ON VIEW dim_ticker_float")[0]
    assert "COALESCE(c.situacao = 'ATIVO', false) DESC" in dim, (
        "the ATIVO preference must be NULL-safe"
    )


def test_every_collapse_has_a_deterministic_final_tiebreak():
    """Two rows that tie on every preference must still resolve the same way.

    Without a final unique-ish key the winner depends on scan order, so the
    published cnpj_cia / denom_cia for a ticker could change between two runs
    over identical data — provenance that moves is not provenance.
    """
    dim = SQL_CODE.split("CREATE OR REPLACE VIEW dim_ticker_float")[1].split(
        "COMMENT ON VIEW dim_ticker_float")[0]
    # Slice to the CTE's own closing paren (a line starting with ')'), not the
    # first ')' in the body — COALESCE(...) carries one.
    ticker_order = dim.split("DISTINCT ON (ct.codneg)")[1].split("\n)")[0]
    assert "ct.cnpj_cia" in ticker_order.split("ORDER BY")[1]
    company_order = dim.split("DISTINCT ON (c.cnpj_cia)")[1].split("\n)")[0]
    assert "c.cd_cvm" in company_order.split("ORDER BY")[1]

# ── the float lookup stays per ticker (#1099) ─────────────────────────────


def _fact_body() -> str:
    return SQL_CODE.split("CREATE OR REPLACE VIEW fact_short_interest_daily")[1].split(
        "COMMENT ON VIEW fact_short_interest_daily")[0]


def _sector_case(text: str) -> str:
    """The b3_sector_top CASE, whitespace-normalised."""
    case = text.split("CASE lower(regexp_replace(btrim(split_part(x.b3_sector")[1]
    case = case.split("AS b3_sector_top")[0]
    return re.sub(r"\s+", " ", case).strip()


def test_fact_does_not_join_the_full_outer_dimension():
    """dim_ticker_float is a FULL JOIN on COALESCE(instrument, index).

    Postgres cannot push a ticker through that COALESCE, so joining it built
    the whole dimension (a DISTINCT over ~260k registry rows) on every call:
    2.9 s warm for one ticker on 2026-11-12, over the anon 3 s budget. The
    fact looks the float up per lent ticker instead.
    """
    fact = _fact_body()
    assert "dim_ticker_float" not in fact, (
        "fact_short_interest_daily must not join dim_ticker_float (#1099)"
    )
    assert "ticker_float AS" in fact
    assert "LEFT JOIN ticker_float" in fact
    assert fact.count("LEFT JOIN LATERAL") == 2, (
        "the registry and index picks must be per-ticker LATERAL lookups"
    )


def test_fact_float_lookup_keeps_dim_ticker_float_picks():
    """Same rows as dim_ticker_float for every lent ticker, or the numbers move."""
    lookup = _fact_body().split("ticker_float AS")[1].split("\n)\nSELECT")[0]
    # Newest registry row; newest index row ranked IBRA > SMLL > IBXX > IBOV.
    assert "ORDER BY r.reference_date DESC" in lookup
    index_pick = lookup.split("FROM public.b3_index_portfolio x")[1].split("LIMIT 1")[0]
    assert "x.theoretical_qty > 0" in index_pick
    assert index_pick.index("'IBRA'") < index_pick.index("'SMLL'") \
        < index_pick.index("'IBXX'") < index_pick.index("'IBOV'")
    # The company_ticker collapse, with its deterministic final tiebreak.
    assert "DISTINCT ON (ct.codneg)" in lookup
    assert "ct.versao DESC,\n                 ct.cnpj_cia" in lookup
    # No float row when neither source carries the ticker (the FULL JOIN had none).
    assert "WHERE i.instrumento IS NOT NULL OR x.codneg IS NOT NULL" in lookup


def test_fact_sector_case_matches_dim_ticker_float():
    """The sector spelling merge is copied, so the copies must stay equal."""
    dim = SQL_CODE.split("CREATE OR REPLACE VIEW dim_ticker_float")[1].split(
        "COMMENT ON VIEW dim_ticker_float")[0]
    assert _sector_case(_fact_body()) == _sector_case(dim)


# ── the month-boundary guard ──────────────────────────────────────────────


def test_investor_flow_never_differences_across_a_month():
    """MTD resets on the 1st; a LAG across it reports a month as one day."""
    flow = SQL_CODE.split("CREATE OR REPLACE VIEW fact_investor_flow_daily")[1]
    window = flow.split("WINDOW w AS")[1].split(")")[0]
    assert "date_trunc('month'" in window, (
        "the LAG window must be partitioned by month or it subtracts across the reset"
    )


def test_investor_flow_marks_an_opening_snapshot_it_cannot_interpret():
    """The first snapshot we hold may not be the month's first session.

    Treating that MTD total as one day's flow would invent a spike on an
    arbitrary date — exactly what happened on the day this pipeline was first
    deployed mid-month.
    """
    flow = SQL_CODE.split("CREATE OR REPLACE VIEW fact_investor_flow_daily")[1]
    assert "'unknown_opening_snapshot'" in flow
    assert "first_session" in flow
    basis = flow.split("AS flow_basis")[0][-500:]
    assert "'month_open'" in basis


# ── privilege boundary (same stance as 12 and 19) ─────────────────────────


@pytest.mark.parametrize("table", [
    "b3_lending_open_position",
    "b3_lending_rate",
    "b3_investor_participation",
    "b3_investor_participation_monthly",
    "b3_index_portfolio",
    "b3_instrument_registry",
])
def test_landing_tables_are_revoked_from_client_roles(table):
    assert re.search(rf"REVOKE ALL ON TABLE\s+{table}\s+FROM anon, authenticated", SQL_CODE), (
        f"{table} is a landing table and must stay closed to anon/authenticated"
    )


@pytest.mark.parametrize("view", ["short_interest", "short_interest_by_sector", "investor_flow"])
def test_api_views_are_owner_privileged_and_granted(view):
    assert f"ALTER VIEW api.{view} SET (security_invoker = false)" in SQL_CODE, (
        f"api.{view} must be owner-privileged so its grant never implies one on the tape"
    )
    assert re.search(rf"GRANT SELECT ON api\.{view} TO anon, authenticated", SQL_CODE)


# ── idempotent apply ──────────────────────────────────────────────────────


def test_views_are_dropped_before_recreation():
    """CREATE OR REPLACE cannot insert a column mid-list; these views grow."""
    for view in ("fact_short_interest_daily", "dim_ticker_float",
                 "vw_short_by_sector", "fact_investor_flow_daily"):
        assert f"DROP VIEW IF EXISTS public.{view}" in SQL_CODE, f"{view} has no guarded DROP"
    assert "DROP MATERIALIZED VIEW IF EXISTS public.mv_b3_adtv_21" in SQL_CODE


def test_the_old_adtv_view_name_is_still_dropped():
    """The rename has to clean up after itself.

    mv_b3_adtv_21 replaced a plain view called vw_b3_adtv_21. Without a DROP
    for the old name, a database applied before 2026-09-17 keeps a stale copy
    that still answers queries and still runs the window on every request.
    """
    assert "DROP VIEW IF EXISTS public.vw_b3_adtv_21" in SQL_CODE


def test_the_adtv_is_materialized_because_the_api_timed_out_without_it():
    """As a plain view this timed out api.short_interest at the anon 3s budget.

    Measured against production 2026-09-17 — and note the second row, which is
    why this is precomputed rather than predicate-gated:

        ?limit=1                              3974 ms  57014 timeout
        ?trade_date=eq.2026-09-16&limit=5     3579 ms  57014 timeout

    PostgREST applies the filter AFTER the window is computed, so narrowing the
    request bought nothing. A trailing 21-session average only moves when a
    session lands, so this is the one relation in the file that loses no
    freshness worth having.
    """
    assert "CREATE MATERIALIZED VIEW analytical_build_short_interest.mv_b3_adtv_21" in SQL_CODE
    assert "LEFT JOIN mv_b3_adtv_21" in SQL_CODE, "the fact must read the materialized copy"


def test_the_adtv_can_be_refreshed_concurrently():
    """REFRESH ... CONCURRENTLY requires a unique index, and the cron uses it.

    Without the index the scheduled refresh fails every night and the matview
    silently freezes at whatever the last apply built — the exact stale-copy
    failure the file header warns about.
    """
    assert re.search(
        r"CREATE UNIQUE INDEX ix_b3_adtv_21_pk\s+"
        r"ON analytical_build_short_interest\.mv_b3_adtv_21 \(codneg, trade_date\);",
        SQL_CODE,
    )
    cron = (ROOT / "src/store/analytical/08_cron_schedules.sql").read_text(encoding="utf-8")
    assert "REFRESH MATERIALIZED VIEW CONCURRENTLY mv_b3_adtv_21" in cron


def test_the_file_header_does_not_still_claim_everything_is_a_plain_view():
    """A header that contradicts the file is how the next reader gets misled."""
    header = SQL.split("=====", 2)[1] if "=====" in SQL else SQL[:2000]
    assert "Everything here is a plain view, not a materialized one" not in header


def test_migration_is_idempotent_and_keyed():
    for table in ("b3_lending_open_position", "b3_lending_rate",
                  "b3_investor_participation", "b3_investor_participation_monthly",
                  "b3_index_portfolio", "b3_instrument_registry"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in MIG_CODE
        assert f"uq_{table}" in MIG_CODE, f"{table} has no named UNIQUE constraint"


def test_schema_and_migration_agree_on_every_table():
    """schema.sql stays canonical; migrations are append-only."""
    tables = re.findall(r"CREATE TABLE IF NOT EXISTS (b3_\w+)", MIG_CODE)
    assert len(tables) == 6
    for t in tables:
        assert f"CREATE TABLE IF NOT EXISTS {t}" in SCHEMA, f"{t} never reached schema.sql"


def test_the_retention_ratchet_is_documented_where_an_operator_will_see_it():
    """A gap here is permanent. The DDL must say so, not just the fetcher."""
    assert re.search(r"21[- ]BUSINESS[- ]DAY|21 business day", MIG, re.IGNORECASE)
    assert "backfill" in MIG.lower()


# ── zero-row safety on a fresh deploy ─────────────────────────────────────

DASHBOARD = ROOT / "dashboard"

# Sources that are a single aggregate row by construction (max() over an empty
# table still returns one row), so they cannot emit the 0-byte parquet.
_SINGLE_ROW_SOURCES = {"short_headline", "flow_headline"}


def _new_sources():
    return sorted(
        p for p in (DASHBOARD / "sources" / "supabase").glob("*.sql")
        if p.stem.startswith(("short_", "flow_"))
    )


def test_every_new_source_exists():
    assert len(_new_sources()) == 12


@pytest.mark.parametrize("path", _new_sources(), ids=lambda p: p.stem)
def test_new_sources_survive_an_empty_database(path):
    """These tables are empty until the first daily run — and B3 has no archive.

    A zero-row Evidence source writes a 0-byte parquet that kills the whole
    dashboard build, not just its own page. Every other dataset here is
    backfilled before a deploy ever sees it; these cannot be, so the empty
    window is real on every fresh database. Verified against an empty Postgres
    during development: 10 of the 12 returned zero rows before the guard.
    """
    body = strip_comments(path.read_text(encoding="utf-8"))
    if path.stem in _SINGLE_ROW_SOURCES:
        assert "max(" in body.lower(), (
            f"{path.stem} is listed as single-row but has no aggregate to guarantee it"
        )
        return
    assert re.search(r"union\s+all", body, re.IGNORECASE), (
        f"{path.stem} is a ranked/grouped source with no union-all sentinel: it "
        "returns zero rows on a fresh database and takes the whole build with it"
    )
    assert re.search(r"where\s+not\s+exists\s*\(\s*select\s+1", body, re.IGNORECASE), (
        f"{path.stem}'s sentinel is not gated on `where not exists (select 1 ...)`, "
        "so it would emit a null row even when real data exists"
    )


# ── the deploy-vs-migration race ──────────────────────────────────────────

PREFLIGHT = DASHBOARD / "scripts" / "preflight.js"


def test_preflight_names_the_new_objects_and_the_right_fix():
    """A Vercel deploy and a schema migration are independent events.

    The dashboard builds on push; migrations are applied by the ingest
    workflow. Merge a PR that adds both and the deploy can win the race —
    which is what `REQUIRED_AFTER_MIGRATION` exists to turn from five
    identical "Cannot read properties of undefined" lines into one legible
    line. These tables arrive in TWO stages, so both are checked: the landing
    table from migration 39, and the views the pages actually query from the
    analytical layer. They also have DIFFERENT fix commands, and naming the
    wrong one sends whoever reads the log down the wrong path.
    """
    js = PREFLIGHT.read_text(encoding="utf-8")
    block = js.split("REQUIRED_AFTER_MIGRATION = [")[1].split("];")[0]

    assert "'b3_lending_open_position'" in block
    assert "39_b3_lending_flow.sql" in block
    assert "'fact_short_interest_daily'" in block
    assert "'fact_investor_flow_daily'" in block
    assert "20_short_interest.sql" in block

    # The analytical views are NOT applied by apply_schema.py.
    for relation in ("fact_short_interest_daily", "fact_investor_flow_daily"):
        entry = block.split(f"'{relation}'")[1].split("},")[0]
        assert "apply_analytical.sh" in entry, (
            f"{relation} comes from the analytical layer; apply_schema.py will not create it"
        )
    landing = block.split("'b3_lending_open_position'")[1].split("},")[0]
    assert "apply_schema.py" in landing


def test_preflight_prints_every_distinct_fix_command():
    """Two stages means two commands, and the operator needs both."""
    js = PREFLIGHT.read_text(encoding="utf-8")
    assert "new Set(pending.map((p) => p.fix))" in js, (
        "the failure message must derive its commands from the pending entries, "
        "not hardcode a single one"
    )


# ── BTBTrade: the broker caveat and the per-session fetch ─────────────────

MIG40_PATH = ROOT / "src" / "store" / "migrations" / "40_b3_lending_trade.sql"
SQL21_PATH = ROOT / "src" / "store" / "analytical" / "21_lending_participants.sql"
MIG40 = MIG40_PATH.read_text(encoding="utf-8")
SQL21 = SQL21_PATH.read_text(encoding="utf-8")
SQL21_CODE = strip_comments(SQL21)


def _transactions(sql: str) -> list[str]:
    return re.findall(r"^BEGIN;\s*$(.*?)^COMMIT;\s*$", sql, re.M | re.S)


def test_adtv_build_and_index_finish_before_the_live_swap():
    rebuild, = _transactions(SQL_CODE)
    first_live_drop = "DROP VIEW IF EXISTS api.short_interest"
    build, swap = rebuild.split(first_live_drop, 1)
    staged = "analytical_build_short_interest.mv_b3_adtv_21"
    before_swap = SQL_CODE.split(first_live_drop, 1)[0]
    assert re.findall(r"^DROP .*?;", before_swap, re.M) == [
        f"DROP MATERIALIZED VIEW IF EXISTS {staged};"
    ]
    lock = (
        "SELECT pg_catalog.pg_advisory_xact_lock(\n"
        "    pg_catalog.hashtext('silo-bz:analytical'),\n"
        "    pg_catalog.hashtext('short-interest')\n"
        ");"
    )
    assert build.index(lock) < build.index("CREATE SCHEMA IF NOT EXISTS analytical_build_short_interest")
    assert f"CREATE MATERIALIZED VIEW {staged} AS" in build
    assert "CREATE UNIQUE INDEX ix_b3_adtv_21_pk" in build
    assert not re.search(r"CREATE (?:MATERIALIZED VIEW|(?:UNIQUE )?INDEX)", swap)
    move = f"ALTER MATERIALIZED VIEW {staged} SET SCHEMA public;"
    assert swap.index("DROP MATERIALIZED VIEW IF EXISTS public.mv_b3_adtv_21") < swap.index(move)
    assert swap.index(move) < swap.index("CREATE OR REPLACE VIEW fact_short_interest_daily")
    assert "DROP SCHEMA analytical_build_short_interest;" in swap


@pytest.mark.parametrize(("sql", "views"), [
    (SQL_CODE, ("short_interest", "short_interest_by_sector", "investor_flow")),
    (SQL21_CODE, ("lending_trades", "lending_participants")),
], ids=("short-interest", "lending-participants"))
def test_lending_api_views_drop_and_publish_with_grants_in_one_transaction(sql, views):
    swap = _transactions(sql)[-1]
    before_swap = sql.rsplit("\nBEGIN;", 1)[0]
    assert not re.search(r"^DROP VIEW\b", before_swap, re.M)
    for view in views:
        drops = re.findall(rf"^DROP VIEW IF EXISTS api\.{view}\s+CASCADE;", sql, re.M)
        assert len(drops) == 1
        create = f"CREATE OR REPLACE VIEW api.{view} AS"
        anon_grant = f"GRANT SELECT ON api.{view} TO anon, authenticated;"
        gateway_grant = f"GRANT SELECT ON api.{view} TO api_gateway;"
        assert swap.index(drops[0]) < swap.index(create) < swap.index(anon_grant) < swap.index(gateway_grant)


def test_trade_table_is_partitioned_and_keyed():
    """~43k rows a session, ~2.8 GB a year — partitioned like b3_cotahist."""
    assert "PARTITION BY RANGE (trade_date)" in MIG40
    assert "b3_lending_trade_future" in MIG40
    assert "uq_b3_lending_trade UNIQUE (trade_date, numero_negocio)" in MIG40
    assert "CREATE TABLE IF NOT EXISTS b3_lending_trade " in MIG40
    for t in ("b3_lending_trade", "b3_lending_trade_2026", "b3_lending_trade_future"):
        assert f"CREATE TABLE IF NOT EXISTS {t}" in SCHEMA, f"{t} never reached schema.sql"


def test_participant_views_publish_the_broker_caveat():
    """doador/tomador are brokerages, and ~75% of trades are self-crossed.

    Netting those away would make the rest look like inter-broker conviction;
    hiding them would make a broker's own client churn look like demand. The
    split has to be visible on the view and in its comment, or the numbers
    invite exactly the wrong reading.
    """
    assert "internal_legs" in SQL21_CODE
    assert "internal_qty" in SQL21_CODE
    assert "internal_trades" in SQL21_CODE
    for view in ("api.lending_participants", "fact_lending_participant_daily"):
        comment = SQL21.split(f"COMMENT ON VIEW {view} IS")[1].split(";")[0].lower()
        assert "broker" in comment
        assert "beneficial owner" in comment


def test_self_crossed_trades_cancel_rather_than_inflate_the_net():
    """A broker on both legs contributes to lent AND borrowed, so qty_net is 0
    for that trade instead of counting twice in one direction."""
    legs = SQL21_CODE.split("WITH legs AS")[1].split("SELECT\n    l.trade_date")[0]
    assert legs.count("UNION ALL") == 1
    assert "sum(l.qty_lent) - sum(l.qty_borrowed)" in SQL21_CODE


def test_landing_table_is_revoked_and_api_views_are_owner_privileged():
    assert re.search(r"REVOKE ALL ON TABLE\s+b3_lending_trade\s+FROM anon, authenticated", SQL21_CODE)
    for view in ("lending_trades", "lending_participants"):
        assert f"ALTER VIEW api.{view} SET (security_invoker = false)" in SQL21_CODE
        assert re.search(rf"GRANT SELECT ON api\.{view} TO anon, authenticated", SQL21_CODE)


def test_trade_ingest_is_per_session_because_b3_ignores_finaldate():
    """BTBTrade returns only the `Date` day whatever `FinalDate` says.

    Verified live: 2026-09-08..09-11 returned only 08/09, and 09-10..09-11 came
    back byte-identical to the single day. A ranged fetch would therefore log
    twenty sessions as a shortfall on every run, forever — so the ingestor must
    loop, not span.
    """
    pipeline = (ROOT / "src" / "pipeline" / "b3_pipeline.py").read_text(encoding="utf-8")
    # Split on the next method (4-space indent), not the nested `async def work`.
    body = pipeline.split("async def ingest_lending_trades")[1].split("\n    async def ")[0]
    # The docstring names _ingest_bdi_span to explain why it is NOT used, so
    # match the call, not the prose.
    assert "self._ingest_bdi_span(" not in body, "BTBTrade cannot be range-fetched"
    assert "fetch_table(\"BTBTrade\", session)" in body, (
        "each request must name a single session"
    )
    assert "for session in targets" in body
    assert "MAX_TRADE_SESSIONS_PER_RUN" in body
    # And it must notice if B3 ever answers with a day it did not ask for.
    assert "returned sessions" in body
