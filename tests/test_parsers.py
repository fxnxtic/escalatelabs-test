import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from ledger.parsers import (
    BrokerAParser,
    BrokerBParser,
    BrokerCParser,
    get_parser,
)
from ledger.types import AnomalyReason, TradeSide

SAMPLE_DATA = Path(__file__).resolve().parents[1] / ".scratch" / "data"

HEADER_A = "Date,Symbol,Side,Quantity,Price,Commission\n"
HEADER_B = "Trade Date;Instrument;Direction;Quantity;Price;Currency;Fee\n"


# --- helpers ---------------------------------------------------------------


def parse_broker_a(tmp_path: Path, body: str, *, bom: bool = False):
    path = tmp_path / "broker_a.csv"
    path.write_text(("\ufeff" if bom else "") + HEADER_A + body, encoding="utf-8")
    return BrokerAParser().parse(path)


def parse_broker_b(tmp_path: Path, body: str):
    path = tmp_path / "broker_b.csv"
    path.write_text(HEADER_B + body, encoding="utf-8")
    return BrokerBParser().parse(path)


def parse_broker_c(tmp_path: Path, payload: dict):
    path = tmp_path / "broker_c.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return BrokerCParser().parse(path)


def broker_c_order(
    *,
    symbol: str = "MSFT",
    side: str = "BUY",
    currency: str = "USD",
    fills: list[dict] | None = None,
) -> dict:
    return {
        "symbol": symbol,
        "side": side,
        "currency": currency,
        "fills": fills
        if fills is not None
        else [
            {
                "fill_id": "f-1",
                "executed_at": "2026-04-02T11:16:04Z",
                "quantity": "10",
                "price": 100.0,
                "fee": 1.0,
            }
        ],
    }


def broker_c_payload(**kwargs) -> dict:
    return {"orders": [broker_c_order(**kwargs)]}


# --- Broker A --------------------------------------------------------------


def test_broker_a_parses_and_normalizes(tmp_path):
    trades, anomalies = parse_broker_a(tmp_path, "04/01/2026,aapl,Buy,80,231.29,1.00\n")

    assert anomalies == []
    (trade,) = trades
    assert trade.trade_id == "A-2"
    assert trade.broker == "A"
    assert trade.source_file == "broker_a.csv"
    assert trade.source_row == 2
    assert trade.executed_at_utc == datetime(2026, 4, 1, tzinfo=UTC)
    assert trade.ticker == "AAPL"
    assert trade.side is TradeSide.BUY
    assert trade.quantity == Decimal(80)
    assert trade.price == Decimal("231.29")
    assert trade.fee == Decimal("1.00")
    assert trade.currency == "USD"


def test_broker_a_handles_utf8_bom(tmp_path):
    trades, anomalies = parse_broker_a(
        tmp_path, "04/01/2026,AAPL,BUY,1,2.00,0\n", bom=True
    )
    assert len(trades) == 1
    assert anomalies == []


def test_broker_a_source_rows_are_physical_lines_including_blanks(tmp_path):
    body = "04/01/2026,AAPL,BUY,1,2.00,0\n\n   \n04/02/2026,MSFT,SELL,1,3.00,0\n"
    trades, anomalies = parse_broker_a(tmp_path, body)

    assert [trade.source_row for trade in trades] == [2, 5]
    assert [trade.trade_id for trade in trades] == ["A-2", "A-5"]
    assert anomalies == []


