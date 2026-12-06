"""Intake of the sources that are not on the DATASUS FTP: one mechanism, declared (ADR-0162).

A source is an entry of ``curation/intake.yml``: where it lives (the DEMAS open-data API, files of the Portal de Dados
Abertos, or a TabNet base read one table at a time: SIOPS), the columns with their roles and code lists as the source's own dictionary gives them, the keys a context is served
by (a place and a period) and its measures, which are sums and counts and never means. This module reads a declaration and
does everything else, so a source adds no code:

* **Records first.** `build_source` lands the source's *records* in the lake as Parquet, every column kept: the raw value
  under the source's name (upper-cased, as the FTP datasets) and, where the declaration types the column (date, number,
  integer, year), the typed value under that name and the raw one beside it as ``<NAME>__RAW``. The conversion is streamed
  by DuckDB (``read_csv(..., all_varchar=true)`` into zstd Parquet; a zip member is extracted to a temporary file, never
  held in memory) and the file is deleted after it. A **fixed-width** source (``format: fixed``: the Census 2010 sample's record
  files) is read one line per row and each column cut at its declared ``positions``, every one compared at each landing with the
  documentation's layout (`_fixed_relation`); a digit string with an implied decimal point (``implied_decimals``) is typed with
  the point put in and keeps its digits in ``__RAW``. The dataset is registered in the catalog as a family with one
  publication per file and year (a file filed by month, a ``months:`` pattern, is the publication of its month), the
  ontology folds in its system and series, and the curation loader folds in its column
  documentation (``semantics.curation``), so ``query("FA-HUM")`` and ``info()`` serve it like any FTP dataset. Where a source
  is itself an aggregate (a DEMAS endpoint that serves counts) the aggregate is the record.
* **Fields second.** The context fields (``fields:`` of the declaration) are sums and counts by place and period *read
  from the lake records* by `fields.load_field` as a records cube (ADR-0217; nothing is copied to ``<lake>/fields``), so
  ``contexts: auto`` finds them. A place that is not an IBGE municipality of the universe is *unallocated* (kept in the
  records, left out of the field, counted); a row without a date is year 0 (*undated*); an absent (place, period) is absent,
  not zero.
* **API** (`api_rows`, `read_slice`): paged by the declared style, every byte through `transport` (one request per interval
  per host, a browser User-Agent, backoff on transient failures, `SourceAbsent` at once on any other 4xx); a page whose list is
  present and empty is the end, an answer without the declared list raises. A filtered read is cached under
  ``<root>/registries/<source>`` (never an empty one, unless the declaration says ``cache_empty``); a source with
  ``snapshot: true`` (a current-stock endpoint) also lands every fresh read in the lake with its read date, so a history
  accrues from the first read.

**The landing contract** (ADR-0172): a unit (a file, an API piece, a snapshot) is *replaced*, never added to. It is converted
into a staging folder, counted against the file's own lines, and only then swapped into the lake in place of every part it
had in every schema family of its (system, series); the catalog rows follow in one transaction. A failure at any step leaves
the previous records and their catalog rows as they were; a unit's sidecar (`units/<key>.json`) is removed before the swap and
written after the registration, so a missing sidecar means "land again". An API piece that ended short of its size is
*incomplete* (the endpoint may grow) and is read again, unless the source is declared ``static: true``.
"""

from __future__ import annotations

import functools
import hashlib
import itertools
import json
import re
import shutil
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote, urljoin, urlsplit

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .catalog.store import CatalogStore, utcnow
from .decode.archives import ArchiveFile
from .decode.spreadsheet import read_table
from .duckdb_session import connect as duck_connect
from .normalize.time import month_of, year_of
from .normalize.types import number_sql
from .persist.kept import write_json_atomic, write_parquet_atomic
from .persist.lake import OF, SLICE, Lake, unit_parts
from .persist.staging import move_in
from .semantics.intake_declarations import (
    declared_sources,
)
from .textenc import fold
from .transport import SourceAbsent, download, get_json

__all__ = ["api_rows", "build_source", "check_source", "declared_sources", "land_snapshot", "read_slice", "register_periods", "rows_of", "url"]

#: Pages of an API read landed together as one unit.
PIECE_PAGES = 50
#: Columns above which a landing writes smaller row groups (see `_land`).
WIDE = 100
#: The origins that are read as units, one landing each (a file, a TabNet table), as against an API read by pieces.
UNIT_KINDS = ("files", "tabnet")
def _cache(source: str, root: str | Path | None, *parts: str) -> Path:
    from .config import load_settings

    path = load_settings(root=root).registry_dir(source)
    for part in parts:
        path = path / part
    return path


def _digest(*objects: Any) -> str:
    return hashlib.sha1(json.dumps(objects, sort_keys=True, default=str, ensure_ascii=False).encode("utf8")).hexdigest()[:12]


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")


# --- the API ---------------------------------------------------------------------------------------------------------

def rows_of(answer: Any, key: str, where: str = "") -> list[dict]:
    """The list an answer carries under ``key``. A list that is present and empty is an empty page (the end of a read); an
    answer without the key (an error object, a renamed key, a maintenance page) is not an empty page and raises, naming the
    keys it has: a read must never end silently on an answer it did not understand."""
    if not isinstance(answer, dict) or key not in answer:
        seen = sorted(answer)[:20] if isinstance(answer, dict) else type(answer).__name__
        raise ValueError(f"{where or 'the answer'} has no {key!r} (the declared list of rows); it has: {seen}")
    return answer[key] or []


def _origin(spec: dict[str, Any], which: str = "origin") -> dict[str, Any]:
    origin = spec.get(which) or {}
    if origin.get("base") is None and origin.get("kind") == "api":
        from .config import DEMAS_BASE_URL

        origin = {**origin, "base": DEMAS_BASE_URL}
    return origin


def _paging(origin: dict[str, Any]) -> dict[str, Any]:
    return {"style": "offset", "limit_param": "limit", "offset_param": "offset", "size": 1000, "rows": "parametros", **(origin.get("paging") or {})}


def _pages(origin: dict[str, Any], path: str, params: dict[str, Any], start: int = 0) -> Iterator[list[dict]]:
    """The pages of one request. ``offset`` style (DEMAS): ``limit`` and a row ``offset`` until an empty page, because a short
    page is not the end where the limit is applied before de-duplication; ``page`` style (Compras.gov.br): page numbers up to
    the ``totalPaginas`` the answer states. An answer without the declared list (or, in ``page`` style, without the page
    count) raises (`rows_of`): only a list that is present and empty ends an offset read."""
    paging = _paging(origin)
    url = origin["base"].rstrip("/") + path
    if paging["style"] == "offset":
        offset = start
        while True:
            answer = get_json(url, {**params, paging["limit_param"]: paging["size"], paging["offset_param"]: offset})
            page = rows_of(answer, paging["rows"], url)
            if not page:
                return
            yield page
            offset += paging["size"]
    else:
        if not paging.get("pages_key"):
            raise KeyError(f"{url}: a `page` style origin must declare `pages_key`, the answer's count of pages")
        number = start // paging["size"] + 1
        while True:
            answer = get_json(url, {**params, paging["page_param"]: number, paging["size_param"]: paging["size"]})
            yield rows_of(answer, paging["rows"], url)
            if paging["pages_key"] not in answer:
                raise ValueError(f"{url}: the answer has no {paging['pages_key']!r} (the declared page count); it has: {sorted(answer)[:20]}")
            if number >= int(answer[paging["pages_key"]] or 0):
                return
            number += 1


def url(source: str, path: str | None = None) -> str:
    """The URL of a declared API source's endpoint (or of ``path`` under its base)."""
    origin = _origin(declared_sources()[source])
    return origin["base"].rstrip("/") + (path or origin["endpoint"])


def api_rows(source: str, path: str | None = None, params: dict[str, Any] | None = None, *, spec: dict[str, Any] | None = None) -> list[dict]:
    """Every row of one request of a declared API source (``path`` defaults to the declaration's ``endpoint``)."""
    spec = spec or declared_sources()[source]
    origin = _origin(spec)
    rows: list[dict] = []
    for page in _pages(origin, path or origin["endpoint"], params or {}):
        rows += page
    return rows


def _partition_values(level: dict[str, Any], params: dict[str, Any]) -> list[str]:
    """The values a partition parameter takes: IBGE's state codes (`uf_code`) or municipality codes (`municipality`, those of
    the state `within` names), from the geography pack."""
    from .geography import municipalities

    universe = municipalities()
    if level["values"] == "uf_code":
        return sorted({row["uf_code"] for row in universe.values()})
    if level["values"] == "uf_sigla":
        return sorted({row["uf_sigla"] for row in universe.values()})
    inside = str(params.get(cast(str, level.get("within")), ""))
    return sorted(code for code in universe if code.startswith(inside))


def _complete(origin: dict[str, Any], path: str, params: dict[str, Any], partition: list[dict[str, Any]], unstable: list[str]) -> list[dict]:
    """Every row a filter matches, by partition rather than by offset where the table is not stable under paging.

    BNAFAR's stock table is read without an ORDER BY while it changes: the same request returns different rows, and
    consecutive 1,000-row pages overlapped by a third (TOXO programme, 2026-10-10: 3,862 rows paged, 2,572 and 2,807 distinct
    in two reads; split by state, 3,862 distinct and identical on a second read). A short first page is the whole answer
    (`short_page_is_end`, checked on every state of that read); a full one is split by the next partition parameter, and a
    slice still full after the last (or with none declared) is paged by offset and named in ``unstable`` so the table says it
    may be incomplete.
    """
    paging = _paging(origin)
    url = origin["base"].rstrip("/") + path
    first = rows_of(get_json(url, {**params, paging["limit_param"]: paging["size"], paging["offset_param"]: 0}), paging["rows"], url)
    if len(first) < paging["size"] and paging.get("short_page_is_end"):
        return first
    partition = [level for level in partition if level["param"] not in params]       # a filter already given is not split again
    if partition:
        level, rest = partition[0], partition[1:]
        rows: list[dict] = []
        for value in _partition_values(level, params):
            rows += _complete(origin, path, {**params, level["param"]: value}, rest, unstable)
        return rows
    unstable.append(json.dumps(params, sort_keys=True))
    return [r for page in _pages(origin, path, params) for r in page]


def _schema(spec: dict[str, Any]) -> pa.Schema:
    return pa.schema([(c, pa.float64() if (d or {}).get("type") == "number" else pa.string()) for c, d in spec["columns"].items()])


def _get(row: dict[str, Any], column: str) -> Any:
    """A row's value of a column; the API names its keys in lower case, so the lower-case key answers where the declared name
    (upper) is absent."""
    return row[column] if column in row else row.get(column.lower())


def _as_table(rows: list[dict], schema: pa.Schema, required: list[str] | tuple[str, ...] = ()) -> pa.Table:
    """Rows as a table of the declared schema. A declared column that is not optional and that no row carries raises: an API
    that renames or re-cases a column must not turn into a table of nulls (the bulk path's `_records_sql` raises too)."""
    absent = [c for c in required if rows and not any(c in r or c.lower() in r for r in rows)]
    if absent:
        raise KeyError(f"declared columns in no row of the answer: {absent}; the rows carry: {sorted({k for r in rows[:50] for k in r})[:30]}")
    clean = [{c: (None if _get(r, c) is None else (_get(r, c) if schema.field(c).type == pa.float64() else str(_get(r, c)))) for c in schema.names}
             for r in rows]
    return pa.Table.from_pylist(clean, schema=schema)


def _text(value: Any) -> str | None:
    """A JSON value as the text it lands as: an object or a list as JSON (the ficha's ``Polaridade`` {codigo, descricao}),
    never Python's repr of it; a scalar as its string."""
    if value is None:
        return None
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _as_strings(rows: list[dict], columns: list[str] | None = None) -> pa.Table:
    """Rows as an all-string table over ``columns`` (default: every key seen, in order of appearance)."""
    names = columns or list(dict.fromkeys(k for r in rows for k in r))
    return pa.table({c: pa.array([_text(_get(r, c)) for r in rows], pa.string()) for c in names})


def _detailed(origin: dict[str, Any], rows: list[dict]) -> list[dict]:
    """The listed rows completed by their detail answers (``origin.detail`` {endpoint: a path with ``{key}``, key: the row's
    column that fills it, workers}): a list endpoint names the items and a detail endpoint answers each one whole (the
    Ministry's indicator registry: ``/indicador`` lists 969 indicators, ``/indicador/{codigo}`` is each one's ficha). The
    detail's keys are added to the row's; ``DETAIL_STATUS`` is 200, or the status of an item listed and not served (a 404
    is the registry's own gap, kept and counted, never dropped)."""
    from concurrent.futures import ThreadPoolExecutor

    detail = origin["detail"]
    base = origin["base"].rstrip("/")

    def one(row: dict) -> dict:
        path = detail["endpoint"].format(**{detail["key"]: _get(row, detail["key"])})
        try:
            answer = get_json(base + path)
        except SourceAbsent as exc:
            return {**row, "DETAIL_STATUS": exc.status}
        if not isinstance(answer, dict):
            raise ValueError(f"{base}{path}: the detail answer is not one object: {type(answer).__name__}")
        return {**row, **answer, "DETAIL_STATUS": 200}

    with ThreadPoolExecutor(int(detail.get("workers") or 8)) as pool:
        return list(pool.map(one, rows))


def read_slice(source: str, filters: dict[str, Any], *, root: str | Path | None = None, name: str | None = None, refresh: bool = False) -> pa.Table:
    """The rows of a declared API source that match ``filters`` (the endpoint's own parameters), the declared columns only,
    kept in ``registries/<source>/<name>`` (``name`` defaults to ``slices/<hash of the filters>.parquet``). A source with a
    filter is never paged whole; a past period does not change, the current one does (``refresh``). A source that declares
    a ``partition`` is read by it (see `_complete`); the table's schema metadata ``intake_unstable`` lists the filters that
    could not be and were paged. An empty answer is returned and not kept, unless the declaration says ``cache_empty: true``
    (an empty answer may be a transient one; a kept one is final). With ``snapshot: true`` every fresh read is also landed
    in the lake, dated by its read day."""
    spec = declared_sources()[source]
    label = name or f"slices/{_digest(filters)}.parquet"
    target = _cache(source, root, *label.split("/"))
    if target.is_file() and not refresh:
        return pq.read_table(target)
    origin = _origin(spec)
    unstable: list[str] = []
    if origin.get("partition"):
        rows = _complete(origin, origin["endpoint"], filters, origin["partition"], unstable)
    else:
        rows = api_rows(source, params=filters, spec=spec)
    required = [c for c, d in spec["columns"].items() if not (d or {}).get("optional")]
    table = _as_table(rows, _schema(spec), required)
    if unstable:
        table = table.replace_schema_metadata({"intake_unstable": json.dumps(unstable)})
    if table.num_rows or spec.get("cache_empty"):
        target.parent.mkdir(parents=True, exist_ok=True)
        write_parquet_atomic(table, target)
    if spec.get("snapshot") and table.num_rows:
        land_snapshot(source, table, label, datetime.now(UTC).date().isoformat(), root)
    return table


# --- the lake ----------------------------------------------------------------------------------------------------------

