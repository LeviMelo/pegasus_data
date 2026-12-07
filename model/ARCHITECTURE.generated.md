# pegasus_data: architecture

Generated from the model (commit 8d58f063). Do not edit: change the model.

## Parts

- **pegasus_data**: `src/pegasus_data/`

## Principles

- **PRIN-never-guess-a-code**: None *(enforced by: ['read-a-sex-from-its-label', 'give-a-code-its-label-by-hand', 'tests/test_guard_meaning.py'])*
- **PRIN-missing-is-not-zero**: None *(enforced by: ['treat-a-missing-value-as-zero', 'tests/test_measures.py', 'tests/test_guard_principles.py'])*
- **PRIN-missing-column-raises**: None *(enforced by: ['tests/test_api.py', 'tests/test_guard_principles.py', 'tests/test_guard_filters.py'])*
- **PRIN-labels-at-read-time**: None *(enforced by: ['tests/test_api.py', 'tests/test_guard_principles.py'])*
- **PRIN-exact-width**: None *(enforced by: ['pad-a-code-to-a-width', 'place-a-municipality-written-by-code', 'tests/test_guard_meaning.py'])*
- **PRIN-place-municipality-by-the-rule**: None *(enforced by: ['place-a-municipality-written-by-code', 'tests/test_guard_meaning.py'])*
- **PRIN-codelist-keyed-by-system**: None *(enforced by: tests/test_view.py)*
- **PRIN-sentinels-per-field**: None *(enforced by: ['tests/test_normalize.py', 'tests/test_guard_principles.py'])*
- **PRIN-keep-the-raw-value**: None *(enforced by: ['tests/test_api.py', 'tests/test_guard_principles.py'])*
- **PRIN-record-source-conflicts**: None *(enforced by: ['tests/test_semantics.py', 'tests/test_guard_principles.py'])*
- **PRIN-period-geography-select-publications**: None *(enforced by: ['tests/test_guards.py', 'tests/test_guard_principles.py'])*
- **PRIN-official-values-not-recomputed**: None *(enforced by: ['tests/test_normalize.py', 'tests/test_guard_principles.py'])*
- **PRIN-identifiers-pass-through**: None *(enforced by: ['tests/test_guard_principles.py'])*
- **PRIN-aggregates-are-sums**: None *(enforced by: ['tests/test_measures.py', 'tests/test_guard_principles.py'])*
- **PRIN-data-facts-are-declared**: None *(enforced by: ['branch-on-a-system-name'])*
- **PRIN-paths-from-the-home**: None *(enforced by: ['build-a-path-in-the-home', 'tests/test_guard_meaning.py'])*
- **PRIN-one-home-per-job**: None *(enforced by: ['parse-a-number-written-as-text', 'band-an-age-or-a-number', 'read-a-period', 'spell-a-dataset-id', 'read-a-sex-from-its-label', 'open-a-duckdb-connection-memory-limit-spill', 'open-an-archive-zip-rar-7z-tar', 'read-a-spreadsheet-xls-xlsx-ods-as', 'make-an-http-request-retries-pacing-resume', 'open-an-ftp-connection', 'fold-a-name-for-comparison-accents-case', 'read-a-curation-yaml', 'ask-the-machine-how-much-memory-is', 'put-a-finished-file-in-place-of', 'convert-an-age', 'write-a-derived-file', 'place-a-municipality-written-by-code', 'hash-a-file-s-bytes', 'open-a-parquet-dataset', 'treat-a-missing-value-as-zero', 'pad-a-code-to-a-width', 'branch-on-a-system-name', 'build-a-path-in-the-home', 'give-a-code-its-label-by-hand'])*
- **PRIN-layers**: None *(enforced by: scripts/layers.py)*

## Concepts

