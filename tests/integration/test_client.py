"""Integration tests for client.py: the public API end to end"""

import pandas as pd

from markethistorydb import Client, SymbolStatus, TimeFrame
from markethistorydb.db import tables
from tests.integration.conftest import select, settle


def test_setup_fetch_and_read_through_the_public_api(questdb_config, routed_api, no_disk_check):
    client = Client(questdb_config)
    client.setup()
    assert client.fetch(TimeFrame.DAILY, SymbolStatus.ACTIVE, exchange="USA Stocks") == 3
    settle(client._db, "daily_ohlcv")
    df = client.read.ohlcv({"NASDAQ": ["AAPL"], "NYSE": ["IBM"]}, TimeFrame.DAILY)
    assert sorted(set(df.index.get_level_values("symbol_code"))) == ["AAPL", "IBM"]
    assert len(df) == 6
    newest = client.read.newest_of_ohlcv({"NASDAQ": ["AAPL"]}, TimeFrame.DAILY)
    assert newest["timestamp"].iloc[0] == df["close"].xs("AAPL").index.max()

def test_a_fetch_without_filters_stores_what_each_of_the_four_passes_fetched(fresh_db, questdb_config, routed_api,
                                                                             no_disk_check):
    # AAPL, IBM and SPY for each daily pass; the minute passes leave out NYSE ARCA, SPY's venue
    assert Client(questdb_config).fetch(exchange="USA Stocks") == 10
    settle(fresh_db, *tables.TABLE_NAMES_PRICE, *tables.TABLE_NAMES_FUNDAMENTAL)
    assert select(fresh_db, "SELECT name, exchange_code FROM exchange") == [("USA Stocks", "US")]
    stored_symbols = select(fresh_db, "SELECT time_frame, symbol_status, symbol_code, exchange_code FROM symbol")
    assert sorted(stored_symbols) == [
        ("DAILY", "ACTIVE", "AAPL", "NASDAQ"), ("DAILY", "ACTIVE", "IBM", "NYSE"),
        ("DAILY", "ACTIVE", "SPY", "NYSE ARCA"),
        ("DAILY", "DELISTED", "AAPL", "NASDAQ"), ("DAILY", "DELISTED", "IBM", "NYSE"),
        ("DAILY", "DELISTED", "SPY", "NYSE ARCA"),
        ("MINUTE", "ACTIVE", "AAPL", "NASDAQ"), ("MINUTE", "ACTIVE", "IBM", "NYSE"),
        ("MINUTE", "DELISTED", "AAPL", "NASDAQ"), ("MINUTE", "DELISTED", "IBM", "NYSE")]
    # The bars of the sample payloads, which every symbol gets
    assert sorted(select(fresh_db, "SELECT symbol_code, timestamp, close FROM daily_ohlcv")) == [
        (symbol_code, pd.Timestamp(2026, 9, day), close) for symbol_code in ("AAPL", "IBM", "SPY")
        for day, close in ((1, 325.13), (2, 324.96), (3, 328.21))]
    assert sorted(select(fresh_db, "SELECT symbol_code, timestamp, close FROM minute_ohlcv")) == [
        (symbol_code, pd.Timestamp(2025, 9, 24, 8, minute), close) for symbol_code in ("AAPL", "IBM")
        for minute, close in ((0, 254.24), (1, 254.25), (2, 254.25))]
    # Fundamentals exist for the NASDAQ and NYSE symbols only
    for table_name in ("sector", *tables.TABLE_NAMES_FUNDAMENTAL):
        records = select(fresh_db, f"SELECT symbol_code, exchange_code, count() FROM {table_name}")
        num_of_records = 1 if table_name == "sector" else 2
        assert sorted(records) == [("AAPL", "NASDAQ", num_of_records), ("IBM", "NYSE", num_of_records)], table_name
