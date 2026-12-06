"""One durability model for every derived artifact.

The lake and the reference tables are both *derived* — rebuildable from the
catalog and the blob store — and both were rewritten in place by code that had
independently worked out how not to destroy the old copy before the new one
existed. They arrived at the same rule by different routes and expressed it
twice:

* a partition staged under a dotted name, validated for non-emptiness, then
  ``os.replace``d over the target;
* a reference tree staged in a sibling directory, then renamed over the old
  one, with a separate merge path for a scoped rebuild.

Two implementations of one rule is how they drift, and it is the reason the
recovery logic in each had to be reasoned about separately. The rule itself is
short enough to state once:

**A derived artifact is replaced only by an artifact that already exists in
full.** Until the swap, the old one is intact and readable. After a failure,
the old one is still intact and no debris is left for the next run to trip
over.

These helpers do not make the swap *transactional* across artifacts — nothing
here spans two targets — and they do not pretend to. They make each individual
replacement atomic, which is the property both call sites were hand-rolling.
"""

from __future__ import annotations

import os
import shutil
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

__all__ = ["LakeReadOnlyError", "guard_lake_write", "lake_readonly", "prune_dead_staging", "publish", "staged_file", "staged_tree"]

#: With this set (``1``), the lake is borrowed read-only: nothing under ``settings.lake_dir`` may be written, renamed
#: or deleted, and the cube cache moves to ``<work>/cubes`` (`cubes._cached`). An experiment run in a scratch home over
#: the real lake sets it; its loaders had rebuilt and pruned 11 cubes of the real lake (T5b, 2026-12-05).
LAKE_READONLY_ENV = "PEGASUS_LAKE_READONLY"


class LakeReadOnlyError(PermissionError):
    """A write, rename or delete under the lake while ``PEGASUS_LAKE_READONLY`` is set."""


def lake_readonly() -> bool:
    return os.environ.get(LAKE_READONLY_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def guard_lake_write(path: str | Path) -> None:
    """Raise `LakeReadOnlyError` when the lake is read-only and ``path`` is under it. A no-op when the flag is unset."""
    if not lake_readonly():
        return
    from ..config import load_settings

    lake = Path(load_settings().lake_dir).resolve()
    target = Path(path).resolve()
    if target == lake or lake in target.parents:
        raise LakeReadOnlyError(f"{target} is under the lake {lake}, which is read-only ({LAKE_READONLY_ENV}=1): "
                                "write to the data home's own work folder instead")

#: Pauses (seconds) between attempts to rename or remove a tree. On Windows a reader holding any file of the tree open
#: (a ParquetFile, a DuckDB scan) makes the rename fail with ``PermissionError`` until it lets go; a query is short, so a
#: few seconds of patience turns a build-aborting error into a delay. The sum is the longest a swap waits.
_SWAP_PAUSES = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6, 3.2)


def _retry_on_permission(action: Callable[[], object], pauses: Sequence[float] = _SWAP_PAUSES) -> None:
    """Run ``action`` (a rename or a removal), retrying after each of ``pauses`` while the OS reports the tree in use;
    the last attempt's ``PermissionError`` is raised."""
    for pause in pauses:
        try:
            action()
            return
        except PermissionError:
            time.sleep(pause)
    action()


def publish(staged: str | Path, target: str | Path, *, pauses: Sequence[float] = ()) -> None:
    """Put the finished file ``staged`` in place of ``target`` in one atomic rename (``os.replace``).

    On Windows the rename fails with ``PermissionError`` while a reader holds ``target`` open (ADR-0241): ``pauses`` are
    the seconds to wait before each new attempt, none by default; the last attempt's error is the caller's to handle
    (a content-addressed store treats it as "the same bytes are already there"). The caller wrote ``staged`` beside
    ``target`` and owns its removal on failure."""
    _retry_on_permission(lambda: os.replace(staged, target), pauses)


