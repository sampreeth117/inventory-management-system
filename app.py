from flask import Flask, flash, redirect, render_template, request, url_for
from database import get_connection, init_db

app = Flask(__name__)
app.secret_key = "simple-inventory-secret"

init_db()


def update_stock(cur, product_id, warehouse_id, change):
    row = cur.execute(
        "SELECT quantity FROM stock WHERE product_id = ? AND warehouse_id = ?",
        (product_id, warehouse_id),
    ).fetchone()
    current = row["quantity"] if row else 0
    new_qty = current + change
    if new_qty < 0:
        return False

    if row:
        cur.execute(
            "UPDATE stock SET quantity = ? WHERE product_id = ? AND warehouse_id = ?",
            (new_qty, product_id, warehouse_id),
        )
    else:
        cur.execute(
            "INSERT INTO stock (product_id, warehouse_id, quantity) VALUES (?, ?, ?)",
            (product_id, warehouse_id, new_qty),
        )
    return True


@app.route("/")
def dashboard():
    conn = get_connection()
    stock_list = conn.execute("""
        SELECT p.name AS product_name, p.category, w.name AS warehouse_name, s.quantity
        FROM stock s
        JOIN products p ON p.id = s.product_id
        JOIN warehouses w ON w.id = s.warehouse_id
        WHERE s.quantity > 0
        ORDER BY p.name, w.name
    """).fetchall()

    recent_movements = conn.execute("""
        SELECT m.movement_type, m.quantity, m.created_at,
               p.name AS product_name,
               fw.name AS from_warehouse,
               tw.name AS to_warehouse
        FROM movements m
        JOIN products p ON p.id = m.product_id
        LEFT JOIN warehouses fw ON fw.id = m.from_warehouse_id
        LEFT JOIN warehouses tw ON tw.id = m.to_warehouse_id
        ORDER BY m.id DESC
        LIMIT 10
    """).fetchall()
    conn.close()

    return render_template("dashboard.html", stock_list=stock_list, recent_movements=recent_movements)


@app.route("/products", methods=["GET", "POST"])
def products():
    conn = get_connection()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        if name and category:
            try:
                conn.execute("INSERT INTO products (name, category) VALUES (?, ?)", (name, category))
                conn.commit()
                flash("Product added.")
            except Exception:
                flash("Product already exists.")
        return redirect(url_for("products"))

    items = conn.execute("SELECT * FROM products ORDER BY name").fetchall()
    conn.close()
    return render_template("products.html", products=items)


@app.route("/warehouses", methods=["GET", "POST"])
def warehouses():
    conn = get_connection()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        location = request.form.get("location", "").strip()
        if name and location:
            try:
                conn.execute("INSERT INTO warehouses (name, location) VALUES (?, ?)", (name, location))
                conn.commit()
                flash("Warehouse added.")
            except Exception:
                flash("Warehouse already exists.")
        return redirect(url_for("warehouses"))

    items = conn.execute("SELECT * FROM warehouses ORDER BY name").fetchall()
    conn.close()
    return render_template("warehouses.html", warehouses=items)


@app.route("/movements", methods=["GET", "POST"])
def movements():
    conn = get_connection()
    if request.method == "POST":
        movement_type = request.form.get("movement_type", "")
        product_id = request.form.get("product_id", type=int)
        from_id = request.form.get("from_warehouse_id", type=int)
        to_id = request.form.get("to_warehouse_id", type=int)
        quantity = request.form.get("quantity", type=int)

        if not product_id or not quantity or quantity <= 0:
            flash("Please select a product and enter a valid quantity.")
            conn.close()
            return redirect(url_for("movements"))

        cur = conn.cursor()
        if movement_type == "IN" and to_id:
            update_stock(cur, product_id, to_id, quantity)
            cur.execute(
                "INSERT INTO movements (product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type) VALUES (?, NULL, ?, ?, 'IN')",
                (product_id, to_id, quantity),
            )
            conn.commit()
            flash("Stock added.")
        elif movement_type == "OUT" and from_id:
            if update_stock(cur, product_id, from_id, -quantity):
                cur.execute(
                    "INSERT INTO movements (product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type) VALUES (?, ?, NULL, ?, 'OUT')",
                    (product_id, from_id, quantity),
                )
                conn.commit()
                flash("Stock removed.")
            else:
                flash("Not enough stock in source warehouse.")
        elif movement_type == "TRANSFER" and from_id and to_id and from_id != to_id:
            if update_stock(cur, product_id, from_id, -quantity):
                update_stock(cur, product_id, to_id, quantity)
                cur.execute(
                    "INSERT INTO movements (product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type) VALUES (?, ?, ?, ?, 'TRANSFER')",
                    (product_id, from_id, to_id, quantity),
                )
                conn.commit()
                flash("Stock transferred.")
            else:
                flash("Not enough stock in source warehouse.")
        else:
            flash("Please check your warehouse selection.")

        conn.close()
        return redirect(url_for("movements"))

    products_list = conn.execute("SELECT * FROM products ORDER BY name").fetchall()
    warehouses_list = conn.execute("SELECT * FROM warehouses ORDER BY name").fetchall()
    history = conn.execute("""
        SELECT m.movement_type, m.quantity, m.created_at,
               p.name AS product_name,
               fw.name AS from_warehouse,
               tw.name AS to_warehouse
        FROM movements m
        JOIN products p ON p.id = m.product_id
        LEFT JOIN warehouses fw ON fw.id = m.from_warehouse_id
        LEFT JOIN warehouses tw ON tw.id = m.to_warehouse_id
        ORDER BY m.id DESC
    """).fetchall()
    conn.close()

    return render_template(
        "movements.html",
        products=products_list,
        warehouses=warehouses_list,
        movements=history,
    )


if __name__ == "__main__":
    app.run(debug=True, port=5000)
