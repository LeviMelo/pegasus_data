"""Build stages: normalise into the lake, ingest denominators, ingest the API.

Kept apart from :mod:`pegasus_data.pipeline` because these stages *write data*
rather than metadata, and because they are the ones a user is most likely to run
repeatedly with narrow scopes (one system, one UF, a range of years).
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, fields
from pathlib import Path, PurePosixPath
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from .catalog.store import CatalogStore, utcnow
from .config import Settings, load_settings
from .decode.admission import decode_workers
from .decode.base import DecodeError, logical_source_id
from .decode.isolation import IsolatedDecodeError
from .decode.registry import ReaderRegistry
from .decode.service import (
    ABSENT,
    FAILED,
    decode_source,
    member_verdict,
    record_decode_failure,
    short_body_note,
)
from .inventory.families import schema_signature
from .normalize.engine import (
    NormalizePlan,
    build_plan,
    normalize_table,
    plan_fingerprint,
)
from .normalize.geo import MunicipalityIndex
from .normalize.time import month_of, period_bounds
from .persist.lake import RECORD_KEY, Lake
from .persist.staging import prune_dead_staging, staged_tree
from .pipeline import Pipeline, StageResult
from .progress import ItemTimeout
from .representations import RepresentationConflictError, choose_representations, select_publications
from .semantics.curation import declared
from .semantics.dictionary import DictionaryCache
from .sources import demas_api, ibge


@dataclass(slots=True)
class BuildStats:
    families: int = 0
    #: Files the build OPENED. Not files that contributed rows: a family can
    #: claim a file whose schema does not fit its plan, and that file is still
    #: attempted. The distinction is the zero-row bug's signature, so the two
    #: are counted apart rather than conflated under one hopeful name.
    files: int = 0
    #: Files that matched the plan and whose rows reached a partition.
    files_contributing: int = 0
    #: Files opened and decoded whose schema did not fit the family's plan.
    files_mismatched: int = 0
    rows: int = 0
    partitions: int = 0
    #: Partitions left alone because rebuilding them would reproduce the same
    #: bytes. Reported, because "0 partitions written" must be legible as
    #: "nothing changed" rather than "the build did nothing".
    partitions_reused: int = 0
    bytes_written: int = 0
    skipped: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    representations_deduplicated: int = 0
    representation_conflicts: list[str] = field(default_factory=list)
    #: Representations read and refused for their columns (not the family's): the publication was read from another
    #: representation, or, when none had the columns, is in `files_mismatched` and `errors`.
    schema_refused: list[str] = field(default_factory=list)
    #: Sources whose rows were taken from the partition being replaced, at the version it held, not decoded (ADR-0234).
    files_carried: int = 0
    #: Versions a rewrite replaced, kept as deltas against their successors (`persist.versions`).
    versions_kept: int = 0

    def merge(self, other: BuildStats) -> None:
        """Add another build's counts (a partition built on another thread)."""
        for f in fields(other):
            name, value = f.name, getattr(other, f.name)
            mine = getattr(self, name)
            if isinstance(mine, list):
                mine.extend(value)
            else:
                setattr(self, name, mine + value)

    def as_dict(self) -> dict[str, object]:
        return {
            "families": self.families,
            "files_attempted": self.files,
            "files_contributing": self.files_contributing,
            "files_mismatched": self.files_mismatched,
            # Kept under the old key too: it is what every existing caller and
            # log line reads. It has always meant "attempted".
            "files": self.files,
            "files_carried": self.files_carried,
            "versions_kept": self.versions_kept,
            "rows": self.rows,
            "partitions": self.partitions,
            "partitions_reused": self.partitions_reused,
            "bytes_written": self.bytes_written,
            "skipped": self.skipped[:20],
            "errors": self.errors[:20],
            "representations_deduplicated": self.representations_deduplicated,
            "representation_conflicts": self.representation_conflicts[:20],
            "representations_refused": len(self.schema_refused),
            "refused_examples": self.schema_refused[:20],
        }


def partition_fingerprint(
    plan_digest: str, group: Sequence[dict[str, object]], digests: dict[str, str]
) -> str:
    """What this partition would be built FROM and BY.

    Sources are identified by CONTENT, not by path or mtime: DATASUS republishes
    a competência under the same name with different bytes, and the CAS already
    turns that into a different digest. Ordered, so the same set of files in a
    different listing order is the same fingerprint.
    """
    h = hashlib.sha256()
    h.update(b"pegasus.partition.v1\x00")
    h.update(plan_digest.encode())
    h.update(b"\x00")
    for m in sorted(group, key=lambda x: str(x["path"])):
        path = str(m["path"])
        h.update(path.encode())
        h.update(b"\x00")
        # A file the fetcher could not resolve has no digest. It contributes its
        # ABSENCE, so a later build that does get it has a different fingerprint.
        h.update((digests.get(path) or "<unresolved>").encode())
        h.update(b"\x00")
        h.update(str(m["member"] or "").encode())
        h.update(b"\x00")
    return h.hexdigest()


def lake_batches(table: Any, plan: NormalizePlan, digest: str, normalized_date: Any) -> Iterator[pa.RecordBatch]:
    """One decoded table in the lake's form: normalised with provenance, and the publication's competence."""
    competencia = int(normalized_date) if normalized_date is not None and month_of(normalized_date) else None
    source_resolution = (
        "month" if competencia is not None else
        "year" if normalized_date is not None and period_bounds(normalized_date) is not None else
        "unknown"
    )
    # no record key: the lake computes it on read from the fields it stores (`Lake._read_derived`)
    for batch in normalize_table(table, plan, blob_sha256=digest, record_key=False):
        # Internal semantic provenance: a codelist can change in July, which a year-only partition cannot recover.
        enriched = batch.append_column("_competencia", pa.array([competencia] * batch.num_rows, type=pa.int32()))
        yield enriched.append_column(
            "_source_resolution", pa.array([source_resolution] * batch.num_rows, type=pa.string()))


@dataclass(slots=True)
class _Held:
    """The partition a build replaces: its files, the version of each source it holds, and the sources it can give
    as stored instead of decoding them (ADR-0234)."""

    files: list[Path] = field(default_factory=list)
    digests: dict[str, str] = field(default_factory=dict)
    carry: dict[str, str] = field(default_factory=dict)


@dataclass
class _PartitionTally:
    """What materialising one partition did, per level of the old nesting.

    Separate fields because they count different things and used to be five
    `+= 1`s at four nesting levels: a file can be decoded and not match, match
    and contribute no rows, or be missing entirely.
    """

    rows: int = 0
    partitions: int = 0
    decoded: int = 0
    contributing: int = 0
    mismatched: int = 0
    undecoded: int = 0


