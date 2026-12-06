"""HTTPS mirror probe and client ([V]1 in the architecture brief).

The brief hypothesised that an HTTPS mirror of the same tree might exist, which
would restore ``Content-Length``/``Last-Modified`` and give keep-alive instead of
FTP's per-transfer data channel.

**Measured 2026-08:** ``ftp.datasus.gov.br`` accepts nothing on :80 or :443 — the
connections time out. There is no HTTPS mirror on that host. The metadata problem
the mirror was supposed to solve is solved instead by parsing the IIS MS-DOS
``LIST`` dialect (see ``listing.py``), which carries size and mtime directly, and
by ``SIZE``/``MDTM`` per file.

**2026-10-03:** a third-party mirror does exist, off DATASUS's hosts: an S3
copy of ``/dissemin/publicos`` (``acquire.fetcher.MIRROR_HOST``), byte-identical on 8 of 8
files compared. ``HttpsClient`` serves it to the fetcher when an FTP transfer
fails (ADR-0122).

This module keeps the probe as a *runnable check* rather than a settled opinion,
because a mirror may appear later. ``probe_https_mirror`` writes its verdict into
``open_questions`` with the evidence attached, and ``HttpsClient`` is ready to
serve the crawl the moment a mirror answers.
"""

from __future__ import annotations

import socket
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from ..transport import SourceAbsent, download, request

#: Hosts worth trying, in order. The first is the FTP host itself; the others are
#: the public web faces DATASUS runs, which historically have *not* exposed
#: ``/dissemin`` but are cheap to check.
CANDIDATE_HOSTS: tuple[str, ...] = (
    "ftp.datasus.gov.br",
    "datasus.saude.gov.br",
    "arquivosdatasus.saude.gov.br",
)


@dataclass(slots=True)
class MirrorProbe:
    host: str
    reachable: bool
    status: int | None = None
    content_length: int | None = None
    last_modified: str | None = None
    sha256: str | None = None
    matches_ftp: bool | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "host": self.host,
            "reachable": self.reachable,
            "status": self.status,
            "content_length": self.content_length,
            "last_modified": self.last_modified,
            "sha256": self.sha256,
            "matches_ftp": self.matches_ftp,
            "error": self.error,
        }


@dataclass(slots=True)
class MirrorVerdict:
    available: bool
    host: str | None = None
    probes: list[MirrorProbe] = field(default_factory=list)

    def summary(self) -> str:
        if self.available:
            return f"HTTPS mirror available at {self.host}"
        reasons = "; ".join(f"{p.host}: {p.error or p.status}" for p in self.probes)
        return f"no HTTPS mirror reachable ({reasons})"


def _never(status: int) -> bool:
    """No status is retried here: a mirror that does not serve a path is a finding, and the caller has its own fallback."""
    return False


def _ask(url: str, method: str, timeout: float) -> httpx.Response:
    """One request through the package's transport (`transport.request`), never retried; a status of 400 or more raises
    `SourceAbsent`, a failed connection ``ConnectionError``."""
    return request(url, method=method, retries=0, timeout=timeout, retry_on=_never)


