# pegasus_data: architecture

Generated from `model.yml` (commit cfcf32bc). Do not edit: change the model.

## Concepts

- **field**: a context field: a named place x year quantity read by `load_field`
- **role**: a column's role: the `<entity>.<property>` it states (`compare:` in a roles file)
- **edition**: a channel a publisher issues a dataset through under its own content rule (`curation/editions.yml`; SINAN's DBC tree and its Dados Abertos exports; ADR-0256)
- **source**: a data source: a system or publisher (DATASUS, IBGE, SIDRA; `sources/`)
- **DATASUS**: The Ministry of Health's IT department, which publishes the administrative records of Brazil's public health system as files on `ftp.datasus.gov.br`. It publishes no index and no machine-readable sche
- **System**: One of DATASUS's information systems: SIH (hospital admissions), SIA (outpatient production), SIM (deaths), SINASC (live births), SINAN (notifiable diseases), CNES (establishments) and about fourteen 
- **Dataset**: One kind of record a system publishes, such as `SIH.RD` (AIH Reduzida, one row per admission) or `CNES.ST` (one row per establishment per month). A dataset is an institutional declaration, not a direc
- **Series**: The dataset code as it is spelled in filenames, before the ontology binds it (`RD`, `PASP2509A`, `SISCAN_CITO_COLO_2013`). Only 181 of 1,505 observed spellings are clean codes. *Prevents:* using a spe
- **Binding (ontology)**: The mapping of an observed `(system, series)` pair onto a declared dataset, recording which rule fired (declared alias, filename, archive member, year suffix, template). An ambiguous bare code binds t
- **Ontology**: The declared systems and datasets in `curation/ontology.yml`, with the rules that bind the crawl to them (`ontology.py`). A dataset may have zero files. *Prevents:* identity that changes whenever DATA
- **UF**: *Unidade federativa*, one of Brazil's 27 states (including the Federal District), written as two letters (`AC`) or a two-digit code (`12`). Most DATASUS files are split by UF in the filename. *Prevent
- **Competência**: The month a record was billed or reported (`AAAAMM`), which is the coordinate DATASUS publishes by. It is not the date of the event: an admission in December is billed in January, and 7.44% of the adm
- **Publication coordinate**: Where a record sits in DATASUS's publication scheme: system, dataset, UF, competência or year, archive member. `query()`'s `period` and `geography` select publications by these coordinates. *Prevents:
- **Stratum**: `(system, series, year)`, the unit of schema evidence: one census entry records which schema its files carry. *Prevents:* concluding a schema from one file (defect D2).
- **Schema signature**: A hash of a file's ordered field list, names and types. Two files with the same signature share a column layout. *Prevents:* pooling files whose columns differ as though they were one table.
- **Schema generation**: One schema signature within a dataset, reported with the columns added and dropped against the previous one. SIH-RD has twenty, from 35 to 114 columns. *Prevents:* pooling years across a boundary wher
- **Family**: `(system, series, edition, schema_signature)`, the unit of data: one family spans every year that shares a layout. A schema change starts a new family. *Prevents:* one schema change corrupting a whole
- **Representation**: One physical form of a family's data: `.dbc`, `.csv.zip`, `.duck`, a member of an archive. One global selector chooses the cheapest readable form per logical publication, and a contradiction between f
- **Edition**: A channel through which the publisher issues a dataset under its own content rule: which records, which columns, when refreshed. SINAN's DBC tree (`datasus`, the default) and its Dados Abertos exports
- **Archive member**: One file inside a container: an APAC `.exe` holds seven DBF members, seven datasets. Members are first-class rows. *Prevents:* keeping one "best" member and discarding six datasets.
- **Header census**: Reading every stratum's schema from the first few KB of a file (the DBF header, stored uncompressed ahead of a `.dbc` payload) by a ranged fetch. 19.23 MB instead of 183 GiB of decodes. A census strat
- **Blob**: A fetched file, stored in `blobs/` under the SHA-256 of its content. *Prevents:* downloading the same bytes twice when DATASUS moves or mirrors a file (ADR-0004).
- **Catalog**: The SQLite database (`_catalog/catalog.sqlite`) holding everything discovered, decided or left open: files, strata, families, dictionary, bindings, curation, open questions, build outcomes. The mainta
- **Lake**: The Parquet store of decoded records, `lake/<system>/<family_id>/uf=<UF>/year=<YYYY>/`, plus reference tables under `lake/reference/`. Each partition is replaced whole and staged. *Prevents:* decoding
- **Coverage gap**: A recorded row saying something could not be read: a directory that would not list, a file that timed out or would not decode. *Prevents:* a failure becoming an absence. Missing is not zero.
- **Codelist**: A table from code to label, such as `SEXO.CNV` or `CID10`. It belongs to a system and a validity window, and it is bound to fields separately, because one codelist serves several fields. *Prevents:* t
- **Codelist binding**: A row in `field_codelists` saying a codelist can decode a field, with its source, confidence and measured decode rate. `.DEF` binds generously (145 tables to one municipality column), so bindings are 
- **Vintage / validity window**: The period for which a codelist row is true, `valid_from`/`valid_to`, read from a kit's filename (`TAB_SIH_199201-199712`). Codes are reworded and reassigned, and municipalities are created and merged
- **CNV**: TabNet's codelist format: a header with the number of categories and the code width, then label and match-expression rows. The last matching rule wins. *Prevents:* labelling every record "Ignorado" by
- **DEF**: TabNet's tabulation definition: which data files it reads (`A`), which fields tabulate as rows, columns or selections against which `.CNV`, and which are additive measures (`I`, the Ministry's own sta
- **TAB kit**: A `TAB_<SYSTEM>*.zip` (or `.rar`) bundle of `.CNV`, `.DEF` and lookup `.DBF` files for DATASUS's DOS tabulator. Its filename names its validity window. *Prevents:* missing the dictionary DATASUS did p
- **TabNet / TabWin**: DATASUS's tabulation programs (web and desktop). Their published tables are the independent figure a count is checked against, and their files are the richest source of meaning on the tree. *Prevents:
- **Authority ladder**: The order in which claims about meaning are merged, lowest number winning: `manual`(0), `cnv`/`layout_doc`(1), `def`(2), `sigtap`(3), `dbf_lookup`(4), `demas_api`(5), `pdf`(6), `community` and `semant
- **Curation**: The version-controlled YAML under `src/pegasus_data/curation/`: what each system and dataset is, what one row is, each variable's meaning and decoder, join keys, geography roles, aggregate recipes. It
- **Code system (`code_system`)**: A per-variable rendering rule: `internal` (the label replaces the code), `external` (code and label, because the code is a join key such as a municipality or ICD code), `none` (as typed). *Prevents:* 
- **Label pack**: `resources/labels.parquet`, the semantic layer compiled small enough to ship: 3,654,320 versioned label runs across 2,238 codelists, about 30 MB. Registries are held back by declared role. *Prevents:*
- **Codelist kind**: (Declared as `role:` in the codelists file.) What kind of thing a codelist is, declared in `curation/codelists.yml`: `enumeration`, `classification`, `geography`, `registry` (held back), `crosswalk`. 
- **Undecoded**: A code with no mapping, left as the raw code and reported as a named, countable gap (`categorical_undecoded`). *Prevents:* a plausible guess, which is worse than a gap because nothing downstream can s
- **Sentinel**: A code meaning "unknown", "ignored", "abroad" or "state-level", such as `9`, `999999` or `120000`. Sentinels are per field: `9` is missing in one column and a category in another. In geography they ar
- **Constant column**: A column holding one value on every non-null row, such as `DIAG_SECUN = '0000'` in SIH's current generation. It is flagged, not labelled. *Prevents:* 3,784 rows of a retired placeholder being counted 
- **Relation (semantic)**: A typed statement about a field: `label_of` (its identity label), `rollup_to` (a coarser level, such as municipality → health region), `attribute_of` (a property, such as "is a capital"). Another iden
- **Adjudication**: The queue in which unresolved semantic uncertainty becomes a work item with its evidence: `pegasus-data adjudicate show|export|apply` records a reviewed decision as a local relation. *Prevents:* a tru
- **Dimension**: A requested derived column over a field, such as `MUNIC_RES.health_region` or `DIAG_PRINC.chapter`, produced from a `rollup_to` or `attribute_of` relation valid for each row's vintage. *Prevents:* rol
- **Crosswalk**: A mapping from one identifier to another, such as CNES↔CNPJ, requested explicitly as an enrichment. It keeps the raw value, is temporal, returns null with a status on ambiguity, and changes row count 
- **Join key**: An identifier shared across datasets (AIH, CNES, APAC), declared in `curation/joins.yml` with each side's rows per key and the axis it is versioned by. *Prevents:* counting professional acts while bel
- **Personal identifier**: A column holding a CPF, CNS, name, birth date or postcode. It passes through unmodified and is flagged. *Prevents:* a library hiding the evidence that the Ministry publishes identifiable data (ADR-003
- **Semantic axes**: The curated statement of which column in a dataset carries the geography and the time, and what role each plays (`residence`, `occurrence`, `facility`, …). Axes inherit within a system; grain does not
- **Structural absence**: A selected column that a schema generation does not carry, null-filled and listed in the query report and Arrow metadata. *Prevents:* a union across generations hiding which years could not have held 
- **Bundle**: A packed copy of the semantic layer (`pegasus-data pack`) for use without a crawl, restored additively and by column name. *Prevents:* translation depending on the FTP server being up.
- **Resource tiers**: A: shipped code, curation and bootstrap resources. B: compiled runtime semantics (label pack, crosswalk, bindings, query capabilities). C: maintainer build state, never shipped. D: user-local state (b
- **Staging**: Writing a replacement beside its target under a unique token and swapping it in by rename, keeping the old one aside for rollback, one reader-visible unit (a partition directory) at a time. *Prevents:
- **Grain**: What one row of a dataset is: an admission, a death, an establishment-month. *Prevents:* `COUNT(*)` meaning establishments where it counts establishment-months.
- **Measure**: A declared quantity in an aggregate recipe (`admissions`, `deaths`, `los`, `beds`), with its kind (`count`, `sum`, `mean`, `moments`, `logmoments`, `min`, `max`; a rate is two sums), source columns an
- **Accumulator state (monoid)**: What an aggregate stores instead of a finished number: `los_n` and `los_sum`, not a mean. Each kind's state merges by a commutative, associative operation with an identity (a monoid), so any roll-up i
- **Pushforward**: Applying a map of keys (municipality → health region, sex → Total) to cells and merging the states that land on the same key. Valid only when the map is total and single-valued; otherwise the unmapped
- **Cuboid / base cuboid**: One choice of level per dimension is a cuboid; the artifact materialises only the finest (base) one, and every other view is derived from it. *Prevents:* a "Total" computed separately that disagrees w
- **Stock vs flow**: A flow happens during a period (admissions) and adds up over time. A stock is a level at an instant (beds, rooms) and does not: summed over months it becomes "bed-months". Stocks are refused over time
- **Recipe (aggregate spec)**: A YAML file under `curation/aggregates/` naming a dataset, its geography and time bindings, dimensions and measures. `aggregate-suggest` reports the evidence for choosing dimensions and does not write
- **Artifact**: A built aggregate: its cells, a manifest recording every qualifier the build applied (UF scope, years, partial periods, support) and a fingerprint over spec, source digests, curation, engine and geogr
- **Support mask**: Which cells could have been observed at all, from column availability and the build's scope. *Prevents:* "not observed" rendered as zero.
- **Membership**: Which supramunicipal unit a municipality belongs to, compiled per classification, publishing system and window, with the authority (IBGE or DATASUS) that defines it. *Prevents:* a roll-up through one 
- **Capabilities**: The descriptor `capabilities()` projects for the frontend: datasets, dimensions and their levels, measures as components and a formula, roll-up targets, spatial coverage, denominator compatibility. It
- **Denominator compatibility**: Whether a population denominator is valid for a geography role: yes for `residence`, `patient`, `area`; no for facility or occurrence roles. *Prevents:* a small town with a regional hospital shown at 
- **Cube**: One measure observed over place × period × strata, in one long shape (place, period, strata, value, status, unit, source) and served by `cube()`; named by where it comes from (`sidra:5938/37`, `record
- **Field (context field)**: A named place × year quantity served by `load_field`; being folded into cubes, of which the SIDRA and series fields are already views. Not to be confused with a record's column (`field_name` in the ca
- **`serve/`**: The HTTP transport over the library, first written for the now-deprecated `../pegasus_view`, which no longer shapes it (`/health`, `/datasets`, `/datasets/{a}/capabilities`, `/population`, `/geo/membe
- **Record identity**: `(_blob_sha256, _row)`: the content hash of the source file and the record's ordinal in it, counted before any filtering. Survives re-downloads because the blob store is content-addressed. *Prevents:*
- **Role**: The property a column states about an entity, `<entity>.<property>`: SINASC `DTNASCMAE` is `mother.birth_date`; SIH `NASC` is `patient.birth_date`. Declared as a column's `compare:` in its roles file 
- **Link spec**: A declared linkage in `curation/links.yml`: two sides, passes, the negative control and held-out validations. *Prevents:* a linkage that exists only in a notebook and cannot be re-run at another scope
- **Pass**: One 1:1 join on one key, in a cascade from strictest to loosest; each pass sees only the records earlier passes left unlinked. *Prevents:* a loose key claiming records a strict key would have linked c
- **Negative control**: The same pass over the same remaining records, with one key deliberately shifted (a birth date by 7 days). Every pair it finds is a coincidence, so its count estimates the chance pairs in the real pas
- **Chance rate**: Control pairs as a percentage of real pairs, per pass and over the kept passes. *Prevents:* reporting a link count without its error.
- **Verdict**: Viable (every kept pass ≤ 5% chance, best held-out agreement ≥ 90%), use with caution (≤ 20%, ≥ 75%), not viable; fixed before any result (ADR-0107). *Prevents:* thresholds tuned to make a result look
- **Bits of identity**: The entropy of a key: how many yes/no questions it answers. Singling out one of N records takes log2(N) bits; a key short of that leaves collisions. *Prevents:* building a linkage that cannot be uniqu

## Layers and components

### base

- `_bounded.py`: A process cache that holds at most ``maxsize`` entries, the least recently used evicted first.
- `_geometry.py`: Geometry repair shared by the readers of the municipal mesh (`proximity`, `sources.ibge_grade`).
- `_lazy.py`: A module imported on its first use, for heavy imports a command may never need.
- `_vintage.py`: Source-vintage intervals without invented temporal precision.
- `config.py`: Runtime configuration: where things live, how hard we push the server.
- `duckdb_session.py`: The one place a DuckDB connection is opened (ADR-0245).
- `formats.py`: What a file suffix means, declared once.
- `identifiers.py`: Identifiers of legal entities and persons: what they are, and keeping them out of labels.
- `locate.py`: Where the data goes, and who decided.
- `textenc.py`: Codepage detection for a 35-year-old, multi-vintage archive.
- `transport.py`: The one transport for every byte that is not on the DATASUS FTP tree (ADR-0188).

### ingest

- `acquire/`: Layer package.
- `catalog/`: Layer package.
- `concurrency.py`: How many transfers run at once: found by the throughput they give, not fixed.
- `decode/`: Layer package.
- `discovery/`: Layer package.
- `inventory/`: Layer package.
- `persist/`: Layer package.
- `profile/`: Layer package.
- `progress.py`: No stage may hang silently: a per-item deadline and a heartbeat (§A).
- `raw_text.py`: The value as filed, kept where it says more than the typed value: a render learned per column and per landing.

### meaning

- `_age.py`: Age, decoded into one number: years, fractional (ADR-0070).
- `_request.py`: What a request asks for, checked before any byte is fetched.
- `_resources.py`: Versioned runtime resources and optional local registry state.
- `geography.py`: Supramunicipal geography: which region a municipality belongs to.
- `labelpack.py`: The label layer, distilled small enough to ship.
- `lookups.py`: Code -> label lookups: the reference tables a rendered column is decoded with.
- `normalize/`: Layer package.
- `ontology.py`: The data ontology: what the systems and datasets ARE, and how the crawl binds to them.
- `registry.py`: Registries (establishments, units, teams) from DATASUS's own current kit (ADR-0086).
- `semantics/`: Layer package.
- `sidra/`: The general SIDRA interface: IBGE's aggregates as a registry, a request planner and a long fact store.
- `sources/`: External sources beside DATASUS (IBGE, INMET, S2iD, ANS, INEP, TabNet, ...). Their bytes come through `pegasus_data.transport`.

### read

- `_availability.py`: When a column existed — as distinct from when it was filled in.
- `_dictionary.py`: The dictionary for a fetched table: what each column is, in English.
- `_explore.py`: What is on DATASUS — answered without downloading anything.
- `_query_engine/`: ``query()`` and ``plan()``: source intent before source mechanics.
- `api.py`: The public surface (§9).
- `build.py`: Build stages: normalise into the lake, ingest denominators, ingest the API.
- `conditions.py`: Record conditions: a topic that is a CONDITION on a record's typed fields, written on roles (ADR-0193).
- `crosswalk.py`: Typed, temporal and cardinality-safe identifier crosswalks.
- `extract.py`: Filtered extracts: the records of a dataset whose code columns hold declared codes, read file by file, kept in the dataset's one extract store (ADR-0236).
- `intake.py`: Intake of the sources that are not on the DATASUS FTP: one mechanism, declared (ADR-0162).
- `pipeline.py`: Stage orchestration: each stage is independently runnable, resumable, idempotent.
- `population_extension.py`: A population series carried past its last published year by another series' growth, as ``curation/populations.yml`` declares it (``builder: extended``, ``extends:``; ADR-0252).
- `presentation.py`: How a result is shown: one declarative step, applied last (ADR-0084).
- `providers.py`: What the query planner says of the resources a route requires (``curation/joins.yml`` ``requires:``).
- `render_groups.py`: One vintage-scoped rendering operation, shared by every public reader.
- `representations.py`: Choose one physical representation for each logical publication of one edition.
- `retrieve.py`: One call, DATASUS to a table you can read.
- `snapshot.py`: Snapshots: the versions of files DATASUS rewrites in place (ADR-0141).
- `view.py`: Rendering: turning stored codes into something a person can read (§5).

### derive

- `_aggregate.py`: `aggregate()` — persistent, composable, geography × time analytical cells.
- `capabilities.py`: What a client may legitimately do with an artifact, projected from curation.
- `careflow.py`: What a care-flow graph says about places: self-sufficiency, catchments, communities, health regions.
- `concepts.py`: The concept index: which sources hold a condition's codes, in which role, measured on what they publish.
- `cubes.py`: The cube: one measure observed over place × period × strata, the one space × time object (docs/plans/cubes.md).
- `fields.py`: Context fields: IBGE's municipal statistics as a place × year layer.
- `linkage/`: Record linkage: records about the same person across systems (ADR-0107).
- `measures.py`: The aggregation algebra: what may be combined, and along which axis.
- `modelled.py`: The modelled tier: estimates, typed as estimates, never in place of an official series.
- `proximity.py`: Proximity graphs between municipalities, as edge lists (handoff §6; DESIGN §4).
- `quality.py`: Where a field's values cannot be taken at face value, measured from the data.
- `rates.py`: Crude, directly and indirectly age-standardised rates over the Ministry's denominator.
- `suggest.py`: Suggest an aggregate recipe from what the data and the curation already know.
- `workbook.py`: A built aggregate artifact as a presentable Excel workbook.

### describe

- `_compendium.py`: ``compendium()`` — a portable map of DATASUS, as one SQLite file.
- `_holdings.py`: What the data home holds against what describes it, variable by variable (docs/plans/recon.md, gap 2).
- `_info.py`: ``info()`` — metadata on any node of the ontology.
- `_manual.py`: The manual: the home's map written as plain text files an agent greps and reads (docs/plans/agent-interface.md).
- `_search.py`: ``search()``: find anything pegasus_data holds or can do, by what it means.
- `_translate.py`: Decode DATASUS data you already have.
- `_unknowns.py`: `gaps()` and `questions()` — what the module cannot tell you.
- `adopt.py`: Adopt another data home into this one: one machine, one home.
- `verify.py`: The §12 regression assertions, as runnable checks.

### studies

- `studies/`: Modelled products built on the data: the population account, its tensor, backcast and forecast, the race confusion models, registration completeness and the SUS-dependent population. Nothing below thi

### entry

- `__init__.py`: pegasus_data: Brazil's DATASUS public health data, with its meaning attached.
- `cli/`: The ``pegasus-data`` command line. `RUNBOOK.md` is its manual.
- `serve/`: HTTP transport over the existing library. No analysis lives here.

## Capabilities: each job and its one home

| Job | Home | Still done beside it |
|---|---|---|
| open a DuckDB connection (memory limit, spill directory) | duckdb_session.py | 0 |
| open an archive (zip, RAR, 7z, tar, LHA) | decode/archives.py, decode/lha.py | 13 |
| read a spreadsheet (xls, xlsx, ods) as a table | decode/spreadsheet.py | 7 |
| make an HTTP request (retries, pacing, resume, the browser agent) | transport.py | 1 |
| open an FTP connection | discovery/ftp_client.py | 0 |
| fold a name for comparison (accents, case, hyphens) | textenc.py | 1 |
| read a curation YAML | semantics/curation.py | 0 |
| ask the machine how much memory is free (admission, floors) | decode/admission.py, duckdb_session.py | 5 |
| put a finished file in place of another (a reader may hold the old one: Windows refuses) | persist/staging.py | 5 |
| read a dataset | **done** (ADR-0073): `query` is the one door; the engines are internal; one identifier res | 0 |
| prepare and finish a read | **done** (2026-11-21): one `ReadRequest` and one `finish` (`_query_engine/request.py`); th | 0 |
| decide a column's codelist | **done** (ADR-0061, ADR-0072): curation, then one stored binding per family and field | 0 |
| bootstrap a fresh catalog | **done** (ADR-0067): `Catalog.__init__` installs the seed | 0 |
| export the semantic layer | **done** (ADR-0075): the seed and label pack ship; `compendium()` is the researcher's map; | 0 |
| describe a thing | **done** (ADR-0216): `compendium` is the one map (`_compendium.current`, the home's copy); | 0 |
| decide a file's system | **examined** (2026-10-04): not duplicates but three layers. `naming.system_from_path` is t | 0 |
| convert an age | **done** (ADR-0070): `_age.years_column` only, fractional years from measured units | 0 |
| query capabilities | **done** (2026-10-04): `capabilities.py` is what a client may do with an aggregate; `_quer | 0 |
| a `Catalog` | **done** (2026-10-04): `Catalog` is the public door; the SQLite store is `catalog/store.Ca | 0 |
| re-export the query engine | **done** (ADR-0073): `_query_engine/` only | 0 |
| stock time reducers | **done** (2026-10-04): `_aggregate` reduces a stock over time (OQ-14); the workbook (`work | 0 |
| choose a publication's files | **done** (2026-11-21): `representations.select_publications` returns each family's selecte | 0 |
| know what the home holds of a file | **done** (ADR-0236): one holding per file (`persist/held.py`): the lake whole, or the extr | 0 |
| write a derived file | **done** (ADR-0224): `persist/kept.py` (`write_atomic`, `kept`, `cap_by_recency`) | 0 |
| check a declaration's keys | **done** (ADR-0223): one declared shape per kind of file (`semantics/schema.py`), checked  | 0 |
| spell a dataset id; read a curation YAML; reach a server | **done** (2026-11-09): `ontology.dataset_key`; `semantics.curation.read_yaml(missing_ok=)` | 0 |
| keep the home's map current | **done** (ADR-0241): one file per fingerprint, a 30-minute life for a rebuild, started out | 0 |
| open an archive | **done** (ADR-0242): `decode.archives.ArchiveFile` for an archive on disk read member by m | 0 |
| open a DuckDB connection | **done** (ADR-0245): `duckdb_session.connect`, a memory limit and the home's spill directo | 0 |
| read a spreadsheet | **partly done** (ADR-0243): `decode/spreadsheet.py` is the reader of a sheet as text cells | 0 |
| place a municipality written by code | **done** (ADR-0249): `geography.place_six` (a state of one municipality is that municipali | 0 |
| place a municipality written by name | **done** (ADR-0244): `geography.municipality_name_keys`: IBGE's current names, the names i | 0 |

## Seams: how a thing of a kind enters

- **a data source or dataset** enters as a declaration in curation/intake.yml (origin, format, columns, place, period, fields). Not: a module per source under sources/; a branch in code for one source's quirk.
- **a file format to decode** enters as one reader per format under decode/ (transport.py for what arrives over HTTP). Not: a reader inside the module that needs it.
- **a place-by-year quantity** enters as a declaration in curation/fields.yml. Not: a loader function per field.

## Contracts: 136 exported names, 31 consumed by other projects

- `Sidra`: abnc2027_neuro
- `availability`: pegasus_project
- `build_extract`: pegasus_project
- `build_lake`: pegasus_project
- `captures`: pegasus_project
- `care_flow_communities`: abnc2027_neuro
- `climate_daily`: nees-gt-ms
- `code_attributes`: pegasus_project
- `concept_index`: pegasus_project
- `condition_codes`: pegasus_project
- `count_events`: pegasus_project, nees-gt-ms
- `extract_table`: pegasus_project
- `field_available`: abnc2027_neuro
- `field_fill`: abnc2027_neuro
- `info`: nees-gt-ms
- `lake_coverage`: nees-gt-ms
- `levels`: nees-gt-ms, abnc2027_neuro
- `link`: pegasus_project
- `load_field`: pegasus_project, abnc2027_neuro
- `load_population`: pegasus_project, nees-gt-ms
- `load_reference`: abnc2027_neuro
- `memberships`: pegasus_project, abnc2027_neuro
- `mesh`: nees-gt-ms, abnc2027_neuro
- `price_index`: nees-gt-ms
- `procedure_history`: nees-gt-ms
- `proximity_graph`: pegasus_project
- `query`: pegasus_project, nees-gt-ms, abnc2027_neuro
- `record_places`: abnc2027_neuro
- `roles`: pegasus_project
- `translate`: pegasus_project
- `treatments`: pegasus_project

## Invariants

- The catalog is the only memory; everything else is derived and rebuildable. *(unchecked)*
- A file's identity is its filename-derived `logical_id`, not its path. *(unchecked)*
- Blobs are content-addressed and immutable; a changed file is a new blob. *(unchecked)*
- Every decode runs where it can be killed; a timeout ends the work. *(unchecked)*
- Writes to the lake are staged and published atomically. *(unchecked)*
- `resources/` is a snapshot of a maintainer's catalog; nothing at runtime writes into the package directory (ADR-0074). *(unchecked)*
- A fresh catalog is the seed (ADR-0067); every door reads the catalog, never a shipped file directly, except the label pack and the geography packs. *(unchecked)*

## Objects: what persists

- **The data home** (owner `config.py`; written by `locate.py`, `adopt.py`): one home per user carrying the blobs, the lake, the work area and the catalog (ADR-0175, ADR-0200)
- **The catalog** (owner `catalog/`): what the tree contains, what things mean, and local state; the only memory, everything else is rebuildable
- **The blobs** (owner `acquire/`): downloaded files, content-addressed, released once the lake holds their version (ADR-0208, ADR-0234)
- **The lake** (owner `persist/`): Parquet partitioned by system, family, schema signature, state and year; replaced versions kept as deltas
- **The extract store** (owner `extract.py`): the records a filter selects from a dataset too large to hold, as disjoint parts (ADR-0236)
- **The SIDRA registry** (owner `sidra/`): IBGE's tables as registered, and every response kept as received (ADR-0142)

## Flows: how a thing travels

- **Crawl and inventory**: discovery/ -> catalog/ -> inventory/
- **A read**: _query_engine/ -> retrieve.py -> acquire/ -> decode/ -> normalize/ -> view.py -> persist/
- **The semantic build**: semantics/ -> labelpack.py -> persist/
- **Aggregates and the frontend**: _aggregate.py -> cubes.py -> serve/

Log: 256 decisions; 132 name a file that exists and are in force; 124 justify no present file.
