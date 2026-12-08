#!/usr/bin/env bash
# PreToolUse on Bash. Refuse `npm install|i|ci` when the directory it would run
# in is $HOME or has no package.json (the repo root has none; only dashboard/
# and webapp/ do). The effective directory is the hook payload's cwd, moved by
# any `cd` earlier in the same command, or `--prefix` / `-C` if given.
# `npm install -g` is allowed. Exit 2 blocks the call and shows stderr to Claude.
set -u
command -v python3 >/dev/null 2>&1 || exit 0
exec python3 -c '
import json, os, re, shlex, sys

p = json.load(sys.stdin)
cmd = (p.get("tool_input") or {}).get("command") or ""
if "npm" not in cmd:
    sys.exit(0)
home = os.path.expanduser("~")
cwd = p.get("cwd") or os.getcwd()

def resolve(base, d):
    return os.path.normpath(os.path.join(base, os.path.expanduser(d)))

def install_directory(words, cwd):
    target = cwd
    subcommand = None
    global_install = False
    args = iter(words)
    for arg in args:
        if arg in ("--prefix", "-C"):
            directory = next(args, None)
            if directory is not None:
                target = resolve(cwd, directory)
        elif arg.startswith("--prefix="):
            target = resolve(cwd, arg.split("=", 1)[1])
        elif arg in ("-g", "--global"):
            global_install = True
        elif subcommand is None and not arg.startswith("-"):
            if arg not in ("i", "install", "ci"):
                return None
            subcommand = arg
    if subcommand is not None and not global_install:
        return target
    return None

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
'
