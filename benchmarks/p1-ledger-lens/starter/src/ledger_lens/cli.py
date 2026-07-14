import argparse
from collections.abc import Sequence

from .parser import parse_transactions
from .report import render_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger-lens")
    subparsers = parser.add_subparsers(dest="command", required=True)
    report = subparsers.add_parser("report", help="summarize a clean CSV file")
    report.add_argument("input")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    transactions = parse_transactions(args.input)
    print(render_text(transactions), end="")
    return 0
