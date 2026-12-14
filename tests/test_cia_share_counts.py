"""Share counts and the free float of listed companies (#1161).

Offline: the fixture rows are real lines from the CVM files (ITR 2025
composição do capital, FRE 2010 capital social and distribuição do capital,
downloaded 2026-11-16), parsed through the same apply_map path the pipeline
uses. No network, no database: upsert_rows is captured.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

import pytest

from src.parsers.field_maps import cia_composicao_capital as cc
from src.parsers.field_maps import cia_fre_capital_social as cap
from src.parsers.field_maps import cia_fre_distribuicao_capital as ff
from src.pipeline import ingest_cia

ROOT = Path(__file__).resolve().parents[1]

_COMPOSICAO = (
    "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;QT_ACAO_ORDIN_CAP_INTEGR;QT_ACAO_PREF_CAP_INTEGR;"
    "QT_ACAO_TOTAL_CAP_INTEGR;QT_ACAO_ORDIN_TESOURO;QT_ACAO_PREF_TESOURO;QT_ACAO_TOTAL_TESOURO\n"
    "00.000.000/0001-91;2025-03-31;1;BCO BRASIL S.A.;5730834040;0;5730834040;22370429;0;22370429\n"
    "00.000.000/0001-91;2025-06-30;1;BCO BRASIL S.A.;5730834040;0;5730834040;22370399;0;22370399\n"
    # Unkeyable: no CNPJ. Dropped, never coerced.
    ";2025-06-30;1;GHOST;1;0;1;0;0;0\n"
    # A negative count is not a count. Dropped.
    "00.000.000/0001-91;2025-09-30;1;BCO BRASIL S.A.;-5;0;-5;0;0;0\n"
)

_FRE_CAPITAL = (
    "CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;ID_Capital_Social;"
    "Tipo_Capital;Data_Autorizacao_Aprovacao;Valor_Capital;Prazo_Integralizacao;"
    "Quantidade_Acoes_Ordinarias;Quantidade_Acoes_Preferenciais;Quantidade_Total_Acoes\n"
    "00.000.000/0001-91;2010-01-01;11;9670;BCO BRASIL S.A.;36654;Capital Emitido;2010-04-13;"
    "33077996200.75;Capital integralizado no total;2860729247;0;2860729247\n"
    "00.000.000/0001-91;2010-01-01;11;9670;BCO BRASIL S.A.;36655;Capital Subscrito;2010-04-13;"
    "33077996200.75;;2860729247;0;2860729247\n"
)

_FRE_FLOAT = (
    "CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;Quantidade_Acionistas_PF;"
    "Quantidade_Acionistas_PJ;Quantidade_Acionistas_Investidores_Institucionais;"
    "Quantidade_Acoes_Ordinarias_Circulacao;Percentual_Acoes_Ordinarias_Circulacao;"
    "Quantidade_Acoes_Preferenciais_Circulacao;Percentual_Acoes_Preferenciais_Circulacao;"
    "Quantidade_Total_Acoes_Circulacao;Percentual_Total_Acoes_Circulacao;Data_Ultima_Assembleia\n"
    "00.000.000/0001-91;2025-12-31;22;157774;BCO BRASIL S.A.;1492490;15317;1196;2842496541;"
    "49.600000;0;0.000000;2842496541;49.600000;2025-04-30\n"
    "00.000.208/0001-00;2025-12-31;37;161387;BRB BANCO DE BRASILIA S.A.;4167;46;3;79340652;"
    "24.785000;85770503;51.650000;165111155;33.961000;2025-11-26\n"
)


def _rows(text):
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))


def _capture(monkeypatch):
    captured = {}

    def fake_upsert(conn, table, records, conflict_columns):
        captured.update(table=table, records=records, conflict=conflict_columns)
        return len(records)

    monkeypatch.setattr(ingest_cia, "upsert_rows", fake_upsert)
    return captured


@pytest.mark.parametrize("fm, text", [(cc, _COMPOSICAO), (cap, _FRE_CAPITAL), (ff, _FRE_FLOAT)])
def test_field_map_matches_the_live_header(fm, text):
    header = _rows(text)[0].keys()
    for col, (candidates, _t) in fm.FIELD_MAP.items():
        assert any(c in header for c in candidates), f"{col}: none of {candidates} in the header"


def test_share_counts_are_keyed_and_unkeyable_rows_dropped(monkeypatch):
    cap_ = _capture(monkeypatch)
    n = ingest_cia.ingest_cia_share_count(object(), _rows(_COMPOSICAO), "itr")
    assert n == 2 and cap_["table"] == "cia_share_count"
    assert cap_["conflict"] == ",".join(cc.CONFLICT)
    r = cap_["records"][0]
    assert r["cnpj_cia"] == "00000000000191" and r["doc_type"] == "itr"
    assert r["qt_total"] == 5730834040 and r["qt_total_tesouro"] == 22370429
    assert r["raw"]["DENOM_CIA"] == "BCO BRASIL S.A."


def test_share_counts_refuse_an_unknown_doc_type():
    with pytest.raises(ValueError):
        ingest_cia.ingest_cia_share_count(object(), _rows(_COMPOSICAO), "fre")


def test_fre_capital_keeps_every_capital_type(monkeypatch):
    cap_ = _capture(monkeypatch)
    n = ingest_cia.ingest_cia_fre_capital(object(), _rows(_FRE_CAPITAL))
    assert n == 2 and cap_["table"] == "cia_fre_capital"
    assert {r["tipo_capital"] for r in cap_["records"]} == {"Capital Emitido", "Capital Subscrito"}
    assert all(r["qt_total"] == 2860729247 and r["versao"] == 11 for r in cap_["records"])


def test_fre_free_float_keeps_counts_and_percent_as_filed(monkeypatch):
    cap_ = _capture(monkeypatch)
    n = ingest_cia.ingest_cia_fre_free_float(object(), _rows(_FRE_FLOAT))
    assert n == 2 and cap_["table"] == "cia_fre_free_float"
    brb = next(r for r in cap_["records"] if r["cnpj_cia"] == "00000208000100")
    assert brb["qt_pref_circ"] == 85770503 and brb["pct_pref_circ"] == pytest.approx(51.65)
    assert brb["pct_total_circ"] == pytest.approx(33.961) and brb["n_acionistas_inst"] == 3


def test_datasets_are_configured_conditional_and_wired():
    from src.fetchers.conditional import is_conditional_slice
    from src.fetchers.cvm_config import dataset_config

    for doc_type, member in [
        ("itr_composicao_capital", "itr_cia_aberta_composicao_capital_{year}.csv"),
        ("dfp_composicao_capital", "dfp_cia_aberta_composicao_capital_{year}.csv"),
        ("fre_capital_social", "fre_cia_aberta_capital_social_{year}.csv"),
        ("fre_distribuicao_capital", "fre_cia_aberta_distribuicao_capital_{year}.csv"),
    ]:
        ds = dataset_config.get_dataset_config("cia_aberta", doc_type)
        assert ds["csv_name_pattern"] == member
        assert is_conditional_slice("cia_aberta", doc_type)
    src = (ROOT / "src/pipeline/cvm_pipeline.py").read_text(encoding="utf-8")
    assert src.count("self._cia_share_count_tasks(") == 2, "wire into BOTH daily_update and backfill"


def test_backfill_plans_composicao_from_2020_and_fre_from_2010():
    from src.pipeline.cvm_pipeline import CVMIngestor

    ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=object())
    tasks = ingestor._cia_share_count_tasks([2010, 2019, 2020])
    try:
        names = {t.description for t in tasks}
        assert "cia_aberta/fre_capital_social 2010" in names
        assert "cia_aberta/fre_distribuicao_capital 2019" in names
        assert "cia_aberta/itr_composicao_capital 2020" in names
        assert "cia_aberta/itr_composicao_capital 2019" not in names
        assert len(tasks) == 2 + 2 + 4
    finally:
        for t in tasks:
            t.operation.close()


def test_schema_and_migration_carry_the_same_named_constraints():
    schema = (ROOT / "src/store/schema.sql").read_text(encoding="utf-8")
    mig = (ROOT / "src/store/migrations/87_cia_share_counts.sql").read_text(encoding="utf-8")
    for name in ("uq_cia_share_count", "uq_cia_fre_capital", "uq_cia_fre_free_float"):
        assert f"CONSTRAINT {name} UNIQUE NULLS NOT DISTINCT" in schema
        assert f"CONSTRAINT {name} UNIQUE NULLS NOT DISTINCT" in mig


# #1292: real lines of fre_cia_aberta_distribuicao_capital_2010.csv (read
# offline 2026-12-03). Quantidade_Acionistas_PJ is above INT (2,147,483,647);
# it is stored as filed, so the column is BIGINT (migration 93).
_FRE_FLOAT_2010_ABOVE_INT = (
    "CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;Quantidade_Acionistas_PF;"
    "Quantidade_Acionistas_PJ;Quantidade_Acionistas_Investidores_Institucionais;"
    "Quantidade_Acoes_Ordinarias_Circulacao;Percentual_Acoes_Ordinarias_Circulacao;"
    "Quantidade_Acoes_Preferenciais_Circulacao;Percentual_Acoes_Preferenciais_Circulacao;"
    "Quantidade_Total_Acoes_Circulacao;Percentual_Total_Acoes_Circulacao;Data_Ultima_Assembleia\n"
    "60.444.437/0001-46;2010-01-01;3;5017;LIGHT SERVICOS DE ELETRICIDADE S.A.;0;203934060011;0;0;"
    "0.000000;0;0.000000;0;0.000000;2010-03-31\n"
    "61.084.984/0001-20;2010-01-01;2;9441;BRASMOTOR SA;60890075;2797304441;5838664;986060042;"
    "100.000000;1878384068;100.000000;2864444110;100.000000;2010-04-27\n"
)

_INT_MAX = 2_147_483_647
_MIGRATION_93 = ROOT / "src/store/migrations/93_cia_fre_free_float_bigint.sql"


def test_fre_free_float_keeps_a_count_above_int_as_filed(monkeypatch):
    cap_ = _capture(monkeypatch)
    n = ingest_cia.ingest_cia_fre_free_float(object(), _rows(_FRE_FLOAT_2010_ABOVE_INT))
    assert n == 2, "a count above INT is a filed value: never dropped"
    by_cnpj = {r["cnpj_cia"]: r for r in cap_["records"]}
    assert by_cnpj["60444437000146"]["n_acionistas_pj"] == 203934060011
    assert by_cnpj["61084984000120"]["n_acionistas_pj"] == 2797304441
    assert all(r["n_acionistas_pj"] > _INT_MAX for r in by_cnpj.values()), "never clamped"
    assert by_cnpj["61084984000120"]["n_acionistas_pf"] == 60890075


def _column_type(sql: str, table: str, column: str) -> str:
    block = sql[sql.index(f"CREATE TABLE IF NOT EXISTS {table} ("):]
    block = block[: block.index(");")]
    m = re.search(rf"^\s*{column}\s+(\w+)", block, re.M)
    assert m, f"{table}.{column} not declared"
    return m.group(1).upper()


def test_schema_declares_n_acionistas_pj_bigint_and_the_others_int():
    schema = (ROOT / "src/store/schema.sql").read_text(encoding="utf-8")
    assert _column_type(schema, "cia_fre_free_float", "n_acionistas_pj") == "BIGINT"
    assert _column_type(schema, "cia_fre_free_float", "n_acionistas_pf") == "INT"
    assert _column_type(schema, "cia_fre_free_float", "n_acionistas_inst") == "INT"


def test_migration_93_widens_only_n_acionistas_pj_and_is_guarded():
    assert [p.name for p in (ROOT / "src/store/migrations").glob("93_*.sql")] == [_MIGRATION_93.name]
    body = "\n".join(line for line in _MIGRATION_93.read_text(encoding="utf-8").splitlines()
                     if not line.lstrip().startswith("--"))
    alters = re.findall(r"ALTER\s+COLUMN\s+(\w+)\s+TYPE\s+(\w+)\s*;", body, re.I)
    assert alters == [("n_acionistas_pj", "bigint")], alters
    for clause in ("table_name   = 'cia_fre_free_float'", "column_name  = 'n_acionistas_pj'",
                   "data_type    = 'integer'"):
        assert clause in body, clause
    assert body.index("IF EXISTS") < body.index("ALTER TABLE")
    # Codex P1 on #1300: the daily run applies migrations before analytics, so
    # the column widens only once api.free_float returns BIGINT (or is absent).
    for clause in ("p.proname = 'free_float'", "a.arg_name = 'holders_corporate'",
                   "a.arg_type <> 'bigint'::regtype"):
        assert clause in body, clause
    assert body.index("'bigint'::regtype") < body.index("ALTER TABLE")
    for word in ("USING", "UPDATE", "DELETE", "INSERT", "DROP"):
        assert not re.search(rf"\b{word}\b", body, re.I), word
    # The historical migration is untouched.
    mig87 = (ROOT / "src/store/migrations/87_cia_share_counts.sql").read_text(encoding="utf-8")
    assert _column_type(mig87, "cia_fre_free_float", "n_acionistas_pj") == "INT"


def test_api_free_float_serves_holders_corporate_as_bigint():
    sql = (ROOT / "src/store/analytical/41_api_share_counts.sql").read_text(encoding="utf-8")
    start = sql.index("CREATE OR REPLACE FUNCTION api.free_float(")
    fn = sql[start: sql.index("$fn$;", start)]
    assert re.search(r"holders_corporate\s+BIGINT,", fn)
    assert "g.n_acionistas_pj::bigint" in fn and "n_acionistas_pj::int" not in fn
    assert sql.index("DROP FUNCTION IF EXISTS api.free_float(TEXT, DATE, DATE);") < start
