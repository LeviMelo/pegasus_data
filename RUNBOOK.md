# RUNBOOK.md

Operating commands. `pegasus-data --help` lists the CLI's 85 commands (sub-apps
`adjudicate`, `config`, `registries`, `resources`, `sidra`); every command takes
`--help`. When a command changes, this file changes in the same commit.

```bash
PY=C:/Users/Galaxy/miniconda3/envs/pegasus/python.exe
PD=C:/Users/Galaxy/miniconda3/envs/pegasus/Scripts/pegasus-data.exe
export PYTHONUTF8=1
```

---

## 1. Checks before a commit

The pre-commit hook (`.git/hooks/pre-commit`, installed by the `development` skill) runs `devgraph.py gate` (no file a
decision in force names is removed without amending it), `arch.py check` (the model against the code) and
`arch.py ratchet` (what the staged commit adds: copies of a job outside its home, escapes). A change that lets a check
see less needs a line `Escape: <why>` in the commit message; the hooks are never skipped.

```bash
$PY -m ruff check src scripts tests
$PY scripts/check_docs.py
$PY -m pytest -q -m "not network"        # rarely, in the background (CLAUDE.md §5)
```

## 2. Live scenarios (how progress is measured)

```bash
$PY scripts/live.py --list
$PY scripts/live.py sih_rd sim_do           # named scenarios
$PY scripts/sweep_undecoded.py               # undecoded values, 16 datasets
$PY scripts/def_evidence.py data/probes/live/sweep_undecoded.json          # which .CNV the .DEF offers each
$PY scripts/measure_cbo_conversion.py AC PE BA RJ MG   # CNES's own CBO 94 -> 2002 conversion, measured
$PY scripts/build_bridges.py                     # every classification bridge -> resources/bridges.parquet
$PY scripts/registry_fields.py                   # register-like fields (CNES, INE, CNPJ, CPF/CNS, IBGE, CBO) and their bindings
$PY scripts/live.py --all --fresh           # everything, on an emptied home
$PY scripts/live.py --show <run-id>
```

- Establishment, team and CNPJ names (the registry tables) are built, never fetched by a read (ADR-0176):
  `$PD registries build CNES [--refresh]` (SIH's names need CNES's kit, 127 MB, once; `SIASUS` for `INE_EQUIPE`).
  Without it a `load`/`query` leaves those labels null and says this command in one warning.
