# Notebooks

Notebooks 00–09 use [REST v2](https://octo-98895abd.mintlify.site/api-docs/v2/endpoints)
through the [Python SDK](../sdk/README.md). Begin with 00 and 01 without a
key. The other eight examples use an ordinary signed-in or Pro session for
their data volumes. Notebook 06 calls the session-only class statistics POST.

Notebook 10 reads the Research Build matrix when `DUSTIN_BR_CSV` is set.
Notebook 11 is owner-only. It reads private tables using `POSTGRES_URL`.
Keep that connection and its results private.

Start at `00_start_here`.

| # | Notebook | The question |
| --- | --- | --- |
| 0 | [`00_start_here`](00_start_here.ipynb) | Is the API fresh enough to answer a question about last month, what am I allowed to ask for, and how does it tell me when I have asked for too much? |
| 1 | [`01_market_tape`](01_market_tape.ipynb) | How do I collect a complete price history across pages and check for missing sessions? |
| 2 | [`02_fund_nav_flows`](02_fund_nav_flows.ipynb) | Did this fund's investors put money in or take it out — and did the quota keep up? |
| 3 | [`03_fund_holdings`](03_fund_holdings.ipynb) | Which funds held POMO4 shares and which held debt from the issuer of PETR4? |
| 4 | [`04_fidc_credit`](04_fidc_credit.ipynb) | How delinquent and how concentrated is this receivables fund's book? |
| 5 | [`05_listed_companies`](05_listed_companies.ipynb) | What did Petrobras earn last quarter, without double-counting it? |
| 6 | [`06_anbima_classes`](06_anbima_classes.ipynb) | Where did the industry's money go this year, by ANBIMA class? |
| 7 | [`07_derivatives`](07_derivatives.ipynb) | What does the front-expiry PETR4 option chain look like, and which contracts were exercised? |
| 8 | [`08_short_interest`](08_short_interest.ipynb) | Who is short, how expensive is the borrow, who is lending — and who was buying? |
| 9 | [`09_dustin_br_rates`](09_dustin_br_rates.ipynb) | Which public data can support a model of where the Brazilian rate curve goes over the next month, and how is it assembled so that no row ever uses information that was not yet public on its date? |
| 10 | [`10_dustin_br_model`](10_dustin_br_model.ipynb) | Can that data call the curve's next month better than knowing the base rates? |
| 11 | [`11_debentures_internal`](11_debentures_internal.ipynb) | Internal only: what does ANBIMA say about a debenture, CRI or CRA (indexer, spread, schedule, indicative rate), and which CVM offering issued it? |

The folder [`fund_performance/`](fund_performance/README.md) holds three more
notebooks that do not use the API for fund data: they read CVM's public files
directly, back to 2005, and ask whether Brazilian active funds beat their
benchmarks (a SPIVA-style scorecard) and whether any show alpha beyond known
risk factors. Start with its `METHODOLOGY.md`.

## Running them

```bash
# from the repository root
python -m venv .venv && source .venv/bin/activate
pip install -e sdk/                      # the SDK is NOT on PyPI
pip install -r notebooks/requirements.txt
jupyter lab notebooks/
```

For notebooks 02–09, [sign in](https://silo-wev.vercel.app/signin) and set
`SILO_TOKEN` to your user access token in the environment **before** you start
Jupyter. Never paste credentials into a cell. For Bash, use a hidden prompt.

```bash
read -rs -p "SILO user access token " SILO_TOKEN && export SILO_TOKEN
jupyter lab notebooks/
unset SILO_TOKEN
```

Check `meta.tier` and the live catalog before expanding a window. A signed-in
user can make 30 requests per minute and a page can hold 100 rows. Running
several examples together may return 429. Wait for the rate window to reset
before repeating the affected cell. A 401 means you need a current session.

## Verify a notebook

Run the notebook against the installed SDK and the intended tier, then clear
outputs and execution counts before committing. Keep private notebooks out
of a public test run.

```bash
jupyter nbconvert --execute --inplace notebooks/00_start_here.ipynb
jupyter nbconvert --clear-output --inplace notebooks/00_start_here.ipynb
```

Read [the response guide](https://octo-98895abd.mintlify.site/api-docs/v2/responses).
Use `coverage` for freshness and preserve nulls, missing dates, units and
reporting boundaries. A sample page cannot support a market-wide conclusion.
Require a complete result before computing totals or ranking the full series.
