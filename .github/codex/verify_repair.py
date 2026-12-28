"""Verify the exact proposed patch in the unprivileged model job, never in publish."""

from contextlib import contextmanager
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree


@contextmanager
def checkout(base, path):
    git = ["git", "-c", "core.hooksPath=/dev/null", "worktree"]
    subprocess.run([*git, "add", "--detach", path, base], check=True)
    try:
        yield path
    finally:
        subprocess.run([*git, "remove", "--force", path], check=True)


def results(root, tests, report, expected):
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=short",
                             f"--junitxml={report}", *tests], cwd=root, timeout=120)
    if result.returncode != expected:
        raise RuntimeError("Expected a failing regression on the base and a passing repair")
    matched = set()
    for case in ElementTree.parse(report).iter("testcase"):
        if case.find("error") is not None or case.find("skipped") is not None:
            raise RuntimeError("A regression must run without skips or fixture errors")
        if (case.find("failure") is not None) == bool(expected):
            matched.add((case.attrib["classname"], case.attrib["name"]))
    return matched


def verify(base, patch):
    if not patch.stat().st_size:
        return  # No proposed change. The publisher releases the claim.
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        with checkout(base, root / "old") as old, checkout(base, root / "new") as new:
            subprocess.run(["git", "apply", "--index", patch.resolve()], cwd=new, check=True)
            added = subprocess.check_output(
                ["git", "diff", "--cached", "--name-only", "--diff-filter=A", "-z"], cwd=new, text=True)
            tests = [p for p in added.split("\0") if re.fullmatch(r"tests/test_[A-Za-z0-9_]+\.py", p)]
            if not tests:
                raise RuntimeError("No new regression test")
            for path in tests:
                if (new / path).is_symlink() or not (new / path).read_bytes().strip():
                    raise RuntimeError("Expected a nonempty regression file")
                (old / path).parent.mkdir(exist_ok=True)
                shutil.copyfile(new / path, old / path)
            failed = results(old, tests, root / "before.xml", 1)
            passed = results(new, tests, root / "after.xml", 0)
            if not failed or not failed <= passed:
                raise RuntimeError("Every failing case must pass on the proposed revision")
            print(f"Verified {len(failed)} failing case(s) fixed by the proposed patch")


if __name__ == "__main__":
    verify(sys.argv[1], Path(sys.argv[2]))
