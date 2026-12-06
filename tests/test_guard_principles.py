"""Guards that fail when a principle of model/overlay.yml is broken.

Each test here was seen to fail under the mutation the 2026-12-06 guard audit
(data/probes/consolidation2/guard_audit.md) applied to its rule, and to pass
once the mutation was reverted. Small synthetic inputs, no network, no home.
"""

from __future__ import annotations

import pyarrow as pa
import pytest

from pegasus_data.api import Catalog as PublicCatalog
from pegasus_data.api import load
from pegasus_data.catalog.store import CatalogStore
from pegasus_data.inventory.families import schema_signature
from pegasus_data.normalize.engine import FieldPlan, MissingColumnError, NormalizePlan, normalize_batch
from pegasus_data.persist.lake import Lake
from pegasus_data.retrieve import fetch
from tests.conftest import NAMES, SIGNATURE, make_dbf, one_file


def _second_generation(settings, seeded) -> None:
    """Give `seeded` a census for F1 and a 2025 generation F2 that adds DIAG_SECUN."""
    names2 = [*NAMES, "DIAG_SECUN"]
    sig2 = schema_signature(names2)
    cat = CatalogStore(settings.catalog_path)
    cat.execute("INSERT INTO families (family_id, system, series, schema_signature, field_count) "
                "VALUES ('F2','SIHSUS','RD',?,4)", (sig2,))
    cat.executemany("INSERT INTO schema_presence (schema_signature, field_name, field_order) VALUES (?,?,?)",
                    [(SIGNATURE, f, i) for i, f in enumerate(NAMES)]
                    + [(sig2, f, i) for i, f in enumerate(names2)])
    path = "/p/RDAL2501.dbc"
    cat.execute("INSERT INTO files (path, directory, filename, first_seen, last_seen) "
                "VALUES (?,'/p','RDAL2501.dbc','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')", (path,))
    cat.execute("INSERT INTO file_facts (path, system, series_prefix, geo_code, year, normalized_date, role) "
                "VALUES (?,'SIHSUS','RD','AL',2025,202501,'data')", (path,))
    cat.execute("INSERT INTO family_files (family_id, path, member) VALUES ('F2', ?, '')", (path,))
    cat.close()
    new = make_dbf([("N_AIH", "C", 6, 0), ("SEXO", "C", 1, 0), ("DIAG_PRINC", "C", 4, 0),
                    ("DIAG_SECUN", "C", 4, 0)], [["B00001", "1", "I219", "E119"]])
    seeded["blobs"].payload_for = lambda digest: new if "RDAL2501" in digest else one_file()


def test_a_column_one_generation_lacks_raises_by_default_and_null_fills_reported(settings, seeded):
    """PRIN-missing-column-raises: a column absent from SOME selected generations."""
    _second_generation(settings, seeded)
    with pytest.raises(MissingColumnError, match="DIAG_SECUN"):
        fetch("SIH-RD", uf="AL", columns=["SEXO", "DIAG_SECUN"], settings=settings)
    table, report = fetch("SIH-RD", uf="AL", columns=["SEXO", "DIAG_SECUN"],
                          on_missing_column="null_fill", settings=settings, report=True)
    assert report.columns_structurally_absent == {"F1": ["DIAG_SECUN"]}
    assert any("DIAG_SECUN" in w and "STRUCTURALLY" in w for w in report.warnings)
    values = table.column("DIAG_SECUN").to_pylist()
    assert sorted(v for v in values if v is not None) == ["E119"] and values.count(None) == 4


def _rewrite_partition(built_lake, sexo_label):
    """Overwrite the fixture's one partition, its stored SEXO_label set to `sexo_label`."""
    settings, catalog, fam = built_lake
    sig = schema_signature(["MUNIC_RES", "SEXO", "DIAGSEC1", "VAL_TOT"])
    table = pa.table({"MUNIC_RES": ["270430", "270430", "271070"], "SEXO": ["1", "2", "1"],
                      "SEXO_label": [sexo_label] * 3, "DIAGSEC1": ["W199", None, "V878"],
                      "VAL_TOT": [1234.5, 99.0, 7000.0],
                      "_source_path": ["/dissemin/publicos/SIHSUS/200801_/Dados/RDAL2001.dbc"] * 3})
    Lake(settings.lake_dir, catalog).write_batches(
        table.to_batches(), system="SIHSUS", family_id=fam, schema_signature=sig, uf="AL", year=2020)
    return settings


