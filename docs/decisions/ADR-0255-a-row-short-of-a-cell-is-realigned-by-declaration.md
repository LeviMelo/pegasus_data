## ADR-0255: A spreadsheet row short of a cell is realigned by declaration

**Date:** 2026-11-28. **Status:** active. **Request:** nees-gt-ms, reading the FNS's transfers by group.
**Binds:** `src/pegasus_data/intake.py`, `src/pegasus_data/curation/intake.yml`

**Context.** 41 FNS units of 2022-2025 landed with their rows' sum far from the sheet's printed total (2024-SE: 1.94
billion stated, 2.5 × 10¹⁶ summed); the total check is not enforced for this source, so they landed. The rows of the
structuring amendments are written without ACAO DETALHADA: every cell after it sits one column to the left, the
competência under ACAO DETALHADA and the process number under VALOR LÍQUIDO.

**Decision.** `excel.short_rows: {when: {column, matches}, missing}`: a row whose `when` column matches the regex (a
value such a row holds there and a whole row never does) gets an empty cell at `missing` and its later cells move back
one column; its last cell must be empty, or the unit fails. The rows moved are counted in the unit's statistics
(`realigned`). Declared for `fns_transfers` with the competência's three forms.

**Consequences.** 2024-SE in a scratch home: 3 rows realigned, the rows' sum equal to the sheet's total
(1,938,723,641.09), the three amendments with their value, payment order and date in place. The 41 units are landed
again with `--refresh`; the declaration's change re-derives the other units from their held records on the next run.
