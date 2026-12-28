"""FRE "outros valores mobiliários": debt issues of listed companies (#1164).

Offline: rows follow the live fre_cia_aberta_outro_valor_mobiliario_2025.csv
(header checked 2026-11-16), parsed by the fetcher's own CSV reader and the
same apply_map path the pipeline uses. No network, no database: upsert_rows is
captured.
"""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path

import pytest

from src.fetchers.cvm_config import dataset_config
from src.fetchers.cvm_fetcher import CVMFetcher
from src.parsers.field_maps import cia_fre_outro_valor_mobiliario as fm
from src.parsers.mapping import row_hash
from src.parsers.streaming import RAGGED_ROW
from src.pipeline import ingest_cia

_HEADER = (
    "CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;"
    "Valor_Mobiliario;Identificacao_Valor_Mobiliario;Data_Emissao;Data_Vencimento;"
    "Quantidade;Valor;Quantidade_Pessoa_Fisica;Quantidade_Pessoa_Juridica;"
    "Quantidade_Investidor_Institucional;Saldo_Devedor;Restricao_Circulacao;"
    "Descricao_Restricao_Circulacao;Conversibilidade;"
    "Condicao_Conversibilidade_Efeito_Capital_Social;Resgatavel;"
    "Hipotese_Resgate_Formula_Calculo;Caracteristicas_Valores_Mobiliarios_Divida;"
    "Condicao_Alteracao_Direitos;Outras_Caracteristicas_Relevantes\n"
)

_AXIA = (
    "00.001.180/0001-26;2025-12-31;21;156737;AXIA ENERGIA S.A.;Debêntures;"
    "1ª Emissão de Debêntures Simples;2019-11-15;2029-11-15;1250000;1250000000.00;"
    ";;;1066524000.00;Sim;Somente investidores qualificados;;;Sim;"
    "Resgate facultativo;"
    # A cell quoted on purpose, with doubled inner quotes, as CVM ships them.
    '"Vencimento: 15/11/2029. Remuneração: IPCA ""cheio"" + 4,50% a.a.";'
    "Assembleia;Ver escritura\n"
)

_FIXTURE = (
    _HEADER
    + _AXIA
    # The same row again: an exact repeat collapses into one record.
    + _AXIA
    # Same document and issue name, different text: a real second row. A
    # descriptive key would merge it; row_hash keeps both.
    + "00.001.180/0001-26;2025-12-31;21;156737;AXIA ENERGIA S.A.;Debêntures;"
    "1ª Emissão de Debêntures Simples;2019-11-15;2029-11-15;1250000;1250000000.00;"
    ";;;1066524000.00;Sim;Somente investidores qualificados;;;Sim;"
    "Resgate facultativo;Remuneração: 100% DI + 1,20% a.a.;Assembleia;Ver escritura\n"
    # Empty flags stay NULL, never False.
    + "02.421.421/0001-11;2025-12-31;4;160001;TIM S.A.;Nota Comercial;"
    "1ª Emissão de Notas Comerciais;2024-03-01;2027-03-01;500;500000000.00;"
    ";;;500000000.00;;;;;;;;;\n"
    # No version: cannot be keyed, so it is dropped.
    + "02.421.421/0001-11;2025-12-31;;160002;TIM S.A.;Debêntures;"
    "2ª Emissão;2021-06-15;2028-06-15;1600000;1600000000.00;;;;;;;;;;;;;\n"
)


def _rows(text: str = _FIXTURE, *, use_config: bool = True):
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    ds = dataset_config.get_dataset_config("cia_aberta", "fre_outro_valor_mobiliario")
    return fetcher._parse_csv(
        text, literal_fallback=ds.get("literal_fallback", False) if use_config else False)


_COLUMNS = _HEADER.rstrip("\n").split(";")


def _line(doc: str, **cells: str) -> str:
    """One source line: the key cells of document ``doc`` plus ``cells``."""
    values = dict.fromkeys(_COLUMNS, "")
    values.update(CNPJ_Companhia="00.001.180/0001-26", Data_Referencia="2025-12-31",
                  Versao="1", ID_Documento=doc, **cells)
    return ";".join(values[c] for c in _COLUMNS) + "\n"


