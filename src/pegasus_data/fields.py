"""Context fields: IBGE's municipal statistics as a place × year layer.

A field is a property of a place and a year that is not a health event: GDP,
the weight of the public sector, agriculture. They are declared in
``curation/fields.yml`` by IBGE's own table and variable, read through the
general SIDRA interface (`pegasus_data.sidra`), and kept in ``<lake>/fields/<name>/`` one row per municipality
and year. Only totals are stored; a rate is computed at use over POPSVS.

IBGE's markers become a status: ``-`` is a true zero, while ``..`` (not
applicable), ``...`` (not available) and ``X`` (suppressed) are null with
their reason.

A field declared with ``series:`` is one measure of a series stitched across the censuses
(``curation/sidra/series.yml``): the same concept in 2000, 2010 and 2022 where IBGE's tables allow it, with the
series' own statement of comparability and gaps. A share is a numerator field over a denominator field.

A field declared in ``curation/intake.yml`` (`pegasus_data.intake`, ADR-0162) comes from a source that is not on the FTP and
is read, reduced and served by that one mechanism: the DEMAS API and the Portal de Dados Abertos' files.

Every declared field has a ``label``, its short name for a list (sentence case, about six words), beside ``what``, its
sentence; two fields that differ say how in their labels (`unlabelled_fields`, `shared_labels`).
"""

from __future__ import annotations

import numbers
from pathlib import Path
from typing import Any, cast

import pyarrow as pa

from .geography import six_array
from .persist import parquet
from .persist.kept import write_parquet_atomic
from .semantics.epoch import curated

__all__ = ["build_fields", "declared_fields", "field_rate", "load_field", "shared_labels", "unlabelled_fields"]


@curated(rooted=True)
def declared_fields(root: Path | None = None) -> dict[str, dict[str, Any]]:
    """The declared fields (``fields.yml`` and the intake sources'), once per curation epoch. Shared: not to be edited."""
    from .config import curation_root
    from .semantics.curation import read_yaml
    from .semantics.intake_declarations import intake_fields

    base = root or curation_root()
    return {**dict((read_yaml(base / "fields.yml", missing_ok=True) or {}).get("fields") or {}), **intake_fields(base)}


def unlabelled_fields() -> list[str]:
    """The declared fields with no ``label`` (the short name a list shows; ``what`` is the sentence). The list a reviewer
    closes, never a default."""
    return sorted(n for n, spec in declared_fields().items() if not str(spec.get("label") or "").strip())


def shared_labels() -> dict[str, list[str]]:
    """The labels two or more declared fields carry, folded as names are matched (case, hyphens and spaces do not tell
    two labels apart), each with its fields: fields that differ (SUS or all, jobs or persons) say how. Empty when none."""
    from .textenc import fold

    declared = declared_fields()
    seen: dict[str, list[str]] = {}
    for name, spec in declared.items():
        if str(spec.get("label") or "").strip():
            seen.setdefault(fold(spec["label"]), []).append(name)
    return {declared[names[0]]["label"]: names for names in seen.values() if len(names) > 1}


def _years(text: str) -> list[int]:
    """``2002-2023`` (a span) or ``2010, 2022`` (census years)."""
    out: list[int] = []
    for part in str(text).split(","):
        lo, _, hi = part.strip().partition("-")
        out.extend(range(int(lo), int(hi or lo) + 1))
    return out


def declared_years(spec: dict[str, Any]) -> list[int]:
    """The years a field declares (``years:``), or none when it declares none."""
    return _years(spec["years"]) if str(spec.get("years") or "").strip() else []


def _classification(spec: dict[str, Any]) -> str:
    """IBGE's ``classificacao`` parameter as the source string: ``59[1023]|2[6794]``; omitted ones are its Total."""
    chosen = spec.get("classification") or {}
    return "|".join(f"{k}[{v}]" for k, v in chosen.items())


def build_fields(settings: Any, names: list[str] | None = None, years: list[int] | None = None) -> dict[str, Any]:
    """Make each declared field readable by `load_field`: fetch or land what its cube or view reads (ADR-0217). Only the
    climate bases (raw observations) are written under ``<lake>/fields/``; every other field is served, never copied."""
    report: dict[str, Any] = {}
    sidra = None
    declared = declared_fields()
    # every CNES field is a records cube over the register the one reader serves (ADR-0217), cached by its fingerprint
    for name in [n for n, sp in declared.items() if sp.get("source") == "cnes" and (not names or n in names)]:
        if cnes_cube(name, declared[name]) is None:
            raise ValueError(f"{name}: a CNES field of no family the cube knows ({declared[name].get('family')!r})")
        table = load_field(name, years=years, settings=settings)
        report[name] = {"rows": table.num_rows, "cube": True}
    if "climate" in declared and (not names or "climate" in names):
        report.update(_build_climate(settings, years))
    chosen_brdwgd = {n: sp for n, sp in declared.items() if sp.get("source") == "brdwgd" and (not names or n in names)}
    if chosen_brdwgd:
        report.update(_build_climate_brdwgd(settings, chosen_brdwgd, years))
    chosen_intake: dict[str, list[str]] = {}
    from .semantics.intake_declarations import declared_sources

    sources = declared_sources()
    for name, spec in declared.items():
        if spec.get("source") != "intake" or (names and name not in names):
            continue
        if not names and (sources.get(spec["intake"], {}).get("origin") or {}).get("on_request"):
            # Too large to land whole (SI-PNI's doses): built only when named, with its years.
            report[name] = {"skipped": f"source {spec['intake']} is declared on request: name the field and its years"}
            continue
        chosen_intake.setdefault(spec["intake"], []).append(name)
    if chosen_intake:
        from .intake import build_source

        for source, fields in chosen_intake.items():
            result = build_source(settings, source, fields, years)
            report.update({f: result[f] for f in fields})
            report[f"intake:{source}"] = {k: v for k, v in result.items() if k not in fields}
    for name, spec in declared.items():
        if names and name not in names:
            continue
        if spec.get("source") in ("cnes", "intake", "inmet", "brdwgd", "records"):
            continue
        if sidra is None:
            from .sidra import Sidra

            sidra = Sidra(settings=settings)
        build = _build_series_field if spec.get("series") else _build_sidra
        report[name] = build(settings, sidra, name, spec, years)
    return report


def _build_series_field(settings: Any, sidra: Any, name: str, spec: dict[str, Any], years: list[int] | None) -> dict[str, Any]:
    """Fetch what a series field reads into SIDRA's fact store; the field is the cube ``series:<name>/<measure>`` and is
    served from the store by `load_field` (ADR-0217), never copied."""
    from .sidra.series import fetch_series

    fetch_series(sidra, spec["series"], log=lambda _m: None)
    return _cube_report(name, spec, years, settings)


