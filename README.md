# Multi-Broker Trade Ledger

## Usage

```sh
python -m ledger --input data/ --out output/
```

## Tests

```sh
uv run pytest
```

The live Frankfurter check is opt-in:

```sh
LEDGER_LIVE_FX=1 uv run pytest tests/test_fx_client.py
```
