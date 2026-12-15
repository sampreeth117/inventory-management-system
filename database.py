import os
import sqlite3
from contextlib import contextmanager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "inventory.db")


@contextmanager
def get_db():
    """Yield a SQLite connection with foreign keys enabled and dict-like rows."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Create tables if they do not exist and seed initial demo data if empty."""
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS warehouses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                location TEXT NOT NULL,
                capacity INTEGER NOT NULL DEFAULT 1000,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sku TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                unit_price REAL NOT NULL DEFAULT 0.0,
                reorder_level INTEGER NOT NULL DEFAULT 10,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS stock (
                product_id INTEGER NOT NULL,
                warehouse_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (product_id, warehouse_id),
                FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE,
                FOREIGN KEY (warehouse_id) REFERENCES warehouses(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS stock_movements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                from_warehouse_id INTEGER,
                to_warehouse_id INTEGER,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                movement_type TEXT NOT NULL CHECK (movement_type IN ('IN', 'OUT', 'TRANSFER')),
                note TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE,
                FOREIGN KEY (from_warehouse_id) REFERENCES warehouses(id) ON DELETE SET NULL,
                FOREIGN KEY (to_warehouse_id) REFERENCES warehouses(id) ON DELETE SET NULL
            );
            """
        )

        # Seed sample data only on first run
        existing = conn.execute("SELECT COUNT(*) FROM warehouses").fetchone()[0]
        if existing == 0:
            _seed_data(conn)


def _seed_data(conn):
    warehouses = [
        ("Central Hub", "Bengaluru, KA", 2500),
        ("North Depot", "Delhi, DL", 1800),
        ("West Coast Center", "Mumbai, MH", 2000),
        ("South Logistics", "Chennai, TN", 1500),
    ]
    conn.executemany(
        "INSERT INTO warehouses (name, location, capacity) VALUES (?, ?, ?)",
        warehouses,
    )

    products = [
        ("SKU-1001", "Wireless Barcode Scanner", "Hardware", 129.99, 15),
        ("SKU-1002", "Thermal Label Printer", "Hardware", 249.50, 10),
        ("SKU-1003", "RFID Pallet Tags (Pack 50)", "Consumables", 45.00, 25),
        ("SKU-1004", "Handheld Inventory Terminal", "Hardware", 399.00, 8),
        ("SKU-1005", "Heavy-Duty Storage Bin", "Storage", 18.75, 30),
        ("SKU-1006", "Anti-Static Packaging Roll", "Packaging", 32.00, 20),
    ]
    conn.executemany(
        "INSERT INTO products (sku, name, category, unit_price, reorder_level) VALUES (?, ?, ?, ?, ?)",
        products,
    )

    initial_stock = [
        (1, 1, 45), (1, 2, 20), (1, 3, 18),
        (2, 1, 14), (2, 3, 9), (2, 4, 6),
        (3, 1, 60), (3, 2, 12), (3, 4, 30),
        (4, 1, 10), (4, 2, 5),
        (5, 1, 120), (5, 2, 85), (5, 3, 70), (5, 4, 40),
        (6, 2, 8), (6, 3, 14),
    ]
    conn.executemany(
        "INSERT INTO stock (product_id, warehouse_id, quantity) VALUES (?, ?, ?)",
        initial_stock,
    )

    movements = [
        (1, None, 1, 50, "IN", "Initial supplier shipment"),
        (1, 1, 2, 20, "TRANSFER", "Rebalanced stock for North region"),
        (2, None, 3, 12, "IN", "Restock order #PO-402"),
        (2, 3, None, 3, "OUT", "Dispatched to retail partner"),
        (3, 1, 4, 30, "TRANSFER", "Quarterly warehouse allocation"),
        (6, 2, None, 4, "OUT", "Fulfilled packaging order"),
    ]
    conn.executemany(
        """
        INSERT INTO stock_movements
            (product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type, note)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        movements,
    )