def _build_sidra(settings: Any, sidra: Any, name: str, spec: dict[str, Any], years: list[int] | None) -> dict[str, Any]:
    """Fetch an IBGE aggregate (table, variable, the categories named) into SIDRA's fact store; the field is the cube
    ``sidra:<table>/<variable>`` and is served from the store by `load_field` (ADR-0217), never copied."""
    wanted = [y for y in _years(spec["years"]) if not years or y in years]
    variables = [int(spec["variable"]), *(int(v) for v in (spec.get("interval") or {}).values())]
    selection = sidra.selection(
        int(spec["table"]), variables=variables, periods=[str(y) for y in wanted],
        level=STATE_GRAIN if is_state_field(spec) else "N6",
        classifications={int(k): [int(v)] for k, v in (spec.get("classification") or {}).items()})
    report = sidra.fetch(selection, log=lambda _m: None)
    if report["shortfalls"]:                      # a request that returned fewer cells than it asked for: never a quiet gap
        raise RuntimeError(f"field {name!r}: SIDRA returned fewer values than planned: {report['shortfalls'][:2]}")
    return _cube_report(name, spec, years, settings)


def cube_of(spec: dict[str, Any]) -> tuple[str, dict[str, list[Any]]] | None:
    """The cube a SIDRA or series field is (source, where), or None for a field that is still built apart."""
    if spec.get("table"):
        return (f"sidra:{spec['table']}/{spec['variable']}",
                {f"c{k}": [v] for k, v in (spec.get("classification") or {}).items()})
    if spec.get("series"):
        return f"series:{spec['series']}/{spec.get('measure', 'value')}", dict(spec.get("where") or {})
    return None


STATE_GRAIN = "N3"


def is_state_field(spec: dict[str, Any]) -> bool:
    """A field read at the state level (``level: N3``): its rows are keyed by ``uf``, not by a municipality. A state
    value is never copied onto the municipalities: it is a cross-level covariate of 27 units, joined on ``uf``."""
    return str(spec.get("level") or "").upper() == STATE_GRAIN


def _field_from_cube(name: str, spec: dict[str, Any], years: list[int] | None, settings: Any) -> pa.Table:
    """A SIDRA or series field read from its cube, in the field's columns (municipality, municipality7, value, status,
    unit, source, year): what `load_field` returned when the field was a stored copy, value for value (evaluation
    2026-11-08-the-one-map: 26 fields, 0 differences). A field declared ``level: N3`` is read at the state place and has
    ``uf`` (the IBGE state code, two characters) and ``uf_abbr`` in place of the municipality columns; one declared
    ``interval: {lower, upper, cv}`` also has ``lower``, ``upper`` and ``cv``, IBGE's own variables of the same table, read
    like the value (a marker stays null)."""
    import pyarrow.compute as pc

    from .cubes import cube

    source, where = cube_of(spec) or ("", {})
    state = is_state_field(spec)
    interval = spec.get("interval") or {}
    declared = [str(y) for y in _years(spec["years"])]
    # Only the declared years are asked of the cube; a year the field does not have is no row, as the stored copy gave.
    periods = [str(y) for y in years if str(y) in declared] if years else declared
    place_columns = ({"uf": pa.array([], pa.string()), "uf_abbr": pa.array([], pa.string())} if state else
                     {"municipality": pa.array([], pa.string()), "municipality7": pa.array([], pa.string())})
    if not periods:
        return pa.table({**place_columns, "value": pa.array([], pa.float64()),
                         **{k: pa.array([], pa.float64()) for k in interval},
                         "status": pa.array([], pa.string()), "unit": pa.array([], pa.string()),
                         "source": pa.array([], pa.string()), "year": pa.array([], pa.int32())})
    place = "uf" if state else "municipality"
    table = cube(source, where=where, periods=periods, labels=False, place=place, settings=settings)
    table = table.filter(pc.is_in(table.column("period"), pa.array(declared)))
    code7 = pc.cast(table.column("place"), pa.string())
    unit = str(spec["unit"])
    extra: dict[str, Any] = {}
    if interval:
        table_id = source.partition(":")[2].partition("/")[0]
        keys = list(zip(table.column("place").to_pylist(), table.column("period").to_pylist(), strict=True))
        for part, variable in interval.items():
            companion = cube(f"sidra:{table_id}/{variable}", where=where, periods=periods, labels=False, place=place,
                             settings=settings)
            found = {(p, t): v for p, t, v in zip(companion.column("place").to_pylist(), companion.column("period").to_pylist(),
                                                   companion.column("value").to_pylist(), strict=True)}
            extra[part] = pa.array([found.get(k) for k in keys], pa.float64())
    if state:
        from .config import UF_NUMERIC

        codes = [str(c) for c in table.column("place").to_pylist()]
        located = {"uf": pa.array(codes, pa.string()),
                   "uf_abbr": pa.array([UF_NUMERIC.get(c) for c in codes], pa.string())}
    else:
        located = {"municipality": six_array(code7), "municipality7": code7}
    return pa.table({
        **located,
        "value": table.column("value"),
        **extra,
        "status": table.column("status"),
        "unit": pa.array([unit] * table.num_rows, pa.string()),
        "source": table.column("source") if spec.get("series") else pa.array(
            [_sidra_source(spec)] * table.num_rows, pa.string()),
        "year": pc.cast(table.column("period"), pa.int32()),
    })


def intake_cube(name: str, spec: dict[str, Any], settings: Any = None) -> dict[str, Any] | None:
    """The records cube an intake field is, or None for one still built apart: a count or a sum, with its `where` and
    `by`, over a landed dataset placed by a municipality's code or name, with place and time bindings (curated, read
    from its roles, or the place and period it was landed by). Shares (`outcome`), unpivoted margins and row registers are not yet cubes; neither is a field whose dataset
    holds no landed records, whose stored copy is then the only form of its data (ANS's beneficiaries)."""
    from .semantics.curation import semantics_for
    from .semantics.intake_declarations import declared_sources
    from .semantics.intake_declarations import strata as _strata

    if spec.get("source") != "intake":
        return None
    source = declared_sources().get(str(spec.get("intake")))
    if not source:
        return None
    fs = (source.get("fields") or {}).get(name)
    if not fs or fs.get("unpivot") or fs.get("rows"):
        return None
    place = source.get("place") or {}
    if place.get("type") not in ("municipality", "municipality_name") and place.get("states") is None:
        return None
    dataset = f"{source['system']}-{source['series']}"
    if semantics_for(dataset) is None or not _landed(source, settings):
        return None
    from .semantics.event_types import event_types

    try:
        events = [e["name"] for e in event_types(dataset)]
    except KeyError:
        events = []
    measure = fs["measure"]["sum"] if isinstance(fs.get("measure"), dict) else None
    cube_source = f"records:{dataset}/{events[0] if events else 'rows'}"
    # the intake lands every column upper-cased: a declaration's names are read as landed (PNI's st_documento)
    where = {"+".join(part.upper() for part in str(k).split("+")): v for k, v in (fs.get("where") or {}).items()}
    support = None
    if fs.get("outcome"):
        # a share's numerator: its population's records with the outcome, a row (0 where none) wherever the population has one
        if fs.get("by"):
            return None
        support = {"source": cube_source, "where": dict(where)}
        where = {**where, **{str(k).upper(): v for k, v in fs["outcome"].items()}}
    return {"source": cube_source, "dataset": dataset, "support": support,
            "where": where, "strata": [(c.upper() if c else c, alias) for c, alias in _strata(fs)],
            "measure": str(measure).upper() if measure else None,
            "grain": (source.get("period") or {}).get("grain") or "year",
            # a source placed by a state's code is read at state level, its field keyed by that code as filed
            "states": ({"as": str(place.get("as") or place["column"]).lower(), "prefix": str(place["states"])}
                       if place.get("states") is not None else None),
            "citation": str(source.get("citation") or source.get("what") or "")}