- **field**: a context field: a named place x year quantity read by `load_field`
- **role**: a column's role: the `<entity>.<property>` it states (`compare:` in a roles file)
- **edition**: a channel a publisher issues a dataset through (below)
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
- **Header census**: Reading every stratum's schema from the first few KB of a file (the DBF header, stored uncompressed ahead of a `.dbc` payload) by a ranged fetch: 19.23 MB of reads instead of decoding the tree. A cens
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
- **Label pack**: `resources/labels.parquet`, the semantic layer compiled small enough to ship: about 4.2 million versioned label runs, about 29 MB. Registries are held back by declared role. *Prevents:* a fresh instal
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
- **Semantic axes**: The curated bindings of a dataset's place and time (`residence`, `occurrence`, `facility`, …). A binding names roles, and each dataset resolves them through its own roles file, so SIM's residence is `
- **Structural absence**: A selected column that a schema generation does not carry, null-filled and listed in the query report and Arrow metadata. *Prevents:* a union across generations hiding which years could not have held 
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
- **Capabilities**: The descriptor `capabilities()` projects for callers (`serve/`, `workbook`, the map): datasets, dimensions and their levels, measures as components and a formula, roll-up targets, spatial coverage, de
- **Denominator compatibility**: Whether a population denominator is valid for a geography role: yes for `residence`, `patient`, `area`; no for facility or occurrence roles. *Prevents:* a small town with a regional hospital shown at 
- **Cube**: One measure observed over place × period × strata, in one long shape (place, period, strata, value, status, unit, source) and served by `cube()`; named by where it comes from (`sidra:5938/37`, `record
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
- `_vintage.py`: Source-vintage intervals without invented temporal precision. (1 decisions)
- `config.py`: Runtime configuration: where things live, how hard we push the server. (3 decisions)
- `duckdb_session.py`: The one place a DuckDB connection is opened (ADR-0245). (1 decisions)
- `formats.py`: What a file suffix means, declared once.
- `identifiers.py`: Identifiers of legal entities and persons: what they are, and keeping them out of labels. (3 decisions)
- `locate.py`: Where the data goes, and who decided. (3 decisions)
- `textenc.py`: Codepage detection for a 35-year-old, multi-vintage archive.
- `transport.py`: The one transport for every byte that is not on the DATASUS FTP tree (ADR-0188). (2 decisions)

### ingest

