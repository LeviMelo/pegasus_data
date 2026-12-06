"""Immutable query intent, plans, reports and input parsing."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from ..crosswalk import EnrichmentReport, EnrichmentRequest
from ..normalize.time import add_months, month_label, month_of, parse_month, year_bounds, year_of
from ..persist.lake import LakePartition
from ..providers import ResourceRequirement


class TimeResolutionWarning(UserWarning):
    pass


class StructuralSchemaWarning(UserWarning):
    pass


class SemanticFallbackWarning(UserWarning):
    pass


class CrosswalkAmbiguityWarning(UserWarning):
    pass


class PartialSourceWarning(UserWarning):
    """Some selected source files did not contribute; the table is short."""


class ThroughKeyWarning(UserWarning):
    """Some rows have no row in the dataset a selected column is read through (ADR-0199): the column is null for them."""


@dataclass(frozen=True, slots=True)
class Period:
    start: int
    end: int
    precision: Literal["year", "month"]

    @property
    def years(self) -> tuple[int, ...]:
        return tuple(range(cast(int, year_of(self.start)), cast(int, year_of(self.end)) + 1))

    def months_in(self, year: int) -> tuple[int, ...]:
        """The months of ``year`` the period covers: the stretch of a month-precision period that falls in it, every
        month for a whole year of it (and for a period given in years)."""
        lo = cast(int, month_of(self.start)) if year == year_of(self.start) else 1
        hi = cast(int, month_of(self.end)) if year == year_of(self.end) else 12
        return tuple(range(lo, hi + 1))

    def __str__(self) -> str:
        def show(value: int) -> str:
            return month_label(value) if self.precision == "month" else str(year_of(value))

        return show(self.start) if self.start == self.end else f"{show(self.start)}..{show(self.end)}"


@dataclass(frozen=True, slots=True)
class Geography:
    """Which state publications to read: one or several UFs (ADR-0073)."""

    ufs: tuple[str, ...] = ()
    municipality: str | None = None

    @property
    def uf(self) -> str | None:
        """The one UF, when exactly one was asked for."""
        return self.ufs[0] if len(self.ufs) == 1 else None


@dataclass(frozen=True, slots=True)
class DimensionRequest:
    field: str
    name: str


@dataclass(frozen=True, slots=True)
class QuerySpec:
    dataset: str
    period: Period | None
    geography: Geography | None
    select: tuple[str, ...] | None
    schema_policy: Literal["union"] = "union"
    labels: bool = True
    dimensions: tuple[DimensionRequest, ...] = ()
    enrichments: tuple[EnrichmentRequest, ...] = ()
    provenance: Literal[False, "all"] = False
    resource_policy: Literal["local"] = "local"
    time_policy: Literal["adapt", "strict"] = "adapt"
    allow_unbounded: bool = False
    #: The edition read (`semantics.editions`), resolved: the dataset's default when none was named (ADR-0256).
    edition: str | None = None


@dataclass(frozen=True, slots=True)
class Adaptation:
    kind: str
    requested: str
    effective: str
    reason: str

    @property
    def answers_as_asked(self) -> bool:
        """Whether the answer is exactly what was requested, reached another way: the nation read as its states, a
        year read once where it is published twice, a partition read from the source. Such an adaptation is recorded
        (`report.adaptations`) and not warned about; one that returns something else (a coarser period, months the
        source never filed) is a warning. Before 2026-12-06 every national read of a per-state dataset warned, once
        per year read, with a text that called the states an "effective period"."""
        return self.kind in ("geography", "lake_partition")


@dataclass(frozen=True, slots=True)
class RetrievalPlan:
    system: str
    series: str | None
    publication_resolution: str
    years: tuple[int, ...]
    months: tuple[int, ...]
    physical_geography: tuple[str, ...]
    source_strategy: str
    hidden_dependencies: tuple[str, ...]
    adaptations: tuple[Adaptation, ...] = ()
    lake_years: tuple[int, ...] = ()
    fetch_years: tuple[int, ...] = ()
    year_resolutions: tuple[tuple[int, str], ...] = ()
    year_months: tuple[tuple[int, tuple[int, ...]], ...] = ()
    #: Compressed bytes the fetched years would download, and how many of them
    #: are already in the local cache (ADR-0076). None when not estimable.
    download_bytes: int | None = None
    cached_bytes: int | None = None
    #: With no state asked: the years that are published as a national file AND as state files, with the one reading of
    #: each (``("BR",)``: the national file, the state files being the same records). Other years read every file.
    year_geography: tuple[tuple[int, tuple[str, ...]], ...] = ()
    #: The lake files the ``lake_years`` are read from: one reading of each year, all on disk when planned. ``load``
    #: opens exactly these.
    lake_partitions: tuple[LakePartition, ...] = ()
    #: ``(record source, YYYYMM)`` of the lake files built from one publication of a month: the competence of their records,
    #: which they do not store (an intake unit's, `coverage.sole_competence`).
    lake_competence: tuple[tuple[str, int], ...] = ()
    #: Of ``download_bytes``, the files an extract holds every record of that the query's row filter can keep: read
    #: from the extract, never downloaded (`extract.held_files`).
    extract_bytes: int = 0
    #: The edition every file of the plan is in (ADR-0256).
    edition: str | None = None

    def geography_for(self, year: int | None) -> tuple[str, ...]:
        """The states' files (``BR``: the national one) a year is read from; empty: every file of the year."""
        return dict(self.year_geography).get(year, self.physical_geography) if year is not None else self.physical_geography


