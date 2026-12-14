"""Tax per event and per lot (#1368): IOF of the Anexo, IR net of IOF, versioned CRI/CRA regimes, gross-up by flow,
research scenarios kept out of the default mode. Offline, synthetic cases only (written for this issue; the issue's
private reference simulation was not read)."""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import html
import re
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from src.portfolio.identify import LineId
from src.portfolio.report import adapt, render
from src.portfolio.statement import Position
from src.portfolio.tax import RULES_DIR, compute_tax, load_rules
from src.portfolio import tax_events as te

REF = dt.date(2026, 12, 9)  # the issue's reference date
ANEXO = [96, 93, 90, 86, 83, 80, 76, 73, 70, 66, 63, 60, 56, 53, 50, 46, 43, 40, 36, 33, 30, 26, 23, 20, 16, 13, 10, 6,
         3, 0]
CUT = dt.date(2027, 3, 1)  # a fictitious cutoff, research only


@pytest.fixture(scope="module")
def rules():
    return load_rules()


def lot(acq=None, market=None, profile="pf", issue=None):
    return te.Lot(acquisition_date=acq, issue_date=issue, market=market, profile=profile)


def by_tax(res):
    return {r["tax"]: r for r in res["results"]}


# ---------------------------------------------------------------------------
# 1. CRI and CRA of an individual, default mode, on 2026-12-09.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("inst,inciso,law", [("cri", "VI", "art. 3º, II"), ("cra", "V", "art. 3º, IV")])
@pytest.mark.parametrize("acq", [dt.date(2020, 1, 1), dt.date(2026, 12, 1)])  # the second one inside 30 days
def test_cri_cra_pf_have_iof_zero_and_ir_exempt_with_their_grounds(rules, inst, inciso, law, acq):
    res = by_tax(te.resolve_lot(rules, inst, lot(acq), REF))
    ir, iof = res["ir"], res["iof"]
    assert ir["status"] == iof["status"] == te.S_RESOLVED
    assert ir["exempt"] is True and ir["rate_pct"] == 0.0 and ir["article"] == f"Lei 11.033/2004, {law}" + (
        " (redação da Lei 11.311/2006)" if inst == "cra" else "")
    assert iof["rate_pct"] == 0.0 and iof["exempt"] is False
    assert iof["article"].startswith(f"Decreto 6.306/2007 (texto compilado), art. 32, § 2º, {inciso}")
    for r in (ir, iof):
        assert r["regime"] and r["version"] == 1 and r["rules_file"] == f"src/portfolio/rules/tax/{inst}.yaml"
        assert r["rule_source"]["url"].startswith("https://www.planalto.gov.br/") and r["rule_source"]["quote"]
        assert r["reason"] and r["hypothesis"] is False
    assert "alíquota zero" in iof["rule_source"]["quote"]


def test_the_report_line_shows_the_regime_and_its_article():
    p = Position(line_no=1, source_row=1, linha_extrato="CRI X", tipo="CRI", codigo=None, quantidade=None,
                 preco_unitario=None, valor=Decimal("50000"), data_posicao=REF, vencimento=None, taxa_texto=None,
                 estrategia_corretora=None, classe_corretora=None, data_aplicacao=dt.date(2026, 12, 1))
    tax = compute_tax([LineId(p)], {"lines": []}, {"lines": []}, REF)
    ln = tax["lines"][0]
    assert ln["tax"]["status"] == "isento"
    assert ln["regime"]["mode"] == te.MODE_VIGENTE and ln["regime"]["hypothesis"] is False
    assert [r["status"] for r in ln["regime"]["results"]] == [te.S_RESOLVED, te.S_RESOLVED]
    gross = next(o for o in ln["optimization"] if o["kind"] == "equivalencia_bruta")
    assert gross["approximation"] is True and gross["method"] == "aproximacao" and "aproximação" in gross["approximation_text"]
    sec = render._tax_section({"tax": adapt._tax_view({"tax": tax})})
    txt = html.unescape(re.sub(r"<[^>]+>", " ", sec))
    assert "Regime em vigor por evento" in txt
    assert "L1 IR: isento" in txt and "L1 IOF: alíquota 0%" in txt
    assert "art. 32, § 2º, VI" in txt and "Lei 11.033/2004, art. 3º, II" in txt


def test_a_cri_without_acquisition_date_is_conditional_with_reason_and_version(rules):
    res = by_tax(te.resolve_lot(rules, "cri", lot(None), REF))
    assert res["ir"]["status"] == te.S_RESOLVED  # the exemption needs no date
    iof = res["iof"]
    assert iof["status"] == te.S_CONDITIONAL and iof["missing"] == ["acquisition_date"] and iof["rate_pct"] is None
    assert iof["regime"] == "cri_iof_aliquota_zero" and iof["version"] == 1 and "data de aquisição" in iof["reason"]


# ---------------------------------------------------------------------------
# 2. The taxable comparator: Anexo, both IOF limits, IR net of IOF, IR brackets.
# ---------------------------------------------------------------------------


def test_the_anexo_rows_are_the_quoted_table(rules):
    t = rules["iof"].data["rules"]["iof_30_day_table"]
    assert [(r["day"], r["income_limit_pct"]) for r in t["anexo"]] == list(zip(range(1, 31), ANEXO))
    quote = rules["iof"].source(t["anexo_source"])["quote"]
    for d, pct in zip(range(1, 31), ANEXO):
        assert f"{d:02d} {pct:02d}" in quote


@pytest.mark.parametrize("days,pct", [(1, 96), (2, 93), (15, 50), (29, 3), (30, 0), (31, 0)])
def test_iof_by_day_on_the_income_limit(rules, days, pct):
    out = te.iof_due(rules, days, amount=1001.0, gain=1.0)
    assert out["iof"] == pytest.approx(pct / 100 * 1.0)
    assert out["binding"] == ("rendimento" if days < 30 else "prazo")


