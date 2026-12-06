# pegasus_data: status

Generated from the model, the log and the open work (commit 66b6c2fb). Where the project is and what comes next is the hand-written paragraph of STATUS.md.

## Debts: 16 places where a pattern finds a job done beside its home

A pattern matches text, so each is a candidate until read: a real second implementation stays here until it is moved; a help text or a name that only mentions the job goes to the capability's `not_the_job`.

- `semantics/label_bindings.py`: "pad or strip a code to another width (forbidden by PRIN-exac" (71 decisions name its component)
- `sources/sigtap.py`: "keep a derived file: write it under a temporary name and swa" (19 decisions name its component)
- `sources/ibge_localidades.py`: "place a municipality written by code: geography.place_six / " (19 decisions name its component)
- `sources/ibge_cnefe.py`: "hash a file's bytes (SHA-256 in chunks): acquire.cache.sha25" (19 decisions name its component)
- `sources/census_codes.py`: "pad or strip a code to another width (forbidden by PRIN-exac" (19 decisions name its component)
- `studies/population_account.py`: "place a municipality written by code: geography.place_six / " (17 decisions name its component)
- `intake.py`: "read a number written as text (decimal comma or point, optio" (11 decisions name its component)
- `intake.py`: "place a municipality written by code: geography.place_six / " (11 decisions name its component)
- `fields.py`: "place a municipality written by code: geography.place_six / " (8 decisions name its component)
- `fields.py`: "pad or strip a code to another width (forbidden by PRIN-exac" (8 decisions name its component)
- `acquire/cache.py`: "keep a derived file: write it under a temporary name and swa" (6 decisions name its component)
- `catalog/seed.py`: "keep a derived file: write it under a temporary name and swa" (5 decisions name its component)

## Stated and enforced by nothing

- 12 capabilities
- 1 invariants with no test or check named
- 1 principles enforced by nothing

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

## Plans: 13

- agent-interface
- cubes
- editions
- legacy-audit-2026-11-21
- linkage-evidence
- linkage-theory
- linkage
- population
- principles-audit-2
- race
- raw-downloads
- recon
- storage

## The log

- 261 decisions, 251 in force; 12 of 79 components have no decision naming them
- 268 measurements; 0 do not say which commit they measured
