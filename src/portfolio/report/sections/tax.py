"""Fee paid and tax per position, pension regimes and the rules files."""

from __future__ import annotations

from typing import Any

from src.portfolio.report import labels as reader_text
from src.portfolio.report.sections._html import _table, e, SECTION_STATUS_LABELS, v
from src.portfolio.report.sections._view import _line_ids, _opt_reason, _pick, _prov, _section_reason


def _no_rule_source(x: Any) -> Any:
    """A tax node without its ``rule_source`` dicts and ``sources`` (the URL, the quote and the call stay in the engine
    JSON; the article is kept)."""
    if isinstance(x, dict):
        return {k: _no_rule_source(v) for k, v in x.items() if not k.endswith("rule_source") and k != "sources"}
    if isinstance(x, list):
        return [_no_rule_source(v) for v in x]
    return x


_TAX_TOP_COPY = ("status", "position_date", "note", "rules_note", "n_lines", "n_with_rule", "n_without_rule", "n_tax_estimated", "n_fee_estimated")
_TAX_RULES_FILE_COPY = ("file", "instrument", "version", "valid_from", "valid_to", "in_force", "not_verified")
_TAX_FLAG_COPY = ("id", "flagged", "rate_pct", "text", "article", "computed")


def project(eng: dict) -> dict | None:
    """Engine 1.11: fee paid and tax per position, copied (every figure is the engine's), line numbers as ``L<n>``.

    Every reason is the fixed text of its code. The R$ tax is the engine's ``estimate.tax_brl`` or nothing; the view
    holds no portfolio total of tax and picks neither pension regime."""
    t = eng.get("tax")
    if not isinstance(t, dict):
        return None
    lines = []
    fee_basis = {fl.get("line_no"): (fl.get("headline") or {}).get("basis") for fl in (eng.get("fees") or {}).get("lines") or []}
    for ln in t.get("lines") or []:
        tax = ln.get("tax") or {}
        est = tax.get("estimate") or {}
        fee = dict(ln.get("fee") or {})
        # the ETF's third-party fee says where it comes from in the fee block's own words
        fee["third_party_label"] = fee_basis.get(ln.get("line_no")) if fee.get("third_party") else None
        tax_v = _no_rule_source({k: v for k, v in tax.items() if k not in ("estimate", "reason")})
        tax_v.update(status_label=reader_text.TAX_STATUS.get(tax.get("status")), rate_text=reader_text.tax_rate_text(tax),
                     instrument_label=reader_text.tax_instrument_label(tax))
        for c in tax_v.get("candidates") or []:
            c["rate_today_text"] = reader_text.pct_text(c.get("rate_today_pct"))
        tax_v["reason"] = _opt_reason(tax.get("reason_code"))
        tax_v["act"] = (tax.get("rule_source") or {}).get("act")
        tax_v["estimate"] = {**_no_rule_source({k: v for k, v in est.items() if k != "reason"}),
                             "reason": _opt_reason(est.get("reason_code"))}
        lines.append({
            "line_id": f"L{ln['line_no']}", "instrument": ln.get("linha_extrato"), "tipo": ln.get("tipo"),
            "value_brl": ln.get("valor_brl"),
            "fee": _no_rule_source(fee),
            "holding": _no_rule_source(ln.get("holding") or {}),
            "tax": tax_v,
            "pension": ({**_no_rule_source(ln["pension"]), "regime_label": reader_text.PENSION_REGIME,
                         "base_text": reader_text.PENSION_BASE, "irrevocable_text": reader_text.PENSION_IRREVOCABLE}
                        if ln.get("pension") else None),
            "optimization": _no_rule_source(ln.get("optimization") or []),
            "iof": _no_rule_source(ln.get("iof")) if ln.get("iof") else None,
            "regime": _no_rule_source(ln.get("regime")) if ln.get("regime") else None,
            "a_conferir": [_pick(a, ("id", "text", "label", "decides_rate")) for a in ln.get("a_conferir") or []],
            "provenance": _prov(fee.get("sources"), est.get("sources")),
        })
    person = t.get("person") or {}
    labels = {k: v for k, v in (t.get("labels") or {}).items() if k != "date_missing"}  # a template with {lo}/{hi}
    return {
        **_pick(t, _TAX_TOP_COPY),
        "reason": _section_reason(t),
        "labels": labels,
        "rules_files": [_pick(f, _TAX_RULES_FILE_COPY) for f in t.get("rules_files") or []],
        "not_covered": [_pick(x, ("tipo", "text")) for x in t.get("not_covered") or []],
        "person": {
            "flags": [{**_pick(f, _TAX_FLAG_COPY), "line_ids": _line_ids(f.get("line_nos"))} for f in person.get("flags") or []],
            "minimum_tax": _no_rule_source(person.get("minimum_tax")) if person.get("minimum_tax") else None,
            "a_conferir": _no_rule_source(person.get("a_conferir") or []),
        },
        "lines": lines,
    }


