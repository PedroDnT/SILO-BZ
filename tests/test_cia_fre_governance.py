"""CVM FRE governance members (#1458, F4).

The #1471 members are in test_cia_fre_governance_more, the #1472 ones in
test_cia_fre_capital_holdings, the #1473 ones in test_cia_fre_auditors.

Offline: the fixtures in tests/fixtures/cia_fre_governance are trimmed from
fre_cia_aberta_2025.zip (headers identical in every archive 2010 to 2026,
checked 2026-12-18), stored as UTF-8, and parsed by the fetcher's own CSV
reader and the pipeline's own parse path. No network, no database: the
writes go to an in-memory store with the same key semantics as ON CONFLICT
DO UPDATE and the document-scoped delete.

Rows copied from the source: GP Investments (07.857.850/0001-50, document
151564 v2) in all four members, Azevedo & Travassos (52.017.473/0001-03,
document 156922 v9) shareholders, and two Motiva (02.846.056/0001-97)
transactions, the second of which has 19 fields for a 22-column header, as
filed. Long free-text cells are cut to 100 characters. Not source data: every
CPF and birth date is replaced by a made-up value (123.456.789-09 and the
like, 1950-01-01), and the cases each test builds from these rows (other
versions, placeholders, removed rows) are test-only.
"""

from __future__ import annotations

import contextlib
import copy
import io
import re
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.fetchers.cvm_config import dataset_config
from src.fetchers.cvm_fetcher import CVMFetcher
from src.parsers.mapping import FieldMapMismatch
from src.parsers.streaming import RAGGED_ROW
from src.pipeline import ingest_fre_governance as gov
from src.pipeline.ingest_log import PartialIngestError

FIXTURES = Path(__file__).parent / "fixtures" / "cia_fre_governance"
GP = "07857850000150"
AT = "52017473000103"
MOTIVA = "02846056000197"
POS, REM, TPR, ADM = F4_MEMBERS = tuple(gov.MEMBERS)[:4]


def _rows(doc_type: str, *, use_config: bool = True):
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    text = (FIXTURES / f"fre_cia_aberta_{doc_type[4:]}_2025.csv").read_text(encoding="utf-8")
    ds = dataset_config.get_dataset_config("cia_aberta", doc_type) if use_config else {}
    return fetcher._parse_csv(text, quote_none=ds.get("quote_none", False),
                              flag_ragged=ds.get("flag_ragged", False))


def _table(doc_type: str) -> str:
    return gov.MEMBERS[doc_type].TABLE


class _Store:
    """Rows by conflict key, written the way the database would write them."""

    def __init__(self):
        self.tables: dict[str, dict[tuple, dict]] = {}
        self.calls: list[tuple] = []

    @contextlib.contextmanager
    def transaction(self, conn):
        snapshot = copy.deepcopy(self.tables)
        self.calls.append(("begin",))
        try:
            yield "cur"
        except BaseException:
            self.tables = snapshot
            self.calls.append(("rollback",))
            raise
        self.calls.append(("commit",))

    def execute_upsert(self, cur, table, records, conflict_columns):
        assert cur == "cur", "the upsert must run on the transaction's cursor"
        keys = conflict_columns.split(",")
        self.calls.append(("upsert", table, len(records)))
        t = self.tables.setdefault(table, {})
        for r in records:
            t[tuple(r[k] for k in keys)] = dict(r)
        return len(records)

    def delete_replaced(self, cur, table, row_key, records):
        assert cur == "cur", "the delete must run on the transaction's cursor"
        self.calls.append(("delete", table, len(records)))
        t = self.tables.setdefault(table, {})
        docs = {tuple(r[c] for c in gov.DOC_KEY) for r in records}
        keep = {tuple(r[c] for c in gov.DOC_KEY) + (r[row_key],) for r in records}
        gone = [k for k, row in t.items()
                if tuple(row[c] for c in gov.DOC_KEY) in docs
                and tuple(row[c] for c in gov.DOC_KEY) + (row[row_key],) not in keep]
        for k in gone:
            del t[k]
        return len(gone)

    def stored_docs(self, conn, table, years):
        t = self.tables.get(table, {})
        return sorted({tuple(r[c] for c in gov.DOC_KEY) + (r["data_referencia"],) for r in t.values()
                       if r["data_referencia"].year in years})

    def rows(self, doc_type, cnpj=None):
        t = self.tables.get(_table(doc_type), {})
        return [r for r in t.values() if cnpj is None or r["cnpj_companhia"] == cnpj]


