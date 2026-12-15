from functools import wraps
from flask import Flask, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash
from database import get_connection, init_db

app = Flask(__name__)
app.secret_key = "simple-inventory-secret"

init_db()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def roles_required(*roles):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("login"))
            if session.get("role") not in roles:
                flash("Access denied for your role.")
                return redirect(url_for("dashboard"))
            return f(*args, **kwargs)
        return decorated
    return decorator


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


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        conn = get_connection()
        user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        conn.close()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["role"] = user["role"]
            flash(f"Logged in as {user['username']} ({user['role']}).")
            return redirect(url_for("dashboard"))
        flash("Invalid username or password.")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Logged out.")
    return redirect(url_for("login"))


@app.route("/")
@login_required
def dashboard():
    conn = get_connection()
    stock_list = conn.execute("""
        SELECT p.id AS product_id, p.name AS product_name, p.category,
               w.id AS warehouse_id, w.name AS warehouse_name, s.quantity
        FROM stock s
        JOIN products p ON p.id = s.product_id
        JOIN warehouses w ON w.id = s.warehouse_id
        WHERE s.quantity > 0 AND p.is_archived = 0 AND w.is_archived = 0
        ORDER BY p.name, w.name
    """).fetchall()

    recent_movements = conn.execute("""
        SELECT m.id, m.movement_type, m.quantity, m.created_at,
               p.name AS product_name,
               fw.name AS from_warehouse,
               tw.name AS to_warehouse
        FROM movements m
        JOIN products p ON p.id = m.product_id
        LEFT JOIN warehouses fw ON fw.id = m.from_warehouse_id
        LEFT JOIN warehouses tw ON tw.id = m.to_warehouse_id
        WHERE m.is_archived = 0
        ORDER BY m.id DESC
        LIMIT 10
    """).fetchall()
    conn.close()

    return render_template("dashboard.html", stock_list=stock_list, recent_movements=recent_movements)


# --- PRODUCTS ---

@app.route("/products", methods=["GET", "POST"])
@login_required
def products():
    conn = get_connection()
    if request.method == "POST":
        if session.get("role") not in ("admin", "manager"):
            conn.close()
            flash("Access denied: Representatives cannot add products.")
            return redirect(url_for("products"))

        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        if name and category:
            try:
                conn.execute("INSERT INTO products (name, category) VALUES (?, ?)", (name, category))
                conn.commit()
                flash("Product added.")
            except Exception:
                flash("Product already exists.")
        conn.close()
        return redirect(url_for("products"))

    show_archived = request.args.get("archived") == "1" and session.get("role") == "admin"
    if show_archived:
        items = conn.execute("SELECT * FROM products ORDER BY is_archived, name").fetchall()
    else:
        items = conn.execute("SELECT * FROM products WHERE is_archived = 0 ORDER BY name").fetchall()
    conn.close()
    return render_template("products.html", products=items, show_archived=show_archived)


@app.route("/products/<int:product_id>", methods=["GET", "POST"])
@login_required
def product_detail(product_id):
    conn = get_connection()
    product = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if not product:
        conn.close()
        flash("Product not found.")
        return redirect(url_for("products"))

    if request.method == "POST":
        if session.get("role") not in ("admin", "manager"):
            conn.close()
            flash("Access denied: You cannot edit products.")
            return redirect(url_for("product_detail", product_id=product_id))

        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        if name and category:
            try:
                conn.execute(
                    "UPDATE products SET name = ?, category = ? WHERE id = ?",
                    (name, category, product_id),
                )
                conn.commit()
                flash("Product updated.")
            except Exception:
                flash("A product with that name already exists.")
        conn.close()
        return redirect(url_for("product_detail", product_id=product_id))

    stock_rows = conn.execute("""
        SELECT w.id AS warehouse_id, w.name AS warehouse_name, w.location, s.quantity
        FROM stock s
        JOIN warehouses w ON w.id = s.warehouse_id
        WHERE s.product_id = ? AND s.quantity > 0 AND w.is_archived = 0
        ORDER BY w.name
    """, (product_id,)).fetchall()

    movement_rows = conn.execute("""
        SELECT m.id, m.movement_type, m.quantity, m.created_at,
               fw.name AS from_warehouse, tw.name AS to_warehouse
        FROM movements m
        LEFT JOIN warehouses fw ON fw.id = m.from_warehouse_id
        LEFT JOIN warehouses tw ON tw.id = m.to_warehouse_id
        WHERE m.product_id = ? AND m.is_archived = 0
        ORDER BY m.id DESC
    """, (product_id,)).fetchall()

    total_qty = sum(row["quantity"] for row in stock_rows)
    conn.close()
    return render_template(
        "product_detail.html",
        product=product,
        stock_rows=stock_rows,
        movement_rows=movement_rows,
        total_qty=total_qty,
    )


