# The third consolidation round: the cluster order, quiet adaptations, a category stratum, the read path

**Regime.** Working tree on `e7610c28`, 2026-12-06; the one data home read only (`PEGASUS_LAKE_READONLY=1`,
`max_download=0`); writers and fresh-home runs in scratch homes, removed after. Scripts and raw results:
`data/probes/consolidation3/`. Decision: ADR-0263.

## What a person meets

| Change | Call (held data unless said) | Before | After |
|---|---|---|---|
| a rows filter longer than the column is filed warns | SIH-RD AL 2019-03, `MUNIC_RES` `2704302` | 0 rows, silent | 0 rows and one warning naming the filed width (6); `270430` gives 4,061 rows, no warning |
| a period given as a list of consecutive years or months | `period=[2019, 2020, 2021]` | refused | read as the range; a list with a gap or mixed precision is refused by name |
| an adaptation that answers as asked is not warned | `field_rate("gdp", ...)`, national | two warnings ("effective period AC,AL,...") | none; still in `report.adaptations` |
| a cube stratum by declared category | `cube` SIH-RD AL 2019, `{"category": "sex", "of": "SEXO"}` | filed codes `1`: 65,818, `3`: 111,862 | `M`: 65,818, `F`: 111,862 (or `1`/`2` with `codes`); SIM-DO `0`: 6 becomes null; totals unchanged (177,680; 20,287) |
| the fetch scheduler wakes when a path ends | first `query` on a fresh home, real FTP, SIH-RD AL 2023-01 | 16.1 s | 13.2 s, 14,340 rows both; the second query 0.5 s |

## The cluster order (`persist/cluster.py`, rule 3)

An event dataset is ordered by publication first, then by its low-cardinality columns.

| Measured on SIA-PA | File order | Cardinality alone (rule 2) | Publication first (rule 3) |
|---|---|---|---|
| AC 2016, 827,701 rows, 12 publications: bytes | 6.33 MiB | 4.47 MiB | 4.68 MiB |
| AL 2016, 4,158,109 rows, 4 row groups: bytes | | 24.7 MiB (held) | 27.0 MiB (scratch, default dictionary: an upper bound) |
| AL 2016: row groups a month's read touches | | 4 of 4 | 1 or 2 of 4 |

Five per cent more bytes buy a month's read that prunes. Files already closed re-sort at their next re-encode (the
stamped order differs); none was re-encoded in the one home.

## Live

`scripts/live.py`, scratch home, real FTP, artifact `data/probes/live/round3-a`: metadata 31.7 s; `sih_rd` 10.6 s
(14,340 rows, 61 columns labelled); `sia_pa` 14.0 s (95,414); `cnes_st` 9.6 s; `sim_do` 12.2 s (23,122). All ok.

## The patterns

Each of the 23 capability patterns carries a `witness:` line it must match. `treat-a-missing-value-as-zero` now
matches `pc.fill_null(x, 0)`: seven Arrow hits read, all masked sums or counts (five files `not_the_job`, each with
its reason). 29 `COALESCE(x, 0)` lines read: counts, sort keys and sums, except `sources/anac_air.py:213` (a blank
passenger count summed as 0) and `intake.py:533` (a row with no year lands in partition `year=0`); both left, in
`STATUS.md`.

## Decode, linkage levels, rates (commit `087f4db6`, each against `e7610c28`, a fresh process each)

| Call | Rows | Seconds before / after | Peak MiB before / after | Equal |
|---|---|---|---|---|
| decode SIA-PA PASP2303c (124 to 1,549 MiB) | 4,092,456 | 13.8 / 8.6 | 1,729 / 308 | yes, 63 batches |
| decode SIM-DO DOSP2021 | 431,616 | 2.6 / 2.2 | 290 / 251 | yes |
| every held DBC/DBF under 30 MB (313 cp850, 66 cp1252, 2 latin-1) | 451 files | | | 451 of 451: schema, values, nulls, warnings |
| link SIH deaths to SIM, BA 2019, probabilistic | 28,566 pairs | 51.5 / 44.6 (levels 24.7 / 9.4, profiled) | 3,839 / 3,347 | pairs as a set, summary |
| the same, RR, deterministic | 1,190 pairs | 24.2 / 11.6 | 3,642 / 3,118 | pairs as a set, summary |
| `age_standardised_rates` SIM-DO SP 2019 by municipality | 306,190 | 5.6 / 2.3 | | bit-identical, 646 rows |
| the same over the country; the `brazil2022` standard | | 11.7 / 0.17; 11.6 / 0.30 | | bit-identical |
| `indirect_standardised` SP by sex | 306,190 | 3.1 / 1.5 | | bit-identical, 5,571 rows |

