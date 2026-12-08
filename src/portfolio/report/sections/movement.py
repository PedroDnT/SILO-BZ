"""Movimento incomum: a fund's movement against its class."""

from __future__ import annotations

from src.portfolio.report.sections._html import _table, v
from src.portfolio.report.sections._view import _pick, _prov, _section_reason
from src.portfolio.sections import reason_text


_MOVEMENT_LINE_COPY = (
    "cnpj", "fund_name", "month", "class", "subclass", "class_as_filed", "class_as_of",
    "n_peers", "min_peers", "own_value_pct", "class_mean_pct", "class_sd_pct",
    "z", "level", "level_label", "investigator_trigger",
)
_MOVEMENT_COPY = ("status", "month", "definition", "class_note", "levels_note", "note", "thresholds", "counts")
_MOVEMENT_NOT_EVAL_KEYS = ("line_id", "cnpj", "fund_name", "month", "class_as_filed", "n_peers", "min_peers", "reason", "provenance")


def _movement_line_view(ln: dict) -> dict:
    return {
        "line_id": f"L{ln['line_no']}",
        **_pick(ln, _MOVEMENT_LINE_COPY),
        # a reason SILO returned with the class comparison is data; a failure is a code's fixed text (engine 1.7)
        "reason": reason_text(ln.get("reason_code")) if ln.get("reason_code") else ln.get("reason"),
        "provenance": _prov(ln.get("sources")),
    }


def project(eng: dict) -> dict | None:
    """Movimento incomum. ``by_line`` holds every fund; ``table`` the funds at atencao or forte (the only place
    atencao appears); ``strong`` the funds at forte (the only fund-level path the text may cite);
    ``not_evaluated`` the funds with no verdict and their reason. Engine documents before 1.3 have no section."""
    mv = eng.get("movement")
    if not isinstance(mv, dict):
        return None
    by_line = [_movement_line_view(ln) for ln in mv.get("lines") or []]
    return {
        **_pick(mv, _MOVEMENT_COPY),
        "reason": _section_reason(mv),
        "min_peers": (mv.get("thresholds") or {}).get("min_peers"),
        "n_not_fund_lines": len(mv.get("not_applicable_lines") or []),
        "by_line": by_line,
        "table": [x for x in by_line if x["level"] in ("atencao", "forte")],
        "strong": [x for x in by_line if x["level"] == "forte"],
        "not_evaluated": [_pick(x, _MOVEMENT_NOT_EVAL_KEYS) for x in by_line if x["level"] == "nao_avaliado"],
    }


def render(view: dict) -> str:
    """Movimento incomum: the table holds the funds at atenção or forte; the funds with no verdict say why."""
    mv = view.get("movement") or {}
    out = [f"<p>Movimento incomum em <span class=v>{v(view, 'movement.month')}</span>: retorno mensal da cota de cada fundo "
           "contra o dos fundos da mesma classe ANBIMA. "
           f"Em atenção: <span class=v>{v(view, 'movement.counts.atencao')}</span>. "
           f"Forte: <span class=v>{v(view, 'movement.counts.forte')}</span>. "
           f"Normal: <span class=v>{v(view, 'movement.counts.normal')}</span>. "
           f'<span class="tag unk">não avaliado</span>: <span class=v>{v(view, "movement.counts.nao_avaliado")}</span>.</p>',
           f"<p>{v(view, 'movement.definition')} {v(view, 'movement.class_note')}</p>",
           f"<p>{v(view, 'movement.levels_note')} {v(view, 'movement.note')}</p>"]
    rows = []
    for i, x in enumerate(mv.get("by_line") or []):
        if x.get("level") not in ("atencao", "forte"):
            continue
        q = f"movement.by_line[{i}]"
        rows.append([
            v(view, f"{q}.fund_name"), v(view, f"{q}.class_as_filed"), v(view, f"{q}.n_peers"),
            v(view, f"{q}.own_value_pct"), v(view, f"{q}.class_mean_pct"), v(view, f"{q}.class_sd_pct"),
            v(view, f"{q}.z"), f'<span class="tag unk">{v(view, f"{q}.level_label")}</span>',
        ])
    if rows:
        out.append(_table([("Fundo", False), ("Classe ANBIMA", False), ("Pares", True), ("Retorno do mês", True),
                           ("Média da classe", True), ("Desvio padrão da classe", True), ("z", True), ("Nível", False)], rows))
    elif mv.get("status") != "unknown":
        out.append("<p>Nenhum fundo da carteira ficou em atenção ou forte neste mês.</p>")
    ne = mv.get("not_evaluated") or []
    if ne:
        items = "".join(
            f"<li><strong>{v(view, f'movement.not_evaluated[{i}].fund_name')}</strong> "
            f'(<span class="tag unk">não avaliado</span>): {v(view, f"movement.not_evaluated[{i}].reason")}.</li>'
            for i in range(len(ne))
        )
        out.append(f"<ul>{items}</ul>")
    if mv.get("status") == "unknown":
        out.append(f'<p class="indisponivel">Não avaliado: {v(view, "movement.reason")}.</p>')
    if mv.get("n_not_fund_lines"):
        out.append(f"<p>Linhas que não são fundos com CNPJ (sem classe para comparar): "
                   f"<span class=v>{v(view, 'movement.n_not_fund_lines')}</span>.</p>")
    return "\n".join(out)
