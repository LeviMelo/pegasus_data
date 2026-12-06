# 2026-12-06: the consolidation, each moved copy against the code it replaced

**Regime.** Working tree on 66b6c2fb (committed as the consolidation commit, ADR-0261); old functions loaded from
`git show HEAD:<path>` and run beside the new on the same real inputs. Sources read from copies of the files the one
home holds, in scratch homes removed afterwards; the one home was read, never written. Live record:
`data/probes/live/consolidation-core-20261206/`.

**What was counted and why.** A moved copy must answer as the copy did; the thing that matters is equality of the
outputs on real inputs, and where a publisher prints a total, that total.

| job | inputs | result |
|---|---|---|
| period | 510 catalog periods, 87k era combinations | 0 mismatches |
| number | 2,646 roles' missing codes; 4,110 intake SQL cases; ANAC registers (496 public, 3,898 private) | identical; 37 coordinates change spelling only (`.597` to `0.597`) |
| archive | 66 zips, 132 header reads (same range requests); SIGTAP 202611 (5,068 procedures = `tb_procedimento.txt`); CNEFE RR 260,515 rows = the CSV's lines; arranjos `.mdb` same SHA-256 | equal |
| spreadsheet | REGIC pairs 65,638 = published; centrality 5,386 = published; tract dictionary 1,115 variables; weighting areas 14,270 per table, 468,097 tracts; TUSS mapping 6,919 rows | equal |
| bands | 157,446 Census 2010 persons (AC, RR) with NaN, -1, 79.9, 80, 130; 5,570 municipal populations; SINASC 2019 births of 5,583 municipalities; 5,344 ANS label forms | identical |
| area | `area_km2` sums to 8,510,417.2 km² (Brazil's area) | equal |
| swap, memory, HTTP, hash | same swap points and 15 tries 2 s apart; the S3 mirror | identical |
| live | `sim_do`, `cnes_st`, `fetch_sih`, fresh scratch home | ok, row counts as in earlier runs |

Four outputs differ and are accepted (ADR-0261): sex labels `M`/`F`, `Mas`/`Fem` now decode in `rates`;
`erroebloqueio.xlsx` reads 639 rows where the old reader gave 0; two of 749,970 labels fold differently; an absent
mirror file raises `SourceAbsent`.

**Checks.** `arch.py check .`: 0 failures (K-docs, K-layers, K-guards pass). `devgraph.py check .`: 0 findings.
Two tests broken at 66b6c2fb by ADR-0253 (`view._tokenize` removed) were ported to `lookups.split_cells`.
