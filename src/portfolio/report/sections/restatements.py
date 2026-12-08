"""Restatements (reapresentações) of the funds' filings."""

from __future__ import annotations

from src.portfolio.report.sections._html import _table, v
from src.portfolio.report.sections._view import _prov


def project(eng: dict, names: dict[int, str]) -> dict:
    items = []
    for ln in eng["restatements"].get("lines") or []:
        for r in ln.get("restatements") or []:
            inad = next((lf for lf in r.get("leaves") or [] if lf.get("leaf") == "VL_CRED_EXISTE_INAD"), None)
            items.append(
                {
                    "line_id": f"L{ln['line_no']}",
                    "cnpj": ln.get("cnpj"),
                    "fund_name": names.get(ln["line_no"]),
                    "document": r.get("tipo_documento") or "informe",
                    "competencia": r.get("reference_date"),
                    "fnet_id_original": str(r.get("previous_fnet_id")) if r.get("previous_fnet_id") is not None else None,
                    "fnet_id_restatement": str(r.get("fnet_id")) if r.get("fnet_id") is not None else None,
                    "modalidade": r.get("modalidade"),
                    "delivered_at": (r.get("delivered_at") or "")[:10] or None,
                    "n_fields_changed": r.get("n_fields_changed"),
                    "assessment": r.get("assessment"),
                    "delinquency_old_brl": inad.get("old_num") if inad else None,
                    "delinquency_new_brl": inad.get("new_num") if inad else None,
                    "delinquency_change_brl": inad.get("delta") if inad else None,
                    "diff": [
                        {"leaf": lf.get("leaf"), "old_num": lf.get("old_num"), "new_num": lf.get("new_num"),
                         "change_brl": lf.get("delta"), "match_basis": lf.get("match_basis")}
                        for lf in r.get("leaves") or []
                    ],
                    "provenance": _prov(r.get("sources")),
                }
            )
    return {"status": eng["restatements"].get("status"), "items": items}


def render(view: dict) -> str:
    rows = []
    for i, _r in enumerate((view.get("restatements") or {}).get("items") or []):
        q = f"restatements.items[{i}]"
        rows.append([
            v(view, f"{q}.fund_name"), v(view, f"{q}.document"), v(view, f"{q}.competencia"),
            v(view, f"{q}.delivered_at"), v(view, f"{q}.modalidade"), v(view, f"{q}.n_fields_changed"),
            f'<span class="tag unk">{v(view, f"{q}.assessment")}</span>',
        ])
    return _table([("Fundo", False), ("Documento", False), ("Competência", False), ("Entregue em", False),
                   ("Modalidade", False), ("Campos alterados", True), ("Avaliação", False)], rows)
