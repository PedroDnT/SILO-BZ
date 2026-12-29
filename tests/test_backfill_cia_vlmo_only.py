"""`cia_vlmo_only`: a VLMO history load that reads no other company file (#1511)."""

import argparse
import json
import os
import re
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
        await run_backfill.main(argparse.Namespace(cvm_only=True, **asked))


# Not a source: the scope itself, or a start date that only its own source reads.
NOT_A_CONFLICT = {"start_year", "end_year", "entity", "cvm_only", "cia_vlmo_only",
                  "bacen_start", "ibge_start", "b3_start_year", "ifdata_start"}


def _parser(monkeypatch):
    seen = []
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", lambda self, *a: seen.append(self))
    run_backfill.parse_args()
    monkeypatch.undo()
    return seen[0]


def test_every_option_is_a_conflict_or_a_known_exception(monkeypatch):
    """A new source option must be put in CIA_VLMO_CONFLICTS (or named above)."""
    options = {a.dest: a.default for a in _parser(monkeypatch)._actions if a.dest != "help"}
    conflicts = set(run_backfill.CIA_VLMO_CONFLICTS)
    assert not conflicts & NOT_A_CONFLICT
    assert conflicts | NOT_A_CONFLICT == options.keys()
    # The check reads "set" as neither None nor False, so no conflict may have another default.
    assert {options[key] for key in conflicts} <= {None, False}


async def test_every_other_source_option_is_refused_before_any_run(monkeypatch):
    parser = _parser(monkeypatch)

    def refuse(*args, **kwargs):
        raise AssertionError("a source started")

    for name in ("CVMIngestor", "BacenIngestor", "B3Ingestor", "IbgeIngestor", "FnetIngestor"):
        monkeypatch.setattr(run_backfill, name, refuse)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    base = ["--entity", "cia_aberta", "--cia-vlmo-only"]
    actions = {a.dest: a for a in parser._actions}
    for key in run_backfill.CIA_VLMO_CONFLICTS:
        action = actions[key]
        # An empty text is what a blank dispatch field sends: it is set, not absent.
        value = [] if action.nargs == 0 else [action.choices[0] if action.choices else ""]
        args = parser.parse_args([*base, "--cvm-only", action.option_strings[0], *value])
        with pytest.raises(SystemExit, match=f"combined with {key}$"):
            await run_backfill.main(args)
    with pytest.raises(SystemExit, match="requires --cvm-only"):
        await run_backfill.main(parser.parse_args(base))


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


def _python(expression):
    """A backfill.yml `if:` as Python. Unknown syntax fails in eval, not in silence."""
    text = expression.removeprefix("${{").removesuffix("}}").strip()
    text = re.sub(r"needs\.([\w-]+)\.result", r"results['\1']", text)
    text = re.sub(r"inputs\.(\w+)", r"inputs['\1']", text)
    text = re.sub(r"!(?!=)", " not ", text).replace("&&", " and ").replace("||", " or ")
    return re.sub(r"\btrue\b", "True", text)


def _dispatch(**changes):
    """The result of each job for this dispatch, when every job that starts and refuses nothing succeeds."""
    wf = _workflow()
    given = {k: v.get("default") for k, v in wf.get("on", wf.get(True))["workflow_dispatch"]["inputs"].items()}
    assert changes.keys() <= given.keys()
    results = {}
    scope = {"inputs": given | changes, "results": results, "always": lambda: True, "cancelled": lambda: False,
             "contains": lambda items, item: item in items, "fromJSON": json.loads}

    def true(expression):
        return bool(eval(_python(expression), {"__builtins__": {}}, scope))

    jobs = dict(wf["jobs"])
    while jobs:
        for name, job in list(jobs.items()):
            needs = job.get("needs") or []
            needs = [needs] if isinstance(needs, str) else needs
            if not set(needs) <= results.keys():
                continue
            condition = job.get("if", "${{ True }}")
            started = ("always()" in condition or all(results[n] == "success" for n in needs)) and true(condition)
            refused = started and any(
                true(s["if"]) for s in job["steps"]
                if s.get("run", "").strip().endswith("exit 1") and "inputs." in s.get("if", ""))
            results[name] = "failure" if refused else "success" if started else "skipped"
            del jobs[name]
    return results


def _succeeded(**changes):
    return {name for name, result in _dispatch(**changes).items() if result == "success"}


def test_a_vlmo_dispatch_runs_only_the_company_job():
    assert _succeeded(entity="cia_aberta", cia_vlmo_only=True, start_year="2019", end_year="2024") == {
        "apply-schema", "inspect-coverage", "cvm-preflight", "backfill-other"}


OTHER_SCOPES = {
    "entity": "all", "cia_fre_only": True, "bacen_only": True, "bacen_start": "1980-01-01", "bacen_sources": "sgs",
    "ibge": True, "tesouro": True, "fi_doc_type": "cda", "blc5_receipt": "{}", "fi_repair_gaps": True,
    "fi_force": True, "fi_months": "2019-04", "fnet_start": "2026-01-01", "fnet_end": "2026-01-02",
    "fnet_sweep": True, "fnet_diff": True, "fnet_distribution": True,
}


def test_every_workflow_input_is_a_scope_or_the_years():
    wf = _workflow()
    inputs = wf.get("on", wf.get(True))["workflow_dispatch"]["inputs"]
    assert OTHER_SCOPES.keys() | {"start_year", "end_year", "cia_vlmo_only"} == inputs.keys()


@pytest.mark.parametrize("change", [
    *({k: v} for k, v in OTHER_SCOPES.items()), {"entity": "fi"}, {"fi_doc_type": "cda_bancos"},
    {"entity": "fi", "fi_doc_type": "cda_bancos"}, {"bacen_only": True, "ibge": True},
    {"entity": "all", "ibge": True, "tesouro": True},
])
def test_no_job_that_loads_starts_after_a_mixed_dispatch(change):
    results = _dispatch(**{"entity": "cia_aberta", "cia_vlmo_only": True} | change)
    assert "failure" in results.values(), "the dispatch must end red"
    # cvm-preflight only asks the source whether it answers.
    assert {name for name, r in results.items() if r == "success"} <= {"cvm-preflight"}
