"""ITR / DFP parecer: auditor's report and statements (#1512, group C).

Offline. tests/fixtures/cia_parecer holds real rows of the DFP 2010, DFP 2021
and ITR 2011 parecer members (downloaded 2026-12-27), latin-1, with every text
cut to 90 characters and nothing else changed. They are read through the
fetcher's own dataset config. upsert, delete and the stored-documents read are
replaced by fakes.
"""

from __future__ import annotations

import contextlib
import io
import re
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.fetchers.conditional import is_conditional_slice
from src.fetchers.cvm_config import dataset_config
from src.fetchers.cvm_fetcher import CVMFetcher
from src.parsers.field_maps import cia_parecer as fm
from src.parsers.mapping import FieldMapMismatch
from src.parsers.streaming import RAGGED_ROW
from src.pipeline import ingest_parecer as ip
from src.pipeline.cvm_pipeline import CVMIngestor
from src.pipeline.ingest_log import PartialIngestError

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "cia_parecer"
BB = "00000000000191"
RAIA = "60605664000106"


async def _fetch(doc_type: str, year: int) -> list[dict]:
    member = f"{doc_type}_cia_aberta_parecer_{year}.csv"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{doc_type}_cia_aberta_{year}.csv", "A;B\n1;2\n")
        zf.writestr(member, (FIXTURES / member).read_bytes())
    fetcher = CVMFetcher()
    fetcher._download = AsyncMock(return_value=buf.getvalue())
    return await fetcher.fetch("cia_aberta", f"{doc_type}_parecer", year)


class _Cursor:
    def __init__(self, store):
        self.store = store
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        if sql == ip._STORED_DOCS_SQL:
            doc_type = params[0]
            self._out = {(k[0], k[2], k[3]) for k in self.store.rows if k[1] == doc_type}
            return
        assert sql == ip._DELETE_TAIL_SQL
        cnpjs, refs, versoes, lasts, doc_type = params
        last = dict(zip(zip(cnpjs, refs, versoes), lasts))
        gone = [k for k in self.store.rows
                if k[1] == doc_type and k[4] > last.get((k[0], k[2], k[3]), k[4])]
        for k in gone:
            del self.store.rows[k]
        self.rowcount = len(gone)

    def fetchall(self):
        return list(self._out)


class _Store:
    def __init__(self):
        self.rows: dict[tuple, dict] = {}

    def cursor(self):
        return _Cursor(self)

    @contextlib.contextmanager
    def transaction(self, conn):
        yield _Cursor(self)

    def execute_upsert(self, cur, table, records, conflict):
        assert table == "cia_parecer"
        for r in records:
            self.rows[tuple(r[c] for c in conflict.split(","))] = dict(r)
        return len(records)


@pytest.fixture()
def store(monkeypatch):
    s = _Store()
    monkeypatch.setattr(ip, "transaction", s.transaction)
    monkeypatch.setattr(ip, "execute_upsert", s.execute_upsert)
    return s


async def test_a_literal_quote_survives_the_read_and_the_dfp_header_maps(store):
    rows = await _fetch("dfp", 2010)
    assert ip.ingest_cia_parecer(store, rows, "dfp", 2010) == 3
    raia = store.rows[(RAIA, "dfp", date(2010, 12, 31), 4, 1)]
    assert raia["txt_parecer_decl"].startswith('"Em conformidade com o inciso VI')
    assert raia["tp_relat"] is None and raia["num_item"] == 1
    assert raia["tp_parecer_decl"] == "Declaração dos Diretores sobre as Demonstrações Financeiras"
    assert [k[4] for k in store.rows if k[0] == BB] == [1, 2]


async def test_the_itr_header_maps_tp_relat_esp(store):
    assert ip.ingest_cia_parecer(store, await _fetch("itr", 2011), "itr", 2011) == 3
    assert {r["tp_relat"] for r in store.rows.values()} == {None, "Sem Ressalva"}
    assert {r["dt_refer"] for r in store.rows.values()} == {date(2011, 3, 31), date(2011, 6, 30)}


async def test_texts_that_share_an_item_are_all_kept_and_a_reread_adds_nothing(store):
    rows = await _fetch("dfp", 2021)
    for _ in range(2):
        assert ip.ingest_cia_parecer(store, rows, "dfp", 2021) == 6
    assert len(store.rows) == 6
    assert sorted(k[4] for k in store.rows) == [1, 2, 3, 4, 5, 6]
    shared = {(r["tp_parecer_decl"], r["num_item"]) for r in store.rows.values()}
    assert len(shared) == 3


async def test_identical_opinions_keep_both_ordinals_after_reordering(store):
    rows = await _fetch("dfp", 2021)
    statements = [rows[0], dict(rows[0]), rows[-1]]
    for ordered in (statements, statements[::-1]):
        assert ip.ingest_cia_parecer(store, ordered, "dfp", 2021) == 3
        assert sorted(k[4] for k in store.rows) == [1, 2, 3]
        actual = [r["txt_parecer_decl"] for _, r in sorted(store.rows.items())]
        assert actual == [r["TXT_PARECER_DECL"] for r in ordered]
        assert len(set(actual)) == 2


