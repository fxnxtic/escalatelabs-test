import csv
import json
from pathlib import Path
from typing import Protocol

from ledger.types import Anomaly, AnomalyReason, ParsedTrade
from ledger.utils import (
    KNOWN_CURRENCIES,
    cell,
    drop_duplicates,
    normalise_ticker,
    parse_currency,
    parse_date,
    parse_decimal,
    parse_iso_utc,
    parse_optional_decimal,
    parse_side,
    reject,
    sort_anomalies,
)


class BaseParser(Protocol):
    broker: str

    def parse(self, path: Path) -> tuple[list[ParsedTrade], list[Anomaly]]: ...


class _CsvParser:
    broker: str
    delimiter: str

    def parse(self, path: Path) -> tuple[list[ParsedTrade], list[Anomaly]]:
        trades: list[ParsedTrade] = []
        anomalies: list[Anomaly] = []
        raw_by_row: dict[int, str] = {}

        with path.open(newline="", encoding="utf-8-sig") as f:
            for source_row, line in enumerate(f, start=1):
                if source_row == 1:  # header
                    continue
                if not line.strip():  # blank lines still count for source_row
                    continue

                raw = line.rstrip("\r\n")
                row = next(csv.reader([raw], delimiter=self.delimiter), [])
                trade = self._parse_row(row, source_row, path, anomalies, raw)
                if trade is None:
                    continue

                trades.append(trade)
                raw_by_row[source_row] = raw

        trades = drop_duplicates(trades, raw_by_row, anomalies)
        sort_anomalies(anomalies)
        return trades, anomalies

    def _parse_row(
        self,
        row: list[str],
        source_row: int,
        path: Path,
        anomalies: list[Anomaly],
        raw: str,
    ) -> ParsedTrade | None: ...

    @staticmethod
    def _reject(
        anomalies: list[Anomaly],
        path: Path,
        source_row: int,
        raw: str,
        reason: AnomalyReason,
    ) -> None:
        reject(anomalies, path.name, source_row, raw, reason)


class BrokerAParser(_CsvParser):
    """US style: MM/DD/YYYY, comma separated, amounts in USD."""

    broker = "A"
    delimiter = ","

    def _parse_row(self, row, source_row, path, anomalies, raw):
        executed_at = parse_date(cell(row, 0), "%m/%d/%Y")
        if executed_at is None:
            self._reject(anomalies, path, source_row, raw, AnomalyReason.BAD_DATE)
            return None

        ticker = normalise_ticker(cell(row, 1))
        if not ticker:
            self._reject(anomalies, path, source_row, raw, AnomalyReason.MISSING_TICKER)
            return None

        side = parse_side(cell(row, 2))
        if side is None:
            self._reject(anomalies, path, source_row, raw, AnomalyReason.BAD_SIDE)
            return None

        try:
            quantity = parse_decimal(cell(row, 3))
            price = parse_decimal(cell(row, 4))
            fee = parse_optional_decimal(cell(row, 5))
        except ValueError:
            self._reject(
                anomalies, path, source_row, raw, AnomalyReason.UNPARSEABLE_NUMBER
            )
            return None

        if quantity <= 0:
            self._reject(
                anomalies, path, source_row, raw, AnomalyReason.NON_POSITIVE_QUANTITY
            )
            return None
        if price <= 0:
            self._reject(
                anomalies, path, source_row, raw, AnomalyReason.NON_POSITIVE_PRICE
            )
            return None

        return ParsedTrade(
            trade_id=f"A-{source_row}",
            broker=self.broker,
            executed_at_utc=executed_at,
            ticker=ticker,
            side=side,
            quantity=quantity,
            price=price,
            currency="USD",
            fee=fee,
            source_file=path.name,
            source_row=source_row,
        )


