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

**Dengue, MGDI against SINAN.** MGDI_MS_NHM, category TC, 2024: Maceió 731.449 per 100,000 against 7,274 resident
notifications in SINAN-DENG 2024 (an implied population of 994,464); Brazil 3,087.5 against 6,564,924 notifications
(3,088.2 over about 212.6 million). The published rate is the public file's notifications over IBGE's estimate.

**Failures met and what was done.** Four large CSVs landing at once crashed the process twice (access violation in
DuckDB inside `raw_text.choose`): `mgdi_values` lands one file at a time and finished.

Not done: CGU's monthly transfers (optional, item 5); SICONFI's FINBRA bulk download (a PrimeFaces form with session
state, no general key for it yet); the SIOPS RREO annex and `indicador` endpoints (the indicators are SIOPS-MUNICIPAL's).
