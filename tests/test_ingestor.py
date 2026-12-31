"""
Unit tests for the consolidated pipeline — supabase_client helpers,
CVM helper functions, and BACEN ingestor.

All Supabase and external HTTP calls are mocked so these run offline.
"""

import pytest
from datetime import date
from typing import Any, Dict, List
from unittest.mock import MagicMock, AsyncMock, patch


class _FakeCursor:
    """Minimal psycopg2-style cursor usable as a context manager."""

    def __init__(self, fetch: List[Any] | None = None):
        self._fetch = fetch or []
        self.executed: List[Any] = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return self._fetch


class _FakeClient:
    """Returns the same _FakeCursor each call so tests can inspect it."""

    def __init__(self, fetch: List[Any] | None = None):
        self.cursor_obj = _FakeCursor(fetch)

    def cursor(self):
        return self.cursor_obj


def test_cvm_ingestor_accepts_explicit_dependencies_without_opening_database():
    from src.pipeline.cvm_pipeline import CVMIngestor

    service = object()
    cia_fetcher = object()
    client = _FakeClient()
    with patch("src.pipeline.cvm_pipeline.CVMFetcher") as default_service, patch(
        "src.pipeline.cvm_pipeline.CIAFetcher"
    ) as default_cia, patch(
        "src.pipeline.cvm_pipeline.get_pg_client"
    ) as default_client:
        ingestor = CVMIngestor(
            service=service, cia_fetcher=cia_fetcher, client=client
        )

    default_service.assert_not_called()
    default_cia.assert_not_called()
    default_client.assert_not_called()
    assert ingestor.failures == []
    assert ingestor.skips == []


def test_daily_annual_plan_keeps_fip_and_cia_slices_separate_from_execution():
    from src.pipeline.cvm_pipeline import CVMIngestor, FIP_PERIODIC_CONFIGS

    ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=_FakeClient())
    tasks = ingestor._plan_daily_annual_tasks({"fip", "cia_aberta"}, 2026)
    try:
        descriptions = {task.description for task in tasks}
        assert {f"fip/{doc_type} 2026" for _, doc_type in FIP_PERIODIC_CONFIGS} <= descriptions
        assert {"cia_aberta/ipe 2026", "cia_aberta/fca_valor_mobiliario 2026",
                "cia_aberta/fre_outro_valor_mobiliario 2026",
                "cia_aberta/itr 2026", "cia_aberta/dfp 2026"} <= descriptions
        # #383: last year's ITR/DFP, only the documents SILO does not hold.
        assert {"cia_aberta/itr 2025 new versions", "cia_aberta/dfp 2025 new versions"} <= descriptions
        # #1161: share counts (ITR and DFP composição) and the two FRE members.
        assert {"cia_aberta/itr_composicao_capital 2026", "cia_aberta/dfp_composicao_capital 2026",
                "cia_aberta/fre_capital_social 2026", "cia_aberta/fre_distribuicao_capital 2026"} <= descriptions
        # #1457: the VLMO filing index and movements.
        assert {"cia_aberta/vlmo 2026", "cia_aberta/vlmo_con 2026",
                "cia_aberta/vlmo 2025", "cia_aberta/vlmo_con 2025"} <= descriptions
        # #1512: the auditor's report and statements.
        assert {f"cia_aberta/{doc}_parecer {y}" for doc in ("itr", "dfp")
                for y in (2025, 2026)} <= descriptions
        # #1458: the four FRE governance members.
        assert {"cia_aberta/fre_posicao_acionaria 2026",
                "cia_aberta/fre_remuneracao_total_orgao 2026",
                "cia_aberta/fre_transacao_parte_relacionada 2026",
                "cia_aberta/fre_administrador_membro_conselho_fiscal 2026"} <= descriptions
        # #1471: seven more of them.
        assert {f"cia_aberta/fre_{member} 2026" for member in (
            "membro_comite", "remuneracao_maxima_minima_media", "remuneracao_variavel",
            "remuneracao_acao", "acao_entregue", "relacao_familiar", "relacao_subordinacao",
        )} <= descriptions
        # #1472: eight more.
        assert {f"cia_aberta/fre_{member} 2026" for member in (
            "participacao_sociedade", "posicao_acionaria_classe_acao", "capital_social_classe_acao",
            "capital_social_titulo_conversivel", "distribuicao_capital_classe_acao",
            "titulo_exterior", "mercado_estrangeiro", "titular_valor_mobiliario",
        )} <= descriptions
        # #1473: the filing index, auditors and signatories.
        assert {f"cia_aberta/fre_{member} 2026"
                for member in ("documento", "auditor", "responsavel")} <= descriptions
        # #1512 group B: the eleven FRE workforce members.
        assert {"cia_aberta/fre_empregado_pcd 2026",
                "cia_aberta/fre_administrador_declaracao_raca 2026"} <= descriptions
        assert len(tasks) == len(FIP_PERIODIC_CONFIGS) + 52
    finally:
        for task in tasks:
            task.operation.close()


class TestDailyItrDfpRunsSerially:
    """#1108: the daily ITR/DFP slices run in their own batch at concurrency 1.

    Concurrent reads of these ZIPs made CVM return content with zero rows and no
    error (the backfill's comment), so they follow the main batch, one at a time.
    """

    async def test_itr_dfp_get_a_serial_batch_after_the_main_one(self, monkeypatch):
        from src.pipeline.cvm_pipeline import CVMIngestor

        monkeypatch.setenv("CVM_DAILY_SCOPE", "cia_aberta,fip")
        monkeypatch.setenv("CVM_DAILY_CONCURRENCY", "8")
        ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=_FakeClient())

        async def _zero():
            return 0

        ingestor.ingest_cia_cad = _zero
        batches = []

        async def _record(tasks, concurrency, totals, label):
            batches.append((label, concurrency, [t.table for t in tasks]))
            for task in tasks:
                task.operation.close()

        ingestor._run_task_batches = _record
        await ingestor.daily_update()

        assert [label for label, _, _ in batches] == ["Daily update", "Daily update ITR/DFP"]
        (_, main_conc, main_tables), (_, serial_conc, serial_tables) = batches
        assert main_conc == 8
        assert serial_conc == 1
        # Both years, both doc types: 4 ITR/DFP slices, all in the serial batch.
        assert serial_tables == ["cia_account"] * 4
        assert "cia_account" not in main_tables
        assert {"cia_event", "cia_ticker", "cvm_fip_periodic"} <= set(main_tables)


