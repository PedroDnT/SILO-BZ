"""Synthetic replay of both daily summaries and the truncated warehouse check."""

import pytest

from scripts.agent_signatures import MEMBERS, classify

MEMBER = "fre_titular_valor_mobiliario"
EXIT = "##[error]Process completed with exit code 1."
TS = "2026-01-02 07:00:00,000 "


def logs_for(*slices):
    daily, history = [], []
    for member, count in slices:
        keys = ", ".join(f"00000000000001 doc {i} v1" for i in range(1, min(5, count) + 1))
        error = (f"PartialIngestError: cia/{member}: {count} stored document(s) have no valid row "
                 f"in this read and no newer version (0 with every row invalid, {count} absent: "
                 f"{keys}{', ...' if count > 5 else ''}); their stored rows were kept, not deleted, "
                 "and may be stale. Check the dropped-row counts.")
        daily.append(f"cia_aberta/{member} 2026: {error}")
        history.append(f" 2026-01-02 07:00:01+00 | cia_aberta | {member} | 2026 |  | {error[:200]}")
    n = len(daily)

    def log(lines):
        return "\n".join("2026-01-02T10:00:00.0000000Z " + line for line in [*lines, EXIT])

    def run(rows):
        return log([*(TS + "src.pipeline.cvm_pipeline ERROR CVM slice failed: " + r for r in rows),
                    TS + f"run_daily ERROR Daily CVM update finished with {n} failed slice(s):",
                    *(TS + "run_daily ERROR   " + r for r in rows),
                    TS + f"run_daily ERROR Daily update FAILED for 1 source(s) — cvm: {n} failed CVM slice(s)"])

    health = log([f"FAIL: {n} UNHEALED ingest error slices in the daily window ({2*n+1} error rows in 26h)",
                  "SET", " started_at | entity | doc_type | period_year | period_month | error ",
                  *history, *history, f"({2*n} rows)"])
    return {"daily_ingest": run(daily), "watchdog": run(daily[::-1]), "health": health}


def test_only_registered_aggregates_leave_the_classifier(capsys):
    slices = [(MEMBER, 19), ("fre_mercado_estrangeiro", 1), ("fre_posicao_acionaria_classe_acao", 1)]
    logs = logs_for(*slices)
    logs["health"] += "\nprivate-canary"
    assert classify(logs) == ("p1-reader", {
        "file": "src/pipeline/ingest_fre_governance.py",
        "slices": [{"member": m, "year": 2026, "count": c} for m, c in sorted(slices)],
    })
    assert capsys.readouterr() == ("", "")


def test_all_registered_members_and_no_unknown_or_duplicate_slices():
    assert MEMBER in MEMBERS
    for name in MEMBERS:
        assert classify(logs_for((name, 1)))[0] == "p1-reader"
    assert classify(logs_for(("fre_unknown", 1)))[1] == {}
    assert classify(logs_for((MEMBER, 1), (MEMBER, 1)))[1] == {}


@pytest.mark.parametrize("job,old,new", [
    ("daily_ingest", "1 source(s)", "2 source(s)"),
    ("watchdog", "2026:", "2025:"),
    ("watchdog", "doc 1", "doc 9"),
    ("daily_ingest", "1 absent", "2 absent"),
    ("watchdog", "0 with every", "1 with every"),
    ("watchdog", "CVM slice failed", "unknown error"),
    ("health", "1 UNHEALED", "2 UNHEALED"),
    ("health", "3 error rows", "1 error rows"),
    ("health", "1 absent", "3 absent"),
    ("health", " | 2026 |", " | 2025 |"),
    ("health", "(2 rows)", "(1 row)"),
    ("health", "SET", "FAIL: extra check"),
    ("daily_ingest", EXIT, ""),
])
def test_hold_on_mixed_incomplete_or_divergent_evidence(job, old, new):
    logs = logs_for((MEMBER, 1))
    assert old in logs[job]
    logs[job] = logs[job].replace(old, new, 1)
    assert classify(logs)[1] == {}


def test_missing_job_and_mixed_infrastructure_or_source_signals():
    logs = logs_for((MEMBER, 1))
    assert classify({}) == ("unknown", {})
    logs["watchdog"] += "\nTimeoutError"
    assert classify(logs) == ("source-transient", {})
    logs["daily_ingest"] += "\nFATAL: authentication failed"
    assert classify(logs) == ("infrastructure", {})


@pytest.mark.parametrize("colored,expected", [
    ("\033[31mFATAL: authentication failed\033[0m", "infrastructure"),
    ("\033[31mHTTP 503\033[0m", "source-transient"),
    ("\033[36;1m# backfill that hit CVMHostUnreachable\033[0m", "p1-reader"),
])
def test_colored_failures_are_not_hidden_by_workflow_syntax(colored, expected):
    logs = logs_for((MEMBER, 1))
    logs["health"] += "\n" + colored
    assert classify(logs)[0] == expected
