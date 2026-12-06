"""Guards for the principles a line pattern alone held until 2026-12-06 (model/STATUS.generated.md: "regex alone").

A pattern refuses one spelling of the forbidden line; these run the behaviour the principle states, so a reworded
copy that breaks it fails here. Each was seen to fail under the mutation named in its docstring and to pass once the
mutation was reverted. Small synthetic inputs, no network, no home.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pyarrow as pa
import pytest

from pegasus_data.api import Catalog as PublicCatalog
from pegasus_data.api import load
from pegasus_data.config import Settings
from pegasus_data.inventory.families import family_id_for, schema_signature
from pegasus_data.persist.lake import Lake

NEW = ["MUNIC_RES", "SEXO", "DIAGSEC1", "VAL_TOT"]


def _year_with(built_lake, sexo: list[str], year: int = 2021):
    """A year of the miniature SIH-RD whose SEXO holds ``sexo``, read back labelled."""
    settings, catalog, _ = built_lake
    sig = schema_signature(NEW)
    Lake(settings.lake_dir, catalog).write_batches(pa.table({
        "MUNIC_RES": ["270430"] * len(sexo), "SEXO": sexo, "DIAGSEC1": [None] * len(sexo),
        "VAL_TOT": [1.0] * len(sexo),
        "_source_path": [f"/dissemin/publicos/SIHSUS/200801_/Dados/RDAL{year % 100:02d}01.dbc"] * len(sexo)}).to_batches(),
        system="SIHSUS", family_id=family_id_for("SIHSUS", "RD", sig), schema_signature=sig, uf="AL", year=year)
    public = PublicCatalog(settings.root, settings=settings)
    try:
        return load("SIHSUS", "RD", uf="AL", years=[year], columns=["SEXO"], catalog=public)
    finally:
        public.close()


def test_a_code_of_another_width_takes_no_label(built_lake):
    """PRIN-exact-width: "01", "001" and " 1" are not the code "1". Mutation: strip zeros or pad before the lookup."""
    table = _year_with(built_lake, ["1", "01", "001", "2", "02"])
    assert table.column("SEXO").to_pylist() == ["1", "01", "001", "2", "02"]
    assert table.column("SEXO_label").to_pylist() == ["Masculino", None, None, "Feminino", None]


def test_a_code_no_table_names_stays_raw_and_says_so(built_lake):
    """PRIN-never-guess-a-code: an unmapped code keeps its text, takes no label, and is shown undecoded. Mutation:
    label an unknown code with the nearest or the first entry."""
    from pegasus_data.presentation import present

    table = _year_with(built_lake, ["1", "9", "M"])
    assert table.column("SEXO").to_pylist() == ["1", "9", "M"]
    assert table.column("SEXO_label").to_pylist() == ["Masculino", None, None]
    shown = present(table, "readable")
    assert shown.column(0).to_pylist() == ["Masculino (1)", "9 (?)", "M (?)"]


def test_a_sex_is_read_from_the_whole_label_never_its_first_letter():
    """PRIN-never-guess-a-code: a label outside the declared spellings is no sex. Mutation: startswith("M")."""
    from pegasus_data.semantics.categories import canonical_sex

    got = canonical_sex(pa.array(["Masculino", "Feminino", "Misto", "Fundação", "Ignorado", None])).to_pylist()
    assert got == ["M", "F", None, None, None, None]


def test_a_municipality_code_is_placed_by_the_rule_not_by_its_first_six_digits():
    """PRIN-place-municipality-by-the-rule and PRIN-exact-width: seven digits place by the first six whatever the
    check digit; a Federal District region is Brasília; a code no municipality has is none, and so is a code of
    another length. Mutation: return code[:6]."""
    from pegasus_data.geography import place_municipalities, place_six

    assert place_six(["270430", "2704302", "2704309", "530010", "530180", "5300108"]) == [
        "270430", "270430", "270430", "530010", "530010", "530010"]
    assert place_six(["999999", "27043", "27043021", "", None, "ABCDEF"]) == [None] * 6
    assert place_municipalities(["270430", "530180"]) == [2704302, 5300108]


def _paths(settings: Settings) -> dict[str, Path]:
    out = {}
    for name in dir(type(settings)):
        if name.startswith("_") or name in {"curation_dir"}:          # the curation is the package's, not the home's
            continue
        if isinstance(getattr(type(settings), name, None), property) and name.endswith(("_dir", "_path")):
            value = getattr(settings, name)
            if isinstance(value, Path):
                out[name] = value
    return out


def test_every_path_of_the_home_is_under_the_home(tmp_path, monkeypatch):
    """PRIN-paths-from-the-home: the Settings of a home give only paths inside it, and the stores that keep their own
    folders take them from it. Mutation: a path built from the working directory or a constant."""
    from pegasus_data.linkage.store import links_dir

    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    settings = Settings(root=home)
    paths = _paths(settings)
    assert {"lake_dir", "catalog_path", "blobs_dir", "work_dir", "registries_dir", "modelled_dir"} <= set(paths)
    paths["registry"] = settings.registry_dir("mobility")
    paths["links"] = links_dir(settings)
    outside = {name: str(p) for name, p in paths.items() if home.resolve() not in p.resolve().parents}
    assert not outside
    other = Settings(root=tmp_path / "other")
    assert all(a != b for a, b in zip(_paths(settings).values(), _paths(other).values(), strict=True))


def _memory(settings: Settings) -> tuple[dict[str, int], dict[str, int]]:
    """The home's memory: the catalog's rows by table, and the lake's partition files by size."""
    con = sqlite3.connect(f"file:{settings.catalog_path}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        rows = {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}  # noqa: S608
    finally:
        con.close()
    lake = Path(settings.lake_dir)
    files = {str(p.relative_to(lake)): p.stat().st_size for p in sorted(lake.rglob("part-*.parquet"))
             if "reference" not in p.relative_to(lake).parts}
    return rows, files


def test_the_map_is_derived_building_and_deleting_it_changes_no_memory(built_lake, tmp_path):
    """INV-catalog-only-memory, for the map: built twice from the catalog and the lake it gives the same tables, and
    neither building nor deleting it changes a catalog row or a lake file. Mutation: a build that writes the catalog,
    or a map that holds a fact the second build cannot give."""
    from pegasus_data._compendium import compendium

    settings, catalog, _ = built_lake
    catalog.close()
    before = _memory(settings)

    def tables(path: Path) -> dict[str, int]:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            return {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in names}  # noqa: S608
        finally:
            con.close()

    first = tmp_path / "map1.sqlite"
    compendium(first, settings=settings)
    counted = tables(first)
    assert counted.get("datasets") and len(counted) > 10
    first.unlink()
    assert _memory(settings) == before
    second = tmp_path / "map2.sqlite"
    compendium(second, settings=settings)
    assert tables(second) == counted
    assert _memory(settings) == before


@pytest.mark.parametrize("name", ["lake", "registries", "modelled"])
def test_a_store_of_the_home_is_named_once_in_settings(name):
    """PRIN-paths-from-the-home: the folder name of each store is written in config.py and nowhere else in the
    package as a path segment. Held by the syntax tree, so a line break or another spelling of the join does not pass.
    Mutation: `root / "lake"` in any module."""
    import ast

    import pegasus_data

    package = Path(pegasus_data.__file__).parent
    found = []
    for path in sorted(package.rglob("*.py")):
        if path.name in {"config.py", "locate.py"}:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            segments = []
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                segments = [node.right]
            elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in {"joinpath", "Path"}:
                segments = node.args[1:] if getattr(node.func, "id", "") == "Path" else node.args
            if any(isinstance(s, ast.Constant) and s.value == name for s in segments):
                found.append(f"{path.relative_to(package)}:{node.lineno}")
    assert not found
