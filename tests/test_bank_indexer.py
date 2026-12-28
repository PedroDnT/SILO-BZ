"""Bank concentration reconciles printed statement rates with filed fund codes."""

from datetime import date
from decimal import Decimal

import pytest

from src.portfolio.client import FakeClient
from src.portfolio.identify import LineId
from src.portfolio.indexer import bank_indexer_bucket, compute_indexer, load_rules
from src.portfolio.lookthrough import compute_lookthrough
from src.portfolio.statement import Position


BANK = "00000000000191"
MONTH = date(2026, 8, 1)


def position(i, kind, amount, rate=None):
    # A label mentioning an index is never rate evidence.
    return Position(i, i, "CDI example", kind, None, None, None, Decimal(amount),
                    date(2026, 12, 27), emissor=BANK, taxa_texto=rate)


@pytest.mark.parametrize("kind,rate,code", [
    ("CDB", "103,5% do CDI", "DI1"),
    ("LCI", "CDI + 1,2%", "DI1"),
    ("LCA", "  ipca+6%  ", "IAP"),
    ("LF", "IGP-M + 3%", "IGM"),
    ("RDB", "SELIC + 1%", "SEL"),
    ("DPGE", "12% a.a.", "PRE"),
    ("CDB", None, "unknown"),
    ("LCI", "não divulgada", "unknown"),
])
def test_direct_bank_uses_only_printed_rate(kind, rate, code):
    lines = [LineId(position(1, kind, "100", rate))]
    section, _ = compute_lookthrough(lines, FakeClient({}), MONTH, 3)
    bank = section["bank_credit"]
    assert bank["breakdown"]["indexer_brl"] == {code: 100}
    assert bank["establishments"][0]["indexer_brl"] == {code: 100}


def test_same_indexer_across_direct_and_fund_lots():
    lines = [
        LineId(position(1, "CDB", "300", "CDI")),
        LineId(position(2, "LCI", "100")),
        LineId(position(3, "fundo", "500"), kind="fund", cnpj="10406511000161"),
    ]
    row = dict(asset_kind="bank_credit", block=5, issuer_cnpj=BANK, weight_in_root="0.5",
               indexer_code="DI1", tp_ativo="CDB", depth=1, period=MONTH.isoformat())
    api = FakeClient({"portfolio_lookthrough": [{"rows": [row, dict(row, indexer_code=None)]}]})
    section, exposures = compute_lookthrough(lines, api, MONTH, 3)
    bank = section["bank_credit"]
    issuer, = bank["establishments"]
    assert issuer["indexer_brl"] == bank["breakdown"]["indexer_brl"] == {"DI1": 550, "unknown": 350}
    assert issuer["direct_brl"] == 400 and issuer["via_funds_brl"] == 500
    assert sum(issuer["indexer_brl"].values()) == bank["valued_bank_brl"]
    indexer = compute_indexer(lines, exposures, {})
    assert {c["indexer_class"]: c["value_brl"] for c in indexer["classes"]} == {
        "pós-fixado (CDI)": 550, "sem classificação": 350,
    }


def test_ambiguous_code_mapping_keeps_statement_unresolved():
    lines = [LineId(position(1, "CDB", "100", "CDI"))]
    _, exposures = compute_lookthrough(lines, FakeClient({}), MONTH, 3)
    direct, = exposures[1]
    rules = load_rules()
    rules["block5", "cd_indexador_posfx", "ALT"] = {"indexer_class": "pós-fixado (CDI)"}
    assert bank_indexer_bucket(direct, rules) == "unknown"
    assert direct.indexer_code is None and direct.taxa_texto == "CDI"
