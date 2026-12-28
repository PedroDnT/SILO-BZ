# How to use the agents

A short manual for the owner. The rules are in the root `AGENTS.md`. The registry of
every agent, with its kill switch, is `docs/planning/AGENTS.md`. The labels are in
`docs/agents/triage-labels.md`.

## The picture

```mermaid
flowchart TD
    subgraph IN["Where issues come from"]
      I1["You open an issue"]
      I2["Ingest or health opens a report"]
      I3["Sentinel (daily routine) opens one"]
    end
    I2 --> M["Watchdog retry and daily reconciliation"]
    M -->|Unresolved| T["Triage"]
    I1 --> T
    I3 --> T
    T --> O0["/orchestrate step 0: triage labels<br/>status + priority + type"]
    O0 -->|ready-for-human| H["You decide or act<br/>(deploy, DB write, secret, setting)"]
    O0 -->|ready-for-agent| Q["Queue: P0, P1, P2, oldest first"]
    O0 -->|too vague| C["Comment asks a question,<br/>needs-triage stays"]
    Q --> O1["/orchestrate: at most 2 subagents,<br/>one worktree and one issue each"]
    Q -.-> CB["Codex Builder, weekly repairs or manual expansion"]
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
| Codex Builder | After corroborated recovery failure, Wednesday 10:00 Brasília for backlog, or manual | Opens one draft for a [bounded repair](triage-labels.md#maintenance-and-expansion-1536). Manual expansion remains separate. | Merge or deploy |
| `@claude` in an issue | Write `@claude` in an issue or comment | Pushes a `claude/` branch and posts a link; you open the PR | Open the PR |
| Sentinel | Daily 05:51 Brasília (08:51 UTC), last provider confirmation in #1079 | Checks source changes and coverage. At most one issue or new comment. | Write code or change schedules |
| Health and recovery | After ingest plus fallbacks | Detects warehouse errors and retries flagged slices, including distribution notices | Change interpretation rules |
| Daily maintenance | 10:15 and 17:15 Brasília, manual preview | Reconciles unattended reports after retries, explains repair eligibility | Call a model or modify production data |

To check Sentinel, open the existing task in [Claude scheduled tasks](https://claude.ai/code/routines).
Match its ID to the [registry](../planning/AGENTS.md), attached repository and default branch.
Its prompt reads `.claude/agents/sentinel.md`. Inspect History for the last completed
session and its A/B/C results. Resume the existing switch only if paused. Keep a single
schedule. Check D is an offline replay for service notices. It does not poll new services.

Risky paths for the Codex review: `src/store/`, `src/fetchers/`, `src/pipeline/`,
`src/parsers/validation.py`, `serve/`, `supabase/functions/`,
`scripts/verify_pipeline.py`, `.github/`, `.claude/`, `AGENTS.md`, `CLAUDE.md`. The
list is the `paths:` filter of `.github/workflows/codex_review.yml`.

Gate files (you merge by hand): `.github/`, `.claude/`, `CLAUDE.md`, `AGENTS.md`,
`docs/planning/AGENTS.md`, `scripts/verify_pipeline.py`. The list is
`scripts/gate_files.py`.

## Recovery and verification

- Watchdog can run schema bootstrap. It does not rebuild analytical views or deploy.
  A flagged distribution retry runs after the document register and diff jobs, before RJ.
  It uses the current seven delivery days, 300 documents and 20 minutes to take new work.
  A failed schema or register refresh stops that retry. Older link repairs stay with
  the regular loader. Any remaining work keeps the retry red.
- At 10:15 and 17:15, `maintenance.yml` compares the most recent scheduled daily,
  health and watchdog results. The second pass covers long recoveries. It may
  comment once per failed recovery or close an unattended bot report from a prior
  cycle after a later all-green cycle. Human work and uncertain evidence are left
  alone. A manual run only previews actions. Disable this workflow to stop both passes.
- On Mondays the scheduled DB Health fallback reports revision order and identity
  as aggregate counts for the 25,000 highest stored pair IDs. Warnings are diagnostic.
  Reproduce with `scripts/health_diagnostics/20_revision_pair_audit.sql` in a read-only
  transaction. The sample does not establish historical link availability.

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
