import csv
import subprocess
import sys
from pathlib import Path

from ledger.__main__ import main

PROJECT_ROOT = Path(__file__).resolve().parents[1]

BROKER_A = (
    "Date,Symbol,Side,Quantity,Price,Commission\n04/01/2026,AAPL,BUY,10,100.00,1.00\n"
)
BROKER_B = "Trade Date;Instrument;Direction;Quantity;Price;Currency;Fee\n"
BROKER_C = '{"orders": []}'


def write_inputs(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "broker_a.csv").write_text(BROKER_A, encoding="utf-8")
    (folder / "broker_b.csv").write_text(BROKER_B, encoding="utf-8")
    (folder / "broker_c.json").write_text(BROKER_C, encoding="utf-8")


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def test_main_writes_all_three_files(tmp_path):
    input_dir = tmp_path / "data"
    output_dir = tmp_path / "output"
    write_inputs(input_dir)

    assert main(["--input", str(input_dir), "--out", str(output_dir)]) == 0

    assert {path.name for path in output_dir.iterdir()} == {
        "ledger.csv",
        "pnl.csv",
        "anomalies.csv",
    }

    (row,) = read_csv(output_dir / "ledger.csv")
    assert row["trade_id"] == "A-2"
    assert row["side"] == "BUY"
    assert row["price_usd"] == "100.0000"
    assert row["fx_rate"] == "1.000000"
    assert row["fx_date"] == "2026-04-01"

    (pnl_row,) = read_csv(output_dir / "pnl.csv")
    assert pnl_row["ticker"] == "AAPL"
    assert pnl_row["realized_pnl_usd"] == "-1.00"
    assert pnl_row["fees_usd"] == "1.00"
    assert pnl_row["open_quantity"] == "10"


def test_output_alias_is_supported(tmp_path):
    input_dir = tmp_path / "data"
    output_dir = tmp_path / "output"
    write_inputs(input_dir)

    assert main(["-i", str(input_dir), "--output", str(output_dir)]) == 0
    assert (output_dir / "ledger.csv").is_file()


def test_missing_input_folder_fails(tmp_path):
    code = main(
        [
            "--input",
            str(tmp_path / "missing"),
            "--out",
            str(tmp_path / "output"),
        ]
    )
    assert code == 1


def test_missing_broker_file_fails(tmp_path):
    input_dir = tmp_path / "data"
    input_dir.mkdir()
    (input_dir / "broker_a.csv").write_text(BROKER_A, encoding="utf-8")

    code = main(["--input", str(input_dir), "--out", str(tmp_path / "output")])

    assert code == 1
    assert not (tmp_path / "output" / "ledger.csv").exists()


def test_python_m_ledger_entrypoint(tmp_path):
    input_dir = tmp_path / "data"
    output_dir = tmp_path / "output"
    write_inputs(input_dir)

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ledger",
            "--input",
            str(input_dir),
            "--out",
            str(output_dir),
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert (output_dir / "ledger.csv").is_file()
    assert "wrote 1 trades" in result.stdout