def test_broker_a_missing_fee_defaults_to_zero(tmp_path):
    trades, anomalies = parse_broker_a(tmp_path, "04/01/2026,AAPL,BUY,1,2.00\n")
    assert len(trades) == 1
    assert trades[0].fee == Decimal(0)
    assert anomalies == []


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ("13/45/2026,NVDA,BUY,1,100.00,0", AnomalyReason.BAD_DATE),
        ("04/01/2026,,BUY,1,100.00,0", AnomalyReason.MISSING_TICKER),
        ("04/01/2026,AAPL,HOLD,1,100.00,0", AnomalyReason.BAD_SIDE),
        ("04/01/2026,AAPL,BUY,abc,100.00,0", AnomalyReason.UNPARSEABLE_NUMBER),
        ("04/01/2026,AAPL,BUY,0,100.00,0", AnomalyReason.NON_POSITIVE_QUANTITY),
        ("04/01/2026,AAPL,BUY,-1,100.00,0", AnomalyReason.NON_POSITIVE_QUANTITY),
        ("04/01/2026,AAPL,BUY,1,-0.01,0", AnomalyReason.NON_POSITIVE_PRICE),
    ],
)
def test_broker_a_rejects_invalid_rows(tmp_path, row, reason):
    trades, anomalies = parse_broker_a(tmp_path, row + "\n")

    assert trades == []
    (anomaly,) = anomalies
    assert anomaly.reason == reason
    assert anomaly.source_file == "broker_a.csv"
    assert anomaly.source_row == 2
    assert anomaly.raw == row


def test_broker_a_detects_duplicates_and_keeps_first(tmp_path):
    body = (
        "04/01/2026,AAPL,BUY,10,100.00,1.00\n"
        "04/01/2026,AAPL,BUY,10,100.00,9.99\n"  # same trade, fee is ignored
    )
    trades, anomalies = parse_broker_a(tmp_path, body)

    assert [trade.source_row for trade in trades] == [2]
    (anomaly,) = anomalies
    assert anomaly.reason == AnomalyReason.DUPLICATE
    assert anomaly.source_row == 3
    assert anomaly.raw == "04/01/2026,AAPL,BUY,10,100.00,9.99"


@pytest.mark.parametrize(
    "second_row",
    [
        "04/01/2026,MSFT,BUY,10,100.00,1.00",  # different ticker
        "04/01/2026,AAPL,SELL,10,100.00,1.00",  # different side
        "04/01/2026,AAPL,BUY,11,100.00,1.00",  # different quantity
        "04/01/2026,AAPL,BUY,10,100.01,1.00",  # different price
    ],
)
def test_broker_a_keeps_rows_that_are_not_duplicates(tmp_path, second_row):
    body = "04/01/2026,AAPL,BUY,10,100.00,1.00\n" + second_row + "\n"
    trades, anomalies = parse_broker_a(tmp_path, body)

    assert len(trades) == 2
    assert anomalies == []


def test_broker_a_sorts_anomalies_by_source_row(tmp_path):
    body = (
        "04/01/2026,AAPL,BUY,10,100.00,1.00\n"
        "04/01/2026,AAPL,BUY,10,100.00,1.00\n"  # duplicate at row 3
        "13/45/2026,MSFT,BUY,10,100.00,1.00\n"  # bad date at row 4
    )
    _, anomalies = parse_broker_a(tmp_path, body)

    assert [(a.source_row, a.reason) for a in anomalies] == [
        (3, AnomalyReason.DUPLICATE),
        (4, AnomalyReason.BAD_DATE),
    ]


# --- Broker B --------------------------------------------------------------


def test_broker_b_parses_eu_format(tmp_path):
    trades, anomalies = parse_broker_b(
        tmp_path, "01.04.2026; asml.nl ;Buy;78;1 179,46;eur;82,80\n"
    )

    assert anomalies == []
    (trade,) = trades
    assert trade.trade_id == "B-2"
    assert trade.broker == "B"
    assert trade.source_file == "broker_b.csv"
    assert trade.source_row == 2
    assert trade.executed_at_utc == datetime(2026, 4, 1, tzinfo=UTC)
    assert trade.ticker == "ASML"
    assert trade.side is TradeSide.BUY
    assert trade.quantity == Decimal(78)
    assert trade.price == Decimal("1179.46")
    assert trade.currency == "EUR"
    assert trade.fee == Decimal("82.80")


def test_broker_b_side_is_case_insensitive(tmp_path):
    trades, _ = parse_broker_b(tmp_path, "01.04.2026;SAP.DE;sell;1;10,00;EUR;0\n")
    assert trades[0].side is TradeSide.SELL


