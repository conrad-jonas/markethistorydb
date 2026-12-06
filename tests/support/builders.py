"""
Builders of the test data that many tests share: symbols, exchanges, bars and balance sheets.

Each builder returns a fresh object with typical values, so that a test may modify it, and takes
keyword arguments for the values a test is about, so that a test names only those.
"""

from collections.abc import Iterable
from typing import Any

import pandas as pd

# First minute of the minute bars: the opening of the US exchanges on 2024-01-02, in UTC
_FIRST_MINUTE = pd.Timestamp(2024, 1, 2, 14, 30)


def symbol(**fields: Any) -> pd.Series:
    """
    Builds a symbol as DownloadSymbolData hands it over: the columns of the symbol table and the
    exchange_url_code of the symbol list it came from.

    :param fields: Fields to replace or add, e.g. exchange_code="NYSE"
    :return: AAPL on NASDAQ, a daily active common stock from the symbol list of US
    """
    return pd.Series({"symbol_code": "AAPL", "exchange_code": "NASDAQ", "time_frame": "DAILY",
                      "symbol_status": "ACTIVE", "name": "Apple Inc", "country": "USA",
                      "currency": "USD", "type": "Common Stock", "isin": "US0378331005",
                      "exchange_url_code": "US"} | fields)


def exchange(**fields: Any) -> pd.Series:
    """
    Builds an exchange with the columns of the exchange table.

    :param fields: Fields to replace or add, e.g. name="US Stocks"
    :return: USA Stocks, code US
    """
    return pd.Series({"name": "USA Stocks", "exchange_code": "US", "operating_mic": "XNAS",
                      "country": "USA", "currency": "USD", "country_iso_2": "US",
                      "country_iso_3": "USA"} | fields)


def daily_bars(symbol_code: str = "AAPL", exchange_code: str = "NASDAQ", days: Iterable[int] = (2,),
               **columns: Any) -> pd.DataFrame:
    """
    Builds daily bars of January 2024 with the columns of the daily table, timestamps as naive
    datetimes, as WritePriceData hands them to the insert.

    :param symbol_code: Symbol the bars belong to
    :param exchange_code: Exchange the symbol is listed on
    :param days: Days of January 2024, one bar each
    :param columns: Columns to replace or add, each a value for every bar or a list with one per
        bar, e.g. close=[3.0, 4.0]
    :return: One bar per day, in the order of *days*
    """
    days = list(days)
    return pd.DataFrame({"exchange_code": exchange_code, "symbol_code": symbol_code, "open": 1.0,
                         "high": 2.0, "low": 0.5, "close": 1.5, "adjusted_close": 1.5,
                         "volume": 100, "timestamp": [pd.Timestamp(2024, 1, day) for day in days]}
                        | columns)


def minute_bars(symbol_code: str = "AAPL", exchange_code: str = "NASDAQ", minutes: Iterable[int] = (0,),
                **columns: Any) -> pd.DataFrame:
    """
    Builds minute bars with the columns of the minute table, timestamps as naive datetimes in UTC
    at second resolution, as WritePriceData hands them to the insert after converting the
    provider's Unix seconds.

    :param symbol_code: Symbol the bars belong to
    :param exchange_code: Exchange the symbol is listed on
    :param minutes: Minutes after 2024-01-02 14:30 UTC, one bar each
    :param columns: Columns to replace or add, each a value for every bar or a list with one per
        bar, e.g. volume=[100.0, None]
    :return: One bar per minute, in the order of *minutes*
    """
    timestamps = pd.DatetimeIndex([_FIRST_MINUTE + pd.Timedelta(minutes=minute) for minute in minutes])
    return pd.DataFrame({"exchange_code": exchange_code, "symbol_code": symbol_code, "open": 1.0,
                         "high": 2.0, "low": 0.5, "close": 1.5, "volume": 100.0,
                         "timestamp": timestamps.as_unit("s")}
                        | columns)


def balance_sheet(**fields: Any) -> pd.DataFrame:
    """
    Builds quarterly balance sheet records the way the provider sends them: strings throughout,
    columns in camel case, indexed by date.

    :param fields: Columns to replace or add, named as the provider names them, each a list of
        two values, e.g. totalAssets=["1.0", "2.0"]
    :return: The records of 2024-06-30 and 2024-03-31, the second without total assets
    """
    columns = {"date": ["2024-06-30", "2024-03-31"], "filing_date": ["2024-08-02", "2024-05-03"],
               "currency_symbol": ["USD", "USD"], "totalAssets": ["331612000000.00", None]}
    return pd.DataFrame(columns | fields, index=["2024-06-30", "2024-03-31"])