def _load(settings, **kwargs):
    public = PublicCatalog(settings.root, settings=settings)
    try:
        return load("SIHSUS", "RD", uf="AL", years=[2020], catalog=public, **kwargs)
    finally:
        public.close()


def test_a_stored_label_never_answers_the_label_pack_does(built_lake):
    """PRIN-labels-at-read-time: a stored `<name>_label` that differs from the codelist is not the answer."""
    settings = _rewrite_partition(built_lake, "STORED")
    for table in (_load(settings), _load(settings, columns=["SEXO"])):
        assert table.schema.names.count("SEXO_label") == 1
        assert table.column("SEXO_label").to_pylist() == ["Masculino", "Feminino", "Masculino"]


def test_an_old_year_is_labelled_by_the_window_that_covers_it(built_lake):
    """PRIN-labels-at-read-time: a code whose label changed is labelled, for an old year, by the window that covers
    that year, never by today's table."""
    from pegasus_data.inventory.families import family_id_for
    from pegasus_data.persist.reference import register_reference_tables, write_reference_tables
    from pegasus_data.semantics.dictionary import DictionaryEntry, persist_entries

    settings, catalog, _ = built_lake
    persist_entries(catalog, [DictionaryEntry(
        system="SIHSUS", value_raw="1", value_label="Homem", source="cnv", source_ref="OLD_SIH.zip!SEXO.CNV:3",
        confidence=0.95, value_group="SEXO", valid_from="199201", valid_to="201412")])
    register_reference_tables(catalog, write_reference_tables(catalog, settings.lake_dir))
    old = schema_signature(["MUNIC_RES", "SEXO", "DIAG_SECUN", "VAL_TOT"])
    Lake(settings.lake_dir, catalog).write_batches(pa.table({
        "MUNIC_RES": ["270430"], "SEXO": ["1"], "DIAG_SECUN": [None], "VAL_TOT": [5.0],
        "_source_path": ["/dissemin/publicos/SIHSUS/200801_/Dados/RDAL1001.dbc"]}).to_batches(),
        system="SIHSUS", family_id=family_id_for("SIHSUS", "RD", old), schema_signature=old, uf="AL", year=2010)
    public = PublicCatalog(settings.root, settings=settings)
    try:
        then = load("SIHSUS", "RD", uf="AL", years=[2010], columns=["SEXO"], catalog=public)
        now = load("SIHSUS", "RD", uf="AL", years=[2020], columns=["SEXO"], catalog=public)
    finally:
        public.close()
    assert then.column("SEXO_label").to_pylist() == ["Homem"]
    assert now.column("SEXO_label").to_pylist() == ["Masculino", "Feminino", "Masculino"]


def test_the_code_column_keeps_its_codes_beside_the_label(built_lake):
    """PRIN-keep-the-raw-value: the code column holds the codes as filed, not its label under the code's name."""
    settings, _, _ = built_lake
    table = _load(settings, columns=["SEXO", "MUNIC_RES"])
    assert table.column("SEXO").to_pylist() == ["1", "2", "1"]
    assert table.column("SEXO_label").to_pylist() == ["Masculino", "Feminino", "Masculino"]
    assert table.column("MUNIC_RES").to_pylist() == ["270430", "270430", "271070"]
    assert table.column("MUNIC_RES_label").to_pylist() == ["Maceió", "Maceió", "Rio Largo"]


def _normalise(values, **plan):
    names = list(plan)
    batch = pa.RecordBatch.from_arrays([pa.array(values)] * len(names), names=names)
    fields = {n: FieldPlan(name=n, **kw) for n, kw in plan.items()}
    out = normalize_batch(batch, NormalizePlan(family_id="F", system="S", schema_signature="s", fields=fields))
    return {n: out.column(n).to_pylist() for n in out.schema.names}


def test_a_typed_column_keeps_its_raw_text():
    """PRIN-keep-the-raw-value: a date or money column typed in place keeps `<name>_raw`, the text as filed."""
    text = ["20200131", "00001234", " 12", None]
    out = _normalise(text, DT={"semantic_type": "date"},
                     VAL={"semantic_type": "money", "physical_type": "N", "width": 8, "decimals": 0})
    assert out["DT_raw"] == text and out["VAL_raw"] == text
    assert out["VAL"][1] == 1234 and str(out["DT"][0]) == "2020-01-31"


