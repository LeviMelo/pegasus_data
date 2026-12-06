# The fourth consolidation round: blanks that were zeros, an analysis answer typed from the roles, the year read

**Regime.** Working tree on `c77058d9`, 2026-12-06; the one data home read only (`PEGASUS_LAKE_READONLY=1`,
`max_download=0`); the air-graph build in a scratch root, removed after. Scripts and raw results:
`data/probes/consolidation4/`. Decision: ADR-0264, amended.

## The air graph: a blank count is not zero (`sources/anac_air.py`)

ANAC leaves a leg's passengers or departures blank when the carrier did not report them; the build wrote 0.

| Held file (ANAC basic data) | Count |
|---|---|
| legs with passengers blank (paid and free always blank together) | 40,347 |
| legs with departures blank | 238,670 |
| of those, legs that carried passengers | 162,341 (64.8 million passengers) |

| Scratch build | Before | After |
|---|---|---|
| edges with `flights` 0 | 74,503 | 0 |
| edges with `flights` null | 0 | 74,346 |
| edges with `weight` null | 0 | 4,357 |
| paid passengers 2022 against ANAC's Anuário | within 0.04% | within 0.035% |

ANAC had published a newer file than the home holds, so the two builds differ by data as well; the zeros do not.
The report counts `legs_without_a_count` and `edges_without_a_count`. The graph in the home is the old one until it is
rebuilt there.

## An analysis answer typed from the roles (`_query_engine/executor.py`)

The header types a column the file declares numeric. SIM-DO and SINASC-DN file everything as text, so the roles
type them: a measure becomes float64 with its declared missing codes and anything outside its declared domain
null, a date becomes date32 where every chunk is a day layout. `<name>_raw` keeps the text of any written cell that became null.

| Dataset, AL 2019 | Dates | Numbers | Cells written and not read |
|---|---|---|---|
| SIM-DO | 11 | 9 | 0 dates; `_raw` beside `QTDFILVIVO`, `QTDFILMORT`, `SEMAGESTAC` (99 is outside `[0, 98]`; gestation now 0 to 42 weeks) |
| SINASC-DN | 6 | 14 | `_raw` beside `APGAR1`, `APGAR5`, `QTDPARTNOR`, `IDADEPAI`, `CONSPRENAT` (declared missing codes and domains) |
| SIH-RD (2019-03) | `NASC`, `DT_INTER`, `DT_SAIDA` | 35 | 0 |

`codes` and `readable` are unchanged; the RR 2019 SIH to SIM link keeps its 1,190 pairs; 391 tests of the read path
pass.

## The year read

SIH-RD AL 2019 warm, 7.4 s: 12 month groups by 120 columns, each column asking the curation and the catalog again.
`semantics.relations.relations_for` is memoised on the catalog and `view._declared_code_windows` on the curation
epoch. Answers equal to the code before on SIH-RD AL 2019, SIA-PA AC 2016 and SIM-DO AL 2019 (`Table.equals`);
SIH-RD year 7.7 s to 6.0 s in one process (noisy). The lever left is rendering once per family and validity
window instead of once per month.

## The guards, and three defects they exposed

Twenty more tests in `tests/test_guard_principles.py` (35 in all), each failed under the mutation the audit named
and passed after it was undone: source conflicts inside one batch, the period through `query()`, published weeks,
the merge of stored cells, the number reader, a label by its validity window, identifiers out of labels (pack and
read), a blob never rewritten, the decode door, an appending lake write, any file written into the package, the
reference warehouse rebuilt. Writing them exposed three defects, fixed here:

| Defect | Before | After |
|---|---|---|
| `query()` over fetched years, a column the year's generations lack and another year's carries | `MissingColumnError` | null for that year, in `report.structural_absence` |
| a rows filter on a column one generation lacks | that generation's rows dropped, reported as "null here", no warning of its own | left out, named `<column> (row filter)` in the report and the metadata, a warning that the answer is short; raises when no generation in play files it (`tests/test_guard_filters.py`) |
| a published week (`SEM_NOT`) whose profile typed it a date | parsed to null, the text only in `SEM_NOT_raw` | kept as filed |

The principle's text said a filter on such a column raises; the code leaves the generation out by decision (a
residence filter on SIM-DOFET 1995), so the text now says what is done.

## The declared widths, read by path (`_query_engine/coverage.py`)

Choosing a year's one reading (national file or states) decoded the widths of every file of the catalog: 160,000
JSON documents kept for the life of the store. They are now read for the paths asked.

| Six national plans in one process (SIM-DO 2019, 2012, 2009; SINASC-DN 2010, 2019; SIH-RD 2019) | Before | After |
|---|---|---|
| seconds | 19.4 | 1.5 |
| resident memory | 1,004 MiB | 161 MiB |
| each plan's text | | identical (2009 and 2012 are years the widths decide) |

## Linkage memory and the probabilistic pass (`linkage/`)

One fresh process per call, held data, pairs compared as a set and the whole summary to 1e-12: equal.

| Call | Pairs | Seconds | Peak MiB |
|---|---|---|---|
| RR 2019 deterministic | 1,190 | 25.5 to 13.3 | 3,004 to 1,854 |
| RR 2019 probabilistic | 1,227 | 43.7 to 20.1 | 3,174 to 2,143 |
| BA 2019 deterministic | 27,169 | 20.8 to 18.1 | 3,111 to 1,960 |
| BA 2019 probabilistic | 28,566 | 57.3 to 34.9 | 3,343 to 2,076 |

The provenance columns leave once `_id` is computed; duplicates are numbered only among keys that repeat;
`validate` copies the linked records, not each side; the random pairs' modulus is unsigned (DuckDB computed it in
HUGEINT, 60 times slower; the 10 million pairs are the same); a comparison's level is computed once per distinct
combination in a batch. These figures were taken before the widths change above. With it, on `0dfc254e`
(`link_probe.py`, one fresh process each, the partner's role table cached, pairs as above):

| Call | Seconds | Peak MiB |
|---|---|---|
| RR 2019 deterministic | 11.3 | 1,003 |
| RR 2019 probabilistic | 21.2 | 1,215 |
| BA 2019 deterministic | 18.5 | 1,076 |
| BA 2019 probabilistic | 40.2 | 1,291 |

## An intake unit published per state lands under its state (`intake.py`)

Real data, `siops_municipal` 2020, AL and SE, scratch homes:

| Home | Partitions | No state | `AL` | `SE` |
|---|---|---|---|---|
| landed by the code before | `BR`: 102 + 75 | 177 rows | refused | refused |
| landed now | `AL`: 102, `SE`: 75 | 177 | 102, 1 file | 75, 1 file |
| old home after `intake-register` (2 units moved) | `AL`: 102, `SE`: 75 | 177 | 102 | 75 |

Every cell equal between the homes except the publication's state. A home never holds both: the one-reading rule
would read `BR` alone and drop the states (reproduced: 75 of 177 rows), so held units move before anything lands.
