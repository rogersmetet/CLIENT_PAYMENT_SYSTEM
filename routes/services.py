
from flask import Blueprint, render_template, request, redirect, url_for, session, flash
from database.db import get_db_connection

services_bp = Blueprint("services", __name__, url_prefix="/services")


@services_bp.route("/")
def index():
    if not session.get("admin_id"):
        return redirect(url_for("auth.login"))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT id, service_name, service_code, description,
                   price, is_active, created_at
            FROM services
            ORDER BY id DESC
        """)
        services = cursor.fetchall()

    finally:
        cursor.close()
        connection.close()

    return render_template("services.html", services=services)


@services_bp.route("/add", methods=["GET", "POST"])
def add():
    if not session.get("admin_id"):
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        service_name = request.form.get("service_name", "").strip()
        service_code = request.form.get("service_code", "").strip()
        description = request.form.get("description", "").strip()
        price_text = request.form.get("price", "").strip()

        if not service_name or not price_text:
            flash("Service name and price are required.", "error")
            return redirect(url_for("services.add"))

        try:
            price = float(price_text)
            if price <= 0:
                raise ValueError
        except ValueError:
            flash("Enter a valid price greater than zero.", "error")
            return redirect(url_for("services.add"))

        connection = get_db_connection()
        cursor = connection.cursor()

        try:
            cursor.execute("""
                INSERT INTO services
                (service_name, service_code, description, price)
                VALUES (%s, %s, %s, %s)
            """, (
                service_name,
                service_code or None,
                description or None,
                price
            ))

            connection.commit()
            flash("Service registered successfully.", "success")

        except Exception:
            connection.rollback()
            flash("Unable to register service. Check whether the service code already exists.", "error")
            raise

        finally:
            cursor.close()
            connection.close()

        return redirect(url_for("services.index"))

    return render_template("add_service.html")