async def test_a_shorter_reread_of_a_document_removes_its_tail(store):
    rows = await _fetch("dfp", 2021)
    ip.ingest_cia_parecer(store, rows, "dfp", 2021)
    stats: dict = {}
    assert ip.ingest_cia_parecer(store, rows[:4], "dfp", 2021, stats) == 4
    assert len(store.rows) == 4 and stats["rows_deleted"] == 2


@pytest.mark.parametrize("change", [{"NUM_ITEM_PARECER_DECL": "-"}, {RAGGED_ROW: True}])
async def test_a_dropped_row_is_counted_and_a_stored_document_is_kept(store, change, caplog):
    rows = await _fetch("dfp", 2021)
    bad = [dict(r) for r in rows]
    bad[0].update(change)
    # Nothing stored yet: the other rows are written and keep their positions.
    assert ip.ingest_cia_parecer(store, bad, "dfp", 2021) == 5
    assert sorted(k[4] for k in store.rows) == [2, 3, 4, 5, 6]
    assert "5 of 6 source rows kept" in caplog.text
    # Stored: the document is left as it is.
    before = dict(store.rows)
    assert ip.ingest_cia_parecer(store, bad[:3], "dfp", 2021) == 0
    assert store.rows == before


@pytest.mark.parametrize("column, value", [
    ("CNPJ_CIA", "123"), ("DT_REFER", "31/12/2021"), ("VERSAO", "0"), ("VERSAO", None),
])
async def test_a_bad_document_key_refuses_the_whole_read(store, column, value):
    rows = [dict(r) for r in await _fetch("dfp", 2021)]
    rows[0][column] = value
    with pytest.raises(ip.UnattributedRowError):
        ip.ingest_cia_parecer(store, rows, "dfp", 2021)
    assert not store.rows


async def test_a_wrong_year_file_is_refused(store):
    with pytest.raises(ip.WrongYearError):
        ip.ingest_cia_parecer(store, await _fetch("dfp", 2021), "dfp", 2022)
    assert not store.rows


async def test_a_read_with_no_valid_row_is_an_error(store):
    rows = [dict(r, NUM_ITEM_PARECER_DECL="N/A") for r in await _fetch("dfp", 2021)]
    with pytest.raises(PartialIngestError):
        ip.ingest_cia_parecer(store, rows, "dfp", 2021)


@pytest.mark.parametrize("column", ["TXT_PARECER_DECL", "TP_RELAT_AUD", "NUM_ITEM_PARECER_DECL"])
async def test_every_mapped_column_is_required(store, column):
    rows = [{k: v for k, v in r.items() if k != column} for r in await _fetch("dfp", 2021)]
    with pytest.raises(FieldMapMismatch):
        ip.ingest_cia_parecer(store, rows, "dfp", 2021)
    assert not store.rows


async def test_one_audited_slice_per_doc_type():
    ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=object())
    seen = []

    async def audited(entity, doc_type, year, month, work, *, stats=None):
        seen.append((entity, doc_type, year, stats))
        return 0

    ingestor._audited = audited
    await ingestor.ingest_cia_parecer("itr", 2025)
    assert seen == [("cia_aberta", "itr_parecer", 2025, {"rows_deleted": 0})]


def test_the_datasets_are_configured_conditional_and_planned_from_their_first_year():
    for doc in ("itr", "dfp"):
        ds = dataset_config.get_dataset_config("cia_aberta", f"{doc}_parecer")
        assert ds["csv_name_pattern"] == f"{doc}_cia_aberta_parecer_{{year}}.csv"
        assert f"/DOC/{doc.upper()}/DADOS/{doc}_cia_aberta_" in ds["url_pattern"]
        assert ds["quote_none"] is True
        assert is_conditional_slice("cia_aberta", f"{doc}_parecer")
    ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=object())
    tasks = ingestor._cia_parecer_tasks([2009, 2010, 2011])
    try:
        assert {t.description for t in tasks} == {
            "cia_aberta/dfp_parecer 2010", "cia_aberta/dfp_parecer 2011",
            "cia_aberta/itr_parecer 2011",
        }
    finally:
        for t in tasks:
            t.operation.close()


def test_schema_and_migration_agree_and_grant_no_client():
    mig = (ROOT / "src/store/migrations/115_cia_parecer.sql").read_text(encoding="utf-8")
    schema = (ROOT / "src/store/schema.sql").read_text(encoding="utf-8")
    body = mig[mig.index("CREATE TABLE"):mig.index("COMMIT;")]
    assert body in schema
    assert "ALTER TABLE cia_parecer ENABLE ROW LEVEL SECURITY;" in body
    assert not re.search(r"\bGRANT\s+SELECT", body)
    unique = re.search(r"CONSTRAINT uq_cia_parecer UNIQUE \(([^)]*)\)", body).group(1)
    assert tuple(c.strip() for c in unique.split(",")) == fm.CONFLICT
