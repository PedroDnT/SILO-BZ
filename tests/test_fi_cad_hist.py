"""Offline tests for the legacy FI registry history ingest (cad_fi_hist.zip, #1287).

Fixture rows copy the real headers and shapes of the 2026-12-02 file.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.fetchers.cvm_config import DatasetConfig
from src.parsers.field_maps import fi_cad_hist
from src.pipeline.ingest_fi import ingest_fi_cad_hist


def _capture(rows, attribute, **kwargs):
    captured = {"upserted": []}

    def _fake_upsert(conn, table, recs, conflict_columns=None, **kw):
        captured["upserted"].extend(recs)
        return len(recs)

    def _fake_replace(conn, table, recs, conflict_columns, **kw):
        captured["table"] = table
        captured["recs"] = recs
        captured["conflict"] = conflict_columns
        captured["kw"] = kw
        return len(recs)

    with patch("src.pipeline.ingest_fi.replace_scoped_rows", side_effect=_fake_replace), \
            patch("src.pipeline.ingest_fi.upsert_rows", side_effect=_fake_upsert):
        n = ingest_fi_cad_hist(object(), rows, attribute, **kwargs)
    return n, captured


def test_every_member_has_a_dataset_config():
    for attribute, (_, _, _, _) in fi_cad_hist.MEMBERS.items():
        cfg = DatasetConfig.FI_DATASETS[f"cad_hist_{attribute}"]
        assert cfg["url_pattern"].endswith("/FI/CAD/DADOS/cad_fi_hist.zip")
        assert cfg["is_zip"] is True
        assert cfg["csv_name_pattern"].startswith("cad_fi_hist_")


def test_classe_rows_keep_validity_dates_and_drop_bad_keys():
    rows = [
        {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
         "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": ""},
        {"CNPJ_FUNDO": "00.017.024/0001-53", "DT_REG": "2005-03-31",
         "CLASSE": "Renda Fixa", "DT_INI_CLASSE": "2005-03-18", "DT_FIM_CLASSE": "2010-01-04"},
        {"CNPJ_FUNDO": "00.017.024/0001-53", "DT_REG": "2005-03-31",  # no start: dropped
         "CLASSE": "Ações", "DT_INI_CLASSE": "", "DT_FIM_CLASSE": ""},
    ]
    n, cap = _capture(rows, "classe")
    assert n == 2
    assert cap["table"] == "cvm_fi_cad_hist"
    assert cap["conflict"] in (",".join(fi_cad_hist.CONFLICT), fi_cad_hist.CONFLICT)
    # full snapshot: each fund's rows of the attribute are replaced
    assert cap["kw"] == {"nulls_distinct": False, "scope_columns": ("cnpj", "attribute")}
    (open_row,) = cap["recs"]
    # 00.017.024 had a rejected row (no start), so its valid row is upserted only
    (closed_row,) = cap["upserted"]
    assert open_row["cnpj"] == "00000432000100"
    assert open_row["attribute"] == "classe"
    assert open_row["value"] == "Multimercado"
    assert str(open_row["dt_ini"]) == "2005-03-31"
    assert open_row["dt_fim"] is None
    assert str(closed_row["dt_fim"]) == "2010-01-04"


def test_gestor_keeps_cpf_or_cnpj_as_text_detail():
    rows = [
        {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31", "PF_PJ_GESTOR": "PF",
         "CPF_CNPJ_GESTOR": "123.456.789-09", "GESTOR": "FULANO DE TAL",
         "DT_INI_GESTOR": "2005-03-31", "DT_FIM_GESTOR": ""},
    ]
    n, cap = _capture(rows, "gestor")
    assert n == 1
    rec = cap["recs"][0]
    # a CPF is never padded into a CNPJ (integrity rule 4)
    assert rec["detail"] == "123.456.789-09"
    assert rec["value"] == "FULANO DE TAL"
    assert rec["raw"]["PF_PJ_GESTOR"] == "PF"


def test_fee_value_stays_as_published_text():
    rows = [
        {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
         "TAXA_ADM": "12000", "INF_TAXA_ADM": "0,05", "DT_INI_TAXA_ADM": "2007-08-03"},
    ]
    n, cap = _capture(rows, "taxa_adm")
    assert n == 1
    rec = cap["recs"][0]
    assert rec["value"] == "12000"      # junk as filed; the reader caps it
    assert rec["detail"] == "0,05"
    assert "dt_fim" not in rec or rec["dt_fim"] is None


def test_header_drift_raises():
    rows = [{"CNPJ": "00.000.432/0001-00", "INICIO": "2005-03-31"}]
    with patch("src.pipeline.ingest_fi.replace_scoped_rows", side_effect=AssertionError("no write")):
        with pytest.raises(Exception):
            ingest_fi_cad_hist(object(), rows, "classe")


@pytest.mark.parametrize("missing,column", [("CLASSE", "value"), ("DT_FIM_CLASSE", "dt_fim"), ("DT_REG", "dt_reg")])
def test_a_missing_mapped_column_raises(missing, column):
    from src.parsers.mapping import FieldMapMismatch

    row = {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
           "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": ""}
    del row[missing]
    writes = []
    with patch("src.pipeline.ingest_fi.replace_scoped_rows", side_effect=lambda *a, **k: writes.append(a)), \
            patch("src.pipeline.ingest_fi.upsert_rows", side_effect=lambda *a, **k: writes.append(a)):
        with pytest.raises(FieldMapMismatch, match=rf"required column\(s\) \['{column}'\]"):
            ingest_fi_cad_hist(object(), [row], "classe")
    assert writes == []


def test_dash_and_na_are_kept_as_published():
    rows = [{"CNPJ_FUNDO": "00.017.024/0001-53", "DT_REG": "2005-03-31",
             "VL_TAXA_PERFM": "0.000000000000", "DS_TAXA_PERFM": "-", "DT_INI_TAXA_PERFM": "2016-06-17"}]
    n, cap = _capture(rows, "taxa_perfm")
    assert n == 1 and cap["recs"][0]["detail"] == "-"


def test_malformed_dates_drop_the_row_instead_of_opening_it():
    base = {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
            "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": ""}
    rows = [
        dict(base),                                   # kept, open
        dict(base, DT_FIM_CLASSE="31/13/2010"),       # bad end date: dropped
        dict(base, DT_REG="not a date"),              # bad registration date: dropped
    ]
    n, cap = _capture(rows, "classe")
    assert n == 1
    # the fund had rejected rows: its kept row is upserted, never replaced, so a
    # stored interval the bad line stood for is not deleted
    assert "recs" not in cap
    assert len(cap["upserted"]) == 1 and cap["upserted"][0]["dt_fim"] is None


def test_clean_funds_are_replaced_and_funds_with_rejects_only_upserted():
    rows = [
        {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
         "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": ""},
        {"CNPJ_FUNDO": "00.017.024/0001-53", "DT_REG": "2005-03-31",
         "CLASSE": "Renda Fixa", "DT_INI_CLASSE": "2005-03-18", "DT_FIM_CLASSE": "2010-01-04"},
        {"CNPJ_FUNDO": "00.017.024/0001-53", "DT_REG": "2005-03-31",
         "CLASSE": "Ações", "DT_INI_CLASSE": "", "DT_FIM_CLASSE": ""},   # no start: rejected
    ]
    n, cap = _capture(rows, "classe")
    assert n == 2
    assert [r["cnpj"] for r in cap["recs"]] == ["00000432000100"]
    assert [r["cnpj"] for r in cap["upserted"]] == ["00017024000153"]


def test_truncated_line_is_rejected_not_read_as_open():
    from src.fetchers.cvm_fetcher import CVMFetcher

    text = (
        "CNPJ_FUNDO;DT_REG;CLASSE;DT_INI_CLASSE;DT_FIM_CLASSE\n"
        "00.000.432/0001-00;2005-03-31;Multimercado;2005-03-31;2009-01-01\n"
        "00.000.432/0001-00;2005-03-31;Ações;2009-01-01\n"          # end-date field missing
        "00.017.024/0001-53;2005-03-31;Renda Fixa;2005-03-18;\n"    # blank end date: open
    )
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    rows = fetcher._parse_csv(text, quote_none=True)
    n, cap = _capture(rows, "classe")
    assert n == 2
    assert [r["cnpj"] for r in cap["recs"]] == ["00017024000153"]
    assert cap["recs"][0]["dt_fim"] is None
    assert [r["value"] for r in cap["upserted"]] == ["Multimercado"]
    assert all("__ragged_row__" not in (r.get("raw") or {}) for r in cap["recs"] + cap["upserted"])


def test_migration_and_schema_define_the_table():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "src/store"
    mig = (root / "migrations/92_fi_cad_hist.sql").read_text()
    schema = (root / "schema.sql").read_text()
    for text in (mig, schema):
        assert "CREATE TABLE IF NOT EXISTS cvm_fi_cad_hist" in text
        assert "uq_fi_cad_hist UNIQUE NULLS NOT DISTINCT" in text


def test_literal_quotes_do_not_swallow_rows():
    """cad_fi_hist never quotes a field, but names hold literal '"'."""
    from src.fetchers.cvm_fetcher import CVMFetcher

    text = (
        "CNPJ_FUNDO;DT_REG;DENOM_SOCIAL;DT_INI_DENOM_SOCIAL;DT_FIM_DENOM_SOCIAL\n"
        '02.025.056/0001-26;2005-04-14;CREDIT SUISSE "S" FUNDO DE INVESTIMENTO EM AÇÕES;2005-03-31;2012-04-09\n'
        "02.284.483/0001-29;2005-03-18;OUTRO FUNDO;2005-03-11;\n"
        '03.230.512/0001-32;2005-03-23;FUNDO "PRÓPRIO;2005-01-27;2006-02-07\n'
        # A quote that opens a field: default quoting would read the next lines
        # into this field until it finds a closing quote.
        '04.000.000/0001-00;2005-03-23;"BANCO" FUNDO;2005-01-27;\n'
        "05.000.000/0001-00;2005-03-23;FUNDO SEGUINTE;2005-01-27;\n"
    )
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    rows = fetcher._parse_csv(text, quote_none=True)
    assert len(rows) == 5
    assert rows[3]["DENOM_SOCIAL"] == '"BANCO" FUNDO'
    assert rows[4]["CNPJ_FUNDO"] == "05.000.000/0001-00"
    assert rows[0]["DENOM_SOCIAL"] == 'CREDIT SUISSE "S" FUNDO DE INVESTIMENTO EM AÇÕES'
    assert rows[2]["DENOM_SOCIAL"] == 'FUNDO "PRÓPRIO'
    for attribute in fi_cad_hist.MEMBERS:
        assert DatasetConfig.FI_DATASETS[f"cad_hist_{attribute}"]["quote_none"] is True


def test_a_damaged_cnpj_turns_off_replacement_for_the_whole_file():
    rows = [
        {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
         "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": ""},
        {"CNPJ_FUNDO": "00.000.432/0001-0", "DT_REG": "2005-03-31",    # damaged
         "CLASSE": "Ações", "DT_INI_CLASSE": "2001-01-02", "DT_FIM_CLASSE": "2005-03-31"},
    ]
    n, cap = _capture(rows, "classe")
    assert n == 1
    assert "recs" not in cap                       # nothing replaced, nothing deleted
    assert [r["value"] for r in cap["upserted"]] == ["Multimercado"]


def test_an_empty_member_raises():
    with pytest.raises(ValueError, match="no rows"):
        ingest_fi_cad_hist(object(), [], "classe")


@pytest.mark.asyncio
async def test_each_member_is_one_audited_slice_and_a_failure_does_not_stop_the_rest():
    from unittest.mock import AsyncMock, MagicMock

    from src.pipeline.cvm_pipeline import CVMIngestor, CVMSliceError

    good = {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31"}

    def _rows(entity, doc_type, year, month):
        attribute = doc_type.removeprefix("cad_hist_")
        if attribute == "sit":
            raise RuntimeError("download failed")
        value, detail, ini, fim = fi_cad_hist.MEMBERS[attribute]
        row = dict(good, **{value: "X", ini: "2005-03-31"})
        if detail:
            row[detail] = "d"
        if fim:
            row[fim] = ""
        return [row]

    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor._supabase = None
    ingestor._fetch_all_pages = AsyncMock(side_effect=_rows)
    ingestor._log_start = MagicMock()
    ingestor._log_finish = MagicMock(side_effect=lambda run_id, rows, msg=None, **kw: "error" if msg else "ok")
    ingestor._previous_ok_rows = MagicMock(return_value=None)
    ingestor._largest_ok_rows = MagicMock(return_value=None)
    # _log_finish is mocked, so it records no failure; seed the one _audited re-raises.
    ingestor._failures = ["fi/cad_hist_sit"]
    with patch("src.pipeline.ingest_fi.replace_scoped_rows", side_effect=lambda c, t, recs, cc, **k: len(recs)):
        with pytest.raises(CVMSliceError):
            await ingestor.ingest_fi_cad_hist()
    started = [c.args[2] for c in ingestor._log_start.call_args_list]
    assert started == [f"cad_hist_{a}" for a in fi_cad_hist.MEMBERS]
    assert ingestor._fetch_all_pages.await_count == 11


def test_a_shrunk_member_is_upserted_and_deletes_nothing():
    rows = [{"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
             "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": ""}]
    n, cap = _capture(rows, "classe", allow_replace=False)
    assert n == 1
    assert "recs" not in cap
    assert [r["value"] for r in cap["upserted"]] == ["Multimercado"]


@pytest.mark.parametrize("previous, replaced", [(None, True), (1, True), (2, False)])
async def test_the_member_loop_refuses_to_replace_after_a_shrink(previous, replaced):
    from src.pipeline.cvm_pipeline import CVMIngestor

    row = {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
           "CLASSE": "X", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": ""}
    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor._supabase = None
    ingestor._fetch_all_pages = AsyncMock(return_value=[row])
    ingestor._log_start = MagicMock()
    ingestor._log_finish = MagicMock(return_value="ok")
    ingestor._previous_ok_rows = MagicMock(return_value=None)
    ingestor._largest_ok_rows = MagicMock(return_value=previous)
    with patch("src.pipeline.cvm_pipeline.ingest_fi_cad_hist", return_value=1) as ingest:
        await ingestor.ingest_fi_cad_hist()
    assert {c.kwargs["allow_replace"] for c in ingest.call_args_list} == {replaced}


def test_the_guard_reads_the_largest_ok_load_not_the_latest():
    from src.pipeline.cvm_pipeline import CVMIngestor

    cur = MagicMock()
    cur.fetchone.return_value = (1000,)
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor._supabase = conn
    assert ingestor._largest_ok_rows("fi", "cad_hist_classe") == 1000
    sql = cur.execute.call_args.args[0]
    assert "max(rows_upserted)" in sql and "status='ok'" in sql


def test_a_failed_guard_lookup_fails_the_slice_instead_of_replacing():
    from src.pipeline.cvm_pipeline import CVMIngestor

    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.execute.side_effect = RuntimeError("db down")
    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor._supabase = conn
    with pytest.raises(RuntimeError):
        ingestor._largest_ok_rows("fi", "cad_hist_classe")
