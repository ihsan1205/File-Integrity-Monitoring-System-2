
import os
import json
import hashlib
import tkinter as tk
from tkinter import filedialog

BASELINE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "baseline.json"
)


def calculate_hash(file_path):
    sha256 = hashlib.sha256()

    with open(file_path, "rb") as file:
        for block in iter(lambda: file.read(4096), b""):
            sha256.update(block)

    return sha256.hexdigest()


def create_baseline(folder_path):
    baseline = {}

    for root, dirs, files in os.walk(folder_path):
        for filename in files:
            file_path = os.path.join(root, filename)

            try:
                baseline[file_path] = calculate_hash(file_path)
            except OSError as error:
                print("Could not read:", file_path, error)

    with open(BASELINE_FILE, "w", encoding="utf-8") as file:
        json.dump(baseline, file, indent=4)

    print("\nBASELINE CREATED SUCCESSFULLY!")
    print("Total Files Saved:", len(baseline))
    print("Saved Location:", BASELINE_FILE)


root = tk.Tk()
root.withdraw()

folder = filedialog.askdirectory(
    title="Select Folder to Create FIM Baseline"
)

if folder:
    create_baseline(folder)
else:
    print("No folder selected!")
