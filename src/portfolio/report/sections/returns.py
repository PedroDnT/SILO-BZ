"""Returns per position, the contracted return, the contribution and the summary table."""

from __future__ import annotations

from src.portfolio.report import labels as reader_text
from src.portfolio.report.sections._html import _table, e, SECTION_STATUS_LABELS, v, WINDOW_LABEL
from src.portfolio.report.sections._view import _opt_reason, _pick, _prov, _section_reason
from src.portfolio.sections import reason_text


RETURN_WINDOW_DROP = ("sources", "reason", "cdi_reason_code", "fee_reason_code", "null_reasons")


_CONTRACTED_COPY = ("label", "taxa_texto", "rate", "data_inicial", "data_inicial_source", "vencimento", "status", "reason_code")
_RETURN_FEE_COPY = ("status", "reason_code", "rate_pct_year", "kind", "fee_status", "origin", "as_of")
_RETURN_LINE_COPY = ("tipo", "cnpj", "ticker", "name", "basis", "without_distributions", "status", "reason_code", "performance_fee_filed", "credit_code")
_RETURN_TOP_COPY = (
    "status", "position_date", "end_month", "definition", "gross_note", "sharpe_drag_note", "drawdown_note",
    "performance_note", "note", "pct_of_cdi_note", "pct_of_cdi_credit_note", "contracted_note",
    "n_lines", "n_evaluated", "n_not_evaluated",
)
_RETURN_CDI_COPY = ("series", "sgs_code", "unit", "convention", "n_rates", "first_date", "last_date", "status", "reason_code")
_RETURN_WIN_META = ("id", "months", "base_month", "end_month", "annualized", "fee_share_of_annual", "volatility_note", "note")
_RETURN_COV_COPY = (
    "evaluated_value_brl", "coverage_portfolio_value_pct", "n_evaluated",
    "contracted_value_brl", "contracted_coverage_portfolio_value_pct", "n_contracted",
)
_CONTRIB_WIN_COPY = ("status", "reason_code", "covered_return_pct", "coverage_portfolio_value_pct", "start_value_brl", "end_value_brl", "n_lines")
_CONTRIB_LINE_COPY = ("net_return_pct", "start_value_brl", "start_weight_pct", "contribution_pp")
_BENCHMARK_COPY = ("cdi_like", "reason_code", "extrato", "extrato_as_of", "lamina", "lamina_n", "lamina_as_of")


def _contracted_view(c: dict | None, order: list) -> dict | None:
    """Schema 2.2, method C: contracted return kept separate in the data model and clearly labelled in the report."""
    if not isinstance(c, dict):
        return None
    wins = []
    for wid in order:
        w = (c.get("windows") or {}).get(wid) or {"status": "nao_avaliado", "reason_code": None}
        out = {k: v for k, v in w.items() if k != "sources"}
        out.update(id=wid, reason=reason_text(w.get("reason_code")) if w.get("status") != "avaliado" else None,
                   pct_of_cdi_reason=_opt_reason(w.get("pct_of_cdi_reason_code")),
                   provenance=_prov(w.get("sources")))
        wins.append(out)
    return {
        **_pick(c, _CONTRACTED_COPY),
        "reason": _opt_reason(c.get("reason_code")),
        "notes": list(c.get("notes") or []),
        "windows": wins,
        "provenance": _prov(c.get("sources")),
    }


