"""Offline check D. Read one normalized series notice and probe metadata on stdin.

No fetching, database, GitHub or local state. Retain the report privately and
provide its event as "previous" on the next replay of the same notice.
"""

from datetime import UTC, date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys

MANIFEST = Path(__file__).resolve().parents[1] / "docs/reference/DATA_INVENTORY.md"
INTERFACES = {"SOAP/WSDL", "REST/JSON", "OData"}
BRT = timezone(timedelta(hours=-3))


def default_consumer(manifest):
    """Use the documented series reader only. A deployed override is unknown."""
    rows = [line for line in manifest.splitlines() if line.startswith("| ")
            and "`ingest_sgs`" in line]
    if len(rows) != 1 or not all(token in rows[0] for token in (
        "/bacen_fetcher.py), REST/JSON", "/bacen_pipeline.py)", "`bacen_sgs`",
    )):
        return None
    return "REST/JSON"


def probe_result(probe, *, discovery=False):
    """A successful series response says nothing about storage or catalog search."""
    if not isinstance(probe, dict):
        return "unknown"
    if probe.get("status") == 403:
        return "blocked"
    if probe.get("status") != 200:
        return "unknown"
    if discovery:
        if probe.get("search_ok") is False:
            return "search_failed"
        return "observed" if probe.get("search_ok") is True else "unknown"
    checks = [probe.get(key) for key in ("schema_ok", "unit_ok", "pages_complete")]
    if any(ok is False for ok in checks):
        return "contract_drift"
    rows = probe.get("rows")
    if type(rows) is not int or rows < 0 or not all(ok is True for ok in checks):
        return "unknown"
    if rows:
        return "observed"
    if probe.get("expected_session") is False:
        return "expected_gap"
    return "unexpected_empty" if probe.get("expected_session") is True else "unknown"


def impact(retiring, consumer):
    if consumer not in INTERFACES:
        return "unknown"
    return "migration_required" if retiring == consumer else "no_forced_migration"


def assess(snapshot, *, now, manifest):
    """Match the notice to the interface. Never backdate when we learned of it."""
    if now.utcoffset() is None:
        raise ValueError("Missing observation offset")
    now = now.astimezone(UTC)
    notice = snapshot["notice"]
    number = notice["number"]
    retiring, replacement = notice["retiring"], notice["replacement"]
    published, available, sunset = (
        date.fromisoformat(notice[key]) for key in ("published", "available", "sunset")
    )
    if (notice["service"] != "sgs" or type(number) is not int or not 0 < number < 10**8
            or retiring not in INTERFACES or replacement not in INTERFACES
            or retiring == replacement or published > now.astimezone(BRT).date()
            or sunset < published):
        raise ValueError("Unsupported notice")
    key = f"sgs:{retiring}:{number}"
    facts = {"published": published.isoformat(), "available": available.isoformat(),
             "sunset": sunset.isoformat(), "replacement": replacement}
    event = {"key": key, "facts": facts, "first_seen": now.isoformat(),
             "revision_seen": now.isoformat()}
    action = "new"
    previous = snapshot.get("previous")
    if previous is not None:
        first = datetime.fromisoformat(previous["first_seen"])
        revised = datetime.fromisoformat(previous["revision_seen"])
        previous_facts = previous["facts"]
        if (previous["key"] != key or not first <= revised <= now
                or first.utcoffset() != timedelta(0) or revised.utcoffset() != timedelta(0)
                or not isinstance(previous_facts, dict) or previous_facts.keys() != facts.keys()
                or date.fromisoformat(previous_facts["published"]) > revised.astimezone(BRT).date()):
            raise ValueError("Unrelated or invalid checkpoint")
        event["first_seen"] = first.isoformat()
        action = "revised"
        if previous_facts == facts:
            event["revision_seen"] = revised.isoformat()
            action = "duplicate"
    consumer = default_consumer(manifest)
    return {
        "checked_at": now.isoformat(), "event": event, "change": action,
        "source": f"https://www.bcb.gov.br/estabilidadefinanceira/exibenormativo?numero={number}&tipo=Comunicado",
        "consumer": consumer, "dataset": "bacen_sgs" if consumer else None,
        "default_impact": impact(retiring, consumer),
        "deployed_override": "unknown", "warehouse": "unknown",
        "discovery": probe_result(snapshot.get("discovery"), discovery=True),
        "cdi_12": probe_result(snapshot.get("cdi_12")),
    }


def main():
    try:
        raw = sys.stdin.read(16385)
        if len(raw) > 16384:
            raise ValueError("Input too large")
        report = assess(json.loads(raw), now=datetime.now(UTC), manifest=MANIFEST.read_text())
    except (ValueError, TypeError, KeyError, RecursionError, OSError, OverflowError):
        # Never echo raw notice text, secrets or response bodies.
        print("Check D unknown: invalid or unavailable evidence", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
