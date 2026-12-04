# The catalog's size, and the map as the portable form of the home (2026-12-03)

Regime: branch `claude/catalog-shrink-97aeb4` on 919875af plus the change (ADR-0258); the one home
(`C:\Users\Galaxy\pegasus_core_data`), its catalog snapshotted with SQLite's backup API; scratch homes sharing the real
lake, blobs and registries; Windows 11. The scratch scripts are recorded in this file and not kept as scripts.

**What was counted, and why.** Where the catalog's 4.57 GB is, and what can leave without changing anything a reader
gets: the map, the manual, and labelled queries. Also which files a public encyclopedia needs in order to be rebuilt
from the home's map and manual on a machine without the home.

**Where the bytes are** (`dbstat`, read-only):

| object | MB |
|---|---|
| `dictionary` + 5 indexes | 1,069 + 1,373 (`ix_dict_source` 647, `ix_dict_group_label` 330, `ix_dict_lookup` 194, `ix_dict_field` 145, `ix_dict_family` 59) |
| `code_tables` + primary key | 807 + 602 |
| everything else (files, schemas, fetches, partitions, conflicts...) | 715 |

- **What grew eight times.** The 540 MB copy of 2026-11-23 has 0 dictionary and 0 `code_tables` rows. Every row now
  held comes from four CNES TabNet kits that `semantics -s CNES` read into the home on 2026-11-26 (ADR-0237, OQ 114).
  - **Rows:** 4,957,654 dictionary rows in 990 codelists, and 5,354,154 `code_tables` rows.
  - **Content:** the establishment registers `CADGER*`/`CADGBR16` (1.70M dictionary rows), the professional rosters
    `*_TECNM`, `*_OUTNS` and `*_MEDIC` (2.08M), and per-state geography derivatives.
- **`code_tables` is read by nothing here.**
  - Its readers ask only for the `kit_tables` reference universes (CID10, TPROC, TCNES...), and the home holds 0 rows
    of them.
  - 5,251,648 rows have the same (table, code, label) in `dictionary`. The other 102,506 are all claims in
    `dictionary_conflicts`.
- **The dictionary is live.** Its 991 CNES reference tables (`lake/reference`) are read before the pack. Of the 436
  (bound codelist, year 2010 or 2023) reads compared, 246 are equal to the pack and 190 differ: newer team names in
  `AREA_*` and `EQP_*`, and the casing of `CBO_02`. It stays.

**The change.** `code_tables` takes only reference tables (`tabkit.persist_kit`). The home's copy had its 5,354,154
rows deleted, then went through `VACUUM INTO` a new file, which was swapped in with the old one kept as a backup.

| file | bytes |
|---|---|
| catalog before | 4,566,904,832 |
| catalog after | 2,959,593,472 (-35%) |
| `catalog.sqlite.bak-20261123-curate` (+ empty `-wal`, `-shm`) | 539,774,976, removed: 10 days old, before the CNES kits, read by nothing |

**Identity, old catalog against new.** Each home's map and manual were built from scratch (`write_manual`, about
10 min each, both on the final code).
- The map: all 26 tables are compared row for row, leaving out `generated_at`, `fingerprint` and `sqlite_stat4`
  (ANALYZE's sample). 25 of 26 equal; only `sqlite_stat4` differs.
- The manual: all 425 files are compared, leaving out the "map of <time>" line of `INDEX.md`. 425 of 425 equal.
- The first comparison found that `entries` differed in 22,658 rows. The cause was unordered `GROUP_CONCAT`s, which
  list a variable's datasets, and its example call, in a different order on every build. They are now ordered.
- Labelled queries through each catalog, AL: CNES-ST 2023-12 (4,145 rows), CNES-EQ 2023-12 (12,355), CNES-LT 2015-12 (623) and CNES-PF 2023-12 (78,961) are equal table for table, including their labels (rendered `219-AR CONDICIONADO (19)`).

**The portable map.** A third home holding the new catalog only (empty lake, blobs and registries) built in 77 s, with these differences: 14 of 26 map tables differ (coverage 23,293 rows against 24,049, holdings 173 against 255, SIDRA tables 7 against 9,336, variables 5,767 against 6,799...), 375 of 425 manual pages differ, and the two `codes/` pages are missing. So
`compendium()` and `write_manual()` need the home itself:
- the lake partitions' footers and the registries for holdings and rows;
- `info()` of every dataset and `load_population` of every series for the manual.

The map is the portable form. Measured sizes:

| file | MB | zstd -19 |
|---|---|---|
| map `compendium-<fp>.sqlite` | 28.7 | 3.8 |
| manual (425 files) | 8.3 | 0.7 |

Both are far under GitHub's 100 MB per file. To produce them, run `pegasus-data manual`, which rebuilds the map when it
is stale and writes the manual. Then copy `<home>/_catalog/compendium-<fp>.sqlite` (the newest `held_maps`) and
`<home>/manual/`. `pegasus-data compendium --out <file>` writes the map to any path.

**Also found.**
- On 2026-11-29, concurrent detached `manual` rebuilds deleted each other's shared `.manual.staging` folder
  (FileNotFoundError ×4 in `work/compendium_rebuild.log`). They left two maps and a `compendium.rebuilding` marker
  whose process was dead. `write_manual` now stages in a folder of its own.
- The marker and the older map were removed at the swap.

**Live.** The scenarios ran on abe3ac96, after the swap (`data/probes/live/20261203-232026`). Their fresh home was
adopted into the compacted catalog.
- `metadata`: ok, 29.5 s, no warnings.
- `cnes_st`: ok, AL 2023-01, 3,996 rows, 128 columns labelled. Its 2 warnings are the fresh home's CNES registry not
  built.

`pegasus-data manual` on the home then wrote 198 datasets and 9,336 SIDRA tables, and left one map and no marker.

**The swap.** On 2026-12-03 at 23:16, after the metadata-gaps `curate` and both map rebuilds had exited, the catalog was
checkpointed, snapshotted, compacted and compared table by table (53 tables, `code_tables` aside, integrity ok). It
was then renamed in, with a check that the live file had not moved in between.
- The old file is kept as `_catalog/catalog.sqlite.bak-20261203-shrink.zst`: zstd -9 takes 4,566,904,832 bytes to
  590,199,044, round-trip verified, SHA-256 beside it.
- `catalog.sqlite.bak-20261203-metadata` (4.57 GB) belongs to the metadata-gaps session and was left as found.