@pytest.fixture
def store(monkeypatch):
    s = _Store()
    monkeypatch.setattr(gov, "transaction", s.transaction)
    monkeypatch.setattr(gov, "execute_upsert", s.execute_upsert)
    monkeypatch.setattr(gov, "delete_replaced_rows", s.delete_replaced)
    monkeypatch.setattr(gov, "stored_fre_documents", s.stored_docs)
    return s


def _ingest(doc_type, rows=None, year=2025, stats=None):
    return gov.ingest_fre_member(object(), doc_type, _rows(doc_type) if rows is None else rows,
                                 year, stats)


# ---------------------------------------------------------------------------
# AC1: natural keys and typed values
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type", list(gov.MEMBERS))
def test_field_maps_match_the_live_headers(doc_type):
    fm = gov.MEMBERS[doc_type]
    header = list(_rows(doc_type)[0].keys())
    mapped = [src for srcs, _t in fm.FIELD_MAP.values() for src in srcs]
    assert set(mapped) <= set(header)
    assert set(header) - set(mapped) == set(getattr(fm, "EXCLUDED", ()))


def test_shareholders_key_on_id_acionista_with_typed_values():
    parsed = gov.parse_fre_member(gov.MEMBERS[POS], _rows(POS), POS)
    assert len(parsed.records) == 19
    assert parsed.kept_docs == {(GP, 151564, 2), (AT, 156922, 9)}
    by_id = {r["id_acionista"]: r for r in parsed.records}
    r = by_id[7781034]
    assert (r["cnpj_companhia"], r["id_documento"], r["versao"]) == (GP, 151564, 2)
    assert r["data_referencia"] == date(2025, 12, 31)
    assert r["acionista"] == "ANTONIO CARLOS AUGUSTO RIBEIRO BONCHRISTIANO"
    assert r["id_acionista_relacionado"] == 7781033
    assert r["qt_total_acoes"] == Decimal("1631201")
    assert r["pct_total_acoes"] == Decimal("46.678000")
    assert r["data_ultima_alteracao"] == date(2018, 5, 18)
    assert r["acionista_controlador"] == "S"
    assert by_id[8010159]["cnpj_acionista"] == "52248898000115"
    assert by_id[8010160]["cnpj_acionista_relacionado"] == "52248898000115"


def test_pay_rows_carry_their_ordinal_and_numbers():
    parsed = gov.parse_fre_member(gov.MEMBERS[REM], _rows(REM), REM)
    assert [r["ordinal"] for r in parsed.records] == [1, 2, 3, 4, 5, 6]
    first = parsed.records[0]
    assert (first["cnpj_companhia"], first["id_documento"], first["versao"]) == (GP, 151564, 2)
    assert first["orgao_administracao"] == "Conselho de Administração"
    assert first["data_inicio_exercicio_social"] == date(2022, 1, 1)
    assert first["data_fim_exercicio_social"] == date(2022, 12, 31)
    assert first["numero_membros"] == Decimal("5.00")
    assert first["total_remuneracao_orgao"] == Decimal("17436822.00")
    assert first["baseada_acoes"] == Decimal("3275269.00")
    # "N/A" in a text cell is a placeholder, NULL like an empty cell.
    assert parsed.records[2]["descricao_outros_fixos"] is None


def test_transactions_keep_free_text_amounts_as_filed():
    parsed = gov.parse_fre_member(gov.MEMBERS[TPR], _rows(TPR), TPR)
    gp = [r for r in parsed.records if r["cnpj_companhia"] == GP]
    assert [r["ordinal"] for r in gp] == [1, 2, 3]
    assert gp[0]["montante_envolvido"] == Decimal("1522099.15")
    assert gp[0]["saldo_existente"] == "2.019.069,38"
    assert gp[0]["taxa_juros"] == "SOFR 6 meses + 2% a.a."
    assert gp[0]["data_transacao"] == date(2009, 1, 20)
    assert gp[0]["posicao_contratual_emissor"] == "Credor"


def test_directors_parse_with_cpf_and_without_birth_date():
    parsed = gov.parse_fre_member(gov.MEMBERS[ADM], _rows(ADM), ADM)
    assert [r["ordinal"] for r in parsed.records] == [1, 2, 3, 4, 5]
    r = parsed.records[0]
    assert r["cpf"] == "98765432100"  # made-up value with valid check digits
    assert r["nome"] == "FERSEN LAMAS LAMBRANHO"
    assert r["cargo_eletivo_ocupado"] == "22 - Conselho de Administração (Efetivo)"
    assert r["data_eleicao"] == date(2025, 8, 11)
    assert r["data_inicio_primeiro_mandato"] == date(2006, 5, 8)
    assert r["numero_mandatos_consecutivos"] is None
    assert not any("nascimento" in k for k in r)