def project(eng: dict) -> dict | None:
    """Engine 1.10: the return per position, copied (every figure is the engine's), line numbers as ``L<n>``.

    ``windows`` and ``coverage`` become lists in the engine's window order (``12m``, ``6m``): a placeholder key must
    start with a letter, so ``windows.12m`` could not be cited. Every reason is the fixed text of its code. There is
    no portfolio total, mean, median or ranking in the engine, and none is made here."""
    r = eng.get("returns")
    if not isinstance(r, dict):
        return None
    order = [w.get("id") for w in r.get("windows") or []]
    lines = []
    for ln in r.get("lines") or []:
        fee = ln.get("fee") or {}
        wins = []
        for wid in order:
            w = (ln.get("windows") or {}).get(wid)
            missing = not isinstance(w, dict)
            if missing:  # keep the position: windows[0] is always 12 months, windows[1] 6
                w = {"status": "nao_avaliado", "reason_code": None}
            out = {k: v for k, v in w.items() if k not in RETURN_WINDOW_DROP}
            out["status_label"] = reader_text.RETURN_STATUS.get(w.get("status"))
            if not missing:  # every engine window carries the gross estimate's label
                out["gross_label"] = reader_text.GROSS_LABEL
            out.update(
                id=wid,
                reason=reason_text(w.get("reason_code")) if w.get("reason_code") or w.get("status") != "avaliado" else None,
                cdi_reason=_opt_reason(w.get("cdi_reason_code")),
                fee_reason=_opt_reason(w.get("fee_reason_code")),
                # engine 1.13: why there is no "% do CDI" (only the difference in p.p. is shown)
                pct_of_cdi_reason=_opt_reason(w.get("pct_of_cdi_reason_code")),
                provenance=_prov(w.get("sources")),
            )
            wins.append(out)
        lines.append({
            "line_id": f"L{ln['line_no']}", "instrument": ln.get("linha_extrato"), "value_brl": ln.get("valor_brl"),
            **_pick(ln, _RETURN_LINE_COPY),
            "basis_label": reader_text.RETURN_BASIS.get(ln.get("basis")),
            "method_label": reader_text.RETURN_METHOD.get(ln.get("basis")),
            "status_label": reader_text.RETURN_STATUS.get(ln.get("status")),
            "reason": _opt_reason(ln.get("reason_code")),
            "fee": {**_pick(fee, _RETURN_FEE_COPY), "reason": _opt_reason(fee.get("reason_code"))},
            # engine 1.13: the filed benchmark as filed, and whether it is CDI-like (the reason is a fixed text)
            "benchmark": _benchmark_view(ln.get("benchmark")),
            "contracted": _contracted_view(ln.get("contracted"), order),  # schema 2.1, method C: annex only
            "notes": list(ln.get("notes") or []),
            "windows": wins,
            "provenance": _prov(ln.get("sources"), fee.get("sources"),
                                *[((ln.get("windows") or {}).get(w) or {}).get("sources") for w in order]),
        })
    cdi = r.get("cdi") or {}
    cov = r.get("coverage") or {}
    return {
        **_pick(r, _RETURN_TOP_COPY),
        "reason": _section_reason(r),
        "windows": [_pick(w, _RETURN_WIN_META) for w in r.get("windows") or []],
        "cdi": {**_pick(cdi, _RETURN_CDI_COPY), "reason": _opt_reason(cdi.get("reason_code")), "provenance": _prov(cdi.get("sources"))},
        "coverage": [{"id": wid, **_pick(cov.get(wid) or {}, _RETURN_COV_COPY)} for wid in order if wid in cov],
        "lines": lines,
        "contribution": _contribution_view(r.get("contribution"), order),
    }


def _contribution_view(c: dict | None, order: list) -> dict | None:
    """Engine 1.15: the retroactive contribution per window, copied; windows as a list in the engine's order and line
    numbers as ``L<n>``. The sum is the return of the evaluated part only, with its coverage; the view adds no total."""
    if not isinstance(c, dict):
        return None
    wins = []
    for wid in order:
        w = (c.get("windows") or {}).get(wid)
        if not isinstance(w, dict):
            continue
        wins.append({
            "id": wid, **_pick(w, _CONTRIB_WIN_COPY),
            "reason": _opt_reason(w.get("reason_code")),
            "lines": [{"line_id": f"L{x['line_no']}", "instrument": x.get("linha_extrato"), "value_brl": x.get("valor_brl"),
                       **_pick(x, _CONTRIB_LINE_COPY)} for x in w.get("lines") or []],
        })
    return {"label": c.get("label"), "note": c.get("note"), "windows": wins}


def _benchmark_view(b: dict | None) -> dict | None:
    if not isinstance(b, dict):
        return None
    return {**_pick(b, _BENCHMARK_COPY), "reason": _opt_reason(b.get("reason_code")), "provenance": _prov(b.get("sources"))}


