
from flask import Flask, render_template, session, redirect, url_for
from config import Config
from database.db import get_db_connection

# Import application modules
from routes.auth import auth_bp
from routes.clients import clients_bp
from routes.products import products_bp
from routes.services import services_bp
from routes.payments import payments_bp

app = Flask(__name__)
app.config.from_object(Config)

# Register application modules
app.register_blueprint(auth_bp)
app.register_blueprint(clients_bp)
app.register_blueprint(products_bp)
app.register_blueprint(services_bp)
app.register_blueprint(payments_bp)


@app.route("/")
def home():
    if session.get("admin_id"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("auth.login"))


@app.route("/dashboard")
def dashboard():
    if not session.get("admin_id"):
        return redirect(url_for("auth.login"))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:
        cursor.execute("""

SELECT
    COALESCE(SUM(
        CASE WHEN status = 'success'
        THEN amount ELSE 0 END
    ), 0) AS total_collections,

    SUM(CASE
        WHEN status = 'success' THEN 1 ELSE 0
    END) AS successful_payments,

    SUM(CASE
        WHEN status = 'initiated' THEN 1 ELSE 0
    END) AS initiated_payments,

    SUM(CASE
        WHEN status = 'pending' THEN 1 ELSE 0
    END) AS pending_payments,

    SUM(CASE
        WHEN status = 'failed' THEN 1 ELSE 0
    END) AS failed_payments,

    SUM(CASE
        WHEN status = 'cancelled' THEN 1 ELSE 0
    END) AS cancelled_payments

FROM payments

        """)

        stats = cursor.fetchone()

    finally:
        cursor.close()
        connection.close()

    return render_template(
        "dashboard.html",
        admin_name=session.get("admin_name"),
        stats=stats
    )


@app.route("/health")
def health():
    return {
        "status": "success",
        "application": "CLIENT PAYMENT SYSTEM"
    }


if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )
