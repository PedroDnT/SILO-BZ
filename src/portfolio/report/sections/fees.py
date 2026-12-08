"""Fees: the fee per line, the totals, the comparison with peers and the cost headline."""

from __future__ import annotations

from src.portfolio.report import charts
from src.portfolio.report.sections._html import _table, e, v
from src.portfolio.report.sections._view import _line_ids, _prov
from src.portfolio.sections import reason_text


FEES_BASIS = (
    "taxa de administração divulgada (Extrato CVM, lâmina, cad_fi, nessa ordem); a estimativa do balancete "
    "fica em campo à parte, rotulada 'estimativa, não divulgada', e nunca substitui a taxa divulgada"
)


def _fee_line_view(line_no: int, f: dict, names: dict[int, str]) -> dict:
    d = f.get("disclosed") or {}
    h = f.get("headline") or {}
    e = f.get("estimate") or {}
    x = f.get("expense_ratio") or {}
    lb = f.get("lamina_beside") or {}
    xb = f.get("extrato_beside") or {}
    sf = f.get("scale_flag") or {}
    etf = h if h.get("kind") == "etf_site" else {}
    # engine 1.6 (catalog v57): the ETF's cotistas and PL, read from etf_site (not the headline), so they show whatever the
    # fee's state: a fee to check, or a CVM source first. Descriptive: never a fee, never summed.
    es = f.get("etf_site") or {}
    has_facts = es.get("nr_cotistas") is not None or es.get("pl_brl") is not None
    out = {
        "line_id": f"L{line_no}",
        "cnpj": f.get("cnpj"),
        "fund_name": f.get("fund_name") or names.get(line_no),
        "fee_status": f.get("fee_status"),
        "label": f.get("fee_status"),
        "reason": reason_text(f.get("reason_code")) if f.get("reason_code") else f.get("reason"),
        # engine 1.5: a newer lâmina's fee is the headline and a cost (summed, still to check); an ETF's fee from
        # etfsbrasil.com.br is the headline when no CVM source has one, with its own origin label (never "CVM")
        "disclosed_pct_year": h.get("rate_pct_year") if h.get("kind") in ("fixa", "lamina_mais_recente", "etf_site") else None,
        "disclosed_min_pct_year": h.get("rate_min_pct_year"),
        "disclosed_max_pct_year": h.get("rate_max_pct_year"),
        "disclosed_brl_year": h.get("per_year_brl"),
        "disclosed_origin": d.get("origin") or etf.get("origin"),
        "disclosed_origin_label": d.get("origin_label") or etf.get("origin_label"),
        "disclosed_as_of": d.get("as_of") or etf.get("as_of"),
        "disclosed_age_months": d.get("age_months"),
        "disclosed_stale": d.get("stale"),
        "disclosed_stale_label": d.get("stale_label"),
        "disclosed_scope_label": d.get("scope_label"),
        "filed_zero_label": d.get("filed_zero_label"),
        "filed_zero_pct": h.get("filed_pct_year") if h.get("kind") == "zero_informado" else None,
        "needs_manual_check": f.get("needs_manual_check"),
        "implausible_label": d.get("implausible_label"),
        "implausible_raw": d.get("adm_filed_raw") if d.get("implausible_filed") else None,
        # engine 1.4 (catalog v55, #552): the other document's fee beside the headline, as filed, never summed
        "fee_resolution": f.get("fee_resolution"),
        "lamina_newer_label": h.get("basis") if h.get("kind") == "lamina_mais_recente" else None,
        "sources_differ_label": h.get("sources_differ_label"),
        "etf_ticker": etf.get("ticker"),
        "etf_site_label": etf.get("basis"),
        "etf_site_check_label": etf.get("check_label"),
        "etf_site_raw": etf.get("filed_pct_year") if etf.get("check_label") else None,
        "etf_site_nr_cotistas": es.get("nr_cotistas"),
        "etf_site_pl_brl": es.get("pl_brl"),
        "etf_site_as_of": es.get("as_of") if has_facts else None,
        "etf_facts_label": es.get("facts_label") if has_facts else None,
        "lamina_beside_label": lb.get("label"),
        "lamina_beside_check_label": lb.get("check_label"),
        "lamina_beside_pct_year": lb.get("lamina_pct_year"),
        "lamina_beside_min_pct_year": lb.get("lamina_min_pct_year"),
        "lamina_beside_max_pct_year": lb.get("lamina_max_pct_year"),
        "lamina_beside_as_of": lb.get("as_of"),
        "lamina_beside_age_months": lb.get("age_months"),
        "lamina_beside_stale_label": lb.get("stale_label"),
        "extrato_beside_label": xb.get("label"),
        "extrato_beside_value": xb.get("filed_value"),
        "extrato_beside_as_of": xb.get("as_of"),
        "scale_flag_label": sf.get("label"),
        "scale_factor": sf.get("factor"),
        "extrato_lamina_ratio": sf.get("extrato_lamina_ratio"),
        "perf_as_filed": d.get("perf_as_filed"),
        "terms_as_filed": d.get("terms_as_filed"),
        "estimate_label": e.get("label"),
        "estimated_pct_year": e.get("adm_pct_year"),
        "estimated_brl_year": e.get("adm_per_year_brl"),
        "estimate_available": e.get("available"),
        "month": e.get("month"),
        "expense_ratio_pct": x.get("declared_pct"),
        "expense_ratio_period_from": (x.get("period") or {}).get("from"),
        "expense_ratio_period_to": (x.get("period") or {}).get("to"),
        "expense_ratio_note": x.get("note"),
        "findings": [
            {k: fi.get(k) for k in ("kind", "level", "text", "disclosed_pct_year", "estimate_pct_year", "difference_pp", "age_months", "raw_value",
                                    "lamina_pct_year", "factor", "extrato_lamina_ratio")
             if fi.get(k) is not None}
            for fi in f.get("findings") or []
        ],
        "provenance": _prov(f.get("position_value_source") and [f["position_value_source"]], h.get("sources"), d.get("sources"), e.get("sources"),
                            lb.get("sources"), xb.get("sources"), sf.get("sources"), es.get("sources") if has_facts else None),
    }
    return out


