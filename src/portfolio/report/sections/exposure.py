"""What the portfolio holds: allocation, look-through (shared exposure, origin, tree), indexer and sector."""

from __future__ import annotations

from typing import Any

from src.portfolio.report import charts
from src.portfolio.report.sections._html import _table, v
from src.portfolio.report.sections._view import _line_ids, _prov
from src.portfolio.report.values import resolve


SHARED_GROUPS_SHOWN = 12


LEVEL_BY_KIND = {
    "mesmo_ativo": "ativo",
    "mesmo_fundo_investido": "fundo",
    "mesmo_emissor_raiz_cnpj": "emissor (raiz de CNPJ)",
    "mesmo_codigo_emissor_b3": "emissor (código B3)",
}


def project(eng: dict, names: dict[int, str]) -> dict:
    lt = eng["look_through"]
    groups = sorted(lt["shared_exposure"]["groups"], key=lambda g: -abs(g.get("total_exposure_brl") or 0))
    shown = groups[:SHARED_GROUPS_SHOWN]
    same = [set(g.get("line_nos") or []) for g in (eng["identification"].get("same_identity_line_groups") or [])]
    shared = []
    for g in shown:
        legs = [
            {
                "line_id": f"L{ln['line_no']}",
                "via": "direto" if ln.get("direct") else f"{ln.get('linha_extrato')} (CDA)",
                "value_brl": ln.get("exposure_brl"),
            }
            for ln in g.get("lines", [])
        ]
        shared.append(
            {
                "key": g.get("label"),
                "name": g.get("label"),
                "level": LEVEL_BY_KIND.get(g.get("kind"), g.get("kind")),
                "total_brl": g.get("total_exposure_brl"),
                "total_pct": g.get("total_exposure_portfolio_pct"),
                # engine 1.7: every leg is one fund or ticker held through several statement lines: the same
                # position, not two holdings that overlap (never a finding)
                "same_position": any({ln["line_no"] for ln in g.get("lines", [])} <= sg for sg in same),
                "legs": legs,
                "provenance": _prov(g.get("sources")),
            }
        )
    top = [
        {
            "name": t.get("asset_name") or t.get("asset_key"),
            "value_brl": t.get("exposure_brl"),
            "weight_pct": t.get("portfolio_pct"),
            "provenance": _prov(t.get("sources")),
        }
        for t in lt.get("top_exposures") or []
    ]
    return {
        "tree": _lookthrough_tree(eng, names),
        "status": lt.get("status"),
        "month": lt.get("cda_month"),
        "max_depth": lt.get("max_depth"),
        "n_shared_groups": len(groups),
        "n_shared_groups_shown": len(shown),
        "economic_group_assessed": lt["shared_exposure"].get("economic_group_assessed"),
        "economic_group_note": lt["shared_exposure"].get("note"),
        "shared_exposure": shared,
        "exposure_origin": _exposure_origin(eng),
        "top_underlying": top,
    }


ORIGIN_ASSETS = 5
ORIGIN_MAX_LINES = 6      # statement lines drawn for one asset; with more, only the ORIGIN_SHOWN_LINES largest are
ORIGIN_SHOWN_LINES = 5
CENTAVO = 0.01


def _month_index(iso: Any) -> int | None:
    """``year * 12 + month`` of an ISO ``YYYY-MM-...`` date string, or None."""
    if not isinstance(iso, str) or len(iso) < 7 or iso[4] != "-":
        return None
    try:
        return int(iso[:4]) * 12 + int(iso[5:7])
    except ValueError:
        return None


def cda_age_months(period: Any, position_date: Any) -> int | None:
    """Whole calendar months from the CDA month (an exposure's ``period``) to the statement's position date. The one
    figure of the exposure-origin chart that is not copied: two engine dates, subtracted by month. None when either
    date is missing or the CDA month is after the statement (the chart then prints the month only)."""
    a, b = _month_index(period), _month_index(position_date)
    if a is None or b is None or b < a:
        return None
    return b - a


