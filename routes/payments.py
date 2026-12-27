
import json
import os
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    jsonify,
    current_app
)

from database.db import get_db_connection
from services.mpesa import stk_push, normalize_phone


payments_bp = Blueprint(
    "payments",
    __name__,
    url_prefix="/payments"
)


def close_database(cursor=None, connection=None):
    """Safely close database resources."""
    if cursor:
        try:
            cursor.close()
        except Exception:
            pass

    if connection:
        try:
            connection.close()
        except Exception:
            pass


@payments_bp.route("/new", methods=["GET", "POST"])
def new_payment():

    if not session.get("admin_id"):
        return redirect(url_for("auth.login"))

    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if request.method == "POST":

            client_id = request.form.get("client_id")
            item_type = request.form.get("item_type")
            item_id = request.form.get("item_id")
            phone = request.form.get("phone", "").strip()

            if not all([client_id, item_type, item_id, phone]):
                flash("Please complete all required fields.", "error")
                return redirect(url_for("payments.new_payment"))

            if item_type not in ("product", "service", "other"):
                flash("Invalid payment item type.", "error")
                return redirect(url_for("payments.new_payment"))

            try:
                client_id = int(client_id)
                item_id = int(item_id)
                phone = normalize_phone(phone)

            except (ValueError, TypeError):
                flash("Invalid client, item or phone number.", "error")
                return redirect(url_for("payments.new_payment"))

            cursor.execute(
                "SELECT id FROM clients WHERE id = %s",
                (client_id,)
            )

            client = cursor.fetchone()

            if not client:
                flash("Selected client does not exist.", "error")
                return redirect(url_for("payments.new_payment"))

            if item_type == "product":

                cursor.execute("""
                    SELECT product_name AS item_name, price
                    FROM products
                    WHERE id = %s AND is_active = 1
                """, (item_id,))

            elif item_type == "service":

                cursor.execute("""
                    SELECT service_name AS item_name, price
                    FROM services
                    WHERE id = %s AND is_active = 1
                """, (item_id,))

            else:
                flash(
                    "Other payments require a separate amount-entry workflow.",
                    "error"
                )
                return redirect(url_for("payments.new_payment"))

            item = cursor.fetchone()

            if not item:
                flash(
                    "Selected product or service is unavailable.",
                    "error"
                )
                return redirect(url_for("payments.new_payment"))

            try:
                amount = Decimal(str(item["price"]))

            except (InvalidOperation, TypeError, ValueError):
                flash("Invalid payment amount.", "error")
                return redirect(url_for("payments.new_payment"))

            if (
                not amount.is_finite()
                or amount < 1
                or amount != amount.to_integral_value()
            ):
                flash(
                    "M-Pesa STK Push requires a whole-number amount "
                    "of at least KES 1.",
                    "error"
                )
                return redirect(url_for("payments.new_payment"))

            callback_url = os.getenv("MPESA_CALLBACK_URL", "")

            if not callback_url.startswith("https://"):
                flash(
                    "Configure the public HTTPS M-Pesa callback URL first.",
                    "error"
                )
                return redirect(url_for("payments.new_payment"))

            payment_reference = (
                "PAY-" + uuid.uuid4().hex[:12].upper()
            )

            # Create the payment record first.
            try:
                cursor.execute("""
                    INSERT INTO payments (
                        payment_reference,
                        client_id,
                        item_type,
                        item_id,
                        description,
                        amount,
                        currency,
                        phone_number,
                        payment_method,
                        status,
                        created_by
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s,
                        'KES', %s, 'MPESA', 'initiated', %s
                    )
                """, (
                    payment_reference,
                    client_id,
                    item_type,
                    item_id,
                    item["item_name"],
                    amount,
                    phone,
                    session["admin_id"]
                ))

                payment_id = cursor.lastrowid

                # Create the M-Pesa transaction record before
                # contacting Safaricom.
                cursor.execute("""
                    INSERT INTO mpesa_transactions (
                        payment_id,
                        phone_number,
                        amount
                    )
                    VALUES (%s, %s, %s)
                """, (
                    payment_id,
                    phone,
                    amount
                ))

                connection.commit()

            except Exception:
                connection.rollback()
                raise

            # Send the STK Push request.
            try:
                result = stk_push(
                    phone=phone,
                    amount=amount,
                    account_reference=payment_reference,
                    description=item["item_name"]
                )

                if not isinstance(result, dict):
                    raise ValueError(
                        "Unexpected response from Safaricom."
                    )

                response_code = str(result.get("ResponseCode", ""))

                if response_code != "0":

                    response_description = result.get(
                        "ResponseDescription",
                        result.get(
                            "errorMessage",
                            "Safaricom rejected the STK request."
                        )
                    )

                    cursor.execute("""
                        UPDATE payments
                        SET status = 'failed'
                        WHERE id = %s
                          AND status = 'initiated'
                    """, (payment_id,))

                    cursor.execute("""
                        UPDATE mpesa_transactions
                        SET result_code = %s,
                            result_description = %s
                        WHERE payment_id = %s
                    """, (
                        response_code[:20],
                        str(response_description),
                        payment_id
                    ))

                    connection.commit()

                    flash(
                        f"Safaricom rejected the request: "
                        f"{response_description}",
                        "error"
                    )

                    return redirect(url_for("payments.new_payment"))

                checkout_id = result.get("CheckoutRequestID")
                merchant_id = result.get("MerchantRequestID")

                if not checkout_id or not merchant_id:
                    current_app.logger.error(
                        "Safaricom accepted a request but returned "
                        "incomplete transaction identifiers. "
                        "Payment reference: %s",
                        payment_reference
                    )

                    flash(
                        "Safaricom response is incomplete. "
                        "The payment has been recorded for investigation. "
                        "Do not retry yet.",
                        "error"
                    )

                    return redirect(url_for("payments.new_payment"))

                cursor.execute("""
                    UPDATE mpesa_transactions
                    SET merchant_request_id = %s,
                        checkout_request_id = %s
                    WHERE payment_id = %s
                """, (
                    merchant_id,
                    checkout_id,
                    payment_id
                ))

                cursor.execute("""
                    UPDATE payments
                    SET status = 'pending'
                    WHERE id = %s
                      AND status = 'initiated'
                """, (payment_id,))

                connection.commit()

                current_app.logger.info(
                    "STK Push accepted. Reference: %s, Checkout ID: %s",
                    payment_reference,
                    checkout_id
                )

                flash(
                    f"STK Push sent successfully. "
                    f"Payment reference: {payment_reference}",
                    "success"
                )

                return redirect(url_for("payments.new_payment"))

            except Exception as error:

                # A timeout or connection error does not prove
                # Safaricom rejected the request.
                try:
                    connection.rollback()
                except Exception:
                    pass

                current_app.logger.exception(
                    "M-Pesa STK request could not be confirmed. "
                    "Payment reference: %s",
                    payment_reference
                )

                try:
                    cursor.execute("""
                        UPDATE mpesa_transactions
                        SET result_description = %s
                        WHERE payment_id = %s
                    """, (
                        f"STK confirmation uncertain: "
                        f"{type(error).__name__}: {str(error)[:1500]}",
                        payment_id
                    ))

                    connection.commit()

                except Exception:
                    connection.rollback()
                    current_app.logger.exception(
                        "Could not save the STK error information."
                    )

                flash(
                    "M-Pesa request could not be confirmed. "
                    "Check the Flask CMD window and Safaricom "
                    "transaction status before retrying.",
                    "error"
                )

                return redirect(url_for("payments.new_payment"))

        # Load payment form data.
        cursor.execute("""
            SELECT id, full_name, phone
            FROM clients
            ORDER BY full_name
        """)

        clients = cursor.fetchall()

        cursor.execute("""
            SELECT id, product_name AS item_name, price
            FROM products
            WHERE is_active = 1
            ORDER BY product_name
        """)

        products = cursor.fetchall()

        cursor.execute("""
            SELECT id, service_name AS item_name, price
            FROM services
            WHERE is_active = 1
            ORDER BY service_name
        """)

        services = cursor.fetchall()

        return render_template(
            "new_payment.html",
            clients=clients,
            products=products,
            services=services
        )

    except Exception:
        if connection:
            connection.rollback()

        current_app.logger.exception(
            "Error loading or processing the payment page."
        )

        raise

    finally:
        close_database(cursor, connection)