class Builder:
    """Turns catalogued families into Parquet partitions."""

    def __init__(self, pipeline: Pipeline) -> None:
        self.pipeline = pipeline
        self.settings: Settings = pipeline.settings
        self.catalog: CatalogStore = pipeline.catalog
        self.lake = Lake(
            self.settings.lake_dir,
            self.catalog,
            compression=self.settings.compression,
            row_group_size=self.settings.row_group_size,
        )
        #: One acquisition at a time for a representation read after a refusal: partitions build on threads.
        self._fetch_lock = threading.Lock()
        #: The paths the last `build` read and refused for their columns (ADR-0190): the caller that releases
        #: the files of a build holds them with the files its partitions were written from.
        self.refused: tuple[str, ...] = ()

    def _partition_workers(self) -> int:
        """How many partitions build at once: as many as the decoder pool has
        processes (decode_source sizes it the same way). In-process decoding
        holds the GIL, so it stays one at a time."""
        if not self.settings.decode_isolation:
            return 1

        return self.settings.decode_workers or decode_workers()

    # ------------------------------------------------------------------ build

    def _materialise_partition(
        self,
        *,
        family: Mapping[str, Any],
        family_id: str,
        plan: NormalizePlan,
        uf: str,
        year: int,
        group: Sequence[Mapping[str, Any]],
        digests: Mapping[str, str],
        registry: ReaderRegistry,
        fingerprint: str,
        stats: BuildStats,
        on_file: Callable[[str, str], None] | None,
        held: _Held | None = None,
    ) -> _PartitionTally:
        """Decode one (uf, year) group and write it as one partition.

        The materialisation step. It was the deepest nesting in the tree — over
        groups, over members, over decoded tables, over batches, inside the
        family loop — and every accounting defect this review found in the build
        lived at that depth, where it is genuinely hard to see which counter
        belongs to which level.

        ``held`` is the partition this one replaces: a source in ``held.carry`` is taken from it as stored, not decoded
        (its blob need not be on disk), and a source it held at another version than the one written is kept as a
        delta against the new one (`persist.versions`) before the swap. A source whose new version could not be read
        keeps the rows it had, so no version is lost; the partition is marked for the next build to try again.
        """
        held = held or _Held()
        tally = _PartitionTally()
        sources: list[str] = []
        #: source id -> the digest of the version written, and the path it is a version of
        written_digest: dict[str, str] = {}
        written_path: dict[str, str] = {}
        #: the first decoded batch's schema: carried rows are written in it, so a partition stays one file
        decoded_schema: list[pa.Schema] = []
        members_by_digest: dict[str, set[str]] = {}
        for item in group:
            digest = digests.get(str(item["path"]))
            if digest:
                members_by_digest.setdefault(digest, set()).add(
                    str(item["member"] or "")
                )
        decoded_outcomes: dict[str, Any] = {}
        #: digest -> why the decoder could not take it, so its other members are not decoded (and failed) again.
        failed_digests: dict[str, str] = {}

        def _undecodable(path: str, member: str, *, reason: str, outcome: Any = None) -> None:
            """The one record of a source that was acquired and could not be read: the gap, the error, the count. The
            file is not counted as decoded, and the partition is marked after it is written so the next build tries
            it again."""
            why = record_decode_failure(self.catalog, path, outcome=outcome, member=member, reason=reason)
            stats.errors.append((logical_source_id(path, member), f"decode: {why}"))
            tally.undecoded += 1

        #: How many members of this partition still need each decoded source. A source's decoded tables (the spool of an
        #: Arrow IPC copy on disk) were kept until the whole partition was written: twelve decoded months at once, times
        #: the partitions built in parallel.
        remaining: dict[str, int] = {}
        for item in group:
            digest = digests.get(str(item["path"]))
            if digest:
                remaining[digest] = remaining.get(digest, 0) + 1

        def _release(digest: str | None) -> None:
            if not digest:
                return
            remaining[digest] -= 1
            if remaining[digest] > 0:
                return
            outcome = decoded_outcomes.pop(digest, None)
            if outcome is None:
                return
            for owner in (outcome, *getattr(outcome, "tables", ())):
                keeper = getattr(owner, "retains", None)
                if keeper is not None and hasattr(keeper, "cleanup"):
                    try:
                        keeper.cleanup()
                    except OSError:  # pragma: no cover - Windows may still hold a handle; the janitor takes it
                        pass

        def _open(path: str, wanted_member: str, digest: str) -> Any | None:
            """One acquired file's decoded tables (decoded once per digest), or ``None`` when it could not be read:
            that is recorded as the gap it is."""
            if digest in failed_digests:
                _undecodable(path, wanted_member, reason=failed_digests[digest])
                return None
            outcome = decoded_outcomes.get(digest)
            if outcome is None:
                selected_members = members_by_digest.setdefault(digest, {wanted_member})
                try:
                    outcome = decode_source(
                        self.pipeline.blobs.path_for(digest),
                        logical_path=path,
                        settings=self.settings,
                        members=(
                            None if "" in selected_members else sorted(selected_members)
                        ),
                        row_limit=registry.row_limit,
                    )
                except (ItemTimeout, IsolatedDecodeError, DecodeError, OSError) as exc:
                    # A decoder that timed out or died on this source is this source's gap, not the build's end:
                    # the exception used to leave `pool.map`, abort every partition and store no outcome row.
                    failed_digests[digest] = f"{type(exc).__name__}: {exc}"
                    _undecodable(path, wanted_member, reason=failed_digests[digest])
                    return None
                decoded_outcomes[digest] = outcome
            return outcome

        def _read(
            item: Mapping[str, Any], digest: str, m: Mapping[str, Any]
        ) -> Generator[pa.RecordBatch, None, tuple[str, str]]:
            """Decode and normalise one representation of the publication ``m``, YIELDING as we go.

            Returns what became of it and, for a refusal, what it holds: ``"fit"`` (a table matched the plan, its rows
            were yielded), ``"mismatch"`` (decoded, and no table has the family's columns) or ``"gap"`` (absent or
            unreadable: recorded)."""
            path = str(item["path"])
            if on_file:
                on_file(family_id, path)
            wanted_member = str(item["member"] or "")
            source_id = logical_source_id(path, wanted_member)
            outcome = _open(path, wanted_member, digest)
            if outcome is None:
                return "gap", ""
            verdict, why = member_verdict(outcome, wanted_member)
            if verdict == ABSENT:
                # Listed archive without this member: the state published nothing for that component.
                stats.skipped.append(f"{source_id} (not in the archive)")
                return "gap", ""
            if verdict == FAILED:
                _undecodable(path, wanted_member, reason=why, outcome=outcome)
                return "gap", ""
            asked = [t for t in outcome.tables if not wanted_member or t.member == wanted_member]
            tables = [t for t in asked if _matches_schema(t.field_names, plan)]
            if not tables:
                return "mismatch", "; ".join(
                    f"{len(t.field_names)} fields, signature {schema_signature(t.field_names)}" for t in asked)
            for table in tables:
                if (short := short_body_note(table)) is not None:
                    # Its rows are written, and the partition is short of what the file's own header declares: said
                    # (exit 1), not left as a warning string nobody reads.
                    stats.errors.append((source_id, f"short: {short}"))
                for out in lake_batches(table, plan, digest, m.get("normalized_date")):
                    if not decoded_schema:
                        decoded_schema.append(out.schema)
                    yield out
            return "fit", ""

        def _next_representation(
            m: Mapping[str, Any], refused: list[str]
        ) -> tuple[Mapping[str, Any], str] | None:
            """The publication's next representation of this family to read after ``refused`` were refused for their
            columns, acquired; ``None`` when none is left. `choose_representations` picks it, as it picked the first
            (ADR-0190); one that cannot be fetched is refused in turn."""
            candidates = [m, *m.get("alternatives", ())]
            while True:
                try:
                    choice = choose_representations(self.catalog, candidates, refused=refused)
                except RepresentationConflictError:
                    return None
                if not choice.selected:
                    return None
                nxt = choice.selected[0]
                nxt_path = str(nxt["path"])
                with self._fetch_lock:
                    got = self.pipeline.fetcher.ensure([nxt_path])
                    fetch_errors = list(getattr(getattr(self.pipeline.fetcher, "last_stats", None), "errors", []))
                if got.get(nxt_path):
                    return nxt, got[nxt_path]
                stats.errors.extend((p, f"fetch: {e}") for p, e in fetch_errors)
                refused.append(nxt_path)

        def _member(m: Mapping[str, Any]) -> Iterator[pa.RecordBatch]:
            """Decode and normalise one publication, YIELDING as we go.

            The representation the catalog chose is read first. When it holds columns that are not the family's (a
            Dados Abertos export hung on the DBC's family: CHIK 2016's CSV has 38 of the DBC's 122 columns), the
            publication's other representations of the family are read in turn, as `retrieve.fetch` does; the file
            is a mismatch only when none has the columns (ADR-0190)."""
            path = str(m["path"])
            wanted_member = str(m["member"] or "")
            source_id = logical_source_id(path, wanted_member)
            if source_id in held.carry:
                yield from _carried(source_id, held.carry[source_id])
                sources.append(source_id)
                written_digest[source_id], written_path[source_id] = held.carry[source_id], path
                stats.files_carried += 1
                stats.files_contributing += 1
                tally.contributing += 1
                return
            digest = digests.get(path)
            if not digest:
                stats.skipped.append(path)
                tally.undecoded += 1
                yield from _kept_on_failure(source_id, path)
                return
            refused: list[str] = []
            seen: list[str] = []
            item, item_digest = m, digest
            while True:
                state, holds = yield from _read(item, item_digest, m)
                if item is not m:
                    _release(item_digest)
                if state != "mismatch":
                    break
                refused.append(str(item["path"]))
                seen.append(f"{Path(str(item['path'])).name} ({holds})")
                following = _next_representation(m, refused)
                if following is None:
                    break
                item, item_digest = following
                remaining[item_digest] = remaining.get(item_digest, 0) + 1
            stats.schema_refused.extend(refused)
            if state == "gap":
                yield from _kept_on_failure(source_id, path)
                return
            stats.files += 1
            tally.decoded += 1
            if state == "mismatch":
                # The family claims this file but no representation of it has the family's columns. This is the
                # zero-row bug's signature: counted and said, not skipped past.
                tally.mismatched += 1
                stats.files_mismatched += 1
                stats.errors.append((
                    logical_source_id(path, wanted_member),
                    f"schema: no representation has the columns of {family_id}; read "
                    + "; ".join(seen),
                ))
                # NOT added to `sources`. That list becomes the partition's
                # recorded provenance, and a file that contributed no rows
                # did not provenance anything — it made the partition look
                # derived from evidence it does not contain.
                return
            written = logical_source_id(str(item["path"]), wanted_member)
            sources.append(written)
            written_digest[written], written_path[written] = item_digest, str(item["path"])
            stats.files_contributing += 1
            tally.contributing += 1

        def _carried(source_id: str, sha: str) -> Iterator[pa.RecordBatch]:
            """A source's rows as the replaced partition stores them, in the decoded batches' schema where it is the
            same columns (one file, not one per schema)."""
            from .persist.versions import source_rows

            table = source_rows(held.files, source_id, sha)
            if decoded_schema:
                target = pa.schema([f for f in decoded_schema[0] if f.name != RECORD_KEY])
                if set(target.names) == set(table.column_names):
                    try:
                        table = table.select(target.names).cast(target)
                    except (pa.ArrowInvalid, pa.ArrowNotImplementedError):
                        pass                        # written as stored: the writer opens a second part file
            yield from table.to_batches(max_chunksize=self.lake.row_group_size)

        def _kept_on_failure(source_id: str, path: str) -> Iterator[pa.RecordBatch]:
            """The rows the replaced partition held of a source whose new version could not be read: kept at their
            version, never dropped with it (the coverage test then reads the current file from the server, ADR-0209)."""
            sha = held.digests.get(source_id)
            if not sha or source_id in written_digest:
                return
            yield from _carried(source_id, sha)
            sources.append(source_id)
            written_digest[source_id], written_path[source_id] = sha, path
            stats.files_carried += 1

        def _keep_versions(staged: list[Path]) -> None:
            """Before the swap: every version the replaced partition held and this one does not, as a delta against
            the version written (`persist.versions.write_delta`). A failure here leaves the old partition in place."""
            from .persist.versions import source_rows, write_delta

            for source_id, new_sha in written_digest.items():
                old_sha = held.digests.get(source_id)
                if not old_sha or old_sha == new_sha:
                    continue
                old = source_rows(held.files, source_id, old_sha)
                if not old.num_rows:
                    continue
                write_delta(self.catalog, self.lake.root, system=str(family["system"]), family_id=family_id,
                            schema_signature=str(family["schema_signature"]), source_id=source_id,
                            path=written_path[source_id], old_sha=old_sha, old=old, new_sha=new_sha,
                            new=source_rows(staged, source_id, new_sha))
                stats.versions_kept += 1

        def _normalised() -> Iterator[pa.RecordBatch]:
            """Decode and normalise one member at a time, YIELDING as we go.

            A generator, not a list. The whole state-year partition used to be
            accumulated here and only then handed to the writer, so the storage
            layer's streaming was preceded by materialising exactly what it was
            streaming to avoid. `sources` and `tally` fill as this is consumed;
            `write_batches` records provenance only after the batches are
            written, so both are complete by the time it reads them.
            """
            # decoded sources first: their schema is the one carried rows are written in
            in_order = sorted(group, key=lambda m: logical_source_id(str(m["path"]), str(m["member"] or ""))
                              in held.carry)
            for m in in_order:
                try:
                    yield from _member(m)
                finally:
                    _release(digests.get(str(m["path"])))

        # No `if not batches` pre-check: knowing whether there are any would
        # mean consuming the generator, which is the materialisation this
        # removed. write_batches returns None when the stream yields no rows.

        # No part number: this build owns the whole partition, and write_batches
        # replaces it. Numbering from the files already there is what let a
        # rebuild land beside its own stale output.
        written = self.lake.write_batches(
            _normalised(),
            system=str(family["system"]),
            family_id=family_id,
            schema_signature=str(family["schema_signature"]),
            uf=uf,
            year=year,
            source_paths=sources,
            build_fingerprint=fingerprint,
            source_digests=written_digest,
            on_staged=_keep_versions if held.digests else None,
        )
        if written:
            # Each source was decoded with this family's schema: that is its layout, kept where no header census holds
            # one. `families` places a file by its own signature, and with none recorded it fell back on its stratum's:
            # SIH-RD Jan-Feb 2025 (113 fields) moved into the 2025 stratum's family and a rebuild refused them
            # (2026-10-25).
            self.catalog.executemany(
                "INSERT INTO file_schemas (path, schema_signature, field_count, read_at, error) VALUES (?, ?, ?, ?, NULL) "
                "ON CONFLICT(path) DO NOTHING",
                [(str(path), str(family["schema_signature"]), int(dict(family).get("field_count") or 0), utcnow())
                 for path in sorted(set(sources))])
            stats.partitions += 1
            stats.rows += written.row_count
            stats.bytes_written += written.byte_size
            tally.rows += written.row_count
            tally.partitions += 1
            if tally.undecoded:
                # The partition is short of the files that could not be read. Its fingerprint hashes their digests,
                # so left alone the next build would find it current and never try them again.
                self.catalog.execute(
                    "UPDATE lake_partitions SET build_fingerprint = ? "
                    "WHERE family_id = ? AND schema_signature = ? AND uf = ? AND year = ?",
                    (f"<undecodable>:{fingerprint}", family_id, str(family["schema_signature"]), uf, year),
                )
        return tally

    def build(
        self,
        *,
        systems: Sequence[str] | None = None,
        series: Sequence[str] | None = None,
        ufs: Sequence[str] | None = None,
        years: Sequence[int] | None = None,
        family_ids: Sequence[str] | None = None,
        max_files_per_family: int | None = None,
        keep_raw: bool | None = None,
        emit_labels: bool = False,
        rebuild: bool = False,
        on_file: Callable[[str, str], None] | None = None,
        release: bool | None = None,
        paths: Sequence[str] | None = None,
        edition: str | None = None,
    ) -> StageResult:
        """Decode and normalise into the lake.

        The families built are those of ``edition`` (`semantics.editions`; None: the default edition), unless
        ``family_ids`` names them: a build of SINAN-DENG reads the DBCs, and the Dados Abertos export only when asked
        by name (ADR-0256).

        ``rebuild=True`` forces every selected partition to be written again.
        The default skips a partition whose sources and normalisation plan are
        unchanged and whose file is still on disk — the raw CAS already stops
        us re-downloading, and this stops us re-decoding.

        ``release`` (default: unless ``Settings.keep_downloads``) then deletes the selected files' downloads that a
        verified partition holds (`BlobStore.prune_verified`, ``released`` in the counts; snapshot versions stay): the
        Parquet is what a home keeps, not the DBC beside it (ADR-0208). A rebuild fetches a released file again.

        ``paths`` builds those files into their partitions and leaves the rest of each partition as it is: a partition
        is the sources it already holds and these (ADR-0234). A query lands the files it downloaded so, and a snapshot
        the versions it fetched. In every rewrite, a source the replaced partition holds at its current version is
        carried from it rather than decoded, when the partition was built by the current plan (`_held`), and a version
        it held that the new partition replaces is kept as a delta.
        """
        stats = BuildStats()
        # trees a killed build left half-written (their process gone) are removed before this one writes beside them

        prune_dead_staging(self.lake.root)
        run_id = uuid.uuid4().hex[:12]
        outcomes: list[tuple[object, ...]] = []
        #: every file the build selected, partitions written or reused alike: what it may release at the end
        selected_paths: list[str] = []

        def record_outcome(row: tuple[object, ...]) -> None:
            """One family's outcome, written as it finishes: a failure in a later family used to lose every earlier
            family's row (written once at the end), and the error row carried 9 values for 10 placeholders."""
            outcomes.append(row)
            self.catalog.executemany(
                """
                INSERT INTO build_outcomes (run_id, family_id, system, files_selected, files_decoded,
                                            files_matched, rows_written, partitions, reason,
                                            recorded_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(run_id, family_id) DO UPDATE SET
                    files_selected=excluded.files_selected, files_decoded=excluded.files_decoded,
                    files_matched=excluded.files_matched,
                    rows_written=excluded.rows_written, partitions=excluded.partitions,
                    reason=excluded.reason, recorded_at=excluded.recorded_at
                """,
                [row],
            )

        municipalities = MunicipalityIndex.from_catalog(self.catalog)
        registry = ReaderRegistry()
        cache = DictionaryCache(self.catalog)

        clauses: list[str] = []
        params: list[object] = []
        if systems:
            clauses.append(f"system IN ({','.join('?' * len(systems))})")
            params.extend(systems)
        if series:
            clauses.append(f"series IN ({','.join('?' * len(series))})")
            params.extend(series)
        if family_ids:
            clauses.append(f"family_id IN ({','.join('?' * len(family_ids))})")
            params.extend(family_ids)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        families = self.catalog.query(
            f"SELECT family_id, system, series, schema_signature, field_count FROM families{where}", params
        )
        if not family_ids:
            from .representations import family_editions
            from .semantics.editions import resolve as resolve_edition

            wanted, facts = resolve_edition(edition), family_editions(self.catalog)
            families = [f for f in families if facts.get(str(f["family_id"]), ("", wanted))[1] == wanted]

        # one reading of every selected family's files (the choice among representations is made across them all)
        publications = select_publications(
            self.catalog, [str(family["family_id"]) for family in families], ufs=ufs or (), years=years or ())
        stats.representations_deduplicated += len(publications.dropped)
        stats.representation_conflicts.extend(publications.conflicts)

        for family in families:
            family_id = family["family_id"]
            try:
                plan = build_plan(
                    self.catalog, family_id=family_id, municipalities=municipalities, cache=cache
                )
            except KeyError as exc:
                stats.errors.append((family_id, str(exc)))
                record_outcome((run_id, family_id, family["system"], 0, 0, 0, 0, 0,
                                f"no normalisation plan: {exc}", utcnow()))
                continue
            plan.keep_raw = True if keep_raw is None else keep_raw
            plan.emit_labels = emit_labels

            files = publications.families[str(family_id)]
            members = files.members
            selected = files.selected
            wanted_paths = None if paths is None else {str(p) for p in paths}
            if not ufs:
                # A year DATASUS publishes as one national file is built from it
                # alone: SIM and SINASC also publish every state's file, and
                # building both stored each record twice (22,196 SIM rows were
                # measured in both, 2026-10-04). Asking for states builds them, and so does naming their files.
                national_years = {m["year"] for m in selected if str(m["geo_code"] or "") == "BR"}
                selected = [m for m in selected
                            if str(m["geo_code"] or "") == "BR" or m["year"] not in national_years
                            or (wanted_paths is not None and str(m["path"]) in wanted_paths)]
            if wanted_paths is not None:
                selected = self._within_paths(family, selected, wanted_paths)
            if max_files_per_family:
                selected = selected[:max_files_per_family]
            selected_paths.extend(str(m["path"]) for m in selected)
            # The other representations this family holds of each selected publication: what is read, in the order
            # `choose_representations` ranks them, when the chosen one has columns that are not the family's (ADR-0190).
            publication_of = {
                id(m): (str(m["logical_id"] or m["path"]), str(m["member"] or "")) for m in selected
            }
            wanted_publications = set(publication_of.values())
            others: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for row in members:
                key = (str(row["logical_id"] or row["path"]), str(row["member"] or ""))
                if key in wanted_publications:
                    others.setdefault(key, []).append(
                        dict(row, family_id=family_id, schema_signature=family["schema_signature"]))
            for m in selected:
                m["family_id"] = family_id
                m["schema_signature"] = family["schema_signature"]
                m["alternatives"] = [a for a in others.get(publication_of[id(m)], ()) if a["path"] != m["path"]]
            if not selected:
                record_outcome((
                    run_id, family_id, family["system"], 0, 0, 0, 0, 0,
                    f"no files matched the requested filters (uf={list(ufs or [])}, "
                    f"years={list(years or [])}) out of {len(members)} in the family",
                    utcnow(),
                ))
                continue

            stats.families += 1
            grouped: dict[tuple[str, int], list[dict[str, object]]] = {}
            for m in selected:
                uf = str(m["geo_code"] or "NA")
                year = int(m["year"]) if m["year"] is not None else 0
                grouped.setdefault((uf, year), []).append(m)

            plan_digest = plan_fingerprint(plan)
            # Partitions already built from the files' current digests are
            # reused before anything is fetched: after `pegasus-data prune` the
            # bytes are gone, and checking a partition must not download them.
            known = self.pipeline.fetcher.known_current([str(m["path"]) for m in selected])
            current: set[tuple[str, int]] = set()
            if not rebuild and len(known) == len(selected):
                for (uf, year), group in grouped.items():
                    if self.lake.partition_is_current(
                        system=str(family["system"]), family_id=family_id,
                        schema_signature=str(family["schema_signature"]), uf=uf, year=year,
                        fingerprint=partition_fingerprint(plan_digest, group, known),
                    ):
                        current.add((uf, year))
            stats.partitions_reused += len(current)
            grouped = {key: group for key, group in grouped.items() if key not in current}
            # the partitions being replaced, and which of their sources are carried rather than fetched and decoded
            # (none under `rebuild`, which is asked to decode again: a reader fixed since is in no plan fingerprint)
            held = {key: self._held(family, plan_digest, key[0], key[1], group, {} if rebuild else known)
                    for key, group in grouped.items()}
            carried = {str(m["path"]) for key, group in grouped.items() for m in group
                       if logical_source_id(str(m["path"]), str(m["member"] or "")) in held[key].carry}
            digests = self.pipeline.fetcher.ensure(
                [str(m["path"]) for group in grouped.values() for m in group if str(m["path"]) not in carried])
            digests.update({path: known[path] for path in carried if path not in digests})
            # A file that could not be fetched is reported with its cause. The
            # build used to say only "skipped" and exit 0 with no errors, so a
            # failed download of DNBR2021 read as a successful empty build
            # (2026-10-03).
            fetch_stats = getattr(self.pipeline.fetcher, "last_stats", None)
            stats.errors.extend((path, f"fetch: {error}") for path, error in getattr(fetch_stats, "errors", []))
            family_rows = 0
            family_parts = 0
            # Decoded vs matched, apart. A mismatched file WAS decoded; folding
            # it into one number is what let "files_decoded" read as evidence
            # that a zero-row family had nothing to give.
            family_decoded = 0
            family_files = 0
            undecoded = 0
            schema_mismatch = 0

            jobs = []
            for (uf, year), group in sorted(grouped.items()):
                fingerprint = partition_fingerprint(plan_digest, group, digests)
                if not rebuild and self.lake.partition_is_current(
                    system=str(family["system"]),
                    family_id=family_id,
                    schema_signature=str(family["schema_signature"]),
                    uf=uf,
                    year=year,
                    fingerprint=fingerprint,
                ):
                    stats.partitions_reused += 1
                    continue
                jobs.append((uf, year, group, fingerprint))

            def build_one(job: tuple, family=family, family_id=family_id, plan=plan,
                          digests=digests, held=held) -> tuple[_PartitionTally, BuildStats]:
                uf, year, group, fingerprint = job
                local = BuildStats()
                try:
                    tally = self._materialise_partition(
                        family=family, family_id=family_id, plan=plan, uf=uf, year=year, group=group,
                        digests=digests, registry=registry, fingerprint=fingerprint, stats=local, on_file=on_file,
                        held=held.get((uf, year)),
                    )
                except Exception as exc:  # noqa: BLE001 - one partition that could not be written is not the run
                    # An exception left `pool.map` whole: the other partitions were waited for, `build()` raised and no
                    # `build_outcomes` row of any family of the run was stored.
                    local.errors.append((f"{family_id} uf={uf} year={year}", f"{type(exc).__name__}: {exc}"))
                    tally = _PartitionTally(undecoded=len(group))
                return tally, local

            # Partitions are independent (their own files, their own Parquet
            # directory; the catalog serialises its writes): decode them on
            # the decoder pool's processes at once. One at a time, a national
            # SIH year took 298 s on a 20-core machine, decode-bound.
            workers = self._partition_workers() if len(jobs) > 1 else 1
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="partition") as pool:
                results = list(pool.map(build_one, jobs))
            for tally, local in results:
                stats.merge(local)
                undecoded += tally.undecoded
                schema_mismatch += tally.mismatched
                family_decoded += tally.decoded
                family_files += tally.contributing
                family_rows += tally.rows
                family_parts += tally.partitions

            reason = None
            if family_rows == 0:
                if not jobs:
                    reason = f"{len(selected)} files: every partition was already current, nothing was rebuilt"
                elif schema_mismatch:
                    reason = (
                        f"{schema_mismatch} of {len(selected)} selected files did not match the "
                        f"family's columns (signature {plan.schema_signature}) in any representation; the family "
                        "points at files whose schema it does not have"
                    )
                elif undecoded:
                    reason = f"{undecoded} of {len(selected)} selected files could not be fetched or decoded"
                else:
                    reason = f"{len(selected)} files decoded and matched the plan but yielded no rows"
            record_outcome((
                run_id, family_id, family["system"], len(selected), family_decoded,
                family_files, family_rows, family_parts, reason, utcnow(),
            ))

        self.refused = tuple(stats.schema_refused)
        counts = stats.as_dict()
        counts["run_id"] = run_id
        counts["families_with_no_rows"] = sum(1 for o in outcomes if o[8] is not None)
        if (not self.settings.keep_downloads if release is None else release) and selected_paths:
            # a representation refused for its columns holds no record of any partition: it is released with the rest
            counts["released"] = self.pipeline.blobs.prune_verified(
                Path(self.settings.lake_dir), paths=selected_paths, held=self.refused)
        if selected_paths:
            # a file now held whole needs no extract-store rows (ADR-0236): they are dropped once the lake's equal them
            from .extract import absorb_landed

            absorbed = absorb_landed(self.settings, sorted(selected_paths), log=lambda _m: None)
            counts["absorbed"] = sum(v["dropped"] for v in absorbed.values())
        return StageResult("build", counts=counts)

    def decoded_version(self, family_id: str, path: str, digest: str) -> dict[str, pa.Table]:
        """One kept download of ``path`` (its blob ``digest``) in the lake's form, by source: what a partition would
        hold of it, for a version that is no partition's (`persist.versions.keep_downloaded_versions`). Empty when the
        family's plan fits none of its tables."""
        plan = build_plan(self.catalog, family_id=family_id, municipalities=MunicipalityIndex.from_catalog(self.catalog),
                          cache=DictionaryCache(self.catalog))
        plan.keep_raw = True
        publications = select_publications(self.catalog, [family_id])
        rows = [m for m in publications.families[family_id].members if str(m["path"]) == path]
        if not rows:
            return {}
        members = sorted({str(m["member"] or "") for m in rows})
        outcome = decode_source(self.pipeline.blobs.path_for(digest), logical_path=path, settings=self.settings,
                                members=None if "" in members else members)
        try:
            out: dict[str, pa.Table] = {}
            for m in rows:
                member = str(m["member"] or "")
                verdict, why = member_verdict(outcome, member)
                if verdict in (ABSENT, FAILED):
                    continue
                for table in (t for t in outcome.tables if (not member or t.member == member)
                              and _matches_schema(t.field_names, plan)):
                    batches = list(lake_batches(table, plan, digest, m.get("normalized_date")))
                    if batches:
                        out[logical_source_id(path, member)] = pa.Table.from_batches(batches)
            return out
        finally:
            for owner in (outcome, *getattr(outcome, "tables", ())):
                keeper = getattr(owner, "retains", None)
                if keeper is not None and hasattr(keeper, "cleanup"):
                    try:
                        keeper.cleanup()
                    except OSError:  # pragma: no cover - Windows may still hold a handle
                        pass

    def _partition_rows(self, family: Mapping[str, Any], uf: str, year: int) -> list[dict[str, Any]]:
        return [dict(r) for r in self.catalog.query(
            "SELECT * FROM lake_partitions WHERE family_id=? AND schema_signature=? AND uf=? AND year=?",
            (family["family_id"], str(family["schema_signature"]), uf, year))]

    def _within_paths(self, family: Mapping[str, Any], selected: list[dict[str, Any]],
                      wanted: set[str]) -> list[dict[str, Any]]:
        """The members of the partitions ``wanted`` falls in that are either wanted or already held there: a partition
        grows by the files named, and keeps the ones it has without anything else being fetched."""
        def key(m: Mapping[str, Any]) -> tuple[str, int]:
            return str(m["geo_code"] or "NA"), int(m["year"]) if m["year"] is not None else 0

        touched = {key(m) for m in selected if str(m["path"]) in wanted}
        holding: dict[tuple[str, int], set[str]] = {}
        for uf, year in touched:
            holding[(uf, year)] = {str(s) for r in self._partition_rows(family, uf, year)
                                   for s in json.loads(r["source_paths"] or "[]")}
        return [m for m in selected if key(m) in touched and (
            str(m["path"]) in wanted or logical_source_id(str(m["path"]), str(m["member"] or "")) in holding[key(m)])]

    def _held(self, family: Mapping[str, Any], plan_digest: str, uf: str, year: int,
              group: Sequence[Mapping[str, Any]], known: Mapping[str, str]) -> _Held:
        """The partition a rewrite replaces, and which of its sources it can give as stored.

        Every source it holds is named with its version, for the deltas. A source is carried when the server's current
        version is the one held (``known``, judged without the bytes) and the partition was built by this plan: its
        recorded fingerprint is the one this plan gives the sources it holds, at their versions. Otherwise (a plan or
        a reader changed since, a partition short of an unreadable file) every source is decoded again, which a
        changed plan needs anyway."""
        from .persist.versions import partition_digests
        from .raw_text import META_KEY

        rows = self._partition_rows(family, uf, year)
        files = [self.lake.root / str(r["relative_path"]) for r in rows]
        if not rows or not all(f.is_file() for f in files):
            return _Held()
        try:
            digests = partition_digests(self.lake.root, rows)
        except (OSError, ValueError, pa.ArrowInvalid):
            return _Held()
        held = _Held(files=files, digests=digests)
        fingerprints = {r["build_fingerprint"] for r in rows}
        if len(fingerprints) != 1 or any(META_KEY in (pq.read_schema(f).metadata or {}) for f in files):
            return held
        built = [m for m in group if logical_source_id(str(m["path"]), str(m["member"] or "")) in digests]
        at = {str(m["path"]): digests[logical_source_id(str(m["path"]), str(m["member"] or ""))] for m in built}
        if partition_fingerprint(plan_digest, built, at) != next(iter(fingerprints)):
            return held
        held.carry = {logical_source_id(str(m["path"]), str(m["member"] or "")): at[str(m["path"])]
                      for m in built if known.get(str(m["path"])) == at[str(m["path"])]}
        return held

    # ------------------------------------------------------------- population

    def population(self, *, series: Sequence[str] | None = None) -> StageResult:
        """Ingest the denominator series into ``lake/population/<series>/``."""
        wanted = list(series or ibge.KNOWN_SERIES)
        registry = ReaderRegistry()
        counts: dict[str, object] = {}
        notes: list[str] = []

        for name in wanted:
            spec = ibge.KNOWN_SERIES.get(name)
            if spec is None:
                notes.append(f"unknown series: {name}")
                continue
            if spec.builder == "sidra_census":
                # the census comes from SIDRA, not from the FTP tree
                from .sidra import Sidra
                from .sidra.population import build_census

                counts[name] = build_census(Sidra(settings=self.settings), self.settings.population_dir)
                continue
            if spec.builder == "extended":
                # a series carried past its base's last year by another's growth (POPSVS by IBGE's projection)
                from .population_extension import build_extension

                counts[name] = build_extension(name, self.settings)
                continue
            if not spec.directory:
                notes.append(f"{name}: declared with no FTP directory and no builder")
                continue
            rows = self.catalog.query(
                "SELECT path FROM files WHERE path LIKE ? AND gone_at IS NULL ORDER BY path",
                (f"%/{spec.directory}/%",),
            )
            paths = [r["path"] for r in rows]
            if not paths:
                notes.append(f"{name}: no files catalogued under {spec.directory}")
                continue
            digests = self.pipeline.fetcher.ensure(paths)
            target = self.settings.population_dir / name
            written_rows = 0
            written_files = 0
            try:
                with staged_tree(target) as staged_target:
                    for path in paths:
                        digest = digests.get(path)
                        if not digest:
                            raise RuntimeError(f"source was not acquired: {path}")
                        outcome = decode_source(
                            self.pipeline.blobs.path_for(digest),
                            logical_path=path,
                            settings=self.settings,
                            row_limit=registry.row_limit,
                        )
                        tables = list(outcome.tables)
                        # POPTBR22.zip and POPTBR23.zip hold the national table
                        # POPTBR22.dbf AND its 27 per-state parts; reading every
                        # member counted each municipality twice (2022 total
                        # 406,161,512, 2026-10-03). The member named as the
                        # archive is the national table; the rest partition it.
                        archive = PurePosixPath(path).stem.upper()
                        national = [t for t in tables
                                    if t.member and PurePosixPath(t.member).stem.upper() == archive]
                        if national and len(tables) > len(national):
                            notes.append(
                                f"{path}: read {national[0].member} only; "
                                f"{len(tables) - len(national)} per-state members partition it"
                            )
                            tables = national
                        for table in tables:
                            arrow = ibge.decode_age(ibge.canonicalize(table.to_table()), spec.age_codes)
                            arrow = ibge.coerce_numeric(
                                arrow, ["year", "population", "age", "municipality"]
                            )
                            if "year" not in arrow.schema.names:
                                year = _year_from_path(self.catalog, path)
                                if year is not None:
                                    arrow = arrow.append_column(
                                        "year",
                                        pa.array([year] * arrow.num_rows, type=pa.int64()),
                                    )
                            arrow = arrow.append_column(
                                "_source_path",
                                pa.array([path] * arrow.num_rows, type=pa.string()),
                            )
                            import pyarrow.parquet as pq

                            stem = PurePosixPath(path).stem
                            member = (
                                f"_{PurePosixPath(table.member).stem}"
                                if table.member
                                else ""
                            )
                            pq.write_table(
                                arrow,
                                staged_target
                                / f"{stem}{member}-{digest[:12]}.parquet",
                                compression=self.settings.compression,
                                use_dictionary=True,
                            )
                            written_rows += arrow.num_rows
                            written_files += 1
                    if not written_files:
                        raise RuntimeError("selected sources decoded to no population tables")
            except Exception as exc:  # keep the previous complete series intact
                notes.append(f"{name}: rebuild not published ({exc})")
                continue
            held = ibge.materialised(target)       # what was written, read back: the years and the axes are the files'
            counts[name] = {
                "files": written_files,
                "rows": written_rows,
                "years": [held.years[0], held.years[-1]] if held and held.years else None,
                "age_standardizable": bool(held and held.age_standardizable),
            }

        self._close_population_questions(counts)
        return StageResult("population", counts=counts, notes=notes)

    def _close_population_questions(self, counts: dict[str, object]) -> None:
        projpop = counts.get("projpop")
        if isinstance(projpop, dict) and projpop.get("rows"):
            self.catalog.resolve_question(
                "V7.projpop",
                resolution=declared("questions.yml", "resolutions", "V7.projpop"),
                evidence=json.dumps(projpop),
            )
        if counts:
            self.catalog.resolve_question(
                "V8.ministry_denominator",
                resolution=declared("questions.yml", "resolutions", "V8.ministry_denominator"),
                evidence=json.dumps(counts),
            )

    # ------------------------------------------------------------------ demas

    def demas(self) -> StageResult:
        """Persist DEMAS's OpenAPI document (``api_endpoints``) and set the endpoints ``curation/intake.yml`` declares against
        it. The API's tables are not read here: each is a declared source, read by `intake` (sources/demas_api.py)."""
        counts: dict[str, object] = {}
        notes: list[str] = []
        spec = demas_api.swagger()
        parsed = demas_api.parse_spec(spec)
        demas_api.persist_spec(self.catalog, spec, parsed)
        counts["spec_version"] = str((spec.get("info") or {}).get("version") or "unknown")
        counts["endpoints_in_spec"] = len(parsed)

        served = {e.path: e for e in parsed}
        granularity: dict[str, list[str]] = {}
        declared = demas_api.declared_endpoints()
        for path, source in declared.items():
            if path in served:
                granularity[path] = [str(p.get("name")) for p in served[path].parameters if p.get("name")]
                continue
            near = demas_api.resolve_endpoint(parsed, path)
            notes.append(f"endpoint not served: {path} (source {source})" + (f"; nearest {near.path}" if near else ""))
            self.catalog.note_question(
                f"api.endpoint_missing:{path}",
                area="api",
                question=f"The endpoint {path}, declared by the intake source {source}, is not in the current DEMAS spec.",
                verification_procedure="Re-read /static/swagger.json and search for a renamed equivalent"
                                       + (f" (nearest: {near.path})." if near else "."),
                blocking=f"the {source} source",
            )
        counts["declared_endpoints"] = {"declared": len(declared), "served": len(granularity)}
        counts["reconciliation"] = demas_api.reconciliation_targets(self.catalog)

        if "/daf/estoque-medicamentos-bnafar-horus" in granularity:      # the endpoint the answer below is about
            self.catalog.resolve_question(
                "V9.demas_granularity",
                resolution=(
                    "Granularity read from the live OpenAPI parameters. BNAFAR/Hórus "
                    "(/daf/estoque-medicamentos-bnafar-horus) is município × establishment "
                    "× month, and it DOES carry medication identity via codigo_catmat plus "
                    "tipo_produto and sigla_programa_saude — so it can see a chronic patient's "
                    "supply before decompensation. Full parameter lists are in api_endpoints.params_json "
                    f"(spec {counts['spec_version']})."
                ),
                evidence=json.dumps(granularity),
            )
        return StageResult("demas", counts=counts, notes=notes)


