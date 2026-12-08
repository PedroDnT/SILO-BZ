"""Offline tests for the monthly equity factor series (#1286 step 2)."""

from datetime import date
from decimal import Decimal

import pytest

from src.parsers import global_market as gm
from src.pipeline import market_pipeline as mp

GOOD = (
    "year,month,Rm_minus_Rf,SMB,HML,WML,IML,Risk_Free\n"
    "2001,1,0.1411229978369039,0.0356459383948413,0.1333234096008757,-0.0212409118027145,0.0903357840593097,0.0119494478806381\n"
    "2001,2,-0.0861342253390934,,0.0159409249306778,0.0543305381557346,0.0179566354118739,0.0101343098667103\n"
)


def test_parses_month_rows_as_fractions():
    rows, counts = gm.parse_nefin_monthly_csv(GOOD)
    assert counts == {"kept": 11, "dropped_invalid": 0}   # one blank SMB stores nothing
    first = rows[0]
    assert first == {"source": "nefin", "series_id": "NEFIN_VW_M_MKT",
                     "observation_date": date(2001, 1, 1),
                     "value": Decimal("0.1411229978369039"), "unit": "fraction"}
    ids = {(r["series_id"], r["observation_date"]) for r in rows}
    assert ("NEFIN_VW_M_SMB", date(2001, 2, 1)) not in ids
    assert ("NEFIN_VW_M_RF", date(2001, 2, 1)) in ids


def test_changed_header_raises():
    with pytest.raises(gm.MarketFormatError):
        gm.parse_nefin_monthly_csv(GOOD.replace("Rm_minus_Rf", "MKT"))


def test_implausible_value_is_dropped():
    bad = GOOD.replace("0.1411229978369039", "14.11")
    rows, counts = gm.parse_nefin_monthly_csv(bad)
    assert counts["dropped_invalid"] == 1


def test_source_is_registered():
    assert "nefin_factors" in mp.SOURCES
    assert mp.EARLIEST["nefin_factors"] == date(2001, 1, 1)
