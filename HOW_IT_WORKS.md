# How pegasus_data works

What runs today, in the order the work moves. The map of the modules is
`model/ARCHITECTURE.generated.md` (ADR-0260), `ARCHITECTURE.md` keeps the data
model and how a label is chosen, `DECISIONS.md` indexes why each piece is as it
is, and `STATUS.md` says what is being changed. Written 2026-09-28; the runtime
paths of the old `ARCHITECTURE.md` section 2 merged in 2026-12-06.

---

## 0. The shape

There are two halves.

- **What the tree is and means** is built once, by a maintainer, and shipped
  as the seed catalog. It covers every file, its schema family, and which
  codelist labels each column.
- **Your data** is read on demand from the FTP server, or from a lake you
  built, and labelled with that knowledge.

```text
 maintainer                                   user
 ──────────                                   ────
 crawl → inventory → schemas → families       query("SIH.RD", period, geography)
   → curate → bindings                          → plan: which publications
   → build_resources: seed + label pack         → fetch: download, decode, normalise
                      │                         → render: labels, derived columns
                      └── ships in the wheel ──→ an Arrow table + a report
```

---

## 1. The map: crawl, inventory, census, families

- **Crawl** (`discovery/`). Lists every directory of
  `ftp.datasus.gov.br/dissemin/publicos`: 367 directories and 208,095 files in
  about 30 s. The listing verb is chosen per directory, because the server
  answers differently in different places. A crawl is reconciled against the
  catalog: new, changed, moved, gone. One that would withdraw a large share of
  the catalog is refused as a fault.
- **Inventory** (`inventory/`). Reads each filename for its system, series,
  state, date and part (`PASP2301a` = SIA, PA, SP, 2023-01, part A). The date
  convention (`YYMM` or `YYYY`) is decided per directory. Files are grouped
  into strata, one per (system, series, year).
- **Census.** Reads each stratum's column list from the first few hundred
  bytes of one file: a ranged read, so the whole tree's schemas cost about
  2 MB, not a decode of 991 GiB.
- **Families.** Group strata by schema signature: a family is one generation
  of one dataset.
- **Ontology.** Each family is bound to a declared dataset
  (`curation/ontology.yml`), so `SIH.RD` finds its files wherever DATASUS
  put them.
- **Editions.** A file's edition comes from its path and system
  (`semantics/editions.py`, `curation/editions.yml`, ADR-0256); strata and
  families are keyed by it. A catalog derived before editions is re-derived
  for a system the first time another edition of it is read
  (`retrieve.prepare_edition`).
- **A fresh install does not crawl.** Its catalog starts as a copy of the
  shipped seed (`catalog/seed.py`, ADR-0067); `fetch()` runs a targeted crawl
  of one system's directory only when the catalog has never seen it
  (`retrieve._discover`).

## 2. Meaning: harvest, curation, bindings

- **Harvest** (`semantics/`). Codelists come from the TabNet kits (`.CNV`
  code tables and `.DEF` tabulation definitions), SIGTAP, lookup DBFs, the
  DEMAS API, layout PDFs and, lowest, community transcriptions. They are
  merged by an authority ladder and keyed by system and validity window
  (`semantics/dictionary.py`: TAB kits, then SIGTAP, lookup DBFs and the DEMAS
  API, then layout PDFs, then community transcriptions; curation is the manual
  authority above them). `semantics/ledger.py` holds per-field aggregation
  rules, `semantics/relations.py` typed relations (`label_of`, `rollup_to`,
  `attribute_of`) and the adjudication queue, `semantics/gaps.py` what is not
  known.
- **Curation** (`curation/variables/**`). 4,534 columns, each with its
  official and English name, description, code system, evidence rung and
  source. A curated codelist decides without measurement.
- **Bindings** (`semantics/label_bindings.py`, `pegasus-data bindings`). A
  `.DEF` binds a column to every table that mentions it, so the compile
  decides which one labels it. For every family it samples small real files,
  reads them through the same path a user's query uses, and weighs every bound
  table against the observed codes:
  - per-state slices of a national table are set aside;
  - rollups, which name a group rather than the code, are excluded;
  - the table decoding the most wins, the finer one on a tie;
  - below half, nothing does, and the reason is recorded.

  One row per (system, family, field) goes into `label_bindings`.
