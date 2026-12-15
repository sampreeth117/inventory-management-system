import os
import sqlite3
from flask import Flask, flash, jsonify, redirect, render_template, request, url_for
from database import get_db, init_db

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "inventory-dev-secret-key")

init_db()


def _upsert_stock(conn, product_id: int, warehouse_id: int, delta: int):
    """Adjust stock by delta (positive or negative) for a product in a warehouse."""
    row = conn.execute(
        "SELECT quantity FROM stock WHERE product_id = ? AND warehouse_id = ?",
        (product_id, warehouse_id),
    ).fetchone()
    current = row["quantity"] if row else 0
    new_qty = current + delta
    if new_qty < 0:
        raise ValueError(f"Insufficient stock (available: {current}, requested: {-delta}).")

    if row:
        conn.execute(
            """
            UPDATE stock
            SET quantity = ?, updated_at = CURRENT_TIMESTAMP
            WHERE product_id = ? AND warehouse_id = ?
            """,
            (new_qty, product_id, warehouse_id),
        )
    else:
        conn.execute(
            "INSERT INTO stock (product_id, warehouse_id, quantity) VALUES (?, ?, ?)",
            (product_id, warehouse_id, new_qty),
        )


@app.route("/")
def dashboard():
    with get_db() as conn:
        stats = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM products) AS total_products,
                (SELECT COUNT(*) FROM warehouses) AS total_warehouses,
                (SELECT COALESCE(SUM(quantity), 0) FROM stock) AS total_units,
                (SELECT COALESCE(SUM(s.quantity * p.unit_price), 0)
                 FROM stock s JOIN products p ON p.id = s.product_id) AS total_value
            """
        ).fetchone()

        low_stock_items = conn.execute(
            """
            SELECT p.id, p.sku, p.name, p.category, p.reorder_level,
                   COALESCE(SUM(s.quantity), 0) AS total_qty
            FROM products p
            LEFT JOIN stock s ON s.product_id = p.id
            GROUP BY p.id
            HAVING total_qty <= p.reorder_level
            ORDER BY total_qty ASC
            """
        ).fetchall()

        warehouse_summary = conn.execute(
            """
            SELECT w.id, w.name, w.location, w.capacity,
                   COALESCE(SUM(s.quantity), 0) AS total_units,
                   COUNT(DISTINCT CASE WHEN s.quantity > 0 THEN s.product_id END) AS sku_count
            FROM warehouses w
            LEFT JOIN stock s ON s.warehouse_id = w.id
            GROUP BY w.id
            ORDER BY w.name
            """
        ).fetchall()

        recent_movements = conn.execute(
            """
            SELECT m.id, m.movement_type, m.quantity, m.note, m.created_at,
                   p.sku, p.name AS product_name,
                   fw.name AS from_warehouse,
                   tw.name AS to_warehouse
            FROM stock_movements m
            JOIN products p ON p.id = m.product_id
            LEFT JOIN warehouses fw ON fw.id = m.from_warehouse_id
            LEFT JOIN warehouses tw ON tw.id = m.to_warehouse_id
            ORDER BY m.created_at DESC, m.id DESC
            LIMIT 8
            """
        ).fetchall()

    return render_template(
        "dashboard.html",
        stats=stats,
        low_stock_items=low_stock_items,
        warehouse_summary=warehouse_summary,
        recent_movements=recent_movements,
    )


@app.route("/products")
def products():
    query = request.args.get("q", "").strip()
    category_filter = request.args.get("category", "").strip()

    sql = """
        SELECT p.*, COALESCE(SUM(s.quantity), 0) AS total_qty
        FROM products p
        LEFT JOIN stock s ON s.product_id = p.id
        WHERE 1=1
    """
    params = []
    if query:
        sql += " AND (p.name LIKE ? OR p.sku LIKE ?)"
        like = f"%{query}%"
        params.extend([like, like])
    if category_filter:
        sql += " AND p.category = ?"
        params.append(category_filter)

    sql += " GROUP BY p.id ORDER BY p.name ASC"

    with get_db() as conn:
        items = conn.execute(sql, params).fetchall()
        categories = [
            row["category"]
            for row in conn.execute("SELECT DISTINCT category FROM products ORDER BY category").fetchall()
        ]
        stock_rows = conn.execute(
            """
            SELECT s.product_id, w.name AS warehouse_name, s.quantity
            FROM stock s
            JOIN warehouses w ON w.id = s.warehouse_id
            WHERE s.quantity > 0
            ORDER BY w.name
            """
        ).fetchall()

    stock_by_product = {}
    for row in stock_rows:
        stock_by_product.setdefault(row["product_id"], []).append(
            {"warehouse": row["warehouse_name"], "quantity": row["quantity"]}
        )

    return render_template(
        "products.html",
        products=items,
        categories=categories,
        stock_by_product=stock_by_product,
        query=query,
        category_filter=category_filter,
    )


@app.route("/products/add", methods=["POST"])
def add_product():
    sku = request.form.get("sku", "").strip().upper()
    name = request.form.get("name", "").strip()
    category = request.form.get("category", "").strip() or "General"
    try:
        unit_price = float(request.form.get("unit_price", 0))
        reorder_level = int(request.form.get("reorder_level", 10))
    except ValueError:
        flash("Unit price and reorder level must be valid numbers.", "error")
        return redirect(url_for("products"))

    if not sku or not name:
        flash("SKU and Product Name are required.", "error")
        return redirect(url_for("products"))

    try:
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO products (sku, name, category, unit_price, reorder_level)
                VALUES (?, ?, ?, ?, ?)
                """,
                (sku, name, category, max(0.0, unit_price), max(0, reorder_level)),
            )
        flash(f"Product '{name}' ({sku}) added.", "success")
    except sqlite3.IntegrityError:
        flash(f"A product with SKU '{sku}' already exists.", "error")

    return redirect(url_for("products"))


