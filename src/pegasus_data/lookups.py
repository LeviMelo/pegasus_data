"""Code -> label lookups: the reference tables a rendered column is decoded with.

Split from ``view`` (2026-10-04): reading a codelist at its vintage, merging the
tables bound to a field in authority order, the hierarchy-aware maps (ICD-10,
SIGTAP, path tables), and applying a map to a column at exact width (§6.2).
Every map is cached per process and per table version; ``clear_lookup_caches``
is the one reset.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from ._bounded import Bounded
from .identifiers import LABEL_PREFIX
from .persist.decisions import (
    _UNRECORDED,
    borrowed_labels_allowed,
    collecting,
    historical_labels,
    note_borrowed,
    note_fallback,
    unrecorded,
)
from .persist.reference import CLASSIFICATIONS, read_reference_table, reference_vintage
from .semantics.curation import inline_codelist, inline_windows

# ------------------------------------------------------------------ labelling


def clear_lookup_caches() -> None:
    """Forget every code->label map derived from the lake's reference tables.

    The maps below are cached for the life of the process, which is only sound
    while the tables they were built from stand still. Anything that installs
    or rewrites ``lake/reference/`` -- the reference build stage, the first-use
    materialisation inside ``fetch``, a bundle unpacked mid-process -- must
    call this, or the process keeps labelling from the tables it saw first.
    """
    _cached_lookup_map.cache_clear()
    _cached_registry.cache_clear()
    _cached_contradictions.cache_clear()
    _cached_merged_lookup.cache_clear()
    _MAPS_BY_CONTENT.clear()
    _REGISTRIES_BY_CONTENT.clear()


@lru_cache(maxsize=4096)
def _safe_name(codelist: str) -> str:
    """The directory a codelist is written under (`persist.reference._SAFE`)."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", codelist)


@lru_cache(maxsize=4096)
def _is_registry(codelist: str) -> bool:
    from .registry import is_registry

    return is_registry(codelist)


#: The memo of the read in progress (`one_read`), None outside one. A ContextVar, as the reference decisions' collector
#: is (`persist.decisions.collecting`): one box per thread and task, alive for one read and dropped with it.
_READ: ContextVar[dict[tuple, Any] | None] = ContextVar("pegasus_one_read", default=None)


@contextmanager
def one_read() -> Iterator[None]:
    """One read's groups (a year's months, a request's generations) share what depends only on the reference tables'
    state and on a validity window (ADR-0097, ADR-0185): inside this block the tables' file times are read once and the
    month -> window answer of a table is computed once per month, so twelve months that one window answers do the
    filesystem and window work once and each month still gets its own window. A block inside another joins it. The
    memo dies with the block: a long-lived process sees the next read's tables as they are then."""
    if _READ.get() is not None:
        yield
        return
    token = _READ.set({})
    try:
        yield
    finally:
        _READ.reset(token)


def _reference_version(lake_root: Path, codelist: str, registries: Path | None = None) -> tuple[int, ...]:
    """What a reference table's content depends on, as file times.

    The lake's copy of the table and, for a registry, its cache files under ``registries`` (the root in use's). Shipped canonical tables change only with the
    package, so they need no stamp. NOT cached across reads: every map below is keyed on this stamp, and a stamp frozen at first use
    hid a reference rebuild by another process from a long-lived one (``serve/``) until restart, and kept a table
    absent at first use "absent" after it was written. It is one ``stat`` (a registry adds one directory scan), read once
    per read (`one_read`): a year of months asked it 2,867 times, 0.6 s of a 7-second warm read (2026-12-06).
    """
    memo = _READ.get()
    if memo is None:
        return _reference_version_now(lake_root, codelist, registries)
    key = ("version", str(lake_root), codelist, None if registries is None else str(registries))
    if key not in memo:
        memo[key] = _reference_version_now(lake_root, codelist, registries)
    return memo[key]


def _reference_version_now(lake_root: Path, codelist: str, registries: Path | None) -> tuple[int, ...]:
    stamps: list[int] = []
    try:
        stamps.append(os.stat(os.path.join(lake_root, "reference", _safe_name(codelist))).st_mtime_ns)
    except OSError:
        pass
    if registries is not None and _is_registry(codelist):
        try:
            from .registry import cache_files

            stamps.extend(p.stat().st_mtime_ns for p in cache_files(registries, codelist))
        except OSError:  # pragma: no cover - an unreadable home is not a cache key
            pass
    return tuple(stamps)


def _packed_codelists() -> frozenset[str]:
    """Every code list the shipped label pack holds, in any validity window: read once per pack file
    (`labelpack.pack_identity`), so a pack replaced in place is read again."""
    from .labelpack import pack_identity

    return _packed_codelists_of(pack_identity())


@lru_cache(maxsize=2)
def _packed_codelists_of(identity: tuple[str, int, int] | None) -> frozenset[str]:
    import pyarrow.parquet as pq

    if identity is None:
        return frozenset()
    column = pq.read_table(identity[0], columns=["codelist"]).column(0)
    return frozenset(str(v).upper() for v in pc.unique(column).to_pylist())


def _exists_anywhere(lake_root: Path, codelist: str, registries: Path | None = None) -> bool:
    """Does any version of this table exist, whatever the period asked?"""
    return codelist.upper() in _packed_codelists() or bool(_reference_version(lake_root, codelist, registries))