def render(view: dict, contribution: bool = True) -> str:
    """Engine 1.10: the return per position over 12 and 6 months, beside the CDI of the same dates. One row per line
    and window; a line not evaluated says why with the fixed text of its code. No portfolio total, mean or ranking:
    a negative fee per point is shown as computed and marked as never aggregated."""
    r = view.get("returns") or {}
    b = "returns"
    out = [f"<p class=cit>{v(view, f'{b}.note')}</p>",
           f"<p class=cit>{v(view, f'{b}.definition')}</p>"]
    cov = []
    for i, c in enumerate(r.get("coverage") or []):
        cov.append(f"{e(WINDOW_LABEL.get(c.get('id'), c.get('id')))}: {v(view, f'{b}.coverage[{i}].n_evaluated')} linhas, "
                   f"{v(view, f'{b}.coverage[{i}].evaluated_value_brl')} "
                   f"({v(view, f'{b}.coverage[{i}].coverage_portfolio_value_pct')} da carteira)")
    if cov:
        out.append(f"<p>Linhas com retorno avaliado: {'; '.join(cov)}. A cobertura é parte do valor do extrato, não um retorno.</p>")
    cdi = r.get("cdi") or {}
    if cdi.get("status") == "ok":
        out.append(f"<p class=cit>CDI: série SGS {v(view, f'{b}.cdi.sgs_code')} do Banco Central, "
                   f"{v(view, f'{b}.cdi.first_date')} a {v(view, f'{b}.cdi.last_date')}; {v(view, f'{b}.cdi.convention')}.</p>")
    elif cdi.get("reason"):
        out.append(f'<p><span class="tag unk">CDI não disponível</span> {v(view, f"{b}.cdi.reason")}.</p>')
    rows = []
    for i, ln in enumerate(r.get("lines") or []):
        q = f"{b}.lines[{i}]"
        asset = f"{v(view, f'{q}.line_id')} {v(view, f'{q}.instrument')}"
        if ln.get("status") != "avaliado":
            rows.append([asset, "—", f'<span class="tag unk">{v(view, f"{q}.status_label")}</span><br>'
                                     f"<span class=cit>{v(view, f'{q}.reason')}</span>", "—", "—", "—", "—", "—"])
            continue
        asset += f"<br><span class=cit>{v(view, f'{q}.basis_label')}</span>"
        if ln.get("without_distributions"):
            asset += '<br><span class="tag unk">sem proventos</span>'
        for j, w in enumerate(ln.get("windows") or []):
            wq = f"{q}.windows[{j}]"
            label = e(WINDOW_LABEL.get(w.get("id"), w.get("id")))
            label += f"<br><span class=cit>{v(view, f'{wq}.base_month')} a {v(view, f'{wq}.end_month')}</span>"
            label += "".join(f"<br><span class=cit>{v(view, f'{wq}.notes[{k}]')}</span>" for k in range(len(w.get("notes") or [])))
            if w.get("status") != "avaliado":
                rows.append([asset if j == 0 else "", label, f'<span class="tag unk">{v(view, f"{wq}.status_label")}</span>'
                             f"<br><span class=cit>{v(view, f'{wq}.reason')}</span>", "—", "—", "—", "—", "—"])
                continue
            net = f"<span class=v>{v(view, f'{wq}.net_return_pct')}</span>"
            if w.get("gross_return_est_pct") is not None:
                net += (f"<br><span class=cit>bruto: {v(view, f'{wq}.gross_return_est_pct')} "
                        f'</span><span class="tag est">{v(view, f"{wq}.gross_label")}</span>')
            if w.get("cdi_pct") is not None:
                cdi_cell = (f"{v(view, f'{wq}.cdi_pct')}<br><span class=cit>{v(view, f'{wq}.cdi_base_date')} a "
                            f"{v(view, f'{wq}.cdi_end_date')}</span>")
                vs = v(view, f"{wq}.net_minus_cdi_pp")
                if w.get("pct_of_cdi") is not None:  # engine 1.13: only for a fund whose filed benchmark is CDI or DI
                    vs += f"<br><span class=v>{v(view, f'{wq}.pct_of_cdi')}</span>"
                elif w.get("pct_of_cdi_reason") and w.get("pct_of_cdi_reason_code") != "pct_cdi_so_fundos":
                    vs += f"<br><span class=cit>{v(view, f'{wq}.pct_of_cdi_reason')}</span>"
            else:
                cdi_cell = f"<span class=cit>{v(view, f'{wq}.cdi_reason')}</span>" if w.get("cdi_reason") else "—"
                vs = "—"
            vol = "—"
            if w.get("volatility_annual_pct") is not None:
                vol = f"{v(view, f'{wq}.volatility_annual_pct')}<br><span class=cit>{v(view, f'{wq}.volatility_note')}</span>"
            dd = v(view, f"{wq}.max_drawdown_pct")
            if w.get("max_drawdown_peak_month"):
                dd += (f"<br><span class=cit>{v(view, f'{wq}.max_drawdown_peak_month')} a "
                       f"{v(view, f'{wq}.max_drawdown_trough_month')}</span>")
            rows.append([asset if j == 0 else "", label, net, cdi_cell, vs, vol, dd, _fee_drag_html(w)])
    out.append(_table([("Linha e base", False), ("Janela", False), ("Retorno líquido", True), ("CDI nas mesmas datas", True),
                       ("Líquido menos CDI (e % do CDI)", True), ("Volatilidade anualizada", True), ("Queda máxima", True),
                       ("Taxa por ponto e perda de Sharpe", False)], rows))
    notes = [v(view, f"{b}.gross_note"), v(view, f"{b}.sharpe_drag_note"), v(view, f"{b}.drawdown_note")]
    fpp = next((f"{b}.lines[{i}].windows[{j}].fee_per_point_note" for i, ln in enumerate(r.get("lines") or [])
                for j, w in enumerate(ln.get("windows") or []) if w.get("fee_per_point_note")), None)
    if fpp:
        notes.append("taxa por ponto: " + v(view, fpp))
    line_notes = []
    for i, ln in enumerate(r.get("lines") or []):
        for k, n in enumerate(ln.get("notes") or []):
            if n not in [x[0] for x in line_notes]:
                line_notes.append((n, f"{b}.lines[{i}].notes[{k}]"))
    notes += [v(view, path) for n, path in line_notes if n != r.get("performance_note")]
    if any(ln.get("performance_fee_filed") for ln in r.get("lines") or []):
        notes.append(v(view, f"{b}.performance_note"))
    if r.get("pct_of_cdi_note") and any(w.get("pct_of_cdi") is not None for ln in r.get("lines") or []
                                        for w in ln.get("windows") or []):
        notes.append(v(view, f"{b}.pct_of_cdi_note"))
    if r.get("pct_of_cdi_credit_note") and any(ln.get("basis") == "curva_securitizadora" for ln in r.get("lines") or []):
        notes.append(v(view, f"{b}.pct_of_cdi_credit_note"))
    out.append("<ul>" + "".join(f"<li class=cit>{n}</li>" for n in notes if n and n != "—") + "</ul>")
    out.append(_contracted_html(view))
    if contribution:
        out.append(_contribution_html(view, ("6m",) if contribution == "6m" else ("12m", "6m")))
    if r.get("status") in ("partial", "unknown") and r.get("reason"):
        out.append(f'<p><span class="tag unk">{e(SECTION_STATUS_LABELS.get(r["status"], r["status"]))}</span> {v(view, f"{b}.reason")}.</p>')
    return "\n".join(out)


