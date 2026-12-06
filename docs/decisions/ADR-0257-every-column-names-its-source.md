## ADR-0257: Every column of the map names its source, and an undocumented one says so

**Date:** 2026-12-03. **Status:** active. **Evaluation:** `docs/evaluation/2026-12-03-metadata-gaps.md`.
**Binds:** `src/pegasus_data/semantics/curation.py`, `src/pegasus_data/semantics/intake_declarations.py`, `src/pegasus_data/_compendium.py`
**Rests on:** PRIN-never-guess-a-code

**Context.** The map (`compendium-2fd1bd18ed5d8ad1.sqlite`, 2026-11-29) held 1,032 of its 6,799 variables with no
`source` at all: every one was a column a source's files carry beyond what its declaration lists (INEP 456, MGDI 454,
S2iD 55, CGU 32 ...), so it had no description either, and nothing said whether anyone had looked for one. A public site
generated from the map will show each column's source, so a column with none must either get one or say why it has none.
Ten intake datasets whose series holds an underscore (SICONFI.DCA_I_E, ANS.TISS_*, IBGE.*_OBITOS, SIOPS.SUBFUNCAO_UF)
lost their declared row, biases and gotchas in the map; 96 datasets had no `known_biases`.

**Decision.**
1. **A column a declaration does not list is described in `curation/variables/<system>/<series>.yml`**, never by adding it
   to `intake.yml`'s `columns`: a column's `optional` is in the landing fingerprint (`intake.LANDED_KEYS`), so declaring
   it there would land the source again. Each entry carries the document it was read from (`source_ref`).
2. **The rung is the document's.** A publisher's data dictionary is `layout_doc`; a manual, a technical note, a model
   ficha or a file's own header is `web`. An intake source's declared columns are `layout_doc` only when the source
   declares a `dictionary`, `web` when it has only a `citation` (`intake_declarations.curation_docs`).
3. **A column no document defines is `source: undocumented`**, the last rung of `DOC_SOURCES`: no description and no
   translated name, its `reasoning` naming what was searched and when (the loader refuses one without it, or with a
   description). It asserts no meaning; a value pattern read from the records may be kept in `notes` (SIH.MT's state
   codes), never a reading of the name. The map does not count it in `columns_described`, the manual's meaning cell and
   `info` say "undocumented", and the coverage report counts it missing.
4. **`column_patterns` document the columns they match** in the map (`_compendium._describe_by_pattern`,
   `intake_declarations.pattern_docs`): the pattern's description followed by the header as filed.
5. **A family's bias is stated once** (`shared: known_biases` in a datasets file, as `unit_of_analysis` already was): SINAN's
   notification bias, with its evidence, reaches all 58 agravos; an agravo with a bias of its own replaces it (the
   workers'-health sentinel agravos, ACGR, ACBI, VARC).
6. **A dataset doc is resolved by its declared system and series first** (`_compendium._dataset_docs`); the id with its
   underscores read as the dot comes after.

**Consequences.** `inferred` keeps its meaning, a deduction from evidence; a gap is never counted as described. (A first
version wrote gaps as `inferred` with a description beginning "Undocumented"; that counted them as described, and was
replaced the same day.) Every bias written cites a document (Portarias GM/MS 204 and 205/2016, Maia-Elkhoury
et al. 2007, Bittencourt, Camacho & Leal 2006, DATA_SOURCES 6.1) or a measurement already recorded.
