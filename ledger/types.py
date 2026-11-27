from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum, auto
from typing import Literal

BROKER = Literal["A", "B", "C"]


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


@dataclass(frozen=True)
class Trade:
    trade_id: str
    broker: str
    executed_at_utc: datetime
    ticker: str
    side: str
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


@dataclass(frozen=True)
class ExchangeRates:
    base: str
    date: date
    rates: dict[str, Decimal]