def _matches_schema(field_names: Sequence[str], plan: NormalizePlan) -> bool:
    """Only normalise a table whose columns are the ones the plan was built for.

    A family is defined by its schema signature, so a file whose columns differ
    belongs to a different generation and must not be folded in silently (D2/D3).
    """
    return schema_fit(field_names, plan) is not None


def schema_fit(field_names: Sequence[str], plan: NormalizePlan) -> tuple[str, ...] | None:
    """``()`` for the family's own schema; the added columns for a republication
    that kept every catalogued column and gained some; ``None`` otherwise.

    DATASUS republished all of SIA-PA on 2026-09-17 with one more column
    (``PA_VL_CRD``). Every earlier column kept its name, so its meaning; refusing
    the files turned a year of SIA-PA into "no rows" (ADR-0078). A file that LOST
    a column is still a different generation and is refused.
    """
    if schema_signature(field_names) == plan.schema_signature:
        return ()
    names = [str(n).upper() for n in field_names]
    if plan.columns and set(plan.columns) < set(names):
        known = set(plan.columns)
        return tuple(n for n in names if n not in known)
    return None


def _year_from_path(catalog: CatalogStore, path: str) -> int | None:
    rows = catalog.query("SELECT year FROM file_facts WHERE path = ?", (path,))
    return int(rows[0]["year"]) if rows and rows[0]["year"] is not None else None