ALL_NINES = ["9", "99", "9999", "99999999"]
BRANCHES = {  # one field per branch of normalize_batch, and a value each types validly
    "date": ({"semantic_type": "date"}, "20200131"),
    "money": ({"semantic_type": "money", "physical_type": "N", "width": 10, "decimals": 0}, "9999"),
    "numeric_measure": ({"semantic_type": "numeric_measure", "physical_type": "N", "width": 10, "decimals": 0}, "99"),
    "L": ({"physical_type": "L", "width": 1}, "T"),
    "D": ({"physical_type": "D", "width": 8}, "20200131"),
    "string": ({"physical_type": "C", "width": 8}, "9"),
}


@pytest.mark.parametrize("branch", sorted(BRANCHES))
def test_a_sentinel_is_nulled_only_where_the_field_declares_it(branch):
    """PRIN-sentinels-per-field, every type branch: declared nulls it; the same value undeclared survives."""
    kw, valid = BRANCHES[branch]
    out = _normalise([valid, *ALL_NINES], DECLARED=dict(kw, sentinels=[valid]), PLAIN=kw)
    assert out["DECLARED"][0] is None and out["PLAIN"][0] is not None
    if branch in ("date", "money", "numeric_measure"):  # the all-9 texts survive as filed
        assert out["PLAIN_raw"][1:] == ALL_NINES
    if branch in ("money", "numeric_measure", "string"):
        assert [str(v) for v in out["PLAIN"][1:]] == ALL_NINES


@pytest.mark.parametrize("week", ["SEM_PRI", "SEM_NOT", "SEM_DIAG", "SEMANA", "SEM_SIN_PRI", "NU_SEMANA", "sem_not"])
def test_a_published_week_is_never_recomputed(week):
    """PRIN-official-values-not-recomputed: a column that carries the source's own epidemiological week gets no week
    derived beside it, whatever its type and spelling, and its published text survives; a plain date gets one."""
    out = _normalise(["202101"], **{week: {"semantic_type": "date"}})
    assert not [n for n in out if n.startswith(f"{week}_epi")]
    assert ["202101"] in (out[week], out.get(f"{week}_raw"))
    assert _normalise(["20210102"], DT_NOTIFIC={"semantic_type": "date"})["DT_NOTIFIC_epi_week"] == [53]


@pytest.mark.parametrize("week", ["SEM_NOT", "SEM_PRI", "sem_not"])
def test_a_published_week_typed_as_a_date_is_not_parsed(week):
    """PRIN-official-values-not-recomputed: a source's week column the profile typed as a date keeps its published
    value in the column itself (never parsed into a date, so never nulled) and gets no derived week."""
    out = _normalise(["202101", "202153"], **{week: {"semantic_type": "date"}})
    assert out[week] == ["202101", "202153"]
    assert not [n for n in out if n.startswith(f"{week}_epi")]


def test_the_number_reader_never_turns_a_missing_cell_into_zero():
    """PRIN-missing-is-not-zero at THE numeric reader (normalize.types): a blank, a dash, a malformed number and a NaN
    are null, never 0, read as a column or as a column its container declares numeric."""
    from pegasus_data.normalize.types import declared_number, to_number

    text = pa.array(["", "  ", "-", "1.234,5", None, "0x1", "12,5", " 7 ", "0"])
    assert to_number(text).to_pylist() == [None] * 6 + [12.5, 7.0, 0.0]
    assert to_number(pa.array([float("nan"), 3.0])).to_pylist() == [None, 3.0]
    for decimals in (0, 2):
        value, lost = declared_number(pa.array(["", "  ", "-", "7", None]), decimals)
        assert value.to_pylist() == [None, None, None, 7, None] and lost == 1


def test_an_identifier_passes_through_byte_identical():
    """PRIN-identifiers-pass-through: no trim, no case, no padding, no hashing of a CNS/CPF/CNPJ column."""
    ids = ["012345678901234", " 70012345678901", "1234567890123 ", "0012345678901x", None]
    out = _normalise(ids, CNS={"semantic_type": "personal_identifier_cns", "physical_type": "C", "width": 15},
                     CPF={"semantic_type": "personal_identifier_cpf", "physical_type": "C", "width": 15})
    assert out["CNS"] == ids and out["CPF"] == ids
    assert set(out) == {"CNS", "CPF"}