def test_iof_both_limits(rules):
    # 1% a day on the amount binds when the income is large for the days held
    a = te.iof_due(rules, 1, amount=1000.0, gain=500.0)
    assert a["binding"] == "valor" and a["iof"] == pytest.approx(10.0) and a["income_limit"] == pytest.approx(480.0)
    b = te.iof_due(rules, 1, amount=1001.0, gain=1.0)
    assert b["binding"] == "rendimento" and b["iof"] == pytest.approx(0.96) and b["amount_limit"] == pytest.approx(10.01)
    c = te.iof_due(rules, 29, amount=1000.0, gain=300.0)
    assert c["binding"] == "rendimento" and c["iof"] == pytest.approx(9.0) and c["amount_limit"] == pytest.approx(290.0)


@pytest.mark.parametrize("amount", [1000.0, 990.0])
def test_zero_gain_or_loss_pays_no_iof_and_no_ir(rules, amount):
    ev = te.taxable_event(rules, dt.date(2026, 1, 1), dt.date(2026, 1, 5), amount, 1000.0)
    assert ev["iof"]["iof"] == 0.0 and ev["iof"]["binding"] == "sem_ganho"
    assert ev["ir"]["base"] == 0.0 and ev["ir"]["ir"] == 0.0 and ev["net"] == amount


def test_ir_is_on_the_gain_net_of_iof(rules):
    ev = te.taxable_event(rules, dt.date(2026, 1, 1), dt.date(2026, 1, 11), 1010.0, 1000.0)  # 10 days: 66%
    assert ev["iof"]["iof"] == pytest.approx(6.6)
    assert ev["ir"]["rate_pct"] == 22.5 and ev["ir"]["base"] == pytest.approx(3.4)
    assert ev["ir"]["ir"] == pytest.approx(0.765) and ev["net"] == pytest.approx(1010 - 6.6 - 0.765)


def test_day_zero_is_outside_the_anexo_and_not_computed(rules):
    ev = te.taxable_event(rules, REF, REF, 1001.0, 1000.0)
    assert ev["status"] == te.S_CONDITIONAL and ev["net"] is None and ev["iof"]["iof"] is None


@pytest.mark.parametrize("days,rate", [(30, 22.5), (180, 22.5), (181, 20.0), (360, 20.0), (361, 17.5), (720, 17.5),
                                       (721, 15.0)])
def test_ir_brackets_at_their_boundaries(rules, days, rate):
    start = dt.date(2024, 1, 1)
    ev = te.taxable_event(rules, start, start + dt.timedelta(days=days), 1100.0, 1000.0)
    assert ev["days"] == days and ev["ir"]["rate_pct"] == rate and ev["iof"]["iof"] == 0.0
    assert ev["ir"]["ir"] == pytest.approx(rate / 100 * 100.0)


# ---------------------------------------------------------------------------
# 3. Lot selection: a real cutoff, a fictitious one, primary and secondary, missing data.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("acq,status", [(dt.date(2011, 5, 24), te.S_NO_REGIME), (dt.date(2011, 5, 25), te.S_RESOLVED),
                                        (dt.date(2011, 5, 26), te.S_RESOLVED)])
def test_the_2011_effect_date_splits_lots(rules, acq, status):
    iof = by_tax(te.resolve_lot(rules, "cra", lot(acq), REF))["iof"]
    assert iof["status"] == status and iof["reason"]
    if status == te.S_NO_REGIME:
        assert "cra_iof_aliquota_zero v1" in iof["reason"] and "não atendida" in iof["reason"]


