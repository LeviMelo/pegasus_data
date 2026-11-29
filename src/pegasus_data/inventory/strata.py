"""Schema strata — the unit of sampling (D2).

The prior scan characterised each *family* from a single file, so
``schema_drift.drift_flag = False`` across all 233 families was absence of
measurement, not evidence of stability. The worked case in the brief: family
``SIHSUS_RD_cc57a5d875`` spans 1992-01 → 2026-05 across 12,101 files and was
described from ``RDAC9201.dbc`` — Acre, January 1992, 35 columns. The
113-column modern schema was invisible.

The fix is to sample by **stratum**, keyed ``(system, series, year)``. A DATASUS
schema is the serialisation of a national paper form, so it varies with time and
system — not with state, and not with month. One file per stratum is therefore
sufficient *and* necessary: fewer misses generations, more buys nothing.

Sampling within a stratum is deterministic (sorted by path) so a re-run picks the
same file and results are reproducible.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..catalog.store import CatalogStore


@dataclass(slots=True)
class Stratum:
    system: str
    series: str | None
    year: int | None
    paths: list[str] = field(default_factory=list)
    #: The edition its files are in (ADR-0256); None is the default edition, whose ids are what they always were.
    edition: str | None = None
    #: ``path -> byte size``, where the crawl recorded one. Used only to pick the
    #: cheapest representative; an absent size sorts last so it is never
    #: preferred over a file whose cost is known.
    sizes: dict[str, int] = field(default_factory=dict)

    @property
    def stratum_id(self) -> str:
        seed = f"{self.system}|{self.series or ''}|{self.year if self.year is not None else ''}"
        infix = ""
        if self.edition:
            seed += f"|{self.edition}"
            infix = f"{self.edition}_"
        return f"{self.system}_{self.series or 'NA'}_{self.year if self.year is not None else 'NA'}_{infix}" + (
            hashlib.sha256(seed.encode()).hexdigest()[:8])

    @property
    def file_count(self) -> int:
        return len(self.paths)

    def sample_path(self) -> str | None:
        """The cheapest representative, then path order to break ties.

        Deliberately *not* "the earliest" — that is what produced the 1992 Acre
        sample. Within a stratum every file shares a system, series and year, so
        every member has the same schema and any of them answers the question the
        sample is asked. Given that, the only thing left to optimise is cost.

        And the cost varies enormously. A stratum can hold RDAC (Acre, tens of
        KB) beside RDSP (São Paulo, tens of MB), or a single BR-wide national
        file; profiling 4,228 strata means 4,228 downloads, and picking by name
        was picking blind. Sorting by size makes the sweep affordable without
        changing a single answer it produces. Ties break on path so the choice
        stays reproducible.
        """
        if not self.paths:
            return None
        # A representation whose header the census can read comes first. SIH-RD
        # 2008/2010/2012/2014 are published as .dbc AND as .xml/.csv under
        # /SIHSUS/<year>/; when the cheapest member was an .xml the census could
        # not read it, the stratum stayed 'pending', and those four years had no
        # family, so nothing could fetch them (inventory, 2026-09-28).
        # A stratum of archives with a stray loose file (SIA APAC 2002: 266
        # .exe, 2 .dbf) samples an archive, so the census records the members
        # every other file of the stratum is named after (ADR-0077).
        archives = sum(p.lower().endswith(".exe") for p in self.paths)
        prefer_archive = archives * 2 > len(self.paths)

        def rank(p: str) -> int:
            return 0 if prefer_archive and p.lower().endswith(".exe") else _census_rank(p) + prefer_archive

        return min(self.paths, key=lambda p: (rank(p), self.sizes.get(p, 1 << 62), p))


def build_strata(rows: Iterable[dict[str, Any]]) -> list[Stratum]:
    """Group parsed file facts into ``(system, series, year, edition)`` strata.

    A row's ``edition`` is None in the default edition. Another edition's files are their own stratum, sampled from
    their own file: a SINAN year's Dados Abertos export has other columns than its DBC (ADR-0256), and sampling the
    DBC for both hung the export on the DBC's family (ADR-0190).

    Files whose year could not be decided (an ambiguous directory convention)
    still get a stratum with ``year = None`` rather than being dropped — an
    undated file is a coverage question, not a non-file.
    """
    groups: dict[tuple[str, str | None, int | None, str | None], Stratum] = {}
    for row in rows:
        system = str(row.get("system") or "UNKNOWN")
        series = row.get("series_prefix")
        year = row.get("year")
        key = (system, str(series) if series else None,
               int(year) if isinstance(year, (int, float, str)) and str(year).strip() else None, row.get("edition") or None)
        stratum = groups.get(key)
        if stratum is None:
            stratum = Stratum(system=key[0], series=key[1], year=key[2], edition=key[3])
            groups[key] = stratum
        path = str(row["path"])
        stratum.paths.append(path)
        size = row.get("size")
        if size is not None:
            try:
                stratum.sizes[path] = int(size)
            except (TypeError, ValueError):
                pass
    for stratum in groups.values():
        stratum.paths.sort()
    return sorted(groups.values(), key=lambda s: (s.system, s.series or "", s.year or 0, s.edition or ""))


def persist_strata(catalog: CatalogStore, strata: Sequence[Stratum]) -> int:
    catalog.executemany(
        """
        INSERT INTO strata (stratum_id, system, series, year, file_count, sampled_path, sample_status)
        VALUES (?,?,?,?,?,?, 'pending')
        ON CONFLICT(stratum_id) DO UPDATE SET
            file_count=excluded.file_count,
            -- A sample that produced a schema is kept, so the answer is
            -- reproducible. One that never did is replaced by today's best
            -- choice: pinning it kept four SIH-RD years on an unreadable .xml.
            sampled_path=CASE WHEN strata.schema_signature IS NULL
                              THEN excluded.sampled_path
                              ELSE COALESCE(strata.sampled_path, excluded.sampled_path) END
        """,
        [
            (s.stratum_id, s.system, s.series, s.year, s.file_count, s.sample_path())
            for s in strata
        ],
    )
    # Membership is replaced, not merged. A correction that moves a file between
    # strata leaves it listed in both if the old rows survive, and the stale entry
    # is enough to keep a stratum's sample — and the schema signature derived from
    # it — pointing at a file that no longer belongs to it.
    catalog.executemany(
        "DELETE FROM stratum_members WHERE stratum_id = ?", [(s.stratum_id,) for s in strata]
    )
    members: list[tuple[str, str]] = []
    for s in strata:
        members.extend((s.stratum_id, p) for p in s.paths)
    catalog.executemany(
        "INSERT OR IGNORE INTO stratum_members (stratum_id, path) VALUES (?,?)", members
    )

    # A stratum id is a hash of (system, series, year), so it survives a
    # re-inventory even when the files that belong to it change. When a
    # correction moves files between strata, the recorded sample — and therefore
    # the schema signature derived from it — can end up describing a file the
    # stratum no longer contains. That is how a 2008 stratum came to claim the
    # 113-column signature of a 2014 file. Invalidate any such stratum so the
    # next profile run re-derives it rather than inheriting a stale answer.
    catalog.execute(
        """
        UPDATE strata
           SET sampled_path = NULL, sampled_member = NULL, schema_signature = NULL,
               field_count = NULL, sample_status = 'pending', sample_error = NULL
         WHERE sampled_path IS NOT NULL
           AND NOT EXISTS (
                SELECT 1 FROM stratum_members m
                 WHERE m.stratum_id = strata.stratum_id AND m.path = strata.sampled_path
           )
        """
    )
    # Re-seed the sample for anything just invalidated, and for anything new.
    # executemany commits inside the lock; the bare conn.commit() this had
    # after it could land mid-way through another thread's write().
    catalog.executemany(
        "UPDATE strata SET sampled_path = ? WHERE stratum_id = ? AND sampled_path IS NULL",
        [(s.sample_path(), s.stratum_id) for s in strata if s.sample_path()],
    )
    return len(strata)


def sample_plan(catalog: CatalogStore, *, systems: Sequence[str] | None = None, only_pending: bool = True) -> list[dict[str, object]]:
    """The list of files to fetch and profile: one per stratum."""
    clauses = ["sampled_path IS NOT NULL"]
    params: list[object] = []
    if only_pending:
        # 'header' means the schema census read this stratum's columns from a
        # file header. That is strictly less than profiling — it says nothing
        # about values — so such a stratum is still OUTSTANDING here. Matching
        # only 'pending' let the cheap census silently disable the expensive
        # stage that follows it: `all` runs schemas before profile, so profile
        # would have found nothing to do and reported success.
        clauses.append("sample_status IN ('pending', 'header')")
    if systems:
        clauses.append(f"system IN ({','.join('?' * len(systems))})")
        params.extend(systems)
    rows = catalog.query(
        f"SELECT stratum_id, system, series, year, file_count, sampled_path, sampled_member, "
        f"schema_signature, field_count "
        f"FROM strata WHERE {' AND '.join(clauses)} ORDER BY system, series, year",
        params,
    )
    return [dict(r) for r in rows]


def coverage_by_system(catalog: CatalogStore) -> list[dict[str, object]]:
    rows = catalog.query(
        """
        SELECT system,
               COUNT(*)                                        AS strata,
               SUM(CASE WHEN sample_status='ok' THEN 1 ELSE 0 END)     AS sampled,
               SUM(CASE WHEN sample_status='failed' THEN 1 ELSE 0 END) AS failed,
               SUM(file_count)                                  AS files,
               MIN(year)                                        AS year_min,
               MAX(year)                                        AS year_max,
               COUNT(DISTINCT schema_signature)                 AS schema_generations
          FROM strata
         GROUP BY system
         ORDER BY files DESC
        """
    )
    return [dict(r) for r in rows]


def prune_orphan_strata(
    catalog: CatalogStore, keep: set[str], *, systems: Sequence[str] | None = None
) -> int:
    """Drop strata that the current file facts no longer produce.

    Strata are derived data, so re-running ``inventory`` must be able to replace
    them, not merely add to them. Anything keyed on a value that has since been
    corrected — a year, a series — yields a different ``stratum_id``, and the
    stale row would otherwise keep feeding families, drift reports and coverage
    numbers that no longer reflect the catalog.
    """
    clause = ""
    params: list[object] = []
    if systems:
        clause = f" WHERE system IN ({','.join('?' * len(systems))})"
        params = list(systems)
    existing = {str(r["stratum_id"]) for r in catalog.query(f"SELECT stratum_id FROM strata{clause}", params)}
    # Archive-member strata are derived during profiling, not here, and their
    # parent is what inventory knows about; keep them if their parent survives.
    orphans = [
        s for s in existing - keep
        if s.split("#", 1)[0] not in keep or "#" not in s
    ]
    if not orphans:
        return 0
    catalog.executemany("DELETE FROM strata WHERE stratum_id = ?", [(s,) for s in orphans])
    catalog.executemany("DELETE FROM stratum_members WHERE stratum_id = ?", [(s,) for s in orphans])
    return len(orphans)


def _census_rank(path: str) -> int:
    """0 for a header the census reads from bytes (DBF/DBC), 1 for a CSV (a zipped one is read by range, ADR-0256),
    2 else."""
    lower = path.lower()
    if lower.endswith((".dbc", ".dbf")):
        return 0
    if lower.endswith((".csv", ".csv.zip")):
        return 1
    return 2


def expand_archive_strata(catalog: CatalogStore, strata: Sequence[Stratum]) -> int:
    """One stratum per member kind of a multi-table archive, over all its files.

    SIA's 2001-2007 APAC archives (``ACAC0201.EXE``) each carry seven tables
    (``ACAC0201.DBF``, ``PCAC0201.DBF`` …). The census records the sampled
    archive's members in ``archive_members``; here every other kind becomes a
    stratum ``<parent>#<kind>`` spanning EVERY archive of the parent, so each
    kind's family reaches all its months, not only the one sampled (ADR-0077).
    Returns the member strata written.
    """
    from .naming import member_kind

    written = 0
    for stratum in strata:
        sample = stratum.sample_path()
        if not sample:
            continue
        # Each archive's OWN members, where the census listed them (ADR-0103).
        # Expanding one sampled archive's list over the whole state-year listed
        # tables that 22 of 27 archives lack and missed tables they hold.
        listed: dict[str, list[str]] = {}
        for row in catalog.query(
            f"SELECT archive_path, member FROM archive_members WHERE member_role = 'data' "
            f"AND archive_path IN ({','.join('?' * len(stratum.paths))}) ORDER BY member",
            tuple(stratum.paths),
        ):
            listed.setdefault(str(row["archive_path"]), []).append(str(row["member"]))
        if max((len(v) for v in listed.values()), default=0) < 2:
            continue
        kinds: dict[str, tuple[str, str]] = {}  # kind -> (an archive holding it, its member)
        holders: dict[str, list[str]] = {}
        for path in stratum.paths:
            members = listed.get(path)
            if members is None:
                continue
            for member in members:
                kind = member_kind(path, member, stratum.series or "")
                if not kind or kind == (stratum.series or "").upper():
                    continue
                kinds.setdefault(kind, (path, member))
                holders.setdefault(kind, []).append(path)
        unlisted = [p for p in stratum.paths if p not in listed]
        # The parent stratum is itself one component (ACAC0501.DBF in
        # ACAC0501.EXE): it too covers only the archives holding it, and it
        # samples ITS member. SIASUS_AC_2005 had sampled COAP0511.DBF, so the
        # year's AC tables took the CO layout and all 324 archives.
        parent_kind = (stratum.series or "").upper()
        own: list[tuple[str, str]] = [
            (path, m) for path in stratum.paths for m in listed.get(path, ())
            if member_kind(path, m, stratum.series or "") == parent_kind
        ]
        if own:
            own_paths = sorted({path for path, _ in own} | set(unlisted))
            catalog.execute("DELETE FROM stratum_members WHERE stratum_id = ?", (stratum.stratum_id,))
            catalog.executemany(
                "INSERT OR IGNORE INTO stratum_members (stratum_id, path) VALUES (?,?)",
                [(stratum.stratum_id, path) for path in own_paths],
            )
            sampled = catalog.query(
                "SELECT sampled_path, sampled_member FROM strata WHERE stratum_id = ?", (stratum.stratum_id,)
            )
            current = str(sampled[0]["sampled_member"] or "") if sampled else ""
            if current and member_kind(str(sampled[0]["sampled_path"]), current, stratum.series or "") != parent_kind:
                catalog.execute(
                    "UPDATE strata SET sampled_path = ?, sampled_member = ?, schema_signature = NULL, "
                    "sample_status = 'pending', file_count = ? WHERE stratum_id = ?",
                    (own[0][0], own[0][1], len(own_paths), stratum.stratum_id),
                )
            else:
                catalog.execute(
                    "UPDATE strata SET file_count = ? WHERE stratum_id = ?", (len(own_paths), stratum.stratum_id)
                )
        for kind, (sample_path, member) in sorted(kinds.items()):
            child = f"{stratum.stratum_id}#{kind}"
            # An archive the census has not listed yet keeps the old assumption,
            # so nothing is lost before the census reaches it.
            paths = sorted(set(holders[kind]) | set(unlisted))
            catalog.execute(
                """
                INSERT INTO strata (stratum_id, system, series, year, file_count, sampled_path,
                                    sampled_member, sample_status)
                VALUES (?,?,?,?,?,?,?, 'pending')
                ON CONFLICT(stratum_id) DO UPDATE SET file_count = excluded.file_count
                """,
                (child, stratum.system, kind, stratum.year, len(paths), sample_path, member),
            )
            catalog.execute("DELETE FROM stratum_members WHERE stratum_id = ?", (child,))
            catalog.executemany(
                "INSERT OR IGNORE INTO stratum_members (stratum_id, path) VALUES (?,?)",
                [(child, p) for p in paths],
            )
            written += 1
    return written

