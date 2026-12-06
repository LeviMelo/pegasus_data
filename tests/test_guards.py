"""Guards named by the model (`model/overlay.yml`): each test drives the real code path and fails when the rule it
names is broken. They run at every commit through the overlay's check `K-guards` (`arch.py check`), on temporary
homes only.

- INV-resources-not-written: a fresh install, a plan, a labelled lake read and a municipality placement leave the
  package's shipped files exactly as they were, and create no data file inside the package.
- PRIN-period-geography-select-publications: `geography` picks the files a state publishes; a record whose residence
  lies in another state stays in its file's answer, and a state with no publication gets none of another's records.
"""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pytest

import pegasus_data
import pegasus_data as pg
from pegasus_data.api import Catalog as PublicCatalog
from pegasus_data.api import load
from pegasus_data.persist.lake import Lake

PACKAGE = Path(pegasus_data.__file__).resolve().parent
DATA_SUFFIXES = {".parquet", ".sqlite", ".gz", ".json", ".csv", ".duckdb", ".db", ".tmp", ".part"}


def _package_state() -> dict[str, tuple[int, int]]:
    """Every shipped file under `resources/`, and every data file anywhere in the package, with size and mtime."""
    out: dict[str, tuple[int, int]] = {}
    for p in PACKAGE.rglob("*"):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        rel = p.relative_to(PACKAGE).as_posix()
        if rel.startswith("resources/") or p.suffix.lower() in DATA_SUFFIXES:
            st = p.stat()
            out[rel] = (st.st_size, st.st_mtime_ns)
    return out


def test_nothing_at_runtime_writes_into_the_package(tmp_path, built_lake, monkeypatch) -> None:
    from pegasus_data.config import Settings
    from pegasus_data.geography import place_six

    before = _package_state()
    assert any(k.startswith("resources/") for k in before), "the shipped resources were not found"

    # A fresh catalog installed from the shipped seed, and a plan read from it (conftest's `fresh_install`, set
    # after `built_lake`, whose own catalog must start empty).
    monkeypatch.setenv("PEGASUS_SEED", "1")
    monkeypatch.setenv("PEGASUS_DATA_HOME", str(tmp_path / "fresh-home"))
    pg.plan("SIM-DO", period=("2020-03", "2020-04"), settings=Settings(root=tmp_path / "fresh"))
    # A labelled read of a lake (reference tables, label pack fallback).
    settings, _catalog, _ = built_lake
    public = PublicCatalog(settings.root, settings=settings)
    try:
        table = load("SIHSUS", "RD", uf="AL", years=[2020], columns=["SEXO", "MUNIC_RES"], catalog=public)
    finally:
        public.close()
    assert table.num_rows == 3
    # The geography pack, read through the one placement rule.
    assert place_six(["2704302"]) == ["270430"]

    after = _package_state()
    changed = sorted(k for k in before.keys() & after.keys() if before[k] != after[k])
    created = sorted(after.keys() - before.keys())
    removed = sorted(before.keys() - after.keys())
    assert not (changed or created or removed), f"the package was written: changed {changed}, created {created}, removed {removed}"


def test_geography_selects_publications_not_records(built_lake) -> None:
    settings, catalog, family = built_lake
    from pegasus_data.inventory.families import schema_signature

    # Alagoas' file of 2020 holds an admission of a resident of the Federal District (530010).
    Lake(settings.lake_dir, catalog).write_batches(
        pa.table({
            "MUNIC_RES": pa.array(["270430", "270430", "271070", "530010"]),
            "SEXO": pa.array(["1", "2", "1", "2"]),
            "SEXO_label": pa.array(["Masculino", "Feminino", "Masculino", "Feminino"]),
            "DIAGSEC1": pa.array(["W199", None, "V878", None]),
            "VAL_TOT": pa.array([1234.5, 99.0, 7000.0, 10.0]),
            "_source_path": pa.array(["/dissemin/publicos/SIHSUS/200801_/Dados/RDAL2001.dbc"] * 4),
        }).to_batches(),
        system="SIHSUS", family_id=family,
        schema_signature=schema_signature(["MUNIC_RES", "SEXO", "DIAGSEC1", "VAL_TOT"]), uf="AL", year=2020,
    )
    public = PublicCatalog(settings.root, settings=settings)
    try:
        alagoas = load("SIHSUS", "RD", uf="AL", years=[2020], columns=["MUNIC_RES"], catalog=public)
        assert sorted(alagoas.column("MUNIC_RES").to_pylist()) == ["270430", "270430", "271070", "530010"], \
            "a record was filtered by its residence: geography selects publications, never record variables"
        with pytest.raises(FileNotFoundError):
            load("SIHSUS", "RD", uf="DF", years=[2020], columns=["MUNIC_RES"], catalog=public)
    finally:
        public.close()