def _run_ingest(monkeypatch, rows):
    captured = {}

    def fake_upsert(conn, table, records, conflict_columns):
        captured["table"] = table
        captured["records"] = records
        captured["conflict"] = conflict_columns
        return len(records)

    monkeypatch.setattr(ingest_cia, "upsert_rows", fake_upsert)
    n = ingest_cia.ingest_cia_fre_outro_valor_mobiliario(object(), rows)
    return n, captured


def test_field_map_matches_the_live_header():
    header = _rows()[0].keys()
    for col, (candidates, _t) in fm.FIELD_MAP.items():
        assert any(c in header for c in candidates), col


def test_a_quoted_cell_is_read_as_before_and_keeps_its_row_hash():
    """Rows that default quoting already reads right must not get a new key."""
    text = (
        _HEADER
        + _AXIA
        # A separator inside quotes: reading it literally would split the cell.
        + _line("2", Caracteristicas_Valores_Mobiliarios_Divida='"IPCA; ou DI"')
        # A quote inside or at the end of a cell is part of the text.
        + _line("3", Outras_Caracteristicas_Relevantes='Série "A"')
        + _line("4", Valor_Mobiliario='"Debêntures"', Outras_Caracteristicas_Relevantes='""')
    )
    rows = _rows(text)
    assert [row_hash(r) for r in rows] == [row_hash(r) for r in _rows(text, use_config=False)]
    assert not any(RAGGED_ROW in r for r in rows)
    assert rows[0]["Caracteristicas_Valores_Mobiliarios_Divida"] == (
        'Vencimento: 15/11/2029. Remuneração: IPCA "cheio" + 4,50% a.a.'
    )
    assert rows[1]["Caracteristicas_Valores_Mobiliarios_Divida"] == "IPCA; ou DI"
    assert rows[2]["Outras_Caracteristicas_Relevantes"] == 'Série "A"'


def test_a_lone_quote_no_longer_swallows_the_rows_after_it(monkeypatch):
    text = (
        _HEADER
        + _line("1", Descricao_Restricao_Circulacao='"Somente investidores')
        + _line("2")
        + _line("3")
    )
    # The premise: default quoting folds the three lines into one row.
    assert len(_rows(text, use_config=False)) == 1
    rows = _rows(text)
    assert not any(RAGGED_ROW in r for r in rows)
    # Read literally, so the quote stays as filed.
    assert rows[0]["Descricao_Restricao_Circulacao"] == '"Somente investidores'
    n, cap = _run_ingest(monkeypatch, rows)
    assert n == 3
    assert [r["id_documento"] for r in cap["records"]] == ["1", "2", "3"]


def test_a_lone_quote_opening_the_last_cell_keeps_every_row():
    """The count is right, so default quoting reads the line and drops the quote."""
    last = "Outras_Caracteristicas_Relevantes"
    rows = _rows(_HEADER + _line("1", **{last: '"sem fecho'}) + _line("2", **{last: '"fim'}))
    assert [r[last] for r in rows] == ["sem fecho", "fim"]
    assert not any(RAGGED_ROW in r for r in rows)


def test_a_blank_line_takes_no_row_with_it():
    rows = _rows(_HEADER + _line("1") + "   \r\n" + _line("2") + "  ")
    assert [r["ID_Documento"] for r in rows] == ["1", "2"]
    assert not any(RAGGED_ROW in r for r in rows)


@pytest.mark.parametrize("column, cell", [
    ("Caracteristicas_Valores_Mobiliarios_Divida",
     '"Vencimento: 15/11/2029.\nRemuneração: IPCA + 4,50% a.a."'),
    # Two separators in the first half give it, by chance, the header's width.
    ("Caracteristicas_Valores_Mobiliarios_Divida", '"Juros; multa; mora:\nIPCA"'),
    # In the last column the first half is as wide as a row.
    ("Outras_Caracteristicas_Relevantes", '"Primeira parte\nsegunda parte"'),
    ("Outras_Caracteristicas_Relevantes", '"Primeira parte\n\nsegunda; parte"'),
    ("Outras_Caracteristicas_Relevantes", "Primeira parte\nsegunda parte"),
])
def test_a_real_line_break_is_flagged_dropped_and_counted(monkeypatch, caplog, column, cell):
    text = _HEADER + _line("1") + _line("9", **{column: cell}) + _line("2")
    rows = _rows(text)
    broken = [r for r in rows if RAGGED_ROW in r]
    assert len(broken) == 2  # both lines of the cell, never joined
    with caplog.at_level(logging.WARNING):
        n, cap = _run_ingest(monkeypatch, rows)
    assert n == 2
    assert [r["id_documento"] for r in cap["records"]] == ["1", "2"]
    assert "2 source lines that are not a whole row" in caplog.text


