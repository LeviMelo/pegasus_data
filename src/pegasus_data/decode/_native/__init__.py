"""First-party ``.dbc`` decompression: the container, and PKWare DCL explode.

Two engines for ONE algorithm, both in this repository:

* ``pegasus_blast.c`` — the native engine, compiled once into a per-user cache
  (never the package directory, ADR-0074) and loaded with ctypes. Memory to memory, no I/O, no
  printf, hard output bounds. This is what production decodes run on.
* :func:`_explode_py` — the same algorithm in Python, line for line. It is
  the engine on a machine with no C compiler, and the cross-check in tests:
  both engines must produce byte-identical output or the build fails.

This replaced two third-party decompressors and the pile of guards they
needed: one was 42x too slow (unbuffered byte I/O), the other printf()'d its
errors into what is an IPC pipe inside a decode worker and signalled failure
by silently writing a truncated file. Owning the 200 lines is cheaper than
guarding someone else's.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

from ...persist.staging import publish

_HERE = Path(__file__).resolve().parent
_SOURCE = _HERE / "pegasus_blast.c"


def _cache_dir() -> Path:
    """Where the compiled engine lives: a per-user cache, never the package.

    The package directory may be read-only (a system site-packages, a wheel
    install), and writing a DLL beside the source mixed build output into the
    source tree (ADR-0074).
    """
    override = os.environ.get("PEGASUS_NATIVE_CACHE")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "pegasus_data" / "native"


def _library_path() -> Path:
    digest = hashlib.sha256(_SOURCE.read_bytes()).hexdigest()[:12]
    suffix = ".dll" if sys.platform == "win32" else (".dylib" if sys.platform == "darwin" else ".so")
    return _cache_dir() / f"pegasus_blast-{digest}-{sys.platform}-{struct.calcsize('P') * 8}{suffix}"


def _msvc_candidates() -> list[tuple[str, dict[str, str]]]:
    """cl.exe from every Visual Studio install vswhere reports, then PATH.

    Only the self-contained ScopeCppSDK layout is driven directly; a full VC
    toolset is reached through a vcvars shell's PATH. Found by asking vswhere,
    never by a hardcoded edition and year.
    """
    out: list[tuple[str, dict[str, str]]] = []
    program_files = os.environ.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)"
    vswhere = Path(program_files) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    installs: list[Path] = []
    if vswhere.exists():
        try:
            listed = subprocess.run(
                [str(vswhere), "-all", "-products", "*", "-format", "value", "-property", "installationPath"],
                capture_output=True, text=True, timeout=30,
            ).stdout
            installs = [Path(line.strip()) for line in listed.splitlines() if line.strip()]
        except (OSError, subprocess.TimeoutExpired):
            installs = []
    for install in installs:
        sdk = install / "SDK" / "ScopeCppSDK" / "vc15"
        if (sdk / "VC" / "bin" / "cl.exe").exists():
            out.append((str(sdk / "VC" / "bin" / "cl.exe"), {
                "PATH": str(sdk / "VC" / "bin") + os.pathsep + os.environ.get("PATH", ""),
                "INCLUDE": ";".join(str(sdk / part) for part in (
                    "VC/include", "SDK/include/ucrt", "SDK/include/shared", "SDK/include/um")),
                "LIB": ";".join(str(sdk / part) for part in ("VC/lib", "SDK/lib")),
            }))
    if shutil.which("cl.exe"):
        out.append(("cl.exe", {}))
    return out


def _build_library(target: Path) -> bool:
    """Compile the native engine into ``target``. True when it is ready."""
    if target.exists():
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pegasus_blast_") as work:
        built = Path(work) / target.name
        attempts: list[tuple[list[str], dict[str, str]]] = []
        if sys.platform == "win32":
            for exe, extra in _msvc_candidates():
                attempts.append(([exe, "/nologo", "/O2", "/LD", str(_SOURCE), f"/Fe:{built}",
                                  f"/Fo:{Path(work) / 'pegasus_blast.obj'}"], extra))
        for cc in ("cc", "gcc", "clang"):
            if shutil.which(cc):
                attempts.append(([cc, "-O2", "-shared", "-fPIC", str(_SOURCE), "-o", str(built)], {}))
        for command, extra in attempts:
            try:
                result = subprocess.run(command, capture_output=True, env={**os.environ, **extra},
                                        cwd=work, timeout=120)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if result.returncode == 0 and built.exists():
                publish(built, target)  # atomic: another process never loads half a DLL
                return True
    return False


class DbcError(ValueError):
    """The input is not a readable .dbc, and the message says why."""


class DbcStreamError(DbcError):
    """The header is a DBF's and the stream does not inflate to what it promises: a damaged .dbc, not another format.

    A stream whose first two bytes are not a DCL preamble (`-1`, `-2`) stays a plain `DbcError`: that is what a loose
    DBF named `.dbc` looks like, and another reader may take it. Anything later (a back-reference before the start, a
    stream ending mid-symbol, an output short of the header's record count) is a container that WAS compressed."""


def _stream_damage(exc: DbcError) -> DbcError:
    """`exc` as the damaged-stream error it is, unless it says the bytes are not a DCL stream at all."""
    if isinstance(exc, DbcStreamError) or str(exc) in (_ERRORS[-1], _ERRORS[-2]):
        return exc
    return DbcStreamError(str(exc))


_ERRORS = {
    -1: "literal-mode byte is not 0 or 1 — not a DCL stream",
    -2: "dictionary size byte outside 4..6 — not a DCL stream",
    -3: "back-reference before the start of output — corrupt stream",
    -4: "compressed stream ended mid-symbol — truncated input",
    -5: "stream expands past what the DBF header promised — corrupt stream",
    -6: "bit pattern matches no symbol — corrupt stream",
    -7: "the destination refused the inflated bytes",
}


_native = None
_native_tried = False
#: The chunked engine's sink: handed each filled window (pointer, length); non-zero stops the inflation.
_SINK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_size_t)
#: The chunked engine's window: what one decode holds of the inflated DBF, however large the file.
CHUNK_BYTES = 64 << 20


