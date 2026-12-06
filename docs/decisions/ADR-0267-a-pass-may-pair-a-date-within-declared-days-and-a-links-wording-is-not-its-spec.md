# ADR-0267: A pass may pair a date within declared days, and a link's wording is not its spec
**Status:** active
**Date:** 2026-12-06
**Binds:** `src/pegasus_data/linkage/engine.py`, `src/pegasus_data/linkage/store.py`, `src/pegasus_data/curation/links.yml`
**Checked by:** `tests/test_link_key_days.py`
**Amends:** ADR-0110, ADR-0112

**Context.** The hospital pass of `sih_admissions_to_sim` paired the discharge day with the death day exactly. Among
the in-hospital deaths its first pass links (which does not key the discharge day), the certificate is dated the day
before the discharge far more often than the day after (chapter I, 2019: Alagoas 838 on the day, 32 before, 6 after;
Bahia 4,022, 99, 61): a death near midnight, the AIH closed the next day. Separately, a stored run was served only
under a digest that hashed the link's `description`, so rewording nine descriptions for readers (0068e339) left every
stored run of those links unserved.

**Decision.**
- A pass key may carry a third element `{days: [first, last]}` (`Pass.near`): the right date falls from `first` to
  `last` days after the left one, under the same uniqueness and one-partner rules. One such key per pass; none beside
  a side's follow-up window or on the control's role. `[0, 0]` gives the pairs of the equality. The days are declared
  in `links.yml`, never in code, and every display of a pass's keys shows them (`Pass.keys_text`).
- The hospital pass of `sih_admissions_to_sim` declares `[-1, 0]`.
- `description` is not part of a spec's digest (`store._NOT_LINKING`). A run stored under the digest that hashed it
  is still served while the description is as it was (`store.spec_digests`, `_held_key`).

**Evidence.** `docs/evaluation/2026-12-06-consolidation-5.md` ("A day's tolerance"). `[-1, 0]` over Alagoas, Roraima
and Bahia, chapter I 2019: 38 pairs more, the pass's control pairs 5 before and 5 after, every earlier pair with the
same certificate. The 101 stored runs of nine links that were current before the digest change are current after.

**Rejected.** `[0, +1]` and `[-1, +1]`: the day after adds 8 pairs and 2 control pairs, the rate of chance.
`[-2, +2]`: control pairs 5 to 11. Dropping the earlier digest: it would have left 101 current runs unserved.

**What would reverse it.** A state or year where the `[-1, 0]` pass's control grows with its gain, or a source showing
SIH dates a discharge before the death.
