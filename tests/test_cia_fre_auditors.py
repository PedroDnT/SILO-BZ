"""FRE filing index, auditors and signatories (#1473).

The behaviour every member shares (idempotent re-read, required columns,
wrong-year file, landing rows, birth date) is parametrized over
``gov.MEMBERS`` in test_cia_fre_governance and its _pii sibling. This file
holds what is specific to these three, and the as-of rule.

Fixtures: rows of fre_cia_aberta_2025.zip for GP Investments and Banco do
Brasil, cells cut to 100 characters (the index links are whole). GP's index
lists versions 1 and 2; its auditor and signatory rows are those of version 2
only, as published. Not source data: the last auditor row is a source row
with a made-up natural person and CPF, and the cases each test builds.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.fetchers.cvm_config import dataset_config
from src.fetchers.cvm_fetcher import CVMFetcher
from src.pipeline import fre_filings as filings
from src.pipeline import ingest_fre_governance as gov
from src.pipeline.ingest_log import PartialIngestError
from tests.test_cia_fre_governance import FIXTURES, GP, _ddl_columns, _ingest, _rows, store  # noqa: F401

DOC, AUD, RESP = NEW = tuple(gov.MEMBERS)[19:]
BB = "00000000000191"
REF = date(2025, 12, 31)
MIGRATION = Path("src/store/migrations/114_cvm_fre_auditors.sql")


def _parse(doc_type, rows=None):
    return gov.parse_fre_member(gov.MEMBERS[doc_type], rows or _rows(doc_type), doc_type)


def test_the_three_members():
    assert NEW == ("fre_documento", "fre_auditor", "fre_responsavel")


# ---------------------------------------------------------------------------
# Keys and typed values
# ---------------------------------------------------------------------------

def test_the_index_keeps_every_version_with_both_dates():
    parsed = _parse(DOC)
    assert not parsed.drops and len(parsed.records) == 24
    gp = [r for r in parsed.records if r["cnpj_companhia"] == GP]
    assert [(r["id_documento"], r["versao"], r["data_referencia"], r["data_recebimento"]) for r in gp] == [
        (149146, 1, REF, date(2025, 6, 2)),
        (151564, 2, REF, date(2025, 8, 20)),
    ]
    assert gp[0]["cd_cvm"] == "80020"  # filed as 080020


@pytest.mark.parametrize("member,field", [(AUD, "ID_Auditor"), ("fre_participacao_sociedade", "ID_Sociedade")])
def test_identical_projection_preserves_native_occurrences_in_either_order(member, field):
    template = _rows(member)[0]
    rows = [{**template, field: str(i)} for i in (701, 702, 703)]
    for ordered in (rows, rows[::-1]):
        parsed = _parse(member, ordered)
        assert not parsed.drops and len(parsed.records) == len(rows)
        assert {r[field.lower()] for r in parsed.records} == {701, 702, 703}
        projected = [{k: v for k, v in r.items() if k not in (field.lower(), "raw")} for r in parsed.records]
        assert projected[0] == projected[1] == projected[2]


def test_an_auditor_is_keyed_on_id_auditor_and_split_by_document():
    parsed = _parse(AUD)
    assert not parsed.drops
    assert [(r["id_documento"], r["id_auditor"], r["cnpj_auditor"], r["cpf_auditor"])
            for r in parsed.records] == [
        (151564, 133978, "16549480000184", None),
        (157774, 138913, "49928567000111", None),
        (157774, 138914, "57755217000129", None),
        (152262, 134820, None, "12345678909"),
    ]
    assert parsed.records[0]["data_inicio_contratacao"] == date(2025, 4, 29)
    assert parsed.records[0]["data_fim_contratacao"] is None
    assert not any("ordinal" in r for r in parsed.records)


@pytest.mark.parametrize("column, value, stored, reason", [
    ("CNPJ_Auditor", "123.456.789-09", "cnpj_auditor", "cnpj_auditor_withheld_person_document"),
    ("CPF_Auditor", "12345678900", "cpf_auditor", "cpf_auditor_invalid_cpf"),
])
def test_a_bad_document_is_null_and_counted(column, value, stored, reason):
    rows = _rows(AUD)
    rows[0] = dict(rows[0], **{column: value})
    parsed = _parse(AUD, rows)
    assert parsed.records[0][stored] is None
    assert parsed.drops == {reason: 1}


def test_signatories_are_keyed_on_their_position():
    parsed = _parse(RESP)
    assert [(r["id_documento"], r["ordinal"]) for r in parsed.records] == [
        (151564, 1), (151564, 2), (157774, 1), (157774, 2),
    ]
    assert parsed.records[1]["cargo_responsavel"].startswith("Diretor de Relações")


@pytest.mark.parametrize("doc_type, column", [
    (DOC, "DT_RECEB"), (AUD, "Data_Inicio_Contratacao"), (AUD, "ID_Auditor"),
])
def test_a_placeholder_drops_the_row_and_is_counted(doc_type, column):
    rows = _rows(doc_type)
    rows[0] = dict(rows[0], **{column: "N/A"})
    parsed = _parse(doc_type, rows)
    assert sum(parsed.drops.values()) == 1
    assert len(parsed.records) == len(_rows(doc_type)) - 1


async def test_a_quoted_cell_is_stored_as_published(monkeypatch):
    header, line = (FIXTURES / "fre_cia_aberta_auditor_2025.csv").read_text(encoding="utf-8").splitlines()[:2]
    fields = line.split(";")
    fields[header.split(";").index("Servico_Contratado")] = '"Exclusivamente a auditoria'
    fetcher = CVMFetcher()
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("fre_cia_aberta_auditor_2025.csv",
                    "\r\n".join([header, ";".join(fields), line, ""]).encode(fetcher.encoding))
    monkeypatch.setattr(fetcher, "_download", AsyncMock(return_value=archive.getvalue()))
    rows = await fetcher.fetch("cia_aberta", AUD, 2025)
    assert [r["Servico_Contratado"] for r in rows][0] == '"Exclusivamente a auditoria'
    assert len(rows) == 2


def test_the_index_member_is_the_one_without_a_suffix():
    fetcher = CVMFetcher.__new__(CVMFetcher)
    names = [f"fre_cia_aberta{s}_2025.csv" for s in ("_auditor", "", "_responsavel")]
    pattern = dataset_config.get_dataset_config("cia_aberta", DOC)["csv_name_pattern"]
    assert fetcher._select_zip_member(names, pattern.format(year=2025)) == names[1]


# ---------------------------------------------------------------------------
# Versions: the reference date is not the availability date
# ---------------------------------------------------------------------------

def _filing(versao, received, id_documento=None):
    return {"cnpj_companhia": GP, "data_referencia": REF, "versao": versao,
            "id_documento": id_documento or 1000 + versao, "data_recebimento": received}


def test_a_known_filing_can_describe_an_auditor_whose_service_has_not_started():
    cutoff = date(2025, 9, 1)
    current = filings.filings_as_of(_parse(DOC).records, cutoff)[(GP, REF)]
    raw = {**_rows(AUD)[0], "Data_Inicio_Contratacao": "2025-08-01",
           "Data_Inicio_Prestacao_Servico": "2025-10-01"}
    (contract,) = _parse(AUD, [raw]).records
    assert current.certain and current.filing["id_documento"] == contract["id_documento"]
    assert current.filing["data_recebimento"] <= cutoff
    assert contract["data_inicio_contratacao"] <= cutoff < contract["data_inicio_prestacao_servico"]
    assert contract["data_fim_contratacao"] is None and "id_responsavel" not in contract


def test_a_later_amendment_is_not_seen_by_an_earlier_cutoff():
    index = _parse(DOC).records
    before = filings.filings_as_of(index, date(2025, 8, 19))[(GP, REF)]
    after = filings.filings_as_of(index, date(2025, 8, 20))[(GP, REF)]
    assert (before.filing["versao"], before.filing["id_documento"], before.certain) == (1, 149146, True)
    assert after.filing["versao"] == 2
    # Before the first receipt there is no form, whatever the reference date says.
    early = filings.filings_as_of(index, date(2025, 6, 1))[(GP, REF)]
    assert early.filing is None and early.certain


def test_the_earlier_version_never_borrows_the_latest_rows():
    index = _parse(DOC).records
    chosen = filings.filings_as_of(index, date(2025, 8, 19))[(GP, REF)].filing
    auditors = _parse(AUD).records
    assert [r for r in auditors if all(r[c] == chosen[c] for c in gov.DOC_KEY)] == []
    report = filings.reconcile([f for f in index if f["cnpj_companhia"] == GP],
                               {"fre_auditor": [r for r in auditors if r["cnpj_companhia"] == GP]})
    assert report["without_rows"]["fre_auditor"] == [(GP, 149146, 1, REF)]
    assert report["unjoined"]["fre_auditor"] == []


def test_unknown_availability_stays_explicit():
    index = [_filing(1, date(2025, 6, 1)), _filing(2, None)]
    out = filings.filings_as_of(index, date(2025, 12, 31))[(GP, REF)]
    assert out.filing["versao"] == 1 and out.unknown_availability == (2,) and not out.certain
    assert filings.reconcile(index, {})["unknown_availability"] == [(GP, 1002, 2)]
    # An unknown date below the chosen version changes nothing.
    index = [_filing(1, None), _filing(2, date(2025, 6, 1))]
    assert filings.filings_as_of(index, date(2025, 12, 31))[(GP, REF)].certain


def test_an_empty_receipt_date_is_kept_as_unknown():
    rows = _rows(DOC)
    rows[0] = dict(rows[0], DT_RECEB=None)
    parsed = _parse(DOC, rows)
    assert not parsed.drops and parsed.records[0]["data_recebimento"] is None


def test_missing_and_repeated_versions_are_reported():
    index = [_filing(1, date(2025, 6, 1)), _filing(3, date(2025, 9, 1)),
             _filing(3, date(2025, 9, 2), id_documento=2000)]
    report = filings.reconcile(index, {})
    assert report["missing_versions"] == {(GP, REF): [2]}
    assert report["repeated_versions"] == [((GP, REF), 3)]
    early = filings.filings_as_of(index, date(2025, 8, 1))[(GP, REF)]
    assert early.missing_versions == (2,) and not early.certain
    late = filings.filings_as_of(index, date(2025, 10, 1))[(GP, REF)]
    assert late.filing["id_documento"] == 2000 and late.certain


def test_same_day_editions_survive_reordering_without_an_id_tiebreak():
    early = _filing(1, date(2025, 5, 30))
    left = _filing(2, date(2025, 6, 1), 2001)
    right = _filing(2, date(2025, 6, 1), 2002)
    orphan = dict(right, cnpj_companhia="00000000000272")
    for index in ([early, left, right], [right, left, early]):
        before = filings.filings_as_of(index, date(2025, 5, 31))[(GP, REF)]
        assert before.filing == early and before.certain
        tied = filings.filings_as_of(index, date(2025, 6, 1))[(GP, REF)]
        assert tied.filing is None and not tied.certain
        assert tied.tied_document_ids == (2001, 2002)
        report = filings.reconcile(index, {AUD: [left, orphan]})
        assert report["filings"] == 3 and report["repeated_versions"] == [((GP, REF), 2)]
        assert report["unjoined"][AUD] == [(orphan["cnpj_companhia"], 2002, 2, REF)]
        assert report["without_rows"][AUD] == [(GP, 1001, 1, REF), (GP, 2002, 2, REF)]
        later = _filing(3, date(2025, 6, 2))
        resolved = filings.filings_as_of([later, *index], date(2025, 6, 2))[(GP, REF)]
        assert resolved.filing == later and resolved.certain and not resolved.tied_document_ids


def test_a_member_document_that_does_not_join_the_index_is_reported():
    member = [dict(_filing(1, None), data_referencia=date(2025, 1, 1))]
    report = filings.reconcile([_filing(1, date(2025, 6, 1))], {"fre_auditor": member})
    assert report["unjoined"]["fre_auditor"] == [(GP, 1001, 1, date(2025, 1, 1))]


def test_an_amendment_adds_an_index_row_and_keeps_the_earlier_one(store):  # noqa: F811
    first = [r for r in _rows(DOC) if r["ID_DOC"] != "151564"]
    _ingest(DOC, first)
    _ingest(DOC)
    gp = sorted((r["versao"], r["data_recebimento"]) for r in store.rows(DOC, GP))
    assert gp == [(1, date(2025, 6, 2)), (2, date(2025, 8, 20))]


def test_an_index_version_that_disappears_is_kept_not_deleted(store):  # noqa: F811
    _ingest(DOC)
    stats = {"rows_deleted": 0}
    rows = [r for r in _rows(DOC) if r["ID_DOC"] != "151564"]
    with pytest.raises(PartialIngestError, match="kept, not deleted"):
        _ingest(DOC, rows, stats=stats)
    assert len(store.rows(DOC, GP)) == 2 and stats["rows_deleted"] == 0


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type", NEW)
def test_the_table_has_every_stored_column_and_the_key(doc_type):
    fm = gov.MEMBERS[doc_type]
    for path in (MIGRATION, Path("src/store/schema.sql")):
        sql = path.read_text(encoding="utf-8")
        assert set(gov.stored_columns(fm)) <= _ddl_columns(sql, fm.TABLE)
        assert f"CONSTRAINT uq_{fm.TABLE} UNIQUE ({', '.join(fm.CONFLICT)})" in sql
        assert f"ALTER TABLE {fm.TABLE} ENABLE ROW LEVEL SECURITY;" in sql
    assert not re.search(r"^\s*GRANT ", MIGRATION.read_text(encoding="utf-8"), re.M)