def project(eng: dict, names: dict[int, str]) -> dict:
    fees = eng["fees"]
    t = fees.get("totals") or {}
    lines = fees.get("lines") or []
    by_line = [_fee_line_view(ln["line_no"], ln, names) for ln in lines]
    fixed_total = t.get("adm_disclosed_fixed_per_year_brl")
    has_fixed = any((ln.get("headline") or {}).get("kind") in ("fixa", "lamina_mais_recente") for ln in lines)
    has_etf = any((ln.get("headline") or {}).get("kind") == "etf_site" and (ln.get("headline") or {}).get("counted_as_cost") for ln in lines)
    findings = []
    for bl in by_line:
        for fi in bl["findings"]:
            findings.append({**fi, "line_id": bl["line_id"], "provenance": bl["provenance"]})
    underlying = []
    for u in fees.get("underlying") or []:
        v = _fee_line_view(u["line_no"], u, names)
        v.update(parent_line_id=f"L{u['line_no']}", fund_cnpj=u.get("fund_cnpj"), label_not_added=u.get("label"), value_brl=u.get("value_brl"))
        underlying.append(v)
    return {
        "status": fees.get("status"),
        "basis": FEES_BASIS,
        "source_order": fees.get("source_order"),
        "total_disclosed_brl_year": fixed_total if has_fixed else None,
        "total_disclosed_pct_year": t.get("adm_disclosed_fixed_portfolio_pct") if has_fixed else None,
        # engine 1.5: ETF fees from etfsbrasil.com.br, summed apart, and the total of both
        "total_etf_site_brl_year": t.get("adm_etf_site_per_year_brl") if has_etf else None,
        "total_etf_site_pct_year": t.get("adm_etf_site_portfolio_pct") if has_etf else None,
        "total_fee_brl_year": t.get("adm_fee_per_year_brl") if has_etf and has_fixed else None,
        "total_fee_pct_year": t.get("adm_fee_portfolio_pct") if has_etf and has_fixed else None,
        "total_estimated_brl_year": t.get("estimate_adm_per_year_brl"),
        "weighted_estimated_pct_year": t.get("estimate_adm_portfolio_pct"),
        "estimate_label": fees.get("estimate_label"),
        "not_found_label": fees.get("not_found_label"),
        "totals_note": t.get("total_note"),
        "by_line": by_line,
        "findings": findings,
        "underlying": underlying,
        "summary": _fee_summary_view(fees.get("summary"), t, (eng.get("statement") or {}).get("sum_of_lines_brl")),
        "comparison": _fee_comparison_view(fees.get("comparison")),
    }


