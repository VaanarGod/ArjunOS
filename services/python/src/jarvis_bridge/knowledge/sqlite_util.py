# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""Safe reads of databases that other apps keep open.

Ported from Sentient OS `Sources/SQLiteDB.swift` (`walSafeCopy`): live databases are open by their owning apps in WAL mode, so they are never read in
place. Copy the database plus its -wal and -shm siblings into a fresh 0700 temp folder, open the COPY read-write so SQLite replays the WAL, read, and
delete the folder the moment extraction is done: a plaintext copy of someone's messages must never linger.
"""
from __future__ import annotations
import contextlib, os, shutil, sqlite3, tempfile
from pathlib import Path


class SourceError(Exception):
    """A source cannot be read. `code`: missing | fda | schema | io. The message is written for the user."""
    def __init__(self, code: str, message: str):
        super().__init__(message); self.code = code


FDA_HINT = "macOS blocked access. Give ArjunOS Full Disk Access in System Settings → Privacy & Security → Full Disk Access, then try again."


@contextlib.contextmanager
def wal_safe_copy(db_path: str | Path, *, require_complete_wal: bool = False):
    """Yield a sqlite3 connection (row_factory=Row) on a private COPY of db_path; the copy is deleted on exit."""
    src = Path(db_path)
    if not src.exists(): raise SourceError("missing", f"Database not found at {src}.")
    tmp = tempfile.mkdtemp(prefix="arjunos-db-")
    os.chmod(tmp, 0o700)
    conn = None
    try:
        dst = Path(tmp) / src.name
        try:
            shutil.copy2(src, dst)
        except PermissionError as e:
            raise SourceError("fda", FDA_HINT) from e
        except OSError as e:
            raise SourceError("io", f"The database could not be copied ({type(e).__name__}).") from e
        for sib in ("-wal", "-shm"):
            s = Path(str(src) + sib)
            if s.exists():
                try: shutil.copy2(s, Path(str(dst) + sib))
                except OSError as e:
                    if require_complete_wal: raise SourceError("io", "The database's write-ahead log could not be copied.") from e     # else: may read slightly stale
        try:
            conn = sqlite3.connect(str(dst)); conn.row_factory = sqlite3.Row
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1")
        except sqlite3.DatabaseError as e:
            raise SourceError("io", f"The database could not be opened ({e}).") from e
        yield conn
    finally:
        if conn is not None:
            with contextlib.suppress(Exception): conn.close()
        shutil.rmtree(tmp, ignore_errors=True)


def run_sql(conn: sqlite3.Connection, sql: str, params=()):
    """Execute static SQL; a prepare failure means the source app changed its schema (Sentient's `db.schema_error`)."""
    try:
        return conn.execute(sql, params)
    except sqlite3.OperationalError as e:
        raise SourceError("schema", f"The database layout is not what ArjunOS expects ({e}). The source app may have changed its format.") from e