@pytest.mark.parametrize("line", [
    ";".join(["00.001.180/0001-26", "2025-12-31", "1", "9"]) + "\n",  # too few cells
    _line("9").rstrip("\n") + ";sobra\n",                           # too many
    _line("9", Outras_Caracteristicas_Relevantes='"a";sobra'),       # both ways
])
def test_a_line_with_a_wrong_count_both_ways_is_dropped(monkeypatch, caplog, line):
    rows = _rows(_HEADER + _line("1") + line + _line("2"))
    with caplog.at_level(logging.WARNING):
        n, cap = _run_ingest(monkeypatch, rows)
    assert n == 2
    assert [r["id_documento"] for r in cap["records"]] == ["1", "2"]
    assert "1 source lines that are not a whole row" in caplog.text


async def test_fetch_reads_the_zip_member_with_the_option(monkeypatch):
    """The configured path, on the CRLF endings the source ships."""
    body = (
        _HEADER
        + _line("1", Descricao_Restricao_Circulacao='"Somente investidores')
        + _line("2")
    ).replace("\n", "\r\n")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("fre_cia_aberta_outro_valor_mobiliario_2025.csv", body.encode("latin-1"))

    async def download(url):
        return archive.getvalue()

    fetcher = CVMFetcher()
    monkeypatch.setattr(fetcher, "_download", download)
    rows = await fetcher.fetch("cia_aberta", "fre_outro_valor_mobiliario", year=2025)
    assert [r["ID_Documento"] for r in rows] == ["1", "2"]
    assert not any(RAGGED_ROW in r for r in rows)


def test_only_this_dataset_reads_with_the_option():
    on = [
        (entity, doc_type)
        for entity in ("fi", "fidc", "fip", "fiagro", "fii", "securit", "cia_aberta", "oferta")
        for doc_type in dataset_config.get_available_doc_types(entity)
        if dataset_config.get_dataset_config(entity, doc_type).get("literal_fallback")
    ]
    assert on == [("cia_aberta", "fre_outro_valor_mobiliario")]


def test_repeats_collapse_and_distinct_rows_survive(monkeypatch):
    n, cap = _run_ingest(monkeypatch, _rows())
    assert cap["table"] == "cvm_fre_outro_valor_mobiliario"
    assert cap["conflict"] == "cnpj_cia,data_refer,versao,id_documento,row_hash"
    # 5 rows: 1 exact repeat collapsed, 1 without a version dropped.
    assert n == 3
    keys = [tuple(r[c] for c in fm.CONFLICT) for r in cap["records"]]
    assert len(set(keys)) == len(keys)
    axia = [r for r in cap["records"] if r["cnpj_cia"] == "00001180000126"]
    assert len(axia) == 2


def test_values_as_filed(monkeypatch):
    _n, cap = _run_ingest(monkeypatch, _rows())
    axia = next(r for r in cap["records"]
                if r["cnpj_cia"] == "00001180000126"
                and r["caracteristicas_divida"].startswith("Vencimento"))
    assert axia["versao"] == 21
    assert str(axia["data_vencimento"]) == "2029-11-15"
    assert axia["valor"] == 1250000000.0
    assert axia["saldo_devedor"] == 1066524000.0
    assert axia["restricao_circulacao"] is True
    assert axia["conversibilidade"] is None
    # Unmapped columns are kept in raw; the rate text is stored, not parsed.
    assert axia["raw"]["Outras_Caracteristicas_Relevantes"] == "Ver escritura"
    assert "indexer" not in axia and "rate" not in axia
    tim = next(r for r in cap["records"] if r["cnpj_cia"] == "02421421000111")
    assert tim["restricao_circulacao"] is None
    assert tim["resgatavel"] is None


