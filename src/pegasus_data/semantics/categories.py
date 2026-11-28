"""One reading of a category from its label: the canonical sex, colour or race. The labels a code carries in a dataset and
year are `api.levels`'s (the renderer's own choice), never a second resolver.

A code means what its codelist says (SIH codes sex 1/3, SIM and SINASC 1/2, ANS M/F), so a category is read from the
label, and from the whole label: ``curation/categories.yml`` maps each spelling to its category. A label the map does not
hold is unknown (None), never another category (it was read by its first letter: "Menino" was male, a third value
beginning with f was female).
"""

from __future__ import annotations

import pyarrow as pa
import pyarrow.compute as pc

from ..config import curation_root
from .curation import read_yaml


def spellings(name: str) -> tuple[list[str], list[str]]:
    """``(spellings, categories)`` of ``curation/categories.yml``'s ``name`` (``sex``, ``race``): parallel lists,
    spellings lower case. An undeclared name raises."""
    declared = read_yaml(curation_root() / "categories.yml", shared=True)
    if name not in declared:
        raise KeyError(f"curation/categories.yml declares no category {name!r}; it declares {sorted(declared)}")
    pairs = [(str(spelling).lower(), str(category)) for category, values in declared[name].items() for spelling in values]
    return [s for s, _ in pairs], [c for _, c in pairs]


def canonical(name: str, labels: pa.Array | pa.ChunkedArray) -> pa.Array:
    """Each label as its ``name`` category; null when the label is missing or outside the declared spellings."""
    values, categories = spellings(name)
    text = pc.utf8_lower(pc.utf8_trim_whitespace(pc.cast(labels, pa.string())))
    return pc.take(pa.array(categories, pa.string()), pc.index_in(text, value_set=pa.array(values, pa.string())))


def sex_spellings() -> tuple[list[str], list[str]]:
    """``(spellings, categories)`` of ``curation/categories.yml``'s ``sex``."""
    return spellings("sex")


def canonical_sex(labels: pa.Array | pa.ChunkedArray) -> pa.Array:
    """Each label as ``M`` or ``F``; null when the label is missing or outside the declared spellings (ignorado)."""
    return canonical("sex", labels)