TAX_STATUS_PLAIN = ("isento", "aliquota_hoje")  # a rate in force without a condition: no "a conferir" tag


def _tax_fee_html(f: dict) -> str:
    """The fee paid in R$ a year, as the fee block's headline: an estimate, a range, or the fee block's own label."""
    st = f.get("status")
    if st == "estimada":
        out = (f"<span class=v>{v(f, 'per_year_brl')}</span> por ano<br>"
               f"<span class=cit>{v(f, 'rate_pct_year')} a.a.</span>")
    elif st == "faixa":
        out = (f"<span class=v>{v(f, 'per_year_min_brl')}</span> a "
               f"<span class=v>{v(f, 'per_year_max_brl')}</span> por ano<br>"
               f"<span class=cit>{v(f, 'rate_min_pct_year')} a {v(f, 'rate_max_pct_year')} a.a.</span>")
    else:
        return f"<span class=cit>{v(f, 'fee_status')}</span>" if f.get("fee_status") else "—"
    out += f' <span class="tag est">{v(f, "label")}</span>'
    if f.get("third_party"):
        out += f"<br><span class=cit>{v(f, 'third_party_label')}</span>"
    if (f.get("loading") or {}).get("text"):
        out += f"<br><span class=cit>{v(f, 'loading.text')}</span>"
    return out


def _tax_rate_html(t: dict) -> str:
    """The rate in force with its article, "isento" with its article, the bracket, or why there is no rule."""
    st = t.get("status")
    tag = f'<span class="tag {"" if st in TAX_STATUS_PLAIN else "unk"}">{v(t, "status_label")}</span>'
    if st == "sem_regra":
        return f"{tag}<br><span class=cit>{v(t, 'reason')}</span>"
    if st == "previdencia":
        return f"{tag}<br><span class=cit>dois regimes, ver Previdência abaixo</span>"
    out = ""
    if t.get("rate_text"):
        out = f"<span class=v>{v(t, 'rate_text')}</span>"
        if t.get("instrument_label"):
            out += f" <span class=cit>({v(t, 'instrument_label')})</span>"
        if t.get("article"):
            out += f"<br><span class=cit>{v(t, 'article')}</span>"
    if t.get("bracket"):
        out += ("<br>" if out else "") + f"<span class=cit>{v(t, 'bracket.text')}</span>"
        if not t.get("rate_text"):
            arts = [f"{v(t, f'candidates[{j}].label')}: {v(t, f'candidates[{j}].article')}"
                    for j, c in enumerate(t.get("candidates") or []) if c.get("article")]
            if arts:
                out += f"<br><span class=cit>{'; '.join(arts)}</span>"
    if st in TAX_STATUS_PLAIN:
        return out
    return f"{out}<br>{tag}" if out else tag


