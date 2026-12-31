"""`cia_fre_only`: an FRE history load that does not re-read ITR/DFP (#1486)."""

import argparse
import warnings
from pathlib import Path

import pytest

from src.pipeline import run_backfill
from src.pipeline.cvm_pipeline import _FRE_GOVERNANCE_MEMBERS, CVMIngestor
from tests.test_backfill_cia_vlmo_only import OTHER_SCOPES, _dispatch, _parser

ROOT = Path(__file__).resolve().parents[1]


def _ingestor(calls):
    ingestor = CVMIngestor(service=object(), cia_fetcher=object(), client=object())

    def stub(name):
        def make(*args):
            async def run():
                calls.append((name, *args))
                return 0
            return run()
        return make

    for name in ("cad", "ipe", "fca", "share_counts", "fre", "fre_ovm", "vlmo", "parecer", "fre_governance", "fre_workforce", "itr_dfp"):
        setattr(ingestor, f"ingest_cia_{name}", stub(name))
    return ingestor


async def test_only_the_fre_slices_run():
    calls = []
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a dropped slice must not leave an un-awaited coroutine
        await _ingestor(calls).backfill(
            start_year=2024, end_year=2024, entity_filter="cia_aberta", cia_fre_only=True,
        )
    assert {c[0] for c in calls} == {"fre", "fre_ovm", "fre_governance", "fre_workforce"}
    assert {c[1] for c in calls if c[0] == "fre"} == {"fre_capital_social", "fre_distribuicao_capital"}
    assert {c[1] for c in calls if c[0] == "fre_governance"} == set(_FRE_GOVERNANCE_MEMBERS)


async def test_the_default_still_runs_everything():
    calls = []
    await _ingestor(calls).backfill(start_year=2024, end_year=2024, entity_filter="cia_aberta")
    assert {c[0] for c in calls} == {
        "cad", "ipe", "fca", "share_counts", "fre", "fre_ovm", "vlmo", "parecer", "fre_governance", "fre_workforce",
        "itr_dfp"}


@pytest.mark.parametrize("entity", [None, "fi", "fii"])
async def test_another_entity_is_refused(entity):
    with pytest.raises(ValueError, match="cia_fre_only requires"):
        await _ingestor([]).backfill(entity_filter=entity, cia_fre_only=True)
    with pytest.raises(SystemExit, match="--cia-fre-only requires"):
        await run_backfill.main(argparse.Namespace(entity=entity, cia_fre_only=True))


def test_the_workflow_offers_it_off_by_default_and_passes_the_flag():
    yaml = pytest.importorskip("yaml")
    text = (ROOT / ".github/workflows/backfill.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    option = wf.get("on", wf.get(True))["workflow_dispatch"]["inputs"]["cia_fre_only"]
    assert option["type"] == "boolean" and option["default"] is False
    step = next(s for s in wf["jobs"]["backfill-other"]["steps"] if "run_backfill" in s.get("run", ""))
    assert step["env"]["CIA_FRE_ONLY"] == "${{ inputs.cia_fre_only }}"
    assert "--cia-fre-only" in step["run"]


async def test_every_other_source_option_is_refused_before_any_run(monkeypatch):
    """The list is the one of --cia-vlmo-only, whose test covers every option of the parser."""
    parser = _parser(monkeypatch)

    def refuse(*args, **kwargs):
        raise AssertionError("a source started")

    for name in ("CVMIngestor", "BacenIngestor", "B3Ingestor", "IbgeIngestor", "FnetIngestor"):
        monkeypatch.setattr(run_backfill, name, refuse)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    base = ["--entity", "cia_aberta", "--cia-fre-only"]
    actions = {a.dest: a for a in parser._actions}
    for key in {*run_backfill.CIA_VLMO_CONFLICTS, "cia_vlmo_only"} - {"cia_fre_only"}:
        action = actions[key]
        # An empty text is what a blank dispatch field sends: it is set, not absent.
        value = [] if action.nargs == 0 else [action.choices[0] if action.choices else ""]
        args = parser.parse_args([*base, "--cvm-only", action.option_strings[0], *value])
        with pytest.raises(SystemExit) as stop:
            await run_backfill.main(args)
        message = str(stop.value)
        assert "cannot be combined with" in message and key in message and "cia_fre_only" in message
    with pytest.raises(SystemExit, match="cia_fre_only requires --cvm-only"):
        await run_backfill.main(parser.parse_args(base))


async def test_a_correct_command_still_reaches_the_company_backfill(monkeypatch):
    seen = {}

    class Ingestor:
        failures = skips = ()

        async def backfill(self, **kwargs):
            seen.update(kwargs)
            return {"cvm_fre_capital_social": 1}

    monkeypatch.setattr(run_backfill, "CVMIngestor", Ingestor)
    monkeypatch.setattr("sys.argv", [
        "run_backfill", "--entity", "cia_aberta", "--start-year", "2010", "--end-year", "2024",
        "--cvm-only", "--cia-fre-only",
    ])
    await run_backfill.main(run_backfill.parse_args())
    assert seen["cia_fre_only"] is True and seen["cia_vlmo_only"] is False
    assert (seen["entity_filter"], seen["start_year"], seen["end_year"]) == ("cia_aberta", 2010, 2024)


def test_a_correct_dispatch_runs_only_the_company_job():
    results = _dispatch(entity="cia_aberta", cia_fre_only=True, start_year="2010", end_year="2024")
    assert {name for name, result in results.items() if result == "success"} == {
        "apply-schema", "inspect-coverage", "cvm-preflight", "backfill-other"}
    assert "failure" not in results.values()


@pytest.mark.parametrize("change", [
    *({k: v} for k, v in OTHER_SCOPES.items() if k != "cia_fre_only"), {"cia_vlmo_only": True},
    {"entity": "fi"}, {"entity": "fi", "fi_doc_type": "cda_bancos"},
    {"bacen_only": True, "ibge": True}, {"entity": "all", "ibge": True, "tesouro": True},
])
def test_no_job_that_loads_starts_after_a_mixed_dispatch(change):
    results = _dispatch(**{"entity": "cia_aberta", "cia_fre_only": True} | change)
    assert "failure" in results.values(), "the dispatch must end red"
    # cvm-preflight only asks the source whether it answers.
    assert {name for name, r in results.items() if r == "success"} <= {"cvm-preflight"}
