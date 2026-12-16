import subprocess
import sqlite3
import csv
import sys
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from login import (
    verify_login,
    change_password,
    password_is_enabled,
    set_password_protection
)
from recovery import list_backups, restore_backup, get_backup_metadata
from database import DB_PATH, initialize_database


# ---------- COLORS AND PATHS ----------
BG = "#0b1220"
SIDEBAR = "#111c30"
CARD = "#17243a"
BLUE = "#2878f0"
WHITE = "#f1f5f9"
MUTED = "#94a3b8"
GREEN = "#22c55e"
RED = "#ef4444"

# DB_PATH is shared with database.py so every module uses the same database.
selected_folder = ""
monitor_process = None
FOLDERS_FILE = Path(__file__).with_name("monitored_folders.json")
managed_folders = []
monitor_processes = {}

# Ensure the shared FIM database and required tables exist before reading them.
try:
    initialize_database()
except Exception as database_error:
    print("[DATABASE INITIALIZATION ERROR]", database_error)
# ---------- MANAGED FOLDERS ----------
def normalize_folder(folder):
    return os.path.normcase(os.path.abspath(os.path.expanduser(folder)))


def load_managed_folders():
    global managed_folders
    managed_folders = []


def save_managed_folders():
    with open(FOLDERS_FILE, "w", encoding="utf-8") as file:
        json.dump(managed_folders, file, indent=4)

def add_managed_folder(folder):
    try:
        if not folder:
            return False

        folder_path = Path(folder).expanduser().resolve(strict=True)

        if not folder_path.is_dir():
            return False

        normalized = normalize_folder(str(folder_path))

        if any(normalize_folder(item) == normalized
               for item in managed_folders):
            return False

        managed_folders.append(str(folder_path))

        try:
            save_managed_folders()
        except Exception:
            managed_folders.remove(str(folder_path))
            return False

        return True

    except (OSError, ValueError, TypeError):
        return False


# ---------- GET EFFECTIVE MONITOR FOLDERS ----------
def get_effective_monitor_folders():
    """
    Validate folders and avoid duplicate nested monitoring.
    """
    available = []

    for folder in managed_folders:
        try:
            folder_path = Path(folder).expanduser().resolve(strict=True)

            if folder_path.is_dir():
                available.append(str(folder_path))

        except (OSError, ValueError, TypeError):
            continue

    available.sort(
        key=lambda item: (
            len(Path(item).parts),
            item.lower()
        )
    )

    effective = []

    for folder in available:
        current = Path(folder)

        is_nested = any(
            current == Path(parent)
            or Path(parent) in current.parents
            for parent in effective
        )

        if not is_nested:
            effective.append(folder)

    return effective



# ---------- STOP MONITOR PROCESS ----------
def stop_monitor_process(process_key):
    """Stop one monitor process safely and clean its entry."""

    process = monitor_processes.get(process_key)

    if process is None:
        return True

    try:
        if process.poll() is None:
            process.terminate()

            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

        if process.poll() is not None:
            monitor_processes.pop(process_key, None)
            return True

        return False

    except Exception as error:
        print("[MONITOR STOP ERROR]", error)
        return False


def get_common_user_folders():
    """Find common Windows user folders, including OneDrive redirects."""
    home = Path.home()
    candidates = [
        home / "Desktop",
        home / "Downloads",
        home / "Documents",
        home / "Pictures",
        home / "Videos",
        home / "Music",
    ]
    # Windows may redirect known folders into OneDrive.
    candidates.extend([
        home / "OneDrive" / "Desktop",
        home / "OneDrive" / "Downloads",
        home / "OneDrive" / "Documents",
        home / "OneDrive" / "Pictures",
        home / "OneDrive" / "Videos",
        home / "OneDrive" / "Music",
    ])
    found = []
    seen = set()
    for candidate in candidates:
        if candidate.is_dir() and normalize_folder(candidate) not in seen:
            found.append(str(candidate))
            seen.add(normalize_folder(candidate))
    return found


load_managed_folders()


