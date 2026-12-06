# STATUS.md

Where the project is, what is next, the open defects and what waits. Rewritten in place, never appended to; its
history is in git (the version of 2026-12-05 holds the finished fronts of September to November), decisions are in
`DECISIONS.md`, measurements in `EVALUATION.md`, unresolved questions in `OPEN_QUESTIONS.md`. The counts the model
generates (second implementations owed, elements no check covers, names other projects reach, open questions) are in
`model/STATUS.generated.md`; they are not repeated here. Written 2026-12-06.

## Where the project is

- **One branch, `master`**, pushed to `origin` by the agent once verified (CLAUDE.md §4).
- **The architecture is a model** (2026-11-30, 2026-12-05): `model/overlay.yml` by hand, `model/model.yml` extracted,
  `model/ARCHITECTURE.generated.md` generated; the principles and invariants reach an agent per file through
  `.claude/rules/arch-*.md`, and the commit hooks check the model against the code (RUNBOOK §1).
- **The map** (ADR-0216, ADR-0241, ADR-0257, ADR-0258): `compendium()`, `search()`, `info` and the manual
  (`<home>/manual/`) describe every dataset, column, field, role, link, product, function and command, and how they
  connect (ADR-0265): subjects, vocabularies with their columns and curated codes, link passes and judged runs, bridges,
  crosswalks, geography levels, dataset names; open questions, the catalog's and `OPEN_QUESTIONS.md`'s. Every column
  names its source; 105 that no document defines are `source: undocumented`. One store has no reader yet:
  `registries/tse` (the electorate zip).
- **Storage.** A replaced version is a delta against its successor (ADR-0234); a file is held whole by the lake or by
  predicate in its extract store (ADR-0236); closed partitions are re-encoded and sorted by a found key (ADR-0238,
  ADR-0239); the home's catalog keeps reference tables only (ADR-0258); `PEGASUS_LAKE_READONLY` keeps every write out
  of the lake (2026-12-05). The plan of what is left is `docs/plans/storage.md` (OQ 116).
- **One space × time object.** Every context field is a cube or a view of one (ADR-0217); only BR-DWGD's monthly base
  and INMET's stations are stored.
- **Sources added in November** (ADR-0248): SIOPS by subfunction, SICONFI DCA I-E, MGDI, FNS transfers, CGU transfers
  (29 months landed, then the server's bot check); ANS TISS hospital files 2015-2025 and TUSS.
- **Modelled research lines** (ADR-0226): the population account (`docs/plans/population.md`; latest
  `population-account-9`, ADR-0228) and race (`docs/plans/race.md`; ADR-0229; latest `race-confusion-women-2`) are
  concluded for now. Open there: race for adults over 24, and at 15-24 under a reference comparable with the census;
  race intervals wait for the next census.
- **Consumers.** PegaSUS reads the gateway functions (CLAUDE.md §4). The ABNc science sessions (`../abnc2027_neuro`)
  report pegasus_data issues here and in `OPEN_QUESTIONS.md`.
- **Running on its own.** `PegasusSnapshotDaily` (Windows task, 04:00) snapshots the files DATASUS rewrites
  (RUNBOOK §8).

## Next

1. **Link evidence and quality as quantities** (`docs/plans/linkage-evidence.md`). Built: quality per horizon on the
   events of the left side (`followup.quantities`, 019cc63f). Not built: evidence declared by the consuming study, one
   cohort engine chosen by measurement, life tables for excess mortality.
2. **The read and write paths** (ADR-0263; `docs/evaluation/2026-12-06-consolidation-3.md`). Done: labels as
   dictionaries, the publication first in the cluster order, the DBC inflate in chunks, linkage levels, rates. Left:
   a year's read still spends about 12 s on
   codelist selection and per-group lookups; a link peaks above 3 GB for one small state and most probabilistic
   time is `probabilistic._distributions_stream`; closed lake files re-sort to the new order only at a re-encode.
3. **Stronger guards**: 15 of 21 principle guards passed a broken rule
   (`docs/evaluation/2026-12-06-consolidation-2.md`); seven rules now have a test seen to fail under mutation
   (`tests/test_guard_principles.py`), eight are left, with what the seven do not cover. `scripts/` holds 56 copies of a
   job listed as debts by file. The 25 modules under `sources/` are the seam's baseline, surveyed
   2026-12-06: eight read one tabular file and can be intake declarations (`anac_air`'s legs, whose records are not
   kept today, `pes`, `bcb_sgs`, `ibge_biomas`, `ibge_arranjos`, `ibge_dtb`, `ibge_links`, `road_matrix`); the others
   build what a declaration cannot say yet (grids and geometry: `cptec`, `brdwgd`, `inmet`, `ibge_grade`,
   `ibge_tracts`, `ibge_cnefe`; code lists: `sigtap`, `tuss`, `census_codes`, `community`; `ibge`, `ibge_localidades`,
   `ipea_amc`, `tabnet`, `census_commuting`, `demas_api`, `bnafar`).
4. **Storage** (`docs/plans/storage.md`): snapshot runs in the lake, cluster keys per dataset, typed DBF numerics.
5. **The [data] units of `../pegasus_project/BACKLOG.md`**: the concept index; the source assessments of the DEMAS
   API and ANVISA; the publication audit; source definitions and caveats as declarations; SIASI and the DSEI support;
   primary care; the remaining DEMAS families; new links with their viability.

## Open defects

Each is a call that answers wrong or a gap in a built mechanism; questions about the data are in `OPEN_QUESTIONS.md`.

| defect | what happens | wanted |
|---|---|---|
| intake units of a per-state source still held under `uf=BR` in the one home | the code lands them by state since ADR-0266; the home's held units (ANS TISS about 3,600 parts each, the census 2010 samples, SIOPS, SICONFI, FNS) read as before until moved | `pegasus-data intake-register` in the home while no session reads those datasets (the owner's go) |
| the census 2010 intake cannot land on a fresh home | `pegasus-data intake census2010_domicilios --years 2010 --unit RR`: `FileNotFoundError .../registries/census2010_microdata/Documentacao.zip`; the layouts are read only from documentation already held | the intake fetches `Documentacao.zip` (10.7 MB) into the store |
| `build_source("yellow_fever_humans")` fails after landing | `LookupError: FA-HUM publishes none of the years [2012]` (`cubes._spans`): 2012 is in the declared span and has no records; the records land, the fields are not built | a declared year with no records is an empty year, not an error |
| `sih_admissions_to_sim` pass 2 | keys on discharge day = death day exactly, plus facility; a death filed the day after discharge with a namesake in the year is lost (AL 2019 I21: 2 of 108 in-hospital deaths) | a one-day tolerance, or the ambiguity resolved by facility |
| the older doors write a municipality their own way | measured 2026-12-06: every cube adapter (records, population, sidra, series, climate) gives `place` as int64, seven digits; `load_population` gives `municipality` int64 seven digits, `load_field` and `field_rate` a six-digit string (`load_field` with `municipality7` beside it), a record the six digits as filed | nothing in the cube; the old doors answer as before for PegaSUS until the cube replaces them (ADR-0217) |
| a month-named date role not in the lake | 86 such roles declare no `precision` (read correctly by measured layout) | declared when their files are read |
| three build functions over 200 lines (`labelpack.build_label_pack`, `Builder._materialise_partition`, `Builder.build`) | left: a split is verified only by a label-pack or lake build of hours | split with that verification |

