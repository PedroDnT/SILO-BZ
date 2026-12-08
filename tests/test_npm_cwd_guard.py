"""Check the directory guard without running npm."""

import json
import subprocess
from pathlib import Path

import pytest


HOOK = Path(__file__).resolve().parents[1] / ".claude/hooks/npm-cwd-guard.sh"


def run_guard(tmp_path, command):
    tool_request = {"cwd": str(tmp_path), "tool_input": {"command": command}}
    return subprocess.run(
        ["bash", str(HOOK)],
        input=json.dumps(tool_request),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "command",
    [
        'npm --prefix "{target}" install',
        'npm --prefix="{target}" ci',
        'npm -C "{target}" i',
        'npm --silent --prefix "{target}" ci',
        'npm --cache tmp --prefix "{target}" ci',
        'npm --loglevel verbose --prefix "{target}" install',
    ],
)
def test_install_uses_prefix_before_the_subcommand(tmp_path, command):
    project = tmp_path / "package directory"
    project.mkdir()
    (project / "package.json").write_text("{}\n", encoding="utf-8")

    assert run_guard(tmp_path, command.format(target=project.name)).returncode == 0
    blocked = run_guard(tmp_path, command.format(target="missing"))
    assert blocked.returncode == 2
    assert f"{tmp_path / 'missing'} has no package.json" in blocked.stderr


@pytest.mark.parametrize(
    ("command", "exit_code"),
    [
        ("npm install", 2),
        ("npm install --prefix missing", 2),
        ("npm --prefix missing run install", 0),
        ("npm --cache install root", 0),
        ("npm -w install root", 0),
        ("npm --prefix missing install --global", 0),
        ("cd project && npm ci", 0),
    ],
)
def test_install_guard_keeps_existing_behavior(tmp_path, command, exit_code):
    project = tmp_path / "project"
    project.mkdir()
    (project / "package.json").write_text("{}\n", encoding="utf-8")

    assert run_guard(tmp_path, command).returncode == exit_code
