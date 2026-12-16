import hashlib
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# ---------- FIM BACKUP & RECOVERY SYSTEM ----------

PROJECT_DIR = Path(__file__).resolve().parent.parent
BACKUP_DIR = PROJECT_DIR / "backup"
DB_PATH = PROJECT_DIR / "fim_database.db"
CHUNK_SIZE = 1024 * 1024
DB_TIMEOUT = 15


@contextmanager
def _get_connection():
    """Open a database connection and always commit/rollback and close it."""
    connection = sqlite3.connect(DB_PATH, timeout=DB_TIMEOUT)
    connection.execute(f"PRAGMA busy_timeout = {DB_TIMEOUT * 1000}")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _is_inside_backup_directory(file_path):
    """Prevent the backup store from backing up its own backup files."""
    try:
        Path(file_path).resolve().relative_to(BACKUP_DIR.resolve())
        return True
    except ValueError:
        return False
    except OSError:
        return False


def initialize_backup_database():
    """Create backup metadata table without changing existing FIM tables."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    with _get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS file_backups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                original_path TEXT NOT NULL,
                backup_path TEXT NOT NULL UNIQUE,
                file_hash TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                event_type TEXT NOT NULL DEFAULT 'SNAPSHOT',
                created_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_file_backups_original_path
            ON file_backups(original_path)
        """)


