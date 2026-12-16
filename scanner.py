
import os
import hashlib
import tkinter as tk
from tkinter import filedialog


def calculate_sha256(file_path):
    sha256 = hashlib.sha256()

    try:
        with open(file_path, "rb") as file:
            for block in iter(lambda: file.read(4096), b""):
                sha256.update(block)

        return sha256.hexdigest()

    except Exception as error:
        return f"Error: {error}"


def scan_folder(folder_path):
    print("\n========== FIM FILE SCAN ==========")
    print("Selected Folder:", folder_path)

    total_files = 0

    for root, dirs, files in os.walk(folder_path):
        for filename in files:
            file_path = os.path.join(root, filename)
            file_hash = calculate_sha256(file_path)

            total_files += 1

            print("\nFile Name:", filename)
            print("Location:", file_path)
            print("SHA-256:", file_hash)

    print("\n===================================")
    print("Total Files Scanned:", total_files)
    print("Scan Completed Successfully!")


# Select folder
window = tk.Tk()
window.withdraw()

folder = filedialog.askdirectory(
    title="Select Folder for FIM Scanning"
)

if folder:
    scan_folder(folder)
else:
    print("No folder selected.")


