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
prefix_options = {"--prefix", "-C"}
value_options = prefix_options | {
    "--cache", "--globalconfig", "--location", "--loglevel", "--registry",
    "--tag", "--userconfig", "--workspace", "-w",
}

def resolve(base, d):
    return os.path.normpath(os.path.join(base, os.path.expanduser(d)))

def read_npm_options(words, cwd):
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
        return json.loads(parsed.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None

def read_shell_options(words):
    # The Bash hook can run before a Node version manager initializes, or
    # find a launcher in place of the npm CLI. Keep the local install guard
    # usable in those cases, including the documented prefix options.
    options = {}
    args = iter(words)
    for arg in args:
        if arg == "--":
            options.setdefault("command", next(args, None))
            break
        key, equals, value = arg.partition("=")
        if key in value_options:
            value = value if equals else next(args, None)
            if key in prefix_options:
                options["prefix"] = value
            elif key == "--location":
                options["location"] = value
        elif key in ("-g", "--global", "--no-global"):
            options["globalInstall"] = key != "--no-global" and value != "false"
        elif not arg.startswith("-") and "command" not in options:
            if arg not in install_commands:
                return {}
            options["command"] = arg
    if options.get("location") == "global":
        options["globalInstall"] = True
    return options

def install_directory(words, cwd):
    if not install_commands.intersection(words):
        return None
    options = read_npm_options(words, cwd)
    if options is None:
        options = read_shell_options(words)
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