@app.route("/products/<int:product_id>/delete", methods=["POST"])
def delete_product(product_id):
    with get_db() as conn:
        conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
    flash("Product deleted.", "success")
    return redirect(url_for("products"))


@app.route("/warehouses")
def warehouses():
    with get_db() as conn:
        items = conn.execute(
            """
            SELECT w.*,
                   COALESCE(SUM(s.quantity), 0) AS total_units,
                   COUNT(DISTINCT CASE WHEN s.quantity > 0 THEN s.product_id END) AS sku_count
            FROM warehouses w
            LEFT JOIN stock s ON s.warehouse_id = w.id
            GROUP BY w.id
            ORDER BY w.name ASC
            """
        ).fetchall()

        stock_rows = conn.execute(
            """
            SELECT s.warehouse_id, p.sku, p.name AS product_name, s.quantity
            FROM stock s
            JOIN products p ON p.id = s.product_id
            WHERE s.quantity > 0
            ORDER BY p.name
            """
        ).fetchall()

    stock_by_warehouse = {}
    for row in stock_rows:
        stock_by_warehouse.setdefault(row["warehouse_id"], []).append(row)

    return render_template(
        "warehouses.html",
        warehouses=items,
        stock_by_warehouse=stock_by_warehouse,
    )


@app.route("/warehouses/add", methods=["POST"])
def add_warehouse():
    name = request.form.get("name", "").strip()
    location = request.form.get("location", "").strip()
    try:
        capacity = int(request.form.get("capacity", 1000))
    except ValueError:
        flash("Capacity must be a valid integer.", "error")
        return redirect(url_for("warehouses"))

    if not name or not location or capacity <= 0:
        flash("Warehouse name, location, and positive capacity are required.", "error")
        return redirect(url_for("warehouses"))

    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO warehouses (name, location, capacity) VALUES (?, ?, ?)",
                (name, location, capacity),
            )
        flash(f"Warehouse '{name}' added.", "success")
    except sqlite3.IntegrityError:
        flash(f"Warehouse '{name}' already exists.", "error")

    return redirect(url_for("warehouses"))