@dataclass(frozen=True, slots=True)
class SemanticPlan:
    labels: bool
    dimensions: tuple[DimensionRequest, ...]
    enrichments: tuple[EnrichmentRequest, ...]
    required_resources: tuple[str, ...]
    resource_requirements: tuple[ResourceRequirement, ...]


@dataclass(frozen=True, slots=True)
class QueryPlan:
    spec: QuerySpec
    retrieval: RetrievalPlan
    semantics: SemanticPlan

    def explain(self) -> str:
        lines = [
            f"Dataset: {self.spec.dataset}",
            f"Edition: {self.retrieval.edition}",
            f"Requested period: {self.spec.period or 'all available'}",
            f"Publication resolution: {self.retrieval.publication_resolution}",
            f"Source strategy: {self.retrieval.source_strategy}",
            "Schema policy: union; structurally absent fields become null",
            f"Labels: {'on (raw codes kept beside them)' if self.spec.labels else 'off'}",
        ]
        if self.retrieval.physical_geography:
            lines.append(f"Physical geography filter: {', '.join(self.retrieval.physical_geography)}")
        if self.retrieval.download_bytes is not None:
            extract = self.retrieval.extract_bytes
            new = self.retrieval.download_bytes - (self.retrieval.cached_bytes or 0) - extract
            lines.append(
                f"Download: {new / 2**20:,.1f} MiB new"
                f" ({self.retrieval.download_bytes / 2**20:,.1f} MiB selected, "
                f"{(self.retrieval.cached_bytes or 0) / 2**20:,.1f} MiB already cached"
                + (f", {extract / 2**20:,.1f} MiB held in an extract for the row filter" if extract else "") + ")"
            )
        for adaptation in self.retrieval.adaptations:
            lines.append(
                f"Adaptation: {adaptation.requested} -> {adaptation.effective} ({adaptation.reason})"
            )
        for item in self.spec.dimensions:
            lines.append(f"Dimension: {item.field}.{item.name}")
        for enrichment in self.spec.enrichments:
            lines.append(f"Enrichment: {enrichment.from_field or 'inferred'} -> {enrichment.target}")
        for requirement in self.semantics.resource_requirements:
            state = "local" if requirement.local else "missing"
            estimate = (
                f", estimated {requirement.estimated_bytes:,} source bytes"
                if requirement.estimated_bytes is not None and not requirement.local
                else ""
            )
            lines.append(f"Resource: {requirement.identity} ({state}{estimate})")
        return "\n".join(lines)