def _asset_match(label: Any, exposure: dict) -> bool:
    """Whether an exposure is the asset of a ``mesmo_ativo`` group: the engine labels a group ``<asset_key> (<isin>)``
    (``lookthrough._label``) and groups by asset key or ISIN."""
    text = str(label or "")
    key, isin = text, None
    if text.endswith(")") and " (" in text:
        key, isin = text[: text.rindex(" (")], text[text.rindex(" (") + 2:-1]
    tokens = {t.strip().upper() for t in (key, isin) if t and t.strip()}
    return bool(tokens & {str(exposure.get(k)).strip().upper() for k in ("asset_key", "isin") if exposure.get(k)})


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _origin_segment(eng: dict, line: dict, label: Any, position_date: Any, positions: dict[int, dict]) -> dict:
    """One statement line of an asset: the direct holding or the fund the asset is reached through.

    The line's own name (``linha_extrato``), type (``tipo``) and position value (``valor_brl``, found by ``line_no`` in
    ``statement.positions[]``; None when the statement has no number there, never a guess) are copied. The weight
    inside the fund and the CDA month are copied from the line's ``look_through.lines[].exposures[]`` rows for the
    asset, and only when those rows add up to the group's value for the line (to the centavo per row), so a row of
    another path can never be shown as this segment's. ``weight_in_line_pct`` is the engine's ``weight_in_line`` (a
    fraction) times 100, so the chart prints a percent through a ``_pct`` path (owner's Q44 recommendation) and the
    fraction stays beside it. With several rows (the fund holds the asset through more than one path) the weights are
    not summed here: the segment shows the R$ and the number of paths."""
    pos = positions.get(line["line_no"]) or {}
    seg = {"line_no": line["line_no"], "name": line.get("linha_extrato"),
           "tipo": pos.get("tipo"), "direct": bool(line.get("direct")),
           "position_brl": pos.get("valor_brl") if _num(pos.get("valor_brl")) else None,
           "value_brl": line.get("exposure_brl"), "weight_in_line": None, "weight_in_line_pct": None,
           "cda_month": None, "cda_age_months": None, "n_paths": None, "hidden": False}
    if seg["direct"]:
        return seg
    fund = next((x for x in eng["look_through"].get("lines") or [] if x.get("line_no") == line["line_no"]), None)
    rows = [e for e in (fund or {}).get("exposures") or [] if not e.get("not_opened_fund") and _asset_match(label, e)]
    value = line.get("exposure_brl")
    if not rows or not isinstance(value, (int, float)):
        return seg
    if abs(sum(e.get("exposure_brl") or 0 for e in rows) - value) > CENTAVO * len(rows):
        return seg  # the rows are not this segment's value: show the R$ only, never a guess
    periods = {e.get("period") for e in rows}
    if len(periods) == 1:
        (period,) = periods
        seg["cda_month"] = period
        seg["cda_age_months"] = cda_age_months(period, position_date)
    if len(rows) == 1:
        w = rows[0].get("weight_in_line")
        seg["weight_in_line"] = w
        seg["weight_in_line_pct"] = round(w * 100, 6) if _num(w) else None
    else:
        seg["n_paths"] = len(rows)
    return seg


def _mark_overflow(segments: list[dict]) -> dict | None:
    """With more than ``ORIGIN_MAX_LINES`` lines of positive exposure, the chart draws the ``ORIGIN_SHOWN_LINES``
    largest and one text row for the rest. Mark the rest (``hidden``) and return their count and R$ sum, the second
    figure ``adapt`` computes for this chart (a sum of engine values, so the segments still add up to the total)."""
    positive = sorted((s for s in segments if _num(s.get("value_brl")) and s["value_brl"] > 0), key=lambda s: -s["value_brl"])
    if len(positive) <= ORIGIN_MAX_LINES:
        return None
    rest = positive[ORIGIN_SHOWN_LINES:]
    for s in rest:
        s["hidden"] = True
    return {"n_lines": len(rest), "value_brl": round(sum(s["value_brl"] for s in rest), 2)}


