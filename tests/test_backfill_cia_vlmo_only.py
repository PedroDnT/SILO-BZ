"""`cia_vlmo_only`: a VLMO history load that reads no other company file (#1511)."""

import argparse
import os
import subprocess
import warnings
from contextlib import nullcontext
from pathlib import Path

import pytest

from src.pipeline import cvm_pipeline, run_backfill
from src.pipeline.cvm_pipeline import CVMIngestor

ROOT = Path(__file__).resolve().parents[1]
MEMBERS = ("vlmo", "vlmo_con")


class _Service:
    """Two source rows per slice; records every fetch."""

    def __init__(self):
        self.fetched = []

    async def fetch(self, *, entity, doc_type, year, month):
        assert (entity, month) == ("cia_aberta", None)
        self.fetched.append((doc_type, year))
        return [{}, {}]


class _Client:
    """Holds the audit rows by run_id: upserted at the start, updated at the finish."""

    rowcount = 1

    def __init__(self):
        self.audit = {}

    def cursor(self):
        return nullcontext(self)

    def execute(self, sql, params):
        assert sql.startswith("UPDATE cvm_ingest_log SET rows_upserted=%s, status=%s")
        self.audit[params[-1]].update(rows_upserted=params[0], status=params[1])


@pytest.fixture
def ingestor(monkeypatch):
    """The real slices and audit rows, with the network and the database stubbed."""
    client = _Client()
    ing = CVMIngestor(service=_Service(), cia_fetcher=object(), client=client)

    def upsert(client, table, rows, conflict_columns=None):
        assert table == "cvm_ingest_log"
        for row in rows:
            assert row["run_id"] not in client.audit
            client.audit[row["run_id"]] = dict(row)
        return len(rows)

    monkeypatch.setattr(cvm_pipeline, "upsert_rows", upsert)
    monkeypatch.setattr(cvm_pipeline, "ingest_vlmo_filing", lambda conn, raw, year: 1)
    monkeypatch.setattr(cvm_pipeline, "ingest_vlmo_movement", lambda conn, raw, stats, year: 2)
    monkeypatch.setattr(ing, "_previous_ok_rows", lambda *a: None)
    return ing


async def test_only_the_two_vlmo_members_run_with_one_audit_row_a_slice(ingestor):
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a dropped slice must not leave an un-awaited coroutine
        totals = await ingestor.backfill(
            start_year=2019, end_year=2024, entity_filter="cia_aberta", cia_vlmo_only=True,
        )
    expected = sorted((member, year) for member in MEMBERS for year in range(2019, 2025))
    assert sorted(ingestor._service.fetched) == expected
    rows = ingestor._supabase.audit.values()
    assert sorted((r["doc_type"], r["period_year"]) for r in rows) == expected
    assert {(r["entity"], r["status"]) for r in rows} == {("cia_aberta", "ok")}
    assert {t: n for t, n in totals.items() if n} == {"cvm_vlmo_filing": 6, "cvm_vlmo_movement": 12}


REFUSED = [
    ({"entity": None}, "requires entity cia_aberta"),
    ({"entity": "fi"}, "requires entity cia_aberta"),
    ({"cia_fre_only": True}, "combined with cia_fre_only"),
    ({"doc_type": "recompra_acoes"}, "combined with doc_type"),
    ({"buyback_receipt": "{\"a\": 1}"}, "combined with buyback_receipt"),
    ({"buyback_archive": "a.zip"}, "combined with buyback_archive"),
    ({"start_year": 2017}, "from 2018 on"),
    ({"start_year": 2024, "end_year": 2019}, "from 2018 on"),
]


@pytest.mark.parametrize("change, message", REFUSED)
async def test_a_mixed_scope_is_refused_before_any_fetch(ingestor, monkeypatch, change, message):
    asked = {"entity": "cia_aberta", "start_year": 2019, "end_year": 2024, "cia_vlmo_only": True} | change

    renamed = {"entity": "entity_filter", "doc_type": "doc_type_filter"}
    with pytest.raises(ValueError, match=message):
        await ingestor.backfill(**{renamed.get(k, k): v for k, v in asked.items()})
    assert not ingestor._service.fetched and not ingestor._supabase.audit

    def refuse():
        raise AssertionError("the command line must refuse before it builds an ingestor")

    monkeypatch.setattr(run_backfill, "CVMIngestor", refuse)
    with pytest.raises(SystemExit, match=message):
        await run_backfill.main(argparse.Namespace(**asked))


async def test_the_command_line_passes_the_flag(monkeypatch):
    seen = {}

    class Ingestor:
        failures = skips = ()

        async def backfill(self, **kwargs):
            seen.update(kwargs)
            return {"cvm_vlmo_filing": 1}

    monkeypatch.setattr(run_backfill, "CVMIngestor", Ingestor)
    monkeypatch.setattr("sys.argv", [
        "run_backfill", "--cvm-only", "--entity", "cia_aberta",
        "--start-year", "2019", "--end-year", "2024", "--cia-vlmo-only",
    ])
    await run_backfill.main(run_backfill.parse_args())
    assert seen["cia_vlmo_only"] is True and seen["cia_fre_only"] is False
    assert (seen["entity_filter"], seen["start_year"], seen["end_year"]) == ("cia_aberta", 2019, 2024)


def _workflow():
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load((ROOT / ".github/workflows/backfill.yml").read_text(encoding="utf-8"))


def test_the_workflow_offers_it_off_by_default_within_the_input_limit():
    wf = _workflow()
    inputs = wf.get("on", wf.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["cia_vlmo_only"]["type"] == "boolean" and inputs["cia_vlmo_only"]["default"] is False
    assert len(inputs) <= 25  # GitHub's limit for workflow_dispatch


@pytest.mark.parametrize("fre, vlmo, flags", [
    ("false", "false", []), ("true", "false", ["--cia-fre-only"]), ("false", "true", ["--cia-vlmo-only"]),
])
def test_the_workflow_step_passes_only_the_flag_that_is_on(tmp_path, fre, vlmo, flags):
    step = next(s for s in _workflow()["jobs"]["backfill-other"]["steps"] if "run_backfill" in s.get("run", ""))
    assert step["env"]["CIA_VLMO_ONLY"] == "${{ inputs.cia_vlmo_only }}"
    fake = tmp_path / "python"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    fake.chmod(0o755)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "ENTITY": "cia_aberta", "START_YEAR": "2019",
           "END_YEAR": "2024", "CIA_FRE_ONLY": fre, "CIA_VLMO_ONLY": vlmo}
    done = subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True, text=True, check=True)
    assert [a for a in done.stdout.split() if a.startswith("--cia-")] == flags


def test_the_workflow_refuses_a_mixed_scope_before_any_cvm_job():
    jobs = _workflow()["jobs"]
    steps = jobs["cvm-preflight"]["steps"]
    step = next(s for s in steps if "cia_vlmo_only" in s.get("if", ""))
    assert step["if"] == (
        "${{ inputs.cia_vlmo_only == true && (inputs.entity != 'cia_aberta' || inputs.cia_fre_only == true) }}")
    assert "exit 1" in step["run"]
    assert steps.index(step) < next(i for i, s in enumerate(steps) if "uses" in s)
    for name in ("backfill-fi", "backfill-other", "backfill-etf"):
        assert "cvm-preflight" in jobs[name]["needs"]
    assert "inputs.cia_vlmo_only" in jobs["bank-rehearsal"]["steps"][0]["if"]
