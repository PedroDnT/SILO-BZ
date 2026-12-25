# Tax rules per instrument type for an individual, and their official sources

Wayfinder research ticket #611, part of map #510 (portfolio-diagnosis demo).
Position date: **2026-09-30**. Researched 2026-10-05 about 09:20 to 09:50 UTC-3
(12:20 to 12:50 UTC). Every rule below comes from the text of the law or decree on
`planalto.gov.br`, or from the Receita Federal's own publication on
`gov.br/receitafederal`; each is quoted with its URL in section 3. No database was
read and nothing was written anywhere. No real portfolio data is used. This is a
research note: the YAML files in section 5 are a draft and are not added to `src/`.
An addendum at the end (2026-10-05, about 10:00 to 10:15 UTC-3) closes five items of
section 6 from primary sources and corrects one row of section 4. The last addendum
(2026-12-25) records Lei 15.588/2026, which changes the LCI, LCA, CRI, CRA and LIG rows
from 2027-01-01.

Scope: an individual resident in Brazil (pessoa física residente), income tax (IR)
and IOF only. Not covered: IBS/CBS, ITCMD, non-residents, companies.

## Answer

1. **On 2026-09-30 the investment rules are the pre-2025 rules, plus three 2026
   changes at the level of the person, not of the instrument.** No law, MP or
   decree in force on that date changed the IR rate or exemption of any instrument
   in the ticket. The one that tried, **MP 1.303/2025** (a flat 17.5% rate, 5% on
   LCI/LCA/CRI/CRA/incentivized debentures, effects "a partir de 1º de janeiro de
   2026"), **lapsed on 2025-10-08** (Ato Declaratório do Congresso nº 67/2025, DOU
   2025-10-15) and was never converted. None of its rates ever applied. Planalto
   strikes its references through in every law it touched and marks them
   "Vigência encerrada".
2. **What did change for 2026:**
   - **Dividends:** above R$ 50,000 in a month from one company to one person,
     10% withheld at source from January 2026 (Lei 9.250 art. 6º-A, by Lei
     15.270/2025), except profits up to 2025 approved by 2025-12-31.
   - **Minimum tax on high incomes** (above R$ 600,000 a year) from calendar
     year 2026 (Lei 9.250 art. 16-A). Its base explicitly **excludes** the income
     of LCI, CRI, LCA, CRA, Lei 12.431 assets and FII/Fiagro distributions (with
     100 holders), so those exemptions survive it. Dividends are in the base.
   - **JCP** (interest on equity) withholding goes from 15% to **17.5%** (Lei
     9.249 art. 9º §2º, by LC 224/2025 art. 8º, effects 2026-01-01).
   - **IR monthly table and reduction:** a new monthly table from May 2025
     (Lei 11.482 art. 1º XII, by Lei 15.191/2025) and a reduction for incomes up
     to R$ 7,350 a month from January 2026 (Lei 9.250 art. 3º-A). These touch only
     the progressive PGBL/VGBL regime.
   - **IOF on VGBL contributions:** 5% on the part of a person's yearly VGBL
     contributions above R$ 600,000, from 2026-01-01 (Decreto 6.306 art. 22 §1º
     V, by Decreto 12.499/2025). Planalto shows this as the current text, beside
     a Decreto Legislativo 176/2025 that sustained it and a "Vide ADC nº 96"
     note. The addendum reads the STF case: a relator's injunction of 2025-07-16,
     still awaiting the Plenary, restored Decreto 12.499 from its issue, and the
     VGBL clause is not among the parts it kept suspended.
3. **LC 224/2025 (the 10% cut of federal tax benefits) does not reach these
   exemptions.** Its art. 4º §1º lists the taxes whose benefits are cut:
   PIS/Cofins, IRPJ/CSLL, II, IPI and the employer's social security
   contribution. The individual's income tax (IRPF) is not on the list.
4. **The rules per instrument**, as of 2026-09-30 (full table in section 2):
   - **Fund with come-cotas, long term:** 15% every last business day of May and
     November, topped up at redemption to the 22.5 / 20 / 17.5 / 15% table by
     holding period (Lei 14.754 art. 17).
   - **Fund with come-cotas, short term** (portfolio average term ≤ 365 days):
     20% periodic, topped up to 22.5% up to 6 months, otherwise 20% (Lei 14.754
     art. 17 §1º II, Lei 11.053 art. 6º).
   - **Equity fund (FIA, ≥ 67% in shares):** no come-cotas; 15% at redemption
     (Lei 14.754 art. 18 parágrafo único, 21, 24).
   - **CDB, common debenture:** 22.5 / 20 / 17.5 / 15% by days held (≤ 180,
     181–360, 361–720, > 720), withheld at source (Lei 11.033 art. 1º).
   - **LCI, LCA, CRI, CRA:** exempt for the individual, at source and in the
     annual return (Lei 11.033 art. 3º II and IV).
   - **Incentivized debenture (Lei 12.431 art. 2º):** 0% for the individual,
     only for assets issued up to 2030-12-31 (art. 2º §1º).
   - **FII:** distributions exempt only if the quotas trade exclusively on an
     exchange or organized OTC market, the fund has ≥ 100 holders, the person
     holds < 10% and linked persons < 30% (Lei 11.033 art. 3º III and §1º);
     otherwise 20%. Capital gain on sale: 20% (Lei 8.668 art. 18), no R$ 20,000
     exemption.
   - **Shares:** 15% on monthly net gain (20% day trade); exempt when the month's
     **sales** of shares are ≤ R$ 20,000 (Lei 11.033 art. 2º and 3º I).
   - **Equity ETF:** 15% on sale (20% day trade), **no** R$ 20,000 exemption
     (Receita, P&R IRPF 2026 Q707); 15% at redemption or distribution (Lei 14.754
     art. 24) when it is an "entidade de investimento", else 15% with come-cotas
     (art. 26).
   - **Fixed income ETF:** 25 / 20 / 15% by the portfolio's average repricing
     term (≤ 180, 181–720, > 720 days), 30% if it breaks the 75% rule, withheld at
     sale, redemption or distribution (Lei 13.043 art. 2º).
   - **PGBL and VGBL, regressive regime:** 35 / 30 / 25 / 20 / 15 / 10% by
     accumulation time (≤ 2, 2–4, 4–6, 6–8, 8–10, > 10 years), definitive (Lei
     11.053 art. 1º). **Progressive regime:** 15% withheld as an advance, on the
     whole redemption for PGBL and on the income for VGBL, then the annual
     progressive table (Lei 11.053 art. 3º). The choice can be made up to the
     first benefit or redemption and is irrevocable (art. 1º §6º, by Lei
     14.803/2024).
5. **IOF** (Decreto 6.306): a redemption within 30 days pays IOF on a falling
   share of the income (96% on day 1 to 0% on day 30, art. 32 and Anexo) for CDB,
   LCI and funds. Zero rate for equity funds, the variable-income market (shares,
   FII and equity ETF on the exchange), debentures, CRI, CRA, LCA and
   fixed-income ETF trading (art. 32 §2º). A fund redeemed before its grace period
   pays 0.5% a day (art. 31).
6. **What the engine cannot see from a statement**, and so must flag rather than
   guess: whether a debenture or CRI is under Lei 12.431 art. 2º and its issue
   date; whether an FII meets the 100-holder, 10% and 30% tests; whether an ETF
   or FIDC is an "entidade de investimento"; a fund's short or long term class;
   the PGBL/VGBL regime chosen and the date of each contribution; and the person's
   total income (minimum tax) and other dividends from the same company.
7. **Recommendation:** one YAML per instrument type as the owner designed
   (section 5), each rule carrying its article, URL, quote and `valid_from`, with
   the sha256 recorded like `indexer_rules.csv`. Model the 2026 person-level
   changes (dividends, minimum tax, JCP) in a separate `person.yaml`, not inside
   the instrument files, and put the conditions the engine cannot observe in an
   explicit `engine_cannot_observe` list that the report prints as "a conferir".

## 1. Method

