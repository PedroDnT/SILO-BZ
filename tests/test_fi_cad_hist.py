"""Offline tests for the legacy FI registry history ingest (cad_fi_hist.zip, #1287).

Fixture rows copy the real headers and shapes of the 2026-12-02 file.
"""

import io
import zipfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.fetchers.cvm_config import DatasetConfig
from src.parsers.field_maps import fi_cad_hist
from src.pipeline.ingest_fi import ingest_fi_cad_hist


def _capture(rows, attribute):
    captured = {"recs": []}

    def _fake_upsert(conn, table, recs, conflict_columns=None, **kw):
        captured["table"] = table
        captured["conflict"] = conflict_columns
        captured["recs"].extend(recs)
        return len(recs)

    # Upsert only: any delete path is a failure.
    with patch("src.pipeline.ingest_fi.replace_scoped_rows", side_effect=AssertionError("no delete")), \
            patch("src.pipeline.ingest_fi.upsert_rows", side_effect=_fake_upsert):
        n = ingest_fi_cad_hist(object(), rows, attribute)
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
    open_row, closed_row = cap["recs"]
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
    with patch("src.pipeline.ingest_fi.upsert_rows", side_effect=AssertionError("no write")):
        with pytest.raises(Exception):
            ingest_fi_cad_hist(object(), rows, "classe")


@pytest.mark.parametrize("missing,column", [("CLASSE", "value"), ("DT_FIM_CLASSE", "dt_fim"), ("DT_REG", "dt_reg")])
def test_a_missing_mapped_column_raises(missing, column):
    from src.parsers.mapping import FieldMapMismatch

    row = {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
           "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": ""}
    del row[missing]
    writes = []
    with patch("src.pipeline.ingest_fi.upsert_rows", side_effect=lambda *a, **k: writes.append(a)):
        with pytest.raises(FieldMapMismatch, match=rf"required column\(s\) \['{column}'\]"):
            ingest_fi_cad_hist(object(), [row], "classe")
    assert writes == []


