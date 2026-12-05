"""PEGASUS_LAKE_READONLY: nothing under the lake is written, renamed or deleted; cubes go to the home's work folder."""

from pathlib import Path

import pyarrow as pa
import pytest

from pegasus_data.config import load_settings
from pegasus_data.persist.kept import prune_siblings, write_atomic
from pegasus_data.persist.staging import LakeReadOnlyError


@pytest.fixture
def home(tmp_path, monkeypatch):
    lake = tmp_path / "lake"
    (lake / "cubes").mkdir(parents=True)
    monkeypatch.setenv("PEGASUS_DATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PEGASUS_LAKE_DIR", str(lake))
    monkeypatch.setenv("PEGASUS_LAKE_READONLY", "1")
    return lake


def test_writes_under_the_lake_raise(home):
    old = home / "cubes" / "a-1.parquet"
    old.write_bytes(b"x")
    with pytest.raises(LakeReadOnlyError):
        write_atomic(home / "cubes" / "a-2.parquet", lambda tmp: tmp.write_bytes(b"y"))
    with pytest.raises(LakeReadOnlyError):
        prune_siblings(home / "cubes" / "a-2.parquet", [old])
    assert old.exists() and not (home / "cubes" / "a-2.parquet").exists()


def test_unset_changes_nothing(home, monkeypatch):
    monkeypatch.delenv("PEGASUS_LAKE_READONLY")
    write_atomic(home / "cubes" / "a-1.parquet", lambda tmp: tmp.write_bytes(b"y"))
    assert (home / "cubes" / "a-1.parquet").exists()


def test_cube_cache_lives_in_the_home_work_folder(home):
    from pegasus_data.cubes import _cached

    settings = load_settings()
    stale = home / "cubes" / "k-0.parquet"
    stale.write_bytes(b"lake")
    table = pa.table({"v": [1, 2]})
    out = _cached(settings, "k", {}, lambda: table, stamp=lambda digest: None)
    assert out.equals(table)
    built = list((Path(settings.work_dir) / "cubes").glob("k-*.parquet"))
    assert len(built) == 1 and stale.read_bytes() == b"lake"
    assert _cached(settings, "k", {}, lambda: 1 / 0, stamp=lambda digest: None).equals(table)   # read from the cache
