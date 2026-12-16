
import tkinter as tk
from tkinter import messagebox, simpledialog
import json
import os
import hashlib
import secrets
import hmac

PASSWORD_FILE = os.path.join(os.path.dirname(__file__), "password.json")


def load_settings():
    if not os.path.exists(PASSWORD_FILE):
        return {"enabled": False, "salt": "", "password": ""}

    try:
        with open(PASSWORD_FILE, "r") as file:
            data = json.load(file)

        return {
            "enabled": data.get("enabled", False),
            "salt": data.get("salt", ""),
            "password": data.get("password", "")
        }
    except (OSError, json.JSONDecodeError):
        return {"enabled": False, "salt": "", "password": ""}


def save_settings(data):
    with open(PASSWORD_FILE, "w") as file:
        json.dump(data, file, indent=4)


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        bytes.fromhex(salt),
        200000
    ).hex()


def password_is_enabled():
    return load_settings()["enabled"]


def set_password(parent):
    new_password = simpledialog.askstring(
        "Set Password",
        "Enter new password (minimum 6 characters):",
        show="*",
        parent=parent
    )

    if new_password is None:
        return False

    if len(new_password) < 6:
        messagebox.showwarning(
            "Weak Password",
            "Password must contain at least 6 characters.",
            parent=parent
        )
        return False

    confirm = simpledialog.askstring(
        "Confirm Password",
        "Enter password again:",
        show="*",
        parent=parent
    )

    if confirm is None:
        return False

    if new_password != confirm:
        messagebox.showerror(
            "Error", "Passwords do not match.", parent=parent
        )
        return False

    salt = secrets.token_hex(16)

    data = {
        "enabled": True,
        "salt": salt,
        "password": hash_password(new_password, salt)
    }

    save_settings(data)

    messagebox.showinfo(
        "Success",
        "Password protection enabled successfully.",
        parent=parent
    )
    return True


def change_password(parent):
    data = load_settings()

    if not data["password"]:
        return set_password(parent)

    current = simpledialog.askstring(
        "Current Password",
        "Enter current password:",
        show="*",
        parent=parent
    )

    if current is None:
        return False

    current_hash = hash_password(current, data["salt"])

    if not hmac.compare_digest(current_hash, data["password"]):
        messagebox.showerror(
            "Error", "Current password is incorrect.", parent=parent
        )
        return False

    return set_password(parent)


def set_password_protection(parent, enabled):
    data = load_settings()

    if enabled:
        if not data["password"]:
            return set_password(parent)

        data["enabled"] = True
        save_settings(data)
        messagebox.showinfo(
            "Success", "Password protection enabled.", parent=parent
        )
        return True

    if data["enabled"]:
        current = simpledialog.askstring(
            "Verify Password",
            "Enter current password to disable protection:",
            show="*",
            parent=parent
        )

        if current is None:
            return False

        entered_hash = hash_password(current, data["salt"])

        if not hmac.compare_digest(entered_hash, data["password"]):
            messagebox.showerror(
                "Error", "Incorrect password.", parent=parent
            )
            return False

    data["enabled"] = False
    save_settings(data)

    messagebox.showinfo(
        "Success", "Password protection disabled.", parent=parent
    )
    return True


def verify_login(root):
    data = load_settings()

    if not data["enabled"]:
        return True

    login_window = tk.Toplevel(root)
    login_window.title("FIM - Secure Login")
    login_window.geometry("400x260")
    login_window.resizable(False, False)
    login_window.configure(bg="#0b1220")
    login_window.transient(root)
    login_window.grab_set()

    tk.Label(
        login_window,
        text="FIM SECURITY LOGIN",
        font=("Segoe UI", 16, "bold"),
        fg="#2878f0",
        bg="#0b1220"
    ).pack(pady=(30, 15))

    tk.Label(
        login_window,
        text="Enter your password",
        font=("Segoe UI", 10),
        fg="white",
        bg="#0b1220"
    ).pack()

    entry = tk.Entry(
        login_window,
        show="*",
        font=("Segoe UI", 13),
        width=25,
        justify="center"
    )
    entry.pack(pady=15)
    entry.focus_set()

    result = {"success": False}

    def check_password(event=None):
        entered = entry.get()
        entered_hash = hash_password(entered, data["salt"])

        if hmac.compare_digest(entered_hash, data["password"]):
            result["success"] = True
            login_window.destroy()
        else:
            messagebox.showerror(
                "Access Denied",
                "Incorrect password.",
                parent=login_window
            )
            entry.delete(0, tk.END)

    login_window.protocol(
        "WM_DELETE_WINDOW",
        lambda: login_window.destroy()
    )

    tk.Button(
        login_window,
        text="LOGIN",
        command=check_password,
        bg="#2878f0",
        fg="white",
        font=("Segoe UI", 11, "bold"),
        width=18
    ).pack()

    entry.bind("<Return>", check_password)

    root.wait_window(login_window)
    return result["success"]