def build_lake(dataset: str, years: Sequence[int], *, root: str | None = None, labels: bool = False,
               release: bool | None = None, edition: str | None = None) -> dict[str, Any]:
    """The lake for one dataset's years (``pegasus-data build`` for a caller that is not the command line).

    A partition whose sources and normalisation plan are unchanged and whose Parquet is on disk is kept, so a second
    call over the same years writes nothing. Without labels by default: a reader of codes needs none, and they double
    the footprint. Measured on 2026-10-09 in PegaSUS's data root: a national CIHA year decodes in 30-60 min from its
    324 DBC files and reads in 12 s from the lake (18.9 M records).

    ``release`` is `Builder.build`'s: by default the downloaded files these partitions hold are deleted once verified
    (``released`` in the counts), so a downloaded gigabyte does not cost disk twice; a rebuild fetches them again.

    ``edition`` names the publication channel (`semantics.editions`; None: the dataset's default): another edition's
    files are placed in families of their own first (`retrieve.prepare_edition`, ADR-0256)."""
    from ._request import parse_dataset
    from .retrieve import prepare_edition

    system, series = parse_dataset(dataset)
    settings = load_settings(root=Path(root) if root else None)
    prepare_edition(settings, system, series, edition, list(years))
    pipeline = Pipeline(settings)
    try:
        result = Builder(pipeline).build(systems=[system], series=[series] if series else None, years=list(years),
                                         emit_labels=labels, release=release, edition=edition)
        return dict(result.counts)
    finally:
        pipeline.close()