def _settings(root: str | Path | None = None) -> Any:
    from .config import load_settings

    return load_settings(root=Path(root)) if root else load_settings()


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _slot_share_gb() -> float:
    """The most one landing's connection is given: a decode slot's share of the machine (`decode.admission`: total RAM
    over the slots), not a fixed 2 GB: SRAG's ~190 columns of text ran out of memory re-landing a year under 2 GB (the
    parquet writer's buffers do not spill, 2026-10-24)."""
    from .decode.admission import slot_count, total_memory

    return float(max(2, total_memory() // slot_count() // 2**30))


#: A landing's memory by what it reads, where that is known before it starts (ADR-0247). Measured 2026-11-28 on SNGPC:
#: a month of 5.9 million records by 24 columns (141 million cells) filled a 7 GB connection; six compounded months of
#: about 9 million cells each peaked 2.9 GB together. The grant only chooses how many land at once: a landing that runs
#: out under it is run again alone with the whole share (`_granted`), so a low figure costs time and nothing else.
GRANT_BASE_GB = 1.0
GRANT_BYTES_PER_CELL = 45
GRANT_PER_FILE_BYTE = 8


def _grant_gb(*, cells: int | None = None, file_bytes: int | None = None) -> float:
    """The memory a landing is granted: by its records' cells (a unit derived again from the lake) or its file's bytes
    (a unit read from the source), between `GRANT_BASE_GB` and the slot's share; the whole share when neither is known."""
    share = _slot_share_gb()
    if cells is not None:
        return min(share, GRANT_BASE_GB + cells * GRANT_BYTES_PER_CELL / 2**30)
    if file_bytes is not None:
        return min(share, GRANT_BASE_GB + file_bytes * GRANT_PER_FILE_BYTE / 2**30)
    return share


@functools.lru_cache(maxsize=1)
def _budget() -> Any:
    from .concurrency import MemoryBudget

    return MemoryBudget(_slot_share_gb())


def _granted(grant: float, land: Callable[[float], dict[str, Any]]) -> dict[str, Any]:
    """Run ``land(memory_gb)`` holding its grant of the process's memory budget; where it runs out of memory under a
    grant smaller than the slot's share, run it again holding the whole share (alone, when the budget is one share)."""
    import duckdb

    share = _slot_share_gb()
    with _budget().hold(grant) as held:
        try:
            return land(held)
        except (duckdb.OutOfMemoryException, MemoryError):
            if held >= share:
                raise
    with _budget().hold(share) as held:
        return {**land(held), "granted_again_gb": held}


def _duck(settings: Any, spec: dict[str, Any], memory_gb: float | None = None) -> Any:
    """A DuckDB connection bounded in memory (``memory_gb``: the landing's grant, `_grant_gb`; the slot's share where none
    is given), with the IBGE universe (and, for a source that gives a municipality's name and its state, the names that
    resolve to one code) registered."""
    from .geography import municipalities

    con = duck_connect(memory_gb=memory_gb or _slot_share_gb(), threads=4, ordered=False, settings=settings)
    from .geography import placing_rule, six_of

    # the one placing rule's facts (`geography.placing_rule`), as tables: the universe, a state of one municipality
    # (the Distrito Federal: Brasília, whatever the source calls the place: SISAGUA codes its administrative regions
    # 530000-530015), and the declared legacy codes (Rio de Janeiro's 3345xxx)
    universe = municipalities()
    rule = placing_rule()
    con.register("universe", pa.table({"code": pa.array(sorted(universe), pa.string())}))
    sole = {uf: six_of(code7) for uf, code7 in rule["sole"].items()}
    con.register("sole", pa.table({"uf": pa.array(list(sole), pa.string()), "code": pa.array(list(sole.values()), pa.string()),
                                   "sigla": pa.array([fold(universe[c]["uf_sigla"]) for c in sole.values()], pa.string())}))
    con.register("legacy", pa.table({"prefix": pa.array([p for p, _ in rule["legacy"]], pa.string()),
                                     "code": pa.array([six_of(c) if c else None for _, c in rule["legacy"]], pa.string())}))
    place = spec.get("place") or {}
    if place.get("type") == "municipality_name":
        # IBGE's current names, the names its yearly division wrote, then the source's own spellings and the width it
        # cuts a name at (`geography.municipality_name_keys`; ADR-0244)
        from .geography import municipality_name_keys

        found = municipality_name_keys(aliases=place.get("aliases"), truncated=place.get("truncated"))
        con.register("names", pa.table({"key": pa.array([f"{u}|{n}" for (u, n) in found], pa.string()),
                                        "code": pa.array(list(found.values()), pa.string())}))
        con.create_function("fold", fold, ["VARCHAR"], "VARCHAR", null_handling="special")  # type: ignore[call-overload]  # duckdb stub types null_handling as an enum; the string is accepted
    return con


def _typed(expr: str, decl: dict[str, Any]) -> str | None:
    """The SQL of a column's typed value from its raw (VARCHAR, NULL when empty) expression. ``zero_tokens``: the signs a
    table writes for zero (IBGE's pareamento files "." in every zero cell and no "0" anywhere), read as 0 by a number or an
    integer, the sign kept in ``__RAW``."""
    kind = decl.get("type")
    if decl.get("zero_tokens") and kind in ("number", "integer"):
        signs = ", ".join("'" + str(t).replace("'", "''") + "'" for t in decl["zero_tokens"])
        expr = f"(CASE WHEN {expr} IN ({signs}) THEN '0' ELSE {expr} END)"
    if kind == "date":
        value = f"substr({expr}, 1, {int(decl['take'])})" if decl.get("take") else expr
        formats = decl.get("formats") or [decl.get("format", "%Y-%m-%d")]
        # several declared formats (a column filed as 2023/01/17 in one table and 17/01/2023 in another): the first that reads
        tried = ", ".join(f"try_strptime({value}, '{f}')" for f in formats)
        return f"CAST(coalesce({tried}) AS DATE)" if len(formats) > 1 else f"CAST(try_strptime({value}, '{formats[0]}') AS DATE)"
    if kind == "number":
        if decl.get("implied_decimals"):
            # a fixed-width number whose decimal point is not written (the census's weight: 16 digits, 13 after the point):
            # the digits as filed, the point put where the layout says; `__RAW` keeps the digits
            d = int(decl["implied_decimals"])
            return f"try_cast(left({expr}, length({expr}) - {d}) || '.' || right({expr}, {d}) AS DOUBLE)"
        return number_sql(expr, decimal=str(decl.get("decimal") or "."))
    if kind in ("integer", "year"):
        return f"CAST(try_cast({expr} AS DOUBLE) AS BIGINT)"
    if kind == "int_code":
        # a code the source files as a float's text ('5.0', '5.', or '6.0000000000' from a decimal(38,10) column): the integer's digits.
        # The value as filed stays in `<NAME>__RAW`; a code with any other decimal part (or any text) is left as it is
        return f"regexp_replace({expr}, '^([0-9]+)\\.0*$', '\\1')"
    if kind == "result":
        # a measurement as filed: a number only where it is one unambiguously (digits, a decimal comma); "1.544,00" and
        # the like (a dot of no fixed meaning) stay unparsed, never guessed; the flag says what the text is (`_flag`)
        return number_sql(expr, decimal=",", strict=True)
    return None


def _flag(expr: str, decl: dict[str, Any]) -> str:
    """A result's kind: ``numeric``, a declared token's meaning (``tokens: {MENOR_LD: below_ld, PRESENTE: present}``),
    ``censored`` for a leading "<", ``empty``, else ``unparsed``."""
    tokens = decl.get("tokens") or {}
    whens = "".join(f"WHEN upper({expr}) = '{str(k).upper()}' THEN '{v}' " for k, v in tokens.items())
    return (f"CASE WHEN {expr} IS NULL THEN 'empty' WHEN regexp_matches({expr}, '^-?[0-9]+(,[0-9]+)?$') THEN 'numeric' "
            f"{whens}WHEN starts_with({expr}, '<') THEN 'censored' ELSE 'unparsed' END")


def _records_sql(spec: dict[str, Any], columns: list[str], unit: dict[str, Any], source_path: str, read_on: str) -> str:
    """The SELECT that turns a relation ``raw`` (all VARCHAR, the source's own column names) into the lake's records."""
    declared = {c.upper(): (d or {}) for c, d in (spec.get("columns") or {}).items()}
    # `column_patterns` {regex: declaration}: the declaration of every undeclared column whose name matches, for a source whose
    # files each name their own measures (the RIPSA indicator files: "Numerador - Obitos p/neoplasias", "Denominador - ...")
    patterns = [(re.compile(rx, re.I), d or {}) for rx, d in (spec.get("column_patterns") or {}).items()]
    # a header is read under its canonical name: the declared name, or any of its ``aliases`` (another header generation
    # of the same column: "Código IBGE" for CO_MUNICIPIO_IBGE), compared without case, accents or punctuation
    alias = {}
    for name, d in declared.items():
        for spelling in [name, *(d.get("aliases") or [])]:
            alias[re.sub(r"[^A-Z0-9]", "", fold(spelling))] = name
    actual: dict[str, str] = {}
    for c in columns:
        clean = c.strip().lstrip("\ufeff")
        canonical = alias.get(re.sub(r"[^A-Z0-9]", "", fold(clean)), clean.upper())
        if canonical in actual:
            raise KeyError(f"{unit['key']}: two headers read as {canonical}: {actual[canonical]!r} and {c!r}")
        actual[canonical] = c
    missing = [c for c, d in declared.items() if c not in actual and not d.get("optional")]
    if missing:
        raise KeyError(f"{unit['key']}: declared columns absent from the file: {missing}")
    raw = {u: f"NULLIF(trim(raw.{_ident(c)}), '')" for u, c in actual.items()}
    out: list[str] = []
    for upper, expr in raw.items():
        decl = declared.get(upper) or next((d for rx, d in patterns if rx.search(upper)), {})
        typed = _typed(expr, decl)
        if typed:
            out.append(f"{typed} AS {_ident(upper)}")
            out.append(f"{expr} AS {_ident(upper + '__RAW')}")
            if decl.get("type") == "result":
                out.append(f"{_flag(expr, decl)} AS {_ident(upper + '__FLAG')}")
        else:
            out.append(f"{expr} AS {_ident(upper)}")
    place, period = spec.get("place") or {}, spec.get("period") or {"type": "file"}
    # an optional place or period column a file does not have (the indicator files of states have no municipality; the RIPSA
    # files date by a year): its records are unplaced or undated, counted, and the column is null in every row
    for decl in (place, period):
        for key in ("column", "year", "month", "uf"):
            name = str(decl.get(key) or "").upper()
            if name and name not in raw and declared.get(name, {}).get("optional"):
                raw[name] = NULL_TEXT
                out.append(f"{NULL_TEXT} AS {_ident(name)}")
    # the unit's `across` values as columns (`origin.axis_columns` {axis: COLUMN}): a file per item whose rows do not name the
    # item (the indicator files carry no indicator code)
    for axis, column in ((spec.get("origin") or {}).get("axis_columns") or {}).items():
        if str(column).upper() in raw:          # derived again from held records, which carry it already
            continue
        value = str((unit.get("axes") or {}).get(axis) or "").replace("'", "''")
        out.append(f"'{value}' AS {_ident(str(column).upper())}")
    joins = ""
    if place.get("type") == "municipality":
        text = f"regexp_replace({raw[place['column'].upper()]}, '\\.0+$', '')"
        out.append(f"CASE WHEN regexp_matches({text}, '^[0-9]{{6,7}}$') AND substr({text}, 1, 6) IN (SELECT code FROM universe) "
                   f"THEN substr({text}, 1, 6) WHEN regexp_matches({text}, '^[0-9]{{6,7}}$') "
                   f"THEN coalesce((SELECT code FROM sole WHERE sole.uf = substr({text}, 1, 2)), "
                   f"(SELECT code FROM legacy WHERE starts_with({text}, legacy.prefix) LIMIT 1)) END AS _MUNICIPALITY")
    elif place.get("type") == "municipality_name":
        joins = f" LEFT JOIN names ON names.key = fold({raw[place['uf'].upper()]}) || '|' || fold({raw[place['column'].upper()]})"
        out.append(f"coalesce(names.code, (SELECT code FROM sole WHERE sole.sigla = fold({raw[place['uf'].upper()]}))) "
                   "AS _MUNICIPALITY")
    elif place:
        out.append(f"{raw[place['column'].upper()]} AS {_ident('_' + (place.get('as') or place['column']).upper())}")
    kind = period.get("type", "file")
    if kind == "date":
        column = period["column"].upper()
        date = _typed(raw[column], declared[column]) if raw[column] != NULL_TEXT else "CAST(NULL AS DATE)"
        year, month = f"year({date})", f"month({date})"
    elif kind == "parts":
        y = f"regexp_replace({raw[period['year'].upper()]}, '\\.0+$', '')"
        year = f"CASE WHEN regexp_matches({y}, '^[0-9]{{4}}$') THEN CAST({y} AS INTEGER) END"
        m = f"regexp_replace({raw[period['month'].upper()]}, '\\.0+$', '')" if period.get("month") else "NULL"
        # "01"-"09" as filed by SISAGUA and SNGPC are months; read without the zero they landed as no month (PERIOD_DERIVATION)
        month = f"CASE WHEN regexp_matches({m}, '^(0?[1-9]|1[0-2])$') THEN CAST({m} AS INTEGER) END"
    elif kind == "month":
        ym = raw[period["column"].upper()]
        year = f"CASE WHEN regexp_matches({ym}, '^[0-9]{{6}}$') THEN CAST(substr({ym}, 1, 4) AS INTEGER) END"
        month = f"CASE WHEN regexp_matches({ym}, '^[0-9]{{6}}$') THEN CAST(substr({ym}, 5, 2) AS INTEGER) END"
    elif kind == "year":
        y = f"regexp_replace({raw[period['column'].upper()]}, '\\.0+$', '')"
        year, month = f"CASE WHEN regexp_matches({y}, '^[0-9]{{4}}$') THEN CAST({y} AS INTEGER) END", "NULL"
    else:                                            # the file's own year, and its month when the file is a month's
        year, month = (str(int(unit["year"])) if unit.get("year") else "NULL"), "NULL"
        if period.get("grain") == "month" and unit.get("month"):
            # a monthly publication whose rows carry no date (SENATRAN's fleet by municipality): the month is the file's,
            # read from its name where it is listed (`_listed_units`), never from the sheet's tab (December 2015's is "JUL_2015")
            month = str(month_of(unit["month"]))
    out.append(f"CAST({month} AS INTEGER) AS _MONTH")
    out.append(f"'{source_path}' AS _SOURCE_PATH")
    out.append(f"'{read_on}' AS _READ_ON")
    # a record with no year is kept in the partition `persist.lake.UNKNOWN_YEAR`, which every read gives back as a null
    # year: the 0 is the folder's name, never a value of the column
    out.append(f"CAST(COALESCE({year}, 0) AS INTEGER) AS year")
    return "SELECT " + ", ".join(out) + f" FROM raw{joins}"


#: The raw expression of a declared optional column a file does not have.
NULL_TEXT = "CAST(NULL AS VARCHAR)"


class _LostRecords(ValueError):
    """The records a landing wrote are fewer (or more) than the source's own lines: nothing was swapped in."""


def _land(settings: Any, source: str, spec: dict[str, Any], unit: dict[str, Any], con: Any, relation: str, read_on: str, *,
          sidecar: Path | None = None, expect_rows: int | None = None) -> dict[str, Any]:
    """Convert one relation of the source's rows to lake records (partitioned by record year) and *replace the unit* with them
    (ADR-0172): converted into a staging folder, counted (against ``expect_rows``, the independent figure, when given), and only
    then swapped in for the unit's parts in every family of the dataset and registered in the catalog. A failure before the
    swap leaves the lake and the catalog as they were. ``relation`` is a DuckDB table function or view of the rows; ``sidecar``
    is the unit's cache note, removed just before the swap. Returns the unit's statistics."""
    con.execute(f"CREATE OR REPLACE VIEW raw0 AS SELECT * FROM {relation}")
    columns = [r[0] for r in con.execute("DESCRIBE raw0").fetchall()]
    # A header ending in a separator makes the parser name an empty column "columnN": dropped when it holds nothing.
    columns = [c for c in columns if not (re.fullmatch(r"column\d+", c) and con.execute(f"SELECT count({_ident(c)}) FROM raw0").fetchone()[0] == 0)]
    con.execute("CREATE OR REPLACE VIEW raw AS SELECT " + ", ".join(f"CAST({_ident(c)} AS VARCHAR) AS {_ident(c)}" for c in columns) + " FROM raw0")
    sql = _records_sql(spec, columns, unit, unit["path"], read_on)
    described = [(r[0], r[1]) for r in con.execute(f"DESCRIBE {sql}").fetchall() if r[0] != "year"]
    signature = hashlib.sha256(json.dumps(described).encode()).hexdigest()[:16]
    system, series = str(spec["system"]).upper(), str(spec["series"]).upper()
    family = f"{system}_{series}_{signature[:10]}"
    lake = Lake(settings.lake_dir)
    target = lake.family_dir(system, family, signature) / f"uf={_place(unit, spec)}"
    key = _safe(unit["key"])
    # staged beside the working files, never inside a family: readers glob every parquet under a family folder
    staging = Path(settings.work_dir) / "intake" / f"{family}-{key}"
    shutil.rmtree(staging, ignore_errors=True)
    staging.parent.mkdir(parents=True, exist_ok=True)
    # A row group is built in memory by each thread: INEP's school table (408 columns) ran the 2 GB limit out at 20,000 rows a
    # group on four threads. A table wider than a hundred columns writes groups of about three million cells, on two threads.
    wide = len(described) > WIDE
    group = max(2048, 3_000_000 // len(described)) if wide else 262144
    if wide:
        con.execute("SET threads=2")
    # Rows written in place and month order: like rows sit together, so zstd stores them about 30% smaller (SI-PNI's June
    # 2020: 489 MB unsorted, 344 MB sorted, nothing removed or changed), and a query for one municipality skips the row
    # groups whose statistics exclude it. The order is the lake's own derived keys, which every placed or dated source has.
    names = {n for n, _ in described}
    # the value as filed is kept where a render of the typed value does not give it back (`raw_text`): 12% of the lake
    # had been typed values written back as text
    from .raw_text import choose, compacted_sql

    typed = {n: t for n, t in described if f"{n}__RAW" in names and not n.startswith("_")}
    declared = {c.upper(): (d or {}) for c, d in (spec.get("columns") or {}).items()}
    formats = {n: [f for f in (declared.get(n, {}).get("formats") or [declared.get(n, {}).get("format")]) if f]
               for n in typed if declared.get(n, {}).get("type") == "date" and not declared.get(n, {}).get("take")}
    renders = choose(con, f"({sql})", typed, _ident, formats) if typed else {}
    if renders:
        swaps = ", ".join(f"{compacted_sql(n, r, typed[n], _ident)} AS {_ident(n + '__RAW')}" for n, r in renders.items())
        sql = f"SELECT * REPLACE ({swaps}) FROM ({sql})"
    metadata = json.dumps({n: {"render": r, "type": typed[n]} for n, r in renders.items()}, sort_keys=True)
    order = [k for k in ("_MUNICIPALITY", "_MONTH") if k in names]
    if order:
        sql = f"SELECT * FROM ({sql}) ORDER BY {', '.join(order)}"
    try:
        from .persist.kept import ENCODING, ZSTD_LEVEL

        kv = "{'pegasus.encoding': '" + ENCODING + "'" + (", 'pegasus.raw_render': '" + metadata + "'" if renders else "") + "}"
        con.execute(f"COPY ({sql}) TO '{staging.as_posix()}' (FORMAT parquet, COMPRESSION zstd, "
                    f"COMPRESSION_LEVEL {ZSTD_LEVEL}, PARTITION_BY (year), KV_METADATA {kv}, "
                    f"FILENAME_PATTERN 'part-{key}-{{i}}', OVERWRITE_OR_IGNORE true, ROW_GROUP_SIZE {group})")
        staged = sorted(staging.glob(f"year=*/part-{key}-*.parquet"))
        place = spec.get("place") or {}
        placed = place.get("type") in ("municipality", "municipality_name")
        raw_place = _ident((place.get("column") or "").upper())
        stats: dict[str, Any] = {"rows": 0, "undated": 0, "unplaced": 0, "unallocated": 0}
        if staged:
            select = "count(*), count_if(year = 0)"
            if placed:
                select += f", count_if({raw_place} IS NULL), count_if({raw_place} IS NOT NULL AND _MUNICIPALITY IS NULL)"
            pattern = (staging / "year=*" / f"part-{key}-*.parquet").as_posix()
            row = con.execute(f"SELECT {select} FROM read_parquet('{pattern}', hive_partitioning=true)").fetchone()
            stats.update(rows=row[0], undated=row[1], unplaced=row[2] if placed else 0, unallocated=row[3] if placed else 0)
        landed = {n for n, _ in described}
        typed = [c.upper() for c, d in (spec.get("columns") or {}).items()
                 if (d or {}).get("type") in ("date", "number", "integer", "year") and f"{c.upper()}__RAW" in landed]
        if staged and typed:
            # a value that is there and that its declared type does not read (a date as 31/02, a count as "n/d") is null in the
            # typed column and kept in `__RAW`: counted per column, never silent
            pattern = (staging / "year=*" / f"part-{key}-*.parquet").as_posix()
            counts = con.execute("SELECT " + ", ".join(f"count_if({_ident(c + '__RAW')} IS NOT NULL AND {_ident(c)} IS NULL)" for c in typed)
                                 + f" FROM read_parquet('{pattern}', hive_partitioning=true)").fetchone()
            unparsed = {c: n for c, n in zip(typed, counts, strict=True) if n}
            if unparsed:
                stats["unparsed"] = unparsed
        if expect_rows is not None and stats["rows"] != expect_rows:
            raise _LostRecords(f"{source} {unit['key']}: {stats['rows']} records landed from {expect_rows} lines")
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    parts = _commit(settings, source, spec, unit, key, staging=staging, target=target, family=family, signature=signature,
                    names=[n for n, _ in described], sidecar=sidecar)
    return {**stats, "years": sorted({int(p.parent.name.split("=")[1]) for p in parts}), "family": family}


def _prune(folder: Path, stop: Path) -> None:
    """Remove ``folder`` and its parents below ``stop`` while they are empty."""
    while folder != stop and stop in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def _commit(settings: Any, source: str, spec: dict[str, Any], unit: dict[str, Any], key: str, *, staging: Path, target: Path,
            family: str, signature: str, names: Sequence[str], sidecar: Path | None) -> list[Path]:
    """The swap of a landing (ADR-0172): the unit's cache note goes first (a unit with no note is landed again), then its parts
    in *every* schema family of (system, series) (a unit re-landed under another signature must not stay in the old family and
    count twice), then the staged parts move into ``target``, then the catalog follows. Returns the parts now in the lake."""
    system, series = str(spec["system"]).upper(), str(spec["series"]).upper()
    lake_root = Path(settings.lake_dir)
    if target.name != "uf=BR" and next((lake_root / system).glob(f"{_safe(system)}_{_safe(series)}_*/schema_signature=*/uf=BR/year=*/part-*.parquet"), None):
        # a unit landing under its state beside units still held under `uf=BR` (landed before units were placed) would
        # leave a year two readings, the national one read alone: they move to their places first (`build_source` does it
        # before any unit lands; this covers a unit landed by itself)
        _relocate(settings, source, spec)
    if sidecar is not None:
        sidecar.unlink(missing_ok=True)
    mine = re.compile(rf"^part-{re.escape(key)}-\d+\.parquet$")
    kind = re.compile(rf"^{re.escape(system)}_{re.escape(series)}_[0-9a-f]{{10}}$")      # the dataset's families, not a series that starts alike
    if (lake_root / system).is_dir():
        for folder in sorted(p for p in (lake_root / system).iterdir() if p.is_dir() and kind.match(p.name)):
            # units land side by side, and another's `_prune` can remove a year folder this walk is in: the walk is taken
            # again (IBGE's pairing re-landed under a new signature, 2026-11-27: "the system cannot find the path")
            for _attempt in range(20):
                try:
                    # in whatever state it was placed: a unit landed under `uf=BR` before units were placed (`_place`)
                    # is retired there when it lands under its state, never left beside it
                    found = [old for old in folder.glob("schema_signature=*/uf=*/year=*/part-*.parquet") if mine.match(old.name)]
                    break
                except FileNotFoundError:
                    continue
            else:
                raise RuntimeError(f"{folder}: its folders kept changing while {key}'s old parts were looked for")
            for old in found:
                old.unlink(missing_ok=True)
                _prune(old.parent, lake_root / system)
    parts: list[Path] = []
    for staged in sorted(staging.glob("year=*/*.parquet")):
        destination = target / staged.parent.name / staged.name
        move_in(staged, destination)
        parts.append(destination)
    shutil.rmtree(staging, ignore_errors=True)
    _register(settings, source, spec, unit, key, family, signature, list(names), parts, lake_root)
    return parts


def _dated(unit: dict[str, Any], year: int) -> tuple[str, str, int]:
    """``(date_code, date_format, normalized_date)`` of the publication of ``unit`` for the records of ``year``: the unit's
    own month (``YYYYMM``) when it is filed by month (a ``months`` pattern, `_units`) and ``year`` is the year of that
    month; else the year (``YYYY``, normalised ``year * 100``).

    A publication is dated by the period its file is filed for, which is what the planner selects by (its resolution, the
    part files a month's query opens), never read back from the records' own month column. Records of a monthly unit dated
    in another year are a publication of that year, at year resolution, so a month's query does not serve them."""
    month = int(unit.get("month") or 0)
    if month_of(month) and year_of(month) == year:
        return str(month), "YYYYMM", month
    return str(year), "YYYY", year * 100


def register_periods(settings: Any, source: str | None = None, *, dry_run: bool = False) -> dict[str, Any]:
    """Date the catalog's publications of the declared file sources by their units' periods (`_dated`), landing nothing.

    A unit is dated when it is registered (`_register`); the units registered before a month was one of its facts are dated
    here, from the declaration, and the lake is not touched: one UPDATE of ``file_facts`` per publication whose date differs.
    Idempotent, and it goes both ways (a source declared by months again by years is dated by year again). ``dry_run`` counts.
    Returns, per source, the publications read and the ones dated differently."""
    out: dict[str, Any] = {}
    store = CatalogStore(settings.catalog_path)
    try:
        with store.write() as conn:
            for name, spec in declared_sources().items():
                if (source and name != source) or _origin(spec)["kind"] not in UNIT_KINDS:
                    continue
                read, changed = 0, 0
                for unit in _units(spec, None):
                    prefix = _publication(unit, spec)
                    for path, year, date in conn.execute("SELECT path, year, normalized_date FROM file_facts WHERE grammar='intake' "
                                                         "AND path >= ? AND path < ?", (prefix, prefix + "\x7f")).fetchall():
                        read += 1
                        code, form, dated = _dated(unit, int(year))
                        if dated != date:
                            changed += 1
                            if not dry_run:
                                conn.execute("UPDATE file_facts SET date_code=?, date_format=?, normalized_date=? WHERE path=?",
                                             (code, form, dated, path))
                out[name] = {"publications": read, "dated": changed}
    finally:
        store.close()
    return out


def _publication(unit: dict[str, Any], spec: dict[str, Any]) -> str:
    """The catalog path of a unit's publications, less the year: the unit's file and the slice mark, with the dataset
    between them when the file is kept for several datasets (the origin's ``store``; `persist.lake.OF`)."""
    shared = f"{OF}{str(spec['series']).upper()}" if _origin(spec).get("store") else ""
    return f"{unit['path']}{shared}{SLICE}"


def _register(settings: Any, source: str, spec: dict[str, Any], unit: dict[str, Any], key: str, family: str, signature: str,
              names: list[str], parts: list[Path], lake_root: Path) -> None:
    """Catalog rows that make the lake records a dataset ``query`` plans over: the family, one publication (file facts) per
    unit and record year, dated by the unit's period (`_dated`), and the lake partitions that cover it. Replaces
    the unit: its partitions and publications in every family of (system, series) go first, a family left with no partition
    is dropped, and the dataset's family list is recomputed."""
    system, series = str(spec["system"]).upper(), str(spec["series"]).upper()
    now = utcnow()
    mine = re.compile(rf"^part-{re.escape(key)}-\d+\.parquet$")
    prefix = _publication(unit, spec)
    bare = f"{unit['path']}{SLICE}"
    by_year: dict[int, list[Path]] = {}
    for part in parts:
        by_year.setdefault(int(part.parent.name.split("=")[1]), []).append(part)
    # the place a part is filed under (`uf=<state>`, `_place`) is its partition's and its publication's: registered as the
    # lake holds it, so a unit held where it was landed before units were placed is listed where it is
    place_of = {part: part.parent.parent.name.split("=", 1)[1] for part in parts}
    store = CatalogStore(settings.catalog_path)
    try:
        with store.write() as conn:
            touched: set[str] = set()
            for (fam,) in conn.execute("SELECT family_id FROM families WHERE system=? AND series=?", (system, series)).fetchall():
                # LIKE only narrows (its `_` matches any character); the exact name decides
                held = conn.execute("SELECT relative_path FROM lake_partitions WHERE family_id=? AND relative_path LIKE ?",
                                    (fam, f"%/part-{key}-%")).fetchall()
                gone = [r[0] for r in held if mine.match(r[0].rsplit("/", 1)[-1])]
                if gone:
                    touched.add(fam)
                    conn.executemany("DELETE FROM lake_partitions WHERE family_id=? AND relative_path=?", [(fam, p) for p in gone])
            if prefix != bare:
                # the file's publications as they were listed before a shared file was one publication per dataset: the
                # rows of whichever dataset registered last, replaced now by each dataset's own
                for table in ("family_files", "file_facts", "files"):
                    conn.execute(f"DELETE FROM {table} WHERE path >= ? AND path < ?", (bare, bare + "\x7f"))  # noqa: S608
            upper = prefix + "\x7f"                    # every `<unit>#year=<digits>`
            before = conn.execute("SELECT family_id, path FROM family_files WHERE path >= ? AND path < ?", (prefix, upper)).fetchall()
            conn.execute("DELETE FROM family_files WHERE path >= ? AND path < ?", (prefix, upper))
            touched |= {r[0] for r in before}
            published: set[str] = set()
            for year, files in sorted(by_year.items()):
                path = f"{prefix}{year}"
                if year:
                    # a dated year is a publication of the unit; the undated rows (year 0) are records in the lake and
                    # a listed partition (`load()` of every year returns them), never a publication a period can ask for
                    published.add(path)
                    conn.execute("INSERT OR REPLACE INTO files (path, logical_id, directory, filename, extension, size, modified, "
                                 "listing_method, change_signal, first_seen, last_seen, gone_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                                 (path, path, unit["path"].rsplit("/", 1)[0], path.rsplit("/", 1)[-1],
                                  unit.get("extension", ""), int(unit.get("size") or 0), unit.get("modified"), "intake", "size", now, now))
                    code, form, dated = _dated(unit, year)
                    conn.execute("INSERT OR REPLACE INTO file_facts (path, system, series_prefix, geo_code, date_code, date_format, "
                                 "normalized_date, year, grammar, container_format, role, logical_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                 (path, system, series, place_of[files[0]], code, form, dated, year, "intake",
                                  unit.get("extension", ""), "data", path))
                    conn.execute("INSERT OR REPLACE INTO family_files (family_id, path, member) VALUES (?,?,?)", (family, path, ""))
                for part in files:
                    conn.execute(
                        "INSERT OR REPLACE INTO lake_partitions (family_id, schema_signature, uf, year, relative_path, row_count, "
                        "byte_size, source_paths, written_at, build_fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (family, signature, place_of[part], year, str(part.relative_to(lake_root)).replace("\\", "/"),
                         pq.read_metadata(part).num_rows, part.stat().st_size, json.dumps([path] if year else []), now,
                         unit.get("fingerprint")))
            # a year the unit no longer has is no longer a publication
            conn.executemany("DELETE FROM files WHERE path=?", [(p,) for p in {r[1] for r in before} - published])
            touched.add(family)
            for fam in sorted(touched):
                if not conn.execute("SELECT 1 FROM lake_partitions WHERE family_id=? LIMIT 1", (fam,)).fetchone():
                    conn.execute("DELETE FROM families WHERE family_id=?", (fam,))
                    conn.execute("DELETE FROM family_files WHERE family_id=?", (fam,))
                    continue
                years = [int(r[0]) for r in conn.execute("SELECT DISTINCT year FROM lake_partitions WHERE family_id=? AND year>0", (fam,))]
                files_n = conn.execute("SELECT count(*) FROM family_files WHERE family_id=?", (fam,)).fetchone()[0]
                coverage = _geo_coverage(conn, fam)
                if fam == family:
                    conn.execute("INSERT OR REPLACE INTO families (family_id, system, series, schema_signature, field_count, time_min, "
                                 "time_max, geo_coverage, file_count, stratum_count, schema_source, label, notes) "
                                 "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                 (fam, system, series, signature, len(names), min(years) if years else None, max(years) if years else None,
                                  coverage, files_n, 0, "intake", None, f"intake: {source}"))
                    # the family's columns, as a header census records a file's (`inventory.schemas.persist_header`):
                    # without them `describe` and the read planner knew no column of any intake dataset, and every
                    # PegaSUS scope reaching ANS TISS's CID_2 failed in pricing (2026-11-23)
                    conn.execute("INSERT INTO schemas (schema_signature, field_count, fields_json, first_seen) "
                                 "VALUES (?,?,?, datetime('now')) ON CONFLICT(schema_signature) DO NOTHING",
                                 (signature, len(names), json.dumps(list(names))))
                    conn.executemany("INSERT INTO schema_presence (schema_signature, field_name, field_order) VALUES (?,?,?) "
                                     "ON CONFLICT(schema_signature, field_name) DO UPDATE SET field_order=excluded.field_order",
                                     [(signature, n, i) for i, n in enumerate(names)])
                else:
                    conn.execute("UPDATE families SET time_min=?, time_max=?, file_count=?, geo_coverage=? WHERE family_id=?",
                                 (min(years) if years else None, max(years) if years else None, files_n, coverage, fam))
            ids = [r[0] for r in conn.execute("SELECT family_id FROM families WHERE system=? AND series=? ORDER BY family_id", (system, series))]
            dataset = f"{system}_{series}".lower()
            if ids:
                conn.execute("INSERT OR REPLACE INTO lake_datasets (dataset, system, series, family_ids, description) VALUES (?,?,?,?,?)",
                             (dataset, system, series, json.dumps(ids), str(spec.get("what", ""))))
            else:
                conn.execute("DELETE FROM lake_datasets WHERE dataset=?", (dataset,))
    finally:
        store.close()


