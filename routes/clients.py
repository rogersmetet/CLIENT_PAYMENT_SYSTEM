
from flask import Blueprint, render_template, request, redirect, url_for, session, flash
from database.db import get_db_connection

clients_bp = Blueprint("clients", __name__, url_prefix="/clients")


@clients_bp.route("/")
def index():
    if not session.get("admin_id"):
        return redirect(url_for("auth.login"))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT id, full_name, phone, email, address, created_at
            FROM clients
            ORDER BY id DESC
        """)
        clients = cursor.fetchall()

    finally:
        cursor.close()
        connection.close()

    return render_template("clients.html", clients=clients)


@clients_bp.route("/add", methods=["GET", "POST"])
def add():
    if not session.get("admin_id"):
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip()
        address = request.form.get("address", "").strip()

        if not full_name or not phone:
            flash("Full name and phone number are required.", "error")
            return redirect(url_for("clients.add"))

        connection = get_db_connection()
        cursor = connection.cursor()

        try:
            cursor.execute("""
                INSERT INTO clients
                (full_name, phone, email, address)
                VALUES (%s, %s, %s, %s)
            """, (
                full_name,
                phone,
                email or None,
                address or None
            ))

            connection.commit()
            flash("Client registered successfully.", "success")

        except Exception:
            connection.rollback()
            flash("Unable to register client. Please try again.", "error")
            raise

        finally:
            cursor.close()
            connection.close()

        return redirect(url_for("clients.index"))

    return render_template("add_client.html")
