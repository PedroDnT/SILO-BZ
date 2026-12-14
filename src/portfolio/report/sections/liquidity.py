"""Liquidity: the redemption ladder."""

from __future__ import annotations

import re

from src.portfolio.report import charts
from src.portfolio.report.sections._html import _table, e, SECTION_STATUS_LABELS, v
from src.portfolio.report.sections._view import _line_ids, _pick, _prov, _section_reason


_LIQUIDITY_LINE_COPY = (
    "tipo", "value_brl", "qt_dia_pagto_resgate", "tp_dia_pagto_resgate", "qt_dia_conversao_cota",
    "qt_dia_resgate_cotas", "terms_source", "terms_dt_comptc", "estrategia_corretora", "vencimento",
)
_LIQUIDITY_COPY = (
    "status", "basis", "days_note", "note", "evaluated", "above_d30_parts",
    "above_d30_total_brl", "above_d30_total_pct",
)


def project(eng: dict) -> dict | None:
    """Engine 1.9: the liquidity ladder, copied (every figure is the engine's), line numbers as ``L<n>``."""
    lq = eng.get("liquidity")
    if not isinstance(lq, dict):
        return None
    buckets = [
        {
            "bucket_id": b.get("bucket_id"), "bucket": b.get("bucket"), "value_brl": b.get("value_brl"),
            "weight_pct": b.get("portfolio_pct"), "line_ids": _line_ids(b.get("line_nos")),
            "lines": [{"line_id": f"L{x['line_no']}", **_pick(x, _LIQUIDITY_LINE_COPY), "provenance": _prov(x.get("sources"))}
                      for x in b.get("lines") or []],
        }
        for b in lq.get("buckets") or []
    ]
    return {**_pick(lq, _LIQUIDITY_COPY), "reason": _section_reason(lq), "buckets": buckets}


# engine 1.9 liquidity table: where the filed terms came from, and the broker label kept only for a pension wrapper
TERMS_SOURCE_LABEL = {"extrato": "Extrato da CVM", "lamina": "lâmina"}
PREV_WRAPPER = re.compile(r"previd|pgbl|vgbl", re.I)


def render(view: dict) -> str:
    """Engine 1.9: the liquidity ladder, every line in one bucket, with the filed redemption terms of each fund."""
    lq = view.get("liquidity") or {}
    out = [f"<p class=cit>Base: {v(view, 'liquidity.basis')}; {v(view, 'liquidity.days_note')}. {v(view, 'liquidity.note')}</p>"]
    rows = []
    for i, b in enumerate(lq.get("buckets") or []):
        q = f"liquidity.buckets[{i}]"
        terms = []
        for j, x in enumerate(b.get("lines") or []):
            lq_ = f"{q}.lines[{j}]"
            if x.get("qt_dia_pagto_resgate") is None and x.get("qt_dia_resgate_cotas") is None:
                continue
            t = f"{v(view, f'{lq_}.line_id')}: D+{v(view, f'{lq_}.qt_dia_pagto_resgate')}"
            if x.get("tp_dia_pagto_resgate"):
                t += f" {v(view, f'{lq_}.tp_dia_pagto_resgate').lower()}"
            if x.get("qt_dia_resgate_cotas"):
                t += f", carência {v(view, f'{lq_}.qt_dia_resgate_cotas')} dias"
            if x.get("terms_source"):
                # "Extrato da CVM", never a bare "extrato": the reader holds the broker's extrato in the other hand
                t += f" ({e(TERMS_SOURCE_LABEL.get(x['terms_source'], x['terms_source']))}"
                t += f" de {v(view, f'{lq_}.terms_dt_comptc')})" if x.get("terms_dt_comptc") else ")"
            if PREV_WRAPPER.search(x.get("estrategia_corretora") or ""):
                t += f" · {v(view, f'{lq_}.estrategia_corretora')}"
            terms.append(t)
        rows.append([v(view, f"{q}.bucket"), e(", ".join(b.get("line_ids") or [])) or "—",
                     "<br>".join(f"<span class=cit>{t}</span>" for t in terms) or "—",
                     v(view, f"{q}.value_brl"), v(view, f"{q}.weight_pct")])
    out.append(_table([("Faixa", False), ("Linhas", False), ("Prazo como arquivado", False), ("Valor", True), ("Peso", True)], rows))
    if lq.get("above_d30_total_pct") is not None:
        out.append(f"<p>Acima de D+30 (fundos acima de D+30, com carência, sem prazo informado e crédito direto): "
                   f"<span class=v>{v(view, 'liquidity.above_d30_total_brl')}</span> "
                   f"(<span class=v>{v(view, 'liquidity.above_d30_total_pct')}</span> da carteira).</p>")
    if lq.get("status") in ("partial", "unknown") and lq.get("reason"):
        out.append(f'<p><span class="tag unk">{e(SECTION_STATUS_LABELS.get(lq["status"], lq["status"]))}</span> {v(view, "liquidity.reason")}.</p>')
    out.append(charts.liquidity_chart(view))
    return "\n".join(out)
