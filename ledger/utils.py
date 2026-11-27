"""Shared helpers for parsing, formatting and output."""

import csv
from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ledger.types import Anomaly, AnomalyReason, ParsedTrade, TradeSide

KNOWN_CURRENCIES = {"USD", "EUR", "PLN", "CHF", "GBP"}

SIDE_ALIASES = {
    "B": TradeSide.BUY,
    "BUY": TradeSide.BUY,
    "S": TradeSide.SELL,
    "SELL": TradeSide.SELL,
}


def reject(
    anomalies: list[Anomaly],
    source_file: str,
    source_row: int,
    raw: str,
    reason: AnomalyReason,
) -> None:
    anomalies.append(
        Anomaly(
            source_file=source_file,
            source_row=source_row,
            reason=reason,
            raw=raw,
        )
    )


def cell(row: list[str], index: int) -> str:
    return row[index] if index < len(row) else ""


def parse_date(value: str, fmt: str) -> datetime | None:
    try:
        parsed = datetime.strptime(value.strip(), fmt)
    except (TypeError, ValueError):
        return None
    return parsed.replace(tzinfo=UTC)


def parse_iso_utc(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_side(value) -> TradeSide | None:
    if value is None:
        return None
    return SIDE_ALIASES.get(str(value).strip().upper())


def parse_currency(value) -> str:
    if value is None:
        return ""
    return str(value).strip().upper()


def normalise_ticker(value) -> str:
    if value is None:
        return ""
    ticker = str(value).strip().upper()
    if not ticker:
        return ""
    # Broker B adds exchange suffixes such as AAPL.US or ASML.NL.
    return ticker.split(".", 1)[0].strip()


def parse_decimal(value) -> Decimal:
    if value is None:
        raise ValueError("missing number")

    text = str(value).strip().replace("\u00a0", " ")
    text = "".join(text.split())  # strip ordinary and thousands spaces
    if not text:
        raise ValueError("empty number")

    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            # 1.179,46 -> 1179.46
            text = text.replace(".", "").replace(",", ".")
        else:
            # 1,179.46 -> 1179.46
            text = text.replace(",", "")
    elif "," in text:
        # 1179,46 -> 1179.46
        text = text.replace(",", ".")

    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"invalid number: {value!r}") from exc

    if not number.is_finite():
        raise ValueError(f"non-finite number: {value!r}")
    return number


def parse_optional_decimal(value) -> Decimal:
    if value is None:
        return Decimal(0)
    if isinstance(value, str) and not value.strip():
        return Decimal(0)
    return parse_decimal(value)


def drop_duplicates(
    trades: list[ParsedTrade],
    anomalies: list[Anomaly],
) -> list[ParsedTrade]:
    kept: list[ParsedTrade] = []
    for trade in trades:
        if any(is_duplicate(trade, other) for other in kept):
            anomalies.append(
                Anomaly(
                    source_file=trade.source_file,
                    source_row=trade.source_row,
                    reason=AnomalyReason.DUPLICATE,
                    raw=trade.raw,
                )
            )
        else:
            kept.append(trade)
    return kept


def is_duplicate(a: ParsedTrade, b: ParsedTrade) -> bool:
    if (
        a.broker != b.broker
        or a.ticker != b.ticker
        or a.side != b.side
        or a.quantity != b.quantity
        or a.price != b.price
    ):
        return False
    return abs((a.executed_at_utc - b.executed_at_utc).total_seconds()) <= 1


def sort_anomalies(anomalies: list[Anomaly]) -> None:
    anomalies.sort(key=lambda anomaly: (anomaly.source_file, anomaly.source_row))


def write_csv(
    path: Path, header: Iterable[str], rows: Iterable[Iterable[object]]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def format_utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_decimal(value: Decimal) -> str:
    # "f" avoids scientific notation for very small/large Decimal values.
    return format(value, "f")


def format_fixed(value: Decimal, places: int) -> str:
    return format(value, f".{places}f")
