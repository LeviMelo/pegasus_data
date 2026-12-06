## ADR-0251: A condition can ask whether a record mentions a code, in any column of a group role

**Date:** 2026-11-28. **Status:** active. **Request:** nees-gt-ms's architecture evaluation §6 item 4 ("some code of
E10-E14 in any line").
**Binds:** `src/pegasus_data/conditions.py`, `src/pegasus_data/semantics/column_roles.py`
**Amends:** ADR-0193 (two columns of one role in a year no longer raise for `mentions`: the role's group is read).

**Context.** `condition` (ADR-0193) matched a category exactly, on the one column of a role in a year; two columns of a
role in one year raised. SIH-RD files ten secondary diagnoses (DIAG_SECUN, DIAGSEC1-9), SIM-DO five certificate lines
(`*J960`, split by `*`) and ATESTADO (`J960/C349*F172`). The linkage roles already declared the groups
(`admission.diagnoses`, `death.causes`, `compare: {also: [...]}`) but the columns did not state them.

**Decision.**
- Operator `mentions` with a list of code prefixes: true when some code of some column carrying the role in the
  record's year starts with one; false when a code is recorded and none does; unknown when every column is blank or a
  `missing` code. A cell is split by its variable's `token_rule` (any of the `delimiter` characters, else `width`
  chunks). The lake scan keeps the records holding a prefix anywhere or nothing at all (a superset; the read decides).
- The group is the columns' own `also`: SIH-RD's DIAG_SECUN and DIAGSEC1-9 state `admission.diagnoses` and
  `admission.secondary_diagnoses`; SIM-DO, -DOFET and -DOREXT's LINHAB-LINHAII state `death.causes`.
  `column_roles._agree_with_linkage` refuses a linkage `codes` group whose columns do not state it.
- ATESTADO declares `token_rule: {delimiter: "/* "}` (rendered as before: not multi-valued).

**Consequences.** SIH-RD AL 2023, `admission.secondary_diagnoses` mentions E10-E14: 45 admissions, the same as an
independent DuckDB count; 144,833 unknown (no secondary diagnosis recorded). SIM-DO AL 2022: ATESTADO 3,798 deaths,
equal to the independent count; `death.causes` 3,798.
