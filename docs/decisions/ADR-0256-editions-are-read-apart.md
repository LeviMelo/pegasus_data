## ADR-0256: A publication's editions are read apart, never collapsed as formats

**Date:** 2026-11-29. **Status:** active. **Supersedes:** the export clauses of ADR-0135 (the export as the fallback of
an unreachable DBC), ADR-0190 (the export refused for its columns, then the DBC; "the export in a family of its own" left
undone) and ADR-0207 (a DBC never an export copy, so SINAN's selection reads the DBC). **Plan:** `docs/history/2026-11-29-editions-plan.md`.
**Closes:** OPEN_QUESTIONS 117.
**Binds:** `src/pegasus_data/curation/editions.yml`, `src/pegasus_data/semantics/editions.py`, `src/pegasus_data/representations.py`, `src/pegasus_data/retrieve.py`, `src/pegasus_data/semantics/schema.py`

**Context.** `representations.choose_representations` grouped every file of a logical publication (`logical_id` and
member) and read one, as formats of the same records. DATASUS publishes each SINAN agravo-year twice, the DBC under
`SINAN/DADOS/FINAIS|PRELIM/` and an export under `Dados_Abertos/SINAN/<agravo>/{csv,json,parquet,xml}/`, and the export
is other records: the discarded notifications (DENG 2020: 1,495,117 rows, 538,654 `CLASSI_FIN 5`, against the DBC's
975,842, none), other columns, other rows, its own refresh dates (DATA_SOURCES, "SINAN residence codes and
representations"). The patches that made the DBC win left the 701 publications that exist as both with an unreachable
export, and the exports sat in the DBC's families (the stratum was sampled by its DBC), under a plan of the DBC's columns.

**Decision.**
1. **An edition is declared** (`curation/editions.yml`, its shape in `semantics/schema.py`): a name, `what_it_is`, a
   `path_prefix` and the `systems` whose files under it are the edition, each with what differs and the evidence; one
   edition is the `default` and takes every file no other claims. Declared: `datasus` (default) and `dados_abertos`
   (`/dissemin/publicos/Dados_Abertos/`, SINAN). A file's edition is a function of its path and system
   (`semantics/editions.edition_of`); no series is named in code.
2. **Strata and families are keyed by it.** A stratum is (system, series, year, edition) and a family (system, series,
   edition, signature); the default edition's ids are unchanged, another's carry its name
   (`SINAN_DENG_dados_abertos_<signature>`), so its plan, bindings and lake partitions are its own even where its columns
   equal the DBC's (DENG 2014-2015). `families.edition` stores it (NULL: the default).
3. **The selector groups by edition** and never collapses two: a candidate is (logical publication, member, edition),
   and a row whose file is not of its family's edition (a catalog derived before this) is no candidate.
4. **A read names its edition**: `edition=` on `query`, `plan`, `load`, `fetch`, `build_lake`, `Builder.build`, `cube`
   (records) and `--edition` on `query` and `build`; None is the default. The plan, `QueryReport.edition` and
   `ReadRequest.edition` carry it. A family of another edition is placed the first time it is read
   (`retrieve.prepare_edition`: the system's inventory, no network; the new strata's samples landed and their headers
   read from disk; the families). `info <dataset>` lists the editions with the years each publishes and the lake holds,
   and what differs.
5. **Semantics are shared**: variables, roles, codelists and derived columns are the dataset's, for every edition.

**Where the plan could not hold as written.**
- *`_exports_behind_native` does not go.* Within one edition a system's own tree still holds lossy export copies that
  are formats, not editions (SIH's `/SIHSUS/XML/` and `/SIHSUS/DBF/`, 95 fields, beside the 113-field DBC), and without
  natives-first SIH-RD 2013-2014 refuses on contradictory measured signatures. It stays as the rule among formats of one
  edition; for SINAN it no longer sees an export. Whether SIH's XML/CSV tree is an edition is not claimed.
- *The edition is not stored in `file_facts`.* It is computed from path and system where needed (inventory, selector,
  `info`); stored per file it would go stale on a change of the declaration and is absent from a seeded catalog. It is
  stored on families, whose ids depend on it.
- *Editions are scoped by system*, not by path alone: IBGE's population files under `Dados_Abertos/SINAN/Populacao_SVS/`
  and the APAC and PNI exports are those datasets' only channel and stay in the default edition.
- *Reading an export's header by range* (the zip's directory, local header and first deflate block, `_RangedFile`) is
  kept for the census, but a ranged read that stops mid-file cost 60-90 s per request on the DATASUS server (the
  ABOR after a partial transfer; to the end of the file, 0.7 s), so the first read of an edition lands the sample and
  reads its header from disk: the read downloads it anyway.

**Evidence.** docs/evaluation/2026-11-29-editions.md: default selection hash over all 189 datasets unchanged (and,
after the SINAN re-inventory, unchanged but for two DBCs DATASUS withdrew on 2026-11-22); DENG 2020 read from the DBC
(975,842 rows, no discard) and from the export (1,495,117, 538,654 discarded), DENG 2026 (509,493; the export's Parquet
470,451, no discard) and ZIKA 2016 (273,904; the export 281,464 in its own family with `CS_SUSPEIT`).

**Consequences.**
- A default read is what it was; an unreachable SINAN DBC is now a fetch gap, never a read of the export's records.
- TETN 2022 and COLE 2023 exist only as exports: a default read finds no publication; `edition="dados_abertos"` reads
  them.
- The first read of an edition on a catalog from before (the one home, a fresh install's seed) re-derives that system's
  strata and families: about 15 s for SINAN, plus the samples' download.
- Extracts (`extract.py`) hold the default edition only.