# ---------- MANAGE FOLDERS ----------
def manage_folders():
    folder_window = tk.Toplevel(root)
    folder_window.title("FIM - Manage Folders")
    folder_window.geometry("760x520")
    folder_window.configure(bg=BG)

    tk.Label(
        folder_window,
        text="MANAGE MONITORED FOLDERS",
        font=("Segoe UI", 18, "bold"),
        fg=WHITE,
        bg=BG
    ).pack(pady=(15, 5))

    tk.Label(
        folder_window,
        text="Add multiple folders. FIM monitors files inside each selected folder.",
        font=("Segoe UI", 9),
        fg=MUTED,
        bg=BG
    ).pack(pady=(0, 10))

    folder_list = tk.Listbox(
        folder_window,
        font=("Segoe UI", 10),
        bg=CARD,
        fg=WHITE,
        selectbackground=BLUE,
        width=90,
        height=14
    )
    folder_list.pack(padx=20, pady=10, fill="both", expand=True)

    def refresh_folder_list():
        folder_list.delete(0, tk.END)

        for folder in managed_folders:
            state = " [AVAILABLE]" if Path(folder).is_dir() else " [MISSING]"
            folder_list.insert(tk.END, folder + state)

        folder_count_label.config(text=str(
            sum(1 for item in managed_folders if Path(item).is_dir())
        ))

    def add_folder():
        folder = filedialog.askdirectory(
            title="Select Folder to Monitor",
            parent=folder_window
        )

        if folder:
            if add_managed_folder(folder):
                refresh_folder_list()
                messagebox.showinfo(
                    "Success",
                    "Folder added successfully.",
                    parent=folder_window
                )
            else:
                messagebox.showinfo(
                    "Folder Not Added",
                    "Folder is already added or unavailable.",
                    parent=folder_window
                )

    def add_common_folders():
        common = get_common_user_folders()
        added = 0

        for folder in common:
            if add_managed_folder(folder):
                added += 1

        refresh_folder_list()

        messagebox.showinfo(
            "Common Folders",
            f"Added {added} folder(s). Existing folders were skipped.",
            parent=folder_window
        )

    def remove_folder():
        selection = folder_list.curselection()

        if not selection:
            messagebox.showwarning(
                "Select Folder",
                "Please select a folder first.",
                parent=folder_window
            )
            return

        index = selection[0]
        removed_folder = managed_folders[index]

        try:
            stopped = stop_monitor_process(
                normalize_folder(removed_folder)
            )

            if not stopped:
                messagebox.showerror(
                    "Monitoring Error",
                    "Could not stop monitoring this folder.",
                    parent=folder_window
                )
                return

            managed_folders.pop(index)
            save_managed_folders()
            refresh_folder_list()

        except Exception as e:
            if removed_folder not in managed_folders:
                managed_folders.insert(index, removed_folder)

            messagebox.showerror(
                "Error",
                f"Could not remove folder:\n{e}",
                parent=folder_window
            )

    # BUTTON FRAME
    button_frame = tk.Frame(folder_window, bg=BG)
    button_frame.pack(pady=12)

    tk.Button(
        button_frame,
        text="ADD COMMON FOLDERS",
        command=add_common_folders,
        bg=BLUE,
        fg=WHITE,
        padx=16,
        pady=10,
        relief="flat",
        cursor="hand2"
    ).pack(side="left", padx=7)

    tk.Button(
        button_frame,
        text="ADD FOLDER",
        command=add_folder,
        bg=GREEN,
        fg=WHITE,
        padx=16,
        pady=10,
        relief="flat",
        cursor="hand2"
    ).pack(side="left", padx=7)

    tk.Button(
        button_frame,
        text="REMOVE SELECTED",
        command=remove_folder,
        bg=RED,
        fg=WHITE,
        padx=16,
        pady=10,
        relief="flat",
        cursor="hand2"
    ).pack(side="left", padx=7)

    tk.Button(
        button_frame,
        text="CLOSE",
        command=folder_window.destroy,
        bg=CARD,
        fg=WHITE,
        padx=16,
        pady=10,
        relief="flat",
        cursor="hand2"
    ).pack(side="left", padx=7)

    refresh_folder_list()


