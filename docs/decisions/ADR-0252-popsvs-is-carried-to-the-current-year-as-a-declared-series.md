## ADR-0252: POPSVS is carried to the current year as a declared series

**Date:** 2026-11-28. **Status:** active. **Request:** nees-gt-ms's architecture evaluation §6 item 3; its ADR-0071 is
the method, computed until now in its own pipeline.
**Binds:** `src/pegasus_data/population_extension.py`, `src/pegasus_data/curation/populations.yml`

**Context.** POPSVS ends at 2025; SIH and SINAN hold 2026. POPSVS is calibrated on IBGE's projection (projpop, Revisão
2024): its municipal sums by state, sex and age are the projection's. The modelled `population_account` is another
estimate (cohort-component, its own calibration), not the Ministry's series carried forward, so it does not answer a
consumer that must agree with POPSVS where POPSVS exists.

**Decision.** `populations.yml` declares `POPSVS_extended` (`builder: extended`, `extends: {series, by, method}`).
`population_extension.build_extension` writes the years after the base's last: the year before in each municipality,
sex and age times projpop's growth for the state, sex and age (ages from the base's open age summed); a stratum with no
growth raises. Only estimated years are files; `load_population(series="POPSVS_extended")` reads POPSVS's own for the
rest (`population` float64 throughout), so a later POPSVS year replaces its estimate unbuilt, and its metadata names
`estimated_years` and `method`. Built by `pegasus-data population --series POPSVS_extended` (in declared order after
POPSVS and projpop when every series is built).

**Consequences.** 2026: 214,211,951 people, projpop's 2026 total exactly; equal to nees-gt-ms's `popsvs.parquet` in all
1,805,004 strata of 2025-2026 (max difference 0). The build is not scheduled: a new year needs the command rerun.
