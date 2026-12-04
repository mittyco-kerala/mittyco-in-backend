"""Customer email notifications sent through the configured SMTP provider.

Mailtrap Sandbox can be selected through ``EMAIL_PROVIDER=mailtrap`` while
developing.  The helpers in this module deliberately do not include private
welcome-bonus assignment codes in email content.
"""

import logging
from decimal import Decimal, InvalidOperation
from html import escape

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from .models import Invoice, Order, ProductVariant, User, WelcomeBonusAssignment


logger = logging.getLogger(__name__)


def _money(value):
    try:
        return Decimal(str(value or "0.00")).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _site_url():
    return str(getattr(settings, "SITE_URL", "") or "").rstrip("/")


def _format_money(value):
    return f"₹{_money(value):,.2f}"


def _discount_text(bonus):
    if bonus.get("discount_type") == "FIXED":
        return f"₹{_money(bonus.get('fixed_amount')):,.2f} off"
    percentage = bonus.get("discount_percentage")
    return f"{percentage}% off" if percentage is not None else "special savings"


def _content(subject, text_body, html_body):
    return {"subject": subject, "text": text_body, "html": html_body}


def _branded_html(*, site_url, eyebrow, headline, body_html):
    """Wrap customer messages in Mittyco's email-safe brand layout."""

    base_url = str(site_url or "").rstrip("/")
    safe_site_url = escape(base_url or "#", quote=True)
    logo_url = escape(f"{base_url}/mittyco-logo.jpeg", quote=True) if base_url else ""
    logo = (
        f'<img src="{logo_url}" width="168" alt="Mittyco" '
        'style="display:block;width:168px;max-width:100%;height:auto;border:0">'
        if logo_url
        else '<strong style="font-size:24px;color:#1e654d">Mittyco</strong>'
    )
    return f"""<!doctype html>
    <html lang="en"><body style="margin:0;padding:0;background:#f3f6f2;font-family:Arial,Helvetica,sans-serif;color:#20372e">
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#f3f6f2;padding:28px 12px">
        <tr><td align="center">
          <table role="presentation" width="600" cellspacing="0" cellpadding="0" border="0" style="width:100%;max-width:600px;background:#ffffff;border:1px solid #dfe8e1;border-radius:10px;overflow:hidden">
            <tr><td height="6" style="height:6px;background:#f4c430;font-size:0;line-height:0">&nbsp;</td></tr>
            <tr><td style="padding:20px 28px;background:#ffffff;border-bottom:1px solid #e6ece7">
              <a href="{safe_site_url}" style="text-decoration:none">{logo}</a>
            </td></tr>
            <tr><td style="padding:28px">
              <p style="margin:0 0 8px;color:#b47b00;font-size:12px;font-weight:bold;letter-spacing:1px">{escape(str(eyebrow))}</p>
              <h1 style="margin:0 0 18px;color:#1e654d;font-size:25px;line-height:1.3">{escape(str(headline))}</h1>
              {body_html}
            </td></tr>
            <tr><td style="padding:16px 28px;background:#1e654d;color:#ffffff;font-size:12px;line-height:1.6">
              Mittyco · Nature's goodness delivered<br>
              <a href="{safe_site_url}" style="color:#ffe27a;text-decoration:underline">Visit mittycofoods.com</a>
            </td></tr>
          </table>
        </td></tr>
      </table>
    </body></html>"""


def _email_button(url, label):
    safe_url = escape(str(url or "#"), quote=True)
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin:22px 0">'
        '<tr><td bgcolor="#1e654d" style="border-radius:6px">'
        f'<a href="{safe_url}" style="display:inline-block;padding:13px 20px;color:#ffffff;font-weight:bold;text-decoration:none">{escape(str(label))}</a>'
        '</td></tr></table>'
    )