- **Build the snapshot** (`scripts/build_resources.py`). Exports the catalog's
  shared tables as `resources/catalog_seed.sqlite.gz`. The label pack
  (`labels.parquet`) is distilled separately by `labelpack`.

## 3. A query

1. **Resolve.** `"SIH.RD"`, `"SIH-RD"` and `"RD"` all go through
   `Ontology.resolve` (ADR-0073).
2. **Plan** (`_query_engine/planner.py`). The planner turns `period` and
   `geography` into publication coordinates and checks the dataset really is
   cut that way (a national SINAN file has no state axis). For each year it
   chooses the lake, if every expected publication is there, or a fetch.
   `plan(...).explain()` shows this without reading anything.
3. **Read.** What is asked (columns, record filters, a condition, the rendering) is one request
   (`_query_engine/request.py`, ADR-0222), read from the lake (`api.read_lake`) for the years it holds whole and
   from the published files (`retrieve.read_source`) for the others:
   - select the files of the dataset's families for those coordinates, and one
     representation per publication: the cached copy, else the fewest bytes,
     ADR-0133; the newest edition when DATASUS republished one;
   - download into the content-addressed blob cache;
   - decode in killable worker processes; normalise the types;
   - union the generations, with columns absent from a generation null
     structurally (a column no generation has raises `MissingColumnError`);
   - re-apply curation when the shipped YAML changed since the catalog was
     built (`_ensure_reference_tables`).

   The lake's years are read from the catalog's list of the lake
   (`lake_partitions`, ADR-0164) through one read-only catalog connection per
   process (ADR-0163): `plan()` emits the exact files of one reading of each
   year (the national file or the states', never both), and `load()` and
   `scan()` start from `plan_lake_read` (`_query_engine/readplan.py`).
   Reference lookups are keyed by the validity window a month falls in
   (`persist.reference.reference_vintage`, ADR-0185).
4. **Render** (`view.py`), per (family, year):
   - find each coded column's codelist (curation, else the family's binding,
     else a one-time weighing), read it at that year's vintage, and join it on
     the exact code;
   - add `<column>_label` beside the raw code;
   - add the curated derived columns (`IDADE_anos`).
5. **Dimensions, enrichments, columns through a key**
   (`_query_engine/semantics.py`). Code roll-ups (`CAUSABAS.chapter`) go
   through `joins.yml` relations to label-pack codelists; municipality
   roll-ups through the membership pack for the columns `geography.yml` lists
   (ADR-0130); a column another dataset files on the same record (SIH-SP's
   `SEXO` from SIH-RD through the AIH) is attached by `semantics/through.py`,
   one source row per key, never joined (ADR-0199).
6. **Report.** A `QueryReport` says what was planned, read, skipped,
   superseded and left unlabelled, and why. Warnings to the user are
   summarised into one.

## 4. The lake, aggregates, the frontend

- **The lake.** `pegasus-data build` writes families as partitioned Parquet
  (`lake/<system>/<family>/…/uf=/year=`). `query` uses it wherever it covers
  a request.
- **Aggregates** (`_aggregate.py`, `measures.py`, `geography.py`). A recipe
  (`curation/aggregates/*.yml`) is built once into a base cuboid of mergeable
  states (count, sum, mean as sum and count …) by municipality and period.
  `aggregate()` rolls it up through health regions, states and the country.
  `_aggregate.build_aggregate` asks the records cubes for the accumulator
  states (`measures.py`: COUNT, SUM, MEAN, MOMENTS, LOGMOMENTS, MIN, MAX as
  monoids) and writes the artifact's manifest; `capabilities.py` says what a
  client may do with it; `suggest.py` proposes recipes.
- **Cubes** (`cubes.py`, ADR-0217). One measure over place × period × strata, in
  one long shape, by one door `cube()`: any SIDRA table (`sidra:<table>/<variable>`,
  undeclared), a stitched census series, or the events of any record dataset
  (`records:<dataset>/<event>`) by its place and time bindings. Roll-ups follow the
  source's own additivity. Fields and aggregates are being folded into it
  (`docs/plans/cubes.md`); the SIDRA and series fields already are views of it.
- **`serve/`.** Exposes built aggregates, their capabilities, population
  denominators and geography over HTTP (written for `../pegasus_view`, now
  deprecated, which no longer shapes it).

## 4b. Context and linkage