@dataclass(slots=True)
class QueryReport:
    requested_period: str | None = None
    effective_period: str | None = None
    source_strategy: str = ""
    publication_resolution: str = "unknown"
    adaptations: list[dict[str, str]] = field(default_factory=list)
    structural_absence: dict[str, list[str]] = field(default_factory=dict)
    # years a range asked for that DATASUS never published (SIH-CH 2021): left out and said, not refused
    absent_years: list[int] = field(default_factory=list)
    dimensions: list[dict[str, Any]] = field(default_factory=list)
    enrichments: list[EnrichmentReport] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source_report: Any = None
    #: Under a ``condition``: its clauses and how many records satisfied it (``satisfied``) and how many it could not
    #: decide (``unknown``), after the period (`conditions.settle`); None without one.
    condition: dict[str, Any] | None = None
    #: Under selected columns read through a key (SIH-SP's sex and age, `semantics.through`): per key and source dataset,
    #: the rows, how many found a source row and how many did not, the keys, and the source's rows and repeated keys;
    #: None without one.
    through: dict[str, dict[str, Any]] | None = None
    #: The files read from downloads, built into the lake after the read (`build.land`): partitions, rows, downloads
    #: released; None when nothing was downloaded.
    landed: dict[str, Any] | None = None
    #: The edition read (`semantics.editions`, ADR-0256).
    edition: str | None = None

    def as_dict(self) -> dict[str, Any]:
        if isinstance(self.source_report, (list, tuple)):
            source_report: Any = [
                item.as_dict() if hasattr(item, "as_dict") else item
                for item in self.source_report
            ]
        else:
            source_report = (
                self.source_report.as_dict()
                if hasattr(self.source_report, "as_dict")
                else self.source_report
            )
        return {
            "edition": self.edition,
            "requested_period": self.requested_period,
            "effective_period": self.effective_period,
            "source_strategy": self.source_strategy,
            "publication_resolution": self.publication_resolution,
            "adaptations": self.adaptations,
            "structural_absence": self.structural_absence,
            "dimensions": self.dimensions,
            "enrichments": [item.as_dict() for item in self.enrichments],
            "warnings": self.warnings,
            "source_report": source_report,
            **({"condition": self.condition} if self.condition else {}),
            **({"through": self.through} if self.through else {}),
            **({"landed": self.landed} if self.landed else {}),
        }


def _period(value: object) -> Period | None:
    if value is None:
        return None
    values = list(value) if isinstance(value, (tuple, list)) else [value]
    if not values:
        raise ValueError("period is empty: pass one value (2019, \"2019-03\") or a (start, end) pair")

    def parse(item: object, *, end: bool) -> tuple[int, str]:
        text = str(item).strip()
        if len(text) == 4 and text.isdigit():
            return year_bounds(text)[1 if end else 0], "year"
        if len(text) == 7 and text[4] == "-" and text[:4].isdigit() and text[5:].isdigit():
            if (month := parse_month(text)) is None:
                raise ValueError(f"period month {int(text[5:])} is not in 1..12")
            return month, "month"
        raise ValueError(f"period value {item!r} must be YYYY or YYYY-MM")

    if len(values) > 2:
        # a list of more than two periods is the range it spells when its periods follow one another with no gap
        # ([2017, 2018, 2019]); a list with a gap is refused, because a Period is one stretch of time and reading the
        # periods between would answer more than was asked
        spans = sorted({(parse(v, end=False)[0], parse(v, end=True)[0], parse(v, end=False)[1]) for v in values})
        gap = any(add_months(before[1], 1) != after[0] for before, after in zip(spans, spans[1:], strict=False))
        if gap or len({kind for _first, _last, kind in spans}) > 1:
            raise ValueError(f"period {values!r} is a list of {len(values)} values that do not follow one another: pass "
                             "one value, a (start, end) pair, or consecutive years or months; read separate stretches "
                             "in separate calls")
        return Period(spans[0][0], spans[-1][1], cast("Literal['year', 'month']", spans[0][2]))
    start, start_precision = parse(values[0], end=False)
    end, end_precision = parse(values[-1], end=True)
    if start > end:
        raise ValueError("period start is after its end")
    precision: Literal["year", "month"] = "month" if "month" in {start_precision, end_precision} else "year"
    return Period(start, end, precision)