#: The ``across`` axis whose value is the state a unit's file is published for (ANS's files by month and state, the
#: Census 2010 sample's by state, SIOPS's tables by state and year): the unit's place in the lake (`_place`).
STATE_AXIS = "uf"


def _place(unit: dict[str, Any], spec: dict[str, Any]) -> str:
    """The lake place (``uf=<place>``) of a unit's records: the state its ``across`` state axis names (an abbreviation, or
    IBGE's two-digit code), or the state the source's ``state_parts`` ties a part of a state to (the Census's ``SP1`` and
    ``SP2_RM``, São Paulo's sample in two files: both land under ``uf=SP``, each unit its own part files); ``NA`` for a
    value that names no state (ANS's ``XX``, files of no known state); ``BR`` for a unit with no state axis (a national
    file). A query for a state then reads that state's files only (`coverage._catalog_coverage`), and with no state asked
    reads them all: no unit of an intake source is a national file beside state files."""
    from .config import UF_ABBREVIATIONS, UF_NUMERIC

    axes = unit.get("axes") or {}
    if STATE_AXIS not in axes:
        return "BR"
    value = str(axes[STATE_AXIS]).strip().upper()
    parts = {str(k).strip().upper(): str(v).strip().upper() for k, v in (spec.get("state_parts") or {}).items()}
    if value in parts:
        if parts[value] not in UF_ABBREVIATIONS:
            raise ValueError(f"state_parts ties {value} to {parts[value]}, which is no state's abbreviation")
        return parts[value]
    return value if value in UF_ABBREVIATIONS else UF_NUMERIC.get(value, "NA")