def records_cube(name: str, spec: dict[str, Any]) -> dict[str, Any] | None:
    """The records cube a ``source: records`` field is: the events of ``dataset`` (its ``event`` type, placed and dated by the
    dataset's default bindings, `cubes._bindings`) that meet ``where``, counted per municipality and year. ``where`` is the
    cube's own (codes, ``{prefix: [...]}``, ``{not: [...]}``); ``{garbage_codes: <edition>}`` is the prefixes of that
    edition's list (`semantics.code_structures.garbage_codes`), read from there and never copied."""
    if spec.get("source") != "records":
        return None
    where: dict[str, Any] = {}
    for column, rule in (spec.get("where") or {}).items():
        if isinstance(rule, dict) and "garbage_codes" in rule:
            from .semantics.code_structures import garbage_codes

            rule = {"prefix": sorted(set(garbage_codes(str(rule["garbage_codes"])).column("code").to_pylist()))}
        where[str(column).upper()] = rule
    dataset = str(spec["dataset"])
    event = spec.get("event") or "rows"
    source = f"records:{dataset}/{event}"
    # a municipality with events and none that meet `where` is a true 0 (the support is the event's own cube), not absent
    return {"source": source, "dataset": dataset, "support": {"source": source, "where": {}} if where else None,
            "where": where, "strata": [],
            "measure": None, "grain": "year", "states": None, "citation": f"{dataset} {event}"}


def _landed(source: dict[str, Any], settings: Any = None) -> bool:
    """Whether the home in use holds landed records of an intake source: asked of ``settings``' catalog, the process's
    only when none is given. It read the process's always: the map of another home answered from the default one, and
    raised where that one did not exist (2026-11-28)."""
    from .catalog.store import CatalogStore
    from .config import load_settings

    store = CatalogStore.shared((settings or load_settings()).catalog_path)
    try:
        return bool(store.query("SELECT 1 FROM families WHERE system = ? AND series = ? AND schema_source = 'intake' LIMIT 1",
                                (str(source["system"]).upper(), str(source["series"]).upper())))
    finally:
        store.close()


def _field_from_records(name: str, spec: dict[str, Any], plan: dict[str, Any], years: list[int] | None,
                        settings: Any) -> pa.Table:
    """An intake field read from its records cube, in the field's columns: (municipality, [month], its strata, value,
    municipality7, status, unit, source, year), as the removed `intake._derive` wrote them (evaluation 2026-11-09-the-cube-stage-1).
    An event source's events follow its event type (SRAG's notifications filed in two yearly files count once)."""
    import pyarrow.compute as pc

    from ._explore import explore
    from .cubes import cube

    # a field that names no years is read on the years its dataset publishes (SRAG's notifications)
    published = sorted({int(r["year"]) for r in explore(plan["dataset"]).as_dict()["rows"] if r.get("year")})
    declared = _years(spec["years"]) if str(spec.get("years") or "").strip() else published
    # a declared year the source has no record of is an empty year of the field, not a refusal: the cube refuses a
    # request made only of such years (yellow fever's file has no case in 2012, a year inside its declared span)
    periods = [y for y in (years or declared) if y in declared and y in published]
    columns = [c for c, _ in plan["strata"]]
    if periods:
        table = cube(plan["source"], periods=periods, grain=plan["grain"], by=columns, where=plan["where"],
                     measure=plan["measure"], support=plan.get("support"), settings=settings,
                     place="uf" if plan.get("states") else "municipality")
    else:
        table = pa.table({"place": pa.array([], pa.int64()), "period": pa.array([], pa.string()),
                          **{c: pa.array([], pa.string()) for c in columns}, "value": pa.array([], pa.float64())})
    code7 = pc.cast(table.column("place"), pa.string())
    period = table.column("period")
    n = table.num_rows
    states = plan.get("states")
    if states:
        from .config import UF_NUMERIC

        out: dict[str, Any] = {states["as"]: pa.array([f"{states['prefix']}{UF_NUMERIC.get(str(c), '')}"
                                                        for c in code7.to_pylist()], pa.string())}
    else:
        out = {"municipality": six_array(code7)}
    if plan["grain"] == "month":
        # a period kept at its year (its month not recorded) has no month, as the field had it
        month = pc.utf8_slice_codeunits(period, 5, 7)
        out["month"] = pc.cast(pc.if_else(pc.equal(month, ""), pa.scalar(None, pa.string()), month), pa.int32())
    for column, alias in plan["strata"]:
        out[alias] = pc.cast(table.column(column), pa.string())
    out.update({
        "value": pc.cast(table.column("value"), pa.float64()),
        **({} if states else {"municipality7": code7}),
        "status": pa.array(["ok"] * n, pa.string()),
        "unit": pa.array([str(spec.get("unit") or "")] * n, pa.string()),
        "source": pa.array([plan["citation"]] * n, pa.string()),
        "year": pc.cast(pc.utf8_slice_codeunits(period, 0, 4), pa.int32()),
    })
    return pa.table(out)


def rows_view(name: str, spec: dict[str, Any], settings: Any = None) -> dict[str, Any] | None:
    """A field that is a register of records (``rows:`` in its intake declaration: the field's column -> the record's), as
    a view of the landed records, or None while the source has none landed."""
    from .semantics.intake_declarations import declared_sources

    if spec.get("source") != "intake":
        return None
    source = declared_sources().get(str(spec.get("intake")))
    if not source:
        return None
    fs = (source.get("fields") or {}).get(name)
    if not fs or not fs.get("rows") or not _landed(source, settings):
        return None
    return {"dataset": f"{source['system']}-{source['series']}", "rows": dict(fs["rows"]), "where": dict(fs.get("where") or {})}


#: A register field answers with its records themselves. Above this many values (records x columns) the answer does not
#: fit a working machine's memory and is refused before it is read (`FieldTooLarge`).
REGISTER_VALUES_MAX = 60_000_000


class FieldTooLarge(ValueError):
    """A register field asked for more records than can be held at once. The message says how many, and how to read
    them in bounded memory."""


def _register_size(register: dict[str, Any], years: list[int] | None, settings: Any) -> int | None:
    """The records a register field would return for ``years``, from the lake files' footers (nothing is read), or
    None where the lazy scan cannot say."""
    from ._request import parse_dataset
    from .api import scan

    try:
        system, series = parse_dataset(register["dataset"])
        return int(scan(system, series, years=years or None, settings=settings).count_rows())
    except Exception:
        return None


