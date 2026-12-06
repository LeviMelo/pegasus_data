"""Guards on what a rows filter may leave out (PRIN-missing-column-raises): real reads over the miniature lake."""

from __future__ import annotations

import json

import pyarrow as pa
import pytest

from pegasus_data.inventory.families import family_id_for, schema_signature
from pegasus_data.persist.lake import Lake


def _old_generation_2014(settings, catalog) -> None:
    sig = schema_signature(["MUNIC_RES", "SEXO", "DIAG_SECUN", "VAL_TOT"])
    Lake(settings.lake_dir, catalog).write_batches(pa.table({
        "MUNIC_RES": ["270430"], "SEXO": ["2"], "DIAG_SECUN": ["E119"], "VAL_TOT": [5.0],
        "_source_path": ["/dissemin/publicos/SIHSUS/200801_/Dados/RDAL1401.dbc"]}).to_batches(),
        system="SIHSUS", family_id=family_id_for("SIHSUS", "RD", sig), schema_signature=sig, uf="AL", year=2014)


def test_a_filter_on_a_column_a_generation_lacks_says_the_answer_is_short(built_lake):
    """The generation that does not file the filtered column is left out, and the answer says so three ways: the
    report, the Arrow metadata and a warning naming the column and the generation."""
    from pegasus_data import query
    from pegasus_data._query_engine.model import StructuralSchemaWarning

    settings, catalog, new = built_lake
    _old_generation_2014(settings, catalog)
    with pytest.warns(StructuralSchemaWarning, match="rows filter is on DIAG_SECUN") as caught:
        table, report = query(
            "SIH-RD", period=(2014, 2020), geography="AL", select=["SEXO", "DIAG_SECUN"],
            rows={"DIAG_SECUN": ["E119"]}, settings=settings, max_download=0, return_report=True)
    assert table.num_rows == 1
    assert report.structural_absence == {"DIAG_SECUN (row filter)": [new]}
    assert json.loads(table.schema.metadata[b"pegasus.structural_absence"]) == {"DIAG_SECUN (row filter)": [new]}
    assert any(new in str(w.message) for w in caught)
    assert not any("null here" in line for line in report.warnings)


def test_a_filter_on_a_column_no_generation_in_play_files_raises(built_lake):
    """Only the generation without the column is asked: nothing can be told to match, and an empty table would read
    as 'none of those codes'."""
    from pegasus_data import query
    from pegasus_data.normalize.engine import MissingColumnError

    settings, _catalog, _new = built_lake
    with pytest.raises(MissingColumnError):
        query("SIH-RD", period=2020, geography="AL", select=["SEXO"], rows={"DIAG_SECUN": ["E119"]},
              settings=settings, max_download=0)
