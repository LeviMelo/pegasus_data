"""Type canonicalisation from the container's own declarations.

DBF declares a type letter, a width and a decimal count for every column, and
that declaration is real signal — it is what tells a ``N`` column with 2 decimals
apart from a ``N`` column with none, and therefore money apart from a count.

Nothing here applies a sentinel rule. Sentinel nulling is per field and driven by
the ledger (§13); this module only turns text into the type the container says it
is, and leaves a value it cannot parse as null with the raw column retained
alongside.
"""

from __future__ import annotations

import logging

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds

#: dBase type letters → the Arrow type they canonically become.
DBF_TYPE_MAP: dict[str, str] = {
    "C": "string",
    "N": "numeric",   # width/decimals decide integer vs decimal
    "F": "numeric",
    "D": "date",
    "L": "boolean",
    "M": "string",    # memo
    "I": "int32",
    "B": "double",
    "Y": "decimal",
    "T": "timestamp",
    "@": "timestamp",
    "+": "int32",
}


def arrow_type_for(physical_type: str | None, width: int | None, decimals: int | None) -> pa.DataType:
    """The Arrow type a declared DBF field should become."""
    kind = DBF_TYPE_MAP.get((physical_type or "").upper(), "string")
    if kind == "numeric":
        if decimals and decimals > 0:
            precision = min(38, max((width or 18), decimals + 1))
            return pa.decimal128(precision, min(decimals, precision - 1))
        if width and width <= 9:
            return pa.int32()
        if width and width <= 18:
            return pa.int64()
        if width:
            # wider than an int64 holds: exact, as a decimal of its own width (a float64 rounds a 19-digit code). No
            # catalogued DBF has one (schema_header_facts 2026-11-21: integer fields are at most 18 digits)
            return pa.decimal128(min(38, width), 0)
        return pa.float64()
    return {
        "string": pa.string(),
        "date": pa.date32(),
        "boolean": pa.bool_(),
        "int32": pa.int32(),
        "double": pa.float64(),
        "decimal": pa.decimal128(19, 4),
        "timestamp": pa.timestamp("s"),
    }[kind]


def to_number(column: pa.Array | pa.ChunkedArray | ds.Expression, *, signed: bool = True, fraction: bool = True,
              bare_fraction: bool = False):
    """THE numeric reader: a column of text or numbers as float64, null wherever the cell is not a number.

    A number typed as one passes through (NaN and, when ``signed`` or ``fraction`` is off, a value outside the form
    become null); text is trimmed and must be digits with an optional sign and an optional decimal part written with a
    point or a comma (DATASUS writes money so). Nothing else is a number: ``1.234,5``, ``-``, a blank and ``0x1`` are
    null, never 0 and never an error, so a sum skips them and a mean's denominator does not count them (missing is not
    zero). ``signed=False`` reads only unsigned values, ``fraction=False`` only whole ones (an age's digit run, a
    count). ``bare_fraction=True`` also reads a decimal written without its integer digits (``.5``, ``-,98``: ANAC's
    aerodrome register writes latitudes near the equator so). A scan expression is read as text, so a predicate can be
    built on it."""
    on_scan = isinstance(column, ds.Expression)
    if not on_scan and (pa.types.is_floating(column.type) or pa.types.is_integer(column.type)
                        or pa.types.is_decimal(column.type)):
        value = pc.cast(column, pa.float64())
        value = pc.if_else(pc.fill_null(pc.is_nan(value), False), pa.scalar(None, pa.float64()), value)
        if not signed:
            value = pc.if_else(pc.fill_null(pc.less(value, 0.0), False), pa.scalar(None, pa.float64()), value)
        if not fraction:
            value = pc.if_else(pc.fill_null(pc.not_equal(value, pc.floor(value)), False),
                               pa.scalar(None, pa.float64()), value)
        return value
    text = pc.utf8_trim_whitespace(column.cast(pa.string()) if on_scan else pc.cast(column, pa.string()))
    digits = r"(\d+|\d*[.,]\d+)" if fraction and bare_fraction else r"\d+" + (r"([.,]\d+)?" if fraction else "")
    pattern = ("^[+-]?" if signed else "^") + digits + "$"
    valid = pc.coalesce(pc.match_substring_regex(text, pattern), pa.scalar(False))
    cleaned = pc.if_else(valid, pc.replace_substring(text, ",", "."), pa.scalar(None, pa.string()))
    return cleaned.cast(pa.float64()) if on_scan else pc.cast(cleaned, pa.float64())