**Sources.** Only `planalto.gov.br` (laws, decrees, MP, the Congress' acts, the
legislation index pages) and `gov.br/receitafederal` (the "Perguntas e Respostas
IRPF 2026", version 1.00 of 2026-04-23). `normas.receita.fazenda.gov.br`, where
IN RFB 1.585/2015 lives, answered "Acesso negado" to the scraper, so the IN is
cited only through the Receita's own P&R, which quotes its articles. Direct HTTPS
to planalto and normas from this container is refused by the egress proxy; pages
were read through Firecrawl (until its credits ran out) and then Exa.

**Reading planalto's compiled texts.** A compiled page keeps every past wording,
struck through, beside the current one. The rule applied: the current wording is
the text not struck through with the latest "Redação dada pela". Where the
scraped markdown was ambiguous (the FII 100-holder clause of Lei 11.033 art. 3º
§1º I shows a Lei 14.754 wording, an MP 1.184 wording marked "Vigência encerrada",
and the Lei 14.754 wording again), the wording kept is the one whose amending act
is still in force (Lei 14.754), since the MP lapsed.

**Search for 2025 and 2026 changes.**

- The "Vide" and "Redação dada pela" notes in each compiled text read (Lei 11.033,
  11.053, 12.431, 13.043, 14.754, 8.668, 11.482, Decreto 6.306). The only 2025-26
  acts they cite on these articles are MP 1.303/2025 (lapsed), LC 214/2025 (its
  art. 511 and 527 change the REPORTO and IPI articles of Lei 11.033 and 12.431,
  not the investment ones), Lei 15.191/2025 (IR table) and Decretos 12.466,
  12.467 and 12.499/2025 (IOF).
- Planalto's index of MPs 2023 to 2026, read to MP 1.394 of 2026-09-25: no MP
  after 1.303 deals with the taxation of investments.
- Planalto's index of complementary laws, read to LC 237 of 2026-09-15: LC 224
  (2025-12-26), 229 (2026-03-30) and 237 (2026-09-15) were read in full; 229 and
  237 only exempt some future bills from the LRF limits.
- Planalto's index of 2026 ordinary laws, through Exa's copy, which ends at Lei
  15.491 of 2026-08-24: no ementa touches investment income tax. Laws 15.492
  onward (the MP index cites up to Lei 15.503) were **not** seen in that list.
- Web search (Exa, WebSearch) for "2026 LCI LCA imposto", "MP 2026 aplicações
  financeiras" and similar returned only MP 1.303 coverage.

This is a scan of the acts that amend the instruments' own laws, not an
exhaustive scan of everything Congress passed in 2025 and 2026.

**Verification of the quotes.** The quotes in section 3 from Lei 11.033, 12.431,
13.043, 14.754, MP 1.303, Decreto 6.306 and the P&R were checked by a script
against the saved page text (whitespace and markdown removed): all match. The
quotes from Lei 11.053 and the ADC 67 were matched again on a second, live fetch
through Exa. The quotes from Lei 8.668, 11.482, 15.270, LC 224 and DL 176 were
copied from the fetched page text and checked by reading, not by script (Firecrawl
ran out of credits before they were saved). The pages were not all live reads:
the "Accessed" column says, for each one, whether Firecrawl served a live fetch or
a cache entry and of what date.

## 2. The table

"IR" is income tax; rates are on the income or gain unless the row says
otherwise. "At source" means withheld by the payer and definitive unless marked
"advance".

| Instrument                                               | Rule                                                                                                                  | Rate or rate table                                                                                                                                                            | Exemption                                                                                                                                             | Law article                                                                                                                 | Official URL                                                                                                                                                                                                                                            | In force from                                                                         |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| Fund with come-cotas, long term (general regime)         | IR at source on the last business day of May and November, and at distribution, amortization or redemption if earlier | 15% periodic; at redemption the complement to 22.5% (≤ 180 days), 20% (181–360), 17.5% (361–720), 15% (> 720)                                                                 | Gains inside the fund's portfolio are exempt (art. 16 parágrafo único); taxed at the holder                                                           | Lei 14.754/2023 art. 17 caput and §1º I; Lei 11.033/2004 art. 1º I–IV                                                       | [L14754](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2023/lei/l14754.htm), [L11033](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11033.htm)                                                                                    | 2024-01-01 (art. 47 II)                                                               |
| Fund with come-cotas, short term                         | Same dates; applies to funds whose portfolio average term is ≤ 365 days                                               | 20% periodic; complement to 22.5% (≤ 6 months) or 20% (> 6 months)                                                                                                            | Same                                                                                                                                                  | Lei 14.754 art. 17 §1º II; Lei 11.053/2004 art. 6º caput and §2º                                                            | [L14754](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2023/lei/l14754.htm), [L11053](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11053.htm)                                                                                    | 2024-01-01                                                                            |
| Equity fund (FIA)                                        | No come-cotas; IR at distribution, amortization or redemption                                                         | 15%                                                                                                                                                                           | — (the R$ 20,000 exemption does not apply to fund quotas, P&R Q707)                                                                                   | Lei 14.754 art. 18 parágrafo único, 21 (≥ 67% in shares), 24; a breach of the 67% moves the holder to art. 17 (art. 21 §3º) | [L14754](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2023/lei/l14754.htm)                                                                                                                                                                       | 2024-01-01                                                                            |
| CDB                                                      | IR at source at redemption or payment                                                                                 | 22.5% (≤ 180 days), 20% (181–360), 17.5% (361–720), 15% (> 720)                                                                                                               | none                                                                                                                                                  | Lei 11.033 art. 1º; Receita P&R IRPF 2026 Q734                                                                              | [L11033](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11033.htm), [P&R 2026](https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/dirpf/p-r-irpf-2026-v1-00-2026-04-23.pdf)                  | 2005-01-01                                                                            |
| LCI                                                      | —                                                                                                                     | 0                                                                                                                                                                             | Exempt at source and in the annual return                                                                                                             | Lei 11.033 art. 3º II                                                                                                       | [L11033](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11033.htm)                                                                                                                                                                       | 2005-01-01                                                                            |
| LCA                                                      | —                                                                                                                     | 0                                                                                                                                                                             | Exempt at source and in the annual return                                                                                                             | Lei 11.033 art. 3º IV (by Lei 11.311/2006)                                                                                  | same                                                                                                                                                                                                                                                    | 2006 (Lei 11.311)                                                                     |
| CRI                                                      | —                                                                                                                     | 0                                                                                                                                                                             | Exempt at source and in the annual return                                                                                                             | Lei 11.033 art. 3º II                                                                                                       | same                                                                                                                                                                                                                                                    | 2005-01-01                                                                            |
| CRA                                                      | —                                                                                                                     | 0                                                                                                                                                                             | Exempt at source and in the annual return                                                                                                             | Lei 11.033 art. 3º IV                                                                                                       | same                                                                                                                                                                                                                                                    | 2006 (Lei 11.311)                                                                     |
| LIG                                                      | —                                                                                                                     | 0                                                                                                                                                                             | Exempt for an individual resident in Brazil (art. 90, I); not checked: IOF                                                                            | Lei 13.097/2015 art. 90 I                                                                                                   | [L13097](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2015/lei/l13097.htm)                                                                                                                                                                       | 2015-01-20 (art. 168 V; addendum 2026-12-10, LIG)                                     |
| Incentivized debenture (also CRI and closed FIDC quotas) | IR exclusively at source                                                                                              | 0% for the individual                                                                                                                                                         | Only for assets meeting art. 1º §§1º–2º and issued from the regulation up to **2030-12-31**                                                           | Lei 12.431/2011 art. 2º caput I and §1º (by Lei 13.043/2014)                                                                | [L12431](https://www.planalto.gov.br/ccivil_03/_ato2011-2014/2011/lei/l12431.htm)                                                                                                                                                                       | 2011; window to 2030-12-31                                                            |
| Common debenture                                         | IR at source at payment or redemption                                                                                 | 22.5 / 20 / 17.5 / 15% as CDB                                                                                                                                                 | none                                                                                                                                                  | Lei 11.033 art. 1º                                                                                                          | [L11033](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11033.htm)                                                                                                                                                                       | 2005-01-01                                                                            |
| FII, distributions                                       | IR at source on distributions                                                                                         | 20% if the exemption fails                                                                                                                                                    | Exempt if: quotas traded exclusively on exchange or organized OTC; fund has ≥ 100 holders; holder has < 10% of quotas or income; linked holders < 30% | Lei 11.033 art. 3º III and §1º I–III, §§2º–4º (by Lei 14.754 art. 41); Lei 8.668/1993 art. 17                               | [L11033](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11033.htm), [L8668](https://www.planalto.gov.br/ccivil_03/LEIS/L8668.htm)                                                                                                        | 100 holders from 2024-01-01; funds existing on 2023-12-31 had to comply by 2024-06-30 |
| FII, capital gain                                        | Sale on exchange: monthly net gain, variable-income rules; redemption: at source                                      | 20%                                                                                                                                                                           | none; the R$ 20,000 exemption's text names shares and gold only                                                                                       | Lei 8.668 art. 18 I–II (by Lei 9.779/1999); Lei 11.033 art. 3º I                                                            | [L8668](https://www.planalto.gov.br/ccivil_03/LEIS/L8668.htm)                                                                                                                                                                                           | 1999                                                                                  |
| Shares, capital gain                                     | Monthly net gain on exchange, paid by DARF; 0.005% withheld on the sale value as advance                              | 15% (20% day trade)                                                                                                                                                           | Exempt if the month's sales of shares on the spot market are ≤ R$ 20,000; not for day trade                                                           | Lei 11.033 art. 2º I–II, §1º IV, art. 3º I; P&R Q706, Q707                                                                  | [L11033](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11033.htm), [P&R 2026](https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/dirpf/p-r-irpf-2026-v1-00-2026-04-23.pdf)                  | 2005-01-01                                                                            |
| Shares, dividends                                        | Exempt, but above R$ 50,000 in a month from one company to one person: IR at source on the whole amount               | 10% above the threshold                                                                                                                                                       | Profits up to 2025 approved by 2025-12-31, paid as approved                                                                                           | Lei 9.249/1995 art. 10; Lei 9.250/1995 art. 6º-A (by Lei 15.270/2025 art. 2º and 3º)                                        | [L15270](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2025/lei/l15270.htm)                                                                                                                                                                       | 2026-01-01 (art. 8º)                                                                  |
| Shares, JCP                                              | IR at source                                                                                                          | 17.5%                                                                                                                                                                         | none                                                                                                                                                  | Lei 9.249 art. 9º §2º (by LC 224/2025 art. 8º)                                                                              | [LCP224](https://www.planalto.gov.br/ccivil_03/leis/lcp/Lcp224.htm)                                                                                                                                                                                     | 2026-01-01 (LC 224 art. 14 III)                                                       |
| Equity ETF                                               | Sale on exchange: variable-income rules. Redemption or distribution: at source                                        | 15% (20% day trade) on sale; 15% at redemption or distribution (art. 24) if "entidade de investimento", else 15% with come-cotas (art. 26)                                    | No R$ 20,000 exemption ("negociações de quotas dos fundos de investimento em índice de ações", P&R Q707)                                              | Lei 14.754 art. 18 II, 22, 23, 24, 26; Lei 11.033 art. 2º                                                                   | [L14754](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2023/lei/l14754.htm), [P&R 2026](https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/dirpf/p-r-irpf-2026-v1-00-2026-04-23.pdf)                  | 2024-01-01                                                                            |
| Fixed income ETF                                         | IR at source, only at redemption, sale or distribution                                                                | 25% (repricing term ≤ 180 days), 20% (181–720), 15% (> 720); 30% while below 75% in index assets                                                                              | none                                                                                                                                                  | Lei 13.043/2014 art. 2º I–III, §1º, §4º; art. 3º (base)                                                                     | [L13043](https://www.planalto.gov.br/ccivil_03/_ato2011-2014/2014/lei/l13043.htm)                                                                                                                                                                       | 2014 (art. 113 II)                                                                    |
| PGBL / VGBL, regressive                                  | IR at source on benefits or redemptions; definitive                                                                   | 35% (≤ 2 years), 30% (2–4), 25% (4–6), 20% (6–8), 15% (8–10), 10% (> 10)                                                                                                      | Fund reserves not taxed while accumulating (art. 5º)                                                                                                  | Lei 11.053/2004 art. 1º I–VI, §1º II (VGBL: on income), §2º, §3º, §6º (by Lei 14.803/2024)                                  | [L11053](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11053.htm)                                                                                                                                                                       | 2005-01-01; option rule from Lei 14.803/2024                                          |
| PGBL / VGBL, progressive                                 | 15% at source as an advance; then the annual return                                                                   | 15% advance; annual table = sum of the monthly tables (Lei 11.482 art. 1º XII from 2025-05: 0 / 7.5 / 15 / 22.5 / 27.5%), with the 2026 reduction (Lei 9.250 art. 3º-A, 11-A) | Same                                                                                                                                                  | Lei 11.053 art. 3º I (PGBL: "valores de resgate"), II (VGBL: "rendimentos"); Lei 11.482 art. 1º XII; Lei 15.270 art. 2º     | [L11053](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11053.htm), [L11482](https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2007/lei/l11482.htm), [L15270](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2025/lei/l15270.htm) | Table 2025-05; reduction 2026-01-01                                                   |
| IOF, fixed income and funds                              | Redemption, transfer or repricing within 30 days                                                                      | 1% a day limited to a share of the income: 96% (day 1) down to 0% (day 30), Anexo                                                                                             | Zero rate: equity funds, variable-income market, CDCA/LCA/CRA, debentures/CRI/LF, fixed-income ETF trading (§2º III–VII)                              | Decreto 6.306/2007 art. 32 caput, §1º I–II, §2º, Anexo                                                                      | [D6306](https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2007/decreto/d6306.htm)                                                                                                                                                                     | 2007; §2º V–VI 2011 (Decreto 7.487); VII 2023 (Decreto 11.840)                        |
| IOF, fund before grace period                            | Redemption before the fund's grace period for crediting income                                                        | 0.5% a day, limited to the income                                                                                                                                             | —                                                                                                                                                     | Decreto 6.306 art. 31                                                                                                       | same                                                                                                                                                                                                                                                    | 2007                                                                                  |
| IOF, VGBL contributions                                  | IOF-seguro on premiums paid by an individual                                                                          | 5% on the yearly total above R$ 600,000 (all insurers)                                                                                                                        | Zero up to R$ 600,000 a year; zero for employer-paid premiums                                                                                         | Decreto 6.306 art. 22 §1º I "e", "j", V (by Decreto 12.499/2025)                                                            | same                                                                                                                                                                                                                                                    | 2026-01-01; status, addendum (ADC 96)                                                 |

The minimum tax (Lei 9.250 art. 16-A, calendar year 2026 onward) sits above all
rows: a person with total income above R$ 600,000 pays up to 10%, less the IR
already paid. Its base excludes, among others, LCI, CRI, LCA, CRA, Lei 12.431 art.
2º and 3º assets, FII and Fiagro distributions (with 100 holders) and "os
rendimentos de títulos e valores mobiliários isentos ou sujeitos à alíquota zero
... exceto os rendimentos de ações e demais participações societárias" (§1º V,
VI, XI); exchange gains taxed on net gain are kept in the base (§1º I).

## 3. The quotes

Accessed 2026-10-05 between about 09:20 and 09:50 UTC-3 (12:20 and 12:50 UTC)
unless stated. "Live" means Firecrawl reported a cache miss; otherwise the date of
its cache entry is given, in UTC as Firecrawl reports it.

| Claim                                           | Quote                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | Source                                                                                                                                                                      | Accessed                                       |
| ----------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| Regressive fixed-income table                   | "I - 22,5% ... em aplicações com prazo de até 180 (cento e oitenta) dias; II - 20% ... de 181 (cento e oitenta e um) dias até 360 ... III - 17,5% ... de 361 ... até 720 ... IV - 15% (quinze por cento), em aplicações com prazo acima de 720 (setecentos e vinte) dias."                                                                                                                                                                                                                                                                                       | Lei 11.033 art. 1º, [l11033.htm](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11033.htm)                                                                   | Live                                           |
| Exchange gains                                  | "I - 20% (vinte por cento), no caso de operação daytrade ; ... II - 15% (quinze por cento), nas demais hipóteses."                                                                                                                                                                                                                                                                                                                                                                                                                                               | Lei 11.033 art. 2º                                                                                                                                                          | Live                                           |
| R$ 20,000                                       | "os ganhos líquidos auferidos por pessoa física em operações no mercado à vista de ações nas bolsas de valores e em operações com ouro ativo financeiro cujo valor das alienações, realizadas em cada mês, seja igual ou inferior a R$ 20.000,00 (vinte mil reais)"                                                                                                                                                                                                                                                                                              | Lei 11.033 art. 3º I                                                                                                                                                        | Live                                           |
| LCI, CRI                                        | "na fonte e na declaração de ajuste anual das pessoas físicas, a remuneração produzida por letras hipotecárias, certificados de recebíveis imobiliários e letras de crédito imobiliário"                                                                                                                                                                                                                                                                                                                                                                         | Lei 11.033 art. 3º II                                                                                                                                                       | Live                                           |
| LCA, CRA                                        | "a remuneração produzida por Certificado de Depósito Agropecuário - CDA, Warrant Agropecuário - WA, Certificado de Direitos Creditórios do Agronegócio - CDCA, Letra de Crédito do Agronegócio - LCA e Certificado de Recebíveis do Agronegócio - CRA"                                                                                                                                                                                                                                                                                                           | Lei 11.033 art. 3º IV                                                                                                                                                       | Live                                           |
| FII exemption                                   | "os rendimentos distribuídos pelos Fundos de Investimento Imobiliário e pelos Fundos de Investimento nas Cadeias Produtivas Agroindustriais (Fiagro) cujas cotas sejam admitidas à negociação exclusivamente em bolsas de valores ou no mercado de balcão organizado"                                                                                                                                                                                                                                                                                            | Lei 11.033 art. 3º III (by Lei 14.130/2021)                                                                                                                                 | Live                                           |
| FII conditions                                  | "será concedido somente nos casos em que os Fundos de Investimento Imobiliário ou os Fiagro possuam, no mínimo, 100 (cem) cotistas"; "não será concedido ao cotista pessoa física titular de cotas que representem 10% (dez por cento) ou mais"; "não será concedido ao conjunto de cotistas pessoas físicas ligadas ... 30% (trinta por cento) ou mais"                                                                                                                                                                                                         | Lei 11.033 art. 3º §1º I–III                                                                                                                                                | Live                                           |
| FII deadlines                                   | "O fundo de investimento já constituído em 31 de dezembro de 2023 terá prazo até o dia 30 de junho de 2024"                                                                                                                                                                                                                                                                                                                                                                                                                                                      | Lei 11.033 art. 3º §3º                                                                                                                                                      | Live                                           |
| Come-cotas dates                                | "I - no último dia útil dos meses de maio e novembro; ou II - na data da distribuição de rendimentos, da amortização ou do resgate de cotas, caso ocorra antes."                                                                                                                                                                                                                                                                                                                                                                                                 | Lei 14.754 art. 17, [l14754.htm](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2023/lei/l14754.htm)                                                                   | Cache 2026-10-04 00:25 UTC                     |
| Long-term rate                                  | "a) 15% (quinze por cento), na data da tributação periódica ... b) o percentual complementar necessário para totalizar a alíquota prevista nos incisos I, II, III e IV do caput do art. 1º da Lei nº 11.033"                                                                                                                                                                                                                                                                                                                                                     | Lei 14.754 art. 17 §1º I                                                                                                                                                    | same                                           |
| Short-term rate                                 | "II - nos fundos de que trata o art. 6º da Lei nº 11.053 ... a) 20% (vinte por cento), na data da tributação periódica"                                                                                                                                                                                                                                                                                                                                                                                                                                          | Lei 14.754 art. 17 §1º II                                                                                                                                                   | same                                           |
| Short-term fund                                 | "Os fundos de investimento cuja carteira de títulos tenha prazo médio igual ou inferior a 365 (trezentos e sessenta e cinco) dias"; "I - 22,5% ... em aplicações com prazo de até 6 (seis) meses; II - 20% (vinte por cento), em aplicações com prazo acima de 6 (seis) meses."                                                                                                                                                                                                                                                                                  | Lei 11.053 art. 6º caput and §2º, [l11053.htm](https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11053.htm)                                                     | Cache 2026-10-05 12:28 UTC                     |
| Funds outside come-cotas                        | "I - Fundo de Investimento em Participações (FIP); II - Fundo de Investimento em Índice de Mercado (Exchange Traded Fund - ETF), com exceção dos ETFs de Renda Fixa; e III - Fundo de Investimento em Direitos Creditórios (FIDC)"; "Ficarão também sujeitos ... os Fundos de Investimento em Ações (FIAs)"                                                                                                                                                                                                                                                      | Lei 14.754 art. 18                                                                                                                                                          | Cache 2026-10-04                               |
| FIA definition                                  | "serão considerados como FIAs os fundos que possuírem carteira composta de, no mínimo, 67% (sessenta e sete por cento)"                                                                                                                                                                                                                                                                                                                                                                                                                                          | Lei 14.754 art. 21                                                                                                                                                          | same                                           |
| Art. 18 rate                                    | "ficarão sujeitos à retenção na fonte do IRRF à alíquota de 15% (quinze por cento), na data da distribuição de rendimentos, da amortização ou do resgate de cotas."                                                                                                                                                                                                                                                                                                                                                                                              | Lei 14.754 art. 24                                                                                                                                                          | same                                           |
| Non-entity ETF/FIDC/FIP                         | "Os rendimentos das aplicações nos FIPs, nos ETFs e nos FIDCs que não forem classificados como entidades de investimentos ficarão sujeitos à retenção na fonte do IRRF à alíquota de 15% (quinze por cento), nas datas previstas nos incisos I e II do caput do art. 17"                                                                                                                                                                                                                                                                                         | Lei 14.754 art. 26                                                                                                                                                          | same                                           |
| FII, Lei 12.431 and fixed income ETF kept apart | "Ficam ressalvadas do disposto nesta Lei as regras aplicáveis aos seguintes fundos ... I - os Fundos de Investimento Imobiliário (FII) ... V - os fundos de investimento de que trata a Lei nº 12.431 ... VII - os ETFs de Renda Fixa"                                                                                                                                                                                                                                                                                                                           | Lei 14.754 art. 39                                                                                                                                                          | same                                           |
| Effective date                                  | "II - a partir de 1º de janeiro de 2024, quanto aos demais dispositivos."                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | Lei 14.754 art. 47                                                                                                                                                          | same                                           |
| Incentivized                                    | "I - 0% (zero por cento), quando auferidos por pessoa física"; "emitidos entre a data da publicação da regulamentação mencionada no § 2º do art. 1º e 31 de dezembro de 2030."                                                                                                                                                                                                                                                                                                                                                                                   | Lei 12.431 art. 2º I and §1º (by Lei 13.043/2014), [l12431.htm](https://www.planalto.gov.br/ccivil_03/_ato2011-2014/2011/lei/l12431.htm)                                    | Live                                           |
| Fixed income ETF                                | "I - 25% ... prazo médio de repactuação igual ou inferior a 180 (cento e oitenta) dias; II - 20% ... superior a cento e oitenta dias e igual ou inferior a 720 ... III - 15% ... superior a 720 (setecentos e vinte) dias."; "à alíquota de 30% (trinta por cento) durante o prazo do descumprimento"; "incidirá na fonte e exclusivamente por ocasião do resgate ou da alienação das cotas ou da distribuição de rendimentos"                                                                                                                                   | Lei 13.043 art. 2º, §1º, §4º, [l13043.htm](https://www.planalto.gov.br/ccivil_03/_ato2011-2014/2014/lei/l13043.htm)                                                         | Live                                           |
| FII distributions rate                          | "sujeitam-se à incidência do imposto de renda na fonte, à alíquota de vinte por cento"                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | Lei 8.668 art. 17, [L8668.htm](https://www.planalto.gov.br/ccivil_03/LEIS/L8668.htm)                                                                                        | Live                                           |
| FII capital gain                                | "Os ganhos de capital e rendimentos auferidos na alienação ou no resgate de quotas dos fundos de investimento imobiliário, por qualquer beneficiário ... sujeitam-se à incidência do imposto de renda à alíquota de vinte por cento: I - na fonte, no caso de resgate; II - às mesmas normas aplicáveis aos ganhos de capital ou ganhos líquidos auferidos em operações de renda variável, nos demais casos."                                                                                                                                                    | Lei 8.668 art. 18                                                                                                                                                           | Live                                           |
| Pension, regressive                             | "I - 35% ... prazo de acumulação inferior ou igual a 2 (dois) anos; II - 30% ... superior a 2 ... e inferior ou igual a 4 ... III - 25% ... IV - 20% ... V - 15% ... VI - 10% (dez por cento), para recursos com prazo de acumulação superior a 10 (dez) anos."; "será definitivo"                                                                                                                                                                                                                                                                               | Lei 11.053 art. 1º I–VI, §2º                                                                                                                                                | Cache 2026-10-05 12:28 UTC                     |
| Pension, option                                 | "A opção de que trata o caput deste artigo poderá ser exercida até o momento da obtenção do benefício ou da requisição do primeiro resgate ... e será irretratável."                                                                                                                                                                                                                                                                                                                                                                                             | Lei 11.053 art. 1º §6º (by Lei 14.803/2024)                                                                                                                                 | same                                           |
| Pension, progressive                            | "sujeitam-se à incidência de imposto de renda na fonte à alíquota de 15% (quinze por cento), como antecipação do devido na declaração de ajuste da pessoa física, calculado sobre: I - os valores de resgate, no caso de planos de previdência, inclusive FAPI; II - os rendimentos, no caso de seguro de vida com cláusula de cobertura por sobrevivência."                                                                                                                                                                                                     | Lei 11.053 art. 3º                                                                                                                                                          | same                                           |
| Monthly table from 2025-05                      | "XII a partir do mês de maio do ano-calendário de 2025: (Redação dada pela Lei nº 15.191, de 2025)"; rows "Até 2.428,80 / De 2.428,81 até 2.826,65 7,5 182,16 / De 2.826,66 até 3.751,05 15 394,16 / De 3.751,06 até 4.664,68 22,5 675,49 / Acima de 4.664,68 27,5 908,73"; "O imposto de renda anual devido ... será calculado de acordo com tabela progressiva anual correspondente à soma das tabelas progressivas mensais"                                                                                                                                   | Lei 11.482 art. 1º XII and parágrafo único, [l11482.htm](https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2007/lei/l11482.htm)                                           | Exa fetch, 2026-10-05 (no cache date reported) |
| 2026 reduction                                  | "A partir do mês de janeiro do ano-calendário de 2026, será concedida redução do imposto sobre os rendimentos tributáveis sujeitos à incidência mensal"; "até R$ 5.000,00 ... (de modo que o imposto devido seja zero)"                                                                                                                                                                                                                                                                                                                                          | Lei 9.250 art. 3º-A, by Lei 15.270 art. 2º, [l15270.htm](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2025/lei/l15270.htm)                                           | Cache 2026-10-04 21:31 UTC                     |
| Dividends                                       | "em montante superior a R$ 50.000,00 (cinquenta mil reais) em um mesmo mês fica sujeito à retenção na fonte do Imposto sobre a Renda das Pessoas Físicas à alíquota de 10% (dez por cento) sobre o total do valor pago"; exception "I - relativos a resultados apurados até o ano-calendário de 2025; II - cuja distribuição tenha sido aprovada até 31 de dezembro de 2025"                                                                                                                                                                                     | Lei 9.250 art. 6º-A, by Lei 15.270 art. 2º                                                                                                                                  | same                                           |
| Minimum tax                                     | "A partir do exercício de 2027, ano-calendário de 2026, a pessoa física cuja soma de todos os rendimentos recebidos no ano-calendário seja superior a R$ 600.000,00 (seiscentos mil reais) fica sujeita à tributação mínima"; "para rendimentos iguais ou superiores a R$ 1.200.000,00 ... a alíquota será de 10% (dez por cento)"                                                                                                                                                                                                                               | Lei 9.250 art. 16-A caput, §2º                                                                                                                                              | same                                           |
| Lei 15.270 effects                              | "Esta Lei entra em vigor na data de sua publicação e produzirá efeitos a partir de 1º de janeiro de 2026."                                                                                                                                                                                                                                                                                                                                                                                                                                                       | Lei 15.270 art. 8º                                                                                                                                                          | same                                           |
| JCP                                             | "Os juros ficarão sujeitos à incidência do imposto sobre a renda na fonte à alíquota de 17,5% (dezessete inteiros e cinco décimos por cento) na data do pagamento ou do crédito ao beneficiário."                                                                                                                                                                                                                                                                                                                                                                | Lei 9.249 art. 9º §2º, by LC 224 art. 8º, [Lcp224.htm](https://www.planalto.gov.br/ccivil_03/leis/lcp/Lcp224.htm)                                                           | Live                                           |
| LC 224 effects                                  | "I - a partir do primeiro dia do quarto mês subsequente ao de sua publicação, em relação: a) ao disposto no art. 4º ... b) aos arts. 7º e 9º; ... III - a partir de 1º de janeiro de 2026, em relação aos demais dispositivos."                                                                                                                                                                                                                                                                                                                                  | LC 224 art. 14                                                                                                                                                              | Live                                           |
| LC 224 taxes cut                                | "I - Contribuição para os Programas de Integração Social ... II - Contribuição para o Financiamento da Seguridade Social (Cofins) ... III - Imposto sobre a Renda das Pessoas Jurídicas (IRPJ) e a Contribuição Social sobre o Lucro Líquido (CSLL); IV - Imposto de Importação (II); V - Imposto sobre Produtos Industrializados (IPI); e VI - contribuição previdenciária do empregador"                                                                                                                                                                       | LC 224 art. 4º §1º                                                                                                                                                          | Live                                           |
| MP 1.303                                        | "Os rendimentos de aplicações financeiras no País ficam sujeitos à retenção na fonte do IRRF à alíquota de 17,5%"; "Os rendimentos dos seguintes títulos e valores mobiliários ficam sujeitos ao IRRF à alíquota de 5% (cinco por cento)" ... "I - Letras Hipotecárias, Letras de Crédito Imobiliário – LCI e Certificados de Recebíveis Imobiliários – CRI"; effects "a partir de 1º de janeiro de 2026"                                                                                                                                                        | MP 1.303/2025 art. 5º, 41, 75 I, [mpv1303.htm](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2025/mpv/mpv1303.htm)                                                    | Cache 2026-10-05 12:03 UTC                     |
| MP 1.303 lapsed                                 | "a Medida Provisória nº 1.303, de 11 de junho de 2025 ... teve seu prazo de vigência encerrado no dia 8 de outubro de 2025."                                                                                                                                                                                                                                                                                                                                                                                                                                     | Ato Declaratório do Congresso nº 67/2025, [adc-67-mpv1.303.htm](https://www.planalto.gov.br/ccivil_03/_Ato2023-2026/2025/Congresso/adc-67-mpv1.303.htm)                     | Live                                           |
| IOF table                                       | "O IOF será cobrado à alíquota de um por cento ao dia sobre o valor do resgate, cessão ou repactuação, limitado ao rendimento da operação, em função do prazo, conforme tabela constante do Anexo"; Anexo rows from "01" / "96" down to "30" / "00" (days / % of the income)                                                                                                                                                                                                                                                                                     | Decreto 6.306 art. 32, Anexo, [d6306.htm](https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2007/decreto/d6306.htm)                                                       | Cache 2026-10-03 14:00 UTC                     |
| IOF zero                                        | "III - do mercado de renda variável, inclusive as realizadas em bolsas de valores ... IV - de resgate de cotas dos fundos e clubes de investimento em ações ... V - com ... Letra de Crédito do Agronegócio - LCA, e com Certificado de Recebíveis do Agronegócio - CRA ... VI - com debêntures ..., com Certificados de Recebíveis Imobiliários ... e com Letras Financeiras ... VII - de negociação de cotas de Fundos de Índice de Renda Fixa em bolsas de valores"                                                                                           | Decreto 6.306 art. 32 §2º                                                                                                                                                   | same                                           |
| IOF grace period                                | "O IOF será cobrado à alíquota de zero vírgula cinco por cento ao dia sobre o valor de resgate de quotas de fundos de investimento ... antes de completado o prazo de carência para crédito dos rendimentos."                                                                                                                                                                                                                                                                                                                                                    | Decreto 6.306 art. 31                                                                                                                                                       | same                                           |
| IOF VGBL                                        | "V - nos aportes destinados ao custeio de plano de seguro de vida com cobertura por sobrevivência pagos por pessoa física a partir de 1º de janeiro de 2026, desde que a somatória dos valores aportados em todos os planos de titularidade do segurado no ano, ainda que de seguradoras distintas, seja superior a R$ 600.000,00 (seiscentos mil reais): 5% (cinco por cento) sobre o valor que exceder a R$ 600.000,00 (seiscentos mil reais) ao ano" (Redação dada pelo Decreto nº 12.499, de 2025; Vide Decreto Legislativo nº 176, de 2025; Vide ADC nº 96) | Decreto 6.306 art. 22 §1º V                                                                                                                                                 | same                                           |
| DL 176                                          | "Ficam sustados ... os Decretos nºs 12.466, de 22 de maio de 2025, 12.467, de 23 de maio de 2025, e 12.499, de 11 de junho de 2025, com restabelecimento da redação do Decreto nº 6.306"; header "(Vide ADC nº 96)"                                                                                                                                                                                                                                                                                                                                              | [DLG176-2025-CN.htm](https://www.planalto.gov.br/ccivil_03/DLG/DLG176-2025-CN.htm)                                                                                          | Exa fetch, 2026-10-05                          |
| Equity ETF, no R$ 20,000                        | "A isenção não se aplica, entre outras, às operações de day trade, às negociações de quotas dos fundos de investimento em índice de ações, aos resgates de quotas de fundos ou clubes de investimento em ações"                                                                                                                                                                                                                                                                                                                                                  | Receita, P&R IRPF 2026 Q707, [pdf](https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/dirpf/p-r-irpf-2026-v1-00-2026-04-23.pdf) | Cache 2026-10-04 22:12 UTC                     |
| Exchange rates restated                         | "a) 20%, no caso de operação day trade; b) 15%, nas operações realizadas nos mercados à vista, a termo, de opções e de futuros."                                                                                                                                                                                                                                                                                                                                                                                                                                 | P&R IRPF 2026 Q706                                                                                                                                                          | same                                           |
| Fixed income table restated                     | "a) 22,5%, em aplicações com prazo de até seis meses; b) 20% ... seis meses e um dia até doze meses; c) 17,5% ... doze meses e um dia até vinte e quatro meses; d) 15%, em aplicações com prazo acima de vinte e quatro meses."                                                                                                                                                                                                                                                                                                                                  | P&R IRPF 2026 Q734                                                                                                                                                          | same                                           |
| Exempt list restated                            | "II-na fonte e na Declaração de Ajuste Anual-DAA das pessoas físicas, a remuneração produzida por letras hipotecárias, certificados de recebíveis imobiliários e letras de crédito imobiliário"; "V – os rendimentos produzidos por debêntures emitidas por sociedade de propósito específico ... emitidos na forma dos arts. 2º e 3º da Lei nº 12.431"                                                                                                                                                                                                          | P&R IRPF 2026 Q738                                                                                                                                                          | same                                           |

The P&R IRPF 2026 is the return for calendar year 2025. It is cited only for
rules that did not change in 2026; its Q738 still says "parágrafo único do art. 3º"
of Lei 11.033, which Lei 14.754 renumbered §1º, so it is not a fully updated text.

## 4. What changed in 2025 and 2026, and what did not

| Act                                              | What it did                                                                                                                                              | Status on 2026-09-30                                                                                                                                                                                                               |
| ------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| MP 1.303 (2025-06-11)                            | 17.5% flat rate on financial investments, 5% on LCI/LCA/CRI/CRA/Lei 12.431, changes to FII, come-cotas at 17.5%, from 2026-01-01                         | **Lapsed 2025-10-08** (ADC 67/2025). Never produced its investment effects                                                                                                                                                         |
| Decreto 12.466 (2025-05-22), 12.499 (2025-06-11) | IOF 5% on VGBL contributions above a threshold: R$ 300,000 per insurer from 2025-06-11 to 2025-12-31, R$ 600,000 a year from 2026-01-01                  | Sustained by DL 176/2025 (2025-06-26); STF (ADC 96, relator's injunction of 2025-07-16, ad referendum of the Plenary) restored 12.499 from its issue, except art. 7º §§15, 23 and 24. **In force**, pending the Plenary (addendum) |
| Lei 15.191/2025                                  | Monthly IR table from 2025-05 (exempt up to R$ 2,428.80)                                                                                                 | In force                                                                                                                                                                                                                           |
| Lei 15.270 (2025-11-26)                          | Reduction up to R$ 5,000 a month (2026-01); 10% IRRF on dividends above R$ 50,000 a month per company (2026-01); minimum tax from calendar year 2026     | In force from 2026-01-01                                                                                                                                                                                                           |
| LC 224 (2025-12-26)                              | 10% cut of federal tax benefits (not IRPF); JCP IRRF 17.5%                                                                                               | JCP from 2026-01-01; benefit cut does not reach the instruments here                                                                                                                                                               |
| LC 214/2025 art. 511, 527                        | REPORTO (Lei 11.033 art. 14) and IPI (Lei 12.431 art. 16-E)                                                                                              | Not about investment income                                                                                                                                                                                                        |
| LC 229 (2026-03-30), 237 (2026-09-15)            | Exempt some 2026 bills (free-trade areas, datacenters, reinsurers) from LRF limits                                                                       | No change to these rules                                                                                                                                                                                                           |
| MPs 1.333 to 1.394 (2026)                        | Credits, programmes, fuel subsidies, Desenrola, bets, and **MP 1.391 (2026-09-11) art. 5º** puts time deposits without a certificate under the CDB's IOF | **Corrected by the addendum:** MP 1.391 touches IOF (in force, "Em Tramitação"); no other MP on investment taxation. No row of section 2 changes                                                                                   |
| Lei 14.803/2024                                  | Pension regime option up to the first benefit or redemption                                                                                              | In force (pre-2025, listed because it changes the regime rule)                                                                                                                                                                     |

## 5. Draft YAML schema for `src/portfolio/rules/tax/<instrument>.yaml`

Owner's design (2026-10-05): one file per instrument type, each with a version,
the article, the URL and the date in force; the engine records each file's sha256
as it does for `src/portfolio/rules/indexer_rules.csv` (`indexer.rules_sha256`,
reported as `rules_sha256` and `rules_file`). Proposed file names: `fund_long.yaml`,
`fund_short.yaml`, `fund_equity.yaml`, `cdb.yaml`, `lci.yaml`, `lca.yaml`,
`cri.yaml`, `cra.yaml`, `debenture_incentivized.yaml`, `debenture.yaml`,
`fii.yaml`, `shares.yaml`, `etf_equity.yaml`, `etf_fixed_income.yaml`,
`pension_regressive.yaml`, `pension_progressive.yaml` (with `plan: pgbl | vgbl`
inside), plus `iof.yaml` (the shared 30-day table) and `person.yaml` (dividends,
JCP, minimum tax, the progressive table), which are not instruments but are
referenced by them.

Schema (every key required unless marked optional):

```yaml
schema: silo.tax_rule/0.1 # schema version of this file format
instrument: cdb # file stem; one instrument type per file
version: 1 # bumped on any change; the engine also records sha256
valid_from: 2005-01-01 # first day this file's rules apply
valid_to: null # last day, or null while in force
position_date_checked: 2026-09-30 # date the sources were last read against
sources: # every rule below cites one of these by id
  - id: l11033_art1
    act: Lei 11.033/2004
    article: art. 1º, I a IV
    url: https://www.planalto.gov.br/ccivil_03/_ato2004-2006/2004/lei/l11033.htm
    accessed: 2026-10-05
    quote: "IV - 15% (quinze por cento), em aplicações com prazo acima de 720 (setecentos e vinte) dias."
ir:
  events: # when IR is due
    - event: redemption # redemption | maturity | coupon | sale | distribution | periodic
      withheld_at_source: true
      definitive: true # false = advance against the annual return
      base: income # income | gross_redemption | net_gain_month
      rate:
        table: holding_days # fixed | holding_days | accumulation_years | repricing_term_days | progressive
        rows: # [min, max] inclusive; max null = no upper bound
          - { min: 0, max: 180, rate: 0.225 }
          - { min: 181, max: 360, rate: 0.20 }
          - { min: 361, max: 720, rate: 0.175 }
          - { min: 721, max: null, rate: 0.15 }
      source: l11033_art1
  periodic: null # come-cotas: {dates: [last_business_day_may, last_business_day_nov], rate: 0.15, complement_to: <table>}
  exemptions: [] # e.g. {condition: monthly_sales_le, value: 20000, source: ...}
iof:
  applies: true
  rule: iof_30_day_table # a key of iof.yaml; or zero_rate
  source: d6306_art32
engine_cannot_observe: [] # conditions the statement does not show; the report prints them as "a conferir"
not_verified: [] # anything from section 6 that touches this instrument
```

Example of the conditions list, for `fii.yaml`:

```yaml
ir:
  events:
    - event: distribution
      withheld_at_source: true
      rate: { table: fixed, rate: 0.20 }
      source: l8668_art17
    - event: sale
      base: net_gain_month
      rate: { table: fixed, rate: 0.20 }
      source: l8668_art18
  exemptions:
    - applies_to: distribution
      all_of:
        - {
            condition: traded_exclusively_on_exchange_or_otc,
            source: l11033_art3_iii,
          }
        - { condition: fund_holders_ge, value: 100, source: l11033_art3_p1_i }
        - { condition: holder_share_lt, value: 0.10, source: l11033_art3_p1_ii }
        - {
            condition: linked_holders_share_lt,
            value: 0.30,
            source: l11033_art3_p1_iii,
          }
engine_cannot_observe:
  - fund_holders_ge # SILO has FII cotistas from CVM, but at its own filing date
  - holder_share_lt
  - linked_holders_share_lt
```

The engine should: refuse a file whose `valid_from` is after the position date;
pick, for an instrument, the file whose `[valid_from, valid_to]` covers the
position date; write `rules_sha256` per file into the report's trace; and never
compute a tax when an `engine_cannot_observe` condition decides the rate, only
show both outcomes with the condition named.

## 6. Not verified

Closed by the addendum below (2026-10-05): ADC 96, IN RFB 1.585/2015, the laws
after Lei 15.491, Lei 14.801/2024 and Solução de Consulta Cosit 28/2026. Those
five items are removed from this list. What stays open:

- **Whether a PGBL falls under the VGBL IOF.** The decree's text is "plano de
  seguro de vida com cobertura por sobrevivência"; Lei 11.053 art. 1º §1º II
  treats those plans apart from "planos de benefícios ... de entidades de
  previdência complementar". Whether every PGBL is outside the decree's wording
  was not checked against a SUSEP or Receita act.
- **ADC 96 on the merits.** The addendum reads the case's progress page: the
  relator's injunction is in force ad referendum of the Plenary, and no Plenary
  referendum or judgment is on the page. The decision PDF itself was not read,
  and a later Plenary vote could change the VGBL IOF row.
- **Whether a statement shows a Lei 14.801 debenture as "incentivized".** The
  rule is now read (addendum, item 4); the label a broker uses is not.
- **LCI IOF.** LCI is not in the zero-rate list of art. 32 §2º, so the 30-day
  table applies by the text. Any CMN minimum holding period that makes this moot
  was not checked.
- **Lei 12.431 art. 2º assets** also need the art. 1º §1º-B / §1º-C conditions and
  a ministerial "prioritário" act; neither the conditions nor the regulation
  (Decreto 8.874/2016 and later) were read.
- **Fund holding period for the complement.** Lei 14.754 art. 17 §2º–§5º set the
  base and cost; how the holding period is counted for each come-cotas slice (by
  application date) is IN RFB matter. IN RFB 1.585 art. 6º, 9º and 10, read in the
  addendum, state the rates, the dates and the reduction of quotas but no
  per-slice counting rule, so this stays open.
- **The minimum tax mechanics** (art. 16-A §3º deductions, art. 16-B reducer) were
  read but not modelled; the annual progressive table for 2026 (sum of monthly
  tables) was not computed.
- **Fiagro, FIP, FIDC, LIG, LCD, poupança, gold, BDRs and day trade detail** are
  outside the ticket's list and were not checked.
- No SQL was run: this note uses no SILO data.

## Addendum 2026-10-05 (UTC-3)

Researched 2026-10-05 about 10:00 to 10:15 UTC-3 (13:00 to 13:15 UTC), on the
same ticket (#611, map #510). It closes five items of section 6 from primary
sources only: `stf.jus.br`, `planalto.gov.br` and the Receita's normative base.
Nothing here comes from memory or from press; press articles were used only to
find a document's number, then the document was read on the official page.

**Result: no primary source read today contradicts a row of section 2.** One
statement of section 4 was wrong and is corrected there (MP 1.391, item 2). The
VGBL IOF row's status is now known (item 1). Three facts are new and do not
change a row: the Lei 14.801 debenture rule (item 4), the Cosit 28 treatment of a
VGBL paid on death (item 5), and that IN RFB 1.585 was last amended in 2019
(item 3).

**Access.** Firecrawl served each page; "Live" means it reported no cache entry
(a cache miss, or `maxAge: 0`). The Receita's old address,
`normas.receita.fazenda.gov.br/sijut2consulta/link.action?idAto=…`, now redirects
to a search page (`/pesquisa`); the acts are at
`normasinternet2.receita.fazenda.gov.br/#/consulta/externa/<id>`, which renders
with JavaScript and opened with a wait. Pages fetched through Exa carry no cache
date.

**Verification of the quotes.** The quotes from IN RFB 1.585 and the MP index, and
the absence of any 2026 act in Decreto 6.306, were checked by a script against the
saved page text (whitespace and markdown removed): all match. The quotes from the
STF pages, Lei 14.801, MP 1.391 and Cosit 28 were copied from the fetched text and
checked by reading, not by script.

### 1. ADC 96 (STF): the VGBL IOF is in force, by a relator's injunction

ADC 96 (the President's action asking the court to uphold Decreto 12.499) is
joined to ADI 7.827 (PL, against the decree) and ADI 7.839 (PSOL, against DL 176),
all with Justice Alexandre de Moraes. Three decisions, each by the relator alone,
"ad referendum do Plenário":

- **2025-07-04:** suspended Decretos 12.466, 12.467 and 12.499 **and** DL 176, and
  called a conciliation hearing (held 2025-07-15, no agreement).
- **2025-07-16:** restored Decreto 12.499 "ex tunc", from its issue on 2025-06-11,
  keeping suspended only **art. 7º §§ 15, 23 and 24** of Decreto 6.306 (the
  "risco sacado" credit operations), and kept DL 176 suspended except on those
  same paragraphs.
- **2025-07-18:** clarified that the higher rates do not apply to the period while
  the decree was suspended (between the two earlier decisions).

The VGBL clause is **art. 22 §1º V**, not among the paragraphs kept suspended, so
planalto's compiled Decreto 6.306 (current text: the 12.499 wording, section 3)
agrees with the court. **Status on 2026-10-05:** the progress page shows no
Plenary referendum and no judgment. The last entries are the PGR's opinion
(2026-07-07) and "Conclusos ao(à) Relator(a)" on 2026-08-26. The injunction can
still be changed by the Plenary; the row stays as is, with that caveat. The
decision PDFs were not read; their URLs are below.

### 2. Laws and other acts after Lei 15.491

**One act was missed: MP 1.391 of 2026-09-11** (DOU extra edition the same day).
Section 4 said MPs 1.333 to 1.394 had none on investment taxation; its art. 5º
puts "depósitos a prazo sem emissão de certificado" (time deposits without a
certificate, such as an RDB) under the CDB's rules for IOF. In force from
publication (art. 6º); the index marks it "Em Tramitação" (not yet voted by
Congress). It changes no row: the CDB, LCI and fund IOF rows are unchanged, and
an RDB is not in the table. A statement line that is a time deposit without a
certificate should take the CDB's IOF from 2026-09-11.

**Nothing else changes the instruments in the table.** Read today:

- **Ordinary laws 15.492 (2026-09-02) to 15.526 (2026-09-29)**, the full 2026
  index, live. None names Lei 11.033, 11.053, 12.431, 13.043, 14.754, 8.668,
  9.250 or 8.894 in its ementa. Opened in full because their ementa could hide a
  change: **Lei 15.496** (Profert, "e dá outras providências": no tax provision),
  **15.504** (Redata; restates Lei 11.196's ementa, which lists Lei 11.033 and
  11.053 among the laws 11.196 amended in 2005, and otherwise changes only Lei
  11.196 arts. 1º, 2º §4º and 11-A to 11-J; art. 95, which Cosit 28 cites, is
  untouched), **15.506** (critical minerals; amends Lei 14.801, item 4) and
  **15.525** (reinsurers' CSLL and IRPJ surcharge; amends Lei 9.249 art. 3º, not
  art. 9º on JCP). Lei 15.501 (export credit fund, BNDES) was read by ementa only.
- **Complementary laws to LC 237** (2026-09-15): none after it on the index.
- **Medidas provisórias to MP 1.394** (2026-09-25): every 2026 ementa was scanned
  for tax, IOF, income, investment, pension or fund terms; only MP 1.391 bears on
  this note.
- **Compiled texts with no 2026 annotation:** Lei 11.033, Lei 12.431 and Lei
  14.754 (live). Decreto 6.306 (live) cites no 2026 decree; its latest amending
  acts are Decretos 12.466, 12.467 and 12.499 of 2025.

### 3. IN RFB 1.585/2015: the articles this note relies on

The Receita's page lists its amendments: IN RFB 1.637/2016, 1.720/2017 and
**1.916/2019**, the last. So it predates Lei 14.754/2023 (funds) and Lei
15.270/2025, and where it differs from Lei 14.754 the law governs (for example,
art. 9º II still has come-cotas at each grace period for funds with a grace period
up to 90 days, which Lei 14.754 art. 17 does not). The articles read, and what
they confirm:

| Article                         | Confirms in section 2                                                                                                           |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| art. 6º, 8º                     | Long-term fund 22.5 / 20 / 17.5 / 15%; short-term fund 22.5% up to 180 days, 20% above                                          |
| art. 9º I and §§ 1º–2º, art. 10 | Come-cotas on the last business day of May and November, 15% long / 20% short, complement at redemption, by reducing the quotas |
| art. 46 I–IV                    | The CDB / common debenture table                                                                                                |
| art. 48 I, §1º                  | Lei 12.431 assets: 0% for the individual, issued 2011-01-01 to 2030-12-31                                                       |
| art. 55 II, III, V              | LCI, CRI, LCA, CRA and Lei 12.431 assets exempt or zero-rated at source and in the annual return                                |
| art. 59 I, §2º II               | R$ 20,000 a month for shares; **not** for equity ETF quotas (until now the note had this only from the P&R, Q707)               |

Art. 59 I reads "no mercado à vista de bolsas de valores **ou mercado de
balcão**"; Lei 11.033 art. 3º I says "nas bolsas de valores". The table follows
the law; the engine needs no change for exchange-traded shares.

### 4. Lei 14.801/2024 (debêntures de infraestrutura): the rule for an individual

Not exempt. The individual pays the regular fixed-income table at source,
definitively (art. 2º caput, art. 3º caput and II), and the Lei 12.431 zero rate
"não se aplica" (art. 3º §2º). Only debentures issued from 2024-01-10 to
2030-12-31 meeting Lei 12.431 art. 1º §§1º, 1º-C and 2º qualify (art. 2º §5º). For
the issuer the benefit is a 30% extra deduction of the interest (art. 6º II), and
exempt funds pay 10% (art. 4º). Lei 15.506/2026 changed only art. 2º §2º II and
added §10 (critical minerals); planalto marks the MP 1.303 references "Vigência
encerrada".

So for the engine a Lei 14.801 debenture is a **common debenture** (22.5 / 20 /
17.5 / 15%), not an incentivized one. The two cannot be told apart from the name
"debênture incentivada" on a statement: the issue's deed or prospectus says which
law it was issued under. Add it to `engine_cannot_observe` for `debenture.yaml` and
`debenture_incentivized.yaml`. No new row in section 2.

### 5. Solução de Consulta Cosit 28/2026: VGBL paid on death

It exists: **Solução de Consulta Cosit nº 28, of 2026-02-25, published in the DOU
of 2026-03-04** (section 6 had 2026-02-25 as the publication date, from the press;
that is the date of the act). Signed by the Coordenador-Geral de Tributação; it
binds the Receita. For the beneficiary of a VGBL on the holder's death:

- the **risk cover** (capital for death) is exempt;
- the balance of the **PMBaC** (accumulation phase) is taxed at 15% at source as an
  advance, on the income (amount received less premiums paid), or definitively by
  the regressive table if that regime was chosen;
- the balance of the **PMBC** (payout phase) is taxed by the monthly progressive
  table, on the same base, or definitively by the regressive table.

This is outside a living holder's portfolio and changes no row; it belongs in a
note on the VGBL rows ("on death, see Cosit 28/2026").

### Quotes

| Item                        | Quote                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | Source                                                                                                                                                                                                                                                                                 | Accessed                                      |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------- |
| ADC 96, suspension          | "CONCEDO A MEDIDA CAUTELAR, ad referendum do Plenário desta SUPREMA CORTE, para SUSPENDER os efeitos dos Decretos Presidenciais 12.466/2025, 12.467/2025 e 12.499/2025, assim como do Decreto Legislativo 176/2025."                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | ADC 96, andamento of 2025-07-04, [detalhe.asp?incidente=7303647](https://portal.stf.jus.br/processos/detalhe.asp?incidente=7303647); decision PDF [id=15378384045](https://portal.stf.jus.br/processos/downloadPeca.asp?id=15378384045&ext=.pdf) (not read)                            | Live                                          |
| ADC 96, restoration         | "REAJUSTO A DECISÃO CAUTELAR e, ad referendum do Plenário desta SUPREMA CORTE: (1) DETERMINO O RETORNO DA EFICÁCIA DO DECRETO 12.499/2025, com efeitos “ex tunc”, ou seja, desde a sua edição, com a MANUTENÇÃO SOMENTE DA SUSPENSÃO DO ART. 7º, §§ 15, 23 e 24, do Decreto 6.306/2007, na redação conferida pelos Decretos 12.466, 12.467 e 12.499/2025; (2) CONCEDO INTERPRETAÇÃO CONFORME À CONSTITUIÇÃO AO DECRETO LEGISLATIVO 176/2025, MANTENDO A SUSPENSÃO DE SUA EFICÁCIA, SALVO NO TOCANTE À SUSPENSÃO REFERENTE AO ART. 7º, §§ 15, 23 e 24"                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | ADC 96, andamento "Deferido em parte" of 2025-07-16; the same text on ADI 7.827, [incidente=7280244](https://portal.stf.jus.br/processos/detalhe.asp?incidente=7280244); PDF [id=15378516257](https://portal.stf.jus.br/processos/downloadPeca.asp?id=15378516257&ext=.pdf) (not read) | Live                                          |
| ADC 96, clarification       | "esclareço a decisão anterior no sentido da INAPLICABILIDADE DA MAJORAÇÃO DAS ALÍQUOTAS DO IOF DURANTE A SUSPENSÃO DA EFICÁCIA DO DECRETO PRESIDENCIAL."                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | ADC 96, andamento "Deferido" of 2025-07-18                                                                                                                                                                                                                                             | Live                                          |
| ADC 96, status              | Latest entries: "26/08/2026 Conclusos ao(à) Relator(a)"; "07/07/2026 Manifestação da PGR"; no "Referendo", "Julgamento" or "Sessão Virtual" entry                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | ADC 96 progress page                                                                                                                                                                                                                                                                   | Live                                          |
| MP 1.391, IOF               | "A emissão, a repactuação, a cessão, a liquidação ou o resgate de depósitos a prazo sem emissão de certificado, caracterizados como instrumentos de captação de recursos por instituições autorizadas a funcionar pelo Banco Central do Brasil, equiparam-se às operações com Certificados de Depósito Bancário CDB, para fins do imposto de que trata a Lei nº 8.894, de 21 de junho de 1994."; "Esta Medida Provisória entra em vigor na data de sua publicação."                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | MP 1.391/2026 art. 5º, 6º, [mpv1391.htm](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2026/mpv/mpv1391.htm)                                                                                                                                                                     | Exa fetch, 2026-10-05                         |
| MP index                    | "dispõe sobre o tratamento tributário dos depósitos a prazo sem emissão de certificado para fins do imposto de que trata a Lei nº 8.894"; status column "Em Tramitação"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | [MPs 2023 a 2026](https://www4.planalto.gov.br/legislacao/portal-legis/legislacao-1/medidas-provisorias/2023-a-2026)                                                                                                                                                                   | Live (query), then cache 2026-10-05 13:10 UTC |
| Laws index                  | Latest entry "Lei nº 15.526, de 29.9.2026"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | [2026 Leis Ordinárias](https://www4.planalto.gov.br/legislacao/portal-legis/legislacao-1/leis-ordinarias/2026-leis-ordinarias)                                                                                                                                                         | Live                                          |
| LC index                    | Latest entry "Lei Complementar nº 237, de 15.9.2026"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | [Leis complementares](https://www4.planalto.gov.br/legislacao/portal-legis/legislacao-1/leis-complementares-1/todas-as-leis-complementares-1)                                                                                                                                          | Cache 2026-10-05 13:10 UTC                    |
| IN 1.585, amendments        | "[Alterado(a) pelo(a) Instrução Normativa RFB nº 1916, de 18 de dezembro de 2019]" (last of three: 1637/2016, 1720/2017, 1916/2019)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | IN RFB 1.585/2015, [externa/67494](https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/67494)                                                                                                                                                                            | Live                                          |
| IN 1.585, come-cotas        | "no último dia útil dos meses de maio e novembro de cada ano, ou no resgate, se ocorrido em data anterior"; "II - 15% (quinze por cento) no caso de fundos de investimento de longo prazo."; "Por ocasião do resgate das cotas será aplicada alíquota complementar de acordo com o previsto nos incisos I a IV do caput do art. 6º ou nos incisos I e II do art. 8º."                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | IN 1.585 art. 9º I, §1º II, §2º                                                                                                                                                                                                                                                        | same                                          |
| IN 1.585, fixed income      | "IV - 15% (quinze por cento), em aplicações com prazo acima de 720 (setecentos e vinte) dias."                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | IN 1.585 art. 46                                                                                                                                                                                                                                                                       | same                                          |
| IN 1.585, Lei 12.431 assets | "I - 0% (zero por cento), quando auferidos por pessoa física"; "emitidos entre 1º de janeiro de 2011 e 31 de dezembro de 2030"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | IN 1.585 art. 48 I, §1º                                                                                                                                                                                                                                                                | same                                          |
| IN 1.585, exempt            | "a remuneração produzida por letras hipotecárias, certificados de recebíveis imobiliários e letras de crédito imobiliário"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | IN 1.585 art. 55 II                                                                                                                                                                                                                                                                    | same                                          |
| IN 1.585, R$ 20,000         | "com ações, no mercado à vista de bolsas de valores ou mercado de balcão, se o total das alienações desse ativo, realizadas no mês, não exceder a R$ 20.000, 00 (vinte mil reais)"; "O disposto no inciso I do caput não se aplica: ... II - às negociações de cotas dos fundos de investimento em índice de ações;"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | IN 1.585 art. 59 I, §2º II                                                                                                                                                                                                                                                             | same                                          |
| Lei 14.801, rate            | "cujos rendimentos estarão sujeitos à incidência do imposto sobre a renda na fonte, conforme alíquotas vigentes para as aplicações financeiras de renda fixa"; "II - sujeito à tributação definitiva, no caso de pessoa física"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | Lei 14.801 art. 2º caput, 3º II, [l14801.htm](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2024/lei/l14801.htm)                                                                                                                                                                 | Exa fetch, 2026-10-05                         |
| Lei 14.801, no zero rate    | "A alíquota zero estabelecida no art. 1º da Lei nº 12.431, de 24 de junho de 2011, não se aplica aos rendimentos decorrentes das debêntures de que trata o art. 2º desta Lei."                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | Lei 14.801 art. 3º §2º                                                                                                                                                                                                                                                                 | same                                          |
| Lei 14.801, window          | "O disposto neste artigo aplica-se somente às debêntures que atendam ao disposto nos §§ 1º, 1º-C e 2º do art. 1º da Lei nº 12.431, de 24 de junho de 2011 e que sejam emitidas desde a data de publicação desta Lei até 31 de dezembro de 2030."                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | Lei 14.801 art. 2º §5º                                                                                                                                                                                                                                                                 | same                                          |
| Lei 14.801, 2026 change     | "(Redação dada pela Lei nº 15.506, de 2026)" on art. 2º §2º II; "(Incluído pela Lei nº 15.506, de 2026)" on §10                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | Lei 14.801 art. 2º                                                                                                                                                                                                                                                                     | same                                          |
| Cosit 28, header            | "Solução de Consulta Cosit nº 28, de 25 de fevereiro de 2026"; "Publicado(a) no DOU de 04/03/2026, seção 1, página 65"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | [externa/149697](https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/149697)                                                                                                                                                                                             | Live                                          |
| Cosit 28, ruling            | "a) o valor do capital segurado referente à cobertura de risco pela morte do segurado é isento do Imposto sobre a Renda; b) o valor correspondente ao saldo da Provisão Matemática de Benefícios a Conceder - PMBaC sujeita-se à incidência do Imposto sobre a Renda na fonte à alíquota de 15% (quinze por cento), como antecipação do devido na Declaração de Ajuste Anual da pessoa física, calculado sobre os rendimentos, representados pela diferença positiva entre o valor recebido e o somatório dos prêmios pagos; caso haja a opção pelo regime de tributação regressivo de que trata o art. 1º da Lei nº 11.053, de 29 de dezembro de 2004, o imposto incidirá na fonte de forma definitiva, sendo calculado nos termos do art. 95 da Lei nº 11.196, de 21 de novembro de 2005; c) o valor relativo ao saldo da Provisão Matemática de Benefícios Concedidos - PMBC submete-se à incidência do Imposto sobre a Renda na fonte, calculado com base na tabela progressiva mensal, e na Declaração de Ajuste Anual." | Cosit 28/2026, ementa                                                                                                                                                                                                                                                                  | same                                          |

The STF's own news item of 2025-07-16 ("STF restabelece parcialmente decreto que
eleva alíquotas do IOF", noticias.stf.jus.br, cache 2026-10-03 20:31 UTC) says the
same and that "A determinação será analisada pelo Plenário do Supremo, em data a
ser definida"; it is used only as a cross-check of the progress page.

## Addendum 2026-12-09 (UTC-3): IOF table, CRI and CRA zero rate (#1368)

Read on 2026-12-09 from the compiled text of Decreto 6.306/2007
([d6306compilado.htm](https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2007/decreto/d6306compilado.htm))
and from Decreto 7.487/2011
([D7487.htm](https://www.planalto.gov.br/ccivil_03/_Ato2011-2014/2011/Decreto/D7487.htm)), for #1368.
On that date art. 32 §2º V and VI still gave CRA and CRI operations the zero rate, and the
Anexo had the 30 rows below. The Anexo row is transcribed as "day percentage", one pair per
row, in the table's own order. Decreto 7.487 was published in the DOU of 24.5.2011 (a
Tuesday); its art. 2º gives the §2º V and VI effect "para as aplicações contratadas a partir
do primeiro dia útil subsequente", which the rule files write as 2011-05-25. Lots bought
before that date have no regime in the rule files. The rule files keep research scenarios
out of the registry: `src/portfolio/tax_events.py` reads them only from a directory the
caller names, in `pesquisa` mode.

| Item                 | Quote                                                                                                                                                                                                                                                                                                                                     | Article                                  |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------- |
| IOF, caput           | "O IOF será cobrado à alíquota de um por cento ao dia sobre o valor do resgate, cessão ou repactuação, limitado ao rendimento da operação, em função do prazo, conforme tabela constante do Anexo"                                                                                                                                          | Decreto 6.306 art. 32 caput              |
| IOF, Anexo           | "Nº de dias / % LIMITE DO RENDIMENTO: 01 96; 02 93; 03 90; 04 86; 05 83; 06 80; 07 76; 08 73; 09 70; 10 66; 11 63; 12 60; 13 56; 14 53; 15 50; 16 46; 17 43; 18 40; 19 36; 20 33; 21 30; 22 26; 23 23; 24 20; 25 16; 26 13; 27 10; 28 06; 29 03; 30 00"                                                                                       | Decreto 6.306 Anexo                      |
| IOF zero, CRA        | "Ficam sujeitas à alíquota zero as operações, sem prejuízo do disposto no inciso III do § 1º: ... V - com Certificado de Direitos Creditórios do Agronegócio - CDCA, com Letra de Crédito do Agronegócio - LCA, e com Certificado de Recebíveis do Agronegócio - CRA, criados pelo art. 23 da Lei no 11.076, de 30 de dezembro de 2004"     | Decreto 6.306 art. 32 §2º V              |
| IOF zero, CRI        | "Ficam sujeitas à alíquota zero as operações, sem prejuízo do disposto no inciso III do § 1º: ... VI - com debêntures de que trata o art. 52 da Lei no 6.404, de 15 de dezembro de 1976, com Certificados de Recebíveis Imobiliários de que trata o art. 6o da Lei no 9.514, de 20 de novembro de 1997, e com Letras Financeiras de que trata o art. 37 da Lei no 12.249, de 11 de junho de 2010." | Decreto 6.306 art. 32 §2º VI             |
| Decreto 7.487, effect | "Este Decreto entra em vigor na data de sua publicação, produzindo efeitos em relação às alterações introduzidas no art. 32 do Decreto no 6.306, de 2007, para as aplicações contratadas a partir do primeiro dia útil subsequente à data da publicação deste ato. ... Este texto não substitui o publicado no DOU de 24.5.2011"                | Decreto 7.487/2011 art. 2º               |

## Addendum 2026-12-10 (UTC-3): PL 6.155/2026, a bill and not law (#1371)

**Status on 2026-12-10: PL 6.155/2026 is a bill, not law.** The Câmara approved it on
2026-12-09 (361 to 122, per #1371); it still goes to the Senate and to sanction, and its
text can change. Nothing in the rule registry changes: CRI and CRA of an individual keep
IOF zero and the IR exemption of Lei 11.033/2004, art. 3º, in the default mode, whatever
the reference date, including after 2027-01-01.

What the Câmara text says, according to press reports of 2026-12-09 and 2026-12-10 (the
official text was not read for this addendum; read it before promoting anything):

- IR of 5% withheld at source, for individuals, on the income of new LCI, LCA, CRI, CRA
  and LIG, from 2027-01-01.
- Titles issued and paid in (integralizados) by 2026-12-31 stay exempt until maturity,
  also when sold later on the secondary market.
- Still exempt: debêntures incentivadas and infrastructure funds, FII and Fiagro holdings
  of those titles within the legal requirements, LH, LCD, CPR, CDCA, CDA and WA.
- It replaces the IOF by decree announced on 2026-12-07 (#1368): no IOF scenario is kept
  for CRI and CRA.

**The cutoff date is disputed.** One report gives the exemption to titles "emitidos e
integralizados" by 2026-12-31; two others give it to titles issued before the
publication of the law. Only the sanctioned text settles it. The research scenario
models the first (issue date **and** integralização date by 2026-12-31) because the
issue asks for it; the other reading would move the cutoff to the date of publication.

| Item                         | Quote                                                                                                                                                                                                                                             | Source                                                                                                                                                  |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 5%, from 2027, cutoff 31/12  | "A cobrança começa em 1º de janeiro de 2027, com retenção de 5% na fonte, e vale para pessoas físicas. Pagam os rendimentos destes títulos, exceto os emitidos e integralizados (pagos pelo investidor) até 31 de dezembro de 2026"                  | [eixos](https://eixos.com.br/politica/congresso/camara-mantem-taxa-em-lci-e-lca-e-poupa-debentures-incentivadas-no-ajuste-fiscal/), read 2026-12-10      |
| Cutoff at publication        | "O texto preserva a isenção para papéis emitidos até a publicação da lei, inclusive no mercado secundário."                                                                                                                                         | [Agência Brasil](https://agenciabrasil.ebc.com.br/politica/noticia/2026-12/relator-exclui-taxacao-de-alta-renda-do-agro-de-pacote-fiscal), 2026-12-09 |
| Cutoff at publication        | "Proposta preserva a isenção para títulos e valores mobiliários emitidos antes da publicação da nova lei."                                                                                                                                          | [Times Brasil](https://timesbrasil.com.br/brasil/pl-fiscal-estabelecemos-5-de-ir-sobre-lcis-cris-lcas-e-cras-diz-cajado/), 2026-12-09                  |

**Superseded on 2026-12-25** (last addendum): the bill is now Lei 15.588/2026, its rules are in
the registry, and the research scenario was removed. The history below is kept.

**The research scenario.** `tests/fixtures/portfolio/tax_scenarios/pl_6155_2026/`
(`cri.yaml`, `cra.yaml`, `lci.yaml`, `lca.yaml`), schema `silo.tax_scenario/0.1`,
`hypothetical: true`, version "PL 6.155/2026, texto da Câmara de 09/12/2026". It lives
outside the registry, as #1368 requires, and `src/portfolio/tax_events.py` reads it only in
`pesquisa` mode from a directory the caller names. From 2027-01-01, for an individual: a
lot whose title was issued and paid in by 2026-12-31 is exempt; issued or paid in later, it
pays 5%. The paid-in date is a new lot field, `settlement_date`: the title's own
integralização, not the holder's purchase. A lot without it, when the issue date does not
already decide, is `condicional` and names the missing "data de integralização". IOF is
untouched. LIG is not covered: it has no rule file in the registry, and `resolve` needs one
for the instrument, so a LIG scenario would need a registry file first, which this bill
does not justify yet.

**Promotion (after sanction only).** Promote the scenario to `src/portfolio/rules/tax/`
(`cri.yaml`, `cra.yaml`, the LCI, LCA and LIG rules) with the article, quote and URL of the
law published in the DOU, and the cutoff the sanctioned text gives.

## Addendum 2026-12-10 (UTC-3): LIG, the rule in force and the PL 6.155/2026 scenario (#1373)

Read on 2026-12-10 from the text of Lei 13.097/2015 on planalto
([l13097.htm](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2015/lei/l13097.htm)),
a live fetch. Art. 90, I exempts from IR the income and capital gains of a LIG (Letra
Imobiliária Garantida) when the beneficiary is an individual resident in Brazil. Art. 168, V
puts art. 90 in force on the date of publication, and the page says the law was published in
the DOU of 20.1.2015, which `lig.yaml` writes as 2015-01-20. Planalto marks the references to
MP 1.303/2025 on art. 90 "Vigência encerrada" (the MP lapsed, section 4), so they change
nothing.

This takes LIG off the "not checked" list of section 6 for the IR of an individual only. Not
read: the IOF on LIG (Decreto 6.306/2007 was not searched for it), so `lig.yaml` has no IOF
regime and lists it under `not_verified`; and art. 90, II and its parágrafo único (residents
abroad, 15% in a country with favoured taxation), which the engine does not model. The
statement parser has no LIG `tipo`, so the per-line tax block routes no line to `lig.yaml`;
the per-lot resolution of `src/portfolio/tax_events.py` reads it.

With the registry file in place, the PL 6.155/2026 research scenario (addendum above) now
covers LIG too: `tests/fixtures/portfolio/tax_scenarios/pl_6155_2026/lig.yaml`, the same
regimes as LCI and LCA (exempt when issued and paid in by 2026-12-31, 5% otherwise,
`condicional` without the paid-in date), with the same press sources and the same caveat: a
bill, not law.

| Item              | Quote                                                                                                                                                                 | Article                     |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------- |
| LIG, IR exemption | "Ficam isentos de imposto sobre a renda os rendimentos e ganhos de capital produzidos pela LIG quando o beneficiário for: I - pessoa física residente no país"         | Lei 13.097/2015 art. 90, I  |
| Lei 13.097, force | "Esta Lei entra em vigor: ... V - a partir da data de sua publicação, em relação aos demais artigos. ... Este texto não substitui o publicado no D.O.U. de 20.1.2015." | Lei 13.097/2015 art. 168, V |

## Addendum 2026-12-11 (UTC-3): IOF of LCI and LIG (#1402)

Read on 2026-12-11 from the compiled text of Decreto 6.306/2007
([d6306compilado.htm](https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2007/decreto/d6306compilado.htm)),
its original text with the struck wordings
([d6306.htm](https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2007/decreto/d6306.htm)) and
Lei 13.097/2015 ([L13097](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2015/lei/l13097.htm)).

**LCI.** Art. 32 §1º I applies the caput (1% a day, limited by the Anexo) to "operações
realizadas no mercado de renda fixa", in the wording of Decreto 7.487/2011, whose art. 2º
(addendum of 2026-12-09) gives it effect for the aplicações contracted from 2011-05-25. The
§2º zero-rate list (I to VIII on that date) does not name the LCI. `lci.yaml` already named
the 30-day table as its IOF rule; it now has a versioned regime, `lci_iof_tabela_anexo`, for
lots acquired from 2011-05-25. Between Decreto 7.412/2010 and Decreto 7.487/2011 §1º I read
"às operações realizadas no mercado de renda fixa com títulos públicos federais, estaduais e
municipais" (struck text on d6306.htm). That window and the 2007 wording were not studied, so
a lot acquired before 2011-05-25 has no regime. The CMN minimum term of section 6 is still
not checked.

**LIG.** The compiled decree does not name the LIG: it is not in the §2º zero-rate list, and
no text read says whether LIG operations are of the "mercado de renda fixa" of §1º I. Lei
13.097 art. 63 calls the LIG "título de crédito nominativo, transferível e de livre
negociação" and sets no IOF rule. `lig.yaml` therefore keeps no IOF regime, and the gap
stays under `not_verified`.

| Item                     | Quote                                                                                                                                                                                                                                                                                  | Article                               |
| ------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------- |
| IOF, caput and §1º I     | "O IOF será cobrado à alíquota de um por cento ao dia sobre o valor do resgate, cessão ou repactuação, limitado ao rendimento da operação, em função do prazo, conforme tabela constante do Anexo. § 1o O disposto neste artigo aplica-se: I - às operações realizadas no mercado de renda fixa;" | Decreto 6.306 art. 32 caput e §1º I   |
| LIG, nature              | "A Letra Imobiliária Garantida - LIG é título de crédito nominativo, transferível e de livre negociação, garantido por Carteira de Ativos submetida ao regime fiduciário disciplinado na forma desta Lei."                                                                              | Lei 13.097/2015 art. 63               |

## Addendum 2026-12-25 (UTC-3): Lei 15.588/2026, 5% on LCI, LCA, CRI, CRA and LIG (#1371)

Read on 2026-12-25 from the official text on planalto.gov.br
([l15588.htm](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2026/lei/l15588.htm)), Lei 15.588 of 2026-12-15, and its
[rectification](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2026/ret/lei15588-26-ret.doc) of 2026-12-17, which only fixes "CO2" in the vehicle articles and
changes nothing below. The page's footer gives the DOU of 16.12.2026 and the rectification
names the DOU of 15/12/2026; no rule here depends on that date.

| Item | Quote | Article |
| --- | --- | --- |
| 5%, LCI | "Os rendimentos dos seguintes títulos e valores mobiliários auferidos por pessoas físicas ficam sujeitos ao Imposto de Renda Retido na Fonte - IRRF à alíquota de 5% (cinco por cento): ... I - a Letra de Crédito Imobiliário (LCI), de que tratam os arts. 12 a 17 da Lei nº 10.931, de 2 de agosto de 2004;" | Lei 15.588/2026 art. 36, I |
| 5%, CRI | "Os rendimentos dos seguintes títulos e valores mobiliários auferidos por pessoas físicas ficam sujeitos ao Imposto de Renda Retido na Fonte - IRRF à alíquota de 5% (cinco por cento): ... II - Certificado de Recebíveis Imobiliários (CRI), de que trata o art. 6º da Lei nº 9.514, de 20 de novembro de 1997;" | Lei 15.588/2026 art. 36, II |
| 5%, LCA and CRA | "Os rendimentos dos seguintes títulos e valores mobiliários auferidos por pessoas físicas ficam sujeitos ao Imposto de Renda Retido na Fonte - IRRF à alíquota de 5% (cinco por cento): ... III - a Letra de Crédito do Agronegócio (LCA) e o Certificado de Recebíveis do Agronegócio (CRA), de que tratam os arts. 1º e 23 da Lei nº 11.076, de 30 de dezembro de 2004; e" | Lei 15.588/2026 art. 36, III |
| 5%, LIG | "Os rendimentos dos seguintes títulos e valores mobiliários auferidos por pessoas físicas ficam sujeitos ao Imposto de Renda Retido na Fonte - IRRF à alíquota de 5% (cinco por cento): ... IV - a Letra Imobiliária Garantida (LIG), de que trata o art. 63 da Lei nº 13.097, de 19 de janeiro de 2015." | Lei 15.588/2026 art. 36, IV |
| FII and Fiagro | "Os rendimentos auferidos pelos Fundos de Investimento Imobiliário (FII) e pelos Fundos de Investimento nas Cadeias Produtivas Agroindustriais (Fiagro) em aplicações nos títulos de que trata este artigo sujeitam-se ao imposto de renda na fonte à alíquota de 5% (cinco por cento), de forma definitiva, afastado o disposto no caput e nos §§ 2º a 4º do art. 16-A da Lei nº 8.668, de 25 de junho de 1993, sem prejuízo do disposto no inciso III do art. 3º da Lei nº 11.033, de 21 de dezembro de 2004." | Lei 15.588/2026 art. 36, parágrafo único |
| The stock | "O disposto nos arts. 36 e 37 não se aplica aos títulos e valores mobiliários emitidos e integralizados até 31 de dezembro de 2026, que continuarão sendo regidos de acordo com as regras que lhes eram aplicáveis antes da sua produção de efeitos, inclusive se alienados posteriormente em mercado secundário." | Lei 15.588/2026 art. 38 |
| Effect | "Esta lei entra em vigor na data de sua publicação e produzirá efeitos: ... IV - a partir do dia 1° de janeiro de 2027, quanto ao disposto nas Seções I e II do Capítulo V" | Lei 15.588/2026 art. 40, IV |

Art. 37 rewrites Lei 11.033 art. 3º II to name only letras hipotecárias, and IV to name only
CDA, WA and CDCA. So the exemption of LCI, CRI, LCA and CRA ends for new titles.

**In the rule files** (`cri.yaml`, `cra.yaml`, `lci.yaml`, `lca.yaml`, `lig.yaml`), for an
individual, on a reference date from 2027-01-01:

- A title issued **and** paid in by 2026-12-31 stays exempt, also when sold or bought later
  on the secondary market (art. 38).
- A title issued **or** paid in from 2027-01-01 pays 5% at source (art. 36). One of the two
  dates is enough to decide it.
- Otherwise the result is `condicional` and names the missing date. The statement carries
  neither date, so a report line is "a conferir" from a 2027 position date. The application
  date is not used in their place.
- A reference date before 2027-01-01 gives the same result as before.

**Against the PL 6.155/2026 scenario:** the law's cutoff is "emitidos e integralizados até
31 de dezembro de 2026", not "until the publication of the law". Art. 36 taxes
"rendimentos" and does not amend Lei 13.097 art. 90, I, which exempts the LIG's income
**and capital gains**: no regime is claimed for the sale of a new LIG on the secondary market.
The bill reports said FII and Fiagro holdings stayed exempt; the law keeps the exemption of
their distributions (Lei 11.033 art. 3º III) but taxes at 5%, definitively, what a FII or
Fiagro earns on these titles (art. 36, parágrafo único; the art. 38 stock is out).

**Not implemented:** that FII and Fiagro charge (it needs its own issue). **Not read:** any
Receita Federal regulation of art. 36.
