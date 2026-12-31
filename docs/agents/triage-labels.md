# Labels

The repo keeps **16 labels** (owner decision, 2026-10-13; the four priority labels
returned the same day). Do not create a label outside this set. Before that date
there were 39, from six sources, and only five had a written meaning.

## Issue labels (11)

Each open issue has **exactly one status** label. A `ready-for-agent` issue also has
**one priority** label. The type labels are optional.

| Label             | Kind   | Meaning                                                        | Does it start work?                                    |
| ----------------- | ------ | -------------------------------------------------------------- | ------------------------------------------------------ |
| `needs-triage`    | status | New. The owner has not decided yet. `conventions.yml` adds it. | No                                                     |
| `ready-for-agent` | status | Fully specified. An agent may take it.                         | No. An agent takes it only when one is started (below) |
| `ready-for-human` | status | The owner must do it, or decide something first.               | No                                                     |
| `wontfix`         | status | Will not be done. Close the issue.                             | No                                                     |
| `bug`             | type   | Something is wrong, including wrong data.                      | No                                                     |
| `tech-debt`       | type   | A cleanup with no new feature.                                 | No                                                     |
| `epic`            | type   | A parent issue that lists child tickets (a map).               | No                                                     |
| `P0-critical`     | priority | Do first: data loss, a broken pipeline or a blocked agent.   | No                                                     |
| `P1-next`         | priority | Do next.                                                     | No                                                     |
| `P2-later`        | priority | Do after P1.                                                 | No                                                     |
| `P3-parked`       | priority | Not planned now. Agents skip it; revisit or close.           | No                                                     |

**Order of work.** An agent takes `ready-for-agent` issues by priority: `P0-critical`,
then `P1-next`, then `P2-later`, then issues with no priority. Within one priority it
takes the oldest first. It never takes `P3-parked`. Step 0 of `/orchestrate` sets
the status, priority and type of new issues (owner decision, 2026-11-28, #1213; the
rules are in that skill). The owner can change any label it sets, and only the
owner sets `wontfix` or `P3-parked`.

A question for the reporter goes in a comment, and the issue keeps `needs-triage`.
A child ticket links to its `epic` with `Part of #<n>`. The tech-debt phase is the
`[A]`..`[D]` title prefix and a `Phase:` line in the body, not a label. Close a
duplicate or an invalid issue with GitHub's close reason ("duplicate", "not planned").

## Origin labels (5), applied by machines

| Label                                                                  | Applied by                                                           |
| ---------------------------------------------------------------------- | -------------------------------------------------------------------- |
| `dependencies`                                                         | Dependabot (`.github/dependabot.yml` sets it on every update)        |
| `agent:orchestrator`, `agent:builder`, `agent:scout`, `agent:sentinel` | the agent that opened the PR, or the issue for the Sentinel (provenance, `docs/planning/AGENTS.md`) |

## What starts work

No label starts work. A label only marks an issue. Work starts in these ways:

1. The owner runs `/orchestrate` in a Claude Code session. It takes the open
   `ready-for-agent` issues and opens one PR per issue.
2. Codex Builder handles verified incidents on failure and one backlog item on Wednesday at
   10:00 Brasília (13:00 UTC) if `CODEX_BUILDER_ENABLED=true`. The legacy
   scheduled Builder stays paused. Manual expansion is a separate choice.
3. A user with write access writes `@claude` in an issue, a comment or a review.
   `conventions.yml` starts an agent that pushes a `claude/` branch and posts a link.
   The owner opens the PR. This route works on any issue, whatever its label.
4. A human with current repository write access mentions `@codex` in a new issue
   or issue comment. `codex.yml` posts a read-only response using the issue and
   its comments. Ordinary replies and bot comments do not invoke it. This local
   extension leaves native Codex PR mentions to the native integration.

Codex uses the existing `OPENAI_API_KEY` Actions secret and API billing. Model
execution has read-only GitHub permissions and no GitHub write credentials; a
separate publishing job posts responses or validates a Builder patch and opens
one draft PR.

### Maintenance and expansion (#1536)

#### After an unsuccessful recovery (#1543)

With `CODEX_BUILDER_ENABLED=true`, the last of the two failing post-ingest
checks (Watchdog and DB Health) starts triage immediately. The scheduled
maintenance runs provide another chance when logs were not ready. The weekly
slot is for the ordinary backlog. An alert, a label or a comment alone cannot
authorize code. The daily report owns the claim, the health report corroborates
it. Both remain open. A new successful run or a competing claim stops publication.

