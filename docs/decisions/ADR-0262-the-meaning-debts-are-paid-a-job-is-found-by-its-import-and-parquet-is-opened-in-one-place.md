# ADR-0262: The meaning debts are paid, a job is found by its import, and Parquet is opened in one place
**Status:** active
**Date:** 2026-12-06
**Binds:** `model/overlay.yml`, `src/pegasus_data/persist/parquet.py`, `src/pegasus_data/persist/staging.py`, `src/pegasus_data/persist/kept.py`, `src/pegasus_data/geography.py`, `src/pegasus_data/modelled.py`, `src/pegasus_data/_aggregate.py`
**Rests on:** PRIN-one-home-per-job, PRIN-missing-is-not-zero, PRIN-place-municipality-by-the-rule, PRIN-labels-at-read-time, PRIN-missing-column-raises
**Amends:** ADR-0259, ADR-0261

**Context.** ADR-0261 left 16 files listed as debts on the meaning idioms (missing as zero, a municipality cut by
hand, hand-written file swaps), seven principles whose guard was a sentence, and patterns that a reworded call
passes: an audit reworded 55 forbidden lines and 53 passed (`docs/evaluation/2026-12-06-consolidation-2.md`). The
owner gave full control of the package and of the `development` skill, and asked that what is found be fixed
(2026-12-06).

**Decision.**
1. **The debts are paid: 16 files to 1.** What stays is `intake.py`'s `figure`: TabNet prints `-` for a true zero.
   - A municipality's seven digits become six only through `geography.six_of` / `six_array`, which raise on a value
     that is not seven digits (eight call sites); cube places go through `place_six`.
   - A missing population in `rates` is null, not 0. An aggregate's unobserved cell is filled with its kind's
     identity (count 0, minimum +inf, maximum -inf, sum null), not 0.0 for every kind.
   - `persist.kept.write_if_absent` (first writer wins) writes a blob and the seed; `modelled.reencode` and SIGTAP's
     history write through `write_atomic`. `persist.staging.move_in` moves a finished file or folder into place
     through a temporary name beside the target, for `adopt`, the intake's landing and CNEFE.
   - `field_rate` keeps a value whose status is `ok` or `value` (cube-backed fields gave no rate), and the
     linkage role cache lives in the work folder when the lake is read-only.
2. **A capability may name the library that does its job** (`imports:`), read from the syntax tree, beside its
   line pattern. Eight capabilities do (archives, spreadsheets, HTTP, FTP, YAML, DuckDB, free memory, file swaps). A
   module that needs a library's exception or type takes it from the home (`ftp_client.FtpError`, `FtpRefused`;
   `transport.Response`). `_holdings` caught `zipfile.BadZipFile`, which `ArchiveFile` never raises: it catches
   `DecodeError`.
3. **Parquet is opened for a scan in one place,** `persist.parquet.dataset`, which turns pyarrow's pre-buffering
   off: a filtered read of the population account held 3,818 MiB with the default and 458 MiB without. Fifteen call
   sites use it. `modelled.modelled_manifest` reads a product's manifest without its rows (`cubes` loaded 219 million
   rows to learn the manifest).
4. **The model is strict** (`strict: true`): a guard written as a sentence fails the check. Each of the seven
   principles names the tests and capabilities that hold it, and says in `guard_covers` what they do not cover.
5. **`scripts/` is checked like the package.** Its 56 existing copies are debts by file, so only new lines are held;
   `papers/` (study code of the research sessions) is ignored.
6. **Principle texts say what the code does.** A column a family lacks is null-filled with a report, a warning and
   Arrow metadata; `<name>_label` columns are stored only by `build --labels` (ADR-0173); and five more
   (`keep-the-raw-value`, `official-values-not-recomputed`, `sentinels-per-field`, `codelist-keyed-by-system`,
   `exact-width`) and two invariants (`decode-killable`, `catalog-only-memory`).
7. **A one-line library call is not a job** (`pq.read_metadata(p).num_rows`, `pq.read_schema(p).names`): it gets no
   home.

**Searched and rejected.** Widening each pattern until the reworded lines match: every widening found new false
hits, and the next rewording passes again; the import is what a copy cannot avoid. Holding `scripts/` to the whole
tree at once: 56 lines in audit scripts whose evaluations are closed. Returning a cube's extreme of nothing as null
in the accumulator: a merge of two states would then need a special case; the stored cell stays null.

**What would reverse it.** A pyarrow release whose pre-buffering no longer holds the unread columns (measure the
population account's filtered read again), or a workload of many small remote files, where pre-buffering is the
faster read.