- `acquire/`: Downloads into the content-addressed blob store: cache.py (the store, sha256_file), fetcher.py (bounded concurrent downloads, unchanged files skipped; an FTP failure falls back to the mirror, recorded as mirror:<url>, ADR-0122). (6 decisions)
- `catalog/`: The SQLite catalog, the only memory: store.py (CatalogStore: migrations, upserts, history; shared()/memo(), one read-only connection per process, reads remembered until data_version moves, ADR-0163), seed.py (exports the seed and installs it into a fresh catalog, ADR-0067). (5 decisions)
- `concurrency.py`: How many transfers run at once: found by the throughput they give, not fixed. (1 decisions)
- `decode/`: One reader per format, run where it can be killed: service.py (decode_source, the entry), registry.py (dispatch by content probe), base.py, dbc/dbf/lha/duckdb_/text_ readers, archives.py (the one opener of an archive, ADR-0242), spreadsheet.py (the one reader of a sheet, ADR-0243), header.py (DBF headers for the census), duckdb_remote.py (a remote database's tables by ranged reads), isolation.py and _worker.py (killable workers), admission.py (machine-wide decode slots and a free-RAM floor), _native/ (the PKWare DCL decompressor). (17 decisions)
- `discovery/`: The crawl of the FTP tree: ftp_client.py (the one FTP connection; listing verb per directory), crawler.py (concurrent, resumable), listing.py, reconcile.py (moves and disappearances; a crawl that would withdraw a large share fails), https_client.py (the S3 mirror fallback, ADR-0122). (7 decisions)
- `inventory/`: What each file is, from its name and header: naming.py (system, series, UF, date, part, logical_id), systems.py (resolve_system), build.py, strata.py, schemas.py (the header census by ranged reads), families.py (one family per schema signature and edition). (15 decisions)
- `persist/`: What is kept: lake.py (writes the lake, reads it from the catalog's list of partitions), staging.py (atomic publish), kept.py (the one way a derived file is kept: write_atomic, kept, cap_by_recency, ADR-0224), held.py (what the home holds of each published file, ADR-0236), versions.py (replaced versions as deltas), cluster.py (row order of a closed partition, ADR-0239), duck.py (DuckDB views), reference.py (version-scoped code tables with the label pack as fallback), decisions.py (label substitutions). (30 decisions)
- `profile/`: Streaming per-field profiles: accumulators.py, detectors.py (semantic detectors), drift.py (schema drift), runner.py. (2 decisions)
- `progress.py`: No stage may hang silently: a per-item deadline and a heartbeat (§A). (1 decisions)
- `raw_text.py`: The value as filed, kept where it says more than the typed value: a render learned per column and per landing. (3 decisions)

### meaning

- `_age.py`: Age, decoded into one number: years, fractional (ADR-0070). (5 decisions)
- `_request.py`: What a request asks for, checked before any byte is fetched. (1 decisions)
- `_resources.py`: Versioned runtime resources and optional local registry state. (1 decisions)
- `geography.py`: Supramunicipal geography: which region a municipality belongs to. (11 decisions)
- `labelpack.py`: The label layer, distilled small enough to ship. (8 decisions)
- `lookups.py`: Code -> label lookups: the reference tables a rendered column is decoded with. (9 decisions)
- `normalize/`: Records into typed columns: engine.py (vectorised normalisation driven by the ledger; MissingColumnError), types.py (to_number, cast_numeric), time.py (the one period module: competencia arithmetic, date readers, epidemiological weeks), geo.py (6- and 7-digit municipality codes, check digit). (9 decisions)
- `ontology.py`: The data ontology: what the systems and datasets ARE, and how the crawl binds to them. (2 decisions)
- `registry.py`: Registries (establishments, units, teams) from DATASUS's own current kit (ADR-0086). (6 decisions)
- `semantics/`: Meaning: harvest (tabkit, cnv_parser, def_parser, defnames, pdf_harvest), dictionary.py (merge by authority), curation.py (loads curation/, read_yaml), schema.py (each curation file's declared keys, ADR-0223), label_bindings.py (decide, the one label decision, ADR-0082), bindings.py, ledger.py, relations.py, column_roles.py, event_types.py, categories.py, editions.py, epoch.py, grids.py, through.py, code_structures.py, coverage.py, gaps.py, icd.py, intake_declarations.py, reference.py. (72 decisions)
- `sidra/`: The general SIDRA interface: IBGE's aggregates as a registry, a request planner and a long fact store. (7 decisions)
- `sources/`: External sources beside DATASUS (IBGE, INMET, S2iD, ANS, INEP, TabNet, ...). Their bytes come through `pegasus_data.transport`. (19 decisions)

### read

- `_availability.py`: When a column existed — as distinct from when it was filled in. (1 decisions)
- `_dictionary.py`: The dictionary for a fetched table: what each column is, in English.
- `_explore.py`: What is on DATASUS — answered without downloading anything. (1 decisions)
- `_query_engine/`: ``query()`` and ``plan()``: source intent before source mechanics. (15 decisions)
- `api.py`: The lake doors behind query(): the Catalog facade, describe, load, scan, export, open_lake (with lake_holdings), read_lake, write_table, load_population, load_reference. (3 decisions)
- `build.py`: Build stages: normalise into the lake, ingest denominators, ingest the API. (10 decisions)
- `conditions.py`: Record conditions: a topic that is a CONDITION on a record's typed fields, written on roles (ADR-0193). (4 decisions)
- `crosswalk.py`: Typed, temporal and cardinality-safe identifier crosswalks. (4 decisions)
- `extract.py`: Filtered extracts: the records of a dataset whose code columns hold declared codes, read file by file, kept in the dataset's one extract store (ADR-0236). (2 decisions)
- `intake.py`: Intake of the sources that are not on the DATASUS FTP: one mechanism, declared (ADR-0162). (13 decisions)
- `pipeline.py`: Stage orchestration: each stage is independently runnable, resumable, idempotent. (1 decisions)
- `population_extension.py`: A population series carried past its last published year by another series' growth, as ``curation/populations.yml`` declares it (``builder: extended``, ``extends:``; ADR-0252). (1 decisions)
- `presentation.py`: How a result is shown: one declarative step, applied last (ADR-0084). (4 decisions)
- `providers.py`: What the query planner says of the resources a route requires (``curation/joins.yml`` ``requires:``).
- `render_groups.py`: One vintage-scoped rendering operation, shared by every public reader. (5 decisions)
- `representations.py`: Choose one physical representation for each logical publication of one edition. (10 decisions)
- `retrieve.py`: One call, DATASUS to a table you can read. (7 decisions)
- `snapshot.py`: Snapshots: the versions of files DATASUS rewrites in place (ADR-0141). (1 decisions)
- `view.py`: Rendering: turning stored codes into something a person can read (§5). (17 decisions)

### derive

- `_aggregate.py`: `aggregate()` — persistent, composable, geography × time analytical cells. (8 decisions)
- `capabilities.py`: What a client may legitimately do with an artifact, projected from curation. (3 decisions)
- `careflow.py`: What a care-flow graph says about places: self-sufficiency, catchments, communities, health regions. (2 decisions)
- `concepts.py`: The concept index: which sources hold a condition's codes, in which role, measured on what they publish.
- `cubes.py`: The cube: one measure observed over place × period × strata, the one space × time object (docs/plans/cubes.md). (9 decisions)
- `fields.py`: Context fields: IBGE's municipal statistics as a place × year layer. (8 decisions)
- `linkage/`: Record linkage: records about the same person across systems (ADR-0107). (26 decisions)
- `measures.py`: The aggregation algebra: what may be combined, and along which axis. (5 decisions)
- `modelled.py`: The modelled tier: estimates, typed as estimates, never in place of an official series. (3 decisions)
- `proximity.py`: Proximity graphs between municipalities, as edge lists (handoff §6; DESIGN §4). (7 decisions)
- `quality.py`: Where a field's values cannot be taken at face value, measured from the data. (1 decisions)
- `rates.py`: Crude, directly and indirectly age-standardised rates over the Ministry's denominator. (1 decisions)
- `suggest.py`: Suggest an aggregate recipe from what the data and the curation already know.
- `workbook.py`: A built aggregate artifact as a presentable Excel workbook.

### describe

- `_compendium.py`: ``compendium()`` — a portable map of DATASUS, as one SQLite file. (6 decisions)
- `_holdings.py`: What the data home holds against what describes it, variable by variable (docs/plans/recon.md, gap 2).
- `_info.py`: ``info()`` — metadata on any node of the ontology. (3 decisions)
- `_manual.py`: The manual: the home's map written as plain text files an agent greps and reads (docs/plans/agent-interface.md). (2 decisions)
- `_search.py`: ``search()``: find anything pegasus_data holds or can do, by what it means. (2 decisions)
- `_translate.py`: Decode DATASUS data you already have. (1 decisions)
- `_unknowns.py`: `gaps()` and `questions()` — what the module cannot tell you. (1 decisions)
- `adopt.py`: Adopt another data home into this one: one machine, one home. (2 decisions)
- `verify.py`: The §12 regression assertions, as runnable checks. (3 decisions)

### studies

- `studies/`: Modelled products built on the data: the population account, its tensor, backcast and forecast, the race confusion models, registration completeness and the SUS-dependent population. Nothing below thi (18 decisions)

### entry

- `__init__.py`: pegasus_data: Brazil's DATASUS public health data, with its meaning attached. (1 decisions)
- `cli/`: The ``pegasus-data`` command line. `RUNBOOK.md` is its manual. (4 decisions)
- `serve/`: HTTP transport over the existing library. No analysis lives here. (3 decisions)

## Capabilities: each job and its one home

| Job | Home | Never in | Still done beside it |
|---|---|---|---|
| read a number written as text (decimal comma or point, optional sign; '1.234,5', '-', blank are null, never 0) | normalize/types.py |  | 1 |
| put values into closed-open bands by edges (age in years to five-year or declared bands; -1/ZIG where unknown) | _age.py |  | 0 |
| read, split or compose a period written as YYYYMM (year, month, ranges, month validity) | normalize/time.py |  | 0 |
| spell a dataset identifier in its one canonical form (SIM.DO -> SIM-DO) | ontology.py |  | 0 |
| read a sex (or another declared category) from a code's whole label, as curation/categories.yml spells it | semantics/categories.py |  | 0 |
| open a DuckDB connection (memory limit, spill directory) | duckdb_session.py |  | 0 |
| open an archive (zip, RAR, 7z, tar, LHA) | decode/archives.py, decode/lha.py |  | 1 |
| read a spreadsheet (xls, xlsx, ods) as a table | decode/spreadsheet.py |  | 0 |
| make an HTTP request (retries, pacing, resume, the browser agent) | transport.py |  | 0 |
| open an FTP connection | discovery/ftp_client.py |  | 0 |
| fold a name for comparison (accents, case, hyphens) | textenc.py |  | 0 |
| read a curation YAML | semantics/curation.py |  | 0 |
| ask the machine how much memory is free (admission, floors) | decode/admission.py, duckdb_session.py |  | 0 |
| put a finished file in place of another (a reader may hold the old one: Windows refuses) | persist/staging.py |  | 0 |
| read a dataset: query() is the one public door; fetch, load and scan are internal engines (ADR-0073) | _query_engine/executor.py |  | 0 |
| prepare and finish a read: one ReadRequest settles what a read asks and one finish renders a source's groups, for the lake (api.read_lake) and the published files (retrieve.read_source) (ADR-0222) | _query_engine/request.py |  | 0 |
| decide which codelist labels a column: semantics.label_bindings.decide, at query time and in compile_bindings (ADR-0061, ADR-0072, ADR-0082; ARCHITECTURE.md section 4) | semantics/label_bindings.py |  | 0 |
| ship the semantic layer: the seed catalog and the label pack; compendium() is the researcher's map; persist/reference the lake's tables (ADR-0075) | labelpack.py, catalog/seed.py |  | 0 |
| describe what the package holds: compendium() is the one map (_compendium.current); search, info, explore, describe and availability read it or are detail views (ADR-0216) | _compendium.py |  | 0 |
| decide a file's system: naming.system_from_path is the path's evidence, systems.resolve_system decides and the inventory stores it, Ontology.bind maps it to a dataset (three layers, examined 2026-10-04) | inventory/systems.py |  | 0 |
| reduce a stock over time (OQ-14): _aggregate does it; the workbook calls it | _aggregate.py |  | 0 |
| choose a publication's files: representations.select_publications returns each family's selected rows for states, years and months, one representation each; the build and retrieve._select_files call it (ADR-0190) | representations.py |  | 0 |
| know what the home holds of a published file: one holding per file, the lake whole or the extract store by predicate (ADR-0236) | persist/held.py |  | 0 |
| check a curation file's keys: one declared shape per kind of file, checked where the file is parsed (ADR-0223) | semantics/schema.py |  | 0 |
| keep the home's map current: one file per fingerprint, a 30-minute life for a rebuild started outside the launcher's job, a stale map says so (ADR-0241) | _compendium.py |  | 0 |
| place a municipality written by name: geography.municipality_name_keys (IBGE's current names, the yearly division's names since 1994, then the source's declared aliases) (ADR-0244) | geography.py |  | 0 |
| convert a recorded age into years (fractional, from measured unit tables): _age.years_column (ADR-0070) | _age.py |  | 0 |
| keep a derived file: write it under a temporary name and swap it in (persist.kept.write_atomic, kept, cap_by_recency; ADR-0224) | persist/kept.py, persist/staging.py |  | 0 |
| place a municipality written by code: geography.place_six / place_municipalities (a state of one municipality is that municipality; 7 digits by the first six; legacy_places) (ADR-0249); geography.six_of gives the 6-digit form of a code already known to be a municipality's seven digits | geography.py, normalize/geo.py |  | 0 |
| hash a file's bytes (SHA-256 in chunks): acquire.cache.sha256_file (sha256_bytes for bytes in memory) | acquire/cache.py |  | 0 |
| open Parquet for a scan (a file, a directory, Hive partitions): persist.parquet.dataset, which reads without pre-buffering (a filtered read of the 3.4 GB population account held 3.8 GB with pyarrow's default, 458 MiB without; 2026-12-06) | persist/parquet.py |  | 0 |
| turn a value that was not observed into 0 (forbidden by PRIN-missing-is-not-zero: carry the null and count it; only a count of nothing is 0) |  |  | 0 |
| pad or strip a code to another width (forbidden by PRIN-exact-width: codes match at their exact width; only TabNet's documented rule pads, in semantics/cnv_parser.py and labelpack.py) | semantics/cnv_parser.py, labelpack.py |  | 1 |
| branch on a system's name in code (forbidden by PRIN-data-facts-are-declared: what differs between systems is declared in curation and read) |  |  | 3 |
| build a path of the data home by hand (forbidden by PRIN-paths-from-the-home: Settings.lake_dir, registry_dir, modelled_dir and the stores' own readers give every path) | config.py, locate.py |  | 0 |
| give a code its label from a hand dict in code ({'1': 'M'}, {'4': 'Parda'}) (forbidden by PRIN-never-guess-a-code: labels come from the codelists through lookups and semantics.categories) | lookups.py, semantics/categories.py |  | 0 |

## Seams: how a thing of a kind enters

- **a data source or dataset** enters as a declaration in curation/intake.yml (origin, format, columns, place, period, fields). Not: a module per source under sources/; a branch in code for one source's quirk.
- **a file format to decode** enters as one reader per format under decode/ (transport.py for what arrives over HTTP). Not: a reader inside the module that needs it.
- **a place-by-year quantity** enters as a declaration in curation/fields.yml. Not: a loader function per field.

## Contracts: 136 exported names, 0 routes


## Invariants

- **INV-catalog-only-memory**: The home's memory is the catalog (what exists, schemas, lineage, the dictionary) and the lake's Parquet, whose downloads are released once written (ADR-0208): neither is recomputed from the other. Everything else (the reference warehouse, cubes, extracts' indexes, the compendium map and the manual) is derived from them and from curation, and deleting it loses time, not facts. The map and manual need the whole home to rebuild (ADR-0258). *(guard: `['tests/test_reference_rebuild.py', 'tests/test_guard_meaning.py']`)*
- **INV-identity-is-logical-id**: A file's identity is its filename-derived logical_id, not its path; moving a file on the server keeps its identity. *(guard: `tests/test_reconcile.py`)*
- **INV-blobs-content-addressed**: Blobs are content-addressed (SHA-256) and immutable; a changed file is a new blob, and identical bytes are one blob. *(guard: `tests/test_pipeline.py`)*
- **INV-decode-killable**: Every decode runs where it can be killed (a worker process) by default; a timeout ends the work and the pool recovers. Decoding in the caller's process is only the explicit setting decode_isolation=False (PEGASUS_DECODE_ISOLATION=0). *(guard: `tests/test_decode_isolation.py`)*
- **INV-lake-writes-staged**: Writes to the lake are staged beside the target and published atomically; a failed write leaves the old version whole and no debris. *(guard: `tests/test_staging.py`)*
- **INV-resources-not-written**: resources/ is a snapshot of a maintainer's catalog; nothing at runtime writes into the package directory. *(guard: `tests/test_guards.py`)*
- **INV-fresh-catalog-is-seed**: A fresh catalog is the shipped seed; every door reads the catalog, never a shipped file directly, except the label pack and the geography packs. *(guard: `tests/test_query_api.py`)*

## Objects: what persists

- **The data home** (owner `config.py`; written by `locate.py`, `adopt.py`): one home per user (five layers decide it, `pegasus-data where` says which won; an explicit root carries its blobs, lake, work and catalog, ADR-0175, ADR-0200). Layout: _catalog/catalog.sqlite; blobs/sha256/; lake/<sys>/<family>/schema_signature=/uf=/year=/; lake/versions/; lake/extracts/<SYS>-<SERIES>/; lake/reference/ (with _stamps.json); lake/population/; lake/aggregates/ (manifests; cells under lake/cubes/); lake/sidra/facts/table=<id>/; registries/sidra/ (registry.sqlite, http/)
- **The catalog** (owner `catalog/`): what the tree contains (files, file_facts, strata, schemas, families, family_files, schema_presence), what things mean (field_codelists, variable_docs, dataset_docs, dictionary, code_tables, semantic_relations, open_questions) and local state (blobs, fetches, snapshot_versions, lake_partitions, build_outcomes, adjudication_items); the only memory, everything else is rebuildable. snapshot_versions keeps the files DATASUS rewrites in place, never deleted, not in the seed (snapshot.py, ADR-0141)
- **The blobs** (owner `acquire/`): downloaded files, content-addressed, released once the lake holds their version (ADR-0208, ADR-0234)
- **The lake** (owner `persist/`): Parquet partitioned by system, family, schema signature, state and year; replaced versions kept as deltas
- **The reference warehouse** (owner `persist/reference.py`): version-scoped code tables under lake/reference/, keyed by the validity window a month falls in (reference_vintage, ADR-0185), with the label pack as fallback; `_stamps.json` holds each system's dictionary fingerprint and a stale system is rewritten on read
- **The extract store** (owner `extract.py`): the records a filter selects from a dataset too large to hold, as disjoint parts (ADR-0236)
- **The SIDRA registry** (owner `sidra/`): IBGE's tables as registered, and every response kept as received (ADR-0142)
- **The shipped snapshot** (owner `_resources.py`; written by `labelpack.py`, `catalog/seed.py`): resources/ in the wheel (budget 64 MiB): catalog_seed.sqlite.gz (a fresh catalog starts as a copy, ADR-0067), labels.parquet (codelist rows as code ranges by system and vintage), labels_crosswalk.parquet (historical CNES-CNPJ claims, ADR-0100), the canonical classifications icd10, cbo2002, sigtap, banks, countries (ADR-0087), bridges.parquet (ADR-0101, ADR-0104), geography and municipality packs, manifest.json. Built by scripts/build_resources.py and the labelpack command; nothing at runtime writes it (INV-resources-not-written)

## Flows: how a thing travels

- **Crawl and inventory**: discovery/ -> catalog/ -> inventory/
- **A read**: _query_engine/ -> retrieve.py -> acquire/ -> decode/ -> normalize/ -> view.py -> persist/
- **The semantic build**: semantics/ -> labelpack.py -> persist/
- **Aggregates and the frontend**: _aggregate.py -> cubes.py -> serve/

Log: 268 decisions; 258 are in force and name a file that exists.