The first automatic route covers the registered FRE reader's repeated
stored-document gaps. It requires matching failed steps, counts and diagnostic
samples from the same daily cycle. An isolated model gets only the registered
reader, member names, counts and run IDs. Infrastructure, transient source,
mixed and unknown failures stay out of the model queue. Inspect the prepare
summary for the reason. An inconclusive attempt does not repeat on the same
alert. Public error summaries stay short. No deletion, index-based dismissal,
production action or automatic merge follows from a classification.

For an already discussed pair, only the repository owner can post exactly
`/builder-retry` on the daily issue to request its first evidence-checked
investigation. The command cannot override existing assignments, a prior claim,
other active PRs, the global switch, stale evidence or the one-draft limit.
An unclaimed owner request can continue after delayed checks on the same daily
cycle, provided the command remains unedited and the only later activity is
an automated health reminder. Diagnosis can ignore a manual run of the daily
workflow only after both its CVM probe and daily collection step explicitly
show skipped. Newer health and Watchdog runs still take precedence. This
exception never applies to closure.

#### Ordinary queue

An operator can run
`python -m scripts.agent_queue --repair --summary` from the repository to see
issue numbers and reasons. Order is P0 then P1, oldest first.

A repair needs `ready-for-agent`, `bug`, one P0 or P1 label and a trusted
issue author. Name one to three existing Python files below `src/parsers/`,
`src/fetchers/` or `src/pipeline/` and include a nonempty `## Done` or
`## Acceptance criteria` section. Avoid listing unrelated paths. Keep broad
changes to rules, contracts, schema, storage and credentials out of this queue.
A repair must add a regression test and a changelog fragment. Before publishing,
the unprivileged job tests the same cases on clean checkouts of the original
and patched code. At least one must fail on the original and all must pass on
the repair. Empty, skipped and uncollected regressions are insufficient. If a repair
finds no confirmed fix, provide new evidence in a maintainer comment to retry.

Actions → **Codex issue responder and Builder** → **Run workflow** previews
repairs by default. Choose `scope=expansion` to preview the legacy dataset/API
queue (`--builder`). Only an explicit `dry_run=false` claims work manually.
The schedule cannot select expansion. Unset `CODEX_BUILDER_ENABLED` to
pause the scheduled model. Disable the workflow to stop manual runs too.

Builder and `/orchestrate` use `scripts/agent_queue.py`. GitHub claims remain
cooperative across providers; Codex serializes its own workflow runs and rechecks
the latest claim before publishing. A competing claim blocks publication. An
existing Builder PR blocks new Builder work until reviewed or repaired; the
three-open-agent-PR budget still applies. Tickets: #1077 (responder), #1078
(queue), #1079 (live validation and activation).

```mermaid
flowchart TD
    A["New issue (owner, Sentinel, or a failing workflow)"] --> B["conventions.yml adds needs-triage (no AI)"]
    B --> C{"/orchestrate step 0 or the owner: one status label"}
    C -->|ready-for-human| E["Owner does it or decides"]
    C -->|wontfix| F["Close"]
    C -->|ready-for-agent| G["Eligible only; nothing runs"]
    G --> S1["1. Owner runs /orchestrate"]
    G --> S2["2. Weekly repairs, manual expansion"]
    A2["@claude in an issue or comment"] --> S3["3. conventions.yml agent job"]
    A3["Trusted human @codex issue mention"] --> S4["4. Read-only issue response"]
    S1 --> P1["One PR per issue"]
    S2 -.-> P2["Draft PR; owner marks it ready"]
    S3 --> P3["claude/ branch + link; owner opens the PR"]
    P1 --> CI["CI, plus a Codex review on risky paths (codex_review.yml)"]
    P2 -.-> CI
    P3 --> CI
    CI --> M{"Gate file touched?"}
    M -->|no| AM["Auto-merge when green"]
    M -->|yes| YOU["Owner merges"]
    AM --> DB["Next 03:00 daily run (06:00 UTC) applies it"]
    YOU --> DB
```

A merge changes nothing in the database or on the site. The analytical SQL and the
dashboard go live on the next daily run.

## For skills

The vendored skills (mattpocock/skills) speak of five triage roles. Map them as
follows: `needs-triage`, `ready-for-agent`, `ready-for-human` and `wontfix` are the
labels of the same name. The `needs-info` role has no label: ask in a comment and
keep `needs-triage`.

The workflow calls the shared workflows in `PedroDnT/agent-triage-conventions` at tag
`v1`. The `@claude` agent needs the Claude GitHub app on this repo and the
`CLAUDE_CODE_OAUTH_TOKEN` repo secret.

GitHub rejects a label that does not exist. Check the list with
`gh api repos/PedroDnT/SILO-BZ/labels`.
