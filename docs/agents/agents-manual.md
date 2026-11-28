# How to use the agents

A short manual for the owner. The rules are in the root `AGENTS.md`. The registry of
every agent, with its kill switch, is `docs/planning/AGENTS.md`. The labels are in
`docs/agents/triage-labels.md`.

## The picture

```mermaid
flowchart TD
    subgraph IN["Where issues come from"]
      I1["You open an issue"]
      I2["A red workflow (daily ingest, DB Health, watchdog) opens one"]
      I3["Sentinel (daily routine) opens one"]
    end
    IN --> T["conventions.yml adds needs-triage"]
    T --> O0["/orchestrate step 0: triage labels<br/>status + priority + type"]
    O0 -->|ready-for-human| H["You decide or act<br/>(deploy, DB write, secret, setting)"]
    O0 -->|ready-for-agent| Q["Queue: P0, P1, P2, oldest first"]
    O0 -->|too vague| C["Comment asks a question,<br/>needs-triage stays"]
    Q --> O1["/orchestrate: at most 2 subagents,<br/>one worktree and one issue each"]
    Q -.-> CB["Codex Builder (manual dispatch;<br/>weekly only if CODEX_BUILDER_ENABLED)"]
    O1 --> S["/ship: tests, docs, push, ready PR"]
    YOU2["You or any Claude session"] --> S
    S --> R{"Risky path?"}
    R -->|yes| CR["codex_review.yml posts a verdict"]
    CR -->|BLOCKING| F["/ship fixes, asks once for a new review"]
    F --> CR
    R -->|no| CI["CI (tests, gate files check)"]
    CR -->|OK| CI
    CI -->|red, 3 rounds max| S
    CI --> G{"Gate file changed?"}
    G -->|no| AM["Auto-merge on green"]
    G -->|yes| YM["You merge by hand"]
    CB -.-> DR["Draft PR: you mark it ready"]
    AM --> D["A merge deploys nothing:<br/>daily run 03:00 (06:00 UTC) applies SQL;<br/>you deploy edge functions"]
    YM --> D
```

## The agents

| Agent | How you start it | What it does | What it never does |
| --- | --- | --- | --- |
| `/orchestrate [label]` | Type it in a Claude Code session on this repo | Triages new issues (labels), shows the queue, then runs at most 2 subagents. Each one fixes one issue and runs `/ship`. Ends with one table. | Merge, deploy, write to the database, set `wontfix` or `P3-parked` |
| `/ship` | Type it when a branch is done, or say "ship it" | Tests, changelog fragment, push, ready PR, label, waits for the Codex review, fixes red CI (3 rounds), turns on auto-merge unless a gate file changed | Merge, deploy, write to the database |
| Codex review | Starts by itself on a ready PR that touches a risky path. A new review: Actions, **Codex review**, Run workflow, `pr` | Posts one PR comment: `Verdict: OK` or `BLOCKING`, with `[P0]`..`[P2]` findings | Change code, push, label, merge |
| `@codex` in an issue | Write `@codex` and a question in an issue or comment | Posts one read-only answer | Change anything |
| Codex Builder | Actions, **Codex issue responder and Builder**, Run workflow (`dry_run=true` first) | Takes one `ready-for-agent` dataset or API issue, opens one draft PR | Run on a schedule before you set `CODEX_BUILDER_ENABLED=true` (#1079) |
| `@claude` in an issue | Write `@claude` in an issue or comment | Pushes a `claude/` branch and posts a link; you open the PR | Open the PR |
| Sentinel | Daily routine at 05:51 UTC-3 (08:51 UTC); its runtime is not yet verified (#1079) | Checks coverage, the ingest log and source drift; opens one issue | Write code |
| Health workflows | `health.yml`, `watchdog.yml`, `publish_check.yml`, on a schedule | Open or comment on an issue when something is red | Fix it |

Risky paths for the Codex review: `src/store/`, `src/fetchers/`, `src/pipeline/`,
`src/parsers/validation.py`, `serve/`, `supabase/functions/`,
`scripts/verify_pipeline.py`, `.github/`, `.claude/`, `AGENTS.md`, `CLAUDE.md`. The
list is the `paths:` filter of `.github/workflows/codex_review.yml`.

Gate files (you merge by hand): `.github/`, `.claude/`, `CLAUDE.md`, `AGENTS.md`,
`docs/planning/AGENTS.md`, `scripts/verify_pipeline.py`. The list is
`scripts/gate_files.py`.

## What only you do

1. Merge a PR that changes a gate file.
2. Deploy: `supabase functions deploy <fn> --project-ref zcjbtpxuhdekpwcxmepn --no-verify-jwt`.
3. Run SQL that writes data or changes the schema in production.
4. Set secrets and repository variables, and change the `main` ruleset.
5. Answer `ready-for-human` issues. Set `wontfix` or `P3-parked`.

## Recipes

- **"Work the backlog."** Start a Claude Code session and type `/orchestrate`. Check
  the labels in its first table. Change any label you disagree with, then let it run.
- **"Only the bugs."** `/orchestrate bug`.
- **"I finished a change in this session."** Type `/ship`.
- **"Get a second opinion on a PR."** Run **Codex review** with its number.
- **"Something is red."** The workflow opened an issue. Run `/orchestrate`: step 0
  labels it, and a subagent takes it when it is `ready-for-agent`.
- **"Stop an agent."** Use the kill switch in `docs/planning/AGENTS.md`: disable the
  workflow or the routine. `/orchestrate` and `/ship` run only when you start them.
