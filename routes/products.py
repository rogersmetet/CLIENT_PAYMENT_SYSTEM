
from flask import Blueprint, render_template, request, redirect, url_for, session, flash
from database.db import get_db_connection

products_bp = Blueprint("products", __name__, url_prefix="/products")


@products_bp.route("/")
def index():
    if not session.get("admin_id"):
        return redirect(url_for("auth.login"))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT id, product_name, sku, description, price,
                   is_active, created_at
            FROM products
            ORDER BY id DESC
        """)
        products = cursor.fetchall()

    finally:
        cursor.close()
        connection.close()

    return render_template("products.html", products=products)


@products_bp.route("/add", methods=["GET", "POST"])
def add():
    if not session.get("admin_id"):
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        product_name = request.form.get("product_name", "").strip()
        sku = request.form.get("sku", "").strip()
        description = request.form.get("description", "").strip()
        price_text = request.form.get("price", "").strip()

        if not product_name or not price_text:
            flash("Product name and price are required.", "error")
            return redirect(url_for("products.add"))

        try:
            price = float(price_text)
            if price <= 0:
                raise ValueError
        except ValueError:
            flash("Enter a valid price greater than zero.", "error")
            return redirect(url_for("products.add"))

        connection = get_db_connection()
        cursor = connection.cursor()

        try:
            cursor.execute("""
                INSERT INTO products
                (product_name, sku, description, price)
                VALUES (%s, %s, %s, %s)
            """, (
                product_name,
                sku or None,
                description or None,
                price
            ))

            connection.commit()
            flash("Product registered successfully.", "success")

        except Exception:
            connection.rollback()
            flash("Unable to register product. Check whether the SKU already exists.", "error")
            raise

        finally:
            cursor.close()
            connection.close()

        return redirect(url_for("products.index"))

    return render_template("add_product.html")
