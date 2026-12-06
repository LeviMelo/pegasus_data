# Five map defects from the encyclopedia's review, each read on the map and the lake

**Regime.** Branch `claude/connections-layer-669c87` on master `c77058d9`, 2026-12-06; test map built from the branch
into a scratch file, the one home read only; the home's map and manual rebuilt after the merge and `curate` (catalog
backed up first). Decision: ADR-0265 (amended).

| Defect | What the data said | Fix | Read after |
|---|---|---|---|
| link descriptions in the API's words | 6 of 21 (the per-codes links) said "params.codes", "the caller's", `match "principal"` | rewritten for a reader in `links.yml`; the mechanics are the declared `params`, now `links.parameters` | 0 descriptions with those words; 6 links with `parameters` |
| test runs among the runs | 2 runs read no record on one side: codes `ZZZ` (AL) and place `XX` (I21), both `sih_admissions_to_sim` | `link_runs.selected_nothing` from the run's own record counts, no hand list | exactly those 2 flagged; the manual lists them last as "selected nothing" |
| run periods as joined strings | the key flattens two scopes (`store._scope`); a padded right side is always a two-year span (`engine.padded_period`), so the key's shape says which tokens are which, also for 118 runs made under an earlier `pad_years` | `store.run_scope`; `left/right_year_from/to`, `left/right_geography`, `codes`, `match_mode` | 430 of 430 runs resolved ("2018-2019-2017-2020": 2018-2019 against 2017-2020) |
| SIH.RD `CBOR` in CBO 2002 while its meaning said CBO-1994 | lake, every SIH-RD file: 2002-2007 three characters, 194,918 of 194,921 `000`; 2008 on six digits, all 453 distinct codes in CBO 2002 | the vocabulary was right and the meaning wrong: description corrected; `000` declared missing beside `000000`. Audit of every described column naming another vintage (CBO-94, CID-9, CNAE 1.0): DIAG_PRINC, DIAG_SEC, SINAN CNAE are members of that vintage's own codelists | see the home rebuild below |
| a gotcha stored as a printed dict | 4 gotchas were unquoted YAML items holding ": ", read as mappings and printed by `str()`: SIH.RD (VAL_TOT), SIH.BASE_AIH1, SINAN.NTRA, SISCAN.SISCAN_CITO_MAMA | quoted; `parse_datasets_file` refuses a gotcha that is not text | 366 gotchas parse as text; see the home rebuild below |

Found on the way: `_write_links` read each spec from the top of `links.yml` instead of its `links:` section, so
`person_left`, `person_right` and `compared` were empty for all 21 links; now 15 carry their person roles and 8 their
compared pairs.

The site's second note added section references in reader prose: SIH.RD's eight "(§19)" pointed at this
repository's `DATA_SOURCES.md` and are removed (the comment above the gotchas keeps the pointer); SNGPC's "§3.7"
cites ANVISA's published data dictionary, a source a reader can open, and stays.

The site's third note: the facility subject listed no CNES dataset. The roles call the same establishment `facility`
where a record names it (151 columns state it, 87 name one, 77 datasets) and `establishment` where CNES describes it
(731 columns, 13 CNES datasets). `subjects.yml` `same_as` now declares the pair; on a test map from the branch both
subjects' rows carry it (`subjects.same_as`), and the facility page links to establishment with its counts.
