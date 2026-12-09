# Methodology: do Brazilian active funds beat their benchmarks, and is it skill?

This note explains the method behind the three notebooks in this folder, and
the traps that make most fund studies wrong. Each section says what the trap
is, why it biases the answer and in which direction, and what the notebooks do
about it. Where the notebooks cannot fix a problem, the note says so.

The notebooks:

| Notebook | Question |
| --- | --- |
| `01_build_fund_panel` | Build a survivorship-free, point-in-time monthly panel of every open-ended CVM fund since 2005. |
| `02_spiva_scorecard` | What share of active funds fails to beat its benchmark, by category and horizon? Do winners persist? |
| `03_factor_alpha` | After known risk factors, is there alpha? Is the right tail more than luck? |

## 1. Two different questions

A SPIVA scorecard and a factor regression answer different questions. Keep
them apart.

* **SPIVA (notebook 02)** asks an investor's question: *if I had picked an
  active fund in this category at the start, how likely was I to beat the
  cheap alternative?* It does not care why a fund won. A small-cap fund that
  beat the Ibovespa in a small-cap rally counts as a win.
* **Factor attribution (notebook 03)** asks a manager-skill question: *did the
  fund earn more than its exposures to known, cheaply available return sources
  (market, size, value, momentum, illiquidity, duration, FX) would give?* The
  same small-cap fund may show zero alpha here.

A fund can win the first and lose the second, and the reverse. Both answers
are useful; they are not the same answer.

## 2. Data and identity

**Source.** CVM's daily fund report (`inf_diario`, from 2000) gives the quota
(`VL_QUOTA`), net assets, flows and number of quotaholders for each fund each
day. CVM's registry history (`cad_fi_hist.zip`) gives every change of each
fund's class, situation, declared benchmark, manager, fees, exclusivity and
open/closed status, with validity dates. SILO holds `inf_diario` only from
2019, so notebook 01 reads CVM's files directly. B3 index levels come from the
SILO public API, and the rate and FX series from BCB's SGS.

**What a quota return includes.** Fees accrue daily into the quota, so a quota
return is **net of management and performance fees**. Income tax for
non-equity funds (*come-cotas*) is charged by cancelling quotas, not by
lowering the quota price, so quota returns are **gross of tax**. Entry and exit
loads are not in the quota (they are rare in Brazil). Method 1 also excludes
separate cash payments such as amortizations. Rankings based on this series
compare changes in quota value. A reinvested total return needs verified
payments per quota and their effective dates. The CDI and the B3 indices
are also gross of tax, so the comparison is consistent.

**The unit of analysis is a strategy, not a CNPJ.** Three things make one
portfolio appear as several funds:

1. **CVM 175 subclasses.** Since the 2023 rules, one class (one CNPJ) can have
   several subclasses with different fees or investors. Notebook 01 pools them
   into the class, asset-weighting their returns.
2. **Feeder funds (FIC) of one master.** Before CVM 175 the usual structure was
   one master fund (FI) held by several feeders (FIC), each a separate CNPJ
   with its own fee. Counting each feeder as a fund multiplies one strategy.
   Notebook 01 joins funds of the same manager and category whose monthly
   returns in excess of the category benchmark correlate at 0.99 or more over
   24 months or more, and pools them. Excess returns matter: the raw returns
   of two unrelated DI funds both follow CDI and correlate near 1.
3. **The master itself.** Its holders are the feeders, so it usually has very
   few quotaholders. The holders filter (20 by default) removes it. Its return
   is also gross of the feeders' fees, so keeping it would flatter the
   industry.

SPIVA does the same in the US: it averages share classes within a fund, or
keeps only the largest. Pooling by asset weight has one advantage over "keep
the largest": choosing the largest class by its later size selects on an
outcome, which is a small look-ahead.

## 3. Survivorship bias

**The trap.** A database of today's funds holds only the funds that survived.
Funds are closed or merged mostly because they did badly and lost assets. A
study of survivors therefore overstates average performance and understates
the share of losers. In US data the bias in average return is often put at
0.5 to 1.5 percentage points a year; it grows with the horizon.

