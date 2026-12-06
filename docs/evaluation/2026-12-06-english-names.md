# Every documented column has an English name (2026-12-06)

**Regime.** Commit 34d99b2b on master. One home (`C:\Users\Galaxy\pegasus_core_data`): catalog backed up to
`_catalog/catalog.sqlite.bak-20261206-names`, then `pegasus-data curate`, the home's map (`_compendium.current(wait=True)`
from the main checkout) and manual (`write_manual`). Measured on `compendium-75f62af42ce5ac5d.sqlite` by a script
(scratchpad, not kept) on the map's `variables` and `datasets` tables. Counted because the public site generated from
the map heads every column and dataset with its English name: a blank there, or a Portuguese name shown as the English
one, is visible to every reader.

| | before (`compendium-0f07a208f1c813b0`, master b1c03a9f) | after |
|---|---|---|
| variables without `translated_name`, not undocumented | 1,940 (layout_doc 1,470, web 470) | 0 |
| datasets whose `translated_name` is the Portuguese name | 9 (SISAGUA 6, SNGPC 2, SINAN.DENG) | 1 (SINAN.DENG: "Dengue" in both languages) |

- **Where the 1,940 were.** Intake declarations' columns, 1,015, written inline on the column or the shared dictionary
  entry (SISAGUA's 94). The variables files of ADR-0257, 582 (INEP 456). MGDI's RIPSA numerator and denominator headers,
  which a column pattern documents, 343; each gets an entry in `variables/mgdi/ripsa_headers.yml` with the pattern's
  description and source.
- **What a name is.** It is a translation of the publisher's Portuguese name, or of the dictionary wording the
  description quotes; it adds no meaning. Headers cut mid-word in the file keep the cut and end in "…"
  ("Numerator 6 - deaths from diseases ap…").
  - Two Sonnet agents drafted the names.
  - 30 of batch A were read against the official names. All 343 MGDI and all 32 SNGPC names were checked to be in place.
- **Defect found.** INEP `QT_MAT_PROF_TEC` held the literal "None" as its official name, written by the 2026-12-03 harvest
  where the dictionary's name cell is empty. It was removed, and the description now says that the dictionary gives
  only a definition.
- The 105 undocumented columns keep no name: they state no meaning (ADR-0257).
