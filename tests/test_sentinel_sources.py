"""Replay the notice specified in #1489 against the real reader and synthetic probes."""

from datetime import UTC, datetime, timedelta
from io import StringIO
import json

import httpx
import pytest

from scripts import sentinel_sources as pilot
from src.fetchers.bacen_fetcher import _sgs_request

NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)
NOTICE = {
    "service": "sgs", "number": 46468, "published": "2026-12-09",
    "retiring": "SOAP/WSDL", "sunset": "2027-01-15",
    "replacement": "OData", "available": "2026-12-15",
}
PROBE = {"status": 200, "rows": 1, "schema_ok": True, "unit_ok": True, "pages_complete": True}
MANIFEST = pilot.MANIFEST.read_text()


async def test_real_default_request_matches_notice_scope_and_manifest(monkeypatch):
    monkeypatch.delenv("BACEN_SGS_BASE_URL", raising=False)

    def reply(request):
        assert request.method == "GET"
        assert request.url.path == "/dados/serie/bcdata.sgs.12/dados"
        assert request.url.params["formato"] == "json"
        return httpx.Response(200, json=[{"data": "10/12/2026", "valor": "0.03"}])

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        rows = await _sgs_request(client, "CDI", 12, "2026-12-10", "2026-12-10",
                                  None, attempts=1, delay=0)
    snapshot = {"notice": NOTICE, "discovery": {"status": 200, "search_ok": False},
                "cdi_12": dict(PROBE, rows=len(rows))}
    report = pilot.assess(snapshot, now=NOW, manifest=MANIFEST)
    assert report["dataset"] == "bacen_sgs" and report["consumer"] == "REST/JSON"
    assert report["default_impact"] == "no_forced_migration"
    assert report["deployed_override"] == report["warehouse"] == "unknown"
    assert report["discovery"] == "search_failed" and report["cdi_12"] == "observed"
    assert pilot.impact(NOTICE["retiring"], "SOAP/WSDL") == "migration_required"
    assert pilot.assess(snapshot, now=NOW, manifest="")["default_impact"] == "unknown"


def test_first_seen_duplicate_and_revised_deadline():
    initial = pilot.assess({"notice": NOTICE}, now=NOW, manifest=MANIFEST)
    event = initial["event"]
    assert initial["change"] == "new"
    assert event["first_seen"] == NOW.isoformat()
    assert event["facts"]["published"] == "2026-12-09"
    assert event["facts"]["available"] == "2026-12-15"
    later = NOW + timedelta(days=1)
    repeat = pilot.assess({"notice": NOTICE, "previous": event}, now=later, manifest=MANIFEST)
    assert repeat["change"] == "duplicate" and repeat["event"] == event
    revised = pilot.assess({"notice": dict(NOTICE, sunset="2027-02-01"), "previous": event},
                           now=later, manifest=MANIFEST)
    assert revised["change"] == "revised"
    assert revised["event"]["key"] == event["key"]
    assert revised["event"]["first_seen"] == NOW.isoformat()
    assert revised["event"]["revision_seen"] == later.isoformat()
    assert event["facts"]["sunset"] == "2027-01-15"
    with pytest.raises(ValueError):
        pilot.assess({"notice": NOTICE, "previous": revised["event"]}, now=NOW, manifest=MANIFEST)


def test_republished_notice_is_replayable_without_backdating():
    first = pilot.assess({"notice": NOTICE}, now=NOW, manifest=MANIFEST)["event"]
    later = NOW + timedelta(days=1)
    notice = dict(NOTICE, published="2026-12-29")
    revision = pilot.assess({"notice": notice, "previous": first}, now=later, manifest=MANIFEST)
    assert revision["change"] == "revised"
    event = revision["event"]
    assert event["first_seen"] == first["first_seen"]
    assert event["revision_seen"] == later.isoformat()
    replay = pilot.assess({"notice": notice, "previous": event},
                          now=later + timedelta(days=1), manifest=MANIFEST)
    assert replay["change"] == "duplicate" and replay["event"] == event
    # 02:59 UTC is still December 28 in the source timezone.
    impossible = dict(event, revision_seen="2026-12-29T02:59:00+00:00")
    with pytest.raises(ValueError, match="checkpoint"):
        pilot.assess({"notice": notice, "previous": impossible}, now=later, manifest=MANIFEST)


@pytest.mark.parametrize("probe, expected", [
    (None, "unknown"), ({"status": 403}, "blocked"), ({"status": 200}, "unknown"),
    (dict(PROBE, rows=0), "unknown"),
    (dict(PROBE, rows=0, expected_session=False), "expected_gap"),
    (dict(PROBE, rows=0, expected_session=True), "unexpected_empty"),
    (dict(PROBE, rows=True), "unknown"), (dict(PROBE, unit_ok=None), "unknown"),
    (dict(PROBE, schema_ok=False), "contract_drift"),
    (dict(PROBE, unit_ok=False), "contract_drift"),
    (dict(PROBE, pages_complete=False), "contract_drift"),
])
def test_probes_do_not_imply_ingestion(probe, expected):
    assert pilot.probe_result(probe) == expected


@pytest.mark.parametrize("raw", [
    "private", "private" * 3000, json.dumps({"notice": dict(NOTICE, service="private")}),
    json.dumps({"notice": dict(NOTICE, number="private")}),
    json.dumps({"notice": dict(NOTICE, published="2999-01-01")}),
    json.dumps({"notice": NOTICE, "previous": {"key": "private"}}),
])
def test_bad_input_is_unknown_without_echo(monkeypatch, capsys, raw):
    monkeypatch.setattr("sys.stdin", StringIO(raw))
    assert pilot.main() == 1
    out, err = capsys.readouterr()
    assert not out and "unknown" in err and "private" not in err


def test_prompt_accounts_for_checks_before_ranking():
    prompt = (pilot.MANIFEST.parents[2] / ".claude/agents/sentinel.md").read_text()
    assert "Account for A, B and C independently" in prompt
    assert "stop collecting once" not in prompt
    assert "On scheduled runs record D as deferred" in prompt
    assert "Remove unchanged findings" in prompt and "at most one GitHub" in prompt