def _scenario(tmp_path: Path) -> Path:
    d = tmp_path / "scenarios"
    d.mkdir()
    data = {
        "schema": te.SCENARIO_SCHEMA, "scenario_id": "corte_ficticio", "hypothetical": True, "instrument": "cri",
        "label": "Cenário fictício de teste",
        "sources": [{"id": "hip", "act": "Hipótese de teste", "article": "nenhum", "url": "https://example.invalid/",
                     "accessed": "2026-12-09", "quote": "parâmetro fictício"}],
        "regimes": [
            {"id": "cri_ir_hipotese", "tax": "ir", "version": 1, "valid_from": CUT.isoformat(), "valid_to": None,
             "events": ["redemption", "coupon"], "conditions": {"acquisition_date_from": CUT.isoformat(),
                                                                "market": ["primario"], "profile": ["pf"]},
             "base": "remuneracao", "rate": 0.05, "cap": None, "transition": None, "source": "hip"},
            {"id": "cri_iof_hipotese", "tax": "iof", "version": 1, "valid_from": CUT.isoformat(), "valid_to": None,
             "events": ["redemption"], "conditions": {"acquisition_date_from": CUT.isoformat(), "market": ["primario"]},
             "base": "valor_resgate_cessao_repactuacao", "rate": 0.01, "cap": None, "transition": None,
             "source": "hip"},
        ],
    }
    (d / "corte.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return d


EVENT = dt.date(2027, 6, 1)


@pytest.mark.parametrize("acq,market,ir_status,ir_hyp,missing", [
    (CUT - dt.timedelta(days=1), "primario", te.S_RESOLVED, False, []),  # before the cutoff: the stock keeps the rule
    (CUT, "primario", te.S_RESOLVED, True, []),  # on the day
    (CUT + dt.timedelta(days=30), "primario", te.S_RESOLVED, True, []),  # after
    (CUT + dt.timedelta(days=30), "secundario", te.S_RESOLVED, False, []),  # a secondary purchase
    (CUT + dt.timedelta(days=30), None, te.S_CONDITIONAL, True, ["market"]),  # market not informed
    (None, "primario", te.S_CONDITIONAL, True, ["acquisition_date"]),  # date not informed
])
def test_research_selection_by_lot(rules, tmp_path, acq, market, ir_status, ir_hyp, missing):
    scen = te.load_scenarios(_scenario(tmp_path))
    res = te.resolve_lot(rules, "cri", lot(acq, market), EVENT, mode=te.MODE_PESQUISA, scenarios=scen)
    ir = by_tax(res)["ir"]
    assert res["hypothesis"] is True
    assert ir["status"] == ir_status and ir["hypothesis"] is ir_hyp and ir["missing"] == missing
    assert ir["regime"] and ir["version"] == 1 and ir["rule_source"] and ir["reason"]
    if ir_hyp:
        assert ir["scenario"] == "corte_ficticio" and ir["reason"].startswith("hipótese de pesquisa (corte_ficticio)")
    if ir_status == te.S_RESOLVED and ir_hyp:
        assert ir["rate_pct"] == 5.0 and ir["exempt"] is False
    if ir_status == te.S_RESOLVED and not ir_hyp:
        assert ir["regime"] == "cri_ir_isencao_pf" and ir["exempt"] is True


# ---------------------------------------------------------------------------
# 4. Gross-up by flow.
# ---------------------------------------------------------------------------

E0 = dt.date(2026, 1, 2)
HOLIDAYS = frozenset({dt.date(2026, 4, 3), dt.date(2026, 4, 21), dt.date(2026, 5, 1), dt.date(2026, 9, 7),
                      dt.date(2026, 10, 12), dt.date(2026, 11, 2), dt.date(2026, 12, 25), dt.date(2027, 1, 1)})


def test_single_payment_reproduces_the_net_yield_and_matches_the_closed_form(rules):
    conv = te.Convention("dc365")
    end = E0 + dt.timedelta(days=730)  # 730 calendar days: above 720, 15%
    flows = [te.Flow(end, 1200.0, 1000.0)]
    eq = te.equivalent_gross_yield(rules, E0, 1000.0, flows, 1000.0, conv)
    assert eq["approximation"] is False and eq["method"] == "fluxo"
    assert abs(eq["comparator_net_yield"] - eq["net_yield"]) <= te.TOLERANCE
    t = 2.0
    net = 1.2 ** (1 / t) - 1
    gross = (1 + 0.2 / (1 - 0.15)) ** (1 / t) - 1  # gain x (1 - 15%) = 200
    assert eq["net_yield"] == pytest.approx(net, abs=1e-12)
    assert eq["gross_equivalent_yield"] == pytest.approx(gross, abs=1e-9)


def test_coupons_and_amortizations_reproduce_the_net_yield_in_du252(rules):
    conv = te.Convention("du252", HOLIDAYS)
    flows = [te.Flow(dt.date(2026, 7, 2), 55.0, 0.0), te.Flow(dt.date(2027, 1, 4), 55.0 + 400.0, 400.0),
             te.Flow(dt.date(2027, 7, 2), 33.0 + 300.0, 300.0), te.Flow(dt.date(2028, 1, 3), 16.5 + 300.0, 300.0)]
    eq = te.equivalent_gross_yield(rules, E0, 980.0, flows, 1000.0, conv)  # bought below par
    assert eq["convention"] == "du252" and eq["n_flows"] == 4
    assert abs(eq["comparator_net_yield"] - eq["net_yield"]) <= te.TOLERANCE
    again = te.comparator_net_yield(rules, E0, 980.0, flows, 1000.0, eq["gross_equivalent_yield"], conv)
    assert abs(again - eq["net_yield"]) <= te.TOLERANCE
    assert eq["gross_equivalent_yield"] > eq["net_yield"]


@pytest.mark.parametrize("form,index_rate", [("indice_mais", 0.045), ("pct_indice", 0.1265)])
def test_breakeven_spread_equalizes_net_yields(rules, form, index_rate):
    conv = te.Convention("du252", HOLIDAYS)
    flows = [te.Flow(dt.date(2026, 12, 30), 70.0, 0.0), te.Flow(dt.date(2028, 1, 3), 1070.0, 1000.0)]
    eq = te.equivalent_gross_yield(rules, E0, 1000.0, flows, 1000.0, conv)
    be = te.breakeven_spread(eq, index_rate, form)
    y = te.yield_from_spread(index_rate, be["breakeven_spread"], form)
    assert y == pytest.approx(eq["gross_equivalent_yield"], abs=1e-12)
    net = te.comparator_net_yield(rules, E0, 1000.0, flows, 1000.0, y, conv)
    assert abs(net - eq["net_yield"]) <= te.TOLERANCE


def test_the_fiscal_term_is_calendar_days_whatever_the_indexer_convention(rules):
    conv = te.Convention("du252", HOLIDAYS)
    flows = [te.Flow(E0 + dt.timedelta(days=181), 1050.0, 1000.0)]  # fewer than 181 business days
    assert conv.years(E0, flows[0].date) * 252 < 181
    cf = te.comparator_flows(E0, 1000.0, flows, 1000.0, 0.10, conv)
    (_, net), = te.comparator_after_tax(rules, E0, cf)
    assert net == pytest.approx(1000.0 + cf[0]["coupon"] * (1 - 0.20))  # 181 days: 20%, not 22.5%


def test_the_cost_is_all_at_entry_and_principal_at_par_has_no_gain(rules):
    conv = te.Convention("dc365")
    flows = [te.Flow(dt.date(2027, 1, 2), 500.0, 500.0), te.Flow(dt.date(2028, 1, 2), 500.0, 500.0)]
    cf = te.comparator_flows(E0, 950.0, flows, 1000.0, 0.0, conv)
    assert [c["amortization"] for c in cf] == [475.0, 475.0] and all(c["coupon"] == 0.0 for c in cf)
    after = te.comparator_after_tax(rules, E0, cf)
    assert [n for _, n in after] == [475.0, 475.0]  # no gain, no tax


def test_flows_that_do_not_add_up_are_refused(rules):
    with pytest.raises(ValueError):
        te.equivalent_gross_yield(rules, E0, 1000.0, [te.Flow(dt.date(2027, 1, 2), 1100.0, 900.0)], 1000.0,
                                  te.Convention("dc365"))


# ---------------------------------------------------------------------------
# 5. Research scenarios stay out of the default mode.
# ---------------------------------------------------------------------------


def test_default_mode_ignores_scenarios_even_after_their_date(rules, tmp_path):
    scen = te.load_scenarios(_scenario(tmp_path))
    far = dt.date(2035, 1, 1)
    res = te.resolve_lot(rules, "cri", lot(CUT + dt.timedelta(days=10), "primario"), far, scenarios=scen)
    assert res["mode"] == te.MODE_VIGENTE and res["hypothesis"] is False
    assert all(r["hypothesis"] is False and r["scenario"] is None for r in res["results"])
    assert by_tax(res)["ir"]["regime"] == "cri_ir_isencao_pf"


def test_research_needs_an_explicit_option(rules):
    with pytest.raises(ValueError):
        te.resolve_lot(rules, "cri", lot(REF), REF, mode=te.MODE_PESQUISA)
    with pytest.raises(ValueError):
        te.load_scenarios(RULES_DIR)


def test_a_scenario_in_the_registry_is_refused(tmp_path):
    for f in RULES_DIR.glob("*.yaml"):
        shutil.copy(f, tmp_path / f.name)
    d = yaml.safe_load((tmp_path / "cri.yaml").read_text(encoding="utf-8"))
    d["hypothetical"] = True
    (tmp_path / "cri.yaml").write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValueError, match="research scenario"):
        load_rules(tmp_path)