def _load_native():
    global _native, _native_tried
    if _native_tried:
        return _native
    _native_tried = True
    target = _library_path()
    try:
        if _build_library(target):
            lib = ctypes.CDLL(str(target))
            lib.pegasus_explode.restype = ctypes.c_int
            lib.pegasus_explode.argtypes = [
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_ubyte), ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.pegasus_explode_chunked.restype = ctypes.c_int
            lib.pegasus_explode_chunked.argtypes = [
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_ubyte), ctypes.c_size_t, ctypes.c_size_t,
                _SINK, ctypes.POINTER(ctypes.c_size_t),
            ]
            _native = lib
    except OSError:
        _native = None
    if _native is None:
        warnings.warn(
            "pegasus_data: no C compiler was found to build the .dbc decompressor, so the "
            "pure-Python engine is used; it is about 20x slower (0.95 s vs 19 s for an 8 MB file). "
            "Installing a C compiler, or a build that ships the compiled engine, removes this.",
            RuntimeWarning, stacklevel=3,
        )
    return _native


# ------------------------------------------------------------ the algorithm
# The Python engine. Kept structurally identical to pegasus_blast.c so a reader
# can diff the two; see the C file for the format commentary.

_MAXBITS = 13
_LITLEN = bytes([
    11, 124, 8, 7, 28, 7, 188, 13, 76, 4, 10, 8, 12, 10, 12, 10, 8, 23, 8,
    9, 7, 6, 7, 8, 7, 6, 55, 8, 23, 24, 12, 11, 7, 9, 11, 12, 6, 7, 22, 5,
    7, 24, 6, 11, 9, 6, 7, 22, 7, 11, 38, 7, 9, 8, 25, 11, 8, 11, 9, 12,
    8, 12, 5, 38, 5, 38, 5, 11, 7, 5, 6, 21, 6, 10, 53, 8, 7, 24, 10, 27,
    44, 253, 253, 253, 252, 252, 252, 13, 12, 45, 12, 45, 12, 61, 12, 45,
    44, 173])
