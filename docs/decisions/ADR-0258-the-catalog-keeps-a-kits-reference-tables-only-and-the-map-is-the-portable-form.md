## ADR-0258: `code_tables` keeps a kit's reference tables only; the map is the portable form of the home

**Date:** 2026-12-03. **Status:** active. **Amends:** the `code_tables` clause of OQ-24 (2026-10-04: "kit lookup
tables, kept whole"). **Evaluation:** `docs/evaluation/2026-12-03-catalog-size-and-the-portable-map.md`.
**Binds:** `src/pegasus_data/semantics/tabkit.py`, `src/pegasus_data/_compendium.py`, `src/pegasus_data/_manual.py`

**Context.**
- The home's catalog weighed 4.57 GB on 2026-12-03, against 540 MB in the copy kept before a `curate` of 2026-11-23.
  Nothing in that copy had grown eight times. On 2026-11-26, `semantics` read four CNES TabNet kits into the home:
  `TAB_CNES.zip`, two `VersoesAntigas` DBF kits and one DEF/CNV kit.
  - They added 4,957,654 `dictionary` rows (1.07 GB, and 1.37 GB of its five indexes) and 5,354,154 `code_tables` rows
    (0.81 GB, and 0.60 GB of its primary key).
  - Most of the bulk is entity tables: the establishment registers `CADGER*` (1.38M rows) and the professional rosters
    `*_TECNM`, `*_OUTNS` and `*_MEDIC` (2.08M rows).
- **`code_tables` is read by nothing in the home.**
  - Its only readers ask for the reference universes declared in `codelists.yml` `kit_tables` with `reference:`
    (`semantics/reference._codes_for`; `verify` for CID10; the semantics stage's procedure count). The home holds no
    row of any of them.
  - 5,251,648 of its rows have the same (table, code, label) in `dictionary`. Each of the other 102,506 is a claim kept
    in `dictionary_conflicts`.
- **The dictionary rows are live.** They are the CNES labels this home serves. `lake/reference/*/system=CNES` holds 991
  tables written from them, and a query reads those tables before the shipped pack.
  - They are newer than the pack: 190 of the 436 (codelist, year) reads compared differ, for example the team names
    of `AREA_*` and `EQP_*`.
  - The map also reads them (`codelist_vintages`). Removing them would change labels and the map.

**Decision.**
1. `tabkit.persist_kit` writes to `code_tables` only the tables declared as a reference universe. The rows already held
   in the home were removed once, in a copy compacted with `VACUUM INTO` and then swapped in, with the old file kept
   as a backup.
2. The dictionary keeps its rows and indexes. Every index serves a reader:
   - `ix_dict_field` drives the merge's `IS` joins, so a partial index on non-null keys would turn each kit read into
     a full scan;
   - `ix_dict_source` serves `supersede_source`;
   - `ix_dict_group_label` serves `is_hierarchical`.
3. **The portable form of the home is its map** (`compendium-<fp>.sqlite`) and the manual written from it. Neither
   `compendium()` nor `write_manual()` can be rerun from a small set of files, as measured below. They read:
   - the footers of every lake partition (holdings, rows), the registries and the SIDRA registry;
   - for the manual, `info()` of every dataset and `load_population` of every series.

   The map is already "a portable map of DATASUS" (the docstring of `compendium`). An encyclopedia is built from the
   map and the manual, and a GitHub job renders pages from them without the home. Its `GROUP_CONCAT` lists are now
   ordered, so that an unchanged home gives the same map: two builds of one home had listed a variable's datasets, and
   its example call, in different orders (22,658 `entries` rows).
4. `write_manual` stages in a folder of its own. Concurrent rebuilds on 2026-11-29 deleted each other's
   `.manual.staging`, and left two maps and the marker of a dead rebuild.

**Alternatives.**
- **Drop the CNES kits' dictionary rows** (the home held none on 2026-11-21, `codelists.yml`) and serve CNES from the
  pack. This would give about 0.55 GB, but it changes 190 label reads and the map. The right route is through the label
  build catalog, re-reading the current CNES kits there and rebuilding the pack, which OQ 114 blocks.
- **Drop the registers and rosters from the dictionary** (codelists.yml's `registry` role keeps entity tables out of
  the pack; `registries/` serves `CADGER*`). This would give about 1.1 GB, but the map's `codelist_vintages` and the
  CNES reference tables change. It is left as an open question with the measurement.
- **Normalise `source_ref`** into an id table. This would save about 1.1 GB of the dictionary, but every reader of
  `dictionary` reads and writes the string, so it is a schema change across about 30 readers.
- **Move the dictionary to Parquet.** The reference lake is already that Parquet (100 MB), derived from the
  dictionary; the dictionary is its source and is written in place by the merge.

**Would reverse it:** a reader of `code_tables` that needs a table that is not a reference universe.