def test_dataset_is_configured_and_wired():
    from src.fetchers.conditional import is_conditional_slice

    ds = dataset_config.get_dataset_config("cia_aberta", "fre_outro_valor_mobiliario")
    assert ds["csv_name_pattern"] == "fre_cia_aberta_outro_valor_mobiliario_{year}.csv"
    assert "/DOC/FRE/DADOS/" in ds["url_pattern"]
    assert is_conditional_slice("cia_aberta", "fre_outro_valor_mobiliario")
    src = Path("src/pipeline/cvm_pipeline.py").read_text(encoding="utf-8")
    assert src.count("self.ingest_cia_fre_ovm(year)") == 2, (
        "ingest_cia_fre_ovm must be wired into BOTH daily_update and backfill"
    )


def test_migration_and_schema_agree():
    mig = Path("src/store/migrations/86_cvm_fre_outro_valor_mobiliario.sql").read_text(
        encoding="utf-8")
    schema = Path("src/store/schema.sql").read_text(encoding="utf-8")
    for sql in (mig, schema):
        assert "CREATE TABLE IF NOT EXISTS cvm_fre_outro_valor_mobiliario" in sql
        assert "UNIQUE (cnpj_cia, data_refer, versao, id_documento, row_hash)" in sql
        assert "REVOKE ALL ON cvm_fre_outro_valor_mobiliario FROM PUBLIC" in sql
    assert "GRANT" not in mig


def test_recover_across_filings_without_changing_valid_keys(monkeypatch):
    """A merged record can have 24 cells. Count alone does not detect it (#1510)."""
    field = "Caracteristicas_Valores_Mobiliarios_Divida"
    first = _line("100", **{field: '"Risco de crédito'})
    repeat = _line("101", **{field: '"Taxa ""A""; série 1"'})
    # The old reader closes the open cell inside a later filing. Use a
    # closing quote in the same column, giving a plausible 24-column row.
    second = _line("102", **{field: "Outro título"})
    end = _line("103", **{field: 'Resgate final"'})
    # A restatement and an exact repeat must have different outcomes.
    revision = second.replace(";1;102;", ";2;102;")
    text = _HEADER + first + second + end + revision + repeat + repeat
    old = _rows(text, use_config=False)
    assert len(old) == 4 and len(old[0]) == len(_COLUMNS)
    assert "Outro título" in old[0][field] and "\n" in old[0][field]
    rows = _rows(text)
    assert [r[field] for r in rows] == [
        '"Risco de crédito', "Outro título", 'Resgate final"',
        "Outro título", 'Taxa "A"; série 1', 'Taxa "A"; série 1',
    ]
    assert [row_hash(r) for r in rows[3:]] == [row_hash(r) for r in old[1:]]
    assert row_hash(old[0]) not in {row_hash(r) for r in rows}

    def replay():
        count, cap = _run_ingest(monkeypatch, _rows(text))
        assert cap["conflict"] == ",".join(fm.CONFLICT)
        assert count == 5
        return {tuple(r[c] for c in fm.CONFLICT): r for r in cap["records"]}

    saved = replay()
    assert len(saved) == 5
    assert {(r["id_documento"], r["versao"]) for r in saved.values()} == {
        ("100", 1), ("101", 1), ("102", 1), ("102", 2), ("103", 1)
    }
    assert all(str(r["data_refer"]) == "2025-12-31" for r in saved.values())
    assert replay() == saved


def test_shifted_tail_keeps_columns_and_does_not_create_a_spurious_version(monkeypatch):
    """A quote can eat columns on a single line without swallowing a record."""
    line = _line("104", Caracteristicas_Valores_Mobiliarios_Divida='"Oferta',
                 Condicao_Alteracao_Direitos='Assembleia"', Outras_Caracteristicas_Relevantes="Fim")
    text = _HEADER + line + _AXIA
    old = _rows(text, use_config=False)
    assert old[0]["Outras_Caracteristicas_Relevantes"] is None
    rows = _rows(text)
    assert len(rows) == len(old) == 2
    assert row_hash(rows[0]) != row_hash(old[0])
    assert row_hash(rows[1]) == row_hash(old[1])
    count, cap = _run_ingest(monkeypatch, rows)
    assert count == 2
    repaired = cap["records"][0]
    assert repaired["caracteristicas_divida"] == '"Oferta'
    assert repaired["raw"]["Condicao_Alteracao_Direitos"] == 'Assembleia"'
    assert repaired["raw"]["Outras_Caracteristicas_Relevantes"] == "Fim"
    assert repaired["versao"] == 1 and repaired["id_documento"] == "104"
