# ADR-0260: The model is the map of the code; ARCHITECTURE.md keeps the data model and the label ladder
**Status:** active
**Date:** 2026-12-06
**Binds:** `ARCHITECTURE.md`, `HOW_IT_WORKS.md`, `model/overlay.yml`, `scripts/check_docs.py`
**Amends:** ADR-0001

**Context.** `ARCHITECTURE.md` (665 lines, 82 KB) held, by hand, what the architecture model now holds and checks
against the code at every commit: the layers (`scripts/layers.py`), the module map (the model's components), the
persistent objects, the invariants, the public surface (the model's contracts) and a table of unifications (section
5) from which `arch.py extract` made 23 capabilities that nothing checked. Two copies of each fact drift; the
hand-written one had already drifted (module counts, a "111" exported names that was 121, then 136).

**Decision.**
- The map of the code is `model/ARCHITECTURE.generated.md`, generated from `model/model.yml` (extracted) and
  `model/overlay.yml` (by hand), together with each module's own docstring. Where a subpackage's docstring says only
  "Layer package.", the overlay's `components` says what it does (the old section 6, compacted).
- `ARCHITECTURE.md` keeps the shape in a few lines, section 3a (the data model) and section 4 (how a label is chosen).
- The runtime paths (old section 2) are told in `HOW_IT_WORKS.md`, with what it lacked merged in; the public surface
  by question (old 5a) is its section 6. The persistent objects (old section 3) are the overlay's `objects`, with the
  shipped snapshot and the reference warehouse added. The invariants are the overlay's, with their guards.
- The rows of section 5 were decided one by one: seven repeated a registered capability or an invariant and are
  removed; three became capabilities with a pattern (`convert-an-age`, `write-a-derived-file`,
  `place-a-municipality-written-by-code`); twelve finished unifications stay in the overlay, `unchecked: true`, with
  their home and deciding decision.
- `scripts/check_docs.py` checks rule 6 against the model (every module in a component, every component present and
  stating what it does, every module with a docstring) and rule 7 against `README.md`, `HOW_IT_WORKS.md` and the
  model's docstrings. Rule 5 checks the documents that describe the project as it is; a dated record may name a
  script removed after its date.
- `arch.py check` runs `scripts/check_docs.py`, `scripts/layers.py` and the guard tests (`checks:` in the overlay).
  `scripts/codehealth.py` is not among them: it is a diagnostic that always exits 0.

**Would reverse it.** The model failing to hold something a reader of the code needs and no docstring can say.
