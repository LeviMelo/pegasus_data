# The home's migrations after the consolidation

**Regime.** The one home (`C:/Users/Galaxy/pegasus_core_data`), on the owner's go, 2026-12-06; code of `b58ca40b`,
then `afcd8797`. The catalog was copied first (`_catalog/catalog.before-migration-2026-12-06.sqlite`, SQLite's
backup). Probes and reports: `data/probes/migration/`.

## Intake units out of `uf=BR` (`pegasus-data intake-register`, ADR-0266)

What was counted: every part file of the twelve per-state sources, by name and row count, before and after
(`inventory.py`), since a move must change a file's folder and nothing else; then reads by state and whole against
the rows those files held.

| source | parts | rows | under `uf=BR` before | after |
|---|---|---|---|---|
| ans | 140 | 72,574,431 | 140 | 0 |
| ans_tiss_hosp_cons | 3,564 | 70,249,019 | 3,564 | 0 |
| ans_tiss_hosp_det | 3,564 | 462,606,221 | 3,564 | 0 |
| ans_tiss_hosp_rem | 972 | 23,810,804 | 972 | 0 |
| census2010 (four datasets) | 28 each | 26,993,136 | 112 | 0 |
| siops_municipal | 624 | 132,911 | 624 | 0 |
| siops_subfunction | 156 | 500,760 | 156 | 0 |
| siconfi_dca_functions | 351 | 13,322,175 | 351 | 0 |
| fns_transfers | 756 | 19,912,407 | 756 | 0 |

Every file has the same name and rows after as before. Read back, Alagoas and whole, equal to the files held:
ANS-TISS_HOSP_CONS 2022 AL 114,762; SIOPS-MUNICIPAL 2020 102 and 5,564; SIOPS-SUBFUNCAO 2020 whole 83,460;
SICONFI-DCA_I_E 2020 15,655 and 994,401; FNS-REPASSES 2020 19,624 and 1,004,486. `siops_subfunction` and
`siconfi_dca_functions` report their API units as not re-registered (known: STATUS); their parts moved and their
catalog rows followed.

## A file read for several datasets was one publication, and the last dataset registered took it

Found by the read-back: `query("CENSO2010-PESSOAS", geography="RR")` refused ("not a publication partition") after
the move, and so did the other census datasets but the one registered last. The four are read from one archive per
state; the catalog keeps one row per publication path, and each registration replaced the others' file facts and
family files. Before the move no state read was possible, so nothing had shown it. A source whose origin keeps its
file for several datasets (`store`) now registers `<file>#of=<SERIES>#year=<year>` (`persist.lake.OF`,
`intake._publication`); a record still names the file (`record_source`).

| check | result |
|---|---|
| fresh scratch home, emigration and mortality landed for Roraima | both whole and by state: 165 and 236; again after `intake-register` |
| the home, after `intake-register` of the four | file facts 28 per dataset over 27 places; emigration AL 207, RR 165, SP 9,626, whole 53,777; mortality AL 1,861, RR 236, SP 20,304, whole 111,555; households RR 16,314; persons RR 63,765: each the rows of the files held |

## The air graph rebuilt (`pegasus-data mobility --layer anac_air`)

| | edges | `flights` zero | `flights` null | passengers null | passengers (weight) |
|---|---|---|---|---|---|
| before | 351,105 | 74,503 | 0 | 0 | 1,867,097,127 |
| after | 351,943 | 0 | 74,346 | 4,357 | 1,876,167,113 |

A blank count is null, as the code has written it since round four; the edges and passengers added are ANAC's
months published since the last build.

## The re-encode's first run ended on a full disk

`pegasus-data reencode-lake` on the home (PID 13104, `data/probes/migration/reencode.err`) probed all 358 families,
then its rewrite workers died ten times. Each dead worker left its DuckDB sort in `lake/.staging/duckdb` (71 folders,
34 GB), nothing swept them, and at 1.9 GB free the run ended on an I/O error with no report. Lake files are swapped in
whole, so none was left half-written; the dead workers' `.reencode` temporaries stayed beside their targets. The sort
of one 257 MB file (SIA-PA, MG 2016, 38.4 million rows) held 13 GB of spill when it was stopped after nine minutes.
Why the workers died was found on the third run, which prints a dead worker's exit code: 15, the machine guard's
kill (`~/.claude/research/guard.log`: thirty workers killed "by memory pressure", with 0.0 to 1.2 GB of physical
memory and 0.1 to 3.9 GB of commit free). Admission counted physical memory less 2 GB and nothing for a sort's DuckDB
gigabyte, while other programs held the commit. `decode.admission.available_memory` now answers the lesser of physical
memory and free commit, the re-encode keeps 6 GiB free, and a sorted file's worker is counted with DuckDB's limit.
The second run also failed eight files on a race of the spill sweep between workers; only the driving process sweeps.