- Homes: `arch.py find . <words>` (the development skill's script, run with `$PY`) names the job, home or function that answers a need; the second implementations still owed are the debts of `model/STATUS.generated.md` (ADR-0246).
- Layers: `$PY scripts/layers.py` fails on a module-level import from a higher layer or a module no layer places (ADR-0225); `--lazy` lists the function-level upward imports. A new top-level module is added to `LAYERS` there.
- Declared shapes: `$PY scripts/validate_curation.py --schema` checks every curation file against its kind (`semantics/schema.py`, ADR-0223) and prints every violation; the same check runs whenever a file is parsed. A new key goes into the schema with the code that reads it.
- Self-contained descriptions: `$PY scripts/validate_curation.py --self-contained` lists every column description of the current map that hands its meaning to another entry or speaks of how the curation was written ("same as X", "this batch", "grid position"); it should print 0 (docs/evaluation/2026-12-06-self-contained-descriptions.md).
- Types: `$PY -m mypy src/pegasus_data` is clean and blocks CI.
- Read equivalence: `$PY scripts/read_equivalence.py record OUT` runs thirty fixed real reads (the lake, small published files, a hybrid, refusals) and writes one digest per case; `compare BEFORE AFTER` says which differ. Record before and after any change to the read path (`query`, `api.read_lake`, `retrieve.read_source`, the renderer).
- Decode coverage on records: `$PY scripts/decode_coverage.py --root HOME --out x.json` renders each lake family's latest partition whole, eight coded columns at a time (`--only SIM-DO,SIHSUS-RD` restricts it), and counts its coded columns (labelled, words as filed, bare, with the codes left bare and their cells). A dataset the root does not hold is measured on one small file
  landed into a scratch home, `$PD build --root HOME --family F --uf UF --years Y --limit 1` (a few hundred KB each; 111 datasets, 355 MB, 2026-10-24), and `$PD curate --root HOME` after a curation edit.
- The live home is `~/pegasus_live/home` (override: `PEGASUS_LIVE_HOME`),
  deliberately outside the repository.
- Records go to `data/probes/live/<run-id>/`. A run that informs a decision
  gets an entry in `EVALUATION.md`.
- Each scenario has a 30-minute timeout (`PEGASUS_LIVE_TIMEOUT`).

## 3. Where the data goes

```bash
$PD where                                    # which layer decided each path
$PD config set --root D:/datasus [--blobs E:/cache] [--catalog C:/fast]
```

- One home per user (ADR-0200). The per-user config file names it (here
  `C:/Users/Galaxy/pegasus_core_data`). With nothing set it is the per-user
  data directory (`%LOCALAPPDATA%/pegasus-data`), never the working directory.
  PegaSUS resolves the same root, and `PEGASUS_DATA_HOME` is the one name.
- `$PD adopt <other-home>` shows what another home holds that this one lacks.
  `--apply` moves its downloads, with their fetch history and each digest
  checked, and its registry files absent here. Its lake and semantic tables
  are recomputed here, not moved. `--remove` then deletes the other folder
  (links inside it removed as links). Crawl the adopted directories afterwards
  (`$PD crawl --prefix <dir>`).
- The label pack's build catalog is `<root>/_label_build/catalog.sqlite`
  (`config.label_build_catalog()`), read by the maintainer scripts. It is not a
  data home, and the repository holds none (ADR-0208). Between label builds it
  is packed (`catalog.sqlite.zst`, 13.2 to 1.3 GB, SHA-256 beside it): unpack
  with `zstd -d --long=27`, pack again with `zstd -T4 -15 --long=27` after.
- To act as a fresh user, set `PEGASUS_DATA_HOME` to an empty directory
  outside the repository, and `adopt --apply --remove` it when done.
- Decoding is admitted machine-wide (`decode/admission.py`): `PEGASUS_DECODE_SLOTS`
  (default 4 on 32 GB), `PEGASUS_MIN_FREE_GB` (default max(4, 15% of RAM)),
  `PEGASUS_ADMISSION_WAIT` (seconds, 1800). A decode that waits is queued, not hung.
  A process's decoder pool and the partitions a build makes at once number
  `PEGASUS_DECODE_WORKERS`, by default the slots.

## 4. Getting data

```bash
$PD query SIH.RD --period 2023-01 --geo AL,SE --out sih.csv     # = query(); --present/--values/--names, --dictionary FILE
$PD query SIH.RD --period 2020..2023 --geo AL --select DIAG_PRINC --out d.parquet
$PD query SINAN.DENG --period 2020 --edition dados_abertos --out d.parquet   # the Dados Abertos export, discards included (ADR-0256)
$PD translate <file> --system SIHSUS                           # label files you already have
$PD explore [SIH.RD]                                           # what exists, offline
$PD info                                                       # EVERYTHING held and doable, one screenful per section (start here)
$PD info SIH.RD                                                # what it is
$PD facts SIH.RD                                               # what the curation documents of it, with sources
$PD garbage-codes [GBD2017] --out garbage.csv                  # the GBD garbage codes with level and package (curation/garbage_codes.yml)
$PD price-index --years 2014-2025 --reference 2025-12 --out ipca.csv   # IPCA by month with the deflator to December 2025 (fetches SIDRA 1737 once)
$PD price-index --index INPC --grain year --reference 2024                # INPC (SIDRA 1736), the deflator sensitivity
$PD price-index --index IGP-M --grain year --reference 2024               # FGV's IGP-M (Banco Central SGS 189; IGP-DI is 190), chained to an index, first month = 100
$PD publications SIH.RD --years 2014..2023 --uf AL --out files.csv   # the files it was read from: size, date, digest, rows, status
$PD search raça                                                # anything held or doable: datasets, columns, fields, roles, links, operations, SIDRA, codes; each with its call
$PD compendium [--out map.sqlite]                              # the one map (default: refresh the home's own, which search reads)
$PD manual                                                     # the map as text files to grep (<home>/manual/; info prints INDEX.md)
$PD info --all                                                 # the whole overview, every dataset on a line (~17k tokens)
$PD download --system SIHSUS                                   # maintainer: raw files into the cache
$PD extract SIASUS-PA --years 2010-2025 --filter PA_PROC_ID=0202030768,0202030873   # a dataset too large for the lake:
                                                               # the filters' records, its files read and released one by one
                                                               # (only what the lake and the store do not hold: ADR-0236)
$PD extracts SIHSUS-SP [--apply]                               # the store by year and predicate; --apply drops rows the lake holds whole
$PD extracts SIHSUS-SP --migrate [--apply [--remove]]          # fold the per-filter folders of before ADR-0236 (dry run first)
```

## 5. Maintainer builds

| step | command | notes |
|---|---|---|
| crawl the tree | `crawl` | listing only; 80k files took 8 s on 2026-08-30 |
| filenames → strata | `inventory` | no network |
| column census | `schemas` | ranged header reads |
| harvest meaning | `semantics` | TAB kits, `.CNV`/`.DEF`, SIGTAP, curation |
| families | `families` | |
| label bindings | `bindings` | one decision per family and field (ADR-0072); ~2 h for the tree |
| code tables | `reference` | `lake/reference/` |
| the lake | `build`, or `build_lake(dataset, years, root=)` from Python (no labels by default; PegaSUS's `update` calls it for a plan's datasets) | a year with a national file (SIM, SINASC) is built from it alone unless `--uf` names states; a kept partition is not rewritten; the downloads a verified partition holds are released after the build (`--keep-downloads` or `keep_downloads = true` keeps them; ADR-0208) |
| build a modelled product | `model-build PRODUCT --version V --validation TEXT` (`population_account`, `race_confusion_child`, `population_without_private_coverage`, `system_completeness`, `registration_completeness`, `race_confusion_infant`, `race_confusion_women`; the function is the product's `build:` in `products.yml`; `modelled.build`) | from the home alone. `population_account` first collects the deaths and births of 1991-2023 into `work/population_account/events` (a cache; SIM-DOR to 1995), then runs the whole account: a long run (detach it, log beside it); `sus_dependent` reads `population-account-2`, `system_completeness` the latest `registration_completeness`. A stored version is never overwritten: name a new one. `race_confusion_infant` reads the stored `sim_infant_deaths_to_sinasc` runs (a probabilistic run is never made by the build) and fits (the scales by held-out log loss, then NUTS); `race_confusion_women` runs the pass of `sim_women_deaths_to_sinasc_mothers` per death year and reads its negative control by municipality size (1 to 11 minutes a year, 40 in all), then fits; it refuses a fit whose sampler diverged (evaluation 2026-11-09-principles-audit-defects, R1) and takes its scale selection from the product's `scale_selection:`; detach both |
| score the population account | `model-benchmark` | each census forecast from the one before, everything fitted on the other period (0.0521 / 0.0562; coverage 0.79 / 0.84 on 2026-11-21); reads the home, about 15 minutes; a candidate's regressors through `studies.population_benchmark.transfer(columns=)` |
| rewrite lake files that store what the lake computes (the record key) | `reencode-lake [--dry-run]` | value for value; a file whose key does not reproduce on every row is kept; current role tables and link runs stay current (ADR-0231) |
| rewrite modelled products with the current encoding | `reencode-modelled PRODUCT [VERSION ...]` | floats in BYTE_STREAM_SPLIT; each row group read back equal before the file is replaced |
| free the downloaded files | `prune [--dry-run]` | deletes blobs whose every path is in a verified lake partition; refetched only for a rebuild. The DBC bytes cannot be regenerated from the lake. A build does the same for its own files; `prune` releases what was built before ADR-0208 |
| population | `population` | IBGE series |
| curation into the catalog | `curate` | 4 s |
| the seed and the manifest | `python scripts/build_resources.py` (the label build catalog; another catalog as argument) | 20 s; after `crawl`, `inventory`, `schemas`, `families`, `curate` (ADR-0067) |
| re-read unchanged kits | `pegasus-data semantics --system X --force` | otherwise a kit is skipped when its blob and the parser are unchanged (OQ-24) |
| describe large zipped DuckDB exports | `pegasus-data schemas --system DADOS_ABERTOS --whole-up-to-gb 8` | fetches each export whole into the blob store (FTP or mirror) to read its tables (OQ-54) |
| an aggregate artifact as an Excel workbook | `pegasus-data workbook sih_rd_municipality_month --out book.xlsx` | each sheet its own aggregation; stocks reduced by their declared rule |
| Grade Estatística 2022 | `pegasus-data grade` (then `pegasus-data grade-cells --municipality 2704302 --resolution 1000 --out x.gpkg`; Python `grade_cells(...)`) | 711 MB of zips once, 13 min; checked against IBGE's published totals (ADR-0203) |
| Census 2022 tracts | `pegasus-data tracts`; Python `census_tracts(uf="27")`, `tract_population(municipality="2704302")` (sex × 11 bands, `suppressed`), `tract_aggregates("cor_ou_raca", uf="AL")` (topics `alfabetizacao`, `domicilio1`-`3`, `cor_ou_raca`, `renda_responsavel`; wide, suppressed null), `weighting_area_table("renda_domiciliar_per_capita", uf="AL")`, `tract_weighting_area(...)` with `tract_dictionary(topic)`, `pegasus_data.sources.ibge_tracts.tract_mesh(...)` | 1.5 GB once, ~4 min (240 MB kept); prints what suppression leaves out per municipality (ADR-0203) |
| CNEFE 2022 and CEP places | `pegasus-data cnefe [--uf AL ...] [--keep-raw\|--delete-raw] [--force] [--no-check] --json` (lands `lake/cnefe_2022` and `lake/cnefe_2022_cep`, checks against IBGE's aggregate by CEP into `registries/ibge_cnefe/manifest.json`); read `pegasus-data cep-points [--uf AL] [-m 270430] [--cep 57160000] [--tracts --out x.parquet]`, Python `cep_points(...)`; scenario `scripts/live.py cnefe_cep` (SIH-RD against the CEP table) | 3.9 GB download, 3.5 GB lake, about 45 min for all 27 (run detached); idempotent; a zip is deleted only under 15 GB free (ADR-0205) |
| proximity graphs and points pack | `pegasus-data geography` (builds the geography pack, then the points and proximity packs from the grade); or `python -c "from pegasus_data.proximity import build_proximity_graphs; ..."` with `grade_root=<root>`, and `build_regic` with `registries/regic/` | 60 s from the grade; REGIC links in the pack are kept |
| Census 2010 sample microdata (households, persons, emigration, household deaths: 321 variables) | `pegasus-data intake census2010_pessoas --years 2010 [--unit AC ...]` (and `census2010_domicilios`, `census2010_emigracao`, `census2010_mortalidade`): lands the records of `registries/census2010_microdata/<UF>.zip` (kept; SP1 and SP2_RM are the two files of São Paulo) as `CENSO2010.<TYPE>`; a unit already landed is skipped, `--refresh` lands it again; read `query("CENSO2010.PESSOAS", period=2010, select=["V0010", ...])` and weight by `V0010`. The national persons are about 1.3 GB of Parquet from 11 GB of text, each unit extracted beside its zip while it lands | ~1 h for persons, minutes for the others |
| Subnational health spending (SIOPS municipal declarations, 26 states, 2002-2025: no municipal table before 2002; DATA_SOURCES §18) | `pegasus-data intake siops_municipal [--years 2002-2025] [--unit AC --unit SE]`: one TabNet request per state and year (`origin.kind: tabnet`, two at a time), each table written as a CSV, its additive columns checked against TabNet's Total row, then landed as `SIOPS.MUNICIPAL`; units already landed are skipped, `--refresh` reads them again (a past year can be retified); fields `siops_health_spending`, `_own_resources`, `_transfers_sus`, `_tax_base`, `_spending_personnel`, `siops_declarations` through `load_field`; read `query("SIOPS-MUNICIPAL", period=2023)` | 676 requests of a few KB each; AC and SE for six years landed in one command; national 2002-2025 landed 2026-11-23: 132,911 municipality-years |
| The Ministry's indicator registry (MGDI; DATA_SOURCES §21) | `pegasus-data intake mgdi_indicators` (969 listed, each ficha read: about a minute) then `pegasus-data intake mgdi_values` (one CSV per code the listing names, 503 served, one at a time); read `query("MGDI-INDICATOR")` and `query("MGDI-VALUES", rows={"CODIGO": ["MGDI_MS_NHM"], "SG_CATEGORIA": ["TC"], "_MUNICIPALITY": ["270430"]})` | 1.53 GB zipped, 110.7 million rows; about an hour |
| SIOPS spending by subfunction and source (2020 on; DATA_SOURCES §18) | `pegasus-data intake siops_subfunction_states` then `pegasus-data intake siops_subfunction` (one request per municipality, units by year and state, eight at once); read `query("SIOPS-SUBFUNCAO", period=2024)`: the total is VL_COLUNA9 in 2020 and VL_COLUNA10 after | about 33,000 requests, under an hour; 501,045 lines |
| SICONFI's DCA annex I-E, spending by function and subfunction and stage (2013 on; DATA_SOURCES §18) | `pegasus-data intake siconfi_entes` then `pegasus-data intake siconfi_dca_functions` (one request per entity, units by year and state, three at once; resumes by unit); read `query("SICONFI-DCA_I_E", period=2024, rows={"COLUNA": ["Despesas Empenhadas"]})`, the account in CONTA | about 72,800 requests: hours (the server throttles) |
| FNS fund-to-fund payments (1998 on; DATA_SOURCES §22) | `pegasus-data intake fns_transfers [--years 2024] [--unit 2024-AL]` (a POST per state and year, one at a time); read `query("FNS-REPASSES", period=2024)`, VALOR_LIQUIDO the net paid; each unit's `total_check` compares the sheet's TOTAL GERAL | 756 workbooks, 5-16 s each |
| CGU's monthly federal transfers (2014 on; DATA_SOURCES §22) | `pegasus-data intake cgu_transfers [--years 2024]` (one zip a month, one at a time); read `query("CGU-TRANSFERENCIAS", period=2024, rows={"CÓDIGO FUNÇÃO": ["10"]})` | 154 months, about 2.2 MB each; the server's bot check stopped this client after 29 (2026-11-28) |
| mobility layers between municipalities (ADR-0211) | `pegasus-data mobility [--layer census_commuting\|ibge_links\|anac_air]`; read `pegasus-data graph air_passengers --period 202401-202412 --out x.csv`, Python `proximity_graph("commute_work_2010")`, `graph_kinds()`; re-run `--layer anac_air` to take a new ANAC release: it compares the held file with the server's (size and 16 sampled windows) and downloads again only when the data changed | Census microdata ~3 GB of zips; ANAC 361 MB at ~0.3 MB/s |
| daily climate (MERGE, SAMeT) | `pegasus-data climate-update [--variable tmax] [--start 2000-01-01] [--end ...]` daily (it re-reads a file the server lists with a new time: SAMeT's provisional days come back final about 7 days later); read `pegasus-data climate --municipality 2704302 --start 2024-01-01 [--weight area] [--as-of 2024-03-01] [--weekly] --out x.csv`, Python `climate_daily(...)`, `climate_weekly(...)`; one day's grid, read now and not kept, `pegasus_data.sources.cptec.day_grid("tmax", "2026-10-20")` (sample it at `grade_cells` for a sub-municipal reading); validate `python scripts/cptec_validation.py --root <root> --year 2023` | backfill 2000 on: about 39,000 files, 63 GB read and not kept, 4 h; 2.4 GB stored (ADR-0204) |
| care-flow graph and its products | `pegasus-data graph SIH-RD --period 2022 --root <home> [--to establishment] [--by COMPLEX] [--measure admission.length_of_stay] [--derive profile\|catchments\|communities\|regions] [--resolution 4] [--against health_region_current] --out x.parquet` (`pip install pegasus-data[network]` for communities and regions) | national year: a few minutes after the files are cached; run `BR`, not a state (SIH files are by hospital state). `--measure ROLE` (repeatable; a role of `pegasus-data roles`, never a column) adds `<role>_n` and `<role>_sum` to each edge (ADR-0201); Acre 2023 in 14 s |
| SIGTAP procedure history | `pegasus-data sigtap --history` (writes `registries/sigtap/procedure_history.parquet`, `procedure_windows.parquet`); read `procedure_history(codes)`, `procedure_window(code)` | reads all monthly exports in memory, keeps nothing; ~20 min at ~5 s per export |
| TUSS terminology and the TUSS to SIGTAP correspondence | `pegasus-data tuss [--ship]` (reads two ANS files, 1.4 MB and 1.2 MB, into `registries/tuss/`: `terms`, `code_windows`, `tuss_sigtap`; `--ship` rewrites the package's `resources/tuss.parquet`, a maintainer's step); read `tuss_terms(codes)`, `tuss_sigtap(codes, sigtap=)`; TISS items are named by the pair after `pegasus-data curate` | seconds |
| the canonical ICD-10 table | `python scripts/build_icd10.py [catalog]` | seconds; reads `sources/cid10csv_v2008.zip` and `sources/cnvs_cid10_v2019/` (`CNVS_CID10_v2019.rar` from `SIM/CID10/TAB/`, extracted), the catalog for the kit codes it carries, and refreshes its manifest entry; then `build_code_structures.py` (ADR-0087) |
| code trees, concept lists and ICD-10 attributes | `python scripts/build_code_structures.py` | after the ICD-10, SIGTAP, CBO and CNAE tables and the label pack; then `build_resources.py` registers the files |
| the canonical CNAE 2.0 table | `python scripts/build_cnae.py` | seconds; IBGE API responses cached in `sources/ibge_cnae/` (ADR-0087) |
| the label pack | `labelpack` (`--carry-from <old pack>` when the default, the shipped pack, is not the last good one) | after `semantics`; keeps windows the catalog lacks (ADR-0095) |
| an aggregate | `aggregate-build <recipe>` | base cuboid under the data home |
| everything | `all` | empty directory to lake |

## 6. The HTTP transport

`serve/` is a transport over the library; no frontend shapes it:

```bash
$PY -m pegasus_data.serve --help
```

`-Records` exposes `/api/v1/records`, which serves unmodified microdata
including personal identifiers. It is off unless asked for.

## 7. Releasing

Frozen procedure: `docs/history/RELEASING.md`. Publishing to PyPI is an
outward action and needs the user's explicit go-ahead (CLAUDE.md §4). CI
(`.github/workflows/checks.yml`) runs on pushes to `master` and on pull requests.

## 8. Snapshots of files DATASUS rewrites (ADR-0141, ADR-0234)

```bash
$PD snapshot --dry-run                 # observe, report what would be fetched (files, bytes), fetch nothing
$PD snapshot [--only sinan_prelim ...] # fetch what changed since each file's last kept version
$PD snapshot --versions DENGBR26       # the known versions of matching paths and where each is stored (lake, delta, download)
$PD query SINAN.ZIKA --period 2026 --as-of 2026-09-30   # the files as they were on that date, from the lake; no network
$PD prune --keep-versions              # kept downloads of replaced versions become deltas, then downloads the lake holds go
```

- Declared series and their disk budget: `curation/snapshots.yml` (SINAN/SIM/SINASC preliminary in full;
  SIH-RD, SIA-PA, CNES-ST of the last 14 competences, SIH and SIA for a few states). The first run on a
  home fetches the whole declared set; a run after that fetches only what changed, and the report gives
  `bytes_downloaded`, `versions_kept` and `store_bytes`.
- It refuses to start under 4 GiB free RAM, if it would leave under 10 GiB of disk, or above `--max-gb`.
- Each fetched version is built into its partition: the other sources are carried, the version it replaces is kept
  as a delta under `<lake>/versions/` (`lake_versions`), and the download is released (`landed` in the report). A
  partition built by another plan is decoded whole, which refetches its other files. One run holds one FTP connection.
- A query that downloads files builds them into the lake after answering and releases them (`report.landed`); the
  next read of those months is the lake's. `keep_downloads` in the config keeps them.
- When a directory listing does not answer in 20 s it observes by `MDTM`/`SIZE` (ADR-0122). Either way it transfers
  from DATASUS first, and takes the mirror's copy only of a file DATASUS would not transfer through its retries, and
  only when the mirror's size and original mtime equal DATASUS's.

**Daily schedule.** The Windows task `PegasusSnapshotDaily` (current user, no admin rights) runs `scripts/snapshot_task.cmd <data home> <log>` at 04:00; it was created with the first line below:

```bat
schtasks /Create /TN PegasusSnapshotDaily /SC DAILY /ST 04:00 /F /TR "C:\Users\Galaxy\LEVI\projects\pegasus_data\scripts\snapshot_task.cmd C:\Users\Galaxy\pegasus_core_data C:\Users\Galaxy\pegasus_core_snapshot.log"
schtasks /Query /TN PegasusSnapshotDaily /V /FO LIST
schtasks /Run /TN PegasusSnapshotDaily     # once, by hand
schtasks /Delete /TN PegasusSnapshotDaily /F
```

The log is `C:\Users\Galaxy\pegasus_core_snapshot.log`: per run a date line, the JSON report and an `exit=` line
(0 fine, 1 errors or failed listings, 2 refused).

## 9. IBGE SIDRA (ADR-0142)

```bash
$PD sidra scan [--all]                       # registry from IBGE's metadata: curated and municipal tables first, resumable, about 1 table a second
$PD sidra search esgoto --level N6           # find tables; then: sidra show 6805 [-c 11558]   sidra survey   sidra rank
$PD sidra plan 9606 -v 93 -p 2022 -c 86=all -c 2=all -c 287=all    # the requests under SIDRA's limits; nothing is fetched
$PD sidra fetch 9606 -v 93 -p 2022 -c 86=all -c 2=all -c 287=all   # into <lake>/sidra/facts/; resumable
$PD sidra facts 9606 -p 2022 --out f.parquet # read back with labels, units and Total flags joined on
$PD sidra curated --group housing_sanitation [--fetch]   # the author's compendium: its cost first, then fetch
$PD sidra series population_age_sex --fetch --validate   # stitched series (curation/sidra/series.yml); cells checked against totals
$PD sidra series literacy_15plus --report              # its comparability, gaps and the places with a figure per census; fields: `$PD fields --name persons_15_plus`
$PD sidra check                              # compendium and axis maps against IBGE's names
$PD sidra rebuild 9606                       # re-derive a table's parts from the cached responses, no request
$PD fields --name climate_monthly --name temperature_months --name air_temperature --name air_temperature_monthly_max --name air_temperature_monthly_min --name precipitation_months --name precipitation_mm   # BR-DWGD climate (ADR-0178): latest Zenodo release of the municipal means (v3.2.3), 3 x 0.5 GB by byte range into `registries/brdwgd`, ~30 min the first time, ~20 s after; then `python scripts/climate_validation.py --root <root>` against INMET's station-months. INMET's own base: `$PD fields --name climate` (offline from `registries/inmet`)
$PD fields --years 2018,2025 $(python -c "from pegasus_data.fields import declared_fields as d; print(' '.join('--name '+k for k,v in d().items() if v.get('intake')=='sisagua_surveillance_basic'))")   # SISAGUA surveillance (ADR-0192): the Portal's yearly zips (85-212 MB each) landed as records, then the 19 fields by municipality and month; any `--years` span, 2014-2026 is 1.79 GB. An intake source's fields are named one by one (`--name`), the source's other families by their own names (`sisagua_surveillance_other_analyses`, `sisagua_surveillance_cyano_analyses`, `sisagua_control_counts`)
$PD intake-periods [--source sngpc_industrialized] [--dry-run]   # date the catalog's publications of the declared file sources by their units' periods (a `months:` pattern is one publication per month: SNGPC, ANS), landing nothing; once for units registered before a month was a fact of the unit (EVALUATION 2026-10-24), idempotent; `--dry-run` counts
$PD intake-register [--source srag]   # catalog rows for every landed intake unit, from its parts in the lake (nothing fetched or rewritten): for a catalog that lost them (`families` deleted the intake's families until 2026-11-08)
$PD adopt-copies <folder> --ftp-dir /dissemin/publicos/CNES/200508_/Dados [--apply]   # local copies of FTP files into the blob store (name and listed size; sample bytes first), so queries fetch nothing (Git Bash: MSYS_NO_PATHCONV=1)
```

- Every response is kept under `<root>/registries/sidra/http/` (gzip, with URL, size, SHA-256, time); the
  facts are derived from it. A request is one Parquet part; a stopped fetch resumes at the next missing part.
- The server is shared: one process, one request at a time, 0.3 s apart. A change to the planner changes the
  URLs, so a re-run after it fetches again; the facts of the old plan stay valid and duplicates are dropped on read.
- Measured throughput: about 8,000 values a second at 48,000 values a request (EVALUATION 2026-10-05).

## Record linkage (ADR-0107 to ADR-0112)

| task | command |
|---|---|
| list the declared links | `pegasus-data link` |
| run one (reused from the lake when already run) | `pegasus-data link sih_deaths_to_sim --period 2022 --geo RR [--method probabilistic] [--out pairs.parquet] [--refresh]` (`--refresh` recomputes past a stored run) |
| follow a diagnosis' admissions to the death certificate of any cause (a cohort link, run per codes; ADR-0194) | `pegasus-data link sih_admissions_to_sim --period 2018..2022 --geo AL --codes I21,I22 [--match any]`; in Python `pegasus_data.linked_deaths("SIH-RD", ["I21", "I22"], years=range(2018, 2023), geography="AL")`: 46 s a run for Alagoas, then read from the store |
| link a state against the nation (scope-invariant, ADR-0120) | `pegasus-data link sih_deaths_to_sim --period 2022 --geo SE --right-geo BR --method probabilistic` (needs the national run stored first: its channels and calibration) |
| merge stored links into persons | `pegasus-data link-entities --period 2022 --geo BR` |
| discover which fields two datasets share people through (ADR-0119) | `pegasus-data link-discover SINASC-DN SIH-RD --period 2022 --geo RR [--top 10]`; every pair: `python scripts/link_discovery.py 2022 BR` (roles cached under `data/probes/linkage/discovery/cache/`) |
| national measurements | `python scripts/linkage_study.py bits|channels|flows <dataset> <period>`, `coverage <period>`, `joins <period> <uf>` |
| serve link reports and timelines | `python -m pegasus_data.serve --port 8000 --allow-records` (timelines are microdata) |
