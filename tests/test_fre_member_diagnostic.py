from datetime import date

import pytest

from src.pipeline import ingest_fre_governance as reader

MEMBER = "fre_mercado_estrangeiro"
COMPANY = "22333444000181"
REF = date(2026, 1, 1)
STORED = [(COMPANY, i, 1, REF) for i in range(1, 8)]


def test_preview_and_full_replay(monkeypatch):
    monkeypatch.setattr(reader, "stored_fre_documents", lambda *_: STORED)
    with pytest.raises(reader.PartialIngestError) as error:
        reader.ingest_fre_member(None, MEMBER, [], 2026)
    assert "7 stored" in str(error.value)
    assert "doc 5 v1, ..." in str(error.value)
    assert "doc 6" not in str(error.value)
    parsed = reader.Parsed()
    for rows in (STORED, STORED[::-1] + STORED):
        assert reader._diagnose_documents(rows, parsed)["absent"] == STORED


def test_member_evidence():
    fm = reader.MEMBERS[MEMBER]
    row = {names[0]: "" for names, _ in fm.FIELD_MAP.values()}
    row.update(CNPJ_Companhia=COMPANY, Data_Referencia=REF.isoformat(), Versao="1")
    parsed = reader.parse_fre_member(fm, [
        dict(row, ID_Documento="bad"),
        dict(row, ID_Documento="1", Percentual="bad"),
        dict(row, ID_Documento="2", Percentual="bad"),
        dict(row, ID_Documento="2"),
        dict(row, ID_Documento="9", Versao="2", Data_Referencia="2026-01-02"),
    ], MEMBER)
    assert parsed.unattributed == 1
    other = (COMPANY, 8, 1, date(2026, 1, 2))
    report = reader._diagnose_documents(STORED + [other], parsed)
    assert report["invalid"] == STORED[:1]
    assert report["absent"] == STORED[2:]
    assert report["superseded"] == [other]


def test_index_is_only_a_hint():
    parsed = reader.Parsed()
    filing = dict(cnpj_companhia=COMPANY, id_documento=9, versao=2,
                  data_referencia=REF, data_recebimento=date(2026, 2, 1))
    with pytest.raises(ValueError):
        reader._diagnose_documents(STORED, parsed, index=[filing])
    for rows, cutoff, expected in [
        ([filing], REF, []),
        ([filing, filing], date(2026, 2, 1), STORED),
        ([filing, dict(filing, id_documento=10)], date(2026, 2, 1), []),
        ([{}, dict(filing, data_recebimento=None)], REF, []),
    ]:
        report = reader._diagnose_documents(STORED, parsed, index=rows, as_of=cutoff)
        assert report["index_only"] == expected
        assert report["absent"] == STORED
