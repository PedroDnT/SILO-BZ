"""api.company_ref picks the filing registration when one CNPJ has several.

Offline, SQL text only. Itaú Unibanco's CNPJ 60872504000123 holds two CVM
registrations: 1279 (CANCELADA, 1998) and 19348 (ATIVO, the filer). The old
tie-break was ``ORDER BY rank, cd_cvm`` on text, which put '1279' first and
sent ITUB4 / the CNPJ to a registration with no filings.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SQL19 = (ROOT / "src" / "store" / "analytical" / "19_api_contract.sql").read_text(encoding="utf-8")


def _company_ref_body() -> str:
    m = re.search(
        r"CREATE OR REPLACE FUNCTION api\.company_ref\(p_id TEXT\).*?AS \$\$(.*?)\$\$;",
        SQL19,
        re.S,
    )
    assert m, "api.company_ref not found"
    return re.sub(r"--[^\n]*", "", m.group(1))


def _order_by(body: str) -> str:
    m = re.search(r"ORDER BY(.*?)LIMIT 1\s*;?\s*$", body, re.S)
    assert m, "company_ref has no final ORDER BY ... LIMIT 1"
    return " ".join(m.group(1).split())


def test_active_registration_wins_before_any_other_tie_break():
    order = _order_by(_company_ref_body())
    keys = [k.strip() for k in re.split(r",(?![^()]*\))", order)]
    assert keys[0] == "h.rank"
    assert keys[1] == "(h.situacao IS DISTINCT FROM 'ATIVO')"


def test_registration_date_then_numeric_cvm_code_break_ties():
    order = _order_by(_company_ref_body())
    assert "DT_REG" in order and "DESC NULLS LAST" in order
    assert order.index("DT_REG") < order.index("lpad(h.cd_cvm, 12, '0') DESC")


def test_cvm_code_is_never_ordered_as_plain_text():
    order = _order_by(_company_ref_body())
    assert not re.search(r"h\.cd_cvm\s*(?:ASC|DESC)?\s*$", order), order


def test_every_hit_arm_carries_situacao_and_raw():
    body = _company_ref_body()
    hits = re.search(r"hits AS \((.*?)\n    \)", body, re.S).group(1)
    arms = hits.split("UNION ALL")
    assert len(arms) == 3
    for arm in arms:
        assert "c.situacao" in arm and "c.raw" in arm