_LENLEN = bytes([2, 35, 36, 53, 38, 23])
_DISTLEN = bytes([2, 20, 53, 230, 247, 151, 248])
_BASE = (3, 2, 4, 5, 6, 7, 8, 9, 10, 12, 16, 24, 40, 72, 136, 264)
_EXTRA = (0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8)


def _construct(rep: bytes) -> tuple[list[int], list[int]]:
    lengths: list[int] = []
    for byte in rep:
        lengths.extend([byte & 15] * ((byte >> 4) + 1))
    count = [0] * (_MAXBITS + 1)
    for item in lengths:
        count[item] += 1
    left = 1
    for length in range(1, _MAXBITS + 1):
        left = (left << 1) - count[length]
        if left < 0:
            raise DbcError("internal: over-subscribed Huffman table")
    if left != 0:
        raise DbcError("internal: incomplete Huffman table")
    offs = [0] * (_MAXBITS + 2)
    for length in range(1, _MAXBITS):
        offs[length + 1] = offs[length] + count[length]
    symbol = [0] * len(lengths)
    for index, length in enumerate(lengths):
        if length:
            symbol[offs[length]] = index
            offs[length] += 1
    return count, symbol


_LITCODE = _construct(_LITLEN)
_LENCODE = _construct(_LENLEN)
_DISTCODE = _construct(_DISTLEN)
#: The three fixed codes built without complaint at import.
_CONSTRUCTED_OK = True


def _explode_py(data: bytes, outcap: int) -> bytes:
    pos = 0
    n = len(data)
    bitbuf = 0
    bitcnt = 0
    out = bytearray()

    def bits(need: int) -> int:
        nonlocal pos, bitbuf, bitcnt
        val = bitbuf
        while bitcnt < need:
            if pos >= n:
                raise DbcError(_ERRORS[-4])
            val |= data[pos] << bitcnt
            pos += 1
            bitcnt += 8
        bitbuf = val >> need
        bitcnt -= need
        return val & ((1 << need) - 1)

    def decode(code: tuple[list[int], list[int]]) -> int:
        nonlocal pos, bitbuf, bitcnt
        count, symbol = code
        length = 1
        codeword = first = index = 0
        buf = bitbuf
        left = bitcnt
        while True:
            while left:
                left -= 1
                codeword |= (buf & 1) ^ 1
                buf >>= 1
                cnt = count[length]
                if codeword - cnt < first:
                    bitbuf = buf
                    bitcnt = (bitcnt - length) & 7
                    return symbol[index + (codeword - first)]
                index += cnt
                first = (first + cnt) << 1
                codeword <<= 1
                length += 1
            left = (_MAXBITS + 1) - length
            if left == 0:
                raise DbcError(_ERRORS[-6])
            if pos >= n:
                raise DbcError(_ERRORS[-4])
            buf = data[pos]
            pos += 1
            left = min(left, 8)

    lit = bits(8)
    if lit > 1:
        raise DbcError(_ERRORS[-1])
    dict_size = bits(8)
    if dict_size < 4 or dict_size > 6:
        raise DbcError(_ERRORS[-2])

    while True:
        if bits(1):
            symbol = decode(_LENCODE)
            length = _BASE[symbol] + bits(_EXTRA[symbol])
            if length == 519:
                break
            low = 2 if length == 2 else dict_size
            dist = (decode(_DISTCODE) << low) + bits(low) + 1
            if dist > len(out):
                raise DbcError(_ERRORS[-3])
            if len(out) + length > outcap:
                raise DbcError(_ERRORS[-5])
            for _ in range(length):
                out.append(out[-dist])
        else:
            if len(out) >= outcap:
                raise DbcError(_ERRORS[-5])
            out.append(decode(_LITCODE) if lit else bits(8))
    return bytes(out)


