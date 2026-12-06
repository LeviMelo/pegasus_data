# The connections layer, read against the declarations it comes from

**Regime.** Branch `claude/connections-layer-669c87` on `e7610c28`, 2026-12-06. `compendium(out, root=<the one home>)`
written to a scratch file (the home's map untouched until the merge); the manual rendered from it into a scratch
folder. Scripts: the session's `build.py`, `verify.py`, `manual_test.py` (scratch). Decision: ADR-0265.

**What was counted, and why.** Each new table against the declaration it is filled from, because a connection shown
wrongly (a column assigned to a code system it does not use, a link shown viable without its figures) is worse than
none (CLAUDE.md §3.1).

| Check | Result |
|---|---|
| `subject_members` `states` rows against the declared roles | 12,053 = 12,053 (`load_column_roles`) |
| facility: roles files, columns, datasets; columns naming it | 30 files, 151 columns, 20 datasets (several files cover one dataset: SIASUS-AB and DADOS_ABERTOS-APAC_AB both cover SIA.AB); 87 `names` rows = 87 roles with property `facility` |
| 59 subjects, all defined | none undefined; `SINAN-*` (a template) covers no dataset |
| canonical vocabularies | 10; members only by exact codelist name (ICD10 466 columns in 95 datasets, CBO2002 144, SIGTAP 92, UF_BR 546) or `municipality_fields` (227 columns to MUNIC_BR7, codelist NULL); no kit copy (`SIHSUS:CID10`) assigned |
| vocabulary names | 3,206 (10 canonical, 875 system, 2,321 column); none holds a comma (a binding's comma-joined candidates split) |
| column vocabularies' codes | 8,675 codes of 2,321 lists (5,341 harvested from the forms, 3,334 inline); every bound `CURATED.*` id has its row and codes; readable label from the form (`CURATED.SIM.DO.ACIDTRAB`: "Acidente do trabalho") |
| link runs | 430 stored runs of 21 specs, 32 passes: 148 viable, 157 caution, 117 not viable, 8 stratified. Every run with pairs has its chance rate; 16 lack a held-out figure, and each says why in its own `verdict_reasons` ("no held-out validation compares at least 30 pairs") |
| bridges, crosswalks, geography | 4 bridges (CBO94 2,224 rows; SIGTAP_A 2,075; SIGTAP_H 3,306; ICD-9 to ICD-10 NCHS 1996 30,873); CNES–CNPJ 1,807,945 rows from 200801, 1,752,853 open-ended; 22 geography levels |
| `dataset_names` | 193 names: 192 resolved to a `datasets.code` by the roles loader, 1 unresolved (`SINAN-_notification`, the template's events) |
| open questions | 790: the catalog's 742 (all resolved; 732 by ADR-0216) and 48 from `OPEN_QUESTIONS.md` (46 open). They read 0 before because the map kept only open catalog rows and never read the project's file; row 78 had an unescaped `\|` that split its cells |
| manual | subject, vocabulary and link pages, `connections.md`, `open_questions.md` (see below) |

**A cost found on the way.** `linkage.store.runs` recomputed each run's fingerprint, globbing the lake for every
(dataset, year) of every run; two builds were stopped after more than six minutes in that loop. The keys are now
computed once per pass: the whole map built in 183 s.
