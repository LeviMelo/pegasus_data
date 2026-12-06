## ADR-0250: Colour or race is one category across systems, read from the label

**Date:** 2026-11-28. **Status:** active. **Request:** nees-gt-ms's architecture evaluation §6 item 1.
**Binds:** `src/pegasus_data/curation/categories.yml`, `src/pegasus_data/semantics/categories.py`, `src/pegasus_data/view.py`
**Rests on:** PRIN-never-guess-a-code, PRIN-keep-the-raw-value

**Context.** SIH and SIA code parda 03 and amarela 04; SIM, SINASC, SINAN and SIVEP code amarela 3 and parda 4 (their
codelists, DATA_SOURCES §1.9). Sex had one canonical reading (`curation/categories.yml`, `canonical_sex`); race had
four inline copies of one map in the linkage roles (`categories: {white: [branca], ...}`) and nothing a query returned.

**Decision.** `categories.yml` declares `race` (white, black, brown, asian, indigenous: the linkage keys, so role tables
built before read the same; spellings branca, preta, negra, parda, amarela, indígena). `semantics.categories.canonical`
reads any declared category from a whole label (`canonical_sex` is it for sex). A linkage role names it
(`categories: race`). A derived column declares `category: race`: each code is labelled by the codelist the renderer
chooses for its family and year (`codelist_levels`) and the label read whole; "ignorado", "sem informação" and an
unlabelled code are null, the raw column beside. Declared as `<column>_categoria` on SIH `RACA_COR`, SIM `RACACOR`,
SINASC `RACACOR` and `RACACORMAE`, SINAN `CS_RACA`, SIA `AP_RACACOR` and `PA_RACACOR`, RESP `RACACOR`.

**Consequences.** AL, one year each: SIH 03 -> brown (145,068), 04 -> asian (2,949), 99 null; SIM 4 -> brown (15,707), 3
-> asian (65); SINAN 4 -> brown, 9 null; SINASC and SIA-AQ likewise. The other race columns (SISCAN, e-SUS, the census)
are not declared yet.
