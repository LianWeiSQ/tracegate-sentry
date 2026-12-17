"""Reproduce a failed invoice export with Python's standard decimal type."""

from decimal import Decimal

from tracegate.privacy import encode


def build_invoice_event(amount: Decimal) -> str:
    return encode({"event": "invoice.paid", "amount": amount, "currency": "USD"})


if __name__ == "__main__":
    print(build_invoice_event(Decimal("19.99")))
