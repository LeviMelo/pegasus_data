# A consumer's five defects: one label path, glued codes, SIM 2014-2017's reading, derived places, `uf` (2026-11-28)

Regime: the working tree on 4af2f2bc, the one home (`C:\Users\Galaxy\pegasus_core_data`), Windows 11. ADR-0253.
Scripts and outputs: `data/probes/consumer_defects_2026-11-28/`. Reported by nees-gt-ms's declared extractor.

- **Labels** (`m1.py` → `levels_one_path_2026-11-28.json`): `code_labels("SIM.DO", "SEXO", 2020, 0/1/2/9)` `{}`,
  `levels` 4 labels; SIH-RD `RACA_COR` `{}` against 6. Through the old and the new path: `race_reliability` SIH-RD SP
  2022 ok 2,518,624 / too_few 17,595 → ok 2,487,664, unreliable 23,485, suspect 7,475, too_few 17,595; `sex_of`
  SIM-DO 2022 1/2/0 → None/None/None before, M/F/None after; SIH-RD unchanged.
- **Glued codes** (`m2.py`, `m2b.py`, `m2d.py` → `atestado_glued_2026-11-28.json`; SIM-DO, `query(geography=None)`):
  11 ATESTADO cells in 2015-2026 hold codes written together (`I64E149 I10`, `I489N185`, `J159U041`). Deaths
  mentioning E10-E14, before → after: 2015-2024 equal (2015: 122,089), 2025 188,474 → 188,476, 2026 110,294 = 110,294;
  0 lost in any year; tokens +1 (2016, 2020, 2021), +6 (2025), +2 (2026). One new distinct token, `U041` (2026), outside
  DATASUS's ICD-10 table: written so (`J159U041`), undecoded before and after. The pieces the grammar does not cover
  are fragments (`E`, `F1`, `149`: 117-2,742 a year), mostly at the file's width; they stay as written.
- **SIM 2014-2017** (`m3b.py` → `m3b_2015.txt`, `m3c.py`): the 27 state files and DOBR hold the same deaths (2015:
  1,264,175 each); declared ATESTADO width DOBR 33/34/36/34 against 50 in the states; state cells longer than the
  national width 5,703 / 3,453 / 3,575 / 4,642; the states' ATESTADO cut at that width equals DOBR's as a multiset (0
  differences, each year). E10-E14 in ATESTADO, 2015: states 122,089, DOBR 121,709 (the 380). 2015 also differs in
  LINHAA-D, LINHAII, CRM (947), ESTABDESCR (618), all columns DOBR declares narrower.
- **Derived places** (`m5.py` → `derived_places_2026-11-28.json`): `CODMUNRES_municipio`, `CODMUNOCOR_municipio`
  (SIM-DO 2015-2026) and `ID_MUNICIP_municipio` (SINAN-DENG 2015, 2020, 2024, 2026) equal `place_six` of the raw code on
  every row; null where it places nothing (CODMUNRES 3,401 in 2015 to 1,031 in 2026; CODMUNOCOR 34 to 5; ID_MUNICIP 0).
  SINAN's `DT_*` are `date32` in 6,576 of 6,709 file-columns of the lake; the 133 text ones are HANT 1999 (`YYYYMMDD`)
  and all-empty columns of ANTR, LTAN, ROTA, SDTA.
- **`uf`** (`t7.py`): `select=["uf"]` gave `UF`, null; now `uf`: SIM-DO AC 2016 `AC` 3,763; SIM-DO 2016 national
  read 27 states (AC 3,763 ... ); SINAN-DENG 2024 and SIM-DO 2020 `BR`.

Not verified: `uf` on a read from the server rather than the lake; the population account not rebuilt.