## Not built, and why

- **Humidity.** ERA5-Land(-T) through the Copernicus CDS needs the owner's account (`~/.cdsapirc`); Saldanha's
  ERA5-Land municipal means on Zenodo would give history only.
- **SAMeT's provisional days.** Only a daily `climate-update` keeps them (they are rewritten about 7 days later);
  `PegasusSnapshotDaily` does not run it, and nothing else schedules it.
- **Per-cell climate** is not stored (the raw grids are 63 GB): `cptec.day_grid` reads one day on demand.
- **SIDRA tables at state level as context fields** (PNS, PNAD Contínua): `fields.yml` is municipal. The 2010 labour
  cube (table 3572, 120 M values) is skipped by `sidra curated` for size.
- **ICD.** Only the DATASUS 2008 release is harvested (`CID10CSV.ZIP` answered 404 on 2026-08-19); ICD-O, the further
  lists and the relation graph are not built. The SIH morbidity list waits on OQ 69.
- **Modelled sources not started:** a TSE-IBGE crosswalk (the electorate), CadÚnico, RAIS.
- **Linkage.** Infant admissions beyond 28 days are reached only through deaths (OQ 107); a coverage prior needs
  coverage measured apart from the link; SINAN dengue deaths → SIM is viable in 2022 only (2021 and 2023 not; 2023 has no birth date); SINAN
  HIV/AIDS and congenital syphilis cannot be linked from public fields; of the toxoplasmosis links only TOXC → SIH
  (5.75% chance) and TOXC → SIM (6.9%) are usable with caution.

## Stored national link runs

The stored runs of these years are marked "[stale: link() recomputes it]" by `info` (the role tables they were built
on have since changed); these are the yields they recorded (pairs, share of the left side, FDR upper 95%).

| link | 2021 | 2022 | 2023 |
|---|---|---|---|
| SIH deaths → SIM | 699,995 (91.1%) 0.97% | 551,005 (91.0%) 1.03% | 539,575 (91.7%) 1.01% |
| deliveries → SIH | 1,601,762 (61.0%) 0.66% | 1,529,614 (60.7%) 0.74% | 1,524,602 (61.0%) 0.69% |
| infant deaths → SINASC (year before padded) | 25,909 (81.8%) 0.87% | 25,939 (80.9%) 0.79% | 26,102 (81.9%) 0.74% |
| newborn admissions → SINASC | 74,220 (19.4%) 1.07% | 79,048 (20.3%) 1.07% | 87,037 (21.3%) 1.07% |
| maternal deaths → SIH | 1,937 (56.8%) 1.28% | 877 (53.5%) 1.80% | 833 (51.9%) 1.23% |
| CIHA deaths → SIM | not on the mirror | 59,506 (60.6%) 1.08% | not on the mirror |
| births → CIHA deliveries | not on the mirror | 195,566 (7.8%) 0.99% | not on the mirror |
| SINAN dengue deaths → SIM | not viable | 503 (47.6%) 1.74% | not viable |

Entities: 2,384,759 persons in 2021 (97 merges refused), 2,418,661 in 2022 (99), 2,159,524 in 2023 (105). In 2022,
9,919 admission-baby pairs are reached only through other links (7,324 newborns under 28 days, 2,580 older infants).
The SE, RR and SP slices give exactly the national run's pairs.

## Waiting on the owner

- **Publishing.** PyPI and platform wheels for the compiled DBC engine (ADR-0074); each publication needs the owner's
  word (CLAUDE.md §4).
- **The Copernicus CDS account** for humidity (above).