def _tax_brl_html(t: dict) -> str:
    """The tax in R$ only when the engine computed it (an estimate); otherwise the bracket or the fixed reason."""
    est = t.get("estimate") or {}
    if t.get("status") == "sem_regra":
        return "—"  # the rate column already says why
    if est.get("tax_brl") is not None:
        return (f"<span class=v>{v(t, 'estimate.tax_brl')}</span> "
                f'<span class="tag est">{v(t, "estimate.label")}</span>'
                f"<br><span class=cit>{v(t, 'estimate.rate_pct')} sobre o ganho de 12 meses de "
                f"{v(t, 'estimate.gain_12m_brl')} (retorno de {v(t, 'estimate.net_return_12m_pct')})</span>")
    if t.get("bracket") and est.get("reason_code") != "isento_sem_imposto":
        return f"<span class=cit>sem valor em R$: {v(t, 'bracket.text')}</span>"
    if est.get("reason"):
        return f"<span class=cit>{v(t, 'estimate.reason')}</span>"
    return "—"


def render(view: dict) -> str:
    """Engine 1.11: fee paid and tax per position. No portfolio total of tax; the pension regimes side by side, neither
    picked; the optimization facts labelled "informativo; não é recomendação"; IOF only when the engine has it."""
    tx = view.get("tax") or {}
    b = "tax"
    out = [f"<p class=cit>{v(view, f'{b}.note')}</p>"]
    rows = []
    for i, ln in enumerate(tx.get("lines") or []):
        q = f"{b}.lines[{i}]"
        h = ln.get("holding") or {}
        hold = (f"aplicação em {v(view, f'{q}.holding.data_aplicacao')} ({v(view, f'{q}.holding.days_held')} dias)"
                if h.get("data_aplicacao") else v(view, f"{q}.holding.text"))
        check = "<br>".join(f"<span class=cit>{v(view, f'{q}.a_conferir[{j}].text')}</span>"
                            for j in range(len(ln.get("a_conferir") or [])))
        if check:
            check = f'<span class="tag unk">{v(view, f"{q}.a_conferir[0].label")}</span><br>{check}'
        rows.append([f"{v(view, f'{q}.line_id')} {v(view, f'{q}.instrument')}<br><span class=cit>{hold}</span>",
                     _tax_fee_html(ln.get("fee") or {}), _tax_rate_html(ln.get("tax") or {}),
                     _tax_brl_html(ln.get("tax") or {}), check or "—"])
    out.append(_table([("Linha", False), ("Taxa paga", False), ("Imposto: alíquota em vigor", False),
                       ("Imposto em R$", False), ("A conferir", False)], rows))
    out.append(_pension_html(view))
    out.append(_tax_info_html(view))
    iof = [(i, ln) for i, ln in enumerate(tx.get("lines") or []) if ln.get("iof")]
    if iof:
        items = []
        for i, ln in iof:
            q = f"{b}.lines[{i}].iof"
            t = f"{v(view, f'{b}.lines[{i}].line_id')}: {v(view, f'{q}.text')}"
            if ln["iof"].get("rate_pct") is not None:
                t += f" (alíquota {v(view, f'{q}.rate_pct')})"
            if ln["iof"].get("article"):
                t += f" <span class=cit>{v(view, f'{q}.article')}</span>"
            items.append(f"<li>{t}</li>")
        out.append("<h3>IOF</h3><ul>" + "".join(items) + "</ul>")
    reg = [(i, ln) for i, ln in enumerate(tx.get("lines") or []) if ln.get("regime")]
    if reg:  # #1368: IR and IOF of the regime in force for CRI and CRA, each with its article
        items = []
        for i, ln in reg:
            for j, r in enumerate(ln["regime"].get("results") or []):
                q = f"{b}.lines[{i}].regime.results[{j}]"
                t = f"{v(view, f'{b}.lines[{i}].line_id')} {e(r['tax'].upper())}: {v(view, f'{q}.reason')}"
                if r.get("article"):
                    t += f" <span class=cit>{v(view, f'{q}.article')}</span>"
                items.append(f"<li>{t}</li>")
        out.append("<h3>Regime em vigor por evento</h3><ul>" + "".join(items) + "</ul>")
    person = tx.get("person") or {}
    items = []
    for j, f in enumerate(person.get("flags") or []):
        if not f.get("flagged"):
            continue
        q = f"{b}.person.flags[{j}]"
        items.append(f"<li>{v(view, f'{q}.text')}. Linhas: {e(', '.join(f.get('line_ids') or []))}. "
                     f"<span class=cit>{v(view, f'{q}.article')}; não calculado</span></li>")
    if person.get("minimum_tax"):
        q = f"{b}.person.minimum_tax"
        items.append(f"<li>Tributação mínima: {v(view, f'{q}.text')}. <span class=cit>{v(view, f'{q}.article')}</span></li>")
    if items:
        out.append("<h3>Na pessoa física (sinalizado, sem valor)</h3><ul>" + "".join(items) + "</ul>")
    nc = tx.get("not_covered") or []
    if nc:
        out.append("<p class=cit>Sem regra de imposto: " + " ".join(v(view, f"{b}.not_covered[{j}].text") for j in range(len(nc))) + "</p>")
    if tx.get("status") in ("partial", "unknown") and tx.get("reason"):
        out.append(f'<p><span class="tag unk">{e(SECTION_STATUS_LABELS.get(tx["status"], tx["status"]))}</span> {v(view, f"{b}.reason")}.</p>')
    return "\n".join(out)