@pytest.mark.parametrize("doc_type", list(gov.MEMBERS))
def test_records_carry_exactly_the_table_columns(doc_type):
    fm = gov.MEMBERS[doc_type]
    parsed = gov.parse_fre_member(fm, _rows(doc_type), doc_type)
    for r in parsed.records:
        assert set(r) == set(gov.stored_columns(fm))


# ---------------------------------------------------------------------------
# Literal quotes and genuinely short rows (#1486)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type", [REM, TPR, ADM])
async def test_lone_quote_keeps_the_next_row_and_its_ordinal(doc_type, monkeypatch, store):
    name = f"fre_cia_aberta_{doc_type[4:]}_2025.csv"
    header, *lines = (FIXTURES / name).read_text(encoding="utf-8").splitlines()
    # Two distinct rows of the same filing. Only the first text cell changes.
    first, second = [line for line in lines if ";151564;" in line][:2]
    fields = first.split(";")
    fields[header.split(";").index("Nome_Companhia")] = '"Companhia teste'
    text = "\r\n".join([header, ";".join(fields), second, ""])
    fetcher = CVMFetcher()
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(name, text.encode(fetcher.encoding))
    monkeypatch.setattr(fetcher, "_download", AsyncMock(return_value=archive.getvalue()))

    rows = await fetcher.fetch("cia_aberta", doc_type, 2025)
    assert len(rows) == 2
    assert not any(row.get(RAGGED_ROW) for row in rows)
    assert _ingest(doc_type, rows) == 2
    stored = store.rows(doc_type, GP)
    assert [(r["id_documento"], r["versao"], r["ordinal"]) for r in stored] == [
        (151564, 2, 1), (151564, 2, 2),
    ]
    assert stored[0]["nome_companhia"] == '"Companhia teste'
    assert stored[1]["nome_companhia"] == "GP INVESTMENTS, LTD."
    assert _ingest(doc_type, rows) == 2
    assert store.rows(doc_type, GP) == stored


def test_shareholder_quoting_is_unchanged():
    assert not dataset_config.get_dataset_config("cia_aberta", POS).get("quote_none", False)


def test_without_the_flag_a_short_row_looks_whole_and_shifted():
    rows = _rows(TPR, use_config=False)
    short = [r for r in rows if r["Rescisao"] == "Devedor"]
    assert len(short) == 1 and RAGGED_ROW not in short[0]
    assert short[0]["Taxa_Juros"] is None


def test_the_flagged_short_row_is_dropped_and_counted():
    rows = _rows(TPR)
    assert sum(1 for r in rows if r.get(RAGGED_ROW)) == 1
    parsed = gov.parse_fre_member(gov.MEMBERS[TPR], rows, TPR)
    assert parsed.drops["ragged_row"] == 1
    assert (MOTIVA, 156858, 16) in parsed.partial_docs
    motiva = [r for r in parsed.records if r["cnpj_companhia"] == MOTIVA]
    assert [r["ordinal"] for r in motiva] == [1]
    assert not any(r.get("rescisao") == "Devedor" for r in parsed.records)


def test_the_flag_is_off_by_default_for_every_other_dataset():
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    rows = fetcher._parse_csv("A;B;C\n1;2\n")
    assert rows == [{"A": "1", "B": "2", "C": None}]
    flagged = fetcher._parse_csv("A;B;C\n1;2\n", flag_ragged=True)
    assert flagged[0][RAGGED_ROW] is True


# ---------------------------------------------------------------------------
# Configuration and member selection
# ---------------------------------------------------------------------------

def test_every_member_is_configured():
    for doc_type in gov.MEMBERS:
        ds = dataset_config.get_dataset_config("cia_aberta", doc_type)
        assert ds["url_pattern"].endswith("/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip")
        # The filing index is the one member with no suffix (#1473).
        suffix = "" if doc_type == "fre_documento" else f"_{doc_type[4:]}"
        assert ds["csv_name_pattern"] == f"fre_cia_aberta{suffix}_{{year}}.csv"
        assert ds["is_zip"] is True and ds["flag_ragged"] is True


def test_the_daily_run_asks_before_downloading_an_unchanged_zip():
    from src.fetchers.conditional import is_conditional_slice

    for doc_type in gov.MEMBERS:
        assert is_conditional_slice("cia_aberta", doc_type)


