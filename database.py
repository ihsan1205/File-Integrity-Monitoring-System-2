"""
FIM Database Manager
Place this file at: FIM/app/database.py

Uses the existing project database at: FIM/fim_database.db
Preserves existing file_baseline, security_events, and backup records.
"""

# Module for Working with the SQLite database 
import sqlite3

# Used to make database writes thread-safe
import threading

# Handles file path easily
from pathlib import Path

# Lets us build helper functions for with-statements
from contextlib import contextmanager

# Folder where this file (database.py) is Located
APP_DIR = Path(__file__).resolve().parent

# Main Project Folder (Parent of the app folder)
PROJECT_DIR = APP_DIR.parent

# Full path of the fim_database.db file
DB_PATH = PROJECT_DIR / "fim_database.db"

# Wait up to 30 seconds if the database is busy
DB_TIMEOUT = 30

# Lock so only one thread writes to the database at a time
_write_lock = threading.RLock()

RISK_RULES = {
    "CREATED": "LOW",
    "NEW": "LOW",
    "MODIFIED": "MEDIUM",
    "RENAMED": "MEDIUM",
    "DELETED": "HIGH",
}


def determine_risk(event_type):
    return RISK_RULES.get(str(event_type).upper(), "MEDIUM")


@contextmanager
def get_connection():
    """Open a short-lived connection; callers should keep transactions brief."""
    connection = sqlite3.connect(str(DB_PATH), timeout=DB_TIMEOUT)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database():
    """
    Create missing tables/indexes only. Existing tables and records are untouched.
    Call once when the dashboard/monitor starts, not before every query/write.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
 # write look functionlity hai
    with _write_lock:
        with get_connection() as connection:
            # WAL lets dashboard readers coexist more smoothly with monitor writes.
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")

            connection.execute("""
                CREATE TABLE IF NOT EXISTS file_baseline (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL UNIQUE,
                    file_hash TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS security_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    old_hash TEXT,
                    new_hash TEXT,
                    risk_level TEXT NOT NULL DEFAULT 'MEDIUM',
                    event_time TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_baseline_file_path
                ON file_baseline(file_path)
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_security_file_path
                ON security_events(file_path)
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_security_event_time
                ON security_events(event_time)
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_security_risk
                ON security_events(risk_level)
            """)

    return str(DB_PATH)


def save_event(file_path, event_type, new_hash=None, old_hash=None):
    try:
        risk_level = determine_risk(event_type)
        with _write_lock:
            with get_connection() as connection:
                connection.execute("""
                    INSERT INTO security_events
                        (file_path, event_type, old_hash, new_hash, risk_level)
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    str(file_path), str(event_type).upper(),
                    old_hash, new_hash, risk_level
                ))
        print("[DATABASE] Event saved successfully!")
        print("[RISK LEVEL]", risk_level)
        return True
    except sqlite3.Error as error:
        print("[DATABASE ERROR]", error)
        return False


def save_baseline(file_path, file_hash):
    try:
        with _write_lock:
            with get_connection() as connection:
                connection.execute("""
                    INSERT INTO file_baseline (file_path, file_hash)
                    VALUES (?, ?)
                    ON CONFLICT(file_path) DO UPDATE SET
                        file_hash = excluded.file_hash
                """, (str(file_path), str(file_hash)))
        return True
    except sqlite3.Error as error:
        print("[DATABASE ERROR]", error)
        return False


def get_baseline(file_path):
    with get_connection() as connection:
        row = connection.execute("""
            SELECT id, file_path, file_hash, created_at
            FROM file_baseline WHERE file_path = ? LIMIT 1
        """, (str(file_path),)).fetchone()
    return dict(row) if row else None


def get_all_baselines(limit=10000, offset=0):
    limit = max(1, min(int(limit), 100000))
    offset = max(0, int(offset))
    with get_connection() as connection:
        rows = connection.execute("""
            SELECT id, file_path, file_hash, created_at
            FROM file_baseline ORDER BY id LIMIT ? OFFSET ?
        """, (limit, offset)).fetchall()
    return [dict(row) for row in rows]


def search_events(file_path=None, event_type=None, risk_level=None,
                  limit=500, offset=0):
    clauses = []
    values = []

    if file_path:
        clauses.append("file_path LIKE ?")
        values.append(f"%{file_path}%")
    if event_type:
        clauses.append("UPPER(event_type) = ?")
        values.append(str(event_type).upper())
    if risk_level:
        clauses.append("UPPER(risk_level) = ?")
        values.append(str(risk_level).upper())

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    limit = max(1, min(int(limit), 100000))
    offset = max(0, int(offset))

    with get_connection() as connection:
        rows = connection.execute(f"""
            SELECT id, file_path, event_type, old_hash, new_hash,
                   risk_level, event_time
            FROM security_events
            {where_sql}
            ORDER BY id DESC LIMIT ? OFFSET ?
        """, (*values, limit, offset)).fetchall()
    return [dict(row) for row in rows]


def get_database_statistics():
    with get_connection() as connection:
        file_count = connection.execute(
            "SELECT COUNT(*) FROM file_baseline"
        ).fetchone()[0]
        event_count = connection.execute(
            "SELECT COUNT(*) FROM security_events"
        ).fetchone()[0]
        high_count = connection.execute(
            "SELECT COUNT(*) FROM security_events WHERE UPPER(risk_level)='HIGH'"
        ).fetchone()[0]
        medium_count = connection.execute(
            "SELECT COUNT(*) FROM security_events WHERE UPPER(risk_level)='MEDIUM'"
        ).fetchone()[0]
        low_count = connection.execute(
            "SELECT COUNT(*) FROM security_events WHERE UPPER(risk_level)='LOW'"
        ).fetchone()[0]

    return {
        "total_files": file_count,
        "total_events": event_count,
        "high_risk": high_count,
        "medium_risk": medium_count,
        "low_risk": low_count,
        "database_path": str(DB_PATH),
    }


if __name__ == "__main__":
    print("Initializing FIM database...")
    print("Database:", initialize_database())
    print("Statistics:", get_database_statistics())