def _key_axes(spec: dict[str, Any], key: str) -> dict[str, str] | None:
    """The ``across`` values a unit's key ends with, by axis: every unit is keyed by its period (when dated) and then its
    axes' values in their declared order, joined by ``-`` (`_units`, `_api_units`). For a unit the declaration no longer
    enumerates (a span shortened, an API unit, whose axes may come from another source's listing). None when the key
    holds fewer parts than the source has axes."""
    across = list(_origin(spec).get("across") or {})
    values = key.removeprefix("api-").split("-")
    if not across or len(values) < len(across):
        return None
    return dict(zip(across, values[-len(across):], strict=True))


def _relocate(settings: Any, source: str, spec: dict[str, Any]) -> dict[str, int]:
    """Move the held parts of every unit filed under another place than its own (`_place`) into its place's folder of the
    same family and schema, and register the unit there: nothing read, nothing rewritten. Every unit was landed under
    ``uf=BR`` until 2026-12-06; one read beside units landed under their state would be dropped by the one-reading rule (a
    national file beside state files is the same records, `coverage.national_or_states`), so `build_source` relocates a
    source's held units before it lands any, and `register_held` does it for a home on request. A unit held in two families
    is moved in the one written last (`_held_records`).

    A unit the declaration does not enumerate (an API unit, whose axes may come from another source's listing; a unit
    whose year a shortened span no longer declares) is placed by the axes its key ends with (`_key_axes`): its parts
    move, in every family, and the catalog rows that list them follow (`_move_listed`), so no part held under ``uf=BR``
    keeps a year two readings. A part under ``uf=BR`` whose key gives no place refuses the move, naming the files.
    Returns the units and parts moved."""
    out = {"units": 0, "parts": 0}
    if STATE_AXIS not in (_origin(spec).get("across") or {}):
        return out                       # no unit of the source is placed in a state: nothing to look for, nothing listed
    system, series = str(spec["system"]).upper(), str(spec["series"]).upper()
    lake_root = Path(settings.lake_dir)
    declared = {_safe(u["key"]): u for u in _units(spec, None)}
    kind = re.compile(rf"^{re.escape(system)}_{re.escape(series)}_[0-9a-f]{{10}}$")
    held: dict[str, dict[Path, list[Path]]] = {}
    for part in unit_parts(lake_root, f"{_safe(system)}_{_safe(series)}_*", "*"):
        key = part.name.removeprefix("part-").rsplit("-", 1)[0]
        if kind.match(part.parents[3].name):
            held.setdefault(key, {}).setdefault(part.parents[3], []).append(part)
    unplaced = [p for key, families in held.items() if key not in declared and _key_axes(spec, key) is None
                for parts in families.values() for p in parts if p.parents[1].name == "uf=BR"]
    if unplaced:
        # beside units under their states, one of these would be read as the national file of its year and the states
        # dropped (`coverage.national_or_states`): nothing moves or lands until they are placed or gone
        raise ValueError(
            f"{source}: {len(unplaced)} part(s) held under uf=BR belong to no declared unit and their key names no "
            f"{STATE_AXIS} value, so they cannot be placed: {[str(p.relative_to(lake_root)) for p in unplaced[:5]]}. "
            f"Declare their unit again (its span or axis value) and run `pegasus-data intake-register --source {source}`, "
            "or remove the files and the catalog's lake_partitions rows that list them")
    for key, families in sorted(held.items()):
        if key not in declared:
            axes = _key_axes(spec, key)
            if axes is None:
                continue                     # a part placed already, under a state or NA: nothing to move
            place = _place({"axes": axes}, spec)
            moves = {p: p.parents[2] / f"uf={place}" / p.parent.name / p.name
                     for parts in families.values() for p in parts if p.parents[1].name != f"uf={place}"}
            for old, new in moves.items():
                move_in(old, new)
                _prune(old.parent, lake_root / system)
            if moves:
                _move_listed(settings, moves, place)
                out["units"] += 1
                out["parts"] += len(moves)
            continue
        unit = declared[key]
        where = f"uf={_place(unit, spec)}"
        newest = max(families, key=lambda fam: max(p.stat().st_mtime for p in families[fam]))
        parts = sorted(families[newest])
        if all(p.parents[1].name == where for p in parts):
            continue
        moved: list[Path] = []
        for part in parts:
            if part.parents[1].name == where:
                moved.append(part)
                continue
            destination = part.parents[2] / where / part.parent.name / part.name
            move_in(part, destination)
            _prune(part.parent, lake_root / system)
            moved.append(destination)
            out["parts"] += 1
        unit = {**unit, "fingerprint": (_read_sidecar(_sidecar(source, settings.root, unit["key"])) or {}).get("fingerprint")
                or _fingerprint(spec, unit)}
        signature = moved[0].parents[2].name.split("=", 1)[1]
        _register(settings, source, spec, unit, key, newest.name, signature,
                  [n for n in pq.read_schema(moved[0]).names if n != "year"], moved, lake_root)
        out["units"] += 1
    return out


def _geo_coverage(conn: Any, family: str) -> str:
    """A family's ``geo_coverage``: the places its listed partitions are filed under."""
    return json.dumps(sorted({str(r[0]) for r in conn.execute("SELECT DISTINCT uf FROM lake_partitions WHERE family_id=?", (family,))}))


def _move_listed(settings: Any, moves: dict[Path, Path], place: str) -> None:
    """The catalog rows of part files moved to ``place`` (`_relocate`), rewritten where they stand: each listed
    partition's place and path, its publications' place (``file_facts.geo_code``), its family's coverage. A part the
    catalog does not list stays unlisted, as it was."""
    lake_root = Path(settings.lake_dir)

    def rel(p: Path) -> str:
        return str(p.relative_to(lake_root)).replace("\\", "/")

    store = CatalogStore(settings.catalog_path)
    try:
        with store.write() as conn:
            families: set[str] = set()
            for old, new in moves.items():
                row = conn.execute("SELECT family_id, source_paths FROM lake_partitions WHERE relative_path=?", (rel(old),)).fetchone()
                if row is None:
                    continue
                conn.execute("UPDATE lake_partitions SET uf=?, relative_path=? WHERE relative_path=?", (place, rel(new), rel(old)))
                conn.executemany("UPDATE file_facts SET geo_code=? WHERE path=?", [(place, p) for p in json.loads(row[1] or "[]")])
                families.add(str(row[0]))
            for family in sorted(families):
                conn.execute("UPDATE families SET geo_coverage=? WHERE family_id=?", (_geo_coverage(conn, family), family))
    finally:
        store.close()


def register_held(settings: Any, source: str | None = None) -> dict[str, Any]:
    """Catalog rows for every landed unit of the declared file sources, from the unit's own parts in the lake: nothing is
    read from the source and nothing is rewritten. For a catalog that lost them: `pegasus-data families` deleted every
    family it did not derive from the crawl until 2026-11-08, the intake's among them, and their records became unreachable
    by `query`. A unit counts as landed when its sidecar names its family (`_land`) and its parts are in that family's folder.
    A unit filed under another place than its own (landed under ``uf=BR`` before units were placed by state) is first
    moved to its place (`_relocate`): its files change folder, not content. Returns, per source, the units registered,
    the ones whose sidecar or parts were not found, and the units and parts moved to their place."""
    import pyarrow.parquet as pq

    lake_root = Path(settings.lake_dir)
    out: dict[str, Any] = {}
    for name, spec in declared_sources().items():
        if (source and name != source) or not spec.get("system"):
            continue
        try:
            relocated = _relocate(settings, name, spec)
        except ValueError as exc:            # parts no declaration places: said, and the other sources go on
            out[name] = {"refused": str(exc)}
            continue
        if _origin(spec).get("kind") not in UNIT_KINDS:
            result = _register_held_pieces(settings, name, spec, lake_root)
            if result["registered"] or result["missing"] or relocated["units"]:
                out[name] = {**result, "relocated": relocated}
            continue
        registered, missing = 0, []
        for unit in _units(spec, None):
            side = _sidecar(name, settings.root, unit["key"])
            if not side.is_file():
                continue
            family = ((_read_sidecar(side) or {}).get("stats") or {}).get("family")
            parts = sorted(unit_parts(lake_root, family, _safe(unit["key"]))) if family else []
            if not parts:
                missing.append(unit["key"])
                continue
            signature = parts[0].parents[2].name.split("=", 1)[1]
            names = [n for n in pq.read_schema(parts[0]).names if n != "year"]
            unit["fingerprint"] = _fingerprint(spec, unit)
            _register(settings, name, spec, unit, _safe(unit["key"]), cast(str, family), signature, names, parts, lake_root)
            registered += 1
        if registered or missing or relocated["units"]:
            out[name] = {"registered": registered, "missing": missing, "relocated": relocated}
    return out



def _register_held_pieces(settings: Any, name: str, spec: dict[str, Any], lake_root: Path) -> dict[str, Any]:
    """`register_held` for an API source's pieces and a snapshot's reads, whose units are not a pattern to enumerate: each
    unit is found by the publication the catalog still records for it (``files``, which the families stage never
    deleted), its key read back from that path as the landing wrote it (`_api_units`, `land_snapshot`)."""
    from urllib.parse import parse_qs, urlsplit

    import pyarrow.parquet as pq

    system, series = str(spec["system"]).upper(), str(spec["series"]).upper()
    store = CatalogStore.shared(settings.catalog_path)
    try:
        paths = {str(r["path"]).split(SLICE)[0] for r in store.query(
            "SELECT path FROM file_facts WHERE system = ? AND series_prefix = ? AND grammar = 'intake'", (system, series))}
    finally:
        store.close()
    registered, missing = 0, []
    for path in sorted(paths):
        query = {k: v[0] for k, v in parse_qs(urlsplit(path).query).items()}
        if "slice" in query and "read" in query:
            key = f"{query['slice']}@{query['read']}"
        elif "offset" in query:
            key = f"api-{int(query['offset']):010d}"
        elif len(query) == 1:
            param, value = next(iter(query.items()))
            key = f"api-{param}={value}"
        else:
            missing.append(path)
            continue
        found = unit_parts(lake_root, f"{_safe(system)}_{_safe(series)}_*", _safe(key))
        if not found:
            missing.append(key)
            continue
        families: dict[Path, list[Path]] = {}
        for part in found:
            families.setdefault(part.parents[3], []).append(part)
        newest = max(families, key=lambda fam: max(q.stat().st_mtime for q in families[fam]))
        parts = sorted(families[newest])
        unit = {"key": key, "year": None, "extension": "json", "size": 0, "path": path}
        unit["fingerprint"] = _fingerprint(spec, unit)
        _register(settings, name, spec, unit, key, newest.name, parts[0].parents[2].name.split("=", 1)[1],
                  [n for n in pq.read_schema(parts[0]).names if n != "year"], parts, lake_root)
        registered += 1
    return {"registered": registered, "missing": missing}

def _span(text: Any) -> list[int]:
    out: list[int] = []
    for part in str(text).split(","):
        lo, _, hi = part.strip().partition("-")
        out.extend(range(int(lo), int(hi or lo) + 1))
    return out


#: The month as the Portal de Dados Abertos spells it in file names (PNI/csv/vacinacao_jan_2023_csv.zip): `{month_pt}`.
MONTHS_PT = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")


def _units(spec: dict[str, Any], years: list[int] | None) -> list[dict[str, Any]]:
    """The pieces a files origin is read in: each file (with the year it stands for, when the declaration states one).

    A pattern declared by ``months`` files its units by month: a unit carries its ``month`` (YYYYMM), the period of the
    publication it is (`_register`). A pattern declared by ``years``, and a listed file, are filed by year or not dated: no
    ``month``, whatever month column their records hold.
    """
    origin = _origin(spec)
    out: list[dict[str, Any]] = []
    if origin.get("kind") == "tabnet":
        # a TabNet base: one table per period file and per value of each `across` axis (SIOPS: a state and a year)
        across = origin.get("across") or {}
        for year in _span(origin["years"]):
            for combination in itertools.product(*across.values()):
                axes = dict(zip(across, map(str, combination), strict=True))
                table = origin["file"].format(year=year, yy=f"{year % 100:02d}")
                definition = origin["definition"].format(**axes)
                out.append({"key": "-".join([str(year), *axes.values()]), "url": f"{origin['base']}/tabcgi.exe?{definition}&Arquivos={table}",
                            "year": year, "month": None, "extension": "csv", "definition": definition, "table": table, "axes": axes})
    for entry in origin.get("files") or []:
        out.append({"key": entry.get("key") or Path(urlsplit(entry["url"]).path).name, "url": entry["url"], "year": entry.get("year"),
                    "extension": entry.get("extension")})
    if origin.get("listing"):
        out.extend(_listed_units(origin["listing"], years))
    if origin.get("pattern"):
        # `across` names further axes of the pattern (ANS files each month by state: {uf: [AC, AL, ...]}): one unit per
        # combination. A pattern with neither `years` nor `months` is one file per combination, not dated by its name (the
        # Ministry's indicator files: one per indicator code, every period inside)
        across = {axis: _axis_values(values) for axis, values in (origin.get("across") or {}).items()}
        dated = bool(origin.get("years") or origin.get("months"))
        for period in _span(origin["years"] if origin.get("years") else origin["months"]) if dated else [None]:
            if dated and not origin.get("years") and month_of(period) is None:
                continue                     # a span of YYYYMM months ("201401-202110") holds no month 13 to 00
            year = period if origin.get("years") or not dated else year_of(period)
            for combination in itertools.product(*across.values()):
                axes = dict(zip(across, map(str, combination), strict=True))
                spelled = {a: _axis_spelling(origin, a, v) for a, v in axes.items()}
                out.append({"key": "-".join([*([str(period)] if dated else []), *axes.values()]),
                            "url": origin["pattern"].format(year=year, period=period,
                                                            month=f"{month_of(period):02d}" if period and month_of(period) else "",
                                                            month_pt="" if origin.get("years") or not dated else MONTHS_PT[month_of(period) - 1],
                                                            **spelled), "year": year,
                            "month": None if origin.get("years") or not dated else period, "axes": axes})
    for unit in out:
        unit["path"] = unit["url"]
        unit["extension"] = (unit.get("extension") or origin.get("extension")
                             or Path(urlsplit(unit["url"]).path).suffix.lstrip(".").lower())
    return [u for u in out if not years or u["year"] is None or u["year"] in years]


