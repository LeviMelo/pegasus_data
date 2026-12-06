## ADR-0249: A municipality code is placed by one rule in every system and year

**Date:** 2026-11-28. **Status:** active. **Request:** nees-gt-ms's architecture evaluation
(`docs/avaliacao/2026-11-28-arquitetura-sobre-o-pegasus-data.md` §2, §6 item 2), which found four rules for the Federal
District's administrative-region codes.
**Binds:** `src/pegasus_data/geography.py`, `src/pegasus_data/view.py`, `src/pegasus_data/linkage/roles.py`, `src/pegasus_data/semantics/curation.py`
**Rests on:** PRIN-place-municipality-by-the-rule
**Checked by:** `tests/test_guard_meaning.py::test_a_municipality_code_is_placed_by_the_rule_not_by_its_first_six_digits`
**Amends:** ADR-0207 (its clause 3: the `remap` recipe's `ranges` and `municipalities_only` give way to `place: municipality`).

**Context.** `geography.place_six` already was "the one placing rule" (a state of one municipality is that
municipality; a 7-digit code by its first six; `legacy_places`), used by the intake, rates, fields and CNEFE. Beside it,
six derived recipes carried their own list of 18 region codes and a hand window each (`MUNIC_RES_municipio` and
`MUNIC_MOV_municipio` 2008-01..2017-12, `CODUFMUN_municipio` 2005-08..2017-12, `AP_MUNPCN_municipio` 2008-01..2021-12,
`PA_MUNPCN_municipio` from 2008-08; `ID_MN_RESI_municipio` a range 530000-539999 and a null for any code of no
municipality), and `linkage/roles.py` mapped `starts_with "53"`. DATASUS publishes the regions: TabWin's `DistrFederal.CNV`
(`DISTRFEDERAL`), 21 codes to 2011 and 35 since; each is Brasília, which is what the one rule already says.

**Decision.**
- A derived column declares `place: municipality`; `view._placed` gives each code the municipality `place_six` places,
  and null (reported) where it places none. `remap`, `ranges`, `municipalities_only` and `valid` leave the derived
  schema; the six recipes use the key. `linkage/roles.py` places every 6- or 7-digit code by `place_six` (an unplaced
  6-digit code stays as filed for comparison, as before). `proximity._municipality_remaps` finds the key.
- The windows go: a region code is Brasília in every year. No list is kept: the region list is a confirmation, and the
  rule covers the 5399xx regions created after the current kit (539927, 539929, 539941, 539942, 539944).
- A lake-only `query` refreshes the catalog's curated docs when the curation changed (`semantics.curation.refresh_catalog`,
  moved from `_info`): until now an edit reached a lake read only after a fetch or `info`.

**Consequences** (counted on the one home's lake, 2026-11-28). SIH-RD `MUNIC_RES`/`MUNIC_MOV`: identical in every year
2008-2026 (153,724 to 196,704 region-coded rows a year to 2017, none after); `000000` in 1994-2006 (3,327 rows) and
`120000` in 1992 (37) become null. CNES-ST: 6,719 rows of 2005 newly Brasília (the window cut that year, so a lake read
left them). SIA-AQ: 36-96 rows a year newly Brasília (2013, 2022-2025). SIA-PA: 507-6,180 rows a year newly Brasília
(530005, 530015, 530000, 5399xx), and `999999` ("Ignorado ou exterior", 51.2 million rows in 2010) null instead of kept.
SINAN-DENG: identical 2010-2026; 2000 and 2006 gain 581,211 notifications whose 7-digit code the old range nulled.