def _item_rows(items):
    rows = []
    for item in items or []:
        quantity = max(int(item.get("quantity") or 1), 1)
        unit_price = item.get("unit_price")
        unit_line = (
            f'<div style="margin-top:3px;color:#63756b;font-size:12px">{escape(_format_money(unit_price))} each</div>'
            if unit_price is not None
            else ""
        )
        rows.append(
            '<tr style="border-bottom:1px solid #e8eee9">'
            f'<td style="padding:12px 8px 12px 0">{escape(str(item.get("name") or "Product"))}{unit_line}</td>'
            f'<td style="padding:12px 8px;text-align:center;white-space:nowrap">{quantity}</td>'
            f'<td style="padding:12px 0 12px 8px;text-align:right;white-space:nowrap">{escape(_format_money(item.get("total")))}</td>'
            '</tr>'
        )
    return "".join(rows) or '<tr><td colspan="3" style="padding:12px 0">No items recorded</td></tr>'


def _totals_html(*, subtotal, discount, shipping, total):
    rows = []
    if subtotal is not None:
        rows.append(
            f'<tr><td style="padding:5px 0;color:#63756b">Subtotal</td><td style="padding:5px 0;text-align:right">{escape(_format_money(subtotal))}</td></tr>'
        )
    if _money(discount) > 0:
        rows.append(
            f'<tr><td style="padding:5px 0;color:#63756b">Discount</td><td style="padding:5px 0;text-align:right;color:#1e654d">−{escape(_format_money(discount))}</td></tr>'
        )
    if shipping is not None:
        rows.append(
            f'<tr><td style="padding:5px 0;color:#63756b">Shipping</td><td style="padding:5px 0;text-align:right">{escape(_format_money(shipping))}</td></tr>'
        )
    rows.append(
        f'<tr><td style="padding:10px 0;border-top:1px solid #dfe8e1;color:#1e654d;font-size:17px;font-weight:bold">Total</td><td style="padding:10px 0;border-top:1px solid #dfe8e1;text-align:right;color:#1e654d;font-size:17px;font-weight:bold">{escape(_format_money(total))}</td></tr>'
    )
    return '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-top:12px">' + "".join(rows) + "</table>"


def build_welcome_email(*, first_name, bonuses, site_url):
    """Build the registration email without exposing user-specific codes."""

    customer_name = str(first_name or "there").strip() or "there"
    bonus_list = list(bonuses or [])
    text_lines = [
        f"Hi {customer_name},",
        "",
        "Welcome to Mittyco! Your account has been created successfully.",
    ]
    if bonus_list:
        text_lines.extend(["", "Your welcome benefits:"])
        for bonus in bonus_list:
            end_date = bonus.get("end_date") or ""
            suffix = f" (valid until {end_date})" if end_date else ""
            text_lines.append(
                f"- {bonus.get('name') or 'Welcome bonus'}: "
                f"{bonus.get('discount_text') or 'special savings'}{suffix}"
            )
    else:
        text_lines.extend(["", "We will notify you when a welcome benefit is available."])
    text_lines.extend(["", f"Visit Mittyco: {site_url or 'the Mittyco store'}"])

    bonus_rows = []
    for bonus in bonus_list:
        end_date = bonus.get("end_date") or ""
        validity = f" · valid until {escape(str(end_date))}" if end_date else ""
        bonus_rows.append(
            '<tr><td style="padding:14px;border:1px solid #e6ece7;border-left:4px solid #f4c430;border-radius:6px">'
            f'<strong style="color:#1e654d">{escape(str(bonus.get("name") or "Welcome bonus"))}</strong>'
            f'<div style="margin-top:5px">{escape(str(bonus.get("discount_text") or "special savings"))}{validity}</div>'
            '</td></tr><tr><td height="8" style="height:8px;font-size:0">&nbsp;</td></tr>'
        )
    bonus_html = (
        '<h2 style="margin:22px 0 10px;color:#1e654d;font-size:18px">Your welcome benefits</h2><table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">' + "".join(bonus_rows) + "</table>"
        if bonus_rows
        else '<p style="margin:0 0 18px">We will notify you when a welcome benefit is available.</p>'
    )
    body_html = (
        f'<p style="margin:0 0 10px">Hi {escape(customer_name)},</p>'
        '<p style="margin:0 0 14px;line-height:1.6">Your Mittyco account is ready. Here are the welcome benefits available to you:</p>'
        + bonus_html
        + _email_button(site_url, "Shop Mittyco")
    )
    html_body = _branded_html(
        site_url=site_url,
        eyebrow="WELCOME TO MITTYCO",
        headline=f"Welcome, {customer_name}!",
        body_html=body_html,
    )
    return _content("Welcome to Mittyco", "\n".join(text_lines), html_body)


