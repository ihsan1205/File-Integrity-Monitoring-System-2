"""
Advanced File Integrity Monitor (FIM)
Location: FIM/app/monitor.py

Monitors one or more folders in a SINGLE process to reduce SQLite locking.
All file extensions are supported. Existing database and backup data are preserved.

Run:
    python monitor.py "C:/path/one" "C:/path/two"
"""

import os
import sys
import time
import sqlite3
import hashlib
import threading
from datetime import datetime

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

from recovery import create_backup, initialize_backup_database
from database import initialize_database as initialize_project_database
from database import DB_PATH

try:
    from winotify import Notification
except ImportError:
    Notification = None


DB_TIMEOUT = 30
CHUNK_SIZE = 1024 * 1024
DEDUP_SECONDS = 2.0

_recent_events = {}
_recent_lock = threading.Lock()
_db_write_lock = threading.RLock()

SKIP_DIRECTORY_NAMES = {
    ".git", ".venv", "venv", "__pycache__", "node_modules",
    "$recycle.bin", "system volume information",
}


def normalize_path(file_path):
    return os.path.normcase(os.path.abspath(file_path))


def get_connection():
    connection = sqlite3.connect(str(DB_PATH), timeout=DB_TIMEOUT)
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def initialize_monitor_database():
    initialize_project_database()
    connection = get_connection()
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_security_events_path
            ON security_events(file_path)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_security_events_time
            ON security_events(event_time)
        """)
        connection.commit()
    finally:
        connection.close()


def calculate_file_hash(file_path, attempts=3, retry_delay=0.25):
    for attempt in range(attempts):
        try:
            before = os.stat(file_path)
            digest = hashlib.sha256()
            with open(file_path, "rb") as handle:
                while True:
                    chunk = handle.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    digest.update(chunk)
            after = os.stat(file_path)

            before_sig = (
                before.st_size,
                getattr(before, "st_mtime_ns", int(before.st_mtime * 1_000_000_000)),
            )
            after_sig = (
                after.st_size,
                getattr(after, "st_mtime_ns", int(after.st_mtime * 1_000_000_000)),
            )
            if before_sig == after_sig:
                return digest.hexdigest()
        except OSError:
            return None

        if attempt < attempts - 1:
            time.sleep(retry_delay)
    return None


def iter_all_files(folder_path):
    def onerror(error):
        print(f"[SCAN SKIPPED] {error}")

    for root, dirs, files in os.walk(
        folder_path, topdown=True, onerror=onerror, followlinks=False
    ):
        dirs[:] = [name for name in dirs if name.lower() not in SKIP_DIRECTORY_NAMES]
        for name in files:
            path = os.path.join(root, name)
            try:
                if os.path.isfile(path) and not os.path.islink(path):
                    yield path
            except OSError as error:
                print(f"[FILE SKIPPED] {path} | {error}")


def show_notification(event_type, risk_level, file_path):
    if Notification is None:
        return
    try:
        Notification(
            app_id="FIM Security Monitor",
            title=f"FIM Alert: {risk_level} Risk",
            msg=f"{event_type}: {os.path.basename(file_path)}",
        ).show()
    except Exception as error:
        print(f"[NOTIFICATION ERROR] {error}")


def backup_exists_for_hash(file_path, file_hash):
    if not file_hash:
        return False
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT 1 FROM file_backups
            WHERE LOWER(original_path) = LOWER(?) AND file_hash = ?
            LIMIT 1
            """,
            (normalize_path(file_path), file_hash),
        ).fetchone()
        return row is not None
    except sqlite3.Error as error:
        print(f"[BACKUP LOOKUP ERROR] {error}")
        return False
    finally:
        connection.close()


def save_version_backup(file_path, file_hash, event_type):
    if not file_hash:
        return False
    if backup_exists_for_hash(file_path, file_hash):
        return True
    try:
        return create_backup(file_path, event_type=event_type) is not None
    except Exception as error:
        print(f"[BACKUP ERROR] {file_path} | {error}")
        return False


