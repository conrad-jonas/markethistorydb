"""Hooks and fixtures for the unit tests, which fake the eodhd.com API and the database"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn
import os
import time

import psycopg
import pytest
import pytest_socket

import markethistorydb.db.io.insert as insert_module

_DIRPATH_UNIT_TESTS = Path(__file__).resolve().parent
_MESSAGE_CONNECTION_BLOCKED = "A unit test tried to connect to a database."
# A zone off UTC all year round, so that reading a UTC datetime as local time always shows
_TIME_ZONE_OFF_UTC = "EST5EDT"


def pytest_collection_modifyitems(items: list[pytest.Item]):
    """
    Marks every test in this directory with the unit marker, so that -m unit selects them.

    :param items: Every collected test of the session
    """
    for item in items:
        if item.path.is_relative_to(_DIRPATH_UNIT_TESTS):
            item.add_marker(pytest.mark.unit)


@pytest.fixture(autouse=True)
def no_network() -> Iterator[None]:
    """
    Makes a unit test that creates a socket or looks up a host name fail, with the guard of
    pytest-socket, in the test and in the setup and teardown of its other function-scoped
    fixtures: no_database_connection requests it, so that it is set up before monkeypatch and
    every other one, and torn down after them. The plugin of pytest-socket is switched off
    (-p no:socket in pyproject.toml), since its teardown hook lifts the guard before the fixtures
    are torn down.
    """
    pytest_socket.disable_socket()
    yield
    pytest_socket.enable_socket()


class DatabaseConnectionBlockedError(RuntimeError):
    """Raised when a unit test tries to connect to a database instead of faking it"""


def _refuse_connection(*_args: Any, **_kwargs: Any) -> NoReturn:
    """
    Stands in for the calls that open a database connection.

    :param _args: Positional arguments of the replaced call, ignored
    :param _kwargs: Keyword arguments of the replaced call, ignored
    :raises DatabaseConnectionBlockedError: When called, whatever the arguments
    """
    raise DatabaseConnectionBlockedError(_MESSAGE_CONNECTION_BLOCKED)


class _RefusingSender:
    """Stands in for the QuestDB Sender of Insert, refusing to open a connection"""

    from_conf = staticmethod(_refuse_connection)


@pytest.fixture(autouse=True)
def no_database_connection(no_network, monkeypatch):
    """
    Makes a unit test that connects to a database fail. psycopg and the QuestDB client open their
    connections in native code, which the blocked sockets don't reach. A test that fakes a
    connection replaces these stand-ins with its own fakes.

    :param no_network: Fixture blocking sockets, requested so that it is set up first, before
        monkeypatch, whose undo would otherwise run after the guard is lifted
    :param monkeypatch: pytest fixture used to replace psycopg.connect and the Sender of Insert
    """
    monkeypatch.setattr(psycopg, "connect", _refuse_connection)
    monkeypatch.setattr(insert_module, "Sender", _RefusingSender)


@pytest.fixture
def local_time_off_utc() -> Iterator[None]:
    """
    Moves the local time zone off UTC, so that a UTC datetime read as local time shifts by
    hours instead of passing unnoticed on a machine that runs in UTC.

    Only POSIX can switch the zone of a running process (time.tzset); elsewhere the test runs in
    the machine's own zone.
    """
    if not hasattr(time, "tzset"):
        yield
        return
    previous = os.environ.get("TZ")
    os.environ["TZ"] = _TIME_ZONE_OFF_UTC
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = previous
        time.tzset()
