"""The market equivalent (ETF) of each fund line beside its class's distribution."""

from __future__ import annotations

from src.portfolio.report import labels as reader_text
from src.portfolio.report.sections._html import _table, e, SECTION_STATUS_LABELS, v, WINDOW_LABEL
from src.portfolio.report.sections._view import _opt_reason, _pick, _prov, _section_reason


EQUIVALENT_WINDOW_DROP = ("sources", "class_source_reason", "etf_reason", "class_reason")


_EQUIVALENT_LINE_COPY = ("fund_name", "cnpj", "classe_anbima", "fundo_cotas", "class_indices", "n_etfs", "status", "reason_code", "label")
_EQUIVALENT_TOP_COPY = (
    "status", "label", "as_of", "end_month", "choice_note", "class_note", "band_note",
    "n_fund_lines", "n_found", "n_without", "found_value_brl", "coverage_portfolio_value_pct",
)
_EQUIVALENT_WIN_META = ("id", "months", "base_month", "end_month", "annualized")


def project(eng: dict) -> dict | None:
    """Engine 1.13: the market equivalent per fund line, copied (every figure is the engine's), lines as ``L<n>``.

    Every reason is the fixed text of its code; the SQL's own reason never reaches the view. Labelled "equivalente de
    mercado; não é recomendação"; the view ranks nothing and says nothing is better."""
    e = eng.get("equivalents")
    if not isinstance(e, dict):
        return None
    lines = []
    for ln in e.get("lines") or []:
        etf = ln.get("etf")
        etf_v = None
        if isinstance(etf, dict):
            etf_v = {k: v for k, v in etf.items() if k != "sources"}
            etf_v.update(
                pl_label=reader_text.EQUIVALENT_PL,
                fee_label=reader_text.EQUIVALENT_FEE,
                basis_label=reader_text.RETURN_BASIS.get(etf.get("basis")),
                fee_reason=_opt_reason(etf.get("fee_reason_code")),
                provenance=_prov(etf.get("sources")),
            )
        wins = []
        for w in ln.get("windows") or []:
            out = {k: v for k, v in w.items() if k not in EQUIVALENT_WINDOW_DROP}
            out.update(
                etf_band_label=reader_text.BANDS.get(w.get("etf_band")),
                fund_band_label=reader_text.BANDS.get(w.get("fund_band")),
                etf_reason=_opt_reason(w.get("etf_reason_code")),
                etf_series_reason=_opt_reason(w.get("etf_series_reason_code")),
                fund_reason=_opt_reason(w.get("fund_reason_code")),
                class_reason=_opt_reason(w.get("class_reason_code")),
                provenance=_prov(w.get("sources")),
            )
            wins.append(out)
        lines.append({
            "line_id": f"L{ln['line_no']}", "instrument": ln.get("linha_extrato"), "value_brl": ln.get("valor_brl"),
            **_pick(ln, _EQUIVALENT_LINE_COPY),
            "reason": _opt_reason(ln.get("reason_code")),
            "etf": etf_v, "windows": wins,
            "provenance": _prov(ln.get("sources"), (etf or {}).get("sources"), *[w.get("sources") for w in ln.get("windows") or []]),
        })
    return {
        **_pick(e, _EQUIVALENT_TOP_COPY),
        "reason": _section_reason(e),
        "windows": [_pick(w, _EQUIVALENT_WIN_META) for w in e.get("windows") or []],
        "pl_label": reader_text.EQUIVALENT_PL, "fee_label": reader_text.EQUIVALENT_FEE,
        "lines": lines,
    }