class TestCiaItrDfpDailyDispatch:
    """The current year's ITR/DFP: full on Monday, new versions otherwise (#961).

    CVM regenerates the ZIPs on Sunday after that day's run, so Monday's run is
    the first to see each new file. The previous year is always new versions
    (#383), and backfill never goes through this planner.
    """

    @staticmethod
    def _calls(today):
        from src.pipeline.cvm_pipeline import CVMIngestor

        ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=_FakeClient())
        calls = []

        async def _noop():
            return 0

        def full(doc_type, year):
            calls.append(("full", doc_type, year))
            return _noop()

        def new_versions(doc_type, year):
            calls.append(("new", doc_type, year))
            return _noop()

        ingestor.ingest_cia_itr_dfp = full
        ingestor.ingest_cia_itr_dfp_new_versions = new_versions
        year = today.year if today is not None else 2026
        tasks = ingestor._plan_daily_annual_tasks({"cia_aberta"}, year, today)
        try:
            return sorted(calls), {t.description for t in tasks}
        finally:
            for task in tasks:
                task.operation.close()

    def test_monday_reads_the_current_year_in_full(self):
        calls, descriptions = self._calls(date(2026, 10, 12))  # a Monday
        assert calls == sorted([
            ("full", "itr", 2026), ("full", "dfp", 2026),
            ("new", "itr", 2025), ("new", "dfp", 2025),
        ])
        assert {"cia_aberta/itr 2026", "cia_aberta/dfp 2026"} <= descriptions

    def test_other_days_read_only_new_versions_of_both_years(self):
        # Tuesday to Sunday: Sunday's run comes before CVM's regeneration.
        for day in range(13, 19):
            today = date(2026, 10, day)
            assert today.weekday() != 0
            calls, descriptions = self._calls(today)
            assert calls == sorted([
                ("new", "itr", 2026), ("new", "dfp", 2026),
                ("new", "itr", 2025), ("new", "dfp", 2025),
            ]), today
            assert {"cia_aberta/itr 2026 new versions",
                    "cia_aberta/dfp 2026 new versions"} <= descriptions

    def test_no_today_keeps_the_full_read(self):
        calls, _ = self._calls(None)
        assert ("full", "itr", 2026) in calls and ("full", "dfp", 2026) in calls

    async def test_backfill_stays_on_the_full_read(self):
        from src.pipeline.cvm_pipeline import CVMIngestor

        ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=_FakeClient())
        calls = []

        async def _zero(*_args):
            return 0

        def full(doc_type, year):
            calls.append(("full", doc_type, year))
            return _zero()

        def new_versions(doc_type, year):
            calls.append(("new", doc_type, year))
            return _zero()

        ingestor.ingest_cia_cad = lambda: _zero()
        ingestor.ingest_cia_ipe = lambda year: _zero()
        ingestor.ingest_cia_fca = lambda year: _zero()
        ingestor.ingest_cia_share_counts = lambda doc_type, year: _zero()
        ingestor.ingest_cia_parecer = lambda doc_type, year: _zero()
        ingestor.ingest_cia_fre = lambda doc_type, year: _zero()
        ingestor.ingest_cia_fre_ovm = lambda year: _zero()
        ingestor.ingest_cia_fre_workforce = lambda doc_type, year: _zero()
        ingestor.ingest_cia_vlmo = lambda doc_type, year: _zero()
        ingestor.ingest_cia_fre_governance = lambda doc_type, year: _zero()
        ingestor.ingest_cia_itr_dfp = full
        ingestor.ingest_cia_itr_dfp_new_versions = new_versions
        await ingestor.backfill(start_year=2025, end_year=2026, entity_filter="cia_aberta")
        assert sorted(calls) == sorted(
            ("full", d, y) for y in (2025, 2026) for d in ("itr", "dfp")
        )

    def test_full_read_weekday_is_monday(self):
        from src.pipeline import daily_window
        from src.pipeline.cvm_pipeline import _cia_itr_dfp_full_read

        assert daily_window.CIA_ITR_DFP_FULL_READ_WEEKDAY == 0
        assert _cia_itr_dfp_full_read(date(2026, 10, 19))
        assert not _cia_itr_dfp_full_read(date(2026, 10, 18))


# ---------------------------------------------------------------------------
# supabase_client helpers
# ---------------------------------------------------------------------------

