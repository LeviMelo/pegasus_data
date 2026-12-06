# ARCHITECTURE.md

What the architecture model cannot hold: the data model (section 3a) and how a label is chosen (section 4). Since
ADR-0260 the map of the code is the model, checked against the code at every commit:

- `model/ARCHITECTURE.generated.md`: the layers and components with what each does, the jobs with one home, the
  contracts (exported names and who consumes them), the invariants, the persistent objects and the flows. It is
  generated from `model/model.yml` (extracted from the code) and `model/overlay.yml` (written by hand: principles,
  invariants with their guards, capabilities, objects); each module's own docstring says the rest.
- `model/STATUS.generated.md`: what is owed (debts) and what nothing checks.
- `HOW_IT_WORKS.md`: the runtime paths in the order the work moves, and the public surface by question.
- `DECISIONS.md`: why each piece is as it is. Code comments citing "§N" point to
  `docs/history/pegasus_data_ARCHITECTURE.md`.

## 1. The shape

About 81,000 lines in 230-odd modules under `src/pegasus_data` (2026-11-21), plus data reviewed like code:
`curation/` (YAML, each file of a declared shape, ADR-0223) and `resources/` (the shipped snapshot). The modules sit
in eight layers, each importing at module level only from its own or a lower one; `scripts/layers.py` places every
module (ADR-0225), and this sketch names the main ones:

```text
 entry      cli/ (pegasus-data …)        serve/ (HTTP /api/v1 transport)
 studies    studies/: the builders of the modelled products
 describe   _compendium · _info · _search · _unknowns · _translate
 derive     cubes · fields · _aggregate, measures · linkage/ · proximity · concepts
 read       query() ─► _query_engine/ (one ReadRequest) ─► api.read_lake | retrieve.read_source ─► request.finish
            build.py, intake.py: what writes the lake · pipeline.Pipeline: the maintainer's stages
 meaning    semantics/ · normalize/ · ontology · labelpack · lookups · geography · sidra/ · sources/ · persist/reference
 ingest     discovery/ → acquire/ → decode/ → persist/ · inventory/ · profile/ · catalog/ (SQLite)
 base       config · locate · transport · textenc · duckdb_session · normalize/time · persist/staging, persist/kept
```

---

## 3a. The data model: from a file on the server to a variable

DATASUS publishes files. A person asks for a dataset. Between the two are six
objects, each derived from the one before and each with one job.

```text
system    SIH, SIA, SINAN …           ontology.yml: what the institution calls it
 └ dataset  SIH.RD, SINAN.DENG …        ontology.yml + curation/datasets: what one row IS
    └ edition  datasus (default), dados_abertos   curation/editions.yml: a channel with its own records (ADR-0256)
    └ stratum  (system, series, year, edition)    inventory/strata.py: the unit of sampling
       └ file     one path on the server   files, file_facts (UF, date, logical_id, part)
          └ member   a table inside an archive or a DuckDB database (archive_members)
    └ family   (system, series, edition, schema signature)  inventory/families.py
       └ publication  logical_id = system|series|UF|date[|part]; its representations
```

- **Dataset and series.** A dataset is the ontology's name for a series:
  `SIH.RD` is the series `RD` of the system `SIHSUS`. One dataset is one kind
  of row.
- **File facts.** Parsing a file's name (`inventory/naming.py`) gives:
  - its series, its UF (or `BR`), its date and its split-publication part;
  - its **logical identity**, which uses the **normalized** date, so
    `DNRRR95.DBC` and `DNRRR1995.dbc` are one publication (ADR-0081).
- **Schema.** A file's schema is its ordered column list, hashed into a
  **signature**. Since ADR-0081 every DBC/DBF header is read (`file_schemas`,
  183,128 files, 437 MB, 2026-09-29), plus archives and DuckDB databases by
  their members (ADR-0077, ADR-0083). Nothing is inferred from a sample any
  more, except inside archives.