def _field_from_rows(register: dict[str, Any], years: list[int] | None, settings: Any) -> pa.Table:
    """A register field read from its records (`query`), each record column under the field's name, with its year.

    The answer is as large as the register: ANS's hospital claim items of 2019 are 40,169,363 records by 9 columns,
    and reading them at once went past 9 GB in eight seconds (2026-11-27). A request above ``REGISTER_VALUES_MAX``
    values is refused with its size, before anything is read; a filter in the field's declaration is not counted, so a
    filtered register may be refused though its answer would fit."""
    import pyarrow.compute as pc

    from ._query_engine import query

    records = None if register["where"] else _register_size(register, years, settings)
    if records is not None and records * len(register["rows"]) > REGISTER_VALUES_MAX:
        dataset = register["dataset"]
        raise FieldTooLarge(
            f"this register is {records:,} records of {dataset} by {len(register['rows'])} columns for "
            f"{years or 'every year'}: too many to hold at once. Read it in batches "
            f"(pegasus_data.api.scan({dataset!r} split into system and series, years=[...], columns=[...]).iter_batches()), "
            f"or count and sum it where it lies (pegasus_data.cube('records:{dataset}/rows', by=[...], measure=..., "
            f"periods=[...])), or ask for fewer years")
    columns = list(dict.fromkeys([*register["rows"].values(), "year"]))
    period = [str(y) for y in years] if years else None
    table = cast("pa.Table", query(register["dataset"], period=period, geography="BR", select=columns, present="codes",
                  rows={k.upper(): [str(v) for v in vs] for k, vs in register["where"].items()} or None, settings=settings))
    named = {c.upper(): c for c in table.column_names}
    out = {alias: table.column(named[str(col).upper()]) for alias, col in register["rows"].items()}
    out["year"] = pc.cast(table.column(named["YEAR"]), pa.int32())
    return pa.table(out)


def margins_view(name: str, spec: dict[str, Any], settings: Any = None) -> dict[str, Any] | None:
    """A field whose margins the source publishes as columns (``unpivot:`` in its intake declaration: a column -> its
    margin and category; INEP's enrolments by sex, race and age band, each summing to the total), as one records cube
    per column over the landed records, or None while the source has none landed."""
    from .semantics.intake_declarations import declared_sources

    if spec.get("source") != "intake":
        return None
    source = declared_sources().get(str(spec.get("intake")))
    if not source:
        return None
    fs = (source.get("fields") or {}).get(name)
    if not fs or not fs.get("unpivot") or not _landed(source, settings):
        return None
    unpivot = fs["unpivot"]
    return {"dataset": f"{source['system']}-{source['series']}", "as": list(unpivot["as"]),
            "columns": {str(c).upper(): list(v) for c, v in unpivot["columns"].items()},
            "citation": str(source.get("citation") or source.get("what") or "")}


def _field_from_margins(name: str, spec: dict[str, Any], margins: dict[str, Any], years: list[int] | None,
                        settings: Any) -> pa.Table:
    """The margins field from its cubes: per column, the municipality sums of that column, keyed by the column's margin
    and category, in the field's columns."""
    import pyarrow.compute as pc

    from .cubes import cube

    declared = _years(spec["years"])
    periods = [y for y in (years or declared) if y in declared]
    first, second = margins["as"]
    parts = []
    for column, (margin, category) in margins["columns"].items():
        table = cube(f"records:{margins['dataset']}/rows", measure=column, periods=periods, grain="year",
                     settings=settings)
        code7 = pc.cast(table.column("place"), pa.string())
        n = table.num_rows
        year = pc.cast(table.column("period"), pa.int32())
        parts.append(pa.table({
            "municipality7": code7, first: pa.array([str(margin)] * n, pa.string()),
            second: pa.array([str(category)] * n, pa.string()), "value": pc.cast(table.column("value"), pa.float64()),
            "municipality": six_array(code7),
            "unit": pa.array([str(spec.get("unit") or "")] * n, pa.string()),
            "source": pa.array([margins["citation"]] * n, pa.string()),
            "year": year}))
    return pa.concat_tables(parts)


def _field_from_climate(name: str, spec: dict[str, Any], years: list[int] | None, settings: Any) -> pa.Table:
    """A BR-DWGD annual field from its cube (``climate:<measure>``), in the field's columns: ``ok`` when the year holds
    all twelve months, ``partial_year`` otherwise (the value kept), ``months`` what it rests on, ``source`` the release."""
    import pyarrow.compute as pc

    from .cubes import cube

    table = cube(f"climate:{spec['measure']}", periods=years, settings=settings)
    code7 = pc.cast(table.column("place"), pa.string())
    n = table.num_rows
    return pa.table({"municipality": six_array(code7), "municipality7": code7,
                     "value": table.column("value"),
                     "status": pc.if_else(pc.equal(table.column("status"), "value"), "ok", "partial_year"),
                     "unit": pa.array([str(spec["unit"])] * n, pa.string()), "source": table.column("source"),
                     "months": table.column("months"), "year": pc.cast(table.column("period"), pa.int32())})


def cnes_groups() -> dict[str, Any]:
    """The ``cnes:`` block of ``curation/fields.yml``: which codes make each group a CNES field counts."""
    from .config import curation_root
    from .semantics.curation import read_yaml

    return dict((read_yaml(curation_root() / "fields.yml", missing_ok=True) or {}).get("cnes") or {})


def cnes_cube(name: str, spec: dict[str, Any]) -> dict[str, Any] | None:
    """The records cube a CNES supply field is: a December's register read by the one reader (its files adopted from
    the mirror, `adopt.adopt_copies`), the field's groups as code lists on the register's own columns, its stock counted
    (establishments and teams as distinct codes) or summed (beds, equipment). The support is December's ST register: a
    municipality with no establishment in it has no value (``no_cnes_record``), one with establishments and none of the
    field's is a true 0. A field of professionals counts PF's rows (jobs), its distinct CNS_PROF (persons) or sums its three
    weekly hours columns, for the occupations whose CBO has one of the group's prefixes."""
    if spec.get("source") != "cnes":
        return None
    g = cnes_groups()
    recipe = (g.get("families") or {}).get(spec["family"])
    if recipe is None:
        return None
    where: dict[str, Any] = {}
    group = recipe.get("group")
    if group:
        chosen = spec.get(group["select"])
        lists = group["groups"]
        if isinstance(lists, dict):                 # a group named by the field, each its own list (beds' ICU kinds)
            codes = g[lists[chosen]] if chosen in lists else None
        elif group.get("other") and chosen == "other":   # everything the named groups do not list
            codes = {"not": [c for listed in g[lists].values() for c in listed]}
        else:
            codes = g[lists][chosen]
        if codes is not None:
            where[group["column"]] = codes if isinstance(codes, dict) else (
                {"prefix": list(codes)} if group.get("prefix") else list(codes))
        elif not group.get("optional"):
            raise KeyError(f"{name}: no group {chosen!r} in {group['groups']}")
    sector = recipe.get("sector")
    if sector:
        chosen = spec.get("sector")
        if sector.get("only_measure"):
            if spec.get("measure") == sector["only_measure"]:
                where[sector["column"]] = list(sector["sus"])
        elif chosen == "sus":
            where[sector["column"]] = list(sector["sus"])
        elif chosen == "nonsus":
            where[sector["column"]] = {"not": list(sector["sus"])}
    for column, listed in (recipe.get("fixed") or {}).items():
        where[column] = list(g[listed])
    measure = recipe["measure"]
    if isinstance(measure, dict):
        measure = measure[spec[recipe["measure_by"]]]
    dataset = recipe["dataset"]
    return {"source": f"records:{dataset}/rows", "dataset": dataset, "where": where, "measure": measure,
            "support": f"records:{g.get('support', 'CNES-ST')}/rows", "month": int(g["register_month"])}