def calculate_file_hash(file_path):
    """Calculate SHA-256 for any file type using chunked binary reading."""
    digest = hashlib.sha256()
    try:
        with Path(file_path).open("rb") as file:
            for chunk in iter(lambda: file.read(CHUNK_SIZE), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError as error:
        print("[HASH ERROR]", error)
        return None


def create_backup(file_path, event_type="SNAPSHOT"):
    """
    Create a verified, uniquely named backup for any file type.
    Returns the backup Path, or None if the operation fails.
    """
    source = Path(file_path)

    try:
        if not source.exists() or not source.is_file():
            print("[BACKUP ERROR] Source file not found:", source)
            return None

        if _is_inside_backup_directory(source):
            print("[BACKUP SKIPPED] Source is already inside the backup folder.")
            return None

        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        initialize_backup_database()

        # Hash before and after copying to detect a file changing mid-backup.
        source_hash_before = calculate_file_hash(source)
        if source_hash_before is None:
            return None

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        unique_id = uuid.uuid4().hex[:10]
        backup_name = f"{source.name}_{timestamp}_{unique_id}.bak"
        backup_path = BACKUP_DIR / backup_name
        temporary_path = BACKUP_DIR / f".{backup_name}.tmp"

        try:
            shutil.copy2(source, temporary_path)

            backup_hash = calculate_file_hash(temporary_path)
            source_hash_after = calculate_file_hash(source)

            if (
                backup_hash is None
                or source_hash_before != source_hash_after
                or backup_hash != source_hash_after
            ):
                temporary_path.unlink(missing_ok=True)
                print("[BACKUP WARNING] File changed during backup; snapshot skipped:", source)
                return None

            temporary_path.replace(backup_path)

            with _get_connection() as connection:
                connection.execute("""
                    INSERT INTO file_backups
                    (original_path, backup_path, file_hash, file_size, event_type, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    str(source.resolve()),
                    str(backup_path.resolve()),
                    backup_hash,
                    backup_path.stat().st_size,
                    str(event_type).upper(),
                    datetime.now().isoformat(timespec="seconds")
                ))

            print("[BACKUP] Verified and saved:", backup_name)
            return backup_path

        except (OSError, sqlite3.Error) as error:
            temporary_path.unlink(missing_ok=True)
            backup_path.unlink(missing_ok=True)
            print("[BACKUP ERROR]", error)
            return None

    except OSError as error:
        print("[BACKUP ERROR]", error)
        return None


def list_backups():
    """Return backup files, newest first (compatible with the dashboard)."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backups = [path for path in BACKUP_DIR.glob("*.bak") if path.is_file()]
    return sorted(backups, key=lambda item: item.stat().st_mtime, reverse=True)


def get_backup_metadata(backup_path):
    """Return stored metadata for a backup, or None for a legacy backup."""
    backup = Path(backup_path)
    try:
        with _get_connection() as connection:
            row = connection.execute("""
                SELECT original_path, backup_path, file_hash, file_size,
                       event_type, created_at
                FROM file_backups
                WHERE backup_path = ?
            """, (str(backup.resolve()),)).fetchone()

        if row is None:
            return None

        return {
            "original_path": row[0],
            "backup_path": row[1],
            "file_hash": row[2],
            "file_size": row[3],
            "event_type": row[4],
            "created_at": row[5]
        }
    except sqlite3.Error as error:
        print("[BACKUP DATABASE ERROR]", error)
        return None
    except OSError as error:
        print("[BACKUP PATH ERROR]", error)
        return None


def show_backups():
    backups = list_backups()
    print("\\n========== FIM BACKUP FILES ==========")

    if not backups:
        print("No backup files found.")
        return

    for backup in backups:
        metadata = get_backup_metadata(backup)
        if metadata:
            print(
                f"{backup.name} | {metadata['event_type']} | "
                f"{metadata['created_at']}"
            )
        else:
            print(f"{backup.name} | LEGACY BACKUP (metadata unavailable)")

    print("======================================")


def restore_backup(backup_path, destination_folder, overwrite=False):
    """
    Verify backup integrity, then restore it into destination_folder.
    Existing destination files are not overwritten unless overwrite=True.
    """
    backup = Path(backup_path)
    destination = Path(destination_folder)

    if not backup.exists() or not backup.is_file():
        print("[RECOVERY ERROR] Backup file not found.")
        return None

    metadata = get_backup_metadata(backup)

    if metadata:
        actual_hash = calculate_file_hash(backup)
        if actual_hash is None or actual_hash != metadata["file_hash"]:
            print("[RECOVERY ERROR] Backup SHA-256 verification failed.")
            return None
        original_name = Path(metadata["original_path"]).name
    else:
        # Compatibility fallback for older backup filenames.
        original_name = backup.name.rsplit("_", 3)[0]

    try:
        destination.mkdir(parents=True, exist_ok=True)
        restored_file = destination / original_name

        if restored_file.exists() and not overwrite:
            print("[RECOVERY ERROR] Destination already contains this filename.")
            print("[RECOVERY] Choose another destination or confirm overwrite.")
            return None

        # Restore to a temporary file first, then replace destination atomically.
        temporary_restore = destination / f".{original_name}.{uuid.uuid4().hex}.restore"
        try:
            shutil.copy2(backup, temporary_restore)

            if metadata:
                restored_hash = calculate_file_hash(temporary_restore)
                if restored_hash != metadata["file_hash"]:
                    temporary_restore.unlink(missing_ok=True)
                    print("[RECOVERY ERROR] Restored file verification failed.")
                    return None

            # Path.replace uses an atomic replace operation on the same volume.
            # Keep the existing destination intact until the verified temp file
            # is ready to replace it.
            temporary_restore.replace(restored_file)
        except OSError:
            temporary_restore.unlink(missing_ok=True)
            raise

        print("[RECOVERY] File restored:", restored_file)
        return restored_file

    except OSError as error:
        print("[RECOVERY ERROR]", error)
        return None


def backup_existing_files(folder_path):
    """Create an initial recovery snapshot for every readable file in a folder."""
    folder = Path(folder_path)

    if not folder.exists() or not folder.is_dir():
        print("[BACKUP ERROR] Invalid folder.")
        return 0

    total_files = 0
    for file_path in folder.rglob("*"):
        if not file_path.is_file() or _is_inside_backup_directory(file_path):
            continue

        result = create_backup(file_path, event_type="INITIAL")
        if result:
            total_files += 1

    print("[BACKUP] Total files backed up:", total_files)
    return total_files