def _axis_values(values: Any) -> list[Any]:
    """The values an ``across`` axis takes: a list as declared, a span of years, a partition level, or ``{source, column}``, the values of that column in the
    listing of another declared API source (one paged read of its endpoint): a publisher that lists its items in a registry
    and serves one file per item (the Ministry's 969 indicator codes, one CSV each) is read by its own list, never a copy
    typed here."""
    if isinstance(values, str | int):
        return _span(values)                 # a span of years: "2020-2025"
    if not isinstance(values, dict):
        return list(values)
    # a partition level ({values: uf_sigla}: the states from the geography pack) or another source's listing
    return _listed_values(values, {}) if values.get("source") else _partition_values(values, {})


@functools.lru_cache(maxsize=8)
def _listing(source: str) -> tuple[dict, ...]:
    """The rows of a declared API source's endpoint, read once per process (a registry several units are cut by)."""
    return tuple(api_rows(source))


def _listed_values(level: dict[str, Any], params: dict[str, str]) -> list[str]:
    """The values of ``level['column']`` in the listing of the API source ``level['source']``, keeping the rows whose
    columns named in ``match`` {listing column: unit parameter} equal the unit's (the entities of the unit's state)."""
    match = level.get("match") or {}
    rows = [r for r in _listing(level["source"]) if all(str(_get(r, c)) == str(params[p]) for c, p in match.items())]
    return sorted({str(_get(r, level["column"])) for r in rows if _get(r, level["column"]) not in (None, "")})


def _axis_spelling(origin: dict[str, Any], axis: str, value: str) -> str:
    """An axis value as the pattern writes it: ``case: lower`` or ``upper`` of the axis declaration (the indicator files are
    named ``mgdi_ms_nhm.csv.zip`` for the registry's ``MGDI_MS_NHM``); the unit keeps the value as listed."""
    declared = (origin.get("across") or {}).get(axis)
    case = declared.get("case") if isinstance(declared, dict) else None
    return value.lower() if case == "lower" else value.upper() if case == "upper" else value


#: Portuguese month names as file names write them (without the accent: "marco"), and their three-letter forms
_MONTH_NAMES = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro",
                "dezembro")


def _month_in(name: str) -> int | None:
    """The month a file name states (``frota_munic_dezembro_2017.xls``, ``FrotaporMunicipioeTipoNovembro20242.xlsx``,
    ``frota_por_municipio_e_tipo-dez_15.rar``): a full month name anywhere in it, else a three-letter form standing alone
    between non-letters; None when it states none, or more than one."""
    text = fold(unquote(name)).lower()
    # spellings a publisher's file names hold: SENATRAN's March 2024 is "FrotaporMunicpioeTipoMARO2024.xls" (the Ç lost)
    full = {i + 1 for i, m in enumerate(_MONTH_NAMES) if m in text} | ({3} if "maro" in text else set())
    if len(full) == 1:
        return full.pop()
    if full:
        return None
    short = {i + 1 for i, m in enumerate(_MONTH_NAMES) if re.search(rf"(?<![a-z]){m[:3]}(?![a-z])", text)}
    if not short:
        # a capitalised form run into the word before it ("...eTipoJUL2024.xlsx"): capitals, then a digit or the end
        cased = fold(unquote(name))
        short = {i + 1 for i, m in enumerate(_MONTH_NAMES) if re.search(rf"{m[:3].upper()}(?=[0-9]|\.|$)", cased)}
    return short.pop() if len(short) == 1 else None


@functools.lru_cache(maxsize=64)
def _listing_page(url: str) -> str:
    from .transport import get_text

    return get_text(url)


def _listed_units(listing: dict[str, Any], years: list[int] | None) -> list[dict[str, Any]]:
    """The units a ``listing`` origin finds on its pages (`origin.listing`: ``page`` with ``{year}``, ``years``, ``match`` and
    ``exclude`` (regexes on a link, without case), ``by`` month | year). A source whose file names change from month to month
    (SENATRAN's "copy_of_...", "...20242.xlsx") or carry a revision date (IBGE's "..._20260610.zip") is found where it is
    published, never guessed from a pattern. ``by: month``: one link per month, the month read from the file name
    (`_month_in`); a month with two links, or a link stating no month, raises. ``by: year``: one link per page."""
    out: list[dict[str, Any]] = []
    for year in _span(listing["years"]):
        if years and year not in years:
            continue
        page = listing["page"].format(year=year)
        links = sorted({urljoin(page, h) for h in re.findall(r'href="([^"#]+)"', _listing_page(page))})
        found = [u for u in links if re.search(listing["match"], unquote(u), re.I)
                 and not (listing.get("exclude") and re.search(listing["exclude"], unquote(u), re.I))]
        named = {u: Path(urlsplit(u).path.removesuffix("/@@download/file")).name for u in found}
        if listing.get("by", "month") == "year":
            if len(found) != 1:
                raise ValueError(f"{page}: expected one link matching {listing['match']!r}, found {sorted(named.values())}")
            out.append({"key": str(year), "url": found[0], "year": year, "month": None,
                        "extension": Path(named[found[0]]).suffix.lstrip(".").lower()})
            continue
        months: dict[int, str] = {}
        for u, name in named.items():
            m = _month_in(name)
            if m is None:
                raise ValueError(f"{page}: {name} states no single month")
            if m in months:
                raise ValueError(f"{page}: two links for month {m}: {named[months[m]]} and {name}")
            months[m] = u
        for m, u in sorted(months.items()):
            out.append({"key": f"{year}{m:02d}", "url": u, "year": year, "month": year * 100 + m,
                        "extension": Path(named[u]).suffix.lstrip(".").lower()})
    return out


#: The version of each period derivation (`_records_sql`): bump a kind when its SQL changes what the lake's `_MONTH` and `year`
#: hold, so the units landed by the old one are landed again (the fingerprint carries it). `parts` 2: a month part accepts
#: "01"-"09" (SISAGUA's and SNGPC's months 1-9 had landed as no month, 2026-10-14). A kind not listed has never changed.
PERIOD_DERIVATION = {"parts": 2}


#: The keys of a column's declaration that change what is landed: how its typed value, raw and flag are read (`_typed`,
#: `_flag`), the spellings its header is found by, whether it may be absent. Its description and its code table are read
#: with the lake, so editing them lands nothing again (until 2026-10-19 the whole declaration was digested, and any
#: curation edit to a source's columns downloaded the source again: SNGPC-IND's 94 months for a code table, OQ-90).
LANDED_KEYS = ("type", "take", "format", "formats", "decimal", "implied_decimals", "positions", "tokens", "aliases", "optional",
               "zero_tokens")


def _fingerprint(spec: dict[str, Any], unit: dict[str, Any]) -> str:
    """What a landed unit is a function of: the file or piece, the columns' `LANDED_KEYS`, the place, the period, the
    origin, the period derivation's version, and, for a source placed by name, the names that place it (`_names_version`)."""
    version = PERIOD_DERIVATION.get(cast(str, (spec.get("period") or {}).get("type")))
    columns = {c: {k: (d or {})[k] for k in LANDED_KEYS if (d or {}).get(k) is not None} for c, d in (spec.get("columns") or {}).items()}
    place = spec.get("place") or {}
    names = _names_version(json.dumps([place.get("aliases"), place.get("truncated")], sort_keys=True)) if place.get("type") == "municipality_name" else None
    return _digest({"columns": columns, **{k: spec.get(k) for k in ("place", "period", "origin")},
                    **({"column_patterns": spec["column_patterns"]} if spec.get("column_patterns") else {})}, unit.get("url"), unit.get("key"),
                   *([{"period_derivation": version}] if version else []), *([{"names": names}] if names else []))


@functools.lru_cache(maxsize=8)
def _names_version(declared: str) -> str:
    """The digest of the names a source placed by name is placed with (`geography.municipality_name_keys`, under its
    declared aliases and cut). A unit's municipality is a function of them as much as of its declaration: when IBGE's
    name history joined the rule (ADR-0244), SNGPC's units still read as current, with 635,457 rows it would now place
    left unallocated. In the fingerprint, a changed rule lands the unit again from its own held records (`_reland`)."""
    from .geography import municipality_name_keys

    aliases, truncated = json.loads(declared)
    return _digest(sorted(municipality_name_keys(aliases=aliases, truncated=truncated).items()))


def _current(side: Path, known: dict[str, Any], spec: dict[str, Any], unit: dict[str, Any]) -> bool:
    """Whether a unit's sidecar says it was landed as the declaration now lands it. A sidecar written before 2026-10-19 holds
    the digest of the whole declaration: equal to it under the current declaration, it is current, and is rewritten with
    `_fingerprint`; differing, the unit is landed again, as it was then."""
    if known.get("fingerprint") == unit["fingerprint"]:
        return True
    version = PERIOD_DERIVATION.get(cast(str, (spec.get("period") or {}).get("type")))
    whole = _digest({k: spec.get(k) for k in ("columns", "place", "period", "origin")}, unit.get("url"), unit.get("key"),
                    *([{"period_derivation": version}] if version else []))
    if known.get("fingerprint") != whole:
        return False
    write_json_atomic({**known, "fingerprint": unit["fingerprint"]}, side)
    return True


def _sidecar(source: str, root: Path | str | None, key: str) -> Path:
    return _cache(source, root, "units", f"{_safe(key)}.json")