def land(pipeline: Pipeline, paths: Sequence[str], *, release: bool | None = None) -> dict[str, Any]:
    """Build downloaded files into their partitions, and release the downloads the lake then holds (ADR-0234).

    A partition grows by the files named and keeps the sources it holds (`Builder.build` ``paths``); a file whose
    partition held another version of it is the new version there, the old one kept as a delta. What a query
    downloaded and a snapshot fetched is landed so: the lake is the stored form, and a blob outlives its landing only
    where no family's plan reads it (a kit, an undecodable file)."""
    wanted = sorted({str(p) for p in paths})
    if not wanted:
        return {}
    marks = ",".join("?" for _ in wanted)
    families = sorted({str(r["family_id"]) for r in pipeline.catalog.query(
        f"SELECT DISTINCT family_id FROM family_files WHERE path IN ({marks})", wanted)})
    if not families:
        return {"families": 0}
    result = Builder(pipeline).build(family_ids=families, paths=wanted, release=release)
    return dict(result.counts)


def keep_downloaded_versions(pipeline: Pipeline, *, land_versioned: bool = True,
                             on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Turn the home's kept downloads of replaced versions into deltas, so `prune` can release them (ADR-0234).

    1. Partitions written before ``source_digests`` existed get it from their files.
    2. ``land_versioned``: a path with a kept download of an older version (a snapshot's, or a superseded fetch) and no
       partition is built into the lake at the version its latest fetch says is current (`land`).
    3. Every kept download of a version the lake does not hold, of a path it does, is decoded with its partition's
       family and kept as a delta against the lake's version.

    Returns counts and, for what stays a download, why: the lake holds no partition of the path (a query or an extract
    read it), the file is an archive of several members, or no family's plan reads it."""
    from .persist.versions import (
        current_digest,
        held_versions,
        partitions_holding,
        record_partition_digests,
        source_rows,
        write_delta,
    )

    say = on_progress or (lambda _m: None)
    catalog, blobs, root = pipeline.catalog, pipeline.blobs, Path(pipeline.settings.lake_dir)
    out: dict[str, Any] = {"partitions_recorded": record_partition_digests(catalog, root)}
    downloads: dict[str, list[tuple[str, str]]] = {}
    for row in catalog.query("SELECT source_path, sha256, MAX(fetched_at) AS last FROM fetches "
                             "GROUP BY source_path, sha256 ORDER BY source_path, last"):
        if blobs.has(str(row["sha256"])):
            downloads.setdefault(str(row["source_path"]), []).append((str(row["sha256"]), str(row["last"])))
    if land_versioned:
        versioned = {str(r["path"]) for r in catalog.query("SELECT DISTINCT path FROM snapshot_versions")}
        unlanded = sorted(p for p, kept in downloads.items()
                          if (len(kept) > 1 or p in versioned) and current_digest(catalog, root, p)[0] is None)
        say(f"building {len(unlanded)} versioned paths into the lake")
        out["landed"] = {k: v for k, v in land(pipeline, unlanded, release=False).items()
                         if k in ("partitions", "rows", "files_carried", "versions_kept", "errors")} if unlanded else {}
    kept = held_versions(catalog)
    counts = dict.fromkeys(("in_lake", "delta_existing", "delta_written", "not_in_lake", "no_plan"), 0)
    delta_bytes = 0
    for number, (path, kept_here) in enumerate(downloads.items()):
        if number % 500 == 0:
            say(f"{number}/{len(downloads)} paths")
        held, files = current_digest(catalog, root, path)
        for sha, _last in kept_here:
            if (path, sha) in kept:
                counts["delta_existing"] += 1
            elif held is None:
                counts["not_in_lake"] += 1
            elif held == sha:
                counts["in_lake"] += 1
            else:
                part = partitions_holding(catalog, path)[0]
                old = Builder(pipeline).decoded_version(str(part["family_id"]), path, sha).get(path)
                if old is None or not old.num_rows:
                    counts["no_plan"] += 1
                    continue
                family = catalog.query("SELECT system FROM families WHERE family_id = ?", (part["family_id"],))
                record = write_delta(catalog, root, system=str(family[0]["system"]) if family else "",
                                     family_id=str(part["family_id"]), schema_signature=str(part["schema_signature"]),
                                     source_id=path, path=path, old_sha=sha, old=old, new_sha=held,
                                     new=source_rows(files, path, held))
                counts["delta_written"] += 1
                delta_bytes += int(record["byte_size"])
    out.update(counts, delta_bytes=delta_bytes)
    return out


def release_other_representations(pipeline: Pipeline, *, dry_run: bool = False) -> dict[str, int]:
    """Release the downloads of a publication's other representation when the lake holds the publication from the one
    the build chose, and the publication is final (ADR-0234).

    A publication is filed in up to four formats (DBC, and the Dados Abertos CSV, JSON, XML or Parquet); one reading
    takes one of them (`representations.choose_representations`), so the others never land. Their records are the
    publication's, which the lake holds. The download is released only when a refetch reproduces it: the server still
    lists that path at the size and time it was fetched, and neither it nor the representation the lake holds is in a
    series `curation/snapshots.yml` declares as rewritten. A logical identity also groups editions (a corrected year
    republished in another directory); an older edition the server still lists is reproduced the same way."""
    from datetime import UTC, datetime

    from .persist.versions import current_digest
    from .snapshot import _keeps, declared_series

    catalog, blobs, root = pipeline.catalog, pipeline.blobs, Path(pipeline.settings.lake_dir)
    base = pipeline.settings.base_path.rstrip("/")
    today = datetime.now(UTC).date()
    rewritten = [(f"{base}/{d.strip('/')}/", spec) for spec in declared_series().values() for d in spec["directories"]]

    def rewrites(path: str) -> bool:
        return any(path.startswith(prefix) and _keeps(spec, path.rsplit("/", 1)[1], today) for prefix, spec in rewritten)

    logical = {str(r["path"]): str(r["logical_id"] or r["path"]) for r in catalog.query(
        "SELECT path, logical_id FROM file_facts WHERE logical_id IS NOT NULL")}
    by_logical: dict[str, list[str]] = {}
    for path, key in logical.items():
        by_logical.setdefault(key, []).append(path)
    listed = {str(r["path"]): (r["size"], str(r["modified"] or "")) for r in catalog.query(
        "SELECT path, size, modified FROM files WHERE gone_at IS NULL")}
    out = {"released": 0, "bytes": 0, "kept_rewritten": 0, "kept_not_reproducible": 0, "locked": 0}
    for row in catalog.query("SELECT sha256, source_path FROM fetches GROUP BY sha256, source_path"):
        sha, path = str(row["sha256"]), str(row["source_path"])
        blob = blobs.path_for(sha)
        if not blob.is_file() or path not in logical or current_digest(catalog, root, path)[0] is not None:
            continue
        holders = [p for p in by_logical.get(logical[path], ()) if p != path and current_digest(catalog, root, p)[0]]
        if not holders:
            continue
        if any(rewrites(p) for p in [path, *holders]):
            out["kept_rewritten"] += 1
            continue
        from .discovery.listing import same_instant

        fetched = catalog.query("SELECT remote_size, remote_modified FROM fetches WHERE source_path = ? AND sha256 = ? "
                                "ORDER BY id DESC LIMIT 1", (path, sha))[0]
        now = listed.get(path)
        if now is None or (now[0] is not None and fetched["remote_size"] is not None
                           and int(now[0]) != int(fetched["remote_size"])) or not (
                fetched["remote_modified"] and now[1] and same_instant(str(fetched["remote_modified"]), now[1])):
            out["kept_not_reproducible"] += 1
            continue
        size = blob.stat().st_size
        if not dry_run:
            try:
                blob.unlink()
            except PermissionError:
                out["locked"] += 1
                continue
        out["released"] += 1
        out["bytes"] += size
    return out
