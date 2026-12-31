# August 2026 bank NAV comparison

The [pilot](blc5-pilot.md) remains on HOLD. The comparison reads two local
ZIPs and optional private exports. It opens no database or network connection.
Keep the inputs, results and operator records outside Git.

## Inputs

Use the [bank ZIP](blc5-acceptance.md) containing `cda_fi_BLC_5_202608.csv`
and the [daily ZIP](fi-daily-revisions.md)
containing `inf_diario_fi_202608.csv`. The SHA-256 pins in
[`blc5_nav.py`](../../../src/store/blc5_nav.py) identify the accepted bytes.
Keep later editions separate. A changed ZIP stops this comparison before
decompression. Neither a ZIP timestamp nor a reporting date proves publication.

For the before/after check, use complete exports from the same read-only
snapshot. Save UTF-8, comma-separated CSV with the exact headers below. Keep
identifiers as text including leading zeros, dates in YYYY-MM-DD and BRL as
decimal numbers with a dot. Preserve all decimal places, including 12 for
quotas. In the holder-level exports exclude every ETF registry match from
the FI daily selection, including inactive entries.

| File | Header | Scope |
| --- | --- | --- |
| `daily.csv` | `cnpj,id_subclasse,dt_comptc,vl_patrim_liq` | Bank holders only. One latest non-null August NAV per holder and subclass, including blank subclasses. Omit keys with no such report. |
| `facts.csv` | `cnpj,pl` | Left join all 3,119 bank holders to `fact_fund_monthly` for `entity_type = 'fi'`, `period = '2026-08-01'`. Export `vl_patrim_liq` as `pl`, blank for missing. |
| `etfs.csv` | `cnpj` | Registry matches for these holders. A header alone records no matches. |
| `august.csv` | `cnpj,dt_comptc,id_subclasse,tp_fundo,vl_total,vl_quota,vl_patrim_liq,captc_dia,resg_dia,nr_cotst,raw_id_subclasse` | Entire August daily projection. Include funds outside block 5, ETFs, null measurements and blank subclass keys. |

For `--month-before`, project `raw->>'ID_SUBCLASSE'` as `raw_id_subclasse`.
Leave missing values empty. Sort by `cnpj COLLATE "C", dt_comptc,
id_subclasse COLLATE "C"`. Use bounded, indexed reads using the same
snapshot and validate their coverage independently. The comparison checks
the listed source fields. Confirm that no other residual fields are present.
It does not compare row IDs or ingestion timestamps. Preserve the original
revision separately.

Run from the checkout, replacing the paths with private locations. The output
directory must be new and its parent must exist.

```bash
python -m scripts.blc5_nav_preview \
  --bank-archive "$PRIVATE/cda_fi_202608.zip" \
  --daily-archive "$PRIVATE/inf_diario_fi_202608.zip" \
  --daily-before "$PRIVATE/daily.csv" --facts-before "$PRIVATE/facts.csv" \
  --etfs-before "$PRIVATE/etfs.csv" --month-before "$PRIVATE/august.csv" \
  --output "$PRIVATE/comparison"
```

The two archives alone reproduce the independent evidence. The whole-month
input can also supply the daily holder comparison. If both daily inputs are
present their latest non-null keys must agree exactly. Omitting a source
leaves the corresponding checks unverified. An export's
digest pins what was supplied. It cannot establish completeness, collection
time or whether a different revision has since arrived.

## Reading the files

- `subclasses.csv` compares the union of the stored and filed last non-null
  keys. A shared key can change date, value or both. A stored-only blank
  must be absent from the complete replacement to count as superseded. A
  report before month-end is valid. The comparison takes the class label
  over its legacy duplicate on the same day before finding the last NAV.
- `holders.csv` sums the subclass NAVs and compares that result with the
  monthly fact and the independent archive. It counts every bank lot and
  keeps gross BRL unchanged. Weights are 100 × gross / NAV before any API
  rounding. Missing and nonpositive NAVs leave the weight blank and
  weights above 100% remain uncapped. Changes are archive minus baseline.
- With `--month-before`, `daily_changes.csv` lists every stored-only,
  archive-only or changed day key. A surviving key carries both values and
  a list of changed fields. The raw subclass label can explain an older
  mapping. The typed key remains the comparison key. Review the entire
  file, including rows with `bank_holder=False`.
- `summary.json` is written last. Verify every listed CSV digest. Compare
  `fact_to_daily` to detect stale facts, then `daily_to_archive` and
  `fact_to_archive` to measure revision effects. `before_minus_after_brl`
  measures excess NAV only where both amounts exist. Weight changes use
  48 significant decimal digits and are defined only for two positive NAVs.

The pilot checks the independently pinned `nav_sha256` and `subclass_sha256`
inside its transaction alongside the approved daily revision ID. Both digests
bind the month and both ZIP hashes. The first covers every holder, lot count,
gross amount and exact NAV including nulls. The second covers each last
non-null subclass, date and amount. A matching exception count alone cannot
verify either population.

Counts at the day level differ from month-end counts. Check
`daily_changes.keys` against the two input counts and inspect whole-fund
and whole-date losses. This comparison cannot reconstruct missing historical
editions, repair the landing table, refresh facts, or authorize any write.