@app.route("/warehouses/<int:warehouse_id>/delete", methods=["POST"])
def delete_warehouse(warehouse_id):
    with get_db() as conn:
        conn.execute("DELETE FROM warehouses WHERE id = ?", (warehouse_id,))
    flash("Warehouse deleted.", "success")
    return redirect(url_for("warehouses"))


@app.route("/movements")
def movements():
    type_filter = request.args.get("type", "").strip().upper()
    with get_db() as conn:
        products_list = conn.execute("SELECT id, sku, name FROM products ORDER BY name").fetchall()
        warehouses_list = conn.execute("SELECT id, name, location FROM warehouses ORDER BY name").fetchall()

        sql = """
            SELECT m.*, p.sku, p.name AS product_name,
                   fw.name AS from_warehouse, tw.name AS to_warehouse
            FROM stock_movements m
            JOIN products p ON p.id = m.product_id
            LEFT JOIN warehouses fw ON fw.id = m.from_warehouse_id
            LEFT JOIN warehouses tw ON tw.id = m.to_warehouse_id
        """
        params = []
        if type_filter in {"IN", "OUT", "TRANSFER"}:
            sql += " WHERE m.movement_type = ?"
            params.append(type_filter)
        sql += " ORDER BY m.created_at DESC, m.id DESC LIMIT 100"

        history = conn.execute(sql, params).fetchall()

    return render_template(
        "movements.html",
        products=products_list,
        warehouses=warehouses_list,
        movements=history,
        type_filter=type_filter,
    )


@app.route("/movements/record", methods=["POST"])
def record_movement():
    movement_type = request.form.get("movement_type", "").strip().upper()
    note = request.form.get("note", "").strip()

    try:
        product_id = int(request.form.get("product_id", 0))
        quantity = int(request.form.get("quantity", 0))
    except ValueError:
        flash("Invalid product or quantity.", "error")
        return redirect(url_for("movements"))

    from_wh_raw = request.form.get("from_warehouse_id", "").strip()
    to_wh_raw = request.form.get("to_warehouse_id", "").strip()
    from_wh = int(from_wh_raw) if from_wh_raw.isdigit() else None
    to_wh = int(to_wh_raw) if to_wh_raw.isdigit() else None

    if product_id <= 0 or quantity <= 0:
        flash("Select a product and enter a positive quantity.", "error")
        return redirect(url_for("movements"))

    try:
        with get_db() as conn:
            if movement_type == "IN":
                if not to_wh:
                    raise ValueError("Destination warehouse is required for Stock In.")
                from_wh = None
                _upsert_stock(conn, product_id, to_wh, quantity)

            elif movement_type == "OUT":
                if not from_wh:
                    raise ValueError("Source warehouse is required for Stock Out.")
                to_wh = None
                _upsert_stock(conn, product_id, from_wh, -quantity)

            elif movement_type == "TRANSFER":
                if not from_wh or not to_wh:
                    raise ValueError("Both source and destination warehouses are required for Transfer.")
                if from_wh == to_wh:
                    raise ValueError("Source and destination warehouses must be different.")
                _upsert_stock(conn, product_id, from_wh, -quantity)
                _upsert_stock(conn, product_id, to_wh, quantity)

            else:
                raise ValueError("Invalid movement type.")

            conn.execute(
                """
                INSERT INTO stock_movements
                    (product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type, note)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (product_id, from_wh, to_wh, quantity, movement_type, note),
            )

        flash(f"{movement_type} movement of {quantity} unit(s) recorded.", "success")
    except ValueError as exc:
        flash(str(exc), "error")

    return redirect(url_for("movements"))


@app.route("/api/stock/<int:product_id>/<int:warehouse_id>")
def api_stock_lookup(product_id, warehouse_id):
    with get_db() as conn:
        row = conn.execute(
            "SELECT quantity FROM stock WHERE product_id = ? AND warehouse_id = ?",
            (product_id, warehouse_id),
        ).fetchone()
    return jsonify({"quantity": row["quantity"] if row else 0})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
