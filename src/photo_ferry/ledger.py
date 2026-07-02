"""
The hash-keyed, permanently-retained provenance ledger (SQLite).

The ledger is the one component that knows "what stage is each file in." It is keyed by each photo's content hash, **rows are never deleted** (retained forever as the primary file-provenance record — see `pape-docs/0004`), and it stamps one timestamp column per lifecycle stage. Querying by hash or `DSC####` reconstructs a file's whole journey: card → staging → Brisbane → verified → any synthetic-GPS edit.

It's SQLite — a single file, but indexed and paged — chosen over a flat file because the tool handles thousands of files a month retained for years; you query rows, never load the lot. This module is pure data + transitions; it does no filesystem copy/delete and holds no pump logic. The db path is injected (the `~/Library/Application Support` resolver belongs to a later `guard`/`config` bite).
"""

from __future__ import annotations

import datetime
import enum
import sqlite3
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType


class Stage(enum.StrEnum):
    """A lifecycle stage. Each member maps to the `{value}_at` timestamp column."""

    DISCOVERED = "discovered"
    STAGED = "staged"
    STAGED_VERIFIED = "staged_verified"
    BRISBANE = "brisbane"
    BRISBANE_VERIFIED = "brisbane_verified"
    CARD_DELETED = "card_deleted"
    GPS_WRITTEN = "gps_written"
    FLAGGED = "flagged"

    @property
    def column(self) -> str:
        """The timestamp column this stage stamps, e.g. `Stage.STAGED.column == 'staged_at'`."""
        return f"{self.value}_at"


# The off-main-line stages (`flagged`, `gps_written`) are deliberately not modelled as a linear FSM — the ledger exposes the raw timestamp columns and lets callers interpret them.
_STAGE_COLUMNS: frozenset[str] = frozenset(stage.column for stage in Stage)