def _vintage_free(codelist: str) -> bool:
    """Is this table one version for every year?

    Canonical classifications, registries and curated inline codes are read
    before any vintage filter (``read_reference_table``), so asking for them
    per month only multiplied cache misses: 492 rebuilds in a year's query.
    """
    from .registry import is_registry

    name = codelist.upper()
    return (
        name in CLASSIFICATIONS or is_registry(name)
        or (inline_codelist(codelist) is not None and not inline_windows(codelist))
    )


def _vintage_of(
    lake_root: Path, codelist: str, system: str | None, year: int | None, competencia: int | None,
    code_width: int | None,
) -> tuple[int | None, int | None]:
    """The request that stands for ``year``/``competencia`` in everything derived from this table: none for a table
    that has no vintages, the first month answered by the same validity windows for one that has (every cache below
    is keyed by it, so a year of months is one entry per window, not one per month), and the decisions of the read
    (a window that does not cover the month, a borrowed copy) recorded for the month asked, on every call."""
    if _vintage_free(codelist):
        return None, None
    memo = _READ.get()
    if memo is None:
        return reference_vintage(lake_root, codelist, system=system, year=year, competencia=competencia,
                                 code_width=code_width)
    # Once per month and table in a read; the decisions the answer recorded (a window that does not cover the month, a
    # borrowed copy) are kept with it and recorded again on every call, for whatever render is collecting then. The
    # policies in force and whether recording is on are part of what the answer depends on.
    key = ("vintage", str(lake_root), codelist, system, year, competencia, code_width,
           borrowed_labels_allowed(), historical_labels(), _UNRECORDED.get())
    if key not in memo:
        with collecting() as made:
            answer = reference_vintage(lake_root, codelist, system=system, year=year, competencia=competencia,
                                       code_width=code_width)
        memo[key] = (answer, frozenset(made["borrowed"]), frozenset(made["fallback"]))
    answer, borrowed, fallback = memo[key]
    for item in borrowed:
        note_borrowed(*item)
    for item in fallback:
        note_fallback(*item)
    return answer


def _lookup_map(
    lake_root: Path,
    codelist: str,
    *,
    system: str | None,
    year: int | None,
    competencia: int | None = None,
    code_width: int | None,
    only: frozenset[str] | None = None,
    registries: Path | None = None,
) -> Mapping[str, str]:
    """``_lookup_map_uncached``, built once per process per table version and validity window.

    A year of monthly files renders as twelve groups, and each rebuilt the same
    maps: 7 of a 17-second one-month query was reading and re-reading reference
    tables (profiled 2026-09-29), the 692,004-row establishment registry among
    them. Callers only read the result.
    """
    year, competencia = _vintage_of(lake_root, codelist, system, year, competencia, code_width)
    return _lookup_map_at(
        lake_root, codelist, system=system, year=year, competencia=competencia, code_width=code_width, only=only,
        registries=registries,
    )


def _lookup_map_at(
    lake_root: Path,
    codelist: str,
    *,
    system: str | None,
    year: int | None,
    competencia: int | None,
    code_width: int | None,
    only: frozenset[str] | None,
    registries: Path | None,
) -> Mapping[str, str]:
    """:func:`_lookup_map` for a vintage already stood for by :func:`_vintage_of`."""
    version = _reference_version(Path(lake_root), codelist, registries)
    reg = None if registries is None else str(registries)
    if only is not None:
        # ``only``: the codes a column holds. A registry is cut to them, from
        # Arrow arrays cleaned once per table version, before any label
        # becomes a Python string.
        cleaned = _cached_registry(str(lake_root), reg, codelist, system, year, competencia, code_width, version)
        if cleaned is not None:
            return _code_map(*cleaned, only=only)
    return _cached_lookup_map(str(lake_root), reg, codelist, system, year, competencia, code_width, version)


@lru_cache(maxsize=256)
def _cached_lookup_map(
    lake_root: str, registries: str | None, codelist: str, system: str | None, year: int | None,
    competencia: int | None, code_width: int | None, version: tuple[int, ...],
) -> Mapping[str, str]:
    with unrecorded():      # the month here stands for its window; the month asked was judged by `_vintage_of`
        return _lookup_map_uncached(
            Path(lake_root), codelist, system=system, year=year, competencia=competencia, code_width=code_width,
            registries=None if registries is None else Path(registries),
        )


@lru_cache(maxsize=32)
def _cached_registry(
    lake_root: str, registries: str | None, codelist: str, system: str | None, year: int | None,
    competencia: int | None, code_width: int | None, version: tuple[int, ...],
) -> tuple[pa.Array, pa.Array, frozenset[int]] | None:
    """A registry's cleaned codes and labels, or None for a table small enough
    to become one dict (``REGISTRY_ROWS``)."""
    with unrecorded():
        table = read_reference_table(
            Path(lake_root), codelist, system=system, year=year, competencia=competencia, code_width=code_width,
            registries=registries,
        )
    if table.num_rows <= REGISTRY_ROWS:
        return None
    # Asked month by month, a registry is usually one table twelve times.
    key = (codelist, _content_digest(table))
    if key not in _REGISTRIES_BY_CONTENT:
        _REGISTRIES_BY_CONTENT[key] = _cleaned(table)
    return _REGISTRIES_BY_CONTENT[key]


_REGISTRIES_BY_CONTENT: Bounded[tuple[str, bytes], tuple[pa.Array, pa.Array, frozenset[int]]] = Bounded(16)


