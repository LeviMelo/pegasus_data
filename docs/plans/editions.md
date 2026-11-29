# Editions: a publication's channels are read apart, never collapsed as formats (plan, 2026-11-29)

**Done (2026-11-29): ADR-0256, docs/evaluation/2026-11-29-editions.md.** Where the code made a decision below not hold as
written (natives-first stays among one edition's formats; the edition is computed, not stored in `file_facts`; editions
are scoped by system), the ADR says why.

## Why

`representations.py` (ADR-0047) treats every file of one logical publication as the same records in another format
and reads one. For SINAN that is false. DATASUS publishes each agravo-year twice: the DBC in its TabWin tree
(`SINAN/DADOS/FINAIS|PRELIM/`) and an export in `Dados_Abertos/SINAN/<agravo>/{csv,json,parquet,xml}/`. They are
different editions of the data, not formats of one file:
- the export carries the **discarded notifications** (`CLASSI_FIN` 5) and the DBC none (DENG 2020: 1,495,117 rows with
  538,654 discarded against the DBC's 975,842; no DENGBR of 2012-2026 holds a discard);
- the export has other columns (no `DT_DIGITA`; ZIKA 2016 has `CS_SUSPEIT` and lacks `ID_UNIDADE`, `ANO_NASC`) and
  other rows (ZIKA 2016 281,464 against 273,904; LEPT −412, TOXG +46);
- it is refreshed on its own calendar (DENG 2026: export 2026-09-26/10-10, DBC 2026-11-23).

ADR-0135, ADR-0190 and ADR-0207 patched the selector so that the DBC wins ("native first"); ADR-0190 left undone
"placing the refused export in a family of its own". The result is that 701 SINAN publications of 37 agravos exist
as both, and the export of every one of them is unreachable. A study that needs discards (the chance that an open
notification is discarded; a dengue nowcast that does not lean on kept versions, nees-gt-ms ADR-0092; any positivity
or investigation-outcome measure) cannot be written. OPEN_QUESTIONS 117.

## The concept

- A **representation** is the same records in another physical form (`.dbc`, `.dbf`, `.csv` of one tree): one is
  read, the cheapest (ADR-0047, ADR-0133). Unchanged.
- An **edition** is a channel through which the publisher issues the data under its own content rule (which records,
  which columns, when refreshed). Two editions of a publication are never collapsed: each is read by name, and a read
  never mixes them. One edition of each dataset is the default (today's behaviour: the DATASUS tree).

## Decisions

1. **Editions are declared, not coded** (`curation/editions.yml`): name, the path rule that places a file in it (a
   tree prefix, e.g. `/Dados_Abertos/`), whether it is the default, and what is known to differ, with its evidence
   (the facts above, by system). A file's edition is derived from its path at inventory, like its UF and date
   (`inventory/naming.py` → `file_facts.edition`). No series is named in code.
2. **Selection groups by (publication, member, edition).** `choose_representations` and `select_publications` collapse
   formats only inside an edition; `_exports_behind_native` and its family clause go (an export is never an
   alternative of a native file), with what ADR-0135/0190/0207 still need restated as edition rules.
3. **An edition has its own families.** A family is (system, series, edition, signature): the export's columns are
   its own (ADR-0190's undone item), so its normalisation plan and partitions are its own and never collide with the
   native ones in the lake (`lake_partitions` keyed by family). The schema census measures an export when it is first
   read (headers of a zipped CSV/JSON/Parquet), as ADR-0190's refusal path already reads them.
4. **A read names its edition.** `query(..., edition=None)`, `load`, `fetch`, `build_lake`, `cube` and the CLI take
   `edition`; None is the dataset's default. The report and `publications()` say the edition of every file.
   `info <DATASET>` lists the editions held and published, with years and the declared differences.
5. **Semantics are shared.** Variables, roles, codelists and derived columns of a dataset apply to every edition (same
   column names); a column an edition lacks is structurally absent for it, as across layouts today.
6. **Default reads do not change.** For every dataset, the default edition's selection is byte-identical before and
   after (the selection hash ADR-0190 used).

## Done when

- `query("SINAN.DENG", period=2020, edition="dados_abertos")` returns the export's 1,495,117 rows with 538,654
  `CLASSI_FIN` 5; the default read returns the DBC's 975,842, as now. Same for 2026 (export of its own date).
- The default selection hash over all datasets is unchanged; ZIKA/CHIK 2016 read the DBC by default and the CSV by
  edition, each with its own family and columns.
- `info SINAN.DENG` lists both editions; the manual is rebuilt; `search discarded` finds the export edition.
- ADR (supersedes the export clauses of ADR-0135/0190/0207), EVALUATION entry, ARCHITECTURE §2/§6 (the hierarchy above
  gains `edition`), DATA_SOURCES, OPEN_QUESTIONS 117 closed; the four checks pass.

## Not in scope

Reconciling the two editions record by record (no shared identifier is published); other systems' trees until one is
shown to be an edition rather than a format (the declaration makes adding one a YAML change).
