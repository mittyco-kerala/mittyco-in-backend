"""Delhivery One B2C API boundary. Credentials never leave the server."""

import json
import logging
import re
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .models import Order


logger = logging.getLogger(__name__)
PIN_RE = re.compile(r"^[1-9]\d{5}$")
PHONE_RE = re.compile(r"\D")


class DelhiveryError(RuntimeError):
    pass


def _config():
    if not settings.DELHIVERY_ENABLED:
        raise DelhiveryError("Delhivery integration is disabled.")
    if not settings.DELHIVERY_API_TOKEN or not settings.DELHIVERY_PICKUP_LOCATION:
        raise DelhiveryError("Delhivery token and pickup location must be configured on the server.")
    if settings.DELHIVERY_BASE_URL not in {
        "https://track.delhivery.com",
        "https://staging-express.delhivery.com",
    }:
        raise DelhiveryError("Invalid Delhivery API host.")


def _request(method, path, *, params=None, data=None):
    _config()
    try:
        response = requests.request(
            method,
            f"{settings.DELHIVERY_BASE_URL}{path}",
            headers={
                "Authorization": f"Token {settings.DELHIVERY_API_TOKEN}",
                "Accept": "application/json",
            },
            params=params,
            data=data,
            timeout=settings.DELHIVERY_TIMEOUT,
            allow_redirects=False,
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as error:
        # Do not log request headers or response bodies: they can contain secrets or PII.
        raise DelhiveryError("Delhivery is unavailable or returned an invalid response.") from error
    return payload


def _pin(value):
    pin = str(value or "").strip()
    if not PIN_RE.fullmatch(pin):
        raise DelhiveryError("A valid six-digit Indian delivery PIN is required.")
    return pin


def validate_recipient(address):
    if not address:
        raise DelhiveryError("Delivery address is missing.")
    if str(address.country or "").strip().casefold() not in {"india", "in"}:
        raise DelhiveryError("Delhivery B2C delivery requires an Indian address.")
    if not all(str(getattr(address, field, "") or "").strip() for field in ("full_name", "address_line", "city")):
        raise DelhiveryError("Customer delivery name, street, and city are required.")
    phone = PHONE_RE.sub("", str(address.phone or ""))
    if len(phone) == 12 and phone.startswith("91"):
        phone = phone[2:]
    if len(phone) != 10:
        raise DelhiveryError("Customer delivery phone must have 10 digits.")
    _pin(address.postal_code)
    return phone


def check_serviceability(pincode):
    pin = _pin(pincode)
    cache_key = f"delhivery:{settings.DELHIVERY_BASE_URL}:prepaid-pin:{pin}"
    cached = cache.get(cache_key)
    if cached is not None:
        if cached:
            return cached
        raise DelhiveryError("Delhivery prepaid delivery is unavailable for this PIN.")
    payload = _request(
        "GET", "/c/api/pin-codes/json/", params={"filter_codes": pin}
    )
    rows = payload.get("delivery_codes") if isinstance(payload, dict) else None
    for row in rows if isinstance(rows, list) else []:
        code = row.get("postal_code") if isinstance(row, dict) else None
        if not isinstance(code, dict) or str(code.get("pin")) != pin:
            continue
        if str(code.get("remarks") or "").strip():
            break
        if str(code.get("pre_paid") or "").upper() == "Y":
            cache.set(cache_key, code, 300)
            return code
    cache.set(cache_key, {}, 60)
    raise DelhiveryError("Delhivery prepaid delivery is unavailable for this PIN.")


def shipping_quote(*, origin_pin, destination_pin, weight_grams):
    origin_pin, destination_pin = _pin(origin_pin), _pin(destination_pin)
    weight_grams = int(weight_grams)
    if weight_grams < 1:
        raise DelhiveryError("Packed parcel weight is required.")
    check_serviceability(destination_pin)
    mode = settings.DELHIVERY_SHIPPING_MODE
    if mode not in {"S", "E"}:
        raise DelhiveryError("DELHIVERY_SHIPPING_MODE must be S or E.")
    cache_key = f"delhivery:{settings.DELHIVERY_BASE_URL}:rate:{mode}:{origin_pin}:{destination_pin}:{weight_grams}"
    cached_quote = cache.get(cache_key)
    if cached_quote:
        return cached_quote
    payload = _request(
        "GET",
        "/api/kinko/v1/invoice/charges/.json",
        params={
            "md": mode,
            "cgm": weight_grams,
            "o_pin": origin_pin,
            "d_pin": destination_pin,
            "ss": "Delivered",
            "pt": "Pre-paid",
        },
    )
    record = payload[0] if isinstance(payload, list) and payload else payload
    if not isinstance(record, dict):
        raise DelhiveryError("Delhivery did not return a shipping charge.")
    try:
        amount = Decimal(str(record["total_amount"]))
    except (KeyError, InvalidOperation, TypeError, ValueError) as error:
        raise DelhiveryError("Delhivery did not return a valid shipping charge.") from error
    if not amount.is_finite() or amount <= 0:
        raise DelhiveryError("Delhivery returned no payable shipping charge.")
    quote = {
        "amount": str(amount.quantize(Decimal("0.01"))),
        "base_amount": str(amount.quantize(Decimal("0.01"))),
        "weight_grams": weight_grams,
        "service": "Delhivery",
        "tariff_source": "delhivery_api",
        "origin_pincode": origin_pin,
        "destination_pincode": destination_pin,
        "fulfillment_provider": "delhivery",
        "free_delivery": False,
    }
    cache.set(cache_key, quote, 300)
    return quote


def _manifest_payload(order):
    address = order.address
    phone = validate_recipient(address)
    quote = order.shipping_quote if isinstance(order.shipping_quote, dict) else {}
    weight = int(quote.get("weight_grams") or 0)
    if weight < 1:
        raise DelhiveryError("Packed parcel weight is missing from this order.")
    products = ", ".join(
        f"{item.product.name} x{item.quantity}" for item in order.items.select_related("product")
    )[:240]
    return {
        "pickup_location": {"name": settings.DELHIVERY_PICKUP_LOCATION},
        "shipments": [{
            "order": f"MITTYCO-{order.pk}",
            "name": str(address.full_name or "").strip(),
            "phone": phone,
            "add": str(address.address_line or "").strip(),
            "city": str(address.city or "").strip(),
            "pin": _pin(address.postal_code),
            "country": "India",
            "payment_mode": "Prepaid",
            "cod_amount": "0",
            "total_amount": str(order.total_amount),
            "products_desc": products,
            "quantity": str(sum(item.quantity for item in order.items.all())),
            "weight": str(weight),
            "shipping_mode": "Surface" if settings.DELHIVERY_SHIPPING_MODE == "S" else "Express",
        }],
    }


def _waybill_from_manifest(payload):
    if not isinstance(payload, dict):
        return ""
    if payload.get("success") is False:
        return ""
    packages = payload.get("packages")
    if not isinstance(packages, list) or not packages:
        return ""
    package = packages[0]
    if not isinstance(package, dict) or package.get("serviceable") is False:
        return ""
    return str(package.get("waybill") or "").strip()


def book_order(order_id):
    if not settings.DELHIVERY_LIVE_BOOKING_ENABLED:
        raise DelhiveryError("Delhivery live booking is disabled.")
    _config()
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.fulfillment_provider != "delhivery" or order.payment_status != "Paid" or order.status == "Cancelled":
            raise DelhiveryError("This paid order is not assigned to Delhivery.")
        if order.delhivery_waybill:
            return order.delhivery_waybill
        if order.delhivery_booking_status in {"Booking", "Needs review"}:
            raise DelhiveryError("Previous booking may have succeeded. Reconcile in Delhivery One before retrying.")
        payload = _manifest_payload(order)
        order.delhivery_booking_status = "Booking"
        order.delhivery_last_error = ""
        order.save(update_fields=("delhivery_booking_status", "delhivery_last_error", "updated_at"))
    try:
        response = _request(
            "POST",
            "/api/cmu/create.json",
            data={"format": "json", "data": json.dumps(payload)},
        )
        waybill = _waybill_from_manifest(response)
        if not waybill:
            raise DelhiveryError("Delhivery did not confirm an AWB. Check the order in Delhivery One.")
    except DelhiveryError as error:
        Order.objects.filter(pk=order_id, delhivery_booking_status="Booking").update(
            delhivery_booking_status="Needs review", delhivery_last_error=str(error)[:500]
        )
        raise
    Order.objects.filter(pk=order_id, delhivery_booking_status="Booking").update(
        delhivery_waybill=waybill,
        delhivery_booking_status="Booked",
        delhivery_booked_at=timezone.now(),
        delhivery_last_error="",
    )
    return waybill


def refresh_tracking(order_id):
    order = Order.objects.get(pk=order_id)
    if order.fulfillment_provider != "delhivery" or not order.delhivery_waybill:
        raise DelhiveryError("This order has no Delhivery AWB.")
    payload = _request(
        "GET", "/api/v1/packages/json/", params={"waybill": order.delhivery_waybill}
    )
    rows = payload.get("ShipmentData") if isinstance(payload, dict) else None
    shipment = rows[0].get("Shipment") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else None
    if not isinstance(shipment, dict):
        raise DelhiveryError("Delhivery has no tracking data for this AWB yet.")
    status = shipment.get("Status") or {}
    scans = shipment.get("Scans") or []
    tracking_status = str(status.get("Status") or "").strip()[:100] if isinstance(status, dict) else ""
    events = []
    for scan in scans if isinstance(scans, list) else []:
        detail = scan.get("ScanDetail") if isinstance(scan, dict) else None
        if isinstance(detail, dict):
            events.append({
                "event": str(detail.get("Scan") or "")[:120],
                "date": str(detail.get("ScanDateTime") or "")[:40],
                "office": str(detail.get("ScannedLocation") or "")[:100],
            })
    events.sort(key=lambda event: event["date"], reverse=True)
    updates = {
        "delhivery_tracking_status": tracking_status,
        "delhivery_tracking_events": events[:100],
        "delhivery_tracking_last_synced_at": timezone.now(),
        "delhivery_last_error": "",
    }
    if order.status != "Cancelled":
        normalized = tracking_status.casefold()
        if normalized == "delivered":
            updates["status"] = "Delivered"
        elif normalized in {"in transit", "out for delivery", "dispatched", "shipped"}:
            updates["status"] = "Shipped"
    Order.objects.filter(pk=order_id).update(**updates)
    return tracking_status


def get_label_url(order_id):
    order = Order.objects.get(pk=order_id)
    if order.fulfillment_provider != "delhivery" or not order.delhivery_waybill:
        raise DelhiveryError("This order has no Delhivery AWB.")
    payload = _request(
        "GET", "/api/p/packing_slip",
        params={"wbns": order.delhivery_waybill, "pdf": "true", "pdf_size": "4R"},
    )
    # Delhivery returns a PDF link, not the PDF bytes. Its response shape can
    # vary by account; inspect common link fields without returning label data.
    candidates = []
    if isinstance(payload, dict):
        for key in ("pdf_url", "pdf_link", "pdf_links", "url", "link"):
            candidates.append(payload.get(key))
        for row in payload.get("packages") or []:
            if isinstance(row, dict):
                for key in ("pdf_url", "pdf_link", "pdf_links", "url", "link"):
                    candidates.append(row.get(key))
    for candidate in candidates:
        values = candidate if isinstance(candidate, list) else [candidate]
        for value in values:
            if isinstance(value, str) and value.startswith("https://"):
                return value
    raise DelhiveryError("Delhivery label is not available yet. Download it from Delhivery One.")
