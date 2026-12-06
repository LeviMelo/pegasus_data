"""Dictionary assembly: merge sources by authority, record conflicts, never guess.

Supply chain, highest authority first (§6.3):

1. ``.CNV`` — TabNet's code→category maps.
2. ``.DEF`` — the only artifact that states what a column is officially called,
   and which codelist decodes it.
3. ``.DBF`` lookup tables inside kits — CID-10, procedures, establishments.
4. Dictionary PDFs — lower confidence, never overriding ``.CNV``/``.DEF``.
5. DEMAS API metadata — machine-readable, above PDF harvesting.
6. Inference — lowest authority, always flagged ``source='inferred'``.

**Codelists are not columns.** ``SEXO.CNV`` says ``1 → Masculino`` without saying
which column uses it, and one codelist legitimately serves several columns
(``MUNICBR`` decodes both ``MUNIC_RES`` and ``MUNIC_MOV``). So codes are stored
once per *codelist* and attached to fields through ``field_codelists``, which the
``.DEF`` files populate. Flattening codelists into columns instead would
duplicate 5,600 municipality rows per column and — worse — would report a
"conflict" every time two unrelated codelists both define the code ``1``, burying
the real disagreements under a million false ones.

**Conflicts between sources are recorded, never silently resolved.** A genuine
disagreement — two sources claiming different labels for the same code *in the
same codelist* — produces a ``dictionary_conflicts`` row carrying both claims and
both provenances, because a conflict is a finding.
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from ..catalog.store import CatalogStore, utcnow
from ..normalize.time import add_months, month_sql, period_bounds
from ..textenc import fold
from .cnv_parser import CnvFile
from .tabkit import ParsedKit, kit_folder, kit_validity

#: Authority ranking. A lower number wins a disagreement; the loser is still
#: written to ``dictionary_conflicts`` so nothing is lost.
SOURCE_AUTHORITY: dict[str, int] = {
    "manual": 0,
    "cnv": 1,
    "def": 2,
    # DATASUS first-party and monthly-versioned, so it outranks a lookup DBF and
    # the API, but never a .CNV/.DEF: those are what the tabulator itself used.
    "sigtap": 3,
    "dbf_lookup": 4,
    "demas_api": 5,
    "pdf": 6,
    # Derived transcriptions (pysus, microdatasus and the like). These may fill a
    # gap and may corroborate, and must NEVER override a first-party table — a
    # community transcription is someone else's reading of the same .CNV, and
    # where they disagree the .CNV is the one that was actually used. Record the
    # repo URL and commit hash as source_ref so the reading can be traced.
    "community": 7,
    "inferred": 8,
}

#: ``CASE d.source ...`` over ``SOURCE_AUTHORITY`` for the stored side of a
#: comparison, so Python and SQL rank sources by one table. An unknown source
#: ranks last, as ``DictionaryEntry.authority`` does.
_AUTHORITY_SQL = (
    "CASE d.source "
    + " ".join(f"WHEN '{source}' THEN {rank}" for source, rank in SOURCE_AUTHORITY.items())
    + " ELSE 99 END"
)

DEFAULT_CONFIDENCE: dict[str, float] = {
    "manual": 1.0,
    "cnv": 0.95,
    "def": 0.9,
    "sigtap": 0.9,
    "dbf_lookup": 0.9,
    "demas_api": 0.7,
    "pdf": 0.5,
    "community": 0.4,
    "inferred": 0.3,
}


@dataclass(slots=True)
class DictionaryEntry:
    """One ``value → label`` claim, scoped to a codelist and carrying its source."""

    system: str | None
    value_raw: str
    value_label: str
    source: str
    source_ref: str
    confidence: float
    value_group: str | None = None       # the codelist this claim belongs to
    field_name: str | None = None        # set only when a source names the column
    family_id: str | None = None
    schema_signature_scope: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None

    @property
    def authority(self) -> int:
        return SOURCE_AUTHORITY.get(self.source, 99)

    def key(self) -> tuple[str | None, str | None, str | None, str, str | None]:
        # Validity is part of the identity: the same codelist name carries
        # different mappings in different eras, and both are correct.
        return (self.system, self.value_group, self.field_name, self.value_raw, self.valid_from)


@dataclass(slots=True)
class CodelistBinding:
    """A statement that a column is decoded by a codelist, and who said so."""

    system: str | None
    field_name: str
    codelist: str
    source: str
    source_ref: str
    confidence: float
    family_id: str | None = None


def _codelist_name(member: str) -> str:
    return PurePosixPath(member.replace("\\", "/")).stem.upper()


def entries_from_kit(
    kit: ParsedKit,
) -> tuple[list[DictionaryEntry], list[CodelistBinding], list[tuple[str, str, str, str]]]:
    """Turn a parsed kit into codelist entries, field bindings, and rules."""
    entries: list[DictionaryEntry] = []
    bindings: list[CodelistBinding] = []
    rules: list[tuple[str, str, str, str]] = []

    for parsed_def in kit.defs.values():
        for v in parsed_def.variables:
            if not v.lookup_ref:
                continue
            bindings.append(
                CodelistBinding(
                    system=kit.system,
                    field_name=v.field_name,
                    codelist=_codelist_name(v.lookup_ref),
                    source="def",
                    source_ref=f"{parsed_def.source_ref}:{v.line_no}",
                    confidence=DEFAULT_CONFIDENCE["def"],
                )
            )

    for member, cnv in kit.cnvs.items():
        codelist = _codelist_name(member)
        for code, (label, category) in cnv.mapping().items():
            entries.append(
                DictionaryEntry(
                    system=kit.system,
                    value_raw=code,
                    value_label=label,
                    source="cnv",
                    source_ref=f"{kit.kit_path}!{member}:{category.line_no}",
                    confidence=DEFAULT_CONFIDENCE["cnv"],
                    value_group=codelist,
                    valid_from=kit.valid_from,
                    valid_to=kit.valid_to,
                )
            )
        for expression, category in cnv.rules():
            rules.append(
                (codelist, expression, category.label, f"{kit.kit_path}!{member}:{category.line_no}")
            )

    for table_id, rows in kit.code_tables.items():
        # A lookup whose code/label columns had to be inferred is worth less than
        # one whose columns were known from the kit's own conventions.
        guessed = kit.guessed_columns.get(table_id)
        confidence = 0.6 if guessed else DEFAULT_CONFIDENCE["dbf_lookup"]
        suffix = f" (columns inferred: {guessed[0]}→{guessed[1]})" if guessed else ""
        for code, label, _extra in rows:
            if not code:
                continue
            entries.append(
                DictionaryEntry(
                    system=kit.system,
                    value_raw=code,
                    value_label=label,
                    source="dbf_lookup",
                    source_ref=f"{kit.kit_path}!{table_id}{suffix}",
                    confidence=confidence,
                    value_group=table_id,
                    valid_from=kit.valid_from,
                    valid_to=kit.valid_to,
                )
            )
    return entries, bindings, rules


def entries_from_loose_cnv(cnv: CnvFile, *, system: str | None) -> list[DictionaryEntry]:
    codelist = _codelist_name(cnv.name)
    return [
        DictionaryEntry(
            system=system,
            value_raw=code,
            value_label=label,
            source="cnv",
            source_ref=f"{cnv.source_ref}:{category.line_no}",
            confidence=DEFAULT_CONFIDENCE["cnv"],
            value_group=codelist,
        )
        for code, (label, category) in cnv.mapping().items()
    ]


# --------------------------------------------------------------------- merging


def supersede_source(catalog: CatalogStore, prefixes: Sequence[str]) -> int:
    """Forget what a source said last time, before it says it again.

    The dictionary merges claims from many sources by authority, which is right:
    two different sources disagreeing is a conflict to record, not a row to
    overwrite. But a source disagreeing with *itself* is not a conflict — it is
    a re-reading, and the new one supersedes the old.

    Nothing enforced that, so a parser fix could not displace its own output.
    ``TABOCUP``'s code and label columns were inferred backwards, giving 2,780
    rows whose "code" was ``'AUX. DE TEC. DE PECUARIA (SEM CURSO SUPERIOR)'``.
    The inference was fixed and the stage re-run; because the corrected reading
    produces *different* ``value_raw`` values, it inserted 406 correct rows
    beside the 2,868 wrong ones rather than replacing them. The catalog then
    held both readings of the same file, with nothing to say which was current.

    Matching is on the artifact prefix — ``kit.zip!TABLE`` — deliberately, not
    on the whole ``source_ref``. The tail records *how* the columns were
    resolved, and that is exactly what changes when a parser improves; keying on
    it would make every fix invisible to this.
    """
    if not prefixes:
        return 0
    # One indexed range read over the prefixes' common span, not one LIKE scan
    # per artifact: a kit has hundreds of .CNV members, and per-member LIKE
    # deletes over a multi-million-row dictionary made re-reading ONE kit take
    # 45 minutes (2026-09-29).
    wanted = set(prefixes)
    span = os.path.commonprefix(sorted(wanted))
    rows = catalog.query(
        "SELECT rowid AS rid, source_ref FROM dictionary WHERE source_ref >= ? AND source_ref < ?",
        (span, span + "\U0010ffff"),
    )
    doomed: list[int] = []
    for row in rows:
        ref = str(row["source_ref"])
        # A .CNV row cites its line (``kit!CNV/MOTSAIPE.CNV:6``), a table row its
        # column resolution (``kit!TABLE (cols …)``).
        artifact = ref
        for cut in (":", " "):
            head, sep, _ = ref.rpartition(cut) if cut == ":" else ref.partition(cut)
            if sep and head in wanted:
                artifact = head
                break
        if artifact in wanted:
            doomed.append(int(row["rid"]))
    removed = 0
    for start in range(0, len(doomed), 500):
        chunk = doomed[start:start + 500]
        cursor = catalog.execute(
            f"DELETE FROM dictionary WHERE rowid IN ({','.join('?' * len(chunk))})", chunk
        )
        removed += cursor.rowcount or 0
    if removed:
        catalog.log_event(
            "semantics",
            "superseded a source's previous reading",
            detail=f"{removed} rows from {len(prefixes)} artifact(s) re-read",
        )
    return removed


def _data_span(catalog: CatalogStore, folder: str, *, months_only: bool = False) -> tuple[int, int] | None:
    """The first and last ``normalized_date`` (YYYYMM, YYYY00 for a year) of the data files filed under ``folder``;
    ``months_only`` leaves out the files dated by a year alone."""
    # LIKE would read the folder's `_` and `%` as wildcards: a range comparison is exact
    span = catalog.query(
        "SELECT MIN(normalized_date) AS lo, MAX(normalized_date) AS hi FROM file_facts WHERE role = 'data'"
        " AND path >= ? AND path < ? AND normalized_date BETWEEN 190000 AND 210012"
        f" AND {month_sql('normalized_date')} BETWEEN ? AND 12",
        (folder, folder + "􏿿", 1 if months_only else 0),
    )[0]
    return None if span["lo"] is None else (int(span["lo"]), int(span["hi"]))


def _data_root(catalog: CatalogStore, kit_path: str) -> tuple[str, tuple[int, int], frozenset[str]] | None:
    """The nearest folder above a kit that holds data files, with their span and series: the data the kit was filed
    beside (``/SIM/CID9/TAB/OBITOS_CID9_TAB.zip`` -> ``/SIM/CID9/``, 1979-1995, DOR, DOEXT, ...)."""
    parts = PurePosixPath(kit_path).parent.parts
    for depth in range(len(parts), 1, -1):
        folder = str(PurePosixPath(*parts[:depth])).rstrip("/") + "/"
        span = _data_span(catalog, folder)
        if span is not None:
            series = catalog.query(
                "SELECT DISTINCT series_prefix FROM file_facts WHERE role = 'data' AND path >= ? AND path < ?"
                " AND series_prefix IS NOT NULL",
                (folder, folder + "􏿿"),
            )
            return folder, span, frozenset(str(r["series_prefix"]) for r in series)
    return None


def era_windows(catalog: CatalogStore) -> dict[str, tuple[str, str]]:
    """The era each superseded kit describes, learned from the data filed beside the kits.

    A kit whose name and path give no window describes an era when a disjoint folder of the same system continues one
    of its data series from a later start: SIM's ``/CID9/`` (DOR, DOEXT, ... 1979-1995) before ``/CID10/`` (DOEXT, ...
    1996-), SINASC's ``/ANT/`` and ``/1994_1995/`` before ``/NOV/`` and ``/1996_/`` (DN). The era runs from the first data
    month under its folder to the month before the successor's first; a stray later file under the old folder
    (``SINASC/ANT/DNRES/DNAC2014.dbc``) does not move it. Folders that share no series are parallel sub-systems
    (SISCAN's SISCOLO4 and SISMAMA), and a folder that contains the other (``/CMD/`` holding ``/CMD/201701_/``) is not
    succeeded by it. The current kit stays unwindowed (it is "the current vintage").
    """
    roots: dict[str, list[tuple[str, str, tuple[int, int], frozenset[str]]]] = {}
    for row in catalog.query("SELECT kit_path, system FROM tab_kits"):
        kit = str(row["kit_path"])
        root = _data_root(catalog, kit)
        if root is not None:
            roots.setdefault(str(row["system"]), []).append((kit, *root))
    eras: dict[str, tuple[str, str]] = {}
    for kits in roots.values():
        for kit, folder, (lo, hi), series in kits:
            if kit_validity(kit) != (None, None):
                continue
            later = [
                other_lo
                for _, other, (other_lo, _), other_series in kits
                if other_lo > lo and series & other_series
                and not other.startswith(folder) and not folder.startswith(other)
            ]
            if not later:
                continue
            # from the first month under the old folder to the month before the successor's first (a year alone, AAAA00,
            # spans its January to its December)
            end = min(period_bounds(hi)[1], add_months(period_bounds(min(later))[0], -1))
            eras[kit] = (f"{period_bounds(lo)[0]}", f"{end}")
    return eras


def settle_era_windows(catalog: CatalogStore) -> dict[str, int]:
    """Bound a superseded kit's codelist to its era only where a current one shares its name.

    An era kit (:func:`era_windows`: SIM/CID9, SINASC/ANT) is windowed so that its
    ``LOCOCOR`` and the current kit's ``LOCOCOR`` both survive (ADR-0152). Windowing
    the WHOLE kit went further than the collision: the 1994-95 SINASC kit ships the
    current geography (``BR_MUNICIP``, ``BR_REGSAUD`` …, 25,732 rows each) and no current
    SINASC kit carries those names, so bounding them to 1994-95 left every later year
    without municipality labels and split the lists every system shared into one copy
    per system (2026-10-05: 30,861 shared runs lost at 2015). So, per (system, codelist):
    when a current source holds the name unwindowed, the era kit's rows keep the era;
    when none does, they apply to every year, as they did before the era was read.

    Recomputed from the whole dictionary each run, so it holds whichever source
    arrives first and settles both ways when DATASUS adds or drops a codelist.
    """
    settled = {"bounded": 0, "released": 0}
    era_kits = list(era_windows(catalog).items())
    for kit, (valid_from, valid_to) in era_kits:
        prefix = f"{kit}!"
        groups = [
            (r["system"], str(r["value_group"]))
            for r in catalog.query(
                "SELECT DISTINCT system, value_group FROM dictionary"
                " WHERE source_ref >= ? AND source_ref < ? AND value_group IS NOT NULL",
                (prefix, prefix + "\U0010ffff"),
            )
        ]
        for system, group in groups:
            current = catalog.query(
                "SELECT 1 FROM dictionary WHERE system IS ? AND value_group = ?"
                " AND valid_from IS NULL AND valid_to IS NULL"
                " AND NOT (source_ref >= ? AND source_ref < ?) LIMIT 1",
                (system, group, prefix, prefix + "\U0010ffff"),
            )
            window = (valid_from, valid_to) if current else (None, None)
            cursor = catalog.execute(
                "UPDATE dictionary SET valid_from = ?, valid_to = ?"
                " WHERE system IS ? AND value_group = ? AND source_ref >= ? AND source_ref < ?"
                " AND (valid_from IS NOT ? OR valid_to IS NOT ?)",
                (*window, system, group, prefix, prefix + "\U0010ffff", *window),
            )
            settled["bounded" if current else "released"] += cursor.rowcount or 0
    return settled


def settle_folder_windows(catalog: CatalogStore) -> dict[str, int]:
    """Widen a kit whose window is its folder's name to the months of the data filed under that folder.

    A bare-named kit in a dated folder (``/CIH/200801_201012/Auxiliar/TAB_CIH.zip``) takes the folder's window
    (``tabkit.kit_validity``), but DATASUS files data under a folder past the end of its name: the 869 data files under
    CIH's ``200801_201012`` run to 201104 (``CRSP1101`` to ``CRSP1104``), so the kit's SEXO, GESTAO, SAIDAPERM and IDADEDET
    decoded none of 2011 (SIM-style window mismatch, ``labelpack.select_windows``: no window covers 2011). The kit sits
    beside the data it describes, so its window is the folder's name widened to the first and last month of those data
    (``file_facts.normalized_date`` of the role-data files). A kit named for its window (``TAB_SIH_199201-199712``) is
    not touched. Recomputed from the whole dictionary each run, like :func:`settle_era_windows`.
    """
    widened = {"kits": 0, "rows": 0}
    for row in catalog.query("SELECT kit_path FROM tab_kits"):
        kit = str(row["kit_path"])
        folder = kit_folder(kit)
        valid_from, valid_to = kit_validity(kit)
        if folder is None or not valid_from or not valid_to:
            continue
        span = _data_span(catalog, folder, months_only=True)
        if span is None:
            continue
        window = (min(valid_from, str(span[0])), max(valid_to, str(span[1])))
        if window == (valid_from, valid_to):
            continue
        prefix = f"{kit}!"
        cursor = catalog.execute(
            "UPDATE dictionary SET valid_from = ?, valid_to = ? WHERE source_ref >= ? AND source_ref < ?"
            " AND valid_from IS ? AND valid_to IS ?",
            (*window, prefix, prefix + "\U0010ffff", valid_from, valid_to),
        )
        widened["kits"] += 1
        widened["rows"] += cursor.rowcount or 0
    return widened


def persist_entries(catalog: CatalogStore, entries: Sequence[DictionaryEntry]) -> dict[str, int]:
    """Insert entries, recording genuine conflicts instead of resolving silently.

    The incoming batch goes into a temp table and everything else is a join.
    Reading the whole ``dictionary`` into Python per kit was quadratic: the SIH
    and SINAN kits alone put roughly a million rows in, so by the third kit each
    call was scanning millions of rows to check a few thousand keys.
    """
    if not entries:
        return {"inserted": 0, "conflicts": 0}

    # Deduplicate within the batch first, highest authority winning, and note any
    # disagreement between two claims about the same code in the same codelist.
    conflicts: list[tuple[object, ...]] = []
    winners: dict[tuple[str | None, str | None, str | None, str, str | None], DictionaryEntry] = {}
    now = utcnow()
    for entry in entries:
        key = entry.key()
        prior = winners.get(key)
        if prior is None:
            winners[key] = entry
            continue
        if prior.value_label != entry.value_label:
            conflicts.append(
                (
                    entry.system, entry.value_group or entry.field_name, entry.value_raw,
                    prior.value_label, prior.source_ref,
                    entry.value_label, entry.source_ref, now,
                )
            )
        if entry.authority < prior.authority:
            winners[key] = entry

    payload = [
        (
            e.system, e.value_group, e.field_name, e.value_raw, e.value_label,
            e.family_id, e.schema_signature_scope, e.source, e.source_ref,
            e.confidence, e.valid_from, e.valid_to, e.authority,
        )
        for e in winners.values()
    ]

    with catalog.write() as conn:
        conn.execute("DROP TABLE IF EXISTS temp._incoming_dict")
        conn.execute(
            """
            CREATE TEMP TABLE _incoming_dict (
              system TEXT, value_group TEXT, field_name TEXT, value_raw TEXT,
              value_label TEXT, family_id TEXT, schema_signature_scope TEXT,
              source TEXT, source_ref TEXT, confidence REAL,
              valid_from TEXT, valid_to TEXT, authority INTEGER
            )
            """
        )
        conn.executemany(
            "INSERT INTO temp._incoming_dict VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", payload
        )
        conn.execute(
            "CREATE INDEX temp.ix_incoming ON _incoming_dict (system, value_group, field_name, value_raw)"
        )

        # CROSS JOIN fixes the order: the incoming rows drive and each probes
        # ix_dict_field. Left to itself the planner scanned all 22M dictionary
        # rows per statement: 168 of a 280 s SINASC rebuild (OQ-24, 2026-10-04).
        join = (
            "d.system IS i.system AND d.value_group IS i.value_group "
            "AND d.field_name IS i.field_name AND d.value_raw = i.value_raw "
            "AND d.valid_from IS i.valid_from"
        )
        # A stored claim that disagrees with an incoming one is a finding, kept
        # with both provenances whichever way the authority ranking falls.
        rows = conn.execute(
            f"""
            SELECT i.system, COALESCE(i.value_group, i.field_name), i.value_raw,
                   d.value_label, d.source_ref, i.value_label, i.source_ref
              FROM temp._incoming_dict i
             CROSS JOIN dictionary d ON {join}
             WHERE d.value_label IS NOT i.value_label
            """
        ).fetchall()
        conflicts.extend(tuple(r) + (now,) for r in rows)

        # An incoming claim replaces a stored one of equal or worse authority
        # (equal: a corrected re-read of the same source). The stored source's
        # rank comes from the same table the incoming one does.
        conn.execute(
            f"""
            DELETE FROM dictionary WHERE rowid IN (
                SELECT d.rowid FROM temp._incoming_dict i CROSS JOIN dictionary d ON {join}
                 WHERE i.authority <= {_AUTHORITY_SQL}
                   -- An identical row stays: deleting and re-inserting every row a
                   -- kit already holds churned five indexes on 22M rows (OQ-24).
                   AND NOT (d.value_label IS i.value_label AND d.source IS i.source
                            AND d.source_ref IS i.source_ref AND d.confidence IS i.confidence
                            AND d.valid_to IS i.valid_to AND d.family_id IS i.family_id
                            AND d.schema_signature_scope IS i.schema_signature_scope)
            )
            """
        )
        inserted = conn.execute(
            f"""
            INSERT INTO dictionary (system, family_id, field_name, schema_signature_scope,
                value_raw, value_label, value_group, source, source_ref, confidence, valid_from, valid_to)
            SELECT i.system, i.family_id, i.field_name, i.schema_signature_scope,
                   i.value_raw, i.value_label, i.value_group, i.source, i.source_ref,
                   i.confidence, i.valid_from, i.valid_to
              FROM temp._incoming_dict i
             WHERE NOT EXISTS (SELECT 1 FROM dictionary d WHERE {join})
            """
        ).rowcount
        conn.executemany(
            """
            INSERT INTO dictionary_conflicts (system, field_name, value_raw, claim_a, source_a, claim_b, source_b, noted_at)
            SELECT ?,?,?,?,?,?,?,?
             -- A re-reading records a conflict once, not again on every rebuild:
             -- 4.0M rows held 662k distinct claims (OQ-24, 2026-10-04).
             WHERE NOT EXISTS (SELECT 1 FROM dictionary_conflicts c
                                WHERE c.system IS ?1 AND c.field_name IS ?2 AND c.value_raw IS ?3
                                  AND c.claim_a IS ?4 AND c.source_a IS ?5
                                  AND c.claim_b IS ?6 AND c.source_b IS ?7)
            """,
            conflicts,
        )
        conn.execute("DROP TABLE temp._incoming_dict")
    return {"inserted": max(0, inserted), "conflicts": len(conflicts)}


def persist_bindings(catalog: CatalogStore, bindings: Sequence[CodelistBinding]) -> int:
    return catalog.executemany(
        """
        INSERT INTO field_codelists (system, family_id, field_name, codelist, source, source_ref, confidence)
        VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(system, family_id, field_name, codelist) DO UPDATE SET
            source=excluded.source, source_ref=excluded.source_ref, confidence=excluded.confidence
        """,
        [
            (b.system, b.family_id or "", b.field_name, b.codelist, b.source, b.source_ref, b.confidence)
            for b in bindings
        ],
    )


def persist_rules(
    catalog: CatalogStore, rules: Iterable[tuple[str, str, str, str]], *, system: str | None
) -> int:
    rows = [
        (
            system, codelist, expression, label, "cnv", source_ref,
            DEFAULT_CONFIDENCE["cnv"],
            "alphanumeric range with no known code universe to expand against",
        )
        for codelist, expression, label, source_ref in rules
    ]
    return catalog.executemany(
        """
        INSERT INTO dictionary_rules (system, field_name, expression, value_label, source, source_ref, confidence, reason)
        VALUES (?,?,?,?,?,?,?,?)
        """,
        rows,
    )


def bind_codelists_to_fields(catalog: CatalogStore) -> int:
    """Populate ``field_codelists`` from every ``.DEF`` declaration seen so far.

    Replaces the ``def``-sourced bindings rather than adding to them, and touches
    only those: bindings from detectors and from corroborated layouts are other
    functions' output and are not this one's to withdraw. Without the delete, a
    ``.DEF`` that stops naming a lookup — or one re-parsed correctly after a
    codepage fix — leaves its old binding behind, and the field keeps being
    labelled from a codelist nothing declares any more.
    """
    catalog.execute("DELETE FROM field_codelists WHERE source = 'def'")
    rows = catalog.query(
        """
        SELECT DISTINCT system, field_name, lookup_ref, def_path
          FROM def_variables
         WHERE lookup_ref IS NOT NULL
        """
    )
    return catalog.executemany(
        """
        INSERT INTO field_codelists (system, family_id, field_name, codelist, source, source_ref, confidence)
        VALUES (?, '', ?, ?, 'def', ?, ?)
        ON CONFLICT(system, family_id, field_name, codelist) DO NOTHING
        """,
        [
            (
                r["system"], r["field_name"],
                PurePosixPath(str(r["lookup_ref"]).replace("\\", "/")).stem.upper(),
                str(r["def_path"]), DEFAULT_CONFIDENCE["def"],
            )
            for r in rows
        ],
    )


# --------------------------------------------------------------------- lookup


class DictionaryCache:
    """Per-run memo for the dictionary reads the ledger and the planner repeat.

    Building the ledger asks for a field's codelists and their contents once per
    (family, field), and a family's normalisation plan asks again. Across
    thousands of fields that is the same handful of codelists read over and over,
    and ``MUNICBR`` alone is 25,000 rows. Nothing here changes within a run, so
    it is memoised rather than re-queried.
    """

    def __init__(self, catalog: CatalogStore) -> None:
        self.catalog = catalog
        self._codelists: dict[tuple[str | None, str], list[str]] = {}
        self._values: dict[tuple[str | None, str], dict[str, str]] = {}
        self._stats: dict[tuple[str | None, tuple[str, ...]], list[dict[str, Any]]] = {}
        self._direct: dict[tuple[str | None, str], dict[str, str]] = {}
        self._hierarchical: dict[str, bool] = {}

    def is_hierarchical(self, codelist: str) -> bool:
        """Memoised :func:`~pegasus_data.persist.reference.is_hierarchical`.

        A 113-field family draws on about 70 distinct codelists, and the planner
        asked this once per *field*. Each ask counts distinct labels in a
        19.9-million-row table, so planning one family cost 320 seconds of which
        320 were this. Memoising and indexing it (see ``ix_dict_group_label``)
        takes the same plan to under a second.
        """
        if codelist not in self._hierarchical:
            from ..persist.reference import is_hierarchical as _is_hierarchical

            self._hierarchical[codelist] = _is_hierarchical(self.catalog, codelist)
        return self._hierarchical[codelist]

    def codelists_for(self, system: str | None, field_name: str) -> list[str]:
        key = (system, field_name)
        if key not in self._codelists:
            self._codelists[key] = _codelists_for(self.catalog, system=system, field_name=field_name)
        return self._codelists[key]

    def codelist_values(self, codelist: str, system: str | None) -> dict[str, str]:
        key = (system, codelist)
        if key not in self._values:
            self._values[key] = codelist_values(self.catalog, codelist, system=system)
        return self._values[key]

    def codelist_stats(self, codelists: Sequence[str], system: str | None) -> list[dict[str, Any]]:
        key = (system, tuple(codelists))
        if key not in self._stats:
            self._stats[key] = codelist_stats(self.catalog, codelists, system=system)
        return self._stats[key]

    def direct_labels(self, system: str | None, field_name: str) -> dict[str, str]:
        key = (system, field_name)
        if key not in self._direct:
            best: dict[str, tuple[str, int]] = {}
            for row in self.catalog.query(
                """
                SELECT value_raw, value_label, source FROM dictionary
                 WHERE field_name = ? AND (system IS ? OR system IS NULL)
                """,
                (field_name, system),
            ):
                authority = SOURCE_AUTHORITY.get(row["source"], 99)
                current = best.get(row["value_raw"])
                if current is None or authority < current[1]:
                    best[row["value_raw"]] = (row["value_label"], authority)
            self._direct[key] = {k: v[0] for k, v in best.items()}
        return self._direct[key]


#: Binding sources trusted to decide which labels a column carries. A
#: distributional match is not among them (see :func:`bind_by_semantic_type`).
AUTHORITATIVE_BINDING_SOURCES = ("def", "manual", "layout_doc")


def _codelists_for(
    catalog: CatalogStore, *, system: str | None, field_name: str, include_candidates: bool = False
) -> list[str]:
    clause = ""
    params: list[object] = [field_name, system, system]
    if not include_candidates:
        placeholders = ",".join("?" * len(AUTHORITATIVE_BINDING_SOURCES))
        clause = f" AND source IN ({placeholders})"
        params.extend(AUTHORITATIVE_BINDING_SOURCES)
    rows = catalog.query(
        f"""
        SELECT DISTINCT codelist FROM field_codelists
         WHERE field_name = ? AND (system IS ? OR system IS NULL OR ? IS NULL){clause}
         ORDER BY confidence DESC, codelist
        """,
        params,
    )
    out = [str(r["codelist"]) for r in rows]
    if out or include_candidates:
        return out
    # Nothing authoritative binds this field. A semantic match still tells us
    # which reference table its values live in, which is what the join needs —
    # so it is returned here and reported as inferred, never silently.
    rows = catalog.query(
        """
        SELECT DISTINCT codelist FROM field_codelists
         WHERE field_name = ? AND (system IS ? OR system IS NULL OR ? IS NULL)
           AND source = 'semantic_match'
         ORDER BY confidence DESC, codelist
        """,
        (field_name, system, system),
    )
    return [str(r["codelist"]) for r in rows]


def binding_sources(catalog: CatalogStore, *, system: str | None, field_name: str) -> dict[str, str]:
    """``codelist -> the source that bound it``, so a consumer can weigh it."""
    return {
        str(r["codelist"]): str(r["source"])
        for r in catalog.query(
            """
            SELECT codelist, source FROM field_codelists
             WHERE field_name = ? AND (system IS ? OR system IS NULL OR ? IS NULL)
             ORDER BY confidence DESC
            """,
            (field_name, system, system),
        )
    }


def codelists_for(
    catalog: CatalogStore, *, system: str | None, field_name: str, cache: DictionaryCache | None = None
) -> list[str]:
    """Codelists a ``.DEF`` binds to this field. Empty means genuinely unbound."""
    if cache is not None:
        return cache.codelists_for(system, field_name)
    return _codelists_for(catalog, system=system, field_name=field_name)


def lookup(
    catalog: CatalogStore,
    *,
    system: str | None,
    field_name: str,
    values: Sequence[str] | None = None,
    observed: dict[str, int] | None = None,
    cache: DictionaryCache | None = None,
    labelled_by: Sequence[str] | None = None,
) -> dict[str, str]:
    """Resolve ``value → label`` for one field via its bound codelists.

    ``labelled_by`` names the tables that label the field (the renderer's decision,
    ``label_bindings.field_decision``; first wins, curated inline tables included); without it the table is picked by
    the statistics below, which measures how far the dictionary decodes a field (``coverage_for_field``) and is not
    the table a query renders from.

    Where several codelists bind to the same field, they are usually **not in
    conflict**: TabNet offers a variable at several aggregation levels at once.
    ``DIAG_PRINC`` binds to the full CID-10 table *and* to ``CID10CAP``
    (21 chapters), ``CID10GRUPO`` (blocks) and the per-chapter lists; ``MUNIC_MOV``
    binds to ``MUNICBR`` and also to ``REGIAO``, ``UF``, ``CAPITAL`` and the health-
    region roll-ups.

    The one used for labelling is the **most granular**, chosen by distinct-label
    ratio: a 1:1 code→label table (CID-10 proper, ratio ≈ 1.0) beats a grouping
    that maps 14,000 codes onto 275 labels (ratio ≈ 0.02). Picking by row count
    instead would happily relabel a diagnosis as its chapter, or a municipality as
    its region. The coarser codelists stay reachable through
    :func:`codelist_values` and are reported by ``describe()`` as roll-ups, which
    is what §6.3's ``value_group`` is for.
    """
    codelists = codelists_for(catalog, system=system, field_name=field_name, cache=cache)
    if cache is not None:
        out = dict(cache.direct_labels(system, field_name))
    else:
        best: dict[str, tuple[str, int]] = {}
        for row in catalog.query(
            """
            SELECT value_raw, value_label, source FROM dictionary
             WHERE field_name = ? AND (system IS ? OR system IS NULL)
            """,
            (field_name, system),
        ):
            authority = SOURCE_AUTHORITY.get(row["source"], 99)
            current = best.get(row["value_raw"])
            if current is None or authority < current[1]:
                best[row["value_raw"]] = (row["value_label"], authority)
        out = {k: v[0] for k, v in best.items()}

    if labelled_by is not None:
        from .curation import inline_codelist

        for decided in labelled_by:
            inline = inline_codelist(decided)
            labels = dict(inline) if inline is not None else (
                cache.codelist_values(decided, system) if cache is not None
                else codelist_values(catalog, decided, system=system)
            )
            for code, label in labels.items():
                out.setdefault(code, label)
    else:
        granular = most_granular_codelist(
            catalog, codelists, system=system, observed=observed, cache=cache
        )
        if granular:
            labels = (
                cache.codelist_values(granular, system)
                if cache is not None
                else codelist_values(catalog, granular, system=system)
            )
            for code, label in labels.items():
                out.setdefault(code, label)
    if values is None:
        return out
    wanted = set(values)
    return {k: v for k, v in out.items() if k in wanted}


def codelist_stats(
    catalog: CatalogStore, codelists: Sequence[str], *, system: str | None = None
) -> list[dict[str, Any]]:
    if not codelists:
        return []
    # Two sargable queries rather than one with an OR over the indexed leading
    # column. `(system IS ? OR system IS NULL)` reads well and forces a scan of
    # all 19.9 million rows; splitting it lets both halves seek. The
    # system-agnostic half matches nothing today — every dictionary row carries a
    # system — but it is kept because an ingestion that adds one should not
    # silently stop being counted.
    slots = ",".join("?" * len(codelists))
    queries: list[tuple[str, list[object]]] = [
        (f"value_group IN ({slots}) AND system IS NULL", list(codelists)),
    ]
    if system:
        queries.insert(0, (f"value_group IN ({slots}) AND system = ?", [*codelists, system]))
    rows: list[dict[str, Any]] = []
    for where, params in queries:
        rows.extend(
            dict(r)
            for r in catalog.query(
                f"""
                SELECT value_group,
                       COUNT(*) AS codes,
                       COUNT(DISTINCT value_label) AS labels
                  FROM dictionary
                 WHERE {where}
                 GROUP BY value_group
                """,
                params,
            )
        )
    merged: dict[str, dict[str, int]] = {}
    for r in rows:
        entry = merged.setdefault(str(r["value_group"]), {"codes": 0, "labels": 0})
        entry["codes"] += int(r["codes"])
        entry["labels"] += int(r["labels"])
    rows = [{"value_group": k, "codes": v["codes"], "labels": v["labels"]} for k, v in merged.items()]
    return [
        {
            "codelist": str(r["value_group"]),
            "codes": int(r["codes"]),
            "distinct_labels": int(r["labels"]),
            "granularity": int(r["labels"]) / max(1, int(r["codes"])),
        }
        for r in rows
    ]


def most_granular_codelist(
    catalog: CatalogStore,
    codelists: Sequence[str],
    *,
    system: str | None = None,
    observed: dict[str, int] | None = None,
    cache: DictionaryCache | None = None,
) -> str | None:
    """Pick the codelist that best labels this field's *actual* values.

    Granularity alone is not enough. ``PROC_REA`` binds to ``TPROC`` (7,717
    procedures, ratio 0.61) and to ``GCARDIO`` (221 cardiac procedures, ratio
    1.00); ranking on ratio picks the cardiac subset and leaves 97% of procedures
    unlabelled. ``MUNIC_RES`` binds to ``MUNICBR`` (5,653 municipalities) and to
    ``DISTRFEDERAL`` (21 Brasília administrative regions), and the same mistake
    would label the whole country as Brasília.

    So when the observed value distribution is available it decides: the codelist
    covering the most observed mass wins, and granularity only breaks ties. That
    is a measurement, not a preference. Without observations the fallback ranks by
    absolute distinct-label count, which favours the comprehensive table over a
    specialised subset.
    """
    stats = (
        cache.codelist_stats(codelists, system)
        if cache is not None
        else codelist_stats(catalog, codelists, system=system)
    )
    if not stats:
        return None
    if observed:
        coverage = codelist_coverage(
            catalog, [str(e["codelist"]) for e in stats], observed, system=system
        )
        for entry in stats:
            entry["observed_coverage"] = coverage.get(str(entry["codelist"]), 0.0)
        ranked = sorted(
            stats,
            key=lambda e: (
                -round(float(e.get("observed_coverage", 0.0)), 4),
                -float(e["granularity"]),
                -int(e["distinct_labels"]),
            ),
        )
        return str(ranked[0]["codelist"])
    ranked = sorted(stats, key=lambda e: (-int(e["distinct_labels"]), -float(e["granularity"])))
    return str(ranked[0]["codelist"])


def observed_values(
    catalog: CatalogStore, *, family_id: str, field_name: str, schema_signature: str
) -> dict[str, int]:
    rows = catalog.query(
        """
        SELECT value, count FROM value_frequencies
         WHERE family_id = ? AND field_name = ? AND schema_signature = ?
        """,
        (family_id, field_name, schema_signature),
    )
    return {str(r["value"]): int(r["count"]) for r in rows}


def _declared(block: str) -> dict[str, tuple[str, ...]]:
    from ..config import curation_root
    from .curation import read_yaml

    declared = (read_yaml(curation_root() / "codelists.yml", shared=True) or {}).get(block) or {}
    return {str(key): tuple(str(v) for v in values) for key, values in declared.items()}


def semantic_types() -> dict[str, tuple[str, ...]]:
    """``detector verdict -> codelists`` a verdict binds a field to even where no ``.DEF`` names it, from
    ``codelists.yml``'s ``semantic_types``. The binding rests on the detector's *measured* membership rate, and is
    recorded with ``source='semantic_match'`` so the weaker basis stays visible next to the ``.DEF``-sourced ones."""
    return _declared("semantic_types")


def classification_mentions() -> dict[str, tuple[str, ...]]:
    """``codelist -> words`` a record layout uses to name the classification it holds (``codelists.yml``'s
    ``mentions``): what lets a distributional match be *corroborated* rather than merely asserted."""
    return _declared("mentions")


def corroborate_semantic_bindings(catalog: CatalogStore) -> int:
    """Promote a semantic-match binding that a record layout independently names.

    A distributional membership rate on its own is an inference, and §13 keeps
    inferences out of the labelling path. But when the column's own record layout
    says what classification it holds — ``DIAG_PRINC char(4) Código do diagnóstico
    principal (CID10)`` — the inference is corroborated by a document, and the
    binding becomes usable. The promoted row keeps ``source='layout_doc'`` so the
    basis stays visible; nothing is promoted on the inference alone.
    """
    documented = catalog.query(
        "SELECT system, field_name, description, source_ref FROM field_documentation"
    )
    if not documented:
        return 0
    candidates = catalog.query(
        "SELECT system, field_name, codelist, confidence FROM field_codelists WHERE source = 'semantic_match'"
    )
    declared = classification_mentions()
    by_field: dict[tuple[str | None, str], tuple[str, str]] = {}
    for row in documented:
        by_field[(row["system"], row["field_name"])] = (
            fold(str(row["description"])),
            str(row["source_ref"]),
        )

    promoted: list[tuple[object, ...]] = []
    for row in candidates:
        key = (row["system"], row["field_name"])
        entry = by_field.get(key) or by_field.get((None, row["field_name"]))
        if entry is None:
            continue
        description, source_ref = entry
        mentions = declared.get(str(row["codelist"]).upper(), ())
        if not any(fold(m) in description for m in mentions):
            continue
        promoted.append(
            (
                row["system"], "", row["field_name"], row["codelist"], "layout_doc",
                f"{source_ref} (corroborates detector match)", 0.85,
            )
        )
    return catalog.executemany(
        """
        INSERT INTO field_codelists (system, family_id, field_name, codelist, source, source_ref, confidence)
        VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(system, family_id, field_name, codelist) DO UPDATE SET
            source=excluded.source, source_ref=excluded.source_ref, confidence=excluded.confidence
        """,
        promoted,
    )


def bind_by_semantic_type(catalog: CatalogStore) -> int:
    """Record reference tables the detectors think a field belongs to.

    ``DIAG_PRINC`` is the motivating case: TabNet's ``.DEF`` binds it to the
    per-chapter CID lists but never to the complete CID-10 table.

    **These bindings are candidates, not authority.** The evidence behind them is
    distributional — a measured membership rate — and letting an inference decide
    which labels appear on data would put §13's prohibition on guessing on the
    wrong side of the line. They are stored with ``source='semantic_match'`` and
    :func:`codelists_for` excludes them from labelling unless a ``.DEF`` or a
    layout document corroborates the same table. What they *are* good for is
    steering the reference join and telling a consumer where to look.
    """
    types = semantic_types()
    known = {
        str(r["value_group"])
        for r in catalog.query("SELECT DISTINCT value_group FROM dictionary WHERE value_group IS NOT NULL")
    }
    rows = catalog.query(
        """
        SELECT DISTINCT f.system, vp.field_name, vp.semantic_type, vp.semantic_confidence
          FROM variable_profiles vp
          JOIN families f ON f.family_id = vp.family_id
         WHERE vp.semantic_type IN ({})
        """.format(",".join("?" * len(types))),
        list(types),
    )
    payload: list[tuple[object, ...]] = []
    for row in rows:
        for candidate in types[str(row["semantic_type"])]:
            if candidate not in known:
                continue
            payload.append(
                (
                    row["system"], "", row["field_name"], candidate, "semantic_match",
                    f"detector:{row['semantic_type']}",
                    float(row["semantic_confidence"] or 0.0),
                )
            )
            break
    return catalog.executemany(
        """
        INSERT INTO field_codelists (system, family_id, field_name, codelist, source, source_ref, confidence)
        VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(system, family_id, field_name, codelist) DO NOTHING
        """,
        payload,
    )


def rollups_for(
    catalog: CatalogStore,
    *,
    system: str | None,
    field_name: str,
    observed: dict[str, int] | None = None,
    cache: DictionaryCache | None = None,
    labelled_by: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Every codelist bound to a field, with how coarse each one is.

    This is the answer to "what else can this column be grouped by" — the
    chapter/block/list hierarchies TabNet publishes alongside the raw codes, and
    which of them was chosen for labelling: ``labelled_by`` when given (the renderer's decision,
    ``label_bindings.field_decision``), the statistics' pick otherwise.
    """
    codelists = codelists_for(catalog, system=system, field_name=field_name, cache=cache)
    stats = codelist_stats(catalog, codelists, system=system)
    if not stats:
        return []
    granular = (
        set(labelled_by) if labelled_by is not None
        else {most_granular_codelist(catalog, codelists, system=system, observed=observed, cache=cache)}
    )
    total = sum(observed.values()) if observed else 0
    # One query for every candidate, not one per candidate: DIAG_PRINC is bound
    # to 114 codelists and the dictionary holds 19.9 million rows.
    _coverage = (
        codelist_coverage(catalog, [str(e["codelist"]) for e in stats], observed, system=system)
        if total and observed
        else {}
    )
    out: list[dict[str, Any]] = []
    for entry in stats:
        row = {
            "codelist": entry["codelist"],
            "codes": entry["codes"],
            "distinct_labels": entry["distinct_labels"],
            "granularity": round(float(entry["granularity"]), 4),
            "used_for_labels": entry["codelist"] in granular,
        }
        if total:
            row["observed_coverage"] = round(_coverage.get(str(entry["codelist"]), 0.0), 4)
        out.append(row)
    return sorted(out, key=lambda r: (-float(r.get("observed_coverage", 0.0)), -int(r["distinct_labels"])))


def codelist_coverage(
    catalog: CatalogStore,
    codelists: Sequence[str],
    observed: Mapping[str, int],
    *,
    system: str | None = None,
) -> dict[str, float]:
    """How much of ``observed`` each candidate codelist decodes — in ONE query.

    Asking per codelist meant one scan of the dictionary for each, and
    ``DIAG_PRINC`` is bound to 114 of them: with the dictionary at 19.9 million
    rows that turned ``describe()`` from fast into unbounded. The question only
    ever needs the *observed* values, which is a handful, so it is asked for all
    codelists and those values at once.
    """
    if not codelists or not observed:
        return {}
    values = sorted(observed)
    placeholders = ",".join("?" * len(codelists))
    value_slots = ",".join("?" * len(values))
    # `system = ?` when a system is given, and the clause omitted when it is not.
    # The tidier `(system IS ? OR ? IS NULL)` is not sargable: it makes the
    # leading column of ix_dict_lookup unusable for seeking, so SQLite falls back
    # to scanning the whole covering index — 19.9 million rows, every call.
    system_clause = "AND system = ?" if system else ""
    params: list[object] = [*codelists, *values]
    if system:
        params.append(system)
    rows = catalog.query(
        f"""
        SELECT value_group, value_raw FROM dictionary
         WHERE value_group IN ({placeholders})
           AND value_raw IN ({value_slots})
           {system_clause}
        """,
        params,
    )
    total = sum(observed.values()) or 1
    hits: dict[str, int] = {}
    seen: set[tuple[str, str]] = set()
    for r in rows:
        key = (str(r["value_group"]), str(r["value_raw"]))
        if key in seen:
            continue
        seen.add(key)
        hits[key[0]] = hits.get(key[0], 0) + observed.get(key[1], 0)
    return {codelist: hits.get(codelist, 0) / total for codelist in codelists}


def codelist_values(catalog: CatalogStore, codelist: str, *, system: str | None = None) -> dict[str, str]:
    # Same sargability point as `codelist_coverage`: an OR over the indexed
    # leading column turns a seek into a full scan.
    if system:
        rows = catalog.query(
            "SELECT value_raw, value_label FROM dictionary "
            "WHERE value_group = ? AND system = ?",
            (codelist, system),
        )
    else:
        rows = catalog.query(
            "SELECT value_raw, value_label FROM dictionary WHERE value_group = ?",
            (codelist,),
        )
    return {str(r["value_raw"]): str(r["value_label"]) for r in rows}


#: An ICD-10 category or subcategory as a rule's bound writes it: ``A00``, ``B99``, ``A090``.
_ICD_BOUND = re.compile(r"^[A-Z]\d{2}\d?$")


def apply_rules(
    catalog: CatalogStore, *, system: str | None, field_name: str, values: Sequence[str]
) -> dict[str, str]:
    """Resolve values that only an unexpanded range covers, e.g. ``A00-B99``.

    Widths are matched exactly, as everywhere: a value is in a range only at the range's own width. The one
    exception is a hierarchy, where a value is truncated to the bounds' width (``A001`` is in ``A00-B99``
    because a subcategory is in its category's chapter): the rules whose bounds are ICD-10 codes. A value shorter than
    an ICD bound is not padded to it, and no other range is compared after truncating or padding the value.
    """
    codelists = codelists_for(catalog, system=system, field_name=field_name) or [field_name]
    placeholders = ",".join("?" * len(codelists))
    rows = catalog.query(
        f"SELECT expression, value_label FROM dictionary_rules WHERE field_name IN ({placeholders})",
        codelists,
    )
    out: dict[str, str] = {}
    for row in rows:
        for part in str(row["expression"]).split(","):
            part = part.strip()
            if "-" not in part:
                continue
            lo, _, hi = part.partition("-")
            hierarchical = bool(_ICD_BOUND.match(lo) and _ICD_BOUND.match(hi))
            if not hierarchical and len(lo) != len(hi):
                continue
            n = len(lo) if not hierarchical else max(len(lo), len(hi))
            for value in values:
                if value in out or len(value) < n or (not hierarchical and len(value) != n):
                    continue
                if lo <= value[:n] <= hi:
                    out[value] = str(row["value_label"])
    return out


def coverage_for_field(
    catalog: CatalogStore,
    *,
    family_id: str,
    field_name: str,
    schema_signature: str,
    labels: dict[str, str] | None = None,
    cache: DictionaryCache | None = None,
) -> tuple[float, int, int, float]:
    """Fraction of *observed* values in a field that have a dictionary entry, with the part of it that a range
    rule decoded (``via_rule``: a hierarchical match, not an exact entry) given apart: ``(coverage, distinct
    values, distinct decoded, via_rule share of the observed mass)``.

    Weighted by observed mass, not by distinct value: a field whose top three
    codes cover 99.8% of rows and whose long tail is undecoded is not 40% covered,
    it is 99.8% covered, and reporting the former would misdirect the work.
    """
    rows = catalog.query(
        """
        SELECT value, count FROM value_frequencies
         WHERE family_id = ? AND field_name = ? AND schema_signature = ?
        """,
        (family_id, field_name, schema_signature),
    )
    if not rows:
        return 0.0, 0, 0, 0.0
    via_rule: dict[str, str] = {}
    if labels is None:
        system_row = catalog.query("SELECT system FROM families WHERE family_id = ?", (family_id,))
        system = system_row[0]["system"] if system_row else None
        observed = {str(r["value"]): int(r["count"]) for r in rows}
        labels = lookup(
            catalog, system=system, field_name=field_name, observed=observed, cache=cache
        )
        unresolved = [r["value"] for r in rows if r["value"] not in labels]
        if unresolved:
            via_rule = apply_rules(catalog, system=system, field_name=field_name, values=unresolved)
    total = sum(int(r["count"]) for r in rows)
    exact = sum(int(r["count"]) for r in rows if r["value"] in labels)
    by_rule = sum(int(r["count"]) for r in rows if r["value"] in via_rule)
    decoded_distinct = sum(1 for r in rows if r["value"] in labels or r["value"] in via_rule)
    return ((exact + by_rule) / total if total else 0.0), len(rows), decoded_distinct, (by_rule / total if total else 0.0)


def all_codelist_names(catalog: CatalogStore) -> list[str]:
    """Every codelist name, once. Hoist this out of any loop over fields.

    ``SELECT DISTINCT value_group FROM dictionary`` is a full scan of a table
    with millions of rows; running it once per field turns a report into a
    coffee break.
    """
    return [
        str(r["value_group"])
        for r in catalog.query(
            "SELECT DISTINCT value_group FROM dictionary WHERE value_group IS NOT NULL"
        )
    ]


def match_codelist_by_name(
    catalog: CatalogStore, field_name: str, *, names: Sequence[str] | None = None
) -> list[str]:
    """Codelists whose name matches a field name — a *candidate*, not a binding.

    ``SEXO`` → ``SEXO.CNV`` is obvious and correct; the point of returning
    candidates rather than applying them is that "obvious" is how a wrong mapping
    gets in without provenance. Promote one with :func:`persist_bindings` using
    ``source='name_match'`` so the weaker basis stays visible.
    """
    groups = list(names) if names is not None else all_codelist_names(catalog)
    upper = field_name.upper()
    return sorted(
        group
        for group in groups
        if group == upper
        or fnmatch.fnmatch(group, f"{upper}*")
        or fnmatch.fnmatch(upper, f"{group}*")
    )


def conflicts_report(catalog: CatalogStore, limit: int = 50) -> list[dict[str, object]]:
    rows = catalog.query(
        """
        SELECT system, field_name AS scope, value_raw, claim_a, source_a, claim_b, source_b
          FROM dictionary_conflicts ORDER BY id DESC LIMIT ?
        """,
        (limit,),
    )
    return [dict(r) for r in rows]