def declared_number(column: pa.Array | pa.ChunkedArray, decimals: int) -> tuple[pa.Array | pa.ChunkedArray, int]:
    """A text column its container declares numeric, as int64 (``decimals`` 0) or float64, and how many cells were
    lost: written, not blank, and not a number of that form. A lost cell is null, never 0; a blank is null and not
    lost. An integer is read from its digits, not through a float, so 18 digits stay exact."""
    text = pc.utf8_trim_whitespace(pc.cast(column, pa.string()))
    written = pc.fill_null(pc.not_equal(text, ""), False)
    if decimals > 0:
        value = to_number(text)
    else:
        whole = pc.fill_null(pc.match_substring_regex(text, r"^-?\d{1,18}$"), False)
        value = pc.cast(pc.if_else(whole, text, pa.scalar(None, pa.string())), pa.int64())
    lost = pc.sum(pc.cast(pc.and_(written, pc.is_null(value)), pa.int64())).as_py() or 0
    return value, int(lost)


def number(text: object, *, signed: bool = True, fraction: bool = True) -> float | None:
    """One value read as `to_number` reads a column (``"0,2"`` is 0.2): None where it is not a number."""
    return to_number(pa.array([None if text is None else str(text)], pa.string()), signed=signed, fraction=fraction)[0].as_py()


def number_sql(expr: str, *, decimal: str = ".", strict: bool = False) -> str:
    """Reading a number written as text, as DuckDB SQL over ``expr`` (a declaration read at landing, `intake`).

    ``decimal=","``: the decimal separator is a comma, swapped for DuckDB's point. ``strict``: only an optional minus,
    digits and an optional decimal part written with ``decimal`` are a number (a dot of no fixed meaning in a comma
    column is not); anything else is null. Otherwise DuckDB's own ``try_cast`` decides, null where it cannot read."""
    swapped = f"replace({expr}, ',', '.')" if decimal == "," else expr
    if strict:
        sep = "," if decimal == "," else r"\."
        return f"CASE WHEN regexp_matches({expr}, '^-?[0-9]+({sep}[0-9]+)?$') THEN CAST({swapped} AS DOUBLE) END"
    return f"try_cast({swapped} AS DOUBLE)"


#: ``(field, decimals)`` already reported by :func:`cast_numeric`: one warning per column and process, not per batch.
_POINTLESS_REPORTED: set[tuple[str, int]] = set()


def cast_numeric(
    array: pa.Array, target: pa.DataType, *, decimals: int | None = None, field: str = ""
) -> pa.Array:
    """Parse a numeric text column at face value; a value that does not parse is null (``_raw`` keeps the text).

    The value is what the text says. A dBase numeric declared with ``decimals > 0`` writes its decimal point in every
    value: 278,906 values in 40 such columns of SIH, SIASUS, SINAN and PNI files (14 blobs, measured 2026-10-14) carry
    it, none lacks it. Dividing a point-less value by ``10**decimals`` (the previous rule, "implied decimals") decided
    per cell and so mixed a column that held both spellings by 100; a point-less value in such a column is not known to
    be scaled, and a scale a source needs belongs in the ledger for that field. It is kept as written, and counted:
    ``decimals`` and ``field`` serve only to report it once per column.
    """
    values = to_number(array)
    if decimals and decimals > 0 and (field, decimals) not in _POINTLESS_REPORTED:
        text = pc.utf8_trim_whitespace(pc.cast(array, pa.string()))
        has_point = pc.fill_null(pc.match_substring_regex(text, r"[.,]"), False)
        pointless = pc.sum(pc.and_(pc.is_valid(values), pc.invert(has_point)).cast(pa.int64())).as_py() or 0
        if pointless:
            _POINTLESS_REPORTED.add((field, decimals))
            logging.getLogger(__name__).warning(
                "%s is declared with %d decimals but %d value(s) in a batch have no decimal point; they are read at "
                "face value, not rescaled", field or "a numeric column", decimals, pointless,
            )
    if pa.types.is_integer(target):
        return pc.cast(pc.round(values), target, safe=False)
    return pc.cast(values, target, safe=False)


def cast_boolean(array: pa.Array) -> pa.Array:
    """dBase logical: ``T``/``Y``/``1`` true, ``F``/``N``/``0`` false, else null."""
    if array.type != pa.string():
        array = array.cast(pa.string())
    upper = pc.utf8_upper(pc.utf8_trim_whitespace(array))
    true_set = pa.array(["T", "Y", "1", "TRUE", "S"], type=pa.string())
    false_set = pa.array(["F", "N", "0", "FALSE"], type=pa.string())
    is_true = pc.fill_null(pc.is_in(upper, value_set=true_set), False)
    is_false = pc.fill_null(pc.is_in(upper, value_set=false_set), False)
    return pc.if_else(is_true, True, pc.if_else(is_false, False, pa.scalar(None, pa.bool_())))
