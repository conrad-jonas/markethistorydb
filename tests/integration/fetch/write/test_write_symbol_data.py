"""Integration tests for fetch/write/write_symbol_data.py"""

import pytest

from markethistorydb.fetch.write import WriteSymbolData
from markethistorydb.utils import SymbolStatus, TimeFrame
from tests.integration.conftest import count, select
from tests.support.builders import symbol


def test_writing_a_symbol_twice_keeps_one_record_with_the_newer_values(fresh_db):
    # Back to back, as a run writes them: the second write's read must see the first insert, which
    # the non-WAL table guarantees - on a WAL table it could miss it and insert a duplicate
    writer = WriteSymbolData(fresh_db, TimeFrame.DAILY, SymbolStatus.ACTIVE)
    writer.update_symbol_data(symbol(name="Apple"))
    writer.update_symbol_data(symbol(name="Apple Inc"))
    assert select(fresh_db, "SELECT name FROM symbol") == [("Apple Inc",)]
    assert count(fresh_db, "symbol") == 1
    # The routing field was not stored as a column of its own
    assert "exchange_url_code" not in [name for name, in select(
        fresh_db, "SELECT \"column\" FROM table_columns('symbol')")]

@pytest.mark.parametrize("time_frame, symbol_status", [
    (TimeFrame.MINUTE, SymbolStatus.ACTIVE), (TimeFrame.DAILY, SymbolStatus.DELISTED),
], ids=["minute pass", "delisted"])
def test_a_symbol_of_another_time_frame_or_status_gets_a_record_of_its_own(fresh_db, time_frame, symbol_status):
    WriteSymbolData(fresh_db, TimeFrame.DAILY, SymbolStatus.ACTIVE).update_symbol_data(symbol(name="Apple"))
    WriteSymbolData(fresh_db, time_frame, symbol_status).update_symbol_data(
        symbol(time_frame=time_frame.name, symbol_status=symbol_status.name, name="Apple Inc"))
    # The record of the daily active pass keeps its values
    assert sorted(select(fresh_db, "SELECT time_frame, symbol_status, name FROM symbol")) == sorted([
        ("DAILY", "ACTIVE", "Apple"), (time_frame.name, symbol_status.name, "Apple Inc")])
