"""SQLite access for the catalog: migrations, upserts, append-only history.

The catalog is the module's memory. Every layer writes here before returning, so
that any command can be interrupted and resumed from whatever the catalog knows.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 4

_LEGACY_RELATION_FIELDS = (
    "system", "dataset", "field_name", "relation_type", "target_type",
    "target_name", "artifact", "source_namespace", "target_namespace",
    "valid_from", "valid_to", "status", "evidence",
)


def utcnow() -> str:
    """ISO-8601 UTC timestamp, second precision, used for every catalog stamp."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _schema_sql() -> str:
    return resources.files("pegasus_data.catalog").joinpath("schema.sql").read_text(encoding="utf-8")


def _semantic_relation_id(row: Any) -> str:
    """Stable identity for one semantic assertion and its validity window."""
    keys = set(row.keys()) if hasattr(row, "keys") else set(row)

    def value(name: str) -> str:
        if name == "authority" and name not in keys:
            return "curated"
        return str(row[name] or "")

    identity = [
        value(name)
        for name in (
            "authority", "system", "dataset", "field_name", "relation_type",
            "target_type", "target_name", "valid_from", "valid_to",
        )
    ]
    payload = json.dumps(identity, ensure_ascii=True, separators=(",", ":"))
    return "rel_" + hashlib.sha256(payload.encode()).hexdigest()[:24]


def _legacy_relation_signature(row: Any) -> tuple[str, ...]:
    """Content identity shared by old relation rows and adjudication JSON."""
    return tuple(str(row.get(name) or "") for name in _LEGACY_RELATION_FIELDS)