# ---------- FILE RECOVERY ----------
def show_file_recovery():
    recovery_window = tk.Toplevel(root)
    recovery_window.title("FIM - File Recovery")
    recovery_window.geometry("900x560")
    recovery_window.configure(bg=BG)

    tk.Label(
        recovery_window,
        text="FILE RECOVERY",
        font=("Segoe UI", 18, "bold"),
        bg=BG,
        fg=WHITE
    ).pack(pady=(15, 5))

    tk.Label(
        recovery_window,
        text="Select a saved file version. Backup integrity is checked before restoration.",
        font=("Segoe UI", 9),
        bg=BG,
        fg=MUTED
    ).pack(pady=(0, 10))

    backup_list = tk.Listbox(
        recovery_window,
        font=("Consolas", 10),
        bg=CARD,
        fg=WHITE,
        selectbackground=BLUE,
        width=110,
        height=18
    )
    backup_list.pack(padx=20, pady=10, fill="both", expand=True)

    # Keep the actual backup paths separate from their display text.
    backups = []

    def refresh_backups():
        nonlocal backups
        backup_list.delete(0, tk.END)

        try:
            backups = list_backups()
        except Exception as error:
            backups = []
            messagebox.showerror(
                "Recovery Error",
                str(error),
                parent=recovery_window
            )
            return

        if not backups:
            backup_list.insert(tk.END, "No backup files found.")
            return

        for backup in backups:
            try:
                metadata = get_backup_metadata(backup)
            except Exception:
                metadata = None

            if metadata:
                original_name = Path(metadata["original_path"]).name
                event_type = metadata["event_type"]
                created_at = metadata["created_at"]
                display = f"{original_name} | {event_type} | {created_at}"
            else:
                display = f"{backup.name} | LEGACY BACKUP (metadata unavailable)"

            backup_list.insert(tk.END, display)

    def restore_selected():
        selection = backup_list.curselection()

        if not selection or not backups:
            messagebox.showwarning(
                "Select Backup",
                "Please select an available backup file.",
                parent=recovery_window
            )
            return

        selected_backup = backups[selection[0]]

        try:
            metadata = get_backup_metadata(selected_backup)
        except Exception as error:
            messagebox.showerror(
                "Recovery Error",
                str(error),
                parent=recovery_window
            )
            return

        if metadata:
            original_name = Path(metadata["original_path"]).name
        else:
            # Legacy backup compatibility; new backups use database metadata.
            original_name = selected_backup.name.rsplit("_", 3)[0]

        destination = filedialog.askdirectory(
            title="Select Restore Destination",
            parent=recovery_window
        )
        if not destination:
            return

        destination_file = Path(destination) / original_name
        overwrite = False

        if destination_file.exists():
            overwrite = messagebox.askyesno(
                "Confirm Overwrite",
                f"The destination already contains '{original_name}'.\n\n"
                "Do you want to replace it with the selected backup?",
                parent=recovery_window
            )
            if not overwrite:
                return

        try:
            result = restore_backup(
                selected_backup,
                destination,
                overwrite=overwrite
            )

            if result:
                messagebox.showinfo(
                    "Recovery Successful",
                    f"File restored and verified successfully:\n{result}",
                    parent=recovery_window
                )
            else:
                messagebox.showerror(
                    "Recovery Failed",
                    "The backup could not be restored. Check its integrity "
                    "and the destination folder.",
                    parent=recovery_window
                )
        except Exception as error:
            messagebox.showerror(
                "Recovery Error",
                str(error),
                parent=recovery_window
            )

    button_frame = tk.Frame(recovery_window, bg=BG)
    button_frame.pack(pady=12)

    tk.Button(
        button_frame,
        text="REFRESH BACKUPS",
        command=refresh_backups,
        bg=BLUE,
        fg=WHITE,
        font=("Segoe UI", 10, "bold"),
        padx=15,
        pady=10,
        relief="flat",
        cursor="hand2"
    ).pack(side="left", padx=8)

    tk.Button(
        button_frame,
        text="RESTORE SELECTED FILE",
        command=restore_selected,
        bg=GREEN,
        fg=WHITE,
        font=("Segoe UI", 10, "bold"),
        padx=15,
        pady=10,
        relief="flat",
        cursor="hand2"
    ).pack(side="left", padx=8)

    refresh_backups()


# ---------- APPLICATION WINDOW ----------
root = tk.Tk()
root.title("FIM | File Integrity Monitoring System")
root.geometry("1100x700")
root.minsize(900, 600)
root.configure(bg=BG)


# ---------- SIDEBAR ----------
sidebar = tk.Frame(root, bg=SIDEBAR, width=230)
sidebar.pack(side="left", fill="y")
sidebar.pack_propagate(False)

tk.Label(
    sidebar,
    text="🛡  FIM SECURITY",
    font=("Segoe UI", 18, "bold"),
    fg=WHITE,
    bg=SIDEBAR
).pack(pady=(30, 8), padx=15, anchor="w")

tk.Label(
    sidebar,
    text="FILE INTEGRITY MONITOR",
    font=("Segoe UI", 8, "bold"),
    fg=MUTED,
    bg=SIDEBAR
).pack(padx=18, anchor="w")

tk.Label(
    sidebar,
    text="MAIN MENU",
    font=("Segoe UI", 9, "bold"),
    fg=MUTED,
    bg=SIDEBAR
).pack(padx=18, pady=(40, 12), anchor="w")


def menu_item(name, command=None):
    tk.Button(
        sidebar,
        text="   " + name,
        font=("Segoe UI", 11),
        fg=WHITE,
        bg=SIDEBAR,
        activebackground=CARD,
        activeforeground=WHITE,
        relief="flat",
        anchor="w",
        padx=12,
        pady=12,
        cursor="hand2",
        command=command
    ).pack(fill="x", padx=10, pady=2)