def _field_from_cnes(name: str, spec: dict[str, Any], plan: dict[str, Any], years: list[int] | None,
                     settings: Any) -> pa.Table:
    """A CNES field from its cube, in the field's columns, one row per IBGE municipality and year: the value inside the
    register's support (``ok``), else a null (``no_cnes_record``), the statuses its stored copies carried."""
    from .cubes import cube
    from .geography import municipalities

    declared = _years(spec["years"])
    wanted = [y for y in (years or declared) if y in declared]
    universe = municipalities()
    keys = sorted(universe)
    columns: dict[str, list[Any]] = {k: [] for k in ("municipality", "municipality7", "value", "status", "unit", "source", "year")}
    for year in wanted:
        table = cube(plan["source"], periods=[f"{year}-{plan['month']:02d}"], grain="month", where=plan["where"], measure=plan["measure"],
                     support=plan["support"], settings=settings)
        found = {str(r["place"]): r["value"] for r in table.select(["place", "value"]).to_pylist()}
        label = f"{plan['dataset']} {year}-{plan['month']:02d}"
        for six in keys:
            code7 = str(universe[six]["code7"])
            held = code7 in found
            columns["municipality"].append(six)
            columns["municipality7"].append(code7)
            columns["value"].append(float(found[code7]) if held else None)
            columns["status"].append("ok" if held else "no_cnes_record")
            columns["unit"].append(str(spec["unit"]))
            columns["source"].append(label)
            columns["year"].append(year)
    return pa.table({"municipality": pa.array(columns["municipality"], pa.string()),
                     "municipality7": pa.array(columns["municipality7"], pa.string()),
                     "value": pa.array(columns["value"], pa.float64()),
                     "status": pa.array(columns["status"], pa.string()),
                     "unit": pa.array(columns["unit"], pa.string()),
                     "source": pa.array(columns["source"], pa.string()),
                     "year": pa.array(columns["year"], pa.int32())})


def _sidra_source(spec: dict[str, Any]) -> str:
    chosen = _classification(spec)
    return f"IBGE agregados {spec['table']} v{spec['variable']}" + (f" c{chosen}" if chosen else "")


def _cube_report(name: str, spec: dict[str, Any], years: list[int] | None, settings: Any) -> dict[str, Any]:
    table = _field_from_cube(name, spec, years, settings)
    statuses: dict[str, int] = {}
    for state in table.column("status").to_pylist():
        statuses[state] = statuses.get(state, 0) + 1
    return {"years": len(set(table.column("year").to_pylist())), "rows": table.num_rows, "statuses": statuses}


def field_rate(name: str, *, per: float = 1000.0, years: list[int] | int | None = None, settings: Any = None) -> pa.Table:
    """A sum field over the resident population: (municipality, year, numerator, population, rate per ``per``).

    The population is the municipal total of the population account (its current version, reference date 1 August),
    summed over sex and age (`cube("modelled:population_account/population")`, all races together); a ratio of sums,
    so any group of municipalities lifts it by summing numerator and population. A municipality the account does not
    hold in a year has no rate, never a share of another's.
    """
    import pyarrow.compute as pc

    from .config import load_settings
    from .cubes import cube

    settings = settings or load_settings()
    # an observed value: a field built here says `ok`, one read from a cube carries the cube's `value` (before
    # 2026-12-06 only `ok` was kept, so every cube-backed field, gdp among them, gave no rate)
    field = load_field(name, years=years, settings=settings).filter(pc.field("status").isin(["ok", "value"]))
    wanted = sorted(set(field.column("year").to_pylist()))
    if not wanted:     # no period to ask the population for: an empty list would read every year of the account
        return pa.table({"municipality": pa.array([], pa.string()), "year": pa.array([], pa.int64()),
                         "numerator": pa.array([], pa.float64()), "population": pa.array([], pa.float64()),
                         "rate": pa.array([], pa.float64()), "per": pa.array([], pa.float64())})
    total = cube("modelled:population_account/population", place="municipality", periods=wanted,
                 where={"race": ["total"]}, settings=settings)
    from .geography import place_six

    population: dict[tuple[str | None, int], Any] = {(p, int(y)): v for p, y, v in zip(place_six(total.column("place").to_pylist()),
                                                              total.column("period").to_pylist(),
                                                              total.column("value").to_pylist(), strict=True)}
    municipality = field.column("municipality").to_pylist()
    distinct = sorted({m for m in municipality if m is not None})
    placed = dict(zip(distinct, place_six(distinct), strict=True))
    year = [int(y) for y in field.column("year").to_pylist()]
    numerator = field.column("value").to_pylist()
    denominator = [population.get((placed.get(m), y)) for m, y in zip(municipality, year, strict=True)]
    rate = [None if d is None or n is None or d <= 0 else n / d * per for n, d in zip(numerator, denominator, strict=True)]
    return pa.table({"municipality": municipality, "year": year, "numerator": numerator, "population": denominator,
                     "rate": rate, "per": [per] * len(rate)})


def _build_climate(settings: Any, years: list[int] | None) -> dict[str, Any]:
    """INMET's stations (``sources.inmet``): the station-month sums, counts and extremes placed in the municipality
    each station stands in (the field ``climate``). Observations kept to validate the BR-DWGD climate fields
    (`_build_climate_brdwgd`), not their source."""
    import pyarrow.compute as pc

    from .geography import mesh_file
    from .sources import inmet

    cache = settings.registry_dir("inmet")
    mesh = mesh_file("municipality", "maxima", settings.root)
    placed = {s["station_id"]: s for s in inmet.stations(cache, mesh) if s["municipality7"]}
    table = inmet.monthly(cache, years)
    ids = table.column("station_id").to_pylist()
    code7 = [placed[i]["municipality7"] if i in placed else None for i in ids]
    table = table.append_column("municipality7", pa.array(code7, pa.string()))
    # Where the station's position came from, how it was placed, and the
    # municipality INMET itself registers it in, so an analysis can keep only
    # positions it trusts and see where the two disagree (sources/inmet.py).
    for key in ("coordinates_from", "placed_by", "inmet_municipality7"):
        table = table.append_column(key, pa.array([placed[i][key] if i in placed else None for i in ids], pa.string()))
    table = table.append_column("municipality", six_array(table.column("municipality7")))
    unplaced = int(pc.sum(pc.is_null(table.column("municipality7"))).as_py() or 0)
    table = table.filter(pc.is_valid(table.column("municipality7")))
    written = 0
    for year in sorted(set(table.column("year").to_pylist())):
        part = table.filter(pc.equal(table.column("year"), year)).drop_columns(["year"])
        target = Path(settings.lake_dir) / "fields" / "climate" / f"year={year}"
        target.mkdir(parents=True, exist_ok=True)
        write_parquet_atomic(part, target / "part.parquet", compression="zstd")
        written += part.num_rows
    return {"climate": {"rows": written, "stations_placed": len(placed), "station_months_unplaced": unplaced}}


