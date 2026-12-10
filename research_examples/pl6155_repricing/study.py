"""PL 6.155/2026: how much of the bill CRI and CRA indicative rates priced in.

Treatment: CRI/CRA indicative rates. Control: incentivized debentures (lei
12.431), which the bill leaves exempt. Event: the lower house vote on
2026-12-09. Measures, per indexer and duration bucket, the change in the
indicative rate from the last session before the event to the event session,
the implied price change, and the difference in differences (IPCA only, the one
indexer with control bonds), set against the no-pass-through bound.

Every query is read only, filtered to the sessions named and LIMITed. A bond
without a rate on a session a measure needs is left out of that measure and
counted; nothing is filled in. The note is
docs/reference/research/pl-6155-repricing.md.

Run from the repository root with POSTGRES_URL set::

    python -m research_examples.pl6155_repricing.study
    python -m research_examples.pl6155_repricing.study --pre 2026-12-01 --base 2026-12-08 --post 2026-12-09

Repeat after the Senate vote with that session as --post and the session
before it as --base.
"""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Sequence

HERE = Path(__file__).resolve().parent
ANALYSIS_SQL = (HERE / "analysis.sql").read_text(encoding="utf-8")

# Sessions each table holds inside a window, and how many debentures could not
# enter the control (no characteristics, so the incentive flag is unknown).
SESSIONS_SQL = """
SELECT 'cri_cra' AS source, data_referencia, count(*) AS rows
FROM anbima_cri_cra_indicative
WHERE data_referencia BETWEEN %(start)s AND %(end)s
GROUP BY 1, 2
UNION ALL
SELECT 'debenture', data_referencia, count(*)
FROM anbima_debenture_indicative
WHERE data_referencia BETWEEN %(start)s AND %(end)s
GROUP BY 1, 2
ORDER BY 1, 2
LIMIT 200
"""

CONTROL_POOL_SQL = """
SELECT CASE WHEN d.codigo IS NULL THEN 'no_characteristics'
            WHEN d.lei_12431 THEN 'incentivized'
            WHEN d.lei_12431 IS NULL THEN 'flag_null'
            ELSE 'not_incentivized' END AS pool,
       count(DISTINCT i.codigo) AS codes
FROM anbima_debenture_indicative i
LEFT JOIN anbima_debenture d ON d.codigo = i.codigo
WHERE i.data_referencia IN (%(pre)s, %(base)s, %(post)s)
GROUP BY 1
ORDER BY 1
LIMIT 10
"""

# Stale marks would bias every change toward zero: count bonds whose rate did not
# move between two sessions.
STALE_SQL = """
WITH a AS (
    SELECT 'cri_cra' AS arm, codigo,
           max(taxa_indicativa_pct) FILTER (WHERE data_referencia = %(pre)s)  AS yp,
           max(taxa_indicativa_pct) FILTER (WHERE data_referencia = %(base)s) AS y0,
           max(taxa_indicativa_pct) FILTER (WHERE data_referencia = %(post)s) AS y1
    FROM anbima_cri_cra_indicative
    WHERE data_referencia IN (%(pre)s, %(base)s, %(post)s)
    GROUP BY codigo
    UNION ALL
    SELECT 'deb_incentivized', i.codigo,
           max(i.taxa_indicativa_pct) FILTER (WHERE i.data_referencia = %(pre)s),
           max(i.taxa_indicativa_pct) FILTER (WHERE i.data_referencia = %(base)s),
           max(i.taxa_indicativa_pct) FILTER (WHERE i.data_referencia = %(post)s)
    FROM anbima_debenture_indicative i
    JOIN anbima_debenture d ON d.codigo = i.codigo AND d.lei_12431
    WHERE i.data_referencia IN (%(pre)s, %(base)s, %(post)s)
    GROUP BY i.codigo
)
SELECT arm,
       count(*) FILTER (WHERE y0 IS NOT NULL AND y1 IS NOT NULL) AS n_event,
       count(*) FILTER (WHERE y0 = y1) AS unchanged_event,
       count(*) FILTER (WHERE yp = y0) AS unchanged_pre
FROM a GROUP BY arm ORDER BY arm
LIMIT 5
"""

COLUMNS = ["arm", "idx", "bucket", "tipo", "n", "n_excl", "mean_bp", "med_bp", "sd_bp",
           "mean_px_pct", "n_pre", "mean_pre_bp", "sd_pre_bp", "bound_bp", "bound_px_pct"]