**What the notebooks do.**

* CVM's files keep every fund that ever filed, including cancelled ones. The
  panel holds all of them.
* The **opportunity set** of a horizon is every eligible fund alive at the
  start. A fund that dies before the end **counts as an underperformer**. This
  is S&P's rule ("we assume funds that were merged or liquidated ... underperformed
  their benchmark"). It is conservative: a few funds close for reasons other
  than performance, for example a merger after an acquisition.
* The table shows **survivorship** by category and horizon, so the reader can
  see how much of the result comes from dead funds.
* Entry filters work in one direction only: once a fund enters the universe it
  stays until it dies. If a fund left the universe when it shrank below a size
  floor, losers would leave before they died and survivorship bias would come
  back through the side door.

**What a "death" is in this data.** A fund is alive at a date if it filed a
quota in that month or later. A fund that stops filing for a few months and
comes back is not dead; its missing months are reported
(`funds_with_missing_months`) and its compounded return skips them.

## 4. Look-ahead bias

**The trap.** Using information at a date that nobody had at that date. In
fund studies it comes in four forms.

1. **Classification look-ahead.** Using today's class or benchmark for a past
   month. Funds change class; a fund that drifted from equity to multimarket
   after a bad run would be judged as multimarket over its whole life.
   *Fix:* the class, benchmark, manager, fees and status are read from the
   registry history **as valid at each month-end** (`pit_lookup`). The
   opportunity set uses the class **at the start of the horizon**.
   *Residual:* the legacy history stops when a fund moved to the CVM 175
   registry. The notebook carries the last legacy value forward, and uses
   today's registry snapshot only for classes created after CVM 175. It prints
   the share of snapshot rows per year; recent years depend more on it.
   Registry dates are effective dates; a change filed late and backdated is a
   small look-ahead the data cannot remove.
2. **Data revision look-ahead.** CVM republishes past months when funds correct
   their reports, and the files hold only the newest version. A quota error that
   was visible in real time and fixed later is invisible in the file. For a
   performance study this matters little: the corrected quota is the true quota
   investors received. It matters a lot for a *trading* or *selection* study
   that claims it could have acted at the time. SILO keeps restatement diffs
   (`fund_restatements`) from the date it started ingesting, which is the only
   point-in-time evidence available; it does not reach back to 2005.
3. **Universe look-ahead.** Selecting funds by a property known only later
   ("funds with 10 years of history", "funds that are large today"). Requiring
   a full history in the sample is the most common hidden survivorship filter.
   *Fix:* every filter is applied with data available at the month it is
   checked, and entry is one-way (section 3).
4. **Factor look-ahead.** Factor portfolios formed with accounting data before
   it was public. NEFIN builds its factors with lagged accounting data. The rate
   factors built here pick the Tesouro title at month-end t with data known at
   t and hold it to t+1. Share counts in SILO (filed since 2010 for FRE, 2020
   for ITR) are the newest version only; if you build your own size or value
   factor from them, lag them by the filing delay, at least 3 months for
   quarterly data.

## 5. Benchmark choice

**The trap.** A benchmark that is too easy or too hard decides the answer
before the data does. A fixed income fund that holds long inflation-linked
bonds will beat CDI when real rates fall and lose when they rise; neither is
skill.