def _pension_html(view: dict) -> str:
    """PGBL and VGBL lines: the regressive and the progressive regime in two columns, neither picked (#613)."""
    lines = [(i, ln) for i, ln in enumerate((view.get("tax") or {}).get("lines") or []) if ln.get("pension")]
    if not lines:
        return ""
    out = ["<h3>Previdência (PGBL e VGBL): os dois regimes, nenhum indicado</h3>"]
    for i, ln in lines:
        q = f"tax.lines[{i}].pension"
        pe = ln["pension"]
        plan = v(view, f"{q}.plan") if pe.get("plan") else "plano não impresso no extrato"
        head = f"<p>{v(view, f'tax.lines[{i}].line_id')} {v(view, f'tax.lines[{i}].instrument')}: {plan}"
        if pe.get("base"):
            head += f"; imposto sobre {v(view, f'{q}.base')}"
        head += f". Regime: {v(view, f'{q}.regime_label')}.</p>"
        reg = pe.get("regressive") or {}
        table = "<br>".join(_bracket_years(row)
                            for j, row in enumerate(reg.get("table") or []))
        left = f"{v(view, f'{q}.regressive.text')}<br><span class=cit>{table}</span><br><span class=cit>{v(view, f'{q}.regressive.article')}</span>"
        right = (f"{v(view, f'{q}.progressive.text')}<br><span class=cit>{v(view, f'{q}.progressive.article')}</span>")
        out.append(head + _table([("Regime regressivo", False), ("Regime progressivo", False)], [[left, right]]))
        out.append(f"<p class=cit>{v(view, f'{q}.base_text')} {v(view, f'{q}.irrevocable_text')}</p>")
    return "\n".join(out)


def _bracket_years(row: dict) -> str:
    """One row of the regressive table: "até 2 anos", "acima de 2 até 4 anos", "acima de 10 anos" (open ends as filed)."""
    lo, hi = row.get("over_years"), row.get("up_to_years")
    if not lo:
        span = f"até {v(row, 'up_to_years')} anos"
    elif hi is None:
        span = f"acima de {v(row, 'over_years')} anos"
    else:
        span = f"acima de {v(row, 'over_years')} até {v(row, 'up_to_years')} anos"
    return f"{span}: {v(row, 'rate_pct')}"


def _tax_info_html(view: dict) -> str:
    """The optimization facts of each line (next bracket, gross-up equivalence, come-cotas), each labelled
    "informativo; não é recomendação"."""
    items = []
    for i, ln in enumerate((view.get("tax") or {}).get("lines") or []):
        for j, _o in enumerate(ln.get("optimization") or []):
            q = f"tax.lines[{i}].optimization[{j}]"
            items.append(f"<li>{v(view, f'tax.lines[{i}].line_id')}: {v(view, f'{q}.text')} "
                         f'<span class="tag est">{v(view, f"{q}.label")}</span></li>')
    if not items:
        return ""
    return "<h3>Fatos de imposto por posição (informativo; não é recomendação)</h3><ul>" + "".join(items) + "</ul>"