def build_pending_payment_email(
    *, customer_name, provider, reference, amount, items, site_url,
    subtotal=None, discount=None, shipping=None, payment_was_attempted=False,
):
    """Build the payment-started email for a checkout that is not paid yet."""

    item_list = list(items or [])
    text_lines = [
        f"Hi {customer_name or 'there'},",
        "",
        "Your Mittyco checkout is not complete yet.",
        f"Payment provider: {provider}",
        f"Payment reference: {reference}",
        f"Amount: {_format_money(amount)}",
        "",
        "Items:",
    ]
    text_lines.extend(
        f"- {item.get('name') or 'Product'}: {_format_money(item.get('unit_price', item.get('total')))} x {item.get('quantity', 1)} = {_format_money(item.get('total'))}"
        for item in item_list
    )
    if subtotal is not None:
        text_lines.append(f"Subtotal: {_format_money(subtotal)}")
    if _money(discount) > 0:
        text_lines.append(f"Discount: -{_format_money(discount)}")
    if shipping is not None:
        text_lines.append(f"Shipping: {_format_money(shipping)}")
    text_lines.append(f"Total: {_format_money(amount)}")
    text_lines.extend(
        [
            "",
            "This is not an order confirmation or paid invoice. We will send your receipt after payment is verified.",
            f"Continue checkout: {site_url.rstrip('/') + '/checkout' if site_url else 'the Mittyco checkout'}",
        ]
    )

    headline = "Complete your order" if payment_was_attempted else "Your checkout is waiting"
    payment_note = (
        "Your payment was not completed. Review your cart and try checkout again when you are ready."
        if payment_was_attempted
        else "Your checkout has started, but payment has not been completed yet."
    )
    safe_reference = escape(str(reference or ""))
    body_html = (
        f'<p style="margin:0 0 10px">Hi {escape(str(customer_name or "there"))},</p>'
        f'<p style="margin:0 0 16px;line-height:1.6">{payment_note}</p>'
        f'<p style="margin:0 0 16px;color:#63756b;font-size:13px">Payment provider: {escape(str(provider or "Online payment"))}'
        + (f'<br>Reference: {safe_reference}' if safe_reference else "")
        + '</p><table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="border-collapse:collapse">'
        '<thead><tr style="border-bottom:2px solid #1e654d;color:#1e654d"><th style="text-align:left;padding:9px 8px 9px 0">Product</th><th style="text-align:center;padding:9px 8px">Qty</th><th style="text-align:right;padding:9px 0 9px 8px">Amount</th></tr></thead>'
        f'<tbody>{_item_rows(item_list)}</tbody></table>'
        + _totals_html(subtotal=subtotal, discount=discount, shipping=shipping, total=amount)
        + '<p style="margin:18px 0 0;padding:12px;background:#fff8df;border-left:4px solid #f4c430;color:#5d5130;font-size:13px;line-height:1.5">This is not an order confirmation or paid invoice. We will send your receipt after payment is verified.</p>'
        + _email_button(f"{str(site_url or '').rstrip('/')}/checkout", "Return to checkout")
    )
    html_body = _branded_html(
        site_url=site_url,
        eyebrow="CHECKOUT UPDATE",
        headline=headline,
        body_html=body_html,
    )
    subject = "Complete your Mittyco order" if payment_was_attempted else "Your Mittyco checkout is waiting"
    return _content(subject, "\n".join(text_lines), html_body)


