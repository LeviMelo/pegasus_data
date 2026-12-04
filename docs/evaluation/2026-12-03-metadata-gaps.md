# Every column of the map names its source (2026-12-03, ADR-0257)

**Regime.** Commits fcaa93a5 and 60c87c10 (the `undocumented` rung) on master. One home
(`C:\Users\Galaxy\pegasus_core_data`): catalog backed up to `_catalog/catalog.sqlite.bak-20261203-metadata`, then
`pegasus-data curate` (3 s), the home's map (`_compendium.current(wait=True)`, 154 s) and manual (`write_manual`) from the
main checkout; measured on `compendium-b0554873ca43b3f8.sqlite` (23:12; rebuilt by another reader's call on the same code). Counted by a script (scratchpad, not
kept) on the map's `variables` and `datasets` tables: variables by `source`, datasets whose `known_biases`,
`what_one_row_is` and `gotchas` are filled, and `columns_total` against `columns_described`. Counted because the public
site generated from the map shows each column's source and each dataset's caveats: a blank there is visible to every reader.

| | before (`compendium-2fd1bd18ed5d8ad1`, 2026-11-29) | after |
|---|---|---|
| variables | 6,799 | 6,799 |
| source NULL | 1,032 | 0 |
| layout_doc / def / web / manual | 3,848 / 893 / 196 / 264 | 4,305 / 908 / 666 / 264 |
| inferred | 566 | 551 |
| undocumented (no document defines it; the search recorded) | (rung absent) | 105 |
| dataset columns described | | 12,294 of 12,399 (the 105 undocumented are not counted) |
| datasets with known_biases / what_one_row_is / gotchas | 102 / 188 / 185 of 198 | 198 / 198 / 198 |
| datasets with a column undescribed | 13 | 9, each only by its undocumented columns |

- **Sources found.** INEP's own dictionary (in the census zip, 2024 sheet) defines all 456 columns beyond the declared
  ones; CGU's Portal da Transparência dictionary 31 of 32; ANS's 13 of 13; SICONFI's API documentation 2 of 2; FNS's
  consulta 4 of 10; S2iD's manuals and IN MDR 36/2020 46 of 55; MGDI's OpenAPI and RIPSA fichas 30 of 111. TAB_SIH's
  RD.hlp documents VAL_SANG (the Dec 1994 name of a value column); IT_CNES_1706 documents CPF_UNICO.
- **Inferred checked against documents** (all 569 inferred entries of the curation, a Sonnet agent; every quote used
  re-read in the file; the 554 left, 551 of them in the map, were all among the 569): 15 upgraded
  to `def` from the TabWin DEFs of SIA (APAC and production kits 1994-2007) and the SIM DO kit. Two contradicted the held
  reading and were corrected: `APA_DATREF` and `PA_DATREF` are the month of attendance ("Mês Atendimento"), not a
  processing or reference period. `NUDIASOBIN`'s kit label confirms a 120-day timeliness count but not its end point;
  the description says so. 551 stay inferred: no document names them (SIA.AC's APA_DATEM, COB_*, EXA_*, UDI_*, UDO_*,
  153; SINAN, SISCAN, SISPRENATAL columns beyond their dictionaries; SIM's CODCART, CONTADOR, ESTABDESCR and four others,
  listed in the Estrutura do SIM with blank descriptions). Two left unresolved: `DT_ACID` (work-accident DEFs say
  "Inic.Sintomas", the dictionary "data do acidente") and `AR_SMRD` (the 2019 Informe Técnico's text is misaligned).
- **Recorded gaps (105)**, each `source: undocumented`, no description, the search in `reasoning`, values read kept in
  `notes`. A first version (fcaa93a5) wrote them as `inferred` with a description beginning "Undocumented", so the map
  counted them described (12,399 of 12,399) and `inferred` rose to 656; 60c87c10 replaced it:
  MGDI.INDICATOR 55 (the OpenAPI at `/api-prd/json` has no property descriptions; no RIPSA ficha names them);
  MGDI.VALUES 26 (the panel's place, period and category columns and `INDICADOR`: no dictionary published);
  S2iD 9 (`DH_TOTAL_DANOS_HUMANOS_DIRETOS`, `DM_TOTAL_DANOS_MATERIAIS`, `PE_PLEPR`, `DA_/DH_/PEPL_/PEPR_DESCRICAO`,
  `SETORES CENSITÁRIOS`, `PEPR_COMÉRCIO (R$)`; the portal's dictionary CSV answers a WAF page); FNS 6 (`ACAO/SERVICO/ESTRATEGIA`,
  `AGENCIA OB`, `BANCO`, `CONTA OB`, `PROCESSO`, `NO PROPOSTA`); SIH.MT 5 (`ESTADO`, `UFD_/UFS_IBGE`, `UFD_/UFS_SINPAS`:
  no MT layout in the FTP's or TAB_SIH's documents); CGU `AÇÃO`; SIA.AC `APA_CNSPAC`; SIH.RD `CGC_MANT`; SIOPS
  subfunction `ID` (not in MetaDados.pdf; no OpenAPI).
- **Biases.** SINAN's notification bias once for the 58 agravos (Portaria GM/MS 204/2016; Maia-Elkhoury et al. 2007,
  visceral leishmaniasis under-notified 42.2 % against SIH, 45.0 % against SIM), replaced for the sentinel workers'-health
  agravos (Portaria 205/2016) and the ones notified only when grave (ACGR, ACBI, VARC); SIH's secondary tables
  (Bittencourt, Camacho & Leal 2006); the declared SIA, SIM, SINASC and IBGE tables from facts already in DATA_SOURCES;
  four application distributions state that no bias applies.
- **Dataset docs.** The ten intake datasets with an underscore in their series (ANS.TISS_*, IBGE.PAREAMENTO_OBITOS,
  IBGE.SUBREGISTRO_OBITOS, SICONFI.DCA_I_E, SIOPS.SUBFUNCAO_UF) regained their declared row, biases and gotchas; no
  dataset's previously filled `what_one_row_is` or `known_biases` changed.
