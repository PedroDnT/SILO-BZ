# docs/

## Common tasks

| I need to… | Start with |
| --- | --- |
| Follow a record from ingestion to a reader | [Data flow](architecture/DATA_FLOW.md) and [inventory](reference/DATA_INVENTORY.md) |
| Check a dataset before estimating a signal | [Research examples](reference/research/README.md) and the [FIDC data guide](reference/research/FIDC_RESEARCH.md) |
| Switch a client to v2 | [REST and MCP migration](reference/V2_CUTOVER.md), [session-only reads](../api-docs/v2/signed-reads.mdx) and the [dashboard](https://silo-wev.vercel.app/api-directory) |
| Understand a serving contract | [API reference](reference/API.md) and [modeling guide](reference/DATA_MODELING.md) |
| Check a decision or find open work | [Decisions](architecture/DECISIONS.md) and [planning index](planning/README.md) |

## Where a document belongs

Five places, one question each. A doc that answers a different question than the
folder it is in is in the wrong folder.

| Where                                                              | Answers                      | Holds                                                                                           |
| ------------------------------------------------------------------ | ---------------------------- | ----------------------------------------------------------------------------------------------- |
| root `AGENTS.md`, `CLAUDE.md`, `CONTEXT.md`, `docs/agents/`, `docs/adr/` | How do I work here?          | Rules, vocabulary, per-dataset notes, decisions; on-demand [system shape](agents/system-shape.md), [Cursor setup](agents/cursor-cloud.md), [consumer details](agents/consumers.md), [Codex board](agents/codex-coordination.md) and [agents manual](agents/agents-manual.md) |
| [`architecture/`](architecture/)                                   | How does it work?            | `SYSTEM.md`, `DATA_FLOW.md`, `OPERATIONS.md`, `DECISIONS.md`                                    |
| [`reference/`](reference/)                                         | What is true about the data? | `API.md`, `DATABASE_MAINTENANCE.md`, `RECONCILIATION.md`, `DATA_INVENTORY.md`, `DATA_MODELING.md`, `CIA_DATA_MAP.md`, `research/` (measured findings), `portfolio/` (the portfolio-diagnosis engine: statement template, BTG PDF reader and runner, engine output schema), `security/` (role and RLS SQL) |
| [`planning/`](planning/)                                           | What is open?                | Live work only: `OPEN_ITEMS.md`, the roadmap docs, `CHANGELOG.md`                               |
| [`archive/`](archive/)                                             | What did we decide, and why? | Finished research, plans and ledgers a live doc or issue cites; changelog rows rolled out of `planning/CHANGELOG.md`              |

Two rules keep it this way:

- **A dated snapshot is not a file.** Status runs, reviews and field tests go in
  the PR or the issue, and in git history after that. Do not add them to `planning/`.
- **Published product docs are elsewhere.** The docs site is Mintlify,
  built from `docs.json` and `api-docs/` (`api-docs/v2/` for v2),
  `skill.md` and `sdk/` are what API callers read. They are not agent or planning docs.
