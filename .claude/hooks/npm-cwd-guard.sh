#!/usr/bin/env bash
# PreToolUse on Bash. Refuse `npm install|i|ci` when the directory it would run
# in is $HOME or has no package.json (the repo root has none; only dashboard/
# and webapp/ do). The effective directory is the hook payload's cwd, moved by
# any `cd` earlier in the same command, or `--prefix` / `-C` if given.
# `npm install -g` is allowed. Exit 2 blocks the call and shows stderr to Claude.
set -u
command -v python3 >/dev/null 2>&1 || exit 0
exec python3 -c '
import json, os, re, shlex, shutil, subprocess, sys

p = json.load(sys.stdin)
cmd = (p.get("tool_input") or {}).get("command") or ""
if "npm" not in cmd:
    sys.exit(0)
home = os.path.expanduser("~")
cwd = p.get("cwd") or os.getcwd()
parser_path = os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), "npm-install-args.cjs")
install_commands = {"i", "install", "ci"}

def resolve(base, d):
    return os.path.normpath(os.path.join(base, os.path.expanduser(d)))

def install_directory(words, cwd):
    if not install_commands.intersection(words):
        return None
    npm_path = shutil.which("npm")
    if npm_path is None:
        return None
    try:
        parsed = subprocess.run(
            ["node", parser_path, npm_path],
            cwd=cwd,
            input=json.dumps(words),
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        options = json.loads(parsed.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        print("Unable to determine the npm install directory from its options.", file=sys.stderr)
        sys.exit(2)
    if options.get("command") not in install_commands or options.get("globalInstall"):
        return None
    return resolve(cwd, options["prefix"]) if options.get("prefix") else cwd

# Walk the command segment by segment, tracking cd.
for seg in re.split(r"&&|\|\||;|\n", cmd):
    try:
        w = shlex.split(seg)
    except ValueError:
        w = seg.split()
    if not w:
        continue
    if w[0] == "cd":
        cwd = resolve(cwd, w[1] if len(w) > 1 else "~")
        continue
    if w[0] != "npm":
        continue
    target = install_directory(w[1:], cwd)
    if target is None:
        continue
    if target == home:
        why = "it would run in $HOME"
    elif not os.path.isfile(os.path.join(target, "package.json")):
        why = f"{target} has no package.json"
    else:
        continue
    shown = " ".join(w)
    print(f"Refusing `{shown}`: {why}. cd into dashboard/ or webapp/ "
          "first and confirm that is the intended target (AGENTS.md, Environment).",
          file=sys.stderr)
    sys.exit(2)
' "${BASH_SOURCE[0]}"