class TestUpsertRows:
    """Tests for the supabase_client.upsert_rows chunking helper."""

    def _make_client(self):
        """Return a psycopg2-compatible client stub with a no-op cursor."""
        cur = MagicMock()
        cur.__enter__ = lambda s: s
        cur.__exit__ = MagicMock(return_value=False)
        client = MagicMock()
        client.cursor.return_value = cur
        client.reconnect = MagicMock()
        return client

    def test_upsert_empty_rows_returns_zero(self):
        from src.store.pg_client import upsert_rows
        client = self._make_client()
        assert upsert_rows(client, "test_table", []) == 0
        client.cursor.assert_not_called()

    def test_upsert_small_batch_single_call(self):
        from src.store.pg_client import upsert_rows
        call_sizes: List[int] = []

        with patch("psycopg2.extras.execute_values") as mock_ev:
            def _capture(cur, sql, vals, **kw):
                call_sizes.append(len(vals))
            mock_ev.side_effect = _capture

            rows = [{"id": i} for i in range(10)]
            result = upsert_rows(self._make_client(), "test_table", rows)

        assert result == 10
        assert call_sizes == [10]

    def test_upsert_large_batch_chunked(self, monkeypatch):
        """Rows > 500 should be split into multiple execute_values calls."""
        from src.store.pg_client import upsert_rows
        call_sizes: List[int] = []

        monkeypatch.delenv("CVM_UPSERT_CHUNK_SIZE", raising=False)

        with patch("psycopg2.extras.execute_values") as mock_ev:
            def _capture(cur, sql, vals, **kw):
                call_sizes.append(len(vals))
            mock_ev.side_effect = _capture

            rows = [{"id": i} for i in range(1100)]
            result = upsert_rows(self._make_client(), "big_table", rows)

        assert result == 1100
        assert call_sizes == [500, 500, 100]

    def test_upsert_deduplicates_when_conflict_columns_set(self):
        """When conflict_columns is passed, duplicate keys collapse to last write."""
        from src.store.pg_client import upsert_rows
        captured_vals: List[Any] = []

        with patch("psycopg2.extras.execute_values") as mock_ev:
            def _capture(cur, sql, vals, **kw):
                captured_vals.extend(vals)
            mock_ev.side_effect = _capture

            rows = [
                {"cnpj": "A", "period": "2025-03-31", "k": "x", "v": 1},
                {"cnpj": "B", "period": "2025-03-31", "k": "y", "v": 2},
                {"cnpj": "A", "period": "2025-03-31", "k": "x", "v": 99},
            ]
            result = upsert_rows(
                self._make_client(), "t", rows, conflict_columns="cnpj,period,k"
            )

        assert result == 2
        assert len(captured_vals) == 2
        vals_sorted = sorted(captured_vals, key=lambda t: t[0])
        assert vals_sorted[0][3] == 99   # cnpj=A, last write wins
        assert vals_sorted[1][3] == 2    # cnpj=B

    def test_upsert_no_dedup_when_conflict_columns_unset(self):
        """Without conflict_columns, duplicate inputs are kept as-is."""
        from src.store.pg_client import upsert_rows
        captured_vals: List[Any] = []

        with patch("psycopg2.extras.execute_values") as mock_ev:
            def _capture(cur, sql, vals, **kw):
                captured_vals.extend(vals)
            mock_ev.side_effect = _capture

            rows = [{"id": 1}, {"id": 1}, {"id": 1}]
            result = upsert_rows(self._make_client(), "t", rows)

        assert result == 3
        assert len(captured_vals) == 3

    def test_upsert_chunk_size_can_be_overridden_by_env(self, monkeypatch):
        from src.store.pg_client import upsert_rows
        call_sizes: List[int] = []

        monkeypatch.setenv("CVM_UPSERT_CHUNK_SIZE", "250")

        with patch("psycopg2.extras.execute_values") as mock_ev:
            def _capture(cur, sql, vals, **kw):
                call_sizes.append(len(vals))
                assert kw["page_size"] == 250
            mock_ev.side_effect = _capture

            rows = [{"id": i} for i in range(600)]
            result = upsert_rows(self._make_client(), "env_table", rows)

        assert result == 600
        assert call_sizes == [250, 250, 100]

    def test_ssl_syscall_eof_is_retried_then_succeeds(self, monkeypatch):
        """A dropped SSL socket must reconnect, not fail the daily run.

        Run 33237536770 raised `SSL SYSCALL error: EOF detected` on the first
        b3_corporate_event chunk and exited 1 because that string was not in
        the retry matcher. Retrying with a fresh connection is the recovery.
        """
        from src.store.pg_client import upsert_rows

        monkeypatch.setattr("src.store.pg_client.time.sleep", lambda _s: None)
        calls = {"n": 0}

        with patch("psycopg2.extras.execute_values") as mock_ev:
            def _flaky(cur, sql, vals, **kw):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise Exception("SSL SYSCALL error: EOF detected")

            mock_ev.side_effect = _flaky
            client = self._make_client()
            result = upsert_rows(client, "b3_corporate_event", [{"id": 1}])

        assert result == 1
        assert calls["n"] == 2
        client.reconnect.assert_called_once()

    def test_non_transient_error_is_not_retried(self):
        from src.store.pg_client import upsert_rows

        with patch("psycopg2.extras.execute_values") as mock_ev:
            mock_ev.side_effect = Exception('column "nope" does not exist')
            client = self._make_client()
            with pytest.raises(Exception, match="column"):
                upsert_rows(client, "t", [{"id": 1}])
        client.reconnect.assert_not_called()
        assert mock_ev.call_count == 1


class TestTransientDbError:
    """The retry classifier that decides whether an upsert is retried."""

    def test_ssl_syscall_eof_is_retryable(self):
        from src.store.pg_client import _is_transient_db_error

        # Verbatim from run 33237536770 (2026-08-29 daily ingest).
        assert _is_transient_db_error(
            Exception("SSL SYSCALL error: EOF detected")
        )

    def test_original_connection_markers_still_match(self):
        from src.store.pg_client import _is_transient_db_error

        assert _is_transient_db_error(Exception("server closed the connection unexpectedly"))
        assert _is_transient_db_error(Exception("canceling statement due to statement timeout"))
        assert _is_transient_db_error(Exception("57014"))

    def test_integrity_and_syntax_errors_are_not_retryable(self):
        from src.store.pg_client import _is_transient_db_error

        assert not _is_transient_db_error(
            Exception('duplicate key value violates unique constraint "uq_b3_corporate_event"')
        )
        assert not _is_transient_db_error(Exception('column "nope" does not exist'))


# ---------------------------------------------------------------------------
# cvm_ingestor helpers
# ---------------------------------------------------------------------------