def test_an_identifier_never_reaches_a_packed_label(catalog, tmp_path):
    """PRIN-identifiers-pass-through, the label half: a CPF or CNPJ written at the front of a codelist's label is
    taken off before the label pack stores it, and a person's CPF is not kept anywhere in the pack."""
    import pyarrow.parquet as pq

    from pegasus_data.labelpack import build_label_pack

    rows = [("01", "CPF 981.489.152/53-MARIA DA SILVA"), ("02", "000.026.159/91-JOSE SOUZA"),
            ("03", "84.306.455/0001-20-CLINICA X")]
    for code, label in rows:
        catalog.execute("INSERT INTO dictionary (system, value_group, field_name, value_raw, value_label, source,"
                        " source_ref, confidence) VALUES ('SIHSUS','PROFX','PROFX',?,?,'cnv','t.cnv',0.9)",
                        (code, label))
    catalog.execute("INSERT INTO field_codelists (system, family_id, field_name, codelist, source, source_ref,"
                    " confidence) VALUES ('SIHSUS','','PROFX','PROFX','def','t.def',0.9)")
    out = tmp_path / "labels.parquet"
    build_label_pack(catalog, out, carry_from=tmp_path / "none.parquet")
    labels = {r["code_lo"]: r["label"] for r in pq.read_table(out).to_pylist() if r["codelist"] == "PROFX"}
    assert labels == {"01": "MARIA DA SILVA", "02": "JOSE SOUZA", "03": "CLINICA X"}
    packed = " ".join(str(v) for p in tmp_path.glob("labels*.parquet") for r in pq.read_table(p).to_pylist()
                      for v in r.values())
    assert "981.489.152" not in packed and "026.159" not in packed


def test_an_identifier_never_reaches_a_label_at_read_time(built_lake):
    """PRIN-identifiers-pass-through at read time: a reference table whose label carries a CNPJ or CPF in front
    labels the column with the name alone."""
    from pegasus_data.persist.reference import register_reference_tables, write_reference_tables
    from pegasus_data.semantics.dictionary import DictionaryEntry, persist_entries

    settings, catalog, _ = built_lake
    persist_entries(catalog, [
        DictionaryEntry(system="SIHSUS", value_raw="270430", value_label="CNPJ 84.306.455/0001-20-Maceió",
                        source="cnv", source_ref="TAB_SIH.zip!MUNIC.CNV:9", confidence=0.95, value_group="MUNIC"),
        DictionaryEntry(system="SIHSUS", value_raw="271070", value_label="000.026.159/91-Rio Largo",
                        source="cnv", source_ref="TAB_SIH.zip!MUNIC.CNV:10", confidence=0.95, value_group="MUNIC")])
    register_reference_tables(catalog, write_reference_tables(catalog, settings.lake_dir))
    labels = _load(settings, columns=["MUNIC_RES"]).column("MUNIC_RES_label").to_pylist()
    assert labels == ["Maceió", "Maceió", "Rio Largo"]


def test_nothing_at_runtime_writes_any_file_into_the_package(tmp_path, built_lake, monkeypatch):
    """INV-resources-not-written, whatever the suffix: a fresh install's plan, a labelled lake read and a municipality
    placement create, change or remove no file anywhere under the package (a cache pickle as much as a Parquet)."""
    from pathlib import Path

    import pegasus_data
    from pegasus_data import plan
    from pegasus_data.config import Settings
    from pegasus_data.geography import place_six

    package = Path(pegasus_data.__file__).resolve().parent

    def state():
        return {p.relative_to(package).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
                for p in package.rglob("*") if p.is_file() and "__pycache__" not in p.parts}

    before = state()
    monkeypatch.setenv("PEGASUS_SEED", "1")
    monkeypatch.setenv("PEGASUS_DATA_HOME", str(tmp_path / "fresh-home"))
    plan("SIM-DO", period=("2020-03", "2020-04"), settings=Settings(root=tmp_path / "fresh"))
    assert _load(built_lake[0], columns=["SEXO", "MUNIC_RES"]).num_rows == 3
    assert place_six(["2704302", "530010"]) == ["270430", "530010"]
    after = state()
    assert {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)} == set()


