import json
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ledger.types import RateTable

DEFAULT_BASE_URL = "https://api.frankfurter.dev/v1"
_LOOKBACK_DAYS = 7


class FXError(RuntimeError):
    """Raised when rates cannot be fetched or resolved."""


def _http_get_json(url: str) -> dict:
    request = Request(url, headers={"User-Agent": "multi-broker-ledger/0.1"})
    try:
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise FXError(f"failed to fetch FX rates from {url}: {exc}") from exc


class FXClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        http_get: Callable[[str], dict] | None = None,
    ):
        self._base_url = base_url.rstrip("/")
        self._http_get = http_get or _http_get_json
        self._cache: dict[tuple[date, date, tuple[str, ...]], RateTable] = {}

    def get_usd_rates(
        self, start: date, end: date, currencies: Iterable[str]
    ) -> RateTable:
        wanted = tuple(
            sorted(
                {
                    str(currency).strip().upper()
                    for currency in currencies
                    if str(currency).strip().upper() != "USD"
                }
            )
        )
        if not wanted:
            return {}

        fetch_start = start - timedelta(days=_LOOKBACK_DAYS)
        key = (fetch_start, end, wanted)
        if key in self._cache:
            return self._cache[key]

        query = urlencode({"base": "USD", "symbols": ",".join(wanted)})
        url = f"{self._base_url}/{fetch_start.isoformat()}..{end.isoformat()}?{query}"
        try:
            payload = self._http_get(url)
        except FXError:
            raise
        except Exception as exc:
            raise FXError(f"failed to fetch FX rates from {url}: {exc}") from exc

        raw_rates = payload.get("rates") if isinstance(payload, dict) else None
        if not isinstance(raw_rates, dict):
            raise FXError(f"unexpected FX response from {url}")

        table: RateTable = {}
        for rate_date_text, day in raw_rates.items():
            try:
                rate_date = date.fromisoformat(rate_date_text)
            except (TypeError, ValueError):
                continue
            if not isinstance(day, dict):
                continue

            converted: dict[str, Decimal] = {}
            for currency in wanted:
                if currency not in day:
                    continue
                try:
                    per_usd = Decimal(str(day[currency]))
                except InvalidOperation:
                    continue
                if per_usd <= 0:
                    continue
                converted[currency] = Decimal(1) / per_usd
            if converted:
                table[rate_date] = converted

        self._cache[key] = table
        return table


def rate_for(table: RateTable, trade_date: date, currency: str) -> tuple[Decimal, date]:
    currency = currency.strip().upper()
    if currency == "USD":
        return Decimal(1), trade_date

    candidates = [
        rate_date
        for rate_date, rates in table.items()
        if rate_date <= trade_date and currency in rates
    ]
    if not candidates:
        raise FXError(f"no {currency} rate on or before {trade_date}")

    rate_date = max(candidates)
    return table[rate_date][currency], rate_date