class TestCVMIngestorHelpers:
    """Tests for field extraction and CNPJ normalisation helpers."""

    def test_normalize_cnpj_strips_punctuation(self):
        from src.pipeline.cvm_pipeline import _normalize_cnpj
        assert _normalize_cnpj("12.345.678/0001-90") == "12345678000190"

    def test_normalize_cnpj_already_digits(self):
        from src.pipeline.cvm_pipeline import _normalize_cnpj
        assert _normalize_cnpj("12345678000190") == "12345678000190"

    def test_normalize_cnpj_empty_string(self):
        from src.pipeline.cvm_pipeline import _normalize_cnpj
        assert _normalize_cnpj("") == ""

    def test_find_field_first_match(self):
        from src.pipeline.cvm_pipeline import _find_field
        row = {"DENOM_SOCIAL": "FUNDO X", "NM_FUNDO": "FUNDO Y"}
        assert _find_field(row, "DENOM_SOCIAL", "NM_FUNDO") == "FUNDO X"

    def test_find_field_fallback_match(self):
        from src.pipeline.cvm_pipeline import _find_field
        row = {"NM_FUNDO": "FUNDO Y"}
        assert _find_field(row, "DENOM_SOCIAL", "NM_FUNDO") == "FUNDO Y"

    def test_find_field_none_when_missing(self):
        from src.pipeline.cvm_pipeline import _find_field
        row = {"OTHER": "value"}
        assert _find_field(row, "DENOM_SOCIAL") is None

    def test_find_field_empty_string_returns_none(self):
        from src.pipeline.cvm_pipeline import _find_field
        row = {"DENOM_SOCIAL": ""}
        assert _find_field(row, "DENOM_SOCIAL") is None

    def test_find_cnpj_field_prefers_fundo_suffix(self):
        from src.pipeline.cvm_pipeline import _find_cnpj_field
        row = {"CNPJ_SECURIT": "11111111000111", "CNPJ_FUNDO": "22222222000122"}
        assert _find_cnpj_field(row, prefer_suffix="fundo") == "22222222000122"

    def test_find_cnpj_field_fallback_any_cnpj(self):
        from src.pipeline.cvm_pipeline import _find_cnpj_field
        row = {"CNPJ_FUNDO": "12345678000190"}
        assert _find_cnpj_field(row, prefer_suffix="securit") == "12345678000190"

    def test_find_inadimpl_matches_inadimpl_key(self):
        from src.pipeline.cvm_pipeline import _find_inadimpl
        row = {"VL_INADIMPL": "5000.00", "VL_QUOTA": "100"}
        assert _find_inadimpl(row) == "5000.00"

    def test_find_inadimpl_returns_none_when_absent(self):
        from src.pipeline.cvm_pipeline import _find_inadimpl
        row = {"VL_QUOTA": "100", "VL_PATRIM_LIQ": "1000000"}
        assert _find_inadimpl(row) is None

    def test_daily_month_pairs_handles_year_rollover(self):
        from src.pipeline.cvm_pipeline import _daily_month_pairs
        assert _daily_month_pairs(date(2026, 1, 15)) == [(2025, 12), (2026, 1)]

    def test_trailing_months_orders_oldest_first(self):
        from src.pipeline.cvm_pipeline import _trailing_months
        assert _trailing_months(date(2026, 6, 7), 4) == [
            (2026, 3), (2026, 4), (2026, 5), (2026, 6),
        ]

    def test_trailing_months_crosses_year_boundary(self):
        from src.pipeline.cvm_pipeline import _trailing_months
        assert _trailing_months(date(2026, 2, 1), 4) == [
            (2025, 11), (2025, 12), (2026, 1), (2026, 2),
        ]

    def test_iter_month_pairs_respects_available_from(self):
        from src.pipeline.cvm_pipeline import _iter_month_pairs
        months = _iter_month_pairs([2024, 2025], date(2025, 8, 10), available_from=date(2025, 5, 1))
        assert months == [(2025, 5), (2025, 6), (2025, 7), (2025, 8)]

    def test_resolve_securit_instrument_type_uses_explicit_map(self):
        from src.pipeline.ingest_securit import _resolve_instrument_type
        assert _resolve_instrument_type("cri_fluxo") == "cri_mensal"


class TestCVMIngestorOrchestration:
    @pytest.mark.asyncio
    async def test_daily_update_core_scope_skips_yearly_entities(self, monkeypatch):
        from src.pipeline.cvm_pipeline import CVMIngestor

        monkeypatch.setenv("CVM_DAILY_SCOPE", "core")
        monkeypatch.setenv("CVM_DAILY_CONCURRENCY", "2")

        ingestor = CVMIngestor.__new__(CVMIngestor)
        ingestor.ingest_fund_registry = AsyncMock(return_value=0)
        ingestor.ingest_fund_registry_cvm175 = AsyncMock(return_value=0)
        ingestor.ingest_fi_cad_hist = AsyncMock(return_value=0)
        ingestor.ingest_etf_registry = AsyncMock(return_value=0)
        ingestor._refresh_etf_metrics = MagicMock()
        ingestor.ingest_fi_diario = AsyncMock(return_value=1)
        ingestor.ingest_fi_cda = AsyncMock(return_value=1)
        ingestor.ingest_fi_perfil = AsyncMock(return_value=1)
        # The FI slices below were left unmocked and failed quietly into the
        # ledger; since #691 a failed slice raises CVMRunFailed, so mock them.
        for name in ("ingest_fi_cda_acoes", "ingest_fi_cda_cotas",
                     "ingest_fi_cda_debentures", "ingest_fi_lamina",
                     "ingest_fi_balancete", "ingest_fi_extrato"):
            setattr(ingestor, name, AsyncMock(return_value=1))
        ingestor.ingest_fidc_mensal = AsyncMock(return_value=1)
        ingestor.ingest_fidc_tranche = AsyncMock(return_value=1)
        ingestor.ingest_fidc_tranche_flows = AsyncMock(return_value=1)
        ingestor.ingest_fidc_aging = AsyncMock(return_value=1)
        ingestor.ingest_fidc_setor = AsyncMock(return_value=1)
        ingestor.ingest_fidc_scr = AsyncMock(return_value=1)
        ingestor.ingest_fidc_sacado = AsyncMock(return_value=1)
        ingestor.ingest_fidc_cedente = AsyncMock(return_value=1)
        ingestor.ingest_fidc_garantia = AsyncMock(return_value=1)
        ingestor.ingest_fiagro_mensal = AsyncMock(return_value=1)
        ingestor.ingest_fip_periodic = AsyncMock(return_value=1)
        ingestor.ingest_fii_mensal = AsyncMock(return_value=1)
        ingestor.ingest_fii_periodic = AsyncMock(return_value=1)
        ingestor.ingest_securit_mensal = AsyncMock(return_value=1)
        ingestor.ingest_securit_serie = AsyncMock(return_value=1)
        ingestor.ingest_securit_fluxo = AsyncMock(return_value=1)
        ingestor.ingest_securit_dfin = AsyncMock(return_value=1)

        totals = await ingestor.daily_update()

        assert totals["cvm_fi_diario"] > 0
        assert totals["cvm_fidc_mensal"] > 0
        assert totals["cvm_fiagro_mensal"] > 0
        assert totals["cvm_fip_periodic"] == 0
        assert totals["cvm_fii_mensal"] == 0
        assert totals["cvm_securit_mensal"] == 0
        assert ingestor.ingest_fund_registry.await_count == 1
        # ETF is a distinct entity but kept in core scope: it still refreshes,
        # and its materialized metrics are refreshed once after ingest.
        assert ingestor.ingest_etf_registry.await_count == 1
        assert ingestor._refresh_etf_metrics.call_count == 1
        assert ingestor.ingest_fip_periodic.await_count == 0
        assert ingestor.ingest_fii_mensal.await_count == 0
        assert ingestor.ingest_securit_mensal.await_count == 0


