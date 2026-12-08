from datetime import UTC, date, datetime, timedelta

import pytest

from src.pipeline.cri_shadow_daily import (
    digest,
    due_days,
    encode,
    read_receipt,
    start_trial,
)


def test_open_day_rechecks_catch_up_and_terminal_boundary():
    start = datetime(2026, 12, 6, 18, 45, tzinfo=UTC)
    end = start + timedelta(days=30)
    assert due_days(start, end, start - timedelta(seconds=1), set()) == []
    assert due_days(start, end, start, set()) == [date(2026, 12, 6)]
    days = due_days(
        start,
        end,
        start + timedelta(days=5),
        {date(2026, 12, d) for d in (6, 8, 9, 10)},
    )
    assert days == [date(2026, 12, 7), date(2026, 12, 10), date(2026, 12, 11)]
    final = due_days(start, end, end + timedelta(days=10), set())
    assert final[-1] == date(2027, 1, 5) and len(final) == 31
    assert due_days(start, end, end, set(final)) == []


def test_freeze_cannot_be_replaced_or_silently_tampered(tmp_path):
    watch = tmp_path / "watch.json"
    catalog = tmp_path / "catalog.json"
    clock = "2026-12-06T15:00:00+00:00"
    raw = encode({"mappings": {}, "observed_at": clock})
    catalog.write_bytes(raw)
    frozen = {
        "starts_at": clock,
        "catalog": {"sha256": digest(raw), "observed_at": clock},
    }
    watch.write_bytes(encode({**frozen, "trial": 1}))
    start_trial(tmp_path, watch, catalog)
    start_trial(tmp_path, watch, catalog)
    watch.write_bytes(encode({**frozen, "trial": 2}))
    with pytest.raises(ValueError, match="different frozen trial"):
        start_trial(tmp_path, watch, catalog)
    f = next((tmp_path / "frozen").glob("*.json"))
    f.write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest mismatch"):
        read_receipt(f)