def build_invoice_email(
    *, customer_name, order_number, invoice_number, issued_at, payment_method,
    total, items, site_url, subtotal=None, discount=None, shipping=None,
):
    """Build the paid-order invoice email."""

    item_list = list(items or [])
    text_lines = [
        f"Hi {customer_name or 'there'},",
        "",
        "Your Mittyco payment was successful and your order is confirmed.",
        f"Order: {order_number}",
        f"Invoice: {invoice_number}",
        f"Issued: {issued_at}",
        f"Payment method: {payment_method}",
        "Payment status: Paid",
        "",
        "Items:",
    ]
    text_lines.extend(
        f"- {item.get('name') or 'Product'}: {_format_money(item.get('unit_price', item.get('total')))} x {item.get('quantity', 1)} = {_format_money(item.get('total'))}"
        for item in item_list
    )
    if subtotal is not None:
        text_lines.append(f"Subtotal: {_format_money(subtotal)}")
    if _money(discount) > 0:
        text_lines.append(f"Discount: -{_format_money(discount)}")
    if shipping is not None:
        text_lines.append(f"Shipping: {_format_money(shipping)}")
    text_lines.extend([f"Total paid: {_format_money(total)}", f"Visit Mittyco: {site_url or 'the Mittyco store'}"])

    safe_name = escape(str(customer_name or "there"))
    safe_order = escape(str(order_number))
    safe_invoice = escape(str(invoice_number))
    payment_label = escape(str(payment_method or "Online payment"))
    body_html = (
        f'<p style="margin:0 0 12px">Hi {safe_name},</p>'
        '<p style="margin:0 0 18px;line-height:1.6">Your payment was successful. This email is your itemized receipt and confirms your order.</p>'
        f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-bottom:18px;background:#f3f6f2;border-radius:6px"><tr><td style="padding:12px"><strong>Order:</strong> {safe_order}<br><strong>Invoice:</strong> {safe_invoice}<br><strong>Issued:</strong> {escape(str(issued_at))}<br><strong>Payment:</strong> {payment_label}<br><strong>Status:</strong> Paid</td></tr></table>'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="border-collapse:collapse">'
        '<thead><tr style="border-bottom:2px solid #1e654d;color:#1e654d"><th style="text-align:left;padding:9px 8px 9px 0">Product</th><th style="text-align:center;padding:9px 8px">Qty</th><th style="text-align:right;padding:9px 0 9px 8px">Amount</th></tr></thead>'
        f'<tbody>{_item_rows(item_list)}</tbody></table>'
        + _totals_html(subtotal=subtotal, discount=discount, shipping=shipping, total=total)
        + _email_button(site_url, "Visit Mittyco")
    )
    html_body = _branded_html(
        site_url=site_url,
        eyebrow="PAYMENT RECEIPT",
        headline="Thank you for your order",
        body_html=body_html,
    )
    return _content(f"Invoice {invoice_number} from Mittyco", "\n".join(text_lines), html_body)


def _send_content(content, recipient, *, reply_to=None):
    recipient = str(recipient or "").strip()
    if not recipient:
        logger.warning("Customer email skipped: recipient email is empty")
        return False
    message = EmailMultiAlternatives(
        subject=content["subject"],
        body=content["text"],
        from_email=getattr(settings, "DEFAULT_FROM_EMAIL", None),
        to=[recipient],
        reply_to=[reply_to] if reply_to else [],
    )
    message.attach_alternative(content["html"], "text/html")
    try:
        message.send(fail_silently=False)
    except Exception:
        logger.exception("Customer email failed for %s", recipient)
        return False
    logger.info("Customer email sent to %s: %s", recipient, content["subject"])
    return True


def send_welcome_email(user_id):
    try:
        user = User.objects.get(pk=user_id)
    except User.DoesNotExist:
        logger.error("Welcome email skipped: user %s not found", user_id)
        return False

    now = timezone.now()
    assignments = (
        WelcomeBonusAssignment.objects.select_related("welcome_bonus")
        .filter(
            user_id=user.id,
            status__in=(
                WelcomeBonusAssignment.STATUS_AVAILABLE,
                WelcomeBonusAssignment.STATUS_CLAIMED,
            ),
            welcome_bonus__is_active=True,
            welcome_bonus__archived_at__isnull=True,
            welcome_bonus__start_date__lte=now,
            welcome_bonus__end_date__gte=now,
        )
        .order_by("welcome_bonus__end_date", "welcome_bonus__name")
    )
    bonuses = []
    for assignment in assignments:
        bonus = assignment.welcome_bonus
        bonuses.append(
            {
                "name": bonus.name,
                "discount_type": bonus.discount_type,
                "discount_percentage": bonus.discount_percentage,
                "fixed_amount": bonus.fixed_amount,
                "discount_text": _discount_text(
                    {
                        "discount_type": bonus.discount_type,
                        "discount_percentage": bonus.discount_percentage,
                        "fixed_amount": bonus.fixed_amount,
                    }
                ),
                "end_date": timezone.localtime(bonus.end_date).strftime("%d %b %Y"),
            }
        )
    content = build_welcome_email(
        first_name=user.first_name or user.get_full_name(),
        bonuses=bonuses,
        site_url=_site_url(),
    )
    return _send_content(content, user.email)