def _fee_comparison_view(sm: dict | None) -> dict | None:
    if not isinstance(sm, dict):
        return None
    out = {k: v for k, v in sm.items() if k not in ("lines", "errors", "reason_codes")}
    out["by_line"] = [{**{k: v for k, v in r.items() if k not in ("line_no", "sources")},
                       "line_id": f"L{r['line_no']}", "provenance": _prov(r.get("sources"))}
                      for r in sm.get("lines") or []]
    return out


def _fee_summary_view(sm: dict | None, totals: dict | None = None, portfolio_brl: float | None = None) -> dict | None:
    """Engine 1.8: "Quanto a carteira paga em taxas", copied (every figure is the engine's), line numbers as ``L<n>``.

    #765: ``coverage_fixed_portfolio_pct`` and ``coverage_range_portfolio_pct`` are the value in funds with that fee
    (``fees.totals.fund_value_with_fixed_fee_brl``, ``..._fee_range_brl``) over the statement's total, in percent: one
    division of two engine fields, nothing summed, so the cost headline can say how much of the portfolio it covers."""
    if not isinstance(sm, dict):
        return None
    out = {k: v for k, v in sm.items() if k != "not_included"}
    for key, base in (("coverage_fixed_portfolio_pct", "fund_value_with_fixed_fee_brl"),
                      ("coverage_range_portfolio_pct", "fund_value_with_fee_range_brl")):
        val = (totals or {}).get(base)
        out[key] = round(val / portfolio_brl * 100, 4) if val is not None and portfolio_brl else None
    out["not_included"] = [{"id": x.get("id"), "text": x.get("text"), "line_ids": _line_ids(x.get("line_nos")),
                            "value_brl": x.get("value_brl")} for x in sm.get("not_included") or []]
    return out


def _fee_row(b: dict) -> list[str]:
    """One fee line: the disclosed fee first, where it comes from, the estimate apart, the declared expense ratio."""
    label = b.get("fee_status") or b.get("label") or ""
    if b.get("disclosed_pct_year") is not None:
        disclosed = f"<span class=v>{v(b, 'disclosed_pct_year')}</span> a.a."
        if b.get("disclosed_brl_year") is not None:
            disclosed += f"<br><span class=cit>{v(b, 'disclosed_brl_year')} por ano</span>"
        if b.get("disclosed_scope_label"):
            disclosed += f"<br><span class=cit>{v(b, 'disclosed_scope_label')}</span>"
        if b.get("lamina_newer_label"):
            disclosed += f'<br><span class="tag unk">{v(b, "lamina_newer_label")}</span>'
        if b.get("sources_differ_label"):
            disclosed += f'<br><span class="tag unk">{v(b, "sources_differ_label")}</span>'
        if b.get("etf_site_label"):
            disclosed += f"<br><span class=cit>{v(b, 'etf_site_label')}</span>"
    elif b.get("etf_site_check_label"):
        disclosed = f'<span class="tag unk">{v(b, "etf_site_check_label")}</span>'
        if b.get("etf_site_raw") is not None:
            disclosed += f"<br><span class=cit>valor informado pelo site: {v(b, 'etf_site_raw')} a.a. (a conferir; pode estar correto)</span>"
        disclosed += f"<br><span class=cit>{v(b, 'etf_site_label')}</span>"
    elif b.get("disclosed_min_pct_year") is not None:
        disclosed = (f"faixa divulgada: <span class=v>{v(b, 'disclosed_min_pct_year')}</span> a "
                     f"<span class=v>{v(b, 'disclosed_max_pct_year')}</span> a.a.")
    elif b.get("filed_zero_label"):
        disclosed = f'<span class="tag unk">{v(b, "filed_zero_label")}</span>'
        if b.get("filed_zero_pct") is not None:
            disclosed += f"<br><span class=cit>valor informado: {v(b, 'filed_zero_pct')} a.a.</span>"
    elif b.get("implausible_label"):
        disclosed = f'<span class="tag unk">{v(b, "implausible_label")}</span>'
        if b.get("implausible_raw") is not None:
            disclosed += f"<br><span class=cit>valor informado: {v(b, 'implausible_raw')} (a conferir; pode estar correto)</span>"
    else:
        disclosed = f'<span class="tag unk">{e(label)}</span>'
        if b.get("reason"):
            disclosed += f"<br><span class=cit>{v(b, 'reason')}</span>"
    disclosed += _beside_html(b)
    disclosed += _etf_facts_html(b)
    origin = "—"
    if b.get("disclosed_origin"):
        origin = v(b, "disclosed_origin_label")
        if b.get("disclosed_as_of"):
            origin += f"<br><span class=cit>data: {v(b, 'disclosed_as_of')}</span>"
        if b.get("disclosed_age_months") is not None:
            origin += f"<br><span class=cit>idade: {v(b, 'disclosed_age_months')} meses</span>"
        if b.get("disclosed_stale"):
            origin += f' <span class="tag unk">{v(b, "disclosed_stale_label")}</span>'
    if b.get("estimated_pct_year") is not None:
        est = f"<span class=v>{v(b, 'estimated_pct_year')}</span> a.a."
        if b.get("estimated_pct_year_high") is not None:
            est += f" a <span class=v>{v(b, 'estimated_pct_year_high')}</span>"
        if b.get("estimated_brl_year") is not None:
            est += f"<br><span class=cit>{v(b, 'estimated_brl_year')} por ano</span>"
        est += f'<br><span class="tag est">{v(b, "estimate_label") if b.get("estimate_label") else "estimativa"}</span>'
        if b.get("month"):
            est += f"<br><span class=cit>balancete de {v(b, 'month')}</span>"
    elif b.get("estimate_available") is False:
        est = '<span class=cit>sem estimativa (mês do balancete sem base de cálculo)</span>'
    else:
        est = "—"
    expense = "—"
    if b.get("expense_ratio_pct") is not None:
        expense = f"<span class=v>{v(b, 'expense_ratio_pct')}</span> a.a."
        if b.get("expense_ratio_period_from"):
            expense += (f"<br><span class=cit>{v(b, 'expense_ratio_period_from')} a "
                        f"{v(b, 'expense_ratio_period_to')}</span>")
    notes = []
    for j, fi in enumerate(b.get("findings") or []):
        notes.append(f"<span class=cit>{v(b, f'findings[{j}].level')}: {v(b, f'findings[{j}].text')}</span>")
    if b.get("perf_as_filed"):
        notes.append(f"<span class=cit>performance, como informado: {v(b, 'perf_as_filed')}</span>")
    return [
        v(b, "line_id"), v(b, "cnpj"), disclosed, origin, est, expense, "<br>".join(notes) or "—",
    ]