def _tcp_open(host: str, port: int, timeout: float = 8.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe_https_mirror(
    sample_paths: list[str],
    *,
    ftp_hashes: dict[str, str] | None = None,
    hosts: tuple[str, ...] = CANDIDATE_HOSTS,
    timeout: float = 20.0,
) -> MirrorVerdict:
    """Try each candidate host for the same tree.

    ``sample_paths`` are absolute FTP paths (``/dissemin/publicos/...``).
    ``ftp_hashes`` maps those paths to the SHA-256 of the payload fetched over
    FTP; when supplied, the probe compares payloads byte-for-byte, which is the
    verification procedure the brief specifies.
    """
    from ..acquire.cache import sha256_bytes

    probes: list[MirrorProbe] = []
    for host in hosts:
        if not _tcp_open(host, 443):
            probes.append(MirrorProbe(host=host, reachable=False, error="tcp 443 unreachable"))
            continue
        try:
            ok_host = False
            for path in sample_paths[:20]:
                url = f"https://{host}{path}"
                try:
                    head = _ask(url, "HEAD", timeout)
                except SourceAbsent as absent:
                    probes.append(MirrorProbe(host=host, reachable=True, status=absent.status, error="not served"))
                    break
                body = _ask(url, "GET", timeout)
                digest = sha256_bytes(body.content)
                expected = (ftp_hashes or {}).get(path)
                probes.append(
                    MirrorProbe(
                        host=host,
                        reachable=True,
                        status=body.status_code,
                        content_length=int(head.headers.get("content-length", 0)) or None,
                        last_modified=head.headers.get("last-modified"),
                        sha256=digest,
                        matches_ftp=None if expected is None else (digest == expected),
                    )
                )
                ok_host = True
            if ok_host:
                return MirrorVerdict(available=True, host=host, probes=probes)
        except Exception as exc:
            probes.append(MirrorProbe(host=host, reachable=True, error=f"{type(exc).__name__}: {exc}"))
    return MirrorVerdict(available=False, probes=probes)


class HttpsClient:
    """Fetch DATASUS paths over HTTPS when a mirror exists.

    Kept deliberately thin and interface-compatible with the parts of
    :class:`~pegasus_data.discovery.ftp_client.FtpClient` the fetcher uses, so
    swapping transports is a one-line change if a mirror appears. Every request goes through the package's one HTTP
    transport (`transport.request`, `transport.download`), never retried here: a failure is the caller's fallback.
    """

    def __init__(self, host: str, *, timeout: float = 60.0, strip_prefix: str = "") -> None:
        self.host = host
        self.timeout = timeout
        #: The part of a DATASUS path the mirror leaves out (an S3 copy of
        #: ``/dissemin/publicos`` keeps only what is below it).
        self.strip_prefix = strip_prefix

    def close(self) -> None:
        """Nothing to release: the transport's one client serves the process."""

    def __enter__(self) -> HttpsClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def url(self, path: str) -> str | None:
        """Where the mirror keeps ``path``; None for a path outside what it copies."""
        if self.strip_prefix:
            if not path.startswith(self.strip_prefix):
                return None
            path = path[len(self.strip_prefix):]
        return f"https://{self.host}/{path.lstrip('/')}"

    def head(self, path: str) -> Mapping[str, str]:
        """The headers the mirror answers for ``path``; a status of 400 or more raises `transport.SourceAbsent`."""
        return _ask(self.url(path) or "", "HEAD", self.timeout).headers

    def stat(self, path: str) -> tuple[int | None, str | None]:
        headers = self.head(path)
        length = headers.get("content-length")
        return (int(length) if length else None), headers.get("last-modified")

    def retrieve(self, path: str) -> bytes:
        return _ask(self.url(path) or "", "GET", self.timeout).content

    def retrieve_to_file(self, path: str, dest: Path, *, expected_size: int | None = None) -> tuple[int, str]:
        """Stream ``path`` to ``dest``, hashing as it lands; returns (size, sha256).

        The same contract as ``FtpClient.retrieve_to_file``: a file that ends at
        a length other than ``expected_size`` is deleted and raises.
        """
        url = self.url(path)
        if url is None:
            raise FileNotFoundError(f"{path} is outside what https://{self.host} mirrors")
        from ..acquire.cache import sha256_file

        dest.unlink(missing_ok=True)          # what an FTP attempt left there is not this transfer
        try:
            download(url, dest, timeout=self.timeout, attempts=1, keep_partial=False)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        size = dest.stat().st_size
        if expected_size is not None and size != expected_size:
            dest.unlink(missing_ok=True)
            raise ValueError(f"{url}: {size} bytes, the DATASUS listing says {expected_size}")
        return size, sha256_file(dest)