class TestResolveDailyEntities:
    """ETF is a first-class daily-scope entity, gated on its own token."""

    def test_all_scope_includes_etf(self, monkeypatch):
        from src.pipeline.cvm_pipeline import _resolve_daily_entities
        monkeypatch.setenv("CVM_DAILY_SCOPE", "all")
        assert "etf" in _resolve_daily_entities()

    def test_core_scope_includes_etf(self, monkeypatch):
        from src.pipeline.cvm_pipeline import _resolve_daily_entities
        monkeypatch.setenv("CVM_DAILY_SCOPE", "core")
        assert "etf" in _resolve_daily_entities()

    def test_etf_selectable_on_its_own(self, monkeypatch):
        from src.pipeline.cvm_pipeline import _resolve_daily_entities
        monkeypatch.setenv("CVM_DAILY_SCOPE", "etf")
        assert _resolve_daily_entities() == {"etf"}

    def test_explicit_scope_without_etf_excludes_it(self, monkeypatch):
        from src.pipeline.cvm_pipeline import _resolve_daily_entities
        monkeypatch.setenv("CVM_DAILY_SCOPE", "fidc,fii")
        assert "etf" not in _resolve_daily_entities()


class TestRefreshEtfMetrics:
    """etf_daily / etf_latest are PLAIN VIEWS — there is nothing to refresh.

    This class used to assert the opposite, and the assertion was wrong in a way
    that hid a daily error. Migration 06 creates the pair as materialized views,
    but 10_fix_etf_view_kind.sql runs after it (10 > 06 lexically) and converts
    them back to plain views on purpose — its stated job is to stop 06 winning.
    So every schema apply ends with plain views, and the pipeline's
    `REFRESH MATERIALIZED VIEW CONCURRENTLY` could never succeed:

        refresh etf materialized views failed:
        "etf_daily" is not a table or materialized view

    Nothing was ever stale because of it — a plain view is computed at query
    time — but the warning fired on every single daily run.
    """

    def test_does_not_issue_any_refresh(self):
        """A REFRESH here is an error against a plain view, not a no-op."""
        from src.pipeline.cvm_pipeline import CVMIngestor

        executed: List[str] = []

        class _Cur:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql):
                executed.append(sql)

        class _Client:
            def cursor(self):
                return _Cur()

        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = _Client()
        ing._refresh_etf_metrics()

        assert executed == [], (
            "etf_daily/etf_latest are plain views after migration 10; any SQL "
            f"issued here fails on every daily run. Got: {executed}"
        )

    def test_survives_without_a_database(self):
        """Being a no-op, it must not even reach for a connection."""
        from src.pipeline.cvm_pipeline import CVMIngestor

        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = None  # would raise if the method touched the DB
        ing._refresh_etf_metrics()

class TestMonthlyTargets:
    """Gap-aware trailing window for monthly datasets (self-heals CVM's lag)."""

    def test_always_includes_current_and_previous_month(self):
        from src.pipeline.cvm_pipeline import CVMIngestor, _daily_month_pairs
        today = date(2026, 6, 7)
        ing = CVMIngestor.__new__(CVMIngestor)
        # Whole trailing window already loaded -> only the base months remain.
        from src.pipeline.cvm_pipeline import _trailing_months, _DAILY_LOOKBACK_MONTHS
        ing._supabase = _FakeClient(fetch=_trailing_months(today, _DAILY_LOOKBACK_MONTHS))
        targets = ing._monthly_targets("fidc", "mensal", today)
        assert targets == _daily_month_pairs(today)

    def test_fills_recently_published_gaps(self):
        from src.pipeline.cvm_pipeline import (
            CVMIngestor, _daily_month_pairs, _trailing_months, _DAILY_LOOKBACK_MONTHS,
        )
        today = date(2026, 6, 7)
        base = _daily_month_pairs(today)
        window = _trailing_months(today, _DAILY_LOOKBACK_MONTHS)
        # Only the newest month is loaded; older in-window months are gaps.
        loaded = [base[-1]]
        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = _FakeClient(fetch=loaded)
        targets = ing._monthly_targets("fidc", "mensal_tab_x2", today)
        for ym in base:                       # base always present
            assert ym in targets
        for ym in window:                     # every unloaded in-window month healed
            if ym not in loaded:
                assert ym in targets
        assert targets == sorted(set(targets))  # sorted, deduped

    def test_falls_back_to_base_on_db_error(self):
        from src.pipeline.cvm_pipeline import CVMIngestor, _daily_month_pairs

        class _Boom:
            def cursor(self):
                raise RuntimeError("db down")

        today = date(2026, 6, 7)
        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = _Boom()
        # Degrades to current+previous only — never a deep-history fetch storm.
        assert ing._monthly_targets("fi", "inf_diario", today) == _daily_month_pairs(today)