def test_member_selection_is_exact():
    fetcher = CVMFetcher.__new__(CVMFetcher)
    members = [
        "fre_cia_aberta_posicao_acionaria_2025.csv",
        "fre_cia_aberta_posicao_acionaria_classe_acao_2025.csv",
        "fre_cia_aberta_remuneracao_total_orgao_2025.csv",
        "fre_cia_aberta_remuneracao_maxima_minima_media_2025.csv",
    ]
    assert fetcher._select_zip_member(members, "fre_cia_aberta_posicao_acionaria_2025.csv") == members[0]
    assert fetcher._select_zip_member(members, "fre_cia_aberta_remuneracao_total_orgao_2025.csv") == members[2]


# ---------------------------------------------------------------------------
# AC3: idempotent re-ingest; a fully valid document is replaced whole
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type", list(gov.MEMBERS))
def test_reingesting_a_year_is_idempotent(store, doc_type):
    stats = {"rows_deleted": 0}
    first = _ingest(doc_type, stats=stats)
    once = copy.deepcopy(store.tables)
    second = _ingest(doc_type, stats=stats)
    assert first > 0
    # The transactions fixture holds Motiva's document with a ragged row: on
    # the second read it is stored, so it is left as stored, not rewritten.
    assert second == first - (1 if doc_type == TPR else 0)
    assert store.tables == once
    assert stats["rows_deleted"] == 0


def test_a_shrunk_document_keeps_no_stale_ordinal(store):
    _ingest(REM)
    rows = _rows(REM)[:-1]
    stats = {"rows_deleted": 0}
    assert _ingest(REM, rows, stats=stats) == 5
    assert sorted(r["ordinal"] for r in store.rows(REM, GP)) == [1, 2, 3, 4, 5]
    assert stats["rows_deleted"] == 1


def test_a_shareholder_the_document_no_longer_lists_is_removed(store):
    _ingest(POS)
    rows = [r for r in _rows(POS) if r["ID_Acionista"] != "7781043"]
    stats = {"rows_deleted": 0}
    _ingest(POS, rows, stats=stats)
    assert 7781043 not in {r["id_acionista"] for r in store.rows(POS)}
    assert stats["rows_deleted"] == 1


def test_upsert_and_delete_share_one_transaction(store):
    _ingest(POS)
    names = [c[0] for c in store.calls]
    assert names[0] == "begin" and names[-1] == "commit"
    assert names.index("delete") < names.index("upsert")


def test_a_failed_upsert_rolls_the_delete_back(store, monkeypatch):
    _ingest(REM)
    before = copy.deepcopy(store.tables)

    def boom(cur, table, records, conflict):
        raise RuntimeError("upsert failed")

    monkeypatch.setattr(gov, "execute_upsert", boom)
    with pytest.raises(RuntimeError, match="upsert failed"):
        _ingest(REM, _rows(REM)[:-1])
    assert store.tables == before
    assert store.calls[-1] == ("rollback",)


def test_delete_sql_is_scoped_to_the_documents_passed():
    class Cur:
        rowcount = 3

        def execute(self, sql, params):
            self.sql, self.params = sql, params

    cur = Cur()
    recs = [{"cnpj_companhia": GP, "id_documento": 151564, "versao": 2, "ordinal": 1}]
    assert gov.delete_replaced_rows(cur, "cvm_fre_administrador", "ordinal", recs) == 3
    assert "DELETE FROM cvm_fre_administrador" in cur.sql
    assert "k.r = t.ordinal" in cur.sql and "NOT EXISTS" in cur.sql
    assert cur.params == ([GP], [151564], [2], [GP], [151564], [2], [1])
    assert gov.delete_replaced_rows(cur, "t", "ordinal", []) == 0


def test_stored_documents_lookup_is_bounded_by_year():
    seen = []

    class Cur:
        def execute(self, sql, params):
            seen.append((sql, params))

        def fetchall(self):
            return [(GP, 151564, 2, date(2025, 12, 31))]

    class Conn:
        @contextlib.contextmanager
        def cursor(self):
            yield Cur()

    out = gov.stored_fre_documents(Conn(), "cvm_fre_posicao_acionaria", {2025})
    assert out == [(GP, 151564, 2, date(2025, 12, 31))]
    sql, params = seen[0]
    assert "t.versao, t.data_referencia" in sql
    assert "FROM cvm_fre_posicao_acionaria" in sql and "make_date(%s + 1, 1, 1)" in sql
    assert params == (2025, 2025)