menu_item("Dashboard")
menu_item("File Monitoring")
menu_item("Security Alerts", lambda: show_security_alerts())
menu_item("Manage Folders", manage_folders)
menu_item("Event Logs", lambda: show_event_logs())
menu_item("File Recovery", show_file_recovery)
menu_item("Settings", lambda: show_settings())
tk.Label(
    sidebar,
    text="FIM PROJECT 2026",
    font=("Segoe UI", 9),
    fg=MUTED,
    bg=SIDEBAR
).pack(side="bottom", pady=20)


# ---------- MAIN AREA ----------
main = tk.Frame(root, bg=BG)
main.pack(side="left", fill="both", expand=True, padx=28, pady=22)

header = tk.Frame(main, bg=BG)
header.pack(fill="x")

tk.Label(
    header,
    text="Security Dashboard",
    font=("Segoe UI", 24, "bold"),
    fg=WHITE,
    bg=BG
).pack(side="left")

tk.Label(
    header,
    text="FILE INTEGRITY MONITORING SYSTEM",
    font=("Segoe UI", 9),
    fg=MUTED,
    bg=BG
).pack(side="right", pady=12)

tk.Label(
    main,
    text="Monitor important files and detect unauthorized changes.",
    font=("Segoe UI", 10),
    fg=MUTED,
    bg=BG
).pack(anchor="w", pady=(5, 22))


# ---------- STATISTICS CARDS ----------
cards = tk.Frame(main, bg=BG)
cards.pack(fill="x", pady=5)

for column in range(4):
    cards.grid_columnconfigure(column, weight=1)

def create_card(title, value, color, row, column):
    card = tk.Frame(cards, bg=CARD, padx=16, pady=13)
    card.grid(row=row, column=column, sticky="nsew", padx=5, pady=5)

    tk.Label(
        card,
        text=title,
        font=("Segoe UI", 9, "bold"),
        fg=MUTED,
        bg=CARD
    ).pack(anchor="w")

    value_label = tk.Label(
        card,
        text=value,
        font=("Segoe UI", 23, "bold"),
        fg=color,
        bg=CARD
    )
    value_label.pack(anchor="w", pady=(7, 0))
    return value_label


folder_count_label = create_card("MONITORED FOLDERS", "0", BLUE, 0, 0)
monitored_file_label = create_card("MONITORED FILES", "0", GREEN, 0, 1)
change_count_label = create_card("TOTAL SECURITY EVENTS", "0", WHITE, 0, 2)
high_count_label = create_card("HIGH RISK", "0", RED, 1, 0)
medium_count_label = create_card("MEDIUM RISK", "0", BLUE, 1, 1)
low_count_label = create_card("LOW RISK", "0", GREEN, 1, 2)
active_monitor_label = create_card("ACTIVE MONITORS", "0", GREEN, 1, 3)


# ---------- MONITORING PANEL ----------
panel = tk.Frame(main, bg=CARD, padx=18, pady=8)
panel.pack(fill="x", pady=22)

tk.Label(
    panel,
    text="File Monitoring Control",
    font=("Segoe UI", 15, "bold"),
    fg=WHITE,
    bg=CARD
).pack(anchor="w")

status_label = tk.Label(
    panel,
    text="●  NOT MONITORING",
    font=("Segoe UI", 11, "bold"),
    fg=RED,
    bg=CARD
)
status_label.pack(anchor="w", pady=5)

folder_label = tk.Label(
    panel,
    text="Monitored Folders: None",
    font=("Segoe UI", 9),
    fg=MUTED,
    bg=CARD,
    wraplength=700
)
folder_label.pack(anchor="w", pady=2)

# ---------- RECENT ACTIVITY TABLE ----------
activity = tk.Frame(main, bg=CARD, padx=18, pady=16)
activity.pack(fill="both", expand=True)

tk.Label(
    activity,
    text="Recent Security Activity",
    font=("Segoe UI", 14, "bold"),
    fg=WHITE,
    bg=CARD
).pack(anchor="w", pady=(0, 12))

style = ttk.Style()
style.theme_use("clam")
style.configure(
    "Treeview",
    background="#101b2e",
    foreground=WHITE,
    fieldbackground="#101b2e",
    rowheight=35,
    font=("Segoe UI", 10)
)
style.configure(
    "Treeview.Heading",
    background="#223653",
    foreground=WHITE,
    font=("Segoe UI", 10, "bold")
)

