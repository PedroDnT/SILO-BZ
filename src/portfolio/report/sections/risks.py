"""Principais riscos: the risk table and its thresholds."""

from __future__ import annotations

from src.portfolio.report.sections._html import _table, e, v
from src.portfolio.report.sections._view import _line_ids, _pick, _prov
from src.portfolio.report.values import format_as, MONTH


_RISKS_COPY = ("status", "title", "note", "severity_rule", "thresholds", "counts")


def project(eng: dict) -> dict | None:
    """Engine 1.8: "Principais riscos", copied. ``table_only`` (the attention-level movement count) stays in the view
    for the table and is dropped from what the Redator sees; ``text_allowed`` tells the Revisor which rows the text
    may cite."""
    r = eng.get("risks")
    if not isinstance(r, dict):
        return None
    rows = []
    for row in r.get("rows") or []:
        out = {k: v for k, v in row.items() if k not in ("sources", "line_nos", "reason")}
        out["line_ids"] = _line_ids(row.get("line_nos"))
        # a not-evaluated or not-applicable row says why with the fixed text of its code, never free text
        out["reason"] = row.get("reason") if row.get("status") != "avaliado" else None
        out["provenance"] = _prov(row.get("sources"))
        rows.append(out)
    return {**_pick(r, _RISKS_COPY), "rows": rows}


SEVERITY_CLASS = {"atencao": "sev-a", "moderado": "sev-m", "baixo": "sev-b"}


def _threshold_text(th: dict) -> str:
    parts = []
    for level, word in (("atencao", "atenção"), ("moderado", "moderado")):
        for unit in ("pct", "count"):
            key = f"{level}_above_{unit}"
            if th.get(key) is not None:
                parts.append(f"{word} &gt; {v(th, f'{key}')}")
    return "<br>".join(parts) or "—"


CAVEAT_SEP = "; a conferir: "


def _risk_explanation(view: dict, q: str, r: dict) -> str:
    """The row's fixed explanation, with its "a conferir" clause left out only when the row's ``check_label`` (printed
    beside the level) already carries that clause word for word, so each caveat is printed once per row. A clause the
    label does not carry (e.g. ``credito_sem_fgc``'s conglomerado) stays. The engine's text is not changed."""
    expl, label = r.get("explanation") or "", r.get("check_label") or ""
    head, sep, clause = expl.partition(CAVEAT_SEP)
    if sep and label and clause.strip().rstrip(".") in label:
        return e(head)
    return v(view, f"{q}.explanation")


def render(view: dict, compact: bool = False) -> str:
    """Engine 1.8: "Principais riscos", one row per risk, the semáforo from fixed thresholds; every value a path.

    ``compact`` is the body table (report restructure, stage 3): only the rows evaluated at atenção or moderado, four
    columns (risk, value, level, what it means) and no thresholds; the full table, with the limits, is in the annex."""
    rk = view.get("risks") or {}
    out = [f"<p class=cit>{v(view, 'risks.note')} Critério: {v(view, 'risks.severity_rule')}.</p>"]
    rows = []
    for i, r in enumerate(rk.get("rows") or []):
        q = f"risks.rows[{i}]"
        if compact and not (r.get("status") == "avaliado" and r.get("severity") in ("atencao", "moderado")):
            continue
        if r.get("status") == "avaliado":
            unit = r.get("unit")
            value = f"<span class=v>{v(view, f'{q}.value_{unit}')}</span>"
            if r.get("subject"):
                value += f"<br><span class=cit>{v(view, f'{q}.subject')}</span>"
            if r.get("value_brl_detail") is not None:
                lab = f"{v(view, f'{q}.value_brl_detail_label')}: " if r.get("value_brl_detail_label") else ""
                value += f"<br><span class=cit>{lab}{v(view, f'{q}.value_brl_detail')}</span>"
            if r.get("id") == "credito_preco_marcacao" and r.get("statement_preco_brl") is not None:
                value += (f"<br><span class=cit>extrato {v(view, f'{q}.statement_preco_brl')} ({v(view, f'{q}.statement_date')}) | "
                          f"fundos {v(view, f'{q}.preco_marcacao_fundos_brl')} (CDA de {e(format_as(r.get('cda_period'), MONTH))})</span>")
            if r.get("id") == "credito_vencimento_diverge" and r.get("registry_vencimento"):
                value += (f"<br><span class=cit>extrato {v(view, f'{q}.statement_vencimento')} | "
                          f"registro {v(view, f'{q}.registry_vencimento')}</span>")
            if r.get("id") in ("indexador", "liquidez"):
                value += "<br><span class=cit>" + " · ".join(
                    f"{v(view, f'{q}.parts[{j}].group')} {v(view, f'{q}.parts[{j}].portfolio_pct')}"
                    for j, p in enumerate(r.get("parts") or [])
                    if (p.get("value_brl") or 0) > 0 or p.get("group") == "sem classificação") + "</span>"
            if (r.get("table_only") or {}).get("n_atencao"):
                value += (f"<br><span class=cit>fundos em atenção (só nesta tabela): "
                          f"{v(view, f'{q}.table_only.n_atencao')}</span>")
            sev = (f'<span class="sev {SEVERITY_CLASS.get(r.get("severity"), "")}"></span>'
                   f"{v(view, f'{q}.severity_label')}")
            if r.get("check_label"):
                sev += f'<br><span class="tag unk">{v(view, f"{q}.check_label")}</span>'
        else:
            value = "—"
            sev = f'<span class="tag unk">{v(view, f"{q}.status_label")}</span><br><span class=cit>{v(view, f"{q}.reason")}</span>'
        row = [v(view, f"{q}.risk"), value, sev,
               _risk_explanation(view, q, r) if r.get("status") == "avaliado" else v(view, f"{q}.explanation")]
        rows.append(row if compact else row + [_threshold_text(r.get("thresholds") or {})])
    if compact:
        if not rows:
            out.append("<p>Nenhuma linha avaliada ficou em atenção ou moderado. A tabela completa está no anexo.</p>")
            return "\n".join(out)
        out.append(_table([("Risco", False), ("Valor", False), ("Nível", False), ("O que significa", False)], rows)
                   .replace("<table>", '<table class="riscos">', 1))
        out.append('<p class=cit>Só as linhas em atenção ou moderado; a tabela completa, com os limites, está no anexo.</p>')
        return "\n".join(out)
    out.append(_table([("Risco", False), ("Valor", False), ("Nível", False), ("O que mede", False), ("Limites", False)], rows)
               .replace("<table>", '<table class="riscos">', 1))
    return "\n".join(out)