CREDIT_NA_CODES = ("credito_nao_cdi",)  # schema 2.1: direct credit on IPCA or prefixado, "% do CDI" is n/a


def _contracted_html(view: dict) -> str:
    """The 6-month detail for C; its 12-month figure is in the shared table, outside measured totals."""
    r = view.get("returns") or {}
    b = "returns"
    rows = []
    na = False
    for i, ln in enumerate(r.get("lines") or []):
        c = ln.get("contracted")
        if not c:
            continue
        cq = f"{b}.lines[{i}].contracted"
        asset = (f"{v(view, f'{b}.lines[{i}].line_id')} {v(view, f'{b}.lines[{i}].instrument')}"
                 f"<br><span class=cit>taxa impressa: {v(view, f'{cq}.taxa_texto')}</span>")
        for j, w in enumerate(c.get("windows") or []):
            if w.get("id") != "6m":
                continue  # 12m is already in the shared body table
            wq = f"{cq}.windows[{j}]"
            label = e(WINDOW_LABEL.get(w.get("id"), w.get("id")))
            if w.get("status") != "avaliado":
                rows.append([asset, label, f"<span class=cit>{v(view, f'{wq}.reason')}</span>", "—", "—"])
                continue
            label += f"<br><span class=cit>{v(view, f'{wq}.base_date')} a {v(view, f'{wq}.end_date')}</span>"
            acc = f"<span class=v>{v(view, f'{wq}.accrual_pct')}</span>"
            if w.get("approximation"):
                acc += f"<br><span class=cit>{v(view, f'{wq}.approximation')}</span>"
            vs = v(view, f"{wq}.net_minus_cdi_pp")
            if w.get("pct_of_cdi") is not None:
                vs += f"<br><span class=v>{v(view, f'{wq}.pct_of_cdi')}</span>"
            elif w.get("pct_of_cdi_reason_code") in CREDIT_NA_CODES:
                vs, na = vs + "<br>n/a¹", True
            rows.append([asset, label, acc, v(view, f"{wq}.cdi_pct"), vs])
    if not rows:
        return ""
    out = [f'<h3>Retorno contratado <span class="tag est">não é retorno medido</span></h3>',
           f"<p class=cit>{v(view, f'{b}.contracted_note')}</p>",
           _table([("Linha e taxa", False), ("Janela", False), ("Retorno contratado", True), ("CDI nas mesmas datas", True),
                   ("Contratado menos CDI (e % do CDI)", True)], rows)]
    if na and r.get("pct_of_cdi_credit_note"):
        out.append(f"<p class=cit>¹ {v(view, f'{b}.pct_of_cdi_credit_note')}.</p>")
    return "\n".join(out)