def _beside_html(b: dict) -> str:
    """The other document's fee beside the headline (engine 1.4, #552): as filed, never summed, never the fee."""
    out = ""
    if b.get("lamina_beside_label"):
        if b.get("lamina_beside_pct_year") is not None:
            value = f"<span class=v>{v(b, 'lamina_beside_pct_year')}</span> a.a."
        else:
            value = (f"<span class=v>{v(b, 'lamina_beside_min_pct_year')}</span> a "
                     f"<span class=v>{v(b, 'lamina_beside_max_pct_year')}</span> a.a.")
        out += (f"<br><span class=cit>{v(b, 'lamina_beside_label')} {value}; "
                f"{v(b, 'lamina_beside_check_label')}")
        if b.get("lamina_beside_as_of"):
            out += f" (lâmina de {v(b, 'lamina_beside_as_of')})"
        out += "</span>"
        if b.get("lamina_beside_stale_label"):
            out += f' <span class="tag unk">{v(b, "lamina_beside_stale_label")}</span>'
    if b.get("extrato_beside_label"):
        when = f" de {v(b, 'extrato_beside_as_of')}" if b.get("extrato_beside_as_of") else ""
        out += (f"<br><span class=cit>Extrato{when} informa <span class=v>{v(b, 'extrato_beside_value')}</span> "
                "(como informado; não somado)</span>")
    if b.get("scale_flag_label"):
        out += f'<br><span class="tag unk">{v(b, "scale_flag_label")}</span>'
    return out