# ---------------------------------------------------------------------------
# Header drift, placeholders, empty cells
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type", list(gov.MEMBERS))
def test_every_mapped_column_is_required(store, doc_type):
    fm = gov.MEMBERS[doc_type]
    for column in [srcs[0] for srcs, _t in fm.FIELD_MAP.values()]:
        rows = [{k: v for k, v in r.items() if k != column} for r in _rows(doc_type)]
        with pytest.raises(FieldMapMismatch):
            _ingest(doc_type, rows)
    assert store.tables == {}


def test_a_renamed_column_fails_and_stored_rows_stay(store):
    _ingest(REM)
    before = copy.deepcopy(store.tables)
    rows = [{("Salario_Base" if k == "Salario" else k): v for k, v in r.items()} for r in _rows(REM)]
    with pytest.raises(FieldMapMismatch, match="salario"):
        _ingest(REM, rows)
    assert store.tables == before


def test_a_present_empty_column_stays_null():
    rows = [dict(r, Salario=None, Data_Fim_Exercicio_Social=None) for r in _rows(REM)]
    parsed = gov.parse_fre_member(gov.MEMBERS[REM], rows, REM)
    assert len(parsed.records) == 6 and not parsed.drops
    assert all(r["salario"] is None and r["data_fim_exercicio_social"] is None for r in parsed.records)


_PLACEHOLDERS = ("-", "N/A", "NA", "NULL", "NÃO INFORMADO", "1.234,5", "2025-02-30", "31/12/2025")


@pytest.mark.parametrize("token", _PLACEHOLDERS)
@pytest.mark.parametrize("doc_type, column, reason", [
    (REM, "Salario", "invalid_salario"),
    (REM, "Numero_Membros", "invalid_numero_membros"),
    (REM, "Data_Inicio_Exercicio_Social", "invalid_data_inicio_exercicio_social"),
    (POS, "Quantidade_Total_Acoes_Circulacao", "invalid_qt_total_acoes"),
    (POS, "Data_Ultima_Alteracao", "invalid_data_ultima_alteracao"),
    (POS, "ID_Acionista_Relacionado", "invalid_id_acionista_relacionado"),
    (TPR, "Montante_Envolvido", "invalid_montante_envolvido"),
    (TPR, "Data_Transacao", "invalid_data_transacao"),
    (ADM, "Data_Eleicao", "invalid_data_eleicao"),
    (ADM, "Percentual_Participacao_Reunioes", "invalid_pct_participacao_reunioes"),
])
def test_a_placeholder_in_a_number_or_date_is_dropped_and_counted(doc_type, column, reason, token):
    rows = _rows(doc_type)
    target = next(i for i, r in enumerate(rows) if r["CNPJ_Companhia"] == "07.857.850/0001-50")
    rows[target] = dict(rows[target], **{column: token})
    parsed = gov.parse_fre_member(gov.MEMBERS[doc_type], rows, doc_type)
    assert parsed.drops[reason] == 1
    assert len(parsed.records) == len(gov.parse_fre_member(gov.MEMBERS[doc_type], _rows(doc_type), doc_type).records) - 1


@pytest.mark.parametrize("column, token, reason", [
    ("ID_Acionista", "-", "invalid_id_acionista"),
    ("ID_Acionista", None, "invalid_id_acionista"),
    ("ID_Documento", "N/A", "invalid_id_documento"),
    ("Versao", "0", "invalid_versao"),
    ("Data_Referencia", "NULL", "invalid_data_referencia"),
    ("CNPJ_Companhia", "00.000.000/0001-92", "invalid_cnpj_companhia"),
])
def test_a_bad_key_cell_is_dropped_and_counted(column, token, reason):
    rows = _rows(POS)
    rows[0] = dict(rows[0], **{column: token})
    parsed = gov.parse_fre_member(gov.MEMBERS[POS], rows, POS)
    assert parsed.drops[reason] == 1 and len(parsed.records) == 18


def test_a_row_of_no_known_document_stops_every_prune(store):
    _ingest(POS)
    rows = [r for r in _rows(POS) if r["ID_Acionista"] != "7781043"]
    rows[0] = dict(rows[0], ID_Documento="-")
    _ingest(POS, rows)
    # 7781043 is no longer filed, but the read has a row it cannot place, so
    # nothing is deleted: that row may be 7781043's new version.
    assert 7781043 in {r["id_acionista"] for r in store.rows(POS)}
    assert ("delete", _table(POS), 0) in store.calls