def _legacy_local_relation_signatures(conn: sqlite3.Connection) -> set[tuple[str, ...]]:
    """Relations proven local by a resolved adjudication item's decision JSON."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='adjudication_items'"
    ).fetchone()
    if exists is None:
        return set()
    signatures: set[tuple[str, ...]] = set()
    for row in conn.execute(
        "SELECT resolution FROM adjudication_items "
        "WHERE status='adjudicated' AND resolution IS NOT NULL"
    ):
        try:
            decision = json.loads(str(row[0]))
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(decision, dict) and all(
            name in decision for name in _LEGACY_RELATION_FIELDS
        ):
            signatures.add(_legacy_relation_signature(decision))
    return signatures


def _migrate_semantic_relation_identity(
    conn: sqlite3.Connection, schema: str
) -> None:
    """Losslessly give legacy semantic relations temporal assertion identities.

    This is deliberately narrower than the generic table rebuild command: the
    old table has exactly one row per semantic slot, every column is preserved,
    and the new key is deterministically derived from those preserved values.
    """
    columns = [str(row[1]) for row in conn.execute("PRAGMA table_info(semantic_relations)")]
    if not columns or "relation_id" in columns:
        return
    match = next(
        (item for item in _CREATE_TABLE.finditer(schema) if item.group(1) == "semantic_relations"),
        None,
    )
    if match is None:  # pragma: no cover - the shipped schema is tested separately
        raise CatalogSchemaError("no shipped semantic_relations declaration")
    rows = list(conn.execute("SELECT * FROM semantic_relations"))
    local_signatures = _legacy_local_relation_signatures(conn)
    classified = []
    for row in rows:
        authority = (
            "local"
            if _legacy_relation_signature(dict(row)) in local_signatures
            else "curated"
        )
        identity = {**dict(row), "authority": authority}
        classified.append(
            (
                _semantic_relation_id(identity),
                authority,
                *(row[name] for name in _LEGACY_RELATION_FIELDS),
            )
        )
    conn.commit()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "ALTER TABLE semantic_relations RENAME TO semantic_relations__legacy_identity"
        )
        conn.execute(match.group(0).rstrip(";"))
        conn.executemany(
            "INSERT INTO semantic_relations (relation_id, authority, "
            + ", ".join(_LEGACY_RELATION_FIELDS)
            + ") VALUES ("
            + ",".join("?" for _ in range(len(_LEGACY_RELATION_FIELDS) + 2))
            + ")",
            classified,
        )
        conn.execute("DROP TABLE semantic_relations__legacy_identity")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _repair_v3_semantic_relation_authority(conn: sqlite3.Connection) -> None:
    """Repair catalogs already opened by the v3 all-local migration.

    Existing curated rows are trustworthy because only the v3 seeder could have
    written them. A v3 local row is durable only when adjudication evidence proves
    it; otherwise it is the legacy curated output that v3 misclassified.
    """
    columns = [str(row[1]) for row in conn.execute("PRAGMA table_info(semantic_relations)")]
    if "relation_id" not in columns or "authority" not in columns:
        return
    local_signatures = _legacy_local_relation_signatures(conn)
    rewritten: dict[str, tuple[Any, ...]] = {}
    changed = False
    for row in conn.execute("SELECT * FROM semantic_relations"):
        values = dict(row)
        authority = str(values.get("authority") or "local")
        if authority != "curated":
            authority = (
                "local"
                if _legacy_relation_signature(values) in local_signatures
                else "curated"
            )
        identity = {**values, "authority": authority}
        relation_id = _semantic_relation_id(identity)
        changed |= relation_id != row["relation_id"] or authority != row["authority"]
        rewritten[relation_id] = (
            relation_id,
            authority,
            *(row[name] for name in _LEGACY_RELATION_FIELDS),
        )
    if not changed:
        return
    conn.commit()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM semantic_relations")
        conn.executemany(
            "INSERT INTO semantic_relations (relation_id, authority, "
            + ", ".join(_LEGACY_RELATION_FIELDS)
            + ") VALUES ("
            + ",".join("?" for _ in range(len(_LEGACY_RELATION_FIELDS) + 2))
            + ")",
            rewritten.values(),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


_CREATE_TABLE = re.compile(
    r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+(\w+)\s*\((.*?)\n\);", re.S | re.I
)
#: Line-leading words that start a table constraint rather than a column.
_CONSTRAINT_WORDS = {"primary", "foreign", "unique", "check", "constraint"}


def _declared_constraints(schema: str) -> dict[str, dict[str, Any]]:
    """Table-level constraints the shipped schema declares, per table.

    ``_declared_columns`` deliberately skips any line beginning with a
    constraint word, which is right for reading columns and meant nothing else
    read them at all. So a changed composite ``PRIMARY KEY (a, b)``, a changed
    ``UNIQUE``, or a changed foreign key looked identical to the checker, and a
    catalog whose keys no longer match the code that reads it passed as
    migrated.

    Returns ``{table: {"pk": [...], "unique": [[...], ...], "fk": [(col, ref_table, ref_col), ...]}}``.
    """
    out: dict[str, dict[str, object]] = {}
    for table, body in _CREATE_TABLE.findall(schema):
        pk: list[str] = []
        unique: list[list[str]] = []
        fks: list[tuple[str, str, str]] = []
        for raw in body.splitlines():
            line = raw.split("--", 1)[0].strip().rstrip(",")
            if not line:
                continue
            lowered = line.lower()
            first = lowered.split()[0] if lowered.split() else ""
            if first == "primary" and "(" in line:
                pk = _column_list(line)
            elif first == "unique" and "(" in line:
                unique.append(_column_list(line))
            elif first == "foreign" and "references" in lowered:
                cols = _column_list(line)
                ref = lowered.split("references", 1)[1].strip()
                ref_table = ref.split("(")[0].strip().strip('"')
                ref_cols = _column_list(ref) if "(" in ref else []
                for i, col in enumerate(cols):
                    fks.append(
                        (col, ref_table, ref_cols[i] if i < len(ref_cols) else col)
                    )
            elif first not in _CONSTRAINT_WORDS:
                # An inline `PRIMARY KEY` on a single column counts too.
                parts = line.split()
                name = parts[0].strip('"')
                if name.isidentifier() and "primary key" in lowered:
                    pk = [name]
                if name.isidentifier() and re.search(r"\bunique\b", lowered):
                    unique.append([name])
        out[table] = {"pk": pk, "unique": sorted(unique), "fk": sorted(fks)}
    return out


def _column_list(fragment: str) -> list[str]:
    """The identifiers inside the first parenthesised group of ``fragment``."""
    if "(" not in fragment:
        return []
    # The FIRST balanced group, not everything up to the last `)`. A line like
    # `FOREIGN KEY (path) REFERENCES files (path)` has two groups, and rsplit
    # swallowed the text between them into the column name.
    after = fragment.split("(", 1)[1]
    inner = after.split(")", 1)[0]
    return [c.strip().strip('"') for c in inner.split(",") if c.strip()]


def _actual_constraints(conn: sqlite3.Connection, table: str) -> dict[str, Any]:
    """The same shape, read from the installed database."""
    info = list(conn.execute(f"PRAGMA table_info({table})"))
    # PRAGMA reports pk as a 1-based position, so ordering is recoverable and a
    # REORDERED composite key is a real difference rather than a set equality.
    pk = [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])]
    unique: list[list[str]] = []
    for idx in conn.execute(f"PRAGMA index_list({table})"):
        if not idx[2]:  # not unique
            continue
        cols = [r[2] for r in conn.execute(f"PRAGMA index_info({idx[1]})")]
        if cols and cols != pk:
            unique.append(sorted(cols))
    fks = sorted(
        (str(r[3]), str(r[2]), str(r[4] or r[3]))
        for r in conn.execute(f"PRAGMA foreign_key_list({table})")
    )
    return {"pk": pk, "unique": sorted(unique), "fk": fks}


def _declared_columns(schema: str) -> dict[str, dict[str, str]]:
    """``table -> {column: type declaration}`` as the shipped schema declares it."""
    out: dict[str, dict[str, str]] = {}
    for table, body in _CREATE_TABLE.findall(schema):
        columns: dict[str, str] = {}
        for raw in body.splitlines():
            line = raw.split("--", 1)[0].strip().rstrip(",")
            if not line:
                continue
            parts = line.split()
            if not parts or parts[0].lower() in _CONSTRAINT_WORDS:
                continue
            name = parts[0].strip('"')
            if not name.isidentifier():
                continue
            columns[name] = " ".join(parts[1:]) or "TEXT"
        out[table] = columns
    return out


class CatalogSchemaError(RuntimeError):
    """The catalog on disk cannot be brought to the shipped schema.

    Raised rather than opened. The alternative — carrying on against a database
    whose shape does not match what the code expects — is the failure mode this
    module has already hit twice: ``CREATE TABLE IF NOT EXISTS`` silently kept an
    old table, and every query written against the new one failed far away from
    the cause. A mismatch that additive migration cannot close is not something
    to work around at runtime.
    """


def _structural_mismatches(conn: sqlite3.Connection, schema: str) -> list[str]:
    """Differences additive migration cannot fix, described for a human.

    Additive column migration handles the only change this schema has ever made:
    gaining a nullable column. Anything else — a changed primary key, a column
    whose declared type no longer matches, a table the shipped schema no longer
    declares the same way — needs a deliberate rebuild, and pretending otherwise
    is how a catalog quietly diverges from the code that reads it.
    """
    problems: list[str] = []
    declared = _declared_columns(schema)
    constraints = _declared_constraints(schema)
    existing_tables = {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    for table, columns in declared.items():
        if table not in existing_tables:
            continue
        actual = {r[1]: (r[2] or "").upper() for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in columns.items():
            upper = decl.upper()
            if name not in actual and (
                "PRIMARY KEY" in upper
                or ("NOT NULL" in upper and "DEFAULT" not in upper)
            ):
                problems.append(
                    f"{table}.{name}: the shipped schema declares it {upper.strip()}, "
                    "which cannot be added to an existing table without weakening it"
                )
        for name, decl in columns.items():
            if name not in actual:
                continue
            want_type = decl.split()[0].upper() if decl.split() else "TEXT"
            have = actual[name]
            if have and want_type and have != want_type:
                problems.append(
                    f"{table}.{name}: catalog has {have}, shipped schema declares {want_type}"
                )
        # TABLE-LEVEL constraints, which the column reader skips by design and
        # nothing else was reading. A composite key that changed order, a
        # UNIQUE that came or went, a foreign key that moved: all of them make
        # the catalog disagree with the code, and all of them passed.
        want = constraints.get(table, {})
        have = _actual_constraints(conn, table)
        want_pk = list(want.get("pk") or []) or [
            name for name, decl in columns.items() if "PRIMARY KEY" in decl.upper()
        ]
        if want_pk != have["pk"]:
            problems.append(
                f"{table}: primary key is {have['pk']}, shipped schema declares {want_pk}"
            )
        if list(want.get("unique") or []) != have["unique"]:
            problems.append(
                f"{table}: UNIQUE constraints are {have['unique']}, shipped schema "
                f"declares {want['unique']}"
            )
        if list(want.get("fk") or []) != have["fk"]:
            problems.append(
                f"{table}: foreign keys are {have['fk']}, shipped schema declares "
                f"{want['fk']}"
            )
    return problems


def _missing_columns(
    conn: sqlite3.Connection, schema: str
) -> list[tuple[str, str, str]]:
    """Columns the schema declares that this database does not have yet."""
    existing_tables = {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    missing: list[tuple[str, str, str]] = []
    for table, columns in _declared_columns(schema).items():
        if table not in existing_tables:
            continue
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in columns.items():
            if name in have:
                continue
            # A column added to a populated table must be nullable and unkeyed;
            # SQLite refuses anything else, and so would the data. But stripping
            # the constraint and adding the column anyway produces a database
            # WEAKER than the schema declares, silently — so a column that
            # carries a constraint is refused here and left to the structural
            # check, which names it and points at `catalog-rebuild`.
            upper = decl.upper()
            if "PRIMARY KEY" in upper or ("NOT NULL" in upper and "DEFAULT" not in upper):
                continue
            missing.append((table, name, decl.strip() or "TEXT"))
    return missing


#: How many results one store remembers (see ``CatalogStore.memo``).
_MEMO_MAX = 256
#: How many catalogs one process keeps a shared connection to.
_SHARED_MAX = 4
_SHARED: dict[str, CatalogStore] = {}
_SHARED_LOCK = threading.Lock()


def _identity(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino


def _acquire_shared(cls: type[CatalogStore], path: Path) -> CatalogStore:
    key = str(path.resolve())
    with _SHARED_LOCK:
        store = _SHARED.get(key)
        identity = _identity(path)
        if store is not None and (identity is None or store._identity != identity):
            # the file was replaced (deleted and rebuilt): the open connection belongs to the old one
            del _SHARED[key]
            _retire(store)
            store = None
        if store is None:
            store = cls(path, read_only=True)
            store._shared_key = key
            store._identity = _identity(path)
            _SHARED[key] = store
            while len(_SHARED) > _SHARED_MAX:
                oldest = next(iter(_SHARED))
                if oldest == key:
                    break
                _retire(_SHARED.pop(oldest))
        else:
            _SHARED[key] = _SHARED.pop(key)          # most recently used last
        store._shared_users += 1
        return store


def _retire(store: CatalogStore) -> None:
    """Close a shared store as soon as nobody uses it (now, when nobody does)."""
    store._retired = True
    if store._shared_users <= 0:
        store._close_connection()


def _release_shared(store: CatalogStore) -> None:
    with _SHARED_LOCK:
        store._shared_users = max(0, store._shared_users - 1)
        if store._retired and store._shared_users == 0:
            store._close_connection()


def close_shared() -> None:
    """Close every shared connection that nobody holds, and retire the others (a test removing a catalog; a process
    about to delete a data home)."""
    with _SHARED_LOCK:
        stores = list(_SHARED.values())
        _SHARED.clear()
    for store in stores:
        _retire(store)


#: Serialises the first open of a catalog (`CatalogStore._open`).
_OPENING = threading.Lock()


class CatalogStore:
    """A connection to the catalog database.

    Thread-safe for the access pattern the pipeline uses: many worker threads
    calling short write methods. Writes are serialised behind one lock; reads go
    through the same connection, which SQLite handles fine at this concurrency.
    """

    def __init__(
        self, path: str | Path, *, read_only: bool = False, strict_schema: bool = True
    ) -> None:
        """``strict_schema=False`` opens a catalog ``migrate`` would refuse.

        Only the repair path wants this: ``rebuild_table`` has to open a database
        whose shape is exactly the reason opening it fails. Nothing on the normal
        path should pass it.
        """
        self.path = Path(path)
        self.read_only = read_only
        self.strict_schema = strict_schema
        if not read_only:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        #: ``memo`` results, valid for ``_memo_version`` only (read-only stores).
        self._memo: dict[Any, Any] = {}
        self._memo_version: int | None = None
        #: A process-wide store (``shared``): ``close`` releases a user instead of closing the connection.
        self._shared_users = 0
        self._shared_key: str | None = None
        self._identity: tuple[int, int] | None = None
        self._retired = False
        with _OPENING:
            self._open(read_only)

    def _open(self, read_only: bool) -> None:
        """Seed, connect and migrate. One at a time in a process: two threads opening a catalog that does not exist
        yet both installed the seed and set the journal mode, and one failed with "database is locked" after its
        unit's files were already in the lake (a fresh home landing two intake units, 3 of 16 runs; 2026-12-06)."""
        if not self.path.exists():
            # A catalog that does not exist yet starts from the shipped seed:
            # what the tree is and what it means (ADR-0067, catalog/seed.py).
            from .seed import install_seed

            install_seed(self.path)
        if read_only and not self.path.exists():
            raise FileNotFoundError(
                f"no catalog at {self.path}, and this build ships no seed to start one from; "
                "run `pegasus-data crawl` (or any `fetch`) to create it, or check `pegasus-data where`"
            )
        if read_only:
            uri = f"file:{self.path.as_posix()}?mode=ro"
            self.conn = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=30)
        else:
            self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=60)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if not read_only:
            self.conn.execute("PRAGMA journal_mode = WAL")
            self.conn.execute("PRAGMA synchronous = NORMAL")
            self.migrate()

    # ---------------------------------------------------------------- lifecycle

    def migrate(self) -> None:
        """Create anything missing, then add columns the schema has gained.

        ``CREATE TABLE IF NOT EXISTS`` creates a table and then never touches it
        again, so a catalog written by an older build keeps its old columns and
        every query against a new one fails. The catalog ships alongside the lake
        and is meant to be re-crawled into over years, so upgrading it in place is
        a requirement, not a convenience.

        Additive changes are applied automatically. The one structural exception
        is the explicitly versioned, lossless semantic-relation identity migration:
        every old row and column is retained while a deterministic temporal key is
        added. Other structural changes still require an explicit rebuild.

        What is *not* left silent is the case additive migration cannot reach: a
        changed type, a changed primary key, a dropped column. Those are refused,
        loudly, with :class:`CatalogSchemaError`. Rebuilding the table instead —
        automatically, at open time, without being asked — is the more dangerous
        of the two options the reviewer offered: a rebuild copies only the columns
        both schemas share, so a schema that dropped a column would delete that
        column's data on the next ordinary open, with no prompt and no backup. A
        catalog that took a full crawl to populate should not be reshaped as a
        side effect of opening it. The rebuild exists, but it is explicit:
        :meth:`rebuild_table`, reached from ``pegasus-data catalog-rebuild``.
        """
        with self._lock:
            schema = _schema_sql()
            version_table = self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'"
            ).fetchone()
            installed_version = None
            if version_table is not None:
                installed_row = self.conn.execute(
                    "SELECT MAX(version) AS v FROM schema_version"
                ).fetchone()
                installed_version = (
                    None
                    if installed_row is None or installed_row["v"] is None
                    else int(installed_row["v"])
                )
            _migrate_semantic_relation_identity(self.conn, schema)
            if installed_version is not None and installed_version < 4:
                _repair_v3_semantic_relation_authority(self.conn)
            # Columns first: the script also creates indexes over them, and an
            # index on a column the old table lacks fails before anything else
            # in the script has had a chance to run.
            for table, column, decl in _missing_columns(self.conn, schema):
                try:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
                except sqlite3.OperationalError:
                    # Another opener (a worker thread's own connection, another process) added it between the look
                    # and the change: a new home's first `intake` opened the catalog from several workers at once and
                    # failed with "duplicate column name: widths_json" (2026-11-28). Present is what was wanted;
                    # anything else is still an error.
                    if column not in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                        raise
            # Then refuse, before the script runs, if what remains cannot be
            # closed by adding columns. Failing here points at the catalog;
            # failing later points at whichever query happened to touch it first.
            problems = _structural_mismatches(self.conn, schema) if self.strict_schema else []
            if problems:
                raise CatalogSchemaError(
                    f"catalog at {self.path} does not match the shipped schema and "
                    "cannot be migrated by adding columns:\n  "
                    + "\n  ".join(problems)
                    + "\n\nRebuild the affected tables with 'pegasus-data catalog-rebuild "
                    "--table <name>' (copies the columns both schemas share and drops "
                    "the rest), or re-crawl into a fresh catalog."
                )
            self.conn.executescript(schema)
            row = self.conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
            found = None if row is None or row["v"] is None else int(row["v"])
            if found is not None and found > SCHEMA_VERSION:
                # A catalog written by NEWER code. Reading it with older code
                # means reading columns whose meaning may have changed, which is
                # worse than refusing: nothing here can know what it does not
                # know about.
                raise CatalogSchemaError(
                    f"catalog at {self.path} reports schema version {found}, but this "
                    f"build understands {SCHEMA_VERSION}. Upgrade pegasus-data, or "
                    "point at a different catalog."
                )
            if found != SCHEMA_VERSION:
                # ADVANCED after a successful migration. Only inserting when no
                # row existed meant a database upgraded from version 1 went on
                # reporting version 1 forever, so the number could never be
                # trusted to decide anything.
                self.conn.execute(
                    "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, utcnow()),
                )
            self.conn.commit()

    def rebuild_table(self, table: str) -> dict[str, object]:
        """Recreate ``table`` from the shipped schema, carrying over shared columns.

        The remedy for what :meth:`migrate` refuses. It is deliberately a separate,
        explicit call rather than something ``migrate`` does on its own, because it
        is lossy in a way additive migration never is: a column the shipped schema
        no longer declares is not copied, and its data goes with the old table.
        Naming the dropped columns in the return value is the least this can do.
        """
        schema = _schema_sql()
        declared = _declared_columns(schema).get(table)
        if declared is None:
            raise CatalogSchemaError(f"the shipped schema does not declare a table named {table!r}")
        match = next(
            (m for m in _CREATE_TABLE.finditer(schema) if m.group(1) == table),
            None,
        )
        if match is None:  # pragma: no cover - _declared_columns reads the same source
            raise CatalogSchemaError(f"no CREATE TABLE statement found for {table!r}")

        with self._lock:
            existing = [r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")]
            if not existing:
                raise CatalogSchemaError(f"catalog has no table named {table!r} to rebuild")
            shared = [c for c in existing if c in declared]
            dropped = [c for c in existing if c not in declared]
            added = [c for c in declared if c not in existing]
            before = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

            # legacy_alter_table keeps RENAME from rewriting references to this
            # table in other objects — we want the old rows parked, not the
            # schema rewritten around them.
            # Any pending implicit transaction has to close first: PRAGMAs do
            # not take effect inside one, and BEGIN inside one is an error.
            self.conn.commit()
            self.conn.execute("PRAGMA legacy_alter_table = ON")
            self.conn.execute("PRAGMA foreign_keys = OFF")
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                self.conn.execute(f"ALTER TABLE {table} RENAME TO {table}__rebuild_old")
                self.conn.execute(match.group(0).rstrip(";"))
                if shared:
                    cols = ", ".join(shared)
                    self.conn.execute(
                        f"INSERT INTO {table} ({cols}) SELECT {cols} FROM {table}__rebuild_old"
                    )
                self.conn.execute(f"DROP TABLE {table}__rebuild_old")
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
            finally:
                self.conn.execute("PRAGMA legacy_alter_table = OFF")
                self.conn.execute("PRAGMA foreign_keys = ON")

            # Dropping the parked table took its indexes with it; the script
            # recreates them, and anything else the rebuild disturbed.
            self.conn.executescript(schema)
            after = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            self.conn.commit()

        self.log_event(
            "catalog",
            f"rebuilt table {table}",
            detail=f"rows {before}->{after}; dropped={dropped}; added={added}",
        )
        return {
            "table": table,
            "rows_before": before,
            "rows_after": after,
            "columns_kept": shared,
            "columns_dropped": dropped,
            "columns_added": added,
        }

    def close(self) -> None:
        if self._shared_key is not None:
            _release_shared(self)
            return
        self._close_connection()

    def _close_connection(self) -> None:
        with self._lock:
            try:
                self.conn.commit()
            except sqlite3.Error:
                pass
            self.conn.close()

    # ----------------------------------------------------------- shared, cached reads

    @classmethod
    def shared(cls, path: str | Path) -> CatalogStore:
        """The process's one read-only connection to the catalog at ``path``, to be ``close()``d like any other.

        A query opened 4-5 fresh connections, each with a cold page cache, so nothing it had worked out about the catalog
        (a dataset's file axes, its families, its lake partitions) could outlive the call: 0.65 s of every query was
        that. One long-lived connection keeps the page cache warm and gives ``memo`` something to be exact against.
        ``close()`` releases the caller's use; the connection itself stays until the file is replaced, the registry is
        full, or ``close_shared``.
        """
        return _acquire_shared(cls, Path(path))

    def data_version(self) -> int:
        """SQLite's ``PRAGMA data_version``: changes whenever ANOTHER connection (another process included) commits.

        Unchanged by this connection's own writes, so it is only an invalidation token for a read-only store, whose
        every change is another connection's.
        """
        with self._lock:
            return int(self.conn.execute("PRAGMA data_version").fetchone()[0])

    def memo(self, key: Any, compute: Any) -> Any:
        """``compute()``, remembered under ``key`` until the catalog changes (a read-only store only).

        Exact, not heuristic: every value is dropped when ``data_version`` moves, so a crawl, a build or a fetch in any
        process is seen by the next call. A writable store computes every time (its own uncommitted writes are not a
        snapshot). Callers treat the value as read-only.
        """
        if not self.read_only:
            return compute()
        with self._lock:
            version = self.data_version()
            if version != self._memo_version:
                self._memo.clear()
                self._memo_version = version
            if key in self._memo:
                return self._memo[key]
            value = compute()
            if len(self._memo) >= _MEMO_MAX:
                self._memo.pop(next(iter(self._memo)))
            self._memo[key] = value
            return value

    def __enter__(self) -> CatalogStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------- primitives

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """Serialised write transaction, holding the write lock from its start.

        A deferred transaction that reads the catalog and then writes cannot
        wait for the lock: if another process committed after its read, SQLite
        (WAL) refuses the upgrade at once with "database is locked", whatever
        the busy timeout. That was OQ-58: ``persist_entries`` reads
        ``dictionary`` before writing it, and ``bindings`` commits continually
        (reproduced 2026-10-03, failure in 0.02 s). ``BEGIN IMMEDIATE`` waits
        for the lock first.
        """
        with self._lock:
            self._write_depth = getattr(self, "_write_depth", 0) + 1
            if self._write_depth == 1 and not self.read_only and not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                if self._write_depth == 1:
                    self.conn.commit()
            except Exception:
                if self._write_depth == 1:
                    self.conn.rollback()
                raise
            finally:
                self._write_depth -= 1

    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        """One statement; a write outside a ``write()`` block commits itself.

        It used to leave the implicit transaction open, so a long stage writing
        through ``execute`` (the census) held the database lock until some later
        commit and every other process got "database is locked" (2026-09-28).
        """
        with self._lock:
            cursor = self.conn.execute(sql, params)
            if getattr(self, "_write_depth", 0) == 0 and self.conn.in_transaction:
                self.conn.commit()
            return cursor

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> int:
        batch = list(rows)
        if not batch:
            return 0
        with self.write() as conn:
            conn.executemany(sql, batch)
        return len(batch)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = self.query(sql, params)
        if not row:
            return None
        return row[0][0]

    def count(self, table: str, where: str = "", params: Sequence[Any] = ()) -> int:
        clause = f" WHERE {where}" if where else ""
        return int(self.scalar(f"SELECT COUNT(*) FROM {table}{clause}", params) or 0)

    def has_rows(self, table: str, where: str = "", params: Sequence[Any] = ()) -> bool:
        """Whether ``table`` holds any row (matching ``where``): the question `count` answered by counting all of them
        (``dictionary``: 2.7 s on every labelled read, 2026-10-08)."""
        clause = f" WHERE {where}" if where else ""
        return bool(self.scalar(f"SELECT EXISTS (SELECT 1 FROM {table}{clause})", params))

    # ---------------------------------------------------------------- L0 files

    def upsert_files(self, rows: Iterable[dict[str, Any]]) -> int:
        """Insert or refresh file rows. `first_seen` is preserved across crawls."""
        now = utcnow()
        payload = [
            (
                r["path"], r["directory"], r["filename"], r.get("extension"),
                r.get("size"), r.get("modified"), r.get("listing_method"),
                r.get("change_signal"), now, now,
            )
            for r in rows
        ]
        if not payload:
            return 0
        with self.write() as conn:
            conn.executemany(
                """
                INSERT INTO files (path, directory, filename, extension, size, modified,
                                   listing_method, change_signal, first_seen, last_seen)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(path) DO UPDATE SET
                    directory=excluded.directory,
                    filename=excluded.filename,
                    extension=excluded.extension,
                    size=COALESCE(excluded.size, files.size),
                    modified=COALESCE(excluded.modified, files.modified),
                    listing_method=excluded.listing_method,
                    change_signal=excluded.change_signal,
                    last_seen=excluded.last_seen,
                    -- Seeing a file again clears any earlier `gone` mark: it is
                    -- back, or it never left and a listing had failed.
                    gone_at=NULL
                """,
                payload,
            )
        return len(payload)

    def upsert_directories(self, rows: Iterable[dict[str, Any]]) -> int:
        now = utcnow()
        payload = [
            (
                r["path"], r.get("parent"), r.get("listing_method"), r.get("entry_count"),
                r.get("file_count"), r.get("dir_count"), now, r.get("date_convention"),
            )
            for r in rows
        ]
        if not payload:
            return 0
        with self.write() as conn:
            conn.executemany(
                """
                INSERT INTO directories (path, parent, listing_method, entry_count,
                                         file_count, dir_count, last_listed_at, date_convention)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(path) DO UPDATE SET
                    parent=excluded.parent,
                    listing_method=excluded.listing_method,
                    entry_count=excluded.entry_count,
                    file_count=excluded.file_count,
                    dir_count=excluded.dir_count,
                    last_listed_at=excluded.last_listed_at,
                    date_convention=COALESCE(excluded.date_convention, directories.date_convention)
                """,
                payload,
            )
        return len(payload)

    def record_gap(
        self, path: str, *, kind: str = "listing", methods: Sequence[str] = (), error: str = ""
    ) -> None:
        with self.write() as conn:
            conn.execute(
                """
                INSERT INTO coverage_gaps (path, kind, attempts, methods_tried, last_error, last_attempt, resolved)
                VALUES (?,?,1,?,?,?,0)
                ON CONFLICT(path) DO UPDATE SET
                    kind=excluded.kind,
                    attempts=coverage_gaps.attempts+1,
                    methods_tried=excluded.methods_tried,
                    last_error=excluded.last_error,
                    last_attempt=excluded.last_attempt,
                    resolved=0
                """,
                (path, kind, ",".join(methods), error[:2000], utcnow()),
            )

    def resolve_gap(self, path: str) -> None:
        with self.write() as conn:
            conn.execute(
                "UPDATE coverage_gaps SET resolved=1, last_attempt=? WHERE path=?", (utcnow(), path)
            )

    def open_gaps(self, kind: str | None = None) -> list[sqlite3.Row]:
        if kind:
            return self.query("SELECT * FROM coverage_gaps WHERE resolved=0 AND kind=?", (kind,))
        return self.query("SELECT * FROM coverage_gaps WHERE resolved=0")

    # ---------------------------------------------------------------- L2 blobs

    def record_fetch(
        self,
        *,
        source_path: str,
        sha256: str,
        byte_size: int,
        serving_method: str | None = None,
        elapsed_ms: float | None = None,
        remote_size: int | None = None,
        remote_modified: str | None = None,
    ) -> None:
        now = utcnow()
        with self.write() as conn:
            conn.execute(
                """
                INSERT INTO blobs (sha256, byte_size, first_fetched_at, fetch_count)
                VALUES (?,?,?,1)
                ON CONFLICT(sha256) DO UPDATE SET fetch_count = blobs.fetch_count + 1
                """,
                (sha256, byte_size, now),
            )
            conn.execute(
                """
                INSERT INTO fetches (source_path, sha256, byte_size, fetched_at,
                                     serving_method, elapsed_ms,
                                     remote_size, remote_modified)
                VALUES (?,?,?,?,?,?,?,?)
                """,
                (source_path, sha256, byte_size, now, serving_method, elapsed_ms,
                 remote_size, remote_modified),
            )

    def latest_blob_for(self, source_path: str) -> str | None:
        row = self.query(
            "SELECT sha256 FROM fetches WHERE source_path=? ORDER BY fetched_at DESC, id DESC LIMIT 1", (source_path,)
        )
        return row[0]["sha256"] if row else None

    # ------------------------------------------------------------ open questions

    def note_question(
        self,
        key: str,
        *,
        area: str,
        question: str,
        verification_procedure: str = "",
        blocking: str = "",
    ) -> None:
        with self.write() as conn:
            conn.execute(
                """
                INSERT INTO open_questions (key, area, question, verification_procedure, blocking, status, noted_at)
                VALUES (?,?,?,?,?, 'open', ?)
                ON CONFLICT(key) DO UPDATE SET
                    area=excluded.area,
                    question=excluded.question,
                    verification_procedure=excluded.verification_procedure,
                    blocking=excluded.blocking
                """,
                (key, area, question, verification_procedure, blocking, utcnow()),
            )

    def resolve_question(self, key: str, *, resolution: str, evidence: str = "") -> None:
        with self.write() as conn:
            conn.execute(
                """
                UPDATE open_questions
                   SET status='resolved', resolution=?, evidence=?, resolved_at=?
                 WHERE key=?
                """,
                (resolution, evidence, utcnow(), key),
            )

    # ------------------------------------------------------------------ events

    def log_event(
        self,
        stage: str,
        message: str,
        *,
        level: str = "info",
        path: str | None = None,
        detail: Any = None,
        run_id: str | None = None,
    ) -> None:
        payload = detail if isinstance(detail, str) or detail is None else json.dumps(detail, default=str)
        with self.write() as conn:
            conn.execute(
                """
                INSERT INTO events (run_id, stage, level, path, message, detail, noted_at)
                VALUES (?,?,?,?,?,?,?)
                """,
                (run_id, stage, level, path, message[:4000], payload, utcnow()),
            )

    # ------------------------------------------------------------------- misc

    def vacuum(self) -> None:
        with self._lock:
            self.conn.execute("VACUUM")

    def table_counts(self) -> dict[str, int]:
        names = [
            r["name"]
            for r in self.query(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        return {n: self.count(n) for n in sorted(names)}
