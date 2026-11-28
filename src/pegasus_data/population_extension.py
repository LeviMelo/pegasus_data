"""A population series carried past its last published year by another series' growth, as ``curation/populations.yml``
declares it (``builder: extended``, ``extends:``; ADR-0252).

The Ministry's POPSVS ends at its last file while the records go on (SIH and SINAN hold the current year). IBGE's
projections (``projpop``) hold every year to 2070 by state, sex and single age, and POPSVS is calibrated on them: its
municipal sums by state, sex and age are the projection's (2025: 4,368 of 4,374 strata equal, nees-gt-ms ADR-0071). So a
year ``y`` after the last file is the year before in each municipality, sex and age, times the projection's growth from
``y - 1`` to ``y`` in the municipality's state, sex and age (the base's open age, 80 and over, matched to the projection's
ages from 80 up). The state is then IBGE's and the split between its municipalities stays the last published year's.

Only the estimated years are written (``lake/population/<name>/``, one file a year, each with its method in the schema
metadata); `load_population` reads the base's own files for the years it holds and these for the rest, so a year the
base later publishes replaces its estimate without a rebuild. Bounded: one year of the base (about 0.9 million rows) at
a time."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .config import Settings
from .persist.staging import staged_tree
from .sources.ibge import KNOWN_SERIES, materialised

#: Schema-metadata key of an estimated year's file: JSON ``{"base", "by", "from_year", "method"}``.
ESTIMATE_METADATA = b"pegasus.estimate"


def method_text(name: str) -> str:
    """The method of ``name``'s estimated years, as one sentence (the declaration's ``extends.method``)."""
    return " ".join(str(KNOWN_SERIES[name].extends.get("method") or "").split())


def estimated_years(name: str, settings: Settings) -> tuple[int, ...]:
    """The years ``name``'s own files estimate that its base does not hold (a year the base publishes is the base's)."""
    spec = KNOWN_SERIES[name]
    own = materialised(settings.population_dir / name)
    base = materialised(settings.population_dir / str(spec.extends["series"]))
    if own is None:
        return ()
    return tuple(y for y in own.years if base is None or y not in base.years)


def _growth(by: str, year: int, open_age: int, settings: Settings) -> pa.Table:
    """``(uf, sex, age, ratio)``: the ``by`` series' population in ``year`` over ``year - 1`` by state, sex and age, the
    ages from ``open_age`` up summed as one."""
    from .api import load_population

    table = load_population(series=by, years=[year - 1, year], settings=settings)
    uf = next(c for c in ("uf", "ufcod") if c in table.column_names)
    grouped = pa.table({"year": table.column("year"), "uf": pc.cast(table.column(uf), pa.string()),
                        "sex": table.column("sex"), "age": pc.min_element_wise(table.column("age"), open_age),
                        "population": pc.cast(table.column("population"), pa.float64())}
                       ).group_by(["year", "uf", "sex", "age"]).aggregate([("population", "sum")])
    before = grouped.filter(pc.equal(grouped.column("year"), year - 1)).drop_columns(["year"]) \
        .rename_columns(["uf", "sex", "age", "before"])
    after = grouped.filter(pc.equal(grouped.column("year"), year)).drop_columns(["year"]) \
        .rename_columns(["uf", "sex", "age", "after"])
    joined = before.join(after, ["uf", "sex", "age"])
    return joined.append_column("ratio", pc.divide(joined.column("after"), joined.column("before")))


def build_extension(name: str, settings: Settings, *, through: int | None = None) -> dict[str, Any]:
    """Write ``name``'s estimated years: from the base's last year + 1 to ``through`` (the declaration's, else the
    current year), each the year before times the growth of the ``by`` series. Returns the years written and their
    totals. A stratum with no growth (a state, sex or age the projection lacks) raises: never a silent zero."""
    from .api import load_population

    spec = KNOWN_SERIES[name]
    ext = spec.extends
    base, by = str(ext["series"]), str(ext["by"])
    held = materialised(settings.population_dir / base)
    if held is None:
        raise FileNotFoundError(f"{name} extends {base}, which is not in the lake; run `pegasus-data population --series {base}`")
    last = max(held.years)
    end = int(through or ext.get("through") or date.today().year)
    previous = load_population(series=base, years=last, settings=settings)
    previous = pa.table({c: previous.column(c) for c in ("municipality", "sex", "age")}
                        | {"population": pc.cast(previous.column("population"), pa.float64())})
    open_age = int(pc.max(previous.column("age")).as_py())
    width = len(str(int(pc.max(previous.column("municipality")).as_py())))
    written: dict[str, Any] = {"base": base, "base_last_year": last, "by": by, "years": {}}
    with staged_tree(settings.population_dir / name) as target:
        for year in range(last + 1, end + 1):
            growth = _growth(by, year, open_age, settings)
            uf = pc.cast(pc.divide(previous.column("municipality"), 10 ** (width - 2)), pa.string())
            keyed = previous.append_column("uf", uf).join(growth.select(["uf", "sex", "age", "ratio"]),
                                                         ["uf", "sex", "age"])
            if keyed.num_rows != previous.num_rows or keyed.column("ratio").null_count:
                raise ValueError(f"{name} {year}: {previous.num_rows - keyed.num_rows + keyed.column('ratio').null_count} "
                                 f"strata of {year - 1} have no growth in {by}")
            population = pc.multiply(keyed.column("population"), keyed.column("ratio"))
            out = pa.table({"municipality": keyed.column("municipality"),
                            "year": pa.repeat(pa.scalar(year, pa.int64()), keyed.num_rows),
                            "sex": keyed.column("sex"), "age": keyed.column("age"), "population": population})
            out = out.sort_by([("municipality", "ascending"), ("sex", "ascending"), ("age", "ascending")])
            meta = {"base": base, "by": by, "from_year": year - 1, "method": method_text(name)}
            out = out.replace_schema_metadata({ESTIMATE_METADATA: json.dumps(meta, ensure_ascii=False).encode()})
            pq.write_table(out, Path(target) / f"{name}_{year}.parquet", compression="zstd")
            written["years"][str(year)] = round(float(pc.sum(population).as_py()))
            previous = out.select(["municipality", "sex", "age", "population"])
    return written