def _contribution_html(view: dict, windows: tuple[str, ...] = ("12m", "6m")) -> str:
    """Engine 1.15: how much each line added to the return of the evaluated part, per window, back-cast from today's
    values (the statement has no flows). Labelled retroactive; the total is the evaluated part's return with its
    coverage, never the portfolio's. Lines are in statement order."""
    c = (view.get("returns") or {}).get("contribution")
    if not c or not c.get("windows"):
        return ""
    b = "returns.contribution"
    out = [f'<h3>Contribuição por posição <span class="tag est">{v(view, f"{b}.label")}</span></h3>',
           f"<p class=cit>{v(view, f'{b}.note')}</p>"]
    for i, w in enumerate(c["windows"]):
        if w.get("id") not in windows:
            continue
        q = f"{b}.windows[{i}]"
        label = e(WINDOW_LABEL.get(w.get("id"), w.get("id")))
        if w.get("status") != "avaliado":
            out.append(f'<p>{label}: <span class="tag unk">não avaliado</span> {v(view, f"{q}.reason")}.</p>')
            continue
        rows = []
        for k, ln in enumerate(w.get("lines") or []):
            lq = f"{q}.lines[{k}]"
            rows.append([f"{v(view, f'{lq}.line_id')} {v(view, f'{lq}.instrument')}", v(view, f"{lq}.net_return_pct"),
                         v(view, f"{lq}.start_weight_pct"), v(view, f"{lq}.contribution_pp")])
        out.append(f"<p><strong>{label}</strong>: soma das contribuições = retorno só das {v(view, f'{q}.n_lines')} linhas "
                   f"avaliadas, <span class=v>{v(view, f'{q}.covered_return_pct')}</span> ({v(view, f'{q}.coverage_portfolio_value_pct')} "
                   "do valor da carteira); não é o retorno da carteira.</p>")
        out.append(_table([("Linha", False), ("Retorno líquido", True), ("Peso no início (retroativo)", True),
                           ("Contribuição", True)], rows))
    return "\n".join(out)


