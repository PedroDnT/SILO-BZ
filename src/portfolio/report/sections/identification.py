"""Identification: each statement line as the view's ``lines[]`` and the identification table."""

from __future__ import annotations

from typing import Any

from src.portfolio.report.sections._html import _table, e, v
from src.portfolio.report.sections._view import _prov
from src.portfolio.sections import reason_text


# engine 1.9: what the identification table marks on a line, from the position's own flags and the credit match
BADGES = (
    ("ocr", "lido por OCR"),
    ("codigo_nao_conferido", "código não conferido"),
    ("taxa_nao_conferida", "taxa não conferida"),
    ("vencimento_diverge", "vencimento diverge do registro CVM"),
)
BADGE_LABEL = dict(BADGES)


def _asset_type(pos: dict, ident: dict) -> str:
    tipo = pos.get("tipo")
    identity = ident.get("identity") or {}
    asset_class = identity.get("asset_class")
    if tipo == "tesouro":
        return "titulo_publico"
    if tipo == "caixa":
        return "caixa"
    if tipo == "FIDC":
        return "fidc"
    if tipo in ("FII", "ETF", "FIP"):
        return tipo.lower()
    if tipo == "ação" or asset_class == "equity":
        return "acao"
    if asset_class == "fund_quota":
        return "cota_listada"
    if tipo == "fundo":
        return "fundo"
    if tipo in ("CRI", "CRA", "CDB", "LCI", "LCA", "debênture"):
        return "credito_privado"
    return "desconhecido"


def project(pos: dict, ident: dict) -> dict:
    identity = ident.get("identity") or {}
    fm = ident.get("fund_match") or {}
    chosen = fm.get("chosen") or {}
    renamed = next((f for f in ident.get("findings") or [] if f.get("kind") == "renamed"), None)
    status = ident.get("status") or "unknown"
    cands = fm.get("candidates") or []
    tiebreak = bool(fm.get("tiebroken_by_quota"))
    view_status = "ambiguous" if (status == "ambiguous" or tiebreak) else status
    if identity.get("kind") == "tesouro":
        method = "titulo_e_vencimento"
    elif identity.get("kind") == "caixa":
        method = "linha_do_extrato"
    elif identity.get("kind") == "ticker":
        method = "ticker"
    elif identity.get("kind") == "credito":
        method = (ident.get("credit_match") or {}).get("match_kind") or "codigo_registro"
    else:
        method = chosen.get("match_kind") or ("nome_abreviado_desempate_por_cota" if tiebreak else None)
    code = ident.get("reason_code")
    if code == "cnpj_extrato":
        method = "cnpj_extrato"
    ident_view: dict[str, Any] = {
        "status": view_status,
        "method": method,
        # engine 1.7: a fixed text for a line not identified (or identified by the statement's CNPJ only)
        "reason": reason_text(code) if (status != "identified" or code == "cnpj_extrato") else None,
        "reason_code": code,
        "renamed_from": renamed.get("matched_name") if renamed else None,
        "renamed_at": renamed.get("matched_period") if renamed else None,
        "candidates": [],
    }
    if view_status == "ambiguous":
        ident_view["candidates"] = [
            {
                "cnpj": c.get("cnpj"),
                "fund_name": c.get("name"),
                "quota": c.get("quota_on_date"),
                "quota_date": pos.get("data_posicao"),
                "chosen": bool(chosen) and c.get("cnpj") == chosen.get("cnpj"),
            }
            for c in cands
        ]
    return {
        "line_id": f"L{pos['line_no']}",
        "asset_type": _asset_type(pos, ident),
        "instrument": pos.get("linha_extrato"),
        "cnpj": identity.get("cnpj"),
        "ticker": identity.get("ticker"),
        "fund_name": identity.get("name") if identity.get("kind") == "fund" else None,
        "value_brl": pos.get("valor_brl"),
        "weight_pct": pos.get("portfolio_pct"),
        "vencimento": pos.get("vencimento"),
        "taxa_texto": pos.get("taxa_texto"),
        "n_source_lines": len(pos.get("contas") or []) or 1,
        "badges": _badges(pos, ident),
        "identification": ident_view,
        "provenance": _prov(
            (ident.get("valuation") or {}).get("sources"),
            fm.get("sources"),
            ((ident.get("ticker_match") or {}).get("lookup") or {}).get("sources"),
            ((ident.get("ticker_match") or {}).get("reference_quote") or {}).get("sources"),
        ),
    }