Changed (`persist/lake.py`): the spill of a process that no longer exists is removed before a new one is made and
when a run starts, with the `.reencode` temporaries; a sort is admitted only when its spill (1.2 times the rows' size
in memory) fits the free disk less 10 GiB beside those running, and one that fits no empty disk is named
(`no_disk_for_sort`) and left; a file whose sort fails is named (`failed`) and left, and the run goes on; a worker
enables `faulthandler`, so the next native death says where.

Checked on the home with one family (`--family CNES_IN_d4d7af910d`, 3 workers, a dead process's spill folder planted):
351 files rewritten, 10.46 MB to 7.61 MB (0.73; the probe said 0.74), 46 MB of debris swept, the planted folder gone.

### The fourth run admitted one file at a time: idle workers kept their memory

Run 4 (commit `67767320`) did 500 files (6.15 GB) in 8,793 s and then stood still: of twelve workers, one or two
used the processor and the rest sat idle at 0.6-1.3 GB each. A pool worker kept for the next file keeps the memory
of its last one; the admission read that as memory taken (physical available 5.7 GB against a 6 GiB reserve) and
admitted a file only when nothing ran. Each worker now ends with its file (`max_tasks_per_child=1`; a fresh worker
starts in 0.9 s). The run was stopped and relaunched on the fix.

Run 5 (`640024cb`) then did one file a second on the small files: a process a file costs 0.9 s to start, started one
at a time, and the antivirus held three cores scanning them. A worker now takes a batch (files up to 32 MiB together,
at most 200; a large file alone) and ends with its batch.

Run 6 (`9bd9b904`) held 3-4 workers on 14 cores with 10 GB free: the need a file is admitted for is an upper bound,
and 6 GiB was kept aside for the old guard. The driver now learns the need (each task answers its peak; the next
files are admitted for the largest share of the estimate the last 30 tasks held, times 1.25) and keeps 3 GiB aside.

### The re-encode's result

Run 7 (`c3ffdb6d`) finished the lake in 20 minutes with up to 12 workers; the learned need was 0.34-0.57 of the
estimate. Checked after it (`data/probes/migration/verify_lake.py`, every catalogued file opened):

| | Before the migration | After |
|---|---|---|
| Files in the catalog | 30,362 | 30,362 |
| Rows | 6,863,565,527 | 6,863,565,527 |
| Bytes | 59.31 GB | 58.04 GB (0.979) |
| Files unreadable, or with rows other than the catalog's | | 0 |

The saving is 1.27 GB: the large SIA and CIHA files, most of the bytes, gained nothing from the closed encoding or
the order; the small families gained 15-36%. Three defects the last passes showed, fixed in the same commit:
- 870 files rewritten by stopped runs kept their old size in the catalog; a pass now corrects a size it finds stale.
- 443 SIA files whose family lost its order (ADR-0263) carried the old stamp forward and were rewritten at every
  pass; a rewrite without an order drops the stamp (`tests/test_reencode_closed.py`).
- 52 census files with raw columns no render fits were rewritten at every pass; they are now current.

Left as they were: one SIA-PA file (MG 2016, 262 MB, 38.4 million rows) whose sort does not fit the free disk, and
12 files a reader held open through three passes (not identified).

**Corrected 2026-12-07: both were the re-encode's own defects, and nothing is left.**
- The 12 "locked" files (eleven 2010 census household files, one CGU file; the pass now names them) were held by
  the worker's own DuckDB connection, which had read the file to choose its raw columns' renders. The connection is
  closed before the swap: 12 of 12 rewritten.
- The MG 2016 file had been sorted since run 4. The driver refused it on its disk estimate (28.8 GB) before a worker
  could answer "current"; a file that carries its order's stamp now asks no disk.
- A sort is done one value of the order's first key at a time when that key has few values (a year's twelve
  publications), so its spill is the largest month's and not the file's. On SIA-PA AC 2016 (827,701 rows, 12
  parts) the rows and their order equal the whole sort's (`data/probes/migration/parts_equal.py`).

What the order buys a read, from the Parquet statistics of the 38 ordered files over 50 MB
(`data/probes/migration/order_gain.py`): one value of the first key touches 1.8 to 2.4 of 8 to 17 row groups.

`prune` (2026-12-07, run without `--dry-run` by mistake; it did what it is for): 217 downloads released (1.38 GB)
and 171 lake partitions dropped (28,890,696 rows, 0.71 GB), each contained in another catalogued reading of its
dataset and year: SIM-DO and SINASC-DN state files beside the national one, or the reverse. The lake is 30,191
files, 6,834,674,831 rows. SIM-DO 2016 read for the country gives 1,309,774 deaths, the published total.
