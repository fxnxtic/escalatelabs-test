import argparse
import sys
from pathlib import Path

from ledger.fx_client import FXError
from ledger.ledger import Ledger
from ledger.types import BROKER

BROKER_FILES: tuple[tuple[BROKER, str], ...] = (
    ("A", "broker_a.csv"),
    ("B", "broker_b.csv"),
    ("C", "broker_c.json"),
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ledger", description="Merge broker exports into one clean ledger."
    )
    parser.add_argument(
        "-i",
        "--input",
        required=True,
        help="folder containing broker_a.csv, broker_b.csv and broker_c.json",
    )
    parser.add_argument(
        "-o",
        "--out",
        "--output",
        dest="out",
        required=True,
        help="output folder",
    )
    args = parser.parse_args(argv)

    input_dir = Path(args.input)
    out_dir = Path(args.out)

    if not input_dir.is_dir():
        print(f"error: input folder not found: {input_dir}", file=sys.stderr)
        return 1

    ledger = Ledger()
    try:
        for broker, filename in BROKER_FILES:
            path = input_dir / filename
            if not path.is_file():
                print(f"error: missing input file: {path}", file=sys.stderr)
                return 1
            ledger.import_from_broker(broker, path)
        ledger.finalize()
    except (FXError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    ledger.export_trades(out_dir / "ledger.csv")
    ledger.export_pnl(out_dir / "pnl.csv")
    ledger.export_anomalies(out_dir / "anomalies.csv")

    print(
        f"wrote {len(ledger.trades)} trades, {len(ledger.pnl)} tickers, "
        f"{len(ledger.anomalies)} anomalies to {out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
