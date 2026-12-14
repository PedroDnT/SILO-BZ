"""Concentration: issuer, maturity ladder, FGC and manager."""

from __future__ import annotations

from src.portfolio.report import charts
from src.portfolio.report.sections._html import _cap, _table, e, SECTION_STATUS_LABELS, v
from src.portfolio.report.sections._view import _line_ids, _opt_reason, _prov
from src.portfolio.sections import reason_text


def project(eng: dict) -> dict | None:
    """Engine 1.7: issuer as printed, maturity ladder and the FGC check, copied (every figure is the engine's)."""
    c = eng.get("concentration")
    if not isinstance(c, dict):
        return None
    iss, lad, fgc = c.get("issuer") or {}, c.get("maturity_ladder") or {}, c.get("fgc") or {}
    return {
        "status": c.get("status"),
        "issuer": {
            "status": iss.get("status"), "label": iss.get("label"), "basis": iss.get("basis"),
            "direct_credit_value_brl": iss.get("direct_credit_value_brl"),
            "direct_credit_weight_pct": iss.get("direct_credit_portfolio_pct"),
            "groups": [{"issuer": g.get("issuer_as_printed"), "line_ids": _line_ids(g.get("line_nos")), "tipos": g.get("tipos"),
                        "value_brl": g.get("value_brl"), "weight_pct": g.get("portfolio_pct"),
                        "share_of_direct_credit_pct": g.get("direct_credit_pct")} for g in iss.get("groups") or []],
            "not_printed_line_ids": _line_ids(iss.get("not_printed_line_nos")),
        },
        "maturity_ladder": {
            "status": lad.get("status"), "basis": lad.get("basis"),
            "buckets": [{"bucket": b.get("bucket"), "value_brl": b.get("value_brl"), "weight_pct": b.get("portfolio_pct"),
                         "line_ids": _line_ids(b.get("line_nos"))} for b in lad.get("buckets") or []],
            "by_year": [{"year": y.get("year"), "value_brl": y.get("value_brl"), "weight_pct": y.get("portfolio_pct"),
                         "line_ids": _line_ids(y.get("line_nos"))} for y in lad.get("by_year") or []],
            "no_maturity": {"bucket": (lad.get("no_maturity") or {}).get("bucket"),
                            "value_brl": (lad.get("no_maturity") or {}).get("value_brl"),
                            "weight_pct": (lad.get("no_maturity") or {}).get("portfolio_pct")},
        },
        "fgc": {
            "status": fgc.get("status"), "label": fgc.get("label"), "rule": fgc.get("rule"), "scope_note": fgc.get("scope_note"),
            "limit_brl": fgc.get("limit_brl"), "n_above_limit": fgc.get("n_above_limit"),
            "issuers": [{"issuer": g.get("issuer_as_printed"), "line_ids": _line_ids(g.get("line_nos")), "tipos": g.get("tipos"),
                         "eligible_value_brl": g.get("eligible_value_brl"), "above_limit": g.get("above_limit"),
                         "excess_brl": g.get("excess_brl")} for g in fgc.get("issuers") or []],
        },
        "manager": _manager_view(c.get("manager") or {}),
        "fund_liquidity": {"status": (c.get("fund_liquidity") or {}).get("status"),
                           "reason": reason_text((c.get("fund_liquidity") or {}).get("reason_code"))},
    }


def _manager_view(m: dict) -> dict:
    """Engine 1.9: the fund value by manager (``gestor_id``, the filed value), copied; 1.8 had only a status."""
    out = {"status": m.get("status"), "reason": _opt_reason(m.get("reason_code"))}
    if "groups" not in m:
        out["reason"] = reason_text(m.get("reason_code"))
        return out
    out.update({
        "label": m.get("label"), "basis": m.get("basis"),
        "fund_value_brl": m.get("fund_value_brl"), "fund_value_weight_pct": m.get("fund_value_portfolio_pct"),
        "groups": [{"gestor_id": g.get("gestor_id"), "gestor_name": g.get("gestor_name"), "line_ids": _line_ids(g.get("line_nos")),
                    "value_brl": g.get("value_brl"), "weight_pct": g.get("portfolio_pct"), "share_of_funds_pct": g.get("fund_value_pct"),
                    "provenance": _prov(g.get("sources"))} for g in m.get("groups") or []],
        "without_gestor_line_ids": _line_ids(m.get("without_gestor_line_nos")),
        "without_gestor_value_brl": m.get("without_gestor_value_brl"),
    })
    return out


