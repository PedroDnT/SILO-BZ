"""Offline input fixtures for #1524, not a production ingestion implementation.

Headers are observed on the 2026-11 archive; every row/value is synthetic.
No network, database, production credentials, or historical availability claim.
These fixtures are deliberately independent of #1501 shared implementation.
"""
import csv
import io
import json
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from src.fetchers.cvm_fetcher import CVMFetcher

ROOT = Path(__file__).parent / "fixtures" / "fidc_expansion"
TABS = ("V", "VII", "IX", "X_5")
KEY = ("TP_FUNDO_CLASSE", "CNPJ_FUNDO_CLASSE", "DT_COMPTC")
AUDIT = json.loads((ROOT / "source_audit.json").read_text())


def member(tab, month="202611"):
    return f"inf_mensal_fidc_tab_{tab}_{month}.csv"


def rows(tab):
    with (ROOT / f"{tab}.csv").open(newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def archive(*, omitted=None, duplicate=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in AUDIT["archive_members"]:
            tab = next((t for t in TABS if name == member(t)), None)
            if name == omitted:
                continue
            z.writestr(name, (ROOT / f"{tab}.csv").read_bytes() if tab else b"WRONG;MEMBER\n1;2\n")
            if name == duplicate:
                z.writestr("another/" + name, b"WRONG;DUPLICATE\n1;2\n")
    return buf.getvalue()


@pytest.mark.parametrize("tab", TABS)
def test_exact_member_and_header(tab):
    text = CVMFetcher()._extract_csv_from_zip(archive(), member(tab, "{year}{month:02d}"), 2026, 11)
    got = list(csv.DictReader(io.StringIO(text), delimiter=";"))
    assert got == rows(tab)
    assert len(got[0]) == AUDIT["tabs"][tab]["fields"]
    assert all(None not in r and None not in r.values() for r in got)


@pytest.mark.parametrize("tab", TABS)
def test_missing_member_not_substituted(tab):
    with pytest.raises(ValueError, match="not found in archive"):
        CVMFetcher()._extract_csv_from_zip(archive(omitted=member(tab)), member(tab), 2026, 11)


@pytest.mark.parametrize("tab", TABS)
def test_duplicate_exact_basename_rejected(tab):
    with pytest.raises(ValueError, match="ambiguous"):
        CVMFetcher()._extract_csv_from_zip(archive(duplicate=member(tab)), member(tab), 2026, 11)


def test_wrong_month_not_substituted():
    with pytest.raises(ValueError, match="not found in archive"):
        CVMFetcher()._extract_csv_from_zip(archive(), member("V", "202610"), 2026, 10)


def test_same_grain_and_no_name_key():
    keysets = [set(tuple(r[k] for k in KEY) for r in rows(tab)) for tab in TABS]
    assert all(k == keysets[0] for k in keysets)
    assert len(keysets[0]) == 3
    assert all(r["DENOM_SOCIAL"].startswith("SYNTHETIC TEST") for tab in TABS for r in rows(tab))
    assert AUDIT["same_candidate_key_sets"]


@pytest.mark.parametrize("group,total", [("A","VL_DIRCRED_PRAZO"),("B","VL_DIRCRED_INAD"),("C","VL_DIRCRED_ANTECIPADO")])
def test_v_total_reconciles_synthetic_disjoint_buckets(group,total):
    row = rows("V")[0]
    buckets = [Decimal(v) for k,v in row.items()
               if k.startswith(f"TAB_V_{group}") and k[len(f"TAB_V_{group}")].isdigit()]
    assert len(buckets) == 10
    assert sum(buckets) == Decimal(row[f"TAB_V_{group}_{total}"])


def test_vii_preserves_blank_book_value_and_separate_amounts():
    first, second, third = rows("VII")
    assert first["TAB_VII_D_3_VL_CONTAB_RECOMPRA"] == ""
    assert Decimal(third["TAB_VII_D_3_VL_CONTAB_RECOMPRA"]) == 0
    assert Decimal(first["TAB_VII_C_2_VL_SUBST"]) == 15
    assert Decimal(first["TAB_VII_D_2_VL_RECOMPRA"]) == 8
    assert Decimal(first["TAB_VII_D_1_QT_RECOMPRA"]) == 1
    assert Decimal(second["TAB_VII_D_2_VL_RECOMPRA"]) == 0


def test_ix_fixture_contains_ordered_and_inconsistent_discount_rate_triplets():
    def ordered(r):
        lo, avg, hi = (Decimal(r[f"TAB_IX_A1_1_{i}_COMPRA_{label}"])
                       for i,label in ((1,"MIN"),(2,"MEDIA"),(3,"MAX")))
        return lo <= avg <= hi
    assert ordered(rows("IX")[0])
    assert not ordered(rows("IX")[2])
    assert AUDIT["tabs"]["IX"]["nonmonotonic_triplets"] > 0


def test_x5_fixture_does_not_assume_cumulative_bands():
    def monotonic(r):
        seq = [Decimal(r[f"TAB_X_VL_LIQUIDEZ_{n}"]) for n in (0,30,60,90,180,360)]
        return all(a <= b for a,b in zip(seq,seq[1:]))
    assert not monotonic(rows("X_5")[0])
    assert monotonic(rows("X_5")[2])
    assert AUDIT["tabs"]["X_5"]["nonmonotonic_rows_if_cumulative"] > 0


HIST = json.loads((ROOT / "hist_audit.json").read_text())


@pytest.mark.parametrize("tab", TABS)
def test_hist_header_transition_and_exact_month(tab):
    content = (ROOT / f"hist_{tab}.csv").read_bytes()
    with io.BytesIO() as buf:
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(member(tab, "201301"), content)
            z.writestr(member(tab, "201302"), b"WRONG;MONTH\n1;2\n")
            z.writestr(member("VIII", "201301"), b"WRONG;TAB\n1;2\n")
        text = CVMFetcher()._extract_csv_from_zip(buf.getvalue(), member(tab, "{year}{month:02d}"), 2013, 1)
    parsed = list(csv.DictReader(io.StringIO(text), delimiter=";"))
    assert list(parsed[0])[:3] == ["CNPJ_FUNDO", "DENOM_SOCIAL", "DT_COMPTC"]
    assert list(parsed[0])[3:] == list(rows(tab)[0])[4:]
    assert len(parsed[0]) == HIST["tabs"][tab]["fields"]
    assert all(r["DT_COMPTC"] == "2013-01-31" for r in parsed)


def test_hist_partial_member_coverage_is_not_zero():
    keysets = []
    for tab in TABS:
        with (ROOT / f"hist_{tab}.csv").open(newline="") as f:
            keysets.append({(r["CNPJ_FUNDO"], r["DT_COMPTC"])
                            for r in csv.DictReader(f, delimiter=";")})
    assert len(set.union(*keysets)) == 3
    assert len(set.intersection(*keysets)) == 1
    assert HIST["union_keys"] == 412
    assert HIST["intersection_keys"] == 299
    # A complete-case join would drop known independently filed evidence.
    # No fixture or source absence implies a zero balance or historical visibility.
    assert set.intersection(*keysets) < set.union(*keysets)