- **Family.** A family is one dataset in one physical layout: (system,
  series, signature). Measured 2026-09-29: **390 families**, with 77 datasets
  having more than one. Every file belongs to the family of its **own**
  header. A layout change mid-series (SIH added columns in 2008, SIA-PA gained
  `PA_VL_CRD` in 2026) is a new family, not an error.
- **Publication and representation.** One publication can exist several times:
  - in several formats (`.dbc`, `.csv.zip`, `.xml`), where the cheapest to
    decode is read;
  - in several trees (the 1994_1995/Dados and ANT folders), where byte-identical
    copies collapse;
  - as several revisions (the MHJ_14_16 folder versus 200801_/Dados), where the
    newest wins;
  - in several layouts, where the majority layout wins.

  A query reads each publication **once** (`representations.py`), in one edition.
- **Edition.** A channel through which the publisher issues the data under its own content rule: SINAN's DBC tree and
  its Dados Abertos exports, which carry the discarded notifications, other columns and other rows (ADR-0256). It is
  declared by path and system in `curation/editions.yml`; strata and families are keyed by it (an edition other than
  the default has its own family ids, `SINAN_DENG_dados_abertos_<signature>`, and so its own lake partitions); the
  selector groups by it and never collapses two; a read names one (`edition=`, None the default) and never mixes them.
  A catalog derived before editions is re-derived for a system the first time another edition of it is read
  (`retrieve.prepare_edition`: inventory, the new strata's headers by range, families).
- **Member.** A table inside an archive is its own publication. SIA's
  2001-2007 APAC archives each hold up to eight tables; a DuckDB database
  holds a fact table and its `dim_*` tables.

**How a query crosses layouts.**
- A query selects publications by period and UF. It decodes each file with its
  own family's normalisation plan and concatenates the results.
- A column absent from one layout is null for those rows, and
  `structural_absence` in the report says so.
- A file that gained columns since it was catalogued is read with them
  (ADR-0078). A file that lost a catalogued column is refused.

**What the model does not yet do: the variable.**
- A column is identified by its physical name. When DATASUS renames a column
  between layouts (SINASC's `CODIGO` and `CONTADOR`, 1995), the two stay two
  columns.
- Measured 2026-09-29: 1,869 fields are absent from some family of their
  dataset.
- The column position gives no reliable pairing: 1,176 same-position
  complementary pairs, most of them unrelated fields.
- A merge needs evidence, either a documented rename or matching value
  distributions. Merging silently would break the rule "never resolve a
  conflict silently". This is OQ-57.

---

## 4. How a label is chosen

One function, `semantics/label_bindings.decide()`, used by the renderer at
query time and by `compile_bindings` at build time (ADR-0082). Best evidence
first:

1. **`codes:` in the curation**: a code table written for this column, from
   a document (ADR-0079);
2. **the form's own dictionary**: a table harvested from DATASUS's official
   data-dictionary PDFs (`scripts/harvest_codes.py`, `curation/codes/`), keyed
   by series because a column name means different codes on different forms.
   It is taken when it decodes at least 95% of the column's rows (ADR-0080);
3. **a curated `codelist:`** (or, with `per_form: true`, a list of per-form
   alternatives, which become candidates for step 6);
4. **a reviewed adjudication** (`label_of` relation);
5. **the stored decision** in `label_bindings`, compiled from sample files and
   shipped in the seed (ADR-0072);
6. **measured weighing** of every table the TabWin `.DEF` files bind to the
   field. Per-state partitions are collapsed, rollups (a region for a
   municipality) are excluded, and the best identity table must decode at
   least half the values.

Before the ladder, a column the curation calls not coded (`code_system: none`) or whose family's own form dictionary types a date is left as filed (ADR-0198); a kit's validity window is its name's, widened to the data filed under its folder (`dictionary.settle_folder_windows`).

A code no table decodes stays raw and is reported. The presentation then shows
it as `9 (?)` (ADR-0084). `pegasus-data meaning` measures, for every field of
every family, whether it is described and whether its codes decode (ADR-0085).
