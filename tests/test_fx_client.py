import os
from datetime import date
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import pytest

from ledger.fx_client import FXClient, FXError, rate_for

PAYLOAD = {
    "amount": 1.0,
    "base": "USD",
    "start_date": "2026-03-25",
    "end_date": "2026-04-07",
    "rates": {
        "2026-04-01": {"CHF": 0.8, "EUR": 0.9, "GBP": 0.75, "PLN": 4.0},
        "2026-04-02": {"CHF": 0.79, "EUR": 0.89, "GBP": 0.74, "PLN": 3.9},
        "2026-04-07": {"CHF": 0.81, "EUR": 0.91, "GBP": 0.76, "PLN": 4.1},
    },
}


def test_batches_one_range_request_and_inverts_to_usd_per_unit():
    calls: list[str] = []
    client = FXClient(
        base_url="https://fx.test/v1",
        http_get=lambda url: calls.append(url) or PAYLOAD,
    )

    table = client.get_usd_rates(
        date(2026, 4, 1), date(2026, 4, 7), {"EUR", "USD", "PLN"}
    )

    assert len(calls) == 1
    parsed = urlparse(calls[0])
    assert parsed.path == "/v1/2026-03-25..2026-04-07"
    assert parse_qs(parsed.query) == {"base": ["USD"], "symbols": ["EUR,PLN"]}

    assert set(table[date(2026, 4, 1)]) == {"EUR", "PLN"}
    assert table[date(2026, 4, 1)]["EUR"] == Decimal(1) / Decimal("0.9")
    assert table[date(2026, 4, 1)]["PLN"] == Decimal(1) / Decimal("4.0")
    assert "USD" not in table[date(2026, 4, 1)]


def test_empty_or_usd_only_requests_make_no_http_call():
    calls: list[str] = []
    client = FXClient(http_get=lambda url: calls.append(url) or PAYLOAD)

    assert client.get_usd_rates(date(2026, 4, 1), date(2026, 4, 7), []) == {}
    assert client.get_usd_rates(date(2026, 4, 1), date(2026, 4, 7), {"USD"}) == {}
    assert calls == []


def test_identical_requests_are_cached():
    calls: list[str] = []
    client = FXClient(http_get=lambda url: calls.append(url) or PAYLOAD)

    client.get_usd_rates(date(2026, 4, 1), date(2026, 4, 7), {"EUR"})
    client.get_usd_rates(date(2026, 4, 1), date(2026, 4, 7), {"USD", "EUR"})

    assert len(calls) == 1


def test_rate_for_uses_latest_earlier_rate():
    table = {
        date(2026, 4, 1): {"EUR": Decimal("1.2")},
        date(2026, 4, 7): {"EUR": Decimal("1.3")},
    }

    assert rate_for(table, date(2026, 4, 6), "EUR") == (
        Decimal("1.2"),
        date(2026, 4, 1),
    )
    assert rate_for(table, date(2026, 4, 7), "EUR") == (
        Decimal("1.3"),
        date(2026, 4, 7),
    )
    assert rate_for(table, date(2026, 4, 8), "EUR") == (
        Decimal("1.3"),
        date(2026, 4, 7),
    )


def test_usd_always_has_rate_one_and_the_trade_date():
    assert rate_for({}, date(2026, 4, 6), "USD") == (Decimal(1), date(2026, 4, 6))
    assert rate_for({}, date(2026, 4, 6), " usd ") == (Decimal(1), date(2026, 4, 6))


def test_rate_for_fails_when_no_earlier_rate_exists():
    table = {date(2026, 4, 1): {"EUR": Decimal("1.2")}}

    with pytest.raises(FXError, match="no EUR rate on or before 2026-03-31"):
        rate_for(table, date(2026, 3, 31), "EUR")
    with pytest.raises(FXError, match="no GBP rate"):
        rate_for(table, date(2026, 4, 7), "GBP")


def test_malformed_rate_entries_are_skipped():
    payload = {
        "rates": {
            "2026-04-01": {"EUR": 0.9, "CHF": 0, "GBP": "bad"},
            "not-a-date": {"EUR": 0.8},
            "2026-04-02": "not-a-dict",
            "2026-04-03": {"PLN": 4.0},
        }
    }
    client = FXClient(http_get=lambda url: payload)

    table = client.get_usd_rates(
        date(2026, 4, 1), date(2026, 4, 3), {"EUR", "CHF", "GBP", "PLN"}
    )

    assert set(table) == {date(2026, 4, 1), date(2026, 4, 3)}
    assert set(table[date(2026, 4, 1)]) == {"EUR"}
    assert set(table[date(2026, 4, 3)]) == {"PLN"}


def test_unexpected_payload_raises_fx_error():
    client = FXClient(http_get=lambda url: {"not": "rates"})

    with pytest.raises(FXError, match="unexpected FX response"):
        client.get_usd_rates(date(2026, 4, 1), date(2026, 4, 7), {"EUR"})


def test_transport_errors_are_wrapped_in_fx_error():
    def boom(url: str) -> dict:
        raise ValueError("boom")

    client = FXClient(http_get=boom)

    with pytest.raises(FXError, match="boom"):
        client.get_usd_rates(date(2026, 4, 1), date(2026, 4, 7), {"EUR"})


@pytest.mark.skipif(
    os.environ.get("LEDGER_LIVE_FX") != "1",
    reason="set LEDGER_LIVE_FX=1 to run the live Frankfurter test",
)
def test_live_frankfurter_returns_rates_and_handles_easter_monday():
    client = FXClient()

    table = client.get_usd_rates(date(2026, 4, 1), date(2026, 4, 7), {"EUR"})

    assert date(2026, 4, 1) in table
    assert Decimal("1.1") < table[date(2026, 4, 1)]["EUR"] < Decimal("1.3")

    rate, rate_date = rate_for(table, date(2026, 4, 6), "EUR")  # Easter Monday
    assert rate_date == date(2026, 4, 2)
    assert rate == table[date(2026, 4, 2)]["EUR"]
