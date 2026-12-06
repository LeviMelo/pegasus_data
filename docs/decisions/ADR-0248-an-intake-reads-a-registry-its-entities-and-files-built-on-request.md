## ADR-0248: An intake reads a registry and what it lists, entity by entity and file by file built on request

**Date:** 2026-11-28. **Status:** active. **Request:** the user, 2026-11-28: land the Ministry's indicator registry (MGDI),
SIOPS's REST API, SICONFI's DCA annex I-E and the FNS's transfers "through one general declaration (no per-indicator code)".
**Binds:** `src/pegasus_data/intake.py`, `src/pegasus_data/semantics/intake_declarations.py`, `src/pegasus_data/curation/intake.yml`
**Rests on:** PRIN-data-facts-are-declared

**Context.** Four publishers serve their tables in shapes the intake could not declare. The MGDI lists 969 indicators at
one endpoint and answers each one's ficha at another, and serves one CSV per indicator code (55 header layouts, rows
that do not name the indicator). SIOPS and SICONFI answer one entity's table per request, with the entity in the path
(SIOPS) or a mandatory parameter whose spelling changes by year (SICONFI's `no_anexo`). The FNS builds a workbook per
state and year in answer to a POST with a JSON body and prints its total as the sheet's last row. Each would otherwise
have been a module of its own (`sources/<publisher>.py`), the shape ARCHITECTURE §5 is removing.

**Decision.** General keys of `curation/intake.yml`, any source may use (`intake.py`):
- `origin.detail` {endpoint with `{key}`, key, workers}: each listed row of an API source completed by its detail
  answer; `DETAIL_STATUS` 200, or the status of an item listed and not served (kept, never dropped).
- `across` values may be `{source, column, case, match}` (the column's values in another declared API source's listing,
  read once per process), a partition level (`{values: uf_sigla}`) or a span of years; a files `pattern` with neither
  `years` nor `months` is one undated file per combination; `case` spells the value for the URL only.
- `origin.axis_columns` {axis: COLUMN}: the unit's axis value as a column of every record.
- `column_patterns` {regex: declaration}: the type of every undeclared column whose name matches.
- An optional declared place or period column a file lacks leaves its records unplaced or undated (counted).
- API `across` + `each`: one unit per combination of `across`, read as one request per value of the `each` levels (a
  partition level, or a listing with `match`); `{placeholders}` in the endpoint are filled, the rest sent as query;
  `params` and `params_when` [{if, set}] add fixed and axis-dependent parameters; an empty list or a 4xx is an entity
  with nothing declared; `paging.more` names the answer's has-more flag, which raises rather than truncates.
- `origin.post` {json}: a file built on request, the body formatted with the unit's `year` and axes; `origin.extension`.
- `excel.total.row`: a total printed as a row of the table, dropped from the records and compared with their sum to the
  cent per row; `enforced: false` keeps the comparison in the unit's statistics (`total_check`) instead of refusing.
- API values that are objects or lists land as JSON text, never Python's repr.

**Consequences.** The four sources are declarations (`mgdi_indicators`, `mgdi_values`, `siops_subfunction`,
`siops_subfunction_states`, `siconfi_entes`, `siconfi_dca_functions`, `fns_transfers`); no source module was written.
Their landings are measured in docs/evaluation/2026-11-28-official-indicators-and-health-money.md. `workers` is part
of a unit's fingerprint (the whole `origin` is), so changing a source's concurrency lands it again: left as it is, since
an API unit is not derivable from the lake. Four large CSVs landing at once crashed the process twice in DuckDB 1.5.5
(access violation in `raw_text.choose`'s sample); `mgdi_values` lands one file at a time.