def _fetch(client: Any, sql: str, params: Dict[str, Any]) -> List[tuple]:
    with client.cursor() as cur:
        cur.execute("SET default_transaction_read_only = on")
        cur.execute(sql, params)
        return cur.fetchall()


def _fmt(v: Any, nd: int = 2) -> str:
    if v is None:
        return "–"
    if isinstance(v, int):
        return str(v)
    return f"{float(v):.{nd}f}"


def render(rows: Sequence[Dict[str, Any]]) -> str:
    """Markdown tables from the rows of analysis.sql."""
    out: List[str] = []
    did = [r for r in rows if r["arm"] == "did" and r["bucket"] != "none"]
    out.append("## DiD, IPCA (CRI/CRA minus incentivized debentures)\n")
    out.append("| duration | n CRI/CRA | n control | DiD bp | SE | price DiD % | "
               "pre DiD bp | SE pre | bound bp | share of bound |")
    out.append("|---|---|---|---|---|---|---|---|---|---|")
    for r in did:
        out.append(f"| {r['bucket']} | {r['n']} | {r['n_excl']} | {_fmt(r['mean_bp'])} | "
                   f"{_fmt(r['sd_bp'])} | {_fmt(r['mean_px_pct'], 3)} | {_fmt(r['mean_pre_bp'])} | "
                   f"{_fmt(r['sd_pre_bp'])} | {_fmt(r['bound_bp'])} | {_fmt(r['bound_px_pct'], 3)} |")
    out.append("\n## Per arm, indexer and duration\n")
    out.append("| arm | indexer | type | duration | n | excluded | mean bp | median bp | sd bp | "
               "price % | n pre | pre mean bp | bound bp | bound price % |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        if r["arm"] == "did":
            continue
        out.append(f"| {r['arm']} | {r['idx']} | {r['tipo'] or 'all'} | {r['bucket']} | {r['n']} | "
                   f"{r['n_excl']} | {_fmt(r['mean_bp'])} | {_fmt(r['med_bp'])} | {_fmt(r['sd_bp'])} | "
                   f"{_fmt(r['mean_px_pct'], 3)} | {r['n_pre']} | {_fmt(r['mean_pre_bp'])} | "
                   f"{_fmt(r['bound_bp'])} | {_fmt(r['bound_px_pct'], 3)} |")
    return "\n".join(out)


def run(client: Any, pre: date, base: date, post: date, pi: float, tax: float,
        window: tuple) -> str:
    params = {"pre": pre, "base": base, "post": post, "pi": pi, "tax": tax, "lim": 500}
    rows = [dict(zip(COLUMNS, r)) for r in _fetch(client, ANALYSIS_SQL, params)]
    sessions = _fetch(client, SESSIONS_SQL, {"start": window[0], "end": window[1]})
    pool = _fetch(client, CONTROL_POOL_SQL, params)
    stale = _fetch(client, STALE_SQL, params)
    head = [f"pre={pre} base={base} post={post} pi={pi} tax={tax}",
            "sessions in window: " + ", ".join(f"{s}:{d}({n})" for s, d, n in sessions),
            "debenture pool: " + ", ".join(f"{k}={n}" for k, n in pool),
            "unchanged marks (arm, n event, unchanged event, unchanged pre): "
            + ", ".join(str(tuple(r)) for r in stale), ""]
    return "\n".join(head) + render(rows)


def main() -> None:  # pragma: no cover
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pre", type=date.fromisoformat, default=date(2026, 12, 1))
    ap.add_argument("--base", type=date.fromisoformat, default=date(2026, 12, 8))
    ap.add_argument("--post", type=date.fromisoformat, default=date(2026, 12, 9))
    ap.add_argument("--pi", type=float, default=0.045, help="assumed annual IPCA for the bound")
    ap.add_argument("--tax", type=float, default=0.05, help="rate on new bonds' income")
    ap.add_argument("--window-start", type=date.fromisoformat, default=date(2026, 11, 25))
    ap.add_argument("--window-end", type=date.fromisoformat, default=date(2026, 12, 18))
    a = ap.parse_args()
    from src.store.pg_client import get_pg_client

    print(run(get_pg_client(), a.pre, a.base, a.post, a.pi, a.tax, (a.window_start, a.window_end)))


if __name__ == "__main__":  # pragma: no cover
    main()
