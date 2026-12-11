#!/usr/bin/env bash
# SessionStart (startup, resume, compact): put the owner's decision rule in the
# session's context, so it survives a compaction. Stdout lands in the context.
# Never blocks.
cat <<'EOF'
Owner rule, decisions (2026-12-11): when 2 or more owner decisions are pending
(a PR to merge or not, an issue option, a dispatch, a setting only the owner can
change), do not list them as prose and wait. For each decision:
  1. Say what it is in one line, with the PR or issue number.
  2. Give the options with pros and cons, one line each.
  3. Put the recommended option first, marked "(Recomendado)".
Then ask with AskUserQuestion pop-ups (at most 4 questions per call; send more
calls when there are more decisions). Write in Portuguese, in the i-have-adhd
style: next action first, short lines, no preamble. One decision alone needs no
pop-up unless the owner asks for one.
EOF
exit 0
