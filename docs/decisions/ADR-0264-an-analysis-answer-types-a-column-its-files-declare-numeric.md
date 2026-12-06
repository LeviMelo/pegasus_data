# ADR-0264: An analysis answer types a column its files declare numeric
**Status:** active
**Date:** 2026-12-06
**Binds:** `src/pegasus_data/presentation.py`, `src/pegasus_data/_query_engine/executor.py`, `src/pegasus_data/_query_engine/readplan.py`, `src/pegasus_data/normalize/types.py`
**Rests on:** PRIN-keep-the-raw-value, PRIN-missing-is-not-zero, PRIN-never-guess-a-code
**Amends:** ADR-0084

**Context.** `query(present="analysis")` returned 115 of 126 SIH-RD columns as text, money and counts included:
typing waited on catalog profiles that only a maintainer's catalog holds, so every analysis began by parsing numbers.
The DBF header of each file already declares the type (`schema_header_facts`, 1,820 `N` or `F` field declarations), and ingest
infers none (ADR-0170).

**Decision.** A presentation may be `typed`, and `analysis` is. A column is then returned as a number (int64, or
float64 where the header declares decimals) when every generation of the dataset that carries it declares it
numeric and no codelist labels it. The type is the dataset's, not the period's. A blank is null. A cell that is
written and is not a number is null, never 0; the column's text is then kept beside it as `<name>_raw`, with a
warning that counts the cells. `codes` and `readable` return the column as filed, and the lake stores what it
stored. Measured on held data (`docs/evaluation/2026-12-06-consolidation-3.md`): SIH-RD 36 columns, CNES-ST 55,
SIA-PA 8; every sum and null count equal to the as-filed read; no cell lost.

**Searched and rejected.** Typing in the lake at build: it restales every partition's plan fingerprint (57 GB to
rebuild) and belongs to the storage plan (`docs/plans/storage.md`, typed DBF numerics). Typing from the values: an
inference (ADR-0170), and a column of digit codes would become a number. Decimal128 for money: exact, but pandas
reads it as Python objects; the text stays reachable through `codes`.

**What would reverse it.** A column declared `N` that is a code with meaningful leading zeros (none can exist in a
right-justified numeric field; a codelist binding already keeps it text). Systems whose files declare everything
`C` (SIM-DO, SINASC) gain nothing here: their numbers are typed from the roles' kinds when that is built.
