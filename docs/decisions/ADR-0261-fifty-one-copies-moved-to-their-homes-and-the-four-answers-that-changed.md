# ADR-0261: Fifty-one copies of a job moved to their homes, and the four answers that changed
**Status:** active
**Date:** 2026-12-06
**Binds:** `model/overlay.yml`, `src/pegasus_data/normalize/time.py`, `src/pegasus_data/normalize/types.py`, `src/pegasus_data/decode/archives.py`, `src/pegasus_data/decode/spreadsheet.py`, `src/pegasus_data/decode/admission.py`, `src/pegasus_data/persist/staging.py`, `src/pegasus_data/transport.py`, `src/pegasus_data/curation/categories.yml`
**Rests on:** PRIN-one-home-per-job, PRIN-never-guess-a-code

**Context.** The capabilities of `model/overlay.yml` listed 51 files that still did a job outside its home (archives 13,
spreadsheets 7, periods 9, free memory 5, file swaps 5, bands 4, numbers 4, hashes 2, and one each of HTTP, name
folding, sex labels and derived files). The owner asked for them paid (2026-12-06).

**Decision.**
1. Each copy now calls its home. Where the home lacked something it gained a general, opt-in parameter whose default
   answers as before: `time.period_bounds`, `time.month_sql`; `types.number`, `types.number_sql(decimal=, strict=)`,
   `to_number(bare_fraction=)`; `ArchiveFile` over an open stream, `ArchiveFile.size`; `sheets(typed=)`;
   `admission.available_memory`, `total_memory`; `staging.publish(staged, target, pauses=)`;
   `transport.download(keep_partial=)`.
2. Four answers changed, each seen on real input, and are accepted:
   - `rates` reads a sex through `semantics.categories` (the label pack's `male`/`female` spellings added to
     `curation/categories.yml`). SIM and SINASC labels written `M`/`F` and `Mas`/`Fem`, undecoded before, now decode;
     the old prefix match also read non-sex labels as a sex (`MALEMBA` as male) and no longer does.
   - A sheet whose declared size is wrong (`erroebloqueio.xlsx`: 0 rows through openpyxl's trusted dimension) is read
     whole by `decode.spreadsheet` (639 rows, 5 columns).
   - Two of 749,970 labels holding a mojibake dotless ı fold differently through `textenc`.
   - A file absent from the mirror raises `SourceAbsent` (a `ConnectionError`, which `snapshot` catches) instead of
     `httpx.HTTPStatusError`.
3. What stays, in the overlay with its reason: `intake.figure` (TabNet prints "-" for a true zero); the derived-file
   writers of `acquire/cache.py`, `catalog/seed.py`, `modelled.py`, `sources/sigtap.py`; and the debts of the
   forbidden-idiom capabilities registered the same day (ADR-0259), whose payment changes which codes or values are
   accepted.

**Evidence.** `docs/evaluation/2026-12-06-consolidation.md`: old code against new on the same real inputs.

**Reverses it:** a home whose general parameter turns out to serve one caller only goes back to that caller's
declaration, not to a copy.