def test_research_leaves_default_results_rules_and_files_unchanged(rules, tmp_path):
    shas = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in RULES_DIR.glob("*.yaml")}
    snapshot = copy.deepcopy({k: v.data for k, v in rules.items()})
    the_lot = lot(CUT + dt.timedelta(days=10), "primario")
    before = te.resolve_lot(rules, "cri", the_lot, EVENT)
    hyp = te.resolve_lot(rules, "cri", the_lot, EVENT, mode=te.MODE_PESQUISA,
                         scenarios=te.load_scenarios(_scenario(tmp_path)))
    assert by_tax(hyp)["ir"]["hypothesis"] is True and by_tax(hyp)["ir"]["rate_pct"] == 5.0
    after = te.resolve_lot(rules, "cri", the_lot, EVENT)
    assert before == after and by_tax(after)["ir"]["exempt"] is True
    assert {k: v.data for k, v in rules.items()} == snapshot
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in RULES_DIR.glob("*.yaml")} == shas


# ---------------------------------------------------------------------------
# 6. PL 6.155/2026 (#1371): a research scenario, never a rule in force. The bill is not law; the scenario lives in a
#    test fixture directory, out of the registry, and runs only in pesquisa.
# ---------------------------------------------------------------------------

PL_DIR = Path(__file__).parent / "fixtures" / "portfolio" / "tax_scenarios" / "pl_6155_2026"
PL_INSTRUMENTS = {"cri", "cra", "lci", "lca", "lig"}  # LIG since #1373, once lig.yaml was in the registry
PL_EVENT = dt.date(2027, 6, 1)
NOTE = Path(__file__).resolve().parents[1] / "docs" / "reference" / "research" / "tax-rules-by-instrument.md"


@pytest.fixture(scope="module")
def pl():
    return te.load_scenarios(PL_DIR)


def pl_lot(issue, settle, acq=None, market=None):
    return te.Lot(acquisition_date=acq, issue_date=issue, market=market, profile="pf", settlement_date=settle)


@pytest.mark.parametrize("inst", ["cri", "cra"])
@pytest.mark.parametrize("on", [dt.date(2027, 1, 1), PL_EVENT, dt.date(2035, 1, 1)])
def test_pl6155_default_mode_keeps_cri_cra_exempt_after_2027(rules, pl, inst, on):
    new = pl_lot(dt.date(2027, 2, 1), dt.date(2027, 2, 1), dt.date(2027, 2, 1), "primario")
    for kw in ({}, {"scenarios": pl}):
        res = te.resolve_lot(rules, inst, new, on, **kw)
        ir, iof = by_tax(res)["ir"], by_tax(res)["iof"]
        assert res["mode"] == te.MODE_VIGENTE and res["hypothesis"] is False
        assert ir["regime"] == f"{inst}_ir_isencao_pf" and ir["exempt"] is True and ir["rate_pct"] == 0.0
        assert iof["rate_pct"] == 0.0 and not ir["hypothesis"] and not iof["hypothesis"]


@pytest.mark.parametrize("inst", sorted(PL_INSTRUMENTS))
@pytest.mark.parametrize("issue,settle,acq,market,status,rate,regime_tail,missing", [
    # issued and paid in by 2026-12-31: exempt, also when bought later on the secondary market
    (dt.date(2026, 6, 1), dt.date(2026, 6, 15), None, None, te.S_RESOLVED, 0.0, "estoque_isento", []),
    (dt.date(2026, 12, 31), dt.date(2026, 12, 31), None, None, te.S_RESOLVED, 0.0, "estoque_isento", []),
    (dt.date(2026, 6, 1), dt.date(2026, 6, 15), dt.date(2027, 3, 1), "secundario", te.S_RESOLVED, 0.0,
     "estoque_isento", []),
    # issued in 2026, paid in on 2027-01-04: 5%
    (dt.date(2026, 12, 20), dt.date(2027, 1, 4), None, None, te.S_RESOLVED, 5.0, "5pct_integralizacao", []),
    # issued on 2027-01-01: 5%, even without the paid-in date (the issue date already decides)
    (dt.date(2027, 1, 1), None, None, None, te.S_RESOLVED, 5.0, "5pct_emissao", []),
    # issued in 2026 without the paid-in date: conditional, naming the missing field
    (dt.date(2026, 6, 1), None, None, None, te.S_CONDITIONAL, None, "estoque_isento", ["settlement_date"]),
    (None, None, None, None, te.S_CONDITIONAL, None, "estoque_isento", ["issue_date", "settlement_date"]),
])
def test_pl6155_research_cutoff_by_issue_and_settlement(rules, pl, inst, issue, settle, acq, market, status, rate,
                                                        regime_tail, missing):
    res = te.resolve_lot(rules, inst, pl_lot(issue, settle, acq, market), PL_EVENT, mode=te.MODE_PESQUISA,
                         scenarios=pl)
    ir = by_tax(res)["ir"]
    sid = f"pl_6155_2026_camara_{inst}"
    assert res["hypothesis"] is True and ir["hypothesis"] is True and ir["scenario"] == sid
    assert ir["status"] == status and ir["rate_pct"] == rate and ir["missing"] == missing
    assert ir["regime"] == f"{inst}_ir_pl6155_{regime_tail}"
    assert ir["rules_version"] == "PL 6.155/2026, texto da Câmara de 09/12/2026"
    assert ir["reason"].startswith(f"hipótese de pesquisa ({sid})")
    if status == te.S_CONDITIONAL:
        assert "data de integralização" in ir["reason"]
    else:
        assert ir["exempt"] is (rate == 0.0)


