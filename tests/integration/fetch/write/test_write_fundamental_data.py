"""
Integration tests for fetch/write/write_fundamental_data.py, fed with AAPL's real payload or
the records of the builders
"""

from dataclasses import replace

import pytest

from markethistorydb.db import Database, tables
from markethistorydb.errors import InsertError
from markethistorydb.fetch.eodhd import RequestFundamentalData
from markethistorydb.fetch.utils import TABLE_PER_FUNDAMENTAL_TYPE, FundamentalType
from markethistorydb.fetch.write import WriteFundamentalData
from markethistorydb.utils import TimeFrame
from tests.integration.conftest import count, select, settle, wait_for_count
from tests.support.builders import balance_sheet, symbol


def _write_fundamentals(db):
    series_sector, dict_fundamental = RequestFundamentalData("TOKEN", TimeFrame.DAILY, symbol()).get()
    writer = WriteFundamentalData(db)
    writer.set_symbol_code("AAPL")
    writer.set_exchange_code("NASDAQ")
    writer.update_sector_data(series_sector)
    writer.replace_fundamental_data(dict_fundamental)
    # Only the fundamental tables are WAL; the sector table shows a write to the next read at once
    settle(db, *(table.NAME for table in TABLE_PER_FUNDAMENTAL_TYPE.values()))


def test_the_payload_fills_the_sector_and_every_fundamental_table(fresh_db, routed_api):
    # Neither used to work: the checks rejected every payload, the sector record had one index
    # entry too many, and the strings of the payload were refused by DOUBLE and TIMESTAMP columns
    _write_fundamentals(fresh_db)
    assert count(fresh_db, "sector") == 1
    for table in TABLE_PER_FUNDAMENTAL_TYPE.values():
        assert count(fresh_db, table.NAME) == 2, table.NAME
        # No column was added or retyped by ILP along the way
        assert [name for name, in select(fresh_db, 'SELECT "column" FROM table_columns(%s)', table.NAME)] == list(
            table.ALL_COLUMNS)
    total_assets = select(fresh_db, "SELECT total_assets FROM balance_sheet_quarterly ORDER BY filing_date DESC")
    assert isinstance(total_assets[0][0], float)

def test_writing_the_fundamentals_again_replaces_them_rather_than_adding_to_them(fresh_db, routed_api):
    _write_fundamentals(fresh_db)
    _write_fundamentals(fresh_db)
    assert count(fresh_db, "sector") == 1
    assert all(count(fresh_db, table.NAME) == 2 for table in TABLE_PER_FUNDAMENTAL_TYPE.values())

@pytest.mark.usefixtures("slept")
def test_a_write_failing_after_the_deletion_leaves_the_symbol_without_records(
        fresh_db, questdb_config, port_nothing_listens_on):
    table = tables.BalanceSheetQuarterly
    records = {FundamentalType.BALANCE_SHEET_QUARTERLY: balance_sheet()}
    writer = WriteFundamentalData(fresh_db)
    writer.set_symbol_code("AAPL")
    writer.set_exchange_code("NASDAQ")
    writer.replace_fundamental_data(records)
    wait_for_count(fresh_db, table.NAME, 2)
    # The deletion goes through SQL, which still reaches the test database; the write goes
    # through the ingestion interface, whose port nothing listens on (reserved on the loopback,
    # where the container and the local test service run)
    failing_writer = WriteFundamentalData(Database(replace(questdb_config, questdb_http_port=port_nothing_listens_on)))
    failing_writer.set_symbol_code("AAPL")
    failing_writer.set_exchange_code("NASDAQ")
    with pytest.raises(InsertError):
        failing_writer.replace_fundamental_data(records)
    settle(fresh_db, table.NAME)
    assert count(fresh_db, table.NAME, "symbol_code = %s", "AAPL") == 0