@dataclass(frozen=True)
class LedgerEntry:
    """
    One file's row: its identity, capture metadata, and per-stage timestamps.

    `content_hash` is the only true key — the **immutable as-shot** content hash, `dsc` (the `DSC####` filename stem) recurs because the camera rolls its sequence counter mid-shoot. Stage timestamps are tz-aware UTC; `capture_date` is the photo's **local** calendar date. `written_hash` is set only when photo-ferry itself edits the file (a GPS backfill), recording the post-edit bytes so the delivered copy stays traceable without disturbing the as-shot identity.
    """

    content_hash: str
    hash_algo: str
    dsc: str
    capture_date: datetime.date
    byte_size: int
    discovered_at: datetime.datetime
    written_hash: str | None = None
    staged_at: datetime.datetime | None = None
    staged_verified_at: datetime.datetime | None = None
    brisbane_at: datetime.datetime | None = None
    brisbane_verified_at: datetime.datetime | None = None
    card_deleted_at: datetime.datetime | None = None
    gps_written_at: datetime.datetime | None = None
    flagged_at: datetime.datetime | None = None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    content_hash         TEXT PRIMARY KEY,
    hash_algo            TEXT NOT NULL,
    dsc                  TEXT NOT NULL,
    capture_date         TEXT NOT NULL,
    byte_size            INTEGER NOT NULL,
    discovered_at        TEXT NOT NULL,
    written_hash         TEXT,
    staged_at            TEXT,
    staged_verified_at   TEXT,
    brisbane_at          TEXT,
    brisbane_verified_at TEXT,
    card_deleted_at      TEXT,
    gps_written_at       TEXT,
    flagged_at           TEXT
);
CREATE INDEX IF NOT EXISTS idx_files_dsc_date ON files (dsc, capture_date);
"""

# Columns added to `files` after the original schema shipped. `open()` reconciles an existing db to this set with idempotent `ALTER TABLE … ADD COLUMN` (SQLite grows a table's columns but never re-runs a `CREATE TABLE IF NOT EXISTS` against a live table).
_MIGRATIONS: tuple[tuple[str, str], ...] = (("written_hash", "TEXT"),)


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """
    Bring an existing `files` table up to the current column set, idempotently.

    A fresh db already has every column from `_SCHEMA`; a db created before a column was added does not, and `CREATE TABLE IF NOT EXISTS` won't add it. We diff the live columns against `_MIGRATIONS` and `ALTER TABLE … ADD COLUMN` any that are missing, then create the `written_hash` index — done here, after the column is guaranteed present, rather than in `_SCHEMA` (whose `CREATE INDEX` would run against a still-columnless old table).
    """
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(files)")}
    for column, decl in _MIGRATIONS:
        if column not in existing:
            conn.execute(f"ALTER TABLE files ADD COLUMN {column} {decl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_written_hash ON files (written_hash)")


def _row_to_entry(row: sqlite3.Row) -> LedgerEntry:
    """Rebuild a `LedgerEntry` from a row, parsing ISO text back into date/datetime."""
    parse = datetime.datetime.fromisoformat
    return LedgerEntry(
        content_hash=row["content_hash"],
        hash_algo=row["hash_algo"],
        dsc=row["dsc"],
        capture_date=datetime.date.fromisoformat(row["capture_date"]),
        byte_size=row["byte_size"],
        discovered_at=parse(row["discovered_at"]),
        written_hash=row["written_hash"],
        staged_at=parse(row["staged_at"]) if row["staged_at"] else None,
        staged_verified_at=parse(row["staged_verified_at"]) if row["staged_verified_at"] else None,
        brisbane_at=parse(row["brisbane_at"]) if row["brisbane_at"] else None,
        brisbane_verified_at=parse(row["brisbane_verified_at"])
        if row["brisbane_verified_at"]
        else None,
        card_deleted_at=parse(row["card_deleted_at"]) if row["card_deleted_at"] else None,
        gps_written_at=parse(row["gps_written_at"]) if row["gps_written_at"] else None,
        flagged_at=parse(row["flagged_at"]) if row["flagged_at"] else None,
    )


class Ledger:
    """A connection to the SQLite ledger. Use as a context manager or call `close()`."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        """Wrap an open SQLite connection; prefer `Ledger.open` to construct one."""
        self._conn = conn

    @classmethod
    def open(cls, db_path: Path) -> Self:
        """Open (creating if absent) the ledger at `db_path`, ensuring the schema exists."""
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(_SCHEMA)
        _apply_migrations(conn)
        conn.commit()
        return cls(conn)

    def close(self) -> None:
        """Close the underlying connection."""
        self._conn.close()

    def __enter__(self) -> Self:
        """Return self so the ledger can be used as a context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the connection on context exit."""
        self.close()

    def record_discovery(  # noqa: PLR0913 - each column is a distinct, named, keyword-only field
        self,
        *,
        content_hash: str,
        hash_algo: str,
        dsc: str,
        capture_date: datetime.date,
        byte_size: int,
        at: datetime.datetime | None = None,
    ) -> LedgerEntry:
        """
        Insert a freshly-discovered file, or no-op if its hash is already known.

        Idempotent by content hash: re-discovering a file (a resumed or repeated run) keeps the original row and its `discovered_at`. Returns the resulting row either way, so callers always get the canonical entry.
        """
        discovered_at = at or _utcnow()
        self._conn.execute(
            """
            INSERT INTO files (
                content_hash, hash_algo, dsc, capture_date, byte_size, discovered_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(content_hash) DO NOTHING
            """,
            (
                content_hash,
                hash_algo,
                dsc,
                capture_date.isoformat(),
                byte_size,
                discovered_at.isoformat(),
            ),
        )
        self._conn.commit()
        entry = self.get_by_hash(content_hash)
        if entry is None:  # pragma: no cover - the row was just inserted-or-present
            msg = f"row vanished immediately after insert: {content_hash}"
            raise RuntimeError(msg)
        return entry

    def mark_stage(
        self,
        content_hash: str,
        stage: Stage,
        at: datetime.datetime | None = None,
    ) -> None:
        """
        Stamp `stage`'s timestamp for a file, **first-write-wins**.

        If the stage column is already set, this is a no-op — the original (earliest) timestamp is the provenance fact we keep, so idempotent re-runs never clobber it.
        """
        timestamp = at or _utcnow()
        column = stage.column
        # `column` comes from the closed `Stage` enum, never user input — safe to interpolate (column names can't be bound parameters); the `IS NULL` guard enforces first-write-wins.
        self._conn.execute(
            f"UPDATE files SET {column} = ? WHERE content_hash = ? AND {column} IS NULL",  # noqa: S608 - column is from the fixed Stage enum, not user input
            (timestamp.isoformat(), content_hash),
        )
        self._conn.commit()

    def set_written_hash(self, content_hash: str, written_hash: str) -> None:
        """
        Record the post-edit bytes of a file photo-ferry itself edited (a GPS backfill).

        **First-write-wins**, mirroring `mark_stage`: if `written_hash` is already set the call is a no-op, so an idempotent re-run never clobbers the recorded edit. The as-shot `content_hash` primary key is never touched — this only annotates the row with the bytes now on disk, so a later flush can trace the delivered copy back to its as-shot identity.
        """
        self._conn.execute(
            "UPDATE files SET written_hash = ? WHERE content_hash = ? AND written_hash IS NULL",
            (written_hash, content_hash),
        )
        self._conn.commit()

    def resolve_hash(self, current_hash: str) -> str:
        """
        Map a file's *current* bytes hash back to its canonical (as-shot) `content_hash`.

        A GPS-backfilled file's bytes hash to its `written_hash`; this returns the as-shot primary key for such a file so stage-stamping lands on the right row. When no row records `current_hash` as a `written_hash` — the common as-shot case — it returns `current_hash` unchanged, so callers can pass every hash through this uniformly.
        """
        row = self._conn.execute(
            "SELECT content_hash FROM files WHERE written_hash = ?",
            (current_hash,),
        ).fetchone()
        return row["content_hash"] if row is not None else current_hash

    def get_by_hash(self, content_hash: str) -> LedgerEntry | None:
        """Return the file's entry, or `None` if the hash is unknown."""
        row = self._conn.execute(
            "SELECT * FROM files WHERE content_hash = ?",
            (content_hash,),
        ).fetchone()
        return _row_to_entry(row) if row is not None else None

    def find_by_dsc(
        self,
        dsc: str,
        capture_date: datetime.date | None = None,
    ) -> list[LedgerEntry]:
        """
        Return every entry with this `DSC####` stem (a list — the stem is not unique).

        Narrow to a single `capture_date` to disambiguate counter-recycled stems.
        """
        if capture_date is None:
            rows = self._conn.execute(
                "SELECT * FROM files WHERE dsc = ? ORDER BY capture_date, content_hash",
                (dsc,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM files WHERE dsc = ? AND capture_date = ? ORDER BY content_hash",
                (dsc, capture_date.isoformat()),
            ).fetchall()
        return [_row_to_entry(row) for row in rows]

    def hashes_on_brisbane(self, capture_date: datetime.date) -> set[str]:
        """
        Return the hashes for a capture date already verified-present on Brisbane.

        The flush pump uses this to merge-by-hash, so a date that partly landed on Brisbane before staging took the rest isn't recopied. The projection is the file's *current* bytes hash — `COALESCE(written_hash, content_hash)` — so a GPS-backfilled file (whose on-disk bytes hash to `written_hash`) still matches a staged copy flush is comparing.
        """
        rows = self._conn.execute(
            """
            SELECT COALESCE(written_hash, content_hash) AS current_hash FROM files
            WHERE capture_date = ? AND brisbane_verified_at IS NOT NULL
            """,
            (capture_date.isoformat(),),
        ).fetchall()
        return {row["current_hash"] for row in rows}


# Sanity guard: every dataclass field ending in `_at` must be a real stage column and vice-versa — keeps schema, enum, and dataclass from silently drifting apart.
# A real raise (not `assert`, which `-O` strips) so the invariant holds even under optimization.
_ENTRY_STAGE_FIELDS = frozenset(f.name for f in fields(LedgerEntry) if f.name.endswith("_at"))
if _ENTRY_STAGE_FIELDS != _STAGE_COLUMNS:  # pragma: no cover - structural invariant, always holds
    _msg = f"LedgerEntry stage fields {_ENTRY_STAGE_FIELDS} out of sync with Stage enum {_STAGE_COLUMNS}"
    raise RuntimeError(_msg)