def _etf_facts_html(b: dict) -> str:
    """An ETF's cotistas and PL from etfsbrasil.com.br (engine 1.6), with the source and the snapshot date.

    Descriptive facts, never a fee and never summed; each part is printed only when the engine carries it.
    """
    parts = []
    if b.get("etf_site_nr_cotistas") is not None:
        parts.append(f"Cotistas: <span class=v>{v(b, 'etf_site_nr_cotistas')}</span>")
    if b.get("etf_site_pl_brl") is not None:
        parts.append(f"PL: <span class=v>{v(b, 'etf_site_pl_brl')}</span>")
    if not parts:
        return ""
    src = v(b, "etf_facts_label") if b.get("etf_facts_label") else "etfsbrasil.com.br, site de terceiro"
    if b.get("etf_site_as_of"):
        src += f", coleta de {v(b, 'etf_site_as_of')}"
    return f"<br><span class=cit>{'; '.join(parts)} ({src})</span>"


_FEE_HEADERS = [("Linha", False), ("CNPJ", False), ("Taxa divulgada", False), ("Origem e data", False),
                ("Estimativa do balancete (à parte)", False), ("Despesa declarada (lâmina)", True), ("Observações", False)]


def render(view: dict) -> str:
    fees = view.get("fees") or {}
    by_line = fees.get("by_line") or []
    rows = [_fee_row(b) for i, b in enumerate(by_line)]
    head = ""
    if fees:
        parts = []
        if fees.get("total_disclosed_brl_year") is not None:
            parts.append(f"Taxas divulgadas somadas (só valores fixos utilizáveis): <span class=v>{v(view, 'fees.total_disclosed_brl_year')}</span> por ano.")
        else:
            parts.append("Nenhuma taxa divulgada fixa utilizável para somar.")
        if fees.get("total_etf_site_brl_year") is not None:
            parts.append("Taxas de ETF informadas pelo site etfsbrasil.com.br (fonte de terceiros, não documento da CVM), somadas à parte: "
                         f"<span class=v>{v(view, 'fees.total_etf_site_brl_year')}</span> por ano.")
        if fees.get("total_fee_brl_year") is not None:
            parts.append(f"As duas juntas: <span class=v>{v(view, 'fees.total_fee_brl_year')}</span> por ano.")
        if fees.get("total_estimated_brl_year") is not None:
            parts.append(f"Estimativa do balancete, à parte e nunca somada à divulgada: <span class=v>{v(view, 'fees.total_estimated_brl_year')}</span> por ano "
                         f"(<span class=v>{v(view, 'fees.weighted_estimated_pct_year')}</span> a.a. sobre a carteira).")
        head = f"<p>{' '.join(parts)} <span class=cit>Base: {v(view, 'fees.basis')}</span></p>"
    out = head + _table(_FEE_HEADERS, rows) + charts.fee_chart(view) + _fee_comparison_html(view)
    und = fees.get("underlying") or []
    if und:
        urows = []
        for i, u in enumerate(und):
            row = _fee_row(u)
            urows.append([v(view, f"fees.underlying[{i}].parent_line_id"), v(view, f"fees.underlying[{i}].fund_name"), *row[2:6],
                          f'<span class="tag unk">{v(view, f"fees.underlying[{i}].label_not_added")}</span>'])
        out += ("<h3>Fundos por baixo (taxa própria de cada um, não somada à do fundo de cima)</h3>"
                + _table([("Linha", False), ("Fundo investido", False), ("Taxa divulgada", False), ("Origem e data", False),
                          ("Estimativa do balancete (à parte)", False), ("Despesa declarada (lâmina)", True), ("Soma", False)], urows))
    return out


def _fee_comparison_html(view: dict) -> str:
    comp = (view.get("fees") or {}).get("comparison")
    if not comp:
        return ""
    base = "fees.comparison"
    out = ("<h3>Taxas versus fundos comparáveis</h3>"
           f"<p>{v(view, base + '.basis')}</p>"
           f"<p>Comparação em {v(view, base + '.as_of')}. Cobertura: "
           f"{v(view, base + '.coverage_fund_value_pct')} do valor em fundos e "
           f"{v(view, base + '.coverage_portfolio_value_pct')} da carteira.</p>")
    for i, row in enumerate(comp.get("by_line") or []):
        q = f"{base}.by_line[{i}]"
        out += "<h4>" + v(view, q + '.fund_name') + "</h4>"
        if row.get("status") != "compared":
            out += "<p>não comparado: " + v(view, q + '.reason') + "</p>"
            continue
        cohort = (v(view, q + '.classe_anbima') + "; fundo de fundos: " + v(view, q + '.fundo_cotas')
                  + "; " + v(view, q + '.tp_fundo_classe'))
        out += "<p>Grupo comparável: " + cohort + ". Data da taxa: " + v(view, q + '.fee_as_of') + ".</p>"
        out += _table([("Taxa a.a.", True), ("Mediana a.a.", True), ("p25 / p75 a.a.", True),
                       ("Diferença", True), ("Percentil", True)],
                      [[v(view, q + '.own_fee_pct_year'), v(view, q + '.median_pct_year'),
                        v(view, q + '.p25_pct_year') + " / " + v(view, q + '.p75_pct_year'),
                        v(view, q + '.difference_pp'), v(view, q + '.percentile_pct')]])
        out += ("<p>Pares utilizáveis: " + v(view, q + '.n_peers') + "; excluídos: " + v(view, q + '.n_excluded')
                + ". Datas dos pares: " + v(view, q + '.peer_fee_oldest') + " a "
                + v(view, q + '.peer_fee_newest') + ".</p>")
        out += _etf_peers_html(row)
    return out