def _returns_summary(view: dict) -> str:
    """One 12-month row per evaluated method, including C with an explicit contracted label; no combined return."""
    r = view.get("returns") or {}
    b = "returns"
    rows = []
    na_reasons: list[str] = []
    for i, ln in enumerate(r.get("lines") or []):
        w = next(((j, w) for j, w in enumerate(ln.get("windows") or []) if w.get("id") == "12m"), None)
        q = f"{b}.lines[{i}]"
        name = v(view, f"{q}.instrument")

        if w and w[1].get("status") == "avaliado":
            j, win = w
            wq = f"{q}.windows[{j}]"
            if ln.get("without_distributions"):
                name += '<br><span class="tag unk">sem proventos</span>'
            if ln.get("basis") == "curva_securitizadora":
                name += '<br><span class="tag est">valor na curva</span>'
            cdi = v(view, f"{wq}.cdi_pct") if win.get("cdi_pct") is not None else "—"
            diff = v(view, f"{wq}.net_minus_cdi_pp") if win.get("cdi_pct") is not None else "—"
            if win.get("pct_of_cdi") is not None:
                pct_cdi = f"<span class=v>{v(view, f'{wq}.pct_of_cdi')}</span>"
            else:
                pct_cdi = "n/a"
                reason = v(view, f"{wq}.pct_of_cdi_reason") if win.get("pct_of_cdi_reason") else "não calculado pelo motor"
                if reason not in na_reasons:
                    na_reasons.append(reason)
            rows.append([name, v(view, f"{q}.method_label") or "—",
                         f"<span class=v>{v(view, f'{wq}.net_return_pct')}</span>", cdi, diff, pct_cdi])

        # Method C is kept in its own engine block, but the owner chose to show its 12m number in this table.
        c = ln.get("contracted")
        cw = next(((j, x) for j, x in enumerate(c.get("windows") or []) if x.get("id") == "12m"), None) if c else None
        if cw and cw[1].get("status") == "avaliado":
            j, win = cw
            wq = f"{q}.contracted.windows[{j}]"
            rate = v(view, f"{q}.contracted.taxa_texto")
            name_c = name + (f'<br><span class="cit">taxa impressa: {rate}</span>' if rate != "—" else "")
            cdi = v(view, f"{wq}.cdi_pct") if win.get("cdi_pct") is not None else "—"
            diff = v(view, f"{wq}.net_minus_cdi_pp") if win.get("cdi_pct") is not None else "—"
            if win.get("pct_of_cdi") is not None:
                pct_cdi = f"<span class=v>{v(view, f'{wq}.pct_of_cdi')}</span>"
            else:
                pct_cdi = "n/a"
                reason = v(view, f"{wq}.pct_of_cdi_reason") if win.get("pct_of_cdi_reason") else "não calculado pelo motor"
                if reason not in na_reasons:
                    na_reasons.append(reason)
            value = f"<span class=v>{v(view, f'{wq}.accrual_pct')}</span>"
            if win.get("approximation"):
                value += f'<br><span class="cit">{v(view, f"{wq}.approximation")}</span>'
            rows.append([name_c, "C · Retorno contratado", value, cdi, diff, pct_cdi])
    cov = next((i for i, c in enumerate(r.get("coverage") or []) if c.get("id") == "12m"), None)
    out = [f"<p class=cit>{v(view, f'{b}.note')}</p>"]
    if rows:
        out.append(_table([("Posição", False), ("Método", False), ("Retorno na janela de 12 meses", True),
                           ("CDI nas mesmas datas", True), ("Retorno menos CDI (p.p.)", True), ("% do CDI", True)], rows)
                   .replace("<table>", '<table class="ret-cdi">', 1))
        if na_reasons:
            # a reason ends in "p.p." or a period: strip it, or the footnote reads "p.p.."
            out.append("<p class=cit>n/a em % do CDI: " + "; ".join(r.rstrip(". ") for r in na_reasons) + ".</p>")
    else:
        out.append("<p>Nenhuma posição teve retorno de 12 meses avaliado.</p>")
    if cov is not None:
        out.append(f"<p class=cit>Posições com retorno avaliado: {v(view, f'{b}.coverage[{cov}].n_evaluated')} de "
                   f"{v(view, f'{b}.n_lines')}, {v(view, f'{b}.coverage[{cov}].coverage_portfolio_value_pct')} do valor da carteira. "
                   "Nas demais, a janela não atende aos critérios do método ou a série não existe; o motivo de cada uma, a janela de 6 meses, a volatilidade e a queda "
                   'máxima estão no <a href="#s-retorno-por-posicao-em-detalhe">anexo</a>.</p>')
        if (r.get("coverage") or [])[cov].get("n_contracted"):
            out.append(f"<p class=cit>As linhas C aparecem nesta tabela como retorno contratado, não realizado nem marcado a mercado. "
                       "Continuam fora da cobertura medida e da contribuição: "
                       f"{v(view, f'{b}.coverage[{cov}].n_contracted')} linha(s), "
                       f"{v(view, f'{b}.coverage[{cov}].contracted_coverage_portfolio_value_pct')} do valor da carteira.</p>")
    return "\n".join(out)


def _fee_drag_html(w: dict) -> str:
    """The fee per point of gross return and the Sharpe the fee takes, each with the engine's own note; a value outside
    every aggregate (gross at or below zero) is marked so."""
    parts = []
    if w.get("fee_per_point") is not None:
        t = f"taxa por ponto: <span class=v>{v(w, 'fee_per_point')}</span>"
        if w.get("fee_pct_period") is not None:
            t += f" (taxa do período {v(w, 'fee_pct_period')})"
        if w.get("fee_per_point_excluded_from_aggregates"):
            t += ' <span class="tag unk">fora de qualquer média ou ranking</span>'
        parts.append(t)
    elif w.get("fee_reason"):
        parts.append(f"<span class=cit>{v(w, 'fee_reason')}</span>")
    if w.get("sharpe_drag") is not None:
        parts.append(f"perda de Sharpe: <span class=v>{v(w, 'sharpe_drag')}</span>")
    elif w.get("sharpe_drag_note") and w.get("fee_status") == "ok":
        parts.append(f"<span class=cit>perda de Sharpe: {v(w, 'sharpe_drag_note')}</span>")
    return "<br>".join(parts) or "—"
