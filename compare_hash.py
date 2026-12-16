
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


def compare_files(folder_path):
    if not os.path.exists(BASELINE_FILE):
        print("Baseline file not found!")
        return

    with open(BASELINE_FILE, "r", encoding="utf-8") as file:
        baseline = json.load(file)

    print("\n===== FIM HASH COMPARISON =====")

    for old_path, old_hash in baseline.items():

        if not os.path.exists(old_path):
            print("[DELETED]", old_path)
            continue

        try:
            current_hash = calculate_hash(old_path)

            if current_hash == old_hash:
                print("[SAFE - UNCHANGED]", old_path)
            else:
                print("[MODIFIED]", old_path)

        except OSError as error:
            print("[ERROR]", old_path, error)

    print("\nComparison Completed!")


root = tk.Tk()
root.withdraw()

folder = filedialog.askdirectory(
    title="Select Folder to Compare"
)

if folder:
    compare_files(folder)
else:
    print("No folder selected!")