def _contradictions(
    lake_root: Path,
    codelist: str,
    *,
    system: str | None,
    year: int | None,
    competencia: int | None = None,
    code_width: int | None,
    registries: Path | None = None,
) -> Mapping[str, set[str]]:
    """``_contradictions_uncached``, cached like ``_lookup_map``."""
    year, competencia = _vintage_of(lake_root, codelist, system, year, competencia, code_width)
    return _cached_contradictions(
        str(lake_root), None if registries is None else str(registries), codelist, system, year, competencia,
        code_width, _reference_version(Path(lake_root), codelist, registries),
    )


@lru_cache(maxsize=256)
def _cached_contradictions(
    lake_root: str, registries: str | None, codelist: str, system: str | None, year: int | None,
    competencia: int | None, code_width: int | None, version: tuple[int, ...],
) -> Mapping[str, set[str]]:
    with unrecorded():
        return _contradictions_uncached(
            Path(lake_root), codelist, system=system, year=year, competencia=competencia, code_width=code_width,
            registries=None if registries is None else Path(registries),
        )


def _lookup_map_uncached(
    lake_root: Path,
    codelist: str,
    *,
    system: str | None,
    year: int | None,
    competencia: int | None = None,
    code_width: int | None,
    registries: Path | None = None,
) -> dict[str, str]:
    """``code -> label`` for one codelist at one vintage.

    Reads the *version-scoped* table: a 1995 admission decodes against the
    1992–1997 vintage, not against today's. Materialising the labels into the
    lake would have frozen one vintage's wording forever, which is why they are
    joined here instead.
    """
    table = read_reference_table(
        lake_root,
        codelist,
        system=system,
        year=year,
        competencia=competencia,
        code_width=code_width,
        registries=registries,
    )
    # A vintaged kit table asked for month by month is usually the same table
    # twelve times: built once per distinct content (ADR-0097).
    digest = _content_digest(table)
    known = _MAPS_BY_CONTENT.get((codelist, digest))
    if known is not None:
        return known
    built = _map_from_table(table)
    _MAPS_BY_CONTENT[(codelist, digest)] = built
    return built


#: ``(codelist, content digest) -> code -> label`` (see ``_lookup_map_uncached``).
_MAPS_BY_CONTENT: Bounded[tuple[str, bytes], dict[str, str]] = Bounded(512)

#: Above this many rows a table is cut to a column's own codes before it becomes
#: a dict. CADGERBR (692,004 establishments) cost 0.9 s of a 7-second query to
#: label a few dozen hospitals, 0.7 s of it turning Arrow strings into Python
#: ones (profiled 2026-10-04).
REGISTRY_ROWS = 100_000


def _content_digest(table: pa.Table) -> bytes:
    """A digest of a reference table's codes and labels, from Arrow's buffers."""
    import hashlib

    h = hashlib.blake2b(digest_size=16)
    for name in ("code", "label"):
        column = pc.cast(table.column(name), pa.string()).combine_chunks()
        h.update(str(len(column)).encode())
        for buffer in column.buffers():
            if buffer is not None:
                h.update(memoryview(buffer))
    return h.digest()


def _map_from_table(table: pa.Table) -> CodeMap:
    """``code -> label``: last line wins, and blank labels are dropped."""
    return _code_map(*_cleaned(table))


def _cleaned(table: pa.Table) -> tuple[pa.Array, pa.Array, frozenset[int]]:
    """A table's usable codes and labels, in order, and the code widths among them."""
    # Nulls and blanks are dropped in Arrow, before 700,000 registry rows
    # become Python strings; order is kept, so the dict below still lets the
    # last line win.
    codes = pc.cast(table.column("code"), pa.string())
    labels = pc.cast(table.column("label"), pa.string())
    # No CNPJ or CPF inside a label (ADR-0102): DATASUS's registry tables glue
    # them onto names, CPFs of sole practitioners among them.
    labels = pc.replace_substring_regex(labels, pattern=LABEL_PREFIX.pattern, replacement="")
    keep = pc.and_(
        pc.and_(pc.is_valid(codes), pc.is_valid(labels)),
        pc.not_equal(pc.utf8_trim_whitespace(labels), ""),
    )
    codes, labels = pc.filter(codes, keep), pc.filter(labels, keep)
    widths = frozenset(int(w) for w in pc.unique(pc.utf8_length(codes)).to_pylist() if w is not None)
    return codes, labels, widths


def _code_map(
    codes: pa.Array, labels: pa.Array, widths: frozenset[int], *, only: frozenset[str] | None = None,
) -> CodeMap:
    """The dict, cut to ``only`` when given. ``widths`` stay the whole table's,
    so the width check (§6.2) sees the table as it is."""
    if only is not None:
        wanted = pc.is_in(codes, value_set=pa.array(sorted(only), type=pa.string()))
        codes, labels = pc.filter(codes, wanted), pc.filter(labels, wanted)
    # Last write wins, matching .CNV semantics, where a later line deliberately
    # overrides an earlier one. A blank label is dropped rather than stored: an
    # empty string is not a translation, and offering one turns a labelled column
    # into a column of nothing while still reporting that it was labelled. This
    # is how CADMUN behaved — a DBF lookup that picked OBSERV as its label
    # column, which is blank for 5,517 of its 5,579 rows.
    built = CodeMap(zip(codes.to_pylist(), labels.to_pylist(), strict=True))
    built.widths = widths
    return built


