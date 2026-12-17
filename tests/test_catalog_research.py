"""The catalog's `research` section covers every api.coverage() dataset (F1, #1455).

Spec: docs/waves/specs/F1.md, AC1. The dataset names come from the coverage()
SQL itself, never from a typed list: the 31 literal arms of its `base` CTE plus
the `'funds_' || entity_type` arm, one row per fund family. A new arm that is
neither fails here, so the section cannot silently fall behind.
"""

from __future__ import annotations

import re
from pathlib import Path

from serve.catalog import (
    APPLICABILITY,
    CATALOG_VERSION,
    RESEARCH,
    RESEARCH_FREQUENCIES,
    catalog_payload,
)

ROOT = Path(__file__).resolve().parents[1]
SQL19 = (ROOT / "src" / "store" / "analytical" / "19_api_contract.sql").read_text(encoding="utf-8")
DIM_FUND = (ROOT / "src" / "store" / "analytical" / "01_dim_fund.sql").read_text(encoding="utf-8")

FIELDS = {"frequency", "survivorship_bias_free", "point_in_time", "gotchas"}


def _base_cte() -> str:
    """The `base AS (...)` CTE of api.coverage(): one UNION ALL arm per dataset."""
    start = SQL19.index("CREATE OR REPLACE FUNCTION api.coverage()")
    body = SQL19[start: SQL19.index("COMMENT ON FUNCTION api.coverage()", start)]
    base = body[body.index("    base AS (\n"):]
    return base[: base.index("\n    SELECT b.dataset")]


def _fund_families() -> set:
    """The families dim_fund builds (the `funds_` arm reads them from it)."""
    return set(re.findall(r"SELECT cnpj, '([a-z]+)'", DIM_FUND))


def _coverage_datasets() -> set:
    base = re.sub(r"--[^\n]*", "", _base_cte())
    arms = re.split(r"\bUNION ALL\b", base)
    names = set()
    for arm in arms:
        literal = re.search(r"SELECT\s+'([a-z0-9_]+)'::text", arm)
        if literal:
            names.add(literal.group(1))
        elif re.search(r"SELECT\s+'funds_'\s*\|\|\s*fam\.entity_type", arm):
            names |= {f"funds_{fam}" for fam in _fund_families()}
        else:
            raise AssertionError(f"coverage() arm with no dataset name this test can read:\n{arm[:300]}")
    return names


def test_coverage_names_are_parsed():
    names = _coverage_datasets()
    # The fund families are the same five the applicability block names.
    assert _fund_families() == set(APPLICABILITY["fund_nav"]["columns_by_family"])
    assert len(names) == 36, sorted(names)
    assert {"quotes", "funds_fip", "credit_market_history"} <= names


def test_research_keys_equal_coverage_datasets():
    names = _coverage_datasets()
    assert set(RESEARCH) == names, (
        f"missing: {sorted(names - set(RESEARCH))}; extra: {sorted(set(RESEARCH) - names)}"
    )


def test_research_values_are_allowed():
    for name, entry in RESEARCH.items():
        assert set(entry) == FIELDS, name
        freq = entry["frequency"]
        assert isinstance(freq, list) and freq, name
        assert len(set(freq)) == len(freq), name
        assert set(freq) <= set(RESEARCH_FREQUENCIES), (name, freq)
        assert entry["survivorship_bias_free"] in (True, False, None), name
        assert entry["point_in_time"] in (True, False, None), name
        gotchas = entry["gotchas"]
        assert isinstance(gotchas, list) and len(gotchas) <= 5, name
        for g in gotchas:
            assert isinstance(g, str) and g.strip() == g and g, (name, g)


def test_research_is_served_in_the_catalog():
    payload = catalog_payload()
    assert payload["research"] is RESEARCH
    assert CATALOG_VERSION >= 100
