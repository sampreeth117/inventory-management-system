import os
import re
import secrets
import time
from functools import wraps
from flask import Flask, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash
from database import (
    SANDBOX_TTL_SECONDS,
    cleanup_expired_sandboxes,
    delete_sandbox_db,
    generate_token,
    get_connection,
    init_db,
)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "simple-inventory-secret-key-change-me")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

PRODUCT_CATEGORIES = [
    "Electronics",
    "Hardware",
    "Office",
    "Supplies",
    "Packaging",
    "Other",
]

LOW_STOCK_THRESHOLD = 10
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,32}$")


def is_valid_token(token: str) -> bool:
    return bool(token and TOKEN_RE.fullmatch(token))


@app.before_request
def manage_sandbox_session():
    if request.endpoint == "static":
        return

    cleanup_expired_sandboxes()

    now = time.time()
    sandbox_id = session.get("sandbox_id")
    started_at = session.get("sandbox_started_at")

    if not sandbox_id or started_at is None:
        sandbox_id = secrets.token_urlsafe(16)
        session["sandbox_id"] = sandbox_id
        session["sandbox_started_at"] = now
        init_db(sandbox_id)
    elif now - started_at > SANDBOX_TTL_SECONDS:
        delete_sandbox_db(sandbox_id)
        sandbox_id = secrets.token_urlsafe(16)
        session["sandbox_id"] = sandbox_id
        session["sandbox_started_at"] = now
        session.pop("user_id", None)
        session.pop("username", None)
        session.pop("role", None)
        init_db(sandbox_id)
        flash("Demo session expired. All data has been restored to its original state.")


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.context_processor
def inject_session_timer():
    started_at = session.get("sandbox_started_at")
    if started_at:
        remaining = max(0, int(SANDBOX_TTL_SECONDS - (time.time() - started_at)))
        mins = max(1, (remaining + 59) // 60) if remaining > 0 else 0
    else:
        mins = SANDBOX_TTL_SECONDS // 60
    return {"session_remaining_mins": mins}


def get_db():
    return get_connection(session["sandbox_id"])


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
        return False, current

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
    return True, new_qty


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not username or not password:
            flash("Username and password are required.")
            return render_template("login.html")

        conn = get_db()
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
    # Keep sandbox_id & sandbox_started_at so re-login preserves the visitor's session data
    session.pop("user_id", None)
    session.pop("username", None)
    session.pop("role", None)
    flash("Logged out.")
    return redirect(url_for("login"))


@app.route("/")
@login_required
def dashboard():
    conn = get_db()
    stock_list = conn.execute("""
        SELECT p.public_token AS product_token, p.name AS product_name, p.category,
               w.public_token AS warehouse_token, w.name AS warehouse_name, s.quantity
        FROM stock s
        JOIN products p ON p.id = s.product_id
        JOIN warehouses w ON w.id = s.warehouse_id
        WHERE s.quantity > 0 AND p.is_archived = 0 AND w.is_archived = 0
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
        WHERE m.is_archived = 0
        ORDER BY m.id DESC
        LIMIT 10
    """).fetchall()
    conn.close()

    return render_template(
        "dashboard.html",
        stock_list=stock_list,
        recent_movements=recent_movements,
        low_stock_threshold=LOW_STOCK_THRESHOLD,
    )


# --- PRODUCTS ---

@app.route("/products", methods=["GET", "POST"])
@login_required
def products():
    conn = get_db()
    if request.method == "POST":
        if session.get("role") not in ("admin", "manager"):
            conn.close()
            flash("Access denied: Representatives cannot add products.")
            return redirect(url_for("products"))

        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()

        if not name or len(name) > 100:
            flash("Product name is required (max 100 characters).")
        elif category not in PRODUCT_CATEGORIES:
            flash("Please select a valid category from the dropdown.")
        else:
            existing = conn.execute(
                "SELECT id FROM products WHERE LOWER(name) = LOWER(?)", (name,)
            ).fetchone()
            if existing:
                flash("A product with that name already exists.")
            else:
                conn.execute(
                    "INSERT INTO products (public_token, name, category) VALUES (?, ?, ?)",
                    (generate_token(), name, category),
                )
                conn.commit()
                flash("Product added.")
        conn.close()
        return redirect(url_for("products"))

    show_archived = request.args.get("archived") == "1" and session.get("role") == "admin"
    archived_flag = 1 if show_archived else 0
    query = request.args.get("q", "").strip()
    category_filter = request.args.get("category", "").strip()

    sql = "SELECT * FROM products WHERE is_archived = ?"
    params = [archived_flag]
    if query:
        sql += " AND LOWER(name) LIKE LOWER(?)"
        params.append(f"%{query}%")
    if category_filter in PRODUCT_CATEGORIES:
        sql += " AND category = ?"
        params.append(category_filter)
    sql += " ORDER BY name"

    items = conn.execute(sql, params).fetchall()
    conn.close()
    return render_template(
        "products.html",
        products=items,
        show_archived=show_archived,
        categories=PRODUCT_CATEGORIES,
        query=query,
        category_filter=category_filter,
    )


@app.route("/products/<string:token>", methods=["GET", "POST"])
@login_required
def product_detail(token):
    if not is_valid_token(token):
        flash("Invalid product link.")
        return redirect(url_for("products"))

    conn = get_db()
    product = conn.execute("SELECT * FROM products WHERE public_token = ?", (token,)).fetchone()
    if not product:
        conn.close()
        flash("Product not found.")
        return redirect(url_for("products"))

    product_id = product["id"]

    if request.method == "POST":
        if session.get("role") not in ("admin", "manager"):
            conn.close()
            flash("Access denied: You cannot edit products.")
            return redirect(url_for("product_detail", token=token))

        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()

        if not name or len(name) > 100:
            flash("Product name is required (max 100 characters).")
        elif category not in PRODUCT_CATEGORIES:
            flash("Please select a valid category from the dropdown.")
        else:
            duplicate = conn.execute(
                "SELECT id FROM products WHERE LOWER(name) = LOWER(?) AND id != ?",
                (name, product_id),
            ).fetchone()
            if duplicate:
                flash("Another product with that name already exists.")
            else:
                conn.execute(
                    "UPDATE products SET name = ?, category = ? WHERE id = ?",
                    (name, category, product_id),
                )
                conn.commit()
                flash("Product updated.")
        conn.close()
        return redirect(url_for("product_detail", token=token))

    stock_rows = conn.execute("""
        SELECT w.public_token AS warehouse_token, w.name AS warehouse_name, w.location, s.quantity
        FROM stock s
        JOIN warehouses w ON w.id = s.warehouse_id
        WHERE s.product_id = ? AND s.quantity > 0 AND w.is_archived = 0
        ORDER BY w.name
    """, (product_id,)).fetchall()

    movement_rows = conn.execute("""
        SELECT m.movement_type, m.quantity, m.created_at,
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
        categories=PRODUCT_CATEGORIES,
        low_stock_threshold=LOW_STOCK_THRESHOLD,
    )


@app.route("/products/<string:token>/archive", methods=["POST"])
@roles_required("admin")
def archive_product(token):
    if not is_valid_token(token):
        flash("Invalid product link.")
        return redirect(url_for("products"))
    conn = get_db()
    row = conn.execute("SELECT id, is_archived FROM products WHERE public_token = ?", (token,)).fetchone()
    if row:
        new_val = 0 if row["is_archived"] else 1
        conn.execute("UPDATE products SET is_archived = ? WHERE id = ?", (new_val, row["id"]))
        conn.commit()
        flash("Product archived." if new_val else "Product unarchived.")
    conn.close()
    return redirect(url_for("products"))


@app.route("/products/<string:token>/delete", methods=["POST"])
@roles_required("admin")
def delete_product(token):
    if not is_valid_token(token):
        flash("Invalid product link.")
        return redirect(url_for("products"))
    conn = get_db()
    row = conn.execute("SELECT id FROM products WHERE public_token = ?", (token,)).fetchone()
    if row:
        conn.execute("DELETE FROM stock WHERE product_id = ?", (row["id"],))
        conn.execute("DELETE FROM movements WHERE product_id = ?", (row["id"],))
        conn.execute("DELETE FROM products WHERE id = ?", (row["id"],))
        conn.commit()
        flash("Product deleted permanently.")
    conn.close()
    return redirect(url_for("products"))


# --- WAREHOUSES ---

@app.route("/warehouses", methods=["GET", "POST"])
@roles_required("admin", "manager")
def warehouses():
    conn = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        location = request.form.get("location", "").strip()

        if not name or len(name) > 100 or not location or len(location) > 100:
            flash("Warehouse name and location are required (max 100 characters).")
        else:
            existing = conn.execute(
                "SELECT id FROM warehouses WHERE LOWER(name) = LOWER(?)", (name,)
            ).fetchone()
            if existing:
                flash("A warehouse with that name already exists.")
            else:
                conn.execute(
                    "INSERT INTO warehouses (public_token, name, location) VALUES (?, ?, ?)",
                    (generate_token(), name, location),
                )
                conn.commit()
                flash("Warehouse added.")
        conn.close()
        return redirect(url_for("warehouses"))

    show_archived = request.args.get("archived") == "1" and session.get("role") == "admin"
    archived_flag = 1 if show_archived else 0
    items = conn.execute(
        "SELECT * FROM warehouses WHERE is_archived = ? ORDER BY name", (archived_flag,)
    ).fetchall()
    conn.close()
    return render_template("warehouses.html", warehouses=items, show_archived=show_archived)


@app.route("/warehouses/<string:token>", methods=["GET", "POST"])
@roles_required("admin", "manager")
def warehouse_detail(token):
    if not is_valid_token(token):
        flash("Invalid warehouse link.")
        return redirect(url_for("warehouses"))

    conn = get_db()
    warehouse = conn.execute("SELECT * FROM warehouses WHERE public_token = ?", (token,)).fetchone()
    if not warehouse:
        conn.close()
        flash("Warehouse not found.")
        return redirect(url_for("warehouses"))

    warehouse_id = warehouse["id"]

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        location = request.form.get("location", "").strip()

        if not name or len(name) > 100 or not location or len(location) > 100:
            flash("Warehouse name and location are required (max 100 characters).")
        else:
            duplicate = conn.execute(
                "SELECT id FROM warehouses WHERE LOWER(name) = LOWER(?) AND id != ?",
                (name, warehouse_id),
            ).fetchone()
            if duplicate:
                flash("Another warehouse with that name already exists.")
            else:
                conn.execute(
                    "UPDATE warehouses SET name = ?, location = ? WHERE id = ?",
                    (name, location, warehouse_id),
                )
                conn.commit()
                flash("Warehouse updated.")
        conn.close()
        return redirect(url_for("warehouse_detail", token=token))

    stock_rows = conn.execute("""
        SELECT p.public_token AS product_token, p.name AS product_name, p.category, s.quantity
        FROM stock s
        JOIN products p ON p.id = s.product_id
        WHERE s.warehouse_id = ? AND s.quantity > 0 AND p.is_archived = 0
        ORDER BY p.name
    """, (warehouse_id,)).fetchall()

    movement_rows = conn.execute("""
        SELECT m.movement_type, m.quantity, m.created_at,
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
        low_stock_threshold=LOW_STOCK_THRESHOLD,
    )


@app.route("/warehouses/<string:token>/archive", methods=["POST"])
@roles_required("admin")
def archive_warehouse(token):
    if not is_valid_token(token):
        flash("Invalid warehouse link.")
        return redirect(url_for("warehouses"))
    conn = get_db()
    row = conn.execute("SELECT id, is_archived FROM warehouses WHERE public_token = ?", (token,)).fetchone()
    if row:
        new_val = 0 if row["is_archived"] else 1
        conn.execute("UPDATE warehouses SET is_archived = ? WHERE id = ?", (new_val, row["id"]))
        conn.commit()
        flash("Warehouse archived." if new_val else "Warehouse unarchived.")
    conn.close()
    return redirect(url_for("warehouses"))


@app.route("/warehouses/<string:token>/delete", methods=["POST"])
@roles_required("admin")
def delete_warehouse(token):
    if not is_valid_token(token):
        flash("Invalid warehouse link.")
        return redirect(url_for("warehouses"))
    conn = get_db()
    row = conn.execute("SELECT id FROM warehouses WHERE public_token = ?", (token,)).fetchone()
    if row:
        conn.execute("DELETE FROM stock WHERE warehouse_id = ?", (row["id"],))
        conn.execute("DELETE FROM warehouses WHERE id = ?", (row["id"],))
        conn.commit()
        flash("Warehouse deleted permanently.")
    conn.close()
    return redirect(url_for("warehouses"))


# --- STOCK MOVEMENTS ---

@app.route("/movements", methods=["GET", "POST"])
@login_required
def movements():
    conn = get_db()
    if request.method == "POST":
        movement_type = request.form.get("movement_type", "").strip().upper()
        product_token = request.form.get("product_token", "").strip()
        from_token = request.form.get("from_warehouse_token", "").strip()
        to_token = request.form.get("to_warehouse_token", "").strip()
        quantity = request.form.get("quantity", type=int)

        if movement_type not in ("IN", "OUT", "TRANSFER"):
            flash("Invalid movement type.")
            conn.close()
            return redirect(url_for("movements"))

        if not is_valid_token(product_token) or not quantity or quantity <= 0:
            flash("Please select a product and enter a quantity greater than 0.")
            conn.close()
            return redirect(url_for("movements"))

        prod = conn.execute(
            "SELECT id FROM products WHERE public_token = ? AND is_archived = 0", (product_token,)
        ).fetchone()
        if not prod:
            flash("Selected product does not exist or is archived.")
            conn.close()
            return redirect(url_for("movements"))

        product_id = prod["id"]
        cur = conn.cursor()

        if movement_type == "IN":
            wh_to = (
                conn.execute(
                    "SELECT id FROM warehouses WHERE public_token = ? AND is_archived = 0", (to_token,)
                ).fetchone()
                if is_valid_token(to_token)
                else None
            )
            if not wh_to:
                flash("Please select a valid destination warehouse for Stock IN.")
            else:
                update_stock(cur, product_id, wh_to["id"], quantity)
                cur.execute(
                    "INSERT INTO movements (public_token, product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type) VALUES (?, ?, NULL, ?, ?, 'IN')",
                    (generate_token(), product_id, wh_to["id"], quantity),
                )
                conn.commit()
                flash("Stock added.")

        elif movement_type == "OUT":
            wh_from = (
                conn.execute(
                    "SELECT id FROM warehouses WHERE public_token = ? AND is_archived = 0", (from_token,)
                ).fetchone()
                if is_valid_token(from_token)
                else None
            )
            if not wh_from:
                flash("Please select a valid source warehouse for Stock OUT.")
            else:
                ok, available = update_stock(cur, product_id, wh_from["id"], -quantity)
                if ok:
                    cur.execute(
                        "INSERT INTO movements (public_token, product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type) VALUES (?, ?, ?, NULL, ?, 'OUT')",
                        (generate_token(), product_id, wh_from["id"], quantity),
                    )
                    conn.commit()
                    flash("Stock removed.")
                else:
                    flash(f"Not enough stock in source warehouse (available: {available}).")

        elif movement_type == "TRANSFER":
            wh_from = (
                conn.execute(
                    "SELECT id FROM warehouses WHERE public_token = ? AND is_archived = 0", (from_token,)
                ).fetchone()
                if is_valid_token(from_token)
                else None
            )
            wh_to = (
                conn.execute(
                    "SELECT id FROM warehouses WHERE public_token = ? AND is_archived = 0", (to_token,)
                ).fetchone()
                if is_valid_token(to_token)
                else None
            )

            if not wh_from or not wh_to:
                flash("Both source and destination warehouses are required for a transfer.")
            elif wh_from["id"] == wh_to["id"]:
                flash("Source and destination warehouses cannot be the same.")
            else:
                ok, available = update_stock(cur, product_id, wh_from["id"], -quantity)
                if ok:
                    update_stock(cur, product_id, wh_to["id"], quantity)
                    cur.execute(
                        "INSERT INTO movements (public_token, product_id, from_warehouse_id, to_warehouse_id, quantity, movement_type) VALUES (?, ?, ?, ?, ?, 'TRANSFER')",
                        (generate_token(), product_id, wh_from["id"], wh_to["id"], quantity),
                    )
                    conn.commit()
                    flash("Stock transferred.")
                else:
                    flash(f"Not enough stock in source warehouse (available: {available}).")

        conn.close()
        return redirect(url_for("movements"))

    show_archived = request.args.get("archived") == "1" and session.get("role") == "admin"
    archived_flag = 1 if show_archived else 0
    query = request.args.get("q", "").strip()
    type_filter = request.args.get("type", "").strip().upper()

    products_list = conn.execute("SELECT * FROM products WHERE is_archived = 0 ORDER BY name").fetchall()
    warehouses_list = conn.execute("SELECT * FROM warehouses WHERE is_archived = 0 ORDER BY name").fetchall()

    sql = """
        SELECT m.public_token, m.movement_type, m.quantity, m.is_archived, m.created_at,
               p.name AS product_name,
               fw.name AS from_warehouse,
               tw.name AS to_warehouse
        FROM movements m
        JOIN products p ON p.id = m.product_id
        LEFT JOIN warehouses fw ON fw.id = m.from_warehouse_id
        LEFT JOIN warehouses tw ON tw.id = m.to_warehouse_id
        WHERE m.is_archived = ?
    """
    params = [archived_flag]
    if type_filter in ("IN", "OUT", "TRANSFER"):
        sql += " AND m.movement_type = ?"
        params.append(type_filter)
    if query:
        like = f"%{query}%"
        sql += " AND (LOWER(p.name) LIKE LOWER(?) OR LOWER(COALESCE(fw.name, '')) LIKE LOWER(?) OR LOWER(COALESCE(tw.name, '')) LIKE LOWER(?))"
        params.extend([like, like, like])
    sql += " ORDER BY m.id DESC"

    history = conn.execute(sql, params).fetchall()
    conn.close()

    return render_template(
        "movements.html",
        products=products_list,
        warehouses=warehouses_list,
        movements=history,
        show_archived=show_archived,
        query=query,
        type_filter=type_filter,
    )


@app.route("/movements/<string:token>/archive", methods=["POST"])
@roles_required("admin")
def archive_movement(token):
    if not is_valid_token(token):
        flash("Invalid movement link.")
        return redirect(url_for("movements"))
    conn = get_db()
    row = conn.execute("SELECT id, is_archived FROM movements WHERE public_token = ?", (token,)).fetchone()
    if row:
        new_val = 0 if row["is_archived"] else 1
        conn.execute("UPDATE movements SET is_archived = ? WHERE id = ?", (new_val, row["id"]))
        conn.commit()
        flash("Movement archived." if new_val else "Movement unarchived.")
    conn.close()
    return redirect(url_for("movements"))


@app.route("/movements/<string:token>/delete", methods=["POST"])
@roles_required("admin")
def delete_movement(token):
    if not is_valid_token(token):
        flash("Invalid movement link.")
        return redirect(url_for("movements"))
    conn = get_db()
    conn.execute("DELETE FROM movements WHERE public_token = ?", (token,))
    conn.commit()
    conn.close()
    flash("Movement deleted permanently.")
    return redirect(url_for("movements"))


# --- HARDENED FALLBACKS & ERROR HANDLERS ---

@app.errorhandler(404)
def page_not_found(_err):
    flash("Page not found.")
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))


@app.errorhandler(405)
def method_not_allowed(_err):
    flash("Invalid request method.")
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))


@app.errorhandler(500)
def internal_error(_err):
    flash("Something went wrong. Please try again.")
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))


@app.route("/<path:unknown_path>")
def catch_all(unknown_path):
    flash("Page not found.")
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", port=5000)