def test_pl6155_research_before_2027_and_iof_fall_back_to_the_registry(rules, pl):
    new = pl_lot(dt.date(2026, 12, 20), dt.date(2027, 1, 4), dt.date(2026, 12, 20), "primario")
    early = by_tax(te.resolve_lot(rules, "cri", new, dt.date(2026, 12, 31), mode=te.MODE_PESQUISA, scenarios=pl))
    assert early["ir"]["hypothesis"] is False and early["ir"]["regime"] == "cri_ir_isencao_pf"
    late = by_tax(te.resolve_lot(rules, "cri", new, PL_EVENT, mode=te.MODE_PESQUISA, scenarios=pl))
    assert late["ir"]["rate_pct"] == 5.0 and late["iof"]["hypothesis"] is False and late["iof"]["rate_pct"] == 0.0


def test_pl6155_leaves_other_instruments_alone(rules, pl):
    assert {s.instrument for s in pl} == PL_INSTRUMENTS
    for name in ("debenture_incentivized", "lh", "lcd", "cpr", "cdca", "cda", "wa", "fii"):
        assert not any(s.instrument == name for s in pl)
    the_lot = pl_lot(dt.date(2027, 2, 1), dt.date(2027, 2, 1), dt.date(2027, 2, 1), "primario")
    for name in ("debenture_incentivized", "fii", "cdb"):
        vig = te.resolve_lot(rules, name, the_lot, PL_EVENT)
        hyp = te.resolve_lot(rules, name, the_lot, PL_EVENT, mode=te.MODE_PESQUISA, scenarios=pl)
        assert hyp["results"] == vig["results"]


# ---------------------------------------------------------------------------
# 6b. LIG (#1373): IR exempt for an individual in the default mode (Lei 13.097/2015, art. 90, I), and the PL
#    6.155/2026 scenario like LCI and LCA in pesquisa.
# ---------------------------------------------------------------------------

LIG_URL = "https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2015/lei/l13097.htm"


@pytest.mark.parametrize("on", [REF, dt.date(2027, 1, 1), PL_EVENT, dt.date(2035, 1, 1)])
@pytest.mark.parametrize("event", te.EVENTS)
def test_lig_pf_is_ir_exempt_in_the_default_mode_with_article_quote_and_url(rules, pl, on, event):
    the_lot = pl_lot(dt.date(2027, 2, 1), dt.date(2027, 2, 1), dt.date(2027, 2, 1), "primario")
    for kw in ({}, {"scenarios": pl}):  # the default mode ignores scenarios
        res = te.resolve_lot(rules, "lig", the_lot, on, event, **kw)
        ir, iof = by_tax(res)["ir"], by_tax(res)["iof"]
        assert res["mode"] == te.MODE_VIGENTE and res["hypothesis"] is False and ir["hypothesis"] is False
        assert ir["status"] == te.S_RESOLVED and ir["exempt"] is True and ir["rate_pct"] == 0.0
        assert ir["regime"] == "lig_ir_isencao_pf" and ir["version"] == 1
        assert ir["rules_file"] == "src/portfolio/rules/tax/lig.yaml"
        assert ir["article"] == "Lei 13.097/2015, art. 90, I"
        assert ir["rule_source"]["url"] == LIG_URL
        assert "pessoa física residente no país" in ir["rule_source"]["quote"]
        # IOF on LIG: the decree does not name it (#1402), so no regime is claimed
        assert iof["status"] == te.S_NO_REGIME and iof["rate_pct"] is None


def test_lig_exemption_needs_the_profile_and_starts_with_the_law(rules):
    no_profile = te.resolve(rules, "lig", "ir", lot(dt.date(2020, 1, 1), profile=None), REF)
    assert no_profile["status"] == te.S_CONDITIONAL and no_profile["missing"] == ["profile"]
    before = te.resolve(rules, "lig", "ir", lot(dt.date(2014, 1, 1)), dt.date(2015, 1, 19))
    assert before["status"] == te.S_NO_REGIME
    first_day = te.resolve(rules, "lig", "ir", lot(dt.date(2015, 1, 20)), dt.date(2015, 1, 20))
    assert first_day["status"] == te.S_RESOLVED and first_day["exempt"] is True


def test_lig_research_follows_the_pl_like_lci_and_lca_and_falls_back_before_2027(rules, pl):
    sc = next(s for s in pl if s.instrument == "lig")
    lca = next(s for s in pl if s.instrument == "lca")
    strip = lambda rs: [{k: v for k, v in r.items() if k != "id"} for r in rs]  # noqa: E731
    assert strip(sc.data["regimes"]) == strip(lca.data["regimes"]) and sc.data["sources"] == lca.data["sources"]
    new = pl_lot(dt.date(2026, 12, 20), dt.date(2027, 1, 4), dt.date(2026, 12, 20), "primario")
    early = by_tax(te.resolve_lot(rules, "lig", new, dt.date(2026, 12, 31), mode=te.MODE_PESQUISA, scenarios=pl))
    assert early["ir"]["hypothesis"] is False and early["ir"]["regime"] == "lig_ir_isencao_pf"
    late = by_tax(te.resolve_lot(rules, "lig", new, PL_EVENT, mode=te.MODE_PESQUISA, scenarios=pl))
    assert late["ir"]["hypothesis"] is True and late["ir"]["rate_pct"] == 5.0
    assert late["iof"]["hypothesis"] is False and late["iof"]["status"] == te.S_NO_REGIME


