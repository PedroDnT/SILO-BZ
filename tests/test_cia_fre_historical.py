"""The 25 FRE historical members (#1512, group A).

Offline. The fixtures in tests/fixtures/cia_fre_historical are three real rows of
each member (2022 archive, 2016 for the two members that ended then), stored as
UTF-8 and parsed by the fetcher's own CSV reader. In auditor_responsavel the
names, CPFs and contact cells are made up. The broken keys, placeholders and
removed rows are test-only. The in-memory store extends the one of
test_cia_fre_governance to row keys of several columns.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.fetchers.cvm_config import dataset_config
from src.fetchers.cvm_fetcher import CVMFetcher
from src.parsers.field_maps.cia_fre_historical import DOC_KEY, MEMBERS, ORDINAL
from src.parsers.mapping import FieldMapMismatch
from src.parsers.streaming import RAGGED_ROW
from src.pipeline import ingest_fre_governance as gov
from src.pipeline import ingest_fre_historical as hist
from src.pipeline import ingest_fre_workforce as wf
from src.pipeline.cvm_pipeline import _ALL_TABLES, CVMIngestor, CVMSliceError
from src.pipeline.ingest_log import PartialIngestError
from tests.test_cia_fre_governance import _Store

FIXTURES = Path(__file__).parent / "fixtures" / "cia_fre_historical"
MIGRATION = Path("src/store/migrations/126_cvm_fre_historical.sql")
AUDITOR = "fre_auditor_responsavel"
POLICY = "fre_politica_negociacao"
PLAN = "fre_plano_recompra"
STAKE = "fre_participacao_sociedade_valorizacao_acao"
ASSET = "fre_ativo_intangivel"
NATURAL = [d for d, fm in MEMBERS.items() if fm.ROW_KEY != ORDINAL]
BY_ORDINAL = [d for d, fm in MEMBERS.items() if fm.ROW_KEY == ORDINAL]


def _year(doc_type):
    return min(MEMBERS[doc_type].LAST_YEAR, 2022)


def _text(doc_type):
    name = f"fre_cia_aberta_{doc_type[4:]}_{_year(doc_type)}.csv"
    return (FIXTURES / name).read_text(encoding="utf-8")


def _rows(doc_type, text=None):
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    ds = dataset_config.get_dataset_config("cia_aberta", doc_type)
    return fetcher._parse_csv(text or _text(doc_type), quote_none=ds["quote_none"],
                              flag_ragged=ds["flag_ragged"])


def _parse(doc_type, rows=None):
    return hist.parse_historical_member(
        MEMBERS[doc_type], _rows(doc_type) if rows is None else rows, doc_type)


class _KeyStore(_Store):
    def delete_replaced(self, cur, table, row_key, records):
        columns = DOC_KEY + tuple(row_key)
        self.calls.append(("delete", table, len(records)))
        t = self.tables.setdefault(table, {})
        docs = {tuple(r[c] for c in DOC_KEY) for r in records}
        keep = {tuple(r[c] for c in columns) for r in records}
        gone = [k for k, row in t.items() if tuple(row[c] for c in DOC_KEY) in docs
                and tuple(row[c] for c in columns) not in keep]
        for k in gone:
            del t[k]
        return len(gone)


@pytest.fixture
def store(monkeypatch):
    s = _KeyStore()
    monkeypatch.setattr(wf, "transaction", s.transaction)
    monkeypatch.setattr(wf, "execute_upsert", s.execute_upsert)
    monkeypatch.setattr(hist, "delete_replaced_rows", s.delete_replaced)
    monkeypatch.setattr(gov, "stored_fre_documents", s.stored_docs)
    return s


def _ingest(doc_type, rows=None, year=None, stats=None):
    return hist.ingest_fre_historical_member(
        object(), doc_type, _rows(doc_type) if rows is None else rows, year or _year(doc_type), stats)


def test_every_fre_member_of_the_archive_is_configured_once():
    assert len(MEMBERS) == 25
    assert not set(MEMBERS) & (set(gov.MEMBERS) | set(wf.MEMBERS))
    # 22 governance, 11 workforce, 25 here, and three with their own reader: 61.
    configured = [d for d in dataset_config.CIA_ABERTA_DATASETS if d.startswith("fre_")]
    assert len(configured) == len(set(configured)) == 61


@pytest.mark.parametrize("doc_type", MEMBERS)
def test_every_source_line_is_a_row_and_every_cell_is_stored(doc_type):
    fm = MEMBERS[doc_type]
    lines = _text(doc_type).strip("\n").split("\n")
    header = lines[0].split(";")
    parsed = _parse(doc_type)
    assert len(parsed.records) == len(lines) - 1 == 3
    assert [src[0] for src, _ in fm.FIELD_MAP.values()] + list(fm.unmapped) == header
    for line, record in zip(lines[1:], parsed.records):
        cells = dict(zip(header, line.split(";")))
        for head, kind in fm.specs():
            cell, value = cells[head].strip(), record[head.lower()]
            if kind == "num":
                assert value == (Decimal(cell) if cell else None)
            elif kind == "id":
                assert value == int(cell)
            elif kind in ("date", "datetime"):
                assert value == (date.fromisoformat(cell[:10]) if cell else None)
            elif kind != "cpf":
                assert value == (None if cell in ("", "N/A") else cell)


@pytest.mark.parametrize("doc_type", BY_ORDINAL)
def test_a_member_with_no_natural_key_keeps_repeated_lines(doc_type):
    rows = _rows(doc_type)
    parsed = _parse(doc_type, [rows[0], dict(rows[0]), rows[2]])
    assert [r["ordinal"] for r in parsed.records] == [1, 2, 1]


@pytest.mark.parametrize("doc_type", NATURAL)
def test_a_repeated_row_key_refuses_all_its_rows_and_fails_the_slice(store, doc_type):
    rows = _rows(doc_type)
    changed = dict(rows[0], Nome_Companhia="OUTRA")
    with pytest.raises(PartialIngestError, match=r"2 row\(s\) refused.*'repeated_row_key': 2") as exc:
        _ingest(doc_type, [rows[0], changed, *rows[1:]])
    stored = store.tables[MEMBERS[doc_type].TABLE].values()
    assert exc.value.rows == len(stored) == 2
    assert not {"OUTRA"} & {r["nome_companhia"] for r in stored}


@pytest.mark.parametrize("twin", [{"Data_Aprovacao": "x"}, {RAGGED_ROW: True}])
@pytest.mark.parametrize("twin_first", [True, False])
def test_a_twin_dropped_by_another_check_still_breaks_the_key(store, twin, twin_first):
    rows = _rows(POLICY)
    pair = [dict(rows[0], **twin), rows[0]]
    with pytest.raises(PartialIngestError, match="'repeated_row_key': 2"):
        _ingest(POLICY, (pair if twin_first else pair[::-1]) + rows[1:])
    stored = {r["id_politica"] for r in store.tables[MEMBERS[POLICY].TABLE].values()}
    assert stored == {int(r["ID_Politica"]) for r in rows[1:]}


@pytest.mark.parametrize("doc_type", [d for d in NATURAL if MEMBERS[d].ROW_KEY])
def test_an_empty_row_key_is_refused_and_fails_the_slice(store, doc_type):
    fm = MEMBERS[doc_type]
    rows = _rows(doc_type)
    header = fm.FIELD_MAP[fm.ROW_KEY[-1]][0][0]
    with pytest.raises(PartialIngestError, match=r"1 row\(s\) refused.*'empty_row_key': 1"):
        _ingest(doc_type, [rows[0], rows[1], dict(rows[2], **{header: ""})])
    assert len(store.tables[fm.TABLE]) == 2


def test_one_stake_may_have_several_year_ends():
    keys = [(r["id_sociedade"], r["data_encerramento"]) for r in _parse(STAKE).records]
    assert keys[0][0] == keys[1][0] and keys[0] != keys[1]


def test_only_a_midnight_time_is_read_as_a_date():
    rows = _rows(POLICY)
    assert _parse(POLICY).records[0]["data_aprovacao"] == date(2002, 7, 15)
    parsed = _parse(POLICY, [dict(rows[0], Data_Aprovacao="2002-07-15 10:30:00.000"), *rows[1:]])
    assert parsed.drops == {"invalid_data_aprovacao": 1} and len(parsed.records) == 2


def test_a_lone_quote_never_swallows_the_next_lines():
    lines = _text(ASSET).strip("\n").split("\n")
    cells = lines[1].split(";")
    cells[6] = '"Penalty'
    parsed = _parse(ASSET, _rows(ASSET, "\n".join([lines[0], ";".join(cells), *lines[2:]]) + "\n"))
    assert len(parsed.records) == 3 and parsed.records[0]["descricao_ativo"] == '"Penalty'


def test_the_auditor_cpf_is_stored_only_when_valid_and_contact_data_never():
    parsed = _parse(AUDITOR)
    assert [r["cpf_responsavel_tecnico"] for r in parsed.records] == ["52998224725", "11144477735", None]
    assert parsed.drops == {"cpf_responsavel_tecnico_invalid_cpf": 1}
    assert not {h.lower() for h in MEMBERS[AUDITOR].unmapped} & set(parsed.records[0])
    assert "pessoa@example.com" not in {v for r in parsed.records for v in r.values()}


@pytest.mark.parametrize("doc_type", [d for d, fm in MEMBERS.items() if fm.NUMBERS])
def test_a_placeholder_number_drops_the_row_and_counts_it(doc_type):
    fm = MEMBERS[doc_type]
    rows = _rows(doc_type)
    rows[0] = dict(rows[0], **{fm.FIELD_MAP[fm.NUMBERS[0]][0][0]: "-"})
    parsed = _parse(doc_type, rows)
    assert len(parsed.records) == 2
    assert parsed.drops[f"invalid_{fm.NUMBERS[0]}"] == 1 and len(parsed.partial_docs) == 1


@pytest.mark.parametrize("doc_type", MEMBERS)
def test_a_missing_column_or_a_wrong_year_writes_nothing(store, doc_type):
    column = MEMBERS[doc_type].FIELD_MAP[list(MEMBERS[doc_type].FIELD_MAP)[-1]][0][0]
    with pytest.raises(FieldMapMismatch):
        _ingest(doc_type, [{k: v for k, v in r.items() if k != column} for r in _rows(doc_type)])
    with pytest.raises(gov.WrongYearError):
        _ingest(doc_type, year=2012)
    assert not store.calls


def test_a_row_with_no_valid_document_key_refuses_the_file(store):
    rows = _rows(PLAN)
    with pytest.raises(gov.UnattributedRowError):
        _ingest(PLAN, [dict(rows[0], Versao="x"), *rows[1:]])
    assert not store.calls


@pytest.mark.parametrize("doc_type", MEMBERS)
def test_a_re_read_is_idempotent_and_drops_removed_rows(store, doc_type):
    fm = MEMBERS[doc_type]
    assert _ingest(doc_type) == 3
    first = dict(store.tables[fm.TABLE])
    stats = {"rows_deleted": 0}
    assert _ingest(doc_type, stats=stats) == 3
    assert store.tables[fm.TABLE] == first and stats["rows_deleted"] == 0
    if fm.ROW_KEY:  # the fixture's first document has two rows
        rows = _rows(doc_type)
        assert _ingest(doc_type, [rows[0], rows[2]], stats=stats) == 2
        assert stats["rows_deleted"] == 1


def test_a_stored_document_with_a_refused_row_is_left_as_stored(store):
    _ingest(PLAN)
    before = dict(store.tables[MEMBERS[PLAN].TABLE])
    rows = _rows(PLAN)
    with pytest.raises(PartialIngestError):
        _ingest(PLAN, [rows[0], dict(rows[0], Data_Fim_Recompra=""), *rows[1:]])
    assert store.tables[MEMBERS[PLAN].TABLE] == before


def test_the_delete_compares_the_whole_row_key_with_typed_arrays():
    cur = MagicMock(rowcount=2)
    fm = MEMBERS[STAKE]
    records = _parse(STAKE).records
    assert hist.delete_replaced_rows(cur, fm.TABLE, fm.ROW_KEY, records) == 2
    sql, params = cur.execute.call_args.args
    assert "%s::text[], %s::bigint[], %s::bigint[], %s::bigint[], %s::date[]" in sql
    assert "(t.cnpj_companhia, t.id_documento, t.versao, t.id_sociedade, t.data_encerramento) NOT IN" in sql
    assert sql.count("%s") == len(params) == 10
    # One row per document: the upsert replaces it, nothing to delete.
    cur.reset_mock()
    assert hist.delete_replaced_rows(cur, "t", (), records) == 0
    cur.execute.assert_not_called()


# ---------------------------------------------------------------------------
# Years, daily run and audit row
# ---------------------------------------------------------------------------

def _tasks(plan):
    tasks = plan()
    for task in tasks:
        task.operation.close()
    return [t.description for t in tasks]


def _ingestor():
    return CVMIngestor(service=object(), cia_fetcher=object(), client=MagicMock())


def test_each_member_has_a_slice_only_for_its_published_years(caplog):
    ing = _ingestor()
    with caplog.at_level(logging.INFO):
        assert _tasks(lambda: ing._cia_fre_historical_tasks([2009, 2024, 2025, 2026])) == []
    assert "25 of 25 are not in the 2024 archive" in caplog.text
    count = {y: len(_tasks(lambda: ing._cia_fre_historical_tasks([y]))) for y in (2010, 2016, 2017, 2022, 2023)}
    assert count == {2010: 25, 2016: 25, 2017: 23, 2022: 23, 2023: 20}
    names = _tasks(lambda: ing._cia_fre_historical_tasks([2010]))
    assert all(n.startswith("cia_aberta/fre_") for n in names)  # cia_fre_only takes them


@pytest.mark.parametrize("today", [date(2026, 12, 29), date(2027, 2, 1)])
def test_the_daily_run_has_no_slice_for_them(today):
    # February also reads the previous year.
    names = _tasks(lambda: _ingestor()._plan_daily_annual_tasks({"cia_aberta"}, today.year, today))
    assert any("fre_empregado_pcd" in n for n in names)
    assert not {n.split("/")[1].split()[0] for n in names} & set(MEMBERS)


@pytest.mark.parametrize("only,years", [("cia_fre_only", [2022, 2023]), ("cia_vlmo_only", [])])
async def test_the_fre_backfill_takes_them_and_the_vlmo_one_does_not(monkeypatch, only, years):
    ing, calls = _ingestor(), []

    def stub(name):
        async def run(*args):
            calls.append((name, *args))
            return 0
        return run

    for name in ("fre", "fre_ovm", "fre_governance", "fre_workforce", "fre_historical", "vlmo", "ipe",
                 "fca", "share_counts", "parecer"):
        monkeypatch.setattr(ing, f"ingest_cia_{name}", stub(name))
    await ing.backfill(start_year=2022, end_year=2026, entity_filter="cia_aberta", **{only: True})
    mine = [c[1:] for c in calls if c[0] == "fre_historical"]
    assert sorted(mine) == sorted((d, y) for d, fm in MEMBERS.items() for y in years if y <= fm.LAST_YEAR)


async def _audit(monkeypatch, fetched, loaded=None):
    ing = _ingestor()
    finish = MagicMock()
    monkeypatch.setattr(ing, "_log_start", MagicMock())
    monkeypatch.setattr(ing, "_write_finish", finish)
    monkeypatch.setattr(ing, "_previous_ok_rows", lambda *a: None)
    monkeypatch.setattr(ing, "_fetch_all_pages", fetched)
    try:
        return await ing.ingest_cia_fre_historical(PLAN, 2022), finish
    except CVMSliceError:
        return None, finish


async def test_one_audit_row_per_slice_ok_and_broken_key(store, monkeypatch):
    rows = _rows(PLAN)
    n, finish = await _audit(monkeypatch, AsyncMock(return_value=rows))
    assert n == 3 and finish.call_count == 1
    assert finish.call_args.args[1:3] == (3, "ok")
    store.tables.clear()
    n, finish = await _audit(monkeypatch, AsyncMock(return_value=[rows[0], dict(rows[0]), *rows[1:]]))
    assert n is None and finish.call_count == 1
    assert finish.call_args.args[1:3] == (2, "error")
    assert "break the key" in finish.call_args.args[3]


async def test_an_archive_without_the_member_is_an_audited_error(monkeypatch):
    fetcher = CVMFetcher.__new__(CVMFetcher)

    async def fetch(entity, doc_type, year, month):
        expected = dataset_config.get_dataset_config(entity, doc_type)["csv_name_pattern"].format(year=year)
        return fetcher._select_zip_member([f"fre_cia_aberta_{year}.csv"], expected)

    n, finish = await _audit(monkeypatch, fetch)
    assert n is None
    assert finish.call_args.args[2] == "error" and "not found in archive" in finish.call_args.args[3]


# ---------------------------------------------------------------------------
# Config and DDL
# ---------------------------------------------------------------------------

def test_config_names_the_member_of_the_yearly_zip():
    for doc_type, fm in MEMBERS.items():
        ds = dataset_config.get_dataset_config("cia_aberta", doc_type)
        assert ds["quote_none"] and ds["flag_ragged"]
        assert ds["csv_name_pattern"].format(year=2016) == f"fre_cia_aberta_{doc_type[4:]}_2016.csv"
        assert fm.TABLE in _ALL_TABLES


def test_migration_126_and_schema_agree_with_the_parsed_records():
    mig = MIGRATION.read_text(encoding="utf-8")
    schema = Path("src/store/schema.sql").read_text(encoding="utf-8")
    assert mig.split("BEGIN;\n", 1)[1].rsplit("COMMIT;", 1)[0].strip() in schema
    assert "GRANT " not in mig
    revoke = mig.split("REVOKE ALL ON", 1)[1].split("FROM PUBLIC;", 1)[0]
    clients = mig.split("ARRAY[", 1)[1].split("]", 1)[0]
    for doc_type, fm in MEMBERS.items():
        block = mig.split(f"CREATE TABLE IF NOT EXISTS {fm.TABLE} (", 1)[1].split("\n);", 1)[0]
        columns = set(re.findall(r"^    ([a-z]\w*)\s+[A-Z]", block, re.M))
        assert columns == set(_parse(doc_type).records[0]) | {"fetched_at"}
        assert f"CONSTRAINT uq_{fm.TABLE} UNIQUE ({', '.join(fm.CONFLICT)})" in block
        for column in fm.CONFLICT:
            assert re.search(rf"^    {column}\s+\w+\s+NOT NULL", block, re.M)
        assert f"ALTER TABLE {fm.TABLE} ENABLE ROW LEVEL SECURITY" in mig
        assert re.search(rf"\b{fm.TABLE}\b", revoke) and f"'{fm.TABLE}'" in clients
    assert re.search(r"cpf_responsavel_tecnico\s+TEXT", mig)
