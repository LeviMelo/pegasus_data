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

## A day's tolerance in the hospital pass of admissions to deaths (ADR-0267)

Scratch work root, the one home read only, 2019, `sih_admissions_to_sim` deterministic; "after" is the public
`link(..., persist=False)`, "before" the same spec with the old pass. Pass 2 pairs / its control pairs:

| window | AL I21 | BA I21 | AL chapter I | RR chapter I | BA chapter I |
|---|---|---|---|---|---|
| on the day (before) | 12/2 | 75/0 | 105/2 | 30/0 | 601/3 |
| `[0, +1]` | 13/2 | 77/0 | 107/3 | 30/1 | 607/3 |
| **`[-1, 0]`** (declared) | 13/2 | 78/0 | 111/2 | 30/0 | 633/3 |
| `[-2, +2]` | 15/2 | 82/0 | 118/6 | 30/1 | 651/4 |

Total pairs, chapter I: AL 2,882 to 2,888, RR 360 to 360, BA 13,996 to 14,028; every earlier pair keeps its
certificate. The validations that do not read the day hardly move (BA death in hospital 98.81 to 98.82%). The defect
was recorded as "the day after": measured, it is the day before (AL I21: one death at -1, one at +1).

Found beside it. The pass is `known_only`, but it does not ask that the admission ended in death: some of its pairs
are other discharges (a death in that hospital on that day, filed as a transfer or another kind). The follow-up's
`corrected` divided them by the sensitivity of the other passes; they are now added as counted
(`link_only_other_passes`). Alagoas chapter I 2019, `data/probes/consolidation5/quant_probe.py`: 7 such deaths at a
year, corrected 2,856.4 to 2,854.6 (30 days: 1,599.3 to 1,597.7). RR I21's pass is dropped by its control on 3 pairs.

Stored runs, the one home read only: 466 reports. A reworded description no longer changes the digest; the 101 runs
of nine links stored under the earlier digest are found and served (`store.report` on one: served). The 29 runs of
three links whose only change was the rewording of 0068e339, and the 189 of `sih_admissions_to_sim`, recompute when
asked.

`linked_deaths("SIH-RD", ["I21"], years=2019, geography="RR")` with `PEGASUS_LAKE_READONLY=1`
(`data/probes/consolidation5/ro_probe.py`): before, `LakeReadOnlyError` after the run was computed; after, 115
persons and one warning that the run is not stored. Nothing was written to the home either way.

The offline suite on the code of `03b5f1f3`: 1,716 passed, 30 skipped, 0 failed.

A column asked for by name as code or as label came back half-rendered (reported by the encyclopedia's session):
`query("CNES.ST", period="2010-01", geography="AL", select=["URGEMERG"], render={"URGEMERG": "code"})` gave
`0 (?)`, `"label"` gave `Não (?)`. After: `0`, `Não`; `"both"` and no override `Não (0)`, as before
(`view._with_label_companions`).

## The model's reported weak points (ADR-0268)

`arch.py status` before (`fcbfff1c`) and after, on the same tree:

| | before | after |
|---|---|---|
| jobs with a home that nothing enforces | 12 | 7 |
| jobs held by a line pattern alone | 15 | 9 |
| invariants with no test | 1 | 0 |
| principles guarded by regex alone | 5 | 1 (`PRIN-data-facts-are-declared`) |
| binding decisions that name a test | 0 of 256 | 10 of 256 |

Each new test of `tests/test_guard_meaning.py` was run in a throwaway worktree against the edit it is for, and failed:
the label lookup stripping zeros; an unknown code given the first label; `canonical_sex` by `startswith`; `place_six`
returning `code[:6]`; `lake_dir` from the working directory; `root / "lake"` over two lines; a map build that writes
the catalog. On the same worktree `arch.py` refused a module newly taking `api.scan` and
`representations.select_publications`, found a home path joined over two lines, and the test of ADR-0249 refused a
staged `geography.py` whose `place_six` cut the code (17 s for the decision's test when it holds). The multi-line
reading found no copy in the tree that the line patterns had missed.
