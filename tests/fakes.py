"""Test doubles shared by the unit and integration tests"""

from datetime import UTC, date, datetime, time, timedelta
from json import JSONDecodeError
from pathlib import Path
from typing import Any
import json
import zlib

from markethistorydb.errors import QueryError

# Sample payloads of the eodhd.com endpoints, trimmed from real responses where the public demo
# token serves them (eod, intraday, fundamentals) and written after the documented format
# otherwise (exchanges-list, exchange-symbol-list)
DIRPATH_EODHD_PAYLOADS = Path(__file__).resolve().parent / "data" / "eodhd"


def load_payload(name: str) -> Any:
    """
    Loads a sample payload of an eodhd.com endpoint.

    :param name: File name of the payload without its .json suffix, e.g. "fundamentals"
    :return: The parsed payload, freshly loaded, so that a test may modify it
    """
    with open(DIRPATH_EODHD_PAYLOADS / "{0}.json".format(name), encoding="utf-8") as file:
        return json.load(file)


class FakeResponse:
    """Stands in for requests.Response; only the attributes _get touches are implemented"""

    def __init__(self, status_code: int = 200, payload=None, text: str = "", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers if headers is not None else {}
        self._payload = payload

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    def json(self):
        if self._payload is None:
            raise JSONDecodeError("Expecting value", self.text, 0)
        return self._payload


class FakeScriptedApi:
    """
    Stands in for requests.get without any knowledge of eodhd.com: answers each request with the
    next response the test queued, whatever the URL, repeating the last one, and counts the calls.

    A queued exception is raised instead of answered, as requests raises a timeout or a refused
    connection.

    Suits tests of the request layer itself (statuses, retries, malformed bodies), which script
    the exact sequence of answers. Tests of the code built on the request layer, which need a
    realistic payload per endpoint, use FakeRoutedApi instead.
    """

    def __init__(self):
        self.responses: list[FakeResponse | Exception] = []
        self.calls: list[str] = []

    def respond_with(self, *responses: FakeResponse | Exception):
        self.responses.extend(responses)

    @property
    def num_of_calls(self) -> int:
        return len(self.calls)

    def get(self, url, params=None, timeout=None) -> FakeResponse:
        self.calls.append(url)
        # Timeouts are what keep a hung host from blocking the run, so they must be passed
        assert timeout is not None
        response = self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        if isinstance(response, Exception):
            raise response
        return response


class FakeRoutedApi:
    """
    Stands in for requests.get like eodhd.com would: routes each request by its URL to the sample
    payload of the endpoint, whatever the order of the requests, and records every request with
    its query parameters.

    A route can be overridden with a payload, a FakeResponse, an exception to raise, or a
    callable taking (url, params) and returning any of these.

    Suits tests of the code built on the request layer (requesting, downloading, writing), where
    the answer depends on the endpoint rather than on the order of the calls. Tests that script
    the exact sequence of answers regardless of the URL use FakeScriptedApi instead.
    """

    # URL fragment of each endpoint, and the sample payload it answers with
    _ROUTES = (
        ("/exchanges-list/",       "exchanges-list"),
        ("/exchange-symbol-list/", "exchange-symbol-list"),
        ("/eod/",                  "eod"),
        ("/intraday/",             "intraday"),
        ("/fundamentals/",         "fundamentals"),
    )

    def __init__(self):
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self._overrides: dict[str, Any] = {}

    def override(self, url_fragment: str, answer: Any):
        """
        Answers every request whose URL contains *url_fragment* with *answer* instead.

        :param url_fragment: Part of the URL to match, e.g. "/eod/" or "/eod/AAPL.US"
        :param answer: Payload, FakeResponse, exception, or callable taking (url, params)
        """
        self._overrides[url_fragment] = answer

    def urls(self, url_fragment: str = "") -> list[str]:
        """
        Lists the requested URLs.

        :param url_fragment: Only URLs containing it are listed (all if empty)
        :return: Requested URLs, in request order
        """
        return [url for url, _ in self.requests if url_fragment in url]

    def params(self, url_fragment: str) -> list[dict[str, Any]]:
        """
        Lists the query parameters of the requests to one endpoint.

        :param url_fragment: Part of the URL to match
        :return: Query parameters of every matching request, in request order
        """
        return [params for url, params in self.requests if url_fragment in url]

    def get(self, url, params=None, timeout=None) -> FakeResponse:
        self.requests.append((url, dict(params or {})))
        assert timeout is not None
        answer = None
        # The longest matching fragment wins, so "/eod/AAPL.US" beats "/eod/"
        for fragment in sorted(self._overrides, key=len, reverse=True):
            if fragment in url:
                answer = self._overrides[fragment]
                break
        else:
            for fragment, payload_name in self._ROUTES:
                if fragment in url:
                    answer = load_payload(payload_name)
                    break
            else:
                raise AssertionError("No route for {0}".format(url))
        if callable(answer) and not isinstance(answer, FakeResponse):
            answer = answer(url, params)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, FakeResponse):
            return answer
        return FakeResponse(200, payload=answer)


