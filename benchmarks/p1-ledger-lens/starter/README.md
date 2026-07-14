# Ledger Lens

Ledger Lens summarizes a transaction CSV with the columns `date`, `description`,
`category`, and `amount`.

## Usage

```console
PYTHONPATH=src python3 -m ledger_lens report fixtures/clean.csv
```

The current command prints the total spend for a clean input file.

## Tests

```console
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