def test_broker_b_missing_fee_defaults_to_zero(tmp_path):
    trades, anomalies = parse_broker_b(tmp_path, "01.04.2026;SAP.DE;Buy;1;10,00;EUR\n")
    assert len(trades) == 1
    assert trades[0].fee == Decimal(0)
    assert anomalies == []


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ("32.13.2026;SAP.DE;Buy;1;10,00;EUR;0", AnomalyReason.BAD_DATE),
        ("01.04.2026;;Buy;1;10,00;EUR;0", AnomalyReason.MISSING_TICKER),
        ("01.04.2026;SAP.DE;hold;1;10,00;EUR;0", AnomalyReason.BAD_SIDE),
        ("01.04.2026;SAP.DE;Buy;1;10,00;XYZ;0", AnomalyReason.UNKNOWN_CURRENCY),
        ("01.04.2026;SAP.DE;Buy;nan;10,00;EUR;0", AnomalyReason.UNPARSEABLE_NUMBER),
        ("01.04.2026;SAP.DE;Buy;0;10,00;EUR;0", AnomalyReason.NON_POSITIVE_QUANTITY),
        ("01.04.2026;SAP.DE;Buy;1;-5,00;EUR;0", AnomalyReason.NON_POSITIVE_PRICE),
    ],
)
def test_broker_b_rejects_invalid_rows(tmp_path, row, reason):
    trades, anomalies = parse_broker_b(tmp_path, row + "\n")

    assert trades == []
    (anomaly,) = anomalies
    assert anomaly.reason == reason
    assert anomaly.source_file == "broker_b.csv"
    assert anomaly.source_row == 2
    assert anomaly.raw == row


def test_broker_b_duplicate_compares_normalized_values(tmp_path):
    body = (
        "01.04.2026;SAP.DE;Buy;10;1 000,00;EUR;1,00\n"
        "01.04.2026; sap.de ;buy;10;1000.00;eur;2,00\n"
    )
    trades, anomalies = parse_broker_b(tmp_path, body)

    assert [trade.source_row for trade in trades] == [2]
    (anomaly,) = anomalies
    assert anomaly.reason == AnomalyReason.DUPLICATE
    assert anomaly.source_row == 3


# --- Broker C --------------------------------------------------------------


def test_broker_c_parses_fills_and_converts_offsets_to_utc(tmp_path):
    payload = broker_c_payload(
        symbol="azn",
        side="B",
        currency="gbp",
        fills=[
            {
                "fill_id": "f-1",
                "executed_at": "2026-04-13T12:49:02+02:00",
                "quantity": "10",
                "price": 104.98,
                "fee": 0.42,
            },
            {
                "fill_id": "f-2",
                "executed_at": "2026-04-13T12:49:02Z",
                "quantity": "5",
                "price": 104.98,
                "fee": 0.21,
            },
        ],
    )
    trades, anomalies = parse_broker_c(tmp_path, payload)

    assert anomalies == []
    assert [trade.source_row for trade in trades] == [1, 2]
    assert [trade.trade_id for trade in trades] == ["C-1", "C-2"]

    first = trades[0]
    assert first.broker == "C"
    assert first.source_file == "broker_c.json"
    assert first.executed_at_utc == datetime(2026, 4, 13, 10, 49, 2, tzinfo=UTC)
    assert first.ticker == "AZN"
    assert first.side is TradeSide.BUY
    assert first.quantity == Decimal(10)
    assert first.price == Decimal("104.98")
    assert first.currency == "GBP"
    assert first.fee == Decimal("0.42")


@pytest.mark.parametrize(
    ("side", "expected"),
    [
        ("BUY", TradeSide.BUY),
        ("buy", TradeSide.BUY),
        ("B", TradeSide.BUY),
        ("SELL", TradeSide.SELL),
        ("Sell", TradeSide.SELL),
        ("S", TradeSide.SELL),
        ("sell", TradeSide.SELL),
    ],
)
def test_broker_c_side_aliases(tmp_path, side, expected):
    trades, anomalies = parse_broker_c(tmp_path, broker_c_payload(side=side))
    assert anomalies == []
    assert trades[0].side is expected


