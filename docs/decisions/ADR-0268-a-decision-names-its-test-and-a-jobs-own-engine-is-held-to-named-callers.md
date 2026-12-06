# ADR-0268: A decision names the test that fails when it is contradicted, and a job's own engine is held to named callers
**Status:** active
**Date:** 2026-12-06
**Binds:** `model/overlay.yml`, `tests/test_guard_meaning.py`
**Rests on:** PRIN-one-home-per-job, PRIN-exact-width, PRIN-never-guess-a-code, PRIN-paths-from-the-home
**Checked by:** `tests/test_guard_meaning.py`

**Context.** The model reported its own weak points (`model/STATUS.generated.md`, commit `fcbfff1c`): 12 jobs with a
home that nothing enforced, 15 held by a line pattern alone, five principles guarded by regex only, one invariant with
no test, and no program that saw an edit contradicting a decision without removing a file.

**Decision.**
1. **A decision may name its test:** `**Checked by:**` in the header, a path or `path::test`. The gate refuses a name
   that does not exist. When a commit stages a file the decision binds, the test runs and a failure refuses the commit
   (`arch.py ratchet`). `status` counts the binding decisions with no test. Ten decisions name one today.
2. **A job done by the package's own engine is listed by that engine's name** under `imports`
   (`pegasus_data.api:scan`), with `callers`: the modules that take it by design. Relative imports are read by their
   full names. A new taker is refused; adding a caller is an escape. Five jobs moved from stated to checked:
   read-a-dataset, prepare-and-finish-a-read, decide-a-column-s-codelist, decide-a-file-s-system,
   choose-a-publication-s-files.
3. **A pattern reads a statement written over several lines as one line** (`ast.unparse`), beside its physical lines.
4. **A principle a pattern guarded gains a test of its behaviour** (`tests/test_guard_meaning.py`, run by K-guards):
   exact width, an unknown code, a sex from the whole label, a municipality by the rule, paths from the home.
   `INV-catalog-only-memory` is tested for the map: built, deleted and built again, no catalog row or lake file changes.
5. Six pattern-only jobs gained an import list (numpy, pandas, tempfile, hashlib, pyarrow).

**What stays unchecked, and why.** Seven jobs have no import or idiom of their own (each says so in the overlay). Nine
are idioms of plain Python (`// 100`, `/ 365.25`, a system name compared): a reworded copy passes, and the
principle's test is what holds the behaviour. 246 of 256 binding decisions name no test.

**Searched and rejected.** Counting a capability as checked because a test covers its home: a test of the home does
not find a second place. Running every decision's test at every commit: only the decisions a commit touches run.

**Reverses it:** a decision's test that fails for reasons unrelated to the decision more often than it catches one.