@payments_bp.route("/callback", methods=["POST"])
def mpesa_callback():

    acknowledgement = {
        "ResultCode": 0,
        "ResultDesc": "Accepted"
    }

    connection = None
    cursor = None

    try:
        payload = request.get_json(silent=True) or {}

        callback = (
            payload.get("Body", {})
            .get("stkCallback", {})
        )

        checkout_id = callback.get("CheckoutRequestID")
        result_code = callback.get("ResultCode")
        result_description = callback.get("ResultDesc", "")

        if not checkout_id or result_code is None:
            current_app.logger.warning(
                "Invalid M-Pesa callback received."
            )

            return jsonify(acknowledgement), 200

        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute("""
            SELECT
                mt.id AS transaction_id,
                mt.payment_id,
                mt.amount AS transaction_amount,
                mt.phone_number AS transaction_phone,
                p.amount AS payment_amount,
                p.phone_number AS payment_phone,
                p.status AS payment_status
            FROM mpesa_transactions mt
            INNER JOIN payments p
                ON p.id = mt.payment_id
            WHERE mt.checkout_request_id = %s
            FOR UPDATE
        """, (checkout_id,))

        transaction = cursor.fetchone()

        if not transaction:
            current_app.logger.warning(
                "Callback received for unknown CheckoutRequestID: %s",
                checkout_id
            )

            return jsonify(acknowledgement), 200

        # Do not process a transaction that has already been finalized.
        if transaction["payment_status"] in (
            "success",
            "failed",
            "cancelled"
        ):
            connection.commit()
            return jsonify(acknowledgement), 200

        result_code = str(result_code)

        callback_metadata = (
            callback.get("CallbackMetadata", {}).get("Item", [])
        )

        metadata = {
            item.get("Name"): item.get("Value")
            for item in callback_metadata
            if isinstance(item, dict) and item.get("Name")
        }

        saved_payload = json.dumps(payload)

        if result_code == "0":

            receipt_number = metadata.get("MpesaReceiptNumber")
            callback_amount = metadata.get("Amount")
            callback_phone = metadata.get("PhoneNumber")
            transaction_date = metadata.get("TransactionDate")

            if not all([
                receipt_number,
                callback_amount is not None,
                callback_phone is not None
            ]):
                raise ValueError(
                    "Successful callback is missing payment metadata."
                )

            received_amount = Decimal(str(callback_amount))
            saved_amount = Decimal(
                str(transaction["payment_amount"])
            )

            received_phone = normalize_phone(callback_phone)
            saved_phone = normalize_phone(
                transaction["payment_phone"]
            )

            if received_amount != saved_amount:
                raise ValueError(
                    "Callback amount does not match payment amount."
                )

            if received_phone != saved_phone:
                raise ValueError(
                    "Callback phone does not match payment phone."
                )

            parsed_date = None

            if transaction_date:
                try:
                    parsed_date = datetime.strptime(
                        str(transaction_date),
                        "%Y%m%d%H%M%S"
                    )
                except ValueError:
                    current_app.logger.warning(
                        "Invalid transaction date in callback."
                    )

            # Save the confirmed M-Pesa transaction.
            cursor.execute("""
                UPDATE mpesa_transactions
                SET result_code = %s,
                    result_description = %s,
                    mpesa_receipt_number = %s,
                    transaction_date = %s,
                    callback_payload = %s
                WHERE id = %s
            """, (
                result_code,
                result_description,
                str(receipt_number),
                parsed_date,
                saved_payload,
                transaction["transaction_id"]
            ))

            cursor.execute("""
                UPDATE payments
                SET status = 'success'
                WHERE id = %s
                  AND status IN ('initiated', 'pending')
            """, (transaction["payment_id"],))

            # Create a receipt only if one does not already exist.
            cursor.execute("""
                SELECT id
                FROM receipts
                WHERE payment_id = %s
                LIMIT 1
            """, (transaction["payment_id"],))

            existing_receipt = cursor.fetchone()

            if not existing_receipt:

                receipt_id = (
                    "RCT-" + uuid.uuid4().hex[:12].upper()
                )

                cursor.execute("""
                    INSERT INTO receipts (
                        receipt_number,
                        payment_id
                    )
                    VALUES (%s, %s)
                """, (
                    receipt_id,
                    transaction["payment_id"]
                ))

        else:

            # Safaricom reported an unsuccessful payment.
            cursor.execute("""
                UPDATE mpesa_transactions
                SET result_code = %s,
                    result_description = %s,
                    callback_payload = %s
                WHERE id = %s
            """, (
                result_code,
                result_description,
                saved_payload,
                transaction["transaction_id"]
            ))

            cursor.execute("""
                UPDATE payments
                SET status = 'failed'
                WHERE id = %s
                  AND status IN ('initiated', 'pending')
            """, (transaction["payment_id"],))

        connection.commit()

        current_app.logger.info(
            "M-Pesa callback processed. Checkout ID: %s, Result: %s",
            checkout_id,
            result_code
        )

    except Exception:

        if connection:
            connection.rollback()

        current_app.logger.exception(
            "Error processing M-Pesa callback."
        )

    finally:
        close_database(cursor, connection)

    return jsonify(acknowledgement), 200
