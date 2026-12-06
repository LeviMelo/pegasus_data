# ADR-0266: An intake unit lands under the state its declaration names
**Status:** active
**Date:** 2026-12-06
**Binds:** `src/pegasus_data/intake.py`, `src/pegasus_data/curation/intake.yml`, `src/pegasus_data/persist/lake.py`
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

**Amended 2026-12-06 (what was left open).** A source declares `state_parts {axis value: state}` for a value that
is part of a state (the census 2010 `SP1` and `SP2_RM` land under `uf=SP`, each unit keeping its own part files);
an API source's `across` values place its units as a file source's do; a unit no longer declared is placed by the
`across` values its key ends with, and a part under `BR` whose key cannot place it refuses the landing before
anything moves. None of these is in a unit's fingerprint: held units are moved, not read again. The catalog is
opened once before any unit of a source lands (two units opening a fresh catalog at once left a part with no
catalog row, 3 of 16 runs).

Records a source gives no year are in the partition `year=0` (`persist.lake.UNKNOWN_YEAR`), which is no year: a
period never selects it, a read with no period returns its rows with a null `year`, and a period's report says such
records exist. Homes keep their folders; only reads change. Evidence:
`docs/evaluation/2026-12-06-consolidation-5.md`.

**What would reverse it.** A source whose `uf` axis is not the state of the file's records.

**Amended 2026-12-06 (the home's migration).** A file kept for several datasets (the origin's `store`: the 2010
census archives) is one publication per dataset, `<file>#of=<SERIES>#year=<year>`: under the file's bare path each
dataset's registration replaced the others' rows, and only the last answered by state
(`docs/evaluation/2026-12-06-home-migrations.md`).