def test_adding_lig_leaves_the_default_mode_of_every_other_instrument_alone(rules, tmp_path):
    for f in RULES_DIR.glob("*.yaml"):
        if f.name != "lig.yaml":
            shutil.copy(f, tmp_path / f.name)
    without = load_rules(tmp_path)
    assert set(rules) - set(without) == {"lig"}
    the_lot = pl_lot(dt.date(2027, 2, 1), dt.date(2027, 2, 1), dt.date(2020, 1, 1), "primario")
    for name in without:
        if name in ("iof", "person"):
            continue
        for on in (REF, PL_EVENT):
            assert te.resolve_lot(rules, name, the_lot, on) == te.resolve_lot(without, name, the_lot, on)


def test_pl6155_scenario_is_marked_as_a_bill_and_the_note_records_the_cutoff_dispute(pl):
    note = NOTE.read_text(encoding="utf-8")
    flat = " ".join(note.split())
    assert PL_DIR.resolve() != RULES_DIR.resolve() and RULES_DIR.resolve() not in PL_DIR.resolve().parents
    for s in pl:
        assert s.data["hypothetical"] is True and s.data["version"] == "PL 6.155/2026, texto da Câmara de 09/12/2026"
        assert s.label.startswith("Hipótese: PL 6.155/2026")
        for src in s.data["sources"]:
            assert "PL 6.155/2026, texto da Câmara de 09/12/2026" in src["act"] and "não lei" in src["act"]
            assert " ".join(src["quote"].split()) in flat and src["url"] in note
    assert "emitidos até a publicação da lei" in flat and "emitidos e integralizados" in flat
    assert "PL 6.155/2026" in note and "not law" in flat


# ---------------------------------------------------------------------------
# 7. LCI and LCA (#1374): versioned IR regimes in the registry, so an individual's lot is exempt in the default mode
#    and, in pesquisa, wherever the PL 6.155/2026 scenario does not decide (before 2027).
# ---------------------------------------------------------------------------

LCI_LCA_LAW = {"lci": "Lei 11.033/2004, art. 3º, II", "lca": "Lei 11.033/2004, art. 3º, IV (redação da Lei 11.311/2006)"}
LCI_LCA_RULES_VERSION = {"lci": 3, "lca": 3}  # lca.yaml 3: IOF zero rate (#1384); lci.yaml 3: IOF Anexo (#1402)


def _assert_registry_exempt(ir, inst):
    assert ir["status"] == te.S_RESOLVED and ir["exempt"] is True and ir["rate_pct"] == 0.0
    assert ir["regime"] == f"{inst}_ir_isencao_pf" and ir["version"] == 1
    assert ir["rules_version"] == LCI_LCA_RULES_VERSION[inst]
    assert ir["rules_file"] == f"src/portfolio/rules/tax/{inst}.yaml" and ir["article"] == LCI_LCA_LAW[inst]
    assert ir["rule_source"]["url"].startswith("https://www.planalto.gov.br/") and ir["rule_source"]["quote"]
    assert ir["hypothesis"] is False and ir["scenario"] is None
    assert ir["reason"].startswith(f"isento: regime {inst}_ir_isencao_pf v1 em vigor em")


@pytest.mark.parametrize("inst", ["lci", "lca"])
@pytest.mark.parametrize("on", [REF, dt.date(2026, 12, 31), PL_EVENT, dt.date(2035, 1, 1)])
@pytest.mark.parametrize("event", te.EVENTS)
def test_lci_lca_pf_ir_exempt_in_default_mode(rules, pl, inst, on, event):
    new = pl_lot(dt.date(2027, 2, 1), dt.date(2027, 2, 1), dt.date(2027, 2, 1), "primario")
    for kw in ({}, {"scenarios": pl}):  # scenarios are ignored outside pesquisa
        res = te.resolve_lot(rules, inst, new, on, event, **kw)
        assert res["mode"] == te.MODE_VIGENTE and res["hypothesis"] is False
        _assert_registry_exempt(by_tax(res)["ir"], inst)


@pytest.mark.parametrize("inst", ["lci", "lca"])
@pytest.mark.parametrize("on", [REF, dt.date(2026, 12, 31)])
def test_lci_lca_pf_research_mode_before_the_cutoff_falls_back_to_the_registry(rules, pl, inst, on):
    new = pl_lot(dt.date(2026, 12, 20), dt.date(2027, 1, 4), dt.date(2026, 12, 20), "primario")
    res = te.resolve_lot(rules, inst, new, on, mode=te.MODE_PESQUISA, scenarios=pl)
    assert res["hypothesis"] is True
    _assert_registry_exempt(by_tax(res)["ir"], inst)


@pytest.mark.parametrize("inst", ["lci", "lca"])
def test_lci_lca_regime_is_only_for_an_individual(rules, inst):
    pj = by_tax(te.resolve_lot(rules, inst, lot(REF, profile="pj"), REF))["ir"]
    assert pj["status"] == te.S_NO_REGIME and f"{inst}_ir_isencao_pf v1" in pj["reason"]
    unknown = by_tax(te.resolve_lot(rules, inst, lot(REF, profile=None), REF))["ir"]
    assert unknown["status"] == te.S_CONDITIONAL and unknown["missing"] == ["profile"]