def explode(data: bytes, outcap: int) -> bytes:
    """Decompress one DCL stream into at most ``outcap`` bytes."""
    lib = _load_native()
    if lib is None:
        return _explode_py(data, outcap)
    out = (ctypes.c_ubyte * outcap)()
    outlen = ctypes.c_size_t(0)
    rc = lib.pegasus_explode(data, len(data), out, outcap, ctypes.byref(outlen))
    if rc != 0:
        raise DbcError(_ERRORS.get(rc, f"explode failed with code {rc}"))
    # NOT ``bytes(out[:n])``: slicing a ctypes array builds a Python list of n ints
    # (8 bytes each), so a 150 MB inflated DBF cost 1.5 GB and a 2 GB one 16 GB
    # (measured 2026-10-05: the 6-9 GB decode workers).
    return ctypes.string_at(out, outlen.value)


# -------------------------------------------------------------- the container


#: DBF version bytes (dBase III/IV/V, FoxPro, Visual FoxPro, with or without memo)
_DBF_VERSIONS = frozenset({0x02, 0x03, 0x04, 0x05, 0x30, 0x31, 0x32, 0x43, 0x63, 0x7B, 0x83, 0x8B, 0x8E, 0xCB, 0xE5, 0xF5,
                           0xFB})
_DBF_TYPES = frozenset(b"CNDLFMBGPYTIVO@+0W")
#: PKWare DCL's longest copy is 518 bytes, coded in no fewer than about two bytes: no stream inflates past ~260 times
#: its size, so a header promising more is not this container's
MAX_EXPANSION = 300


def _check_header(header: bytes, n_records: int, header_len: int, record_len: int, stream_len: int) -> None:
    """Refuse a payload whose stored header is not a DBF's before a byte is inflated (2026-10-09): the reader ladder
    hands a .dbc reader whatever an earlier reader refused, and a Parquet file's bytes read as a header promising
    47.8 GB filled the disk (`pegasus_dbc_*`, a 1.55 MB payload). A DBF header has a known version byte, 32-byte field
    descriptors of a known type and a positive width ending in 0x0D (0x00 in the container's stored copy), and a record
    length of one deletion byte plus the widths; and the stream must be able to hold what the header promises."""
    if header[0] not in _DBF_VERSIONS:
        raise DbcError(f"version byte 0x{header[0]:02X} is not a DBF's — not a .dbc")
    widths, off = 0, 32
    while off + 32 <= header_len and header[off] not in (0x0D, 0x00):
        d = header[off:off + 32]
        name = d[:11].split(b"\0", 1)[0]
        if not name.strip() or not all(32 <= c < 127 for c in name) or d[11] not in _DBF_TYPES:
            raise DbcError(f"field descriptor at {off} is not a DBF field — not a .dbc")
        width = d[16] + (d[17] << 8 if d[11] == ord("C") else 0)
        if width <= 0:
            raise DbcError(f"field {name.decode('ascii')} has width 0 — not a .dbc")
        widths += width
        off += 32
    if off == 32:
        raise DbcError("no field descriptor — not a .dbc")
    if widths + 1 != record_len:
        raise DbcError(f"record length {record_len} is not 1 + the fields' widths ({widths}) — not a .dbc")
    if n_records * record_len > MAX_EXPANSION * max(stream_len, 1) + record_len:
        raise DbcError(f"the header promises {n_records} records of {record_len} from a {stream_len}-byte stream, "
                       f"more than {MAX_EXPANSION} times its size — not a .dbc")