**What the notebooks do, and why without ANBIMA.** The usual Brazilian
benchmarks for fixed income (IMA-B, IRF-M, IMA-S) and the finer fund
classification (ANBIMA's levels 2 and 3) are ANBIMA products. ANBIMA data
cannot be used in these studies (owner's decision, 2026-10-31: the terms forbid
automated collection and the permission was withdrawn). So:

| Category (CVM class) | Category benchmark | Why |
| --- | --- | --- |
| Ações | Ibovespa (total return) | The index retail equity funds are sold against; BOVA11 makes it investable since 2008. |
| Multimercado | CDI | The hurdle most multimarket funds use for their own performance fee. |
| Renda Fixa CDI (declared CDI or Selic; before ICVM 555 also Referenciado and Curto Prazo) | CDI | DI and credit funds; their own stated benchmark. |
| Renda Fixa outros (inflation-linked, fixed-rate, unstated) | CDI | Cash alternative; a duration bet, not skill, decides most of the result. See the limit below. |
| Cambial | PTAX change | Simplification: FX funds also earn the onshore dollar rate (cupom cambial), which PTAX does not. |

Notebook 02 also runs the scorecard against each fund's **declared**
benchmark (`RENTAB_FUNDO` in the registry) where we hold the series: CDI,
Ibovespa, IBrX, IBrX-50, USD and IPCA. Funds that declare an ANBIMA index keep
the category benchmark. Funds that declare plain IPCA usually promise IPCA
**plus a spread** that the field does not hold, so plain IPCA is a low bar.

**Known limits.** CVM's classes are coarse: small-cap and dividend equity
funds sit with large-cap funds against the Ibovespa, and a long-duration fixed
income fund sits with short ones against CDI. Notebook 03's factor model is the
answer to this: it gives each fund its own benchmark, built from its measured
exposures. A finer category split without ANBIMA is possible from CVM's
portfolio holdings (CDA): classify each fund by what it holds (share of small
caps, duration, credit). That is the next step if the coarse categories turn
out to drive the result.

**Can the investor buy the benchmark?** SPIVA's logic is "active vs a cheap
passive alternative". Before BOVA11 (2008) there was no cheap Ibovespa product
for a retail investor, and index funds charged fees. For CDI, a DI fund or
Tesouro Selic is the alternative, and those carry their own fees. So the
benchmark is a slightly better deal than any real passive product. Running the
scorecard **gross of the management fee** (notebook 02, section 4) shows how
much of the gap is cost.

## 6. Fees: net vs gross

* SPIVA reports **net of fees**: the investor's experience.
* For skill, look at **gross**: a manager can have skill that the fee consumes.
  The notebooks add back the management fee as 1/12 of the annual rate each
  month (S&P's method in its institutional scorecard). The **performance fee
  cannot be added back**: its amount depends on the return path, and the
  registry holds only the rate. "Gross" here is therefore still net of
  performance fees, and the true gross alpha is higher.
* Feeder funds sometimes file a "maximum fee" that includes the master's fee.
  The added-back fee is then an estimate.
* The registry fee field is free-form at the source: some funds file a minimum
  amount in BRL or a value in basis points (values such as 2,000 or 12,000 in
  a field read as percent a year). Rates above 10% a year (management) and 50%
  (performance) are set to missing and counted, never rescaled by a guess.
  In a 2021-2024 test run, the uncleaned field moved the gross equal-weighted
  equity alpha by about 5 percentage points a year.

Berk and Green (2004) give the economic reading: if skilled managers raise fees
or attract assets until net alpha is zero, then zero **net** alpha is the
equilibrium and is compatible with real skill. A positive **gross** alpha with
zero **net** alpha means skill exists and the manager keeps it.

## 7. Incubation, size and noise

* **Incubation bias.** Fund families start several small funds with seed
  money, then market the ones that did well and close the rest. In voluntary
  databases the incubation history is added back when the fund is launched
  (Evans, 2010). In CVM data every fund files from registration, so the losers
  of incubation are in the data; but their early months are still unrepresentative
  of what an investor could buy. *Fix:* a fund enters only after 12 months of
  history (`FUNDPERF_MIN_AGE`).
* **Small funds.** A fund with R$ 2 million and three holders is not a real
  investment option, and its returns are noisy (fixed costs, rounding,
  seed-money flows). *Fix:* a fund enters only when its net assets reach
  R$ 10 million in end-month real terms and it has at least 20 holders.
  Notebook 02, section 5 shows how the result moves with the size floor.
* **Exclusive and closed-ended funds** are excluded: an exclusive fund serves
  one investor (often a family office or a pension plan with its own mandate),
  and a closed-ended fund has no daily redemption at the quota.
* **Index funds** are excluded by name (`INDEX`, `ÍNDICE`, `PASSIVO`, `ETF`,
  `PIBB`). A tracking-error rule (drop funds within 1% a year of the benchmark)
  would catch more; it is easy to add, but it selects on outcomes, so apply it
  only to the start period.
* **Quota errors.** A monthly return above +100% or below -90% is treated as a
  filing error and set to missing. The count is printed. Look at those cases
  before trusting the filter; a real -60% month in a leveraged fund is kept.

## 8. Asset-weighted vs equal-weighted

An equal-weighted average answers "the typical fund"; an asset-weighted
average answers "the typical real (BRL) invested", that is, where the money was. If the
asset-weighted return is higher, large funds did better, and the average
investor did better than the average fund. Both use only the funds in the
starting opportunity set, so the cohort is fixed and survivorship-free. Weights
are the previous month-end net assets, so a fund's weight never depends on the
return it is weighting.

## 9. Persistence

Persistence tests whether past winners are future winners, which is what fund
selection relies on. Two views, as in S&P's persistence scorecard:

* **Consecutive periods.** Of the top quartile by 12-month return, what share
  stays in the top quartile in each of the next two 12-month periods? Under no
  persistence: 25% after one more period, 6.25% after two. Funds that die drop
  out.
* **Transition matrix.** Quartile in one 5-year period against the state in
  the next 5 years: quartile, died, or changed category.

Carhart (1997) is the classic result for US funds: persistence is mostly in
the **losers** (high fees and costs persist) and the winners' persistence is
mostly momentum exposure, not skill. Check whether the Brazilian data agrees.

## 10. Factor models

**Equity funds** use NEFIN's Brazilian factors (FEA-USP): market excess return,
SMB (size), HML (value), WML (momentum) and IML (illiquidity), value-weighted.
NEFIN's factors are built for the Brazilian market by the Fama-French method,
adapted to its small number of liquid stocks. The models run from CAPM to five
factors so you can see how much "alpha" is a tilt.

**Multimarket funds** use the market factor plus three factors built here
from public prices: `PRE` (a 2-year Tesouro Prefixado minus CDI), `IPCA` (a
5-year Tesouro IPCA+ minus CDI) and `USD` (PTAX change). These are
approximations of duration and FX exposure, not index replicas.

**Excess returns.** Equity regressions subtract NEFIN's risk-free rate,
because NEFIN's market factor is defined against it. Multimarket regressions
subtract CDI, the benchmark those funds use.

**Newey-West errors.** Monthly fund returns are autocorrelated: funds holding
illiquid assets report smoothed prices, and the smoothing spreads one shock
over several months. Plain OLS errors are then too small and t-stats too
large. The notebooks use the Newey-West estimator with a Bartlett kernel and
the automatic lag `floor(4 (T/100)^(2/9))`, which is 3 for 5 to 15 years of
monthly data. The code is in `fundlib.ols_nw`, in plain numpy, so you can read
it.

**Stale prices bias betas down and alpha up.** If a fund's prices lag the
market, its measured beta is too low, and the market return it missed shows up
as alpha. The standard check is to add the lagged market factor (Dimson, 1979)
and sum the betas.

**Nonlinear exposures and timing.** A fund that buys options or times the
market has exposures that move. A static linear model reads that as alpha or
noise. Treynor-Mazuy (add `MKT²`) and Henriksson-Merton (add `max(0, MKT)`) are
the classic timing tests. They matter most for multimarket funds.

**Minimum history.** A fund needs 36 months to be fitted. This is a
survivorship filter inside the regression: short-lived funds are mostly
failures, so the fitted cross-section leans to survivors. Notebook 03 says how
to check it (lower the minimum to 24 and compare).

## 11. Multiple testing: luck vs skill

**The trap.** With 1,000 funds and no skill, about 25 have t(alpha) > 1.96 by
chance. A list of "funds with significant alpha" proves nothing by itself, and
the funds on it will mostly disappoint (regression to the mean).

**Fama and French (2010) bootstrap.** Remove each fund's alpha from its
returns, so no fund has skill, but each keeps its exposures and noise. Draw
calendar months with replacement, **the same months for all funds**, which
keeps the correlation between funds. Refit and record the percentiles of the
t(alpha) cross-section. After many draws, compare the actual percentiles with
the simulated ones. If the actual 95th percentile beats most simulated 95th
percentiles, the right tail has skill that luck does not explain. The test uses
t(alpha) rather than alpha because funds with short or noisy histories produce
extreme alphas by chance. Kosowski, Timmermann, Wermers and White (2006) is the
fund-by-fund version of the same idea.

Implementation notes: simulated and actual t-stats use the same plain OLS
estimator, so the comparison is like for like; a fund needs 36 months to enter
and at least 8 drawn months to count in one simulation.

**False discovery rate (Barras, Scaillet and Wermers, 2010).** Under zero alpha
p-values are uniform. The density of p-values above 0.5 is then mostly
zero-alpha funds, which estimates their share `pi0` (Storey, 2002). At test
level gamma, zero-alpha funds put gamma/2 of themselves in each tail by luck;
the rest of the right tail is the skilled share. `FDR_plus` is the share of
"significant winners" that are false discoveries. This needs p-values that are
only weakly dependent; the bootstrap does not, so run both.

**Benjamini-Hochberg** at a 10% FDR gives a list of candidate funds. It is one
in-sample period. Test the list out of sample before it means anything.

## 12. Checks for robustness

* Sub-periods (2005-2014, 2015 to the end). Brazil had very different rate and
  equity regimes; a result that holds in one only is fragile.
* Value- vs equal-weighted NEFIN factors.
* The size floor (notebook 02, section 5) and the holders floor.
* Declared vs category benchmark (notebook 02, section 3).
* Net vs gross of management fees.
* Clone threshold (0.99 correlation of excess returns): at 0.95, more funds are joined; if the
  scorecard moves a lot, the duplicate structure matters and needs a
  holdings-based (CDA) check.

## 13. What this study cannot see

* **Taxes and the investor's real alternative.** Tax-exempt products (LCI,
  LCA, incentivised debentures) and the tax difference between funds and
  direct holdings are outside the model.
* **Flows and timing of investors.** The returns are time-weighted (quota)
  returns. The return the average investor earned is money-weighted and,
  because investors chase past returns, usually lower (Dichev, 2007). CVM's
  daily flows (`CAPTC_DIA`, `RESG_DIA`) are kept in the panel if you want to
  compute it.
* **Pension funds (FIE / PGBL / VGBL)** and offshore funds are not in this
  data.

## References

* Barras, L., Scaillet, O. and Wermers, R. (2010). False discoveries in mutual
  fund performance: measuring luck in estimated alphas. *Journal of Finance*.
* Berk, J. and Green, R. (2004). Mutual fund flows and performance in rational
  markets. *Journal of Political Economy*.
* Carhart, M. (1997). On persistence in mutual fund performance. *Journal of
  Finance*.
* Dichev, I. (2007). What are stock investors' actual historical returns?
  *American Economic Review*.
* Dimson, E. (1979). Risk measurement when shares are subject to infrequent
  trading. *Journal of Financial Economics*.
* Evans, R. (2010). Mutual fund incubation. *Journal of Finance*.
* Fama, E. and French, K. (2010). Luck versus skill in the cross-section of
  mutual fund returns. *Journal of Finance*.
* Kosowski, R., Timmermann, A., Wermers, R. and White, H. (2006). Can mutual
  fund "stars" really pick stocks? *Journal of Finance*.
* Newey, W. and West, K. (1987, 1994). Heteroskedasticity and autocorrelation
  consistent covariance matrix; automatic lag selection.
* Storey, J. (2002). A direct approach to false discovery rates. *Journal of
  the Royal Statistical Society B*.
* S&P Dow Jones Indices. SPIVA Scorecards: An Overview; SPIVA U.S. Scorecard
  (glossary); U.S. Persistence Scorecard.
* NEFIN (2026). Risk Factors. https://nefin.com.br/data/risk-factors/
