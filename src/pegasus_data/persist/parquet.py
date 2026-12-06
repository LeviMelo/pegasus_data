"""Open Parquet for a scan: the one place that sets how pyarrow reads a file.

pyarrow's dataset scan pre-buffers every column chunk a projection touches before it filters. On a file whose row
groups a filter cannot prune (the population account: 219 million rows ordered by municipality, read for one year)
that held 3.8 GB to return 57 MiB; without pre-buffering the same read peaks at 458 MiB in the same time (measured
2026-12-06, docs/evaluation/2026-12-06-consolidation-2.md). The lake's files are local: read-ahead buys nothing.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pyarrow.dataset as ds

#: Whether a scan reads ahead every column chunk it will touch (pyarrow's default). Off: see the module docstring.
PRE_BUFFER = False


def scan_format() -> ds.ParquetFileFormat:
    """The Parquet format every dataset of the package is opened with."""
    return ds.ParquetFileFormat(default_fragment_scan_options=ds.ParquetFragmentScanOptions(pre_buffer=PRE_BUFFER))


def dataset(source: str | Path | Sequence[str | Path], *, hive: bool = False, base: str | Path | None = None,
            **options: Any) -> ds.Dataset:
    """A dataset over a Parquet file, a directory or a list of files. ``hive``: the directories are Hive partitions
    (``year=2020/``); ``base``: the directory those partitions are read from when ``source`` is a list of files."""
    if hive:
        options["partitioning"] = "hive"
        if base is not None:
            options["partition_base_dir"] = str(base)
    if not isinstance(source, (str, Path)):
        source = [str(s) for s in source]
    return ds.dataset(source, format=scan_format(), **options)
