from collections import defaultdict, deque
from decimal import Decimal
from pathlib import Path

from ledger.fx_client import FXClient, rate_for
from ledger.parsers import get_parser
from ledger.types import (
    ANOMALIES_HEADER,
    BROKER,
    LEDGER_HEADER,
    PNL_HEADER,
    Anomaly,
    AnomalyReason,
    ParsedTrade,
    PnL,
    RateTable,
    Trade,
    TradeSide,
)
from ledger.utils import format_decimal, format_fixed, format_utc, write_csv


class Ledger:
    def __init__(self, fx_client: FXClient | None = None):
        self.fx_client = fx_client or FXClient()

        self.parsed_trades: list[ParsedTrade] = []
        self.trades: list[Trade] = []
        self.pnl: list[PnL] = []
        self.anomalies: list[Anomaly] = []

        self._parse_anomalies: list[Anomaly] = []
        self._pnl_anomalies: list[Anomaly] = []
        self._raw_by_trade_id: dict[str, str] = {}
        self._finalized = False

    def import_trades(self, trades: list[ParsedTrade]) -> None:
        self.parsed_trades.extend(trades)
        for trade in trades:
            self._raw_by_trade_id[trade.trade_id] = trade.raw
        self._finalized = False

    def import_from_broker(self, broker: BROKER, file: Path) -> list[Anomaly]:
        trades, anomalies = get_parser(broker).parse(file)
        self.import_trades(trades)
        self._parse_anomalies.extend(anomalies)
        self.anomalies = list(self._parse_anomalies)
        self._finalized = False
        return anomalies

    def finalize(self) -> None:
        if self._finalized:
            return

        rate_table = self._load_rates()
        converted = [
            self._convert_trade(trade, rate_table) for trade in self.parsed_trades
        ]
        self.trades = sorted(
            converted, key=lambda trade: (trade.executed_at_utc, trade.trade_id)
        )

        self.pnl, self._pnl_anomalies = self._compute_pnl()
        self.anomalies = sorted(
            [*self._parse_anomalies, *self._pnl_anomalies],
            key=lambda anomaly: (anomaly.source_file, anomaly.source_row),
        )
        self._finalized = True

    def _load_rates(self) -> RateTable:
        non_usd = [trade for trade in self.parsed_trades if trade.currency != "USD"]
        if not non_usd:
            return {}

        start = min(trade.executed_at_utc.date() for trade in non_usd)
        end = max(trade.executed_at_utc.date() for trade in non_usd)
        currencies = {trade.currency for trade in non_usd}
        return self.fx_client.get_usd_rates(start, end, currencies)

    @staticmethod
    def _convert_trade(trade: ParsedTrade, rate_table: RateTable) -> Trade:
        trade_date = trade.executed_at_utc.date()
        fx_rate, fx_date = rate_for(rate_table, trade_date, trade.currency)
        return Trade(
            trade_id=trade.trade_id,
            broker=trade.broker,
            executed_at_utc=trade.executed_at_utc,
            ticker=trade.ticker,
            side=trade.side,
            quantity=trade.quantity,
            price=trade.price,
            currency=trade.currency,
            fee=trade.fee,
            price_usd=trade.price * fx_rate,
            fee_usd=trade.fee * fx_rate,
            fx_rate=fx_rate,
            fx_date=fx_date,
            source_file=trade.source_file,
            source_row=trade.source_row,
        )

    def _compute_pnl(self) -> tuple[list[PnL], list[Anomaly]]:
        lots: dict[str, deque[list[Decimal]]] = defaultdict(deque)
        buys: dict[str, int] = defaultdict(int)
        sells: dict[str, int] = defaultdict(int)
        bought: dict[str, Decimal] = defaultdict(Decimal)
        sold: dict[str, Decimal] = defaultdict(Decimal)
        matched: dict[str, Decimal] = defaultdict(Decimal)
        realized: dict[str, Decimal] = defaultdict(Decimal)
        fees: dict[str, Decimal] = defaultdict(Decimal)
        anomalies: list[Anomaly] = []

        for trade in self.trades:
            ticker = trade.ticker
            fees[ticker] += trade.fee_usd

            if trade.side == TradeSide.BUY:
                buys[ticker] += 1
                bought[ticker] += trade.quantity
                lots[ticker].append([trade.quantity, trade.price_usd])
                continue

            sells[ticker] += 1
            sold[ticker] += trade.quantity
            remaining = trade.quantity

            while remaining > 0 and lots[ticker]:
                lot = lots[ticker][0]
                quantity = min(remaining, lot[0])
                realized[ticker] += quantity * (trade.price_usd - lot[1])
                lot[0] -= quantity
                remaining -= quantity
                matched[ticker] += quantity
                if lot[0] == 0:
                    lots[ticker].popleft()

            if remaining > 0:
                anomalies.append(
                    Anomaly(
                        source_file=trade.source_file,
                        source_row=trade.source_row,
                        reason=AnomalyReason.SELL_EXCEEDS_HOLDINGS,
                        raw=self._raw_by_trade_id.get(trade.trade_id, ""),
                    )
                )

        results = [
            PnL(
                ticker=ticker,
                buys=buys[ticker],
                sells=sells[ticker],
                quantity_bought=bought[ticker],
                quantity_sold=sold[ticker],
                realized_pnl_usd=realized[ticker] - fees[ticker],
                fees_usd=fees[ticker],
                open_quantity=bought[ticker] - matched[ticker],
            )
            for ticker in sorted(fees)
        ]
        return results, anomalies

    def export_trades(self, path: Path) -> None:
        self.finalize()
        write_csv(
            path,
            LEDGER_HEADER,
            (
                [
                    trade.trade_id,
                    trade.broker,
                    format_utc(trade.executed_at_utc),
                    trade.ticker,
                    trade.side.value,
                    format_decimal(trade.quantity),
                    format_decimal(trade.price),
                    trade.currency,
                    format_decimal(trade.fee),
                    format_fixed(trade.price_usd, 4),
                    format_fixed(trade.fee_usd, 4),
                    format_fixed(trade.fx_rate, 6),
                    trade.fx_date.isoformat(),
                    trade.source_file,
                    trade.source_row,
                ]
                for trade in self.trades
            ),
        )

    def export_pnl(self, path: Path) -> None:
        self.finalize()
        write_csv(
            path,
            PNL_HEADER,
            (
                [
                    row.ticker,
                    row.buys,
                    row.sells,
                    format_decimal(row.quantity_bought),
                    format_decimal(row.quantity_sold),
                    format_fixed(row.realized_pnl_usd, 2),
                    format_fixed(row.fees_usd, 2),
                    format_decimal(row.open_quantity),
                ]
                for row in self.pnl
            ),
        )

    def export_anomalies(self, path: Path) -> None:
        self.finalize()
        write_csv(
            path,
            ANOMALIES_HEADER,
            (
                [
                    anomaly.source_file,
                    anomaly.source_row,
                    anomaly.reason.value,
                    anomaly.raw,
                ]
                for anomaly in self.anomalies
            ),
        )
