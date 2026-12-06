# The fifth consolidation round: the year read's shared decisions, where every intake unit lands, records with no year

**Regime.** Working tree on `47cf7e5f` plus this commit, 2026-12-06; the one data home read only
(`PEGASUS_LAKE_READONLY=1`, `max_download=0`); every landing in scratch homes, removed after. Scripts:
`data/probes/consolidation5/`. Decisions: ADR-0266 amended; ADR-0097 and ADR-0185 completed, not changed.

## The year read (`lookups.py`, `view.py`, `render_groups.py`)

A read's month groups are still rendered apart (a codelist is chosen on each group's own values, and the report
names each month); what they share is now worked out once per read: a reference table's file version, the window a
month falls in, and the registry join of `_label_via`, which re-hashed 692,004 rows for each of twelve groups.

| Read (fresh process, default presentation) | Rows | Warm seconds before | After |
|---|---|---|---|
| SIH-RD AL 2019 | 177,680 | 5.4 to 6.6 | 4.3 to 5.0 |
| CNES-ST AL 2019 | 42,341 | 5.4 to 7.3 | 3.4 to 4.8 |
| SIA-PA AC 2016 | 827,701 | 7.2 to 9.9 | 5.6 to 7.8 |
| SIM-DO AL 2019 | 20,287 | 0.44 to 1.04 | 0.42 to 0.54 |

Under the profiler the SIH-RD year went from 8.70 s to 4.29 s (`_label_via` 1.94 s to 0.25 s, `nt.stat` 12,537
calls to 2,573). Peak memory within run-to-run noise. The machine was shared, so the ranges are wide.

Equal to the code before (`Table.equals` with metadata, and the whole report): 21 of 21, seven reads in `readable`,
`codes` and `analysis`: the four above, SIH-RD AL 2019-03, SINASC-DN AL 2019, and SIM-DOFET 1995 to 1996, which
crosses a codelist window (`TIPOVIOL` 1 is Homicídio in 1995 and Acidente in 1996, in both codes). The year's 45
per-month fallback warnings are the same.

## Where an intake unit lands (`intake.py`, ADR-0266 amended)

| Case | Real data, scratch homes | Before | After |
|---|---|---|---|
| a value that is part of a state (`state_parts`) | `census2010_domicilios`, RR and AP forced into one state | | two units in one folder, both read (34,649 rows); re-landing one keeps the other; with the real declaration RR 16,314 and AP 18,335, the unfiltered table equal cell for cell |
| an API source's units | `siops_subfunction` 2020, AL and SE | `uf=BR`, 2,655 rows, `geography="AL"` refused | AL 1,530, SE 1,125, sum of `VL_COLUNA9` 9,097,557,212.84 both ways; `"AL"` reads one file |
| a unit no longer declared, held under `BR` | `siops_municipal` 2019 to 2020 landed by the old code, span cut to 2020 | the mixed state drops state parts | 4 units moved, 354 rows unfiltered, nothing dropped; a part whose key cannot place it refuses before anything moves |
| two units landing at once on a fresh home | `siops_municipal` 2020, AL and SE | 3 of 16 runs failed ("database is locked"), a part with no catalog row | 12 of 12 clean: the catalog is opened once before any unit lands |

The SP census files (137 and 67 MB) were not downloaded: a listing of the four census sources places `SP1` and
`SP2_RM` under SP, 27 places in all.

## Records with no year (`persist/lake.py`, `_query_engine/readplan.py`, `persist/duck.py`)

Partition `year=0` holds the records a source gives no year (`UNKNOWN_YEAR`). It is no year: a period never selects
it, a read with no period returns its rows with `year` null, and a period's report now says such records exist.

| `yellow_fever_humans`, `Lake.read` | Before | After |
|---|---|---|
| no period | 2,912 rows, the undated one `year=0` | 2,912, the undated one `year` null |
| `years=[2018]` | 1,308 | 1,308, and the note "1 partition(s) hold records with no year" |
| `years=[0]` | 1 row | none |

A home needs nothing: the folders stay, the reads change.

## Not reproduced

The catalog's first open is now one at a time in a process (`catalog/store.py`). Eight threads opening one fresh
catalog, ten times, failed 0 of 10 before the change and 0 of 10 after: the race the intake met (above) was not
reproduced at the store itself, so the lock is a guard by construction, not a measured fix.

## Two landings that failed on a fresh home

| Command, fresh scratch home | Before | After |
|---|---|---|
| `pegasus-data intake yellow_fever_humans` | records landed, then `LookupError: FA-HUM publishes none of the years [2012]` | cases 1,084 rows, total 2,904 (2,912 records less 8 unplaced), `empty_years` [2012]; deaths 634 rows, total 1,067, `empty_years` [2012, 2013, 2014] |
| `pegasus-data intake census2010_domicilios --years 2010 --unit RR` | `FileNotFoundError .../Documentacao.zip` | the documentation is fetched once; 16,314 rows landed |

A declared year the records have nothing of is an empty year of the field, said in the intake's report; `load_field`
still refuses a request made only of such years (`NoDataForYears`, a `ValueError`).

## The scripts' debts

56 places under `scripts/` did a job beside its home; 5 remain. Fifteen one-off study scripts whose results are
recorded were removed, the others call the home (`duckdb_session.connect`, `curation.read_yaml`, `archives`,
`transport`, `textenc.fold`, `normalize.time`, `kept.write_atomic`, and `curation.dump_yaml_text`, new, for the
three that write curation). Left: three branches on a system's name (a fact to move into curation), a bank code
padded to its three digits, and `verify_distribution.py`, which runs on the standard library alone. Build scripts
were parsed, not run.

