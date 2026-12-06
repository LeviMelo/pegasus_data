# ADR-0266: An intake unit lands under the state its declaration names
**Status:** active
**Date:** 2026-12-06
**Binds:** `src/pegasus_data/intake.py`, `src/pegasus_data/curation/intake.yml`
**Rests on:** PRIN-data-facts-are-declared, PRIN-period-geography-select-publications

**Context.** Every intake unit landed in the lake partition `uf=BR`, including the units of a source published one
file per state (ANS TISS, SIOPS, the 2010 census samples). The state was only in the file name:
`query(geography="AL")` refused those datasets, and nothing pruned by state.

**Decision.** A unit whose `across` declares the axis `uf` lands under `uf=<state>`: the abbreviation, or IBGE's
two-digit code turned into it; a value that names no state lands under `uf=NA`; a unit without the axis stays
`uf=BR`. The publication (`file_facts.geo_code`), the lake partition and the family's coverage record the same
place, so the planner treats an intake source as it treats a per-state DATASUS dataset, with no rule of its own.

A home never holds a dataset's units under `BR` and under states at once: the one-reading rule would take `BR` for
the national file and drop the states (reproduced: 75 of 177 rows). Units held under `uf=BR` are therefore moved
before anything lands (`build_source`, a single unit's `_commit`) or on request (`pegasus-data intake-register`). A
move renames folders and rewrites catalog rows; no file's content changes and nothing is downloaded. Until a home
runs it, the home reads as before.

**Evidence.** `docs/evaluation/2026-12-06-consolidation-4.md`: `siops_municipal` 2020, AL and SE, landed by the
old code, the new code, and the old then moved: 177 rows in each, every cell equal except the publication's state;
`geography="AL"` reads one file, 102 rows.

**Rejected.** The place in the unit's fingerprint (every unit out of date, gigabytes re-derived to change folders);
teaching the one-reading rule that an intake `BR` is not a national file (the mixed state stays possible, and the
rule is shared with DATASUS); keeping old `BR` parts readable beside state parts (the rule drops the states).

**Left open.** The census 2010 values `SP1` and `SP2_RM` name no state and land under `NA` (a declaration tying
them to SP is needed); the API sources (`siops_subfunction`, `siconfi_dca_functions`) build units without their
axes and stay under `BR`; a part held under `BR` for a unit no longer declared is not moved.

**What would reverse it.** A source whose `uf` axis is not the state of the file's records.
