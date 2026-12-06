## ADR-0253: One path to a code's label, one tokenizer of a multi-valued cell, and the publication's state as `uf`

**Date:** 2026-11-28. **Status:** active. **Request:** nees-gt-ms's declared extractor
(`docs/avaliacao/2026-11-28-extracao-declarada.md` there), five defects.
**Binds:** `src/pegasus_data/api.py`, `src/pegasus_data/lookups.py`, `src/pegasus_data/conditions.py`, `src/pegasus_data/_query_engine/readplan.py`
**Rests on:** PRIN-one-home-per-job

**Context.** Two functions answered "the label of a code in a dataset and year": `api.levels` resolved the dataset's
families; `semantics.categories.code_labels` passed `"SIM.DO"` as a family id, which no family has, and labelled what
the system-wide bindings happened to cover (SIH's sex) and nothing else (SIM's sex, SIH's race). Two tokenizers split a
multi-valued cell: `view._tokenize` (render) and `conditions._tokens_hit` (`mentions`); neither cut codes written
together (`I64E149`). `select=["uf"]` was upper-cased to the record field `UF`, which SIM and SINAN lack.

**Decision.**
- `api.levels` is the one path; `code_labels` is deleted and its two callers (`quality.race_reliability`,
  `studies.population_account.sex_of`) call `levels`. `levels(..., year=)` takes the family whose files cover the year,
  the latest otherwise.
- `lookups.split_cells(cells, token_rule)` is the one tokenizer, in Arrow, used by the renderer and by `mentions`.
  `token_rule` gains `pattern`: a piece that is two or more codes of the pattern and nothing else is cut into them; a
  piece that is not (a fragment cut by a file's width, `E 440`) stays as written, so no code is made from fragments.
  ATESTADO declares `pattern: '[A-Z][0-9]{2}[0-9X]?'` (ICD-10's shape). SIM's LINHAA-LINHAII hold no glued codes in
  2015-2026 and declare none.
- A selected column of the lake itself (`readplan.LAKE_COLUMNS`: `uf`, `year`, provenance) keeps its spelling: `uf` is
  the state of the publication the record was read from (`BR` for a national file).
- SIM's `CODMUNRES`, `CODMUNOCOR` and SINAN's `ID_MUNICIP` declare `<column>_municipio` (`place: municipality`,
  ADR-0249). SINAN's `DT_*` need no `_date` column: the files type them as dates and the lake holds `date32`.
- SIM-DO 2014-2017 keep their one reading from the 27 state files (`national_or_states`, ADR-0230): DOBR declares
  ATESTADO 33-36 characters against 50 and cuts it. Both claims are in DATA_SOURCES 1.7.

**Consequences.** `race_reliability` SIH-RD SP 2022 flagged nothing (2,518,624 ok) and now flags 23,485 unreliable and
7,475 suspect; `sex_of` SIM-DO gave no sex to any death and now gives M/F. The population account reads its deaths' sex
through `sex_of` (`vital_events`); its stored build is neither checked nor rebuilt here. `mentions` E10-E14 in ATESTADO: +2 deaths in 2025, 0 elsewhere 2015-2026.
