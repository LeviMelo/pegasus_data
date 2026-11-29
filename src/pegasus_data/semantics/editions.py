"""Editions: the channels a publisher issues a dataset through, each under its own content rule (ADR-0256).

A *representation* is the same records in another physical form (``.dbc`` against ``.csv`` of one tree): one is read,
the cheapest (`representations.choose_representations`). An *edition* is not: DATASUS publishes each SINAN agravo-year
in its dissemination tree and again as a Dados Abertos export, and the export holds the discarded notifications, other
columns and other rows, refreshed on its own calendar. Two editions are never collapsed, and a read never mixes them.

What an edition is, and which files are in it, is declared in ``curation/editions.yml``: a file belongs to the first
edition whose ``path_prefix`` its path starts with and that lists its system, every other file to the default. The
inventory keys strata and families by it (`inventory.strata`, `inventory.families`); a read names the one it wants
(``edition=``; None is the default), and the selector keeps the files of that edition only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Edition:
    name: str
    what_it_is: str = ""
    #: The tree its files lie under; empty for the default edition, which takes every file no other edition claims.
    path_prefix: str = ""
    #: ``{system: {"differs": [...], "evidence": "..."}}``: the systems whose files under ``path_prefix`` are this
    #: edition, with what is known to differ from the default edition.
    systems: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Editions:
    default: str
    editions: tuple[Edition, ...]

    def named(self, name: str) -> Edition:
        for edition in self.editions:
            if edition.name == name:
                return edition
        raise ValueError(f"no edition {name!r}; declared: {', '.join(e.name for e in self.editions)}")

    def of(self, path: str, system: str | None) -> str:
        """The edition of the file at ``path`` filed under ``system``."""
        system = str(system or "").upper()
        for edition in self.editions:
            if edition.path_prefix and system in edition.systems and str(path).startswith(edition.path_prefix):
                return edition.name
        return self.default


_CACHE: dict[tuple[str, int], Editions] = {}


def editions() -> Editions:
    """The declaration, parsed once per version of the file."""
    from ..config import curation_root
    from .curation import read_yaml

    path = curation_root() / "editions.yml"
    key = (str(path), path.stat().st_mtime_ns)
    found = _CACHE.get(key)
    if found is None:
        doc = read_yaml(path, shared=True)
        declared = tuple(
            Edition(
                name=str(name), what_it_is=str(body.get("what_it_is") or "").strip(),
                path_prefix=str(body.get("path_prefix") or ""),
                systems={str(s).upper(): dict(v or {}) for s, v in (body.get("systems") or {}).items()},
            )
            for name, body in (doc.get("editions") or {}).items()
        )
        default = str(doc["default"])
        if default not in {e.name for e in declared}:
            raise ValueError(f"editions.yml: the default edition {default!r} is not declared")
        found = _CACHE[key] = Editions(default, declared)
    return found


def default_edition() -> str:
    return editions().default


def resolve(name: str | None) -> str:
    """The edition a read names, checked; ``None`` (or empty) is the default."""
    if not name:
        return default_edition()
    return editions().named(str(name)).name


def edition_of(path: str, system: str | None) -> str:
    """The edition of one file, from its path and system (the same fact the inventory keys it by)."""
    return editions().of(path, system)


def family_edition(row: Mapping[str, Any]) -> str:
    """A family row's edition: ``families.edition``, whose NULL is the default."""
    return str(row.get("edition") or "") or default_edition()