def test_broker_c_missing_fee_defaults_to_zero(tmp_path):
    payload = broker_c_payload(
        fills=[
            {
                "fill_id": "f-1",
                "executed_at": "2026-04-02T11:16:04Z",
                "quantity": "10",
                "price": 100.0,
            }
        ]
    )
    trades, anomalies = parse_broker_c(tmp_path, payload)

    assert len(trades) == 1
    assert trades[0].fee == Decimal(0)
    assert anomalies == []


@pytest.mark.parametrize(
    ("order_overrides", "fill_overrides", "reason"),
    [
        ({}, {"executed_at": "not-a-date"}, AnomalyReason.BAD_DATE),
        ({"symbol": ""}, {}, AnomalyReason.MISSING_TICKER),
        ({"side": "hold"}, {}, AnomalyReason.BAD_SIDE),
        ({"currency": "XYZ"}, {}, AnomalyReason.UNKNOWN_CURRENCY),
        ({}, {"quantity": "1O"}, AnomalyReason.UNPARSEABLE_NUMBER),
        ({}, {"quantity": "0"}, AnomalyReason.NON_POSITIVE_QUANTITY),
        ({}, {"price": -5}, AnomalyReason.NON_POSITIVE_PRICE),
    ],
)
def test_broker_c_rejects_invalid_fills(
    tmp_path, order_overrides, fill_overrides, reason
):
    fill = {
        "fill_id": "f-1",
        "executed_at": "2026-04-02T11:16:04Z",
        "quantity": "10",
        "price": 100.0,
        "fee": 1.0,
    }
    fill.update(fill_overrides)
    payload = broker_c_payload(fills=[fill], **order_overrides)

    trades, anomalies = parse_broker_c(tmp_path, payload)

    assert trades == []
    (anomaly,) = anomalies
    assert anomaly.reason == reason
    assert anomaly.source_file == "broker_c.json"
    assert anomaly.source_row == 1
    assert json.loads(anomaly.raw)["fill_id"] == "f-1"


def test_broker_c_fill_numbers_span_orders_in_document_order(tmp_path):
    payload = {
        "orders": [
            broker_c_order(
                symbol="AAA",
                fills=[
                    {
                        "fill_id": "a-1",
                        "executed_at": "2026-04-02T11:16:04Z",
                        "quantity": "10",
                        "price": 100.0,
                        "fee": 1.0,
                    },
                    {
                        "fill_id": "a-2",
                        "executed_at": "2026-04-02T11:16:05Z",
                        "quantity": "1O",  # invalid, still consumes fill number 2
                        "price": 100.0,
                        "fee": 1.0,
                    },
                ],
            ),
            broker_c_order(
                symbol="BBB",
                side="SELL",
                fills=[
                    {
                        "fill_id": "b-1",
                        "executed_at": "2026-04-03T09:00:00Z",
                        "quantity": "5",
                        "price": 50.0,
                        "fee": 0.5,
                    }
                ],
            ),
        ]
    }
    trades, anomalies = parse_broker_c(tmp_path, payload)

    assert [trade.source_row for trade in trades] == [1, 3]
    assert [trade.trade_id for trade in trades] == ["C-1", "C-3"]
    (anomaly,) = anomalies
    assert anomaly.source_row == 2
    assert anomaly.reason == AnomalyReason.UNPARSEABLE_NUMBER


def test_broker_c_detects_duplicates_within_one_second_of_a_kept_row(tmp_path):
    fills = [
        {
            "fill_id": "1",
            "executed_at": "2026-04-13T12:49:02+02:00",
            "quantity": "10",
            "price": 104.98,
            "fee": 0.42,
        },  # kept
        {
            "fill_id": "2",
            "executed_at": "2026-04-13T12:49:02+02:00",
            "quantity": "10",
            "price": 104.98,
            "fee": 9.99,
        },  # duplicate at +0s (fee ignored)
        {
            "fill_id": "3",
            "executed_at": "2026-04-13T12:49:03+02:00",
            "quantity": "10",
            "price": 104.98,
            "fee": 0.42,
        },  # duplicate at +1s
        {
            "fill_id": "4",
            "executed_at": "2026-04-13T12:49:04+02:00",
            "quantity": "10",
            "price": 104.98,
            "fee": 0.42,
        },  # +2s from the kept row, so kept
    ]
    payload = broker_c_payload(symbol="AZN", side="B", currency="GBP", fills=fills)

    trades, anomalies = parse_broker_c(tmp_path, payload)

    assert [trade.source_row for trade in trades] == [1, 4]
    assert [(a.source_row, a.reason) for a in anomalies] == [
        (2, AnomalyReason.DUPLICATE),
        (3, AnomalyReason.DUPLICATE),
    ]