# ---------------------------------------------------------------------------
# 8. LCA IOF (#1384): the zero rate of Decreto 6.306/2007, art. 32, § 2º, V, versioned like CRA's, so the report no
#    longer says "nenhum regime registrado" next to "IOF à alíquota zero".
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("acq", [dt.date(2011, 5, 25), dt.date(2020, 1, 1), dt.date(2026, 12, 1)])
@pytest.mark.parametrize("event", te.EVENTS)
def test_lca_iof_is_the_zero_rate_of_art32_p2_v_with_its_source(rules, acq, event):
    iof = by_tax(te.resolve_lot(rules, "lca", lot(acq), REF, event))["iof"]
    assert iof["status"] == te.S_RESOLVED and iof["rate_pct"] == 0.0 and iof["exempt"] is False
    assert iof["regime"] == "lca_iof_aliquota_zero" and iof["version"] == 1 and iof["rules_version"] == 3
    assert iof["rules_file"] == "src/portfolio/rules/tax/lca.yaml" and iof["hypothesis"] is False
    assert iof["article"] == "Decreto 6.306/2007 (texto compilado), art. 32, § 2º, V (redação do Decreto 7.487/2011)"
    src = iof["rule_source"]
    assert src["url"] == "https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2007/decreto/d6306compilado.htm"
    assert "alíquota zero" in src["quote"] and "Letra de Crédito do Agronegócio - LCA" in src["quote"]
    assert iof["transition_rule_source"]["act"] == "Decreto 7.487/2011"
    assert iof["reason"].startswith("alíquota 0%: regime lca_iof_aliquota_zero v1 em vigor em")


def test_lca_iof_before_decreto_7487_or_without_a_date_is_not_claimed(rules):
    before = by_tax(te.resolve_lot(rules, "lca", lot(dt.date(2011, 5, 24)), REF))["iof"]
    assert before["status"] == te.S_NO_REGIME and before["rate_pct"] is None
    assert "lca_iof_aliquota_zero v1" in before["reason"] and "não atendida" in before["reason"]
    no_date = by_tax(te.resolve_lot(rules, "lca", lot(None), REF))["iof"]
    assert no_date["status"] == te.S_CONDITIONAL and no_date["missing"] == ["acquisition_date"]
    assert no_date["rate_pct"] is None and no_date["regime"] == "lca_iof_aliquota_zero"


def _iof_items(inst, acq):
    p = Position(line_no=1, source_row=1, linha_extrato=f"{inst.upper()} X", tipo=inst.upper(), codigo=None,
                 quantidade=None, preco_unitario=None, valor=Decimal("50000"), data_posicao=REF, vencimento=None,
                 taxa_texto=None, estrategia_corretora=None, classe_corretora=None, data_aplicacao=acq)
    tax = compute_tax([LineId(p)], {"lines": []}, {"lines": []}, REF)
    sec = render._tax_section({"tax": adapt._tax_view({"tax": tax})})
    items = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", x)).split()) for x in re.findall(r"<li>(.*?)</li>", sec)]
    return tax["lines"][0], sec, [t for t in items if "IOF" in t]


def test_the_lca_report_shows_one_iof_line_the_zero_rate_with_its_source():
    _, sec, iof = _iof_items("lca", dt.date(2020, 1, 1))
    assert "nenhum regime registrado" not in html.unescape(sec)
    assert len(iof) == 1
    assert iof[0].startswith("L1 IOF: alíquota 0%: regime lca_iof_aliquota_zero v1")
    assert "Decreto 6.306/2007 (texto compilado), art. 32, § 2º, V (redação do Decreto 7.487/2011)" in iof[0]


# ---------------------------------------------------------------------------
# 9. One IOF line inside 30 days (#1396): where the instrument's versioned IOF regime decides the lot, the legacy
#    30-day IOF block steps aside, so the line shows only the regime's IOF, with its article and source.
# ---------------------------------------------------------------------------

IOF_INCISO = {"lca": "V (redação do Decreto 7.487/2011)", "cri": "VI", "cra": "V"}


@pytest.mark.parametrize("inst", ["lca", "cri", "cra"])
def test_a_lot_held_10_days_shows_exactly_one_iof_line_from_its_versioned_regime(inst):
    ln, _, iof = _iof_items(inst, REF - dt.timedelta(days=10))
    assert ln["holding"]["days_held"] == 10
    assert ln["iof"] is None
    assert len(iof) == 1, iof
    assert iof[0].startswith(f"L1 IOF: alíquota 0%: regime {inst}_iof_aliquota_zero v1")
    assert f"Decreto 6.306/2007 (texto compilado), art. 32, § 2º, {IOF_INCISO[inst]}" in iof[0]
    res = by_tax(ln["regime"])["iof"]
    assert res["status"] == te.S_RESOLVED and res["rate_pct"] == 0.0
    assert res["rule_source"]["rules_file"] == f"src/portfolio/rules/tax/{inst}.yaml"
    assert res["rule_source"]["url"].startswith("https://www.planalto.gov.br/") and res["rule_source"]["quote"]


@pytest.mark.parametrize("inst", ["lca", "cri", "cra"])
@pytest.mark.parametrize("days", [30, 31, 400])
def test_a_lot_held_30_days_or_more_has_no_iof_block_line(inst, days):
    ln, sec, iof = _iof_items(inst, REF - dt.timedelta(days=days))
    assert ln["iof"] is None
    assert "<h3>IOF</h3>" not in sec
    assert len(iof) == 1 and iof[0].startswith(f"L1 IOF: alíquota 0%: regime {inst}_iof_aliquota_zero v1")


# ---------------------------------------------------------------------------
# 10. LCI and LIG IOF (#1402). LCI: the 30-day table of Decreto 6.306/2007, art. 32, caput, § 1º, I and Anexo, versioned
#     from 2011-05-25 (Decreto 7.487/2011, art. 2º), so a lot under 30 days shows one IOF line. LIG: the decree does not
#     name it, so no IOF regime is claimed and the lot stays unresolved.
# ---------------------------------------------------------------------------