The chunked inflate is byte-identical at windows of 8 KiB, 64 KiB + 1 and 1 MiB; a truncated stream still raises
`DbcStreamError`. The pairs of a link come in no fixed order (two runs of the old code differ too), so they are
compared as sets. The link still peaks above 3 GB for one small state: the memory is not in the levels, and most
probabilistic time is `linkage/probabilistic._distributions_stream` (`STATUS.md`). Times were taken with another
measurement on the machine and are relative.

## The read path: labels as dictionaries (commit `381b82d6`, each against `e7610c28`, a fresh process each)

A label column and a rendered cell are `dictionary<int32, string>` in `readable` and `analysis`; `codes` is
unchanged. Every result, decoded, equals the old one column by column, the render report included.

| Call | Rows | analysis, s / peak MiB | readable, s / peak MiB | Dictionary columns |
|---|---|---|---|---|
| SIH-RD AL 2019 | 177,680 | 19.3 / 1,429 to 13.4 / 1,043 | 11.3 / 1,538 to 15.2 / 1,055 | 69 |
| SIA-PA BA 2016-03 | 1,521,703 | 13.7 / 6,521 to 14.3 / 3,527 | 17.0 / 6,550 to 13.2 / 3,529 | 46 |
| SIM-DO SP 2019 | 306,190 | 5.8 / 1,143 to 4.8 / 932 | 7.4 / 1,226 to 5.5 / 951 | 59 |
| SIH-RD SP 2019-01 to 04, machine quiet | 854,280 | 15.3 / 4,805 to 13.2 / 2,679 | 17.4 / 4,865 to 14.3 / 2,707 | |
| SIH-RD SP 2019 | 2,606,482 | 28.7 / 5,834 (old: 9,222 MiB) | 35.2 / 5,864 (old: killed) | |

The first three rows were timed with the suite running. Memory falls by about 45% where labels dominate; time
barely moves: what is left is codelist selection and per-group lookups, about 12 s over a year's twelve groups.
The fixed costs the earlier profile named are first-call costs of a fresh process (the same query twice in one
process: 7.6 s, then 0.8 s); of those, `municipal_codelists` fell from 0.96 to 0.13 s and the label runs are built
once per selection of validity windows, not per month (301 rebuilds in a state-year).

On the merged tree with this round's other changes: SIH-RD AL 2019 analysis, 177,680 rows, 12.0 s, 1,035 MiB;
`SEXO_label` Feminino 111,862, Masculino 65,818 (the cube's counts above); pandas reads a label as a category;
`age_standardised_rates` on SIM-DO AL 2019 reads its labelled input.

## Guards that fail when the rule is broken (commit `aca000ac`)

`tests/test_guard_principles.py`, 14 tests, 3 s, run by check K-guards. Each was run under a mutation of the source
and seen to fail, then to pass on the restored file.

| Rule | Mutations that now fail |
|---|---|
| a column one generation lacks raises by default | `retrieve.py` null-fills always |
| a stored label never answers | `view.py` passes the stored label through; the stored label wins over the joined one |
| the raw value is kept | the code column overwritten by its label; `_raw` dropped, or filled from the typed value |
| sentinels per field (date, money, numeric, L, D, string) | a global `9`; `99`/`9999` nulled before the cast; declared sentinels ignored in a branch |
| lake writes are staged | a partition written unstaged; staging left after a failure; the old tree left after a swap; publish copies |
| an aggregate stores sums, counts and null | non-sum states filled with 0.0; a finished mean stored; an unobserved extreme stored as infinity |
| an identifier passes through | the string branch trims; upper-cases |

Not covered: the missing column through `query()` (through `fetch` only); identifiers in linkage, `view.py` and
`labelpack.py`; the `replace=False` lake write other than through `publish`. No defect in `src/` was exposed.

The suite after the round: 1,674 passed, 30 skipped, 0 failed on the merged tree, and the 14 guard tests after their merge.

## Typed analysis answers (ADR-0264; working tree on `d018bbcb`)

`present="analysis"` against `present="codes"` on the same held data, each typed column's sum and null count
compared with `to_number` of the text as filed.

| Call | Rows | Columns now numbers | Sums and nulls | Cells lost |
|---|---|---|---|---|
| SIH-RD AL 2019 | 177,680 | 36 (`VAL_TOT` float64, sum 204,786,689.26; `IDADE`, `DIAS_PERM` int64) | equal | 0 |
| CNES-ST AL 2019-12 | 3,591 | 55 (`QTLEITP1` and the other counts) | equal | 0 |
| SIA-PA AC 2016-03 | 65,848 | 8 (`PA_VALPRO`, `PA_VALAPR` and the other values) | equal | 0 |
| SIM-DO AL 2019, SINASC-DN AL 2019 | 20,287; 49,803 | 0: their files declare every field as text | | |

`MORTE`, `SEXO`, `MUNIC_RES`, `N_AIH`, `CEP` stay text. The link that reads its roles through the analysis form
(`sih_deaths_to_sim`, RR 2019, deterministic) gives the same 1,190 pairs. The whole suite passes on it (run to the first failure; none).