def test_the_reference_warehouse_is_derived_deleting_it_loses_no_label(built_lake):
    """INV-catalog-only-memory, for the reference warehouse: deleted, it is rebuilt from the catalog alone, table for
    table, and a labelled read answers as before."""
    import shutil

    from pegasus_data.persist.parquet import dataset
    from pegasus_data.persist.reference import write_reference_tables

    settings, catalog, _ = built_lake
    root = settings.lake_dir / "reference"

    def tables():
        return {str(p.relative_to(root)): dataset(p).to_table().sort_by([("code", "ascending")])
                for p in sorted(root.rglob("*.parquet"))}

    before, labelled = tables(), _load(settings)
    assert before
    shutil.rmtree(root)
    write_reference_tables(catalog, settings.lake_dir)
    after = tables()
    assert sorted(after) == sorted(before) and all(after[k].equals(before[k]) for k in before)
    assert _load(settings).equals(labelled)


def test_a_lake_write_that_fails_midway_leaves_the_old_partition_whole(settings, catalog):
    """INV-lake-writes-staged: the old partition byte-identical, no debris anywhere in the lake, the catalog row kept."""
    lake = Lake(settings.lake_dir, catalog)
    key = {"system": "SIHSUS", "family_id": "FAM", "schema_signature": "sig", "uf": "AL", "year": 2020}

    def batches(n, fail_after=None):
        for i in range(n):
            if i == fail_after:
                raise OSError("disk full")
            yield pa.record_batch({"N_AIH": [f"{i:06d}"] * 1000, "VAL": [float(i)] * 1000})

    lake.write_batches(batches(3), **key)
    snapshot = {p.relative_to(settings.lake_dir): p.read_bytes() for p in settings.lake_dir.rglob("*") if p.is_file()}
    rows = catalog.query("SELECT relative_path, row_count FROM lake_partitions")
    with pytest.raises(OSError, match="disk full"):
        lake.write_batches(batches(5, fail_after=2), **key)
    after = {p.relative_to(settings.lake_dir): p.read_bytes() for p in settings.lake_dir.rglob("*") if p.is_file()}
    assert after == snapshot
    assert [tuple(r) for r in catalog.query("SELECT relative_path, row_count FROM lake_partitions")] == [
        tuple(r) for r in rows] and rows[0]["row_count"] == 3000
    lake.write_batches(batches(2), **key)  # and a write that succeeds leaves nothing staged beside it
    staged = [p for p in settings.lake_dir.rglob("*") if "staging" in str(p) or "previous" in str(p)]
    assert [p for p in staged if p.is_file()] == []


def test_an_appending_lake_write_that_fails_leaves_no_part_and_the_others_whole(settings, catalog):
    """INV-lake-writes-staged on the `replace=False` path: a failed append leaves no half-written part file and the
    partition's other parts byte-identical; a successful one adds its part beside them."""
    lake = Lake(settings.lake_dir, catalog)
    key = {"system": "SIHSUS", "family_id": "FAM", "schema_signature": "sig", "uf": "AL", "year": 2020}

    def batches(n, fail_after=None):
        for i in range(n):
            if i == fail_after:
                raise OSError("disk full")
            yield pa.record_batch({"N_AIH": [f"{i:06d}"] * 1000, "VAL": [float(i)] * 1000})

    lake.write_batches(batches(2), **key)

    def files():
        return {p.relative_to(settings.lake_dir): p.read_bytes() for p in settings.lake_dir.rglob("*") if p.is_file()}

    before = files()
    with pytest.raises(OSError, match="disk full"):
        lake.write_batches(batches(4, fail_after=2), part=1, replace=False, **key)
    assert files() == before
    assert [r["row_count"] for r in catalog.query("SELECT row_count FROM lake_partitions")] == [2000]
    lake.write_batches(batches(1), part=1, replace=False, **key)
    after = files()
    assert {k: v for k, v in after.items() if k in before} == before
    assert sorted(p.name for p in after) == ["part-00000.parquet", "part-00001.parquet"]