def _read_sidecar(side: Path) -> dict[str, Any] | None:
    """A unit's sidecar, or None when it is absent or unparsable (a torn write): the unit is then not landed, and is
    landed again."""
    try:
        known = json.loads(side.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return None
    return known if isinstance(known, dict) and isinstance(known.get("stats"), dict) else None


#: a lone byte that is not valid UTF-8, as Windows-1252 reads it
_CP1252 = {b: bytes([b]).decode("cp1252", "replace") for b in range(128, 256)}
_LONE = re.compile("[\udc80-\udcff]")


def _transcode_mixed(src: Any, dst: Any) -> None:
    """``encoding: mixed``: a file that mixes UTF-8 and Windows-1252, even within one line (SISAGUA's), rewritten as
    UTF-8 in blocks: a valid UTF-8 sequence is read as such, a lone byte as its Windows-1252 character. A U+FFFD already
    in the source is kept (the source's, not ours)."""
    pending = b""
    while True:
        block = src.read(64 << 20)
        data = pending + block
        cut = data.rfind(b"\n") + 1 if block else len(data)
        chunk, pending = data[:cut], data[cut:]
        text = chunk.decode("utf-8", "surrogateescape")
        for lone in set(_LONE.findall(text)):
            text = text.replace(lone, _CP1252[ord(lone) - 0xDC00])
        dst.write(text.encode("utf-8"))
        if not block:
            break


def _dbc_to_parquet(path: Path) -> Path:
    """A DATASUS-compressed DBF (``format: dbc``) decoded by the package's own decoder (`decode.dbc`) into a Parquet of
    strings beside it (returned, to delete): every value as the file filed it, like a CSV read with all_varchar. The rows
    written are counted against the DBF header's record count, so a decode that lost records raises (`_LostRecords`)."""
    from .decode.dbc import read_dbc

    target = path.with_name(path.stem + ".dbc.parquet")
    table = read_dbc(path)
    written = 0
    schema = pa.schema([pa.field(f.name, pa.string()) for f in table.fields])
    try:
        with pq.ParquetWriter(target, schema, compression="zstd") as out:
            for batch in table.batches():
                out.write_table(pa.Table.from_batches([batch]).cast(schema))
                written += batch.num_rows
    finally:
        table.retains = None
    if table.row_count is not None and written != table.row_count:
        target.unlink(missing_ok=True)
        raise _LostRecords(f"{path.name}: the DBF header declares {table.row_count} records, {written} were decoded")
    return target


@functools.lru_cache(maxsize=16)
def _layout(layout: str, record: str) -> dict[str, Any]:
    import importlib

    module, _, function = layout.partition(":")
    return getattr(importlib.import_module(module), function)()[record]


def _layout_of(fixed: dict[str, Any]) -> dict[str, Any]:
    """The documented layout a fixed-width declaration names: ``layout: "module:function"`` is called with no arguments (the
    data home's own documentation) and returns ``{record: {"width": n, "variables": {name: (first, last, description)}}}``;
    ``record`` picks one. Read once per process."""
    return _layout(str(fixed["layout"]), str(fixed["record"]))


def _fixed_relation(path: Path, origin: dict[str, Any], spec: dict[str, Any]) -> tuple[str, Path | None]:
    """A fixed-width source (``format: fixed``): the record file (the zip's ``fixed.member``, a regular expression) is
    extracted beside the zip and read one line per row, each declared column cut at its ``positions`` ([first, last], 1-based
    inclusive) as text, so the values are as filed (the raw columns of a CSV read with all_varchar).

    Nothing is guessed: before reading, every declared position is compared with the documentation's layout (``fixed.layout``),
    every variable of the layout must be declared (a column that is a span of contiguous variables, such as a code made of two
    of them, says so in ``from``), and the file must be whole lines of the layout's width."""
    fixed = origin["fixed"]
    layout = _layout_of(fixed)
    variables = layout["variables"]
    columns = {c.upper(): d or {} for c, d in (spec.get("columns") or {}).items()}
    problems = []
    for name, decl in columns.items():
        first, last = decl["positions"]
        if decl.get("from"):
            parts = [variables[v] for v in decl["from"]]
            if (first, last) != (parts[0][0], parts[-1][1]) or any(a[1] + 1 != b[0] for a, b in itertools.pairwise(parts)):
                problems.append(f"{name} {first}-{last} is not the contiguous span of {decl['from']}")
        elif variables.get(name, (None, None))[:2] != (first, last):
            problems.append(f"{name} is {variables.get(name, ('absent',))[:2]} in the layout, {first}-{last} declared")
    problems += [f"{v} is in the layout and not declared" for v in variables if v not in columns]
    if problems:
        raise ValueError(f"{fixed['record']}: the declaration disagrees with the documentation's layout: {problems[:8]}")
    width = layout["width"]
    with ArchiveFile(path) as archive:
        member = archive.one(match=str(fixed["member"]))
        extracted = archive.extract(member, path.with_name(Path(member).name))
    size = extracted.stat().st_size
    eol = np.frombuffer(str(fixed.get("eol", "\n")).encode(), dtype=np.uint8)
    step = width + len(eol)
    ragged = size % step
    with extracted.open("rb") as handle:
        while ragged == 0 and (block := handle.read(step * 65536)):
            lines = np.frombuffer(block, dtype=np.uint8).reshape(-1, step)
            if (lines[:, width:] != eol).any() or np.isin(lines[:, :width], (10, 13)).any():
                ragged = -1
    if ragged:
        extracted.unlink()
        raise ValueError(f"{path.name}: {extracted.name} is not whole lines of {width} characters and a {eol.tobytes()!r} "
                         "(the layout's width and the declared line end)")
    cuts = ", ".join(f"substr(line, {d['positions'][0]}, {d['positions'][1] - d['positions'][0] + 1}) AS {_ident(c)}" for c, d in columns.items())
    encoding = {"latin1": "latin-1", "utf8": "utf-8"}.get(str(fixed.get("encoding", "latin1")), fixed.get("encoding"))
    return (f"(SELECT {cuts} FROM read_csv('{extracted.as_posix()}', columns={{'line': 'VARCHAR'}}, header=false, delim='\\x01', "
            f"quote='', escape='', all_varchar=true, encoding='{encoding}'))"), extracted


def _archive_member(path: Path, member: str | None, suffixes: tuple[str, ...], unit: dict[str, Any]) -> Path:
    """The one member of an archive ``path`` (`decode.archives.ArchiveFile`: zip, RAR) matching ``member`` (a regex,
    ``{year}`` allowed) or, unnamed, the one with ``suffixes``, extracted beside it (returned, to delete)."""
    with ArchiveFile(path) as archive:
        name = archive.one(match=str(member).format(year=unit.get("year")) if member else None,
                           endswith=() if member else suffixes)
        return archive.extract(name, path.with_name(path.stem + "." + Path(name).name))


def _excel_to_parquet(path: Path, excel: dict[str, Any], unit: dict[str, Any]) -> Path:
    """A spreadsheet table (``format: excel``) as a Parquet of strings beside it (returned, to delete), every cell as the
    sheet shows it (`decode.spreadsheet.read_table`). ``excel``: ``member`` (the table inside a zip or RAR), ``sheet``
    (name or index; default the one sheet with the header), ``header`` (a regex the header row's first cell matches),
    ``names`` (the columns in order, when the header's own words are long or change between editions), ``stop`` (a
    regex on a row's first cell that ends the table), ``total`` ({cell: [row, column] above the header, column: a
    declared name}: the sheet's own total, which the rows must sum to, or nothing is landed). The independent count is
    the total, where the sheet prints one."""
    source = path
    if path.suffix.lower() in (".zip", ".rar"):
        source = _archive_member(path, excel.get("member"), (".xls", ".xlsx", ".ods"), unit)
    try:
        found = read_table(source, header=str(excel.get("header", ".")), sheet=excel.get("sheet"), names=excel.get("names"),
                           stop=str(excel["stop"]) if excel.get("stop") else None, label=path.name)
    finally:
        if source is not path:
            source.unlink(missing_ok=True)
    rows = found.rows
    short = excel.get("short_rows")
    if short:
        # a row the publisher wrote without one cell (the FNS's structuring amendments carry no ACAO DETALHADA: every
        # cell after it sits one column to the left, the competência under ACAO DETALHADA and the process number under
        # VALOR LÍQUIDO, 2022-2025): recognised by what its cells hold (``when``: a column and a regex its value matches
        # in such a row and never in a whole one), it gets an empty cell at ``missing`` and the rest move back right.
        # The row's last cell must be empty, so nothing is pushed out; the rows moved are counted (``realigned``)
        names_up = [n.upper() for n in found.names]
        test, at_when = re.compile(str(short["when"]["matches"])), names_up.index(str(short["when"]["column"]).upper())
        at_missing = names_up.index(str(short["missing"]).upper())
        moved = 0
        for i, r in enumerate(rows):
            if r[at_when] is not None and test.search(r[at_when]):
                if r[-1] not in (None, ""):
                    raise ValueError(f"{path.name}: row {i} looks short of {short['missing']} but its last cell holds {r[-1]!r}")
                rows[i] = r[:at_missing] + [None] + r[at_missing:-1]
                moved += 1
        unit["realigned"] = moved
    total = excel.get("total")
    if total and total.get("row"):
        # a total printed as the table's last rows (the FNS's "TOTAL GERAL" under the VALOR columns): those rows are not
        # records; the rows' sum is compared with it to the cent per row. `enforced: false` where the publisher's total is
        # known to be wrong in some editions: the comparison is then recorded in the unit's statistics, never silent
        pattern = re.compile(str(total["row"]))
        marked = [i for i, r in enumerate(rows) if any(c is not None and pattern.search(c) for c in r)]
        if len(marked) != 1:
            raise ValueError(f"{path.name}: {len(marked)} rows match the total {total['row']!r}")
        stated_row, rows = rows[marked[0]], rows[:marked[0]] + rows[marked[0] + 1:]
        at = [n.upper() for n in found.names].index(str(total["column"]).upper())
        summed = round(sum(float(r[at]) for r in rows if r[at] not in (None, "")), 2)
        stated = round(float(stated_row[at]), 2) if stated_row[at] not in (None, "") else None
        unit["total_check"] = {"column": total["column"], "stated": stated, "summed": summed, "agrees": stated is not None
                               and abs(stated - summed) <= 0.01 * max(1, len(rows))}
        if not unit["total_check"]["agrees"] and total.get("enforced", True):
            raise _LostRecords(f"{path.name}: the sheet's total {stated} is not its rows' sum {summed}")
    table = pa.table({n: pa.array([r[i] for r in rows], pa.string()) for i, n in enumerate(found.names)})
    if total and not total.get("row"):
        r, c = total["cell"]
        stated = found.cells[r][c] if r < len(found.cells) and c < len(found.cells[r]) else None
        summed = pc.sum(pc.cast(table.column(str(total["column"]).upper()), pa.int64())).as_py() or 0
        if stated is None or int(float(stated)) != summed:
            raise _LostRecords(f"{path.name}: the sheet's total {stated} is not its rows' sum {summed}")
    target = path.with_name(path.stem + ".excel.parquet")
    pq.write_table(table, target, compression="zstd")
    return target


def _raw_path(source: str, root: Path | str | None, origin: dict[str, Any], unit: dict[str, Any]) -> Path:
    """Where a unit's file is kept: the source's own ``raw/``, or, for files several sources read (one zip holding the census's
    four record types), the shared registry folder the declaration names (``store``) under the file's own name."""
    if origin.get("store"):
        return _cache(origin["store"], root, Path(urlsplit(unit["url"]).path).name)
    return _cache(source, root, "raw", _safe(unit["key"]) + "." + unit["extension"])


def _file_relation(path: Path, origin: dict[str, Any], unit: dict[str, Any], spec: dict[str, Any] | None = None) -> tuple[str, Path | None]:
    """A DuckDB relation over a downloaded file; a zip's CSV member is extracted beside it (returned, to delete)."""
    if origin.get("format") == "fixed":
        return _fixed_relation(path, origin, spec or {})
    if origin.get("format") == "excel":
        extracted = _excel_to_parquet(path, origin.get("excel") or {}, unit)
        return f"read_parquet('{extracted.as_posix()}')", extracted
    if origin.get("format", "csv") == "parquet":
        return f"read_parquet('{path.as_posix()}')", None
    if origin.get("format") == "dbc":
        extracted = _dbc_to_parquet(path)
        return f"read_parquet('{extracted.as_posix()}')", extracted
    csv = origin.get("csv") or {}
    mixed = csv.get("encoding") == "mixed"
    source, extracted = path, None
    if path.suffix.lower() == ".zip" or mixed:
        opener: Any = path.open      # a zip names its member and opens it below
        name = path.name
        if path.suffix.lower() == ".zip":
            archive = ArchiveFile(path)
            members = [m for m in archive.names() if m.lower().endswith((".csv", ".txt"))]
            if csv.get("member"):         # the zip holds more than one table (INEP's: the schools and a supplement): the one named
                wanted = str(csv["member"]).format(year=unit.get("year")).lower()
                members = [m for m in members if m.lower().endswith(wanted)]
            if len(members) != 1:
                raise ValueError(f"{path.name}: expected one CSV member, found {members}")
            name = Path(members[0]).name

            def open_member(mode="rb", archive=archive, member=members[0]):
                return archive.open(member)

            opener = open_member
        extracted = path.with_name(name + (".utf8.csv" if mixed else ""))
        with opener("rb") as src, extracted.open("wb") as dst:
            if mixed:
                _transcode_mixed(src, dst)
            else:
                while chunk := src.read(1 << 24):
                    dst.write(chunk)
        source = extracted
    encoding = "utf-8" if mixed else {"latin1": "latin-1", "latin-1": "latin-1", "utf8": "utf-8", "utf-8": "utf-8"}.get(
        csv.get("encoding", "utf8"), csv.get("encoding"))
    return (f"read_csv('{source.as_posix()}', all_varchar=true, header=true, delim='{csv.get('sep', ',')}', quote='\"', "
            f"encoding='{encoding}', null_padding=true{', parallel=false' if csv.get('multiline') else ''})"), extracted


def _tabnet_csv(origin: dict[str, Any], unit: dict[str, Any], destination: Path) -> Path:
    """One TabNet table, written as the CSV a unit lands from (a ``tabnet`` origin: ``contents`` {option value: column}, the
    ``row`` classification, optionally ``row_label`` {code, name} naming the two columns a row label such as "120001 Acrelândia"
    is cut into).

    The header TabNet answers is compared with the contents asked for, in order: a base that renames a content or answers in
    another order must not shift the values into the wrong columns. The ``total_row`` is not a record and is dropped, but it
    is the independent count: each of ``check_total`` (the additive contents) must sum over the rows to its value, or no
    unit is written (a record lost between the table and the file). A table with no rows (a state-year that holds none) is
    a recorded gap (`SourceAbsent`), not an empty unit. Rows are those TabNet lists: a place that did not report is absent
    (the form's "show zero rows" option is left off), never a zero."""
    import csv

    from .sources.tabnet import prn

    contents = origin["contents"]
    fields = [("Linha", origin["row"]), ("Coluna", origin.get("column", "--Não-Ativa--")),
              *(("Incremento", c) for c in contents), ("Arquivos", unit["table"])]
    try:
        table = prn(unit["definition"], fields, base=origin["base"])
    except RuntimeError as exc:
        raise SourceAbsent(unit["url"], 204, str(exc)) from exc

    def clean(text: str) -> str:
        return re.sub(r"[\s_]+", " ", text).strip()

    header, body = table[0], table[1:]
    if [clean(h) for h in header] != [clean(origin["row"]), *(clean(c) for c in contents)]:
        raise ValueError(f"{unit['key']}: TabNet answered the columns {header}, not those asked for ({list(contents)})")
    total_label = origin.get("total_row", "Total")
    total = next((r for r in body if r[0] == total_label), None)
    records = [r for r in body if r[0] != total_label]
    if not records:
        raise SourceAbsent(unit["url"], 204, "TabNet answered a table of no rows")
    if {len(r) for r in records} != {len(header)}:
        raise ValueError(f"{unit['key']}: TabNet rows of unequal width: {sorted({len(r) for r in records})} for {len(header)} columns")
    names = list(contents.values())

    def figure(cell: str) -> float:
        return float(cell.replace(",", ".")) if re.fullmatch(r"-?[0-9]+(,[0-9]+)?", cell) else 0.0

    for name in origin.get("check_total") or []:
        at = names.index(name) + 1
        got = sum(figure(r[at]) for r in records)
        if total is None or abs(got - figure(total[at])) > 0.01 * len(records):
            raise ValueError(f"{unit['key']}: the rows' {name} sum to {got:,.2f}, TabNet's {total_label} row says "
                             f"{total[at] if total else 'nothing'}: records were lost")
    label = origin.get("row_label") or {}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf8", newline="") as handle:
        out = csv.writer(handle, delimiter=";", lineterminator="\n")
        axes = unit.get("axes") or {}
        out.writerow([*(a.upper() for a in axes), *([label["code"], label["name"]] if label else [origin["row"]]), *names])
        for r in records:
            code, _, name = r[0].partition(" ")
            out.writerow([*axes.values(), *([code, name] if label else [r[0]]), *r[1:]])
    return destination


def _posted(origin: dict[str, Any], unit: dict[str, Any], destination: Path) -> Path:
    """A file a server builds on request (``origin.post`` {json: the body, its strings formatted with the unit's ``year``
    and ``across`` values}): the FNS's consolidated transfers of a state and year are a POST of {"ano", "sgUf"} answered
    with a workbook. The answer is held in memory (a state-year is a few MB) and written whole; a page in place of the
    file is refused below like any download's."""
    from .transport import request

    def filled(value: Any) -> Any:
        if isinstance(value, str):
            return value.format(year=unit.get("year"), **(unit.get("axes") or {}))
        return value

    body = {k: filled(v) for k, v in (origin["post"].get("json") or {}).items()}
    for _attempt in range(3):
        answer = request(unit["url"], method="POST", content=json.dumps(body).encode(),
                         headers={"Content-Type": "application/json", "Accept": "*/*"},
                         timeout=float(origin["post"].get("timeout", 600)))
        if answer.content and _whole(answer.content, unit["url"], origin.get("format")):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(answer.content)
            return destination
    # an empty, broken or foreign body three times (the FNS answered workbooks that failed their CRC with two requests at
    # once, and once a body that was no workbook at all, 2026-11-28): a recorded gap, not a file
    raise SourceAbsent(unit["url"], 204, f"no whole answer to {body} in three tries")


def _whole(data: bytes, url: str, fmt: str | None = None) -> bool:
    """Whether a body is what was asked for: of the declared ``fmt`` where the format has a signature (``excel``: a
    workbook, `spreadsheet.is_workbook`), and, if an archive (an xlsx is a zip), one that opens with every member reading
    back with its checksum. Any other body is taken as it is."""
    from .decode.archives import Archive, detect_container
    from .decode.spreadsheet import is_workbook

    if fmt == "excel" and not is_workbook(data):
        return False
    if detect_container(data) is None:
        return True
    try:
        with Archive(data, path=url) as archive:
            for member in archive.members():
                archive.read(member.name)
    except Exception:  # noqa: BLE001 - a body that does not read back whole is retried, whatever the reader raised
        return False
    return True


def _land_unit(settings: Any, source: str, spec: dict[str, Any], unit: dict[str, Any], refresh: bool,
               fetch: bool = True) -> dict[str, Any]:
    root = settings.root
    unit["fingerprint"] = _fingerprint(spec, unit)
    side = _sidecar(source, root, unit["key"])
    known = None if refresh else _read_sidecar(side)
    if known is not None and _current(side, known, spec, unit):
        return {**known["stats"], "cached": True}
    if not refresh:
        # a unit the declaration now reads differently, whose records are in the lake with every value as filed: derived
        # again from them, nothing downloaded (SNGPC's 94 months and SISAGUA's control files after the month fix, 2026-10-24)
        held = _held_records(settings, spec, unit)
        if isinstance(held, tuple):
            return _granted(_grant_gb(cells=held[2] * len(held[3])),
                            lambda gb: _reland(settings, source, spec, unit, side, held, memory_gb=gb))
    declined = held if not refresh and isinstance(held, str) else None      # held, and not derivable from what is held
    if not fetch:
        return {"not_held": True, "url": unit["url"], **({"held_not_derivable": declined} if declined else {})}
    origin = _origin(spec)
    target = _raw_path(source, root, origin, unit)
    raw = (_tabnet_csv(origin, unit, target) if origin.get("kind") == "tabnet" else _posted(origin, unit, target)
           if origin.get("post") else download(unit["url"], target))
    counted = origin.get("format", "csv") == "csv"
    if counted and raw.suffix.lower() != ".zip":
        with raw.open("rb") as handle:
            head = handle.read(120)
        if head.lstrip()[:1] == b"<":         # a firewall's page answered with status 200 (MIDR's): not the file, and not kept
            raw.unlink()
            raise ValueError(f"{unit['url']} answered a page, not the file: {head!r}")
    def read(memory_gb: float) -> dict[str, Any]:
        # the landing under its grant of memory (`_granted`): the file stays for a second reading with the whole share
        extracted: Path | None = None
        con = _duck(settings, spec, memory_gb)

        def land(relation: str, extracted: Path | None) -> dict[str, Any]:
            # The independent count: the file's own lines less the header. DuckDB's strict_mode=false dropped 4,007 of SISAGUA
            # 2019's 2,844,261 rows without an error (2026-10-10); a record the reader loses is a recorded gap. It is checked
            # before the swap (`_land`), so a unit that lost records is never registered.
            path = extracted or raw
            csv = origin.get("csv") or {}
            expected: int | None = None
            found: dict[str, Any] = {}
            if origin.get("format") == "fixed":
                # the records are the lines of the declared width (`_fixed_relation` checked it): the file's own count is the figure
                lines = _lines(path)
                expected, found = lines, {"file_lines": lines, "rows_equal_lines": True}
            elif counted and csv.get("multiline"):
                # a field holds line breaks (free text in quotes): the lines are not the records, a second parser counts them
                expected = _records(path, csv, transcoded=path.name.endswith(".utf8.csv"))
                found = {"file_records": expected, "rows_equal_lines": True}
            elif counted:
                lines = _lines(path)
                expected, found = lines - 1, {"file_lines": lines, "rows_equal_lines": True}
            if unit.get("total_check"):
                found["total_check"] = unit["total_check"]
            if unit.get("realigned"):
                found["realigned"] = unit["realigned"]
            return {**_land(settings, source, spec, unit, con, relation, datetime.now(UTC).date().isoformat(), sidecar=side, expect_rows=expected), **found}

        try:
            relation, extracted = _file_relation(raw, origin, unit, spec)
            unit["size"] = raw.stat().st_size
            try:
                stats = land(relation, extracted)
            except Exception as exc:
                # a month published in another encoding than the source declares (SNGPC's latin-1 files hold UTF-8 months
                # among 2014-2018's, 2026-10-11): read as mixed, each line's valid UTF-8 kept and stray bytes as cp1252
                csv = origin.get("csv") or {}
                if isinstance(exc, _LostRecords) or not counted or csv.get("encoding") == "mixed" or "encoded" not in str(exc):
                    raise
                if extracted is not None and extracted.is_file():
                    extracted.unlink()
                relation, extracted = _file_relation(raw, {**origin, "csv": {**csv, "encoding": "mixed"}}, unit, spec)
                stats = land(relation, extracted)
                stats["encoding"] = f"mixed (the declared {csv.get('encoding')} failed: {str(exc).splitlines()[0][:120]})"
        finally:
            con.close()
            if extracted is not None and extracted.is_file():
                extracted.unlink()
        return stats

    try:
        stats = _granted(_grant_gb(file_bytes=raw.stat().st_size), read)
    finally:
        if not origin.get("keep") and raw.is_file():
            raw.unlink()
    side.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic({"fingerprint": unit["fingerprint"], "stats": stats}, side)
    # a unit the lake held, replaced by the source's file of today: said in this run's answer, not kept in the sidecar
    return {**stats, **({"replaced_held": declined} if declined else {})}


def _held_records(settings: Any, spec: dict[str, Any], unit: dict[str, Any]) -> tuple[list[str], str, int, list[str]] | str | None:
    """The unit's records in the lake, when they can stand for its file: every part read from the unit's own path on one
    day, holding every declared column's value as filed (the column itself, or its `__RAW` beside a typed or rewritten
    one). Returns (parts, read day, rows, the columns as filed); None for a unit the lake does not hold; and, for one it
    holds that cannot stand for its file (landed from another file, or before a column was declared), the reason in words:
    such a unit is read from the source again, and the run says so (`build_source`'s ``landed``)."""

    system, series = str(spec["system"]), str(spec["series"])
    found_parts = unit_parts(settings.lake_dir, f"{_safe(system.upper())}_{_safe(series.upper())}_*", _safe(unit["key"]))
    if not found_parts:
        return None
    # A landing keeps a unit in one family (`_land` removes its parts from the others), so parts in two families are a
    # stale copy: only the family written last stands for the unit. Reading both landed FA-HUM's 2,912 records twice
    # (2026-10-24).
    by_family: dict[Path, list[Path]] = {}
    for f in found_parts:
        by_family.setdefault(f.parents[3], []).append(f)
    newest = max(by_family, key=lambda fam: max(p.stat().st_mtime for p in by_family[fam]))
    parts = sorted(str(f) for f in by_family[newest])
    con = duck_connect(memory_gb=1)
    try:
        relation = f"read_parquet({parts!r}, hive_partitioning=false, union_by_name=true)"
        names = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {relation}").fetchall()]
        if "_SOURCE_PATH" not in names or "_READ_ON" not in names:
            return "its parts carry no source path or read day (landed before they were kept)"
        found = con.execute(f"SELECT DISTINCT _SOURCE_PATH, _READ_ON FROM {relation}").fetchall()
        if len(found) != 1 or found[0][0] != unit["path"]:
            return f"its parts were read from {sorted({str(f[0]) for f in found})[:2]} on {len(found)} occasions, not once from {unit['path']}"
        rows = con.execute(f"SELECT count(*) FROM {relation}").fetchone()[0]  # type: ignore[index]  # duckdb stub: fetchone is Optional; an aggregate returns one row
    finally:
        con.close()
    filed = [n for n in names if not n.startswith("_") and not n.endswith(("__RAW", "__FLAG"))]
    declared = [c.upper() for c, d in (spec.get("columns") or {}).items() if not (d or {}).get("optional")]
    if any(c not in filed for c in declared):
        return f"its parts lack declared columns as filed: {[c for c in declared if c not in filed][:6]}"
    return parts, str(found[0][1]), int(rows), [f"{n}__RAW" if f"{n}__RAW" in names else n for n in filed]


def _reland(settings: Any, source: str, spec: dict[str, Any], unit: dict[str, Any], side: Path,
            held: tuple[list[str], str, int, list[str]], memory_gb: float | None = None) -> dict[str, Any]:
    """Land a unit again from its own records (`_held_records`): their values as filed, under their own names, through the
    declaration as it stands, replacing the unit's parts (`_land`) only when every record came back."""
    parts, read_on, rows, columns = held
    con = _duck(settings, spec, memory_gb)
    copy = Path(settings.work_dir) / "intake" / f"reland-{_safe(source)}-{_safe(unit['key'])}.parquet"
    copy.parent.mkdir(parents=True, exist_ok=True)
    try:
        # copied out first: the swap removes the parts this read would otherwise still hold open. A value as filed that the
        # landing left to its render (`raw_text`) is given back from the typed value first.
        import pyarrow.parquet as pq

        from .raw_text import render_sql, renders_of

        renders = renders_of(pq.read_schema(parts[0]).metadata)

        def filed(c: str) -> str:
            base = c.removesuffix("__RAW")
            if c.endswith("__RAW") and base in renders:
                return f"coalesce({_ident(c)}, {render_sql(renders[base]['render'], _ident(base), renders[base]['type'])})"
            return _ident(c)

        select = ", ".join(f"{filed(c)} AS {_ident(c.removesuffix('__RAW'))}" for c in columns)
        con.execute(f"COPY (SELECT {select} FROM read_parquet({parts!r}, hive_partitioning=false, union_by_name=true)) "
                    f"TO '{copy.as_posix()}' (FORMAT parquet)")
        stats = _land(settings, source, spec, unit, con, f"read_parquet('{copy.as_posix()}')", read_on, sidecar=side,
                      expect_rows=rows)
    finally:
        con.close()
        copy.unlink(missing_ok=True)
    stats["relanded_from_lake"] = True
    side.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic({"fingerprint": unit["fingerprint"], "stats": stats}, side)
    return stats


def _records(path: Path, csv: dict[str, Any], transcoded: bool = False) -> int:
    """The records of a CSV file whose fields may hold line breaks, counted by a second parser (pyarrow's, which reads the
    quoted breaks as part of the value): every row after the header, a row with the wrong number of fields included."""
    import csv as csvmodule

    import pyarrow.csv as pcsv

    sep = csv.get("sep", ",")
    encoding = "utf8" if transcoded or csv.get("encoding") == "mixed" else csv.get("encoding", "utf8")
    with path.open("rb") as handle:
        header = next(csvmodule.reader([handle.readline().decode("utf-8" if encoding == "utf8" else encoding, "replace")], delimiter=sep))
    skipped = 0

    def count_invalid(row: Any) -> str:
        nonlocal skipped
        skipped += 1
        return "skip"

    reader = pcsv.open_csv(
        path, read_options=pcsv.ReadOptions(encoding=encoding, skip_rows=1, column_names=[f"c{i}" for i in range(len(header))], block_size=1 << 26),
        parse_options=pcsv.ParseOptions(delimiter=sep, newlines_in_values=True, invalid_row_handler=count_invalid),
        convert_options=pcsv.ConvertOptions(include_columns=["c0"], column_types={"c0": pa.string()}))
    return sum(batch.num_rows for batch in reader) + skipped


def _lines(path: Path) -> int:
    """The newlines of a file (its records plus the header, where no field holds a line break), counted in blocks."""
    n = 0
    with path.open("rb") as f:
        while block := f.read(1 << 24):
            n += block.count(b"\n")
    return n


def _api_units(origin: dict[str, Any]) -> Iterator[tuple[str, str, Any, dict[str, str]]]:
    """The units a bulk API read is cut into, lazily: (key, path, reader, axes), the reader returning (rows, unstable,
    complete), the axes the unit's ``across`` values (empty for a partition or an offset piece), which place it (`_place`).
    With a declared ``partition`` a unit is one value of its first parameter (a state), read to the end by `_complete`
    (always complete; ``unstable`` names the filters that could only be paged), because offset paging of a table that applies
    its limit before de-duplication loses rows (the health-region list returned 4,870 of 5,571 municipalities unfiltered, all
    of them by state); otherwise a unit is `PIECE_PAGES` pages of offsets, complete when it holds all of them and nothing
    can be added to it later (its last page is full, or a page follows), incomplete when the answer ended inside it or at
    its short last page (the endpoint may grow)."""
    base, endpoint = origin["base"].rstrip("/"), origin["endpoint"]
    size = _paging(origin)["size"]
    if origin.get("across"):
        # one unit per combination of the `across` axes (a year and a state), each read as one request per value of its
        # `each` levels (every municipality of the state): an API that answers one entity's whole table per request
        # (SIOPS's spending by subfunction: /despesas-por-subfuncao/{uf}/{municipio}/{ano}/{periodo})
        axes = {axis: _axis_values(values) for axis, values in origin["across"].items()}
        for combination in itertools.product(*axes.values()):
            fixed = dict(zip(axes, map(str, combination), strict=True))

            def read_across(fixed: dict[str, str] = fixed) -> tuple[list[dict], list[str], bool]:
                return _requested(origin, fixed), [], True
            yield f"api-{'-'.join(fixed.values())}", f"{base}{endpoint.format_map(_Partial(fixed))}", read_across, fixed
        return
    if origin.get("partition"):
        level, rest = origin["partition"][0], origin["partition"][1:]
        for value in _partition_values(level, {}):
            def read_partition(value: str = value) -> tuple[list[dict], list[str], bool]:
                unstable: list[str] = []
                return _complete(origin, endpoint, {level["param"]: value}, rest, unstable), unstable, True
            yield f"api-{level['param']}={value}", f"{base}{endpoint}?{level['param']}={value}", read_partition, {}
        return
    start = 0
    while True:
        def read(start: int = start) -> tuple[list[dict], list[str], bool]:
            rows: list[dict] = []
            pages = _pages(origin, endpoint, origin.get("params") or {}, start)
            for count, page in enumerate(pages, 1):
                rows += page
                if count == PIECE_PAGES:
                    # all of the unit's pages were read; it is final if its last page is full (a growing table appends
                    # beyond it) or another page follows (a short page inside the table: the limit applies before de-duplication)
                    final = len(page) >= size or next(pages, None) is not None
                    return (_detailed(origin, rows) if origin.get("detail") else rows), [], final
            return (_detailed(origin, rows) if origin.get("detail") else rows), [], False
        yield f"api-{start:010d}", f"{base}{endpoint}?offset={start}&pages={PIECE_PAGES}", read, {}
        start += size * PIECE_PAGES


class _Partial(dict):
    """A ``format_map`` mapping that leaves a placeholder it does not know as written (a unit's URL before its `each` values)."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _requested(origin: dict[str, Any], fixed: dict[str, str]) -> list[dict]:
    """Every row of a unit of an ``across`` API origin: one request per combination of its `each` levels (each level a
    partition level, `within` naming the axis that bounds it: the municipalities of the unit's state), the endpoint's
    ``{placeholders}`` filled from the unit's axes and the level's values, the rest sent as query parameters. An answer
    that is a list is the rows (``paging.rows`` names the key of one that is an object); an empty list is an entity with
    nothing declared (absent, not zero); a 4xx is the same, an entity the server does not hold. Requests run ``workers`` at once."""
    from concurrent.futures import ThreadPoolExecutor

    combos = [dict(fixed)]
    for level in origin.get("each") or []:
        combos = [{**c, level["param"]: v} for c in combos
                  for v in (_listed_values(level, c) if level.get("source") else _partition_values(level, c))]
    base, endpoint = origin["base"].rstrip("/"), origin["endpoint"]
    paging = origin.get("paging") or {}
    key = paging.get("rows")

    def one(params: dict[str, str]) -> list[dict]:
        # fixed query parameters (`params`), and those a unit's axis values set (`params_when`: SICONFI names the DCA's
        # annex "Anexo I-E" in 2013 and "DCA-Anexo I-E" after)
        extra = dict(origin.get("params") or {})
        for rule in origin.get("params_when") or []:
            if all(str(params.get(k)) == str(v) for k, v in rule["if"].items()):
                extra.update(rule["set"])
        query = {**extra, **{k: v for k, v in params.items() if "{" + k + "}" not in endpoint}}
        url = base + endpoint.format(**params)
        try:
            # a server that throttles (SICONFI's 429 under eight requests at once) is waited out longer than a page read
            answer = get_json(url, query or None, retries=10)
        except SourceAbsent:
            return []
        if isinstance(answer, list):
            return answer
        rows = rows_of(answer, cast(str, key), url)
        if paging.get("more") and answer.get(paging["more"]):
            # one entity's table is one page here; a longer one must not end silently at its first page
            raise ValueError(f"{url} {query}: the answer says {paging['more']} after {len(rows)} rows")
        return rows

    with ThreadPoolExecutor(int(origin.get("workers") or 8)) as pool:
        return [row for rows in pool.map(one, combos) for row in rows]


def _is_complete(known: dict[str, Any], capacity: int | None) -> bool:
    """Whether a unit's sidecar says the unit held everything its range holds. A sidecar written before the flag existed is
    read by its rows: an offset unit short of a full piece may be the end of a table that has grown since."""
    if "complete" in known:
        return bool(known["complete"])
    return capacity is None or known["stats"].get("rows", 0) >= capacity


def _land_api(settings: Any, source: str, spec: dict[str, Any], refresh: bool) -> dict[str, Any]:
    """A bulk read of an API endpoint, landed unit by unit: an interrupted read resumes at its last unit. A unit that ended
    short of its range is *incomplete* and read again on every run (the endpoint may have grown since), unless the origin
    declares ``static: true``; the units whose filters could only be paged are listed under ``unstable``."""
    origin = _origin(spec)
    total: dict[str, Any] = {"rows": 0, "undated": 0, "unplaced": 0, "unallocated": 0, "units": 0, "incomplete": [], "unstable": [],
                             "empty_answers": []}
    capacity = None if origin.get("partition") or origin.get("across") else _paging(origin)["size"] * PIECE_PAGES
    static = bool(origin.get("static"))
    # A table without a period of its own (a reference, a current state) stands for the year it was read.
    year = datetime.now(UTC).year if (spec.get("period") or {}).get("type", "file") == "file" else None
    for key, path, read, axes in _api_units(origin):
        # the unit's `across` values place it as a file unit's do (`_place`); not in its fingerprint, so a unit landed
        # before is moved (`_relocate`), not read again
        unit = {"key": key, "year": year, "extension": "json", "size": 0, "path": path, "axes": axes}
        unit["fingerprint"] = _fingerprint(spec, unit)
        side = _sidecar(source, settings.root, key)
        previous = _read_sidecar(side)
        known = None if refresh else previous
        if known and _current(side, known, spec, unit) and (static or _is_complete(known, capacity)):
            stats, complete = known["stats"], _is_complete(known, capacity)
        else:
            rows, unstable, complete = read()
            if not rows and previous and previous["stats"].get("rows", 0) > 0:
                # an empty answer where the unit held rows is an anomaly (a gateway that answers empty under load), not a
                # table that emptied: the unit keeps what it holds, its note stays as it was, and the report says so
                stats, complete = previous["stats"], _is_complete(previous, capacity)
                total["empty_answers"].append(key)
            else:
                if rows:
                    con = _duck(settings, spec)
                    try:
                        con.register("api_piece", _as_strings(rows))
                        stats = _land(settings, source, spec, unit, con, "api_piece", datetime.now(UTC).date().isoformat(), sidecar=side)
                    finally:
                        con.close()
                else:
                    stats = {"rows": 0, "undated": 0, "unplaced": 0, "unallocated": 0}
                if unstable:
                    stats["unstable"] = unstable
                side.parent.mkdir(parents=True, exist_ok=True)
                write_json_atomic({"fingerprint": unit["fingerprint"], "stats": stats, "complete": complete}, side)
        for k in ("rows", "undated", "unplaced", "unallocated"):
            total[k] += stats.get(k, 0)
        total["units"] += 1
        total["unstable"] += stats.get("unstable", [])
        if not complete:
            total["incomplete"].append(key)
        # an empty unit, or one the answer ended inside, is the end of an offset read
        if not origin.get("partition") and not origin.get("across") and (stats.get("rows", 0) == 0 or not complete):
            return total
    return total


def land_snapshot(source: str, table: pa.Table, label: str, read_on: str, root: str | Path | None = None) -> dict[str, Any]:
    """Land a fresh read of a current-state endpoint in the lake as records dated by their read day (``_READ_ON``), so the
    history accrues from the first read; the unit is the slice's name and the day."""
    settings = _settings(root)
    spec = declared_sources()[source]
    unit = {"key": f"{label}@{read_on}", "year": None, "extension": "json", "size": table.nbytes,
            "path": f"{url(source)}?slice={label}&read={read_on}"}
    unit["fingerprint"] = _fingerprint(spec, unit)
    con = _duck(settings, spec)
    try:
        con.register("snapshot", _as_strings(table.to_pylist()))
        return _land(settings, source, spec, unit, con, "snapshot", read_on)
    finally:
        con.close()


# --- the fields --------------------------------------------------------------------------------------------------------

#: How long a landing's working file must lie untouched before it is taken as left by a process that died.
LEFTOVER_SECONDS = 24 * 3600


def _sweep_leftovers(settings: Any, source: str, spec: dict[str, Any]) -> dict[str, int]:
    """Remove what a landing killed before its cleanup left: staged parts and re-land copies under ``<work>/intake``, and
    the source's downloaded and extracted files (``raw/``, unless the declaration keeps them), untouched for a day. A
    landing removes its own on success and on failure (`_land_unit`, `_land`); an interrupted one could not (3.2 GB of
    extracted SISAGUA CSVs lay in the work directory for six weeks, 2026-11-22). A day spares a running landing, which
    touches its files, and a partial download the next run resumes."""
    import time

    cutoff = time.time() - LEFTOVER_SECONDS
    out = {"removed": 0, "bytes": 0}
    places = [Path(settings.work_dir) / "intake"]
    if not _origin(spec).get("keep"):
        places.append(_cache(source, settings.root, "raw"))
    for place in places:
        if not place.is_dir():
            continue
        for entry in place.iterdir():
            try:
                files = [entry] if entry.is_file() else [f for f in entry.rglob("*") if f.is_file()]
                newest = max([entry.stat().st_mtime, *(f.stat().st_mtime for f in files)])
                if newest >= cutoff:
                    continue
                size = sum(f.stat().st_size for f in files)
                if entry.is_file():
                    entry.unlink()
                else:
                    shutil.rmtree(entry)
            except OSError:                          # held open or already gone: the next landing tries again
                continue
            out["removed"] += 1
            out["bytes"] += size
    return out


#: Units of one file source in flight at the start (`build_source`); `concurrency.adaptive_map` moves it by the rate.
INTAKE_WORKERS = 4


def build_source(settings: Any, source: str, names: list[str] | None = None, years: list[int] | None = None, refresh: bool = False,
                 fetch: bool = True, units: list[str] | None = None) -> dict[str, Any]:
    """Land a declared source's records in the lake and read its fields from them. Returns, per field, its rows, total and
    totals by year, and under ``units`` what each file or API unit held and what was left out of the fields and why.
    ``fetch=False`` downloads nothing: units whose records the lake holds are read again where the declaration changed,
    the others are reported ``not_held``. ``units`` names the files to land (a unit's key, or its last part: ``AC`` for
    ``2010-AC``), for a source too large to land whole at once."""
    spec = declared_sources()[source]
    _sweep_leftovers(settings, source, spec)
    if _origin(spec).get("on_request") and not years:
        raise ValueError(f"{source} is declared on request (too large to land whole): name the years to build")
    fields = [f for f in spec.get("fields") or {} if not names or f in names]
    report: dict[str, Any] = {"units": {}}
    # The catalog is opened for writing once before any unit lands: on a fresh home the first opening installs the seed,
    # turns on WAL and migrates, and two units registering at once raced it. One of them failed with "database is
    # locked" or "attempt to write a readonly database" after its parts had moved in, leaving them unlisted with no
    # sidecar (2 of 8 and 1 of 8 fresh-home landings of SIOPS-MUNICIPAL 2020 AL+SE, 2026-12-06).
    CatalogStore(settings.catalog_path).close()
    # units held under another place than their own (landed before units were placed by state) move first: a unit
    # landed now under its state beside them under `uf=BR` would leave the year two readings of which one is dropped
    if (relocated := _relocate(settings, source, spec))["units"]:
        report["relocated"] = relocated
    if _origin(spec)["kind"] == "api":
        report["units"]["api"] = _land_api(settings, source, spec, refresh)
    else:
        absent: dict[str, SourceAbsent] = {}
        failed: dict[str, Exception] = {}
        from .concurrency import Pace, adaptive_map

        def land(unit: dict[str, Any]) -> tuple[str, dict[str, Any] | Exception]:
            try:
                return unit["key"], _land_unit(settings, source, spec, unit, refresh, fetch)
            except SourceAbsent as exc:            # a month not yet published: a recorded gap, not the end of the build
                return unit["key"], exc
            except MemoryError:
                raise                              # the machine's, not the unit's: stop before the next unit asks again
            except Exception as exc:  # noqa: BLE001 - one unit's failure is that unit's: the run goes on and reports it
                # Units are independent: one that fails (the FNS answered one request with a body that was no workbook,
                # 2026-11-28, and the whole run stopped with 300 units still to land) is reported under ``failed``
                # and, holding no sidecar, is landed by the next run; the others land meanwhile.
                return unit["key"], exc

        # Units of a file source are independent (each its own download, DuckDB connection and part files, named by the
        # unit's key) and land side by side, as many at once as the total rate keeps rising with (`concurrency`): one at a
        # time, ANS's 8,100 TISS hospital files waited on each other's landing, about 3 s a unit for a 340 KB file
        # (2026-11-21). A server that wants fewer says so and is answered by its own signals (`transport._backoff`).
        pace = Pace()
        # units completed a second: a source's files are of one kind, and their sizes are not listed before the download
        chosen = [u for u in _units(spec, years) if not units or u["key"] in units or u["key"].rsplit("-", 1)[-1] in units]
        if units and not chosen:
            raise ValueError(f"{source}: no unit named {units}; its units are {[u['key'] for u in _units(spec, years)][:40]}")
        # a source declares the most requests it takes at once (`origin.workers`: TabNet's CGI is one process per request)
        workers = int(_origin(spec).get("workers") or 24)
        for key, outcome in adaptive_map(land, chosen, start=min(INTAKE_WORKERS, workers), cap=workers, measure=lambda _out: 1,
                                         pace=pace):
            if isinstance(outcome, SourceAbsent):
                absent[key] = outcome
                report["units"][key] = {"absent": outcome.status, "url": outcome.url}
            elif isinstance(outcome, Exception):
                failed[key] = outcome
                report["units"][key] = {"failed": f"{type(outcome).__name__}: {outcome}"}
            else:
                report["units"][key] = outcome
        report["pace"] = pace.as_dict()
        if absent and len(absent) == len(report["units"]):
            first = next(iter(absent.values()))
            raise SourceAbsent(first.url, first.status, f"{source}: all {len(absent)} units are absent")
        report["absent"] = sorted(absent)
        if failed:
            if len(failed) == len(report["units"]):     # nothing landed: the failure is the run's, raised as it was
                raise next(iter(failed.values()))
            report["failed"] = {k: report["units"][k]["failed"] for k in sorted(failed)}
    # How this run landed each unit: `current` (as declared already, untouched), `from_lake` (derived again from its own
    # held records, nothing downloaded), `fetched` (read from the source), `not_held` (``fetch=False`` and nothing to
    # derive from), `absent` (the source does not publish it). A plain run of SNGPC's compounded sales meant to derive 34
    # held months again also downloaded the 69 declared months the home had never held, and its answer did not tell them
    # apart (2026-11-28). `replaced_held`: the fetched units the lake already held, with why they were not derivable.
    how = [("absent" if "absent" in u else "failed" if "failed" in u else "current" if u.get("cached") else "not_held" if u.get("not_held")
            else "from_lake" if u.get("relanded_from_lake") else "fetched") for k, u in report["units"].items() if k != "api"]
    if how:
        report["landed"] = {name: how.count(name) for name in ("current", "from_lake", "fetched", "not_held", "absent", "failed")
                            if name in how}
        replaced = {k: u["replaced_held"] for k, u in report["units"].items() if u.get("replaced_held")}
        if replaced:
            report["replaced_held"] = replaced
    for k in ("rows", "undated", "unplaced", "unallocated"):
        report[k] = sum(u.get(k, 0) for u in report["units"].values())
    unparsed: dict[str, int] = {}
    for unit_stats in report["units"].values():
        for column, n in (unit_stats.get("unparsed") or {}).items():
            unparsed[column] = unparsed.get(column, 0) + n
    if unparsed:
        report["unparsed"] = unparsed
    # Every intake field is a records cube or a view of the landed records (ADR-0217): building it is reading it once
    # through `load_field`, which keeps the cube under lake/cubes by its data's fingerprint; nothing is copied to lake/fields.
    from .fields import (
        NoDataForYears,
        _years,
        declared_fields,
        intake_cube,
        load_field,
        margins_view,
        rows_view,
    )

    declared = declared_fields()
    for name in fields:
        if name not in declared or all(view(name, declared[name], settings) is None for view in (intake_cube, rows_view, margins_view)):
            raise ValueError(f"{source}.{name}: an intake field that is neither a records cube nor a view of the records")
        register = rows_view(name, declared[name], settings)
        if register is not None:
            # a register is a view of the landed records, never copied: there is nothing to build, and reading it whole would put
            # every record of the years in memory (ANS's itemised lines are 5.1 million rows for two states and two years)
            report[name] = {"rows": None if register["where"] else report["rows"], "view": True}
            continue
        # one year at a time, keeping only its row count and total: a field of 27 years of 7 million rows (ANS's quarterly
        # beneficiaries) held whole took 10.8 GB (2026-11-22); the cube of each year stays cached by its own request
        wanted = years or _years(str(declared[name].get("years") or ""))
        rows, total = 0, None
        plan = intake_cube(name, declared[name], settings)
        months = sorted(k for k in report["units"] if re.fullmatch(r"\d{6}", k) and int(k[:4]) in wanted)
        if plan is not None and plan["grain"] == "month" and months:
            # a month-grain source filed by month (ANS's quarters): the records cube of each month alone, so no more than one
            # month's cells (about 1.7 million rows) are ever held, whatever the span
            from .cubes import cube

            for key in months:
                part = cube(plan["source"], periods=[f"{key[:4]}-{key[4:]}"], grain="month", by=[c for c, _ in plan["strata"]],
                            where=plan["where"], measure=plan["measure"], labels=False, settings=settings)
                rows += part.num_rows
                total = (total or 0.0) + float(pc.sum(part.column("value")).as_py() or 0)
                del part
        else:
            # a declared year the landed records have nothing of is an empty year, said in the report: asked alone,
            # `load_field` refuses it (yellow fever's file has no case in 2012, inside its declared span)
            empty: list[int] = []
            for year in wanted:
                try:
                    table = load_field(name, years=[year], settings=settings)
                except NoDataForYears:
                    empty.append(year)
                    continue
                rows += table.num_rows
                if "value" in table.column_names:
                    total = (total or 0.0) + float(pc.sum(table.column("value")).as_py() or 0)
                del table
        report[name] = {"rows": rows, "total": total, "cube": True}
        if not (plan is not None and plan["grain"] == "month" and months) and empty:
            report[name]["empty_years"] = empty
    return report


# --- the check -------------------------------------------------------------------------------------------------------

def _stream_batches(path: Path, origin: dict[str, Any], columns: list[str]) -> Iterator[pa.Table]:
    """The given columns of a file as string tables, batch by batch (a zip's CSV members are read in place, a parquet by row
    group). A column the file lacks raises (a missing column must never look like an empty one)."""
    import pyarrow.csv as pcsv

    if origin.get("format", "csv") == "parquet":
        reader = pq.ParquetFile(path)
        names = {n.lower(): n for n in reader.schema_arrow.names}
        missing = [c for c in columns if c.lower() not in names]
        if missing:
            raise KeyError(f"{path.name}: columns absent: {missing}")
        for batch in reader.iter_batches(columns=[names[c.lower()] for c in columns], batch_size=1 << 18):
            table = pa.Table.from_batches([batch])
            yield pa.table({c: pc.cast(table.column(names[c.lower()]), pa.string()) for c in columns})
        return
    csv = origin.get("csv") or {}

    def read(handle: Any) -> Iterator[pa.Table]:
        reader = pcsv.open_csv(handle, read_options=pcsv.ReadOptions(encoding=csv.get("encoding", "utf8"), block_size=1 << 26),
                               parse_options=pcsv.ParseOptions(delimiter=csv.get("sep", ",")),
                               convert_options=pcsv.ConvertOptions(strings_can_be_null=True, null_values=[""]))
        names = {n.strip().lstrip("﻿").lower(): n for n in reader.schema.names}
        missing = [c for c in columns if c.lower() not in names]
        if missing:
            raise KeyError(f"{path.name}: columns absent: {missing}")
        while True:
            try:
                batch = reader.read_next_batch()
            except StopIteration:
                return
            table = pa.Table.from_batches([batch])
            yield pa.table({c: pc.cast(table.column(names[c.lower()]), pa.string()) for c in columns})

    if path.suffix == ".zip":
        with ArchiveFile(path) as archive:
            for member in [m for m in archive.names() if m.lower().endswith((".csv", ".txt"))]:
                with archive.open(member) as handle:
                    yield from read(handle)
    else:
        with path.open("rb") as handle:
            yield from read(handle)


def _clean(array: pa.ChunkedArray | pa.Array) -> pa.Array:
    out = pc.utf8_trim_whitespace(array)
    return pc.if_else(pc.equal(out, ""), pa.scalar(None, pa.string()), out)


def _profile(source: str, spec: dict[str, Any], which: str, columns: list[str], root: str | Path | None) -> tuple[pa.Table, int]:
    """The rows of an origin as (the given columns..., n): how many rows hold each combination of values, and the row total.
    A file is streamed (and deleted), an API read paged to its end; values are trimmed and a trailing ``.0`` dropped, so
    ``29`` and ``29.0`` are one value."""
    origin = _origin(spec, which)
    mapping = origin.get("map") or {}
    own = [mapping.get(c, c) for c in columns]
    parts: list[pa.Table] = []
    total = 0

    def add(batch: pa.Table) -> None:
        nonlocal total
        total += batch.num_rows
        clean = {c: pc.replace_substring_regex(_clean(batch.column(o)), r"\.0+$", "") for c, o in zip(columns, own, strict=True)}
        parts.append(pa.table(clean).group_by(columns).aggregate([([], "count_all")]))

    if origin["kind"] == "api":
        for page in _pages(origin, origin["endpoint"], origin.get("params") or {}):
            add(_as_strings(page, own))
    else:
        for entry in origin.get("files") or []:
            path = download(entry["url"], _cache(source, root, "raw", Path(urlsplit(entry["url"]).path).name))
            try:
                for batch in _stream_batches(path, origin, own):
                    add(batch)
            finally:
                path.unlink(missing_ok=True)
    grouped = pa.concat_tables(parts).group_by(columns).aggregate([("count_all", "sum")]).rename_columns([*columns, "n"])
    return grouped, total


def check_source(source: str, root: str | Path | None = None, columns: list[str] | None = None) -> dict[str, Any]:
    """The used origin against the declared ``compare`` origin, row for row: the row counts, and on the given columns (the
    place and period columns by default) the combinations of values that differ and by how many rows. The `compare` origin
    names its columns differently with ``map: {used column: its column}``. Equal counts alone prove little: DEMAS'
    yellow-fever cases hold the same rows as the Portal's file plus one copy of the first case."""
    spec = declared_sources()[source]
    if not spec.get("compare"):
        raise KeyError(f"{source}: no `compare` origin declared")
    place, period = spec.get("place") or {}, spec.get("period") or {}
    columns = columns or list(dict.fromkeys(c for c in [place.get("column"), place.get("uf"), period.get("column"), period.get("year"), period.get("month")] if c))
    mine, n_mine = _profile(source, spec, "origin", columns, root)
    other, n_other = _profile(source, spec, "compare", columns, root)
    joined = mine.join(other, keys=columns, join_type="full outer", left_suffix="_a", right_suffix="_b")
    a, b = pc.fill_null(joined.column("n_a"), 0), pc.fill_null(joined.column("n_b"), 0)
    differ = joined.filter(pc.not_equal(a, b))
    return {"rows_used": n_mine, "rows_compare": n_other, "columns": columns, "combinations_differing": differ.num_rows,
            "rows_in_excess_in_used": int(pc.sum(pc.max_element_wise(pc.subtract(a, b), 0)).as_py() or 0),
            "rows_in_excess_in_compare": int(pc.sum(pc.max_element_wise(pc.subtract(b, a), 0)).as_py() or 0),
            "examples": differ.slice(0, 5).to_pylist()}
