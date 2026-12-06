# Consolidation hand-over, 2026-12-06

The consolidation under the `development` skill, on `master` after 66b6c2fb, unpushed. Coordinated by one session;
done by three sessions and four agents on Opus, each on its own files.

## What changed

- **Decisions.** All 261 records carry a status word; every record in force but one has `**Binds:**` (ADR-0140, a
  licence decision no file carries out), 122 have `**Rests on:**`; 20 records carry a dated amendment for a file that is
  gone. No record changed status: none was found wholly replaced. New: ADR-0259 (jobs live in the model; each principle
  names its guard), ADR-0260 (the model is the map of the code), ADR-0261 (the copies moved, four answers changed).
- **Documents.** `STATUS.md` 70.8 KB to 9.4 KB; `ARCHITECTURE.md` 665 to 138 lines (the shape, the data model, the
  label ladder; the rest is the model and `HOW_IT_WORKS.md`); `OPEN_QUESTIONS.md` 59 KB to 25 KB; `CLAUDE.md` section 6
  now points to the model's principles; `scripts/homes.py` removed (ADR-0259); `.claude/defect_sweep_2026-11-22.md`
  resolved into `STATUS.md` "Open defects" and deleted; 173 evaluations stamped with their recording commit.
- **Code.** 51 copies of a job moved to their homes (ADR-0261). Debts: 55 at 66b6c2fb, 16 now, 14 of them under
  capabilities registered today.
- **Model.** 35 capabilities (23 with a pattern), `checks:` K-docs, K-layers, K-guards run by `arch.py check` at every
  commit. "Stated and enforced by nothing": 23 capabilities, 2 invariants, 15 principles at 66b6c2fb; 12, 1, 1 now.

## Verified, and how

- Each moved copy against the old code on the same real inputs: `docs/evaluation/2026-12-06-consolidation.md`.
- `arch.py check .`: 0 failures. `devgraph.py check .`: 0 findings. `scripts/check_docs.py`: consistent.
- `pytest -q -m "not network"`: 1,673 passed, 30 skipped, 1 failed:
  `tests/test_query_api.py::test_primary_query_reports_structural_absence_in_report_and_arrow_metadata`
  (`KeyError: Field "DIAG_SECUN" does not exist in schema`). It fails the same way on 66b6c2fb in a clean worktree, so
  it is not of this work; not fixed, since whether the absent column should come back null-filled is a decision of
  meaning (PRIN-missing-column-raises).
- `ruff check src scripts tests`: 20 findings, all in files this work did not touch or on lines as at 66b6c2fb
  (`persist/cluster.py`, `rates.py:360`, seven test files).

## What remains, with its reason