def _exposure_origin(eng: dict) -> list[dict]:
    """Owner's decision Q42 = A (2026-10-05): where the exposure to an asset comes from, for the ``ORIGIN_ASSETS``
    largest assets (``kind == "mesmo_ativo"``, by ``total_exposure_brl``) that appear in more than one statement line.
    The chart's data only: the engine's total and portfolio percent, and one segment per statement line."""
    position_date = eng["statement"].get("position_date")
    positions = {p["line_no"]: p for p in eng["statement"]["positions"]}
    groups = [g for g in eng["look_through"]["shared_exposure"]["groups"]
              if g.get("kind") == "mesmo_ativo" and len(g.get("lines") or []) > 1
              and isinstance(g.get("total_exposure_brl"), (int, float))]
    groups.sort(key=lambda g: -g["total_exposure_brl"])
    out = []
    for g in groups[:ORIGIN_ASSETS]:
        segments = [_origin_segment(eng, ln, g.get("label"), position_date, positions) for ln in g["lines"]]
        out.append({"asset": g.get("label"), "total_brl": g["total_exposure_brl"],
                    "total_pct": g.get("total_exposure_portfolio_pct"), "segments": segments,
                    "overflow": _mark_overflow(segments)})
    return out


TREE_FUNDS = 5
TREE_ASSETS = 3


def _lookthrough_tree(eng: dict, names: dict[int, str]) -> list[dict]:
    """Engine 1.8 report: portfolio -> fund -> its largest underlying assets, for the look-through diagram.

    A selection only: the funds with an opened portfolio (largest statement value first) and, under each, its largest
    exposures by ``exposure_brl``; every weight is the engine's ``portfolio_pct``. A fund not opened, a negative
    exposure (a liability or a short derivative) and a fund with no exposures are left out, so the diagram shows only
    paths the engine has.
    """
    values = {p["line_no"]: p for p in eng["statement"]["positions"]}
    funds = []
    for ln in eng["look_through"].get("lines") or []:
        exps = [x for x in ln.get("exposures") or []
                if not x.get("not_opened_fund") and (x.get("exposure_brl") or 0) > 0 and x.get("portfolio_pct") is not None]
        pos = values.get(ln["line_no"])
        if not exps or pos is None:
            continue
        exps.sort(key=lambda x: -(x.get("exposure_brl") or 0))
        funds.append({
            "line_id": f"L{ln['line_no']}",
            "name": names.get(ln["line_no"]),
            "value_brl": pos.get("valor_brl"),
            "weight_pct": pos.get("portfolio_pct"),
            "n_exposures": len(exps),
            "children": [{"name": x.get("asset_name") or x.get("asset_key"), "value_brl": x.get("exposure_brl"),
                          "weight_pct": x.get("portfolio_pct")} for x in exps[:TREE_ASSETS]],
        })
    funds.sort(key=lambda f: -(f.get("value_brl") or 0))
    return funds[:TREE_FUNDS]


def _allocation_view(eng: dict) -> dict | None:
    """Engine 1.8: the portfolio by asset class (the statement's type of each line), copied."""
    a = eng.get("allocation")
    if not isinstance(a, dict):
        return None
    return {
        "status": a.get("status"),
        "basis": a.get("basis"),
        "buckets": [{"asset_class": c.get("asset_class"), "value_brl": c.get("value_brl"), "weight_pct": c.get("portfolio_pct"),
                     "line_ids": _line_ids(c.get("line_nos"))} for c in a.get("classes") or []],
    }


def _buckets(section: dict, rows_key: str, label_key: str, out_label: str, value_key: str = "value_brl") -> dict:
    prov = []
    for it in section.get("items") or []:
        for pid in _prov(it.get("sources")):
            if pid not in prov:
                prov.append(pid)
    return {
        "status": section.get("status"),
        "rules_version": section.get("rules_version"),
        "buckets": [
            {out_label: r.get(label_key), "value_brl": r.get(value_key), "weight_pct": r.get("portfolio_pct")}
            for r in section.get(rows_key) or []
        ],
        "provenance": prov[:6],
    }


