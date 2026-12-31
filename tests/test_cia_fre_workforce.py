"""The eleven FRE workforce and management diversity members (#1512, group B).

Offline. The fixtures in tests/fixtures/cia_fre_workforce are three real rows
of each member of fre_cia_aberta_2026.zip (aggregate counts, no personal
data), stored as UTF-8, and parsed by the fetcher's own CSV reader. The
placeholders, negative counts and removed rows are test-only. The in-memory
store is the one of test_cia_fre_governance.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest

from src.fetchers.conditional import is_conditional_slice
from src.fetchers.cvm_config import dataset_config
from src.fetchers.cvm_fetcher import CVMFetcher
from src.parsers.mapping import FieldMapMismatch
from src.pipeline import ingest_fre_governance as gov
from src.pipeline import ingest_fre_workforce as wf
from src.pipeline.cvm_pipeline import _ALL_TABLES, CVMIngestor
from src.pipeline.ingest_log import PartialIngestError
from tests.test_cia_fre_governance import _Store

FIXTURES = Path(__file__).parent / "fixtures" / "cia_fre_workforce"
MIGRATION = Path("src/store/migrations/122_cvm_fre_workforce.sql")
BB = "00000000000191"
PCD_EMP = "fre_empregado_pcd"


def _text(doc_type):
    return (FIXTURES / f"fre_cia_aberta_{doc_type[4:]}_2026.csv").read_text(encoding="utf-8")


def _rows(doc_type):
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    ds = dataset_config.get_dataset_config("cia_aberta", doc_type)
    return fetcher._parse_csv(_text(doc_type), quote_none=ds["quote_none"],
                              flag_ragged=ds["flag_ragged"])


def _parse(doc_type, rows=None):
    return wf.parse_workforce_member(
        wf.MEMBERS[doc_type], _rows(doc_type) if rows is None else rows, doc_type)


@pytest.fixture
def store(monkeypatch):
    s = _Store()
    monkeypatch.setattr(wf, "transaction", s.transaction)
    monkeypatch.setattr(wf, "execute_upsert", s.execute_upsert)
    monkeypatch.setattr(gov, "delete_replaced_rows", s.delete_replaced)
    monkeypatch.setattr(gov, "stored_fre_documents", s.stored_docs)
    return s


def _ingest(doc_type, rows=None, year=2026, stats=None):
    return wf.ingest_fre_workforce_member(
        object(), doc_type, _rows(doc_type) if rows is None else rows, year, stats)


def test_there_are_eleven_members_and_none_is_a_governance_member():
    assert len(wf.MEMBERS) == 11
    assert not set(wf.MEMBERS) & set(gov.MEMBERS)


@pytest.mark.parametrize("doc_type", wf.MEMBERS)
def test_every_source_line_is_a_row_and_every_column_is_stored(doc_type):
    fm = wf.MEMBERS[doc_type]
    lines = _text(doc_type).strip().split("\n")
    header = lines[0].split(";")
    parsed = _parse(doc_type)
    assert not parsed.drops
    assert len(parsed.records) == len(lines) - 1 == 3
    assert [src[0] for src, _ in fm.FIELD_MAP.values()] == header
    assert set(parsed.records[0]) == set(gov.stored_columns(fm))
    for line, record in zip(lines[1:], parsed.records):
        cells = dict(zip(header, line.split(";")))
        for col in fm.NUMBERS:
            cell = cells[fm.FIELD_MAP[col][0][0]]
            assert record[col] == (Decimal(cell) if cell else None)
    assert parsed.records[0]["cnpj_companhia"] == BB
    assert [r["ordinal"] for r in parsed.records[:2]] == [1, 2]


def test_an_empty_count_stays_null():
    last = _parse(PCD_EMP).records[-1]
    assert (last["qt_pcd"], last["qt_nao_pcd"], last["qt_sem_resposta"]) == (None, None, None)


@pytest.mark.parametrize("token", ["-", "N/A", "1.234,5", "-1"])
@pytest.mark.parametrize("doc_type", wf.MEMBERS)
def test_a_placeholder_or_negative_count_drops_the_row(doc_type, token):
    fm = wf.MEMBERS[doc_type]
    col = fm.NUMBERS[0]
    rows = _rows(doc_type)
    rows[0] = dict(rows[0], **{fm.FIELD_MAP[col][0][0]: token})
    parsed = _parse(doc_type, rows)
    assert len(parsed.records) == 2
    assert sum(parsed.drops.values()) == 1 and len(parsed.partial_docs) == 1


@pytest.mark.parametrize("doc_type", wf.MEMBERS)
def test_a_missing_column_refuses_the_slice(store, doc_type):
    column = wf.MEMBERS[doc_type].FIELD_MAP[wf.MEMBERS[doc_type].NUMBERS[0]][0][0]
    rows = [{k: v for k, v in r.items() if k != column} for r in _rows(doc_type)]
    with pytest.raises(FieldMapMismatch):
        _ingest(doc_type, rows)
    assert not store.calls


@pytest.mark.parametrize("doc_type", wf.MEMBERS)
def test_a_wrong_year_file_writes_nothing(store, doc_type):
    with pytest.raises(gov.WrongYearError):
        _ingest(doc_type, year=2025)
    assert not store.calls


@pytest.mark.parametrize("doc_type", wf.MEMBERS)
def test_a_re_read_is_idempotent_and_drops_removed_rows(store, doc_type):
    table = wf.MEMBERS[doc_type].TABLE
    assert _ingest(doc_type) == 3
    first = dict(store.tables[table])
    assert _ingest(doc_type) == 3
    assert store.tables[table] == first
    stats = {"rows_deleted": 0}
    rows = _rows(doc_type)
    assert _ingest(doc_type, [rows[0], rows[2]], stats=stats) == 2
    assert stats["rows_deleted"] == 1


def test_a_stored_document_with_a_dropped_row_is_left_as_stored(store):
    _ingest(PCD_EMP)
    table = wf.MEMBERS[PCD_EMP].TABLE
    before = dict(store.tables[table])
    rows = _rows(PCD_EMP)
    rows[0], rows[1] = rows[1], dict(rows[0], Quantidade_PCD="-")
    stats = {"rows_deleted": 0}
    _ingest(PCD_EMP, rows, stats=stats)
    assert store.tables[table] == before
    assert stats["rows_deleted"] == 0


def test_a_stored_document_that_disappears_is_kept_and_fails_the_slice(store):
    _ingest(PCD_EMP)
    table = wf.MEMBERS[PCD_EMP].TABLE
    before = dict(store.tables[table])
    with pytest.raises(PartialIngestError, match="kept, not deleted"):
        _ingest(PCD_EMP, _rows(PCD_EMP)[:2])
    assert store.tables[table] == before


def test_config_names_the_member_of_the_yearly_zip():
    for doc_type, fm in wf.MEMBERS.items():
        ds = dataset_config.get_dataset_config("cia_aberta", doc_type)
        assert ds["quote_none"] and ds["flag_ragged"]
        name = ds["csv_name_pattern"].format(year=2026)
        assert name.lower() == f"fre_cia_aberta_{doc_type[4:]}_2026.csv"
        assert is_conditional_slice("cia_aberta", doc_type)
        assert fm.TABLE in _ALL_TABLES
    pcd = dataset_config.get_dataset_config("cia_aberta", PCD_EMP)["csv_name_pattern"]
    assert pcd == "fre_cia_aberta_empregado_PCD_{year}.csv"


def test_no_task_before_2023():
    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor.ingest_cia_fre_workforce = lambda doc_type, year: None
    assert ingestor._cia_fre_workforce_tasks([2010, 2022]) == []
    tasks = ingestor._cia_fre_workforce_tasks([2023])
    assert [t.description for t in tasks] == [f"cia_aberta/{m} 2023" for m in wf.MEMBERS]


def test_migration_122_and_schema_agree_with_the_parsed_records():
    mig = MIGRATION.read_text(encoding="utf-8")
    schema = Path("src/store/schema.sql").read_text(encoding="utf-8")
    assert mig.split("BEGIN;\n", 1)[1].rsplit("COMMIT;", 1)[0].strip() in schema
    assert "GRANT " not in mig
    revoke = mig.split("REVOKE ALL ON", 1)[1].split("FROM PUBLIC;", 1)[0]
    clients = mig.split("ARRAY[", 1)[1].split("]", 1)[0]
    for fm in wf.MEMBERS.values():
        block = mig.split(f"CREATE TABLE IF NOT EXISTS {fm.TABLE} (", 1)[1].split("\n);", 1)[0]
        columns = set(re.findall(r"^    ([a-z]\w*)\s+[A-Z]", block, re.M))
        assert columns == set(gov.stored_columns(fm)) | {"fetched_at"}
        assert f"CONSTRAINT uq_{fm.TABLE} UNIQUE ({', '.join(fm.CONFLICT)})" in block
        assert f"ALTER TABLE {fm.TABLE} ENABLE ROW LEVEL SECURITY" in mig
        assert re.search(rf"{fm.TABLE}\b", revoke) and f"'{fm.TABLE}'" in clients
