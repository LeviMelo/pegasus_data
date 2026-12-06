# ADR-0259: The jobs with one home live in the model, and each principle names its guard
**Status:** active
**Date:** 2026-12-06
**Binds:** `model/overlay.yml`, `tests/test_guards.py`
**Rests on:** PRIN-one-home-per-job, PRIN-missing-is-not-zero, PRIN-exact-width, PRIN-place-municipality-by-the-rule, PRIN-paths-from-the-home, PRIN-data-facts-are-declared, PRIN-never-guess-a-code, INV-resources-not-written
**Amends:** ADR-0246

**Context.** Two mechanisms did one job. `scripts/homes.py` [removed 2026-12-06, ADR-0259] (ADR-0246) declared nine recurring jobs with their home,
call pattern and debts, and failed on a new match or a paid debt; the development skill's model holds capabilities
(a job, a home, a `detect` pattern, debts, `not_the_job`) that `arch.py check` checks the same way and `arch.py
ratchet` refuses at commit, in `scripts/` too. `arch.py extract` copied `homes.py`'s list into `model/model.yml`, so a
job was written in a script and read by another tool. And 15 principles and 2 invariants were "enforced by nothing"
(`arch.py check`, 2026-12-05), although tests that fail when several are broken already existed.

**Decision.**
- The nine jobs move into `model/overlay.yml` unchanged (job, home, pattern, debts). `scripts/homes.py` is removed;
  its job went to `model/overlay.yml` (`capabilities`), checked by `arch.py check` and `arch.py ratchet`. `arch.py
  find <words>` replaces `python scripts/homes.py WORD`.
- A principle whose text names an idiom is guarded by a capability with that idiom as its pattern, today's matches
  read one by one and listed as debts or `not_the_job`: `treat-a-missing-value-as-zero`, `pad-a-code-to-a-width`,
  `place-a-municipality-written-by-code`, `build-a-path-in-the-home`, `branch-on-a-system-name`,
  `give-a-code-its-label-by-hand`. They guard new lines only.
- A principle an existing test really breaks on names that test (`enforced_by`), and the overlay's check `K-guards`
  runs those tests at every `arch.py check`: missing-column-raises, labels-at-read-time (the read half),
  sentinels-per-field, keep-the-raw-value, record-source-conflicts, aggregates-are-sums, missing-is-not-zero (with
  its capability).
- Two guards are new, in `tests/test_guards.py`: nothing at runtime writes into the package (INV-resources-not-written)
  and geography selects publications, never records (PRIN-period-geography-select-publications). Each was shown to
  fail on a scratch copy of the package with the rule broken by hand (a seed install writing a marker into
  `resources/`; `load` filtering rows by the residence's state).
- A scan of the package for small jobs done in three or more modules registered `hash-a-file-s-bytes`
  (`acquire.cache.sha256_file`, four copies as debts).
- What has no honest guard stays `unchecked: true` with what was looked for: PRIN-codelist-keyed-by-system (its test
  module does not import), PRIN-identifiers-pass-through, INV-catalog-only-memory.

**Rejected.** Keeping `homes.py` [removed 2026-12-06, ADR-0259] beside the model: two lists of the same jobs drift. Patterns for "labels written in
build" (`_label`: 1 real hit in 5) and SQL `COALESCE(x, 0)` (19 hits, all counts and sort keys): a pattern drowning
in false hits is not a guard. Hashing in general (`hashlib.sha256()`: 4 real file hashes in 11 hits).

**Would reverse it.** The skill's tools reading a project's homes from somewhere other than the model.
