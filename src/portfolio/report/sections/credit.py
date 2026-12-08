"""Direct credit (CRA, CRI, debênture): the registry match beside the statement's facts."""

from __future__ import annotations

from src.portfolio.report.sections._html import _cap, _table, v
from src.portfolio.report.sections._view import _pick, _prov
from src.portfolio.report.sections.identification import BADGE_LABEL
from src.portfolio.sections import reason_text


_CREDIT_COPY = (
    "input_code", "code", "matched", "cnpj_securit", "numero_serie", "classe", "n_series",
    "situacao", "n_fundos", "price_gap_pct", "price_gap_abs_pct", "price_gap_label",
)


def project(eng: dict) -> dict | None:
    """Engine 1.9: the CRA, CRI and debênture lines sent to the registry, with the statement's facts beside the
    registry's, copied (the price gap is the engine's ``price_gap_pct``). None for an older document."""
    positions = {p["line_no"]: p for p in eng["statement"]["positions"]}
    rows = []
    for ln in eng["identification"].get("lines") or []:
        cm = ln.get("credit_match")
        if not isinstance(cm, dict):
            continue
        st = cm.get("statement") or {}
        pos = positions.get(ln["line_no"]) or {}
        rows.append({
            "line_id": f"L{ln['line_no']}",
            "tipo": ln.get("tipo"),
            **_pick(cm, _CREDIT_COPY),
            "status_label": "encontrado" if cm.get("matched") else "não encontrado no SILO",
            "not_found_reason": None if cm.get("matched") else reason_text(cm.get("reason_code")),
            "issuer_as_printed": st.get("issuer_as_printed"),
            "statement_vencimento": st.get("vencimento"),
            "registry_vencimento": cm.get("data_vencimento"),
            "statement_taxa": st.get("taxa_texto"),
            "registry_taxa": cm.get("taxa_juros"),
            "rating": cm.get("classificacao_risco_atual"),
            "registry_as_of": cm.get("data_referencia"),
            "statement_preco_brl": st.get("preco_brl"),
            "statement_date": st.get("data_posicao"),
            "fund_mark_brl": cm.get("preco_marcacao_fundos_brl"),
            "fund_mark_period": cm.get("cda_period"),
            "fund_mark_cda": {"month": cm.get("cda_period")},  # printed as the CDA's month (values.py: key "month")
            "value_brl": pos.get("valor_brl"),
            "weight_pct": pos.get("portfolio_pct"),
            "flags": [{"code": f.get("code"), "label": BADGE_LABEL.get(f.get("code"), reason_text(f.get("code")))}
                      for f in cm.get("flags") or []],
            "provenance": _prov(cm.get("sources")),
        })
    if not rows and not any("credit_match" in ln for ln in eng["identification"].get("lines") or []):
        return None
    return {
        "label": "emissor como impresso no extrato; registro da CVM (CRA, CRI) e marcação dos fundos (CDA bloco 4, debêntures)",
        "price_note": "preço do extrato e marcação média ponderada dos fundos em datas diferentes: informativo, não é veredito de preço",
        "rate_note": ("a taxa do extrato é a que a corretora imprime para a posição; a do registro é a remuneração da série "
                      "como arquivada na CVM: as duas podem diferir e nenhuma é corrigida"),
        "lines": rows,
    }


RATING_NOT_FILED = ("0", "-", "—")


def render(view: dict) -> str:
    """Engine 1.9: CRA, CRI and debêntures held directly, the statement beside the CVM registry and the funds' mark."""
    cr = view.get("credit") or {}
    rows = []

    def pair(q: str, a: str, b: str, b_label: str = "registro") -> str:
        return (f"<span class=cit>extrato:</span> {v(view, f'{q}.{a}')}<br>"
                f"<span class=cit>{b_label}:</span> {v(view, f'{q}.{b}')}")

    for i, x in enumerate(cr.get("lines") or []):
        q = f"credit.lines[{i}]"
        code = v(view, f"{q}.input_code")
        if not x.get("matched"):
            rows.append([v(view, f"{q}.line_id"), code, v(view, f"{q}.issuer_as_printed"),
                         f'<span class="tag unk">{v(view, f"{q}.status_label")}</span><br><span class=cit>{v(view, f"{q}.not_found_reason")}</span>',
                         "—", "—", f"<span class=cit>extrato:</span> {v(view, f'{q}.statement_preco_brl')}"])
            continue
        code += f"<br><span class=cit>registro: {v(view, f'{q}.code')}</span>"
        serie = " / ".join(t for t in (v(view, f"{q}.numero_serie") if x.get("numero_serie") is not None else "",
                                        v(view, f"{q}.classe") if x.get("classe") else "") if t)
        if serie:
            code += f"<br><span class=cit>série: {serie}</span>"
        if x.get("cnpj_securit"):
            code += f"<br><span class=cit>securitizadora: {v(view, f'{q}.cnpj_securit')}</span>"
        code += "".join(f'<br><span class="tag unk">{v(view, f"{q}.flags[{j}].label")}</span>' for j in range(len(x.get("flags") or [])))
        rating = v(view, f'{q}.rating')
        if str(x.get("rating") or "").strip() in RATING_NOT_FILED:  # a filed "0" is no rating, shown as filed
            rating = f"não informado (arquivado: {rating})"
        situ = f"{v(view, f'{q}.situacao')}<br><span class=cit>rating:</span> {rating}"
        price = (f"<span class=cit>extrato ({v(view, f'{q}.statement_date')}):</span> {v(view, f'{q}.statement_preco_brl')}<br>"
                 f"<span class=cit>fundos")
        if x.get("fund_mark_brl") is not None:
            price += (f" (CDA de {v(view, f'{q}.fund_mark_cda.month')}"
                      f"{', ' + v(view, f'{q}.n_fundos') + ' fundos' if x.get('n_fundos') is not None else ''}):</span> "
                      f"{v(view, f'{q}.fund_mark_brl')}")
            if x.get("price_gap_pct") is not None:
                price += (f"<br><span class=cit>diferença {v(view, f'{q}.price_gap_pct')}; "
                          f"{v(view, f'{q}.price_gap_label')}</span>")
        else:
            price += ":</span> —"
        rows.append([v(view, f"{q}.line_id"), code, v(view, f"{q}.issuer_as_printed"),
                     pair(q, "statement_vencimento", "registry_vencimento"), pair(q, "statement_taxa", "registry_taxa"),
                     situ, price])
    head = (f"<p class=cit>{_cap(v(view, 'credit.label'))}. Vencimento, taxa e preço como informados no extrato, no registro "
            f"da CVM e nas carteiras dos fundos. {_cap(v(view, 'credit.price_note'))}. {_cap(v(view, 'credit.rate_note'))}.</p>")
    return head + _table([("Linha", False), ("Código, série e securitizadora", False), ("Emissor (como impresso)", False),
                          ("Vencimento", False), ("Taxa", False), ("Situação e rating", False),
                          ("Preço (extrato | marcação dos fundos)", False)], rows)
