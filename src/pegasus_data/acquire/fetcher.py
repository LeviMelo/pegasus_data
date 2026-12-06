"""Bounded-concurrency fetch with retry, resume, and skip-if-unchanged.

The skip rule is deliberately conservative. A file is considered unchanged, and
therefore skipped, only when the catalog holds a blob for that path **and** the
listing's ``size``/``modified`` still match what the catalog recorded when that
blob was fetched. Absent that evidence we re-fetch and let content addressing
settle it — DATASUS republishes old competências silently, and a wrong skip is
invisible downstream.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC

from ..catalog.store import CatalogStore
from ..discovery.ftp_client import FtpClient
from ..discovery.listing import same_instant
from ..progress import (
    DEFAULT_HEARTBEAT,
    DEFAULT_STALL_TIMEOUT,
    Heartbeat,
    StageProgress,
)
from .cache import BlobStore

#: A public, byte-identical copy of /dissemin/publicos (Raphael Saldanha's S3
#: mirror; https://rfsaldanha.github.io/data-projects/s3-datasus-ftp-mirror.html).
#: Used only when the FTP transfer has failed, only for a file whose size the
#: catalog's listing of the DATASUS server gives, and only when the mirror's
#: copy has exactly that size; it is recorded as ``mirror:<url>``, never as an
#: FTP fetch (ADR-0122). 8 of 8 files compared byte for byte were identical
#: (2026-10-03); CIHA is not mirrored.
MIRROR_HOST = "datasus-ftp-mirror.nyc3.digitaloceanspaces.com"
MIRROR_PREFIX = "/dissemin/publicos"


@dataclass(slots=True)
class FetchResult:
    path: str
    sha256: str | None
    byte_size: int
    skipped: bool = False
    error: str | None = None
    elapsed_ms: float = 0.0
    #: Something true about a SUCCESSFUL fetch that the caller should know (the listing was stale).
    note: str | None = None


@dataclass(slots=True)
class FetchStats:
    requested: int = 0
    fetched: int = 0
    skipped: int = 0
    failed: int = 0
    #: Bytes actually pulled over the network, and bytes served from the local
    #: content-addressed store. Reporting one number for both let a fully warm
    #: request claim megabytes "downloaded" with the network untouched.
    bytes_from_cache: int = 0
    #: Workers that could not establish a connection at all. Distinct from
    #: `failed`, which counts PATHS.
    workers_lost: int = 0
    #: Paths still outstanding when the batch was abandoned on a stall. Not
    #: failures — nothing was decided about them — and counted apart so a
    #: caller can retry exactly those.
    stalled: int = 0
    bytes_fetched: int = 0
    #: Batch/worker observations that are not failed requested paths. Keeping
    #: them out of ``errors`` prevents a lost redundant worker from turning a
    #: fully acquired request into a false partial result.
    diagnostics: list[tuple[str, str]] = field(default_factory=list)
    #: Terminal failures for concrete requested paths only.
    errors: list[tuple[str, str]] = field(default_factory=list)


def _record(stats: FetchStats, result: FetchResult) -> None:
    """Fold one result into the batch's accounting. Caller holds the lock.

    Three outcomes that must not be conflated: a failure names itself, a cache
    hit moves bytes that never crossed the network, and only a real transfer
    counts as fetched. Reporting a warm request as megabytes "downloaded" is
    what HI-17 was.
    """
    if result.note:
        stats.diagnostics.append((result.path, result.note))
    if result.error:
        stats.failed += 1
        stats.errors.append((result.path, result.error))
    elif result.skipped:
        stats.skipped += 1
        stats.bytes_from_cache += result.byte_size
    else:
        stats.fetched += 1
        stats.bytes_fetched += result.byte_size


#: What "already have it" means. The default was never wrong, only unstated:
#: a warm fetch deliberately avoids the network, so "current" has always meant
#: *current according to the last crawl*, not *current on DATASUS now*. That is
#: a defensible offline/reproducibility policy and a surprising implicit one,
#: because this project explicitly treats republication under the same pathname
#: as a real possibility — so a same-path republication after your last crawl
#: is reused indefinitely without a word.
REFRESH_POLICIES: dict[str, str] = {
    "catalog": "trust the last crawl; no network for a file already stored (default)",
    "never": "use any stored copy, even one the catalog says is out of date",
    "remote": "ask the server for SIZE/MDTM before reusing a stored copy",
}


class Fetcher:
    """Pulls a work-list of paths over N FTP connections into the blob store."""

    def __init__(
        self,
        catalog: CatalogStore,
        blobs: BlobStore,
        *,
        host: str,
        concurrency: int = 8,
        timeout: int = 60,
        max_retries: int = 4,
        backoff_base: float = 1.5,
        stall_timeout: float = DEFAULT_STALL_TIMEOUT,
        heartbeat_interval: float = DEFAULT_HEARTBEAT,
        refresh: str = "catalog",
        mirror: bool = True,
    ) -> None:
        self.catalog = catalog
        self.blobs = blobs
        #: ``False`` makes the DATASUS server the only source. A snapshot
        #: records what DATASUS held at a moment, and the mirror can lag it.
        self.use_mirror = mirror
        if refresh not in REFRESH_POLICIES:
            raise ValueError(
                f"unknown refresh policy {refresh!r}; choose one of "
                + ", ".join(f"{k!r} ({v})" for k, v in REFRESH_POLICIES.items())
            )
        #: See REFRESH_POLICIES. Stored rather than passed per call so every
        #: door into this fetcher answers the freshness question the same way.
        self.refresh = refresh
        self.host = host
        self.concurrency = max(1, concurrency)
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        #: How long the batch may go with no path completing before it gives up.
        #: Per-*path* time is already bounded by the socket timeout and retries;
        #: this bounds the case those cannot see — every worker alive, nothing
        #: finishing.
        self.stall_timeout = stall_timeout
        self.heartbeat_interval = heartbeat_interval
        #: What the last :meth:`ensure` actually did. Kept so callers can report
        #: cache hits, failures and stale fallbacks instead of inferring them.
        self.last_stats: FetchStats | None = None
        self.last_stale: list[str] = []
        #: Set when an FTP transfer failed and the mirror served the file: the
        #: rest of this fetcher's paths try the mirror first, instead of
        #: spending ~95 s of FTP retries each on a data channel that is down.
        #: A new fetcher inherits it from the data home's own fetch history,
        #: so every query of an outage does not first wait out the FTP again.
        self.mirror_first = self._outage_recent()

    #: How recent a mirror-served fetch must be for a new fetcher to go to the
    #: mirror first.
    MIRROR_FIRST_WINDOW_S = 30 * 60

    def _outage_recent(self) -> bool:
        """Was the data home's latest fetch served by the mirror, within the window?"""
        from datetime import datetime

        try:
            rows = self.catalog.query(
                "SELECT serving_method, fetched_at FROM fetches ORDER BY fetched_at DESC LIMIT 1")
        except Exception:  # noqa: BLE001 - an old or empty catalog has no history
            return False
        if not rows or not str(rows[0]["serving_method"] or "").startswith("mirror:"):
            return False
        try:
            when = datetime.fromisoformat(str(rows[0]["fetched_at"]).replace("Z", "+00:00"))
        except ValueError:
            return False
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return (datetime.now(UTC) - when).total_seconds() <= self.MIRROR_FIRST_WINDOW_S

    # ------------------------------------------------------------------ policy

    def known_current(self, paths: Sequence[str]) -> dict[str, str]:
        """The digest each path is judged current at, without its bytes on disk.

        A build asks this before fetching: a partition built from these exact
        digests is reused, so a pruned blob is fetched again only when its
        partition must be rewritten. Under ``refresh="remote"`` nothing is
        judged without asking the server, so nothing is answered here.
        """
        if self.refresh == "remote":
            return {}
        out: dict[str, str] = {}
        for path in paths:
            digest = self._should_skip(path, require_blob=False)
            if digest:
                out[path] = str(digest)
        return out

    def _should_skip(
        self,
        path: str,
        *,
        client: FtpClient | None = None,
        live: tuple[int | None, str | None] | None = None,
        require_blob: bool = True,
    ) -> str | None:
        """Return an existing digest when the file is judged unchanged.

        Judged against what ``self.refresh`` names — see :data:`REFRESH_POLICIES`.
        ``require_blob=False`` answers from the fetch history alone, for a blob
        evicted after its lake partition was verified (``pegasus-data prune``).
        """
        rows = self.catalog.query(
            """
            SELECT f.sha256 AS sha, f.byte_size AS bytes, fi.size AS listed_size,
                   fi.modified AS listed_mtime, f.fetched_at AS fetched_at,
                   f.remote_size AS then_size, f.remote_modified AS then_mtime
              FROM fetches f
              JOIN files fi ON fi.path = f.source_path
             WHERE f.source_path = ?
             ORDER BY f.fetched_at DESC, f.id DESC LIMIT 1
            """,
            (path,),
        )
        if not rows:
            return None
        row = rows[0]
        digest = row["sha"]
        if not digest or (require_blob and not self.blobs.has(digest)):
            return None
        if self.refresh == "never":
            # Reproducibility over currency, stated outright: whatever is
            # stored answers, even when the catalog already knows it is stale.
            return str(digest)
        listed_size = row["listed_size"]
        listed_mtime = row["listed_mtime"]
        if self.refresh == "remote" and (live is not None or client is not None):
            # ASK THE SERVER. Two commands per file, so it is opt-in, but it is
            # the only policy under which "unchanged" is a claim about DATASUS
            # rather than about our last crawl. The caller may already hold that
            # observation — it has to be the SAME one the transfer is validated
            # against, or a republication is detected and then rejected.
            if live is not None:
                live_size, live_mtime = live
            else:
                try:
                    live_size, live_mtime = client.stat(path)  # type: ignore[union-attr]
                except Exception:  # noqa: BLE001 - unreachable is not proof of change
                    live_size, live_mtime = None, None
            if live_size is not None or live_mtime is not None:
                listed_size = live_size if live_size is not None else listed_size
                listed_mtime = live_mtime if live_mtime is not None else listed_mtime

        # THEN versus NOW, which is what the policy always claimed to do. It
        # used to compare the current listing's size against the stored blob's
        # byte count — a different question — and merely check that a modified
        # time existed. A republication whose byte count happens to match was
        # therefore skipped despite changed contents.
        then_size, then_mtime = row["then_size"], row["then_mtime"]
        if then_size is not None or then_mtime is not None:
            if (
                then_size is not None
                and listed_size is not None
                and int(then_size) != int(listed_size)
            ):
                return None
            if (
                then_mtime is not None
                and listed_mtime is not None
                and not same_instant(str(then_mtime), str(listed_mtime))  # the server's two clocks
            ):
                return None
            if then_mtime is None and listed_mtime is not None:
                # The server started reporting a time we cannot compare against.
                return None
            return digest

        # Fetched before this catalog recorded the listing it trusted. Fall back
        # to the old, weaker comparison rather than re-downloading everything.
        if listed_size is not None and row["bytes"] is not None and int(listed_size) != int(row["bytes"]):
            return None
        if listed_size is None and listed_mtime is None:
            # No change signal at all: content addressing is the only answer, so
            # re-fetch rather than trust an old copy.
            return None
        return digest

    def _listing(self, path: str) -> tuple[int | None, str | None]:
        """What the catalog's listing currently says about this path."""
        rows = self.catalog.query(
            "SELECT size, modified FROM files WHERE path = ?", (path,)
        )
        if not rows:
            return None, None
        return rows[0]["size"], rows[0]["modified"]

    # ------------------------------------------------------------------- run

    def _settle_from_cache(
        self,
        paths: Sequence[str],
        *,
        force: bool,
        stats: FetchStats,
        emit: Callable[[FetchResult], None],
    ) -> list[str]:
        """Answer everything already on disk, and return only what needs a socket.

        Runs BEFORE any connection is opened, which is exactly why
        ``refresh="remote"`` cannot be settled here: asking the server requires
        the socket this step exists to avoid. Under that policy nothing is
        pre-settled, and each worker re-checks with its own client in hand.

        Every worker used to construct an
        FtpClient and connect() before taking anything off the queue, so a
        request whose bytes were already on the SSD still opened up to eight FTP
        sessions that did no work — and failed outright when DATASUS was
        unreachable. `_should_skip` reads the catalog, not the network, so it
        can answer first.
        """
        if self.refresh == "remote":
            return list(paths)
        pending: list[str] = []
        for path in paths:
            digest = None if force else self._should_skip(path)
            if not digest:
                pending.append(path)
                continue
            size = self.blobs.path_for(digest).stat().st_size
            stats.skipped += 1
            stats.bytes_from_cache += size
            emit(FetchResult(path=path, sha256=digest, byte_size=size, skipped=True))
        return pending

    def fetch_many(
        self,
        paths: Sequence[str],
        *,
        force: bool = False,
        on_result: Callable[[FetchResult], None] | None = None,
    ) -> FetchStats:
        stats = FetchStats(requested=len(paths))
        if not paths:
            return stats

        lock = threading.Lock()

        def _emit(result: FetchResult) -> None:
            """Hand a result to the caller without letting it kill the worker.

            `on_result` used to be called bare inside the worker. A callback that
            raised took the thread with it, the exception never reached the
            caller, and the batch either limped on with fewer workers or reached
            a stall that named nothing.
            """
            if on_result is None:
                return
            try:
                on_result(result)
            except Exception as exc:  # noqa: BLE001 - a caller's bug, not ours
                with lock:
                    stats.diagnostics.append(
                        (result.path, f"on_result callback raised: {exc}")
                    )

        # ------------------------------------------------------------------
        # Settle the cache BEFORE opening a socket.
        #
        # Every worker used to construct an FtpClient and connect() before it
        # took anything off the queue, so a request whose bytes were already on
        # the SSD still opened up to eight FTP sessions that did no work — and
        # failed outright when DATASUS was unreachable. `_should_skip` reads the
        # catalog, not the network, so it can answer first.
        # ------------------------------------------------------------------
        pending = self._settle_from_cache(paths, force=force, stats=stats, emit=_emit)
        if not pending:
            return stats

        work: queue.Queue[str | None] = queue.Queue()
        for p in pending:
            work.put(p)
        #: Set when the batch is abandoned, so a worker stops taking new paths
        #: instead of continuing to write blobs and catalog rows after
        #: `fetch_many` has returned and the caller has moved on.
        cancelled = threading.Event()
        #: Paths from `pending` that reached a terminal state. Counted here and
        #: nowhere else, because the completion test below compares against
        #: `len(pending)` — the NETWORK MISSES — and `stats.skipped` already
        #: holds every cache hit settled before a socket was opened. Adding
        #: those to the numerator made a warm-heavy batch finish early: 7 hits
        #: plus 1 real fetch satisfies `>= 5 pending`, and the other four misses
        #: were abandoned with no error and no failure recorded, so the caller
        #: got a short table that looked complete.
        terminal = [0]
        _last_seen = [0]
        _last_moved = [time.monotonic()]
        #: Set by a worker when a path ends or the worker leaves, so the scheduler wakes at once instead of
        #: finding out on its next 0.25 s poll.
        moved = threading.Event()

        def worker() -> None:
            client = FtpClient(
                self.host,
                timeout=self.timeout,
                max_retries=self.max_retries,
                backoff_base=self.backoff_base,
            )
            try:
                client.connect()
            except Exception as exc:
                # Record and LEAVE. This used to drain the shared queue and mark
                # every path it saw as failed, on the reasoning that `work.join()`
                # would otherwise hang — but the scheduler below polls and never
                # joins the queue. So one worker losing its connection could empty
                # the queue and fail a batch that seven healthy workers were
                # about to complete.
                with lock:
                    stats.workers_lost += 1
                    stats.diagnostics.append(("<connect>", str(exc)))
                moved.set()
                return
            try:
                while not cancelled.is_set():
                    try:
                        path = work.get(timeout=0.25)
                    except queue.Empty:
                        continue
                    try:
                        if path is None:
                            return
                        try:
                            result = self._fetch_one(client, path, force=force)
                        except Exception as exc:  # noqa: BLE001 - this path failed; the worker and the batch go on
                            # A staged-size mismatch, a locked catalog or a full disk used to end the thread with the
                            # path in neither `errors` nor `diagnostics`, and the pool one worker short.
                            result = self._failed(path, exc)
                        with lock:
                            _record(stats, result)
                        _emit(result)
                    finally:
                        # In `finally`, so a path taken off the queue counts
                        # exactly once whatever happened to it. A path that
                        # somehow escaped `_fetch_one`'s own handler would
                        # otherwise leave the batch waiting for a completion
                        # that can never arrive.
                        with lock:
                            terminal[0] += 1
                        work.task_done()
                        moved.set()
            finally:
                moved.set()
                client.close()

        # One session per path at most: each connects, logs in and sends FEAT and SYST before it looks at the queue,
        # so a single missing file used to cost eight logins, seven of them idle.
        threads = [
            threading.Thread(target=worker, daemon=True, name=f"fetch-{i}")
            for i in range(min(self.concurrency, len(pending)))
        ]
        for t in threads:
            t.start()

        # NOT `work.join()`. An unbounded join is what turned one stalled FTP
        # transfer into a fifty-minute silence with no output and no error: the
        # queue never reported finished, so the call never returned and nothing
        # said why. Poll instead, so the wait is bounded, a heartbeat can report
        # what is outstanding, and a stall ends the batch with the remaining
        # paths recorded rather than ending the run.
        progress = StageProgress(stage="fetch", total=len(pending))
        deadline_hit = False
        with Heartbeat(progress, interval=self.heartbeat_interval):
            while True:
                with lock:
                    done = terminal[0]
                    progress.failed = stats.failed
                    progress.completed = max(0, done - stats.failed)
                    lost = stats.workers_lost
                if done >= len(pending):
                    break
                if lost >= len(threads) or all(not t.is_alive() for t in threads):
                    # Nothing is left to do the work. Waiting for the stall
                    # timeout would only delay saying so.
                    break
                if done > _last_seen[0]:
                    _last_seen[0] = done
                    _last_moved[0] = time.monotonic()
                elif time.monotonic() - _last_moved[0] > self.stall_timeout:
                    deadline_hit = True
                    break
                moved.wait(0.25)
                moved.clear()

        if deadline_hit:
            cancelled.set()
            outstanding = max(0, len(pending) - terminal[0])
            stats.stalled = outstanding
            message = (
                f"fetch stalled: no path completed in {self.stall_timeout:.0f}s; "
                f"{outstanding} of {len(pending)} still outstanding"
            )
            stats.diagnostics.append(("<stall>", message))
            self.catalog.log_event("fetch", "batch abandoned on stall", level="error", detail=message)

        cancelled.set()
        for _ in threads:
            work.put(None)
        for t in threads:
            t.join(timeout=5)
        if any(t.is_alive() for t in threads):
            # Say so rather than let a late blob write surprise the caller.
            stats.diagnostics.append(
                ("<workers>", "some fetch workers did not stop within 5s of being cancelled")
            )
        return stats

    def _failed(self, path: str, exc: BaseException) -> FetchResult:
        """A path whose fetch raised something `_fetch_one` did not expect: named, recorded as a gap, never lost."""
        error = f"{type(exc).__name__}: {exc}"
        try:
            self.blobs.staging_path(path).unlink(missing_ok=True)
            self.catalog.record_gap(path, kind="fetch", methods=("RETR", "store"), error=error)
        except Exception:  # noqa: BLE001 - the catalog is what failed; the error still reaches `stats.errors`
            pass
        return FetchResult(path=path, sha256=None, byte_size=0, error=error)

    def _fetch_one(self, client: FtpClient, path: str, *, force: bool) -> FetchResult:
        # ONE observation of the server, used for BOTH decisions. Under
        # refresh="remote" the freshness check asked the server for the live
        # size, then the transfer was validated against the CATALOG's older
        # size — so a legitimate DATASUS republication that changed length was
        # correctly detected as changed, downloaded, and then rejected as
        # truncated. The file was right and the yardstick was stale.
        live: tuple[int | None, str | None] | None = None
        if self.refresh == "remote":
            try:
                live = client.stat(path)
            except Exception:  # noqa: BLE001 - an unreachable server is not proof of change
                live = None
        if not force:
            existing = self._should_skip(path, client=client, live=live)
            if existing:
                size = self.blobs.path_for(existing).stat().st_size
                return FetchResult(path=path, sha256=existing, byte_size=size, skipped=True)
        # The listing is a local catalog row, and knowing the expected size lets
        # the transfer below reject a short or spliced file.
        remote_size, remote_modified = self._listing(path)
        if live is not None:
            # The server's own answer outranks the last crawl's.
            live_size, live_modified = live
            if live_size is not None:
                remote_size = live_size
            if live_modified is not None:
                remote_modified = live_modified
        started = time.perf_counter()
        staged = self.blobs.staging_path(path)
        served = self._from_mirror(path, staged, remote_size) if self.mirror_first else None
        if served is None:
            try:
                byte_size, digest = client.retrieve_to_file(
                    path, staged, expected_size=remote_size
                )
                served = (byte_size, digest, "ftp:RETR")
            except Exception as exc:
                # The partial stays only if a retry could still use it; a failure
                # that got here has already exhausted the retries.
                staged.unlink(missing_ok=True)
                error = f"{type(exc).__name__}: {exc}"
                served = self._from_mirror(path, staged, remote_size)
                if served is None:
                    self.catalog.record_gap(path, kind="fetch", methods=("RETR", "mirror"), error=error)
                    return FetchResult(path=path, sha256=None, byte_size=0, error=error)
                self.mirror_first = True
        byte_size, digest, serving = served
        note = None
        if serving == "ftp:RETR" and remote_size is not None and byte_size != remote_size:
            # `retrieve_to_file` accepts a whole transfer only when the server itself measures the file at the length
            # it sent: the listing is stale (republished since the last crawl). The copy is recorded at the length the
            # server gave; until a re-crawl the stale listing will judge it changed.
            note = (
                f"listing says {remote_size} bytes, the server delivered and confirms {byte_size}: "
                "republished since the last crawl; re-run `crawl`"
            )
            remote_size = byte_size
            remote_modified = client.modified_time(path) or remote_modified
        elapsed = (time.perf_counter() - started) * 1000
        digest = self.blobs.adopt(
            staged,
            digest,
            byte_size,
            source_path=path,
            serving_method=serving,
            elapsed_ms=elapsed,
            remote_size=remote_size,
            remote_modified=remote_modified,
        )
        self.catalog.resolve_gap(path)
        return FetchResult(path=path, sha256=digest, byte_size=byte_size, elapsed_ms=elapsed, note=note)

    def _from_mirror(self, path: str, staged, expected_size: int | None) -> tuple[int, str, str] | None:
        """The mirror's copy of ``path`` when, and only when, it has the size
        the DATASUS listing gives; streamed and hashed like an FTP transfer."""
        if expected_size is None or not self.use_mirror:
            return None
        from ..discovery.https_client import HttpsClient

        with HttpsClient(MIRROR_HOST, timeout=self.timeout, strip_prefix=MIRROR_PREFIX) as mirror:
            url = mirror.url(path)
            if url is None:
                return None
            try:
                size, digest = mirror.retrieve_to_file(path, staged, expected_size=expected_size)
            except Exception:  # noqa: BLE001 - absent from the mirror, unreachable or the wrong size: the gap stands
                return None
        return size, digest, f"mirror:{url}"

    # ------------------------------------------------------------- convenience

    def fetch_one(self, path: str, *, force: bool = False) -> FetchResult:
        """One file. Answers from the cache WITHOUT opening a connection.

        fetch_many() learned this and fetch_one() did not, so the single-file
        door still dialled DATASUS for a blob already on the SSD — and failed
        outright when the server was unreachable, for a request that needed no
        server at all.
        """
        if not force:
            existing = self._should_skip(path)
            if existing:
                size = self.blobs.path_for(existing).stat().st_size
                return FetchResult(path=path, sha256=existing, byte_size=size, skipped=True)
        client = FtpClient(self.host, timeout=self.timeout, max_retries=self.max_retries)
        try:
            client.connect()
            return self._fetch_one(client, path, force=force)
        finally:
            client.close()

    def ensure(
        self,
        paths: Iterable[str],
        *,
        allow_stale: bool = False,
        on_ready: Callable[[str, str], None] | None = None,
    ) -> dict[str, str]:
        """Fetch what is missing; return ``{path: digest}`` for what this run resolved.

        Driven by **this run's** decisions. It used to discard ``fetch_many``'s
        results and then ask ``blobs.known_for(p)`` for every path — a purely
        historical lookup that re-checks nothing. So a path whose freshness
        check said "stale, re-fetch", whose refresh then failed, still resolved
        to yesterday's blob and was decoded as though acquisition had succeeded.
        The code was most willing to use stale data exactly when its own logic
        said not to trust it.

        A digest is returned only when this run either verified a cache hit or
        completed a download. ``allow_stale=True`` restores the old behaviour
        for a caller who would rather have old data than none — and the paths it
        falls back on are recorded in :attr:`last_stale` so the decision can be
        reported rather than hidden.

        ``on_ready(path, digest)`` is called as each path lands (a cache hit at once, a download when it ends), from
        the fetch workers' threads, so a consumer can start on a file while the others are still on the wire.
        """
        wanted = list(dict.fromkeys(paths))
        resolved: dict[str, str] = {}
        failed: list[str] = []

        def _record(result: FetchResult) -> None:
            if result.sha256:
                resolved[result.path] = result.sha256
                if on_ready is not None:
                    on_ready(result.path, result.sha256)
            else:
                failed.append(result.path)

        stats = self.fetch_many(wanted, on_result=_record)
        self.last_stats = stats
        self.last_stale = []

        if allow_stale:
            for path in wanted:
                if path in resolved:
                    continue
                digest = self.blobs.known_for(path)
                if digest:
                    resolved[path] = digest
                    self.last_stale.append(path)
        return resolved
