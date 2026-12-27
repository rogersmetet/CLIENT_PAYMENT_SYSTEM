
import os
import re
import base64
import requests

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from requests.auth import HTTPBasicAuth

load_dotenv()

MPESA_ENV = os.getenv("MPESA_ENV", "sandbox").lower()

if MPESA_ENV not in ("sandbox", "production"):
    raise ValueError("MPESA_ENV must be sandbox or production.")

BASE_URL = (
    "https://sandbox.safaricom.co.ke"
    if MPESA_ENV == "sandbox"
    else "https://api.safaricom.co.ke"
)


def get_access_token():
    consumer_key = os.getenv("MPESA_CONSUMER_KEY")
    consumer_secret = os.getenv("MPESA_CONSUMER_SECRET")

    if not consumer_key or not consumer_secret:
        raise ValueError("Missing M-Pesa API credentials.")

    url = f"{BASE_URL}/oauth/v1/generate?grant_type=client_credentials"

    response = requests.get(
        url,
        auth=HTTPBasicAuth(consumer_key, consumer_secret),
        timeout=30
    )

    response.raise_for_status()

    data = response.json()

    if not data.get("access_token"):
        raise RuntimeError("Safaricom access token was not returned.")

    return data["access_token"]


def normalize_phone(phone):
    phone = re.sub(r"\D", "", str(phone))

    if len(phone) == 10 and phone.startswith("0"):
        phone = "254" + phone[1:]

    elif len(phone) == 9 and phone[0] in ("7", "1"):
        phone = "254" + phone

    if not re.fullmatch(r"254[17]\d{8}", phone):
        raise ValueError("Invalid Kenyan M-Pesa phone number.")

    return phone


def generate_timestamp():
    return datetime.now(
        ZoneInfo("Africa/Nairobi")
    ).strftime("%Y%m%d%H%M%S")


def generate_password(shortcode, passkey, timestamp):
    raw = f"{shortcode}{passkey}{timestamp}"

    return base64.b64encode(
        raw.encode("utf-8")
    ).decode("utf-8")


def get_mpesa_configuration():
    shortcode = os.getenv("MPESA_SHORTCODE")
    passkey = os.getenv("MPESA_PASSKEY")

    if not shortcode or not passkey:
        raise ValueError("Missing M-Pesa shortcode or passkey.")

    transaction_type = os.getenv(
        "MPESA_TRANSACTION_TYPE",
        "CustomerPayBillOnline"
    ).strip()

    if transaction_type == "CustomerBuyGoodsOnline":
        party_b = os.getenv("MPESA_TILL_NUMBER")

        if not party_b:
            raise ValueError(
                "MPESA_TILL_NUMBER is required for Buy Goods."
            )

    elif transaction_type == "CustomerPayBillOnline":
        party_b = shortcode

    else:
        raise ValueError("Unsupported M-Pesa transaction type.")

    return shortcode, passkey, transaction_type, party_b


def stk_push(phone, amount, account_reference, description):

    shortcode, passkey, transaction_type, party_b = (
        get_mpesa_configuration()
    )

    callback_url = os.getenv("MPESA_CALLBACK_URL")

    if not callback_url or not callback_url.startswith("https://"):
        raise ValueError(
            "Configure a public HTTPS callback URL before STK Push."
        )

    phone = normalize_phone(phone)

    try:
        amount = Decimal(str(amount))
    except Exception as error:
        raise ValueError("Invalid payment amount.") from error

    if (
        not amount.is_finite()
        or amount < 1
        or amount != amount.to_integral_value()
    ):
        raise ValueError(
            "Amount must be a whole number of at least KES 1."
        )

    amount = int(amount)

    timestamp = generate_timestamp()

    password = generate_password(
        shortcode,
        passkey,
        timestamp
    )

    access_token = get_access_token()

    url = f"{BASE_URL}/mpesa/stkpush/v1/processrequest"

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json"
    }

    payload = {
        "BusinessShortCode": shortcode,
        "Password": password,
        "Timestamp": timestamp,
        "TransactionType": transaction_type,
        "Amount": amount,
        "PartyA": phone,
        "PartyB": party_b,
        "PhoneNumber": phone,
        "CallBackURL": callback_url,
        "AccountReference": str(account_reference)[:12],
        "TransactionDesc": str(description)[:13]
    }

    response = requests.post(
        url,
        json=payload,
        headers=headers,
        timeout=30
    )

    try:
        response_data = response.json()
    except ValueError:
        response_data = {"error": response.text[:1000]}

    if not response.ok:
        raise RuntimeError(
            f"Safaricom HTTP {response.status_code}: {response_data}"
        )

    return response_data


def stk_push_query(checkout_request_id):

    if not checkout_request_id:
        raise ValueError("CheckoutRequestID is required.")

    shortcode = os.getenv("MPESA_SHORTCODE")
    passkey = os.getenv("MPESA_PASSKEY")

    if not shortcode or not passkey:
        raise ValueError("Missing M-Pesa shortcode or passkey.")

    timestamp = generate_timestamp()

    password = generate_password(
        shortcode,
        passkey,
        timestamp
    )

    access_token = get_access_token()

    url = f"{BASE_URL}/mpesa/stkpushquery/v1/query"

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json"
    }

    payload = {
        "BusinessShortCode": shortcode,
        "Password": password,
        "Timestamp": timestamp,
        "CheckoutRequestID": str(checkout_request_id).strip()
    }

    response = requests.post(
        url,
        json=payload,
        headers=headers,
        timeout=30
    )

    try:
        response_data = response.json()
    except ValueError:
        response_data = {"error": response.text[:1000]}

    if not response.ok:
        raise RuntimeError(
            f"Safaricom STK Query HTTP "
            f"{response.status_code}: {response_data}"
        )

    return response_data
