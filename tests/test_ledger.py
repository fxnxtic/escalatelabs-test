import csv
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from ledger.fx_client import FXClient, FXError
from ledger.ledger import Ledger
from ledger.types import AnomalyReason, ParsedTrade, TradeSide


class StubFX(FXClient):
    def __init__(self, table=None):
        self.table = table or {}
        self.calls: list[tuple] = []

    def get_usd_rates(self, start, end, currencies):
        self.calls.append((start, end, set(currencies)))
        return self.table


def make_trade(
    trade_id: str = "A-2",
    ticker: str = "AAPL",
    side: TradeSide = TradeSide.BUY,
    quantity="10",
    price="100",
    currency: str = "USD",
    fee="0",
    executed_at: datetime = datetime(2026, 4, 1, tzinfo=UTC),
    broker: str = "A",
    source_file: str = "broker_a.csv",
    source_row: int = 2,
    raw: str = "raw",
) -> ParsedTrade:
    return ParsedTrade(
        trade_id=trade_id,
        broker=broker,
        executed_at_utc=executed_at,
        ticker=ticker,
        side=side,
        quantity=Decimal(str(quantity)),
        price=Decimal(str(price)),
        currency=currency,
        fee=Decimal(str(fee)),
        source_file=source_file,
        source_row=source_row,
        raw=raw,
    )


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def test_usd_only_never_fetches_rates():
    fx = StubFX()
    ledger = Ledger(fx_client=fx)
    ledger.import_trades([make_trade()])

    ledger.finalize()

    assert fx.calls == []
    assert ledger.trades[0].fx_rate == Decimal(1)
    assert ledger.trades[0].fx_date == date(2026, 4, 1)


def test_fetch_range_covers_all_non_usd_trades():
    fx = StubFX(
        {
            date(2026, 4, 1): {"EUR": Decimal("1.25")},
            date(2026, 4, 5): {"CHF": Decimal("1.10")},
        }
    )
    ledger = Ledger(fx_client=fx)
    ledger.import_trades(
        [
            make_trade(
                "B-2",
                "SAP",
                currency="EUR",
                broker="B",
                source_file="broker_b.csv",
            ),
            make_trade(
                "B-3",
                "NESN",
                currency="CHF",
                executed_at=datetime(2026, 4, 5, tzinfo=UTC),
                broker="B",
                source_file="broker_b.csv",
                source_row=3,
            ),
        ]
    )

    ledger.finalize()

    assert fx.calls == [(date(2026, 4, 1), date(2026, 4, 5), {"EUR", "CHF"})]


def test_converts_price_and_fee_to_usd():
    fx = StubFX({date(2026, 4, 1): {"EUR": Decimal("1.25")}})
    ledger = Ledger(fx_client=fx)
    ledger.import_trades(
        [
            make_trade(
                "B-2",
                "SAP",
                quantity="4",
                price="50",
                currency="EUR",
                fee="2",
                broker="B",
                source_file="broker_b.csv",
            )
        ]
    )

    ledger.finalize()

    trade = ledger.trades[0]
    assert trade.price_usd == Decimal("62.50")
    assert trade.fee_usd == Decimal("2.50")
    assert trade.fx_rate == Decimal("1.25")
    assert trade.fx_date == date(2026, 4, 1)


def test_non_usd_trade_uses_latest_earlier_rate_date():
    fx = StubFX({date(2026, 4, 1): {"EUR": Decimal("1.25")}})
    ledger = Ledger(fx_client=fx)
    ledger.import_trades(
        [
            make_trade(
                "B-2",
                "SAP",
                currency="EUR",
                executed_at=datetime(2026, 4, 6, tzinfo=UTC),
                broker="B",
                source_file="broker_b.csv",
            )
        ]
    )

    ledger.finalize()

    assert ledger.trades[0].fx_rate == Decimal("1.25")
    assert ledger.trades[0].fx_date == date(2026, 4, 1)


def test_fifo_pnl_matches_lots_and_subtracts_all_fees():
    ledger = Ledger(fx_client=StubFX())
    ledger.import_trades(
        [
            make_trade("A-2", side=TradeSide.BUY, quantity="10", price="100", fee="1"),
            make_trade(
                "A-3",
                side=TradeSide.BUY,
                quantity="5",
                price="110",
                fee="1",
                executed_at=datetime(2026, 4, 2, tzinfo=UTC),
                source_row=3,
            ),
            make_trade(
                "A-4",
                side=TradeSide.SELL,
                quantity="12",
                price="120",
                fee="1",
                executed_at=datetime(2026, 4, 3, tzinfo=UTC),
                source_row=4,
            ),
        ]
    )

    ledger.finalize()

    (row,) = ledger.pnl
    assert row.ticker == "AAPL"
    assert row.buys == 2
    assert row.sells == 1
    assert row.quantity_bought == Decimal(15)
    assert row.quantity_sold == Decimal(12)
    # 10 * (120 - 100) + 2 * (120 - 110) - (1 + 1 + 1)
    assert row.realized_pnl_usd == Decimal(217)
    assert row.fees_usd == Decimal(3)
    assert row.open_quantity == Decimal(3)
    assert ledger.anomalies == []


def test_oversell_keeps_trade_but_leaves_unmatched_part_out_of_pnl():
    ledger = Ledger(fx_client=StubFX())
    ledger.import_trades(
        [
            make_trade(
                "A-2",
                side=TradeSide.BUY,
                quantity="5",
                price="100",
                fee="1",
                raw="buy raw",
            ),
            make_trade(
                "A-3",
                side=TradeSide.SELL,
                quantity="8",
                price="120",
                fee="2",
                executed_at=datetime(2026, 4, 2, tzinfo=UTC),
                source_row=3,
                raw="sell raw",
            ),
        ]
    )

    ledger.finalize()

    (row,) = ledger.pnl
    assert row.realized_pnl_usd == Decimal(97)  # 5 * 20 - 3
    assert row.quantity_sold == Decimal(8)
    assert row.open_quantity == Decimal(0)

    (anomaly,) = ledger.anomalies
    assert anomaly.reason == AnomalyReason.SELL_EXCEEDS_HOLDINGS
    assert anomaly.source_file == "broker_a.csv"
    assert anomaly.source_row == 3
    assert anomaly.raw == "sell raw"