- **Dimensions** (`query(dimensions=...)`) roll a code up:
  - ICD chapters and the official concept lists through label-pack
    codelists (ADR-0134);
  - any municipality column through the geography pack (ADR-0130).
- **Enrichment** (`query(enrich=...)`) attaches a declared target
  (`curation/joins.yml` `enrichments:`: its route, the record column it reads,
  its output); the establishment attributes read CNES.ST at each record's month
  (ADR-0125).
- **Fields** (`fields.py`, `load_field`) are municipal context outside the
  records: IBGE statistics, BR-DWGD climate by municipality-month (INMET stations validate it), S2iD disasters.
- **Places** (`geography.municipality_point`, `distance_km`) use the Census
  2022 population centre.
- **Rates** (`rates.age_standardised_rates`, `rates.indirect_standardised`) divide queried records by
  POPSVS, crude and age-standardised (direct), or give observed against expected by place (indirect).
- **Linkage** (`linkage/`, `link()`):
  - specs in `curation/links.yml` compare roles (the `compare:` columns of `curation/roles/`)
    probabilistically, with error measured against a shifted placebo;
  - `build_entities()` merges stored links into persons.

## 5. What is kept honest, and how

- **Refusal over guessing.** An unbound, rollup-only or weakly decoding
  column stays as its raw code with a stated reason. An ambiguous
  representation, or an unbounded download, is refused.
- **Live checks.** `scripts/live.py` runs the documented uses against the
  real server on a fresh data home, and each run that changes something
  becomes an entry in `EVALUATION.md`.

## 6. The public surface, by question

`__init__.py` exports its names lazily (`_EXPORTS`); the engines (`retrieve.fetch`, `api.load`, `api.scan`) are
internal (ADR-0073). `scripts/check_docs.py` fails when a public name is in neither this table, `README.md`, nor
the model with a docstring.

| Question | Names |
|---|---|
| give me data | `query`, `plan`, `translate`; `QuerySpec`, `QueryPlan`, `QueryReport`, `Period`, `Geography`, `RenderReport`; errors `DatasetUnknown`, `NothingPublished` (`PublishedEmpty`: read, published with no records), `DownloadBudgetExceeded` (ADR-0076), `FilterHasNoAxis`, `MissingColumnError`, `LabelUnavailable`, `TranslationImpossible`; warnings `TimeResolutionWarning`, `StructuralSchemaWarning`, `SemanticFallbackWarning`, `CrosswalkAmbiguityWarning`, `PartialSourceWarning` (ADR-0095) |
| attach more to it | `enrichment`, `memberships`; `EnrichmentRequest`, `MembershipSet`, `Membership` |
| what is this | `info`, `explore`, `describe`, `availability`, `field_available`, `field_coverage`, `field_fill`, `search`, `compendium`, `holdings`, `context_candidates`, `gaps`, `questions`, `DataDictionary`, `Ontology`; `Info`, `Exploration`, `FieldDescription`, `Availability`, `FieldWindow`, `CompendiumReport`, `Gaps`, `OpenQuestions` |
| what each column states, what a row counts as | `roles`, `event_types`, `count_events` (ADR-0155 to ADR-0157, ADR-0193) |
| how places relate | `proximity_graph`, `municipality_areas`, `regic_cities`, `care_flows`, `care_flow_profile`, `care_flow_catchments`, `care_flow_communities`, `compare_flow_regions` (ADR-0144) |
| how much two fields share | `field_overlap` |
| how codes are organised | `code_structures`, `code_structure`, `code_bridge`, `code_attributes` |
| aggregate it | `aggregate`, `build_aggregate`; `AggregateSpec`, `AggregateReport` |
| place × time | `cube` (docs/plans/cubes.md) |
| reference data | `load_population`, `load_reference`, `load_field`, `field_rate`, `grade_cells`, `census_tracts`, `tract_population`, `tract_aggregates`, `tract_dictionary`, `tract_weighting_area`, `weighting_area_table`, `cep_points`, `record_places`, `climate_daily`, `climate_weekly`, `procedure_history`, `procedure_window`, `tuss_terms`, `tuss_sigtap`, `read_modelled` |
| places | `municipality_point`, `distance_km` |
| rates | `age_standardised_rates`, `indirect_standardised` |
| how far to trust it | `race_reliability` |
| the local store | `resource_manager`, `Settings`, `load_settings`, `build_lake`; `ResourceManager`, `ResourceStatus` |
