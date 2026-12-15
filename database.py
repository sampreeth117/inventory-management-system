import os
import secrets
import sqlite3
import tempfile
import time
from werkzeug.security import generate_password_hash

SANDBOX_TTL_SECONDS = int(os.environ.get("SANDBOX_TTL_SECONDS", 15 * 60))

if os.environ.get("VERCEL"):
    SANDBOX_DIR = os.path.join(tempfile.gettempdir(), "ims_sandboxes")
else:
    SANDBOX_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sandboxes")


def _ensure_sandbox_dir():
    os.makedirs(SANDBOX_DIR, exist_ok=True)


def get_sandbox_db_path(sandbox_id: str) -> str:
    _ensure_sandbox_dir()
    safe_id = "".join(ch for ch in sandbox_id if ch.isalnum() or ch in ("-", "_"))
    return os.path.join(SANDBOX_DIR, f"{safe_id}.db")


def delete_sandbox_db(sandbox_id: str):
    if not sandbox_id:
        return
    path = get_sandbox_db_path(sandbox_id)
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def cleanup_expired_sandboxes():
    """Remove any sandbox DB files older than SANDBOX_TTL_SECONDS."""
    _ensure_sandbox_dir()
    now = time.time()
    try:
        for fname in os.listdir(SANDBOX_DIR):
            if not fname.endswith(".db"):
                continue
            fpath = os.path.join(SANDBOX_DIR, fname)
            if now - os.path.getmtime(fpath) > SANDBOX_TTL_SECONDS + 60:
                try:
                    os.remove(fpath)
                except OSError:
                    pass
    except OSError:
        pass


def generate_token() -> str:
    return secrets.token_urlsafe(12)


def get_connection(sandbox_id: str):
    db_path = get_sandbox_db_path(sandbox_id)
    if not os.path.exists(db_path):
        init_db(sandbox_id)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(sandbox_id: str):
    db_path = get_sandbox_db_path(sandbox_id)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS warehouses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_token TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL UNIQUE,
            location TEXT NOT NULL,
            is_archived INTEGER NOT NULL DEFAULT 0
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_token TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL,
            is_archived INTEGER NOT NULL DEFAULT 0
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock (
            product_id INTEGER NOT NULL,
            warehouse_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (product_id, warehouse_id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_token TEXT NOT NULL UNIQUE,
            product_id INTEGER NOT NULL,
            from_warehouse_id INTEGER,
            to_warehouse_id INTEGER,
            quantity INTEGER NOT NULL,
            movement_type TEXT NOT NULL,
            is_archived INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    user_count = cur.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if user_count == 0:
        cur.executemany(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            [
                ("admin", generate_password_hash("admin123"), "admin"),
                ("manager", generate_password_hash("manager123"), "manager"),
                ("rep", generate_password_hash("rep123"), "representative"),
            ],
        )

    wh_count = cur.execute("SELECT COUNT(*) FROM warehouses").fetchone()[0]
    if wh_count == 0:
        cur.executemany(
            "INSERT INTO warehouses (public_token, name, location) VALUES (?, ?, ?)",
            [
                (generate_token(), "Main Warehouse", "Bengaluru"),
                (generate_token(), "North Warehouse", "Delhi"),
                (generate_token(), "West Warehouse", "Mumbai"),
            ],
        )
        cur.executemany(
            "INSERT INTO products (public_token, name, category) VALUES (?, ?, ?)",
            [
                (generate_token(), "Laptop", "Electronics"),
                (generate_token(), "Barcode Scanner", "Hardware"),
                (generate_token(), "Printer Paper", "Office"),
                (generate_token(), "Storage Box", "Supplies"),
            ],
        )
        cur.executemany(
            "INSERT INTO stock (product_id, warehouse_id, quantity) VALUES (?, ?, ?)",
            [
                (1, 1, 25),
                (1, 2, 10),
                (2, 1, 15),
                (2, 3, 8),
                (3, 1, 100),
                (3, 2, 40),
                (4, 3, 30),
            ],
        )
        cur.executemany(
            "INSERT INTO movements (public_token, product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (generate_token(), 1, None, 1, 25, "IN"),
                (generate_token(), 1, 1, 2, 10, "TRANSFER"),
                (generate_token(), 2, None, 1, 15, "IN"),
            ],
        )

    conn.commit()
    conn.close()
