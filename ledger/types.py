from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum, auto
from typing import Literal

BROKER = Literal["A", "B", "C"]

# Rates keyed by rate date, then currency, as USD per 1 unit of that currency.
RateTable = dict[date, dict[str, Decimal]]

LEDGER_HEADER = (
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
)

PNL_HEADER = (
    "ticker",
    "buys",
    "sells",
    "quantity_bought",
    "quantity_sold",
    "realized_pnl_usd",
    "fees_usd",
    "open_quantity",
)

ANOMALIES_HEADER = ("source_file", "source_row", "reason", "raw")


class AnomalyReason(StrEnum):
    DUPLICATE = auto()
    BAD_DATE = auto()
    MISSING_TICKER = auto()
    NON_POSITIVE_QUANTITY = auto()
    NON_POSITIVE_PRICE = auto()
    UNKNOWN_CURRENCY = auto()
    BAD_SIDE = auto()
    UNPARSEABLE_NUMBER = auto()
    SELL_EXCEEDS_HOLDINGS = auto()


class TradeSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


@dataclass(frozen=True)
class ParsedTrade:
    trade_id: str
    broker: str
    executed_at_utc: datetime
    ticker: str
    side: TradeSide
    quantity: Decimal
    price: Decimal
    currency: str
    fee: Decimal
    source_file: str
    source_row: int
    raw: str


@dataclass(frozen=True)
class Trade:
    trade_id: str
    broker: str
    executed_at_utc: datetime
    ticker: str
    side: TradeSide
    quantity: Decimal
    price: Decimal
    currency: str
    fee: Decimal
    price_usd: Decimal
    fee_usd: Decimal
    fx_rate: Decimal
    fx_date: date
    source_file: str
    source_row: int


@dataclass(frozen=True)
class PnL:
    ticker: str
    buys: int
    sells: int
    quantity_bought: Decimal
    quantity_sold: Decimal
    realized_pnl_usd: Decimal
    fees_usd: Decimal
    open_quantity: Decimal


@dataclass(frozen=True)
class Anomaly:
    source_file: str
    source_row: int
    reason: AnomalyReason
    raw: str
