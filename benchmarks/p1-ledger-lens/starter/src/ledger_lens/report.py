from collections.abc import Iterable

from .models import Transaction


def render_text(transactions: Iterable[Transaction]) -> str:
    total = sum(transaction.amount for transaction in transactions)
    return f"Total spend: ${total:.2f}\n"