table = ttk.Treeview(
    activity,
    columns=("file", "event", "status", "time"),
    show="headings"
)
table.heading("file", text="FILE NAME")
table.heading("event", text="ACTIVITY")
table.heading("status", text="RISK LEVEL")
table.heading("time", text="EVENT TIME")
table.column("file", width=250)
table.column("event", width=150)
table.column("status", width=110)
table.column("time", width=190)
table.pack(fill="both", expand=True)


# ---------- SECURITY ALERTS WINDOW ----------
def show_security_alerts():
    alert_window = tk.Toplevel(root)
    alert_window.title("FIM - Security Alerts")
    alert_window.geometry("750x450")
    alert_window.configure(bg=BG)

    tk.Label(
        alert_window,
        text="HIGH RISK SECURITY ALERTS",
        font=("Segoe UI", 18, "bold"),
        fg=RED,
        bg=BG
    ).pack(pady=15)

    alert_table = ttk.Treeview(
        alert_window,
        columns=("file", "event", "time"),
        show="headings"
    )
    alert_table.heading("file", text="FILE NAME")
    alert_table.heading("event", text="EVENT")
    alert_table.heading("time", text="EVENT TIME")
    alert_table.column("file", width=250)
    alert_table.column("event", width=150)
    alert_table.column("time", width=250)
    alert_table.pack(fill="both", expand=True, padx=15, pady=15)

    try:
        with sqlite3.connect(DB_PATH) as connection:
            cursor = connection.cursor()
            cursor.execute("""
                SELECT file_path, event_type, event_time
                FROM security_events
                WHERE risk_level = 'HIGH'
                ORDER BY id DESC
            """)
            records = cursor.fetchall()

        for file_path, event_type, event_time in records:
            alert_table.insert(
                "",
                "end",
                values=(Path(file_path).name, event_type, event_time)
            )
    except sqlite3.Error as error:
        messagebox.showerror("Database Error", str(error), parent=alert_window)