- **Debts (16).** `intake.figure` (TabNet's "-" is a true zero); derived-file writers in `acquire/cache.py`,
  `catalog/seed.py`, `modelled.py`, `sources/sigtap.py` (race or handle-release logic of their own); place a
  municipality (5), pad a code (4), missing as zero (`rates.py`), hash (`sources/ibge_cnefe.py`): paying them changes
  which codes or values are accepted, a decision of meaning each.
- **Unchecked.** `PRIN-identifiers-pass-through` (nothing tests that an identifier passes unmodified);
  `INV-catalog-only-memory` (only the reference warehouse is rebuilt in a test); 12 finished unifications no line
  pattern can watch. `normalize/engine.py` can emit `<name>_label` columns: whether that breaks "never written into the
  lake" was not settled.
- **Jobs without a home yet:** a JSON file read by hand (14 modules), Parquet row counts and column names, a period
  composed as `year * 100`, a class by cuts (`size_class`, `_class_of`), a sheet as a typed frame.
- **Evaluations.** `devgraph.py stale` calls 129 stale: they measured code since changed, which is what a dated
  measurement is. Not re-measured.
- **Plans.** `docs/plans/` was not pruned: `principles-audit-2`, `editions` and `legacy-audit-2026-11-21` are finished,
  but the overlay's principle sources and several decisions cite them.
- `DATA_SOURCES.md` sections 14 to 22 still weave landing notes into the facts.

## The hooks and rules files in live sessions

- **Rules on opening a file: yes.** Reading `src/pegasus_data/_age.py` with the Read tool loaded
  `.claude/rules/arch-project.md`. Sessions that read through the shell got none.
- **Edit hook: yes, with noise.** After a write it delivered the decisions that bind or mention the file. It answered
  a copy once ("`scripts/check_docs.py` line 85, 87 does 'read a curation YAML'"), correctly. But it fires on any shell
  command and reports other sessions' working-tree changes as the command's: three sessions received decisions and a
  blocking error for files they never touched.
- **Commit guard: yes.** `git commit --dry-run --no-verify` was denied before it ran ("This repository's commit
  checks may not be skipped").
- **Commit gate: yes.** The consolidation commit was refused three times, each rightly: rules files out of date
  after a new decision; two `yaml.safe_load` lines in `scripts/check_docs.py` outside the YAML home (now `not_the_job`,
  cited); and 34 escapes until each kind had its `Escape:` line.
- **Side sessions cannot write under the repository's `.claude/`** (the app's own rule), so their reports went to the
  shared notes folder.

## Gaps in the skill's tools (not edited; the fix proposed)

- `devgraph.py` reads jobs from `scripts/homes.py` only and hard-codes the check scripts: read the model's
  capabilities and `checks:`.
- `devgraph.py check` judges a removed file by the 160 characters around each mention and ignores digit-only commit
  hashes and paths ending in `.parquet`/`.gz`: let a header amendment naming the path clear every mention; accept any
  hash git resolves.
- `devgraph.py check` prints six items per group: add `--all`.
- `arch.py rules` lists unchecked capabilities as "refused at commit"; `enforced_by` free text is never checked.
- `arch.py extract` still reads `homes.py` and sections of `ARCHITECTURE.md`.
- The gate accepts only an amendment inside the old decision's file, not a new decision that amends it.
- The edit hook should look only at files the tool call wrote.

## Round two, the same day (ADR-0262)

The owner gave full control of the package and of the `development` skill and asked that what is found be fixed.

- **Debts** 16 files to 1 in the package (`intake.py` `figure`); `scripts/` is now checked, its 56 copies debts by file.
- **The tools** (`~/.claude/skills/development/`, backup beside it dated 2026-12-06): a capability's `imports:`, read
  from the syntax tree; `witness:` lines; guards validated; `strict: true`; the ratchet compares line texts; one scan
  for `check` and `ratchet`; `ignore:` by folder name; the edit hook answers only for files the call wrote.
- **Found by the guard audit and the profile, not yet done:** `STATUS.md` "Next" 2 and 3 and four new open defects.

## Round three, the same day (ADR-0263)

- **Done:** the cluster order (publication first), the chunked DBC inflate, labels as dictionaries on the read path,
  linkage levels and rates once per distinct value, a category stratum for cubes, reads that say what they could not
  match. Two Opus agents worked in worktrees on disjoint files and were merged after their diffs and numbers were read.
- **Left:** `STATUS.md` "Next" 2 and 3 (typed analysis columns from declared types; the guard tests; the `sources/`
  modules against the intake) and the open defects there.

## Round four, the same day (ADR-0264 amended)

- **Done:** an analysis answer typed from the roles where the header says text; the air graph's blank counts as
  null; two per-column lookups of the year read memoised; twenty more guards that fail under mutation, and the three
  defects they exposed (a fetched span's union schema, a rows filter on a column a generation lacks, a published week
  typed a date); the skill's four open tool gaps checked in `arch.py` and `devgraph.py`: all closed in code.
- **Waiting on the owner (each changes the one home):** re-encode closed lake files to the publication-first order;
  rebuild the air graph; move per-state intake files out of `uf=BR`; the `year=0` partition; the municipality code
  forms.
- **Left:** `STATUS.md` "Next" and its open defects.

## Round five, the same day (ADR-0266 amended)

- **Done:** the year read's shared decisions once per read; every intake unit placed by its declaration; records
  with no year in no year; the catalog's first open one at a time; linkage at 1.0 to 1.3 GB after the widths fix.
- **Waiting on the owner:** as round four, with `pegasus-data intake-register` as the one command that moves the
  held intake units.

## After round five, the same day (ADR-0267)

- **Done:** two intakes that failed on a fresh home; the scripts' debts 56 to 5; a pass key with a day window, and
  the hospital pass of `sih_admissions_to_sim` taking the day before; a link's wording out of its digest (runs stored
  under the earlier digest stay served); the follow-up's `corrected` counting what a pass outside the sensitivity
  finds; a link computed under a read-only lake returned with a warning, not refused after the work.
- **The offline suite** on the code of `03b5f1f3`: 1,716 passed, 30 skipped, 0 failed.
- **Recompute when asked:** the 189 stored runs of `sih_admissions_to_sim` (its pass changed) and 29 of three links
  reworded in 0068e339.
- **Waiting on the owner:** as round five.