@app.route("/products/<int:product_id>/archive", methods=["POST"])
@roles_required("admin")
def archive_product(product_id):
    conn = get_connection()
    row = conn.execute("SELECT is_archived FROM products WHERE id = ?", (product_id,)).fetchone()
    if row:
        new_val = 0 if row["is_archived"] else 1
        conn.execute("UPDATE products SET is_archived = ? WHERE id = ?", (new_val, product_id))
        conn.commit()
        flash("Product archived." if new_val else "Product unarchived.")
    conn.close()
    return redirect(url_for("products"))


@app.route("/products/<int:product_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_product(product_id):
    conn = get_connection()
    conn.execute("DELETE FROM stock WHERE product_id = ?", (product_id,))
    conn.execute("DELETE FROM movements WHERE product_id = ?", (product_id,))
    conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
    conn.commit()
    conn.close()
    flash("Product deleted permanently.")
    return redirect(url_for("products"))


# --- WAREHOUSES ---

@app.route("/warehouses", methods=["GET", "POST"])
@roles_required("admin", "manager")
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
        conn.close()
        return redirect(url_for("warehouses"))

    show_archived = request.args.get("archived") == "1" and session.get("role") == "admin"
    if show_archived:
        items = conn.execute("SELECT * FROM warehouses ORDER BY is_archived, name").fetchall()
    else:
        items = conn.execute("SELECT * FROM warehouses WHERE is_archived = 0 ORDER BY name").fetchall()
    conn.close()
    return render_template("warehouses.html", warehouses=items, show_archived=show_archived)


@app.route("/warehouses/<int:warehouse_id>", methods=["GET", "POST"])
@roles_required("admin", "manager")
def warehouse_detail(warehouse_id):
    conn = get_connection()
    warehouse = conn.execute("SELECT * FROM warehouses WHERE id = ?", (warehouse_id,)).fetchone()
    if not warehouse:
        conn.close()
        flash("Warehouse not found.")
        return redirect(url_for("warehouses"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        location = request.form.get("location", "").strip()
        if name and location:
            try:
                conn.execute(
                    "UPDATE warehouses SET name = ?, location = ? WHERE id = ?",
                    (name, location, warehouse_id),
                )
                conn.commit()
                flash("Warehouse updated.")
            except Exception:
                flash("A warehouse with that name already exists.")
        conn.close()
        return redirect(url_for("warehouse_detail", warehouse_id=warehouse_id))

    stock_rows = conn.execute("""
        SELECT p.id AS product_id, p.name AS product_name, p.category, s.quantity
        FROM stock s
        JOIN products p ON p.id = s.product_id
        WHERE s.warehouse_id = ? AND s.quantity > 0 AND p.is_archived = 0
        ORDER BY p.name
    """, (warehouse_id,)).fetchall()

    movement_rows = conn.execute("""
        SELECT m.id, m.movement_type, m.quantity, m.created_at,
               p.name AS product_name,
               fw.name AS from_warehouse, tw.name AS to_warehouse
        FROM movements m
        JOIN products p ON p.id = m.product_id
        LEFT JOIN warehouses fw ON fw.id = m.from_warehouse_id
        LEFT JOIN warehouses tw ON tw.id = m.to_warehouse_id
        WHERE (m.from_warehouse_id = ? OR m.to_warehouse_id = ?) AND m.is_archived = 0
        ORDER BY m.id DESC
    """, (warehouse_id, warehouse_id)).fetchall()

    total_units = sum(row["quantity"] for row in stock_rows)
    conn.close()
    return render_template(
        "warehouse_detail.html",
        warehouse=warehouse,
        stock_rows=stock_rows,
        movement_rows=movement_rows,
        total_units=total_units,
    )


@app.route("/warehouses/<int:warehouse_id>/archive", methods=["POST"])
@roles_required("admin")
def archive_warehouse(warehouse_id):
    conn = get_connection()
    row = conn.execute("SELECT is_archived FROM warehouses WHERE id = ?", (warehouse_id,)).fetchone()
    if row:
        new_val = 0 if row["is_archived"] else 1
        conn.execute("UPDATE warehouses SET is_archived = ? WHERE id = ?", (new_val, warehouse_id))
        conn.commit()
        flash("Warehouse archived." if new_val else "Warehouse unarchived.")
    conn.close()
    return redirect(url_for("warehouses"))


@app.route("/warehouses/<int:warehouse_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_warehouse(warehouse_id):
    conn = get_connection()
    conn.execute("DELETE FROM stock WHERE warehouse_id = ?", (warehouse_id,))
    conn.execute("DELETE FROM warehouses WHERE id = ?", (warehouse_id,))
    conn.commit()
    conn.close()
    flash("Warehouse deleted permanently.")
    return redirect(url_for("warehouses"))


# --- STOCK MOVEMENTS ---

@app.route("/movements", methods=["GET", "POST"])
@login_required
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

    show_archived = request.args.get("archived") == "1" and session.get("role") == "admin"
    products_list = conn.execute("SELECT * FROM products WHERE is_archived = 0 ORDER BY name").fetchall()
    warehouses_list = conn.execute("SELECT * FROM warehouses WHERE is_archived = 0 ORDER BY name").fetchall()

    sql = """
        SELECT m.id, m.movement_type, m.quantity, m.is_archived, m.created_at,
               p.name AS product_name,
               fw.name AS from_warehouse,
               tw.name AS to_warehouse
        FROM movements m
        JOIN products p ON p.id = m.product_id
        LEFT JOIN warehouses fw ON fw.id = m.from_warehouse_id
        LEFT JOIN warehouses tw ON tw.id = m.to_warehouse_id
    """
    if not show_archived:
        sql += " WHERE m.is_archived = 0"
    sql += " ORDER BY m.id DESC"

    history = conn.execute(sql).fetchall()
    conn.close()

    return render_template(
        "movements.html",
        products=products_list,
        warehouses=warehouses_list,
        movements=history,
        show_archived=show_archived,
    )


@app.route("/movements/<int:movement_id>/archive", methods=["POST"])
@roles_required("admin")
def archive_movement(movement_id):
    conn = get_connection()
    row = conn.execute("SELECT is_archived FROM movements WHERE id = ?", (movement_id,)).fetchone()
    if row:
        new_val = 0 if row["is_archived"] else 1
        conn.execute("UPDATE movements SET is_archived = ? WHERE id = ?", (new_val, movement_id))
        conn.commit()
        flash("Movement archived." if new_val else "Movement unarchived.")
    conn.close()
    return redirect(url_for("movements"))


@app.route("/movements/<int:movement_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_movement(movement_id):
    conn = get_connection()
    conn.execute("DELETE FROM movements WHERE id = ?", (movement_id,))
    conn.commit()
    conn.close()
    flash("Movement deleted permanently.")
    return redirect(url_for("movements"))


if __name__ == "__main__":
    app.run(debug=True, port=5000)