# ---------- EVENT LOGS WINDOW ----------
def show_event_logs():
    log_window = tk.Toplevel(root)
    log_window.title("FIM - Event Logs")
    log_window.geometry("1000x560")
    log_window.configure(bg=BG)

    tk.Label(
        log_window,
        text="SECURITY EVENT LOGS",
        font=("Segoe UI", 18, "bold"),
        fg=BLUE,
        bg=BG
    ).pack(pady=(15, 8))

    controls = tk.Frame(log_window, bg=BG)
    controls.pack(fill="x", padx=15, pady=8)

    tk.Label(
        controls, text="Search file:",
        bg=BG, fg=WHITE
    ).pack(side="left", padx=(0, 6))

    search_var = tk.StringVar()

    search_entry = tk.Entry(
        controls,
        textvariable=search_var,
        width=28,
        bg=CARD,
        fg=WHITE,
        insertbackground=WHITE,
        relief="flat"
    )
    search_entry.pack(side="left", padx=(0, 12), ipady=6)

    tk.Label(
        controls, text="Risk:",
        bg=BG, fg=WHITE
    ).pack(side="left", padx=(0, 6))

    risk_var = tk.StringVar(value="ALL")

    risk_filter = ttk.Combobox(
        controls,
        textvariable=risk_var,
        values=("ALL", "HIGH", "MEDIUM", "LOW"),
        state="readonly",
        width=12
    )
    risk_filter.pack(side="left", padx=(0, 12))

    log_table = ttk.Treeview(
        log_window,
        columns=("file", "event", "risk", "time"),
        show="headings"
    )

    for column, heading in [
        ("file", "FILE NAME"),
        ("event", "EVENT TYPE"),
        ("risk", "RISK LEVEL"),
        ("time", "EVENT TIME")
    ]:
        log_table.heading(column, text=heading)

    log_table.column("file", width=300)
    log_table.column("event", width=160)
    log_table.column("risk", width=120)
    log_table.column("time", width=300)

    log_table.pack(
        fill="both",
        expand=True,
        padx=15,
        pady=10
    )

    all_records = []

    def refresh_records():
        log_table.delete(*log_table.get_children())

        search_text = search_var.get().strip().lower()
        selected_risk = risk_var.get().upper()

        for file_path, event_type, risk_level, event_time in all_records:
            file_path = str(file_path or "")
            file_name = Path(file_path).name

            if (
                search_text
                and search_text not in file_name.lower()
                and search_text not in file_path.lower()
            ):
                continue

            if (
                selected_risk != "ALL"
                and str(risk_level).upper() != selected_risk
            ):
                continue

            log_table.insert(
                "",
                "end",
                values=(
                    file_name,
                    event_type,
                    risk_level,
                    event_time
                )
            )

    def load_records():
        nonlocal all_records

        try:
            with sqlite3.connect(DB_PATH, timeout=10) as connection:
                cursor = connection.cursor()

                cursor.execute("""
                    SELECT file_path, event_type, risk_level, event_time
                    FROM security_events
                    ORDER BY id DESC
                """)

                all_records = cursor.fetchall()

            refresh_records()

        except sqlite3.Error as error:
            messagebox.showerror(
                "Database Error",
                str(error),
                parent=log_window
            )

    def export_csv():
        search_text = search_var.get().strip().lower()
        selected_risk = risk_var.get().upper()

        filtered = []

        for file_path, event_type, risk_level, event_time in all_records:
            file_path = str(file_path or "")
            file_name = Path(file_path).name

            if (
                search_text
                and search_text not in file_name.lower()
                and search_text not in file_path.lower()
            ):
                continue

            if (
                selected_risk != "ALL"
                and str(risk_level).upper() != selected_risk
            ):
                continue

            filtered.append((
                file_path,
                event_type,
                risk_level,
                event_time
            ))

        if not filtered:
            messagebox.showinfo(
                "Export Events",
                "No matching events to export.",
                parent=log_window
            )
            return

        destination = filedialog.asksaveasfilename(
            parent=log_window,
            title="Export Security Events",
            defaultextension=".csv",
            filetypes=(("CSV files", "*.csv"),),
            initialfile="fim_security_events.csv"
        )

        if not destination:
            return

        try:
            with open(
                destination,
                "w",
                newline="",
                encoding="utf-8-sig"
            ) as csv_file:

                writer = csv.writer(csv_file)

                writer.writerow((
                    "File Path",
                    "Event Type",
                    "Risk Level",
                    "Event Time"
                ))

                writer.writerows(filtered)

            messagebox.showinfo(
                "Export Successful",
                f"Exported {len(filtered)} event(s) successfully.",
                parent=log_window
            )

        except OSError as error:
            messagebox.showerror(
                "Export Error",
                str(error),
                parent=log_window
            )

    search_var.trace_add(
        "write",
        lambda *_: refresh_records()
    )

    risk_filter.bind(
        "<<ComboboxSelected>>",
        lambda _event: refresh_records()
    )

    button_frame = tk.Frame(log_window, bg=BG)
    button_frame.pack(pady=(0, 14))

    tk.Button(
        button_frame,
        text="REFRESH",
        command=load_records,
        bg=BLUE,
        fg=WHITE,
        relief="flat",
        padx=18,
        pady=9,
        cursor="hand2"
    ).pack(side="left", padx=6)

    tk.Button(
        button_frame,
        text="EXPORT CSV",
        command=export_csv,
        bg=GREEN,
        fg=WHITE,
        relief="flat",
        padx=18,
        pady=9,
        cursor="hand2"
    ).pack(side="left", padx=6)

    load_records()

# ---------- UPDATE STATISTICS ----------
def update_statistics():
    try:
        with sqlite3.connect(DB_PATH, timeout=10) as connection:
            cursor = connection.cursor()

            folder_count = sum(
                1 for folder in managed_folders if Path(folder).is_dir()
            )

            cursor.execute("SELECT COUNT(*) FROM file_baseline")
            monitored_file_count = cursor.fetchone()[0]

            cursor.execute("""
                SELECT
                    COUNT(*),
                    SUM(CASE WHEN UPPER(risk_level) = 'HIGH' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN UPPER(risk_level) = 'MEDIUM' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN UPPER(risk_level) = 'LOW' THEN 1 ELSE 0 END)
                FROM security_events
            """)
            stats = cursor.fetchone()
            total_events = stats[0] or 0
            high_events = stats[1] or 0
            medium_events = stats[2] or 0
            low_events = stats[3] or 0

     
        folder_count_label.config(text=str(folder_count))
        active_monitor_label.config(
            text=str(sum(
                1 for process in monitor_processes.values()
                if process.poll() is None
            ))
        )
        monitored_file_label.config(text=str(monitored_file_count))
        change_count_label.config(text=str(total_events))
        high_count_label.config(text=str(high_events))
        medium_count_label.config(text=str(medium_events))
        low_count_label.config(text=str(low_events))

    except sqlite3.Error as error:
        print("[STATISTICS ERROR]", error)

    root.after(3000, update_statistics)