def _build_climate_brdwgd(settings: Any, specs: dict[str, dict[str, Any]], years: list[int] | None) -> dict[str, Any]:
    """BR-DWGD's municipal zonal statistics (``sources.brdwgd``, ADR-0178): the base ``climate_monthly`` is written, and
    each field with a ``measure`` is a view of its cube over it (``climate:<measure>``, `_field_from_climate`): a sum with
    its denominator declared in ``over`` (the mean is the ratio, formed at use), ``ok`` when all twelve months are held
    and ``partial_year`` otherwise. A municipality the release does not hold has no row, and is named in the report.
    """
    import pyarrow.compute as pc

    from .geography import municipalities
    from .sources import brdwgd

    months, release = brdwgd.municipality_months(settings.registry_dir("brdwgd"))
    expected = {row["code7"] for row in municipalities().values()}
    held = set(months.column("municipality7").unique().to_pylist())
    months = months.filter(pc.is_in(months.column("municipality7"), value_set=pa.array(sorted(expected), pa.string())))
    if years:
        months = months.filter(pc.is_in(months.column("year"), value_set=pa.array(years, pa.int32())))
    report: dict[str, Any] = {"release": f"BR-DWGD v{release['version']}, Zenodo {release['record']}, {release['published']}"
                                         + (" (kept: Zenodo could not be asked)" if release.get("offline") else ""),
                              "municipalities_without_series": sorted(expected - held)}
    if "climate_monthly" in specs:
        base = months.append_column("municipality", six_array(months.column("municipality7")))
        report["climate_monthly"] = {"rows": _write_by_year(base, "climate_monthly", settings, prune=not years),
                                     "years": f"{pc.min(months.column('year')).as_py()}-{pc.max(months.column('year')).as_py()}"}
    # the annual sums are views of their climate cube over that base (ADR-0217), not copies
    for name in (n for n, spec in specs.items() if spec.get("measure")):
        table = load_field(name, years=years, settings=settings)
        report[name] = {"rows": table.num_rows, "cube": True,
                        "ok": int(pc.sum(pc.equal(table.column("status"), "ok")).as_py() or 0),
                        "partial_year": int(pc.sum(pc.equal(table.column("status"), "partial_year")).as_py() or 0)}
    return report


def _write_by_year(table: pa.Table, name: str, settings: Any, prune: bool = False) -> int:
    """``table`` split by its ``year`` column into ``<lake>/fields/<name>/year=<year>/part.parquet`` (the column itself is
    the partition and is dropped); the rows written. With ``prune`` the years of the field that ``table`` does not hold
    are removed: a whole-period build replaces the field, it does not leave another source's years beside its own."""
    import shutil

    import pyarrow.compute as pc

    years = sorted(set(table.column("year").to_pylist()))
    for year in years:
        part = table.filter(pc.equal(table.column("year"), year)).drop_columns(["year"])
        target = Path(settings.lake_dir) / "fields" / name / f"year={int(year)}"
        target.mkdir(parents=True, exist_ok=True)
        write_parquet_atomic(part, target / "part.parquet", compression="zstd")
    if prune:
        keep = {f"year={int(y)}" for y in years}
        for stale in (Path(settings.lake_dir) / "fields" / name).glob("year=*"):
            if stale.name not in keep:
                shutil.rmtree(stale)
    return table.num_rows


class NoDataForYears(ValueError):
    """None of the years asked of a field has data (`load_field`): a refusal, so that an empty table never reads as a
    field with no value. A builder counting year by year takes it as an empty year."""


def load_field(name: str, *, years: list[int] | int | None = None, settings: Any = None) -> pa.Table:
    """One field as (municipality, year, value, status, unit), from the lake. A field declared ``level: N3`` (the PNS's) is
    published by state: its rows are (uf, uf_abbr, year, value, status, unit), with ``lower``, ``upper`` and ``cv`` where it
    declares an ``interval``, and carries no municipality; join it on ``uf``, never onto municipalities. A field declared ``grain: month`` also has a
    ``month`` (1-12) and one row per municipality and month that has records: a year is the sum of its months (``law: sum``),
    a municipality-month without records has no row (missing, never 0).

    ``years`` are integers; one the field does not hold is refused with the years it holds (an empty table must not look
    like a field with no value that year), as `load_population` does. When only some are held, the table answers those,
    with a UserWarning and the absent years in its schema metadata (``pegasus.absent_years``, JSON)."""
    if name not in declared_fields():
        raise KeyError(f"unknown field {name!r}; declared: {sorted(declared_fields())}")
    wanted = [years] if isinstance(years, numbers.Integral) else years
    if wanted is not None:
        if isinstance(wanted, (str, bytes)) or not all(isinstance(y, numbers.Integral) for y in wanted):
            raise TypeError(f"years must be integers (2019, [2018, 2019], range(2018, 2020)); got {years!r}")
        wanted = [int(y) for y in wanted]
    spec = declared_fields()[name]
    declared = _years(spec["years"]) if str(spec.get("years") or "").strip() else None
    if wanted and declared is not None and not any(y in declared for y in wanted):
        raise NoDataForYears(f"field {name!r} holds no data for {wanted}; it holds {declared}")
    if wanted and declared is not None:
        wanted = [y for y in wanted if y in declared] or wanted
    table = _load_field(name, spec, wanted, settings)
    if wanted and "year" in table.column_names:
        got = set(table.column("year").to_pylist())
        if absent := [y for y in (years if isinstance(years, list) else wanted) if y not in got]:
            held = _held_years(name, spec, settings)
            if not got:   # none of the years asked: an empty table would read as a field with no value
                raise NoDataForYears(f"field {name!r} holds no data for {absent}; it holds {held if held else 'no year'}")
            # some held: the table answers those, and the years without data are named, never silently missing
            import warnings

            warnings.warn(f"field {name!r} holds no data for {sorted(absent)} (it holds {held}); those years are absent "
                          "from the table, not zero", UserWarning, stacklevel=2)
            # and in the table itself, where a warning filter cannot drop it: a caller summing over years checks this
            import json

            meta = dict(table.schema.metadata or {})
            meta[b"pegasus.absent_years"] = json.dumps(sorted(absent)).encode()
            table = table.replace_schema_metadata(meta)
    return table