def _single_lookup(
    lake_root: Path,
    codelist: str,
    system: str | None,
    year: int | None,
    code_width: int | None,
    competencia: int | None = None,
    registries: Path | None = None,
) -> Mapping[str, str] | None:
    """One codelist's ``code -> label``, or ``None`` if it is not materialised.

    Separate from :func:`_lookup_map` only so a missing table is a *candidate
    that loses* rather than an exception the chooser has to catch per call.
    """
    try:
        return _lookup_map(
            lake_root,
            codelist,
            system=system,
            year=year,
            competencia=competencia,
            code_width=code_width,
            registries=registries,
        )
    except (FileNotFoundError, OSError):
        return None


# Same contract as _lookup_map: cached, and the returned mapping is shared.
def _contradictions_uncached(
    lake_root: Path,
    codelist: str,
    *,
    system: str | None,
    year: int | None,
    competencia: int | None = None,
    code_width: int | None,
    registries: Path | None = None,
) -> dict[str, set[str]]:
    """Codes the table maps to more than one label.

    Last-write-wins is correct *within* a ``.CNV``, where a later line
    deliberately supersedes an earlier one. It is not correct across files that
    disagree: the merged ``SEXO`` table contains both ``1 -> Masculino`` and
    ``1 -> Feminino``, because different systems encoded sex differently and the
    kit ships both. Silently taking whichever sorted last would label half the
    hospital admissions in Brazil with the wrong sex, and nothing in the output
    would show it.
    """
    table = read_reference_table(
        lake_root,
        codelist,
        system=system,
        year=year,
        competencia=competencia,
        code_width=code_width,
        registries=registries,
    )
    # In Arrow, not per row: the registries hold 700,000 codes and almost none
    # contradict, so only the few that do are brought into Python.
    pairs = table.select(["code", "label"]).cast(
        pa.schema([("code", pa.string()), ("label", pa.string())])
    )
    pairs = pairs.filter(pc.and_(pc.is_valid(pairs["code"]), pc.is_valid(pairs["label"])))
    counted = pairs.group_by("code").aggregate([("label", "count_distinct")])
    multi = counted.filter(pc.greater(counted["label_count_distinct"], 1))["code"]
    if not len(multi):
        return {}
    clash = pairs.filter(pc.is_in(pairs["code"], value_set=multi))
    seen: dict[str, set[str]] = {}
    for code, label in zip(clash["code"].to_pylist(), clash["label"].to_pylist(), strict=True):
        seen.setdefault(code, set()).add(label)
    return seen


class CodeMap(dict):  # type: ignore[type-arg]
    """A merged ``code -> label`` map that knows its code widths (§6.2)."""

    widths: frozenset[int] = frozenset()


def _merged_lookup(
    lake: Path, codelists: tuple[str, ...], system: str | None, year: int | None, competencia: int | None,
    only: frozenset[str] | None = None, registries: Path | None = None,
) -> tuple[Mapping[str, str], list[str]]:
    """Every table bound to a field, merged in authority order, once per process.

    It was rebuilt for every render group, and a group is a month: merging the
    692,004-row registry twelve times was 16 million ``setdefault`` calls in a
    year's query (ADR-0097). Tables with no vintages drop the year from the key.
    """
    declared = structures()
    if any(str(c).upper() in declared for c in codelists):
        # These answer codes the column does not literally hold (a category
        # for an unlisted subcategory): never cut to the observed ones.
        only = None
    # each table answers the vintage in its own windows
    vintages = tuple(_vintage_of(Path(lake), c, system, year, competencia, None) for c in codelists)
    versions = tuple(_reference_version(Path(lake), c, registries) for c in codelists)
    reg = None if registries is None else str(registries)
    # the declared structures of these tables are part of the answer (`codelists.yml` is edited while jobs run)
    shapes = repr(sorted((t, sorted(body.items())) for t, body in declared.items()
                         if t in {str(c).upper() for c in codelists}))
    return _cached_merged_lookup(str(lake), reg, codelists, system, vintages, versions, only, shapes)


@lru_cache(maxsize=512)
def _cached_merged_lookup(
    lake: str, registries: str | None, codelists: tuple[str, ...], system: str | None,
    vintages: tuple[tuple[int | None, int | None], ...], versions: tuple[tuple[int, ...], ...],
    only: frozenset[str] | None = None, shapes: str = "",
) -> tuple[Mapping[str, str], list[str]]:
    del shapes                     # the memo's key: the structures read below, as they were when it was built
    missing: list[str] = []
    maps: list[Mapping[str, str]] = []
    for codelist, (year, competencia) in zip(codelists, vintages, strict=True):
        try:
            maps.append(_lookup_map_at(
                Path(lake), codelist, system=system, year=year, competencia=competencia, code_width=None,
                only=only, registries=None if registries is None else Path(registries),
            ))
        except FileNotFoundError:
            missing.append(codelist)
    merged: dict[str, str]
    if len(maps) == 1:
        merged = CodeMap(maps[0])
    else:
        # Later tables must not clobber a higher-authority one: the first wins.
        merged = CodeMap()
        for mapping in reversed(maps):
            merged.update(mapping)
    declared = structures()
    tables = [str(c).upper() for c in codelists if not str(c).upper().startswith("CURATED.")]
    kinds = {t: declared[t] for t in tables if t in declared}
    tree = next((t for kind in ("icd", "levels") for t, body in kinds.items() if body["kind"] == kind), None)
    if tree is not None and kinds[tree]["kind"] == "icd":
        # ICD-10 is a defined hierarchy: a subcategory the classification does
        # not list still belongs to its category (ADR-0089).
        merged = IcdLabels(merged)
    elif tree is not None:
        body = kinds[tree]
        merged = LevelLabels(merged, table=tree, width=int(body["width"]), item=str(body["item"]),
                             levels=tuple((int(w), str(n)) for w, n in body["levels"]))
    elif len(tables) == 1 and tables[0] in kinds and kinds[tables[0]]["kind"] == "path":
        # A path table keeps its path behaviour behind a column's own inline
        # codes: SIH-SP SERV_CLA curates 000000 ahead of S_CLASSEN, and 126000
        # (service 126, no classification) stopped being named by its service
        # when the chain became two tables (2026-09-30).
        merged = PathLabels(merged, table=tables[0], segment=int(kinds[tables[0]]["segment"]))
    merged.widths = frozenset().union(*(_widths(m) for m in maps))  # type: ignore[union-attr]
    return merged, missing


