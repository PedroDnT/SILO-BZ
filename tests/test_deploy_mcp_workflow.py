"""Pins deploy_mcp.yml, the workflow that deploys the live Edge Functions.

It deploys to production, so the rules that keep it safe are asserted here
rather than trusted to review:

* manual dispatch only — an MCP tool calls an api.* function that is live only
  after the analytical layer is applied, so a deploy on every merge would
  publish tools whose SQL is not there yet;
* functions only — never ``supabase config push`` / ``db push``, which would
  overwrite the production project's settings with the CLI's defaults
  (supabase/config.toml says why);
* ``--no-verify-jwt`` and the right project, matching config.toml and AGENTS.md;
* the token comes from a secret, never from the file;
* the deploy is proven by asking the live gateway to answer.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/deploy_mcp.yml"
PROJECT_REF = "zcjbtpxuhdekpwcxmepn"


def _spec() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _runs() -> str:
    steps = _spec()["jobs"]["deploy"]["steps"]
    return "\n".join(s.get("run", "") for s in steps)


def test_dispatch_only():
    triggers = _spec().get(True) or _spec().get("on")  # PyYAML reads `on:` as True
    assert set(triggers) == {"workflow_dispatch"}, (
        "deploy_mcp.yml must stay manual: tools go live before their SQL otherwise"
    )


def test_deploys_functions_only_never_pushes_config():
    text = WORKFLOW.read_text(encoding="utf-8")
    runs = _runs()
    for fn in ("silo-api", "silo-mcp-v2", "silo-billing"):
        # The CLI refuses to deploy without a terminal unless confirmed up front.
        assert f"supabase functions deploy {fn} --project-ref \"$PROJECT_REF\" --no-verify-jwt --yes" in runs
    assert _spec()["jobs"]["deploy"]["env"]["PROJECT_REF"] == PROJECT_REF
    for forbidden in ("config push", "db push", "db reset"):
        assert f"supabase {forbidden}" not in runs, f"`supabase {forbidden}` must never run here"
    assert "SUPABASE_ACCESS_TOKEN: ${{ secrets.SUPABASE_ACCESS_TOKEN }}" in text


def test_the_retired_v1_mcp_cannot_be_deployed():
    assert not re.search(r"functions deploy silo-mcp(?!-v2)", _runs())
    triggers = _spec().get(True) or _spec().get("on")
    target = triggers["workflow_dispatch"]["inputs"]["target"]
    assert target["default"] == "v2" and set(target["options"]) == {"v2", "billing"}


def test_the_live_gateway_is_checked_after_the_deploy():
    names = [s.get("name", "") for s in _spec()["jobs"]["deploy"]["steps"]]
    deploy = names.index("Deploy silo-api and silo-mcp-v2")
    assert names.index("v2 gateway answers") > deploy