@pytest.mark.parametrize("doc_type", [REM, TPR, ADM])
def test_a_row_of_no_known_document_refuses_an_ordinal_member(store, doc_type):
    rows = _rows(doc_type)
    target = next(i for i, r in enumerate(rows) if r["CNPJ_Companhia"].startswith("07."))
    rows[target] = dict(rows[target], Versao="v2")
    with pytest.raises(gov.UnattributedRowError, match="nothing was written"):
        _ingest(doc_type, rows)
    assert store.tables == {} and store.calls == []


def test_versao_spelled_differently_is_one_document():
    rows = _rows(REM)
    rows[0] = dict(rows[0], Versao="02")
    parsed = gov.parse_fre_member(gov.MEMBERS[REM], rows, REM)
    assert parsed.kept_docs == {(GP, 151564, 2)}
    assert [r["ordinal"] for r in parsed.records] == [1, 2, 3, 4, 5, 6]


# ---------------------------------------------------------------------------
# Rejected rows never delete; a lost document fails the slice
# ---------------------------------------------------------------------------

def test_a_rejected_row_never_deletes_its_stored_version(store):
    _ingest(REM)
    stored = copy.deepcopy(store.rows(REM, GP))
    rows = _rows(REM)[:-1]
    rows[1] = dict(rows[1], Salario="N/A")
    stats = {"rows_deleted": 0}
    _ingest(REM, rows, stats=stats)
    # Row 2 was rejected and row 6 is gone, but nothing is deleted.
    assert store.rows(REM, GP) == stored
    assert stats["rows_deleted"] == 0


def test_a_partial_document_is_upserted_not_replaced(store):
    # Test-only first read: the Motiva row is whole (a copy of its sibling),
    # so both of its ordinals are stored.
    whole = [dict(r) for r in _rows(TPR)]
    whole[1] = {k: v for k, v in whole[0].items()}
    _ingest(TPR, whole)
    assert sorted(r["ordinal"] for r in store.rows(TPR, MOTIVA)) == [1, 2]
    second = next(r for r in store.rows(TPR, MOTIVA) if r["ordinal"] == 2)
    # The real file: the second Motiva row is ragged and dropped, so its
    # document is only upserted and the stored ordinal 2 stays. The GP
    # document, fully valid, is replaced and loses the row it no longer has.
    rows = [r for r in _rows(TPR)
            if not (r["CNPJ_Companhia"].startswith("07.") and r["Data_Transacao"] == "2023-11-23")]
    stats = {"rows_deleted": 0}
    _ingest(TPR, rows, stats=stats)
    assert next(r for r in store.rows(TPR, MOTIVA) if r["ordinal"] == 2) == second
    assert sorted(r["ordinal"] for r in store.rows(TPR, GP)) == [1, 2]
    assert stats["rows_deleted"] == 1


def test_a_stored_ordinal_document_with_a_dropped_row_is_left_as_stored(store):
    _ingest(REM)
    stored = copy.deepcopy(store.rows(REM, GP))
    # Test-only re-read: GP's rows come in another order and one fails. By
    # position, the kept rows would land on other rows' ordinals.
    rows = _rows(REM)
    rows[0], rows[2] = rows[2], rows[0]
    rows[1] = dict(rows[1], Salario="N/A")
    stats = {"rows_deleted": 0}
    assert _ingest(REM, rows, stats=stats) == 0
    assert store.rows(REM, GP) == stored
    assert stats["rows_deleted"] == 0


def test_a_partial_ordinal_document_not_yet_stored_is_written(store):
    rows = _rows(REM)
    rows[1] = dict(rows[1], Salario="N/A")
    assert _ingest(REM, rows) == 5
    assert sorted(r["ordinal"] for r in store.rows(REM, GP)) == [1, 3, 4, 5, 6]


def test_shareholders_with_a_dropped_row_are_upserted_by_their_id(store):
    _ingest(POS)
    rows = _rows(POS)
    rows[0] = dict(rows[0], Quantidade_Total_Acoes_Circulacao="-")
    rows[1] = dict(rows[1], Acionista="Partners Holdings, Inc. (renamed, test-only)")
    _ingest(POS, rows)
    by_id = {r["id_acionista"]: r for r in store.rows(POS)}
    assert by_id[7781033]["acionista"].endswith("(renamed, test-only)")
    assert by_id[7781032]["qt_total_acoes"] == Decimal("100")


def _gp_rem_all_bad():
    return [dict(r, Salario="-") if r["CNPJ_Companhia"].startswith("07.") else r for r in _rows(REM)]


def test_no_valid_row_at_all_is_an_error_not_ok(store):
    with pytest.raises(PartialIngestError, match="none valid") as exc:
        _ingest(REM, _gp_rem_all_bad())
    assert exc.value.rows == 0
    assert store.tables == {}


