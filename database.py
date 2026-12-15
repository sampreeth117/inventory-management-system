import os
import sqlite3
import tempfile
from werkzeug.security import generate_password_hash

if os.environ.get("VERCEL"):
    DB_PATH = os.path.join(tempfile.gettempdir(), "inventory.db")
else:
    DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inventory.db")


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_connection()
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
            name TEXT NOT NULL UNIQUE,
            location TEXT NOT NULL,
            is_archived INTEGER NOT NULL DEFAULT 0
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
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
            product_id INTEGER NOT NULL,
            from_warehouse_id INTEGER,
            to_warehouse_id INTEGER,
            quantity INTEGER NOT NULL,
            movement_type TEXT NOT NULL,
            is_archived INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Seed default users if empty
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

    # Seed sample inventory data if empty
    wh_count = cur.execute("SELECT COUNT(*) FROM warehouses").fetchone()[0]
    if wh_count == 0:
        cur.executemany(
            "INSERT INTO warehouses (name, location) VALUES (?, ?)",
            [
                ("Main Warehouse", "Bengaluru"),
                ("North Warehouse", "Delhi"),
                ("West Warehouse", "Mumbai"),
            ],
        )
        cur.executemany(
            "INSERT INTO products (name, category) VALUES (?, ?)",
            [
                ("Laptop", "Electronics"),
                ("Barcode Scanner", "Hardware"),
                ("Printer Paper", "Office"),
                ("Storage Box", "Supplies"),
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
            "INSERT INTO movements (product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type) VALUES (?, ?, ?, ?, ?)",
            [
                (1, None, 1, 25, "IN"),
                (1, 1, 2, 10, "TRANSFER"),
                (2, None, 1, 15, "IN"),
            ],
        )

    conn.commit()
    conn.close()
