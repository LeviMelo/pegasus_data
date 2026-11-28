# What a consumer reading by roles needed: one Federal District rule, race, mentions, POPSVS to 2026 (2026-11-28)

Regime: the working tree on cdc853ec, the one home (`C:\Users\Galaxy\pegasus_core_data`), Windows 11. ADR-0249 to
ADR-0252. Scripts and outputs: `data/probes/consumer_roles_2026-11-28/`.

**What was counted, and why.** nees-gt-ms will stop decoding DATASUS by hand; each capability it needs must give the
numbers it verified, or say where it differs.

- **Federal District** (`df_counts.py`; `df_small.jsonl`, `df_big.jsonl`): distinct `(year, code)` counts of six
  municipality columns over the whole lake, each code through the old recipe (by the year, as a lake read judged the
  window) and through `place_six`. SIH-RD identical 2008-2026 in both columns; the other changes are in ADR-0249.
  `dfcodes.py`: every DF code but 6 (39 rows) is in DATASUS's `DISTRFEDERAL`. Spot read through `query`: SIH-RD DF 2016
  `530040 -> 530010` (27,417), 2020 all 530010; SIA-AQ DF 2023 every 53xxxx Brasília.
- **Race** (`race_q.py`): `<column>_categoria` beside the code under `codes` and `readable`, AL: SIH 2023, SIM 2022,
  SINAN 2024, SINASC 2022 (`RACACORMAE`), SIA-AQ 2024; each code's category is its label's.
- **Mentions** (`mention.py`): E10-E14 in SIH-RD AL 2023 secondary diagnoses 45 = 45 (DuckDB over the same partitions),
  9 s with the scan pushed down; SIM-DO AL 2022 ATESTADO 3,798 = 3,798, blank 1 = 1; `death.causes` 3,798.
- **POPSVS_extended** (`popcheck.py`): 2025 and 2026 against nees-gt-ms's `data/pop/popsvs.parquet`, cell by cell: 0
  strata missing on either side, maximum difference 0; 2026 total 214,211,951 = projpop's. `load_population` of POPSVS,
  POPTCU and projpop by state answer as before.
- Checks: `ruff` on the changed files, `scripts/layers.py`, `scripts/homes.py`, `scripts/check_docs.py` pass.

**Not done.** `query(select=[role names])` (the evaluation's item 9) was not built; `select` takes columns. The old test
suite was not run. The race columns of SISCAN, e-SUS Notifica and the census carry no `category` yet.
