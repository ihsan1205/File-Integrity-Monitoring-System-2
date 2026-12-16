import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).with_name("fim_database.db")

if not DB_PATH.exists():
    print("Database not found!")
    raise SystemExit

connection = sqlite3.connect(DB_PATH)
cursor = connection.cursor()

try:
    cursor.execute("""
        SELECT id, file_path, event_type, old_hash,
               new_hash, risk_level, event_time
        FROM security_events
        ORDER BY id DESC
    """)

    rows = cursor.fetchall()

    if not rows:
        print("No security events found.")

    else:
        print("\n===== FIM SECURITY EVENT LOGS =====")

        for row in rows:
            print("\n------------------------------")
            print("Event ID:", row[0])
            print("File:", row[1])
            print("Event Type:", row[2])
            print("Old Hash:", row[3] or "N/A")
            print("New Hash:", row[4] or "N/A")
            print("Risk Level:", row[5] or "N/A")
            print("Time:", row[6])

except sqlite3.Error as error:
    print("Database Error:", error)

finally:
    connection.close()
    