def _held_years(name: str, spec: dict[str, Any], settings: Any) -> list[int]:
    """The years `load_field` serves for ``name``, from metadata only: a SIDRA or series field is its fact store (small,
    read), a records cube the years its landed dataset holds in the lake, a CNES field and a climate field their declared
    years, a stored field the year folders it holds. Never by reading a field whole: the manual asked this of every field
    and reading the climate and intake cubes whole took a build to 68 GB of committed memory (2026-11-22)."""
    import sqlite3

    from .config import load_settings

    settings = settings or load_settings()
    declared = declared_years(spec)
    if cnes_cube(name, spec) is not None and declared:   # its rows are the declared years, one per municipality
        return declared
    if cube_of(spec) is not None:
        try:
            return sorted(set(_field_from_cube(name, spec, None, settings).column("year").to_pylist()))
        except (LookupError, FileNotFoundError, KeyError, ValueError):
            return []
    plan = intake_cube(name, spec, settings) or records_cube(name, spec)
    if plan is not None:
        family = str(plan["dataset"]).replace("-", "_").replace(".", "_") + "_%"
        con = sqlite3.connect(f"file:{Path(settings.catalog_path).as_posix()}?mode=ro", uri=True)
        try:
            years = {int(r[0]) for r in con.execute(
                "SELECT DISTINCT year FROM lake_partitions WHERE family_id LIKE ?", (family,)).fetchall() if r[0]}
        finally:
            con.close()
        return sorted(y for y in years if not declared or y in declared)
    if spec.get("source") == "brdwgd":
        return declared
    directory = Path(settings.lake_dir) / "fields" / name
    if directory.is_dir():
        found = sorted(int(p.name.split("=", 1)[1]) for p in directory.glob("year=*") if p.name.split("=", 1)[1].isdigit())
        if found:
            return found
    return declared


def _load_field(name: str, spec: dict[str, Any], wanted: list[int] | None, settings: Any) -> pa.Table:
    import pyarrow.dataset as ds

    from .config import load_settings

    settings = settings or load_settings()
    if cube_of(spec) is not None:                 # a SIDRA or series field is its cube, read from the fact store
        return _field_from_cube(name, spec, wanted, settings)
    plan = intake_cube(name, spec, settings) or records_cube(name, spec)
    if plan is not None:                          # an intake or records field is its records cube (ADR-0217)
        return _field_from_records(name, spec, plan, wanted, settings)
    plan = cnes_cube(name, spec)
    if plan is not None:                          # a CNES supply field is its records cube over December's register
        return _field_from_cnes(name, spec, plan, wanted, settings)
    if spec.get("source") == "brdwgd" and spec.get("measure"):   # an annual climate sum is its climate cube
        return _field_from_climate(name, spec, wanted, settings)
    register = rows_view(name, spec, settings)
    if register is not None:                      # a register (S2iD's events) is its landed records, renamed
        return _field_from_rows(register, wanted, settings)
    margins = margins_view(name, spec, settings)
    if margins is not None:                       # margins published as columns (INEP's) are one cube per column
        return _field_from_margins(name, spec, margins, wanted, settings)
    directory = Path(settings.lake_dir) / "fields" / name
    if not directory.exists():
        raise FileNotFoundError(f"field {name!r} is not in the lake; run `pegasus-data fields --name {name}`")
    dataset = parquet.dataset(directory, hive=True)
    expression = ds.field("year").isin(wanted) if wanted else None
    return dataset.to_table(filter=expression)


def _municipalities_in(year: int, declared: dict[Any, Any]) -> int | None:
    """The municipalities IBGE's territorial division (DTB) lists for ``year``: ``geography.yml``'s
    ``municipalities_by_year``, a year it does not publish taking the latest before it; None before 1994."""
    earlier = [int(y) for y in declared if int(y) <= year]
    return int(declared[max(earlier)]) if earlier else None


def _locality_measures(cfg: Any, path: Any, rows: list[Any], levels: tuple[str, ...], measure: bool
                       ) -> dict[int, tuple[int, int | None]]:
    """``table -> (localities, of them capitals)`` for the registry's N6 tables. With ``measure`` the missing counts are
    fetched (one small request a table, through the SIDRA client's cache) and kept in the registry."""
    import json

    from .sidra.client import SidraClient
    from .sidra.registry import Registry

    if "N6" not in levels:
        return {}
    registry = Registry(Path(path))
    try:
        held = {r[0]: (r[1], r[2]) for r in registry.db.execute(
            "SELECT tab, n, n_capitals FROM locality_count WHERE level = 'N6' AND n_capitals IS NOT NULL")}
        missing = [int(r[0]) for r in rows if "N6" in json.loads(r[5] or "[]") and int(r[0]) not in held]
        if measure and missing:
            client = SidraClient(cfg.registry_dir("sidra", "http"))
            for table in missing:
                try:
                    registry.load_locality_count(client, table, "N6")
                except Exception:      # one table IBGE will not answer for stays unmeasured; the rest are counted
                    continue
            held = {r[0]: (r[1], r[2]) for r in registry.db.execute(
                "SELECT tab, n, n_capitals FROM locality_count WHERE level = 'N6' AND n_capitals IS NOT NULL")}
        return held
    finally:
        registry.db.close()


def _table_grain(count: tuple[int, int | None] | None, in_year: int | None) -> dict[str, Any]:
    """A table's grain from its measured localities: ``municipal`` (all the municipalities of its last year), ``capitals``
    (exactly the 27 state capitals), else ``partial (n of N)``; ``unmeasured`` when IBGE's count was not obtained."""
    from .sidra.registry import _capital_codes

    if count is None:
        return {"grain": "unmeasured", "n_localities": None, "n_capitals": None, "municipalities_in_year": in_year}
    n, capitals = count
    if not in_year:      # a table that ends before the DTB's first year (1994): counted, with no total to compare it with
        return {"grain": "unmeasured (no municipality total before 1994)", "n_localities": n, "n_capitals": capitals,
                "municipalities_in_year": None}
    if n >= in_year:
        grain = "municipal"
    elif n == capitals == len(_capital_codes()):
        grain = "capitals"
    else:
        grain = f"partial ({n} of {in_year})"
    return {"grain": grain, "n_localities": n, "n_capitals": capitals, "municipalities_in_year": in_year}


def _name_missing(entry: dict[str, Any], cfg: Any) -> None:
    """For a partial table of a year whose total is today's municipality count, the municipalities of the pack its N6 list
    lacks (``missing``, from the cached ``/localidades/N6``), named in the grain when fewer than it lists: 5570 of 5571
    reads ``missing 510183``, one municipality created after IBGE's lists. For an earlier year the pack holds
    municipalities that did not exist yet, so nothing is named."""
    from .geography import municipalities
    from .sidra.client import SidraClient

    pack = set(municipalities())
    if entry["municipalities_in_year"] != len(pack):
        return
    try:
        listed = {str(x["id"])[:6] for x in SidraClient(cfg.registry_dir("sidra", "http")).localities(entry["table"], "N6").payload}
    except Exception:
        return
    missing = sorted(pack - listed)
    entry["missing"] = missing
    if len(missing) < entry["n_localities"]:
        entry["grain"] = entry["grain"][:-1] + f"; missing {', '.join(missing)})"


def _group_grain(tables: list[dict[str, Any]]) -> str:
    """The grain of the group's best table: municipal, else capitals, else the partial one with most localities."""
    grains = [t["grain"] for t in tables]
    for best in ("municipal", "capitals"):
        if best in grains:
            return best
    partial = [t for t in tables if t["grain"].startswith("partial")]
    if partial:
        return max(partial, key=lambda t: t["n_localities"])["grain"]
    return "unmeasured"