def test_broker_c_does_not_confuse_sides_when_checking_duplicates(tmp_path):
    payload = broker_c_payload(
        fills=[
            {
                "fill_id": "1",
                "executed_at": "2026-04-13T12:49:02Z",
                "quantity": "10",
                "price": 100.0,
                "fee": 0,
            },
            {
                "fill_id": "2",
                "executed_at": "2026-04-13T12:49:02Z",
                "quantity": "10",
                "price": 100.0,
                "fee": 0,
            },
        ]
    )
    payload["orders"].append(
        broker_c_order(
            side="SELL",
            fills=[
                {
                    "fill_id": "3",
                    "executed_at": "2026-04-13T12:49:02Z",
                    "quantity": "10",
                    "price": 100.0,
                    "fee": 0,
                }
            ],
        )
    )

    trades, anomalies = parse_broker_c(tmp_path, payload)

    assert [(t.source_row, t.side) for t in trades] == [
        (1, TradeSide.BUY),
        (3, TradeSide.SELL),
    ]
    assert [a.source_row for a in anomalies] == [2]


# --- shared behavior -------------------------------------------------------


def test_get_parser_returns_parser_for_broker():
    assert isinstance(get_parser("A"), BrokerAParser)
    assert isinstance(get_parser("b"), BrokerBParser)
    assert isinstance(get_parser("C"), BrokerCParser)


def test_get_parser_rejects_unknown_broker():
    with pytest.raises(ValueError, match="unknown broker"):
        get_parser("D")


def test_anomaly_reason_values_match_spec():
    assert {reason.value for reason in AnomalyReason} == {
        "duplicate",
        "bad_date",
        "missing_ticker",
        "non_positive_quantity",
        "non_positive_price",
        "unknown_currency",
        "bad_side",
        "unparseable_number",
        "sell_exceeds_holdings",
    }


# --- optional integration check against the provided sample data ----------


@pytest.mark.skipif(not SAMPLE_DATA.exists(), reason="sample data is not available")
def test_sample_data_parser_counts():
    a_trades, a_anomalies = BrokerAParser().parse(SAMPLE_DATA / "broker_a.csv")
    b_trades, b_anomalies = BrokerBParser().parse(SAMPLE_DATA / "broker_b.csv")
    c_trades, c_anomalies = BrokerCParser().parse(SAMPLE_DATA / "broker_c.json")

    assert len(a_trades) == 58
    assert [(a.source_row, a.reason) for a in a_anomalies] == [
        (8, AnomalyReason.DUPLICATE),
        (33, AnomalyReason.BAD_DATE),
        (43, AnomalyReason.DUPLICATE),
        (45, AnomalyReason.NON_POSITIVE_QUANTITY),
        (49, AnomalyReason.DUPLICATE),
    ]

    assert len(b_trades) == 51
    assert [(a.source_row, a.reason) for a in b_anomalies] == [
        (15, AnomalyReason.NON_POSITIVE_PRICE),
        (40, AnomalyReason.UNKNOWN_CURRENCY),
        (42, AnomalyReason.MISSING_TICKER),
    ]

    assert len(c_trades) == 50
    assert [(a.source_row, a.reason) for a in c_anomalies] == [
        (7, AnomalyReason.DUPLICATE),
        (9, AnomalyReason.DUPLICATE),
        (10, AnomalyReason.DUPLICATE),
        (19, AnomalyReason.UNPARSEABLE_NUMBER),
        (24, AnomalyReason.BAD_SIDE),
    ]