ETF_PEERS_LABEL = "informativo, não é recomendação"
ETF_PEERS_IN_STATS = ("a mediana, os quartis e o percentil acima incluem esses ETFs, com a taxa de um site de terceiros "
                      "(não é documento da CVM)")


def _etf_peers_html(row: dict) -> str:
    """Catalog v66 (#609): the peer group split into funds and ETFs, as the API serves it. Only when the engine carries
    the split; an ETF peer's fee is the third-party site's (``etf_peer_fee_source``), never a CVM-disclosed fee."""
    if row.get("n_etf_peers") is None:
        return ""
    out = (f"<p>Dos pares: <span class=v>{v(row, 'n_fund_peers')}</span> fundos e "
           f"<span class=v>{v(row, 'n_etf_peers')}</span> ETFs")
    if row.get("n_etf_excluded"):
        out += f" (ETFs sem taxa utilizável, fora: {v(row, 'n_etf_excluded')})"
    out += f'. <span class="tag est">{e(ETF_PEERS_LABEL)}</span>'
    if row.get("n_etf_peers"):
        out += f'<br><span class="tag unk">{e(ETF_PEERS_IN_STATS)}</span>'
        if row.get("etf_peer_tickers"):
            out += f"<br><span class=cit>ETFs: {e(', '.join(str(t) for t in row['etf_peer_tickers']))}</span>"
        if row.get("etf_peer_fee_source"):
            out += f"<br><span class=cit>taxa dos ETFs: {v(row, 'etf_peer_fee_source')}"
            if row.get("etf_peer_fee_oldest"):
                out += f", coletas de {v(row, 'etf_peer_fee_oldest')} a {v(row, 'etf_peer_fee_newest')}"
            out += "</span>"
    return out + "</p>"


def _fee_coverage_html(view: dict, key: str) -> str:
    """"cobre X do valor em fundos" from a ``coverage_*_fund_value_pct`` key (a share of the fund value, never a fee)."""
    if ((view.get("fees") or {}).get("summary") or {}).get(key) is None:
        return "cobertura não disponível"
    return f"cobre <span class=v>{v(view, f'fees.summary.{key}')}</span> do valor em fundos"


KNOWN_COST_MIN_COVERAGE_PCT = 50  # #765: below this share of the portfolio the cost is not the headline number


def _known_cost_html(view: dict, brl_key: str, coverage_key: str, high_key: str | None = None) -> str:
    """One known fee in R$ a year with how much of the PORTFOLIO it covers (#765). When the covered share is under
    half of the portfolio, the big number is that share ("custo conhecido só para X da carteira") and the R$ follows
    in small type, so a fee on a sliver of the portfolio never reads as its cost."""
    b = "fees.summary"
    sm = (view.get("fees") or {}).get("summary") or {}
    brl = v(view, f"{b}.{brl_key}") + (f" a {v(view, f'{b}.{high_key}')}" if high_key else "")
    cov = sm.get(coverage_key)
    if cov is None:
        return f'<span class="numero">{brl}</span> por ano<br><span class="numero-2">cobertura da carteira não disponível</span>'
    cov_txt = v(view, f"{b}.{coverage_key}")
    if cov < KNOWN_COST_MIN_COVERAGE_PCT:
        return (f'<span class="numero-2">custo conhecido só para {cov_txt} da carteira</span>'
                f'<br><span class="v">{brl}</span> por ano')
    return f'<span class="numero">{brl}</span> por ano<br><span class="numero-2">cobre {cov_txt} da carteira</span>'