def render(view: dict) -> str:
    """Engine 1.13: the market equivalent of each fund line beside the class's return distribution. A fact beside the
    fund, labelled "equivalente de mercado; não é recomendação": no ranking, no "melhor", no instruction. A line with no
    equivalent says why with the fixed text of its code."""
    eq = view.get("equivalents") or {}
    b = "equivalents"
    out = [f'<p><span class="tag unk">{v(view, f"{b}.label")}</span></p>',
           f"<p class=cit>{v(view, f'{b}.choice_note')}</p>",
           f"<p class=cit>{v(view, f'{b}.class_note')}</p>"]
    rows = []
    none = []
    for i, ln in enumerate(eq.get("lines") or []):
        q = f"{b}.lines[{i}]"
        fund = f"{v(view, f'{q}.line_id')} {v(view, f'{q}.fund_name')}"
        if ln.get("status") != "encontrado" or not ln.get("etf"):
            none.append(f"<li>{fund}: {v(view, f'{q}.reason')}.</li>")
            continue
        et = f"{q}.etf"
        fund += f"<br><span class=cit>classe {v(view, f'{q}.classe_anbima')}</span>"
        etf = (f"<span class=v>{v(view, f'{et}.ticker')}</span> {v(view, f'{et}.name')}"
               f"<br><span class=cit>índice {v(view, f'{et}.underlying_index')}</span>"
               f"<br>PL {v(view, f'{et}.pl_brl')} em {v(view, f'{et}.pl_as_of')}"
               f"<br><span class=cit>{v(view, f'{et}.pl_label')}</span>")
        if ln["etf"].get("fee_pct_year") is not None:
            etf += (f"<br>taxa {v(view, f'{et}.fee_pct_year')} a.a. em {v(view, f'{et}.fee_as_of')}"
                    f"<br><span class=cit>{v(view, f'{et}.fee_label')}</span>")
        else:
            etf += f"<br><span class=cit>{v(view, f'{et}.fee_reason')}</span>"
        etf += f'<br><span class="tag unk">sem proventos</span><br><span class=cit>{v(view, f"{et}.basis_label")}</span>'
        for j, w in enumerate(ln.get("windows") or []):
            wq = f"{q}.windows[{j}]"
            label = (e(WINDOW_LABEL.get(w.get("id"), w.get("id")))
                     + f"<br><span class=cit>{v(view, f'{wq}.base_month')} a {v(view, f'{wq}.end_month')}</span>")

            def ret(who: str) -> str:
                if w.get(f"{who}_net_return_pct") is None:
                    why = w.get(f"{who}_reason")
                    return f"<span class=cit>{v(view, f'{wq}.{who}_reason')}</span>" if why else "—"
                cell = f"<span class=v>{v(view, f'{wq}.{who}_net_return_pct')}</span>"
                if w.get(f"{who}_band_label"):
                    cell += f"<br><span class=cit>{v(view, f'{wq}.{who}_band_label')}</span>"
                return cell

            if w.get("class_median_pct") is not None:
                cls = (f"p25 {v(view, f'{wq}.class_p25_pct')}<br>mediana {v(view, f'{wq}.class_median_pct')}"
                       f"<br>p75 {v(view, f'{wq}.class_p75_pct')}<br><span class=cit>{v(view, f'{wq}.class_n_funds')} fundos</span>")
            else:
                cls = f"<span class=cit>{v(view, f'{wq}.class_reason')}</span>" if w.get("class_reason") else "—"
            rows.append([fund if j == 0 else "", etf if j == 0 else "", label, ret("fund"), ret("etf"), cls])
    if rows:
        out.append(_table([("Fundo", False), ("Equivalente de mercado (ETF)", False), ("Janela", False),
                           ("Retorno líquido do fundo", True), ("Retorno do ETF", True), ("Classe ANBIMA do fundo", True)], rows))
        out.append(f"<ul><li class=cit>{v(view, f'{b}.band_note')}</li></ul>")
    if none:
        out.append("<p>Fundos sem equivalente de mercado:</p><ul>" + "".join(none) + "</ul>")
    if eq.get("status") in ("partial", "unknown") and eq.get("reason"):
        out.append(f'<p><span class="tag unk">{e(SECTION_STATUS_LABELS.get(eq["status"], eq["status"]))}</span> {v(view, f"{b}.reason")}.</p>')
    return "\n".join(out)