def test_a_stored_document_with_every_row_invalid_fails_the_slice_and_keeps_its_rows(store):
    _ingest(REM)
    stored = copy.deepcopy(store.rows(REM, GP))
    other = [dict(r, CNPJ_Companhia="52.017.473/0001-03", ID_Documento="156922", Versao="9")
             for r in _rows(REM)[:2]]
    with pytest.raises(PartialIngestError, match="1 with every row invalid") as exc:
        _ingest(REM, _gp_rem_all_bad() + other)
    assert exc.value.rows == 2
    assert store.rows(REM, GP) == stored
    assert len(store.rows(REM, AT)) == 2


def test_a_stored_document_absent_from_the_file_fails_the_slice(store):
    _ingest(POS)
    rows = [r for r in _rows(POS) if not r["CNPJ_Companhia"].startswith("52.")]
    with pytest.raises(PartialIngestError, match=f"1 absent: {AT} doc 156922 v9") as exc:
        _ingest(POS, rows)
    assert exc.value.rows == 10
    assert len(store.rows(POS, AT)) == 9


# Each FRE version has its own ID_Documento (the 2024 index lists BB's
# 2024-12-31 form as 14 versions with 14 ids), and the archive keeps only the
# newest. Test-only rows: GP's form refiled as v3 under a new id.
def _gp_v3(rows):
    return [dict(r, Versao="3", ID_Documento="160001") for r in rows]


def test_a_superseded_version_stays_as_history(store):
    _ingest(REM)
    assert _ingest(REM, _gp_v3(_rows(REM))) == 6
    stored = sorted({(r["id_documento"], r["versao"]) for r in store.rows(REM, GP)})
    assert stored == [(151564, 2), (160001, 3)]
    assert len(store.rows(REM, GP)) == 12


def test_a_version_of_another_reference_date_does_not_supersede(store):
    _ingest(REM)
    other = [dict(r, Data_Referencia="2025-06-30") for r in _gp_v3(_rows(REM))]
    with pytest.raises(PartialIngestError, match="doc 151564 v2"):
        _ingest(REM, other)


def test_only_an_older_version_in_the_file_fails_the_slice(store):
    _ingest(REM, _gp_v3(_rows(REM)))
    with pytest.raises(PartialIngestError, match="doc 160001 v3"):
        _ingest(REM)


def test_another_years_documents_are_not_checked(store, monkeypatch):
    seen = []

    def stored(conn, table, years):
        seen.append((table, set(years)))
        return [(GP, 1, 1, date(2024, 12, 31))] if 2024 in years else []

    monkeypatch.setattr(gov, "stored_fre_documents", stored)
    _ingest(REM)
    assert seen == [(_table(REM), {2025})]


# ---------------------------------------------------------------------------
# The requested year
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type", list(gov.MEMBERS))
def test_a_wrong_year_file_raises_before_any_write(store, doc_type):
    _ingest(doc_type)
    before = copy.deepcopy(store.tables)
    calls = len(store.calls)
    with pytest.raises(gov.WrongYearError, match=f"cia/{doc_type} 2024"):
        _ingest(doc_type, year=2024)
    assert store.tables == before and len(store.calls) == calls


def test_one_stray_date_of_another_year_refuses_the_file(store):
    rows = _rows(ADM)
    rows[-1] = dict(rows[-1], Data_Referencia="2026-01-01")
    with pytest.raises(gov.WrongYearError, match=r"\[2026\]"):
        _ingest(ADM, rows)
    assert store.tables == {}


# ---------------------------------------------------------------------------
# Schema and wiring
# ---------------------------------------------------------------------------

_DDL_COL = re.compile(r"^\s{4}([a-z_]+)\s+(TEXT|INT|BIGINT|NUMERIC|DATE|TIMESTAMPTZ)\b", re.M)


def _ddl_columns(sql: str, table: str) -> set[str]:
    block = sql.split(f"CREATE TABLE IF NOT EXISTS {table} (", 1)[1].split("\n);", 1)[0]
    return {name for name, _type in _DDL_COL.findall(block)}


_ADDED_COL = re.compile(r"ADD COLUMN IF NOT EXISTS ([a-z_]+) TEXT CHECK \(\1 ~ '\^\[0-9\]\{11\}\$'\)")


def _added_columns(sql: str, table: str) -> set[str]:
    """The CPF columns migration 111 adds to ``table``."""
    out: set[str] = set()
    for stmt in sql.split(";"):
        if f"ALTER TABLE {table}\n" in stmt:
            out.update(_ADDED_COL.findall(stmt))
    return out