def _badges(pos: dict, ident: dict) -> list[dict]:
    """Engine 1.9: the marks of the identification table, from flags the engine already carries (fixed labels)."""
    codes = []
    if pos.get("fonte_texto") == "ocr":
        codes.append("ocr")
    if pos.get("codigo_conferido") is False:
        codes.append("codigo_nao_conferido")
    if pos.get("taxa_conferida") is False:
        codes.append("taxa_nao_conferida")
    if any(f.get("code") == "vencimento_diverge" for f in (ident.get("credit_match") or {}).get("flags") or []):
        codes.append("vencimento_diverge")
    return [{"code": c, "label": BADGE_LABEL[c]} for c in codes]


ASSET_LABELS = {
    "titulo_publico": "título público", "acao": "ação", "fundo": "fundo", "fidc": "FIDC",
    "fii": "FII", "etf": "ETF", "desconhecido": "não identificado", "caixa": "conta corrente",
    "cota_listada": "cota de fundo listada", "credito_privado": "crédito privado direto", "fip": "FIP",
}


STATUS_LABELS = {
    "identified": "identificada",
    "ambiguous": "ambígua, desempatada",
    "unknown": "não identificada",
    "complete": "completa",
    "partial": "parcial",
}


def render(view: dict) -> str:
    rows = []
    for i, ln in enumerate(view.get("lines") or []):
        p = f"lines[{i}]"
        ident = ln.get("identification") or {}
        code = ln.get("cnpj") and v(view, f"{p}.cnpj") or ln.get("ticker") and v(view, f"{p}.ticker") or "—"
        status = ident.get("status") or "unknown"
        note = ""
        if ident.get("renamed_from"):
            note = f"<br><span class=cit>nome antigo: {v(view, f'{p}.identification.renamed_from')}</span>"
        if status == "unknown" and ident.get("reason"):
            note = f"<br><span class=cit>{v(view, f'{p}.identification.reason')}</span>"
        if ident.get("method") == "cnpj_extrato" and ident.get("reason"):
            note += f'<br><span class="tag unk">{v(view, f"{p}.identification.reason")}</span>'
        facts = []
        if ln.get("vencimento"):
            facts.append(f"vencimento {v(view, f'{p}.vencimento')}")
        if ln.get("taxa_texto"):
            facts.append(f"taxa {v(view, f'{p}.taxa_texto')}")
        if (ln.get("n_source_lines") or 1) > 1:
            facts.append(f"agrega {v(view, f'{p}.n_source_lines')} linhas do extrato")
        if facts:
            note += f"<br><span class=cit>{' · '.join(facts)}</span>"
        tag = "unk" if status != "identified" else ""
        badges = "".join(f' <span class="tag unk">{v(view, f"{p}.badges[{j}].label")}</span>'
                         for j in range(len(ln.get("badges") or [])))
        rows.append([
            e(str(ln.get("line_id") or "")[1:]),  # the statement's own order, no engine code
            v(view, f"{p}.instrument") + (f"<br><span class=cit>{v(view, f'{p}.fund_name')}</span>" if ln.get("fund_name") else ""),
            e(ASSET_LABELS.get(ln.get("asset_type"), ln.get("asset_type") or "—")),
            code,
            v(view, f"{p}.value_brl"),
            v(view, f"{p}.weight_pct"),
            f'<span class="tag {tag}">{e(STATUS_LABELS.get(status, status))}</span>{badges}{note}',
        ])
    return _table(
        [("Nº no extrato", False), ("Ativo", False), ("Tipo", False), ("CNPJ / código", False),
         ("Valor", True), ("Peso", True), ("Identificação", False)],
        rows,
    )
