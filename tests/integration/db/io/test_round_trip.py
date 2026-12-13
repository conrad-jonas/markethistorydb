"""
Integration tests for the round trip of bars: bars written with Insert.ohlcv and read back with
Read.ohlcv equal the bars written (STORAGE-S22)
"""

import pandas as pd
from pandas.testing import assert_frame_equal

from markethistorydb.db import tables
from markethistorydb.utils import SymbolStatus, TimeFrame
from tests.integration.conftest import wait_for_count
from tests.support.builders import daily_bars, minute_bars

# Two symbols on each of two venues: the read takes the symbols of each venue, and may return
# the rows of a venue in any order, e.g. by timestamp rather than grouped by symbol
_SYMBOL_CODES_PER_EXCHANGE = {"NASDAQ": ["AAPL", "MSFT"], "LSE": ["VOD", "BP"]}
_DAYS = (2, 3, 4)
_MINUTES = (0, 1, 2)
# A daily volume beyond the range of a 32-bit integer
_LARGE_VOLUME = 3_000_000_000


def _write_and_read_back(db, bars: list[pd.DataFrame], time_frame: TimeFrame) -> pd.DataFrame:
    """
    Writes each symbol's bars on its own, as a run does, and reads all of them back once the
    table has applied them.

    :param db: Database interfaces on the test instance
    :param bars: Bars of one symbol each
    :param time_frame: Time frame deciding the table written and read
    :return: The bars read back, indexed by symbol code and timestamp
    """
    for df in bars:
        symbol_code, exchange_code = df["symbol_code"].iloc[0], df["exchange_code"].iloc[0]
        db.insert.ohlcv(df, symbol_code, exchange_code, time_frame, SymbolStatus.ACTIVE)
    table_name = tables.DailyOhlcv.NAME if time_frame == TimeFrame.DAILY else tables.MinuteOhlcv.NAME
    wait_for_count(db, table_name, sum(len(df) for df in bars))
    return db.read.ohlcv(_SYMBOL_CODES_PER_EXCHANGE, time_frame)


def _as_read_back(bars: list[pd.DataFrame]) -> pd.DataFrame:
    """
    Turns the bars written into the frame STORAGE-S22 says the read returns: one frame indexed
    by symbol code and timestamp, the timestamps at microsecond resolution, sorted.

    :param bars: Bars of one symbol each, as written
    :return: The expected frame
    """
    df = pd.concat(bars)
    df["timestamp"] = df["timestamp"].astype("datetime64[us]")
    return df.set_index(["symbol_code", "timestamp"]).sort_index()


def _symbols() -> list[tuple[int, str, str]]:
    """
    Numbers the symbols of _SYMBOL_CODES_PER_EXCHANGE, so that each gets prices of its own.

    :return: Number, exchange code and symbol code of each symbol
    """
    pairs = [(exchange_code, symbol_code) for exchange_code, symbol_codes in _SYMBOL_CODES_PER_EXCHANGE.items()
             for symbol_code in symbol_codes]
    return [(number, exchange_code, symbol_code) for number, (exchange_code, symbol_code) in enumerate(pairs, 1)]


def test_daily_bars_read_back_equal_the_bars_written(fresh_db):
    bars = []
    for number, exchange_code, symbol_code in _symbols():
        # Prices and volumes differ per symbol and day, so that a bar read back under another
        # symbol or day doesn't pass. Ninths and sevenths need every digit of a float64, so that
        # a value stored or sent with less precision doesn't pass either
        closes = [100.0 * number + (day + 1) / 9 for day in _DAYS]
        bars.append(daily_bars(symbol_code, exchange_code, _DAYS,
                               open=[close - 0.11 for close in closes],
                               high=[close + 0.37 for close in closes],
                               low=[close - 0.53 for close in closes],
                               close=closes, adjusted_close=[close / 7 for close in closes],
                               volume=[_LARGE_VOLUME + 1000 * number + day for day in _DAYS]))
    # A missing open. Two known gaps, closed by code-hygiene, are left out: a daily bar without
    # volume can't be stored, and a column without a value in any of a venue's bars comes back as
    # object
    bars[0].loc[1, "open"] = None
    read_back = _write_and_read_back(fresh_db, bars, TimeFrame.DAILY)
    assert_frame_equal(read_back.sort_index(), _as_read_back(bars), check_exact=True)

def test_minute_bars_read_back_equal_the_bars_written(fresh_db):
    bars = []
    for number, exchange_code, symbol_code in _symbols():
        closes = [100.0 * number + (minute + 1) / 9 for minute in _MINUTES]
        bars.append(minute_bars(symbol_code, exchange_code, _MINUTES,
                                open=[close - 0.11 for close in closes],
                                high=[close + 0.37 for close in closes],
                                low=[close - 0.53 for close in closes],
                                close=closes, volume=[1000.0 * number + (minute + 1) / 9 for minute in _MINUTES]))
    # A missing price and a missing volume
    bars[0].loc[1, "close"] = None
    bars[2].loc[2, "volume"] = None
    read_back = _write_and_read_back(fresh_db, bars, TimeFrame.MINUTE)
    assert_frame_equal(read_back.sort_index(), _as_read_back(bars), check_exact=True)
