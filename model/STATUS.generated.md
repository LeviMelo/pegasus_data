# agent-ad9927e932ba3eae2: status

Generated from the model, the log and the open work (commit 0068e339). Where the project is and what comes next is the hand-written paragraph of STATUS.md.

## Debts: 9 places where a pattern finds a job done beside its home

A pattern matches text, so each is a candidate until read: a real second implementation stays here until it is moved; a help text or a name that only mentions the job goes to the capability's `not_the_job`.

- `intake.py`: "read a number written as text (decimal comma or point, optio" (13 decisions name its component)
- `scripts/verify_distribution.py`: "open an archive (zip, RAR, 7z, tar, LHA)" (0 decisions name its component)
- `scripts/reorganize_curation.py`: "read a curation YAML" (0 decisions name its component)
- `scripts/propose_missing.py`: "branch on a system's name in code (forbidden by PRIN-data-fa" (0 decisions name its component)
- `scripts/linkage_study.py`: "branch on a system's name in code (forbidden by PRIN-data-fa" (0 decisions name its component)
- `scripts/harvest_codes.py`: "read a curation YAML" (0 decisions name its component)
- `scripts/draft_column_roles.py`: "read a curation YAML" (0 decisions name its component)
- `scripts/draft_column_roles.py`: "branch on a system's name in code (forbidden by PRIN-data-fa" (0 decisions name its component)
- `scripts/build_banks.py`: "pad or strip a code to another width (forbidden by PRIN-exac" (0 decisions name its component)

## Stated and enforced by nothing

- 12 capabilities
- 16 capabilities held by a pattern alone (a reworded call passes; no `imports`)
- 1 invariants with no test or check named

## What guards each principle and invariant

A pattern is a regular expression over single lines: a reworded copy passes it. An import list holds whatever the spelling. A test or a check runs code.

- PRIN-never-guess-a-code: 2 patterns (regex alone)
- PRIN-missing-is-not-zero: 1 patterns, 2 tests
- PRIN-missing-column-raises: 3 tests
- PRIN-labels-at-read-time: 2 tests
- PRIN-exact-width: 2 patterns (regex alone)
- PRIN-place-municipality-by-the-rule: 1 patterns (regex alone)
- PRIN-codelist-keyed-by-system: 1 tests
- PRIN-sentinels-per-field: 2 tests
- PRIN-keep-the-raw-value: 2 tests
- PRIN-record-source-conflicts: 2 tests
- PRIN-period-geography-select-publications: 2 tests
- PRIN-official-values-not-recomputed: 2 tests
- PRIN-identifiers-pass-through: 1 tests
- PRIN-aggregates-are-sums: 2 tests
- PRIN-data-facts-are-declared: 1 patterns (regex alone)
- PRIN-paths-from-the-home: 1 patterns (regex alone)
- PRIN-one-home-per-job: 16 patterns, 8 import lists
- PRIN-layers: 1 other files
- INV-catalog-only-memory:  (unchecked)
- INV-identity-is-logical-id: 1 tests
- INV-blobs-content-addressed: 1 tests
- INV-decode-killable: 1 tests
- INV-lake-writes-staged: 1 tests
- INV-resources-not-written: 1 tests, 1 checks
- INV-fresh-catalog-is-seed: 1 tests

## Where copies of a job are looked for

`check` and `ratchet` scan the same 285 source files (tests, built and vendored folders and the model's `ignore` excluded): `scripts/` 50, `src/` 235

## Open questions: 48

- 3 **Code-bearing columns no table decodes.** On the 40 held datasets' latest partitions 954 coded columns are la
- 8 **Fields TabNet names only at roll-up level.** 156 columns in data have no official name (chiefly SIA UO (74),
- 17 **`V.pii_disclosure`.** Public SIASUS files publish real professional and director CPFs and re-identifiable pa
- 18 **Does `CNS_PAC` in PAINEL_ONCOLOGIA and CMD behave like SIASUS's obfuscated CNS?** In 11,628 files of two sys
- 22 **Exhaustiveness is true of one crawl.** "Every data file bound to a declared dataset" holds of the tree as la
- 54 **Schemas a header read cannot learn.** All eight large APAC `.duck.zip` exports are described (`fat_apac_<typ
- 56 **Did public SINAN files carry `DT_NASC` before the post-LGPD rewrite?** Every SINAN file on the tree is dated
- 60 **What do the fields without any layout mean?** SIA UO's 74 fields, PQ's 14 and PR's 18, and BASE_AIH1's `CO_F
- 61 **Values no source names and no other column settles.** SIA `*_GRAHIS`, `AQ_TRANTE`, `NACION_PAC`, `ETNIA`; CI
- 64 **Which of the inferred variable descriptions are wrong?** 551 descriptions are `source: inferred` (2026-12-03
- 68 **Which 76 SIH-RD 2022 admissions does TabNet leave out?** Principal AIHs (`IDENT` 1, distinct `N_AIH`) give 1
- 69 **The SIH morbidity list has no ICD mapping.** TabNet's `niuf.def` reads `LISTA10.CNV`, which maps TabNet's de

## Plans: 10

- agent-interface
- cubes
- linkage-evidence
- linkage-theory
- linkage
- population
- race
- raw-downloads
- recon
- storage

## The log

- 266 decisions, 256 in force; 11 of 79 components have no decision naming them
- 274 measurements; 0 do not say which commit they measured