def create_baseline(folder_path):
    added = backed_up = skipped = 0

    for file_path in iter_all_files(folder_path):
        path = normalize_path(file_path)
        file_hash = calculate_file_hash(path)
        if file_hash is None:
            skipped += 1
            print(f"[BASELINE SKIPPED] Unavailable or changing: {path}")
            continue

        # Keep database transactions short. Backup work happens outside them.
        try:
            with _db_write_lock:
                connection = get_connection()
                try:
                    existing = connection.execute(
                        "SELECT file_hash FROM file_baseline WHERE file_path = ?",
                        (path,),
                    ).fetchone()

                    cursor = connection.execute(
                        """
                        INSERT OR IGNORE INTO file_baseline
                            (file_path, file_hash, created_at)
                        VALUES (?, ?, ?)
                        """,
                        (path, file_hash, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                    )
                    connection.commit()
                    added += max(cursor.rowcount, 0)
                finally:
                    connection.close()

            if existing is not None and existing[0] != file_hash:
                print(
                    "[RECOVERY NOTE] Current file differs from saved baseline; "
                    f"older backup may be needed: {path}"
                )

            if save_version_backup(path, file_hash, "INITIAL"):
                backed_up += 1

        except sqlite3.Error as error:
            skipped += 1
            print(f"[BASELINE DATABASE ERROR] {path} | {error}")

    print(
        f"[BASELINE READY] {folder_path} | New records: {added} "
        f"| Backup versions available/created: {backed_up} | Skipped: {skipped}"
    )


def is_duplicate(file_path, event_type, file_hash):
    key = (normalize_path(file_path), event_type, file_hash)
    now = time.time()
    with _recent_lock:
        expired = [
            item for item, timestamp in _recent_events.items()
            if now - timestamp > DEDUP_SECONDS
        ]
        for item in expired:
            _recent_events.pop(item, None)

        previous = _recent_events.get(key)
        if previous is not None and now - previous <= DEDUP_SECONDS:
            return True
        _recent_events[key] = now
        return False


def save_event(file_path, event_type, old_path=None):
    file_path = normalize_path(file_path)
    event_type = str(event_type).upper()
    new_hash = None if event_type == "DELETED" else calculate_file_hash(file_path)

    if event_type != "DELETED" and new_hash is None:
        print(f"[SKIPPED] Could not obtain a stable hash: {file_path}")
        return
    if is_duplicate(file_path, event_type, new_hash):
        return

    risk = {
        "NEW": "LOW", "CREATED": "LOW", "MODIFIED": "MEDIUM",
        "RENAMED": "MEDIUM", "DELETED": "HIGH",
    }.get(event_type, "MEDIUM")

    old_hash = None
    now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    try:
        with _db_write_lock:
            connection = get_connection()
            try:
                if event_type == "RENAMED" and old_path:
                    old_path = normalize_path(old_path)
                    row = connection.execute(
                        "SELECT file_hash FROM file_baseline WHERE file_path = ?",
                        (old_path,),
                    ).fetchone()
                    if row:
                        old_hash = row[0]
                    connection.execute(
                        "DELETE FROM file_baseline WHERE file_path = ?", (old_path,)
                    )
                else:
                    row = connection.execute(
                        "SELECT file_hash FROM file_baseline WHERE file_path = ?",
                        (file_path,),
                    ).fetchone()
                    if row:
                        old_hash = row[0]

                if event_type in ("NEW", "CREATED", "RENAMED"):
                    connection.execute(
                        """
                        INSERT INTO file_baseline (file_path, file_hash, created_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(file_path) DO UPDATE SET file_hash = excluded.file_hash
                        """,
                        (file_path, new_hash, now_text),
                    )
                elif event_type == "MODIFIED":
                    connection.execute(
                        """
                        INSERT INTO file_baseline (file_path, file_hash, created_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(file_path) DO UPDATE SET file_hash = excluded.file_hash
                        """,
                        (file_path, new_hash, now_text),
                    )
                elif event_type == "DELETED":
                    connection.execute(
                        "DELETE FROM file_baseline WHERE file_path = ?", (file_path,)
                    )

                connection.execute(
                    """
                    INSERT INTO security_events
                        (file_path, event_type, old_hash, new_hash, risk_level, event_time)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (file_path, event_type, old_hash, new_hash, risk, now_text),
                )
                connection.commit()
            finally:
                connection.close()

        print(f"[DATABASE SAVED] {event_type} | {risk} | {file_path}")

    except sqlite3.Error as error:
        print(f"[DATABASE ERROR] {error}")
        return

    # Backup runs only after the main DB transaction has closed.
    if event_type in ("NEW", "CREATED", "MODIFIED", "RENAMED") and new_hash:
        if save_version_backup(file_path, new_hash, event_type):
            print(f"[VERSION BACKUP READY] {file_path}")
        else:
            print(f"[VERSION BACKUP FAILED] {file_path}")
    elif event_type == "DELETED":
        if old_hash and backup_exists_for_hash(file_path, old_hash):
            print(f"[DELETED FILE RECOVERY AVAILABLE] {file_path}")
        else:
            print(f"[RECOVERY WARNING] No backup found for deleted file: {file_path}")

    show_notification(event_type, risk, file_path)


class FIMEventHandler(FileSystemEventHandler):
    def on_created(self, event):
        if not event.is_directory:
            time.sleep(0.25)
            save_event(event.src_path, "NEW")

    def on_modified(self, event):
        if not event.is_directory:
            save_event(event.src_path, "MODIFIED")

    def on_deleted(self, event):
        if not event.is_directory:
            save_event(event.src_path, "DELETED")

    def on_moved(self, event):
        if not event.is_directory:
            time.sleep(0.25)
            save_event(event.dest_path, "RENAMED", old_path=event.src_path)


def main():
    if len(sys.argv) < 2:
        print('Usage: python monitor.py "folder1" "folder2" ...')
        return

    folders = []
    for raw_path in sys.argv[1:]:
        path = os.path.abspath(raw_path.strip('"'))
        if os.path.isdir(path):
            normalized = normalize_path(path)
            if normalized not in folders:
                folders.append(normalized)
        else:
            print(f"[FOLDER SKIPPED] Folder does not exist or is inaccessible: {path}")

    if not folders:
        print("[ERROR] No valid folders were provided.")
        return

    initialize_monitor_database()
    initialize_backup_database()

    for folder in folders:
        create_baseline(folder)

    observers = []
    try:
        for folder in folders:
            observer = Observer()
            observer.schedule(FIMEventHandler(), folder, recursive=True)
            observer.start()
            observers.append(observer)
            print(f"[FIM MONITORING ACTIVE] {folder}")

        print(f"[FIM READY] One monitor process is watching {len(observers)} folder(s).")
        while True:
            time.sleep(1)

    except KeyboardInterrupt:
        print("[STOPPING] FIM monitor...")
    finally:
        for observer in observers:
            observer.stop()
        for observer in observers:
            observer.join()
        print("[FIM MONITORING STOPPED]")


if __name__ == "__main__":
    main()
