import csv
from pathlib import Path

from .models import Transaction


def parse_transactions(path: str | Path) -> list[Transaction]:
    """Read the original clean-file format.

    Rows that cannot be converted are ignored for backwards compatibility with
    the prototype importer. Validation is intentionally left to the reporting
    feature.
    """
    transactions: list[Transaction] = []
    with Path(path).open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                transactions.append(
                    Transaction(
                        date=row["date"],
                        description=row["description"],
                        category=row["category"],
                        amount=float(row["amount"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
    return transactions
