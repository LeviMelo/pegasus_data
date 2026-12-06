"""Machine-wide admission control for decode workers.

Each process that reads DATASUS (a notebook, a script, an agent) owns its own
:class:`~pegasus_data.decode.isolation.DecoderPool`, so N processes meant 4N
simultaneous decoders and the sum, not any one pool, exhausted the RAM
(measured 2026-10-05: ten workers at 4-9 GB each on a 32 GB machine, the disk
paging at 100%). A decode job therefore takes a **slot** before it starts:

* slots are files under the temp directory, held with an OS lock that the OS
  drops when the holder dies, so a killed process never strands one;
* the number of slots is machine-wide: ``PEGASUS_DECODE_SLOTS``, else
  ``total RAM // 8 GB + 1`` clamped to 2..6 (4 on a 32 GB machine);
* once it holds a slot the job waits while physical memory available to the
  OS is under what it needs: its own estimate when the caller gives the
  source's size (`NEED_PER_BYTE` times the compressed bytes plus a worker's
  baseline), never more than the floor ``PEGASUS_MIN_FREE_GB``, else
  ``max(4 GB, 15%)``. A floor alone stalled every decode of the machine for
  hours while the waiting files needed a fraction of it (2026-10-09: a link
  year waited 5.5 h at 3-4 GB free).

A wait is bounded (``PEGASUS_ADMISSION_WAIT``, default 30 minutes): after that
the job runs anyway with a warning, because a decoder that never starts is a
worse failure than a slow machine.
"""

from __future__ import annotations

import os
import random
import sys
import tempfile
import time
import warnings
from contextlib import contextmanager
from pathlib import Path

import psutil

__all__ = ["admitted", "available_memory", "free_floor_bytes", "slot_count", "total_memory"]

_GIB = 1024**3
#: a decode's peak memory per compressed byte of its source: a 16.3 MB SIH DBC peaked at 450 MB in its worker, the full
#: job of 221,477 rows (evaluation 2026-10-05-decode-memory), 28x; 30 with a margin
NEED_PER_BYTE = 30
#: a worker's own baseline beside what it decodes
WORKER_BASE = _GIB // 2


def available_memory() -> int:
    """Bytes of memory a process can take now: the one question every floor asks. The lesser of the physical memory
    the OS can give (psutil's ``available``) and, on Windows, the commit still free: an allocation is refused at the
    commit limit however much physical memory is idle, and with a full disk the page file cannot grow. On
    2026-12-06 the lake's re-encode admitted workers on 6 GB of physical memory while 1 GB of commit was free, and
    the machine guard killed them thirty times."""
    physical = psutil.virtual_memory().available
    commit = _commit_free()
    return physical if commit is None else min(physical, commit)


def _commit_free() -> int | None:
    """Bytes of commit charge still free (Windows' ``ullAvailPageFile``); None where the OS has no such limit."""
    if os.name != "nt":
        return None
    import ctypes

    class _Status(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    *[(n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                                       "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                                       "ullAvailExtendedVirtual")]]

    status = _Status()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullAvailPageFile)


def total_memory() -> int:
    """Bytes of physical memory the machine has."""
    return psutil.virtual_memory().total


def _env_number(name: str, text: str) -> float:
    """An environment variable's number, with a point or a pt-BR comma (`normalize.types.number`); not a number raises."""
    from ..normalize.types import number

    value = number(text)
    if value is None:
        raise ValueError(f"{name}={text!r} is not a number")
    return value


def slot_count() -> int:
    override = os.environ.get("PEGASUS_DECODE_SLOTS")
    if override:
        return max(1, int(override))
    return max(2, min(6, total_memory() // (8 * _GIB) + 1))


def decode_workers() -> int:
    """Decoder processes per pool: as many as the machine-wide slots, which bound them in any case."""
    return slot_count()


def free_floor_bytes() -> int:
    override = os.environ.get("PEGASUS_MIN_FREE_GB")
    if override:
        return int(_env_number("PEGASUS_MIN_FREE_GB", override) * _GIB)  # pt-BR shells write 0,2
    return int(max(4 * _GIB, 0.15 * total_memory()))


def _slot_dir() -> Path:
    path = Path(os.environ.get("PEGASUS_DECODE_SLOT_DIR") or Path(tempfile.gettempdir()) / "pegasus_data_decode_slots")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _try_lock(handle) -> bool:  # noqa: ANN001
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle) -> None:  # noqa: ANN001
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _acquire_slot(deadline: float):  # noqa: ANN202
    directory, count = _slot_dir(), slot_count()
    while True:
        order = list(range(count))
        random.shuffle(order)
        for index in order:
            handle = open(directory / f"slot-{index}.lock", "a+b")  # noqa: SIM115 - held until release
            if _try_lock(handle):
                return handle
            handle.close()
        if time.monotonic() > deadline:
            return None
        time.sleep(0.2 + random.random() * 0.3)


@contextmanager
def admitted(label: str = "", size: int | None = None):  # noqa: ANN201
    """Hold a machine-wide decode slot, and start only when memory allows: the source's own need when its compressed
    ``size`` is given (`NEED_PER_BYTE`), capped by the floor (`free_floor_bytes`), else the floor."""
    wait = _env_number("PEGASUS_ADMISSION_WAIT", os.environ.get("PEGASUS_ADMISSION_WAIT", "1800"))
    started = time.monotonic()
    deadline = started + wait
    handle = _acquire_slot(deadline)
    try:
        floor = free_floor_bytes() if size is None else min(free_floor_bytes(), size * NEED_PER_BYTE + WORKER_BASE)
        while available_memory() < floor:
            if time.monotonic() > deadline:
                warnings.warn(
                    f"decode of {label or 'a source'} started with only "
                    f"{available_memory() / _GIB:.1f} GiB free after waiting {wait:.0f}s",
                    ResourceWarning, stacklevel=3,
                )
                break
            time.sleep(1.0 + random.random())
        yield
    finally:
        if handle is not None:
            _unlock(handle)