class BrokerBParser(_CsvParser):
    """EU style: DD.MM.YYYY, semicolon separated, decimal comma, EUR/PLN/CHF."""

    broker = "B"
    delimiter = ";"

    def _parse_row(self, row, source_row, path, anomalies, raw):
        executed_at = parse_date(cell(row, 0), "%d.%m.%Y")
        if executed_at is None:
            self._reject(anomalies, path, source_row, raw, AnomalyReason.BAD_DATE)
            return None

        ticker = normalise_ticker(cell(row, 1))
        if not ticker:
            self._reject(anomalies, path, source_row, raw, AnomalyReason.MISSING_TICKER)
            return None

        side = parse_side(cell(row, 2))
        if side is None:
            self._reject(anomalies, path, source_row, raw, AnomalyReason.BAD_SIDE)
            return None

        currency = parse_currency(cell(row, 5))
        if currency not in KNOWN_CURRENCIES:
            self._reject(
                anomalies, path, source_row, raw, AnomalyReason.UNKNOWN_CURRENCY
            )
            return None

        try:
            quantity = parse_decimal(cell(row, 3))
            price = parse_decimal(cell(row, 4))
            fee = parse_optional_decimal(cell(row, 6))
        except ValueError:
            self._reject(
                anomalies, path, source_row, raw, AnomalyReason.UNPARSEABLE_NUMBER
            )
            return None

        if quantity <= 0:
            self._reject(
                anomalies, path, source_row, raw, AnomalyReason.NON_POSITIVE_QUANTITY
            )
            return None
        if price <= 0:
            self._reject(
                anomalies, path, source_row, raw, AnomalyReason.NON_POSITIVE_PRICE
            )
            return None

        return ParsedTrade(
            trade_id=f"B-{source_row}",
            broker=self.broker,
            executed_at_utc=executed_at,
            ticker=ticker,
            side=side,
            quantity=quantity,
            price=price,
            currency=currency,
            fee=fee,
            source_file=path.name,
            source_row=source_row,
        )


class BrokerCParser:
    """Orders with fills: ISO timestamps with offsets, sides in mixed case/short form."""

    broker = "C"

    def parse(self, path: Path) -> tuple[list[ParsedTrade], list[Anomaly]]:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        orders = payload.get("orders", []) if isinstance(payload, dict) else payload

        trades: list[ParsedTrade] = []
        anomalies: list[Anomaly] = []
        raw_by_row: dict[int, str] = {}
        fill_number = 0

        for order in orders or []:
            order = order if isinstance(order, dict) else {}
            ticker = normalise_ticker(order.get("symbol"))
            side = parse_side(order.get("side"))
            currency = parse_currency(order.get("currency"))

            for fill in order.get("fills") or []:
                fill_number += 1
                fill = fill if isinstance(fill, dict) else {}
                raw = json.dumps(fill, ensure_ascii=False, separators=(",", ":"))

                executed_at = parse_iso_utc(fill.get("executed_at"))
                if executed_at is None:
                    reject(
                        anomalies, path.name, fill_number, raw, AnomalyReason.BAD_DATE
                    )
                    continue

                if not ticker:
                    reject(
                        anomalies,
                        path.name,
                        fill_number,
                        raw,
                        AnomalyReason.MISSING_TICKER,
                    )
                    continue

                if side is None:
                    reject(
                        anomalies, path.name, fill_number, raw, AnomalyReason.BAD_SIDE
                    )
                    continue

                if currency not in KNOWN_CURRENCIES:
                    reject(
                        anomalies,
                        path.name,
                        fill_number,
                        raw,
                        AnomalyReason.UNKNOWN_CURRENCY,
                    )
                    continue

                try:
                    quantity = parse_decimal(fill.get("quantity"))
                    price = parse_decimal(fill.get("price"))
                    fee = parse_optional_decimal(fill.get("fee"))
                except ValueError:
                    reject(
                        anomalies,
                        path.name,
                        fill_number,
                        raw,
                        AnomalyReason.UNPARSEABLE_NUMBER,
                    )
                    continue

                if quantity <= 0:
                    reject(
                        anomalies,
                        path.name,
                        fill_number,
                        raw,
                        AnomalyReason.NON_POSITIVE_QUANTITY,
                    )
                    continue
                if price <= 0:
                    reject(
                        anomalies,
                        path.name,
                        fill_number,
                        raw,
                        AnomalyReason.NON_POSITIVE_PRICE,
                    )
                    continue

                trade = ParsedTrade(
                    trade_id=f"C-{fill_number}",
                    broker=self.broker,
                    executed_at_utc=executed_at,
                    ticker=ticker,
                    side=side,
                    quantity=quantity,
                    price=price,
                    currency=currency,
                    fee=fee,
                    source_file=path.name,
                    source_row=fill_number,
                )
                trades.append(trade)
                raw_by_row[fill_number] = raw

        trades = drop_duplicates(trades, raw_by_row, anomalies)
        sort_anomalies(anomalies)
        return trades, anomalies


PARSERS: dict[str, type[BaseParser]] = {
    "A": BrokerAParser,
    "B": BrokerBParser,
    "C": BrokerCParser,
}


def get_parser(broker: str) -> BaseParser:
    try:
        return PARSERS[broker.strip().upper()]()
    except KeyError as exc:
        raise ValueError(f"unknown broker: {broker!r}") from exc