def test_migration_and_schema_agree_with_the_parsed_records():
    mig = Path("src/store/migrations/110_cvm_fre_governance.sql").read_text(encoding="utf-8")
    cpf = Path("src/store/migrations/111_fre_cpf.sql").read_text(encoding="utf-8")
    schema = Path("src/store/schema.sql").read_text(encoding="utf-8")
    for m in (mig, cpf):
        assert m.split("BEGIN;\n", 1)[1].rsplit("COMMIT;", 1)[0].strip() in schema
    for fm in (gov.MEMBERS[m] for m in F4_MEMBERS):
        uq = f"UNIQUE ({', '.join(fm.CONFLICT)})"
        added = _added_columns(cpf, fm.TABLE)
        assert added == {c for c in gov.stored_columns(fm) if c.startswith("cpf")}
        assert _added_columns(schema, fm.TABLE) == added
        for sql in (mig, schema):
            assert _ddl_columns(sql, fm.TABLE) | added == set(gov.stored_columns(fm)) | {"fetched_at"}
            assert uq in sql
            assert f"ALTER TABLE {fm.TABLE} ENABLE ROW LEVEL SECURITY" in sql
            assert f"idx_{fm.TABLE}_ref" in sql
    assert "GRANT " not in mig and "GRANT " not in cpf
    assert cpf.lstrip().startswith("--") and cpf.rstrip().endswith("COMMIT;")
    assert mig.lstrip().startswith("--") and "BEGIN;" in mig and mig.rstrip().endswith("COMMIT;")


def test_wired_into_daily_and_backfill():
    from src.pipeline.cvm_pipeline import _ALL_TABLES

    assert {fm.TABLE for fm in gov.MEMBERS.values()} <= set(_ALL_TABLES)
    src = Path("src/pipeline/cvm_pipeline.py").read_text(encoding="utf-8")
    assert "cia_tasks += self._cia_fre_governance_tasks(years)" in src
    assert "tasks += self._cia_fre_governance_tasks(yearly_years)" in src
    assert "self._store(ingest_fre_member, self._supabase, doc_type, raw_rows, year, stats)" in src


def test_tasks_start_in_2010():
    from src.pipeline.cvm_pipeline import CVMIngestor

    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor.ingest_cia_fre_governance = lambda doc_type, year: None
    tasks = ingestor._cia_fre_governance_tasks([2009, 2010])
    assert [(t.table, t.description) for t in tasks][:4] == [
        ("cvm_fre_posicao_acionaria", "cia_aberta/fre_posicao_acionaria 2010"),
        ("cvm_fre_remuneracao_orgao", "cia_aberta/fre_remuneracao_total_orgao 2010"),
        ("cvm_fre_transacao_parte_relacionada", "cia_aberta/fre_transacao_parte_relacionada 2010"),
        ("cvm_fre_administrador", "cia_aberta/fre_administrador_membro_conselho_fiscal 2010"),
    ]
    assert all(t.description.endswith(" 2010") for t in tasks)


async def test_the_pipeline_passes_the_year_and_reports_fetched_rows(monkeypatch):
    from src.pipeline.cvm_pipeline import CVMIngestor

    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor._supabase = object()
    seen = {}

    async def fetch(entity, doc_type, year, month):
        seen["fetch"] = (entity, doc_type, year, month)
        return _rows(REM)

    async def store_(fn, *args):
        seen["store"] = (fn, args[1:4])
        return fn(*args)

    async def audited(entity, doc_type, year, month, work, *, stats=None):
        seen["audited"] = (entity, doc_type, year, stats)
        return await work()

    monkeypatch.setattr(gov, "stored_fre_documents", lambda conn, table, years: [])
    monkeypatch.setattr(gov, "transaction", _Store().transaction)
    monkeypatch.setattr(gov, "execute_upsert", lambda cur, t, recs, c: len(recs))
    monkeypatch.setattr(gov, "delete_replaced_rows", lambda cur, t, k, recs: 0)
    ingestor._fetch_all_pages = fetch
    ingestor._store = store_
    ingestor._audited = audited
    assert await ingestor.ingest_cia_fre_governance(REM, 2025) == (6, 6)
    assert seen["fetch"] == ("cia_aberta", REM, 2025, None)
    assert seen["store"][1][0] == REM and seen["store"][1][2] == 2025
    assert seen["audited"] == ("cia_aberta", REM, 2025, {"rows_deleted": 0})
    with pytest.raises(ValueError, match="unsupported"):
        await ingestor.ingest_cia_fre_governance("fre_capital_social", 2025)