def test_publish_renames_the_staged_file_never_copies_it(tmp_path):
    """INV-lake-writes-staged: a copy over the target is not atomic (a reader can see it half-written); a rename
    keeps the staged file's identity and leaves nothing at the staged name."""
    from pegasus_data.persist.staging import publish

    staged, target = tmp_path / ".t.__staging__", tmp_path / "t.parquet"
    target.write_bytes(b"old")
    staged.write_bytes(b"new")
    identity = staged.stat().st_ino
    publish(staged, target)
    assert target.read_bytes() == b"new" and not staged.exists()
    assert target.stat().st_ino == identity


def test_an_aggregate_stores_sums_and_counts_and_null_where_nothing_was_observed(monkeypatch):
    """PRIN-missing-is-not-zero and PRIN-aggregates-are-sums on the stored artefact: exactly the state columns, a
    sum or an extreme nobody observed stored null (never 0), a count of nothing 0, a mean stored as (n, sum)."""
    from pegasus_data import _aggregate, cubes
    from pegasus_data.measures import Measure, kind_named

    measures = (Measure("adm", kind_named("count")), Measure("val", kind_named("sum"), ("VAL_TOT",)),
                Measure("los", kind_named("mean"), ("DIAS",)), Measure("hi", kind_named("max"), ("VAL_TOT",)),
                Measure("lo", kind_named("min"), ("VAL_TOT",)))
    spec = _aggregate.AggregateSpec(name="t", dataset="SIH-RD", geography_binding="", time_binding="",
                                    time_grain="month", dimensions=("SEXO",), measures=measures)
    observed = {None: [3.0, 2.0], "VAL_TOT": [10.0], "count:DIAS": [2.0], "DIAS": [7.0],
                "max:VAL_TOT": [6.0, None], "min:VAL_TOT": [4.0, None]}

    def fake_cube(source, measure=None, **_):
        values = observed[measure]
        return pa.table({"place": ["2704302"] * len(values), "period": ["2020-01"] * len(values),
                         "SEXO": ["1", "2"][:len(values)], "value": pa.array(values, pa.float64())})

    monkeypatch.setattr(cubes, "cube", fake_cube)
    monkeypatch.setattr(cubes, "manifest", lambda table: {})
    table, _ = _aggregate.cells_from_cubes(spec, [2020], "AL", settings=None)
    assert table.column_names == ["municipality", "competencia", "SEXO", *spec.state_columns()]
    rows = {r["SEXO"]: r for r in table.to_pylist()}
    assert rows["1"] == {"municipality": "270430", "competencia": "202001", "SEXO": "1", "adm_n": 3.0,
                         "val_sum": 10.0, "los_n": 2.0, "los_sum": 7.0, "hi_max": 6.0, "lo_min": 4.0}
    assert (rows["2"]["adm_n"], rows["2"]["los_n"]) == (2.0, 0.0)
    assert [rows["2"][c] for c in ("val_sum", "hi_max", "lo_min")] == [None, None, None]


def test_stored_cells_of_two_chunks_merge_by_the_monoid():
    """PRIN-aggregates-are-sums, the merge of stored cells (two years, two states): counts and sums add, extremes take
    the extreme, a mean's (n, sum) add, and a state nobody observed stays null."""
    from pegasus_data import _aggregate
    from pegasus_data.measures import Measure, kind_named

    measures = (Measure("adm", kind_named("count")), Measure("val", kind_named("sum"), ("VAL_TOT",)),
                Measure("los", kind_named("mean"), ("DIAS",)), Measure("hi", kind_named("max"), ("VAL_TOT",)),
                Measure("lo", kind_named("min"), ("VAL_TOT",)))
    spec = _aggregate.AggregateSpec(name="t", dataset="SIH-RD", geography_binding="", time_binding="",
                                    time_grain="month", dimensions=("SEXO",), measures=measures)
    states = spec.state_columns()  # adm_n, val_sum, los_n, los_sum, hi_max, lo_min

    def cells(rows):
        return pa.table({"municipality": ["270430"] * len(rows), "competencia": ["202001"] * len(rows),
                         "SEXO": [r[0] for r in rows],
                         **{s: pa.array([r[1 + i] for r in rows], pa.float64()) for i, s in enumerate(states)}})

    a = cells([("1", 3.0, 10.0, 2.0, 7.0, 6.0, 4.0), ("2", 2.0, None, 0.0, None, None, None)])
    b = cells([("1", 1.0, None, 1.0, 5.0, 9.0, None)])
    merged = {r["SEXO"]: r for r in _aggregate._merge_cells([a, b], ["municipality", "competencia", "SEXO"],
                                                             spec).to_pylist()}
    assert [merged["1"][s] for s in states] == [4.0, 10.0, 3.0, 12.0, 9.0, 4.0]
    assert [merged["2"][s] for s in states] == [2.0, None, 0.0, None, None, None]