def render(view: dict) -> str:
    """Engine 1.7: issuer as printed (direct credit), maturity ladder, the FGC check; all from the statement."""
    c = view.get("concentration") or {}
    out = []
    iss = c.get("issuer") or {}
    out.append("<h3>Emissores de crédito direto</h3>")
    if iss.get("groups"):
        out.append(f"<p class=cit>{v(view, 'concentration.issuer.label')}. Base: {v(view, 'concentration.issuer.basis')}. "
                   f"Crédito direto na carteira: {v(view, 'concentration.issuer.direct_credit_value_brl')} "
                   f"({v(view, 'concentration.issuer.direct_credit_weight_pct')}).</p>")
        rows = []
        for i, _g in enumerate(iss["groups"]):
            q = f"concentration.issuer.groups[{i}]"
            rows.append([v(view, f"{q}.issuer"), e(", ".join(_g.get("tipos") or [])), e(", ".join(_g.get("line_ids") or [])),
                         v(view, f"{q}.value_brl"), v(view, f"{q}.weight_pct"), v(view, f"{q}.share_of_direct_credit_pct")])
        out.append(_table([("Emissor (como impresso)", False), ("Tipos", False), ("Linhas", False), ("Valor", True),
                           ("Peso na carteira", True), ("Peso no crédito direto", True)], rows))
        out.append(charts.issuer_chart(view))
    else:
        out.append("<p>Nenhum crédito direto na carteira.</p>")
    fidx = charts.fund_positions(view)
    if fidx:
        out.append("<h3>Maiores posições em fundos</h3>")
        out.append(_table([("Linha", False), ("Fundo", False), ("Valor", True), ("Peso", True)],
                          [[v(view, f"lines[{i}].line_id"),
                            v(view, f"lines[{i}].fund_name") if view["lines"][i].get("fund_name") else v(view, f"lines[{i}].instrument"),
                            v(view, f"lines[{i}].value_brl"), v(view, f"lines[{i}].weight_pct")] for i in fidx]))
        out.append(charts.fund_chart(view))
    lad = c.get("maturity_ladder") or {}
    out.append("<h3>Vencimentos</h3>")
    if lad.get("status") == "complete":
        out.append(f"<p class=cit>{v(view, 'concentration.maturity_ladder.basis')}.</p>")
        rows = [[v(view, f"concentration.maturity_ladder.buckets[{i}].bucket"),
                 e(", ".join(b.get("line_ids") or [])) or "—",
                 v(view, f"concentration.maturity_ladder.buckets[{i}].value_brl"),
                 v(view, f"concentration.maturity_ladder.buckets[{i}].weight_pct")]
                for i, b in enumerate(lad.get("buckets") or [])]
        rows.append([v(view, "concentration.maturity_ladder.no_maturity.bucket"), "—",
                     v(view, "concentration.maturity_ladder.no_maturity.value_brl"),
                     v(view, "concentration.maturity_ladder.no_maturity.weight_pct")])
        out.append(_table([("Prazo até o vencimento", False), ("Linhas", False), ("Valor", True), ("Peso", True)], rows))
        years = lad.get("by_year") or []
        if years:
            yrows = [[v(view, f"concentration.maturity_ladder.by_year[{i}].year"), e(", ".join(y.get("line_ids") or [])),
                      v(view, f"concentration.maturity_ladder.by_year[{i}].value_brl"),
                      v(view, f"concentration.maturity_ladder.by_year[{i}].weight_pct")] for i, y in enumerate(years)]
            out.append(_table([("Ano do vencimento", False), ("Linhas", False), ("Valor", True), ("Peso", True)], yrows))
            out.append(charts.maturity_chart(view))
    else:
        out.append("<p>Nenhuma linha com vencimento impresso no extrato.</p>")
    fgc = c.get("fgc") or {}
    out.append("<h3>FGC por emissor</h3>")
    if fgc.get("status") == "complete":
        out.append(f"<p class=cit>{v(view, 'concentration.fgc.rule')}. {v(view, 'concentration.fgc.scope_note')}</p>")
        rows = []
        for i, g in enumerate(fgc.get("issuers") or []):
            q = f"concentration.fgc.issuers[{i}]"
            flag = (f'<span class="tag unk">acima de {v(view, "concentration.fgc.limit_brl")} '
                    f'(excede {v(view, f"{q}.excess_brl")}); {v(view, "concentration.fgc.label")}</span>'
                    if g.get("above_limit") else "dentro do limite")
            rows.append([v(view, f"{q}.issuer"), e(", ".join(g.get("tipos") or [])), e(", ".join(g.get("line_ids") or [])),
                         v(view, f"{q}.eligible_value_brl"), flag])
        out.append(_table([("Emissor (como impresso)", False), ("Tipos", False), ("Linhas", False), ("Soma coberta", True),
                           ("Limite", False)], rows))
    else:
        out.append("<p>Nenhum CDB, LCI ou LCA na carteira.</p>")
    out.append(_manager_html(view))
    if not view.get("liquidity") and (c.get("fund_liquidity") or {}).get("status") not in (None, "complete"):
        out.append(f'<p><span class="tag unk">Liquidez dos fundos: não avaliada</span> {v(view, "concentration.fund_liquidity.reason")}.</p>')
    return "\n".join(out)