def move_in(source: str | Path, target: str | Path) -> None:
    """Move a finished file or folder to ``target``, which may be on another volume: the bytes arrive under a
    temporary name beside ``target`` and take its name in one rename, so a move that dies leaves no half-written
    ``target`` (a content-addressed blob cut short would be trusted for its name). A file at ``target`` is replaced;
    a folder there must be gone first (``os.replace`` does not replace a folder that holds anything)."""
    source, target = Path(source), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    arriving = target.with_name(f"{target.name}.{os.getpid()}.arriving")
    try:
        shutil.move(str(source), str(arriving))
        os.replace(arriving, target)
    except BaseException:
        if arriving.is_dir():
            shutil.rmtree(arriving, ignore_errors=True)
        else:
            arriving.unlink(missing_ok=True)
        raise


def _remove_tree(path: Path) -> None:
    """Remove a directory tree, waiting out readers that still hold a file open; never raises (a tree that cannot be
    removed is left for ``prune_dead_staging``, and it sits where no reader's glob reaches)."""
    for pause in _SWAP_PAUSES:
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(pause)
    shutil.rmtree(path, ignore_errors=True)


@contextmanager
def staged_file(target: Path, *, require_nonempty: bool = True) -> Iterator[Path]:
    """Yield a path to write; on clean exit it atomically becomes ``target``.

    The staging name is dotted and does NOT carry the target's suffix, because
    a reader scanning the directory mid-write must not be able to pick it up —
    a half-written `.parquet` in a Hive partition is a file `ds.dataset()` will
    happily try to read.

    ``require_nonempty`` refuses a swap when the writer produced nothing. A
    zero-byte file replacing a good partition is worse than no write at all: it
    reads as an empty dataset rather than as a failure.
    """
    target = Path(target)
    guard_lake_write(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    token = f"{os.getpid()}-{uuid.uuid4().hex[:10]}"
    staged = target.parent / f".{target.name}.__staging__.{token}"
    # Reclaim the deterministic name used by older releases.  Current writers
    # never share a path, so an in-flight writer cannot be mistaken for stale.
    legacy = target.parent / f".{target.name}.staging"
    if legacy.exists():
        legacy.unlink()
    try:
        yield staged
        if require_nonempty and (not staged.exists() or staged.stat().st_size == 0):
            raise OSError(f"staged artifact {staged} is empty after write")
        publish(staged, target)
    finally:
        # A failed write must not leave debris behind; the old artifact is
        # still there and still valid.
        if staged.exists():
            staged.unlink()


def _merge_units(staging: Path, depth: int) -> Iterator[Path]:
    """Directories at ``depth`` below ``staging`` — the units a merge replaces.

    A directory shallower than ``depth`` that has no subdirectories of its own
    is yielded too. Otherwise a staged tree that happens to be flatter than the
    merge depth would contribute nothing and its content would be dropped.
    """

    def walk(directory: Path, level: int) -> Iterator[Path]:
        if level == depth:
            yield directory
            return
        children = [c for c in sorted(directory.iterdir()) if c.is_dir()]
        if not children:
            yield directory
            return
        for child in children:
            yield from walk(child, level + 1)

    for entry in sorted(staging.iterdir()):
        if entry.is_dir():
            yield from walk(entry, 1)
        else:
            yield entry


@contextmanager
def staged_tree(
    target: Path,
    *,
    merge: bool = False,
    merge_depth: int | None = None,
    staging_root: Path | None = None,
) -> Iterator[Path]:
    """Yield a directory to fill; on clean exit it replaces ``target``.

    ``merge=False`` swaps the whole tree: the old one is renamed aside, the new
    one takes its place, and only then is the old one removed. A reader holding
    the old path keeps reading a complete tree the entire time.

    ``merge=True`` is for a SCOPED rebuild, which must not delete what it was
    not asked about. Only the subtrees the rebuild actually produced replace
    their counterparts; everything else is left alone. Swapping here would
    silently drop every table outside the scope — which is the whole failure
    this distinction exists to prevent.

    ``merge_depth`` says at WHICH level those subtrees live, and getting it
    wrong is destructive in exactly the way merging was meant to avoid. The
    reference warehouse is laid out ``<codelist>/system=<sys>/window=<w>``; a
    rebuild scoped to one system stages ``<codelist>/system=SIHSUS`` only, so
    merging at depth 1 replaces the whole ``<codelist>`` directory and deletes
    every OTHER system's copy of that codelist. The unit of replacement has to
    be the unit of scope. ``merge=True`` means depth 1; pass ``merge_depth``
    when the scope is deeper.

    ``staging_root`` puts the staged tree (and, in a whole-tree swap, the old one moved aside) in that directory instead
    of beside ``target``. A tree that others read through a recursive glob must pass a directory outside what the glob
    reaches: DuckDB's ``**/*.parquet`` walks hidden directories, so a ``.year=2020.__staging__...`` beside the
    partitions made every query on the family fail ("Hive partition mismatch") while it was written, and after a killed
    build, until the next build pruned it. It must be on the same volume as ``target`` (the swap is a rename).
    """
    if merge_depth is None:
        merge_depth = 1 if merge else 0
    target = Path(target)
    guard_lake_write(target)
    # UNIQUE per transaction. Deterministic names meant two rebuilds running at
    # once shared one staging directory and one backup slot: the second would
    # delete the first's staged tree mid-write, and both would try to move a
    # backup that the other had already consumed.
    token = f"{os.getpid()}-{uuid.uuid4().hex[:10]}"
    # hidden names (a leading dot): a reader discovering the tree beside a build in progress must not see them. Named
    # `year=2021.__staging__...` inside the lake's partitions, they made every concurrent read of the family infer
    # `year` as text and fail ("string vs int64"), 2026-10-09
    if staging_root is None:
        staging = target.with_name(f".{target.name}.__staging__.{token}")
        previous = target.with_name(f".{target.name}.__previous__.{token}")
    else:
        staging = Path(staging_root) / f"{target.name}.__staging__.{token}"
        previous = Path(staging_root) / f"{target.name}.__previous__.{token}"
    staging.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        yield staging
    except BaseException:
        _remove_tree(staging)
        raise

    if merge_depth and target.exists():
        # Each replaced subtree is moved ASIDE, not deleted, so a failure part
        # way through can put back what it took. Deleting first meant an error
        # on the third of five subtrees left two gone and three stale, with
        # nothing able to reconstruct either state.
        moved: list[tuple[Path, Path | None]] = []
        try:
            for unit in list(_merge_units(staging, merge_depth)):
                destination = target / unit.relative_to(staging)
                backup: Path | None = None
                if destination.exists():
                    backup = destination.with_name(f".{destination.name}.__old__.{token}")
                    destination.rename(backup)
                # Record the move BEFORE installing the replacement.  If the
                # install rename fails, the old subtree is already absent from
                # its canonical path and must be restored by rollback.
                moved.append((destination, backup))
                destination.parent.mkdir(parents=True, exist_ok=True)
                unit.rename(destination)
        except BaseException:
            for destination, backup in reversed(moved):
                if destination.exists():
                    shutil.rmtree(destination, ignore_errors=True)
                if backup is not None and backup.exists():
                    backup.rename(destination)
            _remove_tree(staging)
            raise
        for _destination, backup in moved:
            if backup is not None and backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
        _remove_tree(staging)
        return

    # Whole-tree swap. The old tree is moved aside rather than removed, so if
    # installing the replacement fails the previous one goes back. Both renames
    # are inside the guard: the first used to sit outside it, so a reader holding
    # the old partition open (Windows refuses the rename) raised with the fully
    # written staging tree left behind for good. A refused rename is retried
    # while the reader finishes; if it never does, the old tree is untouched,
    # nothing is left on disk, and the caller sees the error.
    had_target = target.exists()
    try:
        if had_target:
            _retry_on_permission(lambda: target.rename(previous))
        _retry_on_permission(lambda: staging.rename(target))
    except BaseException:
        if had_target and previous.exists() and not target.exists():
            _retry_on_permission(lambda: previous.rename(target))
        _remove_tree(staging)
        raise
    if previous.exists():
        _remove_tree(previous)


def prune_dead_staging(root: str | Path) -> int:
    """Remove the staging, previous and old trees under ``root`` whose writing process is gone (their name carries its
    pid): a build killed mid-write left them in place for good (four in the SIH lake, 2026-10-09). A live process's
    are kept. Returns how many were removed."""
    import re

    import psutil

    pattern = re.compile(r"\.__(staging|previous|old)__\.(\d+)-[0-9a-f]+$")
    removed = 0
    for path in Path(root).rglob("*.__*__.*"):
        m = pattern.search(path.name)
        if m is None or psutil.pid_exists(int(m.group(2))):
            continue
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
        removed += 1
    return removed
