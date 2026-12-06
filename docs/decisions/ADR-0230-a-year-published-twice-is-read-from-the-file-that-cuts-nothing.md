## ADR-0230: a year published twice is read from the publication that cuts nothing

**Date:** 2026-11-21 (numbered 0228 when written; renumbered the same day, the number having been taken twice). **Status:** active. **Amends** the one-reading rule of `coverage.national_or_states` (the national
file always). **Request:** the author, 2026-11-21: open problems are fixed, not left open (OPEN_QUESTIONS #94).
**Binds:** `src/pegasus_data/_query_engine/coverage.py`, `src/pegasus_data/retrieve.py`, `src/pegasus_data/inventory/schemas.py`

**Context.** SIM and SINASC publish a year as a national file and as 27 state files, the same records. `query()` read
the national file. The national file is not always the same bytes: its DBF declares a column narrower than the widest
state file, and the longer values are cut. `DOBR2012` declares `LINHAA` 10 characters, `DOES2012` 20, and 18 of ES's
21,616 deaths of 2012 lose a cause in `LINHAA` (28 in `LINHAD`). The census of every header (3,149 SIM and SINASC files,
widths per file in `file_schemas.widths_json`) finds the national file narrower than the widest state file in the
cause lines of SIM 1999-2008 and 2011-2017 (`LINHAA` 10-15 against 20, `LINHAII` 15-20 against 30) and in SINASC's
`CODANOMAL`, the congenital anomalies, in 2006-2013 (9-16 against 20). A schema signature is the column names only,
so the header facts kept per signature had hidden it.

**Decision.**
1. The census records each file's declared widths (`file_schemas.widths_json`), and re-reads the headers of years a
   dataset publishes both nationally and per state.
2. One reading of such a year is decided in order. Columns outrank characters: a year whose state files lack a column
   of the national file keeps the national file (SIM 2012: ten state files, ES GO MG MS MT PR RJ RS SC SP, have 68 of
   its 85 columns; SINASC 2013-2017); a year whose national file lacks a column every state file has is read from the
   states (SIM 2009: `DOBR2009` has 55 columns, its state files 59, though its `LINHAD` is wider). Otherwise the year is
   read from the 27 state files when the national file declares a column narrower than the widest state file and none
   wider than every state file. The years read from the state files: SIM 1999-2009, 2011, 2013-2017; SINASC 2006-2012.
   The same rule decides the
   planner (`_catalog_coverage`), the read (`retrieve._one_reading`), the lake's reading (`one_reading`) and `prune`,
   which deletes a partition outside its year's reading when its records are held or its sources are still listed.
3. A width the state files only pad (`SEXO` declared 4 in some SINASC state files, 1 nationally) would move a year to the
   states at no loss: the records are the same, so the reading costs a rebuild and loses nothing.

**Evidence.** The header census of 2026-11-21 above; the ES 2012 comparison of the lake's two readings
(DATA_SOURCES 1.7). The underlying cause (`CAUSABAS`) and every other column were equal as multisets.

**Not decided.** Reading a conflicting year column by column from whichever file is wider: the rows of the two
publications are not matched by any key, so it is not done.
