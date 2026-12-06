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


def test_an_identifier_passes_through_byte_identical():
    """PRIN-identifiers-pass-through: no trim, no case, no padding, no hashing of a CNS/CPF/CNPJ column."""
    ids = ["012345678901234", " 70012345678901", "1234567890123 ", "0012345678901x", None]
    out = _normalise(ids, CNS={"semantic_type": "personal_identifier_cns", "physical_type": "C", "width": 15},
                     CPF={"semantic_type": "personal_identifier_cpf", "physical_type": "C", "width": 15})
    assert out["CNS"] == ids and out["CPF"] == ids
    assert set(out) == {"CNS", "CPF"}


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
