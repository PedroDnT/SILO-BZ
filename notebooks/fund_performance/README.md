# Fund performance: SPIVA-style scorecard and factor alpha

Three notebooks that ask whether Brazilian active funds beat their benchmarks
and whether any of them show skill beyond known risk factors. Read
[`METHODOLOGY.md`](METHODOLOGY.md) first: it explains each choice and each
bias (survivorship, look-ahead, benchmark, fees, incubation, clones, multiple
testing).

| # | Notebook | The question |
| --- | --- | --- |
| 1 | [`01_build_fund_panel`](01_build_fund_panel.ipynb) | What did every open-ended CVM fund return each month since 2005, dead funds included, with its class as it was then? |
| 2 | [`02_spiva_scorecard`](02_spiva_scorecard.ipynb) | What share of active funds failed to beat its benchmark over 1 to 15 years? Do winners persist? |
| 3 | [`03_factor_alpha`](03_factor_alpha.ipynb) | After market, size, value, momentum, illiquidity, rate and FX factors, is there alpha, and is it more than luck? |

`fundlib.py` (now `src/fund_performance/fundlib.py`; the file here re-exports it, so the monthly job and the notebooks share one method) holds the shared code in plain pandas and numpy (the Newey-West
estimator, the SPIVA counts, the Fama-French 2010 bootstrap, the false
discovery split). `tests/test_fund_performance.py` tests it offline.

## Run it

```bash
# from the repository root
python -m venv .venv && source .venv/bin/activate
pip install -e sdk/                       # B3 index levels come from the SILO public API
pip install -r notebooks/requirements.txt
cd notebooks/fund_performance && jupyter lab
```

Run the notebooks in order. Notebook 01 downloads about 1.5 GB the first time
(CVM daily reports since 2005) and takes 30 to 90 minutes; each month is
cached, so later runs take minutes. The default history begins in 2005.
It needs a Pro `SILO_TOKEN` for the long index series through REST v2.
Set it privately [before launching Jupyter](../README.md#running-them).
The other inputs are public. Shorter runs must also fit the gateway window,
including the two months before the requested start.

Settings are environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `FUNDPERF_DATA` | `~/.cache/silo-fundperf` | cache folder (raw downloads, month-end files, the three parquet outputs) |
| `FUNDPERF_START` | `2005-01` | first month |
| `FUNDPERF_END` | two months before today | last month (CVM's newest month is incomplete) |
| `FUNDPERF_MIN_PL` | `10000000` | entry floor for net assets, BRL at end-month prices |
| `FUNDPERF_MIN_HOLDERS` | `20` | entry floor for quotaholders |
| `FUNDPERF_MIN_AGE` | `12` | months of history before a fund can enter |
| `FUNDPERF_MIN_OBS` | `36` | months a fund needs in notebook 03 |
| `FUNDPERF_SIMS` | `1000` | bootstrap simulations in notebook 03 |

For a quick test, set `FUNDPERF_START=2020-07 FUNDPERF_END=2024-12
FUNDPERF_MIN_OBS=24 FUNDPERF_SIMS=100`: all three notebooks then run in about
ten minutes, with 1- and 3-year horizons only.

## Sources

CVM open data (daily reports, registry history and the CVM 175 registry), BCB
SGS (CDI, PTAX, IPCA), B3 index levels through the SILO API, Tesouro
Transparente (Tesouro Direto prices, ODbL) and NEFIN-USP's risk factors.
NEFIN asks to be cited in published work: *NEFIN (2026). Risk Factors.
https://nefin.com.br/data/risk-factors/*. No ANBIMA data is used.

Outputs are committed stripped, like the other notebooks in this folder's
parent.
