# Every column description stands on its own (2026-12-06)

**Regime.** Branch `claude/self-contained-descriptions` from master b58ca40b. Before: the home's map
`compendium-568fa47799de331c.sqlite`, 6,796 described columns. After: the same columns' descriptions as the branch's
curation loads them (`parse_variable_file` over `variables/`, `intake_declarations.curation_docs`), measured by a
script (scratchpad, not kept). The map and the edition are rebuilt after the merge. Counted because the author found
that `QTINST07` read "count of male rest/observation rooms at this fixed grid position" and no page said what the
grid was: a description a reader cannot use alone is not one.

| | before | after |
|---|---|---|
| fails `validate_curation.py`'s new self-containment check (`_DEPENDENT`) | 121 | 0 |
| a copy of the label in capitals (census 2010) | 284 | 0 |
| under 40 characters | 492 | 115 |

- **The test.** On a column's page, its name, English name and description alone must say what one value is, for which
  entity, in what unit or coding, and with what caveat. A pointer to another column after that is fine. These fail:
  - handing the meaning to another entry ("Same culture test as LAB_CTESCA", "see that entry for the reasoning");
  - the curation's process words ("not in this batch", "grid position");
  - a bare label or fragment ("reais", "trams");
  - Portuguese only.
- **How the work was done.**
  - A pattern scan picked 2,288 candidates: 1,047 with a strong flag, and 1,456 that only name another column, of which
    one in five failed in a sample of 25.
  - Eight Sonnet reviewers judged them, each with the entries the description names and the column's own declaration.
    Their rule: no fact from outside those.
  - They rewrote 762 and kept 1,526. Every chunk's flagged entries were checked against the rewrites, and samples were
    read against the old text and the declarations.
  - Written by hand: the CNES installation block (63, below), `REGSAUDE` and `MICR_REG`, the 135 census imputation flags
    (one template naming the flagged variable), and nine left by the reviewers.
  - All 971 were applied field by field (only those lines change). The edit was matched on the column, its system and
    its old text: a first pass that matched without the system wrote two descriptions into another system's
    same-named column (BNAFAR and FNS `UF`); both were caught by a placement audit (997 placements, 0 misplaced after)
    and corrected.
- **CNES installations.** CNES.ST flattens the register's installation list (LFCES015) into 37 count columns. The
  layout names every one "Quantidade de salas/consultórios"; `Estabelecimento.def` (`sources/tab_cnes/`) names the slot
  types and groups them in four blocks under existence flags:

  | QTINST | block | flag | beds / dental units in those rooms |
  |---|---|---|---|
  | 01–14 | urgent and emergency care | `URGEMERG` | `QTLEIT05`–`09` |
  | 15–30 | outpatient care | `ATENDAMB` | `QTLEIT19`–`23` |
  | 31–33 | surgical centre | `CENTRCIR` | `QTLEIT32` |
  | 34–37 | obstetric centre | `CENTROBS` | `QTLEIT34` |

  On CNES.ST AL 2010-01 (2,427 rows) and 2023-01 (3,996), no block or bed column is ever above 0 when its flag is 0. In
  2010 the rows with counts are exactly the flagged rows (`URGEMERG` 150, `ATENDAMB` 2,057, `CENTRNEO` 46). `ATENDHOS` is
  1 exactly when one of `CENTRCIR`/`CENTROBS`/`CENTRNEO` is (106 of 3,996, 0 exceptions). Each `QTINST`, `QTLEIT` and
  flag description now says this.
- **Health regions in CNES.** `REGSAUDE` and `MICR_REG` are, by IT_CNES_1706 §2.1-2.2, the "região/micro-região de saúde
  NOAS" codes. On CNES.ST 2023-01 they are free text:

  | | AL | SE |
  |---|---|---|
  | `REGSAUDE` empty | 3,154 of 3,996 | 3,414 of 4,193 |
  | `REGSAUDE` distinct values | 55 | 42 |
  | municipalities with more than one value | 56 of 74 | 57 of 75 |
  | `MICR_REG` empty | 3,645 | 4,139 |

  The descriptions now say so and send the reader to the health-region classifications read from `CODUFMUN`. The source
  became `layout_doc`; it was a web dictionary that had copied the layout. `codelists.yml`'s establishment register
  still names `REGSAUDE` as its `health_region`; nothing reads that column of the register.
- **Left open.** 15 entries the reviewers could not make whole from the sources:
  - CENSO2010 `V0300`, `V0504`, `V0011`;
  - SIASUS `PERMANEN` (time unit) and `UDI_INDTR2`;
  - SIHSUS `TIPO`;
  - SINAN `ENTO_EXI_2`, `ID_EV_NOT`, `ID_S1_IGG_`;
  - SIOPS `VALOR10` and `VL_COLUNA10`;
  - SISAGUA `NO_ENDERECO` and `UNIDADE`, cut mid-sentence by their harvest and rewritten from the label;
  - CGU `NOME ÓRGÃO`;
  - SIHSUS `QT_DIAS_UTI`, whose description and official name disagree (OPEN_QUESTIONS 123).

  The 105 undocumented columns keep no description (ADR-0257).
- **The guard.** `scripts/validate_curation.py --self-contained` runs the check on the current map's descriptions, and
  the per-file check reports the same failures.