class TestCdaRefreshFloor:
    """CDA months stay in the daily window until M+5, loaded or not (#551).

    CVM publishes a CDA month partial and completes it about 90 days after
    month-end; a partial month has an ok log row, so only a fixed floor brings
    it back.
    """

    _ALL_LOADED = [(y, m) for y in (2025, 2026, 2027) for m in range(1, 13)]

    @pytest.mark.parametrize("doc_type", ["cda", "cda_acoes", "cda_cotas", "cda_debentures"])
    def test_every_block_refetches_through_m_plus_5_even_when_loaded(self, doc_type):
        from src.pipeline.cvm_pipeline import CVMIngestor
        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = _FakeClient(fetch=self._ALL_LOADED)
        targets = ing._monthly_targets("fi", doc_type, date(2026, 10, 3))
        assert targets == [(2026, m) for m in range(5, 11)]

    def test_other_monthly_datasets_keep_current_and_previous_only(self):
        from src.pipeline.cvm_pipeline import CVMIngestor
        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = _FakeClient(fetch=self._ALL_LOADED)
        today = date(2026, 10, 3)
        assert ing._monthly_targets("fi", "inf_diario", today) == [(2026, 9), (2026, 10)]
        assert ing._monthly_targets("fidc", "mensal", today) == [(2026, 9), (2026, 10)]

    def test_a_month_leaves_the_floor_after_m_plus_5(self):
        from src.pipeline.cvm_pipeline import CVMIngestor
        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = _FakeClient(fetch=self._ALL_LOADED)
        targets = ing._monthly_targets("fi", "cda", date(2026, 11, 1))
        assert (2026, 5) not in targets       # May's M+5 was October
        assert targets[0] == (2026, 6)
        assert targets[-1] == (2026, 11)

    def test_floor_crosses_the_year_boundary(self):
        from src.pipeline.cvm_pipeline import CVMIngestor
        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = _FakeClient(fetch=self._ALL_LOADED)
        targets = ing._monthly_targets("fi", "cda_acoes", date(2027, 2, 10))
        assert targets == [(2026, 9), (2026, 10), (2026, 11), (2026, 12), (2027, 1), (2027, 2)]

    def test_floor_survives_a_db_error(self):
        from src.pipeline.cvm_pipeline import CVMIngestor

        class _Boom:
            def cursor(self):
                raise RuntimeError("db down")

        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = _Boom()
        targets = ing._monthly_targets("fi", "cda_cotas", date(2026, 10, 3))
        assert targets == [(2026, m) for m in range(5, 11)]


class TestUnreadTablesAreNotPlanned:
    """#877: nothing reads these tables, so no daily slice writes them. Tables and rows stay."""

    UNREAD = {"cvm_fidc_garantia", "cvm_fii_periodic", "cvm_securit_mensal"}

    def test_daily_plan_has_no_unread_table(self):
        from src.pipeline.cvm_pipeline import CVMIngestor
        ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=_FakeClient())
        today = date(2026, 10, 3)
        entities = {"fidc", "fii", "securit"}
        tasks = ingestor._plan_daily_monthly_tasks(entities, today)
        tasks += ingestor._plan_daily_annual_tasks(entities, today.year, today)
        try:
            tables = {task.table for task in tasks}
        finally:
            for task in tasks:
                task.operation.close()
        assert tables, "the plan must still run the neighbours"
        assert not tables & self.UNREAD
        assert {"cvm_fidc_cedente", "cvm_fii_mensal", "cvm_securit_serie"} <= tables


class TestFiiPreviousYearInQ1:
    """January to March, the daily run also re-reads last year's FII files (#551)."""

    @staticmethod
    def _fii_descriptions(today):
        from src.pipeline.cvm_pipeline import CVMIngestor
        ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=_FakeClient())
        tasks = ingestor._plan_daily_annual_tasks({"fii"}, today.year, today)
        try:
            return [task.description for task in tasks]
        finally:
            for task in tasks:
                task.operation.close()

    def test_february_plans_both_years(self):
        from src.pipeline.cvm_pipeline import FII_MENSAL_DOC_TYPES, FII_PERIODIC_DOC_TYPES
        descriptions = self._fii_descriptions(date(2027, 2, 10))
        per_year = len(FII_MENSAL_DOC_TYPES) + 1  # cvm_fii_periodic is not run (#877)
        assert len(descriptions) == 2 * per_year
        for year in (2026, 2027):
            assert {f"fii/{d} {year}" for d in FII_MENSAL_DOC_TYPES} <= set(descriptions)
            assert not {f"fii/{d} {year}" for d in FII_PERIODIC_DOC_TYPES} & set(descriptions)
            assert f"fii/trimestral_imovel {year}" in descriptions

    def test_march_still_plans_previous_year_and_april_does_not(self):
        assert "fii/trimestral_imovel 2026" in self._fii_descriptions(date(2027, 3, 31))
        april = self._fii_descriptions(date(2027, 4, 1))
        assert all(d.endswith(" 2027") for d in april)