def _geography(value: object) -> Geography | None:
    if value is None:
        return None
    def ufs(items: object) -> tuple[str, ...]:
        parts = items.replace(";", ",").split(",") if isinstance(items, str) else list(cast("Iterable[object]", items))
        found = tuple(dict.fromkeys(str(p).strip().upper() for p in parts if str(p).strip()))
        if "BR" in found and len(found) > 1:
            # the nation contains every state: reading both would read the state twice
            import warnings

            warnings.warn(f"geography {list(found)} names the nation (BR) and states it contains; "
                          "reading the nation alone", UserWarning, stacklevel=4)
            return ("BR",)
        return found

    if isinstance(value, str):
        return Geography(ufs=ufs(value))
    if isinstance(value, (list, tuple, set, frozenset)):
        return Geography(ufs=ufs(value))
    if isinstance(value, dict):
        return Geography(
            ufs=ufs(value.get("ufs") or value.get("uf") or ()),
            municipality=str(value.get("municipality") or "") or None,
        )
    raise TypeError("geography must be a UF (\"AL\"), several (\"AL,PE\" or [\"AL\", \"PE\"]) or a mapping")


def _dimensions(values: Sequence[str] | None) -> tuple[DimensionRequest, ...]:
    out: list[DimensionRequest] = []
    for value in values or ():
        field_name, separator, name = str(value).partition(".")
        if not separator or not field_name or not name:
            raise ValueError(f"dimension {value!r} must be FIELD.dimension")
        out.append(DimensionRequest(field_name.upper(), name))
    return tuple(out)


def _enrichments(values: Sequence[str | EnrichmentRequest] | None) -> tuple[EnrichmentRequest, ...]:
    out = []
    for item in values or ():
        if isinstance(item, EnrichmentRequest):
            out.append(
                EnrichmentRequest(
                    item.target.upper(), item.from_field, item.as_field, item.explode
                )
            )
        else:
            out.append(EnrichmentRequest(str(item).upper()))
    return tuple(out)


def _selected(name: str) -> str:
    """A selected column as the read names it: a field upper case (DATASUS's spelling), a column of the lake itself
    (``uf``, ``year``, the provenance: `readplan.LAKE_COLUMNS`) as the lake writes it. ``uf`` is the state of the
    publication a record was read from; upper-cased it named a record field ``UF`` that SIM and SINAN do not have, and
    came back all null (2026-11-28)."""
    from .readplan import LAKE_COLUMNS

    return name if name in LAKE_COLUMNS else name.upper()


def _spec(
    dataset: str,
    *,
    period: object = None,
    geography: object = None,
    select: Sequence[str] | None = None,
    labels: bool = True,
    dimensions: Sequence[str] | None = None,
    enrich: Sequence[str | EnrichmentRequest] | None = None,
    provenance: Literal[False, "all"] = False,
    resource_policy: Literal["local"] = "local",
    time_policy: Literal["adapt", "strict"] = "adapt",
    allow_unbounded: bool = False,
    edition: str | None = None,
) -> QuerySpec:
    from ..semantics.editions import resolve as resolve_edition

    if provenance not in {False, "all"}:
        raise ValueError("provenance must be False or 'all'")
    if resource_policy != "local":
        raise ValueError(
            "resource_policy currently supports only 'local'; explicit resource builds "
            "are never hidden inside a query"
        )
    return QuerySpec(
        dataset=dataset,
        period=_period(period),
        geography=_geography(geography),
        select=tuple(_selected(str(item)) for item in select) if select else None,
        labels=labels,
        dimensions=_dimensions(dimensions),
        enrichments=_enrichments(enrich),
        provenance=provenance,
        resource_policy=resource_policy,
        time_policy=time_policy,
        allow_unbounded=bool(allow_unbounded),
        edition=resolve_edition(edition),
    )
