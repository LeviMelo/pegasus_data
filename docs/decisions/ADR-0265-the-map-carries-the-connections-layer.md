## ADR-0265: The map carries the connections layer: subjects, vocabularies, link details, bridges, crosswalks, geography, names

**Date:** 2026-12-06. **Status:** active. **Evaluation:** `docs/evaluation/2026-12-06-connections-layer.md`.
**Binds:** `src/pegasus_data/_compendium.py`, `src/pegasus_data/_manual.py`, `src/pegasus_data/curation/subjects.yml`
**Rests on:** PRIN-never-guess-a-code, PRIN-codelist-keyed-by-system, PRIN-data-facts-are-declared, INV-catalog-only-memory

**Context.** The map (ADR-0216) rendered three hand-curated join keys and a thin `links` list, while the package holds
12,053 typed column roles, 21 link specifications with stored judged runs, the CNES–CNPJ crosswalk, four code bridges (three official conversions, one comparability study),
22 geography levels and the ontology's aliases and editions. Its renderings (`info`, the manual, the encyclopedia
site) could not show what observes a subject, which columns share a code system, or how good a linkage is. The
`open_questions` table showed 0 because it kept only rows whose status was open, and every one of the catalog's 742
was resolved (732 by ADR-0216's removal of their generator); the project's own questions, in `OPEN_QUESTIONS.md`,
never reached the map.

**Decision.** The map gains these tables, each filled by the loader the package itself uses (no second reader):

| table | one row is | filled from |
|---|---|---|
| `subjects` | an entity the roles state a property of: kind, plain definition, counts | `curation/subjects.yml` (new; the only definitions nobody publishes) |
| `subject_members` | a column stating (`states`) or naming (`names`) a subject, per roles file: dataset, property, kind, join key, grain, as-of, personal identifier, years | `load_column_roles`, `Ontology.keys` (grain = `rows_per_key`, else `unmeasured`) |
| `vocabularies` | a code system, by `scope`: canonical (one of `persist.reference.CLASSIFICATIONS`), system (`SIHSUS:CID10`) or column (a `CURATED.*` list written for one column); a readable `label`, authority, codes, vintages, window, bridged from | `CLASSIFICATIONS`, `codelists.yml` (`canonical`, new, with names), `codelist_vintages`, the forms' labels |
| `vocabulary_codes` | a code of a column vocabulary with its label and validity window | `semantics.curation.inline_codelist`/`inline_windows` (no catalog needed: the catalog's `codes` never held these) |
| `vocabulary_members` | a column using a vocabulary, by its basis: `role`, `binding` or `municipality_fields` | roles' codelists, `dataset_variables.codelists`, `geography.municipality_fields` |
| `links` (extended), `link_passes`, `link_runs`, `link_verdict_bands` | a specification; its passes and keys; the declared verdict bands; each stored run: period, verdict and its reasons, chance rate and upper bound, strongest held-out agreement, pairs | `linkage.engine.load_links`/`raw_links`, `linkage.store.runs`, `engine.strongest_held_out` (the figure `judge()` uses) |
| `code_bridges` | a shipped bridge: conversion or comparability study, rows, source, period | `bridges.parquet`, `code_bridges.parquet`, products.yml |
| `crosswalks` | a crosswalk an enrichment requires: rows, validity window, open-ended rows | joins.yml `enrichments.requires`, `ResourceManager` |
| `geography_levels` | a level a municipality rolls up to: authority, members, municipalities covered | `geography.classifications()`, the geography pack |
| `dataset_names`, `aliases`, `editions` | a curation file's name for a dataset with its `datasets.code`; a system's or dataset's other names; an edition | `_declared_key_in`, `Ontology.resolve`, `crawled_as`/`observed_as`, `semantics.editions` |
| `open_questions` (reshaped) | a question, catalog or project, with its status | the catalog's table whole, and `OPEN_QUESTIONS.md` parsed as a table |

- **A codelist is canonical only by exact name** in `CLASSIFICATIONS`, or by `municipality_fields` (MUNIC_BR7). A
  kit's `CID10` stays `SIHSUS:CID10`: never assigned by resemblance (PRIN-codelist-keyed-by-system).
- **A personal identifier is flagged by a declared rule** (`subjects.yml` `personal_identifiers`), because the
  ledger is empty in the home; the rule reads the property's words, never a column name.
- **Datasets are named by `datasets.code`** in every new table; a roles file's own name is kept beside it
  (`roles_file`), and `dataset_names` maps the stems older tables use (the encyclopedia site's join gap, 2026-12-06).

**Searched and rejected.** Deriving subjects' definitions from column descriptions (no source states what an entity
is); assigning canonical vocabularies by fuzzy codelist names (`CID10` in four kits is four copies with their own
vintages); recomputing link figures (the stored report is the judged evidence; the map reads it).

**Would reverse it.** A publisher's entity register replacing `subjects.yml`; a ledger of personal identifiers in the
home replacing the token rule.

**Amended 2026-12-06 (the encyclopedia's review):** `links.description` is the reader's text and `links.parameters`
the declared `params` (what a study chooses); `link_runs` carries each side's years and place from the run's key
(`linkage.store.run_scope`), the run's `codes` and `match_mode`, and `selected_nothing` (a side read no record: no
evidence, kept and marked rather than picked out by hand). `semantics.curation.parse_datasets_file` refuses a gotcha
that is not text. Evaluation: `docs/evaluation/2026-12-06-encyclopedia-map-defects.md`.

**Amended 2026-12-06 (one thing under two names):** the roles spell a health establishment `facility` where a record
names it and `establishment` where CNES describes it, so the facility subject listed no CNES dataset.
`subjects.yml` `same_as` declares the pair and `subjects.same_as` shows it on both rows, and each subject's page
links to the other. Renaming about 2,000 CNES roles was rejected: `registry.py` and `crosswalk.py` read
`establishment.*`, and the two names keep apart a reference (which facility) from the register's facts about it.