def _widths(lookup: Mapping[str, str]) -> set[int]:
    known = getattr(lookup, "widths", None)
    return set(known) if known else {len(code) for code in lookup}



class IcdLabels(dict):  # type: ignore[type-arg]
    """ICD-10 labels that fall back from a subcategory to its category.

    SIM writes ``R969`` and ``I100``: subcategories CID-10 does not list (R96
    and I10 are not subdivided). The category still says what the death was.
    The label says so rather than passing the category off as the code:
    "Hipertensão essencial (primária) — categoria I10 (subcategoria I10.0 não
    consta da CID-10)". Only for ICD-10, whose hierarchy is defined: a prefix of
    a CBO code is not its parent (§6.2).
    """

    def get(self, key: object, default: object = None) -> object:
        found = super().get(key)
        if found is not None:
            return found
        code = str(key).strip().upper()
        if len(code) == 5 and code[3] == "." and code[4].isalnum():
            # WHO's dotted notation of the same code: SINAN-PFA writes its
            # differential diagnoses as "G61.0" (CON_DESCAR, ATE_HIPOTE).
            # Dropping the dot changes the notation, not the code (§6.2).
            return self.get(code[:3] + code[4], default)
        if len(code) == 4 and code[:3].isalnum() and code[3] != "X":
            category = super().get(code[:3]) or super().get(f"{code[:3]}X")
            if category is not None and code[3] == ".":
                # "A16." is the category with its subcategory left blank, not
                # a subcategory missing from ICD-10 (SINAN-TB: 1,513 records in
                # TUBEBR20, 2,289 in TUBEBR25; DATA_SOURCES §1.9).
                return f"{category} — categoria {code[:3]} (subcategoria não informada)"
            if category is not None:
                return (
                    f"{category} — categoria {code[:3]} "
                    f"(subcategoria {code[:3]}.{code[3]} não consta da CID-10)"
                )
        return default


class LevelLabels(dict):  # type: ignore[type-arg]
    """Labels of a classification of fixed levels that fall back from a code to its longest listed parent.

    A 10-digit SIGTAP procedure missing from the table (created after the kit, or
    retired before it) still belongs to its form of organisation (6 digits),
    subgroup (4) and group (2): "Parto — forma 041101 (procedimento 0411019999
    não consta da tabela SIGTAP)". The canonical SIGTAP table carries every
    level, so the parents are in this mapping (ADR-0092). The widths, the level
    names and the item are the codelist's ``structures:`` (``codelists.yml``).
    """

    def __init__(self, mapping: Mapping[str, str], *, table: str, width: int, item: str,
                 levels: tuple[tuple[int, str], ...]) -> None:
        super().__init__(mapping)
        self._table, self._width, self._item, self._levels = table, width, item, levels

    def get(self, key: object, default: object = None) -> object:
        found = super().get(key)
        if found is not None:
            return found
        code = str(key).strip()
        if len(code) == self._width and code.isdigit():
            for width, name in self._levels:
                parent = super().get(code[:width])
                if parent is not None:
                    return f"{parent} — {name} {code[:width]} ({self._item} {code} não consta da tabela {self._table})"
        return default