class FakeSeriesApi(FakeRoutedApi):
    """
    Stands in for requests.get like FakeRoutedApi, but answers the two price endpoints from a fixed
    series per symbol, cut to the requested period as eodhd.com cuts it, so that the answers to
    several runs add up to one series.

    The daily series has a bar per weekday. The minute series has the bars from 23:58 to 00:02 UTC
    around every midnight, since every window of a minute request ends at a midnight: each window
    boundary then has bars on both sides and on itself. Both series start on *first_day* and hold
    the bars whose day or minute is over at *now*, which a test moves on between two runs.

    Suits tests of what several runs or windows store together. Tests that only need a realistic
    payload per endpoint use FakeRoutedApi instead.
    """

    # Minutes of a day, counted from 00:00 UTC, that have a bar
    _MINUTES_OF_DAY = (0, 1, 2, 23 * 60 + 58, 23 * 60 + 59)

    def __init__(self, first_day: date, now: datetime):
        """
        Creates the fake with the series of every symbol, whatever its code.

        :param first_day: Day the series start on
        :param now: Current time, naive and in UTC
        """
        super().__init__()
        self.now = now
        self._first_day = first_day
        # URL fragment and position among the matching requests of the request to break
        self._broken_request: tuple[str, int] | None = None
        self.override("/eod/", self._answer_daily)
        self.override("/intraday/", self._answer_intraday)

    def daily_series(self, symbol_code: str) -> list[dict[str, Any]]:
        """
        Lists the daily bars that exist at *now*.

        :param symbol_code: Symbol the bars belong to
        :return: Bars as the provider sends them, oldest first
        """
        bars = []
        for day in self._days():
            if day.weekday() < 5 and day < self.now.date():
                prices = self._prices(symbol_code, day.isoformat())
                bars.append({"date": day.isoformat(), **prices, "adjusted_close": prices["close"] / 2})
        return bars

    def minute_series(self, symbol_code: str) -> list[dict[str, Any]]:
        """
        Lists the minute bars that exist at *now*.

        :param symbol_code: Symbol the bars belong to
        :return: Bars as the provider sends them, oldest first
        """
        bars = []
        for day in self._days():
            for minute_of_day in self._MINUTES_OF_DAY:
                start = datetime.combine(day, time.min) + timedelta(minutes=minute_of_day)
                if start + timedelta(minutes=1) <= self.now:
                    bars.append({"timestamp": int(start.replace(tzinfo=UTC).timestamp()), "gmtoffset": 0,
                                 "datetime": str(start), **self._prices(symbol_code, str(start))})
        return bars

    def break_request(self, url_fragment: str, number: int):
        """
        Makes one request fail: its bars lack their close, which the request layer refuses with a
        CompatibilityError, without retries.

        :param url_fragment: Part of the request's URL, e.g. "/intraday/MSFT.US"
        :param number: Position of the request among the matching ones from now on, 1 for the next
        """
        self._broken_request = (url_fragment, len(self.urls(url_fragment)) + number)

    def _days(self) -> list[date]:
        """
        Lists the days of the series, the current one included.

        :return: Every day from the first one to that of *now*
        """
        num_of_days = (self.now.date() - self._first_day).days + 1
        return [self._first_day + timedelta(days=number) for number in range(num_of_days)]

    @staticmethod
    def _prices(symbol_code: str, period: str) -> dict[str, Any]:
        """
        Derives a bar's prices and volume from its symbol and its day or minute, so that a bar is the
        same in every answer, and one stored under another symbol or time shows.

        :param symbol_code: Symbol the bar belongs to
        :param period: Day or minute of the bar
        :return: Prices and volume under the provider's names
        """
        checksum = zlib.crc32(f"{symbol_code} {period}".encode())
        close = 10 + checksum % 100_000 / 100
        return {"open": close - 0.25, "high": close + 0.5, "low": close - 0.75, "close": close,
                "volume": checksum % 1_000_000}

    @staticmethod
    def _symbol_code(url: str) -> str:
        """
        Reads the symbol off the URL of a price request.

        :param url: Requested URL, e.g. "https://eodhd.com/api/eod/AAPL.US?"
        :return: Symbol code, e.g. "AAPL"
        """
        return url.rpartition("/")[2].rpartition(".")[0]

    def _break_if_chosen(self, url: str, bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """
        Takes the close off the bars if the current request is the one to break.

        :param url: URL of the current request, which the list of requests holds already
        :param bars: Bars that answer the request
        :return: The bars to answer with
        """
        if self._broken_request is None:
            return bars
        url_fragment, position = self._broken_request
        if url_fragment not in url or len(self.urls(url_fragment)) != position:
            return bars
        assert bars, "The request to break has no bars, so none can lack its close"
        return [{name: value for name, value in bar.items() if name != "close"} for bar in bars]

    def _answer_daily(self, url: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        """
        Answers a request for daily bars.

        :param url: Requested URL
        :param params: Query parameters; without "from", the whole series is requested
        :return: Bars from the requested day on, that day included
        """
        bars = [bar for bar in self.daily_series(self._symbol_code(url)) if bar["date"] >= params.get("from", "")]
        return self._break_if_chosen(url, bars)

    def _answer_intraday(self, url: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        """
        Answers a request for minute bars.

        :param url: Requested URL
        :param params: Query parameters, with the period in Unix seconds
        :return: Bars of the requested period, both bounds included, as eodhd.com's are
        """
        bars = [bar for bar in self.minute_series(self._symbol_code(url))
                if int(params["from"]) <= bar["timestamp"] <= int(params["to"])]
        return self._break_if_chosen(url, bars)


class FakeClock:
    """Stands in for the time module; sleeping advances the clock instead of blocking"""

    def __init__(self):
        self.now = 0.0
        self.naps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, secs: float):
        self.naps.append(secs)
        self.now += secs


class FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def execute(self, query, params):
        return self._rows


class FakeCursor:
    """Cursor whose description is None for statements that return no records, as psycopg's is"""

    def __init__(self, description, rows):
        self.description = description
        self._rows = rows

    def execute(self, query, params):
        pass

    def fetchall(self):
        if self.description is None:
            raise AssertionError("fetchall() must not be called when there is no result set")
        return self._rows

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeConfig:
    psycopg_conninfo = "user=test host=localhost"


class RecordingQuery:
    """
    Stands in for db.io.Query: records every statement with its parameters and answers from a
    queue of result sets, repeating the last one.

    With *fail_at*, the statement at that position (1 for the first) is recorded and then raises
    QueryError, as the real Query does for a statement the database rejects.
    """

    def __init__(self, *results: list[tuple], fail_at: int | None = None):
        self.statements: list[tuple[str, list[Any]]] = []
        self._results: list[list[tuple]] = list(results) or [[]]
        self._fail_at = fail_at

    def execute(self, query, params) -> list[tuple]:
        # Rendered without a connection, as psycopg quotes identifiers and literals then
        self.statements.append((query.as_string(None), list(params)))
        if len(self.statements) == self._fail_at:
            raise QueryError(f"Query failed: statement {self._fail_at} rejected by the fake")
        return self._results[min(len(self.statements) - 1, len(self._results) - 1)]

    @property
    def texts(self) -> list[str]:
        """
        Lists the executed statements.

        :return: Statement texts, in execution order
        """
        return [text for text, _ in self.statements]


class Recorder:
    """
    Records every method called on it, and answers with the value configured for the method.

    A configured value that is callable is called with the method's arguments instead. Given a
    shared *call_log*, every call is also appended to it, under the name of the *interface*.
    """

    def __init__(self, *, interface: str = "", call_log: list[tuple[str, str, tuple, dict]] | None = None,
                 **answers: Any):
        self.calls: list[tuple[str, tuple, dict]] = []
        self._interface = interface
        self._call_log = call_log
        self._answers = answers

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def method(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if self._call_log is not None:
                self._call_log.append((self._interface, name, args, kwargs))
            answer = self._answers.get(name)
            return answer(*args, **kwargs) if callable(answer) else answer
        return method

    def called(self, name: str) -> list[tuple]:
        """
        Lists the arguments of every call of one method.

        :param name: Name of the method
        :return: Positional arguments of each call, in call order
        """
        return [args for called_name, args, _ in self.calls if called_name == name]


class FakeDb:
    """
    Stands in for db.Database; every interface records its calls, and *calls* logs those of all
    interfaces in the order they were made, as (interface, method, args, kwargs), e.g.
    ("delete", "symbol_from_table", (...), {}).
    """

    def __init__(self, **read_answers: Any):
        self.calls: list[tuple[str, str, tuple, dict]] = []
        self.read = Recorder(interface="read", call_log=self.calls, **read_answers)
        self.insert = Recorder(interface="insert", call_log=self.calls)
        self.update = Recorder(interface="update", call_log=self.calls)
        self.delete = Recorder(interface="delete", call_log=self.calls)
