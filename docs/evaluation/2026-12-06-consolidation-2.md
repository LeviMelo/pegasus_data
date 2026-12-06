# The second consolidation round: paid debts against the old answers, the guard audit, the read path profiled

**Regime.** Working tree on `abdc0b13`, 2026-12-06; the one data home read only (`PEGASUS_LAKE_READONLY=1`,
`max_download=0`); writers exercised in scratch folders. Scripts and raw results:
`data/probes/consolidation2/` (copied from the session's scratch). Decision: ADR-0262.

## Each changed answer against what it replaced

| Change | Compared on | Result |
|---|---|---|
| `geography.six_of` / `six_array` | the pack's 5,571 municipalities; 4,498,127 held field rows | all seven digits; equal to the old slice |
| cube population through `modelled_manifest`, distinct places placed once | 2020 and 2021 against a direct DuckDB sum | 11,140 cells, largest relative difference 0.0; 2020 total 209,164,889. Before: the process was killed loading 219,402,300 rows |
| `persist.parquet.dataset` (no pre-buffering) | filtered read of the population account, one and two years | peak 3,818 MiB to 458 MiB; 1.1 to 1.4 s both |
| the same, on the lake | SIH-RD SP 2019 to 2021, 7,248,067 rows | 9.2 to 9.7 s and 2,491 to 2,509 MiB either way |
| `write_if_absent`, `write_atomic` | a blob put twice, the seed installed twice (122 tables, 220 MiB), a lost race, a re-encode | second write is a no-op, the loser keeps the winner's file, the re-encoded table is equal |
| `staging.move_in` | a file into a new folder, onto an existing file, a folder into place, a missing source | moved; replaced; moved; raises and leaves nothing behind |
| `field_rate` keeps a value whose status is `ok` or `value` | `field_rate("gdp", 2019 to 2021)` | 0 rows, 8.1 s, 7,262 MiB before; 16,710 rows, 2.2 s, 770 MiB. The 2020 numerators sum to 7,609,597,008 thousand BRL, IBGE's national GDP of 2020 (R$ 7.6096 trillion); population 209,164,889 |
| the linkage role cache under the work folder when the lake is read-only | `link("sih_deaths_to_sim", 2019, RR, deterministic)` twice, read-only lake, scratch work folder | 1,190 pairs both; 20.8 s then 11.5 s (the nation's SIM-DO table, 44.8 MiB, kept once); before, the write was refused and each link rebuilt it |
| aggregate identities | no curation spec declares a minimum or maximum today | nothing to compare; the old fill returned 0 for an extreme of nothing |

The suite after the round: 1,674 passed, 30 skipped, 0 failed; the 890 linkage and field tests again after the last two fixes.

## The guards, audited by mutation

An agent broke each principle's rule in the code and ran its guard, and reworded each forbidden line.

- 6 of 21 guards fail when the rule is broken; 15 pass part or all of the breakage.
- 53 of 55 reworded lines pass their pattern. Hence `imports:` (ADR-0262) for the eight jobs a library does.
- Tests to strengthen, in order of the meaning at stake: a column absent over two generations, a stored label that
  differs from the pack's, the raw value kept beside a typed one, every type branch of the sentinels, a lake write
  that fails midway, an aggregate's stored columns, an identifier byte-identical after normalising.

## The read and write paths, profiled

| Call (held data) | Rows | Seconds | Peak |
|---|---|---|---|
| `query` SIH-RD SP 2019, readable | 2,606,482 | killed | |
| the same, analysis / codes | 2,606,482 | 20.7 / 3.7 | 9,222 / 4,668 MiB |
| `query` SIA-PA BA 2016-03, readable / codes | 1,521,703 | 16.6 / 6.6 | 6,427 / 2,956 MiB |
| `field_rate("gdp", 2019 to 2021)`, before the fix above | 0 | 8.1 | 7,262 MiB |
| decode the largest DBC (124 MiB, 4,092,456 rows) | | 15.7 | 1,729 MiB |
| link SIH deaths to SIM, BA 2019, deterministic / probabilistic | | 14.8 / 43.4 | 3.4 GB |

What costs, by size: label cells built as one string per row (`lookups.expand`); a month's read of SIA-PA scans the
year (the cluster order omits the month); `_row` and `_ingested_at` are 53% of a SIA-PA file; the DBC inflate holds
the whole DBF; fixed
costs of 2 to 3 s per query that nothing memoises. An analysis answer gives 184 of 188 SIH-RD columns as text,
because typing waits on catalog profiles this home does not hold while the roles already declare the kinds. These
are the next round's work (`STATUS.md`).