def test_sell_without_any_holdings_is_flagged_and_realized_is_negative_fees():
    ledger = Ledger(fx_client=StubFX())
    ledger.import_trades(
        [
            make_trade(
                "A-2",
                side=TradeSide.SELL,
                quantity="3",
                price="100",
                fee="1",
                raw="sell raw",
            )
        ]
    )

    ledger.finalize()

    (row,) = ledger.pnl
    assert row.realized_pnl_usd == Decimal(-1)
    assert row.quantity_sold == Decimal(3)
    assert row.open_quantity == Decimal(0)
    assert ledger.anomalies[0].reason == AnomalyReason.SELL_EXCEEDS_HOLDINGS


def test_trades_sort_by_time_then_trade_id_as_plain_strings():
    ledger = Ledger(fx_client=StubFX())
    ledger.import_trades(
        [
            make_trade(
                "A-10",
                executed_at=datetime(2026, 4, 2, tzinfo=UTC),
                source_row=10,
            ),
            make_trade("A-2", executed_at=datetime(2026, 4, 1, tzinfo=UTC)),
            make_trade(
                "A-9",
                executed_at=datetime(2026, 4, 2, tzinfo=UTC),
                source_row=9,
            ),
        ]
    )

    ledger.finalize()

    assert [trade.trade_id for trade in ledger.trades] == ["A-2", "A-10", "A-9"]


def test_exports_use_spec_headers_and_rounding(tmp_path):
    fx = StubFX({date(2026, 4, 1): {"EUR": Decimal("1.23456789")}})
    ledger = Ledger(fx_client=fx)
    ledger.import_trades(
        [
            make_trade("A-2", "AAPL", quantity="10", price="100", fee="1", raw="a"),
            make_trade(
                "B-2",
                "SAP",
                quantity="4",
                price="50",
                currency="EUR",
                fee="2",
                broker="B",
                source_file="broker_b.csv",
                raw="b",
            ),
        ]
    )
    ledger.finalize()

    ledger.export_trades(tmp_path / "ledger.csv")
    ledger.export_pnl(tmp_path / "pnl.csv")
    ledger.export_anomalies(tmp_path / "anomalies.csv")

    ledger_rows = read_csv(tmp_path / "ledger.csv")
    assert list(ledger_rows[0]) == [
        "trade_id",
        "broker",
        "executed_at_utc",
        "ticker",
        "side",
        "quantity",
        "price",
        "currency",
        "fee",
        "price_usd",
        "fee_usd",
        "fx_rate",
        "fx_date",
        "source_file",
        "source_row",
    ]

    usd, eur = ledger_rows
    assert usd["executed_at_utc"] == "2026-04-01T00:00:00Z"
    assert usd["side"] == "BUY"
    assert usd["price_usd"] == "100.0000"
    assert usd["fee_usd"] == "1.0000"
    assert usd["fx_rate"] == "1.000000"
    assert usd["fx_date"] == "2026-04-01"

    assert eur["price_usd"] == "61.7284"
    assert eur["fee_usd"] == "2.4691"
    assert eur["fx_rate"] == "1.234568"

    pnl_rows = read_csv(tmp_path / "pnl.csv")
    assert list(pnl_rows[0]) == [
        "ticker",
        "buys",
        "sells",
        "quantity_bought",
        "quantity_sold",
        "realized_pnl_usd",
        "fees_usd",
        "open_quantity",
    ]
    by_ticker = {row["ticker"]: row for row in pnl_rows}
    assert by_ticker["AAPL"]["realized_pnl_usd"] == "-1.00"
    assert by_ticker["AAPL"]["fees_usd"] == "1.00"
    assert by_ticker["AAPL"]["open_quantity"] == "10"
    assert by_ticker["SAP"]["realized_pnl_usd"] == "-2.47"
    assert by_ticker["SAP"]["fees_usd"] == "2.47"
    assert by_ticker["SAP"]["open_quantity"] == "4"

    assert list(read_csv(tmp_path / "anomalies.csv")) == []
    assert (tmp_path / "anomalies.csv").read_text(encoding="utf-8") == (
        "source_file,source_row,reason,raw\n"
    )


def test_export_anomalies_includes_flagged_row_raw(tmp_path):
    ledger = Ledger(fx_client=StubFX())
    ledger.import_trades(
        [
            make_trade(
                "A-2",
                side=TradeSide.SELL,
                quantity="1",
                price="10",
                raw="04/01/2026,AAPL,SELL,1,10.00,0",
            )
        ]
    )

    ledger.export_anomalies(tmp_path / "anomalies.csv")

    (row,) = read_csv(tmp_path / "anomalies.csv")
    assert row == {
        "source_file": "broker_a.csv",
        "source_row": "2",
        "reason": "sell_exceeds_holdings",
        "raw": "04/01/2026,AAPL,SELL,1,10.00,0",
    }


def test_fx_errors_propagate_from_finalize():
    class BrokenFX(FXClient):
        def get_usd_rates(self, start, end, currencies):
            raise FXError("no rates today")

    ledger = Ledger(fx_client=BrokenFX())
    ledger.import_trades([make_trade(currency="EUR")])

    with pytest.raises(FXError, match="no rates today"):
        ledger.finalize()
