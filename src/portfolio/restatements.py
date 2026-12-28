"""Block 4: restated filings of FIDC and FII positions.

Tools ``fund_restatements`` (one call per fund) and ``fund_restatement_diff``
(one call per restated document, because a single restatement can change over
a hundred leaves and the diff refuses above one 1,000-row page).

The materiality thresholds are PARKED by the owner: no judgement is made. Every
changed leaf is reported as ``reapresentado, não avaliado`` with the field, the
old and new values, both FNET ids and both delivery dates.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from src.portfolio.client import SiloClient
from src.portfolio.common import STATUS_NOT_APPLICABLE, Section, add_months, call_tool, dec, ratio
from src.portfolio.identify import LineId

NOT_ASSESSED = "reapresentado, não avaliado"
RESTATEMENT_TIPOS = ("FIDC", "FII")
# The standalone portfolio image only accepts the field format it understands.
_SUPPORTED_DIFF_VERSION = 1

_PAIR_KEYS = (
    "cnpj", "fnet_id", "previous_fnet_id", "versao", "tipo_documento", "reference_raw",
    "modalidade", "delivered_at", "previous_delivered_at", "lag_days",
)


def _matches_pair(doc: dict, rows: list[dict]) -> bool:
    """A second read has no snapshot token. Only attach a complete, exact set."""
    count = doc.get("n_fields_changed")
    if not rows or type(count) is not int or len(rows) != count:
        return False
    if (type(doc.get("previous_fnet_id")) is not int or doc["previous_fnet_id"] <= 0
            or doc["previous_fnet_id"] == doc["fnet_id"] or type(doc.get("lag_days")) is not int):
        return False
    if not isinstance(doc.get("reference_raw"), str) or not doc["reference_raw"].strip():
        return False
    try:
        previous = dt.datetime.fromisoformat(str(doc.get("previous_delivered_at")))
        current = dt.datetime.fromisoformat(str(doc["delivered_at"]))
        if previous >= current or doc.get("lag_days") != (current.date() - previous.date()).days:
            return False
    except (TypeError, ValueError):
        return False
    paths: set[str] = set()
    for row in rows:
        if any(k not in row or k not in doc or type(row[k]) is not type(doc[k]) or row[k] != doc[k]
               for k in _PAIR_KEYS):
            return False
        path = row.get("field_path")
        if not isinstance(path, str) or not path.strip() or path in paths:
            return False
        if type(row.get("diff_version")) is not int or row["diff_version"] != _SUPPORTED_DIFF_VERSION:
            return False
        paths.add(path)
    return True


def compute_restatements(
    lines: list[LineId], client: SiloClient, pos_date: dt.date, months: int = 12, max_diff_docs: int = 5
) -> dict[str, Any]:
    sec = Section()
    targets = [li for li in lines if li.kind == "fund" and li.cnpj and li.position.tipo in RESTATEMENT_TIPOS]
    if not targets:
        sec.status = STATUS_NOT_APPLICABLE
        sec.reason = "Nenhuma posição FIDC ou FII identificada."
        return {**sec.head(), "lines": [], "assessment": "Limiares de materialidade estacionados pelo dono: nenhum julgamento."}

    p_from = add_months(pos_date.replace(day=1), -months).isoformat()
    p_to = pos_date.isoformat()
    out: list[dict[str, Any]] = []
    failed = 0
    for li in targets:
        args = {"p_cnpj": li.cnpj, "p_from": p_from, "p_to": p_to}
        rr = call_tool(client, "fund_restatements", args, sec.errors)
        if not rr.ok:
            failed += 1
            out.append(
                {
                    "line_no": li.line_no,
                    "cnpj": li.cnpj,
                    "status": "unknown",
                    "reason": "fund_restatements falhou (erro literal em errors da seção).",
                    "restatements": [],
                }
            )
            continue
        docs = sorted(rr.rows or [], key=lambda r: str(r.get("delivered_at") or ""), reverse=True)
        entries: list[dict[str, Any]] = []
        n_diff_calls = 0
        partial = False
        for d in docs:
            if (d.get("cnpj") != li.cnpj or type(d.get("fnet_id")) is not int or d["fnet_id"] <= 0
                    or type(d.get("versao")) is not int or d["versao"] < 2
                    or not p_from <= str(d.get("delivered_at") or "")[:10] <= p_to):
                partial = True
                sec.degrade(f"reapresentação incompatível com a linha {li.line_no}.", code="resposta_inconsistente")
                continue
            entry: dict[str, Any] = {
                "fnet_id": d.get("fnet_id"),
                "previous_fnet_id": d.get("previous_fnet_id"),
                "tipo_documento": d.get("tipo_documento"),
                "reference": d.get("reference_raw"),
                "reference_date": d.get("reference_date"),
                "versao": d.get("versao"),
                "modalidade": d.get("modalidade"),
                "delivered_at": d.get("delivered_at"),
                "previous_delivered_at": d.get("previous_delivered_at"),
                "lag_days": d.get("lag_days"),
                "n_fields_changed": d.get("n_fields_changed"),
                "diff_status": d.get("diff_status"),
                "assessment": NOT_ASSESSED,
                "leaves": [],
                "sources": [rr.src(d.get("reference_date"))],
            }
            if d.get("diff_status") != "compared":
                entry["diff_note"] = (
                    f"Reapresentação registrada. Comparação indisponível para este par (diff_status = {d.get('diff_status')!r})."
                )
            elif n_diff_calls >= max_diff_docs:
                partial = True
                entry["leaves_complete"] = False
                entry["diff_note"] = (
                    f"Diff não buscado: limite de {max_diff_docs} documentos por fundo (os mais recentes foram buscados)."
                )
                sec.degrade(f"fundo da linha {li.line_no}: diff buscado só para {max_diff_docs} documentos.", code="limite_diffs")
            else:
                n_diff_calls += 1
                dargs = {"p_cnpj": li.cnpj, "p_fnet_id": d.get("fnet_id")}
                # The gateway has a delivery window but no document filter.
                # Read the complete bounded set, then match the exact document.
                if client.kind == "v2":
                    dargs.update(p_from=p_from, p_to=p_to)
                dr = call_tool(client, "fund_restatement_diff", dargs, sec.errors)
                if not dr.ok:
                    partial = True
                    entry["leaves_complete"] = False
                    entry["diff_note"] = "fund_restatement_diff falhou (erro literal em errors da seção)."
                    sec.degrade(f"diff do documento {d.get('fnet_id')} falhou.", code="consulta_falhou")
                else:
                    entry["sources"].append(dr.src(d.get("reference_date")))
                    if _matches_pair(d, dr.rows or []):
                        entry["leaves"] = [_leaf(x) for x in dr.rows]
                    else:
                        partial = True
                        count = d.get("n_fields_changed")
                        entry["diff_note"] = (
                            "A lista registrou zero alterações. O detalhe vazio não confirma o par."
                            if not dr.rows and type(count) is int and count == 0 else
                            "O detalhe não confirma a identidade e a contagem do par. Campos omitidos."
                        )
                        sec.degrade(f"detalhe inconclusivo do documento {d['fnet_id']}.", code="resposta_inconsistente")
                    entry["n_leaves"] = len(entry["leaves"])
                    entry["leaves_complete"] = bool(entry["leaves"])
            entries.append(entry)
        out.append(
            {
                "line_no": li.line_no,
                "cnpj": li.cnpj,
                "status": "partial" if partial else ("complete" if entries else "none_found"),
                "reason": "Cobertura incompleta das reapresentações." if partial else (
                    None if entries else f"Nenhuma reapresentação entre {p_from} e {p_to}."
                ),
                "n_restatements": len(entries),
                "restatements": entries,
            }
        )
    if failed == len(targets):
        sec.fail("fund_restatements falhou para todos os fundos.", code="consulta_falhou")
    elif failed:
        sec.degrade(f"fund_restatements falhou para {failed} fundo(s).", code="consulta_falhou")
    return {
        **sec.head(),
        "window": {"from": p_from, "to": p_to},
        "assessment": "Limiares de materialidade estacionados pelo dono: nenhum julgamento; tudo é 'reapresentado, não avaliado'.",
        "max_diff_docs_per_fund": max_diff_docs,
        "lines": out,
    }


def _leaf(x: dict) -> dict[str, Any]:
    return {
        "field_path": x.get("field_path"),
        "block": x.get("block"),
        "leaf": x.get("leaf"),
        "change_kind": x.get("change_kind"),
        "old_value": x.get("old_value"),
        "new_value": x.get("new_value"),
        "old_num": ratio(dec(x.get("old_num")), 6),
        "new_num": ratio(dec(x.get("new_num")), 6),
        "delta": ratio(dec(x.get("delta")), 6),
        "match_basis": x.get("match_basis"),
        "fnet_id": x.get("fnet_id"),
        "previous_fnet_id": x.get("previous_fnet_id"),
        "delivered_at": x.get("delivered_at"),
        "previous_delivered_at": x.get("previous_delivered_at"),
        "source_url": x.get("source_url"),
        "assessment": NOT_ASSESSED,
    }