def _fee_pair_html(view: dict) -> str:
    """The disclosed fixed fee and the disclosed range side by side, with the same weight, each with its own coverage
    of the fund value. The two are never added: engine-output.md defines no total of them (``fees.summary`` carries
    none), and the balancete estimate stays apart. A block the engine left null says so; it is never R$ 0."""
    sm = (view.get("fees") or {}).get("summary") or {}
    b = "fees.summary"
    if sm.get("adm_disclosed_fixed_per_year_brl") is not None:
        fixed = _known_cost_html(view, "adm_disclosed_fixed_per_year_brl", "coverage_fixed_portfolio_pct")
    else:
        fixed = '<span class="numero-2">nenhum fundo com taxa fixa divulgada</span>'
    if sm.get("adm_disclosed_range_low_per_year_brl") is not None:
        rng = _known_cost_html(view, "adm_disclosed_range_low_per_year_brl", "coverage_range_portfolio_pct",
                               "adm_disclosed_range_high_per_year_brl")
    else:
        rng = '<span class="numero-2">nenhum fundo com faixa divulgada</span>'
    fixed += ("<br><span class=cit>taxa de administração fixa divulgada, somada nos fundos com taxa fixa; "
              f"{_fee_coverage_html(view, 'coverage_fixed_fund_value_pct')}</span>")
    rng += ("<br><span class=cit>faixa divulgada (fundos com classes de taxas diferentes); "
            f"{_fee_coverage_html(view, 'coverage_range_fund_value_pct')}</span>")
    return (f'<table class="destaque-par"><tr><td class="destaque">{fixed}</td><td class="destaque">{rng}</td></tr></table>'
            "<p class=cit>Taxa fixa e faixa ficam lado a lado e não são somadas.</p>")


def _fee_headline_section(view: dict) -> str:
    """Engine 1.8: "Quanto a carteira paga em taxas": the disclosed total, the ETF site's apart, the coverage, and
    what is not included. The balancete estimate is shown apart and never added."""
    sm = (view.get("fees") or {}).get("summary") or {}
    b = "fees.summary"
    out = [_fee_pair_html(view)]
    items = []
    if sm.get("adm_etf_site_per_year_brl") is not None:
        items.append(f"ETFs, à parte: <span class=v>{v(view, f'{b}.adm_etf_site_per_year_brl')}</span> por ano "
                     f"({v(view, f'{b}.adm_etf_site_portfolio_pct')} da carteira): {v(view, f'{b}.etf_site_label')}.")
    if sm.get("fund_value_brl") is not None:
        items.append(f"Cobertura: dos <span class=v>{v(view, f'{b}.fund_value_brl')}</span> em fundos "
                     f"({v(view, f'{b}.fund_value_portfolio_pct')} da carteira), têm taxa fixa divulgada "
                     f"<span class=v>{v(view, f'{b}.coverage_fixed_fund_value_pct')}</span>, faixa divulgada "
                     f"{v(view, f'{b}.coverage_range_fund_value_pct')}, taxa de ETF do site {v(view, f'{b}.coverage_etf_site_fund_value_pct')} "
                     f"e nenhuma taxa utilizável <span class=v>{v(view, f'{b}.coverage_without_fee_fund_value_pct')}</span>.")
    if sm.get("estimate_adm_per_year_brl") is not None:
        items.append(f"Estimativa do balancete ({v(view, f'{b}.estimate_label')}), à parte e nunca somada: "
                     f"{v(view, f'{b}.estimate_adm_per_year_brl')} por ano ({v(view, f'{b}.estimate_adm_portfolio_pct')} da carteira).")
    if items:
        out.append("<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>")
    ni = []
    for i, x in enumerate(sm.get("not_included") or []):
        q = f"{b}.not_included[{i}]"
        tail = f" Linhas: {e(', '.join(x.get('line_ids') or []))}." if x.get("line_ids") else ""
        if x.get("value_brl") is not None:
            tail += f" Valor: {v(view, f'{q}.value_brl')}."
        ni.append(f"<li>{v(view, f'{q}.text')}.{tail}</li>")
    if ni:
        out.append("<h3>Não incluído no total</h3><ul>" + "".join(ni) + "</ul>")
    out.append(f"<p class=cit>Base: {v(view, f'{b}.basis')}. O detalhe por fundo está em Custo em taxas.</p>")
    return "\n".join(out)
