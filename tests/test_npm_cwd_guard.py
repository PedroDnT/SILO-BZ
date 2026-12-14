"""Check the directory guard without running npm."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


HOOK = Path(__file__).resolve().parents[1] / ".claude/hooks/npm-cwd-guard.sh"


def run_guard(tmp_path, command, *, env=None):
    tool_request = {"cwd": str(tmp_path), "tool_input": {"command": command}}
    return subprocess.run(
        [shutil.which("bash"), str(HOOK)],
        input=json.dumps(tool_request),
        capture_output=True,
        text=True,
        check=False,
        env=env,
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


@pytest.mark.parametrize("has_npm_shim", [False, True])
def test_install_guard_when_npm_parser_is_unavailable(tmp_path, has_npm_shim):
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "python3").symlink_to(sys.executable)
    if has_npm_shim:
        node = shutil.which("node")
        if node is None:
            pytest.skip("Node is needed to exercise the npm launcher")
        (tools / "node").symlink_to(node)
        npm_shim = tools / "npm"
        npm_shim.write_text("#!/bin/sh\nexit 42\n", encoding="utf-8")
        npm_shim.chmod(0o755)
    env = {**os.environ, "PATH": str(tools)}
    project = tmp_path / "project"
    project.mkdir()
    (project / "package.json").write_text("{}\n", encoding="utf-8")

    for command, exit_code in (
        ("nvm use && npm install", 2),
        ("npm --cache install root", 0),
        ("npm --cache tmp --prefix missing ci", 2),
        ("npm --prefix missing -- ci", 2),
        ("npm --cache tmp --prefix project ci", 0),
    ):
        assert run_guard(tmp_path, command, env=env).returncode == exit_code
