from dataclasses import dataclass


@dataclass(frozen=True)
class Transaction:
    date: str
    description: str
    category: str
    amount: float
