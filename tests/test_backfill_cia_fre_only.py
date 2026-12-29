"""`cia_fre_only`: an FRE history load that does not re-read ITR/DFP (#1486)."""

import argparse
import warnings
from pathlib import Path

import pytest

from src.pipeline import run_backfill
from src.pipeline.cvm_pipeline import _FRE_GOVERNANCE_MEMBERS, CVMIngestor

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


def test_the_workflow_refuses_another_entity_before_any_cvm_job():
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load((ROOT / ".github/workflows/backfill.yml").read_text(encoding="utf-8"))["jobs"]
    first = jobs["cvm-preflight"]["steps"][0]
    assert first["if"] == "${{ inputs.cia_fre_only == true && inputs.entity != 'cia_aberta' }}"
    assert "exit 1" in first["run"]
    for name in ("backfill-fi", "backfill-other", "backfill-etf"):
        assert "cvm-preflight" in jobs[name]["needs"]
        assert "always()" not in jobs[name]["if"]
