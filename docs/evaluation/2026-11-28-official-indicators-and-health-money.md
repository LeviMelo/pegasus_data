# Official indicators and health money: four sources landed by declaration (2026-11-28)

Regime: master after 90829fc1 (working tree of ADR-0248), the one home (`C:\Users\Galaxy\pegasus_core_data`) and a scratch
home (`C:\Users\Galaxy\pd_scratch_mgdi`, removed after), Windows 11, DuckDB 1.5.5. Probe files of nees-gt-ms
(`data/sondas/2026-11-28/`) read, not refetched. Artifacts: the units' sidecars under `registries/<source>/units/`.

**What was counted, and why.** Whether each source lands whole (every unit the publisher serves, every record a unit
holds) and means what its declaration says, judged against a figure the publisher or another system states.

| Source | Landed | Independent figure | Result |
|---|---|---|---|
| `mgdi_indicators` (MGDI-INDICATOR) | 969 indicators, 938 fichas, 31 listed and 404 | the listing's `count` 969 | equal |
| `mgdi_values` (MGDI-VALUES) | 503 files (466 answer 403), 110,733,411 rows, 55 families; 116,970 undated and some values null where a file writes `None` | each file's lines less the header (checked per unit); SINAN-DENG 2024 | every unit equal to its lines; Maceió and Brazil 2024 dengue as below |
| `siops_subfunction` (SIOPS-SUBFUNCAO), scratch home then the one home (equal) | 2020-2025, 5,564-5,570 municipalities a year, 501,045 lines | each table's TOTAL line; SIOPS-MUNICIPAL D.Total Saúde; the probe of Maceió 2024 | TOTAL = sum of lines for every municipality-year; D.Total equal to R$ 1 for 2,759-3,067 of ~5,566 a year, totals within 1.4% (2020) and 0.4% (after); Maceió 2024 1,371,862,333.19 in both and in the probe |
| `siops_subfunction_states` (SIOPS-SUBFUNCAO_UF) | 2,430 lines, 27 x 6 years | 15 lines per state-year | equal |
| `siconfi_entes` (SICONFI-ENTES) | 5,598 entities | the answer's `count` | equal |
| `siconfi_dca_functions` (SICONFI-DCA_I_E) | 2013 whole (949,241 rows, 5,450 entities) and 2014 under way when written; the rest resumes by unit | Maceió 2024 10.305 empenhada R$ 69,644,671.31 (nees-gt-ms probe) | equal, read through the declaration (also liquidada 69,120,797.19, paga 68,567,166.70); function 10 empenhada 2013 equals SIOPS's D.Total to R$ 1 for 2,523 of 5,347 municipalities, SIOPS 1.9% larger in sum |
| `fns_transfers` (FNS-REPASSES) | 1998-2007 (263 of 756 state-years, 4,448,132 rows, all placed) when written; resumes by unit | each sheet's TOTAL GERAL (VALOR LÍQUIDO); AL 2024 21,844 rows | every sheet's total equal to its rows to the cent; AL 2024 21,844 rows (scratch); Maceió's municipal fund 2024 683,534,215.07 gross = the probe |
| `cgu_transfers` (CGU-TRANSFERENCIAS), optional | 2014-01 to 2016-05 (29 months, 3,558,754 rows); 125 months refused | Maceió's municipal fund, function 10, January 2024 (scratch home) against the FNS's net value 36,426,754.27 | equal; then every request of this client answered 405 with a "Human Verification" page: not passed, not worked around |

**Dengue, MGDI against SINAN.** MGDI_MS_NHM, category TC, 2024: Maceió 731.449 per 100,000 against 7,274 resident
notifications in SINAN-DENG 2024 (an implied population of 994,464); Brazil 3,087.5 against 6,564,924 notifications
(3,088.2 over about 212.6 million). The published rate is the public file's notifications over IBGE's estimate.

**Failures met and what was done.** Four large CSVs landing at once crashed the process twice (access violation in
DuckDB inside `raw_text.choose`): `mgdi_values` lands one file at a time and finished. SICONFI answered 429 past five
tries with eight requests at once: three, with ten tries. The FNS answered workbooks that failed their CRC with two
requests at once: one at a time, and a body that does not read back whole is asked for again (`intake._whole`).

Not done: SICONFI's FINBRA bulk download (a PrimeFaces form with session
state, no general key for it yet); the SIOPS RREO annex and `indicador` endpoints (the indicators are SIOPS-MUNICIPAL's).