def dbc_to_dbf_bytes(data: bytes) -> bytes:
    """One .dbc's bytes -> the DBF it contains.

    Layout: the first ``header_len`` bytes are the DBF header stored RAW
    (``header_len`` read from the DBF's own field at offset 8), then a 4-byte
    CRC, then the DCL stream of the records. The header's arithmetic bounds
    the output — a stream that wants more than
    ``n_records * record_len (+ EOF byte)`` is corrupt by definition.
    """
    if len(data) < 12:
        raise DbcError("shorter than a DBF header prefix — not a .dbc")
    n_records, header_len, record_len = struct.unpack_from("<IHH", data, 4)
    if header_len < 32 or header_len > len(data):
        raise DbcError("stored header length is impossible — not a .dbc")
    body_cap = n_records * max(record_len, 1) + 1  # records + optional 0x1A EOF
    stream = data[header_len + 4 :]  # skip the 4-byte CRC after the header
    _check_header(data[:header_len], n_records, header_len, record_len, len(stream))
    if n_records == 0:
        # DATASUS publishes empty files (CNES.EE's EEMG2107.dbc is 1,035 bytes): a header and no records, so no stream
        # to inflate, and a stream missing there is not damage.
        return data[: header_len - 1] + b"\x0d"
    try:
        body = explode(stream, body_cap)
    except DbcError as exc:
        raise _stream_damage(exc) from exc
    if len(body) < n_records * max(record_len, 1):
        raise DbcStreamError(
            f"stream inflated to {len(body)} bytes; the header promises "
            f"{n_records} records of {record_len} — truncated input"
        )
    header = bytearray(data[:header_len])
    # The container sometimes stores 0x00 where the DBF field-descriptor
    # terminator (0x0D) belongs, at header_len - 1. Every reference
    # implementation normalises it on the way out; a reader that trusts the
    # terminator would otherwise walk past the descriptors. Measured on
    # CNES-ST, whose stored headers carry the 0x00.
    header[header_len - 1] = 0x0D
    return bytes(header) + body


def dbc_file_to_dbf(src: str | Path, dst: str | Path) -> None:
    """File-level convenience with the same guarantees, without holding the DBF in RAM.

    The native engine inflates into a window of `CHUNK_BYTES` that is written to the destination each time it fills
    (keeping the last 4 KiB the format's back-references can reach), so what one decode holds is the compressed stream
    and one window, however large the DBF. Before 2026-12-06 it inflated into a memory map of the whole destination,
    and the mapped pages counted against the worker: the largest SIA-PA file (124 MiB to a 1,549 MiB DBF) peaked at
    1,729 MiB. (Earlier still it built the DBF three or four times over as Python objects.)
    """
    lib = _load_native()
    if lib is None:
        payload = Path(src).read_bytes()
        Path(dst).write_bytes(dbc_to_dbf_bytes(payload))
        return

    with open(src, "rb") as fh:
        prefix = fh.read(12)
        if len(prefix) < 12:
            raise DbcError("shorter than a DBF header prefix — not a .dbc")
        n_records, header_len, record_len = struct.unpack_from("<IHH", prefix, 4)
        size = os.fstat(fh.fileno()).st_size
        if header_len < 32 or header_len > size:
            raise DbcError("stored header length is impossible — not a .dbc")
        fh.seek(0)
        header = bytearray(fh.read(header_len))
        fh.seek(header_len + 4)  # skip the 4-byte CRC after the header
        stream = fh.read()
    _check_header(bytes(header), n_records, header_len, record_len, len(stream))
    header[header_len - 1] = 0x0D  # see dbc_to_dbf_bytes
    if n_records == 0:  # an empty file: a header and no records, nothing to inflate (see dbc_to_dbf_bytes)
        Path(dst).write_bytes(bytes(header))
        return
    expected = n_records * max(record_len, 1)
    body_cap = expected + 1  # records + optional 0x1A EOF
    window = (ctypes.c_ubyte * max(min(body_cap, CHUNK_BYTES), 8192))()
    with open(dst, "wb") as out:
        out.write(header)
        failure: list[BaseException] = []

        def write(data, length):  # noqa: ANN001 - ctypes hands a pointer and a size
            try:
                out.write(ctypes.string_at(data, length))
                return 0
            except BaseException as exc:  # noqa: BLE001 - re-raised below; ctypes would print and swallow it
                failure.append(exc)
                return 1

        sink = _SINK(write)
        outlen = ctypes.c_size_t(0)
        rc = lib.pegasus_explode_chunked(stream, len(stream), window, len(window), body_cap, sink,
                                         ctypes.byref(outlen))
        if failure:
            raise failure[0]
        if rc != 0:
            raise _stream_damage(DbcError(_ERRORS.get(rc, f"explode failed with code {rc}")))
        if outlen.value < expected:
            raise DbcStreamError(
                f"stream inflated to {outlen.value} bytes; the header promises "
                f"{n_records} records of {record_len} — truncated input"
            )