@pytest.mark.parametrize("token", ["-", "NA", "N/A", "NULL"])
def test_nullish_fee_detail_is_kept_as_published(token):
    rows = [{"CNPJ_FUNDO": "00.017.024/0001-53", "DT_REG": "2005-03-31",
             "VL_TAXA_PERFM": "0.000000000000", "DS_TAXA_PERFM": token, "DT_INI_TAXA_PERFM": "2016-06-17"}]
    n, cap = _capture(rows, "taxa_perfm")
    assert n == 1 and cap["recs"][0]["detail"] == token
    assert "DS_TAXA_PERFM" not in cap["recs"][0]["raw"]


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
    assert len(cap["recs"]) == 1 and cap["recs"][0]["dt_fim"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("streamed", [False, True])
async def test_truncated_line_is_rejected_not_read_as_open(streamed):
    from src.fetchers.cvm_fetcher import RAGGED_ROW, CVMFetcher

    text = (
        "CNPJ_FUNDO;DT_REG;CLASSE;DT_INI_CLASSE;DT_FIM_CLASSE\n"
        "00.000.432/0001-00;2005-03-31;Multimercado;2005-03-31;2009-01-01\n"
        "00.000.432/0001-00;2005-03-31;Ações;2009-01-01\n"          # end-date field missing
        "00.017.024/0001-53;2005-03-31;Renda Fixa;2005-03-18;\n"    # blank end date: open
    )
    fetcher = CVMFetcher()
    if streamed:
        archive = io.BytesIO()
        member = DatasetConfig.FI_DATASETS["cad_hist_classe"]["csv_name_pattern"]
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(member, text.encode(fetcher.encoding))
        fetcher._download = AsyncMock(return_value=archive.getvalue())
        rows = await fetcher.fetch("fi", "cad_hist_classe")
    else:
        rows = fetcher._parse_csv(text, quote_none=True)
    assert rows[1][RAGGED_ROW] is True
    n, cap = _capture(rows, "classe")
    assert n == 2
    assert [r["value"] for r in cap["recs"]] == ["Multimercado", "Renda Fixa"]
    assert str(cap["recs"][0]["dt_fim"]) == "2009-01-01"
    assert cap["recs"][1]["dt_fim"] is None
    assert all(RAGGED_ROW not in r["raw"] for r in cap["recs"])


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


def test_a_damaged_cnpj_drops_only_its_row():
    rows = [
        {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
         "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": ""},
        {"CNPJ_FUNDO": "00.000.432/0001-0", "DT_REG": "2005-03-31",    # damaged
         "CLASSE": "Ações", "DT_INI_CLASSE": "2001-01-02", "DT_FIM_CLASSE": "2005-03-31"},
    ]
    n, cap = _capture(rows, "classe")
    assert n == 1
    assert [r["value"] for r in cap["recs"]] == ["Multimercado"]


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
    # _log_finish is mocked, so it records no failure; seed the one _audited re-raises.
    ingestor._failures = ["fi/cad_hist_sit"]
    with patch("src.pipeline.ingest_fi.upsert_rows", side_effect=lambda c, t, recs, **k: len(recs)):
        with pytest.raises(CVMSliceError):
            await ingestor.ingest_fi_cad_hist()
    started = [c.args[2] for c in ingestor._log_start.call_args_list]
    assert started == [f"cad_hist_{a}" for a in fi_cad_hist.MEMBERS]
    assert ingestor._fetch_all_pages.await_count == 11


@pytest.mark.parametrize("cut", ["2010-01-2", "2010-1-29", "2010-01-29 00:00"])
def test_a_cut_or_odd_date_drops_the_row(cut):
    base = {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
            "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": cut}
    n, cap = _capture([base, dict(base, DT_FIM_CLASSE="2010-01-29")], "classe")
    assert n == 1 and str(cap["recs"][0]["dt_fim"]) == "2010-01-29"


async def test_a_404_on_the_history_archive_is_an_error_not_a_skip():
    from src.pipeline.cvm_pipeline import CVMIngestor, _classify_finish

    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor._supabase = None
    ingestor._fetch_all_pages = AsyncMock(side_effect=RuntimeError("Data not found: 404"))
    ingestor._log_start = MagicMock()
    messages = []

    def _finish(run_id, rows, msg=None, **kw):
        messages.append(msg)
        return "ok"
    ingestor._log_finish = MagicMock(side_effect=_finish)
    ingestor._previous_ok_rows = MagicMock(return_value=None)
    await ingestor.ingest_fi_cad_hist()
    assert len(messages) == 11
    assert all(_classify_finish(m, None, 0)[0] == "error" for m in messages)


@pytest.mark.parametrize("spelled", ["dt_fim_classe", "DT_FIM_ CLASSE", " DT_FIM_CLASSE "])
def test_a_header_spelled_another_way_fails_the_slice(spelled):
    row = {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31",
           "CLASSE": "Multimercado", "DT_INI_CLASSE": "2005-03-31", spelled: "2010-01-2"}
    with patch("src.pipeline.ingest_fi.upsert_rows", side_effect=AssertionError("no write")):
        with pytest.raises(ValueError, match="DT_FIM_CLASSE"):
            ingest_fi_cad_hist(object(), [row], "classe")


def test_a_column_present_twice_in_two_spellings_fails_the_slice():
    row = {"CNPJ_FUNDO": "00.000.432/0001-00", "DT_REG": "2005-03-31", "CLASSE": "Multimercado",
           "DT_INI_CLASSE": "2005-03-31", "DT_FIM_CLASSE": "2010-01-29", "dt_fim_classe": "2010-01-2"}
    with patch("src.pipeline.ingest_fi.upsert_rows", side_effect=AssertionError("no write")):
        with pytest.raises(ValueError, match="twice"):
            ingest_fi_cad_hist(object(), [row], "classe")


@pytest.mark.parametrize("second", ["DT_FIM_CLASSE", " dt_fim_classe"])
def test_a_repeated_header_refuses_the_file(second):
    from src.fetchers.cvm_fetcher import CVMFetcher

    text = ("CNPJ_FUNDO;DT_REG;CLASSE;DT_INI_CLASSE;DT_FIM_CLASSE;" + second + "\n"
            "00.000.432/0001-00;2005-03-31;Multimercado;2005-03-31;2010-01-29;\n")
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    with pytest.raises(ValueError, match="repeats"):
        fetcher._parse_csv(text, quote_none=True)


def test_a_row_short_only_in_an_empty_header_column_is_ragged():
    # The header ends with an empty column name. A line that stops before that
    # field is truncated, so it must carry the ragged marker.
    from src.fetchers.cvm_fetcher import RAGGED_ROW, CVMFetcher
    text = (
        "CNPJ_FUNDO;DT_REG;CLASSE;\n"
        "00.000.432/0001-00;2005-03-31;Multimercado;\n"
        "00.000.432/0001-00;2005-03-31;Multimercado\n"
    )
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    rows = fetcher._parse_csv(text, quote_none=True)
    assert RAGGED_ROW not in rows[0]
    assert rows[1][RAGGED_ROW] is True
