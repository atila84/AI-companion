"""The receipt emailed for every charge (S4.1.3).

Its whole job is to make the charge recognisable and the exit obvious: an unrecognised charge, or a
customer who cannot work out how to cancel, becomes a chargeback, and chargebacks above ~1% end billing
(`VISION.md` §4.1). So it names the product, the exact statement descriptor, the plan, the amount and the
period, and says where to cancel.
"""

from datetime import datetime

from src.models.billing import InvoiceRecord


def format_money(amount_cents: int, currency: str) -> str:
    """`900, "USD"` -> `USD 9.00`. Plain text, no symbol surprises."""
    return f"{currency} {amount_cents / 100:,.2f}"


def build_receipt(invoice: InvoiceRecord, plan_name: str, period_end: datetime | None, product_name: str) -> tuple[str, str]:
    """Return `(subject, body)` for an invoice.

    Args:
        invoice: The charge.
        plan_name: The plan's display name.
        period_end: When the paid period ends, if known.
        product_name: The product's name.
    """
    amount = format_money(invoice.amount_cents, invoice.currency)
    subject = f"Your {product_name} receipt: {amount}"
    lines = [
        f"Thank you. We have charged you {amount} for the {plan_name} plan on {invoice.created_at:%d %B %Y}.",
        "",
        f"This will appear on your card statement as: {invoice.descriptor}",
        f"Receipt number: {invoice.id}",
    ]
    if period_end is not None:
        lines.append(f"Paid until: {period_end:%d %B %Y}")
    lines += [
        "",
        "To cancel at any time: sign in, open \"Plan & billing\", and choose \"Cancel subscription\". "
        "It takes one click, and you keep your plan until the end of the period you paid for.",
        "",
        f"If you do not recognise this charge, please reply to this email or cancel from \"Plan & billing\" "
        f"before disputing it with your bank; we will sort it out quickly.",
    ]
    return subject, "\n".join(lines)