class TestFipSecuritPreviousYearInQ1:
    """January to March, the daily run also re-reads last year's FIP and SECURIT
    files: both are keyed by reference year, so December's reports land in last
    year's file (#1106)."""

    @staticmethod
    def _descriptions(entity, today):
        from src.pipeline.cvm_pipeline import CVMIngestor
        ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=_FakeClient())
        tasks = ingestor._plan_daily_annual_tasks({entity}, today.year, today)
        try:
            return [task.description for task in tasks]
        finally:
            for task in tasks:
                task.operation.close()

    @staticmethod
    def _securit_types():
        from src.pipeline.cvm_pipeline import (
            SECURIT_DFIN_TYPES, SECURIT_FLUXO_TYPES, SECURIT_SERIE_TYPES,
        )
        return list(SECURIT_SERIE_TYPES) + list(SECURIT_FLUXO_TYPES) + list(SECURIT_DFIN_TYPES)

    def test_january_plans_both_years(self):
        from src.pipeline.cvm_pipeline import FIP_PERIODIC_CONFIGS
        fip = self._descriptions("fip", date(2027, 1, 2))
        assert len(fip) == 2 * len(FIP_PERIODIC_CONFIGS)
        securit = self._descriptions("securit", date(2027, 1, 2))
        assert len(securit) == 2 * len(self._securit_types())
        for year in (2026, 2027):
            assert {f"fip/{d} {year}" for _, d in FIP_PERIODIC_CONFIGS} <= set(fip)
            assert {f"securit/{t} {year}" for t in self._securit_types()} <= set(securit)

    def test_april_plans_only_the_current_year(self):
        from src.pipeline.cvm_pipeline import FIP_PERIODIC_CONFIGS
        fip = self._descriptions("fip", date(2027, 4, 1))
        securit = self._descriptions("securit", date(2027, 4, 1))
        assert fip == [f"fip/{d} 2027" for _, d in FIP_PERIODIC_CONFIGS]
        assert len(securit) == len(self._securit_types())
        assert all(d.endswith(" 2027") for d in securit)


class TestLogFinishStatus:
    """A not-yet-published month (404) is 'skipped', not a false 'error'."""

    def _status_for(self, error):
        from src.pipeline.cvm_pipeline import CVMIngestor
        ing = CVMIngestor.__new__(CVMIngestor)
        client = _FakeClient()
        ing._supabase = client
        ing._log_finish("run-id", 0, error)
        _sql, params = client.cursor_obj.executed[-1]
        return params[1]  # status is the 2nd bound parameter

    def test_data_not_found_is_skipped(self):
        assert self._status_for("Data not found at https://dados.cvm.gov.br/...202606...") == "skipped"

    def test_other_error_stays_error(self):
        assert self._status_for("No CSV file found in ZIP. Files: []") == "error"

    def test_success_is_ok(self):
        from src.pipeline.cvm_pipeline import CVMIngestor
        ing = CVMIngestor.__new__(CVMIngestor)
        client = _FakeClient()
        ing._supabase = client
        ing._log_finish("run-id", 42)
        _sql, params = client.cursor_obj.executed[-1]
        assert params[1] == "ok"
        assert params[0] == 42

    def test_refresh_swallows_errors(self):
        from src.pipeline.cvm_pipeline import CVMIngestor

        class _Client:
            def cursor(self):
                raise RuntimeError("db down")

        ing = CVMIngestor.__new__(CVMIngestor)
        ing._supabase = _Client()
        # Must not raise — a failed refresh should not abort the ingest run.
        ing._refresh_etf_metrics()

    def test_disabled_flag_parsing(self, monkeypatch):
        from src.pipeline.cvm_pipeline import _etf_refresh_disabled

        monkeypatch.delenv("CVM_SKIP_ETF_REFRESH", raising=False)
        assert _etf_refresh_disabled() is False
        for v in ("1", "true", "TRUE", "yes"):
            monkeypatch.setenv("CVM_SKIP_ETF_REFRESH", v)
            assert _etf_refresh_disabled() is True
        for v in ("0", "", "no", "false"):
            monkeypatch.setenv("CVM_SKIP_ETF_REFRESH", v)
            assert _etf_refresh_disabled() is False


def _mocked_daily_ingestor():
    """A CVMIngestor with every ingest_* method (and the matview refresh) mocked,
    for exercising daily_update's scope/refresh gating without a DB."""
    from src.pipeline.cvm_pipeline import CVMIngestor

    ing = CVMIngestor.__new__(CVMIngestor)
    for name in (
        "ingest_fund_registry", "ingest_fund_registry_cvm175", "ingest_fi_cad_hist", "ingest_etf_registry",
        "ingest_fi_diario", "ingest_fi_cda", "ingest_fi_perfil",
        "ingest_fi_cda_acoes", "ingest_fi_cda_cotas", "ingest_fi_cda_debentures",
        "ingest_fi_lamina", "ingest_fi_balancete", "ingest_fi_extrato",
        "ingest_fidc_mensal", "ingest_fidc_tranche", "ingest_fidc_tranche_flows",
        "ingest_fidc_aging", "ingest_fidc_setor", "ingest_fidc_scr",
        "ingest_fidc_sacado", "ingest_fidc_cedente", "ingest_fidc_garantia",
        "ingest_fiagro_mensal", "ingest_fip_periodic",
        "ingest_fii_mensal", "ingest_fii_periodic", "ingest_securit_mensal",
        "ingest_securit_serie", "ingest_securit_fluxo", "ingest_securit_dfin",
    ):
        setattr(ing, name, AsyncMock(return_value=0))
    ing._refresh_etf_metrics = MagicMock()
    return ing


class TestDailyEtfRefreshGating:
    """etf_daily is a matview over cvm_fi_diario, so an FI ingest (not just an ETF
    one) must refresh it — unless the refresh is deferred to an external step."""

    @pytest.mark.asyncio
    async def test_fi_only_scope_refreshes_metrics(self, monkeypatch):
        monkeypatch.setenv("CVM_DAILY_SCOPE", "fi")
        monkeypatch.delenv("CVM_SKIP_ETF_REFRESH", raising=False)
        ing = _mocked_daily_ingestor()
        await ing.daily_update()
        assert ing._refresh_etf_metrics.call_count == 1

    @pytest.mark.asyncio
    async def test_skip_env_defers_refresh(self, monkeypatch):
        monkeypatch.setenv("CVM_DAILY_SCOPE", "core")
        monkeypatch.setenv("CVM_SKIP_ETF_REFRESH", "1")
        ing = _mocked_daily_ingestor()
        await ing.daily_update()
        assert ing._refresh_etf_metrics.call_count == 0

    @pytest.mark.asyncio
    async def test_scope_without_fi_or_etf_skips_refresh(self, monkeypatch):
        monkeypatch.setenv("CVM_DAILY_SCOPE", "fidc,securit")
        monkeypatch.delenv("CVM_SKIP_ETF_REFRESH", raising=False)
        ing = _mocked_daily_ingestor()
        await ing.daily_update()
        assert ing._refresh_etf_metrics.call_count == 0