def test_a_stored_blob_is_never_rewritten(settings, catalog):
    """INV-blobs-content-addressed, immutability: a second put or adopt of the same bytes leaves the stored file as it
    was (same file, same mtime) and nothing staged beside it."""
    import os

    from pegasus_data.acquire.cache import BlobStore

    store = BlobStore(settings.blobs_dir, catalog)
    digest = store.put_bytes(b"payload", source_path="/x/a")
    blob = store.path_for(digest)
    os.utime(blob, ns=(10**18, 10**18))
    before = (blob.stat().st_ino, blob.stat().st_mtime_ns)
    store.put_bytes(b"payload", source_path="/x/b")
    staged = store.staging_path("/x/c")
    staged.write_bytes(b"payload")
    store.adopt(staged, digest, len(b"payload"), source_path="/x/c")
    assert (blob.stat().st_ino, blob.stat().st_mtime_ns) == before and blob.read_bytes() == b"payload"
    assert [p.name for p in blob.parent.iterdir()] == [digest] and not staged.exists()


def test_the_decode_door_runs_the_decoder_where_its_deadline_kills_it(settings, tmp_path, monkeypatch):
    """INV-decode-killable at the one policy door (decode.service.decode_source) under default settings: a decoder
    that never answers is stopped at item_timeout, its process gone, rather than decoded in this process."""
    import subprocess
    import sys
    import time

    import psutil

    from pegasus_data.decode import isolation
    from pegasus_data.decode.service import decode_source
    from pegasus_data.progress import ItemTimeout

    def never_answers(self):
        if self.proc is None or self.proc.poll() is not None:
            self.proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        return self.proc

    monkeypatch.setattr(isolation._Worker, "start", never_answers)
    pool = isolation.DecoderPool(1)
    monkeypatch.setattr(isolation, "decoder_pool", lambda size=4: pool)
    (blob := tmp_path / "x.dbf").write_bytes(one_file())
    settings.item_timeout = 0.5
    pid = pool._workers[0].start().pid
    with pytest.raises(ItemTimeout):
        decode_source(blob, logical_path="/x/RDAL2001.dbc", settings=settings)
    deadline = time.monotonic() + 5
    while psutil.pid_exists(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not psutil.pid_exists(pid)
    pool.close()


def test_query_keeps_the_union_schema_and_says_what_a_generation_lacks(built_lake):
    """PRIN-missing-column-raises through query(): the generation that files the column keeps its values, the one that
    lacks it is null and named three ways (report, Arrow metadata, a warning)."""
    import json

    from pegasus_data import query
    from pegasus_data._query_engine.model import StructuralSchemaWarning
    from pegasus_data.inventory.families import family_id_for

    settings, catalog, new = built_lake
    old_sig = schema_signature(["MUNIC_RES", "SEXO", "DIAG_SECUN", "VAL_TOT"])
    Lake(settings.lake_dir, catalog).write_batches(pa.table({
        "MUNIC_RES": ["270430"], "SEXO": ["2"], "DIAG_SECUN": ["E119"], "VAL_TOT": [5.0],
        "_source_path": ["/dissemin/publicos/SIHSUS/200801_/Dados/RDAL1401.dbc"]}).to_batches(),
        system="SIHSUS", family_id=family_id_for("SIHSUS", "RD", old_sig), schema_signature=old_sig,
        uf="AL", year=2014)
    ask = {"period": (2014, 2020), "geography": "AL", "select": ["SEXO", "DIAG_SECUN"], "settings": settings,
           "present": "analysis", "max_download": 0}
    with pytest.warns(StructuralSchemaWarning):
        table, report = query("SIH-RD", return_report=True, **ask)
    assert report.structural_absence == {"DIAG_SECUN": [new]}
    assert json.loads(table.schema.metadata[b"pegasus.structural_absence"]) == {"DIAG_SECUN": [new]}
    assert sorted(table.column("DIAG_SECUN").to_pylist(), key=str) == ["E119", None, None, None]


def test_query_over_fetched_years_null_fills_a_year_whose_generation_lacks_the_column(settings, seeded):
    """PRIN-missing-column-raises through query() on the fetch path: a year whose every generation lacks a column that
    another year's generation carries comes back null for it, named in the report and a warning, never an error."""
    from pegasus_data import query
    from pegasus_data._query_engine.model import StructuralSchemaWarning

    _second_generation(settings, seeded)
    with pytest.warns(StructuralSchemaWarning):
        table, report = query("SIH-RD", period=(2023, 2025), geography="AL", select=["SEXO", "DIAG_SECUN"],
                              settings=settings, present="analysis", return_report=True)
    assert report.structural_absence == {"DIAG_SECUN": ["F1"]}
    # the 2023 files (F1) hold two rows each, the 2025 file (F2) one, whose DIAG_SECUN is E119
    values = table.column("DIAG_SECUN").to_pylist()
    assert table.num_rows == 5 and sorted(values, key=str) == ["E119", None, None, None, None]


@pytest.mark.parametrize("order", [1, -1])
def test_two_claims_in_one_batch_are_both_recorded_and_authority_decides(catalog, order):
    """PRIN-record-source-conflicts: two sources disagreeing inside ONE persist call leave a conflict row with both
    claims, and the higher-authority claim stands whichever comes first (never the last write)."""
    from pegasus_data.semantics.dictionary import DictionaryEntry, persist_entries

    cnv = DictionaryEntry(system="SIHSUS", value_raw="1", value_label="Masculino", source="cnv",
                          source_ref="kit!SEXO.CNV:2", confidence=0.95, value_group="SEXO")
    pdf = DictionaryEntry(system="SIHSUS", value_raw="1", value_label="Homem", source="pdf",
                          source_ref="doc.pdf", confidence=0.5, value_group="SEXO")
    assert persist_entries(catalog, [cnv, pdf][::order])["conflicts"] == 1
    rows = catalog.query("SELECT claim_a, source_a, claim_b, source_b FROM dictionary_conflicts")
    assert [{r["claim_a"], r["claim_b"]} for r in rows] == [{"Masculino", "Homem"}]
    assert {rows[0]["source_a"], rows[0]["source_b"]} == {"kit!SEXO.CNV:2", "doc.pdf"}
    stored = catalog.query("SELECT value_label FROM dictionary WHERE value_group='SEXO' AND value_raw='1'")
    assert [r["value_label"] for r in stored] == ["Masculino"]


def test_query_period_selects_the_publication_not_the_record_date(built_lake):
    """PRIN-period-geography-select-publications, the period half, through query(): an admission of December 2019
    filed in the March 2020 publication answers a query for March 2020, and a query for 2019 does not find it."""
    from pegasus_data import query

    settings, catalog, fam = built_lake
    names = ["MUNIC_RES", "SEXO", "DIAGSEC1", "VAL_TOT"]
    catalog.execute("INSERT INTO schema_presence (schema_signature, field_name, field_order) VALUES (?,?,?)",
                    (schema_signature(names), "DT_INTER", 4))
    Lake(settings.lake_dir, catalog).write_batches(pa.table({
        "MUNIC_RES": ["270430", "271070"], "SEXO": ["1", "2"], "DIAGSEC1": [None, None], "VAL_TOT": [1.0, 2.0],
        "DT_INTER": ["20191215", "20200310"], "_competencia": pa.array([202003] * 2, pa.int32()),
        "_source_path": ["/dissemin/publicos/SIHSUS/200801_/Dados/RDAL2003.dbc"] * 2}).to_batches(),
        system="SIHSUS", family_id=fam, schema_signature=schema_signature(names), uf="AL", year=2020)
    table = query("SIH-RD", period=("2020-03", "2020-03"), geography="AL", select=["DT_INTER", "MUNIC_RES"],
                  settings=settings, present="codes", max_download=0)
    assert sorted(table.column("DT_INTER").to_pylist()) == ["20191215", "20200310"]
    with pytest.raises(FileNotFoundError):
        query("SIH-RD", period=2019, geography="AL", select=["DT_INTER"], settings=settings, max_download=0)
