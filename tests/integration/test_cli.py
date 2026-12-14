"""Integration tests for cli.py: the command line in-process against a real QuestDB"""

import io
from pathlib import Path

import pandas as pd
import pytest

from markethistorydb import cli
from markethistorydb.config import Config
from markethistorydb.errors import ErrorCode
from tests.fakes import FakeResponse
from tests.integration.conftest import count, select, settle


@pytest.fixture
def log_file(questdb_config, monkeypatch, tmp_path, reset_logging) -> Path:
    """
    Points the command line at the test instance, and lets it write its log to a temporary
    directory. The repository's .env names the application's database, whose tables setup would
    drop: it isn't loaded, and the test fails before any command if the environment doesn't give
    exactly the configuration of the test instance.

    :param questdb_config: Config of the test instance
    :param monkeypatch: pytest fixture used to set the environment and the working directory and to
        replace cli.load_dotenv
    :param tmp_path: pytest fixture giving the directory the log file is written to
    :param reset_logging: Fixture that removes the log handlers of the command line again
    :return: Path of the log file
    """
    variables = {"EODHD_API_TOKEN": questdb_config.eodhd_api_token,
                 "QUESTDB_PASSWORD": questdb_config.questdb_password,
                 "QUESTDB_HOST": questdb_config.questdb_host,
                 "QUESTDB_PG_PORT": str(questdb_config.questdb_pg_port),
                 "QUESTDB_HTTP_PORT": str(questdb_config.questdb_http_port),
                 "QUESTDB_USER": questdb_config.questdb_user,
                 "QUESTDB_DB_NAME": questdb_config.questdb_db_name}
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    # What load_dotenv returns when it finds no file
    monkeypatch.setattr(cli, "load_dotenv", lambda: False)
    # Not an assert, whose report would print the differing values, passwords included
    if Config.from_env() != questdb_config:
        pytest.fail("The environment doesn't point the command line at the test instance")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "markethistorydb.log"


def test_setup_and_fetch_store_the_exchange_its_symbols_and_their_bars(fresh_db, log_file, routed_api, no_disk_check,
                                                                       monkeypatch):
    # An earlier record, which goes with its table only if setup ran on the test instance
    select(fresh_db, "INSERT INTO exchange (exchange_code) VALUES ('LSE')")
    monkeypatch.setattr("sys.stdin", io.StringIO("yes\n"))
    assert cli.main(["setup"]) == 0
    assert count(fresh_db, "exchange") == 0
    assert cli.main(["fetch", "--time-frame", "daily", "--exchange", "USA Stocks"]) == 0
    settle(fresh_db, "daily_ohlcv")
    assert select(fresh_db, "SELECT name, exchange_code FROM exchange") == [("USA Stocks", "US")]
    stored_symbols = select(fresh_db, "SELECT time_frame, symbol_status, symbol_code, exchange_code FROM symbol")
    assert sorted(stored_symbols) == [
        ("DAILY", symbol_status, symbol_code, exchange_code) for symbol_status in ("ACTIVE", "DELISTED")
        for symbol_code, exchange_code in (("AAPL", "NASDAQ"), ("IBM", "NYSE"), ("SPY", "NYSE ARCA"))]
    # The bars of the sample payload, which every symbol gets
    assert sorted(select(fresh_db, "SELECT symbol_code, timestamp, close FROM daily_ohlcv")) == [
        (symbol_code, pd.Timestamp(2026, 9, day), close) for symbol_code in ("AAPL", "IBM", "SPY")
        for day, close in ((1, 325.13), (2, 324.96), (3, 328.21))]

def test_a_refused_token_ends_fetch_with_the_auth_error_code(log_file, routed_api):
    routed_api.override("/exchanges-list/", FakeResponse(401, text="Unauthenticated"))
    assert cli.main(["fetch"]) == ErrorCode.AUTH_ERROR
    lines = log_file.read_text(encoding="utf-8").splitlines()
    # Every line starts with its time and level; those of a traceback would not
    assert all(line.split(" - ")[1:2] in (["INFO"], ["ERROR"]) for line in lines), lines
    error_line, = [line for line in lines if " - ERROR - " in line]
    assert " - ERROR - eodhd.com rejected the account or plan, stopping: " in error_line