class PathLabels(dict):  # type: ignore[type-arg]
    """Labels of a code built from fixed-width levels, spelled out as a path.

    CNES ``VINCULO`` keys a professional's employment bond by three 2-digit
    levels and labels each code with its path: ``080501`` = "08 INTERMEDIADO /
    05 AUTONOMO / 01 PESSOA JURIDICA". A code the table does not list
    (``080701``) is named by the deepest level a listed code shares, and the
    label says which levels are undocumented: "08 INTERMEDIADO — nível 07 / 01
    não consta da tabela VINCULO". The path is read from the table's own labels,
    never inferred from a prefix alone (§6.2).
    """

    def __init__(self, mapping: Mapping[str, str], *, table: str, segment: int) -> None:
        super().__init__(mapping)
        self._table = table
        self._segment = segment

    def get(self, key: object, default: object = None) -> object:
        found = super().get(key)
        if found is not None:
            return found
        code = str(key).strip()
        seg = self._segment
        if not code.isdigit() or len(code) % seg:
            return default
        # A code that IS a leading level (SIA PA_SRV "115", beside PA_CLASS_S)
        # is named by that level of any listed code under it.
        longer = next((str(v) for k, v in self.items() if len(str(k)) > len(code) and str(k).startswith(code)), None)
        if longer is not None:
            parts = longer.split(" / ")
            if len(parts) >= len(code) // seg:
                return " / ".join(parts[: len(code) // seg])
        if len(code) <= seg:
            return default
        for depth in range(len(code) // seg - 1, 0, -1):
            prefix = code[: depth * seg]
            sibling = next(
                (str(v) for k, v in self.items() if len(str(k)) == len(code) and str(k).startswith(prefix)),
                None,
            )
            parts = sibling.split(" / ") if sibling else []
            if len(parts) >= depth:
                missing = " / ".join(code[i : i + seg] for i in range(depth * seg, len(code), seg))
                return f"{' / '.join(parts[:depth])} — nível {missing} não consta da tabela {self._table}"
        return default


def structures() -> dict[str, dict[str, Any]]:
    """``codelist -> structure`` of the tables that label codes they do not list (``codelists.yml`` ``structures:``):
    never cut to a column's codes, and labelled by `IcdLabels`, `LevelLabels` or `PathLabels`."""
    from .config import curation_root
    from .semantics.curation import read_yaml

    declared = (read_yaml(curation_root() / "codelists.yml", shared=True) or {}).get("structures") or {}
    return {str(name).upper(): dict(body) for name, body in declared.items()}


#: Arrow's ``string`` (and ``binary``, and the child of a list of strings) addresses its characters with 32-bit
#: offsets: one array holds at most 2 GiB of them, and a kernel that would build more raises ("Take operation
#: overflowed binary array capacity", "offset overflow while concatenating arrays"). Nothing here builds past this:
#: a column is a ChunkedArray (its total is not limited, only each chunk), is never flattened into one array, and a
#: column built row by row (a label for every row) is built in pieces of at most this many characters. Half of the
#: limit, so that a piece is far from it and a few of them in flight are far from the memory they would need.
PIECE_BYTES = 1 << 30


def contiguous(column: pa.Array | pa.ChunkedArray) -> pa.Array | pa.ChunkedArray:
    """A column as one array while it fits one (under ``PIECE_BYTES``), else as the chunks it has: a result of ordinary
    size keeps the layout it always had, one array a column, and a large one is neither flattened nor copied."""
    if isinstance(column, pa.ChunkedArray) and column.num_chunks > 1 and column.nbytes <= PIECE_BYTES:
        return column.combine_chunks()
    return column


def dictionary_of(column: pa.Array | pa.ChunkedArray, *, null_encoding: str = "mask") -> tuple[pa.Array, pa.Array]:
    """``(distinct values, the index of each row's)`` of a column, in Arrow.

    A ChunkedArray is encoded as a whole (one dictionary for every chunk, which is how its distinct values are counted
    once) and only the indices are made contiguous: they are fixed-width, so no column can be too large for them. The
    distinct values are what a column's meaning is decided on and are few; the rows are only taken back to them.
    """
    encoded = pc.dictionary_encode(column, null_encoding=null_encoding)
    if isinstance(encoded, pa.ChunkedArray):
        encoded = encoded.combine_chunks()
    return encoded.dictionary, encoded.indices


def _widest(values: pa.Array) -> int:
    """The most bytes one element of ``values`` adds to an array taken from it: its longest string, 0 for a
    fixed-width type (no offsets to overflow), and for any other variable-width type the whole of ``values`` (an
    element is at most that)."""
    kind = values.type
    if pa.types.is_string(kind) or pa.types.is_large_string(kind) or pa.types.is_binary(kind) \
            or pa.types.is_large_binary(kind):
        return int(pc.max(pc.binary_length(values)).as_py() or 0)
    if pa.types.is_list(kind) or pa.types.is_large_list(kind) or pa.types.is_map(kind) or pa.types.is_struct(kind):
        return int(values.nbytes)
    return 0


#: The type of every label a read writes per row (a ``<name>_label`` column, a rendered cell, a derived dimension):
#: the distinct labels once, and each row an index into them (2026-12-06: a state-year of SIH-RD in the analysis
#: presentation held 5.9 GB of label characters, and the readable one did not fit in memory).
LABEL_TYPE = pa.dictionary(pa.int32(), pa.string())


def _is_text(kind: pa.DataType) -> bool:
    return pa.types.is_string(kind) or pa.types.is_large_string(kind)


def expand(
    values: pa.Array | pa.ChunkedArray, indices: pa.Array | pa.ChunkedArray, *, widest: int | None = None,
) -> pa.ChunkedArray:
    """``values`` at ``indices`` for every row (a null index gives a null): a few distinct values taken back to a column
    of rows.

    Text comes back dictionary-encoded (``dictionary<int32, string>``, `LABEL_TYPE`): the values a row takes, each once
    (unused entries, repeats and nulls of ``values`` dropped, so a dictionary is the column's distinct values whatever
    ``values`` was: a 692,004-row registry taken by a few hospitals is a dictionary of those hospitals), and each row an
    index. A row costs four bytes whatever its text, and no column is too large for one array.

    Any other type (a list of codes, a count) is taken row by row, in pieces no larger than ``PIECE_BYTES``:
    ``values.take(indices)`` is one array, and 2 GiB of characters overflow its offsets ("Take operation overflowed
    binary array capacity"). The rows are cut so that even if every one of them took the longest value the piece stays
    under the limit; a result that fits is one piece. ``widest``: the bytes of the longest element, when ``values`` is a
    type whose elements cannot be measured here (a list of strings).
    """
    flat_values = values.combine_chunks() if isinstance(values, pa.ChunkedArray) else values
    rows = indices.combine_chunks() if isinstance(indices, pa.ChunkedArray) else indices
    if pa.types.is_dictionary(flat_values.type) and _is_text(flat_values.type.value_type):
        flat_values = pc.cast(flat_values, flat_values.type.value_type)   # the few values, never the rows
    if _is_text(flat_values.type):
        return _taken_as_dictionary(flat_values, rows)
    longest = _widest(flat_values) if widest is None else widest
    step = max(1, PIECE_BYTES // longest) if longest else max(len(rows), 1)
    pieces = [flat_values.take(rows.slice(start, step)) for start in range(0, len(rows), step)]
    return pa.chunked_array(pieces or [flat_values.slice(0, 0)], type=flat_values.type)


def _taken_as_dictionary(values: pa.Array, rows: pa.Array) -> pa.ChunkedArray:
    """`expand` for text: the entries of ``values`` some row takes, deduplicated, and each row's index into them."""
    import numpy as np

    kind = pa.dictionary(pa.int32(), values.type)
    if not len(rows):
        return pa.chunked_array([pa.DictionaryArray.from_arrays(pa.array([], pa.int32()), values.slice(0, 0))],
                                type=kind)
    n = len(values)
    # which values some row takes (a null index counted in the slot past them, which no value fills)
    used = np.bincount(pc.fill_null(rows, n).to_numpy(zero_copy_only=False), minlength=n + 1)[:n] > 0
    if values.null_count:
        used &= pc.is_valid(values).to_numpy(zero_copy_only=False)
    kept = np.flatnonzero(used)
    distinct, position = dictionary_of(values.take(pa.array(kept)))
    remap = np.full(n, -1, dtype=np.int32)
    remap[kept] = position.to_numpy(zero_copy_only=False)
    # each value's place among the distinct ones, taken by every row: a null value or index stays null
    indices = pc.take(pa.array(remap, mask=remap < 0), rows)
    return pa.chunked_array([pa.DictionaryArray.from_arrays(indices, distinct)], type=kind)


def first_valid(*columns: pa.Array | pa.ChunkedArray) -> pa.ChunkedArray:
    """Row by row, the first of ``columns`` that is not null (``coalesce``), for text columns plain or dictionary-encoded
    alike, as a `LABEL_TYPE` column: decided on the indices, so no row's text is built."""
    import numpy as np

    dictionaries: list[pa.Array] = []
    chosen: np.ndarray | None = None
    offset = 0
    for column in columns:
        values, at = dictionary_of(column if pa.types.is_dictionary(column.type) else pc.cast(column, pa.string()))
        here = pc.fill_null(pc.add(pc.cast(at, pa.int64()), offset), -1).to_numpy(zero_copy_only=False)
        chosen = here if chosen is None else np.where(chosen < 0, here, chosen)
        dictionaries.append(pc.cast(values, pa.string()))
        offset += len(values)
    assert chosen is not None
    return expand(pa.concat_arrays(dictionaries), pa.array(chosen, mask=chosen < 0))


def as_labels(column: pa.Array | pa.ChunkedArray) -> pa.ChunkedArray:
    """A text column as a `LABEL_TYPE` column: its distinct values once, each row an index. A column already of the type
    is returned as it is (its chunks may carry dictionaries of their own, one a rendered group); another encoding is
    re-indexed into its distinct values, never decoded row by row."""
    if column.type == LABEL_TYPE:
        return column if isinstance(column, pa.ChunkedArray) else pa.chunked_array([column], type=LABEL_TYPE)
    if pa.types.is_null(column.type):
        return pa.chunked_array([pa.nulls(len(column), LABEL_TYPE)], type=LABEL_TYPE)
    return expand(*dictionary_of(column if pa.types.is_dictionary(column.type) else pc.cast(column, pa.string())))


_CUT = "\x1f"
_AFTER_MATCH = r"\1" + _CUT


def split_cells(cells: pa.Array | pa.ChunkedArray, rule: Mapping[str, Any] | None) -> pa.ListArray:
    """Each multi-valued cell as its codes, in order, by its variable's ``token_rule``: split on any of ``delimiter``'s
    characters, else in ``width`` chunks, else read whole; then a piece that is two or more codes of ``pattern`` written
    together (SIM's ATESTADO ``I64E149``: ``[A-Z][0-9]{2}[0-9X]?``) is cut into them. Only a piece that is codes and
    nothing else is cut, so a truncated or malformed piece (``E1``, ``E 440``) stays as written and no code is made from
    its fragments. Blank pieces are dropped; a null cell has no codes. Order carries meaning (a certificate's sequence
    is the causal chain): nothing is sorted or deduplicated. The one tokenizer of the renderer and of ``mentions``."""
    rule = rule or {}
    text = pc.utf8_trim_whitespace(pc.fill_null(pc.cast(contiguous(cells), pa.string()), ""))
    if isinstance(text, pa.ChunkedArray):
        text = text.combine_chunks()
    delimiter = str(rule.get("delimiter") or "")
    width = int(rule.get("width") or 0)
    if delimiter:
        parts = pc.split_pattern_regex(text, pattern=f"[{re.escape(delimiter)}]")
    elif width > 0:
        parts = pc.split_pattern(pc.replace_substring_regex(text, pattern=f"(.{{1,{width}}})",
                                                           replacement=_AFTER_MATCH), pattern=_CUT)
    else:
        parts = pc.split_pattern(text, pattern=_CUT)
    flat = pc.utf8_trim_whitespace(pc.list_flatten(parts))
    owner = pc.list_parent_indices(parts)
    pattern = rule.get("pattern")
    if pattern:
        glued = pc.match_substring_regex(flat, pattern=f"^(?:{pattern}){{2,}}$")
        cut = pc.if_else(glued, pc.replace_substring_regex(flat, pattern=f"({pattern})", replacement=_AFTER_MATCH), flat)
        pieces = pc.split_pattern(cut, pattern=_CUT)
        owner = pc.take(owner, pc.list_parent_indices(pieces))
        flat = pc.list_flatten(pieces)
    kept = pc.greater(pc.utf8_length(flat), 0)
    flat, owner = pc.filter(flat, kept), pc.filter(owner, kept)
    import numpy as np

    counts = np.bincount(np.asarray(owner, dtype=np.int64), minlength=len(text))
    offsets = np.concatenate([[0], np.cumsum(counts)]).astype(np.int32)
    return pa.ListArray.from_arrays(pa.array(offsets, pa.int32()), flat)


def joined(columns: list[pa.ChunkedArray], separator: str = "") -> pa.ChunkedArray:
    """The text columns of one table joined row by row (``binary_join_element_wise``), in pieces of rows whose joined
    text cannot reach ``PIECE_BYTES`` (the join of three columns each under the limit can be over it)."""
    longest = len(separator) * (len(columns) - 1) + sum(
        int(pc.max(pc.binary_length(c)).as_py() or 0) for c in columns)
    rows = len(columns[0])
    step = max(1, PIECE_BYTES // longest) if longest else max(rows, 1)
    chunks: list[pa.Array] = []
    for start in range(0, rows, step):
        piece = pc.binary_join_element_wise(*[c.slice(start, step) for c in columns], separator)
        chunks.extend(piece.chunks if isinstance(piece, pa.ChunkedArray) else [piece])
    return pa.chunked_array(chunks or [pa.array([], pa.string())], type=pa.string())


def _labels_for(column: pa.Array | pa.ChunkedArray, lookup: Mapping[str, str]) -> pa.ChunkedArray:
    """Exact width or no match (§6.2).

    Whitespace is stripped and nothing else. No padding, no truncation, no
    matching across widths — a 3-digit CBO-1994 code and the first three digits
    of a 6-digit CBO-2002 code are different things that happen to share a
    prefix, and 452 tables on this tree mix both classifications in one file. An
    exact string comparison enforces this by construction, and
    :func:`_check_width` is what stops a future "helpful" pad from undoing it.

    The labels are a `LABEL_TYPE` column (`expand`): the distinct labels once, each row an index. The code is looked up
    once per distinct value over the whole column (a million-row field with six distinct values is six lookups and an
    index remap inside Arrow), so what a code is labelled does not depend on how the column was cut.
    """
    return _per_distinct(column, lambda u: lookup.get(str(u).strip()))


def _per_distinct(codes: object, fn: Callable[[Any], str | None]) -> pa.ChunkedArray:
    """``fn`` of every value, computed once per distinct value and taken back by index (`expand`) as a `LABEL_TYPE`
    column; a null stays null. A file is a million cells and a few dozen distinct codes: the row loops this replaced
    were most of a role table's build (CIHA PR 2022, 1.4M rows: 35 of 40 s in rendering, 2026-10-03). An iterable of
    Python values is read as a column of them."""
    if not isinstance(codes, (pa.Array, pa.ChunkedArray)):
        codes = pa.array(list(codes))  # type: ignore[call-overload]
    if not len(codes):
        return pa.chunked_array([], type=LABEL_TYPE)
    distinct, indices = dictionary_of(codes)
    mapped = pa.array([None if u is None else fn(u) for u in distinct.to_pylist()], type=pa.string())
    return expand(mapped, indices)


def _distinct(column: object) -> list:
    """The distinct non-null values of a column (Arrow does the pass)."""
    if isinstance(column, (pa.Array, pa.ChunkedArray)):
        return [v for v in pc.unique(column).to_pylist() if v is not None]
    return list({v for v in column if v is not None})  # type: ignore[attr-defined]


def _check_width(
    field_name: str, codelist: str, column: pa.Array, lookup: Mapping[str, str]
) -> str | None:
    """Warn when a field's values and its codelist disagree about width.

    The dangerous case is silent: a 6-digit CBO column against a table holding
    both 3- and 6-digit codes matches only the 6-digit ones and looks like a
    partial-coverage problem rather than two classifications sharing a file. Say
    so, because the fix is to bind the right width, not to loosen the match.
    """
    table_widths = _widths(lookup)
    if len(table_widths) < 2:
        return None
    observed = {len(str(v).strip()) for v in _distinct(column)}
    if not observed:
        return None
    unmatched = observed - table_widths
    return (
        f"{field_name}: codelist {codelist!r} mixes code widths {sorted(table_widths)}; "
        f"the column holds widths {sorted(observed)}"
        + (f", of which {sorted(unmatched)} match nothing" if unmatched else "")
        + ". Widths are matched exactly and never padded or truncated (§6.2)"
    )
