# Reconciliation suite

`tests/reconciliation/` runs read-only checks on the live warehouse over the last 90 days.
It is not `scripts/verify_pipeline.py`, which stays the pipeline quality gate.
Without a backend the live checks skip, so CI runs only the offline harness tests.

## Pipelines and references

| Pipeline | Tables | (a) join: rows matched against | (d) calendar, newest sessions not yet due |
|---|---|---|---|
| `cvm_history` | `cvm_fi_diario` only | latest substantially complete `cvm_fi_perfil` month (a separate file) | 3 |
| `b3_cotahist` | `b3_cotahist` | each IBOV portfolio (member, date) has a cash quote | 0 |
| `b3_trade_consolidated` | `b3_trade_consolidated` | active `fixed_income_br` ETFs, each seen at least once. Not COTAHIST: it lacks this segment (migration 57) | 0 |
| `otc_prices` | `fact_credit_market`, latest complete capture per date | each capture's source rows (rows not dropped) | 2 |
| `fund_cotistas` | `cvm_fi_diario`, `cvm_fi_perfil`, `cvm_fii_mensal`, `cvm_fiagro_mensal` | perfil filers with a `nr_cotst` in the same month | 3 (FI daily counts) |

(b) counts duplicate natural keys inside the window. (c) checks values and dates.
A calendar day with fewer than half the median rows is a gap.

Weak references, so read them with care:

- `otc_prices` (a) compares a capture with itself. It cannot see rows B3 never sent.
  ANBIMA is not used: on 2026-12-01, 1,193 of 1,745 traded codes (68%) were in `anbima_debenture`.
- `fund_cotistas` (a) checks that a count exists, not that it agrees. For 2026-10-31,
  22,952 of 24,575 perfil totals matched exactly and 23,680 were within 1%.
- FIDC is not covered: `cvm_fidc_mensal.nr_cotst` is NULL by design (holder counts are per tranche).

## Choices waiting for the owner

- Join threshold: `JOIN_THRESHOLD = 0.99`.
- FI quota: rows with quota <= 0 and PL > 0 may be up to 0.01% (35 of 1,484,643 on
  2026-12-01). The 2026-10 source file has 14 such rows, and so does the table.
  Negative quotas with negative PL pass: CVM files them.
- COTAHIST exemption: fractional rows (`codbdi` 96, market 020) with open, high, low and
  close all 0 and average > 0. One was compared with its source file and matched.
- A "year-like" holder count equals the row's year (+-1) and is over 10x the filer's median.
- Period convention as stored: FII and FIAgro on day 1, perfil on the last day.
- `HOLIDAYS` ends 2026-12-31. After that the calendar checks fail until it is extended.

## Run it

```bash
SILO_RECON_DATABASE_URL=... .venv/bin/python -m pytest tests/reconciliation -q
```

The role must not be able to write; the suite refuses one that can.
`SILO_RECON_ALLOW_WRITE_ROLE=1` overrides this for a manual run (the session stays read-only);
the nightly script removes that variable.

Without a database URL: print the SQL with `python -m tests.reconciliation.checks [pipeline]`,
run it with the Supabase MCP `execute_sql`, save the rows as a JSON list, and set
`SILO_RECON_SNAPSHOT=<file>`.

## First run, 2026-12-01 (UTC-3)

30 live checks: 28 passed, 2 failed. The rows came from `execute_sql` running condensed,
hand-written equivalents of the SQL in `checks.py`, replayed through `SILO_RECON_SNAPSHOT`.
Of the 30 queries in `checks.py`, 7 also ran verbatim with the same results (FIAgro year-like,
OTC calendar, OTC capture rows, the IBOV, ETF and cotistas joins, period convention).
One combined call with the heavier queries timed out in the MCP.

| Pipeline | Result | Join rate |
|---|---|---|
| `cvm_history` | green | 24,462 / 24,575 = 99.54% |
| `b3_cotahist` | red: 1 bad price | 3,724 / 3,724 |
| `b3_trade_consolidated` | green | 46 / 46 |
| `otc_prices` | red: 21 of 58 sessions missing, 2026-10-27..2026-11-26 | 0 of 5,457,194 rows dropped |
| `fund_cotistas` | green | 99.54% |

## Known blockers

- **COTAHIST bad row** (`FR0T5L`, 2026-10-22). Cause: B3's daily file has one 246-character
  line, and the parser accepted it. The parser fix is on `claude/cotahist-record-length`.
  Offline replay of the source file: 14,542 rows with 1 bad before, 14,541 with 0 after.
  An upsert never deletes, so the stored row needs an owner-approved delete after the merge.
- **OTC gap**: issue #1116 (`P3-parked`, owner decision). No `b3 / credit_consolidated`
  run was logged after 2026-10-27, as that issue records. The capture runs only when the
  repo variable `B3_CREDIT_ENABLED` is `1`; its current value was not read.

## Nightly job

`scripts/reconcile_nightly.sh` runs the suite. Only when it is red, it runs `claude -p`
with `scripts/reconcile/agent-settings.json`. The script, not the agent, writes the
summary to `~/Library/Logs/silo-reconcile/` and, if `RECON_ISSUE` is set, comments it there.
There was no SILO launchd job before this one.

Limits:

- The allow rules are not a security boundary. The agent can edit a test and run it with
  pytest, so it can run any code as your user, including with your `gh` login.
- The database boundary is the read-only role. The agent does not get its URL, so it
  cannot rerun the live checks; the next night does.
- The `claude -p` flags, the `gh` calls under launchd and the agent path have not run yet.
- The agent cannot claim an issue (`gh api` is denied). Its draft PR is the claim.

Setup (owner):

1. Create a read-only role in Supabase. Untested sketch: `CREATE ROLE silo_recon LOGIN`,
   `GRANT SELECT` on the tables above plus `cvm_etf_registry`, `b3_index_portfolio` and
   `b3_credit_capture`. Some have row level security, so the role also needs a SELECT
   policy on each (or `BYPASSRLS`); without one a table reads as empty and its check fails.
2. `git clone https://github.com/PedroDnT/SILO-BZ.git ~/Dev/SILO-BZ-recon`, then create its `.venv`
   and install `requirements-dev.txt`.
3. Put `SILO_RECON_DATABASE_URL=...` (and optionally `RECON_ISSUE=<number>`) in
   `~/.config/silo-recon/env`, mode 600.
4. `cp scripts/reconcile/com.pedro.silo-reconcile.plist ~/Library/LaunchAgents/ && launchctl load ~/Library/LaunchAgents/com.pedro.silo-reconcile.plist`
