"""
Integration tests for the series several runs store together: each holds every bar of the
provider's series exactly once (PRICES-S09)
"""

from collections.abc import Callable
from datetime import datetime, time, timedelta

import pytest

from markethistorydb import Client, SymbolStatus, TimeFrame
from markethistorydb.db import Database
from markethistorydb.errors import UserInterruptError
from tests.fakes import FakeSeriesApi, load_payload
from tests.integration.conftest import count, select, settle

# Columns of a bar besides its timestamp, named alike in the tables and in the provider's answers
_DAILY_VALUES = ("open", "high", "low", "close", "adjusted_close", "volume")
_MINUTE_VALUES = ("open", "high", "low", "close", "volume")


@pytest.fixture
def client(fresh_db, questdb_config, series_api, no_disk_check) -> Client:
    """
    Builds a client on the empty test database whose provider serves fixed price series and has no
    fundamentals, which these tests don't look at and whose writes take most of a run's time.

    :param fresh_db: Database interfaces on the empty tables, which the client uses too
    :param questdb_config: Config of the test instance
    :param series_api: Fake provider
    :param no_disk_check: pytest fixture that skips the check of the free disk space
    :return: The client
    """
    series_api.override("/fundamentals/", {})
    return Client(questdb_config)


def _list_symbols(series_api: FakeSeriesApi, *symbol_codes: str):
    """
    Makes the provider list these symbols for USA Stocks, in this order, all on NASDAQ.

    :param series_api: Fake provider
    :param symbol_codes: Codes of the symbols
    """
    sample = load_payload("exchange-symbol-list")[0]
    series_api.override("/exchange-symbol-list/", [sample | {"Code": code} for code in symbol_codes])


def _fetch(client: Client, db: Database, time_frame: TimeFrame | None = None,
           should_stop: Callable[[], bool] | None = None):
    """
    Fetches the active symbols of USA Stocks and waits until the stored bars can be read, since
    the next run starts after the newest bar it finds.

    :param client: Client to fetch with
    :param db: Database interfaces on the test instance
    :param time_frame: Time frame of the only pass (a daily and then a minute pass if unset)
    :param should_stop: Stop function of the fetch
    :raises UserInterruptError: If *should_stop* returned True
    """
    try:
        client.fetch(time_frame, SymbolStatus.ACTIVE, "USA Stocks", should_stop)
    finally:
        settle(db, "daily_ohlcv", "minute_ohlcv")


def _stored(db: Database, table_name: str, value_columns: tuple[str, ...], symbol_code: str) -> list[tuple]:
    """
    Reads every stored bar of a symbol, whatever its exchange.

    :param db: Database interfaces on the test instance
    :param table_name: Price table to read
    :param value_columns: Columns to read besides the timestamp
    :param symbol_code: Symbol the bars belong to
    :return: Timestamp and values of each bar, oldest first
    """
    return select(db, f"SELECT timestamp, {', '.join(value_columns)} FROM {table_name} "
                      "WHERE symbol_code = %s ORDER BY timestamp", symbol_code)


def _assert_daily_series_is_complete(db: Database, series_api: FakeSeriesApi, symbol_code: str):
    """
    Checks that a symbol's stored daily bars are the provider's, each once.

    :param db: Database interfaces on the test instance
    :param series_api: Fake provider
    :param symbol_code: Symbol the bars belong to
    """
    served = [(datetime.fromisoformat(bar["date"]), *(bar[name] for name in _DAILY_VALUES))
              for bar in series_api.daily_series(symbol_code)]
    assert _stored(db, "daily_ohlcv", _DAILY_VALUES, symbol_code) == served


def _assert_minute_series_is_complete(db: Database, series_api: FakeSeriesApi, symbol_code: str):
    """
    Checks that a symbol's stored minute bars are the provider's up to 00:00 UTC of the current
    day, where a minute request ends, each once.

    :param db: Database interfaces on the test instance
    :param series_api: Fake provider
    :param symbol_code: Symbol the bars belong to
    """
    end = datetime.combine(series_api.now.date(), time.min)
    served = [(datetime.fromisoformat(bar["datetime"]), *(bar[name] for name in _MINUTE_VALUES))
              for bar in series_api.minute_series(symbol_code)]
    assert _stored(db, "minute_ohlcv", _MINUTE_VALUES, symbol_code) == [bar for bar in served if bar[0] <= end]


def test_two_incremental_minute_runs_store_the_series_without_gap_or_duplicate(client, fresh_db, series_api):
    _list_symbols(series_api, "AAPL")
    _fetch(client, fresh_db, TimeFrame.MINUTE)
    _assert_minute_series_is_complete(fresh_db, series_api, "AAPL")
    # The history from 2005 on in four windows, then only the new day: requesting the history
    # again would store the same bars, since the table deduplicates
    assert len(series_api.urls("/intraday/")) == 4
    series_api.now += timedelta(days=1)
    _fetch(client, fresh_db, TimeFrame.MINUTE)
    assert len(series_api.urls("/intraday/")) == 5
    _assert_minute_series_is_complete(fresh_db, series_api, "AAPL")

def test_runs_that_were_stopped_or_failed_leave_no_gap_once_a_run_completes(client, fresh_db, series_api):
    symbol_codes = ["AAPL", "MSFT", "IBM"]
    _list_symbols(series_api, *symbol_codes)
    # Stopped once the first symbol's bars were requested, so before the second symbol
    with pytest.raises(UserInterruptError):
        _fetch(client, fresh_db, should_stop=lambda: bool(series_api.urls("/eod/")))
    assert [count(fresh_db, "daily_ohlcv", "symbol_code = %s", code) > 0 for code in symbol_codes] == [
        True, False, False]

    # The third window is the first one with bars, and a fourth one with bars follows it
    series_api.now += timedelta(days=1)
    series_api.break_request("/intraday/MSFT.US", 3)
    _fetch(client, fresh_db)
    assert [count(fresh_db, "minute_ohlcv", "symbol_code = %s", code) > 0 for code in symbol_codes] == [
        True, False, True]

    series_api.now += timedelta(days=1)
    _fetch(client, fresh_db)
    for code in symbol_codes:
        _assert_daily_series_is_complete(fresh_db, series_api, code)
        _assert_minute_series_is_complete(fresh_db, series_api, code)
