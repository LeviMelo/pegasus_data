## ADR-0254: A unit's failure is that unit's: the run goes on, and a body of the wrong format is asked again

**Date:** 2026-11-28. **Status:** active. **Request:** nees-gt-ms; the FNS landing stopped at 15:00 with ~300 units to go.
**Binds:** `src/pegasus_data/intake.py`, `src/pegasus_data/decode/spreadsheet.py`
**Rests on:** PRIN-missing-is-not-zero

**Context.** `build_source` treated only `SourceAbsent` as a unit's own outcome: any other error ended the run. Asked
for 2015-PR, the FNS answered once with a body that was no workbook; `_whole` took a non-archive body as it was, pandas
could not identify it, and the run stopped. Relaunched a minute later it stopped the same way at its first fetch. The
same unit landed whole by itself at 16:35 (54,818 rows, VALOR LÍQUIDO equal to the sheet's total).

**Decision.** (1) A file unit that raises lands nothing (no sidecar: the next run lands it), is named under `failed` in
the report and counted in `landed.failed`; the other units land. A `MemoryError` still ends the run, and a run in which
every unit failed raises the first failure. `pegasus-data intake` exits 1 when any unit failed. (2) `_whole` takes the
declared format: an `excel` body must begin like a workbook (`decode.spreadsheet.is_workbook`: a zip or an OLE2
compound file), so a page or error body in its place is asked again like a broken archive (three tries).

**Consequences.** Verified in a scratch home: FNS 2016-AC and 2016-RR, the second given an HTML body; the report
named 2016-RR under `failed` with the same error as at 15:00, and 2016-AC landed (4,880 rows, total equal to the
sheet's). The API path (`_land_api`, SICONFI) is unchanged: one entity's request already retries ten times.