# ---------------------------------------------------------------------------
# BacenIngestor — ingest_sgs
# ---------------------------------------------------------------------------

class TestBacenIngestorSGS:
    @pytest.mark.asyncio
    async def test_ingest_sgs_flattens_multi_series(self):
        from src.pipeline.bacen_pipeline import BacenIngestor

        # BacenClient returns one record per date with all series as columns
        mock_records = [
            {
                "date": "2024-01-31",
                "SELIC_META": 11.75,
                "CDI": 11.65,
                "IPCA": 4.51,
                # Other series absent from this record — should be skipped
            }
        ]
        upserted: List[Dict] = []

        def _fake_upsert(client, table, rows, **kw):
            upserted.extend(rows)
            return len(rows)

        with patch("src.pipeline.bacen_pipeline.BacenIngestor._last_sgs_landing", return_value=None), \
             patch("src.pipeline.bacen_pipeline.BacenClient") as mock_client_cls, \
             patch("src.pipeline.bacen_pipeline.get_pg_client", return_value=MagicMock()), \
             patch("src.pipeline.bacen_pipeline.upsert_rows", side_effect=_fake_upsert):
            mock_client = mock_client_cls.return_value
            mock_client.get_sgs_series = AsyncMock(return_value=mock_records)
            ingestor = BacenIngestor()
            count = await ingestor.ingest_sgs("2024-01-01", "2024-01-31")

        # 3 series present in mock record → 3 rows
        assert count == 3
        codes_seen = {r["series_name"] for r in upserted}
        assert codes_seen == {"SELIC_META", "CDI", "IPCA"}
        selic_row = next(r for r in upserted if r["series_name"] == "SELIC_META")
        assert selic_row["reference_date"] == "2024-01-31"
        assert selic_row["value"] == pytest.approx(11.75)

    @pytest.mark.asyncio
    async def test_ingest_sgs_empty_response_returns_zero(self):
        from src.pipeline.bacen_pipeline import BacenIngestor

        with patch("src.pipeline.bacen_pipeline.BacenIngestor._last_sgs_landing", return_value=None), \
             patch("src.pipeline.bacen_pipeline.BacenClient") as mock_client_cls, \
             patch("src.pipeline.bacen_pipeline.get_pg_client", return_value=MagicMock()), \
             patch("src.pipeline.bacen_pipeline.upsert_rows", return_value=0):
            mock_client = mock_client_cls.return_value
            mock_client.get_sgs_series = AsyncMock(return_value=[])
            ingestor = BacenIngestor()
            count = await ingestor.ingest_sgs("2024-01-01")

        assert count == 0

    @pytest.mark.asyncio
    async def test_ingest_sgs_fetch_error_raises(self):
        """A broken SGS fetch is fatal, like PTAX and Expectativas.

        It used to log and return 0; the daily run then stayed green with
        bacen_sgs=0 (2026-09-03, runs 33721538761 and 33798733736).
        """
        from src.pipeline.bacen_pipeline import BacenIngestor

        with patch("src.pipeline.bacen_pipeline.BacenIngestor._last_sgs_landing", return_value=None), \
             patch("src.pipeline.bacen_pipeline.BacenClient") as mock_client_cls, \
             patch("src.pipeline.bacen_pipeline.get_pg_client", return_value=MagicMock()), \
             patch("src.pipeline.bacen_pipeline.upsert_rows", return_value=0) as up:
            mock_client = mock_client_cls.return_value
            mock_client.get_sgs_series = AsyncMock(side_effect=Exception("BCB unreachable"))
            ingestor = BacenIngestor()
            with pytest.raises(RuntimeError, match="SGS fetch failed: BCB unreachable"):
                await ingestor.ingest_sgs("2024-01-01")
            up.assert_not_called()


# ---------------------------------------------------------------------------
# BacenIngestor — ingest_ptax
# ---------------------------------------------------------------------------

class TestBacenIngestorPTAX:
    @pytest.mark.asyncio
    async def test_ingest_ptax_usd_maps_rates(self):
        from src.pipeline.bacen_pipeline import BacenIngestor

        mock_records = [
            {"date": "2024-01-31", "cotacaoCompra": 4.9765, "cotacaoVenda": 4.9770}
        ]
        upserted: List[Dict] = []

        def _fake_upsert(client, table, rows, **kw):
            upserted.extend(rows)
            return len(rows)

        with patch("src.pipeline.bacen_pipeline.BacenClient") as mock_client_cls, \
             patch("src.pipeline.bacen_pipeline.get_pg_client", return_value=MagicMock()), \
             patch("src.pipeline.bacen_pipeline.upsert_rows", side_effect=_fake_upsert), \
             patch("src.pipeline.bacen_pipeline.PTAX_CURRENCIES", ["USD"]):
            mock_client = mock_client_cls.return_value
            # USD now goes through CotacaoMoedaPeriodo like every other
            # currency: the dollar-specific helper formats dates as M/D/YYYY,
            # which Olinda answers with HTTP 200 and an empty result set.
            mock_client.get_ptax_moeda_periodo = AsyncMock(return_value=mock_records)
            ingestor = BacenIngestor()
            count = await ingestor.ingest_ptax("2024-01-01", "2024-01-31")

        assert count == 1
        row = upserted[0]
        assert row["currency"] == "USD"
        assert row["buy_rate"] == pytest.approx(4.9765)
        assert row["sell_rate"] == pytest.approx(4.9770)