def _bucket_table(view: dict, base: str, label_key: str, label: str) -> str:
    rows = []
    for i, _b in enumerate(resolve(view, f"{base}.buckets") or []):
        q = f"{base}.buckets[{i}]"
        rows.append([v(view, f"{q}.{label_key}"), v(view, f"{q}.value_brl"), v(view, f"{q}.weight_pct")])
    return _table([(label, False), ("Valor", True), ("Peso", True)], rows)


def render(view: dict, part: str = "all") -> str:
    """"O que a carteira tem". ``part`` splits it for the report restructure (stage 3): ``body`` is the allocation by
    class, the overlap table and the largest underlying exposures; ``detail`` is the flow diagrams, the look-through
    chart, the indexer and the sector, which go to the annex; ``all`` is both, as before."""
    if part == "detail":
        return _exposure_detail(view)
    lt = view.get("lookthrough") or {}
    out = []
    if view.get("allocation"):
        out.append("<h3>Por classe de ativo</h3>")
        out.append(f"<p class=cit>{v(view, 'allocation.basis')}.</p>")
        out.append(_bucket_table(view, "allocation", "asset_class", "Classe"))
        out.append(charts.allocation_chart(view))
    if lt.get("month"):
        out.append(f"<p class=cit>Carteiras dos fundos (CDA) de {v(view, 'lookthrough.month')}; profundidade máxima {v(view, 'lookthrough.max_depth')}.</p>")
    out.append("<h3>Sobreposição</h3>")
    rows = []
    for i, s in enumerate(lt.get("shared_exposure") or []):
        q = f"lookthrough.shared_exposure[{i}]"
        legs = "<br>".join(
            f"{v(view, f'{q}.legs[{j}].line_id')}: {v(view, f'{q}.legs[{j}].via')} — {v(view, f'{q}.legs[{j}].value_brl')}"
            for j in range(len(s.get("legs") or []))
        )
        name = v(view, f"{q}.name") if s.get("name") else v(view, f"{q}.key")
        rows.append([name, v(view, f"{q}.level"), legs, v(view, f"{q}.total_brl"), v(view, f"{q}.total_pct")])
    out.append(_table([("Exposição", False), ("Nível", False), ("Caminhos", False), ("Total", True), ("Peso", True)], rows))
    if lt.get("top_underlying"):
        out.append("<h3>O que está por baixo (maiores exposições)</h3>")
        rows = [[v(view, f"lookthrough.top_underlying[{i}].name"), v(view, f"lookthrough.top_underlying[{i}].value_brl"),
                 v(view, f"lookthrough.top_underlying[{i}].weight_pct")] for i in range(len(lt["top_underlying"]))]
        out.append(_table([("Ativo subjacente", False), ("Valor", True), ("Peso", True)], rows))
    if part == "body":
        out.append('<p class=cit>Os diagramas de origem de cada exposição, o gráfico das maiores exposições, o indexador e o setor '
                   'estão no <a href="#s-detalhe-da-exposicao">anexo</a>.</p>')
        return "\n".join(out)
    return "\n".join(out + [_exposure_detail(view)])


def _exposure_detail(view: dict) -> str:
    out = []
    origin = charts.exposure_origin_chart(view)
    if origin:
        out.append("<h3>De onde vem a exposição ao mesmo ativo</h3>")
        out.append(origin)
    out.append(charts.lookthrough_chart(view))
    out.append("<h3>Indexador</h3>")
    out.append(_bucket_table(view, "indexer", "indexer", "Indexador"))
    out.append(charts.indexer_chart(view))
    out.append("<h3>Setor</h3>")
    out.append(_bucket_table(view, "sector", "sector", "Setor"))
    return "\n".join(out)
