"""The risk screens (sinais de risco) run on the funds."""

from __future__ import annotations

from src.portfolio.report.sections._html import _table, e, v
from src.portfolio.report.sections._view import _prov
from src.portfolio.report.sections.movement import render as _movement_section
from src.portfolio.sections import SCREEN_FAILED


def project(eng: dict) -> dict:
    rs = eng["risk_signals"]
    screens = rs.get("screens") or []
    hits, not_run = [], []
    for ln in rs.get("lines") or []:
        for s in ln.get("signals") or []:
            hits.append({"screen": s.get("screen"), "line_id": f"L{ln['line_no']}", "cnpj": ln.get("cnpj"),
                         "provenance": _prov(s.get("sources"))})
    for sc in screens:
        if sc.get("status") == "unknown":
            reason = SCREEN_FAILED
            if str(sc.get("screen", "")).startswith("screen_dormant"):
                reason += f" {rs.get('dormant_coverage_note') or ''}".rstrip()
            not_run.append({"screen": sc.get("screen"), "reason": reason})
    return {
        "status": rs.get("status"),
        "screens_run": sum(1 for sc in screens if sc.get("status") == "complete"),
        "hits": hits,
        "not_run": not_run,
        "coverage_note": rs.get("dormant_coverage_note"),
        "provenance": [],
    }


def render(view: dict) -> str:
    rk = view.get("risk_screens") or {}
    if view.get("movement"):
        out = [_movement_section(view)]
    else:
        out = ['<p>Movimento anormal de cota ou de patrimônio: <span class="tag unk">não avaliado</span> '
               "(a regra ainda não foi definida).</p>"]
    if rk.get("screens_run") is not None:
        out.append(f"<p>Telas executadas: <span class=v>{v(view, 'risk_screens.screens_run')}</span>. "
                   f"Ocorrências na carteira: <span class=v>{e(len(rk.get('hits') or []))}</span>.</p>")
    hits = rk.get("hits") or []
    if hits:
        rows = [[v(view, f"risk_screens.hits[{i}].screen"), v(view, f"risk_screens.hits[{i}].line_id"),
                 v(view, f"risk_screens.hits[{i}].cnpj")] for i in range(len(hits))]
        out.append(_table([("Tela", False), ("Linha", False), ("CNPJ", False)], rows))
    return "\n".join(out)
