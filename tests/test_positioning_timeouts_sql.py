"""Offline guards for the /v2/positioning timeouts (fix/positioning-timeouts).

kind=lending and kind=lending_brokers re-aggregated the whole lending trade
tape (4.1M rows on 2026-12-01) on every request, because the gateway's default
3-month window covers every session SILO holds. kind=short_interest read three
heaps that are mostly an unread `raw` jsonb column. These tests pin the two
fixes: the api lending views read materialized, indexed copies, and the
short-interest base reads have covering indexes in a migration and schema.sql.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SQL21 = (ROOT / "src" / "store" / "analytical" / "21_lending_participants.sql").read_text(encoding="utf-8")
SQL20 = (ROOT / "src" / "store" / "analytical" / "20_short_interest.sql").read_text(encoding="utf-8")
MIG100 = (ROOT / "src" / "store" / "migrations" / "100_positioning_covering_indexes.sql").read_text(encoding="utf-8")
SCHEMA = (ROOT / "src" / "store" / "schema.sql").read_text(encoding="utf-8")
REGISTRY = (ROOT / "supabase" / "functions" / "silo-api" / "registry.ts").read_text(encoding="utf-8")


def code(text: str) -> str:
    return re.sub(r"--[^\n]*", "", text)


def ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


SQL21_CODE = ws(code(SQL21))
SQL20_CODE = ws(code(SQL20))
MIG100_CODE = ws(code(MIG100))
SCHEMA_CODE = ws(code(SCHEMA))


def _api_view_body(view: str) -> str:
    return SQL21_CODE.split(f"CREATE OR REPLACE VIEW api.{view} AS")[1].split(";")[0]


# -- lending: materialized, in the API's order ---------------------------------


def test_api_lending_views_read_the_materialized_copies():
    assert "FROM mv_lending_trade_daily d" in _api_view_body("lending_trades")
    assert "FROM mv_lending_participant_daily p" in _api_view_body("lending_participants")
    # Not the per-request aggregate over b3_lending_trade.
    assert "fact_lending" not in _api_view_body("lending_trades")
    assert "fact_lending" not in _api_view_body("lending_participants")


def test_materialized_copies_are_the_facts_unchanged():
    """The facts stay the definition; the copies add nothing, drop nothing."""
    assert "CREATE MATERIALIZED VIEW mv_lending_trade_daily AS SELECT * FROM fact_lending_trade_daily;" in SQL21_CODE
    assert (
        "CREATE MATERIALIZED VIEW mv_lending_participant_daily AS SELECT * FROM fact_lending_participant_daily;"
        in SQL21_CODE
    )


def test_materialized_copies_are_rebuilt_on_every_apply():
    """Dropped (via the fact CASCADE and explicitly) before the CREATE, so each
    apply is a full rebuild and the file stays idempotent."""
    for mv in ("mv_lending_trade_daily", "mv_lending_participant_daily"):
        drop = SQL21_CODE.index(f"DROP MATERIALIZED VIEW IF EXISTS {mv} CASCADE;")
        create = SQL21_CODE.index(f"CREATE MATERIALIZED VIEW {mv} AS")
        assert drop < create
        assert f"ANALYZE {mv};" in SQL21_CODE


def _registry_order(kind: str) -> str:
    positioning = REGISTRY.split('"name": "positioning"')[1].split('"name": "events"')[0]
    block = positioning.split(f'"{kind}": {{')[1].split('"args"')[0]
    return re.search(r'"order": "([^"]+)"', block).group(1)


def test_index_order_matches_the_gateway_order():
    """A page with no id is an index scan that stops at LIMIT only if the index
    is in the order the gateway asks for."""
    assert _registry_order("lending") == "trade_date.desc,ticker.asc"
    assert "CREATE UNIQUE INDEX ix_mv_lending_trade_daily_pk ON mv_lending_trade_daily (trade_date DESC, codneg);" in SQL21_CODE
    assert _registry_order("lending_brokers") == "trade_date.desc,ticker.asc,broker_code.asc"
    assert (
        "CREATE UNIQUE INDEX ix_mv_lending_participant_daily_pk "
        "ON mv_lending_participant_daily (trade_date DESC, codneg, participant_code);" in SQL21_CODE
    )


def test_id_filter_has_an_index():
    assert "ON mv_lending_trade_daily (codneg, trade_date DESC);" in SQL21_CODE
    assert "ON mv_lending_participant_daily (codneg, trade_date DESC);" in SQL21_CODE


def test_materialized_copies_carry_the_broker_caveat():
    comment = SQL21.split("COMMENT ON MATERIALIZED VIEW mv_lending_participant_daily IS")[1].split(";")[0].lower()
    assert "broker" in comment and "beneficial owner" in comment


# -- short interest: covering indexes for every base read ---------------------

COVERING = {
    "idx_b3_lending_open_position_total_cover": (
        "ON b3_lending_open_position (trade_date DESC, codneg, isin, empresa) "
        "INCLUDE (tipo_emprestimo, saldo_quantidade, saldo_brl) WHERE is_total;"
    ),
    "idx_b3_lending_rate_cover": (
        "ON b3_lending_rate (trade_date, codneg) INCLUDE (quantidade, num_contratos, valor_brl, "
        "taxa_doador_media, taxa_tomador_media, taxa_tomador_max);"
    ),
    "idx_b3_instrument_registry_instrumento_cover": (
        "ON b3_instrument_registry (instrumento, reference_date DESC) "
        "INCLUDE (capital_social, categoria, nome_instituicao);"
    ),
}


def test_covering_indexes_are_in_the_migration_and_schema():
    for name, body in COVERING.items():
        stmt = f"CREATE INDEX IF NOT EXISTS {name} {body}"
        assert stmt in MIG100_CODE, name
        assert stmt in SCHEMA_CODE, f"{name} missing from schema.sql"


def test_migration_is_one_transaction():
    assert MIG100_CODE.startswith("BEGIN;") and MIG100_CODE.endswith("COMMIT;")


def test_covering_indexes_hold_every_column_the_ctes_read():
    """If 20_short_interest.sql starts reading another column, the scan goes back
    to the heap; this fails so the index is widened with it."""
    position = SQL20_CODE.split("WITH position AS (")[1].split("rate AS (")[0]
    for col in ("trade_date", "codneg", "isin", "empresa", "saldo_quantidade", "saldo_brl", "tipo_emprestimo", "is_total"):
        assert f"p.{col}" in position
    rate = SQL20_CODE.split("rate AS (")[1].split("ticker_float AS (")[0]
    used = set(re.findall(r"\br\.(\w+)", rate))
    assert used <= {"trade_date", "codneg", "quantidade", "num_contratos", "valor_brl",
                    "taxa_doador_media", "taxa_tomador_media", "taxa_tomador_max"}, used
    tf = SQL20_CODE.split("ticker_float AS (")[1]
    lookup = tf.split("FROM public.b3_instrument_registry r")[1].split(") i ON true")[0]
    select = tf.split("FROM public.b3_instrument_registry r")[0].rsplit("SELECT", 1)[1]
    assert set(re.findall(r"\br\.(\w+)", select + lookup)) <= {
        "instrumento", "reference_date", "capital_social", "categoria", "nome_instituicao"}


def test_rebuild_is_one_transaction():
    """The api views are dropped before the materialized copies are built; in
    autocommit a failed build would leave them missing until the next apply."""
    begin = SQL21_CODE.index("BEGIN;")
    assert begin < SQL21_CODE.index("DROP VIEW IF EXISTS api.lending_trades")
    assert SQL21_CODE.endswith("COMMIT;")
    assert SQL21_CODE.count("BEGIN;") == 1 and SQL21_CODE.count("COMMIT;") == 1
