# ADR-0263: An event file is ordered by publication first, a read says what it could not match, and a cube stratum may be a declared category
**Status:** active
**Date:** 2026-12-06
**Binds:** `src/pegasus_data/persist/cluster.py`, `src/pegasus_data/_query_engine/model.py`, `src/pegasus_data/_query_engine/request.py`, `src/pegasus_data/cubes.py`, `src/pegasus_data/lookups.py`, `src/pegasus_data/decode/_native/pegasus_blast.c`
**Rests on:** PRIN-exact-width, PRIN-never-guess-a-code, PRIN-missing-is-not-zero, PRIN-one-home-per-job
**Amends:** ADR-0240

**Context.** The second round's profile (`docs/evaluation/2026-12-06-consolidation-2.md`) left ten targets: a
month's read of SIA-PA scanned the year, the largest DBC inflated into memory whole, the linkage levels and the rates
walked Python lists, and a first query spent seconds on fixed costs. Reading as a user also showed answers that were
empty or differently coded with nothing said. Measurements: `docs/evaluation/2026-12-06-consolidation-3.md`.

**Decision.**
1. **An event dataset's rows are ordered by publication first, then by its low-cardinality columns**
   (`ORDER_RULE = 3`). A month's read of a year file then touches the row groups of that month (1 or 2 of 4 on
   SIA-PA AL 2016, against 4 of 4) for about 5% more bytes than ordering by cardinality alone. A file closed under
   rule 2 is re-sorted at its next re-encode.
2. **A read that cannot match says so.** A rows filter whose value is longer than the column is filed warns with
   the filed width (a 7-digit municipality against a 6-digit column gave 0 rows in silence); the value is never cut
   to fit. An empty cohort in `linked_deaths` warns.
3. **An adaptation that answers exactly as asked is not a warning** (`Adaptation.answers_as_asked`: the nation
   read state by state, a lake partition read from its source). It stays in `report.adaptations`.
4. **A period may be a list of consecutive years or months**; a list with a gap or of mixed precision is refused by
   name, never read as its two ends.
5. **A cube stratum may be a declared category of a column** (`{"category": "sex", "of": "SEXO"}`), read through
   `api.categories_of` from the column's codelist for the year, so SIH-RD (1/3) and SIM-DO (1/2) give one coding
   and an ignored code is null. `population_account.sex_of` is the same call.
6. **A DBC is inflated through a 64 MiB window into its file** (`pegasus_explode_chunked`), not into a map of the
   whole DBF: 1,729 to 308 MiB on the largest held file, bytes identical. This is ADR-0240's bound applied to the
   decoder.
7. **A label is a dictionary on the read path.** A `<name>_label` column and a rendered cell are
   `dictionary<int32, string>` in `readable` and `analysis` (`lookups.LABEL_TYPE`; `lookups.expand` is the one
   function that takes distinct values back to rows); `codes` is unchanged. Decoded, every answer is the old one;
   peak memory falls about 45% where labels dominate, and SIH-RD SP 2019 readable, which was killed, answers in
   5.9 GB. A consumer that needs plain text casts the column.
8. **What depends on one value is computed once per distinct value** in `decode/dbf.py` (a column's bytes),
   `linkage/levels.py` (distances, date digits) and `rates.py` (placement, bands), with outputs equal to the code
   replaced.

**Searched and rejected.** Ordering by month as a column: event datasets do not share a month column, and the
publication is the month for every monthly system. Padding or cutting a filter value to the filed width: it answers
a question the person did not ask (PRIN-exact-width). Dropping `_row` to save bytes: it is already delta-encoded and
its size is the permutation's entropy once rows are sorted. Mapping a sex code by a dict in `cubes.py`: the codelist
says it per system and year.

**What would reverse it.** A consumer that cannot read a dictionary column and cannot cast it (then `present()`
gains a plain-text option; the engine keeps dictionaries). A dataset whose reads are mostly by a column other than the period (then that column
leads the order, measured the same way); a C toolchain absent on the target machine does not, since the Python
fallback is kept.