D6306C = "https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2007/decreto/d6306compilado.htm"
LCI_IOF_ARTICLE = "Decreto 6.306/2007 (texto compilado), art. 32, caput e § 1º, I (redação do Decreto 7.487/2011) e Anexo"


@pytest.mark.parametrize("days", [1, 10, 29, 30, 31, 400])
@pytest.mark.parametrize("event", ["redemption", "assignment", "repricing"])
def test_lci_iof_is_the_anexo_for_the_days_held_with_its_source(rules, days, event):
    iof = by_tax(te.resolve_lot(rules, "lci", lot(REF - dt.timedelta(days=days)), REF, event))["iof"]
    assert iof["status"] == te.S_RESOLVED and iof["regime"] == "lci_iof_tabela_anexo" and iof["version"] == 1
    assert iof["rules_file"] == "src/portfolio/rules/tax/lci.yaml" and iof["rules_version"] == 3
    assert iof["article"] == LCI_IOF_ARTICLE and iof["hypothesis"] is False and iof["days_held"] == days
    src = iof["rule_source"]
    assert src["url"] == D6306C and "um por cento ao dia" in src["quote"] and "mercado de renda fixa" in src["quote"]
    assert iof["anexo_rule_source"]["rules_file"] == "src/portfolio/rules/tax/iof.yaml"
    assert iof["anexo_article"] == "Decreto 6.306/2007 (texto compilado), Anexo"
    assert iof["transition_rule_source"]["act"] == "Decreto 7.487/2011" and iof["daily_rate_pct"] == 1.0
    if days < 30:
        assert iof["rate_pct"] is None and iof["income_limit_pct"] == ANEXO[days - 1]
        assert iof["reason"].startswith(f"1% ao dia sobre o valor, limitado a {ANEXO[days - 1]}% do rendimento "
                                        f"(Anexo, dia {days}): regime lci_iof_tabela_anexo v1 em vigor em")
    else:
        assert iof["rate_pct"] == 0.0 and iof["income_limit_pct"] == 0
        assert iof["reason"].startswith(f"alíquota 0%: {days} dias, a partir do dia 30 o limite do Anexo é 0%")


def test_lci_iof_claims_nothing_on_a_coupon_the_caput_does_not_name(rules):
    iof = by_tax(te.resolve_lot(rules, "lci", lot(REF - dt.timedelta(days=10)), REF, "coupon"))["iof"]
    assert iof["status"] == te.S_NO_REGIME and iof["rate_pct"] is None


def test_lci_iof_without_a_usable_date_is_not_decided(rules):
    before = by_tax(te.resolve_lot(rules, "lci", lot(dt.date(2011, 5, 24)), REF))["iof"]
    assert before["status"] == te.S_NO_REGIME and before["rate_pct"] is None
    assert "lci_iof_tabela_anexo v1" in before["reason"] and "não atendida" in before["reason"]
    no_date = by_tax(te.resolve_lot(rules, "lci", lot(None), REF))["iof"]
    assert no_date["status"] == te.S_CONDITIONAL and no_date["missing"] == ["acquisition_date"]
    same_day = by_tax(te.resolve_lot(rules, "lci", lot(REF), REF))["iof"]
    assert same_day["status"] == te.S_CONDITIONAL and same_day["rate_pct"] is None
    assert same_day["income_limit_pct"] is None and "fora do Anexo" in same_day["reason"]


def test_lci_lot_held_10_days_shows_exactly_one_iof_line_with_its_article():
    ln, sec, iof = _iof_items("lci", REF - dt.timedelta(days=10))
    assert ln["holding"]["days_held"] == 10 and ln["iof"] is None
    assert "nenhum regime registrado" not in html.unescape(sec) and "<h3>IOF</h3>" not in sec
    assert len(iof) == 1, iof
    assert iof[0].startswith("L1 IOF: 1% ao dia sobre o valor, limitado a 66% do rendimento (Anexo, dia 10): "
                             "regime lci_iof_tabela_anexo v1")
    assert LCI_IOF_ARTICLE in iof[0]


@pytest.mark.parametrize("days", [30, 31])
def test_lci_lot_held_30_days_or_more_shows_one_zero_iof_line(days):
    ln, sec, iof = _iof_items("lci", REF - dt.timedelta(days=days))
    assert ln["iof"] is None and "<h3>IOF</h3>" not in sec
    assert len(iof) == 1 and iof[0].startswith(f"L1 IOF: alíquota 0%: {days} dias")


@pytest.mark.parametrize("days", [10, 30, 31])
def test_lig_iof_stays_unresolved_because_the_decree_does_not_name_it(rules, days):
    iof = by_tax(te.resolve_lot(rules, "lig", lot(REF - dt.timedelta(days=days)), REF))["iof"]
    assert iof["status"] == te.S_NO_REGIME and iof["rate_pct"] is None and iof["regime"] is None
    assert iof["reason"] == "nenhum regime registrado se aplica ao lote"
    lig = rules["lig"].data
    assert lig["iof"]["rule"] == "not_verified" and not [r for r in lig["regimes"] if r["tax"] == "iof"]
    assert any("IOF da LIG" in n and "2026-12-11" in n and "§ 1º, I" in n for n in lig["not_verified"])


@pytest.mark.parametrize("bad,msg", [
    ({"tax": "ir"}, "only {table: iof_30_day_table} for IOF"),
    ({"rate": {"table": "other"}}, "only {table: iof_30_day_table} for IOF"),
    ({"conditions": {"profile": ["pf"]}}, "has no acquisition_date_from"),
    ({"rate": "1%"}, "rate '1%'"),
])
def test_a_table_rate_regime_is_checked(rules, bad, msg):
    reg = {**copy.deepcopy(next(r for r in rules["lci"].data["regimes"] if r["tax"] == "iof")), **bad}
    with pytest.raises(ValueError, match=re.escape(msg)):
        te.check_regimes("x.yaml", [reg], {"d6306c_art32_caput_p1_i", "d7487_art2"})