def _snapshot_items(snapshot):
    products = list((snapshot or {}).get("products") or [])
    variant_ids = [item.get("variant_id") for item in products if item.get("variant_id")]
    variants = ProductVariant.objects.select_related("product").in_bulk(variant_ids)
    items = []
    for item in products:
        variant = variants.get(item.get("variant_id"))
        price = _money(item.get("price"))
        quantity = int(item.get("quantity") or 1)
        items.append(
            {
                "name": variant.product.name if variant and variant.product_id else "Product",
                "quantity": quantity,
                "unit_price": price,
                "total": price * quantity,
            }
        )
    return items


def send_pending_payment_email(checkout, *, provider, payment_was_attempted=False):
    user = getattr(checkout, "user", None)
    if not user or not user.email:
        return False
    reference = getattr(checkout, "razorpay_order_id", None) or getattr(
        checkout, "cashfree_order_id", ""
    )
    content = build_pending_payment_email(
        customer_name=user.get_full_name() or user.email.split("@", 1)[0],
        provider=provider,
        reference=reference,
        amount=checkout.amount,
        items=_snapshot_items(checkout.snapshot),
        site_url=_site_url(),
        subtotal=(checkout.snapshot or {}).get("original_subtotal"),
        discount=(checkout.snapshot or {}).get("discount_total"),
        shipping=(checkout.snapshot or {}).get("shipping_charge"),
        payment_was_attempted=payment_was_attempted,
    )
    return _send_content(content, user.email)


def send_checkout_incomplete_email(checkout):
    """Send the customer a retry link after a Razorpay attempt is abandoned or fails."""

    return send_pending_payment_email(
        checkout,
        provider="Razorpay",
        payment_was_attempted=True,
    )


def send_paid_invoice_email(order_id):
    try:
        order = (
            Order.objects.select_related("user", "invoice")
            .prefetch_related("items__product")
            .get(pk=order_id)
        )
    except Order.DoesNotExist:
        logger.error("Invoice email skipped: order %s not found", order_id)
        return False

    if order.payment_status != "Paid":
        logger.warning("Invoice email skipped: order %s is not paid", order_id)
        return False

    invoice = getattr(order, "invoice", None)
    if invoice is None:
        invoice, _ = Invoice.objects.get_or_create(
            order=order,
            defaults={"invoice_number": f"INV-{order.pk:06d}"},
        )
    address = order.address
    customer_name = (
        (address.full_name if address else "")
        or order.user.get_full_name()
        or order.user.email.split("@", 1)[0]
    )
    items = [
        {
            "name": item.product.name if item.product_id else "Product",
            "quantity": item.quantity,
            "unit_price": item.price,
            "total": item.total_price,
        }
        for item in order.items.all()
    ]
    issued_at = timezone.localtime(invoice.issued_at).strftime("%d %b %Y, %I:%M %p")
    content = build_invoice_email(
        customer_name=customer_name,
        order_number=f"ORD-{order.pk:06d}",
        invoice_number=invoice.invoice_number,
        issued_at=issued_at,
        payment_method=order.get_payment_method_display(),
        total=order.total_amount,
        items=items,
        site_url=_site_url(),
        subtotal=order.subtotal,
        discount=order.discount_amount,
        shipping=order.shipping_charge,
    )
    return _send_content(content, order.user.email, reply_to=None)