def _manager_html(view: dict) -> str:
    """Engine 1.9: fund value by manager (the filed gestor_id), with the chart; a 1.8 document says "não avaliada"."""
    m = (view.get("concentration") or {}).get("manager") or {}
    if not m:
        return ""
    if "groups" not in m:
        if m.get("status") not in (None, "complete"):
            return f'<p><span class="tag unk">Concentração por gestor: não avaliada</span> {v(view, "concentration.manager.reason")}.</p>'
        return ""
    out = ["<h3>Concentração por gestora</h3>"]
    if m.get("groups"):
        out.append(f"<p class=cit>{_cap(v(view, 'concentration.manager.label'))}. Valor em fundos com CNPJ: "
                   f"{v(view, 'concentration.manager.fund_value_brl')} ({v(view, 'concentration.manager.fund_value_weight_pct')}).</p>")
        rows = []
        for i, g in enumerate(m["groups"]):
            q = f"concentration.manager.groups[{i}]"
            rows.append([v(view, f"{q}.gestor_name"), v(view, f"{q}.gestor_id"), e(", ".join(g.get("line_ids") or [])),
                         v(view, f"{q}.value_brl"), v(view, f"{q}.weight_pct"), v(view, f"{q}.share_of_funds_pct")])
        out.append(_table([("Gestora (como arquivada)", False), ("Identificador arquivado", False), ("Linhas", False),
                           ("Valor", True), ("Peso na carteira", True), ("Peso nos fundos", True)], rows))
        out.append(charts.manager_chart(view))
    if m.get("without_gestor_line_ids"):
        out.append(f'<p><span class="tag unk">sem gestor informado</span> Linhas: {e(", ".join(m["without_gestor_line_ids"]))}; '
                   f'valor {v(view, "concentration.manager.without_gestor_value_brl")}.</p>')
    if m.get("status") in ("partial", "unknown") and m.get("reason"):
        out.append(f'<p><span class="tag unk">{e(SECTION_STATUS_LABELS.get(m["status"], m["status"]))}</span> '
                   f'{v(view, "concentration.manager.reason")}.</p>')
    return "\n".join(out)
