from scripts.reconcile_summary import PIPELINES, summarize
from tests.reconciliation.checks import PIPELINES as CHECKED


def _xml(body: str) -> str:
    return f"<testsuites><testsuite>{body}</testsuite></testsuites>"


def test_missing_skipped_and_failed_are_red():
    assert PIPELINES == CHECKED
    green = [f'<testcase name="test_reconciliation[{p}.dupes.x]"/>' for p in PIPELINES]
    assert summarize(_xml("".join(green)))[0]
    assert not summarize(_xml("".join(green[1:])))[0]
    for tag in ("failure", "error", "skipped"):
        bad = f'<testcase name="test_reconciliation[otc_prices.calendar.x]"><{tag}/></testcase>'
        ok, text = summarize(_xml("".join(green) + bad))
        assert not ok and "otc_prices: RED (otc_prices.calendar.x)" in text