# ---------- UPDATE MONITORING STATUS ----------
def update_monitoring_status():
    try:
        crashed_processes = []

        for process_key, process in list(monitor_processes.items()):
            if process.poll() is not None:
                crashed_processes.append(process_key)

        # Remove stopped or crashed processes
        for process_key in crashed_processes:
            monitor_processes.pop(process_key, None)

        active_count = len(monitor_processes)

        if active_count > 0:
            status_label.config(
                text=f"● MONITORING ACTIVE ({active_count})",
                fg=GREEN
            )
        else:
            status_label.config(
                text="● NOT MONITORING",
                fg=RED
            )

    except Exception as error:
        print("[MONITORING STATUS ERROR]", error)

    root.after(3000, update_monitoring_status)


# ---------- SELECT MONITORING FOLDER ----------
def select_folder():
    folder = filedialog.askdirectory(
        title="Select folder for FIM monitoring"
    )
    if folder:
        if add_managed_folder(folder):
            folder_label.config(
                text=f"Monitored Folders: {len(managed_folders)} folder(s) added. "
                     "Use Manage Folders to review the list."
            )
            folder_count_label.config(text=str(len(managed_folders)))
        else:
            messagebox.showinfo(
                "Folder Already Added",
                "This folder is already in the monitoring list."
            )


# ---------- START MONITORING ALL FOLDERS ----------
def start_monitoring():
    if not managed_folders:
        messagebox.showwarning(
            "Folders Required",
            "Please add folders in Manage Folders first."
        )
        return

    monitor_script = Path(__file__).with_name("monitor.py")

    if not monitor_script.is_file():
        messagebox.showerror(
            "Monitor File Missing",
            "monitor.py was not found in the app folder."
        )
        return

    effective_folders = get_effective_monitor_folders()

    if not effective_folders:
        messagebox.showwarning(
            "No Available Folders",
            "None of the selected folders are currently available."
        )
        return

    errors = []

    for folder in effective_folders:
        try:
            folder_path = Path(folder).resolve(strict=True)

            if not folder_path.is_dir():
                continue

            process_key = normalize_folder(str(folder_path))
            process = monitor_processes.get(process_key)

            if process and process.poll() is None:
                continue

            process = subprocess.Popen([
                sys.executable,
                str(monitor_script),
                str(folder_path)
            ])

            monitor_processes[process_key] = process

        except (OSError, ValueError, TypeError) as error:
            errors.append(f"{folder}: {error}")
        except Exception as error:
            errors.append(f"{folder}: {error}")

    active_keys = [
        key for key, process in monitor_processes.items()
        if process.poll() is None
    ]

    active = len(active_keys)

    if active > 0:
        active_names = [
            Path(folder).name
            for folder in effective_folders
            if normalize_folder(folder) in active_keys
        ]

        folder_label.config(
            text=f"Monitoring {active} folder(s): "
            + ", ".join(active_names)
        )

        status_label.config(
            text="● MONITORING ACTIVE",
            fg=GREEN
        )

        message = (
            f"Monitoring active for {active} folder(s).\n"
            "Duplicate running processes are skipped."
        )

        if errors:
            message += "\n\nSome folders could not start:\n"
            message += "\n".join(errors)

        messagebox.showinfo("FIM", message)

    else:
        status_label.config(
            text="● NOT MONITORING",
            fg=RED
        )

        messagebox.showerror(
            "Monitoring Error",
            "\n".join(errors)
            if errors else "No folders could be monitored."
        )



# ---------- STOP MONITORING ALL FOLDERS ----------
def stop_monitoring():
    errors = []

    for process_key in list(monitor_processes.keys()):
        try:
            process = monitor_processes.get(process_key)

            if process and process.poll() is None:
                stop_monitor_process(process_key)

            process = monitor_processes.get(process_key)

            if process and process.poll() is None:
                errors.append(process_key)

        except Exception as error:
            errors.append(f"{process_key}: {error}")

    active_count = sum(
        1 for process in monitor_processes.values()
        if process.poll() is None
    )

    if active_count == 0:
        status_label.config(
            text="● NOT MONITORING",
            fg=RED
        )
        folder_label.config(
            text="Monitored Folders: Monitoring stopped."
        )

        message = "All folder monitoring stopped."

        if errors:
            message += "\n\nSome processes could not stop:\n"
            message += "\n".join(errors)

        messagebox.showinfo("FIM", message)

    else:
        status_label.config(
            text="● MONITORING ACTIVE",
            fg=GREEN
        )

        messagebox.showerror(
            "Stop Monitoring Error",
            f"{active_count} monitoring process(es) are still active."
        )