def context_candidates(years: tuple[int, int] | None = None, levels: tuple[str, ...] = ("N6",), *,
                       state_groups: bool = True, measure: bool = True,
                       root: str | Path | None = None) -> list[dict[str, Any]]:
    """What could be a context of a study of places and years and is not yet a declared field, or is one: each group with
    its tables or columns, so that a study decides on each knowing what it is (docs/plans/recon.md, gap 3).

    * one entry per IBGE SIDRA research and subject with a table published at one of ``levels`` (``N6``: the
      municipality) in ``years``: the tables (id, name, periods), and which a declared field already reads (``table:``,
      or a census series' sources);
    * one entry per intake source placed by a municipality or a state: its declared columns, and the fields that
      read it;
    * one entry per source and family of the declared fields neither lists (CNES supply, records-derived counts,
      climate): its fields.

    Every entry has a ``grain``, a measured fact. IBGE's level N6 means "municipality" but also "some municipalities"
    (PNS publishes the 27 capitals as N6), so each N6 table carries the count of localities IBGE lists for it
    (``n_localities``; ``n_capitals`` of them state capitals) and ``municipalities_in_year``, the municipalities IBGE's
    territorial division (DTB) lists for the table's last year (``geography.yml`` ``municipalities_by_year``: 5,507 in
    2000, 5,564 in 2007, 5,565 in 2010, 5,570 in 2013-2023, 5,571 in 2024-25). A table is ``municipal`` when it lists all of them, ``capitals`` when its localities are exactly the
    27 capitals of `geography.members('capital')`, else ``partial (n of N)``; a group's grain is that of its best table
    (municipal over capitals over the most localities). A research and subject none of whose tables is published at
    ``levels`` but some at the state level (N3) is listed with grain ``state`` and those tables (``state_groups=False``
    leaves them out): a covariate of 27 units, to be modelled with a state effect and never copied onto municipalities.
    An intake source placed by municipality is ``municipality`` as declared. ``measure`` fetches the missing counts of the
    N6 tables through the SIDRA client (a small request each, cached, kept in the registry); False reads what is held and
    leaves a table without a count ``unmeasured``.

    A group a declared field covers is still listed: covered is a fact about it, not a reason to stop considering it.
    Read from the SIDRA registry and the declarations only."""
    import json
    import sqlite3

    from .config import curation_root, load_settings
    from .semantics.curation import read_yaml
    from .semantics.intake_declarations import declared_sources

    cfg = load_settings(root=Path(root) if root else None)
    fields = declared_fields()
    read_tables: dict[int, list[str]] = {}
    series = (read_yaml(curation_root() / "sidra" / "series.yml", missing_ok=True) or {}).get("series") or {}
    for name, spec in fields.items():
        tables = [spec["table"]] if spec.get("table") else []
        if spec.get("series"):
            tables += [s.get("table") for s in ((series.get(spec["series"]) or {}).get("sources") or []) if s.get("table")]
        for t in tables:
            read_tables.setdefault(int(t), []).append(name)
    out: list[dict[str, Any]] = []
    path = cfg.registry_dir("sidra", "registry.sqlite")
    if Path(path).is_file():
        con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
        try:
            rows = con.execute("SELECT id, name, research_id, research, subject, levels, first_period, last_period "
                               "FROM tab ORDER BY research, subject, id").fetchall()
        finally:
            con.close()
        dtb = (read_yaml(curation_root() / "geography.yml", missing_ok=True) or {}).get("municipalities_by_year") or {}
        counts = _locality_measures(cfg, path, rows, levels, measure)
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        state_only: dict[tuple[str, str], dict[str, Any]] = {}
        for tid, name, rid, research, subject, lv, first, last in rows:
            held = set(json.loads(lv or "[]"))
            lo, hi = int(str(first or "0")[:4] or 0), int(str(last or "9999")[:4] or 9999)
            if years and (hi < years[0] or lo > years[1]):
                continue
            if held & set(levels):
                chosen, into, grain = held & set(levels), groups, "municipality"
            elif state_groups and STATE_GRAIN in held:
                chosen, into, grain = {STATE_GRAIN}, state_only, "state"
            else:
                continue
            g = into.setdefault((str(research), str(subject)), {
                "kind": "sidra", "id": f"sidra:{rid}:{subject}", "research": research, "subject": subject,
                "grain": grain, "tables": [], "fields": set()})
            entry = {"table": int(tid), "name": name, "first": lo, "last": hi,
                     "levels": sorted(chosen), "fields": read_tables.get(int(tid), [])}
            if grain == "municipality":
                entry.update(_table_grain(counts.get(int(tid)), _municipalities_in(hi, dtb)))
                if entry["grain"].startswith("partial"):
                    _name_missing(entry, cfg)
            g["tables"].append(entry)
            g["fields"] |= set(read_tables.get(int(tid), []))
        # a research and subject with a table at `levels` is a municipal group; its state-only tables are not listed apart
        groups.update({k: v for k, v in state_only.items() if k not in groups})
        for g in groups.values():
            if g["grain"] == "municipality":      # the level's name, until the tables' localities are counted
                g["grain"] = _group_grain(g["tables"])
            g["fields"] = sorted(g["fields"])
            g["covered_tables"] = sum(1 for t in g["tables"] if t["fields"])
            out.append(g)
    for name, src in sorted(declared_sources().items()):
        place = src.get("place") or {}
        if place.get("type") not in ("municipality", "municipality_name") and place.get("states") is None:
            continue
        reading = sorted(f for f, spec in fields.items() if spec.get("source") == "intake" and spec.get("intake") == name)
        out.append({"kind": "intake", "id": f"intake:{name}", "research": str(src.get("citation") or src.get("what") or name)[:200],
                    "subject": name, "grain": "state" if place.get("type") not in ("municipality", "municipality_name") else "municipal",
                    "columns": sorted(str(c).upper() for c in (src.get("columns") or {})),
                    "fields": reading})
    # the declared fields neither a SIDRA group nor an intake source lists (CNES supply, records fields, climate): one
    # entry per source and family, so a study decides them too. They had never been offered, and no paper had decided
    # MRI or CT scanners, neurosurgeons or neurology accreditations (the reviewer, t05, 2026-11-23)
    listed = {f for g in out for f in g.get("fields") or []}
    families: dict[tuple[str, str], dict[str, Any]] = {}
    for name, spec in sorted(fields.items()):
        if name in listed:
            continue
        source = str(spec.get("source") or ("sidra" if spec.get("table") or spec.get("series") else "declared"))
        family = str(spec.get("family") or spec.get("dataset") or name)
        g = families.setdefault((source, family), {
            "kind": "field", "id": f"field:{source}:{family}", "research": f"pegasus_data declared fields ({source})",
            "subject": family, "grain": "state" if str(spec.get("level") or "").upper() == STATE_GRAIN else "municipal",
            "columns": [], "fields": []})
        g["columns"].append(name)
        g["fields"].append(name)
    out += list(families.values())
    return out