# ---------- SETTINGS WINDOW ----------
def show_settings():
    settings_window = tk.Toplevel(root)
    settings_window.title("FIM - Settings")
    settings_window.geometry("500x400")
    settings_window.configure(bg=BG)
    settings_window.resizable(False, False)

    tk.Label(
        settings_window,
        text="SYSTEM SETTINGS",
        font=("Segoe UI", 20, "bold"),
        fg=BLUE,
        bg=BG
    ).pack(pady=(25, 20))

    protection_var = tk.BooleanVar(
        value=password_is_enabled()
    )

    def toggle_protection():
        set_password_protection(
            settings_window,
            protection_var.get()
        )
        protection_var.set(password_is_enabled())

    tk.Label(
        settings_window,
        text="SECURITY PROTECTION",
        font=("Segoe UI", 12, "bold"),
        fg=WHITE,
        bg=BG
    ).pack(pady=10)

    tk.Checkbutton(
        settings_window,
        text="Enable Password Protection",
        variable=protection_var,
        command=toggle_protection,
        font=("Segoe UI", 11),
        fg=WHITE,
        bg=BG,
        activebackground=BG,
        activeforeground=WHITE,
        selectcolor=CARD
    ).pack(pady=12)

    tk.Button(
        settings_window,
        text="CHANGE PASSWORD",
        command=lambda: change_password(settings_window),
        font=("Segoe UI", 11, "bold"),
        bg=BLUE,
        fg="white",
        width=25,
        relief="flat",
        pady=10
    ).pack(pady=20)

    tk.Label(
        settings_window,
        text="File Integrity Monitoring System",
        font=("Segoe UI", 9),
        fg=WHITE,
        bg=BG
    ).pack(pady=15)


# ---------- DASHBOARD BUTTONS ----------
buttons = tk.Frame(panel, bg=CARD)
buttons.pack(anchor="w", pady=2, fill="x")

def make_button(text, command, color, row, column):
    tk.Button(
        buttons,
        text=text,
        command=command,
        font=("Segoe UI", 10, "bold"),
        bg=color,
        fg=WHITE,
        activebackground=color,
        activeforeground=WHITE,
        relief="flat",
        padx=18,
        pady=10,
        cursor="hand2"
    ).grid(row=row, column=column, padx=7, pady=7, sticky="ew")

for column in range(3):
    buttons.grid_columnconfigure(column, weight=1)

make_button("Select Folder", select_folder, BLUE, 0, 0)
make_button("Start Monitoring", start_monitoring, GREEN, 0, 1)
make_button("Stop Monitoring", stop_monitoring, RED, 0, 2)

make_button("View Security Alerts", show_security_alerts, RED, 1, 0)
make_button("View Event Logs", show_event_logs, BLUE, 1, 1)
make_button("File Recovery", show_file_recovery, GREEN, 1, 2)



# ---------- LOAD RECENT EVENTS ----------
def load_events():
    try:
        for item in table.get_children():
            table.delete(item)

        with sqlite3.connect(DB_PATH, timeout=10) as connection:
            cursor = connection.cursor()

            cursor.execute("""
                SELECT file_path, event_type, risk_level, event_time
                FROM security_events
                ORDER BY id DESC
                LIMIT 10
            """)

            events = cursor.fetchall()

        for file_path, event_type, risk_level, event_time in events:
            table.insert(
                "",
                "end",
                values=(
                    Path(file_path).name,
                    event_type,
                    risk_level,
                    event_time
                )
            )

    except sqlite3.Error as error:
        print("[DATABASE ERROR]", error)

    except Exception as error:
        print("[EVENT DISPLAY ERROR]", error)

    root.after(2000, load_events)


# ---------- PROCESS STATUS AND APPLICATION SHUTDOWN ----------
def refresh_monitor_status():
    active = [
        (folder, process)
        for folder, process in monitor_processes.items()
        if process.poll() is None
    ]

    # Remove processes that have exited.
    for folder, process in list(monitor_processes.items()):
        if process.poll() is not None:
            monitor_processes.pop(folder, None)

    if active:
        status_label.config(text=f"● MONITORING ACTIVE ({len(active)} FOLDER(S))", fg=GREEN)
    else:
        status_label.config(text="● NOT MONITORING", fg=RED)

    root.after(2500, refresh_monitor_status)


def close_application():
    for process_key in list(monitor_processes.keys()):
        stop_monitor_process(process_key)
    root.destroy()


root.protocol("WM_DELETE_WINDOW", close_application)



# ---------- START AUTOMATIC REFRESH ----------
update_statistics()
update_monitoring_status()
load_events()
refresh_monitor_status()

# ---------- OPTIONAL PASSWORD LOGIN ----------
root.withdraw()

if verify_login(root):
    root.deiconify()
    root.update()
    root.lift()
    root.focus_force()
    root.mainloop()
else:
    root.destroy()